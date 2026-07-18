import sqlite3
from pathlib import Path

import eodideora.scanner as scanner_module
from eodideora.index import IndexDatabase
from eodideora.models import ExtractedUnit, ParsedDocument
from eodideora.scanner import scan_scopes


def test_search_finds_phrase_while_ignoring_spaces_and_case(tmp_path: Path) -> None:
    database = IndexDatabase(tmp_path / "index.sqlite3")
    document = tmp_path / "Budget.txt"
    database.replace_document(
        document,
        parser="text",
        fingerprint="10:100",
        parsed=ParsedDocument(
            units=(ExtractedUnit(text="2026년 예산 집행 PLAN을 확정한다."),)
        ),
    )

    hits = database.search("예산집행 plan", ignore_spaces=True, ignore_case=True)

    assert [(hit.path.name, hit.text) for hit in hits] == [
        ("Budget.txt", "2026년 예산 집행 PLAN을 확정한다.")
    ]


def test_scanner_records_parse_failure_without_stopping_later_documents(
    tmp_path: Path,
) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    (documents / "a-broken.pdf").write_bytes(b"not a pdf")
    (documents / "z-valid.txt").write_text("계속 처리된 문서", encoding="utf-8")
    database = IndexDatabase(tmp_path / "index.sqlite3")

    report = scan_scopes([documents], database)

    assert (report.indexed, report.failed) == (1, 1)
    assert [(failure.path.name, failure.error_code) for failure in database.failures()] == [
        ("a-broken.pdf", "parse_error")
    ]
    assert [hit.path.name for hit in database.search("계속 처리")] == ["z-valid.txt"]


def test_scanner_does_not_parse_unchanged_documents_again(tmp_path: Path) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    (documents / "guide.txt").write_text("업무 지침", encoding="utf-8")
    database = IndexDatabase(tmp_path / "index.sqlite3")
    first = scan_scopes([documents], database)

    second = scan_scopes([documents], database)

    assert (first.indexed, first.unchanged) == (1, 0)
    assert (second.indexed, second.unchanged) == (0, 1)


def test_changed_document_replaces_old_fts_entries(tmp_path: Path) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    document = documents / "guide.txt"
    document.write_text("old searchable phrase", encoding="utf-8")
    database = IndexDatabase(tmp_path / "index.sqlite3")
    scan_scopes([documents], database)

    document.write_text("new replacement phrase with more text", encoding="utf-8")
    report = scan_scopes([documents], database)

    assert (report.indexed, report.unchanged) == (1, 0)
    assert database.search("oldsearchablephrase") == []
    assert [hit.path.name for hit in database.search("newreplacementphrase")] == [
        "guide.txt"
    ]


def test_scanner_removes_deleted_documents_from_index(tmp_path: Path) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    document = documents / "obsolete.txt"
    document.write_text("삭제할 오래된 지침", encoding="utf-8")
    database = IndexDatabase(tmp_path / "index.sqlite3")
    scan_scopes([documents], database)

    document.unlink()
    scan_scopes([documents], database)

    assert database.search("오래된지침") == []


def test_scanner_removes_documents_from_inactive_scopes(tmp_path: Path) -> None:
    active = tmp_path / "active"
    inactive = tmp_path / "inactive"
    active.mkdir()
    inactive.mkdir()
    (active / "keep.txt").write_text("유지할 문구", encoding="utf-8")
    (inactive / "remove.txt").write_text("제외할 문구", encoding="utf-8")
    database = IndexDatabase(tmp_path / "index.sqlite3")
    scan_scopes([active, inactive], database)

    scan_scopes([active], database)

    assert [hit.path.name for hit in database.search("유지할문구")] == ["keep.txt"]
    assert database.search("제외할문구") == []


def test_scanner_ignores_hidden_and_cache_directories(tmp_path: Path) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    (documents / "guide.txt").write_text("검색 대상", encoding="utf-8")
    hidden = documents / ".temporary"
    hidden.mkdir()
    (hidden / "broken.pdf").write_bytes(b"not a pdf")
    cache = documents / "__pycache__"
    cache.mkdir()
    (cache / "broken.pdf").write_bytes(b"not a pdf")
    database = IndexDatabase(tmp_path / "index.sqlite3")

    report = scan_scopes([documents], database)

    assert (report.indexed, report.failed) == (1, 0)
    assert database.failures() == []


def test_search_supports_bounded_pagination(tmp_path: Path) -> None:
    database = IndexDatabase(tmp_path / "index.sqlite3")
    for index in range(5):
        database.replace_document(
            tmp_path / f"doc-{index}.txt",
            parser="text",
            fingerprint=f"{index}:1",
            parsed=ParsedDocument(
                units=(ExtractedUnit(text=f"common phrase {index}"),)
            ),
        )

    first_page = database.search("commonphrase", limit=2)
    second_page = database.search("commonphrase", limit=2, offset=2)

    assert [hit.path.name for hit in first_page] == ["doc-0.txt", "doc-1.txt"]
    assert [hit.path.name for hit in second_page] == ["doc-2.txt", "doc-3.txt"]


def test_scanner_supports_bounded_parallel_parsing(tmp_path: Path) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    for index in range(12):
        (documents / f"doc-{index:02d}.txt").write_text(
            f"parallel marker {index}",
            encoding="utf-8",
        )
    database = IndexDatabase(tmp_path / "index.sqlite3")

    report = scan_scopes([documents], database, workers=4)

    assert (report.indexed, report.failed) == (12, 0)
    assert len(database.search("parallelmarker")) == 12


def test_scanner_batches_candidates_by_total_file_size() -> None:
    batcher = getattr(scanner_module, "_batched_by_size", None)
    assert batcher is not None
    candidates = [
        (Path("a.txt"), "txt", "6:1"),
        (Path("b.txt"), "txt", "6:1"),
        (Path("c.txt"), "txt", "2:1"),
    ]

    batches = list(batcher(candidates, max_files=10, max_bytes=10))

    assert [[candidate[0].name for candidate in batch] for batch in batches] == [
        ["a.txt"],
        ["b.txt", "c.txt"],
    ]


def test_existing_v1_index_is_migrated_without_losing_search_data(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "index.sqlite3"
    connection = sqlite3.connect(database_path)
    connection.executescript(
        "CREATE TABLE documents ("
        "path TEXT PRIMARY KEY, parser TEXT NOT NULL, fingerprint TEXT NOT NULL,"
        "status TEXT NOT NULL, error_code TEXT, error_message TEXT,"
        "page_count INTEGER, has_page_info INTEGER NOT NULL DEFAULT 0"
        ");"
        "CREATE TABLE units ("
        "id INTEGER PRIMARY KEY, document_path TEXT NOT NULL, text TEXT NOT NULL,"
        "location TEXT NOT NULL, page INTEGER, line INTEGER,"
        "compact_folded TEXT NOT NULL, spaced_folded TEXT NOT NULL,"
        "compact_exact TEXT NOT NULL, spaced_exact TEXT NOT NULL"
        ");"
    )
    document = tmp_path / "legacy.txt"
    connection.execute(
        "INSERT INTO documents "
        "(path, parser, fingerprint, status, page_count, has_page_info) "
        "VALUES (?, 'txt', '1:1', 'indexed', NULL, 0)",
        (str(document.resolve()),),
    )
    connection.execute(
        "INSERT INTO units "
        "(document_path, text, location, page, line, compact_folded,"
        "spaced_folded, compact_exact, spaced_exact) "
        "VALUES (?, 'Legacy Value', 'body', NULL, NULL,"
        "'legacyvalue', 'legacy value', 'LegacyValue', 'Legacy Value')",
        (str(document.resolve()),),
    )
    connection.commit()
    connection.close()

    database = IndexDatabase(database_path)

    columns = {
        row["name"]
        for row in database.connection.execute("PRAGMA table_info(units)").fetchall()
    }
    assert database.connection.execute("PRAGMA user_version").fetchone()[0] == 2
    assert columns == {
        "id",
        "document_path",
        "text",
        "location",
        "page",
        "line",
        "search_text",
    }
    assert [hit.path.name for hit in database.search("legacyvalue")] == ["legacy.txt"]

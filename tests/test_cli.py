from pathlib import Path

from eodideora.cli import main


def test_cli_scans_a_folder_and_searches_the_local_index(
    tmp_path: Path,
    capsys,
) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    (documents / "guide.txt").write_text("2026년 예산 집행 지침", encoding="utf-8")
    database = tmp_path / "index.sqlite3"

    scan_exit = main(["--db", str(database), "scan", str(documents)])
    scan_output = capsys.readouterr().out
    search_exit = main(["--db", str(database), "search", "예산집행"])
    search_output = capsys.readouterr().out

    assert scan_exit == 0
    assert "색인 완료: 1" in scan_output
    assert search_exit == 0
    assert "guide.txt" in search_output
    assert "2026년 예산 집행 지침" in search_output


def test_cli_search_supports_limit_and_offset(
    tmp_path: Path,
    capsys,
) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    for index in range(3):
        (documents / f"guide-{index}.txt").write_text(
            f"공통 검색 문구 {index}",
            encoding="utf-8",
        )
    database = tmp_path / "index.sqlite3"
    main(["--db", str(database), "scan", str(documents)])
    capsys.readouterr()

    exit_code = main(
        [
            "--db",
            str(database),
            "search",
            "공통검색문구",
            "--limit",
            "1",
            "--offset",
            "1",
        ]
    )
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "guide-0.txt" not in output
    assert "guide-1.txt" in output
    assert "guide-2.txt" not in output

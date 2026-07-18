import sqlite3
import unicodedata
from collections.abc import Iterable
from pathlib import Path

from eodideora.index_schema import configure_connection, ensure_schema
from eodideora.models import ParseFailure, ParsedDocument, SearchHit

DEFAULT_SEARCH_LIMIT = 200
SQLITE_PARAMETER_BATCH = 900


def _normalize(text: str, *, ignore_spaces: bool, ignore_case: bool) -> str:
    value = unicodedata.normalize("NFKC", text)
    if ignore_case:
        value = value.casefold()
    if ignore_spaces:
        return "".join(value.split())
    return " ".join(value.split())


class IndexDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=30)
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function(
            "eodideora_normalize",
            3,
            lambda text, ignore_spaces, ignore_case: _normalize(
                text,
                ignore_spaces=bool(ignore_spaces),
                ignore_case=bool(ignore_case),
            ),
            deterministic=True,
        )
        configure_connection(self.connection)
        ensure_schema(self.connection)

    def replace_document(
        self,
        path: Path,
        *,
        parser: str,
        fingerprint: str,
        parsed: ParsedDocument,
    ) -> None:
        self.replace_documents(((path, parser, fingerprint, parsed),))

    def replace_documents(
        self,
        documents: Iterable[tuple[Path, str, str, ParsedDocument]],
    ) -> None:
        with self.connection:
            for path, parser, fingerprint, parsed in documents:
                path_value = str(path.resolve())
                self.connection.execute(
                    "DELETE FROM documents WHERE path = ?",
                    (path_value,),
                )
                self.connection.execute(
                    "INSERT INTO documents ("
                    "path, parser, fingerprint, status, page_count, has_page_info"
                    ") VALUES (?, ?, ?, 'indexed', ?, ?)",
                    (
                        path_value,
                        parser,
                        fingerprint,
                        parsed.page_count,
                        int(parsed.has_page_info),
                    ),
                )
                self.connection.executemany(
                    "INSERT INTO units ("
                    "document_path, text, location, page, line, search_text"
                    ") VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        (
                            path_value,
                            unit.text,
                            unit.location,
                            unit.page,
                            unit.line,
                            _normalize(
                                unit.text,
                                ignore_spaces=True,
                                ignore_case=True,
                            ),
                        )
                        for unit in parsed.units
                    ),
                )

    def current_fingerprint(self, path: Path) -> tuple[str, str] | None:
        return self.current_fingerprints((path,)).get(path.resolve())

    def current_fingerprints(
        self,
        paths: Iterable[Path],
    ) -> dict[Path, tuple[str, str]]:
        resolved_paths = tuple(
            dict.fromkeys(
                path if path.is_absolute() else path.resolve()
                for path in paths
            )
        )
        fingerprints: dict[Path, tuple[str, str]] = {}
        for start in range(0, len(resolved_paths), SQLITE_PARAMETER_BATCH):
            batch = resolved_paths[start : start + SQLITE_PARAMETER_BATCH]
            placeholders = ",".join("?" for _ in batch)
            rows = self.connection.execute(
                "SELECT path, fingerprint, status FROM documents "
                f"WHERE path IN ({placeholders})",
                tuple(str(path) for path in batch),
            ).fetchall()
            fingerprints.update(
                {
                    Path(row["path"]): (row["fingerprint"], row["status"])
                    for row in rows
                }
            )
        return fingerprints

    def retain_documents(self, paths: Iterable[Path]) -> None:
        retained_paths = {str(path) for path in paths}
        indexed_paths = {
            row["path"]
            for row in self.connection.execute("SELECT path FROM documents").fetchall()
        }
        removed_paths = indexed_paths - retained_paths
        if not removed_paths:
            return
        with self.connection:
            self.connection.executemany(
                "DELETE FROM documents WHERE path = ?",
                ((path,) for path in removed_paths),
            )

    def record_failure(
        self,
        path: Path,
        *,
        parser: str,
        fingerprint: str,
        error_code: str,
        message: str,
    ) -> None:
        self.record_failures(
            ((path, parser, fingerprint, error_code, message),)
        )

    def record_failures(
        self,
        failures: Iterable[tuple[Path, str, str, str, str]],
    ) -> None:
        with self.connection:
            for path, parser, fingerprint, error_code, message in failures:
                path_value = str(path.resolve())
                self.connection.execute(
                    "DELETE FROM documents WHERE path = ?",
                    (path_value,),
                )
                self.connection.execute(
                    "INSERT INTO documents ("
                    "path, parser, fingerprint, status, error_code, error_message"
                    ") VALUES (?, ?, ?, 'failed', ?, ?)",
                    (path_value, parser, fingerprint, error_code, message),
                )

    def search(
        self,
        query: str,
        *,
        ignore_spaces: bool = True,
        ignore_case: bool = True,
        limit: int | None = DEFAULT_SEARCH_LIMIT,
        offset: int = 0,
    ) -> list[SearchHit]:
        normalized_query = _normalize(
            query,
            ignore_spaces=ignore_spaces,
            ignore_case=ignore_case,
        )
        if not normalized_query or (limit is not None and limit <= 0):
            return []
        offset = max(0, offset)
        query_limit = -1 if limit is None else limit
        if ignore_spaces and ignore_case and len(normalized_query) >= 3:
            rows = self._search_fts(
                normalized_query,
                limit=query_limit,
                offset=offset,
            )
        elif ignore_spaces and ignore_case:
            rows = self._search_stored_text(
                normalized_query,
                limit=query_limit,
                offset=offset,
            )
        else:
            rows = self._search_scan(
                normalized_query,
                ignore_spaces=ignore_spaces,
                ignore_case=ignore_case,
                limit=query_limit,
                offset=offset,
            )
        return [
            SearchHit(
                path=Path(row["path"]),
                text=row["text"],
                location=row["location"],
                page=row["page"],
                line=row["line"],
            )
            for row in rows
        ]

    def _search_fts(
        self,
        normalized_query: str,
        *,
        limit: int,
        offset: int,
    ) -> list[sqlite3.Row]:
        quoted_query = '"' + normalized_query.replace('"', '""') + '"'
        return self.connection.execute(
            "SELECT d.path, u.text, u.location, u.page, u.line "
            "FROM units_fts "
            "JOIN units AS u ON u.id = units_fts.rowid "
            "JOIN documents AS d ON d.path = u.document_path "
            "WHERE units_fts MATCH ? "
            "ORDER BY d.path, COALESCE(u.page, 0), u.id "
            "LIMIT ? OFFSET ?",
            (quoted_query, limit, offset),
        ).fetchall()

    def _search_stored_text(
        self,
        normalized_query: str,
        *,
        limit: int,
        offset: int,
    ) -> list[sqlite3.Row]:
        return self.connection.execute(
            "SELECT d.path, u.text, u.location, u.page, u.line "
            "FROM units AS u "
            "JOIN documents AS d ON d.path = u.document_path "
            "WHERE instr(u.search_text, ?) > 0 "
            "ORDER BY d.path, COALESCE(u.page, 0), u.id "
            "LIMIT ? OFFSET ?",
            (normalized_query, limit, offset),
        ).fetchall()

    def _search_scan(
        self,
        normalized_query: str,
        *,
        ignore_spaces: bool,
        ignore_case: bool,
        limit: int,
        offset: int,
    ) -> list[sqlite3.Row]:
        return self.connection.execute(
            "SELECT d.path, u.text, u.location, u.page, u.line "
            "FROM units AS u "
            "JOIN documents AS d ON d.path = u.document_path "
            "WHERE instr(eodideora_normalize(u.text, ?, ?), ?) > 0 "
            "ORDER BY d.path, COALESCE(u.page, 0), u.id "
            "LIMIT ? OFFSET ?",
            (
                int(ignore_spaces),
                int(ignore_case),
                normalized_query,
                limit,
                offset,
            ),
        ).fetchall()

    def close(self) -> None:
        self.connection.close()

    def failures(self) -> list[ParseFailure]:
        rows = self.connection.execute(
            "SELECT path, error_code, error_message "
            "FROM documents WHERE status = 'failed' ORDER BY path"
        ).fetchall()
        return [
            ParseFailure(
                path=Path(row["path"]),
                error_code=row["error_code"],
                message=row["error_message"],
            )
            for row in rows
        ]

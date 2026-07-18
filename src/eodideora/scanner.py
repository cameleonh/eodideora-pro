import os
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from eodideora.index import IndexDatabase
from eodideora.models import ParsedDocument, ScanReport
from eodideora.parsers import parse_file
from eodideora.parsers.errors import DocumentParseError

SUPPORTED_EXTENSIONS = {".hwp", ".hwpx", ".docx", ".pdf", ".txt", ".md"}
EXCLUDED_DIRECTORY_NAMES = {
    "__pycache__",
    "node_modules",
}
MAX_PARSE_WORKERS = min(8, max(1, os.cpu_count() or 1))
DEFAULT_PARSE_WORKERS = min(4, MAX_PARSE_WORKERS)
MAX_PARSE_BATCH_FILES = 128
MAX_PARSE_BATCH_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _ParseOutcome:
    path: Path
    parser: str
    fingerprint: str
    parsed: ParsedDocument | None = None
    error_code: str | None = None
    message: str | None = None


def _fingerprint(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def _files_in_scope(scope: Path) -> Iterable[Path]:
    if scope.is_file():
        yield scope
        return
    if scope.is_dir():
        for root, directory_names, file_names in os.walk(scope):
            directory_names[:] = [
                name
                for name in directory_names
                if not name.startswith(".") and name not in EXCLUDED_DIRECTORY_NAMES
            ]
            yield from (
                Path(root) / name for name in file_names if not name.startswith(".")
            )


def _parse_candidate(candidate: tuple[Path, str, str]) -> _ParseOutcome:
    path, parser, fingerprint = candidate
    try:
        return _ParseOutcome(
            path=path,
            parser=parser,
            fingerprint=fingerprint,
            parsed=parse_file(path),
        )
    except DocumentParseError as error:
        return _ParseOutcome(
            path=path,
            parser=parser,
            fingerprint=fingerprint,
            error_code=error.code,
            message=str(error),
        )
    except PermissionError as error:
        return _ParseOutcome(
            path=path,
            parser=parser,
            fingerprint=fingerprint,
            error_code="locked",
            message=str(error),
        )
    except Exception as error:
        return _ParseOutcome(
            path=path,
            parser=parser,
            fingerprint=fingerprint,
            error_code="parse_error",
            message=str(error),
        )


def _batched_by_size(
    values: list[tuple[Path, str, str]],
    *,
    max_files: int,
    max_bytes: int,
) -> Iterator[list[tuple[Path, str, str]]]:
    batch: list[tuple[Path, str, str]] = []
    batch_bytes = 0
    for value in values:
        file_bytes = int(value[2].partition(":")[0])
        if batch and (
            len(batch) >= max_files or batch_bytes + file_bytes > max_bytes
        ):
            yield batch
            batch = []
            batch_bytes = 0
        batch.append(value)
        batch_bytes += file_bytes
    if batch:
        yield batch


def scan_scopes(
    scopes: Iterable[Path],
    database: IndexDatabase,
    *,
    workers: int | None = None,
) -> ScanReport:
    indexed = 0
    unchanged = 0
    failed = 0
    excluded = 0
    files = sorted(
        {path.resolve() for scope in scopes for path in _files_in_scope(scope)},
        key=lambda path: str(path).casefold(),
    )
    fingerprinted: list[tuple[Path, str, str]] = []
    initial_failures: list[tuple[Path, str, str, str, str]] = []
    for path in files:
        extension = path.suffix.lower()
        if extension not in SUPPORTED_EXTENSIONS:
            excluded += 1
            continue
        parser = extension.removeprefix(".")
        try:
            fingerprinted.append((path, parser, _fingerprint(path)))
        except PermissionError as error:
            initial_failures.append(
                (path, parser, "unavailable", "locked", str(error))
            )
        except OSError as error:
            initial_failures.append(
                (path, parser, "unavailable", "parse_error", str(error))
            )

    current = database.current_fingerprints(path for path, _, _ in fingerprinted)
    candidates = []
    for path, parser, fingerprint in fingerprinted:
        if current.get(path) == (fingerprint, "indexed"):
            unchanged += 1
        else:
            candidates.append((path, parser, fingerprint))

    if initial_failures:
        database.record_failures(initial_failures)
        failed += len(initial_failures)

    worker_count = (
        DEFAULT_PARSE_WORKERS
        if workers is None
        else min(MAX_PARSE_WORKERS, max(1, workers))
    )
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        for batch in _batched_by_size(
            candidates,
            max_files=MAX_PARSE_BATCH_FILES,
            max_bytes=MAX_PARSE_BATCH_BYTES,
        ):
            outcomes = list(executor.map(_parse_candidate, batch))
            parsed_documents = [
                (outcome.path, outcome.parser, outcome.fingerprint, outcome.parsed)
                for outcome in outcomes
                if outcome.parsed is not None
            ]
            parse_failures = [
                (
                    outcome.path,
                    outcome.parser,
                    outcome.fingerprint,
                    outcome.error_code or "parse_error",
                    outcome.message or "Unknown parser error",
                )
                for outcome in outcomes
                if outcome.parsed is None
            ]
            database.replace_documents(parsed_documents)
            database.record_failures(parse_failures)
            indexed += len(parsed_documents)
            failed += len(parse_failures)

    database.retain_documents(
        path for path in files if path.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    return ScanReport(
        indexed=indexed,
        unchanged=unchanged,
        failed=failed,
        excluded=excluded,
    )

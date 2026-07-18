from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ExtractedUnit:
    text: str
    location: str = "본문"
    page: int | None = None
    line: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    units: tuple[ExtractedUnit, ...] = ()
    page_count: int | None = None
    has_page_info: bool = False


@dataclass(frozen=True, slots=True)
class SearchHit:
    path: Path
    text: str
    location: str
    page: int | None
    line: int | None


@dataclass(frozen=True, slots=True)
class ParseFailure:
    path: Path
    error_code: str
    message: str


@dataclass(frozen=True, slots=True)
class ScanReport:
    indexed: int = 0
    unchanged: int = 0
    failed: int = 0
    excluded: int = 0

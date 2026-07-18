from pathlib import Path

from eodideora.models import ParsedDocument
from eodideora.parsers.hangul import parse_hwp, parse_hwpx
from eodideora.parsers.limits import DEFAULT_LIMITS, ParserLimits
from eodideora.parsers.pdf import parse_pdf
from eodideora.parsers.text import parse_text
from eodideora.parsers.word import parse_docx
from eodideora.parsers.errors import ResourceLimitError


def parse_file(
    path: Path,
    *,
    limits: ParserLimits = DEFAULT_LIMITS,
) -> ParsedDocument:
    if path.stat().st_size > limits.max_file_bytes:
        raise ResourceLimitError(f"문서 파일 크기가 제한을 넘었습니다: {path.name}")
    if path.suffix.lower() in {".txt", ".md"}:
        parsed = parse_text(path)
    elif path.suffix.lower() == ".docx":
        parsed = parse_docx(path, limits)
    elif path.suffix.lower() == ".hwpx":
        parsed = parse_hwpx(path, limits)
    elif path.suffix.lower() == ".hwp":
        parsed = parse_hwp(path, limits)
    elif path.suffix.lower() == ".pdf":
        parsed = parse_pdf(path, limits)
    else:
        parsed = ParsedDocument()
    extracted_characters = sum(len(unit.text) for unit in parsed.units)
    if extracted_characters > limits.max_extracted_characters:
        raise ResourceLimitError(
            f"문서에서 추출한 문자 수가 제한을 넘었습니다: {path.name}"
        )
    return parsed

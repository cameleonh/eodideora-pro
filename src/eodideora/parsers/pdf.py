from pathlib import Path

from pypdf import PdfReader

from eodideora.models import ExtractedUnit, ParsedDocument
from eodideora.parsers.errors import NoTextError, ResourceLimitError
from eodideora.parsers.limits import ParserLimits


def parse_pdf(path: Path, limits: ParserLimits) -> ParsedDocument:
    reader = PdfReader(path)
    if len(reader.pages) > limits.max_pdf_pages:
        raise ResourceLimitError(
            f"PDF 페이지 수가 제한을 넘었습니다: {path.name}"
        )
    units: list[ExtractedUnit] = []
    for page_number, page in enumerate(reader.pages, start=1):
        text = " ".join((page.extract_text() or "").split())
        if text:
            units.append(ExtractedUnit(text=text, page=page_number))
    if not units:
        raise NoTextError("텍스트가 없는 PDF입니다. 로컬 OCR 구현이 필요합니다.")
    return ParsedDocument(
        units=tuple(units),
        page_count=len(reader.pages),
        has_page_info=True,
    )

from pathlib import Path

from eodideora.models import ExtractedUnit, ParsedDocument


def parse_text(path: Path) -> ParsedDocument:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp949")
    units = tuple(
        ExtractedUnit(text=line.strip(), line=line_number)
        for line_number, line in enumerate(text.splitlines(), start=1)
        if line.strip()
    )
    return ParsedDocument(units=units)

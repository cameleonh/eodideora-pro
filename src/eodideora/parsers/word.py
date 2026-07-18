from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from eodideora.models import ExtractedUnit, ParsedDocument
from eodideora.parsers.limits import ParserLimits, read_archive_member

WORD_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _name(element: ElementTree.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _paragraph_text(paragraph: ElementTree.Element) -> str:
    parts: list[str] = []
    for element in paragraph.iter():
        name = _name(element)
        if name == "t" and element.text:
            parts.append(element.text)
        elif name in {"tab", "br"}:
            parts.append(" ")
    return " ".join("".join(parts).split())


def parse_docx(path: Path, limits: ParserLimits) -> ParsedDocument:
    with ZipFile(path) as archive:
        root = ElementTree.fromstring(
            read_archive_member(archive, "word/document.xml", limits)
        )
    body = root.find(f"{{{WORD_NAMESPACE}}}body")
    if body is None:
        return ParsedDocument()
    units: list[ExtractedUnit] = []
    for child in body:
        name = _name(child)
        if name == "p":
            text = _paragraph_text(child)
            if text:
                units.append(ExtractedUnit(text=text))
        elif name == "tbl":
            for paragraph in child.iter(f"{{{WORD_NAMESPACE}}}p"):
                text = _paragraph_text(paragraph)
                if text:
                    units.append(ExtractedUnit(text=text, location="표"))
    return ParsedDocument(units=tuple(units))

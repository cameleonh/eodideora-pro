import re
import struct
import zlib
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from eodideora.models import ExtractedUnit, ParsedDocument
from eodideora.parsers.errors import (
    CorruptDocumentError,
    NoTextError,
    ProtectedDocumentError,
    ResourceLimitError,
)
from eodideora.parsers.hwp import CompoundFile
from eodideora.parsers.limits import ParserLimits, read_archive_member


def _name(element: ElementTree.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _paragraph_text(paragraph: ElementTree.Element) -> str:
    parts: list[str] = []
    for element in paragraph.iter():
        name = _name(element)
        if name == "t" and element.text:
            parts.append(element.text)
        elif name in {"tab", "lineBreak", "nbSpace", "fwSpace"}:
            parts.append(" ")
    return " ".join("".join(parts).split())


def _section_number(name: str) -> int:
    match = re.search(r"section(\d+)\.xml$", name, re.IGNORECASE)
    return int(match.group(1)) if match else 0


def parse_hwpx(path: Path, limits: ParserLimits) -> ParsedDocument:
    units: list[ExtractedUnit] = []
    with ZipFile(path) as archive:
        sections = sorted(
            (
                name
                for name in archive.namelist()
                if re.search(r"(?:^|/)section\d+\.xml$", name, re.IGNORECASE)
            ),
            key=_section_number,
        )
        total_section_bytes = sum(archive.getinfo(section).file_size for section in sections)
        if total_section_bytes > limits.max_decompressed_bytes:
            raise ResourceLimitError(
                f"HWPX 압축 해제 크기가 제한을 넘었습니다: {path.name}"
            )
        for section in sections:
            root = ElementTree.fromstring(
                read_archive_member(archive, section, limits)
            )
            _walk_hwpx(root, "본문", units)
    return ParsedDocument(units=tuple(units))


def _walk_hwpx(
    element: ElementTree.Element,
    location: str,
    units: list[ExtractedUnit],
) -> None:
    for child in element:
        name = _name(child)
        if name == "p":
            text = _paragraph_text(child)
            if text:
                units.append(ExtractedUnit(text=text, location=location))
        elif name == "tbl":
            _walk_hwpx(child, "표", units)
        else:
            _walk_hwpx(child, location, units)


def _records(data: bytes):
    offset = 0
    while offset + 4 <= len(data):
        header = struct.unpack_from("<I", data, offset)[0]
        if header == 0:
            break
        offset += 4
        tag = header & 0x3FF
        size = (header >> 20) & 0xFFF
        if size == 0xFFF:
            if offset + 4 > len(data):
                raise CorruptDocumentError("HWP 레코드 길이가 손상되었습니다.")
            size = struct.unpack_from("<I", data, offset)[0]
            offset += 4
        if offset + size > len(data):
            raise CorruptDocumentError("HWP 레코드 범위가 손상되었습니다.")
        yield tag, data[offset : offset + size]
        offset += size


def _decode_hwp_text(data: bytes) -> str:
    length = len(data) // 2
    index = 0
    parts: list[str] = []
    spacing_controls = {9: " ", 10: " ", 24: "-", 30: " ", 31: " "}
    while index < length:
        value = struct.unpack_from("<H", data, index * 2)[0]
        if value >= 32:
            parts.append(chr(value))
            index += 1
            continue
        if value in spacing_controls:
            parts.append(spacing_controls[value])
        one_unit = value in {0, 10, 13} or 24 <= value <= 31
        index += 1 if one_unit else 8
    return " ".join("".join(parts).split())


def parse_hwp(path: Path, limits: ParserLimits) -> ParsedDocument:
    compound = CompoundFile(path.read_bytes())
    header = compound.read_stream("FileHeader")
    if len(header) < 40 or header[:17] != b"HWP Document File":
        raise CorruptDocumentError("올바른 HWP 문서 헤더가 아닙니다.")
    flags = struct.unpack_from("<I", header, 36)[0]
    if flags & 2:
        raise ProtectedDocumentError("암호가 설정된 HWP 문서입니다.")
    if flags & 4:
        raise ProtectedDocumentError("배포용 HWP 문서입니다.")
    section_paths = sorted(
        (
            path_name
            for path_name in compound.paths
            if re.fullmatch(r"BodyText/Section\d+", path_name)
        ),
        key=lambda value: int(value.rsplit("Section", 1)[1]),
    )
    units: list[ExtractedUnit] = []
    remaining_decompressed_bytes = limits.max_decompressed_bytes
    for section_path in section_paths:
        section = compound.read_stream(section_path)
        if flags & 1:
            try:
                decompressor = zlib.decompressobj(-15)
                section = decompressor.decompress(
                    section,
                    remaining_decompressed_bytes + 1,
                )
                if (
                    len(section) > remaining_decompressed_bytes
                    or decompressor.unconsumed_tail
                ):
                    raise ResourceLimitError(
                        f"HWP 압축 해제 크기가 제한을 넘었습니다: {path.name}"
                    )
            except zlib.error as error:
                raise CorruptDocumentError("HWP 본문 압축을 해제할 수 없습니다.") from error
        elif len(section) > remaining_decompressed_bytes:
            raise ResourceLimitError(
                f"HWP 본문 크기가 제한을 넘었습니다: {path.name}"
            )
        remaining_decompressed_bytes -= len(section)
        for tag, payload in _records(section):
            if tag != 67:
                continue
            text = _decode_hwp_text(payload)
            if text:
                units.append(ExtractedUnit(text=text))
    if not units:
        raise NoTextError("검색할 수 있는 HWP 본문이 없습니다.")
    return ParsedDocument(units=tuple(units))

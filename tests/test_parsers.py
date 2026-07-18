import struct
import zlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

import eodideora.parsers as parser_module
from eodideora.parsers import parse_file
from eodideora.parsers.errors import (
    DocumentParseError,
    NoTextError,
    ProtectedDocumentError,
)


def _minimal_pdf(text: str) -> bytes:
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(content)).encode("ascii")
        + b" >>\nstream\n"
        + content
        + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, value in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii"))
        output.extend(value)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)


def _directory_entry(
    name: str,
    entry_type: int,
    *,
    left: int = 0xFFFFFFFF,
    right: int = 0xFFFFFFFF,
    child: int = 0xFFFFFFFF,
    start: int = 0xFFFFFFFE,
    size: int = 0,
) -> bytes:
    entry = bytearray(128)
    encoded_name = (name + "\0").encode("utf-16le")
    entry[: len(encoded_name)] = encoded_name
    struct.pack_into("<H", entry, 64, len(encoded_name))
    entry[66] = entry_type
    entry[67] = 1
    struct.pack_into("<III", entry, 68, left, right, child)
    struct.pack_into("<I", entry, 116, start)
    struct.pack_into("<Q", entry, 120, size)
    return bytes(entry)


def _minimal_hwp(text: str, flags: int = 0) -> bytes:
    header = bytearray(512)
    header[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    struct.pack_into("<HHHH", header, 24, 0x003E, 3, 0xFFFE, 9)
    struct.pack_into("<H", header, 32, 6)
    struct.pack_into("<IIII", header, 40, 0, 1, 1, 0)
    struct.pack_into("<I", header, 56, 0)
    struct.pack_into("<IIII", header, 60, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0)
    struct.pack_into("<I", header, 76, 0)
    for offset in range(80, 512, 4):
        struct.pack_into("<I", header, offset, 0xFFFFFFFF)

    fat = bytearray(b"\xff" * 512)
    for index, value in enumerate(
        [0xFFFFFFFD, 0xFFFFFFFE, 0xFFFFFFFE, 0xFFFFFFFE]
    ):
        struct.pack_into("<I", fat, index * 4, value)

    directory = (
        _directory_entry("Root Entry", 5, child=1)
        + _directory_entry("FileHeader", 2, right=2, start=2, size=512)
        + _directory_entry("BodyText", 1, child=3)
        + _directory_entry("Section0", 2, start=3, size=512)
    )

    file_header = bytearray(512)
    file_header[:17] = b"HWP Document File"
    struct.pack_into("<I", file_header, 36, flags)

    text_data = text.encode("utf-16le")
    record_header = 67 | (len(text_data) << 20)
    section_data = struct.pack("<I", record_header) + text_data
    if flags & 1:
        compressor = zlib.compressobj(wbits=-15)
        section_data = compressor.compress(section_data) + compressor.flush()
    section = bytearray(512)
    section[: len(section_data)] = section_data

    return bytes(header + fat + directory + file_header + section)


def test_text_parser_reads_korean_lines_as_searchable_units(tmp_path: Path) -> None:
    document = tmp_path / "회의록.txt"
    document.write_text("첫 번째 줄\n\n예산 집행 계획을 확인한다.\n", encoding="utf-8")

    parsed = parse_file(document)

    assert [unit.text for unit in parsed.units] == [
        "첫 번째 줄",
        "예산 집행 계획을 확인한다.",
    ]
    assert [unit.location for unit in parsed.units] == ["본문", "본문"]
    assert [unit.line for unit in parsed.units] == [1, 3]


def test_docx_parser_reads_body_and_table_text(tmp_path: Path) -> None:
    document = tmp_path / "계획서.docx"
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>사업 추진 계획</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>예산 1억원</w:t></w:r></w:p>"
        "</w:tc></w:tr></w:tbl>"
        "</w:body>"
        "</w:document>"
    )
    with ZipFile(document, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)

    parsed = parse_file(document)

    assert [(unit.text, unit.location) for unit in parsed.units] == [
        ("사업 추진 계획", "본문"),
        ("예산 1억원", "표"),
    ]


def test_hwpx_parser_reads_sections_and_table_text(tmp_path: Path) -> None:
    document = tmp_path / "공문.hwpx"
    xml = (
        '<hs:sec xmlns:hs="urn:section" xmlns:hp="urn:paragraph">'
        "<hp:p><hp:run><hp:t>시행 계획</hp:t></hp:run></hp:p>"
        "<hp:tbl><hp:tr><hp:tc><hp:subList>"
        "<hp:p><hp:run><hp:t>담당 부서</hp:t></hp:run></hp:p>"
        "</hp:subList></hp:tc></hp:tr></hp:tbl>"
        "</hs:sec>"
    )
    with ZipFile(document, "w", ZIP_DEFLATED) as archive:
        archive.writestr("Contents/section0.xml", xml)

    parsed = parse_file(document)

    assert [(unit.text, unit.location) for unit in parsed.units] == [
        ("시행 계획", "본문"),
        ("담당 부서", "표"),
    ]


def test_pdf_parser_returns_text_with_page_numbers(tmp_path: Path) -> None:
    document = tmp_path / "report.pdf"
    document.write_bytes(_minimal_pdf("Budget execution plan"))

    parsed = parse_file(document)

    assert [(unit.text, unit.page) for unit in parsed.units] == [
        ("Budget execution plan", 1)
    ]
    assert parsed.page_count == 1
    assert parsed.has_page_info is True


def test_pdf_parser_reports_image_only_pdf_as_no_text(tmp_path: Path) -> None:
    document = tmp_path / "scan.pdf"
    document.write_bytes(_minimal_pdf(""))

    with pytest.raises(NoTextError, match="OCR"):
        parse_file(document)


def test_hwp_parser_reads_hwp5_body_text_without_hancom(tmp_path: Path) -> None:
    document = tmp_path / "공공문서.hwp"
    document.write_bytes(_minimal_hwp("행정 업무 계획"))

    parsed = parse_file(document)

    assert [(unit.text, unit.location) for unit in parsed.units] == [
        ("행정 업무 계획", "본문")
    ]


def test_hwp_parser_reports_protected_document_instead_of_hiding_it(
    tmp_path: Path,
) -> None:
    document = tmp_path / "보호문서.hwp"
    document.write_bytes(_minimal_hwp("비공개 내용", flags=2))

    with pytest.raises(ProtectedDocumentError, match="암호"):
        parse_file(document)


def test_parser_rejects_file_larger_than_configured_limit(tmp_path: Path) -> None:
    limits_type = getattr(parser_module, "ParserLimits", None)
    assert limits_type is not None
    document = tmp_path / "large.txt"
    document.write_text("크기 제한을 넘는 문서", encoding="utf-8")

    with pytest.raises(DocumentParseError, match="크기"):
        parse_file(document, limits=limits_type(max_file_bytes=8))


def test_docx_parser_rejects_oversized_xml_member(tmp_path: Path) -> None:
    limits_type = getattr(parser_module, "ParserLimits", None)
    assert limits_type is not None
    document = tmp_path / "large.docx"
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
        + ("반복" * 100)
        + "</w:t></w:r></w:p></w:body></w:document>"
    )
    with ZipFile(document, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)

    with pytest.raises(DocumentParseError, match="압축"):
        parse_file(
            document,
            limits=limits_type(max_archive_entry_bytes=128),
        )


def test_hwp_parser_rejects_oversized_decompressed_section(tmp_path: Path) -> None:
    limits_type = getattr(parser_module, "ParserLimits", None)
    assert limits_type is not None
    document = tmp_path / "compressed.hwp"
    document.write_bytes(_minimal_hwp("압축본문" * 100, flags=1))

    with pytest.raises(DocumentParseError, match="압축"):
        parse_file(
            document,
            limits=limits_type(max_decompressed_bytes=128),
        )


def test_hwp_parser_rejects_cyclic_directory_tree(tmp_path: Path) -> None:
    document = tmp_path / "cyclic.hwp"
    payload = bytearray(_minimal_hwp("순환 구조"))
    directory_offset = 512 + 512
    body_text_entry_offset = directory_offset + (2 * 128)
    struct.pack_into("<I", payload, body_text_entry_offset + 76, 2)
    document.write_bytes(payload)

    with pytest.raises(DocumentParseError, match="손상"):
        parse_file(document)


def test_hwp_parser_rejects_impossible_difat_count(tmp_path: Path) -> None:
    document = tmp_path / "difat-loop.hwp"
    payload = bytearray(_minimal_hwp("비정상 DIFAT"))
    struct.pack_into("<I", payload, 68, 0)
    struct.pack_into("<I", payload, 72, 1_000)
    struct.pack_into("<I", payload, 512 + 508, 0)
    document.write_bytes(payload)

    with pytest.raises(DocumentParseError, match="손상"):
        parse_file(document)


def test_parser_rejects_excessive_extracted_text(tmp_path: Path) -> None:
    limits_type = getattr(parser_module, "ParserLimits", None)
    assert limits_type is not None
    document = tmp_path / "text.txt"
    document.write_text("추출 문자 제한을 넘는 본문", encoding="utf-8")

    with pytest.raises(DocumentParseError, match="문자"):
        parse_file(
            document,
            limits=limits_type(max_extracted_characters=5),
        )

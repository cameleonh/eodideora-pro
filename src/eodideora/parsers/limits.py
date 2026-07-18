from dataclasses import dataclass
from zipfile import ZipFile, ZipInfo

from eodideora.parsers.errors import ResourceLimitError


@dataclass(frozen=True, slots=True)
class ParserLimits:
    max_file_bytes: int = 128 * 1024 * 1024
    max_archive_entry_bytes: int = 64 * 1024 * 1024
    max_decompressed_bytes: int = 64 * 1024 * 1024
    max_extracted_characters: int = 10_000_000
    max_pdf_pages: int = 20_000
    max_compression_ratio: int = 1_000


DEFAULT_LIMITS = ParserLimits()


def read_archive_member(
    archive: ZipFile,
    member: str | ZipInfo,
    limits: ParserLimits,
) -> bytes:
    info = archive.getinfo(member) if isinstance(member, str) else member
    if info.file_size > limits.max_archive_entry_bytes:
        raise ResourceLimitError(
            f"압축 문서 항목 크기가 제한을 넘었습니다: {info.filename}"
        )
    if (
        info.file_size > 1024 * 1024
        and info.file_size > max(info.compress_size, 1) * limits.max_compression_ratio
    ):
        raise ResourceLimitError(
            f"압축 문서의 압축률이 제한을 넘었습니다: {info.filename}"
        )
    return archive.read(info)

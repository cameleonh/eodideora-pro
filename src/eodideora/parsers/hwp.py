import struct
from dataclasses import dataclass

from eodideora.parsers.errors import CorruptDocumentError

FREE_SECTOR = 0xFFFFFFFF
END_OF_CHAIN = 0xFFFFFFFE
NO_STREAM = 0xFFFFFFFF
COMPOUND_SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    name: str
    entry_type: int
    left: int
    right: int
    child: int
    start: int
    size: int


class CompoundFile:
    def __init__(self, data: bytes) -> None:
        if len(data) < 512 or data[:8] != COMPOUND_SIGNATURE:
            raise CorruptDocumentError("올바른 HWP 5.x 복합 문서가 아닙니다.")
        self.data = data
        self.sector_size = 1 << struct.unpack_from("<H", data, 30)[0]
        self.mini_sector_size = 1 << struct.unpack_from("<H", data, 32)[0]
        self.mini_cutoff = struct.unpack_from("<I", data, 56)[0]
        self.fat = self._read_fat()
        directory_start = struct.unpack_from("<I", data, 48)[0]
        directory_data = self._read_regular_chain(directory_start)
        self.entries = self._read_directory(directory_data)
        if not self.entries:
            raise CorruptDocumentError("HWP 디렉터리를 읽을 수 없습니다.")
        self.paths = self._build_paths()
        self.mini_fat = self._read_mini_fat()
        root = self.entries[0]
        self.mini_stream = (
            self._read_regular_chain(root.start)[: root.size]
            if root.start not in {END_OF_CHAIN, FREE_SECTOR} and root.size
            else b""
        )

    def _sector(self, sector_id: int) -> bytes:
        offset = (sector_id + 1) * self.sector_size
        end = offset + self.sector_size
        if sector_id < 0 or end > len(self.data):
            raise CorruptDocumentError("HWP 섹터 범위가 올바르지 않습니다.")
        return self.data[offset:end]

    def _chain_ids(self, start: int, table: list[int]) -> list[int]:
        ids: list[int] = []
        seen: set[int] = set()
        current = start
        while current not in {END_OF_CHAIN, FREE_SECTOR}:
            if current >= len(table) or current in seen:
                raise CorruptDocumentError("HWP 섹터 연결 정보가 손상되었습니다.")
            seen.add(current)
            ids.append(current)
            current = table[current]
        return ids

    def _read_regular_chain(self, start: int) -> bytes:
        return b"".join(self._sector(sector) for sector in self._chain_ids(start, self.fat))

    def _read_fat(self) -> list[int]:
        fat_sector_count = struct.unpack_from("<I", self.data, 44)[0]
        fat_sector_ids = [
            value
            for value in struct.unpack_from("<109I", self.data, 76)
            if value != FREE_SECTOR
        ]
        next_difat = struct.unpack_from("<I", self.data, 68)[0]
        difat_count = struct.unpack_from("<I", self.data, 72)[0]
        available_sector_count = len(self.data) // self.sector_size - 1
        if (
            fat_sector_count > available_sector_count
            or difat_count > available_sector_count
        ):
            raise CorruptDocumentError("HWP FAT 개수 정보가 손상되었습니다.")
        entries_per_difat = self.sector_size // 4 - 1
        for _ in range(difat_count):
            sector = self._sector(next_difat)
            values = struct.unpack_from(f"<{entries_per_difat + 1}I", sector)
            fat_sector_ids.extend(value for value in values[:-1] if value != FREE_SECTOR)
            next_difat = values[-1]
        if len(fat_sector_ids) < fat_sector_count:
            raise CorruptDocumentError("HWP FAT 정보가 부족합니다.")
        fat: list[int] = []
        values_per_sector = self.sector_size // 4
        for sector_id in fat_sector_ids[:fat_sector_count]:
            fat.extend(struct.unpack_from(f"<{values_per_sector}I", self._sector(sector_id)))
        return fat

    def _read_directory(self, data: bytes) -> list[DirectoryEntry]:
        entries: list[DirectoryEntry] = []
        for offset in range(0, len(data) - 127, 128):
            name_length = struct.unpack_from("<H", data, offset + 64)[0]
            entry_type = data[offset + 66]
            if entry_type == 0 or name_length < 2:
                entries.append(DirectoryEntry("", 0, NO_STREAM, NO_STREAM, NO_STREAM, 0, 0))
                continue
            name = data[offset : offset + name_length - 2].decode("utf-16le", errors="replace")
            left, right, child = struct.unpack_from("<III", data, offset + 68)
            start = struct.unpack_from("<I", data, offset + 116)[0]
            size = struct.unpack_from("<Q", data, offset + 120)[0]
            entries.append(DirectoryEntry(name, entry_type, left, right, child, start, size))
        return entries

    def _build_paths(self) -> dict[str, DirectoryEntry]:
        paths: dict[str, DirectoryEntry] = {}
        visited: set[int] = set()

        def walk(index: int, prefix: str) -> None:
            if index == NO_STREAM:
                return
            if index >= len(self.entries) or index in visited:
                raise CorruptDocumentError(
                    "HWP 디렉터리 연결 정보가 손상되었습니다."
                )
            visited.add(index)
            entry = self.entries[index]
            walk(entry.left, prefix)
            path = f"{prefix}/{entry.name}" if prefix else entry.name
            if entry.entry_type in {1, 2}:
                paths[path] = entry
            if entry.entry_type == 1:
                walk(entry.child, path)
            walk(entry.right, prefix)

        walk(self.entries[0].child, "")
        return paths

    def _read_mini_fat(self) -> list[int]:
        start = struct.unpack_from("<I", self.data, 60)[0]
        count = struct.unpack_from("<I", self.data, 64)[0]
        if not count or start in {END_OF_CHAIN, FREE_SECTOR}:
            return []
        raw = self._read_regular_chain(start)[: count * self.sector_size]
        return list(struct.unpack_from(f"<{len(raw) // 4}I", raw))

    def read_stream(self, path: str) -> bytes:
        entry = self.paths.get(path)
        if entry is None or entry.entry_type != 2:
            raise CorruptDocumentError(f"HWP 스트림을 찾을 수 없습니다: {path}")
        if entry.size < self.mini_cutoff and self.mini_fat:
            chunks = []
            for sector in self._chain_ids(entry.start, self.mini_fat):
                offset = sector * self.mini_sector_size
                chunks.append(self.mini_stream[offset : offset + self.mini_sector_size])
            return b"".join(chunks)[: entry.size]
        return self._read_regular_chain(entry.start)[: entry.size]

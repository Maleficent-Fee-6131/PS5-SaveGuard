#!/usr/bin/env python3
"""Add files to the root directory of an exFAT image created with 64 KiB clusters.

Used to ship updater.elf (and relauncher.elf) inside the PS5 SaveGuard GUI exfat image.
Only contiguous free clusters in the cluster heap are allocated (NoFatChain flag); the
allocation bitmap and FAT are kept consistent. ASCII names only.
"""
from __future__ import annotations

import datetime
import struct
import sys
from pathlib import Path

CLUSTER_SIZE = 65536
# Set to a datetime for reproducible directory entry timestamps.
FIXED_TIME = None


class ExfatImage:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.f = self.path.open("r+b")
        self.f.seek(0)
        boot = self.f.read(512)
        if boot[3:11] != b"EXFAT   ":
            raise ValueError("not an exFAT image")
        self.fat_offset, self.fat_length, self.heap_offset, self.cluster_count, self.root_cluster = (
            struct.unpack_from("<IIIII", boot, 80))
        self.sector = 1 << boot[108]
        self.spc = 1 << boot[109]
        self.cluster_bytes = self.sector * self.spc
        if self.cluster_bytes != CLUSTER_SIZE:
            raise ValueError(f"expected {CLUSTER_SIZE} byte clusters, got {self.cluster_bytes}")

    def cluster_offset(self, cluster: int) -> int:
        return self.heap_offset * self.sector + (cluster - 2) * self.cluster_bytes

    def read_cluster(self, cluster: int) -> bytes:
        self.f.seek(self.cluster_offset(cluster))
        return self.f.read(self.cluster_bytes)

    def write_cluster(self, cluster: int, data: bytes) -> None:
        if len(data) > self.cluster_bytes:
            raise ValueError("cluster data too large")
        self.f.seek(self.cluster_offset(cluster))
        self.f.write(data)
        if len(data) < self.cluster_bytes:
            self.f.write(b"\0" * (self.cluster_bytes - len(data)))

    def fat_next(self, cluster: int) -> int:
        self.f.seek(self.fat_offset * self.sector + cluster * 4)
        return struct.unpack("<I", self.f.read(4))[0]

    def fat_set(self, cluster: int, value: int) -> None:
        self.f.seek(self.fat_offset * self.sector + cluster * 4)
        self.f.write(struct.pack("<I", value))

    def root_data(self) -> bytearray:
        data = bytearray()
        c = self.root_cluster
        seen = set()
        while 2 <= c < 0xFFFFFFF8 and c not in seen:
            seen.add(c)
            data += self.read_cluster(c)
            c = self.fat_next(c)
        return data

    def write_root(self, data: bytes) -> None:
        if len(data) > self.cluster_bytes:
            raise ValueError("root directory must fit in the contiguous root cluster")
        self.write_cluster(self.root_cluster, data)

    def bitmap_info(self, root: bytes):
        for i in range(0, len(root), 32):
            e = root[i:i + 32]
            if e[0] == 0x81:
                first = struct.unpack_from("<I", e, 20)[0]
                size = struct.unpack_from("<Q", e, 24)[0]
                return first, size
        raise ValueError("allocation bitmap entry not found")

    def read_bitmap(self, first: int, size: int) -> bytearray:
        data = bytearray()
        c = first
        remaining = size
        while remaining > 0:
            chunk = self.read_cluster(c)[:min(self.cluster_bytes, remaining)]
            data += chunk
            remaining -= len(chunk)
            c = self.fat_next(c)
        return data

    def write_bitmap(self, first: int, size: int, bitmap: bytes) -> None:
        c = first
        pos = 0
        while pos < size:
            chunk = bytes(bitmap[pos:pos + self.cluster_bytes])
            self.write_cluster(c, chunk)
            pos += len(chunk)
            c = self.fat_next(c)

    def alloc_contiguous(self, bitmap: bytearray, count: int) -> int:
        run = 0
        for c in range(2, self.cluster_count + 2):
            i = c - 2
            used = bitmap[i // 8] & (1 << (i % 8))
            run = 0 if used else run + 1
            if run == count:
                start = c - count + 1
                for cid in range(start, c + 1):
                    j = cid - 2
                    bitmap[j // 8] |= 1 << (j % 8)
                    self.fat_set(cid, 0xFFFFFFFF)
                return start
        raise RuntimeError("no contiguous free clusters in image")

    @staticmethod
    def _checksum16(data: bytes) -> int:
        s = 0
        for byte in data:
            s = ((s >> 1) | ((s & 1) << 15))
            s = (s + byte) & 0xFFFF
        return s

    def _entry(self, name: str, first: int, length: int) -> bytes:
        if not name.isascii() or not 1 <= len(name) <= 255 or any(c in name for c in '\\/:*?"<>|'):
            raise ValueError(f"invalid exFAT file name: {name!r}")
        raw = name.encode("utf-16le")
        chunks = [raw[i:i + 30] for i in range(0, len(raw), 30)]
        primary = bytearray(32)
        primary[0] = 0x85
        primary[1] = 1 + len(chunks)
        struct.pack_into("<H", primary, 4, 0x20)  # archive attribute
        now = FIXED_TIME or datetime.datetime.now(datetime.timezone.utc)
        dos = ((now.year - 1980) << 25) | (now.month << 21) | (now.day << 16) | (now.hour << 11) | (now.minute << 5) | (now.second // 2)
        struct.pack_into("<III", primary, 8, dos, dos, dos)
        primary[22:25] = b"\x80" * 3  # UTC offset valid, 0
        stream = bytearray(32)
        stream[0] = 0xC0
        stream[1] = 0x03  # allocation possible + NoFatChain (contiguous)
        stream[3] = len(name)
        struct.pack_into("<H", stream, 4, self._checksum16(name.upper().encode("utf-16le")))
        struct.pack_into("<Q", stream, 8, length)
        struct.pack_into("<I", stream, 20, first)
        struct.pack_into("<Q", stream, 24, length)
        names = []
        for ch in chunks:
            ne = bytearray(32)
            ne[0] = 0xC1
            ne[2:2 + len(ch)] = ch
            names.append(bytes(ne))
        blob = bytearray(primary + stream + b"".join(names))
        struct.pack_into("<H", blob, 2, self._checksum16(bytes(blob[:2]) + bytes(blob[4:])))
        return bytes(blob)

    def add_file(self, source: Path, name: str) -> None:
        data = Path(source).read_bytes()
        root = self.root_data()
        # existing regular-file names
        idx = 0
        while idx + 32 <= len(root):
            e = root[idx:idx + 32]
            t = e[0]
            if t == 0:
                break
            if t == 0x85:
                secs = e[1]
                stream = root[idx + 32:idx + 64]
                chars = stream[3]
                nlen = (chars + 14) // 15
                raw = b""
                for k in range(nlen):
                    fe = root[idx + 64 + k * 32:idx + 64 + (k + 1) * 32]
                    raw += fe[2:32]
                fname = raw[:chars * 2].decode("utf-16le", "replace")
                if fname.lower() == name.lower():
                    raise ValueError(f"{name} already exists in image")
                idx += 32 * (1 + secs)
                continue
            idx += 32
        end = idx
        bitmap_first, bitmap_size = self.bitmap_info(root)
        bitmap = self.read_bitmap(bitmap_first, bitmap_size)
        clusters = (len(data) + self.cluster_bytes - 1) // self.cluster_bytes
        first = self.alloc_contiguous(bitmap, clusters) if clusters else 0
        if clusters:
            for k in range(clusters):
                chunk = data[k * self.cluster_bytes:(k + 1) * self.cluster_bytes]
                self.write_cluster(first + k, chunk)
        entry = self._entry(name, first, len(data))
        if end + len(entry) + 32 > len(root):
            raise ValueError("root directory has no room for " + name)
        newroot = bytearray(root)
        newroot[end:end + len(entry)] = entry
        newroot[end + len(entry):end + len(entry) + 32] = b"\0" * 32
        self.write_root(bytes(newroot))
        self.write_bitmap(bitmap_first, bitmap_size, bytes(bitmap))
        # update percent-in-use bytes in both boot sectors (optional informational value)
        used = sum(1 for c in range(2, self.cluster_count + 2)
                   if bitmap[(c - 2) // 8] & (1 << ((c - 2) % 8)))
        pct = min(100, (100 * used) // self.cluster_count)
        for base in (0, 12 * self.sector):
            self.f.seek(base + 112)
            self.f.write(bytes([pct]))
        self.f.flush()

    def close(self) -> None:
        self.f.close()


def add_files(image: Path | str, files: list[tuple[Path | str, str]]) -> None:
    img = ExfatImage(Path(image))
    try:
        for src, name in files:
            img.add_file(Path(src), name)
    finally:
        img.close()


if __name__ == "__main__":
    if len(sys.argv) < 4 or len(sys.argv) % 2 != 0:
        raise SystemExit("usage: exfat_add.py <image.exfat> <file> <name> [<file> <name> ...]")
    add_files(sys.argv[1], [(sys.argv[i], sys.argv[i + 1]) for i in range(2, len(sys.argv), 2)])
    print("added files to", sys.argv[1])

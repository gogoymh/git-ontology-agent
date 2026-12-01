"""Objects git keeps in packs (after `git gc`), read by Python with the standard library only.

A pack is `objects/pack/pack-<sha>.pack` with its index `pack-<sha>.idx` (version 2, what git writes by
default). An entry is whole (commit, tree, blob, tag) or a delta against another object: OFS_DELTA names its
base by offset in the same pack, REF_DELTA by sha. Every object read is hashed again, so a wrong read raises
instead of returning bytes git would not give. Anything else (an index version 1, a pack version git does not
write, alternates) raises PackError and the caller asks git.
"""
from __future__ import annotations

import glob
import hashlib
import mmap
import os
import struct
import zlib
from typing import Callable, Dict, List, Optional, Tuple

from . import log

_log = log.get("pack")
_KINDS = {1: "commit", 2: "tree", 3: "blob", 4: "tag"}
_OFS_DELTA, _REF_DELTA = 6, 7
_IDX_MAGIC = b"\377tOc"


class PackError(Exception):
    """A pack Python does not read; git does."""


class _Pack:
    def __init__(self, idx_path: str):
        self.name = os.path.basename(idx_path)
        self._files = []
        self.idx = self._map(idx_path)
        if self.idx[:4] != _IDX_MAGIC or struct.unpack(">I", self.idx[4:8])[0] != 2:
            self.close()
            raise PackError(f"{self.name}: not an index version 2")
        self.count = struct.unpack(">I", self.idx[8 + 255 * 4:8 + 256 * 4])[0]
        self.pack = self._map(idx_path[:-4] + ".pack")
        if self.pack[:4] != b"PACK" or struct.unpack(">I", self.pack[4:8])[0] not in (2, 3):
            self.close()
            raise PackError(f"{self.name}: not a pack version 2 or 3")
        self._shas = 8 + 256 * 4
        self._offsets = self._shas + self.count * 24  # after the shas and their CRC32s
        self._large = self._offsets + self.count * 4

    def _map(self, path: str) -> mmap.mmap:
        with open(path, "rb") as f:
            m = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        self._files.append(m)
        return m

    def close(self) -> None:
        for m in self._files:
            m.close()
        self._files = []

    def find(self, sha: bytes) -> Optional[int]:
        """The offset of `sha` (20 raw bytes) in the pack, by the index's fan-out table and a binary search."""
        b = sha[0]
        lo = struct.unpack(">I", self.idx[4 + b * 4:8 + b * 4])[0] if b else 0
        hi = struct.unpack(">I", self.idx[8 + b * 4:12 + b * 4])[0]
        idx, base = self.idx, self._shas
        while lo < hi:
            mid = (lo + hi) // 2
            got = idx[base + mid * 20:base + mid * 20 + 20]
            if got < sha:
                lo = mid + 1
            elif got > sha:
                hi = mid
            else:
                off = struct.unpack(">I", idx[self._offsets + mid * 4:self._offsets + mid * 4 + 4])[0]
                if off & 0x80000000:  # packs over 2 GiB keep the offset in the 64-bit table
                    at = self._large + (off & 0x7FFFFFFF) * 8
                    off = struct.unpack(">Q", idx[at:at + 8])[0]
                return off
        return None

    def entry(self, off: int) -> Tuple[int, int, object, int]:
        """(type, inflated size, delta base: offset or 20-byte sha or None, where the zlib data starts)."""
        pack = self.pack
        c = pack[off]
        kind, size, shift, pos = (c >> 4) & 7, c & 15, 4, off + 1
        while c & 0x80:
            c = pack[pos]
            size |= (c & 0x7F) << shift
            shift += 7
            pos += 1
        base: object = None
        if kind == _OFS_DELTA:
            c = pack[pos]
            back = c & 0x7F
            pos += 1
            while c & 0x80:
                c = pack[pos]
                back = ((back + 1) << 7) | (c & 0x7F)
                pos += 1
            if not 0 < back <= off:
                raise PackError(f"{self.name}: delta at {off} points outside the pack")
            base = off - back
        elif kind == _REF_DELTA:
            base = bytes(pack[pos:pos + 20])
            pos += 20
        elif kind not in _KINDS:
            raise PackError(f"{self.name}: unknown object type {kind} at {off}")
        return kind, size, base, pos

    def inflate(self, pos: int, size: int) -> bytes:
        d = zlib.decompressobj()
        out, step = [], max(size + 64, 4096)
        got = 0
        while True:
            chunk = self.pack[pos:pos + step]
            if not chunk:
                break
            pos += len(chunk)
            data = d.decompress(chunk)
            out.append(data)
            got += len(data)
            if d.eof:
                break
        data = b"".join(out)
        if not d.eof or len(data) != size:
            raise PackError(f"{self.name}: object data is {len(data)} bytes, its header says {size}")
        return data


def apply_delta(base: bytes, delta: bytes) -> bytes:
    """Rebuild an object from its base and a git delta: copy ranges of the base and insert new bytes."""
    def varint(i: int) -> Tuple[int, int]:
        val = shift = 0
        while True:
            c = delta[i]
            i += 1
            val |= (c & 0x7F) << shift
            shift += 7
            if not c & 0x80:
                return val, i
    src, i = varint(0)
    dst, i = varint(i)
    if src != len(base):
        raise PackError(f"delta expects a base of {src} bytes, got {len(base)}")
    out, n = [], len(delta)
    while i < n:
        c = delta[i]
        i += 1
        if c & 0x80:
            off = size = 0
            for bit in range(4):
                if c & (1 << bit):
                    off |= delta[i] << (8 * bit)
                    i += 1
            for bit in range(3):
                if c & (0x10 << bit):
                    size |= delta[i] << (8 * bit)
                    i += 1
            size = size or 0x10000
            if off + size > len(base):
                raise PackError("delta copies past the end of its base")
            out.append(base[off:off + size])
        elif c:
            out.append(delta[i:i + c])
            i += c
        else:
            raise PackError("delta has a reserved zero instruction")
    data = b"".join(out)
    if len(data) != dst:
        raise PackError(f"delta made {len(data)} bytes, expected {dst}")
    return data


class Packs:
    """Every pack of one `objects/pack` folder, mapped until close(). `loose(sha)` reads a REF_DELTA base that
    sits outside the packs."""

    def __init__(self, folder: str, loose: Callable[[str], Optional[Tuple[str, bytes]]]):
        self.folder, self._loose = folder, loose
        self._packs: Optional[List[_Pack]] = None
        self._seen: Tuple[str, ...] = ()
        self._bases: Dict[Tuple[str, int], Tuple[str, bytes]] = {}  # delta bases already rebuilt

    def close(self) -> None:
        for p in self._packs or ():
            p.close()
        self._packs, self._bases = None, {}

    def _open(self, rescan: bool = False) -> List[_Pack]:
        names = tuple(sorted(glob.glob(os.path.join(glob.escape(self.folder), "pack-*.idx"))))
        if self._packs is not None and (not rescan or names == self._seen):
            return self._packs
        self.close()
        packs = []
        try:
            for name in names:
                if os.path.exists(name[:-4] + ".pack"):
                    packs.append(_Pack(name))
        except BaseException:
            for p in packs:
                p.close()
            raise
        # newest first, as git looks them up
        packs.sort(key=lambda p: -os.path.getmtime(os.path.join(self.folder, p.name)))
        self._packs, self._seen = packs, names
        _log.debug("mapped %d pack(s) in %s", len(packs), self.folder)
        return packs

    def read(self, sha: str) -> Optional[Tuple[str, bytes]]:
        """(type, content) of `sha`, or None when no pack holds it. PackError when a pack is not one we read."""
        raw = bytes.fromhex(sha)
        for rescan in (False, True):  # a `git gc` meanwhile writes new packs and removes the old ones
            for pack in self._open(rescan):
                off = pack.find(raw)
                if off is not None:
                    kind, data = self._at(pack, off)
                    if hashlib.sha1(b"%s %d\0" % (kind.encode("ascii"), len(data)) + data).hexdigest() != sha:
                        raise PackError(f"{pack.name}: object at {off} does not hash to {sha}")
                    return kind, data
        return None

    def _at(self, pack: _Pack, off: int) -> Tuple[str, bytes]:
        """The object at `off`: walk the delta chain down to a whole object, then apply the deltas upward."""
        chain: List[bytes] = []
        seen = set()
        while True:
            hit = self._bases.get((pack.name, off))
            if hit is not None:
                kind, data = hit
                break
            if off in seen:
                raise PackError(f"{pack.name}: delta chain loops at {off}")
            seen.add(off)
            kind_no, size, base, pos = pack.entry(off)
            body = pack.inflate(pos, size)
            if kind_no in _KINDS:
                kind, data = _KINDS[kind_no], body
                break
            chain.append(body)
            if kind_no == _OFS_DELTA:
                off = base  # type: ignore[assignment]
                continue
            where = self._find(base)  # type: ignore[arg-type]
            if where is not None:
                pack, off = where
                continue
            got = self._loose(base.hex())  # type: ignore[union-attr]
            if got is None:
                raise PackError(f"{pack.name}: delta base {base.hex()} not found")  # type: ignore[union-attr]
            kind, data = got
            break
        if chain:
            if len(self._bases) >= 64:
                self._bases.clear()
            self._bases[(pack.name, off)] = (kind, data)  # the bottom base: siblings share it
        for delta in reversed(chain):
            data = apply_delta(data, delta)
        return kind, data

    def _find(self, raw: bytes) -> Optional[Tuple[_Pack, int]]:
        for pack in self._packs or ():
            off = pack.find(raw)
            if off is not None:
                return pack, off
        return None

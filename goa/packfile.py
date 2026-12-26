"""Objects git keeps in packs (after `git gc`), read by Python with the standard library only.

A pack is `objects/pack/pack-<sha>.pack` with its index `pack-<sha>.idx` (version 2, what git writes by
default). An entry is whole (commit, tree, blob, tag) or a delta against another object: OFS_DELTA names its
base by offset in the same pack, REF_DELTA by sha. Every object read is hashed again, so a wrong read raises
instead of returning bytes git would not give. Anything else (an index version 1, a pack version git does not
write, alternates) raises PackError and the caller asks git.

Python writes packs too: pack_loose() bundles the loose objects of a long conversation into one pack with its
version 2 index, the files `git index-pack` would make, so the conversation keeps two files instead of one per
object and needs no `git gc`. Every version of state.yaml holds the whole state, so an older version is kept as a
REF_DELTA against the next newer one: what is read most, the newest, is whole, and no chain is longer than _CHAIN.
"""
from __future__ import annotations

import glob
import hashlib
import mmap
import os
import struct
import tempfile
import time
import zlib
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import log

_log = log.get("pack")
_KINDS = {1: "commit", 2: "tree", 3: "blob", 4: "tag"}
_KIND_NO = {name: no for no, name in _KINDS.items()}
_OFS_DELTA, _REF_DELTA = 6, 7
_IDX_MAGIC = b"\377tOc"
LOOSE_LIMIT = 256  # loose objects a conversation may pile up before they are bundled into a pack; 0 never packs
_INDEX_WHOLE = 4 << 20  # an index up to this size is read at once, and a pack up to _PACK_WHOLE; what is larger is read in
_PACK_WHOLE = 1 << 16  # pieces, not mapped: Python syncs the disk at every mmap on macOS (7 ms)
_PIECE = 1 << 13
_CHAIN = 32  # versions of one file kept as deltas in a row before one is whole again
_DELTA_MIN = 512  # a smaller file is kept whole
_FOLD = 2  # a pack this module wrote that holds under this many times the objects being packed is folded into the new pack
_PACK_FILES = {".pack", ".idx", ".rev"}  # a pack with anything else next to it (.keep, .bitmap, .mtimes) stays
_GC_STALE_S = 12 * 3600  # how long git itself believes a gc.pid


class PackError(Exception):
    """A pack Python does not read; git does."""


class _Pieces:
    """The bytes of a file by position, like `bytes`, of which only the piece last asked for is in memory."""

    def __init__(self, fd: int):
        self._fd, self._size, self._piece = -1, os.fstat(fd).st_size, (0, b"")
        self._fd = os.dup(fd)

    def __len__(self) -> int:
        return self._size

    def __getitem__(self, at: Any) -> Any:
        a, b, _ = at.indices(self._size) if isinstance(at, slice) else (at, at + 1, 1)
        if not isinstance(at, slice) and not 0 <= at < self._size:
            raise IndexError(at)
        start, data = self._piece   # taken once: another thread may put its own piece there
        if not start <= a <= b <= start + len(data):
            start, data = a, b""
            while len(data) < b - a or not data and b > a:   # a read may give less than asked for
                more = os.pread(self._fd, max(b - a, _PIECE) - len(data), a + len(data))
                if not more:
                    break
                data += more
            self._piece = (start, data if len(data) <= _PIECE else b"")
        return data[a - start:b - start] if isinstance(at, slice) else data[a - start]

    def close(self) -> None:
        fd, self._fd = self._fd, -1
        if fd >= 0:
            os.close(fd)

    __del__ = close


class _Pack:
    def __init__(self, idx_path: str):
        self.name = os.path.basename(idx_path)
        self._files = []
        self.idx = self._map(idx_path, _INDEX_WHOLE)
        if self.idx[:4] != _IDX_MAGIC or struct.unpack(">I", self.idx[4:8])[0] != 2:
            self.close()
            raise PackError(f"{self.name}: not an index version 2")
        self._fan = (0, *struct.unpack(">256I", self.idx[8:8 + 256 * 4]))   # how many shas start below each byte
        self.count = self._fan[256]
        self.pack = self._map(idx_path[:-4] + ".pack", _PACK_WHOLE)
        if self.pack[:4] != b"PACK" or struct.unpack(">I", self.pack[4:8])[0] not in (2, 3):
            self.close()
            raise PackError(f"{self.name}: not a pack version 2 or 3")
        self._shas = 8 + 256 * 4
        self._offsets = self._shas + self.count * 24  # after the shas and their CRC32s
        self._large = self._offsets + self.count * 4

    def _map(self, path: str, whole: int) -> Any:
        with open(path, "rb") as f:
            if os.fstat(f.fileno()).st_size <= whole:
                return f.read()
            m = _Pieces(f.fileno()) if hasattr(os, "pread") else mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        self._files.append(m)
        return m

    def close(self) -> None:
        for m in self._files:
            m.close()
        self._files = []

    def find(self, sha: bytes) -> Optional[int]:
        """The offset of `sha` (20 raw bytes) in the pack, by the index's fan-out table and a binary search."""
        lo, hi = self._fan[sha[0]], self._fan[sha[0] + 1]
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
        data = d.decompress(self.pack[pos:pos + size + 64])   # what nearly every object takes
        if d.eof and len(data) == size:
            return data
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
        if self._packs is not None and not rescan:
            return self._packs  # the folder is listed once per mapping, not once per object
        names = tuple(sorted(glob.glob(os.path.join(glob.escape(self.folder), "pack-*.idx"))))
        if self._packs is not None and names == self._seen:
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

    def read(self, sha: str, rescan: bool = True) -> Optional[Tuple[str, bytes]]:
        """(type, content) of `sha`, or None when no pack holds it. PackError when a pack is not one we read.
        Without `rescan` a miss is final for the packs mapped now: the folder is not listed again."""
        raw = bytes.fromhex(sha)
        # a `git gc` meanwhile writes new packs and removes the old ones: a miss looks at the folder again
        for again in ((False, True) if rescan else (False,)):
            for pack in self._open(again):
                off = pack.find(raw)
                if off is not None:
                    kind, data = self._at(pack, off)
                    if hashlib.sha1(b"%s %d\0" % (kind.encode("ascii"), len(data)) + data).hexdigest() != sha:
                        raise PackError(f"{pack.name}: object at {off} does not hash to {sha}")
                    return kind, data
        return None

    def commit(self, raw: bytes) -> Optional[bytes]:
        """The content of a commit GOA packed: whole and small, as opening a long conversation reads hundreds of them.
        None for anything else, which `read` answers."""
        for pack in self._packs or ():
            off = pack.find(raw)
            if off is None:
                continue
            a, b = pack.pack[off:off + 2] if off + 2 <= len(pack.pack) else (0, 0)
            if a & 0xF0 != 0x90 or b & 0x80:   # a commit whose size takes two bytes
                return None
            size, d = a & 15 | b << 4, zlib.decompressobj()
            try:
                data = d.decompress(pack.pack[off + 2:off + 66 + size])
            except zlib.error:   # damaged: `read` says so
                return None
            whole = d.eof and len(data) == size and hashlib.sha1(b"commit %d\0" % size + data).digest() == raw
            return data if whole else None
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


# --- writing ------------------------------------------------------------------------------------------------
def loose_over(objects: str, limit: int) -> List[str]:
    """The shas of the loose objects under `objects` when more than `limit` have piled up, else [].
    Shas spread evenly over the 256 fan-out folders, so far fewer folders than `limit` objects would fill
    means there are fewer objects: then no folder is listed, and opening a short conversation costs one
    listdir instead of one per folder.

    macOS counts a folder's entries in its link count: where the first folders show that, a stat of each, a tenth
    of a listing, tells there are too few."""
    try:
        dirs = [d for d in os.listdir(objects) if len(d) == 2]
    except OSError:
        return []
    if len(dirs) < 0.9 * 256 * (1 - (255 / 256) ** limit):  # the folders `limit` objects fill, less a margin
        return []
    try:
        paths = [os.path.join(objects, d) for d in dirs]
        links = [os.stat(p).st_nlink - 2 for p in paths[:4]]
        if min(links, default=0) > 0 and links == [len(os.listdir(p)) for p in paths[:4]] and \
                sum(links) + sum(os.stat(p).st_nlink - 2 for p in paths[4:]) <= limit:
            return []
    except OSError:
        pass
    shas: List[str] = []
    for d in sorted(dirs):
        try:
            shas += [d + f for f in os.listdir(os.path.join(objects, d)) if len(f) == 38]
        except OSError:
            pass
    return shas if len(shas) > limit else []


def _read_loose(path: str, sha: str) -> Optional[Tuple[str, bytes]]:
    """(type, content) of a loose object file that hashes to its name; None for anything else."""
    try:
        with open(path, "rb") as f:
            raw = zlib.decompress(f.read())
    except (OSError, zlib.error):
        return None
    head, _, data = raw.partition(b"\0")
    kind = head.partition(b" ")[0].decode("ascii", "replace")
    if kind not in _KIND_NO or hashlib.sha1(raw).hexdigest() != sha:
        return None
    return kind, data


def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _copy(off: int, size: int) -> bytes:
    """The delta instructions that copy `size` bytes of the base from `off`, at most 64 KiB each as git writes them."""
    out = bytearray()
    while size:
        n = min(size, 0x10000)
        op, args = 0x80, bytearray()
        for bit in range(4):
            if off >> 8 * bit & 0xFF:
                op |= 1 << bit
                args.append(off >> 8 * bit & 0xFF)
        for bit in range(2):   # 64 KiB is written as a size of zero
            if n & 0xFFFF and n >> 8 * bit & 0xFF:
                op |= 0x10 << bit
                args.append(n >> 8 * bit & 0xFF)
        out.append(op)
        out += args
        off, size = off + n, size - n
    return bytes(out)


def _same(a: bytes, b: bytes) -> int:
    """How many bytes `a` and `b` begin with alike."""
    lo, hi = 0, min(len(a), len(b))
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if a[lo:mid] == b[lo:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def make_delta(base: bytes, data: bytes) -> bytes:
    """A git delta that makes `data` out of `base`, two versions of one text: what the base has is copied in runs as long
    as they go, and of a line that changed only the bytes between its unchanged ends are new."""
    ops: List[Tuple[int, int, bytes]] = []   # (offset, size, b"") copies; (-1, 0, bytes) is new
    starts: Optional[Dict[bytes, int]] = None   # a line of the base -> where it is

    def put(off: int, size: int) -> None:
        if ops and ops[-1][0] >= 0 and ops[-1][0] + ops[-1][1] == off:
            ops[-1] = (ops[-1][0], ops[-1][1] + size, b"")
        elif size:
            ops.append((off, size, b""))

    def new(part: bytes) -> None:
        if ops and ops[-1][0] < 0:
            ops[-1] = (-1, 0, ops[-1][2] + part)
        elif part:
            ops.append((-1, 0, part))
    at = pos = 0   # both at the start of a line: what is expected next in the base, and what is to be made
    while pos < len(data):
        n = _same(base[at:], data[pos:])
        whole = n if pos + n == len(data) else base.rfind(b"\n", at, at + n) + 1 - at
        if whole > 0:   # the lines that are the same from here on
            put(at, whole)
            at, pos = at + whole, pos + whole
            continue
        end = data.find(b"\n", pos) + 1 or len(data)
        line = data[pos:end]
        if starts is None:
            starts, k = {}, 0
            for x in base.split(b"\n"):
                starts.setdefault(x + b"\n", k)
                k += len(x) + 1
        found = starts.get(line)
        if found is not None and base[found:found + len(line)] == line:
            put(found, len(line))
            at = found + len(line)
        else:
            old = base[at:base.find(b"\n", at) + 1 or len(base)]
            head = _same(old, line)
            tail = _same(old[head:][::-1], line[head:][::-1])
            head, tail = head if head > 7 else 0, tail if tail > 7 else 0
            if head:
                put(at, head)
            new(line[head:len(line) - tail])
            if tail:
                put(at + len(old) - tail, tail)
            at += len(old) if head or tail else 0
        pos = end
    out = [_varint(len(base)), _varint(len(data))]
    for off, size, part in ops:
        if off >= 0:
            out.append(_copy(off, size))
        for i in range(0, len(part), 127):
            out.append(bytes((len(part[i:i + 127]),)) + part[i:i + 127])
    return b"".join(out)


def _entry(kind: str, data: bytes, base: bytes = b"") -> bytes:
    """A pack entry: type and size in the variable-length header, then the deflated content. With `base`, a sha,
    `data` is a delta against that object."""
    size = len(data)
    c, size = ((_REF_DELTA if base else _KIND_NO[kind]) << 4) | (size & 15), size >> 4
    head = bytearray()
    while size:
        head.append(c | 0x80)
        c, size = size & 0x7F, size >> 7
    head.append(c)
    return bytes(head) + base + zlib.compress(data)


def _is_blob(path: str) -> bool:
    """Whether a loose object file starts as a blob does; the rest of it is not read."""
    try:
        with open(path, "rb") as f:
            return zlib.decompressobj().decompress(f.read(1024), 5) == b"blob "
    except (OSError, zlib.error):
        return False


def _files_of(tree: bytes) -> List[Tuple[bytes, bytes]]:
    """(name, sha) of every entry of a tree."""
    out, i = [], 0
    while i < len(tree):
        end = tree.index(b"\0", i)
        out.append((tree[i:end].partition(b" ")[2], tree[end + 1:end + 21]))
        i = end + 21
    return out


def _entries(paths: Dict[bytes, str]) -> Tuple[Dict[bytes, bytes], Dict[bytes, bytes]]:
    """The pack entry of every loose object of `paths` (raw sha to file) that reads as its name says, and the base of
    each one that is a delta. A base stands right before what is made from it. Two versions of a file are held at a time."""
    new: Dict[bytes, bytes] = {}
    bases: Dict[bytes, bytes] = {}
    names: Dict[bytes, bytes] = {}
    blobs = {raw for raw, path in paths.items() if _is_blob(path)}

    def read(raw: bytes) -> Optional[Tuple[str, bytes]]:
        got = _read_loose(paths[raw], raw.hex())
        if got is None:
            _log.warning("loose object %s does not read as %s: left alone", paths[raw], raw.hex())
        return got

    def written(raw: bytes) -> int:
        try:
            return os.stat(paths[raw]).st_mtime_ns
        except OSError:
            return 0
    for raw in paths:
        got = read(raw) if raw not in blobs else None
        if got is not None:
            new[raw] = _entry(*got)
            if got[0] == "tree":
                names.update((sha, name) for name, sha in _files_of(got[1]) if sha in blobs)
    last, whole, name, depth = b"", b"", None, 0   # the object before in this order: the next newer version
    for raw in sorted(blobs, key=lambda x: (names.get(x, b""), -written(x), x)):
        got = read(raw)
        if got is None:
            continue
        kind, data = got
        delta = b""
        if last and name is not None and names.get(raw) == name and depth < _CHAIN and len(data) >= _DELTA_MIN:
            delta = make_delta(whole, data)
        if delta and len(delta) * 4 < len(data):
            new[raw], bases[raw], depth = _entry(kind, delta, last), last, depth + 1
        else:
            new[raw], depth = _entry(kind, data), 0
        last, whole, name = raw, data, names.get(raw)
    return new, bases


def write_pack(folder: str, shas: List[bytes], body: Callable[[bytes], bytes]) -> Tuple[str, List[int]]:
    """Write pack-<checksum>.pack (version 2) and its version 2 index for `shas` (raw, sorted), `body(sha)`
    giving each whole entry: byte for byte the index `git index-pack` makes for that pack. Both files reach
    the disk before they get their names, the pack first, because readers find a pack by its index.
    Returns the index path and the offset of each entry."""
    n, tmps = len(shas), []
    try:
        fd, tmp = tempfile.mkstemp(prefix="tmp_pack_", dir=folder)  # git clears stale tmp_* files itself
        tmps.append(tmp)
        total, offsets, crcs, off = hashlib.sha1(), [], [], 12
        with os.fdopen(fd, "wb") as f:
            head = b"PACK" + struct.pack(">II", 2, n)
            f.write(head)
            total.update(head)
            for sha in shas:
                data = body(sha)
                offsets.append(off)
                crcs.append(zlib.crc32(data))
                f.write(data)
                total.update(data)
                off += len(data)
            f.write(total.digest())
            f.flush()
            os.fsync(f.fileno())
        fan = [0] * 256
        for sha in shas:
            fan[sha[0]] += 1
        for i in range(1, 256):
            fan[i] += fan[i - 1]
        small, large = [], []
        for o in offsets:  # an offset past 2 GiB sits in the 64-bit table, its slot there flagged by the top bit
            small.append(o if o < 0x80000000 else 0x80000000 | len(large))
            if o >= 0x80000000:
                large.append(o)
        idx = b"".join([_IDX_MAGIC, struct.pack(">I", 2), struct.pack(">256I", *fan), b"".join(shas),
                        struct.pack(">%dI" % n, *crcs), struct.pack(">%dI" % n, *small),
                        struct.pack(">%dQ" % len(large), *large), total.digest()])
        fd, tmp = tempfile.mkstemp(prefix="tmp_idx_", dir=folder)
        tmps.append(tmp)
        with os.fdopen(fd, "wb") as f:
            f.write(idx + hashlib.sha1(idx).digest())
            f.flush()
            os.fsync(f.fileno())
        name = os.path.join(folder, "pack-" + total.hexdigest())
        for tmp, ext in zip(tmps, (".pack", ".idx")):
            os.chmod(tmp, 0o444)
            os.replace(tmp, name + ext)
        return name + ".idx", offsets
    finally:
        for tmp in tmps:
            if os.path.exists(tmp):
                os.unlink(tmp)


def _whole(p: _Pack, path: str) -> Optional[List[Tuple[bytes, int, int, int]]]:
    """(sha, start, end, CRC32) of every entry of a pack this module could have written: whole objects, or entries in
    the order of their shas (git does not write them so) with deltas that name a base of the same pack by its sha,
    and nothing but its .pack, .idx and .rev on disk. None for any other pack (git's deltas, .keep, .bitmap, a cruft
    pack's .mtimes, over 2 GiB): that one stays as git made it."""
    if {os.path.splitext(f)[1] for f in glob.glob(glob.escape(path[:-4]) + ".*")} - _PACK_FILES:
        return None
    n = p.count
    try:
        offs = struct.unpack(">%dI" % n, p.idx[p._offsets:p._offsets + 4 * n])
        crcs = struct.unpack(">%dI" % n, p.idx[p._shas + 20 * n:p._shas + 24 * n])
        if any(o & 0x80000000 for o in offs):
            return None
        deltas = [o for o in offs if (p.pack[o] >> 4) & 7 not in _KINDS]
        if deltas and (any(a >= b for a, b in zip(offs, offs[1:])) or
                       any((p.pack[o] >> 4) & 7 != _REF_DELTA or p.find(p.entry(o)[2]) is None for o in deltas)):  # type: ignore[arg-type]
            return None
    except (struct.error, IndexError, PackError) as e:  # an index cut short: git's to judge
        _log.debug("pack %s is not folded: %s", p.name, e)
        return None
    order = sorted(range(n), key=offs.__getitem__)
    ends = dict(zip(order, [offs[i] for i in order[1:]] + [len(p.pack) - 20]))
    return [(bytes(p.idx[p._shas + 20 * i:p._shas + 20 * i + 20]), offs[i], ends[i], crcs[i]) for i in range(n)]


def _gc_lock(gitdir: str) -> Optional[str]:
    """Take `gc.pid` as `git gc` does (pid and host name inside), so git and other GOA processes leave the
    packs alone meanwhile. None when someone holds it; one older than 12 hours is stale, as it is for git."""
    path = os.path.join(gitdir, "gc.pid")
    try:
        if time.time() - os.path.getmtime(path) <= _GC_STALE_S:
            return None
        os.unlink(path)
    except OSError:
        pass
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except OSError:
        return None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("%d %s" % (os.getpid(), os.uname().nodename if hasattr(os, "uname") else "localhost"))
    return path


def pack_loose(gitdir: str, limit: int = LOOSE_LIMIT) -> int:
    """Once more than `limit` loose objects have piled up in `gitdir`, bundle them all into one pack
    and remove the loose files: `git repack -d` without starting git, older versions of a file as deltas. Earlier
    packs of this module smaller than `_FOLD` times what is being packed are folded in (their entries are
    copied as they are), so a conversation of any length keeps a handful of packs. A loose object another
    pack already holds is only removed, as `git prune-packed` does; one that does not hash to its name is
    left alone. The new pack is read back before anything is removed. Returns how many loose objects went."""
    objects = os.path.join(gitdir, "objects")
    shas = loose_over(objects, limit)
    if not shas:
        return 0
    lock = _gc_lock(gitdir)
    if lock is None:
        _log.debug("gc.pid is held in %s: %d loose objects stay for now", gitdir, len(shas))
        return 0
    began, folder, old = time.perf_counter(), os.path.join(objects, "pack"), {}
    try:
        os.makedirs(folder, exist_ok=True)
        for name in glob.glob(os.path.join(glob.escape(folder), "pack-*.idx")):
            try:
                old[name] = _Pack(name)
            except (PackError, OSError) as e:
                _log.debug("pack %s is not read while packing: %s", name, e)
        held: List[str] = []  # the loose files a pack holds already
        fresh: Dict[bytes, str] = {}
        for sha in shas:
            path = os.path.join(objects, sha[:2], sha[2:])
            try:
                raw = bytes.fromhex(sha)
            except ValueError:
                continue
            if any(p.find(raw) is not None for p in old.values()):
                held.append(path)
            else:
                fresh[raw] = path
        new, bases = _entries(fresh)
        files = held + [fresh[raw] for raw in new]  # what goes once this is done
        kept: Dict[bytes, Tuple[_Pack, int, int, int]] = {}
        folded: List[str] = []
        if new and not os.path.exists(os.path.join(folder, "multi-pack-index")):
            for name, p in sorted(old.items(), key=lambda item: item[1].count):
                if p.count >= _FOLD * (len(new) + len(kept)):
                    break
                entries = _whole(p, name)
                if entries is not None:
                    for sha, start, end, crc in entries:   # the first pack stays whole, so no two deltas make each other
                        if sha not in new:
                            kept.setdefault(sha, (p, start, end, crc))
                    folded.append(name)

        def body(sha: bytes) -> bytes:
            if sha in new:
                return new[sha]
            p, start, end, crc = kept[sha]
            data = p.pack[start:end]
            if zlib.crc32(data) != crc:
                raise PackError(f"{p.name}: entry at {start} does not match its CRC")
            return data

        idx = ""
        if new:
            order = sorted(set(new) | set(kept))
            idx, offsets = write_pack(folder, order, body)
            try:
                _check(idx, order, offsets, new, bases)
            except BaseException:
                for ext in (".idx", ".pack"):
                    if os.path.exists(idx[:-4] + ext):
                        os.unlink(idx[:-4] + ext)
                raise
        for p in old.values():
            p.close()
        old = {}
        for path in files:
            try:
                os.unlink(path)
            except OSError:
                pass
        for d in {os.path.dirname(path) for path in files}:
            try:
                os.rmdir(d)
            except OSError:
                pass  # an object written meanwhile lives there
        for name in folded:
            if name != idx:
                for ext in (".idx", ".rev", ".pack"):  # the index first: no reader finds a pack half gone
                    try:
                        os.unlink(name[:-4] + ext)
                    except OSError:
                        pass
        _log.info("packed %d loose object(s), %d of them as deltas, and %d earlier pack(s) of %s into %s in %.1f ms (%d already packed)",
                  len(new), len(bases), len(folded), gitdir, os.path.basename(idx) or "no new pack",
                  (time.perf_counter() - began) * 1000, len(files) - len(new))
        return len(files)
    finally:
        for p in old.values():
            p.close()
        try:
            os.unlink(lock)
        except OSError:
            pass


def _check(idx: str, shas: List[bytes], offsets: List[int], new: Dict[bytes, bytes], bases: Dict[bytes, bytes]) -> None:
    """Read a pack just written back through its index: every sha is found where it was written, and every
    object that came from a loose file, its delta applied, is the bytes that hash to its name."""
    p = _Pack(idx)
    try:
        where = dict(zip(shas, offsets))
        for sha, off in where.items():
            if p.find(sha) != off:
                raise PackError(f"{p.name}: {sha.hex()} is not at {off}")
        last, whole, last_kind = b"", b"", 0
        for sha in new:   # a base comes right before the delta made against it
            off = where[sha]
            kind, size, base, pos = p.entry(off)
            data = p.inflate(pos, size)
            if kind == _REF_DELTA:
                if base != last or bases.get(sha) != base:
                    raise PackError(f"{p.name}: delta at {off} has another base than it was made against")
                kind, data = last_kind, apply_delta(whole, data)
            if hashlib.sha1(b"%s %d\0" % (_KINDS[kind].encode("ascii"), len(data)) + data).digest() != sha:
                raise PackError(f"{p.name}: object at {off} does not hash to {sha.hex()}")
            last, whole, last_kind = sha, data, kind
    finally:
        p.close()

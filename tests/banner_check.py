"""Stdlib-only checks for docs/assets/banner.png (used as mission criteria; not a unittest module).

    python3 tests/banner_check.py size         # PNG, width >= 2.2 x height
    python3 tests/banner_check.py light        # white-toned backdrop
    python3 tests/banner_check.py layout       # art on the left, dark title block on the right
    python3 tests/banner_check.py candidates   # distinct light-backdrop candidates, >= 4 of them white-toned
"""
import struct
from bisect import bisect_left
import sys
import zlib
from itertools import accumulate
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "docs/assets"
PNG = ASSETS / "banner.png"
LOW = (255).__and__


def _avg(line, up):
    a = 0
    for r, b in zip(line, up):
        a = (r + ((a + b) >> 1)) & 255
        yield a


def _paeth(line, up):
    a = c = 0
    for r, b in zip(line, up):
        if b == c:                      # flat row above: Paeth predicts a, as Sub does
            a = (r + a) & 255
        else:
            pa, pb = b - c, a - c
            pc = pa + pb
            if pa < 0: pa = -pa
            if pb < 0: pb = -pb
            if pc < 0: pc = -pc
            a = (r + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
            c = b
        yield a


class Png:
    """8-bit RGB/RGBA PNG: every line unfiltered once, grey values only where a check reads them."""

    def __init__(self, path):
        data = path.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
        pos, idat, head = 8, [], None
        while pos < len(data):
            n, kind = struct.unpack(">I4s", data[pos:pos + 8])
            if kind == b"IHDR":
                head = struct.unpack(">IIBBBBB", data[pos + 8:pos + 8 + n])
            elif kind == b"IDAT":
                idat.append(data[pos + 8:pos + 8 + n])
            pos += 12 + n
        self.w, self.h, depth, color, _, _, interlace = head
        assert depth == 8 and color in (2, 6) and not interlace, "expect 8-bit RGB/RGBA"
        bpp = self.bpp = 3 if color == 2 else 4
        n, raw = self.w * bpp, zlib.decompress(b"".join(idat))
        lo, hi = int.from_bytes(b"\x7f" * n, "big"), int.from_bytes(b"\x80" * n, "big")
        prev, self.lines = bytes(n), []
        for y in range(self.h):
            f, line = raw[y * (n + 1)], raw[y * (n + 1) + 1:(y + 1) * (n + 1)]
            if f == 2:                  # Up: bytewise add of two rows, as one big-int add without carries
                x, z = int.from_bytes(line, "big"), int.from_bytes(prev, "big")
                line = (((x & lo) + (z & lo)) ^ ((x ^ z) & hi)).to_bytes(n, "big")
            elif f:
                out = bytearray(n)
                for c in range(bpp):
                    seg = line[c::bpp]
                    if f == 1:
                        out[c::bpp] = bytes(map(LOW, accumulate(seg)))
                    else:
                        out[c::bpp] = bytes((_avg if f == 3 else _paeth)(seg, prev[c::bpp]))
                line = bytes(out)
            self.lines.append(line)
            prev = line

    def grey(self, y, x0=0, x1=None, step=1):
        """Grey values (mean of R, G, B) of row y, every step-th column from x0 up to x1."""
        b, line = self.bpp, self.lines[y]
        x1, s = (self.w if x1 is None else x1) * b, b * step
        return [(r + g + v) // 3 for r, g, v in zip(line[x0 * b:x1:s], line[x0 * b + 1:x1:s], line[x0 * b + 2:x1:s])]


def read_png(path):
    """Width, height and every grey row."""
    p = Png(path)
    return p.w, p.h, [p.grey(y) for y in range(p.h)]


def backdrop(path):
    """The image, and the median and dark share of its top, bottom and right edges."""
    p = Png(path)
    w, h = p.w, p.h
    # (-h) // 20 rounds away from zero: the bottom band and right strip are a row or column wider than h // 20.
    edge = [v for y in list(range(h // 20)) + list(range(h + (-h // 20), h)) for v in p.grey(y)]
    edge += [v for y in range(h) for v in p.grey(y, w + (-w // 20))]
    edge.sort()
    return p, edge[len(edge) // 2], bisect_left(edge, 200) / len(edge)


def signature(p):
    """Column sums of seven rows across the left half: equal for look-alike candidates."""
    w, h = p.w, p.h
    return tuple(sum(c) // 64 for c in zip(*(p.grey(y, 0, w // 2, w // 32) for y in range(h // 8, h, h // 8))))


def white(median, dark):
    return median >= 225 and dark < 0.01


def light(path):
    p, median, dark = backdrop(path)
    assert white(median, dark), "%s backdrop is not white-toned (median %d, dark %.3f)" % (path.name, median, dark)
    return p.w, p.h, [p.grey(y) for y in range(p.h)], median


def main(mode):
    if mode == "candidates":
        files = sorted((ASSETS / "candidates").glob("*.png"))
        sigs, whites = set(), 0
        for f in files:
            p, median, dark = backdrop(f)
            assert p.w >= 2.2 * p.h, "%s is %dx%d" % (f.name, p.w, p.h)
            # Material studies (aluminum, paper, ceramic) sit on light grey; dark backdrops are rejected.
            assert median >= 180, "%s backdrop is dark (median %d)" % (f.name, median)
            whites += white(median, dark)
            sigs.add(signature(p))
        assert len(sigs) == len(files), "candidates are not distinct (%d files, %d looks)" % (len(files), len(sigs))
        assert whites >= 4, "want >= 4 white-toned candidates, got %d" % whites
        print("ok candidates %d (%d white): %s" % (len(files), whites, ", ".join(f.stem for f in files)))
        return
    w, h, rows, median = light(PNG)
    if mode == "size":
        assert w >= 2.2 * h, "banner is %dx%d, want width >= 2.2 x height" % (w, h)
        print("ok size %dx%d" % (w, h))
    elif mode == "light":
        print("ok light backdrop median %d" % median)
    else:
        ink = lambda x0, x1: sum(abs(v - median) > 40 for r in rows for v in r[x0:x1])
        art = ink(0, int(w * 0.4))
        # Thin optical-glass branches have less contrast than solid artwork.
        assert art > w * h * 0.01, "no art on the left (%d px)" % art
        dark = [y for y in range(h) if sum(v < 80 for v in rows[y][int(w * 0.44):]) > 3]
        assert dark, "no dark title on the right"
        assert dark[0] > h * 0.2 and dark[-1] < h * 0.8 and dark[-1] - dark[0] < h * 0.5, \
            "right side should hold one centered text block (rows %d..%d)" % (dark[0], dark[-1])
        print("ok layout art=%dpx text rows %d..%d" % (art, dark[0], dark[-1]))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "layout")

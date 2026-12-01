"""tests/banner_check.py: its PNG reader against every filter, and its candidates check on small images."""
import contextlib
import io
import random
import shutil
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import banner_check  # noqa: E402


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c


def write_png(path, pixels, bpp, filters):
    """Encode rows of bytes (bpp 3 or 4) with filter type filters[y % len(filters)] on row y."""
    h, n = len(pixels), len(pixels[0])
    raw, prev = bytearray(), bytes(n)
    for y, line in enumerate(pixels):
        f = filters[y % len(filters)]
        out = bytearray([f])
        for i, x in enumerate(line):
            a, b, c = (line[i - bpp] if i >= bpp else 0), prev[i], (prev[i - bpp] if i >= bpp else 0)
            pred = (0, a, b, (a + b) // 2, _paeth(a, b, c))[f]
            out.append((x - pred) & 255)
        raw += out
        prev = line

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    head = struct.pack(">IIBBBBB", n // bpp, h, 8, 2 if bpp == 3 else 6, 0, 0, 0)
    comp = zlib.compress(bytes(raw))
    # Two IDAT chunks: the reader must join them.
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", comp[:len(comp) // 2])
                     + chunk(b"IDAT", comp[len(comp) // 2:]) + chunk(b"IEND", b""))


def picture(w, h, bpp, seed, art=None, back=245, values=range(256)):
    """A flat backdrop with noisy art in the middle rows of the left half, or noise everywhere when back is None."""
    rnd = random.Random(seed)
    rows = []
    for y in range(h):
        line = bytearray()
        for x in range(w):
            noisy = back is None or (art is not None and x < w // 2 and 4 <= y < h - 4 and (x * 7 + y * art) % 5 == 0)
            px = [rnd.choice(values) for _ in range(3)] if noisy else [back] * 3
            line += bytes(px + ([rnd.choice(values)] if bpp == 4 else []))
        rows.append(bytes(line))
    return rows


class PngReaderTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="goa-banner-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_every_filter_round_trips_rgb_and_rgba(self):
        for bpp in (3, 4):
            for filters in ([0], [1], [2], [3], [4], [4, 3, 2, 1, 0, 3, 4]):
                with self.subTest(bpp=bpp, filters=filters):
                    # A few values close together and at both ends: Paeth ties and byte wraparound come up often.
                    for values in (range(256), (0, 1, 2, 3, 127, 128, 253, 254, 255)):
                        pixels = picture(37, 11, bpp, seed=bpp * 10 + len(filters) + filters[0], back=None, values=values)
                        path = self.dir / "p.png"
                        write_png(path, pixels, bpp, filters)
                        png = banner_check.Png(path)
                        self.assertEqual((png.w, png.h, png.lines), (37, 11, pixels))
                        w, h, rows = banner_check.read_png(path)
                        self.assertEqual(rows, [[sum(r[x * bpp:x * bpp + 3]) // 3 for x in range(w)] for r in pixels])

    def test_grey_columns_and_step(self):
        pixels = picture(40, 3, 3, seed=1, back=None)
        path = self.dir / "g.png"
        write_png(path, pixels, 3, [4])
        png = banner_check.Png(path)
        full = png.grey(1)
        self.assertEqual(png.grey(1, 5, 30, 4), full[5:30:4])
        self.assertEqual(png.grey(1, 38), full[38:])


class CandidatesTest(unittest.TestCase):
    """main('candidates') on a folder of small 88x40 images (width >= 2.2 x height)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="goa-banner-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "candidates").mkdir()
        old = banner_check.ASSETS
        banner_check.ASSETS = self.dir
        self.addCleanup(setattr, banner_check, "ASSETS", old)
        for i in range(4):
            self.add("%02d" % i, art=i + 1)

    def add(self, name, art, back=245):
        write_png(self.dir / "candidates" / (name + ".png"), picture(88, 40, 3, seed=art, art=art, back=back), 3, [1, 4, 3, 2])

    def test_distinct_white_candidates_pass(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            banner_check.main("candidates")
        self.assertIn("ok candidates 4 (4 white)", out.getvalue())

    def test_dark_candidate_is_rejected(self):
        self.add("dark", art=9, back=40)
        with self.assertRaisesRegex(AssertionError, "dark.png backdrop is dark"):
            banner_check.main("candidates")

    def test_look_alike_candidates_are_rejected(self):
        shutil.copy(self.dir / "candidates/00.png", self.dir / "candidates/00-copy.png")
        with self.assertRaisesRegex(AssertionError, "not distinct"):
            banner_check.main("candidates")

    def test_too_few_white_candidates_are_rejected(self):
        (self.dir / "candidates/03.png").unlink()
        with self.assertRaisesRegex(AssertionError, "want >= 4 white-toned"):
            banner_check.main("candidates")


if __name__ == "__main__":
    unittest.main()

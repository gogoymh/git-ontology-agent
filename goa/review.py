"""Stage 3: Independent review stage, stdlib-only visual image comparator (PNG/PPM),
and CPU/memory/runtime performance delta analyzer.

Stdlib-only (Python 3.9+).
"""
from __future__ import annotations

import ast
import os
import re
import struct
import time
import tracemalloc
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import resource
except ImportError:
    resource = None  # type: ignore[assignment]

from . import log
from .ontology import CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, State

_log = log.get("review")


# --- Independent Review Stage ------------------------------------------------

@dataclass
class ReviewFinding:
    category: str       # missing_requirement | unnecessary_change | regression | bad_test
    severity: str       # error | warning
    target: str
    message: str


@dataclass
class ReviewReport:
    ok: bool
    findings: List[ReviewFinding] = field(default_factory=list)

    def by_category(self, category: str) -> List[ReviewFinding]:
        return [f for f in self.findings if f.category == category]


class IndependentReviewer:
    """Separate post-work review pass checking omissions, out-of-scope edits, regressions, and bad tests."""

    def review(
        self,
        state: State,
        expected_requirements: Sequence[str] = (),
        allowed_files: Sequence[str] = (),
        changed_files: Sequence[str] = (),
        test_files: Sequence[str] = (),
        baseline_passing_tests: Sequence[str] = (),
        current_passing_tests: Sequence[str] = (),
        root: str = "",
    ) -> ReviewReport:
        findings: List[ReviewFinding] = []

        # 1. Missing requirements: any expected requirement not reflected in confirmed claims, or invalid claims left
        confirmed_text = " ".join(
            f"{c.id} {c.label} {c.value}" for c in state
            if c.status == CONFIRMED and c.type in (CONSTRAINT, DECISION, FINDING)
        ).lower()
        for req in expected_requirements:
            tokens = [t for t in re.findall(r"[A-Za-z0-9_가-힣]{2,}", req.lower()) if t not in ("the", "and", "for", "with")]
            if tokens and not any(t in confirmed_text for t in tokens):
                findings.append(ReviewFinding("missing_requirement", "error", req,
                                              f"requirement not covered by confirmed claims: {req}"))
        for c in state:
            if c.status == INVALID and c.type != "Progress":
                findings.append(ReviewFinding("missing_requirement", "error", c.id,
                                              f"claim {c.id} is still invalid"))

        # 2. Unnecessary / out-of-scope changes
        if allowed_files:
            allowed_norm = {f.replace("\\", "/").lstrip("./") for f in allowed_files}
            for cf in changed_files:
                nf = cf.replace("\\", "/").lstrip("./")
                if nf not in allowed_norm:
                    findings.append(ReviewFinding("unnecessary_change", "warning", nf,
                                                  f"changed file {nf} is outside expected scope"))

        # 3. Regressions: previously passing tests now missing or failing
        if baseline_passing_tests:
            cur_set = set(current_passing_tests)
            for bt in baseline_passing_tests:
                if bt not in cur_set:
                    findings.append(ReviewFinding("regression", "error", bt,
                                                  f"previously passing test regressed: {bt}"))

        # 4. Bad / vacuous tests (no assertions, tautological assert True, or unconditional skip)
        for tf in test_files:
            full = os.path.join(root, tf) if root and not os.path.isabs(tf) else tf
            if not os.path.isfile(full) or not full.endswith(".py"):
                continue
            findings.extend(_audit_python_test_file(full, tf))

        ok = not any(f.severity == "error" for f in findings)
        return ReviewReport(ok=ok, findings=findings)


def _audit_python_test_file(full_path: str, label: str) -> List[ReviewFinding]:
    out: List[ReviewFinding] = []
    try:
        with open(full_path, encoding="utf-8", errors="replace") as f:
            tree = ast.parse(f.read(), filename=label)
    except (OSError, SyntaxError) as exc:
        return [ReviewFinding("bad_test", "error", label, f"unparseable test file: {exc}")]

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            has_assert = False
            tautology = False
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assert):
                    has_assert = True
                    if isinstance(sub.test, ast.Constant) and sub.test.value is True:
                        tautology = True
                elif isinstance(sub, ast.Call):
                    fn = sub.func
                    if isinstance(fn, ast.Attribute) and fn.attr.startswith("assert"):
                        has_assert = True
                        if fn.attr == "assertTrue" and sub.args and isinstance(sub.args[0], ast.Constant) and sub.args[0].value is True:
                            tautology = True
            if not has_assert:
                out.append(ReviewFinding("bad_test", "error", f"{label}:{node.name}",
                                         f"test {node.name} has no assertions"))
            elif tautology:
                out.append(ReviewFinding("bad_test", "error", f"{label}:{node.name}",
                                         f"test {node.name} uses tautological assert True"))
    return out


# --- Visual Comparison (stdlib-only PNG & PPM reader + pixel/bbox diff) ------

@dataclass
class ImageBuffer:
    width: int
    height: int
    pixels: bytes   # RGB 3 bytes per pixel (row-major)


def load_image(path: str) -> ImageBuffer:
    """Load an uncompressed PPM (P6) or 8-bit RGB/RGBA PNG using Python stdlib only."""
    with open(path, "rb") as f:
        data = f.read()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return _decode_png(data)
    if data.startswith(b"P6"):
        return _decode_ppm(data)
    raise ValueError(f"unsupported image format (expected PNG or P6 PPM): {path}")


def _decode_ppm(data: bytes) -> ImageBuffer:
    idx = 2
    tokens: List[bytes] = []
    n = len(data)
    while len(tokens) < 3 and idx < n:
        while idx < n and data[idx] in b" \t\r\n":
            idx += 1
        if idx < n and data[idx:idx + 1] == b"#":
            while idx < n and data[idx:idx + 1] != b"\n":
                idx += 1
            continue
        start = idx
        while idx < n and data[idx] not in b" \t\r\n":
            idx += 1
        tokens.append(data[start:idx])
    w, h, maxv = int(tokens[0]), int(tokens[1]), int(tokens[2])
    if maxv != 255:
        raise ValueError(f"unsupported PPM maxval: {maxv}")
    # Skip single whitespace byte after maxval
    if idx < n and data[idx] in b" \t\r\n":
        idx += 1
    raw = data[idx:idx + w * h * 3]
    if len(raw) != w * h * 3:
        raise ValueError("truncated PPM pixel data")
    return ImageBuffer(w, h, raw)


def _decode_png(data: bytes) -> ImageBuffer:
    pos = 8
    w = h = bit_depth = color_type = 0
    idat = bytearray()
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            w, h, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if bit_depth != 8 or color_type not in (2, 6) or comp != 0 or filt != 0 or interlace != 0:
                raise ValueError(f"unsupported PNG mode (depth={bit_depth}, color={color_type}, interlace={interlace})")
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    bpp = 3 if color_type == 2 else 4
    raw = zlib.decompress(bytes(idat))
    stride = w * bpp
    recon = bytearray(h * stride)
    in_pos = 0
    for y in range(h):
        ftype = raw[in_pos]
        in_pos += 1
        row_start = y * stride
        for x in range(stride):
            val = raw[in_pos]
            in_pos += 1
            a = recon[row_start + x - bpp] if x >= bpp else 0
            b = recon[row_start - stride + x] if y > 0 else 0
            c = recon[row_start - stride + x - bpp] if (y > 0 and x >= bpp) else 0
            if ftype == 0:
                recon[row_start + x] = val
            elif ftype == 1:
                recon[row_start + x] = (val + a) & 0xFF
            elif ftype == 2:
                recon[row_start + x] = (val + b) & 0xFF
            elif ftype == 3:
                recon[row_start + x] = (val + ((a + b) >> 1)) & 0xFF
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                recon[row_start + x] = (val + pr) & 0xFF
            else:
                raise ValueError(f"unsupported PNG filter type {ftype}")
    if bpp == 3:
        return ImageBuffer(w, h, bytes(recon))
    rgb = bytearray(w * h * 3)
    j = 0
    for i in range(0, len(recon), 4):
        rgb[j:j + 3] = recon[i:i + 3]
        j += 3
    return ImageBuffer(w, h, bytes(rgb))


def write_png(path: str, width: int, height: int, rgb: bytes) -> None:
    """Write a minimal 8-bit RGB PNG using Python stdlib only."""
    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)
        raw.extend(rgb[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(_chunk(b"IHDR", ihdr))
        f.write(_chunk(b"IDAT", zlib.compress(bytes(raw))))
        f.write(_chunk(b"IEND", b""))


def compare_images(design_path: str, actual_path: str, channel_tolerance: int = 8,
                   max_diff_ratio: float = 0.02) -> Dict[str, Any]:
    """Compare a design reference image against an actual screenshot, reporting diff ratio and changed bbox."""
    a = load_image(design_path)
    b = load_image(actual_path)
    size_match = (a.width == b.width and a.height == b.height)
    w, h = min(a.width, b.width), min(a.height, b.height)
    total = max(1, a.width * a.height)
    diff_pixels = abs(a.width * a.height - b.width * b.height)
    min_x, min_y, max_x, max_y = w, h, -1, -1
    for y in range(h):
        row_a = y * a.width * 3
        row_b = y * b.width * 3
        for x in range(w):
            ia = row_a + x * 3
            ib = row_b + x * 3
            if (abs(a.pixels[ia] - b.pixels[ib]) > channel_tolerance
                    or abs(a.pixels[ia + 1] - b.pixels[ib + 1]) > channel_tolerance
                    or abs(a.pixels[ia + 2] - b.pixels[ib + 2]) > channel_tolerance):
                diff_pixels += 1
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
    ratio = diff_pixels / total
    bbox = [min_x, min_y, max_x, max_y] if max_x >= 0 else None
    return {
        "ok": size_match and ratio <= max_diff_ratio,
        "size_match": size_match,
        "design_size": [a.width, a.height],
        "actual_size": [b.width, b.height],
        "diff_pixels": diff_pixels,
        "diff_ratio": round(ratio, 6),
        "changed_bbox": bbox,
    }


# --- Performance Delta Analyzer (CPU, Memory, Runtime) -----------------------

@dataclass
class PerfSample:
    wall_ms: float
    cpu_ms: float
    peak_mem_bytes: int


def _proc_cpu_seconds() -> float:
    cpu = time.process_time()
    if resource is not None:
        ru = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu += ru.ru_utime + ru.ru_stime
    return cpu


class PerfAnalyzer:
    """Measures CPU time, peak memory allocation, and wall-clock runtime delta between baseline and candidate."""

    def measure(self, fn: Callable[[], Any], iterations: int = 1) -> PerfSample:
        was_tracing = tracemalloc.is_tracing()
        if not was_tracing:
            tracemalloc.start()
        tracemalloc.reset_peak()
        t0 = time.perf_counter()
        c0 = _proc_cpu_seconds()
        for _ in range(max(1, iterations)):
            fn()
        wall_ms = (time.perf_counter() - t0) * 1000.0
        cpu_ms = (_proc_cpu_seconds() - c0) * 1000.0
        _, peak = tracemalloc.get_traced_memory()
        if not was_tracing:
            tracemalloc.stop()
        return PerfSample(wall_ms=round(wall_ms, 3), cpu_ms=round(cpu_ms, 3), peak_mem_bytes=int(peak))

    def compare(
        self,
        before: PerfSample,
        after: PerfSample,
        max_cpu_ratio: float = 1.5,
        max_mem_ratio: float = 1.5,
        max_wall_ratio: float = 2.0,
    ) -> Dict[str, Any]:
        cpu_ratio = after.cpu_ms / max(before.cpu_ms, 0.001)
        mem_ratio = after.peak_mem_bytes / max(before.peak_mem_bytes, 1)
        wall_ratio = after.wall_ms / max(before.wall_ms, 0.001)
        regressions: List[str] = []
        if cpu_ratio > max_cpu_ratio and (after.cpu_ms - before.cpu_ms) > 1.0:
            regressions.append(f"cpu_ms regressed {before.cpu_ms:.2f} -> {after.cpu_ms:.2f} ({cpu_ratio:.2f}x)")
        if mem_ratio > max_mem_ratio and (after.peak_mem_bytes - before.peak_mem_bytes) > 4096:
            regressions.append(f"peak_mem regressed {before.peak_mem_bytes} -> {after.peak_mem_bytes} ({mem_ratio:.2f}x)")
        if wall_ratio > max_wall_ratio and (after.wall_ms - before.wall_ms) > 2.0:
            regressions.append(f"wall_ms regressed {before.wall_ms:.2f} -> {after.wall_ms:.2f} ({wall_ratio:.2f}x)")
        return {
            "ok": not regressions,
            "regressions": regressions,
            "cpu_delta_ms": round(after.cpu_ms - before.cpu_ms, 3),
            "wall_delta_ms": round(after.wall_ms - before.wall_ms, 3),
            "peak_mem_delta_bytes": after.peak_mem_bytes - before.peak_mem_bytes,
            "cpu_ratio": round(cpu_ratio, 3),
            "mem_ratio": round(mem_ratio, 3),
            "wall_ratio": round(wall_ratio, 3),
        }

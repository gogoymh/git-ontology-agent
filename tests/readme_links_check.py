"""Checks that README.md has no broken local targets, dead workflow badges, missing anchors, or overflowing TUI boxes.

    python3 tests/readme_links_check.py [README.md]
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"\]\(([^)\s]+)[^)]*\)|\b(?:src|href)=\"([^\"]+)\"")
WORKFLOW_URL = re.compile(r"github\.com/gogoymh/git-ontology-agent/actions/workflows/([^/?#\"]+)", re.I)
FENCE = re.compile(r"^```([^\n]*)\n(.*?)^```", re.M | re.S)
MAX_TUI_BOX_COLS = 65


def _strip_fences(text):
    return re.sub(r"^```.*?^```", "", text, flags=re.M | re.S)


def targets(text):
    no_code = _strip_fences(text)
    for m in LINK.finditer(no_code):
        raw = m.group(1) or m.group(2)
        t = raw.split("#")[0].split("?")[0]
        if t and not re.match(r"[a-z][a-z0-9+.-]*:", t, re.I):
            yield t


def workflow_targets(text):
    no_code = _strip_fences(text)
    for m in WORKFLOW_URL.finditer(no_code):
        name = m.group(1)
        if name.endswith("/badge.svg"):
            name = name[: -len("/badge.svg")]
        yield name


def heading_slugs(text):
    no_code = _strip_fences(text)
    slugs = set()
    for m in re.finditer(r"^#{1,6}\s+(.+)$", no_code, re.M):
        s = m.group(1).strip().lower()
        s = re.sub(r"`([^`]+)`", r"\1", s)
        s = re.sub(r"[^\w\s-]", "", s, flags=re.U)
        s = re.sub(r"\s+", "-", s)
        if s:
            slugs.add(s)
    return slugs


def anchor_targets(text):
    no_code = _strip_fences(text)
    for m in LINK.finditer(no_code):
        raw = m.group(1) or m.group(2)
        if raw.startswith("#") and len(raw) > 1:
            yield raw[1:]


def overflowing_box_lines(text, limit=MAX_TUI_BOX_COLS):
    bad = []
    for m in FENCE.finditer(text):
        lang = m.group(1).strip().lower()
        body = m.group(2)
        if lang != "text" or ("╭" not in body or "╰" not in body):
            continue
        for line in body.splitlines():
            if len(line) > limit:
                bad.append((len(line), line))
    return bad


def check(readme):
    base = readme.parent
    text = readme.read_text(encoding="utf-8")

    found = sorted(set(targets(text)))
    missing = [t for t in found if not (base / t).exists()]
    if missing:
        raise ValueError("missing link targets: %s" % ", ".join(missing))

    workflows = sorted(set(workflow_targets(text)))
    missing_wf = [w for w in workflows if not (base / ".github" / "workflows" / w).exists()]
    if missing_wf:
        raise ValueError("missing GitHub Actions workflows referenced by README: %s" % ", ".join(missing_wf))

    slugs = heading_slugs(text)
    anchors = sorted(set(anchor_targets(text)))
    missing_anc = [a for a in anchors if a not in slugs]
    if missing_anc:
        raise ValueError("missing anchor headings: %s" % ", ".join("#" + a for a in missing_anc))

    wide = overflowing_box_lines(text)
    if wide:
        raise ValueError(
            "terminal UI preview exceeds %d cols: %s"
            % (MAX_TUI_BOX_COLS, ", ".join("%d chars (%r)" % (n, s[:30]) for n, s in wide))
        )

    return len(found), len(anchors)


def main(readme):
    try:
        n_local, n_anchors = check(readme)
    except ValueError as exc:
        sys.exit("readme_links_check: %s" % exc)
    print("ok readme links: %d local targets, %d anchors verified" % (n_local, n_anchors))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "README.md")

"""Stage 3: Project environment detection, symbol/reference/type/call-graph analysis,
change impact & related test discovery, and end-to-end requirement-to-verification traceability.

Stdlib-only (Python 3.9+).
"""
from __future__ import annotations

import ast
import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import log
from .ontology import ASSUMPTION, CONSTRAINT, DECISION, FINDING, PROGRESS, REQUEST, Claim, State, _wildcards

_log = log.get("codegraph")

_SKIP_DIRS = {".git", ".goa", "__pycache__", "node_modules", ".venv", "venv", "target", "dist", "build", ".tox"}


@dataclass
class SymbolInfo:
    name: str
    qualname: str
    kind: str            # function | class | method
    file: str
    line: int
    signature: str = ""
    return_type: str = ""
    calls: List[str] = field(default_factory=list)
    references: List[str] = field(default_factory=list)


@dataclass
class ProjectProfile:
    root: str
    languages: List[str] = field(default_factory=list)
    test_commands: List[str] = field(default_factory=list)
    build_commands: List[str] = field(default_factory=list)
    manifests: List[str] = field(default_factory=list)


class ProjectAnalyzer:
    """Analyzes a project directory: environment, run commands, symbols, types, references, and call graph."""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.symbols: Dict[str, SymbolInfo] = {}        # qualname -> SymbolInfo
        self.by_file: Dict[str, List[str]] = {}         # relpath -> [qualname]
        self.imports_by_file: Dict[str, Set[str]] = {}  # relpath -> {imported module/symbol}
        self.callers: Dict[str, Set[str]] = {}          # callee_name -> {caller_qualname}

    def detect_environment(self) -> ProjectProfile:
        prof = ProjectProfile(root=self.root)
        langs: Set[str] = set()
        if os.path.isfile(os.path.join(self.root, "pyproject.toml")):
            prof.manifests.append("pyproject.toml")
            langs.add("python")
            if os.path.isdir(os.path.join(self.root, "tests")):
                prof.test_commands.append("python3 -m unittest discover -s tests -t . -q")
        if os.path.isfile(os.path.join(self.root, "pytest.ini")) or os.path.isfile(os.path.join(self.root, "conftest.py")):
            langs.add("python")
            prof.test_commands.append("pytest -q")
        if os.path.isfile(os.path.join(self.root, "package.json")):
            prof.manifests.append("package.json")
            langs.add("javascript")
            try:
                with open(os.path.join(self.root, "package.json"), encoding="utf-8") as f:
                    pkg = json.load(f)
                scripts = pkg.get("scripts") or {}
                if "test" in scripts:
                    prof.test_commands.append("npm test")
                if "build" in scripts:
                    prof.build_commands.append("npm run build")
            except (OSError, ValueError):
                pass
        if os.path.isfile(os.path.join(self.root, "Cargo.toml")):
            prof.manifests.append("Cargo.toml")
            langs.add("rust")
            prof.test_commands.append("cargo test")
            prof.build_commands.append("cargo build")
        if os.path.isfile(os.path.join(self.root, "go.mod")):
            prof.manifests.append("go.mod")
            langs.add("go")
            prof.test_commands.append("go test ./...")

        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for fn in filenames:
                if fn.endswith(".py"):
                    langs.add("python")
                elif fn.endswith((".ts", ".tsx")):
                    langs.add("typescript")
                elif fn.endswith((".js", ".jsx")):
                    langs.add("javascript")
                elif fn.endswith(".rs"):
                    langs.add("rust")
                elif fn.endswith(".go"):
                    langs.add("go")
        prof.languages = sorted(langs)
        if "python" in langs and not prof.test_commands:
            prof.test_commands.append("python3 -m unittest discover -q")
        return prof

    def index(self) -> Dict[str, Any]:
        """Index Python (AST) and JS/TS/Rust/Go (structural) symbols, types, imports, and call edges."""
        self.symbols.clear()
        self.by_file.clear()
        self.imports_by_file.clear()
        self.callers.clear()

        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for fn in sorted(filenames):
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, self.root).replace(os.sep, "/")
                if fn.endswith(".py"):
                    self._index_python(full, rel)
                elif fn.endswith((".js", ".jsx", ".ts", ".tsx", ".rs", ".go")):
                    self._index_generic(full, rel)

        return {
            "files": len(self.by_file),
            "symbols": len(self.symbols),
            "call_edges": sum(len(s.calls) for s in self.symbols.values()),
        }

    def _index_python(self, full: str, rel: str) -> None:
        try:
            with open(full, encoding="utf-8", errors="replace") as f:
                src = f.read()
            tree = ast.parse(src, filename=rel)
        except (OSError, SyntaxError):
            return
        mod = rel[:-3].replace("/", ".")
        imports: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.add(node.module)
                for alias in node.names:
                    imports.add(alias.name)
        self.imports_by_file[rel] = imports

        def _ann(node: Optional[ast.AST]) -> str:
            if node is None:
                return ""
            try:
                return ast.unparse(node) if hasattr(ast, "unparse") else ""
            except Exception:
                return ""

        def _visit_fn(node: ast.AST, prefix: str, kind: str) -> None:
            assert isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            qual = f"{prefix}.{node.name}"
            args = [f"{a.arg}: {_ann(a.annotation)}" if a.annotation else a.arg for a in node.args.args]
            ret = _ann(node.returns)
            sig = f"({', '.join(args)})" + (f" -> {ret}" if ret else "")
            calls: List[str] = []
            refs: List[str] = []
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    if isinstance(sub.func, ast.Name):
                        calls.append(sub.func.id)
                    elif isinstance(sub.func, ast.Attribute):
                        calls.append(sub.func.attr)
                elif isinstance(sub, ast.Name):
                    refs.append(sub.id)
            info = SymbolInfo(
                name=node.name, qualname=qual, kind=kind, file=rel, line=node.lineno,
                signature=sig, return_type=ret,
                calls=list(dict.fromkeys(calls)),
                references=list(dict.fromkeys(refs)),
            )
            self.symbols[qual] = info
            self.by_file.setdefault(rel, []).append(qual)
            for callee in info.calls:
                self.callers.setdefault(callee, set()).add(qual)

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _visit_fn(node, mod, "function")
            elif isinstance(node, ast.ClassDef):
                cqual = f"{mod}.{node.name}"
                self.symbols[cqual] = SymbolInfo(name=node.name, qualname=cqual, kind="class", file=rel, line=node.lineno)
                self.by_file.setdefault(rel, []).append(cqual)
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        _visit_fn(item, cqual, "method")

    def _index_generic(self, full: str, rel: str) -> None:
        try:
            with open(full, encoding="utf-8", errors="replace") as f:
                src = f.read()
        except OSError:
            return
        imports = set(re.findall(r"""(?:import|from|use|require)\s+['"(<]?([A-Za-z0-9_./:-]+)""", src))
        self.imports_by_file[rel] = imports
        pat = re.compile(r"(?:^|\s)(?:export\s+)?(?:async\s+)?(?:function|fn|func|class|struct)\s+([A-Za-z_][A-Za-z0-9_]*)")
        for lineno, line in enumerate(src.splitlines(), 1):
            m = pat.search(line)
            if m:
                name = m.group(1)
                qual = f"{rel}:{name}"
                self.symbols[qual] = SymbolInfo(name=name, qualname=qual, kind="function", file=rel, line=lineno)
                self.by_file.setdefault(rel, []).append(qual)

    def impact_of_changes(self, changed_files: Iterable[str], changed_symbols: Iterable[str] = ()) -> Dict[str, Any]:
        """Compute transitively impacted symbols, files, and related test files."""
        norm_files = {f.replace("\\", "/").lstrip("./") for f in changed_files}
        seed_syms: Set[str] = set(changed_symbols)
        for rel in norm_files:
            for q in self.by_file.get(rel, ()):
                seed_syms.add(q)
                seed_syms.add(self.symbols[q].name)

        impacted_syms: Set[str] = set()
        frontier = list(seed_syms)
        seen = set(frontier)
        while frontier:
            cur = frontier.pop()
            short = cur.rsplit(".", 1)[-1].rsplit(":", 1)[-1]
            for caller in self.callers.get(short, set()) | self.callers.get(cur, set()):
                if caller not in seen:
                    seen.add(caller)
                    impacted_syms.add(caller)
                    frontier.append(caller)

        impacted_files: Set[str] = set(norm_files)
        for q in impacted_syms:
            if q in self.symbols:
                impacted_files.add(self.symbols[q].file)

        # Also find files importing changed modules
        changed_mods = {f[:-3].replace("/", ".") for f in norm_files if f.endswith(".py")}
        changed_stems = {os.path.splitext(os.path.basename(f))[0] for f in norm_files}
        for rel, imps in self.imports_by_file.items():
            if any(m in imps or any(i.endswith("." + s) or i == s for i in imps for s in changed_stems)
                   for m in (changed_mods | changed_stems)):
                impacted_files.add(rel)

        related_tests = sorted(
            f for f in impacted_files
            if _is_test_file(f)
        )
        return {
            "changed_files": sorted(norm_files),
            "impacted_symbols": sorted(impacted_syms),
            "impacted_files": sorted(impacted_files),
            "related_tests": related_tests,
        }


def _is_test_file(rel: str) -> bool:
    base = os.path.basename(rel).lower()
    return (
        base.startswith("test_")
        or base.endswith("_test.py")
        or ".test." in base
        or ".spec." in base
        or "/tests/" in f"/{rel}/"
    )


class TraceabilityGraph:
    """Links Request -> Constraint/Assumption -> Decision -> CodeChange(Finding) -> Test -> Verification."""

    def build(self, state: State) -> Dict[str, Any]:
        nodes: Dict[str, Dict[str, Any]] = {}
        edges: List[Tuple[str, str]] = []
        claims_map = state.claims
        targets = state.dependency_targets()
        by_from_map: Dict[str, List[str]] = defaultdict(list)
        reverse: Dict[str, List[str]] = defaultdict(list)
        requests: List[str] = []

        for c in claims_map.values():
            for pat in c.depends_on:
                reverse[pat].append(c.id)
            if c.type == PROGRESS:
                continue
            cid = c.id
            if c.type == REQUEST:
                requests.append(cid)
            nodes[cid] = {
                "id": cid,
                "type": c.type,
                "status": c.status,
                "from": c.from_,
                "evidence": c.evidence,
                "source_ref": c.source_ref,
                "check": c.check,
                "verified_at": c.verified_at,
            }
            if c.from_ and c.from_ != cid:
                by_from_map[c.from_].append(cid)
                if c.from_ in claims_map:
                    edges.append((c.from_, cid))
            for dep in c.depends_on:
                for target_cid in targets(dep):
                    if target_cid != cid:
                        edges.append((target_cid, cid))

        state_pos: Optional[Dict[str, int]] = None
        req_links: Dict[str, Dict[str, List[str]]] = {}
        for rid in requests:
            has_rev = rid in reverse or any(wpat in reverse for wpat in _wildcards(rid))
            if has_rev:
                if state_pos is None:
                    state_pos = {cid: idx for idx, cid in enumerate(claims_map)}
                frontier = [rid]
                hit: Set[str] = set()
                expanded_pats: Set[str] = set()
                while frontier:
                    cur = frontier.pop()
                    for pat in (cur, *_wildcards(cur)):
                        if pat in expanded_pats:
                            continue
                        expanded_pats.add(pat)
                        for dep_cid in reverse.get(pat, ()):
                            if dep_cid != rid and dep_cid not in hit:
                                hit.add(dep_cid)
                                frontier.append(dep_cid)
                downstream = sorted(hit, key=state_pos.__getitem__)
            else:
                downstream = []
            by_from = by_from_map.get(rid, ())
            linked: Iterable[str] = dict.fromkeys([*downstream, *by_from]) if downstream else by_from
            constraints: List[str] = []
            assumptions: List[str] = []
            decisions: List[str] = []
            findings: List[str] = []
            verified: List[str] = []
            for i in linked:
                lc = claims_map.get(i)
                if lc is None:
                    continue
                ltype = lc.type
                if ltype == CONSTRAINT:
                    constraints.append(i)
                elif ltype == ASSUMPTION:
                    assumptions.append(i)
                elif ltype == DECISION:
                    decisions.append(i)
                elif ltype == FINDING:
                    findings.append(i)
                if lc.verified_at:
                    verified.append(i)
            req_links[rid] = {
                "constraints": constraints,
                "assumptions": assumptions,
                "decisions": decisions,
                "findings": findings,
                "verified": verified,
            }
        return {"nodes": nodes, "edges": list(dict.fromkeys(edges)), "requests": req_links}

#!/usr/bin/env python3
"""Eidos project-map scanner.

Walks the Eidos repository and emits ``docs/build/project-map.json`` following
the schema contract in ``docs/build/EXPLORATION.md`` §4 and the binding
decisions §5 (D1 pipeline, D2 status vocabulary, D3 status rubric, D4 embedding
pattern, D5 scale guardrail, D6 noise exclusions).

Usage::

    python scan_project.py                    # write <repo>/docs/build/project-map.json
    python scan_project.py --stdout           # emit JSON on stdout only (file not written)
    python scan_project.py --root PATH -o OUT

Default (no flags) writes the JSON file and prints a one-line summary to
stderr; stdout stays empty so it can be piped safely. ``--stdout`` emits only
the JSON document on stdout. Progress/diagnostics always go to stderr.

Node types: dir | module | class | function | file
Edge types: contains | imports | inherits | calls
Statuses:   working | degraded | broken | unknown   (D2)

Determinism: node ids are ``sha1(type\x1f path)[:12]``; output is sorted, so
rebuilds are diff-stable apart from ``meta.generated_at``.

Output format (schema v2): compact arrays with enum encoding.
See meta.node_schema / meta.edge_schema for field order.
Enums: type_enum, status_enum, group_enum, lang_enum, edge_type_enum.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Contract constants (EXPLORATION.md §4–§5)
# ---------------------------------------------------------------------------

SCHEMA_VERSION = 2
GENERATOR = "docs/build/scan_project.py"

# D6 — noise exclusions.
EXCLUDED_DIR_NAMES = {
    ".venv", ".git", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "node_modules",
}
EXCLUDED_DIR_SUFFIXES = (".egg-info",)
EXCLUDED_REL_DIRS = {"shared/build"}
EXCLUDED_FILE_NAMES = {"uv.lock"}
META_EXCLUDED = [
    ".venv", ".git", "__pycache__", "*.egg-info",
    ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "node_modules", "shared/build", "uv.lock",
]

# Key non-Python files kept as `file` nodes (§4 type rules).
KEY_FILE_NAMES = {"pyproject.toml", "config.yaml", "README.md"}
KEY_FILE_SUFFIXES = (".service",)
KEY_FILE_LANGUAGES = {
    "pyproject.toml": "toml",
    "config.yaml": "yaml",
    "README.md": "markdown",
}

TEST_FILE_RE = re.compile(r"^(test_.+|.+_test)\.py$")

# D3 — status rubric weights.
W_TESTS = 2.0
W_GIT = 1.0
W_PARSE = 1.0
W_PACKAGE_TESTS = 0.5
W_PARSE_FAIL = -3.0
THRESHOLD_WORKING = 2.5
THRESHOLD_DEGRADED = 1.0
GIT_SINCE = "30 days ago"

# D5 / §4 edge budget: keep total edges <= ~6000; sample `calls` if needed.
TOTAL_EDGE_BUDGET = 6000
CALLS_EDGE_BUDGET = 2000

EDGE_WEIGHTS = {"contains": 1.0, "imports": 0.8, "inherits": 0.9, "calls": 0.4}

# Enum vocabularies (populated during scan, frozen in meta)
STATUS_STATUSES = ("working", "degraded", "broken", "unknown")
NODE_TYPES = ("dir", "module", "class", "function", "file")
EDGE_TYPES = ("contains", "imports", "inherits", "calls")

DOCSTRING_MAX = 240

# Node filtering (D5 scale guardrail)
IMPORTANT_GROUPS = {"services", "shared", "hermes"}
MIN_MODULE_IMPORTANCE = 15.0
MAX_FUNCS_PER_MODULE = 20


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def node_id(kind: str, path: str) -> str:
    """Stable 12-hex id of (type, path) — rebuilds are diff-stable (§4)."""
    return hashlib.sha1(f"{kind}\x1f{path}".encode("utf-8")).hexdigest()[:12]


def iso_z(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def epoch_secs(timestamp: float) -> int:
    return int(timestamp)


def first_docstring_line(node) -> str:
    """First line of a docstring, whitespace-collapsed, trimmed to 240 chars."""
    try:
        doc = ast.get_docstring(node, clean=True)
    except Exception:
        doc = None
    if not doc:
        return ""
    for line in doc.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:DOCSTRING_MAX]
    return ""


def dotted_from_expr(expr):
    """Best-effort dotted name of a base-class / attribute expression."""
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        parent = dotted_from_expr(expr.value)
        return f"{parent}.{expr.attr}" if parent else expr.attr
    if isinstance(expr, ast.Subscript):  # Generic[...] / dict[...] bases
        return dotted_from_expr(expr.value)
    if isinstance(expr, ast.Call):  # e.g. NamedTuple("X", [...])
        return dotted_from_expr(expr.func)
    return None


def is_main_guard(module: ast.Module) -> bool:
    """True if the module has an `if __name__ == "__main__":` guard."""
    for node in ast.walk(module):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if (isinstance(test, ast.Compare)
                and len(test.ops) == 1
                and isinstance(test.ops[0], ast.Eq)
                and isinstance(test.left, ast.Name)
                and test.left.id == "__name__"
                and any(isinstance(c, ast.Constant) and c.value == "__main__"
                        for c in test.comparators)):
            return True
    return False


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__") and len(name) > 4


def _is_private(name: str) -> bool:
    return name.startswith("_") and not _is_dunder(name)


def _should_include_func(name: str, module_importance: float,
                         module_has_tests: bool, module_group: str) -> bool:
    """Filter: no dunder, no private, only in important modules."""
    if _is_dunder(name) or _is_private(name):
        return False
    if module_importance >= MIN_MODULE_IMPORTANCE:
        return True
    if module_has_tests:
        return True
    if module_group in IMPORTANT_GROUPS:
        return True
    return False


def _should_include_class(name: str, node: ast.ClassDef,
                          module_importance: float,
                          module_has_tests: bool, module_group: str) -> bool:
    """Filter: only classes with docstring OR >=3 public methods, in important modules."""
    if _is_dunder(name) or _is_private(name):
        return False
    # Check if class has docstring
    has_doc = bool(ast.get_docstring(node, clean=True))
    # Count public methods
    pub_methods = sum(
        1 for m in node.body
        if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not m.name.startswith("_")
    )
    if not (has_doc or pub_methods >= 3):
        return False
    # Module importance gate
    if module_importance >= MIN_MODULE_IMPORTANCE:
        return True
    if module_has_tests:
        return True
    if module_group in IMPORTANT_GROUPS:
        return True
    return False


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------

class Scanner:
    def __init__(self, root: Path):
        self.root = root
        self.nodes: dict[str, dict] = {}          # id -> node (internal fields)
        self.edges: list[dict] = []
        self.edge_ids: set[str] = set()
        self.path_to_id: dict[str, str] = {}      # repo-relative path -> node id
        self.modules: dict[str, dict] = {}        # rel .py path -> parse info
        self.dotted: dict[str, list[str]] = {}    # dotted alias -> [rel paths]
        self.class_index: dict[str, list[tuple[str, str]]] = {}  # name -> [(id, path)]
        self.dir_child_ids: dict[str, list[str]] = {}
        self.warnings: list[str] = []
        self._dir_stats: dict[str, dict] = {}     # dir path -> {py, py_ok, size}
        self._unit_cache: dict[str, str | None] = {}
        self._unit_test_count: Counter = Counter()
        self._unit_qualifies: dict[str, bool] = {}
        self._import_edges_by_source: dict[str, list[str]] = {}  # module path -> target ids

        # Enum builders (populated during scan)
        self._groups: set[str] = set()
        self._languages: set[str] = set()

    # -- walk ------------------------------------------------------------

    def _dir_excluded(self, parent_parts: list[str], name: str) -> bool:
        if name in EXCLUDED_DIR_NAMES or name.endswith(EXCLUDED_DIR_SUFFIXES):
            return True
        return "/".join(parent_parts + [name]) in EXCLUDED_REL_DIRS

    def _add_node(self, node: dict) -> bool:
        if node["id"] in self.nodes:
            self.warnings.append(
                f"duplicate node id {node['id']} for {node['path']} — kept first")
            return False
        self.nodes[node["id"]] = node
        self.path_to_id[node["path"]] = node["id"]
        return True

    def _add_edge(self, source: str, target: str, etype: str,
                  meta: dict | None = None) -> None:
        if source == target:
            return
        eid = f"{source}\u2192{target}|{etype}"
        if eid in self.edge_ids:
            return
        self.edge_ids.add(eid)
        edge = {"source": source, "target": target,
                "type": etype, "weight": EDGE_WEIGHTS[etype]}
        if meta:
            edge["meta"] = meta
        self.edges.append(edge)
        if etype == "imports":
            self._import_edges_by_source.setdefault(source, []).append(target)

    def _dir_ancestors(self, rel_dir_parts: list[str]) -> list[str]:
        return ["/".join(rel_dir_parts[:i]) for i in range(1, len(rel_dir_parts))]

    def walk(self) -> None:
        """Phase 1: create dir/module/file nodes; parse every .py file."""
        def onerror(err):
            self.warnings.append(f"walk error: {err}")

        for dirpath, dirnames, filenames in os.walk(self.root, onerror=onerror):
            rel_dir = os.path.relpath(dirpath, self.root)
            parts = [] if rel_dir == "." else rel_dir.split(os.sep)
            dirnames[:] = sorted(d for d in dirnames
                                 if not self._dir_excluded(parts, d))
            rel_dir_posix = "/".join(parts)
            self._dir_stats.setdefault(
                rel_dir_posix, {"py": 0, "py_ok": 0, "size": 0})

            if parts:
                try:
                    st = os.stat(dirpath)
                except OSError as exc:
                    self.warnings.append(f"stat failed {rel_dir_posix}: {exc}")
                    continue
                did = node_id("dir", rel_dir_posix)
                self._groups.add(parts[0])
                self._add_node({
                    "id": did, "label": parts[-1], "type": "dir",
                    "path": rel_dir_posix, "language": None,
                    "docstring": "", "size": 0, "mtime": epoch_secs(st.st_mtime),
                    "group": parts[0], "depth": len(parts) - 1,
                    "collapsed": len(parts) - 1 > 2, "hidden": False,
                    "_ancestors": self._dir_ancestors(parts),
                })

            for fname in sorted(filenames):
                if fname in EXCLUDED_FILE_NAMES:
                    continue
                fpath = Path(dirpath) / fname
                rel = f"{rel_dir_posix}/{fname}" if rel_dir_posix else fname
                try:
                    st = fpath.stat()
                except OSError as exc:
                    self.warnings.append(f"stat failed {rel}: {exc}")
                    continue
                if fname.endswith(".py"):
                    self._parse_module(rel, fpath, st, parts)
                elif fname in KEY_FILE_NAMES or fname.endswith(KEY_FILE_SUFFIXES):
                    lang = KEY_FILE_LANGUAGES.get(
                        fname, "systemd" if fname.endswith(".service") else None)
                    if lang:
                        self._languages.add(lang)
                    self._groups.add(parts[0] if parts else "root")
                    self._add_node({
                        "id": node_id("file", rel), "label": fname,
                        "type": "file", "path": rel, "language": lang,
                        "docstring": "", "size": st.st_size,
                        "mtime": epoch_secs(st.st_mtime),
                        "group": parts[0] if parts else "root",
                        "depth": len(parts),
                        "collapsed": False, "hidden": False,
                        "_ancestors": self._dir_ancestors(parts),
                    })

    def _parse_module(self, rel: str, fpath: Path, st, parts: list[str]) -> None:
        mid = node_id("module", rel)
        depth = len(parts)
        group = parts[0] if parts else "root"
        self._groups.add(group)
        self._languages.add("python")

        info = {
            "id": mid, "path": rel, "parsed": False, "parse_error": None,
            "unreadable": False, "tree": None, "loc": 0, "has_main": False,
            "has_top_main_func": False, "classes": [], "funcs": [],
            "methods": [], "imports": [], "bases": [],
            "candidate_funcs": [], "candidate_classes": [], "candidate_methods": [],
        }
        self.modules[rel] = info
        stats = self._dir_stats.setdefault(
            "/".join(parts), {"py": 0, "py_ok": 0, "size": 0})
        stats["py"] += 1

        try:
            source = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.warnings.append(f"read failed {rel}: {exc}")
            info["unreadable"] = True
            source = None

        tree = None
        if source is not None:
            try:
                tree = ast.parse(source, filename=rel)
                info["parsed"] = True
                info["tree"] = tree
                stats["py_ok"] += 1
            except SyntaxError as exc:
                info["parse_error"] = f"SyntaxError line {exc.lineno}: {exc.msg}"
            except (ValueError, RecursionError) as exc:
                info["parse_error"] = f"{type(exc).__name__}: {exc}"

        fname = rel.rsplit("/", 1)[-1]
        if fname == "__init__.py":
            label = Path(rel).parent.name or Path(rel).stem
        else:
            label = Path(rel).stem
        self._add_node({
            "id": mid, "label": label, "type": "module",
            "path": rel, "language": "python",
            "docstring": first_docstring_line(tree) if tree else "",
            "size": st.st_size, "mtime": epoch_secs(st.st_mtime),
            "group": group, "depth": depth,
            "collapsed": depth > 2, "hidden": False,
            "_ancestors": self._dir_ancestors(parts),
        })
        if tree is None or source is None:
            return

        info["loc"] = sum(1 for ln in source.splitlines() if ln.strip())
        info["has_main"] = is_main_guard(tree)

        top_classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
        for n in top_classes:
            info["classes"].append((n.name, n))
            cid = node_id("class", f"{rel}::{n.name}")
            self.class_index.setdefault(n.name, []).append((cid, rel))
            self._add_node({
                "id": cid, "label": n.name, "type": "class",
                "path": f"{rel}::{n.name}", "language": "python",
                "docstring": first_docstring_line(n), "size": st.st_size,
                "mtime": epoch_secs(st.st_mtime), "group": group,
                "depth": depth + 1, "collapsed": True, "hidden": False,
                "_ancestors": self._dir_ancestors(parts),
                "_parent_module": rel,
            })
            for base in n.bases:
                dotted = dotted_from_expr(base)
                if dotted:
                    info["bases"].append((n.name, dotted, n.lineno))

        # Methods of classes whose file has <= 3 classes (bounded, §4 type rules).
        if len(top_classes) <= 3:
            for n in top_classes:
                for m in n.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        info["methods"].append((m.name, n.name, m))

        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                info["funcs"].append((n.name, n))
                if n.name == "main":
                    info["has_top_main_func"] = True

        # Import records (resolution happens in phase `imports`).
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                info["imports"].append({
                    "line": n.lineno, "level": 0, "module": None,
                    "names": [(a.name, a.asname) for a in n.names],
                    "plain": True,
                })
            elif isinstance(n, ast.ImportFrom):
                info["imports"].append({
                    "line": n.lineno, "level": n.level,
                    "module": n.module,
                    "names": [(a.name, a.asname) for a in n.names],
                    "plain": False,
                })

        # Method function nodes (after classes so class_index is complete).
        if len(top_classes) <= 3:
            for mname, cname, m in info["methods"]:
                fid = node_id("function", f"{rel}::{cname}.{mname}")
                self._add_node({
                    "id": fid, "label": mname, "type": "function",
                    "path": f"{rel}::{cname}.{mname}", "language": "python",
                    "docstring": first_docstring_line(m), "size": st.st_size,
                    "mtime": epoch_secs(st.st_mtime), "group": group,
                    "depth": depth + 1, "collapsed": True, "hidden": True,
                    "_ancestors": self._dir_ancestors(parts),
                    "_parent_module": rel,
                })

    # -- dotted-name index ------------------------------------------------

    def build_dotted_index(self) -> None:
        """Phase 2: register importable dotted aliases for every module."""
        for rel, info in sorted(self.modules.items()):
            parts = rel.split("/")
            stem = parts[-1][:-3]  # strip .py
            dir_parts = parts[:-1]

            # Package chain: walk up while dirs contain __init__.py.
            chain = list(reversed(self._chain_up(dir_parts)))

            aliases: list[str] = []
            if parts[-1] == "__init__.py":
                if chain:
                    aliases.append(".".join(chain))
            else:
                if chain:
                    aliases.append(".".join(chain + [stem]))
                if "src" in dir_parts:
                    i = len(dir_parts) - 1 - dir_parts[::-1].index("src")
                    tail = dir_parts[i + 1:] + [stem]
                    if tail:
                        aliases.append(".".join(tail))
                aliases.append(".".join(parts[:-1] + [stem]))

            for alias in aliases:
                self.dotted.setdefault(alias, []).append(rel)

    def _chain_up(self, dir_parts: list[str]) -> list[str]:
        """Package dir names from innermost __init__-bearing dir upward."""
        chain: list[str] = []
        for i in range(len(dir_parts), 0, -1):
            d = dir_parts[:i]
            if (self.root.joinpath(*d, "__init__.py")).exists():
                chain.append(d[-1])
            else:
                break
        return chain

    def _resolve_dotted(self, dotted: str) -> str | None:
        cands = self.dotted.get(dotted)
        if not cands:
            return None
        best = sorted(cands, key=lambda p: (len(p.split("/")), p))[0]
        return self.path_to_id.get(best)

    def _resolve_path(self, rel: str) -> str | None:
        return self.path_to_id.get(rel)

    # -- imports -----------------------------------------------------------

    def resolve_imports(self) -> None:
        """Phase 3a: resolve intra-repo imports -> `imports` edges."""
        self._resolved_import_targets: dict[str, list[str]] = {}
        for rel, info in sorted(self.modules.items()):
            targets: list[str] = []
            for rec in info["imports"]:
                for target in self._resolve_import_record(rel, rec):
                    self._add_edge(info["id"], target, "imports",
                                   meta={"line": rec["line"]})
                    targets.append(target)
            self._resolved_import_targets[rel] = targets

    def _resolve_import_record(self, rel: str, rec: dict) -> list[str]:
        """Return resolved node ids for one import statement (may be empty)."""
        results: list[str] = []
        level, module = rec["level"], rec["module"]
        names = rec["names"]

        if level == 0:
            if rec["plain"]:
                for dotted, _alias in names:
                    tid = self._resolve_dotted(dotted)
                    if tid:
                        results.append(tid)
            else:
                submodules = []
                for name, _alias in names:
                    if not name.isidentifier():
                        continue
                    tid = self._resolve_dotted(f"{module}.{name}")
                    if tid:
                        submodules.append(tid)
                if submodules:
                    results.extend(dict.fromkeys(submodules))
                else:
                    tid = self._resolve_dotted(module or "")
                    if tid:
                        results.append(tid)
        else:
            base_parts = rel.split("/")[:-1]
            for _ in range(level - 1):
                if not base_parts:
                    break
                base_parts = base_parts[:-1]
            base_rel = "/".join(base_parts)

            def pkg_node(rel_dir: str) -> str | None:
                init = f"{rel_dir}/__init__.py" if rel_dir else "__init__.py"
                tid = self._resolve_path(init)
                if tid:
                    return tid
                return self._resolve_path(rel_dir)

            if module:
                mod_rel = f"{base_rel}/{module.replace('.', '/')}" \
                    if base_rel else module.replace(".", "/")
                tid = self._resolve_path(f"{mod_rel}.py")
                if not tid:
                    tid = pkg_node(mod_rel)
                if not tid:
                    for name, _alias in names:
                        if not name.isidentifier():
                            continue
                        tid = self._resolve_path(f"{mod_rel}/{name}.py")
                        if tid:
                            results.append(tid)
                            break
                if tid:
                    results.append(tid)
            else:
                found = False
                for name, _alias in names:
                    if not name.isidentifier():
                        continue
                    cand = f"{base_rel}/{name}" if base_rel else name
                    tid = self._resolve_path(f"{cand}.py") or pkg_node(cand)
                    if tid:
                        results.append(tid)
                        found = True
                if not found:
                    tid = pkg_node(base_rel)
                    if tid:
                        results.append(tid)
        return list(dict.fromkeys(results))

    # -- inheritance -------------------------------------------------------

    def resolve_inherits(self) -> None:
        """Phase 3b: ClassDef bases -> `inherits` edges to in-repo classes."""
        for rel, info in sorted(self.modules.items()):
            mod_id = info["id"]
            for cname, dotted, lineno in info["bases"]:
                last = dotted.split(".")[-1]
                cands = self.class_index.get(last)
                if not cands:
                    continue
                cid = self._pick_base(cands, rel)
                sub_id = self.path_to_id.get(f"{rel}::{cname}")
                if cid and sub_id:
                    self._add_edge(sub_id, cid, "inherits",
                                   meta={"line": lineno, "base": dotted})

    def _pick_base(self, cands: list[tuple[str, str]], rel: str) -> str | None:
        """Choose deterministically: same file > same dir > shortest path."""
        rel_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""

        def score(item):
            cid, path = item
            path_dir = path.rsplit("/", 1)[0] if "/" in path else ""
            if path == rel:
                return (0, path)
            if path_dir == rel_dir:
                return (1, path)
            return (2, len(path.split("/")), path)

        best = min(cands, key=score)
        return best[0]

    # -- calls -------------------------------------------------------------

    def resolve_calls(self) -> None:
        """Phase 3c: same-file / same-package call sites -> `calls` edges.

        Best-effort by design (§4): only calls resolving to top-level defs in
        the same file, or to top-level defs of sibling modules in the same
        directory (directly or via an import alias). Total edges are capped;
        overshoot is stride-sampled deterministically.
        """
        dir_stems: dict[str, dict[str, str]] = {}
        for rel in self.modules:
            d = rel.rsplit("/", 1)[0] if "/" in rel else ""
            dir_stems.setdefault(d, {})[Path(rel).stem] = rel

        def top_defs(rel: str) -> dict[str, str]:
            info = self.modules[rel]
            defs = {}
            for name, _node in info["funcs"]:
                fid = self.path_to_id.get(f"{rel}::{name}")
                if fid:
                    defs[name] = fid
            for name, _node in info["classes"]:
                cid = self.path_to_id.get(f"{rel}::{name}")
                if cid:
                    defs[name] = cid
            return defs

        id_to_module_rel = {info["id"]: rel
                            for rel, info in self.modules.items()}
        local_defs_cache: dict[str, dict[str, str]] = {}
        for rel in self.modules:
            local_defs_cache[rel] = top_defs(rel)

        collected: list[tuple[str, int, str, str]] = []
        for rel, info in sorted(self.modules.items()):
            if not info["parsed"]:
                continue
            src_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""
            local = local_defs_cache[rel]
            siblings = dir_stems.get(src_dir, {})
            sibling_defs = {stem: top_defs(srel)
                            for stem, srel in siblings.items()
                            if srel != rel}
            alias_target: dict[str, str] = {}
            for rec in info["imports"]:
                if rec["level"] == 0 and rec["plain"]:
                    for dotted, alias in rec["names"]:
                        head = dotted.split(".")[0]
                        tid = self._resolve_dotted(head) or self._resolve_dotted(dotted)
                        if tid:
                            alias_target[alias or head] = tid
                elif rec["level"] == 0 and rec["module"]:
                    mod_tid = self._resolve_dotted(rec["module"])
                    for name, alias in rec["names"]:
                        if not name.isidentifier():
                            continue
                        sub = self._resolve_dotted(f"{rec['module']}.{name}")
                        alias_target[alias or name] = sub or mod_tid or ""

            def record(line: int, src_id: str, tgt_id: str | None) -> None:
                if tgt_id and tgt_id != src_id:
                    collected.append((rel, line, src_id, tgt_id))

            for n in ast.walk(info["tree"]):
                if not isinstance(n, ast.Call):
                    continue
                func = n.func
                if isinstance(func, ast.Name):
                    record(n.lineno, info["id"], local.get(func.id))
                elif isinstance(func, ast.Attribute) \
                        and isinstance(func.value, ast.Name):
                    holder = func.value.id
                    tgt_mod = alias_target.get(holder)
                    if tgt_mod and tgt_mod in self.nodes:
                        tgt_rel = id_to_module_rel.get(tgt_mod)
                        if tgt_rel:
                            tgt_dir = tgt_rel.rsplit("/", 1)[0] if "/" in tgt_rel else ""
                            if tgt_dir == src_dir and func.attr in sibling_defs.get(
                                    Path(tgt_rel).stem, {}):
                                record(n.lineno, info["id"],
                                       sibling_defs[Path(tgt_rel).stem][func.attr])
                                continue
                    stem_defs = sibling_defs.get(holder)
                    if stem_defs and func.attr in stem_defs:
                        record(n.lineno, info["id"], stem_defs[func.attr])

        collected.sort(key=lambda t: (t[0], t[1]))
        budget = max(0, min(CALLS_EDGE_BUDGET,
                            TOTAL_EDGE_BUDGET - len(self.edges)))
        if len(collected) > budget and budget > 0:
            step = len(collected) / budget
            collected = [collected[int(i * step)] for i in range(budget)]
            self.warnings.append(
                f"calls edges sampled {len(collected)} of collected set "
                f"(budget {budget})")
        for _rel, line, src_id, tgt_id in collected:
            self._add_edge(src_id, tgt_id, "calls", meta={"line": line})

    # -- contains ----------------------------------------------------------

    def build_contains_edges(self) -> None:
        """Phase 3d: dir -> direct child, module -> class/function."""
        for nid, node in self.nodes.items():
            path = node["path"]
            if node["type"] in ("class", "function"):
                parent_rel = node["_parent_module"]
                parent_id = self.path_to_id.get(parent_rel)
            else:
                parent_rel = path.rsplit("/", 1)[0] if "/" in path else ""
                parent_id = self.path_to_id.get(parent_rel) if parent_rel else None
            if parent_id:
                self._add_edge(parent_id, nid, "contains")

    # -- git context -------------------------------------------------------

    def git_context(self) -> tuple[set[str], set[str]] | None:
        """Files (and their ancestor dirs) touched in the last 30 days."""
        try:
            proc = subprocess.run(
                ["git", "-C", str(self.root), "log",
                 f"--since={GIT_SINCE}", "--name-only", "--pretty=format:"],
                capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.warnings.append(f"git log unavailable: {exc}")
            return None
        if proc.returncode != 0:
            self.warnings.append(
                f"git log failed (rc={proc.returncode}): {proc.stderr.strip()[:200]}")
            return None
        files = {ln.strip() for ln in proc.stdout.splitlines() if ln.strip()}
        dirs: set[str] = set()
        for f in files:
            parts = f.split("/")
            for i in range(1, len(parts)):
                dirs.add("/".join(parts[:i]))
        return files, dirs

    # -- test coverage -----------------------------------------------------

    def test_coverage(self) -> tuple[set[str], set[str]]:
        """(covered module paths, covered dir paths) per D3 +2 rule."""
        covered_modules: set[str] = set()
        for rel, targets in self._resolved_import_targets.items():
            is_test = (rel.startswith("tests/")
                       or bool(TEST_FILE_RE.match(rel.rsplit("/", 1)[-1]))
                       or "/tests/" in rel)
            if not is_test:
                continue
            for tid in targets:
                tpath = self.nodes[tid]["path"]
                if self.nodes[tid]["type"] == "module":
                    covered_modules.add(tpath)
        module_rels = list(self.modules)
        for rel in module_rels:
            d, fname = (rel.rsplit("/", 1) + [""])[:2] if "/" in rel else ("", rel)
            stem = fname[:-3]
            sib1 = f"{d}/test_{stem}.py" if d else f"test_{stem}.py"
            sib2 = f"{d}/{stem}_test.py" if d else f"{stem}_test.py"
            if any(s in self.modules for s in (sib1, sib2)):
                covered_modules.add(rel)
        covered_dirs: set[str] = set()
        for rel in covered_modules:
            parts = rel.split("/")
            for i in range(1, len(parts)):
                covered_dirs.add("/".join(parts[:i]))
        for d in self._dir_stats:
            if d and "tests" in d.split("/"):
                covered_dirs.add(d)
        return covered_modules, covered_dirs

    # -- package unit (D3 +0.5 bonus) -------------------------------------

    def unit_of(self, rel_dir: str) -> str | None:
        """Nearest ancestor dir (inclusive) holding pyproject.toml.

        The repo root is excluded when it is a uv workspace manifest (it is a
        workspace, not a package): its nodes get no package bonus.
        """
        if rel_dir in self._unit_cache:
            return self._unit_cache[rel_dir]
        parts = rel_dir.split("/") if rel_dir else []
        result: str | None = None
        for i in range(len(parts), -1, -1):
            cand = "/".join(parts[:i])
            if (self.root / cand / "pyproject.toml").exists() if cand else \
                    (self.root / "pyproject.toml").exists():
                result = cand if cand else ""
                break
        if result == "":
            try:
                text = (self.root / "pyproject.toml").read_text(
                    encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            if "[tool.uv.workspace]" in text:
                result = None
        self._unit_cache[rel_dir] = result
        return result

    def unit_qualifies(self, unit: str | None) -> bool:
        """Package tests exist somewhere in the unit and nothing is recorded
        as failing (deterministic green-proxy; pytest is NOT executed —
        services touch hardware/network)."""
        if not unit:
            return False
        if unit in self._unit_qualifies:
            return self._unit_qualifies[unit]
        has_tests = self._unit_test_count.get(unit, 0) > 0
        red = False
        lf = self.root / unit / ".pytest_cache" / "v" / "cache" / "lastfailed" \
            if unit else \
            self.root / ".pytest_cache" / "v" / "cache" / "lastfailed"
        if lf.exists():
            try:
                data = json.loads(lf.read_text(encoding="utf-8",
                                              errors="replace"))
                red = bool(data)
            except (OSError, ValueError) as exc:
                self.warnings.append(f"lastfailed unreadable {lf}: {exc}")
                red = True
        result = has_tests and not red
        self._unit_qualifies[unit] = result
        return result

    def register_unit_test_counts(self) -> None:
        """Count test files per nearest package unit (one pass, no re-walk)."""
        for rel in self.modules:
            if not (TEST_FILE_RE.match(rel.rsplit("/", 1)[-1])
                    or rel.startswith("tests/") or "/tests/" in rel):
                continue
            unit = self.unit_of(rel.rsplit("/", 1)[0] if "/" in rel else "")
            if unit is not None:
                self._unit_test_count[unit] += 1

    # -- status (D3) --------------------------------------------------------

    def assign_status(self, git_ctx, covered_modules, covered_dirs,
                      subtree_stats) -> None:
        """Phase 4: D3 rubric — deterministic status per node."""
        touched_files, touched_dirs = git_ctx if git_ctx else (set(), set())
        error_log_dirs = self._error_log_dirs()

        for nid, node in self.nodes.items():
            ntype = node["type"]
            path = node["path"]
            indicators: list[str] = []
            score = 0.0
            parse_failed = False
            error_log = False

            if ntype == "module":
                info = self.modules[path]
                covered = path in covered_modules
                git_hit = path in touched_files
                parses = info["parsed"]
                parse_failed = bool(info["parse_error"])
                pkg_ok = self.unit_qualifies(self.unit_of(
                    path.rsplit("/", 1)[0] if "/" in path else ""))
                error_log = self._dir_of(path) in error_log_dirs
            elif ntype in ("class", "function"):
                parent_rel = node["_parent_module"]
                covered = parent_rel in covered_modules
                git_hit = parent_rel in touched_files
                parses = True
                pkg_ok = self.unit_qualifies(self.unit_of(
                    parent_rel.rsplit("/", 1)[0] if "/" in parent_rel else ""))
            elif ntype == "dir":
                covered = path in covered_dirs
                git_hit = path in touched_dirs
                py, py_ok, _sz = subtree_stats.get(path, (0, 0, 0))
                parses = py > 0 and py_ok == py
                pkg_ok = self.unit_qualifies(self.unit_of(path))
            else:  # file
                covered = False
                git_hit = path in touched_files
                parses = None
                pkg_ok = self.unit_qualifies(self.unit_of(
                    path.rsplit("/", 1)[0] if "/" in path else ""))

            if covered:
                score += W_TESTS
                indicators.append("has_tests")
            if git_ctx and git_hit:
                score += W_GIT
                indicators.append("recent_git")
            if parses:
                score += W_PARSE
                indicators.append("parses_clean")
            if pkg_ok:
                score += W_PACKAGE_TESTS
                indicators.append("package_tests")
            if error_log:
                indicators.append("error_log")
            if parse_failed:
                indicators.append("parse_failed")

            if parse_failed or error_log:
                node["status"] = "broken"
                node["status_confidence"] = 1.0
                node["status_score"] = W_PARSE_FAIL
            else:
                if score >= THRESHOLD_WORKING:
                    node["status"] = "working"
                elif score >= THRESHOLD_DEGRADED:
                    node["status"] = "degraded"
                else:
                    node["status"] = "unknown"
                positives = sum(1 for i in indicators
                                if i in ("has_tests", "recent_git",
                                         "parses_clean", "package_tests"))
                node["status_confidence"] = round(
                    min(1.0, 0.2 + 0.3 * positives), 2)
                node["status_score"] = round(score, 2)
            node["status_indicators"] = indicators

    def _dir_of(self, rel: str) -> str:
        return rel.rsplit("/", 1)[0] if "/" in rel else ""

    def _error_log_dirs(self) -> set[str]:
        """Dirs containing a *.log with error markers (D3 -3 clause)."""
        hit: set[str] = set()
        for rel, info in self.modules.items():
            d = self._dir_of(rel)
            if d in hit:
                continue
            dpath = self.root / d if d else self.root
            try:
                logs = [p for p in dpath.iterdir()
                        if p.is_file() and p.suffix == ".log"]
            except OSError:
                continue
            for lp in logs:
                try:
                    head = lp.read_text(encoding="utf-8",
                                        errors="replace")[:65536]
                except OSError:
                    continue
                if "Traceback" in head or "ERROR" in head:
                    hit.add(d)
        return hit

    # -- importance & radius -------------------------------------------------

    def assign_importance_radius(self, doc_text: str) -> None:
        """Phase 5: importance (0-100). Radius computed in viewer."""
        in_degree: Counter = Counter()
        for e in self.edges:
            if e["type"] == "imports":
                in_degree[e["target"]] += 1

        base_imp = {"dir": 12.0, "module": 6.0, "class": 3.0,
                    "function": 1.5, "file": 2.0}

        for nid, node in self.nodes.items():
            ntype = node["type"]
            path = node["path"]
            imp = base_imp[ntype]

            imp += min(18.0, 1.2 * in_degree.get(nid, 0))

            if ntype == "module":
                info = self.modules[path]
                imp += min(12.0, info["loc"] / 40.0)
                if info["has_main"]:
                    imp += 6.0
                if info["has_top_main_func"]:
                    imp += 3.0
                if "has_tests" in node.get("status_indicators", []):
                    imp += 8.0
            elif ntype in ("class", "function"):
                if "has_tests" in node.get("status_indicators", []):
                    imp += 4.0

            if ntype == "dir":
                parts = path.split("/")
                if (len(parts) == 2 and parts[0] == "services") \
                        or parts == ["shared"] \
                        or (len(parts) == 3 and parts[:2] == ["hermes", "plugins"]):
                    imp += 15.0

            label = node["label"]
            if ntype != "function" and len(label) >= 4 and label in doc_text:
                imp += 5.0
            elif path in doc_text:
                imp += 5.0

            node["importance"] = round(max(0.0, min(100.0, imp)), 1)

    def collect_doc_text(self) -> str:
        """docs/adr/*, migration_plans/*, README, architecture docs (for +5)."""
        chunks: list[str] = []
        for pattern in ("docs/adr/*", "docs/*.md", "migration_plans/*"):
            for p in sorted(self.root.glob(pattern)):
                if p.is_file() and p.suffix in (".md", ".txt", ""):
                    try:
                        chunks.append(p.read_text(encoding="utf-8",
                                                  errors="replace"))
                    except OSError:
                        continue
        for p in (self.root / "README.md",):
            try:
                chunks.append(p.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
        return "\n".join(chunks)

    # -- dir subtree sizes ---------------------------------------------------

    def compute_subtree_stats(self) -> dict[str, tuple[int, int, int]]:
        """(py_files, parsed_ok, bytes) aggregated over each dir's subtree."""
        stats: dict[str, list[int]] = {d: [0, 0, 0] for d in self._dir_stats}
        for nid, node in self.nodes.items():
            if node["type"] not in ("module", "file"):
                continue
            info = self.modules.get(node["path"])
            parsed = bool(info["parsed"]) if info else False
            path = node["path"]
            targets = node["_ancestors"]
            if "/" in path:
                targets = [path.rsplit("/", 1)[0]] + targets
            for a in targets:
                if a in stats:
                    stats[a][0] += 1
                    stats[a][1] += 1 if parsed else 0
                    stats[a][2] += node["size"]
        return {d: (v[0], v[1], v[2]) for d, v in stats.items()}

    def finalize_dir_sizes(self, subtree_stats) -> None:
        for node in self.nodes.values():
            if node["type"] == "dir":
                node["size"] = max(
                    4096, subtree_stats.get(node["path"], (0, 0, 0))[2])

    # -- filtering & compaction ---------------------------------------------

    def _filter_nodes(self) -> None:
        """Apply D5 scale guardrail: remove filtered functions/classes/edges."""
        # 1. Determine important modules (before filtering, using current importance)
        # We need a first pass to compute importance for modules
        # Actually, importance is computed later. For now, use heuristic:
        # module is important if it has tests, has_main, or group in IMPORTANT_GROUPS
        important_modules: set[str] = set()
        for rel, info in self.modules.items():
            mod_node = self.nodes.get(info["id"])
            if not mod_node:
                continue
            has_tests = "has_tests" in mod_node.get("status_indicators", [])
            if info["has_main"] or has_tests or mod_node["group"] in IMPORTANT_GROUPS:
                important_modules.add(rel)

        # 2. Mark nodes to keep
        keep: set[str] = set()
        funcs_per_module: Counter = Counter()

        for nid, node in self.nodes.items():
            ntype = node["type"]
            if ntype in ("dir", "module", "file"):
                keep.add(nid)
                continue
            if ntype == "function":
                parent_rel = node["_parent_module"]
                label = node["label"]
                # Check module importance (approximate via parent module node)
                mod_node = self.nodes.get(self.path_to_id.get(parent_rel))
                mod_importance = mod_node.get("importance", 0) if mod_node else 0
                mod_has_tests = "has_tests" in (mod_node.get("status_indicators", []) if mod_node else [])
                mod_group = mod_node.get("group", "") if mod_node else ""

                if not _should_include_func(label, mod_importance, mod_has_tests, mod_group):
                    continue
                # Cap per module
                if funcs_per_module[parent_rel] >= MAX_FUNCS_PER_MODULE:
                    continue
                funcs_per_module[parent_rel] += 1
                keep.add(nid)
            elif ntype == "class":
                parent_rel = node["_parent_module"]
                label = node["label"]
                # Need the AST node to check docstring/public methods
                # Find it in module info
                mod_info = self.modules.get(parent_rel)
                class_node = None
                if mod_info:
                    for cname, cnode in mod_info["classes"]:
                        if cname == label:
                            class_node = cnode
                            break
                mod_node = self.nodes.get(self.path_to_id.get(parent_rel))
                mod_importance = mod_node.get("importance", 0) if mod_node else 0
                mod_has_tests = "has_tests" in (mod_node.get("status_indicators", []) if mod_node else [])
                mod_group = mod_node.get("group", "") if mod_node else ""

                if class_node and not _should_include_class(label, class_node, mod_importance, mod_has_tests, mod_group):
                    continue
                keep.add(nid)

        # 3. Remove non-kept nodes and their edges
        removed = set(self.nodes.keys()) - keep
        if removed:
            self.warnings.append(f"filtered out {len(removed)} nodes (D5 guardrail)")
        for nid in removed:
            self.nodes.pop(nid, None)
            self.path_to_id.pop(self.nodes.get(nid, {}).get("path", ""), None)

        # Filter edges
        self.edges = [e for e in self.edges
                      if e["source"] in keep and e["target"] in keep]
        self.edge_ids = {f"{e['source']}\u2192{e['target']}|{e['type']}" for e in self.edges}

    def _compact_output(self) -> dict:
        """Convert to compact array-of-arrays format with enums (schema v2)."""
        # Build enums
        groups = sorted(self._groups)
        languages = sorted(self._languages)
        group_to_idx = {g: i for i, g in enumerate(groups)}
        lang_to_idx = {l: i for i, l in enumerate(languages)}
        type_to_idx = {t: i for i, t in enumerate(NODE_TYPES)}
        status_to_idx = {s: i for i, s in enumerate(STATUS_STATUSES)}
        edge_type_to_idx = {t: i for i, t in enumerate(EDGE_TYPES)}

        # Node schema: [id, label, type_idx, path, lang_idx, docstring, size, mtime, group_idx, depth, collapsed, hidden, status_idx, status_confidence, importance]
        # Note: radius removed (computed in viewer), status_indicators removed (encoded in status_confidence), status_score removed
        node_schema = [
            "id", "label", "type", "path", "language", "docstring",
            "size", "mtime", "group", "depth", "collapsed", "hidden",
            "status", "status_confidence", "importance"
        ]

        nodes_out = []
        for nid in sorted(self.nodes, key=lambda i: (
                self.nodes[i]["path"], self.nodes[i]["type"])):
            node = self.nodes[nid]
            ntype = node["type"]
            lang = node.get("language")
            lang_idx = lang_to_idx.get(lang, -1) if lang else -1
            nodes_out.append([
                node["id"],
                node["label"],
                type_to_idx[ntype],
                node["path"],
                lang_idx,
                node.get("docstring", "") or "",
                node["size"],
                node["mtime"],
                group_to_idx[node["group"]],
                node["depth"],
                node.get("collapsed", False),
                node.get("hidden", False),
                status_to_idx[node["status"]],
                node["status_confidence"],
                node["importance"],
            ])

        # Edge schema: [source, target, type_idx, weight, meta_line?]
        edges_out = []
        for e in sorted(self.edges, key=lambda x: (x["source"], x["target"], x["type"])):
            edge = [
                e["source"],
                e["target"],
                edge_type_to_idx[e["type"]],
                e["weight"],
            ]
            if "meta" in e and "line" in e["meta"]:
                edge.append(e["meta"]["line"])
            edges_out.append(edge)

        status_dist = Counter(STATUS_STATUSES[n[12]] for n in nodes_out)
        edge_counts = Counter(EDGE_TYPES[e[2]] for e in edges_out)

        meta = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "generator": GENERATOR,
            "root": str(self.root),
            "node_count": len(nodes_out),
            "edge_count": len(edges_out),
            "status_distribution": {s: status_dist.get(s, 0) for s in STATUS_STATUSES},
            "edge_type_counts": {t: edge_counts.get(t, 0) for t in EDGE_TYPES},
            "excluded": META_EXCLUDED,
            "status_note": (
                "D3 rubric: tests +2 / git30d +1 / parses +1 / package_tests +0.5 "
                "/ parse-fail -3 -> broken; >=2.5 working, >=1.0 degraded, else "
                "unknown. package_tests = tests exist in nearest pyproject unit "
                "and .pytest_cache lastfailed is empty (pytest not executed)."),
            # Enum vocabularies
            "node_schema": node_schema,
            "edge_schema": ["source", "target", "type", "weight", "meta_line?"],
            "type_enum": list(NODE_TYPES),
            "status_enum": list(STATUS_STATUSES),
            "group_enum": groups,
            "lang_enum": languages,
            "edge_type_enum": list(EDGE_TYPES),
            # Radius computation params (for viewer)
            "radius_base": {"dir": 10.0, "module": 7.0, "class": 5.5, "function": 4.0, "file": 4.5},
            "radius_scale": {"dir": 0.10, "module": 0.08, "class": 0.06, "function": 0.04, "file": 0.05},
            "radius_min": 3.5,
            "radius_max": 24.0,
        }
        return {"meta": meta, "nodes": nodes_out, "edges": edges_out}

    # -- orchestration ---------------------------------------------------------

    def build(self) -> dict:
        self.walk()
        self.build_dotted_index()
        self.resolve_imports()
        self.resolve_inherits()
        self.resolve_calls()
        self.build_contains_edges()
        self.register_unit_test_counts()
        git_ctx = self.git_context()
        covered_modules, covered_dirs = self.test_coverage()
        subtree_stats = self.compute_subtree_stats()
        self.assign_status(git_ctx, covered_modules, covered_dirs, subtree_stats)
        self.assign_importance_radius(self.collect_doc_text())
        self.finalize_dir_sizes(subtree_stats)
        self._filter_nodes()  # D5 guardrail
        return self._compact_output()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def default_root() -> Path:
    return Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="scan_project.py",
        description="Scan the Eidos repo and emit the project-map JSON "
                    "(schema: docs/build/EXPLORATION.md §4).",
        epilog="Default: writes <root>/docs/build/project-map.json and prints "
               "a summary to stderr. --stdout emits only JSON on stdout.",
    )
    ap.add_argument("--root", type=Path, default=default_root(),
                    help="repo root to scan (default: %(default)s)")
    ap.add_argument("-o", "--output", type=Path, default=None,
                    help="output JSON path (default: <root>/docs/build/"
                         "project-map.json)")
    ap.add_argument("--stdout", action="store_true",
                    help="emit JSON on stdout only; do not write the file")
    ap.add_argument("-q", "--quiet", action="store_true",
                    help="suppress progress/diagnostics on stderr")
    args = ap.parse_args(argv)

    root = args.root.resolve()
    if not root.is_dir():
        print(f"error: --root is not a directory: {root}", file=sys.stderr)
        return 2

    def log(msg: str) -> None:
        if not args.quiet:
            print(msg, file=sys.stderr)

    scanner = Scanner(root)
    graph = scanner.build()

    for w in scanner.warnings[:50]:
        log(f"warning: {w}")
    if len(scanner.warnings) > 50:
        log(f"warning: ...and {len(scanner.warnings) - 50} more")

    payload = json.dumps(graph, ensure_ascii=False, separators=(",", ":"))

    if args.stdout:
        try:
            sys.stdout.write(payload + "\n")
            sys.stdout.flush()
        except BrokenPipeError:
            _redirect_std_to_devnull()
            return 0
    else:
        out = args.output or (root / "docs" / "build" / "project-map.json")
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(payload + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write {out}: {exc}", file=sys.stderr)
            return 1
        m = graph["meta"]
        log(f"wrote {out}")
        log(f"nodes={m['node_count']} edges={m['edge_count']} "
            f"status={m['status_distribution']} "
            f"edges_by_type={m['edge_type_counts']}")
    return 0


def _redirect_std_to_devnull() -> None:
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        for fd in (sys.stdout, sys.stderr):
            try:
                os.dup2(devnull, fd.fileno())
            except (OSError, ValueError):
                pass
        os.close(devnull)
    except OSError:
        pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        sys.exit(130)
    except BrokenPipeError:
        _redirect_std_to_devnull()
        sys.exit(0)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
#!/usr/bin/env python3
"""Eidos project-map build orchestrator.

Single-command build for the interactive project map (EXPLORATION.md §5 D1):

  1. scan    run ``scan_project.py`` → ``docs/build/project-map.json``
  2. inline  embed that JSON into ``docs/build/project-map.html`` inside the
             ``<script id="graph-data" type="application/json">`` block (D4:
             the viewer must work from ``file://`` with zero network calls)
  3. deploy  copy the inlined HTML to ``docs/assets/project-map.html``,
             overwriting the previous build, and verify the copy is
             byte-identical

Usage::

    ./docs/build/build_map.py               # full build (runnable from any cwd)
    ./docs/build/build_map.py --skip-scan  # re-inline + redeploy the existing
                                           #   project-map.json without rescanning
    ./docs/build/build_map.py --root PATH  # scan a different checkout
    ./docs/build/build_map.py -q           # only the final summary line

Exit codes::

    0   success
    1   build failure (missing input, inline/verify/copy error)
    2   bad ``--root`` (argparse or scanner usage error)
    <n> scanner exit codes propagate unchanged (1 = scan write error,
        2 = bad root, 130 = interrupted)

Stdlib only. Deterministic apart from ``meta.generated_at``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BUILD_DIR = Path(__file__).resolve().parent
REPO_ROOT_DEFAULT = BUILD_DIR.parent.parent          # docs/build -> repo root
SCANNER = BUILD_DIR / "scan_project.py"
JSON_PATH = BUILD_DIR / "project-map.json"
HTML_SRC = BUILD_DIR / "project-map.html"
HTML_OUT = BUILD_DIR.parent / "assets" / "project-map.html"

EXIT_OK = 0
EXIT_ERROR = 1

# The embedding block (EXPLORATION.md §4/D4). The payload can never contain a
# literal "</script>" because the builder escapes "</" -> "<\/" (see below),
# so the non-greedy match is unambiguous.
GRAPH_TAG_RE = re.compile(
    r'(<script id="graph-data" type="application/json">)(.*?)(</script>)',
    re.S,
)


class BuildError(Exception):
    """Fatal build failure — reported on stderr, exit code 1."""


def log(quiet: bool, msg: str) -> None:
    if not quiet:
        # flush=True keeps step logs ordered against the scanner's stderr when
        # stdout is a pipe (block-buffered by default).
        print(msg, flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_scan(root: Path, quiet: bool) -> None:
    """Step 1 — invoke scan_project.py and propagate its exit code."""
    if not SCANNER.is_file():
        raise BuildError(f"scanner not found: {SCANNER}")
    cmd = [sys.executable, str(SCANNER), "--root", str(root)]
    if quiet:
        cmd.append("-q")
    log(quiet, f"[1/3] scan: {SCANNER.name} --root {root}")
    # Scanner diagnostics/summary go to its stderr (passed through); stdout
    # stays empty by design, so no capture needed here.
    rc = subprocess.run(cmd).returncode
    if rc != EXIT_OK:
        raise ScannerFailed(rc)
    if not JSON_PATH.is_file():
        raise BuildError(f"scanner reported success but {JSON_PATH} is missing")


class ScannerFailed(Exception):
    def __init__(self, rc: int) -> None:
        super().__init__(f"scan_project.py exited with code {rc}")
        self.rc = rc


def load_graph() -> dict:
    """Load + sanity-check the scanner output (schema §4 light validation)."""
    try:
        graph = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BuildError(f"cannot read {JSON_PATH}: {exc}") from exc
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list) \
            or not isinstance(graph.get("edges"), list):
        raise BuildError(f"{JSON_PATH} is not a valid map document "
                         "(missing 'nodes'/'edges' lists)")
    meta = graph.get("meta", {})
    if meta.get("node_count") != len(graph["nodes"]) \
            or meta.get("edge_count") != len(graph["edges"]):
        raise BuildError(f"{JSON_PATH}: meta counts disagree with actual "
                         f"nodes/edges — rerun the scan")
    return graph


def embed_payload(graph: dict) -> str:
    """Compact JSON for the script block, with '</' escaped so the payload can
    never break out of the <script> tag (same rule as the HTML assembler)."""
    return json.dumps(graph, ensure_ascii=False,
                      separators=(",", ":")).replace("</", "<\\/")


def inline_html(graph: dict, quiet: bool) -> None:
    """Step 2 — replace the graph-data block in docs/build/project-map.html."""
    if not HTML_SRC.is_file():
        raise BuildError(f"viewer template not found: {HTML_SRC}")
    html = HTML_SRC.read_text(encoding="utf-8")
    matches = GRAPH_TAG_RE.findall(html)
    if len(matches) != 1:
        raise BuildError(f"{HTML_SRC}: expected exactly 1 graph-data script "
                         f"tag, found {len(matches)} — viewer is not in the "
                         "expected single-file form (D4)")
    payload = embed_payload(graph)
    log(quiet, f"[2/3] inline: {len(graph['nodes'])} nodes / "
               f"{len(graph['edges'])} edges into {HTML_SRC.name}")
    new_html = GRAPH_TAG_RE.sub(lambda m: m.group(1) + payload + m.group(3),
                                html, count=1)
    # Atomic replace: a crash mid-write must not corrupt the viewer.
    tmp = HTML_SRC.with_suffix(".html.tmp")
    tmp.write_text(new_html, encoding="utf-8")
    os.replace(tmp, HTML_SRC)
    # Verify the written file re-parses to exactly the scanned graph.
    check = GRAPH_TAG_RE.search(HTML_SRC.read_text(encoding="utf-8"))
    if check is None:
        raise BuildError(f"inline verification failed: graph-data tag lost "
                         f"from {HTML_SRC}")
    reloaded = json.loads(check.group(2).replace("<\\/", "</"))
    if reloaded != graph:
        raise BuildError("inline verification failed: embedded graph does "
                         "not match project-map.json")


def deploy(quiet: bool) -> str:
    """Step 3 — copy the inlined viewer to docs/assets/, verify bytes."""
    log(quiet, f"[3/3] deploy: copy to {HTML_OUT}")
    HTML_OUT.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HTML_SRC, HTML_OUT)
    src_h, dst_h = sha256(HTML_SRC), sha256(HTML_OUT)
    if src_h != dst_h:
        raise BuildError(f"deploy verification failed: {HTML_OUT} is not "
                         f"byte-identical to {HTML_SRC}")
    return dst_h


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="build_map.py",
        description="Build the Eidos interactive project map: scan the repo, "
                    "inline the JSON into the HTML viewer, deploy to "
                    "docs/assets/project-map.html (EXPLORATION.md §5 D1).",
        epilog="Run from any working directory; all paths resolve relative "
               "to this script's location.",
    )
    ap.add_argument("--root", type=Path, default=REPO_ROOT_DEFAULT,
                    help="repo root to scan (default: %(default)s)")
    ap.add_argument("--skip-scan", action="store_true",
                    help="do not rerun scan_project.py; re-inline and redeploy "
                         "the existing docs/build/project-map.json")
    ap.add_argument("-q", "--quiet", action="store_true",
                    help="suppress step logs (final summary still prints)")
    args = ap.parse_args(argv)

    root = args.root.resolve()
    if not root.is_dir():
        print(f"error: --root is not a directory: {root}", file=sys.stderr)
        return 2

    try:
        if args.skip_scan:
            if not JSON_PATH.is_file():
                raise BuildError(f"--skip-scan needs {JSON_PATH}, which does "
                                 "not exist — run a full build first")
            log(args.quiet, "[1/3] scan: skipped (--skip-scan)")
        else:
            run_scan(root, args.quiet)
        graph = load_graph()
        inline_html(graph, args.quiet)
        digest = deploy(args.quiet)
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except ScannerFailed as exc:
        return exc.rc
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    m = graph["meta"]
    size_mb = HTML_OUT.stat().st_size / (1024 * 1024)
    print("build_map: build OK")
    print(f"  data:    {JSON_PATH} "
          f"({m['node_count']} nodes / {m['edge_count']} edges)")
    print(f"  viewer:  {HTML_SRC} (graph-data inlined, verified)")
    print(f"  output:  {HTML_OUT} ({size_mb:.2f} MB, sha256 {digest[:12]}…)")
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        sys.exit(130)
    except BrokenPipeError:
        # stdout consumer closed the pipe (e.g. `| head`): exit quietly.
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            os.close(devnull)
        except OSError:
            pass
        sys.exit(0)
    except Exception:  # noqa: BLE001 — top-level guard, mirror scanner
        import traceback
        traceback.print_exc()
        sys.exit(1)
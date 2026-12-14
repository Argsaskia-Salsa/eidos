# Project-map build pipeline

The interactive, single-file map of the Eidos repository (GHOST LAYER style,
fully offline, zero runtime dependencies). The pipeline contract is
`EXPLORATION.md` §5 (binding decisions D1–D7); §4 is the authoritative JSON
schema.

## Files

| File | Role |
|---|---|
| `build_map.py` | Build orchestrator — the single entry point |
| `scan_project.py` | Scanner: walks the repo → `project-map.json` |
| `project-map.json` | Generated graph data (`meta` / `nodes` / `edges`) |
| `project-map.html` | Generated single-file viewer, graph-data inlined |
| `../assets/project-map.html` | **Deployed copy** — what consumers open |
| `EXPLORATION.md` | Contract: §4 schema, §5 decisions D1–D7 |
| `BUILD_NOTES.md` | Legacy pipeline notes (superseded, kept for reference) |

## Requirements

Python 3.9+ (stdlib only; developed/verified on 3.14). No packages, no
network, no browser needed to build. The scanner **never runs pytest** — it
reads `.pytest_cache` as a status signal only, because the Eidos services have
hardware side effects.

## Run the build (single command)

```sh
./docs/build/build_map.py
```

Equivalently `python3 docs/build/build_map.py`. The script is executable with
a `#!/usr/bin/env python3` shebang, and all paths resolve relative to its own
location, so the working directory does not matter.

Three stages, each verified before the next:

1. **scan** — `scan_project.py` rescans the repo and rewrites
   `docs/build/project-map.json`.
2. **inline** — that JSON is embedded into `docs/build/project-map.html`'s
   `<script id="graph-data" type="application/octet-stream">` block (gzip +
   base64; D4). Before inlining, every inline JS script block is syntax-checked
   with `node --check` (skipped when node is absent) — a corrupted viewer
   template fails the build instead of deploying a blank page. The written
   file is re-parsed, decompressed, and compared against the source JSON.
3. **deploy** — the inlined viewer is copied to
   `docs/assets/project-map.html` (**overwriting** the previous build) and
   sha256-verified byte-identical.

On success the script prints the output paths and exits 0.

Exit codes: `0` success · `1` build failure (missing input, inline/verify/copy
error) · `2` bad `--root` · scanner codes propagate unchanged (`1` scan write
error, `130` interrupted).

Flags:

- `--root PATH` — scan a different checkout (default: the repo root derived
  from the script's location).
- `--skip-scan` — skip stage 1; re-inline and redeploy the existing
  `project-map.json` (useful after touching only the viewer, or to redeploy
  without a rescan).
- `-q`, `--quiet` — suppress step logs and scanner chatter; the final summary
  block still prints.

## Regenerate after code changes

Re-run the same single command — stage 1 rescans the whole tree, so new,
renamed, and removed files, new classes/functions, and changed imports all
appear automatically:

```sh
./docs/build/build_map.py
```

Notes:

- Node ids are `sha1(type, path)[:12]` — stable across rebuilds, so two
  `project-map.json` files diff meaningfully.
- Consecutive full builds differ only in `meta.generated_at` plus the
  self-referential `docs/build` statistics: the build rewrites artifacts
  *inside* the scanned tree, so that directory's size/mtime (and the build
  scripts' own nodes) drift between runs. For an unchanged tree, output is
  otherwise byte-identical.
- Inspect the data without building: `python3 scan_project.py --stdout`
  emits JSON only (stdout), leaving `project-map.json` untouched.
- Viewer UI state (expanded nodes, legend toggles) persists in the browser's
  `localStorage` and is unaffected by rebuilds.

## Customize the scanner

Scanner behavior is pinned by `EXPLORATION.md` §5 — amend the contract there
first, then the code:

- **Noise / exclusions (D6):** the `EXCLUDED` list and `_dir_excluded` in
  `scan_project.py`.
- **Status rubric (D3):** `assign_status` and its indicators — tests +2 /
  git-30d +1 / parses +1 / package tests +0.5 / parse-failure −3, with
  thresholds ≥2.5 `working`, ≥1.0 `degraded`, else `unknown`.
- **Node types (§4):** `walk` / `_parse_module` — the dir/module/class/
  function/file rules; method selection is bounded to keep node counts inside
  the D5 guardrail (~1500–3500 nodes).
- **Edges (§4):** `build_contains_edges` (contains), `resolve_imports`
  (imports), `resolve_inherits` (inherits), `resolve_calls` (calls,
  same-file/same-package only).
- **Importance / radius:** `assign_importance_radius`.

If a change affects the *schema* (§4), the viewer may need updating too:
`build_map.py` only swaps the data block inside `project-map.html`, never the
app code. The `<script id="graph-data">` tag id is load-bearing (D4) —
`build_map.py`'s inline regex depends on it, so keep it stable in any future
viewer revision.
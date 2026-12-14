# Eidos Project Map — Exploration Summary

Task `t_e862d8f5` · generated 2026-12-13 · pixie
Inputs scanned: `/home/erika/projects/eidos` (repo), `docs/assets/project-map.html` (old map),
`~/Downloads/GHOST LAYER (7 Anchors).jpg` (visual reference).
This document is the **contract for downstream tasks** `t_c3f4c077` (scanner),
`t_d4fb0c57` (HTML visualization), `t_217c28f3` (build orchestration). §4 is the
authoritative JSON schema; §5 lists binding decisions those tasks must not re-litigate.

---

## 1. Discovered project elements and their relationships

**Eidos = Expressive Robotics Platform.** A modular system coupling natural-language
dialogue with real-time physical expression (LED patterns, head/body pose, gestures)
for a humanoid robot. ~319 Python files (outside `.venv`), 229 dirs / 582 files in the
last full catalog, 14 services.

### Top-level layout

| Path | Role |
|---|---|
| `services/` | 14 microservices — the bulk of the codebase (598 catalog nodes) |
| `shared/src/eidos_shared/` | Shared kernel: config, types, MCP helpers, events, logging. **Every service depends on it** |
| `hermes/plugins/` | Hermes gateway plugins: `body_expression_bridge`, `hindsight`, `identity_evolution` |
| `scripts/` | Ops/migration utilities (`health_check.py`, `migrate_*.py`, monitors, curiosity cron) |
| `migration_plans/` | Design/plan docs for migrated subsystems (dream cycle, three-filter, teleological layer, PRERS psychometrics…) |
| `docs/` | `architecture.md` (mermaid system graph), `adr/001–008`, `services/` catalog, this `build/` dir |
| `tests/` | `unit/` + `integration/` suites |
| root | `test_e2e_integration.py`, `test_phase3_feedback.py`, `test_phase4_validation.py`, `test_final_integration.py`, `pyproject.toml`, `README.md`, `CHANGELOG.md` |

### Services (each: `pyproject.toml` + `src/` + `systemd/` unit; most also `tests/`, `config.yaml`)

- **Core, always running:** `autonomy-core` (30 s tick loop, MCP client),
  `apperception` (MCP :8780, 5-stage perception), `predict-learn` (MCP :8781, forward
  model + branching), `reflexd` (MCP/HTTP :8770, event processor + T2→T1 bridge, LED
  server), `eidos-gateway` (LLM gateway :8765/:8767, circuit breaker + routing).
- **Scheduled (systemd timers / cron):** `temporal-store` (SQLite event store, 6 h
  reconcile), `identity` (SoulManager + Bicameral, dream cycle 05:00 UTC),
  `future-letters` (teleological delivery, 08/14/20 UTC).
- **Peripheral:** `agent-channel`, `curiosity` (has `CURIOSY_SOUL.md`, `MCP_SPEC.md`),
  `generative-fs`, `prers-service`, `stackchan-gateway` (hardware bridge +
  `connect_led_stream.py`), `time-service`.

### Runtime relationship (from README + docs/architecture.md)

```
Telegram/Discord/Slack → Hermes Gateway (LLM, WS 8765)
  → body_expression_bridge plugin (post-admission / post-LLM hooks)
  → reflexd /events (HTTP 8770) → reflex handlers → LEDs / pose / animations
  → WebSocket broadcast /events/stream (WS 8772/8774) → Debug UI
External: Hindsight memory bank (:8888), StackChan MCP (hardware), LLM providers.
```

### Edge relationships the new map should capture

1. **Structural:** directory containment (path tree).
2. **Dependency:** `import eidos_shared...` (service → shared kernel), cross-service
   imports, plugin → gateway hooks, pyproject dependency on `eidos-shared`.
3. **Runtime/ports:** gateway ↔ reflexd ↔ LED/pose streams (8765→8770→8772/8774).
4. **Doc/plan → code:** `docs/adr/*` and `migration_plans/*` reference the services
   they govern (useful "shared"/context edges, optional).
5. **Test coverage:** `tests/` + root `test_phase*` files import/cover service code —
   this is also the primary "working" status signal (§5 D3).

---

## 2. Visual / layout ideas from the reference image

`GHOST LAYER (7 Anchors).jpg` (1344×756) — sci-fi HUD / holographic blueprint style.

**Palette (sampled from the image):**
- Background void: `#0A0E14` → `#0D1117` (near-black navy), faint blueprint grid `#1A2430`
- Primary neon cyan/teal: `#4FD8E8`, `#5EE7D7`, `#39C0D0`
- Accent amber/gold: `#F0B54A`, `#FFB347`
- Annotation gray-blue: `#8AA0B4`, `#6E8296`; title white `#FFFFFF`

**Structure & motifs to echo in the map:**
- **Layered depth:** staggered translucent glass panels in isometric tiers → render
  group clusters (services, shared, docs…) as softly separated "layers"/hulls with
  glow edges and parallax, not a flat blob.
- **Anchor nodes:** the 7 hexagonal badges (SAFETY, TRUTH, HOLISM, …) map naturally
  onto the **14 services** — draw services as hexagon-ish anchor nodes with line-icon
  glyphs; everything else as circular nodes.
- **Vertical light pillars:** connectors with glow + particle texture → give
  `contains`/`imports` edges a subtle glow (SVG filter or double-stroke), stronger for
  dependency edges than structural ones.
- **Glassmorphism UI:** sidebar/detail panel = translucent dark panel with blur,
  1 px cyan edge highlight, inner reflection; legend as a compact glass chip cluster.
- **Typography:** bold geometric sans, ALL-CAPS, wide letter-spacing for title
  ("EIDOS // PROJECT MAP") and node labels; small monospace-ish low-opacity text for
  metadata/annotations; leader-line callouts for the tooltip.
- **Background details:** faint grid, corner brackets, dimension lines with tick
  marks, ghosted annotation fragments — cheap CSS/SVG touches that sell the aesthetic.
- **Status color mapping (decided, §5 D2):** working = green-cyan `#34D399`,
  degraded = amber `#F0B54A` (the reference's accent — reuse it), broken = red
  `#F43F5E`, unknown = gray `#64748B`. Keep color-blind redundancy (ring dash pattern
  or glyph per status) as the old map did.

---

## 3. Data format used by the old HTML (`docs/assets/project-map.html`)

Single file, 999 KB, fully offline (D3 v7.9.0 vendored/inlined). Data is embedded as:

```html
<script id="graph-data" type="application/json"> { ...graph... } </script>
```

parsed via `JSON.parse(document.getElementById("graph-data").textContent)`.

**Top level:** `{ "meta": {...}, "nodes": [811], "edges": [2347] }`

**Node fields (all 811):** `id` (12-hex hash), `label`, `type` (`dir`|`file`),
`path`, `language`, `size`, `mtime` (ISO-Z), `health_indicators` (string[]),
`depth`, `group` (top-level dir; root files → `"root"`), `is_noise_collapsed`,
`importance_score` (float), `radius` (float, precomputed from importance),
`health` (`working`|`degraded`|`broken`|`unknown`), `health_confidence` (0–1),
`collapsed`, `hidden` (UI state persisted in the data).

**Edge fields:** `id` (`"<source>→<target>|<type>"`), `source`, `target` (ids),
`type` (`structural` 810 | `dependency` 695 | `shared` 842), `weight`, optional
`meta` (present on 1537 edges).

**Meta:** `generated_at`, `catalog_nodes`, `graph_nodes`, `graph_edges`,
`health_distribution` (609/113/0/89), `groups` (16), `edge_types`, `health_classifier`
note, `spec_ref`.

**Interaction patterns worth keeping** (verified working in the old build):
search box (with `health:`/`lang:`/`group:` predicates), legend toggles (health/type/
edge classes, persisted in `localStorage`), dir collapse/expand, click → focus +
neighbor highlight + dim others, zoom/pan (`scaleExtent [0.2, 4]`), keyboard nav
(arrows/Enter/Esc/`/`/`?`/`f`/`+`/`−`), ARIA labels, tooltip with full metadata.
New requirement from the root task: clicking/expanding an element must reveal its
**content** (docstring, and ideally a source excerpt) in the detail panel — the old
map only showed metadata.

---

## 4. Recommended JSON schema for the new map data

Output file: `docs/build/project-map.json` (produced by `scan_project.py`).
**Same embedding pattern as the old map** — the HTML carries a copy inside
`<script id="graph-data" type="application/json">` (see §5 D4).

```jsonc
{
  "meta": {
    "schema_version": 1,
    "generated_at": "2026-12-13T21:40:00Z",
    "generator": "docs/build/scan_project.py",
    "root": "/home/erika/projects/eidos",
    "node_count": 0, "edge_count": 0,
    "status_distribution": { "working": 0, "degraded": 0, "broken": 0, "unknown": 0 },
    "edge_type_counts": { "contains": 0, "imports": 0, "inherits": 0, "calls": 0 },
    "excluded": [".venv", ".git", "__pycache__", "*.egg-info", ".mypy_cache",
                  ".pytest_cache", ".ruff_cache", "node_modules", "shared/build"]
  },
  "nodes": [ /* Node */ ],
  "edges": [ /* Edge */ ]
}
```

### Node

```jsonc
{
  "id": "a1b2c3d4e5f6",            // stable 12-hex hash of (type, path) — regenerate deterministically
  "label": "reflexd",             // display name: dir/module basename, class or function name
  "type": "dir",                  // dir | module | class | function | file
  "path": "services/reflexd",     // repo-relative POSIX path; for class/function append ::Name or ::Name.method
  "language": "python",           // or null for dirs
  "status": "working",            // working | degraded | broken | unknown  (§5 D3 rubric)
  "status_confidence": 0.8,       // 0–1
  "status_indicators": ["has_tests", "recent_git"],  // audit trail strings
  "docstring": "First line of the module/class/function docstring, trimmed to 240 chars",
  "size": 4096,                   // bytes (dirs: subtree size or 4096)
  "mtime": "2026-12-13T20:00:00Z",
  "group": "services",            // top-level dir; root-level → "root" (keep old convention)
  "depth": 1,                     // path depth from repo root
  "importance": 42.0,             // 0–100: weighted (is service pkg, in-degree of imports,
                                  //   LOC, has tests, referenced by docs/adr)
  "radius": 14.0,                 // precomputed display radius, f(importance, type)
  "collapsed": false,             // initial UI state: dirs & modules expanded=false by
  "hidden": false                 //   default only if depth>2; functions start collapsed
}
```

Type rules for the scanner:
- `dir` — every directory not in `meta.excluded`; `group` = first path segment.
- `module` — one per `.py` file (this replaces bare `file` nodes for code; non-Python
  key files — `pyproject.toml`, `config.yaml`, `README.md`, `.service` units — stay as
  `type: "file"`).
- `class` / `function` — via `ast` walk; `path` = `file.py::ClassName` /
  `file.py::func_name`. Methods: only top-level functions, plus methods of classes
  whose file has ≤ 3 classes (keeps node count bounded; see §5 D5).
- `id` must be a hash of `(type, path)` so rebuilds are diff-stable.

### Edge

```jsonc
{
  "id": "aaaa…→bbbb…|imports",     // "<source>→<target>|<type>", unique
  "source": "aaaa…", "target": "bbbb…",   // node ids
  "type": "imports",               // contains | imports | inherits | calls
  "weight": 1.0,                   // 0–1: contains=1.0, imports=0.8, inherits=0.9, calls=0.4
  "meta": { "line": 12 }           // optional: source line / import symbol / call site
}
```

Edge derivation (scanner):
- `contains`: dir→child, module→class/function (this replaces the old `structural`).
- `imports`: parse `import`/`from … import` in every `.py`; resolve intra-repo
  targets (map module paths to node ids); unresolved stdlib/third-party → drop.
- `inherits`: `ast` base classes of `ClassDef`, resolved to in-repo class nodes.
- `calls`: best-effort — `ast.Call` name resolution within the same module/package
  only; do not attempt whole-repo call graph (cost/benefit is bad). Cap at
  same-directory or same-package calls.
- Keep total edges ≤ ~6000 for D3 performance; if `calls` overshoots, sample per file.

---

## 5. Binding decisions for downstream tasks

- **D1 — Pipeline:** `scan_project.py` → `docs/build/project-map.json`;
  `docs/build/project-map.html` is the self-contained viewer; `build_map.py`
  (`t_217c28f3`) inlines the JSON into the HTML and copies it to
  `docs/assets/project-map.html` (overwriting the old map).
- **D2 — Status vocabulary & colors:** keep 4 states `working | degraded | broken |
  unknown` (superset of the visualization card's green/red/gray; `degraded` = amber
  `#F0B54A`, matching the reference accent). Colors: `#34D399` / `#F0B54A` /
  `#F43F5E` / `#64748B`.
- **D3 — Status rubric (deterministic, implementable in the scanner):**
  start 0. +2 if covered by tests (a `tests/` or root `test_*.py` file imports it, or
  sibling `test_<name>.py` exists) · +1 if `git log --since=30.days` touches the path ·
  +1 if it parses cleanly (`ast.parse`) · +0.5 if in a package with `pyproject.toml`
  and green tests exist somewhere in that package · −3 if `ast.parse` fails or a
  `.log`/`.service`-adjacent error marker exists → `broken`. Thresholds: ≥2.5
  `working`, 1.0–2.4 `degraded`, <1.0 `unknown`. `status_confidence` = normalized
  evidence count. Record every fired indicator in `status_indicators`.
- **D4 — Data embedding:** the HTML **must not** rely on `fetch()` for the default
  view (`file://` blocks it). Embed the graph JSON in
  `<script id="graph-data" type="application/json">` exactly like the old map;
  optionally attempt `fetch('project-map.json')` only when served over http(s) and
  fall back silently to the embedded copy.
- **D5 — Scale guardrail:** expected ~1500–3500 nodes (811 structural + classes +
  selected functions). Default UI view shows `dir` + `module` expanded, `class`
  collapsed, `function` hidden until expansion; use the old map's link-batching and
  pre-tick settle strategy. Do not expand `tests/` subtrees by default.
- **D6 — Noise:** exclude `.venv`, `.git`, `__pycache__`, `*.egg-info`, cache dirs,
  `shared/build`, `uv.lock` contents from nodes; keep root config/doc files as
  `file` nodes.
- **D7 — Style:** GHOST LAYER palette + glassmorphism per §2; title "EIDOS //
  PROJECT MAP"; services rendered as hexagonal anchor nodes; keep the old map's
  keyboard/ARIA/search/legend behaviors (they passed 30/30 browser checks in
  `t_4a55e923` — reuse those patterns rather than reinventing).

## Prior art in this repo

A complete earlier pipeline exists (task `t_065eb102`, notes in
`docs/build/BUILD_NOTES.md`): catalog → `build_graph.py` → `assemble.py` with vendored
D3 v7.9.0, health classifier refinements R1–R4, verified 30/30 headless. Its
deliverable was moved to `docs/assets/project-map.html`. The new `docs/build/`
pipeline supersedes it but should reuse: the embedded-data pattern, the health
classifier context refinements, the ARIA/color-blind redundancy, and the
`localStorage` UI-state persistence.

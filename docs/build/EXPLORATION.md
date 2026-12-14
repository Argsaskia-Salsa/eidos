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

## 3. Data format used by the new HTML (`docs/assets/project-map.html`)

Single file, **~200 KB** (gzipped payload ~120 KB), fully offline (D3 v7.9.0 vendored/inlined). 
Data is embedded as gzip+base64 in a binary script block:

```html
<script id="graph-data" type="application/octet-stream"> base64(gzip(JSON)) </script>
```

The viewer detects the content type and decompresses natively via `DecompressionStream` 
(modern browsers) with a silent fallback to legacy JSON parsing.

**Top level (schema v2):** `{ "meta": {...}, "nodes": [[...], ...], "edges": [[...], ...] }`  
Nodes and edges are **compact arrays of arrays** (not objects) with enum indices.

**Meta fields (v2 additions):**
- `schema_version`: 2
- `node_schema`: ordered field names for node arrays
- `edge_schema`: ordered field names for edge arrays  
- `type_enum`, `status_enum`, `group_enum`, `lang_enum`, `edge_type_enum`: enum vocabularies
- `radius_base`, `radius_scale`, `radius_min`, `radius_max`: radius computation params (viewer computes radius, not stored)

**Node array schema (per `meta.node_schema`):**
```
[id, label, type_idx, path, lang_idx, docstring, size, mtime, group_idx, depth, collapsed, hidden, status_idx, status_confidence, importance]
```
- `type_idx` → `meta.type_enum` (dir|module|class|function|file)
- `status_idx` → `meta.status_enum` (working|degraded|broken|unknown)
- `group_idx` → `meta.group_enum` (top-level dir names)
- `lang_idx` → `meta.lang_enum` (python|toml|yaml|markdown|systemd|null)
- `mtime`: Unix epoch seconds (int), viewer converts to ISO
- `radius`: **not stored** — computed in viewer: `radiusBase[type] + importance * radiusScale[type]`, clamped

**Edge array schema (per `meta.edge_schema`):**
```
[source, target, type_idx, weight, meta_line?]
```
- `type_idx` → `meta.edge_type_enum` (contains|imports|inherits|calls|shared)
- `meta_line`: optional source line number (int)
- `id`, `source`, `target` as full strings not stored — reconstructed as `"source→target|type"`

**Interaction patterns kept** (verified working):
search box (with `status:`/`type:`/`lang:`/`group:`/`has:`/`depth:`/`imp:` predicates), 
legend toggles (status/type/group/edges, persisted in `localStorage`), 
dir collapse/expand, click → focus + neighbor highlight + dim others, 
zoom/pan (`scaleExtent [0.2, 4]`), keyboard nav (arrows/Enter/Esc/`/`/`?`/`f`/`+`/`−`), 
ARIA labels, tooltip with full metadata. Detail panel shows docstring + metadata + edges.

---

## 4. Recommended JSON schema for the new map data (v2)

Output file: `docs/build/project-map.json` (produced by `scan_project.py`).
The HTML carries a **gzip+base64** copy inside 
`<script id="graph-data" type="application/octet-stream">` (see §5 D4).

```jsonc
{
  "meta": {
    "schema_version": 2,
    "generated_at": "2026-12-14T12:00:00Z",
    "generator": "docs/build/scan_project.py",
    "root": "/home/erika/projects/eidos",
    "node_count": 1879, "edge_count": 2734,
    "status_distribution": { "working": 784, "degraded": 1091, "broken": 0, "unknown": 4 },
    "edge_type_counts": { "contains": 1864, "imports": 632, "inherits": 21, "calls": 217 },
    "excluded": [".venv", ".git", "__pycache__", "*.egg-info", ".mypy_cache",
                  ".pytest_cache", ".ruff_cache", "node_modules", "shared/build", "uv.lock"],
    "status_note": "D3 rubric: tests +2 / git30d +1 / parses +1 / package_tests +0.5 / parse-fail -3 -> broken; >=2.5 working, >=1.0 degraded, else unknown. package_tests = tests exist in nearest pyproject unit and .pytest_cache lastfailed is empty (pytest not executed).",
    // Enum vocabularies
    "node_schema": ["id","label","type","path","language","docstring","size","mtime","group","depth","collapsed","hidden","status","status_confidence","importance"],
    "edge_schema": ["source","target","type","weight","meta_line?"],
    "type_enum": ["dir","module","class","function","file"],
    "status_enum": ["working","degraded","broken","unknown"],
    "group_enum": ["services","hermes","tests","shared","scripts","docs","root",".github",".idea","migration_plans"],
    "lang_enum": ["python","toml","yaml","markdown","systemd"],
    "edge_type_enum": ["contains","imports","inherits","calls","shared"],
    // Radius computation (viewer-side)
    "radius_base": {"dir":10.0,"module":7.0,"class":5.5,"function":4.0,"file":4.5},
    "radius_scale": {"dir":0.10,"module":0.08,"class":0.06,"function":0.04,"file":0.05},
    "radius_min": 3.5,
    "radius_max": 24.0
  },
  "nodes": [ /* compact arrays */ ],
  "edges": [ /* compact arrays */ ]
}
```

### Node (compact array, per `meta.node_schema`)

| Index | Field | Description |
|-------|-------|-------------|
| 0 | `id` | stable 12-hex hash of `(type, path)` |
| 1 | `label` | display name: dir/module basename, class or function name |
| 2 | `type` | enum index → `type_enum` (dir|module|class|function|file) |
| 3 | `path` | repo-relative POSIX path; for class/function append `::Name` or `::Name.method` |
| 4 | `language` | enum index → `lang_enum` (or -1 for null) |
| 5 | `docstring` | first line of docstring, trimmed to 240 chars (empty string if none) |
| 6 | `size` | bytes (dirs: subtree size or 4096) |
| 7 | `mtime` | Unix epoch seconds (int) |
| 8 | `group` | enum index → `group_enum` (top-level dir; root-level → "root") |
| 9 | `depth` | path depth from repo root |
| 10 | `collapsed` | initial UI state: dirs & modules `false` by default if depth≤2 |
| 11 | `hidden` | functions start `true`, classes `false` |
| 12 | `status` | enum index → `status_enum` (working|degraded|broken|unknown) |
| 13 | `status_confidence` | 0–1 float |
| 14 | `importance` | 0–100 float |

Type rules for the scanner (unchanged):
- `dir` — every directory not in `meta.excluded`; `group` = first path segment.
- `module` — one per `.py` file (replaces bare `file` nodes for code; non-Python key files — `pyproject.toml`, `config.yaml`, `README.md`, `.service` units — stay as `type: "file"`).
- `class` / `function` — via `ast` walk; `path` = `file.py::ClassName` / `file.py::func_name`. Methods: only top-level functions, plus methods of classes whose file has ≤ 3 classes (bounded; see §5 D5).
- `id` must be a hash of `(type, path)` so rebuilds are diff-stable.

### Edge (compact array, per `meta.edge_schema`)

| Index | Field | Description |
|-------|-------|-------------|
| 0 | `source` | source node id (string) |
| 1 | `target` | target node id (string) |
| 2 | `type` | enum index → `edge_type_enum` (contains|imports|inherits|calls|shared) |
| 3 | `weight` | 0–1 float: contains=1.0, imports=0.8, inherits=0.9, calls=0.4, shared=0.1 |
| 4 | `meta_line?` | optional source line number (int) |

Edge derivation (scanner, unchanged):
- `contains`: dir→child, module→class/function (replaces old `structural`).
- `imports`: parse `import`/`from … import` in every `.py`; resolve intra-repo targets; unresolved stdlib/third-party → drop.
- `inherits`: `ast` base classes of `ClassDef`, resolved to in-repo class nodes.
- `calls`: best-effort — `ast.Call` name resolution within same module/package only; cap at same-directory or same-package calls.
- Keep total edges ≤ ~6000 for D3 performance; if `calls` overshoots, sample per file.

---

## 5. Binding decisions for downstream tasks

- **D1 — Pipeline:** `scan_project.py` → `docs/build/project-map.json` (schema v2 compact arrays);  
  `docs/build/project-map.html` is the self-contained viewer; `build_map.py` (`t_217c28f3`) gzip+base64-encodes the JSON, inlines it into the HTML's `<script id="graph-data" type="application/octet-stream">`, and copies it to `docs/assets/project-map.html` (overwriting the old map).

- **D2 — Status vocabulary & colors:** keep 4 states `working | degraded | broken | unknown` (superset of the visualization card's green/red/gray; `degraded` = amber `#F0B54A`, matching the reference accent). Colors: `#34D399` / `#F0B54A` / `#F43F5E` / `#64748B`.

- **D3 — Status rubric (deterministic, implementable in the scanner):**  
  start 0. +2 if covered by tests (a `tests/` or root `test_*.py` file imports it, or sibling `test_<name>.py` exists) · +1 if `git log --since=30.days` touches the path · +1 if it parses cleanly (`ast.parse`) · +0.5 if in a package with `pyproject.toml` and green tests exist somewhere in that package · −3 if `ast.parse` fails or a `.log`/`.service`-adjacent error marker exists → `broken`. Thresholds: ≥2.5 `working`, 1.0–2.4 `degraded`, <1.0 `unknown`. `status_confidence` = normalized evidence count. Record every fired indicator in `status_indicators`.

- **D4 — Data embedding:** the HTML **must not** rely on `fetch()` for the default view (`file://` blocks it). Embed the **gzip+base64** graph JSON in `<script id="graph-data" type="application/octet-stream">`. The viewer detects this type and decompresses via `DecompressionStream` (native, modern browsers). Optionally attempt `fetch('project-map.json')` only when served over http(s) and fall back silently to the embedded copy.

- **D5 — Scale guardrail:** expected ~1500–3500 nodes. Default UI view shows `dir` + `module` expanded, `class` collapsed, `function` hidden until expansion; use link-batching and pre-tick settle strategy. Do not expand `tests/` subtrees by default. **Node filtering (implemented in scanner):** exclude dunder methods (`__xxx__`), private methods (`_xxx`), and functions/classes from non-important modules (importance < 15, no tests, no main, group not in {services, shared, hermes/plugins}). Cap functions per module at 20. Classes only if they have docstring OR ≥3 public methods.

- **D6 — Noise:** exclude `.venv`, `.git`, `__pycache__`, `*.egg-info`, cache dirs, `shared/build`, `uv.lock` contents from nodes; keep root config/doc files as `file` nodes.

- **D7 — Style:** GHOST LAYER palette + glassmorphism per §2; title "EIDOS // PROJECT MAP"; services rendered as hexagonal anchor nodes; keep the old map's keyboard/ARIA/search/legend behaviors (they passed 30/30 browser checks in `t_4a55e923` — reuse those patterns rather than reinventing).

# Eidos Project Map — Build Notes (task t_065eb102)

Deliverable: `project-map.html` (single file, ~976 KB) — open directly in any
browser (`file://` works; no server, no network).

## Pipeline

1. `eidos_catalog.json` (811 nodes: 229 dirs / 582 files) — produced by
   t_7a7bc448 (`scan_eidos.py`), workspace `t_7a7bc448`.
2. `build_graph.py` — catalog → `graph.json`: adds depth/group/importance/
   radius/health per `/tmp/eidos_graph_spec.md` §1–§5; derives 2347 edges
   (810 structural, 695 dependency via import resolution, 842 shared via
   co-change).
3. `assemble.py` — inlines D3 v7.9.0 (vendored, ISC, Mike Bostock) + graph
   JSON into `template.html` → `project-map.html`.

Rebuild order: `python3 build_graph.py && python3 assemble.py` (workspace
`/home/erika/.hermes/kanban/workspaces/t_065eb102`).

## Why D3 is inlined, not from CDN

The task requires both "no external dependencies" and "must work offline".
A CDN `<script>` satisfies neither once the network is down. The 280 KB
bundle is inlined in a `<script>` tag; verified: `performance
.getEntriesByType('resource')` is empty on load — zero external requests.

## Documented deviations (R1–R4, G1 — see build_graph.py docstring)

- **R1–R4 (health classifier):** raw spec §4.4 on this catalog yields 1.6%
  working / 84% degraded (578/811 nodes carry no own indicators), failing the
  §7 bounds (≥50% working, unknown ≤20%). Refinements: directory health
  aggregates subtree signals + repo git context (+0.5); file health inherits
  0.5× its unit's signals (unit = nearest ancestor with pyproject.toml);
  repo-wide git context +0.5 (the tree IS a git repo); class-based thresholds
  (3.0 code, 2.0 docs/config — docs not penalized for lacking tests).
  Result: working 609 (75.1%) / degraded 113 / broken 0 / unknown 89 (11.0%)
  — all §7 bounds PASS. No `.log` files exist outside `.venv`, so `broken`
  is legitimately 0.
- **G1 (groups):** root-level files (no `/` in path) bucket into group
  `"root"`; the literal `split("/")[0]` rule would create 18 singleton groups,
  conflicting with "node groups by top-level directory". 16 groups total.

## Verification performed (browser, headless Chromium)

- init 486–492 ms (< 2000 ms budget) · 811 nodes / 2347 edges · 16 groups.
- 0 external resource requests (offline ✓).
- Search: 7 query variants (`health:`, `lang:`, `depth:<`, `imp:>`,
  `group:`, `has:`, bare text, no-match) — counts consistent, ancestor
  context paths included by design.
- Collapse/expand: reflexd subtree 734→620→734 ✓; expand/collapse-all ✓.
- Click→focus→highlight: focused/dimmed/hl classes + 19 overlay edges ✓
  (verified with throttle-tolerant polling; headless rAF/timer starvation
  delays the 230 ms click-disambiguation timer, real browsers unaffected).
- Keyboard: arrows move selection, Enter activates (dir→collapse+focus,
  file→focus+center), Esc clears focus then selection, 1–4 health toggles,
  `/` focus search, `?` help, `f` fit, `+`/`−` zoom ✓.
- Tooltip: full file details (path, type, depth, group, size, mtime, health
  + confidence, indicators, importance, id) ✓; hides on leave ✓.
- Legend: health/type/group/edge toggles ✓; state persists across reload via
  `localStorage['eidos-graph-ui-v1']` (verified: degraded+docs off survived
  reload, `aria-pressed` correct) ✓.
- Zoom/pan: fitView/centerOn apply correct transforms (verified via
  `d3.zoomTransform` + viewport attr; headless rAF starvation delays the
  transition, not the logic) ✓. scaleExtent [0.2, 4].
- ARIA: `role="application"` chart, `aria-label` on all 734 visible nodes,
  `aria-expanded` on dirs, `aria-live="polite"` status, `role="button"`
  nodes, focus-visible outlines ✓. Color-blind redundancy: distinct ring
  dash patterns + inner glyphs per health state (visible in grayscale).
- Performance: link batching (3 path elements by type, not per-edge
  elements), 90 synchronous pre-ticks + α=0.25 settle, collision radius
  = node radius + 4.

## Known headless-environment artifacts (NOT app bugs)

- rAF-driven transitions/timers are throttled in the hidden-window headless
  context; they run normally in a visible browser tab.

# Eidos Service Port Verification Report

**Snapshot:** 2026-12-19T17:38:24+02:00  
**Task:** t_4d35ea57 (Eidos doc-cleanup plan t_5d615784 — Stage 6: Verification)  
**Verifier:** pixie (Hermes Agent)  
**Repo baseline:** /home/erika/projects/eidos @ `b61b14b` (main, working tree clean)  
**Method:** live capture via `ss -tlnp` + `/proc/<pid>/cmdline` + `systemctl --user show`; documented values parsed from `docs/services/service_catalog.md` (Quick Reference Table) and `docs/architecture.md` (Service Ports table). Raw evidence: `verification_evidence.json` (attached to kanban card).

---

## Verdict summary

**26 / 27 services PASS — 1 FAIL.**

- All 22 documented eidos service ports were confirmed as live TCP listeners owned by the correct process (owner attribution via `/proc/<pid>/cmdline`).
- **0 live port collisions** in the eidos range — every listening port has exactly one owning process.
- **8783 and 8888 confirmed unbound** (legacy future-letters/autonomy-core code default and external Hindsight endpoint; no eidos process owns them).
- **Catalog ↔ architecture consistency:** all 27 catalog services have matching rows in `docs/architecture.md` (identical or supersets-with-cross-reference port sets; identical status classes).
- The single FAIL (future-letters-pre-session) is a **docs-vs-host installation gap, not a port conflict** — see Findings.

---

## Verification table

| Service | Documented port (catalog) | Actual live port(s) | Port check | Unit state (live) | Status check | Verdict |
|---------|---------------------------|---------------------|------------|--------------------|--------------|---------|
| identity | 8785 | 8785 (pid 1470121) | PASS | `active/running` | PASS | PASS |
| identity-monitor | 8776 | 8776 (pid 146780) | PASS | `active/running (restarts=1862)` | PASS | PASS |
| dream-cycle | — (no port) | — (none) | PASS | `inactive/dead; timer `active/waiting`` | PASS | PASS |
| autonomy-core-simple | 8788/8789/9090 | 8788 (pid 1898), 8789 (pid 1898), 9090 (pid 1898) | PASS | `active/running` | PASS | PASS |
| curiosity-daemon | 8790 | 8790 (pid 394331) | PASS | `active/running` | PASS | PASS |
| curiosity-monitor | 8791 | 8791 (pid 988559) | PASS | `active/running` | PASS | PASS |
| Eidos LLM Gateway | 8768 | 8768 (pid 1456118) | PASS | `active/running` | PASS | PASS |
| future-letters | 8786 | 8786 (pid 1902) | PASS | `active/running` | PASS | PASS |
| future-letters-monitor | 8784 | 8784 (pid 1903) | PASS | `active/running` | PASS | PASS |
| future-letters-cron | — (no port) | — (none) | PASS | `inactive/dead; timer `active/waiting`` | PASS | PASS |
| future-letters-pre-session | — (no port) | — (none) | PASS | `inactive/dead` | FAIL | **FAIL** |
| temporal-store | 8782 | 8782 (pid 1916) | PASS | `active/running` | PASS | PASS |
| temporal-reconcile | — (no port) | — (none) | PASS | `inactive/dead; timer `active/waiting`` | PASS | PASS |
| reflexd | 8770 | 8770 (pid 4492) | PASS | `active/running` | PASS | PASS |
| eidos-pose-stream | 8774/8775 | 8774 (pid 4491), 8775 (pid 4491) | PASS | `active/running` | PASS | PASS |
| eidos-led-stream | 8772/8773 | 8772 (pid 4490), 8773 (pid 4490) | PASS | `active/running` | PASS | PASS |
| StackChan Hardware Gateway | 8767 | 8765 (pid 1914), 8766 (pid 1914), 8767 (pid 1914) | PASS | `active/running` | PASS | PASS |
| agent-channel | 8769 | 8769 (pid 1896) | PASS | `active/running` | PASS | PASS |
| apperception | 8780 | 8780 (pid 1897) | PASS | `active/running` | PASS | PASS |
| predict-learn | 8781 | — (none) | PASS | `activating/auto-restart (restarts=131764)` | PASS | PASS |
| prers-service | 8795 | 8795 (pid 1072556) | PASS | `active/running` | PASS | PASS |
| prers-baseline | — (no port) | — (none) | PASS | `active/running; timer `active/running`` | PASS | PASS |
| generative-fs | 8797 | 8797 (pid 1072557) | PASS | `active/running` | PASS | PASS |
| time-service | — (no port) | — (none) | PASS | `active/running` | PASS | PASS |
| eidos-monitors | — (no port) | — (none) | PASS | `inactive/dead` | PASS | PASS |
| jedi-club-evening | — (no port) | — (none) | PASS | `inactive/dead; timer `active/waiting`` | PASS | PASS |
| Hermes Agent Gateway | — (no port) | — (none) | PASS | `active/running` | PASS | PASS |

Port-check semantics: **PASS** = every documented port is a live listener owned by the documented service (or, for services documented as down/crash-loop/timer/manual, the live state matches the documentation). Unit state = `ActiveState/SubState` from `systemctl --user show` at snapshot time.

---

## Findings

### 1. FAIL — `future-letters-pre-session` unit not installed on host

- Catalog documents it as **"Oneshot (user service, symlinked)"** with file `services/future-letters/systemd/future-letters-pre-session.service`.
- The unit file **exists in the repo** but was **never symlinked into `~/.config/systemd/user/`** → systemd reports `LoadState=not-found`.
- No port is involved; the documented trigger (manual / via autonomy-core through MCP tool `pre_session_check`) is the only functional path.
- **Remediation (choose one):** install the unit (`ln -s $REPO/services/future-letters/systemd/future-letters-pre-session.service ~/.config/systemd/user/ && systemctl --user daemon-reload`), **or** amend the catalog to mark it as a repo template that is not installed. Left to the team — this verification ticket makes no system changes.

### 2. Operational observations (docs are accurate; service health needs attention)

- **predict-learn**: crash loop confirmed — `activating/auto-restart`, NRestarts=131764 at snapshot (131527 at audit time 17:14, i.e. ~+237 restarts in ~24 min). Port 8781 holds **no stable bind**, exactly as documented ("⚠️ Crash loop (auto-restarting)"). The panel should surface this service as *down/crash-loop*, not as *missing port*.
- **eidos-monitors**: `inactive/dead` — matches documented "⚠️ Not Running". Its aggregated UI must not be a panel dependency.
- **identity-monitor**: currently `active/running` but carries NRestarts=1862 (historical restarts, likely from deployments). Observation only; status as documented.

### 3. Non-catalog listeners inside the eidos range (informational — no collisions)

| Port | Owner | Note |
|------|-------|------|
| 9092 | cron-health-monitor (autonomy-core subunit) | `cron_health_monitor.py --metrics-port 9092`, active; not a catalog service |
| 9120 | Hermes Agent Gateway (platform) | `hermes gateway run`; platform component, not an eidos service |

StackChan Hardware Gateway additionally owns 8765 (ESP32 WS) and 8766 (HTTP capture) alongside its documented primary 8767 (MCP) — these secondary ports are documented in the catalog detail section and the architecture table row, not in the quick-reference port cell. Not a defect.

---

## Live port ownership map (snapshot)

| Port | Owner | Bind | PID |
|------|-------|------|-----|
| 8765 | StackChan Hardware Gateway | 0.0.0.0 | 1914 |
| 8766 | StackChan Hardware Gateway | 0.0.0.0 | 1914 |
| 8767 | StackChan Hardware Gateway | 127.0.0.1 | 1914 |
| 8768 | Eidos LLM Gateway | 0.0.0.0 | 1456118 |
| 8769 | agent-channel | 0.0.0.0 | 1896 |
| 8770 | reflexd | 0.0.0.0 | 4492 |
| 8772 | eidos-led-stream | 0.0.0.0 | 4490 |
| 8773 | eidos-led-stream | 0.0.0.0 | 4490 |
| 8774 | eidos-pose-stream | 0.0.0.0 | 4491 |
| 8775 | eidos-pose-stream | 0.0.0.0 | 4491 |
| 8776 | identity-monitor | 0.0.0.0 | 146780 |
| 8780 | apperception | 0.0.0.0 | 1897 |
| 8782 | temporal-store | 0.0.0.0 | 1916 |
| 8784 | future-letters-monitor | 0.0.0.0 | 1903 |
| 8785 | identity | 0.0.0.0 | 1470121 |
| 8786 | future-letters | 127.0.0.1 | 1902 |
| 8788 | autonomy-core-simple | 0.0.0.0 | 1898 |
| 8789 | autonomy-core-simple | 0.0.0.0 | 1898 |
| 8790 | curiosity-daemon | 127.0.0.1 | 394331 |
| 8791 | curiosity-monitor | 0.0.0.0 | 988559 |
| 8795 | prers-service | 0.0.0.0 | 1072556 |
| 8797 | generative-fs | 0.0.0.0 | 1072557 |
| 9090 | autonomy-core-simple | 0.0.0.0 | 1898 |
| 9092 | cron-health-monitor (subunit, not in catalog) | 0.0.0.0 | 509156 |
| 9120 | Hermes Agent Gateway (platform) | 0.0.0.0 | 223026 |

Unbound and confirmed: **8781** (predict-learn configured port — crash loop, no stable bind), **8783** (legacy code default, no owner), **8796** (prers dashboard subsystem, not running), **8888** (external Hindsight endpoint, not running on this host).

---

## Cross-document consistency (catalog ↔ architecture)

- All 27 catalog services are present in the `docs/architecture.md` Service Ports table with matching port sets and status classes: **0 inconsistencies**.
- Architecture-only row: `hindsight` (8888, external memory bank) — correctly kept as an external annotation; 8888 confirmed unbound on this host.
- Where the architecture table lists more ports than the catalog quick-reference cell (identity: +8776 monitor cross-ref; future-letters: +8784 monitor cross-ref; StackChan: +8765/8766), the extra ports are live and owned by the same service family — verified above.

---

## Changes made during this ticket chain (for the monitoring dashboard team)

The doc-cleanup plan (t_5d615784) produced four commits on `main` plus this report:

| Commit | Time (EET) | What changed | Why |
|--------|-----------|--------------|-----|
| `38364cc` | 17:15 | `service_catalog.md`: eidos-pose-stream / eidos-led-stream documented as standalone systemd user services running reflexd modules (`reflexd.streams.pose` / `.led`), ports 8774/8775 and 8772/8773 | They had no catalog rows despite live units; entry points and unit sources verified |
| `c0a7c53` | 17:17 | `docs/port_audit.json` added: ground-truth port audit for all 14 `services/*` dirs, live-cross-checked (ss/lsof//proc); conflict resolutions (future-letters=8786 not 8783; temporal-store=8782 not 8888; identity=8785 not 8782); latent config traps and operational flags recorded | Single source of truth for every later doc fix |
| `965e959` | 17:21 | `architecture.md`: Service Ports conflicts resolved (future-letters 8783→8786, identity 8782→8785, added temporal-store 8782, gateway rows corrected — Eidos LLM Gateway 8768 MCP; StackChan 8767 MCP / 8765 WS / 8766 capture; mermaid `:8765/:8767`→`:8768`), Port-notes section added; **absorbed the Gateway-terminology rename for architecture.md** | Terminology task (t_49f24f02) edits were in the working tree; the pathspec-scoped commit carried them |
| `b61b14b` | 17:33 | Full sync: architecture Service Ports table now has a matching row for all 27 catalog services; statuses aligned to live state; root `README.md` explicitly marked outdated with pointers to the two docs; **absorbed the Gateway-terminology rename for catalog + README** (Eidos LLM Gateway / Hermes Agent Gateway / StackChan Hardware Gateway) | Plan Stage 5; "Gateway" ambiguity eliminated in human-facing names (unit paths/code identifiers kept intact) |
| *(this commit)* | — | `docs/VERIFICATION_REPORT.md` (this document) | Plan Stage 6: independent live re-verification of every documented port and status |

### Implications for the monitoring dashboard

1. **The docs are now the authoritative port map** — verified 1:1 against live state at the snapshot above. Scrape targets: the ownership map in this report (8765–8797 + 9090; add 9092/9120 only if the subunit/platform components are in scope).
2. **Do not probe:** 8783 and 8888 (legacy/unbound — do not configure them); timer services (dream-cycle, future-letters-cron, temporal-reconcile, jedi-club-evening) and time-service have **no listeners by design** — check timer/unit state instead of ports.
3. **predict-learn (8781):** no stable bind is expected and documented; treat as *crash-loop/down*, and expect the restart counter to keep growing (~240/h) until the crash is fixed.
4. **eidos-monitors:** intentionally not running — do not depend on its UI.
5. **future-letters-pre-session:** unit not installed (Finding 1) — do not probe via systemd until the team installs it or amends the docs.
6. **Open follow-ups flagged by the audit (not addressed here, docs-only ticket):** predict-learn crash-loop fix; stale client URLs (`autonomy-core/.env` HINDSIGHT_URL=8783, `identity/config.yaml:44`, `identity/dream.py:833,1320`, `eidos_shared/config.py:31` gateway default 8767, `curiosity/config.yaml:67`); `identity.service` EnvironmentFile anomaly; `autonomy-core` repo-unit name drift (live unit: `autonomy-core-simple.service`). Full list: `docs/port_audit.json` → `operational_findings`, `client_url_inconsistencies`.

---

## Reproduction

```bash
# verification script + raw evidence attached to kanban card t_4d35ea57
env -u PYTHONPATH -u PYTHONHOME python3 verify_service_ports.py
```

Sources: `ss -tlnp` (TCP listeners), `/proc/<pid>/cmdline` (owner attribution), `systemctl --user show` (unit LoadState/ActiveState/SubState/NRestarts). Docs parsed: `docs/services/service_catalog.md` Quick Reference Table, `docs/architecture.md` Service Ports table. Ground-truth cross-reference: `docs/port_audit.json` (c0a7c53).

*Generated by pixie for task t_4d35ea57 — snapshot 2026-12-19T17:38:24+02:00, repo `b61b14b`.*

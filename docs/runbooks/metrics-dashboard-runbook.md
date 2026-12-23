# Runbook — metrics-dashboard (metrics-dashboard-runbook)

**Service:** `eidos-metrics-dashboard.service` (port 8798) + `eidos-metrics-snapshot.timer`/`eidos-metrics-snapshot.service` (snapshot scraper, every 5 min)
**Logs:** `journalctl --user -u eidos-metrics-dashboard.service -f`, `journalctl --user -u eidos-metrics-snapshot.service -f`
**Data store:** `~/.local/share/eidos/metrics_snapshots.sqlite` (scraper writes; dashboard reads read-only)
**Dashboard UI:** `http://127.0.0.1:8798` (PRERS baseline view at `/prers`)
**API:** `GET /health`, `/api/snapshot`, `/api/changes`, `/api/alerts`, `/api/prers`, `/api/history`, `/metrics`
**Staleness semantics:** a source with no successful scrape for >2h is "silent" — surfaced by `/api/alerts` and `eidos_metrics_source_silent == 1` on `:8798/metrics`; Prometheus can alert on `eidos_metrics_source_silent == 1` (>2h threshold)
**Retention / purge:** rows older than 7 days purged on every scraper run; DB file capped at 500 MB — above that, oldest 20% of samples purged + VACUUM (Sheckley-1 hard retention, never infinite)
**Consumers:** Prometheus (`localhost:8798` job in prometheus.yml scrapes `:8798/metrics`), Grafana observability platform
**Unit:** `eidos-metrics-dashboard.service` — enabled, `Restart=on-failure`, runs `platform/metrics_store/dashboard_server.py --host 0.0.0.0 --port 8798` from the repo venv
**Scraped sources (14):** agent-channel, alertmanager, apperception, autonomy-core, curiosity-daemon, curiosity-monitor, eidos-gateway, future-letters, identity, predict-learn, prers-baseline-collector, prers-service, reflexd, temporal-store

## Data Flow

```
Eidos services (/metrics on their ports)
        │ every 5 min (OnCalendar)
        ▼
eidos-metrics-snapshot.timer  →  eidos-metrics-snapshot.service (one-shot scraper)
        │  per-source: ok / http_code / latency_ms / n_samples / error
        ▼
~/.local/share/eidos/metrics_snapshots.sqlite   (flat snapshot store, 7-day retention / 500 MB cap)
        │  read-only
        ▼
eidos-metrics-dashboard.service  (:8798)
   ├─ GET /health                 {"ok": true}
   ├─ GET /api/snapshot           per-source scrape results
   ├─ GET /api/changes            changed / new / disappeared / frozen + top deltas
   ├─ GET /api/alerts             staleness: sources silent >2h
   ├─ GET /api/prers              PRERS baseline view data
   ├─ GET /api/history            per-source sample history
   ├─ GET /metrics                dashboard's own Prometheus exposition
   └─ GET /prers                  PRERS baseline UI view
        ▲
   Prometheus scrapes :8798/metrics (job in prometheus.yml)
```

## Start / Stop

```bash
# Dashboard
systemctl --user start eidos-metrics-dashboard.service
systemctl --user stop eidos-metrics-dashboard.service
systemctl --user restart eidos-metrics-dashboard.service
systemctl --user status eidos-metrics-dashboard.service
systemctl --user is-active eidos-metrics-dashboard.service

# Snapshot scraper + timer
systemctl --user start eidos-metrics-snapshot.timer
systemctl --user restart eidos-metrics-snapshot.timer   # re-arm after config change
systemctl --user list-timers eidos-metrics-snapshot.timer   # next run within ~5–10 min
# Run one scrape on demand (outside schedule)
systemctl --user start eidos-metrics-snapshot.service
```

## Health Check

```bash
curl -fsS --max-time 5 http://127.0.0.1:8798/health        # expect {"ok": true}
curl -s --max-time 5 http://127.0.0.1:8798/api/snapshot     # all 14 sources: ok == 1, error == null
curl -s --max-time 5 http://127.0.0.1:8798/api/alerts       # expect no sources listed (none silent >2h)
curl -s --max-time 5 http://127.0.0.1:8798/metrics | grep -E 'eidos_metrics_source_silent|eidos_metrics_source_last_success_timestamp'
systemctl --user is-active eidos-metrics-dashboard.service   # active
systemctl --user list-timers eidos-metrics-snapshot.timer    # next run <= ~10 min
stat -c %y ~/.local/share/eidos/metrics_snapshots.sqlite     # recently mtime'd (last scraper run)
```

## API Endpoints (quick reference)

| Endpoint | Purpose |
|---|---|
| `GET /health` | Dashboard liveness: `{"ok": true}` |
| `GET /api/snapshot` | Per-source scrape: `ok`, `http_code`, `latency_ms`, `n_samples`, `error`, `ts` |
| `GET /api/changes` | Changed / new / disappeared / frozen sources + top deltas |
| `GET /api/alerts` | Staleness: sources silent >2h |
| `GET /api/prers` | PRERS baseline view data (feeds `/prers` UI) |
| `GET /api/history` | Per-source sample history |
| `GET /metrics` | Prometheus exposition: `eidos_metrics_source_last_success_timestamp`, `eidos_metrics_source_silent`, ... |

## Common Failures

| Failure | Symptom | Diagnosis | First response |
|---|---|---|---|
| **Dashboard not listening** | `curl :8798` connection refused; UI and API down | `ss -tlnp \| grep 8798`; `systemctl --user status eidos-metrics-dashboard.service`; journal | `systemctl --user restart eidos-metrics-dashboard.service` (`Restart=on-failure` handles crashes) |
| **Snapshot timer not firing** | `/api/snapshot` data stops aging; dashboard view static | `systemctl --user list-timers eidos-metrics-snapshot.timer` — `next` far in future or timer inactive | `systemctl --user restart eidos-metrics-snapshot.timer`; confirm `next` within ~5–10 min |
| **Scraper one-shot failing** | Journal errors from `eidos-metrics-snapshot.service`; store not updating | `journalctl --user -u eidos-metrics-snapshot.service -f`; check `~/.local/share/eidos/metrics_snapshots.sqlite` exists + writable + disk space | Fix permissions/disk; rerun `systemctl --user start eidos-metrics-snapshot.service` |
| **Single source FAIL** | `/api/snapshot` entry for one source: `ok: 0`, `error` set (e.g. connection refused) | `systemctl --user status <source>.service`; `journalctl --user -u <source> -f`; `ss -tlnp \| grep <source-port>` | Restart the failing source service. One dead source never blocks the others (scraper is fail-soft). |
| **Source silent >2h** | `/api/alerts` lists the source; `eidos_metrics_source_silent{source="..."} == 1` on `:8798/metrics` | Confirm source health; confirm scraper can reach its `/metrics`; check source uptime | Restart the source service; if the scraper itself is stuck, restart `eidos-metrics-snapshot.service` |

## Recovery Steps

1. `systemctl --user status eidos-metrics-dashboard.service` — confirm active, listening on 8798
2. `curl -fsS --max-time 5 http://127.0.0.1:8798/health` — expect `{"ok": true}`
3. `systemctl --user list-timers eidos-metrics-snapshot.timer` — confirm timer armed, `next` within ~5–10 min
4. `GET /api/snapshot` — confirm all 14 sources `ok == 1`; any non-ok source → restart that source service (fail-soft: one bad source never blocks the rest)
5. `GET /api/alerts` — confirm empty (no source silent >2h); cross-check `eidos_metrics_source_silent` gauges on `:8798/metrics`
6. `systemctl --user restart eidos-metrics-dashboard.service` — restores the dashboard if the UI/API process is wedged

## Escalation

- **Page Captain (on-call lead):** dashboard not listening on 8798; `/api/snapshot` failing across the board; multiple sources silent >2h after source restarts. Attach: dashboard journal, `:8798/health`, `/api/snapshot`, `:8798/metrics` silent gauges.
- **Escalate to Erika (system owner):** SQLite store corruption or growth; retention/purge changes (7 days / 500 MB); scraper target list changes; adding a Prometheus alert rule on `eidos_metrics_source_silent` (`platform/prometheus/alerts.yml`).
- Related runbooks: `prers-service-runbook.md` (PRERS baseline view depends on prers-service/prers-baseline), `prers-baseline` timer health feeds `/api/prers` freshness.
- Metrics: `eidos_metrics_source_*` on `:8798/metrics`; alert rules: `platform/prometheus/alerts.yml`

## Honoka Validation (2026-12-23)

- `GET :8798/health` → `{"ok": true}` ✅
- `eidos-metrics-dashboard.service` active + enabled ✅
- `eidos-metrics-snapshot.timer` armed; last ran 2026-12-23 13:21 EET, next within ~5–10 min ✅
- `:8798/metrics` exports `eidos_metrics_source_last_success_timestamp` and `eidos_metrics_source_silent` per source ✅
- `/api/snapshot`: 14 sources present; at validation time `apperception` showed `ok: 0` (connection refused) while all other sources were `ok: 1` — fail-soft behavior confirmed, single source did not block the rest ⚠️ (recheck apperception: `systemctl --user status apperception.service`)

---

*One-page runbook. Snapshot timer runs every 5 minutes — a silent timer is silent by design; check the timer and `/api/alerts` daily.*

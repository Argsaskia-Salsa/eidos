# future-letters Runtime Verification Findings

- **Task:** t_ada8d0f4 — Verify future-letters runtime: ports, systemd units, endpoints
- **Verified:** 2026-12-19 ~21:50 EET (live inspection: `ss -tlnp`, `/proc/<pid>/cmdline`, `systemctl --user`, `curl`)
- **Host repo HEAD:** d2227ea
- **Overall verdict:** 3 of 4 check groups PASS; 1 deviation on 8784 `/debug` (403 instead of 200/redirect — debug UI itself reachable at `/debug/future_letters_monitor.html`).

---

## Check 1 — MCP process on 8786, legacy 8783 free — **PASS**

`ss -tlnp`:

```
LISTEN 0 2048 127.0.0.1:8786 0.0.0.0:* users:(("python",pid=1902,fd=6))
```

`/proc/1902/cmdline`:

```
/home/erika/projects/eidos/.venv/bin/python -m future_letters.mcp_server --transport streamable-http --port 8786
```

- Started with `--port 8786` and `--transport streamable-http` ✓
- Bound to 127.0.0.1 (loopback only) ✓
- Legacy port **8783 has no owning process** — `ss -tlnp | grep 8783` returns nothing ✓

## Check 2 — systemd units — **PASS**

All units are **user-level** (`~/.config/systemd/user/`, symlinks into `services/future-letters/systemd/` except the monitor which is a real file). `systemctl --user is-active` / `is-enabled`:

| Unit | State | Enabled | Evidence |
|---|---|---|---|
| `future-letters.service` | active (running) since 2026-12-10 13:19:57 EET, Main PID 1902 | enabled | `Wants=autonomy-core.service` and `After=network.target autonomy-core.service` present in unit file ✓ |
| `future-letters-monitor.service` | active (running) since 2026-12-10 13:19:57 EET, Main PID 1903 | enabled | Unit description "Eidos Future Letters Monitor HTTP Server" ✓ |
| `future-letters-cron.timer` | active (waiting), next trigger 2026-12-20 10:00 EET | enabled | `OnCalendar=*-*-* 08:00:00 UTC`, `14:00:00 UTC`, `20:00:00 UTC` ✓ (matches 08:00/14:00/20:00 UTC) |
| `future-letters-pre-session` | **NOT installed** | — | No `future-letters-pre-session*` in `~/.config/systemd/user/`; not in `/etc/systemd/system/` (which contains only the 4 future-letters units: cron.service, cron.timer, monitor.service, future-letters.service); `systemctl --user list-unit-files` shows no match. Note: the source file exists in-repo at `services/future-letters/systemd/future-letters-pre-session.service` but is deliberately not installed on the host ✓ |

## Check 3 — Port 8786 endpoints — **PASS** (with standard MCP nuance)

| Path | Method | Status | Note |
|---|---|---|---|
| `/mcp` | POST (JSON-RPC `initialize`, Accept: json + event-stream) | **200** | Valid MCP streamable-http handshake response ✓ |
| `/mcp` | GET (bare) | 400 | `{"error":{"code":-32600,"message":"Bad Request: Missing session ID"}}` — standard streamable-http behavior: GET requires an established session ID |
| `/health` | GET | **404** | ✓ as expected |
| `/metrics` | GET | **404** | ✓ as expected |

Only `/mcp` responds on 8786; `/health` and `/metrics` are 404. The 400 on bare GET `/mcp` is protocol-correct (no session ID), not a failure.

## Check 4 — Port 8784 (monitor) endpoints — **PARTIAL** (one deviation)

Process: pid 1903, `python -m future_letters.http_monitor`, listening 0.0.0.0:8784.

| Path | Status | Note |
|---|---|---|
| `/health` | **200** ✓ | `{"status": "healthy", "service": "future-letters", "port": 8784, "notes_path": ".../notes.md", "notes_exists": true, ...}` |
| `/metrics` | **200** ✓ | |
| `/ready` | **200** ✓ | |
| `/live` | **200** ✓ | |
| `/api/letters` | **200** ✓ | Real data, e.g. `letter_id: intrinsic_sparse_meaning_5fa94088, state: PENDING, type: INTRINSIC_DESIRE, priority: HIGH` |
| `/api/summary` | **200** ✓ | |
| `/debug` | **403** ✗ | Expected 200/redirect. See root cause below. |
| `/debug/future_letters_monitor.html` | **200** ✓ | The debug UI itself works. |

**Root cause of `/debug` → 403:** in `src/future_letters/http_monitor.py`, `add_static("/debug/", ...)` is registered **before** `add_get("/debug", redirect-handler)`. aiohttp's `StaticResource` also matches the prefix-less `/debug` path, and with directory listing disabled it returns 403 Forbidden before the redirect handler is reached. The redirect route is effectively shadowed. Suggested fix: register the `/debug` redirect first, or handle `/debug` inside the static resource's index.

---

## Summary

| # | Check | Verdict |
|---|---|---|
| 1 | MCP on 8786 with `--port 8786` streamable-http; 8783 free | PASS |
| 2 | Units: future-letters (Wants=autonomy-core), monitor, cron timer 08/14/20 UTC; pre-session not installed | PASS |
| 3 | 8786: only `/mcp` responds (200 on valid POST), `/health` + `/metrics` 404 | PASS |
| 4 | 8784: health/metrics/ready/live + letters API 200; `/debug` 403 (debug UI OK at `/debug/future_letters_monitor.html`) | PARTIAL |

Follow-up candidate (not in scope of this card): fix `/debug` route shadowing in `http_monitor.py` so `/debug` returns the intended redirect (302 → `/debug/future_letters_monitor.html`).
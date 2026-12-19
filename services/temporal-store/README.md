# Temporal-Store Service

The Eidos Temporal-Store Service is a temporal event store with a SQLite
index for Hindsight, supporting dual-write sync and periodic reconciliation.
It exposes an MCP tool surface; a Hindsight-compatible v1 recall/retain API
is documented in the service catalog but is **not implemented** in this
service (see Hindsight v1 API below).

Note on port 8888: that is the **external Hindsight memory bank** (a Hermes
platform component, default `hindsight_url` in
`eidos_shared.config.BaseServiceSettings`, `http://localhost:8888`) — not an
eidos `services/*` entity, with no systemd unit, and not listening on this
host. It does not collide with temporal-store. Older catalog rows listing
temporal-store as 8888 were a docs error, resolved in the port audit.

## Deployment

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified
2026-12-19.

- **Entry point (MCP server):** `python -m temporal_store.mcp_server`
- **Entry point (reconcile):** `python -m temporal_store.reconcile` (oneshot)
- **Port:** 8782 (MCP). Hardcoded in `uvicorn.run` (`mcp_server.py:210`);
  `.env.example` `MCP_PORT=8782` agrees. The value is not consumed by code
  (`config.py` reads neither env nor yaml) — editing `.env` has no runtime
  effect; the port is effectively hardcoded.
- **systemd:** `temporal-store.service` (`Type=simple`), installed as a
  **regular file** at `~/.config/systemd/user/temporal-store.service` (not
  symlinked from the repo). The installed unit is a trimmed variant of the
  repo's hardened variant
  (`services/temporal-store/systemd/temporal-store.service`): repo sets
  `Restart=always`, `MemoryMax=512M`, `CPUQuota=50%`, and full sandboxing;
  installed uses `Restart=on-failure` with minimal hardening. User-level
  only — no system-level temporal units exist.
- **Dependencies:** none.
- **Live state (snapshot 2026-12-19):** active/running, listening on
  0.0.0.0:8782 (pid 1916, since 2026-12-10 13:19:57 EET).

## systemd Units

| Unit | Type | Repo file | Dependencies | Live state |
|------|------|-----------|--------------|------------|
| `temporal-store.service` | service (`Type=simple`) | `services/temporal-store/systemd/temporal-store.service` | `network.target` | active/running (user unit) |
| `temporal-reconcile.service` + `.timer` | oneshot + timer | `services/temporal-store/systemd/temporal-reconcile.*` | `Requires=temporal-store.service` (repo) | service inactive (dead) between runs (expected); timer enabled/active |

The reconcile timer fires the oneshot reconcile service; between runs the
service is correctly `inactive (dead)`. Last run 2026-12-19 22:24 EET, exit
0.

**Timer cadence — fixed 2026-12-19.** The installed timer originally carried
`OnCalendar=*:0/6`, which resolved to every 6 minutes instead of every 6
hours (flagged by systemd verification, card `t_96d61a3f`). Fix card
`t_3b8ab07a` (completed 2026-12-19 22:33 EET, commit `c443c98`) set
`OnCalendar=00/6:00:00` (00/06/12/18 boundaries) in both the repo timer file
and the installed unit, then ran `daemon-reload`. Live-verified: normalized
form `*-*-* 00/6:00:00`, LastTrigger 22:30:03 EET, NextElapse 2026-12-20
00:00:00 EET — the 6-hour cadence is now real, not aspirational.

## Panel Endpoints (health / metrics / streams)

Live-probed 2026-12-19 against `temporal-store.service` (pid 1916):

| Endpoint | Method | Status | Notes |
|----------|--------|--------|-------|
| `/health` | GET | 200 | Custom handler; `{"status":"healthy","service":"temporal-store"}` |
| `/metrics` | GET | 200 | Custom handler; the live build (started 2026-12-10) serves default collectors only — the shared `eidos_*` registry lands with commit `f083f2a` after a restart (FLAG B, partial) |
| `/events/stream` | WebSocket | 101 + connected | Probed: upgrade succeeded; first message `{"type":"connected", ...}` with event types store_fact, query_facts, reconcile, health_check, fact_stored, facts_queried, reconciliation_complete, reconciliation_error |
| `/mcp` | POST | 200 | MCP streamable-HTTP endpoint; `POST /mcp` with `initialize` -> 200 (serverInfo `temporal-store` v4.2.7, protocolVersion 2025-03-26). `GET /mcp` -> 400 by design (no session ID) |
| `/ready`, `/live` | GET | 404 | Not wired — code registers only `/health`, `/metrics`, `/events/stream`, `/tests/debug` plus FastMCP `/mcp` |

Hindsight-compatible v1 API (documented in `docs/services/service_catalog.md` L226):

- `POST /v1/default/banks/{bank_id}/memories/recall` — recall
- `POST /v1/default/banks/{bank_id}/memories` — retain

**Not implemented** — both return 404 live; no `/v1/*` route exists in `src/`
or compiled bytecode. temporal-store treats Hindsight as an outbound sink
adapter (`write_queue.py` -> `hindsight_writer.retain(...)`), not an inbound
HTTP API. The external Hindsight bank on 8888 is not listening on this host,
so these endpoints exist nowhere locally. Defect flagged: either implement
the v1 routes or correct README + catalog (FLAG E; catalog edit out of scope
for this card).

## Tests

```bash
cd services/temporal-store && ~/.hermes/bin/uv run python -m pytest tests/ -q
```

Verified 2026-12-19: exit 0, **48 passed / 0 failed** in 8.98s
(`test_config.py`, `test_integration.py`, `test_models.py`,
`test_reconcile.py`, `test_store.py`, `test_write_queue.py`). Bare `uv` is
not on the default shell PATH on this host — use `~/.hermes/bin/uv` (or any
shell where `uv` is on PATH). The earlier recorded failure (1 failed / 30
passed, 2026-12-17) is not reproducing; the suite has grown to 48 tests and
is fully green.

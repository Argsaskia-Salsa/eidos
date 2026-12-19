# Runbook — eidos-gateway (eidos-gateway-runbook)

Supersedes `docs/runbooks/eidos-gateway.md` (renamed to the Phase 8A `*-runbook.md` standard).

**Service:** `eidos-gateway.service` (`gateway.mcp_server`, active, port 8768)
**Logs:** `journalctl --user -u eidos-gateway -f`
**Health:** `GET http://127.0.0.1:8768/health`; LLM path `POST http://127.0.0.1:8768/v1/chat/completions`
**Metrics:** shared registry `eidos_llm_requests_total`, `eidos_llm_latency_seconds`, `eidos_llm_circuit_breaker_state` (per provider) — exposed via autonomy-core `:9090/metrics`
**Unit:** `services/eidos-gateway/systemd/` (MCP server)
**Providers:** litellm / strata
**Fallback:** local fallback model when all providers are down (OP-08 design)
**Pixie vision:** qwen4-35b multimodal path
**Alerts:** `platform/prometheus/alerts.yml` (no dedicated gateway alert yet — gap)

## Start / Stop

```bash
systemctl --user start eidos-gateway
systemctl --user stop eidos-gateway
systemctl --user restart eidos-gateway
systemctl --user status eidos-gateway
systemctl --user is-active eidos-gateway
```

## Health Check

```bash
curl -fsS --max-time 5 http://127.0.0.1:8768/health            # {"status":"healthy","service":"eidos-llm-gateway"}
curl -fsS --max-time 10 -X POST http://127.0.0.1:8768/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"eidos-local","messages":[{"role":"user","content":"ping"}]}'
# Expect a valid completion or a graceful fallback response; not connection refused / 404
curl -s --max-time 5 http://127.0.0.1:9090/metrics | grep eidos_llm_
```

## Common Failures

| Failure | Symptom | Diagnosis | First response |
|---|---|---|---|
| **Provider down (litellm/strata)** | LLM requests fail; `eidos_llm_circuit_breaker_state` = 1 (open) | Check provider endpoint + credentials; circuit breaker auto-half-opens | Confirm local fallback serves |
| **Routing misconfiguration** | Requests routed to wrong/dead provider; 404/502 from gateway | Review gateway routing config; `journalctl --user -u eidos-gateway -f` | Restart `eidos-gateway` after config change |
| **Pixie vision failure (qwen4-35b)** | Vision/multimodal path errors; text-only fallback active | Check vision model availability; `journalctl --user -u eidos-gateway -f` | Restart gateway; verify vision model endpoint |
| **Fallback trigger (local model)** | All providers down → local fallback responds; quality degraded | Confirm fallback is intentional, not silent | Page if fallback persists >1 tick interval |
| **Gateway not listening** | `curl :8768` connection refused | `ss -tlnp | grep 8768` | `systemctl --user restart eidos-gateway` |

## Recovery Steps

1. `systemctl --user status eidos-gateway` — confirm running/listening on 8768
2. `journalctl --user -u eidos-gateway --since "1 hour ago" | tail -n 50` — provider errors, circuit-breaker flips
3. Test health endpoint (GET /health + POST /v1/chat/completions) — confirm response or fallback
4. `systemctl --user restart eidos-gateway` — reload config, re-establish provider connections
5. Verify `eidos_llm_requests_total` increases and circuit breaker returns to closed (0)
6. If all providers down: document fallback usage and page LLM provider owner

## Escalation

- **Page Captain (on-call lead):** gateway not listening; all providers down with fallback exhausted; `eidos_llm_errors_total` spike. Attach: eidos-gateway journal, provider status, `:8768` health result, circuit-breaker metric.
- **Escalate to Erika (system owner):** routing configuration changes; provider credential rotation; adding `eidos_llm_errors_total` spike alert (none exists yet — gap).
- Related runbooks: `autonomy-core-runbook.md` (LLM gateway feeds autonomy via MCP), `dream-cycle-runbook.md` (voice/LLM in REM)
- Metrics: `eidos_llm_*` on `:9090/metrics`; alert rules: `platform/prometheus/alerts.yml`

## Honoka Validation (2026-12-19, re-verified)

- `GET :8768/health` → healthy ✅
- `POST :8768/v1/chat/completions` → HTTP 404 "Not Found" — route not served; possible live routing misconfiguration ⚠️ (investigate routing config before declaring a provider down)
- `eidos_llm_*` metrics present on `:9090` ✅

---
*One-page runbook. Confirm the local fallback actually engages before declaring "all providers down" — a silent non-fallback is a total outage.*
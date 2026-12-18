# Runbook — eidos-gateway (LLM)

**Service:** `eidos-gateway.service` (`gateway.mcp_server`, pid 1456118, port 8768)
**Logs:** `journalctl --user -u eidos-gateway -f`
**Health:** `curl -X POST localhost:8768/v1/chat/completions` (LLM gateway health per task notes)
**Metrics:** shared registry `eidos_llm_requests_total`, `eidos_llm_latency_seconds`, `eidos_llm_circuit_breaker_state` (per provider)
**Unit:** `services/eidos-gateway/systemd/` (MCP server)
**Fallback:** local fallback when all providers down (OP-08 design)

---

## Start / Stop

```bash
systemctl --user start eidos-gateway
systemctl --user stop eidos-gateway
systemctl --user restart eidos-gateway
systemctl --user status eidos-gateway
systemctl --user is-active eidos-gateway
```

---

## Health Check

```bash
curl -fsS --max-time 10 -X POST http://127.0.0.1:8768/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"eidos-local","messages":[{"role":"user","content":"ping"}]}'
# Expect a valid completion or a graceful fallback response, not connection refused
curl -s --max-time 5 http://127.0.0.1:9090/metrics | grep eidos_llm_   # if collocated on autonomy-core :9090
```

---

## Common Failures

| Failure | Symptom | First response |
|---|---|---|
| **Provider down** | LLM requests fail; `eidos_llm_circuit_breaker_state` = 1 (open) for a provider | Check provider endpoint + credentials; circuit breaker auto-half-opens; confirm local fallback serves |
| **Routing misconfig** | Requests routed to wrong/dead provider; 404/502 from gateway | Review gateway routing config; restart `eidos-gateway` after config change |
| **Pixie vision failure** | Vision/multimodal path errors; text-only fallback active | Check vision model availability; `journalctl --user -u eidos-gateway -f` |
| **Fallback trigger** | All providers down → local fallback responds; quality degraded | Confirm fallback is intentional (not silent); page if fallback persists >1 tick interval |
| **Gateway not listening** | `curl :8768` connection refused | `systemctl --user restart eidos-gateway`; `ss -tlnp \| grep 8768` |

---

## Recovery Steps

1. `systemctl --user status eidos-gateway` — confirm running/listening on 8768
2. `journalctl --user -u eidos-gateway --since "1 hour ago" | tail -n 50` — provider errors, circuit-breaker flips
3. Test health endpoint (POST `/v1/chat/completions`) — confirm response or fallback
4. `systemctl --user restart eidos-gateway` — reload config, re-establish provider connections
5. Verify `eidos_llm_requests_total` increases and circuit breaker returns to closed (0)
6. If all providers down, document fallback usage and page LLM provider owner

---

## Escalation

- Page infra/LLM owner + attach: eidos-gateway journal, provider status, `:8768` health result, circuit-breaker metric
- Related runbooks: `autonomy-core.md` (LLM gateway feeds autonomy via MCP), `dream-cycle.md` (voice/LLM in REM)
- No dedicated alert yet for gateway — add `eidos_llm_errors_total` spike alert if not present (gap)

---
*One-page runbook. Confirm local fallback actually engages before declaring "all providers down" — a silent non-fallback is a total outage.*

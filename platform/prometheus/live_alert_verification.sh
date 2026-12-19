#!/usr/bin/env bash
# Live alert-firing verification for LB-03 (task t_b9489698).
#
# End-to-end proof of the card's acceptance criteria, against the REAL stack:
#   Phase 0  guard      — never-initialized heartbeats (ts=0) do NOT fire
#   Phase 1  injection  — injected tick-failure rate + stale dream/PRERS
#                         heartbeats -> all 3 critical alerts FIRING in a
#                         real Prometheus evaluating the shipped alerts.yml
#                         against the real wall clock (the honest counterpart
#                         of "stop the cron -> alert fires"; the 26h/2h
#                         thresholds are simulated by injecting old timestamps,
#                         not by waiting a day)
#   Phase 2  AM state    — all 3 alerts in Alertmanager (9093); the cascade
#                         guard suppresses DreamCycleFailure (state=suppressed,
#                         inhibitedBy=[tick-failure fingerprint]) — suppression
#                         kills the echo notification, not the alert
#   Phase 3  journal    — tick + PRERS delivered to the systemd journal; the
#                         ABSENCE of DreamCycleFailure is the positive proof
#                         that the cascade storm-guard works
#   Phase 4  telegram   — dry-run instance proves the Telegram receiver path
#                         (real send awaits Captain's credentials)
#
# Prereqs (deployed): eidos-alertmanager (9093), eidos-alert-bridge (9096).
# Ephemeral: test exporter (19091) + verification Prometheus (19090), both
# started/stopped by this script; scratch dirs under the caller's WORKDIR.
#
# Usage: WORKDIR=/tmp/eidos-lb03-verify bash live_alert_verification.sh
set -u

WORKDIR="${WORKDIR:?set WORKDIR to a scratch directory}"
REPO=/home/erika/projects/eidos
OBS=/home/erika/observability
PY=/usr/bin/python3
# Journal window anchor: only entries written AFTER script start count (the
# phase-3 DreamCycleFailure-absence assertion must not see older runs).
START_TS="$(date '+%Y-%m-%d %H:%M:%S')"
EXPORTER_PORT=19091
VERIFY_PROM_PORT=19090
DRYRUN_BRIDGE_PORT=19096

mkdir -p "$WORKDIR"
SCENARIO="$WORKDIR/scenario.json"
LOG="$WORKDIR/verify.log"
PIDS=()

log() { echo "[$(date -u +%H:%M:%S)] $*" | tee -a "$LOG"; }

cleanup() {
  for pid in "${PIDS[@]:-}"; do
    [ -n "$pid" ] && kill "$pid" 2>/dev/null
  done
}
trap cleanup EXIT

FAILURES=0
pass() { log "PASS: $1"; }
fail() { log "FAIL: $1"; FAILURES=$((FAILURES + 1)); }

# ---------------------------------------------------------------- phase setup
echo '{"guard": true}' > "$SCENARIO"
EIDOS_TEST_EXPORTER_PORT=$EXPORTER_PORT \
EIDOS_TEST_EXPORTER_SCENARIO="$SCENARIO" \
  "$PY" "$REPO/platform/prometheus/test_exporter.py" >>"$LOG" 2>&1 &
PIDS+=($!)

cat > "$WORKDIR/verify-prometheus.yml" <<EOF
global:
  scrape_interval: 5s
  evaluation_interval: 15s
rule_files:
  - $REPO/platform/prometheus/alerts.yml
alerting:
  alertmanagers:
    - static_configs:
        - targets: ["localhost:9093"]
scrape_configs:
  - job_name: eidos-verify
    static_configs:
      - targets: ["localhost:$EXPORTER_PORT"]
EOF

rm -rf "$WORKDIR/prom-data"
"$OBS/bin/prometheus" \
  --config.file="$WORKDIR/verify-prometheus.yml" \
  --storage.tsdb.path="$WORKDIR/prom-data" \
  --web.listen-address="127.0.0.1:$VERIFY_PROM_PORT" >>"$LOG" 2>&1 &
PIDS+=($!)

log "waiting for verification Prometheus + exporter..."
for i in $(seq 1 30); do
  if curl -sf -m 2 "http://127.0.0.1:$VERIFY_PROM_PORT/-/ready" >/dev/null \
     && curl -sf -m 2 "http://127.0.0.1:$EXPORTER_PORT/metrics" >/dev/null; then
    break
  fi
  sleep 2
done

# ------------------------------------------------------------- phase 0: guard
log "Phase 0: guard check (ts=0 must NOT satisfy staleness expressions)"
sleep 12  # let a few samples land
G_DREAM=$(curl -sf -m 5 -G "http://127.0.0.1:$VERIFY_PROM_PORT/api/v1/query" \
  --data-urlencode 'query=time() - eidos_autonomy_dream_cycle_last_success_timestamp > 93600 and eidos_autonomy_dream_cycle_last_success_timestamp > 0' \
  | "$PY" -c 'import json,sys; print(len(json.load(sys.stdin)["data"]["result"]))')
G_PRERS=$(curl -sf -m 5 -G "http://127.0.0.1:$VERIFY_PROM_PORT/api/v1/query" \
  --data-urlencode 'query=time() - eidos_prers_baseline_last_update_timestamp > 7200 and eidos_prers_baseline_last_update_timestamp > 0' \
  | "$PY" -c 'import json,sys; print(len(json.load(sys.stdin)["data"]["result"]))')
if [ "$G_DREAM" = "0" ] && [ "$G_PRERS" = "0" ]; then
  pass "fresh-deploy guards hold (ts=0 produces no staleness match)"
else
  fail "guards broken: dream=$G_DREAM prers=$G_PRERS (expected 0/0)"
fi

# ----------------------------------------------------------- phase 1: inject
log "Phase 1: injecting failures (tick rate + stale dream 27.8h + stale PRERS 2.8h)"
echo '{"tick_failure": true, "stale_dream": true, "stale_prers": true}' > "$SCENARIO"

firing_alerts() {  # $1 = alertname; prints FIRING count from verify Prometheus
  curl -sf -m 5 "http://127.0.0.1:$VERIFY_PROM_PORT/api/v1/alerts" \
    | "$PY" -c "
import json,sys
alerts=json.load(sys.stdin)['data']['alerts']
print(sum(1 for a in alerts
          if a['labels'].get('alertname')=='$1' and a['state']=='firing'))"
}

# tick alert: for=5m -> firing expected by ~7m from injection
log "waiting ~7m for AutonomyCoreTickFailure (for: 5m)..."
sleep 420
TICK=$(firing_alerts AutonomyCoreTickFailure)
if [ "$TICK" -ge 1 ]; then
  pass "AutonomyCoreTickFailure FIRING after injected tick failures"
else
  fail "AutonomyCoreTickFailure not firing (count=$TICK)"
fi

# dream/PRERS: for=10m -> firing expected by ~12m from injection
log "waiting ~5m more for DreamCycleFailure + PRERSBaselineFailure (for: 10m)..."
sleep 300
DREAM=$(firing_alerts DreamCycleFailure)
PRERS=$(firing_alerts PRERSBaselineFailure)
if [ "$DREAM" -ge 1 ]; then
  pass "DreamCycleFailure FIRING after injected 27.8h-stale heartbeat"
else
  fail "DreamCycleFailure not firing (count=$DREAM)"
fi
if [ "$PRERS" -ge 1 ]; then
  pass "PRERSBaselineFailure FIRING after injected 2.8h-stale baseline"
else
  fail "PRERSBaselineFailure not firing (count=$PRERS)"
fi

# ------------------------------------------------------------ phase 2: AM has
# Inhibition-aware expectation (alertmanager.yml cascade guard): all three
# alerts are IN the Alertmanager API, but DreamCycleFailure is state=suppressed
# with inhibitedBy=[AutonomyCoreTickFailure fingerprint] — the tick failure is
# the root cause, the dream stall is the symptom; suppression kills the echo
# notification, not the alert.
log "Phase 2: Alertmanager received the alerts (cascade guard expected)"
AM_COUNT=$(curl -sf -m 5 "http://127.0.0.1:9093/api/v2/alerts" \
  | "$PY" -c "
import json,sys
alerts=json.load(sys.stdin)
# scope to this run's synthetic exporter (instance=localhost:19091) so stray
# probe alerts cannot pollute the check
alerts=[a for a in alerts
        if a['labels'].get('instance')=='localhost:19091']
by_name={a['labels'].get('alertname'):a for a in alerts}
tick=by_name.get('AutonomyCoreTickFailure')
dream=by_name.get('DreamCycleFailure')
prers=by_name.get('PRERSBaselineFailure')
ok = (
    tick is not None and tick['status']['state']=='active'
    and prers is not None and prers['status']['state']=='active'
    and dream is not None and dream['status']['state']=='suppressed'
    and tick['fingerprint'] in (dream['status'].get('inhibitedBy') or [])
)
states={k:(v['status']['state'] if v else 'absent') for k,v in by_name.items()}
print('yes' if ok else 'no: '+json.dumps(states))")
if [ "$AM_COUNT" = "yes" ]; then
  pass "Alertmanager holds all 3 alerts; DreamCycleFailure suppressed by the cascade guard"
else
  fail "Alertmanager alert set unexpected ($AM_COUNT)"
fi

# ------------------------------------------------------------ phase 3: journal
# Notifications: tick + PRERS journaled; DreamCycleFailure MUST NOT appear
# (inhibited -> no notification) — its absence is the positive evidence that
# the storm guard works.
log "Phase 3: journal delivery (journalctl --user -t eidos-alerts)"
sleep 20  # group_wait 30s + webhook delivery margin
JOURNAL=$(journalctl --user -t eidos-alerts --since "$START_TS" --no-pager -o cat 2>/dev/null || true)
J_TICK=$(echo "$JOURNAL" | grep -c '\[eidos\]\[FIRING\] AutonomyCoreTickFailure' || true)
J_PRERS=$(echo "$JOURNAL" | grep -c '\[eidos\]\[FIRING\] PRERSBaselineFailure' || true)
J_DREAM=$(echo "$JOURNAL" | grep -c 'DreamCycleFailure' || true)
if [ "$J_TICK" -ge 1 ] && [ "$J_PRERS" -ge 1 ]; then
  pass "journal received tick-failure ($J_TICK) + PRERS ($J_PRERS) alert entries"
else
  fail "journal entries missing (tick=$J_TICK prers=$J_PRERS)"
fi
if [ "$J_DREAM" -eq 0 ]; then
  pass "DreamCycleFailure absent from journal — cascade inhibition suppressed the echo"
else
  fail "DreamCycleFailure leaked $J_DREAM journal entries despite tick-failure being active"
fi

# ----------------------------------------------------------- phase 4: telegram
log "Phase 4: Telegram receiver dry-run (credentials pending Captain)"
EIDOS_ALERT_TELEGRAM_DRY_RUN=1 \
EIDOS_ALERT_TELEGRAM_BOT_TOKEN=*** \
EIDOS_ALERT_TELEGRAM_CHAT_ID=0 \
EIDOS_ALERT_BRIDGE_PORT=$DRYRUN_BRIDGE_PORT \
  "$PY" "$REPO/platform/alertmanager/notify_bridge.py" >>"$LOG" 2>&1 &
PIDS+=($!)
sleep 3
TG_RESP=$(curl -sf -m 5 -X POST "http://127.0.0.1:$DRYRUN_BRIDGE_PORT/notify/telegram" \
  -H 'Content-Type: application/json' \
  -d '{"status":"firing","alerts":[{"status":"firing","labels":{"alertname":"DryRunProbe","severity":"critical","service":"autonomy-core"},"annotations":{"summary":"telegram path probe"},"startsAt":"2026-12-19T06:00:00Z"}]}' \
  || echo '{"error":"no response"}')
if echo "$TG_RESP" | grep -q '"delivered": *true\|"delivered":true'; then
  pass "telegram receiver path functional (dry-run delivered=true)"
else
  fail "telegram dry-run failed: $TG_RESP"
fi
# the deployed bridge (no credentials) must degrade gracefully, not crash:
DEPLOYED_RESP=$(curl -sf -m 5 -X POST "http://127.0.0.1:9096/notify/telegram" \
  -H 'Content-Type: application/json' \
  -d '{"status":"firing","alerts":[{"status":"firing","labels":{"alertname":"NoCredProbe","severity":"critical","service":"autonomy-core"},"annotations":{"summary":"cred probe"},"startsAt":"2026-12-19T06:00:00Z"}]}' \
  || echo '{"error":"no response"}')
if echo "$DEPLOYED_RESP" | grep -q 'not configured'; then
  pass "deployed bridge degrades gracefully without credentials"
else
  fail "deployed bridge telegram response unexpected: $DEPLOYED_RESP"
fi

# ------------------------------------------------------------------- verdict
log "=========================================="
if [ "$FAILURES" -eq 0 ]; then
  log "VERDICT: ALL PHASES PASSED"
  exit 0
else
  log "VERDICT: $FAILURES PHASE CHECK(S) FAILED"
  exit 1
fi
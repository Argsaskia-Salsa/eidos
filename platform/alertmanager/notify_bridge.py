#!/usr/bin/env python3
"""Eidos alert notification bridge (LB-03, task t_b9489698).

Receives Alertmanager webhook posts (platform/alertmanager/alertmanager.yml)
and delivers them to:

  1. the systemd journal (identifier ``eidos-alerts``) — for EVERY receiver
     endpoint; this is the durable audit trail:
         journalctl --user -t eidos-alerts
  2. the Telegram Bot API (Captain) — only for ``/notify/telegram`` posts and
     only when credentials are configured via environment:
         EIDOS_ALERT_TELEGRAM_BOT_TOKEN   bot token from @BotFather
         EIDOS_ALERT_TELEGRAM_CHAT_ID    target chat (Captain)
     ``EIDOS_ALERT_TELEGRAM_DRY_RUN=1`` logs the exact API call without
     sending it (verification mode — used until credentials are provisioned).

Stdlib only — no pip dependencies. Binds 127.0.0.1:9096 by default
(override: EIDOS_ALERT_BRIDGE_HOST / EIDOS_ALERT_BRIDGE_PORT). Port 9096 is
deliberately NOT 9094: Alertmanager's gossip mesh claims 0.0.0.0:9094 by
default on this host.

Systemd unit: platform/systemd/eidos-alert-bridge.service
Credential env file (chmod 600, never committed):
    /home/erika/observability/alert-bridge.env

Journal delivery chain (first available wins):
    systemd-cat --identifier=eidos-alerts --priority=<pri>
    logger -t eidos-alerts -p <pri>
    stderr (last resort, still captured by the unit's journal)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

JOURNAL_IDENTIFIER = "eidos-alerts"
SEVERITY_PRIORITY = {"critical": "err", "warning": "warn", "info": "info"}
TELEGRAM_API_TIMEOUT_S = 10
MAX_BODY_BYTES = 1 * 1024 * 1024  # 1 MiB guard against oversized posts


def _journal_priority(severity: str) -> str:
    return SEVERITY_PRIORITY.get((severity or "").lower(), "notice")


def _write_journal(message: str, priority: str) -> None:
    """Write ``message`` to the systemd journal; fail soft, never raise."""
    if shutil.which("systemd-cat"):
        try:
            proc = subprocess.run(
                ["systemd-cat", f"--identifier={JOURNAL_IDENTIFIER}",
                 f"--priority={priority}"],
                input=message.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("logger"):
        try:
            subprocess.run(
                ["logger", "-t", JOURNAL_IDENTIFIER, "-p", priority, message],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            return
        except (OSError, subprocess.SubprocessError):
            pass
    # Last resort: stderr is journaled by the systemd unit anyway.
    print(f"[{JOURNAL_IDENTIFIER}] {message}", file=sys.stderr, flush=True)


def _format_alert(alert: dict) -> str:
    """Render one Alertmanager alert into a compact journal/Telegram block."""
    labels = alert.get("labels", {}) or {}
    annotations = alert.get("annotations", {}) or {}
    status = (alert.get("status") or "firing").upper()
    name = labels.get("alertname", "<unknown>")
    service = labels.get("service", "?")
    severity = labels.get("severity", "?")
    instance = labels.get("instance", "?")
    summary = annotations.get("summary", "")
    description = " ".join((annotations.get("description") or "").split())
    started = alert.get("startsAt", "?")
    lines = [
        f"[eidos][{status}] {name}",
        f"severity={severity} service={service} instance={instance}",
    ]
    if summary:
        lines.append(f"summary: {summary}")
    if description:
        lines.append(f"description: {description[:600]}")
    lines.append(f"startsAt: {started}")
    fingerprint = alert.get("fingerprint")
    if fingerprint:
        lines.append(f"fingerprint: {fingerprint}")
    return "\n".join(lines)


def _format_group(payload: dict) -> tuple[str, str]:
    """Return (journal_message, telegram_text, ) for a webhook payload."""
    alerts = payload.get("alerts") or []
    if not alerts:
        return "empty alert group (no alerts in payload)", "empty alert group"
    severity = "info"
    for alert in alerts:
        sev = ((alert.get("labels") or {}).get("severity") or "").lower()
        if sev == "critical":
            severity = "critical"
            break
        if sev == "warning":
            severity = "warning"
    blocks = [_format_alert(alert) for alert in alerts[:16]]
    if len(alerts) > 16:
        blocks.append(f"... and {len(alerts) - 16} more alerts in this group")
    return "\n\n".join(blocks), "\n\n".join(blocks)


def _send_telegram(text: str) -> tuple[bool, str]:
    """POST to the Telegram Bot API. Returns (delivered, detail)."""
    token = os.environ.get("EIDOS_ALERT_TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("EIDOS_ALERT_TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        return False, "telegram credentials not configured"
    if os.environ.get("EIDOS_ALERT_TELEGRAM_DRY_RUN") == "1":
        return True, (
            "dry-run: would POST "
            f"https://api.telegram.org/bot<token>/.sendMessage "
            f"chat_id={chat_id} text={text[:200]!r}"
        )
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = json.dumps(
        {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
    ).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=TELEGRAM_API_TIMEOUT_S) as resp:
            ok = 200 <= resp.status < 300
            return ok, f"telegram api status {resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"telegram api HTTP {exc.code}: {exc.read()[:200]!r}"
    except (OSError, urllib.error.URLError) as exc:
        return False, f"telegram api error: {exc}"


class BridgeHandler(BaseHTTPRequestHandler):
    server_version = "eidos-alert-bridge/1.0"

    def _read_payload(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return None
        if length > MAX_BODY_BYTES:
            return None
        try:
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            return payload if isinstance(payload, dict) else None
        except (ValueError, UnicodeDecodeError):
            return None

    def _respond(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") in ("/healthz", "/health"):
            self._respond(200, {"status": "ok", "service": JOURNAL_IDENTIFIER})
        else:
            self._respond(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.rstrip("/")
        if path not in ("/notify/journal", "/notify/telegram"):
            self._respond(404, {"error": "not found"})
            return
        payload = self._read_payload()
        if payload is None:
            self._respond(400, {"error": "invalid or empty JSON body"})
            return
        journal_msg, telegram_msg = _format_group(payload)

        # 1. Journal: ALWAYS, for both endpoints (durable audit trail).
        severity = "info"
        alerts = payload.get("alerts") or []
        for alert in alerts:
            sev = ((alert.get("labels") or {}).get("severity") or "").lower()
            if sev == "critical":
                severity = "critical"
                break
            if sev == "warning":
                severity = "warning"
        _write_journal(journal_msg, _journal_priority(severity))
        delivered = True
        detail = "journaled"

        # 2. Telegram: only on /notify/telegram, fail-soft (journal already done).
        if path == "/notify/telegram":
            delivered, detail = _send_telegram(telegram_msg)
            if not delivered:
                _write_journal(
                    f"telegram delivery failed: {detail}\n\n{telegram_msg}",
                    "notice",
                )

        self._respond(200, {"delivered": delivered, "detail": detail})

    def log_message(self, format: str, *args) -> None:  # noqa: A002 — match base class
        # route access logs to stderr
        print(
            f"[bridge {datetime.now(timezone.utc).isoformat()}] " + format % args,
            file=sys.stderr,
            flush=True,
        )


def main() -> int:
    host = os.environ.get("EIDOS_ALERT_BRIDGE_HOST", "127.0.0.1")
    port = int(os.environ.get("EIDOS_ALERT_BRIDGE_PORT", "9096"))
    server = ThreadingHTTPServer((host, port), BridgeHandler)
    print(f"[bridge] listening on {host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
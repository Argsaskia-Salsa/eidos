"""Phase 8B — Gateway health-check CLI (scripts/health_check.py).

Port of coupling-architecture ``scripts/test_llm_endpoint.py`` (adapted):
the legacy script probed the upstream OpenRouter endpoint directly from
.env; in eidos the gateway owns provider routing, so the operational check
targets the eidos-gateway service endpoints (``/health``, ``/metrics``) and
optionally the upstream provider (``GET <base>/models``) for legacy parity.

Covers: healthy/unhealthy/connection-error verdicts, exit codes
(0 healthy / 1 unhealthy / 2 config error), upstream env validation,
JSON parsing. HTTP layer is mocked — no network in tests.
"""

from __future__ import annotations

import email.message
import importlib.util
import io
import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = SERVICE_ROOT / "scripts" / "health_check.py"


def _hdrs() -> email.message.Message:
    """Empty HTTP header container for urllib.error.HTTPError (typed)."""
    return email.message.Message()


@pytest.fixture()
def script():
    """Import scripts/health_check.py as a module (scripts/ is not a package)."""
    assert SCRIPT_PATH.exists(), f"health_check.py missing at {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("health_check", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, payload: str, status: int = 200):
        self._payload = payload.encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _ok(payload: dict | str, status: int = 200) -> FakeResponse:
    body = payload if isinstance(payload, str) else json.dumps(payload)
    return FakeResponse(body, status)


# ---------------------------------------------------------------------------
# fetch_json
# ---------------------------------------------------------------------------


def test_fetch_json_parses_body(script):
    with patch("urllib.request.urlopen", return_value=_ok({"status": "ok"})):
        status, data, err = script.fetch_json("http://x/health", timeout=1.0)
    assert status == 200
    assert data == {"status": "ok"}
    assert err is None


def test_fetch_json_non_json_body(script):
    with patch("urllib.request.urlopen", return_value=_ok("metric_a 1\n")):
        status, data, err = script.fetch_json("http://x/metrics", timeout=1.0)
    assert status == 200
    assert data is None  # not JSON → raw body path
    assert err is None


def test_fetch_json_http_error(script):
    exc = urllib.error.HTTPError(
        "http://x/health", 503, "Service Unavailable", _hdrs(), io.BytesIO(b"down")
    )
    with patch("urllib.request.urlopen", side_effect=exc):
        status, data, err = script.fetch_json("http://x/health", timeout=1.0)
    assert status == 503
    assert data is None
    assert err is not None


def test_fetch_json_connection_error(script):
    exc = urllib.error.URLError("connection refused")
    with patch("urllib.request.urlopen", side_effect=exc):
        status, data, err = script.fetch_json("http://x/health", timeout=1.0)
    assert status == 0
    assert err is not None


# ---------------------------------------------------------------------------
# check_gateway
# ---------------------------------------------------------------------------


def test_check_gateway_healthy(script):
    def fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url.endswith("/health"):
            return _ok({"status": "ok", "service": "eidos-gateway"})
        if url.endswith("/metrics"):
            return _ok("gateway_up 1\n")
        raise AssertionError(f"unexpected URL {url}")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        result = script.check_gateway("http://localhost:8768", timeout=1.0)
    assert result["healthy"] is True
    assert result["health_status"] == 200
    assert result["metrics_status"] == 200


def test_check_gateway_unhealthy_health_503(script):
    def fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url.endswith("/health"):
            raise urllib.error.HTTPError(url, 503, "down", _hdrs(), io.BytesIO(b""))
        return _ok("gateway_up 0\n")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        result = script.check_gateway("http://localhost:8768", timeout=1.0)
    assert result["healthy"] is False
    assert result["health_status"] == 503


def test_check_gateway_connection_refused(script):
    exc = urllib.error.URLError("connection refused")
    with patch("urllib.request.urlopen", side_effect=exc):
        result = script.check_gateway("http://localhost:8768", timeout=1.0)
    assert result["healthy"] is False
    assert result["health_status"] == 0
    assert result["error"]


# ---------------------------------------------------------------------------
# check_upstream
# ---------------------------------------------------------------------------


def test_check_upstream_ok(script):
    with patch(
        "urllib.request.urlopen", return_value=_ok({"data": [{"id": "model-x"}]})
    ) as mock_open:
        result = script.check_upstream("https://api.example/v1", "sk-test", timeout=1.0)
    assert result["ok"] is True
    assert result["status"] == 200
    assert "model-x" in json.dumps(result)


def test_check_upstream_bad_key(script):
    exc = urllib.error.HTTPError("https://api.example/v1/models", 401, "Unauthorized",
                                  _hdrs(), io.BytesIO(b""))
    with patch("urllib.request.urlopen", side_effect=exc):
        result = script.check_upstream("https://api.example/v1", "sk-bad", timeout=1.0)
    assert result["ok"] is False
    assert result["status"] == 401


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def test_main_healthy_exit_0(script, capsys):
    with patch("urllib.request.urlopen", return_value=_ok({"status": "ok"})):
        rc = script.main(["--url", "http://localhost:8768"])
    assert rc == 0
    assert "healthy" in capsys.readouterr().out.lower()


def test_main_unhealthy_exit_1(script):
    exc = urllib.error.URLError("refused")
    with patch("urllib.request.urlopen", side_effect=exc):
        rc = script.main(["--url", "http://localhost:8768"])
    assert rc == 1


def test_main_upstream_without_env_exit_2(script, monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    rc = script.main(["--url", "http://localhost:8768", "--upstream"])
    assert rc == 2
    captured = capsys.readouterr()
    assert "OPENROUTER" in captured.out + captured.err


def test_main_upstream_with_env_exit_0(script, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://api.example/v1")
    with patch("urllib.request.urlopen", return_value=_ok({"data": []})):
        rc = script.main(["--url", "http://localhost:8768", "--upstream"])
    assert rc == 0
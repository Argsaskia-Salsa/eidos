import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from eidos_shared.config import DEFAULT_CIRCUIT_BREAKER_CONFIG
from eidos_shared.tracing import current_trace, get_trace_headers
from eidos_shared.types import ApperceptionResult, PreventivePlan, ReconciliationReport
from tenacity import retry, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)


@dataclass
class CircuitBreakerState:
    """Circuit breaker state tracking."""

    failures: int = 0
    last_failure: datetime | None = None
    state: str = "closed"
    opened_at: datetime | None = None


class CircuitBreaker:
    """Circuit breaker for MCP calls."""

    def __init__(
        self,
        failure_threshold: int | None = None,
        recovery_timeout: float | None = None,
        half_open_max_calls: int | None = None,
    ):
        config = DEFAULT_CIRCUIT_BREAKER_CONFIG
        self.failure_threshold = failure_threshold if failure_threshold is not None else config.failure_threshold
        self.recovery_timeout = recovery_timeout if recovery_timeout is not None else config.recovery_timeout
        self.half_open_max_calls = half_open_max_calls if half_open_max_calls is not None else config.half_open_max_calls
        self._state = CircuitBreakerState()
        self._half_open_calls = 0
        self._lock = asyncio.Lock()

    async def call(self, func, *args, **kwargs):
        """Execute function with circuit breaker protection."""
        async with self._lock:
            if not await self._can_execute():
                raise CircuitBreakerOpenError("Circuit breaker is open")

        try:
            result = await func(*args, **kwargs)
            await self._on_success()
            return result
        except Exception:
            await self._on_failure()
            raise

    async def _can_execute(self) -> bool:
        if self._state.state == "closed":
            return True

        if self._state.state == "open":
            if self._state.opened_at:
                elapsed = (datetime.now(UTC) - self._state.opened_at).total_seconds()
                if elapsed >= self.recovery_timeout:
                    self._state.state = "half_open"
                    self._half_open_calls = 0
                    return True
            return False

        if self._state.state == "half_open":
            return self._half_open_calls < self.half_open_max_calls

        return False

    async def _on_success(self) -> None:
        async with self._lock:
            if self._state.state == "half_open":
                self._half_open_calls += 1
                if self._half_open_calls >= self.half_open_max_calls:
                    self._state.state = "closed"
                    self._state.failures = 0
            elif self._state.state == "closed":
                self._state.failures = max(0, self._state.failures - 1)

    async def _on_failure(self) -> None:
        async with self._lock:
            self._state.failures += 1
            self._state.last_failure = datetime.now(UTC)

            if self._state.state == "half_open":
                self._state.state = "open"
                self._state.opened_at = datetime.now(UTC)
            elif self._state.state == "closed" and self._state.failures >= self.failure_threshold:
                self._state.state = "open"
                self._state.opened_at = datetime.now(UTC)

    def get_state(self) -> dict[str, Any]:
        last_failure = self._state.last_failure
        return {
            "state": self._state.state,
            "failures": self._state.failures,
            "last_failure": last_failure.isoformat() if last_failure else None,
        }


class CircuitBreakerOpenError(Exception):
    """Raised when circuit breaker is open."""


class BaseMCPClient:
    """Base MCP client with retry, timeout, and circuit breaker."""

    def __init__(
        self,
        base_url: str,
        timeout: float = 30.0,
        max_retries: int = 3,
        failure_threshold: int | None = None,
        recovery_timeout: float | None = None,
        half_open_max_calls: int | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self._client = httpx.AsyncClient(timeout=timeout)
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=failure_threshold,
            recovery_timeout=recovery_timeout,
            half_open_max_calls=half_open_max_calls,
        )
        self._request_id = 0
        self._session_id: str | None = None
        self._initialized = False

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    async def _ensure_initialized(self) -> None:
        """Perform MCP initialize handshake if not done."""
        if self._initialized:
            return

        payload = {
            "jsonrpc": "2.0",
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "autonomy-core", "version": "0.1.0"}
            },
            "id": self._next_id(),
        }
        resp = await self._client.post(
            f"{self.base_url}/mcp",
            json=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        )
        resp.raise_for_status()

        # Extract session ID from headers
        self._session_id = resp.headers.get("mcp-session-id")

        # Send initialized notification
        init_payload = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        }
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        await self._client.post(f"{self.base_url}/mcp", json=init_payload, headers=headers)

        self._initialized = True

    @retry(
        wait=wait_exponential(multiplier=1, min=1, max=10),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    async def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._circuit_breaker.call(self._do_call_tool, tool_name, arguments)

    async def _do_call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call MCP tool via JSON-RPC."""
        await self._ensure_initialized()

        payload = {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
            "id": self._next_id(),
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        # Phase 8C-4: propagate distributed tracing context via MCP headers
        headers.update(get_trace_headers(current_trace()))

        resp = await self._client.post(
            f"{self.base_url}/mcp",
            json=payload,
            headers=headers,
        )
        if resp.status_code == 404 and self._session_id:
            # The server restarted and dropped our session (Streamable HTTP
            # answers 404 for an unknown Mcp-Session-Id). Re-initialize and
            # retry once inline instead of failing the tick — otherwise the
            # stale session poisons every later call until this service
            # itself restarts.
            logger.info(
                "MCP session stale (HTTP 404 from %s) — re-initializing",
                self.base_url,
            )
            self._initialized = False
            self._session_id = None
            await self._ensure_initialized()
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
            if self._session_id:
                headers["Mcp-Session-Id"] = self._session_id
            headers.update(get_trace_headers(current_trace()))
            resp = await self._client.post(
                f"{self.base_url}/mcp",
                json=payload,
                headers=headers,
            )
        resp.raise_for_status()

        # Handle SSE response
        for line in resp.text.split('\n'):
            if line.startswith('data: '):
                data = json.loads(line[6:])
                if 'result' in data and 'content' in data['result']:
                    content = json.loads(data['result']['content'][0]['text'])
                    return content
                if 'result' in data and 'structuredContent' in data['result']:
                    return data['result']['structuredContent']
                if 'error' in data:
                    raise Exception(f"MCP error: {data['error']}")

        raise Exception(f"Unexpected response format: {resp.text[:200]}")

    async def health_check(self) -> bool:
        try:
            resp = await self._client.get(f"{self.base_url}/health", timeout=5.0)
            return resp.status_code == 200
        except Exception:
            return False

    async def close(self) -> None:
        await self._client.aclose()

    def get_circuit_breaker_state(self) -> dict[str, Any]:
        return self._circuit_breaker.get_state()


class ApperceptionClient(BaseMCPClient):
    """MCP client for Apperception service."""

    def __init__(
        self,
        base_url: str,
        timeout: float = 30.0,
        max_retries: int = 3,
        failure_threshold: int | None = None,
        recovery_timeout: float | None = None,
        half_open_max_calls: int | None = None,
    ):
        super().__init__(
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
            failure_threshold=failure_threshold,
            recovery_timeout=recovery_timeout,
            half_open_max_calls=half_open_max_calls,
        )
        # PRERS metrics cache (updated by refresh_prers_metrics, read by get_prers_metrics)
        self._prers_metrics_cache: dict[str, Any] = {}

    async def apperceive(self, mass: dict[str, Any]) -> ApperceptionResult:
        """Call apperceive tool."""
        response = await self._call_tool("apperceive", {"mass": mass})

        return ApperceptionResult(
            mode=response.get("mode", "normal"),
            coherence=response.get("coherence", 0.5),
            synthesized_mass=response.get("synthesized_mass", {}),
            stress_level=response.get("stress_level", 0.0),
        )

    async def get_apperception_vector(self) -> dict[str, Any]:
        """Read the latest apperception vector (Phase 4.15 / G1 §4 contract).

        RPC read of the apperception service's Kantian-synthesis output. The
        service returns ``{"status": "ok", ...vector}`` when a vector exists
        and ``{"status": "unavailable"}`` before the first synthesis. Raises
        on transport failure — callers (Phase4TickLoop PERCEIVE) apply the
        stale-vector fallback per G1 §4.
        """
        return await self._call_tool("get_apperception_vector", {})

    async def refresh_prers_metrics(self) -> dict[str, Any]:
        """Fetch and cache PRERS metrics from the apperception service (t_42ee6cb3, P0).

        Updates internal cache and returns the fetched metrics.
        Returns empty dict on failure (fail-soft).
        """
        try:
            metrics = await self._call_tool("prers_metrics", {})
            self._prers_metrics_cache = metrics
            return metrics
        except Exception:
            self._prers_metrics_cache = {}
            return {}

    async def prers_metrics(self) -> dict[str, Any]:
        """Alias for refresh_prers_metrics for callers expecting this name.

        Fetches and caches PRERS metrics from the apperception service.
        Returns empty dict on failure (fail-soft).
        """
        return await self.refresh_prers_metrics()

    def get_prers_metrics(self) -> dict[str, Any]:
        """Return cached PRERS metrics (sync accessor for producer functions).

        Returns empty dict if cache is empty or refresh hasn't been called.
        """
        return dict(self._prers_metrics_cache)


class PredictLearnClient(BaseMCPClient):
    """MCP client for Predict-Learn service."""

    async def predict(
        self, candidates: list[dict[str, Any]], system_state: dict[str, Any]
    ) -> list[PreventivePlan]:
        """Call predict tool for preventive branching."""
        response = await self._call_tool("predict", {
            "candidates": candidates,
            "system_state": system_state,
        })

        plans = []
        for p in response.get("plans", []):
            plans.append(PreventivePlan(
                action=p.get("action", {}),
                predicted_state=p.get("predicted_state", {}),
                acceptor_score=p.get("acceptor_score", {}),
                confidence=p.get("confidence", 0.0),
            ))
        return plans

    async def learn(self, prediction: dict[str, Any], actual: dict[str, Any]) -> dict[str, Any]:
        """Call learn tool for learning step."""
        response = await self._call_tool("learn", {
            "prediction": prediction,
            "actual": actual,
        })
        return response

    async def model_status(self) -> dict[str, Any]:
        """Get model status."""
        response = await self._call_tool("model_status", {})
        return response

    async def continual_step(
        self, stress_level: float, prediction_errors: dict[str, float]
    ) -> dict[str, Any]:
        """Run the continual coupling-formation step (Phase 4.8/4.15 LEARN).

        Delegates to the predict-learn service's ``continual_step`` tool
        (ContinualLearning, reservoir replay over Hindsight transitions).
        """
        return await self._call_tool("continual_step", {
            "stress_level": stress_level,
            "prediction_errors": prediction_errors,
        })


class ReflexdClient(BaseMCPClient):
    """MCP client for Reflexd service (T2→T1 bridge)."""

    async def execute_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute a T1 tool via reflexd."""
        return await self._call_tool(tool_name, arguments)

    async def move_head(self, angles: dict[str, float]) -> dict[str, Any]:
        """Move head using new EffectGateway tool (angles in radians: yaw, pitch, roll)."""
        return await self.execute_tool("move_head_angles", {"angles": angles})

    async def set_face(self, avatar: str, intensity: float = 1.0) -> dict[str, Any]:
        """Set face avatar using new EffectGateway tool."""
        return await self.execute_tool("set_face", {"avatar": avatar, "intensity": intensity})

    async def set_led(self, pattern: str, color: str | None = None, duration: float = 0.0) -> dict[str, Any]:
        """Set LED pattern using new EffectGateway tool."""
        args = {"pattern": pattern, "color": color or "white", "duration": duration}
        return await self.execute_tool("set_led_pattern", args)

    async def speak(self, text: str, voice: str = "default") -> dict[str, Any]:
        """Speak text using new EffectGateway tool."""
        return await self.execute_tool("speak", {"text": text, "voice": voice})

    async def get_robot_state(self) -> dict[str, Any]:
        """Get robot state using new EffectGateway tool."""
        return await self.execute_tool("get_robot_state", {})


class TemporalStoreClient(BaseMCPClient):
    """MCP client for Temporal Store service."""

    async def store_fact(
        self,
        content: str,
        tags: list[str] | None = None,
        source: str = "autonomy",
        occurred_at: str | None = None,
    ) -> dict[str, Any]:
        """Store a temporal fact."""
        return await self._call_tool("store_fact", {
            "content": content,
            "tags": tags,
            "source": source,
            "occurred_at": occurred_at,
        })

    async def query_facts(
        self,
        query: str,
        limit: int = 10,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Query temporal facts."""
        return await self._call_tool("query_facts", {
            "query": query,
            "limit": limit,
            "tags": tags,
        })

    async def reconcile(self) -> ReconciliationReport:
        """Run reconciliation."""
        response = await self._call_tool("reconcile", {})
        return ReconciliationReport(
            matched=response.get("matched", 0),
            unmatched=response.get("unmatched", 0),
            errors=response.get("errors", []),
        )

    # ------------------------------------------------------------------
    # Phase 8C-2 — Stress History Persistence
    # ------------------------------------------------------------------

    async def store_stress_row(
        self,
        tick_id: int,
        timestamp: float,
        A_W: float,
        A_O: float,
        A_A: float,
        voice_attribution_json: str,
    ) -> dict[str, Any]:
        """Persist one per-tick stress_history row via the temporal store."""
        return await self._call_tool("store_stress", {
            "tick_id": int(tick_id),
            "timestamp": float(timestamp),
            "A_W": float(A_W),
            "A_O": float(A_O),
            "A_A": float(A_A),
            "voice_attribution_json": str(voice_attribution_json),
        })

    async def query_stress_trend(self, hours: int = 24) -> dict[str, Any]:
        """Query stress_history trend rows for the last ``hours``."""
        return await self._call_tool("query_stress_trend", {"hours": int(hours)})

    async def prune_stress_history(self, retention_days: int = 30) -> dict[str, Any]:
        """Prune stress_history rows older than ``retention_days``."""
        return await self._call_tool("prune_stress_history", {"retention_days": int(retention_days)})


class CuriosityClient(BaseMCPClient):
    """MCP client for Curiosity service."""

    async def tick(
        self,
        system_state: dict[str, Any],
        world_model_data: dict[str, Any] | None = None,
        relational_data: dict[str, Any] | None = None,
        competence_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run curiosity cycle tick."""
        payload = {
            "system_state": system_state,
            "world_model_data": world_model_data or {},
            "relational_data": relational_data or {},
            "competence_data": competence_data or {},
        }
        return await self._call_tool("curiosity_tick", payload)

    async def get_drive(self) -> dict[str, Any]:
        """Get current curiosity drive state."""
        return await self._call_tool("curiosity_get_drive", {})

    async def generate_goals(self, max_goals: int = 3) -> dict[str, Any]:
        """Generate exploration goals."""
        return await self._call_tool("curiosity_generate_goals", {"max_goals": max_goals})

    async def prers_metrics(self) -> dict[str, Any]:
        """Fetch PRERS metrics from the apperception service (t_42ee6cb3, P0).

        Returns dict with keys:
        - "object_stability": {"object_count": float, "stability": float}
        - "precision_recall": {"precision": float, "recall": float}

        Returns empty dict on failure (fail-soft).
        """
        try:
            return await self._call_tool("get_prers_metrics", {})
        except Exception:
            return {}


class IdentityClient(BaseMCPClient):
    """MCP client for Identity service (SOULManager PRERS metrics)."""

    async def prers_metrics(self) -> dict[str, Any]:
        """Fetch PRERS metrics from the identity service (PRER11_01 self_model_coherence).

        Returns dict with keys:
        - "self_model_coherence": float

        Returns empty dict on failure (fail-soft).
        """
        try:
            return await self._call_tool("prers_metrics", {})
        except Exception:
            return {}

    async def get_identity(self) -> dict[str, Any]:
        """Get current SOUL.md evolution_vector + identity_anchors."""
        try:
            return await self._call_tool("get_identity", {})
        except Exception:
            return {}

    async def run_dream_cycle(self) -> dict[str, Any]:
        """Execute full nightly dream cycle."""
        try:
            return await self._call_tool("run_dream_cycle", {})
        except Exception:
            return {}

    async def deliberate(self, directions: list[str], context: dict[str, Any]) -> dict[str, Any]:
        """Manual bicameral deliberation on specific directions."""
        try:
            return await self._call_tool("deliberate", {"directions": directions, "context": context})
        except Exception:
            return {}

    async def health_check(self) -> bool:
        """Health check endpoint."""
        try:
            result = await self._call_tool("health_check", {})
            return result.get("status") == "healthy"
        except Exception:
            return False

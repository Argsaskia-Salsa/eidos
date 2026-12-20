import asyncio
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

import aiohttp
from eidos_shared.config import DEFAULT_CIRCUIT_BREAKER_CONFIG
from eidos_shared.mcp import (
    LLM_CIRCUIT_BREAKER,
    LLM_LATENCY,
    LLM_PROVIDER_HEALTH,
    LLM_REQUESTS,
)

from .config import GatewayConfig

logger = logging.getLogger(__name__)


class CircuitState(Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


# LB-03: circuit-breaker state -> eidos_llm_circuit_breaker_state gauge values
# (0=closed, 1=open, 2=half-open — matches the gauge docstring contract).
_BREAKER_GAUGE_STATE = {"closed": 0.0, "open": 1.0, "half_open": 2.0}


class LLMError(Exception):
    pass


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int | None = None,
        recovery_timeout: float | None = None,
        expected_exception: type[Exception] = LLMError,
    ):
        config = DEFAULT_CIRCUIT_BREAKER_CONFIG
        self.failure_threshold = failure_threshold if failure_threshold is not None else config.failure_threshold
        self.recovery_timeout = recovery_timeout if recovery_timeout is not None else config.recovery_timeout
        self.expected_exception = expected_exception
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_failure_time: float | None = None
        self._lock = asyncio.Lock()

    @property
    def state(self) -> CircuitState:
        return self._state

    def is_open(self) -> bool:
        if self._state == CircuitState.OPEN:
            if (
                self._last_failure_time
                and time.time() - self._last_failure_time >= self.recovery_timeout
            ):
                return False
            return True
        return False

    async def try_transition_to_half_open(self) -> None:
        """Attempt to transition from OPEN to HALF_OPEN if recovery timeout has passed."""
        async with self._lock:
            if (
                self._state == CircuitState.OPEN
                and self._last_failure_time
                and time.time() - self._last_failure_time >= self.recovery_timeout
            ):
                logger.info("Circuit breaker transitioning to HALF_OPEN")
                self._state = CircuitState.HALF_OPEN

    async def record_success(self) -> None:
        async with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                logger.info("Circuit breaker transitioning to CLOSED after successful probe")
                self._state = CircuitState.CLOSED
                self._failure_count = 0
            elif self._state == CircuitState.CLOSED:
                self._failure_count = 0

    async def record_failure(self) -> None:
        async with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.time()

            if self._state == CircuitState.HALF_OPEN:
                logger.warning(
                    "Circuit breaker transitioning to OPEN after HALF_OPEN probe failure"
                )
                self._state = CircuitState.OPEN
            elif (
                self._state == CircuitState.CLOSED
                and self._failure_count >= self.failure_threshold
            ):
                logger.warning(
                    "Circuit breaker transitioning to OPEN after %d failures",
                    self._failure_count,
                )
                self._state = CircuitState.OPEN


@dataclass
class ActionResult:
    success: bool
    content: str | None = None
    error: str | None = None
    provider_used: str | None = None


class LLMProvider:
    def __init__(self, name: str, api_url: str, api_key: str = "", timeout: float = 30.0):
        self.name = name
        self.api_url = api_url
        self.api_key = api_key
        self.timeout = timeout
        self.session: aiohttp.ClientSession | None = None

    async def connect(self) -> None:
        if self.session is None:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout))

    async def close(self) -> None:
        if self.session:
            await self.session.close()
            self.session = None

    async def call(self, prompt: str, temperature: float = 0.3, max_tokens: int = 2048) -> str:
        raise NotImplementedError


class OpenRouterProvider(LLMProvider):
    def __init__(self, name: str, api_url: str, api_key: str = "", timeout: float = 30.0, model: str = "anthropic/claude-3.5-sonnet"):
        super().__init__(name, api_url, api_key, timeout)
        self.model = model

    async def call(self, prompt: str, temperature: float = 0.3, max_tokens: int = 2048) -> str:
        if not self.session:
            await self.connect()
        assert self.session is not None

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        url = f"{self.api_url}/chat/completions"
        async with self.session.post(url, json=payload, headers=headers) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise LLMError(f"OpenRouter API error {resp.status}: {text}")
            data: dict[str, Any] = await resp.json()
            content = data["choices"][0]["message"]["content"]
            return str(content)


class LocalLLMProvider(LLMProvider):
    async def call(self, prompt: str, temperature: float = 0.3, max_tokens: int = 2048) -> str:
        if not self.session:
            await self.connect()
        assert self.session is not None

        payload = {
            "model": "llama3.1",
            "prompt": prompt,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }

        url = f"{self.api_url}/api/generate"
        async with self.session.post(url, json=payload) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise LLMError(f"Local LLM API error {resp.status}: {text}")
            data: dict[str, Any] = await resp.json()
            response = data.get("response", "")
            return str(response)


class StrataProvider(OpenRouterProvider):
    """Strata provider - OpenAI-compatible endpoint for vision models."""


class LLMGateway:
    def __init__(self, config: GatewayConfig):
        self.config = config
        self._action_routing = config.get_action_routing()
        self.providers: dict[str, LLMProvider] = {}
        self.circuit_breakers: dict[str, CircuitBreaker] = {}
        self._initialized = False

    async def initialize(self) -> None:
        # Initialize OpenRouter provider
        if self.config.openrouter_api_key:
            self.providers["openrouter"] = OpenRouterProvider(
                name="openrouter",
                api_url=self.config.openrouter_base_url,
                api_key=self.config.openrouter_api_key,
                timeout=self.config.request_timeout,
                model=self.config.openrouter_model,
            )
            self.circuit_breakers["openrouter"] = CircuitBreaker(
                failure_threshold=self.config.circuit_breaker_failure_threshold,
                recovery_timeout=self.config.circuit_breaker_recovery_timeout,
            )

        # Initialize LiteLLM provider (OpenAI-compatible)
        if self.config.litellm_api_key:
            self.providers["litellm"] = OpenRouterProvider(
                name="litellm",
                api_url=self.config.litellm_base_url,
                api_key=self.config.litellm_api_key,
                timeout=self.config.request_timeout,
                model=self.config.litellm_model,
            )
            self.circuit_breakers["litellm"] = CircuitBreaker(
                failure_threshold=self.config.circuit_breaker_failure_threshold,
                recovery_timeout=self.config.circuit_breaker_recovery_timeout,
            )

        # Initialize Strata provider (OpenAI-compatible, for vision models)
        if self.config.strata_api_key:
            self.providers["strata"] = StrataProvider(
                name="strata",
                api_url=self.config.strata_base_url,
                api_key=self.config.strata_api_key,
                timeout=self.config.request_timeout,
                model=self.config.strata_model,
            )
            self.circuit_breakers["strata"] = CircuitBreaker(
                failure_threshold=self.config.circuit_breaker_failure_threshold,
                recovery_timeout=self.config.circuit_breaker_recovery_timeout,
            )

        # Initialize Local LLM provider (Ollama)
        self.providers["local"] = LocalLLMProvider(
            name="local",
            api_url=self.config.local_llm_url,
            timeout=self.config.request_timeout,
        )
        self.circuit_breakers["local"] = CircuitBreaker(
            failure_threshold=self.config.circuit_breaker_failure_threshold,
            recovery_timeout=self.config.circuit_breaker_recovery_timeout,
        )

        # Connect all providers
        for provider in self.providers.values():
            await provider.connect()

        self._initialized = True

    async def close(self) -> None:
        for provider in self.providers.values():
            await provider.close()
        self._initialized = False

    def _select_provider(self, action_type: str) -> str:
        # Use config default_provider as fallback
        fallback = getattr(self.config, "default_provider", "openrouter")
        return self._action_routing.get(action_type, fallback)

    def _build_system_prompt(self, state: dict[str, Any]) -> str:
        parts = [
            "You are an autonomous cognitive agent.",
            f"Current valence: {state.get('valence', 0):.2f}",
            f"Current arousal: {state.get('arousal', 0):.2f}",
            f"Current clarity: {state.get('clarity', 0):.2f}",
            f"Stress level: {state.get('stress_level', 0):.2f}",
            f"Leading motive: {state.get('leading_motive', 'none')}",
        ]
        return "\n".join(parts)

    async def execute_action(self, action: dict[str, Any], state: dict[str, Any]) -> ActionResult:
        action_type = action.get("action_type", "reasoning")
        prompt = action.get("prompt", "")

        provider_name = self._select_provider(action_type)

        await self.circuit_breakers[provider_name].try_transition_to_half_open()

        if self.circuit_breakers[provider_name].is_open():
            logger.warning("Circuit breaker open for %s, falling back to litellm", provider_name)
            provider_name = "litellm"
            if self.circuit_breakers["litellm"].is_open():
                # LB-03: shed load is visible even when no provider was called.
                LLM_REQUESTS.labels(provider="none", action_type=action_type, status="error").inc()
                return ActionResult(
                    success=False,
                    error="All providers unavailable (circuit breakers open)",
                    provider_used="none",
                )

        provider = self.providers[provider_name]
        breaker = self.circuit_breakers[provider_name]

        system_prompt = self._build_system_prompt(state)
        full_prompt = f"{system_prompt}\n\nTask: {prompt}"

        call_started = time.monotonic()
        try:
            content = await provider.call(
                full_prompt,
                temperature=self.config.default_temperature,
                max_tokens=self.config.default_max_tokens,
            )
            await breaker.record_success()
            # LB-03: live LLM metrics (request counter, latency histogram,
            # provider health, circuit-breaker state) on the shared registry.
            LLM_REQUESTS.labels(
                provider=provider_name, action_type=action_type, status="success"
            ).inc()
            LLM_LATENCY.labels(provider=provider_name, action_type=action_type).observe(
                time.monotonic() - call_started
            )
            LLM_PROVIDER_HEALTH.labels(provider=provider_name).set(1)
            self._record_breaker_state(provider_name)
            return ActionResult(success=True, content=content, provider_used=provider_name)
        except LLMError as e:
            await breaker.record_failure()
            LLM_REQUESTS.labels(
                provider=provider_name, action_type=action_type, status="error"
            ).inc()
            LLM_LATENCY.labels(provider=provider_name, action_type=action_type).observe(
                time.monotonic() - call_started
            )
            LLM_PROVIDER_HEALTH.labels(provider=provider_name).set(0)
            self._record_breaker_state(provider_name)
            if provider_name != "litellm":
                logger.warning("Provider %s failed, trying litellm fallback: %s", provider_name, e)
                fallback_provider = self.providers["litellm"]
                fallback_breaker = self.circuit_breakers["litellm"]
                fallback_started = time.monotonic()
                try:
                    content = await fallback_provider.call(
                        full_prompt,
                        temperature=self.config.default_temperature,
                        max_tokens=self.config.default_max_tokens,
                    )
                    await fallback_breaker.record_success()
                    LLM_REQUESTS.labels(
                        provider="litellm", action_type=action_type, status="success"
                    ).inc()
                    LLM_LATENCY.labels(provider="litellm", action_type=action_type).observe(
                        time.monotonic() - fallback_started
                    )
                    LLM_PROVIDER_HEALTH.labels(provider="litellm").set(1)
                    self._record_breaker_state("litellm")
                    return ActionResult(success=True, content=content, provider_used="litellm")
                except LLMError as e2:
                    await fallback_breaker.record_failure()
                    LLM_REQUESTS.labels(
                        provider="litellm", action_type=action_type, status="error"
                    ).inc()
                    LLM_LATENCY.labels(provider="litellm", action_type=action_type).observe(
                        time.monotonic() - fallback_started
                    )
                    LLM_PROVIDER_HEALTH.labels(provider="litellm").set(0)
                    self._record_breaker_state("litellm")
                    # 8C-3: Local LLM fallback when all cloud providers fail
                    if self.config.local_llm_enabled and not self.circuit_breakers["local"].is_open():
                        logger.warning("Litellm failed, trying local LLM fallback: %s", e2)
                        local_started = time.monotonic()
                        try:
                            content = await self.providers["local"].call(
                                full_prompt,
                                temperature=self.config.default_temperature,
                                max_tokens=self.config.default_max_tokens,
                            )
                            await self.circuit_breakers["local"].record_success()
                            LLM_REQUESTS.labels(
                                provider="local", action_type=action_type, status="success"
                            ).inc()
                            LLM_LATENCY.labels(provider="local", action_type=action_type).observe(
                                time.monotonic() - local_started
                            )
                            LLM_PROVIDER_HEALTH.labels(provider="local").set(1)
                            self._record_breaker_state("local")
                            return ActionResult(success=True, content=content, provider_used="local")
                        except LLMError as e3:
                            await self.circuit_breakers["local"].record_failure()
                            LLM_REQUESTS.labels(
                                provider="local", action_type=action_type, status="error"
                            ).inc()
                            LLM_LATENCY.labels(provider="local", action_type=action_type).observe(
                                time.monotonic() - local_started
                            )
                            LLM_PROVIDER_HEALTH.labels(provider="local").set(0)
                            self._record_breaker_state("local")
                            return ActionResult(
                                success=False,
                                error=f"All providers unavailable (last error: {e3})",
                                provider_used="none",
                            )
                    return ActionResult(success=False, error=str(e2), provider_used="litellm")
            return ActionResult(success=False, error=str(e), provider_used=provider_name)

    def _record_breaker_state(self, provider_name: str) -> None:
        """Mirror a provider's circuit-breaker state onto the gauge (fail-soft)."""
        try:
            breaker = self.circuit_breakers.get(provider_name)
            if breaker is not None:
                LLM_CIRCUIT_BREAKER.labels(provider=provider_name).set(
                    _BREAKER_GAUGE_STATE.get(breaker.state.value, 0.0)
                )
        except Exception:  # metrics must never break routing
            pass

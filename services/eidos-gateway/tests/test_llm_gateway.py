import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from gateway.llm_gateway import (
    CircuitBreaker,
    CircuitState,
    LLMError,
    LLMGateway,
    LocalLLMProvider,
    OpenRouterProvider,
)


class MockAsyncCM:
    def __init__(self, return_value):
        self._return_value = return_value

    async def __aenter__(self):
        return self._return_value

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return None


class TestCircuitBreaker:
    @pytest.fixture
    def circuit_breaker(self):
        return CircuitBreaker(failure_threshold=3, recovery_timeout=1)

    def test_initial_state_closed(self, circuit_breaker):
        assert circuit_breaker.state == CircuitState.CLOSED

    @pytest.mark.asyncio
    async def test_record_success_in_closed_state(self, circuit_breaker):
        await circuit_breaker.record_success()
        assert circuit_breaker.state == CircuitState.CLOSED
        assert circuit_breaker._failure_count == 0

    @pytest.mark.asyncio
    async def test_failure_count_increments_on_failure(self, circuit_breaker):
        await circuit_breaker.record_failure()
        assert circuit_breaker._failure_count == 1

    @pytest.mark.asyncio
    async def test_opens_after_failure_threshold(self, circuit_breaker):
        for _ in range(3):
            await circuit_breaker.record_failure()
        assert circuit_breaker.state == CircuitState.OPEN

    @pytest.mark.asyncio
    async def test_is_open_returns_true_when_open(self, circuit_breaker):
        for _ in range(3):
            await circuit_breaker.record_failure()
        assert circuit_breaker.is_open() is True

    @pytest.mark.asyncio
    async def test_transitions_to_half_open_after_recovery_timeout(self, circuit_breaker):
        for _ in range(3):
            await circuit_breaker.record_failure()
        assert circuit_breaker.state == CircuitState.OPEN

        await asyncio.sleep(1.1)

        await circuit_breaker.try_transition_to_half_open()
        assert circuit_breaker.state == CircuitState.HALF_OPEN

        await circuit_breaker.record_success()
        assert circuit_breaker.state == CircuitState.CLOSED

    @pytest.mark.asyncio
    async def test_half_open_failure_reopens_circuit(self, circuit_breaker):
        for _ in range(3):
            await circuit_breaker.record_failure()

        await asyncio.sleep(1.1)

        await circuit_breaker.record_failure()
        assert circuit_breaker.state == CircuitState.OPEN


class TestLLMGatewayRouting:
    @pytest.fixture
    def config(self):
        from gateway.config import GatewayConfig
        return GatewayConfig(
            openrouter_api_key="test-key",
            local_llm_url="http://localhost:11434",
        )

    @pytest.fixture
    def gateway(self, config):
        return LLMGateway(config)

    def test_action_routing_mapping(self, gateway):
        # ACTION_ROUTING is now instance attribute _action_routing from config.
        # Pins the INTENDED routing map (gateway/config.py default). Synced
        # 2026-12-17: creative -> strata (was openrouter before the provider
        # migration; audit §3.2 flagged the stale pin).
        assert gateway._action_routing["reasoning"] == "openrouter"
        assert gateway._action_routing["coding"] == "openrouter"
        assert gateway._action_routing["analysis"] == "openrouter"
        assert gateway._action_routing["planning"] == "openrouter"
        assert gateway._action_routing["creative"] == "strata"
        assert gateway._action_routing["simple"] == "litellm"
        assert gateway._action_routing["litellm"] == "litellm"

    def test_select_provider_for_known_actions(self, gateway):
        assert gateway._select_provider("reasoning") == "openrouter"
        assert gateway._select_provider("coding") == "openrouter"
        assert gateway._select_provider("simple") == "litellm"
        assert gateway._select_provider("litellm") == "litellm"

    def test_select_provider_defaults_to_openrouter(self, gateway):
        # Default provider is now litellm (from config)
        assert gateway._select_provider("unknown_action") == "litellm"


class TestOpenRouterProvider:
    @pytest.fixture
    def provider(self):
        return OpenRouterProvider(name="openrouter", api_url="https://api.test", api_key="test-key")

    @pytest.mark.asyncio
    async def test_call_success(self, provider):
        mock_session = MagicMock()
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(
            return_value={"choices": [{"message": {"content": "test response"}}]}
        )
        mock_session.post.return_value = MockAsyncCM(mock_resp)
        provider.session = mock_session

        result = await provider.call("test prompt")
        assert result == "test response"

    @pytest.mark.asyncio
    async def test_call_raises_on_error(self, provider):
        mock_session = MagicMock()
        mock_resp = AsyncMock()
        mock_resp.status = 500
        mock_resp.text = AsyncMock(return_value="Internal Server Error")
        mock_session.post.return_value = MockAsyncCM(mock_resp)
        provider.session = mock_session

        with pytest.raises(LLMError):
            await provider.call("test prompt")


class TestLocalLLMProvider:
    @pytest.fixture
    def provider(self):
        return LocalLLMProvider(name="local", api_url="http://localhost:11434")

    @pytest.mark.asyncio
    async def test_call_success(self, provider):
        mock_session = MagicMock()
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value={"response": "local response"})
        mock_session.post.return_value = MockAsyncCM(mock_resp)
        provider.session = mock_session

        result = await provider.call("test prompt")
        assert result == "local response"

    @pytest.mark.asyncio
    async def test_call_raises_on_error(self, provider):
        mock_session = MagicMock()
        mock_resp = AsyncMock()
        mock_resp.status = 500
        mock_resp.text = AsyncMock(return_value="Internal Server Error")
        mock_session.post.return_value = MockAsyncCM(mock_resp)
        provider.session = mock_session

        with pytest.raises(LLMError):
            await provider.call("test prompt")


class TestLLMGatewayExecuteAction:
    @pytest.fixture
    def config(self):
        from gateway.config import GatewayConfig
        return GatewayConfig(
            openrouter_api_key="test-key",
            litellm_api_key="test-litellm-key",
            local_llm_url="http://localhost:11434",
        )

    @pytest.fixture
    def gateway(self, config):
        gw = LLMGateway(config)
        return gw

    @pytest.mark.asyncio
    async def test_execute_action_success_openrouter(self, gateway):
        gateway.providers = {
            "openrouter": AsyncMock(),
            "litellm": AsyncMock(),
            "local": AsyncMock(),
        }
        gateway.circuit_breakers = {
            "openrouter": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
            "litellm": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
            "local": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
        }
        gateway.providers["openrouter"].call = AsyncMock(return_value="success response")

        action = {"action_type": "reasoning", "prompt": "test prompt"}
        state = {
            "valence": 0.5,
            "arousal": 0.3,
            "clarity": 0.8,
            "stress_level": 0.1,
            "leading_motive": "test",
        }

        result = await gateway.execute_action(action, state)

        assert result.success is True
        assert result.content == "success response"
        assert result.provider_used == "openrouter"

    @pytest.mark.asyncio
    async def test_execute_action_fallback_to_litellm(self, gateway):
        gateway.providers = {
            "openrouter": AsyncMock(),
            "litellm": AsyncMock(),
            "local": AsyncMock(),
        }
        gateway.circuit_breakers = {
            "openrouter": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
            "litellm": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
            "local": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
        }
        gateway.providers["openrouter"].call = AsyncMock(side_effect=LLMError("API error"))
        gateway.providers["litellm"].call = AsyncMock(return_value="litellm fallback response")

        action = {"action_type": "reasoning", "prompt": "test prompt"}
        state = {
            "valence": 0.5,
            "arousal": 0.3,
            "clarity": 0.8,
            "stress_level": 0.1,
            "leading_motive": "test",
        }

        result = await gateway.execute_action(action, state)

        assert result.success is True
        assert result.content == "litellm fallback response"
        assert result.provider_used == "litellm"

    @pytest.mark.asyncio
    async def test_execute_action_circuit_breaker_open_fallback(self, gateway):
        gateway.providers = {
            "openrouter": AsyncMock(),
            "litellm": AsyncMock(),
            "local": AsyncMock(),
        }
        gateway.circuit_breakers = {
            "openrouter": CircuitBreaker(failure_threshold=1, recovery_timeout=60),
            "litellm": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
            "local": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
        }

        for _ in range(1):
            await gateway.circuit_breakers["openrouter"].record_failure()

        gateway.providers["litellm"].call = AsyncMock(return_value="litellm response")

        action = {"action_type": "reasoning", "prompt": "test prompt"}
        state = {
            "valence": 0.5,
            "arousal": 0.3,
            "clarity": 0.8,
            "stress_level": 0.1,
            "leading_motive": "test",
        }

        result = await gateway.execute_action(action, state)

        assert result.success is True
        assert result.provider_used == "litellm"

    @pytest.mark.asyncio
    async def test_execute_action_all_providers_fail(self, gateway):
        gateway.providers = {
            "openrouter": AsyncMock(),
            "litellm": AsyncMock(),
            "local": AsyncMock(),
        }
        gateway.circuit_breakers = {
            "openrouter": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
            "litellm": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
            "local": CircuitBreaker(failure_threshold=5, recovery_timeout=60),
        }
        gateway.providers["openrouter"].call = AsyncMock(side_effect=LLMError("API error"))
        gateway.providers["litellm"].call = AsyncMock(side_effect=LLMError("Litellm error"))

        action = {"action_type": "reasoning", "prompt": "test prompt"}
        state = {
            "valence": 0.5,
            "arousal": 0.3,
            "clarity": 0.8,
            "stress_level": 0.1,
            "leading_motive": "test",
        }

        result = await gateway.execute_action(action, state)

        assert result.success is False
        assert "Litellm error" in result.error

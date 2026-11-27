from unittest.mock import AsyncMock

import pytest

from gateway.config import GatewayConfig
from gateway.llm_gateway import LLMGateway


class TestGatewayIntegration:
    @pytest.fixture
    def config(self):
        return GatewayConfig(
            openrouter_api_key="test-key",
            local_llm_url="http://localhost:11434",
        )

    @pytest.mark.asyncio
    async def test_gateway_initialization(self, config):
        gateway = LLMGateway(config)
        await gateway.initialize()

        assert "openrouter" in gateway.providers
        assert "local" in gateway.providers
        assert "openrouter" in gateway.circuit_breakers
        assert "local" in gateway.circuit_breakers

        await gateway.close()

    @pytest.mark.asyncio
    async def test_full_execute_action_flow(self, config):
        gateway = LLMGateway(config)
        await gateway.initialize()

        gateway.providers["openrouter"].call = AsyncMock(return_value="integration test response")
        gateway.providers["local"].call = AsyncMock(return_value="local response")

        action = {"action_type": "reasoning", "prompt": "What is the meaning of life?"}
        state = {
            "valence": 0.2,
            "arousal": 0.5,
            "clarity": 0.7,
            "stress_level": 0.3,
            "leading_motive": "philosophical_inquiry",
        }

        result = await gateway.execute_action(action, state)

        assert result.success is True
        assert result.content == "integration test response"
        assert result.provider_used == "openrouter"

        await gateway.close()

    @pytest.mark.asyncio
    async def test_circuit_breaker_metrics_available(self, config):
        gateway = LLMGateway(config)
        await gateway.initialize()

        assert hasattr(gateway.circuit_breakers["openrouter"], "state")
        assert hasattr(gateway.circuit_breakers["openrouter"], "_failure_count")
        assert hasattr(gateway.circuit_breakers["local"], "state")

        await gateway.close()

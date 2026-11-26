"""Unit tests for HindsightClient."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from predict_learn.config import PredictLearnConfig
from predict_learn.hindsight_client import CircuitBreaker, HindsightClient, Memory, Transition


class TestCircuitBreaker:
    """Tests for CircuitBreaker."""

    def test_initially_closed(self) -> None:
        """Test circuit breaker starts closed."""
        cb = CircuitBreaker(failure_threshold=3)
        assert cb.state == "closed"
        assert cb.can_execute() is True

    def test_opens_after_threshold(self) -> None:
        """Test circuit breaker opens after failure threshold."""
        cb = CircuitBreaker(failure_threshold=3)

        cb.record_failure()
        assert cb.state == "closed"
        assert cb.can_execute() is True

        cb.record_failure()
        assert cb.state == "closed"

        cb.record_failure()
        assert cb.state == "open"
        assert cb.can_execute() is False

    def test_success_resets_failures(self) -> None:
        """Test success resets failure count."""
        cb = CircuitBreaker(failure_threshold=3)

        cb.record_failure()
        cb.record_failure()
        cb.record_success()

        assert cb.failure_count == 0
        assert cb.state == "closed"

    def test_half_open_after_timeout(self) -> None:
        """Test circuit breaker enters half-open after recovery timeout."""
        import time

        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=0.01)

        cb.record_failure()
        cb.record_failure()
        assert cb.state == "open"

        time.sleep(0.02)
        assert cb.can_execute() is True
        assert cb.state == "half-open"


class TestHindsightClient:
    """Tests for HindsightClient."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            hindsight_url="http://localhost:8888",
            hindsight_bank="hermes",
        )

    @pytest.fixture
    def client(self, config: PredictLearnConfig) -> HindsightClient:
        return HindsightClient(config=config)

    @pytest.mark.asyncio
    async def test_recall_success(
        self,
        client: HindsightClient,
    ) -> None:
        """Test successful recall."""
        mock_response = {
            "results": [
                {
                    "id": "mem1",
                    "content": "test memory",
                    "score": 0.9,
                    "tags": ["test"],
                    "metadata": {"key": "value"},
                }
            ]
        }

        with patch.object(client, "_get_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=MagicMock(
                status_code=200,
                json=MagicMock(return_value=mock_response),
                raise_for_status=MagicMock(),
            ))
            mock_get_client.return_value = mock_client

            memories = await client.recall("test query", budget="mid", top_k=5)

            assert len(memories) == 1
            assert isinstance(memories[0], Memory)
            assert memories[0].id == "mem1"
            assert memories[0].content == "test memory"
            assert memories[0].score == 0.9

    @pytest.mark.asyncio
    async def test_recall_circuit_breaker_open(
        self,
        client: HindsightClient,
    ) -> None:
        """Test recall returns empty when circuit breaker open."""
        # Force circuit breaker open
        client.circuit_breaker.failure_count = 10
        client.circuit_breaker.state = "open"

        memories = await client.recall("test query")
        assert memories == []

    @pytest.mark.asyncio
    async def test_retain_success(
        self,
        client: HindsightClient,
    ) -> None:
        """Test successful retain."""
        with patch.object(client, "_get_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=MagicMock(
                status_code=200,
                raise_for_status=MagicMock(),
            ))
            mock_get_client.return_value = mock_client

            result = await client.retain("test content", context="test", tags=["tag1"])

            assert result is True
            mock_client.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_retain_circuit_breaker_open(
        self,
        client: HindsightClient,
    ) -> None:
        """Test retain returns False when circuit breaker open."""
        client.circuit_breaker.failure_count = 10
        client.circuit_breaker.state = "open"

        result = await client.retain("test content")
        assert result is False

    @pytest.mark.asyncio
    async def test_replay_transitions(
        self,
        client: HindsightClient,
    ) -> None:
        """Test replay_transitions."""
        mock_response = {
            "results": [
                {
                    "content": "transition",
                    "metadata": {
                        "features": [0.1] * 50,
                        "target": [0.2, 0.3, 0.4],
                    },
                    "timestamp": "2024-01-01T00:00:00Z",
                }
            ]
        }

        with patch.object(client, "_get_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=MagicMock(
                status_code=200,
                json=MagicMock(return_value=mock_response),
                raise_for_status=MagicMock(),
            ))
            mock_get_client.return_value = mock_client

            transitions = await client.replay_transitions(limit=10)

            assert len(transitions) == 1
            assert isinstance(transitions[0], Transition)
            assert len(transitions[0].features) == 50
            assert len(transitions[0].target) == 3

    @pytest.mark.asyncio
    async def test_health_check(
        self,
        client: HindsightClient,
    ) -> None:
        """Test health check."""
        with patch.object(client, "_get_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=MagicMock(status_code=200))
            mock_get_client.return_value = mock_client

            healthy = await client.health_check()
            assert healthy is True

        with patch.object(client, "_get_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(side_effect=Exception("Connection failed"))
            mock_get_client.return_value = mock_client

            healthy = await client.health_check()
            assert healthy is False

    @pytest.mark.asyncio
    async def test_close(self, client: HindsightClient) -> None:
        """Test client close."""
        mock_client = AsyncMock()
        client._client = mock_client

        await client.close()

        mock_client.aclose.assert_called_once()
        assert client._client is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

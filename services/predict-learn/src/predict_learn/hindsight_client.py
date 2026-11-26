"""
HindsightClient — Wrapper for Hindsight Memory Provider Integration.

Provides recall, retain, and replay functionality with circuit breaker and retry logic.
"""

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from .config import PredictLearnConfig

logger = logging.getLogger(__name__)


@dataclass
class Memory:
    """A memory item from Hindsight."""

    id: str
    content: str
    score: float
    tags: list[str]
    metadata: dict[str, Any]


@dataclass
class Transition:
    """A transition for forward model replay."""

    features: list[float]
    target: list[float]
    timestamp: str


class CircuitBreaker:
    """Simple circuit breaker for Hindsight calls."""

    def __init__(self, failure_threshold: int = 5, recovery_timeout: float = 60.0):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.failure_count = 0
        self.last_failure_time = 0.0
        self.state = "closed"  # closed, open, half-open

    def record_success(self) -> None:
        self.failure_count = 0
        self.state = "closed"

    def record_failure(self) -> None:
        import time

        self.failure_count += 1
        self.last_failure_time = time.time()
        if self.failure_count >= self.failure_threshold:
            self.state = "open"

    def can_execute(self) -> bool:
        import time

        if self.state == "closed":
            return True
        if self.state == "open":
            if time.time() - self.last_failure_time > self.recovery_timeout:
                self.state = "half-open"
                return True
            return False
        # half-open
        return True


class HindsightClient:
    """
    Hindsight Memory Provider Client.

    Provides:
    - recall: Query memories by text
    - retain: Store new memories
    - replay_transitions: Get transitions for forward model replay
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8888",
        bank: str = "hermes",
        config: PredictLearnConfig | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.bank = bank
        self.config = config or PredictLearnConfig()
        self.circuit_breaker = CircuitBreaker()
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(10.0, connect=5.0),
            )
        return self._client

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    def _check_circuit_breaker(self) -> bool:
        if not self.circuit_breaker.can_execute():
            logger.warning("Hindsight circuit breaker OPEN, skipping call")
            return False
        return True

    async def recall(
        self,
        query: str,
        budget: str = "mid",
        top_k: int = 5,
    ) -> list[Memory]:
        """
        Recall memories from Hindsight.

        Args:
            query: Search query text
            budget: Recall budget tier (low, mid, high)
            top_k: Maximum number of results

        Returns:
            List of Memory objects
        """
        if not self._check_circuit_breaker():
            return []

        try:
            client = await self._get_client()
            response = await client.post(
                f"/banks/{self.bank}/recall",
                json={
                    "query": query,
                    "budget": budget,
                    "top_k": top_k,
                },
            )
            response.raise_for_status()
            data = response.json()

            memories = []
            for item in data.get("results", []):
                memories.append(
                    Memory(
                        id=item.get("id", ""),
                        content=item.get("content", ""),
                        score=item.get("score", 0.0),
                        tags=item.get("tags", []),
                        metadata=item.get("metadata", {}),
                    )
                )

            self.circuit_breaker.record_success()
            return memories

        except Exception as e:
            logger.warning(f"Hindsight recall failed: {e}")
            self.circuit_breaker.record_failure()
            return []

    async def retain(
        self,
        content: str,
        context: str = "",
        tags: list[str] | None = None,
    ) -> bool:
        """
        Retain a memory in Hindsight.

        Args:
            content: Memory content
            context: Context category
            tags: List of tags

        Returns:
            True if successful
        """
        if not self._check_circuit_breaker():
            return False

        try:
            client = await self._get_client()
            response = await client.post(
                f"/banks/{self.bank}/retain",
                json={
                    "content": content,
                    "context": context,
                    "tags": tags or [],
                },
            )
            response.raise_for_status()

            self.circuit_breaker.record_success()
            return True

        except Exception as e:
            logger.warning(f"Hindsight retain failed: {e}")
            self.circuit_breaker.record_failure()
            return False

    async def replay_transitions(self, limit: int = 50) -> list[Transition]:
        """
        Recall transitions for forward model replay.

        Args:
            limit: Maximum number of transitions

        Returns:
            List of Transition objects
        """
        if not self._check_circuit_breaker():
            return []

        try:
            client = await self._get_client()
            response = await client.post(
                f"/banks/{self.bank}/recall",
                json={
                    "query": "forward_model_training training transitions features target",
                    "budget": "high",
                    "top_k": limit,
                },
            )
            response.raise_for_status()
            data = response.json()

            transitions = []
            for item in data.get("results", []):
                content = item.get("content", "")
                # Parse content for features/target (simplified)
                # In production, would use structured storage
                metadata = item.get("metadata", {})
                if "features" in metadata and "target" in metadata:
                    transitions.append(
                        Transition(
                            features=metadata["features"],
                            target=metadata["target"],
                            timestamp=item.get("timestamp", ""),
                        )
                    )

            self.circuit_breaker.record_success()
            return transitions

        except Exception as e:
            logger.warning(f"Hindsight replay_transitions failed: {e}")
            self.circuit_breaker.record_failure()
            return []

    async def health_check(self) -> bool:
        """Check if Hindsight is available."""
        try:
            client = await self._get_client()
            response = await client.get("/health", timeout=5.0)
            return response.status_code == 200
        except Exception:
            return False

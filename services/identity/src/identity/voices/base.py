"""Base voice class for Bicameral deliberation."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from eidos_shared.types import CouplingType


@dataclass
class DeliberationResult:
    """Result of a voice's deliberation."""

    voice_id: str
    perspective: str
    recommendations: list[str]
    confidence: float
    evolution_updates: dict[str, float]


class BaseVoice(ABC):
    """Abstract base class for all voices in the Bicameral system."""

    def __init__(
        self,
        voice_id: str,
        role: CouplingType,
        style: str,
        model_type: str,
        llm_gateway_url: str,
    ) -> None:
        self.voice_id = voice_id
        self.role = role
        self.style = style
        self.model_type = model_type
        self.llm_gateway_url = llm_gateway_url

    @abstractmethod
    def build_prompt(self, context: dict[str, Any]) -> str:
        """Build the prompt for this voice's deliberation."""

    @abstractmethod
    def parse_response(self, response: str) -> DeliberationResult:
        """Parse the LLM response into a DeliberationResult."""

    async def deliberate(self, context: dict[str, Any]) -> DeliberationResult:
        """Execute deliberation: build prompt, call LLM, parse response."""
        prompt = self.build_prompt(context)
        response = await self._call_llm(prompt)
        return self.parse_response(response)

    async def _call_llm(self, prompt: str) -> str:
        """Call LLM Gateway with the prompt. Override in tests."""
        import httpx

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.llm_gateway_url}/tools/complete",
                json={"arguments": {"prompt": prompt, "model": self.model_type}},
            )
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
            completion = data.get("completion", "")
            return str(completion)

    def get_base_context(self, context: dict[str, Any]) -> dict[str, Any]:
        """Extract common context for prompt building."""
        return {
            "evolution_vector": context.get("evolution_vector", {}),
            "identity_anchors": context.get("identity_anchors", {}),
            "recent_logs": context.get("recent_logs", []),
            "hypotheses": context.get("hypotheses", []),
            "stress_level": context.get("stress_level", 0.0),
        }

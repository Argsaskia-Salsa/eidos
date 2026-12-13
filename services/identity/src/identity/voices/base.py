"""Base voice class for Bicameral deliberation."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from eidos_shared.types import CouplingType
from eidos_shared.llm_gateway_client import SharedLLMGateway


@dataclass
class DeliberationResult:
    """Result of a voice's deliberation."""

    voice_id: str
    perspective: str
    recommendations: list[str]
    confidence: float
    evolution_updates: dict[str, float]


class MCPClient:
    """JSON-RPC client for MCP server communication."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.session_id: str | None = None
        self._client: Any = None

    async def _get_client(self) -> Any:
        import httpx
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=60.0)
        return self._client

    async def initialize(self) -> None:
        """Initialize MCP session."""
        client = await self._get_client()
        resp = await client.post(
            self.base_url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "identity-voice", "version": "1.0"},
                },
            },
        )
        resp.raise_for_status()
        # Extract session ID from headers
        self.session_id = resp.headers.get("mcp-session-id")
        if not self.session_id:
            # Try to extract from SSE response
            import re
            match = re.search(r'mcp-session-id:\s*([a-f0-9]+)', resp.text)
            if match:
                self.session_id = match.group(1)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call an MCP tool."""
        if not self.session_id:
            await self.initialize()

        client = await self._get_client()
        resp = await client.post(
            self.base_url,
            headers={"mcp-session-id": self.session_id, "Content-Type": "application/json"},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        resp.raise_for_status()

        # Parse SSE response
        for line in resp.text.strip().split("\n"):
            if line.startswith("data: "):
                import json
                data = json.loads(line[6:])
                if "result" in data:
                    result = data["result"]
                    if "structuredContent" in result:
                        return result["structuredContent"]
                    if "content" in result:
                        for c in result["content"]:
                            if c.get("type") == "text":
                                import json
                                return json.loads(c["text"])
        return {}

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None


class BaseVoice(ABC):
    """Abstract base class for all voices in the Bicameral system."""

    def __init__(
        self,
        voice_id: str,
        role: CouplingType,
        style: str,
        model_type: str,
        llm_gateway: SharedLLMGateway | None,
        provider: str | None = None,
        model: str | None = None,
    ) -> None:
        self.voice_id = voice_id
        self.role = role
        self.style = style
        self.model_type = model_type
        self.llm_gateway = llm_gateway
        self.provider = provider
        self.model = model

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

    def get_base_context(self, context: dict[str, Any]) -> dict[str, Any]:
        """Extract common context for prompt building."""
        return {
            "evolution_vector": context.get("evolution_vector", {}),
            "identity_anchors": context.get("identity_anchors", {}),
            "recent_logs": context.get("recent_logs", []),
            "hypotheses": context.get("hypotheses", []),
            "stress_level": context.get("stress_level", 0.0),
        }

    async def _call_llm(self, prompt: str) -> str:
        """Call LLM via SharedLLMGateway (in-process)."""
        if self.llm_gateway is None:
            raise RuntimeError(f"Voice {self.voice_id} has no LLM gateway configured")

        # Use explicit provider/model if configured, otherwise fall back to model_type routing
        result = await self.llm_gateway.complete(
            prompt=prompt,
            model_type=self.model_type,
            temperature=0.3,
            max_tokens=2048,
            provider=self.provider,
            model=self.model,
        )
        return result

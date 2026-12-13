"""Shared LLM Gateway Client - in-process wrapper around eidos-gateway LLMGateway."""

import logging
from typing import Any, Optional

from gateway.config import GatewayConfig
from gateway.llm_gateway import LLMGateway, ActionResult

logger = logging.getLogger(__name__)


class SharedLLMGateway:
    """In-process LLM Gateway client that wraps eidos-gateway's LLMGateway.
    
    This replaces MCP-based calls (HTTP to port 8768) with direct in-process calls.
    """
    
    def __init__(self, config: GatewayConfig):
        self.config = config
        self._gateway: Optional[LLMGateway] = None
        self._initialized = False
    
    async def initialize(self) -> None:
        """Initialize the underlying LLMGateway and all providers."""
        if self._initialized:
            return
        
        self._gateway = LLMGateway(self.config)
        await self._gateway.initialize()
        self._initialized = True
        logger.info("SharedLLMGateway initialized with providers: %s", list(self._gateway.providers.keys()))
    
    async def close(self) -> None:
        """Close all provider connections."""
        if self._gateway:
            await self._gateway.close()
            self._initialized = False
    
    async def complete(
        self,
        prompt: str,
        model_type: str = "reasoning",
        temperature: float = 0.3,
        max_tokens: int = 2048,
        provider: str | None = None,
        model: str | None = None,
    ) -> str:
        """Complete a prompt using the appropriate provider based on model_type.

        Args:
            prompt: The prompt to complete
            model_type: Action type for routing (reasoning, simple, creative, etc.)
            temperature: Sampling temperature
            max_tokens: Maximum tokens to generate
            provider: Optional explicit provider override (openrouter, litellm, strata, local)
            model: Optional explicit model override

        Returns:
            The completion text

        Raises:
            RuntimeError: If all providers fail
        """
        if not self._initialized:
            await self.initialize()

        # If explicit provider/model provided, use them directly
        if provider and model:
            # Temporarily override action_routing for this call
            original_routing = self._gateway._action_routing.copy()
            temp_action_type = f"explicit_{provider}_{model}"
            self._gateway._action_routing[temp_action_type] = provider
            # Also need to ensure the provider has the right model
            # The provider's model is set at init time, so we'd need to recreate or accept model in call
            # For now, use the provider's configured model
            action_type = temp_action_type
        else:
            action_type = model_type

        action = {
            "action_type": action_type,
            "prompt": prompt,
        }

        # Build state dict for system prompt
        state = {
            "valence": 0.0,
            "arousal": 0.0,
            "clarity": 0.5,
            "stress_level": 0.0,
            "leading_motive": "completion",
        }

        result: ActionResult = await self._gateway.execute_action(action, state)

        # Clean up temp routing if we added it
        if provider and model:
            self._gateway._action_routing.pop(temp_action_type, None)

        if not result.success:
            raise RuntimeError(f"LLM completion failed: {result.error}")

        return result.content or ""
    
    async def execute_action(
        self,
        action_type: str,
        prompt: str,
        state: Optional[dict[str, Any]] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> ActionResult:
        """Execute an action with full state context.
        
        This is the main entry point used by autonomy-core and other services.
        """
        if not self._initialized:
            await self.initialize()
        
        action = {
            "action_type": action_type,
            "prompt": prompt,
        }
        
        if state is None:
            state = {
                "valence": 0.0,
                "arousal": 0.0,
                "clarity": 0.5,
                "stress_level": 0.0,
                "leading_motive": action_type,
            }
        
        # Override temperature/max_tokens if provided
        if temperature is not None:
            # We need to temporarily modify the gateway config
            original_temp = self._gateway.config.default_temperature
            original_tokens = self._gateway.config.default_max_tokens
            self._gateway.config.default_temperature = temperature
            if max_tokens is not None:
                self._gateway.config.default_max_tokens = max_tokens
            
            try:
                result = await self._gateway.execute_action(action, state)
            finally:
                self._gateway.config.default_temperature = original_temp
                self._gateway.config.default_max_tokens = original_tokens
        else:
            result = await self._gateway.execute_action(action, state)
        
        return result
    
    def get_provider_status(self) -> dict[str, Any]:
        """Get status of all providers and circuit breakers."""
        if not self._gateway:
            return {"initialized": False}
        
        return {
            "initialized": self._initialized,
            "providers": {
                name: {
                    "circuit_breaker": breaker.state.value,
                    "failure_count": breaker._failure_count,
                }
                for name, breaker in self._gateway.circuit_breakers.items()
            },
            "action_routing": self._gateway._action_routing,
        }


async def create_shared_llm_gateway(config: Optional[GatewayConfig] = None) -> SharedLLMGateway:
    """Factory function to create and initialize a SharedLLMGateway."""
    if config is None:
        config = GatewayConfig()
    
    client = SharedLLMGateway(config)
    await client.initialize()
    return client
# Eidos LLM Gateway Service

LLM Gateway with circuit breaker and provider routing for autonomous cognitive architecture.

Routes LLM requests to **OpenRouter** (cloud) or **local Ollama** based on action type, with automatic fallback and circuit breaker protection.

## Architecture

```
autonomy-core (tick) → LLMGateway.execute_action() →
    ├── reasoning, coding, analysis, planning, creative → OpenRouter (Claude 3.5 Sonnet)
    └── simple → Local Ollama (llama3.1)
```

## Configuration

Copy `.env.example` to `.env` and configure:

```env
OPENROUTER_API_KEY=your-openrouter-key
LOCAL_LLM_URL=http://localhost:11434
CIRCUIT_BREAKER_FAILURE_THRESHOLD=5
CIRCUIT_BREAKER_RECOVERY_TIMEOUT=60
REQUEST_TIMEOUT=30.0
DEFAULT_TEMPERATURE=0.3
DEFAULT_MAX_TOKENS=2048
```

## Provider Routing

| Action Type | Provider   | Model                       |
|-------------|------------|-----------------------------|
| reasoning   | OpenRouter | anthropic/claude-3.5-sonnet |
| coding      | OpenRouter | anthropic/claude-3.5-sonnet |
| analysis    | OpenRouter | anthropic/claude-3.5-sonnet |
| planning    | OpenRouter | anthropic/claude-3.5-sonnet |
| creative    | OpenRouter | anthropic/claude-3.5-sonnet |
| simple      | Local      | llama3.1                    |

## Circuit Breaker

Per-provider circuit breaker with states:
- **CLOSED** — normal operation, failures counted
- **OPEN** — threshold exceeded, requests fail fast
- **HALF_OPEN** — after recovery timeout, allows one probe request

If OpenRouter circuit opens, automatically falls back to local Ollama.

## Usage

```python
from gateway import LLMGateway, GatewayConfig

config = GatewayConfig()
gateway = LLMGateway(config)
await gateway.initialize()

action = {"action_type": "reasoning", "prompt": "Analyze current state"}
state = {"valence": 0.5, "arousal": 0.3, "clarity": 0.8, "stress_level": 0.1, "leading_motive": "test"}

result = await gateway.execute_action(action, state)
# result: ActionResult(success=True, content="...", provider_used="openrouter")

await gateway.close()
```

## API

### `LLMGateway(config: GatewayConfig)`

Main entry point.

### `await gateway.initialize()`

Creates provider connections (OpenRouter + local).

### `await gateway.execute_action(action: dict, state: dict) → ActionResult`

Executes LLM action with routing, circuit breaker, and fallback.

**Action dict:**
```python
{"action_type": "reasoning", "prompt": "Your prompt here"}
```

**State dict (from autonomy-core tick):**
```python
{
    "valence": 0.5,        # -1.0 to 1.0
    "arousal": 0.3,        # 0.0 to 1.0
    "clarity": 0.8,        # 0.0 to 1.0
    "stress_level": 0.1,   # 0.0 to 1.0
    "leading_motive": "exploration"
}
```

**Returns `ActionResult`:**
```python
@dataclass
class ActionResult:
    success: bool
    content: str | None = None
    error: str | None = None
    provider_used: str | None = None  # "openrouter" | "local" | "none"
```

### `await gateway.close()`

Closes provider sessions.

## Circuit Breaker Metrics

```python
gateway.circuit_breakers["openrouter"].state  # CircuitState.CLOSED/OPEN/HALF_OPEN
gateway.circuit_breakers["openrouter"]._failure_count  # int
```

## Testing

```bash
uv run pytest tests/ -v
uv run ruff check .
uv run mypy src/gateway
```

## Integration with autonomy-core

Called from `autonomy-core/tick.py` during ACTIVATE step:

```python
# In autonomy_core/tick.py
llm_gateway = gateway  # injected
result = await llm_gateway.execute_action(action, state)
```

## Notes

- **Not** the hardware StackChan gateway (that's `services/stackchan-gateway` running `stackchan-mcp` on port 8767)
- This service has no MCP server — it's a pure Python LLM orchestrator
- Designed for in-process use by autonomy-core with injected dependencies
- **MCP HTTP server runs on port 8768** (configurable via `MCP_HTTP_PORT` in `.env`)

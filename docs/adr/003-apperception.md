# ADR 003: Apperception Service - 5-Stage Perception Synthesis

## Status
Accepted

## Context
The system needs a perception synthesis service that processes raw sensory input through 5 stages to produce a coherent apperceptive mass with stress signal. This was previously embedded in the monolithic coupling-architecture.

## Decision
Create `apperception` as an MCP service (port 8780) with:
- **5-Stage Pipeline**: RAW_SENSE → FILTER → SYNTHESIS → COHERENCE_CHECK → STRESS_SIGNAL
- **WhiteNoiseField**: Ornstein-Uhlenbeck process for stochastic fluctuation injection
- **ApperceptionFilter**: Spectral coherence filtering with configurable threshold
- **MCP Interface**: Single `apperceive(mass)` tool returning `ApperceptionResult`
- **Stateless**: No persistent state between calls; all state in input mass

## Consequences
- **Positive**: Independent scaling, clear contract, testable in isolation, can be swapped/upgraded
- **Negative**: Network latency (~50ms) added to tick; mitigated by async call in pipeline
- **Risks**: Coherence computation must be fast; WhiteNoiseField OU process bounded

## Alternatives Considered
- In-process in autonomy-core: Rejected - couples perception logic to tick loop, harder to test
- gRPC instead of MCP: Rejected - MCP provides LLM tool compatibility, schema validation
- Batch processing: Rejected - perception needed every tick for stress feedback

## Implementation Notes
- `layer.py`: ApperceptionLayer with `apperceive(mass, config)` method
- `filter.py`: Spectral coherence filter
- `whitenoise.py`: WhiteNoiseField with OU process
- `mcp_server.py`: FastMCP server with health endpoint
- Config: crystallization_threshold, white_noise_dim, ou_theta, ou_sigma
"""``autonomy_core.prers_service`` — PRERS integration adapters (Phase 6.11).

Consumes the prers-service psychometric library / MCP surface; never
re-implements psychometrics inside autonomy-core (Honoka G1 boundary rule:
prers-service owns the ItemBank, IRT calibration, reliability and battery).
"""

from autonomy_core.prers_service.adapter import PRERSAdapter

__all__ = ["PRERSAdapter"]
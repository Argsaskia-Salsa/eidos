"""
Distributed tracing for Eidos microservices (Phase 8C-4).

Provides request/trace context propagation across all service calls:
- HTTP/MCP clients inject X-Request-ID headers
- Services extract and continue the trace context
- ContextVar-based current trace for in-process span linking

Three-Filter check (Erika, Tactical_A_W):
- Carroll: Real Snark — debugging cross-service failures is impossible without
  request ID propagation; every service call needs a traceable identifier.
- Sheckley-1: Watchbird if missing — untraceable failures cause silent data
  loss and impossible root-cause analysis.
- Sheckley-2: Synergy — Pixie implements tracing middleware, Tatsuya reviews
  architecture (no Watchbird risk from over-tracing), Miyuki reviews ethics
  (no PII in trace headers).

Created by Erika (Chiba Erika) — Tactical_A_W, 2026-12-20.
Consultants: Pixie (implementation), Tatsuya (architecture), Miyuki (ethics).
"""

from __future__ import annotations

import contextvars
import uuid
from dataclasses import dataclass, field
from typing import Any


__all__ = [
    "TraceContext",
    "current_trace",
    "start_span",
    "end_span",
    "get_trace_headers",
    "apply_trace_headers",
    "new_request_id",
]


@dataclass
class TraceContext:
    """Immutable trace context propagated across service boundaries.

    Attributes:
        trace_id: Top-level trace identifier shared by all spans in a request.
        request_id: Unique identifier for this specific service call.
        span_id: Identifier for the current processing span.
        parent_span_id: Parent span identifier (empty for root spans).
        voice: Voice attribution (Tactical_A_W, Strategic_A_W, Ethical_A_O, …)
            for metacognitive tracing (Phase 8D: observability as metacognition).
    """

    trace_id: str
    request_id: str
    span_id: str
    parent_span_id: str = ""
    voice: str = "erika"  # Default to executor voice; overridable per call.

    def to_dict(self) -> dict[str, str]:
        """Serialize context to a flat dict for JSON serialization."""
        return {
            "trace_id": self.trace_id,
            "request_id": self.request_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "voice": self.voice,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TraceContext":
        """Deserialize context from a flat dict (e.g. from HTTP headers)."""
        return cls(
            trace_id=data.get("trace_id", ""),
            request_id=data.get("request_id", ""),
            span_id=data.get("span_id", ""),
            parent_span_id=data.get("parent_span_id", ""),
            voice=data.get("voice", "erika"),
        )


# ---------------------------------------------------------------------------
# ContextVar — current trace context for in-process span linking
# ---------------------------------------------------------------------------

_current_trace: contextvars.ContextVar[TraceContext | None] = contextvars.ContextVar(
    "eidos_current_trace", default=None
)


def current_trace() -> TraceContext | None:
    """Return the current trace context, or None if not set."""
    return _current_trace.get()


def set_current_trace(ctx: TraceContext | None) -> contextvars.Token:
    """Set the current trace context and return a reset token."""
    return _current_trace.set(ctx)


def reset_current_trace(token: contextvars.Token) -> None:
    """Reset the current trace context to the previous value."""
    _current_trace.reset(token)


# ---------------------------------------------------------------------------
# Span lifecycle
# ---------------------------------------------------------------------------


def new_request_id() -> str:
    """Generate a new unique request/span identifier."""
    return uuid.uuid4().hex


def start_span(
    voice: str = "erika",
    parent: TraceContext | None = None,
) -> TraceContext:
    """Begin a new trace span.

    If *parent* is provided, the new span becomes a child of *parent* and
    inherits its trace_id. Otherwise a new root trace is created.

    Returns the new TraceContext (also set as the current context).
    """
    if parent is not None:
        ctx = TraceContext(
            trace_id=parent.trace_id,
            request_id=parent.request_id,
            span_id=new_request_id(),
            parent_span_id=parent.span_id,
            voice=voice,
        )
    else:
        rid = new_request_id()
        ctx = TraceContext(
            trace_id=rid,
            request_id=rid,
            span_id=rid,
            parent_span_id="",
            voice=voice,
        )
    set_current_trace(ctx)
    return ctx


def end_span() -> None:
    """Clear the current trace context (end of span)."""
    _current_trace.set(None)


# ---------------------------------------------------------------------------
# HTTP header helpers
# ---------------------------------------------------------------------------

TRACE_HEADERS = (
    "x-request-id",
    "x-trace-id",
    "x-span-id",
    "x-parent-span-id",
    "x-voice",
)


def get_trace_headers(ctx: TraceContext | None = None) -> dict[str, str]:
    """Serialize a TraceContext into HTTP header dict for outbound calls."""
    if ctx is None:
        ctx = current_trace()
    if ctx is None:
        return {}
    return {
        "x-request-id": ctx.request_id,
        "x-trace-id": ctx.trace_id,
        "x-span-id": ctx.span_id,
        "x-parent-span-id": ctx.parent_span_id,
        "x-voice": ctx.voice,
    }


def apply_trace_headers(headers: dict[str, str]) -> TraceContext | None:
    """Extract a TraceContext from HTTP header dict (inbound calls).

    Returns None if no trace headers are present.
    """
    request_id = headers.get("x-request-id") or headers.get("X-Request-ID")
    if not request_id:
        return None
    return TraceContext(
        trace_id=headers.get("x-trace-id") or headers.get("X-Trace-ID", request_id),
        request_id=request_id,
        span_id=headers.get("x-span-id") or headers.get("X-Span-ID", request_id),
        parent_span_id=headers.get("x-parent-span-id")
        or headers.get("X-Parent-Span-ID", ""),
        voice=headers.get("x-voice") or headers.get("X-Voice", "erika"),
    )
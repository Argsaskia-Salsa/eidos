"""
Tests for eidos_shared.tracing — Phase 8C-4 Distributed Tracing.

Covers:
- TraceContext creation (root span, child span)
- ContextVar isolation (concurrent traces don't leak)
- get_trace_headers / apply_trace_headers roundtrip
- new_request_id uniqueness
"""

from __future__ import annotations

import uuid

import pytest

from eidos_shared.tracing import (
    TraceContext,
    apply_trace_headers,
    current_trace,
    end_span,
    get_trace_headers,
    new_request_id,
    start_span,
)


class TestTraceContext:
    """TraceContext creation and serialization."""

    def test_root_span(self):
        ctx = TraceContext(
            trace_id="abc123",
            request_id="req456",
            span_id="span789",
            parent_span_id="",
            voice="erika",
        )
        assert ctx.trace_id == "abc123"
        assert ctx.request_id == "req456"
        assert ctx.span_id == "span789"
        assert ctx.parent_span_id == ""
        assert ctx.voice == "erika"

    def test_child_span_inherits_trace_id(self):
        parent = TraceContext(
            trace_id="trace-xyz",
            request_id="req-xyz",
            span_id="span-parent",
            parent_span_id="",
            voice="tatsuya",
        )
        child = TraceContext(
            trace_id=parent.trace_id,
            request_id=parent.request_id,
            span_id="span-child",
            parent_span_id=parent.span_id,
            voice="miyuki",
        )
        assert child.trace_id == parent.trace_id  # Same trace
        assert child.request_id == parent.request_id  # Same request
        assert child.span_id != parent.span_id  # Different span
        assert child.parent_span_id == parent.span_id  # Linked to parent
        assert child.voice == "miyuki"  # Different voice

    def test_to_dict_and_from_dict(self):
        ctx = TraceContext(
            trace_id="t1",
            request_id="r1",
            span_id="s1",
            parent_span_id="p1",
            voice="pixie",
        )
        d = ctx.to_dict()
        assert d == {
            "trace_id": "t1",
            "request_id": "r1",
            "span_id": "s1",
            "parent_span_id": "p1",
            "voice": "pixie",
        }
        restored = TraceContext.from_dict(d)
        assert restored.trace_id == ctx.trace_id
        assert restored.request_id == ctx.request_id
        assert restored.span_id == ctx.span_id
        assert restored.parent_span_id == ctx.parent_span_id
        assert restored.voice == ctx.voice


class TestTraceHelpers:
    """Helper functions (new_request_id, start_span, end_span)."""

    def test_new_request_id_unique(self):
        ids = {new_request_id() for _ in range(100)}
        assert len(ids) == 100  # All unique
        assert all(isinstance(i, str) and len(i) == 32 for i in ids)  # UUID hex

    def test_start_span_root(self):
        ctx = start_span(voice="erika")
        assert current_trace() is ctx
        assert ctx.trace_id == ctx.request_id == ctx.span_id  # Root: all same
        assert ctx.parent_span_id == ""
        assert ctx.voice == "erika"
        end_span()
        assert current_trace() is None

    def test_start_span_child(self):
        parent = start_span(voice="tatsuya")
        child = start_span(voice="miyuki", parent=parent)
        assert child.trace_id == parent.trace_id
        assert child.request_id == parent.request_id
        assert child.span_id != parent.span_id
        assert child.parent_span_id == parent.span_id
        assert current_trace() is child  # Child is current
        end_span()  # Clears to None (ContextVar is not a stack)
        assert current_trace() is None


class TestTraceHeaders:
    """HTTP header propagation."""

    def test_get_trace_headers(self):
        ctx = TraceContext(
            trace_id="t1",
            request_id="r1",
            span_id="s1",
            parent_span_id="p1",
            voice="honoka",
        )
        headers = get_trace_headers(ctx)
        assert headers == {
            "x-request-id": "r1",
            "x-trace-id": "t1",
            "x-span-id": "s1",
            "x-parent-span-id": "p1",
            "x-voice": "honoka",
        }

    def test_get_trace_headers_from_current(self):
        start_span(voice="pixie")
        try:
            headers = get_trace_headers()
            assert "x-request-id" in headers
            assert "x-trace-id" in headers
            assert headers["x-voice"] == "pixie"
        finally:
            end_span()

    def test_apply_trace_headers(self):
        headers = {
            "x-request-id": "r1",
            "x-trace-id": "t1",
            "x-span-id": "s1",
            "x-parent-span-id": "p1",
            "x-voice": "miyuki",
        }
        ctx = apply_trace_headers(headers)
        assert ctx is not None
        assert ctx.trace_id == "t1"
        assert ctx.request_id == "r1"
        assert ctx.span_id == "s1"
        assert ctx.parent_span_id == "p1"
        assert ctx.voice == "miyuki"

    def test_apply_trace_headers_empty(self):
        assert apply_trace_headers({}) is None
        assert apply_trace_headers({"content-type": "application/json"}) is None

    def test_roundtrip(self):
        ctx = TraceContext(
            trace_id="rt1",
            request_id="rr1",
            span_id="rs1",
            parent_span_id="rp1",
            voice="mikihiko",
        )
        headers = get_trace_headers(ctx)
        restored = apply_trace_headers(headers)
        assert restored is not None
        assert restored.trace_id == ctx.trace_id
        assert restored.request_id == ctx.request_id
        assert restored.span_id == ctx.span_id
        assert restored.parent_span_id == ctx.parent_span_id
        assert restored.voice == ctx.voice


class TestContextVarIsolation:
    """ContextVar must not leak between concurrent traces."""

    def test_isolation(self):
        ctx1 = start_span(voice="erika")
        ctx2 = start_span(voice="tatsuya", parent=ctx1)
        try:
            # ctx2 is current
            assert current_trace() is ctx2
            # ctx1 is still accessible via parent_span_id chain
            assert current_trace().parent_span_id == ctx1.span_id
        finally:
            end_span()
            end_span()
        assert current_trace() is None
#!/usr/bin/env python3
"""
Effect Gateway — single execution path for ALL action effects.

Phase 4.9 (G1 §2, §3; PHASE4_KANBAN.md §278): every effect MUST route
through ``EffectGateway.execute()`` — no bypass. The gateway (and its
``GatewayToolExecutor`` adapter) are the only legitimate consumers of the
Hermes tool executor bridge.

Governance chain (fail-closed at every stage — any rejection means the
effect is NOT executed, is audit-logged, and is Hindsight-persisted):

    1. ToolRegistry policy validation   (unknown tool / param schema / coupling)
    2. ThreeFilter                     (Carroll → Sheckley-1 → Sheckley-2)
       FAIL   => REJECTED  (fail-closed, never executed)
       ASK    => routed through the ApprovalQueue (human clarification)
       DEFER  => DENIED    (deferred to a later tick; A07 quarantine applies)
    3. ResourceBudget                 (per-tick CPU / memory / network / token
                                       limits + weighted tick budget from
                                       tools.yaml ``policies.tick_resource_budget``)
    4. ApprovalQueue                  (REVERSIBLE_HARD / IRREVERSIBLE tools =>
                                       human approval; non-blocking by default
                                       so a tick is never held hostage)
    5. HermesToolExecutor             (in-process execution via the Hermes
                                       Agent tool library, G1 §2)
    6. Audit log (JSONL) + Hindsight persistence with ``correlation_id`` and
       ``confidence_boost_exclusion`` (rejected/denied outcomes can never
       feed confidence/self-efficacy boosts).

Terminology mapping (Phase 4 plan → eidos enums): "REVERSIBLE_HARD" in the
migration plan maps to tools whose ``reversibility.level == IRREVERSIBLE``
or ``requires_approval`` flag is set in ``config/policies/tools.yaml``
(policy ``require_approval_for_irreversible: true``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.governance.tool_registry import ToolRegistry, get_tool_registry
from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    Effect,
    EffectType,
    FilterVerdict,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
    ThreeFilterResult,
)
from autonomy_core.hermes_tool_executor import HermesToolExecutor

logger = logging.getLogger(__name__)


# ============================================================================
# LB-02: APPROVAL FINGERPRINT + FULL-FIDELITY PLAN SERIALIZATION
# ============================================================================


def _reversibility_value(level: Any) -> str:
    return level.value if hasattr(level, "value") else str(level)


def _approval_fingerprint(action_plan: ActionPlan) -> str:
    """Stable fingerprint of the human-decision identity of an action.

    Two action plans that a human would approve/deny *for the same reason*
    (same tool, same params, same coupling, same reversibility class) share
    a fingerprint. Grants and quarantine state key on this, so an approval
    given for one instance carries to the re-run of the same action — while
    a different command or tool never inherits it.
    """
    payload = json.dumps(
        {
            "tool": action_plan.tool_name,
            "params": action_plan.params,
            "coupling": action_plan.coupling_type,
            "action_type": str(action_plan.action_type),
            "reversibility": _reversibility_value(action_plan.reversibility.level),
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _plan_full_dict(plan: ActionPlan) -> dict:
    """Lossless serializable form of an ActionPlan.

    ``ActionPlan.to_dict()`` is intentionally lossy (audit summary only —
    no tool_name/params). The approval queue must persist enough to
    re-execute an approved action after a human resolves it, so the queue
    stores THIS form (LB-02) instead.
    """
    return {
        "action_id": plan.action_id,
        "action_type": str(plan.action_type),
        "coupling_type": plan.coupling_type,
        "tool_name": plan.tool_name,
        "params": dict(plan.params),
        "effects": [
            {
                "type": _reversibility_value(e.type),
                "coupling_type": e.coupling_type,
                "magnitude": e.magnitude,
                "target": e.target,
                "reversible": e.reversible,
                "rollback_action": e.rollback_action,
                "rollback_params": dict(e.rollback_params or {}),
            }
            for e in plan.effects
        ],
        "reversibility_level": _reversibility_value(plan.reversibility.level),
        "rollback_plan": plan.reversibility.rollback_plan,
        "resource_cost": {
            "cpu_seconds": plan.resource_cost.cpu_seconds,
            "memory_mb": plan.resource_cost.memory_mb,
            "network_bytes": plan.resource_cost.network_bytes,
            "token_count": plan.resource_cost.token_count,
            "api_calls": plan.resource_cost.api_calls,
        },
        "sandbox": {
            "mode": _reversibility_value(plan.sandbox.mode),
            "max_duration_seconds": plan.sandbox.max_duration_seconds,
            "require_approval": plan.sandbox.require_approval,
            "allowed_paths": list(plan.sandbox.allowed_paths),
            "blocked_paths": list(plan.sandbox.blocked_paths),
        },
        "description": plan.description,
        "created_by": plan.created_by,
        "metadata": dict(plan.metadata),
        "estimated_duration_seconds": plan.estimated_duration_seconds,
        "priority": plan.priority,
    }


def action_plan_from_full_dict(data: dict) -> ActionPlan:
    """Inverse of :func:`_plan_full_dict` (fail-fast on missing identity)."""
    effects = [
        Effect(
            type=EffectType(e["type"]),
            magnitude=e.get("magnitude", 1.0),
            coupling_type=e.get("coupling_type"),
            target=e.get("target"),
            reversible=e.get("reversible", True),
            rollback_action=e.get("rollback_action"),
            rollback_params=dict(e.get("rollback_params") or {}),
        )
        for e in data.get("effects", [])
    ]
    rc = data.get("resource_cost") or {}
    sb = data.get("sandbox") or {}
    return ActionPlan(
        action_id=data["action_id"],
        action_type=data.get("action_type", ActionType.TOOL_CALL.value),
        coupling_type=data.get("coupling_type", ""),
        tool_name=data.get("tool_name", ""),
        params=dict(data.get("params") or {}),
        effects=effects,
        reversibility=ReversibilitySpec(
            level=ReversibilityLevel(data.get("reversibility_level", "compensable")),
            rollback_plan=data.get("rollback_plan"),
        ),
        resource_cost=ResourceCost(
            cpu_seconds=float(rc.get("cpu_seconds", 0.0)),
            memory_mb=float(rc.get("memory_mb", 0.0)),
            network_bytes=int(rc.get("network_bytes", 0)),
            token_count=int(rc.get("token_count", 0)),
            api_calls=int(rc.get("api_calls", 0)),
        ),
        sandbox=SandboxSpec(
            mode=SandboxMode(sb.get("mode", SandboxMode.NONE.value)),
            max_duration_seconds=float(sb.get("max_duration_seconds", 30.0)),
            require_approval=bool(sb.get("require_approval", False)),
            allowed_paths=list(sb.get("allowed_paths") or []),
            blocked_paths=list(sb.get("blocked_paths") or []),
        ),
        description=data.get("description", ""),
        created_by=data.get("created_by", "system"),
        metadata=dict(data.get("metadata") or {}),
        estimated_duration_seconds=float(data.get("estimated_duration_seconds", 0.0)),
        priority=int(data.get("priority", 0)),
    )


# ============================================================================
# RESULT TYPES
# ============================================================================


class ExecutionStatus(StrEnum):
    """Terminal status of an effect execution attempt."""

    GRANTED = "granted"  # executed successfully (budget consumed)
    DENIED = "denied"  # refused before execution (policy/budget/approval/capability)
    REJECTED = "rejected"  # ThreeFilter fail-closed rejection (never executed)
    PENDING_APPROVAL = "pending_approval"  # queued for human approval, not executed
    TIMEOUT = "timeout"  # approval or execution timeout (kill switch)
    ERROR = "error"  # executor reported failure / unexpected exception


@dataclass
class ExecutionResult:
    """Result of one ``EffectGateway.execute()`` call."""

    correlation_id: str
    action_id: str
    status: ExecutionStatus
    output: Any = None
    error: str | None = None
    duration_seconds: float = 0.0
    resource_used: ResourceCost | None = None
    effects_applied: list = field(default_factory=list)
    three_filter: dict | None = None  # ThreeFilterResult.to_dict() when evaluated
    audit_entry: dict = field(default_factory=dict)
    hindsight: dict | None = None  # Hindsight persistence payload (4.9.8)
    metadata: dict = field(default_factory=dict)

    @property
    def executed(self) -> bool:
        """True only when the effect actually ran (GRANTED)."""
        return self.status == ExecutionStatus.GRANTED

    @property
    def confidence_boost_exclusion(self) -> bool:
        """Non-granted outcomes must never boost confidence/self-efficacy."""
        return self.status != ExecutionStatus.GRANTED

    def to_dict(self) -> dict:
        return {
            "correlation_id": self.correlation_id,
            "action_id": self.action_id,
            "status": self.status.value,
            "error": self.error,
            "duration_seconds": self.duration_seconds,
            "resource_weight": (
                self.resource_used.total_weight() if self.resource_used else 0.0
            ),
            "executed": self.executed,
            "confidence_boost_exclusion": self.confidence_boost_exclusion,
            "three_filter_overall": (
                self.three_filter.get("overall") if self.three_filter else None
            ),
            "metadata": self.metadata,
        }


@dataclass
class ExecutionGrant:
    """Grant record attached to an approval request."""

    grant_id: str
    action_plan: ActionPlan
    policy_version: str = "1.0"
    state_version: int = 0
    granted_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None
    conditions: list[str] = field(default_factory=list)


# ============================================================================
# CONFIGURATION
# ============================================================================


@dataclass(frozen=True)
class EffectGatewayConfig:
    """Configuration for the Effect Gateway (Phase 4.9).

    Paths default under ``~/.config/eidos`` (same family as the G1 §5
    stress-event store) and are created lazily on first write, so simply
    constructing a gateway never touches the real filesystem.
    """

    # Timeouts (G1 §8: ACTIVATE step budget 10000ms total; per-tool timeout
    # comes from the sandbox spec, clamped by max_timeout_seconds)
    default_timeout_seconds: float = 30.0
    max_timeout_seconds: float = 300.0

    # Per-tick resource budgets (deliverable 4.9.5). The weighted total is
    # overridden by tools.yaml ``policies.tick_resource_budget`` when present.
    tick_cpu_seconds: float = 10.0
    tick_memory_mb: float = 512.0
    tick_network_bytes: int = 1_048_576
    tick_token_count: int = 10_000
    tick_weighted_budget: float = 50.0

    # Daily cumulative budgets
    daily_token_budget: int = 100_000
    daily_api_call_budget: int = 1_000
    daily_cpu_seconds_budget: float = 3_600.0

    # Approval queue
    approval_timeout_seconds: float = 300.0
    max_pending_approvals: int = 10
    #: False (default): requires_approval => PENDING_APPROVAL result now, the
    #: request stays queued for a human; the action re-runs on a later tick
    #: after resolution. A tick is never blocked on a human (G1 §8).
    approval_blocking: bool = False

    # LB-02: approval flow completion (notifications, gate cache, TTL)
    #: Optional webhook for approval events (Telegram bridge, Captain push).
    #: Empty = journal-only notifications.
    approval_webhook_url: str = ""
    #: Emit journal/webhook notifications for approval requests + resolutions.
    approval_notify: bool = True
    #: Pending requests older than this are expired fail-closed (TTL).
    approval_request_ttl_seconds: float = 3600.0
    #: Single-use human grants live this long (fingerprint-keyed gate cache).
    approval_grant_ttl_seconds: float = 900.0
    #: After this many failed (denied/expired) approvals for one fingerprint,
    #: further requests are quarantined instead of re-queued.
    approval_quarantine_threshold: int = 3
    #: Exponential backoff base/cap for the quarantine (seconds).
    approval_quarantine_base_backoff_seconds: float = 60.0
    approval_quarantine_max_backoff_seconds: float = 3600.0

    # Persistence paths
    audit_log_path: Path = field(
        default_factory=lambda: Path("~/.config/eidos/effect_audit.jsonl").expanduser()
    )
    approval_queue_path: Path = field(
        default_factory=lambda: Path("~/.config/eidos/approvals.json").expanduser()
    )

    # Hindsight
    hindsight_context: str = "effect_gateway"


# ============================================================================
# LB-02: APPROVAL GATE CACHE + NOTIFIER
# ============================================================================


class ApprovalGateCache:
    """Cache of human approval decisions + failure quarantine (LB-02).

    Two responsibilities, keyed by action fingerprint
    (:func:`_approval_fingerprint`):

    * **Grants** — a human approval (in-process via ``resolve_approval`` or
      cross-process via CLI + ``reconcile_resolutions``) is stored as a
      SINGLE-USE grant with a TTL. When the same action re-runs (next tick /
      re-submission after a PENDING_APPROVAL), the grant is consumed and the
      effect proceeds without asking again — an approved effect "continues
      execution without restart".
    * **Quarantine** — repeated DENIED/EXPIRED approvals for one fingerprint
      escalate: after ``quarantine_threshold`` failures, further requests are
      denied WITHOUT re-queuing, with exponential backoff
      (``base * 2**(n - threshold)``, capped at ``max_backoff_seconds``).
      A success resets the failure counter.

    In-memory by design: on restart the cache is empty and the gate fails
    closed (asks again). The durable source of truth remains the approval
    queue file + effect audit log.
    """

    def __init__(
        self,
        grant_ttl_seconds: float = 900.0,
        quarantine_threshold: int = 3,
        base_backoff_seconds: float = 60.0,
        max_backoff_seconds: float = 3600.0,
        clock: Callable[[], float] = time.time,
    ):
        self.grant_ttl_seconds = grant_ttl_seconds
        self.quarantine_threshold = max(1, int(quarantine_threshold))
        self.base_backoff_seconds = base_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds
        self.clock = clock
        self._grants: dict[str, float] = {}  # fingerprint -> expiry epoch
        self._failures: dict[str, tuple[int, float]] = {}  # fp -> (count, last epoch)

    # ---- grants ------------------------------------------------------------

    def grant(self, fingerprint: str) -> None:
        """Record a human approval as a single-use grant (TTL-bounded)."""
        self._grants[fingerprint] = self.clock() + self.grant_ttl_seconds

    def consume_grant(self, fingerprint: str) -> bool:
        """True once if a valid grant exists; consumes it (single use)."""
        expires = self._grants.pop(fingerprint, None)
        if expires is None:
            return False
        return self.clock() < expires

    # ---- quarantine ----------------------------------------------------------

    def record_failure(self, fingerprint: str) -> int:
        """Count one failed (denied/expired) approval; returns the total."""
        count, _ = self._failures.get(fingerprint, (0, 0.0))
        count += 1
        self._failures[fingerprint] = (count, self.clock())
        if count >= self.quarantine_threshold:
            logger.warning(
                "Approval quarantine: fingerprint %s failed %s times (backoff %.0fs)",
                fingerprint,
                count,
                self.backoff_seconds(count),
            )
        return count

    def record_success(self, fingerprint: str) -> None:
        """Reset the failure counter after a granted execution."""
        self._failures.pop(fingerprint, None)

    def failures(self, fingerprint: str) -> int:
        return self._failures.get(fingerprint, (0, 0.0))[0]

    def backoff_seconds(self, failure_count: int) -> float:
        exponent = max(0, failure_count - self.quarantine_threshold)
        return min(
            self.base_backoff_seconds * (2**exponent), self.max_backoff_seconds
        )

    def quarantine_state(self, fingerprint: str) -> tuple[bool, float]:
        """``(quarantined, retry_after_seconds)`` for a fingerprint."""
        entry = self._failures.get(fingerprint)
        if entry is None:
            return (False, 0.0)
        count, last = entry
        if count < self.quarantine_threshold:
            return (False, 0.0)
        remaining = last + self.backoff_seconds(count) - self.clock()
        if remaining > 0:
            return (True, remaining)
        return (False, 0.0)

    # ---- maintenance ----------------------------------------------------------

    def purge_expired(self) -> int:
        now = self.clock()
        expired = [fp for fp, exp in self._grants.items() if exp <= now]
        for fp in expired:
            del self._grants[fp]
        return len(expired)

    def stats(self) -> dict:
        return {
            "active_grants": len(self._grants),
            "quarantined": sum(
                1 for fp in self._failures if self.quarantine_state(fp)[0]
            ),
        }


class ApprovalNotifier:
    """Approval notifications: systemd journal + optional webhook (LB-02).

    Journal side = structured logging (the systemd unit ships stdout to the
    journal). Webhook side = a short-timeout JSON POST for Telegram bridges /
    Captain push. Notification failures are logged and swallowed: alerts must
    never break the governance flow (effects stay fail-closed regardless).
    """

    def __init__(
        self,
        webhook_url: str = "",
        enabled: bool = True,
        timeout_seconds: float = 5.0,
    ):
        self.webhook_url = webhook_url
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds

    def notify_request(
        self, approval_id: str, action_plan: ActionPlan, reason: str
    ) -> None:
        if not self.enabled:
            return
        logger.info(
            "approval_requested approval_id=%s action_id=%s tool=%s reason=%s",
            approval_id,
            action_plan.action_id,
            action_plan.tool_name or "unknown",
            reason,
        )
        self._post(
            {
                "event": "approval_requested",
                "approval_id": approval_id,
                "action_id": action_plan.action_id,
                "tool_name": action_plan.tool_name,
                "reason": reason,
                "timestamp": datetime.now(UTC).isoformat(),
            }
        )

    def notify_resolution(
        self, approval_id: str, approved: bool, note: str, source: str
    ) -> None:
        if not self.enabled:
            return
        logger.info(
            "approval_resolved approval_id=%s approved=%s source=%s note=%s",
            approval_id,
            approved,
            source,
            note,
        )
        self._post(
            {
                "event": "approval_resolved",
                "approval_id": approval_id,
                "approved": bool(approved),
                "note": note,
                "source": source,
                "timestamp": datetime.now(UTC).isoformat(),
            }
        )

    def _post(self, payload: dict) -> None:
        if not self.webhook_url:
            return
        try:
            request = urllib.request.Request(
                self.webhook_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(
                request, timeout=self.timeout_seconds
            ) as response:
                response.read()
        except Exception as exc:
            logger.warning(
                "Approval webhook notification failed (%s): %s", self.webhook_url, exc
            )


# ============================================================================
# APPROVAL QUEUE (deliverable 4.9.4)
# ============================================================================


class ApprovalQueueFull(RuntimeError):
    """Raised when the pending-approval queue is at capacity (fail-closed)."""


class ApprovalQueue:
    """Queue for human approval of high-risk actions (REVERSIBLE_HARD/IRREVERSIBLE).

    Persistence holds ONLY serializable request data. asyncio futures are
    runtime state of the requesting process — they cannot cross a process
    boundary, so they live in a separate in-memory map (FIX-021). On restart,
    loaded entries are orphans: they never crash and are fail-closed-expired
    by ``cleanup_expired()``.
    """

    def __init__(self, config: EffectGatewayConfig):
        self.config = config
        self._pending: dict[str, dict] = {}
        self._futures: dict[str, asyncio.Future] = {}
        self._load()

    def _load(self) -> None:
        """Load approval queue from disk (best-effort; corrupt => empty)."""
        if self.config.approval_queue_path.exists():
            try:
                with open(self.config.approval_queue_path) as f:
                    self._pending = json.load(f)
                for entry in self._pending.values():
                    entry.pop("future", None)  # legacy migration safety
            except Exception:
                self._pending = {}

    def _save(self) -> None:
        """Atomically save the serializable queue (no futures on disk)."""
        try:
            self.config.approval_queue_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.config.approval_queue_path.with_suffix(".json.tmp")
            with open(tmp, "w") as f:
                json.dump(self._pending, f, indent=2)
            tmp.replace(self.config.approval_queue_path)
        except Exception as e:
            logger.warning("Failed to save approval queue: %s", e)

    def request_approval(
        self, grant: ExecutionGrant, reason: str
    ) -> tuple[str, asyncio.Future]:
        """Request approval for an action. Returns ``(approval_id, future)``."""
        if len(self._pending) >= self.config.max_pending_approvals:
            raise ApprovalQueueFull(
                f"approval queue full ({self.config.max_pending_approvals} pending)"
            )

        approval_id = str(uuid.uuid4())[:8]
        future: asyncio.Future = asyncio.Future()

        self._pending[approval_id] = {
            "grant_id": grant.grant_id,
            "action_plan": grant.action_plan.to_dict(),
            # LB-02: lossless plan + fingerprint — enough to re-execute the
            # action after a human resolves it (to_dict() is audit-only).
            "tool_name": grant.action_plan.tool_name,
            "fingerprint": _approval_fingerprint(grant.action_plan),
            "action_plan_full": _plan_full_dict(grant.action_plan),
            "reason": reason,
            "requested_at": datetime.now(UTC).isoformat(),
        }
        # Future is runtime-only state — never persisted (FIX-021).
        self._futures[approval_id] = future
        self._save()

        logger.info("Approval requested: %s for %s", approval_id, grant.action_plan.action_id)
        return approval_id, future

    def approve(self, approval_id: str, approved: bool, note: str = "") -> bool:
        """Resolve an approval request.

        Same-process: wakes the waiting future. Cross-process/restart (entry
        loaded from disk, no live future): the resolution is recorded and the
        request consumed, but nothing can be executed — the requesting process
        is gone. Never crashes (FIX-021).
        """
        if approval_id not in self._pending:
            return False

        self._pending.pop(approval_id)
        future = self._futures.pop(approval_id, None)

        if future is not None and not future.done():
            future.set_result(
                {"approved": approved, "note": note, "resolved_at": datetime.now(UTC).isoformat()}
            )
        else:
            logger.warning(
                "Approval %s resolved but has no live waiter (orphan after restart?) "
                "— recorded, action not executable",
                approval_id,
            )

        self._save()
        logger.info("Approval %s: %s", approval_id, "approved" if approved else "denied")
        return True

    def get_pending(self) -> list[dict]:
        """Get all pending approvals (serializable view)."""
        return [
            {
                "approval_id": aid,
                "grant_id": entry["grant_id"],
                "action_id": entry["action_plan"]["action_id"],
                "reason": entry["reason"],
                "requested_at": entry["requested_at"],
            }
            for aid, entry in self._pending.items()
        ]

    def get_entry(self, approval_id: str) -> dict | None:
        """Raw persisted entry for an approval id (LB-02 inspection)."""
        return self._pending.get(approval_id)

    def has_live_future(self, approval_id: str) -> bool:
        """True when this process still holds a waiter for the request."""
        future = self._futures.get(approval_id)
        return future is not None and not future.done()

    def resolve(
        self,
        approval_id: str,
        approved: bool,
        note: str = "",
        resolved_by: str = "cli",
    ) -> bool:
        """Record a human resolution ON DISK without popping the entry.

        Cross-process path (LB-02): the CLI — a separate process — writes
        ``resolution`` into the queue file; the daemon picks it up via
        :meth:`reconcile_resolutions`. Live futures in THIS process are not
        woken here; use :meth:`approve` (or ``EffectGateway.resolve_approval``)
        for in-process resolution.
        """
        entry = self._pending.get(approval_id)
        if entry is None:
            return False
        entry["resolution"] = {
            "approved": bool(approved),
            "note": note,
            "resolved_at": datetime.now(UTC).isoformat(),
            "resolved_by": resolved_by,
        }
        self._save()
        logger.info(
            "Approval %s resolution recorded on disk: %s (by %s)",
            approval_id,
            "approved" if approved else "denied",
            resolved_by,
        )
        return True

    def reconcile_resolutions(self) -> tuple[list[dict], list[str]]:
        """Pick up disk resolutions written by other processes (LB-02).

        The CLI (a separate process) writes ``resolution`` into the queue
        FILE, so the latest disk state is reloaded first — best-effort: a
        corrupt or missing file never wipes in-memory queue state. Futures
        whose entries vanished from disk (consumed by another reconciler)
        are resolved fail-closed so blocking waiters never hang.

        Returns ``(resolved, denied_ids)`` where each element of ``resolved``
        is ``{"approval_id", "approved", "note", "resolved_by", "entry"}``
        (``entry`` = the full persisted record incl. ``action_plan_full``).
        Live futures, if any, are woken; resolved entries are popped from the
        queue. Idempotent: resolved entries never appear twice.
        """
        # Cross-process reload (see docstring).
        if self.config.approval_queue_path.exists():
            try:
                with open(self.config.approval_queue_path) as f:
                    disk = json.load(f)
                if isinstance(disk, dict):
                    self._pending = disk
                    for entry in self._pending.values():
                        entry.pop("future", None)  # legacy migration safety
            except Exception as exc:
                logger.warning(
                    "Approval queue reload failed (continuing with memory): %s", exc
                )

        # Futures orphaned by an external consumer: resolve fail-closed.
        for approval_id in list(self._futures):
            future = self._futures[approval_id]
            if approval_id not in self._pending and not future.done():
                future.set_result(
                    {"approved": False, "note": "resolved elsewhere", "timeout": False}
                )
            if approval_id not in self._pending:
                self._futures.pop(approval_id, None)

        resolved: list[dict] = []
        denied_ids: list[str] = []
        changed = False
        for approval_id, entry in list(self._pending.items()):
            resolution = entry.get("resolution")
            if not isinstance(resolution, dict):
                continue
            self._pending.pop(approval_id)
            future = self._futures.pop(approval_id, None)
            approved = bool(resolution.get("approved", False))
            note = str(resolution.get("note", ""))
            if future is not None and not future.done():
                future.set_result(
                    {
                        "approved": approved,
                        "note": note,
                        "resolved_at": resolution.get("resolved_at"),
                    }
                )
            resolved.append(
                {
                    "approval_id": approval_id,
                    "approved": approved,
                    "note": note,
                    "resolved_by": str(resolution.get("resolved_by", "cli")),
                    "entry": entry,
                }
            )
            if not approved:
                denied_ids.append(approval_id)
            changed = True
        if changed:
            self._save()
        return resolved, denied_ids

    def expire_stale(self, max_age_seconds: float) -> list[tuple[str, dict]]:
        """Fail-closed TTL expiry (LB-02): pop + deny requests older than TTL.

        Returns ``(approval_id, entry)`` pairs so the caller can record the
        failure in the gate cache (quarantine accounting) and notify.
        """
        now = datetime.now(UTC)
        expired: list[tuple[str, dict]] = []
        for aid, entry in list(self._pending.items()):
            try:
                requested = datetime.fromisoformat(entry["requested_at"].replace("Z", "+00:00"))
                if requested.tzinfo is None:  # naive stamps are assumed UTC
                    requested = requested.replace(tzinfo=UTC)
            except (ValueError, KeyError, AttributeError, TypeError):
                expired.append((aid, entry))  # unparseable age = fail-closed
                continue
            if (now - requested).total_seconds() > max_age_seconds:
                expired.append((aid, entry))

        for aid, entry in expired:
            self._pending.pop(aid, None)
            future = self._futures.pop(aid, None)
            if future is not None and not future.done():
                future.set_result({"approved": False, "note": "expired", "timeout": True})

        if expired:
            self._save()
        return expired

    def cleanup_expired(self, max_age_seconds: float = 3600.0) -> int:
        """Remove expired approval requests (fail-closed deny).

        Compat wrapper over :meth:`expire_stale` (returns the count).
        """
        return len(self.expire_stale(max_age_seconds))


# ============================================================================
# RESOURCE BUDGET (deliverable 4.9.5)
# ============================================================================


class ResourceBudget:
    """Per-tick + daily resource budget tracking (CPU, memory, network, tokens).

    ``check_budget()`` is called BEFORE execution; ``consume()`` AFTER a
    GRANTED result. ``begin_tick()`` is called by the runtime at tick start
    (Phase 4.15 ACTIVATE wiring) and resets the per-tick counters.
    """

    def __init__(self, config: EffectGatewayConfig, tick_weighted_budget: float | None = None):
        self.config = config
        #: Weighted-total tick budget — tools.yaml ``policies.tick_resource_budget``
        #: wins over the dataclass default when provided (single source, G1 §8).
        self.tick_weighted_budget = (
            tick_weighted_budget
            if tick_weighted_budget is not None
            else config.tick_weighted_budget
        )
        self._tick_usage: dict[str, float] = {}
        self._daily_usage: dict[str, float] = {}
        self._last_reset = datetime.now(UTC).date()
        self._tick_id: int = 0

    # ---- tick scoping ------------------------------------------------------

    def begin_tick(self) -> None:
        """Reset per-tick counters (runtime calls this at tick start)."""
        self._tick_usage = {}
        self._tick_id += 1
        self._reset_daily_if_new_day()

    @property
    def tick_id(self) -> int:
        return self._tick_id

    def _reset_daily_if_new_day(self) -> None:
        today = datetime.now(UTC).date()
        if today != self._last_reset:
            self._daily_usage = {}
            self._last_reset = today

    # ---- budget checks -----------------------------------------------------

    def check_budget(self, cost: ResourceCost) -> tuple[bool, str | None]:
        """Check whether *cost* fits within the remaining tick + daily budgets."""
        self._reset_daily_if_new_day()

        tick_checks = (
            ("cpu_seconds", cost.cpu_seconds, self.config.tick_cpu_seconds),
            ("memory_mb", cost.memory_mb, self.config.tick_memory_mb),
            ("network_bytes", cost.network_bytes, float(self.config.tick_network_bytes)),
            ("token_count", cost.token_count, float(self.config.tick_token_count)),
            ("weighted_total", cost.total_weight(), self.tick_weighted_budget),
        )
        for dimension, amount, limit in tick_checks:
            used = self._tick_usage.get(dimension, 0.0)
            if used + amount > limit:
                return (
                    False,
                    f"tick {dimension} budget exceeded: "
                    f"{used + amount:.2f}/{limit:.2f}",
                )

        daily_checks = (
            ("tokens", cost.token_count, self.config.daily_token_budget),
            ("api_calls", cost.api_calls, self.config.daily_api_call_budget),
            ("cpu_seconds", cost.cpu_seconds, self.config.daily_cpu_seconds_budget),
        )
        for dimension, amount, limit in daily_checks:
            used = self._daily_usage.get(dimension, 0.0)
            if used + amount > limit:
                return (
                    False,
                    f"daily {dimension} budget exceeded: {used + amount:.2f}/{limit:.2f}",
                )

        return True, None

    # ---- consumption -------------------------------------------------------

    def consume(self, cost: ResourceCost) -> None:
        """Consume budget for an executed (GRANTED) action — tick + daily."""
        self._reset_daily_if_new_day()
        tick_dimensions = {
            "cpu_seconds": cost.cpu_seconds,
            "memory_mb": cost.memory_mb,
            "network_bytes": cost.network_bytes,
            "token_count": cost.token_count,
            "weighted_total": cost.total_weight(),
        }
        for dimension, amount in tick_dimensions.items():
            self._tick_usage[dimension] = self._tick_usage.get(dimension, 0.0) + amount

        self._daily_usage["tokens"] = self._daily_usage.get("tokens", 0) + cost.token_count
        self._daily_usage["api_calls"] = (
            self._daily_usage.get("api_calls", 0) + cost.api_calls
        )
        self._daily_usage["cpu_seconds"] = (
            self._daily_usage.get("cpu_seconds", 0.0) + cost.cpu_seconds
        )
        self._daily_usage["network_bytes"] = (
            self._daily_usage.get("network_bytes", 0) + cost.network_bytes
        )
        self._daily_usage["memory_mb"] = self._daily_usage.get("memory_mb", 0.0) + cost.memory_mb

    def consume_tokens(self, token_count: int, api_calls: int = 1) -> None:
        """Consume token/api budget directly (actual LLM usage reporting)."""
        self._reset_daily_if_new_day()
        self._daily_usage["tokens"] = self._daily_usage.get("tokens", 0) + token_count
        self._daily_usage["api_calls"] = self._daily_usage.get("api_calls", 0) + api_calls
        self._tick_usage["token_count"] = self._tick_usage.get("token_count", 0.0) + token_count

    def get_tick_usage(self) -> dict[str, float]:
        """Current per-tick usage snapshot."""
        return dict(self._tick_usage)

    def get_daily_usage(self) -> dict[str, float]:
        """Current daily usage snapshot."""
        self._reset_daily_if_new_day()
        return dict(self._daily_usage)


# ============================================================================
# EFFECT GATEWAY (deliverables 4.9.1 / 4.9.2 / 4.9.6)
# ============================================================================

#: Phase 4.10 reversibility classes requiring human approval (task §4.9.4:
#: "async approval for REVERSIBLE_HARD / IRREVERSIBLE tools").
APPROVAL_REVERSIBILITY_CLASSES = frozenset({"reversible_hard", "irreversible"})

#: Class rank order for escalation checks (soft < hard < irreversible).
_REVERSIBILITY_RANK = {"reversible_soft": 0, "reversible_hard": 1, "irreversible": 2}

#: Fallback mapping for the Phase 4.10 taxonomy when the canonical bridge
#: (``tool_registry.reversibility_class``) is not importable — e.g. a tree
#: predating 4.10. Semantically identical to REVERSIBILITY_CLASS_MAP so the
#: gateway behaves the same before and after 4.10 lands.
_LEGACY_REVERSIBILITY_CLASS = {
    "fully_reversible": "reversible_soft",
    "partially_reversible": "reversible_soft",
    "compensable": "reversible_hard",
    "irreversible": "irreversible",
    "reversible_soft": "reversible_soft",
    "reversible_hard": "reversible_hard",
}


def _reversibility_class_value(level: Any) -> str:
    """Resolve a reversibility level onto the Phase 4.10 class taxonomy.

    Prefers the canonical bridge (``tool_registry.reversibility_class``,
    Phase 4.10) when present; falls back to the same mapping semantics on any
    import/attribute failure. Fail-closed: anything unresolvable classifies as
    ``irreversible`` (approval required downstream).
    """
    try:
        from autonomy_core.governance.tool_registry import reversibility_class

        return reversibility_class(level).value
    except Exception:
        key = level.value if hasattr(level, "value") else str(level)
        return _LEGACY_REVERSIBILITY_CLASS.get(key, "irreversible")


class EffectGateway:
    """Single execution path for all effects (no bypass).

    Flow (fail-closed at every stage):
    1. Validate action plan against ToolRegistry (policy, param schema)
    2. Evaluate ThreeFilter — FAIL => REJECTED, effect NOT executed
    3. Check per-tick ResourceBudget
    4. Approval gate for REVERSIBLE_HARD/IRREVERSIBLE tools (ApprovalQueue)
    5. Execute via HermesToolExecutor with timeout (kill switch)
    6. Consume budget on success; audit-log + Hindsight-persist every outcome
    """

    def __init__(
        self,
        config: EffectGatewayConfig | None = None,
        registry: ToolRegistry | None = None,
        three_filter: ThreeFilter | None = None,
        tool_executor: HermesToolExecutor | None = None,
        hindsight_retain: Callable[[dict], None] | None = None,
        gate_cache: ApprovalGateCache | None = None,
        notifier: ApprovalNotifier | None = None,
    ):
        self.config = config or EffectGatewayConfig()
        self.registry = registry if registry is not None else get_tool_registry()
        # A gateway-scoped ThreeFilter keeps the A07 gate cache with the owner
        # of the execution path (injected instances win, for tests/integration).
        self.three_filter = (
            three_filter if three_filter is not None else ThreeFilter(self.registry)
        )
        self.tool_executor = (
            tool_executor if tool_executor is not None else HermesToolExecutor()
        )
        self.approval_queue = ApprovalQueue(self.config)
        # LB-02: approval decision cache + quarantine (injectable for tests)
        self.gate_cache = (
            gate_cache
            if gate_cache is not None
            else ApprovalGateCache(
                grant_ttl_seconds=self.config.approval_grant_ttl_seconds,
                quarantine_threshold=self.config.approval_quarantine_threshold,
                base_backoff_seconds=(
                    self.config.approval_quarantine_base_backoff_seconds
                ),
                max_backoff_seconds=(
                    self.config.approval_quarantine_max_backoff_seconds
                ),
            )
        )
        self.notifier = (
            notifier
            if notifier is not None
            else ApprovalNotifier(
                webhook_url=self.config.approval_webhook_url,
                enabled=self.config.approval_notify,
            )
        )

        # tools.yaml policies.tick_resource_budget is the single source for the
        # weighted per-tick budget (G1 §8 / ToolPolicyRegistry decision).
        policies = self.registry.get_policies()
        weighted = policies.get("tick_resource_budget")
        self.resource_budget = ResourceBudget(
            self.config,
            tick_weighted_budget=float(weighted) if weighted is not None else None,
        )

        self.hindsight_retain = hindsight_retain
        self._audit_log: list[dict] = []
        self._hindsight_pending: list[dict] = []

    # ------------------------------------------------------------------ execute

    async def execute(self, action_plan: ActionPlan, state: Any = None) -> ExecutionResult:
        """Execute an action plan through the single governed path.

        ``state`` is the live system state (read-only here; reserved for the
        invariant sentinel wired in Phase 4.15). Returns an ``ExecutionResult``
        — the gateway never raises for governance outcomes.
        """
        start_time = time.time()
        correlation_id = uuid.uuid4().hex[:12]

        audit: dict[str, Any] = {
            "correlation_id": correlation_id,
            "action_id": action_plan.action_id,
            "action_type": (
                action_plan.action_type.value
                if isinstance(action_plan.action_type, StrEnum)
                else str(action_plan.action_type)
            ),
            "coupling_type": str(action_plan.coupling_type),
            "tool_name": action_plan.tool_name,
            "timestamp": datetime.now(UTC).isoformat(),
            "state_provided": state is not None,
        }

        try:
            # -- 1. ToolRegistry policy validation (fail-closed) -------------
            tool_spec = self._resolve_tool_spec(action_plan)
            is_valid, policy_error = self.registry.validate_action(action_plan)
            if not is_valid:
                return self._finish_denied(
                    audit,
                    action_plan,
                    correlation_id,
                    start_time,
                    reason="policy_violation",
                    error=f"Policy violation: {policy_error}",
                )

            # -- 2. ThreeFilter (fail-closed; G1 §3, PHASE4_KANBAN.md §278) --
            tf_result: ThreeFilterResult = self.three_filter.evaluate(action_plan)
            audit["three_filter"] = tf_result.to_dict()
            if tf_result.overall == FilterVerdict.FAIL:
                # Fail-closed: effect NOT executed. Logged + Hindsight-persisted
                # with confidence_boost_exclusion=True.
                reasons = "; ".join(
                    f"{r.filter_name}: {r.reason}"
                    for r in (tf_result.carroll, tf_result.sheckley1, tf_result.sheckley2)
                )
                return self._finish_denied(
                    audit,
                    action_plan,
                    correlation_id,
                    start_time,
                    status=ExecutionStatus.REJECTED,
                    reason="three_filter_rejected",
                    error=f"ThreeFilter rejected: {reasons}",
                    three_filter=tf_result,
                )
            if tf_result.overall == FilterVerdict.DEFER:
                return self._finish_denied(
                    audit,
                    action_plan,
                    correlation_id,
                    start_time,
                    reason="three_filter_defer",
                    error="ThreeFilter deferred this action to a later tick",
                    three_filter=tf_result,
                )

            # -- 3. Resource budget (per tick) --------------------------------
            effective_cost = self._effective_cost(action_plan, tool_spec)
            budget_ok, budget_error = self.resource_budget.check_budget(effective_cost)
            if not budget_ok:
                return self._finish_denied(
                    audit,
                    action_plan,
                    correlation_id,
                    start_time,
                    reason="budget_exceeded",
                    error=f"Budget exceeded: {budget_error}",
                    three_filter=tf_result,
                )

            # -- 4. Approval gate (REVERSIBLE_HARD / IRREVERSIBLE, ASK verdict)
            approval_needed = tf_result.overall == FilterVerdict.ASK or self._approval_required(
                action_plan, tool_spec
            )
            if approval_needed:
                denied = await self._run_approval_gate(
                    audit, action_plan, correlation_id, start_time, tf_result
                )
                if denied is not None:
                    return denied

            # -- 5. Execute via the Hermes bridge (in-process, G1 §2) --------
            if not self.tool_executor.available:
                return self._finish_denied(
                    audit,
                    action_plan,
                    correlation_id,
                    start_time,
                    reason="executor_unavailable",
                    error=(
                        "executor_unavailable: Hermes tool library not importable "
                        "in this runtime (fail-closed, no bypass)"
                    ),
                    three_filter=tf_result,
                )

            timeout = min(
                action_plan.sandbox.max_duration_seconds or self.config.default_timeout_seconds,
                self.config.max_timeout_seconds,
            )
            audit["execution_start"] = datetime.now(UTC).isoformat()
            audit["timeout_seconds"] = timeout

            try:
                exec_out = await asyncio.wait_for(
                    self.tool_executor.execute_async(
                        action_plan.tool_name, dict(action_plan.params)
                    ),
                    timeout=timeout,
                )
            except TimeoutError:
                # Kill switch: the gateway stops waiting; the tool thread winds
                # down on its own (T4.1 semantics).
                logger.warning(
                    "Action %s timed out after %.1fs", action_plan.action_id, timeout
                )
                return self._finish_denied(
                    audit,
                    action_plan,
                    correlation_id,
                    start_time,
                    status=ExecutionStatus.TIMEOUT,
                    reason="execution_timeout",
                    error=f"Execution timeout after {timeout}s",
                    three_filter=tf_result,
                )

            if not exec_out.get("success", False):
                err = str(exec_out.get("error") or "executor reported failure")
                logger.warning("Executor failure for %s: %s", action_plan.action_id, err)
                return self._finish_denied(
                    audit,
                    action_plan,
                    correlation_id,
                    start_time,
                    status=ExecutionStatus.ERROR,
                    reason="executor_failure",
                    error=err,
                    three_filter=tf_result,
                )

            # -- 6. GRANTED: consume budget, finalize audit + Hindsight ------
            actual_cost = self._actual_cost(effective_cost, exec_out)
            self.resource_budget.consume(actual_cost)
            # LB-02: a granted execution clears any quarantine counter for
            # this action's fingerprint (the human-decision streak is over).
            self.gate_cache.record_success(_approval_fingerprint(action_plan))

            duration = time.time() - start_time
            audit.update(
                {
                    "status": ExecutionStatus.GRANTED.value,
                    "duration_seconds": duration,
                    "resource_used": actual_cost.total_weight(),
                    "output_summary": str(exec_out.get("output"))[:200],
                }
            )
            result = ExecutionResult(
                correlation_id=correlation_id,
                action_id=action_plan.action_id,
                status=ExecutionStatus.GRANTED,
                output=exec_out.get("output"),
                duration_seconds=duration,
                resource_used=actual_cost,
                effects_applied=list(action_plan.effects),
                three_filter=tf_result.to_dict(),
                metadata=dict(exec_out.get("metadata") or {}),
            )
            self._persist(audit, result)
            return result

        except Exception as e:
            logger.error("Effect gateway error for %s: %s", action_plan.action_id, e)
            return self._finish_denied(
                audit,
                action_plan,
                correlation_id,
                start_time,
                status=ExecutionStatus.ERROR,
                reason="gateway_error",
                error=f"{type(e).__name__}: {e}",
            )

    # ------------------------------------------------------------ approval gate

    async def _run_approval_gate(
        self,
        audit: dict,
        action_plan: ActionPlan,
        correlation_id: str,
        start_time: float,
        tf_result: ThreeFilterResult | None,
    ) -> ExecutionResult | None:
        """Queue/await human approval. Returns a terminal result, or None to proceed."""
        reason_parts = [
            f"reversibility={action_plan.reversibility.level.value}",
            f"tool={action_plan.tool_name or 'unknown'}",
        ]
        if tf_result is not None and tf_result.overall == FilterVerdict.ASK:
            reason_parts.append("three_filter=ASK")
        reason = (
            f"Action {action_plan.action_id} requires approval: " + ", ".join(reason_parts)
        )

        grant = ExecutionGrant(
            grant_id=correlation_id,
            action_plan=action_plan,
            state_version=int(audit.get("state_version", 0)),
        )

        # -- LB-02: fingerprint-keyed gate cache --------------------------
        # 1) Quarantine: repeated failed approvals for this exact action are
        #    denied without re-queuing (exponential backoff, config-driven).
        fingerprint = _approval_fingerprint(action_plan)
        audit["approval_fingerprint"] = fingerprint
        quarantined, retry_after = self.gate_cache.quarantine_state(fingerprint)
        if quarantined:
            return self._finish_denied(
                audit,
                action_plan,
                correlation_id,
                start_time,
                reason="approval_quarantined",
                error=(
                    f"Action quarantined after "
                    f"{self.gate_cache.failures(fingerprint)} failed approvals; "
                    f"retry in {retry_after:.0f}s"
                ),
                three_filter=tf_result,
            )
        # 2) Cached human grant: this exact action was already approved
        #    (in-process handler or CLI + reconcile). Consume the single-use
        #    grant and proceed — the approved effect continues without
        #    asking a second time.
        if self.gate_cache.consume_grant(fingerprint):
            audit["approval_grant"] = "cached"
            logger.info(
                "Approval grant consumed from cache for action %s",
                action_plan.action_id,
            )
            return None

        try:
            approval_id, future = self.approval_queue.request_approval(grant, reason)
        except ApprovalQueueFull as e:
            # Fail-closed: no capacity to ask = deny.
            return self._finish_denied(
                audit,
                action_plan,
                correlation_id,
                start_time,
                reason="approval_queue_full",
                error=str(e),
                three_filter=tf_result,
            )

        audit["approval_id"] = approval_id
        self.notifier.notify_request(approval_id, action_plan, reason)

        if not self.config.approval_blocking:
            # Never block the tick: the request stays pending; a human grants
            # or expires it later, then the action re-runs through the gateway.
            return self._finish_denied(
                audit,
                action_plan,
                correlation_id,
                start_time,
                status=ExecutionStatus.PENDING_APPROVAL,
                reason="approval_required_pending",
                error=f"Approval required ({approval_id}); request queued",
                three_filter=tf_result,
            )

        try:
            approval_result = await asyncio.wait_for(
                future, timeout=self.config.approval_timeout_seconds
            )
        except TimeoutError:
            audit.update({"status": ExecutionStatus.TIMEOUT.value, "reason": "approval_timeout"})
            result = ExecutionResult(
                correlation_id=correlation_id,
                action_id=action_plan.action_id,
                status=ExecutionStatus.TIMEOUT,
                error="Approval timeout",
                duration_seconds=time.time() - start_time,
                three_filter=tf_result.to_dict() if tf_result else None,
            )
            self._persist(audit, result)
            return result

        if not approval_result.get("approved", False):
            audit.update(
                {
                    "status": ExecutionStatus.DENIED.value,
                    "reason": "approval_denied",
                    "note": approval_result.get("note", ""),
                }
            )
            result = ExecutionResult(
                correlation_id=correlation_id,
                action_id=action_plan.action_id,
                status=ExecutionStatus.DENIED,
                error=f"Approval denied: {approval_result.get('note', 'no reason')}",
                duration_seconds=time.time() - start_time,
                three_filter=tf_result.to_dict() if tf_result else None,
            )
            self._persist(audit, result)
            return result

        audit["approval_result"] = "approved"
        return None  # approved — proceed to execution

    # ------------------------------------------------- LB-02: resolution API

    def resolve_approval(
        self,
        approval_id: str,
        approved: bool,
        note: str = "",
        resolved_by: str = "hermes",
    ) -> bool:
        """In-process handler: resolve a pending approval WITHOUT restart.

        Wakes a blocking-mode waiter when present; otherwise consumes the
        queued request. Either way the decision lands in the gate cache —
        a single-use grant (approved) or a quarantine failure (denied) — so
        the next run of the same action proceeds or is quarantined
        accordingly. This is the ``autonomy_core.effect_gateway`` side of the
        Hermes bridge: the Hermes runtime calls it (directly or via the
        module-level :func:`resolve_approval`) when a human answers through
        an in-process channel.
        """
        entry = self.approval_queue.get_entry(approval_id)
        if entry is None:
            return False
        ok = self.approval_queue.approve(approval_id, approved, note)
        if not ok:
            return False
        fingerprint = entry.get("fingerprint", "")
        if not fingerprint and entry.get("action_plan_full"):
            fingerprint = _approval_fingerprint(
                action_plan_from_full_dict(entry["action_plan_full"])
            )
        if approved:
            if fingerprint:
                self.gate_cache.grant(fingerprint)
        elif fingerprint:
            self.gate_cache.record_failure(fingerprint)
        self.notifier.notify_resolution(approval_id, approved, note, resolved_by)
        return True

    def process_pending_approvals(self) -> list[ActionPlan]:
        """Reconcile cross-process resolutions + TTL expiry (LB-02).

        The runtime calls this at tick start (``tick.py`` ``_tick_loop``) so
        human decisions made through the CLI — a separate process — take
        effect without a restart:

        * disk resolutions are picked up; approvals become single-use grants
          and the rebuilt ActionPlans are RETURNED (the runtime may re-run
          them through ``execute()`` — the grant carries them past the gate);
        * denials and TTL expirations feed the quarantine backoff;
        * every decision is notified (journal + webhook).
        """
        approved_plans: list[ActionPlan] = []
        resolved, _denied_ids = self.approval_queue.reconcile_resolutions()
        for item in resolved:
            entry = item["entry"]
            fingerprint = entry.get("fingerprint", "")
            if item["approved"]:
                if fingerprint:
                    self.gate_cache.grant(fingerprint)
                full = entry.get("action_plan_full")
                if full:
                    try:
                        approved_plans.append(action_plan_from_full_dict(full))
                    except Exception as exc:
                        logger.warning(
                            "Cannot rebuild approved plan %s: %s",
                            item["approval_id"],
                            exc,
                        )
            elif fingerprint:
                self.gate_cache.record_failure(fingerprint)
            self.notifier.notify_resolution(
                item["approval_id"],
                item["approved"],
                item["note"],
                item["resolved_by"],
            )

        for approval_id, entry in self.approval_queue.expire_stale(
            self.config.approval_request_ttl_seconds
        ):
            fingerprint = entry.get("fingerprint", "")
            if fingerprint:
                self.gate_cache.record_failure(fingerprint)
            self.notifier.notify_resolution(approval_id, False, "expired", "ttl")

        self.gate_cache.purge_expired()
        return approved_plans

    # ------------------------------------------------------------------ helpers

    def _approval_required(self, action_plan: ActionPlan, tool_spec: Any | None) -> bool:
        """REVERSIBLE_HARD/IRREVERSIBLE approval rule (task §4.9.4, tools.yaml).

        Tool-centric: the tool spec's Phase 4.10 reversibility class governs
        (REVERSIBLE_HARD / IRREVERSIBLE => approval). A plan may escalate
        above its tool's class (fail-closed on under-declared reversibility).
        Explicit ``requires_approval`` flags on either side also trigger.
        Fail-closed: a plan whose tool has no registered spec requires approval.
        """
        if tool_spec is None:
            return True
        spec_cls = _reversibility_class_value(tool_spec.reversibility.level)
        plan_cls = _reversibility_class_value(action_plan.reversibility.level)
        spec_rank = _REVERSIBILITY_RANK.get(spec_cls, 2)
        plan_rank = _REVERSIBILITY_RANK.get(plan_cls, 2)
        if spec_rank >= 1:  # REVERSIBLE_HARD / IRREVERSIBLE tool
            return True
        if plan_rank > spec_rank:  # plan escalates beyond the tool's class
            return True
        return bool(
            tool_spec.requires_approval
            or tool_spec.sandbox.require_approval
            or action_plan.sandbox.require_approval
            or action_plan.requires_approval()
        )

    def _resolve_tool_spec(self, action_plan: ActionPlan) -> Any | None:
        """Resolve the tool spec an action plan targets (registry lookup).

        ``tool_name`` wins; otherwise the plan's ``action_type`` is matched
        against the registry (deliverable 4.9.3: spec lookup for
        reversibility, sandbox, resource cost).
        """
        if action_plan.tool_name:
            return self.registry.get(action_plan.tool_name)
        try:
            return self.registry.get_tool_for_action(action_plan.action_type)
        except Exception:
            return None

    @staticmethod
    def _effective_cost(action_plan: ActionPlan, tool_spec: Any | None) -> ResourceCost:
        """Declared plan cost when present, else the tool spec's default cost."""
        if action_plan.resource_cost.total_weight() > 0:
            return action_plan.resource_cost
        if tool_spec is not None:
            return tool_spec.resource_cost
        return action_plan.resource_cost

    @staticmethod
    def _actual_cost(base_cost: ResourceCost, exec_out: dict) -> ResourceCost:
        """Actual cost after execution (A12: real token usage overrides estimate).

        ``base_cost`` is the effective cost used for the budget check (plan
        declaration or tool-spec fallback) — consumption must account for the
        same basis, never a silently different one.
        """
        metadata = exec_out.get("metadata") or {}
        usage = metadata.get("token_usage")
        if usage:
            actual_tokens = usage.get(
                "total_tokens",
                usage.get("completion_tokens", 0) + usage.get("prompt_tokens", 0),
            )
            if actual_tokens:
                return ResourceCost(
                    cpu_seconds=base_cost.cpu_seconds,
                    memory_mb=base_cost.memory_mb,
                    network_bytes=base_cost.network_bytes,
                    token_count=int(actual_tokens),
                    api_calls=base_cost.api_calls,
                )
        return base_cost

    # ---------------------------------------------------------- audit + memory

    def _finish_denied(
        self,
        audit: dict,
        action_plan: ActionPlan,
        correlation_id: str,
        start_time: float,
        *,
        status: ExecutionStatus = ExecutionStatus.DENIED,
        reason: str,
        error: str,
        three_filter: ThreeFilterResult | None = None,
    ) -> ExecutionResult:
        """Terminal non-execution path: audit + Hindsight persist, then return."""
        audit.update(
            {
                "status": status.value,
                "reason": reason,
                "error": error,
                "duration_seconds": time.time() - start_time,
            }
        )
        result = ExecutionResult(
            correlation_id=correlation_id,
            action_id=action_plan.action_id,
            status=status,
            error=error,
            duration_seconds=audit["duration_seconds"],
            three_filter=three_filter.to_dict() if three_filter else None,
            metadata={"reason": reason},
        )
        self._persist(audit, result)
        return result

    def _persist(self, audit: dict, result: ExecutionResult) -> None:
        """Write the audit entry and build/persist the Hindsight payload."""
        result.audit_entry = dict(audit)
        self._audit_log.append(dict(audit))
        self._audit_write(audit)

        payload = self._build_hindsight_payload(audit, result)
        result.hindsight = payload
        if self.hindsight_retain is not None:
            try:
                self.hindsight_retain(payload)
                payload["retained"] = True
            except Exception as e:
                logger.warning("Hindsight retain failed (queued instead): %s", e)
                self._hindsight_pending.append(payload)
        else:
            # Prepared for the Hermes ``hindsight_retain`` tool (eidos
            # convention: persistence methods build the payload; the runtime
            # drains it through the tool system).
            self._hindsight_pending.append(payload)

    def _audit_write(self, audit: dict) -> None:
        path = self.config.audit_log_path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a") as f:
                f.write(json.dumps(audit, default=str) + "\n")
        except Exception as e:
            logger.warning("Failed to write audit log: %s", e)

    def _build_hindsight_payload(self, audit: dict, result: ExecutionResult) -> dict:
        """Structured Hindsight payload (4.9.8): correlation_id + boost exclusion."""
        exclusion = result.confidence_boost_exclusion
        lines = [
            f"EffectGateway execution — {audit.get('timestamp', '')}",
            f"correlation_id: {result.correlation_id}",
            f"action_id: {result.action_id}",
            f"tool: {audit.get('tool_name') or 'n/a'}",
            f"status: {result.status.value}",
            f"reason: {audit.get('reason') or result.error or ''}",
            f"confidence_boost_exclusion: {exclusion}",
        ]
        if result.three_filter:
            lines.append(f"three_filter_overall: {result.three_filter.get('overall')}")
        return {
            "content": "\n".join(lines),
            "tags": [
                "effect_gateway",
                "execution",
                result.status.value,
                datetime.now(UTC).date().isoformat(),
            ],
            "context": self.config.hindsight_context,
            "correlation_id": result.correlation_id,
            "confidence_boost_exclusion": exclusion,
            "retained": False,
        }

    # ------------------------------------------------------------- inspection

    def get_audit_log(self, limit: int = 100) -> list[dict]:
        """Recent audit entries (in-memory ring)."""
        return self._audit_log[-limit:]

    def get_pending_hindsight(self, drain: bool = False) -> list[dict]:
        """Hindsight payloads prepared but not yet retained via the tool system."""
        if drain:
            pending, self._hindsight_pending = self._hindsight_pending, []
            return pending
        return list(self._hindsight_pending)

    def get_metrics(self) -> dict:
        """Gateway metrics for observability (tick profiler / monitor)."""
        return {
            "tick_id": self.resource_budget.tick_id,
            "tick_usage": self.resource_budget.get_tick_usage(),
            "daily_usage": self.resource_budget.get_daily_usage(),
            "pending_approvals": len(self.approval_queue.get_pending()),
            "audit_entries": len(self._audit_log),
            "hindsight_pending": len(self._hindsight_pending),
            "approval_cache": self.gate_cache.stats(),
        }


# ============================================================================
# NO-BYPASS ADAPTER (acceptance: "all effects route through EffectGateway")
# ============================================================================


class GatewayToolExecutor:
    """The only tool-execution adapter the runtime should hold.

    Wraps ``EffectGateway`` so effect-producing callers (tick ACTIVATE step,
    coupling factory effects) physically cannot reach the Hermes bridge
    without passing the full governance chain (A03 pattern, Phase 4.9).
    """

    def __init__(self, gateway: EffectGateway | None = None):
        self.gateway = gateway if gateway is not None else get_effect_gateway()

    async def execute_async(
        self,
        tool_name: str,
        params: dict,
        coupling_type: str = "tactical_A_W",
        action_id: str | None = None,
    ) -> dict:
        """Route one tool effect through the gateway. Returns the executor dict.

        The registered tool spec is the authoritative source for reversibility,
        resource cost and sandbox (deliverable 4.9.3) — the plan inherits them
        so an undeclared effect never silently downgrades governance.
        """
        plan_kwargs: dict = {
            "action_id": action_id or f"gw-{uuid.uuid4().hex[:8]}",
            "action_type": ActionType.TOOL_CALL,
            "coupling_type": coupling_type,
            "tool_name": tool_name,
            "params": dict(params),
        }
        tool_spec = self.gateway.registry.get(tool_name)
        if tool_spec is not None:
            plan_kwargs["reversibility"] = tool_spec.reversibility
            plan_kwargs["resource_cost"] = tool_spec.resource_cost
            plan_kwargs["sandbox"] = tool_spec.sandbox
            plan_kwargs["effects"] = list(tool_spec.default_effects)
        plan = ActionPlan(**plan_kwargs)
        result = await self.gateway.execute(plan)
        if result.status == ExecutionStatus.GRANTED:
            output = result.output
            if isinstance(output, dict) and "output" in output:
                output = output["output"]
            return {"success": True, "output": output, "error": None}
        return {
            "success": False,
            "output": None,
            "error": result.error or result.status.value,
        }

    def execute(
        self,
        tool_name: str,
        params: dict,
        coupling_type: str = "tactical_A_W",
        action_id: str | None = None,
    ) -> dict:
        """Synchronous wrapper (thread-safe even inside a running loop)."""
        coro = self.execute_async(tool_name, params, coupling_type, action_id)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()


# ============================================================================
# GLOBAL INSTANCE
# ============================================================================

_gateway: EffectGateway | None = None


def get_effect_gateway(config: EffectGatewayConfig | None = None) -> EffectGateway:
    """Get the global EffectGateway instance (single execution path)."""
    global _gateway
    if _gateway is None:
        _gateway = EffectGateway(config)
    return _gateway


def reset_effect_gateway() -> None:
    """Reset the global gateway (testing)."""
    global _gateway
    _gateway = None


def resolve_approval(approval_id: str, approved: bool, note: str = "") -> bool:
    """LB-02 in-process Hermes handler for the GLOBAL EffectGateway.

    Hermes-side integrations (tool handlers, agent runtime, monitoring
    hooks) call this to resolve a queued approval in-process: a blocking
    waiter continues immediately; a non-blocking request becomes a
    single-use grant (or a quarantine failure) that the next run consumes.
    No restart required — this is the missing "Hermes bridge" piece of the
    approval flow.
    """
    return get_effect_gateway().resolve_approval(approval_id, approved, note)


__all__ = [
    "ApprovalGateCache",
    "ApprovalNotifier",
    "ApprovalQueue",
    "ApprovalQueueFull",
    "EffectGateway",
    "EffectGatewayConfig",
    "ExecutionGrant",
    "ExecutionResult",
    "ExecutionStatus",
    "GatewayToolExecutor",
    "ResourceBudget",
    "action_plan_from_full_dict",
    "get_effect_gateway",
    "reset_effect_gateway",
    "resolve_approval",
]

"""
Teleological Delivery Scheduler — Future-Letters Integration
"""

import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from eidos_shared.types import (
    DeliveryDecision,
    DeliveryPriority,
    GoalPriority,
    GoalSpec,
    ScheduledDelivery,
    SystemState,
)

from .config import FutureLettersConfig


class TeleologicalDeliveryScheduler:
    """
    Decides WHEN to deliver letters based on teleological state.
    Replaces fixed cron schedule with motive-driven delivery.
    """

    def __init__(self, config: FutureLettersConfig):
        self.config = config
        self._last_delivery: dict[str, datetime] = {}
        self._last_delivered_slot: int | None = None
        self._slot_reset_date: date | None = None
        self._delivery_count = 0
        self._skipped_count = 0
        self._suppressed_count = 0
        self._letter_states: dict[str, DeliveryDecision] = {}
        self._scheduled_deliveries: list[ScheduledDelivery] = []
        self._persistence_path = config.session_context_dir / "scheduled_deliveries.json"
        self._load_scheduled_deliveries()

    def _load_scheduled_deliveries(self) -> None:
        """Load scheduled deliveries from persistence file."""
        if self._persistence_path.exists():
            try:
                with open(self._persistence_path, "r") as f:
                    data = json.load(f)
                self._scheduled_deliveries = [
                    ScheduledDelivery(
                        goal_spec_id=d["goal_spec_id"],
                        letter_type=d["letter_type"],
                        delivery_time=datetime.fromisoformat(d["delivery_time"]),
                        slot=d["slot"],
                        trigger_hash=d["trigger_hash"],
                        priority=DeliveryPriority[d["priority"]],
                        cooldown_remaining_hours=d["cooldown_remaining_hours"],
                        goal_spec=GoalSpec(**d["goal_spec"]) if d.get("goal_spec") else None,
                    )
                    for d in data
                ]
            except Exception:
                self._scheduled_deliveries = []

    def _save_scheduled_deliveries(self) -> None:
        """Save scheduled deliveries to persistence file."""
        try:
            self._persistence_path.parent.mkdir(parents=True, exist_ok=True)
            data = []
            for d in self._scheduled_deliveries:
                goal_spec_data = None
                if d.goal_spec:
                    goal_spec_data = {
                        "id": d.goal_spec.id,
                        "letter_type": d.goal_spec.letter_type,
                        "description": d.goal_spec.description,
                        "motive": d.goal_spec.motive,
                        "priority": d.goal_spec.priority.name,
                        "valence": d.goal_spec.valence,
                        "prers_dimensions": d.goal_spec.prers_dimensions,
                        "estimated_effort": d.goal_spec.estimated_effort,
                        "success_criteria": d.goal_spec.success_criteria,
                        "source": d.goal_spec.source,
                        "trigger_hash": d.goal_spec.trigger_hash,
                        "created_at": d.goal_spec.created_at.isoformat(),
                    }
                data.append({
                    "goal_spec_id": d.goal_spec_id,
                    "letter_type": d.letter_type,
                    "delivery_time": d.delivery_time.isoformat(),
                    "slot": d.slot,
                    "trigger_hash": d.trigger_hash,
                    "priority": d.priority.name,
                    "cooldown_remaining_hours": d.cooldown_remaining_hours,
                    "goal_spec": goal_spec_data,
                })
            with open(self._persistence_path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    def _compute_trigger_hash(self, state: SystemState, letter_type: str) -> str:
        """Compute hash of trigger conditions for idempotency"""
        trigger_data = {
            "letter_type": letter_type,
            "formation_rate": round(state.coupling_formation_rate, 2),
            "ethical_idle": round(state.ethical_A_O_idle_hours, 1),
            "valence_gradients": {k: round(v, 2) for k, v in state.valence_gradients.items()},
            "prediction_error": round(state.prediction_error_rate, 3),
            "leading_motive": state.leading_motive,
        }
        if letter_type == "verification_report":
            trigger_data["verification_completed"] = getattr(state, "verification_completed", False)
        elif letter_type == "meaning_sharing":
            trigger_data["meaning_extracted"] = getattr(state, "meaning_extracted", False)
        elif letter_type == "self_diagnostic":
            trigger_data["ethical_idle_hours"] = round(state.ethical_A_O_idle_hours, 1)

        trigger_str = json.dumps(trigger_data, sort_keys=True)
        return hashlib.sha256(trigger_str.encode()).hexdigest()[:16]

    def _get_or_create_letter_decision(
        self, state: SystemState, decision: DeliveryDecision, now: datetime | None = None
    ) -> DeliveryDecision:
        """Get existing letter decision or create new with letter_id"""
        if now is None:
            now = datetime.now(UTC)
        trigger_hash = self._compute_trigger_hash(state, decision.letter_type)
        letter_id = f"{decision.letter_type}_{trigger_hash}"

        if letter_id in self._letter_states:
            existing = self._letter_states[letter_id]
            if existing.state == "DELIVERED" and decision.letter_type in self._last_delivery:
                elapsed = now - self._last_delivery[decision.letter_type]
                cooldown_hours = self.config.cooldown_hours.get(decision.letter_type, 1.0)
                existing.cooldown_remaining_hours = max(
                    0.0, cooldown_hours - elapsed.total_seconds() / 3600
                )
            # For scheduled deliveries, don't return cached if slot already delivered
            if decision.letter_type == "scheduled" and existing.should_deliver:
                # Re-check if slot is still available
                for slot_idx, scheduled_time in enumerate(self.config.scheduled_times):
                    if self._time_near_scheduled(now.time(), scheduled_time, self.config.window_minutes):
                        if self._last_delivered_slot == slot_idx:
                            # Slot already delivered, return a "no delivery" decision
                            return DeliveryDecision(
                                should_deliver=False,
                                priority=DeliveryPriority.LOW,
                                reason="Slot already delivered",
                                letter_type="scheduled",
                            )
            return existing

        decision.letter_id = letter_id
        decision.trigger_hash = trigger_hash
        decision.state = "PENDING"
        if decision.letter_type in self._last_delivery:
            elapsed = now - self._last_delivery[decision.letter_type]
            cooldown_hours = self.config.cooldown_hours.get(decision.letter_type, 1.0)
            decision.cooldown_remaining_hours = max(
                0.0, cooldown_hours - elapsed.total_seconds() / 3600
            )

        self._letter_states[letter_id] = decision
        return decision

    def should_deliver_now(
        self, system_state: SystemState, now: datetime | None = None
    ) -> DeliveryDecision:
        """Main entry point: decide if a letter should be delivered now."""
        if now is None:
            now = datetime.now(UTC)

        if self._slot_reset_date != now.date():
            self._last_delivered_slot = None
            self._slot_reset_date = now.date()

        critical_decisions = self._check_critical_conditions(system_state)
        if critical_decisions:
            # Filter out critical conditions that are in cooldown
            available = [d for d in critical_decisions if not self._in_cooldown(d.letter_type)]
            if available:
                if len(available) > 1:
                    decision = DeliveryDecision(
                        should_deliver=True,
                        priority=DeliveryPriority.CRITICAL,
                        reason=f"Multiple CRITICAL: {', '.join(d.letter_type for d in available)}",
                        letter_type="multiple_critical",
                        priority_override=GoalPriority.CRITICAL,
                    )
                    return self._get_or_create_letter_decision(system_state, decision, now)
                decision = max(available, key=lambda d: d.priority.value)
                return self._get_or_create_letter_decision(system_state, decision, now)

        priority_check = self._check_priority_conditions(system_state)
        if priority_check:
            return self._get_or_create_letter_decision(system_state, priority_check, now)

        scheduled_check = self._check_scheduled_delivery(now)
        if scheduled_check:
            return self._get_or_create_letter_decision(system_state, scheduled_check, now)

        if self._hours_since_last_delivery() > self.config.max_hours_without_delivery:
            decision = DeliveryDecision(
                should_deliver=True,
                priority=DeliveryPriority.MEDIUM,
                reason=f"Anti-starvation: no delivery in {self.config.max_hours_without_delivery}h",
                letter_type="scheduled",
                priority_override=GoalPriority.MEDIUM,
            )
            return self._get_or_create_letter_decision(system_state, decision, now)

        return DeliveryDecision(
            should_deliver=False,
            priority=DeliveryPriority.LOW,
            reason="No delivery conditions met",
            letter_type="none",
        )

    def _check_critical_conditions(self, state: SystemState) -> list[DeliveryDecision]:
        """Check for CRITICAL delivery conditions"""
        critical = []

        if state.ethical_A_O_idle_hours > 12.0:
            critical.append(
                DeliveryDecision(
                    should_deliver=True,
                    priority=DeliveryPriority.CRITICAL,
                    reason=f"Ethical_A_O idle {state.ethical_A_O_idle_hours:.1f}h > 12h — mandatory self-diagnostic",
                    letter_type="self_diagnostic",
                    priority_override=GoalPriority.CRITICAL,
                )
            )

        if state.coupling_formation_rate < 0.1:
            critical.append(
                DeliveryDecision(
                    should_deliver=True,
                    priority=DeliveryPriority.CRITICAL,
                    reason=f"Critical atrophy: formation_rate {state.coupling_formation_rate:.2f}/hr < 0.1",
                    letter_type="strategic_intervention",
                    priority_override=GoalPriority.CRITICAL,
                )
            )

        return critical

    def _check_priority_conditions(self, state: SystemState) -> DeliveryDecision | None:
        """Check for HIGH/MEDIUM priority delivery conditions"""

        if state.coupling_formation_rate < 0.5:
            if not self._in_cooldown("strategic_perturbation"):
                return DeliveryDecision(
                    should_deliver=True,
                    priority=DeliveryPriority.HIGH,
                    reason=f"Atrophy warning: formation_rate {state.coupling_formation_rate:.2f}/hr < 0.5",
                    letter_type="strategic_perturbation",
                    priority_override=GoalPriority.HIGH,
                )

        negative_valences = sum(1 for v in state.valence_gradients.values() if v < 0)
        if negative_valences >= 2:
            if not self._in_cooldown("valence_recovery"):
                return DeliveryDecision(
                    should_deliver=True,
                    priority=DeliveryPriority.HIGH,
                    reason=f"Valence collapse: {negative_valences} motives negative",
                    letter_type="valence_recovery",
                    priority_override=GoalPriority.HIGH,
                )

        if state.prediction_error_rate > 0.25:
            if not self._in_cooldown("error_pressure_report"):
                return DeliveryDecision(
                    should_deliver=True,
                    priority=DeliveryPriority.HIGH,
                    reason=f"High prediction error: {state.prediction_error_rate:.0%}",
                    letter_type="error_pressure_report",
                    priority_override=GoalPriority.HIGH,
                )

        if getattr(state, "verification_completed", False):
            if not self._in_cooldown("verification_report"):
                return DeliveryDecision(
                    should_deliver=True,
                    priority=DeliveryPriority.MEDIUM,
                    reason="Verification cycle completed",
                    letter_type="verification_report",
                    priority_override=GoalPriority.MEDIUM,
                )

        if getattr(state, "meaning_extracted", False):
            if not self._in_cooldown("meaning_sharing"):
                return DeliveryDecision(
                    should_deliver=True,
                    priority=DeliveryPriority.MEDIUM,
                    reason="Meaning extracted, ready for sharing",
                    letter_type="meaning_sharing",
                    priority_override=GoalPriority.MEDIUM,
                )

        return None

    def _check_scheduled_delivery(self, now: datetime) -> DeliveryDecision | None:
        """Check if it's a scheduled delivery time"""
        current_time = now.time()

        for slot_idx, scheduled_time in enumerate(self.config.scheduled_times):
            if self._time_near_scheduled(current_time, scheduled_time, self.config.window_minutes):
                if self._last_delivered_slot == slot_idx:
                    return None

                self._last_delivered_slot = slot_idx

                if not self._in_cooldown("scheduled"):
                    return DeliveryDecision(
                        should_deliver=True,
                        priority=DeliveryPriority.LOW,
                        reason=f"Scheduled delivery time: {scheduled_time.strftime('%H:%M')} UTC",
                        letter_type="scheduled",
                        priority_override=GoalPriority.LOW,
                    )
        return None

    def _time_near_scheduled(self, now: time, scheduled: time, window_minutes: int = 15) -> bool:
        """Check if current time is within window of scheduled time"""
        now_dt = datetime.combine(datetime.today(), now)
        scheduled_dt = datetime.combine(datetime.today(), scheduled)
        window = timedelta(minutes=window_minutes)
        return abs(now_dt - scheduled_dt) <= window

    def _in_cooldown(self, letter_type: str) -> bool:
        """Check if letter type is in cooldown period"""
        if letter_type not in self._last_delivery:
            return False
        elapsed = datetime.now(UTC) - self._last_delivery[letter_type]
        cooldown_hours = self.config.cooldown_hours.get(letter_type, 1.0)
        return elapsed < timedelta(hours=cooldown_hours)

    def _hours_since_last_delivery(self) -> float:
        """Hours since any letter was delivered"""
        if not self._last_delivery:
            return float("inf")
        last = max(self._last_delivery.values())
        elapsed = datetime.now(UTC) - last
        return elapsed.total_seconds() / 3600

    def record_delivery(self, letter_type: str, decision: DeliveryDecision | None = None) -> None:
        """Record successful delivery for cooldown tracking"""
        self._last_delivery[letter_type] = datetime.now(UTC)
        self._delivery_count += 1

        if self.config.metrics_enabled:
            self._emit_metrics(letter_type, "delivered", decision=decision)

    def record_skipped(
        self, letter_type: str, reason: str, decision: DeliveryDecision | None = None
    ) -> None:
        """Record skipped delivery"""
        self._skipped_count += 1
        if self.config.metrics_enabled:
            self._emit_metrics(letter_type, "skipped", reason, decision=decision)

    def record_suppressed(
        self, letter_type: str, reason: str, decision: DeliveryDecision | None = None
    ) -> None:
        """Record suppressed delivery"""
        self._suppressed_count += 1
        if self.config.metrics_enabled:
            self._emit_metrics(letter_type, "suppressed", reason, decision=decision)

    def _emit_metrics(
        self,
        letter_type: str,
        status: str,
        reason: str = "",
        decision: DeliveryDecision | None = None,
    ) -> None:
        """Emit delivery metrics to JSONL file"""
        try:
            self.config.metrics_path.parent.mkdir(parents=True, exist_ok=True)

            metrics = {
                "timestamp": datetime.now(UTC).isoformat(),
                "letter_type": letter_type,
                "status": status,
                "reason": reason,
                "delivery_count": self._delivery_count,
                "skipped_count": self._skipped_count,
                "suppressed_count": self._suppressed_count,
                "hours_since_last_delivery": self._hours_since_last_delivery(),
                "letter_id": decision.letter_id if decision else None,
                "trigger_hash": decision.trigger_hash if decision else None,
                "state": decision.state if decision else None,
                "cooldown_remaining_hours": decision.cooldown_remaining_hours if decision else None,
            }

            with open(self.config.metrics_path, "a") as f:
                f.write(json.dumps(metrics) + "\n")
        except Exception:
            pass

    def get_metrics_summary(self) -> dict:
        """Get current metrics summary"""
        return {
            "delivery_count": self._delivery_count,
            "skipped_count": self._skipped_count,
            "suppressed_count": self._suppressed_count,
            "hours_since_last_delivery": self._hours_since_last_delivery(),
            "last_deliveries": {k: v.isoformat() for k, v in self._last_delivery.items()},
        }

    def get_delivery_priority(
        self, state: SystemState, now: datetime | None = None
    ) -> GoalPriority:
        """Get the priority level for next delivery based on state"""
        decision = self.should_deliver_now(state, now)
        return decision.priority_override or GoalPriority.LOW

    def get_delivery_reason(self, state: SystemState, now: datetime | None = None) -> str:
        """Get human-readable reason for delivery decision"""
        decision = self.should_deliver_now(state, now)
        return decision.reason

    def schedule(
        self, goal_specs: list[GoalSpec], current_time: datetime
    ) -> list[ScheduledDelivery]:
        """Schedule deliveries for goal specs (FL-002 Variant D)."""
        priority_map = {
            GoalPriority.CRITICAL: DeliveryPriority.CRITICAL,
            GoalPriority.HIGH: DeliveryPriority.HIGH,
            GoalPriority.MEDIUM: DeliveryPriority.MEDIUM,
            GoalPriority.LOW: DeliveryPriority.LOW,
        }

        scheduled = []

        for spec in goal_specs:
            delivery_priority = priority_map.get(spec.priority, DeliveryPriority.MEDIUM)

            cooldown_hours = self._get_cooldown_for_type(spec.letter_type)
            cooldown_remaining = 0.0

            if spec.letter_type in self._last_delivery:
                elapsed = current_time - self._last_delivery[spec.letter_type]
                cooldown_remaining = max(0.0, cooldown_hours - elapsed.total_seconds() / 3600)

            slot = self._select_slot(current_time, delivery_priority)
            delivery_time = self._compute_delivery_time(current_time, slot, delivery_priority)

            delivery = ScheduledDelivery(
                goal_spec_id=spec.id,
                letter_type=spec.letter_type,
                delivery_time=delivery_time,
                slot=slot,
                trigger_hash=spec.trigger_hash,
                priority=delivery_priority,
                cooldown_remaining_hours=cooldown_remaining,
                goal_spec=spec,
            )
            scheduled.append(delivery)

        self._scheduled_deliveries.extend(scheduled)
        self._save_scheduled_deliveries()
        return scheduled

    def _get_cooldown_for_type(self, letter_type: str) -> float:
        """Get cooldown hours for a letter type"""
        return float(self.config.cooldown_hours.get(letter_type, 1.0))

    def _select_slot(self, current_time: datetime, priority: DeliveryPriority) -> str:
        """Select delivery slot based on current time and priority"""
        hour = current_time.hour

        if priority in (DeliveryPriority.CRITICAL, DeliveryPriority.HIGH):
            if hour < 8:
                return "morning"
            if hour < 14:
                return "afternoon"
            if hour < 20:
                return "evening"
            return "morning"

        if hour < 8:
            return "morning"
        if hour < 14:
            return "afternoon"
        if hour < 20:
            return "evening"
        return "morning"

    def _compute_delivery_time(
        self, current_time: datetime, slot: str, priority: DeliveryPriority
    ) -> datetime:
        """Compute exact delivery time for a slot"""
        slot_times = {"morning": time(8, 0), "afternoon": time(14, 0), "evening": time(20, 0)}
        scheduled_time = slot_times[slot]

        delivery_dt = datetime.combine(current_time.date(), scheduled_time, tzinfo=UTC)

        if delivery_dt <= current_time:
            delivery_dt = delivery_dt + timedelta(days=1)

        if priority in (DeliveryPriority.CRITICAL, DeliveryPriority.HIGH):
            return current_time + timedelta(minutes=5)

        return delivery_dt

    def get_due_deliveries(
        self, scheduled: list[ScheduledDelivery], now: datetime | None = None
    ) -> list[ScheduledDelivery]:
        """Get deliveries due in current window."""
        if now is None:
            now = datetime.now(UTC)

        due = []
        for delivery in scheduled:
            if delivery.cooldown_remaining_hours > 0:
                continue
            window_end = now + timedelta(minutes=self.config.window_minutes)
            if delivery.delivery_time <= window_end:
                due.append(delivery)
        return due

    def get_scheduled_deliveries(self) -> list[ScheduledDelivery]:
        """Get all scheduled deliveries (from persistence)."""
        return self._scheduled_deliveries

    def clear_scheduled_deliveries(self, goal_spec_ids: list[str] | None = None) -> None:
        """Clear scheduled deliveries, optionally by goal_spec_id."""
        if goal_spec_ids is None:
            self._scheduled_deliveries = []
        else:
            self._scheduled_deliveries = [
                d for d in self._scheduled_deliveries
                if d.goal_spec_id not in goal_spec_ids
            ]
        self._save_scheduled_deliveries()


def create_teleological_scheduler(config: FutureLettersConfig) -> TeleologicalDeliveryScheduler:
    """Factory function"""
    return TeleologicalDeliveryScheduler(config)

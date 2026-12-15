"""Tests for TeleologicalDeliveryScheduler."""

from datetime import UTC, datetime, timedelta

import pytest
from eidos_shared.types import DeliveryPriority, GoalPriority, GoalSpec, StressSource, SystemState

from future_letters.config import FutureLettersConfig
from future_letters.scheduler import create_teleological_scheduler


@pytest.fixture
def config():
    return FutureLettersConfig()


@pytest.fixture
def scheduler(config):
    return create_teleological_scheduler(config)


@pytest.fixture
def base_state():
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.1,
        arousal=0.2,
        clarity=0.8,
        stress_level=0.1,
        stress_source=StressSource.A_W,
        leading_motive="strategic_A_W",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=1.0,
        valence_gradients={"strategic_A_W": 0.3, "ethical_A_O": 0.2, "tactical_A_W": 0.1},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
        verification_completed=False,
        meaning_extracted=False,
    )


# Deterministic reference time far from the configured 08:00/14:00/20:00 UTC
# delivery slots (±window_minutes), so tests that exercise the fall-through
# paths do not depend on the wall clock at run time.
OFF_SLOT_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def test_scheduler_creation(scheduler):
    """Test scheduler can be created."""
    assert scheduler is not None
    assert scheduler.config is not None


def test_should_deliver_now_no_conditions(base_state, scheduler):
    """Test no delivery when no conditions met."""
    # Set recent delivery to avoid anti-starvation
    scheduler._last_delivery["test"] = datetime.now(UTC) - timedelta(hours=1)

    # Explicit off-slot now: the scheduled-delivery check must not fire,
    # regardless of the wall clock at test-run time.
    decision = scheduler.should_deliver_now(base_state, now=OFF_SLOT_NOW)

    assert decision.should_deliver is False
    assert decision.priority == DeliveryPriority.LOW
    assert decision.reason == "No delivery conditions met"


def test_critical_ethical_idle(base_state, scheduler):
    """Test CRITICAL delivery when ethical_A_O idle > 12h."""
    state = SystemState(
        **{**base_state.__dict__, "ethical_A_O_idle_hours": 13.0}
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.CRITICAL
    assert decision.letter_type == "self_diagnostic"
    assert decision.priority_override == GoalPriority.CRITICAL


def test_critical_atrophy(base_state, scheduler):
    """Test CRITICAL delivery when formation_rate < 0.1."""
    state = SystemState(
        **{**base_state.__dict__, "coupling_formation_rate": 0.05}
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.CRITICAL
    assert decision.letter_type == "strategic_intervention"
    assert decision.priority_override == GoalPriority.CRITICAL


def test_high_atrophy_warning(base_state, scheduler):
    """Test HIGH delivery when formation_rate < 0.5."""
    state = SystemState(
        **{**base_state.__dict__, "coupling_formation_rate": 0.3}
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.HIGH
    assert decision.letter_type == "strategic_perturbation"
    assert decision.priority_override == GoalPriority.HIGH


def test_high_valence_collapse(base_state, scheduler):
    """Test HIGH delivery when 2+ motives negative."""
    state = SystemState(
        **{**base_state.__dict__, "valence_gradients": {"a": -0.5, "b": -0.3, "c": 0.1}}
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.HIGH
    assert decision.letter_type == "valence_recovery"
    assert decision.priority_override == GoalPriority.HIGH


def test_high_prediction_error(base_state, scheduler):
    """Test HIGH delivery when prediction error > 25%."""
    state = SystemState(
        **{**base_state.__dict__, "prediction_error_rate": 0.3}
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.HIGH
    assert decision.letter_type == "error_pressure_report"
    assert decision.priority_override == GoalPriority.HIGH


def test_medium_verification_completed(base_state, scheduler):
    """Test MEDIUM delivery when verification completed."""
    state = SystemState(
        **{**base_state.__dict__, "verification_completed": True}
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.MEDIUM
    assert decision.letter_type == "verification_report"
    assert decision.priority_override == GoalPriority.MEDIUM


def test_medium_meaning_extracted(base_state, scheduler):
    """Test MEDIUM delivery when meaning extracted."""
    state = SystemState(
        **{**base_state.__dict__, "meaning_extracted": True}
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.MEDIUM
    assert decision.letter_type == "meaning_sharing"
    assert decision.priority_override == GoalPriority.MEDIUM


def test_scheduled_delivery(scheduler):
    """Test scheduled delivery at configured times."""
    now = datetime(2026, 1, 1, 8, 5, tzinfo=UTC)  # Within 15 min window of 08:00

    state = SystemState(
        timestamp=now,
        valence=0.1,
        arousal=0.2,
        clarity=0.8,
        stress_level=0.1,
        stress_source=StressSource.A_W,
        leading_motive="test",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=1.0,
        valence_gradients={},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
    )

    decision = scheduler.should_deliver_now(state, now=now)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.LOW
    assert decision.letter_type == "scheduled"


def test_scheduled_delivery_slot_tracking(scheduler):
    """Test slot tracking prevents duplicate delivery in same slot."""
    now = datetime(2026, 1, 1, 8, 5, tzinfo=UTC)

    state = SystemState(
        timestamp=now,
        valence=0.1,
        arousal=0.2,
        clarity=0.8,
        stress_level=0.1,
        stress_source=StressSource.A_W,
        leading_motive="test",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=1.0,
        valence_gradients={},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
    )

    # First call should deliver
    decision1 = scheduler.should_deliver_now(state, now=now)
    assert decision1.should_deliver is True

    # Second call same slot should NOT deliver
    decision2 = scheduler.should_deliver_now(state, now=now)
    assert decision2.should_deliver is False


def test_cooldown_prevents_delivery(base_state, scheduler):
    """Test cooldown prevents immediate re-delivery of same letter type."""
    state = SystemState(
        **{**base_state.__dict__, "coupling_formation_rate": 0.05}
    )

    # First delivery - CRITICAL strategic_intervention
    decision1 = scheduler.should_deliver_now(state)
    assert decision1.should_deliver is True
    assert decision1.letter_type == "strategic_intervention"

    # Record delivery
    scheduler.record_delivery(decision1.letter_type, decision1)

    # Second call for same type should be in cooldown
    decision2 = scheduler.should_deliver_now(state)
    # The critical condition is filtered by cooldown, so it falls through to priority conditions
    # Atrophy warning (formation_rate < 0.5) triggers strategic_perturbation (different type)
    # This is expected behavior - different letter types have separate cooldowns
    assert decision2.letter_type == "strategic_perturbation"

    # Record delivery for strategic_perturbation
    scheduler.record_delivery(decision2.letter_type, decision2)

    # Third call - both critical and high priority types in cooldown
    decision3 = scheduler.should_deliver_now(state)
    # Should fall through to scheduled or anti-starvation
    assert decision3.should_deliver is False or decision3.letter_type == "scheduled"


def test_anti_starvation(base_state, scheduler):
    """Test anti-starvation forces delivery after max hours."""
    # Set last delivery to 25 hours ago
    scheduler._last_delivery["test"] = datetime.now(UTC) - timedelta(hours=25)
    scheduler.config.max_hours_without_delivery = 24

    # Explicit off-slot now: anti-starvation must win over the scheduled
    # check regardless of the wall clock at test-run time.
    decision = scheduler.should_deliver_now(base_state, now=OFF_SLOT_NOW)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.MEDIUM
    assert "Anti-starvation" in decision.reason


def test_schedule_method(config):
    """Test schedule method for goal specs."""
    scheduler = create_teleological_scheduler(config)
    now = datetime.now(UTC)

    specs = [
        GoalSpec(
            id="goal-1",
            letter_type="verification_report",
            description="Test",
            motive="test",
            priority=GoalPriority.HIGH,
            valence="positive",
            prers_dimensions=[],
            estimated_effort=1.0,
            success_criteria="test",
            source="test",
            trigger_hash="abc123",
            created_at=now,
        )
    ]

    scheduled = scheduler.schedule(specs, now)

    assert len(scheduled) == 1
    assert scheduled[0].goal_spec_id == "goal-1"
    assert scheduled[0].letter_type == "verification_report"
    assert scheduled[0].priority == DeliveryPriority.HIGH


def test_get_due_deliveries(config):
    """Test get_due_deliveries filters by window and cooldown."""
    scheduler = create_teleological_scheduler(config)
    now = datetime.now(UTC)

    from future_letters.scheduler import ScheduledDelivery

    scheduled = [
        ScheduledDelivery(
            goal_spec_id="1",
            letter_type="test",
            delivery_time=now + timedelta(minutes=10),
            slot="morning",
            trigger_hash="abc",
            priority=DeliveryPriority.HIGH,
            cooldown_remaining_hours=0.0,
        ),
        ScheduledDelivery(
            goal_spec_id="2",
            letter_type="test2",
            delivery_time=now + timedelta(hours=2),  # Outside window
            slot="afternoon",
            trigger_hash="def",
            priority=DeliveryPriority.LOW,
            cooldown_remaining_hours=0.0,
        ),
        ScheduledDelivery(
            goal_spec_id="3",
            letter_type="test3",
            delivery_time=now + timedelta(minutes=5),
            slot="morning",
            trigger_hash="ghi",
            priority=DeliveryPriority.HIGH,
            cooldown_remaining_hours=1.0,  # In cooldown
        ),
    ]

    due = scheduler.get_due_deliveries(scheduled, now)

    assert len(due) == 1
    assert due[0].goal_spec_id == "1"


def test_multiple_critical_conditions(base_state, scheduler):
    """Test multiple CRITICAL conditions are handled."""
    state = SystemState(
        **{**base_state.__dict__, "ethical_A_O_idle_hours": 13.0, "coupling_formation_rate": 0.05}
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.CRITICAL
    assert decision.letter_type == "multiple_critical"

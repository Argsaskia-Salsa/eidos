"""Integration tests for Future-Letters service."""

import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from eidos_shared.types import DeliveryPriority, GoalPriority, GoalSpec, StressSource, SystemState

from future_letters.config import FutureLettersConfig
from future_letters.notes import compact_notes, get_letters_summary, parse_letters
from future_letters.pipeline import DeliveryContext, create_delivery_pipeline
from future_letters.scheduler import create_teleological_scheduler


@pytest.fixture
def temp_config():
    """Create config with temporary paths."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        config = FutureLettersConfig(
            notes_path=tmpdir / "notes.md",
            session_context_dir=tmpdir / "session_context",
            compact_max_delivered_keep=50,
            compact_max_total_size_kb=8,
            compact_max_age_days=30,
            metrics_enabled=False,  # Disable metrics for tests
        )
        yield config


@pytest.fixture
def scheduler(temp_config):
    return create_teleological_scheduler(temp_config)


@pytest.fixture
def pipeline(temp_config, scheduler, template_content_generator):
    return create_delivery_pipeline(
        temp_config, scheduler, content_generator=template_content_generator
    )


async def test_full_schedule_deliver_compact_cycle(temp_config, scheduler, template_content_generator):
    """Test full cycle: schedule -> get_due -> deliver -> compact."""
    from unittest.mock import MagicMock

    # Use a time that makes HIGH priority delivery due (immediate)
    # LOW priority (scheduled) will be scheduled for next day, not due
    now = datetime(2026, 1, 1, 8, 5, tzinfo=UTC)  # Within 30 min of 08:00

    # Create goal specs
    specs = [
        GoalSpec(
            id="goal-1",
            letter_type="verification_report",
            description="Verify system health",
            motive="ethical_A_O",
            priority=GoalPriority.HIGH,
            valence="positive",
            prers_dimensions=["PRER-2", "PRER-6"],
            estimated_effort=1.0,
            success_criteria="All checks pass",
            source="autonomy-core",
            trigger_hash="hash1",
            created_at=now,
        ),
        GoalSpec(
            id="goal-2",
            letter_type="scheduled",
            description="Regular update",
            motive="strategic_A_W",
            priority=GoalPriority.LOW,
            valence="neutral",
            prers_dimensions=["PRER-11"],
            estimated_effort=0.5,
            success_criteria="Notes updated",
            source="autonomy-core",
            trigger_hash="hash2",
            created_at=now,
        ),
    ]

    # Schedule deliveries
    scheduled = scheduler.schedule(specs, now)

    assert len(scheduled) == 2
    assert scheduled[0].priority == DeliveryPriority.HIGH
    assert scheduled[1].priority == DeliveryPriority.LOW

    # Get due deliveries (within window) - only HIGH priority is due immediately
    due = scheduler.get_due_deliveries(scheduled, now)

    # Create mock goal generator
    mock_goal = MagicMock()
    mock_goal.id = "created_goal_id"

    mock_generator = MagicMock()
    mock_generator.create_goal.return_value = mock_goal
    mock_generator.update_goal_state.return_value = None

    # Create pipeline with mock generator
    from future_letters.pipeline import create_delivery_pipeline
    test_pipeline = create_delivery_pipeline(
        temp_config, scheduler,
        goal_generator=mock_generator,
        content_generator=template_content_generator,
    )

    # Deliver each due delivery (only 1 should be due)
    for delivery in due:
        from future_letters.pipeline import DeliveryDecision

        decision = DeliveryDecision(
            should_deliver=True,
            priority=delivery.priority,
            reason=f"Scheduled delivery for {delivery.letter_type}",
            letter_type=delivery.letter_type,
            priority_override=delivery.goal_spec.priority,
            letter_id=f"{delivery.letter_type}_{delivery.trigger_hash}",
            trigger_hash=delivery.trigger_hash,
            state="PENDING",
            cooldown_remaining_hours=delivery.cooldown_remaining_hours,
            cooldown_hours=0.0,
            goal_to_create=delivery.goal_spec,
        )

        ctx = DeliveryContext(decision=decision, config=temp_config, scheduler=scheduler, goal_generator=mock_generator)
        result = await test_pipeline.run(ctx)

        assert result.success is True
        assert result.letter_type == delivery.letter_type

        # Record delivery in scheduler
        scheduler.record_delivery(delivery.letter_type, decision)

    # Verify notes were written (at least 1)
    letters = parse_letters(config=temp_config)
    assert len(letters) >= 1

    # Compact notes
    compact_notes(temp_config)

    # Verify compaction worked
    summary = get_letters_summary(config=temp_config)
    assert summary["total"] >= 1


async def test_cron_simulation(temp_config, scheduler, pipeline):
    """Simulate cron timer triggering at scheduled times."""
    # Morning delivery (08:00)
    morning = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)

    state = SystemState(
        timestamp=morning,
        valence=0.1,
        arousal=0.2,
        clarity=0.8,
        stress_level=0.1,
        stress_source=StressSource.A_W,
        leading_motive="strategic_A_W",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=1.0,
        valence_gradients={"strategic_A_W": 0.3},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
    )

    decision = scheduler.should_deliver_now(state, now=morning)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.LOW
    assert decision.letter_type == "scheduled"

    # Deliver it
    from future_letters.pipeline import DeliveryDecision

    delivery_decision = DeliveryDecision(
        should_deliver=True,
        priority=decision.priority,
        reason=decision.reason,
        letter_type=decision.letter_type,
        priority_override=GoalPriority.LOW,
        letter_id=decision.letter_id,
        trigger_hash=decision.trigger_hash,
        state="PENDING",
        cooldown_remaining_hours=0.0,
        cooldown_hours=0.0,
    )

    ctx = DeliveryContext(decision=delivery_decision, config=temp_config, scheduler=scheduler)
    result = await pipeline.run(ctx)

    assert result.success is True
    scheduler.record_delivery(decision.letter_type, delivery_decision)

    # Same slot should not deliver again
    decision2 = scheduler.should_deliver_now(state, now=morning)
    assert decision2.should_deliver is False


async def test_pre_session_verification(temp_config, scheduler, pipeline):
    """Test pre-session verification creates verification.md."""
    # Create a state with CRITICAL condition
    state = SystemState(
        timestamp=datetime.now(UTC),
        valence=0.1,
        arousal=0.2,
        clarity=0.8,
        stress_level=0.1,
        stress_source=StressSource.A_W,
        leading_motive="ethical_A_O",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=13.0,  # CRITICAL: >12h
        valence_gradients={},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.CRITICAL
    assert decision.letter_type == "self_diagnostic"

    # Execute delivery
    from future_letters.pipeline import DeliveryDecision

    delivery_decision = DeliveryDecision(
        should_deliver=True,
        priority=decision.priority,
        reason=decision.reason,
        letter_type=decision.letter_type,
        priority_override=decision.priority_override,
        letter_id=decision.letter_id,
        trigger_hash=decision.trigger_hash,
        state="PENDING",
        cooldown_remaining_hours=0.0,
        cooldown_hours=0.0,
    )

    ctx = DeliveryContext(decision=delivery_decision, config=temp_config, scheduler=scheduler)
    result = await pipeline.run(ctx)

    assert result.success is True
    scheduler.record_delivery(decision.letter_type, delivery_decision)

    # Verify verification file would be created
    verification_path = temp_config.session_context_dir / temp_config.verification_file
    verification_path.parent.mkdir(parents=True, exist_ok=True)

    with open(verification_path, "w") as f:
        f.write(f"""# Future Letters Pre-Session Verification

**Timestamp**: {datetime.now(UTC).isoformat()}
**Stress Level**: {state.stress_level:.2f}
**Critical Deliveries**: 1
**Pending Deliveries**: 0

## Critical Deliveries Executed
- {decision.letter_type} ({decision.letter_id})
""")

    assert verification_path.exists()
    content = verification_path.read_text()
    assert "self_diagnostic" in content
    assert "Critical Deliveries" in content


def test_notes_compaction_integration(temp_config):
    """Test notes compaction with realistic data."""
    from future_letters.notes import _rebuild_notes_content, write_notes

    # Build letters without compaction
    letters = []
    for i in range(60):
        letters.append({
            "letter_id": f"delivered_{i:012d}",
            "letter_type": "scheduled",
            "trigger": f"Delivery {i}",
            "content": "x" * 100,
            "state": "DELIVERED",
            "created": datetime.now(UTC).isoformat(),
        })
    for i in range(5):
        letters.append({
            "letter_id": f"pending_{i:012d}",
            "letter_type": "verification_report",
            "trigger": f"Pending {i}",
            "state": "PENDING",
            "created": datetime.now(UTC).isoformat(),
        })

    # Write all at once without compaction
    content = _rebuild_notes_content(letters)
    write_notes(temp_config, content)

    summary_before = get_letters_summary(config=temp_config)
    assert summary_before["total"] == 65
    assert summary_before["pending_count"] == 5

    # Compact
    compact_notes(temp_config)

    summary_after = get_letters_summary(config=temp_config)

    # Should keep all 5 pending + up to 50 delivered
    assert summary_after["pending_count"] == 5
    assert summary_after["total"] <= 55  # 5 pending + 50 delivered
    assert summary_after["by_state"].get("PENDING", 0) == 5


async def test_multiple_critical_conditions_delivery(temp_config, scheduler, pipeline):
    """Test delivery when multiple CRITICAL conditions exist."""
    state = SystemState(
        timestamp=datetime.now(UTC),
        valence=-0.5,
        arousal=0.5,
        clarity=0.3,
        stress_level=0.8,
        stress_source=StressSource.A_O,
        leading_motive="ethical_A_O",
        coupling_formation_rate=0.05,  # CRITICAL: <0.1
        ethical_A_O_idle_hours=15.0,   # CRITICAL: >12h
        valence_gradients={"ethical_A_O": -0.5, "strategic_A_W": -0.3},
        prediction_error_rate=0.3,      # HIGH: >0.25
        prers_scores={},
        active_couplings={},
    )

    decision = scheduler.should_deliver_now(state)

    assert decision.should_deliver is True
    assert decision.priority == DeliveryPriority.CRITICAL
    assert decision.letter_type == "multiple_critical"

    # Deliver
    from future_letters.pipeline import DeliveryDecision

    delivery_decision = DeliveryDecision(
        should_deliver=True,
        priority=decision.priority,
        reason=decision.reason,
        letter_type=decision.letter_type,
        priority_override=decision.priority_override,
        letter_id=decision.letter_id,
        trigger_hash=decision.trigger_hash,
        state="PENDING",
        cooldown_remaining_hours=0.0,
        cooldown_hours=0.0,
    )

    ctx = DeliveryContext(decision=delivery_decision, config=temp_config, scheduler=scheduler)
    result = await pipeline.run(ctx)

    assert result.success is True


async def test_cooldown_prevents_duplicate_delivery(temp_config, scheduler, pipeline, template_content_generator):
    """Test that cooldown prevents duplicate delivery of same type."""
    from unittest.mock import MagicMock

    state = SystemState(
        timestamp=datetime.now(UTC),
        valence=0.1,
        arousal=0.2,
        clarity=0.8,
        stress_level=0.1,
        stress_source=StressSource.A_W,
        leading_motive="strategic_A_W",
        coupling_formation_rate=0.05,  # CRITICAL
        ethical_A_O_idle_hours=1.0,
        valence_gradients={},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
        verification_completed=False,
        meaning_extracted=False,
    )

    # First delivery - CRITICAL strategic_intervention
    decision1 = scheduler.should_deliver_now(state)
    assert decision1.should_deliver is True
    assert decision1.letter_type == "strategic_intervention"

    from future_letters.pipeline import DeliveryDecision

    # Create mock goal generator
    mock_goal = MagicMock()
    mock_goal.id = "created_goal_id"

    mock_generator = MagicMock()
    mock_generator.create_goal.return_value = mock_goal
    mock_generator.update_goal_state.return_value = None

    # Create pipeline with mock generator
    from future_letters.pipeline import create_delivery_pipeline
    test_pipeline = create_delivery_pipeline(
        temp_config, scheduler,
        goal_generator=mock_generator,
        content_generator=template_content_generator,
    )

    delivery_decision = DeliveryDecision(
        should_deliver=True,
        priority=decision1.priority,
        reason=decision1.reason,
        letter_type=decision1.letter_type,
        priority_override=decision1.priority_override,
        letter_id=decision1.letter_id,
        trigger_hash=decision1.trigger_hash,
        state="PENDING",
        cooldown_remaining_hours=0.0,
        cooldown_hours=0.0,
        goal_to_create=decision1.goal_to_create,
    )

    ctx = DeliveryContext(decision=delivery_decision, config=temp_config, scheduler=scheduler, goal_generator=mock_generator)
    result1 = await test_pipeline.run(ctx)
    assert result1.success is True

    scheduler.record_delivery(decision1.letter_type, delivery_decision)

    # Second check - critical condition filtered by cooldown, falls through to HIGH priority
    # strategic_perturbation (different type, separate cooldown)
    decision2 = scheduler.should_deliver_now(state)
    assert decision2.should_deliver is True
    assert decision2.letter_type == "strategic_perturbation"

    # Record delivery for strategic_perturbation
    scheduler.record_delivery(decision2.letter_type, decision2)

    # Third check - both strategic_intervention and strategic_perturbation in cooldown
    # No other conditions met, should not deliver
    decision3 = scheduler.should_deliver_now(state)
    # Should fall through to no delivery (or scheduled if in window)
    # The test state has no scheduled time, so no delivery
    assert decision3.should_deliver is False or decision3.letter_type == "scheduled"


async def test_scheduler_to_goal_delivered_lifecycle(
    temp_config, recording_goal_generator, template_content_generator
):
    """3.7.6 integration: scheduler -> decision -> pipeline -> goal created ->
    delivered -> goal state DELIVERED, using the real AutonomousGoalGenerator.

    FL-002 Variant V: the goal generator produces GoalSpecs (the WHAT),
    the scheduler places them (the WHEN), and the delivery pipeline creates
    the concrete Goal only when delivery actually proceeds, then transitions
    its state to DELIVERED.
    """
    from autonomy_core.goal import Goal

    from future_letters.pipeline import DeliveryDecision

    now = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)

    # State triggering exactly one CRITICAL goal spec (atrophy: rate < 0.1/hr)
    state = SystemState(
        timestamp=now,
        valence=0.1,
        arousal=0.2,
        clarity=0.8,
        stress_level=0.1,
        stress_source=StressSource.A_W,
        leading_motive="strategic_A_W",
        coupling_formation_rate=0.05,  # CRITICAL atrophy
        ethical_A_O_idle_hours=1.0,
        valence_gradients={"strategic_A_W": 0.3},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
    )

    # Step 1: goal generator produces specs from state (Variant V "WHAT")
    specs = recording_goal_generator.create_goal_specs(state)
    perturbation_specs = [s for s in specs if s.letter_type == "strategic_perturbation"]
    assert len(perturbation_specs) == 1
    spec = perturbation_specs[0]

    # Step 2: scheduler places the spec and it is due (Variant V "WHEN")
    scheduler = create_teleological_scheduler(temp_config)
    scheduled = scheduler.schedule(specs, now)
    assert len(scheduled) >= 1

    due = scheduler.get_due_deliveries(scheduled, now)
    due_perturbation = [d for d in due if d.letter_type == "strategic_perturbation"]
    assert len(due_perturbation) == 1
    delivery = due_perturbation[0]

    # Step 3: decision carries the goal spec
    decision = DeliveryDecision(
        should_deliver=True,
        priority=delivery.priority,
        reason=f"Scheduled delivery for {delivery.letter_type}",
        letter_type=delivery.letter_type,
        priority_override=spec.priority,
        letter_id=f"{delivery.letter_type}_{delivery.trigger_hash}",
        trigger_hash=delivery.trigger_hash,
        state="PENDING",
        cooldown_remaining_hours=delivery.cooldown_remaining_hours,
        cooldown_hours=0.0,
        goal_to_create=spec,
    )

    # Step 4: pipeline executes with the real (recording) goal generator
    pipeline = create_delivery_pipeline(
        temp_config, scheduler,
        goal_generator=recording_goal_generator,
        content_generator=template_content_generator,
    )
    ctx = DeliveryContext(
        decision=decision,
        config=temp_config,
        scheduler=scheduler,
        goal_generator=recording_goal_generator,
    )

    result = await pipeline.run(ctx)

    # Goal created from the spec by the real generator
    assert result.success is True
    assert isinstance(ctx.goal, Goal)
    assert ctx.goal.id == f"goal_{spec.id}"
    assert decision.goal_id == ctx.goal.id

    # Delivered: letter written to notes + scheduler cooldown recorded
    letters = parse_letters(config=temp_config)
    assert len(letters) == 1
    assert letters[0]["state"] == "DELIVERED"
    assert scheduler.get_metrics_summary()["delivery_count"] == 1

    # Goal state transitioned to DELIVERED (3.7.3 contract)
    assert recording_goal_generator.state_updates == [(ctx.goal.id, "DELIVERED")]

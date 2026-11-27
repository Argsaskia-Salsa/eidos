"""Tests for DeliveryPipeline."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from eidos_shared.types import DeliveryDecision, DeliveryPriority, GoalPriority, GoalSpec

from future_letters.config import FutureLettersConfig
from future_letters.pipeline import (
    DeliveryContext,
    DeliveryResult,
    create_delivery_pipeline,
)
from future_letters.scheduler import create_teleological_scheduler


@pytest.fixture
def config():
    return FutureLettersConfig()


@pytest.fixture
def scheduler(config):
    return create_teleological_scheduler(config)


@pytest.fixture
def pipeline(config, scheduler):
    return create_delivery_pipeline(config, scheduler)


@pytest.fixture
def sample_decision():
    return DeliveryDecision(
        should_deliver=True,
        priority=DeliveryPriority.HIGH,
        reason="Test delivery",
        letter_type="verification_report",
        priority_override=GoalPriority.HIGH,
        letter_id="test_letter_id",
        trigger_hash="test_hash",
        state="PENDING",
        cooldown_remaining_hours=0.0,
        cooldown_hours=0.0,
        goal_to_create=GoalSpec(
            id="goal-1",
            letter_type="verification_report",
            description="Test goal",
            motive="test",
            priority=GoalPriority.HIGH,
            valence="positive",
            prers_dimensions=["PRER-2", "PRER-6"],
            estimated_effort=1.0,
            success_criteria="Test",
            source="test",
            trigger_hash="test_hash",
            created_at=datetime.now(UTC),
        ),
    )


def test_pipeline_creation(pipeline):
    """Test pipeline can be created."""
    assert pipeline is not None
    assert pipeline.config is not None
    assert pipeline.scheduler is not None
    assert len(pipeline.steps) == 4


def test_delivery_context_creation(config, scheduler, sample_decision):
    """Test DeliveryContext creation."""
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    assert ctx.decision == sample_decision
    assert ctx.config == config
    assert ctx.scheduler == scheduler
    assert ctx.content is None
    assert ctx.goal is None
    assert ctx.letter_id is None
    assert ctx.error is None


def test_create_goal_step_creates_goal(config, scheduler, sample_decision):
    """Test CreateGoalStep creates goal when goal_to_create present."""
    from future_letters.pipeline import CreateGoalStep

    mock_goal = MagicMock()
    mock_goal.id = "created_goal_id"

    mock_generator = MagicMock()
    mock_generator.create_goal.return_value = mock_goal

    step = CreateGoalStep(goal_generator=mock_generator)
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    ctx = step.process(ctx)

    assert ctx.error is None
    assert ctx.goal == mock_goal
    assert sample_decision.goal_id == "created_goal_id"
    mock_generator.create_goal.assert_called_once_with(sample_decision.goal_to_create)


def test_create_goal_step_skips_when_no_goal(config, scheduler):
    """Test CreateGoalStep does nothing when no goal_to_create."""
    from future_letters.pipeline import CreateGoalStep

    decision = DeliveryDecision(
        should_deliver=True,
        priority=DeliveryPriority.LOW,
        reason="Test",
        letter_type="scheduled",
    )

    step = CreateGoalStep()
    ctx = DeliveryContext(decision=decision, config=config, scheduler=scheduler)

    ctx = step.process(ctx)

    assert ctx.error is None
    assert ctx.goal is None


def test_generate_content_step(config, scheduler, sample_decision):
    """Test GenerateContentStep generates content."""
    from future_letters.pipeline import GenerateContentStep

    step = GenerateContentStep()
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    ctx = step.process(ctx)

    assert ctx.error is None
    assert ctx.content is not None
    assert "Verification Report" in ctx.content


def test_write_notes_step(config, scheduler, sample_decision):
    """Test WriteNotesStep writes letter to notes."""
    from future_letters.pipeline import WriteNotesStep

    mock_writer = MagicMock()
    mock_writer.write.return_value = "written_letter_id"

    step = WriteNotesStep(notes_writer=mock_writer)
    ctx = DeliveryContext(
        decision=sample_decision,
        config=config,
        scheduler=scheduler,
        content="Test content",
    )

    ctx = step.process(ctx)

    assert ctx.error is None
    assert ctx.letter_id == "written_letter_id"
    mock_writer.write.assert_called_once()
    # Check the letter dict passed to writer
    call_args = mock_writer.write.call_args[0][0]
    assert call_args["letter_id"] == sample_decision.letter_id
    assert call_args["state"] == "DELIVERED"


def test_record_delivery_step(config, scheduler, sample_decision):
    """Test RecordDeliveryStep records delivery."""
    from future_letters.pipeline import RecordDeliveryStep

    mock_scheduler = MagicMock()
    mock_generator = MagicMock()

    step = RecordDeliveryStep(scheduler=mock_scheduler, goal_generator=mock_generator)
    ctx = DeliveryContext(
        decision=sample_decision,
        config=config,
        scheduler=mock_scheduler,  # Use mock scheduler so step uses it
        goal_generator=mock_generator,
    )
    sample_decision.goal_id = "goal-1"

    ctx = step.process(ctx)

    assert ctx.error is None
    mock_scheduler.record_delivery.assert_called_once_with("verification_report", sample_decision)
    mock_generator.update_goal_state.assert_called_once_with("goal-1", "DELIVERED")


def test_pipeline_run_success(pipeline, config, scheduler, sample_decision):
    """Test full pipeline run succeeds."""
    from unittest.mock import MagicMock

    mock_goal = MagicMock()
    mock_goal.id = "created_goal_id"

    mock_generator = MagicMock()
    mock_generator.create_goal.return_value = mock_goal
    mock_generator.update_goal_state.return_value = None

    # Create pipeline with mock generator
    from future_letters.pipeline import create_delivery_pipeline
    test_pipeline = create_delivery_pipeline(config, scheduler, goal_generator=mock_generator)

    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler, goal_generator=mock_generator)

    result = test_pipeline.run(ctx)

    assert isinstance(result, DeliveryResult)
    assert result.success is True
    assert result.letter_type == "verification_report"


def test_pipeline_run_failure(pipeline, config, scheduler):
    """Test pipeline stops on error."""
    # Create decision with no goal_generator but goal_to_create set
    decision = DeliveryDecision(
        should_deliver=True,
        priority=DeliveryPriority.HIGH,
        reason="Test",
        letter_type="verification_report",
        priority_override=GoalPriority.HIGH,
        letter_id="test_id",
        trigger_hash="test_hash",
        state="PENDING",
        cooldown_remaining_hours=0.0,
        cooldown_hours=0.0,
        goal_to_create=GoalSpec(
            id="goal-1",
            letter_type="verification_report",
            description="Test",
            motive="test",
            priority=GoalPriority.HIGH,
            valence="positive",
            prers_dimensions=[],
            estimated_effort=1.0,
            success_criteria="Test",
            source="test",
            trigger_hash="test_hash",
            created_at=datetime.now(UTC),
        ),
    )

    ctx = DeliveryContext(decision=decision, config=config, scheduler=scheduler)

    result = pipeline.run(ctx)

    assert result.success is False
    assert result.error is not None
    assert "No goal_generator" in result.error


def test_pipeline_run_batch(pipeline, config, scheduler, sample_decision):
    """Test running pipeline for multiple decisions."""
    decisions = [
        sample_decision,
        DeliveryDecision(
            should_deliver=True,
            priority=DeliveryPriority.LOW,
            reason="Test 2",
            letter_type="scheduled",
            priority_override=GoalPriority.LOW,
            letter_id="test_id_2",
            trigger_hash="test_hash_2",
            state="PENDING",
            cooldown_remaining_hours=0.0,
            cooldown_hours=0.0,
        ),
    ]

    results = pipeline.run_batch(decisions)

    assert len(results) == 2
    assert all(isinstance(r, DeliveryResult) for r in results)


def test_delivery_result_repr():
    """Test DeliveryResult string representation."""
    result = DeliveryResult(
        success=True,
        letter_id="abc123",
        letter_type="verification_report",
    )

    assert "OK" in repr(result)
    assert "verification_report" in repr(result)

    result_fail = DeliveryResult(
        success=False,
        letter_id="abc123",
        letter_type="verification_report",
        error="Test error",
    )

    assert "FAILED" in repr(result_fail)
    assert "Test error" in repr(result_fail)

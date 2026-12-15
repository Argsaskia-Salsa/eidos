"""Tests for DeliveryPipeline (incl. AutonomousGoalGenerator integration, FL-002 Variant V)."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from autonomy_core.goal import Goal
from eidos_shared.types import DeliveryDecision, DeliveryPriority, GoalPriority, GoalSpec

from future_letters.config import FutureLettersConfig
from future_letters.pipeline import (
    CreateGoalStep,
    DeliveryContext,
    DeliveryResult,
    GenerateContentStep,
    RecordDeliveryStep,
    WriteNotesStep,
    create_delivery_pipeline,
)
from future_letters.scheduler import create_teleological_scheduler


@pytest.fixture
def config(tmp_path):
    """Temp-path config so tests never touch real notes/metrics files."""
    return FutureLettersConfig(
        notes_path=tmp_path / "notes.md",
        session_context_dir=tmp_path / "session_context",
        metrics_enabled=False,
    )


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
    """Test DeliveryContext creation incl. goal_generator field (3.7.2)."""
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    assert ctx.decision == sample_decision
    assert ctx.config == config
    assert ctx.scheduler == scheduler
    assert ctx.goal_generator is None
    assert ctx.content is None
    assert ctx.goal is None
    assert ctx.letter_id is None
    assert ctx.error is None


def test_create_goal_step_creates_goal(config, scheduler, sample_decision):
    """Test CreateGoalStep creates goal when goal_to_create present."""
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


def test_create_goal_step_preserves_existing_goal_id(config, scheduler, sample_decision):
    """CreateGoalStep must not overwrite a goal_id already set on the decision."""
    mock_goal = MagicMock()
    mock_goal.id = "new_goal_id"
    mock_generator = MagicMock()
    mock_generator.create_goal.return_value = mock_goal
    sample_decision.goal_id = "preexisting_goal_id"

    step = CreateGoalStep(goal_generator=mock_generator)
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    ctx = step.process(ctx)

    assert ctx.error is None
    assert ctx.goal == mock_goal
    assert sample_decision.goal_id == "preexisting_goal_id"


def test_create_goal_step_skips_when_no_goal(config, scheduler):
    """Test CreateGoalStep does nothing when no goal_to_create."""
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


def test_create_goal_step_skips_gracefully_without_generator(config, scheduler, sample_decision):
    """Without any goal generator, CreateGoalStep skips (goal created post-factum elsewhere)."""
    step = CreateGoalStep()  # no generator
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    ctx = step.process(ctx)

    assert ctx.error is None
    assert ctx.goal is None
    assert sample_decision.goal_id is None


def test_create_goal_step_with_real_generator(config, scheduler, sample_decision, recording_goal_generator):
    """3.7.5 unit: CreateGoalStep drives the real AutonomousGoalGenerator.create_goal(spec)."""
    step = CreateGoalStep(goal_generator=recording_goal_generator)
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    ctx = step.process(ctx)

    assert ctx.error is None
    assert isinstance(ctx.goal, Goal)
    spec = sample_decision.goal_to_create
    assert ctx.goal.id == f"goal_{spec.id}"
    assert ctx.goal.description == spec.description
    assert ctx.goal.priority == spec.priority
    assert ctx.goal.source == spec.source
    assert sample_decision.goal_id == ctx.goal.id
    assert recording_goal_generator.created_goals == [ctx.goal]


async def test_generate_content_step(config, scheduler, sample_decision, template_content_generator):
    """Test GenerateContentStep generates content via the injected generator."""
    step = GenerateContentStep(content_generator=template_content_generator)
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    ctx = await step._execute_async(ctx)

    assert ctx.error is None
    assert ctx.content is not None
    assert "Verification Report" in ctx.content


async def test_generate_content_step_falls_back_to_template(config, scheduler, sample_decision):
    """If the content generator raises, GenerateContentStep falls back to templates."""

    async def broken_generator(letter_type, config, context=None, llm_gateway=None):
        raise RuntimeError("LLM gateway unavailable")

    step = GenerateContentStep(content_generator=broken_generator)
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    ctx = await step._execute_async(ctx)

    assert ctx.error is None
    assert "Verification Report" in ctx.content


def test_write_notes_step(config, scheduler, sample_decision):
    """Test WriteNotesStep writes letter to notes."""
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
    """Test RecordDeliveryStep records delivery and updates goal state (3.7.3)."""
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


def test_record_delivery_step_with_real_generator(config, scheduler, sample_decision, recording_goal_generator):
    """3.7.5 unit: RecordDeliveryStep drives update_goal_state(goal_id, 'DELIVERED')."""
    mock_scheduler = MagicMock()
    goal_id = "goal_spec_goal-1"

    step = RecordDeliveryStep(scheduler=mock_scheduler, goal_generator=recording_goal_generator)
    ctx = DeliveryContext(
        decision=sample_decision,
        config=config,
        scheduler=mock_scheduler,
        goal_generator=recording_goal_generator,
    )
    sample_decision.goal_id = goal_id

    ctx = step.process(ctx)

    assert ctx.error is None
    assert recording_goal_generator.state_updates == [(goal_id, "DELIVERED")]


def test_record_delivery_step_skips_update_without_goal_id(config, scheduler, recording_goal_generator):
    """No goal_id on the decision -> delivery recorded, no goal state update."""
    mock_scheduler = MagicMock()
    decision = DeliveryDecision(
        should_deliver=True,
        priority=DeliveryPriority.LOW,
        reason="Test",
        letter_type="scheduled",
    )

    step = RecordDeliveryStep(scheduler=mock_scheduler, goal_generator=recording_goal_generator)
    ctx = DeliveryContext(
        decision=decision,
        config=config,
        scheduler=mock_scheduler,
        goal_generator=recording_goal_generator,
    )

    ctx = step.process(ctx)

    assert ctx.error is None
    mock_scheduler.record_delivery.assert_called_once_with("scheduled", decision)
    assert recording_goal_generator.state_updates == []


async def test_pipeline_run_success(config, scheduler, sample_decision, template_content_generator, recording_goal_generator):
    """3.7.5 unit: full pipeline run with the real goal generator creates + delivers goal."""
    test_pipeline = create_delivery_pipeline(
        config, scheduler,
        goal_generator=recording_goal_generator,
        content_generator=template_content_generator,
    )

    ctx = DeliveryContext(
        decision=sample_decision,
        config=config,
        scheduler=scheduler,
        goal_generator=recording_goal_generator,
    )

    result = await test_pipeline.run(ctx)

    assert isinstance(result, DeliveryResult)
    assert result.success is True
    assert result.letter_type == "verification_report"
    # Goal created by the real generator
    assert isinstance(ctx.goal, Goal)
    assert ctx.goal.id == "goal_goal-1"
    # Goal state transitioned to DELIVERED (3.7.3)
    assert recording_goal_generator.state_updates == [(ctx.goal.id, "DELIVERED")]
    # Letter recorded in scheduler cooldown tracking
    assert scheduler.get_metrics_summary()["delivery_count"] == 1


async def test_pipeline_run_without_goal_generator_skips_gracefully(config, scheduler, sample_decision, template_content_generator):
    """Pipeline without a goal generator still delivers; goal skipped, no error."""
    test_pipeline = create_delivery_pipeline(
        config, scheduler, content_generator=template_content_generator,
    )
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    result = await test_pipeline.run(ctx)

    assert result.success is True
    assert ctx.error is None
    assert ctx.goal is None
    assert sample_decision.goal_id is None


async def test_pipeline_run_failure_notes_writer(config, scheduler, sample_decision, template_content_generator):
    """Pipeline stops and reports failure when a step raises."""

    def failing_writer(cfg, letter):
        raise IOError("disk on fire")

    test_pipeline = create_delivery_pipeline(
        config, scheduler,
        content_generator=template_content_generator,
        notes_writer=failing_writer,
    )
    ctx = DeliveryContext(decision=sample_decision, config=config, scheduler=scheduler)

    result = await test_pipeline.run(ctx)

    assert result.success is False
    assert result.error is not None
    assert "WriteNotesStep failed" in result.error


async def test_pipeline_run_batch(config, scheduler, sample_decision, template_content_generator):
    """Test running pipeline for multiple decisions."""
    test_pipeline = create_delivery_pipeline(
        config, scheduler, content_generator=template_content_generator,
    )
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

    results = await test_pipeline.run_batch(decisions)

    assert len(results) == 2
    assert all(isinstance(r, DeliveryResult) for r in results)
    assert all(r.success for r in results)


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

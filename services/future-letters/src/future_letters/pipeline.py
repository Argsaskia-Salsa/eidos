"""
Delivery Pipeline — FL-002 Variant V Pipeline Implementation
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from eidos_shared.types import DeliveryDecision

from .config import FutureLettersConfig
from .notes import append_letter, generate_letter_content, generate_letter_content_llm
from .scheduler import TeleologicalDeliveryScheduler


@dataclass
class DeliveryContext:
    """Mutable context passed through pipeline steps"""

    decision: DeliveryDecision
    config: FutureLettersConfig
    scheduler: TeleologicalDeliveryScheduler | None = None
    goal_generator: Any | None = None
    content_generator: Any | None = None
    notes_writer: Any | None = None
    llm_gateway: Any | None = None  # SharedLLMGateway instance
    content: str | None = None
    goal: Any | None = None
    letter_id: str | None = None
    error: str | None = None


class DeliveryStep:
    """Base class for pipeline steps"""

    def process(self, ctx: DeliveryContext) -> DeliveryContext:
        """Process the context. Return modified context."""
        if ctx.error:
            return ctx
        return self._execute(ctx)

    def _execute(self, ctx: DeliveryContext) -> DeliveryContext:
        raise NotImplementedError

    async def _execute_async(self, ctx: DeliveryContext) -> DeliveryContext:
        """Async version - override for async steps, or auto-detect async _execute"""
        result = self._execute(ctx)
        if hasattr(result, '__await__'):
            return await result
        return result


class CreateGoalStep(DeliveryStep):
    """
    Step 1: Create goal from spec if goal_to_create present.
    """

    def __init__(self, goal_generator: Any | None = None):
        self.goal_generator = goal_generator

    def _execute(self, ctx: DeliveryContext) -> DeliveryContext:
        if not ctx.decision.goal_to_create:
            return ctx

        goal_generator = ctx.goal_generator
        if goal_generator is None:
            goal_generator = self.goal_generator

        if goal_generator is None:
            # No goal generator available - skip goal creation, continue with delivery
            # Goal will be created post-factum by other components if needed
            return ctx

        try:
            spec = ctx.decision.goal_to_create

            if ctx.decision.goal_id:
                goal = goal_generator.create_goal(spec)
                ctx.goal = goal
            else:
                goal = goal_generator.create_goal(spec)
                ctx.goal = goal
                ctx.decision.goal_id = goal.id
        except Exception as e:
            ctx.error = f"CreateGoalStep failed: {e}"

        return ctx


class GenerateContentStep(DeliveryStep):
    """
    Step 2: Generate letter content from decision using LLM.
    """

    def __init__(self, content_generator: Any | None = None):
        self.content_generator = content_generator or generate_letter_content_llm

    async def _execute(self, ctx: DeliveryContext) -> DeliveryContext:
        if ctx.content is not None:
            return ctx

        content_generator = ctx.content_generator
        if content_generator is None:
            content_generator = self.content_generator

        if content_generator is None:
            ctx.error = "No content_generator available for GenerateContentStep"
            return ctx

        try:
            # Build context for LLM generation
            llm_context = {
                "trigger": ctx.decision.reason,
                "valence": getattr(ctx, "valence", 0.0),
                "arousal": getattr(ctx, "arousal", 0.0),
                "clarity": getattr(ctx, "clarity", 0.5),
                "formation_rate": getattr(ctx, "formation_rate", 0.0),
                "leading_motive": getattr(ctx, "leading_motive", "unknown"),
                "stress_level": getattr(ctx, "stress_level", 0.0),
                "recent_logs": getattr(ctx, "recent_logs", []),
                "hypotheses": getattr(ctx, "hypotheses", []),
            }

            # Call async LLM generator with llm_gateway from context
            ctx.content = await content_generator(
                ctx.decision.letter_type,
                ctx.config,
                llm_context,
                ctx.llm_gateway,
            )
        except Exception as e:
            # Fallback to template
            try:
                ctx.content = generate_letter_content(ctx.decision.letter_type)
            except Exception:
                ctx.error = f"GenerateContentStep failed: {e}"

        return ctx


class WriteNotesStep(DeliveryStep):
    """
    Step 3: Write letter to notes.md.
    """

    def __init__(self, notes_writer: Any | None = None):
        self.notes_writer = notes_writer or append_letter

    def _execute(self, ctx: DeliveryContext) -> DeliveryContext:
        if ctx.content is None:
            ctx.error = "No content to write in WriteNotesStep"
            return ctx

        notes_writer = ctx.notes_writer
        if notes_writer is None:
            notes_writer = self.notes_writer

        if notes_writer is None:
            ctx.error = "No notes_writer available for WriteNotesStep"
            return ctx

        try:
            if callable(notes_writer) and not hasattr(notes_writer, "write"):
                letter = {
                    "letter_id": ctx.decision.letter_id,
                    "trigger_hash": ctx.decision.trigger_hash,
                    "state": "DELIVERED",
                    "letter_type": ctx.decision.letter_type,
                    "priority": ctx.decision.priority.name,
                    "trigger": ctx.decision.reason,
                    "created": datetime.now(UTC).isoformat(),
                    "delivered": datetime.now(UTC).isoformat(),
                    "completed": None,
                    "reflected": None,
                    "title": ctx.decision.letter_type.replace("_", " ").title(),
                    "content": ctx.content,
                    "action_required": f"Deliver {ctx.decision.letter_type} letter",
                    "goal_spec_id": getattr(ctx.decision.goal_to_create, "id", None),
                }
                ctx.letter_id = notes_writer(ctx.config, letter)
            else:
                letter = {
                    "letter_id": ctx.decision.letter_id,
                    "trigger_hash": ctx.decision.trigger_hash,
                    "state": "DELIVERED",
                    "letter_type": ctx.decision.letter_type,
                    "priority": ctx.decision.priority.name,
                    "trigger": ctx.decision.reason,
                    "created": datetime.now(UTC).isoformat(),
                    "delivered": datetime.now(UTC).isoformat(),
                    "completed": None,
                    "reflected": None,
                    "title": ctx.decision.letter_type.replace("_", " ").title(),
                    "content": ctx.content,
                    "action_required": f"Deliver {ctx.decision.letter_type} letter",
                    "goal_spec_id": getattr(ctx.decision.goal_to_create, "id", None),
                }
                ctx.letter_id = notes_writer.write(letter)
        except Exception as e:
            ctx.error = f"WriteNotesStep failed: {e}"

        return ctx


class RecordDeliveryStep(DeliveryStep):
    """
    Step 4: Record delivery in scheduler, update goal state.
    """

    def __init__(
        self, scheduler: TeleologicalDeliveryScheduler | None = None, goal_generator: Any | None = None
    ):
        self.scheduler = scheduler
        self.goal_generator = goal_generator

    def _execute(self, ctx: DeliveryContext) -> DeliveryContext:
        scheduler = ctx.scheduler or self.scheduler
        goal_generator = ctx.goal_generator or self.goal_generator

        if scheduler is None:
            ctx.error = "No scheduler available for RecordDeliveryStep"
            return ctx

        try:
            scheduler.record_delivery(ctx.decision.letter_type, ctx.decision)

            if ctx.decision.goal_id and goal_generator:
                goal_generator.update_goal_state(ctx.decision.goal_id, "DELIVERED")
        except Exception as e:
            ctx.error = f"RecordDeliveryStep failed: {e}"

        return ctx


@dataclass
class DeliveryResult:
    """Result of a delivery execution"""

    success: bool
    letter_id: str
    letter_type: str
    error: str | None = None
    executed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __repr__(self):
        status = "OK" if self.success else f"FAILED: {self.error}"
        return f"DeliveryResult({self.letter_type}, {status})"


class DeliveryPipeline:
    """
    Delivery Pipeline — orchestrates delivery steps.

    Steps:
    1. CreateGoalStep — create goal from spec if goal_to_create present
    2. GenerateContentStep — generate letter content
    3. WriteNotesStep — write letter to notes.md
    4. RecordDeliveryStep — record delivery in scheduler, update goal state
    """

    def __init__(
        self,
        config: FutureLettersConfig,
        scheduler: TeleologicalDeliveryScheduler,
        goal_generator: Any | None = None,
        content_generator: Any | None = None,
        notes_writer: Any | None = None,
    ):
        self.config = config
        self.scheduler = scheduler
        self.steps = [
            CreateGoalStep(goal_generator),
            GenerateContentStep(content_generator),
            WriteNotesStep(notes_writer),
            RecordDeliveryStep(scheduler, goal_generator),
        ]

    async def run(self, ctx: DeliveryContext) -> DeliveryResult:
        """Run pipeline on context, return DeliveryResult"""
        for step in self.steps:
            ctx = await step._execute_async(ctx)
            if ctx.error:
                return DeliveryResult(
                    success=False,
                    letter_id=ctx.letter_id or "",
                    letter_type=ctx.decision.letter_type,
                    error=ctx.error,
                )

        return DeliveryResult(
            success=True, letter_id=ctx.letter_id or "", letter_type=ctx.decision.letter_type
        )

    async def run_batch(self, decisions: list[DeliveryDecision]) -> list[DeliveryResult]:
        """Run pipeline for multiple decisions"""
        results = []
        for d in decisions:
            ctx = DeliveryContext(decision=d, config=self.config, scheduler=self.scheduler)
            result = await self.run(ctx)
            results.append(result)
        return results


def create_delivery_pipeline(
    config: FutureLettersConfig,
    scheduler: TeleologicalDeliveryScheduler,
    goal_generator: Any | None = None,
    content_generator: Any | None = None,
    notes_writer: Any | None = None,
) -> DeliveryPipeline:
    """Factory function for creating a delivery pipeline with defaults"""
    return DeliveryPipeline(
        config=config,
        scheduler=scheduler,
        goal_generator=goal_generator,
        content_generator=content_generator,
        notes_writer=notes_writer,
    )

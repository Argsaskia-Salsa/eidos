"""CandidatePool — Manages harness candidate generation and rollout for Harness².

Implements Harness²'s parallel (agg) and sequential (seq) recursion modes:
- Parallel (agg): 2k candidates → k compositions
- Sequential (seq): k rounds, each builds on previous checkpoint
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from harness2.executor import Harness2Executor, RunView
from harness2.proposers import INVProposer, DOMProposer, ProposerType
from harness2.validator import HarnessValidator, HarnessEdit, ValidationContext
from harness2.surface import get_surface
from harness2.probe_scorer import ProbeScorer, ProbeScorerConfig


class RecursionMode(Enum):
    """Harness² recursion modes."""

    PARALLEL = "parallel"  # agg: 2k candidates → k compositions
    SEQUENTIAL = "sequential"  # seq: k rounds, each builds on previous checkpoint


@dataclass(frozen=True)
class Candidate:
    """A single harness candidate with its edit and rollout result."""

    candidate_id: str
    edit: HarnessEdit
    run_view: RunView | None = None
    validation_passed: bool = False
    validation_issues: list[str] = field(default_factory=list)
    score: float = 0.0  # Probe score (0-1)


@dataclass(frozen=True)
class CandidatePoolResult:
    """Result of candidate pool generation and evaluation."""

    task_id: str
    component_key: str
    mode: RecursionMode
    base_run: RunView | None = None
    base_harness: dict[str, Any] | None = None
    candidates: list[Candidate] = field(default_factory=list)
    final_candidates: list[Candidate] = field(default_factory=list)  # Top k after selection
    total_rollouts: int = 0
    budget_consumed: dict[str, int] = field(default_factory=dict)


class CandidatePool:
    """
    Generates, validates, and rolls out harness candidates.

    Flow (per Harness²):
    1. Run base harness (optional)
    2. Generate 2k candidates (k INV + k DOM) via proposers
    3. Validate each via HarnessValidator (ThreeFilter)
    4. Rollout valid candidates via Harness2Executor
    5. Score candidates (PredictStep as probe scorer)
    6. Select top k for composition (parallel) or continue (sequential)
    """

    def __init__(
        self,
        k: int = 2,  # Number of finalists
        mode: RecursionMode = RecursionMode.PARALLEL,
        max_ticks_per_rollout: int = 10,
        max_time_per_rollout: float = 60.0,
        executor: Harness2Executor | None = None,
        inv_proposer: INVProposer | None = None,
        dom_proposer: DOMProposer | None = None,
        validator: HarnessValidator | None = None,
        probe_scorer: ProbeScorer | None = None,
        probe_config: ProbeScorerConfig | None = None,
    ):
        self.k = k
        self.mode = mode
        self.executor = executor or Harness2Executor(max_ticks=max_ticks_per_rollout, max_time_seconds=max_time_per_rollout)
        self.inv_proposer = inv_proposer or INVProposer()
        self.dom_proposer = dom_proposer or DOMProposer()
        self.validator = validator or HarnessValidator()
        self.surface = get_surface()
        # Track if we created proposers (so we can close them)
        self._owns_proposers = inv_proposer is None or dom_proposer is None

        # Probe scorer for pre-filtering candidates
        self.probe_scorer = probe_scorer or ProbeScorer(config=probe_config or ProbeScorerConfig())

    def close(self):
        """Close owned proposer LLMGateways."""
        if self._owns_proposers:
            import asyncio
            try:
                loop = asyncio.get_running_loop()
                # In async context - create tasks
                if hasattr(self.inv_proposer, 'llm_gateway') and self.inv_proposer.llm_gateway:
                    loop.create_task(self.inv_proposer.llm_gateway.close())
                if hasattr(self.dom_proposer, 'llm_gateway') and self.dom_proposer.llm_gateway:
                    loop.create_task(self.dom_proposer.llm_gateway.close())
            except RuntimeError:
                # No running loop
                if hasattr(self.inv_proposer, 'llm_gateway') and self.inv_proposer.llm_gateway:
                    asyncio.run(self.inv_proposer.llm_gateway.close())
                if hasattr(self.dom_proposer, 'llm_gateway') and self.dom_proposer.llm_gateway:
                    asyncio.run(self.dom_proposer.llm_gateway.close())

    async def close_async(self):
        """Async close for use in async contexts."""
        if self._owns_proposers:
            if hasattr(self.inv_proposer, 'llm_gateway') and self.inv_proposer.llm_gateway:
                await self.inv_proposer.llm_gateway.close()
            if hasattr(self.dom_proposer, 'llm_gateway') and self.dom_proposer.llm_gateway:
                await self.dom_proposer.llm_gateway.close()

    async def run(
        self,
        task_id: str,
        component_key: str,
        context: dict[str, Any],
        base_harness: dict[str, Any] | None = None,
        experience_lessons: list[str] | None = None,
        budget_remaining: dict[str, int] | None = None,
    ) -> CandidatePoolResult:
        """Run full candidate pool pipeline."""
        budget = budget_remaining or {"R": 4000, "P": 3000}
        candidates = []

        # 1. Run base harness (if not provided)
        base_run = None
        if base_harness is not None:
            print(f"[{task_id}] Running base harness...")
            base_run = await self.executor.execute_async(
                task_id=task_id,
                harness_id="base",
                proposer_type="BASE",
                component_key=component_key,
                harness_variant=base_harness,
            )
            budget["R"] -= 1
            budget["P"] -= 1

        # 2. Generate 2k candidates (k INV + k DOM)
        print(f"[{task_id}] Generating {self.k} INV + {self.k} DOM candidates...")
        inv_edits = await self._generate_candidates(
            ProposerType.INV, task_id, component_key, context, base_harness, experience_lessons
        )
        dom_edits = await self._generate_candidates(
            ProposerType.DOM, task_id, component_key, context, base_harness, experience_lessons
        )

        all_edits = inv_edits + dom_edits
        print(f"[{task_id}] Generated {len(inv_edits)} INV + {len(dom_edits)} DOM = {len(all_edits)} total edits")

        # 3. Validate each candidate
        print(f"[{task_id}] Validating candidates...")
        valid_edits = []
        for edit in all_edits:
            validation_context = ValidationContext(
                edit=edit,
                surface=self.surface.get(component_key),
                task_id=task_id,
                budget_remaining=budget,
            )
            outcome, issues = self.validator.validate(edit, validation_context)
            if outcome.value == "pass":
                valid_edits.append(edit)
            else:
                print(f"  ✗ Validation failed: {issues}")

        print(f"[{task_id}] {len(valid_edits)}/{len(all_edits)} candidates passed validation")

        # 3.5. Probe filter (PredictStep + Hindsight) - filter before expensive rollout
        if self.probe_scorer and valid_edits:
            print(f"[{task_id}] Probe filtering {len(valid_edits)} candidates...")
            probe_passed, probe_scores = self.probe_scorer.filter_candidates(
                valid_edits,
                context,
                component_key,
            )
            valid_edits = [edit for edit, score in zip(valid_edits, probe_scores) if score.passed_threshold]
            failed_count = len([s for s in probe_scores if not s.passed_threshold])
            print(f"  Probe filter: {len(valid_edits)}/{len(valid_edits) + failed_count} candidates passed")

        # 4. Rollout valid candidates
        print(f"[{task_id}] Rolling out {len(valid_edits)} valid candidates...")
        candidates = []
        for i, edit in enumerate(valid_edits):
            if budget["R"] <= 0 or budget["P"] <= 0:
                print(f"  Budget exhausted, stopping at candidate {i}")
                break

            run_view = await self.executor.execute_async(
                task_id=task_id,
                harness_id=f"candidate_{i:03d}",
                proposer_type=edit.proposer_type,
                component_key=component_key,
                harness_variant=self._apply_edit(base_harness, edit) if base_harness else None,
            )

            candidate = Candidate(
                candidate_id=f"candidate_{i:03d}",
                edit=edit,
                run_view=run_view,
                validation_passed=True,
            )
            candidates.append(candidate)
            budget["R"] -= 1
            budget["P"] -= 1

        # 5. Score candidates (PredictStep as probe scorer)
        print(f"[{task_id}] Scoring {len(candidates)} candidates...")
        scored_candidates = self._score_candidates(candidates, context)

        # 6. Select top k
        final_candidates = sorted(scored_candidates, key=lambda c: c.score, reverse=True)[:self.k]

        print(f"[{task_id}] Selected top {len(final_candidates)} finalists:")
        for c in final_candidates:
            print(f"  {c.candidate_id}: score={c.score:.3f}, proposer={c.edit.proposer_type}")

        return CandidatePoolResult(
            task_id=task_id,
            component_key=component_key,
            mode=self.mode,
            base_run=base_run,
            base_harness=base_harness,
            candidates=candidates,
            final_candidates=final_candidates,
            total_rollouts=1 + len(candidates) if base_run else len(candidates),
            budget_consumed={"R": 1 + len(candidates) if base_run else len(candidates), "P": 1 + len(candidates) if base_run else len(candidates)},
        )

    async def _generate_candidates(
        self,
        proposer_type: ProposerType,
        task_id: str,
        component_key: str,
        context: dict[str, Any],
        base_harness: dict[str, Any] | None,
        experience_lessons: list[str] | None,
    ) -> list[HarnessEdit]:
        """Generate candidate edits using appropriate proposer."""
        proposer = self.inv_proposer if proposer_type == ProposerType.INV else self.dom_proposer

        try:
            edits = await proposer.propose(
                task_id=task_id,
                component_key=component_key,
                context=context,
                current_harness=base_harness,
                experience_lessons=experience_lessons,
            )
            # Limit to k per proposer type
            return edits[:self.k]
        except Exception as e:
            print(f"  Proposer {proposer_type.value} failed: {e}")
            return []

    def _score_candidates(self, candidates: list[Candidate], context: dict[str, Any]) -> list[Candidate]:
        """
        Score candidates using rollout metrics.

        Harness² uses actual rollout as probe; CA can use PredictStep.forward_model
        + Hindsight recall for simulated probe scoring.

        Note: Pre-filtering with ProbeScorer is now done in run() before rollout.
        """
        scored = []
        for candidate in candidates:
            if candidate.run_view is None:
                candidate = Candidate(
                    candidate_id=candidate.candidate_id,
                    edit=candidate.edit,
                    run_view=candidate.run_view,
                    validation_passed=candidate.validation_passed,
                    validation_issues=candidate.validation_issues,
                    score=0.0,
                )
                scored.append(candidate)
                continue

            # Score based on rollout metrics
            metrics = candidate.run_view.metrics

            # Composite score: success rate, speed, stress, dream quality
            action_success = 0.0
            total_actions = metrics.actions_executed + metrics.actions_failed
            if total_actions > 0:
                action_success = metrics.actions_executed / total_actions

            # Stress penalty
            stress_penalty = min(metrics.stress_events * 0.1, 0.5)

            # Dream bonus
            dream_bonus = min(metrics.dream_cycles * 0.05, 0.2)

            # Tick efficiency (lower is better, normalize)
            tick_efficiency = 1.0 / (1.0 + metrics.total_time_ms / 10000.0) if metrics.tick_count > 0 else 0.0

            # Weighted score
            score = (
                0.4 * action_success +
                0.2 * tick_efficiency +
                0.2 * (1.0 - stress_penalty) +
                0.1 * dream_bonus +
                0.1 * (1.0 if candidate.run_view.status == "completed" else 0.0)
            )

            scored.append(Candidate(
                candidate_id=candidate.candidate_id,
                edit=candidate.edit,
                run_view=candidate.run_view,
                validation_passed=candidate.validation_passed,
                validation_issues=candidate.validation_issues,
                score=score,
            ))

        return scored

    def _apply_edit(self, base_harness: dict[str, Any], edit: HarnessEdit) -> dict[str, Any]:
        """Apply a harness edit to base harness config (placeholder)."""
        # In production, would merge diff into harness config
        return base_harness.copy() if base_harness else {}


def create_candidate_pool(
    k: int = 2,
    mode: RecursionMode = RecursionMode.PARALLEL,
    max_ticks: int = 10,
    max_time: float = 60.0,
    probe_config: ProbeScorerConfig | None = None,
) -> CandidatePool:
    """Factory for CandidatePool."""
    return CandidatePool(
        k=k,
        mode=mode,
        max_ticks_per_rollout=max_ticks,
        max_time_per_rollout=max_time,
        probe_config=probe_config,
    )


if __name__ == "__main__":
    pool = create_candidate_pool(k=2, mode=RecursionMode.PARALLEL)
    print(f"CandidatePool initialized: k={pool.k}, mode={pool.mode.value}")
    print(f"INV Proposer: ready")
    print(f"DOM Proposer: ready")
    print(f"Executor: ready")
    print(f"Validator: ready")
"""
Composer + Selector for Harness² — Merge candidates and blind selection over deliverables.

Implements Harness²'s composition (parallel/sequential) and blind selection:
- Composer: Merge INV/DOM candidates into final harness
- Selector: Blind selection over deliverables (Coverage→Correctness→Fidelity→Consistency→Fitness→Finish)
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from harness2.candidate_pool import Candidate, CandidatePoolResult
from harness2.executor import RunView


class SelectionCriterion(Enum):
    """Harness² selection criteria in priority order."""
    COVERAGE = "coverage"           # Does it address the task requirements?
    CORRECTNESS = "correctness"     # Is it factually/technically correct?
    FIDELITY = "fidelity"           # Does it match the intended behavior?
    CONSISTENCY = "consistency"     # Internally consistent?
    FITNESS = "fitness"             # Operational fitness (latency, resources, etc.)
    FINISH = "finish"               # Complete and polished?


@dataclass(frozen=True)
class SelectionScore:
    """Scores for a single deliverable across all criteria."""
    deliverable_name: str
    scores: dict[SelectionCriterion, float]  # 0-1 per criterion
    overall: float
    rationale: str = ""


@dataclass(frozen=True)
class ComposedHarness:
    """Result of composing multiple candidates into a final harness."""
    task_id: str
    component_key: str
    base_harness: dict[str, Any]
    candidate_edits: list[Candidate]
    composed_config: dict[str, Any]
    composition_log: list[str] = field(default_factory=list)
    run_view: RunView | None = None
    validation_passed: bool = False


class Composer:
    """
    Merges INV/DOM candidates into final harness.
    
    Parallel (agg): Merge all k finalists into one harness
    Sequential (seq): Apply top candidate, then next on top of result
    """

    def __init__(self, keep_base: bool = True):
        """
        Args:
            keep_base: If True, KEEP_BASE is valid outcome (no edit if all candidates worse)
        """
        self.keep_base = keep_base

    def compose(
        self,
        pool_result: CandidatePoolResult,
        mode: str = "parallel",
    ) -> ComposedHarness:
        """
        Compose finalists into a harness.
        
        Args:
            pool_result: Result from CandidatePool with final_candidates
            mode: "parallel" (merge all) or "sequential" (apply one by one)
            
        Returns:
            ComposedHarness with merged configuration
        """
        base_harness = pool_result.base_harness if hasattr(pool_result, 'base_harness') else (pool_result.base_run.final_state if pool_result.base_run else {})
        
        if not pool_result.final_candidates:
            return ComposedHarness(
                task_id=pool_result.task_id,
                component_key=pool_result.component_key,
                base_harness=base_harness,
                candidate_edits=[],
                composed_config={},
                composition_log=["No finalists to compose"],
            )

        composition_log = []
        composed_config = base_harness.copy() if base_harness else {}

        if mode == "parallel":
            # Merge all finalists simultaneously
            for candidate in pool_result.final_candidates:
                self._apply_candidate_edit(composed_config, candidate, composition_log)
        else:
            # Sequential: apply in score order
            for candidate in sorted(pool_result.final_candidates, key=lambda c: c.score, reverse=True):
                self._apply_candidate_edit(composed_config, candidate, composition_log)
                composition_log.append(f"Applied {candidate.candidate_id} (score={candidate.score:.3f})")

        # Check if we should keep base (all candidates worse than base)
        if self.keep_base and pool_result.base_run:
            base_score = self._score_run(pool_result.base_run)
            best_candidate_score = max(c.score for c in pool_result.final_candidates)
            if base_score >= best_candidate_score:
                composition_log.append(f"KEEP_BASE: base score ({base_score:.3f}) >= best candidate ({best_candidate_score:.3f})")
                return ComposedHarness(
                    task_id=pool_result.task_id,
                    component_key=pool_result.component_key,
                    base_harness=base_harness,
                    candidate_edits=pool_result.final_candidates,
                    composed_config=base_harness,
                    composition_log=composition_log,
                )

        return ComposedHarness(
            task_id=pool_result.task_id,
            component_key=pool_result.component_key,
            base_harness=pool_result.base_harness or {},
            candidate_edits=pool_result.final_candidates,
            composed_config=composed_config,
            composition_log=composition_log,
        )

    def _apply_candidate_edit(
        self,
        config: dict[str, Any],
        candidate: Candidate,
        log: list[str],
    ) -> None:
        """Apply a candidate's edit to the harness config."""
        # In production, would merge the diff into the appropriate component config
        edit = candidate.edit
        log.append(f"Merged edit to {edit.component_key}:{edit.file_path} from {edit.proposer_type}")
        
        # Track which files were modified
        if "modified_files" not in config:
            config["modified_files"] = []
        config["modified_files"].append({
            "file": edit.file_path,
            "proposer": edit.proposer_type,
            "rationale": edit.rationale,
        })

    def _score_run(self, run_view: RunView) -> float:
        """Score a run using same metric as CandidatePool."""
        metrics = run_view.metrics
        action_success = 0.0
        total_actions = metrics.actions_executed + metrics.actions_failed
        if total_actions > 0:
            action_success = metrics.actions_executed / total_actions
        stress_penalty = min(metrics.stress_events * 0.1, 0.5)
        dream_bonus = min(metrics.dream_cycles * 0.05, 0.2)
        tick_efficiency = 1.0 / (1.0 + metrics.total_time_ms / 10000.0) if metrics.tick_count > 0 else 0.0
        
        return (
            0.4 * action_success +
            0.2 * tick_efficiency +
            0.2 * (1.0 - stress_penalty) +
            0.1 * dream_bonus +
            0.1 * (1.0 if run_view.status == "completed" else 0.0)
        )


class Selector:
    """
    Blind selection over deliverables (not harnesses).
    
    Harness² selection criteria (priority order):
    1. Coverage - addresses task requirements
    2. Correctness - factually/technically correct
    3. Fidelity - matches intended behavior
    4. Consistency - internally consistent
    4. Fitness - operational fitness (latency, resources)
    5. Finish - complete and polished
    
    "Length and polish are not merits"
    """

    def __init__(self, yardstick: str = ""):
        self.yardstick = yardstick

    def select(
        self,
        composed_harnesses: list[ComposedHarness],
        deliverables: list[Any],
        context: dict[str, Any],
    ) -> tuple[ComposedHarness | None, list[SelectionScore]]:
        """
        Select best composed harness via blind evaluation of deliverables.
        
        Args:
            composed_harnesses: List of composed harnesses to evaluate
            deliverables: Deliverables from each harness rollout
            context: Task context
            
        Returns:
            (best_harness, selection_scores)
        """
        if not composed_harnesses:
            return None, []

        # For now, score based on run_view metrics
        # In production, would evaluate actual deliverable artifacts
        scores = []
        for harness in composed_harnesses:
            if harness.run_view is None:
                score = SelectionScore(
                    deliverable_name=harness.task_id,
                    scores={c: 0.0 for c in SelectionCriterion},
                    overall=0.0,
                    rationale="No run data",
                )
            else:
                score = self._score_deliverable(harness.run_view, context)
            scores.append(score)

        # Select highest overall score
        best_idx = max(range(len(scores)), key=lambda i: scores[i].overall)
        best_harness = composed_harnesses[best_idx]
        
        return best_harness, scores

    def _score_deliverable(self, run_view: RunView, context: dict[str, Any]) -> SelectionScore:
        """Score a run's deliverables across all criteria."""
        metrics = run_view.metrics
        
        # Coverage: did it complete the task?
        coverage = 1.0 if run_view.status == "completed" else 0.5
        if metrics.goals_completed > 0:
            coverage = min(1.0, metrics.goals_completed / max(1, metrics.goals_completed + metrics.goals_failed))
        
        # Correctness: action success rate
        total_actions = metrics.actions_executed + metrics.actions_failed
        correctness = metrics.actions_executed / total_actions if total_actions > 0 else 0.5
        
        # Fidelity: how close to expected behavior (proxy: low stress, dream cycles)
        fidelity = 1.0 - min(metrics.stress_events * 0.15, 0.6)
        if metrics.dream_cycles > 0:
            fidelity += 0.1
        
        # Consistency: no contradictory actions (proxy: ThreeFilter pass rate)
        total_filters = metrics.three_filter_passes + metrics.three_filter_fails + metrics.three_filter_defers
        consistency = metrics.three_filter_passes / total_filters if total_filters > 0 else 0.5
        
        # Fitness: operational efficiency
        fitness = 1.0 / (1.0 + metrics.total_time_ms / 5000.0) if metrics.tick_count > 0 else 0.0
        
        # Finish: completeness
        finish = 1.0 if run_view.status == "completed" and metrics.tick_count > 0 else 0.5
        
        scores = {
            SelectionCriterion.COVERAGE: coverage,
            SelectionCriterion.CORRECTNESS: correctness,
            SelectionCriterion.FIDELITY: min(1.0, fidelity),
            SelectionCriterion.CONSISTENCY: consistency,
            SelectionCriterion.FITNESS: fitness,
            SelectionCriterion.FINISH: finish,
        }
        
        # Weighted overall (priority order weights)
        weights = {
            SelectionCriterion.COVERAGE: 0.25,
            SelectionCriterion.CORRECTNESS: 0.20,
            SelectionCriterion.FIDELITY: 0.20,
            SelectionCriterion.CONSISTENCY: 0.15,
            SelectionCriterion.FITNESS: 0.10,
            SelectionCriterion.FINISH: 0.10,
        }
        
        overall = sum(scores[c] * weights[c] for c in SelectionCriterion)
        
        rationale = (
            f"Coverage={coverage:.2f}, Correctness={correctness:.2f}, "
            f"Fidelity={fidelity:.2f}, Consistency={consistency:.2f}, "
            f"Fitness={fitness:.2f}, Finish={finish:.2f}"
        )
        
        return SelectionScore(
            deliverable_name=run_view.harness_id,
            scores=scores,
            overall=overall,
            rationale=rationale,
        )


def create_composer(keep_base: bool = True) -> Composer:
    """Factory for Composer."""
    return Composer(keep_base=keep_base)


def create_selector(yardstick: str = "") -> Selector:
    """Factory for Selector."""
    return Selector(yardstick=yardstick)


if __name__ == "__main__":
    composer = create_composer()
    selector = create_selector()
    print("Composer + Selector initialized")
    print(f"KEEP_BASE: {composer.keep_base}")
    print(f"Selection criteria: {[c.value for c in SelectionCriterion]}")
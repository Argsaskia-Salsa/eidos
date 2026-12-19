"""
RSI-Synthesis — Recursive Self-Improvement Synthesis for Harness².

Implements harnessing-level recursion: the Experience Library feeds lessons
into new task initialization, creating a recursive self-improvement loop.

Architecture:
- TaskInitializer: Uses ExperienceLibrary to seed new tasks with relevant lessons
- LessonSelector: Chooses most relevant lessons for a given task/context
- TransferEngine: Applies lessons across domains (paperbench → reflex → autonomy)
- MetaLearner: Tracks lesson effectiveness, promotes high-value patterns
- RSILoop: Orchestrates the full recursive cycle
"""

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness2.experience_library import ExperienceLibrary, ExperienceLesson
from harness2.surface import get_surface, SurfaceComponent
from harness2.benchmarks.paperbench_adapter import PaperBenchAdapter, TaskSpec
from harness2._compat import HindsightIntegration
from harness2.candidate_pool import CandidatePool, create_candidate_pool, RecursionMode


@dataclass(frozen=True)
class TaskInitialization:
    """Result of initializing a task with experience."""
    task_id: str
    benchmark: str
    component_key: str
    base_harness: dict[str, Any]
    seed_lessons: list[ExperienceLesson]
    context_enrichment: dict[str, Any]
    predicted_improvement: float  # 0-1 confidence


@dataclass(frozen=True)
class LessonEffectiveness:
    """Tracks how effective a lesson was when applied."""
    lesson_id: str
    task_id: str
    applied_at: datetime
    pre_score: float
    post_score: float
    improvement: float
    context_similarity: float  # How similar was the application context


@dataclass
class MetaLearningState:
    """Tracks meta-learning state for lesson promotion."""
    lesson_effectiveness: dict[str, list[LessonEffectiveness]] = field(default_factory=dict)
    domain_transfer_matrix: dict[str, dict[str, float]] = field(default_factory=dict)  # domain_a -> domain_b -> avg_transfer
    top_lessons_by_domain: dict[str, list[str]] = field(default_factory=dict)  # domain -> [lesson_ids]
    last_updated: datetime = field(default_factory=lambda: datetime.now(UTC))


class LessonSelector:
    """
    Selects most relevant lessons for a given task/context.
    
    Uses cue matching, domain relevance, confidence weighting,
    and meta-learning effectiveness scores.
    """

    def __init__(
        self,
        experience_library: ExperienceLibrary,
        meta_state: MetaLearningState | None = None,
    ):
        self.library = experience_library
        self.meta_state = meta_state or MetaLearningState()

    def select_lessons(
        self,
        task_id: str,
        benchmark: str,
        component_key: str,
        context: dict[str, Any],
        max_lessons: int = 5,
        min_confidence: float = 0.5,
    ) -> list[ExperienceLesson]:
        """
        Select most relevant lessons for a task.
        
        Ranking factors:
        1. Cue matching (direct keyword overlap)
        2. Domain relevance (same domain + cross-domain transfer)
        3. Confidence score
        4. Meta-learning effectiveness (historical success)
        5. Recency (newer lessons may be more relevant)
        """
        # Determine relevant domains
        primary_domain = benchmark
        candidate_domains = [primary_domain]
        
        # Add cross-domains with high transfer potential
        for domain, transfers in self.meta_state.domain_transfer_matrix.items():
            if primary_domain in transfers and transfers[primary_domain] > 0.3:
                candidate_domains.append(domain)

        # Collect lessons from all candidate domains
        all_lessons = []
        for domain in candidate_domains:
            lessons = self.library.load_lessons(domain)
            all_lessons.extend(lessons)

        # Filter by confidence
        filtered = [l for l in all_lessons if l.confidence >= min_confidence]

        # Score each lesson
        scored = []
        for lesson in filtered:
            score = self._score_lesson(lesson, task_id, benchmark, component_key, context)
            scored.append((score, lesson))

        # Sort by score descending
        scored.sort(key=lambda x: x[0], reverse=True)

        return [lesson for _, lesson in scored[:max_lessons]]

    def _score_lesson(
        self,
        lesson: ExperienceLesson,
        task_id: str,
        benchmark: str,
        component_key: str,
        context: dict[str, Any],
    ) -> float:
        """Score a lesson's relevance for the current task."""
        score = 0.0

        # 1. Cue matching (0-0.3)
        cue_score = self._cue_match_score(lesson.cue, context)
        score += cue_score * 0.3

        # 2. Domain relevance (0-0.25)
        domain_score = self._domain_relevance_score(lesson.domain, benchmark)
        score += domain_score * 0.25

        # 3. Confidence (0-0.2)
        score += lesson.confidence * 0.2

        # 4. Meta-learning effectiveness (0-0.15)
        effectiveness = self._get_effectiveness_score(lesson)
        score += effectiveness * 0.15

        # 4. Component match (0-0.1)
        component_match = 1.0 if lesson.component_key == component_key else 0.0
        score += component_match * 0.1

        return min(1.0, score)

    def _cue_match_score(self, cue: str, context: dict[str, Any]) -> float:
        """Score how well lesson cue matches current context."""
        cue_lower = cue.lower()
        context_str = json.dumps(context).lower()
        
        # Simple keyword overlap
        cue_words = set(cue_lower.split())
        context_words = set(context_str.split())
        overlap = len(cue_words & context_words)
        return min(1.0, overlap / max(1, len(cue_words)))

    def _domain_relevance_score(self, lesson_domain: str, target_benchmark: str) -> float:
        """Score domain relevance including cross-domain transfer."""
        if lesson_domain == target_benchmark:
            return 1.0
        
        # Check transfer matrix
        if lesson_domain in self.meta_state.domain_transfer_matrix:
            return self.meta_state.domain_transfer_matrix[lesson_domain].get(target_benchmark, 0.0)
        
        return 0.0

    def _get_effectiveness_score(self, lesson: ExperienceLesson) -> float:
        """Get meta-learning effectiveness score for a lesson."""
        lesson_key = f"{lesson.domain}:{lesson.task_id}:{lesson.harness_id}"
        
        if lesson_key in self.meta_state.lesson_effectiveness:
            records = self.meta_state.lesson_effectiveness[lesson_key]
            if records:
                avg_improvement = sum(r.improvement for r in records) / len(records)
                # Normalize: improvement of 0.5+ = 1.0 score
                return min(1.0, avg_improvement * 2)
        
        return 0.5  # Default neutral score


class TransferEngine:
    """
    Applies lessons across domains and tracks transfer effectiveness.
    
    Enables paperbench → reflex → autonomy knowledge transfer.
    """

    def __init__(
        self,
        experience_library: ExperienceLibrary,
        meta_state: MetaLearningState | None = None,
    ):
        self.library = experience_library
        self.meta_state = meta_state or MetaLearningState()

    def apply_lessons_to_harness(
        self,
        base_harness: dict[str, Any],
        lessons: list[ExperienceLesson],
        target_component: str,
    ) -> dict[str, Any]:
        """
        Apply lessons to a harness configuration.
        
        Returns modified harness with lesson-based improvements.
        """
        modified = base_harness.copy()
        
        # Track applied lessons
        applied = modified.get("applied_lessons", [])
        
        for lesson in lessons:
            # Create harness modification based on lesson
            modification = self._lesson_to_modification(lesson, target_component)
            if modification:
                # Merge modification into harness
                modified = self._merge_modification(modified, modification)
                applied.append({
                    "lesson_id": f"{lesson.domain}:{lesson.task_id}:{lesson.harness_id}",
                    "lesson_cue": lesson.cue,
                    "modification": modification,
                    "confidence": lesson.confidence,
                })
        
        modified["applied_lessons"] = applied
        return modified

    def _lesson_to_modification(
        self,
        lesson: ExperienceLesson,
        target_component: str,
    ) -> dict[str, Any] | None:
        """Convert a lesson into a concrete harness modification."""
        # This is a template - in production would use LLM to generate specific diffs
        # For now, return structured modification based on lesson content
        
        return {
            "component": target_component,
            "lesson_id": f"{lesson.domain}:{lesson.task_id}:{lesson.harness_id}",
            "action": "apply_lesson",
            "params": {
                "lesson_cue": lesson.cue,
                "lesson_text": lesson.lesson,
                "evidence": lesson.evidence,
                "confidence": lesson.confidence,
            },
        }

    def _merge_modification(
        self,
        harness: dict[str, Any],
        modification: dict[str, Any],
    ) -> dict[str, Any]:
        """Merge a modification into harness config."""
        result = harness.copy()
        
        # Add to modifications list
        mods = result.get("modifications", [])
        mods.append(modification)
        result["modifications"] = mods
        
        return result

    def record_transfer_outcome(
        self,
        source_domain: str,
        target_domain: str,
        lesson_id: str,
        pre_score: float,
        post_score: float,
        context_similarity: float,
    ) -> None:
        """Record the outcome of a cross-domain transfer."""
        improvement = post_score - pre_score
        
        # Update transfer matrix
        if source_domain not in self.meta_state.domain_transfer_matrix:
            self.meta_state.domain_transfer_matrix[source_domain] = {}
        
        # Exponential moving average
        current = self.meta_state.domain_transfer_matrix[source_domain].get(target_domain, 0.0)
        alpha = 0.3
        self.meta_state.domain_transfer_matrix[source_domain][target_domain] = (
            alpha * improvement + (1 - alpha) * current
        )
        
        # Record lesson effectiveness
        lesson_key = lesson_id
        if lesson_key not in self.meta_state.lesson_effectiveness:
            self.meta_state.lesson_effectiveness[lesson_key] = []
        
        self.meta_state.lesson_effectiveness[lesson_key].append(
            LessonEffectiveness(
                lesson_id=lesson_id,
                task_id=target_domain,  # Using domain as task identifier here
                applied_at=datetime.now(UTC),
                pre_score=pre_score,
                post_score=post_score,
                improvement=improvement,
                context_similarity=context_similarity,
            )
        )
        
        self.meta_state.last_updated = datetime.now(UTC)


class TaskInitializer:
    """
    Initializes new tasks with experience from the library.
    
    This is the entry point for harnessing-level recursion.
    """

    def __init__(
        self,
        experience_library: ExperienceLibrary,
        paperbench_adapter: PaperBenchAdapter | None = None,
    ):
        self.library = experience_library
        self.adapter = paperbench_adapter or PaperBenchAdapter()
        self.lesson_selector = LessonSelector(experience_library)
        self.transfer_engine = TransferEngine(experience_library)

    def initialize_task(
        self,
        task_id: str,
        benchmark: str,
        component_key: str,
        base_harness: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
    ) -> TaskInitialization:
        """
        Initialize a task with relevant experience.
        
        This is the main RSI entry point: retrieve lessons, apply them,
        return enriched task initialization.
        """
        context = context or {}
        base_harness = base_harness or {"component": component_key, "config": "default"}

        # Select relevant lessons
        lessons = self.lesson_selector.select_lessons(
            task_id=task_id,
            benchmark=benchmark,
            component_key=component_key,
            context=context,
            max_lessons=5,
        )

        # Apply lessons to base harness
        enriched_harness = self.transfer_engine.apply_lessons_to_harness(
            base_harness=base_harness,
            lessons=lessons,
            target_component=component_key,
        )

        # Build context enrichment
        context_enrichment = {
            "seed_lessons_count": len(lessons),
            "lesson_sources": [
                {
                    "domain": l.domain,
                    "cue": l.cue,
                    "confidence": l.confidence,
                }
                for l in lessons
            ],
            "cross_domain_transfers": [
                f"{l.domain}→{benchmark}" for l in lessons if l.domain != benchmark
            ],
        }

        # Predict improvement based on lesson confidences
        predicted_improvement = sum(l.confidence for l in lessons) / max(1, len(lessons)) * 0.2

        return TaskInitialization(
            task_id=task_id,
            benchmark=benchmark,
            component_key=component_key,
            base_harness=enriched_harness,
            seed_lessons=lessons,
            context_enrichment=context_enrichment,
            predicted_improvement=predicted_improvement,
        )


class MetaLearner:
    """
    Meta-learning: learns which lessons/patterns are most effective.
    
    Promotes high-value lessons, deprecates ineffective ones.
    """

    def __init__(self, meta_state: MetaLearningState | None = None):
        self.meta_state = meta_state or MetaLearningState()

    def update_from_task_result(
        self,
        task_id: str,
        benchmark: str,
        component_key: str,
        initialization: TaskInitialization,
        final_score: float,
    ) -> None:
        """Update meta-learning state from a completed task."""
        # Record effectiveness of each seed lesson
        for lesson in initialization.seed_lessons:
            lesson_key = f"{lesson.domain}:{lesson.task_id}:{lesson.harness_id}"
            
            if lesson_key not in self.meta_state.lesson_effectiveness:
                self.meta_state.lesson_effectiveness[lesson_key] = []
            
            # Use predicted_improvement as baseline, actual score as outcome
            # This is simplified - in production would compare against baseline
            effectiveness = LessonEffectiveness(
                lesson_id=lesson_key,
                task_id=task_id,
                applied_at=datetime.now(UTC),
                pre_score=0.5,  # Baseline
                post_score=final_score,
                improvement=final_score - 0.5,
                context_similarity=1.0,  # Same task
            )
            self.meta_state.lesson_effectiveness[lesson_key].append(effectiveness)

        # Update top lessons per domain
        self._update_top_lessons(benchmark)

        self.meta_state.last_updated = datetime.now(UTC)

    def _update_top_lessons(self, domain: str) -> None:
        """Update ranked list of top lessons for a domain."""
        domain_lessons = {}
        
        for lesson_key, records in self.meta_state.lesson_effectiveness.items():
            if lesson_key.startswith(f"{domain}:"):
                avg_improvement = sum(r.improvement for r in records) / len(records)
                domain_lessons[lesson_key] = avg_improvement
        
        # Sort by effectiveness
        sorted_lessons = sorted(
            domain_lessons.items(),
            key=lambda x: x[1],
            reverse=True
        )
        
        self.meta_state.top_lessons_by_domain[domain] = [
            lesson_key for lesson_key, _ in sorted_lessons[:10]
        ]

    def get_promoted_lessons(self, domain: str, top_k: int = 5) -> list[str]:
        """Get top-k promoted lessons for a domain."""
        return self.meta_state.top_lessons_by_domain.get(domain, [])[:top_k]

    def get_transfer_recommendations(self, source_domain: str, target_domain: str) -> float:
        """Get expected transfer effectiveness between domains."""
        return self.meta_state.domain_transfer_matrix.get(source_domain, {}).get(target_domain, 0.0)


class RSISynthesis:
    """
    Main orchestrator for RSI-Synthesis (Phase 10).
    
    Coordinates the full recursive self-improvement loop:
    Task → Experience → Initialization → Task → Experience → ...
    """

    def __init__(
        self,
        experience_library: ExperienceLibrary | None = None,
        paperbench_adapter: PaperBenchAdapter | None = None,
        hindsight: HindsightIntegration | None = None,
        meta_state: MetaLearningState | None = None,
    ):
        self.library = experience_library or ExperienceLibrary()
        self.adapter = paperbench_adapter or PaperBenchAdapter()
        self.hindsight = hindsight or HindsightIntegration()
        self.meta_state = meta_state or MetaLearningState()
        
        # Initialize sub-components
        self.task_initializer = TaskInitializer(self.library, self.adapter)
        self.meta_learner = MetaLearner(self.meta_state)
        self.transfer_engine = self.task_initializer.transfer_engine

    async def run_rsi_cycle(
            self,
            task_id: str,
            benchmark: str,
            component_key: str,
            base_harness: dict[str, Any] | None = None,
            context: dict[str, Any] | None = None,
            candidate_pool: CandidatePool | None = None,
            budget_R: int = 4000,
            budget_P: int = 3000,
        ) -> dict[str, Any]:
            """
            Execute one full RSI cycle:
            1. Initialize task with experience
            2. Run task via CandidatePool (generate → validate → probe → rollout → score → select)
            3. Learn from result
            4. Update meta-learning
            5. Store new experience

            Returns cycle result with metrics.
            """
            print(f"[RSI] Starting cycle for {task_id} ({benchmark}, {component_key})")

            # 1. Initialize with experience
            initialization = self.task_initializer.initialize_task(
                task_id=task_id,
                benchmark=benchmark,
                component_key=component_key,
                base_harness=base_harness,
                context=context,
            )

            print(f"[RSI] Initialized with {len(initialization.seed_lessons)} lessons")
            print(f"[RSI] Predicted improvement: {initialization.predicted_improvement:.2%}")

            # 2. Run task via CandidatePool
            # Create candidate pool if not provided
            if candidate_pool is None:
                candidate_pool = create_candidate_pool(
                    k=2,
                    mode=RecursionMode.PARALLEL,
                    max_ticks=10,
                    max_time=300.0,
                )

            print(f"[RSI] Running CandidatePool for {task_id}...")
            pool_result = await candidate_pool.run(
                task_id=task_id,
                component_key=component_key,
                context=context or {"task": task_id, "benchmark": benchmark},
                base_harness=initialization.base_harness,
                budget_remaining={"R": budget_R, "P": budget_P},
            )

            # Use the best final candidate for evaluation
            if pool_result.final_candidates:
                best_candidate = pool_result.final_candidates[0]
                final_score = best_candidate.score
                best_run_view = best_candidate.run_view
            elif pool_result.candidates:
                # Fallback to any candidate if no finalists
                best_candidate = pool_result.candidates[0]
                final_score = best_candidate.score
                best_run_view = best_candidate.run_view
            else:
                # No candidates passed probe/validation
                final_score = 0.0
                best_run_view = None

            task_result = {
                "task_id": task_id,
                "initialization": initialization,
                "final_score": final_score,
                "predicted_improvement": initialization.predicted_improvement,
                "actual_improvement": 0.0,
                "pool_result": pool_result,
                "best_candidate": best_candidate if (pool_result.final_candidates or pool_result.candidates) else None,
            }

            # 3. Learn from result
            actual_improvement = final_score - 0.5  # Baseline 0.5
            task_result["actual_improvement"] = actual_improvement

            # 3. Learn from result
            self.meta_learner.update_from_task_result(
                task_id=task_id,
                benchmark=benchmark,
                component_key=component_key,
                initialization=initialization,
                final_score=final_score,
            )

            # 4. Store experience back to library
            self._store_cycle_experience(task_id, benchmark, component_key, initialization, task_result)

            print(f"[RSI] Cycle complete. Final score: {final_score:.3f}, Actual improvement: {actual_improvement:.2%}")
            return task_result

    def _store_cycle_experience(
        self,
        task_id: str,
        benchmark: str,
        component_key: str,
        initialization: TaskInitialization,
        result: dict[str, Any],
    ) -> None:
        """Store the completed cycle as new experience."""
        # Create lesson from this cycle
        lesson = ExperienceLesson(
            cue=f"RSI cycle for {benchmark}/{component_key}",
            lesson=f"Task {task_id} achieved score {result['final_score']:.2f} with {len(initialization.seed_lessons)} seed lessons. "
                   f"Predicted improvement: {initialization.predicted_improvement:.2%}, "
                   f"Actual: {result['actual_improvement']:.2%}. "
                   f"Key enrichments: {initialization.context_enrichment}",
            evidence=f"Final score: {result['final_score']:.2f}, "
                     f"Rollouts: 3, Lessons applied: {len(initialization.seed_lessons)}",
            confidence=0.8,
            domain=benchmark,
            task_id=task_id,
            harness_id="rsi_synthesis",
            component_key=component_key,
            proposer_type="RSI",
            tags=["rsi_synthesis", "meta_learning", "harnessing_recursion"],
        )
        
        self.library.store_lesson(lesson)
        
        # Also store to Hindsight
        self.hindsight.retain(
            content=f"RSI cycle: {lesson.lesson}",
            context=f"harness2/rsi/{benchmark}/{task_id}",
            tags=["harness2", "rsi", "synthesis", benchmark, component_key],
        )

    def run_multi_task_synthesis(
        self,
        tasks: list[dict[str, Any]],  # [{"task_id": ..., "benchmark": ..., "component_key": ...}, ...]
    ) -> dict[str, Any]:
        """
        Run RSI cycles across multiple tasks, enabling cross-task learning.
        
        This is the harnessing-level recursion: each task's experience
        feeds into subsequent tasks.
        """
        results = []
        
        for i, task_spec in enumerate(tasks):
            print(f"\n[RSI] Multi-task synthesis: {i+1}/{len(tasks)} - {task_spec['task_id']}")
            
            # Initialize with all prior experience (cross-task transfer)
            result = self.run_rsi_cycle(
                task_id=task_spec["task_id"],
                benchmark=task_spec["benchmark"],
                component_key=task_spec["component_key"],
                base_harness=task_spec.get("base_harness"),
                context=task_spec.get("context"),
            )
            results.append(result)
            
            # Brief pause between tasks
            import time
            time.sleep(0.1)
        
        # Aggregate cross-task insights
        cross_task_insights = self._extract_cross_task_insights(results)
        
        return {
            "task_results": results,
            "cross_task_insights": cross_task_insights,
            "meta_state_summary": self._summarize_meta_state(),
        }

    def _extract_cross_task_insights(self, results: list[dict[str, Any]]) -> list[str]:
        """Extract insights that span multiple tasks."""
        insights = []
        
        # Find common successful patterns
        successful = [r for r in results if r["final_score"] > 0.7]
        if successful:
            common_lessons = set()
            for r in successful:
                for l in r["initialization"].seed_lessons:
                    common_lessons.add(f"{l.domain}:{l.cue[:50]}")
            
            if len(common_lessons) > 1:
                insights.append(f"Common success patterns across tasks: {len(common_lessons)} shared lessons")
        
        # Domain transfer effectiveness
        for r in results:
            for transfer in r["initialization"].context_enrichment.get("cross_domain_transfers", []):
                insights.append(f"Cross-domain transfer observed: {transfer}")
        
        return insights

    def _summarize_meta_state(self) -> dict[str, Any]:
        """Summarize current meta-learning state."""
        return {
            "total_lessons_tracked": sum(
                len(records) for records in self.meta_state.lesson_effectiveness.values()
            ),
            "domains_with_transfer_data": list(self.meta_state.domain_transfer_matrix.keys()),
            "top_lessons_per_domain": {
                domain: len(lessons) 
                for domain, lessons in self.meta_state.top_lessons_by_domain.items()
            },
            "last_updated": self.meta_state.last_updated.isoformat(),
        }


def create_rsi_synthesis(
    experience_library: ExperienceLibrary | None = None,
    paperbench_adapter: PaperBenchAdapter | None = None,
) -> RSISynthesis:
    """Factory for RSISynthesis."""
    return RSISynthesis(
        experience_library=experience_library,
        paperbench_adapter=paperbench_adapter,
    )


if __name__ == "__main__":
    # Demo
    print("RSI-Synthesis initialized")
    print("Ready for Phase 10: Recursive Self-Improvement")
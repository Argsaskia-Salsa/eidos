"""
ExperienceLibrary — Per-domain persistent storage for Harness² with Hindsight backend.

Stores full harness trees + transferable lessons (cue/lesson/evidence/confidence).
Matches Harness²'s Library interface: root_for(benchmark, k, variant, tag).
"""

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness2._compat import HindsightIntegration
from harness2.candidate_pool import CandidatePoolResult
from harness2.composer import ComposedHarness
from harness2.executor import RunView
from harness2.surface import get_surface


@dataclass(frozen=True)
class ExperienceLesson:
    """
    Transferable lesson for Experience Library (Harness² format).
    
    Fields match Harness²: cue, lesson, evidence, confidence
    """
    cue: str                    # When to apply this lesson (trigger pattern)
    lesson: str                 # What to do (actionable guidance)
    evidence: str               # Supporting evidence (metrics, outcomes)
    confidence: float           # 0-1 confidence in this lesson
    domain: str                 # Domain tag (e.g., "paperbench", "reflex", "autonomy")
    task_id: str                # Origin task
    harness_id: str             # Origin harness variant
    component_key: str          # Surface component (c1..c8)
    proposer_type: str          # "INV" or "DOM"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    tags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class HarnessTree:
    """Full harness tree snapshot for a task (Harness² format)."""
    task_id: str
    benchmark: str
    k: int
    variant: str
    tag: str
    base_harness: dict[str, Any]
    candidates: list[dict[str, Any]]
    final_harness: dict[str, Any]
    run_views: list[RunView]
    selection_scores: dict[str, Any]
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class ExperienceLibrary:
    """
    Per-domain persistent storage for Harness² experience.
    
    Structure:
    ~/.harness2/experience_library/
    ├── paperbench/
    │   ├── harnesses/
    │   │   ├── task_001/
    │   │   │   ├── base_harness.json
    │   │   │   ├── candidates.json
    │   │   │   ├── final_harness.json
    │   │   │   └── run_views/
    │   │   └── ...
    │   ├── lessons/
    │   │   ├── EXPERIENCE.md          # Aggregated lessons
    │   │   └── lessons.jsonl          # Individual lessons
    │   └── index.json                 # Task index
    ├── reflex/
    │   └── ...
    └── autonomy/
        └── ...
    """

    def __init__(
        self,
        root_dir: str | Path | None = None,
        hindsight: HindsightIntegration | None = None,
    ):
        self.root_dir = Path(root_dir) if root_dir else Path.home() / ".harness2" / "experience_library"
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.hindsight = hindsight or HindsightIntegration()
        self.surface = get_surface()

    def root_for(self, benchmark: str, k: int, variant: str, tag: str = "") -> Path:
        """
        Get root directory for a benchmark/variant (matches Harness² Library.root_for).
        
        Args:
            benchmark: Benchmark name (e.g., "paperbench")
            k: Number of finalists
            variant: Variant tag (e.g., "parallel", "sequential")
            tag: Optional additional tag
            
        Returns:
            Path to domain root
        """
        domain = f"{benchmark}_k{k}_{variant}"
        if tag:
            domain += f"_{tag}"
        return self.root_dir / domain

    def store_harness_tree(self, tree: HarnessTree) -> Path:
        """Store a complete harness tree for a task."""
        domain_root = self.root_for(tree.benchmark, tree.k, tree.variant, tree.tag)
        task_dir = domain_root / "harnesses" / tree.task_id
        task_dir.mkdir(parents=True, exist_ok=True)

        # Store base harness
        (task_dir / "base_harness.json").write_text(
            json.dumps(tree.base_harness, indent=2, default=str)
        )

        # Store candidates
        (task_dir / "candidates.json").write_text(
            json.dumps(tree.candidates, indent=2, default=str)
        )

        # Store final harness
        (task_dir / "final_harness.json").write_text(
            json.dumps(tree.final_harness, indent=2, default=str)
        )

        # Store run views
        run_dir = task_dir / "run_views"
        run_dir.mkdir(exist_ok=True)
        for run_view in tree.run_views:
            (run_dir / f"{run_view.harness_id}.json").write_text(
                json.dumps(self._run_view_to_dict(run_view), indent=2, default=str)
            )

        # Store selection scores
        (task_dir / "selection_scores.json").write_text(
            json.dumps(tree.selection_scores, indent=2, default=str)
        )

        # Update domain index
        self._update_domain_index(domain_root, tree)

        # Store lessons to Hindsight
        self._store_lessons_to_hindsight(tree)

        return task_dir

    def store_lesson(self, lesson: ExperienceLesson) -> None:
        """Store a single transferable lesson."""
        # Determine domain from lesson
        domain = lesson.domain
        domain_root = self.root_dir / domain
        domain_root.mkdir(parents=True, exist_ok=True)

        # Append to lessons.jsonl
        lessons_file = domain_root / "lessons.jsonl"
        with open(lessons_file, "a") as f:
            f.write(json.dumps(self._lesson_to_dict(lesson), default=str) + "\n")

        # Update EXPERIENCE.md (aggregated)
        self._update_experience_md(domain_root, lesson)

        # Store to Hindsight
        self.hindsight.retain(
            content=f"Lesson: {lesson.lesson} | Cue: {lesson.cue} | Evidence: {lesson.evidence}",
            context=f"harness2/{domain}/lessons",
            tags=["harness2", "lesson", lesson.domain, lesson.component_key, lesson.proposer_type],
        )

    def load_lessons(self, domain: str, cue: str | None = None) -> list[ExperienceLesson]:
        """Load lessons for a domain, optionally filtered by cue."""
        domain_root = self.root_dir / domain
        lessons_file = domain_root / "lessons.jsonl"
        
        if not lessons_file.exists():
            return []

        lessons = []
        with open(lessons_file) as f:
            for line in f:
                if line.strip():
                    data = json.loads(line)
                    lesson = self._dict_to_lesson(data)
                    if cue is None or cue.lower() in lesson.cue.lower():
                        lessons.append(lesson)
        
        return lessons

    def get_experience_md(self, domain: str) -> str:
        """Get aggregated experience markdown for a domain."""
        exp_file = self.root_dir / domain / "EXPERIENCE.md"
        if exp_file.exists():
            return exp_file.read_text()
        return f"# Experience Library: {domain}\n\nNo lessons yet."

    def list_tasks(self, benchmark: str, k: int, variant: str, tag: str = "") -> list[dict[str, Any]]:
        """List all tasks in a domain."""
        domain_root = self.root_for(benchmark, k, variant, tag)
        index_file = domain_root / "index.json"
        
        if not index_file.exists():
            return []
        
        return json.loads(index_file.read_text())

    def _run_view_to_dict(self, run_view: RunView) -> dict[str, Any]:
        """Convert RunView to dict for storage."""
        return {
            "task_id": run_view.task_id,
            "harness_id": run_view.harness_id,
            "proposer_type": run_view.proposer_type,
            "component_key": run_view.component_key,
            "trajectory": run_view.trajectory,
            "metrics": {
                "tick_count": run_view.metrics.tick_count,
                "total_tokens": run_view.metrics.total_tokens,
                "total_time_ms": run_view.metrics.total_time_ms,
                "goals_completed": run_view.metrics.goals_completed,
                "goals_failed": run_view.metrics.goals_failed,
                "desires_generated": run_view.metrics.desires_generated,
                "actions_executed": run_view.metrics.actions_executed,
                "actions_failed": run_view.metrics.actions_failed,
                "three_filter_passes": run_view.metrics.three_filter_passes,
                "three_filter_fails": run_view.metrics.three_filter_fails,
                "three_filter_defers": run_view.metrics.three_filter_defers,
                "stress_events": run_view.metrics.stress_events,
                "dream_cycles": run_view.metrics.dream_cycles,
            },
            "deliverables": [
                {"name": d.name, "type": d.artifact_type, "metadata": d.metadata}
                for d in run_view.deliverables
            ],
            "final_state": run_view.final_state,
            "budget_consumed": run_view.budget_consumed,
            "hindsight_units_created": run_view.hindsight_units_created,
            "experience_lesson": run_view.experience_lesson,
            "status": run_view.status,
            "error": run_view.error,
            "started_at": run_view.started_at.isoformat(),
            "completed_at": run_view.completed_at.isoformat() if run_view.completed_at else None,
        }

    def _lesson_to_dict(self, lesson: ExperienceLesson) -> dict[str, Any]:
        """Convert ExperienceLesson to dict."""
        return {
            "cue": lesson.cue,
            "lesson": lesson.lesson,
            "evidence": lesson.evidence,
            "confidence": lesson.confidence,
            "domain": lesson.domain,
            "task_id": lesson.task_id,
            "harness_id": lesson.harness_id,
            "component_key": lesson.component_key,
            "proposer_type": lesson.proposer_type,
            "created_at": lesson.created_at.isoformat(),
            "tags": lesson.tags,
        }

    def _dict_to_lesson(self, data: dict[str, Any]) -> ExperienceLesson:
        """Convert dict to ExperienceLesson."""
        return ExperienceLesson(
            cue=data["cue"],
            lesson=data["lesson"],
            evidence=data["evidence"],
            confidence=data["confidence"],
            domain=data["domain"],
            task_id=data["task_id"],
            harness_id=data["harness_id"],
            component_key=data["component_key"],
            proposer_type=data["proposer_type"],
            created_at=datetime.fromisoformat(data["created_at"]),
            tags=data.get("tags", []),
        )

    def _update_domain_index(self, domain_root: Path, tree: HarnessTree) -> None:
        """Update domain index.json with new task."""
        index_file = domain_root / "index.json"
        
        if index_file.exists():
            index = json.loads(index_file.read_text())
        else:
            index = {"tasks": []}
        
        index["tasks"].append({
            "task_id": tree.task_id,
            "benchmark": tree.benchmark,
            "k": tree.k,
            "variant": tree.variant,
            "tag": tree.tag,
            "created_at": tree.created_at.isoformat(),
            "final_score": tree.selection_scores.get("overall", 0.0),
            "num_candidates": len(tree.candidates),
        })
        
        index_file.write_text(json.dumps(index, indent=2, default=str))

    def _update_experience_md(self, domain_root: Path, lesson: ExperienceLesson) -> None:
        """Update aggregated EXPERIENCE.md with new lesson."""
        exp_file = domain_root / "EXPERIENCE.md"
        
        if exp_file.exists():
            content = exp_file.read_text()
        else:
            content = f"# Experience Library: {domain_root.name}\n\n"
            content += "## Lessons\n\n"
        
        # Append new lesson
        content += f"\n### {lesson.created_at.strftime('%Y-%m-%d %H:%M')} - {lesson.task_id}/{lesson.harness_id}\n\n"
        content += f"**Cue:** {lesson.cue}\n\n"
        content += f"**Lesson:** {lesson.lesson}\n\n"
        content += f"**Evidence:** {lesson.evidence}\n\n"
        content += f"**Confidence:** {lesson.confidence:.2f}\n\n"
        content += f"**Component:** {lesson.component_key} ({lesson.proposer_type})\n\n"
        content += f"**Tags:** {', '.join(lesson.tags) if lesson.tags else 'none'}\n\n"
        content += "---\n"
        
        exp_file.write_text(content)

    def _store_lessons_to_hindsight(self, tree: HarnessTree) -> None:
        """Store harness tree lessons to Hindsight."""
        # Generate lesson from tree
        lesson_text = self._generate_tree_lesson(tree)
        
        self.hindsight.retain(
            content=lesson_text,
            context=f"harness2/{tree.benchmark}/{tree.task_id}",
            tags=["harness2", "tree", tree.benchmark, tree.task_id, tree.variant],
        )

    def _generate_tree_lesson(self, tree: HarnessTree) -> str:
        """Generate transferable lesson from a harness tree."""
        parts = [
            f"Task: {tree.task_id} ({tree.benchmark}, k={tree.k}, {tree.variant})",
            f"Final harness score: {tree.selection_scores.get('overall', 'N/A')}",
            f"Candidates explored: {len(tree.candidates)}",
        ]
        
        # Add best practices from run views
        for run_view in tree.run_views:
            if run_view.experience_lesson:
                parts.append(f"Lesson from {run_view.harness_id}: {run_view.experience_lesson}")
        
        return " | ".join(parts)


def create_experience_library(root_dir: str | Path | None = None) -> ExperienceLibrary:
    """Factory for ExperienceLibrary."""
    return ExperienceLibrary(root_dir=root_dir)


if __name__ == "__main__":
    lib = create_experience_library()
    print(f"ExperienceLibrary initialized")
    print(f"Root: {lib.root_dir}")
    print(f"Domains: {[d.name for d in lib.root_dir.iterdir() if d.is_dir()]}")
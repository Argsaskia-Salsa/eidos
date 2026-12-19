"""
Harness² Integration — eidos evals migration (Phase 8B).

Recursive self-improvement of the agent's prompt/skill/tool surface, migrated
from coupling-architecture ``src/coupling_architecture/harness2/`` into
``eidos/evals/`` (experiment infrastructure, not runtime). Legacy runtime
imports resolve through :mod:`harness2._compat`; see ``evals/README.md`` for
the mapping table and known gaps.
"""

from .surface import CA_SURFACE, HarnessSurface, SurfaceComponent
from .experience_library import create_experience_library, ExperienceLibrary, ExperienceLesson
from .benchmarks.paperbench_adapter import create_paperbench_adapter, PaperBenchAdapter
from .rsi_synthesis import create_rsi_synthesis, RSISynthesis
from .candidate_pool import create_candidate_pool, CandidatePool, RecursionMode
from .probe_scorer import create_probe_scorer, ProbeScorer, ProbeScorerConfig

__all__ = [
    "CA_SURFACE",
    "HarnessSurface",
    "SurfaceComponent",
    "create_experience_library",
    "ExperienceLibrary",
    "ExperienceLesson",
    "create_paperbench_adapter",
    "PaperBenchAdapter",
    "create_rsi_synthesis",
    "RSISynthesis",
]
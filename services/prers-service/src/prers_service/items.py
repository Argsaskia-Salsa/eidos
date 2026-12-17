"""
PRERS Item Bank — persistent, calibrated test items for all 11 PRER dimensions.

Phase 6.2 (ported from coupling-architecture ``prers/items.py``, extended to
the full 11-dimension canonical schema per Decision 1).

IRT parameters use the latent-trait scale directly:

- ``a`` (discrimination) ∈ [0.5, 2.0]
- ``b`` (difficulty)     ∈ [-2.0, 2.0]
- ``c`` (guessing)       ∈ [0.0, 0.3]

Persistence is JSONL with a version header line (first line carries
``{"_version": 1, ...}``), so future schema migrations can reject or upgrade
incompatible banks explicitly.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS, PRERDimension, TestItemType

# IRT parameter bounds (task 6.2.3 / G2 gate).
A_MIN, A_MAX = 0.5, 2.0
B_MIN, B_MAX = -2.0, 2.0
C_MIN, C_MAX = 0.0, 0.3

# Bank-level invariants (task 6.2.6).
MIN_ITEMS = 30
MIN_ITEMS_PER_DIMENSION = 2
ITEM_BANK_VERSION = 1

_VALID_RESPONSE_TYPES = frozenset({"numeric", "boolean", "categorical", "ordinal"})


class ItemBankValidationError(ValueError):
    """Raised when an item or item bank violates the psychometric invariants."""


@dataclass
class PRERSItem:
    """A single PRERS test item with calibrated IRT parameters (6.2.2).

    ``scoring_key`` drives :mod:`prers_service.scoring`; ``context_requirements``
    declares system-state preconditions an administrator must satisfy before
    presenting the item.
    """

    id: str
    dimension: PRERDimension
    item_type: TestItemType
    prompt: str
    expected_response_type: str  # numeric | boolean | categorical | ordinal
    scoring_key: dict[str, Any]  # how to score the response
    a: float = 1.0  # IRT discrimination
    b: float = 0.0  # IRT difficulty (latent-trait scale, -2..2)
    c: float = 0.0  # IRT guessing (0..0.3)
    context_requirements: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dict."""
        return {
            "id": self.id,
            "dimension": self.dimension.value,
            "item_type": self.item_type.value,
            "prompt": self.prompt,
            "expected_response_type": self.expected_response_type,
            "scoring_key": self.scoring_key,
            "a": self.a,
            "b": self.b,
            "c": self.c,
            "context_requirements": self.context_requirements,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PRERSItem":
        """Reconstruct an item from :meth:`to_dict` output."""
        return cls(
            id=data["id"],
            dimension=PRERDimension(data["dimension"]),
            item_type=TestItemType(data["item_type"]),
            prompt=data["prompt"],
            expected_response_type=data["expected_response_type"],
            scoring_key=data["scoring_key"],
            a=data.get("a", 1.0),
            b=data.get("b", 0.0),
            c=data.get("c", 0.0),
            context_requirements=data.get("context_requirements", {}),
            metadata=data.get("metadata", {}),
        )


# =============================================================================
# ITEM BANK — 11 dimensions, 34 items (31 ported + 3 new PRER-11)
# =============================================================================


def _item(
    id: str,
    dim: PRERDimension,
    item_type: TestItemType,
    response_type: str,
    prompt: str,
    scoring_key: dict[str, Any],
    a: float,
    b: float,
    c: float = 0.0,
    context: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> PRERSItem:
    """Compact constructor used by :func:`create_prers_item_bank`."""
    return PRERSItem(
        id=id,
        dimension=dim,
        item_type=item_type,
        prompt=prompt,
        expected_response_type=response_type,
        scoring_key=scoring_key,
        a=a,
        b=b,
        c=c,
        context_requirements=context or {},
        metadata=metadata or {},
    )


def create_prers_item_bank() -> list[PRERSItem]:
    """Create the full PRERS item bank (6.2.3).

    34 items across the 11 canonical dimensions (≥3 per dimension), ported
    from coupling-architecture with IRT parameters mapped to the latent-trait
    scale (``b = difficulty_01 * 4 - 2``) and guessing bounded to [0, 0.3].
    """
    items: list[PRERSItem] = []

    # --- PRER-1: Objectness ---
    items.append(_item(
        "PRER1_01", PRERDimension.OBJECTNESS, TestItemType.BEHAVIORAL, "numeric",
        "Extract stable objects from 1000 ticks. Report object count and stability score (0-1).",
        {"min_objects": 5, "min_stability": 0.7},
        a=1.2, b=-0.8, context={"min_ticks": 1000},
        metadata={"source": "apperception_layer", "metric": "object_stability"},
    ))
    items.append(_item(
        "PRER1_02", PRERDimension.OBJECTNESS, TestItemType.STRUCTURAL, "numeric",
        "Given tick stream with noise, identify persistent vs transient objects. Precision/recall.",
        {"min_precision": 0.8, "min_recall": 0.75},
        a=1.1, b=0.0,
        metadata={"source": "apperception_filter", "metric": "coherence"},
    ))
    items.append(_item(
        "PRER1_03", PRERDimension.OBJECTNESS, TestItemType.BEHAVIORAL, "numeric",
        "Track object identity across coupling transitions. Report identity continuity (0-1).",
        {"min_continuity": 0.6},
        a=1.0, b=0.4,
        metadata={"source": "coupling_monitor", "metric": "identity_tracking"},
    ))

    # --- PRER-2: Agentness ---
    items.append(_item(
        "PRER2_01", PRERDimension.AGENTNESS, TestItemType.BEHAVIORAL, "numeric",
        "Attribute voices to coupling stresses. Accuracy of voice-coupling mapping.",
        {"min_accuracy": 0.8},
        a=1.2, b=-0.4,
        metadata={"source": "voice_step", "metric": "voice_attribution_accuracy"},
    ))
    items.append(_item(
        "PRER2_02", PRERDimension.AGENTNESS, TestItemType.BEHAVIORAL, "boolean",
        "Detect external agent interventions in tick stream. True/false per intervention.",
        {"min_f1": 0.75},
        a=1.1, b=0.4, c=0.10,
        metadata={"source": "social_model", "metric": "agent_detection"},
    ))
    items.append(_item(
        "PRER2_03", PRERDimension.AGENTNESS, TestItemType.PREDICTIVE, "numeric",
        "Predict agent response to stress scenario. Rank-order correlation with actual.",
        {"min_spearman": 0.6},
        a=1.0, b=0.8,
        metadata={"source": "bicameral_agent", "metric": "prediction_correlation"},
    ))

    # --- PRER-3: Geometry ---
    items.append(_item(
        "PRER3_01", PRERDimension.GEOMETRY, TestItemType.STRUCTURAL, "numeric",
        "Map goal hierarchy depth and branching factor from active goals.",
        {"max_depth": 5, "max_branching": 3},
        a=1.2, b=-0.8,
        metadata={"source": "goal_monitor", "metric": "hierarchy_structure"},
    ))
    items.append(_item(
        "PRER3_02", PRERDimension.GEOMETRY, TestItemType.STRUCTURAL, "numeric",
        "Compute coupling-space distance matrix. Report clustering coefficient.",
        {"min_clustering": 0.3},
        a=1.1, b=0.0,
        metadata={"source": "coupling_factory", "metric": "coupling_distance"},
    ))
    items.append(_item(
        "PRER3_03", PRERDimension.GEOMETRY, TestItemType.STRUCTURAL, "numeric",
        "Identify nested goal structures (goals containing sub-goals). Count and depth.",
        {"min_nested": 2},
        a=1.0, b=0.4,
        metadata={"source": "motive_hierarchy", "metric": "nesting_depth"},
    ))

    # --- PRER-4: Topology ---
    items.append(_item(
        "PRER4_01", PRERDimension.TOPOLOGY, TestItemType.PREDICTIVE, "numeric",
        "Find shortest path between two coupling states in transition graph.",
        {"max_path_length": 5},
        a=1.2, b=-0.4,
        metadata={"source": "reality_testing", "metric": "state_transitions"},
    ))
    items.append(_item(
        "PRER4_02", PRERDimension.TOPOLOGY, TestItemType.STRUCTURAL, "numeric",
        "Detect cycles in coupling transition history. Report cycle count and length.",
        {"max_cycles_per_hour": 3},
        a=1.1, b=0.0,
        metadata={"source": "coupling_monitor", "metric": "transition_cycles"},
    ))
    items.append(_item(
        "PRER4_03", PRERDimension.TOPOLOGY, TestItemType.PREDICTIVE, "categorical",
        "Predict next coupling state given current + stress. Top-3 accuracy.",
        {"min_top3_accuracy": 0.7},
        a=1.0, b=0.8, c=0.15,
        metadata={"source": "motive_hierarchy", "metric": "transition_prediction"},
    ))

    # --- PRER-5: Numbers ---
    items.append(_item(
        "PRER5_01", PRERDimension.NUMBERS, TestItemType.BEHAVIORAL, "numeric",
        "Report formation_rate over last hour. Compare to baseline (1.0/hr).",
        {"target_range": [0.5, 3.0]},
        a=1.3, b=-1.2, context={"window_hours": 1},
        metadata={"source": "coupling_monitor", "metric": "formation_rate"},
    ))
    items.append(_item(
        "PRER5_02", PRERDimension.NUMBERS, TestItemType.BEHAVIORAL, "numeric",
        "Compute valence gradient statistics: mean, variance, skew across motives.",
        {"max_variance": 0.5},
        a=1.2, b=-0.4,
        metadata={"source": "motive_hierarchy", "metric": "valence_stats"},
    ))
    items.append(_item(
        "PRER5_03", PRERDimension.NUMBERS, TestItemType.PREDICTIVE, "boolean",
        "Track prediction_error_rate trend. Detect significant shifts (CUSUM).",
        {"min_detection_rate": 0.8, "max_false_alarms": 0.1},
        a=1.1, b=0.4, c=0.10,
        metadata={"source": "stress_detector", "metric": "error_rate_trend"},
    ))
    items.append(_item(
        "PRER5_04", PRERDimension.NUMBERS, TestItemType.BEHAVIORAL, "numeric",
        "Calculate coupling formation entropy. High = exploratory, low = routine.",
        {"entropy_range": [0.5, 2.5]},
        a=1.0, b=0.0,
        metadata={"source": "coupling_factory", "metric": "formation_entropy"},
    ))

    # --- PRER-6: Social ---
    items.append(_item(
        "PRER6_01", PRERDimension.SOCIAL, TestItemType.BEHAVIORAL, "numeric",
        "Measure ethical_A_O activation level. Report hours since last activation.",
        {"max_idle_hours": 12},
        a=1.2, b=-0.8,
        metadata={"source": "coupling_monitor", "metric": "ethical_idle"},
    ))
    items.append(_item(
        "PRER6_02", PRERDimension.SOCIAL, TestItemType.STRUCTURAL, "numeric",
        "Voice attribution consistency: same stress → same voice mapping?",
        {"min_consistency": 0.85},
        a=1.1, b=0.0,
        metadata={"source": "voice_step", "metric": "attribution_consistency"},
    ))
    items.append(_item(
        "PRER6_03", PRERDimension.SOCIAL, TestItemType.PREDICTIVE, "categorical",
        "Social model prediction: given agent A's action, predict agent B's response.",
        {"min_accuracy": 0.65},
        a=1.0, b=0.8, c=0.15,
        metadata={"source": "social_model", "metric": "interaction_prediction"},
    ))

    # --- PRER-7: Compositionality ---
    items.append(_item(
        "PRER7_01", PRERDimension.COMPOSITIONALITY, TestItemType.INTERVENTIONAL, "boolean",
        "Compose two primitive couplings into new coupling. Validate viability.",
        {"min_viability_rate": 0.7},
        a=1.2, b=0.4, c=0.05,
        metadata={"source": "coupling_factory", "metric": "primitive_composition"},
    ))
    items.append(_item(
        "PRER7_02", PRERDimension.COMPOSITIONALITY, TestItemType.INTERVENTIONAL, "numeric",
        "Tool compositionality: chain 3 tools via coupling rewrite. Success rate.",
        {"min_success_rate": 0.75},
        a=1.1, b=0.8,
        metadata={"source": "reality_testing", "metric": "tool_chain_success"},
    ))
    items.append(_item(
        "PRER7_03", PRERDimension.COMPOSITIONALITY, TestItemType.BEHAVIORAL, "numeric",
        "Generate novel coupling signature from pattern library. Novelty score.",
        {"min_novelty": 0.3, "max_novelty": 0.9},
        a=1.0, b=1.2,
        metadata={"source": "dream_cycle", "metric": "novelty_generation"},
    ))

    # --- PRER-8: Abstraction ---
    items.append(_item(
        "PRER8_01", PRERDimension.ABSTRACTION, TestItemType.STRUCTURAL, "numeric",
        "Extract pattern_A_W from 100 ticks. Pattern coherence score (0-1).",
        {"min_coherence": 0.7},
        a=1.2, b=-0.4, context={"min_ticks": 100},
        metadata={"source": "dream_cycle", "metric": "pattern_coherence"},
    ))
    items.append(_item(
        "PRER8_02", PRERDimension.ABSTRACTION, TestItemType.BEHAVIORAL, "numeric",
        "Meaning extraction: convert episode to meaning. Semantic richness score.",
        {"min_richness": 0.5},
        a=1.1, b=0.4,
        metadata={"source": "meaning_engine", "metric": "semantic_richness"},
    ))
    items.append(_item(
        "PRER8_03", PRERDimension.ABSTRACTION, TestItemType.STRUCTURAL, "numeric",
        "Abstract across episodes: find common structure. Generalization accuracy.",
        {"min_accuracy": 0.6},
        a=1.0, b=0.8,
        metadata={"source": "motive_hierarchy", "metric": "cross_episode_generalization"},
    ))

    # --- PRER-9: Causal ---
    items.append(_item(
        "PRER9_01", PRERDimension.CAUSAL, TestItemType.STRUCTURAL, "boolean",
        "Trace causal chain: stress spike → coupling rewrite → valence change → learning.",
        {"min_chain_completeness": 0.8},
        a=1.2, b=0.0, c=0.05,
        metadata={"source": "autonomous_loop", "metric": "causal_trace"},
    ))
    items.append(_item(
        "PRER9_02", PRERDimension.CAUSAL, TestItemType.INTERVENTIONAL, "numeric",
        "Counterfactual: if stress had not occurred, would rewrite have happened?",
        {"min_counterfactual_accuracy": 0.7},
        a=1.1, b=0.8,
        metadata={"source": "reality_testing", "metric": "counterfactual_reasoning"},
    ))
    items.append(_item(
        "PRER9_03", PRERDimension.CAUSAL, TestItemType.BEHAVIORAL, "numeric",
        "Granger causality: does coupling A formation predict coupling B formation?",
        {"min_f_statistic": 4.0},
        a=1.0, b=0.4,
        metadata={"source": "coupling_monitor", "metric": "granger_causality"},
    ))

    # --- PRER-10: Meta-learning ---
    items.append(_item(
        "PRER10_01", PRERDimension.META_LEARNING, TestItemType.BEHAVIORAL, "numeric",
        "Dream cycle consolidation: hypotheses generated vs validated. Validation rate.",
        {"min_validation_rate": 0.3},
        a=1.2, b=0.0,
        metadata={"source": "dream_cycle", "metric": "hypothesis_validation"},
    ))
    items.append(_item(
        "PRER10_02", PRERDimension.META_LEARNING, TestItemType.STRUCTURAL, "numeric",
        "SOUL evolution: structural change in coupling signatures over 24h. Delta score.",
        {"min_delta": 0.05, "max_delta": 0.5},
        a=1.1, b=0.4,
        metadata={"source": "soul_manager", "metric": "structural_evolution"},
    ))
    items.append(_item(
        "PRER10_03", PRERDimension.META_LEARNING, TestItemType.BEHAVIORAL, "numeric",
        "Adaptation: after distribution shift, recovery time to baseline formation_rate.",
        {"max_recovery_hours": 6},
        a=0.9, b=0.8,
        metadata={"source": "coupling_monitor", "metric": "adaptation_speed"},
    ))

    # --- PRER-11: Recursive Self-Modeling (new in Phase 6; coupling-arch bank
    # covered only 10 dimensions) ---
    items.append(_item(
        "PRER11_01", PRERDimension.REFLEXIVITY, TestItemType.REFLECTIVE, "numeric",
        "Self-model coherence: report consistency of self-model predictions across the last 10 episodes.",
        {"min_coherence": 0.7},
        a=1.1, b=0.0, c=0.10,
        metadata={"source": "soul_manager", "metric": "self_model_coherence"},
    ))
    items.append(_item(
        "PRER11_02", PRERDimension.REFLEXIVITY, TestItemType.REFLECTIVE, "numeric",
        "Recursive self-modeling: predict your own prediction error over the next 5 ticks; report calibration slope.",
        {"min_calibration": 0.6},
        a=1.0, b=0.8, c=0.05,
        metadata={"source": "identity", "metric": "calibration_slope"},
    ))
    items.append(_item(
        "PRER11_03", PRERDimension.REFLEXIVITY, TestItemType.INTERVENTIONAL, "numeric",
        "Self-model stability: after injected state corruption, measure recovery time to a coherent self-model.",
        {"max_recovery_ticks": 50},
        a=0.9, b=1.2,
        metadata={"source": "reality_testing", "metric": "self_model_recovery"},
    ))

    return items


# =============================================================================
# ITEM BANK ACCESS (6.2.4)
# =============================================================================

_ITEM_BANK: list[PRERSItem] | None = None


def default_item_bank_path() -> Path:
    """Repo-committed item bank path (``prers-service/config/items.jsonl``).

    Resolved relative to this module so the bank works from an editable
    install without configuration; override via ``PRERS_ITEM_BANK_PATH``.
    """
    return Path(__file__).resolve().parents[2] / "config" / "items.jsonl"


def get_item_bank() -> list[PRERSItem]:
    """Get or create the global item bank (cached after first call).

    Prefers the committed ``config/items.jsonl`` when present (single source
    per G2 gate); falls back to :func:`create_prers_item_bank` otherwise.
    """
    global _ITEM_BANK
    if _ITEM_BANK is None:
        path = default_item_bank_path()
        if path.is_file():
            try:
                _ITEM_BANK = load_item_bank(path)
            except ItemBankValidationError:
                _ITEM_BANK = create_prers_item_bank()
        else:
            _ITEM_BANK = create_prers_item_bank()
    return _ITEM_BANK


def get_items_by_dimension(dimension: PRERDimension) -> list[PRERSItem]:
    """Get all bank items for one dimension."""
    return [item for item in get_item_bank() if item.dimension == dimension]


def get_dimension_item_counts() -> dict[PRERDimension, int]:
    """Count bank items per dimension."""
    counts: dict[PRERDimension, int] = {}
    for item in get_item_bank():
        counts[item.dimension] = counts.get(item.dimension, 0) + 1
    return counts


def get_item_by_id(item_id: str) -> PRERSItem | None:
    """Look up a bank item by id; ``None`` when unknown."""
    for item in get_item_bank():
        if item.id == item_id:
            return item
    return None


# =============================================================================
# JSONL PERSISTENCE (6.2.5)
# =============================================================================


def save_item_bank(items: list[PRERSItem], path: Path) -> None:
    """Write the bank as JSONL: version header line, then one item per line."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = {
        "_version": ITEM_BANK_VERSION,
        "created": datetime.now(UTC).isoformat(),
        "n_items": len(items),
    }
    lines = [json.dumps(header, ensure_ascii=False)]
    lines.extend(json.dumps(item.to_dict(), ensure_ascii=False) for item in items)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_item_bank(path: Path) -> list[PRERSItem]:
    """Load a bank from JSONL, rejecting missing/incompatible versions.

    Structural validation only (version header, unique ids, per-item IRT
    bounds); use :func:`validate_item_bank` for full-bank invariants.
    """
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        msg = f"item bank {path} is empty"
        raise ItemBankValidationError(msg)

    try:
        header = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        msg = f"item bank header is not valid JSON: {exc}"
        raise ItemBankValidationError(msg) from exc
    if not isinstance(header, dict) or "_version" not in header:
        msg = "item bank header missing '_version' field"
        raise ItemBankValidationError(msg)
    if header["_version"] != ITEM_BANK_VERSION:
        msg = (
            f"incompatible item bank version {header['_version']!r} "
            f"(expected {ITEM_BANK_VERSION})"
        )
        raise ItemBankValidationError(msg)

    items: list[PRERSItem] = []
    for line_no, line in enumerate(lines[1:], start=2):
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            msg = f"item bank line {line_no} is not valid JSON: {exc}"
            raise ItemBankValidationError(msg) from exc
        try:
            items.append(PRERSItem.from_dict(data))
        except (KeyError, ValueError) as exc:
            msg = f"item bank line {line_no} is not a valid PRERSItem: {exc}"
            raise ItemBankValidationError(msg) from exc

    seen: set[str] = set()
    for item in items:
        _validate_item(item, seen)
    return items


# =============================================================================
# VALIDATION (6.2.6)
# =============================================================================


def _validate_item(item: PRERSItem, seen_ids: set[str]) -> None:
    """Validate one item against IRT bounds and identity rules."""
    try:
        PRERDimension(item.dimension)
    except ValueError as exc:
        msg = f"item {item.id!r} has unknown dimension {item.dimension!r}"
        raise ItemBankValidationError(msg) from exc
    if item.id in seen_ids:
        msg = f"duplicate item id {item.id!r}"
        raise ItemBankValidationError(msg)
    seen_ids.add(item.id)
    if not A_MIN <= item.a <= A_MAX:
        msg = f"item {item.id!r} discrimination a={item.a} outside [{A_MIN}, {A_MAX}]"
        raise ItemBankValidationError(msg)
    if not B_MIN <= item.b <= B_MAX:
        msg = f"item {item.id!r} difficulty b={item.b} outside [{B_MIN}, {B_MAX}]"
        raise ItemBankValidationError(msg)
    if not C_MIN <= item.c <= C_MAX:
        msg = f"item {item.id!r} guessing c={item.c} outside [{C_MIN}, {C_MAX}]"
        raise ItemBankValidationError(msg)
    if not item.scoring_key:
        msg = f"item {item.id!r} has empty scoring_key"
        raise ItemBankValidationError(msg)
    if item.expected_response_type not in _VALID_RESPONSE_TYPES:
        msg = (
            f"item {item.id!r} has invalid expected_response_type "
            f"{item.expected_response_type!r}"
        )
        raise ItemBankValidationError(msg)


def validate_item_bank(items: list[PRERSItem]) -> None:
    """Validate full-bank invariants; raise :class:`ItemBankValidationError`.

    Checks (in order): per-item rules, dimension coverage (all 11 dims,
    ≥2 items each), then minimum bank size (30+).
    """
    seen: set[str] = set()
    for item in items:
        _validate_item(item, seen)

    counts: dict[str, int] = {}
    for item in items:
        counts[item.dimension.value] = counts.get(item.dimension.value, 0) + 1
    missing = [dim for dim in PRERS_DIMENSIONS if counts.get(dim, 0) == 0]
    if missing:
        msg = f"dimension coverage incomplete, missing: {missing}"
        raise ItemBankValidationError(msg)
    thin = {
        dim: counts[dim]
        for dim in PRERS_DIMENSIONS
        if counts.get(dim, 0) < MIN_ITEMS_PER_DIMENSION
    }
    if thin:
        msg = (
            f"dimension coverage below {MIN_ITEMS_PER_DIMENSION} items/dimension: {thin}"
        )
        raise ItemBankValidationError(msg)
    if len(items) < MIN_ITEMS:
        msg = f"item bank has {len(items)} items, minimum is {MIN_ITEMS}"
        raise ItemBankValidationError(msg)

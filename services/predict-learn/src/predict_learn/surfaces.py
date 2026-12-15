"""
Surfaces — Forward Model Input Surface (Phase 4.8, G1 §1).

Single source for the 53-dimensional forward model input layout. The
authoritative definition lives in ``autonomy-core/config/surfaces.yaml``
(feature groups concatenated in order: 6 + 4 + 1 + 7 + 2 + 2 + 10 + 12 + 4 + 5 = 53).

This module provides:
- ``SurfaceSpec``: the feature-group layout (loaded from surfaces.yaml or the
  built-in canonical default that mirrors it).
- ``SurfaceEncoder``: deterministic mapping of a system-state dict + action
  candidate dict onto the flat 53-dim input vector.

Hashing is process-stable (zlib.crc32), NOT Python's salted ``hash()`` —
the same state must produce the same features across restarts, otherwise the
forward model sees a different input surface after every reboot.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

# Flat indices of the state block (valence, arousal, clarity) — used by the
# PredictStep trajectory rollout to overwrite the predicted state each step.
STATE_VALENCE_IDX = 0
STATE_AROUSAL_IDX = 1
STATE_CLARITY_IDX = 2
STATE_INDICES = (STATE_VALENCE_IDX, STATE_AROUSAL_IDX, STATE_CLARITY_IDX)

# Leading-motive embedding map (ported from coupling-architecture
# forward_model/base.py ForwardFeatures.leading_motive_hash).
MOTIVE_MAP = {
    "adaptive_A_A": 0,
    "strategic_A_W": 1,
    "ethical_A_O": 2,
    "tactical_A_W": 3,
    "exploratory_A_W": 4,
    "pattern_A_W": 5,
}

# Stress channel indices (0=A_W, 1=A_O, 2=A_A).
STRESS_SOURCE_MAP = {"A_W": 0, "A_O": 1, "A_A": 2}

# Coupling type indices for the action_coupling feature.
COUPLING_TYPE_MAP = {"A_W": 0, "A_O": 1, "A_A": 2}

# ActionType one-hot order — must match surfaces.yaml action_op_onehot group.
ACTION_TYPE_ONEHOT = [
    "tool_call",
    "file_op",
    "llm_reason",
    "llm_synthesize",
    "llm_decide",
    "internal",
    "voice_spawn",
    "goal_action",
    "hindsight_query",
    "coupling_adjust",
]

# EffectType effect-vector order — must match surfaces.yaml action_effects group.
EFFECT_TYPES = [
    "coupling_form",
    "coupling_strengthen",
    "coupling_weaken",
    "coupling_dissolve",
    "state_mutation",
    "knowledge_write",
    "knowledge_read",
    "network_call",
    "file_op",
    "process_spawn",
    "resource_alloc",
    "signal_emit",
]

# Goal source -> goals_* feature slot (surfaces.yaml goals group).
GOAL_SOURCE_MAP = {
    "valence": "goals_valence",
    "intrinsic": "goals_intrinsic",
    "error": "goals_error",
    "error_pressure": "goals_error",
    "prer11": "goals_prer11",
    "ethical": "goals_ethical",
    "ethical_drive": "goals_ethical",
    "atrophy": "goals_atrophy",
}


def stable_index(name: str, mapping: dict[str, int] | None = None) -> float:
    """Deterministic 0..1 embedding for a categorical string.

    Uses a known map when available, otherwise crc32(name) % 1000 / 1000.
    Process-stable across restarts (unlike ``hash()``).
    """
    if mapping and name in mapping:
        return float(mapping[name])
    return float(zlib.crc32(name.encode("utf-8")) % 1000) / 1000.0


@dataclass(frozen=True)
class SurfaceGroup:
    """One named feature group with its ordered feature names."""

    name: str
    description: str
    features: tuple[str, ...]

    @property
    def dim(self) -> int:
        return len(self.features)


@dataclass
class SurfaceSpec:
    """Forward model input surface: feature groups in concatenation order."""

    input_dim: int = 53
    output_dim: int = 3
    outputs: tuple[str, ...] = ("valence", "arousal", "clarity")
    groups: tuple[SurfaceGroup, ...] = field(default_factory=tuple)

    @property
    def flat_features(self) -> tuple[str, ...]:
        return tuple(f for g in self.groups for f in g.features)

    def validate(self) -> list[str]:
        """Return a list of layout problems (empty == valid)."""
        problems: list[str] = []
        total = sum(g.dim for g in self.groups)
        if total != self.input_dim:
            problems.append(f"group dims sum to {total}, expected input_dim={self.input_dim}")
        if self.output_dim != 3:
            problems.append(f"output_dim={self.output_dim}, expected 3 (valence/arousal/clarity)")
        if len(self.flat_features) != len(set(self.flat_features)):
            problems.append("duplicate feature names across groups")
        return problems

    @classmethod
    def default(cls) -> SurfaceSpec:
        """Built-in canonical layout mirroring autonomy-core/config/surfaces.yaml."""
        groups = (
            SurfaceGroup(
                "state",
                "Current affective and system state",
                ("valence", "arousal", "clarity", "stress_level", "formation_rate", "hours_ahead"),
            ),
            SurfaceGroup(
                "valence_dynamics",
                "Valence history statistics",
                ("valence_mean", "valence_std", "valence_trend", "valence_skew"),
            ),
            SurfaceGroup(
                "motive",
                "Leading motive (hashed index)",
                ("leading_motive_hash",),
            ),
            SurfaceGroup(
                "goals",
                "Active goal counts by type",
                (
                    "active_goals_count",
                    "goals_valence",
                    "goals_intrinsic",
                    "goals_error",
                    "goals_prer11",
                    "goals_ethical",
                    "goals_atrophy",
                ),
            ),
            SurfaceGroup(
                "stress_context",
                "Dominant stress channel and affected coupling count",
                ("stress_source", "couplings_affected"),
            ),
            SurfaceGroup(
                "action_context",
                "Action type and coupling type indices",
                ("action_type", "action_coupling"),
            ),
            SurfaceGroup(
                "action_op_onehot",
                "One-hot encoding of ActionType",
                tuple(f"action_type_{op}" for op in ACTION_TYPE_ONEHOT),
            ),
            SurfaceGroup(
                "action_effects",
                "EffectType-weighted effect vector",
                tuple(f"effect_{e}" for e in EFFECT_TYPES),
            ),
            SurfaceGroup(
                "action_policy",
                "Reversibility, resource cost, sandbox mode, approval flag",
                (
                    "action_reversibility",
                    "action_resource_cost",
                    "action_sandbox_mode",
                    "action_requires_approval",
                ),
            ),
            SurfaceGroup(
                "valence_gradients",
                "Valence gradient distribution statistics",
                (
                    "valence_grad_mean",
                    "valence_grad_std",
                    "valence_grad_min",
                    "valence_grad_max",
                    "valence_grad_skew",
                ),
            ),
        )
        return cls(input_dim=53, output_dim=3, groups=groups)

    @classmethod
    def from_yaml(cls, path: str | Path) -> SurfaceSpec:
        """Load the surface spec from a surfaces.yaml file."""
        import yaml

        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh)

        model = data.get("model", {})
        groups = tuple(
            SurfaceGroup(
                name=g.get("name", ""),
                description=g.get("description", ""),
                features=tuple(g.get("features", ())),
            )
            for g in data.get("feature_groups", [])
        )
        return cls(
            input_dim=int(model.get("input_dim", 53)),
            output_dim=int(model.get("output_dim", 3)),
            outputs=tuple(model.get("outputs", ("valence", "arousal", "clarity"))),
            groups=groups,
        )


class SurfaceEncoder:
    """Encodes (system_state, action_candidate) onto the 53-dim input surface.

    The system_state dict may carry: valence, arousal, clarity, stress_level,
    formation_rate, hours_ahead, valence_history (list[float]), leading_motive
    (str), active_goals (list[dict] with 'source'), stress (dict with 'source'
    and 'couplings_affected'), valence_gradients (list[float]).

    The candidate dict may carry: op (ActionType str), effects (dict
    EffectType->magnitude), policy (dict with reversibility, resource_cost,
    sandbox_mode, requires_approval), type (str), coupling (str).
    """

    def __init__(self, spec: SurfaceSpec | None = None):
        self.spec = spec or SurfaceSpec.default()
        problems = self.spec.validate()
        if problems:
            raise ValueError(f"Invalid surface spec: {'; '.join(problems)}")
        self.input_dim = self.spec.input_dim
        # Feature-name -> flat index, for direct slot access.
        self.index = {name: i for i, name in enumerate(self.spec.flat_features)}

    def encode(
        self,
        system_state: dict[str, Any] | None = None,
        candidate: dict[str, Any] | None = None,
    ) -> np.ndarray:
        """Encode state + candidate into the flat input vector (input_dim,)."""
        state = system_state or {}
        cand = candidate or {}
        vec = np.zeros(self.input_dim, dtype=np.float32)

        def put(name: str, value: float) -> None:
            idx = self.index.get(name)
            if idx is not None:
                vec[idx] = float(value)

        # --- state group ---
        put("valence", state.get("valence", 0.0))
        put("arousal", state.get("arousal", 0.0))
        put("clarity", state.get("clarity", 0.0))
        put("stress_level", state.get("stress_level", 0.0))
        put("formation_rate", state.get("formation_rate", 1.0))
        put("hours_ahead", state.get("hours_ahead", 6.0))

        # --- valence_dynamics group ---
        history = [float(v) for v in state.get("valence_history", [])]
        if history:
            arr = np.asarray(history, dtype=np.float64)
            put("valence_mean", arr.mean())
            put("valence_std", arr.std())
            put("valence_trend", arr[-1] - arr[0] if len(arr) > 1 else 0.0)
            put("valence_skew", _skew(arr))

        # --- motive group ---
        put("leading_motive_hash", stable_index(str(state.get("leading_motive", "")), MOTIVE_MAP))

        # --- goals group ---
        active_goals = state.get("active_goals", []) or []
        put("active_goals_count", len(active_goals))
        for goal in active_goals:
            source = str(goal.get("source", ""))
            slot = GOAL_SOURCE_MAP.get(source)
            if slot:
                vec[self.index[slot]] += 1.0

        # --- stress_context group ---
        stress = state.get("stress", {}) or {}
        put("stress_source", stable_index(str(stress.get("source", "")), STRESS_SOURCE_MAP))
        put("couplings_affected", len(stress.get("couplings_affected", []) or []))

        # --- action_context group ---
        put("action_type", stable_index(str(cand.get("type", "")), _ACTION_TYPE_INDEX_MAP))
        put("action_coupling", stable_index(str(cand.get("coupling", "")), COUPLING_TYPE_MAP))

        # --- action_op_onehot group ---
        op = str(cand.get("op", ""))
        if op in ACTION_TYPE_ONEHOT:
            vec[self.index[f"action_type_{op}"]] = 1.0

        # --- action_effects group ---
        effects = cand.get("effects", {}) or {}
        for eff_name, magnitude in effects.items():
            key = f"effect_{eff_name}"
            if key in self.index:
                vec[self.index[key]] = float(magnitude)

        # --- action_policy group ---
        policy = cand.get("policy", {}) or {}
        put("action_reversibility", policy.get("reversibility", 0.0))
        put("action_resource_cost", policy.get("resource_cost", 0.0))
        put("action_sandbox_mode", policy.get("sandbox_mode", 0))
        put("action_requires_approval", policy.get("requires_approval", 0.0))

        # --- valence_gradients group ---
        grads = [float(v) for v in state.get("valence_gradients", [])]
        if grads:
            arr = np.asarray(grads, dtype=np.float64)
            put("valence_grad_mean", arr.mean())
            put("valence_grad_std", arr.std())
            put("valence_grad_min", float(np.min(arr)))
            put("valence_grad_max", float(np.max(arr)))
            put("valence_grad_skew", _skew(arr))

        return vec

    def group_slice(self, group_name: str) -> slice:
        """Flat slice covering one feature group."""
        offsets = {}
        pos = 0
        for g in self.spec.groups:
            offsets[g.name] = slice(pos, pos + g.dim)
            pos += g.dim
        if group_name not in offsets:
            raise KeyError(f"Unknown feature group: {group_name}")
        return offsets[group_name]


# action_type index map for the action_context feature (legacy encoding).
_ACTION_TYPE_INDEX_MAP = {
    "none": 0,
    "valence_recovery": 1,
    "atrophy": 2,
    "goal": 3,
    "exploration": 4,
}


def _skew(arr: np.ndarray) -> float:
    """Population skewness; 0.0 when std is ~0."""
    std = arr.std()
    if std < 1e-9:
        return 0.0
    return float(np.mean(((arr - arr.mean()) / std) ** 3))

"""Epic 7.12.6 — Shared-type contract guard (7.1.1 = Option B).

Decision record (``migration_plans/PHASE7_KANBAN.md``, DECIDED 2026-12-18):
**Option B** — an ``AutonomySystemState`` adapter inside autonomy-core;
``eidos_shared.types.SystemState`` was NOT extended for Phase 7 generative
state. Per Honoka's design note, **no cross-service regression gate is
required** for 7.12.3 (identity / apperception / predict-learn consumers
are unaffected).

These tests pin that decision so a future phase cannot silently violate it:

1. The shared ``SystemState`` generative fields stay Optional with ``None``
   defaults — consumers construct SystemState without knowing Phase 7.
2. No new REQUIRED generative field appears in the shared types.
3. The shared types module does not import autonomy-core (boundary guard).
4. The decision record is documented in the plan file.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path

from eidos_shared.types import StressSource, SystemState

REPO_ROOT = Path(__file__).resolve().parents[3]
SHARED_TYPES = REPO_ROOT / "shared" / "src" / "eidos_shared" / "types.py"

GENERATIVE_OPTIONAL_FIELDS = (
    "neuromodulator",
    "self_efficacy",
    "rhythmic_state",
    "affordance_space_summary",
)


def test_generative_fields_are_optional_with_none_default():
    fields = {f.name: f for f in dataclasses.fields(SystemState)}
    for name in GENERATIVE_OPTIONAL_FIELDS:
        assert name in fields, f"shared SystemState lost field {name}"
        field = fields[name]
        assert field.default is None, (
            f"{name} must default to None (Optional) — consumers construct "
            "SystemState without Phase 7 context"
        )


def test_minimal_construction_without_generative_fields():
    """A consumer (identity/apperception/predict-learn style) can build a
    SystemState with only the classic fields — generative fields stay None."""
    state = SystemState(
        timestamp=datetime.now(UTC),
        valence=0.2,
        arousal=0.4,
        clarity=0.7,
        stress_level=0.3,
        stress_source=StressSource.A_O,
        leading_motive="ethical_A_O",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=0.0,
        valence_gradients={},
        prediction_error_rate=0.0,
        prers_scores={},
        active_couplings={},
    )
    for name in GENERATIVE_OPTIONAL_FIELDS:
        assert getattr(state, name) is None


def test_no_required_generative_fields():
    """No REQUIRED (no-default) field with a generative marker may appear
    in the shared SystemState — that would break every consumer's
    construction sites (Option B violation)."""
    generative_markers = (
        "affordance",
        "cognitome",
        "generative",
        "fs_",
        "outcome_ledger",
        "kata",
        "rhythmic",
        "neuromod",
        "self_efficacy",
    )
    for field in dataclasses.fields(SystemState):
        if any(marker in field.name for marker in generative_markers):
            assert field.default is not dataclasses.MISSING, (
                f"shared SystemState gained a REQUIRED generative field "
                f"{field.name!r} — Option B decision violated; consumers "
                "identity/apperception/predict-learn would break"
            )


def test_shared_types_do_not_import_autonomy_core():
    """Boundary guard: eidos_shared must not depend on autonomy-core —
    cross-service consumers would inherit the dependency."""
    assert SHARED_TYPES.is_file()
    source = SHARED_TYPES.read_text(encoding="utf-8")
    assert "autonomy_core" not in source, (
        "eidos_shared.types must not reference autonomy-core"
    )


def test_decision_record_documents_option_b():
    # The plan doc may live at its original location or in the done/ archive
    # (siblings archive completed migration plans — 2026-12-18).
    candidates = (
        REPO_ROOT / "migration_plans" / "PHASE7_KANBAN.md",
        REPO_ROOT / "migration_plans" / "done" / "PHASE7_KANBAN.md",
    )
    plan_doc = next((p for p in candidates if p.is_file()), None)
    assert plan_doc is not None, (
        "PHASE7_KANBAN.md missing from migration_plans/ and migration_plans/done/"
    )
    text = plan_doc.read_text(encoding="utf-8")
    assert "DECIDED: Option B" in text
    assert "No cross-service regression gate needed" in text
"""Phase 4.16 — Dream Cycle Integration tests (G6 gate).

Covers the five deliverables wired into ``identity.dream.DreamCycle``:

* 4.16.1 SOULManager PRERS deltas applied in the postmortem phase
* 4.16.2 Signature drift measured for lucidity markers (VoiceSafetyMonitor)
* 4.16.3 CounterfactualPatch + MayumiReview on rewiring proposals
* 4.16.4 ApperceptionGenerative MICE candidates in NREM/REM
* 4.16.5 SOULManager identity anchors (7) for Ghost Anchor grounding
* G1 §7 atomic snapshot + full dream-cycle integration regression

Run with the sibling services on the path (monorepo layout)::

    PYTHONPATH=<repo>/services/autonomy-core/src:<repo>/services/apperception/src \\
        pytest tests/test_dream_cycle_phase4.py
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from eidos_shared.types import CouplingType, Voice

from identity.bicameral import SynthesisResult
from identity.config import IdentityConfig
from identity.dream import DreamCycle, DreamResult
from identity.dream_phase4 import (
    COUPLING_TO_PRERS,
    DREAM_GENERATIVE_SEED,
    Phase4DreamIntegration,
    Phase4DreamOutcome,
)
from identity.mayumi_review import MayumiReview, ReviewDecision
from identity.postmortem import (
    CrossVoiceSynthesis,
    Event,
    EventSeverity,
    EventType,
    PostmortemRecord,
)
from identity.rewire_integration import RewireDecision
from identity.rewiring import RewireProposal as LegacyRewireProposal
from identity.soul import SoulManager
from identity.soul_manager import DEFAULT_GHOST_ANCHORS, SOULManager

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_config(tmp_path: Path) -> IdentityConfig:
    return IdentityConfig(soul_path=tmp_path / "SOUL.md")


@pytest.fixture
def soul(tmp_path: Path) -> SOULManager:
    manager = SOULManager(
        soul_path=tmp_path / "SOUL.md",
        state_path=tmp_path / "snapshot.json",
        voice_id="pixie",
    )
    manager.load()
    return manager


@pytest.fixture
def integration(soul: SOULManager, tmp_path: Path) -> Phase4DreamIntegration:
    return Phase4DreamIntegration(
        soul_manager=soul,
        snapshot_path=tmp_path / "snapshot.json",
    )


def make_record(
    coupling_types: list[str] | None = None,
    severity: EventSeverity = EventSeverity.HIGH,
    procedural_updates: list | dict | None = None,
    confidence: float = 0.8,
    event_id: str = "evt_test",
) -> PostmortemRecord:
    event = Event(
        event_id=event_id,
        event_type=EventType.INCIDENT,
        severity=severity,
        timestamp=datetime.now(UTC),
        description="synthetic test incident",
        source="test",
        affected_voices=["erika"],
        coupling_types=coupling_types if coupling_types is not None else ["ethical_A_O"],
    )
    synthesis = CrossVoiceSynthesis(
        event_id=event_id,
        timestamp=datetime.now(UTC),
        procedural_updates=procedural_updates if procedural_updates is not None else [],
        confidence=confidence,
    )
    return PostmortemRecord(
        event=event,
        voice_postmortems={},
        cross_voice_synthesis=synthesis,
        timestamp=datetime.now(UTC),
    )


def make_decision(
    current: CouplingType = CouplingType.ETHICAL_A_O,
    proposed: CouplingType = CouplingType.TACTICAL_A_W,
    voice: Voice = Voice("erika"),
    stage: str = "applied",
    trigger_error: float = 0.6,
    with_proposal: bool = True,
) -> RewireDecision:
    proposal = None
    if with_proposal:
        proposal = LegacyRewireProposal(
            voice=voice,
            current_coupling=current,
            proposed_coupling=proposed,
            trigger_error=trigger_error,
            prers_gate_score=0.7,
            confidence=0.8,
            rationale="synthetic dream rewire",
        )
    return RewireDecision(
        voice=str(voice),
        stage=stage,
        trigger_error=trigger_error,
        proposal=proposal,
    )


class _FakeGenerative:
    """Duck-typed ApperceptionGenerative recording its inputs."""

    def __init__(self, raise_on_explore: bool = False) -> None:
        self.calls: list[dict] = []
        self.raise_on_explore = raise_on_explore

    def explore(self, memory=None, soul_modulation=None, current=None):
        if self.raise_on_explore:
            raise RuntimeError("generative exploded")
        self.calls.append(
            {"memory": memory, "soul_modulation": soul_modulation, "current": current}
        )
        return []


class _FakeMonitor:
    """Duck-typed VoiceSafetyMonitor lucidity hook."""

    def __init__(self, raise_on_observe: bool = False) -> None:
        self.observations: list[tuple] = []
        self.raise_on_observe = raise_on_observe

    def observe_lucidity(self, voice_id, markers, stress_event):
        if self.raise_on_observe:
            raise RuntimeError("monitor exploded")
        self.observations.append((voice_id, markers, stress_event))


class _MinimalSoul:
    """Soul stub with drift measurement but no stress-event emitter."""

    voice_id = "erika"

    def measure_signature_drift(self):
        return {
            "cosine_distance": 0.25,
            "magnitude_change": 0.1,
            "current_magnitude": 1.1,
            "baseline_magnitude": 1.0,
        }


# ---------------------------------------------------------------------------
# 4.16.5 — Ghost Anchor grounding
# ---------------------------------------------------------------------------


class TestGhostAnchorGrounding:
    def test_resolve_returns_seven_anchors_from_soul_manager(self, integration):
        anchors = integration.resolve_ghost_anchors()
        assert len(anchors) == 7
        assert sorted(anchors) == [1, 2, 3, 4, 5, 6, 7]
        assert anchors == DEFAULT_GHOST_ANCHORS
        assert anchors[4] == "hand_on_hand"

    def test_override_via_soul_manager_is_reflected(self, integration, soul):
        soul.set_ghost_anchors({1: "custom_anchor", 2: "second_anchor"})
        anchors = integration.resolve_ghost_anchors()
        assert anchors[1] == "custom_anchor"
        assert anchors[2] == "second_anchor"
        # Phase 5.4 (5.4.3): overrides merge onto the default 7 anchors,
        # preserving the 7-anchor invariant (replaces the 4.4 replacement
        # semantics where a partial override shrank the mapping)
        assert len(anchors) == 7
        assert anchors[4] == DEFAULT_GHOST_ANCHORS[4]

    def test_fallback_when_no_soul_manager(self):
        integration = Phase4DreamIntegration()
        anchors = integration.resolve_ghost_anchors()
        assert anchors == DEFAULT_GHOST_ANCHORS

    def test_custom_fallback_argument(self):
        integration = Phase4DreamIntegration()
        anchors = integration.resolve_ghost_anchors(fallback={1: "x"})
        assert anchors == {1: "x"}

    def test_fallback_on_invalid_manager_responses(self):
        mock_soul = MagicMock(spec=SoulManager)
        integration = Phase4DreamIntegration(soul_manager=mock_soul)
        anchors = integration.resolve_ghost_anchors()
        assert anchors == DEFAULT_GHOST_ANCHORS

    def test_fallback_when_getter_raises(self, integration):
        # the rich SOULManager exposes get_identity_anchors directly
        with patch.object(
            integration.soul_manager,
            "get_identity_anchors",
            side_effect=RuntimeError("soul offline"),
        ):
            anchors = integration.resolve_ghost_anchors()
        assert anchors == DEFAULT_GHOST_ANCHORS

    def test_resolve_through_soul_facade(self, tmp_path):
        facade = SoulManager(IdentityConfig(soul_path=tmp_path / "SOUL.md"))
        facade.load()
        integration = Phase4DreamIntegration(soul_manager=facade)
        anchors = integration.resolve_ghost_anchors()
        assert len(anchors) == 7
        assert anchors == DEFAULT_GHOST_ANCHORS


# ---------------------------------------------------------------------------
# 4.16.1 — Postmortem PRERS deltas
# ---------------------------------------------------------------------------


class TestPostmortemPrersDeltas:
    def test_deltas_applied_to_signature(self, integration, soul):
        before = soul.get_signature()
        applied = integration.apply_postmortem_prers_deltas([make_record()])
        after = soul.get_signature()

        # HIGH severity (0.12) x confidence 0.8 over ethical_A_O dims (2)
        assert applied == pytest.approx({"PRER-2": 0.048, "PRER-6": 0.048})
        assert before != after
        dream_entries = [h for h in soul.history if h.get("coupling_type") == "dream_cycle"]
        assert len(dream_entries) == 1
        assert set(dream_entries[0]["prers_deltas"]) == {"PRER-2", "PRER-6"}

    def test_severity_weight_ordering(self, integration):
        weights = {}
        for severity, expected in [
            (EventSeverity.CRITICAL, 0.20),
            (EventSeverity.HIGH, 0.12),
            (EventSeverity.MEDIUM, 0.06),
            (EventSeverity.LOW, 0.03),
        ]:
            applied = integration.apply_postmortem_prers_deltas(
                [make_record(severity=severity, coupling_types=["pattern_A_W"])]
            )
            weights[severity] = applied["PRER-8"]
            integration.soul_manager.reset()
        assert weights[EventSeverity.CRITICAL] > weights[EventSeverity.HIGH]
        assert weights[EventSeverity.HIGH] > weights[EventSeverity.MEDIUM]
        assert weights[EventSeverity.MEDIUM] > weights[EventSeverity.LOW]
        # exact consolidation math: weight x confidence(0.8) / 1 dim
        assert weights[EventSeverity.HIGH] == pytest.approx(0.12 * 0.8)

    def test_confidence_scales_deltas(self, integration):
        full = integration.apply_postmortem_prers_deltas(
            [make_record(confidence=1.0, coupling_types=["pattern_A_W"])]
        )
        integration.soul_manager.reset()
        half = integration.apply_postmortem_prers_deltas(
            [make_record(confidence=0.5, coupling_types=["pattern_A_W"])]
        )
        assert half["PRER-8"] == pytest.approx(full["PRER-8"] / 2)

    def test_explicit_prer_update_passthrough(self, integration):
        applied = integration.apply_postmortem_prers_deltas(
            [
                make_record(
                    coupling_types=[],
                    procedural_updates=[{"pattern": "PRER-5", "value": 0.3}],
                )
            ]
        )
        assert applied == pytest.approx({"PRER-5": 0.3})

    def test_coupling_keyed_procedural_update_distributes(self, integration):
        applied = integration.apply_postmortem_prers_deltas(
            [
                make_record(
                    procedural_updates=[{"coupling": "exploratory_A_W", "delta": 0.2}],
                    coupling_types=[],
                )
            ]
        )
        assert applied == pytest.approx({"PRER-9": 0.1, "PRER-10": 0.1})

    def test_dict_form_procedural_updates(self, integration):
        applied = integration.apply_postmortem_prers_deltas(
            [make_record(procedural_updates={"PRER-3": 0.25}, coupling_types=[])]
        )
        assert applied == pytest.approx({"PRER-3": 0.25})

    def test_non_numeric_procedural_updates_ignored(self, integration):
        applied = integration.apply_postmortem_prers_deltas(
            [
                make_record(
                    coupling_types=[],
                    procedural_updates=[
                        {
                            "type": "monitoring",
                            "description": "earlier detection",
                            "priority": "high",
                        }
                    ],
                )
            ]
        )
        assert applied == {}

    def test_unknown_coupling_skipped(self, integration):
        applied = integration.apply_postmortem_prers_deltas(
            [make_record(coupling_types=["autonomous_tick", "general"])]
        )
        assert applied == {}

    def test_multiple_records_accumulate(self, integration):
        applied = integration.apply_postmortem_prers_deltas(
            [
                make_record(coupling_types=["ethical_A_O"], event_id="a"),
                make_record(coupling_types=["ethical_A_O"], event_id="b"),
            ]
        )
        assert applied["PRER-2"] == pytest.approx(2 * 0.048)

    def test_empty_records_noop(self, integration, soul):
        before = soul.get_signature()
        assert integration.apply_postmortem_prers_deltas([]) == {}
        assert integration.apply_postmortem_prers_deltas(None) == {}
        assert soul.get_signature() == before

    def test_no_soul_manager_drops_safely(self):
        integration = Phase4DreamIntegration()
        assert integration.apply_postmortem_prers_deltas([make_record()]) == {}

    def test_apply_failure_failsoft(self, soul):
        integration = Phase4DreamIntegration(soul_manager=soul)
        with patch.object(
            soul, "apply_prers_deltas", side_effect=RuntimeError("soul write failed")
        ):
            assert integration.apply_postmortem_prers_deltas([make_record()]) == {}

    def test_malformed_record_skipped(self, integration):
        broken = MagicMock()
        broken.event = None
        applied = integration.apply_postmortem_prers_deltas([broken, make_record()])
        assert applied == pytest.approx({"PRER-2": 0.048, "PRER-6": 0.048})

    def test_learning_rate_override(self, integration, soul):
        applied = integration.apply_postmortem_prers_deltas(
            [make_record()], learning_rate=0.5
        )
        assert applied  # reported deltas unchanged; rate affects the signature step
        assert soul.history[-1]["coupling_type"] == "dream_cycle"

    def test_coupling_mapping_covers_all_patterns(self):
        assert set(COUPLING_TO_PRERS) == {
            "tactical_A_W",
            "strategic_A_W",
            "ethical_A_O",
            "pattern_A_W",
            "exploratory_A_W",
        }
        for dims in COUPLING_TO_PRERS.values():
            for dim in dims:
                assert dim.upper().startswith("PRER-")


# ---------------------------------------------------------------------------
# 4.16.2 — Lucidity markers (VoiceSafetyMonitor)
# ---------------------------------------------------------------------------


class TestLucidityMarkers:
    def test_markers_from_signature_drift(self, integration):
        result = integration.measure_lucidity()
        markers = result["markers"]
        assert set(markers) == {
            "cosine_distance",
            "magnitude_change",
            "current_magnitude",
            "baseline_magnitude",
            "lucidity_score",
        }
        assert markers["lucidity_score"] == pytest.approx(
            1.0 - markers["cosine_distance"]
        )
        assert 0.0 <= markers["lucidity_score"] <= 1.0

    def test_drift_reflects_signature_change(self, integration, soul):
        soul.set_signature(soul.baseline_signature)
        perfect = integration.measure_lucidity()["markers"]["lucidity_score"]
        assert perfect == pytest.approx(1.0)
        # Move the signature onto a single axis -> drift vs the uniform baseline
        orthogonal = np.zeros(soul.signature_dim)
        orthogonal[0] = 1.0
        soul.set_signature(orthogonal)
        drifted = integration.measure_lucidity()["markers"]
        assert drifted["lucidity_score"] < perfect
        assert drifted["cosine_distance"] == pytest.approx(
            1.0 - 1.0 / np.sqrt(soul.signature_dim), abs=1e-6
        )

    def test_stress_event_schema_g1_s5(self, integration):
        result = integration.measure_lucidity()
        event = result["stress_event"]
        assert event is not None
        assert event["channel"] == "A_A"
        assert event["source_module"] == "soul_manager"
        assert event["voice_id"] == "pixie"
        assert event["level"] == pytest.approx(result["markers"]["cosine_distance"])
        assert "magnitude_change" in event["context"]
        json.dumps(event)  # JSON-safe

    def test_manual_event_fallback_without_emitter(self):
        integration = Phase4DreamIntegration(soul_manager=_MinimalSoul())
        result = integration.measure_lucidity(voice_id="erika")
        event = result["stress_event"]
        assert event is not None
        assert event["channel"] == "A_A"
        assert event["source_module"] == "dream_cycle"
        assert event["voice_id"] == "erika"
        assert event["level"] == pytest.approx(0.25)

    def test_monitor_hook_receives_markers(self):
        monitor = _FakeMonitor()
        integration = Phase4DreamIntegration(
            soul_manager=_MinimalSoul(), voice_safety_monitor=monitor
        )
        result = integration.measure_lucidity(voice_id="erika")
        assert result["monitor_fed"] is True
        assert len(monitor.observations) == 1
        voice_id, markers, stress_event = monitor.observations[0]
        assert voice_id == "erika"
        assert markers["lucidity_score"] == pytest.approx(0.75)
        assert stress_event["channel"] == "A_A"

    def test_monitor_hook_failure_failsoft(self):
        monitor = _FakeMonitor(raise_on_observe=True)
        integration = Phase4DreamIntegration(
            soul_manager=_MinimalSoul(), voice_safety_monitor=monitor
        )
        result = integration.measure_lucidity()
        assert result["monitor_fed"] is False
        assert result["stress_event"] is not None

    def test_monitor_without_hook_not_fed(self):
        integration = Phase4DreamIntegration(
            soul_manager=_MinimalSoul(), voice_safety_monitor=object()
        )
        result = integration.measure_lucidity()
        assert result["monitor_fed"] is False

    def test_no_soul_manager_empty(self):
        integration = Phase4DreamIntegration()
        result = integration.measure_lucidity()
        assert result == {"markers": {}, "stress_event": None, "monitor_fed": False}

    def test_malformed_drift_failsoft(self):
        class _BrokenSoul:
            def measure_signature_drift(self):
                return "not-a-dict"

        integration = Phase4DreamIntegration(soul_manager=_BrokenSoul())
        result = integration.measure_lucidity()
        assert result["markers"] == {}
        assert result["stress_event"] is None

    def test_drift_exception_failsoft(self):
        class _ExplodingSoul:
            def measure_signature_drift(self):
                raise RuntimeError("drift offline")

        integration = Phase4DreamIntegration(soul_manager=_ExplodingSoul())
        result = integration.measure_lucidity()
        assert result["markers"] == {}


# ---------------------------------------------------------------------------
# 4.16.3 — CounterfactualPatch + MayumiReview post-voice review
# ---------------------------------------------------------------------------


class TestCounterfactualMayumiReview:
    def test_ethical_weakening_hard_rejected(self, integration):
        decision = make_decision(
            current=CouplingType.ETHICAL_A_O, proposed=CouplingType.TACTICAL_A_W
        )
        result = integration.review_rewiring([decision], cycle=1)
        reviews = result["mayumi_reviews"]
        assert len(reviews) == 1
        assert reviews[0]["decision"] == ReviewDecision.REJECT.value
        assert reviews[0]["confidence"] == 1.0
        assert "hard reject" in reviews[0]["reasoning"]
        assert reviews[0]["ethical_A_O_impact"] == pytest.approx(-0.75)
        assert reviews[0]["applied"] is True
        assert reviews[0]["stage"] == "applied"

    def test_ethical_strengthening_approved(self, integration):
        decision = make_decision(
            current=CouplingType.TACTICAL_A_W, proposed=CouplingType.ETHICAL_A_O
        )
        result = integration.review_rewiring([decision], cycle=1)
        review = result["mayumi_reviews"][0]
        assert review["decision"] == ReviewDecision.APPROVE.value
        assert review["ethical_A_O_impact"] == pytest.approx(0.75)

    def test_neutral_rewire_scored_not_hard_rejected(self, integration):
        decision = make_decision(
            current=CouplingType.TACTICAL_A_W, proposed=CouplingType.PATTERN_A_W
        )
        result = integration.review_rewiring([decision], cycle=1)
        review = result["mayumi_reviews"][0]
        assert review["decision"] in {
            ReviewDecision.APPROVE.value,
            ReviewDecision.MODIFY.value,
        }
        assert review["ethical_A_O_impact"] == 0.0

    def test_counterfactual_evaluations_produced_and_ranked(self, integration):
        decision = make_decision()
        result = integration.review_rewiring([decision], cycle=1)
        evaluations = result["counterfactual_evaluations"]
        assert len(evaluations) == integration.counterfactual_n
        ranks = [e["rank"] for e in evaluations]
        assert ranks == sorted(ranks)
        energies = [e["expected_free_energy"] for e in evaluations]
        # ranked by Expected Free Energy ascending (G ascending order)
        assert energies == sorted(energies)
        for evaluation in evaluations:
            assert evaluation["plan_id"]
            json.dumps(evaluation)

    def test_no_proposal_skipped(self, integration):
        decision = make_decision(with_proposal=False)
        result = integration.review_rewiring([decision], cycle=1)
        assert result == {"counterfactual_evaluations": [], "mayumi_reviews": []}

    def test_empty_decisions(self, integration):
        assert integration.review_rewiring([]) == {
            "counterfactual_evaluations": [],
            "mayumi_reviews": [],
        }
        assert integration.review_rewiring(None) == {
            "counterfactual_evaluations": [],
            "mayumi_reviews": [],
        }

    def test_proposal_conversion_fields(self, integration):
        decision = make_decision(stage="ethics_rejected", trigger_error=0.9)
        proposal = integration._to_mayumi_proposal(decision, 2, 5, None)
        assert proposal.proposal_id == "rw-dream-5-02-erika-ethical_A_O-tactical_A_W"
        assert proposal.coupling_id == "ethical_A_O"
        assert proposal.change_type == "rebalance"
        assert proposal.voice_id == "erika"
        assert isinstance(proposal.voice_id, str)
        assert proposal.metadata["source"] == "dream_rewire_phase"
        assert proposal.metadata["stage"] == "ethics_rejected"
        assert proposal.metadata["trigger_error"] == pytest.approx(0.9)
        assert proposal.metadata["proposed_coupling"] == "tactical_A_W"

    def test_state_vector_strength_read(self, integration):
        state = MagicMock()
        state.active_couplings = {"ethical_A_O": 0.8}
        decision = make_decision()
        proposal = integration._to_mayumi_proposal(decision, 0, 1, state)
        assert proposal.current_strength == pytest.approx(0.8)
        assert proposal.proposed_strength == pytest.approx(0.8)

    def test_rate_limit_downgrades_second_approval(self, integration):
        decision_a = make_decision(
            current=CouplingType.TACTICAL_A_W, proposed=CouplingType.PATTERN_A_W
        )
        decision_b = make_decision(
            current=CouplingType.TACTICAL_A_W, proposed=CouplingType.STRATEGIC_A_W
        )
        # Both share coupling_id 'tactical_A_W' -> second approval rate-limited
        result_a = integration.review_rewiring([decision_a], cycle=1)
        result_b = integration.review_rewiring([decision_b], cycle=2)
        decisions = [
            result_a["mayumi_reviews"][0]["decision"],
            result_b["mayumi_reviews"][0]["decision"],
        ]
        # first lands approve/modify; if it approved, the second must be dampened
        if decisions[0] == ReviewDecision.APPROVE.value:
            assert decisions[1] == ReviewDecision.MODIFY.value

    def test_mayumi_receives_soul_manager(self, integration):
        reviewer = MagicMock(spec=MayumiReview)
        reviewer.review_rewire_proposal.return_value = MagicMock(
            decision=ReviewDecision.APPROVE,
            confidence=0.9,
            reasoning="ok",
            score=0.8,
            modified_proposal=None,
        )
        integration.mayumi_review = reviewer
        decision = make_decision()
        integration.review_rewiring([decision], cycle=1)
        _args, kwargs = reviewer.review_rewire_proposal.call_args
        assert kwargs["soul_manager"] is integration.soul_manager

    def test_malformed_proposal_failsoft(self, integration):
        class _NoAttrs:
            def __getattr__(self, name):
                raise AttributeError(name)

        decision = MagicMock()
        decision.proposal = _NoAttrs()  # conversion raises -> record skipped
        result = integration.review_rewiring([decision], cycle=1)
        assert result == {"counterfactual_evaluations": [], "mayumi_reviews": []}

    def test_counterfactual_failure_failsoft_but_review_runs(self, integration):
        class _BrokenPatch:
            def generate_counterfactuals(self, *args, **kwargs):
                raise RuntimeError("counterfactual offline")

        integration._counterfactual = _BrokenPatch()
        decision = make_decision()
        result = integration.review_rewiring([decision], cycle=1)
        assert result["counterfactual_evaluations"] == []
        assert len(result["mayumi_reviews"]) == 1

    def test_multiple_decisions_all_reviewed(self, integration):
        decisions = [
            make_decision(current=CouplingType.ETHICAL_A_O, proposed=CouplingType.TACTICAL_A_W),
            make_decision(current=CouplingType.TACTICAL_A_W, proposed=CouplingType.ETHICAL_A_O),
            make_decision(with_proposal=False),
        ]
        result = integration.review_rewiring(decisions, cycle=3)
        assert len(result["mayumi_reviews"]) == 2
        ids = {r["proposal_id"] for r in result["mayumi_reviews"]}
        assert len(ids) == 2  # unique proposal ids


# ---------------------------------------------------------------------------
# 4.16.4 — ApperceptionGenerative MICE exploration
# ---------------------------------------------------------------------------


class TestMiceExploration:
    def test_generative_produces_four_candidates(self, integration):
        candidates = integration.explore_mice("NREM")
        assert len(candidates) == 4
        drives = [c["mice_drive"] for c in candidates]
        assert drives == ["exploration", "mass_consistent", "prers_focused", "ground_challenge"]
        for candidate in candidates:
            assert candidate["phase"] == "NREM"
            assert 0.0 <= candidate["novelty"] <= 1.0
            assert candidate["hypothesis"]
            json.dumps(candidate)

    def test_deterministic_with_seed(self, soul, tmp_path):
        first = Phase4DreamIntegration(
            soul_manager=soul, generative_seed=DREAM_GENERATIVE_SEED
        )
        second = Phase4DreamIntegration(
            soul_manager=soul, generative_seed=DREAM_GENERATIVE_SEED
        )
        assert first.explore_mice("NREM") == second.explore_mice("NREM")

    def test_injected_generative_receives_contract_args(self, soul):
        fake = _FakeGenerative()
        integration = Phase4DreamIntegration(soul_manager=soul, generative=fake)
        result = integration.explore_mice("REM", memory={"direction": None})
        assert result == []
        assert len(fake.calls) == 1
        call = fake.calls[0]
        assert call["memory"] == {"direction": None}
        assert isinstance(call["soul_modulation"], dict)
        assert call["current"] is None

    def test_default_memory_context_from_soul(self, soul):
        fake = _FakeGenerative()
        integration = Phase4DreamIntegration(soul_manager=soul, generative=fake)
        integration.explore_mice("NREM")
        memory = fake.calls[0]["memory"]
        assert memory["source"] == "soul_manager"
        assert "crystallized_concepts" in memory

    def test_generative_failure_failsoft(self, soul):
        integration = Phase4DreamIntegration(
            soul_manager=soul, generative=_FakeGenerative(raise_on_explore=True)
        )
        assert integration.explore_mice("REM") == []

    def test_generative_unavailable_failsoft(self):
        integration = Phase4DreamIntegration()
        with patch(
            "identity.dream_phase4._bootstrap_service_paths",
            side_effect=ImportError("no apperception"),
        ):
            # bootstrap itself swallows nothing; force the import to fail
            with patch.dict("sys.modules", {"apperception.layer": None}):
                candidates = integration.explore_mice("NREM")
        assert candidates == []

    def test_rank_mice_candidates_novelty_desc(self, integration):
        candidates = [
            {"mice_drive": "a", "novelty": 0.2},
            {"mice_drive": "b", "novelty": 0.9},
            {"mice_drive": "c", "novelty": 0.5},
        ]
        ranked = integration.rank_mice_candidates(candidates)
        assert [c["novelty"] for c in ranked] == [0.9, 0.5, 0.2]

    def test_rank_mice_candidates_empty_safe(self, integration):
        assert integration.rank_mice_candidates([]) == []
        assert integration.rank_mice_candidates(None) == []

    def test_soul_modulation_dict_contract(self, soul):
        integration = Phase4DreamIntegration(soul_manager=soul)
        modulation = integration._soul_modulation()
        assert isinstance(modulation, dict)
        assert "stress_threshold_mod" in modulation

    def test_soul_modulation_mock_soul_neutral(self):
        integration = Phase4DreamIntegration(soul_manager=MagicMock())
        assert integration._soul_modulation() == {}


# ---------------------------------------------------------------------------
# G1 §7 — atomic snapshot
# ---------------------------------------------------------------------------


class TestSnapshotPersistence:
    def test_snapshot_written(self, integration, tmp_path):
        assert integration.persist_snapshot() is True
        snapshot_path = tmp_path / "snapshot.json"
        assert snapshot_path.exists()
        data = json.loads(snapshot_path.read_text())
        assert data["version"] == 1
        assert "current_signature" in data

    def test_snapshot_no_soul_manager(self):
        integration = Phase4DreamIntegration()
        assert integration.persist_snapshot() is False

    def test_snapshot_failure_failsoft(self, soul):
        integration = Phase4DreamIntegration(soul_manager=soul)
        with patch.object(soul, "save_state", side_effect=OSError("disk full")):
            assert integration.persist_snapshot() is False


# ---------------------------------------------------------------------------
# Outcome container
# ---------------------------------------------------------------------------


class TestPhase4DreamOutcome:
    def test_to_dict_json_safe(self):
        outcome = Phase4DreamOutcome(
            ghost_anchors={1: "tea_punctuation"},
            prers_deltas_applied={"PRER-2": 0.05},
            lucidity_markers={"lucidity_score": 0.7},
            lucidity_stress_event={"channel": "A_A", "level": 0.3},
            counterfactual_evaluations=[{"plan_id": "cf-1"}],
            mayumi_reviews=[{"decision": "approve"}],
            mice_candidates={"NREM": [{"mice_drive": "exploration"}]},
            snapshot_saved=True,
        )
        data = outcome.to_dict()
        json.dumps(data)
        assert data["ghost_anchors"] == {"1": "tea_punctuation"}
        assert data["snapshot_saved"] is True

    def test_defaults_empty(self):
        outcome = Phase4DreamOutcome()
        assert outcome.ghost_anchors == {}
        assert outcome.mice_candidates == {}
        assert outcome.snapshot_saved is False


# ---------------------------------------------------------------------------
# Full dream-cycle integration (G6 acceptance surface)
# ---------------------------------------------------------------------------


def _mock_cycle_internals(dream_cycle: DreamCycle, mock_bicameral: MagicMock) -> None:
    """Patch the network-touching helpers of a full cycle run (test_dream.py pattern)."""
    dream_cycle.bicameral = mock_bicameral
    patch.object(dream_cycle, "_collect_logs", new_callable=AsyncMock, return_value=[]).start()
    patch.object(
        dream_cycle, "_recall_hypotheses", new_callable=AsyncMock, return_value=[]
    ).start()
    patch.object(
        dream_cycle, "_generate_identity_md", new_callable=AsyncMock, return_value="# md"
    ).start()
    patch.object(
        dream_cycle, "_compact_future_letters", new_callable=AsyncMock
    ).start()
    patch.object(
        dream_cycle, "_retain_dream_results", new_callable=AsyncMock
    ).start()


def _bicameral_mock() -> MagicMock:
    mock = MagicMock()
    mock.run_deliberation = AsyncMock(
        return_value=SynthesisResult(
            consensus="test consensus",
            evolution_updates={"architectural_clarity": 0.6},
            conflicts_resolved=[],
            voice_contributions={},
        )
    )
    return mock


class TestDreamCycleIntegration:
    @pytest.mark.asyncio
    async def test_full_cycle_produces_phase4_outcome(self, tmp_config, tmp_path):
        integration = Phase4DreamIntegration(snapshot_path=tmp_path / "snapshot.json")
        dream_cycle = DreamCycle(tmp_config, phase4_integration=integration)
        _mock_cycle_internals(dream_cycle, _bicameral_mock())
        try:
            result = await dream_cycle.run_dream_cycle()
        finally:
            patch.stopall()

        assert isinstance(result, DreamResult)
        outcome = result.phase4_outcome
        assert isinstance(outcome, Phase4DreamOutcome)
        # 4.16.5: grounded anchors (7) from the cycle's soul manager
        assert len(outcome.ghost_anchors) == 7
        # 4.16.4: NREM generative MICE candidates present
        assert len(outcome.mice_candidates["NREM"]) == 4
        # 4.16.2: lucidity markers + G1 §5 stress event measured
        assert "lucidity_score" in outcome.lucidity_markers
        assert outcome.lucidity_stress_event is not None
        assert outcome.lucidity_stress_event["channel"] == "A_A"
        # G1 §7: snapshot persisted
        assert outcome.snapshot_saved is True
        assert (tmp_path / "snapshot.json").exists()
        # legacy fields intact
        assert result.soul_patches == {"architectural_clarity": 0.6}
        json.dumps(outcome.to_dict())

    @pytest.mark.asyncio
    async def test_mocked_soul_manager_cycle_failsoft(self, tmp_config):
        dream_cycle = DreamCycle(tmp_config)
        mock_soul = MagicMock(spec=SoulManager)
        mock_soul.get_evolution_vector.return_value = {}
        mock_soul.get_identity_anchors.return_value = {"name": "T"}
        dream_cycle.soul_manager = mock_soul
        _mock_cycle_internals(dream_cycle, _bicameral_mock())
        try:
            result = await dream_cycle.run_dream_cycle()
        finally:
            patch.stopall()

        outcome = result.phase4_outcome
        assert outcome is not None
        # ghost anchors fall back to the default 7 with a mock soul manager
        assert outcome.ghost_anchors == DEFAULT_GHOST_ANCHORS
        # mock drift returns MagicMock -> markers stay empty, no crash
        assert outcome.lucidity_markers == {}
        assert outcome.lucidity_stress_event is None
        assert outcome.prers_deltas_applied == {}
        mock_soul.save_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_postmortem_deltas_applied_during_cycle(self, tmp_config, tmp_path):
        integration = Phase4DreamIntegration(snapshot_path=tmp_path / "snapshot.json")
        dream_cycle = DreamCycle(tmp_config, phase4_integration=integration)
        records = [make_record(coupling_types=["ethical_A_O"], severity=EventSeverity.CRITICAL)]
        _mock_cycle_internals(dream_cycle, _bicameral_mock())
        patch.object(
            dream_cycle, "_run_postmortem_phase", new_callable=AsyncMock, return_value=records
        ).start()
        try:
            result = await dream_cycle.run_dream_cycle()
        finally:
            patch.stopall()

        applied = result.phase4_outcome.prers_deltas_applied
        # CRITICAL (0.20) x confidence (0.8) / 2 ethical dims
        assert applied == pytest.approx({"PRER-2": 0.08, "PRER-6": 0.08})
        # the signature on the cycle's soul manager actually moved
        manager = dream_cycle.soul_manager.manager
        assert any(h.get("coupling_type") == "dream_cycle" for h in manager.history)

    @pytest.mark.asyncio
    async def test_rewire_review_runs_during_cycle(self, tmp_config, tmp_path):
        integration = Phase4DreamIntegration(snapshot_path=tmp_path / "snapshot.json")
        dream_cycle = DreamCycle(tmp_config, phase4_integration=integration)
        decisions = [
            make_decision(
                current=CouplingType.ETHICAL_A_O, proposed=CouplingType.TACTICAL_A_W
            )
        ]
        _mock_cycle_internals(dream_cycle, _bicameral_mock())
        patch.object(
            dream_cycle, "_run_rewire_phase", return_value=decisions
        ).start()
        try:
            result = await dream_cycle.run_dream_cycle()
        finally:
            patch.stopall()

        outcome = result.phase4_outcome
        assert len(outcome.mayumi_reviews) == 1
        assert outcome.mayumi_reviews[0]["decision"] == ReviewDecision.REJECT.value
        assert len(outcome.counterfactual_evaluations) == integration.counterfactual_n

    @pytest.mark.asyncio
    async def test_ghost_anchors_grounded_from_soul_manager(self, tmp_config, tmp_path):
        integration = Phase4DreamIntegration(snapshot_path=tmp_path / "snapshot.json")
        dream_cycle = DreamCycle(tmp_config, phase4_integration=integration)
        custom = {i: f"anchor_{i}" for i in range(1, 8)}
        custom[4] = "hand_on_hand_custom"
        dream_cycle.soul_manager.manager.set_ghost_anchors(custom)
        _mock_cycle_internals(dream_cycle, _bicameral_mock())
        try:
            result = await dream_cycle.run_dream_cycle()
        finally:
            patch.stopall()

        assert result.phase4_outcome.ghost_anchors[4] == "hand_on_hand_custom"
        assert dream_cycle.ghost_anchors[4] == "hand_on_hand_custom"

    @pytest.mark.asyncio
    async def test_rem_skipped_without_generative_candidates(self, tmp_config, tmp_path):
        # Low/zero Φ -> REM skipped; REM candidates empty, NREM still generated
        integration = Phase4DreamIntegration(snapshot_path=tmp_path / "snapshot.json")
        dream_cycle = DreamCycle(tmp_config, phase4_integration=integration)
        _mock_cycle_internals(dream_cycle, _bicameral_mock())
        try:
            result = await dream_cycle.run_dream_cycle()
        finally:
            patch.stopall()

        outcome = result.phase4_outcome
        assert outcome.mice_candidates["REM"] == []
        assert len(outcome.mice_candidates["NREM"]) == 4

    @pytest.mark.asyncio
    async def test_rem_phase_generates_candidates_when_phi_high(
        self, tmp_config, tmp_path
    ):
        integration = Phase4DreamIntegration(snapshot_path=tmp_path / "snapshot.json")
        dream_cycle = DreamCycle(tmp_config, phase4_integration=integration)
        _mock_cycle_internals(dream_cycle, _bicameral_mock())
        phi_payload = {
            "phi": 0.9,
            "mice": [],
            "computation_time_ms": 1.0,
            "subsets_evaluated": 2,
            "partitions_evaluated": 2,
        }
        patch.object(
            dream_cycle.phi_monitor, "compute_phi", new_callable=AsyncMock,
            return_value=phi_payload,
        ).start()
        try:
            result = await dream_cycle.run_dream_cycle()
        finally:
            patch.stopall()

        outcome = result.phase4_outcome
        assert len(outcome.mice_candidates["REM"]) == 4
        rem_drives = {c["mice_drive"] for c in outcome.mice_candidates["REM"]}
        assert rem_drives == {
            "exploration",
            "mass_consistent",
            "prers_focused",
            "ground_challenge",
        }

    @pytest.mark.asyncio
    async def test_dream_result_default_phase4_outcome_none(self):
        result = DreamResult(
            logs_processed=0,
            patterns_found=0,
            hypotheses_generated=0,
            soul_patches={},
            identity_md="",
            synthesis=MagicMock(),
        )
        assert result.phase4_outcome is None

    @pytest.mark.asyncio
    async def test_two_cycles_reproducible_mice(self, tmp_config, tmp_path):
        # Reproducible dream cycles: same seed + same call order -> identical
        # candidate batches across independent DreamCycle instances.
        async def run_one_cycle() -> DreamResult:
            integration = Phase4DreamIntegration(
                soul_manager=None,
                generative_seed=DREAM_GENERATIVE_SEED,
                snapshot_path=tmp_path / "snapshot.json",
            )
            cycle = DreamCycle(tmp_config, phase4_integration=integration)
            _mock_cycle_internals(cycle, _bicameral_mock())
            try:
                return await cycle.run_dream_cycle()
            finally:
                patch.stopall()

        first = await run_one_cycle()
        second = await run_one_cycle()

        first_nrem = first.phase4_outcome.mice_candidates["NREM"]
        second_nrem = second.phase4_outcome.mice_candidates["NREM"]
        assert [c["mice_drive"] for c in first_nrem] == [
            c["mice_drive"] for c in second_nrem
        ]
        assert [c["novelty"] for c in first_nrem] == [
            c["novelty"] for c in second_nrem
        ]
        assert [c["hypothesis"] for c in first_nrem] == [
            c["hypothesis"] for c in second_nrem
        ]

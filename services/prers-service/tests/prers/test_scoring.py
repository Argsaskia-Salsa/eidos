"""Tests for Phase 6.3: PRERS scoring engine (prers_service.scoring).

Covers subtasks 6.3.1-6.3.7: ScoredResponse, 11 dimension scorers, IRT theta
estimation (EAP/MAP), single-item pipeline, batch session scoring, and the
scoring-function registry with dynamic loading.
"""

import math
import random
from typing import Any

import pytest
from eidos_shared.types import PRERS_DIMENSIONS, PRERDimension, TestItemType

from prers_service.items import PRERSItem, get_item_bank, get_items_by_dimension
from prers_service.scoring import (
    DEFAULT_REGISTRY,
    ItemResponse,
    PRERSScorer,
    ScoredResponse,
    ScoringRegistry,
    TestSessionInput,
    estimate_theta_eap,
    estimate_theta_map,
    irt_probability,
    load_scorers,
    register_scorer,
)


def _passing_response(item: PRERSItem):
    """Build a response satisfying every constraint in item.scoring_key."""
    if item.expected_response_type == "boolean":
        return bool(item.scoring_key.get("expected", True))
    if item.expected_response_type == "categorical":
        if "expected" in item.scoring_key:
            return item.scoring_key["expected"]
        if "valid_options" in item.scoring_key:
            return item.scoring_key["valid_options"][0]
        # No enumerated options: any non-empty string passes by design.
        return "top-3 candidate"
    if item.expected_response_type == "ordinal":
        return int(item.scoring_key.get("min", 1))
    # numeric
    response: dict[str, Any] = {}
    field_bounds: dict[str, dict[str, float]] = {}
    for key, value in item.scoring_key.items():
        if key == "target_range":
            response["value"] = (value[0] + value[1]) / 2
        elif key.endswith("_range"):
            response[key[: -len("_range")]] = (value[0] + value[1]) / 2
        elif key.startswith("min_"):
            field_bounds.setdefault(key[4:], {})["min"] = value
        elif key.startswith("max_"):
            field_bounds.setdefault(key[4:], {})["max"] = value
    for field_name, bounds in field_bounds.items():
        if "min" in bounds and "max" in bounds:
            # Both bounds on one field: midpoint satisfies both.
            response[field_name] = (bounds["min"] + bounds["max"]) / 2
        elif "min" in bounds:
            response[field_name] = bounds["min"] + max(1.0, abs(bounds["min"]) * 0.5)
        else:
            response[field_name] = max(0.0, bounds["max"] - 1.0)
    return response


def _failing_response(item: PRERSItem):
    """Build a response violating every constraint in item.scoring_key."""
    if item.expected_response_type == "boolean":
        # Items without an "expected" key accept any bool by design; a
        # non-boolean is the malformed/failing shape for them.
        return "__not_a_boolean__"
    if item.expected_response_type == "categorical":
        return "__not_a_valid_option__"
    if item.expected_response_type == "ordinal":
        return int(item.scoring_key.get("max", 5)) + 10
    response = {}
    for key, value in item.scoring_key.items():
        if key == "target_range":
            response["value"] = value[1] + 100.0
        elif key.endswith("_range"):
            response[key[: -len("_range")]] = value[1] + 100.0
        elif key.startswith("min_"):
            response[key[4:]] = value - 100.0
        elif key.startswith("max_"):
            response[key[4:]] = value + 100.0
    return response


ALL_DIMENSIONS = [PRERDimension(d) for d in PRERS_DIMENSIONS]


class TestDimensionScorers:
    """6.3.2 — one functional scorer per canonical dimension."""

    @pytest.mark.parametrize("dimension", ALL_DIMENSIONS)
    def test_scorer_registered_for_every_dimension(self, dimension):
        assert DEFAULT_REGISTRY.get(dimension.value) is not None

    @pytest.mark.parametrize("dimension", ALL_DIMENSIONS)
    def test_passing_response_scores_one(self, dimension):
        scorer = PRERSScorer()
        item = get_items_by_dimension(dimension)[0]
        result = scorer.score_response(item, _passing_response(item), agent_id="agent-x")
        assert result.score == pytest.approx(1.0)
        assert result.passed is True
        assert result.error is None

    @pytest.mark.parametrize("dimension", ALL_DIMENSIONS)
    def test_failing_response_scores_zero(self, dimension):
        scorer = PRERSScorer()
        item = get_items_by_dimension(dimension)[0]
        result = scorer.score_response(item, _failing_response(item), agent_id="agent-x")
        assert result.score == pytest.approx(0.0)
        assert result.passed is False

    @pytest.mark.parametrize("dimension", ALL_DIMENSIONS)
    def test_malformed_response_never_raises(self, dimension):
        scorer = PRERSScorer()
        item = get_items_by_dimension(dimension)[0]
        result = scorer.score_response(item, None, agent_id="agent-x")
        assert 0.0 <= result.score <= 1.0
        assert isinstance(result.passed, bool)

    def test_partial_credit_is_fraction_of_constraints(self):
        scorer = PRERSScorer()
        item = next(
            i for i in get_item_bank()
            if len(i.scoring_key) >= 2 and i.expected_response_type == "numeric"
            and all(k.startswith(("min_", "max_")) for k in i.scoring_key)
        )
        # Satisfy exactly half of the constraints.
        response = {}
        keys = list(item.scoring_key)
        for key in keys[: len(keys) // 2]:
            if key.startswith("min_"):
                response[key[4:]] = item.scoring_key[key] + 1.0
            elif key.startswith("max_"):
                response[key[4:]] = item.scoring_key[key] - 1.0
        result = scorer.score_response(item, response, agent_id="agent-x")
        assert 0.0 < result.score < 1.0


class TestIRTProbability:
    """IRT response function properties."""

    def test_three_pl_at_difficulty(self):
        # P(b) = c + (1-c) * 0.5
        p = irt_probability(theta=0.4, a=1.2, b=0.4, c=0.2, model="3PL")
        assert p == pytest.approx(0.2 + 0.8 * 0.5)

    def test_two_pl_at_difficulty(self):
        assert irt_probability(theta=0.0, a=1.0, b=0.0, c=0.0, model="2PL") == pytest.approx(0.5)

    def test_monotone_in_theta(self):
        probs = [irt_probability(theta=t, a=1.0, b=0.0, c=0.1, model="3PL")
                 for t in (-2, -1, 0, 1, 2)]
        assert probs == sorted(probs)

    def test_bounds_at_extremes(self):
        assert irt_probability(theta=-8, a=1.0, b=0.0, c=0.1, model="3PL") == pytest.approx(0.1, abs=1e-3)
        assert irt_probability(theta=8, a=1.0, b=0.0, c=0.1, model="3PL") == pytest.approx(1.0, abs=1e-3)


def _simulate_scores(theta_true: float, seed: int) -> tuple[list[PRERSItem], list[float]]:
    """Simulate dichotomous responses for theta_true over the whole bank."""
    rng = random.Random(seed)
    items = get_item_bank()
    scores = []
    for item in items:
        p = irt_probability(theta_true, item.a, item.b, item.c, model="3PL")
        scores.append(1.0 if rng.random() < p else 0.0)
    return items, scores


class TestThetaEstimation:
    """6.3.3 — EAP/MAP theta estimation accuracy on synthetic data."""

    @pytest.mark.parametrize("theta_true", [-1.5, 0.0, 1.5])
    def test_eap_recovers_theta_within_tolerance(self, theta_true):
        items, scores = _simulate_scores(theta_true, seed=int(abs(theta_true) * 10) + 7)
        theta, se = estimate_theta_eap(items, scores)
        assert abs(theta - theta_true) <= 0.75, f"EAP off: {theta} vs {theta_true}"
        assert se > 0.0

    def test_eap_direction_follows_performance(self):
        items = get_item_bank()
        all_pass = [1.0] * len(items)
        all_fail = [0.0] * len(items)
        theta_pass, _ = estimate_theta_eap(items, all_pass)
        theta_fail, _ = estimate_theta_eap(items, all_fail)
        assert theta_pass > 0.0 > theta_fail

    def test_eap_empty_responses_return_prior(self):
        theta, se = estimate_theta_eap([], [], prior_mean=0.25, prior_sd=1.5)
        assert theta == pytest.approx(0.25)
        assert se == pytest.approx(1.5)

    def test_map_tracks_eap(self):
        items, scores = _simulate_scores(1.0, seed=42)
        theta_eap, _ = estimate_theta_eap(items, scores)
        theta_map, se_map = estimate_theta_map(items, scores)
        assert abs(theta_map - theta_eap) < 1.0
        assert se_map > 0.0

    def test_estimation_is_deterministic(self):
        items, scores = _simulate_scores(0.5, seed=3)
        assert estimate_theta_eap(items, scores) == estimate_theta_eap(items, scores)


class TestScoreResponsePipeline:
    """6.3.4 — single-item automated scoring pipeline."""

    def test_scored_response_fields(self):
        scorer = PRERSScorer()
        item = get_items_by_dimension(PRERDimension.OBJECTNESS)[0]
        result = scorer.score_response(
            item, _passing_response(item),
            agent_id="agent-1", latency_ms=42.0, metadata={"run": "unit"},
        )
        assert isinstance(result, ScoredResponse)
        assert result.item_id == item.id
        assert result.agent_id == "agent-1"
        assert result.dimension == item.dimension.value
        assert result.score == pytest.approx(1.0)
        assert result.latency_ms == pytest.approx(42.0)
        assert result.metadata == {"run": "unit"}
        assert result.timestamp.tzinfo is not None
        # Single-item theta is estimated at session level; None here.
        assert result.theta_estimate is None
        assert result.se_theta is None

    def test_scored_response_to_dict(self):
        scorer = PRERSScorer()
        item = get_items_by_dimension(PRERDimension.NUMBERS)[0]
        data = scorer.score_response(item, _passing_response(item)).to_dict()
        assert data["item_id"] == item.id
        assert data["dimension"] == "PRER-5"
        assert "timestamp" in data


class TestScoringRegistry:
    """6.3.6 — registry with dynamic loading."""

    def test_default_registry_covers_all_dimensions(self):
        assert set(DEFAULT_REGISTRY.dimensions()) == set(PRERS_DIMENSIONS)

    def test_custom_registry_overrides_scorer(self):
        registry = ScoringRegistry()
        load_scorers(registry)  # copy of defaults
        register_scorer("PRER-3", lambda item, response: (1.0, True), registry)
        scorer = PRERSScorer(registry=registry)
        item = get_items_by_dimension(PRERDimension.GEOMETRY)[0]
        result = scorer.score_response(item, None)
        assert result.score == pytest.approx(1.0)

    def test_unregister_falls_back_to_error_response(self):
        registry = ScoringRegistry()
        load_scorers(registry)
        registry.unregister("PRER-7")
        scorer = PRERSScorer(registry=registry)
        item = get_items_by_dimension(PRERDimension.COMPOSITIONALITY)[0]
        result = scorer.score_response(item, _passing_response(item))
        assert result.score == 0.0
        assert result.error is not None
        assert "PRER-7" in result.error

    def test_load_scorers_module_protocol(self, tmp_path):
        module_path = tmp_path / "custom_scorers.py"
        module_path.write_text(
            "def register(registry):\n"
            "    registry.register('PRER-9', lambda item, response: (0.42, False))\n",
            encoding="utf-8",
        )
        registry = ScoringRegistry()
        load_scorers(module_path, registry=registry)
        assert registry.get("PRER-9") is not None
        assert registry.get("PRER-1") is None


class TestScoreTestSession:
    """6.3.5 — batch scoring of a full test session."""

    def _session(self, agent_id="agent-b", response_fn=_passing_response):
        items = get_item_bank()
        responses = [
            ItemResponse(item_id=item.id, raw_response=response_fn(item), latency_ms=10.0)
            for item in items
        ]
        return TestSessionInput(agent_id=agent_id, responses=responses)

    def test_batch_scores_every_item(self):
        scorer = PRERSScorer()
        session = self._session()
        results = scorer.score_test_session(session)
        assert len(results) == len(get_item_bank())
        assert all(r.error is None for r in results)
        assert all(r.score == pytest.approx(1.0) for r in results)

    def test_session_theta_attached_to_every_response(self):
        scorer = PRERSScorer()
        results = scorer.score_test_session(self._session())
        thetas = {r.theta_estimate for r in results}
        assert len(thetas) == 1  # session-level estimate
        theta = thetas.pop()
        assert theta is not None and theta > 0.0  # all-pass session
        assert all(r.se_theta is not None and r.se_theta > 0 for r in results)

    def test_unknown_item_yields_error_response(self):
        scorer = PRERSScorer()
        session = TestSessionInput(
            agent_id="agent-c",
            responses=[
                ItemResponse(item_id="NOPE_99", raw_response={}),
                ItemResponse(
                    item_id=get_item_bank()[0].id,
                    raw_response=_passing_response(get_item_bank()[0]),
                ),
            ],
        )
        results = scorer.score_test_session(session)
        assert len(results) == 2
        errored = [r for r in results if r.error is not None]
        assert len(errored) == 1
        assert errored[0].item_id == "NOPE_99"
        assert errored[0].score == 0.0

    def test_dict_form_session_accepted(self):
        scorer = PRERSScorer()
        item = get_item_bank()[0]
        session = {
            "agent_id": "agent-d",
            "responses": [
                {"item_id": item.id, "response": _passing_response(item), "latency_ms": 5.0}
            ],
        }
        results = scorer.score_test_session(session)
        assert len(results) == 1
        assert results[0].agent_id == "agent-d"
        assert results[0].score == pytest.approx(1.0)

    def test_empty_session_returns_empty_list(self):
        scorer = PRERSScorer()
        assert scorer.score_test_session(TestSessionInput(agent_id="e", responses=[])) == []


class TestScoringMethodology:
    """Graded scores feed IRT; classical score stays in [0, 1]."""

    def test_scores_bounded(self):
        scorer = PRERSScorer()
        for item in get_item_bank():
            for response in (_passing_response(item), _failing_response(item), None, "junk", 3.14):
                result = scorer.score_response(item, response)
                assert 0.0 <= result.score <= 1.0
                assert result.passed == (result.score >= 0.5)

    def test_irt_probability_formula_matches_manual(self):
        theta, a, b, c = 0.7, 1.3, -0.4, 0.12
        expected = c + (1 - c) / (1 + math.exp(-a * (theta - b)))
        assert irt_probability(theta, a, b, c, model="3PL") == pytest.approx(expected)


def _synthetic_item(response_type: str, scoring_key: dict, **kwargs) -> PRERSItem:
    return PRERSItem(
        id="SYN_01",
        dimension=PRERDimension.OBJECTNESS,
        item_type=kwargs.pop("item_type", TestItemType.BEHAVIORAL),
        prompt="synthetic",
        expected_response_type=response_type,
        scoring_key=scoring_key,
        **kwargs,
    )


class TestScoringBranches:
    """Coverage of scoring branches not exercised by the committed bank."""

    def test_one_pl_model_ignores_a_and_c(self):
        p = irt_probability(theta=1.0, a=3.0, b=0.0, c=0.5, model="1PL")
        expected = 1.0 / (1.0 + math.exp(-1.0))
        assert p == pytest.approx(expected)

    def test_ordinal_item_constraints(self):
        scorer = PRERSScorer()
        item = _synthetic_item("ordinal", {"min": 2, "max": 4})
        assert scorer.score_response(item, 3).score == pytest.approx(1.0)
        assert scorer.score_response(item, 1).score == pytest.approx(0.0)
        assert scorer.score_response(item, 9).score == pytest.approx(0.0)
        assert scorer.score_response(item, "mid").score == pytest.approx(0.0)
        assert scorer.score_response(item, True).score == pytest.approx(0.0)

    def test_ordinal_field_constraints(self):
        scorer = PRERSScorer()
        item = _synthetic_item("ordinal", {"min_level": 2, "max_level": 5})
        assert scorer.score_response(item, 4).score == pytest.approx(1.0)
        assert scorer.score_response(item, 6).score == pytest.approx(0.0)

    def test_scalar_response_single_range_constraint(self):
        scorer = PRERSScorer()
        item = next(i for i in get_item_bank() if i.expected_response_type == "numeric"
                    and "target_range" in i.scoring_key)
        lo, hi = item.scoring_key["target_range"]
        assert scorer.score_response(item, (lo + hi) / 2).score == pytest.approx(1.0)
        assert scorer.score_response(item, hi + 1.0).score == pytest.approx(0.0)

    def test_scalar_response_multiple_prefixed_constraints_needs_dict(self):
        scorer = PRERSScorer()
        item = next(i for i in get_item_bank()
                    if sum(k.startswith(("min_", "max_")) for k in i.scoring_key) >= 2)
        assert scorer.score_response(item, 0.5).score == pytest.approx(0.0)

    def test_bare_min_max_scalar_constraints(self):
        scorer = PRERSScorer()
        item = _synthetic_item("numeric", {"min": 2, "max": 8})
        assert scorer.score_response(item, 5).score == pytest.approx(1.0)
        assert scorer.score_response(item, 1).score == pytest.approx(0.0)
        assert scorer.score_response(item, 9).score == pytest.approx(0.0)

    def test_empty_scoring_key_scalar_scores_zero(self):
        scorer = PRERSScorer()
        item = _synthetic_item("numeric", {})
        assert scorer.score_response(item, 3.0).score == pytest.approx(0.0)
        assert scorer.score_response(item, {"x": 1}).score == pytest.approx(0.0)

    def test_boolean_expected_constraint(self):
        scorer = PRERSScorer()
        item = _synthetic_item("boolean", {"expected": True})
        assert scorer.score_response(item, True).score == pytest.approx(1.0)
        assert scorer.score_response(item, False).score == pytest.approx(0.0)

    def test_categorical_expected_and_valid_options(self):
        scorer = PRERSScorer()
        expected_item = _synthetic_item("categorical", {"expected": "alpha"})
        assert scorer.score_response(expected_item, "alpha").score == pytest.approx(1.0)
        assert scorer.score_response(expected_item, "beta").score == pytest.approx(0.0)
        options_item = _synthetic_item("categorical", {"valid_options": ["alpha", "beta"]})
        assert scorer.score_response(options_item, "beta").score == pytest.approx(1.0)
        assert scorer.score_response(options_item, "gamma").score == pytest.approx(0.0)

    def test_scorer_exception_becomes_error_response(self):
        registry = ScoringRegistry()

        def raising_scorer(item, response):
            msg = "boom"
            raise RuntimeError(msg)

        register_scorer("PRER-1", raising_scorer, registry)
        scorer = PRERSScorer(registry=registry)
        item = get_items_by_dimension(PRERDimension.OBJECTNESS)[0]
        result = scorer.score_response(item, {"objects": 5})
        assert result.score == 0.0
        assert result.error is not None and "boom" in result.error

    def test_dict_session_with_item_response_objects(self):
        scorer = PRERSScorer()
        item = get_item_bank()[0]
        session = {
            "agent_id": "agent-f",
            "responses": [ItemResponse(item_id=item.id, raw_response=_passing_response(item))],
        }
        results = scorer.score_test_session(session)
        assert len(results) == 1
        assert results[0].score == pytest.approx(1.0)

    def test_quadrature_rejects_tiny_grids(self):
        items = get_item_bank()[:3]
        with pytest.raises(ValueError, match="quadrature"):
            estimate_theta_eap(items, [1.0, 0.0, 1.0], n_points=2)
        with pytest.raises(ValueError, match="quadrature"):
            estimate_theta_map(items, [1.0, 0.0, 1.0], n_points=2)

    def test_registry_register_rejects_unknown_dimension(self):
        registry = ScoringRegistry()
        with pytest.raises(ValueError):
            registry.register("PRER-99", lambda item, response: (1.0, True))


# =============================================================================
# 6.13.8 — guard & registry paths (Week 6.5 extension)
# =============================================================================


class TestScoringGuardPaths:
    def test_ordinal_min_constraint_violation_scores_zero(self):
        from prers_service.scoring import _score_ordinal

        # Below the min_ bound → hard zero; satisfying it → full credit.
        assert _score_ordinal(2, {"min_level": 3}) == 0.0
        assert _score_ordinal(3, {"min_level": 3}) == 1.0

    def test_load_scorers_rejects_unloadable_module(self, tmp_path):
        from prers_service.scoring import load_scorers

        bogus = tmp_path / "scorers.xyz"  # unknown extension → no loader
        bogus.write_text("def register(registry): pass\n", encoding="utf-8")
        with pytest.raises(ImportError, match="cannot load scoring module"):
            load_scorers(bogus)

    def test_load_scorers_copies_from_registry_source(self):
        from prers_service.scoring import load_scorers

        def fn(item, response):
            return (1.0, True)

        source = ScoringRegistry()
        source.register("PRER-1", fn)
        target = ScoringRegistry()
        result = load_scorers(source, target)
        assert result is target
        assert target.get("PRER-1") is fn

    def test_theta_map_empty_input_returns_the_prior(self):
        assert estimate_theta_map([], []) == (0.0, 1.0)
        assert estimate_theta_map([], [], prior_mean=-0.5, prior_sd=2.0) == (-0.5, 2.0)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

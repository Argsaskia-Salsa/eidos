"""5.6.4 — ValidityAnalyzer: convergent, discriminant, nomological, criterion."""

from __future__ import annotations

import numpy as np
import pytest
from eidos_shared.types import PRERS_DIMENSIONS

from autonomy_core.psychometric import PRERSItemResponse, PRERSTestRecord, ValidityAnalyzer


@pytest.fixture
def analyzer() -> ValidityAnalyzer:
    return ValidityAnalyzer()


def _records_with_scores(scores: list[list[float]], voice: str = "v") -> list[PRERSTestRecord]:
    """Records whose responses are exactly the given score rows."""
    records = []
    for row in scores:
        responses = [
            PRERSItemResponse(voice=voice, dimension=PRERS_DIMENSIONS[j], score=float(s))
            for j, s in enumerate(row)
        ]
        records.append(
            PRERSTestRecord(
                voice=voice, responses=responses, session_id=f"s{len(records)}"
            )
        )
    return records


class TestConvergentValidity:
    def test_structure_and_range(self, analyzer):
        # Statistical caveat (inherited from source): the external criterion
        # is a single scalar per dimension and the synthetic per-person
        # external variable adds only noise, so the correlation estimates
        # sampling variability rather than true convergent validity.
        # criterion_validity is the meaningful predictive route.
        # Here we verify structure, range, and determinism instead.
        rng = np.random.default_rng(0)
        rows = rng.uniform(0, 1, (15, 11)).tolist()
        records = _records_with_scores(rows)
        result = analyzer.convergent_validity(
            records, {PRERS_DIMENSIONS[0]: 0.8}, rng=np.random.default_rng(1)
        )
        assert len(result) == 11
        assert all(-1.0 <= v <= 1.0 for v in result.values())

    def test_missing_criterion_dimension_is_zero(self, analyzer):
        records = _records_with_scores([[0.5] * 11])
        result = analyzer.convergent_validity(records, {"PRER-42": 0.5})
        assert all(v == 0.0 for v in result.values())

    def test_empty_records_raises(self, analyzer):
        with pytest.raises(ValueError, match="No records"):
            analyzer.convergent_validity([], {"PRER-1": 0.5})

    def test_rng_reproducible(self, analyzer):
        rows = [[np.random.default_rng(5).uniform(0, 1) for _ in range(11)] for _ in range(10)]
        records = _records_with_scores(rows)
        criteria = {PRERS_DIMENSIONS[0]: 0.5}
        r1 = analyzer.convergent_validity(records, criteria, rng=np.random.default_rng(42))
        r2 = analyzer.convergent_validity(records, criteria, rng=np.random.default_rng(42))
        assert r1 == r2


class TestDiscriminantValidity:
    def test_orthogonal_construct_low_correlation(self, analyzer):
        rng = np.random.default_rng(2)
        rows = rng.uniform(0, 1, (20, 11)).tolist()
        records = _records_with_scores(rows)
        unrelated = rng.normal(0, 1, 20)
        result = analyzer.discriminant_validity(records, unrelated)
        assert all(abs(v) < 0.6 for v in result.values())

    def test_length_mismatch_raises(self, analyzer):
        records = _records_with_scores([[0.5] * 11, [0.4] * 11])
        with pytest.raises(ValueError, match="length"):
            analyzer.discriminant_validity(records, np.array([0.1, 0.2, 0.3]))

    def test_empty_records_raises(self, analyzer):
        with pytest.raises(ValueError, match="No records"):
            analyzer.discriminant_validity([], np.array([0.1]))


class TestNomologicalNetwork:
    def test_nested_structure(self, analyzer):
        rng = np.random.default_rng(3)
        records = _records_with_scores(rng.uniform(0, 1, (10, 11)).tolist())
        constructs = {
            "stress": rng.normal(0, 1, 10),
            "lucidity": rng.normal(0, 1, 10),
            "bad_length": np.array([0.1]),  # skipped
        }
        network = analyzer.nomological_network(records, constructs)
        assert len(network) == 11
        assert set(network[PRERS_DIMENSIONS[0]]) == {"stress", "lucidity"}

    def test_empty_records_raises(self, analyzer):
        with pytest.raises(ValueError, match="No records"):
            analyzer.nomological_network([], {"x": np.array([0.1])})


class TestCriterionValidity:
    def test_perfect_criterion_correlates_one(self, analyzer):
        # First dimension equals the criterion exactly
        criterion = np.array([0.1, 0.4, 0.6, 0.9])
        rows = [
            [c, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5] for c in criterion
        ]
        records = _records_with_scores(rows)
        result = analyzer.criterion_validity(records, criterion)
        assert result[PRERS_DIMENSIONS[0]] == pytest.approx(1.0)

    def test_length_mismatch_raises(self, analyzer):
        records = _records_with_scores([[0.5] * 11])
        with pytest.raises(ValueError, match="mismatch"):
            analyzer.criterion_validity(records, np.array([0.1, 0.2]))

    def test_empty_records_raises(self, analyzer):
        with pytest.raises(ValueError, match="No records"):
            analyzer.criterion_validity([], np.array([0.1]))


class TestAnalyzeValidity:
    def test_no_inputs_yields_empty_blocks(self, analyzer):
        records = _records_with_scores([[0.5] * 11])
        result = analyzer.analyze_validity(records)
        assert result.convergent_validity == {}
        assert result.discriminant_validity == {}
        assert result.nomological_correlations == {}
        assert result.criterion_correlations == {}

    def test_all_blocks_populated(self, analyzer):
        rng = np.random.default_rng(4)
        records = _records_with_scores(rng.uniform(0, 1, (10, 11)).tolist())
        result = analyzer.analyze_validity(
            records,
            external_criteria={PRERS_DIMENSIONS[0]: 0.5},
            unrelated_constructs={"unrelated": rng.normal(0, 1, 10)},
            nomological_constructs={"nom": rng.normal(0, 1, 10)},
            criterion_scores=rng.normal(0, 1, 10),
            rng=np.random.default_rng(9),
        )
        assert len(result.convergent_validity) == 11
        assert len(result.discriminant_validity) == 11
        assert len(result.nomological_correlations) == 11
        assert len(result.criterion_correlations) == 11

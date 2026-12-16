"""5.6.1 — dataclasses, canonical ordering, matrix builder."""

from __future__ import annotations

import json

import numpy as np
import pytest
from eidos_shared.types import PRERS_DIMENSIONS

from autonomy_core.psychometric import (
    DIFResult,
    FairnessResult,
    IRTResult,
    PRERSItemResponse,
    PRERSTestRecord,
    PsychometricReport,
    ReliabilityResult,
    ValidityResult,
    build_item_matrix,
)


class TestPRERSItemResponse:
    def test_valid_dimension_accepted(self):
        resp = PRERSItemResponse(voice="pixie", dimension="PRER-1", score=0.5)
        assert resp.dimension == "PRER-1"
        assert resp.timestamp == ""
        assert resp.context == {}

    def test_unknown_dimension_rejected(self):
        with pytest.raises(ValueError, match="Unknown PRERS dimension"):
            PRERSItemResponse(voice="pixie", dimension="PRER-99", score=0.5)

    def test_all_single_source_dimensions_valid(self):
        for dim in PRERS_DIMENSIONS:
            resp = PRERSItemResponse(voice="v", dimension=dim, score=0.1)
            assert resp.dimension == dim

    def test_score_not_range_validated_but_stored(self):
        resp = PRERSItemResponse(voice="v", dimension="PRER-2", score=1.5)
        assert resp.score == 1.5


class TestPRERSTestRecord:
    def test_record_holds_responses(self):
        rec = PRERSTestRecord(
            voice="pixie",
            responses=[PRERSItemResponse("pixie", "PRER-1", 0.4)],
            session_id="s1",
        )
        assert rec.voice == "pixie"
        assert len(rec.responses) == 1
        assert rec.session_id == "s1"

    def test_record_default_session_empty(self):
        rec = PRERSTestRecord(voice="v", responses=[])
        assert rec.session_id == ""


class TestResultDataclasses:
    def test_reliability_defaults(self):
        rel = ReliabilityResult(
            cronbach_alpha=0.8, mcdonald_omega=0.8, split_half=0.75
        )
        assert rel.test_retest is None
        assert rel.item_total_correlations == {}
        assert rel.n_items == 0

    def test_dif_result_fields(self):
        dif = DIFResult(
            item="PRER-1", dif_type="uniform", effect_size=0.5, p_value=0.01,
            is_significant=True,
        )
        assert dif.dif_type == "uniform"

    def test_fairness_defaults_dif_analysis_none(self):
        fair = FairnessResult(
            dif_results=[], impact_ratio=1.0, adverse_impact=False, pass_rate_by_group={}
        )
        assert fair.dif_analysis is None

    def test_validity_result_fields(self):
        val = ValidityResult(
            convergent_validity={}, discriminant_validity={},
            nomological_correlations={}, criterion_correlations={},
        )
        assert val.convergent_validity == {}


class TestBuildItemMatrix:
    def test_empty_records_raises(self):
        with pytest.raises(ValueError, match="No records"):
            build_item_matrix([])

    def test_canonical_order_not_lexicographic(self, make_records):
        # PRER-10/PRER-11 must follow PRER-9 (index order), not sort() order
        records = make_records(n_participants=3, n_items=11)
        _matrix, dims = build_item_matrix(records)
        assert dims == list(PRERS_DIMENSIONS)
        assert dims.index("PRER-9") < dims.index("PRER-10") < dims.index("PRER-11")

    def test_unknown_dimension_raises(self, make_records):
        records = make_records(n_participants=2, n_items=2)
        records[0].responses.append(
            PRERSItemResponse(voice="v", dimension="PRER-1", score=0.5)
        )
        with pytest.raises(ValueError):
            build_item_matrix(records, dimensions=["PRER-1", "PRER-42"])

    def test_ragged_records_fill_nan(self, make_records):
        records = make_records(n_participants=3, n_items=11)
        records[1].responses = records[1].responses[:-1]  # drop PRER-11
        matrix, dims = build_item_matrix(records)
        assert matrix.shape == (3, 11)
        assert np.isnan(matrix[1, dims.index("PRER-11")])
        assert not np.isnan(matrix[0, dims.index("PRER-11")])

    def test_explicit_dimensions_respected(self, make_records):
        records = make_records(n_participants=2, n_items=11)
        matrix, dims = build_item_matrix(records, dimensions=["PRER-3", "PRER-1"])
        assert dims == ["PRER-1", "PRER-3"]  # canonical order applied
        assert matrix.shape == (2, 2)

    def test_scores_placed_by_dimension_not_position(self, make_records):
        records = make_records(n_participants=1, n_items=11)
        records[0].responses.reverse()
        matrix, dims = build_item_matrix(records)
        assert matrix.shape == (1, 11)
        # values must land on the right columns regardless of input order
        for j, dim in enumerate(dims):
            expected = next(r.score for r in records[0].responses if r.dimension == dim)
            assert matrix[0, j] == expected


class TestPsychometricReportSerialization:
    def _report(self, irt: IRTResult | None = None) -> PsychometricReport:
        return PsychometricReport(
            reliability=ReliabilityResult(0.8, 0.81, 0.77, n_items=11, n_participants=10),
            irt=irt,
            validity=ValidityResult({}, {}, {}, {}),
            fairness=FairnessResult([], 1.0, False, {}),
            overall_score=0.7,
            recommendations=["ok"],
            timestamp="2026-12-16T00:00:00+00:00",
        )

    def test_to_dict_json_safe_without_irt(self):
        payload = self._report().to_dict()
        json.dumps(payload)
        assert payload["irt"] is None

    def test_to_dict_json_safe_with_irt(self):
        irt = IRTResult(
            model="2PL",
            item_parameters={"PRER-1": {"difficulty": 0.2, "discrimination": 1.1}},
            person_parameters={"person_0": 0.3},
            test_information={"theta_0.00": 1.0},
            fit_statistics={"PRER-1": {"infit_mnsq": 1.0, "outfit_mnsq": 1.0}},
        )
        payload = self._report(irt).to_dict()
        json.dumps(payload)
        assert payload["irt"]["model"] == "2PL"

    def test_to_dict_includes_standard_setting_and_dif_analysis(self):
        report = self._report()
        report.standard_setting = {"angoff_cut_score": 0.6}
        report.fairness.dif_analysis = {"mantel_haenszel": {}}
        payload = report.to_dict()
        assert payload["standard_setting"]["angoff_cut_score"] == 0.6
        assert payload["fairness"]["dif_analysis"] == {"mantel_haenszel": {}}

    def test_to_dict_fairness_dif_results_serialized(self):
        report = self._report()
        report.fairness.dif_results = [
            DIFResult("PRER-1", "uniform", 0.5, 0.01, True)
        ]
        payload = report.to_dict()
        assert payload["fairness"]["dif_results"][0]["item"] == "PRER-1"

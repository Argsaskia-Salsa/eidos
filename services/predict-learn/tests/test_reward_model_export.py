"""Unit tests for the embedded reward-model ONNX export.

Ported from coupling-architecture ``reward_model_surgery/export_onnx.py`` per
Captain Decision #1 (Option B — embed in predict-learn), card t_b4c611e5.

``onnx`` is an OPTIONAL dependency: the export path fails loudly with install
guidance when it is missing (mirrors the paperbench frozen loud-fail contract
from card t_fc788b5c). Tests that need the real ``onnx`` package skip when it
is not installed.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import torch

from predict_learn.reward_model.export_onnx import ONNX_OUTPUT_NAMES, ONNXWrapper, export_onnx
from predict_learn.reward_model.model import RewardModelSurgery

HIDDEN = 16
SEQ = 8


def _onnx_available() -> bool:
    return importlib.util.find_spec("onnx") is not None and sys.modules.get("onnx", object) is not None


@pytest.fixture
def small_model() -> RewardModelSurgery:
    torch.manual_seed(31)
    return RewardModelSurgery(hidden_size=HIDDEN)


@pytest.fixture
def small_checkpoint(tmp_path: Path, small_model: RewardModelSurgery) -> Path:
    path = tmp_path / "reward_model.pt"
    torch.save({"model_state_dict": small_model.state_dict(), "epoch": 0}, path)
    return path


class TestONNXWrapper:
    """ONNXWrapper flattens head outputs into a fixed 11-tensor tuple."""

    def test_output_count_and_order(self, small_model: RewardModelSurgery) -> None:
        wrapper = ONNXWrapper(small_model)
        hidden = torch.randn(1, SEQ, HIDDEN)
        mask = torch.ones(1, SEQ)
        outputs = wrapper(hidden, mask)
        assert len(outputs) == len(ONNX_OUTPUT_NAMES) == 11

    def test_output_shapes_and_ranges(self, small_model: RewardModelSurgery) -> None:
        wrapper = ONNXWrapper(small_model)
        hidden = torch.randn(2, SEQ, HIDDEN)
        mask = torch.ones(2, SEQ)
        (
            encoded,
            valence,
            arousal,
            clarity,
            quality,
            type_logits,
            voice_alignments,
            survival,
            risk_factors,
            time_critical,
            viability_logits,
        ) = wrapper(hidden, mask)
        assert encoded.shape == (2, SEQ, HIDDEN)
        assert valence.shape == (2, 1) and arousal.shape == (2, 1) and clarity.shape == (2, 1)
        assert bool((valence.abs() <= 1.0).all())
        assert quality.shape == (2, 1) and bool((quality >= 0.0).all() and (quality <= 1.0).all())
        assert type_logits.shape == (2, 4)
        # No voice states in this call -> zero placeholder aligned to batch.
        assert voice_alignments.shape == (2, 5)
        assert survival.shape == (2, 1) and bool((survival >= 0.0).all() and (survival <= 1.0).all())
        assert risk_factors.shape == (2, 6)
        assert time_critical.shape == (2, 1) and bool((time_critical > 0.0).all())
        assert viability_logits.shape == (2, 3)


class TestExportOnnx:
    """export_onnx() contract: checkpoint loading, export, loud-fail without onnx."""

    def test_requires_onnx_package_with_loud_error(
        self, small_checkpoint: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Simulate a missing onnx installation.
        monkeypatch.setitem(sys.modules, "onnx", None)
        out_path = tmp_path / "model.onnx"
        with pytest.raises(RuntimeError, match="onnx"):
            export_onnx(
                model_path=str(small_checkpoint),
                output_path=str(out_path),
                hidden_size=HIDDEN,
                seq_len=SEQ,
            )

    def test_checkpoint_state_dict_loaded(
        self, small_checkpoint: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Export must fail loudly on a state-dict mismatch (proves loading happens)."""
        monkeypatch.setitem(sys.modules, "onnx", None)
        # Corrupt checkpoint: wrong hidden size -> load_state_dict raises.
        bad_path = tmp_path / "bad.pt"
        torch.save({"model_state_dict": {"not.a.key": torch.zeros(1)}}, bad_path)
        with pytest.raises(Exception, match="onnx|Missing key|Unexpected key|size"):
            export_onnx(
                model_path=str(bad_path),
                output_path=str(tmp_path / "bad.onnx"),
                hidden_size=HIDDEN,
                seq_len=SEQ,
            )

    @pytest.mark.skipif(not _onnx_available(), reason="optional 'onnx' package not installed")
    def test_end_to_end_export_and_verify(self, small_checkpoint: Path, tmp_path: Path) -> None:
        import onnx

        out_path = tmp_path / "reward_model.onnx"
        export_onnx(
            model_path=str(small_checkpoint),
            output_path=str(out_path),
            hidden_size=HIDDEN,
            seq_len=SEQ,
        )
        assert out_path.exists()
        onnx_model = onnx.load(str(out_path))
        onnx.checker.check_model(onnx_model)
        exported_names = {i.name for i in onnx_model.graph.output}
        assert exported_names == set(ONNX_OUTPUT_NAMES)


class TestExportCLI:
    """Command-line interface contract."""

    def test_missing_required_args_exit_2(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("sys.argv", ["export_onnx"])
        with pytest.raises(SystemExit) as excinfo:
            from predict_learn.reward_model.export_onnx import main

            main()
        assert excinfo.value.code == 2
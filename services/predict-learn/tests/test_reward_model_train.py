"""Unit tests for the embedded reward-model training pipeline and CLI.

Ported from coupling-architecture ``reward_model_surgery/train.py`` per
Captain Decision #1 (Option B — embed in predict-learn), card t_b4c611e5.
Offline training/evaluation only — no tick-loop wiring.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import torch
from torch.utils.data import DataLoader

from predict_learn.reward_model.model import RewardModelSurgery, SyntheticDataset
from predict_learn.reward_model.train import evaluate, main, train_epoch

HIDDEN = 16
BATCH = 8


@pytest.fixture
def dataset() -> SyntheticDataset:
    torch.manual_seed(21)
    return SyntheticDataset(size=32, hidden_size=HIDDEN, seq_len=SEQ_LEN)


SEQ_LEN = 8


class TestSyntheticDataset:
    """SyntheticDataset: random hidden states + synthetic multi-head targets."""

    def test_len(self) -> None:
        ds = SyntheticDataset(size=17, hidden_size=HIDDEN, seq_len=SEQ_LEN)
        assert len(ds) == 17

    def test_item_structure(self) -> None:
        ds = SyntheticDataset(size=4, hidden_size=HIDDEN, seq_len=SEQ_LEN)
        hidden, mask, targets = ds[0]
        assert hidden.shape == (SEQ_LEN, HIDDEN)
        assert mask.shape == (SEQ_LEN,)
        assert bool((mask == 1.0).all())
        # Subjectivity targets
        assert targets["valence"].shape == (1,)
        assert -1.0 <= float(targets["valence"]) <= 1.0
        assert 0.0 <= float(targets["arousal"]) <= 1.0
        assert 0.0 <= float(targets["clarity"]) <= 1.0
        # Conflict-navigation targets
        assert targets["synthesis_quality"].shape == (1,)
        assert targets["synthesis_type"].shape == ()  # 0-dim scalar -> batches to [B]
        assert int(targets["synthesis_type"]) in range(4)
        assert targets["voice_alignments"].shape == (5,)
        # Viability targets
        assert targets["survival_probability"].shape == (1,)
        assert targets["risk_factors"].shape == (6,)
        assert 0.0 <= float(targets["time_to_critical_hours"]) <= 168.0
        assert targets["viability_class"].shape == ()  # 0-dim scalar -> batches to [B]
        assert int(targets["viability_class"]) in range(3)

    def test_dataloader_batching(self, dataset: SyntheticDataset) -> None:
        loader = DataLoader(dataset, batch_size=BATCH, shuffle=False)
        hidden, mask, targets = next(iter(loader))
        assert hidden.shape == (BATCH, SEQ_LEN, HIDDEN)
        assert mask.shape == (BATCH, SEQ_LEN)
        assert targets["valence"].shape == (BATCH, 1)
        assert targets["risk_factors"].shape == (BATCH, 6)


class TestRewardModelSurgery:
    """RewardModelSurgery: base encoder + three surgery heads + multi-task loss."""

    @pytest.fixture
    def model(self) -> RewardModelSurgery:
        torch.manual_seed(22)
        return RewardModelSurgery(hidden_size=HIDDEN)

    def test_forward_output_keys_and_shapes(self, model: RewardModelSurgery) -> None:
        hidden = torch.randn(2, SEQ_LEN, HIDDEN)
        mask = torch.ones(2, SEQ_LEN)
        out = model(hidden, mask)
        assert set(out.keys()) == {"encoded", "subjectivity", "conflict", "viability"}
        assert out["encoded"].shape == (2, SEQ_LEN, HIDDEN)
        assert set(out["subjectivity"].keys()) == {"valence", "arousal", "clarity"}
        assert set(out["conflict"].keys()) >= {"synthesis_quality", "synthesis_type_logits"}
        assert set(out["viability"].keys()) >= {"survival_probability", "risk_factors"}

    def test_compute_loss_returns_components(self, model: RewardModelSurgery) -> None:
        ds = SyntheticDataset(size=2, hidden_size=HIDDEN, seq_len=SEQ_LEN)
        _, _, single_targets = ds[0]
        targets = batch_targets(single_targets, 2)
        hidden = torch.randn(2, SEQ_LEN, HIDDEN)
        mask = torch.ones(2, SEQ_LEN)
        out = model(hidden, mask)
        loss, components = model.compute_loss(out, targets)
        assert loss.ndim == 0
        assert torch.isfinite(loss)
        assert set(components.keys()) == {"base_loss", "subj_loss", "conflict_loss", "viability_loss", "total_loss"}

    def test_backward_updates_parameters(self, model: RewardModelSurgery) -> None:
        before = [p.detach().clone() for p in model.parameters()]
        ds = SyntheticDataset(size=16, hidden_size=HIDDEN, seq_len=SEQ_LEN)
        loader = DataLoader(ds, batch_size=4, shuffle=False)
        optimizer = torch.optim.AdamW(model.parameters(), lr=1e-2)
        train_epoch(model, loader, optimizer, torch.device("cpu"), epoch=1)
        changed = any(not torch.equal(b, p) for b, p in zip(before, model.parameters()))
        assert changed

    def test_v2_subjectivity_option(self) -> None:
        torch.manual_seed(23)
        model = RewardModelSurgery(hidden_size=HIDDEN, use_v2_subjectivity=True)
        from predict_learn.reward_model.heads import SubjectivityHeadV2

        assert isinstance(model.subjectivity_head, SubjectivityHeadV2)


def batch_targets(targets: dict, batch: int) -> dict:
    """Replicate a single-item target dict into a batched one."""
    out = {}
    for key, value in targets.items():
        if key == "voice_alignments":
            out[key] = value.unsqueeze(0).repeat(batch, 1)
        elif key in ("synthesis_type", "viability_class"):
            out[key] = value.unsqueeze(0).repeat(batch)
        else:
            out[key] = value.unsqueeze(0).repeat(batch, 1)
    return out


class TestTrainEpochAndEvaluate:
    """train_epoch / evaluate aggregation over a DataLoader."""

    @pytest.fixture
    def setup(self):
        torch.manual_seed(24)
        model = RewardModelSurgery(hidden_size=HIDDEN)
        ds = SyntheticDataset(size=24, hidden_size=HIDDEN, seq_len=SEQ_LEN)
        loader = DataLoader(ds, batch_size=8, shuffle=False)
        optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
        return model, loader, optimizer

    def test_train_epoch_metric_keys(self, setup) -> None:
        model, loader, optimizer = setup
        metrics = train_epoch(model, loader, optimizer, torch.device("cpu"), epoch=1)
        assert set(metrics.keys()) == {"base_loss", "subj_loss", "conflict_loss", "viability_loss", "total_loss"}
        assert all(torch.isfinite(torch.tensor(v)) for v in metrics.values())

    def test_evaluate_metric_keys(self, setup) -> None:
        model, loader, _ = setup
        metrics = evaluate(model, loader, torch.device("cpu"))
        assert set(metrics.keys()) == {"base_loss", "subj_loss", "conflict_loss", "viability_loss", "total_loss"}

    def test_training_reduces_loss(self, setup) -> None:
        """On synthetic data, a few epochs must reduce the average loss."""
        model, loader, optimizer = setup
        first = train_epoch(model, loader, optimizer, torch.device("cpu"), epoch=1)["total_loss"]
        for epoch in range(2, 6):
            last = train_epoch(model, loader, optimizer, torch.device("cpu"), epoch=epoch)["total_loss"]
        assert last < first


class TestTrainCLI:
    """main() argument parsing, training run, checkpointing, eval-only mode."""

    def test_train_run_saves_checkpoint(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        out_dir = tmp_path / "ckpt"
        monkeypatch.setattr(
            "sys.argv",
            [
                "train",
                "--epochs", "1",
                "--batch-size", "8",
                "--lr", "0.001",
                "--hidden-size", str(HIDDEN),
                "--dataset-size", "24",
                "--output-dir", str(out_dir),
            ],
        )
        main()
        checkpoints = list(out_dir.glob("checkpoint_epoch_*.pt"))
        assert len(checkpoints) == 1
        # Checkpoint loads back into a fresh model.
        ckpt = torch.load(checkpoints[0], map_location="cpu", weights_only=False)
        assert "model_state_dict" in ckpt
        assert "val_metrics" in ckpt
        model = RewardModelSurgery(hidden_size=HIDDEN)
        model.load_state_dict(ckpt["model_state_dict"])

    def test_eval_only_mode(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        out_dir = tmp_path / "ckpt_eval"
        monkeypatch.setattr(
            "sys.argv",
            [
                "train",
                "--hidden-size", str(HIDDEN),
                "--dataset-size", "16",
                "--output-dir", str(out_dir),
                "--eval-only",
            ],
        )
        main()  # must not raise; writes no checkpoints
        assert not list(out_dir.glob("checkpoint_epoch_*.pt"))
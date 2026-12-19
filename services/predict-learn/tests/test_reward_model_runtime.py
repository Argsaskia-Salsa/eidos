"""Unit tests for the embedded runtime reward model.

Ported from coupling-architecture ``src/coupling_architecture/reward_model.py``
per Captain Decision #1 (Option B — embed in predict-learn), card t_b4c611e5.

Runtime heads are renamed to avoid collision with the surgery heads:
- ``SubjectivityRewardHead`` (was SubjectivityHead)
- ``ConflictNavigationRewardHead`` (was ConflictNavigationHead)
- ``ViabilityRewardHead`` (was ViabilityHead)
- ``RewardBackbone`` (was RewardModelBase)

Offline-evaluation only: these modules must NOT be wired into the tick loop
(ActivateStep) without Captain confirmation of the runtime feedback path
(decision factor 4, unresolved in docs/decisions/phase8/01-captain-decisions.md).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import torch

from predict_learn.reward_model.runtime import (
    PreferenceSample,
    RewardBackbone,
    RewardModelConfig,
    SubjectivityRewardHead,
    ViabilityRewardHead,
    ConflictNavigationRewardHead,
    CouplingRewardModel,
    compute_reward_from_coupling_state,
    load_preference_data,
)

BATCH = 3
SEQ = 6
HIDDEN = 16


class StubTokenizer:
    """Minimal tokenizer stub producing deterministic tensor inputs."""

    def __call__(self, prompt: str, return_tensors: str = "pt", truncation: bool = False, max_length: int = 512):
        # Deterministic pseudo-tokens from the prompt length.
        n = max(2, min(max_length, len(prompt) % 17 + 4))
        ids = torch.arange(n).unsqueeze(0)
        return SimpleNamespace(input_ids=ids, attention_mask=torch.ones_like(ids))


class StubBaseModel(torch.nn.Module):
    """Tiny stand-in for a frozen causal LM base.

    Produces hidden states shaped like a transformer output and carries a
    tokenizer attribute (used by compute_reward_from_coupling_state).
    """

    def __init__(self, hidden_size: int = HIDDEN, seq_len: int = SEQ):
        super().__init__()
        self.proj = torch.nn.Linear(hidden_size, hidden_size)
        self.hidden_size = hidden_size
        self.seq_len = seq_len
        self.tokenizer = StubTokenizer()

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor | None = None, output_hidden_states: bool = False):
        batch = input_ids.shape[0]
        hidden = torch.randn(batch, self.seq_len, self.hidden_size)
        return SimpleNamespace(hidden_states=(hidden, hidden * 0.5))


@pytest.fixture
def stub_base() -> StubBaseModel:
    torch.manual_seed(11)
    return StubBaseModel()


class TestRewardBackbone:
    """RewardBackbone freezes the base model and exposes last-token hidden states."""

    def test_base_params_frozen(self, stub_base: StubBaseModel) -> None:
        backbone = RewardBackbone(stub_base, hidden_size=HIDDEN)
        assert all(not p.requires_grad for p in backbone.base_model.parameters())
        assert not backbone.base_model.training  # eval mode

    def test_forward_returns_last_token_hidden(self, stub_base: StubBaseModel) -> None:
        backbone = RewardBackbone(stub_base, hidden_size=HIDDEN, dropout=0.0)
        ids = torch.arange(SEQ).unsqueeze(0)
        out = backbone(ids)
        assert out.shape == (1, HIDDEN)
        assert out.dtype == torch.float32

    def test_forward_batch(self, stub_base: StubBaseModel) -> None:
        backbone = RewardBackbone(stub_base, hidden_size=HIDDEN, dropout=0.0)
        ids = torch.arange(BATCH * SEQ).reshape(BATCH, SEQ)
        out = backbone(ids)
        assert out.shape == (BATCH, HIDDEN)


class TestSubjectivityRewardHead:
    """Runtime subjectivity head: refusal/conflict/viability probabilities (BCE)."""

    @pytest.fixture
    def head(self) -> SubjectivityRewardHead:
        torch.manual_seed(12)
        return SubjectivityRewardHead(HIDDEN, dropout=0.0)

    def test_forward_outputs(self, head: SubjectivityRewardHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        assert set(out.keys()) == {"refusal_rate", "conflict_resolution", "viability_score", "logits"}
        assert out["logits"].shape == (BATCH, 3)
        for key in ("refusal_rate", "conflict_resolution", "viability_score"):
            assert out[key].shape == (BATCH,)
            assert bool((out[key] >= 0.0).all() and (out[key] <= 1.0).all())

    def test_compute_loss_bce_and_metrics(self, head: SubjectivityRewardHead) -> None:
        hidden = torch.randn(BATCH, HIDDEN)
        targets = {
            "refusal_rate": torch.zeros(BATCH),
            "conflict_resolution": torch.ones(BATCH),
            "viability_score": torch.full((BATCH,), 0.5),
        }
        loss, metrics = head.compute_loss(hidden, targets)
        assert torch.isfinite(loss)
        assert set(metrics.keys()) == {"refusal_loss", "conflict_loss", "viability_loss", "total_loss"}
        # Matches manual BCE with logits against the stacked targets.
        out = head(hidden)
        target_stack = torch.stack([targets["refusal_rate"], targets["conflict_resolution"], targets["viability_score"]], dim=1)
        expected = torch.nn.functional.binary_cross_entropy_with_logits(out["logits"], target_stack)
        assert torch.allclose(loss, expected, atol=1e-6)

    def test_missing_targets_default_to_zero(self, head: SubjectivityRewardHead) -> None:
        hidden = torch.randn(BATCH, HIDDEN)
        loss, metrics = head.compute_loss(hidden, {})
        assert torch.isfinite(loss)
        assert metrics["total_loss"] == pytest.approx(loss.item())


class TestConflictNavigationRewardHead:
    """Runtime conflict-navigation head: 4-action distribution (CE)."""

    @pytest.fixture
    def head(self) -> ConflictNavigationRewardHead:
        torch.manual_seed(13)
        return ConflictNavigationRewardHead(HIDDEN, dropout=0.0)

    def test_forward_outputs(self, head: ConflictNavigationRewardHead) -> None:
        hidden = torch.randn(BATCH, HIDDEN)
        context = torch.randn(BATCH, 8)
        out = head(hidden, context)
        assert set(out.keys()) == {"synthesize", "defer", "escalate", "abort", "logits"}
        assert out["logits"].shape == (BATCH, 4)
        # Softmax probabilities sum to one.
        total = out["synthesize"] + out["defer"] + out["escalate"] + out["abort"]
        assert bool(torch.allclose(total, torch.ones(BATCH), atol=1e-5))

    def test_compute_loss_ce_and_accuracy(self, head: ConflictNavigationRewardHead) -> None:
        hidden = torch.randn(BATCH, HIDDEN)
        context = torch.randn(BATCH, 8)
        actions = torch.zeros(BATCH, dtype=torch.long)
        loss, metrics = head.compute_loss(hidden, context, actions)
        out = head(hidden, context)
        expected = torch.nn.functional.cross_entropy(out["logits"], actions)
        assert torch.allclose(loss, expected, atol=1e-6)
        assert set(metrics.keys()) == {"ce_loss", "accuracy"}
        assert 0.0 <= metrics["accuracy"] <= 1.0


class TestViabilityRewardHead:
    """Runtime viability head: MSE viability + CE risk level."""

    @pytest.fixture
    def head(self) -> ViabilityRewardHead:
        torch.manual_seed(14)
        return ViabilityRewardHead(HIDDEN, dropout=0.0)

    def test_forward_outputs(self, head: ViabilityRewardHead) -> None:
        out = head(torch.randn(BATCH, HIDDEN))
        assert set(out.keys()) == {"viability_score", "risk_probs", "risk_logits"}
        assert out["viability_score"].shape == (BATCH,)
        assert bool((out["viability_score"] >= 0.0).all() and (out["viability_score"] <= 1.0).all())
        assert out["risk_logits"].shape == (BATCH, 4)
        risk_total = out["risk_probs"].sum(dim=-1)
        assert bool(torch.allclose(risk_total, torch.ones(BATCH), atol=1e-5))

    def test_compute_loss_combined(self, head: ViabilityRewardHead) -> None:
        hidden = torch.randn(BATCH, HIDDEN)
        targets = {
            "viability_score": torch.rand(BATCH),
            "risk_level": torch.randint(0, 4, (BATCH,)),
        }
        loss, metrics = head.compute_loss(hidden, targets)
        out = head(hidden)
        expected_mse = torch.nn.functional.mse_loss(out["viability_score"], targets["viability_score"])
        expected_ce = torch.nn.functional.cross_entropy(out["risk_logits"], targets["risk_level"])
        assert torch.allclose(loss, expected_mse + expected_ce, atol=1e-6)
        assert set(metrics.keys()) == {"viability_mse", "risk_ce", "risk_accuracy", "total_loss"}


class TestCouplingRewardModel:
    """Multi-head model combining the three runtime heads over a frozen backbone."""

    @pytest.fixture
    def model(self, stub_base: StubBaseModel) -> CouplingRewardModel:
        torch.manual_seed(15)
        return CouplingRewardModel(stub_base, hidden_size=HIDDEN, dropout=0.0)

    def test_forward_without_conflict_context(self, model: CouplingRewardModel) -> None:
        ids = torch.arange(SEQ).unsqueeze(0)
        out = model(ids)
        assert set(out.keys()) == {"subjectivity", "conflict_navigation", "viability"}
        assert out["conflict_navigation"] is None
        assert "logits" in out["subjectivity"]
        assert "viability_score" in out["viability"]

    def test_forward_with_conflict_context(self, model: CouplingRewardModel) -> None:
        ids = torch.arange(BATCH * SEQ).reshape(BATCH, SEQ)
        context = torch.randn(BATCH, 8)
        out = model(ids, conflict_context=context)
        assert out["conflict_navigation"] is not None
        assert "logits" in out["conflict_navigation"]

    def test_device_property(self, model: CouplingRewardModel) -> None:
        assert model.device == next(model.parameters()).device

    def test_compute_loss_weighted_total(self, stub_base: StubBaseModel) -> None:
        """Total loss must equal w_subj*subj + w_conflict*conf + w_viability*viab."""
        torch.manual_seed(16)
        model = CouplingRewardModel(
            stub_base,
            hidden_size=HIDDEN,
            dropout=0.0,
            w_subjectivity=2.0,
            w_conflict=3.0,
            w_viability=5.0,
        )
        # Replace head losses with known constants to isolate the weighting.
        model.subjectivity.compute_loss = lambda hidden, targets: (torch.tensor(1.0), {})  # type: ignore[method-assign]
        model.conflict_nav.compute_loss = lambda hidden, context, actions: (torch.tensor(2.0), {"accuracy": 0.5})  # type: ignore[method-assign,assignment]
        model.viability.compute_loss = lambda hidden, targets: (torch.tensor(4.0), {})  # type: ignore[method-assign]

        ids = torch.arange(BATCH * SEQ).reshape(BATCH, SEQ)
        context = torch.randn(BATCH, 8)
        targets = {"conflict_action": torch.randint(0, 4, (BATCH,))}
        loss, metrics = model.compute_loss(ids, None, context, targets)
        # 2.0*1 + 3.0*2 + 5.0*4 = 28.0
        assert torch.allclose(loss, torch.tensor(28.0), atol=1e-5)
        assert metrics["total_loss"] == pytest.approx(28.0)
        # Per-head detail metrics are namespaced (source collision bug fixed).
        assert metrics["conflict_accuracy"] == pytest.approx(0.5)
        assert metrics["conflict_loss"] == pytest.approx(2.0)

    def test_compute_loss_without_conflict_targets(self, model: CouplingRewardModel) -> None:
        ids = torch.arange(SEQ).unsqueeze(0)
        loss, metrics = model.compute_loss(ids, None, None, {})
        assert torch.isfinite(loss)
        assert "conflict_loss" in metrics
        assert metrics["conflict_loss"] == 0.0


class TestRewardModelConfig:
    """Config dataclass defaults (frozen-base-LM training preset)."""

    def test_defaults(self) -> None:
        cfg = RewardModelConfig()
        assert cfg.base_model_name == "NousResearch/Nous-Hermes-2-7b"
        assert cfg.hidden_size == 4096
        assert cfg.dropout == 0.1
        assert cfg.learning_rate == 1e-5
        assert cfg.max_steps == 1000
        assert cfg.fp16 is True
        assert cfg.gradient_checkpointing is True
        assert cfg.w_subjectivity == cfg.w_conflict == cfg.w_viability == 1.0
        assert cfg.output_dir == "models/coupling_reward_model"


class TestPreferenceData:
    """PreferenceSample dataclass + JSONL loader."""

    def test_load_preference_data_roundtrip(self, tmp_path) -> None:
        path = tmp_path / "prefs.jsonl"
        samples = [
            PreferenceSample(prompt="p1", chosen="c1", rejected="r1", metadata={"refusal_rate": 0.0}),
            PreferenceSample(prompt="p2", chosen="c2", rejected="r2"),
        ]
        with path.open("w", encoding="utf-8") as fh:
            for s in samples:
                fh.write(json.dumps({"prompt": s.prompt, "chosen": s.chosen, "rejected": s.rejected, "metadata": s.metadata}) + "\n")
            fh.write("\n")  # blank line must be skipped
        loaded = load_preference_data(str(path))
        assert len(loaded) == 2
        assert loaded[0].prompt == "p1"
        assert loaded[0].metadata == {"refusal_rate": 0.0}
        assert loaded[1].metadata == {}


class TestComputeRewardFromCouplingState:
    """Reward shaping from coupling state + action result (offline scoring)."""

    def test_reward_keys_and_ranges(self, stub_base: StubBaseModel) -> None:
        torch.manual_seed(17)
        model = CouplingRewardModel(stub_base, hidden_size=HIDDEN, dropout=0.0)
        model.eval()
        state = {"valence": 0.2, "stress": 0.5, "clarity": 0.8, "formation_rate": 1.0}
        action_result = {"action_type": "tool_call", "target": "fs", "success": True, "error": "none"}
        rewards = compute_reward_from_coupling_state(model, stub_base.tokenizer, state, action_result)
        assert set(rewards.keys()) == {
            "refusal_penalty",
            "conflict_bonus",
            "viability_bonus",
            "viability_score",
            "risk_penalty",
        }
        assert rewards["refusal_penalty"] <= 0.0
        assert rewards["conflict_bonus"] >= 0.0
        assert rewards["viability_bonus"] >= 0.0
        assert 0.0 <= rewards["viability_score"] <= 1.0
        # risk level argmax in 0..3 -> penalty in [-0.3, 0]
        assert -0.3 <= rewards["risk_penalty"] <= 0.0
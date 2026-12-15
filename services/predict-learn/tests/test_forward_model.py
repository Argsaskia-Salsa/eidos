"""Unit tests for ForwardModel."""

import tempfile
from pathlib import Path

import numpy as np
import pytest

from predict_learn.config import PredictLearnConfig
from predict_learn.forward_model import (
    ForwardModel,
    LinearForwardModel,
    PrecisionWeighting,
    build_forward_model,
    load_surface_spec,
)
from predict_learn.surfaces import SurfaceEncoder, SurfaceSpec

REPO_ROOT = Path(__file__).resolve().parents[3]
SURFACES_YAML = REPO_ROOT / "services" / "autonomy-core" / "config" / "surfaces.yaml"


def _linear_dataset(seed: int = 42, n: int = 200, dim: int = 53):
    """Random linear map X @ W_true.T + b_true with known ground truth."""
    rng = np.random.default_rng(seed)
    W_true = rng.standard_normal((3, dim)).astype(np.float32) * 0.1
    b_true = rng.standard_normal(3).astype(np.float32) * 0.1
    X = rng.standard_normal((n, dim)).astype(np.float32)
    Y = X @ W_true.T + b_true
    return rng, X, Y, W_true, b_true


class TestLinearForwardModel:
    """Tests for the Phase 4.8 LinearForwardModel (53 -> 3)."""

    @pytest.fixture
    def model(self) -> LinearForwardModel:
        return LinearForwardModel(input_dim=53, lr=0.01)

    def test_default_dims_match_surface(self) -> None:
        """Default construction uses the surfaces.yaml dims (53 -> 3)."""
        model = LinearForwardModel()
        assert model.get_input_dim() == 53
        assert model.get_output_dim() == 3

    def test_predict_shape(self, model: LinearForwardModel) -> None:
        features = np.random.randn(53).astype(np.float32)
        prediction = model.predict(features)
        assert prediction.shape == (3,)
        assert prediction.dtype == np.float32

    def test_predict_batch(self, model: LinearForwardModel) -> None:
        features = np.random.randn(7, 53).astype(np.float32)
        predictions = model.predict(features)
        assert predictions.shape == (7, 3)

    def test_update_returns_loss(self, model: LinearForwardModel) -> None:
        features = np.random.randn(53).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)
        loss = model.update(features, target)
        assert isinstance(loss, float)
        assert loss >= 0.0

    def test_learns_linear_mapping_accurately(self) -> None:
        """G3: Linear model predicts valence/arousal/clarity accurately."""
        rng, X, Y, W_true, b_true = _linear_dataset()
        model = LinearForwardModel(input_dim=53, lr=0.01)
        for _ in range(40):
            for i in rng.permutation(len(X)):
                model.update(X[i], Y[i])
        preds = model.predict(X[:50])
        mae = float(np.mean(np.abs(preds - Y[:50])))
        assert mae < 0.05, f"linear model MAE too high: {mae}"
        # Weights converge toward the ground-truth map
        assert np.abs(model.W - W_true).mean() < 0.05
        assert np.abs(model.b - b_true).mean() < 0.05

    def test_batch_update(self, model: LinearForwardModel) -> None:
        features = np.random.randn(5, 53).astype(np.float32)
        targets = np.random.randn(5, 3).astype(np.float32)
        loss = model.batch_update(features, targets)
        assert isinstance(loss, float)
        assert loss >= 0.0
        assert model.get_stats()["sample_count"] == 5

    def test_gradient_clipping_bounds_update(self) -> None:
        """Extreme inputs cannot blow up the weights (clip=1.0, lr=0.01)."""
        model = LinearForwardModel(input_dim=53, lr=0.01, grad_clip=1.0)
        before = model.W.copy()
        features = np.full(53, 1e6, dtype=np.float32)
        target = np.array([50.0, -50.0, 50.0], dtype=np.float32)
        model.update(features, target)
        delta = np.abs(model.W - before).max()
        assert delta <= 0.01 + 1e-6  # lr * clip

    def test_loss_history_capped_at_1000(self) -> None:
        model = LinearForwardModel(input_dim=53, lr=0.01)
        features = np.random.randn(53).astype(np.float32)
        target = np.array([0.1, 0.2, 0.3], dtype=np.float32)
        for _ in range(1100):
            model.update(features, target)
        assert len(model._loss_history) == 1000

    def test_save_load(self, model: LinearForwardModel) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "linear_model.npz"
            _, X, Y, _, _ = _linear_dataset(n=20)
            for i in range(20):
                model.update(X[i], Y[i])
            model.save(path)
            assert path.exists()

            loaded = LinearForwardModel.load(path)
            assert np.allclose(model.W, loaded.W)
            assert np.allclose(model.b, loaded.b)
            assert loaded._sample_count == model._sample_count
            assert loaded.get_input_dim() == 53
            test_features = np.random.randn(53).astype(np.float32)
            assert np.allclose(model.predict(test_features), loaded.predict(test_features))

    def test_reset(self, model: LinearForwardModel) -> None:
        _, X, Y, _, _ = _linear_dataset(n=5)
        for i in range(5):
            model.update(X[i], Y[i])
        assert model.get_stats()["sample_count"] == 5
        model.reset()
        assert model.get_stats()["sample_count"] == 0
        assert len(model._loss_history) == 0

    def test_is_trained_enough(self) -> None:
        model = LinearForwardModel(input_dim=53, lr=0.01, min_samples=10)
        assert not model.is_trained_enough
        features = np.random.randn(53).astype(np.float32)
        target = np.array([0.1, 0.2, 0.3], dtype=np.float32)
        for _ in range(10):
            model.update(features, target)
        assert model.is_trained_enough

    def test_get_stats_keys(self, model: LinearForwardModel) -> None:
        stats = model.get_stats()
        assert set(stats) == {"sample_count", "loss_mean", "loss_std", "recent_loss"}
        assert stats["recent_loss"] == 0.0  # untrained


class TestPrecisionWeighting:
    """Tests for Phase 4.8 PrecisionWeighting (confidence-modulated prediction)."""

    @pytest.fixture
    def pw(self) -> PrecisionWeighting:
        return PrecisionWeighting()

    def test_default_precision_is_neutral(self, pw: PrecisionWeighting) -> None:
        assert pw.get_precision("valence") == 1.0
        assert pw.get_precision("unknown_channel") == 1.0

    def test_modulate_full_precision_passthrough(self, pw: PrecisionWeighting) -> None:
        pred = np.array([0.8, -0.5, 0.3], dtype=np.float32)
        out = pw.modulate(pred, precision_map={"valence": 1.0, "arousal": 1.0, "clarity": 1.0})
        assert np.allclose(out, pred)

    def test_modulate_zero_precision_returns_prior(self, pw: PrecisionWeighting) -> None:
        pred = np.array([0.8, -0.5, 0.3], dtype=np.float32)
        out = pw.modulate(pred, precision_map={"valence": 0.0, "arousal": 0.0, "clarity": 0.0})
        assert np.allclose(out, np.zeros(3))

    def test_modulate_blend_exact_half(self, pw: PrecisionWeighting) -> None:
        pred = np.array([0.8, -0.4, 0.6], dtype=np.float32)
        out = pw.modulate(pred, precision_map={"valence": 0.5, "arousal": 0.5, "clarity": 0.5})
        assert np.allclose(out, pred * 0.5)

    def test_modulate_precision_above_one_clamped_to_full(self, pw: PrecisionWeighting) -> None:
        pred = np.array([0.8, -0.5, 0.3], dtype=np.float32)
        out = pw.modulate(pred, precision_map={"valence": 5.0, "arousal": 5.0, "clarity": 5.0})
        assert np.allclose(out, pred)

    def test_modulate_negative_precision_clamped_to_prior(self, pw: PrecisionWeighting) -> None:
        pred = np.array([0.8, -0.5, 0.3], dtype=np.float32)
        out = pw.modulate(pred, precision_map={"valence": -2.0, "arousal": -2.0, "clarity": -2.0})
        assert np.allclose(out, np.zeros(3))

    def test_modulate_custom_prior(self) -> None:
        prior = np.array([0.5, 0.3, 0.7], dtype=np.float32)
        pw = PrecisionWeighting(prior=prior)
        pred = np.array([0.0, 0.0, 0.0], dtype=np.float32)
        out = pw.modulate(pred, precision_map={"valence": 0.0, "arousal": 0.0, "clarity": 0.0})
        assert np.allclose(out, prior)

    def test_modulate_uses_stored_precision(self, pw: PrecisionWeighting) -> None:
        pw.update_from_apperception({"valence": 0.25, "arousal": 0.25, "clarity": 0.25})
        pred = np.array([1.0, 1.0, 1.0], dtype=np.float32)
        out = pw.modulate(pred)
        assert np.allclose(out, np.full(3, 0.25))

    def test_modulate_wrong_prediction_shape_raises(self, pw: PrecisionWeighting) -> None:
        with pytest.raises(ValueError):
            pw.modulate(np.array([0.1, 0.2], dtype=np.float32))

    def test_weight_errors_scales_by_precision(self, pw: PrecisionWeighting) -> None:
        pw.update_from_apperception({"valence": 2.0, "arousal": 0.5})
        errors = {"valence": 0.3, "arousal": 0.2, "clarity": 0.1}
        weighted = pw.weight_errors(errors)
        assert weighted["valence"] == pytest.approx(0.6)  # 2.0 precision -> can exceed 1
        assert weighted["arousal"] == pytest.approx(0.1)
        assert weighted["clarity"] == pytest.approx(0.1)  # default precision 1.0

    def test_set_precision_clamps(self, pw: PrecisionWeighting) -> None:
        pw.set_precision("valence", 99.0)
        assert pw.get_precision("valence") == 5.0
        pw.set_precision("arousal", -3.0)
        assert pw.get_precision("arousal") == 0.1

    def test_update_from_apperception_filters_unknown(self, pw: PrecisionWeighting) -> None:
        applied = pw.update_from_apperception(
            {"valence": 0.9, "arousal": 0.8, "not_a_channel": 1.0}
        )
        assert applied == 2
        assert pw.get_all_precision() == {"valence": 0.9, "arousal": 0.8}

    def test_confidence_from_precision(self, pw: PrecisionWeighting) -> None:
        pw.set_precision("valence", 3.0)
        pw.set_precision("arousal", 0.4)
        assert pw.confidence_from_precision("valence") == 1.0
        assert pw.confidence_from_precision("arousal") == pytest.approx(0.4)


class TestBuildForwardModel:
    """Tests for the Phase 4.8 forward-model factory (surfaces.yaml wired)."""

    def test_build_linear_default(self) -> None:
        model = build_forward_model(kind="linear")
        assert isinstance(model, LinearForwardModel)
        assert model.get_input_dim() == 53
        assert model.get_output_dim() == 3

    def test_build_mlp_uses_surface_dim(self) -> None:
        model = build_forward_model(kind="mlp")
        assert isinstance(model, ForwardModel)
        assert model.get_input_dim() == 53

    def test_kind_overrides_config(self) -> None:
        config = PredictLearnConfig(forward_model_kind="mlp")
        model = build_forward_model(config=config, kind="linear")
        assert isinstance(model, LinearForwardModel)

    def test_config_kind_used(self) -> None:
        config = PredictLearnConfig(forward_model_kind="linear", learning_rate=0.02)
        model = build_forward_model(config=config)
        assert isinstance(model, LinearForwardModel)
        assert model.lr == 0.02

    def test_unknown_kind_raises(self) -> None:
        with pytest.raises(ValueError):
            build_forward_model(kind="quadratic")

    def test_load_surface_spec_falls_back_to_default(self, tmp_path: Path) -> None:
        config = PredictLearnConfig(surfaces_config_path=tmp_path / "missing.yaml")
        spec = load_surface_spec(config)
        assert spec.input_dim == 53
        assert not spec.validate()

    @pytest.mark.skipif(not SURFACES_YAML.exists(), reason="surfaces.yaml not present")
    def test_load_surface_spec_from_yaml(self) -> None:
        config = PredictLearnConfig(surfaces_config_path=SURFACES_YAML)
        spec = load_surface_spec(config)
        assert spec.input_dim == 53
        assert not spec.validate()
        assert spec.flat_features == SurfaceSpec.default().flat_features


class TestSurfaceSpecAndEncoder:
    """Tests for surfaces.yaml integration (G1 §1, dim=53 feature groups)."""

    @pytest.fixture
    def encoder(self) -> SurfaceEncoder:
        return SurfaceEncoder()

    def test_default_spec_is_valid_53(self) -> None:
        spec = SurfaceSpec.default()
        assert spec.input_dim == 53
        assert len(spec.flat_features) == 53
        assert spec.validate() == []

    @pytest.mark.skipif(not SURFACES_YAML.exists(), reason="surfaces.yaml not present")
    def test_builtin_default_matches_surfaces_yaml(self) -> None:
        """G1 §1: the built-in layout must mirror autonomy-core/config/surfaces.yaml."""
        yaml_spec = SurfaceSpec.from_yaml(SURFACES_YAML)
        assert yaml_spec.flat_features == SurfaceSpec.default().flat_features
        assert yaml_spec.input_dim == 53
        assert yaml_spec.output_dim == 3

    def test_invalid_spec_raises(self) -> None:
        bad = SurfaceSpec(input_dim=10, groups=())
        with pytest.raises(ValueError):
            SurfaceEncoder(bad)

    def test_encoder_shape_and_dtype(self, encoder: SurfaceEncoder) -> None:
        vec = encoder.encode({"valence": 0.1}, {"id": "x"})
        assert vec.shape == (53,)
        assert vec.dtype == np.float32

    def test_encoder_empty_state_is_zeros(self, encoder: SurfaceEncoder) -> None:
        vec = encoder.encode({}, {})
        # valence/arousal/clarity/stress_level default to 0
        assert np.all(vec[:4] == 0.0)
        # formation_rate defaults to 1.0 and hours_ahead to 6.0 per surface semantics
        assert vec[encoder.index["formation_rate"]] == 1.0
        assert vec[encoder.index["hours_ahead"]] == 6.0

    def test_encoder_is_deterministic(self, encoder: SurfaceEncoder) -> None:
        state = {"leading_motive": "adaptive_A_A", "stress": {"source": "A_O"}}
        cand = {"op": "file_op", "effects": {"network_call": 0.7}}
        v1 = encoder.encode(state, cand)
        v2 = encoder.encode(state, cand)
        assert np.allclose(v1, v2)
        # crc32-based hashing is stable (unlike salted hash())
        assert v1[encoder.index["leading_motive_hash"]] == 0.0  # adaptive_A_A -> 0
        assert v1[encoder.index["stress_source"]] == 1.0  # A_O -> 1
        assert v1[encoder.index["action_type_file_op"]] == 1.0
        assert v1[encoder.index["effect_network_call"]] == 0.7

    def test_encoder_unknown_categoricals_stable(self, encoder: SurfaceEncoder) -> None:
        vec = encoder.encode({"leading_motive": "zzz_unknown"}, {})
        value = vec[encoder.index["leading_motive_hash"]]
        assert 0.0 <= value < 1.0
        vec2 = encoder.encode({"leading_motive": "zzz_unknown"}, {})
        assert value == vec2[encoder.index["leading_motive_hash"]]

    def test_encoder_goal_counts(self, encoder: SurfaceEncoder) -> None:
        state = {
            "active_goals": [
                {"source": "valence"},
                {"source": "atrophy"},
                {"source": "error_pressure"},
                {"source": "mystery"},
            ]
        }
        vec = encoder.encode(state, {})
        assert vec[encoder.index["active_goals_count"]] == 4.0
        assert vec[encoder.index["goals_valence"]] == 1.0
        assert vec[encoder.index["goals_atrophy"]] == 1.0
        assert vec[encoder.index["goals_error"]] == 1.0  # error_pressure -> goals_error

    def test_encoder_valence_history_stats(self, encoder: SurfaceEncoder) -> None:
        state = {"valence_history": [0.0, 0.2, 0.4, 0.6]}
        vec = encoder.encode(state, {})
        history = np.array([0.0, 0.2, 0.4, 0.6])
        assert vec[encoder.index["valence_mean"]] == pytest.approx(float(history.mean()))
        assert vec[encoder.index["valence_std"]] == pytest.approx(float(history.std()))
        assert vec[encoder.index["valence_trend"]] == pytest.approx(0.6)  # last - first
        assert vec[encoder.index["valence_skew"]] == pytest.approx(0.0, abs=1e-6)  # symmetric

    def test_encoder_valence_gradients_stats(self, encoder: SurfaceEncoder) -> None:
        state = {"valence_gradients": [-0.5, 0.0, 0.5, 1.0]}
        vec = encoder.encode(state, {})
        grads = np.array([-0.5, 0.0, 0.5, 1.0])
        assert vec[encoder.index["valence_grad_mean"]] == pytest.approx(float(grads.mean()))
        assert vec[encoder.index["valence_grad_min"]] == pytest.approx(-0.5)
        assert vec[encoder.index["valence_grad_max"]] == pytest.approx(1.0)

    def test_encoder_stress_context(self, encoder: SurfaceEncoder) -> None:
        state = {"stress": {"source": "A_A", "couplings_affected": ["c1", "c2", "c3"]}}
        vec = encoder.encode(state, {})
        assert vec[encoder.index["stress_source"]] == 2.0  # A_A -> 2
        assert vec[encoder.index["couplings_affected"]] == 3.0

    def test_encoder_action_policy(self, encoder: SurfaceEncoder) -> None:
        cand = {
            "policy": {
                "reversibility": 0.5,
                "resource_cost": 0.25,
                "sandbox_mode": 2,
                "requires_approval": 1.0,
            }
        }
        vec = encoder.encode({}, cand)
        assert vec[encoder.index["action_reversibility"]] == 0.5
        assert vec[encoder.index["action_resource_cost"]] == 0.25
        assert vec[encoder.index["action_sandbox_mode"]] == 2.0
        assert vec[encoder.index["action_requires_approval"]] == 1.0

    def test_encoder_group_slice(self, encoder: SurfaceEncoder) -> None:
        sl = encoder.group_slice("state")
        assert sl == slice(0, 6)
        sl = encoder.group_slice("valence_gradients")
        assert sl == slice(48, 53)
        with pytest.raises(KeyError):
            encoder.group_slice("nonexistent")


class TestForwardModel:
    """Tests for ForwardModel class."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            mlp_input_dim=50,
            mlp_hidden_dims=[64, 64],
            mlp_output_dim=3,
            learning_rate=0.01,
            replay_interval=10,
        )

    @pytest.fixture
    def model(self, config: PredictLearnConfig) -> ForwardModel:
        return ForwardModel(config)

    def test_predict_shape(self, model: ForwardModel) -> None:
        """Test prediction output shape."""
        features = np.random.randn(50).astype(np.float32)
        prediction = model.predict(features)

        assert prediction.shape == (3,)
        assert prediction.dtype == np.float32

    def test_predict_batch(self, model: ForwardModel) -> None:
        """Test batch prediction."""
        features = np.random.randn(5, 50).astype(np.float32)
        predictions = model.predict(features)

        assert predictions.shape == (5, 3)

    def test_update_returns_loss(self, model: ForwardModel) -> None:
        """Test update returns a loss value."""
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        loss = model.update(features, target)

        assert isinstance(loss, float)
        assert loss >= 0.0

    def test_loss_decreases_with_training(self, model: ForwardModel) -> None:
        """Test that loss generally decreases with repeated updates."""
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        losses = []
        for _ in range(20):
            loss = model.update(features, target)
            losses.append(loss)

        # Loss should generally trend downward (allow some noise)
        assert losses[-1] < losses[0] * 1.5  # Not significantly worse

    def test_replay_triggers_at_interval(self, model: ForwardModel) -> None:
        """Test replay triggers at configured interval."""
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        # Update enough times to trigger replay (replay_interval=10)
        for i in range(15):
            model.update(features, target)

        # Replay buffer should have samples
        assert model.get_replay_buffer_size() > 0

    def test_replay_from_hindsight(self, model: ForwardModel) -> None:
        """Test adding transitions from Hindsight and replaying."""
        transitions = [
            (np.random.randn(50).astype(np.float32), np.array([0.1, 0.2, 0.3], dtype=np.float32))
            for _ in range(20)
        ]

        loss = model.replay_from_hindsight(transitions)

        assert isinstance(loss, float)
        assert model.get_replay_buffer_size() >= 20

    def test_save_load(self, model: ForwardModel) -> None:
        """Test model persistence."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "model.npz"

            # Train a bit
            features = np.random.randn(50).astype(np.float32)
            target = np.array([0.1, 0.3, 0.8], dtype=np.float32)
            for _ in range(10):
                model.update(features, target)

            # Save
            model.save(path)
            assert path.exists()

            # Load
            loaded_model = ForwardModel.load(path)

            # Check weights match
            assert np.allclose(model.W1, loaded_model.W1)
            assert np.allclose(model.W2, loaded_model.W2)
            assert np.allclose(model.W3, loaded_model.W3)
            assert np.allclose(model.b1, loaded_model.b1)
            assert np.allclose(model.b2, loaded_model.b2)
            assert np.allclose(model.b3, loaded_model.b3)

            # Check sample count preserved
            assert loaded_model._sample_count == model._sample_count

            # Check predictions match
            test_features = np.random.randn(50).astype(np.float32)
            pred1 = model.predict(test_features)
            pred2 = loaded_model.predict(test_features)
            assert np.allclose(pred1, pred2)

    def test_is_trained_enough(self, model: ForwardModel) -> None:
        """Test is_trained_enough property."""
        assert not model.is_trained_enough

        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        for _ in range(50):
            model.update(features, target)

        assert model.is_trained_enough

    def test_get_stats(self, model: ForwardModel) -> None:
        """Test get_stats returns expected keys."""
        stats = model.get_stats()

        assert "sample_count" in stats
        assert "replay_buffer_size" in stats
        assert "loss_mean" in stats
        assert "loss_std" in stats
        assert "recent_loss" in stats

    def test_batch_update(self, model: ForwardModel) -> None:
        """Test batch update."""
        features_batch = np.random.randn(5, 50).astype(np.float32)
        targets_batch = np.random.randn(5, 3).astype(np.float32)

        loss = model.batch_update(features_batch, targets_batch)

        assert isinstance(loss, float)
        assert loss >= 0.0

    def test_reset(self, model: ForwardModel) -> None:
        """Test model reset."""
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        for _ in range(10):
            model.update(features, target)

        assert model._sample_count > 0

        model.reset()

        assert model._sample_count == 0
        assert len(model._loss_history) == 0
        assert model.get_replay_buffer_size() == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

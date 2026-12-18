"""Unit tests for PerceiveStep (Epic 7.2.3) — mocked apperception layer."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from eidos_shared.types import ApperceptionMode, CouplingType, StressSignal, StressSource

from autonomy_core.steps import PerceiveResult, PerceiveStep


def make_stress(level: float = 0.4) -> StressSignal:
    return StressSignal(
        level=level,
        source=StressSource.A_O,
        coupling_type=CouplingType.ETHICAL_A_O,
        timestamp=datetime.now(UTC),
    )


def make_result(mode=ApperceptionMode.NORMAL, thought=None, mass_extra=None):
    synthesized = {"thought_direction": [0.1, 0.2, 0.3]}
    if mass_extra:
        synthesized.update(mass_extra)
    return SimpleNamespace(
        mode=mode,
        coherence=0.66,
        synthesized_mass=synthesized,
        stress_level=0.2,
        thought_vector=thought,
        action=None,
    )


class TestPerceiveStepSynthesize:
    def test_synthesize_path_returns_thought_vector(self):
        """Acceptance 7.2.3: calls ApperceptionLayer.synthesize, returns thought."""
        layer = MagicMock()
        thought = SimpleNamespace(direction=[0.5, 0.5])
        layer.synthesize.return_value = make_result(thought=thought)
        step = PerceiveStep(apperception=layer)

        result = step.execute(make_stress())

        assert isinstance(result, PerceiveResult)
        assert result.pending_thought is thought
        layer.synthesize.assert_called_once()
        assert result.apperception_mode == ApperceptionMode.NORMAL

    def test_synthesize_receives_mass_and_soul_modulation(self):
        layer = MagicMock()
        layer.synthesize.return_value = make_result()
        soul = MagicMock()
        soul.get_evolution_modulation.return_value = {"apperception_coherence_mod": 0.1}
        step = PerceiveStep(apperception=layer, soul_manager=soul)

        step.execute(make_stress(0.6))

        args, kwargs = layer.synthesize.call_args
        memory = kwargs.get("memory", args[1] if len(args) > 1 else None)
        assert memory is not None
        assert kwargs.get("soul_modulation") == {"apperception_coherence_mod": 0.1}
        soul.get_evolution_modulation.assert_called_once()

    def test_mass_cache_available_for_dream(self):
        layer = MagicMock()
        layer.synthesize.return_value = make_result()
        step = PerceiveStep(apperception=layer)

        result = step.execute(make_stress())

        assert step.get_cached_mass() == result.apperception_mass

    def test_default_mass_derived_from_stress(self):
        layer = MagicMock()
        layer.synthesize.return_value = make_result()
        step = PerceiveStep(apperception=layer)

        result = step.execute(make_stress(0.75))

        assert result.apperception_mass["stress_level"] == 0.75
        assert result.apperception_mass["source"] == "A_O"
        assert "ethical_A_O" in result.apperception_mass["couplings"]

    def test_custom_build_mass_fn(self):
        layer = MagicMock()
        layer.synthesize.return_value = make_result()
        step = PerceiveStep(
            apperception=layer, build_mass_fn=lambda s: {"custom": s.level}
        )

        result = step.execute(make_stress(0.3))

        assert result.apperception_mass == {"custom": 0.3}


class TestPerceiveStepApperceiveFallback:
    def test_fallback_to_legacy_apperceive_rpc(self):
        """Current ApperceptionClient RPC surface exposes only apperceive()."""
        layer = MagicMock(spec=["apperceive", "mode"])
        layer.mode = ApperceptionMode.HIGH_STRESS
        layer.apperceive.return_value = make_result(
            mode=ApperceptionMode.HIGH_STRESS,
            mass_extra={"action": {"type": "speak", "tool": "voice"}},
        )
        step = PerceiveStep(apperception=layer)

        result = step.execute(make_stress(), prompt_text="tick analysis", apperception_context={"k": 1})

        layer.apperceive.assert_called_once()
        # Only mass is passed to the client
        called_kwargs = layer.apperceive.call_args.kwargs
        assert "mass" in called_kwargs
        mass = called_kwargs["mass"]
        assert mass["stress_level"] == 0.4
        assert mass["source"] == "A_O"
        assert mass["couplings"] == ["ethical_A_O"]
        assert result.pending_thought == [0.1, 0.2, 0.3]  # from thought_direction
        assert result.apperception_action == {"type": "speak", "tool": "voice"}

    def test_no_synthesize_no_apperceive_raises(self):
        step = PerceiveStep(apperception=object())
        with pytest.raises(TypeError, match="synthesize"):
            step.execute(make_stress())


class TestPerceiveStepSoulLoop:
    def test_evolution_modulation_applied_when_supported(self):
        layer = MagicMock()
        layer.synthesize.return_value = make_result()
        soul = MagicMock()
        soul.get_evolution_modulation.return_value = {"apperception_temperature_mod": 0.05}
        step = PerceiveStep(apperception=layer, soul_manager=soul)

        step.execute(make_stress())

        layer.apply_evolution_modulation.assert_called_once_with(
            {"apperception_temperature_mod": 0.05}
        )
        assert step.get_last_soul_modulation() == {"apperception_temperature_mod": 0.05}

    def test_soul_modulation_failure_is_fail_soft(self):
        layer = MagicMock()
        layer.synthesize.return_value = make_result()
        layer.apply_evolution_modulation.side_effect = RuntimeError("rpc down")
        soul = MagicMock()
        soul.get_evolution_modulation.return_value = {"x": 1}
        step = PerceiveStep(apperception=layer, soul_manager=soul)

        result = step.execute(make_stress())

        assert result.pending_thought is not None  # synthesis still ran
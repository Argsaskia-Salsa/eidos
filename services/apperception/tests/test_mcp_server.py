from unittest.mock import MagicMock, patch

import pytest

from apperception.mcp_server import _parse_mass
from apperception.types import ApperceptiveMass


def test_parse_mass() -> None:
    mass_dict = {
        "chosen_family": {"voice1": "tatsuya"},
        "soul_signature": [0.1] * 256,
        "stress": {"level": 0.3, "source": "A_W"},
        "session_context": {"user_id": "test"},
    }

    mass = _parse_mass(mass_dict)

    assert isinstance(mass, ApperceptiveMass)
    assert mass.chosen_family == {"voice1": "tatsuya"}
    assert mass.soul_signature is not None
    assert len(mass.soul_signature) == 256
    assert mass.stress is not None
    assert mass.stress.level == 0.3
    assert mass.session_context == {"user_id": "test"}


def test_parse_mass_missing_optional() -> None:
    mass_dict = {}

    mass = _parse_mass(mass_dict)

    assert isinstance(mass, ApperceptiveMass)
    assert mass.chosen_family == {}
    assert mass.soul_signature is None
    assert mass.stress is None
    assert mass.session_context == {}


@pytest.mark.asyncio
async def test_mcp_apperceive_tool() -> None:
    with patch("apperception.mcp_server._layer") as mock_layer:
        mock_result = MagicMock()
        mock_result.mode.value = "crystallizing"
        mock_result.coherence = 0.85
        mock_result.synthesized_mass = {"action": {"type": "test"}}
        mock_result.stress_level = 0.15
        mock_layer.apperceive.return_value = mock_result

        from apperception.mcp_server import apperceive

        mass_input = {
            "prompt_embedding": "test prompt",
            "context": {"valence": 0.0, "arousal": 0.0},
        }
        result = await apperceive(mass_input)

        assert result["mode"] == "crystallizing"
        assert result["coherence"] == 0.85
        assert result["stress_level"] == 0.15
        mock_layer.apperceive.assert_called_once()


@pytest.mark.asyncio
async def test_mcp_health_check() -> None:
    from apperception.mcp_server import health_check

    result = await health_check()
    assert result["status"] == "healthy"
    assert result["service"] == "apperception"


@pytest.mark.asyncio
async def test_mcp_get_status() -> None:
    with patch("apperception.mcp_server._layer") as mock_layer:
        mock_layer.get_status.return_value = {
            "mode": "idle",
            "ground_norm": 1.0,
            "synthesis_steps": 0,
        }

        from apperception.mcp_server import get_status

        result = await get_status()
        assert result["mode"] == "idle"
        assert result["ground_norm"] == 1.0
        mock_layer.get_status.assert_called_once()


@pytest.mark.asyncio
async def test_mcp_reset_layer() -> None:
    with patch("apperception.mcp_server._layer") as mock_layer:
        from apperception.mcp_server import reset_layer

        result = await reset_layer()
        assert result["status"] == "reset"
        mock_layer.reset.assert_called_once()


def test_parse_stress_carries_voice_id() -> None:
    """Phase 5.5.2 — voice attribution survives the apperception payload parse."""
    from apperception.mcp_server import _parse_stress

    signal = _parse_stress(
        {
            "level": 0.42,
            "source": "A_A",
            "coupling_type": "INTRINSIC_A_A",
            "voice_id": "erika",
        }
    )
    assert signal is not None
    assert signal.voice_id == "erika"
    assert signal.level == 0.42

    # Legacy payload without voice_id → None (backward compatible).
    legacy = _parse_stress({"level": 0.1, "source": "A_W"})
    assert legacy is not None
    assert legacy.voice_id is None

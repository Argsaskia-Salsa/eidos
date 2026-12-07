"""Unit tests for BicameralOrchestrator."""

from unittest.mock import AsyncMock, patch

import pytest

from identity.bicameral import BicameralOrchestrator, SynthesisResult
from identity.config import IdentityConfig
from identity.voices import DeliberationResult


class TestBicameralOrchestrator:
    """Tests for BicameralOrchestrator."""

    @pytest.fixture
    def config(self) -> IdentityConfig:
        return IdentityConfig()

    @pytest.fixture
    def orchestrator(self, config: IdentityConfig) -> BicameralOrchestrator:
        return BicameralOrchestrator(config)

    @pytest.fixture
    def sample_deliberations(self) -> list[DeliberationResult]:
        return [
            DeliberationResult(
                voice_id="tatsuya",
                perspective="Strategic analysis",
                recommendations=["Plan long-term", "Build infrastructure"],
                confidence=0.8,
                evolution_updates={"architectural_clarity": 0.8, "risk_calibration": 0.7},
            ),
            DeliberationResult(
                voice_id="miyuki",
                perspective="Ethical review",
                recommendations=["Check harm", "Align values"],
                confidence=0.9,
                evolution_updates={"architectural_clarity": 0.6, "long_term_coherence": 0.8},
            ),
        ]

    def test_spawn_voices_structure(self, orchestrator: BicameralOrchestrator) -> None:
        """Test spawning voices for 'structure' direction."""
        voices = orchestrator.spawn_voices(["structure"])
        voice_ids = [v.voice_id for v in voices]
        assert "tatsuya" in voice_ids
        assert "mikihiko" in voice_ids
        assert len(voices) == 2

    def test_spawn_voices_ethics(self, orchestrator: BicameralOrchestrator) -> None:
        """Test spawning voices for 'ethics' direction."""
        voices = orchestrator.spawn_voices(["ethics"])
        voice_ids = [v.voice_id for v in voices]
        assert "miyuki" in voice_ids
        assert "tatsuya" in voice_ids

    def test_spawn_voices_unknown_direction(self, orchestrator: BicameralOrchestrator) -> None:
        """Test spawning voices for unknown direction defaults to all."""
        voices = orchestrator.spawn_voices(["unknown_direction"])
        voice_ids = [v.voice_id for v in voices]
        assert len(voice_ids) == 5

    def test_spawn_voices_empty(self, orchestrator: BicameralOrchestrator) -> None:
        """Test spawning voices with empty directions defaults to all."""
        voices = orchestrator.spawn_voices([])
        voice_ids = [v.voice_id for v in voices]
        assert len(voice_ids) == 5

    def test_synthesize_basic(
        self, orchestrator: BicameralOrchestrator, sample_deliberations: list
    ) -> None:
        """Test basic synthesis of deliberations."""
        result = orchestrator.synthesize(sample_deliberations)

        assert isinstance(result, SynthesisResult)
        assert result.consensus != ""
        assert "architectural_clarity" in result.evolution_updates
        assert "risk_calibration" in result.evolution_updates
        assert "long_term_coherence" in result.evolution_updates
        assert len(result.voice_contributions) == 2

    def test_synthesize_averages_evolution_updates(
        self, orchestrator: BicameralOrchestrator, sample_deliberations: list
    ) -> None:
        """Test that evolution updates are weighted-averaged by voice confidence."""
        result = orchestrator.synthesize(sample_deliberations)

        # Weighted average: (0.8*0.8 + 0.6*0.9) / (0.8 + 0.9) = 1.18 / 1.7 ≈ 0.694118
        assert result.evolution_updates["architectural_clarity"] == pytest.approx(0.694118, rel=1e-6)
        # Weighted average: (0.7*0.8) / 0.8 = 0.7 (only tatsuya has risk_calibration)
        assert result.evolution_updates["risk_calibration"] == 0.7
        # Weighted average: (0.8*0.9) / 0.9 = 0.8 (only miyuki has long_term_coherence)
        assert result.evolution_updates["long_term_coherence"] == 0.8

    def test_synthesize_empty(self, orchestrator: BicameralOrchestrator) -> None:
        """Test synthesis with empty deliberations."""
        result = orchestrator.synthesize([])

        assert result.consensus == "No deliberations to synthesize"
        assert result.evolution_updates == {}
        assert result.conflicts_resolved == []
        assert result.voice_contributions == {}

    def test_detect_conflicts(self, orchestrator: BicameralOrchestrator) -> None:
        """Test conflict detection between recommendations."""
        deliberations = [
            DeliberationResult(
                voice_id="tatsuya",
                perspective="",
                recommendations=["increase automation", "expand scope"],
                confidence=0.8,
                evolution_updates={},
            ),
            DeliberationResult(
                voice_id="miyuki",
                perspective="",
                recommendations=["decrease automation", "limit scope"],
                confidence=0.9,
                evolution_updates={},
            ),
        ]

        conflicts = orchestrator._detect_conflicts(deliberations)

        assert len(conflicts) > 0
        conflict = conflicts[0]
        assert conflict["voice_a"] == "tatsuya"
        assert conflict["voice_b"] == "miyuki"

    def test_resolve_conflicts(self, orchestrator: BicameralOrchestrator) -> None:
        """Test conflict resolution by confidence."""
        conflicts = [
            {
                "voice_a": "tatsuya",
                "voice_b": "miyuki",
                "recommendation_a": "increase automation",
                "recommendation_b": "decrease automation",
            }
        ]
        deliberations = [
            DeliberationResult("tatsuya", "", [], 0.7, {}),
            DeliberationResult("miyuki", "", [], 0.9, {}),
        ]

        resolved = orchestrator._resolve_conflicts(conflicts, deliberations)

        assert len(resolved) == 1
        assert resolved[0]["winner"] == "miyuki"

    @pytest.mark.asyncio
    async def test_run_deliberation(self, orchestrator: BicameralOrchestrator) -> None:
        """Test full deliberation cycle."""
        context = {
            "evolution_vector": {
                "architectural_clarity": 0.5,
                "risk_calibration": 0.5,
                "long_term_coherence": 0.5,
            },
            "identity_anchors": {"name": "Test", "role": "Test", "core": "Test", "unresolved": []},
            "recent_logs": [],
            "hypotheses": [],
            "stress_level": 0.3,
        }

        with patch.object(
            orchestrator._voices["tatsuya"], "deliberate", new_callable=AsyncMock
        ) as mock_tatsuya:
            with patch.object(
                orchestrator._voices["miyuki"], "deliberate", new_callable=AsyncMock
            ) as mock_miyuki:
                mock_tatsuya.return_value = DeliberationResult(
                    "tatsuya", "Test", ["Rec 1"], 0.8, {"architectural_clarity": 0.7}
                )
                mock_miyuki.return_value = DeliberationResult(
                    "miyuki", "Test", ["Rec 2"], 0.9, {"risk_calibration": 0.8}
                )

                result = await orchestrator.run_deliberation(context, ["ethics"])

        assert isinstance(result, SynthesisResult)
        assert "tatsuya" in result.voice_contributions
        assert "miyuki" in result.voice_contributions

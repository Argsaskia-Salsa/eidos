"""Unit tests for DreamCycle."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from identity.bicameral import BicameralOrchestrator, SynthesisResult
from identity.config import IdentityConfig
from identity.dream import DreamCycle, DreamResult
from identity.soul import SoulManager


class TestDreamCycle:
    """Tests for DreamCycle."""

    @pytest.fixture
    def config(self) -> IdentityConfig:
        return IdentityConfig()

    @pytest.fixture
    def dream_cycle(self, config: IdentityConfig) -> DreamCycle:
        return DreamCycle(config)

    @pytest.fixture
    def mock_soul_manager(self) -> MagicMock:
        mock = MagicMock(spec=SoulManager)
        mock.get_evolution_vector.return_value = {
            "architectural_clarity": 0.5,
            "risk_calibration": 0.5,
            "long_term_coherence": 0.5,
        }
        mock.get_identity_anchors.return_value = {
            "name": "Test",
            "role": "Test",
            "core": "Test",
            "unresolved": [],
        }
        mock.load = MagicMock()
        mock.save = MagicMock()
        return mock

    @pytest.fixture
    def mock_bicameral(self) -> MagicMock:
        mock = MagicMock(spec=BicameralOrchestrator)
        mock.run_deliberation.return_value = SynthesisResult(
            consensus="Test consensus",
            evolution_updates={"architectural_clarity": 0.7},
            conflicts_resolved=[],
            voice_contributions={},
        )
        return mock

    @pytest.mark.asyncio
    async def test_run_dream_cycle_basic(
        self,
        dream_cycle: DreamCycle,
        mock_soul_manager: MagicMock,
        mock_bicameral: MagicMock,
    ) -> None:
        """Test basic dream cycle execution."""
        dream_cycle.soul_manager = mock_soul_manager
        dream_cycle.bicameral = mock_bicameral

        with patch.object(dream_cycle, "_collect_logs", new_callable=AsyncMock) as mock_collect:
            with patch.object(
                dream_cycle, "_recall_hypotheses", new_callable=AsyncMock
            ) as mock_recall:
                with patch.object(
                    dream_cycle, "_generate_identity_md", new_callable=AsyncMock
                ) as mock_gen:
                    with patch.object(
                        dream_cycle, "_compact_future_letters", new_callable=AsyncMock
                    ) as mock_compact:
                        with patch.object(
                            dream_cycle, "_retain_dream_results", new_callable=AsyncMock
                        ) as mock_retain:
                            mock_collect.return_value = [
                                {"content": {"stress_level": 0.3, "coupling_type": "strategic_A_W"}}
                            ]
                            mock_recall.return_value = [{"description": "Hypothesis 1"}]
                            mock_gen.return_value = "# Identity\nTest identity"

                            result = await dream_cycle.run_dream_cycle()

        assert isinstance(result, DreamResult)
        assert result.logs_processed == 1
        assert result.patterns_found == 1
        assert result.hypotheses_generated == 1
        assert result.soul_patches == {"architectural_clarity": 0.7}
        assert result.identity_md == "# Identity\nTest identity"

        mock_soul_manager.load.assert_called_once()
        mock_soul_manager.save.assert_called_once_with({"architectural_clarity": 0.7})
        mock_bicameral.run_deliberation.assert_called_once()
        mock_compact.assert_called_once()
        mock_retain.assert_called_once()

    @pytest.mark.asyncio
    async def test_collect_logs(self, dream_cycle: DreamCycle) -> None:
        """Test log collection from Hindsight."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"results": [{"content": "test"}]}

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            logs = await dream_cycle._collect_logs()

        assert logs == [{"content": "test"}]

    @pytest.mark.asyncio
    async def test_collect_logs_error_handling(self, dream_cycle: DreamCycle) -> None:
        """Test log collection handles errors gracefully."""
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.side_effect = Exception("Connection error")

            logs = await dream_cycle._collect_logs()

        assert logs == []

    def test_calculate_stress_level(self, dream_cycle: DreamCycle) -> None:
        """Test stress level calculation from logs."""
        logs = [
            {"content": {"stress_level": 0.3}},
            {"content": {"stress_level": 0.7}},
            {"content": {"stress_level": 0.5}},
        ]

        stress = dream_cycle._calculate_stress_level(logs)
        assert stress == 0.5

    def test_calculate_stress_level_empty(self, dream_cycle: DreamCycle) -> None:
        """Test stress level with no valid logs."""
        logs = [{"content": {}}]

        stress = dream_cycle._calculate_stress_level(logs)
        assert stress == 0.0

    def test_count_patterns(self, dream_cycle: DreamCycle) -> None:
        """Test pattern counting from logs."""
        logs = [
            {"content": {"coupling_type": "strategic_A_W"}},
            {"content": {"coupling_type": "ethical_A_O"}},
            {"content": {"coupling_type": "strategic_A_W"}},
        ]

        count = dream_cycle._count_patterns(logs)
        assert count == 2

    @pytest.mark.asyncio
    async def test_generate_identity_md_success(self, dream_cycle: DreamCycle) -> None:
        """Test identity.md generation with successful LLM call."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"completion": "# Generated Identity\nContent here"}

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            synthesis = SynthesisResult("Test consensus", {}, [], {})
            context = {"evolution_vector": {}, "identity_anchors": {}, "stress_level": 0.3}

            result = await dream_cycle._generate_identity_md(synthesis, context)

        assert result == "# Generated Identity\nContent here"

    @pytest.mark.asyncio
    async def test_generate_identity_md_fallback(self, dream_cycle: DreamCycle) -> None:
        """Test identity.md fallback generation on LLM error."""
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.side_effect = Exception("LLM error")

            synthesis = SynthesisResult("Test consensus", {"architectural_clarity": 0.7}, [], {})
            context = {
                "evolution_vector": {
                    "architectural_clarity": 0.5,
                    "risk_calibration": 0.5,
                    "long_term_coherence": 0.5,
                },
                "identity_anchors": {
                    "name": "Test",
                    "role": "Test",
                    "core": "Test",
                    "unresolved": ["Item 1"],
                },
                "stress_level": 0.3,
            }

            result = await dream_cycle._generate_identity_md(synthesis, context)

        assert "Identity State" in result
        assert "Test consensus" in result
        assert "Item 1" in result

    def test_fallback_identity_md(self, dream_cycle: DreamCycle) -> None:
        """Test fallback identity.md generation."""
        synthesis = SynthesisResult("Test consensus", {"architectural_clarity": 0.7}, [], {})
        context = {
            "evolution_vector": {
                "architectural_clarity": 0.5,
                "risk_calibration": 0.5,
                "long_term_coherence": 0.5,
            },
            "identity_anchors": {
                "name": "Test",
                "role": "Test",
                "core": "Test",
                "unresolved": ["Item 1"],
            },
            "stress_level": 0.3,
        }

        result = dream_cycle._fallback_identity_md(context, synthesis)

        assert "Identity State" in result
        assert "Architectural Clarity: 0.50" in result
        assert "Test" in result
        assert "Item 1" in result
        assert "Test consensus" in result

"""Integration tests for Identity service."""

import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from identity.bicameral import BicameralOrchestrator
from identity.config import IdentityConfig
from identity.dream import DreamCycle
from identity.mcp_server import create_mcp_server


class TestIdentityIntegration:
    """Integration tests for Identity service."""

    @pytest.fixture
    def temp_dir(self) -> Path:
        with tempfile.TemporaryDirectory() as tmpdir:
            yield Path(tmpdir)

    @pytest.fixture
    def config(self, temp_dir: Path) -> IdentityConfig:
        return IdentityConfig(
            soul_path=temp_dir / "identity" / "SOUL.md",
            dream_hour=5,
            consolidation_window_days=7,
            llm_gateway_url="http://localhost:8768/mcp",
            hindsight_url="http://localhost:8888",
            # Keep session-context writes inside the temp dir — tests must not
            # touch the live ~/.hermes/session_context (audit §3.2: mutable
            # state coupling).
            session_context_dir=temp_dir / "session_context",
        )

    @pytest.mark.asyncio
    async def test_full_dream_cycle_integration(self, config: IdentityConfig) -> None:
        """Test full dream cycle integration with mocked external services."""
        dream_cycle = DreamCycle(config)

        mock_llm_response = """PERSPECTIVE: Integration test perspective
RECOMMENDATIONS:
- Integration rec 1
- Integration rec 2
CONFIDENCE: 0.85
EVOLUTION_UPDATES:
  architectural_clarity: 0.75
  risk_calibration: 0.8
  long_term_coherence: 0.7"""

        # DreamCycle._collect_logs reads hindsight memories via POST recall
        # and expects {"results": [...]} (audit 2026-12-17: the old
        # GET->{"facts": [...]} mock no longer matches the implementation).
        mock_facts = [
            {"content": {"stress_level": 0.3, "coupling_type": "strategic_A_W"}},
            {"content": {"stress_level": 0.4, "coupling_type": "ethical_A_O"}},
        ]

        async def _fake_post(self, url, **kwargs):
            if "memories/recall" in str(url):
                return MagicMock(status_code=200, json=lambda: {"results": mock_facts})
            return MagicMock(status_code=200, json=lambda: {"ok": True})

        # Synthesis boundary: DreamCycle takes evolution_updates from
        # BicameralOrchestrator.run_deliberation (dream.py:287). Bicameral has
        # its own test module; here we mock the boundary and test the dream
        # cycle wiring (logs -> patterns -> soul persistence).
        synthesis = MagicMock()
        synthesis.consensus = "Integration synthesis"
        synthesis.evolution_updates = {
            "architectural_clarity": 0.75,
            "risk_calibration": 0.8,
            "long_term_coherence": 0.7,
        }
        synthesis.conflicts_resolved = []
        synthesis.voice_contributions = {}
        dream_cycle.bicameral.run_deliberation = AsyncMock(return_value=synthesis)

        with patch("identity.voices.base.MCPClient.call_tool", new_callable=AsyncMock) as mock_call:
            with patch("httpx.AsyncClient.post", new=_fake_post):
                with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
                    mock_get.return_value = MagicMock(status_code=200, json=lambda: {"ok": True})
                    mock_call.return_value = {"completion": mock_llm_response}

                    result = await dream_cycle.run_dream_cycle()

        assert result.logs_processed == 2
        assert result.patterns_found == 2
        assert result.soul_patches["architectural_clarity"] == 0.75

        soul_content = config.soul_path.read_text(encoding="utf-8")
        assert "architectural_clarity: 0.75" in soul_content

    @pytest.mark.asyncio
    async def test_mcp_tools_integration(self, config: IdentityConfig) -> None:
        """Test MCP tools integration."""
        with patch("identity.mcp_server.DreamCycle") as mock_dream_class:
            with patch("identity.mcp_server.SoulManager") as mock_soul_class:
                with patch("identity.mcp_server.BicameralOrchestrator") as mock_bicameral_class:
                    mock_dream = MagicMock()
                    mock_dream.run_dream_cycle = AsyncMock(
                        return_value=MagicMock(
                            logs_processed=5,
                            patterns_found=2,
                            hypotheses_generated=1,
                            soul_patches={"architectural_clarity": 0.6},
                            identity_md="# Identity\nTest",
                            synthesis=MagicMock(
                                consensus="Test consensus",
                                evolution_updates={"architectural_clarity": 0.6},
                                conflicts_resolved=[],
                                voice_contributions={},
                            ),
                        )
                    )
                    mock_dream_class.return_value = mock_dream

                    mock_soul = MagicMock()
                    mock_soul.load = MagicMock()
                    mock_soul.get_evolution_vector.return_value = {"architectural_clarity": 0.5}
                    mock_soul.get_identity_anchors.return_value = {"name": "Test"}
                    mock_soul_class.return_value = mock_soul

                    mock_bicameral = MagicMock()
                    mock_bicameral.run_deliberation = AsyncMock(
                        return_value=MagicMock(
                            consensus="Deliberation result",
                            evolution_updates={},
                            conflicts_resolved=[],
                            voice_contributions={},
                        )
                    )
                    mock_bicameral_class.return_value = mock_bicameral

                    # create_mcp_server is async — must be awaited (audit §3.2:
                    # 'coroutine' object has no attribute 'call_tool')
                    server = await create_mcp_server()

                    dream_result = await server.call_tool("run_dream_cycle", {})
                    assert dream_result.structured_content["logs_processed"] == 5

                    identity_result = await server.call_tool("get_identity", {})
                    assert (
                        identity_result.structured_content["evolution_vector"][
                            "architectural_clarity"
                        ]
                        == 0.5
                    )

                    deliberate_result = await server.call_tool(
                        "deliberate",
                        {
                            "directions": ["structure"],
                            "context": {},
                        },
                    )
                    assert (
                        deliberate_result.structured_content["consensus"] == "Deliberation result"
                    )

    @pytest.mark.asyncio
    async def test_soul_persistence_across_cycles(self, config: IdentityConfig) -> None:
        """Test that SOUL.md persists across multiple dream cycles."""
        dream_cycle = DreamCycle(config)

        mock_response = """PERSPECTIVE: Cycle 1
RECOMMENDATIONS:
- Rec 1
CONFIDENCE: 0.8
EVOLUTION_UPDATES:
  architectural_clarity: 0.6
  risk_calibration: 0.6"""

        # Same mock contract as test_full_dream_cycle_integration:
        # POST recall -> {"results": [...]} (audit 2026-12-17).
        async def _fake_post(self, url, **kwargs):
            if "memories/recall" in str(url):
                return MagicMock(status_code=200, json=lambda: {"results": []})
            return MagicMock(status_code=200, json=lambda: {"ok": True})

        # Synthesis boundary (dream.py:287): evolution updates flow from
        # bicameral.run_deliberation -> soul_manager.save(evolution_updates).
        def _synth(updates: dict) -> MagicMock:
            s = MagicMock()
            s.consensus = "synthesis"
            s.evolution_updates = updates
            s.conflicts_resolved = []
            s.voice_contributions = {}
            return s

        dream_cycle.bicameral.run_deliberation = AsyncMock(
            side_effect=[
                _synth({"architectural_clarity": 0.6, "risk_calibration": 0.6}),
                _synth({"architectural_clarity": 0.75, "long_term_coherence": 0.7}),
            ]
        )

        with patch("identity.voices.base.MCPClient.call_tool", new_callable=AsyncMock) as mock_call:
            with patch("httpx.AsyncClient.post", new=_fake_post):
                with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
                    mock_get.return_value = MagicMock(status_code=200, json=lambda: {"facts": []})
                    mock_call.return_value = {"completion": mock_response}

                    await dream_cycle.run_dream_cycle()

        soul_after_cycle1 = config.soul_path.read_text(encoding="utf-8")
        assert "architectural_clarity: 0.6" in soul_after_cycle1

        mock_response_2 = """PERSPECTIVE: Cycle 2
RECOMMENDATIONS:
- Rec 2
CONFIDENCE: 0.9
EVOLUTION_UPDATES:
  architectural_clarity: 0.75
  long_term_coherence: 0.7"""

        with patch("identity.voices.base.MCPClient.call_tool", new_callable=AsyncMock) as mock_call:
            with patch("httpx.AsyncClient.post", new=_fake_post):
                with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
                    mock_get.return_value = MagicMock(status_code=200, json=lambda: {"facts": []})
                    mock_call.return_value = {"completion": mock_response_2}

                    await dream_cycle.run_dream_cycle()

        soul_after_cycle2 = config.soul_path.read_text(encoding="utf-8")
        assert "architectural_clarity: 0.75" in soul_after_cycle2
        assert "long_term_coherence: 0.7" in soul_after_cycle2
        assert "risk_calibration: 0.6" in soul_after_cycle2

    @pytest.mark.asyncio
    async def test_bicameral_deliberation_integration(self, config: IdentityConfig) -> None:
        """Test bicameral deliberation with multiple voices."""
        from identity.voices import DeliberationResult

        orchestrator = BicameralOrchestrator(config)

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

        # Mock the voice instances directly in the orchestrator
        mock_tatsuya = AsyncMock()
        mock_tatsuya.return_value = DeliberationResult(
            voice_id="tatsuya",
            perspective="Strategic view",
            recommendations=["Plan architecture"],
            confidence=0.8,
            evolution_updates={"architectural_clarity": 0.7},
        )
        mock_miyuki = AsyncMock()
        mock_miyuki.return_value = DeliberationResult(
            voice_id="miyuki",
            perspective="Ethical view",
            recommendations=["Check ethics"],
            confidence=0.9,
            evolution_updates={"long_term_coherence": 0.8},
        )

        # Replace the voices in the orchestrator
        orchestrator._voices["tatsuya"].deliberate = mock_tatsuya
        orchestrator._voices["miyuki"].deliberate = mock_miyuki

        result = await orchestrator.run_deliberation(context, ["ethics"])

        assert "tatsuya" in result.voice_contributions
        assert "miyuki" in result.voice_contributions
        assert result.evolution_updates["architectural_clarity"] == 0.7
        assert result.evolution_updates["long_term_coherence"] == 0.8

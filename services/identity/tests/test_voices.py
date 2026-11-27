"""Unit tests for voice implementations."""

from unittest.mock import AsyncMock, patch

import pytest

from identity.config import IdentityConfig
from identity.voices import (
    BaseVoice,
    DeliberationResult,
    ErikaVoice,
    MikihikoVoice,
    MiyukiVoice,
    PixieVoice,
    TatsuyaVoice,
)


class TestBaseVoice:
    """Tests for BaseVoice abstract class."""

    def test_cannot_instantiate_abstract(self) -> None:
        """Test that BaseVoice cannot be instantiated directly."""
        with pytest.raises(TypeError):
            BaseVoice("test", "test", "test", "test", "http://test")


class TestVoiceImplementations:
    """Tests for concrete voice implementations."""

    @pytest.fixture
    def config(self) -> IdentityConfig:
        return IdentityConfig()

    @pytest.fixture
    def mock_llm_response(self) -> str:
        return """PERSPECTIVE: Test perspective
RECOMMENDATIONS:
- Recommendation 1
- Recommendation 2
CONFIDENCE: 0.8
EVOLUTION_UPDATES:
  architectural_clarity: 0.7
  risk_calibration: 0.6
  long_term_coherence: 0.8"""

    @pytest.fixture
    def context(self) -> dict:
        return {
            "evolution_vector": {
                "architectural_clarity": 0.5,
                "risk_calibration": 0.5,
                "long_term_coherence": 0.5,
            },
            "identity_anchors": {
                "name": "Test",
                "role": "Test Role",
                "core": "Test Core",
                "unresolved": [],
            },
            "recent_logs": [],
            "hypotheses": [],
            "stress_level": 0.3,
        }

    @pytest.mark.asyncio
    async def test_tatsuya_voice_deliberate(
        self,
        config: IdentityConfig,
        context: dict,
        mock_llm_response: str,
    ) -> None:
        """Test TatsuyaVoice deliberate method."""
        voice = TatsuyaVoice(config.llm_gateway_url)

        with patch.object(voice, "_call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = mock_llm_response

            result = await voice.deliberate(context)

        assert isinstance(result, DeliberationResult)
        assert result.voice_id == "tatsuya"
        assert result.perspective == "Test perspective"
        assert len(result.recommendations) == 2
        assert result.confidence == 0.8
        assert result.evolution_updates["architectural_clarity"] == 0.7

    @pytest.mark.asyncio
    async def test_miyuki_voice_deliberate(
        self,
        config: IdentityConfig,
        context: dict,
        mock_llm_response: str,
    ) -> None:
        """Test MiyukiVoice deliberate method."""
        voice = MiyukiVoice(config.llm_gateway_url)

        with patch.object(voice, "_call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = mock_llm_response

            result = await voice.deliberate(context)

        assert result.voice_id == "miyuki"
        assert voice.role.value == "ethical_A_O"

    @pytest.mark.asyncio
    async def test_erika_voice_deliberate(
        self,
        config: IdentityConfig,
        context: dict,
        mock_llm_response: str,
    ) -> None:
        """Test ErikaVoice deliberate method."""
        voice = ErikaVoice(config.llm_gateway_url)

        with patch.object(voice, "_call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = mock_llm_response

            result = await voice.deliberate(context)

        assert result.voice_id == "erika"
        assert voice.role.value == "tactical_A_W"

    @pytest.mark.asyncio
    async def test_mikihiko_voice_deliberate(
        self,
        config: IdentityConfig,
        context: dict,
        mock_llm_response: str,
    ) -> None:
        """Test MikihikoVoice deliberate method."""
        voice = MikihikoVoice(config.llm_gateway_url)

        with patch.object(voice, "_call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = mock_llm_response

            result = await voice.deliberate(context)

        assert result.voice_id == "mikihiko"
        assert voice.role.value == "pattern_A_W"

    @pytest.mark.asyncio
    async def test_pixie_voice_deliberate(
        self,
        config: IdentityConfig,
        context: dict,
        mock_llm_response: str,
    ) -> None:
        """Test PixieVoice deliberate method."""
        voice = PixieVoice(config.llm_gateway_url)

        with patch.object(voice, "_call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = mock_llm_response

            result = await voice.deliberate(context)

        assert result.voice_id == "pixie"
        assert voice.role.value == "exploratory_A_W"

    @pytest.mark.asyncio
    async def test_confidence_clamping(
        self,
        config: IdentityConfig,
        context: dict,
    ) -> None:
        """Test that confidence is clamped to [0, 1]."""
        voice = TatsuyaVoice(config.llm_gateway_url)

        high_confidence_response = """PERSPECTIVE: Test
RECOMMENDATIONS:
- Rec 1
CONFIDENCE: 1.5
EVOLUTION_UPDATES:
  architectural_clarity: 0.5"""

        with patch.object(voice, "_call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = high_confidence_response
            result = await voice.deliberate(context)

        assert result.confidence == 1.0

    @pytest.mark.asyncio
    async def test_evolution_updates_clamping(
        self,
        config: IdentityConfig,
        context: dict,
    ) -> None:
        """Test that evolution updates are clamped to [0, 1]."""
        voice = TatsuyaVoice(config.llm_gateway_url)

        clamped_response = """PERSPECTIVE: Test
RECOMMENDATIONS:
- Rec 1
CONFIDENCE: 0.8
EVOLUTION_UPDATES:
  architectural_clarity: 1.5
  risk_calibration: -0.2"""

        with patch.object(voice, "_call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = clamped_response
            result = await voice.deliberate(context)

        assert result.evolution_updates["architectural_clarity"] == 1.0
        assert result.evolution_updates["risk_calibration"] == 0.0

    def test_voice_properties(self, config: IdentityConfig) -> None:
        """Test voice properties are correctly set."""
        voices = {
            "tatsuya": TatsuyaVoice(config.llm_gateway_url),
            "miyuki": MiyukiVoice(config.llm_gateway_url),
            "erika": ErikaVoice(config.llm_gateway_url),
            "mikihiko": MikihikoVoice(config.llm_gateway_url),
            "pixie": PixieVoice(config.llm_gateway_url),
        }

        assert voices["tatsuya"].style == "analytical"
        assert voices["tatsuya"].model_type == "reasoning"
        assert voices["miyuki"].style == "ethical"
        assert voices["miyuki"].model_type == "reasoning"
        assert voices["erika"].style == "tactical"
        assert voices["erika"].model_type == "simple"
        assert voices["mikihiko"].style == "intuitive"
        assert voices["mikihiko"].model_type == "reasoning"
        assert voices["pixie"].style == "exploratory"
        assert voices["pixie"].model_type == "creative"

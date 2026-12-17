from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from prediction import (
    recall_for_replay,
    recall_predictions,
    retain_prediction,
)


class TestHindsightPrediction:
    @pytest.fixture
    def mock_client(self):
        return AsyncMock()

    @pytest.mark.asyncio
    async def test_retain_prediction(self, mock_client):
        mock_resp = MagicMock()
        mock_client.aretain_batch = AsyncMock(return_value=mock_resp)

        prediction = {
            "description": "User will attend meeting",
            "action": {"type": "meeting"},
        }

        result = await retain_prediction(
            hindsight_client=mock_client,
            bank_id="hermes",
            prediction=prediction,
            valence=0.8,
            arousal=0.5,
            clarity=0.9,
            confidence=0.7,
            risks=["schedule_conflict"],
            leading_motive="clan",
        )

        assert result is True
        mock_client.aretain_batch.assert_called_once()

        # Verify the call arguments
        call_args = mock_client.aretain_batch.call_args
        assert call_args.kwargs["bank_id"] == "hermes"
        items = call_args.kwargs["items"]
        assert len(items) == 1
        item = items[0]
        assert "Prediction: User will attend meeting" in item["content"]
        assert "Valence: 0.800" in item["content"]
        assert "Risks: schedule_conflict" in item["content"]
        assert "Leading motive: clan" in item["content"]
        assert "prediction" in item["tags"]
        assert "forward_model" in item["tags"]
        assert "autonomous_tick" in item["tags"]
        assert "clan" in item["tags"]

    @pytest.mark.asyncio
    async def test_retain_prediction_minimal(self, mock_client):
        mock_resp = MagicMock()
        mock_client.aretain_batch = AsyncMock(return_value=mock_resp)

        prediction = {"description": "Minimal prediction"}

        result = await retain_prediction(
            hindsight_client=mock_client,
            bank_id="hermes",
            prediction=prediction,
            valence=0.0,
            arousal=0.0,
            clarity=0.0,
            confidence=0.0,
        )

        assert result is True
        call_args = mock_client.aretain_batch.call_args
        item = call_args.kwargs["items"][0]
        assert "clan" not in item["tags"]  # No leading motive
        assert "prediction" in item["tags"]

    @pytest.mark.asyncio
    async def test_retain_prediction_fails(self, mock_client):
        mock_client.aretain_batch = AsyncMock(side_effect=Exception("Hindsight error"))

        prediction = {"description": "Fail prediction"}

        result = await retain_prediction(
            hindsight_client=mock_client,
            bank_id="hermes",
            prediction=prediction,
            valence=0.5,
            arousal=0.5,
            clarity=0.5,
            confidence=0.5,
        )

        assert result is False

    @pytest.mark.asyncio
    async def test_recall_predictions(self, mock_client):
        # Mock Hindsight recall response
        mock_result1 = MagicMock()
        mock_result1.text = "Prediction: User will attend meeting\nValence: 0.8\nArousal: 0.5\nClarity: 0.9\nConfidence: 0.7"
        mock_result1.occurred_start = "2026-01-15T10:00:00Z"
        mock_result1.metadata = {
            "valence": "0.8",
            "arousal": "0.5",
            "clarity": "0.9",
            "confidence": "0.7",
            "risks": "schedule_conflict",
            "leading_motive": "clan",
        }

        mock_result2 = MagicMock()
        mock_result2.text = "Prediction: User will skip workout\nValence: -0.3\nArousal: 0.2\nClarity: 0.6\nConfidence: 0.5"
        mock_result2.occurred_start = "2026-01-15T11:00:00Z"
        mock_result2.metadata = {
            "valence": "-0.3",
            "arousal": "0.2",
            "clarity": "0.6",
            "confidence": "0.5",
            "risks": "",
            "leading_motive": "leo",
        }

        mock_resp = MagicMock()
        mock_resp.results = [mock_result1, mock_result2]
        mock_client.arecall = AsyncMock(return_value=mock_resp)

        predictions = await recall_predictions(
            hindsight_client=mock_client,
            bank_id="hermes",
            query="meeting",
            limit=10,
            leading_motive="clan",
        )

        assert len(predictions) == 2
        assert predictions[0]["valence"] == 0.8
        assert predictions[0]["leading_motive"] == "clan"
        assert predictions[1]["valence"] == -0.3
        assert predictions[1]["leading_motive"] == "leo"

    @pytest.mark.asyncio
    async def test_recall_predictions_empty(self, mock_client):
        mock_resp = MagicMock()
        mock_resp.results = []
        mock_client.arecall = AsyncMock(return_value=mock_resp)

        predictions = await recall_predictions(
            hindsight_client=mock_client,
            bank_id="hermes",
            query="nonexistent",
        )

        assert predictions == []

    @pytest.mark.asyncio
    async def test_recall_predictions_fails(self, mock_client):
        mock_client.arecall = AsyncMock(side_effect=Exception("Recall failed"))

        predictions = await recall_predictions(
            hindsight_client=mock_client,
            bank_id="hermes",
        )

        assert predictions == []

    @pytest.mark.asyncio
    async def test_recall_for_replay(self, mock_client):
        mock_result = MagicMock()
        mock_result.text = '{"state": {"valence": 0.1}, "action": {"type": "speak"}, "next_state": {"valence": 0.3}, "reward": 0.5}'
        mock_result.occurred_start = "2026-01-15T10:00:00Z"
        mock_result.metadata = {
            "state": '{"valence": 0.1, "arousal": 0.2}',
            "action": '{"type": "speak", "content": "Hello"}',
            "next_state": '{"valence": 0.3, "arousal": 0.4}',
            "reward": "0.5",
            "valence": "0.3",
            "arousal": "0.4",
            "clarity": "0.8",
        }

        mock_resp = MagicMock()
        mock_resp.results = [mock_result]
        mock_client.arecall = AsyncMock(return_value=mock_resp)

        transitions = await recall_for_replay(
            hindsight_client=mock_client,
            bank_id="hermes",
            limit=100,
        )

        assert len(transitions) == 1
        assert transitions[0]["reward"] == 0.5
        assert transitions[0]["valence"] == 0.3

    @pytest.mark.asyncio
    async def test_recall_for_replay_empty(self, mock_client):
        mock_resp = MagicMock()
        mock_resp.results = []
        mock_client.arecall = AsyncMock(return_value=mock_resp)

        transitions = await recall_for_replay(
            hindsight_client=mock_client,
            bank_id="hermes",
        )

        assert transitions == []

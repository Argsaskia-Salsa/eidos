"""Prediction retain/recall for Hindsight integration with predict-learn."""

import logging
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)


def _build_prediction_content(
    prediction: dict[str, Any],
    valence: float,
    arousal: float,
    clarity: float,
    confidence: float,
    risks: list[str] | None = None,
    leading_motive: str | None = None,
) -> str:
    parts = [
        f"Prediction: {prediction.get('description', 'Unknown')}",
        f"Valence: {valence:.3f}",
        f"Arousal: {arousal:.3f}",
        f"Clarity: {clarity:.3f}",
        f"Confidence: {confidence:.3f}",
    ]
    if risks:
        parts.append(f"Risks: {', '.join(risks)}")
    if leading_motive:
        parts.append(f"Leading motive: {leading_motive}")
    return "\n".join(parts)


def _build_prediction_tags(leading_motive: str | None = None) -> list[str]:
    tags = ["prediction", "forward_model", "autonomous_tick"]
    if leading_motive:
        tags.append(leading_motive)
    return tags


async def retain_prediction(
    hindsight_client: Any,
    bank_id: str,
    prediction: dict[str, Any],
    valence: float,
    arousal: float,
    clarity: float,
    confidence: float,
    risks: list[str] | None = None,
    leading_motive: str | None = None,
    occurred_at: datetime | None = None,
    metadata: dict[str, str] | None = None,
    document_id: str | None = None,
) -> bool:
    """
    Retain a prediction to Hindsight with prediction-specific tags.

    Args:
        hindsight_client: Hindsight client instance
        bank_id: Hindsight bank ID
        prediction: Prediction dict with 'description', 'action', etc.
        valence: Predicted valence (-1 to 1)
        arousal: Predicted arousal (0 to 1)
        clarity: Predicted clarity (0 to 1)
        confidence: Prediction confidence (0 to 1)
        risks: List of risk strings
        leading_motive: Leading motive string
        occurred_at: When the prediction was made (default: now)
        metadata: Additional metadata
        document_id: Optional document ID for Hindsight

    Returns:
        True if successful
    """
    try:
        content = _build_prediction_content(
            prediction, valence, arousal, clarity, confidence, risks, leading_motive
        )
        tags = _build_prediction_tags(leading_motive)
        meta = metadata or {}
        meta.update({
            "type": "prediction",
            "valence": str(valence),
            "arousal": str(arousal),
            "clarity": str(clarity),
            "confidence": str(confidence),
        })
        if risks:
            meta["risks"] = ",".join(risks)
        if leading_motive:
            meta["leading_motive"] = leading_motive

        item = {
            "content": content,
            "metadata": meta,
            "timestamp": (occurred_at or datetime.now(UTC)).isoformat(),
            "tags": tags,
        }
        if document_id:
            item["document_id"] = document_id

        await hindsight_client.aretain_batch(
            bank_id=bank_id,
            items=[item],
            retain_async=True,
        )
        logger.debug("Prediction retained to Hindsight")
        return True
    except Exception as e:
        logger.warning(f"Failed to retain prediction: {e}")
        return False


async def recall_predictions(
    hindsight_client: Any,
    bank_id: str,
    query: str = "",
    limit: int = 10,
    leading_motive: str | None = None,
    budget: str = "mid",
) -> list[dict[str, Any]]:
    """
    Recall predictions from Hindsight.

    Args:
        hindsight_client: Hindsight client instance
        bank_id: Hindsight bank ID
        query: Search query
        limit: Maximum number of results
        leading_motive: Filter by leading motive
        budget: Recall budget (low/mid/high)

    Returns:
        List of prediction dicts
    """
    tags = ["prediction"]
    if leading_motive:
        tags.append(leading_motive)

    try:
        resp = await hindsight_client.arecall(
            bank_id=bank_id,
            query=query,
            budget=budget,
            max_tokens=limit * 500,
            tags=tags,
            tags_match="all",
        )
        results = resp.results or []
        predictions = []
        for r in results[:limit]:
            meta = getattr(r, "metadata", {}) or {}
            predictions.append({
                "content": r.text,
                "occurred_at": getattr(r, "occurred_start", None)
                    or getattr(r, "occurred_end", None)
                    or getattr(r, "mentioned_at", None),
                "valence": float(meta.get("valence", 0)),
                "arousal": float(meta.get("arousal", 0)),
                "clarity": float(meta.get("clarity", 0)),
                "confidence": float(meta.get("confidence", 0)),
                "risks": meta.get("risks", "").split(",") if meta.get("risks") else [],
                "leading_motive": meta.get("leading_motive"),
                "metadata": meta,
            })
        return predictions
    except Exception as e:
        logger.warning(f"Failed to recall predictions: {e}")
        return []


async def recall_for_replay(
    hindsight_client: Any,
    bank_id: str,
    limit: int = 100,
    budget: str = "mid",
) -> list[dict[str, Any]]:
    """
    Recall transitions for forward model replay.

    Returns transitions with (state, action, next_state, reward) format
    suitable for training the forward model.

    Args:
        hindsight_client: Hindsight client instance
        bank_id: Hindsight bank ID
        limit: Maximum number of transitions
        budget: Recall budget

    Returns:
        List of transition dicts
    """
    tags = ["forward_model", "autonomous_tick"]

    try:
        resp = await hindsight_client.arecall(
            bank_id=bank_id,
            query="forward model transition state action",
            budget=budget,
            max_tokens=limit * 500,
            tags=tags,
            tags_match="any",
        )
        results = resp.results or []
        transitions = []
        for r in results[:limit]:
            meta = getattr(r, "metadata", {}) or {}
            transitions.append({
                "state": meta.get("state", {}),
                "action": meta.get("action", {}),
                "next_state": meta.get("next_state", {}),
                "reward": float(meta.get("reward", 0)),
                "valence": float(meta.get("valence", 0)),
                "arousal": float(meta.get("arousal", 0)),
                "clarity": float(meta.get("clarity", 0)),
                "occurred_at": getattr(r, "occurred_start", None)
                    or getattr(r, "occurred_end", None)
                    or getattr(r, "mentioned_at", None),
            })
        return transitions
    except Exception as e:
        logger.warning(f"Failed to recall for replay: {e}")
        return []

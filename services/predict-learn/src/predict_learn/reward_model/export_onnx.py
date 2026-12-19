"""ONNX export for the embedded surgery reward model.

Ported from coupling-architecture ``reward_model_surgery/export_onnx.py``
(Phase 1.6) per Captain Decision #1 (Option B), card t_b4c611e5.

``onnx`` is an OPTIONAL dependency of predict-learn: the export path fails
loudly with install guidance when it is missing (loud-fail contract, mirroring
the paperbench migration decision from card t_fc788b5c).

Usage::

    python -m predict_learn.reward_model.export_onnx \
        --model-path ckpt/reward_model.pt --output-path ckpt/reward_model.onnx
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import torch

from predict_learn.reward_model.model import RewardModelSurgery

logger = logging.getLogger(__name__)

# Fixed output tuple order of the exported ONNX graph.
ONNX_OUTPUT_NAMES = [
    "encoded",
    "subjectivity_valence",
    "subjectivity_arousal",
    "subjectivity_clarity",
    "conflict_quality",
    "conflict_type_logits",
    "conflict_voice_alignments",
    "viability_survival",
    "viability_risk_factors",
    "viability_time_critical",
    "viability_logits",
]


def _require_onnx() -> None:
    """Fail loudly when the optional ``onnx`` package is unavailable."""
    try:
        import onnx  # noqa: F401
    except ImportError as exc:  # pragma: no cover - exercised via sys.modules patch
        raise RuntimeError(
            "ONNX export requires the optional 'onnx' package. "
            "Install it with: uv pip install onnx (predict-learn environment)."
        ) from exc


class ONNXWrapper(torch.nn.Module):
    """Flattens the three head outputs into a fixed 11-tensor tuple.

    Deviation from source (bug fix): the voice-alignments placeholder is
    sized to the actual batch (``[batch, max_voices]``) instead of the
    hardcoded ``[1, 5]``, which mismatched other outputs for batch > 1.
    """

    def __init__(self, model: RewardModelSurgery):
        super().__init__()
        self.model = model

    def forward(self, hidden_states: torch.Tensor, attention_mask: torch.Tensor):
        outputs = self.model(hidden_states, attention_mask)
        batch_size = hidden_states.shape[0]
        return (
            outputs["encoded"],
            outputs["subjectivity"]["valence"],
            outputs["subjectivity"]["arousal"],
            outputs["subjectivity"]["clarity"],
            outputs["conflict"]["synthesis_quality"],
            outputs["conflict"]["synthesis_type_logits"],
            outputs["conflict"].get("voice_alignments", torch.zeros(batch_size, 5)),
            outputs["viability"]["survival_probability"],
            outputs["viability"]["risk_factors"],
            outputs["viability"]["time_to_critical_hours"],
            outputs["viability"]["viability_logits"],
        )


def export_onnx(
    model_path: str,
    output_path: str,
    hidden_size: int = 768,
    seq_len: int = 128,
    opset_version: int = 17,
    use_v2_subjectivity: bool = False,
) -> None:
    """Export a trained RewardModelSurgery checkpoint to ONNX.

    Args:
        model_path: path to a PyTorch checkpoint (``.pt``) containing either a
            bare state dict or a dict with ``model_state_dict``. Local trusted
            checkpoints only (loaded with ``weights_only=False``).
        output_path: destination ``.onnx`` path.
        hidden_size: hidden size of the model.
        seq_len: dummy sequence length for the export trace.
        opset_version: ONNX opset version.
        use_v2_subjectivity: accepted for CLI parity; export always uses the
            standard head (source behavior — V2's dual-output heads are not
            part of the frozen ONNX contract).
    """
    _require_onnx()

    logger.info(f"Loading model from {model_path}")

    # Load model
    model = RewardModelSurgery(
        hidden_size=hidden_size,
        use_v2_subjectivity=False,  # ONNX export needs the standard head
    )

    checkpoint = torch.load(model_path, map_location="cpu", weights_only=False)
    if isinstance(checkpoint, dict) and "model_state_dict" in checkpoint:
        model.load_state_dict(checkpoint["model_state_dict"])
    else:
        model.load_state_dict(checkpoint)

    model.eval()

    # Create dummy inputs
    batch_size = 1
    dummy_hidden = torch.randn(batch_size, seq_len, hidden_size)
    dummy_mask = torch.ones(batch_size, seq_len)

    # Dynamic axes for batch and sequence length
    dynamic_axes = {
        "hidden_states": {0: "batch", 1: "sequence"},
        "attention_mask": {0: "batch", 1: "sequence"},
        "encoded": {0: "batch", 1: "sequence"},
        "subjectivity_valence": {0: "batch"},
        "subjectivity_arousal": {0: "batch"},
        "subjectivity_clarity": {0: "batch"},
        "conflict_quality": {0: "batch"},
        "conflict_type_logits": {0: "batch"},
        "conflict_voice_alignments": {0: "batch", 1: "voices"},
        "viability_survival": {0: "batch"},
        "viability_risk_factors": {0: "batch"},
        "viability_time_critical": {0: "batch"},
        "viability_logits": {0: "batch"},
    }

    wrapper = ONNXWrapper(model)

    logger.info(f"Exporting to ONNX: {output_path}")
    torch.onnx.export(
        wrapper,
        (dummy_hidden, dummy_mask),
        output_path,
        export_params=True,
        opset_version=opset_version,
        do_constant_folding=True,
        input_names=["hidden_states", "attention_mask"],
        output_names=list(ONNX_OUTPUT_NAMES),
        dynamic_axes=dynamic_axes,
        verbose=False,
    )

    logger.info(f"ONNX model exported to {output_path}")

    # Verify
    import onnx

    onnx_model = onnx.load(output_path)
    onnx.checker.check_model(onnx_model)
    logger.info("ONNX model verified successfully")


def main() -> None:
    """ONNX export CLI entry point."""
    parser = argparse.ArgumentParser(description="Export Reward Model Surgery to ONNX")
    parser.add_argument("--model-path", type=str, required=True, help="Path to PyTorch checkpoint")
    parser.add_argument("--output-path", type=str, required=True, help="Output ONNX path")
    parser.add_argument("--hidden-size", type=int, default=768, help="Hidden size")
    parser.add_argument("--seq-len", type=int, default=128, help="Sequence length")
    parser.add_argument("--opset", type=int, default=17, help="ONNX opset version")
    parser.add_argument(
        "--use-v2-subjectivity", action="store_true", help="Use V2 subjectivity head"
    )

    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

    export_onnx(
        model_path=args.model_path,
        output_path=args.output_path,
        hidden_size=args.hidden_size,
        seq_len=args.seq_len,
        opset_version=args.opset,
        use_v2_subjectivity=args.use_v2_subjectivity,
    )


if __name__ == "__main__":
    main()
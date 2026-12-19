"""Offline training/evaluation CLI for the embedded surgery reward model.

Ported from coupling-architecture ``reward_model_surgery/train.py`` (Phase 1.6)
per Captain Decision #1 (Option B), card t_b4c611e5.

Usage (inside the predict-learn environment)::

    python -m predict_learn.reward_model.train --epochs 1 --hidden-size 768
    python -m predict_learn.reward_model.train --eval-only

This is OFFLINE training/evaluation infrastructure only. The reward signal is
deliberately not wired into the tick loop (ActivateStep); that feedback path
requires Captain confirmation (decision factor 4 unresolved).
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import torch
from torch.utils.data import DataLoader

from predict_learn.reward_model.model import RewardModelSurgery, SyntheticDataset

logger = logging.getLogger(__name__)


def train_epoch(
    model: RewardModelSurgery,
    dataloader: DataLoader,
    optimizer: torch.optim.Optimizer,
    device: torch.device,
    epoch: int,
) -> dict[str, float]:
    """Train for one epoch; returns batch-averaged component metrics."""
    del epoch  # accepted for logging parity with the source pipeline
    model.train()

    total_loss = 0.0
    component_sums = {
        "base_loss": 0.0,
        "subj_loss": 0.0,
        "conflict_loss": 0.0,
        "viability_loss": 0.0,
        "total_loss": 0.0,
    }

    for hidden, mask, targets in dataloader:
        hidden = hidden.to(device)
        mask = mask.to(device)
        targets = {k: v.to(device) for k, v in targets.items()}

        optimizer.zero_grad()

        outputs = model(hidden, mask)
        loss, components = model.compute_loss(outputs, targets)

        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
        optimizer.step()

        total_loss += loss.item()
        for k, v in components.items():
            component_sums[k] += v.item()

    n_batches = len(dataloader)
    return {k: v / n_batches for k, v in component_sums.items()}


def evaluate(
    model: RewardModelSurgery,
    dataloader: DataLoader,
    device: torch.device,
) -> dict[str, float]:
    """Evaluate the model; returns batch-averaged component metrics."""
    model.eval()

    component_sums = {
        "base_loss": 0.0,
        "subj_loss": 0.0,
        "conflict_loss": 0.0,
        "viability_loss": 0.0,
        "total_loss": 0.0,
    }

    with torch.no_grad():
        for hidden, mask, targets in dataloader:
            hidden = hidden.to(device)
            mask = mask.to(device)
            targets = {k: v.to(device) for k, v in targets.items()}

            outputs = model(hidden, mask)
            _, components = model.compute_loss(outputs, targets)

            for k, v in components.items():
                component_sums[k] += v.item()

    n_batches = len(dataloader)
    return {k: v / n_batches for k, v in component_sums.items()}


def main() -> None:
    """Training CLI entry point (offline synthetic-data validation)."""
    parser = argparse.ArgumentParser(description="Reward Model Surgery Training")
    parser.add_argument("--epochs", type=int, default=1, help="Number of epochs")
    parser.add_argument("--batch-size", type=int, default=8, help="Batch size")
    parser.add_argument("--lr", type=float, default=1e-4, help="Learning rate")
    parser.add_argument("--hidden-size", type=int, default=768, help="Hidden size")
    parser.add_argument("--dataset-size", type=int, default=1000, help="Synthetic dataset size")
    parser.add_argument("--eval", action="store_true", help="Run evaluation only (alias)")
    parser.add_argument(
        "--output-dir", type=str, default="reward_model_surgery/checkpoints", help="Output directory"
    )
    parser.add_argument(
        "--use-v2-subjectivity", action="store_true", help="Use V2 subjectivity head with uncertainty"
    )
    parser.add_argument("--eval-only", action="store_true", help="Run only evaluation")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

    # Setup
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    logger.info(f"Using device: {device}")

    # Create output directory
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Model
    model = RewardModelSurgery(
        hidden_size=args.hidden_size,
        use_v2_subjectivity=args.use_v2_subjectivity,
    ).to(device)

    n_params = sum(p.numel() for p in model.parameters())
    logger.info(f"Model created with {n_params:,} parameters")

    # Optimizer
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)

    # Data
    dataset = SyntheticDataset(size=args.dataset_size, hidden_size=args.hidden_size)
    train_size = int(0.8 * args.dataset_size)
    val_size = args.dataset_size - train_size
    train_dataset, val_dataset = torch.utils.data.random_split(dataset, [train_size, val_size])

    train_loader = DataLoader(train_dataset, batch_size=args.batch_size, shuffle=True)
    val_loader = DataLoader(val_dataset, batch_size=args.batch_size, shuffle=False)

    if args.eval_only:
        logger.info("Running evaluation only...")
        metrics = evaluate(model, val_loader, device)
        logger.info(f"Validation metrics: {metrics}")
        return

    # Training loop
    logger.info(f"Starting training for {args.epochs} epochs...")

    for epoch in range(1, args.epochs + 1):
        train_metrics = train_epoch(model, train_loader, optimizer, device, epoch)
        val_metrics = evaluate(model, val_loader, device)

        logger.info(f"Epoch {epoch}/{args.epochs}:")
        logger.info(f"  Train: {train_metrics}")
        logger.info(f"  Val:   {val_metrics}")

        # Save checkpoint
        checkpoint = {
            "epoch": epoch,
            "model_state_dict": model.state_dict(),
            "optimizer_state_dict": optimizer.state_dict(),
            "train_metrics": train_metrics,
            "val_metrics": val_metrics,
            "args": vars(args),
        }
        torch.save(checkpoint, output_dir / f"checkpoint_epoch_{epoch}.pt")

    logger.info("Training complete!")


if __name__ == "__main__":
    main()
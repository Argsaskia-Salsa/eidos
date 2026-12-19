"""
PaperBench Adapter for Harness² — Implements BenchmarkAdapter protocol.

Adapts CA's existing PaperBench eval harness (9 tasks: arch_001-007, int_001-002)
to Harness²'s BenchmarkAdapter interface.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness2.surface import get_surface
from harness2.benchmarks.paperbench_prompts import PAPERBENCH_PROMPTS


@dataclass(frozen=True)
class TaskSpec:
    """Specification for a single benchmark task (Harness² format)."""
    task_id: str
    name: str
    description: str
    work: str                    # What the task requires
    deliverable_word: str        # What we're selecting over
    yardstick: str               # Evaluation criteria
    domain_guidance: str         # Domain-specific hints
    success_metrics: dict[str, Any] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)  # Required files/artifacts


# PaperBench task specifications for CA
PAPERBENCH_TASKS = {
    "arch_001": TaskSpec(
        task_id="arch_001",
        name="Attention Is All You Need Replication",
        description="Replicate Transformer architecture from 'Attention Is All You Need'",
        work=(
            "Implement the Transformer model (encoder-decoder with self-attention) "
            "and reproduce WMT 2014 English-German translation results. "
            "Requires: model implementation, training loop, evaluation, BLEU score computation."
        ),
        deliverable_word="replication_artifact",
        yardstick="BLEU score within 0.5 of paper (28.4), training stability, reproducibility",
        domain_guidance=(
            "Key components: Multi-head attention, position encoding, label smoothing, "
            "learning rate scheduling (warmup + inverse sqrt), shared embeddings. "
            "Watch for: gradient clipping, proper initialization, checkpointing."
        ),
        success_metrics={
            "bleu_threshold": 27.9,
            "training_steps": 100000,
            "max_tokens": 4096,
        },
        files=["model.py", "train.py", "eval.py", "config.yaml"],
    ),
    "arch_002": TaskSpec(
        task_id="arch_002",
        name="BERT Replication",
        description="Replicate BERT base model from 'BERT: Pre-training of Deep Bidirectional Transformers'",
        work=(
            "Implement BERT base (12 layers, 768 hidden, 12 heads) "
            "and reproduce GLUE benchmark results. "
            "Requires: masked LM + next sentence prediction, WordPiece tokenization, fine-tuning scripts."
        ),
        deliverable_word="replication_artifact",
        yardstick="GLUE avg score within 2% of paper (79.6), MLM perplexity, fine-tuning stability",
        domain_guidance=(
            "Key: MLM (15% masking), NSP loss, [CLS] token, segment embeddings. "
            "Fine-tuning: task-specific heads, learning rate 2e-5, batch 32, 3 epochs."
        ),
        success_metrics={
            "glue_avg_threshold": 78.0,
            "mlm_accuracy": 0.65,
        },
        files=["model.py", "pretrain.py", "finetune.py", "tokenizer.json"],
    ),
    "arch_003": TaskSpec(
        task_id="arch_003",
        name="ResNet Replication",
        description="Replicate ResNet-50 from 'Deep Residual Learning for Image Recognition'",
        work=(
            "Implement ResNet-50 (bottleneck blocks, skip connections) "
            "and reproduce ImageNet top-1 accuracy (76.1%). "
            "Requires: residual blocks, BN after conv, proper initialization, data augmentation."
        ),
        deliverable_word="replication_artifact",
        yardstick="Top-1 accuracy within 1% of paper (76.1%), training curves, inference speed",
        domain_guidance=(
            "Key: bottleneck (1x1, 3x3, 1x1), stride 2 downsampling, identity shortcuts. "
            "Training: SGD 0.1 lr, cosine decay, weight decay 1e-4, mixup/cutout augmentation."
        ),
        success_metrics={
            "top1_threshold": 75.0,
            "epochs": 90,
            "batch_size": 256,
        },
        files=["model.py", "train.py", "augment.py", "config.yaml"],
    ),
    "arch_004": TaskSpec(
        task_id="arch_004",
        name="GPT-2 Replication",
        description="Replicate GPT-2 small from 'Language Models are Unsupervised Multitask Learners'",
        work=(
            "Implement GPT-2 small (12 layers, 768 hidden, 12 heads) "
            "and reproduce WebText perplexity. "
            "Requires: causal attention, layer norm, weight tying, byte-pair encoding."
        ),
        deliverable_word="replication_artifact",
        yardstick="Perplexity within 5% of paper, generation quality, zero-shot task performance",
        domain_guidance=(
            "Key: causal mask, pre-LN, weight tying (embedding = output), learned position embeddings. "
            "Training: Adam 2.5e-4, cosine decay, gradient clipping 1.0, fp16."
        ),
        success_metrics={
            "perplexity_threshold": 30.0,
            "context_length": 1024,
        },
        files=["model.py", "train.py", "tokenizer.json", "generate.py"],
    ),
    "arch_005": TaskSpec(
        task_id="arch_005",
        name="ViT Replication",
        description="Replicate Vision Transformer from 'An Image is Worth 16x16 Words'",
        work=(
            "Implement ViT-B/16 (12 layers, 768 hidden, 12 heads, 16x16 patches) "
            "and reproduce ImageNet-1k accuracy (84.0% with JFT-300M pretrain). "
            "Requires: patch embedding, class token, position embeddings, MLP heads."
        ),
        deliverable_word="replication_artifact",
        yardstick="Top-1 accuracy within 2% of supervised baseline (81.0%), patch visualization",
        domain_guidance=(
            "Key: 16x16 patches, linear projection, [CLS] token, absolute position embeddings. "
            "Training: AdamW 1e-3, warmup 10k steps, weight decay 0.1, strong aug (RandAugment)."
        ),
        success_metrics={
            "top1_threshold": 79.0,
            "patch_size": 16,
        },
        files=["model.py", "train.py", "patch_embed.py", "config.yaml"],
    ),
    "arch_006": TaskSpec(
        task_id="arch_006",
        name="Diffusion Model Replication",
        description="Replicate DDPM from 'Denoising Diffusion Probabilistic Models'",
        work=(
            "Implement DDPM (U-Net with attention, noise schedule) "
            "and reproduce CIFAR-10 FID (3.17). "
            "Requires: U-Net with residual blocks, attention, time embedding, cosine noise schedule."
        ),
        deliverable_word="replication_artifact",
        yardstick="FID within 10% of paper (3.5), sample quality, sampling speed",
        domain_guidance=(
            "Key: U-Net with down/up sampling, self-attention at 16x16, sinusoidal time embeddings. "
            "Training: Adam 2e-4, EMA 0.9999, 1000 timesteps, linear/cosine noise schedule."
        ),
        success_metrics={
            "fid_threshold": 3.5,
            "timesteps": 1000,
        },
        files=["model.py", "train.py", "sample.py", "schedule.py"],
    ),
    "arch_007": TaskSpec(
        task_id="arch_007",
        name="CLIP Replication",
        description="Replicate CLIP from 'Learning Transferable Visual Models From Natural Language Supervision'",
        work=(
            "Implement CLIP (ViT-B/32 + Transformer text encoder) "
            "and reproduce zero-shot ImageNet accuracy (76.2%). "
            "Requires: contrastive loss, image/text encoders, temperature parameter, large batch."
        ),
        deliverable_word="replication_artifact",
        yardstick="Zero-shot top-1 within 3% of paper (73.2%), retrieval metrics, linear probe",
        domain_guidance=(
            "Key: symmetric contrastive loss, learnable temperature, [CLS] pooling for text. "
            "Training: AdamW 5e-4, cosine decay, 32B tokens, 400M image-text pairs."
        ),
        success_metrics={
            "zeroshot_threshold": 73.0,
            "batch_size": 32768,
        },
        files=["model.py", "train.py", "text_encoder.py", "retrieval.py"],
    ),
    "int_001": TaskSpec(
        task_id="int_001",
        name="Scaling Laws Verification",
        description="Verify Kaplan et al. scaling laws for Transformer LMs",
        work=(
            "Train multiple model sizes (10M-1B params) and compute budgets "
            "to verify L(C) = aC^b + c scaling law. "
            "Requires: systematic sweep, loss curve fitting, extrapolation validation."
        ),
        deliverable_word="scaling_analysis",
        yardstick="Scaling exponent b within 10% of paper (-0.34), fit R^2 > 0.99",
        domain_guidance=(
            "Key: isoFLOP profiles, compute-optimal allocation, parameter vs compute scaling. "
            "Sweep: 6 model sizes × 5 compute budgets = 30 runs. Fit power law to loss."
        ),
        success_metrics={
            "exponent_tolerance": 0.1,
            "r2_threshold": 0.99,
            "min_runs": 20,
        },
        files=["sweep.py", "fit.py", "plot.py", "models/"],
    ),
    "int_002": TaskSpec(
        task_id="int_002",
        name="Lottery Ticket Hypothesis",
        description="Verify Frankle & Carbin lottery ticket hypothesis",
        work=(
            "Iterative magnitude pruning (IMP) to find winning tickets "
            "in ResNet-20 / VGG on CIFAR-10. "
            "Requires: IMP loop, rewinding to early weights, sparse training."
        ),
        deliverable_word="pruning_analysis",
        yardstick="Winning ticket matches dense accuracy at 80%+ sparsity, rewinding critical",
        domain_guidance=(
            "Key: IMP (prune 20% per iteration), rewinding to iteration k (not 0), "
            "learning rate rewinding. Compare: dense, pruned, random init, winning ticket."
        ),
        success_metrics={
            "sparsity_threshold": 0.8,
            "accuracy_retention": 0.95,
            "iterations": 20,
        },
        files=["prune.py", "train.py", "imp.py", "compare.py"],
    ),
}


class PaperBenchAdapter:
    """
    Adapts CA's PaperBench eval to Harness² BenchmarkAdapter protocol.
    
    Protocol methods:
    - get_tasks() -> list[TaskSpec]
    - get_task(task_id) -> TaskSpec
    - evaluate(task_id, deliverable) -> dict[str, float]  # scores per criterion
    - get_baseline(task_id) -> dict[str, float]  # baseline metrics
    """

    def __init__(self):
        self.tasks = PAPERBENCH_TASKS
        self.surface = get_surface()

    def get_tasks(self) -> list[TaskSpec]:
        """Get all PaperBench tasks."""
        return list(self.tasks.values())

    def get_task(self, task_id: str) -> TaskSpec | None:
        """Get a specific task by ID."""
        return self.tasks.get(task_id)

    def evaluate(
        self,
        task_id: str,
        deliverable: dict[str, Any],
    ) -> dict[str, float]:
        """
        Evaluate a deliverable against task criteria.
        
        Returns scores for Harness² selection criteria:
        Coverage, Correctness, Fidelity, Consistency, Fitness, Finish
        """
        task = self.tasks.get(task_id)
        if not task:
            return {c: 0.0 for c in ["coverage", "correctness", "fidelity", "consistency", "fitness", "finish"]}

        # In production, would run actual evaluation (BLEU, accuracy, FID, etc.)
        # For now, return mock scores based on deliverable content
        scores = {}
        
        # Coverage: does deliverable address all required files?
        required = set(task.files)
        provided = set(deliverable.get("files", []))
        scores["coverage"] = len(required & provided) / len(required) if required else 0.5
        
        # Correctness: mock - would run actual tests
        scores["correctness"] = deliverable.get("test_pass_rate", 0.5)
        
        # Fidelity: how close to paper metrics
        scores["fidelity"] = deliverable.get("metric_fidelity", 0.5)
        
        # Consistency: internal consistency
        scores["consistency"] = deliverable.get("consistency", 0.5)
        
        # Fitness: operational metrics
        scores["fitness"] = deliverable.get("latency_score", 0.5)
        
        # Finish: completeness
        scores["finish"] = 1.0 if deliverable.get("complete", False) else 0.5
        
        return scores

    def get_baseline(self, task_id: str) -> dict[str, float]:
        """Get baseline metrics for a task (from CA's existing eval)."""
        # Would load from CA's PaperBench eval results
        return {
            "coverage": 0.6,
            "correctness": 0.5,
            "fidelity": 0.4,
            "consistency": 0.7,
            "fitness": 0.5,
            "finish": 0.5,
        }

    def get_harness_surface(self) -> dict[str, Any]:
        """Get CA's harness surface for this benchmark."""
        return self.surface.to_yaml_dict()

    def get_bench_prompts(self) -> dict[str, Any]:
        """Get BenchPrompts for PaperBench."""
        return {
            "work": PAPERBENCH_PROMPTS.work,
            "inv_levers": PAPERBENCH_PROMPTS.inv_levers,
            "dom_levers": PAPERBENCH_PROMPTS.dom_levers,
            "yardstick": PAPERBENCH_PROMPTS.yardstick,
            "deliverable_word": PAPERBENCH_PROMPTS.deliverable_word,
            "domain_guidance": PAPERBENCH_PROMPTS.domain_guidance,
            "surface_head_inv": PAPERBENCH_PROMPTS.surface_head_inv,
            "surface_head_dom": PAPERBENCH_PROMPTS.surface_head_dom,
        }


def create_paperbench_adapter() -> PaperBenchAdapter:
    """Factory for PaperBenchAdapter."""
    return PaperBenchAdapter()


if __name__ == "__main__":
    adapter = create_paperbench_adapter()
    print(f"PaperBenchAdapter initialized")
    print(f"Tasks: {list(adapter.tasks.keys())}")
    print(f"Total: {len(adapter.tasks)}")
    
    # Show task example
    task = adapter.get_task("arch_001")
    print(f"\nExample task: {task.name}")
    print(f"  Work: {task.work[:100]}...")
    print(f"  Files: {task.files}")
    print(f"  Metrics: {task.success_metrics}")
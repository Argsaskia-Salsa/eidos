#!/usr/bin/env python3
"""Migrate old teleological_config.py + env vars to per-service YAML configs."""
import yaml
from pathlib import Path


SERVICE_CONFIGS = {
    "autonomy-core": {
        "tick_interval": 30,
        "scheduled_times": ["08:00", "14:00", "20:00"],
        "cooldown_hours": {"CRITICAL": 0, "HIGH": 2, "MEDIUM": 4, "LOW": 8},
        "compact_max_delivered_keep": 50,
        "compact_max_total_size_kb": 8,
        "stress_threshold_high": 0.7,
        "stress_threshold_critical": 0.85,
        "governance_enabled": True,
        "desire_cycle_interval_hours": 6,
        "dream_cycle_interval_hours": 24,
        "apperception_mcp_url": "http://localhost:8780",
        "predict_learn_mcp_url": "http://localhost:8781",
        "reflexd_mcp_url": "http://localhost:8770",
        "mcp_timeout": 30.0,
        "mcp_max_retries": 3,
        "state_vector_path": str(Path.home() / ".config" / "eidos" / "state_vector.json"),
        "state_backup_count": 5,
    },
    "apperception": {
        "crystallization_threshold": 0.7,
        "white_noise_dim": 64,
        "ou_theta": 0.15,
        "ou_sigma": 0.3,
        "filter_metrics": True,
        "log_level": "INFO",
    },
    "predict-learn": {
        "predict_horizon_hours": 24,
        "predict_weight": 0.5,
        "viability_threshold": 0.5,
        "learning_rate": 0.01,
        "replay_interval": 50,
        "mlp_hidden_dims": [128, 64, 32],
        "log_level": "INFO",
    },
    "temporal-store": {
        "db_path": str(Path.home() / ".config" / "eidos" / "temporal.db"),
        "reconcile_interval_hours": 6,
        "tag_batches": 100,
        "alert_tags": ["error", "critical"],
        "log_level": "INFO",
    },
    "identity": {
        "soul_path": str(Path.home() / ".config" / "eidos" / "identity" / "SOUL.md"),
        "dream_hour": 5,
        "consolidation_window_days": 7,
        "voice_configs": {
            "tatsuya": {"type": "strategic", "weight": 1.0},
            "miyuki": {"type": "ethical", "weight": 1.0},
            "erika": {"type": "tactical", "weight": 1.0},
            "mikihiko": {"type": "pattern", "weight": 1.0},
            "pixie": {"type": "exploratory", "weight": 1.0},
        },
        "llm_gateway_url": "http://localhost:8767/mcp",
        "log_level": "INFO",
    },
    "future-letters": {
        "notes_path": str(Path.home() / ".config" / "eidos" / "future-letters" / "notes.md"),
        "session_context_dir": str(Path.home() / ".config" / "eidos" / "future-letters" / "sessions"),
        "scheduled_times": ["08:00", "14:00", "20:00"],
        "window_minutes": 30,
        "cooldown_hours": {"CRITICAL": 0, "HIGH": 2, "MEDIUM": 4, "LOW": 8},
        "compact_max_delivered_keep": 50,
        "compact_max_total_size_kb": 8,
        "log_level": "INFO",
    },
}


def migrate():
    repo_root = Path(__file__).parent.parent
    services_dir = repo_root / "services"

    for service, config in SERVICE_CONFIGS.items():
        service_dir = services_dir / service
        config_path = service_dir / "config.yaml"
        config_path.parent.mkdir(parents=True, exist_ok=True)

        with open(config_path, "w", encoding="utf-8") as f:
            yaml.dump(config, f, default_flow_style=False, sort_keys=False, allow_unicode=True)

        print(f"Created {config_path}")

    print("\nConfig migration complete. Review and adjust configs as needed.")


if __name__ == "__main__":
    migrate()
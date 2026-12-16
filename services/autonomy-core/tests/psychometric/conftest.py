"""Shared fixtures for Phase 5.6 psychometric validation tests."""

from __future__ import annotations

import numpy as np
import pytest
from eidos_shared.types import PRERS_DIMENSIONS

from autonomy_core.psychometric import PRERSItemResponse, PRERSTestRecord, PsychometricConfig


@pytest.fixture
def make_records():
    """Factory producing synthetic PRERS test records.

    Each participant shares a latent base score (items correlate → high
    reliability), with per-item noise. ``score_shift`` offsets condition B.
    """

    def _make(
        n_participants: int = 12,
        n_items: int = 11,
        voices: list[str] | None = None,
        score_shift: float = 0.0,
        seed: int = 7,
    ) -> list[PRERSTestRecord]:
        rng = np.random.default_rng(seed)
        if n_items > len(PRERS_DIMENSIONS):
            raise ValueError("test factory supports at most 11 items")
        if voices is None:
            voices = [f"voice_{i % 5}" for i in range(n_participants)]
        records = []
        for i in range(n_participants):
            base = float(rng.uniform(0.25, 0.75)) + score_shift
            responses = [
                PRERSItemResponse(
                    voice=voices[i],
                    dimension=PRERS_DIMENSIONS[j],
                    score=float(np.clip(base + rng.normal(0, 0.08), 0.0, 1.0)),
                )
                for j in range(n_items)
            ]
            records.append(
                PRERSTestRecord(voice=voices[i], responses=responses, session_id=f"sess_{i}")
            )
        return records

    return _make


@pytest.fixture
def default_config() -> PsychometricConfig:
    """Frozen config with source defaults (mirrors psychometric.yaml)."""
    return PsychometricConfig()

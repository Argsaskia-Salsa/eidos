"""Bicameral Orchestration - 5-voice deliberation and synthesis."""

from dataclasses import dataclass
from typing import Any

from eidos_shared.llm_gateway_client import SharedLLMGateway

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

DIRECTION_TO_VOICES: dict[str, list[str]] = {
    "structure": ["tatsuya", "mikihiko"],
    "ethics": ["miyuki", "tatsuya"],
    "tactical": ["erika", "miyuki"],
    "pattern": ["mikihiko", "pixie"],
    "exploration": ["pixie", "erika"],
    "coherence": ["tatsuya", "miyuki"],
    "risk": ["miyuki", "mikihiko"],
    "protection": ["erika", "tatsuya"],
    "innovation": ["pixie", "mikihiko"],
    "stability": ["tatsuya", "erika"],
    "growth": ["pixie", "miyuki"],
    "integration": ["mikihiko", "erika"],
}


@dataclass
class SynthesisResult:
    """Result of bicameral synthesis."""

    consensus: str
    evolution_updates: dict[str, float]
    conflicts_resolved: list[dict[str, Any]]
    voice_contributions: dict[str, DeliberationResult]


class BicameralOrchestrator:
    """Orchestrates 5-voice deliberation and synthesizes results."""

    def __init__(
        self,
        config: IdentityConfig,
        llm_gateway: SharedLLMGateway | None = None,
    ) -> None:
        self.config = config
        self.llm_gateway = llm_gateway
        self._voices: dict[str, BaseVoice] = {}
        self._voice_weights: dict[str, float] = {}
        self._initialize_voices()

    def _initialize_voices(self) -> None:
        """Initialize all 5 voices with their configurations."""
        voice_configs = self.config.voice_configs

        # Pass llm_gateway and provider/model config to voices
        self._voices["tatsuya"] = TatsuyaVoice(
            self.llm_gateway,
            provider=voice_configs["tatsuya"].get("provider"),
            model=voice_configs["tatsuya"].get("model"),
        )
        self._voices["miyuki"] = MiyukiVoice(
            self.llm_gateway,
            provider=voice_configs["miyuki"].get("provider"),
            model=voice_configs["miyuki"].get("model"),
        )
        self._voices["erika"] = ErikaVoice(
            self.llm_gateway,
            provider=voice_configs["erika"].get("provider"),
            model=voice_configs["erika"].get("model"),
        )
        self._voices["mikihiko"] = MikihikoVoice(
            self.llm_gateway,
            provider=voice_configs["mikihiko"].get("provider"),
            model=voice_configs["mikihiko"].get("model"),
        )
        self._voices["pixie"] = PixieVoice(
            self.llm_gateway,
            provider=voice_configs["pixie"].get("provider"),
            model=voice_configs["pixie"].get("model"),
        )

        # Load voice weights from config
        for vid, vc in voice_configs.items():
            self._voice_weights[vid] = vc.get("weight", 1.0)

    def spawn_voices(self, directions: list[str]) -> list[BaseVoice]:
        """Select voices based on deliberation directions."""
        selected_voice_ids = set()

        for direction in directions:
            voices_for_direction = DIRECTION_TO_VOICES.get(direction, [])
            selected_voice_ids.update(voices_for_direction)

        if not selected_voice_ids:
            selected_voice_ids = {"tatsuya", "miyuki", "erika", "mikihiko", "pixie"}

        return [self._voices[vid] for vid in selected_voice_ids if vid in self._voices]

    def synthesize(self, deliberations: list[DeliberationResult]) -> SynthesisResult:
        """Synthesize multiple voice deliberations into a unified result using weighted aggregation."""
        if not deliberations:
            return SynthesisResult(
                consensus="No deliberations to synthesize",
                evolution_updates={},
                conflicts_resolved=[],
                voice_contributions={},
            )

        all_recommendations = []
        # Weighted accumulation: key -> list of (value, weight)
        evolution_accumulator: dict[str, list[tuple[float, float]]] = {}
        voice_contributions = {}

        for d in deliberations:
            voice_contributions[d.voice_id] = d
            all_recommendations.extend(d.recommendations)

            # Voice weight = config weight * confidence
            voice_weight = self._voice_weights.get(d.voice_id, 1.0)
            effective_weight = voice_weight * d.confidence

            for key, value in d.evolution_updates.items():
                if key not in evolution_accumulator:
                    evolution_accumulator[key] = []
                evolution_accumulator[key].append((value, effective_weight))

        # Weighted average for each evolution dimension
        final_evolution = {}
        for key, values_weights in evolution_accumulator.items():
            total_weight = sum(w for _, w in values_weights)
            if total_weight > 0:
                weighted_sum = sum(v * w for v, w in values_weights)
                final_evolution[key] = round(weighted_sum / total_weight, 6)
            else:
                # Fallback to simple average if all weights are zero
                values = [v for v, _ in values_weights]
                final_evolution[key] = round(sum(values) / len(values), 6) if values else 0.0

        conflicts = self._detect_conflicts(deliberations)
        resolved_conflicts = self._resolve_conflicts(conflicts, deliberations)

        consensus = self._build_consensus(deliberations, all_recommendations)

        return SynthesisResult(
            consensus=consensus,
            evolution_updates=final_evolution,
            conflicts_resolved=resolved_conflicts,
            voice_contributions=voice_contributions,
        )

    async def run_deliberation(
        self,
        context: dict[str, Any],
        directions: list[str] | None = None,
    ) -> SynthesisResult:
        """Run full deliberation cycle: spawn voices, deliberate, synthesize."""
        if directions is None:
            directions = list(DIRECTION_TO_VOICES.keys())[:3]

        voices = self.spawn_voices(directions)

        import asyncio

        tasks = [voice.deliberate(context) for voice in voices]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        valid_deliberations = [r for r in results if isinstance(r, DeliberationResult)]

        return self.synthesize(valid_deliberations)

    def _detect_conflicts(
        self,
        deliberations: list[DeliberationResult],
    ) -> list[dict[str, Any]]:
        """Detect conflicting recommendations between voices."""
        conflicts = []
        for i, d1 in enumerate(deliberations):
            for d2 in deliberations[i + 1 :]:
                for r1 in d1.recommendations:
                    for r2 in d2.recommendations:
                        if self._are_conflicting(r1, r2):
                            conflicts.append(
                                {
                                    "voice_a": d1.voice_id,
                                    "voice_b": d2.voice_id,
                                    "recommendation_a": r1,
                                    "recommendation_b": r2,
                                }
                            )
        return conflicts

    def _are_conflicting(self, rec1: str, rec2: str) -> bool:
        """Simple heuristic to detect conflicting recommendations."""
        rec1_lower = rec1.lower()
        rec2_lower = rec2.lower()

        opposite_pairs = [
            ("increase", "decrease"),
            ("expand", "contract"),
            ("accelerate", "slow"),
            ("aggressive", "conservative"),
            ("explore", "exploit"),
        ]

        for pos, neg in opposite_pairs:
            if pos in rec1_lower and neg in rec2_lower:
                return True
            if neg in rec1_lower and pos in rec2_lower:
                return True
        return False

    def _resolve_conflicts(
        self,
        conflicts: list[dict[str, Any]],
        deliberations: list[DeliberationResult],
    ) -> list[dict[str, Any]]:
        """Resolve conflicts by confidence-weighted voting."""
        resolved = []

        for conflict in conflicts:
            voice_a_conf = next(
                (d.confidence for d in deliberations if d.voice_id == conflict["voice_a"]),
                0.5,
            )
            voice_b_conf = next(
                (d.confidence for d in deliberations if d.voice_id == conflict["voice_b"]),
                0.5,
            )

            winner = conflict["voice_a"] if voice_a_conf >= voice_b_conf else conflict["voice_b"]
            loser = conflict["voice_b"] if winner == conflict["voice_a"] else conflict["voice_a"]

            confidence_str = f"{max(voice_a_conf, voice_b_conf):.2f}"
            resolved.append(
                {
                    "conflict": conflict,
                    "resolution": f"Selected {winner} (confidence: {confidence_str}) over {loser}",
                    "winner": winner,
                }
            )

        return resolved

    def _build_consensus(
        self,
        deliberations: list[DeliberationResult],
        all_recommendations: list[str],
    ) -> str:
        """Build consensus summary from deliberations."""
        if not deliberations:
            return "No consensus possible."

        voice_names = [d.voice_id for d in deliberations]
        avg_confidence = sum(d.confidence for d in deliberations) / len(deliberations)

        top_recs = all_recommendations[:5]

        consensus_parts = [
            f"Bicameral consensus from {len(deliberations)} voices ({', '.join(voice_names)}):",
            f"Average confidence: {avg_confidence:.2f}",
            "Key recommendations:",
        ]
        consensus_parts.extend(f"  - {rec}" for rec in top_recs)

        return "\n".join(consensus_parts)

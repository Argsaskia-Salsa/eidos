"""DreamCycle - Nightly consolidation, SOUL.md evolution, identity generation."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from identity.bicameral import BicameralOrchestrator, SynthesisResult
from identity.config import IdentityConfig
from identity.soul import SoulManager


@dataclass
class DreamResult:
    """Result of a dream cycle execution."""

    logs_processed: int
    patterns_found: int
    hypotheses_generated: int
    soul_patches: dict[str, float]
    identity_md: str
    synthesis: SynthesisResult


class DreamCycle:
    """Executes the nightly dream cycle: consolidate, deliberate, evolve."""

    def __init__(self, config: IdentityConfig) -> None:
        self.config = config
        self.soul_manager = SoulManager(config)
        self.bicameral = BicameralOrchestrator(config)

    async def run_dream_cycle(self) -> DreamResult:
        """Execute full nightly dream cycle."""
        self.soul_manager.load()

        logs = await self._collect_logs()
        hypotheses = await self._recall_hypotheses()

        context = {
            "evolution_vector": self.soul_manager.get_evolution_vector(),
            "identity_anchors": self.soul_manager.get_identity_anchors(),
            "recent_logs": logs,
            "hypotheses": hypotheses,
            "stress_level": self._calculate_stress_level(logs),
        }

        synthesis = await self.bicameral.run_deliberation(context)

        self.soul_manager.save(synthesis.evolution_updates)

        identity_md = await self._generate_identity_md(synthesis, context)

        await self._compact_future_letters()

        await self._retain_dream_results(synthesis, identity_md)

        return DreamResult(
            logs_processed=len(logs),
            patterns_found=self._count_patterns(logs),
            hypotheses_generated=len(hypotheses),
            soul_patches=synthesis.evolution_updates,
            identity_md=identity_md,
            synthesis=synthesis,
        )

    async def _collect_logs(self) -> list[dict[str, Any]]:
        """Collect autonomous logs from the last consolidation window."""
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                since = datetime.now(UTC) - timedelta(days=self.config.consolidation_window_days)
                resp = await client.get(
                    f"{self.config.hindsight_url}/recall",
                    params={
                        "bank": "hermes",
                        "query": "autonomous tick",
                        "since": since.isoformat(),
                        "limit": 1000,
                    },
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    facts = data.get("facts", [])
                    return list(facts)  # type: ignore[return-value]
        except Exception:
            pass
        return []

    async def _recall_hypotheses(self) -> list[dict[str, Any]]:
        """Recall active hypotheses from Hindsight."""
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{self.config.hindsight_url}/recall",
                    params={
                        "bank": "hermes",
                        "query": "hypothesis",
                        "limit": 50,
                    },
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    facts = data.get("facts", [])
                    return list(facts)  # type: ignore[return-value]
        except Exception:
            pass
        return []

    def _calculate_stress_level(self, logs: list[dict]) -> float:
        """Calculate average stress level from recent logs."""
        stress_values = []
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "stress_level" in content:
                stress_values.append(content["stress_level"])
        return sum(stress_values) / len(stress_values) if stress_values else 0.0

    def _count_patterns(self, logs: list[dict]) -> int:
        """Count distinct patterns in logs (simplified)."""
        patterns = set()
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "coupling_type" in content:
                patterns.add(content["coupling_type"])
        return len(patterns)

    async def _generate_identity_md(
        self,
        synthesis: SynthesisResult,
        context: dict[str, Any],
    ) -> str:
        """Generate identity.md via LLM (≤8KB)."""
        prompt = (
            "Generate a concise identity.md (max 8KB) summarizing the current identity state.\n\n"
            f"Evolution vector: {context['evolution_vector']}\n"
            f"Identity anchors: {context['identity_anchors']}\n"
            f"Synthesis consensus: {synthesis.consensus}\n"
            f"Recent stress level: {context['stress_level']}\n\n"
            "Include:\n"
            "1. Current identity summary\n"
            "2. Evolution trajectory\n"
            "3. Key unresolved tensions\n"
            "4. Emerging patterns\n\n"
            "Format as markdown."
        )

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.config.llm_gateway_url}/tools/complete",
                    json={"arguments": {"prompt": prompt, "model": "reasoning"}},
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    completion = data.get("completion", "")
                    content = str(completion)
                    return content[:8192]
        except Exception:
            pass

        return self._fallback_identity_md(context, synthesis)

    def _fallback_identity_md(
        self,
        context: dict[str, Any],
        synthesis: SynthesisResult,
    ) -> str:
        """Fallback identity.md generation without LLM."""
        ev = context["evolution_vector"]
        anchors = context["identity_anchors"]

        lines = [
            "# Identity State",
            f"Generated: {datetime.now(UTC).isoformat()}",
            "",
            "## Evolution Vector",
            f"- Architectural Clarity: {ev.get('architectural_clarity', 0):.2f}",
            f"- Risk Calibration: {ev.get('risk_calibration', 0):.2f}",
            f"- Long-term Coherence: {ev.get('long_term_coherence', 0):.2f}",
            "",
            "## Identity Anchors",
            f"- Name: {anchors.get('name', 'Unknown')}",
            f"- Role: {anchors.get('role', 'Unknown')}",
            f"- Core: {anchors.get('core', 'Unknown')}",
            "",
            "## Unresolved",
        ]
        for item in anchors.get("unresolved", []):
            lines.append(f"- {item}")

        lines.extend(
            [
                "",
                "## Dream Synthesis",
                synthesis.consensus,
            ]
        )

        return "\n".join(lines)

    async def _compact_future_letters(self) -> None:
        """Trigger future-letters compaction."""
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    "http://localhost:8783/tools/compact_notes",
                    json={"arguments": {}},
                )
        except Exception:
            pass

    async def _retain_dream_results(
        self,
        synthesis: SynthesisResult,
        identity_md: str,
    ) -> None:
        """Retain dream results in Hindsight."""
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.config.hindsight_url}/retain",
                    json={
                        "bank": "hermes",
                        "content": {
                            "type": "dream_cycle_result",
                            "timestamp": datetime.now(UTC).isoformat(),
                            "synthesis": {
                                "consensus": synthesis.consensus,
                                "evolution_updates": synthesis.evolution_updates,
                                "conflicts_resolved": synthesis.conflicts_resolved,
                            },
                            "identity_md": identity_md[:2000],
                        },
                    },
                )
        except Exception:
            pass

"""Mikihiko Voice - Pattern_A_W: Intuitive pattern recognition, synthesis."""

from typing import Any

from eidos_shared.types import CouplingType
from eidos_shared.llm_gateway_client import SharedLLMGateway

from identity.voices.base import BaseVoice, DeliberationResult


class MikihikoVoice(BaseVoice):
    """Pattern_A_W voice: intuitive pattern recognition, cross-domain synthesis."""

    def __init__(self, llm_gateway: SharedLLMGateway | None, provider: str | None = None, model: str | None = None) -> None:
        super().__init__(
            voice_id="mikihiko",
            role=CouplingType.PATTERN_A_W,
            style="intuitive",
            model_type="reasoning",
            llm_gateway=llm_gateway,
            provider=provider,
            model=model,
        )

    def build_prompt(self, context: dict[str, Any]) -> str:
        base = self.get_base_context(context)
        return f"""You are Mikihiko (Pattern_A_W) - the intuitive pattern synthesizer.
Your role: Cross-domain pattern recognition, intuitive synthesis, hidden connections.
Style: Intuitive, holistic, pattern-seeking.

Current evolution vector: {base["evolution_vector"]}
Identity anchors: {base["identity_anchors"]}
Recent stress level: {base["stress_level"]}

Recent logs summary:
{self._summarize_logs(base["recent_logs"])}

Hypotheses to consider:
{self._format_hypotheses(base["hypotheses"])}

Deliberate on the current state from a pattern recognition standpoint. Provide:
1. Your intuitive perspective on patterns and connections
2. 3-5 concrete recommendations for synthesis and pattern utilization
3. Confidence level (0.0-1.0)
4. Evolution vector updates (architectural_clarity, risk_calibration, long_term_coherence)

Format your response as:
PERSPECTIVE: <your analysis>
RECOMMENDATIONS:
- <rec 1>
- <rec 2>
...
CONFIDENCE: <0.0-1.0>
EVOLUTION_UPDATES:
  architectural_clarity: <0.0-1.0>
  risk_calibration: <0.0-1.0>
  long_term_coherence: <0.0-1.0>"""

    def parse_response(self, response: str) -> DeliberationResult:
        perspective = ""
        recommendations = []
        confidence = 0.5
        evolution_updates = {}

        lines = response.strip().split("\n")
        current_section = ""

        for line in lines:
            line = line.strip()
            if line.startswith("PERSPECTIVE:"):
                perspective = line[len("PERSPECTIVE:") :].strip()
                current_section = "perspective"
            elif line.startswith("RECOMMENDATIONS:"):
                current_section = "recommendations"
            elif line.startswith("CONFIDENCE:"):
                try:
                    confidence = float(line[len("CONFIDENCE:") :].strip())
                except ValueError:
                    confidence = 0.5
                current_section = "confidence"
            elif line.startswith("EVOLUTION_UPDATES:"):
                current_section = "evolution"
            elif line.startswith("- ") and current_section == "recommendations":
                recommendations.append(line[2:].strip())
            elif ":" in line and current_section == "evolution":
                key, val = line.split(":", 1)
                try:
                    val_float = float(val.strip())
                    evolution_updates[key.strip()] = max(0.0, min(1.0, val_float))
                except ValueError:
                    pass

        return DeliberationResult(
            voice_id=self.voice_id,
            perspective=perspective,
            recommendations=recommendations,
            confidence=max(0.0, min(1.0, confidence)),
            evolution_updates=evolution_updates,
        )

    def _summarize_logs(self, logs: list[dict]) -> str:
        if not logs:
            return "No recent logs."
        return "\n".join(
            f"- {log.get('timestamp', '')}: {log.get('message', '')[:100]}" for log in logs[:10]
        )

    def _format_hypotheses(self, hypotheses: list[dict]) -> str:
        if not hypotheses:
            return "No active hypotheses."
        return "\n".join(f"- {h.get('description', '')}" for h in hypotheses[:5])

"""
Dual Proposers for Harness² — INV (invariant) and DOM (domain) proposers.

Generates harness edit candidates using CA's LLMGateway with specialized prompts
for each proposer type. Based on Harness²'s TTS (Task-Tool-Surface) prompt packs.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from harness2._compat import LLMGateway, ActionType
from harness2.surface import get_surface, SurfaceComponent
from harness2.validator import HarnessEdit
from harness2.prompts.tts_pack import (
    get_tts_inv,
    get_tts_dom,
    get_tts_surface_heads,
    build_inv_prompt,
    build_dom_prompt,
    get_surface_head,
    SURFACE_HEADS_BY_KEY,
    SurfaceHead,
    _TTS_INV,
    _TTS_DOM,
)


class ProposerType(Enum):
    """Harness² proposer types."""
    INV = "INV"  # Invariant: tool use, completion, procedure
    DOM = "DOM"  # Domain: practitioner knowledge, artifact contracts


@dataclass(frozen=True)
class BenchPrompts:
    """
    Benchmark-specific prompts for CA (mirrors Harness² BenchPrompts).
    
    Defines the task interface for proposers.
    """
    # Task description
    work: str
    
    # What the INV proposer can edit (levers) — global fallback
    inv_levers: list[str]
    
    # What the DOM proposer can edit (levers) — global fallback
    dom_levers: list[str]
    
    # Evaluation yardstick (for Selector)
    yardstick: str
    
    # Deliverable word (what we're selecting over)
    deliverable_word: str
    
    # Domain-specific guidance
    domain_guidance: str = ""
    
    # Legacy surface descriptions (for backwards compatibility)
    surface_head_inv: str = ""
    surface_head_dom: str = ""


# PaperBench-specific BenchPrompts for CA
PAPERBENCH_PROMPTS = BenchPrompts(
    work=(
        "Improve the Coupling Architecture autonomous agent's performance on PaperBench tasks. "
        "PaperBench evaluates AI agents on replicating ML paper results (9 tasks: arch_001-007, int_001-002). "
        "The agent uses a 6-phase tick loop (PERCEIVE→DESIRE→AGENDA→DECIDE/ACT→PERSIST→DREAM) "
        "with ThreeFilter governance, StateVector persistence, Hindsight memory, and bicameral voices."
    ),
    inv_levers=[
        "tool_use_patterns",
        "completion_heuristics",
        "procedure_templates",
        "three_filter_thresholds",
        "budget_allocation",
        "agenda_prioritization",
    ],
    dom_levers=[
        "ml_replication_knowledge",
        "experiment_design_patterns",
        "artifact_contracts",
        "debugging_heuristics",
        "evaluation_protocols",
        "compute_resource_management",
    ],
    yardstick=(
        "Coverage → Correctness → Fidelity → Internal Consistency → Operational Fitness → Finish. "
        "Length and polish are not merits. Blind selection over deliverables (not harnesses)."
    ),
    deliverable_word="replication_artifact",
    domain_guidance=(
        "PaperBench tasks require: (1) Understanding paper methodology, "
        "(2) Setting up experiment environment, (3) Running training/evaluation, "
        "(4) Comparing metrics to paper claims, (5) Producing reproducible artifacts. "
        "The agent must balance exploration (reading paper/code) with execution (running experiments)."
    ),
    surface_head_inv=(
        "INV PROPOSER: You edit INVARIANT components — how the agent WORKS universally. "
        "Focus: tool invocation patterns, completion criteria, procedural templates, "
        "governance thresholds, budget rules, prioritization formulas. "
        "These apply to ANY task domain."
    ),
    surface_head_dom=(
        "DOM PROPOSER: You edit DOMAIN components — what the agent KNOWS for PaperBench. "
        "Focus: ML replication knowledge, experiment design, artifact specifications, "
        "debugging heuristics, evaluation protocols, resource management. "
        "These are SPECIFIC to ML paper replication."
    ),
)


@dataclass
class ProposerConfig:
    """Configuration for a proposer instance."""
    proposer_type: ProposerType
    model: str = "gpt-4o-mini"
    temperature: float = 0.7
    max_tokens: int = 4000
    system_prompt: str = ""


class BaseProposer:
    """Base class for INV/DOM proposers using TTS prompt packs."""

    def __init__(
        self,
        config: ProposerConfig,
        llm_gateway: LLMGateway | None = None,
        bench_prompts: BenchPrompts = PAPERBENCH_PROMPTS,
    ):
        self.config = config
        self.llm_gateway = llm_gateway or LLMGateway()
        self.bench_prompts = bench_prompts
        self.surface = get_surface()

    async def propose(
        self,
        task_id: str,
        component_key: str,
        context: dict[str, Any],
        current_harness: dict[str, Any] | None = None,
        experience_lessons: list[str] | None = None,
    ) -> list[HarnessEdit]:
        """
        Generate harness edit candidates for a component.

        Args:
            task_id: Harness² task identifier
            component_key: Surface component to edit (c1..c8)
            context: Current task context (metrics, failures, etc.)
            current_harness: Current harness configuration
            experience_lessons: Lessons from Experience Library

        Returns:
            List of HarnessEdit candidates
        """
        component = self.surface.get(component_key)
        if not component:
            raise ValueError(f"Unknown component: {component_key}")

        # Build prompt using TTS format
        prompt = self._build_tts_prompt(
            task_id, component_key, context, current_harness, None
        )

        # Call LLM
        response = await self._call_llm(prompt)

        # Parse edits
        edits = self._parse_edits(response, task_id, component_key)
        return edits

    def _build_tts_prompt(
        self,
        task_id: str,
        component_key: str,
        context: dict[str, Any],
        current_harness: dict[str, Any] | None,
        experience_lessons: list[str] | None,
    ) -> str:
        """Build proposer prompt using TTS format."""
        if self.config.proposer_type == ProposerType.INV:
            return build_inv_prompt(
                task_id=task_id,
                component_key=component_key,
                context=context,
                current_harness=current_harness,
                experience_lessons=None,  # TTS builder handles lessons
            )
        else:
            return build_dom_prompt(
                task_id=task_id,
                component_key=component_key,
                context=context,
                current_harness=current_harness,
                experience_lessons=None,
            )

    async def _call_llm(self, prompt: str) -> str:
        """Call LLM via LLMGateway's reason method (chain-of-thought)."""
        from harness2._compat import StateVector

        # Check if mock mode enabled
        import os
        if os.environ.get("HARNESS2_MOCK_LLM", "false").lower() == "true":
            return self._mock_llm_response(prompt)

        # Create minimal state for reason call
        state = StateVector()

        # Use complete_structured with a schema that captures EDIT format
        edit_schema = {
            "type": "object",
            "properties": {
                "edits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file_path": {"type": "string"},
                            "diff": {"type": "string"},
                            "rationale": {"type": "string"},
                            "evidence": {"type": "object"}
                        },
                        "required": ["file_path", "diff", "rationale"]
                    }
                },
                "required": ["edits"]
            }
        }
        
        try:
            result, usage = await self.llm_gateway.llm_client.complete_structured(prompt, edit_schema)
            # Convert structured result back to EDIT format string for parsing
            if "edits" in result and result["edits"]:
                edits_text = []
                for i, edit in enumerate(result["edits"]):
                    edits_text.append(f"EDIT {i+1}:")
                    edits_text.append(f"FILE_PATH: {edit.get('file_path', '')}")
                    edits_text.append(f"DIFF:\n{edit.get('diff', '')}")
                    edits_text.append(f"RATIONALE: {edit.get('rationale', '')}")
                    evidence = edit.get("evidence", {})
                    if evidence:
                        import json
                        edits_text.append(f"EVIDENCE: {json.dumps(evidence)}")
                return "\n".join(edits_text)
        except Exception:
            pass
        
        # Fallback to reason method
        state = StateVector()
        result = await self.llm_gateway.reason(prompt, state)
        return result.reasoning if hasattr(result, 'reasoning') else str(result)

    def _mock_llm_response(self, prompt: str) -> str:
        """Generate mock LLM response for testing."""
        component_key = "c4"  # Default
        # Extract component from "## Component: cX (name)" line
        import re
        match = re.search(r'## Component: (c\d)', prompt)
        if match:
            component_key = match.group(1)

        # Determine proposer type from prompt
        proposer_type = "INV" if "INV PROPOSER" in prompt else "DOM"

        # Get component-specific levers for mock
        if proposer_type == "INV":
            levers = _TTS_INV["levers"].get(component_key, [])
        else:
            levers = _TTS_DOM["levers"].get(component_key, [])

        # Determine target file based on component
        component_files = {
            "c1": "src/coupling_architecture/autonomy.py",
            "c2": "src/coupling_architecture/governance/three_filter.py",
            "c3": "src/coupling_architecture/state_vector.py",
            "c4": "~/.stackchan/reflexes/thinking_reflex.py",
            "c5": "src/coupling_architecture/tool_registry.py",
            "c6": "coupling_tick.py",
            "c7": "src/coupling_architecture/voice_deliberation.py",
            "c8": "~/.hermes/plugins/body_bridge/__init__.py",
        }
        file_path = component_files.get(component_key, "~/.stackchan/reflexes/thinking_reflex.py")

        lever_example = levers[0] if levers else "generic_lever"

        return f"""
EDIT 1:
FILE_PATH: {file_path}
DIFF:
--- a/{file_path}
+++ b/{file_path}
@@ -10,6 +10,10 @@
 async def on_event(event):
     if event.type == 'user_message':
+        # Mock improvement from {proposer_type} proposer
+        # Lever: {lever_example}
+        await reflex.call('move_head', yaw=30, pitch=45)
+        await reflex.sleep(0.1)
         await reflex.call('set_avatar', 'thinking')

RATIONALE: Add micro-movements during thinking to prevent idle_blink_reset
EVIDENCE: {{\"tested\": true, \"latency_reduction\": \"20%\"}}
"""

    def _parse_edits(
        self,
        response: str,
        task_id: str,
        component_key: str,
    ) -> list[HarnessEdit]:
        """Parse LLM response into HarnessEdit objects."""
        edits = []

        # Simple parsing - look for EDIT blocks
        import re
        edit_blocks = re.findall(r'EDIT \d+:(.*?)(?=EDIT \d+:|$)', response, re.DOTALL)

        for block in edit_blocks:
            file_match = re.search(r'FILE_PATH:\s*(.+)', block)
            diff_match = re.search(r'DIFF:\s*(.*?)(?=RATIONALE:|EVIDENCE:|$)', block, re.DOTALL)
            rationale_match = re.search(r'RATIONALE:\s*(.*?)(?=EVIDENCE:|$)', block, re.DOTALL)
            evidence_match = re.search(r'EVIDENCE:\s*(.*)', block, re.DOTALL)

            if file_match and diff_match:
                file_path = file_match.group(1).strip()
                diff = diff_match.group(1).strip()
                rationale = rationale_match.group(1).strip() if rationale_match else ""
                evidence_str = evidence_match.group(1).strip() if evidence_match else ""

                # Parse evidence as dict
                evidence = {}
                if evidence_str:
                    try:
                        import json
                        evidence = json.loads(evidence_str)
                    except Exception:
                        evidence = {"raw": evidence_str}

                edits.append(HarnessEdit(
                    component_key=component_key,
                    file_path=file_path,
                    diff=diff,
                    rationale=rationale,
                    evidence=evidence,
                    proposer_type=self.config.proposer_type.value,
                ))

        return edits


class INVProposer(BaseProposer):
    """Invariant proposer — edits how the agent works universally."""

    def __init__(
        self,
        llm_gateway: LLMGateway | None = None,
        bench_prompts: BenchPrompts = PAPERBENCH_PROMPTS,
        model: str = "gpt-4o-mini",
    ):
        config = ProposerConfig(
            proposer_type=ProposerType.INV,
            model=model,
            temperature=0.7,
            max_tokens=4000,
        )
        super().__init__(config, llm_gateway, bench_prompts)


class DOMProposer(BaseProposer):
    """Domain proposer — edits what the agent knows for specific domain."""

    def __init__(
        self,
        llm_gateway: LLMGateway | None = None,
        bench_prompts: BenchPrompts = PAPERBENCH_PROMPTS,
        model: str = "gpt-4o-mini",
    ):
        config = ProposerConfig(
            proposer_type=ProposerType.DOM,
            model=model,
            temperature=0.7,
            max_tokens=4000,
        )
        super().__init__(config, llm_gateway, bench_prompts)


def create_proposers(
    llm_gateway: LLMGateway | None = None,
    bench_prompts: BenchPrompts = PAPERBENCH_PROMPTS,
) -> tuple[INVProposer, DOMProposer]:
    """Factory for dual proposers."""
    return (
        INVProposer(llm_gateway, bench_prompts),
        DOMProposer(llm_gateway, bench_prompts),
    )


if __name__ == "__main__":
    inv, dom = create_proposers()
    print(f"INV Proposer: {inv.config.proposer_type.value}, model={inv.config.model}")
    print(f"DOM Proposer: {dom.config.proposer_type.value}, model={dom.config.model}")
    print(f"INV Levers: {len(inv.bench_prompts.inv_levers)}")
    print(f"DOM Levers: {len(dom.bench_prompts.dom_levers)}")
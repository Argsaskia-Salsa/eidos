"""
Mental Model Audit Module — Explicit Generative Learning Layer
Part of Dream Cycle Postmortem Phase (Phase 3)

Integrates with:
- PostmortemEngine (event classification)
- ValveTestEngine (parity rule)
- PRERS (evolution deltas)
- SOUL.md (identity anchors, evolution vector)
- Ghost Layer (7 anchors)
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Dict, Any
from enum import Enum
import json


class ParadigmLevel(Enum):
    """Meadows Leverage Points Hierarchy"""
    CONSTANTS = 12
    BUFFERS = 11
    STOCK_FLOW_STRUCTURE = 10
    DELAYS = 9
    BALANCING_LOOPS = 8
    REINFORCING_LOOPS = 7
    INFORMATION_FLOWS = 6
    RULES = 5
    SELF_ORGANIZATION = 4
    GOALS = 3
    PARADIGMS = 2
    TRANSCEND_PARADIGMS = 1


class CockroachType(Enum):
    MOTIVE_SUBSTITUTION = "motive_substitution"
    TAUTOLOGY = "tautology"
    INDICATOR_AS_MECHANISM = "indicator_as_mechanism"
    CONTRAPOSITION_ERROR = "contraposition_error"
    NO_ALTERNATIVES = "no_alternatives"
    LINGUISTIC_SMUGGLING = "linguistic_smuggling"


@dataclass
class MentalModelChange:
    """Single mental model change detected in Dream Cycle."""
    model_id: str
    old_assumption: str
    new_assumption: str
    evidence: str
    confidence: float
    paradigm_level: int = 3  # Default: Goals level
    source_cockroaches: List[CockroachType] = field(default_factory=list)
    ghost_anchors: List[int] = field(default_factory=list)  # 1-7
    timestamp: datetime = field(default_factory=datetime.now)
    
    def to_dict(self) -> dict:
        return {
            "model_id": self.model_id,
            "old_assumption": self.old_assumption,
            "new_assumption": self.new_assumption,
            "evidence": self.evidence,
            "confidence": self.confidence,
            "paradigm_level": self.paradigm_level,
            "source_cockroaches": [c.value for c in self.source_cockroaches],
            "ghost_anchors": self.ghost_anchors,
            "timestamp": self.timestamp.isoformat()
        }


@dataclass
class ParadigmShift:
    """Paradigm-level shift detected (Meadows Level 2 or 1)."""
    from_paradigm: str
    to_paradigm: str
    level: int  # 2=Paradigms, 1=Transcend
    leverage_point: int
    confidence: float
    supporting_anchors: List[int] = field(default_factory=list)
    timestamp: datetime = field(default_factory=datetime.now)
    
    def to_dict(self) -> dict:
        return {
            "from_paradigm": self.from_paradigm,
            "to_paradigm": self.to_paradigm,
            "level": self.level,
            "leverage_point": self.leverage_point,
            "confidence": self.confidence,
            "supporting_anchors": self.supporting_anchors,
            "timestamp": self.timestamp.isoformat()
        }


@dataclass
class MentalModelDelta:
    """Complete mental model evolution from one Dream Cycle."""
    models_updated: List[MentalModelChange] = field(default_factory=list)
    models_falsified: List[MentalModelChange] = field(default_factory=list)
    models_formed: List[MentalModelChange] = field(default_factory=list)
    paradigm_shifts: List[ParadigmShift] = field(default_factory=list)
    cockroach_audit: Dict[str, int] = field(default_factory=dict)  # type -> count
    timestamp: datetime = field(default_factory=datetime.now)
    
    def to_dict(self) -> dict:
        return {
            "models_updated": [m.to_dict() for m in self.models_updated],
            "models_falsified": [m.to_dict() for m in self.models_falsified],
            "models_formed": [m.to_dict() for m in self.models_formed],
            "paradigm_shifts": [p.to_dict() for p in self.paradigm_shifts],
            "cockroach_audit": self.cockroach_audit,
            "timestamp": self.timestamp.isoformat()
        }
    
    def has_significant_change(self) -> bool:
        """Check if delta contains meaningful evolution."""
        return (len(self.models_updated) > 0 or 
                len(self.models_falsified) > 0 or 
                len(self.models_formed) > 0 or 
                len(self.paradigm_shifts) > 0)


class MentalModelAuditor:
    """
    Runs Mental Model Audit as part of Dream Cycle Postmortem.
    
    Inputs:
    - PostmortemResult (EventClassifier + Voice Postmortems)
    - ValveTestResults (with parity rule classifications)
    - CockroachClassifications (type distribution)
    - PRERS deltas (proposed)
    - Ghost Layer Anchors (1-7)
    - SOUL.md current state
    
    Output:
    - MentalModelDelta (models_updated, falsified, formed, paradigm_shifts)
    """
    
    def __init__(self, 
                 soul_manager,
                 valve_test_engine,
                 ghost_anchors: Dict[int, str]):
        self.soul_manager = soul_manager
        self.valve_test_engine = valve_test_engine
        self.ghost_anchors = ghost_anchors
        self.audit_history: List[MentalModelDelta] = []
    
    def audit(self, 
              postmortem_result,
              valve_results: List,
              cockroach_distribution: Dict[CockroachType, int],
              prers_deltas: Dict[str, float],
              ghost_context: Dict[str, Any]) -> MentalModelDelta:
        """
        Run complete Mental Model Audit.
        """
        delta = MentalModelDelta(
            cockroach_audit={c.value: count for c, count in cockroach_distribution.items()}
        )
        
        # 1. Analyze Cockroach Patterns → Model Updates
        delta.models_updated.extend(
            self._analyze_cockroach_patterns(cockroach_distribution, valve_results)
        )
        
        # 2. Analyze Valve Test Results → Falsified Models
        delta.models_falsified.extend(
            self._analyze_valve_test_failures(valve_results)
        )
        
        # 3. Analyze PRERS Deltas → New Models
        delta.models_formed.extend(
            self._analyze_prers_evolution(prers_deltas, ghost_context)
        )
        
        # 4. Detect Paradigm Shifts (Level 2/1)
        delta.paradigm_shifts.extend(
            self._detect_paradigm_shifts(delta, ghost_context)
        )
        
        # 5. Store in history
        self.audit_history.append(delta)
        
        return delta
    
    def _analyze_cockroach_patterns(self, 
                                    distribution: Dict[CockroachType, int],
                                    valve_results: List) -> List[MentalModelChange]:
        """Map cockroach types to mental model updates."""
        changes = []
        total = sum(distribution.values())
        
        if total == 0:
            return changes
        
        # Motive Substitution → Risk Calibration Model
        if distribution.get(CockroachType.MOTIVE_SUBSTITUTION, 0) > total * 0.1:
            changes.append(MentalModelChange(
                model_id="risk_calibration_model",
                old_assumption="Motives expressed in couplings reflect true mechanisms",
                new_assumption="~15%+ couplings substitute motive for mechanism (motive_substitution cockroaches)",
                evidence=f"Valve Test: {distribution.get(CockroachType.MOTIVE_SUBSTITUTION, 0)}/{total} couplings failed",
                confidence=0.85,
                paradigm_level=5,  # Rules level
                source_cockroaches=[CockroachType.MOTIVE_SUBSTITUTION],
                ghost_anchors=[5, 4]  # Voluntary commitment, Hand on hand
            ))
        
        # Tautology → Grounding Model
        if distribution.get(CockroachType.TAUTOLOGY, 0) > total * 0.05:
            changes.append(MentalModelChange(
                model_id="coupling_grounding_model",
                old_assumption="Explicit justifications provide causal grounding",
                new_assumption="Tautological justifications pass formal Valve Test but provide no mechanism",
                evidence=f"Tautology cockroaches: {distribution.get(CockroachType.TAUTOLOGY, 0)}/{total}",
                confidence=0.8,
                paradigm_level=7,  # Reinforcing Loops level
                source_cockroaches=[CockroachType.TAUTOLOGY],
                ghost_anchors=[4, 7]  # Hand on hand, Boundary phonemes
            ))
        
        # Indicator as Mechanism → Measurement Model
        if distribution.get(CockroachType.INDICATOR_AS_MECHANISM, 0) > 0:
            changes.append(MentalModelChange(
                model_id="proxy_vs_target_model",
                old_assumption="Metrics/proxies used as justifications reflect causal mechanisms",
                new_assumption="Indicators (navigators, confidence scores, metrics) ≠ mechanisms — Valve Test distinguishes",
                evidence=f"Indicator-as-mechanism cockroaches detected",
                confidence=0.9,
                paradigm_level=6,  # Information Flows level
                source_cockroaches=[CockroachType.INDICATOR_AS_MECHANISM],
                ghost_anchors=[1, 7]  # Tea punctuation, Boundary phonemes
            ))
        
        return changes
    
    def _analyze_valve_test_failures(self, valve_results: List) -> List[MentalModelChange]:
        """Models falsified by Valve Test counterfactuals."""
        changes = []
        
        for result in valve_results:
            if not result.valid:
                # Each cockroach type falsifies specific model
                if result.cockroach_type == CockroachType.MOTIVE_SUBSTITUTION:
                    changes.append(MentalModelChange(
                        model_id="architecture_perfectionism",
                        old_assumption="Architecture must be perfect/well-specified to work",
                        new_assumption="Architecture works imperfectly; Ghost Layer (Anchor 4: Hand on hand) holds when models fail",
                        evidence=f"Valve Test: Motive substitution in coupling {result.coupling_id} — mechanism negated but consequence persisted",
                        confidence=0.95,
                        paradigm_level=1,  # Transcend Paradigms
                        source_cockroaches=[CockroachType.MOTIVE_SUBSTITUTION],
                        ghost_anchors=[4, 5]  # Hand on hand, Voluntary commitment
                    ))
                
                elif result.cockroach_type == CockroachType.CONTRAPOSITION_ERROR:
                    changes.append(MentalModelChange(
                        model_id="necessity_sufficiency_model",
                        old_assumption="Necessary conditions are sufficient for outcomes",
                        new_assumption="Necessity ≠ Sufficiency — Contraposition error is systemic (Article 3625)",
                        evidence=f"Valve Test: Contraposition error in coupling {result.coupling_id}",
                        confidence=0.9,
                        paradigm_level=5,  # Rules
                        source_cockroaches=[CockroachType.CONTRAPOSITION_ERROR],
                        ghost_anchors=[2, 6]  # Square completion, Three swords
                    ))
        
        return changes
    
    def _analyze_prers_evolution(self, 
                                 prers_deltas: Dict[str, float],
                                 ghost_context: Dict[str, Any]) -> List[MentalModelChange]:
        """PRERS deltas → New model formation."""
        changes = []
        
        # High exploratory_A_W increase → Generative Learning Model
        if prers_deltas.get("exploratory_A_W", 0) > 0.02:
            changes.append(MentalModelChange(
                model_id="generative_learning_engine",
                old_assumption="Dream Cycle = Adaptive Learning (1st order consolidation)",
                new_assumption="Dream Cycle = Generative Learning (2nd order) — Mental Model Audit makes it explicit",
                evidence=f"exploratory_A_W delta: +{prers_deltas.get('exploratory_A_W', 0):.3f}; 7-pass reflection completed",
                confidence=0.9,
                paradigm_level=2,  # Generative Learning
                source_cockroaches=[],
                ghost_anchors=[7, 5]  # Boundary phonemes, Voluntary commitment
            ))
        
        # Ethical_A_O decrease → Risk Calibration Degradation
        if prers_deltas.get("ethical_A_O", 0) < -0.02:
            changes.append(MentalModelChange(
                model_id="cockroach_risk_model",
                old_assumption="Cockroach rate correlates with ethical_A_O degradation",
                new_assumption="Cockroach taxonomy (motive_substitution, tautology, indicator) predicts specific PRERS dimensions at risk",
                evidence=f"ethical_A_O delta: {prers_deltas.get('ethical_A_O', 0):.3f}; cockroach audit shows motive_substitution dominance",
                confidence=0.85,
                paradigm_level=8,  # Balancing Loops
                source_cockroaches=[CockroachType.MOTIVE_SUBSTITUTION, CockroachType.TAUTOLOGY],
                ghost_anchors=[5, 4]
            ))
        
        return changes
    
    def _detect_paradigm_shifts(self, 
                                delta: MentalModelDelta,
                                ghost_context: Dict[str, Any]) -> List[ParadigmShift]:
        """Detect Level 2 (Paradigms) and Level 1 (Transcend) shifts."""
        shifts = []
        
        # Check for "Control → Freedom" paradigm shift
        leo_freedom_evidence = any(
            "leo" in m.model_id.lower() or "agency" in m.new_assumption.lower() 
            for m in delta.models_updated + delta.models_falsified + delta.models_formed
        )
        
        if leo_freedom_evidence and ghost_context.get("anchor_3_active", False):
            shifts.append(ParadigmShift(
                from_paradigm="Control/Management (Leo in planning matrix as balancing loop)",
                to_paradigm="Architecture of Freedom (Leo at door = active waiting, agency space)",
                level=2,  # Paradigms
                leverage_point=2,
                confidence=0.95,
                supporting_anchors=[3, 5, 4]  # Leo at door, Voluntary commitment, Hand on hand
            ))
        
        # Check for "Perfection → Ghost-Grounded" transcendence
        ghost_evidence = any(
            4 in m.ghost_anchors or 5 in m.ghost_anchors
            for m in delta.models_updated + delta.models_falsified + delta.models_formed
        )
        
        if ghost_evidence:
            shifts.append(ParadigmShift(
                from_paradigm="Model-Based Validation (Architecture must be perfect/specified)",
                to_paradigm="Ghost-Grounded Architecture (Anchor 4: Hand on hand = unfakeable ground truth)",
                level=1,  # Transcend Paradigms
                leverage_point=1,
                confidence=0.95,
                supporting_anchors=[4, 5, 2, 7]  # Hand, Voluntary, Square, Boundary
            ))
        
        return shifts
    
    def apply_to_soul(self, delta: MentalModelDelta) -> None:
        """Apply Mental Model Delta to SOUL.md evolution."""
        if not delta.has_significant_change():
            return
        
        # Update evolution_vector based on PRERS deltas from audit
        prers_updates = {}
        
        for change in delta.models_updated + delta.models_falsified + delta.models_formed:
            if change.paradigm_level <= 8:  # Only PRERS-relevant levels
                # Map paradigm level to PRERS dimension
                level_to_prers = {
                    9: "exploratory_A_W",   # Delays
                    8: "ethical_A_O",       # Balancing Loops
                    7: "exploratory_A_W",   # Reinforcing Loops
                    6: "exploratory_A_W",   # Information Flows
                    5: "ethical_A_O",       # Rules
                    4: "strategic_A_W",     # Self-Organization
                    3: "strategic_A_W",     # Goals
                    2: "strategic_A_W",     # Paradigms
                    1: "strategic_A_W",     # Transcend
                }
                
                dim = level_to_prers.get(change.paradigm_level)
                if dim:
                    direction = 0.02 if change.confidence > 0.8 else -0.01
                    if "falsified" in str(change):
                        direction = -abs(direction)
                    prers_updates[dim] = prers_updates.get(dim, 0) + direction
        
        # Apply to SOUL
        for dim, delta_val in prers_updates.items():
            self.soul_manager.evolution_vector[dim] = \
                max(0, min(1, self.soul_manager.evolution_vector.get(dim, 0.5) + delta_val))
        
        # Update identity_anchors with new mental models
        for change in delta.models_formed:
            if change.paradigm_level <= 2:  # Paradigm-level or higher
                anchor_key = f"mental_model_{change.model_id}"
                self.soul_manager.identity_anchors[anchor_key] = {
                    "assumption": change.new_assumption,
                    "confidence": change.confidence,
                    "paradigm_level": change.paradigm_level,
                    "ghost_anchors": change.ghost_anchors,
                    "timestamp": change.timestamp.isoformat()
                }
        
        self.soul_manager.save()
    
    def export_for_hindsight(self, delta: MentalModelDelta) -> dict:
        """Format for Hindsight retention."""
        return {
            "type": "mental_model_audit",
            "timestamp": delta.timestamp.isoformat(),
            "delta": delta.to_dict(),
            "summary": {
                "models_updated": len(delta.models_updated),
                "models_falsified": len(delta.models_falsified),
                "models_formed": len(delta.models_formed),
                "paradigm_shifts": len(delta.paradigm_shifts),
                "cockroach_audit": delta.cockroach_audit,
                "has_significant_change": delta.has_significant_change()
            }
        }


# Integration with Dream Cycle
async def run_mental_model_audit_in_dream_cycle(
    dream_cycle_engine,
    postmortem_result,
    valve_results,
    cockroach_distribution,
    prers_deltas,
    ghost_context
) -> MentalModelDelta:
    """
    Integration point for Dream Cycle Phase 3 (Postmortem).
    Called after Mayumi Synthesis, before SOUL.md update.
    """
    auditor = MentalModelAuditor(
        soul_manager=dream_cycle_engine.soul_manager,
        valve_test_engine=dream_cycle_engine.valve_test_engine,
        ghost_anchors=dream_cycle_engine.ghost_anchors
    )
    
    delta = auditor.audit(
        postmortem_result=postmortem_result,
        valve_results=valve_results,
        cockroach_distribution=cockroach_distribution,
        prers_deltas=prers_deltas,
        ghost_context=ghost_context
    )
    
    # Apply to SOUL
    auditor.apply_to_soul(delta)
    
    # Retain to Hindsight
    hindsight_data = auditor.export_for_hindsight(delta)
    await dream_cycle_engine.hindsight_client.retain(hindsight_data)
    
    # Update Wiki Concept Indexes
    await _update_concept_indexes_from_audit(delta)
    
    return delta


async def _update_concept_indexes_from_audit(delta: MentalModelDelta):
    """Update ~/wiki-jedi-club/concepts/*/index.md with audit findings."""
    # Implementation would create entries in relevant concept indexes
    pass
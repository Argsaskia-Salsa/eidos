"""
Valve Test Engine — Formal implementation of the Parity Rule Valve Test.
Based on O'Connor & McDermott (ch1-22) parity rule applied to Dorofeev's Valve Test (Article 3721).

Core Principle:
- Each explicit mechanism link in a coupling = 1 balancing link
- Valve Test = negate justification (add 1 balancing link)
- Even total balancing links = Reinforcing mechanism = COCKROACH (non-relative justification)
- Odd total balancing links = Balancing mechanism = VALID SNAIL (relative justification)
"""

from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
from enum import Enum
import re
import logging

from identity.mental_model_audit import CockroachType

logger = logging.getLogger(__name__)


class ValveTestResult(Enum):
    VALID_SNAIL = "valid_snail"           # Odd parity - relative justification
    COCKROACH = "cockroach"               # Even parity - non-relative justification (cockroach)
    TAUTOLOGY = "tautology"               # Special case: formally passes but circular
    INDETERMINATE = "indeterminate"       # Cannot determine


@dataclass
class ValveTestResultDetail:
    """Detailed result of a Valve Test."""
    result: ValveTestResult
    coupling_id: str
    mechanism_links: int
    test_parity: int  # 0 = even (reinforcing), 1 = odd (balancing)
    cockroach_type: Optional[CockroachType] = None
    confidence: float = 0.0
    reasoning: str = ""
    mechanism_text: str = ""
    counterfactual_result: str = ""


class ValveTestEngine:
    """
    Formal Valve Test Engine implementing the Parity Rule.
    
    For each coupling:
    1. Count explicit mechanism links in justification
    2. Apply Valve Test: negate justification (add 1 balancing link)
    3. Check parity: Even = Reinforcing (Cockroach), Odd = Balancing (Valid)
    4. Special case: Tautology detection
    """
    
    # Patterns that indicate explicit mechanism links
    MECHANISM_PATTERNS = [
        r"потому что\s+.+?(?:поэтому|следовательно|тогда|получается)",
        r"механизм\s+.+?(?:работает|функционирует|действует)",
        r"процесс\s+.+?(?:приводит|вызывает|генерирует)",
        r"если\s+.+?(?:то|тогда)\s+.+?(?:потому что|поскольку)",
        r"так как\s+.+?(?:таким образом|поэтому)",
        r"за счёт\s+.+?(?:мы получаем|получаем)",
        r"медиу[мм]\s+.+?(?:позволяет|обеспечивает)",
        r"благодаря\s+.+?(?:этому|этому факту)",
    ]
    
    # Tautology patterns (circular reasoning)
    TAUTOLOGY_PATTERNS = [
        r"потому что\s+.+?(?:работают|функционируют|действуют)\s+(?:хорошо|правильно|эффективно)\s+(?:только\s+)?когда\s+(?:за\s+ними\s+)?(?:наблюдают|контролируют|следят)",
        r"потому что\s+(?:мотивированные|заинтересованные|заболевшие)\s+(?:работают|выступают|ведют себя)\s+(?:эффективно|лучше|правильно)",
        r"потому что\s+(?:это\s+)?(?:важно|нужно|необходимо)\s+(?:только\s+)?(?:потому что\s+)?(?:это\s+)?(?:важно|нужно|необходимо)",
        r"потому что\s+(?:так\s+)?(?:получается|оказывается|выходит)\s+(?:потому что\s+)?(?:так\s+)?",
    ]
    
    # Indicator-as-mechanism patterns
    INDICATOR_PATTERNS = [
        r"навигатор\s+(?:показывает|показал)\s+(?:красное|зелёное|красный|зеленый)",
        r"(?:метрика|показатель|индикатор|KPI)\s+(?:показывает|показал|указывает)",
        r"(?:дашборд|панель|график)\s+(?:показывает|отображает)",
    ]
    
    def __init__(self):
        self._compile_patterns()
        self.test_history: List[ValveTestResultDetail] = []
    
    def _compile_patterns(self):
        """Pre-compile regex patterns for performance."""
        self._mechanism_regex = [re.compile(p, re.IGNORECASE) for p in self.MECHANISM_PATTERNS]
        self._tautology_regex = [re.compile(p, re.IGNORECASE) for p in self.TAUTOLOGY_PATTERNS]
        self._indicator_regex = [re.compile(p, re.IGNORECASE) for p in self.INDICATOR_PATTERNS]
    
    def count_mechanism_links(self, justification: str) -> int:
        """
        Count explicit mechanism links in justification text.
        Each explicit causal mechanism description = 1 balancing link.
        """
        if not justification:
            return 0
        
        count = 0
        text = justification.lower()
        
        for pattern in self._mechanism_regex:
            matches = pattern.findall(text)
            count += len(matches)
        
        # Also count explicit causal connectives as mechanism indicators
        causal_connectives = [
            "потому что", "поскольку", "так как", "поэтому", "следовательно",
            "значит", "значит, что", "тогда", "вследствие чего", "в результате"
        ]
        for conn in causal_connectives:
            count += text.count(conn)
        
        # Cap at reasonable maximum (prevents overcounting)
        return min(count, 10)
    
    def detect_tautology(self, justification: str, effect: str = "") -> bool:
        """Detect tautological justifications (circular reasoning)."""
        if not justification:
            return False
        
        text = justification.lower()
        effect_lower = effect.lower()
        
        for pattern in self._tautology_regex:
            if pattern.search(text):
                return True
        
        # Check if justification contains synonyms of the effect
        # Disabled: too aggressive for legitimate mechanism descriptions
        # if effect and len(effect.split()) >= 2:
        #     effect_words = set(effect_lower.split())
        #     justification_words = set(text.split())
        #     overlap = len(effect_words & justification_words) / max(len(effect_words), 1)
        #     if overlap > 0.5:
        #         return True
        
        # Check for circular patterns: "A because A works when A is done"
        circular_patterns = [
            r"работает\s+(?:хорошо|правильно|эффективно)?\s*(?:только\s+)?когда\s+(?:за\s+(?:ними|а|этим|тем)\s+)?(?:наблюдают|контролируют|следят|наблюдает)",
            r"(?:мотивированные|заинтересованные|заболевшие)\s+(?:работают|выступают|ведют себя)\s+(?:эффективно|лучше|правильно)",
            r"(?:это\s+)?(?:важно|нужно|необходимо)\s+(?:только\s+)?(?:потому что\s+)?(?:это\s+)?(?:важно|нужно|необходимо)",
            r"(?:так\s+)?(?:получается|оказывается|выходит)\s+(?:потому что\s+)?(?:так\s+)?",
        ]
        for pattern in circular_patterns:
            if re.search(pattern, text, re.IGNORECASE):
                return True
        
        return False
    
    def detect_indicator_as_mechanism(self, justification: str) -> bool:
        """Detect when indicator/proxy is presented as causal mechanism."""
        if not justification:
            return False
        
        text = justification.lower()
        
        for pattern in self._indicator_regex:
            if pattern.search(text):
                return True
        
        return False
    
    def classify_cockroach_type(self, justification: str, effect: str = "") -> Optional[CockroachType]:
        """Classify the type of cockroach if test fails."""
        if not justification:
            return None
        
        text = justification.lower()
        effect_lower = effect.lower()
        
        # Check for motive substitution
        motive_keywords = ["важно", "хочу", "желаю", "мотив", "цель", "намерен", "планирую", "саморазвит"]
        if any(kw in text for kw in motive_keywords) and "потому что" in text:
            return CockroachType.MOTIVE_SUBSTITUTION
        
        # Check for tautology
        if self.detect_tautology(justification, effect):
            return CockroachType.TAUTOLOGY
        
        # Check for indicator as mechanism
        if self.detect_indicator_as_mechanism(justification):
            return CockroachType.INDICATOR_AS_MECHANISM
        
        # Check for contraposition error
        if any(kw in text for kw in ["если есть причина", "то есть следствие", "достаточно для", "необходимо для", "контрапозиц"]):
            return CockroachType.CONTRAPOSITION_ERROR
        
        # Check for no alternatives
        if "альтернатив" not in text and any(kw in text for kw in ["единственный путь", "единственный способ", "единственный метод", "только так", "иной путь нет", "другого способа нет"]):
            return CockroachType.NO_ALTERNATIVES
        
        return None
    
    def run_valve_test(
        self,
        coupling_id: str,
        justification: str,
        effect: str = "",
        precondition: str = ""
    ) -> ValveTestResultDetail:
        """
        Run the formal Valve Test on a coupling.
        
        Priority Logic:
        1. If ANY cockroach type detected -> COCKROACH (regardless of parity)
        2. If tautology -> TAUTOLOGY
        3. Parity Rule: mechanism links + 1 (negation)
           - Even total = Reinforcing = COCKROACH
           - Odd total = Balancing = VALID_SNAIL
        4. Indicator-as-mechanism override
        """
        # 1. Count mechanism links
        mechanism_links = self.count_mechanism_links(justification)
        
        # 2. Classify cockroach type FIRST (overrides parity)
        cockroach_type = self.classify_cockroach_type(justification, effect)
        
        # 3. Check for tautology (with effect)
        is_tautology = self.detect_tautology(justification, effect)
        
        # 4. Check for indicator-as-mechanism
        is_indicator = self.detect_indicator_as_mechanism(justification)
        
        # 5. Determine result - COCKROACH TYPE TAKES PRIORITY
        if cockroach_type is not None:
            result = ValveTestResult.COCKROACH
            confidence = 0.9
            reasoning = f"Cockroach detected ({cockroach_type.value}): {self._cockroach_reasoning(cockroach_type)}"
        elif is_tautology:
            result = ValveTestResult.TAUTOLOGY
            cockroach_type = CockroachType.TAUTOLOGY
            confidence = 0.9
            reasoning = "Tautology detected: justification formally passes parity test but is circular"
        else:
            # Apply Parity Rule
            test_parity = (mechanism_links + 1) % 2
            if test_parity == 0:  # Even = Reinforcing
                result = ValveTestResult.COCKROACH
                cockroach_type = CockroachType.NO_ALTERNATIVES  # default
                confidence = 0.85
                reasoning = f"Even parity ({mechanism_links}+1={mechanism_links+1}): Reinforcing mechanism - Cockroach detected"
            else:  # Odd = Balancing
                result = ValveTestResult.VALID_SNAIL
                cockroach_type = None
                confidence = 0.8
                reasoning = f"Odd parity ({mechanism_links}+1={mechanism_links+1}): Balancing mechanism - Valid Snail"
        
        # Override for indicator-as-mechanism
        if is_indicator and result == ValveTestResult.VALID_SNAIL:
            result = ValveTestResult.COCKROACH
            cockroach_type = CockroachType.INDICATOR_AS_MECHANISM
            confidence = 0.9
            reasoning = "Indicator-as-mechanism detected: proxy presented as cause"
        
        detail = ValveTestResultDetail(
            result=result,
            coupling_id=coupling_id,
            mechanism_links=mechanism_links,
            test_parity=(mechanism_links + 1) % 2,
            cockroach_type=cockroach_type,
            confidence=confidence,
            reasoning=reasoning,
            mechanism_text=justification[:500],
            counterfactual_result="Consequence persists" if result != ValveTestResult.VALID_SNAIL else "Consequence blocked"
        )
        
        self.test_history.append(detail)
        return detail
    
    def _cockroach_reasoning(self, cockroach_type: CockroachType) -> str:
        """Generate reasoning text for cockroach type."""
        reasons = {
            CockroachType.MOTIVE_SUBSTITUTION: "Motive substitution: desire presented as mechanism",
            CockroachType.TAUTOLOGY: "Tautology: circular reasoning",
            CockroachType.INDICATOR_AS_MECHANISM: "Indicator-as-mechanism: proxy presented as cause",
            CockroachType.CONTRAPOSITION_ERROR: "Contraposition error: necessary confused with sufficient",
            CockroachType.NO_ALTERNATIVES: "No alternatives considered: single-path reasoning",
            CockroachType.LINGUISTIC_SMUGGLING: "Linguistic smuggling: hidden assumptions in grammar",
        }
        return reasons.get(cockroach_type, "Cockroach detected")
    
    def test_coupling(
        self,
        coupling: Dict[str, Any],
        coupling_id: str = ""
    ) -> ValveTestResultDetail:
        """Test a full coupling dict with precondition, justification, effect."""
        coupling_id = coupling_id or coupling.get("id", "unknown")
        justification = coupling.get("justification", coupling.get("mechanism", ""))
        effect = coupling.get("effect", coupling.get("consequence", ""))
        precondition = coupling.get("precondition", coupling.get("condition", ""))
        
        return self.run_valve_test(coupling_id, justification, coupling.get("effect", ""), precondition)
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get statistics from test history."""
        if not self.test_history:
            return {"total": 0}
        
        total = len(self.test_history)
        valid = sum(1 for r in self.test_history if r.result == ValveTestResult.VALID_SNAIL)
        cockroaches = sum(1 for r in self.test_history if r.result == ValveTestResult.COCKROACH)
        tautologies = sum(1 for r in self.test_history if r.result == ValveTestResult.TAUTOLOGY)
        
        cockroach_types: Dict[str, int] = {}
        for r in self.test_history:
            if r.cockroach_type:
                t = r.cockroach_type.value
                cockroach_types[t] = cockroach_types.get(t, 0) + 1
        
        return {
            "total_tests": total,
            "valid_snails": valid,
            "cockroaches": cockroaches,
            "tautologies": tautologies,
            "pass_rate": valid / total if total > 0 else 0,
            "cockroach_types": cockroach_types,
            "avg_confidence": sum(r.confidence for r in self.test_history) / total
        }
    
    def clear_history(self):
        """Clear test history."""
        self.test_history.clear()


# Convenience function for quick testing
def quick_valve_test(justification: str, effect: str = "") -> ValveTestResult:
    """Quick valve test returning just the result enum."""
    engine = ValveTestEngine()
    result = engine.run_valve_test("quick_test", justification, effect)
    return result.result


if __name__ == "__main__":
    # Quick demo
    engine = ValveTestEngine()
    
    # Test 1: Valid snail (mechanism)
    test1 = engine.run_valve_test(
        "test_1",
        "ЕСЛИ поменяю кухню, ТО появится время, ПОТОМУ ЧТО будет место для посудомойки и я сэкономлю время на мытье",
        "появится время"
    )
    print(f"Test 1 (Valid): {test1.result.value} - {test1.reasoning}")
    
    # Test 2: Cockroach - motive substitution
    test2 = engine.run_valve_test(
        "test_2",
        "ЕСЛИ поменяю кухню, ТО появится время, ПОТОМУ ЧТО мне очень важно саморазвитие",
        "появится время"
    )
    print(f"Test 2 (Motive substitution): {test2.result.value} - {test2.cockroach_type}")
    
    # Test 3: Tautology
    test3 = engine.run_valve_test(
        "test_3",
        "ЕСЛИ контролирую строителей, ТО качество, ПОТОМУ ЧТО строители работают хорошо только когда за ними наблюдают",
        "качество"
    )
    print(f"Test 3 (Tautology): {test3.result.value}")
    
    # Test 4: Indicator as mechanism
    test4 = engine.run_valve_test(
        "test_4",
        "ЕСЛИ поедем на дачу, ТО долго, ПОТОМУ ЧТО навигатор показывает красное",
        "долго"
    )
    print(f"Test 4 (Indicator): {test4.result.value} - {test4.cockroach_type}")
    
    print("\nStatistics:", engine.get_statistics())
"""
Curiosity Daemon - Autonomous SEEKING Drive
MCP server exposing observe/hypothesize/verify/consolidate tools.
"""

import asyncio
import json
import logging
import signal
import sys
from pathlib import Path
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field
from datetime import datetime
from collections import deque
from typing import Optional as Opt  # avoid conflict with local Optional

import yaml

try:
    from fastmcp import FastMCP
    FASTMCP_AVAILABLE = True
except ImportError:
    FASTMCP_AVAILABLE = False

try:
    import httpx
    HTTPX_AVAILABLE = True
except ImportError:
    HTTPX_AVAILABLE = False

CONFIG_PATH = Path(__file__).parent.parent.parent / "config.yaml"
SOUL_PATH = Path(__file__).parent.parent.parent / "CURIOSY_SOUL.md"

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | curiosity | %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)


@dataclass
class NoveltyEntry:
    observation_id: str
    timestamp: datetime
    content: str
    source: str
    novelty_score: float
    uncertainty_score: float
    relational_gaps: List[str]
    competence_delta: float
    context_tags: List[str]
    voice_routing: Dict[str, float]


@dataclass
class Hypothesis:
    id: str
    observation_ids: List[str]
    statement: str
    voice: str
    confidence: float
    falsification_criteria: str
    prers_impact: Dict[str, float]
    created_ts: datetime
    status: str = "pending"


class NoveltyBuffer:
    """Ring buffer for novelty-scored observations."""
    def __init__(self, max_size: int = 1000):
        self.buffer: deque = deque(maxlen=max_size)
    
    def add(self, entry: NoveltyEntry):
        self.buffer.append(entry)
    
    def get_recent(self, n: int = 10) -> List[NoveltyEntry]:
        return list(self.buffer)[-n:]
    
    def mean_novelty(self) -> float:
        if not self.buffer:
            return 0.0
        return sum(e.novelty_score for e in self.buffer) / len(self.buffer)
    
    def mean_uncertainty(self) -> float:
        if not self.buffer:
            return 0.0
        return sum(e.uncertainty_score for e in self.buffer) / len(self.buffer)


class RelationalGapTracker:
    """Tracks cross-domain gaps between observations."""
    def __init__(self):
        self.gaps: Dict[str, int] = {}
    
    def add_gaps(self, gaps: List[str]):
        for g in gaps:
            self.gaps[g] = self.gaps.get(g, 0) + 1
    
    def density(self) -> float:
        if not self.gaps:
            return 0.0
        # Normalize by total observations (simplified)
        return min(1.0, len(self.gaps) / 20.0)


class CompetenceTracker:
    """Tracks competence growth rate per domain."""
    def __init__(self):
        self.domain_scores: Dict[str, List[float]] = {}
    
    def record(self, domain: str, score: float):
        if domain not in self.domain_scores:
            self.domain_scores[domain] = []
        self.domain_scores[domain].append(score)
        # Keep last 50
        if len(self.domain_scores[domain]) > 50:
            self.domain_scores[domain] = self.domain_scores[domain][-50:]
    
    def growth_rate(self) -> float:
        if not self.domain_scores:
            return 0.0
        rates = []
        for scores in self.domain_scores.values():
            if len(scores) >= 2:
                rates.append(scores[-1] - scores[0])
        return sum(rates) / len(rates) if rates else 0.0


class CuriosityDaemon:
    """Main curiosity daemon with MCP server."""
    
    def __init__(self, config: dict):
        self.config = config
        # Support both config structures
        self.cycle_interval = config.get("cycle_interval_sec", config.get("tick_interval", 60))
        self.novelty_threshold = config.get("novelty_threshold", config.get("novelty_buffer", {}).get("surprise_threshold", 0.6))
        
        self.voice_weights = config.get("voice_weights", {
            "tatsuya": 1.0, "miyuki": 1.0, "erika": 1.0, "mikihiko": 1.0, "pixie": 1.5
        })
        
        safety = config.get("safety_gate", config.get("safety", {}))
        self.stress_threshold = safety.get("stress_threshold", 0.7)
        self.coherence_threshold = safety.get("coherence_threshold", 0.3)
        
        # Drive weights
        self.uncertainty_weight = config.get("uncertainty_weight", 1.0)
        self.relational_gap_weight = config.get("relational_gap_weight", 2.5)
        self.competence_weight = config.get("competence_weight", 0.8)
        
        # State
        self.novelty_buffer = NoveltyBuffer()
        self.gap_tracker = RelationalGapTracker()
        self.competence_tracker = CompetenceTracker()
        self.hypotheses: Dict[str, Hypothesis] = {}
        self.drive_level = 0.0
        self.cycles_completed = 0
        self.last_cycle_ts: Optional[datetime] = None
        
        # MCP server
        if FASTMCP_AVAILABLE:
            self.mcp: Optional[FastMCP] = FastMCP("curiosity")
            self._register_tools()
        else:
            self.mcp = None
            logger.warning("FastMCP not available - MCP server disabled")
    
    def _register_tools(self):
        """Register MCP tools."""
        if self.mcp is None:
            return
        
        @self.mcp.tool()
        async def observe(
            source: str,
            uri: str,
            query: str = "",
            context_tags: Optional[List[str]] = None,
            priority: float = 0.5
        ) -> Dict[str, Any]:
            """Ingest raw observation from any source."""
            obs_id = f"obs_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
            
            # Simulate novelty/uncertainty scoring (would use WorldModel in production)
            novelty = min(1.0, priority + 0.3)
            uncertainty = min(1.0, 0.5 + priority * 0.3)
            tags = context_tags or []
            gaps = [f"gap_{tag}" for tag in tags]
            
            entry = NoveltyEntry(
                observation_id=obs_id,
                timestamp=datetime.now(),
                content=query or f"Observation from {source}: {uri}",
                source=source,
                novelty_score=novelty,
                uncertainty_score=uncertainty,
                relational_gaps=gaps,
                competence_delta=0.0,
                context_tags=tags,
                voice_routing={v: novelty * w for v, w in self.voice_weights.items()}
            )
            
            self.novelty_buffer.add(entry)
            self.gap_tracker.add_gaps(gaps)
            
            return {
                "observation_id": obs_id,
                "content_preview": entry.content[:200],
                "novelty_score": novelty,
                "uncertainty_score": uncertainty,
                "relational_gaps": gaps
            }
        
        @self.mcp.tool()
        async def hypothesize(
            observation_ids: List[str],
            voice_perspective: str = "synthesis",
            hypothesis_count: int = 3,
            constraint: str = "falsifiable"
        ) -> Dict[str, Any]:
            """Generate hypotheses explaining observations."""
            hypotheses = []
            
            # Get observations
            observations = []
            for oid in observation_ids:
                for entry in self.novelty_buffer.buffer:
                    if entry.observation_id == oid:
                        observations.append(entry)
                        break
            
            if not observations:
                return {"hypotheses": []}
            
            voices = list(self.voice_weights.keys()) if voice_perspective == "synthesis" else [voice_perspective]
            
            for voice in voices:
                for i in range(min(hypothesis_count, 2)):
                    hyp_id = f"hyp_{voice}_{datetime.now().strftime('%H%M%S')}_{i}"
                    hyp = Hypothesis(
                        id=hyp_id,
                        observation_ids=observation_ids,
                        statement=f"[{voice}] Hypothesis about {observations[0].context_tags}: {constraint} explanation",
                        voice=voice,
                        confidence=0.7,
                        falsification_criteria=f"Find counter-evidence for {voice} perspective",
                        prers_impact={f"PRER-{j}": 0.05 for j in range(1, 4)},
                        created_ts=datetime.now()
                    )
                    self.hypotheses[hyp_id] = hyp
                    hypotheses.append({
                        "id": hyp_id,
                        "statement": hyp.statement,
                        "confidence": hyp.confidence,
                        "falsification_criteria": hyp.falsification_criteria,
                        "voice": voice,
                        "prers_impact": hyp.prers_impact
                    })
            
            return {"hypotheses": hypotheses}
        
        @self.mcp.tool()
        async def verify(
            hypothesis_ids: List[str],
            method: str = "citation_search",
            evidence_threshold: float = 0.7
        ) -> Dict[str, Any]:
            """Verify/falsify hypotheses."""
            results = []
            
            for hyp_id in hypothesis_ids:
                hyp = self.hypotheses.get(hyp_id)
                if not hyp:
                    results.append({
                        "hypothesis_id": hyp_id,
                        "status": "inconclusive",
                        "evidence": ["Hypothesis not found"],
                        "confidence_delta": 0.0,
                        "new_gaps": []
                    })
                    continue
                
                import random
                status = random.choice(["supported", "partial", "inconclusive"])
                conf_delta = 0.1 if status == "supported" else (-0.1 if status == "falsified" else 0.0)
                
                hyp.status = status
                hyp.confidence = max(0.0, min(1.0, hyp.confidence + conf_delta))
                
                results.append({
                    "hypothesis_id": hyp_id,
                    "status": status,
                    "evidence": [f"Simulated {method} evidence for {hyp.voice}"],
                    "confidence_delta": conf_delta,
                    "new_gaps": [f"gap_after_{method}"]
                })
            
            return {"results": results}
        
        @self.mcp.tool()
        async def consolidate(
            verified_hypotheses: List[str],
            target: str = "hindsight",
            context_note: str = ""
        ) -> Dict[str, Any]:
            """Write verified insights to long-term memory."""
            consolidated = 0
            deltas = {}
            
            for hyp_id in verified_hypotheses:
                hyp = self.hypotheses.get(hyp_id)
                if hyp and hyp.status == "supported":
                    consolidated += 1
                    for k, v in hyp.prers_impact.items():
                        deltas[k] = deltas.get(k, 0) + v
            
            return {
                "consolidated_count": consolidated,
                "evolution_deltas": deltas,
                "wiki_entries": [f"wiki_{h}" for h in verified_hypotheses],
                "hindsight_ids": [f"hindsight_{h}" for h in verified_hypotheses]
            }
        
        @self.mcp.tool()
        async def status() -> Dict[str, Any]:
            """Get daemon state."""
            return {
                "novelty_buffer_size": len(self.novelty_buffer.buffer),
                "hypothesis_queue_depth": len([h for h in self.hypotheses.values() if h.status == "pending"]),
                "verification_pending": len([h for h in self.hypotheses.values() if h.status == "pending"]),
                "drive_levels": {
                    "novelty": self.novelty_buffer.mean_novelty(),
                    "uncertainty": self.novelty_buffer.mean_uncertainty(),
                    "relational_gaps": self.gap_tracker.density(),
                    "competence_growth": self.competence_tracker.growth_rate()
                },
                "last_cycle_ts": self.last_cycle_ts.isoformat() if self.last_cycle_ts else None,
                "cycles_completed": self.cycles_completed
            }
        
        @self.mcp.tool()
        async def configure(
            novelty_threshold: Optional[float] = None,
            uncertainty_weight: Optional[float] = None,
            relational_gap_weight: Optional[float] = None,
            competence_weight: Optional[float] = None,
            safety_gate_stress_threshold: Optional[float] = None,
            safety_gate_coherence_threshold: Optional[float] = None,
            cycle_interval_sec: Optional[int] = None
        ) -> Dict[str, Any]:
            """Adjust curiosity drive parameters at runtime."""
            updated = {}
            if novelty_threshold is not None:
                self.novelty_threshold = novelty_threshold
                updated["novelty_threshold"] = novelty_threshold
            if cycle_interval_sec is not None:
                self.cycle_interval = cycle_interval_sec
                updated["cycle_interval_sec"] = cycle_interval_sec
            if safety_gate_stress_threshold is not None:
                self.stress_threshold = safety_gate_stress_threshold
                updated["stress_threshold"] = safety_gate_stress_threshold
            if safety_gate_coherence_threshold is not None:
                self.coherence_threshold = safety_gate_coherence_threshold
                updated["coherence_threshold"] = safety_gate_coherence_threshold
            
            return {"updated": updated, "effective": {
                "novelty_threshold": self.novelty_threshold,
                "cycle_interval_sec": self.cycle_interval,
                "stress_threshold": self.stress_threshold,
                "coherence_threshold": self.coherence_threshold
            }}
    
    def compute_drive(self, stress: float = 0.0, coherence: float = 1.0) -> float:
        """Compute curiosity drive level."""
        # Safety gate
        if stress > self.stress_threshold or coherence < self.coherence_threshold:
            return 0.0
        
        weights = self.config.get("uncertainty_weight", 1.0), self.config.get("relational_gap_weight", 2.5), self.config.get("competence_weight", 0.8)
        drive = (
            1.0 * self.novelty_buffer.mean_novelty() +
            weights[0] * self.novelty_buffer.mean_uncertainty() +
            weights[1] * self.gap_tracker.density() +
            weights[2] * self.competence_tracker.growth_rate()
        )
        
        self.drive_level = min(1.0, max(0.0, drive))
        return self.drive_level
    
    async def run_cycle(self):
        """Single curiosity cycle."""
        self.cycles_completed += 1
        self.last_cycle_ts = datetime.now()
        logger.info(f"Curiosity cycle #{self.cycles_completed} completed")
    
    async def start(self):
        """Start daemon with MCP server."""
        if self.mcp:
            logger.info("Starting Curiosity MCP server on port 8790")
            # FastMCP handles the server loop
            await self.mcp.run_http_async(port=8790)
        else:
            # Fallback: just run cycles
            logger.info("Running curiosity cycles (no MCP)")
            while True:
                await self.run_cycle()
                await asyncio.sleep(self.cycle_interval)


def load_config() -> dict:
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH) as f:
            return yaml.safe_load(f) or {}
    return {}


async def main():
    config = load_config()
    curiosity_config = config.get("curiosity", {})
    
    daemon = CuriosityDaemon(curiosity_config)
    
    # Handle signals
    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(shutdown(daemon)))
    
    await daemon.start()


async def shutdown(daemon: CuriosityDaemon):
    logger.info("Shutting down curiosity daemon...")
    # Cleanup here
    sys.exit(0)


if __name__ == "__main__":
    asyncio.run(main())
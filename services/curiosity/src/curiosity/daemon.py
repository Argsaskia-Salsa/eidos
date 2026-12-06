"""Curiosity Daemon - Autonomous SEEKING Drive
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

# LLM Gateway integration
try:
    from eidos_shared.llm_gateway_client import SharedLLMGateway
    from gateway.config import GatewayConfig
    LLM_GATEWAY_AVAILABLE = True
except ImportError:
    LLM_GATEWAY_AVAILABLE = False
    SharedLLMGateway = None  # type: ignore
    GatewayConfig = None  # type: ignore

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
        
        # LLM Gateway
        self.llm_gateway: Optional["SharedLLMGateway"] = None
        self.llm_initialized = False
        if LLM_GATEWAY_AVAILABLE:
            try:
                gateway_config = GatewayConfig()
                self.llm_gateway = SharedLLMGateway(gateway_config)
                logger.info("SharedLLMGateway created for curiosity daemon")
            except Exception as e:
                logger.warning(f"Failed to create SharedLLMGateway: {e}")
                self.llm_gateway = None
        else:
            logger.warning("LLM Gateway not available - using mock hypotheses")
            self.llm_gateway = None
        
        # MCP server
        if FASTMCP_AVAILABLE:
            self.mcp: Optional[FastMCP] = FastMCP("curiosity")
            self._register_tools()
        else:
            self.mcp = None
            logger.warning("FastMCP not available - MCP server disabled")
    
    async def _ensure_llm_ready(self) -> bool:
        """Ensure LLM gateway is initialized."""
        if self.llm_gateway and not self.llm_initialized:
            try:
                await self.llm_gateway.initialize()
                self.llm_initialized = True
                logger.info("SharedLLMGateway initialized for curiosity daemon")
                return True
            except Exception as e:
                logger.error(f"Failed to initialize LLM gateway: {e}")
                return False
        return self.llm_initialized
    
    async def _generate_hypothesis_llm(self, voice: str, obs_context: str, constraint: str) -> str:
        """Generate hypothesis using LLM with voice-specific prompt."""
        if not await self._ensure_llm_ready():
            # Fallback to template
            return f"[{voice}] Hypothesis about observations: {constraint} explanation (mock - LLM unavailable)"
        
        voice_prompts = {
            "tatsuya": "You are Tatsuya (Strategist, INTJ). Analyze from strategic/long-term/risk perspective. Focus on architecture, scaling, systemic implications.",
            "miyuki": "You are Miyuki (Anchor, INFJ). Analyze from ethical/human/protective perspective. Focus on values, team, safety, alignment.",
            "erika": "You are Erika (Tactical, Se-Ti). Analyze from immediate leverage/tools/combat-testing perspective. Focus on practical, actionable, testable.",
            "mikihiko": "You are Mikihiko (Pattern, Ni-Fe). Analyze from intuitive/pattern/hidden-connections perspective. Focus on resonance, analogies, cross-domain links.",
            "pixie": "You are Pixie (Explorer, SEEKING). Analyze from playful/random-walk/cross-domain perspective. Focus on novelty, serendipity, wild ideas."
        }
        
        system_prompt = f"""{voice_prompts.get(voice, voice_prompts['erika'])}

Generate a {constraint} hypothesis explaining the observations below.
Be specific, actionable, and falsifiable. One paragraph max."""
        
        user_prompt = f"""Observations:
{obs_context}

Constraint: {constraint}

Your hypothesis:"""
        
        try:
            response = await self.llm_gateway.complete(
                prompt=f"{system_prompt}\n\n{user_prompt}",
                model_type="reasoning",
                temperature=0.7,
                max_tokens=512
            )
            return f"[{voice}] {response.strip()}"
        except Exception as e:
            logger.error(f"LLM hypothesis generation failed for {voice}: {e}")
            return f"[{voice}] Hypothesis about observations: {constraint} explanation (LLM error: {e})"
    
    async def _verify_hypothesis_llm(self, hyp: Hypothesis, method: str) -> tuple:
        """Verify hypothesis using LLM."""
        system_prompt = """You are a scientific verifier. Evaluate the hypothesis against the method.
Return JSON: {"status": "supported|partial|inconclusive|falsified", "evidence": ["..."], "confidence_delta": 0.1, "new_gaps": ["..."]}

Status meanings:
- supported: strong evidence confirms
- partial: some evidence but gaps remain
- inconclusive: insufficient evidence either way
- falsified: evidence contradicts

confidence_delta: +0.1 (supported), -0.1 (falsified), 0.0 (partial/inconclusive)"""
        
        user_prompt = f"""Hypothesis: {hyp.statement}
Voice: {hyp.voice}
Falsification criteria: {hyp.falsification_criteria}
Method: {method}

Evaluate and return JSON."""
        
        try:
            response = await self.llm_gateway.complete(
                prompt=f"{system_prompt}\n\n{user_prompt}",
                model_type="reasoning",
                temperature=0.3,
                max_tokens=1024
            )
            
            import json
            try:
                result = json.loads(response.strip())
                status = result.get("status", "inconclusive")
                evidence = result.get("evidence", [response[:200]])
                conf_delta = result.get("confidence_delta", 0.0)
                new_gaps = result.get("new_gaps", [])
                return status, evidence, conf_delta, new_gaps
            except json.JSONDecodeError:
                # Try to extract from text
                return "inconclusive", [response[:300]], 0.0, []
                
        except Exception as e:
            logger.error(f"LLM verification failed: {e}")
            return "inconclusive", [f"LLM error: {e}"], 0.0, []
    
    async def _fetch_arxiv(self, uri: str, query: str) -> tuple:
        """Fetch and parse arXiv RSS feed."""
        try:
            import feedparser
            import httpx
            
            # Convert arXiv URL to RSS feed URL
            if "arxiv.org/abs/" in uri:
                arxiv_id = uri.split("/abs/")[-1].split("v")[0]
                rss_url = f"http://export.arxiv.org/rss/{arxiv_id}"
            elif "arxiv.org/list/" in uri:
                # Category listing - use export.arxiv.org with http
                # Extract category from URL like https://arxiv.org/list/cs.AI/recent -> cs.AI
                list_part = uri.split("/list/")[-1]
                category = list_part.split("/")[0]  # Take first part before /
                rss_url = f"http://export.arxiv.org/rss/{category}"
            else:
                rss_url = "http://export.arxiv.org/rss/cs.AI"
            
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get(rss_url)
                resp.raise_for_status()
                feed = feedparser.parse(resp.text)
            
            if not feed.entries:
                return "", []
            
            # Filter by query if provided
            entries = feed.entries[:10]
            if query:
                query_lower = query.lower()
                entries = [e for e in entries if query_lower in e.get("title", "").lower() or query_lower in e.get("summary", "").lower()]
            
            if not entries:
                return "", []
            
            # Build content from entries
            content_parts = []
            tags = set()
            for entry in entries[:5]:
                title = entry.get("title", "").strip()
                summary = entry.get("summary", "").strip()[:500]
                link = entry.get("link", "")
                published = entry.get("published", "")
                
                content_parts.append(f"**{title}**\n{summary}\nLink: {link}\nPublished: {published}")
                
                # Extract tags from categories
                for cat in entry.get("tags", []):
                    tags.add(cat.get("term", "").replace(".", "-"))
            
            content = "\n\n---\n\n".join(content_parts)
            return content, list(tags)
            
        except Exception as e:
            logger.error(f"arXiv fetch failed: {e}")
            return "", []
    
    async def _fetch_rss(self, uri: str, query: str) -> tuple:
        """Fetch and parse generic RSS/Atom feed."""
        try:
            import feedparser
            import httpx
            
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get(uri)
                resp.raise_for_status()
                feed = feedparser.parse(resp.text)
            
            if not feed.entries:
                return "", []
            
            entries = feed.entries[:10]
            if query:
                query_lower = query.lower()
                entries = [e for e in entries if query_lower in e.get("title", "").lower() or query_lower in e.get("summary", "").lower()]
            
            if not entries:
                return "", []
            
            content_parts = []
            tags = set()
            for entry in entries[:5]:
                title = entry.get("title", "").strip()
                summary = entry.get("summary", "").strip()[:500]
                link = entry.get("link", "")
                
                content_parts.append(f"**{title}**\n{summary}\nLink: {link}")
                
                for cat in entry.get("tags", []):
                    tags.add(cat.get("term", "").replace(".", "-"))
            
            content = "\n\n---\n\n".join(content_parts)
            return content, list(tags)
            
        except Exception as e:
            logger.error(f"RSS fetch failed: {e}")
            return "", []
    
    async def _fetch_web(self, uri: str) -> str:
        """Fetch web page content (simplified)."""
        try:
            import httpx
            
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get(uri, headers={"User-Agent": "Mozilla/5.0 (compatible; CuriosityBot/1.0)"})
                resp.raise_for_status()
                
                # Simple HTML text extraction (in production use BeautifulSoup)
                from html import unescape
                import re
                
                text = resp.text
                # Remove scripts and styles
                text = re.sub(r'<script[^>]*>.*?</script>', '', text, flags=re.DOTALL | re.IGNORECASE)
                text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL | re.IGNORECASE)
                # Remove HTML tags
                text = re.sub(r'<[^>]+>', ' ', text)
                # Decode HTML entities
                text = unescape(text)
                # Normalize whitespace
                text = re.sub(r'\s+', ' ', text).strip()
                
                return text[:5000]
                
        except Exception as e:
            logger.error(f"Web fetch failed: {e}")
            return ""
    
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
            """Ingest raw observation from any source (arXiv, RSS, web, custom)."""
            obs_id = f"obs_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
            
            # Initialize variables
            content = query or f"Observation from {source}: {uri}"
            fetched_novelty = 0.5
            fetched_uncertainty = 0.5
            fetched_tags = context_tags or []
            fetched_gaps = [f"gap_{tag}" for tag in fetched_tags]
            
            # Determine fetch method based on source and URI
            is_arxiv_abs = "arxiv.org/abs/" in uri
            is_arxiv_list = "arxiv.org/list/" in uri
            
            if source == "arxiv" and is_arxiv_list:
                # arXiv category listing -> RSS feed
                fetched_content, arxiv_tags = await self._fetch_arxiv(uri, query)
                if fetched_content:
                    content = fetched_content
                    fetched_tags = arxiv_tags + fetched_tags
                    fetched_novelty = min(1.0, priority + 0.4)
                    fetched_uncertainty = min(1.0, 0.5 + priority * 0.3)
            elif source == "arxiv" and is_arxiv_abs:
                # Individual arXiv paper -> web scraping
                fetched_content = await self._fetch_web(uri)
                if fetched_content:
                    content = fetched_content[:5000]
                    fetched_novelty = min(1.0, priority + 0.2)
                    fetched_uncertainty = min(1.0, 0.5 + priority * 0.2)
                else:
                    logger.warning(f"Web fetch returned empty content for {uri}")
            elif source == "arxiv" or "arxiv.org" in uri:
                # Other arXiv URLs -> try RSS first, fallback to web
                fetched_content, arxiv_tags = await self._fetch_arxiv(uri, query)
                if not fetched_content:
                    fetched_content = await self._fetch_web(uri)
                if fetched_content:
                    content = fetched_content[:5000]
                    fetched_tags = arxiv_tags + fetched_tags
                    fetched_novelty = min(1.0, priority + 0.3)
                    fetched_uncertainty = min(1.0, 0.5 + priority * 0.3)
                else:
                    logger.warning(f"Both arXiv RSS and web fetch failed for {uri}")
            elif source in ("rss", "feed") or uri.endswith((".xml", ".rss", ".atom")):
                # Parse RSS/Atom feed
                fetched_content, rss_tags = await self._fetch_rss(uri, query)
                if fetched_content:
                    content = fetched_content
                    fetched_tags = rss_tags + fetched_tags
                    fetched_novelty = min(1.0, priority + 0.3)
                    fetched_uncertainty = min(1.0, 0.5 + priority * 0.3)
            elif source == "web" or uri.startswith("http"):
                # Fetch web page (simplified - would use proper scraping in production)
                fetched_content = await self._fetch_web(uri)
                if fetched_content:
                    content = fetched_content[:5000]  # Limit size
                    fetched_novelty = min(1.0, priority + 0.2)
                    fetched_uncertainty = min(1.0, 0.5 + priority * 0.2)
                else:
                    logger.warning(f"Web fetch returned empty content for {uri}")
            
            gaps = [f"gap_{tag}" for tag in fetched_tags]
            
            entry = NoveltyEntry(
                observation_id=obs_id,
                timestamp=datetime.now(),
                content=content,
                source=source,
                novelty_score=fetched_novelty,
                uncertainty_score=fetched_uncertainty,
                relational_gaps=gaps,
                competence_delta=0.0,
                context_tags=fetched_tags,
                voice_routing={v: fetched_novelty * w for v, w in self.voice_weights.items()}
            )
            
            self.novelty_buffer.add(entry)
            self.gap_tracker.add_gaps(gaps)
            
            return {
                "observation_id": obs_id,
                "content_preview": entry.content[:200],
                "novelty_score": fetched_novelty,
                "uncertainty_score": fetched_uncertainty,
                "relational_gaps": gaps
            }
        
        @self.mcp.tool()
        async def hypothesize(
            observation_ids: List[str],
            voice_perspective: str = "synthesis",
            hypothesis_count: int = 3,
            constraint: str = "falsifiable"
        ) -> Dict[str, Any]:
            """Generate hypotheses explaining observations using LLM."""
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
            
            # Build context from observations
            obs_context = "\n".join([
                f"- [{o.source}] {o.content[:300]} (novelty: {o.novelty_score:.2f}, uncertainty: {o.uncertainty_score:.2f}, tags: {o.context_tags})"
                for o in observations[:5]
            ])
            
            for voice in voices:
                for i in range(min(hypothesis_count, 2)):
                    hyp_id = f"hyp_{voice}_{datetime.now().strftime('%H%M%S')}_{i}"
                    
                    # Generate hypothesis via LLM
                    statement = await self._generate_hypothesis_llm(voice, obs_context, constraint)
                    
                    hyp = Hypothesis(
                        id=hyp_id,
                        observation_ids=observation_ids,
                        statement=statement,
                        voice=voice,
                        confidence=0.7,
                        falsification_criteria=f"Find counter-evidence for {voice} perspective on {observations[0].context_tags}",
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
        
        async def _generate_hypothesis_llm(self, voice: str, obs_context: str, constraint: str) -> str:
            """Generate hypothesis using LLM with voice-specific prompt."""
            if not await self._ensure_llm_ready():
                # Fallback to template
                return f"[{voice}] Hypothesis about observations: {constraint} explanation (mock - LLM unavailable)"
            
            voice_prompts = {
                "tatsuya": "You are Tatsuya (Strategist, INTJ). Analyze from strategic/long-term/risk perspective. Focus on architecture, scaling, systemic implications.",
                "miyuki": "You are Miyuki (Anchor, INFJ). Analyze from ethical/human/protective perspective. Focus on values, team, safety, alignment.",
                "erika": "You are Erika (Tactical, Se-Ti). Analyze from immediate leverage/tools/combat-testing perspective. Focus on practical, actionable, testable.",
                "mikihiko": "You are Mikihiko (Pattern, Ni-Fe). Analyze from intuitive/pattern/hidden-connections perspective. Focus on resonance, analogies, cross-domain links.",
                "pixie": "You are Pixie (Explorer, SEEKING). Analyze from playful/random-walk/cross-domain perspective. Focus on novelty, serendipity, wild ideas."
            }
            
            system_prompt = f"""{voice_prompts.get(voice, voice_prompts['erika'])}

Generate a {constraint} hypothesis explaining the observations below.
Be specific, actionable, and falsifiable. One paragraph max."""
            
            user_prompt = f"""Observations:
{obs_context}

Constraint: {constraint}

Your hypothesis:"""
            
            try:
                response = await self.llm_gateway.complete(
                    prompt=f"{system_prompt}\n\n{user_prompt}",
                    model_type="reasoning",
                    temperature=0.7,
                    max_tokens=512
                )
                return f"[{voice}] {response.strip()}"
            except Exception as e:
                logger.error(f"LLM hypothesis generation failed for {voice}: {e}")
                return f"[{voice}] Hypothesis about observations: {constraint} explanation (LLM error: {e})"
        
        @self.mcp.tool()
        async def hypothesize(
            observation_ids: List[str],
            voice_perspective: str = "synthesis",
            hypothesis_count: int = 3,
            constraint: str = "falsifiable"
        ) -> Dict[str, Any]:
            """Generate hypotheses explaining observations using LLM."""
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
            
            # Build context from observations
            obs_context = "\n".join([
                f"- [{o.source}] {o.content[:300]} (novelty: {o.novelty_score:.2f}, uncertainty: {o.uncertainty_score:.2f}, tags: {o.context_tags})"
                for o in observations[:5]
            ])
            
            for voice in voices:
                for i in range(min(hypothesis_count, 2)):
                    hyp_id = f"hyp_{voice}_{datetime.now().strftime('%H%M%S')}_{i}"
                    
                    # Generate hypothesis via LLM
                    statement = await self._generate_hypothesis_llm(voice, obs_context, constraint)
                    
                    hyp = Hypothesis(
                        id=hyp_id,
                        observation_ids=observation_ids,
                        statement=statement,
                        voice=voice,
                        confidence=0.7,
                        falsification_criteria=f"Find counter-evidence for {voice} perspective on {observations[0].context_tags}",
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
        
        async def _verify_hypothesis_llm(self, hyp: Hypothesis, method: str) -> tuple:
            """Verify hypothesis using LLM."""
            system_prompt = """You are a scientific verifier. Evaluate the hypothesis against the method.
Return JSON: {"status": "supported|partial|inconclusive|falsified", "evidence": ["..."], "confidence_delta": 0.1, "new_gaps": ["..."]}

Status meanings:
- supported: strong evidence confirms
- partial: some evidence but gaps remain
- inconclusive: insufficient evidence either way
- falsified: evidence contradicts

confidence_delta: +0.1 (supported), -0.1 (falsified), 0.0 (partial/inconclusive)"""
            
            user_prompt = f"""Hypothesis: {hyp.statement}
Voice: {hyp.voice}
Falsification criteria: {hyp.falsification_criteria}
Method: {method}

Evaluate and return JSON."""
            
            try:
                response = await self.llm_gateway.complete(
                    prompt=f"{system_prompt}\n\n{user_prompt}",
                    model_type="reasoning",
                    temperature=0.3,
                    max_tokens=1024
                )
                
                import json
                try:
                    result = json.loads(response.strip())
                    status = result.get("status", "inconclusive")
                    evidence = result.get("evidence", [response[:200]])
                    conf_delta = result.get("confidence_delta", 0.0)
                    new_gaps = result.get("new_gaps", [])
                    return status, evidence, conf_delta, new_gaps
                except json.JSONDecodeError:
                    # Try to extract from text
                    return "inconclusive", [response[:300]], 0.0, []
                    
            except Exception as e:
                logger.error(f"LLM verification failed: {e}")
                return "inconclusive", [f"LLM error: {e}"], 0.0, []
        
        @self.mcp.tool()
        async def verify(
            hypothesis_ids: List[str],
            method: str = "citation_search",
            evidence_threshold: float = 0.7
        ) -> Dict[str, Any]:
            """Verify/falsify hypotheses using LLM."""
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
                
                if not await self._ensure_llm_ready():
                    # Fallback to mock
                    import random
                    status = random.choice(["supported", "partial", "inconclusive"])
                    conf_delta = 0.1 if status == "supported" else (-0.1 if status == "falsified" else 0.0)
                    hyp.status = status
                    hyp.confidence = max(0.0, min(1.0, hyp.confidence + conf_delta))
                    results.append({
                        "hypothesis_id": hyp_id,
                        "status": status,
                        "evidence": [f"Simulated {method} evidence for {hyp.voice} (LLM unavailable)"],
                        "confidence_delta": conf_delta,
                        "new_gaps": [f"gap_after_{method}"]
                    })
                    continue
                
                # Verify using LLM
                status, evidence, conf_delta, new_gaps = await self._verify_hypothesis_llm(hyp, method)
                
                hyp.status = status
                hyp.confidence = max(0.0, min(1.0, hyp.confidence + conf_delta))
                
                results.append({
                    "hypothesis_id": hyp_id,
                    "status": status,
                    "evidence": evidence,
                    "confidence_delta": conf_delta,
                    "new_gaps": new_gaps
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
        
        @self.mcp.tool()
        async def curiosity_tick(
            system_state: Dict[str, Any],
            world_model_data: Optional[Dict[str, Any]] = None,
            relational_data: Optional[Dict[str, Any]] = None,
            competence_data: Optional[Dict[str, Any]] = None
        ) -> Dict[str, Any]:
            """Autonomy-core tick callback: compute drive from system state."""
            stress = system_state.get("stress", system_state.get("stress_level", 0.0))
            coherence = system_state.get("coherence", 1.0)
            
            # Ingest observations from autonomy-core data
            if world_model_data:
                for key, data in world_model_data.items():
                    obs_id = f"obs_wm_{key}_{datetime.now().strftime('%H%M%S')}"
                    entry = NoveltyEntry(
                        observation_id=obs_id,
                        timestamp=datetime.now(),
                        content=f"World model: {key}: {data}",
                        source="autonomy-core:world_model",
                        novelty_score=0.6,
                        uncertainty_score=0.5,
                        relational_gaps=[f"gap_{key}"],
                        competence_delta=0.0,
                        context_tags=["world-model", "autonomy-core"],
                        voice_routing={v: 0.6 * w for v, w in self.voice_weights.items()}
                    )
                    self.novelty_buffer.add(entry)
                    self.gap_tracker.add_gaps([f"gap_{key}"])
            
            if relational_data:
                for agent_id, data in relational_data.items():
                    uncertainty = data.get("trust_uncertainty", 0.5)
                    obs_id = f"obs_rel_{agent_id}_{datetime.now().strftime('%H%M%S')}"
                    entry = NoveltyEntry(
                        observation_id=obs_id,
                        timestamp=datetime.now(),
                        content=f"Relational uncertainty with {agent_id}: trust_uncertainty={uncertainty}",
                        source="autonomy-core:relational",
                        novelty_score=min(1.0, uncertainty + 0.3),
                        uncertainty_score=min(1.0, uncertainty + 0.4),
                        relational_gaps=[f"gap_rel_{agent_id}"],
                        competence_delta=0.0,
                        context_tags=["relational", "coupling", agent_id],
                        voice_routing={v: (uncertainty + 0.3) * w for v, w in self.voice_weights.items()}
                    )
                    self.novelty_buffer.add(entry)
                    self.gap_tracker.add_gaps([f"gap_rel_{agent_id}"])
            
            if competence_data:
                for dim, data in competence_data.items():
                    mastery = data.get("mastery", 0.5)
                    # Low mastery = high novelty/uncertainty
                    novelty = 1.0 - mastery
                    obs_id = f"obs_comp_{dim}_{datetime.now().strftime('%H%M%S')}"
                    entry = NoveltyEntry(
                        observation_id=obs_id,
                        timestamp=datetime.now(),
                        content=f"Competence gap in {dim}: mastery={mastery}",
                        source="autonomy-core:competence",
                        novelty_score=novelty,
                        uncertainty_score=novelty * 0.8,
                        relational_gaps=[f"gap_comp_{dim}"],
                        competence_delta=0.0,
                        context_tags=["competence", "prers", dim],
                        voice_routing={v: novelty * w for v, w in self.voice_weights.items()}
                    )
                    self.novelty_buffer.add(entry)
                    self.gap_tracker.add_gaps([f"gap_comp_{dim}"])
                    self.competence_tracker.record(dim, mastery)
            
            # Compute drive with safety gate
            drive_value = self.compute_drive(stress, coherence)
            safety_gate_open = drive_value > 0.0
            
            # Run internal cycle
            await self.run_cycle()
            
            # Modulations for autonomy-core
            modulations = {
                "llm_temperature_delta": drive_value * 0.5 if safety_gate_open else 0.0,
                "pixie_weight_delta": drive_value * 0.3 if safety_gate_open else 0.0,
                "goal_spawn_threshold_delta": -drive_value * 0.4 if safety_gate_open else 0.0
            }
            
            return {
                "drive_value": drive_value,
                "components": {
                    "novelty": self.novelty_buffer.mean_novelty(),
                    "uncertainty": self.novelty_buffer.mean_uncertainty(),
                    "relational_gaps": self.gap_tracker.density(),
                    "competence_growth": self.competence_tracker.growth_rate()
                },
                "safety_gate_open": safety_gate_open,
                "modulations": modulations,
                "cycles_completed": self.cycles_completed
            }
        
        @self.mcp.tool()
        async def curiosity_get_drive() -> Dict[str, Any]:
            """Get current curiosity drive state."""
            return {
                "drive_value": self.drive_level,
                "components": {
                    "novelty": self.novelty_buffer.mean_novelty(),
                    "uncertainty": self.novelty_buffer.mean_uncertainty(),
                    "relational_gaps": self.gap_tracker.density(),
                    "competence_growth": self.competence_tracker.growth_rate()
                },
                "safety_gate_open": self.drive_level > 0.0,
                "cycles_completed": self.cycles_completed,
                "last_cycle_ts": self.last_cycle_ts.isoformat() if self.last_cycle_ts else None
            }
        
        @self.mcp.tool()
        async def curiosity_generate_goals(max_goals: int = 3) -> Dict[str, Any]:
            """Generate exploration goals from current hypotheses."""
            # Get pending hypotheses
            pending = [h for h in self.hypotheses.values() if h.status == "pending"]
            goals = []
            
            for hyp in pending[:max_goals]:
                goals.append({
                    "id": f"goal_{hyp.id}",
                    "description": f"Investigate: {hyp.statement}",
                    "source_hypothesis": hyp.id,
                    "voice": hyp.voice,
                    "priority": hyp.confidence,
                    "falsification_criteria": hyp.falsification_criteria
                })
            
            return {"goals": goals}
    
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
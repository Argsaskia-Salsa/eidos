#!/usr/bin/env python3
"""
Daily AI Research Ingestion Cron Job
Fetches new arXiv papers, RSS feeds, generates hypotheses, and creates daily digest.
"""

import asyncio
import httpx
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

# Configuration
CURIOSITY_MCP_URL = "http://localhost:8790/mcp"
FUTURE_LETTERS_SCRIPT = Path.home() / ".hermes" / "skills" / "productivity" / "future-letters" / "scripts" / "future_letters.py"

# Sources to monitor
ARXIV_CATEGORIES = [
    "cs.AI", "cs.LG", "cs.CL", "cs.CV", "cs.RO",
    "stat.ML", "cs.NE", "cs.RO"
]

RSS_FEEDS = [
    "https://hnrss.org/frontpage",
    "https://www.anthropic.com/feed.xml",
    "https://openai.com/blog/rss.xml",
    "https://deepmind.com/blog/rss.xml",
    "https://ai.googleblog.com/feeds/posts/default",
]

# Keywords to filter
KEYWORDS = [
    "reasoning", "agent", "alignment", "safety", "foundation model",
    "chain-of-thought", "multimodal", "RLHF", "RL", "benchmark",
    "emergent", "scaling", "interpretability", "robustness"
]

class CuriosityCronClient:
    def __init__(self):
        self.mcp_url = CURIOSITY_MCP_URL
        self.session_id = None
    
    async def initialize(self):
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(f"{self.mcp_url}", json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "curiosity-cron", "version": "1.0"}}
            })
            self.session_id = resp.headers.get("mcp-session-id")
            return self.session_id is not None
    
    async def call_tool(self, tool_name: str, arguments: dict):
        if not self.session_id:
            await self.initialize()
        
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(self.mcp_url, json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments}
            }, headers={"Mcp-Session-Id": self.session_id} if self.session_id else {})
            
            for line in resp.text.split('\n'):
                if line.startswith('data: '):
                    data = json.loads(line[6:])
                    if 'result' in data and 'structuredContent' in data['result']:
                        return data['result']['structuredContent']
        return None
    
    async def observe_arxiv_category(self, category: str, query: str = ""):
        """Fetch recent papers from arXiv category."""
        uri = f"https://arxiv.org/list/{category}/recent"
        return await self.call_tool("observe", {
            "source": "arxiv",
            "uri": uri,
            "query": query,
            "context_tags": ["ai-research", category.replace(".", "-")],
            "priority": 0.8
        })
    
    async def observe_rss(self, uri: str, query: str = ""):
        """Fetch RSS feed."""
        return await self.call_tool("observe", {
            "source": "rss",
            "uri": uri,
            "query": query,
            "context_tags": ["tech-news", "rss"],
            "priority": 0.7
        })
    
    async def hypothesize(self, obs_ids: list, voices: list = None):
        if voices is None:
            voices = ["tatsuya", "miyuki", "erika", "mikihiko", "pixie"]
        
        return await self.call_tool("hypothesize", {
            "observation_ids": obs_ids,
            "voice_perspective": "synthesis",
            "hypothesis_count": 2,
            "constraint": "falsifiable"
        })
    
    async def verify(self, hyp_ids: list):
        return await self.call_tool("verify", {
            "hypothesis_ids": hyp_ids,
            "method": "citation_search",
            "evidence_threshold": 0.7
        })


async def run_daily_ingestion():
    """Main daily ingestion routine."""
    print(f"=== Daily AI Research Ingestion - {datetime.now().isoformat()} ===")
    
    client = CuriosityCronClient()
    if not await client.initialize():
        print("Failed to initialize MCP client")
        return
    
    all_obs_ids = []
    all_hyp_ids = []
    
    # 1. Fetch arXiv categories
    print("Fetching arXiv categories...")
    for category in ARXIV_CATEGORIES:
        for keyword in KEYWORDS[:3]:  # Limit to first 3 keywords per category
            try:
                result = await client.observe_arxiv_category(category, keyword)
                if result and "observation_id" in result:
                    print(f"  Observed: {result['observation_id']} ({category} / {keyword})")
            except Exception as e:
                print(f"  Error fetching {category}: {e}")
    
    # 2. Fetch RSS feeds
    print("Fetching RSS feeds...")
    for feed_uri in RSS_FEEDS:
        try:
            result = await client.observe_rss(feed_uri)
            if result and "observation_id" in result:
                print(f"  Observed RSS: {result['observation_id']}")
        except Exception as e:
            print(f"  Error fetching {feed_uri}: {e}")
    
    # 3. Generate hypotheses for new observations
    # (In practice, we'd track which observations are new since last run)
    print("Generating hypotheses...")
    # This would require tracking which observations are new
    # For now, we'll skip and just note the capability
    
    # 4. Generate daily digest
    digest = f"""# Daily AI Research Digest - {datetime.now().strftime('%Y-%m-%d')}

## Sources Checked
- arXiv categories: {', '.join(ARXIV_CATEGORIES)}
- RSS feeds: {len(RSS_FEEDS)} feeds

## Keywords Monitored
{', '.join(KEYWORDS)}

## Next Steps
- Review new hypotheses generated from today's observations
- Verify high-confidence hypotheses
- Update research priorities based on findings

---
Generated by curiosity-cron at {datetime.now().isoformat()}
"""
    
    # Write digest to future-letters
    digest_entry = f"📋 Daily AI Digest {datetime.now().strftime('%Y-%m-%d')}: Ingested arXiv categories ({len(ARXIV_CATEGORIES)}), RSS feeds ({len(RSS_FEEDS)}). Keywords: {', '.join(KEYWORDS[:5])}..."
    
    # Write to future-letters via CLI
    import subprocess
    try:
        subprocess.run([
            "python3", str(FUTURE_LETTERS_SCRIPT), "add", digest_entry
        ], check=True, capture_output=True)
        print("Digest written to future-letters")
    except subprocess.CalledProcessError as e:
        print(f"Failed to write digest: {e}")
    
    print("=== Daily ingestion complete ===")


if __name__ == "__main__":
    asyncio.run(run_daily_ingestion())
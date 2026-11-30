"""Identity Evolution Plugin — injects the evolution vector from the identity service
into the system prompt and session context.

Hooks:
- build_system_prompt: injects evolution vector into the identity section of the system prompt
- on_session_start: adds evolution vector to session context for future-letters

Configuration:
- IDENTITY_SERVICE_URL: base URL of the identity service (default: http://localhost:8776)
- CACHE_TTL_SECONDS: cache TTL for evolution vector (default: 300)
- TIMEOUT_SECONDS: HTTP request timeout (default: 2.0)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
import threading
from pathlib import Path
from typing import Any
from urllib.request import urlopen
from urllib.error import URLError, HTTPError

logger = logging.getLogger("hermes.plugins.identity_evolution")
logger.info("Identity Evolution plugin module loaded")

# Configuration
IDENTITY_SERVICE_URL = os.getenv("IDENTITY_SERVICE_URL", "http://localhost:8776")
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "300"))
TIMEOUT_SECONDS = float(os.getenv("TIMEOUT_SECONDS", "2.0"))

# Cache for evolution vector
_evolution_cache: dict[str, Any] = {}
_cache_lock = threading.Lock()
_last_fetch_time = 0.0


def _fetch_identity_data() -> dict[str, Any] | None:
    """Fetch evolution vector and SOUL.md content from identity service."""
    try:
        # Fetch evolution vector
        with urlopen(f"{IDENTITY_SERVICE_URL}/api/identity", timeout=TIMEOUT_SECONDS) as resp:
            identity_data = json.loads(resp.read().decode())
        
        # Fetch SOUL.md content
        with urlopen(f"{IDENTITY_SERVICE_URL}/api/soul", timeout=TIMEOUT_SECONDS) as resp:
            soul_data = json.loads(resp.read().decode())
        
        return {
            "evolution_vector": identity_data.get("evolution_vector", {}),
            "soul_content": soul_data.get("content", "").strip(),
            "last_updated": soul_data.get("modified", 0),
        }
    except (URLError, HTTPError, json.JSONDecodeError, TimeoutError) as e:
        logger.warning(f"identity_evolution: failed to fetch identity data: {e}")
        return None


def _get_cached_evolution() -> dict[str, Any] | None:
    """Get cached evolution data, fetching if needed."""
    global _last_fetch_time, _evolution_cache
    
    now = time.time()
    with _cache_lock:
        if _evolution_cache and (now - _last_fetch_time) < CACHE_TTL_SECONDS:
            return _evolution_cache
        
        data = _fetch_identity_data()
        if data:
            _evolution_cache = data
            _last_fetch_time = now
            return data
        return None


def _format_evolution_for_prompt(evolution: dict[str, float], last_updated: float) -> str:
    """Format evolution vector for system prompt injection."""
    from datetime import datetime
    
    ts = datetime.fromtimestamp(last_updated).strftime('%Y-%m-%d %H:%M:%S') if last_updated else 'never'
    return f"""
## Current Evolution Vector
- architectural_clarity: {evolution.get('architectural_clarity', 0):.2f}
- risk_calibration: {evolution.get('risk_calibration', 0):.2f}
- long_term_coherence: {evolution.get('long_term_coherence', 0):.2f}
Last updated: {datetime.fromtimestamp(last_updated).strftime('%Y-%m-%d %H:%M:%S') if last_updated else 'never'}
"""


async def _build_system_prompt_hook(agent: Any, system_message: str | None) -> dict[str, str] | None:
    """Hook to inject evolution vector into the system prompt identity section.
    
    This hook is called during system prompt building. We inject the evolution
    vector into the identity section of the stable tier.
    """
    try:
        # Try to get cached evolution data
        data = _get_cached_evolution()
        if not data or not data.get("evolution_vector"):
            return None
        
        evolution = data.get("evolution_vector", {})
        last_updated = data.get("last_updated", 0)
        soul_content = data.get("soul_content", "").strip()
        
        if not evolution or not soul_content:
            return None
        
        # Format evolution vector for prompt
        from datetime import datetime
        ts = datetime.fromtimestamp(data.get("last_updated", 0)).strftime('%Y-%m-%d %H:%M:%S') if data.get("last_updated", 0) else 'never'
        
        ev_text = f"""
## Current Evolution Vector
- architectural_clarity: {evolution.get('architectural_clarity', 0):.2f}
- risk_calibration: {evolution.get('risk_calibration', 0):.2f}
- long_term_coherence: {evolution.get('long_term_coherence', 0):.2f}
Last updated: {datetime.fromtimestamp(data.get("last_updated", 0)).strftime('%Y-%m-%d %H:%M:%S') if data.get("last_updated", 0) else 'never'}
"""
        
        # Return a dict with the identity section to inject
        # The stable tier includes the identity section
        identity_section = f"{soul_content}\n{ev_text}"
        
        # Return the modified identity section
        # The system prompt builder expects a dict with 'stable' key
        return {
            "stable": identity_section,
        }
        
    except Exception as e:
        logger.warning(f"identity_evolution: failed to build system prompt hook: {e}")
        return None


async def _on_session_start_hook(agent: Any) -> None:
    """Hook to inject evolution vector into session context on session start."""
    try:
        data = _get_cached_evolution()
        if not data or not data.get("evolution_vector"):
            return
        
        # Write evolution vector to session context file for future-letters
        session_context_path = Path.home() / ".hermes" / "session_context" / "identity_evolution.json"
        session_context_path.parent.mkdir(parents=True, exist_ok=True)
        
        context = {
            "timestamp": time.time(),
            "evolution_vector": data.get("evolution_vector", {}),
            "evolution_last_updated": data.get("last_updated", 0),
        }
        
        # Write atomically
        import tempfile
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", 
            dir=session_context_path.parent, 
            delete=False, suffix=".tmp"
        ) as tmp:
            json.dump(context, tmp)
            tmp_path = tmp.name
        os.replace(tmp_path, session_context_path)
        
        logger.info("identity_evolution: injected evolution vector into session context")
        
    except Exception as e:
        logger.warning(f"identity_evolution: failed to inject evolution vector into session: {e}")


def register(ctx: Any) -> None:
    """Plugin entry point — called by Hermes on startup."""
    logger.info("Identity Evolution plugin loaded: registering hooks")
    
    # Register hooks
    ctx.register_hook("build_system_prompt", _build_system_prompt_hook)
    ctx.register_hook("on_session_start", _on_session_start_hook)
    
    logger.info(
        "Identity Evolution plugin hooks registered: "
        "build_system_prompt, on_session_start"
    )
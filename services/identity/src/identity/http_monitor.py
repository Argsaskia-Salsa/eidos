"""HTTP Monitor Server for Identity Service — serves debug UI and REST endpoints."""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from aiohttp import web
from aiohttp.web_response import StreamResponse

from identity.config import IdentityConfig
from identity.soul import SoulManager
from identity.mcp_server import create_mcp_server


# History storage (in-memory, max 100 entries)
DELIBERATION_HISTORY: deque = deque(maxlen=100)


class IdentityMonitorServer:
    """HTTP server for Identity Service monitoring and debug UI."""

    def __init__(self, config: IdentityConfig | None = None, port: int = 8776):
        self.config = config or IdentityConfig()
        self.port = port
        self.app = web.Application()
        self.soul_manager = SoulManager(self.config)
        self.mcp = create_mcp_server()
        self._setup_routes()

    def _setup_routes(self) -> None:
        # REST API endpoints
        self.app.router.add_get("/health", self.handle_health)
        self.app.router.add_get("/api/identity", self.handle_get_identity)
        self.app.router.add_get("/api/voices", self.handle_get_voices)
        self.app.router.add_post("/api/deliberate", self.handle_deliberate)
        self.app.router.add_post("/api/deliberate/stream", self.handle_deliberate_stream)
        self.app.router.add_get("/api/deliberate/history", self.handle_deliberate_history)
        self.app.router.add_get("/api/dream/status", self.handle_dream_status)
        self.app.router.add_post("/api/dream/run", self.handle_run_dream_cycle)

        # Serve debug UI
        debug_path = Path(__file__).parent.parent.parent / "tests" / "debug"
        if debug_path.exists():
            @web.middleware
            async def no_cache_middleware(request, handler):
                if request.path.startswith("/debug/"):
                    response = await handler(request)
                    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
                    response.headers['Pragma'] = 'no-cache'
                    response.headers['Expires'] = '0'
                    return response
                return await handler(request)
            
            self.app.middlewares.append(no_cache_middleware)
            self.app.router.add_static("/debug/", path=debug_path, name="debug")
            self.app.router.add_get("/debug", lambda r: web.HTTPFound("/debug/identity_monitor.html"))

        # Root redirect to debug UI
        self.app.router.add_get("/", lambda r: web.HTTPFound("/debug/identity_monitor.html"))

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "healthy", "service": "identity", "port": self.port})

    async def handle_get_identity(self, request: web.Request) -> web.Response:
        try:
            self.soul_manager.load()
            return web.json_response({
                "evolution_vector": self.soul_manager.get_evolution_vector(),
                "identity_anchors": self.soul_manager.get_identity_anchors(),
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_get_voices(self, request: web.Request) -> web.Response:
        try:
            from identity.voices import (
                TatsuyaVoice, MiyukiVoice, ErikaVoice, MikihikoVoice, PixieVoice
            )
            from identity.config import IdentityConfig
            # Get voice config from IdentityConfig
            config = IdentityConfig()
            voice_configs = config.voice_configs
            
            voices_info = {}
            llm_url = self.config.llm_gateway_url
            for vid, cls in [
                ("tatsuya", TatsuyaVoice), ("miyuki", MiyukiVoice),
                ("erika", ErikaVoice), ("mikihiko", MikihikoVoice), ("pixie", PixieVoice)
            ]:
                voice = cls(llm_url)
                vc = voice_configs.get(vid, {})
                voices_info[vid] = {
                    "type": voice.role.value if hasattr(voice.role, 'value') else str(voice.role),
                    "style": voice.style,
                    "model_type": voice.model_type,
                    "weight": vc.get("weight", 1.0),
                    "perspective": vc.get("style", voice.style),
                }
            return web.json_response({"voices": voices_info})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_deliberate(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            directions = data.get("directions", [])
            context = data.get("context", {})
            
            from identity.bicameral import BicameralOrchestrator
            bicameral = BicameralOrchestrator(self.config)
            synthesis = await bicameral.run_deliberation(context, directions)
            
            result = {
                "consensus": synthesis.consensus,
                "evolution_updates": synthesis.evolution_updates,
                "conflicts_resolved": synthesis.conflicts_resolved,
                "voice_contributions": {
                    vid: {
                        "perspective": d.perspective,
                        "recommendations": d.recommendations,
                        "confidence": d.confidence,
                        "evolution_updates": d.evolution_updates,
                    }
                    for vid, d in synthesis.voice_contributions.items()
                },
            }
            
            # Store in history
            self._store_deliberation_history(directions, context, result)
            
            return web.json_response(result)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_deliberate_stream(self, request: web.Request) -> StreamResponse:
        """Streaming deliberation - yields voice results as they complete."""
        try:
            data = await request.json()
            directions = data.get("directions", [])
            context = data.get("context", {})
            
            from identity.bicameral import BicameralOrchestrator
            from identity.voices import (
                TatsuyaVoice, MiyukiVoice, ErikaVoice, MikihikoVoice, PixieVoice
            )
            
            bicameral = BicameralOrchestrator(self.config)
            voices = bicameral.spawn_voices(directions)
            
            # Prepare streaming response
            response = StreamResponse(
                status=200,
                reason='OK',
                headers={
                    'Content-Type': 'text/event-stream',
                    'Cache-Control': 'no-cache',
                    'Connection': 'keep-alive',
                }
            )
            await response.prepare(request)
            
            async def send_event(event_type: str, data: dict):
                """Send SSE event."""
                payload = f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
                await response.write(payload.encode('utf-8'))
            
            # Send start event
            await send_event("start", {
                "directions": directions,
                "voice_count": len(voices),
                "timestamp": time.time()
            })
            
            # Run deliberations and stream results as they complete
            async def run_voice(voice):
                try:
                    result = await voice.deliberate(context)
                    return voice.voice_id, result, None
                except Exception as e:
                    return voice.voice_id, None, str(e)
            
            # Start all voice tasks
            tasks = [asyncio.create_task(run_voice(v)) for v in voices]
            
            # Stream results as they complete
            completed = {}
            for coro in asyncio.as_completed(tasks):
                voice_id, result, error = await coro
                if error:
                    await send_event("voice_error", {
                        "voice_id": voice_id,
                        "error": error,
                        "timestamp": time.time()
                    })
                else:
                    completed[voice_id] = result
                    await send_event("voice_complete", {
                        "voice_id": voice_id,
                        "perspective": result.perspective,
                        "recommendations": result.recommendations,
                        "confidence": result.confidence,
                        "evolution_updates": result.evolution_updates,
                        "timestamp": time.time()
                    })
            
            # Synthesize final result
            if completed:
                from identity.bicameral import DeliberationResult
                valid_deliberations = list(completed.values())
                synthesis = bicameral.synthesize(valid_deliberations)
                
                final_result = {
                    "consensus": synthesis.consensus,
                    "evolution_updates": synthesis.evolution_updates,
                    "conflicts_resolved": synthesis.conflicts_resolved,
                    "voice_contributions": {
                        vid: {
                            "perspective": d.perspective,
                            "recommendations": d.recommendations,
                            "confidence": d.confidence,
                            "evolution_updates": d.evolution_updates,
                        }
                        for vid, d in synthesis.voice_contributions.items()
                    },
                }
                
                # Store in history
                self._store_deliberation_history(directions, context, final_result)
                
                await send_event("complete", {
                    **final_result,
                    "timestamp": time.time()
                })
            
            await send_event("end", {"timestamp": time.time()})
            await response.write_eof()
            return response
            
        except Exception as e:
            error_resp = StreamResponse(
                status=500,
                reason='Internal Server Error',
                headers={'Content-Type': 'text/event-stream'}
            )
            await error_resp.prepare(request)
            await error_resp.write(f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n".encode('utf-8'))
            await error_resp.write_eof()
            return error_resp

    async def handle_deliberate_history(self, request: web.Request) -> web.Response:
        """Get deliberation history."""
        try:
            limit = int(request.query.get('limit', 50))
            offset = int(request.query.get('offset', 0))
            
            history = list(DELIBERATION_HISTORY)
            history.reverse()  # Most recent first
            
            paginated = history[offset:offset + limit]
            
            return web.json_response({
                "history": paginated,
                "total": len(history),
                "limit": limit,
                "offset": offset
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    def _store_deliberation_history(self, directions: list, context: dict, result: dict) -> None:
        """Store deliberation in history."""
        entry = {
            "id": str(uuid.uuid4())[:8],
            "timestamp": time.time(),
            "directions": directions,
            "context": context,
            "result": result
        }
        DELIBERATION_HISTORY.append(entry)

    async def handle_dream_status(self, request: web.Request) -> web.Response:
        try:
            from identity.dream import DreamCycle
            dream = DreamCycle(self.config)
            # Get last dream cycle info if available
            return web.json_response({
                "dream_hour": self.config.dream_hour,
                "consolidation_window_days": self.config.consolidation_window_days,
                "soul_path": str(self.config.soul_path),
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_run_dream_cycle(self, request: web.Request) -> web.Response:
        try:
            from identity.dream import DreamCycle
            dream = DreamCycle(self.config)
            result = await dream.run_dream_cycle()
            return web.json_response({
                "logs_processed": result.logs_processed,
                "patterns_found": result.patterns_found,
                "hypotheses_generated": result.hypotheses_generated,
                "soul_patches": result.soul_patches,
                "identity_md": result.identity_md[:2000] if result.identity_md else "",
                "consensus": result.synthesis.consensus,
                "conflicts_resolved": result.synthesis.conflicts_resolved,
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def start(self) -> None:
        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.port)
        await site.start()
        print(f"Identity Monitor HTTP server started on port {self.port}")
        print(f"  Debug UI: http://localhost:{self.port}/debug/identity_monitor.html")
        print(f"  Health:   http://localhost:{self.port}/health")
        print(f"  API:      http://localhost:{self.port}/api/identity")

    async def stop(self) -> None:
        pass  # aiohttp handles cleanup


async def run_monitor_server(port: int = 8776) -> None:
    """Entry point for running the monitor server standalone."""
    config = IdentityConfig()
    server = IdentityMonitorServer(config, port)
    await server.start()
    # Keep running
    try:
        await asyncio.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    asyncio.run(run_monitor_server())

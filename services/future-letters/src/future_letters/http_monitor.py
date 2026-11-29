"""HTTP Monitor Server for Future Letters Service — serves debug UI and REST endpoints."""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from pathlib import Path
from typing import Any

from aiohttp import web
from aiohttp.web_response import StreamResponse

from future_letters.config import FutureLettersConfig
from future_letters.notes import (
    LetterState,
    compact_notes,
    get_letters_summary,
    parse_letters,
    read_notes,
)


# History storage (in-memory, max 100 entries)
DELIVERY_HISTORY: deque = deque(maxlen=100)


class FutureLettersMonitorServer:
    """HTTP server for Future Letters Service monitoring and debug UI."""

    def __init__(self, config: FutureLettersConfig | None = None, port: int = 8784):
        self.config = config or FutureLettersConfig()
        self.port = port
        self.app = web.Application()
        self._setup_routes()

    def _setup_routes(self) -> None:
        # REST API endpoints
        self.app.router.add_get("/health", self.handle_health)
        self.app.router.add_get("/api/summary", self.handle_summary)
        self.app.router.add_get("/api/letters", self.handle_letters)
        self.app.router.add_get("/api/letters/{letter_id}", self.handle_letter_by_id)
        self.app.router.add_get("/api/scheduled", self.handle_scheduled)
        self.app.router.add_post("/api/compact", self.handle_compact)
        self.app.router.add_post("/api/pre-session", self.handle_pre_session)
        self.app.router.add_get("/api/delivery/history", self.handle_delivery_history)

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
            self.app.router.add_get("/debug", lambda r: web.HTTPFound("/debug/future_letters_monitor.html"))

        # Root redirect to debug UI
        self.app.router.add_get("/", lambda r: web.HTTPFound("/debug/future_letters_monitor.html"))

    async def handle_health(self, request: web.Request) -> web.Response:
        notes_path = self.config.notes_path
        exists = notes_path.exists()
        size = notes_path.stat().st_size if exists else 0
        return web.json_response({
            "status": "healthy",
            "service": "future-letters",
            "port": self.port,
            "notes_path": str(notes_path),
            "notes_exists": exists,
            "notes_size_bytes": size,
        })

    async def handle_summary(self, request: web.Request) -> web.Response:
        try:
            summary = get_letters_summary(config=self.config)
            return web.json_response(summary)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_letters(self, request: web.Request) -> web.Response:
        try:
            state_filter = request.query.get("state")
            letter_type_filter = request.query.get("type")
            limit = int(request.query.get("limit", 100))
            offset = int(request.query.get("offset", 0))

            letters = parse_letters(config=self.config)
            
            # Apply filters
            if state_filter:
                letters = [l for l in letters if l.get("state") == state_filter]
            if letter_type_filter:
                letters = [l for l in letters if l.get("letter_type") == letter_type_filter]

            total = len(letters)
            paginated = letters[offset:offset + limit]

            return web.json_response({
                "letters": paginated,
                "total": total,
                "limit": limit,
                "offset": offset,
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_letter_by_id(self, request: web.Request) -> web.Response:
        try:
            letter_id = request.match_info["letter_id"]
            from future_letters.notes import get_letter_by_id
            letter = get_letter_by_id(letter_id, config=self.config)
            if letter:
                return web.json_response(letter)
            return web.json_response({"error": "Letter not found"}, status=404)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_scheduled(self, request: web.Request) -> web.Response:
        try:
            from future_letters.scheduler import create_teleological_scheduler
            from datetime import UTC, datetime
            
            scheduler = create_teleological_scheduler(self.config)
            current_time = datetime.now(UTC)
            scheduled = scheduler.get_scheduled_deliveries()
            due = scheduler.get_due_deliveries(scheduled, current_time)

            def serialize_delivery(d):
                return {
                    "goal_spec_id": d.goal_spec_id,
                    "letter_type": d.letter_type,
                    "delivery_time": d.delivery_time.isoformat(),
                    "slot": d.slot,
                    "trigger_hash": d.trigger_hash,
                    "priority": d.priority.name,
                    "cooldown_remaining_hours": d.cooldown_remaining_hours,
                }

            return web.json_response({
                "current_time": current_time.isoformat(),
                "scheduled": [serialize_delivery(d) for d in scheduled],
                "due_now": [serialize_delivery(d) for d in due],
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_compact(self, request: web.Request) -> web.Response:
        try:
            data = await request.json() if request.content_length else {}
            max_delivered_keep = data.get("max_delivered_keep")
            max_total_size_kb = data.get("max_total_size_kb")
            max_age_days = data.get("max_age_days")

            new_content = compact_notes(
                self.config,
                max_delivered_keep=max_delivered_keep,
                max_total_size_kb=max_total_size_kb,
                max_age_days=max_age_days,
            )
            
            summary = get_letters_summary(new_content, self.config)
            
            # Store in history
            self._store_delivery_history("compact", {
                "max_delivered_keep": max_delivered_keep,
                "max_total_size_kb": max_total_size_kb,
                "max_age_days": max_age_days,
            }, summary)

            return web.json_response({
                "success": True,
                "summary": summary,
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_pre_session(self, request: web.Request) -> web.Response:
        try:
            from future_letters.mcp_server import pre_session_check
            result = await pre_session_check()
            return web.json_response(result)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_delivery_history(self, request: web.Request) -> web.Response:
        try:
            limit = int(request.query.get("limit", 50))
            offset = int(request.query.get("offset", 0))

            history = list(DELIVERY_HISTORY)
            history.reverse()  # Most recent first

            paginated = history[offset:offset + limit]

            return web.json_response({
                "history": paginated,
                "total": len(history),
                "limit": limit,
                "offset": offset,
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    def _store_delivery_history(self, action: str, params: dict, result: dict) -> None:
        """Store delivery action in history."""
        entry = {
            "id": str(time.time_ns())[:8],
            "timestamp": time.time(),
            "action": action,
            "params": params,
            "result": result,
        }
        DELIVERY_HISTORY.append(entry)

    async def start(self) -> None:
        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.port)
        await site.start()
        print(f"Future Letters Monitor HTTP server started on port {self.port}")
        print(f"  Debug UI: http://localhost:{self.port}/debug/future_letters_monitor.html")
        print(f"  Health:   http://localhost:{self.port}/health")
        print(f"  API:      http://localhost:{self.port}/api/summary")

    async def stop(self) -> None:
        pass


async def run_monitor_server(port: int = 8784) -> None:
    """Entry point for running the monitor server standalone."""
    config = FutureLettersConfig()
    server = FutureLettersMonitorServer(config, port)
    await server.start()
    try:
        await asyncio.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    asyncio.run(run_monitor_server())

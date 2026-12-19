"""HTTP Monitor Server for Identity Service — serves debug UI and REST endpoints."""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import time
import uuid
from collections import deque
from pathlib import Path

from aiohttp import web
from aiohttp.web_response import StreamResponse
from eidos_shared.llm_gateway_client import SharedLLMGateway
from eidos_shared.mcp import (
    METRICS_REGISTRY,
    add_metrics_routes,
    create_metrics_middleware,
)
from prometheus_client.core import GaugeMetricFamily

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    psutil = None
    HAS_PSUTIL = False

from identity.config import IdentityConfig
from identity.mcp_server import create_mcp_server
from identity.soul import SoulManager

# History storage (in-memory, max 100 entries)
DELIBERATION_HISTORY: deque = deque(maxlen=100)

# History file path
HISTORY_FILE = Path.home() / ".config" / "eidos" / "identity" / "deliberation_history.jsonl"
MAX_HISTORY_ENTRIES = 100

# Dream cycle history
DREAM_HISTORY_FILE = Path.home() / ".config" / "eidos" / "identity" / "dream_cycle_history.jsonl"
MAX_DREAM_ENTRIES = 50

# Dream cycle duration (LB-03, t_b9489698) — written by the oneshot dream cycle
# (identity.dream.DREAM_DURATION_FILE / _record_cycle_duration); read here at
# scrape time to bridge the writer/reader process boundary.
DREAM_DURATION_FILE = Path.home() / ".config" / "eidos" / "identity" / "dream_cycle_duration.json"


class _DreamCycleDurationCollector:
    """Expose the last completed dream cycle's duration to Prometheus.

    The dream cycle runs as a ONESHOT service (dream-cycle.service), so an
    in-process gauge would not survive to scrape time. The cycle persists its
    wall-clock duration to ``DREAM_DURATION_FILE``; this collector reads that
    file on every ``/metrics`` scrape. When no cycle has completed yet, no
    sample is yielded (the Grafana panel shows "No data" until the first
    cycle lands) — the metric never reports a fabricated duration.
    """

    def collect(self):
        try:
            payload = json.loads(DREAM_DURATION_FILE.read_text(encoding="utf-8"))
            duration = float(payload["duration_seconds"])
        except (OSError, ValueError, KeyError, TypeError):
            return
        family = GaugeMetricFamily(
            "eidos_identity_dream_cycle_last_duration_seconds",
            "Duration of the last completed dream cycle, in seconds",
            labels=["service"],
        )
        family.add_metric(["identity"], duration)
        yield family


METRICS_REGISTRY.register(_DreamCycleDurationCollector())


def _load_history() -> None:
    """Load history from JSONL file into memory deque."""
    if not HISTORY_FILE.exists():
        return
    try:
        entries = []
        with HISTORY_FILE.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    entries.append(entry)
                except json.JSONDecodeError:
                    continue
        # Keep only last MAX_HISTORY_ENTRIES
        entries = entries[-MAX_HISTORY_ENTRIES:]
        DELIBERATION_HISTORY.clear()
        DELIBERATION_HISTORY.extend(entries)
    except Exception:
        pass  # Silently fail, start with empty history


def _save_history() -> None:
    """Save current history deque to JSONL file (atomic write)."""
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        # Write to temp file then atomic replace
        tmp_path = HISTORY_FILE.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            for entry in DELIBERATION_HISTORY:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        tmp_path.replace(HISTORY_FILE)
    except Exception:
        pass  # Silently fail


# Load history at module import
_load_history()


def _load_dream_history() -> list:
    """Load dream cycle history from JSONL file."""
    if not DREAM_HISTORY_FILE.exists():
        return []
    try:
        entries = []
        with DREAM_HISTORY_FILE.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    entries.append(entry)
                except json.JSONDecodeError:
                    continue
        # Keep only last MAX_DREAM_ENTRIES
        return entries[-MAX_DREAM_ENTRIES:]
    except Exception:
        return []


def _save_dream_history(entry: dict) -> None:
    """Append dream cycle entry to JSONL file (atomic write)."""
    try:
        DREAM_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        # Read existing, append new, keep last MAX_DREAM_ENTRIES
        entries = _load_dream_history()
        entries.append(entry)
        entries = entries[-MAX_DREAM_ENTRIES:]

        tmp_path = DREAM_HISTORY_FILE.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        tmp_path.replace(DREAM_HISTORY_FILE)
    except Exception:
        pass  # Silently fail


# Load history at module import
_load_history()


class IdentityMonitorServer:
    """HTTP server for Identity Service monitoring and debug UI."""

    def __init__(self, config: IdentityConfig | None = None, port: int = 8776):
        self.config = config or IdentityConfig()
        self.port = port
        self.app = web.Application(
            middlewares=[create_metrics_middleware("identity")]
        )
        self.soul_manager = SoulManager(self.config)
        self.mcp = create_mcp_server()

        # Create shared LLM gateway for in-process LLM calls
        self.llm_gateway = SharedLLMGateway(self.config.create_gateway_config())

        self._start_time = time.time()
        self._setup_routes()
        # Add metrics routes
        add_metrics_routes(self.app, "identity")

    def _setup_routes(self) -> None:
        # REST API endpoints
        self.app.router.add_get("/health", self.handle_health)
        self.app.router.add_get("/api/identity", self.handle_get_identity)
        self.app.router.add_get("/api/voices", self.handle_get_voices)
        self.app.router.add_get("/api/processes", self.handle_get_processes)
        self.app.router.add_get("/api/soul", self.handle_get_soul)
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
            from identity.bicameral import BicameralOrchestrator
            from identity.config import IdentityConfig

            # Get voice config from IdentityConfig
            config = IdentityConfig()
            voice_configs = config.voice_configs

            # Create a temporary bicameral to get voice instances with llm_gateway
            bicameral = BicameralOrchestrator(config, self.llm_gateway)

            voices_info = {}
            for vid, voice in bicameral._voices.items():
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

    async def handle_get_processes(self, request: web.Request) -> web.Response:
        """Get current system processes and state information."""
        try:
            # Load soul data for evolution vector and voices
            self.soul_manager.load()
            evolution_vector = self.soul_manager.get_evolution_vector()

            # Get voice details with PRERS adjustments and drift
            from identity.bicameral import BicameralOrchestrator
            from identity.config import IdentityConfig

            config = IdentityConfig()
            voice_configs = config.voice_configs

            # Create bicameral with llm_gateway to get voice instances
            bicameral = BicameralOrchestrator(config, self.llm_gateway)

            voices_info = {}
            for vid, voice in bicameral._voices.items():
                vc = voice_configs.get(vid, {})
                # Get signature data including PRERS adjustments
                signature = voice.signature if hasattr(voice, 'signature') else {}
                prers_adjustments = signature.get('prers_adjustments', {})
                drift = signature.get('drift', 0.0)
                strengthened = signature.get('strengthened_dimension')
                weakened = signature.get('weakened_dimension')

                voices_info[vid] = {
                    "type": voice.role.value if hasattr(voice.role, 'value') else str(voice.role),
                    "style": voice.style,
                    "model_type": voice.model_type,
                    "weight": vc.get("weight", 1.0),
                    "perspective": vc.get("style", voice.style),
                    "prers_adjustments": prers_adjustments,
                    "drift": drift,
                    "strengthened_dimension": strengthened,
                    "weakened_dimension": weakened,
                }

            # Dream cycle status with next scheduled calculation
            dream_status = self._get_dream_status()

            # System metrics
            system_metrics = self._get_system_metrics()

            # Deliberation history stats
            history = list(DELIBERATION_HISTORY)
            history.reverse()
            total_deliberations = len(history)
            last_deliberation = history[0] if history else None

            # Add latest deliberation's per-voice evolution_updates for PRERS display
            if last_deliberation and 'voice_contributions' in last_deliberation.get('result', {}):
                for vid2, contrib in last_deliberation['result']['voice_contributions'].items():
                    if vid2 in voices_info and 'evolution_updates' in contrib:
                        voices_info[vid2]['last_deliberation_evolution'] = contrib['evolution_updates']

            return web.json_response({
                "evolution_vector": evolution_vector,
                "voices": voices_info,
                "dream": dream_status,
                "system": system_metrics,
                "deliberations": {
                    "total": total_deliberations,
                    "last": last_deliberation
                }
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    def _get_dream_status(self) -> dict:
        """Get dream cycle status with next scheduled calculation."""
        import datetime
        dream_hour = self.config.dream_hour
        now = datetime.datetime.now()

        # Calculate next scheduled dream cycle
        # Dream runs at dream_hour:00 daily
        next_run = now.replace(hour=dream_hour, minute=0, second=0, microsecond=0)
        if next_run <= now:
            next_run += datetime.timedelta(days=1)

        # Load last dream cycle from history
        dream_history = _load_dream_history()
        last_run = dream_history[-1] if dream_history else None

        return {
            "status": "scheduled",
            "dream_hour": dream_hour,
            "consolidation_window_days": self.config.consolidation_window_days,
            "soul_path": str(self.config.soul_path),
            "next_scheduled": next_run.timestamp(),
            "next_scheduled_iso": next_run.isoformat(),
            "last_run": last_run.get("timestamp") if last_run else None,
            "last_run_iso": last_run.get("timestamp_iso") if last_run else None,
            "last_run_summary": {
                "logs_processed": last_run.get("logs_processed"),
                "patterns_found": last_run.get("patterns_found"),
                "hypotheses_generated": last_run.get("hypotheses_generated"),
                "soul_patches": last_run.get("soul_patches"),
            } if last_run else None,
        }

    def _get_system_metrics(self) -> dict:
        """Get system metrics (uptime, memory, etc.)."""
        metrics = {
            "pid": os.getpid(),
            "uptime_seconds": time.time() - self._start_time if hasattr(self, '_start_time') else 0,
        }

        if HAS_PSUTIL:
            try:
                process = psutil.Process(os.getpid())
                mem = process.memory_info()
                metrics["memory_mb"] = round(mem.rss / 1024 / 1024, 1)
                metrics["memory_percent"] = round(process.memory_percent(), 1)
                metrics["cpu_percent"] = round(process.cpu_percent(interval=0.1), 1)
                metrics["num_threads"] = process.num_threads()
                metrics["connections"] = len(process.connections())
            except Exception:
                pass
        else:
            # Fallback without psutil
            try:
                with open(f"/proc/{os.getpid()}/stat") as f:
                    stats = f.read().split()
                # stats[13] = utime, stats[14] = stime (in clock ticks)
                # uptime from /proc/uptime
                with open("/proc/uptime") as f:
                    uptime_total = float(f.read().split()[0])
                # Not precise but gives rough idea
                metrics["uptime_seconds"] = uptime_total
            except Exception:
                pass

        return metrics

    async def handle_deliberate(self, request: web.Request) -> web.Response:
            try:
                data = await request.json()
                directions = data.get("directions", [])
                context = data.get("context", {})

                from identity.bicameral import BicameralOrchestrator
                bicameral = BicameralOrchestrator(self.config, self.llm_gateway)
                synthesis = await bicameral.run_deliberation(context, directions)

                # Compute deltas from current evolution vector (voices return absolute targets)
                current_evolution = self.soul_manager.get_evolution_vector()
                evolution_deltas = {}
                for key, target_value in synthesis.evolution_updates.items():
                    current = current_evolution.get(key, 0.0)
                    evolution_deltas[key] = target_value - current

                result = {
                    "consensus": synthesis.consensus,
                    "evolution_updates": evolution_deltas,  # Return deltas to client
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

                # Apply evolution deltas to SOUL.md
                self.soul_manager.save(evolution_deltas)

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
                valid_deliberations = list(completed.values())
                synthesis = bicameral.synthesize(valid_deliberations)

                # Compute deltas from current evolution vector (voices return absolute targets)
                current_evolution = self.soul_manager.get_evolution_vector()
                evolution_deltas = {}
                for key, target_value in synthesis.evolution_updates.items():
                    current = current_evolution.get(key, 0.0)
                    evolution_deltas[key] = target_value - current

                final_result = {
                    "consensus": synthesis.consensus,
                    "evolution_updates": evolution_deltas,  # Return deltas to client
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

                # Apply evolution deltas to SOUL.md
                self.soul_manager.save(evolution_deltas)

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
            await error_resp.write(f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n".encode())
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
        """Store deliberation in history and persist to JSONL."""
        entry = {
            "id": str(uuid.uuid4())[:8],
            "timestamp": time.time(),
            "directions": directions,
            "context": context,
            "result": result
        }
        DELIBERATION_HISTORY.append(entry)
        _save_history()

    async def handle_dream_status(self, request: web.Request) -> web.Response:
        try:
            return web.json_response(self._get_dream_status())
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_get_soul(self, request: web.Request) -> web.Response:
        """Get SOUL.md content."""
        try:
            soul_path = self.config.soul_path
            if not soul_path.exists():
                return web.json_response({"error": "SOUL.md not found"}, status=404)
            content = soul_path.read_text(encoding="utf-8")
            return web.json_response({
                "path": str(soul_path),
                "content": content,
                "size": len(content),
                "modified": soul_path.stat().st_mtime
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_run_dream_cycle(self, request: web.Request) -> web.Response:
            try:
                from identity.dream import DreamCycle
                dream = DreamCycle(self.config)
                result = await dream.run_dream_cycle()

                # Prepare response data
                response_data = {
                    "logs_processed": result.logs_processed,
                    "patterns_found": result.patterns_found,
                    "hypotheses_generated": result.hypotheses_generated,
                    "soul_patches": result.soul_patches,
                    "identity_md": result.identity_md[:2000] if result.identity_md else "",
                    "consensus": result.synthesis.consensus,
                    "conflicts_resolved": result.synthesis.conflicts_resolved,
                }

                # Save to dream cycle history
                import time
                dream_entry = {
                    "timestamp": time.time(),
                    "timestamp_iso": datetime.datetime.now().isoformat(),
                    "logs_processed": result.logs_processed,
                    "patterns_found": result.patterns_found,
                    "hypotheses_generated": result.hypotheses_generated,
                    "soul_patches": result.soul_patches,
                    "consensus": result.synthesis.consensus,
                    "conflicts_resolved": result.synthesis.conflicts_resolved,
                }
                _save_dream_history(dream_entry)

                # Store dream deliberation in deliberation history
                # The dream cycle runs deliberation with default directions: structure, ethics, tactical
                dream_directions = ["structure", "ethics", "tactical"]
                dream_context = {
                    "topic": "dream cycle consolidation",
                    "constraints": ["consolidation", "evolution", "identity"],
                    "dream_cycle": True,
                }
                deliberation_result = {
                    "consensus": result.synthesis.consensus,
                    "evolution_updates": result.synthesis.evolution_updates,
                    "conflicts_resolved": result.synthesis.conflicts_resolved,
                    "voice_contributions": {
                        vid: {
                            "perspective": d.perspective,
                            "recommendations": d.recommendations,
                            "confidence": d.confidence,
                            "evolution_updates": d.evolution_updates,
                        }
                        for vid, d in result.synthesis.voice_contributions.items()
                    },
                }
                self._store_deliberation_history(dream_directions, dream_context, deliberation_result)

                return web.json_response(response_data)
            except Exception as e:
                return web.json_response({"error": str(e)}, status=500)

    async def start(self) -> None:
        # Initialize LLM gateway
        await self.llm_gateway.initialize()

        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.port)
        await site.start()
        print(f"Identity Monitor HTTP server started on port {self.port}")
        print(f"  Debug UI: http://localhost:{self.port}/debug/identity_monitor.html")
        print(f"  Health:   http://localhost:{self.port}/health")
        print(f"  API:      http://localhost:{self.port}/api/identity")

    async def stop(self) -> None:
        await self.llm_gateway.close()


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

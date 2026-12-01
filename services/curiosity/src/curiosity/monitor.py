"""HTTP Monitor Server for Curiosity Service — serves debug UI and REST endpoints."""

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

from aiohttp import web

from curiosity.config import CuriosityConfig, load_config
from curiosity.engine import CuriosityEngine


class CuriosityMonitorServer:
    """HTTP server for Curiosity Service monitoring and debug UI."""

    def __init__(self, config: CuriosityConfig | None = None, port: int = 8791, engine: CuriosityEngine | None = None):
        self.config = config or load_config()
        self.port = port
        self.app = web.Application()
        self.engine = engine or CuriosityEngine(self.config)
        self._start_time = time.time()
        self._setup_routes()

    def _setup_routes(self) -> None:
        # REST API endpoints
        self.app.router.add_get("/health", self.handle_health)
        self.app.router.add_get("/api/curiosity/drive", self.handle_get_drive)
        self.app.router.add_get("/api/curiosity/goals", self.handle_get_goals)
        self.app.router.add_get("/api/curiosity/status", self.handle_get_status)
        self.app.router.add_get("/api/curiosity/novelty", self.handle_get_novelty)
        self.app.router.add_get("/api/curiosity/frontier", self.handle_get_frontier)
        self.app.router.add_get("/api/curiosity/relational", self.handle_get_relational)
        self.app.router.add_get("/api/curiosity/competence", self.handle_get_competence)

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
            self.app.router.add_static("/tests/debug/", path=debug_path, name="debug")

        # Debug UI endpoint
        self.app.router.add_get("/debug/curiosity.html", self.handle_debug_ui)

        # Root redirect to debug UI
        async def root_redirect(request):
            raise web.HTTPFound("/debug/curiosity.html")
        self.app.router.add_get("/", root_redirect)

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({
            "status": "healthy",
            "service": "curiosity",
            "port": self.port,
            "tick": self.engine.tick_count,
        })

    async def handle_get_drive(self, request: web.Request) -> web.Response:
        try:
            drive = self.engine.get_drive()
            return web.json_response({
                "drive_value": drive.value,
                "baseline": drive.baseline,
                "components": drive.components,
                "safety_gate_open": drive.safety_gate_open,
                "timestamp": drive.timestamp.isoformat(),
                "modulations": {
                    "llm_temperature": drive.modulate_llm_temperature(),
                    "pixie_weight": drive.modulate_pixie_weight(),
                    "goal_spawn_threshold": drive.goal_spawn_threshold(),
                },
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_get_goals(self, request: web.Request) -> web.Response:
        try:
            max_goals = int(request.query.get('max_goals', '3'))
            goals = self.engine.generate_exploration_goals(max_goals)
            return web.json_response({
                "goals": [
                    {
                        "id": g.id,
                        "type": g.goal_type.value,
                        "source": g.source.value,
                        "target": g.target,
                        "epistemic_value": g.epistemic_value,
                        "description": g.description,
                        "parameters": g.parameters,
                        "created_at": g.created_at.isoformat(),
                    }
                    for g in goals
                ],
                "count": len(goals),
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_get_status(self, request: web.Request) -> web.Response:
        try:
            return web.json_response({
                "tick_count": self.engine.tick_count,
                "novelty_buffer_size": len(self.engine.novelty),
                "unresolved_surprises": len(self.engine.novelty.get_unresolved()),
                "world_model_frontier_size": len(self.engine.world_model.frontier),
                "active_relational_gaps": len(self.engine.relational.get_active_gaps()),
                "active_skills": len(self.engine.competence.get_active_skills()),
                "current_drive": self.engine.get_drive().value,
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_get_novelty(self, request: web.Request) -> web.Response:
        try:
            unresolved = self.engine.novelty.get_unresolved()
            return web.json_response({
                "entries": [
                    {
                        "id": e.id,
                        "surprise_score": e.surprise_score,
                        "context": e.context,
                        "timestamp": e.timestamp.isoformat(),
                        "age_hours": e.age_hours(),
                        "resolved": e.resolved,
                    }
                    for e in unresolved
                ],
                "total": len(self.engine.novelty),
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_get_frontier(self, request: web.Request) -> web.Response:
        try:
            frontier = self.engine.world_model.get_frontier()
            return web.json_response({
                "states": [
                    {
                        "id": fs.id,
                        "uncertainty": fs.uncertainty,
                        "info_gain_estimate": fs.info_gain_estimate,
                        "reachable": fs.reachable,
                        "plan_steps": fs.plan_steps,
                        "source": fs.source.value,
                        "created_at": fs.created_at.isoformat(),
                    }
                    for fs in frontier
                ],
                "total": len(self.engine.world_model.frontier),
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_get_relational(self, request: web.Request) -> web.Response:
        try:
            gaps = self.engine.relational.get_active_gaps()
            return web.json_response({
                "gaps": [
                    {
                        "agent_id": g.agent_id,
                        "trust_uncertainty": g.trust_uncertainty,
                        "intention_entropy": g.intention_entropy,
                        "importance": g.importance,
                        "epistemic_value": g.epistemic_value,
                        "last_interaction": g.last_interaction.isoformat() if g.last_interaction else None,
                        "preferred_action": g.preferred_action,
                    }
                    for g in gaps
                ],
                "total": len(self.engine.relational.gaps),
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_get_competence(self, request: web.Request) -> web.Response:
        try:
            skills = self.engine.competence.get_active_skills()
            return web.json_response({
                "skills": [
                    {
                        "name": s.name,
                        "mastery": s.mastery,
                        "learning_velocity": s.learning_velocity,
                        "epistemic_value": s.epistemic_value,
                        "practice_count": s.practice_count,
                        "last_practiced": s.last_practiced.isoformat() if s.last_practiced else None,
                    }
                    for s in skills
                ],
                "total": len(self.engine.competence.skills),
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_debug_ui(self, request: web.Request) -> web.Response:
        return web.Response(text=self._debug_html(), content_type="text/html")

    def _debug_html(self) -> str:
        return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Curiosity Service Debug UI</title>
    <style>
        * { box-sizing: border-box; }
        body { font-family: 'JetBrains Mono', 'Fira Code', monospace; background: #0d1117; color: #e6edf3; margin: 0; padding: 20px; }
        h1 { color: #f78166; border-bottom: 1px solid #30363d; padding-bottom: 10px; }
        .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(350px, 1fr)); gap: 20px; margin-top: 20px; }
        .card { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 16px; }
        .card h2 { color: #a5d6ff; margin-top: 0; font-size: 14px; text-transform: uppercase; letter-spacing: 0.5px; }
        .metric { display: flex; justify-content: space-between; padding: 8px 0; border-bottom: 1px solid #21262d; }
        .metric:last-child { border-bottom: none; }
        .metric-label { color: #8b949e; }
        .metric-value { color: #e6edf3; font-weight: 500; }
        .metric-value.high { color: #f78166; }
        .metric-value.good { color: #3fb950; }
        .metric-value.warn { color: #d29922; }
        .progress-bar { height: 6px; background: #21262d; border-radius: 3px; overflow: hidden; margin: 8px 0; }
        .progress-fill { height: 100%; background: linear-gradient(90deg, #f78166, #d29922); border-radius: 3px; transition: width 0.3s; }
        table { width: 100%; border-collapse: collapse; font-size: 12px; }
        th, td { padding: 8px; text-align: left; border-bottom: 1px solid #21262d; }
        th { color: #8b949e; font-weight: 500; }
        tr:hover { background: #1c2128; }
        .badge { display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 10px; font-weight: 500; }
        .badge-model { background: rgba(165, 214, 255, 0.2); color: #a5d6ff; }
        .badge-surprise { background: rgba(247, 129, 102, 0.2); color: #f78166; }
        .badge-relational { background: rgba(196, 160, 255, 0.2); color: #c4a0ff; }
        .badge-competence { background: rgba(63, 185, 80, 0.2); color: #3fb950; }
        .badge-explore_latent { background: rgba(165, 214, 255, 0.2); color: #a5d6ff; }
        .badge-resolve_surprise { background: rgba(247, 129, 102, 0.2); color: #f78166; }
        .badge-interact_agent { background: rgba(196, 160, 255, 0.2); color: #c4a0ff; }
        .badge-practice_skill { background: rgba(63, 185, 80, 0.2); color: #3fb950; }
        .refresh-btn { background: #238636; color: white; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-family: inherit; }
        .refresh-btn:hover { background: #2ea043; }
    </style>
</head>
<body>
    <h1>🔍 Curiosity Service Debug UI</h1>
    <button class="refresh-btn" onclick="loadAll()">Refresh All</button>

    <div class="grid">
        <div class="card">
            <h2>Curiosity Drive</h2>
            <div class="metric"><span class="metric-label">Drive Value</span><span class="metric-value" id="drive-value">--</span></div>
            <div class="progress-bar"><div class="progress-fill" id="drive-bar" style="width: 0%"></div></div>
            <div class="metric"><span class="metric-label">Baseline</span><span class="metric-value" id="drive-baseline">--</span></div>
            <div class="metric"><span class="metric-label">Safety Gate</span><span class="metric-value" id="drive-safety">--</span></div>
            <div class="metric"><span class="metric-label">LLM Temp Mod</span><span class="metric-value" id="drive-temp">--</span></div>
            <div class="metric"><span class="metric-label">Pixie Weight Mod</span><span class="metric-value" id="drive-pixie">--</span></div>
            <div class="metric"><span class="metric-label">Goal Threshold Mod</span><span class="metric-value" id="drive-threshold">--</span></div>
        </div>

        <div class="card">
            <h2>System Status</h2>
            <div class="metric"><span class="metric-label">Tick Count</span><span class="metric-value" id="tick-count">--</span></div>
            <div class="metric"><span class="metric-label">Novelty Buffer</span><span class="metric-value" id="novelty-total">--</span></div>
            <div class="metric"><span class="metric-label">Unresolved Surprises</span><span class="metric-value" id="novelty-unresolved">--</span></div>
            <div class="metric"><span class="metric-label">World Model Frontier</span><span class="metric-value" id="frontier-size">--</span></div>
            <div class="metric"><span class="metric-label">Relational Gaps</span><span class="metric-value" id="relational-gaps">--</span></div>
            <div class="metric"><span class="metric-label">Active Skills</span><span class="metric-value" id="skills-active">--</span></div>
        </div>
    </div>

    <div class="grid" style="margin-top: 20px;">
        <div class="card">
            <h2>Drive Components</h2>
            <table id="components-table">
                <thead><tr><th>Component</th><th>Value</th></tr></thead>
                <tbody></tbody>
            </table>
        </div>

        <div class="card">
            <h2>Exploration Goals</h2>
            <table id="goals-table">
                <thead><tr><th>Type</th><th>Source</th><th>Target</th><th>Value</th><th>Description</th></tr></thead>
                <tbody></tbody>
            </table>
        </div>
    </div>

    <div class="grid" style="margin-top: 20px;">
        <div class="card">
            <h2>Novelty Buffer (Unresolved)</h2>
            <table id="novelty-table">
                <thead><tr><th>ID</th><th>Surprise</th><th>Age (h)</th><th>Context</th></tr></thead>
                <tbody></tbody>
            </table>
        </div>

        <div class="card">
            <h2>World Model Frontier</h2>
            <table id="frontier-table">
                <thead><tr><th>ID</th><th>Uncertainty</th><th>Info Gain</th><th>Reachable</th><th>Steps</th></tr></thead>
                <tbody></tbody>
            </table>
        </div>
    </div>

    <div class="grid" style="margin-top: 20px;">
        <div class="card">
            <h2>Relational Gaps</h2>
            <table id="relational-table">
                <thead><tr><th>Agent</th><th>Trust Unc</th><th>Intent Ent</th><th>Importance</th><th>Epistemic</th></tr></thead>
                <tbody></tbody>
            </table>
        </div>

        <div class="card">
            <h2>Competence Progress</h2>
            <table id="competence-table">
                <thead><tr><th>Skill</th><th>Mastery</th><th>Velocity</th><th>Epistemic</th><th>Practices</th></tr></thead>
                <tbody></tbody>
            </table>
        </div>
    </div>

    <script>
        function badge(text, className) {
            return `<span class="badge ${className}">${text}</span>`;
        }

        function fmt(n) {
            return typeof n === 'number' ? n.toFixed(3) : n;
        }

        async function loadAll() {
            try {
                const [drive, status, goals, novelty, frontier, relational, competence] = await Promise.all([
                    fetch('/api/curiosity/drive').then(r => r.json()),
                    fetch('/api/curiosity/status').then(r => r.json()),
                    fetch('/api/curiosity/goals?max_goals=10').then(r => r.json()),
                    fetch('/api/curiosity/novelty').then(r => r.json()),
                    fetch('/api/curiosity/frontier').then(r => r.json()),
                    fetch('/api/curiosity/relational').then(r => r.json()),
                    fetch('/api/curiosity/competence').then(r => r.json()),
                ]);

                // Drive
                document.getElementById('drive-value').textContent = fmt(drive.drive_value);
                document.getElementById('drive-value').className = 'metric-value ' + (drive.drive_value > 0.7 ? 'high' : drive.drive_value > 0.4 ? 'warn' : 'good');
                document.getElementById('drive-bar').style.width = (drive.drive_value * 100) + '%';
                document.getElementById('drive-baseline').textContent = fmt(drive.baseline);
                document.getElementById('drive-safety').textContent = drive.safety_gate_open ? 'OPEN ✓' : 'CLOSED ✗';
                document.getElementById('drive-safety').className = 'metric-value ' + (drive.safety_gate_open ? 'good' : 'high');
                document.getElementById('drive-temp').textContent = fmt(drive.modulations.llm_temperature);
                document.getElementById('drive-pixie').textContent = fmt(drive.modulations.pixie_weight);
                document.getElementById('drive-threshold').textContent = fmt(drive.modulations.goal_spawn_threshold);

                // Status
                document.getElementById('tick-count').textContent = status.tick_count;
                document.getElementById('novelty-total').textContent = status.novelty_buffer_size;
                document.getElementById('novelty-unresolved').textContent = status.unresolved_surprises;
                document.getElementById('frontier-size').textContent = status.world_model_frontier_size;
                document.getElementById('relational-gaps').textContent = status.active_relational_gaps;
                document.getElementById('skills-active').textContent = status.active_skills;

                // Components
                const compTbody = document.querySelector('#components-table tbody');
                compTbody.innerHTML = '';
                for (const [key, val] of Object.entries(drive.components)) {
                    const tr = document.createElement('tr');
                    tr.innerHTML = `<td>${key}</td><td>${fmt(val)}</td>`;
                    compTbody.appendChild(tr);
                }

                // Goals
                const goalsTbody = document.querySelector('#goals-table tbody');
                goalsTbody.innerHTML = '';
                for (const g of goals.goals) {
                    const tr = document.createElement('tr');
                    tr.innerHTML = `
                        <td>${badge(g.type, 'badge-' + g.type)}</td>
                        <td>${badge(g.source, 'badge-' + g.source)}</td>
                        <td>${g.target}</td>
                        <td>${fmt(g.epistemic_value)}</td>
                        <td>${g.description}</td>
                    `;
                    goalsTbody.appendChild(tr);
                }

                // Novelty
                const noveltyTbody = document.querySelector('#novelty-table tbody');
                noveltyTbody.innerHTML = '';
                for (const e of novelty.entries.slice(0, 20)) {
                    const tr = document.createElement('tr');
                    tr.innerHTML = `<td>${e.id}</td><td>${fmt(e.surprise_score)}</td><td>${fmt(e.age_hours)}</td><td>${JSON.stringify(e.context).slice(0, 60)}...</td>`;
                    noveltyTbody.appendChild(tr);
                }

                // Frontier
                const frontierTbody = document.querySelector('#frontier-table tbody');
                frontierTbody.innerHTML = '';
                for (const fs of frontier.states.slice(0, 20)) {
                    const tr = document.createElement('tr');
                    tr.innerHTML = `<td>${fs.id}</td><td>${fmt(fs.uncertainty)}</td><td>${fmt(fs.info_gain_estimate)}</td><td>${fs.reachable ? '✓' : '✗'}</td><td>${fs.plan_steps}</td>`;
                    frontierTbody.appendChild(tr);
                }

                // Relational
                const relTbody = document.querySelector('#relational-table tbody');
                relTbody.innerHTML = '';
                for (const g of relational.gaps.slice(0, 20)) {
                    const tr = document.createElement('tr');
                    tr.innerHTML = `<td>${g.agent_id}</td><td>${fmt(g.trust_uncertainty)}</td><td>${fmt(g.intention_entropy)}</td><td>${fmt(g.importance)}</td><td>${fmt(g.epistemic_value)}</td>`;
                    relTbody.appendChild(tr);
                }

                // Competence
                const compTbody2 = document.querySelector('#competence-table tbody');
                compTbody2.innerHTML = '';
                for (const s of competence.skills.slice(0, 20)) {
                    const tr = document.createElement('tr');
                    tr.innerHTML = `<td>${s.name}</td><td>${fmt(s.mastery)}</td><td>${fmt(s.learning_velocity)}</td><td>${fmt(s.epistemic_value)}</td><td>${s.practice_count}</td>`;
                    compTbody2.appendChild(tr);
                }

            } catch (e) {
                console.error('Failed to load:', e);
            }
        }

        // Auto-refresh every 5 seconds
        loadAll();
        setInterval(loadAll, 5000);
    </script>
</body>
</html>"""

    async def start(self) -> None:
        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.port)
        await site.start()
        print(f"Curiosity Monitor HTTP server started on port {self.port}")
        print(f"  Debug UI: http://localhost:{self.port}/debug/curiosity.html")
        print(f"  Health:   http://localhost:{self.port}/health")
        print(f"  API:      http://localhost:{self.port}/api/curiosity/status")

    async def stop(self) -> None:
        pass


async def run_monitor_server(port: int = 8791) -> None:
    """Entry point for running the monitor server standalone."""
    config = load_config()
    server = CuriosityMonitorServer(config, port)
    await server.start()
    try:
        await asyncio.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    asyncio.run(run_monitor_server())
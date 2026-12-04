"""
PRERS Service — Psychometric Evaluation of Recursive Reasoning Systems.

MCP Server exposing PRERS assessment tools.
"""

from mcp.server.fastmcp import FastMCP

from prers_service.config import PRERSConfig, load_config
from prers_service.prers import (
    PRERSTestBattery,
    PRERDimension,
    PRERTestItem,
    PRERProfile,
    IRTModel,
    ReliabilityAnalyzer,
    NormativeDatabase,
    PRERSDashboard,
    run_prers_assessment,
    get_prers_dashboard,
    run_reliability_analysis,
)

mcp = FastMCP("prers-service")


@mcp.tool()
async def run_prers_assessment_tool(
    agent_id: str,
    system_state: dict,
    coupling_state: dict
) -> dict:
    """Run full PRERS assessment for an agent."""
    config = load_config()
    dashboard = PRERSDashboard()
    profile = dashboard.assess_agent(agent_id, system_state, coupling_state)
    return {
        "agent_id": profile.agent_id,
        "timestamp": profile.timestamp.isoformat(),
        "composite_score": profile.composite_score,
        "liveness_index": profile.liveness_index,
        "validity_flags": profile.validity_flags,
        "dimensions": {
            dim.value: {
                "raw_score": ds.raw_score,
                "theta": ds.theta,
                "se_theta": ds.se_theta,
                "reliability": ds.reliability,
                "percentile": ds.percentile,
                "flagged": ds.flagged,
            }
            for dim, ds in profile.dimension_scores.items()
        }
    }


@mcp.tool()
async def get_prers_dashboard_tool(agent_id: str = "autonomy_core") -> dict:
    """Get PRERS dashboard data."""
    dashboard = PRERSDashboard()
    # Re-assess if needed
    profile = dashboard.profiles.get(agent_id)
    if not profile:
        # Return empty dashboard
        return {"status": "no_assessment", "agent_id": agent_id}
    return dashboard.get_dashboard_data()


@mcp.tool()
async def run_reliability_analysis_tool(scores: list[list[float]]) -> dict:
    """Run reliability analysis on test scores."""
    from prers_service.prers import ReliabilityAnalyzer
    analyzer = ReliabilityAnalyzer()
    alpha = analyzer.cronbach_alpha(scores)
    omega = analyzer.mcdonald_omega(scores)
    return {
        "cronbach_alpha": alpha,
        "mcdonald_omega": omega,
        "n_items": len(scores[0]) if scores else 0,
        "n_persons": len(scores),
    }


@mcp.tool()
async def run_dif_analysis(item_scores: dict[str, list[float]], groups: dict[str, list[int]]) -> dict:
    """Run Differential Item Functioning analysis."""
    from prers_service.prers import ReliabilityAnalyzer
    analyzer = ReliabilityAnalyzer()
    dif_results = analyzer.dif_analysis(item_scores, groups)
    return {
        "dif_results": dif_results,
        "flagged_items": [item for item, diff in dif_results.items() if diff > 0.2],
    }


@mcp.tool()
async def update_norms(dimension: str, scores: list[float]) -> dict:
    """Update normative baselines with new sample."""
    from prers_service.prers import PRERDimension, NormativeDatabase
    try:
        dim = PRERDimension(dimension)
    except ValueError:
        return {"error": f"Invalid dimension: {dimension}"}
    norms = NormativeDatabase()
    norms.update_norms(dim, scores)
    return {
        "status": "updated",
        "dimension": dimension,
        "new_norms": norms.norms.get(PRERDimension(dimension), {}),
        "sample_size": norms.sample_sizes.get(PRERDimension(dimension), 0),
    }


@mcp.tool()
async def generate_test_battery(dimension: str | None = None) -> dict:
    """Generate PRERS test battery for dimension(s)."""
    from prers_service.prers import PRERSTestBattery, PRERDimension
    battery = PRERSTestBattery()
    if dimension:
        try:
            dim = PRERDimension(dimension)
            items = battery.generate_test_battery(dim)
        except ValueError:
            return {"error": f"Invalid dimension: {dimension}"}
    else:
        items = battery.generate_test_battery()
    return {
        "items": [
            {
                "id": item.id,
                "dimension": item.dimension.value,
                "item_type": item.item_type.value,
                "prompt": item.prompt,
                "difficulty": item.difficulty,
                "discrimination": item.discrimination,
            }
            for item in items
        ],
        "total_items": len(items),
    }


def main():
    config = load_config()
    import uvicorn
    uvicorn.run(
        "prers_service.main:mcp",
        host=config.host,
        port=config.port,
        log_level=config.log_level.lower(),
    )


if __name__ == "__main__":
    main()
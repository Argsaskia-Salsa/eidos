"""
Generative FS Service — Generative File System with AI-powered file operations.

MCP Server exposing generative file operations.
"""

from mcp.server.fastmcp import FastMCP

from generative_fs.config import GenerativeFSConfig, load_config
from generative_fs.generative_fs import (
    GenerativeFS,
    TemplateEngine,
    FeatureFlags,
    FeatureFlag,
    FileType,
    FileTemplate,
    GenerationRequest,
    GenerationResult,
    create_file_tool,
    write_file_tool,
    read_file_tool,
    delete_file_tool,
    list_files_tool,
    register_template_tool,
)

mcp = FastMCP("generative-fs")


# Global instance
_genfs: GenerativeFS | None = None


def get_genfs() -> GenerativeFS:
    """Get or create global GenerativeFS instance."""
    global _genfs
    if _genfs is None:
        config = load_config()
        _genfs = GenerativeFS(
            root_path=str(config.root_path),
            feature_flags=FeatureFlags(flags={
                FeatureFlag.BASIC_OPS: config.enable_basic_ops,
                FeatureFlag.TEMPLATE_GEN: config.enable_template_gen,
                FeatureFlag.CODE_GEN: config.enable_code_gen,
                FeatureFlag.AI_WRITE: config.enable_ai_write,
                FeatureFlag.REFACTOR: config.enable_refactor,
            })
        )
    return _genfs


@mcp.tool()
async def create_file(
    target_path: str,
    content: str = "",
    file_type: str = "text",
    template_id: str | None = None,
    variables: dict[str, str] | None = None
) -> dict:
    """Create a file with optional template."""
    genfs = get_genfs()
    request = GenerationRequest(
        operation="create",
        target_path=target_path,
        content=content,
        file_type=FileType(file_type),
        template_id=template_id,
        variables=variables or {}
    )
    result = await genfs.create_file(request)
    return {
        "success": result.success,
        "file_path": result.file_path,
        "content": result.content,
        "error": result.error,
        "metadata": result.metadata
    }


@mcp.tool()
async def write_file(
    target_path: str,
    content: str = "",
    file_type: str = "text",
    template_id: str | None = None,
    variables: dict[str, str] | None = None
) -> dict:
    """Write/overwrite a file with optional template."""
    genfs = get_genfs()
    request = GenerationRequest(
        operation="write",
        target_path=target_path,
        content=content,
        file_type=FileType(file_type),
        template_id=template_id,
        variables=variables or {}
    )
    result = await genfs.write_file(request)
    return {
        "success": result.success,
        "file_path": result.file_path,
        "content": result.content,
        "error": result.error,
        "metadata": result.metadata
    }


@mcp.tool()
async def read_file(path: str) -> dict:
    """Read file content."""
    genfs = get_genfs()
    result = await genfs.read_file(path)
    return {
        "success": result.success,
        "file_path": result.file_path,
        "content": result.content,
        "error": result.error,
        "metadata": result.metadata
    }


@mcp.tool()
async def delete_file(path: str) -> dict:
    """Delete a file."""
    genfs = get_genfs()
    result = await genfs.delete_file(path)
    return {
        "success": result.success,
        "file_path": result.file_path,
        "error": result.error,
        "metadata": result.metadata
    }


@mcp.tool()
async def list_files(path: str = "", pattern: str = "*") -> dict:
    """List files in directory."""
    genfs = get_genfs()
    result = await genfs.list_files(path, pattern)
    return {
        "success": result.success,
        "content": result.content,
        "error": result.error,
        "metadata": result.metadata
    }


@mcp.tool()
async def register_template(
    name: str,
    description: str,
    file_type: str,
    template_content: str,
    variables: dict[str, str]
) -> dict:
    """Register a new template."""
    genfs = get_genfs()
    template = FileTemplate(
        name=name,
        description=description,
        file_type=FileType(file_type),
        template_content=template_content,
        variables=variables
    )
    template_id = genfs.register_template(template)
    return {
        "success": True,
        "template_id": template_id
    }


@mcp.tool()
async def list_templates() -> dict:
    """List all registered templates."""
    genfs = get_genfs()
    templates = genfs.list_templates()
    return {
        "templates": [
            {
                "id": t.id,
                "name": t.name,
                "description": t.description,
                "file_type": t.file_type.value,
                "variables": t.variables,
                "created_at": t.created_at.isoformat()
            }
            for t in templates
        ]
    }


@mcp.tool()
async def get_history(limit: int = 50) -> dict:
    """Get operation history."""
    genfs = get_genfs()
    history = genfs.get_history(limit)
    return {
        "history": [
            {
                "id": r.id,
                "request_id": r.request_id,
                "success": r.success,
                "file_path": r.file_path,
                "error": r.error,
                "timestamp": r.timestamp.isoformat()
            }
            for r in history
        ]
    }


@mcp.tool()
async def get_state() -> dict:
    """Get service state."""
    genfs = get_genfs()
    return genfs.export_state()


def main():
    config = load_config()
    import uvicorn
    uvicorn.run(
        "generative_fs.main:mcp",
        host=config.host,
        port=config.port,
        log_level=config.log_level.lower(),
    )


if __name__ == "__main__":
    main()
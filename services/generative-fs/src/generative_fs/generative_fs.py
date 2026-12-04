"""
Generative FS Service — Generative File System with AI-powered file operations.

Implements:
- File CRUD operations with AI-assisted content generation
- Template-based file generation
- Code generation from specifications
- Feature flag support
- MCP tool exposure
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any
import uuid
import json
import shutil
import os


class FeatureFlag(Enum):
    """Feature flags for generative capabilities."""
    BASIC_OPS = "basic_ops"           # Basic CRUD (always enabled)
    TEMPLATE_GEN = "template_gen"     # Template-based generation
    CODE_GEN = "code_gen"             # Code generation from specs
    AI_WRITE = "ai_write"             # AI-assisted writing
    REFACTOR = "refactor"             # Automated refactoring


class FileType(Enum):
    """Supported file types for generation."""
    PYTHON = "python"
    MARKDOWN = "markdown"
    YAML = "yaml"
    JSON = "json"
    TEXT = "text"
    DOCKERFILE = "dockerfile"
    CONFIG = "config"


@dataclass
class FeatureFlags:
    """Feature flag configuration."""
    flags: dict[FeatureFlag, bool] = field(default_factory=lambda: {
        FeatureFlag.BASIC_OPS: True,
        FeatureFlag.TEMPLATE_GEN: True,
        FeatureFlag.CODE_GEN: False,
        FeatureFlag.AI_WRITE: False,
        FeatureFlag.REFACTOR: False,
    })

    def is_enabled(self, flag: FeatureFlag) -> bool:
        return self.flags.get(flag, False)

    def enable(self, flag: FeatureFlag) -> None:
        self.flags[flag] = True

    def disable(self, flag: FeatureFlag) -> None:
        self.flags[flag] = False


@dataclass
class FileTemplate:
    """Template for file generation."""
    name: str = ""
    description: str = ""
    file_type: FileType = FileType.TEXT
    template_content: str = ""
    variables: dict[str, str] = field(default_factory=dict)  # var_name -> description
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class GenerationRequest:
    """Request for generative file operation."""
    operation: str  # "create", "write", "refactor", "generate"
    target_path: str
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    file_type: FileType = FileType.TEXT
    content: str = ""
    template_id: str | None = None
    variables: dict[str, str] = field(default_factory=dict)
    spec: str = ""  # Natural language specification for generation
    context: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class GenerationResult:
    """Result of generative file operation."""
    request_id: str = ""
    success: bool = False
    file_path: str = ""
    content: str = ""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


class TemplateEngine:
    """Simple template engine for file generation."""

    def __init__(self):
        self.templates: dict[str, FileTemplate] = {}
        self._register_default_templates()

    def _register_default_templates(self) -> None:
        """Register built-in templates."""
        templates = [
            FileTemplate(
                name="python_module",
                description="Basic Python module structure",
                file_type=FileType.PYTHON,
                template_content='"""\n{{description}}\n"""\n\n{{imports}}\n\n{{code}}\n',
                variables={"description": "Module description", "imports": "Import statements", "code": "Module code"}
            ),
            FileTemplate(
                name="python_class",
                description="Python class with docstring",
                file_type=FileType.PYTHON,
                template_content='class {{class_name}}:\n    """{{description}}"""\n\n    def __init__(self{{init_args}}):\n        {{init_body}}\n\n    {{methods}}\n',
                variables={"class_name": "Class name", "description": "Class description", "init_args": "Init arguments", "init_body": "Init body", "methods": "Method definitions"}
            ),
            FileTemplate(
                name="markdown_doc",
                description="Markdown documentation template",
                file_type=FileType.MARKDOWN,
                template_content='# {{title}}\n\n{{description}}\n\n## Overview\n{{overview}}\n\n## Details\n{{details}}\n',
                variables={"title": "Document title", "description": "Short description", "overview": "Overview section", "details": "Detailed content"}
            ),
            FileTemplate(
                name="dockerfile",
                description="Dockerfile template",
                file_type=FileType.DOCKERFILE,
                template_content='FROM {{base_image}}\n\nWORKDIR {{workdir}}\n\nCOPY {{copy_files}} .\n\nRUN {{install_commands}}\n\nCMD ["{{cmd}}"]\n',
                variables={"base_image": "Base image", "workdir": "Working directory", "copy_files": "Files to copy", "install_commands": "Install commands", "cmd": "Start command"}
            ),
            FileTemplate(
                name="systemd_service",
                description="Systemd service unit file",
                file_type=FileType.CONFIG,
                template_content='[Unit]\nDescription={{description}}\nAfter={{after}}\n\n[Service]\nType={{type}}\nWorkingDirectory={{working_dir}}\nExecStart={{exec_start}}\nRestart={{restart}}\nRestartSec={{restart_sec}}\nEnvironment={{env_vars}}\n\n[Install]\nWantedBy={{wanted_by}}\n',
                variables={"description": "Service description", "after": "After dependencies", "type": "Service type", "working_dir": "Working directory", "exec_start": "Start command", "restart": "Restart policy", "restart_sec": "Restart delay", "env_vars": "Environment variables", "wanted_by": "Wanted by target"}
            ),
        ]
        for t in templates:
            self.templates[t.id] = t

    def register_template(self, template: FileTemplate) -> str:
        """Register a new template."""
        self.templates[template.id] = template
        return template.id

    def get_template(self, template_id: str) -> FileTemplate | None:
        return self.templates.get(template_id)

    def list_templates(self) -> list[FileTemplate]:
        return list(self.templates.values())

    def render(self, template_id: str, variables: dict[str, str]) -> str | None:
        """Render template with variables."""
        template = self.templates.get(template_id)
        if not template:
            return None

        content = template.template_content
        for key, value in variables.items():
            content = content.replace("{{" + key + "}}", value)
        return content


class GenerativeFS:
    """Generative File System with AI-assisted operations."""

    def __init__(self, root_path: str = "/home/erika/projects/eidos", feature_flags: FeatureFlags | None = None):
        self.root_path = Path(root_path).resolve()
        self.feature_flags = feature_flags or FeatureFlags()
        self.template_engine = TemplateEngine()
        self.operation_history: list[GenerationResult] = []

        # Ensure root exists
        self.root_path.mkdir(parents=True, exist_ok=True)

    def _resolve_path(self, path: str) -> Path:
        """Resolve and validate path within root."""
        target = (self.root_path / path).resolve()
        # Security: ensure path is within root
        if not str(target).startswith(str(self.root_path)):
            raise ValueError(f"Path {path} escapes root directory")
        return target

    async def create_file(self, request: GenerationRequest) -> GenerationResult:
        """Create a new file with optional template/generation."""
        if not self.feature_flags.is_enabled(FeatureFlag.BASIC_OPS):
            return GenerationResult(
                request_id=request.id,
                success=False,
                error="Basic operations not enabled"
            )

        try:
            target = self._resolve_path(request.target_path)

            # Check if file exists
            if target.exists():
                return GenerationResult(
                    request_id=request.id,
                    success=False,
                    error=f"File already exists: {request.target_path}"
                )

            # Generate content
            content = await self._generate_content(request)

            # Ensure parent directory exists
            target.parent.mkdir(parents=True, exist_ok=True)

            # Write file
            target.write_text(content, encoding="utf-8")

            result = GenerationResult(
                request_id=request.id,
                success=True,
                file_path=str(target.relative_to(self.root_path)),
                content=content,
                metadata={"operation": "create", "file_type": request.file_type.value}
            )

        except Exception as e:
            result = GenerationResult(
                request_id=request.id,
                success=False,
                error=str(e)
            )

        self.operation_history.append(result)
        return result

    async def write_file(self, request: GenerationRequest) -> GenerationResult:
        """Write/overwrite file with optional generation."""
        if not self.feature_flags.is_enabled(FeatureFlag.BASIC_OPS):
            return GenerationResult(
                request_id=request.id,
                success=False,
                error="Basic operations not enabled"
            )

        try:
            target = self._resolve_path(request.target_path)

            # Generate content
            content = await self._generate_content(request)

            # Ensure parent directory exists
            target.parent.mkdir(parents=True, exist_ok=True)

            # Write file
            target.write_text(content, encoding="utf-8")

            result = GenerationResult(
                request_id=request.id,
                success=True,
                file_path=str(target.relative_to(self.root_path)),
                content=content,
                metadata={"operation": "write", "file_type": request.file_type.value}
            )

        except Exception as e:
            result = GenerationResult(
                request_id=request.id,
                success=False,
                error=str(e)
            )

        self.operation_history.append(result)
        return result

    async def read_file(self, path: str) -> GenerationResult:
        """Read file content."""
        if not self.feature_flags.is_enabled(FeatureFlag.BASIC_OPS):
            return GenerationResult(
                request_id="",
                success=False,
                error="Basic operations not enabled"
            )

        try:
            target = self._resolve_path(path)
            if not target.exists():
                return GenerationResult(
                    request_id="",
                    success=False,
                    error=f"File not found: {path}"
                )

            content = target.read_text(encoding="utf-8")
            return GenerationResult(
                request_id="",
                success=True,
                file_path=path,
                content=content,
                metadata={"operation": "read"}
            )
        except Exception as e:
            return GenerationResult(
                request_id="",
                success=False,
                error=str(e)
            )

    async def delete_file(self, path: str) -> GenerationResult:
        """Delete a file."""
        if not self.feature_flags.is_enabled(FeatureFlag.BASIC_OPS):
            return GenerationResult(
                request_id="",
                success=False,
                error="Basic operations not enabled"
            )

        try:
            target = self._resolve_path(path)
            if not target.exists():
                return GenerationResult(
                    request_id="",
                    success=False,
                    error=f"File not found: {path}"
                )

            target.unlink()
            return GenerationResult(
                request_id="",
                success=True,
                file_path=path,
                metadata={"operation": "delete"}
            )
        except Exception as e:
            return GenerationResult(
                request_id="",
                success=False,
                error=str(e)
            )

    async def list_files(self, path: str = "", pattern: str = "*") -> GenerationResult:
        """List files in directory."""
        try:
            target = self._resolve_path(path)
            if not target.exists():
                return GenerationResult(
                    request_id="",
                    success=False,
                    error=f"Path not found: {path}"
                )

            if target.is_file():
                files = [target]
            else:
                files = list(target.glob(pattern))

            files_data = []
            for f in files:
                rel = f.relative_to(self.root_path)
                stat = f.stat()
                files_data.append({
                    "path": str(rel),
                    "is_file": f.is_file(),
                    "size": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat()
                })

            return GenerationResult(
                request_id="",
                success=True,
                content=json.dumps(files_data, indent=2),
                metadata={"operation": "list", "count": len(files_data)}
            )
        except Exception as e:
            return GenerationResult(
                request_id="",
                success=False,
                error=str(e)
            )

    async def _generate_content(self, request: GenerationRequest) -> str:
        """Generate content based on request."""
        # Use template if specified
        if request.template_id and self.feature_flags.is_enabled(FeatureFlag.TEMPLATE_GEN):
            rendered = self.template_engine.render(request.template_id, request.variables)
            if rendered is not None:
                return rendered

        # Use spec-based generation (placeholder for AI integration)
        if request.spec and self.feature_flags.is_enabled(FeatureFlag.CODE_GEN):
            # In real implementation, this would call an LLM
            return self._generate_from_spec(request)

        # Use provided content
        if request.content:
            return request.content

        # Default: empty file
        return ""

    def _generate_from_spec(self, request: GenerationRequest) -> str:
        """Generate content from specification (placeholder for LLM integration)."""
        # This is a placeholder for LLM-based generation
        # In production, would call LLM gateway with the spec
        file_type = request.file_type.value

        if file_type == "python":
            return f'"""\n{request.spec}\n"""\n\n# TODO: Implement based on spec\npass\n'
        elif file_type == "markdown":
            return f"# Generated Document\n\n{request.spec}\n"
        elif file_type == "yaml":
            return f"# Generated from spec\n# {request.spec}\nkey: value\n"
        elif file_type == "json":
            return '{\n  "generated": true,\n  "spec": "' + request.spec.replace('"', '\\"') + '"\n}'
        else:
            return f"# Generated from spec\n{request.spec}\n"

    def register_template(self, template: FileTemplate) -> str:
        """Register a new template."""
        return self.template_engine.register_template(template)

    def list_templates(self) -> list[FileTemplate]:
        return self.template_engine.list_templates()

    def get_history(self, limit: int = 50) -> list[GenerationResult]:
        """Get operation history."""
        return self.operation_history[-limit:]

    def export_state(self) -> dict:
        """Export service state."""
        return {
            "root_path": str(self.root_path),
            "feature_flags": {k.value: v for k, v in self.feature_flags.flags.items()},
            "templates": len(self.template_engine.templates),
            "operations_count": len(self.operation_history),
            "recent_operations": [
                {
                    "id": r.id,
                    "request_id": r.request_id,
                    "success": r.success,
                    "file_path": r.file_path,
                    "error": r.error,
                    "timestamp": r.timestamp.isoformat()
                }
                for r in self.operation_history[-10:]
            ]
        }


# MCP Tool Interface Functions

async def create_file_tool(target_path: str, content: str = "", file_type: str = "text", template_id: str | None = None, variables: dict[str, str] | None = None) -> dict[str, Any]:
    """MCP Tool: Create a file with optional template."""
    return {
        "tool": "create_file",
        "target_path": target_path,
        "content": content,
        "file_type": file_type,
        "template_id": template_id,
        "variables": variables or {},
        "status": "interface_only"
    }


async def write_file_tool(target_path: str, content: str = "", file_type: str = "text", template_id: str | None = None, variables: dict[str, str] | None = None) -> dict[str, Any]:
    """MCP Tool: Write/overwrite a file."""
    return {
        "tool": "write_file",
        "target_path": target_path,
        "content": content,
        "file_type": file_type,
        "template_id": template_id,
        "variables": variables or {},
        "status": "interface_only"
    }


async def read_file_tool(path: str) -> dict[str, Any]:
    """MCP Tool: Read file content."""
    return {
        "tool": "read_file",
        "path": path,
        "status": "interface_only"
    }


async def delete_file_tool(path: str) -> dict[str, Any]:
    """MCP Tool: Delete a file."""
    return {
        "tool": "delete_file",
        "path": path,
        "status": "interface_only"
    }


async def list_files_tool(path: str = "", pattern: str = "*") -> dict[str, Any]:
    """MCP Tool: List files in directory."""
    return {
        "tool": "list_files",
        "path": path,
        "pattern": pattern,
        "status": "interface_only"
    }


async def register_template_tool(name: str, description: str, file_type: str, template_content: str, variables: dict[str, str]) -> dict[str, Any]:
    """MCP Tool: Register a new template."""
    return {
        "tool": "register_template",
        "name": name,
        "description": description,
        "file_type": file_type,
        "template_content": template_content,
        "variables": variables,
        "status": "interface_only"
    }
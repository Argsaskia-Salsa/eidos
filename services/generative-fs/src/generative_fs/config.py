"""
Generative FS Service Configuration
"""
from pathlib import Path

from eidos_shared.config import BaseServiceSettings
from pydantic import Field
from pydantic_settings import SettingsConfigDict


class GenerativeFSConfig(BaseServiceSettings):
    """Configuration for Generative FS Service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_prefix="GENFS_",
    )

    # Service
    host: str = Field(default="0.0.0.0", description="MCP server host")
    port: int = Field(default=8797, ge=1, le=65535, description="MCP server port")
    log_level: str = Field(default="INFO", description="Log level")

    # Feature Flags
    enable_basic_ops: bool = Field(default=True, description="Enable basic file operations")
    enable_template_gen: bool = Field(default=True, description="Enable template-based generation")
    enable_code_gen: bool = Field(default=False, description="Enable code generation from specs")
    enable_ai_write: bool = Field(default=False, description="Enable AI-assisted writing")
    enable_refactor: bool = Field(default=False, description="Enable automated refactoring")

    # Root directory
    root_path: Path = Field(default=Path.home() / "projects" / "eidos", description="Root directory for file operations")

    # Templates
    templates_dir: Path = Field(default=Path.home() / ".config" / "eidos" / "generative-fs" / "templates", description="Templates directory")

    # Limits
    max_file_size_mb: int = Field(default=10, ge=1, le=100, description="Max file size in MB")
    max_history: int = Field(default=1000, ge=10, description="Max operation history entries")

    # MCP
    mcp_timeout: float = Field(default=30.0, ge=0.1, description="MCP call timeout")
    mcp_max_retries: int = Field(default=3, ge=0, description="Max MCP retries")


def load_config(config_path: Path | None = None) -> GenerativeFSConfig:
    """Load configuration from YAML file if provided, otherwise from env/defaults."""
    if config_path and config_path.exists():
        import yaml
        with config_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return GenerativeFSConfig(**data)
    return GenerativeFSConfig()

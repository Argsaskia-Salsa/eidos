"""
Tests for Generative FS Service
"""

import json
import pytest
import tempfile
from pathlib import Path

from generative_fs.generative_fs import (
    GenerativeFS,
    TemplateEngine,
    FeatureFlags,
    FeatureFlag,
    FileType,
    FileTemplate,
    GenerationRequest,
    GenerationResult,
)


class TestTemplateEngine:
    """Tests for TemplateEngine."""

    @pytest.fixture
    def engine(self):
        return TemplateEngine()

    def test_register_default_templates(self, engine):
        """Test default templates are registered."""
        templates = engine.list_templates()
        assert len(templates) >= 5  # python_module, python_class, markdown_doc, dockerfile, systemd_service
        names = {t.name for t in templates}
        assert "python_module" in names
        assert "python_class" in names
        assert "markdown_doc" in names
        assert "dockerfile" in names
        assert "systemd_service" in names

    def test_render_template(self, engine):
        """Test template rendering."""
        templates = engine.list_templates()
        python_class = next(t for t in templates if t.name == "python_class")
        rendered = engine.render(python_class.id, {
            "class_name": "TestClass",
            "description": "A test class",
            "init_args": "",
            "init_body": "pass",
            "methods": "def hello(self): return 'hello'"
        })
        assert "class TestClass:" in rendered
        assert "A test class" in rendered

    def test_register_custom_template(self, engine):
        """Test registering custom template."""
        template = FileTemplate(
            name="custom_test",
            description="Custom test template",
            file_type=FileType.TEXT,
            template_content="Hello {{name}}!",
            variables={"name": "Name to greet"}
        )
        template_id = engine.register_template(template)
        assert template_id in engine.templates
        rendered = engine.render(template_id, {"name": "World"})
        assert rendered == "Hello World!"


class TestGenerativeFS:
    """Tests for GenerativeFS."""

    @pytest.fixture
    def temp_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            yield Path(tmpdir)

    @pytest.fixture
    def genfs(self, temp_dir):
        return GenerativeFS(root_path=str(temp_dir))

    @pytest.mark.asyncio
    async def test_create_file(self, genfs):
        """Test file creation."""
        request = GenerationRequest(
            operation="create",
            target_path="test.txt",
            content="Hello, World!",
            file_type=FileType.TEXT
        )
        result = await genfs.create_file(request)
        assert result.success
        assert result.file_path == "test.txt"
        assert result.content == "Hello, World!"

    @pytest.mark.asyncio
    async def test_create_file_duplicate(self, genfs):
        """Test creating duplicate file fails."""
        request1 = GenerationRequest(
            operation="create",
            target_path="duplicate.txt",
            content="First",
            file_type=FileType.TEXT
        )
        await genfs.create_file(request1)

        request2 = GenerationRequest(
            operation="create",
            target_path="duplicate.txt",
            content="Second",
            file_type=FileType.TEXT
        )
        result = await genfs.create_file(request2)
        assert not result.success
        assert "already exists" in result.error

    @pytest.mark.asyncio
    async def test_write_file(self, genfs):
        """Test file writing/overwriting."""
        # Create first
        await genfs.create_file(GenerationRequest(
            operation="create",
            target_path="write_test.txt",
            content="Original",
            file_type=FileType.TEXT
        ))

        # Overwrite
        result = await genfs.write_file(GenerationRequest(
            operation="write",
            target_path="write_test.txt",
            content="Updated",
            file_type=FileType.TEXT
        ))
        assert result.success
        assert result.content == "Updated"

        # Verify
        read_result = await genfs.read_file("write_test.txt")
        assert read_result.content == "Updated"

    @pytest.mark.asyncio
    async def test_read_file(self, genfs):
        """Test file reading."""
        await genfs.create_file(GenerationRequest(
            operation="create",
            target_path="read_test.txt",
            content="Read me!",
            file_type=FileType.TEXT
        ))
        result = await genfs.read_file("read_test.txt")
        assert result.success
        assert result.content == "Read me!"

    @pytest.mark.asyncio
    async def test_read_nonexistent(self, genfs):
        """Test reading nonexistent file."""
        result = await genfs.read_file("nonexistent.txt")
        assert not result.success
        assert "not found" in result.error

    @pytest.mark.asyncio
    async def test_delete_file(self, genfs):
        """Test file deletion."""
        await genfs.create_file(GenerationRequest(
            operation="create",
            target_path="delete_me.txt",
            content="Delete me",
            file_type=FileType.TEXT
        ))
        result = await genfs.delete_file("delete_me.txt")
        assert result.success

        # Verify deleted
        read_result = await genfs.read_file("delete_me.txt")
        assert not read_result.success

    @pytest.mark.asyncio
    async def test_list_files(self, genfs):
        """Test file listing."""
        await genfs.create_file(GenerationRequest(operation="create", target_path="a.txt", content="a"))
        await genfs.create_file(GenerationRequest(operation="create", target_path="b.txt", content="b"))
        await genfs.create_file(GenerationRequest(operation="create", target_path="sub/c.txt", content="c"))

        result = await genfs.list_files("", "**/*.txt")
        assert result.success
        files = json.loads(result.content)
        paths = {f["path"] for f in files}
        assert "a.txt" in paths
        assert "b.txt" in paths
        assert "sub/c.txt" in paths

    @pytest.mark.asyncio
    async def test_template_creation(self, genfs):
        """Test template-based file creation."""
        # Register template
        template = FileTemplate(
            name="test_template",
            description="Test template",
            file_type=FileType.TEXT,
            template_content="Hello {{name}}!",
            variables={"name": "Name"}
        )
        template_id = genfs.register_template(template)

        # Create file from template
        request = GenerationRequest(
            operation="create",
            target_path="templated.txt",
            file_type=FileType.TEXT,
            template_id=template_id,
            variables={"name": "Generative FS"}
        )
        result = await genfs.create_file(request)
        assert result.success
        assert result.content == "Hello Generative FS!"

    @pytest.mark.asyncio
    async def test_template_listing(self, genfs):
        """Test template listing."""
        templates = genfs.list_templates()
        assert len(templates) >= 5  # Default templates

    @pytest.mark.asyncio
    async def test_feature_flags(self, temp_dir):
        """Test feature flag gating."""
        flags = FeatureFlags(flags={
            FeatureFlag.BASIC_OPS: False,
            FeatureFlag.TEMPLATE_GEN: True,
        })
        genfs = GenerativeFS(root_path=str(temp_dir), feature_flags=flags)

        result = await genfs.create_file(GenerationRequest(
            operation="create",
            target_path="test.txt",
            content="test",
            file_type=FileType.TEXT
        ))
        assert not result.success
        assert "not enabled" in result.error

    @pytest.mark.asyncio
    async def test_history(self, genfs):
        """Test operation history."""
        await genfs.create_file(GenerationRequest(operation="create", target_path="h1.txt", content="1"))
        await genfs.create_file(GenerationRequest(operation="create", target_path="h2.txt", content="2"))

        history = genfs.get_history(10)
        assert len(history) >= 2

    @pytest.mark.asyncio
    async def test_export_state(self, genfs):
        """Test state export."""
        state = genfs.export_state()
        assert "root_path" in state
        assert "feature_flags" in state
        assert "templates" in state
        assert "operations_count" in state
        assert "recent_operations" in state


class TestFeatureFlags:
    """Tests for FeatureFlags."""

    def test_default_flags(self):
        """Test default feature flags."""
        flags = FeatureFlags()
        assert flags.is_enabled(FeatureFlag.BASIC_OPS)
        assert flags.is_enabled(FeatureFlag.TEMPLATE_GEN)
        assert not flags.is_enabled(FeatureFlag.CODE_GEN)
        assert not flags.is_enabled(FeatureFlag.AI_WRITE)
        assert not flags.is_enabled(FeatureFlag.REFACTOR)

    def test_enable_disable(self):
        """Test enabling/disabling flags."""
        flags = FeatureFlags()
        flags.disable(FeatureFlag.BASIC_OPS)
        assert not flags.is_enabled(FeatureFlag.BASIC_OPS)
        flags.enable(FeatureFlag.CODE_GEN)
        assert flags.is_enabled(FeatureFlag.CODE_GEN)


class TestFileTemplate:
    """Tests for FileTemplate."""

    def test_template_creation(self):
        """Test template creation."""
        template = FileTemplate(
            name="test",
            description="Test template",
            file_type=FileType.PYTHON,
            template_content="print('{{message}}')",
            variables={"message": "Message to print"}
        )
        assert template.name == "test"
        assert template.variables["message"] == "Message to print"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
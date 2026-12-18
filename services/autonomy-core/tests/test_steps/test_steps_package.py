"""Package-level tests for autonomy_core.steps (Epic 7.2.12)."""

import importlib
import pkgutil

import autonomy_core.steps as steps


class TestStepsPackage:
    def test_all_exports_resolve(self):
        missing = [name for name in steps.__all__ if not hasattr(steps, name)]
        assert missing == []

    def test_eleven_step_classes_exported(self):
        step_names = [
            "ScanStep", "MotiveStep", "PerceiveStep", "PredictStep", "GoalStep",
            "PrioritizeStep", "RealityTestStep", "ActivateStep", "LearnStep",
            "DreamStep", "VoiceStep",
        ]
        for name in step_names:
            assert name in steps.__all__, f"{name} missing from exports"
            assert hasattr(steps, name)

    def test_no_circular_imports_every_module_loads(self):
        """Every steps submodule imports cleanly standalone (7.2.12)."""
        package_path = steps.__path__
        modules = []
        for info in pkgutil.iter_modules(package_path):
            modules.append(f"autonomy_core.steps.{info.name}")
        assert len(modules) >= 15  # 11 steps + 4 support modules
        for module_name in modules:
            importlib.import_module(module_name)  # would raise on circularity

    def test_package_has_no_heavy_service_imports(self):
        """Steps depend on leaf autonomy_core modules only — no MCP clients,
        no identity/apperception service imports (injection seams instead)."""
        forbidden_prefixes = ("identity", "apperception", "predict_learn")
        offenders = []
        for info in pkgutil.iter_modules(steps.__path__):
            module = importlib.import_module(f"autonomy_core.steps.{info.name}")
            for attr in vars(module).values():
                module_name = getattr(attr, "__module__", "") or ""
                if module_name and any(
                    module_name.split(".")[0] == prefix for prefix in forbidden_prefixes
                ):
                    # Classes from these services are only allowed as type hints
                    # (strings, never imported objects) — flag real imports.
                    offenders.append((info.name, attr))
        assert offenders == []
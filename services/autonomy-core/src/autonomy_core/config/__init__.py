"""autonomy_core.config — configuration foundation (Phase 4.1).

Single-source configuration package for autonomy-core:

- :class:`AutonomyConfig` / :func:`load_config` — service settings + YAML
  config loaders (thresholds, stress detector, teleological, surfaces).
- :class:`SurfacesConfig` — forward model input surface definitions (dim=53).
- :class:`ConfigWatcher` — file mtime watch + SIGHUP reload (G1 §1).

The historical module ``autonomy_core.config`` (a single ``config.py``) became
this package in Phase 4.1; ``from autonomy_core.config import AutonomyConfig``
and ``load_config`` keep working unchanged via these re-exports.
"""

from .base import AutonomyConfig, ConfigValidationError, load_config
from .psychometric import PsychometricConfig, PsychometricConfigError, load_psychometric_config
from .surfaces import FeatureGroup, SurfaceConfigError, SurfacesConfig
from .watcher import MAX_PICKUP_SECONDS, ConfigWatcher, watch_autonomy_config

__all__ = [
    "MAX_PICKUP_SECONDS",
    "AutonomyConfig",
    "ConfigValidationError",
    "ConfigWatcher",
    "FeatureGroup",
    "PsychometricConfig",
    "PsychometricConfigError",
    "SurfaceConfigError",
    "SurfacesConfig",
    "load_config",
    "load_psychometric_config",
    "watch_autonomy_config",
]

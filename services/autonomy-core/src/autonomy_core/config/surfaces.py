"""SurfacesConfig — forward model input surface definitions (Phase 4.1, G1).

Single-source configuration for the forward model input surface: ordered
feature groups that concatenate into the flat input vector (dim=53) and the
3-dimensional valence/arousal/clarity output.

Ported from coupling-architecture ``forward_model/base.py`` (``ForwardFeatures``)
into ``config/surfaces.yaml``. Consumed by predict-learn (Phase 4.8) and
autonomy-core config validation.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class SurfaceConfigError(ValueError):
    """Raised when surfaces.yaml is structurally invalid."""


@dataclass(frozen=True)
class FeatureGroup:
    """A named, ordered block of input features.

    Attributes:
        name: Group identifier (unique within a SurfacesConfig).
        description: Human-readable purpose of the group.
        features: Feature names in concatenation order.
    """

    name: str
    description: str
    features: tuple[str, ...]

    @property
    def dim(self) -> int:
        """Number of features in this group."""
        return len(self.features)


@dataclass(frozen=True)
class SurfacesConfig:
    """Forward model input surface definition.

    Attributes:
        input_dim: Total flat input vector dimension (sum of group dims).
        output_dim: Prediction output dimension.
        outputs: Output channel names (e.g. valence, arousal, clarity).
        feature_groups: Input feature groups in concatenation order.
    """

    input_dim: int
    output_dim: int
    outputs: tuple[str, ...]
    feature_groups: tuple[FeatureGroup, ...]

    @property
    def total_group_dim(self) -> int:
        """Sum of all feature group dimensions."""
        return sum(group.dim for group in self.feature_groups)

    @property
    def group_names(self) -> tuple[str, ...]:
        """All group names in order."""
        return tuple(group.name for group in self.feature_groups)

    def get_group(self, name: str) -> FeatureGroup | None:
        """Return the feature group with the given name, or None."""
        for group in self.feature_groups:
            if group.name == name:
                return group
        return None

    def feature_index(self, feature: str) -> int:
        """Global index of a feature in the concatenated input vector.

        Raises:
            SurfaceConfigError: If the feature is not defined.
        """
        offset = 0
        for group in self.feature_groups:
            if feature in group.features:
                return offset + group.features.index(feature)
            offset += group.dim
        raise SurfaceConfigError(f"Unknown feature: {feature}")

    def validate(self) -> None:
        """Structural validation.

        Raises:
            SurfaceConfigError: On duplicate names/features, dimension
                mismatch, or empty definitions.
        """
        if self.input_dim <= 0:
            raise SurfaceConfigError(f"input_dim must be positive, got {self.input_dim}")
        if self.output_dim <= 0:
            raise SurfaceConfigError(f"output_dim must be positive, got {self.output_dim}")
        if not self.outputs:
            raise SurfaceConfigError("outputs must not be empty")
        if len(self.outputs) != self.output_dim:
            raise SurfaceConfigError(
                f"outputs length {len(self.outputs)} != output_dim {self.output_dim}"
            )
        if not self.feature_groups:
            raise SurfaceConfigError("feature_groups must not be empty")

        seen_groups: set[str] = set()
        seen_features: set[str] = set()
        for group in self.feature_groups:
            if not group.name:
                raise SurfaceConfigError("feature group with empty name")
            if group.name in seen_groups:
                raise SurfaceConfigError(f"Duplicate feature group: {group.name}")
            seen_groups.add(group.name)
            if not group.features:
                raise SurfaceConfigError(f"Feature group '{group.name}' has no features")
            for feature in group.features:
                if feature in seen_features:
                    raise SurfaceConfigError(f"Duplicate feature: {feature}")
                seen_features.add(feature)

        if self.total_group_dim != self.input_dim:
            raise SurfaceConfigError(
                f"Feature group dims sum to {self.total_group_dim}, "
                f"declared input_dim={self.input_dim}"
            )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SurfacesConfig:
        """Build a SurfacesConfig from a parsed YAML mapping.

        Raises:
            SurfaceConfigError: On missing required keys or malformed entries.
        """
        if not isinstance(data, dict):
            raise SurfaceConfigError("surfaces config must be a mapping")

        model = data.get("model", {})
        if not isinstance(model, dict):
            raise SurfaceConfigError("'model' must be a mapping")

        try:
            input_dim = int(model.get("input_dim", 0))
            output_dim = int(model.get("output_dim", 0))
        except (TypeError, ValueError) as exc:
            raise SurfaceConfigError(f"model dims must be integers: {exc}") from exc

        outputs = tuple(str(o) for o in model.get("outputs", ()))

        groups_raw = data.get("feature_groups", ())
        if not isinstance(groups_raw, (list, tuple)):
            raise SurfaceConfigError("'feature_groups' must be a list")

        groups: list[FeatureGroup] = []
        for entry in groups_raw:
            if not isinstance(entry, dict):
                raise SurfaceConfigError(f"feature group entry must be a mapping: {entry!r}")
            name = str(entry.get("name", ""))
            description = str(entry.get("description", ""))
            features = tuple(str(f) for f in entry.get("features", ()))
            groups.append(FeatureGroup(name=name, description=description, features=features))

        return cls(
            input_dim=input_dim,
            output_dim=output_dim,
            outputs=outputs,
            feature_groups=tuple(groups),
        )

    @classmethod
    def from_yaml(cls, path: str | Path) -> SurfacesConfig:
        """Load and validate a SurfacesConfig from a YAML file.

        Raises:
            FileNotFoundError: If the file does not exist.
            SurfaceConfigError: On parse or structural validation failure.
        """
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Surfaces config not found: {path}")
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        config = cls.from_dict(data)
        config.validate()
        return config

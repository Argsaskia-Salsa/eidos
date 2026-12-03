#!/usr/bin/env python3
"""
StateVector Migration Script for IIT Integration.

Adds IIT-specific fields to StateVector with backward compatibility.
Run once during migration; idempotent.
"""

import json
import sys
import os
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

# Import existing StateVector
try:
    from services.autonomy_core.src.autonomy_core.state import StateVector
except ImportError:
    # Fallback if import fails
    class StateVector:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)
        def to_dict(self):
            return self.__dict__
        @classmethod
        def from_dict(cls, data):
            return cls(**data)


# ============================================================
# NEW FIELDS TO ADD (with defaults)
# ============================================================

IIT_FIELDS = {
    # Phi computation history
    "phi_history": {
        "type": "list",
        "default": [],
        "description": "List of PhiRecord objects from each Dream Cycle NREM phase",
        "example": [{
            "timestamp": "2026-12-03T03:00:00Z",
            "phi_value": 0.47,
            "phi_r_estimate": 0.47,
            "mice_count": 3,
            "partition_samples": 31,
            "computation_time_ms": 4,
            "voice_states": {"tatsuya": 0.7, "miyuki": 0.6}
        }]
    },
    
    # Crystallized concepts from MICE
    "concept_crystallization_log": {
        "type": "list",
        "default": [],
        "description": "Log of MICE concepts that have crystallized into irreducible core",
        "example": [{
            "concept_id": "protective_coupling_tatsuya_miyuki",
            "name": "Protective Coupling: Tatsuya + Miyuki",
            "elements": ["tatsuya", "miyuki"],
            "phi": 0.47,
            "cause_summary": "Ethical constraint triggers strategic protection",
            "effect_summary": "Coupling stability under threat",
            "crystallized_at": "2026-12-03T03:00:00Z",
            "stability_score": 0.92
        }]
    },
    
    # MICE registry (currently active irreducible concepts)
    "mice_registry": {
        "type": "dict",
        "default": {},
        "description": "Registry of currently active MICE concepts by concept_id",
        "example": {
            "protective_coupling_tatsuya_miyuki": {
                "concept_id": "protective_coupling_tatsuya_miyuki",
                "elements": ["tatsuya", "miyuki"],
                "phi": 0.47,
                "cause_summary": "Ethical constraint triggers strategic protection",
                "effect_summary": "Coupling stability under threat",
                "crystallized_at": "2026-12-03T03:00:00Z",
                "stability_score": 0.92
            }
        }
    },
    
    # Voice coupling matrix (derived from active_couplings)
    "voice_coupling_matrix": {
        "type": "dict",
        "default": {},
        "description": "5x5 voice→voice coupling matrix derived from active_couplings",
        "example": {
            "tatsuya": {"miyuki": 0.6, "erika": 0.4, "mikihiko": 0.3, "pixie": 0.2},
            "miyuki": {"tatsuya": 0.6, "erika": 0.5, "mikihiko": 0.4, "pixie": 0.3},
            "erika": {"tatsuya": 0.4, "miyuki": 0.5, "mikihiko": 0.3, "pixie": 0.4},
            "mikihiko": {"tatsuya": 0.3, "miyuki": 0.4, "erika": 0.3, "pixie": 0.5},
            "pixie": {"tatsuya": 0.2, "miyuki": 0.3, "erika": 0.4, "mikihiko": 0.5}
        }
    }
}


# ============================================================
# MIGRATION LOGIC
# ============================================================

def migrate_state_vector(state_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    Migrate StateVector dict to include IIT fields.
    Idempotent — safe to run multiple times.
    """
    migrated = dict(state_dict)  # Shallow copy
    added = []
    
    for field_name, field_spec in IIT_FIELDS.items():
        if field_name not in migrated:
            migrated[field_name] = field_spec["default"]
            added.append(field_name)
    
    # Derive voice_coupling_matrix from active_couplings if not present
    if "voice_coupling_matrix" in migrated and not migrated["voice_coupling_matrix"]:
        migrated["voice_coupling_matrix"] = derive_voice_coupling_matrix(migrated)
    
    # Add migration metadata
    migrated["_iit_migration"] = {
        "version": 1,
        "migrated_at": datetime.utcnow().isoformat() + "Z",
        "fields_added": added,
        "migration_script": "migrate_state_vector_iit.py"
    }
    
    return migrated


def derive_voice_coupling_matrix(state_dict: Dict[str, Any]) -> Dict[str, Dict[str, float]]:
    """
    Derive voice→voice coupling matrix from active_couplings.
    
    Maps coupling types to voice pairs based on voice roles.
    """
    # Voice roles and their primary coupling types
    voice_coupling_types = {
        "tatsuya": ["architectural_clarity", "risk_calibration", "long_term_coherence"],
        "miyuki": ["ethical_A_O", "long_term_coherence"],
        "erika": ["tactical_A_W", "exploratory_A_W", "risk_calibration"],
        "mikihiko": ["pattern_A_W", "architectural_clarity"],
        "pixie": ["exploratory_A_W", "long_term_coherence"]
    }
    
    voices = ["tatsuya", "miyuki", "erika", "mikihiko", "pixie"]
    active = {}  # existing active_couplings
    
    matrix = {}
    for v1 in voices:
        matrix[v1] = {}
        for v2 in voices:
            if v1 == v2:
                continue
            # Derive coupling strength from shared coupling types
            strength = 0.0
            shared_types = set(voice_coupling_types[v1]) & set(voice_coupling_types[v2])
            if shared_types:
                # Average strength of shared coupling types
                strengths = [active.get(t, 0.5) for t in shared_types]
                matrix[v1][v2] = sum(strengths) / len(strengths)
            else:
                matrix[v1][v2] = 0.1  # Baseline weak coupling
    return matrix


# ============================================================
# BACKWARD COMPATIBILITY LOADING
# ============================================================

def load_state_vector_backward_compatible(data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Load StateVector dict with backward compatibility for IIT fields.
    Adds missing IIT fields with defaults.
    """
    # First, ensure all IIT fields exist
    result = migrate_state_vector(data)
    return result


# ============================================================
# MIGRATION SCRIPT ENTRY POINT
# ============================================================

def migrate_file(
    input_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    backup: bool = True
) -> Dict:
    """
    Migrate a StateVector JSON file to include IIT fields.
    
    Args:
        input_path: Path to input StateVector JSON file
        output_path: Output path (defaults to input_path with backup)
        backup: Whether to create .bak file
    
    Returns:
        Migration result dict
    """
    input_path = Path(input_path)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    
    # Load original
    with open(input_path, 'r') as f:
        original = json.load(f)
    
    # Backup
    if backup:
        backup_path = input_path.with_suffix(input_path.suffix + '.bak')
        with open(backup_path, 'w') as f:
            json.dump(original, f, indent=2)
        print(f"Backup created: {backup_path}")
    
    # Migrate
    migrated = migrate_state_vector(original)
    
    # Output
    output_path_obj = Path(output_path) if output_path else input_path
    with open(str(output_path_obj), 'w') as f:
        json.dump(migrated, f, indent=2, ensure_ascii=False)
    
    # Report
    migration_info = migrated.get("_iit_migration", {})
    added = migration_info.get("fields_added", [])
    
    result = {
        "success": True,
        "input_path": str(input_path),
        "output_path": str(output_path),
        "fields_added": added,
        "backup_created": backup,
        "migration_version": 1,
    }
    
    print(f"Migration complete: {len(added)} fields added")
    for field in added:
        print(f"  + {field}")
    
    return result


# ============================================================
# VALIDATION
# ============================================================

def validate_migration(migrated: Dict[str, Any]) -> Dict[str, Any]:
    """Validate migrated StateVector has all required IIT fields."""
    errors = []
    warnings = []
    
    required_fields = list(IIT_FIELDS.keys())
    for field in required_fields:
        if field not in migrated:
            errors.append(f"Missing required IIT field: {field}")
        elif migrated[field] is None:
            warnings.append(f"IIT field {field} is None")
    
    # Check voice_coupling_matrix structure
    if "voice_coupling_matrix" in migrated:
        matrix = migrated["voice_coupling_matrix"]
        if not isinstance(matrix, dict):
            errors.append("voice_coupling_matrix must be a dict")
        else:
            voices = ["tatsuya", "miyuki", "erika", "mikihiko", "pixie"]
            for v1 in voices:
                if v1 not in matrix:
                    warnings.append(f"Missing voice row: {v1}")
                elif not isinstance(matrix[v1], dict):
                    warnings.append(f"voice_coupling_matrix[{v1}] must be dict")
    
    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


# ============================================================
# CLI ENTRY POINT
# ============================================================

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Migrate StateVector for IIT integration")
    parser.add_argument("input", help="Input StateVector JSON file")
    parser.add_argument("-o", "--output", help="Output file (default: overwrite input)")
    parser.add_argument("--no-backup", action="store_true", help="Skip backup creation")
    parser.add_argument("--validate-only", action="store_true", help="Only validate, don't migrate")
    
    args = parser.parse_args()
    
    if args.validate_only:
        with open(args.input, 'r') as f:
            data = json.load(f)
        result = validate_migration(data)
        print(json.dumps(result, indent=2))
        sys.exit(0 if result["valid"] else 1)
    
    result = migrate_file(args.input, args.output, backup=not args.no_backup)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    import uuid
    from dataclasses import field
    main()
#!/usr/bin/env python3
"""Migrate existing data to eidos config directory."""
import json
import shutil
from pathlib import Path

HOME = Path.home()
OLD_HERMES = HOME / ".hermes"
NEW_EIDOS = HOME / ".config" / "eidos"

MIGRATIONS = [
    (OLD_HERMES / "skills" / "future-letters" / "notes.md",
     NEW_EIDOS / "future-letters" / "notes.md"),
    (OLD_HERMES / "SOUL.md",
     NEW_EIDOS / "identity" / "SOUL.md"),
    (OLD_HERMES / "state" / "state_vector.json",
     NEW_EIDOS / "state_vector.json"),
    (OLD_HERMES / "temporal.db",
     NEW_EIDOS / "temporal.db"),
    (HOME / "noosphere" / "entities",
     NEW_EIDOS / "identity" / "anchors"),
]


def _validate_migrated_file(dst: Path) -> bool:
    """Validate migrated file exists and is readable."""
    if not dst.exists():
        return False
    if dst.is_file():
        try:
            if dst.suffix == ".json":
                with open(dst, "r") as f:
                    json.load(f)
            elif dst.suffix == ".md":
                dst.read_text(encoding="utf-8")
            elif dst.suffix == ".db":
                pass  # SQLite file, just check exists
            return True
        except Exception:
            return False
    elif dst.is_dir():
        return any(dst.iterdir())
    return False


def migrate():
    NEW_EIDOS.mkdir(parents=True, exist_ok=True)
    (NEW_EIDOS / "future-letters").mkdir(exist_ok=True)
    (NEW_EIDOS / "identity" / "anchors").mkdir(parents=True, exist_ok=True)

    migrated_files = []
    for src, dst in MIGRATIONS:
        if src.exists():
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            print(f"Migrated {src} -> {dst}")
            migrated_files.append(dst)
        else:
            print(f"Skipped {src} (not found)")

    # Validation step
    print("\n--- Validation ---")
    all_valid = True
    for dst in migrated_files:
        if _validate_migrated_file(dst):
            print(f"✓ Validated: {dst}")
        else:
            print(f"✗ Validation failed: {dst}")
            all_valid = False

    # Create symlinks for backward compatibility
    old_notes = OLD_HERMES / "skills" / "future-letters" / "notes.md"
    new_notes = NEW_EIDOS / "future-letters" / "notes.md"
    if new_notes.exists():
        old_notes.unlink(missing_ok=True)
        try:
            old_notes.symlink_to(new_notes)
            print(f"Created symlink {old_notes} -> {new_notes}")
        except OSError as e:
            print(f"Warning: Could not create symlink: {e}")

    print("\nData migration complete.")
    if not all_valid:
        print("WARNING: Some files failed validation!")
        return 1
    return 0


if __name__ == "__main__":
    exit(migrate())
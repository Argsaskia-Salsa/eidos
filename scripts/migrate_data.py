#!/usr/bin/env python3
"""Migrate existing data to eidos config directory."""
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


def migrate():
    NEW_EIDOS.mkdir(parents=True, exist_ok=True)
    (NEW_EIDOS / "future-letters").mkdir(exist_ok=True)
    (NEW_EIDOS / "identity" / "anchors").mkdir(parents=True, exist_ok=True)

    for src, dst in MIGRATIONS:
        if src.exists():
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            print(f"Migrated {src} -> {dst}")
        else:
            print(f"Skipped {src} (not found)")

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


if __name__ == "__main__":
    migrate()
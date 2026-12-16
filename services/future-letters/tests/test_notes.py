"""Tests for Future-Letters Notes IO."""

import tempfile
from pathlib import Path

import pytest

from future_letters.config import FutureLettersConfig
from future_letters.notes import (
    append_letter,
    compact_notes,
    generate_letter_content,
    get_letter_by_id,
    get_letters_summary,
    get_pending_letters,
    parse_letters,
    read_notes,
    update_letter_state,
    write_notes,
)


@pytest.fixture
def temp_config():
    """Create config with temporary notes path."""
    with tempfile.TemporaryDirectory() as tmpdir:
        notes_path = Path(tmpdir) / "notes.md"
        config = FutureLettersConfig(
            notes_path=notes_path,
            compact_max_delivered_keep=2,
            compact_max_total_size_kb=8,
            compact_max_age_days=30,
        )
        yield config


def test_generate_letter_content():
    """Test letter content generation."""
    content = generate_letter_content("self_diagnostic")
    assert "Self-Diagnostic" in content
    assert "Ethical_A_O idle" in content

    content = generate_letter_content("unknown_type")
    assert "No template defined" in content


def test_generate_letter_content_intrinsic_desire():
    """GAP1-P1-2: the intrinsic_desire template is registered and renders."""
    from future_letters.notes import LETTER_TEMPLATES

    assert "intrinsic_desire" in LETTER_TEMPLATES

    content = generate_letter_content("intrinsic_desire")
    assert "# Intrinsic Desire Letter" in content
    assert "**Trigger**: Internal drive for growth or mastery" in content
    assert "**Assessment**:" in content
    assert "- Desire type and motivation" in content
    assert "- Alignment with leading motive" in content
    assert "- Resource requirements" in content
    assert "**Action Required**: Pursue intrinsic desire." in content


def test_append_intrinsic_desire_letter(temp_config):
    """GAP1-P1-2: an INTRINSIC_DESIRE letter round-trips through notes.md."""
    letter = {
        "letter_id": "desire-intrinsic-001",
        "trigger_hash": "deadbeefcafe1234",
        "state": "PENDING",
        "letter_type": "INTRINSIC_DESIRE",
        "priority": "HIGH",
        "trigger": "motive_alignment",
        "created": "2026-12-16T00:00:00+00:00",
        "title": "Intrinsic Desire: Mastery",
        "content": "**Source**: motive_alignment\n**Intensity**: 0.85",
        "action_required": "Support the leading motive",
    }
    append_letter(temp_config, letter)

    parsed = get_letter_by_id("desire-intrinsic-001", config=temp_config)
    assert parsed is not None
    assert parsed["letter_type"] == "INTRINSIC_DESIRE"
    assert parsed["state"] == "PENDING"
    assert parsed["priority"] == "HIGH"
    assert parsed["trigger_hash"] == "deadbeefcafe1234"
    assert "motive_alignment" in parsed["content"]


def test_read_write_notes(temp_config):
    """Test reading and writing notes."""
    content = "# Test Notes\n\nSome content."
    write_notes(temp_config, content)

    read_content = read_notes(temp_config)
    assert read_content == content


def test_read_nonexistent_notes(temp_config):
    """Test reading non-existent notes returns empty string."""
    content = read_notes(temp_config)
    assert content == ""


def test_append_letter(temp_config):
    """Test appending a letter."""
    letter = {
        "letter_type": "scheduled",
        "trigger": "Test trigger",
        "title": "Test Letter",
        "content": "Test content",
        "action_required": "Test action",
    }

    letter_id = append_letter(temp_config, letter)

    assert letter_id is not None
    assert len(letter_id) == 16

    letters = parse_letters(config=temp_config)
    assert len(letters) == 1
    assert letters[0]["letter_id"] == letter_id
    assert letters[0]["state"] == "PENDING"
    assert letters[0]["letter_type"] == "scheduled"


def test_append_letter_with_id(temp_config):
    """Test appending letter with pre-existing ID."""
    letter = {
        "letter_id": "custom_id_123456",
        "letter_type": "scheduled",
        "trigger": "Test trigger",
    }

    letter_id = append_letter(temp_config, letter)

    assert letter_id == "custom_id_123456"


def test_parse_letters(temp_config):
    """Test parsing letters from content."""
    # Write test content
    test_content = """# Letters to Future Self

---

*File created: 2026-01-01*
*Ready for your letters, Executor.*

---

---
letter_id: abc123
trigger_hash: hash1
state: PENDING
letter_type: scheduled
priority: LOW
trigger: Test trigger
created: 2026-01-01T00:00:00
delivered: None
completed: None
reflected: None
---
# Scheduled Letter

**Trigger**: Test trigger

Test content

**Action Required**: Test action
"""
    write_notes(temp_config, test_content)

    letters = parse_letters(config=temp_config)

    assert len(letters) == 1
    assert letters[0]["letter_id"] == "abc123"
    assert letters[0]["state"] == "PENDING"
    assert letters[0]["letter_type"] == "scheduled"


def test_get_pending_letters(temp_config):
    """Test getting pending letters."""
    # Add one pending, one delivered
    append_letter(temp_config, {
        "letter_type": "scheduled",
        "trigger": "Pending",
        "state": "PENDING",
    })
    append_letter(temp_config, {
        "letter_type": "scheduled",
        "trigger": "Delivered",
        "state": "DELIVERED",
    })

    pending = get_pending_letters(config=temp_config)

    assert len(pending) == 1
    assert pending[0]["state"] == "PENDING"


def test_get_letter_by_id(temp_config):
    """Test finding letter by ID."""
    append_letter(temp_config, {
        "letter_id": "test_id_123456",
        "letter_type": "scheduled",
        "trigger": "Test",
    })

    letter = get_letter_by_id("test_id_123456", config=temp_config)

    assert letter is not None
    assert letter["letter_id"] == "test_id_123456"

    # Non-existent
    letter = get_letter_by_id("nonexistent", config=temp_config)
    assert letter is None


def test_update_letter_state(temp_config):
    """Test updating letter state."""
    letter_id = append_letter(temp_config, {
        "letter_type": "scheduled",
        "trigger": "Test",
    })

    result = update_letter_state(temp_config, letter_id, "DELIVERED", delivered="2026-01-01T12:00:00")

    assert result is True

    letter = get_letter_by_id(letter_id, config=temp_config)
    assert letter["state"] == "DELIVERED"
    assert letter["delivered"] == "2026-01-01T12:00:00"

    # Non-existent
    result = update_letter_state(temp_config, "nonexistent", "DELIVERED")
    assert result is False


def test_get_letters_summary(temp_config):
    """Test getting letters summary."""
    append_letter(temp_config, {"letter_type": "scheduled", "trigger": "1", "state": "PENDING"})
    append_letter(temp_config, {"letter_type": "scheduled", "trigger": "2", "state": "DELIVERED"})
    append_letter(temp_config, {"letter_type": "verification_report", "trigger": "3", "state": "PENDING"})

    summary = get_letters_summary(config=temp_config)

    assert summary["total"] == 3
    assert summary["by_state"]["PENDING"] == 2
    assert summary["by_state"]["DELIVERED"] == 1
    assert summary["by_type"]["scheduled"] == 2
    assert summary["by_type"]["verification_report"] == 1
    assert summary["pending_count"] == 2


def test_compact_notes_keeps_pending(temp_config):
    """Test compaction keeps PENDING letters."""
    # Add 5 delivered, 2 pending
    for i in range(5):
        append_letter(temp_config, {"letter_type": "scheduled", "trigger": f"D{i}", "state": "DELIVERED"})
    for i in range(2):
        append_letter(temp_config, {"letter_type": "scheduled", "trigger": f"P{i}", "state": "PENDING"})

    compact_notes(temp_config)

    letters = parse_letters(config=temp_config)
    pending = [l for l in letters if l["state"] == "PENDING"]
    delivered = [l for l in letters if l["state"] == "DELIVERED"]

    assert len(pending) == 2
    assert len(delivered) <= 2  # max_delivered_keep=2


def test_compact_notes_size_limit(temp_config):
    """Test compaction respects size limit."""
    # Create large letters
    large_content = "x" * 5000  # 5KB each

    for i in range(3):
        append_letter(temp_config, {
            "letter_type": "scheduled",
            "trigger": f"Large {i}",
            "content": large_content,
            "state": "DELIVERED",
        })

    compact_notes(temp_config)

    parse_letters(config=temp_config)
    content = read_notes(temp_config)

    assert len(content.encode("utf-8")) <= 8 * 1024  # 8KB limit


def test_compact_notes_age_filter(temp_config):
    """Test compaction filters by age."""
    from datetime import UTC, datetime, timedelta

    # Old delivered letter
    old_letter = {
        "letter_id": "old_123456789012",
        "letter_type": "scheduled",
        "trigger": "Old",
        "state": "DELIVERED",
        "created": (datetime.now(UTC) - timedelta(days=60)).isoformat(),
    }
    # Recent delivered letter
    recent_letter = {
        "letter_id": "recent_1234567890",
        "letter_type": "scheduled",
        "trigger": "Recent",
        "state": "DELIVERED",
        "created": datetime.now(UTC).isoformat(),
    }

    # Write directly to test age filtering
    content = read_notes(temp_config)
    if content and not content.endswith("\n"):
        content += "\n"
    content += "\n---\n\n" + "\n".join(f"{k}: {v}" for k, v in old_letter.items()) + "\n---\nOld content\n"
    content += "\n---\n\n" + "\n".join(f"{k}: {v}" for k, v in recent_letter.items()) + "\n---\nRecent content\n"
    write_notes(temp_config, content)

    compact_notes(temp_config, max_age_days=30)

    letters = parse_letters(config=temp_config)
    letter_ids = [l["letter_id"] for l in letters]

    assert "old_123456789012" not in letter_ids  # Should be removed (old)
    assert "recent_1234567890" in letter_ids  # Should be kept (recent)

"""
Future-Letters Notes Utility — Shared lock/parse/write for notes.md
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import portalocker

from .config import FutureLettersConfig


def _get_notes_path(config: FutureLettersConfig) -> Path:
    """Get the notes path from config."""
    return config.notes_path


# Lock functions using portalocker (cross-platform)
def _acquire_lock(file_obj, exclusive=True):
    """Acquire file lock."""
    if exclusive:
        portalocker.lock(file_obj, portalocker.LOCK_EX)
    else:
        portalocker.lock(file_obj, portalocker.LOCK_SH)


def _release_lock(file_obj):
    """Release file lock."""
    portalocker.unlock(file_obj)


# Letter state constants
class LetterState:
    PENDING = "PENDING"
    DELIVERED = "DELIVERED"
    COMPLETED = "COMPLETED"
    REFLECTED = "REFLECTED"
    ARCHIVED = "ARCHIVED"


LETTER_STATE_ORDER = [
    LetterState.PENDING,
    LetterState.DELIVERED,
    LetterState.COMPLETED,
    LetterState.REFLECTED,
    LetterState.ARCHIVED,
]

# Letter templates
LETTER_TEMPLATES = {
    "self_diagnostic": """# Self-Diagnostic Letter

**Trigger**: Ethical_A_O idle > 12h (mandatory self-diagnostic)

**Self-Assessment**:
- Current ethical coupling status
- PRER-2/6/9/10 validation status
- Leading motive alignment

**Action Required**: Review ethical coupling health and re-engage if needed.""",
    "strategic_intervention": """# Strategic Intervention Letter

**Trigger**: Critical atrophy detected (formation_rate < 0.1/hr)

**Assessment**:
- Topology health check
- Perturbation effectiveness
- Strategic_A_W valence status

**Action Required**: Inject synthetic perturbation, verify topology recovery.""",
    "strategic_perturbation": """# Strategic Perturbation Letter

**Trigger**: Atrophy warning (formation_rate < 0.5/hr)

**Assessment**:
- Topology health check
- Perturbation effectiveness
- Strategic_A_W valence trend

**Action Required**: Inject controlled perturbation, monitor recovery.""",
    "valence_recovery": """# Valence Recovery Letter

**Trigger**: Valence collapse (2+ motives negative)

**Assessment**:
- Motive valence status
- Leading motive alignment
- Recovery trajectory

**Action Required**: Targeted perturbation for affected motives.""",
    "verification_report": """# Verification Report Letter

**Trigger**: Verification cycle completed

**Results**:
- Coupling formation rate
- Prediction error rates
- Valence gradients
- Goal completion rates

**Action Required**: Review metrics, adjust parameters if needed.""",
    "meaning_sharing": """# Meaning Sharing Letter

**Trigger**: Meaning extracted, ready for sharing

**Assessment**:
- Extracted meanings summary
- Valence impact
- Applicable contexts

**Action Required**: Integrate meanings into future planning.""",
    "scheduled": """# Scheduled Letter

**Trigger**: Scheduled delivery (08:00 / 14:00 / 20:00 UTC)

**Status Update**:
- Current leading motive
- Topology health
- Upcoming priorities

**Action Required**: Review and continue.""",
    "error_pressure_report": """# Error Pressure Report

**Trigger**: High prediction error (>25%)

**Assessment**:
- A_W prediction error rate
- Strategic recalibration status
- Recalibration effectiveness

**Action Required**: Strategic recalibration review.""",
    "prer11_exploration": """# PRER-11 Exploration Letter

**Trigger**: Autonomous novel coupling formation

**Assessment**:
- Novel coupling opportunities
- Exploration vs exploitation balance
- Topology expansion potential

**Action Required**: Attempt novel coupling formation.""",
    "intrinsic_desire": """# Intrinsic Desire Letter

**Trigger**: Internal drive for growth or mastery

**Assessment**:
- Desire type and motivation
- Alignment with leading motive
- Resource requirements

**Action Required**: Pursue intrinsic desire.""",
}


def generate_letter_content(letter_type: str) -> str:
    """Generate letter content based on type (template fallback)"""
    return LETTER_TEMPLATES.get(letter_type, f"# {letter_type}\n\nNo template defined.\n")


async def generate_letter_content_llm(
    letter_type: str,
    config: FutureLettersConfig,
    context: dict | None = None,
) -> str:
    """Generate letter content using LLM via MCP Gateway.

    Args:
        letter_type: Type of letter to generate
        config: FutureLettersConfig with llm_gateway_url
        context: Optional context dict with current state (valence, arousal, clarity,
                 formation_rate, leading_motive, stress_level, recent_logs, hypotheses)

    Returns:
        Generated letter content as markdown string
    """
    import httpx

    # Build prompt with template as base + context
    template = LETTER_TEMPLATES.get(letter_type, f"# {letter_type}\n\nNo template defined.\n")

    # Default context if not provided
    if context is None:
        context = {}

    valence = context.get("valence", 0.0)
    arousal = context.get("arousal", 0.0)
    clarity = context.get("clarity", 0.5)
    formation_rate = context.get("formation_rate", 0.0)
    leading_motive = context.get("leading_motive", "unknown")
    stress_level = context.get("stress_level", 0.0)
    recent_logs = context.get("recent_logs", [])
    hypotheses = context.get("hypotheses", [])

    # Build contextual prompt
    prompt = f"""You are writing a future letter to yourself (the agent) as part of an autonomous cognitive architecture.

**Letter Type**: {letter_type}
**Trigger**: {context.get("trigger", "Not specified")}

**Current System State**:
- Valence: {valence:.2f} (range -1.0 to 1.0)
- Arousal: {arousal:.2f} (range 0.0 to 1.0)
- Clarity: {clarity:.2f} (range 0.0 to 1.0)
- Formation Rate: {formation_rate:.2f}/hr
- Leading Motive: {leading_motive}
- Stress Level: {stress_level:.2f}

**Template to follow (adapt with actual state):**
{template}

**Requirements:**
1. Write in first person as the agent reflecting on its own state
2. Be specific - reference actual metrics, not generic statements
3. Include actionable assessment based on the current state
4. Keep it concise but meaningful (200-500 words)
5. Output ONLY the markdown content, no extra commentary

**Recent Context:**
"""

    if recent_logs:
        prompt += "\n".join(f"- {log.get('timestamp', '')}: {log.get('message', '')[:150]}" for log in recent_logs[:5])
    else:
        prompt += "No recent logs."

    if hypotheses:
        prompt += "\n\n**Active Hypotheses:**\n"
        prompt += "\n".join(f"- {h.get('description', '')}" for h in hypotheses[:3])

    prompt += """

Write the letter now:"""

    # Call LLM Gateway via MCP JSON-RPC
    mcp_url = config.llm_gateway_url
    session_id = None

    async with httpx.AsyncClient(timeout=60.0) as client:
        # Initialize MCP session
        init_resp = await client.post(
            mcp_url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "future-letters", "version": "1.0"},
                },
            },
        )
        init_resp.raise_for_status()

        # Extract session ID from headers
        session_id = init_resp.headers.get("mcp-session-id")

        if not session_id:
            # Try to get from response body
            import re
            match = re.search(r'mcp-session-id:\s*([a-f0-9]+)', init_resp.text)
            if match:
                session_id = match.group(1)

        if not session_id:
            raise RuntimeError("Failed to get MCP session ID")

        # Call complete tool
        complete_resp = await client.post(
            mcp_url,
            headers={"mcp-session-id": session_id, "Content-Type": "application/json"},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "complete",
                    "arguments": {
                        "prompt": prompt,
                        "model": "reasoning",
                        "temperature": 0.4,
                        "max_tokens": 1500,
                    },
                },
            },
        )
        complete_resp.raise_for_status()

        # Parse SSE response
        for line in complete_resp.text.strip().split("\n"):
            if line.startswith("data: "):
                import json as json_lib
                data = json_lib.loads(line[6:])
                if "result" in data:
                    result = data["result"]
                    if "structuredContent" in result:
                        return result["structuredContent"].get("completion", "")
                    if "content" in result:
                        for c in result["content"]:
                            if c.get("type") == "text":
                                text = c["text"]
                                # Text might be JSON string or plain text
                                try:
                                    parsed = json_lib.loads(text)
                                    return parsed.get("completion", "")
                                except json_lib.JSONDecodeError:
                                    return text

        raise RuntimeError("No completion in LLM response")


def read_notes(config: FutureLettersConfig) -> str:
    """Read entire notes.md content."""
    notes_path = _get_notes_path(config)
    if not notes_path.exists():
        return ""
    with open(notes_path) as f:
        _acquire_lock(f, exclusive=False)
        try:
            return f.read()
        finally:
            _release_lock(f)


def write_notes(config: FutureLettersConfig, content: str) -> None:
    """Write entire notes.md content (with lock)."""
    notes_path = _get_notes_path(config)
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    with open(notes_path, "w") as f:
        _acquire_lock(f, exclusive=True)
        try:
            f.write(content)
        finally:
            _release_lock(f)


def append_letter(config: FutureLettersConfig, letter: dict) -> str:
    """
    Append a new letter to notes.md.
    Returns the letter_id of the appended letter.
    """
    letter_id = letter.get("letter_id")
    if not letter_id:
        trigger_data = {
            "letter_type": letter.get("letter_type", ""),
            "trigger": letter.get("trigger", ""),
            "created": letter.get("created", datetime.now(UTC).isoformat()),
        }
        trigger_str = json.dumps(trigger_data, sort_keys=True)
        letter_id = hashlib.sha256(trigger_str.encode()).hexdigest()[:16]
        letter["letter_id"] = letter_id

    if "state" not in letter:
        letter["state"] = "PENDING"
    if "created" not in letter:
        letter["created"] = datetime.now(UTC).isoformat()

    entry = _format_letter_entry(letter)

    content = read_notes(config)
    if content and not content.endswith("\n"):
        content += "\n"
    content += "\n---\n\n" + entry + "\n"
    write_notes(config, content)

    compact_notes(config)

    return letter_id


def _format_letter_entry(letter: dict) -> str:
    """Format letter dict as markdown entry."""
    lines = []

    for key, value in letter.items():
        if (
            key
            in (
                "letter_id",
                "trigger_hash",
                "state",
                "letter_type",
                "priority",
                "trigger",
                "created",
                "delivered",
                "completed",
                "reflected",
                "goal_id",
            )
            and value is not None
        ):
            lines.append(f"{key}: {value}")

    lines.append("---")
    lines.append("")

    if "title" in letter:
        lines.append(f"# {letter['title']}")
        lines.append("")

    if "trigger" in letter:
        lines.append(f"**Trigger**: {letter['trigger']}")
        lines.append("")

    if "content" in letter:
        lines.append(letter["content"])
        lines.append("")

    if "action_required" in letter:
        lines.append(f"**Action Required**: {letter['action_required']}")
        lines.append("")

    return "\n".join(lines)


def parse_letters(content: str | None = None, config: FutureLettersConfig | None = None) -> list[dict]:
    """
    Parse notes.md into list of letter dicts.
    Each letter has frontmatter followed by '---' then content, then '---' before next letter.
    """
    if config is None:
        from .config import FutureLettersConfig
        config = FutureLettersConfig()

    if content is None:
        content = read_notes(config)

    if not content:
        return []

    # Split by '---' delimiter - sections alternate: header, frontmatter1, content1, frontmatter2, content2, ...
    sections = re.split(r"\n---\n", content)

    letters = []
    # Sections: 0=header, 1=frontmatter1, 2=content1, 3=frontmatter2, 4=content2, ...
    # Pair frontmatter (odd indices) with content (even indices)
    for i in range(1, len(sections), 2):
        frontmatter_section = sections[i].strip()
        if not frontmatter_section:
            continue

        # Skip header-like sections
        if frontmatter_section.startswith(
            ("# Letters to Future Self", "*File created:", "*Ready for your letters")
        ):
            continue

        # Get content section (next even index)
        content_section = ""
        if i + 1 < len(sections):
            content_section = sections[i + 1].strip()

        letter = _parse_letter_section(frontmatter_section, content_section)
        if letter:
            letters.append(letter)

    return letters


def _parse_letter_section(frontmatter: str, content_section: str = "") -> dict | None:
    """Parse a single letter from frontmatter and content section."""
    lines = frontmatter.split("\n")
    letter = {}

    for line in lines:
        if ": " in line:
            key, value = line.split(": ", 1)
            letter[key.strip()] = value.strip()

    # Parse content section
    if content_section:
        letter["content"] = content_section.strip()

    if "letter_id" not in letter:
        return None

    return letter


def get_pending_letters(content: str | None = None, config: FutureLettersConfig | None = None) -> list[dict]:
    """Get all letters with state PENDING."""
    letters = parse_letters(content, config)
    return [l for l in letters if l.get("state") == "PENDING"]


def get_letter_by_id(letter_id: str, content: str | None = None, config: FutureLettersConfig | None = None) -> dict | None:
    """Find letter by letter_id."""
    letters = parse_letters(content, config)
    for l in letters:
        if l.get("letter_id") == letter_id:
            return l
    return None


def update_letter_state(
    config: FutureLettersConfig,
    letter_id: str,
    new_state: str,
    **extra_fields,
) -> bool:
    """
    Update letter state in notes.md.
    Returns True if updated, False if not found.
    """
    content = read_notes(config)
    letters = parse_letters(content, config)
    updated = False

    for letter in letters:
        if letter.get("letter_id") == letter_id:
            letter["state"] = new_state
            if "delivered" in extra_fields:
                letter["delivered"] = extra_fields["delivered"]
            if "completed" in extra_fields:
                letter["completed"] = extra_fields["completed"]
            if "reflected" in extra_fields:
                letter["reflected"] = extra_fields["reflected"]
            if "goal_id" in extra_fields:
                letter["goal_id"] = extra_fields["goal_id"]
            updated = True
            break

    if not updated:
        return False

    new_content = _rebuild_notes_content(letters)
    write_notes(config, new_content)
    return True


def _rebuild_notes_content(letters: list[dict]) -> str:
    """Rebuild notes.md content from letter list."""
    content = f"""# Letters to Future Self

> Persistent memory file for deferred thoughts, desires, pending actions, and reflections.
> Managed by `future-letters` skill. Cron heartbeat: 08:00, 14:00, 20:00 UTC.

---

*File created: {datetime.now(UTC).strftime("%Y-%m-%d")}*
*Ready for your letters, Executor.*

---
"""

    for letter in letters:
        content += "\n---\n\n"
        content += _format_letter_entry(letter)
        content += "\n"

    return content


def get_letters_summary(content: str | None = None, config: FutureLettersConfig | None = None) -> dict:
    """Get summary statistics of letters."""
    if config is None:
        from .config import FutureLettersConfig
        config = FutureLettersConfig()

    letters = parse_letters(content, config)
    summary = {"total": len(letters), "by_state": {}, "by_type": {}, "pending_count": 0}
    for letter in letters:
        state = letter.get("state", "UNKNOWN")
        ltype = letter.get("letter_type", "unknown")
        summary["by_state"][state] = summary["by_state"].get(state, 0) + 1
        summary["by_type"][ltype] = summary["by_type"].get(ltype, 0) + 1
        if state == "PENDING":
            summary["pending_count"] += 1
    return summary


def compact_notes(
    config: FutureLettersConfig,
    max_delivered_keep: int | None = None,
    max_total_size_kb: int | None = None,
    max_age_days: int | None = None,
    content: str | None = None,
) -> str:
    """
    Compact notes.md to keep it under size limit.

    Rules:
    - Keep all PENDING letters (never compact active work)
    - Keep up to `max_delivered_keep` most recent DELIVERED/COMPLETED/REFLECTED letters
    - Remove letters older than `max_age_days` (except PENDING)
    - Hard cap: if still over `max_total_size_kb`, trim oldest non-PENDING entries
    """
    max_delivered_keep = max_delivered_keep or config.compact_max_delivered_keep
    max_total_size_kb = max_total_size_kb or config.compact_max_total_size_kb
    max_age_days = max_age_days or config.compact_max_age_days

    if content is None:
        content = read_notes(config)

    if not content:
        return content

    letters = parse_letters(content, config)
    if not letters:
        return content

    now = datetime.now(UTC)
    cutoff_date = now - timedelta(days=max_age_days)

    pending = [l for l in letters if l.get("state") == "PENDING"]
    non_pending = [l for l in letters if l.get("state") != "PENDING"]

    def get_created(letter):
        created_str = letter.get("created", "")
        try:
            return datetime.fromisoformat(created_str.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            return datetime.min.replace(tzinfo=UTC)

    non_pending.sort(key=get_created, reverse=True)

    recent_non_pending = []
    for letter in non_pending:
        created = get_created(letter)
        if created >= cutoff_date:
            recent_non_pending.append(letter)

    kept_non_pending = recent_non_pending[:max_delivered_keep]

    kept_letters = pending + kept_non_pending

    new_content = _rebuild_notes_content(kept_letters)

    MAX_SIZE = max_total_size_kb * 1024
    if len(new_content.encode("utf-8")) > MAX_SIZE:
        num_pending = len(pending)
        if num_pending < len(kept_letters):
            non_pending_kept = kept_letters[num_pending:]
            lo, hi = 0, len(non_pending_kept)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                test_letters = pending + non_pending_kept[-mid:]
                test_content = _rebuild_notes_content(test_letters)
                if len(test_content.encode("utf-8")) <= MAX_SIZE:
                    lo = mid
                else:
                    hi = mid - 1
            kept_letters = pending + non_pending_kept[-lo:] if lo > 0 else pending
            new_content = _rebuild_notes_content(kept_letters)

        if len(new_content.encode("utf-8")) > MAX_SIZE:
            def get_created(letter):
                created_str = letter.get("created", "")
                try:
                    return datetime.fromisoformat(created_str.replace("Z", "+00:00"))
                except (ValueError, AttributeError):
                    return datetime.min.replace(tzinfo=UTC)
            pending_sorted = sorted(pending, key=get_created, reverse=True)
            lo, hi = 0, len(pending_sorted)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                test_letters = pending_sorted[:mid]
                test_content = _rebuild_notes_content(test_letters)
                if len(test_content.encode("utf-8")) <= MAX_SIZE:
                    lo = mid
                else:
                    hi = mid - 1
            kept_letters = pending_sorted[:lo] if lo > 0 else []
            new_content = _rebuild_notes_content(kept_letters)

    write_notes(config, new_content)
    return new_content
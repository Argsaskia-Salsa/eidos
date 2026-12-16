"""GAP1-P2-3: trigger_hash TTL / re-fire policy for the intrinsic desire engine.

Cross-cycle companion to the *cycle-local* dedup of ``desire.py``
(:meth:`IntrinsicDesireEngine._deduplicate`, GAP1-P2-1). That layer suppresses
duplicate ``trigger_hash`` values inside ONE generation cycle and is deliberately
untouched here. This module governs what happens *across* cycles and on the
``notes.md`` letter-write path, per ``config/thresholds.yaml`` section
``desire_dedup`` (single source of truth) and the design note delivered by
t_cc1e9975 (hybrid policy: re-fire primary, TTL as the bounding safety).

Policy semantics
----------------
1. **Generation is never suppressed cross-cycle.** ``generate_desires()`` output
   is unaffected: the register never filters desires (acceptance criterion 3).
2. **Suppression is bounded.** A duplicate ``notes.md`` letter is skipped only
   while a PENDING letter with the same ``trigger_hash`` exists *and* the re-fire
   threshold is unmet. Once the threshold is met the desire re-fires, so
   suppression can never outlive the configured window (criterion 1).
3. **Chronic gaps re-surface.** After ``re_fire_after_cycles`` consecutive cycles
   (or ``re_fire_after_hours`` wall-clock, which is restart-safe) the stale
   PENDING letter is closed as ``REFLECTED`` with a successor reference and a
   fresh PENDING letter flagged ``re_fired`` is written (criterion 2).
4. **Tracked state expires.** Every register entry older than ``ttl_cycles``
   cycles or ``ttl_hours`` hours is swept, bounding in-memory state.
5. **Restart persistence.** No JSON trigger store is recreated: the register is
   rebuilt from ``notes.md`` PENDING letters on first use and TTL is applied on
   reload (criterion 4).

Fail-open principle
-------------------
Whenever the letter store cannot be inspected (``future_letters`` missing,
``notes.md`` unreadable), the policy writes the letter unconditionally. A broken
or absent store can never silently swallow a desire.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from autonomy_core.desire import IntrinsicDesire

__all__ = [
    "DEFAULT_DEDUP_POLICY",
    "PRIORITY_LADDER",
    "REFIRE_FRONTMATTER_KEYS",
    "FutureLettersStore",
    "LetterStoreUnavailable",
    "LetterWriteDecision",
    "TriggerHashPolicy",
    "TriggerHashRegister",
    "TriggerRegisterEntry",
    "apply_dedup_letter_annotation",
    "escalate_priority",
    "load_dedup_policy",
]


# ---------------------------------------------------------------------------
# Configuration (defaults mirror config/thresholds.yaml :: desire_dedup)
# ---------------------------------------------------------------------------

DEFAULT_DEDUP_POLICY: dict[str, Any] = {
    "enabled": True,
    "re_fire_after_cycles": 3,
    "re_fire_after_hours": 0.0,
    "ttl_cycles": 100,
    "ttl_hours": 0.0,
    "suppress_duplicate_pending_letters": True,
    "re_fire_escalate_priority": True,
}

#: Letter priorities in ascending order; re-fire bumps one level.
PRIORITY_LADDER: tuple[str, ...] = ("LOW", "MEDIUM", "HIGH")

#: Frontmatter keys the re-fire path adds to a letter (GAP1-P2-3). They are
#: persisted by ``future_letters.notes._format_letter_entry`` so lineage
#: survives parse/compact round-trips.
REFIRE_FRONTMATTER_KEYS: tuple[str, ...] = (
    "re_fired",
    "re_fired_at",
    "re_fire_count",
)


class LetterStoreUnavailable(RuntimeError):
    """Raised when the future-letters letter store cannot be reached.

    The policy fails OPEN on this error: a desire whose letter-write path cannot
    be inspected is always written.
    """


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _coerce_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _coerce_float(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return default
    return default


def load_dedup_policy(config: Any = None) -> dict[str, Any]:
    """Resolve the ``desire_dedup`` policy from *config*, fail-soft.

    Reads ``config.desire_dedup`` (the single-source YAML section) when present
    and merges it over :data:`DEFAULT_DEDUP_POLICY`. Unknown/missing keys, wrong
    types and a config object without the accessor all degrade to the documented
    defaults instead of raising — the engine must never lose a desire cycle to a
    config problem.
    """
    resolved: dict[str, Any] = dict(DEFAULT_DEDUP_POLICY)
    raw: Any = {}
    if config is not None:
        accessor = getattr(config, "desire_dedup", None)
        if accessor is not None:
            try:
                raw = dict(accessor)
            except (TypeError, ValueError):
                raw = {}
    for key, default in DEFAULT_DEDUP_POLICY.items():
        if key not in raw or raw[key] is None:
            continue
        resolved[key] = raw[key]

    resolved["enabled"] = _coerce_bool(resolved["enabled"], True)
    resolved["suppress_duplicate_pending_letters"] = _coerce_bool(
        resolved["suppress_duplicate_pending_letters"], True
    )
    resolved["re_fire_escalate_priority"] = _coerce_bool(
        resolved["re_fire_escalate_priority"], True
    )
    resolved["re_fire_after_cycles"] = max(0, _coerce_int(resolved["re_fire_after_cycles"], 3))
    resolved["re_fire_after_hours"] = max(0.0, _coerce_float(resolved["re_fire_after_hours"], 0.0))
    resolved["ttl_cycles"] = max(0, _coerce_int(resolved["ttl_cycles"], 100))
    resolved["ttl_hours"] = max(0.0, _coerce_float(resolved["ttl_hours"], 0.0))
    return resolved


def escalate_priority(priority: Any) -> str:
    """Bump a letter priority one level (LOW -> MEDIUM -> HIGH).

    Unknown or empty values are returned unchanged (upper-cased) so an exotic
    priority is never silently rewritten.
    """
    if priority is None:
        return "LOW"
    key = str(priority).strip().upper()
    if key not in PRIORITY_LADDER:
        return key
    index = PRIORITY_LADDER.index(key)
    return PRIORITY_LADDER[min(index + 1, len(PRIORITY_LADDER) - 1)]


def _parse_timestamp(value: Any, fallback: datetime) -> datetime:
    """Parse a letter ``created`` value into an aware UTC datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return fallback
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return fallback


# ---------------------------------------------------------------------------
# Register (bounded cross-cycle state)
# ---------------------------------------------------------------------------


@dataclass
class TriggerRegisterEntry:
    """Per-``trigger_hash`` cross-cycle bookkeeping."""

    trigger_hash: str
    first_seen_at: datetime
    last_seen_at: datetime
    #: Cycles seen inside the *current* persistence window (reset on re-fire).
    seen_cycles: int = 1
    #: Register cycle counter value at the last touch (TTL reference point).
    last_seen_cycle: int = 0
    last_re_fire_at: datetime | None = None
    re_fire_count: int = 0

    def age_hours(self, now: datetime) -> float:
        """Wall-clock hours since the last touch (TTL staleness measure)."""
        return max(0.0, (now - self.last_seen_at).total_seconds() / 3600.0)

    def window_age_hours(self, now: datetime) -> float:
        """Wall-clock hours the *current* persistence window has been open.

        Measured from ``first_seen_at`` (or, after a restart rebuild, from the
        oldest PENDING letter's ``created`` stamp), NOT from ``last_seen_at``:
        the present cycle's ``touch()`` refreshes ``last_seen_at`` to *now*, so
        an age measured there would always be zero and a wall-clock re-fire
        threshold could never trigger. This is the restart-safe measure the
        ``re_fire_after_hours`` config key relies on.
        """
        return max(0.0, (now - self.first_seen_at).total_seconds() / 3600.0)

    def cycles_since_seen(self, current_cycle: int) -> int:
        return max(0, current_cycle - self.last_seen_cycle)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_hash": self.trigger_hash,
            "first_seen_at": self.first_seen_at.isoformat(),
            "last_seen_at": self.last_seen_at.isoformat(),
            "seen_cycles": self.seen_cycles,
            "last_seen_cycle": self.last_seen_cycle,
            "last_re_fire_at": (self.last_re_fire_at.isoformat() if self.last_re_fire_at else None),
            "re_fire_count": self.re_fire_count,
        }


class TriggerHashRegister:
    """Bounded registry of ``trigger_hash`` values seen across desire cycles.

    State only — the re-fire *threshold* lives on :class:`TriggerHashPolicy`,
    which owns the configuration. The register never filters desire output; it
    exists to bound memory (TTL) and to give the letter-write path a
    restart-safe view of how long a condition has persisted.
    """

    def __init__(
        self,
        *,
        ttl_cycles: int = 100,
        ttl_hours: float = 0.0,
        now_fn: Callable[[], datetime] | None = None,
        cycle: int = 0,
    ) -> None:
        self.ttl_cycles = max(0, int(ttl_cycles))
        self.ttl_hours = max(0.0, float(ttl_hours))
        self._now_fn: Callable[[], datetime] = now_fn or (lambda: datetime.now(UTC))
        self.cycle = int(cycle)
        self._entries: dict[str, TriggerRegisterEntry] = {}

    # --- clock -------------------------------------------------------------

    def now(self) -> datetime:
        return self._now_fn()

    # --- rebuild (restart persistence) -------------------------------------

    @classmethod
    def from_pending_letters(
        cls,
        letters: Iterable[dict],
        *,
        ttl_cycles: int = 100,
        ttl_hours: float = 0.0,
        now_fn: Callable[[], datetime] | None = None,
        cycle: int = 0,
        now: datetime | None = None,
    ) -> TriggerHashRegister:
        """Rebuild the register from parsed ``notes.md`` PENDING letters.

        ``notes.md`` is the only durable source (no JSON trigger store is
        recreated): letters are grouped by ``trigger_hash``, ``first_seen_at``
        is the oldest ``created`` stamp and ``last_seen_at`` the newest. The
        cycle window restarts (``seen_cycles`` derived from the number of
        coexisting letters), so cycle-based thresholds are restart-relative
        while hour-based thresholds stay exact via the persisted stamps.
        TTL is applied on reload: entries outside the window are dropped.
        """
        register = cls(
            ttl_cycles=ttl_cycles,
            ttl_hours=ttl_hours,
            now_fn=now_fn,
            cycle=cycle,
        )
        reference_now = now or register.now()
        groups: dict[str, list[dict]] = {}
        for letter in letters or []:
            if not isinstance(letter, dict):
                continue
            trigger_hash = letter.get("trigger_hash")
            if not trigger_hash:
                continue
            groups.setdefault(str(trigger_hash), []).append(letter)

        for trigger_hash, group in groups.items():
            stamps = [_parse_timestamp(item.get("created"), reference_now) for item in group]
            counts: list[int] = []
            for item in group:
                try:
                    counts.append(int(str(item.get("re_fire_count"))))
                except (TypeError, ValueError):
                    continue
            register._entries[trigger_hash] = TriggerRegisterEntry(
                trigger_hash=trigger_hash,
                first_seen_at=min(stamps),
                last_seen_at=max(stamps),
                seen_cycles=max(0, len(group) - 1),
                last_seen_cycle=cycle,
                re_fire_count=max(counts) if counts else 0,
            )
        register.sweep_ttl(now=reference_now)
        return register

    # --- mutation ----------------------------------------------------------

    def begin_cycle(self) -> int:
        """Advance the register's cycle counter (one desire cycle)."""
        self.cycle += 1
        return self.cycle

    def touch(self, trigger_hash: str, now: datetime | None = None) -> TriggerRegisterEntry:
        """Record one appearance of *trigger_hash* in the current cycle."""
        if not trigger_hash:
            raise ValueError("trigger_hash must be non-empty")
        stamp = now or self.now()
        entry = self._entries.get(trigger_hash)
        if entry is None:
            entry = TriggerRegisterEntry(
                trigger_hash=trigger_hash,
                first_seen_at=stamp,
                last_seen_at=stamp,
                seen_cycles=1,
                last_seen_cycle=self.cycle,
            )
            self._entries[trigger_hash] = entry
        else:
            entry.seen_cycles += 1
            entry.last_seen_at = stamp
            entry.last_seen_cycle = self.cycle
        return entry

    def reset_window(
        self, trigger_hash: str, now: datetime | None = None
    ) -> TriggerRegisterEntry | None:
        """Close the persistence window after a re-fire.

        ``first_seen_at``/``last_seen_at`` move to *now* and ``seen_cycles``
        restarts at 0 (the next touch makes it 1), so the re-fire cadence equals
        ``re_fire_after_cycles`` exactly. ``re_fire_count`` is incremented and
        ``last_re_fire_at`` stamped for observability.
        """
        entry = self._entries.get(trigger_hash)
        if entry is None:
            return None
        stamp = now or self.now()
        entry.first_seen_at = stamp
        entry.last_seen_at = stamp
        entry.seen_cycles = 0
        entry.last_seen_cycle = self.cycle
        entry.last_re_fire_at = stamp
        entry.re_fire_count += 1
        return entry

    def sweep_ttl(self, now: datetime | None = None) -> list[str]:
        """Drop expired entries; return the dropped hashes.

        An entry expires when it has not been seen for more than ``ttl_cycles``
        cycles (when ``ttl_cycles > 0``) **or** more than ``ttl_hours`` hours
        (when ``ttl_hours > 0``). Zero disables that axis.
        """
        stamp = now or self.now()
        dropped: list[str] = []
        for trigger_hash, entry in list(self._entries.items()):
            if self.is_expired(entry, stamp):
                del self._entries[trigger_hash]
                dropped.append(trigger_hash)
        return dropped

    def is_expired(self, entry: TriggerRegisterEntry, now: datetime | None = None) -> bool:
        """True when *entry* is outside the configured TTL window."""
        stamp = now or self.now()
        if self.ttl_cycles > 0 and entry.cycles_since_seen(self.cycle) > self.ttl_cycles:
            return True
        if self.ttl_hours > 0 and entry.age_hours(stamp) > self.ttl_hours:
            return True
        return False

    # --- read-only ---------------------------------------------------------

    def get(self, trigger_hash: str) -> TriggerRegisterEntry | None:
        return self._entries.get(trigger_hash)

    def __contains__(self, trigger_hash: object) -> bool:
        return trigger_hash in self._entries

    def __len__(self) -> int:
        return len(self._entries)

    def keys(self) -> list[str]:
        return list(self._entries)

    def items(self) -> list[tuple[str, TriggerRegisterEntry]]:
        return list(self._entries.items())

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """Serialisable view of every tracked entry (observability)."""
        return {h: entry.to_dict() for h, entry in self._entries.items()}


# ---------------------------------------------------------------------------
# Letter store adapter
# ---------------------------------------------------------------------------


class FutureLettersStore:
    """Default letter-store adapter backed by ``future_letters.notes``.

    Imports are lazy (the package is optional) and every failure is translated
    into :class:`LetterStoreUnavailable` so the policy can fail open.
    """

    def _config(self) -> Any:
        from future_letters.config import FutureLettersConfig

        return FutureLettersConfig()

    def pending_letters(self) -> list[dict]:
        """All PENDING letters currently in ``notes.md``."""
        try:
            from future_letters.notes import get_pending_letters
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise LetterStoreUnavailable("future_letters is not installed") from exc
        try:
            return list(get_pending_letters(config=self._config()))
        except LetterStoreUnavailable:
            raise
        except Exception as exc:  # fail open on any store error
            raise LetterStoreUnavailable(f"notes.md unreadable: {exc}") from exc

    def append(self, letter: dict) -> str | None:
        """Append a letter; returns its ``letter_id`` (or None)."""
        try:
            from future_letters.notes import append_letter
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise LetterStoreUnavailable("future_letters is not installed") from exc
        try:
            return append_letter(self._config(), letter)
        except LetterStoreUnavailable:
            raise
        except Exception as exc:  # fail open on any store error
            raise LetterStoreUnavailable(f"notes.md unwritable: {exc}") from exc

    def mark_reflected(self, letter_id: str, successor_ref: str) -> bool:
        """Close a stale PENDING letter as REFLECTED with a successor reference."""
        try:
            from future_letters.notes import update_letter_state
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise LetterStoreUnavailable("future_letters is not installed") from exc
        try:
            return bool(
                update_letter_state(self._config(), letter_id, "REFLECTED", reflected=successor_ref)
            )
        except LetterStoreUnavailable:
            raise
        except Exception as exc:  # fail open on any store error
            raise LetterStoreUnavailable(f"notes.md state update failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


@dataclass
class LetterWriteDecision:
    """Outcome of the letter-write gate for one desire."""

    write: bool
    re_fired: bool = False
    suppressed: bool = False
    reason: str = ""
    #: PENDING letters closed by this decision (re-fire successors).
    closed_letter_ids: list[str] = field(default_factory=list)
    successor_letter_id: str | None = None
    re_fire_count: int = 0


class TriggerHashPolicy:
    """Gates the ``notes.md`` letter-write path on the TTL / re-fire policy.

    The engine calls :meth:`begin_cycle` once per generation cycle (register
    touch + TTL sweep), then for every surviving desire:
    :meth:`evaluate` -> :meth:`prepare_re_fire` -> write letter ->
    :meth:`close_superseded_letters`. Desire *output* is never filtered.
    """

    def __init__(
        self,
        policy: dict[str, Any] | None = None,
        *,
        store: Any | None = None,
        register: TriggerHashRegister | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.policy: dict[str, Any] = {**DEFAULT_DEDUP_POLICY, **(policy or {})}
        self._store: Any = store if store is not None else FutureLettersStore()
        self._now_fn: Callable[[], datetime] = now_fn or (lambda: datetime.now(UTC))
        self.register = register or TriggerHashRegister(
            ttl_cycles=int(self.policy["ttl_cycles"]),
            ttl_hours=float(self.policy["ttl_hours"]),
            now_fn=self._now_fn,
        )
        self._pending_cache: list[dict] | None = None
        self._store_available = True
        self._stats: dict[str, Any] = {
            "cycles": 0,
            "written": 0,
            "suppressed": 0,
            "re_fired": 0,
            "last_ttl_dropped": [],
        }
        if register is None:
            # Restart persistence: rebuild from notes.md once, at first use.
            self._rebuild_register()

    # --- basics ------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return bool(self.policy["enabled"])

    def now(self) -> datetime:
        return self._now_fn()

    def _rebuild_register(self) -> None:
        """Rebuild the register from PENDING letters (restart persistence)."""
        try:
            letters = self._store.pending_letters()
        except LetterStoreUnavailable:
            self._store_available = False
            return
        except Exception:  # a broken store must not break a cycle
            self._store_available = False
            return
        self.register = TriggerHashRegister.from_pending_letters(
            letters,
            ttl_cycles=int(self.policy["ttl_cycles"]),
            ttl_hours=float(self.policy["ttl_hours"]),
            now_fn=self._now_fn,
        )

    # --- cycle -------------------------------------------------------------

    def begin_cycle(self, desires: Iterable[Any] = ()) -> list[str]:
        """Advance one cycle: touch every surviving ``trigger_hash``, sweep TTL.

        Returns the hashes dropped by the TTL sweep. Never filters *desires*.
        """
        self._stats["cycles"] += 1
        self._pending_cache = None  # re-read the letter store once per cycle
        if not self.enabled:
            return []
        self.register.begin_cycle()
        for desire in desires:
            trigger_hash = getattr(desire, "trigger_hash", "") or ""
            if trigger_hash:
                self.register.touch(trigger_hash)
        dropped = self.register.sweep_ttl()
        self._stats["last_ttl_dropped"] = list(dropped)
        return dropped

    def pending_letters(self) -> list[dict]:
        """PENDING letters for the current cycle (cached, fail-open)."""
        if self._pending_cache is None:
            try:
                self._pending_cache = list(self._store.pending_letters())
                self._store_available = True
            except LetterStoreUnavailable:
                self._pending_cache = []
                self._store_available = False
        return self._pending_cache

    # --- the gate ----------------------------------------------------------

    def evaluate(self, desire: IntrinsicDesire) -> LetterWriteDecision:
        """Decide whether (and how) to write *desire*'s letter. Read-only.

        ``IntrinsicDesire`` is only touched through ``trigger_hash``/``id``; no
        mutation happens here so callers can log or test the decision safely.
        """
        trigger_hash = getattr(desire, "trigger_hash", "") or ""
        successor_id = getattr(desire, "id", None)
        if not self.enabled:
            return LetterWriteDecision(write=True, reason="policy disabled")
        if not trigger_hash:
            return LetterWriteDecision(write=True, reason="no trigger_hash to track")

        pending = [
            letter
            for letter in self.pending_letters()
            if letter.get("trigger_hash") == trigger_hash
        ]
        if not self._store_available:
            return LetterWriteDecision(write=True, reason="letter store unavailable")
        if not pending:
            return LetterWriteDecision(write=True, reason="no pending letter for this trigger_hash")
        if not bool(self.policy["suppress_duplicate_pending_letters"]):
            return LetterWriteDecision(
                write=True, reason="duplicate pending-letter suppression disabled"
            )

        closed_ids = [str(letter.get("letter_id")) for letter in pending if letter.get("letter_id")]
        entry = self.register.get(trigger_hash)
        if entry is None:
            # Tracked state expired (TTL) or was never rebuilt while a PENDING
            # letter lingers: re-surface instead of suppressing forever. This is
            # what bounds suppression to the configured window (criterion 1).
            return LetterWriteDecision(
                write=True,
                re_fired=True,
                reason="register entry expired; stale pending letter re-surfaced",
                closed_letter_ids=closed_ids,
                successor_letter_id=successor_id,
                re_fire_count=1,
            )

        stamp = self.now()
        after_cycles = int(self.policy["re_fire_after_cycles"])
        after_hours = float(self.policy["re_fire_after_hours"])
        cycles_met = after_cycles > 0 and entry.seen_cycles >= after_cycles
        # Wall-clock axis measures the OPEN WINDOW (first_seen_at), not staleness:
        # see TriggerRegisterEntry.window_age_hours().
        window_age = entry.window_age_hours(stamp)
        hours_met = after_hours > 0 and window_age >= after_hours
        if not (cycles_met or hours_met):
            return LetterWriteDecision(
                write=False,
                suppressed=True,
                reason=(
                    "pending letter exists and re-fire threshold unmet "
                    f"(seen_cycles={entry.seen_cycles}, "
                    f"window_age_hours={window_age:.2f})"
                ),
                closed_letter_ids=closed_ids,
                successor_letter_id=successor_id,
            )
        return LetterWriteDecision(
            write=True,
            re_fired=True,
            reason="re-fire threshold met; chronic condition re-surfaces",
            closed_letter_ids=closed_ids,
            successor_letter_id=successor_id,
            re_fire_count=entry.re_fire_count + 1,
        )

    def prepare_re_fire(self, desire: IntrinsicDesire, decision: LetterWriteDecision) -> None:
        """Commit a re-fire: stamp transient metadata and reset the window.

        ``IntrinsicDesire`` is a frozen data model: the flags are set as instance
        attributes outside ``dataclasses.fields()``, so ``to_dict()``/``asdict()``
        stay clean and the model itself is untouched.

        The register window is reset here — *before* the letter write — so a
        downstream failure can never turn a chronic condition into a per-cycle
        letter flood. ``re_fire_after_cycles`` then controls the exact cadence:
        with the default 3, a condition writes on cycle 1, is suppressed on
        cycle 2 and re-fires on cycle 3 (and every 3rd cycle thereafter).
        """
        if not decision.re_fired:
            return
        trigger_hash = getattr(desire, "trigger_hash", "") or ""
        if trigger_hash:
            self.register.reset_window(trigger_hash)
        desire.re_fired = True
        desire.re_fire_count = decision.re_fire_count
        desire.re_fired_at = self.now().isoformat()
        desire.re_fired_supersedes = list(decision.closed_letter_ids)
        desire.re_fire_escalate_priority = bool(self.policy["re_fire_escalate_priority"])

    def close_superseded_letters(
        self, desire: IntrinsicDesire, decision: LetterWriteDecision
    ) -> list[str]:
        """Close stale PENDING letters AFTER the successor letter is written.

        Order matters: the successor must exist before its predecessors are
        marked ``REFLECTED``, otherwise a write failure would leave the condition
        with no letter at all. Returns the closed letter ids.
        """
        if not decision.re_fired or not decision.closed_letter_ids:
            return []
        successor = decision.successor_letter_id or getattr(desire, "id", None)
        reference = f"re-fired as {successor} at {self.now().isoformat()}"
        closed: list[str] = []
        for letter_id in decision.closed_letter_ids:
            try:
                if self._store.mark_reflected(letter_id, reference):
                    closed.append(letter_id)
            except LetterStoreUnavailable:
                break
            except Exception:  # never let cleanup break the cycle
                break
        return closed

    def record(self, decision: LetterWriteDecision) -> None:
        """Bookkeeping for :meth:`stats_snapshot`."""
        if decision.write:
            self._stats["written"] += 1
            if decision.re_fired:
                self._stats["re_fired"] += 1
        elif decision.suppressed:
            self._stats["suppressed"] += 1

    def stats_snapshot(self) -> dict[str, Any]:
        """Observability snapshot (register entries included)."""
        snapshot: dict[str, Any] = {
            "enabled": self.enabled,
            "cycles": self._stats["cycles"],
            "letters_written": self._stats["written"],
            "letters_suppressed": self._stats["suppressed"],
            "letters_re_fired": self._stats["re_fired"],
            "last_ttl_dropped": list(self._stats["last_ttl_dropped"]),
            "tracked_hashes": len(self.register),
            "register_cycle": self.register.cycle,
            "entries": self.register.snapshot(),
        }
        return snapshot


# ---------------------------------------------------------------------------
# Letter annotation
# ---------------------------------------------------------------------------


def apply_dedup_letter_annotation(
    letter: dict[str, Any], desire: IntrinsicDesire
) -> dict[str, Any]:
    """Add re-fire provenance to a letter dict; no-op for ordinary desires.

    Reads the transient flags stamped by :meth:`TriggerHashPolicy.prepare_re_fire`
    and mutates *letter* in place (also returned for convenience):

    * frontmatter ``re_fired`` / ``re_fired_at`` / ``re_fire_count`` (persisted
      by ``_format_letter_entry``),
    * priority bumped one level when ``re_fire_escalate_priority`` is set,
    * title suffix ``(re-fired #N)`` and body provenance lines for human readers.
    """
    try:
        count = int(getattr(desire, "re_fire_count", 0) or 0)
    except (TypeError, ValueError):
        count = 0
    if count <= 0:
        return letter

    if bool(getattr(desire, "re_fire_escalate_priority", False)):
        letter["priority"] = escalate_priority(letter.get("priority"))

    re_fired_at = getattr(desire, "re_fired_at", None) or datetime.now(UTC).isoformat()
    letter["re_fired"] = True
    letter["re_fired_at"] = re_fired_at
    letter["re_fire_count"] = count

    title = letter.get("title")
    if title:
        letter["title"] = f"{title} (re-fired #{count})"

    supersedes = [str(item) for item in (getattr(desire, "re_fired_supersedes", []) or [])]
    provenance = [
        f"**Re-fire**: #{count} - this condition persisted past the configured "
        "window and is re-surfaced.",
        f"**Re-fired At**: {re_fired_at}",
    ]
    if supersedes:
        provenance.append(f"**Supersedes**: {', '.join(supersedes)}")
    body = str(letter.get("content") or "").rstrip()
    letter["content"] = f"{body}\n\n" + "\n".join(provenance) if body else "\n".join(provenance)
    return letter

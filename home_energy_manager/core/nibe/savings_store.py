"""Persistent daily Nibe savings/advisor history (Fas 9, 2026-12-07).

WHY THIS EXISTS: core/nibe/savings.py's two estimates (reduction + boost-
shift-value) are only ever computable from Home Assistant's own recorder
history, which keeps ~10 days (see core/nibe/history.py's own docstring and
dhw_draw_pattern.py's module docstring for the same limitation already
solved once for the DHW draw-pattern learner). A savings/advisor "trend"
view (week/month totals, best-weekday tips) needs longer than that, so this
store accumulates one totals-only record per calendar day, going FORWARD
from whenever this feature first ships — same "don't try to reconstruct the
past, just start accumulating now" stance dhw_draw_pattern_store.py already
took, not an attempt to backfill days before this existed.

Deliberately NOT one-file-per-day-forever like core/bess/daily_view_store.py
(whose job is a permanent historical log) — this is a lighter, totals-only
record (eight floats/ints, not a full DailyView), and still uses one file
per day for the same reason daily_view_store.py does: today's file is a
live write-through cache, overwritten every time backend/app.py's hourly
rollover recomputes "today so far" (see _poll_nibe), so it keeps
self-correcting through the day and the LAST write before midnight stands
as that day's final record once a new day's file starts superseding it.

Pure I/O shell, same shape as dhw_draw_pattern_store.py: never raises, logs
a warning and degrades (missing file -> None / not included; corrupt file
-> skipped) rather than taking down the poll loop over a storage hiccup.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

PERSIST_DIR = Path("/data/nibe_savings")


@dataclass(frozen=True)
class DailyNibeSavingsRecord:
    """One calendar day's totals-only snapshot of both core/nibe/savings.py
    estimates, as computed "so far" the last time the hourly rollover ran
    that day (see module docstring — this is a running total, not
    necessarily the exact midnight-to-midnight figure for the day it's still
    in progress on).
    """

    date: str  # ISO date (YYYY-MM-DD), local calendar day
    total_savings_kr: float
    total_avoided_kwh: float
    active_hours: int
    total_shifted_value_kr: float
    total_shifted_kwh: float
    boost_active_hours: int
    heat_loss_coefficient_kw_per_c: float
    assumed_cop: float


class NibeSavingsStore:
    """Persists one DailyNibeSavingsRecord per day as an individual JSON
    file, same per-file convention as core/nibe/dhw_draw_pattern_store.py
    and core/bess/daily_view_store.py."""

    def __init__(self, persist_dir: Path = PERSIST_DIR):
        self._persist_dir = persist_dir

    def save_day(self, record: DailyNibeSavingsRecord) -> None:
        """Persist the given day's record, overwriting any existing file for
        that date. Never raises — a storage failure here must not take down
        the poll loop that called it."""
        try:
            self._persist_dir.mkdir(parents=True, exist_ok=True)
            path = self._persist_dir / f"{record.date}.json"
            with open(path, "w") as f:
                json.dump(asdict(record), f)
        except OSError as e:
            logger.warning(
                "Failed to persist Nibe savings record for %s: %s", record.date, e
            )

    def load_day(self, iso_date: str) -> DailyNibeSavingsRecord | None:
        """Load one day's persisted record, or None if missing/corrupt."""
        path = self._persist_dir / f"{iso_date}.json"
        if not path.exists():
            return None
        try:
            with open(path) as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Could not load Nibe savings record %s: %s", path, e)
            return None
        try:
            return DailyNibeSavingsRecord(**data)
        except TypeError as e:
            logger.warning("Could not parse Nibe savings record %s: %s", path, e)
            return None

    def load_recent(self, days: int) -> list[DailyNibeSavingsRecord]:
        """Return up to `days` most recently dated saved records, ascending
        by date (oldest first) — the shape the trend chart and the advisor
        tips both want. A corrupt individual file is skipped (logged by
        load_day), not treated as an error for the whole call."""
        if not self._persist_dir.exists():
            return []
        dates = sorted(p.stem for p in self._persist_dir.glob("*.json"))
        records: list[DailyNibeSavingsRecord] = []
        for iso_date in dates[-days:]:
            record = self.load_day(iso_date)
            if record is not None:
                records.append(record)
        return records

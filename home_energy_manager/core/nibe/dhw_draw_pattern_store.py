"""Persistence for core.nibe.dhw_draw_pattern's learned grid (Fas 8,
2026-12-07).

A single small JSON file, not one-per-day like core/bess/
daily_view_store.py — the whole grid is at most 7*24=168 cells, and it is
the CURRENT state (the running tallies), not a historical log of
individual days, so one file that gets overwritten on every save is the
right shape here. Mirrors that module's own try/except-and-log-a-warning
approach to I/O failures: a lost/corrupt grid is never fatal to the add-on
(core.nibe.dhw_draw_pattern.empty_grid() is always a safe fallback — it
just means predictions restart from "not enough evidence yet").
"""

import json
import logging
from pathlib import Path

from .dhw_draw_pattern import DrawCell, DrawPatternGrid, empty_grid

logger = logging.getLogger(__name__)

PERSIST_PATH = Path("/data/dhw_draw_pattern.json")


class DhwDrawPatternStore:
    """Loads/saves the one DrawPatternGrid this add-on maintains."""

    def __init__(self, persist_path: Path = PERSIST_PATH):
        self._persist_path = persist_path

    def load(self) -> DrawPatternGrid:
        """Load the persisted grid, or an empty one if none exists yet or
        it could not be read/parsed — never raises."""
        if not self._persist_path.exists():
            return empty_grid()
        try:
            with open(self._persist_path) as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(
                "Could not load DHW draw-pattern grid from %s: %s — "
                "starting fresh",
                self._persist_path,
                e,
            )
            return empty_grid()

        cells_raw = data.get("cells", {}) if isinstance(data, dict) else {}
        cells: dict[str, DrawCell] = {}
        for key, cell_raw in cells_raw.items():
            try:
                cells[key] = DrawCell(
                    observations=int(cell_raw["observations"]),
                    draws=int(cell_raw["draws"]),
                )
            except (KeyError, TypeError, ValueError) as e:
                logger.warning(
                    "Skipping unparseable DHW draw-pattern cell %r=%r: %s",
                    key,
                    cell_raw,
                    e,
                )
        return DrawPatternGrid(cells=cells)

    def save(self, grid: DrawPatternGrid) -> None:
        """Persist the given grid, overwriting any existing file. Failures
        are logged, not raised — a failed save just means the next
        restart relearns from wherever the last successful save left off,
        same tradeoff daily_view_store.py's own save_day() makes."""
        try:
            self._persist_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "cells": {
                    key: {"observations": cell.observations, "draws": cell.draws}
                    for key, cell in grid.cells.items()
                }
            }
            with open(self._persist_path, "w") as f:
                json.dump(payload, f)
        except OSError as e:
            logger.warning(
                "Failed to persist DHW draw-pattern grid to %s: %s",
                self._persist_path,
                e,
            )

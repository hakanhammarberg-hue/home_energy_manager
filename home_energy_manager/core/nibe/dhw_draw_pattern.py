"""core.nibe.dhw_draw_pattern — learns which weekday/hour cells typically
see a hot-water draw (Fas 8, 2026-12-07), feeding the ELEVENTH LEVER in
core/nibe/decision.py (decide_dhw_predictive_preheat).

Motivation: ported from a competitive scan of fpow1/nibepilot (see
Håkan's own comparison request, 2026-12-05) — its "VV-AI" feature learns
a 168-hour (7-day x 24-hour) draw profile and pre-heats hot water toward
the cheapest remaining price window before a predicted draw, rather than
reacting to today's price percentile alone the way
decide_dhw_price_control() already does. That reactive-only behaviour is
a real, identified gap: on a day where the whole price curve is flat or
uniformly expensive, decide_dhw_price_control()'s percentile thresholds
may never trip, even though there is still a locally cheaper hour right
before the household's actual morning shower. This module exists to
notice that pattern and act on it, without needing a single global
"cheap" threshold to fire.

WHY A SEPARATE PERSISTENT STORE, NOT HOME ASSISTANT'S OWN RECORDER
    core/nibe/history.py's own docstring notes HA's default recorder only
    keeps ~10 days for these entities. A weekday x hour draw grid needs
    several WEEKS of the same weekday to build any confidence at all (a
    10-day window gives at most one or two samples of "last Tuesday" —
    nowhere near enough to trust). So this module accumulates its own
    small, durable grid (one JSON file, see dhw_draw_pattern_store.py)
    that survives well past HA's own retention window and well past an
    add-on restart, growing by exactly one observation per weekday/hour
    cell per real hour that passes — slow by design, since a draw pattern
    IS a slow-moving thing (a household's shower schedule doesn't change
    week to week).

DESIGN
    Two pure functions, same shape as every other *_decision/*_pattern
    module in this app (core/bess/battery_override.py, core/nibe/
    decision.py): update_draw_pattern() is the only place that mutates
    the grid (called once per real hour boundary from backend/app.py's
    _poll_nibe), and predict_next_draw_hour() is read-only, safe to call
    every cycle. Both operate on a frozen DrawPatternGrid so the actual
    JSON (de)serialization (dhw_draw_pattern_store.py) stays a thin,
    separately-testable I/O shell around this pure core, mirroring
    core/bess/daily_view_store.py's own split.

    A cell decays (halves both counters) once it reaches
    DEFAULT_MAX_OBSERVATIONS_PER_CELL rather than accumulating forever
    with equal weight — a household's routine six months ago shouldn't
    outvote its routine this month. Burden of proof throughout, same
    convention as every other gate in this app: a cell with too few
    observations, or a weekday/hour with no qualifying historical draw
    frequency, is "no prediction", never a guess.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

# A tank-temperature drop of at least this many °C within one hour counts
# as "a draw happened this hour" — well above ordinary sensor noise/
# standby-loss drift (observed to be well under 1°C/hour on Håkan's F750),
# comfortably below a real shower/bath's draw (several °C is typical).
DEFAULT_MIN_DRAW_DROP_C = 3.0

# Memory depth per weekday/hour cell, in observations (~weeks, since one
# observation is recorded per real hour that passes for that cell — i.e.
# once a week per cell). 8 is roughly two months: long enough to smooth
# over one-off disruptions (a guest, a day away), short enough to adapt
# to an actual routine change within a season.
DEFAULT_MAX_OBSERVATIONS_PER_CELL = 8

# Never predict from a cell seen fewer than this many times — three
# separate weeks agreeing is the minimum this module considers real
# evidence of a routine rather than coincidence.
DEFAULT_MIN_OBSERVATIONS = 3

# Of the observations a cell does have, at least this fraction must have
# shown a qualifying draw before this module will act on it.
DEFAULT_MIN_DRAW_FRACTION = 0.6


@dataclass(frozen=True)
class DrawCell:
    """One weekday/hour cell's running tally. Immutable — every update
    produces a new cell via update_draw_pattern(), never mutates in place."""

    observations: int = 0
    draws: int = 0


@dataclass(frozen=True)
class DrawPatternGrid:
    """The full learned grid, keyed "{weekday}-{hour}" (weekday: Monday=0
    .. Sunday=6, hour: 0..23 local time) -> DrawCell. A plain dict rather
    than a 7x24 nested structure so an empty/partial grid (the common
    case for months after first enabling this feature) serializes to a
    tiny JSON file with only the cells actually observed so far."""

    cells: dict[str, DrawCell]


def empty_grid() -> DrawPatternGrid:
    """A fresh grid with no observations yet — the correct starting state
    for a brand-new install or the first tick after this feature is
    turned on, same "starts empty, never pretends to know a pattern it
    hasn't observed" shape as every ephemeral runtime-state field
    elsewhere in this app."""
    return DrawPatternGrid(cells={})


def _cell_key(weekday: int, hour: int) -> str:
    return f"{weekday}-{hour}"


def update_draw_pattern(
    grid: DrawPatternGrid,
    *,
    weekday: int,
    hour: int,
    draw_detected: bool,
    max_observations_per_cell: int = DEFAULT_MAX_OBSERVATIONS_PER_CELL,
) -> DrawPatternGrid:
    """Record one real-hour observation for (weekday, hour) and return the
    updated grid. Call this exactly once per real hour boundary that
    passes for the current weekday/hour — calling it more than once for
    the same hour would double-count that hour's evidence; the caller
    (backend/app.py's _poll_nibe) is responsible for tracking which hour
    was last processed, the same "caller tracks the clock, pure function
    just decides" split used throughout this app.
    """
    key = _cell_key(weekday, hour)
    existing = grid.cells.get(key, DrawCell())
    observations = existing.observations
    draws = existing.draws

    if observations >= max_observations_per_cell:
        # Decay toward recent evidence rather than growing unboundedly —
        # see module docstring.
        observations //= 2
        draws //= 2

    observations += 1
    if draw_detected:
        draws += 1

    new_cells = dict(grid.cells)
    new_cells[key] = DrawCell(observations=observations, draws=draws)
    return replace(grid, cells=new_cells)


@dataclass(frozen=True)
class DrawPrediction:
    """The outcome of predict_next_draw_hour() for one call — pure data,
    same convention as every other *Decision dataclass in this app."""

    predicted: bool
    hour: int | None  # local hour-of-day (0..23), always >= the queried start_hour
    confidence: float  # draws / observations for the matched cell, 0.0 if not predicted
    reason: str


def predict_next_draw_hour(
    grid: DrawPatternGrid,
    *,
    weekday: int,
    start_hour: int,
    min_observations: int = DEFAULT_MIN_OBSERVATIONS,
    min_draw_fraction: float = DEFAULT_MIN_DRAW_FRACTION,
) -> DrawPrediction:
    """Read-only: scan forward from start_hour (inclusive) through 23 for
    this weekday, and return the earliest hour with enough observations
    and a high enough draw frequency to trust. Deliberately does not wrap
    into tomorrow — a prediction is only ever made for later *today*; if
    the household's only reliable draw hour today has already passed, that
    is treated the same as "no prediction" rather than guessing forward a
    full day, keeping this strictly a same-day pre-heat helper (see
    decide_dhw_predictive_preheat's DEFAULT_PREHEAT_WINDOW_HOURS, which
    would make a next-day prediction meaningless here anyway).

    Burden of proof: a cell below min_observations is skipped entirely
    (not proof of "no draw", just "not enough evidence yet") rather than
    averaged in or treated as a soft no — same convention as every other
    gate in this app.
    """
    for hour in range(start_hour, 24):
        cell = grid.cells.get(_cell_key(weekday, hour))
        if cell is None or cell.observations < min_observations:
            continue
        fraction = cell.draws / cell.observations
        if fraction >= min_draw_fraction:
            return DrawPrediction(
                predicted=True,
                hour=hour,
                confidence=fraction,
                reason=(
                    f"weekday {weekday} hour {hour}: draw seen in "
                    f"{cell.draws}/{cell.observations} observations "
                    f"({fraction:.0%}) — meets the "
                    f"{min_draw_fraction:.0%} threshold"
                ),
            )
    return DrawPrediction(
        predicted=False,
        hour=None,
        confidence=0.0,
        reason=(
            "no hour later today has enough observations "
            f"(>= {min_observations}) with a high enough draw frequency "
            f"(>= {min_draw_fraction:.0%}) — either too little history yet, "
            "or this household has no reliable draw time for the "
            "remainder of today"
        ),
    )

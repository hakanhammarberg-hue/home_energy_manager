"""Unit tests for core.nibe.dhw_draw_pattern — pure functions, no HA, no
mocking needed. Same convention as core/nibe/tests/test_decision.py.

Run with `pytest` from the repo root.
"""

from core.nibe.dhw_draw_pattern import (
    DEFAULT_MAX_OBSERVATIONS_PER_CELL,
    DEFAULT_MIN_DRAW_FRACTION,
    DEFAULT_MIN_OBSERVATIONS,
    DrawCell,
    DrawPatternGrid,
    empty_grid,
    predict_next_draw_hour,
    update_draw_pattern,
)

MONDAY = 0
TUESDAY = 1


def _grid_with(**cells: DrawCell) -> DrawPatternGrid:
    return DrawPatternGrid(cells=dict(cells))


# ---------------------------------------------------------------------------
# update_draw_pattern
# ---------------------------------------------------------------------------


def test_empty_grid_has_no_cells():
    assert empty_grid().cells == {}


def test_first_observation_creates_a_cell():
    grid = update_draw_pattern(
        empty_grid(), weekday=MONDAY, hour=7, draw_detected=True
    )
    cell = grid.cells["0-7"]
    assert cell.observations == 1
    assert cell.draws == 1


def test_no_draw_increments_observations_only():
    grid = update_draw_pattern(
        empty_grid(), weekday=MONDAY, hour=7, draw_detected=False
    )
    cell = grid.cells["0-7"]
    assert cell.observations == 1
    assert cell.draws == 0


def test_repeated_updates_accumulate():
    grid = empty_grid()
    for draw in (True, True, False, True):
        grid = update_draw_pattern(grid, weekday=MONDAY, hour=7, draw_detected=draw)
    cell = grid.cells["0-7"]
    assert cell.observations == 4
    assert cell.draws == 3


def test_different_weekday_hour_cells_are_independent():
    grid = update_draw_pattern(
        empty_grid(), weekday=MONDAY, hour=7, draw_detected=True
    )
    grid = update_draw_pattern(grid, weekday=TUESDAY, hour=7, draw_detected=False)
    grid = update_draw_pattern(grid, weekday=MONDAY, hour=8, draw_detected=False)
    assert grid.cells["0-7"].observations == 1
    assert grid.cells["0-7"].draws == 1
    assert grid.cells["1-7"].observations == 1
    assert grid.cells["1-7"].draws == 0
    assert grid.cells["0-8"].observations == 1
    assert grid.cells["0-8"].draws == 0


def test_update_does_not_mutate_input_grid():
    grid = empty_grid()
    updated = update_draw_pattern(grid, weekday=MONDAY, hour=7, draw_detected=True)
    assert grid.cells == {}
    assert updated.cells != {}


def test_decay_halves_counts_once_max_observations_reached():
    grid = _grid_with(**{"0-7": DrawCell(observations=8, draws=6)})
    updated = update_draw_pattern(
        grid,
        weekday=MONDAY,
        hour=7,
        draw_detected=True,
        max_observations_per_cell=8,
    )
    # 8 -> decay to 4/3, then +1 observation (and this one was a draw)
    cell = updated.cells["0-7"]
    assert cell.observations == 5
    assert cell.draws == 4


def test_decay_default_threshold_matches_constant():
    grid = _grid_with(
        **{
            "0-7": DrawCell(
                observations=DEFAULT_MAX_OBSERVATIONS_PER_CELL,
                draws=DEFAULT_MAX_OBSERVATIONS_PER_CELL,
            )
        }
    )
    updated = update_draw_pattern(grid, weekday=MONDAY, hour=7, draw_detected=False)
    cell = updated.cells["0-7"]
    assert cell.observations == DEFAULT_MAX_OBSERVATIONS_PER_CELL // 2 + 1
    assert cell.draws == DEFAULT_MAX_OBSERVATIONS_PER_CELL // 2


# ---------------------------------------------------------------------------
# predict_next_draw_hour
# ---------------------------------------------------------------------------


def test_no_cells_means_no_prediction():
    prediction = predict_next_draw_hour(empty_grid(), weekday=MONDAY, start_hour=0)
    assert not prediction.predicted
    assert prediction.hour is None
    assert prediction.confidence == 0.0


def test_below_min_observations_is_not_trusted():
    grid = _grid_with(
        **{"0-7": DrawCell(observations=DEFAULT_MIN_OBSERVATIONS - 1, draws=10)}
    )
    prediction = predict_next_draw_hour(grid, weekday=MONDAY, start_hour=0)
    assert not prediction.predicted


def test_below_min_draw_fraction_is_not_trusted():
    grid = _grid_with(**{"0-7": DrawCell(observations=10, draws=1)})
    prediction = predict_next_draw_hour(grid, weekday=MONDAY, start_hour=0)
    assert not prediction.predicted


def test_qualifying_cell_is_predicted():
    grid = _grid_with(**{"0-7": DrawCell(observations=5, draws=4)})
    prediction = predict_next_draw_hour(grid, weekday=MONDAY, start_hour=0)
    assert prediction.predicted
    assert prediction.hour == 7
    assert prediction.confidence == 0.8


def test_exactly_at_min_observations_and_fraction_thresholds_qualifies():
    grid = _grid_with(
        **{
            "0-7": DrawCell(
                observations=DEFAULT_MIN_OBSERVATIONS,
                draws=round(DEFAULT_MIN_OBSERVATIONS * DEFAULT_MIN_DRAW_FRACTION),
            )
        }
    )
    prediction = predict_next_draw_hour(grid, weekday=MONDAY, start_hour=0)
    assert prediction.predicted


def test_earliest_qualifying_hour_wins():
    grid = _grid_with(
        **{
            "0-7": DrawCell(observations=5, draws=4),
            "0-19": DrawCell(observations=5, draws=5),
        }
    )
    prediction = predict_next_draw_hour(grid, weekday=MONDAY, start_hour=0)
    assert prediction.hour == 7


def test_start_hour_skips_earlier_qualifying_cells():
    grid = _grid_with(
        **{
            "0-7": DrawCell(observations=5, draws=4),
            "0-19": DrawCell(observations=5, draws=5),
        }
    )
    prediction = predict_next_draw_hour(grid, weekday=MONDAY, start_hour=10)
    assert prediction.hour == 19


def test_does_not_wrap_into_tomorrow():
    grid = _grid_with(**{"0-7": DrawCell(observations=5, draws=5)})
    prediction = predict_next_draw_hour(grid, weekday=MONDAY, start_hour=8)
    assert not prediction.predicted


def test_different_weekday_cells_do_not_cross_contaminate_prediction():
    grid = _grid_with(**{"1-7": DrawCell(observations=5, draws=5)})
    prediction = predict_next_draw_hour(grid, weekday=MONDAY, start_hour=0)
    assert not prediction.predicted


def test_custom_thresholds_are_respected():
    grid = _grid_with(**{"0-7": DrawCell(observations=2, draws=1)})
    prediction = predict_next_draw_hour(
        grid,
        weekday=MONDAY,
        start_hour=0,
        min_observations=2,
        min_draw_fraction=0.5,
    )
    assert prediction.predicted
    assert prediction.confidence == 0.5

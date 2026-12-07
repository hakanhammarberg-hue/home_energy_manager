"""Unit tests for core.nibe.decision.decide_dhw_predictive_preheat (the
ELEVENTH LEVER) — pure function, no HA, no mocking needed. Same convention
as core/nibe/tests/test_decision.py.

Run with `pytest` from the repo root.
"""

from core.nibe.decision import (
    DEFAULT_PREHEAT_WINDOW_HOURS,
    decide_dhw_predictive_preheat,
)

BASELINE = dict(
    enabled=True,
    price_control_status="held_economy_deadband",
    boost_comfort_mode=None,
    draw_predicted=True,
    hours_until_draw=1.0,
    draw_confidence=0.8,
    spot_price_ore_per_kwh=50.0,
    upcoming_prices_ore_per_kwh=[60.0, 70.0, 80.0, 90.0],
)


def _decide(**overrides):
    return decide_dhw_predictive_preheat(**{**BASELINE, **overrides})


def test_preheats_when_current_price_is_cheapest_in_window():
    d = _decide()
    assert d.status == "preheating_cheapest_remaining_hour"
    assert d.comfort_mode == "normal"


def test_disabled_is_a_pure_noop():
    d = _decide(enabled=False)
    assert d.status == "disabled"
    assert d.comfort_mode is None


def test_defers_when_boost_lever_already_at_luxury():
    d = _decide(boost_comfort_mode="luxury")
    assert d.status == "deferred_to_boost_lever"
    assert d.comfort_mode is None


def test_not_applicable_outside_held_economy_deadband():
    for status in (
        "normal_cheap_price",
        "economy_expensive_price",
        "forced_normal_tank_floor",
        "forced_normal_max_economy_duration",
        "held_normal_deadband",
        "disabled",
    ):
        d = _decide(price_control_status=status)
        assert d.status == "not_applicable", status
        assert d.comfort_mode is None


def test_no_prediction_is_a_noop():
    d = _decide(draw_predicted=False, hours_until_draw=None)
    assert d.status == "no_prediction"
    assert d.comfort_mode is None


def test_predicted_true_but_hours_until_draw_none_is_treated_as_no_prediction():
    # Defensive: a caller bug shouldn't crash this function or silently
    # act on half-formed input.
    d = _decide(draw_predicted=True, hours_until_draw=None)
    assert d.status == "no_prediction"


def test_too_early_outside_preheat_window():
    d = _decide(hours_until_draw=DEFAULT_PREHEAT_WINDOW_HOURS + 0.1)
    assert d.status == "too_early"
    assert d.comfort_mode is None


def test_exactly_at_preheat_window_boundary_is_in_window():
    d = _decide(hours_until_draw=DEFAULT_PREHEAT_WINDOW_HOURS)
    assert d.status != "too_early"


def test_missing_spot_price_is_no_price_data():
    d = _decide(spot_price_ore_per_kwh=None)
    assert d.status == "no_price_data"
    assert d.comfort_mode is None


def test_missing_upcoming_prices_is_no_price_data():
    d = _decide(upcoming_prices_ore_per_kwh=None)
    assert d.status == "no_price_data"


def test_empty_upcoming_prices_is_no_price_data():
    d = _decide(upcoming_prices_ore_per_kwh=[])
    assert d.status == "no_price_data"


def test_waits_when_a_cheaper_hour_remains_in_the_window():
    d = _decide(spot_price_ore_per_kwh=65.0, upcoming_prices_ore_per_kwh=[60.0, 90.0])
    assert d.status == "waiting_for_cheaper_hour"
    assert d.comfort_mode is None


def test_preheats_when_tied_for_cheapest():
    d = _decide(spot_price_ore_per_kwh=60.0, upcoming_prices_ore_per_kwh=[60.0, 90.0])
    assert d.status == "preheating_cheapest_remaining_hour"
    assert d.comfort_mode == "normal"


def test_window_slice_respects_hours_until_draw():
    # Only the first 2 quarter-hour periods (0.5h) are "before the draw" —
    # a cheaper price further out in the list must not count.
    d = _decide(
        hours_until_draw=0.5,
        spot_price_ore_per_kwh=65.0,
        upcoming_prices_ore_per_kwh=[70.0, 72.0, 10.0, 10.0],
    )
    assert d.status == "preheating_cheapest_remaining_hour"


def test_custom_preheat_window_is_respected():
    d = _decide(hours_until_draw=5.0, preheat_window_hours=6.0)
    assert d.status != "too_early"

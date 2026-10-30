"""Unit tests for core.zaptec.scheduler — pure functions, no HA, no mocking
needed. Run with `pytest` from the repo root (same convention as
core/governor/tests/test_peak_governor.py).

This repo had zero test files under core/zaptec/ until this patch (Fas 5d,
2026-10-30) — covers the three-tier SOC model (floor/mid/top) decide() now
encodes, replacing the single-cap Fas 5a design.
"""

from core.zaptec.scheduler import (
    DEFAULT_FLOOR_SOC_CAP_PERCENT,
    DEFAULT_MID_SOC_CAP_PERCENT,
    decide,
)

# ---------------------------------------------------------------------------
# Hard gates: plug / data availability / battery discharging / already full
# ---------------------------------------------------------------------------


def test_no_data_when_plug_status_unavailable():
    d = decide(
        ev_soc_percent=50,
        plug_connected=None,
        was_plug_connected=False,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=None,
    )
    assert d.status == "no_data"
    assert d.charging_allowed is None


def test_not_plugged_in():
    d = decide(
        ev_soc_percent=50,
        plug_connected=False,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=None,
    )
    assert d.status == "not_plugged_in"
    assert d.charging_allowed is None


def test_no_data_when_soc_unavailable():
    d = decide(
        ev_soc_percent=None,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=None,
    )
    assert d.status == "no_data"
    assert d.charging_allowed is None


def test_no_data_when_battery_discharging_reading_unavailable():
    d = decide(
        ev_soc_percent=50,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=None,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=None,
    )
    assert d.status == "no_data"
    assert d.charging_allowed is None


def test_blocked_battery_discharging_overrides_everything_else():
    # Floor tier (SOC well below floor) would otherwise charge
    # unconditionally — the battery-discharging hard block must win anyway.
    d = decide(
        ev_soc_percent=10,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=True,
        battery_discharging=True,
        solar_surplus_kw=5.0,
        spot_price_ore_per_kwh=-10,
    )
    assert d.status == "blocked_battery_discharging"
    assert d.charging_allowed is False


def test_already_full_at_100_percent():
    d = decide(
        ev_soc_percent=100,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=None,
    )
    assert d.status == "already_full"
    assert d.charging_allowed is False


# ---------------------------------------------------------------------------
# Override — lifts every tier, checked before tier branching
# ---------------------------------------------------------------------------


def test_override_allows_charging_even_in_top_tier_with_no_other_exception():
    d = decide(
        ev_soc_percent=95,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=True,
        battery_discharging=False,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=500,
        today_prices_ore_per_kwh=[100, 200, 300, 400, 500],
    )
    assert d.status == "allowed_override"
    assert d.charging_allowed is True


def test_override_requested_but_should_reset_is_not_honored():
    # A fresh plug-in edge this same tick means any stored override flag is
    # stale from a previous session — must not be honored this cycle.
    d = decide(
        ev_soc_percent=95,
        plug_connected=True,
        was_plug_connected=False,
        override_requested=True,
        battery_discharging=False,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=500,
        today_prices_ore_per_kwh=[100, 200, 300, 400, 500],
    )
    assert d.status != "allowed_override"
    assert d.override_should_reset is True


# ---------------------------------------------------------------------------
# Tier 1 — floor: unconditional, no price/solar data needed at all
# ---------------------------------------------------------------------------


def test_floor_tier_charges_unconditionally_with_no_price_or_solar_data():
    d = decide(
        ev_soc_percent=20,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=None,
        today_prices_ore_per_kwh=None,
    )
    assert d.status == "allowed_floor_unconditional"
    assert d.charging_allowed is True
    assert d.solar_surplus_kw is None


def test_floor_tier_charges_even_at_an_expensive_price():
    d = decide(
        ev_soc_percent=39.9,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=999,
        today_prices_ore_per_kwh=[100, 999],
    )
    assert d.status == "allowed_floor_unconditional"
    assert d.charging_allowed is True


def test_floor_boundary_is_exclusive_lands_in_mid_tier():
    # At exactly the floor, the car is no longer BELOW it -> mid tier rules
    # apply (here: no cheap price, no solar -> blocked).
    d = decide(
        ev_soc_percent=DEFAULT_FLOOR_SOC_CAP_PERCENT,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=999,
        today_prices_ore_per_kwh=[100, 999],
    )
    assert d.status == "blocked_mid_tier_waiting"


# ---------------------------------------------------------------------------
# Tier 2 — mid: cheap price percentile OR solar surplus
# ---------------------------------------------------------------------------


def test_mid_tier_allowed_on_cheap_price_percentile():
    d = decide(
        ev_soc_percent=50,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=100,
        today_prices_ore_per_kwh=[100, 200, 300, 400],
        cheap_price_percentile=0.5,
    )
    assert d.status == "allowed_mid_cheap_price"
    assert d.charging_allowed is True
    assert d.solar_surplus_kw is None


def test_mid_tier_blocked_waiting_when_price_not_cheap_and_no_solar():
    d = decide(
        ev_soc_percent=50,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=400,
        today_prices_ore_per_kwh=[100, 200, 300, 400],
        cheap_price_percentile=0.5,
    )
    assert d.status == "blocked_mid_tier_waiting"
    assert d.charging_allowed is False


def test_mid_tier_allowed_on_solar_surplus_even_at_expensive_price():
    d = decide(
        ev_soc_percent=50,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=2.5,
        spot_price_ore_per_kwh=400,
        today_prices_ore_per_kwh=[100, 200, 300, 400],
        min_solar_surplus_kw=0.0,
    )
    assert d.status == "allowed_mid_solar_surplus"
    assert d.charging_allowed is True
    assert d.solar_surplus_kw == 2.5


def test_mid_tier_solar_at_or_below_min_threshold_does_not_count():
    d = decide(
        ev_soc_percent=50,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.3,
        spot_price_ore_per_kwh=400,
        today_prices_ore_per_kwh=[100, 200, 300, 400],
        min_solar_surplus_kw=0.3,
    )
    assert d.status == "blocked_mid_tier_waiting"


def test_mid_tier_allowed_on_absolute_free_price_even_outside_percentile():
    d = decide(
        ev_soc_percent=50,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=-5,
        today_prices_ore_per_kwh=[-5, 100, 200, 300],
        low_price_threshold_ore=0.0,
        cheap_price_percentile=0.0,  # only the single cheapest period counts
    )
    assert d.status == "allowed_mid_cheap_price"
    assert d.charging_allowed is True


def test_mid_tier_blocked_not_no_data_when_price_and_solar_both_missing():
    # Missing data above the floor must fail closed (blocked), never
    # "no_data" — same contract as the original Fas 5a above-cap logic.
    d = decide(
        ev_soc_percent=50,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=None,
        spot_price_ore_per_kwh=None,
        today_prices_ore_per_kwh=None,
    )
    assert d.status == "blocked_mid_tier_waiting"
    assert d.charging_allowed is False


# ---------------------------------------------------------------------------
# Tier 3 — top: very-cheap percentile OR absolute free price OR solar surplus
# ---------------------------------------------------------------------------


def test_top_tier_blocked_at_mid_tiers_own_cheap_price():
    # A price that's cheap enough for tier 2 (cheapest half) is NOT
    # automatically cheap enough for tier 3's narrower very-cheap slice.
    d = decide(
        ev_soc_percent=DEFAULT_MID_SOC_CAP_PERCENT,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=200,
        today_prices_ore_per_kwh=[100, 200, 300, 400],
        cheap_price_percentile=0.5,
        very_cheap_price_percentile=0.1,
    )
    assert d.status == "blocked_top_tier_waiting"


def test_top_tier_allowed_on_very_cheap_percentile():
    d = decide(
        ev_soc_percent=90,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=100,
        today_prices_ore_per_kwh=[100, 200, 300, 400],
        very_cheap_price_percentile=0.1,
    )
    assert d.status == "allowed_top_cheap_price"
    assert d.charging_allowed is True


def test_top_tier_allowed_on_absolute_free_price():
    d = decide(
        ev_soc_percent=90,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=-1,
        today_prices_ore_per_kwh=[-1, 500, 600],
        very_cheap_price_percentile=0.0,
        low_price_threshold_ore=0.0,
    )
    assert d.status == "allowed_top_cheap_price"
    assert d.charging_allowed is True


def test_top_tier_allowed_on_solar_surplus_free_power_counts_as_free():
    # Håkan's own framing: solar is "gratis" — the top tier's "free or very
    # cheap" rule is satisfied by solar just like the mid tier's.
    d = decide(
        ev_soc_percent=90,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=1.2,
        spot_price_ore_per_kwh=600,
        today_prices_ore_per_kwh=[100, 200, 300, 600],
        min_solar_surplus_kw=0.0,
    )
    assert d.status == "allowed_top_solar_surplus"
    assert d.charging_allowed is True
    assert d.solar_surplus_kw == 1.2


def test_top_tier_blocked_waiting_when_nothing_qualifies():
    d = decide(
        ev_soc_percent=90,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=600,
        today_prices_ore_per_kwh=[100, 200, 300, 600],
        very_cheap_price_percentile=0.1,
    )
    assert d.status == "blocked_top_tier_waiting"
    assert d.charging_allowed is False


def test_mid_boundary_is_exclusive_lands_in_top_tier():
    d = decide(
        ev_soc_percent=DEFAULT_MID_SOC_CAP_PERCENT,
        plug_connected=True,
        was_plug_connected=True,
        override_requested=False,
        battery_discharging=False,
        solar_surplus_kw=0.0,
        spot_price_ore_per_kwh=600,
        today_prices_ore_per_kwh=[100, 200, 300, 600],
        very_cheap_price_percentile=0.1,
    )
    assert d.status == "blocked_top_tier_waiting"

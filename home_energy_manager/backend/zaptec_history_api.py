"""API endpoint(s) for core.zaptec.history — the "Elbil" dashboard page's
history charts and cost card (2026-12-20).

Same reasoning as nibe_api.py's GET /api/nibe/history/GET /api/nibe/savings
for being a deliberate exception to the rest of this app's zero-I/O-in-
endpoints convention: a history/charting endpoint has no way to avoid
reaching into Home Assistant directly. Kept in its own small router file
(same reasoning as governor_api.py/ev_scheduler_api.py) rather than folded
into ev_scheduler_api.py, since that router's whole contract is "reflect
the last applied decision, never recompute" — a history endpoint is a
genuinely different responsibility.

Unlike /api/nibe/savings, this module is NOT limited to "today only": it
reads price from Home Assistant's own long-term statistics (see
core/zaptec/history.py's module docstring) rather than price_manager's
today/tomorrow-only cache, so a 7d/30d/all-time window is just as
answerable as today is.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter
from loguru import logger

from core.bess import time_utils
from core.zaptec.history import (
    PricingParams,
    build_cost_series,
    fetch_zaptec_statistics,
    summarize,
)

router = APIRouter()

# window label -> (lookback, bucket period). "hour" buckets keep the short
# windows chart-friendly (same reasoning as NibeHistoryCharts' 24h/48h/7d
# options); "day" buckets keep the long windows from returning thousands of
# points. "all" uses a lookback long before the Zaptec energy counter's own
# HA integration start (confirmed 2026-08-20) — asking for more than exists
# just returns however much actually does, same as /api/nibe/history's
# `hours` clamp philosophy, never an error.
_WINDOWS: dict[str, tuple[timedelta, str]] = {
    "24h": (timedelta(hours=24), "hour"),
    "48h": (timedelta(hours=48), "hour"),
    "7d": (timedelta(days=7), "hour"),
    "30d": (timedelta(days=30), "day"),
    "90d": (timedelta(days=90), "day"),
    "all": (timedelta(days=3650), "day"),
}

_SAVINGS_WINDOWS: dict[str, timedelta] = {
    "today": timedelta(0),  # special-cased: local midnight, not a lookback
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "all": timedelta(days=3650),
}


def _pricing_params(bess_controller: Any) -> PricingParams:
    """Current electricity_price settings, same section price_manager
    itself reads from — see core/zaptec/history.py's module docstring for
    why the buy-price formula is duplicated rather than imported."""
    try:
        settings = bess_controller.settings_store.get_section("electricity_price")
    except Exception as e:
        logger.error(f"Error reading electricity_price settings: {e}")
        settings = {}

    return PricingParams(
        markup_rate=settings.get("markup_rate", 0.0),
        vat_multiplier=settings.get("vat_multiplier", 1.0),
        additional_costs=settings.get("additional_costs", 0.0),
        spot_multiplier=settings.get("spot_multiplier", 1.0),
    )


@router.get("/api/zaptec/history")
async def get_zaptec_history(window: str = "48h") -> dict:
    """Energy + cost time series for the Elbil page's history charts.

    `window` is one of "24h"/"48h"/"7d" (hourly buckets) or "30d"/"90d"/
    "all" (daily buckets) — see _WINDOWS above. An unknown value falls back
    to "48h" rather than erroring, same tolerant-default spirit as
    /api/nibe/history's `hours` clamp.

    Returns {"periods": []} (not an error) whenever Home Assistant can't be
    reached or has nothing yet for this window — same convention as
    /api/nibe/history.

    Note for the "30d"/"90d"/"all" (daily-bucket) windows: HA only
    finalizes a day's own statistic at midnight, so today's own bar is
    absent until the day completes — same "never guess a value that isn't
    confirmed yet" convention as the rest of this app, not a bug. The
    hourly-bucket windows (24h/48h/7d) don't have this gap.
    """
    from app import bess_controller

    lookback, period = _WINDOWS.get(window, _WINDOWS["48h"])
    end = datetime.now(UTC)
    start = end - lookback

    pricing = _pricing_params(bess_controller)
    energy_by_bucket, price_by_bucket = fetch_zaptec_statistics(
        bess_controller.ha_controller, start, end, period
    )
    points = build_cost_series(energy_by_bucket, price_by_bucket, pricing)

    return {
        "periods": [
            {
                "timestamp": p.timestamp,
                "kwhCharged": p.kwh_charged,
                "avgSpotPriceSekPerKwh": p.avg_spot_price_sek_per_kwh,
                "avgPaidSekPerKwh": p.avg_paid_sek_per_kwh,
            }
            for p in points
        ]
    }


@router.get("/api/zaptec/savings")
async def get_zaptec_savings(window: str = "30d") -> dict:
    """kWh-weighted cost summary for the Elbil page's cost card.

    `window` is one of "today"/"7d"/"30d"/"all". "today" starts at local
    midnight (time_utils.TIMEZONE) rather than a rolling 24h lookback, same
    calendar-day meaning as every other "idag"-labelled figure in this app
    (e.g. compute_todays_nibe_estimates). An unknown value falls back to
    "30d".

    Uses daily statistics buckets for 7d/30d/all (a day-level average price
    is accurate enough for a summary card — the history chart above it is
    where hour-level resolution actually matters — and it keeps even the
    "all" window's fetch small). "today" uses HOURLY buckets instead: the
    current calendar day's own "day" statistic is only finalized at
    midnight, so querying it mid-day with period="day" would come back
    empty rather than showing today-so-far.
    """
    from app import bess_controller

    if window not in _SAVINGS_WINDOWS:
        window = "30d"

    end = datetime.now(UTC)
    if window == "today":
        now_local = datetime.now(time_utils.TIMEZONE)
        start = now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
        period = "hour"
    else:
        start = end - _SAVINGS_WINDOWS[window]
        period = "day"

    pricing = _pricing_params(bess_controller)
    energy_by_bucket, price_by_bucket = fetch_zaptec_statistics(
        bess_controller.ha_controller, start, end, period
    )
    points = build_cost_series(energy_by_bucket, price_by_bucket, pricing)
    summary = summarize(points)

    return {
        "window": window,
        "totalKwh": summary.total_kwh,
        "totalCostSek": summary.total_cost_sek,
        "avgPaidSekPerKwh": summary.avg_paid_sek_per_kwh,
        "avgSpotSekPerKwh": summary.avg_spot_sek_per_kwh,
        "diffSekPerKwh": summary.diff_sek_per_kwh,
    }

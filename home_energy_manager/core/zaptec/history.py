"""core.zaptec.history — energy + cost history for the "Elbil" dashboard
page (2026-12-20), built at Håkan's explicit request after a one-off manual
analysis in chat ("Räkna ut vad det kostat att ladda elbilen per kwh inkl
alla avgifter i genomsnitt sedan den togs i bruk genom HEM") — this module
makes that calculation a living, always-current feature instead of a
one-time answer.

Same two-layer split as core/nibe/history.py (pure resampling vs. I/O), but
reads Home Assistant's RECORDER LONG-TERM STATISTICS
(HomeAssistantAPIController.get_statistics_during_period, the WebSocket
``recorder/statistics_during_period`` command) rather than raw recorder
history — long-term statistics are the only source that reaches back
further than HA's ~10-day recorder retention for these two entities.
Confirmed live 2026-12-20: both ENERGY_ENTITY and PRICE_ENTITY's
statistics span back to 2026-08-20, the Zaptec charger's own HA
integration start date — about four months, far more than
core/nibe/history.py's 10-day ceiling.

Two series are combined per bucket:
  - ENERGY_ENTITY (the Zaptec charger's lifetime energy counter,
    ``total_increasing``): statistic type "change" — kWh charged within
    that bucket.
  - PRICE_ENTITY (the official Nord Pool SE3 integration's current-price
    sensor): statistic type "mean" — SEK/kWh, VAT-INCLUSIVE (HA's Nordpool
    integration always reports VAT-inclusive prices; see
    core/bess/price_manager.py's own `_parse_raw_data_for_date`, which
    divides by vat_multiplier for exactly this reason before doing its own
    calculation).

The buy-price formula applied here is the IDENTICAL one
core/bess/price_manager.py's PriceManager._calculate_buy_price uses:
    base_excl_vat = raw_vat_inclusive_price / vat_multiplier
    buy_price = (base_excl_vat * spot_multiplier + markup_rate) * vat_multiplier
                + additional_costs
If that formula ever changes, this module's `build_cost_series` must change
with it — deliberately duplicated rather than imported, because
PriceManager's own method only ever operates on "today"/"tomorrow" (it has
no way to price an arbitrary past date), while this module needs exactly
that. PricingParams is passed in by the caller (read from
settings_store's current electricity_price section) rather than read here,
keeping this module pure/unit-testable without any settings_store
dependency — see backend/zaptec_history_api.py for the I/O glue.

Burden-of-proof convention (same as every other history/decision module
here): a bucket with energy but no matching price is SKIPPED, never
zero-filled or guessed — in practice this affects a handful of hours right
at the very start of the retained history (<2% of total kWh, confirmed
2026-12-20), not an ongoing data-quality problem.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

logger = logging.getLogger(__name__)

ENERGY_ENTITY = "sensor.gpn049831_forbrukad_energi"
PRICE_ENTITY = "sensor.nord_pool_se3_aktuellt_pris"


@dataclass(frozen=True)
class PricingParams:
    """Mirrors settings_store's electricity_price section exactly (see
    core/bess/settings.py's MARKUP_RATE/VAT_MULTIPLIER/ADDITIONAL_COSTS/
    SPOT_MULTIPLIER for the defaults these would otherwise fall back to).
    """

    markup_rate: float
    vat_multiplier: float
    additional_costs: float
    spot_multiplier: float = 1.0


@dataclass(frozen=True)
class ZaptecHistoryPoint:
    """One bucket (hour or day) of EV charging: how much energy, and what
    it cost at both the raw-spot and fully-loaded level. `timestamp` is the
    bucket START, ISO 8601."""

    timestamp: str
    kwh_charged: float
    avg_spot_price_sek_per_kwh: float
    avg_paid_sek_per_kwh: float


@dataclass(frozen=True)
class ZaptecSavingsSummary:
    """Aggregate over a whole window — backs GET /api/zaptec/savings."""

    total_kwh: float
    total_cost_sek: float
    avg_paid_sek_per_kwh: float
    avg_spot_sek_per_kwh: float
    diff_sek_per_kwh: float


def _parse_bucket_start(raw: object) -> int | None:
    """Normalize a statistics entry's `start` field to whole Unix seconds.

    HA's WebSocket statistics API has been observed to return this as a
    millisecond epoch, a second epoch, or (rarely) an ISO string depending
    on code path — same defensive three-way handling as
    BatterySystemManager's own `_get_ha_statistics_forecast` already uses
    for the exact same field, reused here for consistency rather than
    re-guessing independently.
    """
    if raw is None:
        return None
    try:
        if isinstance(raw, (int, float)):
            seconds = raw / 1000 if raw > 1e12 else raw
            return int(seconds)
        return int(datetime.fromisoformat(str(raw)).timestamp())
    except (ValueError, TypeError, OverflowError):
        return None


def fetch_zaptec_statistics(
    ha_controller,
    start_time: datetime,
    end_time: datetime | None,
    period: str,
) -> tuple[dict[int, float], dict[int, float]]:
    """I/O: fetch ENERGY_ENTITY's "change" and PRICE_ENTITY's "mean"
    long-term statistics for [start_time, end_time), both keyed by bucket
    start (Unix seconds, see `_parse_bucket_start`).

    `period` is passed straight through to HA's recorder command ("hour"
    or "day" are the two this app ever requests). Returns ({}, {}) for a
    series HA couldn't answer (unreachable, or the statistic_id not found)
    — same never-raise, empty-on-failure convention as
    core/nibe/history.py's fetch_history_series.
    """
    energy_by_bucket: dict[int, float] = {}
    price_by_bucket: dict[int, float] = {}

    try:
        result = ha_controller.get_statistics_during_period(
            statistic_ids=[ENERGY_ENTITY],
            start_time=start_time.isoformat(),
            end_time=end_time.isoformat() if end_time else None,
            period=period,
            types=["change"],
        )
        for entry in result.get(ENERGY_ENTITY, []):
            bucket = _parse_bucket_start(entry.get("start"))
            change = entry.get("change")
            if bucket is not None and change is not None:
                energy_by_bucket[bucket] = float(change)
    except Exception as e:
        logger.warning("Could not fetch Zaptec energy statistics: %s", e)

    try:
        result = ha_controller.get_statistics_during_period(
            statistic_ids=[PRICE_ENTITY],
            start_time=start_time.isoformat(),
            end_time=end_time.isoformat() if end_time else None,
            period=period,
            types=["mean"],
        )
        for entry in result.get(PRICE_ENTITY, []):
            bucket = _parse_bucket_start(entry.get("start"))
            mean = entry.get("mean")
            if bucket is not None and mean is not None:
                price_by_bucket[bucket] = float(mean)
    except Exception as e:
        logger.warning("Could not fetch Nord Pool price statistics: %s", e)

    return energy_by_bucket, price_by_bucket


def build_cost_series(
    energy_by_bucket: dict[int, float],
    price_by_bucket: dict[int, float],
    pricing: PricingParams,
) -> list[ZaptecHistoryPoint]:
    """Pure: join the two series on bucket start and apply the buy-price
    formula. Only buckets with energy > 0 AND a matching price produce a
    point — a bucket with zero charging is simply omitted (the chart/
    summary layer treats "no point" as "nothing happened", not as a
    missing-data gap), and a bucket missing price data is skipped per this
    module's own burden-of-proof convention (see module docstring).

    Returned in ascending timestamp order.
    """
    points: list[ZaptecHistoryPoint] = []
    for bucket, kwh in energy_by_bucket.items():
        if kwh <= 0:
            continue
        spot = price_by_bucket.get(bucket)
        if spot is None:
            continue
        base_excl_vat = spot / pricing.vat_multiplier
        paid = (
            base_excl_vat * pricing.spot_multiplier + pricing.markup_rate
        ) * pricing.vat_multiplier + pricing.additional_costs
        points.append(
            ZaptecHistoryPoint(
                timestamp=datetime.fromtimestamp(bucket, tz=UTC).isoformat(),
                kwh_charged=kwh,
                avg_spot_price_sek_per_kwh=spot,
                avg_paid_sek_per_kwh=paid,
            )
        )
    points.sort(key=lambda p: p.timestamp)
    return points


def summarize(points: list[ZaptecHistoryPoint]) -> ZaptecSavingsSummary:
    """Pure: kWh-weighted aggregate over whatever points are passed in —
    the caller decides the window (today/7d/30d/all) by how much history
    it fetched. Returns an all-zero summary for an empty list rather than
    raising — a "no charging in this window" window is a normal state, not
    an error (e.g. "idag" before the car has plugged in yet)."""
    total_kwh = sum(p.kwh_charged for p in points)
    if total_kwh <= 0:
        return ZaptecSavingsSummary(
            total_kwh=0.0,
            total_cost_sek=0.0,
            avg_paid_sek_per_kwh=0.0,
            avg_spot_sek_per_kwh=0.0,
            diff_sek_per_kwh=0.0,
        )

    total_cost = sum(p.kwh_charged * p.avg_paid_sek_per_kwh for p in points)
    total_spot_cost = sum(p.kwh_charged * p.avg_spot_price_sek_per_kwh for p in points)
    avg_paid = total_cost / total_kwh
    avg_spot = total_spot_cost / total_kwh
    return ZaptecSavingsSummary(
        total_kwh=total_kwh,
        total_cost_sek=total_cost,
        avg_paid_sek_per_kwh=avg_paid,
        avg_spot_sek_per_kwh=avg_spot,
        diff_sek_per_kwh=avg_paid - avg_spot,
    )

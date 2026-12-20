"""Unit tests for core.zaptec.history.

build_cost_series() and summarize() are pure (no HA, no mocking) — covered
directly. fetch_zaptec_statistics() and _parse_bucket_start() are the I/O/
parsing layer — covered with a mocked ha_controller and raw statistics
payloads so these tests never touch a network.
"""

from datetime import UTC, datetime
from unittest.mock import Mock

from core.zaptec.history import (
    ENERGY_ENTITY,
    PRICE_ENTITY,
    PricingParams,
    ZaptecHistoryPoint,
    _parse_bucket_start,
    build_cost_series,
    fetch_zaptec_statistics,
    summarize,
)

# Same pricing as Håkan's real, invoice-confirmed settings (2026-12-20):
# markup 0.08, VAT 1.25, additional_costs 0.895 (nätöverföring + energiskatt
# incl. moms). spot_multiplier left at the default (1.0).
PRICING = PricingParams(markup_rate=0.08, vat_multiplier=1.25, additional_costs=0.895)


def _ts(hour: int) -> int:
    return int(datetime(2026, 12, 1, hour, tzinfo=UTC).timestamp())


# ---------------------------------------------------------------------------
# _parse_bucket_start
# ---------------------------------------------------------------------------


def test_parse_bucket_start_milliseconds():
    # 2026-12-01T00:00:00Z in milliseconds
    ms = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp() * 1000)
    assert _parse_bucket_start(ms) == int(datetime(2026, 12, 1, tzinfo=UTC).timestamp())


def test_parse_bucket_start_seconds():
    sec = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp())
    assert _parse_bucket_start(sec) == sec


def test_parse_bucket_start_iso_string():
    assert _parse_bucket_start("2026-12-01T00:00:00+00:00") == int(
        datetime(2026, 12, 1, tzinfo=UTC).timestamp()
    )


def test_parse_bucket_start_none_and_garbage():
    assert _parse_bucket_start(None) is None
    assert _parse_bucket_start("not a timestamp") is None


# ---------------------------------------------------------------------------
# build_cost_series
# ---------------------------------------------------------------------------


def test_joins_energy_and_price_and_applies_buy_price_formula():
    energy = {_ts(10): 5.0}
    # Raw Nord Pool price is VAT-inclusive, e.g. 1.25 SEK/kWh.
    price = {_ts(10): 1.25}

    points = build_cost_series(energy, price, PRICING)

    assert len(points) == 1
    p = points[0]
    assert p.kwh_charged == 5.0
    assert p.avg_spot_price_sek_per_kwh == 1.25
    # base_excl_vat = 1.25 / 1.25 = 1.0
    # paid = (1.0 * 1.0 + 0.08) * 1.25 + 0.895 = 1.35 + 0.895 = 2.245
    assert round(p.avg_paid_sek_per_kwh, 4) == 2.245


def test_skips_bucket_with_no_matching_price():
    energy = {_ts(10): 5.0, _ts(11): 3.0}
    price = {_ts(10): 1.25}  # hour 11 has no price

    points = build_cost_series(energy, price, PRICING)

    assert len(points) == 1
    assert points[0].kwh_charged == 5.0


def test_skips_bucket_with_zero_or_negative_energy():
    energy = {_ts(10): 0.0, _ts(11): -0.5, _ts(12): 2.0}
    price = {_ts(10): 1.0, _ts(11): 1.0, _ts(12): 1.0}

    points = build_cost_series(energy, price, PRICING)

    assert len(points) == 1
    assert points[0].kwh_charged == 2.0


def test_empty_input_returns_empty_list():
    assert build_cost_series({}, {}, PRICING) == []


def test_results_sorted_by_timestamp():
    energy = {_ts(12): 1.0, _ts(10): 1.0, _ts(11): 1.0}
    price = {_ts(10): 1.0, _ts(11): 1.0, _ts(12): 1.0}

    points = build_cost_series(energy, price, PRICING)

    assert [p.timestamp for p in points] == sorted(p.timestamp for p in points)


# ---------------------------------------------------------------------------
# summarize
# ---------------------------------------------------------------------------


def test_summarize_weights_by_kwh_not_by_bucket_count():
    points = [
        ZaptecHistoryPoint(
            timestamp="2026-12-01T10:00:00+00:00",
            kwh_charged=1.0,
            avg_spot_price_sek_per_kwh=1.0,
            avg_paid_sek_per_kwh=2.0,
        ),
        ZaptecHistoryPoint(
            timestamp="2026-12-01T11:00:00+00:00",
            kwh_charged=9.0,
            avg_spot_price_sek_per_kwh=2.0,
            avg_paid_sek_per_kwh=3.0,
        ),
    ]

    summary = summarize(points)

    assert summary.total_kwh == 10.0
    # weighted avg paid = (1*2 + 9*3) / 10 = 29/10 = 2.9
    assert round(summary.avg_paid_sek_per_kwh, 4) == 2.9
    # weighted avg spot = (1*1 + 9*2) / 10 = 19/10 = 1.9
    assert round(summary.avg_spot_sek_per_kwh, 4) == 1.9
    assert round(summary.diff_sek_per_kwh, 4) == round(2.9 - 1.9, 4)
    assert round(summary.total_cost_sek, 4) == 29.0


def test_summarize_empty_list_returns_zeroed_summary_not_an_error():
    summary = summarize([])
    assert summary.total_kwh == 0.0
    assert summary.total_cost_sek == 0.0
    assert summary.avg_paid_sek_per_kwh == 0.0
    assert summary.avg_spot_sek_per_kwh == 0.0
    assert summary.diff_sek_per_kwh == 0.0


# ---------------------------------------------------------------------------
# fetch_zaptec_statistics (I/O layer, mocked controller)
# ---------------------------------------------------------------------------


def test_fetch_zaptec_statistics_parses_both_series():
    controller = Mock()

    def fake_get_statistics(statistic_ids, start_time, end_time, period, types):
        if statistic_ids == [ENERGY_ENTITY]:
            return {ENERGY_ENTITY: [{"start": _ts(10) * 1000, "change": 4.5}]}
        if statistic_ids == [PRICE_ENTITY]:
            return {PRICE_ENTITY: [{"start": _ts(10) * 1000, "mean": 1.1}]}
        raise AssertionError(f"Unexpected statistic_ids: {statistic_ids}")

    controller.get_statistics_during_period.side_effect = fake_get_statistics

    energy, price = fetch_zaptec_statistics(
        controller,
        start_time=datetime(2026, 12, 1, tzinfo=UTC),
        end_time=datetime(2026, 12, 2, tzinfo=UTC),
        period="hour",
    )

    assert energy == {_ts(10): 4.5}
    assert price == {_ts(10): 1.1}


def test_fetch_zaptec_statistics_never_raises_on_controller_failure():
    controller = Mock()
    controller.get_statistics_during_period.side_effect = RuntimeError("boom")

    energy, price = fetch_zaptec_statistics(
        controller,
        start_time=datetime(2026, 12, 1, tzinfo=UTC),
        end_time=None,
        period="day",
    )

    assert energy == {}
    assert price == {}

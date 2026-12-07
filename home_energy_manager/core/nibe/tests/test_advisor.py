"""Unit tests for core.nibe.advisor — pure functions, no HA, no mocking
needed. Run with `pytest` from the repo root, same convention as
test_savings.py/test_savings_calibration.py.
"""

from core.nibe.advisor import generate_tips
from core.nibe.savings_calibration import CalibrationResult
from core.nibe.savings_store import DailyNibeSavingsRecord


def _record(
    date: str,
    savings_kr: float = 1.0,
    boost_active_hours: int = 0,
    shifted_value_kr: float = 0.0,
) -> DailyNibeSavingsRecord:
    return DailyNibeSavingsRecord(
        date=date,
        total_savings_kr=savings_kr,
        total_avoided_kwh=0.5,
        active_hours=3,
        total_shifted_value_kr=shifted_value_kr,
        total_shifted_kwh=0.1,
        boost_active_hours=boost_active_hours,
        heat_loss_coefficient_kw_per_c=0.35,
        assumed_cop=3.0,
    )


def test_no_data_produces_no_tips():
    tips = generate_tips([], None)
    assert tips == []


def test_too_few_days_skips_weekday_tip():
    days = [_record(f"2026-12-{d:02d}") for d in range(1, 8)]  # only 7 days
    tips = generate_tips(days, None)
    assert all(tip.category != "trend" for tip in tips)


def test_enough_days_produces_weekday_tip():
    # 2026-12-01 is a Tuesday (offset 0 below); give Tuesdays a clearly
    # higher average than every other weekday.
    days = []
    for week in range(3):
        for offset, savings in enumerate([20.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]):
            day_num = 1 + week * 7 + offset
            if day_num > 31:
                break
            days.append(_record(f"2026-12-{day_num:02d}", savings_kr=savings))

    tips = generate_tips(days, None, min_days_for_weekday_tip=14)
    trend_tips = [tip for tip in tips if tip.category == "trend"]
    assert len(trend_tips) == 1
    assert "tisdagar" in trend_tips[0].text


def test_weekday_tip_skipped_when_best_average_not_positive():
    days = [_record(f"2026-12-{d:02d}", savings_kr=0.0) for d in range(1, 15)]
    tips = generate_tips(days, None, min_days_for_weekday_tip=14)
    assert all(tip.category != "trend" for tip in tips)


def _calibration(
    observed: float, model: float, qualifying_hours: int
) -> CalibrationResult:
    return CalibrationResult(
        buckets=[],
        total_observed_avoided_kwh=observed,
        total_model_avoided_kwh=model,
        qualifying_hour_count=qualifying_hours,
        min_baseline_samples=2,
        min_active_samples=1,
    )


def test_calibration_tip_skipped_below_min_qualifying_hours():
    calibration = _calibration(observed=5.0, model=4.0, qualifying_hours=1)
    tips = generate_tips([], calibration, min_calibration_hours=3)
    assert all(tip.category != "calibration" for tip in tips)


def test_calibration_tip_skipped_when_model_total_is_zero():
    calibration = _calibration(observed=5.0, model=0.0, qualifying_hours=5)
    tips = generate_tips([], calibration, min_calibration_hours=3)
    assert all(tip.category != "calibration" for tip in tips)


def test_calibration_tip_flags_underestimate():
    calibration = _calibration(observed=10.0, model=5.0, qualifying_hours=5)
    tips = generate_tips([], calibration, min_calibration_hours=3)
    calib_tips = [tip for tip in tips if tip.category == "calibration"]
    assert len(calib_tips) == 1
    assert "UNDERSKATTA" in calib_tips[0].text


def test_calibration_tip_flags_overestimate():
    calibration = _calibration(observed=2.0, model=5.0, qualifying_hours=5)
    tips = generate_tips([], calibration, min_calibration_hours=3)
    calib_tips = [tip for tip in tips if tip.category == "calibration"]
    assert len(calib_tips) == 1
    assert "ÖVERSKATTA" in calib_tips[0].text


def test_calibration_tip_flags_reasonable_match():
    calibration = _calibration(observed=5.0, model=5.0, qualifying_hours=5)
    tips = generate_tips([], calibration, min_calibration_hours=3)
    calib_tips = [tip for tip in tips if tip.category == "calibration"]
    assert len(calib_tips) == 1
    assert "rimligt väl" in calib_tips[0].text


def test_boost_tip_skipped_below_min_boost_days():
    days = [
        _record("2026-12-01", boost_active_hours=1, shifted_value_kr=2.0),
        _record("2026-12-02", boost_active_hours=1, shifted_value_kr=2.0),
    ]
    tips = generate_tips(days, None, min_boost_days=3)
    assert all(tip.category != "boost" for tip in tips)


def test_boost_tip_appears_with_enough_days():
    days = [
        _record("2026-12-01", boost_active_hours=1, shifted_value_kr=2.0),
        _record("2026-12-02", boost_active_hours=2, shifted_value_kr=4.0),
        _record("2026-12-03", boost_active_hours=1, shifted_value_kr=3.0),
        _record("2026-12-04", boost_active_hours=0, shifted_value_kr=0.0),
    ]
    tips = generate_tips(days, None, min_boost_days=3)
    boost_tips = [tip for tip in tips if tip.category == "boost"]
    assert len(boost_tips) == 1
    assert "3 senaste dagarna" in boost_tips[0].text

"""Unit tests for core.nibe.savings_calibration — pure functions, no HA, no
mocking needed. Run with `pytest` from the repo root, same convention as
test_savings.py.
"""

from core.nibe.savings_calibration import (
    DEFAULT_MIN_ACTIVE_SAMPLES,
    DEFAULT_MIN_BASELINE_SAMPLES,
    compare_calibration,
)


def _ts(day: int, hour: int) -> str:
    return f"2026-12-{day:02d}T{hour:02d}:00:00+00:00"


def test_empty_input_returns_all_unqualified_buckets():
    result = compare_calibration(
        [], heat_loss_coefficient_kw_per_c=0.35, assumed_cop=3.0
    )
    assert len(result.buckets) == 24
    assert result.qualifying_hour_count == 0
    assert result.total_observed_avoided_kwh == 0.0
    assert result.total_model_avoided_kwh == 0.0
    assert all(b.baseline_samples == 0 and b.active_samples == 0 for b in result.buckets)


def test_bucket_with_enough_samples_qualifies():
    hourly = [
        (_ts(1, 18), 0.0, 2.0),
        (_ts(2, 18), 0.0, 2.2),
        (_ts(3, 18), -2.0, 1.0),
    ]
    result = compare_calibration(
        hourly, heat_loss_coefficient_kw_per_c=0.35, assumed_cop=3.0
    )
    bucket = next(b for b in result.buckets if b.hour_of_day == 18)
    assert bucket.baseline_samples == 2
    assert bucket.active_samples == 1
    assert bucket.baseline_avg_kwh == 2.1
    assert bucket.active_avg_kwh == 1.0
    assert bucket.observed_avoided_kwh == 2.1 - 1.0
    expected_model = 2.0 * 0.35 / 3.0
    assert bucket.model_avoided_kwh == expected_model
    assert result.qualifying_hour_count == 1
    assert result.total_observed_avoided_kwh == bucket.observed_avoided_kwh
    assert result.total_model_avoided_kwh == expected_model


def test_bucket_below_min_baseline_samples_does_not_qualify():
    hourly = [
        (_ts(1, 9), 0.0, 2.0),  # only one baseline sample, default min is 2
        (_ts(2, 9), -2.0, 1.0),
    ]
    result = compare_calibration(
        hourly, heat_loss_coefficient_kw_per_c=0.35, assumed_cop=3.0
    )
    bucket = next(b for b in result.buckets if b.hour_of_day == 9)
    assert bucket.baseline_samples == 1
    assert bucket.observed_avoided_kwh is None
    assert bucket.model_avoided_kwh is None
    assert result.qualifying_hour_count == 0


def test_bucket_with_no_active_samples_does_not_qualify():
    hourly = [
        (_ts(1, 7), 0.0, 2.0),
        (_ts(2, 7), 0.0, 2.0),
    ]
    result = compare_calibration(
        hourly, heat_loss_coefficient_kw_per_c=0.35, assumed_cop=3.0
    )
    bucket = next(b for b in result.buckets if b.hour_of_day == 7)
    assert bucket.active_samples == 0
    assert bucket.active_avg_kwh is None
    assert bucket.observed_avoided_kwh is None
    assert result.qualifying_hour_count == 0


def test_none_offset_or_kwh_samples_are_skipped():
    hourly = [
        (_ts(1, 12), None, 2.0),
        (_ts(2, 12), 0.0, None),
        (_ts(3, 12), -2.0, None),
    ]
    result = compare_calibration(
        hourly, heat_loss_coefficient_kw_per_c=0.35, assumed_cop=3.0
    )
    bucket = next(b for b in result.buckets if b.hour_of_day == 12)
    assert bucket.baseline_samples == 0
    assert bucket.active_samples == 0


def test_unparseable_timestamp_is_skipped_not_an_error():
    hourly = [("not-a-timestamp", 0.0, 2.0)]
    result = compare_calibration(
        hourly, heat_loss_coefficient_kw_per_c=0.35, assumed_cop=3.0
    )
    assert all(b.baseline_samples == 0 for b in result.buckets)


def test_custom_min_sample_thresholds_are_honored_and_returned():
    hourly = [
        (_ts(1, 5), 0.0, 2.0),
        (_ts(2, 5), -2.0, 1.0),
    ]
    result = compare_calibration(
        hourly,
        heat_loss_coefficient_kw_per_c=0.35,
        assumed_cop=3.0,
        min_baseline_samples=1,
        min_active_samples=1,
    )
    bucket = next(b for b in result.buckets if b.hour_of_day == 5)
    assert bucket.observed_avoided_kwh is not None
    assert result.qualifying_hour_count == 1
    assert result.min_baseline_samples == 1
    assert result.min_active_samples == 1


def test_default_thresholds_match_module_constants():
    result = compare_calibration(
        [], heat_loss_coefficient_kw_per_c=0.35, assumed_cop=3.0
    )
    assert result.min_baseline_samples == DEFAULT_MIN_BASELINE_SAMPLES
    assert result.min_active_samples == DEFAULT_MIN_ACTIVE_SAMPLES


def test_multiple_qualifying_hours_sum_into_totals():
    hourly = [
        (_ts(1, 6), 0.0, 2.0),
        (_ts(2, 6), 0.0, 2.0),
        (_ts(3, 6), -2.0, 1.0),
        (_ts(1, 20), 0.0, 3.0),
        (_ts(2, 20), 0.0, 3.0),
        (_ts(3, 20), -2.0, 2.0),
    ]
    result = compare_calibration(
        hourly, heat_loss_coefficient_kw_per_c=0.35, assumed_cop=3.0
    )
    assert result.qualifying_hour_count == 2
    expected_observed = (2.0 - 1.0) + (3.0 - 2.0)
    assert abs(result.total_observed_avoided_kwh - expected_observed) < 1e-9

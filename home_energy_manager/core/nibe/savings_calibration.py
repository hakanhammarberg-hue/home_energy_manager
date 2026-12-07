"""core.nibe.savings_calibration — "assumed vs. observed" calibration check
for the price-peak-reduction savings model (core/nibe/savings.py).

WHY THIS EXISTS: this is the calibration panel deferred in
claude/dashboard-compaction-and-nibe-savings-forslag.md's Del 2 (built
2026-12-07 as part of the Nibe savings/advisor view). estimate_reduction_
savings' avoided-kWh figure rests on two unmeasured constants
(HEAT_LOSS_COEFFICIENT_KW_PER_C, ASSUMED_COP — first guesses for a normally
insulated villa/F750, not measured for this installation, see savings.py's
own module docstring). This module gives Håkan a way to judge whether those
guesses look roughly right, using data H.E.M. already fetches for the
history charts (core/nibe/history.py's compressor-energy counters) rather
than any new sensor.

METHOD: for each hour-of-day (0-23), pool every sample of that hour seen
across however many days of HA recorder history the caller supplies (~10
days max — HA's own recorder retention ceiling, same limit /api/nibe/
history already lives with) into two buckets: "baseline" (heat_offset_s1
was exactly 0 that hour — a neutral hour, pump running its own normal
curve) and "active" (heat_offset_s1 was negative — the FIFTH LEVER's
reduction was in effect). The difference between the two buckets' average
measured space-heating kWh is an OBSERVED avoided-kWh figure, compared
against what the degree-hour MODEL would have predicted for the same active
samples. This is deliberately NOT proposed as a replacement for the live
degree-hour estimate — too noisy hour-to-hour, and too slow to fetch 10
days of HA history on every dashboard load — just a periodic sanity check,
same framing as the forslag doc's own conclusion.

Each hour-of-day bucket needs its own minimum sample counts before it
"qualifies" into the totals (burden-of-proof convention, same as the rest
of this package) — a bucket with too little data to say anything is still
returned (so the UI can show "not enough data yet" rather than silently
omitting that hour), it just isn't counted in the aggregate comparison.

Pure function, zero I/O — caller (backend/nibe_api.py) assembles the
(timestamp, offset_c, total_kwh) triples from history.py's existing HA
read (the same space-heating-kWh split GET /api/nibe/history already
computes), same "calculation has zero I/O" split as the rest of core/nibe/.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

DEFAULT_MIN_BASELINE_SAMPLES = 2
DEFAULT_MIN_ACTIVE_SAMPLES = 1


@dataclass(frozen=True)
class CalibrationHourBucket:
    """One hour-of-day's pooled comparison.

    baseline_avg_kwh/active_avg_kwh are None whenever that side has zero
    samples (nothing to average). observed_avoided_kwh and
    model_avoided_kwh are both None unless the bucket qualifies (see
    CalibrationResult's min_baseline_samples/min_active_samples) — a
    bucket that doesn't qualify is still included in `buckets` with
    whatever sample counts/averages it does have, just excluded from the
    result's totals.
    """

    hour_of_day: int
    baseline_samples: int
    baseline_avg_kwh: float | None
    active_samples: int
    active_avg_kwh: float | None
    observed_avoided_kwh: float | None
    model_avoided_kwh: float | None


@dataclass(frozen=True)
class CalibrationResult:
    buckets: list[CalibrationHourBucket]
    total_observed_avoided_kwh: float
    total_model_avoided_kwh: float
    qualifying_hour_count: int
    min_baseline_samples: int
    min_active_samples: int


def compare_calibration(
    hourly: list[tuple[str, float | None, float | None]],
    *,
    heat_loss_coefficient_kw_per_c: float,
    assumed_cop: float,
    min_baseline_samples: int = DEFAULT_MIN_BASELINE_SAMPLES,
    min_active_samples: int = DEFAULT_MIN_ACTIVE_SAMPLES,
) -> CalibrationResult:
    """Pool caller-supplied (timestamp, offset_c, total_kwh) samples by
    hour-of-day and compare measured vs. modeled avoided energy.

    hourly: any order, any span, any number of days — bucketed purely by
        the hour-of-day parsed from each timestamp (ISO 8601; a timestamp
        that fails to parse is skipped, not an error for the whole call).
        total_kwh is the hour's measured space-heating energy (same
        total-minus-hot-water split GET /api/nibe/history already
        computes) — None for that hour means "unavailable", same
        None-tolerant convention as estimate_reduction_savings.

    For each hour-of-day with at least `min_baseline_samples` neutral
    samples (offset_c == 0) AND at least `min_active_samples` active
    samples (offset_c < 0, both with a known total_kwh):
        observed_avoided_kwh = baseline_avg_kwh - active_avg_kwh
        model_avoided_kwh = average over that bucket's active samples of
            abs(offset_c) * heat_loss_coefficient_kw_per_c / assumed_cop
    """
    samples: dict[int, dict[str, list[float]]] = {
        hour: {"baseline": [], "active": [], "model": []} for hour in range(24)
    }

    for timestamp, offset_c, total_kwh in hourly:
        if offset_c is None or total_kwh is None:
            continue
        try:
            hour = datetime.fromisoformat(timestamp).hour
        except ValueError:
            continue
        if offset_c == 0:
            samples[hour]["baseline"].append(total_kwh)
        elif offset_c < 0:
            samples[hour]["active"].append(total_kwh)
            samples[hour]["model"].append(
                abs(offset_c) * heat_loss_coefficient_kw_per_c / assumed_cop
            )

    buckets: list[CalibrationHourBucket] = []
    total_observed = 0.0
    total_model = 0.0
    qualifying_hours = 0

    for hour in range(24):
        baseline = samples[hour]["baseline"]
        active = samples[hour]["active"]
        model = samples[hour]["model"]

        baseline_avg = sum(baseline) / len(baseline) if baseline else None
        active_avg = sum(active) / len(active) if active else None
        model_avg = sum(model) / len(model) if model else None

        observed_avoided: float | None = None
        bucket_model_avoided: float | None = None
        qualifies = (
            len(baseline) >= min_baseline_samples
            and len(active) >= min_active_samples
            and baseline_avg is not None
            and active_avg is not None
        )
        if qualifies and baseline_avg is not None and active_avg is not None:
            observed_avoided = baseline_avg - active_avg
            bucket_model_avoided = model_avg if model_avg is not None else 0.0
            total_observed += observed_avoided
            total_model += bucket_model_avoided
            qualifying_hours += 1

        buckets.append(
            CalibrationHourBucket(
                hour_of_day=hour,
                baseline_samples=len(baseline),
                baseline_avg_kwh=baseline_avg,
                active_samples=len(active),
                active_avg_kwh=active_avg,
                observed_avoided_kwh=observed_avoided,
                model_avoided_kwh=bucket_model_avoided,
            )
        )

    return CalibrationResult(
        buckets=buckets,
        total_observed_avoided_kwh=total_observed,
        total_model_avoided_kwh=total_model,
        qualifying_hour_count=qualifying_hours,
        min_baseline_samples=min_baseline_samples,
        min_active_samples=min_active_samples,
    )

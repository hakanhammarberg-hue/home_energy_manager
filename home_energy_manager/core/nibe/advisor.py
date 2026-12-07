"""core.nibe.advisor — short, rule-based text tips for the savings/advisor
view (Fas 9, 2026-12-07).

DELIBERATELY SIMPLE: a handful of narrow, defensible observations computed
from data this package already produces (core/nibe/savings_store.py's
persisted daily records and core/nibe/savings_calibration.py's comparison),
not a general insight engine. Each rule states its own minimum-data bar in
its own docstring/code and simply produces no tip when that bar isn't met —
same burden-of-proof convention as the rest of this codebase (a gate never
triggers, or in this case never speaks, on thin data).

Pure function, zero I/O — caller (backend/nibe_api.py) assembles the inputs
from NibeSavingsStore.load_recent() and compare_calibration()'s result.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_cls

from core.nibe.savings_calibration import CalibrationResult
from core.nibe.savings_store import DailyNibeSavingsRecord

# Monday=0 .. Sunday=6, matching datetime.date.weekday()'s own convention.
_WEEKDAY_NAMES_SV = [
    "måndagar",
    "tisdagar",
    "onsdagar",
    "torsdagar",
    "fredagar",
    "lördagar",
    "söndagar",
]

# Two full weeks, so every weekday has been seen at least twice before this
# tip claims one is "best" — a single occurrence could just be one unusually
# cold or expensive day, not a real pattern.
DEFAULT_MIN_DAYS_FOR_WEEKDAY_TIP = 14

# A calibration comparison needs a few independent hour-of-day buckets
# before the aggregate ratio means anything — one qualifying hour could be
# pure noise.
DEFAULT_MIN_CALIBRATION_HOURS = 3

# The boost-usage tip needs a few days with any boost activity at all,
# otherwise an average over 1-2 days is just that day's price shape, not a
# usage pattern.
DEFAULT_MIN_BOOST_DAYS = 3


@dataclass(frozen=True)
class AdvisorTip:
    text: str
    category: str  # "trend" | "calibration" | "boost"


def generate_tips(
    recent_days: list[DailyNibeSavingsRecord],
    calibration: CalibrationResult | None,
    *,
    min_days_for_weekday_tip: int = DEFAULT_MIN_DAYS_FOR_WEEKDAY_TIP,
    min_calibration_hours: int = DEFAULT_MIN_CALIBRATION_HOURS,
    min_boost_days: int = DEFAULT_MIN_BOOST_DAYS,
) -> list[AdvisorTip]:
    tips: list[AdvisorTip] = []

    # Tip 1: which weekday the reduction lever has saved the most on average
    # — needs enough persisted days to have seen each weekday at least
    # twice (see DEFAULT_MIN_DAYS_FOR_WEEKDAY_TIP).
    if len(recent_days) >= min_days_for_weekday_tip:
        totals_by_weekday: dict[int, list[float]] = {i: [] for i in range(7)}
        for record in recent_days:
            try:
                weekday = date_cls.fromisoformat(record.date).weekday()
            except ValueError:
                continue
            totals_by_weekday[weekday].append(record.total_savings_kr)

        averages = {
            weekday: sum(values) / len(values)
            for weekday, values in totals_by_weekday.items()
            if values
        }
        if averages:
            best_weekday = max(averages, key=lambda weekday: averages[weekday])
            if averages[best_weekday] > 0:
                tips.append(
                    AdvisorTip(
                        text=(
                            f"Nibe har sparat mest i snitt på "
                            f"{_WEEKDAY_NAMES_SV[best_weekday]} den senaste "
                            f"perioden (~{averages[best_weekday]:.1f} kr/dag, "
                            "uppskattat)."
                        ),
                        category="trend",
                    )
                )

    # Tip 2: calibration verdict — needs a few qualifying hour-of-day
    # buckets before the observed/model ratio means anything (see
    # DEFAULT_MIN_CALIBRATION_HOURS).
    if (
        calibration is not None
        and calibration.qualifying_hour_count >= min_calibration_hours
        and calibration.total_model_avoided_kwh > 0
    ):
        ratio = calibration.total_observed_avoided_kwh / calibration.total_model_avoided_kwh
        if ratio > 1.3:
            verdict = "verkar UNDERSKATTA den uppmätta besparingen"
        elif ratio < 0.7:
            verdict = "verkar ÖVERSKATTA den uppmätta besparingen"
        else:
            verdict = "stämmer rimligt väl med den uppmätta besparingen"
        tips.append(
            AdvisorTip(
                text=(
                    f"Besparingsmodellen {verdict} (modell: "
                    f"{calibration.total_model_avoided_kwh:.2f} kWh, uppmätt: "
                    f"{calibration.total_observed_avoided_kwh:.2f} kWh, baserat på "
                    f"{calibration.qualifying_hour_count} jämförbara timmar på dygnet)."
                ),
                category="calibration",
            )
        )

    # Tip 3: boost-lever usage trend — needs a few days with any boost
    # activity at all (see DEFAULT_MIN_BOOST_DAYS).
    boost_days = [record for record in recent_days if record.boost_active_hours > 0]
    if len(boost_days) >= min_boost_days:
        avg_shift_kr = sum(
            record.total_shifted_value_kr for record in boost_days
        ) / len(boost_days)
        tips.append(
            AdvisorTip(
                text=(
                    "Boost-spakarna (sol/billigt pris/pristopp-förvärmning) har "
                    f"flyttat i snitt {avg_shift_kr:.1f} kr/dag (uppskattat) till "
                    f"billigare timmar de {len(boost_days)} senaste dagarna med "
                    "sådan aktivitet."
                ),
                category="boost",
            )
        )

    return tips

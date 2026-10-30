"""core.zaptec.scheduler — the price/SOC/solar gate for EV charging.

STATUS: Fas 5a (2026-08-31), revised Fas 5d (2026-10-30) to a three-tier SOC
model. Pure decision function only — no HA calls, no ZaptecController calls,
no polling loop live here (that's backend/app.py's _poll_ev_charging, a gate
that runs BEFORE core.governor.peak_governor.decide() in the same 30s poll
loop — see that function's docstring for why gate-before, not merge).

FAS 5D REVISION (2026-10-30) — WHY THE SINGLE CAP BECAME THREE TIERS
    The original single-cap design (rule 1/2 below, Fas 5a) meant the car
    would NEVER charge unconditionally — even at a low SOC, charging below
    the cap still required today's price to be in the cheaper half (rule 5).
    Håkan's own words, reacting to the car sitting at 77.5% unable to charge
    while the sun was out and the price was merely average: "Elbilen ska
    alltid kunna laddas till 100% om förutsättningarna är de rätta... Upp
    till 40% oavsett priser/solel, upp till 75% med de goda förutsättningar,
    upp till 100% endast om elen är gratis eller väldigt billig." That is
    the three tiers below, verbatim:

    TIER 1 — FLOOR (SOC < floor_soc_cap_percent, default 40%):
        Charge unconditionally. No price or solar check at all — this is a
        basic-range guarantee, not a scheduling decision. Matches the "upp
        till 40% oavsett priser/solel" rule exactly.
    TIER 2 — MID (floor_soc_cap_percent <= SOC < mid_soc_cap_percent,
             default 75%):
        Charge under "good conditions" — today's cheaper half (
        cheap_price_percentile, default 0.5, same meaning/default as the
        original single-cap design's below-cap rule) OR a solar surplus
        that would otherwise be exported (min_solar_surplus_kw). Either
        condition alone is enough — this is an OR, not an AND.
    TIER 3 — TOP (mid_soc_cap_percent <= SOC < 100):
        Charge only when electricity is "free or very cheap" — today's
        cheapest slice (very_cheap_price_percentile, default 0.15, a
        narrower slice than tier 2's 0.5 — THIS DEFAULT IS A PROPOSED
        STARTING POINT, not a value Håkan has confirmed, same "flag the
        guess" convention as every other unconfirmed default in this
        codebase, e.g. core/nibe/decision.py's degree_minutes_floor), OR an
        absolute low/negative price (low_price_threshold_ore, same meaning
        as before) OR a solar surplus — solar is also "gratis" by Håkan's
        own framing ("om elen är gratis eller väldigt billig" — solar
        satisfies "gratis" directly), so the same solar check that gates
        tier 2 also satisfies tier 3; there's no separate, stricter solar
        threshold for the top tier.
    ABOVE 100%: nothing to do ("already_full") — SOC readings essentially
        never land exactly on 100, but guarding it keeps the tier
        comparisons (`<`) simple and total rather than needing a `<=` edge
        case at the boundary.

    soc_cap_percent/DEFAULT_SOC_CAP_PERCENT (the Fas 5a single cap) are
    GONE, not kept as a dormant alias — there is no single number that
    means the same thing anymore, so keeping the old name would silently
    mean something different were it reused. settings_store.py migrates
    the old value forward into mid_soc_cap_percent (Håkan's existing 60%
    becomes the new mid-tier ceiling, not discarded as a guess the way
    nibe.effektvakt_max_power_kw's actual guess was retired in punkt 36 —
    60% was his real, deliberately configured number, just for the wrong
    concept now).

THE RULES THIS ENCODES THAT ARE UNCHANGED SINCE FAS 5A
    - A manual override lifts the cap to 100% for the rest of the current
      plugged-in session only (confirmed one-shot-per-session, 2026-08-30).
      Checked BEFORE the tier logic now (it used to live inside the
      above-cap branch only, since Fas 5a had just the one cap) — an
      override means "ignore every tier", not "ignore tier 3 specifically".
    - Never battery -> EV: if the home battery is discharging right now, EV
      charging is blocked outright, regardless of price, solar, or tier.
      Hard block, checked first — see _decide_plugged_in below.

WHY MISSING DATA RESOLVES DIFFERENTLY BY TIER
    Tier 1 needs no price/solar data at all — it's unconditional, so a
    missing price feed or solar reading simply never comes up.
    Tiers 2/3 keep Fas 5a's original above-cap reasoning: the tier's own
    ceiling is the existing, already-in-force state; cheap price and solar
    surplus are exceptions that open it further, and the burden of proof is
    on the exception. So missing solar or price data in tier 2/3 does NOT
    produce "no_data" — it just means neither exception is proven yet, and
    the tier's ceiling holds (charging_allowed=False), the same fail-closed
    shape peak_governor uses when it can't confirm a restore is safe.

Bekräftade riktiga entiteter i Håkans HA-instans, bilen "EV3":
    sensor.ev3_ev_battery_level    — bilens SOC i %, motsvarar ev_soc_percent
    binary_sensor.ev3_ev_battery_plug   — inkopplad/ej, motsvarar plug_connected
    button.ev3_force_refresh       — manuell refresh av integrationen
    solar_surplus_kw kommer från sensor.garage_solaxgrowatt_inverter_total_export_power
    (export till nätet just nu, se backend/app.py:s _poll_ev_charging) — inte
    en separat PV-minus-last-beräkning.
"""

from dataclasses import dataclass

DEFAULT_FLOOR_SOC_CAP_PERCENT = 40.0
DEFAULT_MID_SOC_CAP_PERCENT = 75.0
DEFAULT_LOW_PRICE_THRESHOLD_ORE = 0.0  # öre/kWh — negative or zero spot price, "free"
DEFAULT_CHEAP_PRICE_PERCENTILE = 0.5  # tier 2 "good conditions" — cheaper half of today
DEFAULT_VERY_CHEAP_PRICE_PERCENTILE = 0.15  # tier 3 "very cheap" — proposed, unconfirmed
DEFAULT_MIN_SOLAR_SURPLUS_KW = 0.0


@dataclass(frozen=True)
class SchedulerDecision:
    """Whether EV charging may happen at all right now.

    This is a gate, not a power-level decision — when charging_allowed is
    True, the caller (backend/app.py's _poll_ev_charging) proceeds to
    core.governor.peak_governor.decide() to work out how much current is
    safe. When it's False, the caller pauses/keeps-paused the session
    without asking peak_governor. When it's None, there isn't enough data
    to say either way, and the caller must not change anything this cycle
    — same "don't touch on no_data" contract as GovernorDecision.
    """

    status: str
    # "no_data" | "not_plugged_in" | "blocked_battery_discharging"
    # | "already_full" | "allowed_override" | "allowed_floor_unconditional"
    # | "allowed_mid_cheap_price" | "allowed_mid_solar_surplus"
    # | "blocked_mid_tier_waiting" | "allowed_top_cheap_price"
    # | "allowed_top_solar_surplus" | "blocked_top_tier_waiting"
    charging_allowed: bool | None
    override_should_reset: bool
    reason: str
    # Set only on "allowed_mid_solar_surplus"/"allowed_top_solar_surplus" —
    # the live solar_surplus_kw that justified this tick's decision, so the
    # caller (peak_governor layer) can size Zaptec's current to what the
    # sun is actually giving instead of jumping straight to the configured
    # max current. None on every other status, including when charging is
    # allowed for a price reason — a price-based allowance has no natural
    # power ceiling of its own, so the caller uses its normal max current.
    solar_surplus_kw: float | None = None


def decide(
    *,
    ev_soc_percent: float | None,
    plug_connected: bool | None,
    was_plug_connected: bool | None,
    override_requested: bool,
    battery_discharging: bool | None,
    solar_surplus_kw: float | None,
    spot_price_ore_per_kwh: float | None,
    today_prices_ore_per_kwh: list[float] | None = None,
    floor_soc_cap_percent: float = DEFAULT_FLOOR_SOC_CAP_PERCENT,
    mid_soc_cap_percent: float = DEFAULT_MID_SOC_CAP_PERCENT,
    low_price_threshold_ore: float = DEFAULT_LOW_PRICE_THRESHOLD_ORE,
    cheap_price_percentile: float = DEFAULT_CHEAP_PRICE_PERCENTILE,
    very_cheap_price_percentile: float = DEFAULT_VERY_CHEAP_PRICE_PERCENTILE,
    min_solar_surplus_kw: float = DEFAULT_MIN_SOLAR_SURPLUS_KW,
) -> SchedulerDecision:
    """Decide whether EV charging may run this cycle.

    Pure function — no I/O anywhere in here. The caller reads
    ev_soc_percent/plug_connected/battery_discharging (from HA sensors),
    solar_surplus_kw/spot_price/today_prices (from the price+solar
    readings core.bess already has), was_plug_connected and
    override_requested (from whatever small piece of state _poll_ev_charging
    keeps between polls), and applies whatever comes back.

    override_should_reset tells the caller a new plugged-in session just
    started (plug_connected is True and wasn't already known True — False
    or None both count, so a first poll after a restart doesn't trust a
    leftover flag either) and any stored override_requested flag should be
    cleared to False now — this function always treats the override as
    inactive for the cycle where that edge is detected, whatever
    override_requested says, since the caller hasn't had a chance to
    persist the reset yet.
    """
    override_should_reset = plug_connected is True and was_plug_connected is not True
    effective_override = override_requested and not override_should_reset

    if plug_connected is None:
        return SchedulerDecision(
            status="no_data",
            charging_allowed=None,
            override_should_reset=override_should_reset,
            reason="plug status unavailable",
        )

    if plug_connected is False:
        return SchedulerDecision(
            status="not_plugged_in",
            charging_allowed=None,
            override_should_reset=override_should_reset,
            reason="no car plugged in, nothing to schedule",
        )

    return _decide_plugged_in(
        ev_soc_percent=ev_soc_percent,
        battery_discharging=battery_discharging,
        effective_override=effective_override,
        override_should_reset=override_should_reset,
        solar_surplus_kw=solar_surplus_kw,
        spot_price_ore_per_kwh=spot_price_ore_per_kwh,
        today_prices_ore_per_kwh=today_prices_ore_per_kwh,
        floor_soc_cap_percent=floor_soc_cap_percent,
        mid_soc_cap_percent=mid_soc_cap_percent,
        low_price_threshold_ore=low_price_threshold_ore,
        cheap_price_percentile=cheap_price_percentile,
        very_cheap_price_percentile=very_cheap_price_percentile,
        min_solar_surplus_kw=min_solar_surplus_kw,
    )


def _decide_plugged_in(
    *,
    ev_soc_percent: float | None,
    battery_discharging: bool | None,
    effective_override: bool,
    override_should_reset: bool,
    solar_surplus_kw: float | None,
    spot_price_ore_per_kwh: float | None,
    today_prices_ore_per_kwh: list[float] | None,
    floor_soc_cap_percent: float,
    mid_soc_cap_percent: float,
    low_price_threshold_ore: float,
    cheap_price_percentile: float,
    very_cheap_price_percentile: float,
    min_solar_surplus_kw: float,
) -> SchedulerDecision:
    if ev_soc_percent is None or battery_discharging is None:
        return SchedulerDecision(
            status="no_data",
            charging_allowed=None,
            override_should_reset=override_should_reset,
            reason="EV SOC or battery-discharging reading unavailable",
        )

    # Rule — hard block, checked first, overrides everything below it.
    if battery_discharging:
        return SchedulerDecision(
            status="blocked_battery_discharging",
            charging_allowed=False,
            override_should_reset=override_should_reset,
            reason="home battery is discharging right now — never battery -> EV",
        )

    # Override — checked before any tier, so it lifts ALL of them, not just
    # whichever tier the car happens to be sitting in right now.
    if effective_override:
        return SchedulerDecision(
            status="allowed_override",
            charging_allowed=True,
            override_should_reset=override_should_reset,
            reason="manual override active for this session — cap lifted to 100%",
        )

    if ev_soc_percent >= 100:
        return SchedulerDecision(
            status="already_full",
            charging_allowed=False,
            override_should_reset=override_should_reset,
            reason="EV SOC already at/above 100% — nothing to charge",
        )

    if ev_soc_percent < floor_soc_cap_percent:
        return SchedulerDecision(
            status="allowed_floor_unconditional",
            charging_allowed=True,
            override_should_reset=override_should_reset,
            reason=(
                f"SOC {ev_soc_percent:.1f}% below floor "
                f"{floor_soc_cap_percent:.0f}% — charging unconditionally, "
                "no price/solar check"
            ),
        )

    if ev_soc_percent < mid_soc_cap_percent:
        return _decide_tier(
            tier_label="mid",
            price_percentile=cheap_price_percentile,
            solar_surplus_kw=solar_surplus_kw,
            spot_price_ore_per_kwh=spot_price_ore_per_kwh,
            today_prices_ore_per_kwh=today_prices_ore_per_kwh,
            low_price_threshold_ore=low_price_threshold_ore,
            min_solar_surplus_kw=min_solar_surplus_kw,
            override_should_reset=override_should_reset,
            tier_description=(
                f"SOC {ev_soc_percent:.1f}% in mid tier "
                f"[{floor_soc_cap_percent:.0f}-{mid_soc_cap_percent:.0f}%)"
            ),
        )

    return _decide_tier(
        tier_label="top",
        price_percentile=very_cheap_price_percentile,
        solar_surplus_kw=solar_surplus_kw,
        spot_price_ore_per_kwh=spot_price_ore_per_kwh,
        today_prices_ore_per_kwh=today_prices_ore_per_kwh,
        low_price_threshold_ore=low_price_threshold_ore,
        min_solar_surplus_kw=min_solar_surplus_kw,
        override_should_reset=override_should_reset,
        tier_description=f"SOC {ev_soc_percent:.1f}% in top tier [{mid_soc_cap_percent:.0f}-100%)",
    )


def _decide_tier(
    *,
    tier_label: str,
    price_percentile: float,
    solar_surplus_kw: float | None,
    spot_price_ore_per_kwh: float | None,
    today_prices_ore_per_kwh: list[float] | None,
    low_price_threshold_ore: float,
    min_solar_surplus_kw: float,
    override_should_reset: bool,
    tier_description: str,
) -> SchedulerDecision:
    """Shared "good/very-cheap conditions" check for tiers 2 and 3.

    Both tiers ask the same two questions — is there solar surplus, or is
    the price cheap enough (either in today's percentile ranking, or an
    absolute near-zero/negative price)? Only the percentile threshold
    differs (cheap_price_percentile for mid, very_cheap_price_percentile
    for top) — the absolute low_price_threshold_ore check and the solar
    check are identical for both, since a literally free/negative price or
    a genuine solar surplus satisfies "good conditions" AND "very cheap or
    free" at once.

    Solar is checked first and, if it's what justifies the decision, is
    carried on the returned SchedulerDecision.solar_surplus_kw so the
    caller can size Zaptec's current to the actual surplus instead of the
    configured max current — see that field's own docstring.
    """
    if solar_surplus_kw is not None and solar_surplus_kw > min_solar_surplus_kw:
        return SchedulerDecision(
            status=f"allowed_{tier_label}_solar_surplus",
            charging_allowed=True,
            override_should_reset=override_should_reset,
            reason=(
                f"{tier_description}, but {solar_surplus_kw:.2f}kW solar "
                "surplus would otherwise be exported"
            ),
            solar_surplus_kw=solar_surplus_kw,
        )

    if (
        spot_price_ore_per_kwh is not None
        and spot_price_ore_per_kwh <= low_price_threshold_ore
    ):
        return SchedulerDecision(
            status=f"allowed_{tier_label}_cheap_price",
            charging_allowed=True,
            override_should_reset=override_should_reset,
            reason=(
                f"{tier_description}, spot price {spot_price_ore_per_kwh:.1f} "
                f"öre <= {low_price_threshold_ore:.1f} öre (free/negative)"
            ),
        )

    if spot_price_ore_per_kwh is not None and today_prices_ore_per_kwh:
        threshold = _percentile(today_prices_ore_per_kwh, price_percentile)
        if spot_price_ore_per_kwh <= threshold:
            return SchedulerDecision(
                status=f"allowed_{tier_label}_cheap_price",
                charging_allowed=True,
                override_should_reset=override_should_reset,
                reason=(
                    f"{tier_description}, price {spot_price_ore_per_kwh:.1f} öre "
                    f"<= {threshold:.1f} öre (cheapest {price_percentile:.0%} "
                    "of today)"
                ),
            )

    return SchedulerDecision(
        status=f"blocked_{tier_label}_tier_waiting",
        charging_allowed=False,
        override_should_reset=override_should_reset,
        reason=f"{tier_description}, no solar surplus or cheap-price exception proven",
    )


def _percentile(values: list[float], percentile: float) -> float:
    """Value at `percentile` (0..1) of `values`, nearest-rank on the sorted list."""
    ordered = sorted(values)
    index = round(percentile * (len(ordered) - 1))
    return ordered[index]

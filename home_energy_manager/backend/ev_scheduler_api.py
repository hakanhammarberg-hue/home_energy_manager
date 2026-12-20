"""API endpoint(s) for core.zaptec.scheduler — the EV price/SOC/solar gate.

Same reasoning as governor_api.py for being its own small file, and the same
zero-I/O contract: never touches Home Assistant directly. It only reflects
settings_store (ev_scheduler.*) and BESSController.ev_scheduler_last_decision
— whatever the background poll (app.py's _poll_ev_charging, every 30s) most
recently decided and acted on. Recomputing a fresh decision here instead
would mean the dashboard could show a hypothetical outcome that was never
actually applied (see governor_api.py's docstring — same argument).

POST /api/ev-scheduler/override is the one write this router does, and it's
deliberately narrow: it only ever sets override_requested=True. Everything
else about the override (when it takes effect, when it's ignored as stale,
when it resets) is core.zaptec.scheduler.decide()'s and app.py's
_poll_ev_charging's job, not this endpoint's.

GET /api/ev-scheduler/live (Elbil-sidan, 2026-12-20) is this router's one
deliberate exception to the zero-I/O rule above, same reasoning and same
pairing as GET /api/nibe/live: the "Drift just nu" section of the new
Elbil page needs per-phase current/voltage, session energy, and charger
status that no 30s poll already caches — see core/zaptec/live.py's own
docstring for the full reasoning.
"""

from typing import Any

from fastapi import APIRouter
from loguru import logger

from core.zaptec.live import fetch_live_snapshot

router = APIRouter()


def _status_payload(bess_controller: Any) -> dict:
    """Shared response shape for both endpoints below, so the override
    button's response can update the UI immediately without a second
    round-trip to GET /api/ev-scheduler/status."""
    try:
        settings = bess_controller.settings_store.get_section("ev_scheduler")
    except Exception as e:
        logger.error(f"Error reading ev_scheduler settings: {e}")
        settings = {}

    decision = bess_controller.ev_scheduler_last_decision

    return {
        "enabled": settings.get("enabled", False),
        "evSocPercent": getattr(bess_controller, "ev_scheduler_last_ev_soc_percent", None),
        # Fas 5d (2026-10-30): the old single socCapPercent is gone — see
        # core/zaptec/scheduler.py's module docstring for the three-tier
        # model these two replace it with.
        "floorSocCapPercent": settings.get("floor_soc_cap_percent"),
        "midSocCapPercent": settings.get("mid_soc_cap_percent"),
        "lowPriceThresholdOre": settings.get("low_price_threshold_ore"),
        "cheapPricePercentile": settings.get("cheap_price_percentile"),
        "veryCheapPricePercentile": settings.get("very_cheap_price_percentile"),
        "minSolarSurplusKw": settings.get("min_solar_surplus_kw"),
        "overrideRequested": settings.get("override_requested", False),
        "status": decision.status if decision is not None else None,
        "chargingAllowed": decision.charging_allowed if decision is not None else None,
        "reason": decision.reason if decision is not None else None,
        "solarSurplusKw": decision.solar_surplus_kw if decision is not None else None,
        # Added 2026-09-29: ground truth independent of `enabled`/`status`/
        # `chargingAllowed` above (which are all about whether THIS APP is
        # gating charging) — see app.py's _poll_ev_charging for why these
        # three are read every tick regardless of the ev_scheduler feature
        # toggle. FIXED 2026-10-05: this was the car's own kia_uvo flag
        # (binary_sensor.ev3_ev_battery_charge), which fed the dashboard's
        # "Zaptec Go 2" tile despite being a different vendor/device than
        # the charger that tile is named and pictured after. Now sourced
        # from binary_sensor.ev_laddar_zaptec — the charger's own session
        # state — so this field means what the tile says it means. See
        # app.py's ZAPTEC_CHARGING_ACTIVE_ENTITY comment for the full story.
        "chargingActive": getattr(bess_controller, "ev_last_charging_active", None),
        "estimatedChargeDurationMin": getattr(
            bess_controller, "ev_last_charge_duration_min", None
        ),
        # Added 2026-09-30: the Zaptec charger's own measured output (kW),
        # same always-on-fact treatment as chargingActive/
        # estimatedChargeDurationMin above — see app.py's
        # EV_CHARGING_POWER_ENTITY comment for why this is the charger's
        # reading, not the car's.
        "chargingPowerKw": getattr(bess_controller, "ev_last_charging_power_kw", None),
    }


@router.get("/api/ev-scheduler/status")
async def get_ev_scheduler_status() -> dict:
    """Return the EV scheduler's current settings and last decision.

    ``status``/``chargingAllowed``/``reason`` are null whenever the
    scheduler is disabled (the price/solar charging automation itself,
    not just this endpoint) or hasn't ticked yet since startup. That's a
    normal state, not an error — same as governor_api.py's equivalent
    fields.

    ``evSocPercent``/``chargingActive``/``estimatedChargeDurationMin``/
    ``chargingPowerKw`` are different: they're the car's/charger's own
    reported facts, read every 30s tick regardless of whether the scheduler
    feature is enabled (see app.py's _poll_ev_charging) — only null before
    the very first tick since startup, or if the car/charger itself hasn't
    reported that field.
    """
    from app import bess_controller

    return _status_payload(bess_controller)


@router.post("/api/ev-scheduler/override")
async def request_ev_scheduler_override() -> dict:
    """Request the one-shot cap override for the current charging session.

    Sets ev_scheduler.override_requested=True in settings_store. The next
    poll tick (_poll_ev_charging) either honors it — if a session is
    already in progress — or, if a fresh plug-in edge is detected that
    same tick, treats it as stale and resets it right back to False (see
    core/zaptec/scheduler.py's override_should_reset). This endpoint does
    not attempt to tell those two cases apart; it only ever requests.
    """
    from app import bess_controller

    settings = bess_controller.settings_store.get_section("ev_scheduler")
    settings["override_requested"] = True
    bess_controller.settings_store.save_section("ev_scheduler", settings)

    return _status_payload(bess_controller)


@router.get("/api/ev-scheduler/live")
async def get_ev_scheduler_live() -> dict:
    """Real-time snapshot for the Elbil page's "Drift just nu" section: the
    same settings/last-decision payload GET /api/ev-scheduler/status
    returns, plus a fresh, uncached `live` read of the charger's per-phase
    current/voltage, charging power, this session's energy, assigned
    current, status text, and internal temperature straight from Home
    Assistant.

    `live` is `{}` whenever Home Assistant can't be reached at all (a
    partial read still returns whatever succeeded) — same empty-on-failure
    convention as GET /api/nibe/live's `live`.
    """
    from app import bess_controller

    payload = _status_payload(bess_controller)
    controller = bess_controller.zaptec_controller
    payload["live"] = fetch_live_snapshot(controller.base_url, controller.headers)
    return payload

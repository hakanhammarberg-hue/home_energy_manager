"""
Main application entry point for the BESS management system.
"""

import json
import os
import threading
import time
import traceback
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import log_config as _  # noqa: F401
import requests

# Import endpoints router
from api import router as endpoints_router
from api_conversion import build_system_settings
from apscheduler.events import EVENT_JOB_MISSED
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from battery_override_api import router as battery_override_router
from diagnostics_api import router as diagnostics_router
from ev_scheduler_api import router as ev_scheduler_router
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from governor_api import router as governor_router
from hardware_api import router as hardware_router
from loguru import logger
from nibe_api import compute_todays_nibe_estimates
from nibe_api import router as nibe_router
from perific_api import router as perific_router
from zaptec_history_api import router as zaptec_history_router

# Import BESS system modules
from core.bess import battery_override, time_utils
from core.bess.battery_system_manager import BatterySystemManager
from core.bess.exceptions import PriceDataUnavailableError
from core.bess.ha_api_controller import HomeAssistantAPIController
from core.bess.settings_store import SettingsStore
from core.governor import peak_governor
from core.monitoring import staleness_watchdog
from core.nibe import decision as nibe_decision
from core.nibe.controller import (
    DHW_COMFORT_MODE_ECONOMY,
    DHW_COMFORT_MODE_LUXURY,
    DHW_COMFORT_MODE_NORMAL,
    NibeController,
)
from core.nibe.dhw_draw_pattern import (
    DEFAULT_MIN_DRAW_DROP_C,
    predict_next_draw_hour,
    update_draw_pattern,
)
from core.nibe.dhw_draw_pattern_store import DhwDrawPatternStore
from core.nibe.savings_store import DailyNibeSavingsRecord, NibeSavingsStore
from core.perific.reader import PerificReader
from core.zaptec import scheduler as ev_scheduler
from core.zaptec.controller import ZaptecController

# Fas 2 stopgap: no Perific settings tab exists yet (that's later UI work,
# same as the checklist-vs-UI tradeoff explained for Zaptec/Nibe), so the
# one entity this app needs is a constant here rather than something read
# from SettingsStore. Confirmed live against Håkan's HA instance 2026-08-29.
PERIFIC_POWER_TOTAL_ENTITY = "sensor.perific_one_perific_perific_one_power_total"

# Fas 11 (2026-12-19): independent copy of core/nibe/live.py's own
# COMPR_POWER_ENTITY, for the staleness watchdog below — same "two read
# paths, two independent copies" precedent NIBE_INDOOR_TEMP_ENTITY/
# NIBE_DHW_TANK_TEMP_ENTITY already set further down this file, rather than
# importing core.nibe.live for one constant.
NIBE_COMPR_POWER_ENTITY = "sensor.compr_in_power_43141"

# Fas 11 (2026-12-19): default watch list for the staleness watchdog — see
# core/monitoring/staleness_watchdog.py's own module docstring for the
# seven-week Perific cloud outage that motivated this (the entity kept
# reporting a bit-for-bit frozen reading without ever going
# "unavailable", so nothing else in this app or in HA's own availability
# model would have caught it). Deliberately a short, conservative starting
# list rather than every sensor this app reads — more can be added here as
# other silent-staleness incidents are found, same "flag the gap, extend
# later" precedent as every other known-incomplete list in this app (e.g.
# core/governor/peak_governor.py's own watchdog-gap discussion).
#
# Perific's household power has no legitimate "stuck at exactly zero for
# hours" state (a home never draws literally 0W for hours), so it is
# never zero-exempted. Nibe's compressor power sits at 0.0kW for long,
# perfectly normal stretches whenever there's no heat demand — that one IS
# zero-exempted (ignore_when_zero=True), so an idle compressor is never
# mistaken for a frozen data feed.
STALENESS_WATCHED_SENSORS = [
    staleness_watchdog.WatchedSensor(
        entity_id=PERIFIC_POWER_TOTAL_ENTITY,
        label="Perific — hushållets eleffekt",
        max_staleness_hours=4.0,
    ),
    staleness_watchdog.WatchedSensor(
        entity_id=NIBE_COMPR_POWER_ENTITY,
        label="Nibe F750 — kompressoreffekt",
        max_staleness_hours=4.0,
        ignore_when_zero=True,
    ),
]

# Fas 3a: same stopgap as Perific above — no Zaptec settings tab yet, so
# these are constants. Confirmed live against Håkan's HA instance 2026-08-29;
# see core/zaptec/__init__.py for what each entity does.
ZAPTEC_AVAILABLE_CURRENT_ENTITY = "number.gpn049831_max_laddstrom"
ZAPTEC_CHARGING_SWITCH_ENTITY = "switch.gpn049831_laddar"

# Fas 5b: same stopgap as above, for the EV's OWN telemetry — a different HA
# integration (kia_uvo) than Zaptec's, so these aren't read through
# ZaptecController (see core/zaptec/scheduler.py's docstring for why).
# Confirmed live against Håkan's HA instance 2026-08-31, the day he switched
# cars — replaces the earlier (now-deleted) Kia Niro entities.
EV_SOC_ENTITY = "sensor.ev3_ev_battery_level"
EV_PLUG_ENTITY = "binary_sensor.ev3_ev_battery_plug"

# Added 2026-09-29 for the dashboard's "when will Kian be full" ask.
# EV_CHARGE_DURATION_ENTITY is kia_uvo's own "Estimated Charge Duration"
# (minutes, via the currently connected charger) — the car's own BMS
# estimate of time-to-target, which already accounts for charge-curve
# tapering near full and isn't something worth re-deriving from
# power/capacity here.
EV_CHARGE_DURATION_ENTITY = "sensor.ev3_estimated_charge_duration"

# FIXED 2026-10-05 — was binary_sensor.ev3_ev_battery_charge (the car's own
# kia_uvo is-actually-charging flag). That's wrong for this field's actual
# consumer: the dashboard's "Zaptec Go 2" tile (CompactStatusRow.tsx),
# which is titled and imaged as the CHARGER, not the car. The car's own
# flag and the charger's own session state are independent (different
# vendors/integrations, different poll cadence) and can briefly disagree —
# exactly the same class of bug already found and fixed once in this
# project for discharge_inhibit (see git history, 2026-09-27): a raw
# enum-valued sensor (sensor.gpn049831_laddstatus, values like
# "connected_charging"/"disconnected") compared against the literal string
# "on" never actually matches. binary_sensor.ev_laddar_zaptec is the
# existing HA template helper that already does that comparison correctly
# ({{ states('sensor.gpn049831_laddstatus') == 'connected_charging' }},
# device_class battery_charging) — confirmed live 2026-10-05, state "on"
# while a charging session is active. Using it here instead of either the
# car's flag or a second ad-hoc comparison keeps exactly one place in HA
# that encodes "is the Zaptec actually charging".
ZAPTEC_CHARGING_ACTIVE_ENTITY = "binary_sensor.ev_laddar_zaptec"

# Added 2026-09-30 for the compact dashboard row's "is it actually charging,
# and at what power" ask (Håkan: "Laddningsrutan för elbil kan berätta om
# laddning pågår eller ej och med vilken effekt"). This is the Zaptec
# charger's OWN measured output (kW), not the car's — same charger device as
# ZAPTEC_AVAILABLE_CURRENT_ENTITY/ZAPTEC_CHARGING_SWITCH_ENTITY above, so it
# reads 0.0 (not None/unavailable) whenever the charger is idle/disconnected,
# which _to_float already handles correctly. Confirmed live against Håkan's
# HA instance 2026-09-30 (sensor.gpn049831_laddeffekt).
EV_CHARGING_POWER_ENTITY = "sensor.gpn049831_laddeffekt"

# Fas 4a: same stopgap as Perific/Zaptec above — no Nibe settings tab yet.
# Confirmed live against Håkan's HA instance (2026-09 conversation), device
# area "Tvättstuga", nibe_heatpump integration via the LilyGO/ESPHome UDP
# gateway. See core/nibe/__init__.py for the full entity catalog.
#
# REVISED 2026-09-22: the heating lever was originally switch.sg_ready_*,
# pivoted away after live investigation found true SG Ready needs two
# physical relay-driven AUX inputs Håkan doesn't have wired — see
# core/nibe/decision.py's MECHANISM CHOICE section for the full story.
# Now targets the curve-offset register directly. Both entities' registry
# entries were disabled_by="integration" by default; enabled + the
# nibe_heatpump config entry reloaded 2026-09-22 to bring them live.
# Still open: no watchdog yet, blocking this running with demo_mode off.
NIBE_HEAT_OFFSET_ENTITY = "number.heat_offset_s1_47011"
NIBE_DHW_COMFORT_MODE_ENTITY = "select.hot_water_comfort_mode_47041"

# Added 2026-10-05 — the pump's own "effektvakt" (power-guard) registers.
# Both were disabled_by="integration" (never enabled before); enabled + the
# nibe_heatpump config entry reloaded 2026-10-05, same pattern as every
# other register above. Confirmed "unavailable" that day (effektvakt never
# turned on at the pump's own panel); confirmed turned ON since 2026-10-06
# (3.0kW/20A). See core/nibe/controller.py's EFFEKTVAKT tier and
# core/bess/settings_store.py's nibe.effektvakt_baseline_kw/
# effektvakt_floor_kw comment for the full story. Now actually read/written
# by _poll_peak_governor() below (added 2026-10-06) when
# nibe.effektvakt_governor_enabled is on.
NIBE_EFFEKTVAKT_MAX_POWER_ENTITY = "number.max_int_add_power_47212"
NIBE_EFFEKTVAKT_FUSE_ENTITY = "number.fuse_47214"

# Fas 4d (2026-09-26): degree-minutes floor input — see
# core/nibe/decision.py's FOURTH LEVER section. Read-only, a raw
# _read_raw_entity_state() poll like INVERTER_VPP_REMOTE_CONTROL_ENTITY
# below, not a NibeController method — this isn't a lever this add-on
# writes to (see controller.py's BLOCKED write-safety tier), just a safety
# input decide_heating_boost() reads. number.degree_minutes_32_bit_40940
# also exists in the registry (same device) but stays "unavailable" after
# enable+reload, same failure mode as the SG Ready AUX sensors — the
# 16-bit register is the one that actually answers on this F750.
NIBE_DEGREE_MINUTES_ENTITY = "number.degree_minutes_16_bit_43005"

# Fas 4f (2026-10-09): indoor-temperature ceiling input — see
# core/nibe/decision.py's EIGHTH LEVER section. Same climate entity as
# core/nibe/history.py's own CLIMATE_ENTITY constant (for its hourly-chart
# use, a different read path) — kept as an independent copy here rather
# than importing that module's constant, same "two read paths, two
# independent copies" precedent NIBE_DEGREE_MINUTES_ENTITY above already
# sets for this file. Unlike every other constant in this block, the value
# needed is an ATTRIBUTE (current_temperature), not the entity's main
# state — see _read_raw_entity_attribute() below.
NIBE_INDOOR_TEMP_ENTITY = "climate.f750_climate_system_s1"

# 2026-10-13 — DHW tank-temperature floor input for the elpatron-safe
# price-control lever (see core/nibe/decision.py's NINTH LEVER section).
# Same water_heater entity as core/nibe/history.py's own DHW_ENTITY
# constant (a different read path — hourly chart history there, a live
# raw-attribute poll here), kept as an independent copy for the same
# reason NIBE_INDOOR_TEMP_ENTITY above is its own copy rather than an
# import. An ATTRIBUTE read (current_temperature), not the entity's main
# state — see _read_raw_entity_attribute() below.
NIBE_DHW_TANK_TEMP_ENTITY = "water_heater.f750_hot_water"

# 2026-11-21 — the TENTH LEVER's live safety signal (see core/nibe/
# decision.py's TENTH LEVER section): the pump's own real-time report of
# electric immersion-heater ("elpatron") draw, found via the same evening's
# omvärldsbevakning into what temperature actually trips the element.
# Confirmed live: ~17.8h of nonzero (0.5-3.0kW) activity over the prior 14
# days even while the register sat on Normal (48-52°C) the whole time.
NIBE_EL_ADD_POWER_ENTITY = "sensor.int_el_add_power_43084"

# 2026-11-21 — the TENTH LEVER's own DHW_BOOST_BAND write tier (see
# core/nibe/controller.py's module docstring): the Luxury comfort mode's
# two temperature-band registers, confirmed live and writable (stock
# 58/64°C) — unlike NIBE_DHW_COMFORT_MODE_ENTITY above, a temperature
# SETPOINT, previously classified BLOCKED in that module on purpose
# ("needs a deliberate, separate design decision"). This lever, built on
# Håkan's explicit request the same evening decide_dhw_price_control() was
# confirmed live, is that decision — see NibeController.
# set_dhw_luxury_temp_band().
NIBE_DHW_LUXURY_START_TEMP_ENTITY = "number.start_temperature_hw_luxury_47043"
NIBE_DHW_LUXURY_STOP_TEMP_ENTITY = "number.stop_temperature_hw_luxury_47047"

# Dashboard diagnostics addition (2026-09-03), same stopgap as the constants
# above: read from a live 3-day check-in (see that day's conversation) that
# the inverter's remote-control permission (select.*_vpp_remote_control)
# silently toggled Disabled->Enabled with nothing in the UI reflecting it.
# Growatt/solax_modbus-specific — not wired into the generic platform
# abstraction core.bess uses for SOC/power (those work across platforms;
# this one toggle doesn't have an equivalent on every supported inverter),
# so it's a raw entity read here rather than a new HomeAssistantAPIController
# method. Confirmed live against Håkan's HA instance 2026-09-03.
INVERTER_VPP_REMOTE_CONTROL_ENTITY = (
    "select.garage_solaxgrowatt_inverter_vpp_remote_control"
)

# Rolling window for the battery SOC range diagnostic below — matches the
# 3-day live check-in that prompted adding it, long enough to show a full
# charge/discharge cycle or two without keeping unbounded history in memory.
BATTERY_SOC_RANGE_WINDOW_SECONDS = 3 * 24 * 3600

# Get ingress prefix from environment variable
INGRESS_PREFIX = os.environ.get("INGRESS_PREFIX", "")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Lifespan manager for FastAPI app."""
    # Startup
    routes = []
    for route in app.routes:
        path = getattr(route, "path", getattr(route, "mount_path", "Unknown path"))
        methods = getattr(route, "methods", None)
        if methods is not None:
            routes.append(f"{path} - {methods}")
        else:
            routes.append(f"{path} - Mounted route or no methods")
    logger.info(f"Registered routes: {routes}")

    yield

    # Shutdown (if needed in the future)


# Create FastAPI app with correct root_path
app = FastAPI(root_path=INGRESS_PREFIX, lifespan=lifespan)


# Add global exception handler to prevent server restarts
@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    # Get the full stack trace
    tb_str = traceback.format_exception(type(exc), exc, exc.__traceback__)
    error_msg = "".join(tb_str)

    # Log the full error details
    logger.error(f"Unhandled exception: {exc!s}")
    logger.error(f"Request path: {request.url.path}")
    logger.error(f"Stack trace:\n{error_msg}")

    # Return a 500 response but keep the server running
    return JSONResponse(
        status_code=500,
        content={
            "detail": str(exc),
            "type": str(type(exc).__name__),
            "message": "The server encountered an internal error but is still running.",
        },
    )


# Now that logger patching is complete, log the ingress prefix
logger.info(f"Ingress prefix: {INGRESS_PREFIX}")

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static files for the various paths
static_directory = "/app/frontend"
if os.path.exists(static_directory):
    # Root path assets
    app.mount(
        "/assets", StaticFiles(directory=f"{static_directory}/assets"), name="assets"
    )

# Include the router from endpoints.py
app.include_router(endpoints_router)
# Fas 2: Perific's own small router (core.perific / perific_api.py)
app.include_router(perific_router)
# Fas 3b: the governor's own small router (core.governor / governor_api.py)
app.include_router(governor_router)
# Fas 5c: the EV scheduler's own small router (core.zaptec / ev_scheduler_api.py)
app.include_router(ev_scheduler_router)
# Elbil-sidan (2026-12-20): EV charging history/cost router (core.zaptec.history
# / zaptec_history_api.py)
app.include_router(zaptec_history_router)
# Fas 4a: the Nibe module's own small router (core.nibe / nibe_api.py)
app.include_router(nibe_router)
# 2026-09-03: dashboard-only diagnostics (battery SOC range, inverter
# write-access state) — see diagnostics_api.py's own docstring.
app.include_router(diagnostics_router)
# Fas 6: manual force-charge override + anti-dormancy wake-up pulses
# (core.bess.battery_override / battery_override_api.py)
app.include_router(battery_override_router)
# Hardware Info page's own small router (core.hardware_info / hardware_api.py)
app.include_router(hardware_router)


class BESSController:
    def __init__(self):
        """Initialize the BESS Controller."""
        # Startup state: set to True once start() completes.  Until then,
        # API endpoints return an "initializing" response so the UI can show
        # a spinner instead of an error.  startup_status holds a human-readable
        # description of the current step for live progress display.
        self.startup_complete = False
        self.startup_status = ""

        # Environment variables are injected by HA Supervisor (production)
        # or docker-compose (development).

        # Load all settings as early as possible
        options = self._load_options()
        if not options:
            logger.warning("No configuration options found, using defaults")
            options = {}

        # Unified settings store — BESS-managed persistent settings
        self.settings_store = SettingsStore()
        self.settings_store.load(options)

        # Build a merged options view: InfluxDB from options.json, everything
        # else from bess_settings.json (the store takes precedence).
        merged = dict(options)
        for section, value in self.settings_store.data.items():
            merged[section] = value

        # Initialize Home Assistant API Controller with a live settings_store
        # reference, so ha_controller.sensors always reads the active
        # platform's sensors directly — no manually-synced cache (#334).
        growatt_config = merged.get("growatt", {})
        growatt_device_id = growatt_config.get("device_id")
        inverter_config = merged.get("inverter", {})
        huawei_device_id = inverter_config.get("device_id")
        self.ha_controller = self._init_ha_controller(
            self.settings_store,
            growatt_device_id,
            huawei_device_id,
            self.settings_store.get_service_domain(),
            self.settings_store.get_grid_power_polarity(),
            self.settings_store.get_battery_power_polarity(),
        )

        # Fas 2: a second, much smaller HA client for core.perific. Deliberately
        # not reusing self.ha_controller — that class carries a lot of Growatt-
        # specific machinery core.perific has no use for (see reader.py's
        # docstring for the full reasoning). It talks to the same Home
        # Assistant instance, so it resolves its connection details the same
        # way (see _resolve_ha_connection()).
        self.perific_reader = self._init_perific_reader()

        # Fas 3a: same idea as perific_reader above, but this one can also
        # write (see core/zaptec/controller.py's docstring for the full
        # safety reasoning). Its test_mode is wired to the SAME demo_mode
        # flag as ha_controller below — one switch, not two.
        self.zaptec_controller = self._init_zaptec_controller()

        # Fas 4a: same idea as zaptec_controller above, for core.nibe's two
        # comfort levers (curve-offset heating boost + DHW comfort mode —
        # see core/nibe/controller.py's docstring for the full safety
        # reasoning, which mirrors ZaptecController's own).
        # Its test_mode is wired to the SAME demo_mode flag as ha_controller
        # and zaptec_controller below — still one switch, not three.
        self.nibe_controller = self._init_nibe_controller()

        # Fas 3b: last decision peak_governor.decide() made, for the
        # dashboard status card (not built yet — this just holds the value
        # so that increment doesn't also have to touch the polling loop).
        # None until the first poll tick runs, and stays None forever if
        # governor.enabled is False.
        self.governor_last_decision: peak_governor.GovernorDecision | None = None

        # Fas 5b: same idea as governor_last_decision above, for the EV
        # scheduler's dashboard card (Fas 5c, not built yet).
        self.ev_scheduler_last_decision: ev_scheduler.SchedulerDecision | None = None
        # Added 2026-09-25: EvSchedulerStatusCard only ever showed the
        # configured SOC-tak (settings value), never the car's actual
        # current level, even though _poll_ev_charging already reads it
        # correctly every tick via EV_SOC_ENTITY to feed decide(). This
        # just keeps a copy of that same read for the API/dashboard to
        # show — no new HA read, no change to the scheduling logic itself.
        self.ev_scheduler_last_ev_soc_percent: float | None = None
        # Added 2026-09-29, same reasoning as ev_scheduler_last_ev_soc_percent
        # above: pure car-reported facts for the dashboard's "when will Kian
        # be full" ask, kept independent of whether the price/solar charging
        # automation (ev_scheduler.enabled) is itself switched on.
        self.ev_last_charging_active: bool | None = None
        self.ev_last_charge_duration_min: float | None = None
        # Added 2026-09-30, same "always-on car/charger fact" reasoning as
        # the two fields above — the compact dashboard row's charging-power
        # ask (see EV_CHARGING_POWER_ENTITY's own comment).
        self.ev_last_charging_power_kw: float | None = None
        # Not user-facing — the plug reading from the previous poll tick,
        # so _poll_ev_charging can pass ev_scheduler.decide() a real
        # was_plug_connected instead of guessing. See that function's own
        # override_should_reset handling for why an unknown prior state
        # (None) is treated the same as "wasn't connected".
        self._ev_scheduler_last_plug_connected: bool | None = None

        # Fas 4a: same idea as governor_last_decision/ev_scheduler_last_decision
        # above, for core.nibe's two levers' dashboard status card. Both None
        # until the first poll tick runs, and stay None forever if the
        # relevant nibe.* enabled flag is False — see _poll_nibe.
        self.nibe_heating_last_decision: nibe_decision.HeatingBoostDecision | None = (
            None
        )
        self.nibe_dhw_last_decision: (
            nibe_decision.DhwLuxuryDecision
            | nibe_decision.DhwPriceControlDecision
            | None
        ) = None
        # TENTH LEVER (2026-11-21) — same shape as nibe_dhw_last_decision
        # above, for the DHW boost-toward-~55°C lever's own dashboard
        # status. None until the first poll tick, and stays None forever
        # if nibe.enabled itself is False — see _poll_nibe.
        self.nibe_dhw_boost_last_decision: nibe_decision.DhwBoostDecision | None = None

        # Fas 4e (2026-09-26): state tracking for the anti-flap/hysteresis
        # lever (nibe_decision's SIXTH section) and the DHW legionella guard
        # (SEVENTH section) — both live only in this controller, never in
        # settings_store, since they're transient per-process state, not
        # configuration. All None until the first relevant poll tick; see
        # _poll_nibe for the reset-on-disable and first-tick-init logic.
        self.nibe_heat_offset_last_applied_c: int | None = None
        self.nibe_heat_offset_last_changed_monotonic: float | None = None
        self.nibe_dhw_last_non_economy_monotonic: float | None = None

        # ELEVENTH LEVER (Fas 8, 2026-12-07) — predictive DHW pre-heat from
        # a learned weekday/hour draw pattern. See core/nibe/
        # dhw_draw_pattern.py's module docstring for the full design.
        # nibe_dhw_draw_pattern_store/grid are NOT reset on nibe.enabled
        # going False the way the fields above are — the learned grid is
        # the household's actual routine, independent of whether this
        # add-on is currently acting on it, so disabling the lever must
        # not throw away weeks of accumulated evidence.
        self.nibe_dhw_draw_pattern_store = DhwDrawPatternStore()
        self.nibe_dhw_draw_pattern_grid = self.nibe_dhw_draw_pattern_store.load()
        # "hour key" (e.g. "2026-12-07T07") for the last real hour this
        # add-on has already recorded an observation for — guards against
        # recording the same hour twice across this method's 30s ticks.
        # None on every process start, including a restart mid-hour: the
        # partial hour already in progress is simply skipped once rather
        # than double-counted, a cheap, harmless cost paid at most once per
        # restart.
        self.nibe_dhw_draw_pattern_last_processed_hour_key: str | None = None
        # The tank temperature reading at the start of the hour currently
        # being tracked, to diff against at the next hour boundary. None
        # until the first hour boundary this process has observed.
        self.nibe_dhw_draw_pattern_hour_start_temp_c: float | None = None
        self.nibe_dhw_predictive_preheat_last_decision: (
            nibe_decision.DhwPredictivePreheatDecision | None
        ) = None

        # Savings/advisor view (Fas 9, 2026-12-07) — see core/nibe/
        # savings_store.py's module docstring for why this is a persisted,
        # incrementally-growing store (same "~10 day HA recorder is too
        # short, start accumulating now" reasoning as the DHW draw-pattern
        # store above) rather than something reconstructed on demand.
        # Deliberately NOT reset when nibe.enabled goes False, same as the
        # draw-pattern grid above — the persisted history is real past data,
        # worth keeping regardless of whether the add-on is currently acting
        # on it.
        self.nibe_savings_store = NibeSavingsStore()
        self.nibe_savings_last_processed_hour_key: str | None = None

        # Dashboard diagnostics addition (2026-09-03): two independent,
        # always-on, read-only stats — see _poll_diagnostics for why they're
        # grouped into one job, and their own docstrings for what each
        # tracks. Neither gates on a settings.enabled flag (pure reads, no
        # write consequences), so both start populating from the first tick
        # after install, unlike governor_last_decision/ev_scheduler_last_decision.
        self.battery_soc_samples: deque[tuple[float, float]] = deque()
        self.inverter_write_access_state: str | None = None

        # Fas 3b addition (2026-09-03): rolling peak of the same current_kw
        # _poll_peak_governor already reads each tick — context for tuning
        # target_kw before relying on it live. Only ever populated while
        # governor.enabled is True, same "no I/O, no tracking, until
        # explicitly turned on" rule as governor_last_decision.
        self.governor_recent_peak_kw: float | None = None

        # Added 2026-10-06 — the Nibe effektvakt lever (second lever behind
        # the EV one above, see core/governor/peak_governor.py's
        # decide_nibe_effektvakt()). _nibe_over_budget_streak counts
        # consecutive _poll_peak_governor ticks where the EV lever is
        # already at/below its floor and the household is still over
        # budget — same semantics as the original pyscript's
        # _over_budget_streak. Reset to 0 whenever either condition stops
        # holding, same "no tracking until relevant" rule as
        # governor_recent_peak_kw above (it only ever moves away from 0
        # while governor.enabled is True, since _poll_peak_governor's own
        # early-disabled return happens before this is touched).
        self._nibe_over_budget_streak: int = 0
        # Last decision decide_nibe_effektvakt() made, same "holds a value
        # for the API/dashboard, not for governor.enabled, but for its OWN
        # nibe.effektvakt_governor_enabled flag" rule as
        # nibe_heating_last_decision/nibe_dhw_last_decision above.
        self.nibe_effektvakt_last_decision: (
            peak_governor.NibeEffektvaktDecision | None
        ) = None
        # The live effektvakt_current_kw reading _poll_peak_governor already
        # takes each tick, cached here so governor_api.py's /api/governor/status
        # can show it without taking its own HA read — that endpoint's own
        # docstring promises zero I/O, same reasoning as
        # governor_last_decision/governor_recent_peak_kw already being
        # cached rather than recomputed per-request.
        self.nibe_effektvakt_last_current_kw: float | None = None

        # Enable test mode from environment variable OR persisted demo_mode setting.
        # Environment variable takes precedence (for dev/CI use).
        env_test_mode = os.environ.get("HA_TEST_MODE", "false").lower() in (
            "true",
            "1",
            "yes",
        )
        demo_mode = self.settings_store.get_section("demo_mode").get("enabled", False)
        test_mode = env_test_mode or demo_mode
        if test_mode:
            source = "environment" if env_test_mode else "demo_mode setting"
            logger.info(
                "Enabling test mode (%s) - hardware writes will be simulated", source
            )
        self.ha_controller.set_test_mode(test_mode)
        self.zaptec_controller.set_test_mode(test_mode)
        self.nibe_controller.set_test_mode(test_mode)

        # Extract energy provider configuration
        energy_provider_config = merged.get("energy_provider", {})

        # Create Battery System Manager with price provider configuration
        # Let the system manager choose the appropriate price source
        self.system = BatterySystemManager(
            self.ha_controller,
            price_source=None,  # Let system manager auto-select based on config
            energy_provider_config=energy_provider_config,
            addon_options=merged,
        )

        # Set timezone from HA config before any BESS modules use it. This
        # runs after BatterySystemManager construction (above) so that
        # ha_controller.failure_tracker is already wired to a real
        # RuntimeFailureTracker — a final-attempt HA API failure here then
        # surfaces on the existing dashboard banner instead of only being
        # logged (#440).
        try:
            ha_config = self.ha_controller.get_ha_config()
            ha_timezone = ha_config["time_zone"]
            from core.bess.time_utils import set_timezone

            set_timezone(ha_timezone)
            logger.info(f"Timezone set from HA: {ha_timezone}")
        except Exception as e:
            logger.warning(f"Could not read timezone from HA, using default: {e}")

        # Create scheduler with increased misfire grace time to avoid unnecessary warnings
        self.scheduler = BackgroundScheduler(
            {
                "apscheduler.executors.default": {
                    "class": "apscheduler.executors.pool:ThreadPoolExecutor",
                    "max_workers": "20",
                },
                "apscheduler.job_defaults": {
                    "misfire_grace_time": 30  # Allow 30 seconds of misfire before warning
                },
            }
        )

        # Apply all settings to the system immediately (skip on fresh install
        # where the system has no inverter configured — settings will be applied
        # when the user completes the setup wizard).
        if self.system.is_configured:
            self._apply_settings(merged)

        logger.info("BESS Controller initialized with early settings loading")

    def _init_ha_controller(
        self,
        settings_store,
        growatt_device_id=None,
        huawei_device_id=None,
        service_domain=None,
        grid_power_polarity=None,
        battery_power_polarity=None,
    ):
        """Initialize Home Assistant API controller based on environment.

        Args:
            settings_store: Live settings store backing ha_controller.sensors.
            growatt_device_id: Growatt device ID for TOU segment operations.
            huawei_device_id: Huawei device ID for battery operations.
            service_domain: HA integration domain for vendor service calls.
            grid_power_polarity: Sign convention for a platform whose
                import_power/export_power share one signed entity.
            battery_power_polarity: Sign convention for a platform whose
                battery charge/discharge power share one signed entity.
        """
        ha_url, ha_token = self._resolve_ha_connection()

        logger.info(
            "Initializing HA controller with %d sensor configurations",
            len(settings_store.get_active_sensors()),
        )

        return HomeAssistantAPIController(
            ha_url=ha_url,
            token=ha_token,
            settings_store=settings_store,
            growatt_device_id=growatt_device_id,
            huawei_device_id=huawei_device_id,
            service_domain=service_domain,
            grid_power_polarity=grid_power_polarity,
            battery_power_polarity=battery_power_polarity,
        )

    @staticmethod
    def _resolve_ha_connection() -> tuple[str, str]:
        """Work out how to reach Home Assistant's REST API.

        Extracted from the body of _init_ha_controller (Fas 2) so
        _init_perific_reader can resolve the exact same connection details
        without copy-pasting this token lookup a second time — both clients
        talk to the same Home Assistant instance, just for different sensors.

        Returns:
            (ha_url, ha_token)
        """
        ha_token = os.getenv("HASSIO_TOKEN")
        if ha_token:
            ha_url = "http://supervisor/core"
        else:
            ha_token = os.environ.get("HA_TOKEN", "")
            ha_url = os.environ.get("HA_URL", "http://supervisor/core")
        return ha_url, ha_token

    def _init_perific_reader(self) -> PerificReader:
        """Build the Fas 2 Perific client.

        Same connection details as _init_ha_controller, but there is no
        settings-store-backed sensor map to read from yet (see
        PERIFIC_POWER_TOTAL_ENTITY's comment above) — Fas 2/3 UI work adds
        that, matching the Perific/Zaptec/Nibe settings tabs described in
        home-energy-manager-alternative-architecture.md.
        """
        ha_url, ha_token = self._resolve_ha_connection()
        logger.info("Initializing Perific reader for %s", PERIFIC_POWER_TOTAL_ENTITY)
        return PerificReader(
            ha_url=ha_url,
            token=ha_token,
            power_total_entity=PERIFIC_POWER_TOTAL_ENTITY,
        )

    def _init_zaptec_controller(self) -> ZaptecController:
        """Build the Fas 3a Zaptec client.

        Same connection details as _init_ha_controller/_init_perific_reader
        (see _resolve_ha_connection()). Constructed with test_mode=True by
        default (ZaptecController's own default) — the real value is set
        right after, in __init__, at the same place ha_controller's is set,
        from the same demo_mode flag. There is a brief window between this
        call and that line where the object exists but hasn't been told the
        real mode yet; it stays safe throughout because ZaptecController's
        constructor default is also test_mode=True, so it can only ever
        start more cautious than intended, never less.
        """
        ha_url, ha_token = self._resolve_ha_connection()
        logger.info(
            "Initializing Zaptec controller for %s / %s",
            ZAPTEC_AVAILABLE_CURRENT_ENTITY,
            ZAPTEC_CHARGING_SWITCH_ENTITY,
        )
        return ZaptecController(
            ha_url=ha_url,
            token=ha_token,
            available_current_entity=ZAPTEC_AVAILABLE_CURRENT_ENTITY,
            charging_switch_entity=ZAPTEC_CHARGING_SWITCH_ENTITY,
        )

    def _init_nibe_controller(self) -> NibeController:
        """Build the Fas 4a Nibe client.

        Same connection details and same "starts safe by construction"
        argument as _init_zaptec_controller — see that method's docstring.
        """
        ha_url, ha_token = self._resolve_ha_connection()
        logger.info(
            "Initializing Nibe controller for %s / %s",
            NIBE_HEAT_OFFSET_ENTITY,
            NIBE_DHW_COMFORT_MODE_ENTITY,
        )
        return NibeController(
            ha_url=ha_url,
            token=ha_token,
            heat_offset_entity=NIBE_HEAT_OFFSET_ENTITY,
            dhw_comfort_mode_entity=NIBE_DHW_COMFORT_MODE_ENTITY,
            effektvakt_max_power_entity=NIBE_EFFEKTVAKT_MAX_POWER_ENTITY,
            effektvakt_fuse_entity=NIBE_EFFEKTVAKT_FUSE_ENTITY,
            dhw_luxury_start_temp_entity=NIBE_DHW_LUXURY_START_TEMP_ENTITY,
            dhw_luxury_stop_temp_entity=NIBE_DHW_LUXURY_STOP_TEMP_ENTITY,
        )

    def set_demo_mode(self, enabled: bool) -> None:
        """The one on/off switch for the whole dashboard's hardware writes.

        Håkan's condition for building Fas 3 at all (2026-08-29): there must
        be exactly one clear on/off button for the whole dashboard, not a
        separate one per module. This is that single entry point — it fans
        out to every controller that can write to real hardware:

        - self.system.set_demo_mode() already existed and gates Growatt/
          Huawei writes via ha_controller.
        - self.zaptec_controller.set_test_mode() is new in Fas 3a and gates
          Zaptec's charging-current/on-off writes the same way.
        - self.nibe_controller.set_test_mode() is new in Fas 4a and gates
          the Nibe heat-offset/DHW comfort-mode writes the same way.

        Callers (backend/api.py) should call this instead of reaching into
        bess_controller.system.set_demo_mode() directly, or a future write
        path added here could get missed by callers that only know about
        the old one.
        """
        self.system.set_demo_mode(enabled)
        self.zaptec_controller.set_test_mode(enabled)
        self.nibe_controller.set_test_mode(enabled)

    def _read_raw_entity_state(self, entity_id: str) -> str | None:
        """Read one raw HA entity state, generically.

        ha_controller.get_entity_state_raw() is generic (any known
        entity_id, not Growatt-specific) but — unlike PerificReader's or
        ZaptecController's own _get_raw_state — it re-raises
        requests.RequestException on failure instead of returning None.
        This absorbs that, so callers get the same "no data this cycle,
        not a crash" contract every other polled input already has
        (matches the "unavailable"/"unknown" handling those classes use).

        Originally written for Fas 5b's EV_SOC_ENTITY/EV_PLUG_ENTITY reads
        (hence the generic name despite the narrow original use) and
        renamed 2026-09-03 when the dashboard-diagnostics addition needed
        the exact same "one raw entity, defensively read" behavior for
        INVERTER_VPP_REMOTE_CONTROL_ENTITY — nothing about the
        implementation was EV-specific to begin with.
        """
        try:
            raw = self.ha_controller.get_entity_state_raw(entity_id)
        except requests.RequestException as e:
            logger.warning("Could not read %s: %s", entity_id, e)
            return None
        if raw is None:
            return None
        state = raw.get("state")
        if state in ("unavailable", "unknown", None):
            return None
        return state

    def _read_raw_entity_attribute(self, entity_id: str, attribute: str) -> str | None:
        """Read one attribute off a raw HA entity state — same defensive
        contract as _read_raw_entity_state() just above (None on any
        failure/missing-data case, never a raised exception), but for an
        entity whose value of interest lives under "attributes" rather
        than "state" itself (e.g. a climate entity's current_temperature).
        Added Fas 4f (2026-10-09) for NIBE_INDOOR_TEMP_ENTITY; written
        generically since nothing about it is Nibe-specific.
        """
        try:
            raw = self.ha_controller.get_entity_state_raw(entity_id)
        except requests.RequestException as e:
            logger.warning("Could not read %s: %s", entity_id, e)
            return None
        if raw is None:
            return None
        value = raw.get("attributes", {}).get(attribute)
        if value in ("unavailable", "unknown", None):
            return None
        return value

    def _read_raw_entity_state_and_changed(
        self, entity_id: str
    ) -> tuple[str, datetime] | None:
        """Like _read_raw_entity_state(), but also returns the timestamp
        Home Assistant itself last recorded a genuine value change for
        this entity — added Fas 11 (2026-12-19) for the staleness watchdog
        (core/monitoring/staleness_watchdog.py), which cares about WHEN a
        value last actually changed, not just what it currently reads.

        Mirrors core/nibe/controller.py's own
        _get_raw_state_with_changed_age() parsing exactly (same
        last_changed-falls-back-to-last_updated handling and ISO-parse),
        kept as an independent copy here rather than reaching into
        NibeController's internals for an unrelated entity — same "two
        read paths, two independent copies" precedent this file already
        follows for its own Nibe entity constants.
        """
        try:
            raw = self.ha_controller.get_entity_state_raw(entity_id)
        except requests.RequestException as e:
            logger.warning("Could not read %s: %s", entity_id, e)
            return None
        if raw is None:
            return None
        state = raw.get("state")
        if state in ("unavailable", "unknown", None):
            return None
        ts_raw = raw.get("last_changed") or raw.get("last_updated")
        if not ts_raw:
            return None
        try:
            changed_at = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return state, changed_at

    @staticmethod
    def _to_float(raw: str | None) -> float | None:
        """Same defensive parse as ZaptecController._to_float — a state
        string that isn't a real number (or is missing) is "no data this
        cycle", not a crash."""
        if raw is None:
            return None
        try:
            return float(raw)
        except (ValueError, TypeError):
            return None

    def _poll_ev_charging(self) -> None:
        """Fas 5b: the single 30s tick for both EV-related levers.

        Runs core.zaptec.scheduler.decide() first and applies its verdict
        BEFORE letting peak_governor run at all this tick — see
        scheduler.py's own docstring for why gate-before, not merge:
        peak_governor's auto-resume logic reads only "is the switch off
        and are we under budget", with no idea whether a pause was its own
        or the price/SOC scheduler's. Calling both from one method, in
        this order, on one shared tick is what makes that safe — two
        independently-scheduled 30s jobs could interleave and race.

        ev_scheduler.enabled and governor.enabled are independent toggles;
        this method's own gate only applies when the EV scheduler itself
        is on. peak_governor still runs unmodified (same as before Fas 5b)
        when the EV scheduler is off, and is skipped only when the EV
        scheduler is on and says no (charging_allowed False) or doesn't
        know (None, "no_data" — see SchedulerDecision's own docstring for
        why that must not fall through to a governor read/write either).

        Fixed 2026-09-29: the car's own telemetry reads (SOC, plug,
        charging-active, estimated time-to-full) used to sit INSIDE the
        `enabled` gate below, so they silently stopped updating the moment
        Håkan switched the price/solar charging automation off — even
        though they're pure facts read from the car, not scheduler
        decisions, and have no write consequence. That's what made Kians
        SOC (and everything else here) go blank/stale on the dashboard
        whenever ev_scheduler.enabled was False. They now always run,
        mirroring _poll_diagnostics's "never gates on a settings.enabled
        flag" contract for its own two always-on stats.
        """
        ev_soc_raw = self._read_raw_entity_state(EV_SOC_ENTITY)
        ev_soc_percent = self._to_float(ev_soc_raw)
        self.ev_scheduler_last_ev_soc_percent = ev_soc_percent

        plug_raw = self._read_raw_entity_state(EV_PLUG_ENTITY)
        plug_connected = None if plug_raw is None else plug_raw == "on"

        charging_raw = self._read_raw_entity_state(ZAPTEC_CHARGING_ACTIVE_ENTITY)
        self.ev_last_charging_active = None if charging_raw is None else charging_raw == "on"

        duration_raw = self._read_raw_entity_state(EV_CHARGE_DURATION_ENTITY)
        self.ev_last_charge_duration_min = self._to_float(duration_raw)

        power_raw = self._read_raw_entity_state(EV_CHARGING_POWER_ENTITY)
        self.ev_last_charging_power_kw = self._to_float(power_raw)

        ev_settings = self.settings_store.get_section("ev_scheduler")
        if not ev_settings.get("enabled", False):
            self.ev_scheduler_last_decision = None
            self._poll_peak_governor()
            return

        # Fas 10 (2026-12-19): no longer reads battery discharge state here
        # at all — core.zaptec.scheduler.decide() stopped taking it as of
        # this phase (see that module's own docstring for why the old
        # "never battery -> EV" hard block was removed rather than kept
        # dormant). The battery now does its own thing independently; the
        # EV draws whatever headroom _poll_peak_governor() finds at
        # Perific below, same as it already did for every other allowed
        # charging session.
        export_power_w = self.ha_controller.get_export_power()
        solar_surplus_kw = None if export_power_w is None else export_power_w / 1000.0

        spot_price_ore, today_prices_ore = self._read_today_prices_ore()

        decision = ev_scheduler.decide(
            ev_soc_percent=ev_soc_percent,
            plug_connected=plug_connected,
            was_plug_connected=self._ev_scheduler_last_plug_connected,
            override_requested=ev_settings.get("override_requested", False),
            solar_surplus_kw=solar_surplus_kw,
            spot_price_ore_per_kwh=spot_price_ore,
            today_prices_ore_per_kwh=today_prices_ore,
            floor_soc_cap_percent=ev_settings.get(
                "floor_soc_cap_percent", ev_scheduler.DEFAULT_FLOOR_SOC_CAP_PERCENT
            ),
            mid_soc_cap_percent=ev_settings.get(
                "mid_soc_cap_percent", ev_scheduler.DEFAULT_MID_SOC_CAP_PERCENT
            ),
            low_price_threshold_ore=ev_settings.get(
                "low_price_threshold_ore", ev_scheduler.DEFAULT_LOW_PRICE_THRESHOLD_ORE
            ),
            cheap_price_percentile=ev_settings.get(
                "cheap_price_percentile", ev_scheduler.DEFAULT_CHEAP_PRICE_PERCENTILE
            ),
            very_cheap_price_percentile=ev_settings.get(
                "very_cheap_price_percentile",
                ev_scheduler.DEFAULT_VERY_CHEAP_PRICE_PERCENTILE,
            ),
            min_solar_surplus_kw=ev_settings.get(
                "min_solar_surplus_kw", ev_scheduler.DEFAULT_MIN_SOLAR_SURPLUS_KW
            ),
        )
        self._ev_scheduler_last_plug_connected = plug_connected
        self.ev_scheduler_last_decision = decision

        if decision.override_should_reset and ev_settings.get(
            "override_requested", False
        ):
            self.settings_store.save_section(
                "ev_scheduler", {**ev_settings, "override_requested": False}
            )

        if decision.status == "no_data":
            logger.warning("ev_scheduler: %s", decision.reason)
        else:
            logger.debug("ev_scheduler: %s", decision.reason)

        if decision.charging_allowed is False:
            # The gate is shut — pause and stop. Do NOT call
            # _poll_peak_governor() this tick: its only lever is this same
            # Zaptec switch/current, and running it now is exactly the
            # blind auto-resume this gate exists to prevent.
            self.zaptec_controller.pause_charging()
            return

        if decision.charging_allowed is None:
            # No data — leave charging exactly as it is, including
            # skipping peak_governor, which would otherwise act on this
            # tick's household-power reading without knowing whether the
            # EV scheduler would have allowed that.
            return

        # charging_allowed is True: the gate is open, hand off to the
        # (unchanged) household-power lever.
        self._poll_peak_governor()

    def _poll_diagnostics(self) -> None:
        """Two independent, always-on, read-only dashboard diagnostics.

        Grouped into one 30s job purely to avoid a third scheduler job for
        two near-instant reads — they don't interact, don't gate on each
        other, and neither writes anything. See
        _poll_battery_soc_range/_poll_inverter_write_access for what each
        actually tracks; this method itself has no logic of its own.
        """
        self._poll_battery_soc_range()
        self._poll_inverter_write_access()

    def _poll_battery_soc_range(self) -> None:
        """Track a rolling BATTERY_SOC_RANGE_WINDOW_SECONDS window of
        battery SOC samples, for the dashboard's SOC-range stat.

        Added 2026-09-03 after a live 3-day check-in showed the battery
        cycling repeatedly between its configured floor and a ~60-63%
        ceiling — a pattern invisible from a single point-in-time reading.
        Pure read via the existing platform-generic
        ha_controller.get_battery_soc() (works across inverter platforms,
        unlike the Growatt/solax-specific entity below), so this needs no
        new entity constant and no settings gate: it's exactly the same
        "no data this cycle, not a crash" contract get_battery_soc()
        already gives every other caller — None this tick just means the
        window isn't extended, not an error.
        """
        soc = self.ha_controller.get_battery_soc()
        if soc is None:
            return

        now = time.time()
        self.battery_soc_samples.append((now, soc))

        cutoff = now - BATTERY_SOC_RANGE_WINDOW_SECONDS
        while self.battery_soc_samples and self.battery_soc_samples[0][0] < cutoff:
            self.battery_soc_samples.popleft()

    def _poll_inverter_write_access(self) -> None:
        """Read whether BESS currently has remote-control permission over
        the inverter, for a dashboard indicator.

        Added 2026-09-03 after INVERTER_VPP_REMOTE_CONTROL_ENTITY was
        observed live sitting on "Disabled" for a day, then "Enabled" the
        next, with nothing in the UI showing either state — the DP engine
        can compute a perfect schedule and still have nowhere for it to
        go if this permission happens to be off. Raw state only ("Enabled"
        / "Disabled" / None) — no interpretation here, that belongs to
        whatever renders it.
        """
        self.inverter_write_access_state = self._read_raw_entity_state(
            INVERTER_VPP_REMOTE_CONTROL_ENTITY
        )

    def _read_today_prices_ore(self) -> tuple[float | None, list[float] | None]:
        """Today's buy prices in öre/kWh, and the current one, for the EV
        scheduler. core.bess.price_manager works in SEK/kWh natively (see
        docs/agents/bess-knowledge.md) — Håkan's own rule ("negative/very
        low öre/kWh") and core.zaptec.scheduler's tested contract are both
        in öre, so the *100 conversion belongs at this boundary, not inside
        the pure decision function.

        Returns (None, None) when price data isn't published yet — the
        same "not an error, just no data this cycle" condition
        get_tomorrow_prices() already handles for the next day's prices.
        """
        try:
            today_prices_sek = self.system.price_manager.get_buy_prices()
        except PriceDataUnavailableError:
            return None, None

        today_prices_ore = [p * 100 for p in today_prices_sek]
        period = time_utils.get_current_period_index()
        if 0 <= period < len(today_prices_ore):
            return today_prices_ore[period], today_prices_ore
        return None, today_prices_ore

    def _read_upcoming_prices_ore(
        self,
        today_prices_ore: list[float] | None,
        lookahead_hours: float,
    ) -> tuple[list[float] | None, list[float] | None]:
        """Fas 4c: forward-looking price window for the predictive pre-heat
        lever — see core/nibe/decision.py's THIRD LEVER section for what
        consumes this.

        Assembles today's remaining quarter-hours plus tomorrow's (once
        Nordpool has published them) into one combined öre/kWh series, then
        slices the next `lookahead_hours` worth of periods starting just
        after the current one. All the date/time-index reasoning lives
        here, deliberately, so core.nibe.decision stays pure and
        time-agnostic like every other function in that module.

        Returns (upcoming_window, all_known) — both None/empty and never an
        exception when today's prices or the current period aren't
        available, or when tomorrow's prices aren't published yet
        (get_tomorrow_prices() already returns [] for that case, not an
        error — same "no data this cycle" contract as
        _read_today_prices_ore). A missing forward window is a normal,
        common daytime condition (Nordpool tomorrow prices only appear in
        the early afternoon), not a fault — decide_heating_boost() treats
        it as "spike exception not proven this cycle", nothing more.
        """
        if not today_prices_ore:
            return None, None

        try:
            tomorrow_entries = self.system.price_manager.get_tomorrow_prices()
        except Exception as e:
            logger.debug("Could not read tomorrow's prices for Nibe pre-heat: %s", e)
            tomorrow_entries = []
        tomorrow_prices_ore = [entry["buyPrice"] * 100 for entry in tomorrow_entries]

        all_known_prices_ore = today_prices_ore + tomorrow_prices_ore

        period = time_utils.get_current_period_index()
        if not (0 <= period < len(today_prices_ore)):
            return None, all_known_prices_ore or None

        lookahead_periods = max(1, round(lookahead_hours * time_utils.PERIODS_PER_HOUR))
        window_start = period + 1
        window_end = window_start + lookahead_periods
        upcoming_prices_ore = all_known_prices_ore[window_start:window_end]

        return upcoming_prices_ore or None, all_known_prices_ore or None

    def _poll_peak_governor(self) -> None:
        """Fas 3b, extended 2026-10-06: reactively cap household power draw
        by throttling/pausing Zaptec's charging current (the EV lever),
        then — if that alone isn't enough for long enough — lowering the
        Nibe effektvakt cap too (the second lever). See
        core/governor/peak_governor.py for both decision functions and the
        Nibe lever's own watchdog/safety-gap discussion.

        This is the one place (called from _poll_ev_charging, Fas 5b — see
        that method's docstring for why they share one tick instead of two
        independent jobs) that can call ZaptecController's AND
        NibeController's write methods automatically. It's safe to do so
        unconditionally here because those methods are already gated by
        the same test_mode flag Demo Mode controls everywhere else
        (set_demo_mode above) — this loop running is exactly the behavior
        Håkan approved conditionally on that gate (2026-08-29/30 for the EV
        lever, 2026-10-06 for the Nibe lever), not a second, separate
        safety mechanism.

        The EV lever no-ops entirely (not even a read) when governor.enabled
        is False, which is the shipped default. The Nibe lever has its OWN
        separate gate, nibe.effektvakt_governor_enabled (also False by
        default) — see decide_nibe_effektvakt() — but that gate is only
        ever consulted while governor.enabled is also True, since the Nibe
        lever's entire premise ("EV alone isn't coping") is undefined
        without the EV lever's own decision this same tick. So: installing
        this code changes nothing for anyone until BOTH flags are
        explicitly turned on in Settings.
        """
        governor_settings = self.settings_store.get_section("governor")
        if not governor_settings.get("enabled", False):
            # Clear any decision from before the governor was switched off —
            # otherwise the status API/dashboard card could keep showing a
            # stale "throttling_ev" from the last tick it was on, which
            # would misrepresent what's actually happening (nothing).
            self.governor_last_decision = None
            # Same reasoning for the recent-peak stat added 2026-09-03: a
            # peak recorded while the governor was on stops being relevant
            # context once it's switched off, so it resets right alongside
            # governor_last_decision rather than lingering as stale context.
            self.governor_recent_peak_kw = None
            # Added 2026-10-06: the Nibe lever's premise doesn't exist
            # without the EV lever running, so its state resets right
            # alongside the EV lever's own — same reasoning, same tick.
            self._nibe_over_budget_streak = 0
            self.nibe_effektvakt_last_decision = None
            self.nibe_effektvakt_last_current_kw = None
            return

        target_kw = governor_settings.get("target_kw", peak_governor.DEFAULT_TARGET_KW)
        # Added 2026-10-05 — was hard-coded to peak_governor's own
        # ZAPTEC_NORMAL_MAX_CURRENT module constant (16A) before this;
        # see settings_store.py's governor.ev_max_current_a comment.
        ev_max_current_a = governor_settings.get(
            "ev_max_current_a", peak_governor.ZAPTEC_NORMAL_MAX_CURRENT
        )

        # Fas 5d (2026-10-30): when THIS SAME TICK's ev_scheduler.decide()
        # opened the gate specifically because of solar surplus (tier 2/3's
        # "..._solar_surplus" statuses — see core/zaptec/scheduler.py's
        # SchedulerDecision.solar_surplus_kw docstring), cap the ceiling
        # peak_governor restores/throttles toward to roughly what the sun
        # is actually giving, instead of letting a price-tier allowance's
        # full configured max current apply to a solar-tier allowance too.
        # Deliberately NOT applied when ev_scheduler is disabled, or when
        # this tick's decision was a price/floor/override allowance
        # (solar_surplus_kw is None in all of those) — only the specific
        # solar-driven ticks get this narrower ceiling.
        effective_max_current_a = ev_max_current_a
        last_ev_decision = self.ev_scheduler_last_decision
        if last_ev_decision is not None and last_ev_decision.solar_surplus_kw is not None:
            solar_current_a = peak_governor.solar_surplus_current_a(
                last_ev_decision.solar_surplus_kw,
                max_current=ev_max_current_a,
            )
            effective_max_current_a = min(ev_max_current_a, solar_current_a)

        current_kw = self.perific_reader.get_power_total_kw()
        ev_current_a = self.zaptec_controller.get_available_current_a()
        charging_switch_on = self.zaptec_controller.get_charging_switch_on()

        # 2026-09-03 addition: rolling peak of the same current_kw reading
        # above, for the dashboard — no new HA call, just remembering the
        # max of what this tick already fetched. See the __init__ comment
        # for why this only ever populates while governor.enabled is True.
        if current_kw is not None and (
            self.governor_recent_peak_kw is None
            or current_kw > self.governor_recent_peak_kw
        ):
            self.governor_recent_peak_kw = current_kw

        decision = peak_governor.decide(
            current_kw=current_kw,
            target_kw=target_kw,
            ev_current_a=ev_current_a,
            charging_switch_on=charging_switch_on,
            normal_max_current=effective_max_current_a,
        )

        if decision.ev_current_target_a is not None:
            self.zaptec_controller.set_available_current_a(decision.ev_current_target_a)
        if decision.pause_charging:
            self.zaptec_controller.pause_charging()
        if decision.resume_charging:
            self.zaptec_controller.resume_charging()

        self.governor_last_decision = decision
        if decision.status == "no_data":
            logger.warning("peak_governor: %s", decision.reason)
        elif decision.status == "throttling_ev":
            logger.info("peak_governor: %s", decision.reason)
        else:
            logger.debug("peak_governor: %s", decision.reason)

        # --- Nibe effektvakt lever (added 2026-10-06) ---------------------
        # Streak condition mirrors the original pyscript's
        # _over_budget_streak exactly: still over budget AND the EV lever's
        # own current reading (this tick's, pre-write — reflects whatever
        # last cycle's write already settled it to) is already at/below its
        # floor. Using ev_current_a (the read) rather than
        # decision.ev_current_target_a deliberately: a pause
        # (ev_current_target_a is None, pause_charging True) still counts
        # as "at the floor" for this purpose — there's nothing lower EV can
        # give either way.
        ev_insufficient_this_cycle = (
            current_kw is not None
            and current_kw > target_kw
            and ev_current_a is not None
            and ev_current_a <= peak_governor.ZAPTEC_FLOOR_CURRENT
        )
        self._nibe_over_budget_streak = (
            self._nibe_over_budget_streak + 1 if ev_insufficient_this_cycle else 0
        )

        nibe_settings = self.settings_store.get_section("nibe")
        effektvakt_enabled = nibe_settings.get("effektvakt_governor_enabled", False)
        effektvakt_floor_kw = nibe_settings.get(
            "effektvakt_floor_kw", peak_governor.NIBE_EFFEKTVAKT_FLOOR_KW
        )
        effektvakt_baseline_kw = nibe_settings.get("effektvakt_baseline_kw")
        # get_effektvakt_max_power_kw() also refreshes NibeController's
        # shared last_contact_monotonic heartbeat (see that method's own
        # 2026-10-06 docstring addition) — called unconditionally here,
        # same "heartbeat reads happen every tick regardless of what this
        # cycle does with the value" pattern _poll_nibe already uses for
        # get_heat_offset().
        effektvakt_current_kw = self.nibe_controller.get_effektvakt_max_power_kw()
        self.nibe_effektvakt_last_current_kw = effektvakt_current_kw
        seconds_since_last_nibe_contact = self.nibe_controller.seconds_since_last_contact()

        nibe_decision = peak_governor.decide_nibe_effektvakt(
            enabled=effektvakt_enabled,
            over_budget_streak=self._nibe_over_budget_streak,
            effektvakt_current_kw=effektvakt_current_kw,
            effektvakt_baseline_kw=effektvakt_baseline_kw,
            seconds_since_last_nibe_contact=seconds_since_last_nibe_contact,
            floor_kw=effektvakt_floor_kw,
        )

        if nibe_decision.effektvakt_target_kw is not None:
            self.nibe_controller.set_effektvakt_max_power_kw(
                nibe_decision.effektvakt_target_kw
            )

        self.nibe_effektvakt_last_decision = nibe_decision
        if nibe_decision.status == "watchdog_reset":
            logger.warning("nibe_effektvakt: %s", nibe_decision.reason)
        elif nibe_decision.status == "throttling_nibe":
            logger.info("nibe_effektvakt: %s", nibe_decision.reason)
        else:
            logger.debug("nibe_effektvakt: %s", nibe_decision.reason)

    def _poll_nibe(self) -> None:
        """Fas 4a: the 30s tick for both Nibe comfort levers (curve-offset
        heating boost + DHW Lyxläge).

        Same cadence as _poll_ev_charging/_poll_peak_governor for
        consistency, even though heat and hot water don't need 30s
        resolution — the price input only changes every 15 minutes.
        Recomputing the same decision a few times between price changes is
        harmless (mirrors peak_governor's own "no hysteresis, on purpose"
        stance: simplicity over an unrequested optimization).

        No-ops entirely (not even a read) when nibe.enabled is False, which
        is the shipped default — so installing this code changes nothing
        about anyone's running system until it's explicitly turned on in
        Settings. The DHW luxury lever has its own nested
        nibe.dhw_luxury_enabled flag (the dashboard switch Håkan asked
        for) — it can be off even while nibe.enabled (the heating-boost
        master switch) is on, and vice versa; decide_dhw_luxury() itself
        treats enabled=False as a pure no-op (see that function's own
        docstring), so it's passed straight through from settings here
        rather than gated a second time in this method.

        On disable, this method deliberately does NOT force either
        register back to a specific state — see NibeController's own
        docstring on the lack of a hardware fail-safe.

        Fas 4b: the watchdog covering "HA/this add-on went down mid-boost"
        is now built (see NibeController.get_heat_offset/
        seconds_since_last_contact and decide_heating_boost's
        watchdog_reset handling) — this method's own job is just to make
        the heartbeat read every tick, unconditionally, so the watchdog
        clock actually advances.
        """
        nibe_settings = self.settings_store.get_section("nibe")
        if not nibe_settings.get("enabled", False):
            self.nibe_heating_last_decision = None
            self.nibe_dhw_last_decision = None
            self.nibe_dhw_boost_last_decision = None
            # Fas 4e: also clear the anti-flap/legionella-guard state so a
            # later re-enable starts fresh rather than replaying stale
            # timing against a pump state this add-on hasn't touched since.
            self.nibe_heat_offset_last_applied_c = None
            self.nibe_heat_offset_last_changed_monotonic = None
            self.nibe_dhw_last_non_economy_monotonic = None
            # Same "no hardware fail-safe on this master switch" tradeoff
            # NibeController's own docstring already documents for
            # heat_offset/dhw comfort mode — turning nibe.enabled off does
            # NOT restore the Luxury temperature band if a boost happened
            # to be active at that moment. Re-enabling nibe.enabled (with
            # dhw_price_control_enabled + dhw_boost_enabled still on) will
            # itself clean up any such residue within one cycle, same as
            # the disabled_reset_band path below.
            return

        # Watchdog heartbeat (Fas 4b): always attempted, even on cycles
        # where the value itself isn't otherwise used, so a real pump
        # disconnect is caught regardless of what triggered this tick.
        # This is a pure read — never gated by test_mode/demo_mode, same
        # as every other NibeController read.
        self.nibe_controller.get_heat_offset()
        seconds_since_last_nibe_contact = (
            self.nibe_controller.seconds_since_last_contact()
        )

        governor_settings = self.settings_store.get_section("governor")
        governor_enabled = governor_settings.get("enabled", False)
        target_kw = governor_settings.get(
            "target_kw", peak_governor.DEFAULT_TARGET_KW
        )
        current_kw = self.perific_reader.get_power_total_kw()

        export_power_w = self.ha_controller.get_export_power()
        solar_surplus_kw = (
            None if export_power_w is None else export_power_w / 1000.0
        )

        spot_price_ore, today_prices_ore = self._read_today_prices_ore()

        cheap_price_percentile = nibe_settings.get(
            "cheap_price_percentile", nibe_decision.DEFAULT_CHEAP_PRICE_PERCENTILE
        )
        min_solar_surplus_kw = nibe_settings.get(
            "min_solar_surplus_kw", nibe_decision.DEFAULT_MIN_SOLAR_SURPLUS_KW
        )

        # Fas 4c (2026-09-25): forward-looking price window for the
        # predictive pre-heat lever — see nibe_decision's THIRD LEVER
        # section. Gathered unconditionally (cheap, pure reads, same
        # "always compute, let the pure function decide whether to use it"
        # shape as every other input above) even though it's a no-op in
        # decide_heating_boost() unless price_spike_boost_enabled is set.
        price_spike_lookahead_hours = nibe_settings.get(
            "price_spike_lookahead_hours",
            nibe_decision.DEFAULT_PRICE_SPIKE_LOOKAHEAD_HOURS,
        )
        upcoming_prices_ore, all_known_prices_ore = self._read_upcoming_prices_ore(
            today_prices_ore, price_spike_lookahead_hours
        )

        # Fas 4d (2026-09-26): degree-minutes floor — see nibe_decision's
        # FOURTH LEVER section. A raw read, not a NibeController method
        # (this add-on never writes this register — see controller.py's
        # BLOCKED write-safety tier). Always gathered and passed, same as
        # every other input above — it's decide_heating_boost()'s own job
        # to decide it matters, not this method's.
        degree_minutes_raw = self._read_raw_entity_state(NIBE_DEGREE_MINUTES_ENTITY)
        try:
            degree_minutes = None if degree_minutes_raw is None else float(degree_minutes_raw)
        except ValueError:
            degree_minutes = None

        # Fas 4f (2026-10-09): indoor-temperature ceiling — see
        # nibe_decision's EIGHTH LEVER section. A raw attribute read, same
        # "always gathered, let the pure function decide whether it
        # matters" shape as degree_minutes above.
        indoor_temp_raw = self._read_raw_entity_attribute(
            NIBE_INDOOR_TEMP_ENTITY, "current_temperature"
        )
        try:
            indoor_temp_c = None if indoor_temp_raw is None else float(indoor_temp_raw)
        except (TypeError, ValueError):
            indoor_temp_c = None

        # NINTH LEVER (2026-10-13): DHW tank temperature — see
        # nibe_decision's NINTH LEVER section (decide_dhw_price_control's
        # tank floor). Same "always gathered, let the pure function decide"
        # shape as indoor_temp_c above.
        dhw_tank_temp_raw = self._read_raw_entity_attribute(
            NIBE_DHW_TANK_TEMP_ENTITY, "current_temperature"
        )
        try:
            dhw_tank_temp_c = (
                None if dhw_tank_temp_raw is None else float(dhw_tank_temp_raw)
            )
        except (TypeError, ValueError):
            dhw_tank_temp_c = None

        # Fas 4e (2026-09-26): anti-flap/hysteresis inputs — see
        # nibe_decision's SIXTH section. seconds_since_offset_last_changed
        # is computed from the *previous* tick's stored timestamp, before
        # this tick's state update below.
        #
        # 2026-11-29 fix: nibe_heat_offset_last_applied_c/
        # _last_changed_monotonic are plain in-memory attributes — they
        # start (and restart) as None, which decide_heating_boost reads as
        # "no proof of a recent change" and lets straight through with no
        # cooldown at all. That's correct for a genuine fresh install, but
        # every add-on restart hit the same reset, silently re-arming the
        # 20-minute anti-flap window to zero regardless of how recently
        # the register had actually last changed. Before trusting a bare
        # None here, try once to reconstruct the real state from HA's own
        # last_changed timestamp for the register — same data a human
        # checking the entity's history page would see — so a restart
        # can't quietly disable the cooldown for its first upgrade.
        if self.nibe_heat_offset_last_applied_c is None:
            seeded = self.nibe_controller.get_heat_offset_with_change_age()
            if seeded is not None:
                seeded_value, seeded_age_s = seeded
                self.nibe_heat_offset_last_applied_c = int(seeded_value)
                self.nibe_heat_offset_last_changed_monotonic = (
                    time.monotonic() - seeded_age_s
                )
                logger.info(
                    "Seeded heat-offset anti-flap state from HA: %s, last "
                    "changed %.0fs ago",
                    self.nibe_heat_offset_last_applied_c,
                    seeded_age_s,
                )

        seconds_since_offset_last_changed = (
            None
            if self.nibe_heat_offset_last_changed_monotonic is None
            else time.monotonic() - self.nibe_heat_offset_last_changed_monotonic
        )

        heating_decision = nibe_decision.decide_heating_boost(
            spot_price_ore_per_kwh=spot_price_ore,
            today_prices_ore_per_kwh=today_prices_ore,
            solar_surplus_kw=solar_surplus_kw,
            governor_enabled=governor_enabled,
            current_kw=current_kw,
            target_kw=target_kw,
            seconds_since_last_nibe_contact=seconds_since_last_nibe_contact,
            cheap_price_percentile=cheap_price_percentile,
            min_solar_surplus_kw=min_solar_surplus_kw,
            price_spike_boost_enabled=nibe_settings.get(
                "price_spike_boost_enabled", False
            ),
            upcoming_prices_ore_per_kwh=upcoming_prices_ore,
            all_known_prices_ore_per_kwh=all_known_prices_ore,
            price_spike_percentile=nibe_settings.get(
                "price_spike_percentile", nibe_decision.DEFAULT_PRICE_SPIKE_PERCENTILE
            ),
            price_spike_min_delta_ore=nibe_settings.get(
                "price_spike_min_delta_ore",
                nibe_decision.DEFAULT_PRICE_SPIKE_MIN_DELTA_ORE,
            ),
            degree_minutes=degree_minutes,
            degree_minutes_floor=nibe_settings.get(
                "degree_minutes_floor", nibe_decision.DEFAULT_DEGREE_MINUTES_FLOOR
            ),
            price_reduction_enabled=nibe_settings.get(
                "price_reduction_enabled", False
            ),
            expensive_price_percentile=nibe_settings.get(
                "expensive_price_percentile",
                nibe_decision.DEFAULT_EXPENSIVE_PRICE_PERCENTILE,
            ),
            heat_offset_reduction_c=nibe_settings.get(
                "heat_offset_reduction_c",
                nibe_decision.DEFAULT_HEAT_OFFSET_REDUCTION_C,
            ),
            previous_heat_offset_c=self.nibe_heat_offset_last_applied_c,
            seconds_since_offset_last_changed=seconds_since_offset_last_changed,
            upgrade_cooldown_s=nibe_settings.get(
                "upgrade_cooldown_s", nibe_decision.DEFAULT_UPGRADE_COOLDOWN_S
            ),
            indoor_temp_c=indoor_temp_c,
            max_indoor_temp_c=nibe_settings.get(
                "max_indoor_temp_c", nibe_decision.DEFAULT_MAX_INDOOR_TEMP_C
            ),
        )
        self.nibe_heating_last_decision = heating_decision
        if heating_decision.heat_offset_c is not None:
            value_changed = (
                self.nibe_heat_offset_last_applied_c is None
                or heating_decision.heat_offset_c != self.nibe_heat_offset_last_applied_c
            )
            # Update the anti-flap clock BEFORE applying, so it reflects
            # this cycle's actual change (or lack of one) for next time.
            if value_changed:
                self.nibe_heat_offset_last_changed_monotonic = time.monotonic()
            self.nibe_heat_offset_last_applied_c = heating_decision.heat_offset_c
            # 2026-11-29: only actually write the register when the value
            # is changing. This used to call set_heat_offset()
            # unconditionally every ~30s tick, rewriting the SAME value to
            # the pump dozens of times an hour even when nothing had
            # changed (visible in the add-on log as a "Nibe write sent"
            # line every single cycle, day and night). Harmless to the
            # heating itself, but needless Modbus traffic/register wear on
            # top of an already Modbus-constrained inverter/pump link —
            # and it made the add-on log far noisier than the actual
            # decision history, which complicated diagnosing the week's
            # flapping investigation. get_heat_offset()'s own heartbeat
            # read (just above, unconditional) still keeps the watchdog
            # alive regardless of whether this write happens.
            if value_changed:
                self.nibe_controller.set_heat_offset(heating_decision.heat_offset_c)

        # Fas 4e (2026-09-26): legionella-guard input — see nibe_decision's
        # SEVENTH section. Computed from the *previous* tick's stored
        # timestamp, before this tick's state update below.
        seconds_since_last_non_economy = (
            None
            if self.nibe_dhw_last_non_economy_monotonic is None
            else time.monotonic() - self.nibe_dhw_last_non_economy_monotonic
        )

        # NINTH LEVER (2026-10-13): dhw_price_control and dhw_luxury both
        # write select.hot_water_comfort_mode_47041 — they must never run in
        # the same poll cycle (this is the "runtime" layer of the three-layer
        # mutual-exclusion guarantee; the other two are the structural
        # never-returns-luxury guarantee inside decide_dhw_price_control
        # itself, and the settings-validation cross-field check in
        # backend/api.py's PATCH /api/settings). Whichever lever is enabled
        # is the only one invoked below; if dhw_price_control_enabled is
        # False, behavior is byte-for-byte what it was before this lever
        # existed.
        if nibe_settings.get("dhw_price_control_enabled", False):
            dhw_decision = nibe_decision.decide_dhw_price_control(
                enabled=True,
                spot_price_ore_per_kwh=spot_price_ore,
                today_prices_ore_per_kwh=today_prices_ore,
                tank_temp_c=dhw_tank_temp_c,
                current_comfort_mode=self.nibe_controller.get_dhw_comfort_mode(),
                seconds_since_last_non_economy=seconds_since_last_non_economy,
                cheap_price_percentile=nibe_settings.get(
                    "dhw_price_control_cheap_percentile",
                    nibe_decision.DEFAULT_DHW_PRICE_CONTROL_CHEAP_PERCENTILE,
                ),
                expensive_price_percentile=nibe_settings.get(
                    "dhw_price_control_expensive_percentile",
                    nibe_decision.DEFAULT_DHW_PRICE_CONTROL_EXPENSIVE_PERCENTILE,
                ),
                tank_floor_c=nibe_settings.get(
                    "dhw_tank_floor_c", nibe_decision.DEFAULT_DHW_TANK_FLOOR_C
                ),
                max_continuous_economy_s=nibe_settings.get(
                    "dhw_price_control_max_economy_s",
                    nibe_decision.DEFAULT_DHW_PRICE_CONTROL_MAX_ECONOMY_S,
                ),
            )
        else:
            dhw_decision = nibe_decision.decide_dhw_luxury(
                enabled=nibe_settings.get("dhw_luxury_enabled", False),
                spot_price_ore_per_kwh=spot_price_ore,
                today_prices_ore_per_kwh=today_prices_ore,
                solar_surplus_kw=solar_surplus_kw,
                governor_enabled=governor_enabled,
                current_kw=current_kw,
                target_kw=target_kw,
                cheap_price_percentile=cheap_price_percentile,
                min_solar_surplus_kw=min_solar_surplus_kw,
                seconds_since_last_non_economy=seconds_since_last_non_economy,
                max_continuous_economy_s=nibe_settings.get(
                    "max_continuous_economy_s",
                    nibe_decision.DEFAULT_MAX_CONTINUOUS_ECONOMY_S,
                ),
                # Bug found 2026-10-07: without this, switching the dashboard
                # toggle off never undid a Luxury command this lever had
                # already sent — the pump stayed stuck in Luxury indefinitely.
                # A cheap extra GET (read-tier, always allowed) so
                # decide_dhw_luxury can detect and self-heal exactly that case.
                current_comfort_mode=self.nibe_controller.get_dhw_comfort_mode(),
            )
        self.nibe_dhw_last_decision = dhw_decision
        if dhw_decision.comfort_mode is None:
            # dhw_luxury_enabled is off — this add-on has no assurance about
            # the pump's actual DHW state, so don't let a stale clock carry
            # over to whenever the feature is turned back on.
            self.nibe_dhw_last_non_economy_monotonic = None
        elif self.nibe_dhw_last_non_economy_monotonic is None:
            # First tick since dhw_luxury_enabled turned on (or since this
            # add-on last (re)started) — start the clock now rather than
            # leaving it permanently None (which would silently disable the
            # guard forever) or assuming the worst about how long Economy
            # has already run.
            self.nibe_dhw_last_non_economy_monotonic = time.monotonic()
        elif dhw_decision.comfort_mode != "economy":
            self.nibe_dhw_last_non_economy_monotonic = time.monotonic()
        # else: comfort_mode == "economy" — leave the timestamp as-is so the
        # continuous-Economy duration keeps accumulating.

        if dhw_decision.comfort_mode == "luxury":
            self.nibe_controller.set_dhw_comfort_mode(DHW_COMFORT_MODE_LUXURY)
        elif dhw_decision.comfort_mode == "economy":
            self.nibe_controller.set_dhw_comfort_mode(DHW_COMFORT_MODE_ECONOMY)
        elif dhw_decision.comfort_mode == "normal":
            # Legionella guard (Fas 4e) — see nibe_decision's SEVENTH section.
            self.nibe_controller.set_dhw_comfort_mode(DHW_COMFORT_MODE_NORMAL)
        # comfort_mode is None only when dhw_luxury_enabled is False AND the
        # register isn't stuck on Luxury — deliberately don't touch it in
        # that case (see decide_dhw_luxury's own docstring).

        # TENTH LEVER (2026-11-21) — DHW boost toward ~55°C on cheap
        # price/solar surplus, layered on top of the NINTH LEVER's decision
        # just above; never modifies it. Only meaningful while
        # dhw_price_control_enabled is also on (price_control_status is the
        # single source of truth decide_dhw_boost() defers to) — if it's
        # off, dhw_decision above came from decide_dhw_luxury() instead and
        # has no comparable status, so this lever treats itself as disabled
        # for the cycle regardless of a stale dhw_boost_enabled=True left
        # over from before dhw_price_control_enabled was last turned off
        # (backend/api.py only blocks turning boost ON without its
        # prerequisite, never blocks turning price control back off).
        # Always called, same "always gathered, let the pure function
        # decide" shape as every other lever above — decide_dhw_boost()'s
        # own enabled=False branch already handles the no-op/residue-restore
        # case.
        el_add_power_raw = self._read_raw_entity_state(NIBE_EL_ADD_POWER_ENTITY)
        try:
            el_add_power_kw = (
                None if el_add_power_raw is None else float(el_add_power_raw)
            )
        except (TypeError, ValueError):
            el_add_power_kw = None

        dhw_price_control_enabled = nibe_settings.get(
            "dhw_price_control_enabled", False
        )
        boost_decision = nibe_decision.decide_dhw_boost(
            enabled=(
                dhw_price_control_enabled
                and nibe_settings.get("dhw_boost_enabled", False)
            ),
            price_control_status=(
                dhw_decision.status if dhw_price_control_enabled else "disabled"
            ),
            solar_surplus_kw=solar_surplus_kw,
            el_add_power_kw=el_add_power_kw,
            governor_enabled=governor_enabled,
            current_kw=current_kw,
            target_kw=target_kw,
            current_luxury_stop_temp_c=self.nibe_controller.get_dhw_luxury_stop_temp_c(),
            min_solar_surplus_kw=min_solar_surplus_kw,
            max_el_add_power_kw=nibe_settings.get(
                "dhw_boost_max_el_add_power_kw",
                nibe_decision.DEFAULT_DHW_BOOST_MAX_EL_ADD_POWER_KW,
            ),
            boost_start_temp_c=nibe_settings.get(
                "dhw_boost_start_temp_c",
                nibe_decision.DEFAULT_DHW_BOOST_START_TEMP_C,
            ),
            boost_stop_temp_c=nibe_settings.get(
                "dhw_boost_stop_temp_c",
                nibe_decision.DEFAULT_DHW_BOOST_STOP_TEMP_C,
            ),
        )
        self.nibe_dhw_boost_last_decision = boost_decision
        if (
            boost_decision.target_start_temp_c is not None
            and boost_decision.target_stop_temp_c is not None
        ):
            self.nibe_controller.set_dhw_luxury_temp_band(
                boost_decision.target_start_temp_c,
                boost_decision.target_stop_temp_c,
            )
        if boost_decision.comfort_mode == "luxury":
            # Overrides the NINTH LEVER's own comfort-mode write above for
            # this cycle only — decide_dhw_boost() only ever returns
            # "luxury" when price_control_status was proven
            # "normal_cheap_price" (never during a forced safety override),
            # so this never fights the tank-floor/max-economy-duration
            # guards.
            self.nibe_controller.set_dhw_comfort_mode(DHW_COMFORT_MODE_LUXURY)
        logger.info("nibe dhw boost: %s", boost_decision.reason)

        # ELEVENTH LEVER (Fas 8, 2026-12-07) — predictive DHW pre-heat from
        # a learned weekday/hour draw pattern. See core/nibe/
        # dhw_draw_pattern.py's and nibe_decision's own module docstrings
        # (ELEVENTH LEVER sections) for the full design.
        #
        # Learning step: record one observation per real hour boundary
        # crossed, from the tank-temperature reading already fetched above
        # (dhw_tank_temp_c). Deliberately NOT gated on
        # dhw_predictive_preheat_enabled or dhw_price_control_enabled — the
        # household's actual draw habit is worth learning regardless of
        # which DHW lever currently owns the comfort-mode register, so the
        # grid keeps accumulating evidence in the background even while
        # this specific lever stays off, exactly so there's already weeks
        # of history by the time it's turned on.
        now_local = time_utils.now()
        current_hour_key = now_local.strftime("%Y-%m-%dT%H")
        if (
            dhw_tank_temp_c is not None
            and self.nibe_dhw_draw_pattern_last_processed_hour_key
            != current_hour_key
        ):
            if (
                self.nibe_dhw_draw_pattern_last_processed_hour_key is not None
                and self.nibe_dhw_draw_pattern_hour_start_temp_c is not None
            ):
                # The hour being closed out is the PREVIOUS one — weekday/
                # hour must describe when the draw (or non-draw) actually
                # happened, not the hour that just started.
                previous_hour_dt = now_local - timedelta(hours=1)
                drop_c = (
                    self.nibe_dhw_draw_pattern_hour_start_temp_c - dhw_tank_temp_c
                )
                draw_detected = drop_c >= nibe_settings.get(
                    "dhw_draw_min_drop_c", DEFAULT_MIN_DRAW_DROP_C
                )
                self.nibe_dhw_draw_pattern_grid = update_draw_pattern(
                    self.nibe_dhw_draw_pattern_grid,
                    weekday=previous_hour_dt.weekday(),
                    hour=previous_hour_dt.hour,
                    draw_detected=draw_detected,
                )
                self.nibe_dhw_draw_pattern_store.save(
                    self.nibe_dhw_draw_pattern_grid
                )
            # First tick ever (last_processed_hour_key is still None): no
            # prior hour to diff against, so just start tracking from here
            # — one hour's worth of missed evidence, harmless and paid at
            # most once per process start.
            self.nibe_dhw_draw_pattern_last_processed_hour_key = current_hour_key
            self.nibe_dhw_draw_pattern_hour_start_temp_c = dhw_tank_temp_c

        prediction = predict_next_draw_hour(
            self.nibe_dhw_draw_pattern_grid,
            weekday=now_local.weekday(),
            start_hour=now_local.hour,
        )
        hours_until_draw = None
        if prediction.predicted and prediction.hour is not None:
            draw_dt = now_local.replace(
                hour=prediction.hour, minute=0, second=0, microsecond=0
            )
            hours_until_draw = max(0.0, (draw_dt - now_local).total_seconds() / 3600.0)

        predictive_decision = nibe_decision.decide_dhw_predictive_preheat(
            enabled=nibe_settings.get("dhw_predictive_preheat_enabled", False),
            price_control_status=(
                dhw_decision.status if dhw_price_control_enabled else "disabled"
            ),
            boost_comfort_mode=boost_decision.comfort_mode,
            draw_predicted=prediction.predicted,
            hours_until_draw=hours_until_draw,
            draw_confidence=prediction.confidence,
            spot_price_ore_per_kwh=spot_price_ore,
            upcoming_prices_ore_per_kwh=upcoming_prices_ore,
            preheat_window_hours=nibe_settings.get(
                "dhw_predictive_preheat_window_hours",
                nibe_decision.DEFAULT_PREHEAT_WINDOW_HOURS,
            ),
        )
        self.nibe_dhw_predictive_preheat_last_decision = predictive_decision
        if predictive_decision.comfort_mode == "normal":
            # Overrides the NINTH LEVER's held-Economy write for this cycle
            # only — decide_dhw_predictive_preheat() only ever returns
            # "normal" when price_control_status was proven
            # "held_economy_deadband" and the TENTH LEVER wasn't already
            # boosting to Luxury, so this never fights a safety override or
            # an already-hotter Luxury boost.
            self.nibe_controller.set_dhw_comfort_mode(DHW_COMFORT_MODE_NORMAL)
        logger.info(
            "nibe dhw predictive pre-heat: %s", predictive_decision.reason
        )

        # Savings/advisor view (Fas 9, 2026-12-07): recompute and persist
        # today-so-far's savings/shift totals once per real hour boundary —
        # same current_hour_key already computed above for the DHW
        # draw-pattern learner, reused here rather than a second clock read.
        # Hourly (not every 30s tick) is deliberate: this estimate only
        # changes once an hour at most (same reasoning useNibeSavings.ts's
        # own 5-minute poll cadence documents), and each recompute re-fetches
        # HA's history endpoint, so there's no reason to pay that cost more
        # than ~24 times a day. Persisting every hour (rather than once at
        # midnight) is what makes today's file a self-correcting running
        # total — see NibeSavingsStore's own docstring for why the LAST
        # write before a midnight rollover ends up standing as that day's
        # final record once a new day's file starts superseding it.
        if self.nibe_savings_last_processed_hour_key != current_hour_key:
            try:
                reduction_estimate, shift_estimate = compute_todays_nibe_estimates(
                    self
                )
                self.nibe_savings_store.save_day(
                    DailyNibeSavingsRecord(
                        date=now_local.date().isoformat(),
                        total_savings_kr=reduction_estimate.total_savings_kr,
                        total_avoided_kwh=reduction_estimate.total_avoided_kwh,
                        active_hours=reduction_estimate.active_hours,
                        total_shifted_value_kr=shift_estimate.total_shifted_value_kr,
                        total_shifted_kwh=shift_estimate.total_shifted_kwh,
                        boost_active_hours=shift_estimate.active_hours,
                        heat_loss_coefficient_kw_per_c=(
                            reduction_estimate.heat_loss_coefficient_kw_per_c
                        ),
                        assumed_cop=reduction_estimate.assumed_cop,
                    )
                )
            except Exception as e:
                # Never let a savings-persistence hiccup take down the rest
                # of this poll cycle's real pump control — same "log and
                # move on" stance as every other best-effort read in this
                # method.
                logger.warning("nibe savings rollover failed: %s", e)
            self.nibe_savings_last_processed_hour_key = current_hour_key

        if heating_decision.status in ("no_data", "watchdog_reset"):
            logger.warning("nibe heating: %s", heating_decision.reason)
        else:
            logger.debug("nibe heating: %s", heating_decision.reason)
        if dhw_decision.status in (
            "forced_normal_legionella_guard",
            "disabled_reset_from_luxury",
            "disabled_reset_from_economy",
            "forced_normal_tank_floor",
            "forced_normal_max_economy_duration",
        ):
            logger.warning("nibe dhw: %s", dhw_decision.reason)
        else:
            logger.debug("nibe dhw: %s", dhw_decision.reason)

    def _poll_battery_override(self) -> None:
        """Fas 6 (2026-10-09): the 30s tick for the manual force-charge
        override and anti-dormancy wake-up pulses — see
        core/bess/battery_override.py's module docstring for the full
        design, and punkt 33/34/40 of the project log for why Håkan asked
        for this (two confirmed BMS-dormancy incidents).

        Same cadence as _poll_ev_charging/_poll_nibe, and runs
        unconditionally (not gated on a single `enabled` flag the way
        those are) because a manual override request can arrive at any
        time regardless of whether anti-dormancy itself is turned on —
        battery_override.decide_forced_charge() is the one place that
        actually decides whether anything should happen this tick.

        This is the only place in the app that both reads
        battery_override.* from settings_store AND calls
        BatterySystemManager.poll_forced_charge() — see that method's own
        docstring for why the split is this way (BatterySystemManager
        never touches settings_store directly).
        """
        settings = self.settings_store.get_section("battery_override")

        override_until_raw = settings.get("override_force_charge_until")
        override_until = None
        if override_until_raw:
            try:
                override_until = datetime.fromisoformat(override_until_raw)
            except ValueError:
                logger.warning(
                    "Could not parse battery_override.override_force_charge_until "
                    "= %r — treating as no override requested",
                    override_until_raw,
                )

        decision = self.system.poll_forced_charge(
            override_until=override_until,
            anti_dormancy_enabled=settings.get("anti_dormancy_enabled", False),
            anti_dormancy_soc_threshold=settings.get(
                "anti_dormancy_soc_threshold",
                battery_override.DEFAULT_ANTI_DORMANCY_SOC_THRESHOLD,
            ),
            anti_dormancy_idle_minutes=settings.get(
                "anti_dormancy_idle_minutes",
                battery_override.DEFAULT_ANTI_DORMANCY_IDLE_MINUTES,
            ),
            anti_dormancy_pulse_minutes=settings.get(
                "anti_dormancy_pulse_minutes",
                battery_override.DEFAULT_ANTI_DORMANCY_PULSE_MINUTES,
            ),
        )

        if decision.override_cleared:
            # Persist the clear — poll_forced_charge only cleared its own
            # in-memory cache (self._override_until); settings_store is
            # this method's job, not BatterySystemManager's.
            settings["override_force_charge_until"] = None
            self.settings_store.save_section("battery_override", settings)

    def _poll_battery_health(self) -> None:
        """Fas 7 (2026-12-02): the 30s tick for the battery-charge-stall
        early-warning alert — see core/bess/battery_health.py's module
        docstring for the incident that motivated this (a days-long BMS
        communication stall that left the battery commanded to charge with
        zero actual current flowing, undetected until Håkan happened to
        look).

        Unlike _poll_battery_override, this touches no settings_store
        section and writes no hardware — BatterySystemManager.
        poll_battery_health() is entirely self-contained (reads its own
        already-tracked state) and records/clears the dashboard alert
        itself via the same runtime-failure-tracker surface every other
        banner in this app already uses, so there is nothing left for this
        method to do beyond calling it on the shared 30s cadence.
        """
        self.system.poll_battery_health()

    def _poll_staleness_watchdog(self) -> None:
        """Fas 11 (2026-12-19): slow-cadence cross-system staleness check
        — see core/monitoring/staleness_watchdog.py's own module docstring
        for the seven-week Perific cloud outage that motivated this and
        the burden-of-proof design (never alarm on a sensor this app
        simply couldn't read this cycle, only on a CONFIRMED frozen value
        older than its threshold).

        Runs every 5 minutes (CronTrigger, same cadence as
        refresh_health_check above) rather than on the 30s cadence the
        hardware-control poll jobs use — staleness thresholds here are
        measured in hours, so nothing is lost by checking this much less
        often, and it avoids adding extra HA round-trips to every 30s tick
        for a check that can never usefully fire more than once an hour
        anyway.

        Always runs, independent of every per-feature settings.enabled
        flag — same "never gates on a settings.enabled flag" contract
        _poll_diagnostics already follows for its own two always-on stats:
        a frozen sensor is worth knowing about whether or not the feature
        that happens to consume it is currently turned on.

        Reuses BatterySystemManager's existing RuntimeFailureTracker (via
        its record_runtime_failure_once/dismiss_runtime_failure_category
        passthroughs) rather than a new notification channel — the
        dashboard's existing failures banner already renders whatever
        category this records, no new API endpoint or frontend component
        needed.
        """
        now = time_utils.now()
        samples: dict[str, staleness_watchdog.SensorSample] = {}
        for sensor in STALENESS_WATCHED_SENSORS:
            result = self._read_raw_entity_state_and_changed(sensor.entity_id)
            if result is None:
                continue
            state, changed_at = result
            samples[sensor.entity_id] = staleness_watchdog.SensorSample(
                entity_id=sensor.entity_id, state=state, last_changed=changed_at
            )

        watchdog_result = staleness_watchdog.check_staleness(
            watched=STALENESS_WATCHED_SENSORS, samples=samples, now=now
        )

        for finding in watchdog_result.findings:
            age_desc = (
                f"{finding.stale_hours:.0f} timmar"
                if finding.stale_hours < 48
                else f"{finding.stale_hours / 24:.1f} dygn"
            )
            logger.warning(
                "Staleness watchdog: %s has been frozen at %s for %s "
                "(threshold %.0fh)",
                finding.entity_id,
                finding.state,
                age_desc,
                finding.threshold_hours,
            )
            self.system.record_runtime_failure_once(
                category=f"staleness_{finding.entity_id}",
                operation=f"{finding.label} verkar ha fastnat",
                error=Exception(
                    f"{finding.label} har visat samma värde ({finding.state}) "
                    f"i {age_desc} — tröskelvärdet är "
                    f"{finding.threshold_hours:.0f} timmar. Kontrollera om "
                    "datakällan tappat kontakten."
                ),
                context={
                    "entity_id": finding.entity_id,
                    "stale_hours": finding.stale_hours,
                    "state": finding.state,
                },
            )

        for entity_id in watchdog_result.ok_entity_ids:
            self.system.dismiss_runtime_failure_category(f"staleness_{entity_id}")

    def _load_options(self):
        """Load InfluxDB options from /data/options.json.

        In production: /data/options.json provided by Home Assistant add-on system.
        Contains only the influxdb section — all operational settings live in
        /data/bess_settings.json managed by SettingsStore.
        """
        options_json = "/data/options.json"

        if os.path.isfile(options_json):
            try:
                with open(options_json, encoding="utf-8") as f:
                    options = json.load(f)
                    logger.info(f"Loaded options from {options_json}")
            except Exception as e:
                logger.error(f"Error loading options from {options_json}: {e!s}")
                raise RuntimeError(
                    f"Failed to load configuration from {options_json}. " f"Error: {e}"
                ) from e
        else:
            logger.info(
                f"No configuration file at {options_json}, starting with defaults"
            )
            options = {}

        return options

    def refresh_service_domain(self) -> None:
        """Sync the live ha_controller.service_domain from persisted settings.

        Like ha_controller.sensors, this is a plain copy taken at init — an
        inverter platform switch changes which vendor domain the platform
        resolves to, and an explicit inverter.service_domain override
        changes it directly. Call this after any settings mutation that can
        touch the inverter section, or vendor service calls keep targeting
        the previous integration until the next restart.
        """
        self.ha_controller.service_domain = self.settings_store.get_service_domain()

    def refresh_power_polarities(self) -> None:
        """Sync both live signed-sensor polarities from persisted settings.

        Like service_domain, these are plain copies taken at init — an
        inverter platform switch changes which sign conventions (if any)
        apply to a shared signed grid-power sensor (#475/#438) and to a
        shared signed battery-power sensor (#542). Call this after any
        settings mutation that can touch the inverter section.
        """
        self.ha_controller.grid_power_polarity = (
            self.settings_store.get_grid_power_polarity()
        )
        self.ha_controller.battery_power_polarity = (
            self.settings_store.get_battery_power_polarity()
        )

    def apply_discovered_config(
        self,
        sensor_map: dict,
        nordpool_area: str | None = None,
        nordpool_config_entry_id: str | None = None,
        growatt_device_id: str | None = None,
        huawei_device_id: str | None = None,
    ) -> None:
        """Persist discovered config and apply it to the running controller.

        Args:
            sensor_map: dict mapping bess_sensor_key → entity_id
            nordpool_area: Nordpool price area (e.g. "SE4")
            nordpool_config_entry_id: HA config entry ID for Nordpool integration
            growatt_device_id: HA device registry ID for Growatt device
            huawei_device_id: HA device registry ID for Huawei battery device
        """
        self.settings_store.apply_discovered(
            sensor_map=sensor_map,
            nordpool_area=nordpool_area,
            nordpool_config_entry_id=nordpool_config_entry_id,
            growatt_device_id=growatt_device_id,
            huawei_device_id=huawei_device_id,
        )

        # ha_controller.sensors is a live settings_store view (#334) — the
        # settings_store.apply_discovered() call above is already enough for
        # BESS to start using the newly discovered sensors immediately.
        if growatt_device_id:
            self.ha_controller.growatt_device_id = growatt_device_id
        if huawei_device_id:
            self.ha_controller.huawei_device_id = huawei_device_id
        if nordpool_area:
            self.system.price_manager.area = nordpool_area
            self.system.price_manager.clear_cache()
        if nordpool_config_entry_id:
            from core.bess.official_nordpool_source import OfficialNordpoolSource

            price_source = self.system.price_manager.price_source
            if isinstance(price_source, OfficialNordpoolSource):
                price_source.config_entry_id = nordpool_config_entry_id

    def start_scheduler(self) -> None:
        """Start the periodic scheduler if it is not already running.

        Called from ``start()`` during normal startup and from the setup-wizard
        endpoint on a fresh install once the system becomes configured.
        """
        if self.scheduler.running:
            return
        self._init_scheduler_jobs()
        logger.info("Scheduler started")

    def _on_job_missed(self, event) -> None:
        """Surface a coalesced scheduler misfire that would otherwise be silent.

        APScheduler's default coalesce=True drops a missed fire time with no
        log line at all (issue #403) — for update_schedule_quarterly this
        permanently lost a period's actuals with no trace it ever happened.
        Scoped to that job only; other jobs' misfires are not this issue.
        """
        if event.job_id != "update_schedule_quarterly":
            return
        logger.warning(
            f"Scheduled job '{event.job_id}' missed its "
            f"{event.scheduled_run_time:%H:%M} run — previous run still busy, "
            "misfire coalesced away"
        )
        self.system.record_scheduler_misfire(
            job_id=event.job_id,
            scheduled_run_time=event.scheduled_run_time,
        )

    def _init_scheduler_jobs(self):
        """Configure scheduler jobs."""

        # Quarterly schedule update (every 15 minutes: 0, 15, 30, 45)
        def update_schedule_quarterly():
            now = time_utils.now()
            current_period = now.hour * 4 + now.minute // 15
            self.system.update_battery_schedule(current_period=current_period)

        self.scheduler.add_job(
            update_schedule_quarterly,
            CronTrigger(minute="0,15,30,45"),
            id="update_schedule_quarterly",
            misfire_grace_time=30,  # Allow 30 seconds of misfire before warning
        )
        self.scheduler.add_listener(self._on_job_missed, EVENT_JOB_MISSED)

        # Next day preparation (daily at 23:55)
        def prepare_next_day():
            now = time_utils.now()
            current_period = now.hour * 4 + now.minute // 15
            self.system.update_battery_schedule(
                current_period=current_period, prepare_next_day=True
            )

        self.scheduler.add_job(
            prepare_next_day,
            CronTrigger(hour=23, minute=55),
            misfire_grace_time=30,  # Allow 30 seconds of misfire before warning
        )

        # Charging power adjustment (every 5 minutes)
        self.scheduler.add_job(
            self.system.adjust_charging_power,
            CronTrigger(minute="*/5"),
            misfire_grace_time=30,  # Allow 30 seconds of misfire before warning
        )

        # Discharge inhibit monitoring (every minute)
        self.scheduler.add_job(
            self.system.apply_discharge_inhibit,
            CronTrigger(minute="*"),
            misfire_grace_time=30,  # Allow 30 seconds of misfire before warning
        )

        # Live power-sample buffering for InfluxDB-free runtime gap-fill (#387)
        self.scheduler.add_job(
            self.system.sensor_collector.sample_live_power,
            CronTrigger(minute="*"),
            misfire_grace_time=30,  # Allow 30 seconds of misfire before warning
        )

        # Health check refresh (every 5 minutes) — so the dashboard banner
        # self-corrects if sensors recover after a transient failure, instead
        # of only refreshing at startup or on the next settings save.
        self.scheduler.add_job(
            self.system.refresh_health_check,
            CronTrigger(minute="*/5"),
            misfire_grace_time=30,  # Allow 30 seconds of misfire before warning
        )

        # Fas 5b: one shared 30s tick for both EV levers — the price/SOC
        # scheduler (Fas 5a) gates, then (unchanged) peak_governor (Fas 3b)
        # runs. Was two independent jobs through Fas 3b; merged into one so
        # they can't interleave — see _poll_ev_charging's own docstring.
        # Matches Perific One's own ~30s meter refresh, same cadence the
        # original peak_power_governor.py pyscript used. No-ops entirely
        # when both ev_scheduler.enabled and governor.enabled are False
        # (the shipped default for both), so this job runs from the start
        # rather than being started/stopped from the Settings toggles —
        # the toggles just decide whether each tick does anything.
        self.scheduler.add_job(
            self._poll_ev_charging,
            IntervalTrigger(seconds=30),
            id="ev_charging_poll",
            misfire_grace_time=30,
        )

        # Dashboard diagnostics (2026-09-03): battery SOC range + inverter
        # write-access state. Deliberately its own job, not folded into
        # ev_charging_poll above — that job's whole reason for being one
        # merged tick is to stop the EV levers (governor + ev_scheduler)
        # racing over the same Zaptec switch (see _poll_ev_charging's
        # docstring). Neither diagnostic here writes anything or shares
        # state with those levers, so there's no race to avoid and no
        # reason to couple this job's timing to theirs.
        self.scheduler.add_job(
            self._poll_diagnostics,
            IntervalTrigger(seconds=30),
            id="dashboard_diagnostics_poll",
            misfire_grace_time=30,
        )

        # Fas 4a: the Nibe module's own 30s tick — a separate job rather
        # than folded into ev_charging_poll above, since neither of Nibe's
        # two levers touches the Zaptec switch/current those exist to
        # serialize (see _poll_ev_charging's own docstring for why THAT
        # job is merged). No-ops entirely when nibe.enabled is False (the
        # shipped default), same convention as every other gated poll job.
        self.scheduler.add_job(
            self._poll_nibe,
            IntervalTrigger(seconds=30),
            id="nibe_poll",
            misfire_grace_time=30,
        )

        # Fas 6 (2026-10-09): manual force-charge override + anti-dormancy
        # wake-up pulses — see _poll_battery_override's own docstring. Same
        # 30s cadence as the other levers' poll jobs above; a separate job
        # rather than folded into ev_charging_poll/nibe_poll since neither
        # of those touches the battery's own grid_charge register.
        self.scheduler.add_job(
            self._poll_battery_override,
            IntervalTrigger(seconds=30),
            id="battery_override_poll",
            misfire_grace_time=30,
        )

        # Fas 7 (2026-12-02): early-warning alert for a commanded-but-not-
        # actually-charging battery — see _poll_battery_health's own
        # docstring and core/bess/battery_health.py's module docstring for
        # the incident that motivated this. Same 30s cadence as the other
        # poll jobs above; purely observational (no hardware writes), so it
        # is safe to run independently of battery_override_poll/nibe_poll.
        self.scheduler.add_job(
            self._poll_battery_health,
            IntervalTrigger(seconds=30),
            id="battery_health_poll",
            misfire_grace_time=30,
        )

        # Fas 11 (2026-12-19): cross-system staleness watchdog — see
        # _poll_staleness_watchdog's own docstring for why this runs every
        # 5 minutes (CronTrigger, same cadence as refresh_health_check
        # above) rather than on the 30s cadence every other poll job here
        # uses. Always runs, independent of every per-feature settings
        # toggle — see that method's docstring.
        self.scheduler.add_job(
            self._poll_staleness_watchdog,
            CronTrigger(minute="*/5"),
            id="staleness_watchdog_poll",
            misfire_grace_time=60,
        )

        # Give BSM access to the scheduler for one-shot retry jobs
        self.system.set_scheduler(self.scheduler)

        self.scheduler.start()

    def _apply_settings(self, options):
        """Apply all settings from the provided options dictionary.

        This consolidates settings application in one place, ensuring settings
        are applied as early as possible in the initialization process.

        All user-facing settings must be explicitly configured in config.yaml.
        No fallback defaults are provided to ensure deterministic behavior.

        Args:
            options: Dictionary containing all configuration options
        """
        try:
            if not options:
                raise ValueError("Configuration options are required but not provided")

            logger.debug(f"Applying settings: {json.dumps(options, indent=2)}")
            settings = build_system_settings(options)

            logger.debug(f"Formatted settings: {json.dumps(settings, indent=2)}")
            self.system.update_settings(settings)
            logger.info("All settings applied successfully")

        except Exception as e:
            logger.error(
                f"CRITICAL: Failed to apply settings from config.yaml: {e}",
                exc_info=True,
            )
            raise RuntimeError(
                f"Settings application failed - system cannot start safely. "
                f"Check config.yaml for invalid or missing settings. Error: {e}"
            ) from e

    def start(self):
        """Start the scheduler.

        On a fresh install the system is unconfigured — the web server starts
        but scheduling and hardware control are deferred until the user
        completes the setup wizard.
        """
        self.startup_status = "Connecting to Home Assistant..."
        self.system.start(status_callback=self._update_startup_status)

        if not self.system.is_configured:
            logger.info(
                "System unconfigured — scheduler deferred until setup is complete"
            )
            self.startup_complete = True
            return

        self.startup_status = "Running optimization..."
        now = time_utils.now()
        current_period = now.hour * 4 + now.minute // 15
        self.system.update_battery_schedule(current_period=current_period)
        self.startup_status = "Starting scheduler..."
        self.start_scheduler()
        self.startup_complete = True

    def _update_startup_status(self, status: str) -> None:
        """Callback for BatterySystemManager to report startup progress."""
        self.startup_status = status

    def start_in_background(self):
        """Run start() in a background thread so uvicorn can bind immediately.

        On a configured system, start() runs health checks, fetches historical
        data from InfluxDB, and builds the first schedule — this can take
        10-60+ seconds.  Running it in a background thread lets the web server
        start serving immediately.  The dashboard shows an "Initializing"
        spinner until the schedule is ready.
        """

        def _run():
            try:
                self.start()
            except Exception:
                logger.exception("Background startup failed")
                self.startup_complete = True

        thread = threading.Thread(target=_run, name="bess-startup", daemon=True)
        thread.start()


# Global BESS controller instance
bess_controller = BESSController()
bess_controller.start_in_background()

# Get ingress base path, important for Home Assistant ingress
ingress_base_path = os.environ.get("INGRESS_BASE_PATH", "/local_bess_manager/ingress")


# Handle root and ingress paths
# index.html must not be cached — it contains hashed asset references that
# change on every build. Without no-cache, Safari and HA ingress may serve a
# stale index.html that still points to the old JS bundle after an update.
_INDEX_HEADERS = {"Cache-Control": "no-cache, no-store, must-revalidate"}


@app.get("/")
async def root_index():
    logger.info("Root path requested")
    return FileResponse("/app/frontend/index.html", headers=_INDEX_HEADERS)


# All API endpoints are found in api.py and are imported via the router
# The endpoints router is included in the app instance at the top of this file


# SPA catch-all: serve index.html for any path not matched by API or asset routes
@app.get("/{full_path:path}")
async def spa_fallback(full_path: str):
    return FileResponse("/app/frontend/index.html", headers=_INDEX_HEADERS)

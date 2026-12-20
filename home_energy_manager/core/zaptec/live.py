"""core.zaptec.live — a single real-time snapshot of the Zaptec charger's
current state, for the "Elbil" dashboard page (2026-12-20), same reasoning
as core.nibe.live for the "Nibe drift" page: history.py answers "what
happened over the last N hours/days", this answers "what is the charger
doing right now" — per-phase current/voltage, charging power, session
energy, assigned current, status text, and internal temperature.

Read-only, zero writes — ZaptecController already owns the two write
levers (set_available_current_a/pause_charging) this app actually uses;
this module only ever reads. Same "None means no data right now" / never
a fabricated zero convention as core.nibe.live.

WHY INDIVIDUAL /api/states/<id> CALLS, NOT ONE /api/states DUMP
    Identical reasoning to core.nibe.live's own section of the same name:
    Home Assistant's bulk /api/states endpoint has no entity filter, so
    one GET per needed entity (reusing a single requests.Session) stays
    proportional to what this page actually needs.

Entities confirmed live via ha_search (fuzzy match "gpn049831", 2026-12-20)
— see the project's elbil-sida-plan.md doc for the full list this was
chosen from.
"""

from __future__ import annotations

import logging

import requests

logger = logging.getLogger(__name__)

CHARGE_POWER_ENTITY = "sensor.gpn049831_laddeffekt"
SESSION_ENERGY_ENTITY = "sensor.gpn049831_laddat_denna_sessionen"
STATUS_ENTITY = "sensor.gpn049831_laddstatus"
ASSIGNED_CURRENT_ENTITY = "sensor.gpn049831_tilldelad_laddstrom"
CURRENT_PHASE_1_ENTITY = "sensor.gpn049831_strom_fas_1"
CURRENT_PHASE_2_ENTITY = "sensor.gpn049831_strom_fas_2"
CURRENT_PHASE_3_ENTITY = "sensor.gpn049831_strom_fas_3"
VOLTAGE_PHASE_1_ENTITY = "sensor.gpn049831_volt_fas_1"
VOLTAGE_PHASE_2_ENTITY = "sensor.gpn049831_volt_fas_2"
VOLTAGE_PHASE_3_ENTITY = "sensor.gpn049831_volt_fas_3"
INTERNAL_TEMP_ENTITY = "sensor.gpn049831_temperatur_intern"
CHARGER_ONLINE_ENTITY = "binary_sensor.gpn049831_online"
CHARGING_SWITCH_ENTITY = "switch.gpn049831_laddar"

# Plain state (no attribute) reads, split numeric vs. text/bool same as
# core.nibe.live's _PLAIN_STATE_ENTITIES/_NUMERIC_ENTITIES split.
_NUMERIC_ENTITIES = [
    CHARGE_POWER_ENTITY,
    SESSION_ENERGY_ENTITY,
    ASSIGNED_CURRENT_ENTITY,
    CURRENT_PHASE_1_ENTITY,
    CURRENT_PHASE_2_ENTITY,
    CURRENT_PHASE_3_ENTITY,
    VOLTAGE_PHASE_1_ENTITY,
    VOLTAGE_PHASE_2_ENTITY,
    VOLTAGE_PHASE_3_ENTITY,
    INTERNAL_TEMP_ENTITY,
]
_TEXT_ENTITIES = [STATUS_ENTITY]
_BOOL_ENTITIES = [CHARGER_ONLINE_ENTITY, CHARGING_SWITCH_ENTITY]

_ALL_ENTITIES = _NUMERIC_ENTITIES + _TEXT_ENTITIES + _BOOL_ENTITIES


def _safe_float(raw: object) -> float | None:
    try:
        return float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _get_state(
    session: requests.Session, base_url: str, headers: dict, entity_id: str
) -> dict | None:
    """One entity's raw HA state dict, or None on any failure/unavailable
    state. Identical shape to core.nibe.live._get_state."""
    url = f"{base_url}/api/states/{entity_id}"
    try:
        response = session.get(url, headers=headers, timeout=10)
        response.raise_for_status()
    except requests.RequestException as e:
        logger.warning("Could not reach Home Assistant for %s: %s", entity_id, e)
        return None

    try:
        data = response.json()
    except ValueError:
        return None

    if data.get("state") in ("unavailable", "unknown", None):
        return None
    return data


def fetch_live_snapshot(base_url: str, headers: dict) -> dict:
    """Fetch every entity the Elbil page's live card needs and return a
    flat, camelCase-keyed dict. A field is None whenever its entity is
    unavailable/unreachable — never a fabricated zero/"—"-worthy value, so
    the frontend can show its own "—" rather than a misleading 0.0kW while
    the car is actually just disconnected. Returns {} only if EVERY read
    fails; a partial read still returns whatever did succeed, same
    convention as core.nibe.live.fetch_live_snapshot.
    """
    session = requests.Session()
    try:
        plain: dict[str, dict | None] = {
            entity_id: _get_state(session, base_url, headers, entity_id)
            for entity_id in _ALL_ENTITIES
        }
    finally:
        session.close()

    if not any(plain.values()):
        return {}

    def state_of(entity_id: str) -> str | float | None:
        data = plain.get(entity_id)
        if data is None:
            return None
        raw = data.get("state")
        return _safe_float(raw) if entity_id in _NUMERIC_ENTITIES else raw

    def bool_of(entity_id: str) -> bool | None:
        raw = state_of(entity_id)
        return None if raw is None else raw == "on"

    return {
        "chargePowerKw": state_of(CHARGE_POWER_ENTITY),
        "sessionEnergyKwh": state_of(SESSION_ENERGY_ENTITY),
        "status": state_of(STATUS_ENTITY),
        "assignedCurrentA": state_of(ASSIGNED_CURRENT_ENTITY),
        "currentPhase1A": state_of(CURRENT_PHASE_1_ENTITY),
        "currentPhase2A": state_of(CURRENT_PHASE_2_ENTITY),
        "currentPhase3A": state_of(CURRENT_PHASE_3_ENTITY),
        "voltagePhase1V": state_of(VOLTAGE_PHASE_1_ENTITY),
        "voltagePhase2V": state_of(VOLTAGE_PHASE_2_ENTITY),
        "voltagePhase3V": state_of(VOLTAGE_PHASE_3_ENTITY),
        "internalTempC": state_of(INTERNAL_TEMP_ENTITY),
        "online": bool_of(CHARGER_ONLINE_ENTITY),
        "charging": bool_of(CHARGING_SWITCH_ENTITY),
    }

"""core.monitoring.staleness_watchdog — detect sensors that keep reporting
the same frozen value far longer than is plausible for a live measurement,
even though Home Assistant never marks them unavailable (Fas 11,
2026-12-19).

MOTIVATION
    Perific One's cloud integration kept returning a bit-for-bit identical
    current/power/energy-total reading for roughly seven weeks
    (2026-10-29 through 2026-12-19) after the physical device lost contact
    with Perific's cloud (confirmed root cause: a router replacement that
    silently broke its wifi, well after the usual "yellow blink" phase —
    see the project's own operational log). The entity's own `state`
    never became "unavailable"/"unknown" — the custom integration simply
    re-served its last cached cloud snapshot on every poll — so nothing in
    Home Assistant's own availability model, nor anything already built in
    this app, would ever have caught it. Håkan noticed only by chance,
    months later, after independently checking the Perific app.

    Håkan's own framing when asking for this: "Sådana här glapp på flera
    månader ska inte behöva förekomma" — and explicitly not limited to
    Perific: "bevakar om något liknande händer igen, både om perific
    trillar ur eller någon annan del av HEM."

DESIGN
    Same "burden of proof" convention as every other *_decision module in
    this app (core/nibe/decision.py, core/bess/battery_override.py,
    core/bess/battery_health.py): alert only on CONFIRMED staleness — a
    real `last_changed` timestamp older than the configured threshold —
    never on missing/unreadable data. A sensor this app currently can't
    read at all is a different, already-covered failure mode (an ordinary
    HA-read failure, logged and retried next cycle like every other poll
    in this app); conflating the two would mean a transient read hiccup
    gets reported as "frozen for weeks", which it demonstrably is not.

    `ignore_when_zero` exists because some watched sensors have a
    genuinely legitimate "stuck at exactly zero for hours" state that is
    normal operation, not staleness — Nibe's compressor power sits at
    0.0kW for long stretches whenever there is no heat demand. Perific's
    household power reading has no equivalent legitimate always-zero
    state (a home never draws literally 0W for hours), so it is never
    exempted this way.

    Pure functions only, same as every other module in this app's
    *_decision family — no HA calls, no clock reads beyond the `now`
    parameter the caller supplies. backend/app.py's _poll_staleness_watchdog
    does the actual HA reads and raises/clears dashboard alerts via the
    existing RuntimeFailureTracker (the same mechanism core/bess/
    battery_health.py's Fas 7 alert already uses) — no new notification
    channel or frontend component needed.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass


@dataclass(frozen=True)
class WatchedSensor:
    """One sensor this watchdog tracks for staleness.

    ignore_when_zero=True means a frozen reading of exactly 0 is treated
    as legitimate idle rather than staleness — see module docstring.
    """

    entity_id: str
    label: str
    max_staleness_hours: float
    ignore_when_zero: bool = False


@dataclass(frozen=True)
class SensorSample:
    """One entity's current reading, as read from Home Assistant this
    cycle. `last_changed` must be the timestamp Home Assistant itself last
    recorded a genuine value change — NOT merely the time of this poll —
    or every sensor would trivially look fresh every cycle regardless of
    whether its value actually moved.
    """

    entity_id: str
    state: str
    last_changed: datetime.datetime


@dataclass(frozen=True)
class StalenessFinding:
    """One sensor confirmed stale this cycle."""

    entity_id: str
    label: str
    state: str
    last_changed: datetime.datetime
    stale_hours: float
    threshold_hours: float


@dataclass(frozen=True)
class WatchdogResult:
    """What check_staleness() found this cycle, split into three disjoint
    entity_id sets so the caller can both raise new alerts and clear
    resolved ones without re-deriving anything itself.

    missing_entity_ids is deliberately informational only (see module
    docstring on burden of proof) — the caller should NOT raise a
    staleness alert for these, only skip them this cycle.
    """

    findings: list[StalenessFinding]
    ok_entity_ids: list[str]
    missing_entity_ids: list[str]


def check_staleness(
    *,
    watched: list[WatchedSensor],
    samples: dict[str, SensorSample],
    now: datetime.datetime,
) -> WatchdogResult:
    """Pure, read-only: compare each watched sensor's sample against its
    own staleness threshold.

    `samples` is keyed by entity_id. A watched sensor missing from it (the
    caller's read failed, or returned "unavailable"/"unknown" and filtered
    it out before calling this) goes to `missing_entity_ids` — that is
    NOT treated as a finding; see module docstring.
    """
    findings: list[StalenessFinding] = []
    ok_entity_ids: list[str] = []
    missing_entity_ids: list[str] = []

    for sensor in watched:
        sample = samples.get(sensor.entity_id)
        if sample is None:
            missing_entity_ids.append(sensor.entity_id)
            continue

        if sensor.ignore_when_zero:
            try:
                is_zero = float(sample.state) == 0.0
            except (TypeError, ValueError):
                is_zero = False
            if is_zero:
                ok_entity_ids.append(sensor.entity_id)
                continue

        stale_hours = (now - sample.last_changed).total_seconds() / 3600.0
        if stale_hours > sensor.max_staleness_hours:
            findings.append(
                StalenessFinding(
                    entity_id=sensor.entity_id,
                    label=sensor.label,
                    state=sample.state,
                    last_changed=sample.last_changed,
                    stale_hours=stale_hours,
                    threshold_hours=sensor.max_staleness_hours,
                )
            )
        else:
            ok_entity_ids.append(sensor.entity_id)

    return WatchdogResult(
        findings=findings,
        ok_entity_ids=ok_entity_ids,
        missing_entity_ids=missing_entity_ids,
    )

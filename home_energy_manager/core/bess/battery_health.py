"""Early-warning alert for a battery that is commanded to charge but shows
no charge current (Fas 7, 2026-12-02).

Motivation -- see the project's own operational log entries around
2026-11-29/2026-12-02: a Growatt BMS internal-communication stall left the
battery stuck for *days* -- grid_charge actively commanded (by the DP
schedule, a manual override, or an anti-dormancy pulse), Modbus TCP itself
reachable, yet zero charge current flowing and the inverter's own Fault
Mode/VPP-status entities quietly showing the problem the whole time. Nothing
caught it until Håkan happened to look. A hardware power-cycle of the BMS
fixed it immediately, so the fix isn't automatable -- but detecting the
*pattern* early enough for Håkan to notice and act is.

Deliberately built ONLY on signals this app already polls and trusts for
other purposes (self._desired_grid_charge, battery_override's own forced-
charge-window check, and the existing idle-power clock anti-dormancy already
maintains) rather than wiring in new, unverified sensor-suffix mappings for
the inverter's Fault Mode / communication-health entities -- those entities'
underlying unique_id suffixes are not confirmed for this platform, and a
missed/garbled mapping there would either silently never fire or, worse,
fire on noise. A stuck charge *command* with provably zero resulting power
for a sustained window is a strong, specific, false-positive-resistant
signal on its own: a healthy inverter starts drawing current within seconds
of being told to, not tens of minutes later.

Design mirrors core/bess/battery_override.py: a single pure decision
function, frozen dataclass result, burden-of-proof on missing data (never
trigger on an unknown, only on confirmed evidence), and one dedicated
ephemeral timestamp (charge_command_started_at, tracked by the caller --
see BatterySystemManager.poll_battery_health) that resets the moment the
command itself stops, so a routine "nothing to charge right now" period
can never be mistaken for a stall.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

# How long a charge command can run with provably zero power before this
# counts as a stall worth surfacing. Chosen well above any plausible
# inverter ramp-up/reporting latency (seconds, not minutes) while still
# being far short of the multi-day lag that let the real incident run
# undetected -- see module docstring.
DEFAULT_CHARGE_STALL_MINUTES = 20.0


@dataclass(frozen=True)
class BatteryHealthDecision:
    """What poll_battery_health() found on this tick. Pure data -- this
    module never mutates anything; the caller decides what to do with it
    (record/dismiss a dashboard alert), same split as ForcedChargeDecision.
    """

    active: bool
    reason: str  # "charge_stalled" | "none"
    stalled_minutes: float | None
    message: str  # human-readable summary, empty when not active


def decide_battery_health_alert(
    *,
    now: datetime.datetime,
    charge_commanded: bool,
    charge_command_started_at: datetime.datetime | None,
    last_nonzero_power_ts: datetime.datetime | None,
    stall_minutes_threshold: float = DEFAULT_CHARGE_STALL_MINUTES,
) -> BatteryHealthDecision:
    """Read-only: has a charge command been running long enough with zero
    observed power to count as a stall?

    charge_command_started_at is the caller's own tracked "when did the
    *current* commanded-charge streak begin" timestamp -- it must reset to
    None whenever charge_commanded goes False, so that a charge period
    starting right after a long, perfectly normal idle stretch is never
    mistaken for a stall the instant it begins (the idle clock predates the
    command and says nothing about this command's own outcome).
    """
    if not charge_commanded or charge_command_started_at is None:
        return BatteryHealthDecision(
            active=False, reason="none", stalled_minutes=None, message=""
        )

    command_minutes = (now - charge_command_started_at).total_seconds() / 60.0
    if command_minutes < stall_minutes_threshold:
        return BatteryHealthDecision(
            active=False, reason="none", stalled_minutes=None, message=""
        )

    # Burden of proof: only a *confirmed* nonzero reading since the command
    # began counts as evidence the command is working. No reading at all,
    # or one that predates this command, proves nothing happened yet.
    power_seen_since_command = (
        last_nonzero_power_ts is not None
        and last_nonzero_power_ts >= charge_command_started_at
    )
    if power_seen_since_command:
        return BatteryHealthDecision(
            active=False, reason="none", stalled_minutes=None, message=""
        )

    message = (
        f"Batteriladdning har varit kommenderad i {command_minutes:.0f} minuter "
        "utan att något laddeffekt har registrerats. Vid det senaste "
        "liknande fallet (2026-11/12) berodde detta på en intern BMS-"
        "kommunikationsstörning i växelriktaren som bara löstes av en "
        "fysisk ström-/omstart av batteriet -- kontrollera batteriet/"
        "växelriktaren."
    )
    return BatteryHealthDecision(
        active=True,
        reason="charge_stalled",
        stalled_minutes=command_minutes,
        message=message,
    )

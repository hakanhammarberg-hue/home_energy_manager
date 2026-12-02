"""Unit tests for core.bess.battery_health — pure function, no HA, no
mocking needed. Same convention as core/bess/tests/test_battery_override.py.

Run with `pytest` from the repo root.
"""

import datetime

from core.bess.battery_health import (
    DEFAULT_CHARGE_STALL_MINUTES,
    decide_battery_health_alert,
)

NOW = datetime.datetime(2026, 12, 2, 22, 0, 0)


def _decide(**overrides):
    defaults = dict(
        now=NOW,
        charge_commanded=True,
        charge_command_started_at=NOW
        - datetime.timedelta(minutes=DEFAULT_CHARGE_STALL_MINUTES + 1),
        last_nonzero_power_ts=None,
    )
    defaults.update(overrides)
    return decide_battery_health_alert(**defaults)


# ---------------------------------------------------------------------------
# No alert cases
# ---------------------------------------------------------------------------


def test_no_command_never_triggers():
    d = _decide(charge_commanded=False, charge_command_started_at=None)
    assert not d.active
    assert d.reason == "none"


def test_command_without_started_at_never_triggers():
    # Burden of proof: can't measure how long this command has run without
    # a start timestamp — never trigger on that unknown.
    d = _decide(charge_commanded=True, charge_command_started_at=None)
    assert not d.active


def test_command_not_running_long_enough_does_not_trigger():
    d = _decide(
        charge_command_started_at=NOW
        - datetime.timedelta(minutes=DEFAULT_CHARGE_STALL_MINUTES - 1),
        last_nonzero_power_ts=None,
    )
    assert not d.active


def test_power_seen_since_command_started_clears_immediately():
    d = _decide(
        charge_command_started_at=NOW - datetime.timedelta(minutes=60),
        last_nonzero_power_ts=NOW - datetime.timedelta(minutes=1),
    )
    assert not d.active
    assert d.reason == "none"


def test_power_seen_exactly_at_command_start_counts_as_working():
    started_at = NOW - datetime.timedelta(minutes=60)
    d = _decide(
        charge_command_started_at=started_at,
        last_nonzero_power_ts=started_at,
    )
    assert not d.active


def test_stale_power_reading_from_before_command_does_not_clear():
    # Power seen a long time before THIS command started proves nothing
    # about whether this command is working.
    d = _decide(
        charge_command_started_at=NOW
        - datetime.timedelta(minutes=DEFAULT_CHARGE_STALL_MINUTES + 5),
        last_nonzero_power_ts=NOW - datetime.timedelta(hours=5),
    )
    assert d.active


# ---------------------------------------------------------------------------
# Alert-active cases
# ---------------------------------------------------------------------------


def test_stall_triggers_after_threshold_with_no_power_ever():
    d = _decide(
        charge_command_started_at=NOW
        - datetime.timedelta(minutes=DEFAULT_CHARGE_STALL_MINUTES + 1),
        last_nonzero_power_ts=None,
    )
    assert d.active
    assert d.reason == "charge_stalled"
    assert d.stalled_minutes == DEFAULT_CHARGE_STALL_MINUTES + 1
    assert d.message


def test_stall_triggers_exactly_at_threshold():
    d = _decide(
        charge_command_started_at=NOW
        - datetime.timedelta(minutes=DEFAULT_CHARGE_STALL_MINUTES),
        last_nonzero_power_ts=None,
    )
    assert d.active


def test_stall_message_mentions_minutes():
    d = _decide(
        charge_command_started_at=NOW - datetime.timedelta(minutes=45),
        last_nonzero_power_ts=None,
    )
    assert d.active
    assert "45" in d.message


def test_custom_threshold_is_respected():
    d = _decide(
        charge_command_started_at=NOW - datetime.timedelta(minutes=10),
        last_nonzero_power_ts=None,
        stall_minutes_threshold=5.0,
    )
    assert d.active

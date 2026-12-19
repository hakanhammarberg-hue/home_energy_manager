"""Unit tests for core.monitoring.staleness_watchdog — pure functions, no
HA, no mocking needed. Run with `pytest` from the repo root (same
convention as core/zaptec/tests/test_scheduler.py).
"""

import datetime

from core.monitoring.staleness_watchdog import (
    SensorSample,
    WatchedSensor,
    check_staleness,
)

NOW = datetime.datetime(2026, 12, 19, 12, 0, 0)


def _sensor(**overrides):
    defaults = dict(
        entity_id="sensor.test",
        label="Test Sensor",
        max_staleness_hours=4.0,
        ignore_when_zero=False,
    )
    defaults.update(overrides)
    return WatchedSensor(**defaults)


def _sample(**overrides):
    defaults = dict(
        entity_id="sensor.test",
        state="2.6",
        last_changed=NOW - datetime.timedelta(hours=1),
    )
    defaults.update(overrides)
    return SensorSample(**defaults)


def test_fresh_sample_is_ok():
    result = check_staleness(
        watched=[_sensor()],
        samples={"sensor.test": _sample(last_changed=NOW - datetime.timedelta(hours=1))},
        now=NOW,
    )
    assert result.findings == []
    assert result.ok_entity_ids == ["sensor.test"]
    assert result.missing_entity_ids == []


def test_sample_exactly_at_threshold_is_still_ok():
    # Strict ">" comparison — exactly at the threshold should not alarm yet.
    result = check_staleness(
        watched=[_sensor(max_staleness_hours=4.0)],
        samples={"sensor.test": _sample(last_changed=NOW - datetime.timedelta(hours=4.0))},
        now=NOW,
    )
    assert result.findings == []
    assert result.ok_entity_ids == ["sensor.test"]


def test_stale_sample_past_threshold_is_a_finding():
    result = check_staleness(
        watched=[_sensor(max_staleness_hours=4.0, label="Perific effekt")],
        samples={
            "sensor.test": _sample(
                state="1.47671", last_changed=NOW - datetime.timedelta(hours=168)
            )
        },
        now=NOW,
    )
    assert len(result.findings) == 1
    finding = result.findings[0]
    assert finding.entity_id == "sensor.test"
    assert finding.label == "Perific effekt"
    assert finding.state == "1.47671"
    assert finding.threshold_hours == 4.0
    assert finding.stale_hours == 168.0
    assert result.ok_entity_ids == []


def test_missing_sample_is_not_a_finding():
    # Burden of proof: a sensor this cycle's caller couldn't read at all
    # must never be reported as "stale" — that would conflate a transient
    # read failure with a confirmed multi-hour frozen value.
    result = check_staleness(
        watched=[_sensor()],
        samples={},
        now=NOW,
    )
    assert result.findings == []
    assert result.ok_entity_ids == []
    assert result.missing_entity_ids == ["sensor.test"]


def test_ignore_when_zero_suppresses_a_frozen_zero():
    result = check_staleness(
        watched=[_sensor(ignore_when_zero=True, max_staleness_hours=4.0)],
        samples={
            "sensor.test": _sample(
                state="0.0", last_changed=NOW - datetime.timedelta(hours=200)
            )
        },
        now=NOW,
    )
    assert result.findings == []
    assert result.ok_entity_ids == ["sensor.test"]


def test_ignore_when_zero_still_alarms_on_frozen_nonzero():
    result = check_staleness(
        watched=[_sensor(ignore_when_zero=True, max_staleness_hours=4.0)],
        samples={
            "sensor.test": _sample(
                state="1.2", last_changed=NOW - datetime.timedelta(hours=200)
            )
        },
        now=NOW,
    )
    assert len(result.findings) == 1
    assert result.findings[0].state == "1.2"


def test_ignore_when_zero_handles_unparseable_state_as_not_zero():
    # A non-numeric state string (e.g. a text sensor) must not crash the
    # float() parse — falls through to the normal staleness check instead
    # of being silently treated as "zero, therefore fine".
    result = check_staleness(
        watched=[_sensor(ignore_when_zero=True, max_staleness_hours=4.0)],
        samples={
            "sensor.test": _sample(
                state="Standby", last_changed=NOW - datetime.timedelta(hours=200)
            )
        },
        now=NOW,
    )
    assert len(result.findings) == 1
    assert result.findings[0].state == "Standby"


def test_multiple_sensors_independently_evaluated():
    watched = [
        _sensor(entity_id="sensor.a", label="A", max_staleness_hours=4.0),
        _sensor(entity_id="sensor.b", label="B", max_staleness_hours=4.0),
        _sensor(entity_id="sensor.c", label="C", max_staleness_hours=4.0),
    ]
    samples = {
        "sensor.a": _sample(entity_id="sensor.a", last_changed=NOW - datetime.timedelta(hours=1)),
        "sensor.b": _sample(entity_id="sensor.b", last_changed=NOW - datetime.timedelta(hours=50)),
        # sensor.c missing entirely this cycle
    }
    result = check_staleness(watched=watched, samples=samples, now=NOW)
    assert result.ok_entity_ids == ["sensor.a"]
    assert [f.entity_id for f in result.findings] == ["sensor.b"]
    assert result.missing_entity_ids == ["sensor.c"]


def test_empty_watch_list_returns_empty_result():
    result = check_staleness(watched=[], samples={}, now=NOW)
    assert result.findings == []
    assert result.ok_entity_ids == []
    assert result.missing_entity_ids == []

"""Guard against config.yaml re-pinning HA_TEST_MODE for every boot.

Regression test for the 2026-09-24 - 2026-10-28 incident: config.yaml
carried an `environment: HA_TEST_MODE: "true"` block that forced EVERY
run of the add-on into simulated hardware writes for over a month,
completely independent of (and invisible from) the "Demo Mode" toggle in
Settings, which read "off" the entire time. backend/app.py's startup
wiring treats the environment variable as taking precedence over the
persisted demo_mode setting (intentional, for dev/CI use -- see its own
comment), so a stray "true" baked into the shipped manifest silently wins
over whatever Settings says, with no error, warning, or visible
contradiction anywhere except add-on logs ("[TEST MODE] Would call
service ..."). The visible symptom that surfaced it was the "Tvångsladda
batteri" dashboard button appearing to do nothing.

This test does not re-implement backend/app.py's precedence logic (that
is exercised by its own tests) -- it only pins down the one fact that
actually caused the incident: the shipped add-on manifest must not force
test mode on by itself.
"""

from pathlib import Path

import yaml

CONFIG_YAML_PATH = Path(__file__).resolve().parents[2] / "config.yaml"

_TRUTHY_ENV_STRINGS = {"true", "1", "yes"}


def test_config_yaml_does_not_force_test_mode() -> None:
    config = yaml.safe_load(CONFIG_YAML_PATH.read_text())

    environment = config.get("environment", {})
    ha_test_mode = environment.get("HA_TEST_MODE")

    assert ha_test_mode is None or str(ha_test_mode).strip().lower() not in (
        _TRUTHY_ENV_STRINGS
    ), (
        "config.yaml must not hardcode HA_TEST_MODE to a truthy value -- "
        "doing so silently overrides the Settings 'Demo Mode' toggle and "
        "simulates every hardware write (Growatt, Nibe, Zaptec) on every "
        "boot, exactly as it did from 2026-09-24 to 2026-10-28. Demo Mode "
        "should be controlled at runtime via Settings, not baked into the "
        "shipped manifest."
    )


def test_config_yaml_is_parseable_and_has_expected_shape() -> None:
    config = yaml.safe_load(CONFIG_YAML_PATH.read_text())

    assert config["slug"] == "home_energy_manager"
    assert isinstance(config["version"], str) and config["version"]

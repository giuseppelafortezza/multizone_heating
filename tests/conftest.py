"""Shared fixtures for Multizone Heating tests."""

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.multizone_heating.const import (
    ATTIC_UNIQUE_ID,
    CONF_ATTIC_CLIMATES,
    CONF_BOOST_HYSTERESIS,
    CONF_BOOST_START_DELAY,
    CONF_BOOST_STOP_DELAY,
    CONF_BOOST_THRESHOLD,
    CONF_CLIMATE,
    CONF_CLOUD_THRESHOLD,
    CONF_CYCLE_SECONDS,
    CONF_DELTA,
    CONF_ENGAGE_THRESHOLD,
    CONF_FILTER_TAU,
    CONF_GRID_INVERT,
    CONF_HEAT_PUMP_POWER,
    CONF_INPUT,
    CONF_LIMIT_SWITCH,
    CONF_MIN_RUN_MINUTES,
    CONF_NOTIFY_REPEAT,
    CONF_OUTPUT,
    CONF_RELEASE_THRESHOLD,
    CONF_TBOOST,
    CONF_TMAX,
    CONF_TMIN,
    CONF_USE_SUNSET,
    CONF_VALVE_ACTUATOR,
    CONF_WEATHER,
    DOMAIN,
    SUBENTRY_ATTIC,
    SUBENTRY_ZONE,
)

VALVE_ACTUATOR = "switch.ta1_output"

BASE_OPTIONS: dict[str, Any] = {
    CONF_VALVE_ACTUATOR: VALVE_ACTUATOR,
    CONF_CYCLE_SECONDS: 60,
    CONF_MIN_RUN_MINUTES: 60,
    CONF_ENGAGE_THRESHOLD: 0.2,
    CONF_RELEASE_THRESHOLD: 0.3,
    CONF_GRID_INVERT: False,
    CONF_HEAT_PUMP_POWER: 1.35,
    CONF_BOOST_THRESHOLD: 1.5,
    CONF_BOOST_HYSTERESIS: 0.3,
    CONF_FILTER_TAU: 10,
    CONF_BOOST_START_DELAY: 5,
    CONF_BOOST_STOP_DELAY: 10,
    CONF_WEATHER: "weather.home",
    CONF_CLOUD_THRESHOLD: 70,
    CONF_USE_SUNSET: True,
    CONF_NOTIFY_REPEAT: 30,
}


def zone_input(index: int, **overrides: Any) -> dict[str, Any]:
    """Return a complete zone form input for zone number ``index``."""
    return {
        "name": f"Zone {index}",
        CONF_CLIMATE: f"climate.zone_{index}",
        CONF_INPUT: f"binary_sensor.zone_{index}_input",
        CONF_OUTPUT: f"switch.zone_{index}_output",
        CONF_LIMIT_SWITCH: f"binary_sensor.zone_{index}_valve",
        CONF_DELTA: 0.5,
        CONF_TMIN: 15.0,
        CONF_TMAX: 30.0,
        CONF_TBOOST: 24.0,
        **overrides,
    }


def attic_input(**overrides: Any) -> dict[str, Any]:
    """Return a complete attic form input."""
    return {
        "name": "Mansarda",
        CONF_ATTIC_CLIMATES: [
            "climate.airleaf_1",
            "climate.airleaf_2",
            "climate.airleaf_3",
        ],
        CONF_LIMIT_SWITCH: "binary_sensor.attic_demand",
        **overrides,
    }


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading of custom integrations in every test."""
    return


@pytest.fixture
def mock_entry() -> MockConfigEntry:
    """Main entry with one zone (no attic)."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Multizone Heating",
        data={},
        options=dict(BASE_OPTIONS),
        subentries_data=[
            {
                "subentry_type": SUBENTRY_ZONE,
                "title": "Zone 1",
                "data": zone_input(1),
                "unique_id": "climate.zone_1",
            }
        ],
    )


@pytest.fixture
def mock_entry_with_attic() -> MockConfigEntry:
    """Main entry with one zone and the attic."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Multizone Heating",
        data={},
        options=dict(BASE_OPTIONS),
        subentries_data=[
            {
                "subentry_type": SUBENTRY_ZONE,
                "title": "Zone 1",
                "data": zone_input(1),
                "unique_id": "climate.zone_1",
            },
            {
                "subentry_type": SUBENTRY_ATTIC,
                "title": "Mansarda",
                "data": attic_input(),
                "unique_id": ATTIC_UNIQUE_ID,
            },
        ],
    )

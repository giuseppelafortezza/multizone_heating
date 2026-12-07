"""Tests for the controller (Phase 3): reading, actuation, persistence."""

from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.multizone_heating.const import DOMAIN, SUBENTRY_ZONE
from custom_components.multizone_heating.controller import (
    MultizoneHeatingController,
)
from custom_components.multizone_heating.engine import ForceReason, SystemState
from custom_components.multizone_heating.storage import storage_key

from .conftest import BASE_OPTIONS, VALVE_ACTUATOR, zone_input


@pytest.fixture(autouse=True)
def no_platforms() -> Iterator[None]:
    """Test the controller alone: the switch platform would replace the mocks."""
    with patch("custom_components.multizone_heating.PLATFORMS", []):
        yield


@pytest.fixture
def entry() -> MockConfigEntry:
    """Main entry with two zones."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Multizone Heating",
        data={},
        options=dict(BASE_OPTIONS),
        subentries_data=[
            {
                "subentry_type": SUBENTRY_ZONE,
                "title": f"Zone {index}",
                "data": zone_input(index),
                "unique_id": f"climate.zone_{index}",
            }
            for index in (1, 2)
        ],
    )


@pytest.fixture
def turn_on(hass: HomeAssistant) -> list[ServiceCall]:
    return async_mock_service(hass, "switch", "turn_on")


@pytest.fixture
def turn_off(hass: HomeAssistant) -> list[ServiceCall]:
    return async_mock_service(hass, "switch", "turn_off")


def zone_id(entry: MockConfigEntry, index: int) -> str:
    return next(
        sid for sid, sub in entry.subentries.items() if sub.title == f"Zone {index}"
    )


def set_zone(
    hass: HomeAssistant,
    index: int,
    *,
    t: float = 20.0,
    sp: float = 21.0,
    request: bool = False,
    output: bool = False,
) -> None:
    hass.states.async_set(
        f"climate.zone_{index}",
        "heat",
        {"current_temperature": t, "temperature": sp},
    )
    hass.states.async_set(
        f"binary_sensor.zone_{index}_input", STATE_ON if request else STATE_OFF
    )
    hass.states.async_set(
        f"switch.zone_{index}_output", STATE_ON if output else STATE_OFF
    )
    hass.states.async_set(f"binary_sensor.zone_{index}_valve", STATE_OFF)


def store(
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    *,
    control_active: bool,
    engine: dict[str, Any] | None = None,
    switches: dict[str, Any] | None = None,
) -> None:
    key = storage_key(entry.entry_id)
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {
            "engine": engine or {},
            "control_active": control_active,
            **({"switches": switches} if switches is not None else {}),
        },
    }


def stored(hass_storage: dict[str, Any], entry: MockConfigEntry) -> dict[str, Any]:
    return hass_storage[storage_key(entry.entry_id)]["data"]


async def setup(
    hass: HomeAssistant, entry: MockConfigEntry
) -> MultizoneHeatingController:
    # Some tests add the entry first, to know the subentry ids for the store
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data.controller


def outputs(calls: list[ServiceCall]) -> list[str]:
    return [call.data["entity_id"] for call in calls]


async def test_inactive_then_active_forces_and_renews(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    turn_on: list[ServiceCall],
    turn_off: list[ServiceCall],
) -> None:
    """Control off: no command. Control on: turn_on, repeated every cycle."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    set_zone(hass, 1, t=20.9, sp=21.0, request=True)  # engages aggregation
    set_zone(hass, 2, t=19.0, sp=21.0)

    controller = await setup(hass, entry)

    # First installation: control inactive, decisions computed but not sent
    assert controller.control_active is False
    assert controller.data is not None
    assert controller.data.decisions.forced_zones == {
        zone_id(entry, 2): (ForceReason.AGGREGATION,)
    }
    assert turn_on == [] and turn_off == []

    await controller.async_set_control_active(True)
    assert stored(hass_storage, entry)["control_active"] is True

    await controller.async_refresh()
    assert outputs(turn_on) == ["switch.zone_2_output"]
    await controller.async_refresh()
    assert outputs(turn_on) == ["switch.zone_2_output"] * 2  # Auto OFF renewal
    assert turn_off == []
    assert controller.data.decisions.system_state is SystemState.AGGREGATION

    await controller.async_set_control_active(False)
    await controller.async_refresh()
    assert len(turn_on) == 2


async def test_startup_turns_off_output_without_reason(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    turn_on: list[ServiceCall],
    turn_off: list[ServiceCall],
) -> None:
    """At startup an output left on without a reason is turned off."""
    store(hass_storage, entry, control_active=True)
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, output=True)
    set_zone(hass, 2)

    await setup(hass, entry)

    assert outputs(turn_off) == ["switch.zone_1_output"]
    assert turn_on == []


async def test_restart_during_min_run_resumes_saved_start(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    turn_on: list[ServiceCall],
    turn_off: list[ServiceCall],
) -> None:
    """Heat pump on at restart: saved start and run zones are resumed."""
    entry.add_to_hass(hass)
    started = dt_util.utcnow() - timedelta(minutes=10)
    store(
        hass_storage,
        entry,
        control_active=True,
        engine={
            "pdc_started": started.isoformat(),
            "starts_today": 1,
            "starts_date": dt_util.now().date().isoformat(),
            "run_zones": [zone_id(entry, 1)],
        },
    )
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    set_zone(hass, 1, t=21.2, sp=21.0)  # satisfied, no longer calling
    set_zone(hass, 2, t=22.0, sp=21.0)  # never active in this run

    controller = await setup(hass, entry)

    decisions = controller.data.decisions
    assert decisions.min_run_active is True
    assert timedelta(minutes=49) < decisions.min_run_remaining <= timedelta(minutes=50)
    assert decisions.starts_today == 1
    assert ForceReason.MIN_RUN in decisions.forced_zones[zone_id(entry, 1)]
    assert outputs(turn_on) == ["switch.zone_1_output"]
    assert stored(hass_storage, entry)["engine"]["pdc_started"] == started.isoformat()


async def test_restart_with_heat_pump_off_resets_saved_start(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    turn_on: list[ServiceCall],
) -> None:
    """Heat pump off at restart: the saved run state is cleared."""
    entry.add_to_hass(hass)
    store(
        hass_storage,
        entry,
        control_active=True,
        engine={
            "pdc_started": (dt_util.utcnow() - timedelta(minutes=10)).isoformat(),
            "run_zones": [zone_id(entry, 1)],
        },
    )
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=21.2, sp=21.0)
    set_zone(hass, 2)

    controller = await setup(hass, entry)

    assert controller.data.decisions.min_run_active is False
    assert turn_on == []
    engine = stored(hass_storage, entry)["engine"]
    assert engine["pdc_started"] is None
    assert engine["run_zones"] == []


async def test_restore_postponed_while_actuator_unavailable(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    turn_on: list[ServiceCall],
) -> None:
    """The saved run state survives cycles with the actuator unavailable."""
    entry.add_to_hass(hass)
    started = dt_util.utcnow() - timedelta(minutes=10)
    engine = {
        "pdc_started": started.isoformat(),
        "run_zones": [zone_id(entry, 1)],
    }
    store(hass_storage, entry, control_active=True, engine=engine)
    hass.states.async_set(VALVE_ACTUATOR, STATE_UNAVAILABLE)
    set_zone(hass, 1, t=21.2, sp=21.0)
    set_zone(hass, 2, t=22.0, sp=21.0)

    controller = await setup(hass, entry)

    assert controller.data.decisions.system_state is SystemState.ERROR
    assert stored(hass_storage, entry)["engine"] == engine  # not overwritten

    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    await controller.async_refresh()

    assert controller.data.decisions.min_run_active is True
    assert outputs(turn_on) == ["switch.zone_1_output"]
    assert stored(hass_storage, entry)["engine"]["pdc_started"] == started.isoformat()


async def test_no_command_until_actuator_read(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    turn_on: list[ServiceCall],
    turn_off: list[ServiceCall],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Actuator unavailable at startup: no command until it is read (10.24).

    The engine would treat the unknown heat pump as off and turn off the
    output forced for the minimum run time.
    """
    entry.add_to_hass(hass)
    started = dt_util.utcnow() - timedelta(minutes=10)
    store(
        hass_storage,
        entry,
        control_active=True,
        engine={"pdc_started": started.isoformat(), "run_zones": [zone_id(entry, 1)]},
    )
    hass.states.async_set(VALVE_ACTUATOR, STATE_UNAVAILABLE)
    set_zone(hass, 1, t=21.2, sp=21.0, output=True)  # forced before the restart
    set_zone(hass, 2, t=22.0, sp=21.0)

    controller = await setup(hass, entry)
    await controller.async_refresh()

    # The engine would turn the output off, but nothing is sent
    commands = controller.data.decisions.commands
    assert [c.zone_id for c in commands] == [zone_id(entry, 1)]
    assert turn_on == [] and turn_off == []
    assert caplog.text.count("output commands postponed") == 1

    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    await controller.async_refresh()

    assert outputs(turn_on) == ["switch.zone_1_output"]
    assert turn_off == []

"""Tests for the entities (Phase 4)."""

from datetime import timedelta
from itertools import combinations
import json
import logging
from pathlib import Path
from typing import Any
from unittest.mock import Mock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.multizone_heating.const import (
    CONF_ATTIC_CLIMATES,
    CONF_GRID_SENSOR,
    DOMAIN,
    SUBENTRY_ZONE,
)
from custom_components.multizone_heating.engine import (
    AnomalyType,
    ForceReason,
    ZoneDecision,
    ZoneParams,
    ZoneState,
)
from custom_components.multizone_heating.sensor import (
    OUTCOME_STATES,
    REASON_STATES,
    applied_setpoint,
    heat_pump_run_minutes,
    reason_state,
)
from custom_components.multizone_heating.storage import storage_key

from .conftest import BASE_OPTIONS, VALVE_ACTUATOR, attic_input, zone_input
from .test_controller import set_zone, store, stored, zone_id

COMPONENT_DIR = Path(__file__).parent.parent / "custom_components" / DOMAIN

GLOBAL_KEYS = {
    ("binary_sensor", "heat_pump_on"),
    ("sensor", "system_state"),
    ("sensor", "heat_pump_starts_today"),
    ("sensor", "min_run_remaining"),
    ("sensor", "heat_pump_run_time"),
    ("switch", "control_active"),
    ("switch", "notifications"),
    ("switch", "notify_boost"),
    ("switch", "notify_anomalies"),
    ("switch", "notify_system_state"),
}
BOOST_KEYS = {
    ("sensor", "filtered_surplus"),
    ("binary_sensor", "boost_active"),
    ("binary_sensor", "boost_available"),
}
ZONE_KEYS = {
    ("sensor", "force_reason"),
    ("sensor", "current_temperature"),
    ("sensor", "setpoint"),
    ("sensor", "applied_setpoint"),
    ("sensor", "setpoint_distance"),
    ("binary_sensor", "natural_demand"),
    ("binary_sensor", "forced"),
    ("binary_sensor", "valve_open"),
}
ZONE_DIAGNOSTIC_KEYS = {
    ("sensor", "dead_time"),
    ("sensor", "heating_rate"),
    ("sensor", "on_threshold"),
    ("sensor", "off_threshold"),
    ("sensor", "estimator_state"),
}
ATTIC_KEYS = ("dead_time", "heating_rate", "estimator_state")
ATTIC_CLIMATES = ("climate.airleaf_1", "climate.airleaf_2", "climate.airleaf_3")
NOTIFY_SWITCHES = ("notifications", "notify_boost", "notify_anomalies")


def make_entry(**options: Any) -> MockConfigEntry:
    """Main entry with two zones."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Multizone Heating",
        data={},
        options={**BASE_OPTIONS, **options},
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
def entry() -> MockConfigEntry:
    return make_entry()


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    if entry.entry_id not in hass.config_entries.async_entry_ids():
        entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    result = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert result is not None, unique_id
    return result


def global_id(hass: HomeAssistant, entry: MockConfigEntry, platform: str, key: str):
    return entity_id(hass, platform, f"{entry.entry_id}_{key}")


def zone_entity(
    hass: HomeAssistant, entry: MockConfigEntry, index: int, platform: str, key: str
) -> str:
    return entity_id(hass, platform, f"{zone_id(entry, index)}_{key}")


def state(hass: HomeAssistant, entity: str) -> Any:
    result = hass.states.get(entity)
    assert result is not None, entity
    return result


def registered(hass: HomeAssistant, entry: MockConfigEntry) -> list[er.RegistryEntry]:
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


# ---------------------------------------------------------------------------
# Forcing reason states
# ---------------------------------------------------------------------------


def test_reason_state_combines_base_reasons_in_fixed_order() -> None:
    """Every set of reasons maps to one of the 8 states, in a fixed order."""
    assert reason_state(()) == "none"
    assert reason_state((ForceReason.BOOST, ForceReason.AGGREGATION)) == (
        "aggregation_boost"
    )
    assert reason_state(list(ForceReason)[::-1]) == "aggregation_min_run_boost"
    states = {
        reason_state(combo)
        for size in range(len(ForceReason) + 1)
        for combo in combinations(ForceReason, size)
    }
    assert states == set(REASON_STATES)
    assert len(REASON_STATES) == 8

    # Every state is translated and has an icon (combinations use the default)
    strings = json.loads((COMPONENT_DIR / "strings.json").read_text())
    translated = strings["entity"]["sensor"]["force_reason"]["state"]
    assert set(translated) == set(REASON_STATES)
    icons = json.loads((COMPONENT_DIR / "icons.json").read_text())
    assert set(icons["entity"]["sensor"]["force_reason"]["state"]) <= set(REASON_STATES)


# ---------------------------------------------------------------------------
# Applied setpoint (10.33)
# ---------------------------------------------------------------------------


def forced(*reasons: ForceReason) -> ZoneDecision:
    return ZoneDecision(forced=bool(reasons), reasons=reasons)


@pytest.mark.parametrize(
    ("decision", "setpoint", "expected"),
    [
        # Not forced, aggregation, minimum run time: the thermostat setpoint
        (forced(), 21.0, (21.0, "thermostat")),
        (forced(ForceReason.AGGREGATION), 21.0, (21.0, "thermostat")),
        (forced(ForceReason.MIN_RUN), 21.0, (21.0, "thermostat")),
        # Boost (alone or with other reasons): the boost temperature
        (forced(ForceReason.BOOST), 21.0, (24.0, "boost")),
        (
            forced(ForceReason.MIN_RUN, ForceReason.BOOST),
            21.0,
            (24.0, "boost"),
        ),
        # Boost below the thermostat setpoint: the thermostat still leads
        (forced(ForceReason.BOOST), 24.5, (24.5, "thermostat")),
        (forced(ForceReason.BOOST), 24.0, (24.0, "thermostat")),
        # Setpoint unknown: boost temperature in boost, else unknown
        (forced(ForceReason.BOOST), None, (24.0, "boost")),
        (forced(), None, (None, "thermostat")),
    ],
)
def test_applied_setpoint_thermostat_or_boost(
    decision: ZoneDecision,
    setpoint: float | None,
    expected: tuple[float | None, str],
) -> None:
    """Boost temperature only when boosting above the thermostat setpoint."""
    reading = ZoneState(temperature=20.0, setpoint=setpoint)
    assert applied_setpoint(decision, reading, ZoneParams(tboost=24.0)) == expected


def test_applied_setpoint_source_translated() -> None:
    """Every source is translated in English and Italian."""
    for path in (
        COMPONENT_DIR / "strings.json",
        COMPONENT_DIR / "translations" / "en.json",
        COMPONENT_DIR / "translations" / "it.json",
    ):
        sensor = json.loads(path.read_text())["entity"]["sensor"]
        source = sensor["applied_setpoint"]["state_attributes"]["source"]
        assert set(source["state"]) == {"thermostat", "boost"}, path


# ---------------------------------------------------------------------------
# Creation, unique ids, devices
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", ["mock_entry", "mock_entry_with_attic"])
async def test_entities_created_with_and_without_attic(
    hass: HomeAssistant, request: pytest.FixtureRequest, fixture: str
) -> None:
    """Global and zone entities; the attic adds its thermostat diagnostics."""
    entry: MockConfigEntry = request.getfixturevalue(fixture)
    await setup(hass, entry)

    zone = next(
        sid for sid, sub in entry.subentries.items() if sub.subentry_type == "zone"
    )
    attic = next(
        (sid for sid, sub in entry.subentries.items() if sub.subentry_type == "attic"),
        None,
    )
    entries = registered(hass, entry)
    keys = {
        (e.domain, e.unique_id.removeprefix(f"{entry.entry_id}_"))
        for e in entries
        if e.config_subentry_id is None
    }
    zone_keys = {
        (e.domain, e.unique_id.removeprefix(f"{zone}_"))
        for e in entries
        if e.config_subentry_id == zone
    }
    attic_ids = {
        e.unique_id
        for e in entries
        if attic is not None and e.config_subentry_id == attic
    }
    assert keys == GLOBAL_KEYS
    assert zone_keys == ZONE_KEYS | ZONE_DIAGNOSTIC_KEYS
    expected_attic = (
        {f"{attic}_{c}_{k}" for c in ATTIC_CLIMATES for k in ATTIC_KEYS}
        if attic is not None
        else set()
    )
    assert attic_ids == expected_attic
    assert len(entries) == (
        len(GLOBAL_KEYS)
        + len(ZONE_KEYS)
        + len(ZONE_DIAGNOSTIC_KEYS)
        + len(expected_attic)
    )

    # Estimates are diagnostics
    for e in entries:
        if (e.domain, e.unique_id.removeprefix(f"{zone}_")) in ZONE_DIAGNOSTIC_KEYS or (
            e.unique_id in expected_attic
        ):
            assert e.entity_category is er.EntityCategory.DIAGNOSTIC

    # Attic device linked to its subentry
    if attic is not None:
        attic_device = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, attic), entry.entry_id
        )
        assert attic_device is not None
        assert attic_device.name == "Mansarda"
        assert attic_device.config_subentry_id == attic

    # Zone device linked to the subentry, global service device to the entry
    devices = dr.async_get(hass)
    zone_device = devices.async_get_device_by_identifier((DOMAIN, zone), entry.entry_id)
    assert zone_device is not None
    assert zone_device.name == "Zone 1"
    assert zone_device.config_entry_id == entry.entry_id
    assert zone_device.config_subentry_id == zone
    main_device = devices.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert main_device is not None
    assert main_device.config_subentry_id is None
    assert main_device.entry_type is dr.DeviceEntryType.SERVICE

    # Configuration category for the switches
    for e in entries:
        if e.domain == "switch":
            assert e.entity_category is er.EntityCategory.CONFIG


async def test_boost_entities_only_with_grid_sensor(hass: HomeAssistant) -> None:
    """Boost entities exist only with a grid sensor (10.2, 10.13)."""
    entry = make_entry(**{CONF_GRID_SENSOR: "sensor.grid_power"})
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)

    keys = {
        (e.domain, e.unique_id.removeprefix(f"{entry.entry_id}_"))
        for e in registered(hass, entry)
        if e.config_subentry_id is None
    }
    assert keys == GLOBAL_KEYS | BOOST_KEYS
    # Grid sensor missing: no surplus, boost off and not available
    surplus = state(hass, global_id(hass, entry, "sensor", "filtered_surplus"))
    assert surplus.state == STATE_UNKNOWN
    assert surplus.attributes["unit_of_measurement"] == "kW"
    boost = global_id(hass, entry, "binary_sensor", "boost_active")
    assert state(hass, boost).state == STATE_OFF
    available = state(hass, global_id(hass, entry, "binary_sensor", "boost_available"))
    assert available.state == STATE_OFF
    assert available.attributes["blocker"] == "grid_unavailable"


async def test_removing_zone_removes_its_device_and_entities(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Entities and device of a zone belong to its subentry."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)
    zone2 = zone_id(entry, 2)

    assert hass.config_entries.async_remove_subentry(entry, zone2)
    await hass.async_block_till_done()

    devices = dr.async_get(hass)
    assert (
        devices.async_get_device_by_identifier((DOMAIN, zone2), entry.entry_id) is None
    )
    assert not [e for e in registered(hass, entry) if e.config_subentry_id == zone2]
    assert [e for e in registered(hass, entry) if e.config_subentry_id is not None]


# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------


async def test_states_follow_the_cycle(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Zone and global entities reflect the decisions of the last cycle."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    set_zone(hass, 1, t=20.9, sp=21.0, request=True)  # engages aggregation
    set_zone(hass, 2, t=19.0, sp=21.0)
    await setup(hass, entry)

    # Zone 1 calls, zone 2 is forced by aggregation
    demand1 = zone_entity(hass, entry, 1, "binary_sensor", "natural_demand")
    demand2 = zone_entity(hass, entry, 2, "binary_sensor", "natural_demand")
    forced1 = zone_entity(hass, entry, 1, "binary_sensor", "forced")
    forced2 = zone_entity(hass, entry, 2, "binary_sensor", "forced")
    reason2 = zone_entity(hass, entry, 2, "sensor", "force_reason")
    reason1 = zone_entity(hass, entry, 1, "sensor", "force_reason")
    distance2 = zone_entity(hass, entry, 2, "sensor", "setpoint_distance")
    assert state(hass, demand1).state == STATE_ON
    assert state(hass, demand2).state == STATE_OFF
    assert state(hass, forced1).state == STATE_OFF
    assert state(hass, forced2).state == STATE_ON
    assert state(hass, reason1).state == "none"
    assert state(hass, reason1).attributes["reasons"] == []
    assert state(hass, reason2).state == "aggregation"
    assert state(hass, reason2).attributes["reasons"] == ["aggregation"]
    # Temperature - setpoint (10.25): 19.0 - 21.0
    assert float(state(hass, distance2).state) == pytest.approx(-2.0)
    assert state(hass, distance2).attributes["unit_of_measurement"] == "°C"
    # Aggregation heats towards the thermostat setpoint (10.33)
    applied2 = state(hass, zone_entity(hass, entry, 2, "sensor", "applied_setpoint"))
    assert float(applied2.state) == pytest.approx(21.0)
    assert applied2.attributes["source"] == "thermostat"
    assert applied2.attributes["unit_of_measurement"] == "°C"
    assert applied2.attributes["device_class"] == "temperature"

    system = state(hass, global_id(hass, entry, "sensor", "system_state"))
    assert system.state == "aggregation"
    assert system.attributes["control_active"] is False
    assert system.attributes["forced_zones"] == {"Zone 2": ["aggregation"]}
    # Heat pump already on at startup: minimum run from last_changed (~60 min)
    assert 59 <= system.attributes["min_run_remaining"] <= 60
    remaining = state(hass, global_id(hass, entry, "sensor", "min_run_remaining"))
    assert 59 <= float(remaining.state) <= 60
    starts = state(hass, global_id(hass, entry, "sensor", "heat_pump_starts_today"))
    assert starts.state == "0"

    # Input of zone 1 unavailable: its natural demand becomes unavailable
    hass.states.async_set("binary_sensor.zone_1_input", STATE_UNAVAILABLE)
    await entry.runtime_data.controller.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, demand1).state == STATE_UNAVAILABLE
    assert state(hass, forced1).state == STATE_OFF

    # Heat pump stops: no forcing, system off
    hass.states.async_set("binary_sensor.zone_1_input", STATE_OFF)
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    await entry.runtime_data.controller.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, forced2).state == STATE_OFF
    assert state(hass, reason2).state == "none"
    system = state(hass, global_id(hass, entry, "sensor", "system_state"))
    assert system.state == "off"
    assert system.attributes["forced_zones"] == {}
    assert float(state(hass, remaining.entity_id).state) == 0


async def test_heat_pump_running_time(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, entry: MockConfigEntry
) -> None:
    """Minutes since the heat pump started; 0 when it is off (10.37)."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)
    run_time = global_id(hass, entry, "sensor", "heat_pump_run_time")
    assert run_time == "sensor.multizone_heating_heat_pump_running_time"
    assert float(state(hass, run_time).state) == 0
    assert state(hass, run_time).attributes["unit_of_measurement"] == "min"
    assert state(hass, run_time).attributes["device_class"] == "duration"
    assert state(hass, run_time).name == "Multizone Heating Heat pump running time"

    # Start at this cycle, then 25 minutes of running
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    await tick(hass, entry, freezer)
    assert float(state(hass, run_time).state) == 0
    for _ in range(25):
        await tick(hass, entry, freezer)
    assert float(state(hass, run_time).state) == pytest.approx(25.0)

    # The start survives a reload (persisted, REQUIREMENTS 4.2)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await tick(hass, entry, freezer)
    assert float(state(hass, run_time).state) == pytest.approx(26.0)

    # Heat pump off: back to 0
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    await tick(hass, entry, freezer)
    assert float(state(hass, run_time).state) == 0


def test_heat_pump_run_minutes_unknown_start() -> None:
    """Heat pump on without a known start: unknown, not 0."""
    decisions = Mock(pdc_on=True, memory=Mock(pdc_started=None))
    cycle = Mock(decisions=decisions)
    assert heat_pump_run_minutes(cycle) is None


async def test_zone_temperature_and_setpoint_distance(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Current temperature and T - SP: negative below, positive above (10.25-26)."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=19.5, sp=21.0)
    set_zone(hass, 2, t=21.5, sp=21.0)
    await setup(hass, entry)

    temperature1 = zone_entity(hass, entry, 1, "sensor", "current_temperature")
    temperature2 = zone_entity(hass, entry, 2, "sensor", "current_temperature")
    distance1 = zone_entity(hass, entry, 1, "sensor", "setpoint_distance")
    distance2 = zone_entity(hass, entry, 2, "sensor", "setpoint_distance")
    assert float(state(hass, temperature1).state) == pytest.approx(19.5)
    assert float(state(hass, temperature2).state) == pytest.approx(21.5)
    assert state(hass, temperature1).attributes["unit_of_measurement"] == "°C"
    assert state(hass, temperature1).attributes["device_class"] == "temperature"
    assert float(state(hass, distance1).state) == pytest.approx(-1.5)
    assert float(state(hass, distance2).state) == pytest.approx(0.5)

    # Thermostat without a temperature: both sensors unknown
    hass.states.async_set("climate.zone_1", "heat", {"temperature": 21.0})
    await entry.runtime_data.controller.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, temperature1).state == STATE_UNKNOWN
    assert state(hass, distance1).state == STATE_UNKNOWN


async def test_no_cycle_before_home_assistant_started(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Entities subscribing during startup do not start the cycle early."""
    hass.set_state(CoreState.not_running)
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)
    system = global_id(hass, entry, "sensor", "system_state")
    switch = global_id(hass, entry, "switch", "control_active")

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done()
    assert entry.runtime_data.controller.data is None
    assert state(hass, system).state == STATE_UNAVAILABLE
    assert state(hass, switch).state == STATE_OFF  # switches always available

    await hass.async_start()
    await hass.async_block_till_done()
    assert entry.runtime_data.controller.data is not None
    assert state(hass, system).state == "off"


# ---------------------------------------------------------------------------
# Switches
# ---------------------------------------------------------------------------


async def test_control_active_switch_commands_controller_and_survives_reload(
    hass: HomeAssistant, hass_storage: dict[str, Any], entry: MockConfigEntry
) -> None:
    """The "Control active" switch drives the controller and is persisted."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)
    switch = global_id(hass, entry, "switch", "control_active")
    system = global_id(hass, entry, "sensor", "system_state")

    # First installation: off
    assert state(hass, switch).state == STATE_OFF
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch}, blocking=True
    )
    await hass.async_block_till_done()

    assert entry.runtime_data.controller.control_active is True
    assert state(hass, switch).state == STATE_ON
    assert state(hass, system).attributes["control_active"] is True
    assert stored(hass_storage, entry)["control_active"] is True

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.controller.control_active is True
    assert state(hass, switch).state == STATE_ON

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch}, blocking=True
    )
    assert entry.runtime_data.controller.control_active is False
    assert stored(hass_storage, entry)["control_active"] is False


async def test_notification_switches_default_on_and_persisted(
    hass: HomeAssistant, hass_storage: dict[str, Any], entry: MockConfigEntry
) -> None:
    """Notification switches start on and keep their state across a reload."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)
    controller = entry.runtime_data.controller

    for key in (*NOTIFY_SWITCHES, "notify_system_state"):
        assert state(hass, global_id(hass, entry, "switch", key)).state == STATE_ON
        assert controller.switch_on(key) is True

    boost = global_id(hass, entry, "switch", "notify_boost")
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": boost}, blocking=True
    )
    assert controller.switch_on("notify_boost") is False
    assert stored(hass_storage, entry)["switches"] == {
        "notifications": True,
        "notify_boost": False,
        "notify_anomalies": True,
        "notify_system_state": True,
    }

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, boost).state == STATE_OFF
    assert entry.runtime_data.controller.switch_on("notify_boost") is False
    assert entry.runtime_data.controller.switch_on("notifications") is True


async def test_invalid_stored_switches_fall_back_to_defaults(
    hass: HomeAssistant, hass_storage: dict[str, Any], entry: MockConfigEntry
) -> None:
    """Missing or invalid stored values use the defaults (all on)."""
    entry.add_to_hass(hass)
    store(
        hass_storage,
        entry,
        control_active=False,
        switches={"notifications": False, "notify_boost": "yes"},
    )
    assert storage_key(entry.entry_id) in hass_storage
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)
    controller = entry.runtime_data.controller

    assert controller.switch_on("notifications") is False
    assert controller.switch_on("notify_boost") is True
    assert controller.switch_on("notify_anomalies") is True
    assert controller.switch_on("notify_system_state") is True


# ---------------------------------------------------------------------------
# Estimator diagnostics (Phase 6)
# ---------------------------------------------------------------------------

MINUTE = timedelta(minutes=1)


def set_temperature(hass: HomeAssistant, climate: str, t: float, **attrs: Any) -> None:
    hass.states.async_set(
        climate, "heat", {"current_temperature": t, "temperature": 21.0, **attrs}
    )


async def tick(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """Advance one minute and run one cycle."""
    freezer.tick(MINUTE)
    await entry.runtime_data.controller.async_refresh()
    await hass.async_block_till_done()


def rise(i: int) -> float:
    """Flat 20.0 until cycle 10, then 20.2 +0.01 °C/min (dead time 12 min)."""
    return 20.0 if i < 11 else round(20.2 + 0.01 * (i - 11), 3)


async def test_estimates_measured_stored_and_restored(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    entry: MockConfigEntry,
) -> None:
    """A full run gives dead time and heating rate; values survive a reload."""
    caplog.set_level(logging.INFO, logger="custom_components.multizone_heating")
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=20.0, sp=21.0, request=True)
    set_zone(hass, 2, t=25.0, sp=21.0)
    await setup(hass, entry)
    dead_time = zone_entity(hass, entry, 1, "sensor", "dead_time")
    rate = zone_entity(hass, entry, 1, "sensor", "heating_rate")
    off_threshold = zone_entity(hass, entry, 1, "sensor", "off_threshold")
    estimator_state = zone_entity(hass, entry, 1, "sensor", "estimator_state")
    assert state(hass, dead_time).state == STATE_UNKNOWN
    assert state(hass, dead_time).attributes["samples"] == 0
    assert state(hass, dead_time).attributes["last_value"] is None
    assert state(hass, dead_time).attributes["last_measured"] is None
    assert state(hass, dead_time).attributes["unit_of_measurement"] == "min"
    assert state(hass, rate).attributes["unit_of_measurement"] == "°C/h"
    # Estimator state (10.34): nothing measured yet
    assert state(hass, estimator_state).state == "idle"
    assert state(hass, estimator_state).attributes["last_outcome"] is None
    assert state(hass, estimator_state).attributes["options"] == [
        "idle",
        "waiting_rise",
        "measuring_slope",
        "not_measured",
    ]

    # Valve opens with the heat pump on: t0 at cycle 1
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    hass.states.async_set("binary_sensor.zone_1_valve", STATE_ON)
    set_temperature(hass, "climate.zone_1", rise(1))
    await tick(hass, entry, freezer)
    t0 = dt_util.utcnow()
    assert state(hass, estimator_state).state == "waiting_rise"
    assert state(hass, estimator_state).attributes["run_start"] == t0.isoformat()
    for i in range(2, 34):
        set_temperature(hass, "climate.zone_1", rise(i))
        await tick(hass, entry, freezer)
        if i == 15:  # third cycle above T0 + 0.2: dead time recorded now
            dead_time_recorded = dt_util.utcnow()
    assert float(state(hass, dead_time).state) == 12.0
    assert state(hass, dead_time).attributes["days"] == 1
    assert state(hass, dead_time).attributes["samples"] == 1
    assert state(hass, dead_time).attributes["last_value"] == 12.0
    assert state(hass, dead_time).attributes["last_measured"] == (
        dead_time_recorded.isoformat()
    )
    assert "Zone 1: dead_time 12.0 min recorded" in caplog.text
    assert state(hass, estimator_state).state == "measuring_slope"

    # Valve closes after 20 min of rise: heating rate 0.6 °C/h
    hass.states.async_set("binary_sensor.zone_1_valve", STATE_OFF)
    await tick(hass, entry, freezer)
    assert float(state(hass, rate).state) == pytest.approx(0.6, abs=1e-3)
    assert state(hass, rate).attributes["last_value"] == pytest.approx(0.6, abs=1e-3)
    status = state(hass, estimator_state)
    assert status.state == "idle"
    assert status.attributes["run_start"] is None
    assert status.attributes["last_outcome"] == "recorded"
    assert status.attributes["last_outcome_time"] == dt_util.utcnow().isoformat()
    assert status.attributes["last_run_minutes"] == 33.0

    # The thermostat stops calling at SP + 0.5: off threshold
    set_temperature(hass, "climate.zone_1", 21.5)
    hass.states.async_set("binary_sensor.zone_1_input", STATE_OFF)
    await tick(hass, entry, freezer)
    assert float(state(hass, off_threshold).state) == pytest.approx(0.5)
    assert state(hass, off_threshold).attributes["last_value"] == pytest.approx(0.5)
    assert state(hass, off_threshold).attributes["last_measured"] == (
        dt_util.utcnow().isoformat()
    )

    saved = stored(hass_storage, entry)["estimator"][zone_id(entry, 1)]
    assert set(saved) == {
        "dead_time",
        "heating_rate",
        "off_threshold",
        "last",
        "outcome",
    }
    assert list(saved["dead_time"].values()) == [[12.0, 1]]
    assert saved["last"]["dead_time"] == [12.0, dead_time_recorded.isoformat()]
    assert saved["outcome"]["type"] == "recorded"
    assert saved["outcome"]["minutes"] == 33.0

    # Reload: aggregates, last values and last outcome are read back
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(state(hass, dead_time).state) == 12.0
    assert float(state(hass, rate).state) == pytest.approx(0.6, abs=1e-3)
    assert state(hass, dead_time).attributes["last_measured"] == (
        dead_time_recorded.isoformat()
    )
    assert state(hass, estimator_state).state == "idle"
    assert state(hass, estimator_state).attributes["last_outcome"] == "recorded"


async def test_estimator_state_run_skipped_after_restart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """Valve already open at the first cycle: the run is not measured (10.15)."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    set_zone(hass, 1, t=20.0, sp=21.0, request=True)
    set_zone(hass, 2, t=25.0, sp=21.0)
    hass.states.async_set("binary_sensor.zone_1_valve", STATE_ON)
    await setup(hass, entry)
    estimator_state = zone_entity(hass, entry, 1, "sensor", "estimator_state")
    status = state(hass, estimator_state)
    assert status.state == "not_measured"
    assert status.attributes["last_outcome"] == "run_skipped"
    assert status.attributes["last_run_minutes"] is None
    # The other zone (valve closed) is idle with no outcome
    other = state(hass, zone_entity(hass, entry, 2, "sensor", "estimator_state"))
    assert (other.state, other.attributes["last_outcome"]) == ("idle", None)

    # The valve closes: idle, ready for the next run
    hass.states.async_set("binary_sensor.zone_1_valve", STATE_OFF)
    await tick(hass, entry, freezer)
    assert state(hass, estimator_state).state == "idle"
    hass.states.async_set("binary_sensor.zone_1_valve", STATE_ON)
    await tick(hass, entry, freezer)
    assert state(hass, estimator_state).state == "waiting_rise"


def test_estimator_state_and_outcomes_translated() -> None:
    """Every state and outcome is translated (en, it) and has a state icon."""
    states = {"idle", "waiting_rise", "measuring_slope", "not_measured"}
    outcomes = {
        "recorded",
        "slope_too_short",
        "run_ended_no_rise",
        "discarded_temperature",
        "discarded_inputs",
        "run_skipped",
    }
    assert set(OUTCOME_STATES) == outcomes
    for path in (
        COMPONENT_DIR / "strings.json",
        COMPONENT_DIR / "translations" / "en.json",
        COMPONENT_DIR / "translations" / "it.json",
    ):
        sensors = json.loads(path.read_text())["entity"]["sensor"]
        for key in ("estimator_state", "airleaf_estimator_state"):
            assert set(sensors[key]["state"]) == states, (path, key)
            attributes = sensors[key]["state_attributes"]
            assert set(attributes["last_outcome"]["state"]) == outcomes, (path, key)
            assert set(attributes) == {
                "run_start",
                "last_outcome",
                "last_outcome_time",
                "last_run_minutes",
            }
        for key in ZONE_DIAGNOSTIC_KEYS - {("sensor", "estimator_state")}:
            attributes = sensors[key[1]]["state_attributes"]
            assert {"last_value", "last_measured"} <= set(attributes), (path, key)
    icons = json.loads((COMPONENT_DIR / "icons.json").read_text())["entity"]["sensor"]
    for key in ("estimator_state", "airleaf_estimator_state"):
        assert set(icons[key]["state"]) == states


async def test_not_heating_anomaly_logged_and_resolved(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    entry: MockConfigEntry,
) -> None:
    """Forced zone with valve open and pump on, no rise in 60 min (REQ. 7)."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=20.9, sp=21.0, request=True)  # engages aggregation
    set_zone(hass, 2, t=19.0, sp=21.0)  # forced by aggregation
    await setup(hass, entry)

    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    hass.states.async_set("binary_sensor.zone_2_valve", STATE_ON)
    await tick(hass, entry, freezer)  # t0
    freezer.tick(timedelta(minutes=60))
    await tick(hass, entry, freezer)  # 61 min after t0, no rise
    cycle = entry.runtime_data.controller.data
    assert cycle is not None
    assert [(a.type, a.zone_id) for a in cycle.anomalies] == [
        (AnomalyType.ZONE_NOT_HEATING, zone_id(entry, 2))
    ]
    assert "Anomaly: zone_not_heating [Zone 2]: no rise after 61 min" in caplog.text

    for _ in range(5):
        set_temperature(hass, "climate.zone_2", 19.5)
        await tick(hass, entry, freezer)
    assert "Anomaly resolved: zone_not_heating [Zone 2]" in caplog.text
    assert entry.runtime_data.controller.data.anomalies == ()


async def test_airleaf_estimates_and_removed_thermostats(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_entry_with_attic: MockConfigEntry,
) -> None:
    """Attic diagnostics are named after the thermostat; removed ones go."""
    entry = mock_entry_with_attic
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    hass.states.async_set("binary_sensor.attic_demand", STATE_OFF)
    set_temperature(hass, "climate.airleaf_1", 20.0, friendly_name="AirLeaf Sala")
    await setup(hass, entry)
    attic = next(
        sid for sid, sub in entry.subentries.items() if sub.subentry_type == "attic"
    )
    dead_time = entity_id(hass, "sensor", f"{attic}_climate.airleaf_1_dead_time")
    assert state(hass, dead_time).name == "Mansarda Dead time AirLeaf Sala"
    registry_entry = er.async_get(hass).async_get(dead_time)
    assert registry_entry is not None
    assert registry_entry.entity_category is er.EntityCategory.DIAGNOSTIC

    # The attic limit switch is the valve of the attic thermostat runs
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    hass.states.async_set("binary_sensor.attic_demand", STATE_ON)
    for i in range(1, 16):
        set_temperature(hass, "climate.airleaf_1", rise(i))
        await tick(hass, entry, freezer)
    assert float(state(hass, dead_time).state) == 12.0
    # Estimator state of the thermostat (10.34): dead time done, slope running
    estimator_state = entity_id(
        hass, "sensor", f"{attic}_climate.airleaf_1_estimator_state"
    )
    assert state(hass, estimator_state).name == (
        "Mansarda Estimator state AirLeaf Sala"
    )
    assert state(hass, estimator_state).state == "measuring_slope"
    registry_entry = er.async_get(hass).async_get(estimator_state)
    assert registry_entry is not None
    assert registry_entry.entity_category is er.EntityCategory.DIAGNOSTIC

    # Reconfigure the attic with one thermostat: the others are removed
    assert hass.config_entries.async_update_subentry(
        entry,
        entry.subentries[attic],
        data=attic_input(**{CONF_ATTIC_CLIMATES: ["climate.airleaf_1"]}),
    )
    await hass.async_block_till_done()
    attic_entities = {
        e.unique_id for e in registered(hass, entry) if e.config_subentry_id == attic
    }
    assert attic_entities == {
        f"{attic}_climate.airleaf_1_dead_time",
        f"{attic}_climate.airleaf_1_heating_rate",
        f"{attic}_climate.airleaf_1_estimator_state",
    }
    # The kept thermostat keeps its data
    assert float(state(hass, dead_time).state) == 12.0

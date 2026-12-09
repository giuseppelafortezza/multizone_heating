"""Tests for the action generate_dashboard (Phase 11, REQUIREMENTS 10.29)."""

from typing import Any

from homeassistant.const import STATE_OFF
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.multizone_heating.const import (
    ATTIC_UNIQUE_ID,
    CONF_ATTIC_CLIMATES,
    CONF_ENGAGE_THRESHOLD,
    CONF_GRID_SENSOR,
    CONF_RELEASE_THRESHOLD,
    DOMAIN,
    SERVICE_GENERATE_DASHBOARD,
    SUBENTRY_ATTIC,
    SUBENTRY_ZONE,
)

from .conftest import BASE_OPTIONS, VALVE_ACTUATOR, attic_input, zone_input
from .test_controller import set_zone

PREFIX = "multizone_heating"


def make_entry(*, attic: bool = False, **options: Any) -> MockConfigEntry:
    """Entry with two zones, optionally the attic."""
    subentries: list[dict[str, Any]] = [
        {
            "subentry_type": SUBENTRY_ZONE,
            "title": f"Zone {index}",
            "data": zone_input(index),
            "unique_id": f"climate.zone_{index}",
        }
        for index in (1, 2)
    ]
    if attic:
        subentries.append(
            {
                "subentry_type": SUBENTRY_ATTIC,
                "title": "Mansarda",
                "data": attic_input(
                    **{CONF_ATTIC_CLIMATES: ["climate.airleaf_1", "climate.airleaf_2"]}
                ),
                "unique_id": ATTIC_UNIQUE_ID,
            }
        )
    return MockConfigEntry(
        domain=DOMAIN,
        title="Multizone Heating",
        data={},
        options={**BASE_OPTIONS, **options},
        subentries_data=subentries,
    )


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def generate(hass: HomeAssistant) -> dict[str, Any]:
    response = await hass.services.async_call(
        DOMAIN, SERVICE_GENERATE_DASHBOARD, blocking=True, return_response=True
    )
    assert isinstance(response, dict)
    return response


def sections(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    (view,) = dashboard["views"]
    return view["sections"]


def headings(dashboard: dict[str, Any]) -> list[str]:
    return [s["cards"][0]["heading"] for s in sections(dashboard)]


def entity_ids(section: dict[str, Any]) -> list[str]:
    """All entity ids of a section, in order (cards and rows)."""
    result: list[str] = []
    for card in section["cards"]:
        if "entity" in card:
            result.append(card["entity"])
        result += [row["entity"] for row in card.get("entities", [])]
    return result


async def test_dashboard_with_grid_sensor_and_attic(hass: HomeAssistant) -> None:
    """All sections, real entity ids, gauge with the configured thresholds."""
    entry = make_entry(
        attic=True,
        **{
            CONF_GRID_SENSOR: "sensor.grid_power",
            CONF_ENGAGE_THRESHOLD: 0.4,
            CONF_RELEASE_THRESHOLD: 0.5,
        },
    )
    hass.states.async_set(
        "climate.airleaf_1", "heat", {"friendly_name": "AirLeaf Sala"}
    )
    await setup(hass, entry)
    dashboard = await generate(hass)

    assert dashboard["title"] == "Heating"
    (view,) = dashboard["views"]
    assert view["type"] == "sections"
    assert view["path"] == "multizone-heating"
    assert headings(dashboard) == [
        "System",
        "Photovoltaics",
        "Zone 1",
        "Zone 2",
        "Mansarda",
    ]
    system, pv, zone1, _zone2, attic = sections(dashboard)

    assert entity_ids(system) == [
        f"sensor.{PREFIX}_system_state",
        f"switch.{PREFIX}_control_active",
        f"binary_sensor.{PREFIX}_heat_pump_on",
        f"sensor.{PREFIX}_heat_pump_running_time",
        f"sensor.{PREFIX}_minimum_run_time_remaining",
        f"sensor.{PREFIX}_heat_pump_starts_today",
    ]
    control = system["cards"][2]
    assert control["tap_action"] == {"action": "toggle"}
    assert control["name"] == "Control active"

    assert entity_ids(pv) == [
        f"sensor.{PREFIX}_filtered_surplus",
        f"binary_sensor.{PREFIX}_boost_active",
        f"binary_sensor.{PREFIX}_boost_available",
        f"binary_sensor.{PREFIX}_boost_available",
        f"binary_sensor.{PREFIX}_boost_available",
        f"binary_sensor.{PREFIX}_boost_active",
    ]
    rows = pv["cards"][3]["entities"]
    assert [row.get("attribute") for row in rows] == [
        None,
        "blocker",
        "start_delay_remaining",
        "zones",
    ]
    assert rows[1]["type"] == "attribute"
    assert rows[1]["name"] == "Blocked by"

    zone = f"{PREFIX}_zone_zone_1"
    assert entity_ids(zone1) == [
        f"sensor.{zone}_current_temperature",
        f"sensor.{zone}_applied_setpoint",
        f"sensor.{zone}_distance_from_setpoint",
        f"sensor.{zone}_setpoint",
        f"binary_sensor.{zone}_natural_demand",
        f"binary_sensor.{zone}_forced",
        f"sensor.{zone}_forcing_reason",
        f"binary_sensor.{zone}_valve_open",
        f"sensor.{zone}_dead_time",
        f"sensor.{zone}_heating_rate",
        f"sensor.{zone}_measured_on_threshold",
        f"sensor.{zone}_measured_off_threshold",
        f"sensor.{zone}_estimator_state",
        f"sensor.{zone}_estimator_state",
    ]
    # Estimator state and outcome of the last run (10.34)
    assert zone1["cards"][5]["entities"][-2:] == [
        {"entity": f"sensor.{zone}_estimator_state", "name": "Estimator state"},
        {
            "type": "attribute",
            "entity": f"sensor.{zone}_estimator_state",
            "attribute": "last_outcome",
            "name": "Last outcome",
        },
    ]
    # Applied setpoint tile: value and source (10.33)
    applied = zone1["cards"][2]
    assert applied == {
        "type": "tile",
        "entity": f"sensor.{zone}_applied_setpoint",
        "name": "Applied setpoint",
        "state_content": ["state", "source"],
    }
    assert "state_content" not in zone1["cards"][1]
    gauge = zone1["cards"][3]
    assert gauge["type"] == "gauge"
    assert gauge["name"] == "Distance from setpoint"
    assert (gauge["min"], gauge["max"], gauge["needle"]) == (-3, 3, True)
    assert [segment["from"] for segment in gauge["segments"]] == [-3, -0.4, 0.5]
    assert zone1["cards"][5]["title"] == "Estimates (7-day average)"

    assert entity_ids(attic) == [
        f"sensor.{PREFIX}_attic_airleaf_1_dead_time",
        f"sensor.{PREFIX}_attic_airleaf_1_heating_rate",
        f"sensor.{PREFIX}_attic_airleaf_1_estimator_state",
        f"sensor.{PREFIX}_attic_airleaf_2_dead_time",
        f"sensor.{PREFIX}_attic_airleaf_2_heating_rate",
        f"sensor.{PREFIX}_attic_airleaf_2_estimator_state",
    ]
    assert attic["cards"][1]["entities"][0]["name"] == "Dead time AirLeaf Sala"
    assert attic["cards"][1]["entities"][2]["name"] == "Estimator state AirLeaf Sala"


async def test_dashboard_without_grid_sensor_and_attic(hass: HomeAssistant) -> None:
    """No grid sensor and no attic: no photovoltaics and attic sections."""
    await setup(hass, make_entry())
    dashboard = await generate(hass)
    assert headings(dashboard) == ["System", "Zone 1", "Zone 2"]


async def test_dashboard_in_italian_with_renamed_and_disabled_entities(
    hass: HomeAssistant,
) -> None:
    """Texts in Italian; renamed entities keep their id, disabled ones go."""
    hass.config.language = "it"
    entry = make_entry()
    await setup(hass, entry)
    registry = er.async_get(hass)
    registry.async_update_entity(
        f"sensor.{PREFIX}_zone_zone_1_setpoint", new_entity_id="sensor.my_setpoint"
    )
    registry.async_update_entity(
        f"sensor.{PREFIX}_zone_zone_1_dead_time",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    await hass.async_block_till_done()
    dashboard = await generate(hass)

    assert dashboard["title"] == "Riscaldamento"
    assert headings(dashboard) == ["Sistema", "Zone 1", "Zone 2"]
    zone1 = sections(dashboard)[1]
    ids = entity_ids(zone1)
    assert "sensor.my_setpoint" in ids
    assert f"sensor.{PREFIX}_zone_zone_1_dead_time" not in ids
    assert zone1["cards"][4]["entities"][0] == {
        "entity": "sensor.my_setpoint",
        "name": "Setpoint",
    }
    assert zone1["cards"][2]["name"] == "Setpoint applicato"
    assert zone1["cards"][3]["name"] == "Distanza dal setpoint"
    assert zone1["cards"][5]["title"] == "Stime (media 7 giorni)"
    assert [row["name"] for row in zone1["cards"][5]["entities"][-2:]] == [
        "Stato stimatore",
        "Ultimo esito",
    ]


async def test_dashboard_needs_a_loaded_entry(hass: HomeAssistant) -> None:
    """Action registered at startup; without a loaded entry it raises."""
    entry = make_entry()
    await setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.services.has_service(DOMAIN, SERVICE_GENERATE_DASHBOARD)
    with pytest.raises(ServiceValidationError) as error:
        await generate(hass)
    assert error.value.translation_key == "not_loaded"

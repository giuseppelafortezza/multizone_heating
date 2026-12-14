"""Tests for the action generate_dashboard (REQUIREMENTS 10.29, 10.39)."""

import json
from pathlib import Path
from typing import Any

from homeassistant.const import STATE_OFF
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_get_all_descriptions
import probatio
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

COMPONENT_DIR = Path(__file__).parent.parent / "custom_components" / DOMAIN
PREFIX = "multizone_heating"
STACK_IN_CARD = "custom:vertical-stack-in-card"
EN_DASH = "\N{EN DASH}"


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


async def generate(hass: HomeAssistant, **data: Any) -> dict[str, Any]:
    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_GENERATE_DASHBOARD,
        data,
        blocking=True,
        return_response=True,
    )
    assert isinstance(response, dict)
    return response


def sections(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    return dashboard["views"][0]["sections"]


def subviews(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    return dashboard["views"][1:]


def stack(section: dict[str, Any]) -> dict[str, Any]:
    """The single stack card of a section."""
    (card,) = section["cards"]
    return card


def titles(dashboard: dict[str, Any]) -> list[str]:
    return [stack(s)["title"] for s in sections(dashboard)]


def entity_ids(card: dict[str, Any]) -> list[str]:
    """All entity ids of a section or card, in order (cards, stacks, rows)."""
    result: list[str] = []
    if "entity" in card:
        result.append(card["entity"])
    result += [row["entity"] for row in card.get("entities", [])]
    for inner in card.get("cards", []):
        result += entity_ids(inner)
    return result


async def test_dashboard_with_grid_sensor_and_attic(hass: HomeAssistant) -> None:
    """Default (vertical, native): stacks, real ids, gauge, estimator subviews."""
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
    view = dashboard["views"][0]
    assert view["type"] == "sections"
    assert view["path"] == "multizone-heating"
    assert titles(dashboard) == [
        "System",
        "Photovoltaics",
        "Zone 1",
        "Zone 2",
        "Mansarda",
    ]
    for section in sections(dashboard):
        assert section["type"] == "grid"
        assert "column_span" not in section
        assert stack(section)["type"] == "vertical-stack"
    system, pv, zone1, _zone2, attic = sections(dashboard)

    assert entity_ids(system) == [
        f"sensor.{PREFIX}_system_state",
        f"switch.{PREFIX}_control_active",
        f"binary_sensor.{PREFIX}_heat_pump_on",
        f"sensor.{PREFIX}_heat_pump_running_time",
        f"sensor.{PREFIX}_minimum_run_time_remaining",
        f"sensor.{PREFIX}_heat_pump_starts_today",
    ]
    state, controls, _rows = stack(system)["cards"]
    assert state["type"] == "tile"
    assert controls["type"] == "horizontal-stack"
    control = controls["cards"][0]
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
    rows = stack(pv)["cards"][1]["entities"]
    assert [row.get("attribute") for row in rows] == [
        None,
        "blocker",
        "start_delay_remaining",
        "zones",
    ]
    assert rows[1]["type"] == "attribute"
    assert rows[1]["name"] == "Blocked by"

    # Zone: tiles side by side, gauge, entities, Estimator button (10.39)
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
    ]
    tiles, gauge, entities, button = stack(zone1)["cards"]
    assert tiles["type"] == "horizontal-stack"
    assert "title" not in tiles
    # Applied setpoint tile: value and source (10.33)
    assert tiles["cards"][1] == {
        "type": "tile",
        "entity": f"sensor.{zone}_applied_setpoint",
        "name": "Applied setpoint",
        "state_content": ["state", "source"],
    }
    assert "state_content" not in tiles["cards"][0]
    assert gauge["type"] == "gauge"
    assert gauge["name"] == "Distance from setpoint"
    assert (gauge["min"], gauge["max"], gauge["needle"]) == (-3, 3, True)
    assert [segment["from"] for segment in gauge["segments"]] == [-3, -0.4, 0.5]
    assert [row["name"] for row in entities["entities"]] == [
        "Setpoint",
        "Natural demand",
        "Forced",
        "Forcing reason",
        "Valve open",
    ]
    assert button == {
        "type": "button",
        "name": "Estimator",
        "show_name": True,
        "show_icon": False,
        "tap_action": {
            "action": "navigate",
            "navigation_path": "/dashboard-heating/estimator-zone-1",
        },
    }

    # Subviews with the estimates: zones, then the attic
    assert [view["path"] for view in subviews(dashboard)] == [
        "estimator-zone-1",
        "estimator-zone-2",
        "estimator-mansarda",
    ]
    estimator = subviews(dashboard)[0]
    assert estimator["title"] == f"Estimator {EN_DASH} Zone 1"
    assert estimator["subview"] is True
    assert estimator["back_path"] == "/dashboard-heating/multizone-heating"
    assert estimator["type"] == "sections"
    (section,) = estimator["sections"]
    (estimates,) = section["cards"]
    assert estimates["title"] == "Estimates (7-day average)"
    assert entity_ids(estimates) == [
        f"sensor.{zone}_dead_time",
        f"sensor.{zone}_heating_rate",
        f"sensor.{zone}_measured_on_threshold",
        f"sensor.{zone}_measured_off_threshold",
        f"sensor.{zone}_estimator_state",
        f"sensor.{zone}_estimator_state",
    ]
    # Estimator state and outcome of the last run (10.34)
    assert estimates["entities"][-2:] == [
        {"entity": f"sensor.{zone}_estimator_state", "name": "Estimator state"},
        {
            "type": "attribute",
            "entity": f"sensor.{zone}_estimator_state",
            "attribute": "last_outcome",
            "name": "Last outcome",
        },
    ]

    # Attic: only the Estimator button, estimates in its subview
    (attic_button,) = stack(attic)["cards"]
    assert attic_button["tap_action"]["navigation_path"] == (
        "/dashboard-heating/estimator-mansarda"
    )
    attic_view = subviews(dashboard)[2]
    (attic_estimates,) = attic_view["sections"][0]["cards"]
    assert entity_ids(attic_estimates) == [
        f"sensor.{PREFIX}_attic_airleaf_1_dead_time",
        f"sensor.{PREFIX}_attic_airleaf_1_heating_rate",
        f"sensor.{PREFIX}_attic_airleaf_1_estimator_state",
        f"sensor.{PREFIX}_attic_airleaf_2_dead_time",
        f"sensor.{PREFIX}_attic_airleaf_2_heating_rate",
        f"sensor.{PREFIX}_attic_airleaf_2_estimator_state",
    ]
    assert attic_estimates["entities"][0]["name"] == "Dead time AirLeaf Sala"
    assert attic_estimates["entities"][2]["name"] == "Estimator state AirLeaf Sala"


async def test_dashboard_without_grid_sensor_and_attic(hass: HomeAssistant) -> None:
    """No grid sensor and no attic: no photovoltaics and attic sections."""
    await setup(hass, make_entry())
    dashboard = await generate(hass)
    assert titles(dashboard) == ["System", "Zone 1", "Zone 2"]
    assert [view["path"] for view in subviews(dashboard)] == [
        "estimator-zone-1",
        "estimator-zone-2",
    ]


@pytest.mark.parametrize(
    ("layout", "style", "outer", "row"),
    [
        (
            "vertical",
            "native",
            {"type": "vertical-stack"},
            {"type": "horizontal-stack"},
        ),
        (
            "horizontal",
            "native",
            {"type": "horizontal-stack"},
            {"type": "horizontal-stack"},
        ),
        (
            "vertical",
            "stack_in_card",
            {"type": STACK_IN_CARD},
            {"type": STACK_IN_CARD, "horizontal": True},
        ),
        (
            "horizontal",
            "stack_in_card",
            {"type": STACK_IN_CARD, "horizontal": True},
            {"type": STACK_IN_CARD, "horizontal": True},
        ),
    ],
)
async def test_dashboard_layout_and_style(
    hass: HomeAssistant,
    layout: str,
    style: str,
    outer: dict[str, Any],
    row: dict[str, Any],
) -> None:
    """Outer stack and rows follow layout and style; same content."""
    await setup(hass, make_entry())
    default = await generate(hass)
    dashboard = await generate(hass, layout=layout, style=style)

    for section, default_section in zip(
        sections(dashboard), sections(default), strict=True
    ):
        card = stack(section)
        assert {k: v for k, v in card.items() if k in ("type", "horizontal")} == outer
        assert card["title"] == stack(default_section)["title"]
        assert entity_ids(section) == entity_ids(default_section)
        if layout == "horizontal":
            assert section["column_span"] == 4
        else:
            assert "column_span" not in section
        # Every section has a row of tiles (System: Control active, heat pump on)
        inner = next(inner for inner in card["cards"] if "cards" in inner)
        assert {k: v for k, v in inner.items() if k in ("type", "horizontal")} == row
        assert "title" not in inner
    assert subviews(dashboard) == subviews(default)


async def test_dashboard_url(hass: HomeAssistant) -> None:
    """Custom URL in buttons and back paths; Italian default from the title."""
    hass.config.language = "it"
    await setup(hass, make_entry())

    default = await generate(hass)
    button = stack(sections(default)[1])["cards"][-1]
    assert button["name"] == "Stimatore"
    assert button["tap_action"]["navigation_path"] == (
        "/dashboard-riscaldamento/estimator-zone-1"
    )

    dashboard = await generate(hass, dashboard_url=" /my-heating/ ")
    button = stack(sections(dashboard)[1])["cards"][-1]
    assert button["tap_action"]["navigation_path"] == "/my-heating/estimator-zone-1"
    assert subviews(dashboard)[0]["back_path"] == "/my-heating/multizone-heating"
    assert subviews(dashboard)[0]["title"] == f"Stimatore {EN_DASH} Zone 1"

    # Empty URL: default
    assert await generate(hass, dashboard_url="") == default


@pytest.mark.parametrize("url", ["heating", "My-Heating", "dash board-x", "/"])
async def test_dashboard_invalid_url(hass: HomeAssistant, url: str) -> None:
    """URL without "-", uppercase or spaces: translated error."""
    await setup(hass, make_entry())
    with pytest.raises(ServiceValidationError) as error:
        await generate(hass, dashboard_url=url)
    assert error.value.translation_key == "invalid_dashboard_url"


@pytest.mark.parametrize(
    "data", [{"layout": "diagonal"}, {"style": "fancy"}, {"columns": 2}]
)
async def test_dashboard_invalid_options(
    hass: HomeAssistant, data: dict[str, Any]
) -> None:
    """Unknown layout, style or field: rejected by the schema."""
    await setup(hass, make_entry())
    with pytest.raises(probatio.Invalid):
        await generate(hass, **data)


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
    assert titles(dashboard) == ["Sistema", "Zone 1", "Zone 2"]
    zone1 = sections(dashboard)[1]
    tiles, gauge, entities, _button = stack(zone1)["cards"]
    assert "sensor.my_setpoint" in entity_ids(zone1)
    assert entities["entities"][0] == {
        "entity": "sensor.my_setpoint",
        "name": "Setpoint",
    }
    assert tiles["cards"][1]["name"] == "Setpoint applicato"
    assert gauge["name"] == "Distanza dal setpoint"

    (estimates,) = subviews(dashboard)[0]["sections"][0]["cards"]
    assert f"sensor.{PREFIX}_zone_zone_1_dead_time" not in entity_ids(estimates)
    assert estimates["title"] == "Stime (media 7 giorni)"
    assert [row["name"] for row in estimates["entities"][-2:]] == [
        "Stato stimatore",
        "Ultimo esito",
    ]


async def test_dashboard_without_estimates(hass: HomeAssistant) -> None:
    """All estimates of a zone disabled: no Estimator button, no subview."""
    await setup(hass, make_entry())
    registry = er.async_get(hass)
    zone = f"{PREFIX}_zone_zone_1"
    for key in (
        "dead_time",
        "heating_rate",
        "measured_on_threshold",
        "measured_off_threshold",
        "estimator_state",
    ):
        registry.async_update_entity(
            f"sensor.{zone}_{key}", disabled_by=er.RegistryEntryDisabler.USER
        )
    await hass.async_block_till_done()
    dashboard = await generate(hass)

    assert [card["type"] for card in stack(sections(dashboard)[1])["cards"]] == [
        "horizontal-stack",
        "gauge",
        "entities",
    ]
    assert [view["path"] for view in subviews(dashboard)] == ["estimator-zone-2"]


async def test_dashboard_action_fields(hass: HomeAssistant) -> None:
    """services.yaml is valid: fields, defaults and translated selectors."""
    await setup(hass, make_entry())
    descriptions = await async_get_all_descriptions(hass)
    fields = descriptions[DOMAIN][SERVICE_GENERATE_DASHBOARD]["fields"]
    assert set(fields) == {"layout", "style", "dashboard_url"}
    assert fields["layout"]["default"] == "vertical"
    layout = fields["layout"]["selector"]["select"]
    assert layout["translation_key"] == "dashboard_layout"
    assert layout["options"] == ["vertical", "horizontal"]
    assert fields["style"]["default"] == "native"
    style = fields["style"]["selector"]["select"]
    assert style["translation_key"] == "dashboard_style"
    assert style["options"] == ["native", "stack_in_card"]
    assert "text" in fields["dashboard_url"]["selector"]

    strings = json.loads((COMPONENT_DIR / "strings.json").read_text())
    assert set(strings["services"][SERVICE_GENERATE_DASHBOARD]["fields"]) == set(fields)
    for field in ("layout", "style"):
        select = fields[field]["selector"]["select"]
        options = strings["selector"][select["translation_key"]]["options"]
        assert set(options) == set(select["options"])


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

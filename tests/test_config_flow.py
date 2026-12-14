"""Tests for the config flow, options flow and subentry flows (Phase 1)."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.multizone_heating.const import (
    ATTIC_UNIQUE_ID,
    CONF_ATTIC_CLIMATES,
    CONF_BOOST_HYSTERESIS,
    CONF_BOOST_THRESHOLD,
    CONF_CLIMATE,
    CONF_CYCLE_SECONDS,
    CONF_GRID_SENSOR,
    CONF_INPUT,
    CONF_NOTIFY_ENTITIES,
    CONF_NOTIFY_REPEAT,
    CONF_NOTIFY_SERVICES,
    CONF_OUTPUT,
    CONF_STATUS_TEXT,
    CONF_TBOOST,
    CONF_TMAX,
    CONF_TMIN,
    CONF_USE_SUNSET,
    CONF_VALVE_ACTUATOR,
    CONF_WEATHER,
    DEFAULT_BOOST_THRESHOLD_KW,
    DEFAULT_CYCLE_SECONDS,
    DEFAULT_MIN_RUN_MINUTES,
    DEFAULT_NOTIFY_REPEAT_MINUTES,
    DOMAIN,
    SUBENTRY_ATTIC,
    SUBENTRY_ZONE,
)

from .conftest import VALVE_ACTUATOR, attic_input, zone_input

ENTRY_SETUP = "custom_components.multizone_heating.async_setup_entry"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _start_subentry(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    subentry_type: str,
    subentry_id: str | None = None,
) -> dict:
    context: dict = {"source": config_entries.SOURCE_USER}
    if subentry_id is not None:
        context = {
            "source": config_entries.SOURCE_RECONFIGURE,
            "subentry_id": subentry_id,
        }
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, subentry_type), context=context
    )


# ---------------------------------------------------------------------------
# Main config flow
# ---------------------------------------------------------------------------


async def test_user_flow_minimal(hass: HomeAssistant) -> None:
    """Three steps with only the required field: defaults, no grid sensor."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_VALVE_ACTUATOR: VALVE_ACTUATOR}
    )
    assert result["step_id"] == "energy"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "notifications"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Multizone Heating"
    assert result["data"] == {}

    options = result["result"].options
    assert options[CONF_VALVE_ACTUATOR] == VALVE_ACTUATOR
    assert options[CONF_CYCLE_SECONDS] == DEFAULT_CYCLE_SECONDS
    assert options["min_run_minutes"] == DEFAULT_MIN_RUN_MINUTES
    assert options[CONF_BOOST_THRESHOLD] == DEFAULT_BOOST_THRESHOLD_KW
    assert options[CONF_NOTIFY_REPEAT] == DEFAULT_NOTIFY_REPEAT_MINUTES
    assert options[CONF_USE_SUNSET] is True
    # REQUIREMENTS 10.2: the grid sensor is optional.
    assert CONF_GRID_SENSOR not in options
    assert CONF_WEATHER not in options
    assert CONF_NOTIFY_SERVICES not in options


async def test_user_flow_full_with_validation(hass: HomeAssistant) -> None:
    """Grid sensor and notify targets set; hysteresis and notify validated."""
    hass.services.async_register("notify", "mobile_app_phone", lambda call: None)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_VALVE_ACTUATOR: VALVE_ACTUATOR}
    )

    energy = {
        CONF_GRID_SENSOR: "sensor.grid_power",
        CONF_BOOST_THRESHOLD: 1.0,
        CONF_BOOST_HYSTERESIS: 1.0,
    }
    result = await hass.config_entries.flow.async_configure(result["flow_id"], energy)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_BOOST_HYSTERESIS: "hysteresis_too_large"}

    energy[CONF_BOOST_HYSTERESIS] = 0.2
    result = await hass.config_entries.flow.async_configure(result["flow_id"], energy)
    assert result["step_id"] == "notifications"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NOTIFY_SERVICES: ["Not A Service"]}
    )
    assert result["errors"] == {CONF_NOTIFY_SERVICES: "invalid_notify_service"}

    # REQUIREMENTS 10.38: same target as action and entity would notify twice.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_NOTIFY_SERVICES: ["notify.mobile_app_phone"],
            CONF_NOTIFY_ENTITIES: ["notify.mobile_app_phone"],
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "duplicate_notify_target"}

    with patch(ENTRY_SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_NOTIFY_SERVICES: ["notify.mobile_app_phone"],
                CONF_NOTIFY_ENTITIES: ["notify.telegram"],
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = result["result"].options
    assert options[CONF_GRID_SENSOR] == "sensor.grid_power"
    assert options[CONF_BOOST_HYSTERESIS] == 0.2
    assert options[CONF_NOTIFY_SERVICES] == ["notify.mobile_app_phone"]
    assert options[CONF_NOTIFY_ENTITIES] == ["notify.telegram"]


async def test_single_instance(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """A second main entry is refused."""
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


# ---------------------------------------------------------------------------
# Options flow
# ---------------------------------------------------------------------------


async def test_options_general(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """The General page updates only its keys and reloads the entry."""
    await _setup(hass, mock_entry)

    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["general", "energy", "notifications"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "general"}
    )
    assert result["step_id"] == "general"

    with patch(ENTRY_SETUP, return_value=True) as setup:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_VALVE_ACTUATOR: "switch.other", CONF_CYCLE_SECONDS: 30},
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options[CONF_VALVE_ACTUATOR] == "switch.other"
    assert mock_entry.options[CONF_CYCLE_SECONDS] == 30
    # Other sections untouched.
    assert mock_entry.options[CONF_WEATHER] == "weather.home"
    # The update listener reloaded the entry.
    assert len(setup.mock_calls) == 1


async def test_options_cycle_limit(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """The cycle is capped at 120 s, below the >3 min valve closing (10.8)."""
    await _setup(hass, mock_entry)

    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "general"}
    )
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_VALVE_ACTUATOR: VALVE_ACTUATOR, CONF_CYCLE_SECONDS: 180},
        )

    with patch(ENTRY_SETUP, return_value=True):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_VALVE_ACTUATOR: VALVE_ACTUATOR, CONF_CYCLE_SECONDS: 120},
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options[CONF_CYCLE_SECONDS] == 120


async def test_options_energy_clears_optional(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """An optional field left empty (weather) is removed from the options."""
    await _setup(hass, mock_entry)

    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "energy"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_BOOST_THRESHOLD: 1.0, CONF_BOOST_HYSTERESIS: 1.5}
    )
    assert result["errors"] == {CONF_BOOST_HYSTERESIS: "hysteresis_too_large"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_GRID_SENSOR: "sensor.grid_power"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options[CONF_GRID_SENSOR] == "sensor.grid_power"
    assert CONF_WEATHER not in mock_entry.options
    assert mock_entry.options[CONF_VALVE_ACTUATOR] == VALVE_ACTUATOR


async def test_options_notifications(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """The Notifications page validates and saves notify targets."""
    await _setup(hass, mock_entry)

    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "notifications"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NOTIFY_SERVICES: ["notify.Bad-Name"]}
    )
    assert result["errors"] == {CONF_NOTIFY_SERVICES: "invalid_notify_service"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_NOTIFY_SERVICES: ["notify.mobile_app_phone"], CONF_NOTIFY_REPEAT: 15},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options[CONF_NOTIFY_SERVICES] == ["notify.mobile_app_phone"]
    assert mock_entry.options[CONF_NOTIFY_REPEAT] == 15


async def test_options_notifications_duplicate_target(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """A target selected as action and entity is refused (REQUIREMENTS 10.38)."""
    await _setup(hass, mock_entry)

    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "notifications"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_NOTIFY_SERVICES: ["notify.phone", "notify.mobile_app_tablet"],
            CONF_NOTIFY_ENTITIES: ["notify.telegram", "notify.phone"],
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "duplicate_notify_target"}
    assert CONF_NOTIFY_ENTITIES not in mock_entry.options

    # Different targets in the two lists are saved.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_NOTIFY_SERVICES: ["notify.mobile_app_tablet"],
            CONF_NOTIFY_ENTITIES: ["notify.telegram", "notify.phone"],
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options[CONF_NOTIFY_SERVICES] == ["notify.mobile_app_tablet"]
    assert mock_entry.options[CONF_NOTIFY_ENTITIES] == [
        "notify.telegram",
        "notify.phone",
    ]


# ---------------------------------------------------------------------------
# Zone subentry
# ---------------------------------------------------------------------------


async def test_zone_add_and_reload(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """A new zone is stored with its climate as unique_id; the entry reloads."""
    await _setup(hass, mock_entry)

    result = await _start_subentry(hass, mock_entry, SUBENTRY_ZONE)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    with patch(ENTRY_SETUP, return_value=True) as setup:
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            zone_input(2, **{CONF_STATUS_TEXT: "text.zone_2_status"}),
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Zone 2"
    assert len(setup.mock_calls) == 1

    zones = mock_entry.get_subentries_of_type(SUBENTRY_ZONE)
    assert len(zones) == 2
    new = next(z for z in zones if z.unique_id == "climate.zone_2")
    assert new.data[CONF_STATUS_TEXT] == "text.zone_2_status"
    assert new.data[CONF_TBOOST] == 24.0


async def test_zone_defaults(hass: HomeAssistant, mock_entry: MockConfigEntry) -> None:
    """Numeric fields default to the requirements values (Tboost 24 °C)."""
    await _setup(hass, mock_entry)
    data = zone_input(2)
    for key in ("delta", CONF_TMIN, CONF_TMAX, CONF_TBOOST):
        data.pop(key)

    result = await _start_subentry(hass, mock_entry, SUBENTRY_ZONE)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], data
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["delta"] == 0.5
    assert result["data"][CONF_TMIN] == 15.0
    assert result["data"][CONF_TMAX] == 30.0
    assert result["data"][CONF_TBOOST] == 24.0
    assert CONF_STATUS_TEXT not in result["data"]


async def test_zone_validation_errors(
    hass: HomeAssistant, mock_entry_with_attic: MockConfigEntry
) -> None:
    """Entities in use, valve actuator as output and temperature order."""
    entry = mock_entry_with_attic
    await _setup(hass, entry)

    result = await _start_subentry(hass, entry, SUBENTRY_ZONE)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        zone_input(
            2,
            **{
                CONF_CLIMATE: "climate.airleaf_1",
                CONF_INPUT: "binary_sensor.zone_1_input",
                CONF_OUTPUT: VALVE_ACTUATOR,
                CONF_TBOOST: 31.0,
            },
        ),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_CLIMATE: "entity_in_use",
        CONF_INPUT: "entity_in_use",
        CONF_OUTPUT: "output_is_valve_actuator",
        "base": "invalid_temperature_order",
    }

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], zone_input(2, **{CONF_TMIN: 25.0})
    )
    assert result["errors"] == {"base": "invalid_temperature_order"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], zone_input(2)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_zone_duplicate_climate_aborts(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """A zone with an already configured thermostat aborts."""
    await _setup(hass, mock_entry)
    result = await _start_subentry(hass, mock_entry, SUBENTRY_ZONE)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], zone_input(1)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_zone_reconfigure(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """Reconfiguring a zone updates title, data and unique_id, then reloads."""
    await _setup(hass, mock_entry)
    zone = mock_entry.get_subentries_of_type(SUBENTRY_ZONE)[0]

    result = await _start_subentry(
        hass, mock_entry, SUBENTRY_ZONE, subentry_id=zone.subentry_id
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    # Own entities are not "in use" when reconfiguring the same zone.
    with patch(ENTRY_SETUP, return_value=True) as setup:
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            zone_input(
                1, name="Living", **{CONF_CLIMATE: "climate.living", CONF_TMAX: 28.0}
            ),
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert len(setup.mock_calls) == 1

    zone = mock_entry.subentries[zone.subentry_id]
    assert zone.title == "Living"
    assert zone.unique_id == "climate.living"
    assert zone.data[CONF_TMAX] == 28.0


# ---------------------------------------------------------------------------
# Attic subentry
# ---------------------------------------------------------------------------


async def test_without_attic(hass: HomeAssistant, mock_entry: MockConfigEntry) -> None:
    """The integration loads without the attic (REQUIREMENTS 6)."""
    await _setup(hass, mock_entry)
    assert mock_entry.state is config_entries.ConfigEntryState.LOADED
    assert not mock_entry.get_subentries_of_type(SUBENTRY_ATTIC)


async def test_attic_add(hass: HomeAssistant, mock_entry: MockConfigEntry) -> None:
    """The attic accepts 1-3 distinct thermostats not used by zones."""
    await _setup(hass, mock_entry)

    result = await _start_subentry(hass, mock_entry, SUBENTRY_ATTIC)
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], attic_input(**{CONF_ATTIC_CLIMATES: []})
    )
    assert result["errors"] == {CONF_ATTIC_CLIMATES: "invalid_thermostat_count"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        attic_input(**{CONF_ATTIC_CLIMATES: [f"climate.a{i}" for i in range(4)]}),
    )
    assert result["errors"] == {CONF_ATTIC_CLIMATES: "invalid_thermostat_count"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], attic_input(**{CONF_ATTIC_CLIMATES: ["climate.zone_1"]})
    )
    assert result["errors"] == {CONF_ATTIC_CLIMATES: "entity_in_use"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], attic_input(**{CONF_ATTIC_CLIMATES: ["climate.airleaf_1"]})
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    attic = mock_entry.get_subentries_of_type(SUBENTRY_ATTIC)
    assert len(attic) == 1
    assert attic[0].unique_id == ATTIC_UNIQUE_ID
    assert attic[0].data[CONF_ATTIC_CLIMATES] == ["climate.airleaf_1"]


async def test_attic_only_one(
    hass: HomeAssistant, mock_entry_with_attic: MockConfigEntry
) -> None:
    """A second attic is refused."""
    await _setup(hass, mock_entry_with_attic)
    result = await _start_subentry(hass, mock_entry_with_attic, SUBENTRY_ATTIC)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "attic_already_configured"


async def test_attic_reconfigure(
    hass: HomeAssistant, mock_entry_with_attic: MockConfigEntry
) -> None:
    """The attic can be reconfigured (thermostat count still validated)."""
    entry = mock_entry_with_attic
    await _setup(hass, entry)
    attic = entry.get_subentries_of_type(SUBENTRY_ATTIC)[0]

    result = await _start_subentry(
        hass, entry, SUBENTRY_ATTIC, subentry_id=attic.subentry_id
    )
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        attic_input(**{CONF_ATTIC_CLIMATES: [f"climate.a{i}" for i in range(4)]}),
    )
    assert result["errors"] == {CONF_ATTIC_CLIMATES: "invalid_thermostat_count"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        attic_input(
            name="Sottotetto",
            **{CONF_ATTIC_CLIMATES: ["climate.airleaf_1", "climate.airleaf_2"]},
        ),
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    attic = entry.subentries[attic.subentry_id]
    assert attic.title == "Sottotetto"
    assert attic.data[CONF_ATTIC_CLIMATES] == [
        "climate.airleaf_1",
        "climate.airleaf_2",
    ]

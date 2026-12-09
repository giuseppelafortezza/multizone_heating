"""Tests for the entity ids, their migration and the new sensors (Phase 11)."""

import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.multizone_heating.const import (
    ATTIC_UNIQUE_ID,
    CONFIG_MINOR_VERSION,
    DOMAIN,
    SUBENTRY_ATTIC,
    SUBENTRY_ZONE,
)
from custom_components.multizone_heating.entity import ATTIC_KEYS, OBJECT_IDS

from .conftest import BASE_OPTIONS, VALVE_ACTUATOR, attic_input, zone_input
from .test_controller import set_zone

COMPONENT_DIR = Path(__file__).parent.parent / "custom_components" / DOMAIN
PREFIX = "multizone_heating"


def make_entry(*, minor_version: int = CONFIG_MINOR_VERSION) -> MockConfigEntry:
    """Entry with the zone "Camera da letto" (climate.zone_1) and the attic."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Multizone Heating",
        data={},
        options=dict(BASE_OPTIONS),
        minor_version=minor_version,
        subentries_data=[
            {
                "subentry_type": SUBENTRY_ZONE,
                "title": "Camera da letto",
                "data": zone_input(1, name="Camera da letto"),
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


def subentry_id(entry: MockConfigEntry, subentry_type: str) -> str:
    return next(
        sid
        for sid, sub in entry.subentries.items()
        if sub.subentry_type == subentry_type
    )


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def ids_by_unique_id(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    return {
        e.unique_id: e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }


def test_object_ids_are_the_english_names() -> None:
    """The last part of every entity id is the English name (10.30)."""
    strings = json.loads((COMPONENT_DIR / "strings.json").read_text())["entity"]
    names: dict[str, str] = {}
    for platform in strings.values():
        for translation_key, entity in platform.items():
            if translation_key.startswith("airleaf_"):
                continue  # attic: same keys as the zone estimates, with a placeholder
            names[translation_key] = entity["name"]
    assert set(OBJECT_IDS) == set(names)
    for key, name in names.items():
        assert OBJECT_IDS[key] == slugify(name), key
    # The attic names are the zone ones followed by the thermostat
    sensors = strings["sensor"]
    for key in ATTIC_KEYS:
        assert sensors[f"airleaf_{key}"]["name"] == f"{names[key]} {{thermostat}}"


async def test_new_entities_get_the_scheme_ids(hass: HomeAssistant) -> None:
    """Global, zone and attic entity ids follow 10.30, in English."""
    hass.config.language = "it"  # the ids stay in English
    entry = make_entry()
    await setup(hass, entry)
    zone = subentry_id(entry, SUBENTRY_ZONE)
    attic = subentry_id(entry, SUBENTRY_ATTIC)
    ids = ids_by_unique_id(hass, entry)

    zone_prefix = f"{PREFIX}_zone_camera_da_letto"
    assert ids[f"{zone}_force_reason"] == f"sensor.{zone_prefix}_forcing_reason"
    assert ids[f"{zone}_setpoint_distance"] == (
        f"sensor.{zone_prefix}_distance_from_setpoint"
    )
    assert ids[f"{zone}_on_threshold"] == f"sensor.{zone_prefix}_measured_on_threshold"
    assert ids[f"{zone}_setpoint"] == f"sensor.{zone_prefix}_setpoint"
    assert ids[f"{zone}_valve_open"] == f"binary_sensor.{zone_prefix}_valve_open"
    assert ids[f"{zone}_natural_demand"] == (
        f"binary_sensor.{zone_prefix}_natural_demand"
    )
    entry_id = entry.entry_id
    assert ids[f"{entry_id}_min_run_remaining"] == (
        f"sensor.{PREFIX}_minimum_run_time_remaining"
    )
    assert ids[f"{entry_id}_heat_pump_run_time"] == (
        f"sensor.{PREFIX}_heat_pump_running_time"
    )
    assert ids[f"{entry_id}_heat_pump_on"] == f"binary_sensor.{PREFIX}_heat_pump_on"
    assert ids[f"{entry_id}_notify_anomalies"] == (
        f"switch.{PREFIX}_anomaly_notifications"
    )
    assert ids[f"{attic}_climate.airleaf_2_dead_time"] == (
        f"sensor.{PREFIX}_attic_airleaf_2_dead_time"
    )
    # Estimator state (10.34)
    assert ids[f"{zone}_estimator_state"] == f"sensor.{zone_prefix}_estimator_state"
    assert ids[f"{attic}_climate.airleaf_2_estimator_state"] == (
        f"sensor.{PREFIX}_attic_airleaf_2_estimator_state"
    )
    # Every id starts with the integration domain
    assert all(i.split(".", 1)[1].startswith(f"{PREFIX}_") for i in ids.values())
    assert entry.minor_version == CONFIG_MINOR_VERSION


async def test_new_sensors_follow_the_cycle(hass: HomeAssistant) -> None:
    """Setpoint, valve open and heat pump on (10.28)."""
    entry = make_entry()
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    set_zone(hass, 1, t=20.0, sp=21.5)
    hass.states.async_set("binary_sensor.zone_1_valve", STATE_ON)
    hass.states.async_set("binary_sensor.attic_demand", STATE_OFF)
    await setup(hass, entry)
    zone = f"{PREFIX}_zone_camera_da_letto"

    setpoint = hass.states.get(f"sensor.{zone}_setpoint")
    assert setpoint is not None
    assert float(setpoint.state) == pytest.approx(21.5)
    assert setpoint.attributes["unit_of_measurement"] == "°C"
    assert setpoint.attributes["device_class"] == "temperature"
    valve = hass.states.get(f"binary_sensor.{zone}_valve_open")
    assert valve is not None
    assert valve.state == STATE_ON
    assert valve.attributes["device_class"] == "opening"
    pump = hass.states.get(f"binary_sensor.{PREFIX}_heat_pump_on")
    assert pump is not None
    assert pump.state == STATE_ON
    assert pump.attributes["device_class"] == "running"

    # Sources unavailable: the new entities become unavailable
    hass.states.async_set(VALVE_ACTUATOR, STATE_UNAVAILABLE)
    hass.states.async_set("binary_sensor.zone_1_valve", STATE_UNAVAILABLE)
    await entry.runtime_data.controller.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(f"binary_sensor.{zone}_valve_open").state == (
        STATE_UNAVAILABLE
    )
    assert hass.states.get(f"binary_sensor.{PREFIX}_heat_pump_on").state == (
        STATE_UNAVAILABLE
    )

    # Back: off and closed
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    hass.states.async_set("binary_sensor.zone_1_valve", STATE_OFF)
    await entry.runtime_data.controller.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(f"binary_sensor.{zone}_valve_open").state == STATE_OFF
    assert hass.states.get(f"binary_sensor.{PREFIX}_heat_pump_on").state == STATE_OFF


def register_old(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    domain: str,
    unique_id: str,
    object_id: str,
    subentry: str | None = None,
) -> str:
    """Register an entity as before phase 11 (device name + entity name)."""
    registry_entry = er.async_get(hass).async_get_or_create(
        domain,
        DOMAIN,
        unique_id,
        config_entry=entry,
        config_subentry_id=subentry,
        suggested_object_id=object_id,
    )
    assert registry_entry.entity_id == f"{domain}.{object_id}"
    return registry_entry.entity_id


async def test_migration_renames_registered_entities(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Entry 1.1 -> 1.2: old ids renamed once, a taken id is kept (10.30)."""
    caplog.set_level(logging.INFO, logger="custom_components.multizone_heating")
    entry = make_entry(minor_version=1)
    entry.add_to_hass(hass)
    zone = subentry_id(entry, SUBENTRY_ZONE)
    attic = subentry_id(entry, SUBENTRY_ATTIC)
    old: dict[str, Any] = {
        "reason": register_old(
            hass,
            entry,
            "sensor",
            f"{zone}_force_reason",
            "camera_da_letto_forcing_reason",
            zone,
        ),
        "distance": register_old(
            hass,
            entry,
            "sensor",
            f"{zone}_setpoint_distance",
            "camera_da_letto_distanza_dal_setpoint",  # created with HA in Italian
            zone,
        ),
        "remaining": register_old(
            hass,
            entry,
            "sensor",
            f"{entry.entry_id}_min_run_remaining",
            "multizone_heating_minimum_run_time_remaining",
        ),
        "switch": register_old(
            hass,
            entry,
            "switch",
            f"{entry.entry_id}_notify_boost",
            "multizone_heating_notifiche_boost",
        ),
        "attic": register_old(
            hass,
            entry,
            "sensor",
            f"{attic}_climate.airleaf_1_heating_rate",
            "mansarda_heating_rate_airleaf_sala",
            attic,
        ),
        "forced": register_old(
            hass,
            entry,
            "binary_sensor",
            f"{zone}_forced",
            "camera_da_letto_forced",
            zone,
        ),
    }
    # Another integration already uses the new id of "forced"
    er.async_get(hass).async_get_or_create(
        "binary_sensor",
        "other",
        "taken",
        suggested_object_id=f"{PREFIX}_zone_camera_da_letto_forced",
    )

    await setup(hass, entry)
    ids = ids_by_unique_id(hass, entry)
    zone_prefix = f"{PREFIX}_zone_camera_da_letto"
    assert ids[f"{zone}_force_reason"] == f"sensor.{zone_prefix}_forcing_reason"
    assert ids[f"{zone}_setpoint_distance"] == (
        f"sensor.{zone_prefix}_distance_from_setpoint"
    )
    assert ids[f"{entry.entry_id}_min_run_remaining"] == old["remaining"]  # same
    assert (
        ids[f"{entry.entry_id}_notify_boost"] == f"switch.{PREFIX}_boost_notifications"
    )
    assert ids[f"{attic}_climate.airleaf_1_heating_rate"] == (
        f"sensor.{PREFIX}_attic_airleaf_1_heating_rate"
    )
    # Taken id: the old one is kept, with a WARNING
    assert ids[f"{zone}_forced"] == old["forced"]
    assert (
        f"Entity id {old['forced']} not renamed: "
        f"binary_sensor.{zone_prefix}_forced is already used" in caplog.text
    )
    assert f"Entity id renamed: {old['reason']} -> " in caplog.text
    assert entry.minor_version == CONFIG_MINOR_VERSION
    # The renamed entities work under the new id
    assert hass.states.get(f"sensor.{zone_prefix}_forcing_reason") is not None
    assert hass.states.get(old["reason"]) is None


async def test_ids_kept_after_user_or_zone_rename(hass: HomeAssistant) -> None:
    """After the migration, renames are kept as usual in Home Assistant."""
    entry = make_entry()
    await setup(hass, entry)
    zone = subentry_id(entry, SUBENTRY_ZONE)
    registry = er.async_get(hass)
    reason = f"sensor.{PREFIX}_zone_camera_da_letto_forcing_reason"
    registry.async_update_entity(reason, new_entity_id="sensor.my_reason")

    # Zone renamed with Reconfigure: the integration reloads, ids stay
    assert hass.config_entries.async_update_subentry(
        entry,
        entry.subentries[zone],
        title="Camera",
        data=zone_input(1, name="Camera"),
    )
    await hass.async_block_till_done()
    ids = ids_by_unique_id(hass, entry)
    assert ids[f"{zone}_force_reason"] == "sensor.my_reason"
    assert ids[f"{zone}_setpoint"] == f"sensor.{PREFIX}_zone_camera_da_letto_setpoint"

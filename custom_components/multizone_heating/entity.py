"""Base entity of the integration (phases 4 and 11).

Devices:

* one "Multizone Heating" service device for the global entities, identified
  by the config entry id (unique ids ``{entry_id}_{key}``);
* one device per zone, named after the zone subentry and identified by the
  subentry id (unique ids ``{subentry_id}_{key}``). Zone entities are added
  with ``config_subentry_id``, so the device and its entities are linked to
  the subentry and removed with it;
* with the attic, one device named after the attic subentry and identified by
  its id, with the diagnostics of its thermostats (unique ids
  ``{subentry_id}_{climate_entity_id}_{key}``, phase 6).

Entity ids (REQUIREMENTS 10.30): every entity suggests its own id, always in
English whatever the language of Home Assistant:

* global: ``<domain>.multizone_heating_<name>``;
* zone: ``<domain>.multizone_heating_zone_<zone>_<name>``;
* attic: ``<domain>.multizone_heating_attic_<thermostat>_<name>``.

Home Assistant uses the suggestion only for new entities; the entities
registered before phase 11 are renamed once by :func:`async_migrate_entity_ids`.
Later renames (by the user, or of a zone) are kept, as usual in Home Assistant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Final, override

from homeassistant.const import ATTR_FRIENDLY_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import DOMAIN, LOGGER, SUBENTRY_ATTIC, SUBENTRY_ZONE
from .controller import CycleData, MultizoneHeatingController
from .engine import ZoneDecision, ZoneState

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

DEVICE_NAME = "Multizone Heating"

ZONE_PREFIX: Final = "zone"
ATTIC_PREFIX: Final = "attic"

# Last part of the entity ids: the English entity name in entity id form
# (a test checks it against strings.json). Keys are the description keys.
OBJECT_IDS: Final[dict[str, str]] = {
    # Global
    "system_state": "system_state",
    "filtered_surplus": "filtered_surplus",
    "heat_pump_starts_today": "heat_pump_starts_today",
    "min_run_remaining": "minimum_run_time_remaining",
    "heat_pump_run_time": "heat_pump_running_time",
    "heat_pump_on": "heat_pump_on",
    "boost_active": "boost_active",
    "boost_available": "boost_available",
    "control_active": "control_active",
    "notifications": "notifications",
    "notify_boost": "boost_notifications",
    "notify_anomalies": "anomaly_notifications",
    "notify_system_state": "system_state_notifications",
    # Zone
    "force_reason": "forcing_reason",
    "current_temperature": "current_temperature",
    "setpoint": "setpoint",
    "applied_setpoint": "applied_setpoint",
    "setpoint_distance": "distance_from_setpoint",
    "natural_demand": "natural_demand",
    "forced": "forced",
    "valve_open": "valve_open",
    "dead_time": "dead_time",
    "heating_rate": "heating_rate",
    "on_threshold": "measured_on_threshold",
    "off_threshold": "measured_off_threshold",
    "estimator_state": "estimator_state",
}

# Keys of the attic thermostat diagnostics (end of their unique ids)
ATTIC_KEYS: Final = ("dead_time", "heating_rate", "estimator_state")


def global_entity_id(domain: str, key: str) -> str:
    """Return the entity id of a global entity."""
    return f"{domain}.{DOMAIN}_{OBJECT_IDS[key]}"


def zone_entity_id(domain: str, zone_name: str, key: str) -> str:
    """Return the entity id of a zone entity (zone name as entity id part)."""
    return f"{domain}.{DOMAIN}_{ZONE_PREFIX}_{slugify(zone_name)}_{OBJECT_IDS[key]}"


def attic_entity_id(domain: str, climate: str, key: str) -> str:
    """Return the entity id of an attic thermostat diagnostic."""
    thermostat = slugify(climate.split(".", 1)[-1])
    return f"{domain}.{DOMAIN}_{ATTIC_PREFIX}_{thermostat}_{OBJECT_IDS[key]}"


def thermostat_name(hass: HomeAssistant, climate: str) -> str:
    """Return a readable name of a thermostat for the entity names.

    Friendly name of the state if already loaded, else the name in the entity
    registry, else the object id of the entity id.
    """
    if (state := hass.states.get(climate)) is not None and (
        name := state.attributes.get(ATTR_FRIENDLY_NAME)
    ):
        return str(name)
    if (entry := er.async_get(hass).async_get(climate)) is not None and (
        name := entry.name or entry.original_name
    ):
        return name
    return climate.split(".", 1)[-1]


class MultizoneHeatingEntity(CoordinatorEntity[MultizoneHeatingController]):
    """Global entity, attached to the integration service device.

    Concrete classes set ``platform_domain`` (the entity platform), used to
    build the suggested entity id.
    """

    _attr_has_entity_name = True
    platform_domain: ClassVar[str]

    def __init__(
        self,
        controller: MultizoneHeatingController,
        description: EntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(controller)
        self.entity_description = description
        entry_id = controller.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name=DEVICE_NAME,
            entry_type=DeviceEntryType.SERVICE,
        )
        self.entity_id = global_entity_id(self.platform_domain, description.key)

    @property
    def cycle(self) -> CycleData | None:
        """Return the data of the last cycle (None before the first one)."""
        return self.coordinator.data

    @property
    @override
    def available(self) -> bool:
        """Available once a cycle has run successfully."""
        return super().available and self.coordinator.data is not None


class MultizoneHeatingZoneEntity(MultizoneHeatingEntity):
    """Zone entity, attached to the zone device (linked to its subentry)."""

    def __init__(
        self,
        controller: MultizoneHeatingController,
        description: EntityDescription,
        zone_id: str,
    ) -> None:
        """Initialize the entity for the zone ``zone_id`` (subentry id)."""
        super().__init__(controller, description)
        self.zone_id = zone_id
        zone_name = controller.config.zones[zone_id].name
        self._attr_unique_id = f"{zone_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, zone_id)},
            name=zone_name,
            entry_type=DeviceEntryType.SERVICE,
        )
        self.entity_id = zone_entity_id(
            self.platform_domain, zone_name, description.key
        )

    @property
    def zone_decision(self) -> ZoneDecision | None:
        """Return the decision of the last cycle for this zone."""
        if (cycle := self.cycle) is None:
            return None
        return cycle.decisions.zones.get(self.zone_id)

    @property
    def zone_state(self) -> ZoneState | None:
        """Return the readings of the last cycle for this zone."""
        if (cycle := self.cycle) is None:
            return None
        return cycle.state.zones.get(self.zone_id)


def attic_unique_id(attic_id: str, climate: str, key: str) -> str:
    """Return the unique id of a diagnostic of an attic thermostat (phase 6)."""
    return f"{attic_id}_{climate}_{key}"


class MultizoneHeatingAtticEntity(MultizoneHeatingEntity):
    """Attic thermostat entity, on the attic device (linked to its subentry)."""

    def __init__(
        self,
        controller: MultizoneHeatingController,
        description: EntityDescription,
        climate: str,
    ) -> None:
        """Initialize the entity for the attic thermostat ``climate``."""
        super().__init__(controller, description)
        attic = controller.config.attic
        if attic is None:  # pragma: no cover - created only with an attic
            raise ValueError("attic not configured")
        self.climate = climate
        self._attr_unique_id = attic_unique_id(attic.attic_id, climate, description.key)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, attic.attic_id)},
            name=attic.name,
            entry_type=DeviceEntryType.SERVICE,
        )
        self.entity_id = attic_entity_id(self.platform_domain, climate, description.key)


# ---------------------------------------------------------------------------
# Migration of the entity ids (config entry 1.1 -> 1.2, REQUIREMENTS 10.30)
# ---------------------------------------------------------------------------


def expected_entity_id(
    entry: ConfigEntry, registry_entry: er.RegistryEntry
) -> str | None:
    """Return the entity id of the scheme for an entity of the integration.

    ``None`` if the entity is not recognised (unknown key or subentry).
    """
    domain = registry_entry.domain
    unique_id = registry_entry.unique_id
    subentry_id = registry_entry.config_subentry_id
    if subentry_id is None:
        key = unique_id.removeprefix(f"{entry.entry_id}_")
        return global_entity_id(domain, key) if key in OBJECT_IDS else None
    if (subentry := entry.subentries.get(subentry_id)) is None:
        return None
    rest = unique_id.removeprefix(f"{subentry_id}_")
    if subentry.subentry_type == SUBENTRY_ZONE:
        return (
            zone_entity_id(domain, subentry.title, rest) if rest in OBJECT_IDS else None
        )
    if subentry.subentry_type == SUBENTRY_ATTIC:
        for key in ATTIC_KEYS:
            if rest.endswith(f"_{key}"):
                return attic_entity_id(domain, rest.removesuffix(f"_{key}"), key)
    return None


@callback
def async_migrate_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Rename the registered entities to the entity id scheme (once).

    An entity whose new id is already taken by another entity keeps its id,
    with a WARNING. The recorder moves history and statistics to the new id.
    """
    registry = er.async_get(hass)
    for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registry_entry.platform != DOMAIN:
            continue
        new_id = expected_entity_id(entry, registry_entry)
        if new_id is None or new_id == registry_entry.entity_id:
            continue
        try:
            registry.async_update_entity(registry_entry.entity_id, new_entity_id=new_id)
        except ValueError:
            LOGGER.warning(
                "Entity id %s not renamed: %s is already used by another entity",
                registry_entry.entity_id,
                new_id,
            )
            continue
        LOGGER.info("Entity id renamed: %s -> %s", registry_entry.entity_id, new_id)

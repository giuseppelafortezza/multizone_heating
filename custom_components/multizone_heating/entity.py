"""Base entity of the integration (phase 4).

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
"""

from __future__ import annotations

from typing import override

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .controller import CycleData, MultizoneHeatingController
from .engine import ZoneDecision, ZoneState

DEVICE_NAME = "Multizone Heating"


class MultizoneHeatingEntity(CoordinatorEntity[MultizoneHeatingController]):
    """Global entity, attached to the integration service device."""

    _attr_has_entity_name = True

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
        self._attr_unique_id = f"{zone_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, zone_id)},
            name=controller.config.zones[zone_id].name,
            entry_type=DeviceEntryType.SERVICE,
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

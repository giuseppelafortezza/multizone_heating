"""Binary sensors (REQUIREMENTS 7, phases 4, 5 and 11).

Global: heat pump on (the valve actuator as read in the cycle, 10.28); only
with a grid sensor (REQUIREMENTS 10.2): boost active and the "boost
available" diagnostic (10.13).
Per zone: natural demand ``R_z`` (thermostat demand, as read in the cycle),
forced ``F_z`` and valve open ``V_z`` (limit switch, 10.28).
Inputs read as unavailable make the entity unavailable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MultizoneHeatingConfigEntry
from .controller import ControllerConfig, CycleData, MultizoneHeatingController
from .engine import ZoneDecision, ZoneState
from .entity import MultizoneHeatingEntity, MultizoneHeatingZoneEntity

# Entities only read the controller: no parallel update limit needed
PARALLEL_UPDATES = 0

ATTR_ZONES = "zones"
ATTR_SURPLUS = "surplus"
ATTR_SUNSET_CHECK = "sunset_check"
ATTR_CLOUD_CHECK = "cloud_check"
ATTR_BLOCKER = "blocker"
ATTR_START_DELAY_REMAINING = "start_delay_remaining"


def _boost_active_attributes(
    controller: MultizoneHeatingController, cycle: CycleData
) -> dict[str, Any]:
    """Zones forced by the boost, raw surplus (kW) and start checks."""
    boost = cycle.decisions.boost
    zones = controller.config.zones
    return {
        ATTR_ZONES: [
            zones[zone_id].name if zone_id in zones else zone_id
            for zone_id in boost.zones
        ],
        ATTR_SURPLUS: round(boost.surplus_kw, 2)
        if boost.surplus_kw is not None
        else None,
        ATTR_SUNSET_CHECK: boost.sunset_check.value,
        ATTR_CLOUD_CHECK: boost.cloud_check.value,
    }


def _boost_available_attributes(
    _controller: MultizoneHeatingController, cycle: CycleData
) -> dict[str, Any]:
    """Blocker, start checks and minutes left before the start delay ends."""
    boost = cycle.decisions.boost
    remaining = boost.start_delay_remaining
    return {
        ATTR_BLOCKER: boost.blocker.value,
        ATTR_SUNSET_CHECK: boost.sunset_check.value,
        ATTR_CLOUD_CHECK: boost.cloud_check.value,
        ATTR_START_DELAY_REMAINING: round(remaining.total_seconds() / 60, 1)
        if remaining is not None
        else None,
    }


@dataclass(frozen=True, kw_only=True)
class GlobalBinarySensorDescription(BinarySensorEntityDescription):
    """Description of a global binary sensor.

    ``None`` from ``value_fn`` makes the entity unavailable (input not read).
    """

    value_fn: Callable[[CycleData], bool | None]
    attributes_fn: (
        Callable[[MultizoneHeatingController, CycleData], dict[str, Any]] | None
    ) = None
    exists_fn: Callable[[ControllerConfig], bool] = lambda _config: True


@dataclass(frozen=True, kw_only=True)
class ZoneBinarySensorDescription(BinarySensorEntityDescription):
    """Description of a zone binary sensor.

    ``None`` from ``value_fn`` makes the entity unavailable (input not read).
    """

    value_fn: Callable[[ZoneState, ZoneDecision], bool | None]


GLOBAL_BINARY_SENSORS: tuple[GlobalBinarySensorDescription, ...] = (
    GlobalBinarySensorDescription(
        key="heat_pump_on",
        translation_key="heat_pump_on",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda cycle: cycle.state.pdc_on,
    ),
    GlobalBinarySensorDescription(
        key="boost_active",
        translation_key="boost_active",
        value_fn=lambda cycle: cycle.decisions.boost.active,
        attributes_fn=_boost_active_attributes,
        exists_fn=lambda config: config.grid_sensor is not None,
    ),
    GlobalBinarySensorDescription(
        key="boost_available",
        translation_key="boost_available",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda cycle: cycle.decisions.boost.available,
        attributes_fn=_boost_available_attributes,
        exists_fn=lambda config: config.grid_sensor is not None,
    ),
)

ZONE_BINARY_SENSORS: tuple[ZoneBinarySensorDescription, ...] = (
    ZoneBinarySensorDescription(
        key="natural_demand",
        translation_key="natural_demand",
        value_fn=lambda state, _decision: state.request,
    ),
    ZoneBinarySensorDescription(
        key="forced",
        translation_key="forced",
        value_fn=lambda _state, decision: decision.forced,
    ),
    ZoneBinarySensorDescription(
        key="valve_open",
        translation_key="valve_open",
        device_class=BinarySensorDeviceClass.OPENING,
        value_fn=lambda state, _decision: state.valve_open,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MultizoneHeatingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors: global ones and one set per zone subentry."""
    controller = entry.runtime_data.controller
    async_add_entities(
        GlobalBinarySensor(controller, description)
        for description in GLOBAL_BINARY_SENSORS
        if description.exists_fn(controller.config)
    )
    for zone_id in controller.config.zones:
        async_add_entities(
            (
                ZoneBinarySensor(controller, description, zone_id)
                for description in ZONE_BINARY_SENSORS
            ),
            config_subentry_id=zone_id,
        )


class GlobalBinarySensor(MultizoneHeatingEntity, BinarySensorEntity):
    """A global binary sensor."""

    platform_domain = BINARY_SENSOR_DOMAIN
    entity_description: GlobalBinarySensorDescription

    @property
    @override
    def available(self) -> bool:
        """Unavailable when the value could not be read in the last cycle."""
        return super().available and self.is_on is not None

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the value of the last cycle."""
        if (cycle := self.cycle) is None:
            return None
        return self.entity_description.value_fn(cycle)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the attributes of the last cycle."""
        attributes_fn = self.entity_description.attributes_fn
        if attributes_fn is None or (cycle := self.cycle) is None:
            return None
        return attributes_fn(self.coordinator, cycle)


class ZoneBinarySensor(MultizoneHeatingZoneEntity, BinarySensorEntity):
    """A zone binary sensor."""

    platform_domain = BINARY_SENSOR_DOMAIN
    entity_description: ZoneBinarySensorDescription

    def _value(self) -> bool | None:
        state = self.zone_state
        decision = self.zone_decision
        if state is None or decision is None:
            return None
        return self.entity_description.value_fn(state, decision)

    @property
    @override
    def available(self) -> bool:
        """Unavailable when the value could not be read in the last cycle."""
        return super().available and self._value() is not None

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the value of the last cycle."""
        return self._value()

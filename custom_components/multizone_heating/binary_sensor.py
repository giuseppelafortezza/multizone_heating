"""Binary sensors (REQUIREMENTS 7, phase 4).

Global: boost active (only with a grid sensor, REQUIREMENTS 10.2).
Per zone: natural demand ``R_z`` (1 Mini input, as read in the cycle) and
forced ``F_z``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import override

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MultizoneHeatingConfigEntry
from .controller import ControllerConfig, CycleData
from .engine import ZoneDecision, ZoneState
from .entity import MultizoneHeatingEntity, MultizoneHeatingZoneEntity

# Entities only read the controller: no parallel update limit needed
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class GlobalBinarySensorDescription(BinarySensorEntityDescription):
    """Description of a global binary sensor."""

    value_fn: Callable[[CycleData], bool | None]
    exists_fn: Callable[[ControllerConfig], bool] = lambda _config: True


@dataclass(frozen=True, kw_only=True)
class ZoneBinarySensorDescription(BinarySensorEntityDescription):
    """Description of a zone binary sensor.

    ``None`` from ``value_fn`` makes the entity unavailable (input not read).
    """

    value_fn: Callable[[ZoneState, ZoneDecision], bool | None]


GLOBAL_BINARY_SENSORS: tuple[GlobalBinarySensorDescription, ...] = (
    GlobalBinarySensorDescription(
        key="boost_active",
        translation_key="boost_active",
        value_fn=lambda cycle: cycle.decisions.boost.active,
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

    entity_description: GlobalBinarySensorDescription

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the value of the last cycle."""
        if (cycle := self.cycle) is None:
            return None
        return self.entity_description.value_fn(cycle)


class ZoneBinarySensor(MultizoneHeatingZoneEntity, BinarySensorEntity):
    """A zone binary sensor."""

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

"""Sensors (REQUIREMENTS 7, phase 4).

Global: system state, filtered surplus (only with a grid sensor, 10.2), heat
pump starts today, minimum run time remaining.
Per zone: forcing reason, distance from the setpoint.
The estimator diagnostics are added in phase 6.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import combinations
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfPower, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from . import MultizoneHeatingConfigEntry
from .controller import ControllerConfig, CycleData, MultizoneHeatingController
from .engine import ForceReason, SystemState, ZoneDecision
from .entity import MultizoneHeatingEntity, MultizoneHeatingZoneEntity

# Entities only read the controller: no parallel update limit needed
PARALLEL_UPDATES = 0

ATTR_CONTROL_ACTIVE = "control_active"
ATTR_FORCED_ZONES = "forced_zones"
ATTR_MIN_RUN_REMAINING = "min_run_remaining"
ATTR_REASONS = "reasons"

REASON_NONE = "none"


def reason_state(reasons: Iterable[ForceReason]) -> str:
    """Return the forcing reason state: the base reasons in fixed order.

    The order is aggregation, min_run, boost (the order of :class:`ForceReason`),
    joined by ``_``; ``none`` if the zone is not forced.
    """
    present = set(reasons)
    ordered = [reason.value for reason in ForceReason if reason in present]
    return "_".join(ordered) if ordered else REASON_NONE


# none + the 7 combinations of the 3 base reasons
REASON_STATES: list[str] = [REASON_NONE] + [
    reason_state(combo)
    for size in range(1, len(ForceReason) + 1)
    for combo in combinations(ForceReason, size)
]


def _minutes(cycle: CycleData) -> float:
    """Return the minimum run time remaining in minutes (1 decimal)."""
    return round(cycle.decisions.min_run_remaining.total_seconds() / 60, 1)


def _system_state_attributes(
    controller: MultizoneHeatingController, cycle: CycleData
) -> dict[str, Any]:
    """Attributes of the system state (REQUIREMENTS 4.8)."""
    zones = controller.config.zones
    return {
        ATTR_CONTROL_ACTIVE: controller.control_active,
        ATTR_FORCED_ZONES: {
            zones[zone_id].name if zone_id in zones else zone_id: [
                reason.value for reason in reasons
            ]
            for zone_id, reasons in cycle.decisions.forced_zones.items()
        },
        ATTR_MIN_RUN_REMAINING: _minutes(cycle),
    }


@dataclass(frozen=True, kw_only=True)
class GlobalSensorDescription(SensorEntityDescription):
    """Description of a global sensor."""

    value_fn: Callable[[CycleData], StateType]
    attributes_fn: (
        Callable[[MultizoneHeatingController, CycleData], dict[str, Any]] | None
    ) = None
    exists_fn: Callable[[ControllerConfig], bool] = lambda _config: True


@dataclass(frozen=True, kw_only=True)
class ZoneSensorDescription(SensorEntityDescription):
    """Description of a zone sensor."""

    value_fn: Callable[[ZoneDecision], StateType]
    attributes_fn: Callable[[ZoneDecision], dict[str, Any]] | None = None


GLOBAL_SENSORS: tuple[GlobalSensorDescription, ...] = (
    GlobalSensorDescription(
        key="system_state",
        translation_key="system_state",
        device_class=SensorDeviceClass.ENUM,
        options=[state.value for state in SystemState],
        value_fn=lambda cycle: cycle.decisions.system_state.value,
        attributes_fn=_system_state_attributes,
    ),
    GlobalSensorDescription(
        key="filtered_surplus",
        translation_key="filtered_surplus",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        value_fn=lambda cycle: cycle.decisions.boost.ema_kw,
        exists_fn=lambda config: config.grid_sensor is not None,
    ),
    GlobalSensorDescription(
        key="heat_pump_starts_today",
        translation_key="heat_pump_starts_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda cycle: cycle.decisions.starts_today,
    ),
    GlobalSensorDescription(
        key="min_run_remaining",
        translation_key="min_run_remaining",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        value_fn=_minutes,
    ),
)

ZONE_SENSORS: tuple[ZoneSensorDescription, ...] = (
    ZoneSensorDescription(
        key="force_reason",
        translation_key="force_reason",
        device_class=SensorDeviceClass.ENUM,
        options=REASON_STATES,
        value_fn=lambda zone: reason_state(zone.reasons),
        attributes_fn=lambda zone: {
            ATTR_REASONS: [reason.value for reason in zone.reasons]
        },
    ),
    ZoneSensorDescription(
        key="setpoint_distance",
        translation_key="setpoint_distance",
        device_class=SensorDeviceClass.TEMPERATURE_DELTA,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda zone: zone.distance,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MultizoneHeatingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors: global ones and one set per zone subentry."""
    controller = entry.runtime_data.controller
    async_add_entities(
        GlobalSensor(controller, description)
        for description in GLOBAL_SENSORS
        if description.exists_fn(controller.config)
    )
    for zone_id in controller.config.zones:
        async_add_entities(
            (
                ZoneSensor(controller, description, zone_id)
                for description in ZONE_SENSORS
            ),
            config_subentry_id=zone_id,
        )


class GlobalSensor(MultizoneHeatingEntity, SensorEntity):
    """A global sensor."""

    entity_description: GlobalSensorDescription

    @property
    @override
    def native_value(self) -> StateType:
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


class ZoneSensor(MultizoneHeatingZoneEntity, SensorEntity):
    """A zone sensor."""

    entity_description: ZoneSensorDescription

    @property
    @override
    def native_value(self) -> StateType:
        """Return the value of the last cycle."""
        if (zone := self.zone_decision) is None:
            return None
        return self.entity_description.value_fn(zone)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the attributes of the last cycle."""
        attributes_fn = self.entity_description.attributes_fn
        if attributes_fn is None or (zone := self.zone_decision) is None:
            return None
        return attributes_fn(zone)

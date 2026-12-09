"""Sensors (REQUIREMENTS 7, phases 4, 6 and 11).

Global: system state, filtered surplus (only with a grid sensor, 10.2), heat
pump starts today, minimum run time remaining, heat pump running time (10.37).
Per zone: forcing reason, current temperature, setpoint, applied setpoint
(thermostat or boost temperature, 10.33), distance from the setpoint
(``T - SP``, negative below it: 10.25, 10.26, 10.28); diagnostics (estimator,
REQUIREMENTS 5): dead time, heating rate, measured on and off thresholds,
estimator state (10.34).
Attic (only if configured): dead time, heating rate and estimator state of
each thermostat.

Every estimate also shows its last recorded value and time, and the estimator
state shows the outcome of the last heating run (10.34).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from typing import Any, override

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from . import MultizoneHeatingConfigEntry
from .const import DOMAIN, LOGGER
from .controller import ControllerConfig, CycleData, MultizoneHeatingController
from .engine import ForceReason, SystemState, ZoneDecision, ZoneParams, ZoneState
from .entity import (
    MultizoneHeatingAtticEntity,
    MultizoneHeatingEntity,
    MultizoneHeatingZoneEntity,
    attic_unique_id,
    thermostat_name,
)
from .estimator import (
    Estimate,
    Measurement,
    Quantity,
    RunOutcome,
    RunState,
    SubjectStatus,
)

# Entities only read the controller: no parallel update limit needed
PARALLEL_UPDATES = 0

ATTR_CONTROL_ACTIVE = "control_active"
ATTR_FORCED_ZONES = "forced_zones"
ATTR_MIN_RUN_REMAINING = "min_run_remaining"
ATTR_REASONS = "reasons"
ATTR_DAYS = "days"
ATTR_SAMPLES = "samples"
ATTR_SOURCE = "source"
# Estimator diagnostics (10.34)
ATTR_LAST_VALUE = "last_value"
ATTR_LAST_MEASURED = "last_measured"
ATTR_RUN_START = "run_start"
ATTR_LAST_OUTCOME = "last_outcome"
ATTR_LAST_OUTCOME_TIME = "last_outcome_time"
ATTR_LAST_RUN_MINUTES = "last_run_minutes"

UNIT_CELSIUS_PER_HOUR = "°C/h"
PLACEHOLDER_THERMOSTAT = "thermostat"

REASON_NONE = "none"

# Source of the applied setpoint (10.33)
SOURCE_THERMOSTAT = "thermostat"
SOURCE_BOOST = "boost"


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


def heat_pump_run_minutes(cycle: CycleData) -> float | None:
    """Return the minutes since the heat pump started (10.37).

    0 with the heat pump off; ``None`` (unknown) if it is on but the start is
    not known. The start is the one of the minimum run time (REQUIREMENTS
    4.2), so it survives a restart of Home Assistant.
    """
    decisions = cycle.decisions
    if not decisions.pdc_on:
        return 0.0
    started = decisions.memory.pdc_started
    if started is None:
        return None
    return round(max(0.0, (cycle.state.now - started).total_seconds() / 60), 1)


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
    """Description of a zone sensor (decision and readings of the cycle)."""

    value_fn: Callable[[ZoneDecision, ZoneState, ZoneParams], StateType]
    attributes_fn: (
        Callable[[ZoneDecision, ZoneState, ZoneParams], dict[str, Any]] | None
    ) = None


def applied_setpoint(
    zone: ZoneDecision, reading: ZoneState, params: ZoneParams
) -> tuple[float | None, str]:
    """Return the setpoint the zone heats towards and its source (10.33).

    The boost temperature when the zone is forced by the boost and it is
    above the thermostat setpoint (or the setpoint is unknown); otherwise the
    thermostat setpoint, which also covers aggregation and minimum run time.
    Computed also with Control active off: it is what would be applied.
    """
    if ForceReason.BOOST in zone.reasons and (
        reading.setpoint is None or params.tboost > reading.setpoint
    ):
        return params.tboost, SOURCE_BOOST
    return reading.setpoint, SOURCE_THERMOSTAT


def _applied_setpoint_value(
    zone: ZoneDecision, reading: ZoneState, params: ZoneParams
) -> float | None:
    return applied_setpoint(zone, reading, params)[0]


def _applied_setpoint_attributes(
    zone: ZoneDecision, reading: ZoneState, params: ZoneParams
) -> dict[str, Any]:
    return {ATTR_SOURCE: applied_setpoint(zone, reading, params)[1]}


def _setpoint_offset(reading: ZoneState) -> float | None:
    """Return ``T_z - SP_z``: negative below the setpoint (10.25).

    The opposite of ``D_z`` of the engine, which keeps ``SP_z - T_z`` for the
    ordering (REQUIREMENTS 3).
    """
    if reading.temperature is None or reading.setpoint is None:
        return None
    return reading.temperature - reading.setpoint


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
    GlobalSensorDescription(
        key="heat_pump_run_time",
        translation_key="heat_pump_run_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        value_fn=heat_pump_run_minutes,
    ),
)

ZONE_SENSORS: tuple[ZoneSensorDescription, ...] = (
    ZoneSensorDescription(
        key="force_reason",
        translation_key="force_reason",
        device_class=SensorDeviceClass.ENUM,
        options=REASON_STATES,
        value_fn=lambda zone, _reading, _params: reason_state(zone.reasons),
        attributes_fn=lambda zone, _reading, _params: {
            ATTR_REASONS: [reason.value for reason in zone.reasons]
        },
    ),
    ZoneSensorDescription(
        key="current_temperature",
        translation_key="current_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda _zone, reading, _params: reading.temperature,
    ),
    ZoneSensorDescription(
        key="setpoint",
        translation_key="setpoint",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda _zone, reading, _params: reading.setpoint,
    ),
    ZoneSensorDescription(
        key="applied_setpoint",
        translation_key="applied_setpoint",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=_applied_setpoint_value,
        attributes_fn=_applied_setpoint_attributes,
    ),
    ZoneSensorDescription(
        key="setpoint_distance",
        translation_key="setpoint_distance",
        device_class=SensorDeviceClass.TEMPERATURE_DELTA,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda _zone, reading, _params: _setpoint_offset(reading),
    ),
)


@dataclass(frozen=True, kw_only=True)
class EstimateSensorDescription(SensorEntityDescription):
    """Description of an estimator diagnostic sensor (REQUIREMENTS 5)."""

    quantity: Quantity
    entity_category: EntityCategory | None = EntityCategory.DIAGNOSTIC


_DEAD_TIME = {
    "device_class": SensorDeviceClass.DURATION,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfTime.MINUTES,
    "suggested_display_precision": 0,
}
_HEATING_RATE = {
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UNIT_CELSIUS_PER_HOUR,
    "suggested_display_precision": 2,
}
_THRESHOLD = {
    "device_class": SensorDeviceClass.TEMPERATURE_DELTA,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfTemperature.CELSIUS,
    "suggested_display_precision": 2,
}

ZONE_ESTIMATE_SENSORS: tuple[EstimateSensorDescription, ...] = (
    EstimateSensorDescription(
        key="dead_time",
        translation_key="dead_time",
        quantity=Quantity.DEAD_TIME,
        **_DEAD_TIME,
    ),
    EstimateSensorDescription(
        key="heating_rate",
        translation_key="heating_rate",
        quantity=Quantity.HEATING_RATE,
        **_HEATING_RATE,
    ),
    EstimateSensorDescription(
        key="on_threshold",
        translation_key="on_threshold",
        quantity=Quantity.ON_THRESHOLD,
        **_THRESHOLD,
    ),
    EstimateSensorDescription(
        key="off_threshold",
        translation_key="off_threshold",
        quantity=Quantity.OFF_THRESHOLD,
        **_THRESHOLD,
    ),
)

# One set per attic thermostat: the name includes the thermostat name
AIRLEAF_ESTIMATE_SENSORS: tuple[EstimateSensorDescription, ...] = (
    EstimateSensorDescription(
        key="dead_time",
        translation_key="airleaf_dead_time",
        quantity=Quantity.DEAD_TIME,
        **_DEAD_TIME,
    ),
    EstimateSensorDescription(
        key="heating_rate",
        translation_key="airleaf_heating_rate",
        quantity=Quantity.HEATING_RATE,
        **_HEATING_RATE,
    ),
)

# Estimator state (10.34): one per zone and one per attic thermostat
_ESTIMATOR_STATE = {
    "device_class": SensorDeviceClass.ENUM,
    "options": [state.value for state in RunState],
    "entity_category": EntityCategory.DIAGNOSTIC,
}
ZONE_ESTIMATOR_STATE_SENSOR = SensorEntityDescription(
    key="estimator_state", translation_key="estimator_state", **_ESTIMATOR_STATE
)
AIRLEAF_ESTIMATOR_STATE_SENSOR = SensorEntityDescription(
    key="estimator_state",
    translation_key="airleaf_estimator_state",
    **_ESTIMATOR_STATE,
)


def _isoformat(value: datetime | None) -> str | None:
    """Return a datetime as an ISO string (None stays None)."""
    return value.isoformat() if value is not None else None


def estimator_status_attributes(status: SubjectStatus) -> dict[str, Any]:
    """Attributes of the estimator state: current run and last outcome."""
    outcome = status.last_outcome
    return {
        ATTR_RUN_START: _isoformat(status.run_start),
        ATTR_LAST_OUTCOME: outcome.type.value if outcome is not None else None,
        ATTR_LAST_OUTCOME_TIME: (
            _isoformat(outcome.time) if outcome is not None else None
        ),
        ATTR_LAST_RUN_MINUTES: (
            round(outcome.minutes, 1)
            if outcome is not None and outcome.minutes is not None
            else None
        ),
    }


# Values of the last_outcome attribute (translated)
OUTCOME_STATES: list[str] = [outcome.value for outcome in RunOutcome]


def _remove_stale_airleaf_entities(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry, config: ControllerConfig
) -> None:
    """Remove the entities of attic thermostats no longer configured (10.18)."""
    attic = config.attic
    if attic is None:
        return  # removing the attic subentry already removes its entities
    expected = {
        attic_unique_id(attic.attic_id, climate, description.key)
        for climate in attic.climates
        for description in (*AIRLEAF_ESTIMATE_SENSORS, AIRLEAF_ESTIMATOR_STATE_SENSOR)
    }
    registry = er.async_get(hass)
    for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            registry_entry.domain == "sensor"
            and registry_entry.platform == DOMAIN
            and registry_entry.config_subentry_id == attic.attic_id
            and registry_entry.unique_id not in expected
        ):
            LOGGER.info(
                "Removing %s: its thermostat is no longer in the attic",
                registry_entry.entity_id,
            )
            registry.async_remove(registry_entry.entity_id)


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
            [
                *(
                    ZoneSensor(controller, description, zone_id)
                    for description in ZONE_SENSORS
                ),
                *(
                    ZoneEstimateSensor(controller, description, zone_id)
                    for description in ZONE_ESTIMATE_SENSORS
                ),
                ZoneEstimatorStateSensor(
                    controller, ZONE_ESTIMATOR_STATE_SENSOR, zone_id
                ),
            ],
            config_subentry_id=zone_id,
        )
    _remove_stale_airleaf_entities(hass, entry, controller.config)
    if (attic := controller.config.attic) is not None:
        entities: list[SensorEntity] = []
        for climate in attic.climates:
            name = thermostat_name(hass, climate)
            entities.extend(
                AirLeafEstimateSensor(controller, description, climate, name)
                for description in AIRLEAF_ESTIMATE_SENSORS
            )
            entities.append(
                AirLeafEstimatorStateSensor(
                    controller, AIRLEAF_ESTIMATOR_STATE_SENSOR, climate, name
                )
            )
        async_add_entities(entities, config_subentry_id=attic.attic_id)


class GlobalSensor(MultizoneHeatingEntity, SensorEntity):
    """A global sensor."""

    platform_domain = SENSOR_DOMAIN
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

    platform_domain = SENSOR_DOMAIN
    entity_description: ZoneSensorDescription

    @property
    def _params(self) -> ZoneParams:
        """Return the parameters of the zone."""
        return self.coordinator.config.zones[self.zone_id].params

    @property
    @override
    def native_value(self) -> StateType:
        """Return the value of the last cycle."""
        if (zone := self.zone_decision) is None:
            return None
        return self.entity_description.value_fn(
            zone, self.zone_state or ZoneState(), self._params
        )

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the attributes of the last cycle."""
        attributes_fn = self.entity_description.attributes_fn
        if attributes_fn is None or (zone := self.zone_decision) is None:
            return None
        return attributes_fn(zone, self.zone_state or ZoneState(), self._params)


class _EstimateMixin(MultizoneHeatingEntity, SensorEntity):
    """Value and attributes of an estimate (``unknown`` without data)."""

    platform_domain = SENSOR_DOMAIN
    entity_description: EstimateSensorDescription

    @property
    def subject(self) -> str:
        """Return the estimator subject (zone id or climate entity id)."""
        raise NotImplementedError

    def _estimate(self) -> Estimate | None:
        if (cycle := self.cycle) is None:
            return None
        return cycle.estimates.get(self.subject, {}).get(
            self.entity_description.quantity
        )

    def _last(self) -> Measurement | None:
        if (cycle := self.cycle) is None:
            return None
        return cycle.last_measurements.get(self.subject, {}).get(
            self.entity_description.quantity
        )

    @property
    @override
    def native_value(self) -> StateType:
        """Return the mean of the daily means of the last 7 days."""
        estimate = self._estimate()
        return round(estimate.value, 3) if estimate is not None else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return days with data, measurements and the last measurement."""
        if self.cycle is None:
            return None
        estimate = self._estimate()
        last = self._last()
        return {
            ATTR_DAYS: estimate.days if estimate is not None else 0,
            ATTR_SAMPLES: estimate.samples if estimate is not None else 0,
            ATTR_LAST_VALUE: round(last.value, 3) if last is not None else None,
            ATTR_LAST_MEASURED: _isoformat(last.time) if last is not None else None,
        }


class _EstimatorStateMixin(MultizoneHeatingEntity, SensorEntity):
    """State of the run measurement and outcome of the last run (10.34)."""

    platform_domain = SENSOR_DOMAIN

    @property
    def subject(self) -> str:
        """Return the estimator subject (zone id or climate entity id)."""
        raise NotImplementedError

    def _status(self) -> SubjectStatus | None:
        if (cycle := self.cycle) is None:
            return None
        return cycle.estimator_status.get(self.subject)

    @property
    @override
    def native_value(self) -> StateType:
        """Return the state of the run measurement."""
        status = self._status()
        return status.state.value if status is not None else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the start of the current run and the last outcome."""
        if (status := self._status()) is None:
            return None
        return estimator_status_attributes(status)


class _AirLeafNameMixin(MultizoneHeatingAtticEntity):
    """Attic thermostat entity whose name includes the thermostat name."""

    def __init__(
        self,
        controller: MultizoneHeatingController,
        description: SensorEntityDescription,
        climate: str,
        name: str,
    ) -> None:
        """Initialize the sensor; ``name`` fills the entity name placeholder."""
        super().__init__(controller, description, climate)
        self._attr_translation_placeholders = {PLACEHOLDER_THERMOSTAT: name}

    @property
    def subject(self) -> str:
        """Return the climate entity id."""
        return self.climate


class ZoneEstimateSensor(_EstimateMixin, MultizoneHeatingZoneEntity):
    """Estimator diagnostic of a zone."""

    @property
    @override
    def subject(self) -> str:
        """Return the zone id."""
        return self.zone_id


class AirLeafEstimateSensor(_AirLeafNameMixin, _EstimateMixin):
    """Estimator diagnostic of a thermostat of the attic."""


class ZoneEstimatorStateSensor(_EstimatorStateMixin, MultizoneHeatingZoneEntity):
    """Estimator state of a zone."""

    @property
    @override
    def subject(self) -> str:
        """Return the zone id."""
        return self.zone_id


class AirLeafEstimatorStateSensor(_AirLeafNameMixin, _EstimatorStateMixin):
    """Estimator state of a thermostat of the attic."""

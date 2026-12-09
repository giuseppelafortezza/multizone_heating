"""Controller: control loop, entity reading, actuation, persistence (phase 3).

The controller is a :class:`DataUpdateCoordinator` whose data is the
:class:`CycleData` of the last cycle (engine input and
:class:`~.engine.Decisions`), read by the ``CoordinatorEntity`` entities.
Every cycle:

1. reads the configured entities and builds an :class:`EngineState`; with a
   grid sensor (PV boost, phase 5) also the grid exchange in kW, the time to
   the next sunset (``sun.sun``) and the cloud coverage expected for the next
   hour (``weather.get_forecasts``, cached for 15 minutes, never at night);
2. calls the pure :func:`~.engine.decide`;
3. if "Control active" is on, executes the commands (``switch.turn_on`` /
   ``switch.turn_off`` on the zone forcing outputs, REQUIREMENTS 4.6); otherwise
   it only logs them ("would have done");
4. feeds the :class:`~.estimator.Estimator` with one sample per zone and per
   attic thermostat (REQUIREMENTS 5, phase 6);
5. logs events, anomalies (also "forced zone not heating") and changes, plus
   one DEBUG line per zone with the inputs and the decision;
6. hands the cycle to the :class:`~.notify.Notifier` (boost, anomalies,
   system state; REQUIREMENTS 7, phase 7);
7. persists the run state, the estimator daily aggregates and the
   notification de-duplication data when they change (REQUIREMENTS 4.2, 5,
   7, 10.10).

The loop starts once Home Assistant has started, so that the entities of the
other integrations are already loaded. The run state is restored on the first cycle in
which the valve actuator is available (REQUIREMENTS 4.2). Until then no
command is sent to the outputs (REQUIREMENTS 10.24): with the heat pump state
unknown the engine would treat it as off and could turn off an output needed
by the minimum run time; outputs left on fall back by their Auto OFF.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, override

from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_TARGET_TEMP_STEP,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from .const import (
    CONF_ATTIC_CLIMATES,
    CONF_BOOST_HYSTERESIS,
    CONF_BOOST_START_DELAY,
    CONF_BOOST_STOP_DELAY,
    CONF_BOOST_THRESHOLD,
    CONF_CLIMATE,
    CONF_CLOUD_THRESHOLD,
    CONF_CYCLE_SECONDS,
    CONF_DELTA,
    CONF_ENGAGE_THRESHOLD,
    CONF_FILTER_TAU,
    CONF_GRID_INVERT,
    CONF_GRID_SENSOR,
    CONF_HEAT_PUMP_POWER,
    CONF_INPUT,
    CONF_LIMIT_SWITCH,
    CONF_MIN_RUN_MINUTES,
    CONF_OUTPUT,
    CONF_RELEASE_THRESHOLD,
    CONF_STATUS_TEXT,
    CONF_TBOOST,
    CONF_TMAX,
    CONF_TMIN,
    CONF_USE_SUNSET,
    CONF_VALVE_ACTUATOR,
    CONF_WEATHER,
    DEFAULT_BOOST_HYSTERESIS_KW,
    DEFAULT_BOOST_START_DELAY_MINUTES,
    DEFAULT_BOOST_STOP_DELAY_MINUTES,
    DEFAULT_BOOST_THRESHOLD_KW,
    DEFAULT_CLOUD_THRESHOLD_PERCENT,
    DEFAULT_CYCLE_SECONDS,
    DEFAULT_ENGAGE_THRESHOLD,
    DEFAULT_FILTER_TAU_MINUTES,
    DEFAULT_HEAT_PUMP_POWER_KW,
    DEFAULT_MIN_RUN_MINUTES,
    DEFAULT_RELEASE_THRESHOLD,
    DEFAULT_USE_SUNSET,
    DEFAULT_ZONE_DELTA,
    DEFAULT_ZONE_TBOOST,
    DEFAULT_ZONE_TMAX,
    DEFAULT_ZONE_TMIN,
    DOMAIN,
    FORECAST_PERIOD_MINUTES,
    LOGGER,
    SUBENTRY_ATTIC,
    SUBENTRY_ZONE,
    SUN_ATTR_NEXT_SETTING,
    SUN_ENTITY,
    SUN_STATE_BELOW_HORIZON,
    WEATHER_ATTR_CLOUD_COVERAGE,
    WEATHER_ATTR_FORECAST,
    WEATHER_ATTR_FORECAST_TIME,
    WEATHER_CACHE_MINUTES,
    WEATHER_DOMAIN,
    WEATHER_FORECAST_HOURLY,
    WEATHER_SERVICE_GET_FORECASTS,
)
from .engine import (
    Anomaly,
    AnomalyType,
    AtticState,
    BoostBlocker,
    BoostInfo,
    Command,
    Decisions,
    EngineMemory,
    EngineParams,
    EngineState,
    EventType,
    ForceReason,
    SystemState,
    ZoneParams,
    ZoneState,
    decide,
    restore_memory,
)
from .estimator import (
    Estimate,
    Estimator,
    EstimatorEvent,
    EstimatorEventType,
    EstimatorResult,
    Measurement,
    Quantity,
    Sample,
    SubjectStatus,
)
from .notify import Notifier
from .storage import (
    DEFAULT_SWITCHES,
    KEY_CONTROL_ACTIVE,
    KEY_ENGINE,
    KEY_ESTIMATOR,
    KEY_NOTIFICATIONS,
    KEY_SWITCHES,
    MultizoneHeatingStore,
    parse_switches,
)

if TYPE_CHECKING:
    from . import MultizoneHeatingConfigEntry

SWITCH_DOMAIN = "switch"

# Upper bound for a single switch service call (keeps the cycle responsive)
SERVICE_CALL_TIMEOUT = 10.0  # s

# Anomalies reported by a single cycle (not a persistent condition): they are
# logged every time and never "resolved".
ONE_SHOT_ANOMALIES: frozenset[AnomalyType] = frozenset(
    {AnomalyType.MIN_RUN_NOT_RESPECTED}
)

_UNAVAILABLE_STATES = frozenset({STATE_UNAVAILABLE, STATE_UNKNOWN})


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ZoneConfig:
    """Entities and parameters of a controllable zone (a ``zone`` subentry)."""

    zone_id: str  # subentry_id: stable across renames and reconfigurations
    name: str
    climate: str
    input: str
    output: str
    limit_switch: str
    status_text: str | None
    params: ZoneParams


@dataclass(frozen=True, slots=True)
class AtticConfig:
    """Entities of the attic (the optional ``attic`` subentry)."""

    attic_id: str  # subentry_id
    name: str
    climates: tuple[str, ...]
    limit_switch: str


@dataclass(frozen=True, slots=True)
class ControllerConfig:
    """Configuration read from the config entry options and subentries."""

    valve_actuator: str
    cycle: timedelta
    zones: Mapping[str, ZoneConfig]
    attic: AtticConfig | None
    # None: no grid exchange sensor, PV boost disabled (REQUIREMENTS 10.2)
    grid_sensor: str | None
    grid_invert: bool
    weather: str | None
    params: EngineParams


def build_config(entry: MultizoneHeatingConfigEntry) -> ControllerConfig:
    """Build the controller configuration from the config entry."""
    options = entry.options
    zones: dict[str, ZoneConfig] = {}
    attic: AtticConfig | None = None
    for subentry_id, subentry in entry.subentries.items():
        data = subentry.data
        if subentry.subentry_type == SUBENTRY_ZONE:
            zones[subentry_id] = ZoneConfig(
                zone_id=subentry_id,
                name=subentry.title,
                climate=data[CONF_CLIMATE],
                input=data[CONF_INPUT],
                output=data[CONF_OUTPUT],
                limit_switch=data[CONF_LIMIT_SWITCH],
                status_text=data.get(CONF_STATUS_TEXT),
                params=ZoneParams(
                    delta=float(data.get(CONF_DELTA, DEFAULT_ZONE_DELTA)),
                    tmin=float(data.get(CONF_TMIN, DEFAULT_ZONE_TMIN)),
                    tmax=float(data.get(CONF_TMAX, DEFAULT_ZONE_TMAX)),
                    tboost=float(data.get(CONF_TBOOST, DEFAULT_ZONE_TBOOST)),
                ),
            )
        elif subentry.subentry_type == SUBENTRY_ATTIC:
            attic = AtticConfig(
                attic_id=subentry_id,
                name=subentry.title,
                climates=tuple(data[CONF_ATTIC_CLIMATES]),
                limit_switch=data[CONF_LIMIT_SWITCH],
            )

    def minutes(key: str, default: float) -> timedelta:
        return timedelta(minutes=float(options.get(key, default)))

    grid_sensor: str | None = options.get(CONF_GRID_SENSOR) or None
    weather: str | None = options.get(CONF_WEATHER) or None
    params = EngineParams(
        zones={zone_id: zone.params for zone_id, zone in zones.items()},
        min_run=minutes(CONF_MIN_RUN_MINUTES, DEFAULT_MIN_RUN_MINUTES),
        engage_threshold=float(
            options.get(CONF_ENGAGE_THRESHOLD, DEFAULT_ENGAGE_THRESHOLD)
        ),
        release_threshold=float(
            options.get(CONF_RELEASE_THRESHOLD, DEFAULT_RELEASE_THRESHOLD)
        ),
        heat_pump_power_kw=float(
            options.get(CONF_HEAT_PUMP_POWER, DEFAULT_HEAT_PUMP_POWER_KW)
        ),
        # Without a grid exchange sensor the PV boost is disabled (10.2)
        boost_enabled=grid_sensor is not None,
        boost_threshold_kw=float(
            options.get(CONF_BOOST_THRESHOLD, DEFAULT_BOOST_THRESHOLD_KW)
        ),
        boost_hysteresis_kw=float(
            options.get(CONF_BOOST_HYSTERESIS, DEFAULT_BOOST_HYSTERESIS_KW)
        ),
        filter_tau=minutes(CONF_FILTER_TAU, DEFAULT_FILTER_TAU_MINUTES),
        boost_start_delay=minutes(
            CONF_BOOST_START_DELAY, DEFAULT_BOOST_START_DELAY_MINUTES
        ),
        boost_stop_delay=minutes(
            CONF_BOOST_STOP_DELAY, DEFAULT_BOOST_STOP_DELAY_MINUTES
        ),
        use_sunset=bool(options.get(CONF_USE_SUNSET, DEFAULT_USE_SUNSET)),
        use_weather=weather is not None,
        cloud_threshold=float(
            options.get(CONF_CLOUD_THRESHOLD, DEFAULT_CLOUD_THRESHOLD_PERCENT)
        ),
    )
    return ControllerConfig(
        valve_actuator=options[CONF_VALVE_ACTUATOR],
        cycle=timedelta(
            seconds=int(options.get(CONF_CYCLE_SECONDS, DEFAULT_CYCLE_SECONDS))
        ),
        zones=zones,
        attic=attic,
        grid_sensor=grid_sensor,
        grid_invert=bool(options.get(CONF_GRID_INVERT, False)),
        weather=weather,
        params=params,
    )


# ---------------------------------------------------------------------------
# PV boost inputs (REQUIREMENTS 4.5, phase 5)
# ---------------------------------------------------------------------------


def next_hour_cloud_coverage(
    forecast: list[Any], now: datetime, period: timedelta | None = None
) -> float | None:
    """Return the cloud coverage (%) expected for the next hour (10.11).

    Every hourly forecast covers ``period`` (one hour) from its ``datetime``.
    The result is the highest coverage among the forecasts overlapping
    ``[now, now + 1 h)``, e.g. at 10:05 those of 10:00 and 11:00. ``None`` if
    no overlapping forecast has a numeric ``cloud_coverage``.
    """
    period = period or timedelta(minutes=FORECAST_PERIOD_MINUTES)
    end = now + timedelta(hours=1)
    values: list[float] = []
    for item in forecast:
        if not isinstance(item, Mapping):
            continue
        raw_start = item.get(WEATHER_ATTR_FORECAST_TIME)
        if isinstance(raw_start, datetime):
            start: datetime | None = raw_start
        elif isinstance(raw_start, str):
            start = dt_util.parse_datetime(raw_start)
        else:
            start = None
        if start is None:
            continue
        if start.tzinfo is None:  # naive: local time of Home Assistant
            start = start.replace(tzinfo=dt_util.get_default_time_zone())
        coverage = item.get(WEATHER_ATTR_CLOUD_COVERAGE)
        if isinstance(coverage, bool) or not isinstance(coverage, int | float):
            continue
        if start < end and start + period > now:
            values.append(float(coverage))
    return max(values) if values else None


def _kw(value: float | None) -> str:
    """Format a power in kW for the log."""
    return f"{value:.2f}" if value is not None else "-"


def _minutes_text(value: timedelta | None) -> str:
    """Format a duration in minutes for the log."""
    return f"{value.total_seconds() / 60:.0f} min" if value is not None else "-"


@dataclass(frozen=True, slots=True)
class _SunReading:
    """Result of reading ``sun.sun``."""

    time_to_sunset: timedelta | None  # None: no data
    night: bool | None  # None: unknown


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CycleData:
    """Result of a cycle: the engine input snapshot and its decisions.

    ``estimates`` holds the exposed estimator values by subject (zone id or
    attic climate entity id); ``estimator_anomalies`` the "forced zone not
    heating" anomalies of the cycle (REQUIREMENTS 5, 7). ``last_measurements``
    and ``estimator_status`` are the estimator diagnostics by subject (10.34).
    """

    state: EngineState
    decisions: Decisions
    estimates: Mapping[str, Mapping[Quantity, Estimate]] = field(default_factory=dict)
    estimator_anomalies: tuple[Anomaly, ...] = ()
    last_measurements: Mapping[str, Mapping[Quantity, Measurement]] = field(
        default_factory=dict
    )
    estimator_status: Mapping[str, SubjectStatus] = field(default_factory=dict)

    @property
    def anomalies(self) -> tuple[Anomaly, ...]:
        """Return all the anomalies of the cycle (engine and estimator)."""
        return self.decisions.anomalies + self.estimator_anomalies


class MultizoneHeatingController(DataUpdateCoordinator[CycleData]):
    """Run the control cycle and own the forcing outputs of the zones."""

    config_entry: MultizoneHeatingConfigEntry

    def __init__(self, hass: HomeAssistant, entry: MultizoneHeatingConfigEntry) -> None:
        """Initialize the controller."""
        self.config = build_config(entry)
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=self.config.cycle,
        )
        self._store = MultizoneHeatingStore(hass, entry.entry_id)
        self._control_active = False  # first installation: off (phase 3)
        self._switches: dict[str, bool] = dict(DEFAULT_SWITCHES)
        self._saved_engine: dict[str, Any] = {}
        self._last_saved: dict[str, Any] | None = None
        self._memory: EngineMemory | None = None
        self._restored = False
        self._restore_warned = False
        self._started = False
        self._stopping = False
        self._unsub_started: CALLBACK_TYPE | None = None
        self._unsub_listener: CALLBACK_TYPE | None = None
        # Weather forecast cache (REQUIREMENTS 4.5): (fetch time, forecast)
        self._forecast: list[Any] | None = None
        self._forecast_time: datetime | None = None
        # Estimator (REQUIREMENTS 5): only the daily aggregates are persisted
        self._estimator = Estimator()
        self._temp_steps: dict[str, float | None] = {}  # climate -> step (log)
        # Notifications (REQUIREMENTS 7, phase 7)
        self._notifier = Notifier(
            hass, entry, self.config, self.switch_on, self._no_heat_timeout
        )
        # Log de-duplication
        self._active_anomalies: dict[str, Anomaly] = {}
        self._last_forced: dict[str, tuple[ForceReason, ...]] = {}
        self._last_state: SystemState | None = None
        self._input_problems: dict[str, str] = {}  # boost input -> problem
        self._boost_postponed: BoostBlocker | None = None

    # -- Lifecycle ----------------------------------------------------------

    async def async_load(self) -> None:
        """Load the persisted data. Call once, before :meth:`async_start`."""
        stored = await self._store.async_load()
        engine = stored.get(KEY_ENGINE)
        self._saved_engine = dict(engine) if isinstance(engine, Mapping) else {}
        self._control_active = stored.get(KEY_CONTROL_ACTIVE) is True
        self._switches = parse_switches(stored.get(KEY_SWITCHES))
        self._estimator = Estimator.from_dict(stored.get(KEY_ESTIMATOR))
        # Zones or attic thermostats removed from the configuration: forget them
        self._estimator.retain(self.estimator_subjects)
        self._notifier.restore(stored.get(KEY_NOTIFICATIONS))
        self._last_saved = stored or None
        LOGGER.debug(
            "Loaded stored data: control active=%s, switches=%s, run state=%s",
            self._control_active,
            self._switches,
            self._saved_engine,
        )
        if self.hass.config.units.temperature_unit != UnitOfTemperature.CELSIUS:
            LOGGER.warning(
                "Home Assistant uses %s: all temperatures and thresholds of "
                "Multizone Heating are interpreted as °C, without conversion",
                self.hass.config.units.temperature_unit,
            )

    @callback
    def async_start(self) -> None:
        """Start the cycle once Home Assistant has started."""
        self._unsub_started = async_at_started(self.hass, self._async_hass_started)

    async def _async_hass_started(self, _hass: HomeAssistant) -> None:
        """Run the first cycle and keep the loop running."""
        self._unsub_started = None
        if self._stopping:
            return
        self._started = True
        LOGGER.info(
            "Multizone Heating started: %d zone(s), attic %s, cycle %s s, control %s",
            len(self.config.zones),
            "configured" if self.config.attic else "not configured",
            int(self.config.cycle.total_seconds()),
            "active" if self._control_active else "inactive",
        )
        # The coordinator only polls while it has listeners: this internal one
        # keeps the cycle running even without entities. A new cycle is
        # scheduled only when the previous one has finished (no overlap).
        self._unsub_listener = self.async_add_listener(self._handle_cycle_done)
        await self.async_refresh()

    @callback
    def _handle_cycle_done(self) -> None:
        """Do nothing: this listener only keeps the cycle scheduled."""

    @callback
    @override
    def _schedule_refresh(self) -> None:
        """Schedule the next cycle, but never before Home Assistant has started.

        The entities subscribe when they are added, which during startup can
        happen well before the entities of the other integrations are loaded.
        """
        if self._started:
            super()._schedule_refresh()

    @override
    async def async_shutdown(self) -> None:
        """Stop the cycle and save the pending run state.

        The forcing outputs are intentionally left as they are: the integration
        reloads at every configuration change, and if Home Assistant stops the
        outputs fall back within 10 minutes thanks to their Auto OFF.
        """
        self._stopping = True
        if self._unsub_started is not None:
            self._unsub_started()
            self._unsub_started = None
        if self._unsub_listener is not None:
            self._unsub_listener()
            self._unsub_listener = None
        await super().async_shutdown()
        await self._async_save_if_changed()

    # -- Control active -----------------------------------------------------

    @property
    def control_active(self) -> bool:
        """Return True if the controller may command the outputs."""
        return self._control_active

    async def async_set_control_active(self, active: bool) -> None:
        """Turn "Control active" on or off (persisted)."""
        if active == self._control_active:
            return
        self._control_active = active
        if active:
            LOGGER.info("Control active: the zone forcing outputs are now commanded")
        else:
            LOGGER.info(
                "Control inactive: no command is sent; outputs left on fall "
                "back by their Auto OFF"
            )
        await self._async_save_if_changed()
        self.async_update_listeners()

    # -- Notification switches ----------------------------------------------

    def switch_on(self, key: str) -> bool:
        """Return the state of a notification switch (``storage.SWITCH_*``)."""
        return self._switches[key]

    async def async_set_switch(self, key: str, on: bool) -> None:
        """Turn a notification switch on or off (persisted immediately)."""
        if key not in self._switches:
            raise KeyError(key)
        if self._switches[key] == on:
            return
        self._switches[key] = on
        LOGGER.info("Switch %s turned %s", key, "on" if on else "off")
        await self._async_save_if_changed()
        self.async_update_listeners()

    # -- Cycle --------------------------------------------------------------

    @override
    async def _async_update_data(self) -> CycleData:
        """Run one control cycle."""
        now = dt_util.utcnow()
        state = self._read_state(now)
        if self.config.params.boost_enabled:
            state = await self._async_read_boost_inputs(state)
        memory = self._restore_if_needed(state, now)
        decisions = decide(state, self.config.params, memory)
        self._memory = decisions.memory
        await self._async_apply(decisions.commands)
        estimation = self._estimator.update(self._estimator_samples(state, decisions))
        self._log_cycle(state, decisions, estimation.anomalies)
        self._log_estimation(estimation)
        cycle = CycleData(
            state=state,
            decisions=decisions,
            estimates={
                subject: self._estimator.estimates(subject, state.today)
                for subject in self.estimator_subjects
            },
            estimator_anomalies=estimation.anomalies,
            last_measurements={
                subject: self._estimator.last_measurements(subject)
                for subject in self.estimator_subjects
            },
            estimator_status={
                subject: self._estimator.status(subject)
                for subject in self.estimator_subjects
            },
        )
        await self._notifier.async_process(cycle)
        await self._async_save_if_changed()
        return cycle

    # -- Estimator (REQUIREMENTS 5) -----------------------------------------

    @property
    def estimator_subjects(self) -> list[str]:
        """Return the estimator subjects: zone ids and attic climate ids."""
        subjects = list(self.config.zones)
        if self.config.attic is not None:
            subjects.extend(self.config.attic.climates)
        return subjects

    def _estimator_samples(
        self, state: EngineState, decisions: Decisions
    ) -> dict[str, Sample]:
        """Build one estimator sample per zone and per attic thermostat."""
        samples: dict[str, Sample] = {}
        for zone_id, zone in self.config.zones.items():
            reading = state.zones[zone_id]
            decision = decisions.zones.get(zone_id)
            self._log_temp_step(zone.climate)
            samples[zone_id] = Sample(
                now=state.now,
                today=state.today,
                temperature=reading.temperature,
                valve_open=reading.valve_open,
                pdc_on=state.pdc_on,
                setpoint=reading.setpoint,
                request=reading.request,
                forced=decision is not None and decision.forced,
            )
        attic = self.config.attic
        if attic is not None and state.attic is not None:
            for climate in attic.climates:
                self._log_temp_step(climate)
                samples[climate] = Sample(
                    now=state.now,
                    today=state.today,
                    temperature=self._float_attr(
                        self._available(climate), ATTR_CURRENT_TEMPERATURE
                    ),
                    valve_open=state.attic.request,
                    pdc_on=state.pdc_on,
                )
        return samples

    def _log_temp_step(self, climate: str) -> None:
        """DEBUG the ``target_temp_step`` of a thermostat when it changes.

        Only informative: the rise is always confirmed with a 0.1 °C step,
        the real sensor resolution (REQUIREMENTS 10.14).
        """
        step = self._float_attr(self._available(climate), ATTR_TARGET_TEMP_STEP)
        if climate in self._temp_steps and self._temp_steps[climate] == step:
            return
        self._temp_steps[climate] = step
        LOGGER.debug(
            "%s: target_temp_step %s; the estimator uses a %.1f °C step",
            climate,
            step,
            self._estimator.step,
        )

    def _no_heat_timeout(self, subject: str, today: date) -> timedelta:
        """Return the "forced zone not heating" limit of a zone (notifications)."""
        return self._estimator.no_heat_timeout(subject, today)

    def _subject_name(self, subject: str) -> str:
        """Return the zone name, or the attic climate entity id."""
        zone = self.config.zones.get(subject)
        return zone.name if zone is not None else subject

    def _log_estimation(self, estimation: EstimatorResult) -> None:
        """INFO for each recorded value, DEBUG for the other events."""
        for event in estimation.events:
            text = self._describe_estimator_event(event)
            if event.type is EstimatorEventType.RECORDED:
                LOGGER.info("Estimator: %s", text)
            else:
                LOGGER.debug("Estimator: %s", text)

    def _describe_estimator_event(self, event: EstimatorEvent) -> str:
        name = self._subject_name(event.subject)
        if event.type is EstimatorEventType.RECORDED and event.quantity is not None:
            unit = {
                Quantity.DEAD_TIME: "min",
                Quantity.HEATING_RATE: "°C/h",
                Quantity.ON_THRESHOLD: "°C",
                Quantity.OFF_THRESHOLD: "°C",
            }[event.quantity]
            return f"{name}: {event.quantity.value} {event.value} {unit} recorded"
        text = f"{name}: {event.type.value}"
        if event.value is not None:
            text += f" (T0 {event.value} °C)"
        if event.detail:
            text += f" ({event.detail})"
        return text

    def _restore_if_needed(self, state: EngineState, now: datetime) -> EngineMemory:
        """Return the memory for this cycle, restoring it after a restart.

        Until the valve actuator is available the run state is rebuilt from
        the stored data at every cycle (the engine freezes the run tracking
        while it is unavailable) and nothing is saved, so the stored state is
        not lost. The forced set of the previous cycle is always kept.
        """
        if self._restored and self._memory is not None:
            return self._memory
        forced = self._memory.forced if self._memory is not None else frozenset()
        last_changed: datetime | None = None
        if state.pdc_on is not None and (
            actuator := self.hass.states.get(self.config.valve_actuator)
        ):
            last_changed = actuator.last_changed
        memory = replace(
            restore_memory(self._saved_engine, state.pdc_on, last_changed, now),
            forced=forced,
        )
        if state.pdc_on is None:
            if not self._restore_warned:
                self._restore_warned = True
                LOGGER.warning(
                    "Valve actuator %s unavailable: run state restore and output "
                    "commands postponed until it is read (outputs left on fall "
                    "back by their Auto OFF)",
                    self.config.valve_actuator,
                )
            return memory
        self._restored = True
        LOGGER.info(
            "Run state restored: heat pump %s%s",
            "on" if state.pdc_on else "off",
            f" since {dt_util.as_local(memory.pdc_started).isoformat()}"
            if memory.pdc_started is not None
            else "",
        )
        return memory

    # -- Reading ------------------------------------------------------------

    def _available(self, entity_id: str | None) -> State | None:
        """Return the state object, or None if missing/unavailable/unknown."""
        if entity_id is None:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in _UNAVAILABLE_STATES:
            return None
        return state

    def _read_bool(self, entity_id: str) -> bool | None:
        """Return True/False for on/off, None otherwise."""
        state = self._available(entity_id)
        if state is None:
            return None
        if state.state == STATE_ON:
            return True
        if state.state == STATE_OFF:
            return False
        return None

    @staticmethod
    def _float_attr(state: State | None, attribute: str) -> float | None:
        """Return a numeric attribute, None if missing or not a number."""
        if state is None:
            return None
        value = state.attributes.get(attribute)
        if isinstance(value, bool) or value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _read_zone(self, zone: ZoneConfig) -> ZoneState:
        """Read the entities of a zone."""
        climate = self._available(zone.climate)
        status = self._available(zone.status_text)
        return ZoneState(
            temperature=self._float_attr(climate, ATTR_CURRENT_TEMPERATURE),
            setpoint=self._float_attr(climate, ATTR_TEMPERATURE),
            request=self._read_bool(zone.input),
            output_on=self._read_bool(zone.output),
            valve_open=self._read_bool(zone.limit_switch),
            status_text=status.state if status is not None else None,
        )

    def _read_state(self, now: datetime) -> EngineState:
        """Build the engine input snapshot."""
        config = self.config
        return EngineState(
            now=now,
            today=dt_util.as_local(now).date(),
            pdc_on=self._read_bool(config.valve_actuator),
            control_active=self._control_active,
            zones={
                zone_id: self._read_zone(zone) for zone_id, zone in config.zones.items()
            },
            attic=AtticState(request=self._read_bool(config.attic.limit_switch))
            if config.attic is not None
            else None,
        )

    # -- Reading: PV boost inputs (REQUIREMENTS 4.5) -------------------------

    async def _async_read_boost_inputs(self, state: EngineState) -> EngineState:
        """Add grid exchange, time to sunset and cloud coverage to the state."""
        sun = self._read_sun(state.now)
        return replace(
            state,
            grid_kw=self._read_grid(),
            time_to_sunset=sun.time_to_sunset,
            cloud_coverage=await self._async_read_clouds(state.now, sun.night),
        )

    def _report_input(self, key: str, problem: str | None) -> None:
        """Log a boost input problem once (WARNING) and its resolution (INFO)."""
        if problem is not None:
            if self._input_problems.get(key) != problem:
                LOGGER.warning("Boost input %s: %s", key, problem)
            self._input_problems[key] = problem
        elif (previous := self._input_problems.pop(key, None)) is not None:
            LOGGER.info("Boost input %s available again (was: %s)", key, previous)

    def _read_grid(self) -> float | None:
        """Return the grid exchange in kW, positive = import (REQUIREMENTS 2).

        Converted from the unit of the sensor and inverted if configured.
        Unavailable or not numeric -> ``None`` (the engine reports the
        ``grid_unavailable`` anomaly); a unit that is not a power -> ``None``
        and a warning naming the unit.
        """
        sensor = self.config.grid_sensor
        state = self._available(sensor)
        if state is None:
            return None
        try:
            value = float(state.state)
        except ValueError:
            return None
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if unit not in PowerConverter.VALID_UNITS:
            self._report_input(
                "grid", f"{sensor} has unit {unit!r}, a power unit (W, kW) is needed"
            )
            return None
        self._report_input("grid", None)
        kw = PowerConverter.convert(value, unit, UnitOfPower.KILO_WATT)
        return -kw if self.config.grid_invert else kw

    def _read_sun(self, now: datetime) -> _SunReading:
        """Return the time to the next sunset from ``sun.sun`` (10.12).

        Below the horizon the time is zero, so the sunset check fails: with
        only photovoltaics there is no boost at night (``next_setting`` would
        be tomorrow's sunset). Missing ``sun.sun`` -> no data, check ignored.
        """
        sun = self._available(SUN_ENTITY)
        if sun is None:
            if self.config.params.use_sunset:
                self._report_input(
                    "sunset", f"{SUN_ENTITY} not available, sunset check ignored"
                )
            return _SunReading(time_to_sunset=None, night=None)
        if sun.state == SUN_STATE_BELOW_HORIZON:
            self._report_input("sunset", None)
            return _SunReading(time_to_sunset=timedelta(0), night=True)
        raw = sun.attributes.get(SUN_ATTR_NEXT_SETTING)
        setting = dt_util.parse_datetime(raw) if isinstance(raw, str) else None
        if setting is None or setting.tzinfo is None:
            if self.config.params.use_sunset:
                self._report_input(
                    "sunset",
                    f"{SUN_ENTITY} has no valid {SUN_ATTR_NEXT_SETTING}, "
                    "sunset check ignored",
                )
            return _SunReading(time_to_sunset=None, night=False)
        self._report_input("sunset", None)
        return _SunReading(time_to_sunset=max(setting - now, timedelta(0)), night=False)

    async def _async_read_clouds(
        self, now: datetime, night: bool | None
    ) -> float | None:
        """Return the cloud coverage expected for the next hour (10.11).

        The hourly forecast is fetched with ``weather.get_forecasts`` at most
        once every 15 minutes and never at night. Errors, missing entity or
        missing data -> ``None``: the engine ignores the check (4.5).
        """
        weather = self.config.weather
        if weather is None or night:
            return None
        cache_valid = (
            self._forecast_time is not None
            and now - self._forecast_time < timedelta(minutes=WEATHER_CACHE_MINUTES)
        )
        if not cache_valid:
            if self._available(weather) is None:
                self._report_input(
                    "clouds", f"{weather} not available, cloud check ignored"
                )
                return None
            self._forecast = await self._async_fetch_forecast(weather)
            self._forecast_time = now
        if self._forecast is None:
            return None  # fetch failed: already reported
        coverage = next_hour_cloud_coverage(self._forecast, now)
        if coverage is None:
            self._report_input(
                "clouds",
                f"{weather} has no cloud coverage for the next hour, "
                "cloud check ignored",
            )
        else:
            self._report_input("clouds", None)
        return coverage

    async def _async_fetch_forecast(self, weather: str) -> list[Any] | None:
        """Call ``weather.get_forecasts`` (hourly); ``None`` on error."""
        try:
            async with asyncio.timeout(SERVICE_CALL_TIMEOUT):
                response = await self.hass.services.async_call(
                    WEATHER_DOMAIN,
                    WEATHER_SERVICE_GET_FORECASTS,
                    {ATTR_ENTITY_ID: weather, "type": WEATHER_FORECAST_HOURLY},
                    blocking=True,
                    return_response=True,
                )
        except (HomeAssistantError, TimeoutError) as err:
            self._report_input(
                "clouds",
                f"hourly forecast of {weather} not available "
                f"({err or type(err).__name__}), cloud check ignored",
            )
            return None
        result = response.get(weather) if isinstance(response, Mapping) else None
        forecast = (
            result.get(WEATHER_ATTR_FORECAST) if isinstance(result, Mapping) else None
        )
        if not isinstance(forecast, list):
            self._report_input(
                "clouds",
                f"unexpected forecast response from {weather}, cloud check ignored",
            )
            return None
        LOGGER.debug("Hourly forecast of %s: %d entries", weather, len(forecast))
        return forecast

    # -- Actuation ----------------------------------------------------------

    async def _async_apply(self, commands: tuple[Command, ...]) -> None:
        """Execute the commands in order, or only log them (REQUIREMENTS 4.6).

        No command is sent before the valve actuator has been read once since
        the start (REQUIREMENTS 10.24).
        """
        if not commands:
            return
        if not self._control_active:
            LOGGER.debug(
                "Control inactive, would have done: %s",
                ", ".join(self._describe_command(c) for c in commands),
            )
            return
        if not self._restored:
            LOGGER.debug(
                "Valve actuator not read yet since the start, commands suspended: %s",
                ", ".join(self._describe_command(c) for c in commands),
            )
            return
        for command in commands:
            entity_id = self.config.zones[command.zone_id].output
            try:
                async with asyncio.timeout(SERVICE_CALL_TIMEOUT):
                    await self.hass.services.async_call(
                        SWITCH_DOMAIN,
                        command.action.value,
                        {ATTR_ENTITY_ID: entity_id},
                        blocking=True,
                    )
            except (HomeAssistantError, TimeoutError) as err:
                # One failed command must not stop the others
                LOGGER.error(
                    "Command %s failed: %s",
                    self._describe_command(command),
                    err or type(err).__name__,
                )

    # -- Persistence --------------------------------------------------------

    def _persisted(self) -> dict[str, Any]:
        """Return the data to persist."""
        engine = (
            self._memory.as_dict()
            if self._restored and self._memory is not None
            else self._saved_engine
        )
        return {
            KEY_ENGINE: engine,
            KEY_CONTROL_ACTIVE: self._control_active,
            KEY_SWITCHES: dict(self._switches),
            KEY_ESTIMATOR: self._estimator.as_dict(),
            KEY_NOTIFICATIONS: self._notifier.as_dict(),
        }

    async def _async_save_if_changed(self) -> None:
        """Save only when the persistent data changed (a few times per hour)."""
        data = self._persisted()
        if data == self._last_saved:
            return
        await self._store.async_save(data)
        self._last_saved = data
        LOGGER.debug("Saved %s", data)

    # -- Logging ------------------------------------------------------------

    def _zone_name(self, zone_id: str | None) -> str:
        if zone_id is None:
            return ""
        zone = self.config.zones.get(zone_id)
        return zone.name if zone is not None else zone_id

    def _describe_command(self, command: Command) -> str:
        zone = self.config.zones.get(command.zone_id)
        output = zone.output if zone is not None else "?"
        return f"{command.action.value} {self._zone_name(command.zone_id)} ({output})"

    def _describe_anomaly(self, anomaly: Anomaly) -> str:
        text = anomaly.type.value
        if anomaly.zone_id is not None:
            text += f" [{self._zone_name(anomaly.zone_id)}]"
        if anomaly.detail:
            text += f": {anomaly.detail}"
        return text

    def _describe_forced(self, forced: Mapping[str, tuple[ForceReason, ...]]) -> str:
        if not forced:
            return "none"
        return ", ".join(
            f"{self._zone_name(zone_id)} ({'+'.join(r.value for r in reasons)})"
            for zone_id, reasons in forced.items()
        )

    def _log_cycle(
        self,
        state: EngineState,
        decisions: Decisions,
        estimator_anomalies: tuple[Anomaly, ...] = (),
    ) -> None:
        """Log the cycle: DEBUG summary, INFO changes, WARNING anomalies."""
        forced = decisions.forced_zones
        LOGGER.debug(
            "Cycle: heat pump %s, state %s, min run %s (%s left), aggregation %s, "
            "forced: %s, commands: %s, anomalies: %d",
            "on" if decisions.pdc_on else "off",
            decisions.system_state.value,
            "active" if decisions.min_run_active else "inactive",
            decisions.min_run_remaining,
            "active" if decisions.aggregation_active else "inactive",
            self._describe_forced(forced),
            ", ".join(self._describe_command(c) for c in decisions.commands) or "none",
            len(decisions.anomalies),
        )
        for zone_id, zone in self.config.zones.items():
            reading = state.zones.get(zone_id)
            decision = decisions.zones.get(zone_id)
            if reading is None or decision is None:
                continue
            LOGGER.debug(
                "%s: T %s, SP %s, R %s, D %s, forced %s (%s), excluded %s, at Tmax %s",
                zone.name,
                reading.temperature,
                reading.setpoint,
                reading.request,
                f"{decision.distance:.2f}" if decision.distance is not None else "-",
                decision.forced,
                "+".join(r.value for r in decision.reasons) or "none",
                decision.excluded,
                decision.blocked_by_tmax,
            )

        for event in decisions.events:
            if event.type is EventType.PDC_STARTED:
                LOGGER.info(
                    "Heat pump started (starts today: %d)", decisions.starts_today
                )
            elif event.type is EventType.PDC_STOPPED:
                LOGGER.info("Heat pump stopped")
            elif event.type is EventType.BOOST_STARTED:
                LOGGER.info(
                    "Boost started: filtered surplus %s kW, zones: %s",
                    _kw(decisions.boost.ema_kw),
                    ", ".join(self._zone_name(z) for z in event.zones) or "none",
                )
            elif event.type is EventType.BOOST_ENDED:
                LOGGER.info(
                    "Boost ended: filtered surplus %s kW, zones were: %s",
                    _kw(decisions.boost.ema_kw),
                    ", ".join(self._zone_name(z) for z in event.zones) or "none",
                )

        if forced != self._last_forced:
            LOGGER.info("Forced zones: %s", self._describe_forced(forced))
            self._last_forced = dict(forced)

        if decisions.system_state != self._last_state:
            LOGGER.info(
                "System state: %s -> %s",
                self._last_state.value if self._last_state else "-",
                decisions.system_state.value,
            )
            self._last_state = decisions.system_state

        current: dict[str, Anomaly] = {}
        for anomaly in decisions.anomalies + estimator_anomalies:
            if anomaly.type in ONE_SHOT_ANOMALIES:
                LOGGER.warning("Anomaly: %s", self._describe_anomaly(anomaly))
                continue
            current[anomaly.key] = anomaly
            if anomaly.key not in self._active_anomalies:
                LOGGER.warning("Anomaly: %s", self._describe_anomaly(anomaly))
        for key, anomaly in self._active_anomalies.items():
            if key not in current:
                LOGGER.info("Anomaly resolved: %s", self._describe_anomaly(anomaly))
        self._active_anomalies = current

        if decisions.boost.enabled:
            self._log_boost(state, decisions.boost)

    def _log_boost(self, state: EngineState, boost: BoostInfo) -> None:
        """DEBUG boost details; INFO when a failed check postpones the start.

        Missing sunset or cloud data (check ignored) is logged by
        :meth:`_report_input` when it appears and when it is resolved.
        """
        memory = self._memory
        LOGGER.debug(
            "Boost: %s, surplus %s kW, filtered %s kW, available %s (%s), "
            "sunset %s, clouds %s, start delay left %s, stop timer since %s",
            "active" if boost.active else "inactive",
            _kw(boost.surplus_kw),
            _kw(boost.ema_kw),
            boost.available,
            boost.blocker.value,
            boost.sunset_check.value,
            boost.cloud_check.value,
            boost.start_delay_remaining,
            memory.below_since if memory is not None else None,
        )
        postponed = (
            boost.blocker
            if boost.start_delay_remaining == timedelta(0)
            and boost.blocker in (BoostBlocker.SUNSET, BoostBlocker.CLOUDS)
            else None
        )
        if postponed is not None and postponed != self._boost_postponed:
            params = self.config.params
            if postponed is BoostBlocker.SUNSET:
                detail = (
                    f"sunset in {_minutes_text(state.time_to_sunset)} "
                    f"< minimum run {_minutes_text(params.min_run)}"
                )
            else:
                detail = (
                    f"clouds {state.cloud_coverage:.0f} % "
                    f"> {params.cloud_threshold:.0f} %"
                )
            LOGGER.info("Boost start postponed with the heat pump off: %s", detail)
        self._boost_postponed = postponed

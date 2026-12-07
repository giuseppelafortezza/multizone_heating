"""Controller: control loop, entity reading, actuation, persistence (phase 3).

The controller is a :class:`DataUpdateCoordinator` whose data is the
:class:`CycleData` of the last cycle (engine input and
:class:`~.engine.Decisions`), read by the ``CoordinatorEntity`` entities.
Every cycle:

1. reads the configured entities and builds an :class:`EngineState`;
2. calls the pure :func:`~.engine.decide`;
3. if "Control active" is on, executes the commands (``switch.turn_on`` /
   ``switch.turn_off`` on the 1 Mini outputs, REQUIREMENTS 4.6); otherwise it
   only logs them ("would have done");
4. logs events, anomalies and changes;
5. persists the run state when it changes (REQUIREMENTS 4.2, 10.10).

The loop starts once Home Assistant has started, so that the Shelly and Tuya
entities are already loaded. The run state is restored on the first cycle in
which the valve actuator is available (REQUIREMENTS 4.2).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, override

from homeassistant.components.climate import ATTR_CURRENT_TEMPERATURE
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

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
    LOGGER,
    SUBENTRY_ATTIC,
    SUBENTRY_ZONE,
)
from .engine import (
    Anomaly,
    AnomalyType,
    AtticState,
    CheckResult,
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
from .storage import (
    DEFAULT_SWITCHES,
    KEY_CONTROL_ACTIVE,
    KEY_ENGINE,
    KEY_SWITCHES,
    MultizoneHeatingStore,
    parse_switches,
)

if TYPE_CHECKING:
    from . import MultizoneHeatingConfigEntry

SWITCH_DOMAIN = "switch"

# Upper bound for a single switch service call (Shelly RPC is local and fast)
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
                name=subentry.title,
                climates=tuple(data[CONF_ATTIC_CLIMATES]),
                limit_switch=data[CONF_LIMIT_SWITCH],
            )

    def minutes(key: str, default: float) -> timedelta:
        return timedelta(minutes=float(options.get(key, default)))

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
        # PV boost inputs (grid sensor, sun, weather) are read in phase 5
        boost_enabled=False,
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
        use_weather=bool(options.get(CONF_WEATHER)),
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
        grid_sensor=options.get(CONF_GRID_SENSOR) or None,
        params=params,
    )


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CycleData:
    """Result of a cycle: the engine input snapshot and its decisions."""

    state: EngineState
    decisions: Decisions


class MultizoneHeatingController(DataUpdateCoordinator[CycleData]):
    """Run the control cycle and own the 1 Mini outputs of the zones."""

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
        # Log de-duplication
        self._active_anomalies: dict[str, Anomaly] = {}
        self._last_forced: dict[str, tuple[ForceReason, ...]] = {}
        self._last_state: SystemState | None = None

    # -- Lifecycle ----------------------------------------------------------

    async def async_load(self) -> None:
        """Load the persisted data. Call once, before :meth:`async_start`."""
        stored = await self._store.async_load()
        engine = stored.get(KEY_ENGINE)
        self._saved_engine = dict(engine) if isinstance(engine, Mapping) else {}
        self._control_active = stored.get(KEY_CONTROL_ACTIVE) is True
        self._switches = parse_switches(stored.get(KEY_SWITCHES))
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
        happen well before the Shelly and Tuya entities are loaded.
        """
        if self._started:
            super()._schedule_refresh()

    @override
    async def async_shutdown(self) -> None:
        """Stop the cycle and save the pending run state.

        The 1 Mini outputs are intentionally left as they are: the integration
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
            LOGGER.info("Control active: the 1 Mini outputs are now commanded")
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
        memory = self._restore_if_needed(state, now)
        decisions = decide(state, self.config.params, memory)
        self._memory = decisions.memory
        await self._async_apply(decisions.commands)
        self._log_cycle(decisions)
        await self._async_save_if_changed()
        return CycleData(state=state, decisions=decisions)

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
                    "Valve actuator %s unavailable: run state restore postponed",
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

    # -- Actuation ----------------------------------------------------------

    async def _async_apply(self, commands: tuple[Command, ...]) -> None:
        """Execute the commands in order, or only log them (REQUIREMENTS 4.6)."""
        if not commands:
            return
        if not self._control_active:
            LOGGER.debug(
                "Control inactive, would have done: %s",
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

    def _log_cycle(self, decisions: Decisions) -> None:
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

        for event in decisions.events:
            if event.type is EventType.PDC_STARTED:
                LOGGER.info(
                    "Heat pump started (starts today: %d)", decisions.starts_today
                )
            elif event.type is EventType.PDC_STOPPED:
                LOGGER.info("Heat pump stopped")
            else:
                LOGGER.info(
                    "%s: %s",
                    event.type.value,
                    ", ".join(self._zone_name(z) for z in event.zones) or "-",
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
        for anomaly in decisions.anomalies:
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

        for check, result in (
            ("sunset", decisions.boost.sunset_check),
            ("cloud coverage", decisions.boost.cloud_check),
        ):
            if result is CheckResult.NO_DATA:
                LOGGER.info("Boost start: %s data missing, check ignored", check)

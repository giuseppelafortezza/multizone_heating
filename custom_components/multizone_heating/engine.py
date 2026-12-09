"""Pure control logic of the supervisor (REQUIREMENTS section 4).

This module must not import Home Assistant. The controller (phase 3) reads the
entities, builds an :class:`EngineState`, calls :func:`decide` once per cycle
and then executes (or only logs, if "Control active" is off) the returned
commands. :func:`decide` never mutates its inputs: the updated memory is
returned inside :class:`Decisions`.

Approved clarifications used here (REQUIREMENTS section 10):

* 10.8 - valves need more than 3 minutes to close, so forcing for the minimum
  run time starts only once the zone request ``R_z`` turns false (4.4, as
  written); a calling zone never receives a forcing reason except boost.
* 10.9 - blocking anomalies (system state ``ERROR``): valve actuator
  unavailable, valve status fault, all zones unavailable. Zones keep being managed.
* 10.10 - the run start and the zones active during the run are persisted.
* 10.13 - the boost availability (:attr:`BoostInfo.available`) is computed at
  every cycle; the sunset and cloud checks are evaluated at every cycle but
  still block the start only with the heat pump off (4.5).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
import math
from typing import Any

from .const import (
    DEFAULT_BOOST_HYSTERESIS_KW,
    DEFAULT_BOOST_START_DELAY_MINUTES,
    DEFAULT_BOOST_STOP_DELAY_MINUTES,
    DEFAULT_BOOST_THRESHOLD_KW,
    DEFAULT_CLOUD_THRESHOLD_PERCENT,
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
    VALVE_FAULT_KEYWORDS,
)

# ---------------------------------------------------------------------------
# Enums (values are stable strings: translation keys and notification keys)
# ---------------------------------------------------------------------------


class ForceReason(StrEnum):
    """Reason why a zone is forced (REQUIREMENTS 4.6)."""

    AGGREGATION = "aggregation"
    MIN_RUN = "min_run"
    BOOST = "boost"


class SystemState(StrEnum):
    """System state, in decreasing priority (REQUIREMENTS 4.8)."""

    ERROR = "error"
    BOOST = "boost"
    MIN_RUN = "min_run"
    AGGREGATION = "aggregation"
    DEMAND = "demand"
    OFF = "off"


class AnomalyType(StrEnum):
    """Anomalies (REQUIREMENTS 4.1, 4.4, 4.6, 7), engine and estimator."""

    VALVE_ACTUATOR_UNAVAILABLE = "valve_actuator_unavailable"
    ZONE_UNAVAILABLE = "zone_unavailable"
    ALL_ZONES_UNAVAILABLE = "all_zones_unavailable"
    ATTIC_UNAVAILABLE = "attic_unavailable"
    GRID_UNAVAILABLE = "grid_unavailable"
    VALVE_FAULT = "valve_fault"
    LOW_TEMPERATURE = "low_temperature"
    TMAX_REACHED = "tmax_reached"
    MIN_RUN_NOT_RESPECTED = "min_run_not_respected"
    # Detected by the estimator (REQUIREMENTS 7): forced zone with the valve
    # open and the heat pump on whose temperature does not rise in time
    ZONE_NOT_HEATING = "zone_not_heating"


# Anomalies that put the system state in ERROR (REQUIREMENTS 10.9)
BLOCKING_ANOMALIES: frozenset[AnomalyType] = frozenset(
    {
        AnomalyType.VALVE_ACTUATOR_UNAVAILABLE,
        AnomalyType.VALVE_FAULT,
        AnomalyType.ALL_ZONES_UNAVAILABLE,
    }
)


class MinRunCause(StrEnum):
    """Why the heat pump stopped before the minimum run time (REQUIREMENTS 4.4)."""

    CONTROL_INACTIVE = "control_inactive"
    ATTIC_ONLY = "attic_only"
    ZONES_UNAVAILABLE = "zones_unavailable"
    ZONES_AT_TMAX = "zones_at_tmax"
    UNKNOWN = "unknown"


class CheckResult(StrEnum):
    """Outcome of a boost start pre-condition (sunset, clouds).

    Evaluated at every cycle while the boost is enabled; it blocks the start
    only when the heat pump is off (REQUIREMENTS 4.5).
    """

    DISABLED = "disabled"  # not configured
    PASSED = "passed"
    FAILED = "failed"
    NO_DATA = "no_data"  # data missing: check ignored (to be logged)


class BoostBlocker(StrEnum):
    """Why the boost is not available now (REQUIREMENTS 10.13)."""

    NONE = "none"  # available (or already active)
    GRID_UNAVAILABLE = "grid_unavailable"
    LOW_SURPLUS = "low_surplus"
    SUNSET = "sunset"
    CLOUDS = "clouds"


class CommandAction(StrEnum):
    """Action on the forcing output of a zone."""

    TURN_ON = "turn_on"
    TURN_OFF = "turn_off"


class EventType(StrEnum):
    """Events emitted by a cycle."""

    PDC_STARTED = "pdc_started"
    PDC_STOPPED = "pdc_stopped"
    BOOST_STARTED = "boost_started"
    BOOST_ENDED = "boost_ended"


# ---------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ZoneParams:
    """Parameters of a controllable zone (REQUIREMENTS 3, 6)."""

    delta: float = DEFAULT_ZONE_DELTA
    tmin: float = DEFAULT_ZONE_TMIN
    tmax: float = DEFAULT_ZONE_TMAX
    tboost: float = DEFAULT_ZONE_TBOOST


@dataclass(frozen=True, slots=True)
class EngineParams:
    """Global parameters (REQUIREMENTS 4, 6). Zones are keyed by zone id."""

    zones: Mapping[str, ZoneParams] = field(default_factory=dict)
    min_run: timedelta = timedelta(minutes=DEFAULT_MIN_RUN_MINUTES)
    engage_threshold: float = DEFAULT_ENGAGE_THRESHOLD
    release_threshold: float = DEFAULT_RELEASE_THRESHOLD
    heat_pump_power_kw: float = DEFAULT_HEAT_PUMP_POWER_KW
    # False when no grid exchange sensor is configured (REQUIREMENTS 10.2)
    boost_enabled: bool = False
    boost_threshold_kw: float = DEFAULT_BOOST_THRESHOLD_KW
    boost_hysteresis_kw: float = DEFAULT_BOOST_HYSTERESIS_KW
    filter_tau: timedelta = timedelta(minutes=DEFAULT_FILTER_TAU_MINUTES)
    boost_start_delay: timedelta = timedelta(minutes=DEFAULT_BOOST_START_DELAY_MINUTES)
    boost_stop_delay: timedelta = timedelta(minutes=DEFAULT_BOOST_STOP_DELAY_MINUTES)
    use_sunset: bool = DEFAULT_USE_SUNSET
    # True when a weather entity is configured
    use_weather: bool = False
    cloud_threshold: float = DEFAULT_CLOUD_THRESHOLD_PERCENT


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ZoneState:
    """Readings of a zone. ``None`` means unavailable/unknown."""

    temperature: float | None = None
    setpoint: float | None = None
    request: bool | None = None  # R_z (thermostat demand)
    output_on: bool | None = None  # forcing output
    valve_open: bool | None = None  # V_z (limit switch), used by the estimator
    status_text: str | None = None  # valve status text (optional)


@dataclass(frozen=True, slots=True)
class AtticState:
    """Readings of the attic. ``request`` is its demand limit switch."""

    request: bool | None = None


@dataclass(frozen=True, slots=True)
class EngineState:
    """Snapshot of the inputs of one cycle, built by the controller."""

    now: datetime
    today: date  # local date, for the daily start counter
    pdc_on: bool | None  # valve actuator; None = unavailable
    control_active: bool
    zones: Mapping[str, ZoneState] = field(default_factory=dict)
    attic: AtticState | None = None  # None = attic not configured
    grid_kw: float | None = None  # kW, sign already normalised (+ = import)
    time_to_sunset: timedelta | None = None
    cloud_coverage: float | None = None  # % for the next hour


# ---------------------------------------------------------------------------
# Memory (state carried between cycles)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EngineMemory:
    """State carried from one cycle to the next.

    Only the run-related part is persisted (:meth:`as_dict`): boost filter and
    timers restart from scratch after a restart.
    """

    pdc_on: bool | None = None  # last known valve actuator state
    pdc_started: datetime | None = None
    starts_today: int = 0
    starts_date: date | None = None
    run_zones: frozenset[str] = frozenset()  # zones active during the run
    attic_in_run: bool = False
    aggregation_active: bool = False
    aggregation_zones: frozenset[str] = frozenset()
    forced: frozenset[str] = frozenset()  # zones forced in the last cycle
    boost_active: bool = False
    boost_zones: frozenset[str] = frozenset()
    boost_exited: frozenset[str] = frozenset()  # reached Tboost, waiting re-entry
    ema_kw: float | None = None
    ema_time: datetime | None = None
    above_since: datetime | None = None
    below_since: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return the persistent part as JSON-serialisable data."""
        return {
            "pdc_started": _iso(self.pdc_started),
            "starts_today": self.starts_today,
            "starts_date": _iso(self.starts_date),
            "run_zones": sorted(self.run_zones),
            "attic_in_run": self.attic_in_run,
            "aggregation_active": self.aggregation_active,
            "aggregation_zones": sorted(self.aggregation_zones),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EngineMemory:
        """Build a memory from :meth:`as_dict` output, ignoring invalid values."""
        starts_today = data.get("starts_today")
        return cls(
            pdc_started=_parse_datetime(data.get("pdc_started")),
            starts_today=starts_today
            if isinstance(starts_today, int) and starts_today >= 0
            else 0,
            starts_date=_parse_date(data.get("starts_date")),
            run_zones=_parse_ids(data.get("run_zones")),
            attic_in_run=data.get("attic_in_run") is True,
            aggregation_active=data.get("aggregation_active") is True,
            aggregation_zones=_parse_ids(data.get("aggregation_zones")),
        )


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _parse_ids(value: object) -> frozenset[str]:
    if not isinstance(value, list):
        return frozenset()
    return frozenset(item for item in value if isinstance(item, str))


def restore_pdc_start(
    saved: datetime | None,
    pdc_on: bool | None,
    last_changed: datetime | None,
    now: datetime,
) -> datetime | None:
    """Return the run start to use after a Home Assistant restart (REQ. 4.2).

    * heat pump off -> ``None`` (reset);
    * on with a coherent saved instant (not in the future) -> resume it;
    * on without a saved instant -> ``last_changed`` of the valve actuator
      (or ``now`` if unknown);
    * actuator unavailable -> keep a coherent saved instant, decided later.

    A stale saved instant (the pump cycled while HA was down) is harmless: it
    is older than the real start, so it can only shorten the minimum run.
    """
    coherent = saved if saved is not None and saved <= now else None
    if pdc_on is None:
        return coherent
    if not pdc_on:
        return None
    if coherent is not None:
        return coherent
    if last_changed is not None and last_changed <= now:
        return last_changed
    return now


def restore_memory(
    saved: Mapping[str, Any] | None,
    pdc_on: bool | None,
    last_changed: datetime | None,
    now: datetime,
) -> EngineMemory:
    """Build the initial memory after a restart from the persisted data."""
    memory = EngineMemory.from_dict(saved) if saved else EngineMemory()
    started = restore_pdc_start(memory.pdc_started, pdc_on, last_changed, now)
    if pdc_on is False:
        memory = replace(
            memory,
            run_zones=frozenset(),
            attic_in_run=False,
            aggregation_active=False,
            aggregation_zones=frozenset(),
        )
    return replace(memory, pdc_on=pdc_on, pdc_started=started)


# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Anomaly:
    """An anomaly. ``key`` identifies it for notification de-duplication."""

    type: AnomalyType
    zone_id: str | None = None
    detail: str | None = None

    @property
    def blocking(self) -> bool:
        """Return True if the anomaly puts the system in ERROR."""
        return self.type in BLOCKING_ANOMALIES

    @property
    def key(self) -> str:
        """Return a stable identifier (type and zone)."""
        return f"{self.type}:{self.zone_id or ''}"


@dataclass(frozen=True, slots=True)
class Command:
    """A command on the forcing output of a zone."""

    action: CommandAction
    zone_id: str


@dataclass(frozen=True, slots=True)
class EngineEvent:
    """An event of the cycle (heat pump start/stop, boost start/end)."""

    type: EventType
    zones: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ZoneDecision:
    """Result for a zone."""

    forced: bool = False
    reasons: tuple[ForceReason, ...] = ()
    distance: float | None = None  # D_z = SP_z - T_z
    excluded: bool = False
    blocked_by_tmax: bool = False


@dataclass(frozen=True, slots=True)
class BoostInfo:
    """Boost status of the cycle (REQUIREMENTS 4.5, 10.13).

    ``available`` tells whether the boost could start now, regardless of the
    start delay: the filtered surplus is above the threshold and, with the
    heat pump off, neither the sunset nor the cloud check fails. It stays true
    while the boost is active. ``blocker`` is the first reason why it is not
    available; ``start_delay_remaining`` the time left before the start delay
    elapses (``None`` when the surplus is not above the threshold or the boost
    is active).
    """

    enabled: bool = False
    active: bool = False
    surplus_kw: float | None = None  # surplus_raw, never negative (10.32)
    ema_kw: float | None = None  # never negative (10.32)
    zones: tuple[str, ...] = ()
    sunset_check: CheckResult = CheckResult.DISABLED
    cloud_check: CheckResult = CheckResult.DISABLED
    available: bool = False
    blocker: BoostBlocker = BoostBlocker.NONE
    start_delay_remaining: timedelta | None = None


@dataclass(frozen=True, slots=True)
class Decisions:
    """Everything decided in one cycle."""

    zones: Mapping[str, ZoneDecision]
    commands: tuple[Command, ...]
    anomalies: tuple[Anomaly, ...]
    events: tuple[EngineEvent, ...]
    system_state: SystemState
    pdc_on: bool
    min_run_active: bool
    min_run_remaining: timedelta
    aggregation_active: bool
    starts_today: int
    boost: BoostInfo
    memory: EngineMemory

    @property
    def forced_zones(self) -> dict[str, tuple[ForceReason, ...]]:
        """Return forced zones with their reasons."""
        return {zid: zd.reasons for zid, zd in self.zones.items() if zd.forced}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Zone:
    """A validated zone (all mandatory readings available)."""

    params: ZoneParams
    temperature: float
    setpoint: float
    request: bool
    output_on: bool

    @property
    def at_tmax(self) -> bool:
        return self.temperature >= self.params.tmax


@dataclass(frozen=True, slots=True)
class _Run:
    """Heat pump run tracking result."""

    started: datetime | None
    starts_today: int
    run_zones: frozenset[str]
    attic_in_run: bool
    aggregation_active: bool
    aggregation_zones: frozenset[str]
    min_run_active: bool
    min_run_remaining: timedelta


@dataclass(frozen=True, slots=True)
class _Boost:
    """Boost filter/timers result."""

    active: bool
    surplus_kw: float | None
    ema_kw: float | None
    ema_time: datetime | None
    above_since: datetime | None
    below_since: datetime | None
    started: bool
    ended: bool
    sunset_check: CheckResult
    cloud_check: CheckResult
    available: bool
    blocker: BoostBlocker
    start_delay_remaining: timedelta | None


def _is_fault(text: str) -> bool:
    upper = text.upper()
    return any(keyword in upper for keyword in VALVE_FAULT_KEYWORDS)


def _read_pdc(
    state: EngineState, memory: EngineMemory, anomalies: list[Anomaly]
) -> bool:
    """Return the heat pump state; use the last known one if unavailable."""
    if state.pdc_on is None:
        anomalies.append(Anomaly(AnomalyType.VALVE_ACTUATOR_UNAVAILABLE))
        return bool(memory.pdc_on)
    return state.pdc_on


def _validate_zones(
    state: EngineState, params: EngineParams, anomalies: list[Anomaly]
) -> dict[str, _Zone]:
    """Validate the zones (REQUIREMENTS 4.1) and return the usable ones."""
    valid: dict[str, _Zone] = {}
    for zone_id, zone_params in params.zones.items():
        reading = state.zones.get(zone_id, ZoneState())
        if reading.status_text and _is_fault(reading.status_text):
            anomalies.append(
                Anomaly(AnomalyType.VALVE_FAULT, zone_id, reading.status_text)
            )
        if reading.temperature is not None:
            if reading.temperature < zone_params.tmin:
                anomalies.append(
                    Anomaly(
                        AnomalyType.LOW_TEMPERATURE, zone_id, f"{reading.temperature}"
                    )
                )
            if reading.temperature >= zone_params.tmax:
                anomalies.append(
                    Anomaly(AnomalyType.TMAX_REACHED, zone_id, f"{reading.temperature}")
                )
        if (
            reading.temperature is None
            or reading.setpoint is None
            or reading.request is None
            or reading.output_on is None
        ):
            missing = [
                name
                for name, value in (
                    ("temperature", reading.temperature),
                    ("setpoint", reading.setpoint),
                    ("request", reading.request),
                    ("output", reading.output_on),
                )
                if value is None
            ]
            anomalies.append(
                Anomaly(AnomalyType.ZONE_UNAVAILABLE, zone_id, ", ".join(missing))
            )
            continue
        valid[zone_id] = _Zone(
            zone_params,
            reading.temperature,
            reading.setpoint,
            reading.request,
            reading.output_on,
        )
    if params.zones and not valid:
        anomalies.append(Anomaly(AnomalyType.ALL_ZONES_UNAVAILABLE))
    return valid


def _read_attic(state: EngineState, anomalies: list[Anomaly]) -> bool:
    """Return the attic request; False if not configured or unavailable."""
    if state.attic is None:
        return False
    if state.attic.request is None:
        anomalies.append(Anomaly(AnomalyType.ATTIC_UNAVAILABLE))
        return False
    return state.attic.request


def attic_extension(
    state: EngineState, params: EngineParams, memory: EngineMemory
) -> None:
    """Extension point for the attic specific logic (REQUIREMENTS 4.7).

    The attic request already counts for the heat pump run, the minimum run
    time and the system state. Its specific logic will be defined later: when
    it is, compute it here and return its results to :func:`decide`.
    The attic stays excluded from forcing, aggregation and boost.
    Intentionally does nothing for now.
    """


def _min_run_cause(
    state: EngineState,
    params: EngineParams,
    memory: EngineMemory,
    zones: Mapping[str, _Zone],
) -> MinRunCause:
    """Explain why the heat pump stopped before the minimum run time."""
    if not state.control_active:
        return MinRunCause.CONTROL_INACTIVE
    run = memory.run_zones
    if not run and memory.attic_in_run:
        return MinRunCause.ATTIC_ONLY
    unavailable = {zone_id for zone_id in params.zones if zone_id not in zones}
    if (run & unavailable) or (not run and unavailable):
        return MinRunCause.ZONES_UNAVAILABLE
    if run and all(zones[zone_id].at_tmax for zone_id in run if zone_id in zones):
        return MinRunCause.ZONES_AT_TMAX
    return MinRunCause.UNKNOWN


def _track_run(
    state: EngineState,
    params: EngineParams,
    memory: EngineMemory,
    pdc_on: bool,
    zones: Mapping[str, _Zone],
    attic_request: bool,
    anomalies: list[Anomaly],
    events: list[EngineEvent],
) -> _Run:
    """Track heat pump start/stop and the minimum run (REQUIREMENTS 4.2)."""
    now = state.now
    starts_today = memory.starts_today if memory.starts_date == state.today else 0
    started = memory.pdc_started
    run_zones = memory.run_zones
    attic_in_run = memory.attic_in_run
    aggregation_active = memory.aggregation_active
    aggregation_zones = memory.aggregation_zones

    if state.pdc_on is None:
        # Valve actuator unavailable: hold the run tracking as it is (10.9)
        pass
    elif pdc_on and memory.pdc_on is False:
        started = now
        starts_today += 1
        run_zones = frozenset()
        attic_in_run = False
        aggregation_active = False
        aggregation_zones = frozenset()
        events.append(EngineEvent(EventType.PDC_STARTED))
    elif not pdc_on:
        if memory.pdc_on is True:
            if started is not None and now - started < params.min_run:
                cause = _min_run_cause(state, params, memory, zones)
                anomalies.append(
                    Anomaly(AnomalyType.MIN_RUN_NOT_RESPECTED, None, cause.value)
                )
            events.append(EngineEvent(EventType.PDC_STOPPED))
        started = None
        run_zones = frozenset()
        attic_in_run = False
        aggregation_active = False
        aggregation_zones = frozenset()

    if pdc_on:
        # active = R_z or F_z (actual output state, REQUIREMENTS 3)
        run_zones = run_zones | {
            zone_id for zone_id, zone in zones.items() if zone.request or zone.output_on
        }
        attic_in_run = attic_in_run or attic_request

    min_run_active = pdc_on and started is not None and now - started < params.min_run
    remaining = (
        params.min_run - (now - started)
        if min_run_active and started is not None
        else timedelta(0)
    )
    return _Run(
        started=started,
        starts_today=starts_today,
        run_zones=run_zones,
        attic_in_run=attic_in_run,
        aggregation_active=aggregation_active,
        aggregation_zones=aggregation_zones,
        min_run_active=min_run_active,
        min_run_remaining=remaining,
    )


def _update_boost(
    state: EngineState,
    params: EngineParams,
    memory: EngineMemory,
    pdc_on: bool,
    anomalies: list[Anomaly],
) -> _Boost:
    """Update the surplus filter and the boost state (REQUIREMENTS 4.5)."""
    if not params.boost_enabled:
        return _Boost(
            active=False,
            surplus_kw=None,
            ema_kw=None,
            ema_time=None,
            above_since=None,
            below_since=None,
            started=False,
            ended=False,
            sunset_check=CheckResult.DISABLED,
            cloud_check=CheckResult.DISABLED,
            available=False,
            blocker=BoostBlocker.NONE,
            start_delay_remaining=None,
        )

    now = state.now
    surplus: float | None = None
    # Never negative (10.32): a value stored before 0.1.3 may still be
    ema = max(0.0, memory.ema_kw) if memory.ema_kw is not None else None
    ema_time = memory.ema_time
    if state.grid_kw is None:
        anomalies.append(Anomaly(AnomalyType.GRID_UNAVAILABLE))
    else:
        # Saturated at 0 before the filter (10.32): importing from the grid
        # means no surplus, not a negative one
        surplus = max(
            0.0, -state.grid_kw + (params.heat_pump_power_kw if pdc_on else 0.0)
        )
        if ema is None or ema_time is None:
            ema = surplus
            ema_time = now
        else:
            elapsed = (now - ema_time).total_seconds()
            if elapsed > 0:
                tau = params.filter_tau.total_seconds()
                alpha = 1.0 - math.exp(-elapsed / tau)
                ema += alpha * (surplus - ema)
                ema_time = now

    active = memory.boost_active
    above_since = memory.above_since
    below_since = memory.below_since
    started = ended = False
    # Evaluated at every cycle (for the "boost available" diagnostic, 10.13);
    # they block the start only with the heat pump off (4.5).
    sunset_check = _sunset_check(state, params)
    cloud_check = _cloud_check(state, params)
    checks_failed = not pdc_on and CheckResult.FAILED in (sunset_check, cloud_check)
    available = True
    blocker = BoostBlocker.NONE
    delay_remaining: timedelta | None = None

    if not active:
        below_since = None
        above = (
            surplus is not None and ema is not None and ema >= params.boost_threshold_kw
        )
        above_since = (above_since or now) if above else None
        if surplus is None:
            blocker = BoostBlocker.GRID_UNAVAILABLE
        elif not above:
            blocker = BoostBlocker.LOW_SURPLUS
        elif not pdc_on and sunset_check is CheckResult.FAILED:
            blocker = BoostBlocker.SUNSET
        elif not pdc_on and cloud_check is CheckResult.FAILED:
            blocker = BoostBlocker.CLOUDS
        available = blocker is BoostBlocker.NONE
        if above_since is not None:
            delay_remaining = max(
                params.boost_start_delay - (now - above_since), timedelta(0)
            )
            if delay_remaining == timedelta(0) and not checks_failed:
                active = started = True
                above_since = None
                delay_remaining = None
    else:
        above_since = None
        # A missing grid reading counts as "below": a short gap does not stop
        # the boost, a gap longer than the stop delay does.
        below = (
            surplus is None
            or ema is None
            or ema < params.boost_threshold_kw - params.boost_hysteresis_kw
        )
        below_since = (below_since or now) if below else None
        if below_since is not None and now - below_since >= params.boost_stop_delay:
            active = False
            ended = True
            below_since = None
            # Just ended: available again only from the next cycle, when the
            # start rule is evaluated again
            available = False
            blocker = (
                BoostBlocker.GRID_UNAVAILABLE
                if surplus is None
                else BoostBlocker.LOW_SURPLUS
            )

    return _Boost(
        active=active,
        surplus_kw=surplus,
        ema_kw=ema,
        ema_time=ema_time,
        above_since=above_since,
        below_since=below_since,
        started=started,
        ended=ended,
        sunset_check=sunset_check,
        cloud_check=cloud_check,
        available=available,
        blocker=blocker,
        start_delay_remaining=delay_remaining,
    )


def _sunset_check(state: EngineState, params: EngineParams) -> CheckResult:
    if not params.use_sunset:
        return CheckResult.DISABLED
    if state.time_to_sunset is None:
        return CheckResult.NO_DATA
    if state.time_to_sunset >= params.min_run:
        return CheckResult.PASSED
    return CheckResult.FAILED


def _cloud_check(state: EngineState, params: EngineParams) -> CheckResult:
    if not params.use_weather:
        return CheckResult.DISABLED
    if state.cloud_coverage is None:
        return CheckResult.NO_DATA
    if state.cloud_coverage <= params.cloud_threshold:
        return CheckResult.PASSED
    return CheckResult.FAILED


def _boost_forcing(
    active: bool,
    zones: Mapping[str, _Zone],
    memory: EngineMemory,
) -> tuple[set[str], frozenset[str]]:
    """Return boost-forced zones and the updated "exited" set (REQ. 4.5)."""
    if not active:
        return set(), frozenset()
    # Unavailable zones keep their hysteresis state
    exited = {zone_id for zone_id in memory.boost_exited if zone_id not in zones}
    forced: set[str] = set()
    for zone_id, zone in zones.items():
        tboost = zone.params.tboost
        if zone.temperature >= tboost:
            exited.add(zone_id)
        elif zone_id in memory.boost_exited:
            if zone.temperature < tboost - zone.params.delta:
                forced.add(zone_id)
            else:
                exited.add(zone_id)
        else:
            forced.add(zone_id)
    return forced, frozenset(exited)


def _aggregation(
    params: EngineParams,
    pdc_on: bool,
    run: _Run,
    zones: Mapping[str, _Zone],
    blocked: set[str],
    min_run_forced: set[str],
) -> tuple[bool, set[str]]:
    """Return aggregation state and aggregated zones (REQUIREMENTS 4.3)."""
    if not pdc_on:
        return False, set()
    engaged = any(
        zone.request and zone.temperature >= zone.setpoint - params.engage_threshold
        for zone in zones.values()
    )
    active = run.aggregation_active or engaged or bool(min_run_forced)
    if not active:
        return False, set()
    aggregated: set[str] = set()
    for zone_id, zone in zones.items():
        if zone.request or zone_id in blocked:
            continue
        if zone_id in run.aggregation_zones:
            released = (
                zone.temperature >= zone.setpoint + params.release_threshold
                and not run.min_run_active
            )
            if not released:
                aggregated.add(zone_id)
        elif zone.temperature < zone.setpoint:
            aggregated.add(zone_id)
    return True, aggregated


def _priority(zone: _Zone, reasons: set[ForceReason]) -> float:
    """Ordering distance: max of setpoint distance and boost distance."""
    distance = zone.setpoint - zone.temperature
    if ForceReason.BOOST in reasons:
        distance = max(distance, zone.params.tboost - zone.temperature)
    return distance


def _system_state(
    anomalies: list[Anomaly],
    boost_active: bool,
    reasons: Mapping[str, set[ForceReason]],
    pdc_on: bool,
) -> SystemState:
    """Return the system state by priority (REQUIREMENTS 4.8)."""
    if any(anomaly.blocking for anomaly in anomalies):
        return SystemState.ERROR
    if boost_active:
        return SystemState.BOOST
    all_reasons = set().union(*reasons.values()) if reasons else set()
    if ForceReason.MIN_RUN in all_reasons:
        return SystemState.MIN_RUN
    if ForceReason.AGGREGATION in all_reasons:
        return SystemState.AGGREGATION
    if pdc_on:
        return SystemState.DEMAND
    return SystemState.OFF


_REASON_ORDER: tuple[ForceReason, ...] = (
    ForceReason.AGGREGATION,
    ForceReason.MIN_RUN,
    ForceReason.BOOST,
)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def decide(state: EngineState, params: EngineParams, memory: EngineMemory) -> Decisions:
    """Run one control cycle (REQUIREMENTS 4.1-4.8) and return the decisions.

    Commands are computed even when "Control active" is off: the controller
    then only logs them ("would have done").
    """
    anomalies: list[Anomaly] = []
    events: list[EngineEvent] = []

    # 4.1 Reading and validation
    pdc_on = _read_pdc(state, memory, anomalies)
    zones = _validate_zones(state, params, anomalies)
    attic_request = _read_attic(state, anomalies)

    # 4.2 Heat pump run tracking
    run = _track_run(
        state, params, memory, pdc_on, zones, attic_request, anomalies, events
    )

    # 4.7 Attic: extension point (no specific logic yet)
    attic_extension(state, params, memory)

    # 4.5 Boost
    boost = _update_boost(state, params, memory, pdc_on, anomalies)
    boost_forced, boost_exited = _boost_forcing(boost.active, zones, memory)

    # Tmax blocks every reason (4.6)
    blocked = {zone_id for zone_id, zone in zones.items() if zone.at_tmax}

    # 4.4 Minimum run: zones active in the run, once they stop calling (10.8)
    min_run_forced = (
        {
            zone_id
            for zone_id in run.run_zones
            if zone_id in zones
            and not zones[zone_id].request
            and zone_id not in blocked
        }
        if run.min_run_active
        else set()
    )

    # 4.3 Aggregation
    aggregation_active, aggregated = _aggregation(
        params, pdc_on, run, zones, blocked, min_run_forced
    )

    # 4.6 Composition
    reasons: dict[str, set[ForceReason]] = {zone_id: set() for zone_id in zones}
    for zone_id in aggregated:
        reasons[zone_id].add(ForceReason.AGGREGATION)
    for zone_id in min_run_forced:
        reasons[zone_id].add(ForceReason.MIN_RUN)
    for zone_id in boost_forced - blocked:
        reasons[zone_id].add(ForceReason.BOOST)
    forced = {zone_id for zone_id, zone_reasons in reasons.items() if zone_reasons}
    boost_zones = frozenset(boost_forced - blocked)

    turn_on = sorted(
        forced,
        key=lambda zone_id: (-_priority(zones[zone_id], reasons[zone_id]), zone_id),
    )
    turn_off = [
        zone_id
        for zone_id in params.zones
        if zone_id not in forced
        and (
            zone_id in memory.forced
            or state.zones.get(zone_id, ZoneState()).output_on is True
        )
    ]
    commands = tuple(
        [Command(CommandAction.TURN_ON, zone_id) for zone_id in turn_on]
        + [Command(CommandAction.TURN_OFF, zone_id) for zone_id in turn_off]
    )

    # Events (boost)
    if boost.started:
        events.append(
            EngineEvent(
                EventType.BOOST_STARTED,
                tuple(z for z in turn_on if z in boost_zones),
            )
        )
    if boost.ended:
        events.append(
            EngineEvent(EventType.BOOST_ENDED, tuple(sorted(memory.boost_zones)))
        )

    # Per-zone results
    zone_decisions: dict[str, ZoneDecision] = {}
    for zone_id in params.zones:
        reading = state.zones.get(zone_id, ZoneState())
        distance = (
            reading.setpoint - reading.temperature
            if reading.setpoint is not None and reading.temperature is not None
            else None
        )
        zone_reasons = reasons.get(zone_id, set())
        zone_decisions[zone_id] = ZoneDecision(
            forced=bool(zone_reasons),
            reasons=tuple(r for r in _REASON_ORDER if r in zone_reasons),
            distance=distance,
            excluded=zone_id not in zones,
            blocked_by_tmax=zone_id in blocked,
        )

    new_memory = EngineMemory(
        pdc_on=state.pdc_on if state.pdc_on is not None else memory.pdc_on,
        pdc_started=run.started,
        starts_today=run.starts_today,
        starts_date=state.today,
        run_zones=run.run_zones,
        attic_in_run=run.attic_in_run,
        aggregation_active=aggregation_active,
        aggregation_zones=frozenset(aggregated),
        forced=frozenset(forced),
        boost_active=boost.active,
        boost_zones=boost_zones,
        boost_exited=boost_exited,
        ema_kw=boost.ema_kw,
        ema_time=boost.ema_time,
        above_since=boost.above_since,
        below_since=boost.below_since,
    )

    return Decisions(
        zones=zone_decisions,
        commands=commands,
        anomalies=tuple(anomalies),
        events=tuple(events),
        system_state=_system_state(anomalies, boost.active, reasons, pdc_on),
        pdc_on=pdc_on,
        min_run_active=run.min_run_active,
        min_run_remaining=run.min_run_remaining,
        aggregation_active=aggregation_active,
        starts_today=run.starts_today,
        boost=BoostInfo(
            enabled=params.boost_enabled,
            active=boost.active,
            surplus_kw=boost.surplus_kw,
            ema_kw=boost.ema_kw,
            zones=tuple(z for z in turn_on if z in boost_zones),
            sunset_check=boost.sunset_check,
            cloud_check=boost.cloud_check,
            available=boost.available,
            blocker=boost.blocker,
            start_delay_remaining=boost.start_delay_remaining,
        ),
        memory=new_memory,
    )

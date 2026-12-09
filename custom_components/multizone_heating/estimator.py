"""Pure estimator of the thermal behaviour (REQUIREMENTS section 5, phase 6).

This module must not import Home Assistant. The controller feeds one
:class:`Sample` per cycle and per *subject* (a controllable zone, or one
thermostat of the attic) to :meth:`Estimator.update`, which returns the values
recorded in that cycle, the events to log and the "forced zone not heating"
anomalies (REQUIREMENTS 7).

Measurement of a heating run (one per valve opening):

* **t0**: first cycle with the valve open and the heat pump on; ``T0`` is the
  filtered temperature at t0. The filter is a moving median of the last 5
  readings (cycles without a temperature are not added to it).
* **rise**: the filtered temperature stays ``>= T0 + step`` for 3 consecutive
  cycles. The step is always 0.1 °C, the real sensor resolution (10.14).
* **dead time** = time of the first of the 3 cycles - t0, recorded as soon as
  the rise is confirmed.
* **slope** (°C/h): linear regression of the filtered temperature from the
  rise until the valve closes or the heat pump stops; discarded with less
  than 15 minutes of data.
* a run whose temperature becomes unavailable is discarded; a run already in
  progress at the first sample (restart) is not measured (10.15).

Thermostat hysteresis (zones only): on an edge of ``R_z`` the raw
``T_z - SP_z`` is recorded as the on (off -> on) or off (on -> off) threshold.
Edges from or to "unavailable" and edges in a cycle where the setpoint
changed are ignored (10.16).

Only daily aggregates (sum, count) for the last 7 days are kept; the exposed
value is the mean of the daily means of today and the 6 previous days, days
without data skipped (10.17).

Diagnostics (10.34): for every quantity the last recorded value and its time
(:class:`Measurement`), for every subject the outcome of the last heating run
(:class:`Outcome`) and the state of the current one (:class:`SubjectStatus`).
The last values and outcomes are persisted with the aggregates, kept until the
subject is removed (not pruned after 7 days).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
import statistics
from typing import Any

from .const import (
    DEFAULT_NO_HEAT_TIMEOUT_MINUTES,
    DEFAULT_TEMPERATURE_STEP,
    ESTIMATOR_HISTORY_DAYS,
    ESTIMATOR_MEDIAN_WINDOW,
    ESTIMATOR_MIN_SLOPE_MINUTES,
    ESTIMATOR_RISE_CONFIRM_CYCLES,
)
from .engine import Anomaly, AnomalyType

# Tolerance for float comparisons of temperatures (readings have 0.1 °C steps)
_EPSILON = 1e-6

# Keys of a stored subject that are not quantities (10.34)
KEY_LAST = "last"
KEY_OUTCOME = "outcome"


class Quantity(StrEnum):
    """Estimated quantities (values are stable: storage and entity keys)."""

    DEAD_TIME = "dead_time"  # min
    HEATING_RATE = "heating_rate"  # °C/h
    ON_THRESHOLD = "on_threshold"  # °C, T - SP when R turns on
    OFF_THRESHOLD = "off_threshold"  # °C, T - SP when R turns off


class EstimatorEventType(StrEnum):
    """Events of a cycle, for the log."""

    RUN_STARTED = "run_started"
    RUN_SKIPPED = "run_skipped"  # already in progress at the first sample
    RUN_DISCARDED = "run_discarded"  # temperature or inputs unavailable
    RUN_ENDED_NO_RISE = "run_ended_no_rise"
    SLOPE_TOO_SHORT = "slope_too_short"
    EDGE_IGNORED = "edge_ignored"  # setpoint changed in the same cycle
    RECORDED = "recorded"


class RunState(StrEnum):
    """State of the heating run measurement of a subject (10.34)."""

    IDLE = "idle"  # not heating (or inputs unavailable)
    WAITING_RISE = "waiting_rise"  # run started, rise not confirmed yet
    MEASURING_SLOPE = "measuring_slope"  # dead time recorded, slope running
    NOT_MEASURED = "not_measured"  # heating, but this run is not measured


class RunOutcome(StrEnum):
    """How the last heating run ended (values are stable: storage keys)."""

    RECORDED = "recorded"  # dead time and heating rate recorded
    SLOPE_TOO_SHORT = "slope_too_short"  # dead time only
    NO_RISE = "run_ended_no_rise"
    DISCARDED_TEMPERATURE = "discarded_temperature"  # temperature unavailable
    DISCARDED_INPUTS = "discarded_inputs"  # valve or heat pump unavailable
    SKIPPED = "run_skipped"  # already in progress at the first sample


@dataclass(frozen=True, slots=True)
class Measurement:
    """Last recorded value of a quantity."""

    value: float
    time: datetime


@dataclass(frozen=True, slots=True)
class Outcome:
    """Outcome of the last heating run of a subject."""

    type: RunOutcome
    time: datetime
    minutes: float | None = None  # from t0 to the outcome; None if skipped


@dataclass(frozen=True, slots=True)
class SubjectStatus:
    """Estimator state of a subject (diagnostic entity, 10.34)."""

    state: RunState = RunState.IDLE
    run_start: datetime | None = None  # t0 of the run being measured
    last_outcome: Outcome | None = None


@dataclass(frozen=True, slots=True)
class Sample:
    """Readings of one subject in one cycle. ``None`` = unavailable."""

    now: datetime
    today: date  # local date: daily aggregates
    temperature: float | None
    valve_open: bool | None  # V_z; for the attic its demand limit switch
    pdc_on: bool | None
    setpoint: float | None = None
    request: bool | None = None  # R_z; None for the attic (no hysteresis)
    forced: bool = False  # F_z in this cycle (anomaly "not heating")


@dataclass(frozen=True, slots=True)
class EstimatorEvent:
    """Something that happened to a subject in a cycle."""

    subject: str
    type: EstimatorEventType
    quantity: Quantity | None = None
    value: float | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class Estimate:
    """Exposed value of a quantity (mean of the daily means)."""

    value: float
    days: int  # days with data among the last 7
    samples: int  # measurements among the last 7 days


@dataclass(frozen=True, slots=True)
class EstimatorResult:
    """Result of :meth:`Estimator.update`."""

    events: tuple[EstimatorEvent, ...] = ()
    anomalies: tuple[Anomaly, ...] = ()

    @property
    def recorded(self) -> tuple[EstimatorEvent, ...]:
        """Return the events of newly recorded values."""
        return tuple(e for e in self.events if e.type is EstimatorEventType.RECORDED)


@dataclass(slots=True)
class _Run:
    """A heating run being measured."""

    t0: datetime
    t0_temperature: float
    rise_count: int = 0
    rise_start: datetime | None = None
    rise_confirmed: bool = False
    points: list[tuple[datetime, float]] = field(default_factory=list)


@dataclass(slots=True)
class _Tracker:
    """Runtime state of a subject (never persisted)."""

    window: deque[float] = field(
        default_factory=lambda: deque(maxlen=ESTIMATOR_MEDIAN_WINDOW)
    )
    seen: bool = False
    heating: bool | None = None  # valve open and heat pump on, last cycle
    # A run starts only on a clean "not heating -> heating" transition
    armed: bool = False
    run: _Run | None = None
    request: bool | None = None
    setpoint: float | None = None


def linear_slope(points: Iterable[tuple[datetime, float]]) -> float | None:
    """Return the least-squares slope in units per hour, None if undefined."""
    data = list(points)
    if len(data) < 2:
        return None
    origin = data[0][0]
    xs = [(t - origin).total_seconds() / 3600 for t, _ in data]
    ys = [y for _, y in data]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / sxx


def _minutes(value: timedelta) -> float:
    return value.total_seconds() / 60


class Estimator:
    """Estimator of dead time, heating rate and thermostat thresholds.

    The daily aggregates, the last recorded values and the last run outcomes
    are the persisted data (:meth:`as_dict`); the runs being measured are lost
    on restart (10.15).
    """

    def __init__(
        self,
        aggregates: Mapping[str, Mapping[Quantity, Mapping[date, tuple[float, int]]]]
        | None = None,
        step: float = DEFAULT_TEMPERATURE_STEP,
        *,
        last: Mapping[str, Mapping[Quantity, Measurement]] | None = None,
        outcomes: Mapping[str, Outcome] | None = None,
    ) -> None:
        """Initialize the estimator with the stored data."""
        self.step = step
        self._aggregates: dict[str, dict[Quantity, dict[date, list[float]]]] = {
            subject: {
                quantity: {day: [float(s), int(c)] for day, (s, c) in days.items()}
                for quantity, days in quantities.items()
            }
            for subject, quantities in (aggregates or {}).items()
        }
        self._last: dict[str, dict[Quantity, Measurement]] = {
            subject: dict(values) for subject, values in (last or {}).items()
        }
        self._outcomes: dict[str, Outcome] = dict(outcomes or {})
        self._trackers: dict[str, _Tracker] = {}

    # -- Persistence ---------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Return the persisted data as JSON-serialisable data.

        Layout::

            {subject: {
                "<quantity>": {"YYYY-MM-DD": [sum, count]},
                "last": {"<quantity>": [value, "ISO datetime"]},
                "outcome": {"type": str, "time": "ISO datetime",
                            "minutes": float | None},
            }}

        ``last`` and ``outcome`` are not quantities: versions before 0.1.3
        ignore them when loading.
        """
        result: dict[str, Any] = {}
        subjects = set(self._aggregates) | set(self._last) | set(self._outcomes)
        for subject in sorted(subjects):
            data: dict[str, Any] = {
                quantity.value: {
                    day.isoformat(): [round(total, 6), count]
                    for day, (total, count) in sorted(days.items())
                }
                for quantity, days in self._aggregates.get(subject, {}).items()
                if days
            }
            if last := self._last.get(subject):
                data[KEY_LAST] = {
                    quantity.value: [round(m.value, 6), m.time.isoformat()]
                    for quantity, m in sorted(last.items())
                }
            if (outcome := self._outcomes.get(subject)) is not None:
                data[KEY_OUTCOME] = {
                    "type": outcome.type.value,
                    "time": outcome.time.isoformat(),
                    "minutes": (
                        round(outcome.minutes, 1)
                        if outcome.minutes is not None
                        else None
                    ),
                }
            if data:
                result[subject] = data
        return result

    @classmethod
    def from_dict(cls, data: object) -> Estimator:
        """Build an estimator from :meth:`as_dict` output, ignoring bad values."""
        aggregates: dict[str, dict[Quantity, dict[date, tuple[float, int]]]] = {}
        last: dict[str, dict[Quantity, Measurement]] = {}
        outcomes: dict[str, Outcome] = {}
        if isinstance(data, Mapping):
            for subject, quantities in data.items():
                if not isinstance(subject, str) or not isinstance(quantities, Mapping):
                    continue
                if (values := _parse_last(quantities.get(KEY_LAST))) is not None:
                    last[subject] = values
                if (outcome := _parse_outcome(quantities.get(KEY_OUTCOME))) is not None:
                    outcomes[subject] = outcome
                for raw_quantity, days in quantities.items():
                    try:
                        quantity = Quantity(raw_quantity)
                    except ValueError:
                        continue
                    if not isinstance(days, Mapping):
                        continue
                    for raw_day, pair in days.items():
                        parsed = _parse_aggregate(raw_day, pair)
                        if parsed is None:
                            continue
                        day, total, count = parsed
                        aggregates.setdefault(subject, {}).setdefault(quantity, {})[
                            day
                        ] = (total, count)
        return cls(aggregates, last=last, outcomes=outcomes)

    def retain(self, subjects: Iterable[str]) -> None:
        """Forget subjects that are no longer configured."""
        keep = set(subjects)
        for stored in (self._aggregates, self._last, self._outcomes, self._trackers):
            for subject in [s for s in stored if s not in keep]:
                del stored[subject]

    # -- Values --------------------------------------------------------------

    def estimate(
        self, subject: str, quantity: Quantity, today: date
    ) -> Estimate | None:
        """Return the mean of the daily means of the last 7 days (10.17)."""
        days = self._aggregates.get(subject, {}).get(quantity, {})
        first = today - timedelta(days=ESTIMATOR_HISTORY_DAYS - 1)
        means: list[float] = []
        samples = 0
        for day, (total, count) in days.items():
            if first <= day <= today and count > 0:
                means.append(total / count)
                samples += int(count)
        if not means:
            return None
        return Estimate(value=sum(means) / len(means), days=len(means), samples=samples)

    def estimates(self, subject: str, today: date) -> dict[Quantity, Estimate]:
        """Return all the available estimates of a subject."""
        return {
            quantity: estimate
            for quantity in Quantity
            if (estimate := self.estimate(subject, quantity, today)) is not None
        }

    def last_measurements(self, subject: str) -> dict[Quantity, Measurement]:
        """Return the last recorded value of each quantity of a subject."""
        return dict(self._last.get(subject, {}))

    def status(self, subject: str) -> SubjectStatus:
        """Return the state of the run measurement and the last outcome."""
        outcome = self._outcomes.get(subject)
        tracker = self._trackers.get(subject)
        if tracker is not None and (run := tracker.run) is not None:
            state = (
                RunState.MEASURING_SLOPE
                if run.rise_confirmed
                else RunState.WAITING_RISE
            )
            return SubjectStatus(state, run.t0, outcome)
        if tracker is not None and tracker.heating is True:
            return SubjectStatus(RunState.NOT_MEASURED, None, outcome)
        return SubjectStatus(RunState.IDLE, None, outcome)

    def no_heat_timeout(self, subject: str, today: date) -> timedelta:
        """Return the "not heating" limit: 2 x estimated dead time, else 60 min."""
        dead_time = self.estimate(subject, Quantity.DEAD_TIME, today)
        if dead_time is None:
            return timedelta(minutes=DEFAULT_NO_HEAT_TIMEOUT_MINUTES)
        return timedelta(minutes=2 * dead_time.value)

    # -- Update --------------------------------------------------------------

    def update(self, samples: Mapping[str, Sample]) -> EstimatorResult:
        """Process one cycle: one sample per subject."""
        events: list[EstimatorEvent] = []
        anomalies: list[Anomaly] = []
        for subject, sample in samples.items():
            tracker = self._trackers.setdefault(subject, _Tracker())
            self._update_subject(subject, sample, tracker, events, anomalies)
        if samples:
            self._prune(next(iter(samples.values())).today)
        return EstimatorResult(events=tuple(events), anomalies=tuple(anomalies))

    def _update_subject(
        self,
        subject: str,
        sample: Sample,
        tracker: _Tracker,
        events: list[EstimatorEvent],
        anomalies: list[Anomaly],
    ) -> None:
        if sample.temperature is not None:
            tracker.window.append(sample.temperature)
        filtered = statistics.median(tracker.window) if tracker.window else None

        self._hysteresis(subject, sample, tracker, events)

        heating: bool | None
        if sample.valve_open is None or sample.pdc_on is None:
            heating = None
        else:
            heating = sample.valve_open and sample.pdc_on

        first = not tracker.seen
        tracker.seen = True
        tracker.heating = heating
        if heating is not True:
            if tracker.run is not None:
                if heating is None:
                    self._discard(
                        subject,
                        sample,
                        tracker,
                        events,
                        RunOutcome.DISCARDED_INPUTS,
                        "inputs unavailable",
                    )
                else:
                    self._end_run(subject, sample, tracker, events)
            # Re-armed only by a known "not heating" (False)
            tracker.armed = heating is False
            return

        # Heating
        if tracker.run is None:
            if not tracker.armed:
                if first:
                    events.append(
                        EstimatorEvent(subject, EstimatorEventType.RUN_SKIPPED)
                    )
                    self._outcomes[subject] = Outcome(RunOutcome.SKIPPED, sample.now)
                return
            tracker.armed = False
            if filtered is None or sample.temperature is None:
                events.append(
                    EstimatorEvent(
                        subject,
                        EstimatorEventType.RUN_DISCARDED,
                        detail="temperature unavailable at t0",
                    )
                )
                self._outcomes[subject] = Outcome(
                    RunOutcome.DISCARDED_TEMPERATURE, sample.now, 0.0
                )
                return
            tracker.run = _Run(t0=sample.now, t0_temperature=filtered)
            events.append(
                EstimatorEvent(
                    subject, EstimatorEventType.RUN_STARTED, value=round(filtered, 3)
                )
            )
            return

        run = tracker.run
        if sample.temperature is None or filtered is None:
            self._discard(
                subject,
                sample,
                tracker,
                events,
                RunOutcome.DISCARDED_TEMPERATURE,
                "temperature unavailable",
            )
            return

        if run.rise_confirmed:
            run.points.append((sample.now, filtered))
        elif filtered >= run.t0_temperature + self.step - _EPSILON:
            if run.rise_start is None:
                run.rise_start = sample.now
            run.rise_count += 1
            run.points.append((sample.now, filtered))
            if run.rise_count >= ESTIMATOR_RISE_CONFIRM_CYCLES:
                run.rise_confirmed = True
                dead_time = _minutes(run.rise_start - run.t0)
                self._record(subject, Quantity.DEAD_TIME, dead_time, sample)
                events.append(
                    EstimatorEvent(
                        subject,
                        EstimatorEventType.RECORDED,
                        Quantity.DEAD_TIME,
                        round(dead_time, 2),
                    )
                )
        else:
            run.rise_count = 0
            run.rise_start = None
            run.points.clear()

        if sample.forced and not run.rise_confirmed:
            limit = self.no_heat_timeout(subject, sample.today)
            elapsed = sample.now - run.t0
            if elapsed > limit:
                anomalies.append(
                    Anomaly(
                        AnomalyType.ZONE_NOT_HEATING,
                        subject,
                        f"no rise after {_minutes(elapsed):.0f} min "
                        f"(limit {_minutes(limit):.0f} min)",
                    )
                )

    def _hysteresis(
        self,
        subject: str,
        sample: Sample,
        tracker: _Tracker,
        events: list[EstimatorEvent],
    ) -> None:
        """Record T - SP on the edges of R (10.16)."""
        previous, previous_sp = tracker.request, tracker.setpoint
        tracker.request, tracker.setpoint = sample.request, sample.setpoint
        if (
            previous is None
            or sample.request is None
            or previous == sample.request
            or sample.temperature is None
            or sample.setpoint is None
        ):
            return
        if previous_sp is None or abs(previous_sp - sample.setpoint) > _EPSILON:
            events.append(
                EstimatorEvent(
                    subject,
                    EstimatorEventType.EDGE_IGNORED,
                    detail=f"setpoint changed {previous_sp} -> {sample.setpoint}",
                )
            )
            return
        quantity = Quantity.ON_THRESHOLD if sample.request else Quantity.OFF_THRESHOLD
        value = round(sample.temperature - sample.setpoint, 3)
        self._record(subject, quantity, value, sample)
        events.append(
            EstimatorEvent(subject, EstimatorEventType.RECORDED, quantity, value)
        )

    def _end_run(
        self,
        subject: str,
        sample: Sample,
        tracker: _Tracker,
        events: list[EstimatorEvent],
    ) -> None:
        """Valve closed or heat pump stopped: compute the slope."""
        run = tracker.run
        tracker.run = None
        if run is None:
            return
        run_minutes = _minutes(sample.now - run.t0)
        if not run.rise_confirmed:
            events.append(
                EstimatorEvent(
                    subject,
                    EstimatorEventType.RUN_ENDED_NO_RISE,
                    detail=f"after {run_minutes:.0f} min",
                )
            )
            self._outcomes[subject] = Outcome(
                RunOutcome.NO_RISE, sample.now, run_minutes
            )
            return
        duration = run.points[-1][0] - run.points[0][0]
        slope = linear_slope(run.points)
        if duration < timedelta(minutes=ESTIMATOR_MIN_SLOPE_MINUTES) or slope is None:
            events.append(
                EstimatorEvent(
                    subject,
                    EstimatorEventType.SLOPE_TOO_SHORT,
                    detail=f"{_minutes(duration):.0f} min of data",
                )
            )
            self._outcomes[subject] = Outcome(
                RunOutcome.SLOPE_TOO_SHORT, sample.now, run_minutes
            )
            return
        self._record(subject, Quantity.HEATING_RATE, slope, sample)
        events.append(
            EstimatorEvent(
                subject,
                EstimatorEventType.RECORDED,
                Quantity.HEATING_RATE,
                round(slope, 3),
            )
        )
        self._outcomes[subject] = Outcome(RunOutcome.RECORDED, sample.now, run_minutes)

    def _discard(
        self,
        subject: str,
        sample: Sample,
        tracker: _Tracker,
        events: list[EstimatorEvent],
        outcome: RunOutcome,
        reason: str,
    ) -> None:
        run = tracker.run
        tracker.run = None
        tracker.armed = False
        events.append(
            EstimatorEvent(subject, EstimatorEventType.RUN_DISCARDED, detail=reason)
        )
        minutes = _minutes(sample.now - run.t0) if run is not None else None
        self._outcomes[subject] = Outcome(outcome, sample.now, minutes)

    # -- Aggregates ----------------------------------------------------------

    def _record(
        self, subject: str, quantity: Quantity, value: float, sample: Sample
    ) -> None:
        """Add a value to the daily aggregate and remember it as the last one."""
        days = self._aggregates.setdefault(subject, {}).setdefault(quantity, {})
        total, count = days.get(sample.today, [0.0, 0])
        days[sample.today] = [total + value, int(count) + 1]
        self._last.setdefault(subject, {})[quantity] = Measurement(value, sample.now)

    def _prune(self, today: date) -> None:
        """Drop the days older than the last 7."""
        first = today - timedelta(days=ESTIMATOR_HISTORY_DAYS - 1)
        for quantities in self._aggregates.values():
            for days in quantities.values():
                for day in [d for d in days if d < first]:
                    del days[day]


def _parse_aggregate(raw_day: object, pair: object) -> tuple[date, float, int] | None:
    """Parse one ``"YYYY-MM-DD": [sum, count]`` item; None if invalid."""
    if not isinstance(raw_day, str):
        return None
    try:
        day = date.fromisoformat(raw_day)
    except ValueError:
        return None
    if not isinstance(pair, list | tuple) or len(pair) != 2:
        return None
    total, count = pair
    if isinstance(total, bool) or not isinstance(total, int | float):
        return None
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        return None
    return day, float(total), count


def _parse_time(raw: object) -> datetime | None:
    """Parse an ISO datetime with a time zone; None if invalid."""
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return value if value.tzinfo is not None else None


def _parse_number(raw: object) -> float | None:
    """Return a JSON number as float; None for anything else (bool included)."""
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    return float(raw)


def _parse_last(data: object) -> dict[Quantity, Measurement] | None:
    """Parse ``{"<quantity>": [value, "ISO datetime"]}``; None if empty."""
    if not isinstance(data, Mapping):
        return None
    values: dict[Quantity, Measurement] = {}
    for raw_quantity, pair in data.items():
        try:
            quantity = Quantity(raw_quantity)
        except ValueError:
            continue
        if not isinstance(pair, list | tuple) or len(pair) != 2:
            continue
        value, time = _parse_number(pair[0]), _parse_time(pair[1])
        if value is not None and time is not None:
            values[quantity] = Measurement(value, time)
    return values or None


def _parse_outcome(data: object) -> Outcome | None:
    """Parse ``{"type": str, "time": "ISO datetime", "minutes": float | None}``."""
    if not isinstance(data, Mapping):
        return None
    try:
        outcome = RunOutcome(data.get("type"))
    except ValueError:
        return None
    if (time := _parse_time(data.get("time"))) is None:
        return None
    return Outcome(outcome, time, _parse_number(data.get("minutes")))

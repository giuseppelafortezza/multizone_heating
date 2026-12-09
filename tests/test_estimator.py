"""Unit tests for the pure estimator (REQUIREMENTS section 5)."""

import ast
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.multizone_heating import estimator
from custom_components.multizone_heating.engine import AnomalyType
from custom_components.multizone_heating.estimator import (
    Estimator,
    EstimatorEventType,
    EstimatorResult,
    Measurement,
    Outcome,
    Quantity,
    RunOutcome,
    RunState,
    Sample,
    SubjectStatus,
    linear_slope,
)

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
TODAY = date(2026, 12, 7)
MIN = timedelta(minutes=1)
Z = "zone"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations():
    """Override the conftest fixture: estimator tests do not need HA."""
    return


def sample(i: int, t: float | None, heating: bool | None = True, **kw) -> Sample:
    """Sample of cycle ``i`` (one per minute)."""
    kw.setdefault("today", TODAY)
    return Sample(
        now=NOW + i * MIN,
        temperature=t,
        valve_open=heating,
        pdc_on=True if heating is not None else None,
        **kw,
    )


def feed(est: Estimator, samples: list[Sample], subject: str = Z) -> EstimatorResult:
    """Feed the samples; return the merged result of all cycles."""
    events, anomalies = [], []
    for item in samples:
        result = est.update({subject: item})
        events.extend(result.events)
        anomalies = list(result.anomalies)  # anomalies of the last cycle
    return EstimatorResult(events=tuple(events), anomalies=tuple(anomalies))


def recorded(result: EstimatorResult, quantity: Quantity) -> list[float]:
    return [e.value for e in result.recorded if e.quantity is quantity]


def types(result: EstimatorResult) -> list[EstimatorEventType]:
    return [e.type for e in result.events]


def rising_run(rise_at: int = 11, end: int = 34) -> list[Sample]:
    """Off at cycle 0, heating from 1; flat 20.0, at rise_at 20.2 then +0.01/min."""
    samples = [sample(0, 20.0, heating=False)]
    for i in range(1, end):
        t = 20.0 if i < rise_at else round(20.2 + 0.01 * (i - rise_at), 3)
        samples.append(sample(i, t))
    samples.append(sample(end, 20.5, heating=False))
    return samples


# ---------------------------------------------------------------------------
# Purity
# ---------------------------------------------------------------------------


def test_estimator_does_not_import_homeassistant() -> None:
    """estimator.py imports only the standard library, const and engine (rule)."""
    tree = ast.parse(Path(estimator.__file__).read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
    assert not any(m.startswith("homeassistant") for m in modules)
    assert {m for m in modules if m.startswith(".")} == {".const", ".engine"}


def test_linear_slope() -> None:
    points = [(NOW + i * MIN, 20.0 + 0.01 * i) for i in range(10)]
    assert linear_slope(points) == pytest.approx(0.6)
    assert linear_slope(points[:1]) is None
    assert linear_slope([(NOW, 20.0), (NOW, 21.0)]) is None


# ---------------------------------------------------------------------------
# Dead time and heating rate
# ---------------------------------------------------------------------------


def test_dead_time_and_slope_on_synthetic_run() -> None:
    """t0 at cycle 1; the median reaches T0 + 0.2 at cycle 13 -> 12 min."""
    est = Estimator()
    result = feed(est, rising_run())

    assert types(result)[0] is EstimatorEventType.RUN_STARTED
    assert recorded(result, Quantity.DEAD_TIME) == [12.0]
    # Filtered series from the rise is exactly linear: 0.01 °C/min
    assert recorded(result, Quantity.HEATING_RATE) == [pytest.approx(0.6)]
    dead_time = est.estimate(Z, Quantity.DEAD_TIME, TODAY)
    assert dead_time is not None
    assert (dead_time.value, dead_time.days, dead_time.samples) == (12.0, 1, 1)
    assert set(est.estimates(Z, TODAY)) == {Quantity.DEAD_TIME, Quantity.HEATING_RATE}


def test_oscillation_of_one_step_does_not_confirm_the_rise() -> None:
    """±0.1 °C oscillations: the median never stays above T0 for 3 cycles."""
    est = Estimator()
    samples = [sample(i, (20.0, 20.1)[i % 2], heating=False) for i in range(4)]
    samples += [sample(i, (20.0, 20.1)[i % 2]) for i in range(4, 40)]
    samples.append(sample(40, 20.0, heating=False))
    result = feed(est, samples)

    assert recorded(result, Quantity.DEAD_TIME) == []
    assert EstimatorEventType.RUN_ENDED_NO_RISE in types(result)
    assert est.estimates(Z, TODAY) == {}


def test_rise_needs_two_tenths() -> None:
    """A steady +0.1 °C is not a rise; +0.2 °C is (10.36)."""
    est = Estimator()
    assert est.step == pytest.approx(0.2)
    samples = [sample(0, 20.0, heating=False), sample(1, 20.0)]
    samples += [sample(i, 20.1) for i in range(2, 30)]
    samples.append(sample(30, 20.1, heating=False))
    result = feed(est, samples)
    assert recorded(result, Quantity.DEAD_TIME) == []
    assert EstimatorEventType.RUN_ENDED_NO_RISE in types(result)

    est = Estimator()
    samples = [sample(40, 20.0, heating=False), sample(41, 20.0)]
    samples += [sample(i, 20.2) for i in range(42, 50)]
    # Median >= 20.2 from cycle 44 (3 of 5 readings): dead time 3 min
    assert recorded(feed(est, samples), Quantity.DEAD_TIME) == [3.0]


def test_slope_discarded_with_less_than_15_minutes() -> None:
    """Rise confirmed but the valve closes 10 min later: dead time only."""
    est = Estimator()
    result = feed(est, rising_run(end=24))

    assert recorded(result, Quantity.DEAD_TIME) == [12.0]
    assert recorded(result, Quantity.HEATING_RATE) == []
    assert EstimatorEventType.SLOPE_TOO_SHORT in types(result)


def test_temperature_unavailable_discards_the_run() -> None:
    """A run with a missing temperature is discarded; the next one is measured."""
    est = Estimator()
    samples = rising_run()
    samples[5] = sample(5, None)
    result = feed(est, samples)

    assert EstimatorEventType.RUN_DISCARDED in types(result)
    assert result.recorded == ()

    # Next run, after a few cycles with the valve closed, is measured again
    later = [sample(i, 20.0, heating=False) for i in range(100, 105)]
    later += [sample(i, 20.0) for i in range(105, 115)]
    later += [sample(i, round(20.2 + 0.01 * (i - 115), 3)) for i in range(115, 125)]
    assert recorded(feed(est, later), Quantity.DEAD_TIME) == [12.0]


def test_inputs_unavailable_discard_the_run() -> None:
    est = Estimator()
    samples = rising_run()
    samples[5] = sample(5, 20.0, heating=None)
    result = feed(est, samples)
    assert EstimatorEventType.RUN_DISCARDED in types(result)
    assert recorded(result, Quantity.DEAD_TIME) == []


def test_run_in_progress_at_first_sample_is_not_measured() -> None:
    """After a restart a run already in progress is skipped (10.15)."""
    est = Estimator()
    result = feed(est, rising_run()[1:])  # first sample already heating

    assert types(result)[0] is EstimatorEventType.RUN_SKIPPED
    assert result.recorded == ()


# ---------------------------------------------------------------------------
# Thermostat hysteresis
# ---------------------------------------------------------------------------


def test_thresholds_on_request_edges() -> None:
    """T - SP is recorded on R off -> on and on -> off."""
    est = Estimator()
    result = feed(
        est,
        [
            sample(0, 20.7, heating=False, setpoint=21.0, request=False),
            sample(1, 20.6, heating=False, setpoint=21.0, request=True),
            sample(2, 21.0, heating=False, setpoint=21.0, request=True),
            sample(3, 21.5, heating=False, setpoint=21.0, request=False),
        ],
    )
    assert recorded(result, Quantity.ON_THRESHOLD) == [pytest.approx(-0.4)]
    assert recorded(result, Quantity.OFF_THRESHOLD) == [pytest.approx(0.5)]


def test_threshold_edges_ignored() -> None:
    """Edges from/to unavailable and with a setpoint change are ignored."""
    est = Estimator()
    result = feed(
        est,
        [
            sample(0, 20.0, heating=False, setpoint=21.0, request=None),
            sample(1, 20.0, heating=False, setpoint=21.0, request=True),  # from None
            sample(2, 20.0, heating=False, setpoint=21.0, request=None),  # to None
            sample(3, 20.0, heating=False, setpoint=21.0, request=False),
            sample(4, 20.0, heating=False, setpoint=22.0, request=True),  # SP changed
            sample(5, 20.0, heating=False, setpoint=None, request=False),  # no SP
        ],
    )
    assert result.recorded == ()
    assert EstimatorEventType.EDGE_IGNORED in types(result)


def test_airleaf_without_request_records_no_thresholds() -> None:
    est = Estimator()
    result = feed(est, rising_run(), subject="climate.airleaf_1")
    assert recorded(result, Quantity.DEAD_TIME) == [12.0]
    assert recorded(result, Quantity.ON_THRESHOLD) == []


# ---------------------------------------------------------------------------
# Daily aggregates
# ---------------------------------------------------------------------------


def test_mean_of_daily_means_over_seven_days_and_pruning() -> None:
    """Mean of daily means of today and the 6 previous days (10.17)."""
    est = Estimator.from_dict(
        {
            Z: {
                "dead_time": {
                    "2026-12-07": [20.0, 2],  # mean 10
                    "2026-12-01": [30.0, 1],  # 7th day: kept
                    "2026-11-30": [100.0, 1],  # 8th day: ignored and pruned
                }
            }
        }
    )
    estimate = est.estimate(Z, Quantity.DEAD_TIME, TODAY)
    assert estimate is not None
    assert (estimate.value, estimate.days, estimate.samples) == (20.0, 2, 3)
    assert est.estimate(Z, Quantity.HEATING_RATE, TODAY) is None

    est.update({Z: sample(0, 20.0, heating=False)})
    assert est.as_dict() == {
        Z: {"dead_time": {"2026-12-01": [30.0, 1], "2026-12-07": [20.0, 2]}}
    }
    # A week later nothing is left
    est.update({Z: sample(0, 20.0, heating=False, today=TODAY + timedelta(days=7))})
    assert est.as_dict() == {}


def test_from_dict_ignores_invalid_data() -> None:
    est = Estimator.from_dict(
        {
            Z: {
                "dead_time": {
                    "2026-12-07": [10.0, 1],
                    "not a date": [1.0, 1],
                    "2026-12-06": [1.0, 0],
                    "2026-12-05": [1.0],
                    "2026-12-04": ["1", 1],
                    "2026-12-03": [1.0, True],
                },
                "unknown_quantity": {"2026-12-07": [1.0, 1]},
                "heating_rate": "bad",
            },
            "other": "bad",
            1: {},
        }
    )
    assert est.as_dict() == {Z: {"dead_time": {"2026-12-07": [10.0, 1]}}}
    assert Estimator.from_dict(None).as_dict() == {}
    assert Estimator.from_dict([1, 2]).as_dict() == {}


def test_retain_forgets_removed_subjects() -> None:
    est = Estimator.from_dict(
        {
            Z: {"dead_time": {"2026-12-07": [10.0, 1]}},
            "removed": {"dead_time": {"2026-12-07": [10.0, 1]}},
        }
    )
    est.retain([Z])
    assert list(est.as_dict()) == [Z]


# ---------------------------------------------------------------------------
# Anomaly "forced zone not heating" (REQUIREMENTS 7)
# ---------------------------------------------------------------------------


def flat_forced_run(minutes: int, forced: bool = True) -> list[Sample]:
    """Off at cycle 0, t0 at cycle 1, last cycle ``minutes + 1`` min after t0."""
    samples = [sample(0, 20.0, heating=False)]
    samples += [sample(i, 20.0, forced=forced) for i in range(1, minutes + 3)]
    return samples


def test_not_heating_anomaly_after_60_min_without_estimate() -> None:
    est = Estimator()
    # t0 at cycle 1: at cycle 61 exactly 60 min have elapsed (not more)
    assert feed(est, flat_forced_run(60)[:-1]).anomalies == ()
    est = Estimator()
    result = feed(est, flat_forced_run(60))
    assert [(a.type, a.zone_id) for a in result.anomalies] == [
        (AnomalyType.ZONE_NOT_HEATING, Z)
    ]
    assert "limit 60 min" in (result.anomalies[0].detail or "")


def test_not_heating_anomaly_ignores_the_estimated_dead_time() -> None:
    """Fixed 60 min limit even with a short estimated dead time (10.35)."""
    est = Estimator.from_dict({Z: {"dead_time": {"2026-12-07": [1.5, 1]}}})
    # 2 x 1.5 min would have been 3 min: no anomaly before 60 min
    assert feed(est, flat_forced_run(60)[:-1]).anomalies == ()
    est = Estimator.from_dict({Z: {"dead_time": {"2026-12-07": [1.5, 1]}}})
    result = feed(est, flat_forced_run(60))
    assert [a.type for a in result.anomalies] == [AnomalyType.ZONE_NOT_HEATING]
    assert "limit 60 min" in (result.anomalies[0].detail or "")
    # A long estimated dead time does not extend it either
    est = Estimator.from_dict({Z: {"dead_time": {"2026-12-07": [45.0, 1]}}})
    assert feed(est, flat_forced_run(60)).anomalies != ()


def test_not_heating_anomaly_only_when_forced_and_resolved_by_rise() -> None:
    est = Estimator()
    assert feed(est, flat_forced_run(70, forced=False)).anomalies == ()

    est = Estimator()
    samples = flat_forced_run(60)
    assert feed(est, samples).anomalies != ()
    # The temperature rises: the rise is confirmed, the anomaly disappears
    rise = [sample(i, 20.3, forced=True) for i in range(63, 69)]
    assert recorded(feed(est, rise), Quantity.DEAD_TIME) != []
    assert est.update({Z: sample(69, 20.3, forced=True)}).anomalies == ()
    # The valve closes: no run, no anomaly
    assert feed(est, [sample(70, 20.3, heating=False, forced=True)]).anomalies == ()


# ---------------------------------------------------------------------------
# Diagnostics: run state, last outcome, last values (10.34)
# ---------------------------------------------------------------------------


def test_status_and_last_values_follow_a_recorded_run() -> None:
    """idle -> waiting_rise -> measuring_slope -> idle with outcome recorded."""
    est = Estimator()
    samples = rising_run()
    assert est.status(Z) == SubjectStatus()  # never seen: idle, no outcome

    feed(est, samples[:2])  # t0 at cycle 1
    assert est.status(Z) == SubjectStatus(RunState.WAITING_RISE, NOW + MIN)
    feed(est, samples[2:16])  # rise confirmed at cycle 15
    assert est.status(Z).state is RunState.MEASURING_SLOPE
    assert est.last_measurements(Z) == {
        Quantity.DEAD_TIME: Measurement(12.0, NOW + 15 * MIN)
    }
    feed(est, samples[16:])  # valve closes at cycle 34
    status = est.status(Z)
    assert status.state is RunState.IDLE
    assert status.run_start is None
    assert status.last_outcome == Outcome(RunOutcome.RECORDED, NOW + 34 * MIN, 33.0)
    last = est.last_measurements(Z)[Quantity.HEATING_RATE]
    assert last.value == pytest.approx(0.6)
    assert last.time == NOW + 34 * MIN


def _flat_run_ended(end: int) -> list[Sample]:
    """Valve opens at cycle 1 and closes at ``end`` without any rise."""
    samples = [sample(0, 20.0, heating=False)]
    samples += [sample(i, 20.0) for i in range(1, end)]
    samples.append(sample(end, 20.0, heating=False))
    return samples


def _with(samples: list[Sample], index: int, item: Sample) -> list[Sample]:
    """Return a copy of ``samples`` with one sample replaced."""
    samples = list(samples)
    samples[index] = item
    return samples


@pytest.mark.parametrize(
    ("samples", "expected", "state"),
    [
        # Valve closes without a rise after 10 min
        (
            _flat_run_ended(11),
            Outcome(RunOutcome.NO_RISE, NOW + 11 * MIN, 10.0),
            RunState.IDLE,
        ),
        # Rise confirmed but too few minutes of slope: dead time only
        (
            rising_run(end=24),
            Outcome(RunOutcome.SLOPE_TOO_SHORT, NOW + 24 * MIN, 23.0),
            RunState.IDLE,
        ),
        # Temperature unavailable during the run: discarded, then not measured
        (
            _with(rising_run()[:8], 5, sample(5, None)),
            Outcome(RunOutcome.DISCARDED_TEMPERATURE, NOW + 5 * MIN, 4.0),
            RunState.NOT_MEASURED,
        ),
        # Temperature unavailable at t0
        (
            [sample(0, 20.0, heating=False), sample(1, None)],
            Outcome(RunOutcome.DISCARDED_TEMPERATURE, NOW + MIN, 0.0),
            RunState.NOT_MEASURED,
        ),
        # Valve or heat pump unavailable during the run (idle while unknown)
        (
            _with(rising_run()[:6], 5, sample(5, 20.0, heating=None)),
            Outcome(RunOutcome.DISCARDED_INPUTS, NOW + 5 * MIN, 4.0),
            RunState.IDLE,
        ),
        (
            _with(rising_run()[:8], 5, sample(5, 20.0, heating=None)),
            Outcome(RunOutcome.DISCARDED_INPUTS, NOW + 5 * MIN, 4.0),
            RunState.NOT_MEASURED,
        ),
        # Already heating at the first sample (restart)
        (
            rising_run()[1:5],
            Outcome(RunOutcome.SKIPPED, NOW + MIN, None),
            RunState.NOT_MEASURED,
        ),
    ],
)
def test_outcome_of_runs_not_fully_recorded(
    samples: list[Sample], expected: Outcome, state: RunState
) -> None:
    """Every way a run ends is visible as the last outcome (10.34)."""
    est = Estimator()
    feed(est, samples)
    status = est.status(Z)
    assert status.last_outcome == expected
    assert status.state is state
    assert status.run_start is None


def test_not_measured_until_the_valve_closes() -> None:
    """After a skipped run the next clean run is measured again."""
    est = Estimator()
    feed(est, rising_run()[1:])  # skipped; the valve closes at cycle 34
    assert est.status(Z) == SubjectStatus(
        RunState.IDLE, None, Outcome(RunOutcome.SKIPPED, NOW + MIN)
    )
    feed(est, [sample(i, 20.0) for i in range(35, 37)])
    assert est.status(Z) == SubjectStatus(
        RunState.WAITING_RISE, NOW + 35 * MIN, Outcome(RunOutcome.SKIPPED, NOW + MIN)
    )


def test_threshold_last_values() -> None:
    """Every threshold edge updates the last value, even if the mean is equal."""
    est = Estimator()
    feed(
        est,
        [
            sample(0, 20.7, heating=False, setpoint=21.0, request=False),
            sample(1, 20.5, heating=False, setpoint=21.0, request=True),
            sample(2, 21.5, heating=False, setpoint=21.0, request=False),
            sample(3, 20.5, heating=False, setpoint=21.0, request=True),
        ],
    )
    assert est.last_measurements(Z) == {
        Quantity.ON_THRESHOLD: Measurement(-0.5, NOW + 3 * MIN),
        Quantity.OFF_THRESHOLD: Measurement(0.5, NOW + 2 * MIN),
    }
    on = est.estimate(Z, Quantity.ON_THRESHOLD, TODAY)
    assert on is not None
    assert (on.value, on.samples) == (-0.5, 2)
    # Thresholds are not heating runs: no outcome
    assert est.status(Z).last_outcome is None


def test_last_values_and_outcome_persisted() -> None:
    """Stored next to the aggregates, read back, kept after 7 days (10.34)."""
    est = Estimator()
    feed(est, rising_run())
    data = est.as_dict()
    assert set(data[Z]) == {"dead_time", "heating_rate", "last", "outcome"}
    assert data[Z]["last"]["dead_time"] == [12.0, (NOW + 15 * MIN).isoformat()]
    assert data[Z]["outcome"] == {
        "type": "recorded",
        "time": (NOW + 34 * MIN).isoformat(),
        "minutes": 33.0,
    }

    restored = Estimator.from_dict(data)
    assert restored.as_dict() == data
    assert restored.status(Z) == SubjectStatus(
        RunState.IDLE, None, Outcome(RunOutcome.RECORDED, NOW + 34 * MIN, 33.0)
    )
    assert restored.last_measurements(Z)[Quantity.DEAD_TIME] == Measurement(
        12.0, NOW + 15 * MIN
    )

    # A week later the aggregates are pruned, the last values stay
    week_later = TODAY + timedelta(days=7)
    restored.update({Z: sample(40, 20.0, heating=False, today=week_later)})
    assert set(restored.as_dict()[Z]) == {"last", "outcome"}
    assert restored.estimates(Z, week_later) == {}
    assert Quantity.DEAD_TIME in restored.last_measurements(Z)

    # Removed subjects are forgotten
    restored.retain([])
    assert restored.as_dict() == {}
    assert restored.status(Z) == SubjectStatus()


def test_stored_data_without_last_values_and_invalid_values() -> None:
    """Data of 0.1.2 (aggregates only) loads; invalid diagnostics are ignored."""
    old = {Z: {"dead_time": {"2026-12-07": [10.0, 1]}}}
    est = Estimator.from_dict(old)
    assert est.as_dict() == old
    assert est.last_measurements(Z) == {}
    assert est.status(Z).last_outcome is None

    time = "2026-12-07T10:00:00+00:00"
    est = Estimator.from_dict(
        {
            Z: {
                "last": {
                    "dead_time": [10.0, time],
                    "heating_rate": [True, time],
                    "on_threshold": [0.5, "2026-12-07T10:00:00"],  # no time zone
                    "off_threshold": [0.5],
                    "unknown": [1.0, time],
                },
                "outcome": {"type": "exploded", "time": time},
            },
            "other": {
                "last": "bad",
                "outcome": {"type": "recorded", "time": "yesterday"},
            },
            "third": {"outcome": {"type": "run_skipped", "time": time, "minutes": "x"}},
        }
    )
    assert est.last_measurements(Z) == {Quantity.DEAD_TIME: Measurement(10.0, NOW)}
    assert est.status(Z).last_outcome is None
    assert est.status("other") == SubjectStatus()
    assert est.status("third").last_outcome == Outcome(RunOutcome.SKIPPED, NOW)
    assert set(est.as_dict()) == {Z, "third"}

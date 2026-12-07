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
    Quantity,
    Sample,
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
    """Off at cycle 0, heating from 1; flat 20.0 then +0.01 °C/min from rise_at."""
    samples = [sample(0, 20.0, heating=False)]
    for i in range(1, end):
        t = 20.0 if i < rise_at else round(20.1 + 0.01 * (i - rise_at), 3)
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
    """t0 at cycle 1; the median reaches T0 + 0.1 at cycle 13 -> 12 min."""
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
    later += [sample(i, round(20.1 + 0.01 * (i - 115), 3)) for i in range(115, 125)]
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


def test_not_heating_anomaly_uses_twice_the_dead_time() -> None:
    est = Estimator.from_dict({Z: {"dead_time": {"2026-12-07": [10.0, 1]}}})
    assert est.no_heat_timeout(Z, TODAY) == timedelta(minutes=20)
    result = feed(est, flat_forced_run(21))
    assert [a.type for a in result.anomalies] == [AnomalyType.ZONE_NOT_HEATING]


def test_not_heating_anomaly_only_when_forced_and_resolved_by_rise() -> None:
    est = Estimator.from_dict({Z: {"dead_time": {"2026-12-07": [5.0, 1]}}})
    assert feed(est, flat_forced_run(30, forced=False)).anomalies == ()

    est = Estimator.from_dict({Z: {"dead_time": {"2026-12-07": [5.0, 1]}}})
    samples = flat_forced_run(20)
    assert feed(est, samples).anomalies != ()
    # The temperature rises: the rise is confirmed, the anomaly disappears
    rise = [sample(i, 20.3, forced=True) for i in range(23, 29)]
    assert recorded(feed(est, rise), Quantity.DEAD_TIME) != []
    assert est.update({Z: sample(29, 20.3, forced=True)}).anomalies == ()
    # The valve closes: no run, no anomaly
    assert feed(est, [sample(30, 20.3, heating=False, forced=True)]).anomalies == ()

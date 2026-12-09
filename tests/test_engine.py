"""Unit tests for the pure control engine (REQUIREMENTS section 4)."""

import ast
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
import math
from pathlib import Path

import pytest

from custom_components.multizone_heating import engine
from custom_components.multizone_heating.engine import (
    Anomaly,
    AnomalyType,
    AtticState,
    BoostBlocker,
    CheckResult,
    Command,
    CommandAction,
    EngineMemory,
    EngineParams,
    EngineState,
    EventType,
    ForceReason,
    MinRunCause,
    SystemState,
    ZoneParams,
    ZoneState,
    decide,
    restore_memory,
    restore_pdc_start,
)

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
TODAY = date(2026, 12, 7)
MIN = timedelta(minutes=1)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations():
    """Override the conftest fixture: engine tests do not need Home Assistant."""
    return


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_params(*zone_ids: str, **overrides) -> EngineParams:
    zones = {zid: ZoneParams() for zid in (zone_ids or ("living", "kitchen"))}
    return EngineParams(zones=zones, **overrides)


def zone(t=20.0, sp=21.0, r=False, out=False, **kw) -> ZoneState:
    return ZoneState(temperature=t, setpoint=sp, request=r, output_on=out, **kw)


def make_state(zones, pdc_on=True, now=NOW, **kw) -> EngineState:
    kw.setdefault("control_active", True)
    return EngineState(now=now, today=now.date(), pdc_on=pdc_on, zones=zones, **kw)


def running_memory(started=NOW, run_zones=(), **kw) -> EngineMemory:
    """Memory of a heat pump already running since ``started``."""
    return EngineMemory(
        pdc_on=True,
        pdc_started=started,
        starts_today=1,
        starts_date=started.date(),
        run_zones=frozenset(run_zones),
        **kw,
    )


def anomaly_types(decisions) -> set[AnomalyType]:
    return {a.type for a in decisions.anomalies}


def turned_on(decisions) -> list[str]:
    return [c.zone_id for c in decisions.commands if c.action is CommandAction.TURN_ON]


def turned_off(decisions) -> list[str]:
    return [c.zone_id for c in decisions.commands if c.action is CommandAction.TURN_OFF]


# ---------------------------------------------------------------------------
# Purity
# ---------------------------------------------------------------------------


def test_engine_does_not_import_homeassistant() -> None:
    """engine.py imports only the standard library and const.py (rule)."""
    tree = ast.parse(Path(engine.__file__).read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
    assert not any(m.startswith("homeassistant") for m in modules)
    assert {m for m in modules if m.startswith(".")} == {".const"}


def test_decide_does_not_mutate_inputs() -> None:
    memory = running_memory(run_zones={"living"})
    snapshot = replace(memory)
    state = make_state({"living": zone(r=True), "kitchen": zone()})
    result = decide(state, make_params(), memory)
    assert memory == snapshot
    assert result.memory is not memory


# ---------------------------------------------------------------------------
# 4.1 Validation
# ---------------------------------------------------------------------------


def test_unavailable_zone_is_excluded_and_output_turned_off() -> None:
    memory = running_memory(forced=frozenset({"kitchen"}))
    state = make_state(
        {
            "living": zone(r=True),
            "kitchen": ZoneState(
                temperature=None, setpoint=21, request=False, output_on=True
            ),
        }
    )
    result = decide(state, make_params(), memory)
    assert result.zones["kitchen"].excluded
    assert not result.zones["kitchen"].forced
    assert Anomaly(AnomalyType.ZONE_UNAVAILABLE, "kitchen", "temperature") in (
        result.anomalies
    )
    assert turned_off(result) == ["kitchen"]
    # A single unavailable zone is not blocking
    assert result.system_state is not SystemState.ERROR


def test_missing_zone_reading_is_unavailable() -> None:
    result = decide(make_state({"living": zone()}), make_params(), EngineMemory())
    assert result.zones["kitchen"].excluded
    assert AnomalyType.ZONE_UNAVAILABLE in anomaly_types(result)


def test_all_zones_unavailable_is_blocking() -> None:
    result = decide(make_state({}), make_params(), EngineMemory(pdc_on=True))
    assert AnomalyType.ALL_ZONES_UNAVAILABLE in anomaly_types(result)
    assert result.system_state is SystemState.ERROR


@pytest.mark.parametrize(
    "text", ["GUASTO: NON SI APRE", "Errore termostato", "ERRORE VALVOLE"]
)
def test_valve_fault_text_is_blocking_but_zone_still_managed(text: str) -> None:
    memory = running_memory(run_zones={"living"})
    state = make_state(
        {
            "living": zone(t=20.0, sp=21.0, r=False, status_text=text),
            "kitchen": zone(r=True),
        }
    )
    result = decide(state, make_params(), memory)
    assert Anomaly(AnomalyType.VALVE_FAULT, "living", text) in result.anomalies
    assert result.system_state is SystemState.ERROR
    assert result.zones["living"].forced  # still forced for the minimum run


@pytest.mark.parametrize("text", ["APERTA", "IN CHIUSURA", "CHIUSA", ""])
def test_normal_valve_text_is_not_an_anomaly(text: str) -> None:
    state = make_state({"living": zone(status_text=text), "kitchen": zone()})
    result = decide(state, make_params(), EngineMemory(pdc_on=False))
    assert AnomalyType.VALVE_FAULT not in anomaly_types(result)


def test_low_temperature_anomaly_without_antifreeze() -> None:
    state = make_state({"living": zone(t=14.5), "kitchen": zone()}, pdc_on=False)
    result = decide(state, make_params(), EngineMemory(pdc_on=False))
    assert Anomaly(AnomalyType.LOW_TEMPERATURE, "living", "14.5") in result.anomalies
    assert not result.commands  # notification only, no forcing


def test_valve_actuator_unavailable_holds_last_state() -> None:
    memory = running_memory(started=NOW - 10 * MIN, run_zones={"living"})
    state = make_state({"living": zone(r=False), "kitchen": zone(r=True)}, pdc_on=None)
    result = decide(state, make_params(), memory)
    assert AnomalyType.VALVE_ACTUATOR_UNAVAILABLE in anomaly_types(result)
    assert result.system_state is SystemState.ERROR
    assert result.pdc_on is True
    assert result.memory.pdc_started == memory.pdc_started
    assert result.memory.pdc_on is True
    assert not result.events
    assert result.zones["living"].reasons == (
        ForceReason.AGGREGATION,
        ForceReason.MIN_RUN,
    )


def test_actuator_unavailable_at_startup_keeps_restored_run() -> None:
    memory = EngineMemory(pdc_started=NOW - 5 * MIN, run_zones=frozenset({"living"}))
    state = make_state({"living": zone(), "kitchen": zone()}, pdc_on=None)
    result = decide(state, make_params(), memory)
    assert result.memory.pdc_started == memory.pdc_started
    assert result.memory.run_zones == {"living"}
    assert result.memory.pdc_on is None


def test_attic_unavailable_anomaly() -> None:
    state = make_state(
        {"living": zone(), "kitchen": zone()}, attic=AtticState(request=None)
    )
    result = decide(state, make_params(), running_memory())
    assert AnomalyType.ATTIC_UNAVAILABLE in anomaly_types(result)


# ---------------------------------------------------------------------------
# 4.2 Heat pump tracking
# ---------------------------------------------------------------------------


def test_pdc_start_is_tracked_and_counted() -> None:
    memory = EngineMemory(pdc_on=False, starts_today=2, starts_date=TODAY)
    state = make_state({"living": zone(r=True), "kitchen": zone()})
    result = decide(state, make_params(), memory)
    assert result.memory.pdc_started == NOW
    assert result.starts_today == 3
    assert [e.type for e in result.events] == [EventType.PDC_STARTED]
    assert result.memory.run_zones == {"living"}
    assert result.min_run_active
    assert result.min_run_remaining == timedelta(minutes=60)


def test_start_counter_resets_on_new_day() -> None:
    memory = EngineMemory(
        pdc_on=False, starts_today=7, starts_date=TODAY - timedelta(days=1)
    )
    state = make_state({"living": zone(r=True), "kitchen": zone()})
    assert decide(state, make_params(), memory).starts_today == 1
    # Also while off, the counter of a past day reads 0
    off = make_state({"living": zone(), "kitchen": zone()}, pdc_on=False)
    assert decide(off, make_params(), memory).starts_today == 0


def test_pdc_stop_resets_run_and_aggregation() -> None:
    memory = running_memory(
        started=NOW - 90 * MIN,
        run_zones={"living"},
        aggregation_active=True,
        aggregation_zones=frozenset({"kitchen"}),
        attic_in_run=True,
    )
    state = make_state({"living": zone(), "kitchen": zone()}, pdc_on=False)
    result = decide(state, make_params(), memory)
    assert [e.type for e in result.events] == [EventType.PDC_STOPPED]
    assert result.memory.pdc_started is None
    assert result.memory.run_zones == frozenset()
    assert not result.memory.aggregation_active
    assert not result.memory.attic_in_run
    assert AnomalyType.MIN_RUN_NOT_RESPECTED not in anomaly_types(result)
    assert not result.zones["kitchen"].forced


def test_min_run_cause_control_inactive() -> None:
    memory = running_memory(started=NOW - 10 * MIN, run_zones={"living"})
    state = make_state(
        {"living": zone(), "kitchen": zone()}, pdc_on=False, control_active=False
    )
    result = decide(state, make_params(), memory)
    assert (
        Anomaly(AnomalyType.MIN_RUN_NOT_RESPECTED, None, MinRunCause.CONTROL_INACTIVE)
        in result.anomalies
    )


def test_min_run_cause_attic_only() -> None:
    memory = running_memory(started=NOW - 10 * MIN, attic_in_run=True)
    state = make_state({"living": zone(), "kitchen": zone()}, pdc_on=False)
    result = decide(state, make_params(), memory)
    assert (
        Anomaly(AnomalyType.MIN_RUN_NOT_RESPECTED, None, MinRunCause.ATTIC_ONLY)
        in result.anomalies
    )


def test_min_run_cause_zones_unavailable() -> None:
    memory = running_memory(started=NOW - 10 * MIN, run_zones={"living"})
    state = make_state({"living": ZoneState(), "kitchen": zone()}, pdc_on=False)
    result = decide(state, make_params(), memory)
    assert (
        Anomaly(AnomalyType.MIN_RUN_NOT_RESPECTED, None, MinRunCause.ZONES_UNAVAILABLE)
        in result.anomalies
    )


def test_min_run_cause_zones_at_tmax() -> None:
    memory = running_memory(started=NOW - 10 * MIN, run_zones={"living"})
    state = make_state({"living": zone(t=30.5), "kitchen": zone()}, pdc_on=False)
    result = decide(state, make_params(), memory)
    assert (
        Anomaly(AnomalyType.MIN_RUN_NOT_RESPECTED, None, MinRunCause.ZONES_AT_TMAX)
        in result.anomalies
    )


def test_min_run_cause_unknown() -> None:
    memory = running_memory(started=NOW - 10 * MIN, run_zones={"living"})
    state = make_state({"living": zone(), "kitchen": zone()}, pdc_on=False)
    result = decide(state, make_params(), memory)
    assert (
        Anomaly(AnomalyType.MIN_RUN_NOT_RESPECTED, None, MinRunCause.UNKNOWN)
        in result.anomalies
    )


def test_restore_pdc_start_cases() -> None:
    saved = NOW - 20 * MIN
    changed = NOW - 2 * MIN
    # Heat pump off -> reset
    assert restore_pdc_start(saved, False, changed, NOW) is None
    # On with coherent saved instant -> resume
    assert restore_pdc_start(saved, True, changed, NOW) == saved
    # On without saved instant -> last_changed
    assert restore_pdc_start(None, True, changed, NOW) == changed
    # Saved instant in the future is not coherent -> last_changed
    assert restore_pdc_start(NOW + MIN, True, changed, NOW) == changed
    # No information at all -> now
    assert restore_pdc_start(None, True, None, NOW) == NOW
    # Actuator unavailable -> keep the saved instant
    assert restore_pdc_start(saved, None, None, NOW) == saved


def test_restore_memory() -> None:
    saved = running_memory(
        started=NOW - 20 * MIN,
        run_zones={"living"},
        aggregation_active=True,
        aggregation_zones=frozenset({"kitchen"}),
    ).as_dict()
    on = restore_memory(saved, True, NOW - MIN, NOW)
    assert on.pdc_on is True
    assert on.pdc_started == NOW - 20 * MIN
    assert on.run_zones == {"living"}
    assert on.aggregation_zones == {"kitchen"}
    off = restore_memory(saved, False, NOW - MIN, NOW)
    assert off.pdc_started is None
    assert off.run_zones == frozenset()
    assert not off.aggregation_active
    assert restore_memory(None, True, None, NOW).pdc_started == NOW


def test_restored_run_keeps_min_run_forcing_after_restart() -> None:
    """Checklist item: after a restart the minimum run still holds (10.10)."""
    saved = running_memory(started=NOW - 20 * MIN, run_zones={"living"}).as_dict()
    memory = restore_memory(saved, True, NOW - MIN, NOW)
    state = make_state({"living": zone(t=21.4, sp=21.0), "kitchen": zone(r=True)})
    result = decide(state, make_params(), memory)
    assert ForceReason.MIN_RUN in result.zones["living"].reasons
    assert not result.events  # no new start counted


def test_memory_round_trip_and_tolerant_parsing() -> None:
    memory = running_memory(
        started=NOW - 5 * MIN,
        run_zones={"living", "kitchen"},
        attic_in_run=True,
        aggregation_active=True,
        aggregation_zones=frozenset({"kitchen"}),
    )
    data = memory.as_dict()
    assert data["run_zones"] == ["kitchen", "living"]
    assert replace(EngineMemory.from_dict(data), pdc_on=True) == memory
    garbage = {
        "pdc_started": "yesterday",
        "starts_today": -3,
        "starts_date": 42,
        "run_zones": "living",
        "attic_in_run": "yes",
        "aggregation_zones": ["kitchen", 3],
    }
    assert EngineMemory.from_dict(garbage) == EngineMemory(
        aggregation_zones=frozenset({"kitchen"})
    )


# ---------------------------------------------------------------------------
# 4.3 Aggregation
# ---------------------------------------------------------------------------


def test_aggregation_engages_near_setpoint_and_orders_by_distance() -> None:
    params = make_params("living", "kitchen", "study", "bedroom")
    memory = running_memory(started=NOW - 90 * MIN)  # min run already over
    state = make_state(
        {
            "living": zone(t=20.9, sp=21.0, r=True),  # 20.9 >= 21 - 0.2
            "kitchen": zone(t=20.5, sp=21.0),  # D = 0.5
            "study": zone(t=18.0, sp=20.0),  # D = 2.0
            "bedroom": zone(t=19.5, sp=19.0),  # already satisfied
        }
    )
    result = decide(state, params, memory)
    assert result.aggregation_active
    assert turned_on(result) == ["study", "kitchen"]
    assert not result.zones["living"].forced  # calling zone is not forced
    assert not result.zones["bedroom"].forced
    assert result.zones["study"].reasons == (ForceReason.AGGREGATION,)
    assert result.zones["study"].distance == pytest.approx(2.0)
    assert result.system_state is SystemState.AGGREGATION


def test_aggregation_not_engaged_far_from_setpoint() -> None:
    memory = running_memory(started=NOW - 90 * MIN)
    state = make_state(
        {"living": zone(t=20.0, sp=21.0, r=True), "kitchen": zone(t=19.0)}
    )
    result = decide(state, make_params(), memory)
    assert not result.aggregation_active
    assert not result.commands
    assert result.system_state is SystemState.DEMAND


def test_no_aggregation_with_heat_pump_off() -> None:
    state = make_state(
        {"living": zone(t=20.9, sp=21.0, r=True), "kitchen": zone(t=19.0)},
        pdc_on=False,
    )
    result = decide(state, make_params(), EngineMemory(pdc_on=False))
    assert not result.aggregation_active
    assert not result.commands
    assert result.system_state is SystemState.OFF


def test_aggregation_release_hysteresis_and_min_run() -> None:
    params = make_params()
    started = NOW - 30 * MIN
    memory = running_memory(
        started=started,
        aggregation_active=True,
        aggregation_zones=frozenset({"kitchen"}),
        forced=frozenset({"kitchen"}),
    )
    living = zone(t=21.0, sp=21.0, r=True)
    # Above SP but below SP + 0.3: still held
    result = decide(
        make_state({"living": living, "kitchen": zone(t=21.2, sp=21.0, out=True)}),
        params,
        memory,
    )
    assert result.zones["kitchen"].forced
    # Above SP + 0.3 but min run still active: still held
    result = decide(
        make_state({"living": living, "kitchen": zone(t=21.4, sp=21.0, out=True)}),
        params,
        result.memory,
    )
    assert result.zones["kitchen"].forced
    # Min run over and T >= SP + 0.3: released and turned off
    later = started + 61 * MIN
    result = decide(
        make_state(
            {"living": living, "kitchen": zone(t=21.4, sp=21.0, out=True)},
            now=later,
        ),
        params,
        result.memory,
    )
    assert not result.zones["kitchen"].forced
    assert turned_off(result) == ["kitchen"]
    # Released zone with T >= SP is not re-entered
    result = decide(
        make_state(
            {"living": living, "kitchen": zone(t=21.1, sp=21.0)},
            now=later + MIN,
        ),
        params,
        result.memory,
    )
    assert not result.zones["kitchen"].forced
    assert result.aggregation_active  # stays active until the pump stops


def test_aggregated_zone_that_starts_calling_is_not_forced() -> None:
    memory = running_memory(
        started=NOW - 90 * MIN,
        aggregation_active=True,
        aggregation_zones=frozenset({"kitchen"}),
        forced=frozenset({"kitchen"}),
    )
    state = make_state(
        {"living": zone(r=True), "kitchen": zone(t=20.0, r=True, out=True)}
    )
    result = decide(state, make_params(), memory)
    assert not result.zones["kitchen"].forced
    assert turned_off(result) == ["kitchen"]


# ---------------------------------------------------------------------------
# 4.4 Minimum run (10.8: forced only once R turns false)
# ---------------------------------------------------------------------------


def test_min_run_forces_zone_only_after_request_drops() -> None:
    params = make_params()
    memory = EngineMemory(pdc_on=False)
    # Start: living calls far from setpoint
    calling = make_state({"living": zone(t=19.0, r=True), "kitchen": zone(t=22.0)})
    result = decide(calling, params, memory)
    assert result.memory.run_zones == {"living"}
    assert not result.zones["living"].forced  # calling zone: no command
    assert not result.commands
    # 10 minutes later the thermostat stops calling (above SP + 0.5)
    satisfied = make_state(
        {"living": zone(t=21.5, r=False), "kitchen": zone(t=22.0)},
        now=NOW + 10 * MIN,
    )
    result = decide(satisfied, params, result.memory)
    # T >= SP: not aggregated, only kept for the minimum run
    assert result.zones["living"].reasons == (ForceReason.MIN_RUN,)
    assert result.aggregation_active  # min-run forcing engages aggregation
    assert turned_on(result) == ["living"]
    assert result.system_state is SystemState.MIN_RUN
    assert result.min_run_remaining == timedelta(minutes=50)
    # After the minimum run: released (T >= SP + 0.3)
    after = make_state(
        {"living": zone(t=21.5, r=False, out=True), "kitchen": zone(t=22.0)},
        now=NOW + 61 * MIN,
    )
    result = decide(after, params, result.memory)
    assert not result.zones["living"].forced
    assert turned_off(result) == ["living"]
    assert result.min_run_remaining == timedelta(0)


def test_min_run_disabled_with_zero_minutes() -> None:
    params = make_params(min_run=timedelta(0))
    memory = running_memory(run_zones={"living"})
    state = make_state({"living": zone(t=21.5), "kitchen": zone(t=22.0)})
    result = decide(state, params, memory)
    assert not result.min_run_active
    assert not result.commands


# ---------------------------------------------------------------------------
# 4.6 Tmax and composition
# ---------------------------------------------------------------------------


def test_tmax_blocks_every_reason() -> None:
    params = make_params(boost_enabled=True, boost_start_delay=timedelta(0))
    memory = running_memory(
        run_zones={"living"},
        aggregation_active=True,
        aggregation_zones=frozenset({"living"}),
        forced=frozenset({"living"}),
    )
    state = make_state(
        {"living": zone(t=30.0, sp=31.0, out=True), "kitchen": zone(r=True)},
        grid_kw=-5.0,
    )
    result = decide(state, params, memory)
    assert result.boost.active
    living = result.zones["living"]
    assert living.blocked_by_tmax
    assert not living.forced
    assert Anomaly(AnomalyType.TMAX_REACHED, "living", "30.0") in result.anomalies
    assert turned_off(result) == ["living"]


def test_tmax_anomaly_even_when_not_forced() -> None:
    state = make_state({"living": zone(t=31.0), "kitchen": zone()}, pdc_on=False)
    result = decide(state, make_params(), EngineMemory(pdc_on=False))
    assert AnomalyType.TMAX_REACHED in anomaly_types(result)


def test_startup_cleanup_turns_off_outputs_without_reason() -> None:
    state = make_state(
        {"living": zone(out=True), "kitchen": zone(out=False)}, pdc_on=False
    )
    result = decide(state, make_params(), EngineMemory())
    assert result.commands == (Command(CommandAction.TURN_OFF, "living"),)


def test_forced_zone_is_renewed_every_cycle() -> None:
    params = make_params()
    memory = running_memory(started=NOW - 5 * MIN, run_zones={"living"})
    state = make_state(
        {"living": zone(t=21.5, out=True), "kitchen": zone(r=True, t=18.0)}
    )
    first = decide(state, params, memory)
    second = decide(replace(state, now=NOW + MIN), params, first.memory)
    assert turned_on(first) == turned_on(second) == ["living"]


def test_commands_computed_even_with_control_inactive() -> None:
    memory = running_memory(started=NOW - 5 * MIN, run_zones={"living"})
    state = make_state(
        {"living": zone(t=21.5), "kitchen": zone(r=True, t=18.0)},
        control_active=False,
    )
    result = decide(state, make_params(), memory)
    assert turned_on(result) == ["living"]


# ---------------------------------------------------------------------------
# 4.5 Boost
# ---------------------------------------------------------------------------


def boost_params(**overrides) -> EngineParams:
    overrides.setdefault("boost_enabled", True)
    return make_params(**overrides)


def test_boost_disabled_without_grid_sensor() -> None:
    state = make_state({"living": zone(), "kitchen": zone()}, grid_kw=-10.0)
    result = decide(state, make_params(), running_memory())
    assert not result.boost.enabled
    assert not result.boost.active
    assert result.boost.ema_kw is None
    assert result.boost.sunset_check is CheckResult.DISABLED


def test_ema_filter_math_and_heat_pump_power() -> None:
    params = boost_params()
    memory = EngineMemory(pdc_on=True)
    # First sample: ema = surplus_raw = -grid + P_pdc (pump on)
    first = decide(
        make_state({"living": zone(), "kitchen": zone()}, grid_kw=0.5),
        params,
        memory,
    )
    assert first.boost.surplus_kw == pytest.approx(-0.5 + 1.35)
    assert first.boost.ema_kw == pytest.approx(0.85)
    # 60 s later, pump off: surplus_raw = 2.0, alpha = 1 - exp(-60/600)
    second = decide(
        make_state(
            {"living": zone(), "kitchen": zone()},
            pdc_on=False,
            now=NOW + MIN,
            grid_kw=-2.0,
        ),
        params,
        first.memory,
    )
    alpha = 1 - math.exp(-60 / 600)
    assert second.boost.surplus_kw == pytest.approx(2.0)
    assert second.boost.ema_kw == pytest.approx(0.85 + alpha * (2.0 - 0.85))


def test_surplus_saturated_at_zero_before_the_filter() -> None:
    """Grid import: raw surplus 0, the filter decays towards 0 (10.32)."""
    params = boost_params()
    zones = {"living": zone(), "kitchen": zone()}
    # Pump off, importing 2 kW: -2.0 -> 0
    first = decide(
        make_state(zones, pdc_on=False, grid_kw=2.0), params, EngineMemory(pdc_on=False)
    )
    assert first.boost.surplus_kw == 0.0
    assert first.boost.ema_kw == 0.0
    # Pump on, importing 3 kW: -3.0 + 1.35 -> 0
    second = decide(
        make_state(zones, now=NOW + MIN, grid_kw=3.0),
        params,
        replace(first.memory, pdc_on=True),
    )
    assert second.boost.surplus_kw == 0.0
    assert second.boost.ema_kw == 0.0
    # From a positive filtered value the filter decays towards 0, never below
    memory = EngineMemory(pdc_on=True, ema_kw=1.0, ema_time=NOW - MIN)
    result = run_boost_cycles(params, memory, 120, grid_kw=5.0)
    assert result.boost.surplus_kw == 0.0
    assert 0.0 <= result.boost.ema_kw < 0.001
    assert result.boost.blocker is BoostBlocker.LOW_SURPLUS


def test_stored_negative_filtered_surplus_starts_from_zero() -> None:
    """A negative value stored before 0.1.3 is clamped to 0 (10.32)."""
    params = boost_params()
    memory = EngineMemory(pdc_on=False, ema_kw=-4.0, ema_time=NOW - MIN)
    zones = {"living": zone(), "kitchen": zone()}
    # Grid unavailable: the filter is frozen, but at 0
    frozen = decide(make_state(zones, pdc_on=False, grid_kw=None), params, memory)
    assert frozen.boost.ema_kw == 0.0
    # Exporting 2 kW: rises from 0, as if the old value had never been stored
    result = decide(make_state(zones, pdc_on=False, grid_kw=-2.0), params, memory)
    alpha = 1 - math.exp(-60 / 600)
    assert result.boost.ema_kw == pytest.approx(alpha * 2.0)


def run_boost_cycles(params, memory, minutes, grid_kw, pdc_on=True, start=NOW, **kw):
    """Run ``minutes`` one-minute cycles with constant inputs."""
    result = None
    zones = kw.pop("zones", {"living": zone(t=21.0), "kitchen": zone(t=21.0)})
    for i in range(minutes):
        state = make_state(
            zones, pdc_on=pdc_on, now=start + i * MIN, grid_kw=grid_kw, **kw
        )
        result = decide(state, params, memory)
        memory = result.memory
    return result


def test_boost_start_requires_sustained_surplus() -> None:
    params = boost_params()
    memory = EngineMemory(pdc_on=True, ema_kw=3.0, ema_time=NOW - MIN)
    # 5 cycles = 4 minutes above threshold: not yet
    result = run_boost_cycles(params, memory, 5, grid_kw=-3.0)
    assert not result.boost.active
    # One more minute: 5 minutes sustained -> boost starts
    result = run_boost_cycles(
        params, result.memory, 1, grid_kw=-3.0, start=NOW + 5 * MIN
    )
    assert result.boost.active
    assert result.system_state is SystemState.BOOST
    started = [e for e in result.events if e.type is EventType.BOOST_STARTED]
    assert started[0].zones == ("kitchen", "living")
    # Evaluated every cycle, but with the pump on a missing sunset is irrelevant
    assert result.boost.sunset_check is CheckResult.NO_DATA


def test_boost_start_timer_resets_when_surplus_drops() -> None:
    params = boost_params(filter_tau=timedelta(minutes=1))
    memory = EngineMemory(pdc_on=True, ema_kw=3.0, ema_time=NOW - MIN)
    result = run_boost_cycles(params, memory, 4, grid_kw=-3.0)
    # Surplus collapses: ema drops below the threshold, timer resets
    result = run_boost_cycles(
        params, result.memory, 3, grid_kw=2.0, start=NOW + 4 * MIN
    )
    assert result.memory.above_since is None
    result = run_boost_cycles(
        params, result.memory, 4, grid_kw=-3.0, start=NOW + 7 * MIN
    )
    assert not result.boost.active


def test_grid_unavailable_resets_start_timer() -> None:
    params = boost_params()
    memory = EngineMemory(
        pdc_on=True, ema_kw=3.0, ema_time=NOW - MIN, above_since=NOW - 4 * MIN
    )
    state = make_state({"living": zone(), "kitchen": zone()}, grid_kw=None)
    result = decide(state, params, memory)
    assert AnomalyType.GRID_UNAVAILABLE in anomaly_types(result)
    assert result.boost.ema_kw == 3.0  # filter frozen
    assert result.memory.above_since is None
    assert not result.boost.active


@pytest.mark.parametrize(
    ("time_to_sunset", "clouds", "expected", "sunset", "cloud"),
    [
        (timedelta(hours=3), 20.0, True, CheckResult.PASSED, CheckResult.PASSED),
        (timedelta(minutes=30), 20.0, False, CheckResult.FAILED, CheckResult.PASSED),
        (timedelta(hours=3), 90.0, False, CheckResult.PASSED, CheckResult.FAILED),
        (None, None, True, CheckResult.NO_DATA, CheckResult.NO_DATA),
    ],
)
def test_boost_start_checks_with_pump_off(
    time_to_sunset, clouds, expected, sunset, cloud
) -> None:
    params = boost_params(use_weather=True, boost_start_delay=timedelta(0))
    state = make_state(
        {"living": zone(), "kitchen": zone()},
        pdc_on=False,
        grid_kw=-3.0,
        time_to_sunset=time_to_sunset,
        cloud_coverage=clouds,
    )
    result = decide(state, params, EngineMemory(pdc_on=False))
    assert result.boost.active is expected
    assert result.boost.sunset_check is sunset
    assert result.boost.cloud_check is cloud
    if expected:
        assert turned_on(result) == ["kitchen", "living"]
    else:
        assert not result.commands


def test_boost_start_checks_disabled() -> None:
    params = boost_params(use_sunset=False, boost_start_delay=timedelta(0))
    state = make_state(
        {"living": zone(), "kitchen": zone()},
        pdc_on=False,
        grid_kw=-3.0,
        time_to_sunset=timedelta(minutes=1),
    )
    result = decide(state, params, EngineMemory(pdc_on=False))
    assert result.boost.active
    assert result.boost.sunset_check is CheckResult.DISABLED
    assert result.boost.cloud_check is CheckResult.DISABLED


def test_pump_on_ignores_failed_checks_for_start() -> None:
    """With the pump already on, sunset and clouds do not block the start."""
    params = boost_params(use_weather=True, boost_start_delay=timedelta(0))
    state = make_state(
        {"living": zone(), "kitchen": zone()},
        grid_kw=-3.0,
        time_to_sunset=timedelta(0),
        cloud_coverage=100.0,
    )
    result = decide(state, params, EngineMemory(pdc_on=True))
    assert result.boost.active
    assert result.boost.sunset_check is CheckResult.FAILED
    assert result.boost.cloud_check is CheckResult.FAILED


# -- Boost availability (REQUIREMENTS 10.13) --------------------------------


@pytest.mark.parametrize(
    ("grid_kw", "pdc_on", "sunset", "clouds", "available", "blocker"),
    [
        (None, False, timedelta(hours=3), 20.0, False, BoostBlocker.GRID_UNAVAILABLE),
        (-1.0, False, timedelta(hours=3), 20.0, False, BoostBlocker.LOW_SURPLUS),
        (-3.0, False, timedelta(minutes=30), 20.0, False, BoostBlocker.SUNSET),
        (-3.0, False, timedelta(0), 20.0, False, BoostBlocker.SUNSET),  # night
        (-3.0, False, timedelta(hours=3), 90.0, False, BoostBlocker.CLOUDS),
        (-3.0, False, timedelta(hours=3), None, True, BoostBlocker.NONE),  # no data
        (-3.0, False, timedelta(hours=3), 20.0, True, BoostBlocker.NONE),
        (-3.0, True, timedelta(minutes=30), 90.0, True, BoostBlocker.NONE),  # pump on
    ],
)
def test_boost_availability(
    grid_kw, pdc_on, sunset, clouds, available, blocker
) -> None:
    """Available = surplus above threshold and (pump on or no check failing)."""
    params = boost_params(use_weather=True)
    # No time elapsed since the last sample: the filter keeps -grid_kw
    ema = -grid_kw if grid_kw is not None else 3.0
    memory = EngineMemory(pdc_on=pdc_on, ema_kw=ema, ema_time=NOW)
    state = make_state(
        {"living": zone(), "kitchen": zone()},
        pdc_on=pdc_on,
        grid_kw=grid_kw,
        time_to_sunset=sunset,
        cloud_coverage=clouds,
    )
    result = decide(state, params, memory)
    assert not result.boost.active  # start delay not elapsed yet
    assert result.boost.available is available
    assert result.boost.blocker is blocker


def test_boost_availability_start_delay_and_active_boost() -> None:
    """Start delay countdown; available stays on during the whole boost (A)."""
    params = boost_params(filter_tau=timedelta(minutes=1))
    memory = EngineMemory(pdc_on=True, ema_kw=3.0, ema_time=NOW - MIN)
    result = run_boost_cycles(params, memory, 3, grid_kw=-3.0)
    assert result.boost.available
    assert result.boost.start_delay_remaining == 3 * MIN
    result = run_boost_cycles(
        params, result.memory, 3, grid_kw=-3.0, start=NOW + 3 * MIN
    )
    assert result.boost.active
    assert result.boost.available
    assert result.boost.start_delay_remaining is None
    # surplus 1.3 kW: below the start threshold but above the stop one
    result = run_boost_cycles(
        params, result.memory, 15, grid_kw=0.05, start=NOW + 6 * MIN
    )
    assert result.boost.active
    assert result.boost.available
    assert result.boost.blocker is BoostBlocker.NONE
    # surplus 0.85 kW: the boost ends after the stop delay, available turns off
    result = run_boost_cycles(
        params, result.memory, 11, grid_kw=0.5, start=NOW + 21 * MIN
    )
    assert not result.boost.active
    assert not result.boost.available
    assert result.boost.blocker is BoostBlocker.LOW_SURPLUS
    assert result.boost.start_delay_remaining is None


def test_boost_availability_disabled() -> None:
    state = make_state({"living": zone(), "kitchen": zone()}, grid_kw=-10.0)
    result = decide(state, make_params(), running_memory())
    assert not result.boost.available
    assert result.boost.blocker is BoostBlocker.NONE


def test_boost_end_uses_hysteresis_and_stop_delay() -> None:
    params = boost_params(filter_tau=timedelta(minutes=1))
    memory = EngineMemory(
        pdc_on=True,
        boost_active=True,
        boost_zones=frozenset({"living"}),
        ema_kw=1.3,
        ema_time=NOW - MIN,
    )
    # surplus 1.3 kW (grid +0.05, pump on): below 1.5 but above 1.5 - 0.3
    result = run_boost_cycles(params, memory, 20, grid_kw=0.05)
    assert result.boost.active
    assert result.memory.below_since is None
    # surplus 0.85 kW < 1.2: ends after 10 minutes
    result = run_boost_cycles(
        params, result.memory, 10, grid_kw=0.5, start=NOW + 20 * MIN
    )
    assert result.boost.active
    result = run_boost_cycles(
        params, result.memory, 1, grid_kw=0.5, start=NOW + 30 * MIN
    )
    assert not result.boost.active
    ended = [e for e in result.events if e.type is EventType.BOOST_ENDED]
    assert len(ended) == 1


def test_short_grid_gap_does_not_end_boost() -> None:
    params = boost_params()
    memory = EngineMemory(
        pdc_on=True, boost_active=True, ema_kw=3.0, ema_time=NOW - MIN
    )
    result = run_boost_cycles(params, memory, 3, grid_kw=None)
    assert result.boost.active
    result = run_boost_cycles(
        params, result.memory, 1, grid_kw=-3.0, start=NOW + 3 * MIN
    )
    assert result.boost.active
    assert result.memory.below_since is None
    # A gap longer than the stop delay ends the boost
    result = run_boost_cycles(
        params, result.memory, 11, grid_kw=None, start=NOW + 4 * MIN
    )
    assert not result.boost.active


def test_boost_zone_hysteresis() -> None:
    params = boost_params()
    memory = EngineMemory(
        pdc_on=True, boost_active=True, ema_kw=3.0, ema_time=NOW - MIN
    )

    def cycle(mem, t, minute):
        state = make_state(
            {"living": zone(t=t, sp=21.0, out=True), "kitchen": zone(t=24.5)},
            now=NOW + minute * MIN,
            grid_kw=-3.0,
        )
        return decide(state, params, mem)

    result = cycle(memory, 23.0, 0)
    assert result.zones["living"].reasons == (ForceReason.BOOST,)
    assert not result.zones["kitchen"].forced  # already above Tboost
    result = cycle(result.memory, 24.0, 1)  # reaches Tboost: exits
    assert not result.zones["living"].forced
    result = cycle(result.memory, 23.6, 2)  # 23.6 >= 24 - 0.5: stays out
    assert not result.zones["living"].forced
    result = cycle(result.memory, 23.4, 3)  # below Tboost - delta: re-enters
    assert result.zones["living"].forced
    assert result.boost.zones == ("living",)


def test_boost_orders_by_boost_distance() -> None:
    params = boost_params()
    memory = EngineMemory(
        pdc_on=True, boost_active=True, ema_kw=3.0, ema_time=NOW - MIN
    )
    state = make_state(
        {
            "living": zone(t=22.0, sp=21.0),  # boost distance 2.0
            "kitchen": zone(t=20.5, sp=21.0),  # boost distance 3.5
        },
        grid_kw=-3.0,
    )
    result = decide(state, params, memory)
    assert turned_on(result) == ["kitchen", "living"]


def test_boost_with_pump_off_starts_run_with_min_run() -> None:
    """A run started by the boost still respects the minimum run (4.5)."""
    params = boost_params(boost_start_delay=timedelta(0))
    zones = {"living": zone(t=21.0), "kitchen": zone(t=25.0)}
    result = decide(
        make_state(
            zones, pdc_on=False, grid_kw=-3.0, time_to_sunset=timedelta(hours=4)
        ),
        params,
        EngineMemory(pdc_on=False),
    )
    assert turned_on(result) == ["living"]
    # The valve opens, the pump starts; the zone output is now on
    zones = {"living": zone(t=21.0, out=True), "kitchen": zone(t=25.0)}
    result = decide(
        make_state(zones, now=NOW + MIN, grid_kw=-3.0), params, result.memory
    )
    assert result.memory.run_zones == {"living"}
    # Living reaches Tboost and the surplus is gone: min run keeps it forced
    zones = {"living": zone(t=24.0, out=True), "kitchen": zone(t=25.0)}
    result = run_boost_cycles(
        params, result.memory, 25, grid_kw=2.0, start=NOW + 2 * MIN, zones=zones
    )
    assert not result.boost.active
    assert ForceReason.MIN_RUN in result.zones["living"].reasons


# ---------------------------------------------------------------------------
# 4.7 Attic and 4.8 system state
# ---------------------------------------------------------------------------


def test_attic_counts_for_run_but_is_never_forced() -> None:
    state = make_state(
        {"living": zone(), "kitchen": zone()}, attic=AtticState(request=True)
    )
    result = decide(state, make_params(), EngineMemory(pdc_on=False))
    assert result.memory.attic_in_run
    assert result.min_run_active
    assert result.system_state is SystemState.DEMAND
    assert not result.commands


def test_system_state_priority() -> None:
    params = boost_params()
    memory = running_memory(
        started=NOW - 5 * MIN,
        run_zones={"living"},
        boost_active=True,
        ema_kw=3.0,
        ema_time=NOW - MIN,
    )
    zones = {"living": zone(t=21.5), "kitchen": zone(r=True, t=18.0)}
    # Boost beats min run
    result = decide(make_state(zones, grid_kw=-3.0), params, memory)
    assert result.system_state is SystemState.BOOST
    # Error beats boost
    faulty = {**zones, "kitchen": zone(r=True, t=18.0, status_text="ERRORE VALVOLE")}
    result = decide(make_state(faulty, grid_kw=-3.0), params, memory)
    assert result.system_state is SystemState.ERROR
    # Without boost: min run
    result = decide(make_state(zones), make_params(), memory)
    assert result.system_state is SystemState.MIN_RUN
    # Pump off, nothing else
    off = make_state({"living": zone(), "kitchen": zone()}, pdc_on=False)
    assert decide(off, make_params(), EngineMemory()).system_state is SystemState.OFF

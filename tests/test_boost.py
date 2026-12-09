"""Tests for the PV boost inputs and entities (Phase 5)."""

from collections.abc import Iterator
from datetime import datetime, timedelta
import logging
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.multizone_heating.config_flow import ENERGY_SCHEMA
from custom_components.multizone_heating.const import (
    CONF_GRID_INVERT,
    CONF_GRID_SENSOR,
    CONF_WEATHER,
    DOMAIN,
    SUBENTRY_ZONE,
)
from custom_components.multizone_heating.controller import (
    MultizoneHeatingController,
    next_hour_cloud_coverage,
)
from custom_components.multizone_heating.engine import (
    BoostBlocker,
    CheckResult,
    ForceReason,
)

from .conftest import BASE_OPTIONS, VALVE_ACTUATOR, zone_input
from .test_controller import set_zone, store, zone_id

GRID = "sensor.grid_power"
WEATHER = "weather.home"
NOW = datetime(2026, 12, 7, 10, 5, tzinfo=dt_util.UTC)
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_entry(**options: Any) -> MockConfigEntry:
    """Main entry with two zones and the grid sensor."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Multizone Heating",
        data={},
        options={**BASE_OPTIONS, CONF_GRID_SENSOR: GRID, **options},
        subentries_data=[
            {
                "subentry_type": SUBENTRY_ZONE,
                "title": f"Zone {index}",
                "data": zone_input(index),
                "unique_id": f"climate.zone_{index}",
            }
            for index in (1, 2)
        ],
    )


def forecast(*hours_and_clouds: tuple[int, Any], start: datetime) -> list[dict]:
    """Hourly forecast entries starting at ``start`` (full hour)."""
    return [
        {"datetime": (start + hour * HOUR).isoformat(), "cloud_coverage": clouds}
        for hour, clouds in hours_and_clouds
    ]


class FakeWeather:
    """``weather.get_forecasts`` with a response that can change."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.calls: list[ServiceCall] = []
        self.forecast: list[dict] = []
        self.error: Exception | None = None
        hass.states.async_set(WEATHER, "sunny", {"supported_features": 2})
        hass.services.async_register(
            "weather",
            "get_forecasts",
            self._handle,
            supports_response=SupportsResponse.ONLY,
        )

    def _handle(self, call: ServiceCall) -> ServiceResponse:
        self.calls.append(call)
        if self.error is not None:
            raise self.error
        return {WEATHER: {"forecast": list(self.forecast)}}


def set_sun(hass: HomeAssistant, until_sunset: timedelta | None) -> None:
    """``sun.sun`` above the horizon (sunset in ``until_sunset``) or below."""
    if until_sunset is None:
        hass.states.async_set(
            "sun.sun",
            "below_horizon",
            {"next_setting": (dt_util.utcnow() + 20 * HOUR).isoformat()},
        )
    else:
        hass.states.async_set(
            "sun.sun",
            "above_horizon",
            {"next_setting": (dt_util.utcnow() + until_sunset).isoformat()},
        )


def set_grid(hass: HomeAssistant, value: Any, unit: str | None = "W") -> None:
    attributes = {"unit_of_measurement": unit} if unit is not None else {}
    hass.states.async_set(GRID, str(value), attributes)


async def setup(
    hass: HomeAssistant, entry: MockConfigEntry
) -> MultizoneHeatingController:
    if entry.entry_id not in hass.config_entries.async_entry_ids():
        entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data.controller


async def cycle(
    hass: HomeAssistant,
    controller: MultizoneHeatingController,
    freezer: FrozenDateTimeFactory | None = None,
    minutes: int = 0,
) -> None:
    """Advance the time (optional) and run one cycle."""
    if freezer is not None and minutes:
        freezer.tick(minutes * MINUTE)
    await controller.async_refresh()
    await hass.async_block_till_done()


def prepare_house(hass: HomeAssistant) -> None:
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=21.0, sp=21.0)
    set_zone(hass, 2, t=25.0, sp=21.0)  # above Tboost (24): never boosted


@pytest.fixture
def no_platforms() -> Iterator[None]:
    with patch("custom_components.multizone_heating.PLATFORMS", []):
        yield


@pytest.fixture
def weather(hass: HomeAssistant) -> FakeWeather:
    return FakeWeather(hass)


# ---------------------------------------------------------------------------
# Next hour cloud coverage (REQUIREMENTS 10.11)
# ---------------------------------------------------------------------------


def test_next_hour_cloud_coverage_takes_the_highest_overlapping() -> None:
    hour = NOW.replace(minute=0)
    entries = forecast((-1, 100), (0, 40), (1, 80), (2, 100), start=hour)
    # 10:05 -> forecasts of 10:00 and 11:00
    assert next_hour_cloud_coverage(entries, NOW) == 80
    # 10:00 sharp -> only the forecast of 10:00
    assert next_hour_cloud_coverage(entries, hour) == 40


def test_next_hour_cloud_coverage_missing_or_invalid_data() -> None:
    hour = NOW.replace(minute=0)
    assert next_hour_cloud_coverage([], NOW) is None
    assert (
        next_hour_cloud_coverage(forecast((0, None), (1, "x"), start=hour), NOW) is None
    )
    # Only the valid one counts
    entries = [*forecast((0, None), start=hour), *forecast((1, 30), start=hour)]
    assert next_hour_cloud_coverage(entries, NOW) == 30
    # Invalid entries are skipped
    assert next_hour_cloud_coverage([None, {"datetime": "bad"}], NOW) is None
    # Naive datetimes are local time of Home Assistant
    local = dt_util.as_local(NOW).replace(minute=0, tzinfo=None)
    entries = [{"datetime": local.isoformat(), "cloud_coverage": 55}]
    assert next_hour_cloud_coverage(entries, NOW) == 55


# ---------------------------------------------------------------------------
# Grid exchange
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "unit", "invert", "expected"),
    [
        (-2500, "W", False, -2.5),
        (-2.5, "kW", False, -2.5),
        (2500, "W", True, -2.5),
        (1200, "W", False, 1.2),
        ("abc", "W", False, None),
        (STATE_UNAVAILABLE, "W", False, None),
    ],
)
async def test_grid_reading_and_conversion(
    hass: HomeAssistant,
    no_platforms: None,
    weather: FakeWeather,
    value: Any,
    unit: str,
    invert: bool,
    expected: float | None,
) -> None:
    prepare_house(hass)
    set_sun(hass, 4 * HOUR)
    set_grid(hass, value, unit)
    controller = await setup(hass, make_entry(**{CONF_GRID_INVERT: invert}))

    assert controller.data is not None
    assert controller.data.state.grid_kw == (
        pytest.approx(expected) if expected is not None else None
    )
    if expected is None:
        anomalies = {a.type.value for a in controller.data.decisions.anomalies}
        assert "grid_unavailable" in anomalies


async def test_grid_invalid_unit_warns_once(
    hass: HomeAssistant,
    no_platforms: None,
    weather: FakeWeather,
    caplog: pytest.LogCaptureFixture,
) -> None:
    prepare_house(hass)
    set_sun(hass, 4 * HOUR)
    set_grid(hass, 2500, "Wh")
    controller = await setup(hass, make_entry())
    await cycle(hass, controller)

    assert controller.data.state.grid_kw is None
    assert caplog.text.count("has unit 'Wh'") == 1

    set_grid(hass, 2500, "W")
    await cycle(hass, controller)
    assert controller.data.state.grid_kw == pytest.approx(2.5)
    assert "Boost input grid available again" in caplog.text


# ---------------------------------------------------------------------------
# Sunset (REQUIREMENTS 10.12)
# ---------------------------------------------------------------------------


async def test_sunset_reading_night_and_missing_sun(
    hass: HomeAssistant,
    no_platforms: None,
    weather: FakeWeather,
    caplog: pytest.LogCaptureFixture,
) -> None:
    prepare_house(hass)
    set_grid(hass, -3000)
    set_sun(hass, 3 * HOUR)
    controller = await setup(hass, make_entry())
    sunset = controller.data.state.time_to_sunset
    assert sunset is not None
    assert abs(sunset - 3 * HOUR) < MINUTE
    assert controller.data.decisions.boost.sunset_check is CheckResult.PASSED

    # Night: zero, the check fails (only photovoltaics)
    set_sun(hass, None)
    await cycle(hass, controller)
    assert controller.data.state.time_to_sunset == timedelta(0)
    assert controller.data.decisions.boost.sunset_check is CheckResult.FAILED
    assert controller.data.decisions.boost.blocker is BoostBlocker.SUNSET

    # sun.sun removed: no data, check ignored, warned once
    hass.states.async_remove("sun.sun")
    await cycle(hass, controller)
    await cycle(hass, controller)
    assert controller.data.state.time_to_sunset is None
    assert controller.data.decisions.boost.sunset_check is CheckResult.NO_DATA
    assert caplog.text.count("sun.sun not available") == 1

    set_sun(hass, 3 * HOUR)
    await cycle(hass, controller)
    assert "Boost input sunset available again" in caplog.text


# ---------------------------------------------------------------------------
# Weather (REQUIREMENTS 4.5, 10.11)
# ---------------------------------------------------------------------------


async def test_weather_forecast_cached_and_not_read_at_night(
    hass: HomeAssistant,
    no_platforms: None,
    weather: FakeWeather,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(NOW)
    hour = NOW.replace(minute=0)
    weather.forecast = forecast((0, 20), (1, 50), (2, 100), start=hour)
    prepare_house(hass)
    set_grid(hass, -3000)
    set_sun(hass, 4 * HOUR)
    controller = await setup(hass, make_entry())

    assert len(weather.calls) == 1
    assert weather.calls[0].data == {"entity_id": WEATHER, "type": "hourly"}
    assert controller.data.state.cloud_coverage == 50
    assert controller.data.decisions.boost.cloud_check is CheckResult.PASSED

    # Within 15 minutes: cached forecast, selection follows the time
    for _ in range(14):
        await cycle(hass, controller, freezer, 1)
    assert len(weather.calls) == 1
    weather.forecast = forecast((0, 20), (1, 90), start=hour)
    await cycle(hass, controller, freezer, 1)  # 15 minutes: fetched again
    assert len(weather.calls) == 2
    assert controller.data.state.cloud_coverage == 90
    assert controller.data.decisions.boost.cloud_check is CheckResult.FAILED

    # Night: no call
    set_sun(hass, None)
    await cycle(hass, controller, freezer, 30)
    assert len(weather.calls) == 2
    assert controller.data.state.cloud_coverage is None


async def test_weather_errors_mean_no_data(
    hass: HomeAssistant,
    no_platforms: None,
    weather: FakeWeather,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    freezer.move_to(NOW)
    weather.error = HomeAssistantError("no hourly forecast")
    prepare_house(hass)
    set_grid(hass, -3000)
    set_sun(hass, 4 * HOUR)
    controller = await setup(hass, make_entry())

    assert controller.data.state.cloud_coverage is None
    assert controller.data.decisions.boost.cloud_check is CheckResult.NO_DATA
    assert caplog.text.count("hourly forecast of weather.home not available") == 1
    # The failed call is not repeated every cycle
    await cycle(hass, controller, freezer, 1)
    assert len(weather.calls) == 1

    # Forecast without cloud coverage: still no data
    weather.error = None
    weather.forecast = forecast((0, None), (1, None), start=NOW.replace(minute=0))
    await cycle(hass, controller, freezer, 15)
    assert len(weather.calls) == 2
    assert controller.data.decisions.boost.cloud_check is CheckResult.NO_DATA
    assert "has no cloud coverage for the next hour" in caplog.text

    # Weather entity unavailable: no call
    hass.states.async_set(WEATHER, STATE_UNAVAILABLE)
    await cycle(hass, controller, freezer, 15)
    assert len(weather.calls) == 2
    assert "weather.home not available, cloud check ignored" in caplog.text


async def test_no_weather_configured(
    hass: HomeAssistant, no_platforms: None, weather: FakeWeather
) -> None:
    prepare_house(hass)
    set_grid(hass, -3000)
    set_sun(hass, 4 * HOUR)
    controller = await setup(hass, make_entry(**{CONF_WEATHER: None}))
    assert not controller.config.params.use_weather
    assert not weather.calls
    assert controller.data.decisions.boost.cloud_check is CheckResult.DISABLED


async def test_boost_disabled_without_grid_sensor_reads_nothing(
    hass: HomeAssistant, no_platforms: None, weather: FakeWeather
) -> None:
    prepare_house(hass)
    set_sun(hass, 4 * HOUR)
    controller = await setup(hass, make_entry(**{CONF_GRID_SENSOR: None}))
    assert not controller.config.params.boost_enabled
    assert not weather.calls
    assert controller.data.state.grid_kw is None
    assert controller.data.decisions.boost.sunset_check is CheckResult.DISABLED


# ---------------------------------------------------------------------------
# Full path with entities
# ---------------------------------------------------------------------------


def global_entity(hass: HomeAssistant, entry: MockConfigEntry, platform: str, key: str):
    result = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    )
    assert result is not None, key
    return result


def applied_setpoint_entity(
    hass: HomeAssistant, entry: MockConfigEntry, index: int
) -> str:
    result = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{zone_id(entry, index)}_applied_setpoint"
    )
    assert result is not None, index
    return result


async def test_boost_start_and_end_with_entities(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    weather: FakeWeather,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Surplus rises: boost after 5 min; surplus drops: ends after 10 min."""
    caplog.set_level(logging.INFO)
    freezer.move_to(NOW)
    weather.forecast = forecast((0, 10), (1, 10), (2, 10), start=NOW.replace(minute=0))
    entry = make_entry()
    entry.add_to_hass(hass)
    store(hass_storage, entry, control_active=False)
    prepare_house(hass)
    set_sun(hass, 5 * HOUR)
    set_grid(hass, 300)  # importing: no surplus
    controller = await setup(hass, entry)

    active = global_entity(hass, entry, "binary_sensor", "boost_active")
    available = global_entity(hass, entry, "binary_sensor", "boost_available")
    surplus = global_entity(hass, entry, "sensor", "filtered_surplus")
    registry = er.async_get(hass)
    assert registry.async_get(available).entity_category is er.EntityCategory.DIAGNOSTIC

    assert hass.states.get(active).state == STATE_OFF
    state = hass.states.get(available)
    assert state.state == STATE_OFF
    assert state.attributes["blocker"] == "low_surplus"
    assert state.attributes["sunset_check"] == "passed"
    assert state.attributes["cloud_check"] == "passed"
    assert state.attributes["start_delay_remaining"] is None
    # Importing 0.3 kW: saturated at 0, never negative (10.32)
    assert float(hass.states.get(surplus).state) == 0.0

    # Strong export: the filtered surplus rises above 1.5 kW in a few minutes
    set_grid(hass, -4000)
    minutes = 0
    while hass.states.get(available).state != STATE_ON:
        await cycle(hass, controller, freezer, 1)
        minutes += 1
        assert minutes < 30
    assert hass.states.get(active).state == STATE_OFF
    assert hass.states.get(available).attributes["start_delay_remaining"] == 5
    assert hass.states.get(available).attributes["blocker"] == "none"

    for _ in range(4):
        await cycle(hass, controller, freezer, 1)
    assert hass.states.get(active).state == STATE_OFF
    await cycle(hass, controller, freezer, 1)  # 5 minutes sustained

    state = hass.states.get(active)
    assert state.state == STATE_ON
    assert state.attributes["zones"] == ["Zone 1"]  # zone 2 above Tboost
    assert state.attributes["surplus"] == pytest.approx(4.0)
    assert hass.states.get(available).state == STATE_ON
    assert float(hass.states.get(surplus).state) >= 1.5
    decisions = controller.data.decisions
    assert decisions.zones[zone_id(entry, 1)].reasons == (ForceReason.BOOST,)
    assert decisions.system_state.value == "boost"
    # Applied setpoint, also with Control active off (10.33): zone 1 heats
    # towards Tboost, zone 2 (above Tboost, not boosted) its thermostat
    applied1 = hass.states.get(applied_setpoint_entity(hass, entry, 1))
    assert float(applied1.state) == pytest.approx(24.0)
    assert applied1.attributes["source"] == "boost"
    applied2 = hass.states.get(applied_setpoint_entity(hass, entry, 2))
    assert float(applied2.state) == pytest.approx(21.0)
    assert applied2.attributes["source"] == "thermostat"
    assert "Boost started: filtered surplus" in caplog.text
    assert "zones: Zone 1" in caplog.text

    # The valve opens and the heat pump starts (zone 1 output on, as if
    # commanded); then the surplus is gone (grid import 1 kW)
    set_zone(hass, 1, t=21.0, sp=21.0, output=True)
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    set_grid(hass, 1000)
    minutes = 0
    while hass.states.get(active).state == STATE_ON:
        await cycle(hass, controller, freezer, 1)
        minutes += 1
        assert minutes < 60
        # Answer A: available while the boost is active
        if hass.states.get(active).state == STATE_ON:
            assert hass.states.get(available).state == STATE_ON
    assert hass.states.get(available).state == STATE_OFF
    assert hass.states.get(available).attributes["blocker"] == "low_surplus"
    assert "Boost ended: filtered surplus" in caplog.text
    # The run started by the boost keeps the minimum run (4.5)
    assert ForceReason.MIN_RUN in (
        controller.data.decisions.zones[zone_id(entry, 1)].reasons
    )
    # Boost over: back to the thermostat setpoint
    applied1 = hass.states.get(applied_setpoint_entity(hass, entry, 1))
    assert float(applied1.state) == pytest.approx(21.0)
    assert applied1.attributes["source"] == "thermostat"


@pytest.mark.parametrize(
    ("until_sunset", "clouds", "blocker", "message"),
    [
        (
            30 * MINUTE,
            10,
            BoostBlocker.SUNSET,
            "sunset in 30 min < minimum run 60 min",
        ),
        (5 * HOUR, 85, BoostBlocker.CLOUDS, "clouds 85 % > 70 %"),
    ],
)
async def test_boost_start_blocked_with_pump_off(
    hass: HomeAssistant,
    no_platforms: None,
    weather: FakeWeather,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    until_sunset: timedelta,
    clouds: int,
    blocker: BoostBlocker,
    message: str,
) -> None:
    caplog.set_level(logging.INFO)
    freezer.move_to(NOW)
    weather.forecast = forecast((0, clouds), (1, clouds), start=NOW.replace(minute=0))
    prepare_house(hass)
    set_sun(hass, until_sunset)
    set_grid(hass, -4000)
    controller = await setup(hass, make_entry())

    for _ in range(20):
        freezer.tick(MINUTE)
        set_sun(hass, until_sunset)  # keep the same distance from the sunset
        await cycle(hass, controller)
    boost = controller.data.decisions.boost
    assert not boost.active
    assert not boost.available
    assert boost.blocker is blocker
    assert boost.start_delay_remaining == timedelta(0)
    assert caplog.text.count("Boost start postponed") == 1
    assert message in caplog.text

    # The heat pump starts for another reason: the checks no longer block
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    await cycle(hass, controller, freezer, 1)
    assert controller.data.decisions.boost.active


# ---------------------------------------------------------------------------
# Config flow: weather selector
# ---------------------------------------------------------------------------


def test_weather_selector_lists_only_hourly_forecasts() -> None:
    selector = next(
        value for key, value in ENERGY_SCHEMA.schema.items() if key == CONF_WEATHER
    )
    config = selector.serialize()["selector"]["entity"]
    # The feature name is resolved to its flag: FORECAST_HOURLY = 2
    assert config["filter"] == [{"domain": ["weather"], "supported_features": [2]}]

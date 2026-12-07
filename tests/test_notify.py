"""Tests for the notifications (Phase 7): targets, texts, switches, repeat."""

from dataclasses import replace
from datetime import timedelta
import logging
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.multizone_heating.const import (
    CONF_NOTIFY_ENTITIES,
    CONF_NOTIFY_REPEAT,
    CONF_NOTIFY_SERVICES,
    DOMAIN,
    SUBENTRY_ZONE,
)
from custom_components.multizone_heating.engine import (
    EngineEvent,
    EventType,
    SystemState,
)
from custom_components.multizone_heating.notify import Notifier, format_number
from custom_components.multizone_heating.storage import (
    SWITCH_NOTIFICATIONS,
    SWITCH_NOTIFY_ANOMALIES,
    SWITCH_NOTIFY_SYSTEM_STATE,
    storage_key,
)

from .conftest import BASE_OPTIONS, VALVE_ACTUATOR, zone_input

MINUTE = timedelta(minutes=1)
SERVICE = "notify.mobile_app_phone"
NOTIFY_ENTITY = "notify.kitchen_display"


def make_entry(**options: Any) -> MockConfigEntry:
    """Main entry with two zones and both kinds of notify targets."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Multizone Heating",
        data={},
        options={
            **BASE_OPTIONS,
            CONF_NOTIFY_SERVICES: [SERVICE],
            CONF_NOTIFY_ENTITIES: [NOTIFY_ENTITY],
            **options,
        },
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


@pytest.fixture
def entry() -> MockConfigEntry:
    return make_entry()


@pytest.fixture
def phone(hass: HomeAssistant) -> list[ServiceCall]:
    return async_mock_service(hass, "notify", "mobile_app_phone")


@pytest.fixture(autouse=True)
def send_message(hass: HomeAssistant) -> list[ServiceCall]:
    return async_mock_service(hass, "notify", "send_message")


def set_zone(
    hass: HomeAssistant,
    index: int,
    *,
    t: float = 20.0,
    sp: float = 21.0,
    request: bool = False,
    valve: bool = False,
) -> None:
    hass.states.async_set(
        f"climate.zone_{index}",
        "heat",
        {"current_temperature": t, "temperature": sp},
    )
    hass.states.async_set(
        f"binary_sensor.zone_{index}_input", STATE_ON if request else STATE_OFF
    )
    hass.states.async_set(f"switch.zone_{index}_output", STATE_OFF)
    hass.states.async_set(
        f"binary_sensor.zone_{index}_valve", STATE_ON if valve else STATE_OFF
    )


async def settle(hass: HomeAssistant) -> None:
    """Wait for the cycle and for the notification background task."""
    await hass.async_block_till_done(wait_background_tasks=True)


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def tick(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    step: timedelta = MINUTE,
) -> None:
    freezer.tick(step)
    await entry.runtime_data.controller.async_refresh()
    await settle(hass)


def zone_id(entry: MockConfigEntry, index: int) -> str:
    return next(
        sid for sid, sub in entry.subentries.items() if sub.title == f"Zone {index}"
    )


def with_title(calls: list[ServiceCall], title: str) -> list[str]:
    return [call.data["message"] for call in calls if call.data["title"] == title]


async def test_anomalies_grouped_italian_both_targets(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    phone: list[ServiceCall],
    send_message: list[ServiceCall],
) -> None:
    """New anomalies of a cycle -> one message per target, in Italian."""
    hass.config.language = "it"
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=14.0)  # below Tmin 15
    set_zone(hass, 2)
    hass.states.async_set("climate.zone_2", STATE_UNAVAILABLE)

    await setup(hass, entry)

    expected = (
        "• Zone 1: temperatura 14,0 °C sotto la minima di 15,0 °C.\n"
        "• Zone 2: entità non disponibili (climate.zone_2), la zona è esclusa."
    )
    assert len(phone) == 1
    assert phone[0].data == {"title": "Anomalia riscaldamento", "message": expected}
    assert len(send_message) == 1
    assert send_message[0].data == {
        "title": "Anomalia riscaldamento",
        "message": expected,
        "entity_id": [NOTIFY_ENTITY],
    }


async def test_repeat_interval_survives_reload(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    phone: list[ServiceCall],
    send_message: list[ServiceCall],
) -> None:
    """Same anomaly: not again before the interval, not after a reload."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=14.0)
    set_zone(hass, 2)
    await setup(hass, entry)
    assert len(phone) == 1
    assert phone[0].data["message"] == (
        "• Zone 1: temperature 14.0 °C below the minimum of 15.0 °C."
    )
    stored = hass_storage[storage_key(entry.entry_id)]["data"]["notifications"]
    assert list(stored["sent"]) == [f"low_temperature:{zone_id(entry, 1)}"]

    # Disappears and comes back within the interval: not notified again
    set_zone(hass, 1, t=16.0)
    await tick(hass, entry, freezer, timedelta(minutes=5))
    set_zone(hass, 1, t=14.0)
    await tick(hass, entry, freezer, timedelta(minutes=5))
    assert len(phone) == 1

    # A reload (configuration change) does not notify again
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert len(phone) == 1

    # Still active after the interval: reminder
    await tick(hass, entry, freezer, timedelta(minutes=21))
    assert len(phone) == 2
    assert len(send_message) == 2


async def test_switches_block_notifications(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    phone: list[ServiceCall],
) -> None:
    """General and category switches; blocked anomalies are sent later."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)
    controller = entry.runtime_data.controller
    assert phone == []

    await controller.async_set_switch(SWITCH_NOTIFICATIONS, False)
    set_zone(hass, 1, t=14.0)
    await tick(hass, entry, freezer)
    assert phone == []

    await controller.async_set_switch(SWITCH_NOTIFICATIONS, True)
    await controller.async_set_switch(SWITCH_NOTIFY_ANOMALIES, False)
    await tick(hass, entry, freezer)
    assert phone == []

    # Not recorded as sent while blocked: notified as soon as allowed
    await controller.async_set_switch(SWITCH_NOTIFY_ANOMALIES, True)
    await tick(hass, entry, freezer)
    assert len(phone) == 1


async def test_system_state_change(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    phone: list[ServiceCall],
    send_message: list[ServiceCall],
) -> None:
    """Every state change is notified, not the initial state nor a reload."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=19.0)
    set_zone(hass, 2)
    await setup(hass, entry)
    assert phone == []  # first state: no change

    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    set_zone(hass, 1, t=19.0, request=True)
    await tick(hass, entry, freezer)
    assert entry.runtime_data.controller.data.decisions.system_state is (
        SystemState.DEMAND
    )
    assert with_title(phone, "Heating state") == [
        "System state changed from Off to Demand."
    ]

    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert len(phone) == 1

    # Category switch off: the change is not notified (and not later)
    controller = entry.runtime_data.controller
    await controller.async_set_switch(SWITCH_NOTIFY_SYSTEM_STATE, False)
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=19.0)
    await tick(hass, entry, freezer)
    await controller.async_set_switch(SWITCH_NOTIFY_SYSTEM_STATE, True)
    await tick(hass, entry, freezer)
    assert len(with_title(phone, "Heating state")) == 1


async def test_boost_start_and_end(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    phone: list[ServiceCall],
) -> None:
    """Boost start and end with filtered surplus and zones, in Italian."""
    hass.config.language = "it"
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1)
    set_zone(hass, 2)
    await setup(hass, entry)
    controller = entry.runtime_data.controller
    cycle = controller.data
    boost = replace(cycle.decisions.boost, ema_kw=2.5)

    started = replace(
        cycle.decisions,
        boost=boost,
        events=(EngineEvent(EventType.BOOST_STARTED, (zone_id(entry, 1),)),),
    )
    await controller._notifier.async_process(replace(cycle, decisions=started))
    ended = replace(
        cycle.decisions,
        boost=boost,
        events=(EngineEvent(EventType.BOOST_ENDED, ()),),
    )
    await controller._notifier.async_process(replace(cycle, decisions=ended))
    await settle(hass)

    assert with_title(phone, "Boost fotovoltaico") == [
        "Boost avviato: surplus filtrato 2,50 kW. Zone: Zone 1.",
        "Boost terminato: surplus filtrato 2,50 kW. Zone coinvolte: nessuna.",
    ]


async def test_min_run_not_respected_with_cause(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    phone: list[ServiceCall],
) -> None:
    """Heat pump stopped early with control inactive: translated cause."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=19.0)
    set_zone(hass, 2)
    await setup(hass, entry)
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    set_zone(hass, 1, t=19.0, request=True)
    await tick(hass, entry, freezer)
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    await tick(hass, entry, freezer)

    assert with_title(phone, "Heating anomaly") == [
        "• The heat pump stopped before the minimum run time: control inactive, "
        "the zones are not forced."
    ]


async def test_zone_not_heating(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    phone: list[ServiceCall],
) -> None:
    """Forced zone not heating: the limit (60 min without estimate) is shown."""
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=20.9, request=True)  # engages aggregation
    set_zone(hass, 2, t=19.0)  # forced by aggregation
    await setup(hass, entry)
    hass.states.async_set(VALVE_ACTUATOR, STATE_ON)
    hass.states.async_set("binary_sensor.zone_2_valve", STATE_ON)
    await tick(hass, entry, freezer)  # t0
    await tick(hass, entry, freezer, timedelta(minutes=61))

    assert with_title(phone, "Heating anomaly") == [
        "• Zone 2: forced with the valve open and the heat pump on, but the "
        "temperature has not risen within 60 min."
    ]


async def test_send_failure_does_not_stop_other_targets(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    phone: list[ServiceCall],
) -> None:
    """A failing action is logged as ERROR; the others still receive it."""

    async def broken(call: ServiceCall) -> None:
        raise HomeAssistantError("phone offline")

    hass.services.async_register("notify", "broken", broken)
    entry = make_entry(
        **{CONF_NOTIFY_SERVICES: ["notify.broken", SERVICE], CONF_NOTIFY_ENTITIES: []}
    )
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=14.0)
    set_zone(hass, 2)

    await setup(hass, entry)

    assert "Notification to notify.broken failed: phone offline" in caplog.text
    assert len(phone) == 1
    assert entry.runtime_data.controller.last_update_success


async def test_no_targets_only_logs(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    phone: list[ServiceCall],
    send_message: list[ServiceCall],
) -> None:
    """Without targets nothing is called; a DEBUG line is written."""
    caplog.set_level(logging.DEBUG, logger="custom_components.multizone_heating")
    entry = make_entry(**{CONF_NOTIFY_SERVICES: [], CONF_NOTIFY_ENTITIES: []})
    hass.states.async_set(VALVE_ACTUATOR, STATE_OFF)
    set_zone(hass, 1, t=14.0)
    set_zone(hass, 2)

    await setup(hass, entry)

    assert phone == [] and send_message == []
    assert "No notify target configured, not sent: • Zone 1: temperature" in (
        caplog.text
    )


async def test_restore_invalid_data(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Invalid persisted data is ignored."""
    entry.add_to_hass(hass)
    notifier = Notifier(
        hass,
        entry,
        None,  # type: ignore[arg-type]
        lambda _key: True,
        lambda _subject, _today: MINUTE,
    )
    notifier.restore(
        {"sent": {"a": "not a date", "b": 3, "c": "2026-12-07T10:00:00"}, "state": 5}
    )
    assert notifier.as_dict() == {"sent": {}, "state": None}
    notifier.restore({"sent": {"a": "2026-12-07T10:00:00+00:00"}, "state": "boost"})
    assert notifier.as_dict() == {
        "sent": {"a": "2026-12-07T10:00:00+00:00"},
        "state": "boost",
    }
    assert notifier.repeat == timedelta(minutes=BASE_OPTIONS[CONF_NOTIFY_REPEAT])


def test_format_number() -> None:
    assert format_number(14.0, 1, "it") == "14,0"
    assert format_number(2.5, 2, "en") == "2.50"
    assert format_number(60, 0, "en-GB") == "60"

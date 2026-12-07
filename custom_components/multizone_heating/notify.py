"""Notifications: boost, anomalies, system state (REQUIREMENTS 7, phase 7).

Not a notify platform: this module sends notifications through the notify
actions configured by the user (REQUIREMENTS 10.4):

* legacy actions ``notify.<service>`` (``message``, ``title``);
* notify entities, with a single ``notify.send_message`` call (the title is
  shown only by entities supporting ``NotifyEntityFeature.TITLE``).

A notification is sent only when the general "Notifications" switch and the
switch of its category are on. Texts come from the ``common`` section of the
translations, in the language of Home Assistant (en/it, English fallback).

Rules:

* *Boost*: one notification at the start and one at the end, with the filtered
  surplus and the zones involved.
* *Anomalies*: an anomaly is notified when it appears and then again every
  repeat interval while it stays active; the same anomaly (type and zone) is
  never notified twice within the interval, even if it disappears and comes
  back. The anomalies due in the same cycle are grouped in one notification.
  A resolved anomaly is only logged (INFO, by the controller).
* *System state*: at every change. The last notified state and the time of the
  last notification of each anomaly are persisted, so a reload (every
  configuration change) or a restart does not notify again.

Sending runs in a background task tied to the config entry, so a slow target
never delays the control cycle; a failed call is logged as ERROR and does not
stop the other targets.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util
import probatio

from .const import (
    CONF_NOTIFY_ENTITIES,
    CONF_NOTIFY_REPEAT,
    CONF_NOTIFY_SERVICES,
    DEFAULT_NOTIFY_REPEAT_MINUTES,
    DOMAIN,
    LOGGER,
    NOTIFY_ATTR_MESSAGE,
    NOTIFY_ATTR_TITLE,
    NOTIFY_CALL_TIMEOUT,
    NOTIFY_DOMAIN,
    NOTIFY_SERVICE_SEND_MESSAGE,
)
from .engine import Anomaly, AnomalyType, EventType, MinRunCause, SystemState
from .storage import (
    SWITCH_NOTIFICATIONS,
    SWITCH_NOTIFY_ANOMALIES,
    SWITCH_NOTIFY_BOOST,
    SWITCH_NOTIFY_SYSTEM_STATE,
)

if TYPE_CHECKING:
    from . import MultizoneHeatingConfigEntry
    from .controller import ControllerConfig, CycleData

# Keys of the persisted data (storage key "notifications")
KEY_SENT = "sent"
KEY_STATE = "state"

_COMMON = f"component.{DOMAIN}.common."
_STATE_NAMES = f"component.{DOMAIN}.entity.sensor.system_state.state."


@dataclass(frozen=True, slots=True)
class Notification:
    """A notification ready to be sent."""

    category: str  # switch key of the category
    title: str
    message: str


def format_number(value: float, decimals: int, language: str) -> str:
    """Format a number with the decimal separator of the language."""
    text = f"{value:.{decimals}f}"
    return text.replace(".", ",") if language.split("-")[0] == "it" else text


class Notifier:
    """Build and send the notifications of the control cycle."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MultizoneHeatingConfigEntry,
        config: ControllerConfig,
        switch_on: Callable[[str], bool],
        no_heat_timeout: Callable[[str, date], timedelta],
    ) -> None:
        """Initialize the notifier from the entry options."""
        self.hass = hass
        self._entry = entry
        self._config = config
        self._switch_on = switch_on
        self._no_heat_timeout = no_heat_timeout
        options = entry.options
        self.services: tuple[str, ...] = tuple(options.get(CONF_NOTIFY_SERVICES) or ())
        self.entities: tuple[str, ...] = tuple(options.get(CONF_NOTIFY_ENTITIES) or ())
        self.repeat = timedelta(
            minutes=float(
                options.get(CONF_NOTIFY_REPEAT, DEFAULT_NOTIFY_REPEAT_MINUTES)
            )
        )
        self._sent: dict[str, datetime] = {}  # anomaly key -> last notified
        self._last_state: SystemState | None = None

    # -- Persistence --------------------------------------------------------

    def restore(self, data: object) -> None:
        """Restore the persisted data; ignore invalid values."""
        stored = data if isinstance(data, Mapping) else {}
        sent = stored.get(KEY_SENT)
        self._sent = {}
        if isinstance(sent, Mapping):
            for key, raw in sent.items():
                when = dt_util.parse_datetime(raw) if isinstance(raw, str) else None
                if isinstance(key, str) and when is not None and when.tzinfo:
                    self._sent[key] = when
        try:
            self._last_state = SystemState(stored.get(KEY_STATE))
        except ValueError:
            self._last_state = None

    def as_dict(self) -> dict[str, Any]:
        """Return the data to persist."""
        return {
            KEY_SENT: {key: when.isoformat() for key, when in self._sent.items()},
            KEY_STATE: self._last_state.value if self._last_state else None,
        }

    # -- Cycle --------------------------------------------------------------

    def _enabled(self, category: str) -> bool:
        return self._switch_on(SWITCH_NOTIFICATIONS) and self._switch_on(category)

    async def async_process(self, cycle: CycleData) -> list[Notification]:
        """Build the notifications of a cycle and send them in background.

        Return the notifications built (also when there is no target).
        """
        now = cycle.state.now
        state = cycle.decisions.system_state
        previous, self._last_state = self._last_state, state
        state_changed = previous is not None and state != previous

        boost_events = [
            event
            for event in cycle.decisions.events
            if event.type in (EventType.BOOST_STARTED, EventType.BOOST_ENDED)
        ]
        due = self._due_anomalies(cycle.anomalies, now)

        wanted_state = state_changed and self._enabled(SWITCH_NOTIFY_SYSTEM_STATE)
        wanted_boost = bool(boost_events) and self._enabled(SWITCH_NOTIFY_BOOST)
        wanted_anomalies = bool(due) and self._enabled(SWITCH_NOTIFY_ANOMALIES)
        if not (wanted_state or wanted_boost or wanted_anomalies):
            return []

        texts = _Texts(
            self.hass.config.language,
            await async_get_translations(
                self.hass, self.hass.config.language, "common", [DOMAIN]
            ),
            await async_get_translations(
                self.hass, self.hass.config.language, "entity", [DOMAIN]
            ),
        )
        notifications: list[Notification] = []
        if wanted_state and previous is not None:
            notifications.append(
                Notification(
                    SWITCH_NOTIFY_SYSTEM_STATE,
                    texts.common("title_system_state"),
                    texts.common(
                        "system_state_changed",
                        previous=texts.state_name(previous),
                        state=texts.state_name(state),
                    ),
                )
            )
        if wanted_boost:
            for event in boost_events:
                notifications.append(self._boost(texts, cycle, event.type, event.zones))
        if wanted_anomalies:
            for anomaly in due:
                self._sent[anomaly.key] = now
            notifications.append(
                Notification(
                    SWITCH_NOTIFY_ANOMALIES,
                    texts.common("title_anomaly"),
                    "\n".join(
                        f"• {self._describe(texts, cycle, anomaly)}" for anomaly in due
                    ),
                )
            )

        if not (self.services or self.entities):
            LOGGER.debug(
                "No notify target configured, not sent: %s",
                "; ".join(n.message.replace("\n", " ") for n in notifications),
            )
            return notifications
        self._entry.async_create_background_task(
            self.hass,
            self._async_send_all(notifications),
            f"{DOMAIN} notifications",
        )
        return notifications

    def _due_anomalies(
        self, anomalies: tuple[Anomaly, ...], now: datetime
    ) -> list[Anomaly]:
        """Return the anomalies to notify now, one per key.

        Entries older than the repeat interval no longer suppress anything
        and are dropped. Nothing is recorded here: only a notification
        actually built (switches on) counts as sent.
        """
        self._sent = {
            key: when for key, when in self._sent.items() if now - when < self.repeat
        }
        due: dict[str, Anomaly] = {}
        for anomaly in anomalies:
            if anomaly.key in due:
                continue
            if (last := self._sent.get(anomaly.key)) is not None:
                LOGGER.debug(
                    "Notification of %s suppressed: last sent %s, repeat %s",
                    anomaly.key,
                    dt_util.as_local(last).isoformat(timespec="seconds"),
                    self.repeat,
                )
                continue
            due[anomaly.key] = anomaly
        return list(due.values())

    # -- Texts --------------------------------------------------------------

    def _zone_name(self, zone_id: str | None) -> str:
        if zone_id is None:
            return ""
        zone = self._config.zones.get(zone_id)
        return zone.name if zone is not None else zone_id

    def _boost(
        self,
        texts: _Texts,
        cycle: CycleData,
        event: EventType,
        zone_ids: tuple[str, ...],
    ) -> Notification:
        ema = cycle.decisions.boost.ema_kw
        return Notification(
            SWITCH_NOTIFY_BOOST,
            texts.common("title_boost"),
            texts.common(
                "boost_started" if event is EventType.BOOST_STARTED else "boost_ended",
                surplus=texts.number(ema, 2) if ema is not None else "-",
                zones=", ".join(self._zone_name(z) for z in zone_ids)
                or texts.common("no_zones"),
            ),
        )

    def _describe(self, texts: _Texts, cycle: CycleData, anomaly: Anomaly) -> str:
        """Return the translated line of an anomaly."""
        key = f"anomaly_{anomaly.type.value}"
        zone_id = anomaly.zone_id
        zone = self._config.zones.get(zone_id) if zone_id is not None else None
        reading = cycle.state.zones.get(zone_id) if zone_id is not None else None
        name = self._zone_name(zone_id)
        match anomaly.type:
            case AnomalyType.VALVE_ACTUATOR_UNAVAILABLE:
                return texts.common(key, entity=self._config.valve_actuator)
            case AnomalyType.ZONE_UNAVAILABLE if zone is not None:
                missing: list[str] = []
                if reading is None or (
                    reading.temperature is None or reading.setpoint is None
                ):
                    missing.append(zone.climate)
                if reading is None or reading.request is None:
                    missing.append(zone.input)
                if reading is None or reading.output_on is None:
                    missing.append(zone.output)
                return texts.common(key, zone=name, entities=", ".join(missing))
            case AnomalyType.ATTIC_UNAVAILABLE if self._config.attic is not None:
                return texts.common(
                    key,
                    zone=self._config.attic.name,
                    entity=self._config.attic.limit_switch,
                )
            case AnomalyType.GRID_UNAVAILABLE:
                return texts.common(key, entity=self._config.grid_sensor or "-")
            case AnomalyType.VALVE_FAULT:
                return texts.common(key, zone=name, status=anomaly.detail or "")
            case AnomalyType.LOW_TEMPERATURE | AnomalyType.TMAX_REACHED if (
                zone is not None
                and reading is not None
                and reading.temperature is not None
            ):
                return texts.common(
                    key,
                    zone=name,
                    temperature=texts.number(reading.temperature, 1),
                    tmin=texts.number(zone.params.tmin, 1),
                    tmax=texts.number(zone.params.tmax, 1),
                )
            case AnomalyType.MIN_RUN_NOT_RESPECTED:
                try:
                    cause = MinRunCause(anomaly.detail)
                except ValueError:
                    cause = MinRunCause.UNKNOWN
                return texts.common(
                    key, cause=texts.common(f"min_run_cause_{cause.value}")
                )
            case AnomalyType.ZONE_NOT_HEATING if zone_id is not None:
                limit = self._no_heat_timeout(zone_id, cycle.state.today)
                return texts.common(
                    key,
                    zone=name,
                    minutes=texts.number(limit.total_seconds() / 60, 0),
                )
            case AnomalyType.ALL_ZONES_UNAVAILABLE:
                return texts.common(key)
        # Unexpected combination (e.g. a zone removed meanwhile): generic line
        return texts.common(
            "anomaly_generic",
            anomaly=anomaly.type.value,
            zone=name or "-",
            detail=anomaly.detail or "-",
        )

    # -- Sending ------------------------------------------------------------

    async def _async_send_all(self, notifications: list[Notification]) -> None:
        for notification in notifications:
            await self._async_send(notification)

    async def _async_send(self, notification: Notification) -> None:
        """Send one notification to every target."""
        data = {
            NOTIFY_ATTR_TITLE: notification.title,
            NOTIFY_ATTR_MESSAGE: notification.message,
        }
        for service in self.services:
            _domain, _, name = service.partition(".")
            await self._async_call(service, name, data)
        if self.entities:
            await self._async_call(
                ", ".join(self.entities),
                NOTIFY_SERVICE_SEND_MESSAGE,
                {**data, ATTR_ENTITY_ID: list(self.entities)},
            )
        LOGGER.debug(
            "Notification sent (%s): %s",
            notification.category,
            notification.message.replace("\n", " "),
        )

    async def _async_call(
        self, target: str, service: str, data: dict[str, Any]
    ) -> None:
        """Call a notify action; log and swallow errors (other targets go on)."""
        try:
            async with asyncio.timeout(NOTIFY_CALL_TIMEOUT):
                await self.hass.services.async_call(
                    NOTIFY_DOMAIN, service, data, blocking=True
                )
        except (HomeAssistantError, TimeoutError, probatio.Invalid) as err:
            LOGGER.error(
                "Notification to %s failed: %s", target, err or type(err).__name__
            )


class _Texts:
    """Translated texts of one notification batch."""

    def __init__(
        self, language: str, common: Mapping[str, str], entity: Mapping[str, str]
    ) -> None:
        self.language = language
        self._common = common
        self._entity = entity

    def common(self, key: str, **placeholders: str) -> str:
        """Return a ``common`` text with its placeholders replaced."""
        template = self._common.get(f"{_COMMON}{key}")
        if template is None:
            LOGGER.warning("Missing notification text %s", key)
            return f"{key} {placeholders}" if placeholders else key
        try:
            return template.format(**placeholders)
        except (KeyError, IndexError, ValueError):
            LOGGER.warning("Invalid notification text %s: %r", key, template)
            return f"{template} {placeholders}"

    def state_name(self, state: SystemState) -> str:
        """Return the translated name of a system state (sensor translation)."""
        return self._entity.get(f"{_STATE_NAMES}{state.value}", state.value)

    def number(self, value: float, decimals: int) -> str:
        """Format a number for the language."""
        return format_number(value, decimals, self.language)

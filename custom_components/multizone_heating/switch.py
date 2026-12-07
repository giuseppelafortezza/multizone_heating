"""Configuration switches (REQUIREMENTS 7, phase 4).

"Control active" and the notification switches (general, boost, anomalies,
system state). Their state lives in the controller and is persisted in the
integration ``Store``, so it is restored at every restart; the notifications
(phase 7) read it directly from the controller.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.switch import (
    DOMAIN as SWITCH_DOMAIN,
    SwitchEntity,
    SwitchEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MultizoneHeatingConfigEntry
from .controller import MultizoneHeatingController
from .entity import MultizoneHeatingEntity
from .storage import (
    SWITCH_NOTIFICATIONS,
    SWITCH_NOTIFY_ANOMALIES,
    SWITCH_NOTIFY_BOOST,
    SWITCH_NOTIFY_SYSTEM_STATE,
)

# Switches only write the controller state: no parallel update limit needed
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class MultizoneSwitchDescription(SwitchEntityDescription):
    """Description of a configuration switch."""

    is_on_fn: Callable[[MultizoneHeatingController], bool]
    set_fn: Callable[[MultizoneHeatingController, bool], Awaitable[None]]


def _notification_switch(key: str) -> MultizoneSwitchDescription:
    """Return the description of a notification switch stored by the controller."""
    return MultizoneSwitchDescription(
        key=key,
        translation_key=key,
        entity_category=EntityCategory.CONFIG,
        is_on_fn=lambda controller: controller.switch_on(key),
        set_fn=lambda controller, on: controller.async_set_switch(key, on),
    )


SWITCHES: tuple[MultizoneSwitchDescription, ...] = (
    MultizoneSwitchDescription(
        key="control_active",
        translation_key="control_active",
        entity_category=EntityCategory.CONFIG,
        is_on_fn=lambda controller: controller.control_active,
        set_fn=lambda controller, on: controller.async_set_control_active(on),
    ),
    _notification_switch(SWITCH_NOTIFICATIONS),
    _notification_switch(SWITCH_NOTIFY_BOOST),
    _notification_switch(SWITCH_NOTIFY_ANOMALIES),
    _notification_switch(SWITCH_NOTIFY_SYSTEM_STATE),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MultizoneHeatingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the configuration switches."""
    controller = entry.runtime_data.controller
    async_add_entities(
        MultizoneSwitch(controller, description) for description in SWITCHES
    )


class MultizoneSwitch(MultizoneHeatingEntity, SwitchEntity):
    """A configuration switch backed by the controller."""

    platform_domain = SWITCH_DOMAIN
    entity_description: MultizoneSwitchDescription

    @property
    @override
    def available(self) -> bool:
        """Always available: the state does not depend on the cycle."""
        return True

    @property
    @override
    def is_on(self) -> bool:
        """Return the stored state."""
        return self.entity_description.is_on_fn(self.coordinator)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        await self.entity_description.set_fn(self.coordinator, True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        await self.entity_description.set_fn(self.coordinator, False)

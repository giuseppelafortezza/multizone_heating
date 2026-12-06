"""The Multizone Heating integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import LOGGER


@dataclass
class MultizoneHeatingData:
    """Runtime data stored on the config entry (filled in later phases)."""


type MultizoneHeatingConfigEntry = ConfigEntry[MultizoneHeatingData]


async def async_setup_entry(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> bool:
    """Set up Multizone Heating from a config entry."""
    entry.runtime_data = MultizoneHeatingData()
    # Single reload mechanism: options changes and subentry add/update/remove
    # all fire the update listeners. Therefore the flows must not use
    # OptionsFlowWithReload or async_update_reload_and_abort.
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> bool:
    """Unload a config entry."""
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> None:
    """Reload the integration after any configuration change."""
    LOGGER.debug("Configuration changed, reloading %s", entry.title)
    await hass.config_entries.async_reload(entry.entry_id)

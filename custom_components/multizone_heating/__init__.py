"""The Multizone Heating integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


@dataclass
class MultizoneHeatingData:
    """Runtime data stored on the config entry (filled in later phases)."""


type MultizoneHeatingConfigEntry = ConfigEntry[MultizoneHeatingData]


async def async_setup_entry(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> bool:
    """Set up Multizone Heating from a config entry."""
    entry.runtime_data = MultizoneHeatingData()
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> bool:
    """Unload a config entry."""
    return True

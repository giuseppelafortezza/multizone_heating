"""The Multizone Heating integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CONFIG_MINOR_VERSION, DOMAIN, LOGGER
from .controller import MultizoneHeatingController
from .dashboard import async_setup_services
from .entity import async_migrate_entity_ids
from .storage import MultizoneHeatingStore

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class MultizoneHeatingData:
    """Runtime data stored on the config entry."""

    controller: MultizoneHeatingController


type MultizoneHeatingConfigEntry = ConfigEntry[MultizoneHeatingData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions (once, not per config entry)."""
    async_setup_services(hass)
    return True


async def async_migrate_entry(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> bool:
    """Migrate an old config entry.

    1.1 -> 1.2 (phase 11): entity ids renamed to the scheme of 10.30.
    """
    if entry.version > 1:
        return False  # downgrade from a future version
    if entry.minor_version < CONFIG_MINOR_VERSION:
        LOGGER.info(
            "Migrating %s from %s.%s to 1.%s",
            entry.title,
            entry.version,
            entry.minor_version,
            CONFIG_MINOR_VERSION,
        )
        async_migrate_entity_ids(hass, entry)
        hass.config_entries.async_update_entry(
            entry, minor_version=CONFIG_MINOR_VERSION
        )
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> bool:
    """Set up Multizone Heating from a config entry."""
    controller = MultizoneHeatingController(hass, entry)
    await controller.async_load()
    entry.runtime_data = MultizoneHeatingData(controller=controller)
    # Single reload mechanism: options changes and subentry add/update/remove
    # all fire the update listeners. Therefore the flows must not use
    # OptionsFlowWithReload or async_update_reload_and_abort.
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # The cycle starts once Home Assistant has started; the coordinator stops
    # it on unload (async_shutdown is registered with entry.async_on_unload).
    controller.async_start()
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> bool:
    """Unload a config entry (the forcing outputs are left as they are)."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> None:
    """Remove the stored data when the config entry is deleted."""
    await MultizoneHeatingStore(hass, entry.entry_id).async_remove()


async def _async_update_listener(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> None:
    """Reload the integration after any configuration change."""
    LOGGER.debug("Configuration changed, reloading %s", entry.title)
    await hass.config_entries.async_reload(entry.entry_id)

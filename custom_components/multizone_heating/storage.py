"""Persistent storage of the integration (``helpers.storage.Store``).

Layout of the stored data (version 1)::

    {
        "engine": {...},          # EngineMemory.as_dict() (REQUIREMENTS 4.2, 10.10)
        "control_active": bool,   # "Control active" switch (REQUIREMENTS 1, 7)
    }

Phase 6 will add the estimator daily aggregates as a further section.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_VERSION = 1

KEY_ENGINE = "engine"
KEY_CONTROL_ACTIVE = "control_active"


def storage_key(entry_id: str) -> str:
    """Return the storage key of a config entry."""
    return f"{DOMAIN}.{entry_id}"


class MultizoneHeatingStore:
    """Typed wrapper around the config entry ``Store``."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the store."""
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, storage_key(entry_id)
        )

    async def async_load(self) -> dict[str, Any]:
        """Load the stored data; return an empty dict if missing or invalid."""
        data = await self._store.async_load()
        return dict(data) if isinstance(data, Mapping) else {}

    async def async_save(self, data: Mapping[str, Any]) -> None:
        """Save the data."""
        await self._store.async_save(dict(data))

    async def async_remove(self) -> None:
        """Remove the stored data (config entry deleted)."""
        await self._store.async_remove()

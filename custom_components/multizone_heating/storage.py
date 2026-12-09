"""Persistent storage of the integration (``helpers.storage.Store``).

Layout of the stored data (version 1)::

    {
        "engine": {...},          # EngineMemory.as_dict() (REQUIREMENTS 4.2, 10.10)
        "control_active": bool,   # "Control active" switch (REQUIREMENTS 1, 7)
        "switches": {             # notification switches (REQUIREMENTS 7)
            "notifications": bool,
            "notify_boost": bool,
            "notify_anomalies": bool,
            "notify_system_state": bool,
        },
        "estimator": {            # daily aggregates, last 7 days (REQUIREMENTS 5)
            "<subject>": {
                "<quantity>": {"YYYY-MM-DD": [sum, count]},
                # last value of each quantity and last run outcome (10.34)
                "last": {"<quantity>": [value, "ISO datetime"]},
                "outcome": {"type": str, "time": "ISO datetime",
                            "minutes": float | None},
            },
        },
        "notifications": {        # notification de-duplication (REQUIREMENTS 7)
            "sent": {"<anomaly key>": "ISO datetime"},  # last notified
            "state": str | None,  # last system state seen by the notifier
        },
    }

Subjects are the zone subentry ids and the attic climate entity ids. The
"estimator" (phase 6) and "notifications" (phase 7) keys are optional, so the
version stays 1. The "last" and "outcome" keys of a subject (phase 12C) are
not quantities: earlier versions skip them when loading.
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
KEY_SWITCHES = "switches"
KEY_ESTIMATOR = "estimator"
KEY_NOTIFICATIONS = "notifications"

# Notification switches (REQUIREMENTS 7): general switch and one per category
SWITCH_NOTIFICATIONS = "notifications"
SWITCH_NOTIFY_BOOST = "notify_boost"
SWITCH_NOTIFY_ANOMALIES = "notify_anomalies"
SWITCH_NOTIFY_SYSTEM_STATE = "notify_system_state"

# Values at the first installation (phase 4): all on. Without notify targets
# nothing is sent anyway.
DEFAULT_SWITCHES: dict[str, bool] = {
    SWITCH_NOTIFICATIONS: True,
    SWITCH_NOTIFY_BOOST: True,
    SWITCH_NOTIFY_ANOMALIES: True,
    SWITCH_NOTIFY_SYSTEM_STATE: True,
}


def parse_switches(data: object) -> dict[str, bool]:
    """Return the notification switches, using the defaults for missing keys."""
    stored = data if isinstance(data, Mapping) else {}
    return {
        key: value if isinstance(value := stored.get(key), bool) else default
        for key, default in DEFAULT_SWITCHES.items()
    }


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

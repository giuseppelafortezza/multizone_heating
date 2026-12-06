"""Smoke tests: JSON files are valid, the integration sets up and unloads."""

import json
from pathlib import Path

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.multizone_heating.const import DOMAIN

COMPONENT_DIR = Path(__file__).parent.parent / "custom_components" / DOMAIN


def test_json_files_are_valid() -> None:
    """All JSON files of the integration parse and translations match."""
    for path in COMPONENT_DIR.rglob("*.json"):
        json.loads(path.read_text(encoding="utf-8"))

    def keys(data: dict, prefix: str = "") -> set[str]:
        result: set[str] = set()
        for key, value in data.items():
            full = f"{prefix}.{key}"
            result |= keys(value, full) if isinstance(value, dict) else {full}
        return result

    strings = keys(json.loads((COMPONENT_DIR / "strings.json").read_text()))
    for lang in ("en", "it"):
        translation = json.loads(
            (COMPONENT_DIR / "translations" / f"{lang}.json").read_text()
        )
        assert keys(translation) == strings, lang


async def test_setup_and_unload_entry(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """A config entry sets up and unloads cleanly."""
    mock_entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.NOT_LOADED

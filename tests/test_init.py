"""Phase 0 smoke tests: the integration loads, sets up and unloads."""

import json
from pathlib import Path

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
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


async def test_setup_and_unload_entry(hass: HomeAssistant) -> None:
    """A config entry sets up and unloads cleanly."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_user_flow_creates_single_entry(hass: HomeAssistant) -> None:
    """The placeholder user step creates an entry; a second one aborts."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Multizone Heating"

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"

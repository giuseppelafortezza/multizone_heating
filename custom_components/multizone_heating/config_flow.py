"""Config flow for the Multizone Heating integration.

Phase 0 placeholder: a single confirmation step. The full flow with
config subentries (zones, attic) is implemented in Phase 1.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class MultizoneHeatingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Multizone Heating."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        if user_input is not None:
            return self.async_create_entry(title="Multizone Heating", data={})
        return self.async_show_form(step_id="user")

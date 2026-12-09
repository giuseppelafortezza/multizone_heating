"""Dashboard generator: action ``multizone_heating.generate_dashboard``.

REQUIREMENTS 10.29 (phase 11). The action returns a complete dashboard, to be
pasted in the raw configuration editor of a new dashboard. It uses only the
standard cards of Home Assistant (sections view, heading, tile, gauge,
entities) and reads the entity ids from the entity registry, so it also works
with renamed entities. It contains only what exists:

* System: state, "Control active" (toggle), heat pump on, minimum run time
  remaining, heat pump starts today;
* Photovoltaics: only with the grid sensor (10.2);
* one section per zone: temperature, applied setpoint with its source
  (thermostat or boost, 10.33), distance from the setpoint as a gauge
  coloured with the configured engage and release thresholds, setpoint,
  demand, forced, reason, valve, and the estimates (7-day average) with the
  estimator state and the outcome of the last run (10.34);
* Attic: only if configured, with the estimates and the estimator state of
  its thermostats.

Titles and names are in the language of Home Assistant (English fallback).
Disabled entities are left out.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
import probatio

from .const import DOMAIN, SERVICE_GENERATE_DASHBOARD
from .entity import ATTIC_KEYS, attic_unique_id, thermostat_name

if TYPE_CHECKING:
    from . import MultizoneHeatingConfigEntry

BINARY_SENSOR: Final = "binary_sensor"
SENSOR: Final = "sensor"
SWITCH: Final = "switch"

VIEW_PATH: Final = "multizone-heating"
VIEW_ICON: Final = "mdi:radiator"
MAX_COLUMNS: Final = 4

# Distance from the setpoint (T - SP): gauge range and colours (°C)
GAUGE_MIN: Final = -3
GAUGE_MAX: Final = 3
COLOR_BELOW: Final = "#2196f3"  # blue: below the setpoint
COLOR_IN_RANGE: Final = "#4caf50"  # green: between engage and release
COLOR_ABOVE: Final = "#f44336"  # red: above the release threshold

ZONE_ROWS: Final = (
    (SENSOR, "setpoint"),
    (BINARY_SENSOR, "natural_demand"),
    (BINARY_SENSOR, "forced"),
    (SENSOR, "force_reason"),
    (BINARY_SENSOR, "valve_open"),
)
# Applied setpoint tile: value and source (thermostat or boost)
APPLIED_SETPOINT_CONTENT: Final = ("state", "source")
ZONE_ESTIMATES: Final = ("dead_time", "heating_rate", "on_threshold", "off_threshold")
# Estimator state (10.34): its row and the outcome of the last run
ESTIMATOR_STATE: Final = "estimator_state"
LAST_OUTCOME: Final = "last_outcome"
ATTIC_TRANSLATION_KEYS: Final = {
    "dead_time": "airleaf_dead_time",
    "heating_rate": "airleaf_heating_rate",
    "estimator_state": "airleaf_estimator_state",
}
PLACEHOLDER_THERMOSTAT: Final = "{thermostat}"


class _Builder:
    """Build the dashboard of one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MultizoneHeatingConfigEntry,
        common: Mapping[str, str],
        entity: Mapping[str, str],
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.config = entry.runtime_data.controller.config
        self.registry = er.async_get(hass)
        self._common = common
        self._entity = entity

    # Texts ------------------------------------------------------------------

    def text(self, key: str) -> str:
        """Return a text of the ``common`` translations."""
        return self._common.get(f"component.{DOMAIN}.common.{key}", key)

    def name(self, platform: str, translation_key: str) -> str:
        """Return the translated name of an entity."""
        return self._entity.get(
            f"component.{DOMAIN}.entity.{platform}.{translation_key}.name",
            translation_key,
        )

    def attribute_name(self, platform: str, translation_key: str, attr: str) -> str:
        """Return the translated name of an entity attribute."""
        return self._entity.get(
            f"component.{DOMAIN}.entity.{platform}.{translation_key}"
            f".state_attributes.{attr}.name",
            attr,
        )

    # Entities ---------------------------------------------------------------

    def entity_id(self, platform: str, unique_id: str) -> str | None:
        """Return the entity id from the registry (None if missing/disabled)."""
        entity_id = self.registry.async_get_entity_id(platform, DOMAIN, unique_id)
        if entity_id is None:
            return None
        registry_entry = self.registry.async_get(entity_id)
        if registry_entry is None or registry_entry.disabled_by is not None:
            return None
        return entity_id

    def global_id(self, platform: str, key: str) -> str | None:
        return self.entity_id(platform, f"{self.entry.entry_id}_{key}")

    def zone_id(self, zone_id: str, platform: str, key: str) -> str | None:
        return self.entity_id(platform, f"{zone_id}_{key}")

    # Cards ------------------------------------------------------------------

    @staticmethod
    def heading(text: str) -> dict[str, Any]:
        return {"type": "heading", "heading": text}

    @staticmethod
    def tile(
        entity_id: str | None,
        name: str,
        *,
        toggle: bool = False,
        state_content: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        """Return a tile card (empty list if the entity does not exist).

        ``state_content``: what the tile shows as state (``state`` and/or
        attribute names).
        """
        if entity_id is None:
            return []
        card: dict[str, Any] = {"type": "tile", "entity": entity_id, "name": name}
        if state_content is not None:
            card["state_content"] = list(state_content)
        if toggle:
            card["tap_action"] = {"action": "toggle"}
        return [card]

    @staticmethod
    def entities(
        rows: list[dict[str, Any]], title: str | None = None
    ) -> list[dict[str, Any]]:
        """Return an entities card (empty list without rows)."""
        if not rows:
            return []
        card: dict[str, Any] = {"type": "entities"}
        if title is not None:
            card["title"] = title
        card["entities"] = rows
        return [card]

    @staticmethod
    def row(entity_id: str | None, name: str) -> list[dict[str, Any]]:
        return [] if entity_id is None else [{"entity": entity_id, "name": name}]

    @staticmethod
    def attribute_row(
        entity_id: str | None, attribute: str, name: str
    ) -> list[dict[str, Any]]:
        if entity_id is None:
            return []
        return [
            {
                "type": "attribute",
                "entity": entity_id,
                "attribute": attribute,
                "name": name,
            }
        ]

    @staticmethod
    def section(cards: list[dict[str, Any]]) -> dict[str, Any]:
        return {"type": "grid", "cards": cards}

    # Sections ---------------------------------------------------------------

    def system_section(self) -> dict[str, Any]:
        rows = [
            *self.row(
                self.global_id(SENSOR, "heat_pump_run_time"),
                self.name(SENSOR, "heat_pump_run_time"),
            ),
            *self.row(
                self.global_id(SENSOR, "min_run_remaining"),
                self.name(SENSOR, "min_run_remaining"),
            ),
            *self.row(
                self.global_id(SENSOR, "heat_pump_starts_today"),
                self.name(SENSOR, "heat_pump_starts_today"),
            ),
        ]
        return self.section(
            [
                self.heading(self.text("dashboard_system")),
                *self.tile(
                    self.global_id(SENSOR, "system_state"),
                    self.name(SENSOR, "system_state"),
                ),
                *self.tile(
                    self.global_id(SWITCH, "control_active"),
                    self.name(SWITCH, "control_active"),
                    toggle=True,
                ),
                *self.tile(
                    self.global_id(BINARY_SENSOR, "heat_pump_on"),
                    self.name(BINARY_SENSOR, "heat_pump_on"),
                ),
                *self.entities(rows),
            ]
        )

    def pv_section(self) -> dict[str, Any] | None:
        if self.config.grid_sensor is None:
            return None
        available = self.global_id(BINARY_SENSOR, "boost_available")
        active = self.global_id(BINARY_SENSOR, "boost_active")
        rows = [
            *self.row(available, self.name(BINARY_SENSOR, "boost_available")),
            *self.attribute_row(
                available,
                "blocker",
                self.attribute_name(BINARY_SENSOR, "boost_available", "blocker"),
            ),
            *self.attribute_row(
                available,
                "start_delay_remaining",
                self.attribute_name(
                    BINARY_SENSOR, "boost_available", "start_delay_remaining"
                ),
            ),
            *self.attribute_row(
                active,
                "zones",
                self.attribute_name(BINARY_SENSOR, "boost_active", "zones"),
            ),
        ]
        return self.section(
            [
                self.heading(self.text("dashboard_pv")),
                *self.tile(
                    self.global_id(SENSOR, "filtered_surplus"),
                    self.name(SENSOR, "filtered_surplus"),
                ),
                *self.tile(active, self.name(BINARY_SENSOR, "boost_active")),
                *self.entities(rows),
            ]
        )

    def distance_gauge(self, entity_id: str | None) -> list[dict[str, Any]]:
        """Gauge of ``T - SP``: blue below, green in range, red above."""
        if entity_id is None:
            return []
        params = self.config.params
        return [
            {
                "type": "gauge",
                "entity": entity_id,
                "name": self.name(SENSOR, "setpoint_distance"),
                "min": GAUGE_MIN,
                "max": GAUGE_MAX,
                "needle": True,
                "segments": [
                    {"from": GAUGE_MIN, "color": COLOR_BELOW},
                    {
                        "from": -round(params.engage_threshold, 2),
                        "color": COLOR_IN_RANGE,
                    },
                    {"from": round(params.release_threshold, 2), "color": COLOR_ABOVE},
                ],
            }
        ]

    def zone_section(self, zone_id: str, zone_name: str) -> dict[str, Any]:
        rows = [
            row
            for platform, key in ZONE_ROWS
            for row in self.row(
                self.zone_id(zone_id, platform, key), self.name(platform, key)
            )
        ]
        estimates = [
            row
            for key in ZONE_ESTIMATES
            for row in self.row(
                self.zone_id(zone_id, SENSOR, key), self.name(SENSOR, key)
            )
        ]
        estimator_state = self.zone_id(zone_id, SENSOR, ESTIMATOR_STATE)
        estimates += [
            *self.row(estimator_state, self.name(SENSOR, ESTIMATOR_STATE)),
            *self.attribute_row(
                estimator_state,
                LAST_OUTCOME,
                self.attribute_name(SENSOR, ESTIMATOR_STATE, LAST_OUTCOME),
            ),
        ]
        return self.section(
            [
                self.heading(zone_name),
                *self.tile(
                    self.zone_id(zone_id, SENSOR, "current_temperature"),
                    self.name(SENSOR, "current_temperature"),
                ),
                *self.tile(
                    self.zone_id(zone_id, SENSOR, "applied_setpoint"),
                    self.name(SENSOR, "applied_setpoint"),
                    state_content=APPLIED_SETPOINT_CONTENT,
                ),
                *self.distance_gauge(
                    self.zone_id(zone_id, SENSOR, "setpoint_distance")
                ),
                *self.entities(rows),
                *self.entities(estimates, self.text("dashboard_estimates")),
            ]
        )

    def attic_section(self) -> dict[str, Any] | None:
        if (attic := self.config.attic) is None:
            return None
        rows: list[dict[str, Any]] = []
        for climate in attic.climates:
            thermostat = thermostat_name(self.hass, climate)
            for key in ATTIC_KEYS:
                template = self.name(SENSOR, ATTIC_TRANSLATION_KEYS[key])
                rows += self.row(
                    self.entity_id(
                        SENSOR, attic_unique_id(attic.attic_id, climate, key)
                    ),
                    template.replace(PLACEHOLDER_THERMOSTAT, thermostat),
                )
        return self.section(
            [
                self.heading(attic.name),
                *self.entities(rows, self.text("dashboard_estimates")),
            ]
        )

    def dashboard(self) -> dict[str, Any]:
        sections = [
            self.system_section(),
            self.pv_section(),
            *(
                self.zone_section(zone_id, zone.name)
                for zone_id, zone in self.config.zones.items()
            ),
            self.attic_section(),
        ]
        title = self.text("dashboard_title")
        return {
            "title": title,
            "views": [
                {
                    "title": title,
                    "path": VIEW_PATH,
                    "icon": VIEW_ICON,
                    "type": "sections",
                    "max_columns": MAX_COLUMNS,
                    "sections": [s for s in sections if s is not None],
                }
            ],
        }


async def async_build_dashboard(
    hass: HomeAssistant, entry: MultizoneHeatingConfigEntry
) -> dict[str, Any]:
    """Return the dashboard configuration of a loaded config entry."""
    language = hass.config.language
    common = await async_get_translations(hass, language, "common", [DOMAIN])
    entity = await async_get_translations(hass, language, "entity", [DOMAIN])
    return _Builder(hass, entry, common, entity).dashboard()


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""

    async def _async_generate_dashboard(call: ServiceCall) -> ServiceResponse:
        entries: list[MultizoneHeatingConfigEntry] = (
            call.hass.config_entries.async_loaded_entries(DOMAIN)
        )
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        return await async_build_dashboard(call.hass, entries[0])

    hass.services.async_register(
        DOMAIN,
        SERVICE_GENERATE_DASHBOARD,
        _async_generate_dashboard,
        schema=probatio.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )

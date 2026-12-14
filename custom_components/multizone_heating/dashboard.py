"""Dashboard generator: action ``multizone_heating.generate_dashboard``.

REQUIREMENTS 10.29, 10.39. The action returns a complete dashboard, to be
pasted in the raw configuration editor of a new dashboard. It reads the
entity ids from the entity registry, so it also works with renamed entities.

Every section is a single stack card with a title:

* System: state, "Control active" (toggle), heat pump on, heat pump running
  time, minimum run time remaining, heat pump starts today;
* Photovoltaics: only with the grid sensor (10.2);
* one section per zone: temperature and applied setpoint with its source
  (thermostat or boost, 10.33) side by side, distance from the setpoint as a
  gauge coloured with the configured engage and release thresholds, setpoint,
  demand, forced, reason, valve, and an "Estimator" button;
* Attic: only if configured, with its "Estimator" button.

The "Estimator" button opens a subview with the estimates (7-day average),
the estimator state and the outcome of the last run (10.34). The navigation
path needs the URL of the dashboard (``dashboard_url``): by default
``dashboard-<title>``.

Options of the action:

* ``layout``: ``vertical`` (default, cards one below the other) or
  ``horizontal`` (cards side by side, the section spans all the columns);
* ``style``: ``native`` (default, ``vertical-stack`` / ``horizontal-stack``)
  or ``stack_in_card`` (``custom:vertical-stack-in-card``, a custom card the
  user installs; ``horizontal: true`` for the rows).

Titles and names are in the language of Home Assistant (English fallback).
Disabled entities are left out.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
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
from homeassistant.util import slugify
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

# Options of the action
ATTR_LAYOUT: Final = "layout"
ATTR_STYLE: Final = "style"
ATTR_DASHBOARD_URL: Final = "dashboard_url"
LAYOUT_VERTICAL: Final = "vertical"
LAYOUT_HORIZONTAL: Final = "horizontal"
LAYOUTS: Final = (LAYOUT_VERTICAL, LAYOUT_HORIZONTAL)
STYLE_NATIVE: Final = "native"
STYLE_STACK_IN_CARD: Final = "stack_in_card"
STYLES: Final = (STYLE_NATIVE, STYLE_STACK_IN_CARD)

# Stack cards
VERTICAL_STACK: Final = "vertical-stack"
HORIZONTAL_STACK: Final = "horizontal-stack"
STACK_IN_CARD: Final = "custom:vertical-stack-in-card"

# Dashboard URL: lowercase letters, digits, "_" and at least one "-"
DASHBOARD_URL_PREFIX: Final = "dashboard"
DASHBOARD_URL_PATTERN: Final = re.compile(r"[a-z0-9_]+(?:-[a-z0-9_]+)+")
SUBVIEW_PREFIX: Final = "estimator"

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
PLACEHOLDER_SUBJECT: Final = "{subject}"


def default_dashboard_url(title: str) -> str:
    """Return the default URL of the dashboard: ``dashboard-<title>``."""
    return f"{DASHBOARD_URL_PREFIX}-{slugify(title, separator='-')}"


def normalize_dashboard_url(value: str) -> str | None:
    """Return the dashboard URL without slashes (None if not valid)."""
    url = value.strip().strip("/")
    return url if DASHBOARD_URL_PATTERN.fullmatch(url) else None


class _Builder:
    """Build the dashboard of one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MultizoneHeatingConfigEntry,
        common: Mapping[str, str],
        entity: Mapping[str, str],
        *,
        layout: str,
        style: str,
        dashboard_url: str | None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.config = entry.runtime_data.controller.config
        self.registry = er.async_get(hass)
        self._common = common
        self._entity = entity
        self.horizontal = layout == LAYOUT_HORIZONTAL
        self.stack_in_card = style == STYLE_STACK_IN_CARD
        self.title = self.text("dashboard_title")
        self.dashboard_url = dashboard_url or default_dashboard_url(self.title)
        self.subviews: list[dict[str, Any]] = []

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

    def stack(
        self,
        cards: list[dict[str, Any]],
        *,
        horizontal: bool,
        title: str | None = None,
    ) -> dict[str, Any]:
        """Return a stack card in the chosen style.

        Native: ``vertical-stack`` / ``horizontal-stack``. Stack in card:
        ``custom:vertical-stack-in-card``, with ``horizontal: true`` for a row.
        """
        card: dict[str, Any]
        if self.stack_in_card:
            card = {"type": STACK_IN_CARD}
            if horizontal:
                card["horizontal"] = True
        else:
            card = {"type": HORIZONTAL_STACK if horizontal else VERTICAL_STACK}
        if title is not None:
            card["title"] = title
        card["cards"] = cards
        return card

    def side_by_side(self, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Return the cards in a row (a single card is returned as it is)."""
        if len(cards) < 2:
            return cards
        return [self.stack(cards, horizontal=True)]

    def section(self, title: str, cards: list[dict[str, Any]]) -> dict[str, Any]:
        """Return a section with one stack card titled ``title``.

        With the horizontal layout the section spans all the columns.
        """
        section: dict[str, Any] = {"type": "grid"}
        if self.horizontal:
            section["column_span"] = MAX_COLUMNS
        section["cards"] = [self.stack(cards, horizontal=self.horizontal, title=title)]
        return section

    def estimator_button(
        self, subject: str, rows: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Add the estimates subview of ``subject``; return its button.

        No subview and no button without rows.
        """
        if not rows:
            return []
        label = self.text("dashboard_estimator")
        path = self.subview_path(subject)
        self.subviews.append(
            {
                "title": self.text("dashboard_estimator_view").replace(
                    PLACEHOLDER_SUBJECT, subject
                ),
                "path": path,
                "subview": True,
                "back_path": f"/{self.dashboard_url}/{VIEW_PATH}",
                "type": "sections",
                "sections": [
                    {
                        "type": "grid",
                        "cards": self.entities(rows, self.text("dashboard_estimates")),
                    }
                ],
            }
        )
        return [
            {
                "type": "button",
                "name": label,
                "show_name": True,
                "show_icon": False,
                "tap_action": {
                    "action": "navigate",
                    "navigation_path": f"/{self.dashboard_url}/{path}",
                },
            }
        ]

    def subview_path(self, subject: str) -> str:
        """Return a unique path ``estimator-<subject>`` for a subview."""
        base = f"{SUBVIEW_PREFIX}-{slugify(subject, separator='-')}".rstrip("-")
        used = {view["path"] for view in self.subviews}
        path, index = base, 2
        while path in used or path == VIEW_PATH:
            path, index = f"{base}-{index}", index + 1
        return path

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
            self.text("dashboard_system"),
            [
                *self.tile(
                    self.global_id(SENSOR, "system_state"),
                    self.name(SENSOR, "system_state"),
                ),
                *self.side_by_side(
                    [
                        *self.tile(
                            self.global_id(SWITCH, "control_active"),
                            self.name(SWITCH, "control_active"),
                            toggle=True,
                        ),
                        *self.tile(
                            self.global_id(BINARY_SENSOR, "heat_pump_on"),
                            self.name(BINARY_SENSOR, "heat_pump_on"),
                        ),
                    ]
                ),
                *self.entities(rows),
            ],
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
            self.text("dashboard_pv"),
            [
                *self.side_by_side(
                    [
                        *self.tile(
                            self.global_id(SENSOR, "filtered_surplus"),
                            self.name(SENSOR, "filtered_surplus"),
                        ),
                        *self.tile(active, self.name(BINARY_SENSOR, "boost_active")),
                    ]
                ),
                *self.entities(rows),
            ],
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
            zone_name,
            [
                *self.side_by_side(
                    [
                        *self.tile(
                            self.zone_id(zone_id, SENSOR, "current_temperature"),
                            self.name(SENSOR, "current_temperature"),
                        ),
                        *self.tile(
                            self.zone_id(zone_id, SENSOR, "applied_setpoint"),
                            self.name(SENSOR, "applied_setpoint"),
                            state_content=APPLIED_SETPOINT_CONTENT,
                        ),
                    ]
                ),
                *self.distance_gauge(
                    self.zone_id(zone_id, SENSOR, "setpoint_distance")
                ),
                *self.entities(rows),
                *self.estimator_button(zone_name, estimates),
            ],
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
        return self.section(attic.name, self.estimator_button(attic.name, rows))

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
        return {
            "title": self.title,
            "views": [
                {
                    "title": self.title,
                    "path": VIEW_PATH,
                    "icon": VIEW_ICON,
                    "type": "sections",
                    "max_columns": MAX_COLUMNS,
                    "sections": [s for s in sections if s is not None],
                },
                *self.subviews,
            ],
        }


async def async_build_dashboard(
    hass: HomeAssistant,
    entry: MultizoneHeatingConfigEntry,
    *,
    layout: str = LAYOUT_VERTICAL,
    style: str = STYLE_NATIVE,
    dashboard_url: str | None = None,
) -> dict[str, Any]:
    """Return the dashboard configuration of a loaded config entry."""
    language = hass.config.language
    common = await async_get_translations(hass, language, "common", [DOMAIN])
    entity = await async_get_translations(hass, language, "entity", [DOMAIN])
    return _Builder(
        hass,
        entry,
        common,
        entity,
        layout=layout,
        style=style,
        dashboard_url=dashboard_url,
    ).dashboard()


SERVICE_SCHEMA: Final = probatio.Schema(
    {
        probatio.Optional(ATTR_LAYOUT, default=LAYOUT_VERTICAL): probatio.In(LAYOUTS),
        probatio.Optional(ATTR_STYLE, default=STYLE_NATIVE): probatio.In(STYLES),
        probatio.Optional(ATTR_DASHBOARD_URL): str,
    }
)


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
        dashboard_url: str | None = None
        raw_url = call.data.get(ATTR_DASHBOARD_URL, "").strip()
        if raw_url and (dashboard_url := normalize_dashboard_url(raw_url)) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_dashboard_url",
                translation_placeholders={"url": raw_url},
            )
        return await async_build_dashboard(
            call.hass,
            entries[0],
            layout=call.data[ATTR_LAYOUT],
            style=call.data[ATTR_STYLE],
            dashboard_url=dashboard_url,
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_GENERATE_DASHBOARD,
        _async_generate_dashboard,
        schema=SERVICE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )

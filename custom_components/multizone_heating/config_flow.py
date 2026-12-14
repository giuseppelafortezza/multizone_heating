"""Config flow for the Multizone Heating integration.

Layout (REQUIREMENTS section 6):

* main entry, created in three steps (General → Energy/PV → Notifications);
  all its settings live in ``entry.options`` and are edited from the options
  flow menu, one page per section;
* ``zone`` config subentries, one per controllable zone;
* ``attic`` config subentry, optional, at most one (REQUIREMENTS 4.7, 10.3).

Every change (options or subentries) fires the entry update listener, which
reloads the integration (see ``__init__.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import re
from typing import Any, override

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import (
    CONF_NAME,
    PERCENTAGE,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
import probatio

from .const import (
    ATTIC_MAX_THERMOSTATS,
    ATTIC_MIN_THERMOSTATS,
    ATTIC_UNIQUE_ID,
    CONF_ATTIC_CLIMATES,
    CONF_BOOST_HYSTERESIS,
    CONF_BOOST_START_DELAY,
    CONF_BOOST_STOP_DELAY,
    CONF_BOOST_THRESHOLD,
    CONF_CLIMATE,
    CONF_CLOUD_THRESHOLD,
    CONF_CYCLE_SECONDS,
    CONF_DELTA,
    CONF_ENGAGE_THRESHOLD,
    CONF_FILTER_TAU,
    CONF_GRID_INVERT,
    CONF_GRID_SENSOR,
    CONF_HEAT_PUMP_POWER,
    CONF_INPUT,
    CONF_LIMIT_SWITCH,
    CONF_MIN_RUN_MINUTES,
    CONF_NOTIFY_ENTITIES,
    CONF_NOTIFY_REPEAT,
    CONF_NOTIFY_SERVICES,
    CONF_OUTPUT,
    CONF_RELEASE_THRESHOLD,
    CONF_STATUS_TEXT,
    CONF_TBOOST,
    CONF_TMAX,
    CONF_TMIN,
    CONF_USE_SUNSET,
    CONF_VALVE_ACTUATOR,
    CONF_WEATHER,
    CONFIG_MINOR_VERSION,
    DEFAULT_BOOST_HYSTERESIS_KW,
    DEFAULT_BOOST_START_DELAY_MINUTES,
    DEFAULT_BOOST_STOP_DELAY_MINUTES,
    DEFAULT_BOOST_THRESHOLD_KW,
    DEFAULT_CLOUD_THRESHOLD_PERCENT,
    DEFAULT_CYCLE_SECONDS,
    DEFAULT_ENGAGE_THRESHOLD,
    DEFAULT_FILTER_TAU_MINUTES,
    DEFAULT_HEAT_PUMP_POWER_KW,
    DEFAULT_MIN_RUN_MINUTES,
    DEFAULT_NOTIFY_REPEAT_MINUTES,
    DEFAULT_RELEASE_THRESHOLD,
    DEFAULT_USE_SUNSET,
    DEFAULT_ZONE_DELTA,
    DEFAULT_ZONE_TBOOST,
    DEFAULT_ZONE_TMAX,
    DEFAULT_ZONE_TMIN,
    DOMAIN,
    NOTIFY_EXCLUDED_SERVICES,
    RANGE_BOOST_DELAY,
    RANGE_BOOST_HYSTERESIS,
    RANGE_BOOST_THRESHOLD,
    RANGE_CYCLE_SECONDS,
    RANGE_FILTER_TAU,
    RANGE_HEAT_PUMP_POWER,
    RANGE_MIN_RUN_MINUTES,
    RANGE_NOTIFY_REPEAT,
    RANGE_PERCENT,
    RANGE_THRESHOLD,
    RANGE_ZONE_DELTA,
    RANGE_ZONE_TEMPERATURE,
    SUBENTRY_ATTIC,
    SUBENTRY_ZONE,
    WEATHER_FEATURE_FORECAST_HOURLY,
)

TITLE = "Multizone Heating"

STEP_GENERAL = "general"
STEP_ENERGY = "energy"
STEP_NOTIFICATIONS = "notifications"

NOTIFY_SERVICE_RE = re.compile(r"^notify\.[a-z0-9_]+$")

type Validator = Callable[[Mapping[str, Any]], dict[str, str]]

# Keys owned by each page of the main entry. An options page replaces exactly
# these keys, so an optional field cleared by the user is really removed.
GENERAL_KEYS = (
    CONF_VALVE_ACTUATOR,
    CONF_CYCLE_SECONDS,
    CONF_MIN_RUN_MINUTES,
    CONF_ENGAGE_THRESHOLD,
    CONF_RELEASE_THRESHOLD,
)
ENERGY_KEYS = (
    CONF_GRID_SENSOR,
    CONF_GRID_INVERT,
    CONF_HEAT_PUMP_POWER,
    CONF_BOOST_THRESHOLD,
    CONF_BOOST_HYSTERESIS,
    CONF_FILTER_TAU,
    CONF_BOOST_START_DELAY,
    CONF_BOOST_STOP_DELAY,
    CONF_WEATHER,
    CONF_CLOUD_THRESHOLD,
    CONF_USE_SUNSET,
)
NOTIFICATION_KEYS = (CONF_NOTIFY_SERVICES, CONF_NOTIFY_ENTITIES, CONF_NOTIFY_REPEAT)


# ---------------------------------------------------------------------------
# Selector helpers
# ---------------------------------------------------------------------------


def _number(
    value_range: tuple[float, float, float], unit: str | None = None
) -> probatio.All:
    """Return a box number selector coerced to int or float from its step."""
    low, high, step = value_range
    config = selector.NumberSelectorConfig(
        min=low, max=high, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit is not None:
        config["unit_of_measurement"] = unit
    is_int = all(float(v).is_integer() for v in value_range)
    return probatio.All(
        selector.NumberSelector(config), probatio.Coerce(int if is_int else float)
    )


def _entity(
    domain: str | list[str],
    *,
    device_class: str | None = None,
    multiple: bool = False,
) -> selector.EntitySelector:
    """Return an entity selector restricted to the given domain(s)."""
    config = selector.EntitySelectorConfig(domain=domain, multiple=multiple)
    if device_class is not None:
        config["device_class"] = device_class
    return selector.EntitySelector(config)


def _boolean() -> selector.BooleanSelector:
    """Return a boolean selector."""
    return selector.BooleanSelector()


# ---------------------------------------------------------------------------
# Schemas (shared by config flow, options flow and subentry flows)
# ---------------------------------------------------------------------------

GENERAL_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_VALVE_ACTUATOR): _entity("switch"),
        probatio.Required(CONF_CYCLE_SECONDS, default=DEFAULT_CYCLE_SECONDS): _number(
            RANGE_CYCLE_SECONDS, UnitOfTime.SECONDS
        ),
        probatio.Required(
            CONF_MIN_RUN_MINUTES, default=DEFAULT_MIN_RUN_MINUTES
        ): _number(RANGE_MIN_RUN_MINUTES, UnitOfTime.MINUTES),
        probatio.Required(
            CONF_ENGAGE_THRESHOLD, default=DEFAULT_ENGAGE_THRESHOLD
        ): _number(RANGE_THRESHOLD, UnitOfTemperature.CELSIUS),
        probatio.Required(
            CONF_RELEASE_THRESHOLD, default=DEFAULT_RELEASE_THRESHOLD
        ): _number(RANGE_THRESHOLD, UnitOfTemperature.CELSIUS),
    }
)

ENERGY_SCHEMA = probatio.Schema(
    {
        # Optional (REQUIREMENTS 10.2): without it the PV boost is disabled.
        probatio.Optional(CONF_GRID_SENSOR): _entity(
            "sensor", device_class=SensorDeviceClass.POWER
        ),
        probatio.Required(CONF_GRID_INVERT, default=False): _boolean(),
        probatio.Required(
            CONF_HEAT_PUMP_POWER, default=DEFAULT_HEAT_PUMP_POWER_KW
        ): _number(RANGE_HEAT_PUMP_POWER, UnitOfPower.KILO_WATT),
        probatio.Required(
            CONF_BOOST_THRESHOLD, default=DEFAULT_BOOST_THRESHOLD_KW
        ): _number(RANGE_BOOST_THRESHOLD, UnitOfPower.KILO_WATT),
        probatio.Required(
            CONF_BOOST_HYSTERESIS, default=DEFAULT_BOOST_HYSTERESIS_KW
        ): _number(RANGE_BOOST_HYSTERESIS, UnitOfPower.KILO_WATT),
        probatio.Required(CONF_FILTER_TAU, default=DEFAULT_FILTER_TAU_MINUTES): _number(
            RANGE_FILTER_TAU, UnitOfTime.MINUTES
        ),
        probatio.Required(
            CONF_BOOST_START_DELAY, default=DEFAULT_BOOST_START_DELAY_MINUTES
        ): _number(RANGE_BOOST_DELAY, UnitOfTime.MINUTES),
        probatio.Required(
            CONF_BOOST_STOP_DELAY, default=DEFAULT_BOOST_STOP_DELAY_MINUTES
        ): _number(RANGE_BOOST_DELAY, UnitOfTime.MINUTES),
        # Only weather entities with hourly forecasts (REQUIREMENTS 4.5)
        probatio.Optional(CONF_WEATHER): selector.EntitySelector(
            selector.EntitySelectorConfig(
                filter=selector.EntityFilterSelectorConfig(
                    domain="weather",
                    supported_features=[WEATHER_FEATURE_FORECAST_HOURLY],
                )
            )
        ),
        probatio.Required(
            CONF_CLOUD_THRESHOLD, default=DEFAULT_CLOUD_THRESHOLD_PERCENT
        ): _number(RANGE_PERCENT, PERCENTAGE),
        probatio.Required(CONF_USE_SUNSET, default=DEFAULT_USE_SUNSET): _boolean(),
    }
)

ZONE_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_NAME): selector.TextSelector(),
        probatio.Required(CONF_CLIMATE): _entity("climate"),
        probatio.Required(CONF_INPUT): _entity("binary_sensor"),
        probatio.Required(CONF_OUTPUT): _entity("switch"),
        probatio.Required(CONF_LIMIT_SWITCH): _entity("binary_sensor"),
        # A valve status can be exposed as a text or a sensor entity.
        probatio.Optional(CONF_STATUS_TEXT): _entity(["text", "sensor"]),
        probatio.Required(CONF_DELTA, default=DEFAULT_ZONE_DELTA): _number(
            RANGE_ZONE_DELTA, UnitOfTemperature.CELSIUS
        ),
        probatio.Required(CONF_TMIN, default=DEFAULT_ZONE_TMIN): _number(
            RANGE_ZONE_TEMPERATURE, UnitOfTemperature.CELSIUS
        ),
        probatio.Required(CONF_TMAX, default=DEFAULT_ZONE_TMAX): _number(
            RANGE_ZONE_TEMPERATURE, UnitOfTemperature.CELSIUS
        ),
        probatio.Required(CONF_TBOOST, default=DEFAULT_ZONE_TBOOST): _number(
            RANGE_ZONE_TEMPERATURE, UnitOfTemperature.CELSIUS
        ),
    }
)

ATTIC_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_NAME): selector.TextSelector(),
        probatio.Required(CONF_ATTIC_CLIMATES): _entity("climate", multiple=True),
        probatio.Required(CONF_LIMIT_SWITCH): _entity("binary_sensor"),
    }
)


def _notifications_schema(hass: HomeAssistant) -> probatio.Schema:
    """Build the notifications schema, listing the legacy notify services."""
    services = sorted(
        f"notify.{name}"
        for name in hass.services.async_services_for_domain("notify")
        if name not in NOTIFY_EXCLUDED_SERVICES
    )
    return probatio.Schema(
        {
            probatio.Optional(CONF_NOTIFY_SERVICES): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=services,
                    multiple=True,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            probatio.Optional(CONF_NOTIFY_ENTITIES): _entity("notify", multiple=True),
            probatio.Required(
                CONF_NOTIFY_REPEAT, default=DEFAULT_NOTIFY_REPEAT_MINUTES
            ): _number(RANGE_NOTIFY_REPEAT, UnitOfTime.MINUTES),
        }
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _validate_energy(user_input: Mapping[str, Any]) -> dict[str, str]:
    """Validate the Energy/PV page."""
    if user_input[CONF_BOOST_HYSTERESIS] >= user_input[CONF_BOOST_THRESHOLD]:
        return {CONF_BOOST_HYSTERESIS: "hysteresis_too_large"}
    return {}


def _validate_notifications(user_input: Mapping[str, Any]) -> dict[str, str]:
    """Validate the Notifications page.

    Custom service names must be valid, and a target cannot be both a legacy
    action and a notify entity: each notification would arrive twice (10.38).
    """
    services: list[str] = user_input.get(CONF_NOTIFY_SERVICES, [])
    if any(not NOTIFY_SERVICE_RE.match(service) for service in services):
        return {CONF_NOTIFY_SERVICES: "invalid_notify_service"}
    if set(services) & set(user_input.get(CONF_NOTIFY_ENTITIES, [])):
        return {"base": "duplicate_notify_target"}
    return {}


def _entities_in_use(entry: ConfigEntry, exclude_subentry_id: str | None) -> set[str]:
    """Return climate/input/output entities already used by other subentries."""
    used: set[str] = set()
    for subentry_id, subentry in entry.subentries.items():
        if subentry_id == exclude_subentry_id:
            continue
        if subentry.subentry_type == SUBENTRY_ZONE:
            used.update(
                subentry.data[key] for key in (CONF_CLIMATE, CONF_INPUT, CONF_OUTPUT)
            )
        elif subentry.subentry_type == SUBENTRY_ATTIC:
            used.update(subentry.data[CONF_ATTIC_CLIMATES])
    return used


def _validate_zone(
    entry: ConfigEntry, user_input: Mapping[str, Any], subentry_id: str | None
) -> dict[str, str]:
    """Validate a zone page."""
    errors: dict[str, str] = {}
    used = _entities_in_use(entry, subentry_id)
    for key in (CONF_CLIMATE, CONF_INPUT, CONF_OUTPUT):
        if user_input[key] in used:
            errors[key] = "entity_in_use"
    if user_input[CONF_OUTPUT] == entry.options.get(CONF_VALVE_ACTUATOR):
        errors[CONF_OUTPUT] = "output_is_valve_actuator"
    if not (user_input[CONF_TMIN] < user_input[CONF_TBOOST] < user_input[CONF_TMAX]):
        errors["base"] = "invalid_temperature_order"
    return errors


def _validate_attic(
    entry: ConfigEntry, user_input: Mapping[str, Any], subentry_id: str | None
) -> dict[str, str]:
    """Validate the attic page."""
    climates = user_input[CONF_ATTIC_CLIMATES]
    if not ATTIC_MIN_THERMOSTATS <= len(set(climates)) <= ATTIC_MAX_THERMOSTATS:
        return {CONF_ATTIC_CLIMATES: "invalid_thermostat_count"}
    if set(climates) & _entities_in_use(entry, subentry_id):
        return {CONF_ATTIC_CLIMATES: "entity_in_use"}
    return {}


def _clean(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Drop empty optional values (empty strings and empty lists)."""
    return {key: value for key, value in user_input.items() if value not in ("", [])}


def _replace_section(
    options: Mapping[str, Any], keys: tuple[str, ...], user_input: Mapping[str, Any]
) -> dict[str, Any]:
    """Return options with the keys of one page replaced by the new input."""
    kept = {key: value for key, value in options.items() if key not in keys}
    return kept | _clean(user_input)


# ---------------------------------------------------------------------------
# Main config flow
# ---------------------------------------------------------------------------


class MultizoneHeatingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow for Multizone Heating (single instance)."""

    VERSION = 1
    MINOR_VERSION = CONFIG_MINOR_VERSION  # 1.2: entity ids migrated (10.30)

    def __init__(self) -> None:
        """Initialize the flow."""
        self._options: dict[str, Any] = {}

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow for this handler."""
        return MultizoneHeatingOptionsFlow()

    @classmethod
    @callback
    @override
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the subentry types supported by this integration."""
        return {SUBENTRY_ZONE: ZoneSubentryFlow, SUBENTRY_ATTIC: AtticSubentryFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: General."""
        if user_input is not None:
            self._options.update(_clean(user_input))
            return await self.async_step_energy()
        return self.async_show_form(step_id="user", data_schema=GENERAL_SCHEMA)

    async def async_step_energy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: Energy / PV."""
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _validate_energy(user_input)):
            self._options.update(_clean(user_input))
            return await self.async_step_notifications()
        return self.async_show_form(
            step_id=STEP_ENERGY,
            data_schema=self.add_suggested_values_to_schema(
                ENERGY_SCHEMA, user_input or {}
            ),
            errors=errors,
        )

    async def async_step_notifications(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3: Notifications, then create the entry."""
        errors: dict[str, str] = {}
        if user_input is not None and not (
            errors := _validate_notifications(user_input)
        ):
            self._options.update(_clean(user_input))
            return self.async_create_entry(title=TITLE, data={}, options=self._options)
        return self.async_show_form(
            step_id=STEP_NOTIFICATIONS,
            data_schema=self.add_suggested_values_to_schema(
                _notifications_schema(self.hass), user_input or {}
            ),
            errors=errors,
        )


# ---------------------------------------------------------------------------
# Options flow (General, Energy/PV, Notifications)
# ---------------------------------------------------------------------------


class MultizoneHeatingOptionsFlow(OptionsFlow):
    """Edit the main entry settings, one page per section."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the section menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=[STEP_GENERAL, STEP_ENERGY, STEP_NOTIFICATIONS],
        )

    async def async_step_general(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the General page."""
        return await self._async_section(
            STEP_GENERAL, GENERAL_SCHEMA, GENERAL_KEYS, user_input, None
        )

    async def async_step_energy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the Energy / PV page."""
        return await self._async_section(
            STEP_ENERGY, ENERGY_SCHEMA, ENERGY_KEYS, user_input, _validate_energy
        )

    async def async_step_notifications(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the Notifications page."""
        return await self._async_section(
            STEP_NOTIFICATIONS,
            _notifications_schema(self.hass),
            NOTIFICATION_KEYS,
            user_input,
            _validate_notifications,
        )

    async def _async_section(
        self,
        step_id: str,
        schema: probatio.Schema,
        keys: tuple[str, ...],
        user_input: dict[str, Any] | None,
        validator: Validator | None,
    ) -> ConfigFlowResult:
        """Show or save one options page."""
        errors: dict[str, str] = {}
        if user_input is not None and (
            validator is None or not (errors := validator(user_input))
        ):
            return self.async_create_entry(
                data=_replace_section(self.config_entry.options, keys, user_input)
            )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            errors=errors,
        )


# ---------------------------------------------------------------------------
# Subentry flows
# ---------------------------------------------------------------------------


class ZoneSubentryFlow(ConfigSubentryFlow):
    """Add or reconfigure a controllable zone."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a zone."""
        entry = self._get_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            if any(
                sub.unique_id == user_input[CONF_CLIMATE]
                for sub in entry.subentries.values()
            ):
                return self.async_abort(reason="already_configured")
            if not (errors := _validate_zone(entry, user_input, None)):
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data=_clean(user_input),
                    unique_id=user_input[CONF_CLIMATE],
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                ZONE_SCHEMA, user_input or {}
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Reconfigure a zone."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None and not (
            errors := _validate_zone(entry, user_input, subentry.subentry_id)
        ):
            return self.async_update_and_abort(
                entry,
                subentry,
                title=user_input[CONF_NAME],
                data=_clean(user_input),
                unique_id=user_input[CONF_CLIMATE],
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                ZONE_SCHEMA, user_input or subentry.data
            ),
            errors=errors,
        )


class AtticSubentryFlow(ConfigSubentryFlow):
    """Add or reconfigure the attic (at most one; REQUIREMENTS 4.7, 10.3)."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add the attic."""
        entry = self._get_entry()
        if entry.get_subentries_of_type(SUBENTRY_ATTIC):
            return self.async_abort(reason="attic_already_configured")
        errors: dict[str, str] = {}
        if user_input is not None and not (
            errors := _validate_attic(entry, user_input, None)
        ):
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data=user_input,
                unique_id=ATTIC_UNIQUE_ID,
            )
        default_name = "Mansarda" if self.hass.config.language == "it" else "Attic"
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                ATTIC_SCHEMA, user_input or {CONF_NAME: default_name}
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Reconfigure the attic."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None and not (
            errors := _validate_attic(entry, user_input, subentry.subentry_id)
        ):
            return self.async_update_and_abort(
                entry, subentry, title=user_input[CONF_NAME], data=user_input
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                ATTIC_SCHEMA, user_input or subentry.data
            ),
            errors=errors,
        )

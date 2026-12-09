"""Constants for the Multizone Heating integration."""

from __future__ import annotations

import logging
from typing import Final

DOMAIN: Final = "multizone_heating"

LOGGER: Final = logging.getLogger(__package__)

# Config subentry types (REQUIREMENTS section 6)
SUBENTRY_ZONE: Final = "zone"
SUBENTRY_ATTIC: Final = "attic"
ATTIC_UNIQUE_ID: Final = "attic"

# Config entry minor version: 2 = entity ids of REQUIREMENTS 10.30 (phase 11)
CONFIG_MINOR_VERSION: Final = 2

# Actions (REQUIREMENTS 10.29)
SERVICE_GENERATE_DASHBOARD: Final = "generate_dashboard"

# Configuration keys — General (entry options)
CONF_VALVE_ACTUATOR: Final = "valve_actuator"
CONF_CYCLE_SECONDS: Final = "cycle_seconds"
CONF_MIN_RUN_MINUTES: Final = "min_run_minutes"
CONF_ENGAGE_THRESHOLD: Final = "engage_threshold"
CONF_RELEASE_THRESHOLD: Final = "release_threshold"

# Configuration keys — Energy / PV (entry options)
CONF_GRID_SENSOR: Final = "grid_sensor"
CONF_GRID_INVERT: Final = "grid_invert_sign"
CONF_HEAT_PUMP_POWER: Final = "heat_pump_power"
CONF_BOOST_THRESHOLD: Final = "boost_threshold"
CONF_BOOST_HYSTERESIS: Final = "boost_hysteresis"
CONF_FILTER_TAU: Final = "filter_tau"
CONF_BOOST_START_DELAY: Final = "boost_start_delay"
CONF_BOOST_STOP_DELAY: Final = "boost_stop_delay"
CONF_WEATHER: Final = "weather_entity"
CONF_CLOUD_THRESHOLD: Final = "cloud_threshold"
CONF_USE_SUNSET: Final = "use_sunset"

# Configuration keys — Notifications (entry options, REQUIREMENTS 10.4)
CONF_NOTIFY_SERVICES: Final = "notify_services"
CONF_NOTIFY_ENTITIES: Final = "notify_entities"
CONF_NOTIFY_REPEAT: Final = "notify_repeat"

# Configuration keys — Zone subentry ("name" is homeassistant.const.CONF_NAME)
CONF_CLIMATE: Final = "climate_entity"
CONF_INPUT: Final = "input_entity"
CONF_OUTPUT: Final = "output_entity"
CONF_LIMIT_SWITCH: Final = "limit_switch_entity"
CONF_STATUS_TEXT: Final = "status_text_entity"
CONF_DELTA: Final = "delta"
CONF_TMIN: Final = "tmin"
CONF_TMAX: Final = "tmax"
CONF_TBOOST: Final = "tboost"

# Configuration keys — Attic subentry (also uses CONF_LIMIT_SWITCH)
CONF_ATTIC_CLIMATES: Final = "climate_entities"

# General (REQUIREMENTS sections 4, 6)
DEFAULT_CYCLE_SECONDS: Final = 60
DEFAULT_MIN_RUN_MINUTES: Final = 60
DEFAULT_ENGAGE_THRESHOLD: Final = 0.2  # °C
DEFAULT_RELEASE_THRESHOLD: Final = 0.3  # °C

# Energy / PV boost (REQUIREMENTS sections 4.5, 6)
DEFAULT_HEAT_PUMP_POWER_KW: Final = 1.35
DEFAULT_BOOST_THRESHOLD_KW: Final = 1.5
DEFAULT_BOOST_HYSTERESIS_KW: Final = 0.3
DEFAULT_FILTER_TAU_MINUTES: Final = 10
DEFAULT_BOOST_START_DELAY_MINUTES: Final = 5
DEFAULT_BOOST_STOP_DELAY_MINUTES: Final = 10
DEFAULT_CLOUD_THRESHOLD_PERCENT: Final = 70
DEFAULT_USE_SUNSET: Final = True

# PV boost inputs (phase 5). Plain strings instead of imports from the sun and
# weather integrations, which are optional (REQUIREMENTS 2).
SUN_ENTITY: Final = "sun.sun"
SUN_STATE_BELOW_HORIZON: Final = "below_horizon"
SUN_ATTR_NEXT_SETTING: Final = "next_setting"
WEATHER_DOMAIN: Final = "weather"
WEATHER_SERVICE_GET_FORECASTS: Final = "get_forecasts"
WEATHER_FORECAST_HOURLY: Final = "hourly"
WEATHER_ATTR_FORECAST: Final = "forecast"
WEATHER_ATTR_FORECAST_TIME: Final = "datetime"
WEATHER_ATTR_CLOUD_COVERAGE: Final = "cloud_coverage"
# Entity selector filter: weather entities with hourly forecasts
WEATHER_FEATURE_FORECAST_HOURLY: Final = "weather.WeatherEntityFeature.FORECAST_HOURLY"
# Hourly forecasts: one call every 15 minutes is enough (max 4 per hour)
WEATHER_CACHE_MINUTES: Final = 15
# Each hourly forecast covers one hour from its datetime (REQUIREMENTS 10.11)
FORECAST_PERIOD_MINUTES: Final = 60

# Zone (REQUIREMENTS sections 3, 6, 10.1)
DEFAULT_ZONE_DELTA: Final = 0.5  # °C
DEFAULT_ZONE_TMIN: Final = 15.0  # °C
DEFAULT_ZONE_TMAX: Final = 30.0  # °C
DEFAULT_ZONE_TBOOST: Final = 24.0  # °C

# Attic (REQUIREMENTS sections 2, 6, 10.3)
ATTIC_MIN_THERMOSTATS: Final = 1
ATTIC_MAX_THERMOSTATS: Final = 3

# Estimator (REQUIREMENTS section 5)
# Rise confirmed at T0 + 0.2 °C: one 0.1 °C sensor step is just noise (10.36)
ESTIMATOR_RISE_STEP: Final = 0.2  # °C
ESTIMATOR_MEDIAN_WINDOW: Final = 5
ESTIMATOR_RISE_CONFIRM_CYCLES: Final = 3
ESTIMATOR_MIN_SLOPE_MINUTES: Final = 15
ESTIMATOR_HISTORY_DAYS: Final = 7

# Anomalies (REQUIREMENTS sections 4.1, 7)
# "Forced zone not heating": fixed limit, not based on the estimates (10.35)
NO_HEAT_TIMEOUT_MINUTES: Final = 60
# Valve status text of a zone: these keywords mean a fault
VALVE_FAULT_KEYWORDS: Final = ("GUASTO", "ERRORE")

# Notifications (REQUIREMENTS sections 6, 7, 10.4)
DEFAULT_NOTIFY_REPEAT_MINUTES: Final = 30
# Plain strings like sun/weather: the notify actions are called by name
NOTIFY_DOMAIN: Final = "notify"
NOTIFY_SERVICE_SEND_MESSAGE: Final = "send_message"
NOTIFY_ATTR_MESSAGE: Final = "message"
NOTIFY_ATTR_TITLE: Final = "title"
# Upper bound for one notify call (mobile_app goes through the cloud)
NOTIFY_CALL_TIMEOUT: Final = 10.0  # s

# Input ranges for the UI (min, max, step)
# Max 120 s: well below the >3 min valve closing time (REQUIREMENTS 10.8)
RANGE_CYCLE_SECONDS: Final = (10, 120, 1)
RANGE_MIN_RUN_MINUTES: Final = (0, 240, 1)
RANGE_THRESHOLD: Final = (0.0, 2.0, 0.1)  # engage / release, °C
RANGE_HEAT_PUMP_POWER: Final = (0.1, 20.0, 0.01)  # kW
RANGE_BOOST_THRESHOLD: Final = (0.1, 20.0, 0.1)  # kW
RANGE_BOOST_HYSTERESIS: Final = (0.0, 5.0, 0.1)  # kW
RANGE_FILTER_TAU: Final = (1, 120, 1)  # min
RANGE_BOOST_DELAY: Final = (0, 120, 1)  # min
RANGE_PERCENT: Final = (0, 100, 1)
RANGE_ZONE_DELTA: Final = (0.1, 5.0, 0.1)  # °C
RANGE_ZONE_TEMPERATURE: Final = (0.0, 40.0, 0.5)  # Tmin / Tmax / Tboost, °C
RANGE_NOTIFY_REPEAT: Final = (1, 1440, 1)  # min

# Legacy notify services that are not user targets (REQUIREMENTS 10.4)
NOTIFY_EXCLUDED_SERVICES: Final = frozenset({"send_message", "persistent_notification"})

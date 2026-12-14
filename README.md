# Multizone Heating

[Italiano](README.it.md)

Home Assistant custom integration that **supervises** a multi-zone heat pump
heating system. **Heating only**: there is no cooling logic.

The integration does not replace the thermostats or the existing valve and
heat pump control. It reads the zones and, when it is worth it, **forces**
some zones through a dedicated output wired in parallel with their
thermostat. The goals are fewer heat pump starts (aggregation and minimum run
time) and more self-consumption of photovoltaic energy (PV boost). It never
commands the **valve actuator** (the switch that turns the heat pump on).

## Contents

- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [System prerequisites checklist](#system-prerequisites-checklist)
- [Configuration](#configuration)
- [Entities](#entities)
- [Dashboard](#dashboard)
- [Notifications](#notifications)
- [Logs](#logs)
- [Commissioning test](#commissioning-test)
- [Known limitations](#known-limitations)
- [Development](#development)
- [Releases](#releases)
- [License](#license)

## How it works

A control cycle runs every 60 s (configurable, 10–120 s) and, in order:

1. **Reads and validates** all the entities. A zone whose thermostat, demand
   sensor or forcing output is unavailable is **excluded**: it is never forced
   and an anomaly is raised. A valve status containing `GUASTO` or `ERRORE`,
   or a temperature below the zone minimum, also raises an anomaly.
   A low temperature is only notified: there is no frost protection.
2. **Tracks the heat pump run.** The heat pump state is read from the valve
   actuator. The start time is saved, so the minimum run time survives a
   restart of Home Assistant. Starts are also counted per day.
3. **Minimum run time** (default 60 min). Every zone that was active during
   the current run stays forced until the minimum run time has elapsed, even
   if it is satisfied. A calling zone is forced only once its thermostat
   stops calling.
4. **Aggregation.** Once a calling zone gets close to its setpoint (setpoint −
   0.2 °C), every other zone below its setpoint is forced too, so they heat
   during the same run. An aggregated zone is released at setpoint + 0.3 °C,
   but only after the minimum run time.
5. **PV boost** (only with a grid exchange sensor). The surplus is computed as
   `−grid exchange + heat pump power` (the power counts only while the heat
   pump runs), never below 0 (importing from the grid means no surplus), and
   filtered (τ = 10 min). The boost starts after the filtered
   surplus has stayed ≥ 1.5 kW for 5 min. It ends after the filtered surplus
   has stayed below 1.2 kW for 10 min. With the heat pump off, a boost also
   needs the next sunset to be at least the minimum run time away and,
   optionally, a forecast cloud coverage ≤ 70 %. During a boost every zone
   below its boost temperature is forced.
6. **Actuation.** The forced zones get `switch.turn_on` on their forcing
   output **at every cycle**, which renews the Auto OFF timer of the output.
   Zones no longer forced get `switch.turn_off`. A zone is never forced at or
   above its maximum temperature.
7. **Estimator** (diagnostics only). For every zone and attic thermostat it
   measures dead time and heating rate, and for every zone the real switching
   thresholds of the thermostat. The temperature counts as rising when its
   filtered value stays at least 0.2 °C above the start for 3 cycles, so a
   single 0.1 °C sensor step is not taken for a rise. The exposed values are 7-day means; every
   estimate also shows its last measured value and when it was measured, and
   the **Estimator state** sensor shows the measurement in progress and how
   the last one ended.

With **Control active** off, the integration still reads, computes,
estimates, logs and notifies, but **sends no command**: the DEBUG log shows
what it would have done.

The **attic** (a zone with its own thermostats) is optional. Its demand
counts for the heat pump run, the minimum run time and the system state. It
cannot be forced, so it is never forced, aggregated or boosted. Its specific
logic will be defined later.

## Requirements

- Home Assistant **2026.12.0** or newer.
- Temperatures in **°C**. With another unit system the integration logs a
  warning and does not convert anything.
- Per zone: a `climate` thermostat, a `binary_sensor` that is on when the
  thermostat calls (natural demand), a free `switch` wired in parallel with
  the thermostat (forcing output), and the valve limit switch
  (`binary_sensor`). A valve status entity (`text` or `sensor`) is optional.
- The valve actuator: a `switch` that is on while the heat pump runs.
- Optional: a grid exchange power sensor (W or kW), a `weather` entity with
  hourly forecasts, `sun.sun`, notify actions or notify entities.

## Installation

1. In HACS (the Marketplace), add
   `https://github.com/giuseppelafortezza/multizone_heating` as a
   **custom repository** of type **Integration**.
2. Install **Multizone Heating** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for
   **Multizone Heating**. Only one instance can be configured.

## System prerequisites checklist

Check these before turning on **Control active**:

- [ ] The thermostat demand of every zone is read independently of its
      forcing output (for example an input in **detached** mode), so that
      forcing a zone does not change its natural demand.
- [ ] **Auto OFF = 600 s** on every forcing output. Every `turn_on` from Home
      Assistant restarts the timer, so if Home Assistant stops, every forcing
      ends within 10 minutes.
- [ ] The valve and heat pump control treats the zone demand as **thermostat
      demand OR forcing output**. This change is outside the scope of this
      project.
- [ ] All the required entities are enabled in Home Assistant: thermostat
      demand sensors, forcing outputs, limit switches, valve status (if used).

## Configuration

The first setup has three pages: General, Energy/PV, Notifications. All
settings can be changed later without reinstalling:

- **Configure** opens a menu with General, Energy/PV and Notifications.
- Zones and attic are added from the integration page (**Add zone**,
  **Add attic**) and changed with **Reconfigure**.

Every change reloads the integration.

### General

| Field | Default | Notes |
|---|---|---|
| Valve actuator | — | Switch that shows whether the heat pump is on. Only read, never commanded. |
| Cycle duration | 60 s | 10–120 s: it must stay well below the valve closing time (> 3 min). |
| Minimum run time | 60 min | |
| Aggregation engage threshold | 0.2 °C | |
| Aggregation release threshold | 0.3 °C | |

### Energy / PV

| Field | Default | Notes |
|---|---|---|
| Grid exchange sensor | — | Optional. Positive = import, negative = export, W or kW. Without it the PV boost is disabled. |
| Invert sign | off | Enable if your sensor is positive when exporting. |
| Heat pump power | 1.35 kW | Nominal electrical power. |
| Boost threshold | 1.5 kW | |
| Boost hysteresis | 0.3 kW | Must be lower than the threshold. |
| Filter time constant | 10 min | |
| Boost start delay | 5 min | |
| Boost stop delay | 10 min | |
| Weather | — | Optional, only entities with hourly forecasts. Read at most every 15 min and never at night. |
| Cloud coverage threshold | 70 % | The highest forecast covering the next hour is used. |
| Use sunset | on | Requires `sun.sun`. If it is missing the check is skipped. |

### Zone (one per zone)

| Field | Default | Notes |
|---|---|---|
| Name | — | e.g. Living. |
| Thermostat | — | `climate` (current temperature and setpoint). |
| Thermostat demand | — | Binary sensor on when the thermostat calls (natural demand). |
| Forcing output | — | Switch in parallel with the thermostat. Owned by the integration: do not use it elsewhere. |
| Valve limit switch | — | Binary sensor on when the zone valve is open. |
| Valve status (optional) | — | Text entity. If it contains `GUASTO` or `ERRORE`: anomaly and system state `Error`. It does not affect forcing. |
| Boost re-entry delta | 0.5 °C | |
| Minimum temperature | 15 °C | Below it: anomaly (notification only). |
| Maximum temperature | 30 °C | Safety limit: the zone is never forced at or above it. |
| Boost temperature | 24 °C | Must satisfy minimum < boost < maximum. |

### Attic (optional, at most one)

| Field | Notes |
|---|---|
| Name | e.g. Attic. |
| Thermostats | 1 to 3 `climate` entities, used only for the estimates. |
| Demand limit switch | Binary sensor on when the attic calls for heat (for example its valve limit switch). |

### Notifications

| Field | Default | Notes |
|---|---|---|
| Notify actions | — | Legacy actions, e.g. `notify.mobile_app_phone`. |
| Notify entities | — | `notify` entities, used with `notify.send_message`. |
| Repeat interval | 30 min | Minimum time before the same anomaly is notified again. |

Do not select the same target in both lists (for example `notify.phone` as
an action and as an entity): every notification would arrive twice, so the
page refuses to save. Pick only one: the notify entity is the newer method,
but it shows the title only if the entity supports it; the legacy action
always shows it. Targets with different names that reach the same device (a
group, `notify.notify`) are not detected.

## Entities

Entity names follow the Home Assistant language (English or Italian). Entity
ids are **always in English** and follow one scheme:

- global: `<domain>.multizone_heating_<name>`;
- zone: `<domain>.multizone_heating_zone_<zone>_<name>`, where `<zone>` is the
  zone name in entity id form ("Camera da letto" → `camera_da_letto`);
- attic: `<domain>.multizone_heating_attic_<thermostat>_<name>`, where
  `<thermostat>` is the object id of the climate entity.

If you rename an entity, or a zone with **Reconfigure**, the entity ids stay
as they are, as usual in Home Assistant.

### Global (device "Multizone Heating")

| Entity | Entity id | Notes |
|---|---|---|
| System state | `sensor.multizone_heating_system_state` | `Error`, `Boost`, `Minimum run time`, `Aggregation`, `Demand`, `Off`, in this priority. Attributes: control active, forced zones with their reasons, minimum run time remaining. |
| Heat pump on | `binary_sensor.multizone_heating_heat_pump_on` | The valve actuator read in the last cycle; unavailable when the actuator is. |
| Filtered surplus | `sensor.multizone_heating_filtered_surplus` | kW. Only with a grid sensor. |
| Heat pump starts today | `sensor.multizone_heating_heat_pump_starts_today` | |
| Minimum run time remaining | `sensor.multizone_heating_minimum_run_time_remaining` | min. |
| Heat pump running time | `sensor.multizone_heating_heat_pump_running_time` | min since the heat pump started, 0 when it is off. Same start as the minimum run time, kept across restarts. |
| Boost active | `binary_sensor.multizone_heating_boost_active` | Only with a grid sensor. Attributes: zones, raw surplus, sunset and cloud checks. |
| Boost available | `binary_sensor.multizone_heating_boost_available` | Diagnostic, only with a grid sensor. Attributes: blocked by, checks, start delay remaining. |
| Control active | `switch.multizone_heating_control_active` | Config. **Off at the first installation.** |
| Notifications | `switch.multizone_heating_notifications` | Config. General switch. |
| Boost notifications | `switch.multizone_heating_boost_notifications` | Config. |
| Anomaly notifications | `switch.multizone_heating_anomaly_notifications` | Config. |
| System state notifications | `switch.multizone_heating_system_state_notifications` | Config. |

The switches keep their state across restarts. The notification switches are
on at the first installation.

### Per zone (one device per zone)

Entity ids start with `multizone_heating_zone_<zone>_`, for example
`sensor.multizone_heating_zone_camera_da_letto_forcing_reason`.

| Entity | Entity id (end) | Notes |
|---|---|---|
| Natural demand | `binary_sensor…_natural_demand` | The thermostat demand sensor. |
| Forced | `binary_sensor…_forced` | |
| Valve open | `binary_sensor…_valve_open` | The valve limit switch read in the last cycle; unavailable when the limit switch is. |
| Forcing reason | `sensor…_forcing_reason` | `None`, `Aggregation`, `Minimum run time`, `Boost` or their combinations. |
| Current temperature | `sensor…_current_temperature` | °C. The thermostat temperature read in the last cycle. |
| Setpoint | `sensor…_setpoint` | °C. The thermostat setpoint read in the last cycle. |
| Applied setpoint | `sensor…_applied_setpoint` | °C. The temperature the zone heats towards: the boost temperature while the zone is in boost (if above the thermostat setpoint), otherwise the thermostat setpoint. Attribute `source`: `thermostat` or `boost`. Also computed with Control active off (what would be applied). |
| Distance from setpoint | `sensor…_distance_from_setpoint` | °C. Temperature − setpoint: negative below the setpoint, positive above it. |
| Dead time | `sensor…_dead_time` | min, diagnostic. 7-day mean. |
| Heating rate | `sensor…_heating_rate` | °C/h, diagnostic. 7-day mean. |
| Measured on threshold | `sensor…_measured_on_threshold` | °C, diagnostic. Temperature − setpoint when the thermostat starts calling. |
| Measured off threshold | `sensor…_measured_off_threshold` | °C, diagnostic. Temperature − setpoint when it stops calling. |
| Estimator state | `sensor…_estimator_state` | Diagnostic. `Idle`, `Waiting for the rise`, `Measuring the heating rate` or `Run not measured` (see below). |

### Attic (only if configured)

For every attic thermostat: **Dead time {thermostat}**, **Heating rate
{thermostat}** and **Estimator state {thermostat}** (diagnostic), for example
`sensor.multizone_heating_attic_airleaf_1_dead_time`.

### Estimates and estimator state

The estimates are `unknown` until the first valid measurement. Their
attributes show the days with data, the number of measurements, and the
**last value** (`last_value`) with its time (`last_measured`): the time
changes at every new measurement, even when the 7-day mean does not (the
thermostat thresholds are often always the same, for example −0.5 / +0.5).

**Estimator state** tells why dead time and heating rate may stay `unknown`:

| State | Meaning |
|---|---|
| Idle | Valve closed or heat pump off. |
| Waiting for the rise | Valve open with the heat pump on: waiting for the temperature to rise (dead time). |
| Measuring the heating rate | Dead time recorded; the heating rate is recorded when the valve closes or the heat pump stops. |
| Run not measured | Heating, but this run is not measured (already in progress at start, or discarded): the next one starts after the valve closes. |

Attributes: `run_start` (start of the run being measured) and the outcome of
the last run: `last_outcome`, `last_outcome_time`, `last_run_minutes`. The
outcome is one of: *Recorded* (dead time and heating rate), *Too short for
the heating rate* (less than 15 minutes of rise: dead time only), *Ended
without a rise*, *Discarded: temperature unavailable*, *Discarded: valve or
heat pump unavailable*, *Skipped: already in progress at start*. Last values
and last outcome are kept across restarts.

### Update from 0.1.1 or earlier

Version 0.1.2 renames the existing entities **once** to the scheme above
(for example `sensor.camera_da_letto_forcing_reason` →
`sensor.multizone_heating_zone_camera_da_letto_forcing_reason`). History and
statistics follow the new ids. **Update the dashboards, automations and
scripts that use the old ids.** If a new id is already used by another
entity, that entity is not renamed and the log shows a WARNING.

## Dashboard

The action **Multizone Heating: Generate dashboard**
(`multizone_heating.generate_dashboard`) returns a ready-made dashboard built
from your configuration and the real entity ids:

1. **Settings → Dashboards → Add dashboard → New dashboard from scratch**.
   Set the **URL** to `dashboard-heating` (with Home Assistant in Italian:
   `dashboard-riscaldamento`), or note the URL you choose.
2. **Developer tools → Actions**, choose *Multizone Heating: Generate
   dashboard*, set the options (all optional) and **Perform action**:

   | Option | Values | Default |
   |---|---|---|
   | Layout (`layout`) | `vertical`: the cards of each section one below the other; `horizontal`: the cards side by side, each section spans the whole width | `vertical` |
   | Style (`style`) | `native`: standard `vertical-stack` / `horizontal-stack` cards; `stack_in_card`: each section in a single card without inner borders | `native` |
   | Dashboard URL (`dashboard_url`) | URL of step 1, used by the **Estimator** buttons (lowercase letters, digits, `_` and at least one `-`) | `dashboard-` + dashboard title |

3. Copy the whole response, open the dashboard, **⋮ → Edit dashboard → ⋮ →
   Raw configuration editor**, paste and save.

Example in YAML mode:

```yaml
action: multizone_heating.generate_dashboard
data:
  layout: horizontal
  style: stack_in_card
  dashboard_url: dashboard-heating
```

The **Stack in card** style needs the custom card
[vertical-stack-in-card](https://github.com/ofekashery/vertical-stack-in-card)
(HACS → Frontend). Without it the dashboard shows "Custom element doesn't
exist". The native style needs nothing.

Every section is a single stack card with the section title:

- **System**: state; Control active (tap to toggle) and heat pump on side by
  side; heat pump running time, minimum run time remaining, starts today;
- **Photovoltaics** (only with a grid sensor): filtered surplus and boost
  active side by side; boost available, blocked by, start delay remaining,
  zones in boost;
- **one section per zone**: current temperature and applied setpoint with
  its source (thermostat or boost) side by side; distance from the setpoint
  as a gauge from −3 to +3 °C (blue below, green between the engage and
  release thresholds you configured, red above); setpoint, natural demand,
  forced, forcing reason, valve open; the **Estimator** button;
- **Attic** (only if configured): the **Estimator** button.

The **Estimator** button opens a subview (hidden from the top bar, with a
back arrow) with the 7-day estimates, the estimator state and the outcome of
the last run of the zone, or of the attic thermostats. If the button opens
an empty page, the dashboard URL does not match `dashboard_url`: run the
action again with the right URL.

Titles are in the Home Assistant language; disabled entities are left out (a
zone with all estimates disabled has no Estimator button). Run the action
again after adding or removing a zone.

## Notifications

A notification is sent only when the **Notifications** switch and the switch
of its category are both on. Notifications are also sent while Control
active is off.

- **Boost**: one at the start and one at the end, with the filtered surplus
  and the zones involved.
- **Anomalies**: valve status fault, unavailable entities (zone, valve
  actuator, attic limit switch, grid sensor, all zones), temperature below the
  minimum, zone at the maximum temperature, heat pump stopped before the
  minimum run time (with the cause), forced zone not heating.

  A zone is "not heating" when it is forced, its valve is open, the heat pump
  is on and its temperature has not risen (+0.2 °C) within a fixed 60 minutes
  from the valve opening. The limit does not depend on the estimates.

  Anomalies of the same cycle are grouped in one message. An anomaly is sent
  when it appears, then repeated every repeat interval while it stays active.
  It is never sent twice within the interval. A resolved anomaly is only
  logged.
- **System state**: at every change. After a restart or a reload a
  notification is sent only if the state differs from the last one notified.

Texts follow the Home Assistant language (English or Italian).

## Logs

The logger is `custom_components.multizone_heating`:

- **DEBUG**: every cycle, one line per zone, commands, "would have done"
  decisions, boost details, notifications sent or suppressed.
- **INFO**: state changes, forced zones, heat pump start/stop, boost
  start/end, recorded estimates, resolved anomalies.
- **WARNING**: anomalies, when they appear.
- **ERROR**: failed commands or notifications.

To see the details, add this to `configuration.yaml` and restart:

```yaml
logger:
  default: warning
  logs:
    custom_components.multizone_heating: debug
```

## Commissioning test

Do these steps in order, after the [prerequisites
checklist](#system-prerequisites-checklist) and with the DEBUG log enabled.

1. **Dry run.** Leave **Control active** off for at least a day. In the log,
   check the `Control inactive, would have done: …` lines and the per-zone
   lines (`T`, `SP`, `R`, `D`, forced, reasons). They must match what you
   expect from the rules above.
2. **Forcing.** Turn on **Control active**. Raise the setpoint of a zone until
   its thermostat calls and the heat pump starts. Then lower it until the
   thermostat stops calling. The zone must become **Forced** with reason
   `Minimum run time`. Its forcing output must be on and renewed every cycle
   (one `turn_on` per cycle in the log). The valve and the heat pump must stay
   on through the existing valve control.
3. **Fallback.** While a zone is forced, stop Home Assistant or disable the
   integration. The forcing output must turn off by itself within 10 minutes
   (Auto OFF).
4. **Restart during the minimum run time.** Restart Home Assistant while
   **Minimum run time remaining** is above zero. After the restart the log
   shows `Run state restored: heat pump on since …`, and the remaining time
   continues from where it was instead of starting again.
5. **PV boost.** Simulate the surplus with a test sensor, for example:

   ```yaml
   input_number:
     test_grid_power:
       name: Test grid power
       min: -5000
       max: 5000
       step: 100
       unit_of_measurement: W

   template:
     - sensor:
         - name: Test grid exchange
           unit_of_measurement: W
           device_class: power
           state: "{{ states('input_number.test_grid_power') }}"
   ```

   Select **Test grid exchange** as the grid exchange sensor and set the
   input to −3000 W (export).
   - **Filtered surplus** must rise and **Boost available** must turn on. Its
     **Start delay remaining** attribute counts down from 5 minutes.
   - **Boost active** must turn on after the start delay, and the zones below
     their boost temperature must be forced.
   - Then set the input to +500 W (import). The boost must end only after the
     filtered surplus has stayed below the threshold minus the hysteresis for
     the stop delay.

   With the heat pump off, the boost does not start if sunset is closer than
   the minimum run time or, with a weather entity, the forecast is too cloudy.
   The log tells which check postponed it. At the end, select the real grid
   sensor again.
6. **Sensor update rate.** In the history, check how often the grid sensor and
   the `current_temperature` of the thermostats change. If they update much
   less often than the cycle (for example every 5 minutes), the filtered
   surplus counts the same value several times and the dead time can come out
   a few minutes longer (see [Known limitations](#known-limitations)).
7. **Test notification.** With the notification switches on, set the minimum
   temperature of a zone above its current temperature. Keep it below the
   boost temperature. A "temperature below the minimum" notification must
   reach every configured target, in the Home Assistant language. Then set
   the minimum temperature back.

## Known limitations

- **No frost protection and no cooling.** A low temperature is only notified.
- **Valve actuator unavailable at startup.** No output command is sent until
  the valve actuator has been read once. Outputs left on fall back within
  10 minutes thanks to the Auto OFF.
- **Sensors updating rarely.** The surplus filter and the estimator use the
  last value read at every cycle. A sensor that updates every few minutes
  makes the filter count the same value several times and can make the dead
  time a few minutes longer.
- **Restart during a heating run.** Measurements in progress are not saved.
  If Home Assistant restarts while a zone is heating, that run is not
  measured, so the "forced zone not heating" anomaly cannot be raised until
  the next run.
- **Notification lost during a reload.** If the integration reloads (any
  configuration change) or Home Assistant stops exactly while a notification
  is being sent, that notification is lost. It comes back with the next
  reminder if the anomaly is still active.
- **Attic.** Its specific logic is not implemented yet (extension point in
  `engine.py`).

## Development

```bash
uv venv --python 3.14
uv pip install -r requirements_test.txt
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

`engine.py` and `estimator.py` are pure logic and do not import Home
Assistant. The CI (`.github/workflows/validate.yml`) runs hassfest and the
HACS action.

The integration icon (`custom_components/multizone_heating/brand/icon.png`
and `icon@2x.png`) is drawn by `scripts/make_brand_icon.py`:

```bash
.venv/bin/python scripts/make_brand_icon.py
```

## Releases

Every GitHub release must include `hacs.json`: since Home Assistant 2026.11
HACS is the built-in Marketplace and needs it to install and update the
integration. Update `version` in `manifest.json` before each release.

## License

[MIT](LICENSE)

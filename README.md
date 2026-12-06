# Multizone Heating

[Italiano](README.it.md)

> **Work in progress** — this README is a placeholder. Full documentation
> (configuration, entities, commissioning checklist) will be written in Phase 8.

Home Assistant custom integration that supervises a multi-zone heat pump
heating system driven by Shelly devices and the existing TA1 script.
Heating only.

## Installation (HACS / Marketplace)

1. In Home Assistant, add this repository as a custom repository of type
   **Integration**.
2. Install **Multizone Heating** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for
   **Multizone Heating**.

Requires Home Assistant **2026.12.0** or newer.

## Releases

Every GitHub release must include `hacs.json`: since Home Assistant 2026.11
HACS is the built-in Marketplace and needs it to install and update the
integration.

## License

[MIT](LICENSE)

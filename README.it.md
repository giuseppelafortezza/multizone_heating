# Multizone Heating

[English](README.md)

> **Lavori in corso** — questo README è provvisorio. La documentazione completa
> (configurazione, entità, checklist di messa in servizio) verrà scritta nella Fase 8.

Integrazione custom per Home Assistant che supervisiona un impianto di
riscaldamento multizona a pompa di calore comandato da dispositivi Shelly e
dallo script TA1 esistente. Solo riscaldamento.

## Installazione (HACS / Marketplace)

1. In Home Assistant aggiungi questo repository come repository custom di tipo
   **Integrazione**.
2. Installa **Multizone Heating** e riavvia Home Assistant.
3. Vai in **Impostazioni → Dispositivi e servizi → Aggiungi integrazione** e
   cerca **Multizone Heating**.

Richiede Home Assistant **2026.12.0** o successivo.

## Release

Ogni release GitHub deve includere `hacs.json`: da Home Assistant 2026.11
HACS è il Marketplace integrato e ne ha bisogno per installare e aggiornare
l'integrazione.

## Licenza

[MIT](LICENSE)

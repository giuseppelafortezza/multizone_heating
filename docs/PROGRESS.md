# Multizone Heating — Avanzamento

| Fase | Contenuto | Stato |
|---|---|---|
| 0 | Scheletro repo, REQUIREMENTS, PROGRESS, `.clinerules`, manifest, hacs.json, CI | ✅ Completata — in attesa di approvazione |
| 1 | Config flow, subentries zone e mansarda, options, traduzioni | ⏳ Da fare |
| 2 | `engine.py` + test | ⏳ Da fare |
| 3 | `controller.py` | ⏳ Da fare |
| 4 | Entità | ⏳ Da fare |
| 5 | Boost | ⏳ Da fare |
| 6 | `estimator.py` + storage + diagnostica + test | ⏳ Da fare |
| 7 | Notifiche e log | ⏳ Da fare |
| 8 | Revisione, README, checklist | ⏳ Da fare |

---

## Fase 0 — Scheletro repository

### Fatto
- `docs/REQUIREMENTS.md`: sezioni 1–8 del prompt copiate **alla lettera** (estratte con `sed`, righe 24–181), più la sezione 10 "Chiarimenti approvati".
- `.clinerules`: regole del prompt più le regole su git/GitHub (solo l'utente) e sul messaggio di commit a fine fase.
- `custom_components/multizone_heating/`:
  - `manifest.json`: `domain`, `name`, poi chiavi in ordine alfabetico; `config_flow: true`, `integration_type: service`, `iot_class: calculated`, `single_config_entry: true`, `requirements: []`, `version: 0.1.0`.
  - `const.py`: dominio, logger e tutti i default dei requisiti (incluso `Tboost` = 24 °C).
  - `__init__.py`: `async_setup_entry` / `async_unload_entry` minimi con alias tipizzato `MultizoneHeatingConfigEntry = ConfigEntry[MultizoneHeatingData]` per `entry.runtime_data`.
  - `config_flow.py`: passo `user` provvisorio (solo conferma).
  - `strings.json`, `translations/en.json`, `translations/it.json`.
- `hacs.json` (`homeassistant: 2026.12.0`, `render_readme`).
- `.github/workflows/validate.yml`: job `hassfest` e job `hacs/action` (`category: integration`, `ignore: brands`); su push, PR, giornaliero e manuale.
- `README.md`, `README.it.md` provvisori; `LICENSE` (MIT).
- Strumenti: `pyproject.toml` (ruff + pytest), `requirements_test.txt`, `tests/` con 3 test (JSON validi e traduzioni allineate a `strings.json`; setup/unload; config flow con istanza singola).

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → 3 passed.
- hassfest e HACS: eseguibili solo in CI su GitHub, dopo il push dell'utente.

### Decisioni prese
- Vedi `docs/REQUIREMENTS.md` sezione 10 (Tboost 24 °C, sensore rete opzionale, mansarda 1–3 AirLeaf, notifiche legacy + entità, HA ≥ 2026.12.0, `ignore: brands`, git solo utente).
- `iot_class: calculated`: l'integrazione legge e comanda solo entità già presenti in HA.
- `integration_type: service`.
- `icons.json` rimandato alla Fase 4 (sarà riempito con le icone delle entità).
- Ambiente di sviluppo: `uv venv --python 3.14`.

### Cosa resta
- Fase 1: config flow completo con subentries (zone, mansarda), options flow, traduzioni.

### Problemi aperti
1. **Segnaposto `OWNER`** in `manifest.json` (`codeowners`, `documentation`, `issue_tracker`) e in `LICENSE`: da sostituire con username e repository reali **prima del primo push**, altrimenti i link e i codeowner non sono validi.
2. **Versione di HA nei test locali**: `pytest-homeassistant-custom-component` 0.13.375 installa `homeassistant` **2026.10.4**, non la 2026.12. Non ho potuto verificare se esiste un plugin per la 2026.12 compatibile con Python 3.14 (il dry-run di `uv` richiede approvazione). Non blocca la Fase 0; da riverificare in Fase 1, dove le API dei subentries vanno testate sull'ultima versione.
3. **Azione HACS dopo il Marketplace integrato (HA 2026.11)**: non ho trovato documentazione ufficiale che confermi che `hacs/action` sia ancora il validatore di riferimento. Controllare l'esito del job al primo push.
4. **Release**: ogni release GitHub deve includere `hacs.json` (requisito 10.5).

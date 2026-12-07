# Multizone Heating — Avanzamento

| Fase | Contenuto | Stato |
|---|---|---|
| 0 | Scheletro repo, REQUIREMENTS, PROGRESS, `.clinerules`, manifest, hacs.json, CI | ✅ Completata (commit `1a6bbc5`) |
| 1 | Config flow, subentries zone e mansarda, options, traduzioni | ✅ Completata (commit `95da184`) |
| 2 | `engine.py` + test | ✅ Completata — in attesa di approvazione |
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
2. ~~**Versione di HA nei test locali**~~ → risolto in Fase 1 (vedi sotto).
3. **Azione HACS dopo il Marketplace integrato (HA 2026.11)**: non ho trovato documentazione ufficiale che confermi che `hacs/action` sia ancora il validatore di riferimento. Controllare l'esito del job al primo push.
4. **Release**: ogni release GitHub deve includere `hacs.json` (requisito 10.5).

---

## Fase 1 — Config flow, subentries, options, traduzioni

### Fatto
- `const.py`: tipi di subentry (`zone`, `attic`), tutte le chiavi `CONF_*`, intervalli min/max/passo dei campi, servizi notify esclusi dall'elenco.
- `config_flow.py` (riscritto):
  - `MultizoneHeatingConfigFlow`: prima installazione in 3 passi (`user` = Generale → `energy` → `notifications`); `data` vuoto, tutte le impostazioni in `entry.options`; istanza singola tramite `single_config_entry` del manifest.
  - `MultizoneHeatingOptionsFlow`: menu con 3 pagine (Generale, Energia/FV, Notifiche). Ogni pagina sostituisce **solo le proprie chiavi**, quindi un campo opzionale svuotato (es. meteo) viene rimosso davvero.
  - `ZoneSubentryFlow` (`user`, `reconfigure`): nome = titolo del subentry, `unique_id` = entità climate.
  - `AtticSubentryFlow` (`user`, `reconfigure`): al massimo una; nome suggerito "Mansarda"/"Attic" secondo la lingua di HA; `unique_id` fisso `attic`.
  - Schemi condivisi tra prima installazione, opzioni e riconfigurazione.
- Validazioni:
  - Energia: isteresi boost < soglia boost (`hysteresis_too_large`).
  - Notifiche: servizi nella forma `notify.nome` (`invalid_notify_service`); l'elenco propone i servizi `notify.*` presenti (esclusi `send_message` e `persistent_notification`) e accetta valori scritti a mano; entità `notify` a scelta multipla.
  - Zona: `Tmin < Tboost < Tmax`; climate, ingresso e uscita non usati da altre zone o dalla mansarda (`entity_in_use`); uscita diversa dall'Attuatore valvole; climate già configurato in "Aggiungi zona" → abort `already_configured`.
  - Mansarda: da 1 a 3 climate distinti (`invalid_thermostat_count`), non usati dalle zone; seconda mansarda → abort `attic_already_configured`.
- `__init__.py`: update listener che ricarica l'integrazione a ogni modifica di opzioni o subentry (aggiunta, riconfigurazione, rimozione).
- `strings.json`, `translations/en.json`, `translations/it.json`: sezioni `config`, `options`, `config_subentries` (zona, mansarda) con `data_description` per ogni campo.
- Test: `tests/conftest.py` (fixture con e senza mansarda), `tests/test_config_flow.py` (15 test), `tests/test_init.py` aggiornato.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **17 passed**.

### Decisioni prese
- **Probatio al posto di voluptuous**: da HA 2026.9 la validazione degli schemi usa Probatio (stessa API; `import voluptuous` è solo un alias). Le integrazioni core importano `probatio` direttamente e la nostra versione minima è 2026.12, quindi il codice usa `import probatio`. Nessun requisito aggiuntivo nel manifest (è una dipendenza di HA).
- **Un solo meccanismo di ricarica**: update listener. Per questo i flow non usano `OptionsFlowWithReload` né `async_update_reload_and_abort` (HA lo vieta insieme agli update listener); i subentry usano `async_update_and_abort`.
- **Impostazioni principali in `options`** (menu Opzioni), non nella riconfigurazione della voce principale.
- **Finecorsa condivisibile** tra zone (due zone possono avere la stessa valvola); climate, ingresso e uscita no.
- **Text 200**: selettore su domini `text` e `sensor` (l'integrazione Shelly può esporlo in entrambi i modi).
- **Sensore di rete**: selettore `sensor` con device class `power`; la conversione W/kW è demandata al controller (Fase 3/5).
- Problema aperto 2 della Fase 0 chiuso: non esiste ancora `pytest-homeassistant-custom-component` per HA 2026.12 (ultima 0.13.375 → HA 2026.10.4). Le API usate (`ConfigSubentryFlow`, `async_get_supported_subentry_types`, `_get_reconfigure_subentry`, `async_update_and_abort`, Probatio) sono presenti e verificate nel codice di HA 2026.10.4.

### Cosa resta
- Fase 2: `engine.py` (logica pura sezione 4) + test.

### Problemi aperti
1. Segnaposto `OWNER` (Fase 0, punto 1) ancora da sostituire prima del primo push.
2. Test su HA 2026.10.4 invece di 2026.12: quando uscirà il plugin di test per la 2026.12, aggiornare `requirements_test.txt` e rieseguire i test.
3. Azione HACS dopo il Marketplace (Fase 0, punto 3): da controllare al primo push.

---

## Fase 2 — `engine.py` (logica pura, sezione 4) + test

### Fatto
- `custom_components/multizone_heating/engine.py` (nuovo): importa solo la libreria standard e `const.py`.
  - Funzione pura `decide(state, params, memory) -> Decisions`: non modifica gli input, restituisce la memoria aggiornata in `Decisions.memory`.
  - Dataclass immutabili: `ZoneParams`, `EngineParams`, `ZoneState`, `AtticState`, `EngineState`, `EngineMemory` (con `as_dict()` / `from_dict()` tolleranti verso dati non validi), `Anomaly`, `Command`, `EngineEvent`, `ZoneDecision`, `BoostInfo`, `Decisions`.
  - Enum con valori stringa stabili (futuri `translation_key` e chiavi di de-duplicazione delle notifiche): `ForceReason`, `SystemState`, `AnomalyType`, `MinRunCause`, `CheckResult`, `CommandAction`, `EventType`.
  - Ordine del ciclo: 4.1 validazione → 4.2 tracciamento PdC (avvio, contatore giornaliero, reset allo spegnimento, anomalia tempo minimo con causa) → 4.7 punto di estensione mansarda (`attic_extension`, vuoto e documentato) → 4.5 boost (EMA con `α = 1 − exp(−Δt/τ)`, ritardi di avvio/fine, isteresi, controlli tramonto e nuvole solo a PdC spenta, isteresi per zona su `Tboost`) → 4.4 tempo minimo → 4.3 aggregazione → 4.6 composizione (comandi `turn_on` ordinati per distanza, `turn_off` per le zone non più forzate e per le uscite accese senza ragione) → 4.8 stato del sistema.
  - Ripristino dopo un riavvio: `restore_pdc_start()` (4 casi della 4.2) e `restore_memory()`.
- `const.py`: `VALVE_FAULT_KEYWORDS` (`GUASTO`, `ERRORE`); `RANGE_CYCLE_SECONDS` portato a **10–120 s**.
- `strings.json`, `translations/en.json`, `translations/it.json`: descrizione del campo durata ciclo con il nuovo limite.
- `docs/REQUIREMENTS.md`: chiarimenti 10.8–10.10 aggiunti alla sezione 10 (sezioni 1–8 invariate).
- Test:
  - `tests/test_engine.py` (nuovo, 57 test con i parametrizzati, senza istanza di HA): assenza di import di HA (controllo `ast`), immutabilità degli input, validazione, tracciamento PdC e cause del tempo minimo, ripristino, persistenza, aggregazione (innesco, ordine, rilascio con isteresi e tempo minimo), tempo minimo (forzatura solo dopo che R torna falso), Tmax, pulizia all'avvio, rinnovo dei comandi, boost (filtro, ritardi, isteresi, controlli tramonto/nuvole, sensore assente o non disponibile, isteresi per zona, ordine per distanza da Tboost, accensione da boost con tempo minimo), mansarda, priorità dello stato.
  - `tests/test_config_flow.py`: nuovo test sul limite del ciclo (180 s rifiutato, 120 s accettato).

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **75 passed**.

### Decisioni prese
- **10.8**: forzatura per tempo minimo solo quando `R_z` è falso (valvole > 3 min a chiudersi); ciclo massimo 120 s.
- **10.9**: anomalie bloccanti = Attuatore valvole non disponibile, Text 200 in guasto, tutte le zone escluse.
- **10.10**: si persistono avvio PdC, zone attive nell'accensione, mansarda nell'accensione, stato e zone dell'aggregazione. Filtro e timer del boost ripartono da zero dopo un riavvio.
- **Boost**: tutta la logica pura è nel motore; la Fase 5 si occuperà della lettura degli ingressi (sensore di rete con conversione W/kW e segno, `sun.sun`, `weather.get_forecasts`).
- **Sensore di rete non disponibile**: EMA congelata, timer di avvio azzerato; per la fine del boost conta come "sotto soglia" (una breve interruzione non lo ferma, una più lunga del ritardo di fine sì).
- **Attuatore valvole non disponibile**: si usa l'ultimo stato noto, il tracciamento dell'accensione resta congelato.
- **Dato tramonto o nuvole mancante**: controllo ignorato, esito `NO_DATA` da loggare nel controller.
- **Anomalia Tmax** sempre quando `T ≥ Tmax`, anche se la zona non sarebbe forzata.
- **Stato `TEMPO_MINIMO`** solo se almeno una zona è forzata per tempo minimo (altrimenti `RICHIESTA`).
- **Comandi calcolati anche con controllo disattivo**: il controller (Fase 3) decide se eseguirli o solo loggarli ("avrei fatto").
- **Distanza per l'ordinamento**: per le zone in boost si usa il massimo tra `SP − T` e `Tboost − T`.

### Cosa resta
- Fase 3: `controller.py` (loop, lettura degli stati, costruzione di `EngineState`, attuazione, persistenza con `helpers.storage.Store`, ripristino con `restore_memory`).
- Anomalia "zona forzata che non si scalda" (sez. 7): richiede il tempo morto stimato → Fasi 6/7.

### Problemi aperti
1. Segnaposto `OWNER` (Fase 0, punto 1) ancora da sostituire prima del primo push.
2. Test su HA 2026.10.4 invece di 2026.12 (Fase 1, punto 2).
3. Azione HACS dopo il Marketplace (Fase 0, punto 3): da controllare al primo push.

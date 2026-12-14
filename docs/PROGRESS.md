# Multizone Heating — Avanzamento

| Fase | Contenuto | Stato |
|---|---|---|
| 0 | Scheletro repo, REQUIREMENTS, PROGRESS, `.clinerules`, manifest, hacs.json, CI | ✅ Completata (commit `1a6bbc5`) |
| 1 | Config flow, subentries zone e mansarda, options, traduzioni | ✅ Completata (commit `95da184`) |
| 2 | `engine.py` + test | ✅ Completata (commit `23befc8`) |
| 3 | `controller.py` | ✅ Completata (commit `67c6385`) |
| 4 | Entità | ✅ Completata (commit `ef01f71`) |
| 5 | Boost | ✅ Completata (commit `d0e5ee7`) |
| 6 | `estimator.py` + storage + diagnostica + test | ✅ Completata (commit `1d2ab9a`) |
| 7 | Notifiche e log | ✅ Completata (commit `32fc77c`) |
| 8 | Revisione, README, checklist | ✅ Completata |
| 9 | Migliorie richieste dopo il primo uso: distanza con segno, temperatura attuale, stringhe generiche, Text 200 | ✅ Completata (commit `17e8f0d`) |
| 10 | Esiti CI dopo il primo push: categoria nel manifest, `actions/checkout` su Node 24, repository non indicizzato, file locali esclusi, 0.1.1 | ✅ Completata (commit `ca153cb`) |
| 11 | Nuovi sensori (setpoint, valvola, PdC), schema degli `entity_id` con migrazione, azione che genera la dashboard, icona, 0.1.2 | ✅ Completata (commit `db21de2`) |
| 12 | Correzioni dopo l'osservazione: surplus mai negativo (12A), setpoint applicato (12B), diagnostica dello stimatore (12C), 0.1.3 | ✅ Completata (commit `ff9b6ce`, `12ae314`, `0bdbb79`, `36df494`) |
| 13 | Anomalia "non si scalda" con limite fisso di 60 min, salita a +0,2 °C, sensore "Tempo di funzionamento PdC", 0.1.4 | ✅ Completata (commit `1173512`) |
| 14 | Pagina Notifiche: rifiuto dello stesso destinatario come azione legacy e come entità | ✅ Completata (commit `4de9ecd`) |
| 15 | Dashboard: una card stack per sezione, pulsante Stimatore con subview, opzioni `layout` / `style` / `dashboard_url`, 0.1.5 | ✅ Completata (in attesa di commit) |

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

---

## Fase 3 — `controller.py` (loop, lettura, attuazione, persistenza)

### Fatto
- `custom_components/multizone_heating/storage.py` (nuovo): wrapper tipizzato su `helpers.storage.Store`, chiave `multizone_heating.<entry_id>`, versione 1. Contenuto: `{"engine": EngineMemory.as_dict(), "control_active": bool}`; dati mancanti o non validi → dizionario vuoto. Nella Fase 6 si aggiungerà la sezione dello stimatore.
- `custom_components/multizone_heating/controller.py` (nuovo):
  - `build_config()`: costruisce `EngineParams` da `entry.options` e dai subentry. Id zona = `subentry_id` (stabile); il titolo serve solo nei log. Mansarda letta dal subentry `attic`, se presente.
  - `MultizoneHeatingController(DataUpdateCoordinator[Decisions])`, `update_interval` = durata del ciclo; `data` = `Decisions` dell'ultimo ciclo (base per le entità della Fase 4).
  - Avvio: `async_load()` carica lo `Store`; `async_start()` usa `async_at_started`, quindi il primo ciclo parte solo con HA avviato. Un listener interno tiene il ciclo attivo anche senza entità; i cicli non si sovrappongono (il successivo è programmato a fine ciclo).
  - Lettura: `climate` (`current_temperature`, `temperature`), ingresso, uscita, finecorsa e Attuatore valvole (`on`/`off` → `True`/`False`, `unavailable`/`unknown`/assente → `None`), Text 200 come stringa, finecorsa della mansarda. `now` = UTC, `today` = data locale.
  - Ripristino (4.2, 10.10): al primo ciclo con l'Attuatore valvole disponibile, con `restore_memory()` (`last_changed` dell'Attuatore se manca l'istante salvato). Finché resta non disponibile la memoria viene ricostruita a ogni ciclo dai dati salvati, nulla viene sovrascritto e c'è un solo WARNING nel log.
  - Attuazione (4.6): con Controllo attivo, `switch.turn_on` / `switch.turn_off` uno alla volta nell'ordine del motore, `blocking=True`, timeout 10 s per comando; un errore viene registrato come ERROR e non ferma gli altri comandi. `turn_on` ripetuto a ogni ciclo (rinnovo dell'Auto OFF). Con Controllo disattivo: solo DEBUG "would have done: …".
  - "Controllo attivo": proprietà `control_active` e `async_set_control_active()`, persistito nello `Store` (lo switch della Fase 4 si appoggerà qui).
  - Persistenza: salvataggio solo quando i dati persistenti cambiano, più un salvataggio finale allo scaricamento.
  - Log (base, da completare in Fase 7): DEBUG riepilogo di ogni ciclo e dati caricati/salvati; INFO avvio, ripristino, avvio/arresto PdC, cambi delle zone forzate e delle ragioni, cambi di stato del sistema, attivazione/disattivazione del controllo, anomalia risolta; WARNING quando un'anomalia compare (non a ogni ciclo; "tempo minimo non rispettato" ogni volta che si verifica); INFO per i controlli tramonto/nuvole senza dati (`NO_DATA`).
  - Unità: se HA non usa °C → WARNING all'avvio, nessuna conversione (gli attributi `climate` sono già nell'unità di sistema).
- `__init__.py`: `MultizoneHeatingData(controller)` in `entry.runtime_data`; caricamento dello `Store` e avvio del ciclo in `async_setup_entry`; arresto tramite `async_shutdown` del coordinator (registrato su `async_on_unload`); nuovo `async_remove_entry` che cancella il file salvato quando la voce viene eliminata.
- Test: `tests/test_controller.py` (5 test, con `async_mock_service` e `hass_storage`): controllo disattivo senza comandi poi attivo con `turn_on` ripetuto e persistenza dell'interruttore; spegnimento all'avvio di un'uscita accesa senza ragione; riavvio durante il tempo minimo; riavvio con PdC spenta (stato salvato azzerato); ripristino rimandato con Attuatore non disponibile.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **80 passed**.
- Log controllati con `log_cli` a livello DEBUG.

### Decisioni prese
- **Controllo attivo alla prima installazione: spento** (passo 1 della checklist di messa in servizio).
- **Spegnimento del controllo: nessun comando** (requisito 1); le uscite già accese cadono entro 10 minuti per l'Auto OFF.
- **Ricarica/scaricamento: le uscite non vengono spente** (ricarica a ogni modifica di configurazione; Auto OFF come protezione).
- **Boost disattivato** (`boost_enabled=False`) fino alla Fase 5.
- **Temperature sempre in °C**: con unità di sistema diversa solo WARNING, nessuna conversione.
- `async_setup_entry` resta `-> bool`: HA 2026.10.4 (versione dei test) registra un errore se non riceve un booleano.
- Timeout di 10 s per ogni chiamata `switch` (Shelly locale), per non bloccare il ciclo.

### Cosa resta
- Fase 4: entità (`CoordinatorEntity` sul controller), switch "Controllo attivo" collegato a `async_set_control_active()`, `icons.json`.

### Problemi aperti
1. Segnaposto `OWNER` (Fase 0, punto 1) ancora da sostituire prima del primo push.
2. Test su HA 2026.10.4 invece di 2026.12 (Fase 1, punto 2). Con il plugin per la 2026.12 verificare anche il tipo restituito da `async_setup_entry` / `async_unload_entry` (nel core da ottobre 2026 restituiscono `None`).
3. Azione HACS dopo il Marketplace (Fase 0, punto 3): da controllare al primo push.
4. **Attuatore valvole non disponibile all'avvio**: il motore usa l'ultimo stato noto, che subito dopo un riavvio non c'è e quindi vale "spenta". Se in quel momento un'uscita è accesa, il motore la spegne; le zone vengono riforzate al primo ciclo con l'Attuatore disponibile. Il caso è limitato dall'avvio dopo `async_at_started`; da valutare in Fase 8 se serve sospendere i comandi finché l'Attuatore non è disponibile.

---

## Fase 4 — Entità

### Fatto
- `controller.py`:
  - `coordinator.data` è ora `CycleData(state: EngineState, decisions: Decisions)`: le entità leggono anche gli ingressi del ciclo (richiesta naturale `R_z`) senza modificare `engine.py`.
  - `ControllerConfig.grid_sensor` (None se il sensore di rete non è configurato).
  - Interruttori delle notifiche: `switch_on(key)` e `async_set_switch(key, on)`, salvati subito nello `Store` e notificati alle entità.
  - `_schedule_refresh` sovrascritto: nessun ciclo prima dell'avvio di HA, anche se le entità si iscrivono al coordinator durante l'avvio (senza questo il primo ciclo poteva partire dopo `update_interval` con le entità Shelly/Tuya non ancora caricate).
- `storage.py`: nuova sezione `"switches"` (`notifications`, `notify_boost`, `notify_anomalies`, `notify_system_state`); `parse_switches()` usa i default (tutti accesi) per valori mancanti o non validi.
- `entity.py` (nuovo): `MultizoneHeatingEntity` (`CoordinatorEntity`, `has_entity_name`, disponibile solo dopo il primo ciclo) e `MultizoneHeatingZoneEntity`.
  - Device "Multizone Heating" (`DeviceEntryType.SERVICE`, identificativo = `entry_id`) per le entità globali, unique_id `{entry_id}_{key}`.
  - Un device per zona (nome = titolo del subentry, identificativo = `subentry_id`), unique_id `{subentry_id}_{key}`; entità aggiunte con `config_subentry_id`, quindi device ed entità sono legati al subentry e spariscono quando la zona viene rimossa.
- `sensor.py` (nuovo):
  - Globali: `system_state` (ENUM, attributi `control_active`, `forced_zones` {nome zona: [ragioni]}, `min_run_remaining` in minuti), `filtered_surplus` (kW, solo con sensore di rete), `heat_pump_starts_today` (`TOTAL_INCREASING`), `min_run_remaining` (`DURATION`, min).
  - Per zona: `force_reason` (ENUM a 8 stati: `none` + combinazioni delle ragioni base in ordine fisso `aggregation`, `min_run`, `boost`, uniti da `_`; attributo `reasons`), `setpoint_distance` (`D_z`, °C).
  - `reason_state()` costruisce lo stato; `REASON_STATES` sono le opzioni dell'ENUM.
- `binary_sensor.py` (nuovo): `boost_active` (globale, solo con sensore di rete), `natural_demand` e `forced` per zona. `natural_demand` è non disponibile quando l'ingresso del 1 Mini non è leggibile.
- `switch.py` (nuovo): 5 switch `EntityCategory.CONFIG` (Controllo attivo, Notifiche, Notifiche boost, Notifiche anomalie, Notifiche stato sistema), sempre disponibili, stato letto e scritto sul controller.
- `__init__.py`: `PLATFORMS = [BINARY_SENSOR, SENSOR, SWITCH]`, `async_forward_entry_setups` / `async_unload_platforms`.
- `icons.json` (nuovo): icone `default` e per stato (stato sistema, ragione forzatura, binary sensor, switch on/off).
- `strings.json`, `translations/en.json`, `translations/it.json`: sezione `entity` con nomi, stati ENUM e binari, nomi degli attributi.
- Test:
  - `tests/test_entities.py` (nuovo, 10 test): stati della ragione (8, tradotti); creazione con e senza mansarda (la mansarda non crea entità); device di zona legato al subentry e device globale di tipo servizio; entità del boost solo con sensore di rete; rimozione di una zona (device ed entità eliminati); stati che seguono il ciclo (forzata, ragione, distanza, stato sistema con attributi, tempo minimo residuo, accensioni, richiesta naturale non disponibile); nessun ciclo prima dell'avvio di HA; switch Controllo attivo (comanda il controller, persistito, sopravvive al ricaricamento); switch notifiche (default accesi, persistiti); valori salvati non validi → default.
  - `tests/test_controller.py`: adeguato a `CycleData`; le piattaforme sono disattivate nei test del controller (lo `switch` reale sostituirebbe i mock di `switch.turn_on/turn_off`).

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **90 passed**; nessun warning di HA su traduzioni, opzioni ENUM o unità nei log dei test.
- API verificate nel codice di HA 2026.10.4 installato: `async_add_entities(..., config_subentry_id=)`, collegamento automatico del device al subentry, `state`/`state_attributes` in `strings.json` e `icons.json`, `SensorDeviceClass.TEMPERATURE_DELTA`. `async_get_device` e `DeviceEntry.config_entries_subentries` sono deprecati (un device appartiene a un solo config entry): i test usano `async_get_device_by_identifier` e `config_entry_id`/`config_subentry_id`.

### Decisioni prese
- **Ragione forzatura**: ENUM con le combinazioni delle ragioni base (risposta 1 dell'utente).
- **Entità del boost** solo con il sensore di rete configurato (risposta 2).
- **Switch notifiche accesi** alla prima installazione; Controllo attivo resta spento (risposta 3).
- **Stato degli switch nello `Store`** (non `RestoreEntity`): salvato subito e letto dalle notifiche (Fase 7) direttamente dal controller.
- **Distanza dal setpoint** con `SensorDeviceClass.TEMPERATURE_DELTA` (scoperta in fase di verifica: è la device class per le differenze di temperatura, non `temperature`).
- **Entità del ciclo non disponibili prima del primo ciclo**; gli switch sono sempre disponibili.
- Nessun `via_device` (deprecato); device globale e device di zona sono indipendenti.

### Cosa resta
- Fase 5: boost (lettura del sensore di rete con conversione W/kW e segno, `sun.sun`, `weather.get_forecasts`, `boost_enabled` in `build_config`). Fino ad allora "Surplus filtrato" è `unknown` e "Boost attivo" è `off`.
- Fase 6: diagnostiche di stima (zone e AirLeaf della mansarda) con `EntityCategory.DIAGNOSTIC`.
- Fase 7: le notifiche leggono `controller.switch_on(...)`.

### Problemi aperti
1. Segnaposto `OWNER` (Fase 0, punto 1) ancora da sostituire prima del primo push.
2. Test su HA 2026.10.4 invece di 2026.12 (Fase 1, punto 2).
3. Azione HACS dopo il Marketplace (Fase 0, punto 3): da controllare al primo push.
4. Attuatore valvole non disponibile all'avvio (Fase 3, punto 4): da valutare in Fase 8.
5. **hassfest** (schema di `icons.json` e `strings.json`) è eseguibile solo in CI: controllare l'esito al primo push.

---

## Fase 5 — Boost fotovoltaico

### Fatto
- `engine.py` (resta senza import di HA):
  - Nuovo enum `BoostBlocker` (`none`, `grid_unavailable`, `low_surplus`, `sunset`, `clouds`).
  - `BoostInfo` ha tre nuovi campi: `available`, `blocker`, `start_delay_remaining`.
  - I controlli tramonto e nuvole si valutano a **ogni ciclo** con boost abilitato. La regola di avvio non cambia: bloccano l'avvio solo a PdC spenta.
  - `available`: surplus filtrato ≥ soglia e, a PdC spenta, nessun controllo fallito. Resta vero per tutto il boost attivo (risposta A) e diventa falso nel ciclo in cui il boost finisce.
  - Tolto `CheckResult.NOT_EVALUATED`, non più usato; il default di `BoostInfo` è `DISABLED`.
- `controller.py`:
  - `build_config`: `boost_enabled` vale `True` se c'è il sensore di rete; nuovi campi `grid_invert` e `weather` in `ControllerConfig`.
  - **Rete**: valore convertito in kW con `PowerConverter` dall'unità del sensore, segno invertito se configurato. Valore non numerico o non disponibile → `None` (anomalia `grid_unavailable` del motore). Unità che non è una potenza → `None` più un WARNING che nomina l'unità.
  - **Tramonto** (`sun.sun`): `next_setting` − adesso. Sotto l'orizzonte vale 0, quindi il controllo fallisce. `sun.sun` mancante o `next_setting` non valido → `None` (`no_data`).
  - **Nuvole**: `weather.get_forecasts` (`hourly`, `return_response`), timeout 10 s, risultato in memoria per 15 minuti (anche in caso di errore), nessuna chiamata di notte o con l'entità meteo non disponibile. `next_hour_cloud_coverage()` restituisce il massimo delle previsioni che coprono la prossima ora. Errori, risposta inattesa o `cloud_coverage` mancante → `None` (`no_data`).
  - **Log**: un WARNING quando un problema di un ingresso compare (o cambia) e un INFO quando si risolve, invece dell'INFO "dati mancanti" a ogni ciclo della Fase 3. INFO a inizio e fine boost con surplus filtrato e zone. INFO quando un controllo fallito rimanda l'avvio a PdC spenta (es. "sunset in 40 min < minimum run 60 min", "clouds 85 % > 70 %"), solo quando l'esito cambia. DEBUG del boost a ogni ciclo.
- `const.py`: costanti di `sun.sun` e `weather.get_forecasts` come stringhe (nessun import dalle integrazioni `sun` e `weather`, che sono opzionali), cache meteo 15 min, filtro del selettore.
- `config_flow.py`: il selettore del meteo elenca solo le entità con previsioni orarie (`filter` con `supported_features: weather.WeatherEntityFeature.FORECAST_HOURLY`).
- `binary_sensor.py`:
  - "Boost attivo": attributi `zones` (nomi delle zone forzate per boost), `surplus` (surplus grezzo in kW), `sunset_check`, `cloud_check`.
  - Nuovo "Boost disponibile" (`boost_available`, `EntityCategory.DIAGNOSTIC`, solo con sensore di rete): attributi `blocker`, `sunset_check`, `cloud_check`, `start_delay_remaining` (min).
- `icons.json`: icone di "Boost disponibile" (`mdi:weather-sunny` / `mdi:weather-sunny-off`).
- `strings.json`, `translations/en.json`, `translations/it.json`: nome di "Boost disponibile", nomi e stati tradotti degli attributi, descrizione del campo meteo.
- `docs/REQUIREMENTS.md`: chiarimenti 10.11–10.13 (sezioni 1–8 invariate).
- Test:
  - `tests/test_engine.py`: 11 nuovi casi (disponibilità con tutti i motivi di blocco, notte, dato meteo mancante, PdC accesa; conto alla rovescia dell'avvio; disponibile per tutto il boost; boost disabilitato; controlli falliti ignorati a PdC accesa).
  - `tests/test_boost.py` (nuovo, 18 test): scelta della previsione (massimo, ora esatta, dati non validi, orari senza fuso); rete in W e kW, segno invertito, valori non numerici o non disponibili; unità sbagliata con un solo WARNING e risoluzione; tramonto, notte e `sun.sun` mancante; meteo in memoria per 15 minuti e non letto di notte; errori del meteo, `cloud_coverage` mancante, entità non disponibile; meteo non configurato; boost disabilitato senza sensore di rete; percorso completo con le entità (surplus che sale, "Boost disponibile" con conto alla rovescia, avvio dopo 5 min con la zona sotto `Tboost`, attributi, fine dopo il ritardo con il tempo minimo che tiene la zona forzata); avvio rimandato da tramonto o nuvole con un solo INFO e avvio appena la PdC si accende; filtro del selettore meteo.
  - `tests/test_entities.py`: entità del boost ora tre (con "Boost disponibile").

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **119 passed**. Nei log dei test non ci sono warning di HA su traduzioni o attributi. Gli avvisi asyncio "took N seconds" nei test con `freezer` dipendono solo dall'orologio simulato.
- API verificate nel codice di HA 2026.10.4 installato: `PowerConverter.VALID_UNITS` / `convert`, stati e attributo `next_setting` di `sun.sun`, servizio `weather.get_forecasts` (risposta `{entity_id: {"forecast": [...]}}`, chiavi `datetime` e `cloud_coverage`), filtro `supported_features` del selettore di entità (solo dentro `filter`, risolto nel valore numerico).

### Decisioni prese
- **10.11**: nuvolosità della prossima ora = massimo delle previsioni che la coprono (risposta 1A).
- **10.12**: `sun.sun` assente → controllo ignorato (risposta 2B); di notte il controllo fallisce (risposta 4).
- **10.13**: sensore diagnostico "Boost disponibile", acceso per tutto il boost (risposta A). Segue la regola di avvio, quindi a PdC accesa tramonto e nuvole non lo spengono: in quel caso il boost partirebbe davvero. I due esiti restano comunque visibili negli attributi.
- **Meteo letto anche durante il boost** (sempre con sole sopra l'orizzonte): i controlli si valutano a ogni ciclo e compaiono negli attributi di entrambe le entità. Con la memoria di 15 minuti sono al massimo 4 chiamate all'ora.
- **Chiamata meteo fallita**: non viene ripetuta prima di 15 minuti, per non chiamare un servizio in errore a ogni ciclo.
- Nessun import dalle integrazioni `sun` e `weather`: sono opzionali e non sono dipendenze del manifest.

### Cosa resta
- Fase 6: `estimator.py`, storage dello stimatore e diagnostiche di stima.
- Fase 7: notifiche di inizio e fine boost (gli attributi `zones` e `surplus` di "Boost attivo" sono già pronti), anomalie, stato sistema.

### Problemi aperti
1. Segnaposto `OWNER` (Fase 0, punto 1) ancora da sostituire prima del primo push.
2. Test su HA 2026.10.4 invece di 2026.12 (Fase 1, punto 2).
3. Azione HACS dopo il Marketplace (Fase 0, punto 3): da controllare al primo push.
4. Attuatore valvole non disponibile all'avvio (Fase 3, punto 4): da valutare in Fase 8.
5. hassfest (Fase 4, punto 5): da controllare al primo push, ora anche per il filtro `supported_features` del selettore meteo.
6. **Sensore di rete con aggiornamenti rari**: il filtro usa l'ultimo valore letto a ogni ciclo. Se il sensore si aggiorna di rado (es. ogni 5 minuti), lo stesso valore viene contato più volte. Con τ = 10 min l'effetto è piccolo; da verificare con il sensore reale in messa in servizio (Fase 8).

---

## Fase 6 — `estimator.py`, storage, diagnostica

### Fatto
- `estimator.py` (nuovo, logica pura: importa solo la libreria standard, `const.py` ed `engine.py`):
  - `Estimator.update(samples)`: un `Sample` per ciclo e per soggetto (zone = `subentry_id`, AirLeaf = `entity_id` del climate). Restituisce `EstimatorResult` con eventi (per il log) e anomalie.
  - Filtro: mediana mobile su 5 letture; un ciclo senza temperatura non entra nella mediana.
  - Misura: t0 al primo ciclo con valvola aperta e PdC accesa, solo dopo un "non in riscaldamento" noto (riavvio con accensione in corso → `run_skipped`). Salita confermata con il filtrato ≥ T0 + 0,1 °C per 3 cicli di fila; tempo morto = primo dei 3 cicli − t0, registrato subito. Pendenza con regressione lineare del filtrato dalla salita alla chiusura della valvola o allo spegnimento della PdC, scartata sotto i 15 minuti. Temperatura, valvola o PdC non disponibili durante la misura → misura scartata.
  - Isteresi (solo zone): sui fronti di `R` registra `T − SP` grezzo come soglia di accensione o spegnimento; ignorati i fronti da/verso non disponibile e quelli con cambio di setpoint.
  - Aggregati `{giorno: [somma, conteggio]}` per 7 giorni, giorni vecchi eliminati a ogni ciclo; valore esposto = media delle medie giornaliere (`Estimate`: valore, giorni, misure).
  - Anomalia `zone_not_heating`: zona forzata, misura in corso, salita non confermata oltre `2 × tempo morto stimato` da t0 (senza stima 60 min).
  - `as_dict()` / `from_dict()` tolleranti verso dati non validi; `retain()` dimentica i soggetti non più configurati.
- `engine.py`: solo il nuovo valore `AnomalyType.ZONE_NOT_HEATING` (logica invariata).
- `controller.py`:
  - `AtticConfig.attic_id` (id del subentry).
  - A ogni ciclo, dopo `decide()`, costruisce i campioni (zone: `T`, `SP`, `R`, valvola, PdC, forzata; AirLeaf: `current_temperature`, finecorsa della mansarda, PdC) e chiama lo stimatore.
  - `CycleData.estimates` (stime per soggetto), `CycleData.estimator_anomalies` e la proprietà `CycleData.anomalies` (motore + stimatore, pronta per le notifiche della Fase 7).
  - Log: INFO per ogni valore registrato ("Zone 1: dead_time 12.0 min recorded"), DEBUG per gli altri eventi della misura e per `target_temp_step` di ogni climate (solo quando cambia); l'anomalia "non si scalda" segue la regola delle altre (WARNING quando compare, INFO quando si risolve).
  - Aggregati caricati e salvati nello `Store`; i soggetti rimossi vengono dimenticati al caricamento.
- `storage.py`: chiave `"estimator"` (facoltativa, versione invariata 1).
- `entity.py`: `MultizoneHeatingAtticEntity` e `attic_unique_id()`; device della mansarda legato al subentry.
- `sensor.py`:
  - Per zona (`EntityCategory.DIAGNOSTIC`): `dead_time` (min, `DURATION`), `heating_rate` (°C/h, senza device class), `on_threshold` e `off_threshold` (°C, `TEMPERATURE_DELTA`). Attributi `days` e `samples`.
  - Mansarda: per ogni AirLeaf `dead_time` e `heating_rate`, nome con segnaposto `{thermostat}` (nome amichevole del climate, oppure nome nel registro, oppure object id), unique_id `{subentry_id}_{climate}_{key}`.
  - Le entità degli AirLeaf tolti dalla mansarda vengono eliminate dal registro (INFO nel log).
- `icons.json`, `strings.json`, `translations/en.json`, `translations/it.json`: nomi, attributi e icone delle 6 nuove chiavi.
- `docs/REQUIREMENTS.md`: chiarimenti 10.14–10.19 (sezioni 1–8 invariate).
- Test:
  - `tests/test_estimator.py` (nuovo, 17 test senza HA): assenza di import di HA; regressione; tempo morto e pendenza esatti su una serie sintetica; oscillazioni di ±0,1 che non confermano la salita; pendenza scartata sotto i 15 minuti; misura scartata per temperatura o ingressi non disponibili e misura successiva valida; accensione in corso al primo campione; soglie sui fronti e fronti ignorati; AirLeaf senza soglie; media delle medie giornaliere e pulizia dopo 7 giorni; dati salvati non validi; `retain`; anomalia con e senza stima, solo con zona forzata, risolta dalla salita.
  - `tests/test_entities.py`: chiavi diagnostiche di zona e della mansarda (device legato al subentry, categoria diagnostica); misura completa con l'orologio (tempo morto 12 min, pendenza 0,6 °C/h, soglia di spegnimento 0,5 °C, log INFO, aggregati nello `Store`, valori riletti dopo il ricaricamento); anomalia "non si scalda" nel log e risolta; AirLeaf con nome del termostato, misura dal finecorsa della mansarda, AirLeaf rimossi eliminati dal registro.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **139 passed**. Nei log dei test nessun warning di HA su traduzioni, segnaposto del nome, unità o classi.
- API verificate nel codice di HA 2026.10.4 installato: `translation_placeholders` nel nome tradotto (`Entity._substitute_name_placeholders`), `ATTR_TARGET_TEMP_STEP` di `climate`.

### Decisioni prese
- **10.14**: passo sempre 0,1 °C (risposta 1B).
- **10.19**: anomalia rilevata e scritta nel log ora, notifica in Fase 7 (risposta 2).
- **10.15**: misure in corso non salvate, accensione già in corso al primo ciclo non misurata (risposta 3).
- **10.16**: fronti con cambio di setpoint ignorati (risposta 4).
- **10.17**: media di oggi + 6 giorni precedenti (risposta 5).
- **10.18**: entità degli AirLeaf rimossi eliminate (risposta 6).
- **Tempo morto registrato alla conferma della salita**, non alla fine della misura: resta valido anche se poi la pendenza viene scartata.
- **Unità `°C/h`** senza device class: HA non ha una classe per le velocità di variazione della temperatura.
- **Nome del termostato** fissato alla creazione dell'entità (si aggiorna al ricaricamento successivo); se al primo avvio il climate non è ancora caricato si usa l'object id.

### Cosa resta
- Fase 7: notifiche (boost, anomalie incluse `zone_not_heating` via `CycleData.anomalies`, stato sistema) e completamento dei log.

### Problemi aperti
1. Segnaposto `OWNER` (Fase 0, punto 1) ancora da sostituire prima del primo push.
2. Test su HA 2026.10.4 invece di 2026.12 (Fase 1, punto 2).
3. Azione HACS dopo il Marketplace (Fase 0, punto 3): da controllare al primo push.
4. Attuatore valvole non disponibile all'avvio (Fase 3, punto 4): da valutare in Fase 8.
5. hassfest (Fase 4, punto 5): da controllare al primo push, ora anche per i nomi con segnaposto.
6. Sensore di rete con aggiornamenti rari (Fase 5, punto 6): da verificare in Fase 8.
7. **Anomalia "non si scalda" dopo un riavvio**: se HA riparte con una zona già in riscaldamento, quell'accensione non viene misurata (10.15) e quindi l'anomalia non può scattare fino all'accensione successiva.
8. **Sensori che si aggiornano di rado**: se un termostato pubblica la temperatura solo ogni pochi minuti, la mediana e i 3 cicli di conferma si basano su valori ripetuti; il tempo morto può risultare più lungo di qualche minuto. Da verificare con i WT410 e gli AirLeaf reali (Fase 8).
9. Tre test della Fase 3 in `tests/test_controller.py` aggiungono la voce di configurazione due volte e HA scrive un ERROR "An entry with the id … already exists" nel log (i test passano). Non toccati in questa fase: da sistemare in Fase 8.

---

## Fase 7 — Notifiche e log

### Fatto
- `notify.py` (nuovo, classe `Notifier`; non è una piattaforma notify):
  - Destinatari (10.4): una chiamata `notify.<servizio>` per ogni servizio legacy (`message`, `title`) e una sola `notify.send_message` con tutte le entità (`entity_id` lista). Ogni chiamata ha un timeout di 10 s; un errore (`HomeAssistantError`, timeout, dati non validi) dà un ERROR e non ferma gli altri destinatari.
  - L'invio gira in un task in background della voce (`entry.async_create_background_task`): il ciclo non aspetta le notifiche.
  - Si invia solo con lo switch "Notifiche" e lo switch della categoria accesi. Senza destinatari c'è solo un DEBUG con il testo che sarebbe partito.
  - Testi: sezione `common` delle traduzioni nella lingua di HA (`async_get_translations`, inglese come riserva), virgola decimale in italiano. Il nome dello stato viene dalle traduzioni del sensore `system_state`.
  - **Boost**: una notifica all'inizio e una alla fine, con il surplus filtrato e le zone (o "nessuna").
  - **Anomalie**: le anomalie da notificare nello stesso ciclo finiscono in un solo messaggio, una riga ciascuna. Ogni tipo ha il suo testo:
    - entità non disponibili della zona (climate, ingresso, uscita);
    - Attuatore valvole, finecorsa della mansarda o sensore di rete non disponibili;
    - tutte le zone escluse;
    - stato del Text 200;
    - temperatura e soglia per Tmin e Tmax;
    - causa tradotta del tempo minimo non rispettato;
    - limite in minuti per la zona che non si scalda (`no_heat_timeout` dello stimatore).

    Per casi imprevisti c'è un testo generico.
  - **Stato sistema**: a ogni cambio, "da X a Y".
  - Persistenza: l'ora dell'ultimo invio di ogni anomalia e l'ultimo stato visto, nello `Store` sotto `notifications`.
- `controller.py`:
  - crea il `Notifier` e gli passa ogni ciclo (`CycleData` completo, anche con Controllo attivo spento: requisito 1);
  - carica e salva i dati delle notifiche;
  - nuova riga DEBUG per zona a ogni ciclo: T, SP, R, D, forzata con ragioni, esclusa, a Tmax.
- `storage.py`: chiave facoltativa `notifications`, versione invariata 1.
- `const.py`: costanti notify come stringhe (dominio, `send_message`, `message`, `title`, timeout).
- `strings.json`, `translations/en.json`, `translations/it.json`: sezione `common` con 23 testi (titoli, boost, cambio di stato, 11 anomalie, 5 cause del tempo minimo).
- Test, `tests/test_notify.py` (nuovo, 11 test):
  - anomalie raggruppate in italiano verso entrambi i tipi di destinatario;
  - intervallo di ripetizione: anomalia che sparisce e ricompare, ricarica, promemoria dopo 30 min, dati nello `Store`;
  - switch generale e di categoria, con l'anomalia notificata appena lo switch si riaccende;
  - cambio di stato, senza notifica al primo ciclo, dopo una ricarica o con lo switch spento;
  - inizio e fine boost in italiano;
  - tempo minimo non rispettato con la causa;
  - zona che non si scalda;
  - azione in errore senza blocco degli altri destinatari;
  - nessun destinatario configurato;
  - dati salvati non validi;
  - formato dei numeri.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **150 passed**. Nei log dei test non ci sono avvisi di testi mancanti o non validi; gli unici WARNING ed ERROR sono quelli provocati di proposito.
- Righe DEBUG controllate con `log_level=DEBUG` (dettaglio per zona, "Notification sent", "suppressed").
- API verificate nel codice di HA 2026.10.4 installato, coerenti con la documentazione attuale:
  - `async_get_translations` (categoria `common`, riserva in inglese);
  - `ConfigEntry.async_create_background_task` (task annullati allo scaricamento);
  - `notify.send_message` con `message` e `title`.

### Decisioni prese (confermate in Fase 8: REQUIREMENTS 10.20–10.23)
Ho applicato le proposte del piano; l'utente le ha confermate all'inizio della Fase 8.
1. **Ripetizione (opzione A)**: notifica quando l'anomalia compare, poi un promemoria ogni intervallo finché resta attiva. La stessa anomalia (tipo + zona) non parte mai due volte nello stesso intervallo, anche se sparisce e ricompare. Con gli switch spenti l'anomalia non conta come inviata, quindi parte appena lo switch si riaccende.
2. **Anomalia risolta**: nessuna notifica, solo INFO nel log (già presente).
3. **Stato dopo un riavvio o una ricarica**: notifica solo se lo stato è diverso dall'ultimo salvato; al primo avvio assoluto non c'è notifica. Lo stato viene registrato anche con lo switch spento, quindi i cambi avvenuti a switch spento non vengono recuperati dopo.
4. **Stato `ERRORE`**: partono due notifiche, il cambio di stato e l'anomalia che lo causa.
- "Tempo minimo non rispettato" ha una sola chiave senza zona, quindi segue lo stesso intervallo.

### Cosa resta
- Fase 8: revisione, README IT/EN, checklist di messa in servizio.

### Problemi aperti
1. Segnaposto `OWNER` (Fase 0, punto 1) ancora da sostituire prima del primo push.
2. Test su HA 2026.10.4 invece di 2026.12 (Fase 1, punto 2).
3. Azione HACS dopo il Marketplace (Fase 0, punto 3): da controllare al primo push.
4. Attuatore valvole non disponibile all'avvio (Fase 3, punto 4): da valutare in Fase 8.
5. hassfest (Fase 4, punto 5): da controllare al primo push, ora anche per la sezione `common` con segnaposto `{...}`.
6. Sensore di rete con aggiornamenti rari (Fase 5, punto 6) e sensori di temperatura lenti (Fase 6, punto 8): da verificare in Fase 8.
7. Anomalia "non si scalda" dopo un riavvio (Fase 6, punto 7).
8. Test della Fase 3 con l'ERROR "already exists" (Fase 6, punto 9): da sistemare in Fase 8.
9. **Notifica persa durante una ricarica**: il task di invio è legato alla voce e viene annullato se l'integrazione si ricarica (modifica della configurazione) o HA si ferma proprio durante l'invio. L'anomalia risulta già inviata, quindi torna solo con il promemoria successivo. Caso raro; da valutare in Fase 8.
10. **Descrizione dell'intervallo** nel config flow ("Minimum time before the same anomaly is notified again"): è corretta per l'opzione A. Se scegli l'opzione B va aggiornata.

---

## Fase 8 — Revisione, README, checklist

### Fatto
- **Revisione completa** del codice contro le sezioni 1–8 e i chiarimenti 10.1–10.24 (tabella sotto). Nessun difetto nuovo trovato; corretti i due punti aperti previsti per questa fase.
- `controller.py`: **nessun comando alle uscite finché l'Attuatore valvole non è stato letto almeno una volta** dall'avvio o dalla ricarica (10.24, risposta 3A). Il WARNING esistente ora dice anche che i comandi sono sospesi; i comandi saltati finiscono in un DEBUG "commands suspended". Prima il motore trattava la PdC sconosciuta come spenta e poteva spegnere un'uscita forzata per il tempo minimo.
- `tests/test_controller.py`:
  - `setup()` aggiunge la voce solo se non c'è già: sparito l'ERROR "An entry with the id … already exists" dei tre test della Fase 3 (problema aperto Fase 6, punto 9);
  - nuovo test `test_no_command_until_actuator_read`: Attuatore non disponibile all'avvio con un'uscita accesa durante il tempo minimo → il motore chiederebbe `turn_off`, ma non parte nessun comando; un solo WARNING; appena l'Attuatore è acceso parte il `turn_on` della zona e nessun `turn_off`.
- `README.md` e `README.it.md` riscritti, con lo stesso contenuto: come funziona, requisiti, installazione, checklist dei prerequisiti (sez. 2), configurazione pagina per pagina con i default, tabella delle entità, notifiche, log con l'esempio `logger:`, test di messa in servizio (i 5 passi della sez. 9 più i 2 controlli approvati: frequenza di aggiornamento dei sensori e notifica di prova), limiti noti, sviluppo, release, licenza.
- `docs/REQUIREMENTS.md`: chiarimenti **10.20–10.24** (sezioni 1–8 invariate).

### Revisione contro i requisiti

✅ coperto · ⚠️ coperto con un limite (vedi README "Limiti noti")

| Requisito | Dove | Test | Esito |
|---|---|---|---|
| 1 — Supervisore, "Controllo attivo" spento = nessun comando | `controller._async_apply`, `switch.py` | `test_controller`, `test_entities` | ✅ |
| 1 — Solo riscaldamento, HACS | nessuna logica di raffrescamento; `hacs.json` | `test_init` (JSON) | ✅ (CI da verificare) |
| 2 — Attuatore valvole mai comandato | comandi solo sulle uscite delle zone; config flow vieta uscita = Attuatore | `test_config_flow` | ✅ |
| 2 — Rete W/kW, segno | `controller._read_grid` | `test_boost` | ✅ |
| 3 — Definizioni, `D_z`, attiva = R or F | `engine` | `test_engine` | ✅ |
| 4.1 — Validazione, esclusione, Text 200, Tmin | `engine._validate_zones` | `test_engine` | ✅ |
| 4.2 — Avvio PdC persistente, contatore, ripristino (4 casi) | `engine._track_run`, `restore_memory`, `controller._restore_if_needed` | `test_engine`, `test_controller` | ✅ (+10.24) |
| 4.3 — Aggregazione (innesco, ingresso ordinato, rilascio) | `engine._aggregation` | `test_engine` | ✅ |
| 4.4 — Tempo minimo, anomalia con causa | `engine.decide`, `_min_run_cause` | `test_engine`, `test_notify` | ✅ |
| 4.5 — Boost (filtro, ritardi, isteresi, tramonto, nuvole, zone, Tmax) | `engine._update_boost`, `_boost_forcing`, `controller` (ingressi) | `test_engine`, `test_boost` | ⚠️ sensori lenti |
| 4.6 — Composizione, `turn_on` a ogni ciclo, `turn_off`, pulizia all'avvio | `engine.decide`, `controller._async_apply` | `test_engine`, `test_controller` | ✅ |
| 4.7 — Mansarda, punto di estensione | `engine.attic_extension` | `test_engine`, `test_entities` | ✅ (logica rimandata per requisito) |
| 4.8 — Stato sistema e attributi | `engine._system_state`, `sensor.py` | `test_engine`, `test_entities` | ✅ |
| 5 — Stimatore (t0, mediana, salita, tempo morto, pendenza, isteresi, 7 giorni) | `estimator.py` | `test_estimator`, `test_entities` | ⚠️ riavvio in corso di misura, sensori lenti |
| 6 — Config flow + subentry, options, riconfigurazione | `config_flow.py` | `test_config_flow` (con e senza mansarda) | ✅ |
| 7 — Entità (zona, mansarda, globali, configurazione), `has_entity_name`, `translation_key`, diagnostica, unique_id stabili | `sensor.py`, `binary_sensor.py`, `switch.py`, `entity.py` | `test_entities` | ✅ |
| 7 — Notifiche per categoria, intervallo | `notify.py` | `test_notify` | ⚠️ notifica persa durante una ricarica |
| 7 — Log a 4 livelli | `controller.py`, `notify.py` | controllati con `log_level=DEBUG` | ✅ |
| 8 — Struttura, manifest, test minimali, README IT/EN | repository | — | ✅ |
| Regole `.clinerules` — engine/estimator senza HA, async, type hints, ruff, en+it | tutto | `test_engine`/`test_estimator` (controllo `ast`), `test_init` (traduzioni allineate) | ✅ |

Controlli aggiuntivi: `strings.json` identico a `translations/en.json`; `it.json` con le stesse chiavi; manifest con tutte le chiavi richieste (`codeowners`, `documentation`, `issue_tracker` con `giuseppelafortezza`); azioni CI `actions/checkout@v4`, `home-assistant/actions/hassfest@master`, `hacs/action@main`.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **151 passed**; nessun ERROR "already exists" nei log dei test.

### Decisioni prese
- **10.20–10.23**: le 4 scelte della Fase 7 confermate dall'utente (risposta 1).
- **10.24**: comandi sospesi finché l'Attuatore valvole non è letto (risposta 3A).
- **Notifica persa durante una ricarica**: resta un limite noto, scritto nel README (risposta 4A).
- **Checklist di messa in servizio**: aggiunti i controlli 6 (frequenza di aggiornamento dei sensori) e 7 (notifica di prova) (risposta 6).
- **Segnaposto `OWNER`**: sostituito con l'utente GitHub `giuseppelafortezza` (https://github.com/giuseppelafortezza) in `manifest.json` (`codeowners`, `documentation`, `issue_tracker`) e `LICENSE`; repository assunto `multizone_heating`. URL del repository aggiunto al passo di installazione HACS dei due README.
- **Copyright in `LICENSE`**: usato lo username GitHub, in mancanza di un nome indicato.
- **Versione**: `0.1.0` confermata dall'utente per la prima release.

### Cosa resta
- Creare su GitHub il repository `giuseppelafortezza/multizone_heating` (se diverso, aggiornare `manifest.json` e i README).
- Dopo il push: controllare hassfest e l'azione HACS; poi eseguire il test di messa in servizio del README sull'impianto.

### Problemi aperti
1. Test su HA 2026.10.4 invece di 2026.12 (Fase 1, punto 2): plugin per la 2026.12 non ancora disponibile.
2. Azione HACS dopo il Marketplace (Fase 0, punto 3) e hassfest (Fase 4, punto 5): da controllare al primo push.
3. Da verificare sull'impianto durante la messa in servizio (passo 6): sensore di rete e termostati che si aggiornano di rado.
4. Limiti noti documentati nel README: anomalia "non si scalda" dopo un riavvio, notifica persa durante una ricarica.

---

## Fase 9 — Migliorie dopo il primo uso

Richieste dell'utente: (1) distanza dal setpoint con segno opposto, (2) temperatura attuale per zona, (3) stringhe senza riferimenti a TA1, indirizzi IP o modelli Shelly/Tuya, (4) Text 200 opzionale e segnalato nella stringa.

### Fatto (punti 1 e 2)
- `sensor.py`:
  - "Distanza dal setpoint" ora vale `T − SP` (negativa sotto il setpoint, positiva sopra) (10.25). Stessa chiave e stesso unique_id, quindi l'entità resta quella. `engine.py` non cambia: `D_z = SP − T` serve ancora per l'ordinamento e compare nel log DEBUG come `D`.
  - Nuovo sensore di zona "Temperatura attuale" (`current_temperature`, device class `temperature`, °C, `measurement`) (10.26).
  - `ZoneSensorDescription.value_fn` riceve anche le letture del ciclo (`ZoneState`) oltre alla decisione.
- `strings.json`, `translations/en.json`, `translations/it.json`: nome del nuovo sensore. `icons.json`: icona `mdi:thermometer`.
- `README.md`, `README.it.md`: tabella delle entità di zona.
- `docs/REQUIREMENTS.md`: chiarimenti 10.25 e 10.26 (sezioni 1–8 invariate).
- Test, `tests/test_entities.py`: nuova chiave di zona; distanza attesa −2,0; nuovo `test_zone_temperature_and_setpoint_distance` (zona sotto e sopra il setpoint, temperatura mancante → `unknown`).

### Fatto (punti 3 e 4)
Proposta A–O approvata dall'utente; "Attuatore valvole", "Mansarda" e `GUASTO`/`ERRORE` restano invariati; README e commenti generalizzati (10.27).
- `strings.json`, `translations/en.json`, `translations/it.json` (pagine Generale, Opzioni → Generale, Zona e Mansarda, aggiunta e riconfigurazione):
  - descrizione dell'Attuatore valvole senza TA1, modello e indirizzo;
  - zona: descrizione della pagina, termostato, **"Richiesta termostato" / "Thermostat demand"** (prima "Ingresso termostato"), uscita di forzatura e finecorsa descritti per funzione;
  - **"Stato valvola (opzionale)" / "Valve status (optional)"**, con la descrizione di cosa fa (anomalia e stato `ERRORE`, nessun effetto sulle forzature) (punto 4);
  - mansarda: descrizione senza fancoil/AirLeaf, campo "Termostati", finecorsa descritto per funzione.
- `controller.py`: INFO `Control active: the zone forcing outputs are now commanded`.
- `README.md`, `README.it.md`: introduzione, "Come funziona", requisiti, **checklist dei prerequisiti in forma generica** (stessi 4 controlli: richiesta letta indipendentemente dall'uscita, Auto OFF 600 s, richiesta = termostato OR forzatura, entità abilitate), tabelle di configurazione Generale/Zona/Mansarda, entità, notifiche, passi 2–3 del test di messa in servizio.
- Commenti e docstring senza riferimenti all'impianto in `__init__.py`, `binary_sensor.py`, `config_flow.py`, `const.py`, `controller.py`, `engine.py`, `entity.py`, `estimator.py`, `sensor.py`, `storage.py` e nei test `test_boost.py`, `test_engine.py`, `test_entities.py`.
- `docs/REQUIREMENTS.md`: chiarimento 10.27 (sezioni 1–8 invariate).

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **152 passed** (compresi i controlli su JSON validi e chiavi delle traduzioni allineate).
- `strings.json` ed `en.json` differiscono solo per il riferimento `[%key:…]` di `single_instance_allowed`, come prima.
- Ricerca di TA1, 1 Mini, Shelly, WT410, Avatto, AirLeaf, Innova, Tuya, 2PM, Text 200 e degli indirizzi nei testi, nel README e nei commenti: nessun risultato, a parte gli identificatori interni lasciati di proposito.

### Decisioni prese
- **Identificatori interni invariati**: chiavi di traduzione `airleaf_dead_time` / `airleaf_heating_rate`, `AIRLEAF_ESTIMATE_SENSORS`, `AirLeafEstimateSensor`, `_remove_stale_airleaf_entities` e i dati dei test (`climate.airleaf_*`, `switch.ta1_output`). Non sono visibili in HA; cambiarli non era richiesto.
- **Etichetta "Richiesta termostato"**: cambia solo il testo, la chiave `input_entity` resta, quindi le zone già configurate non vanno riconfigurate.
- **Punto 4**: il Text 200 era già opzionale (`probatio.Optional` nel config flow, "Opzionale" nella descrizione). Non serve solo al log: se contiene `GUASTO`/`ERRORE` genera l'anomalia `valve_fault`, che manda la notifica e porta lo stato a `ERRORE` (10.9). Non entra nelle decisioni di forzatura. Il campo resta opzionale; il nuovo testo è nella proposta del punto 3.
- **Storico della distanza**: dopo l'aggiornamento il grafico di "Distanza dal setpoint" mostrerà il cambio di segno. Le statistiche a lungo termine mescolano i valori di prima e di dopo.

### Cosa resta
- Commit della Fase 9 (utente).
- Dopo l'aggiornamento in HA: controllare le nuove etichette nelle pagine Zona e Mansarda e il segno di "Distanza dal setpoint".

### Problemi aperti
- Invariati rispetto alla Fase 8.

---

## Fase 10 — Esiti della CI dopo il primo push

Esiti segnalati dall'utente: HACS 2/9 controlli falliti (`description`, `topics`) più l'avviso "manifest has no categories"; hassfest con l'avviso "Node.js 20 is deprecated" su `actions/checkout@v4`.

### Fatto
- `custom_components/multizone_heating/manifest.json`: nuova chiave `"categories": ["climate.thermostats_heating"]` (dopo `name`, poi ordine alfabetico come le altre chiavi).
- `.github/workflows/validate.yml`: `actions/checkout@v4` → `actions/checkout@v7`.

### Verifiche
- Documentazione attuale letta:
  - categorie: https://contributors.home-assistant.io/core/integrations/categories/ e `.../core/integrations/manifest/`. `categories` è una lista da 1 a 3 valori, il primo è la categoria principale; facoltativa per le integrazioni custom; l'azione HACS fallisce con un valore sconosciuto, quindi il valore è copiato dall'elenco ufficiale. `climate.thermostats_heating` = "Thermostats & heating".
  - `actions/checkout`: ultima release v7.0.1; `runs.using: node24` in `action.yml` di v5, v6 e v7. Unica novità di v7 che cambia il comportamento: blocca il checkout di PR da fork con `pull_request_target`/`workflow_run`, che il workflow non usa.
  - HACS "Check repository": servono descrizione, issue abilitate e topic (nessun valore obbligatorio). Sono impostazioni del repository su GitHub, non file.
- HA 2026.10.4 (versione dei test) non legge `categories` e ignora le chiavi sconosciute del manifest.
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **152 passed** (`test_json_files_are_valid` copre anche il manifest).

### Decisioni prese
- **Categoria unica** `climate.thermostats_heating`: è lo scopo dell'integrazione. `energy.solar_batteries` (per il boost FV) è stata scartata perché il boost è una funzione secondaria.
- **Descrizione e topic**: l'utente vuole un repository difficile da trovare, quindi niente descrizione né topic su GitHub. In `validate.yml` i controlli HACS `description` e `topics` sono aggiunti a `ignore` (`ignore: brands description topics`, lista separata da spazi). L'installazione resta come *Custom repository* di HACS.
- **File locali esclusi da git**: `.gitignore` ignora `PROMPT_*.md`, `.clinerules`, `.clineignore`, `*.code-workspace` e `.claude/`. Questi file erano già tracciati (`git ls-files`), quindi l'utente deve toglierli dall'indice con `git rm --cached` (i file locali restano). Restano comunque nella cronologia già pubblicata.
- **Versione 0.1.1**: `manifest.json` e `pyproject.toml`.

### Cosa resta
- Utente: `git rm --cached PROMPT_CLINE_Multizone_Heating.md .clinerules .clineignore multizone_heating_dev.code-workspace` (fatto) e `git rm -r --cached .claude`, commit, push, poi release/tag `v0.1.1` su GitHub e rilancio del workflow "Validate".

### Problemi aperti
- Invariati rispetto alla Fase 8.

### Nota successiva
- HACS mostrava gli SHA dei commit al posto della versione: HACS usa le **GitHub Release**, non i tag. Spiegato all'utente come pubblicare i tag e creare le release (nessun file modificato).

---

## Fase 11 — Dashboard, nuovi sensori, `entity_id`, icona

Richieste dell'utente (dopo la proposta in Plan mode): dashboard YAML con card standard (strada A) con controllo attivo, box fotovoltaico e stime di ogni zona; dati mancanti come **nuovi sensori** (non attributi); YAML generato dall'integrazione; gauge da −3 a +3; versione 0.1.2; icona del componente; `entity_id` nella forma `<dominio>.multizone_heating_[zone_<zona>_]<nome>`, con la mansarda come `attic_<termostato>` e le zone rinominate che mantengono gli id (come fa HA).

### Fatto
- `entity.py`:
  - schema degli `entity_id` (10.30): `OBJECT_IDS` (chiave → nome inglese in forma di id), `global_entity_id`, `zone_entity_id`, `attic_entity_id`; ogni entità imposta `entity_id` nel costruttore, che HA usa come id suggerito (`internal_integration_suggested_object_id`, senza il nome del dispositivo davanti); `platform_domain` dichiarato da ogni classe concreta;
  - migrazione: `expected_entity_id` e `async_migrate_entity_ids` (rinomina nel registro; id occupato → WARNING e nessuna rinomina; INFO per ogni rinomina);
  - `thermostat_name` spostato qui da `sensor.py` (serve anche alla dashboard).
- `__init__.py`: `CONFIG_SCHEMA` (`config_entry_only_config_schema`), `async_setup` che registra l'azione, `async_migrate_entry` 1.1 → 1.2 (rifiuta versioni maggiori di 1).
- `config_flow.py`: `MINOR_VERSION = 2` (`CONFIG_MINOR_VERSION` in `const.py`), quindi le nuove installazioni non passano dalla migrazione.
- `sensor.py`: sensore di zona **"Setpoint"** (°C, `temperature`, `measurement`) (10.28).
- `binary_sensor.py`: **"Pompa di calore accesa"** globale (`running`, dall'Attuatore valvole letto nel ciclo) e **"Valvola aperta"** per zona (`opening`, dal finecorsa) (10.28); i binary sensor globali diventano non disponibili quando il valore letto è `None`.
- `switch.py`: solo `platform_domain`.
- `dashboard.py` (nuovo): generatore della dashboard e registrazione dell'azione `generate_dashboard` con `SupportsResponse.ONLY`; `ServiceValidationError` tradotto (`not_loaded`) se l'integrazione non è caricata (10.29).
- `services.yaml` (nuovo), `icons.json` (icone dei 3 nuovi sensori e dell'azione), `strings.json`, `translations/en.json`, `translations/it.json` (nomi dei nuovi sensori, testi `dashboard_*` in `common`, sezioni `services` ed `exceptions`).
- `scripts/make_brand_icon.py` (nuovo): disegna `brand/icon.png` (256 px) e `brand/icon@2x.png` (512 px) con Pillow: radiatore arancione stilizzato a tre blocchi (le zone) con onde di calore, su un quadrato arrotondato arancio chiaro. **Non eseguito**: l'esecuzione di script Python non è autorizzata in questo ambiente, quindi i file PNG li genera l'utente.
- Versione **0.1.2** in `manifest.json` e `pyproject.toml`.
- `README.md`, `README.it.md`: schema degli `entity_id`, tabelle delle entità con gli id, nuove entità, sezione "Aggiornamento dalla 0.1.1", sezione "Dashboard", script dell'icona in "Sviluppo".
- `docs/REQUIREMENTS.md`: chiarimenti 10.28–10.31 (sezioni 1–8 invariate).
- Test:
  - `tests/test_entity_ids.py` (nuovo, 5 test): `OBJECT_IDS` uguale ai nomi inglesi di `strings.json` (anche per la mansarda); id di zona, sistema e mansarda con HA in italiano; nuovi sensori con sorgenti disponibili, non disponibili e di nuovo disponibili; migrazione 1.1 → 1.2 (id creati in inglese e in italiano, id già corretto, switch, mansarda, id occupato con WARNING, entità funzionante sotto il nuovo id); id mantenuti dopo una rinomina dell'utente e una zona riconfigurata con un altro nome.
  - `tests/test_dashboard.py` (nuovo, 4 test): dashboard completa con sensore di rete e mansarda (sezioni, id, toggle, righe attributo, gauge con soglie configurate, nome del termostato); senza sensore di rete e mansarda; in italiano con un'entità rinominata e una disabilitata; azione senza voce caricata.
  - `tests/test_entities.py`: chiavi globali e di zona con i nuovi sensori.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito (anche `scripts/`).
- `.venv/bin/pytest` → **161 passed** (152 + 9 nuovi).
- API verificate nel codice di HA 2026.10.4 installato:
  - `entity_platform`: `entity_id` impostato dall'entità come id suggerito, ignorato se l'entità è già nel registro;
  - `ConfigEntry.async_migrate` (con solo `MINOR_VERSION` aumentata chiama `async_migrate_entry` se esiste) e `async_update_entry(minor_version=)`;
  - `EntityRegistry.async_update_entity(new_entity_id=)` (`ValueError` se l'id è registrato o presente negli stati);
  - `SupportsResponse.ONLY`, `config_entry_only_config_schema`, `async_loaded_entries`;
  - integrazione `brands`: per un componente custom legge `<componente>/brand/` (`icon.png`, `icon@2x.png`, `dark_icon.png`, …; `has_branding` = esiste la cartella `brand`).
- Documentazione attuale letta: card sections, heading, tile, gauge, entities (riga `attribute`) su home-assistant.io; azioni con risposta, `services.yaml`, sezioni `services` ed `exceptions` su contributors.home-assistant.io/core/integrations/actions/.

### Decisioni prese
- **10.28**: nuovi sensori al posto degli attributi (risposta 1).
- **10.29**: azione che genera la dashboard (risposta 2); gauge da −3 a +3 (risposta 3).
- **10.30**: mansarda `attic_<termostato>` (risposta 1 del secondo piano); zona rinominata → id invariati come in HA (risposta 2); nome "Pompa di calore accesa" (risposta 4).
- **10.31**: icona disegnata con Pillow (risposta 3); versione 0.1.2 (risposta 4).
- **Migrazione di tutte le entità**, anche quelle rinominate a mano prima della 0.1.2: è una tantum; dopo, le rinomine restano.
- **Nomi nella dashboard** presi dalle traduzioni delle entità (`entity`) e degli attributi, così non ci sono testi duplicati; solo i titoli delle sezioni sono nuovi testi `common`.
- **Gauge**: la documentazione indica `min`, `max` e `segments.from` come interi; le soglie di aggancio e rilascio sono decimali (−0,2 e 0,3). Il frontend li accetta come numeri; da controllare visivamente.
- **`scripts/`** nel repository: strumento di sviluppo, non installato da HACS (che copia solo `custom_components/`).

### Cosa resta
- Utente: eseguire `.venv/bin/python scripts/make_brand_icon.py`, controllare l'immagine, poi commit, push e release `v0.1.2`.
- Dopo l'aggiornamento in HA: controllare nel log le righe "Entity id renamed", aggiornare dashboard e automazioni con i nuovi id, generare la dashboard con l'azione e controllarne l'aspetto (in particolare il gauge e l'icona nella pagina delle integrazioni).

### Problemi aperti
1. Invariati rispetto alla Fase 8.
2. **Icona non ancora generata** (vedi sopra): finché `brand/` non esiste HA usa l'icona generica.
3. **hassfest** con `services.yaml` senza campi e con la cartella `brand/`: da controllare al prossimo push.
4. **Gauge con soglie decimali** (vedi Decisioni): verifica visiva sull'impianto.

---

## Fase 12 — Correzioni dopo l'osservazione sull'impianto

Segnalazioni dell'utente in modalità osservazione (Controllo attivo spento): surplus negativo, nessuna indicazione del setpoint applicato, soglie misurate sempre uguali, stime `unknown` su alcune zone. Divisa in tre sottofasi, un commit ciascuna, più un commit finale con la versione 0.1.3. Risposte al piano: surplus azzerato prima del filtro; setpoint applicato senza sorgenti aggiuntive oltre termostato/boost; sottofase C con entrambe le diagnostiche dello stimatore; nessun errore sospetto nello stimatore (le cause dei punti 3 e 4 sono comportamenti previsti, spiegati nel piano).

### 12A — Surplus mai negativo

#### Fatto
- `engine.py` (`_update_boost`): `surplus_raw = max(0, −scambio + P_pdc)` prima del filtro; l'EMA letta dalla memoria è portata a 0 se negativa (valori salvati dalle versioni precedenti). Commenti su `BoostInfo.surplus_kw` / `ema_kw`.
- `tests/test_engine.py`: `test_surplus_saturated_at_zero_before_the_filter` (prelievo a PdC spenta e accesa, decadimento del filtro verso 0 senza scendere sotto), `test_stored_negative_filtered_surplus_starts_from_zero` (EMA negativa salvata: congelata a 0 senza rete, poi risale da 0).
- `tests/test_boost.py`: con prelievo di 0,3 kW il surplus filtrato vale 0 (prima −0,3).
- `README.md`, `README.it.md`: "Come funziona", punto 5.
- `docs/REQUIREMENTS.md`: chiarimento 10.32.

#### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **163 passed** (161 + 2 nuovi).

#### Decisioni prese
- **Saturazione prima del filtro** (risposta 1): il surplus filtrato resta ≥ 0 e dopo un passaggio di nuvola risale subito, senza dover prima recuperare un valore negativo. Anche l'attributo `surplus` di "Boost attivo" e il log usano il valore saturato.

#### Cosa resta
- Commit 12A (utente), poi 12B (setpoint applicato) e 12C (diagnostica dello stimatore), infine la versione 0.1.3. *(12A e 12B committati dall'utente.)*

#### Problemi aperti
- Invariati rispetto alla Fase 11.

### 12B — Setpoint applicato

#### Fatto
- `sensor.py`: funzione `applied_setpoint` (valore e sorgente) e sensore di zona **"Setpoint applicato"** (`applied_setpoint`, °C, `temperature`, `measurement`) con attributo `source` (`thermostat` / `boost`). Le descrizioni dei sensori di zona ricevono anche i `ZoneParams` della zona (serve `tboost`).
- `entity.py`: `OBJECT_IDS["applied_setpoint"]` → `sensor.multizone_heating_zone_<zona>_applied_setpoint`.
- `icons.json` (`mdi:thermostat-auto`), `strings.json`, `translations/en.json`, `translations/it.json` (nome, attributo e i due valori).
- `dashboard.py`: tile "Setpoint applicato" subito dopo la temperatura attuale, con `state_content: [state, source]` (valore e sorgente nella stessa card); `tile()` accetta `state_content`.
- `README.md`, `README.it.md`: tabella delle entità di zona e contenuto della dashboard.
- `docs/REQUIREMENTS.md`: chiarimento 10.33.
- Test:
  - `tests/test_entities.py`: `test_applied_setpoint_thermostat_or_boost` (9 casi: nessuna forzatura, aggregazione, tempo minimo, boost, boost + tempo minimo, Tboost sotto o uguale al setpoint, setpoint non noto), `test_applied_setpoint_source_translated` (strings/en/it); valore e sorgente di una zona aggregata; nuova chiave di zona.
  - `tests/test_boost.py`: nel percorso completo del boost (Controllo attivo spento) la zona in boost mostra 24 °C `boost`, l'altra 21 °C `thermostat`; a boost finito (tempo minimo) di nuovo 21 °C `thermostat`.
  - `tests/test_dashboard.py`: tile con `state_content`, indici delle card spostati, nome in italiano.

#### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **173 passed** (163 + 10 nuovi).
- Documentazione attuale della tile card (home-assistant.io, versione 2026.12.1): `state_content` accetta `state`, `last_changed`, `last_updated` o un attributo, come stringa o lista.

#### Decisioni prese
- **Solo due sorgenti** (risposta 2): con aggregazione o tempo minimo la zona va verso il setpoint del termostato, e la ragione è già nel sensore "Ragione forzatura".
- **Boost sotto il setpoint**: se `Tboost ≤ SP` la sorgente resta `thermostat`, perché il termostato continua a chiamare fino al suo setpoint e mostrare `Tboost` darebbe un valore più basso di quello reale.
- **Zona non forzata**: mostra il setpoint del termostato (non `unknown`); `unknown` solo se il setpoint non è leggibile.
- **Icona fissa**: `icons.json` cambia icona solo in base allo stato, non agli attributi.

#### Cosa resta
- Commit 12B (utente), poi 12C (diagnostica dello stimatore), infine la versione 0.1.3.
- Dopo l'aggiornamento: rigenerare la dashboard con l'azione e controllare che la tile mostri la sorgente tradotta (la documentazione non dice se il frontend traduce i valori degli attributi in `state_content`).

#### Problemi aperti
- Invariati rispetto alla Fase 11.

### 12C — Diagnostica dello stimatore

#### Fatto
- `estimator.py`:
  - nuovi tipi `RunState` (`idle`, `waiting_rise`, `measuring_slope`, `not_measured`), `RunOutcome` (`recorded`, `slope_too_short`, `run_ended_no_rise`, `discarded_temperature`, `discarded_inputs`, `run_skipped`), `Measurement` (valore e istante), `Outcome` (esito, istante, minuti da t0) e `SubjectStatus`;
  - `_record` salva anche l'ultima misura di ogni grandezza; ogni fine di accensione (registrata, troppo breve, senza salita, scartata, saltata) salva l'esito; `_discard` distingue temperatura e ingressi non disponibili;
  - `last_measurements(subject)` e `status(subject)` (lo stato si ricava dalla misura in corso e dall'ultimo `heating` visto, nuovo campo di `_Tracker`);
  - `as_dict` / `from_dict`: chiavi `last` e `outcome` per soggetto, accanto alle grandezze. I dati della 0.1.2 si leggono senza modifiche, e la 0.1.2 ignora le nuove chiavi (non sono grandezze). Valori non validi o date senza fuso orario sono scartati. Gli ultimi valori non vengono potati dopo 7 giorni; `retain` dimentica anche questi.
- `controller.py`: `CycleData.last_measurements` e `CycleData.estimator_status`, calcolati a ogni ciclo.
- `storage.py`: formato documentato.
- `sensor.py`:
  - attributi `last_value` / `last_measured` (ISO) su tutte le stime;
  - sensore diagnostico ENUM **"Stato stimatore"** per zona (`estimator_state`) e per termostato della mansarda (`airleaf_estimator_state`, con il nome del termostato), con attributi `run_start`, `last_outcome`, `last_outcome_time`, `last_run_minutes`;
  - `_AirLeafNameMixin` condiviso dai due sensori della mansarda;
  - il sensore di stato della mansarda è incluso nella rimozione delle entità dei termostati tolti (10.18).
- `entity.py`: `OBJECT_IDS["estimator_state"]`, `ATTIC_KEYS` con `estimator_state` (`…_zone_<zona>_estimator_state`, `…_attic_<termostato>_estimator_state`).
- `dashboard.py`: nella card delle stime di ogni zona, riga "Stato stimatore" e riga attributo "Ultimo esito"; nella mansarda, riga "Stato stimatore {termostato}".
- `icons.json`, `strings.json`, `translations/en.json`, `translations/it.json`: nomi, stati, attributi ed esiti in en/it; icone per stato.
- `README.md`, `README.it.md`: "Come funziona" punto 7, tabella delle entità di zona, mansarda, nuova sezione "Stime e stato dello stimatore", contenuto della dashboard.
- `docs/REQUIREMENTS.md`: chiarimento 10.34.
- Test:
  - `tests/test_estimator.py` (12 nuovi): stato e ultime misure lungo un'accensione registrata; esito di ogni accensione non registrata (7 casi parametrizzati); ripresa dopo un'accensione saltata; ultime soglie con media invariata; persistenza (formato, rilettura, potatura dopo 7 giorni, `retain`); dati della 0.1.2 e valori non validi.
  - `tests/test_entities.py` (2 nuovi): accensione saltata all'avvio (`not_measured`, `run_skipped`, poi di nuovo `waiting_rise`); traduzioni di stati, esiti e attributi e icone. Il percorso completo delle stime controlla anche lo stato in ogni fase, `last_value` / `last_measured`, i dati salvati e il ripristino dopo la ricarica; nella mansarda nome, stato e categoria del nuovo sensore. Chiavi di zona e mansarda aggiornate.
  - `tests/test_dashboard.py`: righe di stato ed esito (en/it), riga della mansarda.
  - `tests/test_entity_ids.py`: nomi della mansarda per tutte le `ATTIC_KEYS`, id del nuovo sensore per zona e mansarda.

#### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **187 passed** (173 + 14 nuovi).

#### Decisioni prese
- **Entrambe le diagnostiche** (risposta 3): ultima misura sulle stime e sensore di stato.
- **Nessun dettaglio in testo libero** (diverso dal piano, che prevedeva `last_outcome_detail`): sarebbe stato solo in inglese, contro la regola dei testi en/it. Al suo posto lo scarto è diviso in due esiti tradotti e c'è `last_run_minutes`. Il dettaglio resta nel log DEBUG.
- **Stato `not_measured`** (in più rispetto al piano): senza di esso un'accensione saltata o scartata sembrerebbe `idle` mentre la valvola è aperta.
- **Ultimi valori ed esiti persistenti e senza scadenza**: dopo un riavvio si vede ancora perché una zona è `unknown`, anche se l'ultima misura ha più di 7 giorni.
- **Le soglie non producono esiti**: i fronti di `R_z` non sono accensioni; per le soglie basta `last_measured`. I fronti ignorati per cambio di setpoint restano solo nel log DEBUG.
- **Orari come stringhe ISO** negli attributi (come `sun.sun`), uguali nel salvataggio e negli attributi.

#### Cosa resta
- Commit 12C (utente), poi il commit con la versione 0.1.3. *(12C committato dall'utente: `0bdbb79`.)*
- Dopo l'aggiornamento: rigenerare la dashboard; dopo qualche accensione controllare "Stato stimatore" e "Ultimo esito" delle zone che restano `unknown`.

#### Problemi aperti
- Invariati rispetto alla Fase 11.

### Versione 0.1.3

#### Fatto
- Versione **0.1.3** in `manifest.json` e `pyproject.toml`.
- Commit della fase: 12A `ff9b6ce`, 12B `12ae314`, 12C `0bdbb79`.

#### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **187 passed**.

#### Decisioni prese
- **Nessuna migrazione**: la voce di configurazione resta 1.2 (nessuna nuova chiave nelle opzioni o nelle subentry) e i dati salvati della 0.1.2 si leggono senza modifiche (10.34). Le nuove entità (10.33, 10.34) vengono create al riavvio con gli `entity_id` dello schema 10.30.
- **Nessuna nota di aggiornamento nei README**: dalla 0.1.2 non cambiano id né configurazione; basta rigenerare la dashboard per vedere le nuove card.

#### Cosa resta
- Utente: commit della versione, push, release/tag `v0.1.3` su GitHub.
- Dopo l'aggiornamento sull'impianto: riavviare HA, rigenerare la dashboard con l'azione `multizone_heating.generate_dashboard`, controllare la sorgente tradotta nella tile "Setpoint applicato" (12B) e lo stato dello stimatore delle zone `unknown` (12C).

#### Problemi aperti
- Invariati rispetto alla Fase 11.

---

## Fase 13 — Anomalia "non si scalda", salita a 0,2 °C, tempo di funzionamento PdC

Richieste dell'utente: (1) un sensore con il tempo da cui la PdC è accesa; (2) notifiche "la temperatura non è salita entro N min" con N anche di 3 minuti: non usare lo stimatore, limite fisso di 1 ora; (3) nello stimatore soglia di 0,2 °C per riconoscere la salita.

### Causa delle notifiche dopo pochi minuti
Il limite dell'anomalia era `2 × tempo morto stimato` (sez. 7, `Estimator.no_heat_timeout`). Con la salita confermata a +0,1 °C e sensori che oscillano di 0,1 °C, bastava un passo di rumore che restasse per 3 cicli (mediana su 5 campioni) per registrare un tempo morto di 1–2 minuti; la media dei 7 giorni scendeva e il limite diventava di 2–4 minuti.

### Fatto
- `const.py`: `DEFAULT_TEMPERATURE_STEP = 0.1` → `ESTIMATOR_RISE_STEP = 0.2`; `DEFAULT_NO_HEAT_TIMEOUT_MINUTES` → `NO_HEAT_TIMEOUT_MINUTES = 60` (non è più un valore di riserva).
- `estimator.py` (sempre senza import di HA): passo di default 0,2 °C; tolto `no_heat_timeout()`; costante `NO_HEAT_TIMEOUT` (60 min da t0) usata per l'anomalia; docstring del modulo aggiornata.
- `notify.py`: tolto il callback `no_heat_timeout` dal costruttore di `Notifier`; il testo dell'anomalia usa i 60 minuti fissi.
- `controller.py`: tolto `_no_heat_timeout`; commento del DEBUG su `target_temp_step` (passo 0,2).
- `sensor.py`: funzione `heat_pump_run_minutes` e sensore globale **"Tempo di funzionamento PdC"** (`heat_pump_run_time`, `duration`, min, precisione 0): `now − pdc_started` della memoria del motore, 0 a PdC spenta, `unknown` se accesa senza avvio noto.
- `entity.py`: `OBJECT_IDS["heat_pump_run_time"] = "heat_pump_running_time"`.
- `icons.json` (`mdi:timer-outline`), `strings.json`, `translations/en.json`, `translations/it.json` (nome del sensore).
- `dashboard.py`: riga "Tempo di funzionamento PdC" nella sezione Sistema, prima del tempo minimo residuo.
- `README.md`, `README.it.md`: punto 7 di "Come funziona" (salita a 0,2 °C), tabella delle entità globali, contenuto della dashboard, descrizione dell'anomalia "non si scalda".
- `docs/REQUIREMENTS.md`: chiarimenti 10.35–10.37 (sezioni 1–8 invariate).
- Versione **0.1.4** in `manifest.json` e `pyproject.toml`.
- Test:
  - `tests/test_estimator.py`: serie sintetica con gradino di 0,2 °C (tempo morto 12 min e pendenza 0,6 °C/h invariati); nuovo `test_rise_needs_two_tenths` (+0,1 °C costante non è salita, +0,2 °C sì); `test_not_heating_anomaly_ignores_the_estimated_dead_time` (tempo morto stimato di 1,5 min o 45 min: anomalia sempre e solo dopo 60 min) al posto del test sul doppio del tempo morto; test di risoluzione portato a 60 min.
  - `tests/test_entities.py`: nuova chiave globale; `test_heat_pump_running_time` (0 a PdC spenta, 25 min dopo 25 cicli, valore mantenuto dopo la ricarica, di nuovo 0 allo spegnimento, unità, classe, nome); `test_heat_pump_run_minutes_unknown_start`; funzione `rise` con gradino di 0,2 °C.
  - `tests/test_dashboard.py`, `tests/test_entity_ids.py`: nuovo id nella sezione Sistema e nello schema degli id.
  - `tests/test_notify.py`: nuovo costruttore di `Notifier`.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **190 passed** (187 + 3 nuovi).
- Nessuna nuova API di Home Assistant: il sensore usa `SensorDeviceClass.DURATION` e `UnitOfTime.MINUTES` come "Tempo minimo residuo".

### Decisioni prese
- **Approvazione dei requisiti**: le tre modifiche sono richieste esplicite dell'utente, registrate come 10.35–10.37; le sezioni 1–8 non cambiano.
- **Tempo di funzionamento a PdC spenta = 0** (non `unknown`): il grafico resta continuo e torna a zero a ogni spegnimento. `unknown` solo nel caso anomalo di PdC accesa senza avvio.
- **Stesso avvio del tempo minimo** (`pdc_started`, persistito): dopo un riavvio di HA il conteggio continua; se la PdC era accesa senza istante salvato si parte da `last_changed` dell'Attuatore valvole (4.2).
- **Nessun attributo**: il valore è il sensore stesso; nessuna `state_class` (come "Tempo minimo residuo"), per non generare statistiche a lungo termine su un contatore che si azzera.
- **Limite rimosso dallo stimatore anche nel codice**: il metodo `no_heat_timeout` e il callback verso le notifiche sono stati eliminati, così le stime non possono più influenzare il controllo né le notifiche.
- **Aggregati salvati non azzerati**: i tempi morti misurati con il passo di 0,1 °C restano nella media dei 7 giorni finché non scadono. Non influenzano più nulla (solo diagnostica); dopo 7 giorni la media contiene solo misure con 0,2 °C.
- **Nessuna migrazione**: nessuna nuova chiave di configurazione e nessun cambio nel formato salvato; il nuovo sensore viene creato al riavvio con l'id dello schema 10.30.

### Cosa resta
- Utente: commit, push, release/tag `v0.1.4`.
- Dopo l'aggiornamento: riavviare HA, rigenerare la dashboard per avere la riga "Tempo di funzionamento PdC". I tempi morti dei prossimi giorni saranno un po' più lunghi di prima (salita a 0,2 °C).

### Problemi aperti
- Invariati rispetto alla Fase 11.
- **Zone che scaldano molto lentamente**: con la salita a 0,2 °C, una zona che impiega più di 60 minuti a salire di 0,2 °C genera l'anomalia anche se scalda. Da osservare sull'impianto.

---

## Fase 14 — Destinatari di notifica doppi

Segnalazione dell'utente: ogni notifica arrivava due volte, identica. Causa: lo stesso destinatario era selezionato sia tra le azioni di notifica legacy sia tra le entità `notify`; il notifier invia una volta per lista (`notify.<nome>` e poi `notify.send_message`), quindi il comportamento del codice era corretto ma la configurazione lo permetteva senza avvisare.

### Fatto
- `config_flow.py`: `_validate_notifications` restituisce `{"base": "duplicate_notify_target"}` se un'azione legacy coincide con un'entità selezionata (dopo il controllo sul formato `invalid_notify_service`). Vale per la configurazione iniziale e per le opzioni, che usano la stessa funzione.
- `strings.json`, `translations/en.json`, `translations/it.json`: errore `duplicate_notify_target` nei blocchi `error` di config e options.
- `README.md`, `README.it.md`: nota sotto la tabella della pagina Notifiche (non scegliere lo stesso destinatario nelle due liste, quale tenere, limiti del controllo).
- `docs/REQUIREMENTS.md`: chiarimento 10.38 (sezioni 1–8 invariate).
- Test in `tests/test_config_flow.py`:
  - `test_user_flow_full_with_validation`: stesso destinatario nelle due liste → errore, poi destinatari diversi → voce creata;
  - nuovo `test_options_notifications_duplicate_target`: errore con il doppione in mezzo ad altri destinatari, opzioni non modificate; con destinatari diversi il salvataggio riesce.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **191 passed** (190 + 1 nuovo).
- Nessuna nuova API di Home Assistant: errori del form con la chiave `base`, come `invalid_temperature_order` delle zone.

### Decisioni prese
- **Errore nel form invece di togliere il doppione all'invio**: una rimozione silenziosa non farebbe capire quale dei due destinatari viene usato.
- **Errore sulla chiave `base`**: riguarda due campi insieme, quindi compare in cima al form e non sotto uno solo.
- **Solo nomi identici**: `notify.telefono` come azione e `notify.telefono` come entità. Gruppi, `notify.notify` o servizio ed entità con nomi diversi per lo stesso dispositivo non vengono riconosciuti: servirebbe risolvere gruppi e dispositivi.
- **Nessuna migrazione e nessun cambio di versione**: le opzioni già salvate con il doppione restano valide (l'invio non cambia) e vanno corrette dall'utente; il controllo scatta al prossimo salvataggio della pagina Notifiche.

### Cosa resta
- Utente: commit; togliere il destinatario doppio da una delle due liste in Impostazioni → Dispositivi e servizi → Multizone Heating → Configura → Notifiche. *(Committato dall'utente: `4de9ecd`.)*
- Eventuale versione 0.1.5 da decidere con l'utente. *(Decisa: 0.1.5 con la Fase 15.)*

### Problemi aperti
- Invariati rispetto alla Fase 13.

---

## Fase 15 — Dashboard con card stack, layout e stile (versione 0.1.5)

Richiesta dell'utente: ogni zona come un'unica card stack (esempio fornito: `vertical-stack` con titolo, tile affiancate in un `horizontal-stack`, gauge, entities, pulsante), il pulsante apre lo stimatore; parametro per la disposizione verticale (predefinita) o orizzontale; parametro per lo stile nativo (predefinito) o `custom:vertical-stack-in-card`.

Risposte dell'utente al piano: pulsante verso una subview con `dashboard_url` come parametro (B2); nome "Stimatore"; uniformare tutte le sezioni; "orizzontale" = card esterna orizzontale; con `stack_in_card` anche le righe interne diventano `custom:vertical-stack-in-card` con `horizontal: true`; versione 0.1.5.

### Fatto
- `dashboard.py`:
  - ogni sezione è `{"type": "grid", "cards": [stack con titolo]}`, senza heading; `stack()` sceglie il tipo in base a layout e stile; `side_by_side()` mette le tile in una riga (una tile sola resta com'è);
  - zona: riga di tile (temperatura, setpoint applicato con `state_content`), gauge, entities, pulsante Stimatore; Sistema: stato, riga Controllo attivo + PdC accesa, righe; Fotovoltaico: riga surplus + boost attivo, righe; Mansarda: pulsante Stimatore;
  - `estimator_button()` crea la subview (`estimator-<nome>` univoco, `subview: true`, `back_path`, vista a sezioni con la card delle stime) e il pulsante (`button`, `show_name: true`, `show_icon: false`, `tap_action` `navigate`); niente pulsante né subview senza stime abilitate;
  - layout orizzontale: card esterna orizzontale e `column_span: 4` sulla sezione;
  - azione con schema `layout` / `style` (`probatio.In`, con valori predefiniti) e `dashboard_url` facoltativo: spazi e `/` iniziali e finali tolti, URL non valido → `ServiceValidationError` `invalid_dashboard_url`; predefinito `dashboard-<titolo>` (`default_dashboard_url`).
- `services.yaml`: campi `layout` e `style` (selettori `select` con `translation_key`) e `dashboard_url` (testo).
- `strings.json`, `translations/en.json`, `translations/it.json`: `dashboard_estimator` ("Estimator" / "Stimatore"), `dashboard_estimator_view` (titolo della subview), eccezione `invalid_dashboard_url`, `selector` `dashboard_layout` / `dashboard_style`, nomi e descrizioni dei campi dell'azione.
- `README.md`, `README.it.md`: sezione Dashboard riscritta (URL della dashboard, tabella delle opzioni, esempio YAML, prerequisito di `vertical-stack-in-card`, contenuto delle sezioni e delle subview).
- `docs/REQUIREMENTS.md`: chiarimento 10.39 (modifica 10.29; sezioni 1–8 invariate).
- Versione **0.1.5** in `manifest.json` e `pyproject.toml`.
- Test in `tests/test_dashboard.py` (riscritto per la nuova struttura, 14 casi in più):
  - default verticale e nativo: titoli e tipi delle stack, id e ordine delle entità, riga di tile, gauge, righe, pulsante, subview di zone e mansarda (percorsi, titolo, `back_path`, stime, stato ed esito);
  - le 4 combinazioni di `layout` e `style` (tipo della card esterna e delle righe, `column_span`, stessi contenuti e stesse subview del default);
  - `dashboard_url`: predefinito italiano dal titolo, URL personalizzato con spazi e `/`, stringa vuota = predefinito; 4 URL non validi;
  - layout, stile o campo sconosciuti rifiutati dallo schema;
  - zona senza stime abilitate: niente pulsante né subview;
  - `services.yaml` letto da HA: campi, valori predefiniti, selettori e traduzioni delle opzioni;
  - test esistenti (italiano, entità rinominate e disabilitate, voce non caricata) adattati.

### Verifiche
- `.venv/bin/ruff check .` → pulito; `.venv/bin/ruff format --check .` → pulito.
- `.venv/bin/pytest` → **205 passed** (191 + 14 nuovi).
- Documentazione di HA verificata: `vertical-stack` / `horizontal-stack` (`title`, `cards`); card `button` (`name`, `show_name`, `show_icon`, `tap_action`; senza entità il nome compare solo se impostato); azione `navigate` (`navigation_path`); viste `subview` e `back_path`; sezioni `column_span` (limitato da `max_columns`); `custom:vertical-stack-in-card` (`title`, `cards`, `horizontal`). Selettori `select` con `translation_key` e campi dell'azione verificati sul codice di HA installato (`helpers/selector.py`, `helpers/service.py`).

### Decisioni prese
- **URL predefinito `dashboard-<titolo>`**: la documentazione di HA non dice come viene proposto l'URL di una nuova dashboard, quindi il README chiede di impostarlo esplicitamente (o di passare `dashboard_url`).
- **Titolo nella stack, niente heading**: come nell'esempio dell'utente; le stack accettano `title`.
- **Titolo della subview tradotto come modello** (`Estimator – {subject}`): evita il trattino lungo nel codice (ruff RUF001) e resta traducibile.
- **Pulsante senza icona** (`show_icon: false`), come nell'esempio; il nome è sempre impostato perché senza entità la card non ne mostrerebbe uno.
- **Una tile sola non va in una riga**: se una delle due tile è disabilitata, resta da sola senza stack.
- **Valori non validi di `layout` / `style` rifiutati dallo schema** (messaggio standard di HA): dall'interfaccia sono selettori, quindi solo da YAML si può sbagliare; l'URL invece è testo libero e ha un errore tradotto.
- **Nessuna migrazione**: nessun cambio a configurazione, entità o dati salvati; basta rigenerare la dashboard.

### Cosa resta
- Utente: commit, push, release/tag `v0.1.5`.
- Dopo l'aggiornamento: riavviare HA, creare (o rinominare) la dashboard con l'URL `dashboard-riscaldamento` o passare `dashboard_url`, rigenerarla e provare il pulsante Stimatore e la freccia indietro della subview. Con `stack_in_card`, installare prima `vertical-stack-in-card` da HACS.

### Problemi aperti
- Invariati rispetto alla Fase 13.
- **Layout orizzontale su schermi stretti**: su telefono la sezione è larga una colonna e le card affiancate restano strette (la `column_span` è limitata dalla larghezza dello schermo). Da provare sull'impianto.

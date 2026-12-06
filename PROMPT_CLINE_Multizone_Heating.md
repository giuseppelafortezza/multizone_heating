# Prompt per Cline — Integrazione Home Assistant "Multizone Heating"

> **Come usarlo**: metti questo file nella root di un repository git vuoto e scrivi a Cline:
> *"Leggi PROMPT_CLINE_Multizone_Heating.md e inizia dalla Fase 0."*
> Consigliato: Claude Opus per le Fasi 0–3 (architettura e logica di controllo), poi un modello più piccolo.

---

## 0. Ruolo e regole di lavoro

Sei uno sviluppatore senior di integrazioni custom per Home Assistant. Devi creare da zero l'integrazione **Multizone Heating** (dominio `multizone_heating`) che supervisiona un impianto di riscaldamento multizona a pompa di calore, comandato da Shelly e da uno script già esistente (TA1).

Regole:

1. **Lavora per fasi** (sezione 9). Alla fine di ogni fase: fermati, riassumi cosa hai fatto, aggiorna `docs/PROGRESS.md`, aspetta la mia approvazione.
2. Nella Fase 0 copia **integralmente** le sezioni 1–8 di questo file in `docs/REQUIREMENTS.md`. Da lì in poi quella è la fonte di verità: non cambiare requisiti senza chiedermelo. Se trovi un'ambiguità o un conflitto, **chiedi**, non inventare.
3. Prima di scrivere codice che usa API di Home Assistant, **verifica sulla documentazione sviluppatori attuale** (developers.home-assistant.io) che l'API sia quella dell'ultima versione stabile (config flow, config subentries, `entry.runtime_data`, entity naming, selettori, `weather.get_forecasts`, notify). Non usare API deprecate.
4. Codice: Python asincrono, nessun I/O bloccante nel loop, type hints ovunque, `ruff` pulito, logica di controllo **pura** (senza dipendenze da HA) in un modulo separato e testabile.
5. Niente raffrescamento: il componente gestisce **solo il riscaldamento**. Non aggiungere predisposizioni, opzioni o codice per il raffrescamento.
6. Testi utente in **inglese e italiano** (`strings.json`, `translations/en.json`, `translations/it.json`). Codice, commenti e nomi in inglese.

---

## 1. Ambito

- Integrazione custom per Home Assistant, ultima versione stabile, distribuita dal mio repository git e installabile come repository custom HACS (oggi "Marketplace").
- Una sola modalità: **supervisore**. Un interruttore globale **"Controllo attivo"**: se spento il componente legge, calcola, stima, logga e notifica, ma **non comanda alcuna uscita**.
- Gestisce solo il riscaldamento.

## 2. Impianto (contesto)

- Generatore: pompa di calore **Ariston Nimbus 50**. È accesa dallo script **TA1** sullo Shelly 1 Mini Gen3 **.211** quando almeno una zona ha la valvola aperta (finecorsa). Lo stato della PdC per noi è **l'uscita (switch) del .211**, chiamata nel componente **"Attuatore valvole"** (en: "Valve actuator"; chiave `valve_actuator`). Il componente **non comanda mai** l'Attuatore valvole.
- **Zone comandabili (5)**: Living, Cucina, Camera Letto, Cameretta, Studio. Ognuna ha:
  - un termostato **Avatto WT410** (Tuya) integrato in HA come entità `climate` → leggo `current_temperature`, `temperature` (setpoint) e, se disponibili, `target_temp_step` / precisione;
  - uno **Shelly 1 Mini Gen3** (.206–.210) con il contatto del termostato sull'**ingresso** (richiesta naturale, entità `binary_sensor`) e l'**uscita** (entità `switch`) libera, usata dal componente per **forzare** la zona;
  - una valvola su uno **Shelly 2PM Gen3** (.201–.203) con il **finecorsa** letto come `binary_sensor` (ingresso in Detached);
  - un **Text 200** virtuale sul 1 Mini con lo stato valvola scritto da TA1 (CHIUSA, IN APERTURA, APERTA, IN CHIUSURA, GUASTO: NON SI APRE, GUASTO: NON SI CHIUDE, ERRORE TERMOSTATO, ERRORE VALVOLE).
- **Mansarda**: fancoil con **3 termostati Innova AirLeaf** (entità `climate`) in OR. La richiesta arriva direttamente a TA1 dal **finecorsa ch1 dello Shelly 2PM .204**. Il componente **non può forzarla** (nessuna uscita).
- **Servizi**: zona derivata gestita da TA1 → ignorata dal componente.
- **Energia**: un sensore di **scambio con la rete** dell'abitazione (positivo = prelievo, negativo = immissione, W o kW: gestire l'unità). Nessuna batteria. Nessun misuratore dedicato alla PdC: si usa una **potenza nominale configurabile, default 1,35 kW**.
- **Opzionali**: entità `weather` standard (previsioni orarie), integrazione `sun` (`sun.sun`).

### Prerequisiti sull'impianto (da riportare nel README come checklist di messa in servizio)

- [ ] Ingresso dei 1 Mini termostato (.206–.210) in modalità **Detached** (già fatto: solo da verificare).
- [ ] **Auto OFF = 600 s** sull'uscita dei 1 Mini termostato. Verificato: ogni `turn_on` da HA azzera il timer → se HA si ferma, ogni forzatura cade entro 10 minuti.
- [ ] Script **TA1** modificato perché la richiesta di zona sia **ingresso OR uscita** del 1 Mini (fuori dallo scopo di questo progetto: lo fornisco io).
- [ ] Entità Shelly necessarie abilitate in HA (ingressi detached, finecorsa, Text 200).

## 3. Definizioni

Per ogni zona comandabile `z`:

| Simbolo | Significato | Fonte |
|---|---|---|
| `T_z` | temperatura attuale | climate `current_temperature` |
| `SP_z` | setpoint | climate `temperature` |
| `R_z` | richiesta naturale del termostato | ingresso 1 Mini |
| `F_z` | forzatura comandata dal componente | stato interno + uscita 1 Mini |
| `V_z` | valvola aperta | finecorsa 2PM |
| `D_z` | distanza dal setpoint = `SP_z − T_z` | calcolata |
| attiva | `R_z or F_z` | calcolata |

Parametri per zona: `delta_z` (default 0,5 °C), `Tmin_z` (default 15 °C), `Tmax_z` (default 30 °C, solo sicurezza), `Tboost_z` (temperatura di boost).

`PdC_on` = Attuatore valvole (switch del .211) acceso.

## 4. Logica di controllo (ciclo ogni 60 s, configurabile)

A ogni ciclo, nell'ordine:

### 4.1 Lettura e validazione
- Leggi tutte le entità. Se per una zona `climate` o ingresso/uscita del 1 Mini non sono disponibili → la zona è **esclusa** (nessuna forzatura) e si genera un'anomalia.
- Se il Text 200 di una zona contiene `GUASTO` o `ERRORE` → anomalia.
- Se `T_z < Tmin_z` → anomalia "temperatura bassa" (**solo notifica, nessun antigelo**).

### 4.2 Tracciamento accensione PdC e tempo minimo
- Al passaggio di `PdC_on` da spenta ad accesa salva **istante di avvio** in modo persistente (`helpers.storage.Store`) e incrementa il contatore accensioni del giorno.
- All'avvio di HA: rileggi l'istante salvato e **controlla lo stato attuale dell'Attuatore valvole**: se la PdC è spenta → azzera; se è accesa e c'è un istante salvato coerente → riprendi; se è accesa senza istante salvato → usa `last_changed` dell'Attuatore valvole.
- `tempo_minimo_attivo` = `PdC_on` e `now − avvio < tempo_minimo` (default **60 min**).
- Registra quali zone sono state **attive durante l'accensione corrente** (insieme che si azzera allo spegnimento della PdC).

### 4.3 Aggregazione
- **Innesco**: con `PdC_on`, l'aggregazione diventa attiva quando
  - una zona con `R_z` raggiunge `T_z ≥ SP_z − soglia_aggancio` (default **0,2 °C**), **oppure**
  - una zona deve essere forzata per il tempo minimo (4.4).
  Resta attiva fino allo spegnimento della PdC.
- **Ingresso**: con aggregazione attiva, a ogni ciclo si forzano **tutte** le zone con `not R_z`, `T_z < SP_z` e `T_z < Tmax_z`, in ordine di `D_z` decrescente.
- **Rilascio**: una zona forzata per aggregazione viene rilasciata quando `T_z ≥ SP_z + soglia_rilascio` (default **0,3 °C**) **e** il tempo minimo è trascorso.
- Nota: la zona che ha innescato non va forzata finché il suo termostato chiama (con isteresi WT410 si spegne intorno a `SP + 0,5`).

### 4.4 Tempo minimo
- Finché `tempo_minimo_attivo`: **ogni zona attiva durante l'accensione corrente resta forzata**, anche se soddisfatta, inclusa la zona che ha chiamato quando il suo termostato smette di chiamare. Unico limite: `Tmax_z`.
- Se la PdC si spegne prima della fine del tempo minimo (es. accensione dovuta solo alla mansarda, zone non disponibili) → anomalia "tempo minimo non rispettato" con la causa.

### 4.5 Boost fotovoltaico
- `surplus_raw = −scambio_rete + (P_pdc se PdC_on altrimenti 0)` in kW (positivo = energia disponibile per la PdC).
- Filtro esponenziale: `ema += α·(surplus_raw − ema)`, `α = 1 − exp(−Δt/τ)`, `τ` default **10 min**.
- **Avvio boost**: `ema ≥ soglia_boost` (default **1,5 kW**) per almeno **5 min** consecutivi; se la PdC è **spenta** servono inoltre:
  - tempo al prossimo tramonto (`sun.sun` `next_setting`) ≥ tempo minimo;
  - se configurato il meteo: nuvolosità prevista per la prossima ora (`weather.get_forecasts`, tipo `hourly`, `cloud_coverage`) ≤ soglia nuvole (default **70 %**); se il dato manca, il controllo è ignorato e lo si logga.
- **Fine boost**: `ema < soglia_boost − isteresi_boost` (default **0,3 kW**) per almeno **10 min** consecutivi.
- **Zone in boost** (solo zone comandabili): a ogni ciclo, con boost attivo, forza **tutte** le zone con `T_z < Tboost_z` in ordine di distanza da `Tboost_z` decrescente. Una zona esce dal boost a `T_z ≥ Tboost_z` e può rientrare solo se `T_z < Tboost_z − delta_z`. Limite `Tmax_z`.
- Un'accensione avviata dal boost rispetta comunque il tempo minimo (4.4).

### 4.6 Composizione e attuazione
- `F_z` = OR delle ragioni {AGGREGAZIONE, TEMPO_MINIMO, BOOST}, mai se `T_z ≥ Tmax_z` (in quel caso anomalia). Esporre la ragione (o le ragioni) in un sensore.
- Se **Controllo attivo**:
  - per ogni zona forzata chiama `switch.turn_on` sull'uscita del 1 Mini **a ogni ciclo** (rinnova l'Auto OFF), in ordine di distanza;
  - per ogni zona non più forzata chiama `switch.turn_off`;
  - all'avvio dell'integrazione spegni le uscite dei 1 Mini che risultano accese senza una ragione di forzatura (le uscite sono di proprietà del componente).
- Se **Controllo disattivo**: nessun comando; le decisioni sono calcolate e loggate come "avrei fatto".

### 4.7 Mansarda (solo se configurata)
- La sua richiesta (finecorsa .204 ch1) può accendere la PdC e conta per il tempo minimo e per lo stato del sistema.
- **Esclusa** da forzature, aggregazione e boost.
- Ha una sua pagina di configurazione. La logica specifica sarà definita in seguito: lascia un punto di estensione documentato, senza implementarla.

### 4.8 Stato del sistema (priorità decrescente)
`ERRORE` (anomalia bloccante attiva) → `BOOST` → `TEMPO_MINIMO` → `AGGREGAZIONE` → `RICHIESTA` (PdC accesa per richiesta naturale) → `SPENTO`. Attributi: controllo attivo sì/no, zone forzate con ragioni, tempo minimo residuo.

## 5. Stimatore (solo diagnostica)

Per ogni zona comandabile e per ciascuno dei 3 termostati AirLeaf della mansarda:

- **t0**: primo ciclo con valvola aperta (`V_z`, per la mansarda il finecorsa .204 ch1) **e** `PdC_on`. `T0` = temperatura filtrata a t0.
- **Filtro anti-oscillazione** (i sensori oscillano di 0,1): mediana mobile su 5 campioni; la salita è confermata quando la temperatura filtrata resta `≥ T0 + passo` per **3 cicli consecutivi**. Il passo si legge dall'entità `climate` (`target_temp_step`/precisione), default **0,1 °C**.
- **Tempo morto** = istante del primo dei 3 cicli − t0.
- **Pendenza** (°C/h) = regressione lineare della temperatura filtrata dal momento della salita fino a chiusura valvola o spegnimento PdC; scarta i cicli con meno di 15 min di dati.
- **Isteresi reale del termostato** (solo zone WT410): sui fronti di `R_z` registra `T_z − SP_z` in accensione e in spegnimento.
- **Valori esposti**: **media giornaliera degli ultimi 7 giorni** (media delle medie giornaliere). Memorizza solo aggregati giornalieri (somma, conteggio) per 7 giorni in `Store`, non campioni grezzi.
- Le grandezze stimate **non** influenzano il controllo, tranne la soglia anomalia "zona forzata che non si scalda" (sezione 7).

## 6. Configurazione da UI

Config flow con **voce principale + config subentries** (verifica l'API attuale). Una pagina per sezione:

- **Generale**: **Attuatore valvole** (switch del TA1, .211), durata ciclo (60 s), tempo minimo (60 min), soglia aggancio (0,2), soglia rilascio (0,3).
- **Energia/FV**: sensore scambio rete (selettore entità + opzione "inverti segno"), potenza PdC (1,35 kW), soglia boost (1,5 kW), isteresi (0,3 kW), τ filtro (10 min), ritardo avvio (5 min), ritardo fine (10 min), meteo opzionale, soglia nuvole (70 %), uso del tramonto (sì).
- **Zona** (subentry, una per zona): nome, climate, ingresso 1 Mini, uscita 1 Mini, finecorsa, Text 200 (opzionale), delta (0,5), Tmin (15), Tmax (30), Tboost.
- **Mansarda** (subentry **opzionale**, al massimo una): 3 climate AirLeaf, finecorsa .204 ch1. Se non configurata, l'integrazione funziona normalmente: nessuna entità, stima o notifica della mansarda, e la logica non la considera (sez. 4.7 disattivata).
- **Notifiche**: uno o più servizi di notifica (es. `notify.mobile_app_*`), intervallo minimo di ripetizione della stessa anomalia (default 30 min).

Tutti i parametri modificabili in seguito (options flow / riconfigurazione subentry) senza reinstallare.

## 7. Entità, notifiche, log

**Per zona**: `binary_sensor` richiesta naturale; `binary_sensor` forzata; `sensor` ragione forzatura; `sensor` distanza dal setpoint; diagnostica: tempo morto, pendenza, soglia di accensione misurata, soglia di spegnimento misurata.
**Mansarda** (solo se configurata): diagnostica tempo morto e pendenza per ogni AirLeaf.
**Globali**: `sensor` stato sistema; `sensor` surplus filtrato (kW); `binary_sensor` boost attivo; `sensor` accensioni PdC oggi; `sensor` tempo minimo residuo.
**Configurazione** (`EntityCategory.CONFIG`): switch **Controllo attivo**; switch **Notifiche** (generale); switch per categoria: **Boost**, **Anomalie**, **Stato sistema**. Stato degli switch ripristinato al riavvio.

Usa `has_entity_name`, `translation_key`, `EntityCategory.DIAGNOSTIC` per le stime, unique_id stabili.

**Notifiche** (solo se lo switch generale e quello di categoria sono attivi):
- *Boost*: inizio e fine, con zone coinvolte.
- *Anomalie*: GUASTO/ERRORE dai Text 200; entità non disponibili; zona forzata con valvola aperta e PdC accesa che non si scalda entro `2 × tempo morto stimato` (se non c'è stima: 60 min); tempo minimo non rispettato; temperatura sotto Tmin; zona a Tmax. Stessa anomalia non ripetuta prima dell'intervallo configurato.
- *Stato sistema*: a ogni cambio di stato.

**Log**: logger standard `custom_components.multizone_heating`, livelli DEBUG (dettaglio di ogni ciclo e decisione), INFO (cambi di stato, forzature, boost), WARNING (anomalie), ERROR (errori). Configurabile dall'utente tramite `logger:` di HA.

## 8. Progetto e consegna

- Struttura:
  ```
  custom_components/multizone_heating/
    __init__.py  manifest.json  const.py  config_flow.py
    engine.py        # logica pura (sezione 4), nessun import di HA
    estimator.py     # logica pura (sezione 5)
    controller.py    # loop, lettura stati, attuazione, persistenza
    storage.py  notify.py
    sensor.py  binary_sensor.py  switch.py
    strings.json  icons.json  translations/en.json  translations/it.json
  tests/            # minimali
  docs/REQUIREMENTS.md  docs/PROGRESS.md
  .clinerules  hacs.json  README.md  README.it.md  LICENSE
  .github/workflows/validate.yml   # hassfest + HACS action
  ```
- `manifest.json` completo (version, documentation, issue_tracker, codeowners, iot_class `local_polling`/`calculated` come appropriato, config_flow true).
- **Test minimali** (pytest + `pytest-homeassistant-custom-component`): test unitari di `engine.py` (aggregazione, tempo minimo, boost con filtro e isteresi, Tmax) e di `estimator.py`; un test del config flow (con e senza mansarda). Nessun simulatore.
- README IT/EN: installazione HACS, configurazione, entità, checklist prerequisiti (sezione 2), test di messa in servizio (sezione 9, Fase 8).

## 9. Fasi

| Fase | Contenuto | Fine fase |
|---|---|---|
| 0 | Scheletro repo, `docs/REQUIREMENTS.md` (copia sez. 1–8), `docs/PROGRESS.md`, `.clinerules`, manifest, hacs.json, CI | repo valido per hassfest |
| 1 | Config flow, subentries zone e mansarda, options, traduzioni | integrazione si configura da UI |
| 2 | `engine.py`: modello dati e logica sez. 4 come funzione pura `decide(state, params, memory) -> decisions` + test | test verdi |
| 3 | `controller.py`: loop, lettura entità, attuazione, Controllo attivo, persistenza avvio PdC e controllo stato Attuatore valvole al riavvio | forzature funzionanti |
| 4 | Entità sez. 7 | entità visibili e aggiornate |
| 5 | Boost: surplus, filtro, sole, meteo opzionale | boost funzionante |
| 6 | `estimator.py` + storage 7 giorni + entità diagnostiche + test | stime visibili |
| 7 | Notifiche e log | notifiche per categoria |
| 8 | Revisione completa contro `docs/REQUIREMENTS.md`, README IT/EN, checklist di messa in servizio | pronto per il rilascio |

Checklist di messa in servizio da includere nel README (Fase 8):
1. Con Controllo disattivo, verificare nei log DEBUG le decisioni "avrei fatto".
2. Forzare una zona: uscita 1 Mini ON rinnovata ogni minuto, valvola e PdC si accendono via TA1.
3. Disattivare HA o l'integrazione: l'uscita si spegne entro 10 min.
4. Riavviare HA durante il tempo minimo: il timer riprende.
5. Simulare surplus (sensore di test) e verificare avvio/fine boost con i ritardi.

### Contenuto di `.clinerules` (da creare nella Fase 0)
```
- All'inizio di ogni task leggi docs/REQUIREMENTS.md e docs/PROGRESS.md.
- Lavora su una sola fase alla volta; a fine fase aggiorna docs/PROGRESS.md (fatto, decisioni prese, cosa resta, problemi aperti) e fermati.
- I requisiti non si modificano senza approvazione: in caso di dubbio chiedi.
- Verifica le API di Home Assistant sulla documentazione attuale prima di usarle.
- engine.py ed estimator.py non importano homeassistant.
- Async ovunque, nessun I/O bloccante, type hints, ruff pulito.
- Testi utente sempre in en e it.
- Niente raffrescamento.
```

# Multizone Heating — Requisiti

> Copia integrale delle sezioni 1–8 di `PROMPT_CLINE_Multizone_Heating.md` (Fase 0). Fonte di verità del progetto: non modificare senza approvazione. I chiarimenti approvati successivamente sono nella sezione 10.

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

---

## 10. Chiarimenti approvati

Decisioni prese con l'utente durante la Fase 0. Integrano le sezioni 1–8 senza modificarne il testo.

| # | Riferimento | Chiarimento |
|---|---|---|
| 10.1 | Sez. 3, 6 — `Tboost_z` | Default **24 °C** (valore assoluto, configurabile per zona). |
| 10.2 | Sez. 4.5, 6 — Energia/FV | Il sensore di scambio con la rete è **opzionale**: se non configurato, il boost fotovoltaico è disabilitato. |
| 10.3 | Sez. 2, 5, 6 — Mansarda | Previsti **3** termostati AirLeaf; il numero è **configurabile (1–3)** tramite selettore multiplo di entità `climate`. La mansarda è di fatto solo oggetto di stima. |
| 10.4 | Sez. 6, 7 — Notifiche | Supportare sia i servizi legacy `notify.<servizio>` (es. `notify.mobile_app_*`) sia le entità `notify` (`notify.send_message`); dettagli da verificare sulla documentazione in Fase 7. |
| 10.5 | Sez. 1, 8 — Distribuzione | `hacs.json` con versione minima `homeassistant: 2026.12.0` (ultima stabile al 2026-12-06). Le release GitHub devono includere `hacs.json` (Marketplace integrato da HA 2026.11). |
| 10.6 | Sez. 8 — CI | Controllo `brands` dell'azione HACS disattivato per ora (`ignore: brands`). |
| 10.7 | Sez. 8 — Repository | Git e GitHub sono gestiti esclusivamente dall'utente; l'agente prepara solo il messaggio di commit a fine fase. |
| 10.8 | Sez. 4.4, 6 — Tempo di chiusura valvole | Le valvole impiegano **più di 3 minuti** a chiudersi: la forzatura per il tempo minimo parte quando `R_z` torna falso (come scritto in 4.4), senza buchi. Una zona che chiama non riceve forzature per tempo minimo o aggregazione. La durata del ciclo è limitata a **10–120 s**, ben sotto il tempo di chiusura. (Fase 2) |
| 10.9 | Sez. 4.8 — Anomalie bloccanti | Portano lo stato a `ERRORE`: Attuatore valvole non disponibile, Text 200 con `GUASTO`/`ERRORE`, tutte le zone escluse. `ERRORE` è solo lo stato esposto: le altre zone continuano a essere gestite. Una zona con Text 200 in guasto non viene esclusa (solo anomalia). (Fase 2) |
| 10.10 | Sez. 4.2, 4.4 — Persistenza | Oltre all'istante di avvio della PdC si salvano le zone attive nell'accensione corrente (e lo stato dell'aggregazione), così il tempo minimo resta valido dopo un riavvio di HA. (Fase 2) |
| 10.11 | Sez. 4.5 — Nuvolosità della prossima ora | Si usa la nuvolosità **più alta** tra le previsioni orarie che coprono i prossimi 60 minuti (es. alle 10:05 il massimo tra le previsioni delle 10:00 e delle 11:00). Le previsioni si leggono al massimo ogni 15 minuti e mai di notte. (Fase 5) |
| 10.12 | Sez. 4.5 — Tramonto | Se `sun.sun` manca il controllo del tramonto è ignorato (`no_data`) e lo si logga. Con `sun.sun` sotto l'orizzonte il tempo al tramonto vale 0, quindi il controllo fallisce: con solo fotovoltaico non c'è boost di notte. (Fase 5) |
| 10.13 | Sez. 4.5, 7 — Boost disponibile | Nuovo `binary_sensor` diagnostico **"Boost disponibile"** (`EntityCategory.DIAGNOSTIC`, solo con sensore di rete), che si aggiunge alle entità globali della sez. 7. È acceso quando il surplus filtrato è ≥ soglia boost e, con PdC spenta, né il controllo tramonto né quello nuvole falliscono (stessa regola dell'avvio, senza il ritardo di avvio); resta acceso per tutto il boost attivo. Funziona anche con Controllo attivo spento. Attributi: motivo del blocco (`none`, `grid_unavailable`, `low_surplus`, `sunset`, `clouds`), esito dei due controlli, minuti mancanti alla fine del ritardo di avvio. Per calcolarlo i controlli tramonto e nuvole vengono valutati a ogni ciclo; continuano a bloccare l'avvio solo a PdC spenta. (Fase 5) |
| 10.14 | Sez. 5 — Passo della salita | Il passo per confermare la salita è sempre **0,1 °C** (risoluzione reale dei sensori): `target_temp_step` è il passo del setpoint, non del sensore, e la precisione non è esposta da HA. `target_temp_step` viene solo scritto nel log DEBUG. (Fase 6) |
| 10.15 | Sez. 5 — Riavvii | Le misure in corso non vengono salvate: una misura in corso durante un riavvio è persa. Se al primo ciclo la valvola è già aperta e la PdC già accesa, quell'accensione non viene misurata (t0 sarebbe sbagliato). Anche una misura in cui la temperatura, la valvola o la PdC diventano non disponibili viene scartata. (Fase 6) |
| 10.16 | Sez. 5 — Isteresi del termostato | I fronti di `R_z` da o verso "non disponibile" e quelli nello stesso ciclo di un cambio di setpoint sono ignorati. Si usa la temperatura non filtrata. (Fase 6) |
| 10.17 | Sez. 5 — Media degli ultimi 7 giorni | Media delle medie giornaliere di **oggi e dei 6 giorni precedenti** (data locale), saltando i giorni senza dati; senza dati il valore è `unknown`. Attributi: giorni con dati e numero di misure. (Fase 6) |
| 10.18 | Sez. 6, 7 — Mansarda riconfigurata | Le entità diagnostiche degli AirLeaf tolti dalla mansarda vengono eliminate dal registro, e i loro aggregati vengono dimenticati (lo stesso per le zone rimosse). (Fase 6) |
| 10.19 | Sez. 7 — Zona forzata che non si scalda | Rilevata dallo stimatore e scritta nel log (WARNING quando compare, INFO quando si risolve) dalla Fase 6; la notifica arriva in Fase 7. Si valuta solo durante una misura valida (dopo un t0 regolare, vedi 10.15) e si risolve quando la salita è confermata, la zona non è più forzata o la misura finisce. (Fase 6) |
| 10.20 | Sez. 7 — Ripetizione delle anomalie | Un'anomalia (tipo + zona) viene notificata quando compare, poi ricordata ogni intervallo di ripetizione finché resta attiva. Non viene mai notificata due volte nello stesso intervallo, anche se sparisce e ricompare. Con gli switch spenti non conta come inviata. Le anomalie dello stesso ciclo arrivano in un'unica notifica. (Fase 7) |
| 10.21 | Sez. 7 — Anomalia risolta | Nessuna notifica quando un'anomalia si risolve: solo INFO nel log. (Fase 7) |
| 10.22 | Sez. 7 — Stato sistema dopo un riavvio | L'ultimo stato notificato viene salvato: dopo un riavvio o una ricarica si notifica solo se lo stato è diverso da quello salvato; al primo avvio assoluto nessuna notifica. (Fase 7) |
| 10.23 | Sez. 7 — Stato `ERRORE` | Il passaggio a `ERRORE` genera due notifiche: il cambio di stato e l'anomalia che lo causa. (Fase 7) |
| 10.24 | Sez. 4.2, 4.6 — Attuatore valvole all'avvio | Dopo l'avvio (o una ricarica) dell'integrazione nessun comando viene inviato alle uscite finché l'Attuatore valvole non è stato letto almeno una volta: un WARNING nel log, e le uscite rimaste accese si spengono da sole con l'Auto OFF. Una volta letto, un'indisponibilità successiva usa l'ultimo stato noto come prima. (Fase 8) |
| 10.25 | Sez. 3, 7 — Sensore "Distanza dal setpoint" | Il sensore espone `T_z − SP_z`: **negativo sotto il setpoint, positivo sopra** (stessa convenzione delle soglie misurate). `D_z = SP_z − T_z` della sez. 3 resta invariata nel motore, dove serve per l'ordinamento delle zone. (Fase 9) |
| 10.26 | Sez. 7 — Temperatura attuale | Nuovo `sensor` per zona **"Temperatura attuale"** (`T_z` letta nel ciclo, °C), che si aggiunge alle entità per zona della sez. 7. (Fase 9) |
| 10.27 | Sez. 2, 6, 8 — Testi generici | Testi del config flow, log, README e commenti del codice **senza riferimenti a dispositivi o all'impianto** (TA1, modelli Shelly/Tuya/AirLeaf, Text 200, indirizzi IP). La checklist dei prerequisiti della sez. 2 resta nel README con gli stessi controlli, scritti in forma generica. Il campo Text 200 si chiama "Stato valvola (opzionale)" e la descrizione spiega che serve per le anomalie e lo stato `ERRORE`, non per le forzature. Restano invariati i termini "Attuatore valvole" e "Mansarda", le parole chiave `GUASTO`/`ERRORE` e gli identificatori interni (chiavi di traduzione `airleaf_*`, nomi delle classi). Le sezioni 1–8 di questo documento non cambiano. (Fase 9) |
| 10.28 | Sez. 7 — Nuove entità | Si aggiungono alle entità della sez. 7, come entità distinte e non come attributi: per zona `sensor` **"Setpoint"** (`SP_z` letto nel ciclo, °C) e `binary_sensor` **"Valvola aperta"** (`V_z`, finecorsa, classe *opening*); globale `binary_sensor` **"Pompa di calore accesa"** (Attuatore valvole letto nel ciclo, classe *running*). Diventano non disponibili quando l'entità sorgente non lo è. (Fase 11) |
| 10.29 | Sez. 7 — Dashboard | Azione `multizone_heating.generate_dashboard` (solo risposta, registrata in `async_setup`) che restituisce una dashboard completa da incollare nell'editor di configurazione grezza. Usa solo card standard (vista a sezioni, heading, tile, gauge, entities) e gli `entity_id` letti dal registro. Contiene: Sistema (stato, Controllo attivo con tocco per commutarlo, PdC accesa, tempo minimo residuo, accensioni di oggi); Fotovoltaico solo con il sensore di rete; una sezione per zona con la distanza dal setpoint come gauge da −3 a +3 °C colorato con le soglie di aggancio e rilascio configurate e le stime; Mansarda solo se configurata. Testi nella lingua di HA; entità disabilitate escluse. Nessuna card JavaScript e nessuna dashboard scritta direttamente dall'integrazione. (Fase 11) |
| 10.30 | Sez. 7 — `entity_id` | Gli `entity_id` sono sempre in inglese: `<dominio>.multizone_heating_<nome>` per le entità globali, `<dominio>.multizone_heating_zone_<zona>_<nome>` per le zone (`<zona>` = nome della zona in forma di id), `<dominio>.multizone_heating_attic_<termostato>_<nome>` per la mansarda (`<termostato>` = object id del climate). Le entità già registrate vengono rinominate una volta con la migrazione della voce da 1.1 a 1.2; se il nuovo id è occupato l'entità non viene rinominata (WARNING). Dopo la migrazione le rinomine dell'utente e quelle di una zona riconfigurata restano, come di consueto in HA. Gli unique_id non cambiano. (Fase 11) |
| 10.31 | Sez. 8 — Struttura | Si aggiungono alla struttura della sez. 8: `entity.py` (base delle entità, già presente dalla Fase 4), `dashboard.py` (generatore e registrazione dell'azione), `services.yaml`, `brand/icon.png` e `brand/icon@2x.png` (icona del componente, letta da HA per le integrazioni custom) e `scripts/make_brand_icon.py` (strumento di sviluppo che disegna l'icona). Versione 0.1.2. (Fase 11) |
| 10.32 | Sez. 4.5 — Surplus mai negativo | `surplus_raw = max(0, −scambio_rete + (P_pdc se PdC_on altrimenti 0))`: con prelievo dalla rete il surplus vale 0, non un valore negativo. Si satura **prima** del filtro, quindi anche il surplus filtrato non scende mai sotto 0 e dopo un calo risale prima. Un valore filtrato negativo salvato da una versione precedente riparte da 0. (Fase 12A) |
| 10.33 | Sez. 7 — Setpoint applicato | Nuovo `sensor` per zona **"Setpoint applicato"** (°C), che si aggiunge alle entità per zona della sez. 7: `Tboost_z` se la zona ha la ragione BOOST e `Tboost_z` è sopra `SP_z` (o `SP_z` non è noto), altrimenti `SP_z`. Attributo `source` = `thermostat` / `boost` (tradotto en/it). Aggregazione e tempo minimo restano `thermostat` (la ragione è già nel sensore "Ragione forzatura"). Calcolato anche con Controllo attivo spento. Nella dashboard (10.29) è una tile accanto alla temperatura, con il valore e la sorgente (`state_content`). (Fase 12B) |
| 10.34 | Sez. 5, 7 — Diagnostica dello stimatore | Ogni stima (zone e mansarda) ha gli attributi `last_value` (ultimo valore registrato) e `last_measured` (quando), che cambiano a ogni misura anche se la media dei 7 giorni resta uguale. Nuovo `sensor` diagnostico **"Stato stimatore"** per zona e per termostato della mansarda (si aggiunge alle entità della sez. 7), ENUM: `idle` (non scalda), `waiting_rise` (accensione in misura, salita non confermata), `measuring_slope` (tempo morto registrato, pendenza in misura), `not_measured` (scalda ma l'accensione non è misurata: saltata o scartata, riparte dopo la chiusura della valvola). Attributi: `run_start` e l'esito dell'ultima accensione `last_outcome` (`recorded`, `slope_too_short`, `run_ended_no_rise`, `discarded_temperature`, `discarded_inputs`, `run_skipped`, tradotti en/it), `last_outcome_time`, `last_run_minutes` (da t0 all'esito). Al posto di un dettaglio in testo libero (solo in inglese) lo scarto è diviso in due esiti. Ultimi valori ed esiti sono salvati nella sezione `estimator` dello `Store` (chiavi `last` e `outcome` del soggetto, ignorate dalle versioni precedenti) e non scadono dopo 7 giorni; si dimenticano con la zona o il termostato. Le soglie (fronti di `R_z`) non producono esiti. Nella dashboard (10.29) lo stato e l'ultimo esito sono righe della card delle stime. (Fase 12C) |
| 10.35 | Sez. 5, 7 — Zona forzata che non si scalda | Il limite è **fisso a 60 minuti** da t0 e non usa più il tempo morto stimato: sostituisce il "`2 × tempo morto stimato`" della sez. 7 e la clausola della sez. 5 per cui le stime influenzano quella soglia. Le stime restano solo diagnostica. Il resto di 10.19 non cambia (si valuta durante una misura valida, si risolve con la salita confermata, la fine della forzatura o la fine della misura). (Fase 13) |
| 10.36 | Sez. 5 — Passo della salita | La salita è confermata quando la temperatura filtrata resta `≥ T0 + 0,2 °C` per 3 cicli consecutivi (sostituisce gli 0,1 °C di 10.14): un solo passo di 0,1 °C del sensore non basta. Vale anche per la risoluzione dell'anomalia di 10.35. Il resto di 10.14 non cambia. (Fase 13) |
| 10.37 | Sez. 7 — Tempo di funzionamento PdC | Nuovo `sensor` globale **"Tempo di funzionamento PdC"** (en: "Heat pump running time"; `sensor.multizone_heating_heat_pump_running_time`, `duration`, min), che si aggiunge alle entità globali della sez. 7: minuti dall'istante di avvio della 4.2 (persistito, quindi valido anche dopo un riavvio), **0** con la PdC spenta, `unknown` se la PdC è accesa e l'avvio non è noto. Nella dashboard (10.29) è una riga della sezione Sistema. Versione 0.1.4. (Fase 13) |
| 10.38 | Sez. 6 — Destinatari doppi | La pagina Notifiche (configurazione iniziale e opzioni) rifiuta il salvataggio con l'errore `duplicate_notify_target` se lo stesso nome (es. `notify.telefono`) è selezionato sia tra le azioni di notifica legacy sia tra le entità `notify`: ogni messaggio arriverebbe due volte. Si confrontano solo i nomi identici; destinatari con nomi diversi che arrivano allo stesso dispositivo (gruppi, `notify.notify`, servizio e entità con nomi diversi) non vengono riconosciuti. L'invio non cambia e una configurazione già salvata con il doppione resta valida finché non viene modificata. (Fase 14) |
| 10.39 | Sez. 7 — Dashboard con card stack | Sostituisce la struttura della dashboard di 10.29 (contenuti di 10.29, 10.33, 10.34 e 10.37 invariati). Ogni sezione (Sistema, Fotovoltaico, zone, Mansarda) è **un'unica card stack con il titolo** della sezione, al posto dell'heading. Zona: tile "Temperatura attuale" e "Setpoint applicato" affiancate, gauge della distanza, card entities (setpoint, richiesta, forzata, ragione, valvola) e pulsante **"Stimatore"** (en: "Estimator"). Sistema: stato, poi Controllo attivo e PdC accesa affiancati, poi le righe; Fotovoltaico: surplus e boost attivo affiancati, poi le righe; Mansarda: solo il pulsante Stimatore. Il pulsante apre una **subview** (`estimator-<nome>`, `subview: true`, `back_path` alla vista principale) con la card delle stime (media 7 giorni, stato stimatore, ultimo esito); senza stime abilitate niente pulsante né subview. Nuovi parametri facoltativi dell'azione: **`layout`** `vertical` (predefinito: card una sotto l'altra) o `horizontal` (card esterna orizzontale, la sezione occupa tutte le colonne con `column_span`); **`style`** `native` (predefinito: `vertical-stack` / `horizontal-stack`) o `stack_in_card` (ogni stack, righe interne comprese, diventa `custom:vertical-stack-in-card`, con `horizontal: true` per le righe); **`dashboard_url`**, URL della dashboard usato da `navigation_path` e `back_path` (lettere minuscole, cifre, `_` e almeno un `-`; altrimenti errore tradotto `invalid_dashboard_url`), predefinito `dashboard-` + titolo tradotto (`dashboard-heating` / `dashboard-riscaldamento`). Modifica 10.29: con lo stile `stack_in_card` la dashboard usa una card JavaScript di terze parti, che l'utente installa; lo stile predefinito resta solo con card standard. Versione 0.1.5. (Fase 15) |

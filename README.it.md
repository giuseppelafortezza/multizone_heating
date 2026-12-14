# Multizone Heating

[English](README.md)

Integrazione custom per Home Assistant che fa da **supervisore** a un impianto
di riscaldamento multizona a pompa di calore. **Solo riscaldamento**: non c'è
alcuna logica di raffrescamento.

L'integrazione non sostituisce i termostati né la gestione esistente di valvole
e pompa di calore. Legge le zone e, quando conviene, **forza** alcune zone
tramite un'uscita dedicata collegata in parallelo al loro termostato. Gli
obiettivi sono meno accensioni della pompa di calore (aggregazione e tempo
minimo) e più autoconsumo fotovoltaico (boost FV). Non comanda mai
l'**Attuatore valvole** (lo switch che accende la pompa di calore).

## Indice

- [Come funziona](#come-funziona)
- [Requisiti](#requisiti)
- [Installazione](#installazione)
- [Checklist dei prerequisiti dell'impianto](#checklist-dei-prerequisiti-dellimpianto)
- [Configurazione](#configurazione)
- [Entità](#entità)
- [Dashboard](#dashboard)
- [Notifiche](#notifiche)
- [Log](#log)
- [Test di messa in servizio](#test-di-messa-in-servizio)
- [Limiti noti](#limiti-noti)
- [Sviluppo](#sviluppo)
- [Release](#release)
- [Licenza](#licenza)

## Come funziona

Un ciclo di controllo gira ogni 60 s (configurabile, 10–120 s) e, nell'ordine:

1. **Legge e valida** tutte le entità. Una zona con termostato, sensore di
   richiesta o uscita di forzatura non disponibili viene **esclusa**: non viene
   mai forzata e si genera un'anomalia. Generano un'anomalia anche uno stato
   valvola che contiene `GUASTO` o `ERRORE` e una temperatura sotto la minima
   della zona. La temperatura bassa viene solo notificata: non c'è
   antigelo.
2. **Traccia l'accensione della pompa di calore.** Lo stato della PdC si legge
   dall'Attuatore valvole. L'istante di avvio viene salvato, quindi il tempo
   minimo sopravvive a un riavvio di Home Assistant. Vengono contate anche le
   accensioni del giorno.
3. **Tempo minimo** (default 60 min). Ogni zona attiva durante l'accensione
   corrente resta forzata finché il tempo minimo non è trascorso, anche se è
   soddisfatta. Una zona in chiamata viene forzata solo quando il suo
   termostato smette di chiamare.
4. **Aggregazione.** Quando una zona in chiamata si avvicina al setpoint
   (setpoint − 0,2 °C), vengono forzate anche tutte le altre zone sotto il
   proprio setpoint, così si scaldano nella stessa accensione. Una zona
   aggregata viene rilasciata a setpoint + 0,3 °C, ma solo dopo il tempo
   minimo.
5. **Boost fotovoltaico** (solo con un sensore di scambio con la rete). Il
   surplus si calcola come `−scambio rete + potenza PdC` (la potenza conta
   solo con la PdC accesa), non scende mai sotto 0 (il prelievo dalla rete
   vale surplus nullo) e viene filtrato (τ = 10 min). Il boost parte dopo
   che il surplus filtrato è rimasto ≥ 1,5 kW per 5 min. Finisce dopo che è
   rimasto sotto 1,2 kW per 10 min. A PdC spenta servono inoltre un tramonto
   lontano almeno quanto il tempo minimo e, se configurata, una nuvolosità
   prevista ≤ 70 %. Durante il boost viene forzata ogni zona sotto la propria
   temperatura di boost.
6. **Attuazione.** Le zone forzate ricevono `switch.turn_on` sull'uscita di
   forzatura **a ogni ciclo**, che rinnova il timer Auto OFF dell'uscita. Le
   zone non più forzate ricevono `switch.turn_off`. Una zona non viene mai
   forzata alla temperatura massima o sopra.
7. **Stimatore** (solo diagnostica). Per ogni zona e ogni termostato della
   mansarda misura tempo morto e velocità di riscaldamento, e per ogni zona le
   soglie reali di intervento del termostato. La temperatura è considerata in
   salita quando il valore filtrato resta almeno 0,2 °C sopra quello iniziale
   per 3 cicli, così un singolo passo di 0,1 °C del sensore non viene scambiato
   per una salita. I valori esposti sono medie
   degli ultimi 7 giorni; ogni stima mostra anche l'ultimo valore misurato e
   quando è stato misurato, e il sensore **Stato stimatore** mostra la misura
   in corso e come è finita l'ultima.

Con **Controllo attivo** spento l'integrazione continua a leggere, calcolare,
stimare, scrivere i log e notificare, ma **non invia alcun comando**: il log
DEBUG mostra cosa avrebbe fatto.

La **mansarda** (una zona con termostati propri) è facoltativa. La sua
richiesta conta per l'accensione della PdC, il tempo minimo e lo stato del
sistema. Non può essere forzata, quindi non riceve forzature, aggregazione o
boost. La sua logica specifica sarà definita in seguito.

## Requisiti

- Home Assistant **2026.12.0** o successivo.
- Temperature in **°C**. Con un altro sistema di unità l'integrazione scrive un
  avviso nel log e non converte nulla.
- Per ogni zona: un termostato `climate`, un `binary_sensor` acceso quando il
  termostato chiama (richiesta naturale), uno `switch` libero collegato in
  parallelo al termostato (uscita di forzatura) e il finecorsa della valvola
  (`binary_sensor`). Un'entità con lo stato valvola (`text` o `sensor`) è
  facoltativa.
- L'Attuatore valvole: uno `switch` acceso mentre la pompa di calore è in
  funzione.
- Facoltativi: un sensore di potenza dello scambio con la rete (W o kW),
  un'entità `weather` con previsioni orarie, `sun.sun`, azioni o entità di
  notifica.

## Installazione

1. In HACS (il Marketplace) aggiungi
   `https://github.com/giuseppelafortezza/multizone_heating` come
   **repository custom** di tipo **Integrazione**.
2. Installa **Multizone Heating** e riavvia Home Assistant.
3. Vai in **Impostazioni → Dispositivi e servizi → Aggiungi integrazione** e
   cerca **Multizone Heating**. Si può configurare una sola istanza.

## Checklist dei prerequisiti dell'impianto

Da verificare prima di accendere **Controllo attivo**:

- [ ] La richiesta del termostato di ogni zona viene letta in modo
      indipendente dalla sua uscita di forzatura (per esempio un ingresso in
      modalità **detached**), così forzare una zona non cambia la sua richiesta
      naturale.
- [ ] **Auto OFF = 600 s** su ogni uscita di forzatura. Ogni `turn_on` da Home
      Assistant fa ripartire il timer, quindi se Home Assistant si ferma ogni
      forzatura cade entro 10 minuti.
- [ ] La gestione di valvole e pompa di calore considera come richiesta di
      zona **richiesta del termostato OR uscita di forzatura**. La modifica è
      fuori dallo scopo di questo progetto.
- [ ] Tutte le entità necessarie sono abilitate in Home Assistant: sensori di
      richiesta dei termostati, uscite di forzatura, finecorsa, stato valvola
      (se usato).

## Configurazione

La prima installazione ha tre pagine: Generale, Energia/FV, Notifiche. Tutte
le impostazioni si possono cambiare in seguito senza reinstallare:

- **Configura** apre un menu con Generale, Energia/FV e Notifiche.
- Zone e mansarda si aggiungono dalla pagina dell'integrazione (**Aggiungi
  zona**, **Aggiungi mansarda**) e si modificano con **Riconfigura**.

Ogni modifica ricarica l'integrazione.

### Generale

| Campo | Default | Note |
|---|---|---|
| Attuatore valvole | — | Switch che indica se la pompa di calore è accesa. Solo letto, mai comandato. |
| Durata del ciclo | 60 s | 10–120 s: deve restare ben sotto il tempo di chiusura delle valvole (> 3 min). |
| Tempo minimo di funzionamento | 60 min | |
| Soglia di aggancio aggregazione | 0,2 °C | |
| Soglia di rilascio aggregazione | 0,3 °C | |

### Energia / FV

| Campo | Default | Note |
|---|---|---|
| Sensore di scambio con la rete | — | Facoltativo. Positivo = prelievo, negativo = immissione, W o kW. Senza di esso il boost FV è disattivato. |
| Inverti segno | no | Da attivare se il sensore è positivo in immissione. |
| Potenza pompa di calore | 1,35 kW | Potenza elettrica nominale. |
| Soglia boost | 1,5 kW | |
| Isteresi boost | 0,3 kW | Deve essere minore della soglia. |
| Costante di tempo del filtro | 10 min | |
| Ritardo avvio boost | 5 min | |
| Ritardo fine boost | 10 min | |
| Meteo | — | Facoltativo, solo entità con previsioni orarie. Letto al massimo ogni 15 min e mai di notte. |
| Soglia nuvolosità | 70 % | Si usa la previsione più alta tra quelle che coprono la prossima ora. |
| Usa il tramonto | sì | Richiede `sun.sun`. Se manca, il controllo viene saltato. |

### Zona (una per zona)

| Campo | Default | Note |
|---|---|---|
| Nome | — | Per esempio Living. |
| Termostato | — | `climate` (temperatura attuale e setpoint). |
| Richiesta termostato | — | Binary sensor acceso quando il termostato chiama (richiesta naturale). |
| Uscita di forzatura | — | Switch in parallelo al termostato. Appartiene all'integrazione: non usarla altrove. |
| Finecorsa valvola | — | Binary sensor acceso quando la valvola della zona è aperta. |
| Stato valvola (opzionale) | — | Entità testo. Se contiene `GUASTO` o `ERRORE`: anomalia e stato del sistema `Errore`. Non influisce sulle forzature. |
| Delta di rientro boost | 0,5 °C | |
| Temperatura minima | 15 °C | Sotto questo valore: anomalia (solo notifica). |
| Temperatura massima | 30 °C | Limite di sicurezza: la zona non viene mai forzata a questa temperatura o sopra. |
| Temperatura di boost | 24 °C | Deve valere minima < boost < massima. |

### Mansarda (facoltativa, al massimo una)

| Campo | Note |
|---|---|
| Nome | Per esempio Mansarda. |
| Termostati | Da 1 a 3 entità `climate`, usate solo per le stime. |
| Finecorsa richiesta | Binary sensor acceso quando la mansarda chiede calore (per esempio il finecorsa della sua valvola). |

### Notifiche

| Campo | Default | Note |
|---|---|---|
| Azioni di notifica | — | Azioni legacy, per esempio `notify.mobile_app_telefono`. |
| Entità di notifica | — | Entità `notify`, usate con `notify.send_message`. |
| Intervallo di ripetizione | 30 min | Tempo minimo prima di notificare di nuovo la stessa anomalia. |

Non scegliere lo stesso destinatario in tutte e due le liste (per esempio
`notify.telefono` come azione e come entità): ogni notifica arriverebbe due
volte, quindi la pagina non salva. Scegline uno solo: l'entità `notify` è il
metodo più recente, ma mostra il titolo solo se l'entità lo supporta; l'azione
legacy lo mostra sempre. Destinatari con nomi diversi che arrivano allo stesso
dispositivo (un gruppo, `notify.notify`) non vengono riconosciuti.

## Entità

I nomi delle entità seguono la lingua di Home Assistant (italiano o inglese).
Gli `entity_id` sono **sempre in inglese** e seguono un solo schema:

- globali: `<dominio>.multizone_heating_<nome>`;
- zona: `<dominio>.multizone_heating_zone_<zona>_<nome>`, dove `<zona>` è il
  nome della zona in forma di id ("Camera da letto" → `camera_da_letto`);
- mansarda: `<dominio>.multizone_heating_attic_<termostato>_<nome>`, dove
  `<termostato>` è l'object id dell'entità climate.

Se rinomini un'entità, o una zona con **Riconfigura**, gli `entity_id`
restano quelli di prima, come fa di solito Home Assistant.

### Globali (dispositivo "Multizone Heating")

| Entità | `entity_id` | Note |
|---|---|---|
| Stato sistema | `sensor.multizone_heating_system_state` | `Errore`, `Boost`, `Tempo minimo`, `Aggregazione`, `Richiesta`, `Spento`, in quest'ordine di priorità. Attributi: controllo attivo, zone forzate con le ragioni, tempo minimo residuo. |
| Pompa di calore accesa | `binary_sensor.multizone_heating_heat_pump_on` | L'Attuatore valvole letto nell'ultimo ciclo; non disponibile quando non lo è l'Attuatore. |
| Surplus filtrato | `sensor.multizone_heating_filtered_surplus` | kW. Solo con il sensore di rete. |
| Accensioni PdC oggi | `sensor.multizone_heating_heat_pump_starts_today` | |
| Tempo minimo residuo | `sensor.multizone_heating_minimum_run_time_remaining` | min. |
| Tempo di funzionamento PdC | `sensor.multizone_heating_heat_pump_running_time` | min dall'accensione della pompa di calore, 0 quando è spenta. Stesso avvio del tempo minimo, mantenuto dopo un riavvio. |
| Boost attivo | `binary_sensor.multizone_heating_boost_active` | Solo con il sensore di rete. Attributi: zone, surplus grezzo, controlli tramonto e nuvole. |
| Boost disponibile | `binary_sensor.multizone_heating_boost_available` | Diagnostica, solo con il sensore di rete. Attributi: bloccato da, controlli, attesa residua all'avvio. |
| Controllo attivo | `switch.multizone_heating_control_active` | Configurazione. **Spento alla prima installazione.** |
| Notifiche | `switch.multizone_heating_notifications` | Configurazione. Interruttore generale. |
| Notifiche boost | `switch.multizone_heating_boost_notifications` | Configurazione. |
| Notifiche anomalie | `switch.multizone_heating_anomaly_notifications` | Configurazione. |
| Notifiche stato sistema | `switch.multizone_heating_system_state_notifications` | Configurazione. |

Gli switch mantengono lo stato dopo un riavvio. Gli switch delle notifiche
sono accesi alla prima installazione.

### Per zona (un dispositivo per zona)

Gli `entity_id` iniziano con `multizone_heating_zone_<zona>_`, per esempio
`sensor.multizone_heating_zone_camera_da_letto_forcing_reason`.

| Entità | `entity_id` (parte finale) | Note |
|---|---|---|
| Richiesta naturale | `binary_sensor…_natural_demand` | Il sensore di richiesta del termostato. |
| Forzata | `binary_sensor…_forced` | |
| Valvola aperta | `binary_sensor…_valve_open` | Il finecorsa della valvola letto nell'ultimo ciclo; non disponibile quando non lo è il finecorsa. |
| Ragione forzatura | `sensor…_forcing_reason` | `Nessuna`, `Aggregazione`, `Tempo minimo`, `Boost` o le loro combinazioni. |
| Temperatura attuale | `sensor…_current_temperature` | °C. La temperatura del termostato letta nell'ultimo ciclo. |
| Setpoint | `sensor…_setpoint` | °C. Il setpoint del termostato letto nell'ultimo ciclo. |
| Setpoint applicato | `sensor…_applied_setpoint` | °C. La temperatura verso cui si scalda la zona: la temperatura di boost quando la zona è in boost (se è sopra il setpoint del termostato), altrimenti il setpoint del termostato. Attributo `source` (Sorgente): `thermostat` (Termostato) o `boost`. Calcolato anche con Controllo attivo spento (quello che verrebbe applicato). |
| Distanza dal setpoint | `sensor…_distance_from_setpoint` | °C. Temperatura − setpoint: negativa sotto il setpoint, positiva sopra. |
| Tempo morto | `sensor…_dead_time` | min, diagnostica. Media degli ultimi 7 giorni. |
| Velocità di riscaldamento | `sensor…_heating_rate` | °C/h, diagnostica. Media degli ultimi 7 giorni. |
| Soglia di accensione misurata | `sensor…_measured_on_threshold` | °C, diagnostica. Temperatura − setpoint quando il termostato inizia a chiamare. |
| Soglia di spegnimento misurata | `sensor…_measured_off_threshold` | °C, diagnostica. Temperatura − setpoint quando smette di chiamare. |
| Stato stimatore | `sensor…_estimator_state` | Diagnostica. `Inattivo`, `In attesa della salita`, `Misura della velocità di riscaldamento` o `Accensione non misurata` (vedi sotto). |

### Mansarda (solo se configurata)

Per ogni termostato della mansarda: **Tempo morto {termostato}**,
**Velocità di riscaldamento {termostato}** e **Stato stimatore
{termostato}** (diagnostica), per esempio
`sensor.multizone_heating_attic_airleaf_1_dead_time`.

### Stime e stato dello stimatore

Le stime valgono `sconosciuto` fino alla prima misura valida. Gli attributi
indicano i giorni con dati, il numero di misure e l'**ultimo valore**
(`last_value`) con il suo orario (`last_measured`): l'orario cambia a ogni
nuova misura anche quando la media dei 7 giorni resta uguale (le soglie del
termostato sono spesso sempre le stesse, per esempio −0,5 / +0,5).

**Stato stimatore** spiega perché tempo morto e velocità di riscaldamento
possono restare `sconosciuto`:

| Stato | Significato |
|---|---|
| Inattivo | Valvola chiusa o pompa di calore spenta. |
| In attesa della salita | Valvola aperta con la pompa di calore accesa: si aspetta che la temperatura salga (tempo morto). |
| Misura della velocità di riscaldamento | Tempo morto registrato; la velocità viene registrata alla chiusura della valvola o allo spegnimento della pompa di calore. |
| Accensione non misurata | Sta scaldando, ma questa accensione non viene misurata (già in corso all'avvio, oppure scartata): la prossima parte dopo la chiusura della valvola. |

Attributi: `run_start` (inizio dell'accensione misurata) e l'esito
dell'ultima accensione: `last_outcome`, `last_outcome_time`,
`last_run_minutes`. L'esito è uno tra: *Registrata* (tempo morto e
velocità), *Troppo breve per la velocità* (meno di 15 minuti di salita: solo
tempo morto), *Finita senza salita*, *Scartata: temperatura non disponibile*,
*Scartata: valvola o pompa di calore non disponibile*, *Saltata: già in corso
all'avvio*. Ultimi valori e ultimo esito restano dopo un riavvio.

### Aggiornamento dalla 0.1.1 o precedenti

La versione 0.1.2 rinomina **una volta sola** le entità esistenti secondo lo
schema qui sopra (per esempio `sensor.camera_da_letto_forcing_reason` →
`sensor.multizone_heating_zone_camera_da_letto_forcing_reason`). Storico e
statistiche seguono i nuovi id. **Aggiorna le dashboard, le automazioni e gli
script che usano i vecchi id.** Se un nuovo id è già usato da un'altra
entità, quell'entità non viene rinominata e nel log compare un WARNING.

## Dashboard

L'azione **Multizone Heating: Genera dashboard**
(`multizone_heating.generate_dashboard`) restituisce una dashboard pronta,
costruita dalla tua configurazione e con gli `entity_id` reali:

1. **Impostazioni → Dashboard → Aggiungi dashboard → Nuova dashboard da
   zero**. Imposta l'**URL** a `dashboard-riscaldamento` (con Home Assistant
   in inglese: `dashboard-heating`), oppure annota l'URL che scegli.
2. **Strumenti per sviluppatori → Azioni**, scegli *Multizone Heating: Genera
   dashboard*, imposta le opzioni (tutte facoltative) ed **Esegui azione**:

   | Opzione | Valori | Predefinito |
   |---|---|---|
   | Disposizione (`layout`) | `vertical`: le card di ogni sezione una sotto l'altra; `horizontal`: le card affiancate, ogni sezione occupa tutta la larghezza | `vertical` |
   | Stile (`style`) | `native`: card standard `vertical-stack` / `horizontal-stack`; `stack_in_card`: ogni sezione in un'unica card senza bordi interni | `native` |
   | URL della dashboard (`dashboard_url`) | URL del passo 1, usato dai pulsanti **Stimatore** (lettere minuscole, cifre, `_` e almeno un `-`) | `dashboard-` + titolo della dashboard |

3. Copia tutta la risposta, apri la dashboard, **⋮ → Modifica dashboard → ⋮ →
   Editor di configurazione grezza**, incolla e salva.

Esempio in modalità YAML:

```yaml
action: multizone_heating.generate_dashboard
data:
  layout: horizontal
  style: stack_in_card
  dashboard_url: dashboard-riscaldamento
```

Lo stile **Stack in card** richiede la card personalizzata
[vertical-stack-in-card](https://github.com/ofekashery/vertical-stack-in-card)
(HACS → Frontend). Senza, la dashboard mostra "Custom element doesn't
exist". Lo stile nativo non richiede nulla.

Ogni sezione è un'unica card stack con il titolo della sezione:

- **Sistema**: stato; Controllo attivo (tocca per attivarlo o disattivarlo)
  e pompa di calore accesa affiancati; tempo di funzionamento PdC, tempo
  minimo residuo, accensioni di oggi;
- **Fotovoltaico** (solo con il sensore di rete): surplus filtrato e boost
  attivo affiancati; boost disponibile, bloccato da, attesa residua
  all'avvio, zone in boost;
- **una sezione per zona**: temperatura attuale e setpoint applicato con la
  sorgente (termostato o boost) affiancati; distanza dal setpoint come gauge
  da −3 a +3 °C (blu sotto, verde tra le soglie di aggancio e di rilascio che
  hai configurato, rosso sopra); setpoint, richiesta naturale, forzata,
  ragione forzatura, valvola aperta; il pulsante **Stimatore**;
- **Mansarda** (solo se configurata): il pulsante **Stimatore**.

Il pulsante **Stimatore** apre una subview (nascosta dalla barra in alto, con
la freccia indietro) con le stime dei 7 giorni, lo stato dello stimatore e
l'esito dell'ultima accensione della zona, o dei termostati della mansarda.
Se il pulsante apre una pagina vuota, l'URL della dashboard non corrisponde
a `dashboard_url`: rilancia l'azione con l'URL giusto.

I titoli sono nella lingua di Home Assistant; le entità disabilitate non
compaiono (una zona con tutte le stime disabilitate non ha il pulsante
Stimatore). Rilancia l'azione dopo aver aggiunto o tolto una zona.

## Notifiche

Una notifica parte solo se sono accesi sia lo switch **Notifiche** sia quello
della sua categoria. Le notifiche partono anche con Controllo attivo spento.

- **Boost**: una all'inizio e una alla fine, con il surplus filtrato e le
  zone coinvolte.
- **Anomalie**: guasto dallo stato valvola, entità non disponibili (zona,
  Attuatore valvole, finecorsa della mansarda, sensore di rete, tutte le
  zone), temperatura sotto la minima, zona alla temperatura massima, PdC
  spenta prima del tempo minimo (con la causa), zona forzata che non si
  scalda.

  Una zona "non si scalda" quando è forzata, la sua valvola è aperta, la PdC è
  accesa e la temperatura non è salita (+0,2 °C) entro 60 minuti fissi
  dall'apertura della valvola. Il limite non dipende dalle stime.

  Le anomalie dello stesso ciclo arrivano in un unico messaggio. Un'anomalia
  viene notificata quando compare, poi ripetuta ogni intervallo di ripetizione
  finché resta attiva. Non viene mai inviata due volte nello stesso
  intervallo. Un'anomalia risolta viene solo scritta nel log.
- **Stato sistema**: a ogni cambio. Dopo un riavvio o una ricarica la notifica
  parte solo se lo stato è diverso dall'ultimo notificato.

I testi seguono la lingua di Home Assistant (italiano o inglese).

## Log

Il logger è `custom_components.multizone_heating`:

- **DEBUG**: ogni ciclo, una riga per zona, comandi, decisioni "avrei fatto",
  dettagli del boost, notifiche inviate o saltate.
- **INFO**: cambi di stato, zone forzate, accensione e spegnimento della PdC,
  inizio e fine del boost, stime registrate, anomalie risolte.
- **WARNING**: anomalie, quando compaiono.
- **ERROR**: comandi o notifiche non riusciti.

Per vedere i dettagli aggiungi a `configuration.yaml` e riavvia:

```yaml
logger:
  default: warning
  logs:
    custom_components.multizone_heating: debug
```

## Test di messa in servizio

Esegui i passi nell'ordine, dopo la [checklist dei
prerequisiti](#checklist-dei-prerequisiti-dellimpianto) e con il log DEBUG
attivo.

1. **Prova a vuoto.** Lascia **Controllo attivo** spento per almeno un giorno.
   Nel log controlla le righe `Control inactive, would have done: …` e le
   righe per zona (`T`, `SP`, `R`, `D`, forzata, ragioni). Devono
   corrispondere a quello che ti aspetti dalle regole descritte sopra.
2. **Forzatura.** Accendi **Controllo attivo**. Alza il setpoint di una zona
   finché il termostato chiama e la PdC si accende, poi abbassalo finché il
   termostato smette di chiamare. La zona deve diventare **Forzata** con
   ragione `Tempo minimo`. La sua uscita di forzatura deve essere accesa e
   rinnovata a ogni ciclo (un `turn_on` per ciclo nel log). Valvola e PdC
   devono restare accese tramite la gestione esistente delle valvole.
3. **Ricaduta.** Con una zona forzata, ferma Home Assistant o disattiva
   l'integrazione. L'uscita di forzatura deve spegnersi da sola entro 10 minuti
   (Auto OFF).
4. **Riavvio durante il tempo minimo.** Riavvia Home Assistant mentre **Tempo
   minimo residuo** è sopra zero. Dopo il riavvio il log riporta `Run state
   restored: heat pump on since …` e il tempo residuo riprende da dove era
   invece di ripartire.
5. **Boost FV.** Simula il surplus con un sensore di prova, per esempio:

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

   Scegli **Test grid exchange** come sensore di scambio con la rete e porta
   il valore a −3000 W (immissione).
   - **Surplus filtrato** deve salire e **Boost disponibile** deve accendersi.
     Il suo attributo **Attesa residua all'avvio** conta alla rovescia da
     5 minuti.
   - **Boost attivo** deve accendersi dopo il ritardo di avvio, e le zone
     sotto la propria temperatura di boost devono essere forzate.
   - Poi porta il valore a +500 W (prelievo). Il boost deve finire solo dopo
     che il surplus filtrato è rimasto sotto la soglia meno l'isteresi per
     tutto il ritardo di fine.

   A PdC spenta il boost non parte se il tramonto è più vicino del tempo
   minimo o, con un'entità meteo, se la previsione è troppo nuvolosa. Il log
   indica quale controllo lo ha rimandato. Alla fine scegli di nuovo il
   sensore di rete reale.
6. **Frequenza di aggiornamento dei sensori.** Nella cronologia controlla ogni
   quanto cambiano il sensore di rete e la `current_temperature` dei
   termostati. Se si aggiornano molto meno spesso del ciclo (per esempio ogni
   5 minuti), il filtro del surplus conta più volte lo stesso valore e il
   tempo morto può risultare più lungo di qualche minuto (vedi [Limiti
   noti](#limiti-noti)).
7. **Notifica di prova.** Con gli switch delle notifiche accesi, porta la
   temperatura minima di una zona sopra la sua temperatura attuale, restando
   sotto la temperatura di boost. Una notifica "temperatura sotto la minima"
   deve arrivare a tutti i destinatari configurati, nella lingua di Home
   Assistant. Poi riporta la temperatura minima al valore di prima.

## Limiti noti

- **Niente antigelo e niente raffrescamento.** Una temperatura bassa viene
  solo notificata.
- **Attuatore valvole non disponibile all'avvio.** Nessun comando viene
  inviato alle uscite finché l'Attuatore valvole non è stato letto almeno una
  volta. Le uscite rimaste accese si spengono entro 10 minuti grazie all'Auto
  OFF.
- **Sensori che si aggiornano di rado.** Il filtro del surplus e lo stimatore
  usano l'ultimo valore letto a ogni ciclo. Un sensore che si aggiorna ogni
  pochi minuti fa contare al filtro lo stesso valore più volte e può allungare
  di qualche minuto il tempo morto.
- **Riavvio durante un riscaldamento.** Le misure in corso non vengono
  salvate. Se Home Assistant si riavvia mentre una zona si sta scaldando,
  quell'accensione non viene misurata, quindi l'anomalia "zona forzata che non
  si scalda" non può scattare fino all'accensione successiva.
- **Notifica persa durante una ricarica.** Se l'integrazione si ricarica
  (qualsiasi modifica della configurazione) o Home Assistant si ferma proprio
  mentre una notifica sta partendo, quella notifica va persa. Torna con il
  promemoria successivo se l'anomalia è ancora attiva.
- **Mansarda.** La sua logica specifica non è ancora implementata (punto di
  estensione in `engine.py`).

## Sviluppo

```bash
uv venv --python 3.14
uv pip install -r requirements_test.txt
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

`engine.py` ed `estimator.py` contengono solo logica pura e non importano
Home Assistant. La CI (`.github/workflows/validate.yml`) esegue hassfest e
l'azione HACS.

L'icona dell'integrazione (`custom_components/multizone_heating/brand/icon.png`
e `icon@2x.png`) è disegnata da `scripts/make_brand_icon.py`:

```bash
.venv/bin/python scripts/make_brand_icon.py
```

## Release

Ogni release GitHub deve includere `hacs.json`: da Home Assistant 2026.11
HACS è il Marketplace integrato e ne ha bisogno per installare e aggiornare
l'integrazione. Aggiorna `version` in `manifest.json` prima di ogni release.

## Licenza

[MIT](LICENSE)

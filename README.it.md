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
   solo con la PdC accesa) e viene filtrato (τ = 10 min). Il boost parte dopo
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
   soglie reali di intervento del termostato. I valori esposti sono medie
   degli ultimi 7 giorni.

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

## Entità

I nomi delle entità seguono la lingua di Home Assistant (italiano o inglese).

### Globali (dispositivo "Multizone Heating")

| Entità | Tipo | Note |
|---|---|---|
| Stato sistema | sensore | `Errore`, `Boost`, `Tempo minimo`, `Aggregazione`, `Richiesta`, `Spento`, in quest'ordine di priorità. Attributi: controllo attivo, zone forzate con le ragioni, tempo minimo residuo. |
| Surplus filtrato | sensore (kW) | Solo con il sensore di rete. |
| Accensioni PdC oggi | sensore | |
| Tempo minimo residuo | sensore (min) | |
| Boost attivo | binary sensor | Solo con il sensore di rete. Attributi: zone, surplus grezzo, controlli tramonto e nuvole. |
| Boost disponibile | binary sensor, diagnostica | Solo con il sensore di rete. Attributi: bloccato da, controlli, attesa residua all'avvio. |
| Controllo attivo | switch, configurazione | **Spento alla prima installazione.** |
| Notifiche | switch, configurazione | Interruttore generale. |
| Notifiche boost | switch, configurazione | |
| Notifiche anomalie | switch, configurazione | |
| Notifiche stato sistema | switch, configurazione | |

Gli switch mantengono lo stato dopo un riavvio. Gli switch delle notifiche
sono accesi alla prima installazione.

### Per zona (un dispositivo per zona)

| Entità | Tipo | Note |
|---|---|---|
| Richiesta naturale | binary sensor | Il sensore di richiesta del termostato. |
| Forzata | binary sensor | |
| Ragione forzatura | sensore | `Nessuna`, `Aggregazione`, `Tempo minimo`, `Boost` o le loro combinazioni. |
| Temperatura attuale | sensore (°C) | La temperatura del termostato letta nell'ultimo ciclo. |
| Distanza dal setpoint | sensore (°C) | Temperatura − setpoint: negativa sotto il setpoint, positiva sopra. |
| Tempo morto | sensore (min), diagnostica | Media degli ultimi 7 giorni. |
| Velocità di riscaldamento | sensore (°C/h), diagnostica | Media degli ultimi 7 giorni. |
| Soglia di accensione misurata | sensore (°C), diagnostica | Temperatura − setpoint quando il termostato inizia a chiamare. |
| Soglia di spegnimento misurata | sensore (°C), diagnostica | Temperatura − setpoint quando smette di chiamare. |

### Mansarda (solo se configurata)

Per ogni termostato della mansarda: **Tempo morto {termostato}** e
**Velocità di riscaldamento {termostato}** (diagnostica).

Le stime valgono `sconosciuto` fino alla prima misura valida. Gli attributi
indicano i giorni con dati e il numero di misure.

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
  accesa e la temperatura non è salita entro il doppio del tempo morto stimato
  (60 min se non c'è ancora una stima).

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

## Release

Ogni release GitHub deve includere `hacs.json`: da Home Assistant 2026.11
HACS è il Marketplace integrato e ne ha bisogno per installare e aggiornare
l'integrazione. Aggiorna `version` in `manifest.json` prima di ogni release.

## Licenza

[MIT](LICENSE)

# Ca Bianca Gestionale

Applicazione gestionale per **Fattoria Ca Bianca**: contabilità, fatturazione elettronica, banca, magazzino e
gestione dell'allevamento suini. Web app Flask in Docker, usabile da PC e da smartphone (PWA), con un bot Telegram
per le operazioni quotidiane di stalla. Dalla versione 2.0 può collegarsi al PC dell'impianto di alimentazione
(EM2000) per leggere i consumi dei pasti e sorvegliarlo.

---

## Indice

- [Architettura e ambienti](#architettura-e-ambienti)
- [Sezioni](#sezioni)
  - [Finanza](#finanza-tema-verde)
  - [Allevamento Suini](#allevamento-suini-tema-rosa)
  - [Impianto di alimentazione](#impianto-di-alimentazione-collegamento-al-pc-dalla-20)
  - [Prodotti (modulo)](#prodotti-modulo-tema-oro--dalla-34)
- [Bot Telegram](#bot-telegram)
- [Funzionalità trasversali](#funzionalità-trasversali)
- [Utenti, ruoli e accesso alle sezioni](#utenti-ruoli-e-accesso-alle-sezioni)
- [Attività pianificate](#attività-pianificate)
- [Backup e ripristino](#backup-e-ripristino)
- [Sicurezza](#sicurezza)
- [Configurazione (.env)](#configurazione-env)
- [Installazione](#installazione)
- [Deploy di un aggiornamento](#deploy-di-un-aggiornamento)
- [Moduli e ruoli dei processi](#moduli-e-ruoli-dei-processi)
- [Database e migrazioni](#database-e-migrazioni)
- [Struttura del progetto](#struttura-del-progetto)
- [Convenzioni di sviluppo](#convenzioni-di-sviluppo)
- [Risoluzione problemi](#risoluzione-problemi)
- [Stack tecnologico](#stack-tecnologico)

---

## Architettura e ambienti

```
Internet ──HTTPS──▶ Caddy (VPS, certificati automatici) ──▶ 127.0.0.1:8080 ──▶ container "web"      (RUOLO=web)
                                                                              ├─ Gunicorn (1 worker, 2 thread)
                                                                              ├─ Flask app: sezioni del nucleo
                                                                              └─ moduli (app/moduli, es. Prodotti)
                                                                          container "servizi"           (RUOLO=servizi)
                                                                              ├─ APScheduler (backup, cassa, email, avvisi…)
                                                                              └─ Bot Telegram allevamento
                                                                          container "impianto"          (RUOLO=impianto)
                                                                              └─ servizio di sorveglianza ──SSH via ZeroTier──▶ PC impianto (EM2000)
                                                     volumi: data/ (SQLite)  backups/  app/static/uploads/
```

Dalla 3.4.0 sito, servizi e impianto sono container separati con lo stesso codice: aggiornare il sito
(anche un modulo) riavvia solo `web` per pochi secondi, mentre bot, lavori programmati e impianto continuano a
girare. Vedi [Moduli e ruoli dei processi](#moduli-e-ruoli-dei-processi).

- **Produzione**: VPS Linux (Ubuntu) dietro **Caddy** come reverse proxy HTTPS. Il container pubblica la porta solo
  su `127.0.0.1` (`APP_BIND=127.0.0.1`), perché Docker scrive regole iptables proprie che scavalcano `ufw`: con
  `0.0.0.0` la porta 8080 sarebbe raggiungibile dall'esterno anche a firewall attivo. Sul firewall sono aperte
  solo SSH, 80 e 443.
- **Un'unica istanza attiva.** Il bot Telegram usa il long polling (`getUpdates`): due istanze con lo stesso
  `TELEGRAM_BOT_TOKEN` si rubano a vicenda i messaggi (errore `409 Conflict` nei log) e i dati inviati dal bot
  possono finire nel database sbagliato. Macchine di sviluppo o vecchi server (es. il Raspberry usato prima del
  VPS) **non devono avviare il container** con il token di produzione. Per provare il codice in locale si usa una
  copia del DB e `docker compose run` senza avviare il bot (vedi [Deploy](#deploy-di-un-aggiornamento)).
- **Due container, un database.** `web` è il gestionale; `impianto` è il servizio che sorveglia l'impianto di
  alimentazione (processo separato, così un aggiornamento del gestionale non interrompe un pasto seguito). Usano la
  stessa immagine e lo stesso `data/`; il servizio parte con `RUOLO=impianto` e non avvia né scheduler né bot.
- Tutto il codice, i template e gli static sono **copiati nell'immagine** al build: ogni modifica richiede un
  rebuild; `docker compose restart` non aggiorna nulla.

---

## Sezioni

L'applicazione è divisa in sezioni indipendenti, ciascuna con il proprio tema visivo e accesso configurabile per
utente (vedi [Utenti](#utenti-ruoli-e-accesso-alle-sezioni)).

### Finanza (tema verde)

Il menu segue l'ordine in cui si lavora: controllo, fonti dei movimenti, registro e analisi, impostazioni.

| Pagina | URL | Descrizione |
|---|---|---|
| Cruscotto | `/` | Entrate e uscite del mese e dell'anno (senza trasferimenti interni e finanziamenti), stato del controllo di fine mese, andamento 6 mesi, prossime scadenze |
| Controllo di fine mese | `/controllo` | Cosa manca perché i conti siano in ordine: sospesi della banca e differenza non spiegata, fatture ricevute senza pagamento collegato (segnate pagate o scadute), fatture emesse senza incasso, spese Amazon da descrivere; tabella mese per mese con i mesi chiusi. Non conta ciò che è precedente all'inizio dell'estratto conto |
| Banca | `/banca` | Import estratti conto CBI, quadratura del saldo, riconciliazione automatica e manuale, sospesi (con probabili scontrini e pagamenti di più fatture), ignorati con motivo, regole automatiche |
| Fatture ricevute | `/fatture` | Fatture elettroniche dei fornitori (XML FatturaPA, `.p7m`, PDF TeamSystem), recupero automatico dalla casella email via IMAP |
| Fatture emesse | `/fatture-emesse` | Copie PDF delle fatture emesse inviate per email dalla Coldiretti, lette con OCR e abbinate ai bonifici (vedi sotto) |
| Cassa | `/cassa` | Corrispettivi giornalieri da 4CloudOffice (manuale o notturna) per reparto, con il confronto mese per mese tra cassa e banca |
| Contanti e movimenti manuali | `/movimenti` | Entrate/uscite in contanti o extra-contabili, con allegati |
| Spese ricorrenti | `/ricorrenti` | Modelli di spesa periodica, generazione automatica delle transazioni |
| Libro mastro | `/prima-nota` | Registro cronologico di tutti i movimenti, filtri avanzati |
| Scadenzario | `/scadenzario` | Scadenze pagamenti, segna come pagato |
| Analisi | `/analisi` | Report con filtro ufficiali / extra-contabili / tutti, grafici per categoria e linea di ricavo, esportazione CSV |
| Anagrafica | `/anagrafica` | Clienti (privati, B2B, scuole) e fornitori |
| Categorie | `/categorie` | Categorie dei movimenti e linee di ricavo (attività) |

Tolte nella 2.4.0 perché mai usate: Inventario (nessun prodotto né movimento di magazzino) e Tag (nessun tag
creato). Le tabelle vuote restano nel database. La pagina Impostazioni Finanza, che conteneva solo le linee di
ricavo, è confluita in Categorie.

**Cassa e banca** (`app/services/cassa_banca.py`): dalla 2.4.0 la sincronizzazione salva anche i pagamenti dello
Z-report (contanti, bancomat, carta; per i giorni già importati letti una volta da 4CloudOffice). Bancomat e carta
battuti in cassa devono ritrovarsi come accrediti POS sul conto (causali 090 e 092, ignorati in banca perché già
nei corrispettivi): uno scarto oltre il 10% evidenzia il mese. Lo Z-report non ha una voce "bonifico", quindi i
bonifici a fronte di scontrino si mostrano solo per informazione. Prima del primo accredito POS sul conto
(23/02/2026) il terminale accreditava su un altro conto.

**Probabili scontrini** (Banca › Sospesi): bonifici ricevuti da privati (causale 480, fino a € 1.500) senza
fattura emessa dopo 15 giorni; esclusi enti e società e gli acconti dei camp (estate, settimane, Kids&Us, date
di giugno-settembre), che avranno la fattura più avanti. Si ignorano in blocco come "già registrati in cassa".

**Un bonifico per più fatture**: per le fatture ricevute il motore cerca 2-5 fatture aperte dello stesso fornitore
(nome simile o già abbinato) la cui somma è uguale al pagamento: se la combinazione è una sola la collega da solo,
altrimenti la propone nei sospesi ("Collega tutte"). Il movimento resta collegato alla prima fattura, le altre
stanno in `collegamenti_banca`. Per le fatture emesse, 2-5 fatture dello stesso cliente pagate con un solo
bonifico diventano una sola entrata collegata a tutte.

**Import CBI e quadratura** (`app/services/cbi_parser.py`, `app/services/saldo_banca.py`):
- ogni movimento ha un'impronta anti-doppione fatta con il **codice univoco della banca** (primo elemento della
  descrizione del record 62, es. `MB0B73745958`) + data + verso + importo + causale: ricaricare un estratto conto
  già importato non crea doppioni, e due operazioni vere identiche nello stesso giorno (es. due incassi POS
  uguali) entrano entrambe. Fino alla 2.3.0 l'impronta usava data/importo/causale/controparte e la seconda
  veniva scartata: alla 2.3.1 le impronte esistenti sono state ricalcolate una volta dal record originale;
- ogni file caricato viene conservato in `data/cbi/`;
- all'import il file viene verificato giorno per giorno (saldo apertura + movimenti = saldo chiusura);
- la pagina Banca divide la differenza tra saldo della banca e saldo contabile in **movimenti da riconciliare**
  (sospesi: lavoro da fare) e **differenza non spiegata** (saldo banca − apertura − tutti i movimenti
  importati: movimenti mancanti o in più, da sistemare ricaricando il CBI del periodo). L'import avvisa se
  dopo il caricamento la differenza non spiegata non è zero.

**Abbinamento automatico alle fatture** (`app/services/reconciliation.py`): punteggio su importo, nome e data
(soglia 80). Dalla 2.3.2: le fatture SDI si cercano fino a 180 giorni prima del pagamento (oltre i 30 giorni
l'importo deve essere identico al centesimo); l'importo vale anche al **netto da pagare** (rate della sezione
pagamento o totale meno ritenuta d'acconto, letto dal PDF TeamSystem o dall'XML); il nome vale anche se quella
controparte bancaria è già stata **abbinata in passato** a quel fornitore (es. "CPIUC CREMONA" → "MAXI DI SRL",
"TELECOMITALIA" → "TIM"), così gli abbinamenti fatti a mano insegnano al motore; a parità di punteggio vince la
data più vicina. Le fatture segnate "pagato" ma senza bonifico collegato restano tra quelle abbinabili (anche
nella ricerca manuale dei sospesi), tranne quelle pagate in contanti.

**Spese Amazon** (`app/services/spese_carta.py`, `app/services/spese_bot.py`): in banca un acquisto Amazon
dice solo "AMAZON* NH8CN5OR4". Le mail di conferma d'ordine di Amazon vengono inoltrate (filtro Gmail
dell'account Amazon) ad amministrazione@; ogni mezz'ora dalle 7 alle 22 il gestionale le legge in sola lettura
(numero d'ordine, totale, articoli) e collega ogni addebito Amazon in sospeso all'ordine con lo stesso totale
(da 15 giorni prima a 2 dopo l'addebito). Per ogni addebito Amazon nuovo il bot manda nel gruppo Telegram della
finanza un messaggio con importo, data, articoli dell'ordine e i pulsanti delle categorie: il pulsante crea
l'uscita (pagata con carta, linea di ricavo dalla categoria) e riconcilia il movimento; rispondendo al messaggio
si scrive cos'era (serve quando l'ordine non è stato trovato). "Lo faccio dal gestionale" lascia il movimento
nei sospesi. Il bot chiede solo per i movimenti importati dopo l'attivazione; gli arretrati si mandano dalla
pagina Controllo di fine mese, 10 alla volta. Nel gruppo della finanza il bot accetta solo questi pulsanti e
le risposte ai propri messaggi.

**Regole automatiche banca** (`AutoRule`, `app/services/rules_engine.py`): condizioni su descrizione/importo/fonte
che assegnano categoria, contatto, metodo di pagamento, aliquota IVA, note, spostamento data, oppure ignorano il
movimento con un motivo. Possono essere riapplicate in blocco ai movimenti esistenti.

#### Fatture emesse (`/fatture-emesse`)

Le fatture emesse non arrivano come XML: chi tiene la contabilità (Coldiretti, programma GAMMA) manda per email
una **copia PDF** di ogni fattura, e quel PDF non contiene testo vero (i caratteri sono disegni). Il gestionale:

1. **legge le email** del mittente `FATTURE_EMESSE_MITTENTE` in tutte le cartelle della casella IMAP (escluse
   cestino, spam, bozze e inviate), **in sola lettura**: le email non vengono spostate né segnate come lette,
   perché le archivia una persona. Ogni email viene elaborata una volta sola (tabella `email_elaborate`).
   Controllo automatico alle 8:35, 14:35 e 20:35, oppure con il pulsante "Controlla email";
2. **legge il PDF con OCR** (`app/services/fatture_emesse_ocr.py`: `pdftoppm` a 200 dpi + `tesseract` in
   italiano, installati nell'immagine Docker). Si leggono solo i PDF fino a 3 pagine e solo le pagine con
   l'intestazione di Fattoria Ca' Bianca (nelle stesse email arrivano anche fatture di altre aziende seguite
   dalla Coldiretti). Dal modulo si ricavano numero, data, cliente, P.IVA/codice fiscale, prima riga degli
   articoli, imponibile, IVA e totale. Se un controllo non torna (es. imponibile + IVA ≠ totale, cliente non
   letto) la fattura resta **da controllare** (riga gialla) e si corregge dalla pagina di dettaglio;
3. **conserva il PDF** in `static/uploads/fatture_emesse/` (`<anno>_<sezionale>_<numero>.pdf`), scaricabile
   dall'elenco e visibile nel dettaglio, come per le fatture ricevute;
4. **note di credito**: dalla causale ("nota di credito relativa alla fattura 42/01 del 19.05.2026") si
   collega la fattura stornata, che non va più incassata;
5. **abbina gli incassi**: per ogni fattura cerca i bonifici in entrata dello **stesso importo** da 60 giorni
   prima a 60 giorni dopo la data della fattura (di solito la fattura si emette dopo il pagamento). Si abbina
   in automatico solo se nel bonifico c'è anche il **cognome** del cliente (la prima parola in fattura) o almeno
   due parole del suo nome; un solo nome di battesimo in comune non basta. Altrimenti i bonifici
   compatibili vengono proposti nel dettaglio e si collegano a mano. Con l'abbinamento:
   - bonifico già riconciliato a mano → la fattura si collega a quella transazione (niente doppioni);
   - bonifico sospeso **o ignorato** → si crea l'entrata (categoria dalla descrizione: fattoria didattica,
     ristorazione, vendita animali/prodotti) e il bonifico diventa riconciliato. Gli ignorati sono solo
     incassi già registrati in altro modo (es. con scontrino, sincronizzati dalla cassa): se c'è una fattura,
     non lo sono;
   - "Scollega" elimina l'entrata creata dall'abbinamento e rimette il bonifico tra i sospesi;
   - "Incassata in contanti / POS / altro" per le fatture già incassate in cassa o pagate con un unico
     bonifico insieme ad altre.
   L'abbinamento gira anche dopo ogni import dell'estratto conto;
6. **numeri mancanti**: per ogni anno e sezionale (`/01` fattoria didattica e ristorazione, senza suffisso
   attività agricola, `/09` con bolla, `/50` e `/60` note di credito) segnala i numeri che non sono arrivati
   per email, in pagina e su Telegram (una volta per numero).

### Allevamento Suini (tema rosa)

Gestione del ciclo produttivo dell'allevamento: 7 capannoni, 54 box, 3 linee di alimentazione
(linea 1 blu: CAP 1-2-3, linea 2 rossa: CAP 4, linea 3 verde: CAP 5-6-7).
Riscritta da zero (**v2**) con modelli molto più semplici della versione originaria: niente tracciabilità
bolla-per-bolla DOP, niente scheduler di allarmi/manutenzioni, solo i dati che si usano davvero ogni giorno in
stalla. Le operazioni quotidiane sono disponibili anche dal [bot Telegram](#bot-telegram).

Capannoni e box **non sono tabelle del DB**: sono costanti in `app/routes/allevamento.py` (`CAPANNONI`,
`BOX_PER_CAP`, `CAP_PER_BOX`, `POSTI_PER_CAP`), duplicate in `app/services/allevamento_bot.py`. Se cambia la
struttura fisica vanno aggiornate in entrambi i file.

#### Cicli e panoramica (`/allevamento/`)
- Un `Ciclo` è un periodo produttivo (nome, data inizio/fine, attivo). **Un solo ciclo attivo alla volta**; si apre
  e si chiude da Impostazioni. Quasi tutte le registrazioni sono legate al ciclo attivo.
- **Cicli accavallati (3.5.0)**: aprendo un ciclo con un altro ancora attivo, il nuovo parte **in avvio**
  (`Ciclo.in_avvio`, al massimo uno). Bot, impianto e avvisi restano sul ciclo attivo; i dati del ciclo nuovo si
  inseriscono dalle pagine (Panoramica, Mortalità, Censimento, Spostamenti, Consegne, Alimentazione, Analisi,
  Trattamenti), che mostrano in alto un **selettore del ciclo** (`ciclo_scelto()`: campo `ciclo_id` aggiunto a ogni
  modulo della pagina, poi `?ciclo=`, poi la sessione). Le letture del PC dei piccoli (pasto con un orario e una
  ricetta loro, entro 120 minuti da quello dei grandi) si spostano in Alimentazione con «Sposta sul ciclo nuovo»
  (`ImpiantoLinea.ciclo_id`); le letture dello stesso pasto e linea di un ciclo si sommano. Il mangime del ciclo in
  avvio ha un conto suo (`conto=<id>` in `allevamento_scorte`, ricalibrazione con `ciclo_id`); siero e orario
  effettivo del pasto restano del ciclo attivo. Il censimento dal bot è sospeso, e il bot avvisa per morti e
  trattamenti in box senza capi del ciclo attivo. Alla **chiusura** (data scelta, controlli non bloccanti) il ciclo
  in avvio diventa attivo e si reinserisce la giacenza di tutti i silos. Piano: `docs/piano-cicli.md`.
- **Cicli chiusi (3.5.1)**: nel selettore (menu «Cicli chiusi…», anche in Soccida) e in Impostazioni («Apri»). Le
  pagine si fermano alla data di fine; per gli utenti sono in sola lettura (`_sola_lettura_cicli_chiusi` rifiuta i
  POST con il `ciclo_id` di un ciclo chiuso), l'admin può ancora correggerle (riscontri, fatture, Soccida).
- **Cicli a confronto (3.6.0, `/allevamento/cicli`, chi vede la Soccida)**: una riga per ciclo (capi, mortalità,
  giacenze iniziale e finale, bolle, mangime consumato e a capo, carne, indice, resa, siero, minimo, netto, premio,
  saldo o liquidato), con i controlli «finale = iniziale del successivo» e «consumato = bolle + iniziale − finale».
  I cicli 1-6 di prima del gestionale sono in `CicloStorico`, caricati una volta dall'Excel (file `data/cicli_excel.json`, fuori da git perché
  il repository è pubblico: va copiato a mano sul server) e modificabili dall'admin («controllato»). I cicli del gestionale usano la
  **fotografia del conto** (`SoccidaFotografia`, Soccida › «Salva il conto», con la liquidazione di Veronesi) se
  c'è, altrimenti il conto della Soccida ricalcolato.
- **Mangime fuori cucina (3.6.2)**: in una consegna di mangime «di cui fuori cucina» è la parte del camion messa in un
  silos non collegato alla cucina: la Soccida conta la bolla intera, la giacenza dei silos della cucina
  (`ConsegnaMangime.in_cucina_qli`) solo il resto.
- Panoramica: conteggio live per capannone/box (ultimo censimento + delta di mortalità e spostamenti), giorni di
  vita e peso stimato per box proiettati a oggi, contatori uscite macello per categoria, giacenze mangime e siero.

#### Censimento (`/allevamento/censimento`)
- Censimenti per box (`Censimento` + `CensimentoBox`): quantità, giorni di vita, peso stimato.
- Basta inserire uno tra giorni di vita e peso: l'altro si ricava dalla **curva di accrescimento**.
- Il modal «Nuovo censimento» mostra per ogni box l'**ultimo censimento** (capi, età e peso di allora) e la
  **nostra stima** alla data scelta (capi dal conteggio live, età proiettata, peso dalla curva): i campi partono
  già compilati con la stima, e quello che si cambia viene evidenziato con la differenza di capi per box,
  capannone e totale. Cambiando la data, attesi e stima si ricalcolano a quel giorno (`/censimento/stima`).
- Età e peso si possono cambiare **in gruppo**: si selezionano dei box (o tutto il capannone), si scrive l'età
  oppure il peso nella barra in alto e l'altro si ricava dalla curva; «Rimetti la stima» annulla le modifiche.
- Un box con 0 capi viene salvato senza età e senza peso.
- **Eventi del giorno del censimento**: al conteggio live si applicano i decessi e gli spostamenti dei giorni
  successivi e, nel giorno stesso, solo quelli **registrati dopo** aver salvato il censimento (quelli registrati
  prima sono già nei capi contati). Vale per i censimenti dal 16/11/2026 (`REGOLA_ORA_CENSIMENTO_DAL`,
  `eventi_dopo_censimento` in `app/routes/allevamento.py`); per quelli precedenti restano applicati tutti gli
  eventi del giorno, così i conti passati non cambiano.
- I censimenti sono **immutabili** e restano consultabili nello storico paginato, con dettaglio per box.

#### Mortalità (`/allevamento/mortalita`)
- Griglia settimanale per capannone + storico completo del ciclo (paginato).
- Per ogni evento quattro azioni da spuntare: rimozione dal PC di alimentazione, registrazione su Webfarm,
  registrazione su RIFT, invio all'ARAL. Ogni spunta salva data/ora e operatore; si può annullare.
- **Niente decessi in un box vuoto** (3.6.8): web e bot rifiutano un decesso se quel giorno nel box (o nel
  capannone, senza box) ci sono meno capi di quelli indicati, secondo il conteggio (ultimo censimento ± eventi).
  Lo stesso per spostamenti interni e uscite (anche box per box del camion). In modifica i capi dell'evento
  tornano nel conteggio; se non cambiano data, box o capi (es. solo la causa) non si controlla. Senza un
  censimento fino a quel giorno (ciclo in avvio) il controllo non si fa (`controlla_capi` in
  `services/allevamento_conteggio.py`).

#### Spostamenti (`/allevamento/spostamenti`)
- **Entrata** (da esterno), **Uscita** (macello, con categoria: fine ciclo 165-180 kg / scarto-sottopeso /
  Macellati Ca Bianca Agriturismo / Venduti Ca Bianca Agriturismo), **Interno** (box → box). Il box è sempre obbligatorio.
- Peso medio e foto della bolla per entrate/uscite; contatori capi/kg per categoria di uscita, filtrabili.
- **Entrate con più box** (3.1.1): come per le uscite, un camion di suinetti è una riga sola e i box in cui sono
  entrati stanno in `spostamenti_box` (conteggio, Analisi, confronto con il PC e curva teorica li leggono da lì).
  Dalla 3.7.0 si scelgono nel modulo, nel riquadro «Box dei suinetti» (Registra e Modifica): si scrivono i capi
  della bolla, poi si toccano i box, anche di capannoni diversi, e ogni box prende i capi che restano da sistemare
  (si correggono a mano, sotto ogni box i capi che ha già e quanti ne avrà); i capi dell'entrata sono la somma dei
  box (`_box_entrata` in `routes/allevamento.py`). Un'entrata con la stessa data di un censimento precedente al 16/11/2026 è già
  dentro quel censimento d'arrivo e non si somma. Le entrate del ciclo 05/2026 sono state ricavate dai censimenti
  d'arrivo (`data/_crea_entrate.py`): bolla e dati mancanti si aggiungono a mano.
- **Modello 4** per entrate/uscite: documento di più pagine (foto o PDF, anche più file insieme), caricabile
  alla registrazione o dopo dalla tabella (colonna "Modello 4"); la pagina del documento mostra le pagine in
  ordine, permette di aggiungerne o toglierne e di scaricarle tutte in un unico PDF (tabella `modello4_pagine`,
  file in `static/uploads/allevamento_consegne/`).
- Pulsante **PC alim.** per segnare che lo spostamento è stato riportato sul PC di alimentazione: salva data/ora
  e operatore (badge verde, un clic per annullare), come per la mortalità.
- Modificabili ed eliminabili dall'admin.
- **Confronta con il PC**: capi di ogni box nel gestionale (ultimo censimento ± decessi e spostamenti) contro
  quelli del PC di alimentazione (BOX.DB, `NRSUINI`, letto in sola lettura); per i box diversi mostra i
  movimenti dall'ultimo censimento e se sono stati segnati sul PC
  (`app/services/allevamento_confronto_box.py`). Lo stesso controllo gira ogni mattina alle 6:50 insieme al
  riepilogo "Impianto OK" e manda un messaggio nel gruppo dell'allevamento solo se trova differenze.

**Uscite al macello (dalla 3.0).** Un camion è **una riga sola**: nel modulo dell'uscita si elencano i *box
svuotati dal camion*, ognuno «del tutto» o «in parte» con i capi tolti (tabella `spostamenti_box`; per un box
svuotato del tutto i capi si possono lasciare vuoti e vengono presi dal conteggio). Con i box indicati i capi del
camion sono la loro somma e il conteggio per box (`_live_count`) scala ogni box del suo. Per le categorie «fine
ciclo» e «scarto» c'è il **riscontro del macello** (numero bolla, data, capi riscontrati, peso morto medio, foto):
si aggiunge quando arriva, e la scheda Soccida passa dalla resa stimata a quella vera. I campi sono nel template
`allevamento/_uscita_campi.html`, letti da `_campi_uscita()`.

#### Consegne mangime e siero (`/allevamento/consegne`)
- Registro consegne con data/ora, quantità (quintali), foto bolla, note; modifica ed eliminazione riservate
  all'admin. La foto della bolla si può aggiungere anche dopo, dall'icona 📷 nella tabella.
- **Invio robusto da campo**: il modulo invia prima i dati (con 3 tentativi) e poi, separatamente, la foto
  compressa nel browser (max 1600 px). Se la connessione cade durante la foto, la consegna resta salvata.
- **Siero**: quantità, % sostanza secca (Brix), lotto, **speditore**, trasportatore. Ogni nuovo carico chiude il
  precedente (la cisterna si svuota sempre prima di ricaricare): per questo l'ora è obbligatoria. Per ogni carico
  chiuso: consumo reale pesato in cucina e scarto rispetto al dichiarato, con evidenza se supera la soglia.
  Si può anche segnare a mano la cisterna vuota. Di un carico chiuso si può **modificare l'orario di chiusura**
  (*Modifica chiusura*) e l'ultimo carico arrivato si può **riaprire** se è stato chiuso per sbaglio (es. a pasto in
  corso): torna in corso, si toglie anche il «cisterna vuota» del servizio dell'impianto e si ricalcolano siero e Brix
  dei pasti.
- **Siero assegnato linea per linea**: ogni linea va al carico che c'era in cisterna quando quella linea è partita
  (inizio letto dall'impianto; per le linee inserite a mano l'orario del pasto). Serve quando un carico viene scaricato
  a metà pasto: il 27/10 la linea 1 ha mangiato il siero rimasto del carico precedente e le linee 2 e 3 quello nuovo.
  Per questo l'**ora del carico è quella dello scarico in cisterna**; se un carico nuovo divide un pasto, alla
  registrazione compare un avviso. Due orari del PC a meno di 90 minuti l'uno dall'altro (11:55 per la linea 1, 13:00
  per le linee 2 e 3) sono lo stesso pasto.
- **Brix ricalcolato sui pasti**: ogni volta che un carico di siero viene registrato, modificato, chiuso o eliminato
  (dal web o dal bot), Brix di riferimento e % di sostituzione di ogni pasto vengono ricalcolati dal carico a cui il
  suo siero è attribuito (`ricalcola_brix_pasti` in `allevamento_pasti.py`). Così non conta l'ordine in cui si
  inseriscono le cose: un pasto letto o inserito prima di registrare il carico prendeva il Brix del carico precedente.
- **Speditori siero** (`SpeditoreSiero`): anagrafica con azienda, indirizzo, tipo di siero e note, gestita
  dall'elenco in fondo alla pagina Consegne (creazione per tutti, modifica/eliminazione per l'admin; uno
  speditore usato in qualche consegna non si può eliminare). Nel modal della consegna lo speditore si **sceglie
  da un menu**, con la voce *"＋ Nuovo speditore…"* per crearlo al volo senza uscire dal modulo. La stessa azienda
  con sedi diverse è uno speditore diverso (es. Galbani di Corte Olona e di Casale Cremasco): è vietato solo il
  doppione esatto azienda + indirizzo. Lo speditore appare come **Azienda** (indirizzo), con l'indirizzo in grigio.
  Il vecchio campo testuale `consegne_siero.speditore` resta nel DB solo per lo storico.
- **Mangime**: tipo, numero bolla, fornitore. Giacenza **cumulativa** (non si azzera tra i cicli), ricalibrabile
  a mano con un conteggio fisico dei silos (data/ora/operatore): da lì i calcoli ripartono dal valore reale.
- Stime: pasti/giorni residui (simulazione pasto per pasto ripetendo l'ultimo pasto completo, non una media
  storica) e data/ora in cui ci sarà spazio nei silos per un nuovo carico da riordinare.

**Fatture del siero abbinate alle consegne (dalla 3.0, solo admin).** Nella scheda Siero ogni consegna ha la
colonna **Fattura**: l'importo del carico (con la sua parte di indicizzazione gasolio e di IVA, così la somma dà il
totale della fattura) e l'esito del confronto: *coincide*, quantità diversa, numero di bolla diverso, *non è in
fattura*, oppure *in attesa della fattura* per i carichi successivi all'ultima fattura letta.

In alto il riquadro **Fatture del siero** (dalla 3.3) con «N da controllare» e i pulsanti «Cerca fatture nuove» e
«Rileggi tutte»; si apre con un clic (da solo se ci sono differenze) e contiene:
- **numeri del ciclo**: tonnellate e importo delle consegne fino all'ultimo giorno fatturato contro le fatture, con
  la differenza; €/t medio delle fatture e €/t dell'ultima consegna fatturata; imponibile, totale, gasolio; quanti
  carichi sono abbinati per bolla, per data o a mano; consegne in attesa di fattura con il loro valore stimato;
- **da controllare**: ogni discrepanza con il suo valore in euro e le azioni. Quantità diversa = differenza di
  tonnellate al prezzo di quel carico; carico in fattura senza consegna = il suo importo; consegna non fatturata =
  le sue tonnellate al **prezzo dell'ultima consegna fatturata**. Azioni: *Vai alla consegna* (scorre alla riga e
  la evidenzia), *Correggi consegna*, *Scrivi la bolla nel lotto* (un clic), *Abbina a una consegna / a una riga di
  fattura* (vicine entro 10 giorni), *Crea la consegna* (modulo precompilato con data, quintali e bolla),
  *Abbinamento sbagliato: scollega*. Niente «accetta la differenza»: una discrepanza sparisce solo correggendo i dati;
- **fatture del ciclo**: una riga per fattura con esito e pulsante **Vedi** (il PDF nel browser,
  `/allevamento/consegne/siero/fattura/<id>`); cliccandola si aprono i suoi carichi con la consegna abbinata.

Gli abbinamenti fatti a mano (`come = "manuale"`) e le righe scollegate (`come = "scollegata"`) non vengono toccati
dall'abbinamento automatico e restano anche con «Rileggi tutte» (si ritrovano per bolla e data). Calcoli in
`siero_fatture.calcola_riepilogo()`, provati in `tests/test_siero_riepilogo.py`.
- Le righe si leggono dalla copia PDF della fattura (`pdftotext -layout`): `services/siero_fatture_pdf.py` è la
  sola analisi del testo (provata in `tests/test_siero_fatture.py`), `services/siero_fatture.py` salva le righe in
  `siero_fatture_righe` e le abbina: prima per numero di bolla (DDT = campo «Lotto», entro 5 giorni), poi per
  stessa data e quantità simile.
- I fornitori di siero sono le partite IVA indicate in Impostazioni Soccida. La scheda Soccida continua a usare i
  totali delle fatture; qui si controlla carico per carico.
- **Ogni mattina alle 8:45** (dopo lo scarico delle fatture delle 8:30) il gestionale legge le fatture di siero
  nuove e manda su Telegram (canale finanza) un riepilogo: totale, carichi, tonnellate e differenze con le
  consegne. Per le fatture più vecchie di 60 giorni legge senza avvisare.

#### Orari dei pasti e attribuzione del siero ai carichi
Il gestionale non registra quando la cucina distribuisce davvero un pasto: ogni pasto ha un **istante**, che è
il giorno più l'orario standard di Impostazioni (es. pasto 2 alle 12:50). Da quell'istante dipendono: se il pasto
è già avvenuto (righe sbiadite e scorte), giacenze e stime di mangime e siero, e **da quale carico di siero viene
scalato**. Il calcolo sta tutto in `app/services/allevamento_scorte.py` (docstring del modulo).

- **Orario effettivo.** Se un pasto viene dato a un'altra ora (es. rimandato per aspettare lo scarico del siero),
  in Alimentazione si clicca l'orario sotto "Pasto N" (in giallo quello standard presunto, in bianco quello
  effettivo inserito, come per le celle stimate/inserite) e si indica l'ora reale di quel giorno
  (`OrarioPastoEffettivo`, tabella `orari_pasto_effettivi`; vale per tutte le linee). L'orario effettivo sostituisce
  quello standard ovunque, perché `_datetime_pasto()` è l'unico punto che calcola l'istante di un pasto. Si toglie
  con "Torna all'orario standard".
- **Carico di siero = intervallo [arrivo, chiusura).** Un carico si chiude all'arrivo del successivo (la cisterna si
  svuota sempre prima) o con "cisterna vuota" segnata a mano. Un pasto nello stesso minuto dell'arrivo appartiene
  al carico nuovo.
- **Regole di attribuzione** (`attribuzione_siero()`, una sola funzione usata sia per la giacenza del carico aperto
  sia per consumo e scarto dei carichi chiusi):
  1. il siero di un pasto va al carico aperto nell'istante del pasto;
  2. **rete di sicurezza**: se in quell'istante nessun carico era aperto (cisterna segnata vuota, carico nuovo non
     ancora arrivato) ma il pasto ha usato siero, quel siero non può che venire dal carico successivo e viene
     attribuito lì. In Consegne, nella colonna Periodo del carico compare "incl. pasto N del gg/mm, dato a cisterna
     vuota";
  3. se il carico successivo non è ancora stato registrato, il pasto resta non attribuito finché non arriva
     (idem per i pasti precedenti al primo carico in assoluto).
  Contano solo i pasti avvenuti e completi su tutte le linee con animali.
- **Avvisi alla registrazione di un carico** (web e bot, `avvisi_nuovo_carico_siero()`): segnala i pasti attribuiti
  al carico perché dati a cisterna vuota, e l'ultimo pasto con siero nelle 3 ore prima dell'arrivo rimasto nel carico
  precedente, che potrebbe essere stato rimandato. In entrambi i casi suggerisce di indicare l'orario effettivo.
- **Bot**: un carico registrato da Telegram prende come ora di arrivo l'ora della registrazione e chiude il carico
  precedente, come dal web.

Esempio (30/09): carico precedente segnato vuoto il 29/09 alle 18:37, carico nuovo arrivato alle 14:43, pasto 2
rimandato a dopo lo scarico ma con orario standard 12:50. Senza orario effettivo il pasto cade a cisterna vuota e la
regola 2 lo attribuisce al carico nuovo; con orario effettivo 14:50 cade direttamente nel carico nuovo.

#### Alimentazione (`/allevamento/alimentazione`)
- Consumi reali per **pasto (1/2/3) e linea**: mangime, siero, acqua (quintali). Un pasto conta come completo solo
  quando tutte le linee attive hanno un valore e l'orario configurato è passato.
- I pasti non inseriti vengono stimati copiando l'ultimo reale (`stimato=True`), mai in modo retroattivo.
- % di sostituzione della sostanza secca con il siero calcolata sul consumo reale e sulla % s.s. del carico in uso.
- Sotto ogni pasto, in grigio, la **sostanza secca** per linea e totale: kg di s.s. (mangime alla % s.s. impostata
  in Impostazioni, default 100%, + siero alla % Brix del suo carico) e kg di s.s. per capo, sui suini presenti
  nei capannoni della linea in quel giorno (ricostruiti da censimento, mortalità e spostamenti fino a quella data).
  Sotto il totale gli stessi valori per l'intera giornata.
- Nella stessa riga grigia il **rapporto di diluizione** «10:32»: kg di liquido (acqua + parte acqua del siero,
  cioè siero × (100 − Brix)%) ogni 10 kg di sostanza secca, come il «rapporto 10:» delle ricette di EM2000. Con il
  collegamento all'impianto accanto c'è il valore impostato sul PC per la ricetta di quel pasto e di quella linea
  (salvato con ogni lettura, quindi giusto anche nei giorni passati; per le linee inserite a mano o recuperate vale
  quello delle altre linee dello stesso pasto), ed è in rosso quando viene superato: succede quando il siero da solo porta più liquido del necessario e l'acqua aggiunta va a zero (es. siero
  a Brix basso). Validato sui pasti letti dal PC: con acqua aggiunta i pasti stanno a 32,1–32,6 con 32 impostato.
- In cima, due schede **«Brix del siero»** e **«Sostituzione con siero»** che seguono il giorno scelto: grafico della
  sua settimana (da lunedì a domenica, giorno scelto evidenziato) con i valori applicati davvero, dai consumi
  registrati, e il valore del giorno; per oggi quello letto dal PC, con l'ora dell'ultima lettura e dell'ultimo cambio
  (`app/services/allevamento_siero_schede.py`).
- Con il collegamento attivo, pulsante **«Aggiorna dal PC»** e pannello delle letture dell'impianto (vedi sotto).

#### Razione box (`/allevamento/razione`)
- Percentuale di razione per box, in una griglia settimanale (anche oltre 100%, fino a 200%).
- **Leggi dal PC** (con il collegamento all'impianto attivo): legge la % di ogni box da `BOX.DB` (`PERRAZIONE`)
  e la salva per oggi, come inserita a mano, solo nei box dove è diversa da quella in vigore. Si preme quando si
  cambia la razione sul PC; dal giorno dopo vale la solita copia.
- Oggi resta modificabile; appena un giorno passa senza inserimento, per ogni box viene salvata una riga reale
  con l'ultimo valore noto (`stimato=True`, celle evidenziate in giallo). Correggere un giorno passato non
  ricalcola i giorni successivi.

#### Trattamenti (`/allevamento/trattamenti`)
- Registro dei trattamenti (`Medicinale`, `Trattamento`, `Somministrazione`) per box o intero capannone.
- Dose per capo e totale = ml/kg × peso medio × numero animali; dosi da ripetere in evidenza; periodo di
  sospensione prima del macello. Per i medicinali a dose fissa (vaccini) l'unità è **ml/capo** o **g/capo**
  (`per_capo`): la dose a capo è quella impostata e il peso non serve. Il trattamento copia `per_capo` dal medicinale
  alla creazione, come la dose. Il dosaggio accetta 4 decimali e oltre (es. 0,0125);
  le dosi calcolate piccole si mostrano con più decimali (sotto 1: 3, sotto 10: 2).
- Modifica, chiusura anticipata con motivazione (accodata alle note) e casella «Deceduto» (animale morto: nessun
  periodo di sospensione), eliminazione.
- **Dosi dimenticate** (3.3.2): ogni dose registrata ha la data di oggi. Se dall'ultima dose è passato più di un
  giorno (es. ultima 20/11, oggi 22/11), web e bot chiedono «hai fatto anche quella del 21/11?» e con «Sì»
  registrano anche i giorni saltati (non oltre i giorni previsti). Il pulsante 📅 **Dosi** permette di
  correggere le date, togliere o aggiungere dosi: vengono rinumerate in ordine di data (niente date future,
  niente due dosi nello stesso giorno, almeno una dose).
- **Più medicinali per lo stesso animale**: nel nuovo trattamento si aggiungono più righe medicinale, ognuna con la
  sua dose (ml/kg), i suoi giorni di somministrazione e di sospensione. Ogni medicinale resta un `Trattamento` a sé,
  quelli dati insieme hanno lo stesso `gruppo` (icona 🔗 nell'elenco); la sospensione prima del macello che conta è la
  più lunga. Il bot permette di scegliere più medicinali nello stesso percorso.
- **Tabella per animale**: i medicinali dati insieme allo stesso animale (o gruppo di animali) stanno in un unico
  blocco, con data, box e segno, capi e peso scritti una volta e una riga per medicinale (dose, dosi fatte, stato);
  i contatori in cima contano gli animali, non i medicinali.
- **Marcatore: colore e segno** (🔵 blu, ⚫ nero, 🔴 rosso × pallino, riga, S = 9 segni): se nello stesso box si
  trattano più animali, ognuno ha il suo segno; il segno si ripete sulla schiena per ogni giorno di trattamento e il
  promemoria dice quale fare («2ª S», «3° pallino»). Nelle pagine il segno è disegnato nel suo colore
  (`components/marcatore.html`); nel bot si sceglie tra i 9 pulsanti. Per un nuovo trattamento viene proposto il primo
  segno non ancora usato nel box, senza toccare il marcatore già scelto a mano; il messaggio dopo il salvataggio
  ripete il marcatore registrato («…, 1 capo, riga rossa»). Il marcatore vale per tutti i medicinali dello stesso animale. I trattamenti
  registrati prima del 02/11/2026 hanno solo il colore e valgono come pallino. La procedura è in cima alla pagina.
- **Promemoria del mattino** (all'orario di Impostazioni → Avvisi giornalieri, default 07:00) nel gruppo
  dell'allevamento, una riga per animale: «box 30, maiale ⚫ nero: Cloxacillina dose 2 di 3; Micospectone dose 2 di 5
  → fai la 2ª riga». Nel bot, «Da fare oggi» elenca gli animali e registra in un colpo la dose di tutti i loro
  medicinali (`app/services/allevamento_trattamenti.py`).

#### Analisi (`/allevamento/analisi`)
- Pagina di grafici interattivi sul ciclo attivo, con una riga di filtri che vale per tutta la pagina: periodo
  (7 / 14 / 30 giorni / tutto il ciclo), linea (tutte o una) e valori per capo o totali. La scelta resta salvata
  nel browser.
- Indicatori con sparkline e confronto col periodo precedente: capi presenti (con "tutto il ciclo" si parte da 0
  e si vedono gli entrati), mortalità in % dei capi a inizio periodo più gli entrati, uscite per tipo con i kg,
  farina al giorno e per capo nel periodo, siero e sostanza secca al giorno, % di sostituzione con siero. Il filtro
  "per capo / totali" decide quale dei due valori mostrano.
- Rapporto di diluizione per linea giorno per giorno, con il valore impostato sul PC tratteggiato.
- Andamento dei capi (a gradini, punti nei giorni con consegne, morti o uscite) con il bilancio del periodo:
  inizio + entrati − morti − usciti = fine (le "rettifiche" sono le differenze trovate ai censimenti o, per una
  linea, gli spostamenti tra linee). Gli entrati sono i censimenti che aumentano i capi (consegne di suinetti)
  più gli spostamenti di tipo entrata.
- Consumi al giorno di farina, siero e acqua e tabella del consumo nel periodo: totale, per capo (ogni giorno il
  consumo diviso i capi di quel giorno, poi sommato) e per capo al giorno.
- Grafici: sostanza secca al giorno per linea, s.s. in % del peso vivo stimato, s.s. da farina e da siero,
  % di sostituzione per linea, crescita dei componenti della razione (indice base 100 con media mobile a 3 giorni),
  medie per pasto, mortalità nel tempo (giornaliera o settimanale), mortalità per capannone con elenco degli eventi,
  riepilogo settimanale (con usciti e farina kg/capo/g). Ogni grafico ha una vista tabella.
- Le linee hanno i loro colori (1 blu, 2 rossa, 3 verde) più un simbolo diverso (● ▲ ■), perché rosso e verde non
  bastano per chi ha difficoltà a distinguere i colori. Palette verificata con lo strumento della skill dataviz.
- I dati grezzi giornalieri li prepara `app/services/allevamento_analisi.py`; aggregazioni e filtri sono calcolati nel
  browser, quindi cambiare filtro non ricarica la pagina. La giornata in corso è esclusa dalle medie.

#### Soccida (`/allevamento/soccida`, solo admin, dalla 3.0)

Il compenso del ciclo secondo il contratto di soccida con Veronesi: quanto si incasserà (resa oppure minimo
garantito), con che probabilità si arriva a premio e cosa sposta il risultato. Sostituisce l'Excel
«Calcoli compenso Soccida» usato fino al ciclo 6.

- **Il conto** (regole complete nel docstring di `app/services/soccida.py` e, per chi usa, in
  Impostazioni Soccida › «Come funziona»): mangime consumato = bolle + giacenza iniziale − giacenza finale;
  carne valida = peso morto dei grassi + scarti al 50% con calo fisso; indice di conversione → tabella di
  rapporto (interpolata, e prolungata senza limiti oltre le righe scritte: meglio di 2,9 con il passo delle prime
  due righe, peggio di 4,0 con quello delle ultime due) → €/kg; resa = €/kg × carne × (1 + premi); Veronesi paga il più alto tra *resa* e
  *minimo + siero*, e il siero resta a carico dell'allevatore. **A premio** quando resa − siero > minimo.
- **Nessuna registrazione propria**: la scheda legge Consegne (bolle di mangime e siero), le fatture SDI dei
  fornitori di siero (totale con IVA), gli Spostamenti (entrate dei suinetti; uscite al macello con il riscontro),
  censimenti, mortalità, curva di accrescimento e giacenza dei silos. I dati della cucina servono solo da confronto.
- **Stime a ciclo aperto**: quello che manca si prevede dallo *scenario standard* (date del primo e dell'ultimo
  carico, kg in più rispetto alla curva, resa, morti al giorno, premi, sostituzione media con il siero, carico di
  scarti previsto). Tra primo e ultimo carico i capi escono in modo regolare.
  **Dalla 3.8.0** la sostanza secca che resta da mangiare = capi in stalla × razione della curva (`curva_accrescimento.
  razione_kg_giorno`, la stessa del PC, al 100%) all'età di ogni giorno, sommata a passi di 3,5 giorni; i suini di
  Fattoria Ca' Bianca mangiano fino all'ultimo carico, gli scarti previsti smettono dal giorno del carico. Si divide
  tra mangime e siero perché la sostituzione **media del ciclo** (passato reale + futuro) sia quella dello scenario;
  siero futuro in t con la % di s.s. media delle consegne, al prezzo medio delle fatture del ciclo precedente.
  Lo slider «Sostituzione media con il siero» e il grafico del margine per sostituzione (0–30%) mostrano se il siero
  conviene: l'indice si fa solo sul mangime. Valori di partenza dal ciclo precedente (`valori_di_partenza` in
  `soccida_dati.py`). Se la curva non ha la razione su tutti i punti si torna al consumo recente × giorni pieni
  equivalenti. Piano e verifiche: `docs/piano-3.8-soccida-razione.md`.
  Il peso di uscita viene dall'età media dell'ultimo censimento (che è la posizione sulla curva: si scrive il peso,
  l'età si ricava) proiettata sulla curva: «kg in più rispetto alla curva» resta a 0, altrimenti lo scarto si conta
  due volte (17/11/2026, vedi `docs/piano-curva-accrescimento.md`).
- **Probabilità di premio**: simulazione di 4.000 scenari (seme fisso: a parità di dati il numero non cambia) che
  sposta i dati incerti secondo `Incertezze`. Grafici: distribuzione del margine, probabilità per peso di uscita,
  griglia primo × ultimo carico, leve.
- **Prove**: i valori cambiati nel riquadro Scenario sono parametri dell'indirizzo e la pagina si ricalcola sul
  server (un solo motore, niente copia in JavaScript). «Salva come standard» li rende lo scenario del ciclo.
  Il ricalcolo parte al rilascio di un cursore, solo se il valore è cambiato. **Col dito** un cursore risponde
  solo se preso dal pallino e trascinato in orizzontale: toccare la barra o scorrere la pagina passandoci sopra
  non cambia il valore (`collega()` nello script di `soccida.html`); col mouse funziona come sempre.
- **Dati da aggiornare**: per ogni dato che regge la stima lo stato (ipotesi, stimato, reale, da fare), quanto
  sposta il margine e la pagina dove si aggiorna, in ordine di peso.
- **Impostazioni Soccida** (`/allevamento/soccida/impostazioni`): contratto, dati del ciclo, scenario standard,
  tabella di rapporto, anticipi (a mano o confermando i bonifici trovati in banca), assegnazione a mano delle
  fatture di siero a cavallo tra due cicli. Una riga di parametri per ciclo (`soccida_parametri`): cambiare il
  contratto non modifica i cicli chiusi; un ciclo nuovo copia quelli del precedente.

Il codice è diviso in tre moduli, più le rotte (`app/routes/soccida.py`, sul blueprint dell'allevamento):

| Modulo | Cosa fa | Si tocca quando |
|---|---|---|
| `services/soccida.py` | Il calcolo: funzioni pure, nessun database, nessun import dall'app | Cambia una regola del contratto o della stima |
| `services/soccida_dati.py` | Legge il gestionale e prepara `Contratto`, `Situazione`, `Scenario` | Cambia da dove arriva un dato |
| `services/soccida_scheda.py` | Trasforma dati e risultati in quello che la scheda mostra | Cambia cosa si vede nella scheda |

`tests/test_soccida.py` confronta il calcolo con l'Excel dei cicli 1–6 e con la prima stima del ciclo 05/2026;
si lancia senza Flask: `python3 -m unittest discover -s tests`.

#### Impostazioni allevamento (`/allevamento/impostazioni`, solo admin)
- Apertura/chiusura ciclo.
- Curva di accrescimento: ha una pagina sua (`/allevamento/curva-accrescimento`, collegata da Impostazioni).
  È la curva del PC dell'impianto (oggi n. 2 «RICETTA VERONESI LC»): punti età (giorni) → peso vivo (kg) → razione
  (kg di mangime al giorno per capo). **«Aggiorna dal PC»** legge in sola lettura la curva usata dalla maggior parte
  dei box con capi (`CurveNEW.DB`, `curvepuntoNEW.db`, `BOX.DB`), mostra i punti diversi e la sostituisce solo dopo
  conferma. Per ogni scaglione, dal punto prima: accrescimento in g/giorno, aumento della razione in g/giorno, mangime
  per capo (razione media × giorni) e indice sul peso vivo; più mangime e indice dall'ingresso. Due grafici.
  L'età del censimento è la posizione sulla curva (si scrive il peso, l'età si ricava): le età dei box non si leggono
  dal PC. **Censimenti contro la curva teorica** (ciclo attivo, 3.1.2): età e peso teorici (età all'arrivo + giorni
  passati, peso della curva a quell'età) contro età e peso del censimento, per gruppi di box arrivati insieme, in giorni
  e kg (+ avanti, − indietro). In cima la riga **«Oggi»**: ultimo censimento + aggiornamenti (gli stessi numeri della
  stima del Censimento), con l'età da scrivere sul PC, la razione con l'età teorica e con quella aggiornata e il
  mangime in più fino all'ultimo carico previsto (Impostazioni Soccida). Grafico del peso medio: curva teorica,
  censimenti, oggi e camion al macello, per tutti o per gruppo. Arrivo di un box: entrata con il peso; altrimenti
  spostamento interno registrato da box già arrivati (età media pesata); altrimenti primo censimento del box (*). La razione per ora si mostra soltanto; in produzione la colonna è NOT NULL (modulo v1), quindi i punti nuovi
  la richiedono. Calcolo in `services/allevamento_curva.py`, prove in `tests/test_curva.py`; piano e ragionamento in
  `docs/piano-curva-accrescimento.md`.
- Medicinali (ml/kg, giorni di somministrazione e sospensione).
- Scorte: capacità silos, soglia di riordino (in pasti, così segue l'aumento dei consumi), quantità per ordine,
  soglia di scarto siero, orari dei 3 pasti.
- Avvisi giornalieri: orario (default 07:00) del messaggio con i trattamenti da ripetere nel giorno
  (`app/services/allevamento_avvisi.py`, nessun messaggio se non ce ne sono).
- Impianto di alimentazione: modalità del collegamento, indirizzo del PC, chiave, prova (vedi sotto).

#### Modelli dati (`app/models.py`)

| Modello | Tabella | Descrizione |
|---|---|---|
| `Ciclo` | `cicli_v2` | Periodo produttivo |
| `Censimento` / `CensimentoBox` | `censimenti` / `censimento_box` | Censimento per box, immutabile |
| `CurvaAccrescimento` | `curva_accrescimento` | Punti età → peso (per interpolare) → razione al giorno |
| `EventoMortalita` | `eventi_mortalita` | Morti per box, con le 3 azioni successive |
| `Spostamento` | `spostamenti_animali` | Entrata/uscita/interno, categoria uscita, peso, bolla |
| `SpeditoreSiero` | `speditori_siero` | Anagrafica speditori (azienda, indirizzo, tipo siero, note) |
| `ConsegnaSiero` | `consegne_siero` | Carichi di siero, con `speditore_id` e chiusura del carico |
| `ConsegnaMangime` | `consegne_mangime` | Consegne di mangime |
| `CalibrazioneGiacenza` | `calibrazioni_giacenza` | Ricalibrazioni manuali della giacenza mangime |
| `UsoPasto` | `uso_pasti` | Consumo per pasto/linea, reale o stimato; `fonte` = `impianto` se letto dal PC di alimentazione |
| `RazioneBox` | `razioni_box_v2` | % razione per box e giorno, reale o stimata |
| `Medicinale` | `medicinali` | Farmaci disponibili |
| `Trattamento` / `Somministrazione` | `trattamenti` / `somministrazioni` | Corso di cura (un medicinale; `gruppo` = medicinali dati insieme allo stesso animale, `colore` + `segno` = marcatore, `deceduto`) e singole dosi |
| `ImpiantoControllo` | `impianto_controlli` | Controlli periodici dell'impianto (raggiungibile, stato, orologio, orari) |
| `ImpiantoLinea` | `impianto_letture_linee` | Quantitativi letti per pasto e linea: proposta → approvata/scartata, o registrata |
| `ImpiantoEvento` | `impianto_eventi` | Eventi dei pasti e anomalie, con la fotografia dello schermo |

#### Servizi (`app/services/`)

| File | Contenuto |
|---|---|
| `allevamento_scorte.py` | Giacenze mangime/siero, curva di accrescimento (`peso_da_giorni`, `giorni_da_peso`), `pasto_completo`, stime di esaurimento e spazio per il carico, ricalibrazioni, scarto dei carichi di siero |
| `allevamento_pasti.py` | Registrazione pasti, stime dei pasti mancanti, calcolo % siero |
| `allevamento_bot.py` | Bot Telegram dell'allevamento |
| `allevamento_analisi.py` | Dati giornalieri per la pagina Analisi (capi, età, pasti, entrate, uscite, morti) |
| `allevamento_siero_schede.py` | Schede Brix e sostituzione di Alimentazione (valore attuale e 15 giorni) |
| `allevamento_trattamenti.py` | Più medicinali per animale, marcatore (colore + segno), dosi da ripetere per animale |
| `allevamento_avvisi.py` | Avviso del mattino con i trattamenti da ripetere |
| `impianto/` | Collegamento all'impianto di alimentazione (vedi sotto) |

---

### Impianto di alimentazione (collegamento al PC, dalla 2.0)

L'impianto di alimentazione (software **EM2000**, su un PC Linux) prepara e distribuisce i pasti. Il gestionale può
collegarsi al PC **in sola lettura**: fotografa lo schermo, ne legge i valori e segue i pasti. Sul PC non viene
scritto niente e non resta nessun file (la fotografia viaggia compressa sulla connessione SSH).

**Tre modalità** (Impostazioni allevamento → *Impianto di alimentazione*):

| Modalità | Cosa fa |
|---|---|
| **Manuale** (default) | Nessuna connessione al PC: il gestionale funziona come senza impianto collegato. Per le aziende che non hanno il collegamento |
| **Automatico con verifica** | Sorveglianza completa e messaggi, ma i consumi letti sono *proposte* da approvare o scartare in Alimentazione |
| **Automatico** | I consumi letti entrano direttamente come dati reali (`fonte = impianto`). Un pasto già inserito a mano non viene toccato |

**Cosa fa il servizio** (`app/services/impianto/servizio.py`, container `impianto`):
- *Controllo periodico* (default ogni 60 minuti, 5 se il PC non risponde): fotografia dello schermo e orari dei pasti
  impostati sull'impianto, salvati in `impianto_controlli`. Tra un controllo e l'altro rilegge ogni 10 minuti solo
  gli orari, il Brix del siero e la % del siero nelle ricette: un pasto anticipato viene seguito dall'inizio e un
  cambio di Brix o sostituzione viene segnalato. Riepilogo giornaliero, impianto non raggiungibile (dopo 3
  tentativi) e di nuovo raggiungibile, orologio del PC spostato.
- *Aggiorna dal PC*: pulsante in Alimentazione e nelle impostazioni dell'impianto, e nel bot Telegram: il servizio
  rilegge subito schermata, orari, Brix e ricette e risponde nel gruppo entro un minuto. Se il servizio riparte a
  pasto in corso lo segue senza mandare di nuovo «iniziato» né gli avvisi già inviati.
- *Schermata*: EM2000 va lasciato su «Situazione impianto» (controllata anche dal controllo leggero ogni 10 minuti).
  Se non c'è e manca meno di un'ora a un pasto: **promemoria ogni 10 minuti** («il pasto delle X NON verrà
  registrato»), un avviso all'ora del pasto e, a pasto in corso, ogni 10 minuti finché non torna.
  Se è altrove arriva un avviso con la fotografia che dice dove: Menu principale (dal titolo grande), una pagina di
  gestione riconosciuta dal **titolo della finestra** («Modifica orari distribuzione», «Visualizza dati box»,
  «Modifica dati ricette»…; per un titolo nuovo «un'altra pagina»), oppure la schermata «Situazione impianto» con il
  contenuto **scorso fuori posizione** (titolo giusto ma niente leggibile). I controlli diventano ogni 5 minuti e,
  appena torna giusta, arriva una conferma con la foto; se ricapita lo stesso giorno si riavvisa.
- *Orari dei pasti*: con il collegamento attivo quelli del gestionale sono gli orari impostati sul PC (il servizio li
  copia a ogni controllo; in Impostazioni allevamento sono in sola lettura; con un numero di pasti diverso da 3 non si
  cambia niente e lo si dice). Un pasto spostato a ridosso e trovato dal controllo dei 10 minuti ancora sulla linea 1
  in preparazione vale come inizio vero («Pasto iniziato» e orario effettivo); un pasto avanzato trovato dopo un
  riavvio viene seguito senza «iniziato».
- *Pasto*: da qualche minuto prima dell'orario (convertito in ora reale con lo scarto dell'orologio del PC) una
  fotografia ogni 60 secondi finché l'impianto torna in attesa. Fine di ogni linea: i quantitativi letti più volte
  uguali (dalla miscelazione in poi, solo se acqua + siero + farina = totale) diventano la lettura della linea.
  Messaggi: inizio pasto, per ogni linea fine del carico dei componenti (inizio miscelazione) e «tra 1 minuto
  riempimento dei tubi» (durata della miscelazione dalla ricetta, Ricette.DB; foto ogni 20 s durante il carico per
  cogliere l'inizio; disattivabili con «Messaggi dei pasti: essenziali»), fine di ogni linea con i quantitativi,
  riepilogo. Siero sotto 0,15 q su una linea = non erogato (residuo a cisterna vuota), registrato nell'acqua e mai
  attribuito a un carico. **Tutti i messaggi dell'impianto**
  vanno nel gruppo scelto nelle impostazioni (default *allevamento*).
- *Avvisi*: pasto non partito, orari dei pasti cambiati o pasto saltato, cisterna del siero o silos **finiti ora**
  (con orario e quantità: solo se hanno dato una parte vera della dose, non i pochi kg che pompa e coclea tirano
  quando sono già vuote), **di nuovo in uso** quando tornano a dare la dose piena; finché restano vuoti **ancora
  vuoto** una volta al giorno; silos **saltato da EM2000** (coclea a 0) (EM2000 ricorda la sostituzione e non riprova
  la coclea finché non finiscono gli altri silos, quindi una coclea a 0 non vuol dire silos vuoto); **dosaggio di siero o
  farina inferiore al previsto** solo se mancano almeno 0,5 q e non c'è una riga SOS (con la riga SOS il componente è
  finito davvero; senza SOS e con poca differenza è solo l'errore di stima del «volo», cioè di quanto cade dopo la
  chiusura); fase bloccata, stato mai visto, **lettura incompleta** (una schermata riconosciuta in cui qualcosa non si
  legge: va insegnata al lettore); cambi di Brix, di % del siero e del **rapporto di diluizione** delle ricette. Le
  anomalie arrivano con la fotografia.
- *Orario effettivo*: per ogni pasto letto viene registrato l'orario effettivo (inizio della linea 1, o l'inizio del
  pasto se la linea 1 non si è letta). Serve ad attribuire il siero al carico giusto anche quando gli orari standard
  cambiano dopo (seguono quelli del PC). Se l'orario del pasto in corso non si legge sullo schermo si usa l'orario
  del PC appena passato (ORARI.DB), invece di scartare le letture.
- *Ricetta in uso*: letta dal **nome scritto sullo schermo** sotto la linea (es. «ricetta 2 siero»), non dalle righe
  della tabella (con il siero finito la riga SIERO scorre fuori e le righe rimaste sembrano un'altra ricetta); da
  Ricette.DB durata della miscelazione e rapporto di diluizione, salvati anche con ogni linea letta
  (`impianto_letture_linee.ricetta/rapporto`). Nome illeggibile = non si cambia l'ultimo valore.
- *Linee non lette e recupero* (`services/impianto/recupero.py`): una linea non letta (schermata sbagliata, tabella
  illeggibile, linea **saltata**, cioè mai vista perché lo schermo è passato per esempio dalla linea 1 alla 3) resta
  gialla e viene **recuperata dai consumi per box** che EM2000 salva in `STORICI/CONSUM/CONS-GIO.CSV` (a mezzanotte e
  quando l'operatore apre le giacenze; ogni fotografia è il consumo dalla precedente): consumo dei box della linea
  meno gli altri pasti della linea nello stesso intervallo, corretto con il rapporto consumo/dosato misurato sulle
  altre linee (~0,99: residui in vasca e tubi). Solo in automatico, ultimi 3 giorni, nessun pasto a cavallo di una
  fotografia e un risultato simile a un pasto vero; messaggio ♻️ nel gruppo. Dalla 3.7.6, se nello stesso intervallo
  mancano più pasti della linea (collegamento caduto per mezza giornata) il consumo si divide tra loro in proporzione
  alle stime: il totale, e quindi la giacenza, è esatto, la divisione tra i pasti approssimata. Un pasto letto a cavallo
  di una fotografia si conta tutto da una parte se dall'altra la linea non ha mangiato (o ha mangiato proprio quello).
  Dalla 3.7.7 il recupero non si fa negli intervalli in cui EM2000 è ripartito (riavvio del PC o errore di Wine, dal
  registro `exe/log_versioni.txt`): i consumi per box possono essere incompleti (12/12: pasto distribuito ma non
  registrato). Le linee restano gialle, contano con la stima, e arriva un solo avviso ⚠️ «Linee da controllare».
- *Sostituto del siero* (`COMPOSOST.DB`, finestra «Sostituzione mangimi» di EM2000): quando il siero manca il PC lo
  sostituisce con acqua + una % di farina in peso (es. 95% + 5%). Se quella farina è più di mezzo punto lontana dal
  Brix del siero, avviso al cambio (e nel riepilogo del mattino), perché senza siero i suini ricevono meno (o più)
  secco; nel messaggio «cisterna ancora vuota» dal secondo pasto senza siero il consiglio di passare alla RICETTA 1 o
  correggere il sostituto.

**Come si legge lo schermo** (`app/services/impianto/em2000/schermo.py`): il carattere di EM2000 è una bitmap
fissa, quindi ogni carattere si riconosce per confronto esatto con un campionario (`em2000/campionario.json`); le
frasi di stato in grassetto, dove le lettere si toccano, si riconoscono intere (anche quelle brevi tra una fase e
l'altra: «PREPARA BOX», «PREPARA SOSTITUTO», «RITARDO DISTRIBUZIONE ACQUA», «CHIUSURA VALVOLA FINALE»…; una seconda
riga di stato vuota per un istante è un passaggio, non uno stato sconosciuto). I titoli delle pagine di EM2000 mai
insegnate si leggono lettera per lettera con le lettere imparate dagli altri titoli. La tabella della ricetta si legge
riga per riga dal nome (ACQUA, SIERO, COCLEA n, TOTALI RICETTA). Con molte righe gli arrotondamenti si sommano: lo
scarto ammesso tra righe e totale cresce con il numero di righe (13/10: 7 righe, 0,012 q). Se la tabella è scorsa e
con tante righe SOS (01/11: 9 righe) «TOTALI RICETTA» finisce sotto il bordo della finestra: se si vedono la riga 1 e i
trattini che chiudono la ricetta, il totale è la somma delle righe. Se
la prima riga «1 ACQUA PRE» non si vede, la si ricostruisce dal totale (con più righe nascoste no: la linea si recupera
dai consumi per box). Quando un componente finisce durante il dosaggio,
EM2000 aggiunge righe **SOS** che lo sostituiscono: siero finito → acqua (la parte acqua del siero) + farina (la sua
sostanza secca); silos finito → un'altra coclea (coclea 1 = silos A, 2 = B, 3 = C). Ogni riga SOS sostituisce la
riga più vicina sopra di lei che non ha dato tutta la dose, anche se è a sua volta una SOS (catena coclea 1 →
coclea 3 → coclea 2 quando finisce anche il silos della coclea 3). Il teorico viene solo dalle righe della ricetta, il reale da tutte le righe
di quel materiale.

**Insegnare una schermata nuova**: salvare la schermata (PNG), aggiungere in `scripts/em2000_addestra.py` i testi
che contiene e rilanciare lo script. Se un testo non si allinea ai caratteri trovati il campionario non viene
salvato.

**Configurazione del collegamento**
1. Il PC dell'impianto e il server devono essere sulla stessa rete privata (es. ZeroTier). Sul server, con `ufw`,
   va aperta la porta UDP di ZeroTier (`sudo ufw allow 9993/udp`), altrimenti il server non comunica con gli altri
   nodi della rete.
2. Chiave SSH: da Impostazioni (*Crea la chiave*) oppure con `ssh-keygen -t ed25519 -f data/impianto/chiave`.
   La chiave privata resta in `data/impianto/` (mai nel repository).
3. Sul PC, nel file `~/.ssh/authorized_keys` dell'utente con cui ci si collega, una riga con la chiave pubblica,
   limitata all'indirizzo del server e senza tunnel:
   ```
   from="<IP del server nella rete privata>",no-port-forwarding,no-X11-forwarding,no-agent-forwarding ssh-ed25519 AAAA… gestionale
   ```
   Per togliere l'accesso basta cancellare la riga.
4. In Impostazioni: indirizzo e utente del PC, modalità, poi **Prova ora** (si collega anche in Manuale, solo su
   richiesta). La chiave dell'host del PC viene memorizzata in `data/impianto/known_hosts` al primo collegamento.
5. Docker: la rete dei container ha MTU 1280 (`docker-compose.yml`), perché sulla rete ZeroTier pacchetti più grandi
   si perdono e la fotografia dello schermo non arriva.

Stato che il servizio ricorda nelle impostazioni (`settings`): `impianto_vuoto_siero` e `impianto_vuoto_silos_<n>`
(da quando la cisterna o un silos sono vuoti). Fotografie delle anomalie in `data/impianto/anomalie/`.

| File | Contenuto |
|---|---|
| `services/impianto/__init__.py` | Impostazioni, modalità, creazione del lettore, chiave |
| `services/impianto/base.py` | Modalità, fasi del pasto, `LetturaSchermo` (righe, sostituzioni, problemi di lettura) |
| `services/impianto/em2000/` | Lettore EM2000: SSH (paramiko), fotografia, lettura dello schermo, tabelle Paradox (orari) |
| `services/impianto/pasto.py` | `TracciaPasto`: segue il pasto lettura per lettura ed emette gli eventi |
| `services/impianto/registrazione.py` | Dalle letture ai consumi del gestionale (proposte, registrazione, orario effettivo) |
| `services/impianto/recupero.py` | Recupero delle linee non lette dai consumi per box del PC (CONS-GIO.CSV) |
| `services/impianto/em2000/registro.py` | Avvii di EM2000 dal registro delle versioni (blocco del recupero) |
| `services/impianto/servizio.py` | Il servizio: controlli, pasti, messaggi, anomalie |
| `routes/impianto.py` | Impostazioni, chiave, prova, fotografie, approvazione/scarto delle letture |

---

### Prodotti (modulo, tema oro – dalla 3.4)

Ricettario, libro dei lotti ed etichette dei prodotti trasformati (confetture, mostarde, conserve, pasta
ripiena, salumi…), pensato per i controlli NAS/ATS: per ogni lotto si registrano gli ingredienti usati con
fornitore e lotto del fornitore (rintracciabilità «un passo indietro», Reg. CE 178/2002) e si stampano le
etichette (Reg. UE 1169/2011). È un modulo a sé (`app/moduli/prodotti/`, database `data/prodotti.db`):
mappa dei file in `app/moduli/prodotti/LEGGIMI.md`, piano e decisioni in `docs/piano-prodotti.md`.
Accesso: sezione **Prodotti** in Impostazioni → utenti; il consulente vede ma non modifica.

| Pagina | Cosa si fa |
|---|---|
| **Panoramica** | pulsante grande «Nuovo lotto», prodotti fatti di recente da rifare con un tocco, ultimi lotti, avvisi |
| **Libro lotti** | elenco con filtri (periodo, prodotto, stato, codice) e stato della tracciabilità; **PDF per il controllo** ed Excel |
| **Scheda lotto** | confezioni, ingredienti e provenienza, testo in etichetta, **etichette per confezione** (anteprima, PDF da stampare, archivio), storico delle correzioni, stato (esaurito / ritirato / annullato con motivo); l'admin può eliminare il lotto |
| **Catalogo** | prodotti **generici** con i dati di etichetta (nome, denominazione, scadenza, conservazione, tracce, produttore); l'admin elimina un prodotto senza lotti |
| **Ricettario** | ricette con versioni e **contenitori compatibili** (con peso proprio o sgocciolato); editor con elenco ingredienti di legge in anteprima; PDF ed Excel |
| **Contenitori** | vasetti, bottiglie, buste, sacchetti: peso standard e fogli di etichette adatti (con quello proposto) |
| **Materie prime** | ingredienti con nome in etichetta, allergeni, fornitore abituale o produzione propria |
| **Richiamo** | dato un lotto di materia prima (o un fornitore), i lotti di prodotto che lo contengono; ritiro in blocco; PDF |
| **Formati e stili** | fogli A4 pretagliati, foglio di calibrazione della stampante, stile delle etichette, piede |

**Nuovo lotto** (finestra in 3 passi, comoda anche dal telefono): 1) il prodotto; 2) data, ricetta e
**confezioni** (es. 40 vasetti da 150 g e 12 da 300 g: uno stesso lotto può andare in più contenitori, tra
quelli compatibili con la ricetta): codice (`L` + GGMMAA + `-SIGLA`, es. `L241126-ZUC`; `-2` se nello stesso
giorno c'è già) e scadenza sono calcolati, le quantità scalate sui kg totali (resa in kg della ricetta),
fornitore e lotto del fornitore **ripresi dall'ultimo lotto** (icona ✨ da ricontrollare); 3) elenco
ingredienti in etichetta (automatico, modificabile per il lotto).

**Regole del registro** (garantite dal database, `schema.py`): i lotti e le etichette stampate non si
cancellano, tranne quando l'**amministratore** elimina un lotto (con motivo: lo storico ne conserva la copia);
le correzioni ai lotti sono permesse ma finiscono nello **storico** con chi e quando; una ricetta usata in un
lotto non cambia più (salvando si crea una nuova versione; i contenitori compatibili invece si cambiano). Il
lotto conserva una copia dei dati di etichetta e delle confezioni del momento.

**Etichette**: generate in PDF con WeasyPrint dallo stile attivo (`templates/prodotti/etichette/stili/`),
che si sceglie in «Formati e stili»:
- `base-2026`: sfondo bianco, poco toner;
- `classico-giallo`: le etichette storiche con sfondo crema e Yeseva One.

Il testo si adatta da solo all'etichetta (ingrandisce o riduce). Compare un avviso se scende sotto il corpo
minimo di legge, cioè un'altezza della x di 1,2 mm: circa 6,5 pt con Fira Sans e 6,8 pt con Yeseva One (ogni
stile lo dichiara in `stile.json`). Velocità:
- l'etichetta si impagina una volta sola e poi si copia in tutte le posizioni del foglio con pypdf, quindi 60
  confezioni richiedono circa 2 s;
- il logo è un PNG (`static/img/logo-etichette.png`);
- WeasyPrint disegna una cosa alla volta (lucchetto), perché non regge due disegni insieme. Sulle
etichette piccole si può stampare **fronte e retro** (due etichette per confezione). I **salumi** si etichettano «piegata sul cordino»: un'etichetta del foglio Grande si piega a metà sul cordino e si incolla su sé stessa. Fronte nella metà sinistra e retro nella destra, ruotati con il lato alto verso la piega, così appesa si legge dritta da tutte e due le parti (ogni faccia 67,7×49,5 mm). Stampare sempre in
dimensione reale (100%). Ogni stampa è archiviata (`data/prodotti/etichette/AAAA/`, con impronta sha256).
Uno stile nuovo si crea copiando la cartella dello stile (vedi il suo `LEGGIMI.md`) e si prova con
`scripts/prova_stile_etichette.py`.

**Catalogo iniziale**: `scripts/importa_etichette.py` legge le etichette storiche e prepara la bozza
`docs/import/catalogo-etichette.json`; dopo il rilascio si carica con
`docker compose exec web python scripts/importa_etichette.py carica docs/import/catalogo-etichette.json /app/data/prodotti.db`
(prodotti e materie prime arrivano «da ricontrollare»; le ricette con le quantità si inseriscono a mano).

## Bot Telegram

Due usi dello stesso bot (`TELEGRAM_BOT_TOKEN`), su tre gruppi Telegram (allevamento, finanza, notifiche di sistema):

1. **Notifiche** (`app/services/telegram_bot.py`, `send_telegram_message(testo, canale=...)`), inviate a gruppi dedicati:
   - canale `finanza` → `TELEGRAM_CHAT_ID` (gruppo *Finanza*): ogni mattina un solo messaggio con scadenze dei
     prossimi 7 giorni, fatture scadute, movimenti da riconciliare ed estratto conto vecchio (rimanda al Controllo di
     fine mese); esito degli import, sincronizzazione cassa, fatture importate da email; le domande sulle spese
     Amazon da descrivere (pulsanti delle categorie: sono gli unici pulsanti a cui il bot risponde in questo gruppo,
     insieme alle risposte ai suoi messaggi);
   - canale `sistema` → `TELEGRAM_SISTEMA_CHAT_ID` (gruppo *Notifiche sistema*): backup e notifiche tecniche del server,
     compreso il messaggio **a ogni avvio** del gestionale (`services/avvio.py`): versione, modalità dell'impianto e
     perché è ripartito (aggiornamento, server riacceso da pochi minuti, oppure servizio riavviato);
   - canale `allevamento` → `TELEGRAM_GROUP_ID` (gruppo dell'allevamento): tutti i messaggi dell'impianto di
     alimentazione (pasti, silos, siero, stato, anomalie con la fotografia dello schermo, `send_telegram_foto`) e
     ogni mattina i trattamenti da ripetere.
   Nei gruppi delle notifiche il bot non risponde ai comandi e ignora i messaggi (tranne le spese da descrivere).
2. **Bot allevamento** (`app/services/allevamento_bot.py`), avviato in un thread all'avvio dell'app. Menu a
   pulsanti con percorsi guidati:
   - 📋 Censimento, 🍽️ Registra consumo (linea → pasto → mangime → siero → acqua), 💀 Registra morte,
     🔄 Spostamento, 🚚 Consegna siero (quintali → % s.s. → speditore tra quelli in anagrafica → foto bolla),
     🌾 Consegna mangime, 💊 Trattamenti (da fare oggi / nuovo), 📊 Stato ciclo.
   - Comandi: `/start` e `/menu` (menu principale), `/cancel` (annulla), `/skip` per i campi facoltativi.
   - Gli speditori nuovi si creano dal web; il bot propone solo quelli esistenti.

**Accesso e uso nel gruppo aziendale.** Con `TELEGRAM_GROUP_ID` impostato, il bot risponde solo nel gruppo
aziendale e, in chat privata, solo a chi è membro di quel gruppo (verifica ricontrollata al massimo ogni 10 minuti):
per dare o togliere l'accesso a un collega basta aggiungerlo o toglierlo dal gruppo. Messaggi da altri gruppi o
da estranei vengono ignorati e registrati nel log. Nel gruppo ogni collega ha il proprio percorso separato; chi
preme i pulsanti del menu aperto da un altro riceve l'avviso "Questo menu è di …". Se Telegram trasforma il
gruppo in supergruppo (cambia ID) il bot segue il nuovo ID e chiede nel log di aggiornare `.env`.

Configurazione su BotFather per l'uso nel gruppo: `/setprivacy` → **Disable** (altrimenti nel gruppo il bot non
riceve i numeri scritti come risposta; dopo la modifica va tolto e riaggiunto al gruppo) e, una volta aggiunto,
`/setjoingroups` → **Disable** (nessuno può aggiungerlo ad altri gruppi). Per trovare l'ID del gruppo: lasciare
vuoto `TELEGRAM_GROUP_ID`, scrivere `/menu` nel gruppo e leggere l'ID nel log (`Bot Telegram: messaggio dal gruppo …`).

Il bot è un'unica `ConversationHandler`: ogni flusso deve tornare allo stato `MAIN_MENU`, altrimenti i pulsanti
del menu smettono di rispondere dopo la conferma.

---

## Funzionalità trasversali

- **Esportazione CSV** per il commercialista.
- **Stato del server** (Impostazioni → Server, solo admin, dalla 3.2): barra del disco divisa per voce (foto delle
  bolle, fatture ricevute ed emesse, allegati, database, copie prima dei rilasci, backup, Docker, ordini, Postiz, log,
  sistema, libero), barra della memoria per programma, carico, crescita al mese e stima di quando il disco sarebbe
  pieno, avvisi (disco oltre l'85%, memoria quasi finita, cache di Docker da pulire). Le cartelle del gestionale le
  misura l'app; Docker, memoria dei container e gli altri servizi arrivano da `scripts/stato_server.py`, che gira
  sulla VPS con cron ogni 15 minuti e scrive `data/stato_server.json` e `data/stato_server_storia.json` (un punto al
  giorno). Lo script fa solo letture. Installazione, una volta sola, sulla VPS (`crontab -e`):

  ```
  */15 * * * * /usr/bin/python3 /home/andrea/cabianca-gestionale/scripts/stato_server.py >/dev/null 2>&1
  ```

  Senza lo script (o con dati più vecchi di un'ora) il riquadro mostra solo quello che l'app vede da sola, e il resto
  finisce in «Sistema e altro». Calcoli in `app/services/stato_server.py`, prove in `tests/test_stato_server.py`.
- **Allegati e foto** in `app/static/uploads/` (volume persistente), max 16 MB per upload.
- **PWA**: installabile su smartphone.
- **Multi-utente** con ruoli e accesso per sezione.
- **Log**: il logger `httpx` è a livello WARNING perché a INFO scriverebbe nei log l'URL delle chiamate a
  Telegram, che contiene il token del bot.

---

## Utenti, ruoli e accesso alle sezioni

| Ruolo | Permessi |
|---|---|
| `admin` | Tutto: impostazioni, utenti, backup, modifiche/eliminazioni di registrazioni già fatte |
| `operatore` | Lettura e inserimento (`write_required`) |
| `consulente` | Sola lettura |

Ogni utente ha un campo `sections` (JSON, es. `["finanza", "allevamento"]`) con le sezioni accessibili; l'admin
le vede tutte. Il controllo è il decorator `section_required`, registrato come `before_request` su ogni blueprint
di sezione. L'utente admin iniziale viene creato al primo avvio da `ADMIN_USERNAME` / `ADMIN_PASSWORD`; gli altri
si gestiscono da **Impostazioni → Utenti**.

---

## Attività pianificate

APScheduler gira nel container `servizi` (dalla 3.4.0; prima nel processo del sito), fuso `Europe/Rome`:

| Orario | Job | Note |
|---|---|---|
| configurabile (default 02:00) | Backup | Rispetta la frequenza in giorni impostata |
| 03:00 | Generazione spese ricorrenti | |
| 04:00 | Sincronizzazione registratore di cassa | Solo se configurato 4CloudOffice |
| 08:00 | Notifica scadenze su Telegram | |
| configurabile (default 07:00) | Trattamenti da ripetere nel giorno (gruppo allevamento) | Controllato ogni minuto, inviato una volta al giorno |
| 08:30, 14:30, 20:30 | Recupero fatture SDI da email (IMAP) | Solo se configurato IMAP |
| 7:10–22:40, ogni 30 minuti | Ordini Amazon dalle mail, abbinamento agli addebiti, domande sul bot Telegram | Solo se configurato IMAP |
| 08:35, 14:35, 20:35 | Fatture emesse da email (OCR) e abbinamento ai bonifici | Solo se configurati IMAP e `FATTURE_EMESSE_MITTENTE` |
| 08:45 | Fatture di siero nuove: lettura delle righe, abbinamento alle consegne, riepilogo su Telegram | Fornitori da Impostazioni Soccida |
| 08:50 | Stato del server: avviso sul canale sistema se il disco supera l'85% o la memoria è quasi finita | Niente messaggio se va tutto bene |

---

## Backup e ripristino

- Il job (container `servizi`) salva **tutti i database** di `data/` (`gestionale.db`, `prodotti.db` e quelli dei
  moduli futuri) in `backups/<database>_backup_AAAAMMGG_HHMMSS.db`, li controlla con `PRAGMA integrity_check`, li
  invia come allegati all'indirizzo configurato (SMTP, fino a 20 MB in totale) e manda un messaggio Telegram
  "Backup completato" (o "⚠️ Backup con problemi").
- **Conservazione**: gli ultimi 7 backup e il primo di ogni mese per 12 mesi (il libro lotti è un registro di legge).
- La **domenica** archivia anche i PDF delle etichette dei lotti (`data/prodotti/etichette`) in
  `backups/etichette_backup_*.tar.gz`.
- Dalla 3.3.3 i database sono in **modalità WAL** (`app/utils/sqlite.py`): accanto al `.db` ci sono i file `-wal` e
  `-shm` e **il database non si copia più con `cp`**: le copie si fanno con l'API di backup di sqlite3
  (`app/services/backup_sqlite.py`), che usano sia il backup sia `scripts/deploy.sh`.
- Orario, **frequenza in giorni** e destinatario email si impostano da **Impostazioni → Backup**. Con una frequenza
  maggiore di 1, nelle notti intermedie il log riporta `Backup saltato: eseguito di recente secondo la frequenza
  configurata`: è il comportamento previsto, non un errore.
- Da **Impostazioni → Backup** l'admin può lanciare subito un backup o ripristinare uno dei file
  `gestionale_backup_*` in `backups/`. Il ripristino usa l'API di sqlite3 (copiare il file sopra il database
  aperto, con il WAL, lo corromperebbe) e prima salva lo stato attuale in `backups/gestionale_pre-ripristino_*.db`.
- `scripts/deploy.sh` fa da solo una copia di tutti i database in `backups/pre-deploy_<data>/` prima di ogni deploy.

---

## Sicurezza

**Server (VPS)**
- **fail2ban** sul servizio SSH (`/etc/fail2ban/jail.local`): 5 tentativi falliti in 10 minuti → ban di 1 ora,
  che cresce per chi ritorna fino a 1 settimana. `ignoreip` contiene localhost, l'IP della sede e la rete
  ZeroTier, per non bloccare gli accessi legittimi. Stato: `sudo fail2ban-client status sshd`;
  sbloccare un IP: `sudo fail2ban-client set sshd unbanip <ip>`.
- Login di root via SSH disattivato; accesso con chiave (il login con password è ancora attivo, protetto da fail2ban).
- Aggiornamenti di sicurezza automatici (`unattended-upgrades`).
- `ufw`: aperte solo SSH, 80, 443 e la porta UDP di ZeroTier (9993) per il collegamento all'impianto.
- **PC dell'impianto**: accesso con chiave limitata all'indirizzo del server e senza tunnel; il servizio esegue solo
  la fotografia dello schermo e la lettura di file.
- `.env` con permessi `600`.

**Caddy** (`/etc/caddy/Caddyfile`)
- HTTPS con certificati automatici e redirect da HTTP.
- Header: `Strict-Transport-Security`, `X-Content-Type-Options`, `X-Frame-Options: SAMEORIGIN`,
  `Referrer-Policy`, `Permissions-Policy`; header `Server` rimosso.
- **Log degli accessi** in `/var/log/caddy/access.log` (JSON, IP reale del client, rotazione 20 MB × 10 file,
  max 30 giorni). A differenza dei log del container, sopravvive ai deploy.
- Dopo ogni modifica: `sudo caddy validate --config /etc/caddy/Caddyfile` e `sudo systemctl reload caddy`.
  Attenzione: `validate` eseguito come root crea il file di log se manca, di proprietà di root, e il reload poi
  fallisce con `permission denied` (Caddy resta sulla configurazione precedente, il sito non si ferma):
  `sudo chown caddy:caddy /var/log/caddy/access.log`.

**Applicazione**
- Login: dopo 5 tentativi falliti in 15 minuti dallo stesso IP (o 20 sullo stesso utente da IP diversi) il login
  è bloccato per 15 minuti (HTTP 429). I tentativi falliti finiscono nel log con utente e IP. Il contatore è in
  memoria e si azzera al riavvio.
- L'IP reale arriva da Caddy tramite `X-Forwarded-For` (`ProxyFix`).
- Il parametro `next` del login accetta solo percorsi interni (niente redirect verso siti esterni).
- Cookie di sessione e "ricordami" `Secure`, `HttpOnly`, `SameSite=Lax`; "ricordami" valido 30 giorni.
- CSRF su tutti i form (Flask-WTF), password con bcrypt.
- Gli allegati in `app/static/uploads/` (foto bolle, fatture, ricevute) sono serviti solo agli utenti loggati;
  i nuovi file hanno nomi casuali.

---

## Configurazione (.env)

Il file `.env` (creato da `setup.sh`, mai committato) contiene:

| Variabile | Descrizione |
|---|---|
| `SECRET_KEY` | Chiave per le sessioni Flask |
| `DATABASE_URL` | Default `sqlite:///data/gestionale.db` |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `ADMIN_DISPLAY_NAME` | Utente admin creato al primo avvio |
| `TELEGRAM_BOT_TOKEN` | Token del bot. **Un solo server alla volta può usare il token** |
| `TELEGRAM_CHAT_ID` | Gruppo (o chat) delle notifiche finanza |
| `TELEGRAM_SISTEMA_CHAT_ID` | Gruppo delle notifiche di sistema (backup); vuoto = in `TELEGRAM_CHAT_ID` |
| `TELEGRAM_GROUP_ID` | Gruppo aziendale autorizzato a usare il bot (vuoto = nessun controllo) |
| `CLOUD_OFFICE_URL`, `CLOUD_OFFICE_USER`, `CLOUD_OFFICE_PASSWORD` | Registratore di cassa 4CloudOffice |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | Invio backup via email |
| `IMAP_HOST`, `IMAP_PORT`, `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_FOLDER`, `IMAP_SEARCH_FROM` | Recupero fatture SDI dalla casella email |
| `FATTURE_EMESSE_MITTENTE` | Indirizzo da cui arrivano le copie PDF delle fatture emesse (vuoto = funzione spenta) |
| `APP_PORT` | Porta del container (default 8080) |
| `APP_BIND` | Interfaccia su cui pubblicare la porta: `127.0.0.1` dietro reverse proxy (produzione), `0.0.0.0` (default) in LAN |
| `COOKIE_SECURE` | `1` (default): cookie solo su HTTPS. `0` solo se l'app è usata in http (LAN senza proxy), altrimenti il login non funziona |
| `APP_HOST`, `APP_DEBUG` | Opzioni di esecuzione |
| `RUOLO` | Che cosa fa il processo: `web`, `servizi`, `impianto`, `sviluppo`, `completo` (default). Impostato da `docker-compose.yml`: vedi [Moduli e ruoli dei processi](#moduli-e-ruoli-dei-processi) |
| `MODULI` | Moduli da caricare: assente o `tutti` = tutti, vuoto = nessuno, oppure elenco (`prodotti`) |
| `ATTESA_SCHEMA_SECONDI` | Quanto servizi e impianto aspettano all'avvio che il sito abbia aggiornato lo schema (default 180) |

Le impostazioni modificabili dal pannello (backup, scorte, orari pasti, soglie…) stanno invece nella tabella
`settings` del database.

---

## Installazione

Requisiti: un server Linux con Docker e Docker Compose (lo script li installa se mancano).

```bash
git clone https://github.com/corsandre/cabianca-gestionale.git
cd cabianca-gestionale
./setup.sh
```

Lo script chiede le credenziali, genera `.env` e avvia l'applicazione.

Per esporla su Internet dietro Caddy:

1. in `.env` impostare `APP_BIND=127.0.0.1`;
2. nel `Caddyfile`:
   ```
   gestionale.example.com {
       reverse_proxy localhost:8080
   }
   ```
3. sul firewall aprire solo SSH, 80 e 443.

---

## Deploy di un aggiornamento

Il codice arriva in produzione passando da GitHub. Prima del commit si aggiorna il numero in `app/version.py`
(piccole modifiche → terzo numero, gruppi di funzioni → secondo) e, per un modulo, in `app/moduli/<nome>/__init__.py`:
compaiono in fondo al menu e nei messaggi di avvio su Telegram («aggiornato dalla versione …»).

```bash
# 1. in sviluppo
git push origin master

# 2. sul server di produzione (via SSH), nella cartella del progetto
cd ~/cabianca-gestionale
scripts/deploy.sh sito      # caso normale: riavvia solo il sito (pochi secondi), bot e impianto non si fermano
scripts/deploy.sh tutto     # se cambiano bot, scheduler, servizi, impianto, dipendenze o Dockerfile
```

Lo script fa `git pull`, una copia di sicurezza di tutti i database, tiene l'immagine attuale per tornare
indietro, costruisce la nuova, riavvia e controlla `/salute`. Se con `sito` trova cambiati file usati anche
da servizi o impianto (`app/services`, `app/models.py`, `requirements.txt`, …) propone da solo `tutto`.
Dettagli e ritorno indietro: [Moduli e ruoli dei processi](#moduli-e-ruoli-dei-processi).

```bash
# 3. verifica
docker compose ps
docker compose logs web servizi impianto --tail=50
```

Dopo un deploy `tutto` è normale vedere per circa un minuto qualche `409 Conflict` del bot (nei log di
`servizi`): è la connessione della vecchia istanza che Telegram non ha ancora chiuso. Se il conflitto continua,
c'è un'altra istanza attiva con lo stesso token. Con un deploy `sito` il bot non riparte e il 409 non compare.

**Primo passaggio alla 3.4.0** (una volta sola): le immagini cambiano nome (`cabianca-gestionale:web` e
`:servizi` invece di `:latest`) e nasce il container `servizi`. Si usa `scripts/deploy.sh tutto`; poi
`docker image rm cabianca-gestionale:latest` per togliere la vecchia. Prima di quel deploy, nel `.env`
di produzione deve esserci `APP_BIND=127.0.0.1` (come oggi).

**Provare in locale senza toccare la produzione**: copiare il DB di produzione in `data/_test.db` e lanciare uno
script di prova in un container usa-e-getta, con il bot disattivato:

```bash
docker compose build web
docker compose run --rm --no-deps -e PYTHONPATH=/app -e RUOLO=sviluppo \
  -e DATABASE_URL=sqlite:////app/data/_test.db web python /app/data/_prova.py
```

Con `RUOLO=sviluppo` né lo scheduler né il bot partono. Mai usare `docker compose up` su una macchina che non
sia la produzione. Attenzione: il `.env` di sviluppo può contenere credenziali vere (Telegram, email): un backup
lanciato a mano in locale manda davvero l'email e il messaggio. I test (`tests/test_avvio_ruoli.py`) le svuotano.

Comandi utili:

```bash
docker compose logs -f web      # log in tempo reale del gestionale
docker compose logs -f servizi  # log di scheduler e bot Telegram
docker compose logs -f impianto # log del servizio dell'impianto di alimentazione
docker compose ps               # stato dei container
docker compose down             # ferma (i dati restano nei volumi)
```

---

## Moduli e ruoli dei processi

Dalla 3.4.0 il gestionale è diviso in un **nucleo** (finanza, allevamento, impianto, utenti, menu, stile) e in
**moduli** indipendenti (il primo è **Prodotti**: ricettario, libro lotti, etichette). Lo scopo è aggiornare una
parte senza fermare le altre. Piano e motivazioni: `docs/piano-prodotti.md`.

### Ruoli dei processi (`RUOLO`, file `app/ruoli.py`)

| RUOLO | dove | sito | aggiorna lo schema | scheduler + bot | moduli |
|---|---|---|---|---|---|
| `web` | container `web` | sì | **sì (unico)** | no | sì |
| `servizi` | container `servizi` (`python -m app.servizi`) | no | no | **sì** | sì |
| `impianto` | container `impianto` | no | no | no | no |
| `sviluppo` | in locale | sì | sì | no | sì |
| `completo` | default se `RUOLO` manca (installazioni vecchie) | sì | sì | sì | sì |

- Lo schema dei database lo modifica **solo il sito**. A fine aggiornamento scrive la sua versione nel setting
  `schema_nucleo`; `servizi` e `impianto` all'avvio aspettano quel valore (max `ATTESA_SCHEMA_SECONDI`).
- `sviluppo` non avvia mai il bot: due bot con lo stesso token si rubano i messaggi.
- Il sito, quando riparte da solo, manda su Telegram "🌐 Sito del gestionale – versione …" con lo stato dei moduli;
  il messaggio "🔄 Gestionale avviato" resta quello del bot (container `servizi`).
- `/salute` (senza login) restituisce versione, ruolo, database e stato dei moduli; risponde 503 se un modulo è
  spento per errore. Lo usa `scripts/deploy.sh`.

### Regole dei moduli (`app/moduli/`)

- Un modulo è un pacchetto `app/moduli/<nome>/` con codice, template, static, **database proprio**
  (`data/<nome>.db`) e **versione propria**. Si registra in `MODULI_DISPONIBILI` (`app/moduli/__init__.py`), che è
  l'unico punto di contatto con il nucleo.
- Il modulo può importare dal nucleo (`app.models.User`, `Contact`, `app.utils.decorators`, `base.html`, lo stile);
  il nucleo non importa mai il modulo; i moduli non si importano fra loro.
- Ogni modulo espone `NOME`, `VERSIONE`, `migra(app)`, `registra(app)`, `stato(app)`.
- **Migrazioni con numero di versione** (tabella `schema_versione` nel suo database), che **aggiungono soltanto**
  (niente DROP né RENAME). Prima di applicarle il modulo copia il suo database in `backups/<nome>_pre_v<N>_*.db`.
  Se trova un database più nuovo del codice (dopo un ritorno indietro) non parte.
- **Un modulo guasto non ferma il gestionale**: resta spento, l'errore è in `/salute` e arriva un avviso sul canale
  Telegram "sistema".
- `MODULI` nel `.env` sceglie quali moduli caricare (vuoto = nessuno): così un modulo si spegne senza toccare il codice.
- Commit: `prodotti 1.0.1: …` per un modulo, `3.4.1: …` per il nucleo.

### Immagini Docker e deploy

- `cabianca-gestionale:web` la costruisce `docker compose build web`; `cabianca-gestionale:servizi` (usata da
  `servizi` e `impianto`) è una copia che crea solo `scripts/deploy.sh tutto`. Così un deploy `sito` non cambia il
  codice di servizi e impianto, nemmeno se ripartono da soli.
- Prima di ogni deploy lo script salva l'immagine in uso come `:web-precedente` (e `:servizi-precedente`).
- Un modulo nuovo o aggiornato si pubblica con `scripts/deploy.sh sito`.
- Se un modulo deve aggiungere lavori programmati, quel codice gira in `servizi`: serve `deploy.sh tutto`.

### Guida rapida: sviluppi e correzioni futuri

Ricetta passo passo. Vale per Andrea e per chi riprende il codice, anche un'altra sessione di Claude.

**0. Prima di toccare il codice**
- Lavorare su un ramo: `git switch -c correzione/<cosa>` (oppure `sviluppo/<cosa>` per una funzione nuova). Su
  `master` va solo ciò che è pronto per la produzione.
- Capire dove mettere le mani:
  - **finanza, allevamento, impianto, utenti, menu** → nucleo (`app/routes`, `app/services`, `app/models.py`);
  - **ricettario, lotti, etichette** → modulo `app/moduli/prodotti/` (mappa in `app/moduli/prodotti/LEGGIMI.md`).
- Con il grafo: `graphify query "<domanda>"` (vedi `CLAUDE.md`).

**1. Provare in locale (mai con `docker compose up`)**
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt      # una volta sola
.venv/bin/python -W ignore -m unittest discover -s tests                # tutti i test (devono passare)
RUOLO=sviluppo TELEGRAM_BOT_TOKEN= SMTP_USER= IMAP_HOST= CLOUD_OFFICE_USER= \
  DATABASE_URL=sqlite:///$PWD/data/_test.db .venv/bin/flask --app app run --port 5050
```
Il `.env` locale ha credenziali vere: per questo vanno svuotate sulla riga di comando. `RUOLO=sviluppo` non avvia
il bot né lo scheduler. Per provare su dati veri si copia il DB di produzione in `data/_test.db` (comando qui sotto).

**2. Cambiare lo schema dei database**
- Nucleo: colonne nuove in `_migrate_columns` (`app/__init__.py`), tabelle nuove con il modello in `app/models.py`.
- Modulo Prodotti: **una nuova voce in fondo a `MIGRAZIONI`** in `app/moduli/prodotti/schema.py`, con il numero
  successivo. Non si modificano mai le migrazioni già rilasciate e si fa solo ADD (niente DROP o RENAME).
  Esempio: la migrazione 3 (fogli con margini).
- Aggiungere un test in `tests/test_prodotti_schema.py`.

**3. Versione e commit**
- Nucleo: `app/version.py`. Il terzo numero è per le correzioni (3.4.2), il secondo per le funzioni (3.5.0).
- Modulo: `VERSIONE` in `app/moduli/prodotti/__init__.py` (1.0.1, 1.1.0…) e la tabella delle versioni in `LEGGIMI.md`.
- Messaggio di commit: `3.4.2: …` oppure `prodotti 1.0.1: …`. Poi merge su `master` e `git push origin master`.

**4. Pubblicare** (sul server: `ssh andrea@<server>`, poi `cd ~/cabianca-gestionale`)
- Solo modulo Prodotti o pagine del sito → `scripts/deploy.sh sito`. Il sito si ferma 3–5 secondi; bot,
  scheduler e impianto non si fermano.
- Bot, scheduler, `app/services`, `app/models.py`, `requirements.txt`, `Dockerfile` → `scripts/deploy.sh tutto`.
  Lo script se ne accorge da solo e lo propone.
- Orario consigliato: quando non si sta producendo e dopo il pasto dei maiali.
- Controlli dopo il deploy:
  - `docker compose ps`: tre container `Up`;
  - `curl -s 127.0.0.1:8080/salute`;
  - `docker compose logs servizi --tail=30`: il bot è partito e non ci sono `409` dopo il primo minuto;
  - nel menu compare la versione nuova.

**5. Se qualcosa va storto** → [Tornare indietro](#tornare-indietro). In breve: `scripts/deploy.sh indietro sito`
(o `tutto`). Le copie dei DB fatte prima del deploy sono in `backups/pre-deploy_<data>/`.

**Copia dei dati veri per provare in locale** (sola lettura sul server, copia coerente anche con il WAL):
```bash
ssh andrea@<server> 'cd ~/cabianca-gestionale && docker compose exec -T web python -c "
import sqlite3; s=sqlite3.connect(\"file:/app/data/gestionale.db?mode=ro\",uri=True); t=sqlite3.connect(\"/app/backups/_copia.db\"); s.backup(t)"'
scp andrea@<server>:cabianca-gestionale/backups/_copia.db data/_test.db
```

**Cose da sapere**
- Bot e scheduler girano nel container `servizi`, il sito nel container `web`: **non condividono memoria**. Tutto
  ciò che il sito deve comunicare ai lavori programmati passa dal database (Setting). Esempio: l'orario del backup
  viene riletto ogni 5 minuti dal job `aggiorna_orario_backup`.
- I PDF delle etichette stampate sono in `data/prodotti/etichette/AAAA/` e non vanno mai cancellati (registro di
  legge). Vengono salvati ogni domenica nel backup.
- Lo stile delle etichette si aggiorna creando una cartella nuova in
  `app/moduli/prodotti/templates/prodotti/etichette/stili/` (istruzioni nel suo `LEGGIMI.md`) e scegliendola in
  «Formati e stili». La prova si fa con `scripts/prova_stile_etichette.py`.

### Tornare indietro

1. **Solo il codice** (caso normale, sicuro perché le migrazioni aggiungono soltanto):
   `scripts/deploy.sh indietro sito` (oppure `indietro tutto`).
2. **Una migrazione di un modulo ha rovinato i dati**: fermare il sito (`docker compose stop web`), copiare
   `backups/<modulo>_pre_v<N>_*.db` sopra `data/<modulo>.db`, **cancellare** `data/<modulo>.db-wal` e
   `data/<modulo>.db-shm`, poi `scripts/deploy.sh indietro sito`. Si perdono i dati inseriti dopo il deploy:
   per questo i moduli si aggiornano quando non si sta producendo.
3. **Le copie fatte prima del deploy** sono in `backups/pre-deploy_<data>/` (tutti i database).

---

## Database e migrazioni

- **SQLite** in `data/gestionale.db` (volume), in modalità WAL; i moduli hanno il loro database (`data/<modulo>.db`)
  e le loro migrazioni (vedi [Moduli e ruoli dei processi](#moduli-e-ruoli-dei-processi)).
- Le tabelle nuove del nucleo vengono create da `db.create_all(bind_key=None)` all'avvio del sito
  (`_init_db_nucleo`, solo con `RUOLO` web/sviluppo/completo).
- Le colonne aggiunte dopo il primo deploy sono nella lista `_migrate_columns` in `app/__init__.py` (`ALTER TABLE
  … ADD COLUMN`, ignorando l'errore se la colonna esiste già). Non si usa Alembic: la cartella `migrations/` è vuota.
- Le modifiche che SQLite non supporta con `ALTER TABLE` (es. togliere un vincolo `UNIQUE`) si fanno ricostruendo
  la tabella, sempre in `_init_db_nucleo()` e in modo idempotente (es. `speditori_siero`).
- Ogni migrazione deve poter girare a ogni avvio senza effetti se già applicata.

---

## Struttura del progetto

```
app/
  __init__.py          # factory create_app: ruolo, init DB e migrazioni, seed, moduli, scheduler, avvio bot
  ruoli.py             # RUOLO: cosa fa ciascun processo (web, servizi, impianto, sviluppo)
  servizi.py           # processo "servizi": scheduler + bot, senza sito
  moduli/              # registro dei moduli (__init__.py) e un pacchetto per modulo
  config.py            # configurazione da .env
  models.py            # tutti i modelli SQLAlchemy
  routes/              # un blueprint per area
    auth.py dashboard.py prima_nota.py fatture.py cassa.py movimenti.py ricorrenti.py
    banca.py anagrafica.py categorie.py analisi.py scadenzario.py controllo.py
    fatture_emesse.py impostazioni.py
    allevamento.py     # tutta la sezione Allevamento
    soccida.py         # scheda e impostazioni della soccida (rotte sul blueprint dell'allevamento)
    impianto.py        # impostazioni e letture dell'impianto di alimentazione
  services/
    sdi_parser.py sdi_importer.py email_fetcher.py pdf_parser.py   # fatture elettroniche
    cbi_parser.py reconciliation.py rules_engine.py saldo_banca.py # banca
    fatture_emesse.py fatture_emesse_ocr.py                        # fatture emesse (OCR)
    spese_carta.py spese_bot.py cassa_banca.py                     # Amazon, bot spese, cassa/banca
    cloud_office.py recurring_generator.py export.py               # cassa, ricorrenti, CSV
    backup.py telegram_bot.py                                      # backup e notifiche
    allevamento_scorte.py allevamento_pasti.py allevamento_bot.py  # allevamento
    allevamento_analisi.py allevamento_curva.py
    allevamento_conteggio.py   # struttura della stalla e conteggio dei capi per box (live_count), dalla 3.1.4
    allevamento_trattamenti.py # trattamenti, marcatori e stato di un corso di cura (stato_trattamento)
    soccida.py soccida_dati.py soccida_scheda.py                   # soccida: calcolo, raccolta dati, scheda
    siero_fatture_pdf.py siero_fatture.py                          # fatture del siero: lettura delle righe, abbinamento alle consegne
    impianto/          # collegamento all'impianto di alimentazione (servizio, lettore EM2000)
  templates/           # Jinja2, tutti estendono base.html; una cartella per sezione
    components/        # sidebar_nav.html, scorta_card.html, …
  static/
    css/style.css      # branding Ca Bianca
    js/bolla.js        # foto delle bolle: compressione e invio con nuovi tentativi (Consegne, Spostamenti, Modello 4)
    uploads/           # allegati e foto bolle (volume)
  utils/decorators.py  # role_required, admin_required, write_required, section_required
tests/                 # soccida contro l'Excel, fatture di siero, curva, numero del pasto, conteggio dei capi (python3 -m unittest discover -s tests)
docs/                  # piani (piano-3.0-soccida.md, piano-curva-accrescimento.md, piano-ottimizzazione-struttura.md); soccida-dati/: prototipo e dati di partenza
scripts/               # script di manutenzione; em2000_addestra.py costruisce il campionario dello schermo
Dockerfile  docker-compose.yml  gunicorn.conf.py  setup.sh  requirements.txt
```

---

## Convenzioni di sviluppo

- Route protette con `@login_required` (+ `@write_required` / controllo `current_user.role == "admin"` dove serve).
- Ogni form POST include `csrf_token()`.
- Dopo un POST: `flash("messaggio", "success|danger|warning")` e `redirect(url_for(...))`.
- Le modifiche di registrazioni già fatte avvengono in un modal con lo stesso layout dell'inserimento.
- Stima ≠ dato reale: i valori propagati automaticamente sono salvati con `stimato=True` e mostrati in modo
  diverso, mai ricalcolati all'indietro.
- Calcoli usati da più pagine o servizi stanno in `app/services/`, non nelle route: i servizi non importano dalle
  route (dalla 3.1.4 il conteggio dei capi è in `allevamento_conteggio.py`; le route lo reimportano con i nomi di
  sempre, `_live_count`, `_get_ciclo_attivo`). JavaScript comune a più pagine in `app/static/js/`, incluso con
  `?v={{ versione }}` così i telefoni scaricano quello nuovo a ogni rilascio.
- Colori: verde `#009d5a` (Finanza), rosa `#c2185b` (Allevamento). Font: Varela Round (testo), Yeseva One (titoli).

---

## Risoluzione problemi

| Sintomo | Causa probabile |
|---|---|
| `409 Conflict: terminated by other getUpdates request` continuo nei log | Un'altra istanza usa lo stesso token del bot: fermarla |
| Le modifiche al codice non si vedono | Serve `docker compose build --no-cache` + `up -d`, non `restart` |
| Backup non creati ogni notte | Controllare la frequenza in Impostazioni → Backup (`Backup saltato…` nei log) |
| Email del backup non arriva | Credenziali `SMTP_*` o destinatario in Impostazioni → Backup |
| Login impossibile in LAN via http | Impostare `COOKIE_SECURE=0` in `.env` |
| "Troppi tentativi falliti" al login | Blocco anti-forzatura: attendere 15 minuti o riavviare il container |
| Reload di Caddy fallito con `permission denied` sul log | `sudo chown caddy:caddy /var/log/caddy/access.log` |
| Foto bolla non caricata | Connessione instabile: la consegna è salvata, ricaricare la foto dall'icona 📷 |
| Impianto "non raggiungibile" | PC spento o rete privata giù; dal server `ping` del PC. Se il ping non passa, controllare la porta UDP di ZeroTier su `ufw` |
| Fotografia dello schermo che non arriva (timeout) | MTU della rete Docker: deve restare 1280 (`docker-compose.yml`) |
| "Lettura incompleta" su Telegram | Schermata nuova o cambiata: insegnarla con `scripts/em2000_addestra.py` |

---

## Stack tecnologico

- **Backend**: Python 3.11, Flask, SQLAlchemy, Flask-Login, Gunicorn
- **Database**: SQLite
- **Frontend**: Jinja2, Bootstrap 5.3, Bootstrap Icons, Chart.js
- **Job pianificati**: APScheduler
- **Bot**: python-telegram-bot
- **Deploy**: Docker Compose, Caddy (HTTPS)
- **Integrazioni**: SDI/FatturaPA (XML, p7m) via IMAP, 4CloudOffice, estratti conto CBI, SMTP, impianto di
  alimentazione EM2000 (SSH con paramiko, lettura dello schermo con Pillow)

## Licenza

Uso interno – Fattoria Ca Bianca

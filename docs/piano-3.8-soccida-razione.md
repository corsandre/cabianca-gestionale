# Piano 3.8.0 — Soccida: mangime e siero previsti dalla curva della razione

Proposto e sviluppato il 19/12/2026. Stato: **sviluppato e provato in locale, non ancora in produzione**.

## Il problema

A ciclo appena iniziato la scheda Soccida dava un margine sul minimo assurdo, con indice 1,49.
Il mangime che restava si stimava come «consumo di oggi × giorni che mancano»: con i suinetti
appena arrivati vuol dire circa 380 t di mangime per tutto il ciclo, mentre nei cicli passati erano
730–915 t. Lo stesso valeva per il siero: 0 oggi, quindi 0 per tutto il ciclo.

## Le decisioni di Andrea

1. La razione della curva (la stessa del PC) è la **sostanza secca dell'intero pasto**. La razione %
   del PC fa calare farina e siero nella stessa proporzione. Il **mangime si conta come 100% s.s.**
2. **Una sola percentuale media** di sostituzione s.s. con il siero per tutto il ciclo, con uno slider.
   Nella realtà la percentuale sale durante il ciclo, ma qui conta solo la media.
3. **Nessun correttivo** sulla razione: per il futuro si conta la curva al 100%. Se i suini mangiano
   meno, i pasti registrati giorno per giorno sostituiscono la stima.
4. **Prezzo del siero futuro**: sempre la media delle fatture del ciclo precedente (totale delle
   fatture / t consegnate), anche dopo la prima fattura del ciclo. Il siero consegnato e non ancora
   fatturato resta al prezzo dell'ultima fattura, come prima.
5. **Capi**: i capi entrati sono giusti. Vanno però considerati:
   - i suini che passano al codice stalla di Fattoria Ca' Bianca (Impostazioni › «Suini di Fattoria
     Ca' Bianca nel ciclo»): sono esclusi dalla carne, ma nella stima **mangiano fino all'ultimo carico**;
   - la mortalità (morti attesi al giorno, già nello scenario);
   - un **carico di scarti sugli 80 kg**: capi, peso e data nello scenario. Partono dai valori del
     ciclo precedente: lo stesso numero di capi, 80 kg, e la stessa distanza dall'inizio del ciclo.

## Come si fa il conto

Si va **a passi**, da oggi all'ultimo carico: passi di 3,5 giorni con il punto medio, spezzati dove
cambiano i capi. Lo scarto rispetto al conto giorno per giorno è sotto lo 0,1%. Per ogni passo:

```
capi in stalla = (capi oggi − morti attesi − scarti, se già partiti) × quota non ancora uscita
                 (le uscite sono regolari tra il primo e l'ultimo carico)
                 + suini di Fattoria Ca' Bianca
s.s. futura   += capi in stalla × razione della curva all'età di quel giorno × giorni del passo
```

La s.s. si divide tra mangime e siero in modo che la sostituzione **media di tutto il ciclo**
(passato reale + futuro) sia quella scelta:

```
s.s. siero passata = siero consegnato nel ciclo × % s.s.
obiettivo          = media × (mangime consumato + s.s. siero passata + s.s. futura)
s.s. siero futura  = obiettivo − s.s. siero passata   (tra 0 e la s.s. futura)
mangime futuro     = s.s. futura − s.s. siero futura
siero futuro (t)   = s.s. siero futura / % s.s. del siero
```

La % di s.s. del siero è la media delle consegne del ciclo (pesata sulle quantità). Se nel ciclo non
ce ne sono, si usa quella del ciclo precedente, altrimenti 6%. Se il siero già usato supera la media
scelta, il siero futuro va a zero e la scheda lo segnala. Se la curva non ha la razione su tutti i
punti, la stima torna al metodo di prima.

## Nella scheda

- **Scenario**: un cursore «Sostituzione media con il siero» (0–30%), con accanto la media reale fino
  a oggi, e un cursore «Carico di scarti previsto». Quest'ultimo sparisce quando un carico di scarti
  è già registrato. Tutti e due si salvano con «Salva come standard».
- **Riquadro del siero**: il margine sul minimo per ogni sostituzione media da 0 a 30%, con un clic
  per provarla, e il **prezzo di pareggio del siero**. Accanto c'è il prezzo usato.
- **Leve**: nuove leve «Razione della curva, 5%» e «Siero, 3 punti di sostituzione media».
- **Dati da aggiornare**: nuove voci «Razione della curva» (con il consumo reale degli ultimi 21
  giorni per confronto) e «Sostituzione media con il siero».
- **Il conto**: la riga del mangime futuro spiega la s.s. dalla curva e la parte che viene dal
  siero; il siero mostra t, % di s.s. e prezzo; la carne include gli scarti previsti.
- **Simulazione**: varia la razione (±5,6%), la sostituzione davvero raggiunta (±1,5 punti) e la
  s.s. del siero (±0,5 punti).
- **Impostazioni › Scenario standard**: sostituzione media, capi, peso e data degli scarti. Se un
  campo è vuoto si usa il valore del ciclo precedente.

## Verifiche

- Ciclo 05/2026 stimato dal giorno dell'arrivo: la curva prevede **914 t di s.s.** contro circa 851 t
  reali (+7%, perché i suinetti all'inizio mangiano meno della curva: la stima è prudente), 1.814 t di
  siero contro 1.758 reali, 1.733 capi a macello contro 1.743. È nei test.
- Ciclo 12/2026 al 19/12 (copia di produzione): indice **3,27** invece di 1,49, margine vicino al
  pareggio, probabilità di premio intorno al 50%.
- La scheda si carica in circa 3 secondi (con il conto giorno per giorno ce ne volevano 23).

## Da tenere d'occhio

- I suinetti del 12/2026 sono arrivati più pesanti (38 kg, circa 21 giorni sulla curva, contro i 29 kg
  del 05/2026). Con le date standard (198 e 218 giorni dall'inizio) il peso di uscita previsto è di
  181 kg. Le date dei carichi vanno guardate presto.
- I morti attesi sono 1 al giorno; nel 05/2026 sono stati circa 0,5 al giorno.

## File toccati

`app/services/soccida.py` (calcolo), `app/services/soccida_dati.py` (razione, siero e valori di
partenza), `app/services/soccida_scheda.py`, `app/routes/soccida.py`, i due template della Soccida,
`app/models.py` e `app/__init__.py` (4 colonne nuove in `soccida_parametri`), `tests/test_soccida.py`.

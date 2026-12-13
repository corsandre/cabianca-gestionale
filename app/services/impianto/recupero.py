"""Recupero delle linee non lette dai consumi per box registrati dall'impianto.

Quando una linea non si legge dallo schermo (EM2000 su un'altra pagina, tabella illeggibile, servizio
riavviato a pasto in corso...) nel gestionale resta la stima gialla. L'impianto però salva i consumi di
ogni box in "fotografie" (su EM2000 CONS-GIO.CSV: a mezzanotte e quando l'operatore apre le giacenze):
ogni fotografia è il consumo dalla precedente. Per una linea:

    consumo della linea nell'intervallo = somma dei suoi box
    linea mancante = consumo della linea − pasti già registrati della stessa linea nell'intervallo

Regole, per non scrivere mai un dato sbagliato:
- solo in modalità automatica, solo pasti già avvenuti degli ultimi GIORNI_RECUPERO giorni;
- 3.7.6: se in un intervallo mancano PIÙ pasti della stessa linea (12/12: collegamento caduto, pasti 2 e 3
  delle linee 1 e 3 tra la fotografia delle 8:17 e mezzanotte) il consumo che resta si divide tra loro in
  proporzione alle stime gialle: la divisione tra i pasti è approssimata, il totale (e quindi la giacenza) no.
  Prima non si scriveva niente e il mangime restava contato solo con la stima;
- nessun pasto della linea a cavallo di una fotografia: il pasto deve iniziare dopo la fotografia
  precedente e finire prima di quella che chiude l'intervallo (DURATA_PASTO_MIN di margine). 3.7.6: un pasto
  LETTO a cavallo va tutto da una parte quando l'intervallo vicino, per quella linea, ha consumato ~0 oltre ai
  suoi pasti (pasto venuto dopo la fotografia: 12/12, linea 3 alle 8:20 e fotografia alle 8:17) o ~quel pasto;
- i consumi per box del PC sono un po' più bassi di quanto dosato (25/10: −1,3% e −0,7%: residui nella
  vasca e nei tubi): si correggono con il rapporto misurato sulle altre linee dello stesso intervallo,
  che hanno tutti i pasti registrati; se non ce ne sono si usa FATTORE_RISERVA;
- il risultato deve somigliare a un pasto vero (totale tra metà e una volta e mezza il pasto
  registrato più vicino della stessa linea), altrimenti non si scrive niente;
- 3.7.5: se i box della linea non hanno mangiato niente oltre ai pasti registrati (meno di SOGLIA_SALTATA_Q)
  la linea è stata saltata e si scrive 0 (i piccoli fanno spesso solo 2 pasti);
- 3.7.5: linee e box del ciclo sono quelli di quei giorni, non di adesso (con i camion che svuotavano i box
  il rapporto box/dosato usciva 0,2–0,45 e non si recuperava più niente). Si recupera anche il ciclo in avvio.
- 3.7.7: niente recupero automatico in un intervallo in cui il programma del PC (EM2000) è ripartito, per un
  riavvio del PC o dopo un errore: il 12/12 EM2000 è andato in errore (Wine) durante il pasto 3, il mangime della
  linea 3 è stato distribuito ma i consumi per box non l'hanno registrato. Quelle linee restano gialle (contano
  con la stima) e il servizio avvisa una volta sola: le controlla l'allevatore;
Gli orari delle fotografie sono quelli dell'orologio del PC: si portano all'ora reale con lo scarto
misurato dai controlli di quel momento (il 25/10 il PC era rimasto all'ora legale per mezza giornata).
"""
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta

from app import db

log = logging.getLogger("impianto")

GIORNI_RECUPERO = 3
DURATA_PASTO_MIN = 80          # un pasto intero dura ~60-70 minuti
FATTORE_RISERVA = 0.99         # consumo dei box / dosato, se non si può misurare
SOGLIA_SALTATA_Q = 0.5         # sotto questo totale (acqua + farina + siero) la linea mancante non ha mangiato
TOLLERANZA_CAVALLO = 0.10      # pasto a cavallo «tutto dall'altra parte» se là resta il pasto ±10%
COMPONENTI_PC = {1: "acqua", 2: "farina", 3: "farina", 4: "farina", 5: "siero"}
CAMPI = {"farina": "mangime_qli", "siero": "siero_qli", "acqua": "acqua_qli"}


def _totale(u):
    return (u.mangime_qli or 0) + (u.siero_qli or 0) + (u.acqua_qli or 0)


def _linee_del_giorno(ciclo, giorno):
    """Linee con capi del ciclo in quel giorno (a inizio o fine giornata: i camion svuotano i box di giorno)."""
    from app.services.allevamento_conteggio import live_count, LINEA_PER_BOX
    return {LINEA_PER_BOX[b] for g in (giorno - timedelta(days=1), giorno)
            for b, n in live_count(ciclo, al_giorno=g).items() if n > 0 and b in LINEA_PER_BOX}


def _box_del_periodo(ciclo, dal, al, cache):
    """Box con capi del ciclo in almeno un giorno tra dal−1 e al (date)."""
    from app.services.allevamento_conteggio import live_count
    out = set()
    g = dal - timedelta(days=1)
    while g <= al:
        if g not in cache:
            cache[g] = {b for b, n in live_count(ciclo, al_giorno=g).items() if n > 0}
        out |= cache[g]
        g += timedelta(days=1)
    return out


def linee_mancanti(ciclo, oggi=None, adesso=None):
    """[(data, pasto, linea)] di pasti già avvenuti degli ultimi giorni con la linea ancora stimata."""
    from app.models import UsoPasto
    from app.services.allevamento_scorte import pasto_avvenuto
    oggi = oggi or date.today()
    adesso = adesso or datetime.now()
    righe = {(u.data, u.pasto, u.linea): u for u in UsoPasto.query.filter(
        UsoPasto.ciclo_id == ciclo.id, UsoPasto.data >= oggi - timedelta(days=GIORNI_RECUPERO)).all()}
    out = []
    for g in range(GIORNI_RECUPERO, -1, -1):
        d = oggi - timedelta(days=g)
        if d < ciclo.data_inizio:
            continue
        attive = _linee_del_giorno(ciclo, d)
        for pasto in (1, 2, 3):
            if not pasto_avvenuto(d, pasto, adesso - timedelta(minutes=DURATA_PASTO_MIN)):
                continue
            for linea in sorted(attive):
                u = righe.get((d, pasto, linea))
                if u is None or u.stimato:
                    out.append((d, pasto, linea))
    return out


def _scarto_al(istante_pc):
    """Secondi da aggiungere a un orario del PC per avere l'ora reale, in quel momento."""
    from app.models import ImpiantoControllo
    ultimo = ImpiantoControllo.query.filter(ImpiantoControllo.scarto_orologio_s.isnot(None)).order_by(
        ImpiantoControllo.istante.desc()).first()
    if ultimo is None:
        return 0
    stima = istante_pc + timedelta(seconds=ultimo.scarto_orologio_s)
    vicino = ImpiantoControllo.query.filter(
        ImpiantoControllo.scarto_orologio_s.isnot(None),
        ImpiantoControllo.istante.between(stima - timedelta(hours=3), stima + timedelta(hours=3))).order_by(
        db.func.abs(db.func.julianday(ImpiantoControllo.istante) - db.func.julianday(stima))).first()
    return (vicino or ultimo).scarto_orologio_s


def _intervalli(righe, box_validi=None):
    """[(inizio, fine, {linea: {comp: q}})] in ora reale, uno per fotografia (dalla precedente).
    box_validi(inizio, fine): i box da contare in quell'intervallo (con i cicli accavallati, quelli del ciclo che
    si recupera in quei giorni), None = tutti."""
    from app.services.allevamento_conteggio import LINEA_PER_BOX
    per_foto = defaultdict(lambda: defaultdict(float))       # {istante: {(box, comp): q}}
    for istante, box, comp, kg in righe:
        if box in LINEA_PER_BOX and comp in COMPONENTI_PC:
            per_foto[istante][(box, COMPONENTI_PC[comp])] += kg / 100
    foto = sorted(per_foto)
    reali = {f: f + timedelta(seconds=_scarto_al(f)) for f in foto}
    out = []
    for a, b in zip(foto, foto[1:]):
        validi = box_validi(reali[a], reali[b]) if box_validi else None
        consumi = defaultdict(lambda: defaultdict(float))
        for (box, comp), q in per_foto[b].items():
            if validi is None or box in validi:
                consumi[LINEA_PER_BOX[box]][comp] += q
        out.append((reali[a], reali[b], consumi))
    return out


def _pasti_nell_intervallo(inizio, fine, linea, righe_uso):
    """(pasti dentro l'intervallo, [(pasto registrato della linea a cavallo, "inizio" | "fine")])."""
    from app.services.allevamento_scorte import _datetime_pasto
    dentro, a_cavallo = [], []
    margine = timedelta(minutes=DURATA_PASTO_MIN)
    giorni = {inizio.date() - timedelta(days=1) + timedelta(days=i) for i in range((fine - inizio).days + 3)}
    for d in sorted(giorni):
        for pasto in (1, 2, 3):
            t = _datetime_pasto(d, pasto)
            if inizio <= t and t + margine <= fine:
                dentro.append((d, pasto))
            elif (d, pasto, linea) in righe_uso:
                if inizio - margine < t < inizio:
                    a_cavallo.append(((d, pasto), "inizio"))
                elif fine - margine < t <= fine:
                    a_cavallo.append(((d, pasto), "fine"))
    return dentro, a_cavallo


def _letto(righe_uso, d, pasto, linea):
    u = righe_uso.get((d, pasto, linea))
    return u is not None and not u.stimato


def _pasti_da_contare(intervalli, k, linea, righe_uso, sospetti=()):
    """Pasti della linea il cui consumo è nell'intervallo k, None se non si può dire (pasto a cavallo).
    Un pasto letto a cavallo di una fotografia si conta tutto qui se nell'intervallo vicino la linea non ha
    consumato niente oltre ai suoi pasti, tutto di là se là resta proprio quel pasto; altrimenti è diviso.
    sospetti: indici degli intervalli con un riavvio del programma del PC (consumi non affidabili)."""
    def resto(j, escluso):
        """Consumo della linea nell'intervallo j meno i suoi pasti letti; None se non si sa."""
        if not 0 <= j < len(intervalli) or j in sospetti:
            return None
        dentro, a_cavallo = _pasti_nell_intervallo(intervalli[j][0], intervalli[j][1], linea, righe_uso)
        if any(p != escluso for p, _ in a_cavallo) or not all(_letto(righe_uso, d, p, linea) for d, p in dentro):
            return None
        consumo = sum(intervalli[j][2].get(linea, {}).values())
        return consumo - FATTORE_RISERVA * sum(_totale(righe_uso[(d, p, linea)]) for d, p in dentro)

    inizio, fine, _ = intervalli[k]
    dentro, a_cavallo = _pasti_nell_intervallo(inizio, fine, linea, righe_uso)
    pasti = list(dentro)
    for (d, p), lato in a_cavallo:
        if not _letto(righe_uso, d, p, linea):
            return None
        r = resto(k - 1 if lato == "inizio" else k + 1, (d, p))
        if r is None:
            return None
        tot = _totale(righe_uso[(d, p, linea)])
        if r < SOGLIA_SALTATA_Q:
            pasti.append((d, p))            # dall'altra parte non c'è: è tutto in questo intervallo
        elif abs(r - tot * FATTORE_RISERVA) > max(SOGLIA_SALTATA_Q, TOLLERANZA_CAVALLO * tot):
            return None                     # diviso tra le due fotografie: non si sa quanto è qui
    return sorted(pasti)


def _riferimento(righe_uso, linea, d, pasto):
    """Totale del pasto letto (non a 0) della linea più vicino a (d, pasto); None se non ce n'è."""
    letti = [u for (_, _, l), u in righe_uso.items() if l == linea and not u.stimato and _totale(u) > 0]
    if not letti:
        return None
    return _totale(min(letti, key=lambda u: abs((u.data - d).days * 3 + u.pasto - pasto)))


def _dividi(resto, mancano, linea, righe_uso, riferimento):
    """Divide il resto {comp: q} tra i pasti mancanti in proporzione alle loro stime (o al riferimento):
    [{comp: q}] con la somma uguale al resto."""
    pesi = []
    for d, p in mancano:
        u = righe_uso.get((d, p, linea))
        pesi.append((_totale(u) if u is not None else 0) or riferimento or 1)
    somma = sum(pesi)
    parti = [{} for _ in mancano]
    for comp, q in resto.items():
        dato = 0.0
        for i, w in enumerate(pesi):
            v = round(q - dato, 2) if i == len(pesi) - 1 else round(q * w / somma, 2)
            parti[i][comp] = max(0.0, v)
            dato += v
    return parti


def recupera(lettore, ciclo, oggi=None, adesso=None):
    """Recupera le linee mancanti che si possono ricavare. Restituisce (recuperate, sospese):
    recuperate = [(data, pasto, linea, valori, [altri pasti con cui è diviso il consumo, es. "3 del 12/12"])],
    sospese = [(inizio, fine, [riavvii del programma del PC], [(data, pasto, linea) non recuperate])]."""
    from app.models import UsoPasto
    from app.services.allevamento_pasti import registra_pasto, dopo_modifica_carichi_siero
    from .registrazione import normalizza_siero
    oggi = oggi or date.today()
    mancanti = set(linee_mancanti(ciclo, oggi, adesso))
    if not mancanti:
        return [], []
    dal = min(d for d, _, _ in mancanti) - timedelta(days=1)
    from app.services.allevamento_scorte import cicli_in_avvio_ids
    box_validi = None
    if cicli_in_avvio_ids():      # cicli accavallati: solo i consumi dei box con capi del ciclo in quei giorni
        cache = {}
        box_validi = lambda inizio, fine: _box_del_periodo(ciclo, inizio.date(), fine.date(), cache)  # noqa: E731
    intervalli = _intervalli(lettore.consumi_per_box(dal), box_validi)
    righe_uso = {(u.data, u.pasto, u.linea): u for u in UsoPasto.query.filter(
        UsoPasto.ciclo_id == ciclo.id, UsoPasto.data >= dal - timedelta(days=1)).all()}
    avvii = [a + timedelta(seconds=_scarto_al(a)) for a in lettore.avvii_programma(dal - timedelta(days=1))]
    riavvii = {k: [a for a in avvii if inizio < a <= fine] for k, (inizio, fine, _) in enumerate(intervalli)}
    sospetti = {k for k, v in riavvii.items() if v}
    recuperate, sospese = [], []
    for k, (inizio, fine, consumi) in enumerate(intervalli):
        if k in sospetti:
            ferme = sorted((d, p, linea) for linea in (1, 2, 3)
                           for d, p in _pasti_nell_intervallo(inizio, fine, linea, righe_uso)[0]
                           if (d, p, linea) in mancanti)
            if ferme:
                log.info("recupero: %s-%s programma del PC ripartito %s, non recupero %s", inizio, fine, riavvii[k], ferme)
                sospese.append((inizio, fine, riavvii[k], ferme))
            continue
        # rapporto consumo dei box / dosato, dalle linee con tutti i pasti dell'intervallo registrati
        fattori, da_fare = [], []
        for linea in (1, 2, 3):
            pasti = _pasti_da_contare(intervalli, k, linea, righe_uso, sospetti)
            if not pasti:
                continue
            mancano = [p for p in pasti if (p[0], p[1], linea) in mancanti]
            if linea not in consumi and not mancano:
                continue        # nessun box della linea ha mangiato: serve solo se c'è una linea da recuperare (a 0)
            noti = [righe_uso[(d, p, linea)] for d, p in pasti if _letto(righe_uso, d, p, linea)]
            dosato = sum(_totale(u) for u in noti)
            box = sum(consumi.get(linea, {}).values())
            if not mancano and dosato > 0 and len(noti) == len(pasti):
                fattori.append(box / dosato)
            elif mancano and len(noti) == len(pasti) - len(mancano):
                da_fare.append((linea, mancano, noti))
        fattore = sum(fattori) / len(fattori) if fattori else FATTORE_RISERVA
        if not 0.9 <= fattore <= 1.05:
            log.info("recupero: rapporto box/dosato %.3f fuori misura (%s-%s), uso %.2f", fattore, inizio, fine,
                     FATTORE_RISERVA)
            fattore = FATTORE_RISERVA
        for linea, mancano, noti in da_fare:
            c = consumi.get(linea, {})
            resto = {comp: round(c.get(comp, 0) / fattore - sum(getattr(u, CAMPI[comp]) or 0 for u in noti), 2)
                     for comp in ("farina", "siero", "acqua")}
            nomi = " e ".join(f"{p} del {d:%d/%m}" for d, p in mancano)
            if min(resto.values()) < -0.2:
                log.info("recupero: linea %s pasti %s negativi %s, saltati", linea, nomi, resto)
                continue
            resto = {comp: max(0.0, v) for comp, v in resto.items()}
            totale = sum(resto.values())
            saltata = totale < SOGLIA_SALTATA_Q
            d0, p0 = mancano[0]
            riferimento = _riferimento(righe_uso, linea, d0, p0)
            if not saltata and riferimento and not 0.5 * riferimento <= totale <= 1.5 * riferimento * len(mancano):
                log.info("recupero: linea %s pasti %s fuori misura (%.2f q contro %.2f q per pasto), saltati",
                         linea, nomi, totale, riferimento)
                continue
            if saltata:
                parti = [{"farina": 0.0, "siero": 0.0, "acqua": 0.0} for _ in mancano]
            else:
                parti = _dividi(resto, mancano, linea, righe_uso, riferimento)
            for (d, pasto), valori in zip(mancano, parti):
                valori = normalizza_siero(valori)
                riga = registra_pasto(ciclo_id=ciclo.id, data=d, pasto=pasto, linea=linea,
                                      mangime_qli=valori["farina"], siero_qli=valori["siero"],
                                      acqua_qli=valori["acqua"], rifornisci=not saltata)
                riga.fonte = "impianto"
                altri = [f"{p} del {g:%d/%m}" for g, p in mancano if (g, p) != (d, pasto)]
                riga.note = (f"Recuperata dai consumi per box del PC ({inizio:%d/%m %H:%M} → {fine:%d/%m %H:%M}, "
                             f"meno gli altri pasti della linea; consumi dei box / dosato {fattore:.3f}): "
                             + ("i box non hanno mangiato, linea saltata" if saltata
                                else "linea non letta dallo schermo")
                             + (f"; consumo diviso con il pasto {', '.join(altri)} in proporzione alle stime "
                                f"(il totale è esatto, la divisione tra i pasti è approssimata)"
                                if altri and not saltata else ""))
                righe_uso[(d, pasto, linea)] = riga
                mancanti.discard((d, pasto, linea))
                recuperate.append((d, pasto, linea, valori, altri))
    if recuperate:
        db.session.commit()
        dopo_modifica_carichi_siero()
    return recuperate, sospese

"""
Registrazione uso pasti (mangime/siero/acqua) con gestione dei valori stimati.

Un pasto inserito manualmente fa da riferimento solo per i pasti successivi
(stesso giorno/linea) non ancora compilati manualmente, che vengono marcati
come "stimato" finché non arriva un inserimento manuale specifico per loro.
Mai all'indietro: un pasto precedente è già avvenuto con la stima che aveva
in quel momento, non va corretto retroattivamente in base a un pasto
registrato dopo.

Tipo mangime e % sostanza secca del siero non si chiedono all'utente: si
prendono dall'ultima consegna registrata per ciascun ingrediente. La %
sostituzione in ricetta si ricava di conseguenza dai quantitativi di
mangime/siero inseriti per quel pasto/linea, non è un dato manuale.
"""
from app import db
from app.models import UsoPasto, ConsegnaMangime, ConsegnaSiero

TUTTI_I_PASTI = [1, 2, 3]


def ultimo_tipo_mangime(ciclo_id):
    c = ConsegnaMangime.query.filter_by(ciclo_id=ciclo_id).order_by(
        ConsegnaMangime.data.desc(), ConsegnaMangime.id.desc()
    ).first()
    return c.tipo_mangime if c else None


def ultima_perc_sostanza_secca_siero(ciclo_id):
    c = ConsegnaSiero.query.filter(
        ConsegnaSiero.ciclo_id == ciclo_id, ConsegnaSiero.perc_sostanza_secca.isnot(None)
    ).order_by(ConsegnaSiero.data.desc(), ConsegnaSiero.id.desc()).first()
    return c.perc_sostanza_secca if c else None


def calcola_perc_siero(mangime_qli, siero_qli, perc_ss_siero):
    """% sostituzione s.s. in ricetta = sostanza secca apportata dal siero
    rispetto al totale (mangime, trattato come ~100% s.s. non avendo un dato
    di umidità del mangime, + sostanza secca del siero)."""
    if perc_ss_siero is None:
        return None
    if mangime_qli is None and siero_qli is None:
        return None
    mangime = mangime_qli or 0
    ss_siero = (siero_qli or 0) * (perc_ss_siero / 100)
    denom = mangime + ss_siero
    if denom <= 0:
        return None
    return round(ss_siero / denom * 100, 1)


def registra_pasto(ciclo_id, data, pasto, linea, mangime_qli=None, siero_qli=None, acqua_qli=None, rifornisci=True):
    """Salva un inserimento manuale per (data, pasto, linea) e, se pasto è il
    primo della giornata, aggiorna i pasti successivi ancora "stimati".
    rifornisci=False: le stime successive restano come sono (una linea saltata, a 0, non è una stima buona)."""
    tipo_mangime = ultimo_tipo_mangime(ciclo_id)
    perc_ss_siero = ultima_perc_sostanza_secca_siero(ciclo_id)
    perc_siero = calcola_perc_siero(mangime_qli, siero_qli, perc_ss_siero)

    riga = UsoPasto.query.filter_by(ciclo_id=ciclo_id, data=data, pasto=pasto, linea=linea).first()
    if riga:
        riga.mangime_qli = mangime_qli
        riga.siero_qli = siero_qli
        riga.acqua_qli = acqua_qli
        riga.tipo_mangime = tipo_mangime
        riga.perc_siero = perc_siero
        riga.perc_ss_siero_rif = perc_ss_siero
        riga.stimato = False
    else:
        riga = UsoPasto(
            ciclo_id=ciclo_id, data=data, pasto=pasto, linea=linea,
            mangime_qli=mangime_qli, siero_qli=siero_qli, acqua_qli=acqua_qli,
            tipo_mangime=tipo_mangime, perc_siero=perc_siero, perc_ss_siero_rif=perc_ss_siero,
            stimato=False,
        )
        db.session.add(riga)

    if rifornisci:
        _rifornisci_stime(ciclo_id, data, linea, pasto, riga)

    return riga


def _rifornisci_stime(ciclo_id, data, linea, pasto_inserito, riferimento):
    """Copia i valori appena inseriti manualmente sui pasti successivi dello
    stesso giorno/linea non ancora compilati manualmente (nuovi o già
    marcati come stimati). Solo in avanti: un pasto precedente è già
    avvenuto con la sua stima di allora, non va corretto retroattivamente
    in base a un pasto registrato dopo — non avrebbe senso causale."""
    for pasto in TUTTI_I_PASTI:
        if pasto <= pasto_inserito:
            continue
        altro = UsoPasto.query.filter_by(
            ciclo_id=ciclo_id, data=data, pasto=pasto, linea=linea
        ).first()
        if altro and not altro.stimato:
            continue  # inserimento manuale: non sovrascrivere
        if not altro:
            altro = UsoPasto(ciclo_id=ciclo_id, data=data, pasto=pasto, linea=linea)
            db.session.add(altro)
        altro.mangime_qli = riferimento.mangime_qli
        altro.siero_qli = riferimento.siero_qli
        altro.acqua_qli = riferimento.acqua_qli
        altro.tipo_mangime = riferimento.tipo_mangime
        altro.perc_siero = riferimento.perc_siero
        altro.perc_ss_siero_rif = riferimento.perc_ss_siero_rif
        altro.stimato = True


def ricalcola_stime(ciclo_id, data, linea):
    """Rifà le stime di un giorno e linea di un ciclo dai pasti veri rimasti: ogni pasto stimato copia l'ultimo
    pasto vero prima di lui; senza un pasto vero prima, la stima si toglie. Non crea stime nuove (un pasto
    che la linea ha saltato, tolto da togli_stime_linee_saltate, non deve tornare).
    3.7.3: serve quando un pasto vero lascia il ciclo (lettura del PC spostata sul ciclo nuovo, o tolta):
    le stime copiate da lui restavano (05/12/2026: linea 1 spostata sul ciclo 12/2026, pasti 2 e 3
    «stimati» rimasti in giallo sul ciclo 05/2026, che sulla linea 1 non ha più capi)."""
    from app.models import ImpiantoLinea
    righe = {u.pasto: u for u in UsoPasto.query.filter_by(ciclo_id=ciclo_id, data=data, linea=linea).all()}
    riferimento = None
    for pasto in TUTTI_I_PASTI:
        riga = righe.get(pasto)
        if riga is not None and not riga.stimato:
            riferimento = riga
            continue
        if riferimento is None:
            if riga is not None:
                ImpiantoLinea.query.filter_by(uso_pasto_id=riga.id).update({"uso_pasto_id": None})
                db.session.delete(riga)
            continue
        if riga is None:
            continue
        for campo in ("mangime_qli", "siero_qli", "acqua_qli", "tipo_mangime", "perc_siero", "perc_ss_siero_rif"):
            setattr(riga, campo, getattr(riferimento, campo))
        riga.stimato = True


def ricalcola_brix_pasti():
    """Brix di riferimento e % di sostituzione di ogni pasto dal carico di siero a cui attribuzione_siero
    lo assegna. Da chiamare dopo aver registrato, modificato, chiuso o eliminato una consegna di siero:
    un pasto inserito (o letto dall'impianto) prima che il suo carico fosse registrato ha preso il Brix
    del carico precedente (07/10: 24,4% invece di 17,0%). Restituisce quante righe ha corretto."""
    from app.models import ConsegnaSiero, UsoPasto
    from app.services.allevamento_scorte import attribuzione_siero, invalida_attribuzione_siero
    invalida_attribuzione_siero()
    brix = {c.id: c.perc_sostanza_secca for c in ConsegnaSiero.query.all()}
    corrette = 0
    for cid, d in attribuzione_siero()["carichi"].items():
        b = brix.get(cid)
        if b is None:
            continue
        for p in d["pasti"]:
            for u in UsoPasto.query.filter_by(data=p["data"], pasto=p["pasto"], linea=p["linea"]).all():
                if u.siero_qli and u.perc_ss_siero_rif != b:
                    u.perc_ss_siero_rif = b
                    u.perc_siero = calcola_perc_siero(u.mangime_qli, u.siero_qli, b)
                    corrette += 1
    invalida_attribuzione_siero()
    return corrette


def dopo_modifica_carichi_siero():
    """Ricalcolo dopo una modifica ai carichi di siero, senza mai bloccare il salvataggio dell'utente."""
    import logging
    from app import db
    try:
        n = ricalcola_brix_pasti()
        if n:
            db.session.commit()
            logging.getLogger(__name__).info("Brix ricalcolato su %s righe di consumo", n)
    except Exception:
        db.session.rollback()
        logging.getLogger(__name__).exception("ricalcolo del Brix dei pasti non riuscito")

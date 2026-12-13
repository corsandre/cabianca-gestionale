import os
import uuid
from datetime import date, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, jsonify, current_app, send_file
from flask_login import login_required, current_user
from app import db

bp = Blueprint("allevamento", __name__, url_prefix="/allevamento")

BOLLA_EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "webp"}


def _salva_bolla(file_storage):
    """Salva la foto/PDF di una bolla in UPLOAD_FOLDER/allevamento_consegne e
    ritorna il path relativo da salvare nel DB, o None se non valida."""
    if not file_storage or not file_storage.filename:
        return None
    ext = file_storage.filename.rsplit(".", 1)[-1].lower() if "." in file_storage.filename else ""
    if ext not in BOLLA_EXTENSIONS:
        return None
    filename = f"{uuid.uuid4().hex}.{ext}"
    upload_dir = os.path.join(current_app.config["UPLOAD_FOLDER"], "allevamento_consegne")
    os.makedirs(upload_dir, exist_ok=True)
    file_storage.save(os.path.join(upload_dir, filename))
    return f"allevamento_consegne/{filename}"


def _elimina_bolla(bolla_path):
    if not bolla_path:
        return
    filepath = os.path.join(current_app.config["UPLOAD_FOLDER"], bolla_path)
    try:
        os.remove(filepath)
    except OSError:
        pass

# Struttura della stalla e conteggio dei capi: in app/services/allevamento_conteggio.py (3.1.4).
# Qui restano i nomi di sempre, usati dalle pagine e dai template.
from app.services.allevamento_conteggio import (  # noqa: E402
    CAP_PER_BOX, LINEA_PER_BOX, POSTI_PER_BOX_STANDARD, CAPANNONI, CATEGORIE_USCITA, BOX_PER_CAP, POSTI_PER_CAP,
    REGOLA_ORA_CENSIMENTO_DAL, eventi_dopo_censimento,
    live_count as _live_count, ciclo_attivo as _get_ciclo_attivo, ciclo_scelto as _ciclo_scelto,
    ciclo_in_avvio as _ciclo_in_avvio, oggi_del_ciclo as _oggi_del_ciclo, controlla_capi,
)
GIORNI_SETTIMANA = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]


def _check_allevamento():
    if not current_user.has_section("allevamento"):
        flash("Accesso non autorizzato alla sezione allevamento.", "danger")
        abort(403)


# Pagine che lavorano sul ciclo scelto (3.5.0): con più di un ciclo mostrano il selettore (cicli in corso e
# cicli chiusi). Le altre (razione, curva, impostazioni, confronto con il PC) restano sul ciclo attivo.
PAGINE_CON_SELETTORE = {
    "allevamento.index", "allevamento.mortalita", "allevamento.censimento", "allevamento.spostamenti",
    "allevamento.consegne", "allevamento.alimentazione", "allevamento.analisi", "allevamento.trattamenti",
    "allevamento.soccida", "allevamento.soccida_impostazioni",
}
# POST permessi a tutti anche su un ciclo chiuso (non salvano niente)
POST_LIBERI_SU_CICLO_CHIUSO = set()


@bp.context_processor
def _selettore_ciclo():
    from app.services.allevamento_conteggio import cicli_in_corso, cicli_chiusi
    if request.endpoint not in PAGINE_CON_SELETTORE or not current_user.is_authenticated:
        return {}
    in_corso, chiusi = cicli_in_corso(), cicli_chiusi()
    if len(in_corso) + len(chiusi) < 2:
        return {}
    return {"selettore_ciclo": {"cicli": in_corso, "chiusi": chiusi, "scelto": _ciclo_scelto(),
                                "modifica": current_user.role == "admin"}}


@bp.before_request
def _sola_lettura_cicli_chiusi():
    """Un ciclo chiuso si guarda ma non si modifica (fase 1): solo l'admin può correggerlo. Il ciclo di un modulo
    è nel campo nascosto ciclo_id, che il selettore aggiunge a ogni modulo della pagina."""
    if request.method != "POST" or request.endpoint in POST_LIBERI_SU_CICLO_CHIUSO:
        return None
    cid = request.form.get("ciclo_id", type=int)
    if cid is None or not current_user.is_authenticated or current_user.role == "admin":
        return None
    from app.models import Ciclo
    c = db.session.get(Ciclo, cid)
    if c and c.chiuso:
        flash(f"Il ciclo «{c.nome}» è chiuso: si può solo guardare.", "warning")
        return redirect(request.referrer or url_for("allevamento.index"))
    return None


# ── Dashboard ──────────────────────────────────────────────────────────────

@bp.route("/")
@login_required
def index():
    _check_allevamento()
    from app.models import EventoMortalita, ConsegnaSiero, ConsegnaMangime, Censimento, UsoPasto
    from app.services.allevamento_scorte import stato_mangime, stato_siero, giacenza_mangime_a_data
    ciclo = _ciclo_scelto()
    if not ciclo:
        return render_template("allevamento/index.html", ciclo=None,
                               cap_data={}, kpi={}, consegne_siero=[], consegne_mangime=[],
                               totali_alimentazione_ciclo={"mangime": 0, "siero": 0, "acqua": 0},
                               scorta_mangime=stato_mangime(), scorta_siero=stato_siero(),
                               apertura_mangime=None,
                               stat_fine_ciclo={"capi": 0, "kg": 0}, stat_scarti={"capi": 0, "kg": 0},
                               stat_agriturismo={"capi": 0, "kg": 0}, stat_venduti={"capi": 0, "kg": 0},
                               CAP_PER_BOX=CAP_PER_BOX, BOX_PER_CAP=BOX_PER_CAP,
                               POSTI_PER_CAP=POSTI_PER_CAP, CAPANNONI=CAPANNONI)

    oggi = _oggi_del_ciclo(ciclo)            # ciclo chiuso: la sua data di fine
    live = _live_count(ciclo, al_giorno=oggi if ciclo.chiuso else None)
    inizio_settimana = oggi - timedelta(days=oggi.weekday())

    morti_settimana = db.session.query(db.func.sum(EventoMortalita.quantita)).filter(
        EventoMortalita.ciclo_id == ciclo.id,
        EventoMortalita.data >= inizio_settimana,
    ).scalar() or 0

    morti_totali = db.session.query(db.func.sum(EventoMortalita.quantita)).filter(
        EventoMortalita.ciclo_id == ciclo.id,
    ).scalar() or 0

    ultimo_censimento = Censimento.query.filter_by(ciclo_id=ciclo.id).order_by(
        Censimento.data.desc()
    ).first()

    stat_fine_ciclo = _statistiche_uscita(ciclo.id, "fine_ciclo")
    stat_scarti = _statistiche_uscita(ciclo.id, "scarto_sottopeso")
    stat_agriturismo = _statistiche_uscita(ciclo.id, "agriturismo")
    stat_venduti = _statistiche_uscita(ciclo.id, "venduti_agriturismo")

    totali_alimentazione_ciclo = {
        "mangime": db.session.query(db.func.sum(UsoPasto.mangime_qli)).filter(
            UsoPasto.ciclo_id == ciclo.id).scalar() or 0,
        "siero": db.session.query(db.func.sum(UsoPasto.siero_qli)).filter(
            UsoPasto.ciclo_id == ciclo.id).scalar() or 0,
        "acqua": db.session.query(db.func.sum(UsoPasto.acqua_qli)).filter(
            UsoPasto.ciclo_id == ciclo.id).scalar() or 0,
    }

    cap_data = {}
    for cap in CAPANNONI:
        boxes = BOX_PER_CAP[cap]
        vivi = sum(live.get(b, 0) for b in boxes)
        posti = POSTI_PER_CAP[cap]
        perc = (vivi / posti * 100) if posti else 0
        cap_data[cap] = {"vivi": vivi, "posti": posti, "perc": round(perc, 1)}

    kpi = {
        "vivi_totali": sum(live.values()),
        "morti_settimana": morti_settimana,
        "morti_totali": morti_totali,
        "ultimo_censimento": ultimo_censimento,
    }

    consegne_siero = ConsegnaSiero.query.filter_by(ciclo_id=ciclo.id).order_by(
        ConsegnaSiero.data.desc()
    ).limit(5).all()
    consegne_mangime = ConsegnaMangime.query.filter_by(ciclo_id=ciclo.id).order_by(
        ConsegnaMangime.data.desc()
    ).limit(5).all()

    return render_template("allevamento/index.html",
                           ciclo=ciclo, cap_data=cap_data, kpi=kpi,
                           consegne_siero=consegne_siero, consegne_mangime=consegne_mangime,
                           totali_alimentazione_ciclo=totali_alimentazione_ciclo,
                           # ciclo in avvio (3.5.0): il suo mangime ha un conto a parte, il siero è del ciclo attivo
                           # ciclo chiuso: niente scorte (sono della stalla di oggi)
                           scorta_mangime=None if ciclo.chiuso else stato_mangime(ciclo.id if ciclo.in_avvio else None),
                           scorta_siero=None if ciclo.in_avvio or ciclo.chiuso else stato_siero(),
                           apertura_mangime=None if ciclo.in_avvio else giacenza_mangime_a_data(ciclo.data_inizio),
                           stat_fine_ciclo=stat_fine_ciclo, stat_scarti=stat_scarti,
                           stat_agriturismo=stat_agriturismo, stat_venduti=stat_venduti,
                           CAP_PER_BOX=CAP_PER_BOX, BOX_PER_CAP=BOX_PER_CAP,
                           POSTI_PER_CAP=POSTI_PER_CAP, CAPANNONI=CAPANNONI)


# ── Mortalità ──────────────────────────────────────────────────────────────

@bp.route("/mortalita")
@login_required
def mortalita():
    _check_allevamento()
    from app.models import EventoMortalita
    ciclo = _ciclo_scelto()

    # Selettore settimana
    settimana_offset = int(request.args.get("settimana", 0))
    oggi = _oggi_del_ciclo(ciclo)
    lun = oggi - timedelta(days=oggi.weekday()) + timedelta(weeks=settimana_offset)
    dom = lun + timedelta(days=6)

    # Griglia [giorno][cap] → quantità
    morti_periodo = EventoMortalita.query.filter(
        EventoMortalita.ciclo_id == ciclo.id if ciclo else False,
        EventoMortalita.data >= lun,
        EventoMortalita.data <= dom,
    ).all() if ciclo else []

    griglia = {}
    for i in range(7):
        d = lun + timedelta(days=i)
        griglia[d] = {cap: 0 for cap in CAPANNONI}
    for m in morti_periodo:
        if m.data in griglia:
            griglia[m.data][m.capannone_numero] = griglia[m.data].get(m.capannone_numero, 0) + m.quantita

    # Storico completo del ciclo, paginato
    pagina = request.args.get("pagina", 1, type=int)
    pagination = EventoMortalita.query.filter(
        EventoMortalita.ciclo_id == ciclo.id if ciclo else False,
    ).order_by(EventoMortalita.data.desc(), EventoMortalita.id.desc()).paginate(
        page=pagina, per_page=30
    ) if ciclo else None

    tot_settimana = sum(sum(caps.values()) for caps in griglia.values())

    return render_template("allevamento/mortalita.html",
                           ciclo=ciclo, griglia=griglia, lun=lun, dom=dom,
                           settimana_offset=settimana_offset,
                           CAPANNONI=CAPANNONI, BOX_PER_CAP=BOX_PER_CAP,
                           pagination=pagination, oggi=oggi,
                           tot_settimana=tot_settimana)


@bp.route("/mortalita/new", methods=["POST"])
@login_required
def mortalita_new():
    _check_allevamento()
    from app.models import EventoMortalita
    ciclo = _ciclo_scelto()
    if not ciclo:
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.mortalita"))

    try:
        data_str = request.form.get("data", str(date.today()))
        data_ev = date.fromisoformat(data_str)
        cap = int(request.form["capannone"])
        box = request.form.get("box")
        box_num = int(box) if box else None
        qty = int(request.form.get("quantita", 1))
        causa = request.form.get("causa", "").strip() or None
        note = request.form.get("note", "").strip() or None
        controlla_capi(ciclo, data_ev, qty, box=box_num, cap=cap)

        ev = EventoMortalita(
            ciclo_id=ciclo.id, data=data_ev,
            capannone_numero=cap, box_numero=box_num,
            quantita=qty, causa=causa, note=note,
        )
        db.session.add(ev)
        db.session.commit()
        flash(f"Registrati {qty} morti in CAP {cap}" + (f" box {box_num}" if box_num else "") + ".", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")

    return redirect(url_for("allevamento.mortalita"))


@bp.route("/mortalita/<int:ev_id>/edit", methods=["POST"])
@login_required
def mortalita_edit(ev_id):
    """Modifica di una mortalità già registrata (data, capannone, box, capi, causa, note). I morti sono
    sempre ricalcolati da questi eventi (capi per box, panoramica, analisi, confronto col PC): basta la riga.
    Le azioni già segnate (PC alimentazione, Webfarm, RIFT, ARAL) restano."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import EventoMortalita
    ev = db.session.get(EventoMortalita, ev_id)
    if not ev:
        flash("Evento non trovato.", "danger")
        return redirect(url_for("allevamento.mortalita"))
    try:
        cap = int(request.form["capannone"])
        if cap not in CAPANNONI:
            raise ValueError("Capannone non valido.")
        box = request.form.get("box", "").strip()
        box_num = int(box) if box else None
        if box_num is not None and box_num not in BOX_PER_CAP.get(cap, []):
            raise ValueError(f"Il box {box_num} non è nel CAP {cap}.")
        qty = int(request.form.get("quantita", 1))
        if qty < 1:
            raise ValueError("Il numero di capi deve essere almeno 1.")
        data_ev = date.fromisoformat(request.form["data"])
        if (data_ev, cap, box_num, qty) != (ev.data, ev.capannone_numero, ev.box_numero, ev.quantita):
            # il conteggio contiene già questo decesso (se è di quel giorno o prima): i suoi capi tornano nel box
            rimetti = [(ev.box_numero, ev.quantita)] if ev.data <= data_ev else []
            controlla_capi(ev.ciclo, data_ev, qty, box=box_num, cap=cap, rimetti=rimetti)
        ev.data = data_ev
        ev.capannone_numero, ev.box_numero, ev.quantita = cap, box_num, qty
        ev.causa = request.form.get("causa", "").strip() or None
        ev.note = request.form.get("note", "").strip() or None
        db.session.commit()
        flash(f"Mortalità aggiornata: {qty} capi in CAP {cap}" + (f" box {box_num}" if box_num else "") +
              f" del {ev.data.strftime('%d/%m/%Y')}.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.mortalita"))


@bp.route("/mortalita/<int:ev_id>/delete", methods=["POST"])
@login_required
def mortalita_delete(ev_id):
    _check_allevamento()
    from app.models import EventoMortalita
    ev = db.session.get(EventoMortalita, ev_id)
    if ev:
        db.session.delete(ev)
        db.session.commit()
        flash("Evento eliminato.", "success")
    return redirect(url_for("allevamento.mortalita"))


AZIONI_MORTALITA = {
    "pc": ("pc_alimentazione_data", "pc_alimentazione_operatore"),
    "webfarm": ("webfarm_data", "webfarm_operatore"),
    "rift": ("rift_data", "rift_operatore"),
    "aral": ("aral_data", "aral_operatore"),
}


AZIONI_SPOSTAMENTO = {
    "pc": ("pc_alimentazione_data", "pc_alimentazione_operatore"),
}


def _marca_azione(modello, obj_id, azioni, azione, segna):
    """Segna (data/ora attuale + operatore) o annulla un'azione post-registrazione
    (es. "fatto sul PC di alimentazione") su un evento di mortalità o uno spostamento."""
    from datetime import datetime
    if azione not in azioni:
        return jsonify(error="Azione non valida."), 400
    obj = db.session.get(modello, obj_id)
    if not obj:
        return jsonify(error="Registrazione non trovata."), 404
    campo_data, campo_operatore = azioni[azione]
    ora = datetime.now() if segna else None
    setattr(obj, campo_data, ora)
    setattr(obj, campo_operatore, (current_user.display_name or current_user.username) if segna else None)
    db.session.commit()
    if not segna:
        return jsonify(ok=True)
    return jsonify(ok=True, testo=f"{ora.strftime('%d/%m %H:%M')} · {getattr(obj, campo_operatore)}")


@bp.route("/mortalita/<int:ev_id>/segna/<azione>", methods=["POST"])
@login_required
def mortalita_segna(ev_id, azione):
    _check_allevamento()
    from app.models import EventoMortalita
    return _marca_azione(EventoMortalita, ev_id, AZIONI_MORTALITA, azione, segna=True)


@bp.route("/mortalita/<int:ev_id>/annulla/<azione>", methods=["POST"])
@login_required
def mortalita_annulla(ev_id, azione):
    _check_allevamento()
    from app.models import EventoMortalita
    return _marca_azione(EventoMortalita, ev_id, AZIONI_MORTALITA, azione, segna=False)


@bp.route("/spostamenti/<int:sp_id>/segna/<azione>", methods=["POST"])
@login_required
def spostamenti_segna(sp_id, azione):
    _check_allevamento()
    from app.models import Spostamento
    return _marca_azione(Spostamento, sp_id, AZIONI_SPOSTAMENTO, azione, segna=True)


@bp.route("/spostamenti/<int:sp_id>/annulla/<azione>", methods=["POST"])
@login_required
def spostamenti_annulla(sp_id, azione):
    _check_allevamento()
    from app.models import Spostamento
    return _marca_azione(Spostamento, sp_id, AZIONI_SPOSTAMENTO, azione, segna=False)


# ── Censimento ─────────────────────────────────────────────────────────────

def _eventi_arrivi(ciclo, al_giorno=None):
    """(censimenti, entrate, interni) del ciclo per allevamento_curva.arrivi, fino ad al_giorno compreso."""
    from app.models import Censimento, Spostamento
    qc = Censimento.query.filter_by(ciclo_id=ciclo.id)
    qs = Spostamento.query.filter_by(ciclo_id=ciclo.id)
    if al_giorno:
        qc, qs = qc.filter(Censimento.data <= al_giorno), qs.filter(Spostamento.data <= al_giorno)
    censimenti = [(c.data, {b.box_numero: (b.quantita, b.giorni_vita, b.peso_stimato_kg) for b in c.conteggi})
                  for c in qc.order_by(Censimento.data, Censimento.id)]
    sposta = qs.order_by(Spostamento.data, Spostamento.id).all()
    entrate = [(s.data, box, s.peso_medio_kg, capi) for s in sposta if s.tipo == "entrata"
               for box, capi in ([(r.box_numero, r.capi) for r in s.box_svuotati]
                                 or [(s.box_destinazione, s.quantita)])]
    interni = [(s.data, s.box_origine, s.box_destinazione, s.quantita) for s in sposta if s.tipo == "interno"]
    return censimenti, entrate, interni, sposta


def _proiezione_giorni_peso(ciclo, al_giorno=None):
    """Per ogni box, proietta a oggi (o ad al_giorno) i giorni di vita
    dall'ultimo censimento che li riportava, e ricalcola il peso stimato con
    la curva di accrescimento (non riusa il peso salvato allora, che nel
    frattempo è invecchiato).
    3.7.9: un box senza censimento con l'età prende l'età dall'arrivo (peso medio della bolla d'entrata sulla
    curva + giorni passati; per gli spostati la media dei box di origine), come la pagina della curva:
    "fonte" dice da dove viene la stima. Il censimento, appena c'è, vale sempre di più."""
    from app.models import Censimento, CensimentoBox
    from app.services.allevamento_scorte import peso_da_giorni
    giorno = al_giorno or date.today()
    q = CensimentoBox.query.join(Censimento).filter(
        Censimento.ciclo_id == ciclo.id, CensimentoBox.giorni_vita.isnot(None))
    if al_giorno:
        q = q.filter(Censimento.data <= al_giorno)
    righe = q.order_by(Censimento.data.desc(), Censimento.id.desc()).all()
    risultato = {}
    for cb in righe:
        if cb.box_numero in risultato:
            continue
        giorni = cb.giorni_vita + (giorno - cb.censimento.data).days
        risultato[cb.box_numero] = {"giorni": giorni, "peso": peso_da_giorni(giorni), "fonte": None}
    from app.services.allevamento_curva import arrivi, ENTRATA, CENSIMENTO
    from app.services.allevamento_scorte import punti_curva_accrescimento
    punti = punti_curva_accrescimento()
    if punti:
        censimenti, entrate, interni, _ = _eventi_arrivi(ciclo, al_giorno)
        for box, a in arrivi(censimenti, entrate, interni, punti).items():
            if box in risultato or a.tipo == CENSIMENTO or a.data > giorno:
                continue
            eta = a.eta_al(giorno)
            risultato[box] = {"giorni": int(round(eta)), "peso": peso_da_giorni(eta),
                              "fonte": (f"arrivo del {a.data:%d/%m}" if a.tipo == ENTRATA
                                        else f"spostati il {a.data:%d/%m}")}
    return risultato


def _stima_censimento(ciclo, al_giorno=None):
    """Quello che serve per compilare un nuovo censimento: per ogni box i dati
    dell'ultimo censimento (com'erano allora) e la nostra stima a oggi o ad
    al_giorno — capi dal conteggio live, età proiettata, peso dalla curva."""
    from app.models import Censimento
    live = _live_count(ciclo, al_giorno)
    proiezione = _proiezione_giorni_peso(ciclo, al_giorno)
    q = Censimento.query.filter_by(ciclo_id=ciclo.id)
    if al_giorno:
        q = q.filter(Censimento.data <= al_giorno)
    ultimo = q.order_by(Censimento.data.desc(), Censimento.id.desc()).first()
    righe_ultimo = {cb.box_numero: cb for cb in ultimo.conteggi.all()} if ultimo else {}

    box = {}
    for b in range(1, 55):
        capi = live.get(b, 0)
        proj = proiezione.get(b) if capi > 0 else None
        cb = righe_ultimo.get(b)
        box[str(b)] = {
            "ultimo": {
                "capi": cb.quantita,
                "giorni": cb.giorni_vita,
                "peso": round(cb.peso_stimato_kg, 1) if cb.peso_stimato_kg is not None else None,
            } if cb else None,
            "stima": {
                "capi": capi,
                "giorni": proj["giorni"] if proj else None,
                "peso": round(proj["peso"], 1) if proj and proj["peso"] is not None else None,
            },
        }
    return {
        "ultimo_data": ultimo.data.strftime("%d/%m/%Y") if ultimo else None,
        "box": box,
    }


@bp.route("/censimento")
@login_required
def censimento():
    _check_allevamento()
    from app.models import Censimento
    ciclo = _ciclo_scelto()
    live = _live_count(ciclo) if ciclo else {b: 0 for b in range(1, 55)}
    totale_live = sum(live.values())
    proiezione = _proiezione_giorni_peso(ciclo) if ciclo else {}
    from app.services.allevamento_scorte import punti_curva_accrescimento
    stima = _stima_censimento(ciclo) if ciclo else {"ultimo_data": None, "box": {}}

    # Tutti i censimenti del ciclo devono restare consultabili, non solo gli ultimi.
    storico = Censimento.query.filter_by(
        ciclo_id=ciclo.id if ciclo else -1
    ).order_by(Censimento.data.desc()).all() if ciclo else []

    storico_totali = {}
    for c in storico:
        storico_totali[c.id] = sum(cb.quantita for cb in c.conteggi.all())

    return render_template("allevamento/censimento.html",
                           ciclo=ciclo, live=live, totale_live=totale_live,
                           storico=storico, storico_totali=storico_totali,
                           proiezione=proiezione,
                           stima=stima, curva=punti_curva_accrescimento(),
                           BOX_PER_CAP=BOX_PER_CAP, CAPANNONI=CAPANNONI,
                           POSTI_PER_BOX_STANDARD=POSTI_PER_BOX_STANDARD,
                           oggi=date.today())


@bp.route("/censimento/stima")
@login_required
def censimento_stima():
    """Attesi e stima per box a una certa data: il modal del nuovo censimento
    la richiede quando si cambia la data."""
    _check_allevamento()
    ciclo = _ciclo_scelto()
    if not ciclo:
        return jsonify(error="Nessun ciclo attivo."), 404
    try:
        giorno = date.fromisoformat(request.args.get("data", ""))
    except ValueError:
        return jsonify(error="Data non valida."), 400
    return jsonify(_stima_censimento(ciclo, None if giorno >= date.today() else giorno))


@bp.route("/censimento/<int:cid>/dettaglio")
@login_required
def censimento_dettaglio(cid):
    _check_allevamento()
    from app.models import Censimento
    cens = db.session.get(Censimento, cid)
    if not cens:
        return jsonify(error="Censimento non trovato."), 404
    conteggi = {
        str(cb.box_numero): {
            "quantita": cb.quantita,
            "giorni_vita": cb.giorni_vita,
            "peso_stimato_kg": cb.peso_stimato_kg,
        }
        for cb in cens.conteggi.all()
    }
    return jsonify(
        data=cens.data.strftime("%d/%m/%Y"),
        operatore=cens.operatore or "–",
        note=cens.note or "",
        totale=sum(c["quantita"] for c in conteggi.values()),
        conteggi=conteggi,
    )


@bp.route("/censimento/new", methods=["POST"])
@login_required
def censimento_new():
    _check_allevamento()
    from app.models import Censimento, CensimentoBox
    ciclo = _ciclo_scelto()
    if not ciclo:
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.censimento"))

    try:
        data_str = request.form.get("data", str(date.today()))
        data_cens = date.fromisoformat(data_str)
        operatore = request.form.get("operatore", "").strip() or None
        note = request.form.get("note", "").strip() or None

        cens = Censimento(ciclo_id=ciclo.id, data=data_cens, operatore=operatore, note=note)
        db.session.add(cens)
        db.session.flush()

        from app.services.allevamento_scorte import peso_da_giorni, giorni_da_peso

        totale = 0
        for b in range(1, 55):
            val = request.form.get(f"box_{b}", "0").strip()
            qty = int(val) if val.isdigit() else 0
            giorni_val = request.form.get(f"giorni_{b}", "").strip()
            peso_val = request.form.get(f"peso_{b}", "").strip()
            giorni = int(giorni_val) if giorni_val.isdigit() else None
            try:
                peso = float(peso_val.replace(",", ".")) if peso_val else None
            except ValueError:
                peso = None
            # Basta un dato tra i due: l'altro si calcola dalla curva di
            # accrescimento. Se ci sono entrambi, si tengono quelli inseriti.
            if qty == 0:
                # box vuoto: età e peso non hanno senso (e sporcherebbero la stima dei prossimi)
                giorni = peso = None
            else:
                if peso is None and giorni is not None:
                    peso = peso_da_giorni(giorni)
                elif giorni is None and peso is not None:
                    giorni = giorni_da_peso(peso)
            db.session.add(CensimentoBox(
                censimento_id=cens.id, box_numero=b, quantita=qty,
                giorni_vita=giorni, peso_stimato_kg=peso,
            ))
            totale += qty

        db.session.commit()
        flash(f"Censimento salvato: {totale} suini totali.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")

    return redirect(url_for("allevamento.censimento"))


# ── Spostamenti ────────────────────────────────────────────────────────────

def _statistiche_uscita(ciclo_id, categoria):
    """Capi e kg totali (quantità × peso medio) per una categoria di uscita
    (una delle CATEGORIE_USCITA) di questo ciclo."""
    from app.models import Spostamento
    capi = db.session.query(db.func.sum(Spostamento.quantita)).filter(
        Spostamento.ciclo_id == ciclo_id, Spostamento.tipo == "uscita",
        Spostamento.categoria_uscita == categoria,
    ).scalar() or 0
    kg = db.session.query(db.func.sum(Spostamento.quantita * Spostamento.peso_medio_kg)).filter(
        Spostamento.ciclo_id == ciclo_id, Spostamento.tipo == "uscita",
        Spostamento.categoria_uscita == categoria,
    ).scalar() or 0
    return {"capi": capi, "kg": kg}


@bp.route("/spostamenti")
@login_required
def spostamenti():
    _check_allevamento()
    from app.models import Spostamento
    ciclo = _ciclo_scelto()

    tipo_filter = request.args.get("tipo", "")
    categoria_filter = request.args.get("categoria", "")
    q = Spostamento.query.filter_by(ciclo_id=ciclo.id if ciclo else -1)
    if categoria_filter:
        q = q.filter_by(tipo="uscita", categoria_uscita=categoria_filter)
    elif tipo_filter:
        q = q.filter_by(tipo=tipo_filter)
    lista = q.order_by(Spostamento.data.desc(), Spostamento.id.desc()).limit(100).all() if ciclo else []

    totali = {"entrata": 0, "uscita": 0, "interno": 0}
    if ciclo:
        for tipo in totali:
            totali[tipo] = db.session.query(db.func.sum(Spostamento.quantita)).filter(
                Spostamento.ciclo_id == ciclo.id,
                Spostamento.tipo == tipo,
            ).scalar() or 0

    stat_fine_ciclo = _statistiche_uscita(ciclo.id, "fine_ciclo") if ciclo else {"capi": 0, "kg": 0}
    stat_scarti = _statistiche_uscita(ciclo.id, "scarto_sottopeso") if ciclo else {"capi": 0, "kg": 0}
    stat_agriturismo = _statistiche_uscita(ciclo.id, "agriturismo") if ciclo else {"capi": 0, "kg": 0}
    stat_venduti = _statistiche_uscita(ciclo.id, "venduti_agriturismo") if ciclo else {"capi": 0, "kg": 0}

    return render_template("allevamento/spostamenti.html",
                           ciclo=ciclo, lista=lista, totali=totali,
                           stat_fine_ciclo=stat_fine_ciclo, stat_scarti=stat_scarti,
                           stat_agriturismo=stat_agriturismo, stat_venduti=stat_venduti,
                           tipo_filter=tipo_filter, categoria_filter=categoria_filter,
                           BOX_PER_CAP=BOX_PER_CAP, CAPANNONI=CAPANNONI,
                           oggi=date.today())


@bp.route("/spostamenti/confronto")
@login_required
def spostamenti_confronto():
    """Capi per box: gestionale contro PC di alimentazione, con i movimenti dei box diversi."""
    _check_allevamento()
    from app.services.allevamento_confronto_box import confronta
    return render_template("allevamento/confronto_box.html", esito=confronta(), CAP_PER_BOX=CAP_PER_BOX)


def _campi_uscita(s, ciclo, giorno, escludi_id=None):
    """Legge dal form i campi delle uscite aggiunti dalla 3.0 e li scrive sullo spostamento `s`:
    i box svuotati dal camion (template _uscita_campi.html) e il riscontro del macello.
    Per un box «del tutto» senza capi indicati prende quelli presenti nel box quel giorno.
    Ritorna il totale dei capi dei box, o None se non ne è stato indicato nessuno."""
    from app.models import SpostamentoBox
    def numero(nome, tipo=float):
        v = request.form.get(nome, "").strip().replace(",", ".")
        return tipo(float(v)) if v else None

    righe = []
    presenti = None
    for box, capi, tutto in zip(request.form.getlist("usc_box"), request.form.getlist("usc_capi"), request.form.getlist("usc_tutto")):
        if not box:
            continue
        box, tutto = int(box), tutto == "1"
        if any(r[0] == box for r in righe):
            raise ValueError(f"Il box {box} è indicato due volte.")
        if capi.strip():
            n = int(capi)
            if n <= 0:
                raise ValueError(f"Indica quanti capi sono usciti dal box {box}.")
        elif tutto:
            if presenti is None:            # capi nei box prima di questa uscita
                presenti = _live_count(ciclo, al_giorno=giorno)
                if escludi_id:              # in modifica il conteggio contiene già questa uscita: la rimetto
                    _rimetti_uscita(presenti, s)
            n = presenti.get(box, 0)
            if n <= 0:
                raise ValueError(f"Il box {box} risulta vuoto: indica quanti capi sono usciti.")
        else:
            raise ValueError(f"Indica quanti capi sono usciti dal box {box}.")
        righe.append((box, n, tutto))
    # in modifica il conteggio contiene già questa uscita: i suoi capi tornano nei box
    rimetti = ([(r.box_numero, r.capi) for r in s.box_svuotati] or [(s.box_origine, s.quantita)]) if escludi_id else []
    for box, n, _ in righe:
        controlla_capi(ciclo, giorno, n, box=box, rimetti=rimetti, cosa="capi in uscita")
    s.box_svuotati = [SpostamentoBox(box_numero=b, capi=n, svuotato=t) for b, n, t in righe]
    if righe:                               # il primo box resta anche qui, per le pagine che mostrano un solo box
        s.box_origine = righe[0][0]
        s.capannone_origine = CAP_PER_BOX.get(righe[0][0])

    s.numero_bolla = request.form.get("numero_bolla", "").strip() or None
    giorno_risc = request.form.get("riscontro_data", "").strip()
    s.riscontro_data = date.fromisoformat(giorno_risc) if giorno_risc else None
    s.capi_riscontrati = numero("capi_riscontrati", int)
    s.peso_morto_kg = numero("peso_morto_kg")
    if (s.capi_riscontrati is None) != (s.peso_morto_kg is None):
        raise ValueError("Per il riscontro servono sia i capi riscontrati sia il peso morto medio.")
    foto = _salva_bolla(request.files.get("riscontro"))
    if foto:
        _elimina_bolla(s.riscontro_path)
        s.riscontro_path = foto
    return sum(n for _, n, _ in righe) if righe else None


def _box_entrata(s):
    """3.7.0: i box in cui entra un camion di suinetti, dal riquadro «Box dei suinetti» (_uscita_campi.html,
    stessi campi usc_box/usc_capi delle uscite). Scrive le righe in spostamenti_box, il primo box anche in
    box_destinazione. Ritorna il totale dei capi dei box, o None se non ne è stato indicato nessuno."""
    from app.models import SpostamentoBox
    righe = []
    for box, capi in zip(request.form.getlist("usc_box"), request.form.getlist("usc_capi")):
        if not box:
            continue
        box = int(box)
        if any(b == box for b, _ in righe):
            raise ValueError(f"Il box {box} è indicato due volte.")
        n = int(capi) if capi.strip() else 0
        if n <= 0:
            raise ValueError(f"Indica quanti capi entrano nel box {box}.")
        righe.append((box, n))
    s.box_svuotati = [SpostamentoBox(box_numero=b, capi=n, svuotato=False) for b, n in righe]
    s.numero_bolla = s.riscontro_data = s.capi_riscontrati = s.peso_morto_kg = None
    if not righe:
        return None
    s.box_destinazione = righe[0][0]
    s.capannone_destinazione = CAP_PER_BOX.get(righe[0][0])
    s.box_origine = s.capannone_origine = None
    return sum(n for _, n in righe)


def _rimetti_uscita(presenti, s):
    """Rimette nel conteggio `presenti` i capi dell'uscita `s`, per modificarla: il conteggio li ha già tolti."""
    for box, n in ([(r.box_numero, r.capi) for r in s.box_svuotati] or [(s.box_origine, s.quantita)]):
        if box:
            presenti[box] = presenti.get(box, 0) + n


@bp.route("/spostamenti/conteggio")
@login_required
def spostamenti_conteggio():
    """Capi per box alla data indicata (?data=AAAA-MM-GG), per il selettore dei box del camion.
    Con ?escludi=<id> di un'uscita già registrata i suoi capi tornano nei box, come prima di caricarla."""
    _check_allevamento()
    from app.models import Spostamento
    escludi = request.args.get("escludi", type=int)
    s = db.session.get(Spostamento, escludi) if escludi else None
    ciclo = s.ciclo if s else _ciclo_scelto()
    if not ciclo:
        return jsonify({})
    try:
        giorno = date.fromisoformat(request.args.get("data", ""))
    except ValueError:
        giorno = None
    presenti = _live_count(ciclo, al_giorno=giorno)
    if s and s.tipo == "uscita" and (giorno is None or s.data <= giorno):
        _rimetti_uscita(presenti, s)
    elif s and s.tipo == "entrata" and (giorno is None or s.data <= giorno):   # i box come prima dell'arrivo
        for box, n in ([(r.box_numero, r.capi) for r in s.box_svuotati] or [(s.box_destinazione, s.quantita)]):
            if box:
                presenti[box] = max(presenti.get(box, 0) - n, 0)
    return jsonify({str(b): n for b, n in presenti.items()})


def _svuota_campi_uscita(s):
    """Uno spostamento che non è (più) un'uscita non ha box del camion né riscontro."""
    s.box_svuotati = []
    s.numero_bolla = s.riscontro_data = s.capi_riscontrati = s.peso_morto_kg = None


@bp.route("/spostamenti/new", methods=["POST"])
@login_required
def spostamenti_new():
    _check_allevamento()
    from app.models import Spostamento
    ciclo = _ciclo_scelto()
    if not ciclo:
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.spostamenti"))

    try:
        data_str = request.form.get("data", str(date.today()))
        tipo = request.form["tipo"]
        qty = int(request.form["quantita"])
        motivo = request.form.get("motivo", "").strip() or None
        note = request.form.get("note", "").strip() or None

        box_orig = request.form.get("box_origine")
        box_dest = request.form.get("box_destinazione")
        cap_orig = request.form.get("capannone_origine")
        cap_dest = request.form.get("capannone_destinazione")

        # Un capannone intero non si sposta mai tutto insieme: il box è sempre obbligatorio.
        # Per un'uscita basta anche l'elenco dei box svuotati dal camion (vedi _campi_uscita).
        box_del_camion = any(request.form.getlist("usc_box"))
        if tipo == "interno" and not box_orig:
            raise ValueError("Il box di origine è obbligatorio.")
        if tipo == "uscita" and not box_orig and not box_del_camion:
            raise ValueError("Indica il box di origine o i box svuotati dal camion.")
        if tipo == "interno" and not box_dest:
            raise ValueError("Il box di destinazione è obbligatorio.")
        if tipo == "entrata" and not box_dest and not box_del_camion:
            raise ValueError("Scegli i box in cui entrano i suinetti.")

        categoria_uscita = None
        peso_medio = None
        if tipo == "uscita":
            categoria_uscita = request.form.get("categoria_uscita", "").strip()
            if categoria_uscita not in CATEGORIE_USCITA:
                raise ValueError("Seleziona la categoria dell'uscita.")
        if tipo in ("entrata", "uscita"):
            peso_val = request.form.get("peso_medio_kg", "").strip()
            peso_medio = float(peso_val.replace(",", ".")) if peso_val else None
        if tipo == "entrata" and not peso_medio:
            # 3.7.9: età e peso dei box, finché non si fa un censimento, vengono da qui
            raise ValueError("Inserisci il peso medio della bolla: da lì si ricavano età e peso dei box.")

        s = Spostamento(
            ciclo_id=ciclo.id,
            data=date.fromisoformat(data_str),
            tipo=tipo, quantita=qty, motivo=motivo, note=note,
            box_origine=int(box_orig) if box_orig else None,
            box_destinazione=int(box_dest) if box_dest else None,
            capannone_origine=int(cap_orig) if cap_orig else None,
            capannone_destinazione=int(cap_dest) if cap_dest else None,
            categoria_uscita=categoria_uscita,
            peso_medio_kg=peso_medio,
            bolla_path=_salva_bolla(request.files.get("bolla")) if tipo in ("entrata", "uscita") else None,
        )
        if tipo == "uscita":
            totale_box = _campi_uscita(s, ciclo, s.data)
            if totale_box:                      # con i box indicati i capi del camion sono la loro somma
                s.quantita = qty = totale_box
        elif tipo == "entrata":
            totale_box = _box_entrata(s)
            if totale_box:                      # come per le uscite: i capi entrati sono la somma dei box
                s.quantita = qty = totale_box
        if tipo in ("interno", "uscita") and not s.box_svuotati and s.box_origine:
            controlla_capi(ciclo, s.data, qty, box=s.box_origine,
                           cosa="capi in uscita" if tipo == "uscita" else "capi da spostare")
        db.session.add(s)
        if tipo in ("entrata", "uscita"):
            _aggiungi_pagine_modello4(s, request.files.getlist("modello4"))
        db.session.commit()
        flash(f"Spostamento registrato: {qty} capi ({tipo}).", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")

    return redirect(url_for("allevamento.spostamenti"))


@bp.route("/spostamenti/<int:sp_id>/edit", methods=["POST"])
@login_required
def spostamenti_edit(sp_id):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Spostamento
    s = db.session.get(Spostamento, sp_id)
    if not s:
        flash("Spostamento non trovato.", "danger")
        return redirect(url_for("allevamento.spostamenti"))

    try:
        data_str = request.form.get("data", "").strip()
        tipo = request.form["tipo"]
        qty = int(request.form["quantita"])
        motivo = request.form.get("motivo", "").strip() or None
        note = request.form.get("note", "").strip() or None

        box_orig = request.form.get("box_origine")
        box_dest = request.form.get("box_destinazione")
        cap_orig = request.form.get("capannone_origine")
        cap_dest = request.form.get("capannone_destinazione")

        box_del_camion = any(request.form.getlist("usc_box"))
        if tipo == "interno" and not box_orig:
            raise ValueError("Il box di origine è obbligatorio.")
        if tipo == "uscita" and not box_orig and not box_del_camion:
            raise ValueError("Indica il box di origine o i box svuotati dal camion.")
        if tipo == "interno" and not box_dest:
            raise ValueError("Il box di destinazione è obbligatorio.")
        if tipo == "entrata" and not box_dest and not box_del_camion:
            raise ValueError("Scegli i box in cui entrano i suinetti.")

        categoria_uscita = None
        peso_medio = None
        if tipo == "uscita":
            categoria_uscita = request.form.get("categoria_uscita", "").strip()
            if categoria_uscita not in CATEGORIE_USCITA:
                raise ValueError("Seleziona la categoria dell'uscita.")
        if tipo in ("entrata", "uscita"):
            peso_val = request.form.get("peso_medio_kg", "").strip()
            peso_medio = float(peso_val.replace(",", ".")) if peso_val else None
        if tipo == "entrata" and not peso_medio:
            # 3.7.9: età e peso dei box, finché non si fa un censimento, vengono da qui
            raise ValueError("Inserisci il peso medio della bolla: da lì si ricavano età e peso dei box.")

        nuova_data = date.fromisoformat(data_str)
        if tipo in ("interno", "uscita") and "usc_box" not in request.form and box_orig and \
                (nuova_data, tipo, int(box_orig), qty) != (s.data, s.tipo, s.box_origine, s.quantita):
            vecchio = [(r.box_numero, r.capi) for r in s.box_svuotati] or [(s.box_origine, s.quantita)]
            controlla_capi(s.ciclo, nuova_data, qty, box=int(box_orig),
                           rimetti=vecchio if s.tipo in ("interno", "uscita") and s.data <= nuova_data else [],
                           cosa="capi in uscita" if tipo == "uscita" else "capi da spostare")
        s.data = nuova_data
        # i campi delle uscite ci sono solo nel modulo di un'uscita (usc_box presente): se mancano non li tocco
        if tipo == "uscita" and "usc_box" in request.form:
            totale_box = _campi_uscita(s, s.ciclo, s.data, escludi_id=s.id)
            if totale_box:
                qty = totale_box
        elif tipo == "entrata" and "usc_box" in request.form:
            totale_box = _box_entrata(s)
            if totale_box:
                qty = totale_box
        elif tipo == "interno":
            _svuota_campi_uscita(s)
        s.tipo = tipo
        s.quantita = qty
        s.motivo = motivo
        s.note = note
        if not (tipo == "uscita" and s.box_svuotati):   # con i box del camion l'origine è il primo box (_campi_uscita)
            s.box_origine = int(box_orig) if box_orig else None
            s.capannone_origine = int(cap_orig) if cap_orig else None
        if not (tipo == "entrata" and s.box_svuotati):  # con i box dei suinetti la destinazione è il primo box
            s.box_destinazione = int(box_dest) if box_dest else None
            s.capannone_destinazione = int(cap_dest) if cap_dest else None
        s.categoria_uscita = categoria_uscita
        s.peso_medio_kg = peso_medio
        db.session.commit()
        flash("Spostamento aggiornato.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")

    return redirect(url_for("allevamento.spostamenti"))


@bp.route("/spostamenti/<int:sp_id>/bolla", methods=["POST"])
@login_required
def spostamenti_bolla(sp_id):
    _check_allevamento()
    from app.models import Spostamento
    s = db.session.get(Spostamento, sp_id)
    if not s:
        return jsonify(error="Spostamento non trovato."), 404
    path = _salva_bolla(request.files.get("bolla"))
    if not path:
        return jsonify(error="File non valido (usa jpg, png, webp o pdf)."), 400
    _elimina_bolla(s.bolla_path)
    s.bolla_path = path
    db.session.commit()
    return jsonify(ok=True, path=path)


# ── Modello 4 (documento di più pagine delle entrate e uscite) ────────────

def _aggiungi_pagine_modello4(s, files):
    """Aggiunge in coda le pagine caricate (foto o PDF). Ritorna (aggiunte, scartate)."""
    from app.models import PaginaModello4
    ultimo = max((p.ordine for p in s.pagine_modello4), default=0)
    aggiunte = scartate = 0
    chi = current_user.display_name or current_user.username
    for f in files:
        if not f or not f.filename:
            continue
        path = _salva_bolla(f)
        if not path:
            scartate += 1
            continue
        ultimo += 1
        s.pagine_modello4.append(PaginaModello4(path=path, ordine=ultimo, caricato_da=chi))
        aggiunte += 1
    return aggiunte, scartate


@bp.route("/spostamenti/<int:sp_id>/modello4")
@login_required
def spostamenti_modello4(sp_id):
    _check_allevamento()
    from app.models import Spostamento
    s = db.session.get(Spostamento, sp_id) or abort(404)
    return render_template("allevamento/modello4.html", s=s)


@bp.route("/spostamenti/<int:sp_id>/modello4", methods=["POST"])
@login_required
def spostamenti_modello4_carica(sp_id):
    _check_allevamento()
    from app.models import Spostamento
    s = db.session.get(Spostamento, sp_id)
    if not s:
        return jsonify(error="Spostamento non trovato."), 404
    aggiunte, scartate = _aggiungi_pagine_modello4(s, request.files.getlist("pagine"))
    db.session.commit()
    if not aggiunte:
        return jsonify(error="Nessun file valido (usa foto jpg, png, webp o pdf)."), 400
    return jsonify(ok=True, aggiunte=aggiunte, scartate=scartate, pagine=len(s.pagine_modello4))


@bp.route("/spostamenti/<int:sp_id>/modello4/<int:pid>/elimina", methods=["POST"])
@login_required
def spostamenti_modello4_elimina(sp_id, pid):
    _check_allevamento()
    from app.models import PaginaModello4
    p = db.session.get(PaginaModello4, pid)
    if not p or p.spostamento_id != sp_id:
        abort(404)
    _elimina_bolla(p.path)
    db.session.delete(p)
    db.session.commit()
    flash("Pagina eliminata.", "success")
    return redirect(url_for("allevamento.spostamenti_modello4", sp_id=sp_id))


@bp.route("/spostamenti/<int:sp_id>/modello4/pdf")
@login_required
def spostamenti_modello4_pdf(sp_id):
    """Tutte le pagine del Modello 4 in un unico PDF, nell'ordine di caricamento."""
    _check_allevamento()
    import io
    from flask import send_file
    from PIL import Image, ImageOps
    from pypdf import PdfReader, PdfWriter
    from app.models import Spostamento
    s = db.session.get(Spostamento, sp_id) or abort(404)
    if not s.pagine_modello4:
        abort(404)
    out = PdfWriter()
    for p in s.pagine_modello4:
        percorso = os.path.join(current_app.config["UPLOAD_FOLDER"], p.path)
        try:
            if percorso.lower().endswith(".pdf"):
                for pagina in PdfReader(percorso).pages:
                    out.add_page(pagina)
            else:
                img = ImageOps.exif_transpose(Image.open(percorso)).convert("RGB")
                buf = io.BytesIO()
                img.save(buf, format="PDF", resolution=150)
                buf.seek(0)
                for pagina in PdfReader(buf).pages:
                    out.add_page(pagina)
        except (OSError, ValueError) as e:
            current_app.logger.warning(f"Modello 4: pagina {p.id} non leggibile ({e})")
    risultato = io.BytesIO()
    out.write(risultato)
    risultato.seek(0)
    nome = f"Modello4_{s.data.strftime('%Y-%m-%d')}_{s.tipo}_{s.quantita}capi.pdf"
    return send_file(risultato, mimetype="application/pdf", as_attachment=True, download_name=nome)


@bp.route("/spostamenti/<int:sp_id>/delete", methods=["POST"])
@login_required
def spostamenti_delete(sp_id):
    _check_allevamento()
    from app.models import Spostamento
    s = db.session.get(Spostamento, sp_id)
    if s:
        _elimina_bolla(s.bolla_path)
        for p in s.pagine_modello4:
            _elimina_bolla(p.path)
        db.session.delete(s)
        db.session.commit()
        flash("Spostamento eliminato.", "success")
    return redirect(url_for("allevamento.spostamenti"))


# ── Consegne ───────────────────────────────────────────────────────────────

@bp.route("/consegne")
@login_required
def consegne():
    _check_allevamento()
    from app.models import ConsegnaSiero, ConsegnaMangime, SpeditoreSiero
    from app.services.allevamento_scorte import (
        stato_mangime, stato_siero, scarto_consegna_siero, get_setting_float, attribuzione_siero, per_pasto,
    )
    ciclo = _ciclo_scelto()

    tab = request.args.get("tab", "siero")
    siero_list = ConsegnaSiero.query.filter_by(
        ciclo_id=ciclo.id if ciclo else -1
    ).order_by(ConsegnaSiero.data.desc()).all() if ciclo else []
    mangime_list = ConsegnaMangime.query.filter_by(
        ciclo_id=ciclo.id if ciclo else -1
    ).order_by(ConsegnaMangime.data.desc()).all() if ciclo else []

    # round(): la somma di float (es. 45.5 + 30.25) può introdurre residui
    # binari tipo 88.05000000000001, visibili altrimenti nel totale.
    tot_siero = round(sum(c.quantita_qli for c in siero_list), 2)
    tot_mangime = round(sum(c.quantita_qli for c in mangime_list), 2)
    tot_fuori_cucina = round(sum(c.fuori_cucina_qli or 0 for c in mangime_list), 2)

    from datetime import time as dt_time
    time_min = dt_time(0, 0)
    soglia_scarto_siero_q = get_setting_float("allevamento_soglia_scarto_siero_q")
    scarti_siero = {
        c.id: scarto_consegna_siero(c, soglia_scarto_siero_q)
        for c in siero_list if c.data_esaurimento
    }

    # righe delle fatture di siero abbinate alle consegne (solo per l'admin: sono importi)
    fatture_siero = None
    if ciclo and tab == "siero" and current_user.role == "admin":
        from app.services.siero_fatture import controllo, riepilogo
        fatture_siero = controllo(ciclo)
        fatture_siero["riepilogo"] = riepilogo(ciclo, fatture_siero)

    return render_template("allevamento/consegne.html",
                           ciclo=ciclo, tab=tab, fatture_siero=fatture_siero,
                           siero_list=siero_list, mangime_list=mangime_list,
                           tot_siero=tot_siero, tot_mangime=tot_mangime, tot_fuori_cucina=tot_fuori_cucina,
                           scorta_mangime=stato_mangime(ciclo.id if ciclo and ciclo.in_avvio else None),
                           scorta_siero=stato_siero(),
                           scarti_siero=scarti_siero,
                           speditori=SpeditoreSiero.query.order_by(SpeditoreSiero.azienda, SpeditoreSiero.indirizzo).all(),
                           attribuzione_siero={cid: dict(v, a_cisterna_vuota=per_pasto(v["a_cisterna_vuota"]))
                                               for cid, v in attribuzione_siero()["carichi"].items()},
                           ultima_consegna_siero_id=next((c.id for c in sorted(
                               siero_list, key=lambda c: (c.data, c.ora or time_min, c.id), reverse=True)), None),
                           oggi=date.today())


@bp.route("/consegne/siero/fatture/leggi", methods=["POST"])
@login_required
def consegne_siero_fatture_leggi():
    """Legge subito le fatture di siero non ancora lette (lo stesso controllo che gira ogni mattina),
    oppure, con rileggi=1, rilegge tutte quelle dei fornitori di siero."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.services import siero_fatture as F
    try:
        if request.form.get("rileggi") == "1":
            lette = [f for f in F.fatture_fornitori() if F.leggi_fattura(f) is not None]
            F.abbina()
        else:
            lette = F.controlla_nuove(avvisa=False)
        flash(f"Fatture di siero lette: {len(lette)}." if lette else "Nessuna fattura di siero nuova da leggere.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore nella lettura delle fatture: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="siero"))


@bp.route("/consegne/siero/fattura/<int:fid>")
@login_required
def consegne_siero_fattura_pdf(fid):
    """Il PDF di una fattura di siero, aperto nel browser (solo admin, solo fornitori di siero)."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.services import siero_fatture as F
    f = next((x for x in F.fatture_fornitori() if x.id == fid), None)
    if not f:
        abort(404)
    if not f.xml_path or not os.path.exists(f.xml_path):
        flash(f"Il file della fattura {f.invoice_number} non è disponibile.", "warning")
        return redirect(url_for("allevamento.consegne", tab="siero"))
    pdf = f.xml_path.lower().endswith(".pdf")
    return send_file(f.xml_path, mimetype="application/pdf" if pdf else "application/xml",
                     download_name=f"fattura-{f.invoice_number}.{'pdf' if pdf else 'xml'}", as_attachment=False)


@bp.route("/consegne/siero/fatture/<azione>", methods=["POST"])
@login_required
def consegne_siero_fatture_azione(azione):
    """Azioni sulle discrepanze tra fatture e consegne: abbina (riga + consegna), scollega, bolla."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.services import siero_fatture as F
    try:
        riga_id = request.form.get("riga_id", type=int)
        if azione == "abbina":
            r = F.abbina_manuale(riga_id, request.form.get("consegna_id", type=int))
            flash(f"Bolla {r.ddt} del {r.data.strftime('%d/%m')} abbinata alla consegna del {r.consegna.data.strftime('%d/%m')}.", "success")
        elif azione == "scollega":
            r = F.scollega(riga_id)
            flash(f"Bolla {r.ddt} del {r.data.strftime('%d/%m')} scollegata: resta da abbinare a mano.", "success")
        elif azione == "bolla":
            r = F.scrivi_bolla(riga_id)
            flash(f"Numero di bolla {r.ddt} scritto nella consegna del {r.consegna.data.strftime('%d/%m')}.", "success")
        else:
            abort(404)
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("allevamento.consegne", tab="siero", fatture=1) + "#fatture-siero")


@bp.route("/mangime/ricalibra", methods=["POST"])
@login_required
def mangime_ricalibra():
    _check_allevamento()
    from datetime import datetime, time as dt_time
    from app.models import CalibrazioneGiacenza
    try:
        valore = float(request.form["valore_q"].strip().replace(",", "."))
        data_str = request.form.get("data", str(date.today()))
        ora_str = request.form.get("ora", "").strip()
        if not ora_str:
            raise ValueError("L'ora è obbligatoria.")
        h, m = ora_str.split(":")
        timestamp = datetime.combine(date.fromisoformat(data_str), dt_time(int(h), int(m)))
        operatore = request.form.get("operatore", "").strip() or None
        note = request.form.get("note", "").strip() or None

        ciclo = _ciclo_scelto()       # un ciclo in avvio ricalibra il suo conto (silo dei piccoli)
        db.session.add(CalibrazioneGiacenza(
            tipo="mangime", valore_q=valore, timestamp=timestamp,
            operatore=operatore, note=note, ciclo_id=ciclo.id if ciclo and ciclo.in_avvio else None,
        ))
        db.session.commit()
        flash(f"Giacenza mangime ricalibrata a {valore} q.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="mangime"))


def _speditore_campi_da_form(prefisso=""):
    azienda = request.form.get(prefisso + "azienda", "").strip()
    if not azienda:
        raise ValueError("Il nome dell'azienda speditrice è obbligatorio.")
    return dict(
        azienda=azienda,
        indirizzo=request.form.get(prefisso + "indirizzo", "").strip() or None,
        tipo_siero=request.form.get(prefisso + "tipo_siero", "").strip() or None,
        note=request.form.get(prefisso + "note", "").strip() or None,
    )


def _speditore_esistente(campi):
    """Speditore con stessa azienda e stesso indirizzo (senza badare a maiuscole):
    stessa azienda con sede diversa è un altro speditore."""
    from app.models import SpeditoreSiero
    return SpeditoreSiero.query.filter(
        db.func.lower(SpeditoreSiero.azienda) == campi["azienda"].lower(),
        db.func.lower(db.func.coalesce(SpeditoreSiero.indirizzo, "")) == (campi["indirizzo"] or "").lower(),
    ).first()


def _speditore_id_da_form():
    """Legge lo speditore scelto nel modal consegna siero. Con "nuovo" crea
    l'anagrafica al volo dai campi speditore_* (o riusa quella con stessa azienda e indirizzo)."""
    from app.models import SpeditoreSiero
    valore = request.form.get("speditore_id", "").strip()
    if valore == "nuovo":
        campi = _speditore_campi_da_form("speditore_")
        esistente = _speditore_esistente(campi)
        if esistente:
            return esistente.id
        s = SpeditoreSiero(**campi)
        db.session.add(s)
        db.session.flush()
        return s.id
    return int(valore) if valore else None


@bp.route("/consegne/speditori/new", methods=["POST"])
@login_required
def speditori_new():
    _check_allevamento()
    from app.models import SpeditoreSiero
    try:
        campi = _speditore_campi_da_form()
        if _speditore_esistente(campi):
            raise ValueError(f"Speditore \"{SpeditoreSiero(**campi).etichetta}\" già presente.")
        db.session.add(SpeditoreSiero(**campi))
        db.session.commit()
        flash(f"Speditore {campi['azienda']} aggiunto.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="siero") + "#speditori")


@bp.route("/consegne/speditori/<int:sid>/edit", methods=["POST"])
@login_required
def speditori_edit(sid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import SpeditoreSiero
    s = db.session.get(SpeditoreSiero, sid)
    if not s:
        flash("Speditore non trovato.", "danger")
        return redirect(url_for("allevamento.consegne", tab="siero") + "#speditori")
    try:
        campi = _speditore_campi_da_form()
        doppione = _speditore_esistente(campi)
        if doppione and doppione.id != sid:
            raise ValueError(f"Speditore \"{SpeditoreSiero(**campi).etichetta}\" già presente.")
        for k, v in campi.items():
            setattr(s, k, v)
        db.session.commit()
        flash("Speditore aggiornato.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="siero") + "#speditori")


@bp.route("/consegne/speditori/<int:sid>/delete", methods=["POST"])
@login_required
def speditori_delete(sid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import SpeditoreSiero
    s = db.session.get(SpeditoreSiero, sid)
    if s:
        if s.consegne:
            flash(f"Impossibile eliminare {s.etichetta}: è usato in {len(s.consegne)} consegne.", "danger")
        else:
            db.session.delete(s)
            db.session.commit()
            flash("Speditore eliminato.", "success")
    return redirect(url_for("allevamento.consegne", tab="siero") + "#speditori")


def avvisi_nuovo_carico_siero(carico):
    """Dopo aver registrato un carico di siero, segnala i pasti il cui siero potrebbe essere
    finito nel carico sbagliato per colpa dell'orario (vedi attribuzione_siero):
    - pasti a cisterna vuota attribuiti automaticamente a questo carico;
    - l'ultimo pasto con siero nelle 3 ore prima dell'arrivo, rimasto nel carico precedente:
      potrebbe essere stato rimandato per aspettare lo scarico (se il pasto è di molte ore
      prima, es. pasto 1 con carico alle 10, è normale che resti nel carico precedente).
    Ritorna una lista di messaggi (vuota se non c'è niente da segnalare)."""
    from app.services.allevamento_scorte import (
        attribuzione_siero, invalida_attribuzione_siero, _inizio_carico, orario_pasto_str, per_pasto,
    )
    invalida_attribuzione_siero()
    att = attribuzione_siero()
    giorno = lambda d: "di oggi" if d == date.today() else f"del {d.strftime('%d/%m')}"
    avvisi = []
    # pasto diviso tra questo carico e il precedente (linee partite prima e dopo l'ora del carico): giusto
    # se il siero è stato scaricato a metà pasto (27/10), sbagliato se è stato scaricato dopo il pasto
    nuove = {(v["data"], v["pasto"]): v for v in att["carichi"].get(carico.id, {}).get("pasti", [])}
    for cid, v in att["carichi"].items():
        if cid == carico.id:
            continue
        for p in per_pasto(v["pasti"]):
            if (p["data"], p["pasto"]) in nuove:
                dopo = sorted(x["linea"] for x in att["carichi"][carico.id]["pasti"]
                              if (x["data"], x["pasto"]) == (p["data"], p["pasto"]))
                avvisi.append(
                    f"Il pasto {p['pasto']} {giorno(p['data'])} è diviso tra due carichi: "
                    f"{'linee' if len(p['linee']) > 1 else 'linea'} {', '.join(map(str, sorted(p['linee'])))} sul carico "
                    f"precedente, {'linee' if len(dopo) > 1 else 'linea'} {', '.join(map(str, dopo))} "
                    f"su questo (partite dopo le {_inizio_carico(carico):%H:%M}). Va bene se il siero è stato scaricato a "
                    f"metà pasto; se è stato scaricato dopo, correggi l'ora del carico.")
    for p in per_pasto(att["carichi"].get(carico.id, {}).get("a_cisterna_vuota", [])):
        avvisi.append(
            f"Il pasto {p['pasto']} {giorno(p['data'])} ({p['istante'].strftime('%H:%M')}) risulta dato a cisterna "
            f"vuota: i suoi {p['siero']:.1f} q di siero sono stati attribuiti a questo carico. "
            f"Se l'orario era diverso, indicalo in Alimentazione."
        )
    arrivo = _inizio_carico(carico)
    prima = [
        p for cid, v in att["carichi"].items() if cid != carico.id
        for p in per_pasto(v["pasti"])
        if p["data"] == arrivo.date() and arrivo - timedelta(hours=3) <= p["istante"] < arrivo
        and not p["orario_effettivo"]
    ]
    if prima:
        p = max(prima, key=lambda x: x["istante"])
        avvisi.append(
            f"Il pasto {p['pasto']} {giorno(p['data'])} (orario standard {orario_pasto_str(p['pasto'])}) è stato "
            f"conteggiato nel carico precedente. Se è stato dato dopo l'arrivo di questo carico, "
            f"indica l'orario effettivo in Alimentazione."
        )
    return avvisi


@bp.route("/consegne/siero/new", methods=["POST"])
@login_required
def consegne_siero_new():
    _check_allevamento()
    from app.models import ConsegnaSiero
    from app.services.allevamento_scorte import chiudi_consegne_siero_precedenti
    ciclo = _ciclo_scelto()
    ajax = request.headers.get("X-Requested-With") == "fetch"
    if not ciclo:
        if ajax:
            return jsonify(error="Nessun ciclo attivo."), 400
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.consegne", tab="siero"))
    try:
        from datetime import time as dt_time
        data_str = request.form.get("data", str(date.today()))
        ora_str = request.form.get("ora", "").strip()
        if not ora_str:
            raise ValueError("L'ora della consegna è obbligatoria: serve per chiudere con precisione il carico precedente.")
        ora = dt_time.fromisoformat(ora_str)
        qty = float(request.form["quantita_qli"])
        ss = request.form.get("perc_sostanza_secca", "").strip()
        data_consegna = date.fromisoformat(data_str)
        c = ConsegnaSiero(
            ciclo_id=ciclo.id, data=data_consegna, ora=ora,
            quantita_qli=qty,
            perc_sostanza_secca=float(ss) if ss else None,
            lotto=request.form.get("lotto", "").strip() or None,
            speditore_id=_speditore_id_da_form(),
            trasportatore=request.form.get("trasportatore", "").strip() or None,
            note=request.form.get("note", "").strip() or None,
            bolla_path=_salva_bolla(request.files.get("bolla")),
        )
        db.session.add(c)
        # La cisterna viene sempre svuotata prima del carico: chiude il periodo precedente.
        chiudi_consegne_siero_precedenti(data_consegna, ora)
        db.session.commit()
        from app.services.allevamento_pasti import dopo_modifica_carichi_siero
        dopo_modifica_carichi_siero()
        for avviso in avvisi_nuovo_carico_siero(c):
            flash(avviso, "warning")
        if ajax:
            return jsonify(id=c.id, redirect=url_for("allevamento.consegne", tab="siero"))
        flash(f"Consegna siero registrata: {qty} qli.", "success")
    except Exception as e:
        db.session.rollback()
        if ajax:
            return jsonify(error=str(e)), 400
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="siero"))


@bp.route("/consegne/siero/<int:cid>/edit", methods=["POST"])
@login_required
def consegne_siero_edit(cid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from datetime import time as dt_time
    from app.models import ConsegnaSiero
    c = db.session.get(ConsegnaSiero, cid)
    if not c:
        flash("Consegna non trovata.", "danger")
        return redirect(url_for("allevamento.consegne", tab="siero"))
    try:
        data_str = request.form.get("data", "").strip()
        ora_str = request.form.get("ora", "").strip()
        if not data_str or not ora_str:
            raise ValueError("Data e ora sono obbligatorie.")
        c.data = date.fromisoformat(data_str)
        c.ora = dt_time.fromisoformat(ora_str)
        c.quantita_qli = float(request.form["quantita_qli"])
        ss = request.form.get("perc_sostanza_secca", "").strip()
        c.perc_sostanza_secca = float(ss) if ss else None
        c.lotto = request.form.get("lotto", "").strip() or None
        c.speditore_id = _speditore_id_da_form()
        c.trasportatore = request.form.get("trasportatore", "").strip() or None
        c.note = request.form.get("note", "").strip() or None
        db.session.commit()
        from app.services.allevamento_pasti import dopo_modifica_carichi_siero
        dopo_modifica_carichi_siero()
        flash("Consegna siero aggiornata.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="siero"))


@bp.route("/consegne/siero/<int:cid>/bolla", methods=["POST"])
@login_required
def consegne_siero_bolla(cid):
    _check_allevamento()
    from app.models import ConsegnaSiero
    c = db.session.get(ConsegnaSiero, cid)
    if not c:
        return jsonify(error="Consegna non trovata."), 404
    path = _salva_bolla(request.files.get("bolla"))
    if not path:
        return jsonify(error="File non valido (usa jpg, png, webp o pdf)."), 400
    _elimina_bolla(c.bolla_path)
    c.bolla_path = path
    db.session.commit()
    return jsonify(ok=True, path=path)


@bp.route("/consegne/siero/<int:cid>/delete", methods=["POST"])
@login_required
def consegne_siero_delete(cid):
    _check_allevamento()
    from app.models import ConsegnaSiero
    c = db.session.get(ConsegnaSiero, cid)
    if c:
        _elimina_bolla(c.bolla_path)
        db.session.delete(c)
        db.session.commit()
        from app.services.allevamento_pasti import dopo_modifica_carichi_siero
        dopo_modifica_carichi_siero()
        flash("Consegna siero eliminata.", "success")
    return redirect(url_for("allevamento.consegne", tab="siero"))


@bp.route("/consegne/siero/<int:cid>/chiudi", methods=["POST"])
@login_required
def consegne_siero_chiudi(cid):
    _check_allevamento()
    from app.models import ConsegnaSiero
    c = db.session.get(ConsegnaSiero, cid)
    if not c:
        flash("Consegna non trovata.", "danger")
        return redirect(url_for("allevamento.consegne", tab="siero"))
    try:
        from datetime import datetime, time as dt_time
        data_str = request.form.get("data_esaurimento", str(date.today()))
        ora_str = request.form.get("ora_esaurimento", "").strip()
        c.data_esaurimento = date.fromisoformat(data_str)
        c.ora_esaurimento = dt_time.fromisoformat(ora_str) if ora_str else datetime.now().time().replace(microsecond=0)
        db.session.commit()
        from app.services.allevamento_pasti import dopo_modifica_carichi_siero
        dopo_modifica_carichi_siero()
        flash("Cisterna segnata come vuota.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="siero"))


@bp.route("/consegne/siero/<int:cid>/riapri", methods=["POST"])
@login_required
def consegne_siero_riapri(cid):
    """Carico chiuso per sbaglio (es. 23/10, chiuso a pasto in corso): torna in corso. Solo l'ultimo carico
    arrivato. Si toglie anche il "cisterna vuota" del servizio dell'impianto, altrimenti al pasto dopo
    direbbe "ancora vuota" invece di accorgersi che il siero c'è, e si ricalcolano siero e Brix dei pasti."""
    _check_allevamento()
    from app.models import ConsegnaSiero, Setting
    c = db.session.get(ConsegnaSiero, cid)
    ultima = ConsegnaSiero.query.order_by(ConsegnaSiero.data.desc(), ConsegnaSiero.ora.desc(), ConsegnaSiero.id.desc()).first()
    if not c or not ultima or c.id != ultima.id:
        flash("Si può riaprire solo l'ultimo carico arrivato.", "warning")
        return redirect(url_for("allevamento.consegne", tab="siero"))
    c.data_esaurimento = c.ora_esaurimento = None
    vuoto = db.session.get(Setting, "impianto_vuoto_siero")
    if vuoto:
        db.session.delete(vuoto)
    db.session.commit()
    from app.services.allevamento_pasti import dopo_modifica_carichi_siero
    dopo_modifica_carichi_siero()
    flash("Carico riaperto: il siero dei prossimi pasti viene contato su questo carico.", "success")
    return redirect(url_for("allevamento.consegne", tab="siero"))


@bp.route("/consegne/mangime/new", methods=["POST"])
@login_required
def consegne_mangime_new():
    _check_allevamento()
    from app.models import ConsegnaMangime
    ciclo = _ciclo_scelto()
    ajax = request.headers.get("X-Requested-With") == "fetch"
    if not ciclo:
        if ajax:
            return jsonify(error="Nessun ciclo attivo."), 400
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.consegne", tab="mangime"))
    try:
        from datetime import time as dt_time
        data_str = request.form.get("data", str(date.today()))
        ora_str = request.form.get("ora", "").strip()
        if not ora_str:
            raise ValueError("L'ora della consegna è obbligatoria.")
        ora = dt_time.fromisoformat(ora_str)
        qty = float(request.form["quantita_qli"])
        c = ConsegnaMangime(
            ciclo_id=ciclo.id, data=date.fromisoformat(data_str), ora=ora,
            quantita_qli=qty, fuori_cucina_qli=_fuori_cucina(qty),
            tipo_mangime=request.form.get("tipo_mangime", "").strip() or None,
            numero_bolla=request.form.get("numero_bolla", "").strip() or None,
            fornitore=request.form.get("fornitore", "").strip() or None,
            note=request.form.get("note", "").strip() or None,
            bolla_path=_salva_bolla(request.files.get("bolla")),
        )
        db.session.add(c)
        db.session.commit()
        if ajax:
            return jsonify(id=c.id, redirect=url_for("allevamento.consegne", tab="mangime"))
        flash(f"Consegna mangime registrata: {qty} qli.", "success")
    except Exception as e:
        db.session.rollback()
        if ajax:
            return jsonify(error=str(e)), 400
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="mangime"))


def _fuori_cucina(qty):
    """«di cui fuori cucina» dal modulo (3.6.2): vuoto o 0 = niente; non più della bolla."""
    testo = (request.form.get("fuori_cucina_qli") or "").strip().replace(",", ".")
    if not testo:
        return None
    v = float(testo)
    if v < 0 or v > qty:
        raise ValueError("La parte fuori cucina deve stare tra 0 e la quantità della bolla.")
    return v or None


@bp.route("/consegne/mangime/<int:cid>/edit", methods=["POST"])
@login_required
def consegne_mangime_edit(cid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from datetime import time as dt_time
    from app.models import ConsegnaMangime
    c = db.session.get(ConsegnaMangime, cid)
    if not c:
        flash("Consegna non trovata.", "danger")
        return redirect(url_for("allevamento.consegne", tab="mangime"))
    try:
        data_str = request.form.get("data", "").strip()
        ora_str = request.form.get("ora", "").strip()
        if not data_str or not ora_str:
            raise ValueError("Data e ora sono obbligatorie.")
        c.data = date.fromisoformat(data_str)
        c.ora = dt_time.fromisoformat(ora_str)
        c.quantita_qli = float(request.form["quantita_qli"])
        c.fuori_cucina_qli = _fuori_cucina(c.quantita_qli)
        c.tipo_mangime = request.form.get("tipo_mangime", "").strip() or None
        c.numero_bolla = request.form.get("numero_bolla", "").strip() or None
        c.fornitore = request.form.get("fornitore", "").strip() or None
        c.note = request.form.get("note", "").strip() or None
        db.session.commit()
        flash("Consegna mangime aggiornata.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.consegne", tab="mangime"))


@bp.route("/consegne/mangime/<int:cid>/bolla", methods=["POST"])
@login_required
def consegne_mangime_bolla(cid):
    _check_allevamento()
    from app.models import ConsegnaMangime
    c = db.session.get(ConsegnaMangime, cid)
    if not c:
        return jsonify(error="Consegna non trovata."), 404
    path = _salva_bolla(request.files.get("bolla"))
    if not path:
        return jsonify(error="File non valido (usa jpg, png, webp o pdf)."), 400
    _elimina_bolla(c.bolla_path)
    c.bolla_path = path
    db.session.commit()
    return jsonify(ok=True, path=path)


@bp.route("/consegne/mangime/<int:cid>/delete", methods=["POST"])
@login_required
def consegne_mangime_delete(cid):
    _check_allevamento()
    from app.models import ConsegnaMangime
    c = db.session.get(ConsegnaMangime, cid)
    if c:
        _elimina_bolla(c.bolla_path)
        db.session.delete(c)
        db.session.commit()
        flash("Consegna mangime eliminata.", "success")
    return redirect(url_for("allevamento.consegne", tab="mangime"))


# ── Alimentazione ──────────────────────────────────────────────────────────

@bp.route("/alimentazione")
@login_required
def alimentazione():
    _check_allevamento()
    from app.models import UsoPasto
    ciclo = _ciclo_scelto()

    data_str = request.args.get("data", str(_oggi_del_ciclo(ciclo)))
    try:
        data_sel = date.fromisoformat(data_str)
    except ValueError:
        data_sel = _oggi_del_ciclo(ciclo)

    from app.services.allevamento_scorte import pasto_avvenuto, orario_pasto_str, orario_effettivo
    avvenuto = {pasto: pasto_avvenuto(data_sel, pasto) for pasto in [1, 2, 3]}
    orari_standard = {pasto: orario_pasto_str(pasto) for pasto in [1, 2, 3]}
    orari_effettivi = {pasto: orario_effettivo(data_sel, pasto) for pasto in [1, 2, 3]}
    # letture dell'impianto di alimentazione del giorno (solo con il collegamento attivo)
    from app.models import ImpiantoLinea
    from app.services.impianto import modalita as modalita_impianto, MANUALE
    letture_impianto = [] if modalita_impianto() == MANUALE else ImpiantoLinea.query.filter_by(
        data=data_sel).order_by(ImpiantoLinea.orario_pasto, ImpiantoLinea.linea).all()

    pasti = {}
    if ciclo:
        for p in UsoPasto.query.filter_by(ciclo_id=ciclo.id, data=data_sel).all():
            pasti[(p.pasto, p.linea)] = p

    # Totali giornalieri per linea
    totali = {linea: {"mangime": 0, "siero": 0, "acqua": 0} for linea in [1, 2, 3]}
    for (pasto, linea), p in pasti.items():
        totali[linea]["mangime"] += p.mangime_qli or 0
        totali[linea]["siero"] += p.siero_qli or 0
        totali[linea]["acqua"] += p.acqua_qli or 0

    # Totali per pasto (somma delle 3 linee) e totale giornaliero complessivo
    totale_per_pasto = {pasto: {"mangime": 0, "siero": 0, "acqua": 0} for pasto in [1, 2, 3]}
    for (pasto, linea), p in pasti.items():
        totale_per_pasto[pasto]["mangime"] += p.mangime_qli or 0
        totale_per_pasto[pasto]["siero"] += p.siero_qli or 0
        totale_per_pasto[pasto]["acqua"] += p.acqua_qli or 0

    totale_giorno = {"mangime": 0, "siero": 0, "acqua": 0}
    for t in totali.values():
        totale_giorno["mangime"] += t["mangime"]
        totale_giorno["siero"] += t["siero"]
        totale_giorno["acqua"] += t["acqua"]

    # Tipo mangime e % sostanza secca siero: dall'ultima consegna, informativi
    tipo_mangime_attuale = None
    perc_ss_siero_attuale = None
    perc_sostituzione = {linea: None for linea in [1, 2, 3]}
    if ciclo:
        from app.services.allevamento_pasti import (
            ultimo_tipo_mangime, ultima_perc_sostanza_secca_siero, calcola_perc_siero,
        )
        tipo_mangime_attuale = ultimo_tipo_mangime(ciclo.id)
        perc_ss_siero_attuale = ultima_perc_sostanza_secca_siero(ciclo.id)
        for linea in [1, 2, 3]:
            perc_sostituzione[linea] = calcola_perc_siero(
                totali[linea]["mangime"], totali[linea]["siero"], perc_ss_siero_attuale
            )

    # Sostanza secca (kg) per pasto/linea e per capo, con i capi presenti quel giorno
    from app.services.allevamento_scorte import get_setting_float
    perc_ss_mangime = get_setting_float("allevamento_perc_ss_mangime") or 100
    capi_linea = {linea: 0 for linea in [1, 2, 3]}
    if ciclo:
        for box, capi in _live_count(ciclo, al_giorno=data_sel).items():
            if box in LINEA_PER_BOX:
                capi_linea[LINEA_PER_BOX[box]] += capi
    capi_totali = sum(capi_linea.values())

    def _ss_kg(p):
        """kg di s.s. di un pasto/linea; None se c'è siero ma non si conosce il suo Brix."""
        if p is None or (p.mangime_qli is None and p.siero_qli is None):
            return None
        brix = p.perc_ss_siero_rif if p.perc_ss_siero_rif is not None else perc_ss_siero_attuale
        if p.siero_qli and brix is None:
            return None
        return (p.mangime_qli or 0) * 100 * perc_ss_mangime / 100 + (p.siero_qli or 0) * 100 * (brix or 0) / 100

    def _per_capo(kg, capi):
        return kg / capi if kg is not None and capi else None

    def _liquido_kg(p):
        """kg di liquido di un pasto/linea: acqua + parte acqua del siero; None se manca il Brix del siero."""
        if p is None or (p.mangime_qli is None and p.siero_qli is None):
            return None
        brix = p.perc_ss_siero_rif if p.perc_ss_siero_rif is not None else perc_ss_siero_attuale
        if p.siero_qli and brix is None:
            return None
        return (p.acqua_qli or 0) * 100 + (p.siero_qli or 0) * 100 * (1 - (brix or 0) / 100)

    ss = {}  # chiavi (pasto, linea), (pasto, "tot"), ("giorno", linea), ("giorno", "tot") -> (kg, kg per capo)
    for pasto in [1, 2, 3]:
        for linea in [1, 2, 3]:
            kg = _ss_kg(pasti.get((pasto, linea)))
            ss[(pasto, linea)] = (kg, _per_capo(kg, capi_linea[linea]))
    for pasto in [1, 2, 3]:
        valori = [ss[(pasto, l)][0] for l in [1, 2, 3] if ss[(pasto, l)][0] is not None]
        kg = sum(valori) if valori else None
        ss[(pasto, "tot")] = (kg, _per_capo(kg, capi_totali))
    for chiave in [1, 2, 3, "tot"]:
        valori = [ss[(p, chiave)][0] for p in [1, 2, 3] if ss[(p, chiave)][0] is not None]
        kg = sum(valori) if valori else None
        ss[("giorno", chiave)] = (kg, _per_capo(kg, capi_totali if chiave == "tot" else capi_linea[chiave]))

    # rapporto di diluizione: kg di liquido ogni 10 kg di sostanza secca (sul PC "rapporto 10:32"),
    # stesse chiavi di ss; sulle somme si calcola dai totali di liquido e sostanza secca
    liq_ss = {}
    for pasto in [1, 2, 3]:
        for linea in [1, 2, 3]:
            p = pasti.get((pasto, linea))
            liq_ss[(pasto, linea)] = (_liquido_kg(p), _ss_kg(p))
    def _somma(chiavi):
        coppie = [liq_ss[k] for k in chiavi if liq_ss[k][0] is not None and liq_ss[k][1]]
        return (sum(c[0] for c in coppie), sum(c[1] for c in coppie)) if coppie else (None, None)
    for pasto in [1, 2, 3]:
        liq_ss[(pasto, "tot")] = _somma([(pasto, l) for l in [1, 2, 3]])
    for linea in [1, 2, 3]:
        liq_ss[("giorno", linea)] = _somma([(p, linea) for p in [1, 2, 3]])
    liq_ss[("giorno", "tot")] = _somma([(p, l) for p in [1, 2, 3] for l in [1, 2, 3]])
    rapporto = {k: (l / s * 10 if l is not None and s else None) for k, (l, s) in liq_ss.items()}
    # rapporto impostato sul PC: quello della ricetta letta con ogni linea (giorno per giorno); per le linee
    # di oggi non ancora lette, quello della ricetta in uso adesso. Sulle somme solo se è uguale per tutte.
    imp = {}
    if modalita_impianto() != MANUALE:
        import json
        from app.models import Setting, ImpiantoLinea
        for l in ImpiantoLinea.query.filter(ImpiantoLinea.data == data_sel, ImpiantoLinea.pasto.isnot(None),
                                            ImpiantoLinea.rapporto.isnot(None)).all():
            imp[(l.pasto, l.linea)] = l.rapporto
        # linee senza lettura (inserite a mano o recuperate dai consumi del PC): la ricetta vale per tutto il
        # pasto, quindi quella delle altre linee dello stesso pasto, o del giorno se è stata sempre la stessa
        del_giorno = set(imp.values())
        for pasto in [1, 2, 3]:
            del_pasto = {v for (p, _), v in imp.items() if p == pasto}
            for linea in [1, 2, 3]:
                if (pasto, linea) not in imp and (len(del_pasto) == 1 or (not del_pasto and len(del_giorno) == 1)):
                    imp[(pasto, linea)] = next(iter(del_pasto or del_giorno))
        if data_sel == date.today():
            r = db.session.get(Setting, "impianto_ricetta")
            attuale = (json.loads(r.value) if r and r.value else {}).get("rapporto")
            for pasto in [1, 2, 3]:
                for linea in [1, 2, 3]:
                    imp.setdefault((pasto, linea), attuale)
    def _comune(chiavi):
        v = {imp.get(k) for k in chiavi}
        return v.pop() if len(v) == 1 else None
    for pasto in [1, 2, 3]:
        imp[(pasto, "tot")] = _comune([(pasto, l) for l in [1, 2, 3]])
    for linea in [1, 2, 3]:
        imp[("giorno", linea)] = _comune([(p, linea) for p in [1, 2, 3]])
    imp[("giorno", "tot")] = _comune([(p, l) for p in [1, 2, 3] for l in [1, 2, 3]])

    return render_template("allevamento/alimentazione.html",
                           ciclo=ciclo, data_sel=data_sel, pasti=pasti, avvenuto=avvenuto,
                           totali=totali, tipo_mangime_attuale=tipo_mangime_attuale,
                           perc_ss_siero_attuale=perc_ss_siero_attuale,
                           perc_sostituzione=perc_sostituzione,
                           totale_per_pasto=totale_per_pasto, totale_giorno=totale_giorno,
                           ss=ss, capi_linea=capi_linea, capi_totali=capi_totali,
                           rapporto=rapporto, rapporto_imp=imp,
                           schede_siero=_schede_siero(ciclo, data_sel, perc_ss_siero_attuale, perc_ss_mangime),
                           perc_ss_mangime=perc_ss_mangime,
                           orari_standard=orari_standard, orari_effettivi=orari_effettivi,
                           letture_impianto=letture_impianto, impianto_attivo=modalita_impianto() != MANUALE,
                           ciclo_in_avvio=_ciclo_in_avvio(), ciclo_attivo=_get_ciclo_attivo())


def _schede_siero(ciclo, giorno, brix_carico, perc_ss_mangime):
    from app.services.allevamento_siero_schede import schede
    from app.services.impianto import modalita as modalita_impianto, MANUALE
    try:
        return schede(ciclo, giorno, modalita_impianto() != MANUALE, brix_carico, perc_ss_mangime or 100)
    except Exception:
        current_app.logger.exception("schede Brix/sostituzione non calcolate")
        return None


@bp.route("/alimentazione/orario", methods=["POST"])
@login_required
def alimentazione_orario():
    """Registra (o toglie, con ora vuota) l'orario effettivo di un pasto in un giorno.
    Vedi il docstring di services/allevamento_scorte.py per dove viene usato."""
    _check_allevamento()
    from datetime import time as dt_time
    from app.models import OrarioPastoEffettivo
    data_str = request.form.get("data", str(date.today()))
    try:
        data_pasto = date.fromisoformat(data_str)
        pasto = int(request.form.get("pasto", 0))
        if pasto not in (1, 2, 3):
            raise ValueError("Pasto non valido.")
        ora_str = request.form.get("ora", "").strip()
        riga = OrarioPastoEffettivo.query.filter_by(data=data_pasto, pasto=pasto).first()
        if ora_str:
            ora = dt_time.fromisoformat(ora_str)
            if riga:
                riga.ora = ora
            else:
                riga = OrarioPastoEffettivo(data=data_pasto, pasto=pasto, ora=ora)
                db.session.add(riga)
            riga.operatore = current_user.display_name or current_user.username
            flash(f"Pasto {pasto} del {data_pasto.strftime('%d/%m')}: orario effettivo {ora.strftime('%H:%M')}.", "success")
        elif riga:
            db.session.delete(riga)
            flash(f"Pasto {pasto} del {data_pasto.strftime('%d/%m')}: torna all'orario standard.", "success")
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.alimentazione", data=data_str))


@bp.route("/analisi")
@login_required
def analisi():
    _check_allevamento()
    from app.services.allevamento_analisi import dati_analisi
    ciclo = _ciclo_scelto()
    return render_template("allevamento/analisi.html", ciclo=ciclo,
                           dati=dati_analisi(ciclo) if ciclo else None)


@bp.route("/alimentazione/new", methods=["POST"])
@login_required
def alimentazione_new():
    _check_allevamento()
    from app.services.allevamento_pasti import registra_pasto
    ciclo = _ciclo_scelto()
    if not ciclo:
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.alimentazione"))

    try:
        data_str = request.form.get("data", str(date.today()))
        data_pasto = date.fromisoformat(data_str)

        for linea in [1, 2, 3]:
            for pasto in [1, 2, 3]:
                if request.form.get(f"touched_{pasto}_{linea}") != "1":
                    continue  # cella non modificata dall'utente: resta una stima aggiornabile

                mang = request.form.get(f"mang_{pasto}_{linea}", "").strip()
                siero = request.form.get(f"siero_{pasto}_{linea}", "").strip()
                acqua = request.form.get(f"acqua_{pasto}_{linea}", "").strip()

                registra_pasto(
                    ciclo_id=ciclo.id, data=data_pasto, pasto=pasto, linea=linea,
                    mangime_qli=float(mang) if mang else None,
                    siero_qli=float(siero) if siero else None,
                    acqua_qli=float(acqua) if acqua else None,
                )

        db.session.commit()
        flash("Dati alimentazione salvati.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")

    return redirect(url_for("allevamento.alimentazione", data=data_str))


# ── Razione Box ────────────────────────────────────────────────────────────

def _finalizza_razioni_passate(ciclo):
    """Per ogni box, materializza una riga reale (stimato=True) per ogni
    giorno passato (prima di oggi) senza un inserimento esplicito, copiando
    l'ultimo valore noto — stessa filosofia già usata per i pasti
    (allevamento_pasti._rifornisci_stime): oggi resta sempre libero/
    modificabile, solo il passato viene "chiuso". Idempotente: i giorni
    già presenti (manuali o già finalizzati prima) vengono saltati."""
    from app.models import RazioneBox
    oggi = date.today()

    righe = RazioneBox.query.filter_by(ciclo_id=ciclo.id).order_by(RazioneBox.data).all()
    per_box = {}
    for r in righe:
        per_box.setdefault(r.box_numero, {})[r.data] = r.percentuale

    for b, valori in per_box.items():
        cursore = min(valori)
        ultimo_valore = valori[cursore]
        while True:
            prossimo = cursore + timedelta(days=1)
            if prossimo >= oggi:
                break
            cursore = prossimo
            if cursore in valori:
                ultimo_valore = valori[cursore]
            else:
                db.session.add(RazioneBox(
                    ciclo_id=ciclo.id, data=cursore, box_numero=b,
                    percentuale=ultimo_valore, stimato=True,
                ))
                valori[cursore] = ultimo_valore
    db.session.commit()


@bp.route("/razione")
@login_required
def razione():
    _check_allevamento()
    from app.models import RazioneBox
    ciclo = _get_ciclo_attivo()

    if ciclo:
        _finalizza_razioni_passate(ciclo)

    settimana_offset = int(request.args.get("settimana", 0))
    oggi = date.today()
    lun = oggi - timedelta(days=oggi.weekday()) + timedelta(weeks=settimana_offset)
    giorni = [lun + timedelta(days=i) for i in range(7)]

    # Tutto lo storico fino a fine settimana visualizzata: serve per poter
    # ereditare il valore anche da settimane precedenti (non solo dal
    # giorno prima nella stessa griglia), altrimenti il lunedì di ogni
    # nuova settimana appare vuoto anche se il box aveva un valore.
    razioni_raw = RazioneBox.query.filter(
        RazioneBox.ciclo_id == ciclo.id if ciclo else False,
        RazioneBox.data <= giorni[-1],
    ).order_by(RazioneBox.data).all() if ciclo else []

    storico = {}  # {box: [(data, perc, stimato), ...]} ordinato per data
    for r in razioni_raw:
        storico.setdefault(r.box_numero, []).append((r.data, r.percentuale, r.stimato))

    # {box: {data: {perc, stimato}}} solo valori esplicitamente presenti quel giorno
    # (per i giorni passati, dopo la finalizzazione, sono sempre presenti)
    razioni = {}
    # {box: {data: perc}} valore ereditato ma non ancora salvato (solo oggi/futuro nella griglia)
    ereditate = {}
    for b, punti in storico.items():
        for g in giorni:
            esplicito = next(((p, s) for d, p, s in punti if d == g), None)
            if esplicito is not None:
                razioni.setdefault(b, {})[g] = {"perc": esplicito[0], "stimato": esplicito[1]}
            precedenti = [p for d, p, s in punti if d < g]
            if precedenti:
                ereditate.setdefault(b, {})[g] = precedenti[-1]

    return render_template("allevamento/razione.html",
                           ciclo=ciclo, giorni=giorni, razioni=razioni, ereditate=ereditate,
                           settimana_offset=settimana_offset,
                           BOX_PER_CAP=BOX_PER_CAP, CAPANNONI=CAPANNONI,
                           lun=lun, GIORNI_SETTIMANA=GIORNI_SETTIMANA)


@bp.route("/razione/save", methods=["POST"])
@login_required
def razione_save():
    _check_allevamento()
    from app.models import RazioneBox
    ciclo = _get_ciclo_attivo()
    if not ciclo:
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.razione"))

    try:
        settimana_offset = int(request.form.get("settimana_offset", 0))
        oggi = date.today()
        lun = oggi - timedelta(days=oggi.weekday()) + timedelta(weeks=settimana_offset)
        giorni = [lun + timedelta(days=i) for i in range(7)]

        salvati = 0
        for b in range(1, 55):
            for g in giorni:
                key = f"raz_{b}_{g.isoformat()}"
                val = request.form.get(key, "").strip()
                if not val:
                    continue
                try:
                    perc = float(val)
                except ValueError:
                    continue

                esistente = RazioneBox.query.filter_by(
                    ciclo_id=ciclo.id, data=g, box_numero=b
                ).first()
                if esistente:
                    esistente.percentuale = perc
                    esistente.stimato = False
                else:
                    db.session.add(RazioneBox(
                        ciclo_id=ciclo.id, data=g, box_numero=b, percentuale=perc, stimato=False,
                    ))
                salvati += 1

        db.session.commit()
        flash(f"Razione salvata per {salvati} celle.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")

    return redirect(url_for("allevamento.razione", settimana=settimana_offset))


@bp.route("/razione/da-pc", methods=["POST"])
@login_required
def razione_da_pc():
    """Legge la % di razione di ogni box dal PC di alimentazione e la salva per oggi (bianco, come
    inserita a mano) nei box dove è diversa da quella in vigore. Dal giorno dopo vale la solita copia."""
    _check_allevamento()
    from app.models import RazioneBox
    from app.services.impianto import crea_lettore
    ciclo = _get_ciclo_attivo()
    if not ciclo:
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.razione"))
    lettore = crea_lettore()
    if lettore is None:
        flash("Collegamento al PC di alimentazione non attivo (modalità manuale).", "warning")
        return redirect(url_for("allevamento.razione"))
    try:
        pc = lettore.razione_per_box()
    except Exception as e:
        flash(f"Lettura dal PC non riuscita: {e}", "danger")
        return redirect(url_for("allevamento.razione"))
    finally:
        lettore.chiudi()

    oggi = date.today()
    cambiati = []
    for b in sorted(b for boxes in BOX_PER_CAP.values() for b in boxes):
        if b not in pc:
            continue
        perc = float(pc[b])
        ultima = RazioneBox.query.filter(RazioneBox.ciclo_id == ciclo.id, RazioneBox.box_numero == b,
                                         RazioneBox.data <= oggi).order_by(RazioneBox.data.desc()).first()
        if ultima and ultima.percentuale == perc:
            continue
        if ultima and ultima.data == oggi:
            ultima.percentuale, ultima.stimato = perc, False
        else:
            db.session.add(RazioneBox(ciclo_id=ciclo.id, data=oggi, box_numero=b, percentuale=perc, stimato=False))
        cambiati.append(f"{b}: {ultima.percentuale:g} → {perc:g}" if ultima else f"{b}: {perc:g}")
    db.session.commit()
    if cambiati:
        flash(f"Razione letta dal PC e salvata per oggi in {len(cambiati)} box ({', '.join(cambiati)}).", "success")
    else:
        flash("Razione letta dal PC: è già uguale a quella del gestionale, nessuna modifica.", "info")
    return redirect(url_for("allevamento.razione"))


# ── Trattamenti ────────────────────────────────────────────────────────────

# _stato_trattamento: in app/services/allevamento_trattamenti.py (stato_trattamento, 3.1.4)
from app.services.allevamento_trattamenti import stato_trattamento as _stato_trattamento  # noqa: E402


@bp.route("/box/<int:box_numero>/ultimo-peso")
@login_required
def box_ultimo_peso(box_numero):
    _check_allevamento()
    from app.models import Censimento, CensimentoBox
    ciclo = _ciclo_scelto()
    peso = None
    if ciclo:
        riga = (
            CensimentoBox.query.join(Censimento)
            .filter(
                Censimento.ciclo_id == ciclo.id,
                CensimentoBox.box_numero == box_numero,
                CensimentoBox.peso_stimato_kg.isnot(None),
            )
            .order_by(Censimento.data.desc(), Censimento.id.desc())
            .first()
        )
        peso = riga.peso_stimato_kg if riga else None
    return jsonify(peso_stimato_kg=peso)


@bp.route("/trattamenti")
@login_required
def trattamenti():
    _check_allevamento()
    from app.models import Trattamento, Medicinale
    from app.services.allevamento_trattamenti import ambito, caps_di, quantita
    ciclo = _ciclo_scelto()

    lista = Trattamento.query.filter_by(
        ciclo_id=ciclo.id if ciclo else -1
    ).order_by(Trattamento.data_inizio.desc(), Trattamento.id.desc()).all() if ciclo else []

    stati = {t.id: _stato_trattamento(t) for t in lista}
    medicinali = Medicinale.query.filter_by(attivo=True).order_by(Medicinale.nome).all()
    gruppi = {}     # gruppo -> nomi dei medicinali dati insieme allo stesso animale
    for t in lista:
        if t.gruppo:
            gruppi.setdefault(t.gruppo, []).append(t.medicinale.nome)
    # un blocco per animale (o gruppo di animali): i medicinali dati insieme stanno nello stesso blocco,
    # così due animali con due medicinali ciascuno sono 2 blocchi e non 4 righe uguali
    animali = {}
    for t in lista:
        animali.setdefault(t.gruppo or f"t{t.id}", []).append(t)
    animali = [sorted(ts, key=lambda t: t.id) for ts in animali.values()]
    conteggi = {"da_ripetere": sum(any(stati[t.id]["da_ripetere"] for t in ts) for ts in animali),
                "sospensione": sum(any(stati[t.id]["in_sospensione"] for t in ts) for ts in animali),
                "in_corso": sum(any(not stati[t.id]["completo"] for t in ts) for ts in animali)}

    return render_template("allevamento/trattamenti.html",
                           ciclo=ciclo, lista=lista, stati=stati, medicinali=medicinali, gruppi=gruppi, animali=animali, conteggi=conteggi,
                           BOX_PER_CAP=BOX_PER_CAP, CAPANNONI=CAPANNONI, ambito=ambito, caps_di=caps_di,
                           quantita=quantita, oggi=date.today())


def _ambito_trattamento_da_form():
    """(box, cap, capannoni) dal modulo: il campo capannone vale "1".."7", "piu" (più capannoni, spuntati
    nelle caselle `capannoni`) o "tutti" (tutto l'allevamento)."""
    from app.services.allevamento_trattamenti import normalizza_ambito
    box = request.form.get("box_numero", "").strip()
    cap = request.form.get("capannone_numero", "").strip()
    if cap == "tutti":
        return normalizza_ambito(None, None, CAPANNONI)
    if cap == "piu":
        caps = request.form.getlist("capannoni")
        if not caps:
            raise ValueError("Spunta almeno un capannone.")
        return normalizza_ambito(None, None, caps)
    return normalizza_ambito(int(box) if box else None, int(cap) if cap else None)


@bp.route("/trattamenti/capi")
@login_required
def trattamenti_capi():
    """Capi presenti e peso medio per precompilare il modulo: ?box=N, oppure ?cap=1&cap=2 (capannoni interi)."""
    _check_allevamento()
    from app.services.allevamento_trattamenti import capi_e_peso
    ciclo = _ciclo_scelto()
    box = request.args.get("box", type=int)
    caps = request.args.getlist("cap", type=int)
    boxes = [box] if box else [b for c in caps for b in BOX_PER_CAP.get(c, [])]
    if not ciclo or not boxes:
        return jsonify(capi=None, peso_stimato_kg=None)
    capi, peso = capi_e_peso(ciclo, boxes)
    return jsonify(capi=capi, peso_stimato_kg=peso)


@bp.route("/trattamenti/new", methods=["POST"])
@login_required
def trattamenti_new():
    _check_allevamento()
    from app.models import Trattamento, Somministrazione, Medicinale
    ciclo = _ciclo_scelto()
    if not ciclo:
        flash("Nessun ciclo attivo.", "danger")
        return redirect(url_for("allevamento.trattamenti"))

    try:
        from app.services.allevamento_trattamenti import crea_trattamenti
        box, cap, caps = _ambito_trattamento_da_form()
        data_inizio = date.fromisoformat(request.form.get("data_inizio", str(date.today())))
        qty = int(request.form["numero_animali"])
        peso_val = request.form.get("peso_medio_kg", "").strip()
        peso_medio_kg = float(peso_val.replace(",", ".")) if peso_val else None

        # uno o più medicinali per lo stesso animale (righe del modulo, campi ripetuti)
        medicinali = []
        ids, mls = request.form.getlist("medicinale_id"), request.form.getlist("ml_per_kg")
        gss, gsps = request.form.getlist("giorni_somministrazione"), request.form.getlist("giorni_sospensione")
        for k, mid in enumerate(ids):
            if not mid:
                continue
            medicinale = db.session.get(Medicinale, int(mid))
            if not medicinale:
                raise ValueError("Medicinale non valido.")
            ml_val = (mls[k] if k < len(mls) else "").strip()
            medicinali.append((
                medicinale,
                float(ml_val.replace(",", ".")) if ml_val else medicinale.ml_per_kg,
                int((gss[k] if k < len(gss) else "") or medicinale.giorni_somministrazione),
                int((gsps[k] if k < len(gsps) else "") or medicinale.giorni_sospensione)))
        creati = crea_trattamenti(ciclo.id, medicinali, box, cap,
                                  qty, peso_medio_kg, data_inizio, request.form.get("operatore", "").strip() or None,
                                  request.form.get("note", "").strip() or None,
                                  request.form.get("colore", "").strip() or None,
                                  segno=request.form.get("segno", "").strip() or None, capannoni=caps)
        db.session.commit()
        nomi = ", ".join(t.medicinale.nome for t in creati)
        from app.services.allevamento_trattamenti import segno_di, testo_marcatore
        marc = testo_marcatore(creati[0].colore, segno_di(creati[0])) or "senza marcatore"
        flash(f"Trattamento registrato: {nomi}, {qty} {'capo' if qty == 1 else 'capi'}, {marc}.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")

    return redirect(url_for("allevamento.trattamenti"))


@bp.route("/trattamenti/colori/<int:box>")
@login_required
def trattamenti_colori(box):
    """Marcatori (colore + segno) già in uso nel box (trattamenti in corso) e quello proposto."""
    _check_allevamento()
    from app.services.allevamento_trattamenti import marcatori_in_uso, marcatore_suggerito, testo_marcatore
    ciclo = _ciclo_scelto()
    if not ciclo:
        return jsonify(in_uso=[], suggerito=None)
    colore, segno = marcatore_suggerito(ciclo.id, box)
    return jsonify(in_uso=[testo_marcatore(c, s) for c, s in marcatori_in_uso(ciclo.id, box)],
                   suggerito={"colore": colore, "segno": segno} if colore else None)


@bp.route("/trattamenti/<int:tid>/edit", methods=["POST"])
@login_required
def trattamenti_edit(tid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Trattamento, Medicinale
    t = db.session.get(Trattamento, tid)
    if not t:
        flash("Trattamento non trovato.", "danger")
        return redirect(url_for("allevamento.trattamenti"))

    try:
        medicinale_id = int(request.form["medicinale_id"])
        medicinale = db.session.get(Medicinale, medicinale_id)
        if not medicinale:
            raise ValueError("Medicinale non valido.")

        box, cap, caps = _ambito_trattamento_da_form()

        data_str = request.form.get("data_inizio", str(t.data_inizio))
        data_inizio = date.fromisoformat(data_str)
        qty = int(request.form["numero_animali"])
        operatore = request.form.get("operatore", "").strip() or None
        note = request.form.get("note", "").strip() or None

        ml_val = request.form.get("ml_per_kg", "").strip()
        ml_per_kg = float(ml_val.replace(",", ".")) if ml_val else medicinale.ml_per_kg
        giorni_somm = int(request.form.get("giorni_somministrazione") or medicinale.giorni_somministrazione)
        giorni_sosp = int(request.form.get("giorni_sospensione") or medicinale.giorni_sospensione)
        peso_val = request.form.get("peso_medio_kg", "").strip()
        peso_medio_kg = float(peso_val.replace(",", ".")) if peso_val else None

        if t.medicinale_id != medicinale.id:     # cambiato medicinale: dose a capo o per kg come il nuovo
            t.per_capo = bool(medicinale.per_capo)
        t.medicinale_id = medicinale.id
        t.box_numero = box
        t.capannone_numero = cap
        t.capannoni = caps
        t.numero_animali = qty
        t.peso_medio_kg = peso_medio_kg
        t.operatore = operatore
        t.note = note
        t.ml_per_kg = ml_per_kg
        t.giorni_somministrazione = giorni_somm
        t.giorni_sospensione = giorni_sosp
        colore = request.form.get("colore", "").strip() or None
        segno = request.form.get("segno", "").strip() or None
        if colore not in (None, "blu", "nero", "rosso"):
            raise ValueError("Colore del marcatore non valido.")
        if segno not in (None, "pallino", "riga", "s"):
            raise ValueError("Segno del marcatore non valido.")
        # il marcatore è dell'animale: vale per tutti i medicinali dello stesso gruppo
        compagni = Trattamento.query.filter_by(gruppo=t.gruppo).all() if t.gruppo else [t]
        for x in compagni:
            x.colore = colore
            x.segno = (segno or "pallino") if colore else None

        if t.data_inizio != data_inizio:
            t.data_inizio = data_inizio
            prima = t.somministrazioni.first()  # ordinate per numero_giorno di default (vedi relationship)
            if prima:
                prima.data = data_inizio

        db.session.commit()
        from app.services.allevamento_trattamenti import segno_di, testo_marcatore
        marc = testo_marcatore(t.colore, segno_di(t)) or "senza marcatore"
        flash(f"Trattamento aggiornato: {medicinale.nome}, {qty} {'capo' if qty == 1 else 'capi'}, {marc}.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")

    return redirect(url_for("allevamento.trattamenti"))


@bp.route("/trattamenti/<int:tid>/somministra", methods=["POST"])
@login_required
def trattamenti_somministra(tid):
    _check_allevamento()
    from app.models import Trattamento, Somministrazione
    t = db.session.get(Trattamento, tid)
    if not t:
        flash("Trattamento non trovato.", "danger")
        return redirect(url_for("allevamento.trattamenti"))

    stato = _stato_trattamento(t)
    if stato["completo"]:
        flash("Il corso di cura è già completo.", "warning")
        return redirect(url_for("allevamento.trattamenti"))

    from app.services.allevamento_trattamenti import registra_dosi
    registrate = registra_dosi(t, recupera=request.form.get("recupera") == "1")
    db.session.commit()
    fatte = stato["fatte"] + len(registrate)
    giorni = ", ".join(d.strftime("%d/%m") for d in registrate)
    piu = len(registrate) > 1
    flash(f"{t.medicinale.nome}: {'dosi' if piu else 'dose'} del {giorni} {'registrate' if piu else 'registrata'} "
          f"({fatte}/{stato['totali']}).", "success")
    return redirect(url_for("allevamento.trattamenti"))


@bp.route("/trattamenti/<int:tid>/dosi", methods=["POST"])
@login_required
def trattamenti_dosi(tid):
    """Correzione delle dosi registrate: cambia le date, toglie o aggiunge dosi (rinumerate in ordine di data)."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Trattamento
    from app.services.allevamento_trattamenti import modifica_dosi
    t = db.session.get(Trattamento, tid)
    if not t:
        flash("Trattamento non trovato.", "danger")
        return redirect(url_for("allevamento.trattamenti"))
    try:
        date_dosi = []
        for s in t.somministrazioni.all():
            if request.form.get(f"elimina_{s.id}") == "1":
                continue
            valore = request.form.get(f"data_{s.id}") or s.data.isoformat()
            date_dosi.append(date.fromisoformat(valore))
        for valore in request.form.getlist("nuova_data"):
            if valore:
                date_dosi.append(date.fromisoformat(valore))
        date_dosi = modifica_dosi(t, date_dosi)
        db.session.commit()
        flash(f"{t.medicinale.nome}: dosi corrette, ora {len(date_dosi)}/{t.giorni_somministrazione} "
              f"({', '.join(d.strftime('%d/%m') for d in date_dosi)}).", "success")
    except ValueError as e:
        db.session.rollback()
        flash(str(e) if "isoformat" not in str(e) else "Data non valida.", "danger")
    return redirect(url_for("allevamento.trattamenti"))


@bp.route("/trattamenti/<int:tid>/chiudi", methods=["POST"])
@login_required
def trattamenti_chiudi(tid):
    _check_allevamento()
    from app.models import Trattamento
    t = db.session.get(Trattamento, tid)
    if not t:
        flash("Trattamento non trovato.", "danger")
        return redirect(url_for("allevamento.trattamenti"))

    stato = _stato_trattamento(t)
    if stato["completo"]:
        flash("Il corso di cura è già completo.", "warning")
        return redirect(url_for("allevamento.trattamenti"))

    motivo = request.form.get("motivo", "").strip()
    deceduto = request.form.get("deceduto") == "1"
    riga = f"Chiuso anticipatamente il {date.today().strftime('%d/%m/%Y')}" + (" – animale deceduto" if deceduto else "")
    if motivo:
        riga += f": {motivo}"
    t.note = f"{t.note}\n\n{riga}" if t.note else riga
    t.chiuso_anticipatamente = True
    t.deceduto = deceduto
    db.session.commit()
    flash("Trattamento chiuso" + (" (animale deceduto, nessuna sospensione)." if deceduto else "."), "success")
    return redirect(url_for("allevamento.trattamenti"))


@bp.route("/trattamenti/<int:tid>/delete", methods=["POST"])
@login_required
def trattamenti_delete(tid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Trattamento
    t = db.session.get(Trattamento, tid)
    if t:
        db.session.delete(t)
        db.session.commit()
        flash("Trattamento eliminato.", "success")
    return redirect(url_for("allevamento.trattamenti"))


# ── Medicinali (Impostazioni) ──────────────────────────────────────────────

def _unita_medicinale():
    """(unità, per_capo) dal menu del modulo: "ml"/"g" = per kg, "ml_capo"/"g_capo" = dose fissa a capo."""
    v = request.form.get("unita", "")
    u, _, base = v.partition("_")
    return (u, base == "capo") if u in ("ml", "g") and base in ("", "capo") else (None, False)


@bp.route("/medicinali/new", methods=["POST"])
@login_required
def medicinali_new():
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Medicinale
    try:
        nome = request.form["nome"].strip()
        if not nome:
            raise ValueError("Il nome è obbligatorio.")
        tipo = request.form.get("tipo", "iniettabile").strip() or "iniettabile"
        ml_val = request.form.get("ml_per_kg", "").strip()
        db.session.add(Medicinale(
            nome=nome, tipo=tipo,
            ml_per_kg=float(ml_val.replace(",", ".")) if ml_val else None,
            unita=_unita_medicinale()[0], per_capo=_unita_medicinale()[1],
            giorni_somministrazione=int(request.form.get("giorni_somministrazione") or 1),
            giorni_sospensione=int(request.form.get("giorni_sospensione") or 0),
        ))
        db.session.commit()
        flash(f"Medicinale '{nome}' aggiunto.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.impostazioni"))


@bp.route("/medicinali/<int:mid>/edit", methods=["POST"])
@login_required
def medicinali_edit(mid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Medicinale
    m = db.session.get(Medicinale, mid)
    if not m:
        flash("Medicinale non trovato.", "danger")
        return redirect(url_for("allevamento.impostazioni"))
    try:
        ml_val = request.form.get("ml_per_kg", "").strip()
        m.ml_per_kg = float(ml_val.replace(",", ".")) if ml_val else None
        unita, per_capo = _unita_medicinale()
        if unita:
            m.unita, m.per_capo = unita, per_capo
        m.giorni_somministrazione = int(request.form.get("giorni_somministrazione") or 1)
        m.giorni_sospensione = int(request.form.get("giorni_sospensione") or 0)
        db.session.commit()
        flash(f"Medicinale '{m.nome}' aggiornato.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.impostazioni"))


@bp.route("/medicinali/<int:mid>/delete", methods=["POST"])
@login_required
def medicinali_delete(mid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Medicinale
    m = db.session.get(Medicinale, mid)
    if m:
        m.attivo = False
        db.session.commit()
        flash(f"Medicinale '{m.nome}' disattivato.", "success")
    return redirect(url_for("allevamento.impostazioni"))


# ── Curva di accrescimento (Impostazioni › Curva di accrescimento) ─────────

def _razione_dal_modulo(obbligatoria):
    """Razione (kg al giorno per capo) dal modulo. In produzione la colonna è NOT NULL
    (modulo v1): per i punti nuovi è obbligatoria."""
    testo = (request.form.get("razione_kg_giorno") or "").strip().replace(",", ".")
    if not testo:
        if obbligatoria:
            raise ValueError("Scrivi la razione (kg al giorno per capo).")
        return None
    razione = float(testo)
    if razione < 0:
        raise ValueError("La razione non può essere negativa.")
    return razione


@bp.route("/curva-accrescimento")
@login_required
def curva(dal_pc=None):
    """Pagina della curva: punti modificabili, scaglioni (accrescimento e razione al giorno,
    mangime e indice teorici) e grafici. Calcolo in services/allevamento_curva.py."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import CurvaAccrescimento, Censimento, Spostamento
    from app.services.allevamento_curva import scaglioni, scarti_censimenti, serie_grafico, etichetta, CENSIMENTO
    punti = CurvaAccrescimento.query.order_by(CurvaAccrescimento.eta_giorni).all()
    terne = [(p.eta_giorni, p.peso_kg, p.razione_kg_giorno) for p in punti]
    righe = scaglioni(terne)
    ciclo = _get_ciclo_attivo()
    scarti, oggi_riga, grafico, fine = [], None, None, None
    if ciclo and terne:
        scarti, oggi_riga, grafico, fine = _scarti_curva(ciclo, terne)
    from dataclasses import asdict
    return render_template("allevamento/curva.html", punti=punti, righe=list(zip(punti, righe)),
                           dati_grafici=[asdict(r) for r in righe], dal_pc=dal_pc, ciclo=ciclo, scarti=scarti,
                           oggi_riga=oggi_riga, grafico=grafico, fine=fine, etichetta=etichetta,
                           da_censimento=any(g.arrivo.tipo == CENSIMENTO for r in scarti + ([oggi_riga] if oggi_riga else [])
                                             for g in r.gruppi))


def _scarti_curva(ciclo, terne):
    """Censimenti del ciclo contro la curva teorica (età all'arrivo + giorni passati), la riga di oggi
    (ultimo censimento + aggiornamenti, come la stima della pagina Censimento) e i dati del grafico.
    Calcolo in services/allevamento_curva.py."""
    from app.services.allevamento_curva import scarti_censimenti, serie_grafico
    from app.services import soccida_dati
    censimenti, entrate, interni, sposta = _eventi_arrivi(ciclo)
    uscite = [(s.data, s.peso_medio_kg, {r.box_numero: r.capi for r in s.box_svuotati} or {s.box_origine: s.quantita})
              for s in sposta if s.tipo == "uscita" and s.categoria_uscita == "fine_ciclo"]
    oggi = date.today()
    stima = _stima_censimento(ciclo)["box"]
    stima_oggi = {int(b): (v["stima"]["capi"], v["stima"]["giorni"], v["stima"]["peso"]) for b, v in stima.items()}
    par = soccida_dati.parametri(ciclo, crea=False)
    fine = par.ultimo_carico if par and par.ultimo_carico and par.ultimo_carico > oggi else None
    scarti, oggi_riga, arr = scarti_censimenti(censimenti, entrate, terne, interni=interni, oggi=oggi,
                                               stima_oggi=stima_oggi, fine=fine)
    inizio = min([ciclo.data_inizio] + [a.data for a in arr.values()])
    grafico = serie_grafico(inizio, fine or oggi, scarti, oggi_riga, arr, terne, uscite)
    return scarti, oggi_riga, grafico, fine


@bp.route("/curva-accrescimento/dal-pc")
@login_required
def curva_dal_pc():
    """Legge (sola lettura) la curva usata dai box sul PC dell'impianto e mostra le differenze con quella
    salvata. Si salva solo con «Sostituisci» (curva_dal_pc_salva). Come la «Prova collegamento», è una
    richiesta esplicita dell'amministratore: ci si collega anche con l'impianto in modalità manuale."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    import json
    from app.models import CurvaAccrescimento
    from app.services import impianto as I
    from app.services.allevamento_curva import differenze
    lettore = I.crea_lettore(ignora_modalita=True)
    if lettore is None:
        flash("Collegamento al PC dell'impianto non configurato (Impostazioni › Impianto di alimentazione).", "warning")
        return redirect(url_for("allevamento.curva"))
    try:
        letta = lettore.curva_in_uso(set(CAP_PER_BOX))
    except Exception as e:
        flash(f"Lettura della curva dal PC non riuscita: {e}", "danger")
        return redirect(url_for("allevamento.curva"))
    finally:
        lettore.chiudi()
    if not letta or not letta["punti"]:
        flash("Sul PC nessun box con capi ha una curva di ingrasso.", "warning")
        return redirect(url_for("allevamento.curva"))
    salvati = [(p.eta_giorni, p.peso_kg, p.razione_kg_giorno)
               for p in CurvaAccrescimento.query.order_by(CurvaAccrescimento.eta_giorni)]
    letta["differenze"] = differenze(salvati, letta["punti"])
    letta["json"] = json.dumps(letta["punti"])
    return curva(dal_pc=letta)


@bp.route("/curva-accrescimento/dal-pc", methods=["POST"])
@login_required
def curva_dal_pc_salva():
    """Sostituisce la curva con i punti letti dal PC e mostrati all'amministratore."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    import json
    from app.models import CurvaAccrescimento
    try:
        punti = [(int(e), float(p), float(r)) for e, p, r in json.loads(request.form["punti"])]
        if not punti or any(b[0] <= a[0] for a, b in zip(punti, punti[1:])) or any(p <= 0 or r < 0 for _, p, r in punti):
            raise ValueError("punti non validi")
        esistenti = {c.eta_giorni: c for c in CurvaAccrescimento.query.all()}
        nuove = {e for e, _, _ in punti}
        for e, c in esistenti.items():
            if e not in nuove:
                db.session.delete(c)
        for e, p, r in punti:
            c = esistenti.get(e)
            if c is None:
                db.session.add(CurvaAccrescimento(eta_giorni=e, peso_kg=p, razione_kg_giorno=r))
            else:
                c.peso_kg, c.razione_kg_giorno = p, r
        db.session.commit()
        nome = (request.form.get("nome") or "").strip()
        flash(f"Curva sostituita con quella del PC{' «' + nome + '»' if nome else ''}: {len(punti)} punti, "
              f"da {punti[0][0]} a {punti[-1][0]} giorni.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Curva non salvata: {e}", "danger")
    return redirect(url_for("allevamento.curva"))


@bp.route("/curva-accrescimento/new", methods=["POST"])
@login_required
def curva_new():
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import CurvaAccrescimento
    try:
        eta = int(request.form["eta_giorni"])
        peso = float(request.form["peso_kg"].strip().replace(",", "."))
        razione = _razione_dal_modulo(obbligatoria=True)
        if CurvaAccrescimento.query.filter_by(eta_giorni=eta).first():
            raise ValueError(f"Esiste già un punto a {eta} giorni.")
        db.session.add(CurvaAccrescimento(eta_giorni=eta, peso_kg=peso, razione_kg_giorno=razione))
        db.session.commit()
        flash(f"Punto {eta}gg → {peso}kg, razione {razione}kg aggiunto.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.curva"))


@bp.route("/curva-accrescimento/<int:cid>/edit", methods=["POST"])
@login_required
def curva_edit(cid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import CurvaAccrescimento
    c = db.session.get(CurvaAccrescimento, cid)
    if not c:
        flash("Punto non trovato.", "danger")
        return redirect(url_for("allevamento.curva"))
    try:
        c.peso_kg = float(request.form["peso_kg"].strip().replace(",", "."))
        razione = _razione_dal_modulo(obbligatoria=c.razione_kg_giorno is not None)
        if razione is not None:
            c.razione_kg_giorno = razione
        db.session.commit()
        flash(f"Punto {c.eta_giorni}gg aggiornato.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.curva"))


@bp.route("/curva-accrescimento/<int:cid>/delete", methods=["POST"])
@login_required
def curva_delete(cid):
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import CurvaAccrescimento
    c = db.session.get(CurvaAccrescimento, cid)
    if c:
        db.session.delete(c)
        db.session.commit()
        flash(f"Punto {c.eta_giorni}gg eliminato.", "success")
    return redirect(url_for("allevamento.curva"))


# ── Impostazioni / Cicli ───────────────────────────────────────────────────

@bp.route("/impostazioni")
@login_required
def impostazioni():
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Ciclo, Medicinale, CurvaAccrescimento
    from app.services.allevamento_scorte import get_setting_float, get_setting_int, orario_pasto_str
    from app.services.allevamento_avvisi import orario_avvisi
    ciclo_attivo = _get_ciclo_attivo()
    ciclo_in_avvio = _ciclo_in_avvio()
    avvisi_chiusura = controlli_chiusura(ciclo_attivo) if ciclo_attivo else []
    cicli_precedenti = Ciclo.query.filter_by(attivo=False, in_avvio=False).order_by(Ciclo.data_inizio.desc()).all()
    medicinali = Medicinale.query.filter_by(attivo=True).order_by(Medicinale.nome).all()
    curva_accrescimento = CurvaAccrescimento.query.order_by(CurvaAccrescimento.eta_giorni).all()
    soglia_mangime_pasti = get_setting_int("allevamento_soglia_mangime_pasti") or 0
    soglia_mangime_giorni, soglia_mangime_pasti_extra = divmod(soglia_mangime_pasti, 3)
    scorte_settings = {
        "capacita_mangime_q": get_setting_float("allevamento_capacita_mangime_q"),
        "soglia_mangime_giorni": soglia_mangime_giorni,
        "soglia_mangime_pasti_extra": soglia_mangime_pasti_extra,
        "ordine_mangime_q": get_setting_float("allevamento_ordine_mangime_q"),
        "soglia_scarto_siero_q": get_setting_float("allevamento_soglia_scarto_siero_q"),
        "perc_ss_mangime": get_setting_float("allevamento_perc_ss_mangime"),
        "orario_pasto_1": orario_pasto_str(1),
        "orario_pasto_2": orario_pasto_str(2),
        "orario_pasto_3": orario_pasto_str(3),
        "orario_avvisi": orario_avvisi(),
    }
    # impianto di alimentazione (collegamento opzionale)
    import os
    from app.models import ImpiantoControllo, ImpiantoEvento
    from app.services import impianto as I
    impianto = {k: I.impostazione(k) for k in I.DEFAULTS}
    impianto_info = {
        "modalita": I.NOMI_MODALITA, "tipi": I.TIPI, "fasi": I.NOMI_FASI,
        "chiave_pubblica": I.chiave_pubblica(),
        "ultimo_controllo": ImpiantoControllo.query.order_by(ImpiantoControllo.istante.desc()).first(),
        "anomalie": ImpiantoEvento.query.filter_by(anomalia=True).order_by(ImpiantoEvento.istante.desc()).limit(8).all(),
        "ultima_prova": os.path.exists(os.path.join(I.cartella_dati(), "ultima_prova.png")),
    }
    return render_template("allevamento/impostazioni.html",
                           ciclo_attivo=ciclo_attivo, cicli_precedenti=cicli_precedenti,
                           ciclo_in_avvio=ciclo_in_avvio, avvisi_chiusura=avvisi_chiusura,
                           scorte_settings=scorte_settings, medicinali=medicinali,
                           curva_accrescimento=curva_accrescimento,
                           impianto=impianto, impianto_info=impianto_info,
                           oggi=date.today())


@bp.route("/ciclo/new", methods=["POST"])
@login_required
def ciclo_new():
    """Nuovo ciclo: attivo se non ce n'è un altro, altrimenti «in avvio» (cicli accavallati, 3.5.0):
    si inseriscono i suoi dati dalle pagine e diventa attivo alla chiusura del vecchio."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.models import Ciclo
    try:
        nome = request.form["nome"].strip()
        if not nome:
            raise ValueError("Il nome del ciclo è obbligatorio.")
        data_inizio = date.fromisoformat(request.form["data_inizio"])
        note = request.form.get("note", "").strip() or None
        attivo = _get_ciclo_attivo()
        if attivo and _ciclo_in_avvio():
            raise ValueError("C'è già un ciclo in avvio: chiudi prima il ciclo attivo.")
        db.session.add(Ciclo(nome=nome, data_inizio=data_inizio, attivo=attivo is None, in_avvio=attivo is not None,
                             note=note))
        db.session.commit()
        if attivo:
            flash(f"Ciclo «{nome}» aperto in avvio: sceglilo in alto nelle pagine per inserire i suoi dati. "
                  f"Bot, PC e avvisi restano su «{attivo.nome}» finché non lo chiudi.", "success")
        else:
            flash(f"Ciclo «{nome}» creato e attivato.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.impostazioni"))


def controlli_chiusura(ciclo):
    """Avvisi prima di chiudere un ciclo (non bloccano)."""
    from app.models import Spostamento, Trattamento
    from app.services.allevamento_trattamenti import stato_trattamento
    from app.services.allevamento_scorte import consegna_siero_aperta
    avvisi = []
    capi = sum(_live_count(ciclo).values())
    if capi:
        avvisi.append(f"Secondo il gestionale ci sono ancora {capi} capi.")
    # 3.7.8: come la Soccida (Carico.riscontrato): capi riscontrati e peso morto, solo per i grassi. La data del
    # riscontro è facoltativa (13/12: camion 69-71 riscontrati senza data, segnati per errore come mancanti)
    senza = Spostamento.query.filter(Spostamento.ciclo_id == ciclo.id, Spostamento.tipo == "uscita",
                                     Spostamento.categoria_uscita == "fine_ciclo",
                                     db.or_(Spostamento.capi_riscontrati.is_(None),
                                            Spostamento.peso_morto_kg.is_(None))).count()
    if senza:
        avvisi.append(f"{senza} carichi senza il riscontro del macello.")
    aperti = [t for t in Trattamento.query.filter_by(ciclo_id=ciclo.id).all() if not stato_trattamento(t).get("completo")]
    if aperti:
        avvisi.append(f"{len(aperti)} trattamenti ancora in corso.")
    if consegna_siero_aperta():
        avvisi.append("C'è una consegna di siero ancora aperta (cisterna non segnata vuota).")
    return avvisi


@bp.route("/ciclo/<int:cid>/chiudi", methods=["POST"])
@login_required
def ciclo_chiudi(cid):
    """Chiude il ciclo attivo con la data di fine scelta. Se c'è un ciclo in avvio diventa attivo e tutto passa
    a lui (bot, PC, avvisi, silos): la giacenza di mangime di tutti i silos si reinserisce qui (ricalibrazione)."""
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from datetime import datetime
    from app.models import Ciclo, CalibrazioneGiacenza
    ciclo = db.session.get(Ciclo, cid)
    if not ciclo or not ciclo.attivo:
        flash("Si può chiudere solo il ciclo attivo.", "danger")
        return redirect(url_for("allevamento.impostazioni"))
    try:
        data_fine = date.fromisoformat(request.form.get("data_fine") or date.today().isoformat())
        if data_fine < ciclo.data_inizio:
            raise ValueError("La data di fine è prima dell'inizio del ciclo.")
        nuovo = _ciclo_in_avvio()
        giacenza = None
        if nuovo:
            testo = (request.form.get("giacenza_mangime_q") or "").strip().replace(",", ".")
            if not testo:
                raise ValueError("Inserisci la giacenza di mangime di tutti i silos: da qui riparte il conto del ciclo nuovo.")
            giacenza = float(testo)
        ciclo.attivo = False
        ciclo.in_avvio = False
        ciclo.data_fine = data_fine
        if nuovo:
            nuovo.in_avvio = False
            nuovo.attivo = True
            db.session.add(CalibrazioneGiacenza(
                tipo="mangime", valore_q=giacenza, timestamp=datetime.now().replace(second=0, microsecond=0),
                operatore=current_user.display_name or current_user.username,
                note=f"Chiusura del ciclo «{ciclo.nome}»: giacenza di tutti i silos, passa a «{nuovo.nome}»"))
        db.session.commit()
        from flask import session
        from app.services.allevamento_conteggio import CHIAVE_SESSIONE_CICLO
        session.pop(CHIAVE_SESSIONE_CICLO, None)
        if nuovo:
            flash(f"Ciclo «{ciclo.nome}» chiuso il {data_fine:%d/%m/%Y}. Ora è attivo «{nuovo.nome}»: bot, PC, avvisi "
                  f"e mangime ({giacenza:g} q) passano a lui.", "success")
        else:
            flash(f"Ciclo «{ciclo.nome}» chiuso il {data_fine:%d/%m/%Y}.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.impostazioni"))


@bp.route("/impostazioni/scorte", methods=["POST"])
@login_required
def impostazioni_scorte():
    _check_allevamento()
    if current_user.role != "admin":
        abort(403)
    from app.services.allevamento_scorte import set_setting
    campi_numerici = [
        "allevamento_capacita_mangime_q", "allevamento_soglia_scarto_siero_q",
        "allevamento_ordine_mangime_q", "allevamento_perc_ss_mangime",
    ]
    campi_orario = [
        "allevamento_orario_pasto_1", "allevamento_orario_pasto_2", "allevamento_orario_pasto_3",
        "allevamento_orario_avvisi",
    ]
    try:
        for campo in campi_numerici:
            valore = request.form.get(campo, "").strip()
            if valore:
                set_setting(campo, float(valore))
        from app.services.impianto import modalita as modalita_impianto, MANUALE
        for campo in campi_orario:
            if campo.startswith("allevamento_orario_pasto_") and modalita_impianto() != MANUALE:
                continue        # con il collegamento attivo gli orari dei pasti arrivano dal PC
            valore = request.form.get(campo, "").strip()
            if valore:
                set_setting(campo, valore)

        giorni = int(request.form.get("soglia_mangime_giorni", "0").strip() or 0)
        pasti_extra = int(request.form.get("soglia_mangime_pasti_extra", "0").strip() or 0)
        set_setting("allevamento_soglia_mangime_pasti", giorni * 3 + pasti_extra)

        db.session.commit()
        flash("Impostazioni scorte salvate.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Errore: {e}", "danger")
    return redirect(url_for("allevamento.impostazioni"))

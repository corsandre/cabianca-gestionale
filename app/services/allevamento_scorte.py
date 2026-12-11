"""Contatori scorte siero/mangime.

La giacenza non è mai salvata: si ricava sempre da consegne - consumi, così
non può disallinearsi dai dati che l'utente inserisce in Consegne e
Alimentazione.

- Mangime: un unico contatore cumulativo su tutta la storia (i 3 silos non si
  svuotano al cambio ciclo, l'avanzo passa al ciclo successivo). Dalla 3.5.0, mentre un ciclo nuovo è
  «in avvio» (cicli accavallati, piccoli con un silo a parte), ogni ciclo scala dalle sue consegne:
  il conto della stalla (conto=None) non vede consegne, pasti e ricalibrazioni dei cicli in avvio, il
  conto di un ciclo in avvio (conto=<id>) vede solo i suoi. Alla chiusura del ciclo vecchio si
  ricalibra e si torna a un conto solo.
- Siero: la cisterna viene sempre svuotata e lavata prima del carico
  successivo, quindi ogni consegna apre un "periodo" che si chiude quando ne
  arriva una nuova (o quando l'utente segnala manualmente "cisterna vuota").
  Questo permette di confrontare il consumo reale pesato in cucina durante il
  periodo con la quantità dichiarata alla consegna (mai pesata all'arrivo).

Un pasto del giorno corrente viene inserito automaticamente come "stimato"
(copiato dal pasto precedente) anche se non è ancora avvenuto: questi valori
vanno esclusi dai consumi finché l'orario configurato del pasto non è
passato, altrimenti la giacenza risulterebbe scalata in anticipo (anche
negativa) per pasti che devono ancora avvenire.

Orario di un pasto
------------------
Ogni pasto ha un istante: il giorno + l'orario standard di Impostazioni
(allevamento_orario_pasto_1/2/3), oppure l'orario effettivo registrato per
quel giorno in Alimentazione (OrarioPastoEffettivo) quando il pasto è stato
dato a un'altra ora. _datetime_pasto() è l'unico punto che calcola l'istante,
quindi l'orario effettivo vale ovunque: pasto avvenuto/sbiadito, giacenze e
stime di mangime e siero, attribuzione del siero ai carichi.

Attribuzione del siero ai carichi (attribuzione_siero)
------------------------------------------------------
Un carico copre l'intervallo [ora di arrivo, ora di chiusura): la chiusura è
l'arrivo del carico successivo (la cisterna si svuota sempre prima) oppure
"cisterna vuota" segnata a mano. Il siero di un pasto va:
1. al carico aperto nell'istante del pasto;
2. se in quell'istante nessun carico era aperto (cisterna segnata vuota e
   carico nuovo non ancora arrivato) ma il pasto ha usato siero, quel siero
   non può che venire dal carico successivo: il pasto viene attribuito al
   primo carico arrivato dopo (pasto "a cisterna vuota", evidenziato in
   Consegne). È la rete di sicurezza per i pasti ritardati di cui non è stato
   indicato l'orario effettivo;
3. se non c'è ancora un carico successivo, il pasto resta non attribuito
   finché il carico non viene registrato.
Un pasto nello stesso minuto dell'arrivo di un carico appartiene al carico
nuovo (la cisterna è stata svuotata e ricaricata prima del pasto).

L'attribuzione è LINEA PER LINEA (dalla 2.5.2): ogni linea va al carico che c'era in cisterna quando
quella linea è partita (inizio letto dall'impianto; per le linee inserite a mano l'istante del pasto).
Serve quando un carico viene scaricato a metà pasto: il 27/10 la linea 1 del pasto delle 11:55 ha usato il
siero rimasto del carico del 26/10, le linee 2 e 3 quello nuovo. Per questo l'ora di un carico è quella
dello scarico in cisterna.
"""
from datetime import date, datetime, timedelta, time as dt_time
from app import db
from app.models import Setting, ConsegnaSiero, ConsegnaMangime, UsoPasto

ORE_PASTO_COMPLETO = 3     # dopo quante ore dall'orario un pasto si scala anche con qualche linea mancante

DEFAULTS = {
    "allevamento_capacita_mangime_q": "400",
    "allevamento_soglia_mangime_pasti": "6",
    "allevamento_soglia_scarto_siero_q": "5",
    "allevamento_ordine_mangime_q": "300",
    "allevamento_perc_ss_mangime": "100",  # % sostanza secca del mangime, per la s.s. in Alimentazione
}

ORARIO_KEYS = {
    1: "allevamento_orario_pasto_1",
    2: "allevamento_orario_pasto_2",
    3: "allevamento_orario_pasto_3",
}
DEFAULT_ORARI = {1: "07:00", 2: "12:00", 3: "18:00"}


def cicli_in_avvio_ids():
    """Id dei cicli «in avvio» (di norma nessuno, al massimo uno): letti una volta per contesto."""
    from flask import g, has_app_context
    from app.models import Ciclo
    if has_app_context() and "_cicli_in_avvio" in g:
        return g._cicli_in_avvio
    ids = [c.id for c in Ciclo.query.filter_by(in_avvio=True).all()]
    if has_app_context():
        g._cicli_in_avvio = ids
    return ids


def filtra_conto(q, colonna, conto=None, nullable=False):
    """Filtro di una query sul conto del mangime: conto=None è il conto della stalla (senza i cicli in
    avvio), conto=<id ciclo> solo quel ciclo. nullable: colonna che può essere vuota (= conto della stalla)."""
    if conto is not None:
        return q.filter(colonna == conto)
    esclusi = cicli_in_avvio_ids()
    if not esclusi:
        return q
    if nullable:
        return q.filter(db.or_(colonna.is_(None), colonna.notin_(esclusi)))
    return q.filter(colonna.notin_(esclusi))


def orario_pasto_str(pasto):
    """Valore configurato (o di default) come stringa HH:MM, per i form."""
    key = ORARIO_KEYS.get(pasto)
    s = Setting.query.get(key) if key else None
    return (s.value if s and s.value else DEFAULT_ORARI.get(pasto)) or ""


def orario_pasto(pasto):
    val = orario_pasto_str(pasto)
    if not val:
        return None
    try:
        h, m = val.split(":")
        return dt_time(int(h), int(m))
    except (ValueError, AttributeError):
        return None


def _orari_effettivi():
    """{(data, pasto): ora} degli orari effettivi registrati. Letti una volta per
    contesto (richiesta web, operazione del bot, job) perché _datetime_pasto è
    chiamato in cicli lunghi; invalidare con invalida_orari_effettivi() dopo
    averli modificati nella stessa richiesta."""
    from flask import g
    from app.models import OrarioPastoEffettivo
    if "_orari_pasto_effettivi" not in g:
        g._orari_pasto_effettivi = {(o.data, o.pasto): o.ora for o in OrarioPastoEffettivo.query.all()}
    return g._orari_pasto_effettivi


def invalida_orari_effettivi():
    from flask import g
    g.pop("_orari_pasto_effettivi", None)
    g.pop("_attribuzione_siero", None)


def orario_effettivo(data_pasto, pasto):
    """Ora effettiva registrata per quel pasto in quel giorno, o None se vale l'orario standard."""
    return _orari_effettivi().get((data_pasto, pasto))


def _datetime_pasto(data_pasto, pasto):
    """Istante in cui un pasto avviene: l'orario effettivo di quel giorno se registrato,
    altrimenti l'orario standard di Impostazioni. Unico punto in cui si calcola."""
    ora = orario_effettivo(data_pasto, pasto) or orario_pasto(pasto) or dt_time(0, 0)
    return datetime.combine(data_pasto, ora)


def pasto_avvenuto(data_pasto, pasto, adesso=None):
    """True se l'orario del pasto (effettivo o standard) è già passato rispetto ad adesso.
    Puramente basato sull'orario: usato per il display (es. righe sbiadite
    in Alimentazione), non garantisce che i dati siano completi su tutte
    le linee — per quello vedi pasto_completo()."""
    adesso = adesso or datetime.now()
    return _datetime_pasto(data_pasto, pasto) <= adesso


def _linee_attive(conto=None):
    """Linee (1/2/3) con almeno un animale vivo secondo l'ultimo censimento
    del ciclo attivo (o del ciclo in avvio del conto). Una linea senza animali non ha bisogno di dati di
    consumo per considerare completo un pasto."""
    from app.models import Ciclo
    from app.services.allevamento_conteggio import ciclo_attivo as _get_ciclo_attivo, live_count as _live_count, LINEA_PER_BOX
    ciclo = db.session.get(Ciclo, conto) if conto is not None else _get_ciclo_attivo()
    if not ciclo:
        return {1, 2, 3}
    count = _live_count(ciclo)
    attive = {LINEA_PER_BOX[box] for box, vivi in count.items() if vivi > 0 and box in LINEA_PER_BOX}
    return attive or {1, 2, 3}


def pasto_completo(campo, data_pasto, pasto, linee_attive=None, conto=None):
    """True se il pasto è avvenuto E tutte le linee con animali vivi hanno un
    valore per questo campo. Finché manca anche una sola linea attiva (es.
    stai ancora inserendo i dati linea per linea in Alimentazione), il
    pasto non va contato nei consumi: altrimenti la giacenza risulterebbe
    temporaneamente sottostimata (mancano quintali dalle linee non ancora
    inserite)."""
    if not pasto_avvenuto(data_pasto, pasto):
        return False
    # 3.7.5: passate ORE_PASTO_COMPLETO ore il pasto conta con le linee che ha (una linea che manca vale 0).
    # Le linee attive sono quelle di adesso: applicate ai pasti vecchi li rendevano incompleti per sempre
    # (11/12: suinetti nuovi sulla linea 3, tutti i pasti precedenti del ciclo con la sola linea 1 non si
    # scalavano più) e i piccoli spesso fanno solo 2 pasti.
    if _datetime_pasto(data_pasto, pasto) + timedelta(hours=ORE_PASTO_COMPLETO) <= datetime.now():
        return True
    linee_attive = linee_attive if linee_attive is not None else _linee_attive(conto)
    valori = {
        r.linea: getattr(r, campo)
        for r in filtra_conto(UsoPasto.query.filter_by(data=data_pasto, pasto=pasto), UsoPasto.ciclo_id, conto).all()
    }
    return all(valori.get(linea) is not None for linea in linee_attive)


def _somma_consumo(campo, dal=None, al=None, conto=None):
    """Somma un campo (mangime_qli/siero_qli) di UsoPasto tra due istanti
    (datetime), usando l'orario nominale di ciascun pasto per confrontarlo
    con dal/al: serve sia per far partire un periodo dall'ora esatta di una
    consegna invece che dall'inizio della sua giornata (un pasto delle
    07:00 non va attribuito a una consegna arrivata alle 11:00 dello
    stesso giorno), sia — tramite pasto_completo — per escludere i pasti
    non ancora avvenuti o non ancora inseriti su tutte le linee attive."""
    linee_attive = _linee_attive(conto)
    completi = {}
    q = filtra_conto(UsoPasto.query, UsoPasto.ciclo_id, conto)
    if dal is not None:
        q = q.filter(UsoPasto.data >= dal.date())
    if al is not None:
        q = q.filter(UsoPasto.data <= al.date())
    tot = 0.0
    for riga in q.all():
        valore = getattr(riga, campo)
        if not valore:
            continue
        chiave = (riga.data, riga.pasto)
        if chiave not in completi:
            completi[chiave] = pasto_completo(campo, riga.data, riga.pasto, linee_attive, conto)
        if not completi[chiave]:
            continue
        istante = _datetime_pasto(riga.data, riga.pasto)
        if dal is not None and istante < dal:
            continue
        if al is not None and istante > al:
            continue
        tot += valore
    return tot


def get_setting_float(key):
    s = Setting.query.get(key)
    val = s.value if s and s.value not in (None, "") else DEFAULTS.get(key)
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def get_setting_int(key):
    val = get_setting_float(key)
    return int(val) if val is not None else None


def set_setting(key, value):
    s = Setting.query.get(key)
    if s:
        s.value = str(value)
    else:
        db.session.add(Setting(key=key, value=str(value)))


def ultima_calibrazione(tipo, prima_di=None, conto=None):
    """L'ultima ricalibrazione manuale di un certo tipo (es. 'mangime'),
    prima di un dato istante (o l'ultima in assoluto se prima_di è None), del conto indicato."""
    from app.models import CalibrazioneGiacenza
    q = filtra_conto(CalibrazioneGiacenza.query.filter_by(tipo=tipo), CalibrazioneGiacenza.ciclo_id, conto, nullable=True)
    if prima_di is not None:
        q = q.filter(CalibrazioneGiacenza.timestamp <= prima_di)
    return q.order_by(CalibrazioneGiacenza.timestamp.desc()).first()


def giacenza_mangime_a_data(data_limite=None, conto=None):
    """Giacenza cumulativa mangime fino a una data esclusa (o su tutta la
    storia se data_limite è None). Se esiste una ricalibrazione manuale
    precedente al punto richiesto, riparte da quel valore invece che dalla
    somma dall'inizio dei tempi — altrimenti resta il comportamento
    originale (somma da sempre), per chi non l'ha mai usata."""
    limite_dt = datetime.combine(data_limite, dt_time(0, 0)) if data_limite is not None else None
    calibrazione = ultima_calibrazione("mangime", prima_di=limite_dt, conto=conto)
    baseline = calibrazione.valore_q if calibrazione else 0
    dal = calibrazione.timestamp if calibrazione else None

    tot_consegne = 0.0
    q_consegne = filtra_conto(ConsegnaMangime.query, ConsegnaMangime.ciclo_id, conto)
    if data_limite is not None:
        q_consegne = q_consegne.filter(ConsegnaMangime.data < data_limite)
    for c in q_consegne.all():
        istante = datetime.combine(c.data, c.ora or dt_time(0, 0))
        if dal is not None and istante < dal:
            continue
        if limite_dt is not None and istante >= limite_dt:
            continue
        tot_consegne += c.in_cucina_qli      # la parte messa fuori dai silos della cucina non c'è (3.6.2)

    al = datetime.combine(data_limite - timedelta(days=1), dt_time(23, 59, 59)) if data_limite is not None else None
    usato = _somma_consumo("mangime_qli", dal=dal, al=al, conto=conto)
    return baseline + tot_consegne - usato


def giacenza_mangime(conto=None):
    return giacenza_mangime_a_data(None, conto)


def _ultimo_consumo_pasto(campo, conto=None):
    """Totale sulle 3 linee dell'ultimo pasto già avvenuto per cui esiste un
    valore di questo campo (reale o stimato). Con poca storia disponibile,
    una media tra giorni diversi pesa troppo un giorno vecchio non più
    rappresentativo: per la sola proiezione di esaurimento è meglio
    assumere che i pasti successivi restino sugli ultimi valori registrati,
    senza variazioni."""
    righe = filtra_conto(UsoPasto.query.filter(getattr(UsoPasto, campo).isnot(None)), UsoPasto.ciclo_id, conto).order_by(
        UsoPasto.data.desc(), UsoPasto.pasto.desc()
    ).all()
    linee_attive = _linee_attive(conto)
    for r in righe:
        if not pasto_completo(campo, r.data, r.pasto, linee_attive, conto):
            continue
        tot = filtra_conto(db.session.query(db.func.sum(getattr(UsoPasto, campo))).filter(
            UsoPasto.data == r.data, UsoPasto.pasto == r.pasto
        ), UsoPasto.ciclo_id, conto).scalar() or 0
        return tot
    return 0


def consegna_siero_aperta():
    return ConsegnaSiero.query.filter_by(data_esaurimento=None).order_by(
        ConsegnaSiero.data.desc(), ConsegnaSiero.id.desc()
    ).first()


def _inizio_carico(c):
    return datetime.combine(c.data, c.ora or dt_time(0, 0))


def _fine_carico(c):
    """Istante di chiusura (escluso dal carico), None se il carico è ancora aperto."""
    if not c.data_esaurimento:
        return None
    return datetime.combine(c.data_esaurimento, c.ora_esaurimento or dt_time(23, 59, 59))


# siero sotto questa quantità (per linea, o per pasto a cisterna vuota) non conta come erogato: con la
# cisterna vuota la pompa tira pochi litri di residuo o di acqua di lavaggio (richiesta di Andrea, 05/10/2026)
SIERO_MINIMO_Q = 0.15


def _inizi_linee():
    """{(data, pasto, linea): inizio reale} delle linee lette dall'impianto (solo quelle del ciclo attivo:
    il siero è solo suo, le letture spostate su un ciclo in avvio non contano). Con due letture dello
    stesso pasto e linea vale la prima."""
    from app.models import ImpiantoLinea
    inizi = {}
    for l in ImpiantoLinea.query.filter(ImpiantoLinea.inizio.isnot(None), ImpiantoLinea.pasto.isnot(None),
                                        ImpiantoLinea.ciclo_id.is_(None),
                                        ImpiantoLinea.stato.in_(("registrata", "approvata"))).all():
        chiave = (l.data, l.pasto, l.linea)
        inizio = l.inizio.replace(second=0, microsecond=0)
        if chiave not in inizi or inizio < inizi[chiave]:
            inizi[chiave] = inizio
    return inizi


def per_pasto(voci):
    """Voci di attribuzione (una per linea) raggruppate per pasto: [{"data", "pasto", "istante" (della
    prima linea), "siero" (somma), "linee", "orario_effettivo"}], per i messaggi e la pagina Consegne."""
    out = {}
    for v in voci:
        p = out.setdefault((v["data"], v["pasto"]), dict(v, siero=0.0, linee=[]))
        p["siero"] += v["siero"]
        p["linee"].append(v["linea"])
        p["istante"] = min(p["istante"], v["istante"])
    return sorted(out.values(), key=lambda x: x["istante"])


def attribuzione_siero():
    """Assegna il siero di ogni linea dei pasti completi a un carico (regole nel docstring del modulo).

    Ritorna {"carichi": {id_consegna: {"consumo": q, "pasti": [...], "a_cisterna_vuota": [...]}},
             "non_attribuiti": [...]}, dove ogni voce è una linea di un pasto:
    {"data", "pasto", "linea", "istante", "siero", "orario_effettivo"} (per pasto: per_pasto()).
    Calcolata una volta per contesto; invalidare con invalida_attribuzione_siero() dopo aver cambiato
    carichi, pasti o orari."""
    from flask import g
    if "_attribuzione_siero" in g:
        return g._attribuzione_siero

    carichi = sorted(ConsegnaSiero.query.all(), key=lambda c: (_inizio_carico(c), c.id))
    esito = {"carichi": {c.id: {"consumo": 0.0, "pasti": [], "a_cisterna_vuota": []} for c in carichi},
             "non_attribuiti": []}

    # siero per linea, solo pasti avvenuti e completi su tutte le linee attive
    linee_attive = _linee_attive()
    inizi = _inizi_linee()
    per_linea = {}
    for riga in filtra_conto(UsoPasto.query.filter(UsoPasto.siero_qli > 0), UsoPasto.ciclo_id).all():
        chiave = (riga.data, riga.pasto, riga.linea)
        per_linea[chiave] = per_linea.get(chiave, 0) + riga.siero_qli
    completi = {}
    for (data_p, pasto, linea), siero in sorted(per_linea.items()):
        if (data_p, pasto) not in completi:
            completi[(data_p, pasto)] = pasto_completo("siero_qli", data_p, pasto, linee_attive)
        if not completi[(data_p, pasto)]:
            continue
        istante = inizi.get((data_p, pasto, linea)) or _datetime_pasto(data_p, pasto)
        voce = {"data": data_p, "pasto": pasto, "linea": linea, "istante": istante, "siero": siero,
                "orario_effettivo": orario_effettivo(data_p, pasto) is not None or (data_p, pasto, linea) in inizi}

        aperti = [c for c in carichi
                  if _inizio_carico(c) <= istante and (_fine_carico(c) is None or istante < _fine_carico(c))]
        if aperti:
            dest = esito["carichi"][aperti[-1].id]
            dest["consumo"] += siero
            dest["pasti"].append(voce)
            continue

        # cisterna vuota nell'istante del pasto: solo se un carico precedente esiste (prima del
        # primo carico in assoluto non c'è niente da attribuire) e ne è già arrivato uno dopo
        precedente = any(_inizio_carico(c) <= istante for c in carichi)
        successivo = next((c for c in carichi if _inizio_carico(c) > istante), None)
        if siero < SIERO_MINIMO_Q:
            continue    # pochi litri a cisterna vuota (residuo nella linea): non sono siero di un carico
        if precedente and successivo:
            dest = esito["carichi"][successivo.id]
            dest["consumo"] += siero
            dest["pasti"].append(voce)
            dest["a_cisterna_vuota"].append(voce)
        else:
            esito["non_attribuiti"].append(voce)

    g._attribuzione_siero = esito
    return esito


def invalida_attribuzione_siero():
    from flask import g
    g.pop("_attribuzione_siero", None)


def giacenza_siero():
    """None se non c'è nessuna consegna aperta (cisterna vuota, in attesa di carico)."""
    c = consegna_siero_aperta()
    if not c:
        return None
    usato = attribuzione_siero()["carichi"][c.id]["consumo"]
    return {"consegna": c, "usato": usato, "giacenza": c.quantita_qli - usato}


def _primo_pasto_futuro(adesso):
    """Il primo pasto (data, numero) non ancora avvenuto rispetto ad adesso."""
    data = adesso.date()
    for pasto in (1, 2, 3):
        if _datetime_pasto(data, pasto) > adesso:
            return data, pasto
    return data + timedelta(days=1), 1


def _pasto_successivo(data, pasto):
    if pasto < 3:
        return data, pasto + 1
    return data + timedelta(days=1), 1


GIORNI_SETTIMANA = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]


def _testo_giorno(data):
    """'oggi'/'domani'/'dopodomani' o 'gio 18/09', senza dipendere dal
    locale di sistema per i nomi dei giorni."""
    delta = (data - date.today()).days
    if delta == 0:
        return "oggi"
    if delta == 1:
        return "domani"
    if delta == 2:
        return "dopodomani"
    return f"{GIORNI_SETTIMANA[data.weekday()]} {data.strftime('%d/%m')}"


def _testo_residuo(pasti_residui):
    if pasti_residui < 3:
        return "1 pasto residuo" if pasti_residui == 1 else f"{pasti_residui} pasti residui"
    giorni, resto = divmod(pasti_residui, 3)
    testo = "1 giorno" if giorni == 1 else f"{giorni} giorni"
    if resto:
        testo += " e " + ("1 pasto" if resto == 1 else f"{resto} pasti")
    return testo


def stima_esaurimento(giacenza, consumo_ultimo_pasto, adesso=None):
    """Simula in avanti pasto per pasto, ripetendo il consumo dell'ultimo
    pasto registrato (senza assumere variazioni), partendo dal primo pasto
    non ancora avvenuto, finché la giacenza si esaurisce. Ritorna None se
    non c'è ancora nessun dato utile, {"esaurito": True} se la giacenza è
    già a zero, altrimenti il pasto e l'istante di esaurimento con lo
    scarto (mancano/avanzano) rispetto a quel consumo."""
    if giacenza is None:
        return None
    if giacenza <= 0:
        return {"esaurito": True, "testo": "Esaurito"}
    if not consumo_ultimo_pasto or consumo_ultimo_pasto <= 0:
        return None
    adesso = adesso or datetime.now()
    data, pasto = _primo_pasto_futuro(adesso)
    resto = giacenza
    for n in range(1, 201):  # limite di sicurezza, ~66 giorni
        if resto <= consumo_ultimo_pasto:
            scarto = resto - consumo_ultimo_pasto
            return {
                "esaurito": False,
                "pasti_residui": n,
                "testo": _testo_residuo(n),
                "data": data, "pasto": pasto,
                "istante": _datetime_pasto(data, pasto),
                "giorno_testo": _testo_giorno(data),
                "mancano": -scarto if scarto < 0 else None,
                "avanzano": scarto if scarto >= 0 else None,
            }
        resto -= consumo_ultimo_pasto
        data, pasto = _pasto_successivo(data, pasto)
    return None


def stima_spazio_carico(giacenza, capacita, ordine_qli, consumo_ultimo_pasto, adesso=None):
    """Simula in avanti (stesso modello 'ripeti ultimo pasto' di
    stima_esaurimento) per trovare quando la giacenza sarà scesa abbastanza
    da lasciare spazio nel silo per un nuovo carico da ordine_qli quintali,
    senza superare la capacità. None se mancano i dati per calcolarlo."""
    if giacenza is None or not capacita or not ordine_qli:
        return None
    soglia = capacita - ordine_qli
    if giacenza <= soglia:
        return {"disponibile_ora": True}
    if not consumo_ultimo_pasto or consumo_ultimo_pasto <= 0:
        return None
    adesso = adesso or datetime.now()
    data, pasto = _primo_pasto_futuro(adesso)
    resto = giacenza
    for n in range(1, 201):  # limite di sicurezza, ~66 giorni
        resto -= consumo_ultimo_pasto
        if resto <= soglia:
            return {
                "disponibile_ora": False,
                "data": data, "pasto": pasto,
                "istante": _datetime_pasto(data, pasto),
                "giorno_testo": _testo_giorno(data),
            }
        data, pasto = _pasto_successivo(data, pasto)
    return None


def colore_livello_pasti(stima, soglia_pasti):
    """Semaforo scorta basato sui pasti residui stimati (non sui quintali):
    così la soglia segue automaticamente l'aumento del consumo invece di
    restare un numero fisso sempre meno rappresentativo col crescere degli
    animali. Rosso sotto soglia, giallo entro 2x soglia, verde oltre."""
    if stima is None or soglia_pasti is None:
        return None
    if stima.get("esaurito"):
        return "rosso"
    pasti_residui = stima.get("pasti_residui")
    if pasti_residui is None:
        return None
    if pasti_residui <= soglia_pasti:
        return "rosso"
    if pasti_residui <= soglia_pasti * 2:
        return "giallo"
    return "verde"


def _perc_capacita(giacenza_q, capacita_q):
    if giacenza_q is None or not capacita_q:
        return None
    return max(0, min(100, round(giacenza_q / capacita_q * 100, 1)))


def stato_mangime(conto=None):
    """Scorta di mangime del conto della stalla, o di un ciclo in avvio (conto=<id>): per questo la
    capacità del silo non è impostata, quindi niente barra né spazio per un carico."""
    giacenza = giacenza_mangime(conto)
    capacita = get_setting_float("allevamento_capacita_mangime_q") if conto is None else None
    soglia_pasti = get_setting_int("allevamento_soglia_mangime_pasti")
    ordine_qli = get_setting_float("allevamento_ordine_mangime_q") if conto is None else None
    ultimo_pasto = _ultimo_consumo_pasto("mangime_qli", conto)
    stima = stima_esaurimento(giacenza, ultimo_pasto)
    stima_carico = stima_spazio_carico(giacenza, capacita, ordine_qli, ultimo_pasto)

    barra_testo = None
    if giacenza is not None and capacita:
        barra_testo = f"{giacenza:.1f} di {capacita:.0f} q"

    consumo_giorno_stimato = ultimo_pasto * 3 if ultimo_pasto else None

    soglia_testo = None
    if soglia_pasti:
        soglia_testo = f"Soglia riordino: {_testo_residuo(soglia_pasti)}"
        if ultimo_pasto:
            soglia_testo += f" (≈ {soglia_pasti * ultimo_pasto:.1f} q)"

    calibrazione = ultima_calibrazione("mangime", conto=conto)
    calibrazione_testo = None
    if calibrazione:
        calibrazione_testo = (
            f"Ultima ricalibrazione: {calibrazione.timestamp.strftime('%d/%m/%Y %H:%M')} "
            f"({calibrazione.valore_q:.1f} q)"
        )

    carico_testo = None
    if stima_carico:
        intestazione = f"Spazio per un nuovo carico da {ordine_qli:.0f} q"
        if stima_carico.get("disponibile_ora"):
            carico_testo = f"{intestazione}: disponibile ora"
        else:
            carico_testo = (
                f"{intestazione}: da {stima_carico['giorno_testo']} "
                f"alle {stima_carico['istante'].strftime('%H:%M')} (dopo il Pasto {stima_carico['pasto']})"
            )

    return {
        "giacenza": giacenza, "capacita": capacita,
        "soglia_pasti": soglia_pasti, "soglia_testo": soglia_testo,
        "consumo_ultimo_pasto": ultimo_pasto, "consumo_giorno_stimato": consumo_giorno_stimato,
        "stima": stima,
        "colore": colore_livello_pasti(stima, soglia_pasti),
        "perc": _perc_capacita(giacenza, capacita),
        "barra_testo": barra_testo,
        "calibrazione_testo": calibrazione_testo,
        "carico_testo": carico_testo,
        "conto": conto,
    }


def stato_siero():
    """Il siero non ha una soglia di riordino in quintali: si ordina per più
    giorni (es. il lunedì per coprire fino al lunedì successivo), non
    quando la giacenza scende sotto un tot. Niente semaforo né soglia qui.
    La barra mostra l'avanzamento del carico corrente (usato/consegnato):
    più utile di una capacità cisterna configurata a mano, perché usa il
    dato vero della consegna in corso."""
    info = giacenza_siero()
    ultimo_pasto = _ultimo_consumo_pasto("siero_qli")
    giacenza = info["giacenza"] if info else None
    usato = info["usato"] if info else None
    consegna = info["consegna"] if info else None
    perc = _perc_capacita(usato, consegna.quantita_qli) if consegna else None
    barra_testo = f"{usato:.1f} di {consegna.quantita_qli:.0f} q" if consegna else None
    return {
        "consegna": consegna,
        "usato": usato,
        "giacenza": giacenza, "capacita": None, "soglia": None,
        "stima": stima_esaurimento(giacenza, ultimo_pasto),
        "colore": None,
        "perc": perc,
        "barra_testo": barra_testo,
    }


def chiudi_consegne_siero_precedenti(data_chiusura, ora_chiusura=None, escludi_id=None):
    """Chiude le consegne siero ancora aperte il cui inizio periodo è
    precedente all'istante di chiusura: usato alla registrazione di una
    nuova consegna, dato che la cisterna viene sempre svuotata prima del
    carico successivo. Registra anche l'ora esatta, altrimenti l'intera
    giornata di chiusura resterebbe attribuita al carico vecchio anche se
    il consumo dopo quell'ora appartiene già al carico nuovo."""
    istante_chiusura = datetime.combine(data_chiusura, ora_chiusura or dt_time(0, 0))
    q = ConsegnaSiero.query.filter(ConsegnaSiero.data_esaurimento.is_(None))
    if escludi_id is not None:
        q = q.filter(ConsegnaSiero.id != escludi_id)
    for c in q.all():
        inizio = datetime.combine(c.data, c.ora or dt_time(0, 0))
        if inizio < istante_chiusura:
            c.data_esaurimento = data_chiusura
            c.ora_esaurimento = ora_chiusura


def punti_curva_accrescimento():
    """Punti (giorni, kg) della curva di accrescimento, in ordine di età."""
    from app.models import CurvaAccrescimento
    righe = CurvaAccrescimento.query.order_by(CurvaAccrescimento.eta_giorni).all()
    return [(r.eta_giorni, r.peso_kg) for r in righe]


def peso_da_giorni(giorni):
    """Interpola la curva età→peso per stimare il peso dai giorni di vita.
    Fuori dagli estremi della curva, mantiene il valore del punto più vicino
    (nessuna estrapolazione oltre i dati noti)."""
    punti = punti_curva_accrescimento()
    if not punti or giorni is None:
        return None
    if giorni <= punti[0][0]:
        return punti[0][1]
    if giorni >= punti[-1][0]:
        return punti[-1][1]
    for (x0, y0), (x1, y1) in zip(punti, punti[1:]):
        if x0 <= giorni <= x1:
            if x1 == x0:
                return y0
            return y0 + (y1 - y0) * (giorni - x0) / (x1 - x0)
    return None


def giorni_da_peso(peso):
    """Funzione inversa: stima i giorni di vita dal peso, interpolando
    sull'asse peso (la curva è monotona crescente)."""
    punti = punti_curva_accrescimento()
    if not punti or peso is None:
        return None
    if peso <= punti[0][1]:
        return punti[0][0]
    if peso >= punti[-1][1]:
        return punti[-1][0]
    for (x0, y0), (x1, y1) in zip(punti, punti[1:]):
        if y0 <= peso <= y1:
            if y1 == y0:
                return x0
            return round(x0 + (x1 - x0) * (peso - y0) / (y1 - y0))
    return None


def scarto_consegna_siero(consegna, soglia_q=None):
    """Per una consegna chiusa, confronta il consumo reale pesato in cucina
    nel periodo con la quantità dichiarata (non pesata) alla consegna."""
    if not consegna.data_esaurimento:
        return None
    consumo = attribuzione_siero()["carichi"].get(consegna.id, {}).get("consumo", 0.0)
    scarto = consumo - consegna.quantita_qli
    scarto_pct = (scarto / consegna.quantita_qli * 100) if consegna.quantita_qli else None
    in_allerta = soglia_q is not None and abs(scarto) >= soglia_q
    return {"consumo": consumo, "scarto": scarto, "scarto_pct": scarto_pct, "in_allerta": in_allerta}

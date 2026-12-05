"""Confronto dei capi per box tra gestionale e PC di alimentazione.

Il gestionale calcola i capi di ogni box dall'ultimo censimento, meno la mortalità e più/meno gli
spostamenti; il PC li ha nella tabella BOX.DB (aggiornata a mano dall'operatore). Se i due numeri
non coincidono, di solito manca la registrazione di uno spostamento o di un decesso da una delle due
parti: per ogni box diverso si mostrano i movimenti dall'ultimo censimento per capire quale.
Usato dai pulsanti in Spostamenti e Mortalità e dal controllo delle 6:50 del servizio impianto.

3.7.2: con un ciclo in avvio (cicli accavallati) il PC ha nei box anche i suinetti del ciclo nuovo, che il
ciclo attivo non conosce: per ogni box si sommano i capi dei due cicli. Un box diverso dal ciclo attivo ma
uguale alla somma è «sul ciclo nuovo» (tutto a posto); è una differenza vera solo se non torna neanche la somma.
"""

from datetime import datetime


def _ultimo_censimento(ciclo):
    from app.models import Censimento
    return Censimento.query.filter_by(ciclo_id=ciclo.id).order_by(Censimento.data.desc(), Censimento.id.desc()).first()


def _movimenti(ciclo, box, cens, etichetta=""):
    """Movimenti del box applicati dopo il censimento: gli stessi che usa il conteggio
    (senza censimento, come per un ciclo in avvio, tutti quelli del ciclo)."""
    from app.models import EventoMortalita, Spostamento
    from app.services.allevamento_conteggio import eventi_dopo_censimento
    out = []
    dopo_s = [eventi_dopo_censimento(Spostamento, cens)] if cens else []
    dopo_m = [eventi_dopo_censimento(EventoMortalita, cens)] if cens else []
    for s in Spostamento.query.filter(Spostamento.ciclo_id == ciclo.id, *dopo_s).all():
        if s.box_svuotati:          # camion da o verso più box: i capi di questo box
            riga = next((r for r in s.box_svuotati if r.box_numero == box), None)
            if riga is None:
                continue
            segno = riga.capi if s.tipo == "entrata" else -riga.capi
        elif box in (s.box_origine, s.box_destinazione):
            segno = +s.quantita if s.box_destinazione == box else -s.quantita
        else:
            continue
        if s.tipo == "interno":
            testo = f"{s.box_origine} → {s.box_destinazione}"
        else:
            testo = "entrata" if s.tipo == "entrata" else f"uscita ({s.categoria_uscita or 'uscita'})"
        out.append({"data": s.data, "segno": segno, "testo": testo, "nota": s.motivo or "",
                    "sul_pc": s.pc_alimentazione_data, "chi": s.registrato_da or "", "ciclo": etichetta})
    for m in EventoMortalita.query.filter(EventoMortalita.ciclo_id == ciclo.id, *dopo_m,
                                          EventoMortalita.box_numero == box).all():
        out.append({"data": m.data, "segno": -m.quantita, "testo": "decesso", "nota": m.causa or "",
                    "sul_pc": m.pc_alimentazione_data, "chi": "", "ciclo": etichetta})
    return sorted(out, key=lambda x: x["data"])


def confronta(lettore=None) -> dict:
    """{"ok", "differenze": [...], "ciclo_nuovo": [...], "tot_gestionale", "tot_attivo", "tot_nuovo", "tot_pc",
    "box", "letto_il", "errore", "censimento", "ciclo", "nuovo"}.
    differenze: box che non tornano neanche sommando i due cicli; ciclo_nuovo: box diversi dal ciclo attivo
    ma uguali alla somma con il ciclo in avvio (tutto a posto)."""
    from app.models import Ciclo
    from app.services.allevamento_conteggio import live_count as _live_count, CAP_PER_BOX, ciclo_in_avvio
    ciclo = Ciclo.query.filter_by(attivo=True).first()
    esito = {"ok": False, "differenze": [], "ciclo_nuovo": [], "tot_gestionale": 0, "tot_attivo": 0,
             "tot_nuovo": 0, "tot_pc": 0, "box": 0, "letto_il": datetime.now(), "errore": None,
             "censimento": None, "ciclo": ciclo, "nuovo": None}
    if ciclo is None:
        esito["errore"] = "Nessun ciclo attivo."
        return esito
    nuovo = ciclo_in_avvio()
    if nuovo is not None and nuovo.id == ciclo.id:
        nuovo = None
    esito["nuovo"] = nuovo
    chiudi = False
    if lettore is None:
        from app.services.impianto import crea_lettore
        lettore = crea_lettore()
        chiudi = True
        if lettore is None:
            esito["errore"] = "Collegamento al PC di alimentazione non attivo (modalità manuale)."
            return esito
    try:
        pc = lettore.capi_per_box()
    except Exception as e:
        esito["errore"] = f"Lettura dal PC non riuscita: {e}"
        return esito
    finally:
        if chiudi:
            lettore.chiudi()
    gest = _live_count(ciclo)
    gest_nuovo = _live_count(nuovo) if nuovo else {}
    ultimo = _ultimo_censimento(ciclo)
    ultimo_nuovo = _ultimo_censimento(nuovo) if nuovo else None
    esito["censimento"] = ultimo.data if ultimo else None
    esito["box"] = len(gest)
    esito["tot_attivo"] = sum(gest.values())
    esito["tot_nuovo"] = sum(gest_nuovo.values())
    esito["tot_gestionale"] = esito["tot_attivo"] + esito["tot_nuovo"]
    esito["tot_pc"] = sum(pc.get(b, 0) for b in gest)
    for b in sorted(gest):
        a, n, p = gest.get(b, 0), gest_nuovo.get(b, 0), pc.get(b)
        g = a + n
        riga = {"box": b, "capannone": CAP_PER_BOX.get(b), "gestionale": g, "attivo": a, "nuovo": n, "pc": p}
        if p is None or g != p:
            mov = _movimenti(ciclo, b, ultimo, ciclo.nome if nuovo else "") if ultimo else []
            if nuovo:
                mov = sorted(mov + _movimenti(nuovo, b, ultimo_nuovo, nuovo.nome), key=lambda x: x["data"])
            riga.update(diff=(g - p) if p is not None else None, movimenti=mov)
            esito["differenze"].append(riga)
        elif n and a != p:
            esito["ciclo_nuovo"].append(riga)
    esito["ok"] = True
    return esito


def testo_telegram(esito) -> str | None:
    """Messaggio solo se ci sono differenze (o se la lettura non è riuscita)."""
    if not esito["ok"]:
        return f"⚠️ <b>Capi per box</b>: confronto con il PC non riuscito. {esito['errore'] or ''}"
    if not esito["differenze"]:
        return None
    righe = [f"📦 <b>Capi per box diversi tra gestionale e PC</b> ({len(esito['differenze'])} su {esito['box']}; "
             f"totale gestionale {esito['tot_gestionale']}, PC {esito['tot_pc']}):"]
    if esito.get("nuovo"):
        righe.append(f"  (gestionale = ciclo attivo + ciclo nuovo «{esito['nuovo'].nome}»)")
    for d in esito["differenze"][:12]:
        ultimo = d["movimenti"][-1] if d["movimenti"] else None
        coda = f" · ultimo movimento {ultimo['data'].strftime('%d/%m')} {ultimo['testo']}" if ultimo else ""
        righe.append(f"  · box {d['box']} (cap. {d['capannone']}): gestionale {d['gestionale']}, PC "
                     f"{d['pc'] if d['pc'] is not None else '–'}{coda}")
    righe.append("Dettagli: Allevamento › Spostamenti (o Mortalità) › Confronta con il PC.")
    return "\n".join(righe)

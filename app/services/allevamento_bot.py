"""
Telegram bot per l'allevamento Ca Bianca v2.
Comandi rapidi per registrare mortalità, spostamenti e consegne direttamente da Telegram.
Richiede TELEGRAM_BOT_TOKEN nel .env. Con TELEGRAM_GROUP_ID il bot risponde solo nel gruppo
aziendale e, in privato, solo ai membri di quel gruppo.
"""
import logging
import os
import uuid
from datetime import date

logger = logging.getLogger(__name__)


def _get_ciclo_attivo(app):
    from app import db
    from app.models import Ciclo
    with app.app_context():
        return Ciclo.query.filter_by(attivo=True).order_by(Ciclo.data_inizio.desc()).first()


def start_bot(app):
    token = app.config.get("TELEGRAM_BOT_TOKEN")
    if not token:
        logger.info("TELEGRAM_BOT_TOKEN non configurato, bot allevamento disabilitato.")
        return

    try:
        from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
        from telegram.ext import (
            Application, CommandHandler, CallbackQueryHandler,
            ConversationHandler, MessageHandler, filters, ContextTypes,
        )
    except ImportError:
        logger.warning("python-telegram-bot non installato, bot disabilitato.")
        return

    # Stati conversazione
    (
        MAIN_MENU,
        MORTALITA_CAP, MORTALITA_BOX, MORTALITA_QTY, MORTALITA_CAUSA,
        SPOSTAMENTO_TIPO, SPOSTAMENTO_ORIG, SPOSTAMENTO_BOX_ORIG,
        SPOSTAMENTO_DEST, SPOSTAMENTO_BOX_DEST, SPOSTAMENTO_QTY,
        CONSEGNA_TIPO, CONSEGNA_QTY, CONSEGNA_SS, CONSEGNA_EXTRA, CONSEGNA_BOLLA,
        PASTO_LINEA, PASTO_NUM, PASTO_MANG, PASTO_SIERO, PASTO_ACQUA,
        CENSIMENTO_FIELD, CENSIMENTO_BOX_NEXT, CENSIMENTO_CAP_NEXT, CENSIMENTO_CONFIRM,
        CENSIMENTO_RECAP_PICK,
        TRATTAMENTO_SOMMINISTRA, TRATTAMENTO_MEDICINALE, TRATTAMENTO_CAP,
        TRATTAMENTO_BOX, TRATTAMENTO_QTY, TRATTAMENTO_PESO, TRATTAMENTO_COLORE,
    ) = range(33)

    CAPANNONI = [1, 2, 3, 4, 5, 6, 7]
    BOX_PER_CAP = {
        1: list(range(1, 10)), 2: list(range(10, 16)), 3: list(range(16, 22)),
        4: list(range(22, 37)), 5: list(range(37, 43)),
        7: list(range(43, 50)), 6: list(range(50, 55)),
    }
    POSTI_PER_BOX_STANDARD = {
        **{i: 40 for i in range(1, 10)},
        **{i: 26 for i in range(10, 16)},
        **{i: 10 for i in range(16, 22)},
        **{i: 38 for i in range(22, 37)},
        **{i: 38 for i in range(37, 43)},
        **{i: 31 for i in range(43, 49)},
        49: 32,
        50: 47, 51: 47, 52: 46, 53: 45, 54: 45,
    }

    def kb_capannoni():
        buttons = [InlineKeyboardButton(f"CAP {c}", callback_data=str(c)) for c in CAPANNONI]
        rows = [buttons[i:i+4] for i in range(0, len(buttons), 4)]
        return InlineKeyboardMarkup(rows)

    def kb_boxes(cap, tutto_cap=True):
        boxes = BOX_PER_CAP.get(cap, [])
        buttons = [InlineKeyboardButton(f"B{b}", callback_data=str(b)) for b in boxes]
        if tutto_cap:
            buttons.append(InlineKeyboardButton("→ tutto il CAP", callback_data="0"))
        rows = [buttons[i:i+5] for i in range(0, len(buttons), 5)]
        return InlineKeyboardMarkup(rows)

    def kb_main():
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 Censimento", callback_data="censimento")],
            [InlineKeyboardButton("🍽️ Registra consumo", callback_data="pasto")],
            [InlineKeyboardButton("💀 Registra morte", callback_data="mortalita")],
            [InlineKeyboardButton("🔄 Spostamento", callback_data="spostamento")],
            [InlineKeyboardButton("🚚 Consegna siero", callback_data="consegna_siero"),
             InlineKeyboardButton("🌾 Consegna mangime", callback_data="consegna_mangime")],
            [InlineKeyboardButton("💊 Trattamenti", callback_data="trattamenti_menu")],
            [InlineKeyboardButton("📊 Stato ciclo", callback_data="stato"),
             InlineKeyboardButton("🖥️ Aggiorna dal PC", callback_data="aggiorna_pc")],
        ])

    def kb_linee():
        return InlineKeyboardMarkup([[
            InlineKeyboardButton("🔵 Linea 1", callback_data="1"),
            InlineKeyboardButton("🔴 Linea 2", callback_data="2"),
            InlineKeyboardButton("🟢 Linea 3", callback_data="3"),
        ]])

    def kb_pasti():
        return InlineKeyboardMarkup([[
            InlineKeyboardButton("Pasto 1", callback_data="1"),
            InlineKeyboardButton("Pasto 2", callback_data="2"),
            InlineKeyboardButton("Pasto 3", callback_data="3"),
        ]])

    async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        with app.app_context():
            from app.models import Ciclo
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            ciclo_txt = f"Ciclo attivo: *{ciclo.nome}*" if ciclo else "⚠️ Nessun ciclo attivo."
        await update.message.reply_text(
            f"🐷 *Ca Bianca Allevamento*\n{ciclo_txt}\n\nCosa vuoi registrare?",
            parse_mode="Markdown",
            reply_markup=kb_main(),
        )
        return MAIN_MENU

    async def menu_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        data = q.data

        if data == "censimento":
            with app.app_context():
                from app.services.allevamento_conteggio import ciclo_in_avvio
                nuovo = ciclo_in_avvio()
                nome_nuovo = nuovo.nome if nuovo else None
            if nome_nuovo:      # cicli accavallati (3.5.0): il bot non sa di quale ciclo è ogni box
                await q.edit_message_text(
                    f"⚠️ Ci sono due cicli in corso (il nuovo «{nome_nuovo}» è in avvio): il censimento si fa dal "
                    f"gestionale, scegliendo il ciclo in alto nella pagina Censimento.", reply_markup=kb_main())
                return MAIN_MENU
            with app.app_context():
                from app.models import Ciclo, Censimento
                ciclo = Ciclo.query.filter_by(attivo=True).first()
                rif = None
                if ciclo:
                    ultimo = Censimento.query.filter_by(ciclo_id=ciclo.id).order_by(
                        Censimento.data.desc(), Censimento.id.desc()
                    ).first()
                    rif = {cb.box_numero: cb.quantita for cb in ultimo.conteggi.all()} if ultimo else {}
            if rif is None:
                await q.edit_message_text("⚠️ Nessun ciclo attivo.", reply_markup=kb_main())
                return MAIN_MENU
            ctx.user_data["cens_conteggi"] = {}
            ctx.user_data["cens_cap_idx"] = 0
            ctx.user_data["cens_box_idx"] = 0
            ctx.user_data["cens_field"] = "capi"
            ctx.user_data["cens_buffer"] = ""
            ctx.user_data["cens_riferimento"] = rif
            ctx.user_data["cens_modo"] = "normale"
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD
        elif data == "pasto":
            await q.edit_message_text("🍽️ *Registra consumo*\nSeleziona la linea:", parse_mode="Markdown", reply_markup=kb_linee())
            return PASTO_LINEA
        elif data == "mortalita":
            await q.edit_message_text("💀 *Registra mortalità*\nSeleziona il capannone:", parse_mode="Markdown", reply_markup=kb_capannoni())
            return MORTALITA_CAP
        elif data == "spostamento":
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("📥 Entrata", callback_data="entrata"),
                 InlineKeyboardButton("📤 Uscita/Macello", callback_data="uscita"),
                 InlineKeyboardButton("↔️ Interno", callback_data="interno")],
            ])
            await q.edit_message_text("🔄 *Tipo spostamento:*", parse_mode="Markdown", reply_markup=kb)
            return SPOSTAMENTO_TIPO
        elif data == "consegna_siero":
            ctx.user_data["consegna_tipo"] = "siero"
            await q.edit_message_text("🚚 *Consegna siero*\nInserisci i quintali (es: 45.5):", parse_mode="Markdown")
            return CONSEGNA_QTY
        elif data == "consegna_mangime":
            ctx.user_data["consegna_tipo"] = "mangime"
            await q.edit_message_text("🌾 *Consegna mangime*\nInserisci i quintali (es: 80):", parse_mode="Markdown")
            return CONSEGNA_QTY
        elif data == "stato":
            await _send_stato(q, ctx, app)
            return MAIN_MENU
        elif data == "aggiorna_pc":
            # il servizio dell'impianto rilegge subito il PC e risponde nel gruppo dei suoi messaggi
            with app.app_context():
                from app.routes.impianto import richiedi_aggiornamento
                ok = richiedi_aggiornamento(update.effective_user.first_name or str(update.effective_user.id))
            await q.edit_message_text(
                "🖥️ Richiesta inviata: il servizio rilegge il PC di alimentazione e risponde nel gruppo entro un minuto."
                if ok else "Il collegamento al PC di alimentazione è in modalità manuale.\n\nUsa /start per continuare.")
            return ConversationHandler.END
        elif data == "trattamenti_menu":
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 Da fare oggi", callback_data="trattamenti_lista")],
                [InlineKeyboardButton("➕ Nuovo trattamento", callback_data="trattamento_nuovo")],
            ])
            await q.edit_message_text("💊 *Trattamenti*", parse_mode="Markdown", reply_markup=kb)
            return MAIN_MENU
        elif data == "trattamenti_lista":
            righe = []
            with app.app_context():
                from app.models import Ciclo
                from app.services.allevamento_trattamenti import da_ripetere_per_animale, riga_ordinale
                ciclo = Ciclo.query.filter_by(attivo=True).first()
                if ciclo:
                    for g in da_ripetere_per_animale(ciclo.id):
                        meds = " + ".join(t.medicinale.nome for t, _ in g["trattamenti"])
                        riga = f" · {riga_ordinale(g['riga'], g['segno'])}" if g["colore"] else ""
                        righe.append((g["chiave"], f"{g['animale']}: {meds} (dose {g['riga']}){riga}"))
            if not righe:
                await q.edit_message_text("✅ Nessuna dose da somministrare oggi.\n\nUsa /start per continuare.")
                return ConversationHandler.END
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton(f"💉 {label}", callback_data=f"sommg_{chiave}")] for chiave, label in righe
            ])
            await q.edit_message_text("🔴 *Dosi da somministrare oggi:*", parse_mode="Markdown", reply_markup=kb)
            return TRATTAMENTO_SOMMINISTRA
        elif data == "trattamento_nuovo":
            with app.app_context():
                from app.models import Medicinale
                meds = Medicinale.query.filter_by(attivo=True).order_by(Medicinale.nome).all()
                nomi = {m.id: m.nome for m in meds}
            if not nomi:
                await q.edit_message_text("⚠️ Nessun medicinale configurato (Impostazioni web).\n\nUsa /start per continuare.")
                return ConversationHandler.END
            ctx.user_data["tratt_nomi"] = nomi
            ctx.user_data["tratt_medicinali"] = []
            ctx.user_data["tratt_caps"] = []
            await q.edit_message_text(
                "💊 *Nuovo trattamento*\nScegli il medicinale (anche più d'uno se allo stesso animale ne date più insieme), poi «Avanti»:",
                parse_mode="Markdown", reply_markup=kb_medicinali(nomi, []),
            )
            return TRATTAMENTO_MEDICINALE

        return MAIN_MENU

    async def _send_stato(q, ctx, app):
        with app.app_context():
            from app.models import Ciclo, EventoMortalita
            from sqlalchemy import func
            from app import db
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            if not ciclo:
                await q.edit_message_text("Nessun ciclo attivo.", reply_markup=kb_main())
                return
            morti = db.session.query(func.sum(EventoMortalita.quantita)).filter_by(ciclo_id=ciclo.id).scalar() or 0
            testo = f"📊 *{ciclo.nome}*\nInizio: {ciclo.data_inizio.strftime('%d/%m/%Y')}\nMorti totali: {morti}\n"
        await q.edit_message_text(testo, parse_mode="Markdown", reply_markup=kb_main())

    # ── Mortalità ─────────────────────────────────────────────────────────

    async def mortalita_cap(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        ctx.user_data["mortalita_cap"] = int(q.data)
        await q.edit_message_text(
            f"CAP {q.data} selezionato.\nSeleziona il box (o 'tutto il CAP'):",
            reply_markup=kb_boxes(int(q.data)),
        )
        return MORTALITA_BOX

    async def mortalita_box(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        box = int(q.data)
        ctx.user_data["mortalita_box"] = box if box > 0 else None
        box_txt = f"Box {box}" if box > 0 else "tutto il CAP"
        await q.edit_message_text(f"📍 {box_txt}\nQuanti capi sono morti? (scrivi il numero)")
        return MORTALITA_QTY

    async def mortalita_qty(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        try:
            qty = int(update.message.text.strip())
            if qty < 1:
                raise ValueError
        except ValueError:
            await update.message.reply_text("⚠️ Inserisci un numero intero positivo.")
            return MORTALITA_QTY
        errore = _capi_mancanti(app, qty, ctx.user_data.get("mortalita_box"), ctx.user_data.get("mortalita_cap"), "morti")
        if errore:
            return await _rifiuta(update, errore, MORTALITA_QTY)
        ctx.user_data["mortalita_qty"] = qty
        await update.message.reply_text(
            f"Registrati {qty} morti.\nCausa (es: trauma, malattia) oppure /skip per saltare:"
        )
        return MORTALITA_CAUSA

    async def mortalita_causa(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        testo = update.message.text.strip()
        causa = None if testo.startswith("/skip") else testo
        await _salva_mortalita(update, ctx, app, causa)
        return MAIN_MENU

    def _capi_mancanti(app, qty, box, cap, cosa):
        """Errore se oggi nel box (o nel CAP) del ciclo attivo non ci sono qty capi (3.6.8), come dal web."""
        with app.app_context():
            from app.models import Ciclo
            from app.services.allevamento_conteggio import controlla_capi
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            if not ciclo:
                return None
            try:
                controlla_capi(ciclo, date.today(), qty, box=box, cap=cap, cosa=cosa)
            except ValueError as e:
                return str(e)
        return None

    async def _rifiuta(update, errore, stato):
        """Box vuoto: la conversazione finisce. Capi non abbastanza: si può scrivere un numero più piccolo."""
        if "nessun capo" in errore:
            await update.message.reply_text(f"⚠️ {errore}\n\nNon ho salvato niente. Usa /start per ricominciare.",
                                            reply_markup=kb_main())
            return MAIN_MENU
        await update.message.reply_text(f"⚠️ {errore}\n\nScrivi un numero più piccolo oppure /start per annullare.")
        return stato

    async def _salva_mortalita(update, ctx, app, causa):
        cap = ctx.user_data.get("mortalita_cap")
        box = ctx.user_data.get("mortalita_box")
        qty = ctx.user_data.get("mortalita_qty", 1)
        with app.app_context():
            from app import db
            from app.models import EventoMortalita, Ciclo
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            if not ciclo:
                await update.message.reply_text("⚠️ Nessun ciclo attivo.")
                return
            ev = EventoMortalita(
                ciclo_id=ciclo.id, data=date.today(),
                capannone_numero=cap, box_numero=box,
                quantita=qty, causa=causa, registrato_da="telegram",
            )
            db.session.add(ev)
            db.session.commit()
            from app.services.allevamento_conteggio import avviso_ciclo_in_avvio
            avviso = avviso_ciclo_in_avvio(ciclo, box=box, cap=cap)
        box_txt = f"box {box}" if box else f"CAP {cap}"
        await update.message.reply_text(
            f"✅ Salvato: {qty} morti in {box_txt}" + (f" — {causa}" if causa else "")
            + (f"\n\n{avviso}" if avviso else "") + "\n\nUsa /start per continuare.",
            reply_markup=kb_main(),
        )

    # ── Spostamento ───────────────────────────────────────────────────────

    async def spostamento_tipo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        ctx.user_data["spostamento_tipo"] = q.data
        if q.data == "entrata":
            await q.edit_message_text("📍 Destinazione (CAP):", reply_markup=kb_capannoni())
            return SPOSTAMENTO_DEST
        elif q.data == "uscita":
            await q.edit_message_text("📍 Origine (CAP):", reply_markup=kb_capannoni())
            return SPOSTAMENTO_ORIG
        else:
            await q.edit_message_text("📍 CAP di origine:", reply_markup=kb_capannoni())
            return SPOSTAMENTO_ORIG

    async def spostamento_orig(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        cap = int(q.data)
        ctx.user_data["spostamento_cap_orig"] = cap
        await q.edit_message_text("📦 Box di origine:", reply_markup=kb_boxes(cap, tutto_cap=False))
        return SPOSTAMENTO_BOX_ORIG

    async def spostamento_box_orig(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        ctx.user_data["spostamento_box_orig"] = int(q.data)
        if ctx.user_data["spostamento_tipo"] == "uscita":
            await q.edit_message_text("Quanti capi escono/vengono macellati?")
            return SPOSTAMENTO_QTY
        await q.edit_message_text("📍 CAP di destinazione:", reply_markup=kb_capannoni())
        return SPOSTAMENTO_DEST

    async def spostamento_dest(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        cap = int(q.data)
        ctx.user_data["spostamento_cap_dest"] = cap
        await q.edit_message_text("📦 Box di destinazione:", reply_markup=kb_boxes(cap, tutto_cap=False))
        return SPOSTAMENTO_BOX_DEST

    async def spostamento_box_dest(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        ctx.user_data["spostamento_box_dest"] = int(q.data)
        await q.edit_message_text("Quanti capi vengono spostati?")
        return SPOSTAMENTO_QTY

    async def spostamento_qty(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        try:
            qty = int(update.message.text.strip())
            if qty < 1:
                raise ValueError
        except ValueError:
            await update.message.reply_text("⚠️ Inserisci un numero intero positivo.")
            return SPOSTAMENTO_QTY

        tipo = ctx.user_data.get("spostamento_tipo")
        cap_orig = ctx.user_data.get("spostamento_cap_orig")
        cap_dest = ctx.user_data.get("spostamento_cap_dest")
        box_orig = ctx.user_data.get("spostamento_box_orig")
        box_dest = ctx.user_data.get("spostamento_box_dest")
        if tipo in ("interno", "uscita") and box_orig:
            errore = _capi_mancanti(app, qty, box_orig, cap_orig,
                                    "capi in uscita" if tipo == "uscita" else "capi da spostare")
            if errore:
                return await _rifiuta(update, errore, SPOSTAMENTO_QTY)

        with app.app_context():
            from app import db
            from app.models import Spostamento, Ciclo
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            if not ciclo:
                await update.message.reply_text("⚠️ Nessun ciclo attivo.")
                return ConversationHandler.END
            s = Spostamento(
                ciclo_id=ciclo.id, data=date.today(), tipo=tipo, quantita=qty,
                box_origine=box_orig, box_destinazione=box_dest,
                capannone_origine=cap_orig, capannone_destinazione=cap_dest,
                registrato_da="telegram",
            )
            db.session.add(s)
            db.session.commit()

        label = {"entrata": "entrata", "uscita": "uscita/macello", "interno": "spostamento interno"}[tipo]
        dettaglio = []
        if box_orig:
            dettaglio.append(f"da CAP{cap_orig} box {box_orig}")
        if box_dest:
            dettaglio.append(f"a CAP{cap_dest} box {box_dest}")
        dettaglio_txt = " — " + ", ".join(dettaglio) if dettaglio else ""
        await update.message.reply_text(f"✅ {qty} capi — {label}{dettaglio_txt} registrato.\n\nUsa /start per continuare.")
        return ConversationHandler.END

    # ── Trattamenti ──────────────────────────────────────────────────────

    async def trattamento_somministra_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        if q.data.startswith(("sommg_", "sommgS_", "sommgO_")):
            # dose di oggi per tutti i medicinali dello stesso animale; se dall'ultima dose sono passati giorni
            # senza dose registrata, prima chiede se sono state fatte (sommgS_ = sì, anche quelle; sommgO_ = solo oggi)
            prefisso, chiave = q.data.split("_", 1)
            with app.app_context():
                from app import db
                from app.services.allevamento_trattamenti import (da_ripetere_per_animale, riga_ordinale,
                                                                  registra_dosi, testo_marcatore)
                from app.models import Ciclo
                ciclo = Ciclo.query.filter_by(attivo=True).first()
                g = next((x for x in da_ripetere_per_animale(ciclo.id) if x["chiave"] == chiave), None) if ciclo else None
                if not g:
                    await q.edit_message_text("Niente da somministrare oggi per questo animale.\n\nUsa /start per continuare.")
                    return ConversationHandler.END
                saltati = sorted({d for _, s in g["trattamenti"] for d in s["saltati"]})
                if prefisso == "sommg" and saltati:
                    ultima = max(s["ultima_data"] for _, s in g["trattamenti"])
                    giorni = ", ".join(d.strftime("%d/%m") for d in saltati)
                    kb = InlineKeyboardMarkup([
                        [InlineKeyboardButton(f"✅ Sì, registra anche il {giorni}", callback_data=f"sommgS_{chiave}")],
                        [InlineKeyboardButton("Solo oggi", callback_data=f"sommgO_{chiave}")],
                    ])
                    await q.edit_message_text(
                        f"{g['animale']}: l'ultima dose registrata è del {ultima.strftime('%d/%m')}.\n"
                        f"Hai fatto anche {'quella' if len(saltati) == 1 else 'quelle'} del {giorni}?", reply_markup=kb)
                    return TRATTAMENTO_SOMMINISTRA
                fatte, riga = [], g["riga"]
                for t, s in g["trattamenti"]:
                    registrate = registra_dosi(t, recupera=prefisso == "sommgS")
                    n = s["fatte"] + len(registrate)
                    riga = max(riga, n)
                    fatte.append(f"{t.medicinale.nome} {n}/{s['totali']}")
                db.session.commit()
                testo = f"✅ Registrato per {g['animale']}: " + ", ".join(fatte) + "."
                if g["colore"]:
                    art = "la" if g["segno"] in ("riga", "s") else "il"
                    testo += (f"\nRicordati di fare {art} {riga_ordinale(riga, g['segno'])} "
                              f"({testo_marcatore(g['colore'], g['segno'])}).")
            await q.edit_message_text(testo + "\n\nUsa /start per continuare.")
            return ConversationHandler.END
        tid = int(q.data.replace("somm_", ""))
        with app.app_context():
            from app import db
            from app.models import Trattamento, Somministrazione
            from app.services.allevamento_trattamenti import stato_trattamento as _stato_trattamento
            t = db.session.get(Trattamento, tid)
            if not t:
                await q.edit_message_text("⚠️ Trattamento non trovato.")
                return ConversationHandler.END
            s = _stato_trattamento(t)
            if s["completo"]:
                await q.edit_message_text("Il corso di cura è già completo.\n\nUsa /start per continuare.")
                return ConversationHandler.END
            db.session.add(Somministrazione(
                trattamento_id=t.id, numero_giorno=s["fatte"] + 1, data=date.today(),
            ))
            db.session.commit()
            nome = t.medicinale.nome
            totali = t.giorni_somministrazione
            fatte = s["fatte"] + 1
        await q.edit_message_text(
            f"✅ Somministrazione {fatte}/{totali} registrata per {nome}.\n\nUsa /start per continuare."
        )
        return ConversationHandler.END

    def kb_medicinali(nomi, scelti):
        righe = [[InlineKeyboardButton(("✅ " if mid in scelti else "") + nome, callback_data=f"med_{mid}")]
                 for mid, nome in nomi.items()]
        if scelti:
            righe.append([InlineKeyboardButton("➡️ Avanti", callback_data="med_avanti")])
        return InlineKeyboardMarkup(righe)

    async def trattamento_medicinale(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        scelti = ctx.user_data.setdefault("tratt_medicinali", [])
        if q.data == "med_avanti":
            if not scelti:
                return TRATTAMENTO_MEDICINALE
            await q.edit_message_text("📍 Capannone:", reply_markup=kb_capannoni_trattamento())
            return TRATTAMENTO_CAP
        mid = int(q.data.replace("med_", ""))
        if mid in scelti:
            scelti.remove(mid)
        else:
            scelti.append(mid)
        nomi = ctx.user_data.get("tratt_nomi", {})
        elenco = ", ".join(nomi.get(m, "?") for m in scelti) or "nessuno"
        await q.edit_message_text(f"💊 Medicinali scelti: {elenco}\nTocca per aggiungere o togliere, poi «Avanti».",
                                  reply_markup=kb_medicinali(nomi, scelti))
        return TRATTAMENTO_MEDICINALE

    def kb_capannoni_trattamento():
        """Come kb_capannoni, più gli ambiti larghi: più capannoni insieme o tutto l'allevamento (es. broda)."""
        rows = kb_capannoni().inline_keyboard
        return InlineKeyboardMarkup([*rows, [InlineKeyboardButton("🔀 Più capannoni", callback_data="tcap_piu"),
                                             InlineKeyboardButton("🏠 Tutto l'allevamento", callback_data="tcap_tutti")]])

    def kb_capannoni_multi(scelti):
        buttons = [InlineKeyboardButton(("✅ " if c in scelti else "") + f"CAP {c}", callback_data=f"tcap_{c}")
                   for c in CAPANNONI]
        rows = [buttons[i:i+4] for i in range(0, len(buttons), 4)]
        if scelti:
            rows.append([InlineKeyboardButton("➡️ Avanti", callback_data="tcap_ok")])
        return InlineKeyboardMarkup(rows)

    async def chiedi_qty_capannoni(q, ctx, caps):
        """Più capannoni (o tutti): niente box, si chiede il numero di capi proponendo i presenti."""
        ctx.user_data["tratt_caps"], ctx.user_data["tratt_cap"], ctx.user_data["tratt_box"] = caps, None, None
        with app.app_context():
            from app.models import Ciclo
            from app.services.allevamento_trattamenti import capi_e_peso
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            capi = capi_e_peso(ciclo, [b for c in caps for b in BOX_PER_CAP.get(c, [])])[0] if ciclo else 0
        dove = "tutto l'allevamento" if sorted(caps) == CAPANNONI else "CAP " + ", ".join(map(str, caps))
        await q.edit_message_text(f"📍 {dove}\nQuanti animali?" + (f" (presenti ora: {capi})" if capi else ""))
        return TRATTAMENTO_QTY

    async def trattamento_cap(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        if q.data == "tcap_tutti":
            return await chiedi_qty_capannoni(q, ctx, list(CAPANNONI))
        if q.data.startswith("tcap_"):
            scelti = ctx.user_data.setdefault("tratt_caps", [])
            scelta = q.data.replace("tcap_", "")
            if scelta == "ok":
                if not scelti:
                    return TRATTAMENTO_CAP
                return await chiedi_qty_capannoni(q, ctx, sorted(scelti))
            if scelta != "piu":
                c = int(scelta)
                if c in scelti:
                    scelti.remove(c)
                else:
                    scelti.append(c)
            await q.edit_message_text("🔀 Spunta i capannoni, poi «Avanti»:", reply_markup=kb_capannoni_multi(scelti))
            return TRATTAMENTO_CAP
        cap = int(q.data)
        ctx.user_data["tratt_cap"] = cap
        ctx.user_data["tratt_caps"] = []
        await q.edit_message_text("📦 Box (o tutto il capannone):", reply_markup=kb_boxes(cap))
        return TRATTAMENTO_BOX

    async def trattamento_box(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        box = int(q.data)
        ctx.user_data["tratt_box"] = box if box != 0 else None
        await q.edit_message_text("Quanti animali?")
        return TRATTAMENTO_QTY

    async def trattamento_qty(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        try:
            qty = int(update.message.text.strip())
            if qty < 1:
                raise ValueError
        except ValueError:
            await update.message.reply_text("⚠️ Inserisci un numero intero positivo.")
            return TRATTAMENTO_QTY

        ctx.user_data["tratt_qty"] = qty

        peso_auto = None
        box = ctx.user_data.get("tratt_box")
        caps = ctx.user_data.get("tratt_caps") or ([ctx.user_data["tratt_cap"]] if ctx.user_data.get("tratt_cap") and not box else [])
        if caps:
            with app.app_context():
                from app.models import Ciclo
                from app.services.allevamento_trattamenti import capi_e_peso
                ciclo = Ciclo.query.filter_by(attivo=True).first()
                if ciclo:
                    peso_auto = capi_e_peso(ciclo, [b for c in caps for b in BOX_PER_CAP.get(c, [])])[1]
        elif box:
            with app.app_context():
                from app.models import Censimento, CensimentoBox, Ciclo
                ciclo = Ciclo.query.filter_by(attivo=True).first()
                if ciclo:
                    riga = (
                        CensimentoBox.query.join(Censimento)
                        .filter(
                            Censimento.ciclo_id == ciclo.id,
                            CensimentoBox.box_numero == box,
                            CensimentoBox.peso_stimato_kg.isnot(None),
                        )
                        .order_by(Censimento.data.desc(), Censimento.id.desc())
                        .first()
                    )
                    peso_auto = riga.peso_stimato_kg if riga else None

        if peso_auto:
            ctx.user_data["tratt_peso_auto"] = peso_auto
            await update.message.reply_text(
                f"⚖️ Peso medio a capo in kg (dall'ultimo censimento: {peso_auto} kg — "
                f"scrivi un numero per correggerlo, o /skip per usarlo così):"
            )
        else:
            await update.message.reply_text("⚖️ Peso medio a capo in kg (scrivi /skip se non lo conosci):")
        return TRATTAMENTO_PESO

    async def trattamento_peso(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        testo = update.message.text.strip()
        if testo.startswith("/skip"):
            peso = ctx.user_data.get("tratt_peso_auto")
        else:
            try:
                peso = float(testo.replace(",", "."))
                if peso <= 0:
                    raise ValueError
            except ValueError:
                await update.message.reply_text("⚠️ Inserisci un numero positivo, oppure /skip.")
                return TRATTAMENTO_PESO

        ctx.user_data["tratt_peso"] = peso
        box = ctx.user_data.get("tratt_box")
        from app.services.allevamento_trattamenti import COLORI, SEGNI, EMOJI, testo_marcatore
        suggerito, usati = None, []
        if box:
            with app.app_context():
                from app.models import Ciclo
                from app.services.allevamento_trattamenti import marcatori_in_uso, marcatore_suggerito
                ciclo = Ciclo.query.filter_by(attivo=True).first()
                if ciclo:
                    usati, suggerito = marcatori_in_uso(ciclo.id, box), marcatore_suggerito(ciclo.id, box)
        # 9 segni: una riga di pulsanti per forma (pallino, riga, S), una colonna per colore
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton(("👉 " if (c, sg) == suggerito else "") + f"{EMOJI[c]} {testo_marcatore(c, sg)}",
                                 callback_data=f"col_{c}_{sg}")
            for c in COLORI] for sg in SEGNI
        ] + [[InlineKeyboardButton("Nessun segno", callback_data="col_")]])
        nota = f" (già in uso nel box: {', '.join(testo_marcatore(c, sg) for c, sg in usati)})" if usati else ""
        await update.message.reply_text(f"🖍️ Segno del marcatore per riconoscere l'animale{nota}:", reply_markup=kb)
        return TRATTAMENTO_COLORE

    async def trattamento_colore(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        scelta = q.data.replace("col_", "")
        colore, _, segno = scelta.partition("_")
        colore, segno = colore or None, segno or None
        ids = ctx.user_data.get("tratt_medicinali") or []
        cap = ctx.user_data.get("tratt_cap")
        box = ctx.user_data.get("tratt_box")
        qty = ctx.user_data.get("tratt_qty")
        peso = ctx.user_data.get("tratt_peso")
        with app.app_context():
            from app import db
            from app.models import Ciclo, Medicinale
            from app.services.allevamento_trattamenti import crea_trattamenti, animale, quantita, dose_a_capo
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            if not ciclo:
                await q.edit_message_text("⚠️ Nessun ciclo attivo.")
                return ConversationHandler.END
            meds = [db.session.get(Medicinale, mid) for mid in ids]
            meds = [(m, m.ml_per_kg, m.giorni_somministrazione, m.giorni_sospensione) for m in meds if m]
            creati = crea_trattamenti(ciclo.id, meds, box, cap, qty, peso, date.today(),
                                      f"telegram:{update.effective_user.first_name or update.effective_user.id}",
                                      None, colore, registrato_da="telegram", segno=segno,
                                      capannoni=ctx.user_data.get("tratt_caps") or None)
            db.session.commit()
            from app.services.allevamento_conteggio import avviso_ciclo_in_avvio
            avviso = avviso_ciclo_in_avvio(ciclo, box=box, cap=cap, caps=ctx.user_data.get("tratt_caps"))
            righe = []
            for t in creati:
                u = t.medicinale.unita_dose
                capo = dose_a_capo(t.ml_per_kg, peso, t.per_capo)
                dose = (f" – al giorno {quantita(capo, u)} a capo, {quantita(capo * qty, u)} "
                        f"tutti i capi; trattamento intero {quantita(capo * qty * t.giorni_somministrazione, u)}"
                        if capo else "")
                righe.append(f"💉 {t.medicinale.nome}{dose}")
            chi = animale(creati[0])
        testo = f"✅ Trattamento registrato: {chi}, {qty} capi.\n" + "\n".join(righe)
        if colore:
            from app.services.allevamento_trattamenti import testo_marcatore, riga_ordinale
            testo += f"\nFai {'la' if segno in ('riga', 's') else 'il'} {riga_ordinale(1, segno)} ({testo_marcatore(colore, segno)})."
        if avviso:
            testo += f"\n\n{avviso}"
        await q.edit_message_text(testo + "\n\nUsa /start per continuare.")
        return ConversationHandler.END

    # ── Consegna ──────────────────────────────────────────────────────────

    async def consegna_qty(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        try:
            qty = float(update.message.text.strip().replace(",", "."))
            if qty <= 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text("⚠️ Inserisci un numero valido (es: 45.5).")
            return CONSEGNA_QTY
        ctx.user_data["consegna_qty"] = qty
        ctx.user_data["consegna_speditore_id"] = None
        tipo = ctx.user_data.get("consegna_tipo", "siero")
        if tipo == "siero":
            await update.message.reply_text(
                "% sostanza secca misurata col rifrattometro Brix (opzionale, scrivi /skip per saltare):"
            )
            return CONSEGNA_SS
        await update.message.reply_text("Tipo mangime / n° bolla (opzionale, scrivi /skip per saltare):")
        return CONSEGNA_EXTRA

    async def consegna_ss(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        testo = update.message.text.strip()
        if testo.startswith("/skip"):
            ctx.user_data["consegna_ss"] = None
        else:
            try:
                ctx.user_data["consegna_ss"] = float(testo.replace(",", "."))
            except ValueError:
                await update.message.reply_text("⚠️ Inserisci un numero valido (es: 22.5) oppure /skip.")
                return CONSEGNA_SS
        with app.app_context():
            from app.models import SpeditoreSiero
            speditori = [(sp.id, sp.etichetta) for sp in SpeditoreSiero.query.order_by(SpeditoreSiero.azienda, SpeditoreSiero.indirizzo)]
        if not speditori:
            ctx.user_data["consegna_speditore_id"] = None
            await update.message.reply_text("📷 Foto della bolla (opzionale): invia la foto oppure /skip per saltare:")
            return CONSEGNA_BOLLA
        rows = [[InlineKeyboardButton(nome, callback_data=f"sped_{sid}")] for sid, nome in speditori]
        rows.append([InlineKeyboardButton("– Nessuno –", callback_data="sped_0")])
        await update.message.reply_text(
            "Seleziona lo speditore (per aggiungerne uno nuovo usa il gestionale web):",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return CONSEGNA_EXTRA

    async def consegna_speditore(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        sid = int(q.data.removeprefix("sped_"))
        ctx.user_data["consegna_speditore_id"] = sid or None
        await q.edit_message_text("📷 Foto della bolla (opzionale): invia la foto oppure /skip per saltare:")
        return CONSEGNA_BOLLA

    async def consegna_extra(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        testo = update.message.text.strip()
        extra = None if testo.startswith("/skip") else testo
        ctx.user_data["consegna_extra"] = extra
        await update.message.reply_text("📷 Foto della bolla (opzionale): invia la foto oppure /skip per saltare:")
        return CONSEGNA_BOLLA

    async def consegna_bolla(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        bolla_path = None
        if update.message.photo:
            foto = update.message.photo[-1]
            file = await foto.get_file()
            filename = f"{uuid.uuid4().hex}.jpg"
            upload_dir = os.path.join(app.config["UPLOAD_FOLDER"], "allevamento_consegne")
            os.makedirs(upload_dir, exist_ok=True)
            await file.download_to_drive(os.path.join(upload_dir, filename))
            bolla_path = f"allevamento_consegne/{filename}"
        elif not (update.message.text or "").strip().startswith("/skip"):
            await update.message.reply_text("⚠️ Invia una foto della bolla oppure /skip per saltare.")
            return CONSEGNA_BOLLA

        extra = ctx.user_data.get("consegna_extra")
        tipo = ctx.user_data.get("consegna_tipo", "siero")
        qty = ctx.user_data.get("consegna_qty", 0)

        with app.app_context():
            from app import db
            from app.models import ConsegnaSiero, ConsegnaMangime, Ciclo
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            if not ciclo:
                await update.message.reply_text("⚠️ Nessun ciclo attivo.")
                return ConversationHandler.END
            # l'ora di arrivo è quella della registrazione: serve per chiudere il carico
            # precedente e per scalare ogni pasto dal carico giusto (come dal web)
            from datetime import datetime as _dt
            adesso = _dt.now().replace(second=0, microsecond=0)
            avvisi = []
            if tipo == "siero":
                from app.services.allevamento_scorte import chiudi_consegne_siero_precedenti
                from app.routes.allevamento import avvisi_nuovo_carico_siero
                carico = ConsegnaSiero(
                    ciclo_id=ciclo.id, data=adesso.date(), ora=adesso.time(),
                    quantita_qli=qty, speditore_id=ctx.user_data.get("consegna_speditore_id"),
                    perc_sostanza_secca=ctx.user_data.get("consegna_ss"),
                    bolla_path=bolla_path,
                )
                db.session.add(carico)
                chiudi_consegne_siero_precedenti(adesso.date(), adesso.time())
                db.session.commit()
                from app.services.allevamento_pasti import dopo_modifica_carichi_siero
                dopo_modifica_carichi_siero()
                avvisi = avvisi_nuovo_carico_siero(carico)
            else:
                db.session.add(ConsegnaMangime(
                    ciclo_id=ciclo.id, data=adesso.date(), ora=adesso.time(),
                    quantita_qli=qty, tipo_mangime=extra,
                    bolla_path=bolla_path,
                ))
                db.session.commit()

        emoji = "🚚" if tipo == "siero" else "🌾"
        foto_txt = " (con foto bolla)" if bolla_path else ""
        avvisi_txt = "".join(f"\n\n⚠️ {a}" for a in avvisi)
        await update.message.reply_text(
            f"{emoji} {qty} qli {tipo} registrati alle {adesso.strftime('%H:%M')}{foto_txt}.{avvisi_txt}\n\nUsa /start per continuare."
        )
        return ConversationHandler.END

    # ── Registra consumo ─────────────────────────────────────────────────

    async def pasto_linea(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        ctx.user_data["pasto_linea"] = int(q.data)
        await q.edit_message_text(
            f"Linea {q.data} selezionata.\nSeleziona il pasto:", reply_markup=kb_pasti(),
        )
        return PASTO_NUM

    async def pasto_num(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        ctx.user_data["pasto_num"] = int(q.data)
        await q.edit_message_text(f"🌾 Mangime (qli)? Scrivi il numero (es: 8.5) oppure /skip:")
        return PASTO_MANG

    def _parse_float_skip(testo):
        if testo.strip().startswith("/skip"):
            return None, True
        try:
            return float(testo.strip().replace(",", ".")), True
        except ValueError:
            return None, False

    async def pasto_mang(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        val, ok = _parse_float_skip(update.message.text)
        if not ok:
            await update.message.reply_text("⚠️ Inserisci un numero valido (es: 8.5) oppure /skip.")
            return PASTO_MANG
        ctx.user_data["pasto_mang"] = val
        await update.message.reply_text("🚚 Siero (qli)? Scrivi il numero oppure /skip:")
        return PASTO_SIERO

    async def pasto_siero(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        val, ok = _parse_float_skip(update.message.text)
        if not ok:
            await update.message.reply_text("⚠️ Inserisci un numero valido oppure /skip.")
            return PASTO_SIERO
        ctx.user_data["pasto_siero"] = val
        await update.message.reply_text("💧 Acqua (qli)? Scrivi il numero oppure /skip:")
        return PASTO_ACQUA

    async def pasto_acqua(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        val, ok = _parse_float_skip(update.message.text)
        if not ok:
            await update.message.reply_text("⚠️ Inserisci un numero valido oppure /skip.")
            return PASTO_ACQUA

        linea = ctx.user_data.get("pasto_linea")
        pasto = ctx.user_data.get("pasto_num")
        mang = ctx.user_data.get("pasto_mang")
        siero = ctx.user_data.get("pasto_siero")

        with app.app_context():
            from app import db
            from app.models import Ciclo
            from app.services.allevamento_pasti import registra_pasto
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            if not ciclo:
                await update.message.reply_text("⚠️ Nessun ciclo attivo.")
                return ConversationHandler.END
            riga = registra_pasto(
                ciclo_id=ciclo.id, data=date.today(), pasto=pasto, linea=linea,
                mangime_qli=mang, siero_qli=siero, acqua_qli=val,
            )
            perc_siero = riga.perc_siero
            db.session.commit()

        ss_txt = f"{perc_siero}%" if perc_siero is not None else "– (manca % s.s. siero nell'ultima consegna)"
        await update.message.reply_text(
            f"✅ Pasto {pasto} — Linea {linea} registrato.\n"
            f"Mangime: {mang if mang is not None else '-'} qli, "
            f"Siero: {siero if siero is not None else '-'} qli, "
            f"Acqua: {val if val is not None else '-'} qli\n"
            f"% sostituzione s.s. (calcolata): {ss_txt}\n\nUsa /start per continuare.",
            reply_markup=kb_main(),
        )
        return MAIN_MENU

    # ── Censimento (percorso guidato, solo tastiera inline) ─────────────────

    CENS_CAMPI = ["capi", "giorni", "peso"]
    CENS_LABEL = {"capi": "Capi", "giorni": "Giorni di vita (età)", "peso": "Peso stimato (kg)"}

    def _cens_box_corrente(ctx):
        cap = CAPANNONI[ctx.user_data["cens_cap_idx"]]
        b = BOX_PER_CAP[cap][ctx.user_data["cens_box_idx"]]
        return cap, b

    def _cens_box_testo(ctx):
        cap, b = _cens_box_corrente(ctx)
        field = ctx.user_data["cens_field"]
        buffer = ctx.user_data["cens_buffer"]
        cap_max = POSTI_PER_BOX_STANDARD.get(b)
        righe = [f"🏠 CAP {cap} — 📦 Box {b} (max {cap_max})", f"Campo: *{CENS_LABEL[field]}*"]
        if field == "capi":
            rif = ctx.user_data["cens_riferimento"].get(b)
            if rif is not None:
                righe.append(f"Ultimo censimento: {rif}")
        righe.append(f"\nValore: `{buffer or '—'}`")
        return "\n".join(righe)

    def _cens_box_kb(ctx):
        field = ctx.user_data["cens_field"]
        cap, b = _cens_box_corrente(ctx)
        rows = [
            [InlineKeyboardButton(str(n), callback_data=f"d{n}") for n in (1, 2, 3)],
            [InlineKeyboardButton(str(n), callback_data=f"d{n}") for n in (4, 5, 6)],
            [InlineKeyboardButton(str(n), callback_data=f"d{n}") for n in (7, 8, 9)],
        ]
        row4 = []
        if field == "peso":
            row4.append(InlineKeyboardButton(".", callback_data="dot"))
        row4.append(InlineKeyboardButton("0", callback_data="d0"))
        row4.append(InlineKeyboardButton("⌫", callback_data="bksp"))
        rows.append(row4)
        row5 = []
        if field == "capi":
            rif = ctx.user_data["cens_riferimento"].get(b)
            if rif is not None:
                row5.append(InlineKeyboardButton(f"Usa {rif}", callback_data="usarif"))
        else:
            row5.append(InlineKeyboardButton("Salta ↷", callback_data="skip"))
        row5.append(InlineKeyboardButton("✓ OK", callback_data="ok"))
        rows.append(row5)
        rows.append([InlineKeyboardButton("⬅️ Indietro", callback_data="back")])
        return InlineKeyboardMarkup(rows)

    async def _mostra_campo_box(q, ctx):
        await q.edit_message_text(_cens_box_testo(ctx), parse_mode="Markdown", reply_markup=_cens_box_kb(ctx))

    async def censimento_field(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        data = q.data
        field = ctx.user_data["cens_field"]

        if data.startswith("d") and data[1:].isdigit():
            ctx.user_data["cens_buffer"] += data[1:]
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD
        if data == "dot":
            if "." not in ctx.user_data["cens_buffer"]:
                ctx.user_data["cens_buffer"] += "."
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD
        if data == "bksp":
            ctx.user_data["cens_buffer"] = ctx.user_data["cens_buffer"][:-1]
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD
        if data == "usarif":
            _, b = _cens_box_corrente(ctx)
            ctx.user_data["cens_buffer"] = str(ctx.user_data["cens_riferimento"].get(b, 0))
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD
        if data == "back":
            return await _torna_indietro(q, ctx)
        if data == "skip":
            return await _salva_campo_e_avanza(q, ctx, None)
        if data == "ok":
            buf = ctx.user_data["cens_buffer"]
            if field == "capi":
                if not buf.isdigit():
                    await q.answer("Inserisci un numero per i capi.", show_alert=True)
                    return CENSIMENTO_FIELD
                valore = int(buf)
            else:
                if not buf:
                    return await _salva_campo_e_avanza(q, ctx, None)
                try:
                    valore = int(buf) if field == "giorni" else float(buf)
                except ValueError:
                    await q.answer("Valore non valido.", show_alert=True)
                    return CENSIMENTO_FIELD
            return await _salva_campo_e_avanza(q, ctx, valore)
        return CENSIMENTO_FIELD

    async def _torna_indietro(q, ctx):
        field = ctx.user_data["cens_field"]
        cap, b = _cens_box_corrente(ctx)
        idx = CENS_CAMPI.index(field)

        if idx > 0:
            nuovo_field = CENS_CAMPI[idx - 1]
            dati = ctx.user_data["cens_conteggi"].get(b, {})
            valore = dati.get(nuovo_field)
            ctx.user_data["cens_field"] = nuovo_field
            ctx.user_data["cens_buffer"] = "" if valore is None else str(valore)
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD

        # field == "capi": primo campo del box
        if ctx.user_data.get("cens_modo") == "correzione":
            return await _mostra_pick_box(q, ctx)

        if ctx.user_data["cens_box_idx"] == 0:
            await q.answer("Sei al primo box di questo capannone.", show_alert=True)
            return CENSIMENTO_FIELD

        ctx.user_data["cens_box_idx"] -= 1
        _, b_prec = _cens_box_corrente(ctx)
        dati_prec = ctx.user_data["cens_conteggi"].get(b_prec, {})
        ctx.user_data["cens_field"] = "peso"
        valore = dati_prec.get("peso")
        ctx.user_data["cens_buffer"] = "" if valore is None else str(valore)
        await _mostra_campo_box(q, ctx)
        return CENSIMENTO_FIELD

    async def _salva_campo_e_avanza(q, ctx, valore):
        cap, b = _cens_box_corrente(ctx)
        field = ctx.user_data["cens_field"]
        ctx.user_data["cens_conteggi"].setdefault(b, {})[field] = valore

        idx = CENS_CAMPI.index(field)
        if idx + 1 < len(CENS_CAMPI):
            prossimo = CENS_CAMPI[idx + 1]
            dati = ctx.user_data["cens_conteggi"].get(b, {})
            valore_esistente = dati.get(prossimo)
            ctx.user_data["cens_field"] = prossimo
            ctx.user_data["cens_buffer"] = "" if valore_esistente is None else str(valore_esistente)
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD

        dati = ctx.user_data["cens_conteggi"][b]
        cap_max = POSTI_PER_BOX_STANDARD.get(b)
        avviso = ""
        if cap_max and dati.get("capi", 0) > cap_max:
            avviso = f"\n⚠️ Sopra capienza (max {cap_max})"
        testo = (f"✅ Box {b} completato:\n"
                 f"Capi: {dati.get('capi', 0)}\n"
                 f"Età: {dati.get('giorni') if dati.get('giorni') is not None else '—'} gg\n"
                 f"Peso: {dati.get('peso') if dati.get('peso') is not None else '—'} kg"
                 f"{avviso}")

        if ctx.user_data.get("cens_modo") == "correzione":
            ctx.user_data["cens_modo"] = "normale"
            return await _mostra_recap_capannone(q, ctx)

        ultimo_box = ctx.user_data["cens_box_idx"] + 1 >= len(BOX_PER_CAP[cap])
        if ultimo_box:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("📋 Riepilogo capannone", callback_data="recap")]])
        else:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("➡️ Prossimo box", callback_data="nextbox")]])
        await q.edit_message_text(testo, reply_markup=kb)
        return CENSIMENTO_BOX_NEXT

    async def censimento_box_next(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        if q.data == "nextbox":
            ctx.user_data["cens_box_idx"] += 1
            ctx.user_data["cens_field"] = "capi"
            ctx.user_data["cens_buffer"] = ""
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD
        return await _mostra_recap_capannone(q, ctx)

    async def _mostra_recap_capannone(q, ctx):
        cap = CAPANNONI[ctx.user_data["cens_cap_idx"]]
        boxes = BOX_PER_CAP[cap]
        righe = [f"📋 *Riepilogo CAP {cap}*"]
        tot_cap = 0
        for b in boxes:
            dati = ctx.user_data["cens_conteggi"].get(b, {})
            capi = dati.get("capi", 0)
            tot_cap += capi
            extra = []
            if dati.get("giorni") is not None:
                extra.append(f"{dati['giorni']}gg")
            if dati.get("peso") is not None:
                extra.append(f"{dati['peso']}kg")
            righe.append(f"B{b}: {capi} capi" + (f" ({', '.join(extra)})" if extra else ""))
        righe.append(f"\nTotale CAP {cap}: *{tot_cap}*")
        tot_generale = sum(d.get("capi", 0) for d in ctx.user_data["cens_conteggi"].values())
        righe.append(f"Totale generale finora: *{tot_generale}*")

        ultimo_cap = ctx.user_data["cens_cap_idx"] + 1 >= len(CAPANNONI)
        kb_rows = []
        if ultimo_cap:
            kb_rows.append([InlineKeyboardButton("✅ Riepilogo finale", callback_data="finalrecap")])
        else:
            kb_rows.append([InlineKeyboardButton("➡️ Prossimo capannone", callback_data="nextcap")])
        kb_rows.append([InlineKeyboardButton("✏️ Correggi un box", callback_data="correggi")])
        await q.edit_message_text("\n".join(righe), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(kb_rows))
        return CENSIMENTO_CAP_NEXT

    async def _mostra_pick_box(q, ctx):
        cap = CAPANNONI[ctx.user_data["cens_cap_idx"]]
        boxes = BOX_PER_CAP[cap]
        buttons = [InlineKeyboardButton(f"B{b}", callback_data=f"editbox:{b}") for b in boxes]
        rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
        rows.append([InlineKeyboardButton("🔙 Torna al riepilogo", callback_data="backrecap")])
        await q.edit_message_text(
            f"✏️ *Correggi un box — CAP {cap}*\nScegli il box da modificare:",
            parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows),
        )
        return CENSIMENTO_RECAP_PICK

    async def censimento_recap_pick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        if q.data == "backrecap":
            return await _mostra_recap_capannone(q, ctx)

        b = int(q.data.split(":")[1])
        cap = CAPANNONI[ctx.user_data["cens_cap_idx"]]
        boxes = BOX_PER_CAP[cap]
        ctx.user_data["cens_box_idx"] = boxes.index(b)
        ctx.user_data["cens_field"] = "capi"
        dati = ctx.user_data["cens_conteggi"].get(b, {})
        valore = dati.get("capi")
        ctx.user_data["cens_buffer"] = "" if valore is None else str(valore)
        ctx.user_data["cens_modo"] = "correzione"
        await _mostra_campo_box(q, ctx)
        return CENSIMENTO_FIELD

    async def censimento_cap_next(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        if q.data == "nextcap":
            ctx.user_data["cens_cap_idx"] += 1
            ctx.user_data["cens_box_idx"] = 0
            ctx.user_data["cens_field"] = "capi"
            ctx.user_data["cens_buffer"] = ""
            await _mostra_campo_box(q, ctx)
            return CENSIMENTO_FIELD
        if q.data == "correggi":
            return await _mostra_pick_box(q, ctx)

        tot = sum(d.get("capi", 0) for d in ctx.user_data["cens_conteggi"].values())
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Conferma e salva", callback_data="cens_ok"),
            InlineKeyboardButton("❌ Annulla", callback_data="cens_no"),
        ]])
        await q.edit_message_text(
            f"📋 *Censimento completo*\nTotale suini: *{tot}*\n\nConfermi il salvataggio?",
            parse_mode="Markdown", reply_markup=kb,
        )
        return CENSIMENTO_CONFIRM

    async def censimento_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()

        if q.data == "cens_no":
            ctx.user_data.pop("cens_conteggi", None)
            await q.edit_message_text("Censimento annullato. Usa /start per ricominciare.")
            return ConversationHandler.END

        conteggi = ctx.user_data.get("cens_conteggi", {})
        with app.app_context():
            from app import db
            from app.models import Ciclo, Censimento, CensimentoBox
            from app.services.allevamento_scorte import peso_da_giorni, giorni_da_peso
            ciclo = Ciclo.query.filter_by(attivo=True).first()
            if not ciclo:
                await q.edit_message_text("⚠️ Nessun ciclo attivo.")
                return ConversationHandler.END
            operatore = f"telegram:{update.effective_user.first_name or update.effective_user.id}"
            cens = Censimento(ciclo_id=ciclo.id, data=date.today(), operatore=operatore)
            db.session.add(cens)
            db.session.flush()
            for b, dati in conteggi.items():
                giorni = dati.get("giorni")
                peso = dati.get("peso")
                # Basta un dato tra i due: l'altro si calcola dalla curva di
                # accrescimento, stessa logica del censimento via web.
                if dati.get("capi", 0) > 0:
                    if peso is None and giorni is not None:
                        peso = peso_da_giorni(giorni)
                    elif giorni is None and peso is not None:
                        giorni = giorni_da_peso(peso)
                db.session.add(CensimentoBox(
                    censimento_id=cens.id, box_numero=b,
                    quantita=dati.get("capi", 0),
                    giorni_vita=giorni,
                    peso_stimato_kg=peso,
                ))
            db.session.commit()

        tot = sum(d.get("capi", 0) for d in conteggi.values())
        await q.edit_message_text(f"✅ Censimento salvato: {tot} suini totali.\n\nUsa /start per continuare.")
        return ConversationHandler.END

    async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text("Operazione annullata. Usa /start per ricominciare.")
        return ConversationHandler.END

    # ── Costruzione e avvio ───────────────────────────────────────────────

    # ── Controllo accessi e menu personali nei gruppi ─────────────────────

    import contextvars
    import time as _time
    from telegram import Message
    from telegram.constants import ChatType
    from telegram.ext import ExtBot, TypeHandler, ApplicationHandlerStop

    try:
        gruppo = {"id": int(app.config.get("TELEGRAM_GROUP_ID") or 0) or None}
    except ValueError:
        logger.error("TELEGRAM_GROUP_ID non è un numero: controllo accessi disattivato.")
        gruppo = {"id": None}
    # gruppi che ricevono solo notifiche (finanza, sistema): lì il bot non risponde e non logga
    gruppi_notifiche = set()
    for chiave in ("TELEGRAM_CHAT_ID", "TELEGRAM_SISTEMA_CHAT_ID"):
        try:
            if int(app.config.get(chiave) or 0) < 0:
                gruppi_notifiche.add(int(app.config.get(chiave)))
        except ValueError:
            pass
    _utente_corrente = contextvars.ContextVar("utente_corrente", default=None)
    _proprietari = {}   # (chat_id, message_id) -> (user_id, nome) dei messaggi con menu nei gruppi
    _membri = {}        # user_id -> (autorizzato, istante del controllo)
    CACHE_MEMBRI_SEC = 600

    class _BotConProprietari(ExtBot):
        """Nei gruppi ricorda per chi è stato inviato/modificato ogni messaggio del bot,
        così un collega non può premere i pulsanti del menu aperto da un altro."""

        def _ricorda(self, msg):
            utente = _utente_corrente.get()
            if utente and isinstance(msg, Message) and msg.chat.type != ChatType.PRIVATE:
                _proprietari[(msg.chat_id, msg.message_id)] = utente
                while len(_proprietari) > 2000:
                    _proprietari.pop(next(iter(_proprietari)))
            return msg

        async def send_message(self, *args, **kwargs):
            return self._ricorda(await super().send_message(*args, **kwargs))

        async def edit_message_text(self, *args, **kwargs):
            return self._ricorda(await super().edit_message_text(*args, **kwargs))

    async def _membro_del_gruppo(bot, user_id):
        ora = _time.monotonic()
        in_cache = _membri.get(user_id)
        if in_cache and ora - in_cache[1] < CACHE_MEMBRI_SEC:
            return in_cache[0]
        try:
            m = await bot.get_chat_member(gruppo["id"], user_id)
            ok = m.status in ("creator", "administrator", "member") or (
                m.status == "restricted" and getattr(m, "is_member", False))
        except Exception as e:
            logger.warning(f"Bot Telegram: verifica membro {user_id} fallita ({e})")
            ok = in_cache[0] if in_cache else False  # errore di rete: tengo l'esito precedente
        _membri[user_id] = (ok, ora)
        return ok

    async def controllo_accesso(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        chat, user = update.effective_chat, update.effective_user
        if user:
            _utente_corrente.set((user.id, user.first_name or str(user.id)))
        if chat is None or user is None:
            raise ApplicationHandlerStop
        in_gruppo = chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)

        # Il gruppo diventato supergruppo cambia ID: seguo il nuovo senza perdere l'accesso
        msg = update.effective_message
        if gruppo["id"] and msg and msg.migrate_from_chat_id == gruppo["id"]:
            gruppo["id"] = chat.id
            logger.warning(f"Bot Telegram: il gruppo è diventato supergruppo, nuovo ID {chat.id}: "
                           f"aggiornare TELEGRAM_GROUP_ID nel .env")

        if in_gruppo and chat.id in gruppi_notifiche:
            # nel gruppo della finanza passano solo pulsanti e risposte delle spese da descrivere
            from app.services.spese_bot import ammesso_nel_gruppo_finanza
            if ammesso_nel_gruppo_finanza(update):
                return
            raise ApplicationHandlerStop

        if gruppo["id"] is None:
            if in_gruppo:
                logger.warning(f"Bot Telegram: messaggio dal gruppo {chat.title!r} con ID {chat.id} "
                               f"(TELEGRAM_GROUP_ID non configurato)")
            return  # nessun gruppo configurato: tutti ammessi come prima

        if in_gruppo:
            if chat.id != gruppo["id"]:
                logger.warning(f"Bot Telegram: ignorato gruppo non autorizzato {chat.title!r} ID {chat.id}")
                raise ApplicationHandlerStop
            q = update.callback_query
            if q and q.message:
                proprietario = _proprietari.get((chat.id, q.message.message_id))
                if proprietario and proprietario[0] != user.id:
                    await q.answer(f"Questo menu è di {proprietario[1]}. Apri il tuo con /menu", show_alert=True)
                    raise ApplicationHandlerStop
            return

        if chat.type == ChatType.PRIVATE and await _membro_del_gruppo(ctx.bot, user.id):
            return
        logger.warning(f"Bot Telegram: utente non autorizzato {user.full_name!r} ID {user.id}")
        if update.callback_query:
            await update.callback_query.answer("Non autorizzato.", show_alert=True)
        elif update.message and chat.type == ChatType.PRIVATE:
            await update.message.reply_text(
                "⛔ Non sei autorizzato a usare questo bot. Chiedi di essere aggiunto al gruppo dell'allevamento."
            )
        raise ApplicationHandlerStop

    tg_app = Application.builder().bot(_BotConProprietari(token)).build()
    tg_app.add_handler(TypeHandler(Update, controllo_accesso), group=-1)

    conv = ConversationHandler(
        entry_points=[CommandHandler("start", cmd_start), CommandHandler("menu", cmd_start)],
        states={
            MAIN_MENU: [CallbackQueryHandler(menu_callback)],
            MORTALITA_CAP: [CallbackQueryHandler(mortalita_cap)],
            MORTALITA_BOX: [CallbackQueryHandler(mortalita_box)],
            MORTALITA_QTY: [MessageHandler(filters.TEXT & ~filters.COMMAND, mortalita_qty)],
            MORTALITA_CAUSA: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, mortalita_causa),
                CommandHandler("skip", mortalita_causa),
            ],
            SPOSTAMENTO_TIPO: [CallbackQueryHandler(spostamento_tipo)],
            SPOSTAMENTO_ORIG: [CallbackQueryHandler(spostamento_orig)],
            SPOSTAMENTO_BOX_ORIG: [CallbackQueryHandler(spostamento_box_orig)],
            SPOSTAMENTO_DEST: [CallbackQueryHandler(spostamento_dest)],
            SPOSTAMENTO_BOX_DEST: [CallbackQueryHandler(spostamento_box_dest)],
            SPOSTAMENTO_QTY: [MessageHandler(filters.TEXT & ~filters.COMMAND, spostamento_qty)],
            CONSEGNA_QTY: [MessageHandler(filters.TEXT & ~filters.COMMAND, consegna_qty)],
            CONSEGNA_SS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, consegna_ss),
                CommandHandler("skip", consegna_ss),
            ],
            CONSEGNA_EXTRA: [
                CallbackQueryHandler(consegna_speditore, pattern=r"^sped_\d+$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, consegna_extra),
                CommandHandler("skip", consegna_extra),
            ],
            CONSEGNA_BOLLA: [
                MessageHandler(filters.PHOTO, consegna_bolla),
                CommandHandler("skip", consegna_bolla),
                MessageHandler(filters.TEXT & ~filters.COMMAND, consegna_bolla),
            ],
            PASTO_LINEA: [CallbackQueryHandler(pasto_linea)],
            PASTO_NUM: [CallbackQueryHandler(pasto_num)],
            PASTO_MANG: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, pasto_mang),
                CommandHandler("skip", pasto_mang),
            ],
            PASTO_SIERO: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, pasto_siero),
                CommandHandler("skip", pasto_siero),
            ],
            PASTO_ACQUA: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, pasto_acqua),
                CommandHandler("skip", pasto_acqua),
            ],
            CENSIMENTO_FIELD: [CallbackQueryHandler(censimento_field)],
            CENSIMENTO_BOX_NEXT: [CallbackQueryHandler(censimento_box_next)],
            CENSIMENTO_CAP_NEXT: [CallbackQueryHandler(censimento_cap_next)],
            CENSIMENTO_RECAP_PICK: [CallbackQueryHandler(censimento_recap_pick)],
            CENSIMENTO_CONFIRM: [CallbackQueryHandler(censimento_confirm)],
            TRATTAMENTO_SOMMINISTRA: [CallbackQueryHandler(trattamento_somministra_cb)],
            TRATTAMENTO_MEDICINALE: [CallbackQueryHandler(trattamento_medicinale)],
            TRATTAMENTO_CAP: [CallbackQueryHandler(trattamento_cap)],
            TRATTAMENTO_BOX: [CallbackQueryHandler(trattamento_box)],
            TRATTAMENTO_QTY: [MessageHandler(filters.TEXT & ~filters.COMMAND, trattamento_qty)],
            TRATTAMENTO_PESO: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, trattamento_peso),
                CommandHandler("skip", trattamento_peso),
            ],
            TRATTAMENTO_COLORE: [CallbackQueryHandler(trattamento_colore)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel), CommandHandler("annulla", cancel),
            CommandHandler("start", cmd_start), CommandHandler("menu", cmd_start),
        ],
        per_message=False,
    )

    tg_app.add_handler(conv)
    from app.services.spese_bot import registra_gestori
    registra_gestori(tg_app, app)

    import threading
    import asyncio

    avvisato = [False]

    async def _run_bot():
        # Riprova all'infinito: se Telegram non risponde all'avvio (es. rete non ancora
        # pronta dopo un riavvio del server) il bot non deve restare spento per sempre.
        # Una volta connesso, gli errori di rete durante il polling li gestisce PTB.
        attesa = 5
        while True:
            try:
                async with tg_app:
                    try:
                        await tg_app.bot.set_my_commands([
                            BotCommand("start", "Apri il menu principale"),
                            BotCommand("menu", "Apri il menu principale"),
                            BotCommand("cancel", "Annulla l'operazione in corso"),
                        ])
                    except Exception as e:
                        logger.warning(f"Bot Telegram: menu comandi non impostato ({e})")
                    await tg_app.start()
                    try:
                        await tg_app.updater.start_polling(drop_pending_updates=True)
                        logger.info("Bot Telegram allevamento connesso.")
                        attesa = 5
                        if not avvisato[0]:     # una volta per avvio, non a ogni riconnessione
                            avvisato[0] = True
                            from app.services.avvio import messaggio_avvio
                            await asyncio.to_thread(messaggio_avvio, app)
                        await asyncio.Event().wait()  # block until task is cancelled
                    finally:
                        # shutdown() (uscita dal with) rifiuta un'app ancora in esecuzione
                        if tg_app.updater.running:
                            await tg_app.updater.stop()
                        if tg_app.running:
                            await tg_app.stop()
            except Exception as e:
                logger.error(f"Bot Telegram: errore ({e!r}), nuovo tentativo tra {attesa}s")
                await asyncio.sleep(attesa)
                attesa = min(attesa * 2, 300)

    def _run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_run_bot())
        except Exception as e:
            logger.error(f"Bot loop error: {e}")
        finally:
            loop.close()

    t = threading.Thread(target=_run, daemon=True, name="allevamento-bot")
    t.start()
    logger.info("Bot Telegram allevamento avviato.")

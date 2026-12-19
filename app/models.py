from datetime import datetime, date
from flask_login import UserMixin
from app import db


# === USERS ===

class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    display_name = db.Column(db.String(120), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="operatore")  # admin, operatore, consulente
    email = db.Column(db.String(120))
    telegram_chat_id = db.Column(db.String(50))
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    sections = db.Column(db.Text, default='["finanza"]')

    def has_section(self, section):
        """Returns True if user has access to the given section. Admins always have access."""
        import json
        if self.role == "admin":
            return True
        try:
            return section in json.loads(self.sections or '["finanza"]')
        except (ValueError, TypeError):
            return section == "finanza"


# === CONTACTS (Clienti + Fornitori) ===

class Contact(db.Model):
    __tablename__ = "contacts"
    id = db.Column(db.Integer, primary_key=True)
    type = db.Column(db.String(30), nullable=False)  # cliente_privato, cliente_b2b, scuola_ente, fornitore
    name = db.Column(db.String(200), nullable=False)
    ragione_sociale = db.Column(db.String(200))
    partita_iva = db.Column(db.String(20))
    codice_fiscale = db.Column(db.String(20))
    codice_sdi = db.Column(db.String(10))
    pec = db.Column(db.String(120))
    email = db.Column(db.String(120))
    phone = db.Column(db.String(30))
    address = db.Column(db.String(200))
    city = db.Column(db.String(100))
    province = db.Column(db.String(5))
    cap = db.Column(db.String(10))
    notes = db.Column(db.Text)
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    transactions = db.relationship("Transaction", backref="contact", lazy="dynamic")


# === CATEGORIES & TAGS ===

class Category(db.Model):
    __tablename__ = "categories"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    type = db.Column(db.String(20), nullable=False)  # entrata, uscita, entrambi
    parent_id = db.Column(db.Integer, db.ForeignKey("categories.id"))
    color = db.Column(db.String(10), default="#7f8c8d")
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    children = db.relationship("Category", backref=db.backref("parent", remote_side="Category.id"), lazy="dynamic")
    transactions = db.relationship("Transaction", backref="category", lazy="dynamic")


# === REVENUE STREAMS ===

class RevenueStream(db.Model):
    __tablename__ = "revenue_streams"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(200))
    color = db.Column(db.String(10), default="#009d5a")
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    transactions = db.relationship("Transaction", backref="revenue_stream", lazy="dynamic")


# === TRANSACTIONS (Prima Nota) ===

class Transaction(db.Model):
    __tablename__ = "transactions"
    id = db.Column(db.Integer, primary_key=True)
    type = db.Column(db.String(10), nullable=False)  # entrata, uscita
    source = db.Column(db.String(20), nullable=False)  # sdi, cassa, manuale, banca, ricorrente
    official = db.Column(db.Boolean, default=True)
    amount = db.Column(db.Float, nullable=False)
    iva_amount = db.Column(db.Float, default=0)
    iva_rate = db.Column(db.Float, default=0)  # 0, 4, 5, 10, 22
    net_amount = db.Column(db.Float, default=0)
    date = db.Column(db.Date, nullable=False, default=date.today)
    description = db.Column(db.String(500))
    contact_id = db.Column(db.Integer, db.ForeignKey("contacts.id"))
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"))
    revenue_stream_id = db.Column(db.Integer, db.ForeignKey("revenue_streams.id"))
    payment_method = db.Column(db.String(20))  # contanti, bonifico, carta, assegno, altro
    payment_status = db.Column(db.String(20), default="da_pagare")  # da_pagare, pagato, parziale, scaduto
    payment_date = db.Column(db.Date)
    due_date = db.Column(db.Date)
    invoice_id = db.Column(db.Integer, db.ForeignKey("sdi_invoices.id"))
    recurring_expense_id = db.Column(db.Integer, db.ForeignKey("recurring_expenses.id"))
    notes = db.Column(db.Text)
    attachment_path = db.Column(db.String(300))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    creator = db.relationship("User", backref="transactions")
    recurring_template = db.relationship("RecurringExpense", backref="generated_transactions")

    @property
    def bank_match(self):
        """Ritorna il BankTransaction collegato (anche come parte di un pagamento multiplo), se esiste."""
        if self.bank_matches:
            return self.bank_matches[0]
        link = CollegamentoBanca.query.filter_by(transaction_id=self.id).first() if self.id else None
        return db.session.get(BankTransaction, link.bank_transaction_id) if link else None


# === SDI INVOICES ===

class SdiInvoice(db.Model):
    __tablename__ = "sdi_invoices"
    id = db.Column(db.Integer, primary_key=True)
    xml_filename = db.Column(db.String(200))
    xml_path = db.Column(db.String(300))
    invoice_number = db.Column(db.String(50))
    invoice_date = db.Column(db.Date)
    sender_name = db.Column(db.String(200))
    sender_partita_iva = db.Column(db.String(20))
    sender_codice_fiscale = db.Column(db.String(20))
    receiver_name = db.Column(db.String(200))
    receiver_partita_iva = db.Column(db.String(20))
    total_amount = db.Column(db.Float)
    taxable_amount = db.Column(db.Float)
    iva_amount = db.Column(db.Float)
    invoice_type = db.Column(db.String(20))  # fattura, nota_credito
    direction = db.Column(db.String(10))  # ricevuta, emessa
    importo_da_pagare = db.Column(db.Float)  # somma ImportoPagamento (netto ritenuta, rate); None se assente
    parsed_data = db.Column(db.Text)  # JSON with full parsed data
    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)

    transactions = db.relationship("Transaction", backref="invoice", lazy="dynamic")
    uploader = db.relationship("User")


# === FATTURE EMESSE (copie PDF inviate dalla Coldiretti, lette con OCR) ===

class FatturaEmessa(db.Model):
    """Fattura emessa da Ca Bianca, letta dalla copia PDF che arriva per email.

    Non è un XML SDI: i dati vengono dall'OCR del PDF (vedi services/fatture_emesse_ocr.py).
    L'incasso è la transazione `transaction_id` (di solito quella creata dal bonifico).
    """
    __tablename__ = "fatture_emesse"
    id = db.Column(db.Integer, primary_key=True)
    numero = db.Column(db.String(30), nullable=False)        # come stampato: "43/01", "8", "1/60"
    sezionale = db.Column(db.String(10), default="")          # "01", "09", "60"... "" = senza suffisso
    progressivo = db.Column(db.Integer)
    anno = db.Column(db.Integer)
    data = db.Column(db.Date, nullable=False)
    tipo = db.Column(db.String(20), default="fattura")        # fattura, nota_credito
    cliente = db.Column(db.String(200))
    cliente_partita_iva = db.Column(db.String(20))
    cliente_codice_fiscale = db.Column(db.String(20))
    descrizione = db.Column(db.String(300))                   # prima riga articoli
    imponibile = db.Column(db.Float)
    iva = db.Column(db.Float)
    totale = db.Column(db.Float, nullable=False)
    storna_numero = db.Column(db.String(30))                  # per le note di credito: fattura stornata
    storna_data = db.Column(db.Date)
    stornata_da_id = db.Column(db.Integer, db.ForeignKey("fatture_emesse.id"))
    interna = db.Column(db.Boolean, default=False)            # autoconsumo (cliente = Ca Bianca)
    pdf_filename = db.Column(db.String(200))                  # in static/uploads/fatture_emesse/
    email_message_id = db.Column(db.String(300))
    email_data = db.Column(db.DateTime)
    ocr_testo = db.Column(db.Text)
    da_verificare = db.Column(db.Boolean, default=False)      # controlli OCR non passati
    incasso = db.Column(db.String(20), default="")            # "", banca, altro (contanti/POS già in cassa)
    transaction_id = db.Column(db.Integer, db.ForeignKey("transactions.id"))
    abbinata_da = db.Column(db.String(20))                    # auto, manuale
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    transaction = db.relationship("Transaction")
    stornata_da = db.relationship("FatturaEmessa", remote_side=[id])

    __table_args__ = (db.UniqueConstraint("numero", "data", name="uq_fattura_emessa_numero_data"),)

    @property
    def stornata(self):
        return self.stornata_da_id is not None

    @property
    def bank_match(self):
        return self.transaction.bank_match if self.transaction else None


class EmailElaborata(db.Model):
    """Email già lette per le fatture emesse (per non rifare l'OCR a ogni controllo)."""
    __tablename__ = "email_elaborate"
    id = db.Column(db.Integer, primary_key=True)
    message_id = db.Column(db.String(300), unique=True, nullable=False)
    cartella = db.Column(db.String(200))
    oggetto = db.Column(db.String(300))
    data = db.Column(db.DateTime)
    esito = db.Column(db.String(200))                         # "2 fatture", "nessuna fattura", "errore: ..."
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# === SPESE CON CARTA: ordini Amazon e domande sul bot ===

class OrdineAmazon(db.Model):
    """Ordine Amazon letto dalla mail di conferma (inoltrata ad amministrazione@)."""
    __tablename__ = "ordini_amazon"
    id = db.Column(db.Integer, primary_key=True)
    numero = db.Column(db.String(30), unique=True, nullable=False)     # 405-1234567-1234567
    data = db.Column(db.Date)
    totale = db.Column(db.Float)
    articoli = db.Column(db.String(500))
    email_message_id = db.Column(db.String(300))
    bank_transaction_id = db.Column(db.Integer, db.ForeignKey("bank_transactions.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class RichiestaSpesa(db.Model):
    """Domanda fatta sul bot Telegram per un pagamento con carta da descrivere (es. Amazon)."""
    __tablename__ = "richieste_spesa"
    id = db.Column(db.Integer, primary_key=True)
    bank_transaction_id = db.Column(db.Integer, db.ForeignKey("bank_transactions.id"), unique=True, nullable=False)
    chat_id = db.Column(db.String(30))
    message_id = db.Column(db.Integer)
    stato = db.Column(db.String(20), default="inviata")     # inviata, registrata, ignorata
    transaction_id = db.Column(db.Integer, db.ForeignKey("transactions.id"))
    risposto_da = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class CashRegisterDaily(db.Model):
    __tablename__ = "cash_register_daily"
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, unique=True, nullable=False)
    total_amount = db.Column(db.Float, default=0)
    details = db.Column(db.Text)  # JSON
    contanti = db.Column(db.Float)   # pagamenti dallo Z-report (None = giorno importato prima della 2.4.0)
    bancomat = db.Column(db.Float)
    carta = db.Column(db.Float)
    synced_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# === RECURRING EXPENSES (Templates) ===

class RecurringExpense(db.Model):
    __tablename__ = "recurring_expenses"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    active = db.Column(db.Boolean, default=True)

    # Frequenza
    frequency = db.Column(db.String(20), nullable=False, default="mensile")  # mensile, bimestrale, trimestrale, semestrale, annuale, custom
    custom_days = db.Column(db.Integer)  # solo per frequency=custom
    generation_months = db.Column(db.Integer, default=3)  # finestra di generazione
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)  # opzionale
    last_generated_date = db.Column(db.Date)

    # Template transazione
    type = db.Column(db.String(10), nullable=False, default="uscita")  # entrata, uscita
    amount = db.Column(db.Float, nullable=False)
    iva_rate = db.Column(db.Float, default=0)
    description = db.Column(db.String(500))
    contact_id = db.Column(db.Integer, db.ForeignKey("contacts.id"))
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"))
    revenue_stream_id = db.Column(db.Integer, db.ForeignKey("revenue_streams.id"))
    payment_method = db.Column(db.String(20))
    payment_status = db.Column(db.String(20), default="da_pagare")
    due_days_offset = db.Column(db.Integer, default=0)  # giorni dopo la data per scadenza
    notes = db.Column(db.Text)
    official = db.Column(db.Boolean, default=True)

    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    contact = db.relationship("Contact")
    category = db.relationship("Category")
    revenue_stream = db.relationship("RevenueStream")
    creator = db.relationship("User")


# === BANK RECONCILIATION ===

class AutoRule(db.Model):
    """Regole automatiche unificate per categorizzazione (CBI + SDI + Cassa)."""
    __tablename__ = "auto_rules"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    active = db.Column(db.Boolean, default=True)
    priority = db.Column(db.Integer, default=0)
    applies_to = db.Column(db.String(20), default="tutti")  # tutti, banca, sdi, cassa

    # Condizioni (opzionali, combinate con AND)
    match_description = db.Column(db.String(300))
    match_counterpart = db.Column(db.String(200))
    match_partita_iva = db.Column(db.String(20))
    match_causale_abi = db.Column(db.String(10))
    match_amount_min = db.Column(db.Float)
    match_amount_max = db.Column(db.Float)
    match_direction = db.Column(db.String(10))  # C/D (CBI), ricevuta/emessa (SDI)

    # Azioni
    action_category_id = db.Column(db.Integer, db.ForeignKey("categories.id"))
    action_contact_id = db.Column(db.Integer, db.ForeignKey("contacts.id"))
    action_revenue_stream_id = db.Column(db.Integer, db.ForeignKey("revenue_streams.id"))
    action_description = db.Column(db.String(500))
    action_auto_create = db.Column(db.Boolean, default=False)
    action_payment_method = db.Column(db.String(20))  # contanti, bonifico, carta, assegno, altro
    action_iva_rate = db.Column(db.Float)  # 0, 4, 5, 10, 22
    action_notes = db.Column(db.String(500))
    action_date_offset = db.Column(db.Integer)  # giorni da sottrarre alla data
    action_date_end_prev_month = db.Column(db.Boolean, default=False)  # ultimo giorno mese precedente
    action_ignore = db.Column(db.Boolean, default=False)  # ignora il movimento bancario
    action_ignore_reason_id = db.Column(db.Integer, db.ForeignKey("ignore_reasons.id"))

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    action_category = db.relationship("Category")
    action_contact = db.relationship("Contact")
    action_revenue_stream = db.relationship("RevenueStream")
    action_ignore_reason = db.relationship("IgnoreReason", foreign_keys=[action_ignore_reason_id])

    bank_transactions = db.relationship("BankTransaction", backref="matched_rule", lazy="dynamic")


class CollegamentoBanca(db.Model):
    """Fatture/transazioni in più pagate dallo stesso movimento bancario (un bonifico per più fatture).
    La prima resta in BankTransaction.matched_transaction_id, le altre stanno qui."""
    __tablename__ = "collegamenti_banca"
    id = db.Column(db.Integer, primary_key=True)
    bank_transaction_id = db.Column(db.Integer, db.ForeignKey("bank_transactions.id"), nullable=False, index=True)
    transaction_id = db.Column(db.Integer, db.ForeignKey("transactions.id"), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class IgnoreReason(db.Model):
    """Motivi di ignorazione per movimenti bancari."""
    __tablename__ = "ignore_reasons"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    color = db.Column(db.String(10), default="#6c757d")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class BankTransaction(db.Model):
    """Movimenti bancari importati da file CBI."""
    __tablename__ = "bank_transactions"
    id = db.Column(db.Integer, primary_key=True)
    operation_date = db.Column(db.Date, nullable=False)
    value_date = db.Column(db.Date)
    amount = db.Column(db.Float, nullable=False)
    direction = db.Column(db.String(1), nullable=False)  # C=credito, D=debito
    causale_abi = db.Column(db.String(10))
    causale_description = db.Column(db.String(300))
    counterpart_name = db.Column(db.String(200))
    counterpart_address = db.Column(db.String(300))
    ordinante_abi_cab = db.Column(db.String(20))
    remittance_info = db.Column(db.Text)
    description = db.Column(db.Text)
    reference_code = db.Column(db.String(100))
    raw_data = db.Column(db.Text)
    dedup_hash = db.Column(db.String(64), unique=True)

    status = db.Column(db.String(20), default="non_riconciliato")  # non_riconciliato, riconciliato, ignorato
    matched_transaction_id = db.Column(db.Integer, db.ForeignKey("transactions.id"))
    matched_by = db.Column(db.String(20))  # auto, regola, manuale
    matched_rule_id = db.Column(db.Integer, db.ForeignKey("auto_rules.id"))
    ignore_reason_id = db.Column(db.Integer, db.ForeignKey("ignore_reasons.id"))
    import_batch_id = db.Column(db.String(50))

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    matched_transaction = db.relationship("Transaction", backref="bank_matches")
    ignore_reason = db.relationship("IgnoreReason", backref="bank_transactions")


class BankBalance(db.Model):
    """Saldo bancario a una data specifica (da CBI o inserimento manuale)."""
    __tablename__ = "bank_balances"
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False)
    balance = db.Column(db.Float, nullable=False)
    balance_type = db.Column(db.String(20), default="chiusura")  # apertura, chiusura
    source = db.Column(db.String(10), default="manuale")  # cbi, manuale
    notes = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# === APP SETTINGS ===

class Setting(db.Model):
    """Impostazioni applicazione (chiave-valore)."""
    __tablename__ = "settings"
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(512))


# === ALLEVAMENTO v2 ===

class Ciclo(db.Model):
    __tablename__ = "cicli_v2"
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    data_inizio = db.Column(db.Date, nullable=False)
    data_fine = db.Column(db.Date)
    note = db.Column(db.Text)
    attivo = db.Column(db.Boolean, default=True)
    # 3.5.0: ciclo nuovo aperto mentre il vecchio è ancora attivo (cicli accavallati). Si vede e ci si
    # scrive dalle pagine, ma bot, impianto e avvisi lavorano sul ciclo attivo; diventa attivo alla
    # chiusura del vecchio. Stati: attivo, in avvio (attivo=False, in_avvio=True), chiuso (data_fine).
    in_avvio = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def stato(self):
        if self.attivo:
            return "attivo"
        return "avvio" if self.in_avvio else "chiuso"

    @property
    def chiuso(self):
        return not self.attivo and not self.in_avvio


class Censimento(db.Model):
    __tablename__ = "censimenti"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False)
    data = db.Column(db.Date, nullable=False)
    operatore = db.Column(db.String(100))
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    ciclo = db.relationship("Ciclo", backref="censimenti")
    conteggi = db.relationship("CensimentoBox", backref="censimento", lazy="dynamic", cascade="all, delete-orphan")


class CensimentoBox(db.Model):
    __tablename__ = "censimento_box"
    id = db.Column(db.Integer, primary_key=True)
    censimento_id = db.Column(db.Integer, db.ForeignKey("censimenti.id"), nullable=False)
    box_numero = db.Column(db.Integer, nullable=False)
    quantita = db.Column(db.Integer, nullable=False, default=0)
    giorni_vita = db.Column(db.Integer)       # età media stimata dei suini nel box
    peso_stimato_kg = db.Column(db.Float)     # peso medio stimato per capo


class CurvaAccrescimento(db.Model):
    """Tabella età (giorni) → peso (kg) per stimare l'uno dall'altro
    al censimento, e per proiettare il peso odierno nel conteggio live.
    La razione (kg di mangime al giorno per capo, colonna «1» della curva di
    alimentazione del PC) per ora si mostra soltanto: pagina Curva di accrescimento."""
    __tablename__ = "curva_accrescimento"
    id = db.Column(db.Integer, primary_key=True)
    eta_giorni = db.Column(db.Integer, nullable=False, unique=True)
    peso_kg = db.Column(db.Float, nullable=False)
    # in produzione la colonna esiste dal modulo v1 come NOT NULL: i punti nuovi la devono avere
    razione_kg_giorno = db.Column(db.Float)


class EventoMortalita(db.Model):
    __tablename__ = "eventi_mortalita"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False)
    data = db.Column(db.Date, nullable=False)
    capannone_numero = db.Column(db.Integer, nullable=False)
    box_numero = db.Column(db.Integer)
    quantita = db.Column(db.Integer, nullable=False, default=1)
    causa = db.Column(db.String(100))
    note = db.Column(db.Text)
    registrato_da = db.Column(db.String(20), default="web")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # Le 3 azioni post-mortalità da tracciare (data/ora + chi le ha fatte)
    pc_alimentazione_data = db.Column(db.DateTime)
    pc_alimentazione_operatore = db.Column(db.String(100))
    webfarm_data = db.Column(db.DateTime)
    webfarm_operatore = db.Column(db.String(100))
    rift_data = db.Column(db.DateTime)
    rift_operatore = db.Column(db.String(100))
    aral_data = db.Column(db.DateTime)          # inviato all'ARAL (Associazione Regionale Allevatori)
    aral_operatore = db.Column(db.String(100))
    ciclo = db.relationship("Ciclo", backref="morti")


class Spostamento(db.Model):
    __tablename__ = "spostamenti_animali"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False)
    data = db.Column(db.Date, nullable=False)
    tipo = db.Column(db.String(20), nullable=False)  # 'interno', 'entrata', 'uscita'
    box_origine = db.Column(db.Integer)
    box_destinazione = db.Column(db.Integer)
    capannone_origine = db.Column(db.Integer)
    capannone_destinazione = db.Column(db.Integer)
    quantita = db.Column(db.Integer, nullable=False)
    motivo = db.Column(db.String(100))
    note = db.Column(db.Text)
    categoria_uscita = db.Column(db.String(20))  # 'fine_ciclo', 'scarto_sottopeso', 'agriturismo' (macellati) o 'venduti_agriturismo', solo per tipo='uscita'
    peso_medio_kg = db.Column(db.Float)  # per entrata/uscita
    bolla_path = db.Column(db.String(300))
    # Spostamento registrato anche sul PC di alimentazione (come per la mortalità)
    pc_alimentazione_data = db.Column(db.DateTime)
    pc_alimentazione_operatore = db.Column(db.String(100))
    registrato_da = db.Column(db.String(20), default="web")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # Riscontro del macello (3.0), solo per le uscite di fine ciclo e gli scarti: un camion = una riga.
    # Vuoto finché il riscontro non arriva; la scheda Soccida intanto stima il peso morto con la resa media.
    numero_bolla = db.Column(db.String(50))
    riscontro_data = db.Column(db.Date)
    capi_riscontrati = db.Column(db.Integer)
    peso_morto_kg = db.Column(db.Float)          # medio a capo
    riscontro_path = db.Column(db.String(300))   # foto del riscontro, relativa a UPLOAD_FOLDER
    ciclo = db.relationship("Ciclo", backref="spostamenti")
    box_svuotati = db.relationship("SpostamentoBox", cascade="all, delete-orphan", lazy="select",
                                   order_by="SpostamentoBox.box_numero")
    pagine_modello4 = db.relationship("PaginaModello4", order_by="PaginaModello4.ordine",
                                      cascade="all, delete-orphan", lazy="select")


class SpostamentoBox(db.Model):
    """Box da cui escono i capi di un camion (3.0), o in cui entrano i suinetti di un camion in entrata (3.1.1):
    il camion resta una riga sola in spostamenti_animali
    e qui si elencano i box svuotati, del tutto o in parte, con i capi tolti da ognuno.
    Se una uscita ha righe qui, il conteggio dei capi per box usa queste e non box_origine."""
    __tablename__ = "spostamenti_box"
    id = db.Column(db.Integer, primary_key=True)
    spostamento_id = db.Column(db.Integer, db.ForeignKey("spostamenti_animali.id"), nullable=False, index=True)
    box_numero = db.Column(db.Integer, nullable=False)
    capi = db.Column(db.Integer, nullable=False)
    svuotato = db.Column(db.Boolean, default=False)   # True = box svuotato del tutto


class SpeditoreSiero(db.Model):
    __tablename__ = "speditori_siero"
    id = db.Column(db.Integer, primary_key=True)
    # stessa azienda con sedi diverse = speditori diversi: unico solo azienda+indirizzo (controllato nelle route)
    azienda = db.Column(db.String(200), nullable=False)
    indirizzo = db.Column(db.String(300))
    tipo_siero = db.Column(db.String(100))
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def etichetta(self):
        return f"{self.azienda} ({self.indirizzo})" if self.indirizzo else self.azienda


class ConsegnaSiero(db.Model):
    __tablename__ = "consegne_siero"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False)
    data = db.Column(db.Date, nullable=False)
    ora = db.Column(db.Time)
    quantita_qli = db.Column(db.Float, nullable=False)
    perc_sostanza_secca = db.Column(db.Float)  # % sostanza secca contenuta nel lotto consegnato
    data_esaurimento = db.Column(db.Date)  # data in cui la cisterna è stata svuotata/lavata (chiude il periodo)
    ora_esaurimento = db.Column(db.Time)  # ora precisa di chiusura, per non sovrapporre i consumi col carico successivo
    lotto = db.Column(db.String(50))
    speditore = db.Column(db.String(200))  # legacy testo libero, sostituito da speditore_id
    speditore_id = db.Column(db.Integer, db.ForeignKey("speditori_siero.id"))
    trasportatore = db.Column(db.String(200))
    note = db.Column(db.Text)
    bolla_path = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    ciclo = db.relationship("Ciclo", backref="consegne_siero")
    speditore_rel = db.relationship("SpeditoreSiero", backref="consegne")



class ConsegnaMangime(db.Model):
    __tablename__ = "consegne_mangime"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False)
    data = db.Column(db.Date, nullable=False)
    ora = db.Column(db.Time)
    quantita_qli = db.Column(db.Float, nullable=False)       # quella della bolla (Veronesi)
    # 3.6.2: parte del camion messa fuori dai silos della cucina (es. in un silos non collegato): conta nella Soccida
    # (bolla intera) ma non nella giacenza dei silos della cucina
    fuori_cucina_qli = db.Column(db.Float)
    tipo_mangime = db.Column(db.String(100))
    numero_bolla = db.Column(db.String(50))
    fornitore = db.Column(db.String(200))

    @property
    def in_cucina_qli(self):
        return self.quantita_qli - (self.fuori_cucina_qli or 0)
    note = db.Column(db.Text)
    bolla_path = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    ciclo = db.relationship("Ciclo", backref="consegne_mangime")


class UsoPasto(db.Model):
    __tablename__ = "uso_pasti"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False)
    data = db.Column(db.Date, nullable=False)
    pasto = db.Column(db.Integer, nullable=False)
    linea = db.Column(db.Integer, nullable=False)
    mangime_qli = db.Column(db.Float)
    siero_qli = db.Column(db.Float)
    acqua_qli = db.Column(db.Float)
    tipo_mangime = db.Column(db.String(100))
    perc_siero = db.Column(db.Float)  # % sostituzione sostanza secca da siero nella ricetta
    perc_ss_siero_rif = db.Column(db.Float)  # % s.s. del carico di siero usato per calcolare perc_siero
    stimato = db.Column(db.Boolean, default=False)  # True se copiato dal pasto mattutino, non inserito manualmente
    fonte = db.Column(db.String(20))  # None/"manuale" = inserito a mano, "impianto" = letto dal PC di alimentazione
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    ciclo = db.relationship("Ciclo", backref="uso_pasti")


class OrarioPastoEffettivo(db.Model):
    """Orario reale di un pasto in un giorno preciso, quando è stato dato a un'ora diversa
    da quella standard di Impostazioni (es. pasto ritardato per aspettare il carico di siero).
    Vale per il pasto intero (tutte le linee) e sostituisce l'orario standard ovunque:
    attribuzione del siero ai carichi, giacenze, stime, "pasto avvenuto"."""
    __tablename__ = "orari_pasto_effettivi"
    __table_args__ = (db.UniqueConstraint("data", "pasto", name="uq_orario_pasto_effettivo"),)
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.Date, nullable=False)
    pasto = db.Column(db.Integer, nullable=False)
    ora = db.Column(db.Time, nullable=False)
    operatore = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class PaginaModello4(db.Model):
    """Pagina (foto o PDF) del Modello 4 di un'entrata o un'uscita di animali: documento di più pagine."""
    __tablename__ = "modello4_pagine"
    id = db.Column(db.Integer, primary_key=True)
    spostamento_id = db.Column(db.Integer, db.ForeignKey("spostamenti_animali.id"), nullable=False, index=True)
    path = db.Column(db.String(300), nullable=False)        # relativo a UPLOAD_FOLDER
    ordine = db.Column(db.Integer, default=0)
    caricato_da = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class RazioneBox(db.Model):
    __tablename__ = "razioni_box_v2"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False)
    data = db.Column(db.Date, nullable=False)
    box_numero = db.Column(db.Integer, nullable=False)
    percentuale = db.Column(db.Float, nullable=False)
    stimato = db.Column(db.Boolean, default=False)  # copiato dal giorno prima, non inserito a mano
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    ciclo = db.relationship("Ciclo", backref="razioni_box")


class Medicinale(db.Model):
    """Configurazione dei medicinali usati per i trattamenti (Impostazioni)."""
    __tablename__ = "medicinali"
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    tipo = db.Column(db.String(30), default="iniettabile")
    ml_per_kg = db.Column(db.Float)   # dosaggio per kg di peso vivo al giorno, nell'unità `unita` (non sempre ml)
    unita = db.Column(db.String(4))   # "ml" (iniettabili) o "g" (polveri in broda); vuoto = dedotto dal tipo
    per_capo = db.Column(db.Boolean, default=False)   # dose fissa a capo (es. vaccino 2 ml/capo), non per kg
    giorni_somministrazione = db.Column(db.Integer, nullable=False, default=1)
    giorni_sospensione = db.Column(db.Integer, nullable=False, default=0)
    attivo = db.Column(db.Boolean, default=True)

    @property
    def unita_dose(self):
        """"g" o "ml": quella impostata, altrimenti g per polveri/broda e ml per il resto."""
        if self.unita in ("g", "ml"):
            return self.unita
        t = (self.tipo or "").lower()
        return "g" if any(k in t for k in ("polver", "broda", "wsp", "mangim")) else "ml"
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Trattamento(db.Model):
    """Un corso di cura: una sola riga anche se dura più giorni (vedi
    Somministrazione per le singole dosi). Dosaggio/giorni copiati dal
    Medicinale al momento della creazione, così restano fissi anche se poi
    si cambia la configurazione in Impostazioni."""
    __tablename__ = "trattamenti"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False)
    medicinale_id = db.Column(db.Integer, db.ForeignKey("medicinali.id"), nullable=False)
    box_numero = db.Column(db.Integer)
    capannone_numero = db.Column(db.Integer)
    capannoni = db.Column(db.String(40))   # più capannoni insieme (es. "1,2,3", tutti = tutto l'allevamento): box e CAP vuoti
    numero_animali = db.Column(db.Integer, nullable=False)
    peso_medio_kg = db.Column(db.Float)  # peso medio a capo, per calcolare la dose totale
    data_inizio = db.Column(db.Date, nullable=False)
    operatore = db.Column(db.String(100))
    note = db.Column(db.Text)
    ml_per_kg = db.Column(db.Float)   # dose al giorno per kg, o a capo se per_capo
    per_capo = db.Column(db.Boolean, default=False)   # copiato dal medicinale alla creazione, come la dose
    giorni_somministrazione = db.Column(db.Integer, nullable=False)
    giorni_sospensione = db.Column(db.Integer, nullable=False)
    chiuso_anticipatamente = db.Column(db.Boolean, default=False)
    deceduto = db.Column(db.Boolean, default=False)   # chiuso perché l'animale è morto: niente sospensione
    gruppo = db.Column(db.String(32))   # stesso valore per i medicinali dati insieme allo stesso animale
    colore = db.Column(db.String(10))   # colore del marcatore sull'animale: blu, nero, rosso
    segno = db.Column(db.String(10))    # forma del segno: pallino, riga, s (senza = pallino, come prima)
    registrato_da = db.Column(db.String(20), default="web")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    ciclo = db.relationship("Ciclo", backref="trattamenti")
    medicinale = db.relationship("Medicinale")
    somministrazioni = db.relationship(
        "Somministrazione", backref="trattamento", lazy="dynamic",
        cascade="all, delete-orphan", order_by="Somministrazione.numero_giorno",
    )


class Somministrazione(db.Model):
    """Una singola dose effettivamente data, dentro un Trattamento."""
    __tablename__ = "somministrazioni"
    id = db.Column(db.Integer, primary_key=True)
    trattamento_id = db.Column(db.Integer, db.ForeignKey("trattamenti.id"), nullable=False)
    numero_giorno = db.Column(db.Integer, nullable=False)
    data = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class CalibrazioneGiacenza(db.Model):
    """Ricalibrazione manuale della giacenza (es. da un conteggio fisico dei
    silos), per riallineare i calcoli invece di sommare dall'inizio dei
    tempi. Le calibrazioni passate restano tutte in archivio, ma il calcolo
    usa sempre solo l'ultima prima del momento richiesto."""
    __tablename__ = "calibrazioni_giacenza"
    id = db.Column(db.Integer, primary_key=True)
    tipo = db.Column(db.String(20), nullable=False, default="mangime")
    valore_q = db.Column(db.Float, nullable=False)
    timestamp = db.Column(db.DateTime, nullable=False)
    # 3.5.0: vuoto = conto della stalla; un ciclo in avvio ha la sua giacenza (silo dei piccoli)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"))
    operatore = db.Column(db.String(100))
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# ── Impianto di alimentazione (collegamento opzionale, vedi services/impianto) ──────────────────

class ImpiantoControllo(db.Model):
    """Esito di un controllo periodico dell'impianto (heartbeat)."""
    __tablename__ = "impianto_controlli"
    id = db.Column(db.Integer, primary_key=True)
    istante = db.Column(db.DateTime, nullable=False, index=True)   # ora reale del controllo
    raggiungibile = db.Column(db.Boolean, nullable=False)
    fase = db.Column(db.String(30))
    stato = db.Column(db.String(200))                  # frase di stato così come scritta dall'impianto
    ora_pc = db.Column(db.Time)                        # orologio dell'impianto
    scarto_orologio_s = db.Column(db.Integer)          # ora reale − ora dell'impianto, in secondi
    prossimo_pasto = db.Column(db.Time)                # orario dell'impianto
    orari = db.Column(db.String(100))                  # orari dei pasti impostati, es. "07:00,12:50,18:00"
    errore = db.Column(db.Text)


class ImpiantoLinea(db.Model):
    """Quantitativi di una linea in un pasto letti dall'impianto.
    stato: proposta (da approvare, modalità con verifica) → approvata/scartata; registrata = scritta
    nel gestionale in automatico. uso_pasto_id = riga di uso_pasti creata/aggiornata."""
    __tablename__ = "impianto_letture_linee"
    __table_args__ = (db.UniqueConstraint("data", "orario_pasto", "linea", name="uq_impianto_linea"),)
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.Date, nullable=False, index=True)
    orario_pasto = db.Column(db.Time, nullable=False)   # orario del pasto sull'impianto (es. 07:00)
    pasto = db.Column(db.Integer)                       # numero del pasto nel gestionale (1, 2, 3)
    linea = db.Column(db.Integer, nullable=False)
    acqua_qli = db.Column(db.Float)
    siero_qli = db.Column(db.Float)
    farina_qli = db.Column(db.Float)
    totale_qli = db.Column(db.Float)
    acqua_teorica_qli = db.Column(db.Float)
    siero_teorico_qli = db.Column(db.Float)
    farina_teorica_qli = db.Column(db.Float)
    conferme = db.Column(db.Integer)                    # letture identiche che confermano i valori
    confermato = db.Column(db.Boolean, default=False)
    ricetta = db.Column(db.String(100))                 # ricetta in uso sulla linea (nome scritto sullo schermo)
    rapporto = db.Column(db.Float)                      # rapporto di diluizione impostato per quella ricetta
    inizio = db.Column(db.DateTime)                     # ora reale di inizio e fine della linea
    fine = db.Column(db.DateTime)
    stato = db.Column(db.String(20), nullable=False, default="proposta")
    uso_pasto_id = db.Column(db.Integer, db.ForeignKey("uso_pasti.id"))
    # 3.5.0: ciclo su cui è stata spostata la lettura (pasto dei piccoli di un ciclo in avvio);
    # vuoto = ciclo attivo, come sempre
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"))
    decisa_da = db.Column(db.String(100))               # chi ha approvato/scartato
    decisa_il = db.Column(db.DateTime)
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class ImpiantoEvento(db.Model):
    """Eventi del pasto e anomalie dell'impianto (con fotografia dello schermo per le anomalie)."""
    __tablename__ = "impianto_eventi"
    id = db.Column(db.Integer, primary_key=True)
    istante = db.Column(db.DateTime, nullable=False, index=True)
    tipo = db.Column(db.String(30), nullable=False)
    orario_pasto = db.Column(db.Time)
    linea = db.Column(db.Integer)
    messaggio = db.Column(db.Text)
    immagine = db.Column(db.String(300))                # percorso della fotografia, relativo alla cartella dati
    anomalia = db.Column(db.Boolean, default=False)


# === SOCCIDA (3.0): contratto, previsioni e anticipi, uno per ciclo ===

class SoccidaParametri(db.Model):
    """Contratto di soccida, dati del ciclo e scenario standard: una riga per ciclo, così cambiare
    il contratto non modifica i cicli chiusi. Si modificano in Allevamento › Soccida › Impostazioni.
    I valori di partenza e il loro significato sono in app/services/soccida.py (Contratto, Scenario)."""
    __tablename__ = "soccida_parametri"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False, unique=True)
    # contratto
    minimo_annuo = db.Column(db.Float, nullable=False, default=98000.0)
    posti = db.Column(db.Integer, default=1820)
    prezzo_partenza = db.Column(db.Float, nullable=False, default=1.45)
    premio_tabella_perc = db.Column(db.Float, nullable=False, default=20.0)
    quota_scarti_perc = db.Column(db.Float, nullable=False, default=50.0)
    calo_scarti_perc = db.Column(db.Float, nullable=False, default=16.38)
    resa_partenza_perc = db.Column(db.Float, nullable=False, default=82.0)
    premio_extra_perc = db.Column(db.Float, nullable=False, default=0.0)
    # dati del ciclo
    ultimo_giorno_pagato_prec = db.Column(db.Date)        # del ciclo precedente: da lì partono i giorni del minimo
    giacenza_iniziale_kg = db.Column(db.Float)            # mangime nei silos a inizio ciclo
    giacenza_finale_kg = db.Column(db.Float)              # comunicata a Veronesi a fine ciclo
    premi_perc = db.Column(db.Float, nullable=False, default=8.0)   # premi da prontuario
    premi_noti = db.Column(db.Boolean, default=False)     # True quando Veronesi li ha comunicati
    suini_cabianca = db.Column(db.Integer, default=0)     # suini di Fattoria Ca' Bianca nel ciclo: esclusi dal conto
    fornitori_siero_piva = db.Column(db.String(200))      # partite IVA dei fornitori di siero, separate da virgola
    anticipi_pagante = db.Column(db.String(200))          # testo da cercare nell'ordinante dei bonifici degli anticipi
    # scenario standard
    primo_carico = db.Column(db.Date)
    ultimo_carico = db.Column(db.Date)
    date_confermate = db.Column(db.Boolean, default=False)
    peso_extra_kg = db.Column(db.Float, nullable=False, default=0.0)
    resa_perc = db.Column(db.Float, nullable=False, default=83.0)
    morti_giorno = db.Column(db.Float, nullable=False, default=1.0)
    capi_carico = db.Column(db.Integer, nullable=False, default=130)
    carichi_giorno = db.Column(db.Integer, nullable=False, default=2)
    # 3.8.0: siero e scarti previsti. Vuoti = valori di partenza dal ciclo precedente (soccida_dati.valori_di_partenza)
    siero_sost_perc = db.Column(db.Float)                 # sostituzione media della s.s. con il siero nel ciclo
    scarti_capi = db.Column(db.Integer)                   # carico di scarti previsto
    scarti_peso_kg = db.Column(db.Float)                  # peso vivo medio degli scarti
    scarti_data = db.Column(db.Date)                      # quando partono
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    ciclo = db.relationship("Ciclo", backref=db.backref("soccida", uselist=False))


class SoccidaTabella(db.Model):
    """Una riga della tabella di rapporto del contratto: indice di conversione → percentuale."""
    __tablename__ = "soccida_tabella"
    __table_args__ = (db.UniqueConstraint("ciclo_id", "indice", name="uq_soccida_tabella"),)
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False, index=True)
    indice = db.Column(db.Float, nullable=False)
    percentuale = db.Column(db.Float, nullable=False)


class SoccidaAnticipo(db.Model):
    """Anticipo pagato da Veronesi nel ciclo. Inserito a mano o confermato da un bonifico trovato in banca."""
    __tablename__ = "soccida_anticipi"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False, index=True)
    data = db.Column(db.Date, nullable=False)
    importo = db.Column(db.Float, nullable=False)
    nota = db.Column(db.String(200))
    bank_transaction_id = db.Column(db.Integer, db.ForeignKey("bank_transactions.id"), unique=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class SoccidaFattura(db.Model):
    """Assegna a mano una fattura di siero a un ciclo (o la esclude con ciclo_id vuoto) quando la data
    non basta: fatture a cavallo tra due cicli. Senza una riga qui decide la data della fattura."""
    __tablename__ = "soccida_fatture"
    id = db.Column(db.Integer, primary_key=True)
    sdi_invoice_id = db.Column(db.Integer, db.ForeignKey("sdi_invoices.id"), nullable=False, unique=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"))


class SoccidaFotografia(db.Model):
    """Fotografia del conto di soccida (3.6.0): i numeri finali del ciclo salvati così com'erano, per confrontarli
    con la liquidazione di Veronesi e perché non cambino se domani cambia una regola o un dato. Si può rifare:
    vale l'ultima. dati: JSON con le chiavi di app/services/cicli_riepilogo.py (CAMPI)."""
    __tablename__ = "soccida_fotografie"
    id = db.Column(db.Integer, primary_key=True)
    ciclo_id = db.Column(db.Integer, db.ForeignKey("cicli_v2.id"), nullable=False, index=True)
    creata_il = db.Column(db.DateTime, nullable=False, default=datetime.now)
    operatore = db.Column(db.String(100))
    liquidato_eur = db.Column(db.Float)       # importo della liquidazione di Veronesi (pagato), se arrivata
    nota = db.Column(db.String(300))
    dati = db.Column(db.Text, nullable=False)


class CicloStorico(db.Model):
    """Ciclo vecchio, di prima del gestionale (3.6.0): solo i dati finali, copiati dall'Excel «Calcoli compenso
    Soccida» e da controllare (controllato). Compare solo nella tabella dei cicli a confronto."""
    __tablename__ = "cicli_storico"
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    data_inizio = db.Column(db.Date, nullable=False)
    data_fine = db.Column(db.Date)
    posti = db.Column(db.Integer)
    capi_entrati = db.Column(db.Integer)          # suini ricevuti (con quelli di Fattoria Ca' Bianca)
    capi_cabianca = db.Column(db.Integer)         # suini di Fattoria Ca' Bianca (esclusi dal conto)
    capi_usciti = db.Column(db.Integer)           # consegnati al macello per Veronesi
    morti = db.Column(db.Integer)
    giacenza_iniziale_kg = db.Column(db.Float)
    mangime_bolle_kg = db.Column(db.Float)
    giacenza_finale_kg = db.Column(db.Float)
    mangime_consumato_kg = db.Column(db.Float)
    carne_kg = db.Column(db.Float)
    indice = db.Column(db.Float)
    premi_perc = db.Column(db.Float)              # da prontuario
    premio_extra_perc = db.Column(db.Float)       # «Esselunga» fino al ciclo 5
    siero_eur = db.Column(db.Float)
    resa_eur = db.Column(db.Float)
    minimo_eur = db.Column(db.Float)
    giorni_pagati = db.Column(db.Integer)
    anticipi_eur = db.Column(db.Float)
    saldo_eur = db.Column(db.Float)               # bonifico ricevuto a saldo
    peso_vivo_medio_kg = db.Column(db.Float)      # dalle bolle dei carichi (3.6.2)
    resa_macello_perc = db.Column(db.Float)       # peso morto / peso vivo (3.6.2)
    fuori_cucina_kg = db.Column(db.Float)         # mangime delle bolle non passato dai silos della cucina (3.6.2)
    controllato = db.Column(db.Boolean, default=False)
    note = db.Column(db.Text)


class SieroFatturaRiga(db.Model):
    """Riga letta da una fattura di siero (3.0): un carico (DDT, data, tonnellate, importo) abbinato,
    quando si trova, alla consegna registrata in Consegne. Scritte da app/services/siero_fatture.py.
    Una fattura già letta ha sempre almeno una riga: se non contiene carichi, una riga di tipo «vuota»."""
    __tablename__ = "siero_fatture_righe"
    id = db.Column(db.Integer, primary_key=True)
    sdi_invoice_id = db.Column(db.Integer, db.ForeignKey("sdi_invoices.id"), nullable=False, index=True)
    tipo = db.Column(db.String(10), nullable=False, default="carico")   # carico | extra (gasolio) | vuota
    ddt = db.Column(db.String(50))
    data = db.Column(db.Date)
    tonnellate = db.Column(db.Float)
    importo_netto = db.Column(db.Float)       # come stampato in fattura, senza IVA
    importo = db.Column(db.Float)             # carico con la sua parte di gasolio e di IVA: la somma dà il totale fattura
    descrizione = db.Column(db.String(200))
    consegna_id = db.Column(db.Integer, db.ForeignKey("consegne_siero.id"), index=True)
    come = db.Column(db.String(10))           # come è stata abbinata: bolla | data
    fattura = db.relationship("SdiInvoice")
    consegna = db.relationship("ConsegnaSiero")


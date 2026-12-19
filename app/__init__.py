import os
import logging
from flask import Flask, render_template_string, flash, redirect, request
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect, CSRFError

db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()
csrf = CSRFProtect()


def create_app():
    """Crea l'app. Cosa avvia dipende da RUOLO (web, servizi, impianto, sviluppo, completo): vedi app/ruoli.py."""
    from app.ruoli import ruolo_corrente, migra_schema, avvia_servizi, carica_moduli, WEB
    ruolo = ruolo_corrente()

    app = Flask(__name__)
    app.config.from_object("app.config.Config")
    app.config["RUOLO"] = ruolo
    # Dietro Caddy: IP reale del client e schema https dagli header X-Forwarded-*
    # (la porta è pubblicata solo su 127.0.0.1, quindi gli header arrivano solo dal proxy)
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # Ensure data directory exists
    os.makedirs(os.path.join(app.root_path, "..", "data"), exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # Fix SQLite path to be absolute
    db_uri = app.config["SQLALCHEMY_DATABASE_URI"]
    if db_uri.startswith("sqlite:///") and not db_uri.startswith("sqlite:////"):
        db_path = db_uri.replace("sqlite:///", "")
        abs_path = os.path.join(app.root_path, "..", db_path)
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{os.path.abspath(abs_path)}"

    # Database dei moduli (data/<modulo>.db) come "bind" di SQLAlchemy: vanno dichiarati prima di init_app
    if carica_moduli(ruolo):
        from app import moduli as _moduli
        _moduli.configura_database(app)

    # WAL + attesa se il DB è occupato (più processi scrivono insieme): vedi app/utils/sqlite.py
    from app.utils.sqlite import configura_sqlite
    configura_sqlite()

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)

    login_manager.login_view = "auth.login"
    login_manager.login_message = "Effettua il login per accedere."
    login_manager.login_message_category = "warning"

    from app.models import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    @app.before_request
    def _proteggi_uploads():
        # Allegati (bolle, fatture, ricevute) stanno sotto static/ ma non devono essere
        # pubblici: solo per utenti loggati. normpath evita aggiramenti tipo "./uploads/..".
        import posixpath
        from flask import request, abort
        from flask_login import current_user
        if request.endpoint == "static" and not current_user.is_authenticated:
            filename = posixpath.normpath((request.view_args or {}).get("filename", "")).lstrip("/")
            if filename == "uploads" or filename.startswith("uploads/"):
                abort(404)

    # Register blueprints
    from app.routes.auth import bp as auth_bp
    from app.routes.dashboard import bp as dashboard_bp
    from app.routes.prima_nota import bp as prima_nota_bp
    from app.routes.fatture import bp as fatture_bp
    from app.routes.fatture_emesse import bp as fatture_emesse_bp
    from app.routes.controllo import bp as controllo_bp
    from app.routes.cassa import bp as cassa_bp
    from app.routes.movimenti import bp as movimenti_bp
    from app.routes.anagrafica import bp as anagrafica_bp
    from app.routes.categorie import bp as categorie_bp
    from app.routes.analisi import bp as analisi_bp
    from app.routes.scadenzario import bp as scadenzario_bp
    from app.routes.impostazioni import bp as impostazioni_bp
    from app.routes.banca import bp as banca_bp
    from app.routes.ricorrenti import bp as ricorrenti_bp
    from app.routes.allevamento import bp as allevamento_bp
    from app.routes import soccida as _soccida  # noqa: F401  (aggiunge le pagine della soccida al blueprint dell'allevamento)
    from app.routes.impianto import bp as impianto_bp
    from app.routes.salute import bp as salute_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(prima_nota_bp)
    app.register_blueprint(fatture_bp)
    app.register_blueprint(fatture_emesse_bp)
    app.register_blueprint(controllo_bp)
    app.register_blueprint(cassa_bp)
    app.register_blueprint(movimenti_bp)
    app.register_blueprint(anagrafica_bp)
    app.register_blueprint(categorie_bp)
    app.register_blueprint(analisi_bp)
    app.register_blueprint(scadenzario_bp)
    app.register_blueprint(impostazioni_bp)
    app.register_blueprint(banca_bp)
    app.register_blueprint(ricorrenti_bp)
    app.register_blueprint(allevamento_bp)
    app.register_blueprint(impianto_bp)
    app.register_blueprint(salute_bp)

    # Logging
    logging.basicConfig(level=logging.INFO)
    # il job degli avvisi gira ogni minuto: le righe INFO di apscheduler riempirebbero il registro
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    # httpx logga ogni richiesta con l'URL completo, che per Telegram contiene il token del bot
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app.logger.setLevel(logging.INFO)

    # Error handlers
    ERROR_TEMPLATE = '''
    {% extends "base.html" %}
    {% block title %}Errore - Ca Bianca Gestionale{% endblock %}
    {% block content %}
    <div class="cb-card p-4 text-center" style="max-width:500px;margin:2rem auto">
        <h2 class="text-danger mb-3">{{ title }}</h2>
        <p>{{ message }}</p>
        <a href="{{ url_for('dashboard.index') }}" class="btn btn-cb mt-2">Torna al cruscotto</a>
    </div>
    {% endblock %}
    {% block public_content %}
    <div class="cb-login-container">
        <div class="cb-login-card text-center">
            <h2 class="text-danger">{{ title }}</h2>
            <p>{{ message }}</p>
            <a href="{{ url_for('auth.login') }}" class="btn btn-cb mt-2">Torna al login</a>
        </div>
    </div>
    {% endblock %}
    '''

    @app.errorhandler(CSRFError)
    def handle_csrf_error(e):
        import sys
        from flask_login import current_user
        try:
            is_auth = current_user.is_authenticated
            print(f"[CSRF] {e.description} | URL={request.url} | auth={is_auth} | referrer={request.referrer}", file=sys.stderr, flush=True)
            if request.headers.get("X-Requested-With") == "fetch":
                # invio in background: la pagina chiede un token nuovo e riprova da sola
                from flask import jsonify
                return jsonify(error="Sessione scaduta: ricarica la pagina e riprova.", csrf_scaduto=True), 400
            if is_auth:
                flash("Sessione scaduta: ricarica la pagina e riprova.", "warning")
                return redirect(request.referrer or request.url)
        except Exception as exc:
            print(f"[CSRF] handler exception: {exc}", file=sys.stderr, flush=True)
        return ("<h2>Sessione scaduta</h2>"
                "<p>Il modulo e' scaduto. <a href='/login'>Torna al login</a></p>"), 400

    @app.errorhandler(400)
    def handle_400(e):
        import sys, traceback
        ct = request.content_type or 'none'
        cl = request.content_length or 0
        print(f"[400] {e} | URL={request.url} | method={request.method} | content-type={ct} | content-length={cl}", file=sys.stderr, flush=True)
        print(traceback.format_exc(), file=sys.stderr, flush=True)
        return ("<h2>Richiesta non valida</h2>"
                "<p>Controlla i dati inseriti e riprova. "
                "<a href='javascript:history.back()'>Torna indietro</a></p>"), 400

    @app.errorhandler(403)
    def handle_403(e):
        return render_template_string(ERROR_TEMPLATE,
            title="Accesso negato",
            message="Non hai i permessi per questa operazione."), 403

    @app.errorhandler(404)
    def handle_404(e):
        return render_template_string(ERROR_TEMPLATE,
            title="Pagina non trovata",
            message="La pagina richiesta non esiste."), 404

    @app.errorhandler(500)
    def handle_500(e):
        app.logger.error(f"Internal error: {e}")
        return render_template_string(ERROR_TEMPLATE,
            title="Errore interno",
            message="Si e' verificato un errore. Riprova tra qualche istante."), 500

    # Template context
    BLUEPRINT_SECTION_MAP = {
        'prima_nota': 'finanza', 'fatture': 'finanza', 'cassa': 'finanza',
        'movimenti': 'finanza', 'anagrafica': 'finanza', 'fatture_emesse': 'finanza', 'controllo': 'finanza',
        'categorie': 'finanza', 'analisi': 'finanza', 'scadenzario': 'finanza',
        'banca': 'finanza', 'ricorrenti': 'finanza',
        'allevamento': 'allevamento',
    }

    @app.context_processor
    def inject_globals():
        # sezione (= tema colori): nucleo dalla mappa; un modulo usa il suo nome (es. theme-prodotti)
        current_section = BLUEPRINT_SECTION_MAP.get(request.blueprint) or (
            request.blueprint if request.blueprint in app.extensions.get("moduli", {}) else 'finanza')
        from app.version import VERSIONE
        from app import moduli
        stati = app.extensions.get("moduli", {})
        return {"app_name": "Ca Bianca Gestionale", "current_section": current_section, "versione": VERSIONE,
                # moduli caricati senza errori (il menu mostra le loro sezioni) e le loro versioni
                "moduli_attivi": moduli.attivi(app),
                "versioni_moduli": {n: s.get("versione") for n, s in stati.items() if s.get("attivo")}}

    # Schema del database: lo aggiorna solo il processo del sito (RUOLO web/sviluppo/completo).
    # Gli altri (servizi, impianto) aspettano che il sito l'abbia portato alla loro versione.
    with app.app_context():
        if migra_schema(ruolo):
            _init_db_nucleo(app)
        else:
            _attendi_schema_nucleo(app)

    # Moduli (app/moduli): solo chi migra lo schema aggiorna anche i loro database
    if carica_moduli(ruolo):
        from app import moduli
        moduli.carica(app, migra=migra_schema(ruolo))

    # Scheduler (backup, cassa, email, avvisi...) e bot Telegram: solo RUOLO servizi (o completo)
    if avvia_servizi(ruolo):
        _init_scheduler(app)

    # Il sito, riavviato da solo con "deploy.sh sito", avvisa su Telegram con la sua versione
    if ruolo == WEB:
        from app.services.avvio import messaggio_avvio_sito
        messaggio_avvio_sito(app)

    return app


def _attendi_schema_nucleo(app):
    """Aspetta (max ATTESA_SCHEMA_SECONDI, default 180) che il sito abbia aggiornato gestionale.db.

    Il sito, a fine _init_db_nucleo, scrive la sua versione nel Setting "schema_nucleo". Se è uguale
    o più nuova di quella di questo processo lo schema va bene (le migrazioni aggiungono soltanto).
    Allo scadere si parte comunque, con un avviso nel registro: meglio un servizio che forse trova
    una colonna mancante che un bot fermo.
    """
    import time
    from app.models import Setting
    from app.ruoli import confronta_versioni
    from app.version import VERSIONE
    limite = time.time() + float(os.environ.get("ATTESA_SCHEMA_SECONDI", "180"))
    while True:
        try:
            s = db.session.get(Setting, "schema_nucleo")
            if s and confronta_versioni(s.value, VERSIONE) >= 0:
                return
            trovato = s.value if s else None
        except Exception:
            trovato = None
        finally:
            db.session.remove()
        if time.time() >= limite:
            app.logger.warning(f"Schema del gestionale alla versione {trovato}, questo processo è {VERSIONE}: "
                               f"parto comunque (il sito non l'ha aggiornato in tempo?)")
            return
        time.sleep(3)


def _pre_migrate_rename(sqlalchemy):
    """Rinomina tabelle/colonne legacy prima che create_all usi i nuovi nomi."""
    try:
        r = db.session.execute(sqlalchemy.text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='lotti_produttivi'"
        ))
        if r.fetchone():
            db.session.execute(sqlalchemy.text(
                "ALTER TABLE lotti_produttivi RENAME TO cicli_produttivi"))
            db.session.execute(sqlalchemy.text(
                "ALTER TABLE cicli_produttivi RENAME COLUMN lotto_id TO ciclo_id"))
            db.session.execute(sqlalchemy.text(
                "ALTER TABLE box_cicli RENAME COLUMN lotto_id TO ciclo_id"))
            db.session.commit()
    except Exception as e:
        db.session.rollback()

    try:
        r = db.session.execute(sqlalchemy.text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='uso_pasti'"
        ))
        if r.fetchone():
            db.session.execute(sqlalchemy.text(
                "ALTER TABLE uso_pasti RENAME COLUMN mangime_kg TO mangime_qli"))
            db.session.execute(sqlalchemy.text(
                "ALTER TABLE uso_pasti RENAME COLUMN siero_kg TO siero_qli"))
            db.session.commit()
    except Exception:
        db.session.rollback()

    try:
        r = db.session.execute(sqlalchemy.text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='uso_pasti'"
        ))
        if r.fetchone():
            db.session.execute(sqlalchemy.text(
                "ALTER TABLE uso_pasti RENAME COLUMN acqua_litri TO acqua_qli"))
            db.session.execute(sqlalchemy.text(
                "UPDATE uso_pasti SET acqua_qli = acqua_qli / 100.0 WHERE acqua_qli IS NOT NULL"))
            db.session.commit()
    except Exception:
        db.session.rollback()


def _init_db_nucleo(app):
    """Crea/aggiorna lo schema di gestionale.db e i dati iniziali. Solo nel processo del sito (app/ruoli.py).

    Le tabelle dei moduli NON si creano qui: ogni modulo ha il suo database e le sue migrazioni
    (app/moduli). Per questo create_all è limitato al database principale (bind_key=None).
    """
    import sqlalchemy

    _pre_migrate_rename(sqlalchemy)

    try:
        db.create_all(bind_key=None)
    except sqlalchemy.exc.OperationalError:
        pass  # Tables already exist (race condition with multiple workers)

    # Migrazioni incrementali per colonne aggiunte dopo il primo deploy
    _migrate_columns = [
        ("auto_rules", "action_payment_method", "VARCHAR(20)"),
        ("auto_rules", "action_iva_rate", "FLOAT"),
        ("auto_rules", "action_notes", "VARCHAR(500)"),
        ("auto_rules", "action_date_offset", "INTEGER"),
        ("auto_rules", "action_date_end_prev_month", "BOOLEAN DEFAULT 0"),
        ("bank_transactions", "ignore_reason_id", "INTEGER REFERENCES ignore_reasons(id)"),
        ("transactions", "recurring_expense_id", "INTEGER REFERENCES recurring_expenses(id)"),
        ("bank_transactions", "description", "TEXT"),
        ("users", "sections", "TEXT DEFAULT '[\"finanza\"]'"),
        ("auto_rules", "action_ignore", "BOOLEAN DEFAULT 0"),
        ("auto_rules", "action_ignore_reason_id", "INTEGER REFERENCES ignore_reasons(id)"),
        ("censimento_box", "giorni_vita", "INTEGER"),
        ("censimento_box", "peso_stimato_kg", "REAL"),
        ("uso_pasti", "stimato", "BOOLEAN DEFAULT 0"),
        ("consegne_siero", "perc_sostanza_secca", "REAL"),
        ("uso_pasti", "perc_ss_siero_rif", "REAL"),
        ("consegne_siero", "bolla_path", "VARCHAR(300)"),
        ("consegne_mangime", "bolla_path", "VARCHAR(300)"),
        ("consegne_siero", "data_esaurimento", "DATE"),
        ("consegne_siero", "ora_esaurimento", "TIME"),
        ("spostamenti_animali", "categoria_uscita", "VARCHAR(20)"),
        ("spostamenti_animali", "peso_medio_kg", "REAL"),
        ("spostamenti_animali", "bolla_path", "VARCHAR(300)"),
        ("trattamenti", "peso_medio_kg", "REAL"),
        # calibrazioni_giacenza: tabella nuova, creata da db.create_all(), nessuna colonna da aggiungere qui.
        ("eventi_mortalita", "pc_alimentazione_data", "DATETIME"),
        ("eventi_mortalita", "pc_alimentazione_operatore", "VARCHAR(100)"),
        ("eventi_mortalita", "webfarm_data", "DATETIME"),
        ("eventi_mortalita", "webfarm_operatore", "VARCHAR(100)"),
        ("eventi_mortalita", "rift_data", "DATETIME"),
        ("eventi_mortalita", "rift_operatore", "VARCHAR(100)"),
        ("eventi_mortalita", "aral_data", "DATETIME"),
        ("eventi_mortalita", "aral_operatore", "VARCHAR(100)"),
        ("trattamenti", "chiuso_anticipatamente", "BOOLEAN DEFAULT 0"),
        ("razioni_box_v2", "stimato", "BOOLEAN DEFAULT 0"),
        ("consegne_siero", "speditore_id", "INTEGER REFERENCES speditori_siero(id)"),
        ("spostamenti_animali", "pc_alimentazione_data", "DATETIME"),
        ("spostamenti_animali", "pc_alimentazione_operatore", "VARCHAR(100)"),
        ("uso_pasti", "fonte", "VARCHAR(20)"),
        ("trattamenti", "deceduto", "BOOLEAN DEFAULT 0"),
        ("trattamenti", "gruppo", "VARCHAR(32)"),
        ("trattamenti", "colore", "VARCHAR(10)"),
        ("sdi_invoices", "importo_da_pagare", "FLOAT"),
        ("cash_register_daily", "contanti", "FLOAT"),
        ("cash_register_daily", "bancomat", "FLOAT"),
        ("cash_register_daily", "carta", "FLOAT"),
        ("impianto_letture_linee", "ricetta", "VARCHAR(100)"),
        ("impianto_letture_linee", "rapporto", "REAL"),
        ("trattamenti", "segno", "VARCHAR(10)"),
        ("trattamenti", "capannoni", "VARCHAR(40)"),
        ("medicinali", "unita", "VARCHAR(4)"),
        # 3.3.1: dose a capo (vaccini) invece che per kg
        ("medicinali", "per_capo", "BOOLEAN DEFAULT 0"),
        ("trattamenti", "per_capo", "BOOLEAN DEFAULT 0"),
        # 3.0 Soccida: riscontro del macello sulle uscite (le tabelle soccida_* e spostamenti_box le crea db.create_all())
        ("spostamenti_animali", "numero_bolla", "VARCHAR(50)"),
        ("spostamenti_animali", "riscontro_data", "DATE"),
        ("spostamenti_animali", "capi_riscontrati", "INTEGER"),
        ("spostamenti_animali", "peso_morto_kg", "REAL"),
        ("spostamenti_animali", "riscontro_path", "VARCHAR(300)"),
        # 3.0.6: razione della curva (in produzione c'è già dal modulo v1)
        ("curva_accrescimento", "razione_kg_giorno", "FLOAT"),
        # 3.5.0: ciclo in avvio (cicli accavallati), letture del PC spostate, giacenza per ciclo
        ("cicli_v2", "in_avvio", "BOOLEAN DEFAULT 0"),
        ("impianto_letture_linee", "ciclo_id", "INTEGER REFERENCES cicli_v2(id)"),
        ("calibrazioni_giacenza", "ciclo_id", "INTEGER REFERENCES cicli_v2(id)"),
        # 3.6.2: mangime fuori dai silos della cucina; peso vivo e resa dei cicli storici
        ("consegne_mangime", "fuori_cucina_qli", "REAL"),
        ("cicli_storico", "peso_vivo_medio_kg", "REAL"),
        ("cicli_storico", "resa_macello_perc", "REAL"),
        ("cicli_storico", "fuori_cucina_kg", "REAL"),
        # 3.8.0: siero e scarti previsti nello scenario della soccida
        ("soccida_parametri", "siero_sost_perc", "REAL"),
        ("soccida_parametri", "scarti_capi", "INTEGER"),
        ("soccida_parametri", "scarti_peso_kg", "REAL"),
        ("soccida_parametri", "scarti_data", "DATE"),
    ]
    for table, col, col_type in _migrate_columns:
        try:
            db.session.execute(sqlalchemy.text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}"))
            db.session.commit()
        except sqlalchemy.exc.OperationalError:
            db.session.rollback()  # Column already exists
    # 2.5.9: unità del dosaggio dei medicinali già presenti (polveri in broda = grammi, gli altri = ml)
    try:
        db.session.execute(sqlalchemy.text(
            "UPDATE medicinali SET unita = CASE WHEN lower(coalesce(tipo,'')) LIKE '%polver%' "
            "OR lower(coalesce(tipo,'')) LIKE '%broda%' OR lower(nome) LIKE '%wsp%' THEN 'g' ELSE 'ml' END "
            "WHERE unita IS NULL OR unita = ''"))
        db.session.commit()
    except sqlalchemy.exc.OperationalError:
        db.session.rollback()

    # speditori_siero nasceva con UNIQUE(azienda): stessa azienda con sedi diverse
    # deve poter esistere. SQLite non toglie un vincolo: ricostruisco la tabella.
    try:
        sql = db.session.execute(sqlalchemy.text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='speditori_siero'"
        )).scalar()
        if sql and "UNIQUE (azienda)" in sql:
            for stmt in (
                "CREATE TABLE speditori_siero_new (id INTEGER NOT NULL, azienda VARCHAR(200) NOT NULL, "
                "indirizzo VARCHAR(300), tipo_siero VARCHAR(100), note TEXT, created_at DATETIME, PRIMARY KEY (id))",
                "INSERT INTO speditori_siero_new (id, azienda, indirizzo, tipo_siero, note, created_at) "
                "SELECT id, azienda, indirizzo, tipo_siero, note, created_at FROM speditori_siero",
                "DROP TABLE speditori_siero",
                "ALTER TABLE speditori_siero_new RENAME TO speditori_siero",
            ):
                db.session.execute(sqlalchemy.text(stmt))
            db.session.commit()
    except sqlalchemy.exc.OperationalError:
        db.session.rollback()

    # Impronte anti-doppione dei movimenti bancari ricalcolate con il codice della banca (2.3.1)
    try:
        from app.services.saldo_banca import migra_impronte
        migra_impronte()
    except Exception as e:
        db.session.rollback()
        app.logger.error(f"Migrazione impronte movimenti bancari non riuscita: {e}")

    # Importo da pagare (netto ritenuta) delle fatture SDI già importate (2.3.2)
    try:
        from app.services.sdi_importer import completa_importi_da_pagare
        completa_importi_da_pagare()
    except Exception as e:
        db.session.rollback()
        app.logger.error(f"Lettura importi da pagare SDI non riuscita: {e}")

    # Backfill: ensure existing users have sections set
    try:
        db.session.execute(sqlalchemy.text("UPDATE users SET sections = '[\"finanza\"]' WHERE sections IS NULL"))
        db.session.commit()
    except sqlalchemy.exc.OperationalError:
        db.session.rollback()

    # Indici per prestazioni query frequenti
    _indexes = [
        ("ix_bt_status", "bank_transactions", "status"),
        ("ix_bt_op_date", "bank_transactions", "operation_date"),
        ("ix_bt_matched_tx", "bank_transactions", "matched_transaction_id"),
        ("ix_tx_source", "transactions", "source"),
        ("ix_tx_date", "transactions", "date"),
        ("ix_tx_payment_status", "transactions", "payment_status"),
        ("ix_tx_invoice_id", "transactions", "invoice_id"),
        ("ix_sdi_date", "sdi_invoices", "invoice_date"),
    ]
    for ix_name, table, col in _indexes:
        try:
            db.session.execute(sqlalchemy.text(
                f"CREATE INDEX IF NOT EXISTS {ix_name} ON {table}({col})"
            ))
            db.session.commit()
        except sqlalchemy.exc.OperationalError:
            db.session.rollback()

    from app.models import User, RevenueStream, Category
    import bcrypt

    # Create admin if no users exist
    try:
        user_count = User.query.count()
    except sqlalchemy.exc.OperationalError:
        return  # DB not ready yet, another worker will handle it

    if user_count == 0:
        pw = app.config["ADMIN_PASSWORD"]
        admin = User(
            username=app.config["ADMIN_USERNAME"],
            password_hash=bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode(),
            display_name=app.config["ADMIN_DISPLAY_NAME"],
            role="admin",
            active=True,
        )
        db.session.add(admin)

    # Seed revenue streams
    if RevenueStream.query.count() == 0:
        streams = [
            ("Vendita diretta", "Vendita al pubblico in azienda", "#297a38"),
            ("Attivita didattiche", "Visite scolastiche e laboratori", "#243673"),
            ("B2B", "Vendita a imprese e ristoranti", "#c6a96f"),
            ("Agriturismo", "Ristorazione aziendale ad eventi", "#fcc900"),
            ("Allevamento suini", "Attivita di ingrasso suini", "#009d5a"),
        ]
        for name, desc, color in streams:
            db.session.add(RevenueStream(name=name, description=desc, color=color))

    # Seed default categories
    if Category.query.count() == 0:
        cats = [
            ("Vendita prodotti", "entrata", "#297a38"),
            ("Servizi", "entrata", "#243673"),
            ("Fattoria Didattica", "entrata", "#243673"),
            ("Ristorazione", "entrata", "#c6a96f"),
            ("Vendita animali", "entrata", "#009d5a"),
            ("Mangimi e foraggi", "uscita", "#e74c3c"),
            ("Materie prime", "uscita", "#e67e22"),
            ("Utenze", "uscita", "#f39c12"),
            ("Manutenzione", "uscita", "#9b59b6"),
            ("Personale", "uscita", "#3498db"),
            ("Carburante", "uscita", "#1abc9c"),
            ("Assicurazioni", "uscita", "#34495e"),
            ("Consulenze", "uscita", "#95a5a6"),
            ("Attrezzature", "uscita", "#2c3e50"),
            ("Tasse e imposte", "uscita", "#c0392b"),
            ("Trasferimento interno", "entrambi", "#17a2b8"),
            ("Altro", "entrambi", "#7f8c8d"),
        ]
        for name, typ, color in cats:
            db.session.add(Category(name=name, type=typ, color=color))

    # Seed medicinali di default per i trattamenti allevamento
    from app.models import Medicinale
    if Medicinale.query.count() == 0:
        for nome in ("Cloxacillina (Cloxalene)", "Findol", "Micospectone"):
            db.session.add(Medicinale(nome=nome, tipo="iniettabile", giorni_somministrazione=1, giorni_sospensione=0))

    # Seed curva di accrescimento (età giorni → peso kg) con i dati reali
    # Ca Bianca, già usati nella v1 dell'allevamento (32 punti, 0-217 giorni).
    from app.models import CurvaAccrescimento
    if CurvaAccrescimento.query.count() == 0:
        CURVA_REALE = [
            (0, 20.0), (7, 30.0), (14, 34.0), (21, 38.2), (28, 42.8), (35, 47.5),
            (42, 52.3), (49, 57.2), (56, 62.2), (63, 67.3), (70, 72.5), (77, 77.7),
            (84, 83.0), (91, 88.4), (98, 93.8), (105, 99.3), (112, 104.8), (119, 110.3),
            (126, 115.8), (133, 121.2), (140, 126.5), (147, 131.7), (154, 136.8),
            (161, 141.8), (168, 146.8), (175, 151.6), (182, 156.2), (189, 160.6),
            (196, 164.9), (203, 169.1), (210, 173.0), (217, 174.0),
        ]
        for eta, peso in CURVA_REALE:
            db.session.add(CurvaAccrescimento(eta_giorni=eta, peso_kg=peso))

    # Seed default backup settings
    from app.models import Setting
    defaults = {
        "backup_email_to": "support@cabianca.eu",
        "backup_hour": "2",
        "backup_minute": "0",
        "backup_frequency_days": "1",
    }
    for key, value in defaults.items():
        if not Setting.query.get(key):
            db.session.add(Setting(key=key, value=value))

    # Versione dello schema: servizi e impianto aspettano questo valore prima di partire
    from app.version import VERSIONE
    s = db.session.get(Setting, "schema_nucleo")
    if s:
        s.value = VERSIONE
    else:
        db.session.add(Setting(key="schema_nucleo", value=VERSIONE))
    db.session.commit()


def _init_scheduler(app):
    try:
        from apscheduler.schedulers.background import BackgroundScheduler

        scheduler = BackgroundScheduler()

        # Legge ora backup da impostazioni DB
        with app.app_context():
            from app.models import Setting
            hour_s = Setting.query.get("backup_hour")
            minute_s = Setting.query.get("backup_minute")
            backup_hour = int(hour_s.value) if hour_s else 2
            backup_minute = int(minute_s.value) if minute_s else 0

        def run_backup():
            with app.app_context():
                from app.services.backup import run_backup
                run_backup()

        def avvisi_allevamento():
            with app.app_context():
                try:
                    from app.services.allevamento_avvisi import controlla
                    controlla()
                except Exception as e:
                    app.logger.error(f"Errore avvisi allevamento: {e}")

        def check_deadlines():
            with app.app_context():
                from app.services.telegram_bot import check_and_notify_deadlines
                check_and_notify_deadlines()

        def fetch_emails():
            with app.app_context():
                from app.services.email_fetcher import fetch_sdi_emails
                fetch_sdi_emails(app)

        def fetch_fatture_emesse():
            with app.app_context():
                try:
                    from app.services.fatture_emesse import controlla_email
                    controlla_email(app)
                except Exception as e:
                    app.logger.error(f"Errore fatture emesse: {e}")

        def spese_amazon():
            with app.app_context():
                try:
                    from app.services.spese_carta import giro
                    giro(app)
                except Exception as e:
                    app.logger.error(f"Errore spese Amazon: {e}")

        def sync_cassa():
            with app.app_context():
                try:
                    from app.services.cloud_office import sync_cash_register
                    count = sync_cash_register()
                    app.logger.info(f"Sync cassa automatica: {count} giorni aggiornati")
                    from app.services.cloud_office import completa_pagamenti_storici
                    completa_pagamenti_storici()       # una volta sola: pagamenti dei giorni già importati
                except Exception as e:
                    app.logger.error(f"Errore sync cassa automatica: {e}")

        def generate_recurring():
            with app.app_context():
                try:
                    from app.services.recurring_generator import generate_all
                    count = generate_all()
                    if count:
                        app.logger.info(f"Spese ricorrenti: {count} transazioni generate")
                except Exception as e:
                    app.logger.error(f"Errore generazione ricorrenti: {e}")

        def fatture_siero():
            with app.app_context():
                try:
                    from app.services.siero_fatture import controlla_nuove
                    lette = controlla_nuove()
                    if lette:
                        app.logger.info(f"Fatture di siero lette: {len(lette)}")
                except Exception as e:
                    db.session.rollback()
                    app.logger.error(f"Errore fatture di siero: {e}")

        def stato_server():
            with app.app_context():
                try:
                    from app.services.stato_server import controllo_giornaliero
                    controllo_giornaliero(app)
                except Exception as e:
                    app.logger.error(f"Errore controllo stato del server: {e}")

        scheduler.add_job(generate_recurring, "cron", hour=3, minute=0)
        # disco quasi pieno o memoria finita: avviso sul canale sistema (dettaglio in Impostazioni › Server)
        scheduler.add_job(stato_server, "cron", hour=8, minute=50)
        # ogni mattina, dopo lo scarico delle fatture delle 8:30: righe delle fatture di siero e confronto con le consegne
        scheduler.add_job(fatture_siero, "cron", hour=8, minute=45)
        scheduler.add_job(run_backup, "cron", hour=backup_hour, minute=backup_minute, id="backup")

        # Dalla 3.4.0 lo scheduler vive nel container "servizi", mentre l'orario del backup si cambia
        # dal sito (Impostazioni › Backup, altro processo): ogni 5 minuti si rilegge dal DB e, se è
        # cambiato, si sposta il job.
        orario_backup = {"v": (backup_hour, backup_minute)}

        def aggiorna_orario_backup():
            with app.app_context():
                try:
                    from app.models import Setting
                    h, m = Setting.query.get("backup_hour"), Setting.query.get("backup_minute")
                    nuovo = (int(h.value) if h else 2, int(m.value) if m else 0)
                    db.session.remove()
                    if nuovo != orario_backup["v"]:
                        scheduler.reschedule_job("backup", trigger="cron", hour=nuovo[0], minute=nuovo[1])
                        orario_backup["v"] = nuovo
                        app.logger.info(f"Orario del backup aggiornato: {nuovo[0]:02d}:{nuovo[1]:02d}")
                except Exception as e:
                    app.logger.warning(f"Orario del backup non riletto: {e}")

        scheduler.add_job(aggiorna_orario_backup, "interval", minutes=5)
        if app.config.get("CLOUD_OFFICE_USER") and app.config.get("CLOUD_OFFICE_PASSWORD"):
            scheduler.add_job(sync_cassa, "cron", hour=4, minute=0)
        scheduler.add_job(check_deadlines, "cron", hour=8, minute=0)
        scheduler.add_job(avvisi_allevamento, "interval", minutes=1)   # invia una volta al giorno, all'orario impostato
        if app.config.get("IMAP_HOST") and app.config.get("IMAP_USER"):
            scheduler.add_job(fetch_emails, "cron", hour="8,14,20", minute=30)
            scheduler.add_job(spese_amazon, "cron", hour="7-22", minute="10,40")
            if app.config.get("FATTURE_EMESSE_MITTENTE"):
                scheduler.add_job(fetch_fatture_emesse, "cron", hour="8,14,20", minute=35)
        scheduler.start()
        app.scheduler = scheduler

        # Avvia bot Telegram allevamento (thread daemon)
        try:
            from app.services.allevamento_bot import start_bot
            start_bot(app)
        except Exception as bot_err:
            app.logger.warning(f"Bot allevamento non avviato: {bot_err}")

    except Exception:
        pass  # Scheduler is optional, don't crash the app

"""Registro di EM2000 (exe/log_versioni.txt): a ogni avvio del programma una riga per processo."""
from datetime import datetime


def leggi_avvii(testo, dal):
    """Istanti di avvio del processo «auto» di EM2000 nel testo di log_versioni.txt, dal giorno `dal`."""
    out = []
    for riga in testo.splitlines():
        campi = dict(c.split("=", 1) for c in riga.split(",") if "=" in c)
        if not campi.get("Proc", "").endswith("/exe/auto") or "Data" not in campi:
            continue
        try:        # «12-12-26-Sat_18.02.55»: il giorno della settimana si salta (dipende dalla lingua)
            giorno, ora = campi["Data"].split("_", 1)
            istante = datetime.strptime(f"{giorno[:8]} {ora}", "%d-%m-%y %H.%M.%S")
        except ValueError:
            continue
        if istante.date() >= dal:
            out.append(istante)
    return out

"""
Avvii di EM2000 dal registro delle versioni (app/services/impianto/em2000/registro.py, 3.7.7): negli intervalli con
un riavvio il recupero dai consumi per box non si fa.

    python3 -m unittest discover -s tests -v
"""
import importlib.util
import os
import unittest
from datetime import date, datetime

_percorso = os.path.join(os.path.dirname(__file__), "..", "app", "services", "impianto", "em2000", "registro.py")
_spec = importlib.util.spec_from_file_location("registro_prova", _percorso)
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)

REGISTRO = """Data=11-11-26-Wed_14.03.56,Proc=vasca,BuildInfo=28-10-2019_15.37.52,Versione=010.132.481_STD,
Data=12-12-26-Sat_10.13.37,Proc=/root/.wine/drive_d/em2000/exe/auto,BuildInfo=28-10-2019_15.37.52,Versione=010.132.481_STD,
Data=12-12-26-Sat_10.13.38,Proc=udpcln,BuildInfo=28-10-2019_15.37.52,Versione=010.132.481_STD,
riga tagliata a metà,Proc=/root
Data=12-12-26-Sab_18.02.55,Proc=/root/.wine/drive_d/em2000/exe/auto,BuildInfo=28-10-2019_15.37.52,Versione=010.132.481_STD,
"""


class TestAvvii(unittest.TestCase):
    def test_solo_il_processo_auto_dal_giorno(self):
        self.assertEqual(R.leggi_avvii(REGISTRO, date(2026, 12, 1)),
                         [datetime(2026, 12, 12, 10, 13, 37), datetime(2026, 12, 12, 18, 2, 55)])

    def test_prima_del_giorno_niente(self):
        self.assertEqual(R.leggi_avvii(REGISTRO, date(2026, 12, 13)), [])


if __name__ == "__main__":
    unittest.main()

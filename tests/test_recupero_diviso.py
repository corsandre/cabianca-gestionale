"""
Divisione del consumo tra più pasti mancanti della stessa linea (app/services/impianto/recupero.py, 3.7.6).

    python3 -m unittest discover -s tests -v

Il modulo importa `db` da `app`: per provarlo senza Flask si mette al suo posto un modulo vuoto.
"""
import importlib.util
import os
import sys
import types
import unittest
from datetime import date

_finto = types.ModuleType("app")
_finto.db = None
sys.modules.setdefault("app", _finto)
_percorso = os.path.join(os.path.dirname(__file__), "..", "app", "services", "impianto", "recupero.py")
_spec = importlib.util.spec_from_file_location("recupero_prova", _percorso)
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)


def riga(d, pasto, farina, acqua, stimato, siero=0.0):
    return types.SimpleNamespace(data=d, pasto=pasto, mangime_qli=farina, siero_qli=siero, acqua_qli=acqua,
                                 stimato=stimato)


G = date(2026, 12, 12)


class TestDividi(unittest.TestCase):
    def test_stime_uguali_dividono_a_meta_e_la_somma_torna(self):
        # 12/12 linea 1: pasti 2 e 3 non letti, stime uguali
        righe = {(G, 2, 1): riga(G, 2, 4.0, 12.0, True), (G, 3, 1): riga(G, 3, 4.0, 12.0, True)}
        resto = {"farina": 8.01, "siero": 0.0, "acqua": 24.0}
        parti = R._dividi(resto, [(G, 2), (G, 3)], 1, righe, 16.0)
        for comp, q in resto.items():
            self.assertAlmostEqual(sum(p[comp] for p in parti), q, places=2)
        self.assertLessEqual(abs(parti[0]["farina"] - parti[1]["farina"]), 0.011)

    def test_in_proporzione_alle_stime(self):
        righe = {(G, 2, 1): riga(G, 2, 1.0, 3.0, True), (G, 3, 1): riga(G, 3, 2.0, 6.0, True)}
        parti = R._dividi({"farina": 3.0, "siero": 0.0, "acqua": 9.0}, [(G, 2), (G, 3)], 1, righe, None)
        self.assertAlmostEqual(parti[0]["acqua"], 3.0)
        self.assertAlmostEqual(parti[1]["acqua"], 6.0)

    def test_senza_stime_parti_uguali(self):
        parti = R._dividi({"farina": 3.0, "siero": 0.0, "acqua": 9.0}, [(G, 2), (G, 3), (G + date.resolution, 1)],
                          1, {}, None)
        self.assertEqual([p["farina"] for p in parti], [1.0, 1.0, 1.0])

    def test_riferimento_pasto_letto_piu_vicino_non_a_zero(self):
        righe = {(G, 1, 3): riga(G, 1, 3.0, 9.0, False), (G, 2, 3): riga(G, 2, 3.0, 9.0, True),
                 (G, 3, 1): riga(G, 3, 4.0, 12.0, False), (date(2026, 12, 11), 3, 3): riga(date(2026, 12, 11), 3, 0, 0, False)}
        self.assertAlmostEqual(R._riferimento(righe, 3, G, 2), 12.0)
        self.assertIsNone(R._riferimento(righe, 2, G, 2))


if __name__ == "__main__":
    unittest.main()

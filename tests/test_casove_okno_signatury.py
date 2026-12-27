# Signatúry časového okna: minuty_po aj alias po_min, Dispečer bez TypeError.
from __future__ import annotations

import inspect
import unittest
from datetime import date, datetime, time
from pathlib import Path

from pravidla import casove_okno_sluzby_a_cesty, odchod_a_koniec


class TestCasoveOknoSignatury(unittest.TestCase):
    def test_odchod_a_koniec_prijme_minuty_po(self) -> None:
        odchod, zaciatok, koniec = odchod_a_koniec(
            date(2026, 12, 28),
            time(9, 0),
            6,
            90,
            minuty_po=15,
        )
        self.assertEqual(odchod, datetime(2026, 12, 28, 7, 30))
        self.assertEqual(zaciatok, datetime(2026, 12, 28, 9, 0))
        self.assertEqual(koniec, datetime(2026, 12, 28, 15, 15))

    def test_odchod_a_koniec_prijme_alias_po_min(self) -> None:
        _, _, koniec = odchod_a_koniec(
            date(2026, 12, 28),
            time(9, 0),
            6,
            90,
            po_min=15,
        )
        self.assertEqual(koniec, datetime(2026, 12, 28, 15, 15))

    def test_casove_okno_nepadne_na_alias_po_min(self) -> None:
        okno = casove_okno_sluzby_a_cesty(
            date(2026, 12, 28),
            time(9, 0),
            6,
            km_efektivne=160,
            hodiny_cesty_zadane=0,
            rezerva_minuty=15,
        )
        self.assertIsInstance(okno["sluzba_od"], time)
        self.assertIsInstance(okno["sluzba_do"], time)
        self.assertIsInstance(okno["cesta_od"], time)
        self.assertIsInstance(okno["cesta_do"], time)
        self.assertEqual(okno["sluzba_od"], time(9, 0))
        self.assertEqual(okno["sluzba_do"], time(15, 0))
        self.assertGreater(okno["hodiny_cesty"], 0.0)

    def test_vyjazd_fallback_signatura_a_db_path(self) -> None:
        zdroj = Path(__file__).resolve().parents[1] / "moduly" / "vyjazd_modul.py"
        text = zdroj.read_text(encoding="utf-8")
        self.assertIn("from databaze import DB_PATH, get_connection, init_all_tables", text)
        self.assertIn("rezerva_minuty: Any = 15", text)
        self.assertIn('"sluzba_od": s_od.time()', text)
        self.assertNotIn('db_path: str = "asistent.db"', text)

        from pravidla import casove_okno_sluzby_a_cesty as okno_fn

        podpis = inspect.signature(okno_fn)
        self.assertIn("rezerva_minuty", podpis.parameters)


if __name__ == "__main__":
    unittest.main()

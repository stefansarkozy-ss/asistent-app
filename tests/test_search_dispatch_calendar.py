# Vyhľadávanie, dispatch policy a calendar guard. Temp DB, bez zápisu do GCal.
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

from moduly.calendar_guard_modul import kolizny_precheck, priprav_zapis, vypocitaj_etag
from moduly.dispatch_policy_modul import travel_buffer_minut, vyhodnot_dispatch
from moduly.search_index_modul import bez_diakritiky, hladaj_dopyty


class SearchDispatchCalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE dopyty (
                    id INTEGER PRIMARY KEY,
                    miesto TEXT,
                    org TEXT,
                    sluzby TEXT,
                    datum_akcie TEXT,
                    stav TEXT,
                    poznamka TEXT,
                    text TEXT,
                    predmet TEXT,
                    email TEXT,
                    telefon TEXT,
                    meno TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO dopyty (id, miesto, sluzby, datum_akcie, stav, poznamka) VALUES (1, 'Piešťany', 'Supervízia', '2026-12-28', 'NOVÝ', 'škola')"
            )
            conn.execute(
                "INSERT INTO dopyty (id, miesto, sluzby, datum_akcie, stav, poznamka) VALUES (2, 'Trnava', 'Konzultácia', '2026-12-24', 'NOVÝ', 'centrum')"
            )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self) -> None:
        for cesta in (self.db_path, self.db_path + ".search.db"):
            try:
                os.remove(cesta)
            except OSError:
                pass

    def test_hladanie_bez_diakritiky(self) -> None:
        self.assertEqual(bez_diakritiky("Piešťany"), "piestany")
        vysledok = hladaj_dopyty("piestany", db_path=self.db_path)
        ids = [int(r["id"]) for r in vysledok.get("vysledky") or []]
        self.assertIn(1, ids)
        self.assertNotIn(2, ids)
        self.assertTrue(vysledok.get("fts") or vysledok.get("fallback"))

    def test_kolizia_travel_buffer_a_etag(self) -> None:
        navrh = {"datum": "2026-12-24", "cas": "10:00", "koniec": "12:00", "miesto": "Trnava", "km": 90}
        existujuce = [{"id": 7, "datum": "2026-12-24", "od": "12:10", "do": "13:00", "miesto": "Nitra", "verzia": 1}]
        precheck = kolizny_precheck(navrh, existujuce, buffer_minut=30)
        self.assertTrue(precheck.get("ma_koliziu"))
        etag = vypocitaj_etag(existujuce[0])
        zmena = dict(existujuce[0])
        zmena["verzia"] = 2
        zapis = priprav_zapis(
            navrh,
            existujuce,
            ocakavany_etag=etag,
            aktualny_zaznam=zmena,
            dry_run=True,
        )
        self.assertFalse(zapis.get("zapis_povoleny"))
        self.assertTrue(zapis.get("dry_run"))
        self.assertFalse(zapis.get("etag", {}).get("ok"))

    def test_dispatch_dry_run_default(self) -> None:
        self.assertGreaterEqual(travel_buffer_minut(90), 30)
        vysledok = vyhodnot_dispatch(
            {"datum": "2026-12-24", "cas": "09:00", "koniec": "11:00", "miesto": "Trnava", "km": 90},
            [],
        )
        self.assertTrue(vysledok.get("dry_run"))
        self.assertFalse(vysledok.get("zapis_povoleny"))


if __name__ == "__main__":
    unittest.main()

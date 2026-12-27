# Schéma dopyty: chýbajúci stĺpec sa bezpečne doplní, existujúce riadky ostanú.
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import databaze


class TestVlozDopytSchema(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            CREATE TABLE dopyty (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                datum_vytvorenia TEXT,
                sluzby TEXT,
                hodiny REAL,
                miesto TEXT,
                krajina TEXT,
                datum_akcie TEXT,
                cas TEXT,
                km INTEGER,
                stav TEXT,
                poznamka TEXT,
                mena TEXT,
                celkova_suma REAL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO dopyty (
                datum_vytvorenia, sluzby, hodiny, miesto, krajina,
                datum_akcie, cas, km, stav, poznamka, mena, celkova_suma
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "2026-12-01 10:00",
                "Individuálna supervízia (SI)",
                6.0,
                "Trnava",
                "SR",
                "2026-12-02",
                "09:00",
                80,
                "SCHVÁLENÉ",
                "pôvodný záznam",
                "EUR",
                330.0,
            ),
        )
        conn.commit()
        conn.close()
        self._db_patch = patch("databaze.DB_PATH", self.db_path)
        self._db_patch.start()

    def tearDown(self) -> None:
        self._db_patch.stop()
        try:
            os.remove(self.db_path)
        except OSError:
            pass

    def _riadok(self, dopyt_id: int) -> sqlite3.Row:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            riadok = conn.execute("SELECT * FROM dopyty WHERE id = ?", (dopyt_id,)).fetchone()
            self.assertIsNotNone(riadok)
            return riadok
        finally:
            conn.close()

    def test_stara_schema_doplni_stlpce_a_vlozi_dopyt(self) -> None:
        nove_id = databaze.vloz_dopyt(
            {
                "datum_vytvorenia": "2026-12-27 23:00",
                "sluzby": "Individuálna supervízia (SI)",
                "hodiny": 6.0,
                "miesto": "Piešťany",
                "org": "Centrum Piešťany",
                "email": "",
                "telefon": "",
                "krajina": "SR",
                "datum_akcie": "2026-12-28",
                "cas": "09:00",
                "stav": "SCHVÁLENÉ",
                "mena": "EUR",
                "celkova_suma": 330.0,
                "km": 160.0,
                "poznamka": "nový zápis",
                "neznamy_kluc": "ignoruj",
            }
        )
        self.assertGreater(nove_id, 0)
        conn = sqlite3.connect(self.db_path)
        try:
            stlpce = {riadok[1] for riadok in conn.execute("PRAGMA table_info(dopyty)")}
        finally:
            conn.close()
        self.assertIn("org", stlpce)
        self.assertIn("email", stlpce)
        self.assertIn("telefon", stlpce)
        stary = self._riadok(1)
        self.assertEqual(stary["miesto"], "Trnava")
        self.assertEqual(stary["poznamka"], "pôvodný záznam")
        self.assertEqual(float(stary["celkova_suma"]), 330.0)
        novy = self._riadok(nove_id)
        self.assertEqual(novy["miesto"], "Piešťany")
        self.assertEqual(novy["org"], "Centrum Piešťany")
        self.assertEqual(float(novy["km"]), 160.0)

    def test_operational_error_hlaska_obsahuje_stlpce(self) -> None:
        sprava = databaze._sprava_operational_error_dopyty(
            sqlite3.OperationalError("no such column: org"),
            ["miesto", "org", "email"],
            {"miesto"},
        )
        self.assertIn("no such column: org", sprava)
        self.assertIn("org", sprava)
        self.assertIn("email", sprava)
        self.assertIn("Chýbajúce v schéme", sprava)


if __name__ == "__main__":
    unittest.main()

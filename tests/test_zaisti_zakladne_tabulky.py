# Idempotentná inicializácia chýbajúcich tabuliek bez zmeny existujúcich riadkov.
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import databaze


class TestZaistiZakladneTabulky(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._db_patch = patch("databaze.DB_PATH", self.db_path)
        self._db_patch.start()

    def tearDown(self) -> None:
        self._db_patch.stop()
        try:
            os.remove(self.db_path)
        except OSError:
            pass

    def _spoj(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_prazdna_db_vytvori_tabulky(self) -> None:
        databaze.zaisti_zakladne_tabulky()
        conn = self._spoj()
        try:
            tabulky = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertIn("dopyty", tabulky)
            self.assertIn("vnutorne_faktury", tabulky)
            self.assertIn("partneri", tabulky)
            faktura_stlpce = {r[1] for r in conn.execute("PRAGMA table_info(vnutorne_faktury)")}
            self.assertIn("dopyt_id", faktura_stlpce)
            self.assertIn("json_payload", faktura_stlpce)
        finally:
            conn.close()

    def test_existujuce_riadky_ostanu(self) -> None:
        conn = self._spoj()
        try:
            conn.execute(
                """
                CREATE TABLE dopyty (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sluzby TEXT,
                    stav TEXT,
                    poznamka TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO dopyty (sluzby, stav, poznamka) VALUES (?, ?, ?)",
                ("Supervízia", "SCHVÁLENÉ", "pôvodný záznam"),
            )
            conn.execute(
                """
                CREATE TABLE vnutorne_faktury (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    odberatel TEXT,
                    suma_celkom REAL
                )
                """
            )
            conn.execute(
                "INSERT INTO vnutorne_faktury (odberatel, suma_celkom) VALUES (?, ?)",
                ("Trnava", 120.0),
            )
            conn.execute(
                """
                CREATE TABLE partneri (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nazov TEXT
                )
                """
            )
            conn.execute("INSERT INTO partneri (nazov) VALUES (?)", ("Pôvodný partner",))
            conn.commit()
        finally:
            conn.close()

        databaze.zaisti_zakladne_tabulky()
        databaze.zaisti_zakladne_tabulky()

        conn = self._spoj()
        try:
            dopyt = conn.execute("SELECT sluzby, stav, poznamka FROM dopyty").fetchone()
            self.assertEqual(dopyt["poznamka"], "pôvodný záznam")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dopyty").fetchone()[0], 1)
            faktura = conn.execute(
                "SELECT odberatel, suma_celkom FROM vnutorne_faktury"
            ).fetchone()
            self.assertEqual(faktura["odberatel"], "Trnava")
            self.assertEqual(float(faktura["suma_celkom"]), 120.0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM vnutorne_faktury").fetchone()[0], 1)
            partner = conn.execute("SELECT nazov FROM partneri").fetchone()
            self.assertEqual(partner["nazov"], "Pôvodný partner")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM partneri").fetchone()[0], 1)
            self.assertIn("dopyt_id", {r[1] for r in conn.execute("PRAGMA table_info(vnutorne_faktury)")})
            self.assertIn("krajina", {r[1] for r in conn.execute("PRAGMA table_info(partneri)")})
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()

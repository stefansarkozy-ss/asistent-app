# Outbox a zápis dopytu bez GCal kanála.
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

from moduly.outbox_modul import KANALY, zarad_job


class TestOutboxBezGcal(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)

    def tearDown(self) -> None:
        for cesta in (
            self.db_path,
            self.db_path + ".runtime.db",
            self.db_path + ".audit.jsonl",
        ):
            try:
                os.remove(cesta)
            except OSError:
                pass

    def test_gcal_kanal_nie_je_v_outboxe(self) -> None:
        self.assertNotIn("gcal", KANALY)
        with self.assertRaises(ValueError):
            zarad_job(
                "gcal",
                21,
                {"partner": "Centrum Nitra", "datum": "2027-01-12", "cas": "09:00"},
                db_path=self.db_path,
            )
        conn = sqlite3.connect(self.db_path)
        try:
            tabulky = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            if "outbox_queue" in tabulky:
                pocet = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM outbox_queue WHERE channel = 'gcal'"
                    ).fetchone()[0]
                )
                self.assertEqual(pocet, 0)
        finally:
            conn.close()

    def test_email_kanal_ostava(self) -> None:
        job = zarad_job(
            "email",
            "inq-1",
            {"to": "centrum@example.com", "subject": "Navrh", "text": "Koncept"},
            db_path=self.db_path,
        )
        self.assertEqual(job.get("channel"), "email")
        self.assertTrue(job.get("id"))

    def test_app_nema_sync_ani_gcal_frontu(self) -> None:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "app.py"), encoding="utf-8") as subor:
            zdroj = subor.read()
        self.assertNotIn("Sync do GCal", zdroj)
        self.assertNotIn("chk_sync_gcal", zdroj)
        self.assertNotIn("zarad_gcal_ak_sync_zapnuty", zdroj)
        self.assertNotIn("zarad_a_skus_gcal", zdroj)
        self.assertNotIn("GCal čaká vo fronte", zdroj)
        zapis_idx = zdroj.find('key="btn_uloz_dopyt_mostik"')
        self.assertGreater(zapis_idx, 0)
        blok = zdroj[zapis_idx:zapis_idx + 14000]
        self.assertIn("vloz_dopyt(", blok)
        self.assertIn("vloz_zaznam_knihy_jazd(", blok)
        self.assertIn("_uloz_koncept_faktury(", blok)
        self.assertIn("zapis_do_kalendara(", blok)
        self.assertNotIn("zarad_a_skus_kanal", blok)


if __name__ == "__main__":
    unittest.main()

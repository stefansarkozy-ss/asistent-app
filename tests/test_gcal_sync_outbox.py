# Pri vypnutom Sync do GCal nevzniká gcal záznam v outboxe.
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

from moduly.outbox_modul import zarad_gcal_ak_sync_zapnuty


class TestGcalSyncOutbox(unittest.TestCase):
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

    def _pocet_gcal(self) -> int:
        conn = sqlite3.connect(self.db_path)
        try:
            tabulky = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            if "outbox_queue" not in tabulky:
                return 0
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM outbox_queue WHERE channel = 'gcal'"
                ).fetchone()[0]
            )
        finally:
            conn.close()

    def test_vypnuty_sync_nevytvori_gcal_outbox(self) -> None:
        vys = zarad_gcal_ak_sync_zapnuty(
            False,
            entity_id=21,
            payload={"partner": "Centrum Nitra", "datum": "2027-01-12", "cas": "09:00"},
            db_path=self.db_path,
        )
        self.assertTrue(vys.get("skipped"))
        self.assertFalse(vys.get("created"))
        self.assertEqual(self._pocet_gcal(), 0)

    def test_zapnuty_sync_zaradi_gcal(self) -> None:
        vys = zarad_gcal_ak_sync_zapnuty(
            True,
            entity_id=22,
            payload={"partner": "Centrum Nitra", "datum": "2027-01-12", "cas": "09:00"},
            dry_run=True,
            db_path=self.db_path,
        )
        self.assertFalse(vys.get("skipped"))
        self.assertEqual(self._pocet_gcal(), 1)

    def test_app_vola_gcal_len_pri_zapnutom_sync(self) -> None:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "app.py"), encoding="utf-8") as subor:
            zdroj = subor.read()
        zapis_idx = zdroj.find('key="btn_uloz_dopyt_mostik"')
        self.assertGreater(zapis_idx, 0)
        blok = zdroj[zapis_idx:zapis_idx + 9000]
        self.assertIn("if sync_do_gcal is True:", blok)
        self.assertIn("zarad_gcal_ak_sync_zapnuty", blok)
        self.assertNotIn("zarad_a_skus_gcal(", blok)


if __name__ == "__main__":
    unittest.main()

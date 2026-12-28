# Kolízie z aktuálnych dát, náhľad bez zápisu a bezpečný reset.
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from evolve import EvolvePamet
from moduly.calendar_guard_modul import kolizny_precheck, priprav_zapis
from moduly.dispatch_policy_modul import nacitaj_lokalne_terminy, travel_buffer_minut, vyhodnot_pre_nahlad
from moduly.reset_dat_modul import nahlad_resetu, vycisti_session_kolizie, vykonaj_reset, zalohuj_pred_resetom


class TestDispatchResetT174(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "test.db")
        self.archiv_dir = os.path.join(self._tmp.name, "Archiv")
        self.zalohy_dir = os.path.join(self._tmp.name, "zalohy")
        os.makedirs(self.archiv_dir, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE dopyty (
                    id INTEGER PRIMARY KEY,
                    datum_akcie TEXT,
                    cas TEXT,
                    hodiny REAL,
                    miesto TEXT,
                    sluzby TEXT,
                    stav TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE vyjazdy (
                    id INTEGER PRIMARY KEY,
                    datum_vyjazdu TEXT,
                    cas_vyjazdu TEXT,
                    cas_koniec TEXT,
                    hodiny_sluzby REAL,
                    lokalita TEXT,
                    partner TEXT,
                    stav TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE kniha_jazd (
                    id INTEGER PRIMARY KEY,
                    dopyt_id INTEGER,
                    datum_jazdy TEXT,
                    ciel TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO dopyty (id, datum_akcie, cas, hodiny, miesto, sluzby, stav) "
                "VALUES (1, '2026-12-28', '09:00', 2, 'Trnava', 'SI', 'NOVÝ')"
            )
            conn.execute(
                "INSERT INTO dopyty (id, datum_akcie, cas, hodiny, miesto, sluzby, stav) "
                "VALUES (2, '2026-12-28', '10:00', 2, 'Nitra', 'SI', 'ZAMIETNUTÉ')"
            )
            conn.execute("INSERT INTO kniha_jazd (id, dopyt_id, datum_jazdy, ciel) VALUES (1, 1, '2026-12-28', 'Trnava')")
            conn.commit()
        finally:
            conn.close()
        with open(os.path.join(self.archiv_dir, "dirigent_rozhodnutia.json"), "w", encoding="utf-8") as subor:
            json.dump([{"typ": "test"}], subor, ensure_ascii=False)
        with open(os.path.join(self.archiv_dir, "vstup_brana_stav.json"), "w", encoding="utf-8") as subor:
            json.dump({"stav": "test"}, subor, ensure_ascii=False)
        with open(self.db_path + ".search.db", "wb") as subor:
            subor.write(b"search")
        with open(self.db_path + ".runtime.db", "wb") as subor:
            subor.write(b"runtime")
        with open(self.db_path + ".outbox_audit.jsonl", "w", encoding="utf-8") as subor:
            subor.write('{"stav":"test"}\n')
        os.makedirs(self.zalohy_dir, exist_ok=True)
        with open(os.path.join(self.zalohy_dir, "stara_zaloha.db"), "wb") as subor:
            subor.write(b"old-backup")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_prazdny_zdroj_nema_koliziu_ani_pri_velkom_bufferi(self) -> None:
        navrh = {"datum": "2027-01-15", "cas": "09:00", "koniec": "12:00", "miesto": "Praha", "km_tam": 280}
        self.assertGreaterEqual(travel_buffer_minut(280), 240)
        precheck = kolizny_precheck(navrh, [], travel_buffer_min=240)
        self.assertFalse(precheck.get("ma_koliziu"))
        vysledok = vyhodnot_pre_nahlad(navrh, existujuce=[], dry_run=True)
        self.assertFalse(vysledok.get("ma_koliziu"))
        self.assertFalse(vysledok.get("kolizia_blokuje"))
        self.assertTrue(vysledok.get("ok"))

    def test_lokalne_terminy_beru_aktualne_hodiny_a_vynechaju_zamietnute(self) -> None:
        terminy = nacitaj_lokalne_terminy("2026-12-28", db_path=self.db_path)
        ids = [int(t["id"]) for t in terminy if t.get("zdroj") == "dopyt"]
        self.assertEqual(ids, [1])
        self.assertEqual(terminy[0]["od"], "09:00")
        self.assertEqual(terminy[0]["do"], "11:00")

    def test_kolizia_nie_je_tvrdy_blok_zapisu(self) -> None:
        navrh = {"datum": "2026-12-24", "cas": "10:00", "koniec": "12:00", "miesto": "Trnava"}
        existujuce = [{"id": 7, "datum": "2026-12-24", "od": "12:10", "do": "13:00", "miesto": "Nitra"}]
        zapis = priprav_zapis(navrh, existujuce, dry_run=True, buffer_minut=30)
        self.assertTrue(zapis.get("precheck", {}).get("ma_koliziu"))
        self.assertFalse(zapis.get("kolizia_blokuje"))
        self.assertFalse(zapis.get("zapis_povoleny"))
        live = priprav_zapis(
            navrh,
            existujuce,
            dry_run=False,
            live_zapis=True,
            schvalene_clovekom=True,
            buffer_minut=30,
        )
        self.assertTrue(live.get("ma_koliziu"))
        self.assertFalse(live.get("kolizia_blokuje"))
        self.assertTrue(live.get("zapis_povoleny"))

    def test_rucny_buffer_ostava_len_upozornenie(self) -> None:
        navrh = {"datum": "2026-12-24", "cas": "10:00", "koniec": "12:00", "miesto": "Trnava", "km_tam": 10}
        existujuce = [{"id": 7, "datum": "2026-12-24", "od": "13:00", "do": "14:00", "miesto": "Nitra"}]
        bez = vyhodnot_pre_nahlad(navrh, existujuce=existujuce, dry_run=True, buffer_minut=30)
        s_bufferom = vyhodnot_pre_nahlad(navrh, existujuce=existujuce, dry_run=True, buffer_minut=240)
        self.assertFalse(bez.get("ma_koliziu"))
        self.assertTrue(s_bufferom.get("ma_koliziu"))
        self.assertFalse(s_bufferom.get("kolizia_blokuje"))
        self.assertEqual(int(s_bufferom.get("buffer_minut") or 0), 240)

    def test_evolve_pamet_nie_je_zdroj_kolizie(self) -> None:
        pamet = EvolvePamet()
        pamet.zapamataj_datum("2026-12-28")
        self.assertFalse(pamet.kolizia_terminu("2026-12-28"))

    def test_nahlad_a_vloz_dopyt_nezapisuju_knihu_automaticky(self) -> None:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "app.py"), encoding="utf-8") as subor:
            app_zdroj = subor.read()
        preview_idx = app_zdroj.find("dispatch_vysledok = vyhodnot_pre_nahlad(")
        zapis_idx = app_zdroj.find('key="btn_uloz_dopyt_mostik"')
        self.assertGreater(preview_idx, 0)
        self.assertGreater(zapis_idx, preview_idx)
        preview_blok = app_zdroj[preview_idx:zapis_idx]
        self.assertNotIn("vloz_zaznam_knihy_jazd(", preview_blok)
        self.assertNotIn("vloz_dopyt(", preview_blok)
        with open(os.path.join(koren, "databaze.py"), encoding="utf-8") as subor:
            db_zdroj = subor.read()
        vloz_idx = db_zdroj.find("def vloz_dopyt(")
        aktual_idx = db_zdroj.find("def aktualizuj_dopyt(")
        nacitaj_idx = db_zdroj.find("def nacitaj_dopyt(")
        self.assertNotIn("synchronizuj_knihu_jazd(", db_zdroj[vloz_idx:aktual_idx])
        self.assertNotIn("synchronizuj_knihu_jazd(", db_zdroj[aktual_idx:nacitaj_idx])
        init_idx = db_zdroj.find("def init_db(")
        vloz_def = db_zdroj.find("def vloz_dopyt(")
        self.assertNotIn("synchronizuj_knihu_jazd(", db_zdroj[init_idx:vloz_def])

    def test_reset_dry_run_nemaže(self) -> None:
        nahlad = nahlad_resetu(self.db_path, archiv_dir=self.archiv_dir)
        self.assertEqual(nahlad["pocty"]["dopyty"], 2)
        vysledok = vykonaj_reset(
            db_path=self.db_path,
            dry_run=True,
            potvrdene=False,
            archiv_dir=self.archiv_dir,
            zalohy_dir=self.zalohy_dir,
        )
        self.assertTrue(vysledok.get("dry_run"))
        conn = sqlite3.connect(self.db_path)
        try:
            pocet = conn.execute("SELECT COUNT(*) FROM dopyty").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(pocet, 2)
        self.assertFalse(os.path.isdir(self.zalohy_dir) and any(
            nazov.startswith("reset_") for nazov in os.listdir(self.zalohy_dir)
        ))

    def test_zaloha_skopiruje_povinny_set_bez_mazania(self) -> None:
        nahlad = nahlad_resetu(self.db_path, archiv_dir=self.archiv_dir, zalohy_dir=self.zalohy_dir)
        plan = nahlad.get("zaloha") or {}
        self.assertIn("asistent.db", plan.get("pripravene") or [])
        self.assertIn("zalohy_db", plan.get("pripravene") or [])
        zaloha = zalohuj_pred_resetom(
            self.db_path,
            archiv_dir=self.archiv_dir,
            zalohy_dir=self.zalohy_dir,
        )
        self.assertTrue(zaloha.get("ok"))
        priecinok = str(zaloha.get("priecinok") or "")
        self.assertTrue(os.path.isfile(os.path.join(priecinok, "test.db")))
        self.assertTrue(os.path.isfile(os.path.join(priecinok, "test.db.search.db")))
        self.assertTrue(os.path.isfile(os.path.join(priecinok, "test.db.runtime.db")))
        self.assertTrue(os.path.isfile(os.path.join(priecinok, "outbox_audit.jsonl")))
        self.assertTrue(os.path.isfile(os.path.join(priecinok, "Archiv_dirigent_rozhodnutia.json")))
        self.assertTrue(os.path.isfile(os.path.join(priecinok, "Archiv_vstup_brana_stav.json")))
        self.assertTrue(os.path.isfile(os.path.join(priecinok, "predchadzajuce_zalohy", "stara_zaloha.db")))
        self.assertFalse(os.path.isdir(os.path.join(priecinok, "predchadzajuce_zalohy", os.path.basename(priecinok))))
        self.assertTrue(os.path.isfile(os.path.join(priecinok, "manifest.json")))
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dopyty").fetchone()[0], 2)
        finally:
            conn.close()

    def test_reset_bez_zalohy_sa_nespusti(self) -> None:
        vysledok = vykonaj_reset(
            db_path=self.db_path,
            dry_run=False,
            potvrdene=True,
            zaloha=False,
            archiv_dir=self.archiv_dir,
            zalohy_dir=self.zalohy_dir,
        )
        self.assertFalse(vysledok.get("ok"))
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dopyty").fetchone()[0], 2)
        finally:
            conn.close()

    def test_reset_apply_maze_az_po_zalohe_a_potvrdeni(self) -> None:
        vysledok = vykonaj_reset(
            db_path=self.db_path,
            dry_run=False,
            potvrdene=True,
            zaloha=True,
            archiv_dir=self.archiv_dir,
            zalohy_dir=self.zalohy_dir,
        )
        self.assertTrue(vysledok.get("ok"))
        self.assertFalse(vysledok.get("dry_run"))
        self.assertTrue(os.path.isdir(str((vysledok.get("zaloha") or {}).get("priecinok") or "")))
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dopyty").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM kniha_jazd").fetchone()[0], 0)
        finally:
            conn.close()
        with open(os.path.join(self.archiv_dir, "dirigent_rozhodnutia.json"), encoding="utf-8") as subor:
            self.assertEqual(json.load(subor), [])

    def test_session_cache_kluce_sa_vycistia(self) -> None:
        session = {
            "calendar_etag": "stary",
            "calendar_payload_hash": "stary",
            "dispatch_policy_vysledok": {"ma_koliziu": True},
            "ine": 1,
        }
        odstranene = vycisti_session_kolizie(session)
        self.assertIn("calendar_etag", odstranene)
        self.assertNotIn("calendar_etag", session)
        self.assertEqual(session.get("ine"), 1)

    def test_smtp_nacitanie_ostava(self) -> None:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "moduly", "connectors_modul.py"), encoding="utf-8") as subor:
            zdroj = subor.read()
        self.assertIn("def _env(", zdroj)
        self.assertIn("SMTP_PASS_KLUCE", zdroj)
        self.assertIn("st.secrets", zdroj)

    def test_vloz_dopyt_na_temp_db_nevytvori_knihu(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("DELETE FROM dopyty")
            conn.execute("DELETE FROM kniha_jazd")
            conn.commit()
        finally:
            conn.close()
        with patch("databaze.DB_PATH", self.db_path):
            from databaze import vloz_dopyt

            nove_id = vloz_dopyt(
                {
                    "sluzby": "SI",
                    "hodiny": 2,
                    "miesto": "Trnava",
                    "datum_akcie": "2027-02-01",
                    "cas": "09:00",
                    "km": 90,
                    "stav": "NOVÝ",
                }
            )
        self.assertGreater(int(nove_id or 0), 0)
        conn = sqlite3.connect(self.db_path)
        try:
            pocet = conn.execute("SELECT COUNT(*) FROM kniha_jazd").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(pocet, 0)


if __name__ == "__main__":
    unittest.main()

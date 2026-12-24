# UI/guard tok: vyhľadávanie, dispatch viazaný na payload_hash, calendar guard.
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

from moduly.calendar_guard_modul import over_pred_zapisom, vypocitaj_etag, vypocitaj_payload_hash_zapisu
from moduly.dispatch_policy_modul import vyhodnot_pre_nahlad, vysvetlenie_dispatch
from moduly.preview_hub_modul import build_inquiry_payload, payload_hash
from moduly.search_index_modul import nacitaj_pre_ui, stav_indexu


class UiGuardFlowTests(unittest.TestCase):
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
                    cas TEXT,
                    stav TEXT,
                    poznamka TEXT,
                    text TEXT,
                    predmet TEXT,
                    email TEXT,
                    telefon TEXT,
                    meno TEXT,
                    km REAL
                )
                """
            )
            conn.execute(
                "INSERT INTO dopyty (id, miesto, sluzby, datum_akcie, cas, stav, poznamka) VALUES (1, 'Piešťany', 'Supervízia', '2026-12-28', '09:00', 'NOVÝ', 'škola')"
            )
            conn.execute(
                "INSERT INTO dopyty (id, miesto, sluzby, datum_akcie, cas, stav, poznamka) VALUES (2, 'Trnava', 'Konzultácia', '2026-12-24', '10:00', 'NOVÝ', 'centrum')"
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

    def test_nacitanie_zaznamu_cez_search_index(self) -> None:
        vysledok = nacitaj_pre_ui("piestany", db_path=self.db_path, limit=20)
        ids = [int(r["id"]) for r in vysledok.get("vysledky") or []]
        self.assertIn(1, ids)
        self.assertNotIn(2, ids)
        self.assertTrue(vysledok.get("fts") or vysledok.get("fallback"))
        self.assertIn("Index:", str(vysledok.get("popis") or ""))
        stav = stav_indexu(self.db_path)
        self.assertGreaterEqual(int(stav.get("pocet") or 0), 2)
        prazdne = nacitaj_pre_ui("", db_path=self.db_path, limit=20)
        self.assertEqual(len(prazdne.get("vysledky") or []), 2)

    def test_dispatch_viazany_na_payload_hash(self) -> None:
        payload = build_inquiry_payload(
            {
                "klient": "Trnava",
                "datum": "2026-12-24",
                "cas_od": "10:00",
                "cas_do": "12:00",
                "trasa": "Bratislava → Trnava",
            }
        )
        aktualny = payload_hash(payload)
        navrh = {
            "datum": "2026-12-24",
            "cas": "10:00",
            "koniec": "12:00",
            "miesto": "Trnava",
            "km": 90,
            "payload_hash": aktualny,
        }
        ok = vyhodnot_pre_nahlad(
            navrh,
            payload_hash=aktualny,
            ocakavany_hash=aktualny,
            existujuce=[],
            dry_run=True,
        )
        self.assertTrue(ok.get("hash_zhoda"))
        self.assertTrue(ok.get("dry_run"))
        self.assertFalse(ok.get("zapis_povoleny"))
        self.assertIn(aktualny[:12], vysvetlenie_dispatch(ok))
        zmena = build_inquiry_payload(
            {
                "klient": "Nitra",
                "datum": "2026-12-24",
                "cas_od": "10:00",
                "cas_do": "12:00",
                "trasa": "Bratislava → Nitra",
            }
        )
        stale = vyhodnot_pre_nahlad(
            navrh,
            payload_hash=aktualny,
            ocakavany_hash=payload_hash(zmena),
            existujuce=[],
            dry_run=True,
        )
        self.assertFalse(stale.get("hash_zhoda"))
        self.assertIn("payload_hash", vysvetlenie_dispatch(stale))

    def test_calendar_guard_vyzaduje_etag_a_payload_hash(self) -> None:
        navrh = {
            "datum": "2026-12-24",
            "cas": "09:00",
            "cas_od": "09:00",
            "koniec": "11:00",
            "miesto": "Trnava",
            "klient": "Trnava",
            "partner": "Trnava",
            "verzia": "1",
        }
        aktualny_hash = vypocitaj_payload_hash_zapisu(navrh)
        etag = vypocitaj_etag(navrh)
        dry = over_pred_zapisom(navrh, [], dry_run=True)
        self.assertTrue(dry.get("dry_run"))
        self.assertFalse(dry.get("zapis_povoleny"))
        bez_hash = over_pred_zapisom(
            navrh,
            [],
            ocakavany_etag=etag,
            aktualny_zaznam=navrh,
            gcal_write_enabled=True,
            dry_run=False,
            schvalene_clovekom=True,
        )
        self.assertFalse(bez_hash.get("zapis_povoleny"))
        zly_etag = over_pred_zapisom(
            navrh,
            [],
            ocakavany_etag="iny-etag",
            aktualny_zaznam=navrh,
            ocakavany_hash=aktualny_hash,
            aktualny_hash=aktualny_hash,
            gcal_write_enabled=True,
            dry_run=False,
            schvalene_clovekom=True,
        )
        self.assertFalse(zly_etag.get("zapis_povoleny"))
        zly_hash = over_pred_zapisom(
            navrh,
            [],
            ocakavany_etag=etag,
            aktualny_zaznam=navrh,
            ocakavany_hash="iny-hash",
            aktualny_hash=aktualny_hash,
            gcal_write_enabled=True,
            dry_run=False,
            schvalene_clovekom=True,
        )
        self.assertFalse(zly_hash.get("zapis_povoleny"))
        zhoda = over_pred_zapisom(
            navrh,
            [],
            ocakavany_etag=etag,
            aktualny_zaznam=navrh,
            ocakavany_hash=aktualny_hash,
            aktualny_hash=aktualny_hash,
            gcal_write_enabled=True,
            dry_run=False,
            schvalene_clovekom=True,
        )
        self.assertTrue(zhoda.get("zapis_povoleny"))

    def test_gcal_zapis_bez_guard_zhody_ostane_blokovany(self) -> None:
        from moduly.gcal_sync_modul import odosli_udalost_s_kontrolou

        vysledok = odosli_udalost_s_kontrolou(
            organizacia="Trnava",
            miesto="Trnava",
            datum_str="2026-12-24",
            zaciatok_str="09:00",
            koniec_str="11:00",
            gcal_write_enabled=True,
            dry_run=False,
            schvalene_clovekom=True,
        )
        self.assertFalse(vysledok.get("zapisane_do_kalendara"))
        self.assertTrue(vysledok.get("blocked"))
        dry = odosli_udalost_s_kontrolou(
            organizacia="Trnava",
            miesto="Trnava",
            datum_str="2026-12-24",
            gcal_write_enabled=False,
            dry_run=True,
            schvalene_clovekom=False,
        )
        self.assertEqual(dry.get("status"), "DRY_RUN")
        self.assertFalse(dry.get("zapisane_do_kalendara"))


if __name__ == "__main__":
    unittest.main()

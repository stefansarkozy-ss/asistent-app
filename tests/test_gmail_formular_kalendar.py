# Synonymá dopytu, predvyplnenie formulára a kalendár až po odsúhlasení.
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from moduly.gmail_filter_modul import (
    VETVA_DOPYT,
    VETVA_FAKTURACIA,
    VETVA_MIMO,
    extrahuj_polia_formulara,
    predvyplnenie_formulara,
    skontroluj_schranku,
    zarad_vetvu,
    zapis_dopyty_z_vysledku,
)
from moduly.gcal_sync_modul import zapis_formular_po_odsuhlaseni


class FakeGmailKlient:
    def __init__(self, spravy: list[dict] | None = None) -> None:
        self.spravy = list(spravy or [])

    def vyhladaj(self, query: str) -> list[dict]:
        return list(self.spravy)

    def zoznam_stitkov(self) -> list[str]:
        return ["INBOX"]

    def vytvor_stitok(self, nazov: str) -> None:
        return None

    def pridaj_stitok(self, message_id: str, nazov: str) -> None:
        return None


class GmailFormularKalendarTests(unittest.TestCase):
    def test_synonyma_a_sklonovanie_bez_diakritiky(self) -> None:
        vzorky = (
            "Prosim o spolupraci pri supervizii.",
            "Ziadost o skolenie v marci.",
            "Ponuka na vikendove vzdelavanie.",
            "Objednavka seminaru a vycviku.",
            "Navrh terminu krizovej intervencie.",
        )
        for text in vzorky:
            sprava = {
                "id": "s1",
                "odosielatel": "Centrum Trnava",
                "predmet": text,
                "text": text,
            }
            self.assertEqual(zarad_vetvu(sprava)[0], VETVA_DOPYT, text)

    def test_faktura_ostava_mimo_dopytu(self) -> None:
        sprava = {
            "id": "f1",
            "odosielatel": "Stripe",
            "predmet": "Invoice / faktura",
            "text": "Vyzva na uhradu hostingu.",
        }
        self.assertEqual(zarad_vetvu(sprava)[0], VETVA_FAKTURACIA)
        vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual(vysledok.get("vlakna"), [])
        self.assertEqual(vysledok.get("fakturacia"), [])

    def test_bez_zameru_ostava_mimo(self) -> None:
        sprava = {"id": "x1", "odosielatel": "Jan", "predmet": "Ahoj", "text": "Len pozdravujem."}
        self.assertEqual(zarad_vetvu(sprava)[0], VETVA_MIMO)

    def test_extrakcia_poli_formulara(self) -> None:
        sprava = {
            "id": "e1",
            "odosielatel": "Centrum Nitra <centrum@example.com>",
            "predmet": "Ziadost o skupinovú superviziu",
            "datum": "2026-12-26",
            "text": "Prosim o SS 12.1.2027 o 09:30, 6 hodin, miesto: Nitra. Tel +421 905 111 222.",
        }
        formular = extrahuj_polia_formulara(sprava)
        self.assertEqual(formular.get("organizacia"), "Centrum Nitra")
        self.assertEqual(formular.get("kontakt_email"), "centrum@example.com")
        self.assertIn("905", str(formular.get("kontakt_telefon") or ""))
        self.assertEqual(formular.get("sluzba"), "Skupinová supervízia (SS)")
        self.assertEqual(formular.get("datum"), "2027-01-12")
        self.assertEqual(formular.get("cas"), "09:30")
        self.assertEqual(formular.get("hodiny"), 6.0)
        self.assertEqual(formular.get("miesto"), "Nitra")
        self.assertTrue(formular.get("poznamka"))

    def test_predvyplnenie_formulara_z_extrakcie(self) -> None:
        prefill = predvyplnenie_formulara(
            {
                "formular": {
                    "organizacia": "CDR Trnava",
                    "kontakt_email": "cdr@example.com",
                    "kontakt_telefon": "+421905111222",
                    "sluzba": "Vzdelávanie / Kurz (V)",
                    "datum": "2027-01-12",
                    "cas": "10:00",
                    "hodiny": 4.0,
                    "miesto": "Trnava",
                    "poznamka": "Víkendové vzdelávanie",
                }
            }
        )
        self.assertEqual(prefill.get("partner"), "CDR Trnava")
        self.assertEqual(prefill.get("email"), "cdr@example.com")
        self.assertEqual(prefill.get("telefon"), "+421905111222")
        self.assertEqual(prefill.get("sluzba"), "Vzdelávanie / Kurz (V)")
        self.assertEqual(prefill.get("datum_akcie"), "2027-01-12")
        self.assertEqual(prefill.get("cas"), "10:00")
        self.assertEqual(prefill.get("hodiny"), 4.0)
        self.assertEqual(prefill.get("miesto"), "Trnava")
        self.assertEqual(prefill.get("poznamka"), "Víkendové vzdelávanie")

    def test_kalendar_bez_odsuhlasenia_nezapisuje(self) -> None:
        vysledok = zapis_formular_po_odsuhlaseni(
            {"datum": "2027-01-12", "cas": "09:00", "miesto": "Nitra", "sluzba": "Supervízia"},
            potvrdene_clovekom=False,
        )
        self.assertTrue(vysledok.get("blocked"))
        self.assertFalse(vysledok.get("zapisane_do_kalendara"))
        self.assertFalse(vysledok.get("odoslane"))

    def test_kalendar_az_po_odsuhlaseni_s_kontrolou_duplicity(self) -> None:
        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        sluzba = MagicMock()
        vlozenie = MagicMock()
        vlozenie.execute.return_value = {"id": "evt-1", "htmlLink": "https://calendar.google.com/event?eid=evt-1"}
        sluzba.events.return_value.insert.return_value = vlozenie
        sluzba.events.return_value.update.return_value = vlozenie
        sluzba.events.return_value.list.return_value.execute.return_value = {"items": []}

        def _conn():
            import sqlite3

            spojenie = sqlite3.connect(db_path)
            spojenie.row_factory = sqlite3.Row
            return spojenie

        try:
            with patch("databaze.DB_PATH", db_path), patch(
                "moduly.gcal_sync_modul.get_connection",
                side_effect=_conn,
            ), patch("moduly.dispatch_policy_modul.nacitaj_lokalne_terminy", return_value=[]), patch(
                "moduly.gcal_sync_modul._ziskaj_gcal_sluzbu",
                return_value=(sluzba, "ok"),
            ):
                import sqlite3

                conn = sqlite3.connect(db_path)
                conn.row_factory = sqlite3.Row
                from databaze import init_db

                init_db()
                prvy = zapis_formular_po_odsuhlaseni(
                    {
                        "dopyt_id": 11,
                        "datum": "2027-01-12",
                        "cas": "09:00",
                        "koniec": "13:00",
                        "hodiny": 4,
                        "sluzba": "Supervízia",
                        "organizacia": "Centrum Nitra",
                        "miesto": "Nitra",
                        "krajina": "SR",
                    },
                    potvrdene_clovekom=True,
                )
                druhy = zapis_formular_po_odsuhlaseni(
                    {
                        "dopyt_id": 11,
                        "datum": "2027-01-12",
                        "cas": "09:00",
                        "koniec": "13:00",
                        "hodiny": 4,
                        "sluzba": "Supervízia",
                        "organizacia": "Centrum Nitra",
                        "miesto": "Nitra",
                        "krajina": "SR",
                    },
                    potvrdene_clovekom=True,
                )
                conn.close()
        finally:
            try:
                os.remove(db_path)
            except OSError:
                pass
        self.assertTrue(prvy.get("ok"), prvy)
        self.assertTrue(prvy.get("zapisane_do_kalendara"), prvy)
        self.assertEqual(prvy.get("gcal_event_id"), "evt-1")
        self.assertIn("calendar.google.com", str(prvy.get("htmlLink") or prvy.get("url") or ""))
        self.assertTrue(sluzba.events.return_value.insert.called)
        self.assertFalse(prvy.get("odoslane"))
        self.assertTrue(druhy.get("ok") or druhy.get("zapisane_do_kalendara"), druhy)
        self.assertTrue(sluzba.events.return_value.update.called)
        self.assertFalse(druhy.get("odoslane"))

    def test_zapis_dopytu_pouzije_docasnu_db(self) -> None:
        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            with patch("databaze.DB_PATH", db_path):
                from databaze import init_db, nacitaj_dopyt

                init_db()
                vysledok = skontroluj_schranku(
                    FakeGmailKlient(
                        [
                            {
                                "id": "mail-1",
                                "odosielatel": "Centrum Nitra <centrum@example.com>",
                                "predmet": "Supervizia v marci",
                                "text": "Prosim o superviziu v marci.",
                            }
                        ]
                    ),
                    dry_run=True,
                )
                ids = zapis_dopyty_z_vysledku(vysledok)
                self.assertEqual(len(ids), 1)
                zaznam = nacitaj_dopyt(ids[0])
                self.assertIsNotNone(zaznam)
                self.assertEqual((zaznam or {}).get("message_id"), "mail-1")
        finally:
            try:
                os.remove(db_path)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()

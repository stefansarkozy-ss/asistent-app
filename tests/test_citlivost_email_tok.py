# Citlivé údaje sa odmietnu alebo anonymizujú pred dopytmi, outboxom a cloudom.
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from dirigent import EtienNeurosytemConductor
from moduly.citlivost_modul import priprav_payload_pre_zapis, priprav_text_na_spracovanie
from moduly.dopyty_modul import uloz_alebo_zluc_dopyt
from moduly.outbox_modul import najdi_job, zarad_job
from sekretarka import extrahuj_objednavku


class CitlivostEmailTokTests(unittest.TestCase):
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

    def test_bezny_dopyt_prejde_a_kontakt_sa_anonymizuje(self) -> None:
        vysledok = priprav_text_na_spracovanie(
            "Dopyt: individuálna supervízia v Trnave 22.12.2026. Kontakt škola@example.com, +421901123456."
        )
        self.assertTrue(vysledok["povolene"])
        self.assertEqual(vysledok["akcia"], "anonymizovane")
        self.assertIn("[email]", vysledok["text"])
        self.assertIn("[telefon]", vysledok["text"])
        self.assertNotIn("skola@example.com", vysledok["text"])
        self.assertIn("22.12.2026", vysledok["text"])

    def test_iso_datum_sa_neberie_ako_telefon(self) -> None:
        vysledok = priprav_payload_pre_zapis(
            {"partner": "Trnava", "datum": "2026-12-24", "cas": "09:00"}
        )
        self.assertTrue(vysledok["povolene"])
        self.assertEqual(vysledok["payload"]["datum"], "2026-12-24")

    def test_citlive_kategorie_sa_odmietnu(self) -> None:
        vzorky = (
            "Klient má r.č. 850101/1234 a žiada termín.",
            "Dieťa klient má diagnózu a kazuistiku v spise.",
            "Žiadosť o akreditáciu AKRIS a posudok.",
            "Sťažnosť rodiny klienta a pestúna.",
        )
        for text in vzorky:
            vysledok = priprav_text_na_spracovanie(text)
            self.assertFalse(vysledok["povolene"], text)
            self.assertEqual(vysledok["text"], "")
            self.assertEqual(vysledok["akcia"], "odmietnute")

    def test_sekretarka_nevola_cloud_pri_citlivom_texte(self) -> None:
        with patch("sekretarka._volaj_gemini") as gemini, patch(
            "sekretarka._volaj_openai_kompatibilne"
        ) as openai, patch("sekretarka._najdi_api_kluc", return_value=("GEMINI_API_KEY", "test-key")):
            vysledok = extrahuj_objednavku("Posudok k dieťaťu klienta, r.č. 850101/1234.")
        self.assertFalse(vysledok.get("ok"))
        self.assertEqual(vysledok.get("chyba"), "CITLIVE_UDAJE")
        self.assertEqual((vysledok.get("objednavka") or {}).get("surovy_text"), "")
        gemini.assert_not_called()
        openai.assert_not_called()

    def test_sekretarka_posle_do_cloudu_az_anonymizovany_text(self) -> None:
        with patch("sekretarka._volaj_gemini", return_value={"sluzby": "Supervízia"}) as gemini, patch(
            "sekretarka._najdi_api_kluc", return_value=("GEMINI_API_KEY", "test-key-123456")
        ), patch("sekretarka._kluc_vyzera_neplatne", return_value=False):
            extrahuj_objednavku(
                "Dopyt na supervíziu v Trnave. Kontakt +421901123456, skola@example.com."
            )
        self.assertTrue(gemini.called)
        odoslany = str(gemini.call_args[0][1] if gemini.call_args and len(gemini.call_args[0]) > 1 else "")
        self.assertIn("[telefon]", odoslany)
        self.assertIn("[email]", odoslany)
        self.assertNotIn("+421901123456", odoslany)
        self.assertNotIn("skola@example.com", odoslany)

    def test_outbox_nezaradi_citlivy_email(self) -> None:
        job = zarad_job(
            "email",
            "inq-citlive",
            {
                "to": "skola@example.com",
                "subject": "Sťažnosť",
                "text": "Sťažnosť rodiny klienta s kazuistikou.",
            },
            db_path=self.db_path,
        )
        self.assertTrue(job.get("odmietnute"))
        self.assertIsNone(job.get("id"))
        self.assertEqual(najdi_job(1, db_path=self.db_path), None)

    def test_outbox_ulozi_anonymizovany_bezny_text(self) -> None:
        job = zarad_job(
            "email",
            "inq-ok",
            {
                "to": "skola@example.com",
                "subject": "Potvrdenie termínu",
                "text": "Prosím o potvrdenie. Kontakt +421901123456.",
            },
            db_path=self.db_path,
        )
        self.assertTrue(job.get("id"))
        payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
        self.assertEqual(payload.get("to"), "skola@example.com")
        self.assertIn("[telefon]", str(payload.get("text") or ""))
        self.assertNotIn("+421901123456", str(payload.get("text") or ""))

    def test_dopyt_z_emailu_sa_pri_citlivom_obsahu_nezapise(self) -> None:
        dirigent = EtienNeurosytemConductor.__new__(EtienNeurosytemConductor)
        dirigent.last_io_error = ""
        with patch("dirigent.vloz_dopyt") as vloz:
            nove_id = dirigent.save_message_to_db(
                {
                    "id": "msg-1",
                    "kanal": "email",
                    "odosielatel": "Centrum",
                    "text": "Akreditácia AKRIS a posudok k maloletému.",
                    "cas_prijatia": "2026-12-26 10:00",
                }
            )
        self.assertEqual(nove_id, 0)
        vloz.assert_not_called()
        self.assertIn("ručné spracovanie", dirigent.last_io_error)

    def test_payload_ponecha_prevadzkoveho_prijemcu(self) -> None:
        vysledok = priprav_payload_pre_zapis(
            {"to": "skola@example.com", "text": "Termín je voľný."}
        )
        self.assertTrue(vysledok["povolene"])
        self.assertEqual(vysledok["payload"]["to"], "skola@example.com")

    def test_dopyty_modul_odmietne_citlivy_zapis_pred_db(self) -> None:
        with patch("moduly.dopyty_modul.init_db") as init_db, patch(
            "moduly.dopyty_modul.get_connection"
        ) as spojenie:
            dopyt_id, stav = uloz_alebo_zluc_dopyt(
                {
                    "predmet": "Sťažnosť",
                    "obsah": "Sťažnosť rodiny klienta a kazuistika.",
                    "partner": "Centrum",
                }
            )
        self.assertIsNone(dopyt_id)
        self.assertEqual(stav, "ODMIETNUTE")
        init_db.assert_not_called()
        spojenie.assert_not_called()


if __name__ == "__main__":
    unittest.main()

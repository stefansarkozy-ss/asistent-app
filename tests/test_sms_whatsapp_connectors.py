# Izolované testy SMS / WhatsApp konektorov. Žiadne ostré Twilio volanie.
from __future__ import annotations

import os
import tempfile
import unittest

from moduly.connectors_modul import (
    nastav_test_twilio_odosielatel,
    odosli_sms,
    odosli_whatsapp,
    pocet_test_twilio_volani,
    validuj_telefon_e164,
    whatsapp_adresa,
    zarad_a_skus_kanal,
)
from moduly.outbox_modul import retry_job, zoznam_jobov


TWILIO_ENV = (
    "ETIEN_TWILIO_ACCOUNT_SID",
    "TWILIO_ACCOUNT_SID",
    "ETIEN_TWILIO_AUTH_TOKEN",
    "TWILIO_AUTH_TOKEN",
    "ETIEN_TWILIO_FROM",
    "TWILIO_FROM",
    "TWILIO_SMS_FROM",
    "ETIEN_TWILIO_WHATSAPP_FROM",
    "TWILIO_WHATSAPP_FROM",
)


def _vyprazdni_twilio_env() -> None:
    for kluc in TWILIO_ENV:
        os.environ[kluc] = ""


class SmsWhatsappConnectorTests(unittest.TestCase):
    def setUp(self) -> None:
        _vyprazdni_twilio_env()
        nastav_test_twilio_odosielatel(None)
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)

    def tearDown(self) -> None:
        nastav_test_twilio_odosielatel(None)
        try:
            os.remove(self.db_path)
        except OSError:
            pass

    def test_validacia_telefonu(self) -> None:
        self.assertEqual(validuj_telefon_e164("+421901123456"), "+421901123456")
        self.assertEqual(validuj_telefon_e164("0901123456"), "")
        self.assertEqual(validuj_telefon_e164("123"), "")
        self.assertEqual(whatsapp_adresa("+421901123456"), "whatsapp:+421901123456")
        self.assertEqual(whatsapp_adresa("whatsapp:+421901123456"), "whatsapp:+421901123456")
        self.assertEqual(whatsapp_adresa("whatsapp:0901123456"), "")

    def test_dry_run_nevola_twilio(self) -> None:
        def zakazane(_payload):
            raise AssertionError("Dry-run nesmie volať Twilio.")

        nastav_test_twilio_odosielatel(zakazane)
        sms = odosli_sms({"telefon": "+421901123456", "text": "test"}, rezim="dry_run", potvrdene=True)
        wa = odosli_whatsapp(
            {"to": "whatsapp:+421901123456", "text": "test", "pouzit_sablonu": True},
            rezim="draft",
            potvrdene=True,
        )
        self.assertEqual(sms["status"], "PARKED")
        self.assertEqual(wa["status"], "PARKED")
        self.assertEqual(pocet_test_twilio_volani(), 0)

        job = zarad_a_skus_kanal(
            "sms",
            "sms-dry",
            {"telefon": "+421901123456", "text": "dry"},
            rezim="draft",
            db_path=self.db_path,
        )
        self.assertEqual(job.get("status"), "PARKED")
        self.assertEqual(pocet_test_twilio_volani(), 0)

    def test_chybajuce_secrets(self) -> None:
        job = zarad_a_skus_kanal(
            "sms",
            "sms-live",
            {"telefon": "+421901123456", "text": "live"},
            rezim="live",
            potvrdene_clovekom=True,
            db_path=self.db_path,
        )
        self.assertEqual(job.get("status"), "FAILED_RETRY")
        self.assertIn("Twilio secrets", str(job.get("last_error") or ""))

        zly_tel = zarad_a_skus_kanal(
            "sms",
            "sms-bad",
            {"telefon": "123", "text": "live"},
            rezim="live",
            potvrdene_clovekom=True,
            db_path=self.db_path,
        )
        self.assertIn("BLOCK_NEEDS_HUMAN", str(zly_tel.get("last_error") or ""))

        wa = odosli_whatsapp(
            {"telefon": "+421901123456", "text": "ahoj", "proaktivna": True},
            rezim="live",
            potvrdene=True,
        )
        self.assertEqual(wa["status"], "BLOCK_NEEDS_HUMAN")
        self.assertIn("šablóny", wa["message"])

    def test_retry_nemente_duplicitny_zaznam(self) -> None:
        payload = {"telefon": "+421901123456", "text": "retry"}
        prvy = zarad_a_skus_kanal(
            "sms",
            "sms-retry",
            payload,
            rezim="live",
            potvrdene_clovekom=True,
            db_path=self.db_path,
        )
        self.assertEqual(prvy.get("status"), "FAILED_RETRY")
        druhy = zarad_a_skus_kanal(
            "sms",
            "sms-retry",
            payload,
            rezim="live",
            potvrdene_clovekom=True,
            db_path=self.db_path,
        )
        retry = retry_job(int(prvy["id"]), db_path=self.db_path)
        joby = [j for j in zoznam_jobov(limit=20, db_path=self.db_path) if j.get("entity_id") == "sms-retry"]
        self.assertEqual(prvy.get("id"), druhy.get("id"))
        self.assertEqual(retry.get("id"), prvy.get("id"))
        self.assertEqual(len(joby), 1)
        self.assertEqual(retry.get("status"), "FAILED_RETRY")
        self.assertGreaterEqual(int(retry.get("attempts") or 0), 2)


if __name__ == "__main__":
    unittest.main()

# Predfilter Mimo dopytov. Žiadne živé Gmail volanie, odosielanie ani kalendár.
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from moduly.gmail_filter_modul import (
    DOVOD_ESHOP,
    DOVOD_MARKETING,
    DOVOD_NABOR,
    DOVOD_VLASTNY_TEST,
    PRAZDNA_SCHRANKA,
    dovod_mimo_dopytov,
    skontroluj_schranku,
)


class FakeGmailKlient:
    def __init__(self, spravy: list[dict] | None = None) -> None:
        self.spravy = list(spravy or [])
        self.posledny_query = ""
        self.pridelene: list[tuple[str, str]] = []
        self.vytvorene_stitky: list[str] = []

    def vyhladaj(self, query: str) -> list[dict]:
        self.posledny_query = query
        return list(self.spravy)

    def zoznam_stitkov(self) -> list[str]:
        return ["INBOX"]

    def vytvor_stitok(self, nazov: str) -> None:
        self.vytvorene_stitky.append(nazov)

    def pridaj_stitok(self, message_id: str, nazov: str) -> None:
        self.pridelene.append((message_id, nazov))


class GmailMimoDopytovTests(unittest.TestCase):
    def test_nabor_sa_vyradi_bez_navrhu(self) -> None:
        sprava = {
            "id": "r1",
            "odosielatel": "Recruiter <jobs@example.com>",
            "predmet": "Hiring contractor",
            "datum": "2026-12-26",
            "text": "We are hiring a contractor for a remote job.",
        }
        self.assertEqual(dovod_mimo_dopytov(sprava), DOVOD_NABOR)
        vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual(vysledok.get("sprava"), PRAZDNA_SCHRANKA)
        self.assertEqual(vysledok.get("pocet"), 0)
        self.assertEqual(vysledok.get("vlakna"), [])
        mimo = vysledok.get("mimo_dopytov") or []
        self.assertEqual(len(mimo), 1)
        self.assertEqual(mimo[0].get("dovod"), DOVOD_NABOR)
        self.assertEqual(mimo[0].get("navrh_odpovede"), "")
        self.assertFalse(vysledok.get("odoslane"))
        self.assertFalse(vysledok.get("stitky_pridelene"))

    def test_monisaenterprise_je_nabor(self) -> None:
        sprava = {
            "id": "r2",
            "odosielatel": "Team <hello@monisaenterprise.com>",
            "predmet": "Opportunity",
            "text": "Join our team.",
        }
        self.assertEqual(dovod_mimo_dopytov(sprava), DOVOD_NABOR)

    def test_eshop_alza_faktura_zasielka(self) -> None:
        sprava = {
            "id": "e1",
            "odosielatel": "Alza <noreply@alza.sk>",
            "predmet": "Zásielka",
            "text": "Vaša zásielka bola odoslaná.",
        }
        self.assertEqual(dovod_mimo_dopytov(sprava), DOVOD_ESHOP)
        vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual((vysledok.get("mimo_dopytov") or [{}])[0].get("dovod"), DOVOD_ESHOP)
        self.assertEqual(vysledok.get("vlakna"), [])

    def test_vianocne_prianie_je_marketing(self) -> None:
        sprava = {
            "id": "m1",
            "odosielatel": "Firma <info@example.com>",
            "predmet": "Šťastný nový rok",
            "text": "Prajeme pekné Vianoce.",
        }
        self.assertEqual(dovod_mimo_dopytov(sprava), DOVOD_MARKETING)

    def test_vlastny_test_bez_dopytu_sa_vyradi(self) -> None:
        sprava = {
            "id": "t1",
            "odosielatel": "Stefan <stefan.test@example.com>",
            "predmet": "Test",
            "text": "Skúšobný e-mail.",
        }
        with patch.dict(os.environ, {"SMTP_USER": "stefan.test@example.com"}, clear=False):
            self.assertEqual(dovod_mimo_dopytov(sprava), DOVOD_VLASTNY_TEST)
            vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual((vysledok.get("mimo_dopytov") or [{}])[0].get("dovod"), DOVOD_VLASTNY_TEST)
        self.assertEqual(vysledok.get("vlakna"), [])

    def test_vlastny_email_s_dopytom_ostane(self) -> None:
        sprava = {
            "id": "t2",
            "odosielatel": "Stefan <stefan.test@example.com>",
            "predmet": "Supervízia v marci",
            "text": "Potrebujem supervíziu v marci.",
        }
        with patch.dict(os.environ, {"SMTP_USER": "stefan.test@example.com"}, clear=False):
            self.assertEqual(dovod_mimo_dopytov(sprava), "")
            vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual(vysledok.get("pocet"), 1)
        self.assertEqual(vysledok.get("mimo_dopytov"), [])
        self.assertTrue((vysledok.get("vlakna") or [{}])[0].get("navrh_odpovede"))

    def test_relevantny_dopyt_ostane_vedla_sumu(self) -> None:
        klient = FakeGmailKlient(
            [
                {
                    "id": "ok1",
                    "odosielatel": "Centrum Trnava",
                    "predmet": "Supervízia v marci",
                    "text": "Prosíme o supervíziu v marci.",
                },
                {
                    "id": "noise1",
                    "odosielatel": "Shop <noreply@alza.sk>",
                    "predmet": "Zásielka",
                    "text": "Balík je na ceste.",
                },
            ]
        )
        vysledok = skontroluj_schranku(klient, dry_run=True)
        self.assertEqual(vysledok.get("pocet"), 1)
        self.assertEqual(len(vysledok.get("mimo_dopytov") or []), 1)
        self.assertEqual((vysledok.get("mimo_dopytov") or [{}])[0].get("dovod"), DOVOD_ESHOP)
        self.assertFalse(vysledok.get("odoslane"))
        self.assertEqual(klient.pridelene, [])


if __name__ == "__main__":
    unittest.main()

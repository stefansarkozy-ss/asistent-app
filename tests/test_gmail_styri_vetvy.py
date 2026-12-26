# Štyri vetvy Gmail pred extrakciou. Žiadne živé volanie, odosielanie ani kalendár.
from __future__ import annotations

import unittest
from unittest.mock import patch

from moduly.gmail_filter_modul import (
    LABEL_CITLIVE,
    LABEL_FAKTURACIA,
    PRAZDNA_SCHRANKA,
    VETVA_CITLIVE,
    VETVA_DOPYT,
    VETVA_FAKTURACIA,
    VETVA_MIMO,
    oznac_stitkom,
    skontroluj_schranku,
    zarad_vetvu,
)


class FakeGmailKlient:
    def __init__(self, spravy: list[dict] | None = None, stitky: list[str] | None = None) -> None:
        self.spravy = list(spravy or [])
        self.stitky = list(stitky or ["INBOX"])
        self.vytvorene_stitky: list[str] = []
        self.pridelene: list[tuple[str, str]] = []

    def vyhladaj(self, query: str) -> list[dict]:
        return list(self.spravy)

    def zoznam_stitkov(self) -> list[str]:
        return list(self.stitky)

    def vytvor_stitok(self, nazov: str) -> None:
        self.vytvorene_stitky.append(nazov)
        self.stitky.append(nazov)

    def pridaj_stitok(self, message_id: str, nazov: str) -> None:
        self.pridelene.append((message_id, nazov))


class GmailStyriVetvyTests(unittest.TestCase):
    def test_dopyt_so_sluzbou_ma_odrazky_a_navrh(self) -> None:
        sprava = {
            "id": "d1",
            "odosielatel": "CDR Trnava",
            "predmet": "Metasupervízia",
            "datum": "2026-12-26",
            "text": "Prosíme o metasupervíziu v marci.",
        }
        self.assertEqual(zarad_vetvu(sprava)[0], VETVA_DOPYT)
        vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual(vysledok.get("pocet"), 1)
        vlakno = (vysledok.get("vlakna") or [{}])[0]
        self.assertGreaterEqual(len(vlakno.get("prehlad") or []), 3)
        self.assertLessEqual(len(vlakno.get("prehlad") or []), 5)
        self.assertIn("Dôvera – Istota – Bezpečie", vlakno.get("navrh_odpovede") or "")
        self.assertIn("Po–Pi 09:00–18:00", vlakno.get("navrh_odpovede") or "")
        self.assertFalse(vysledok.get("odoslane"))

    def test_fakturacia_nema_draft_ani_planovany_termin(self) -> None:
        sprava = {
            "id": "f1",
            "odosielatel": "Stripe <billing@stripe.com>",
            "predmet": "Invoice / faktúra",
            "datum": "2026-12-26",
            "text": "Výzva na úhradu hostingu.",
        }
        self.assertEqual(zarad_vetvu(sprava)[0], VETVA_FAKTURACIA)
        vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual(vysledok.get("pocet"), 0)
        self.assertEqual(vysledok.get("vlakna"), [])
        fa = (vysledok.get("fakturacia") or [{}])[0]
        self.assertEqual(fa.get("navrh_odpovede"), "")
        self.assertEqual(fa.get("priorita"), "")
        self.assertNotEqual(fa.get("priorita"), "plánovaný termín")
        self.assertEqual(fa.get("navrh_stitku"), LABEL_FAKTURACIA)
        self.assertEqual(vysledok.get("sprava"), PRAZDNA_SCHRANKA)

    def test_citlive_ide_mimo_ai_bez_draftu(self) -> None:
        sprava = {
            "id": "c1",
            "odosielatel": "Centrum",
            "predmet": "Recept a lieky",
            "datum": "2026-12-26",
            "text": "Posielam recept a diagnózu klienta.",
        }
        self.assertEqual(zarad_vetvu(sprava)[0], VETVA_CITLIVE)
        with patch("sekretarka._volaj_gemini") as gemini, patch("databaze.vloz_dopyt") as vloz:
            vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual(vysledok.get("vlakna"), [])
        citlive = (vysledok.get("citlive") or [{}])[0]
        self.assertEqual(citlive.get("navrh_odpovede"), "")
        self.assertEqual(citlive.get("predmet"), "")
        self.assertEqual(citlive.get("odosielatel"), "")
        self.assertEqual(citlive.get("navrh_stitku"), LABEL_CITLIVE)
        self.assertIn("mimo AI", " ".join(citlive.get("prehlad") or []))
        gemini.assert_not_called()
        vloz.assert_not_called()

    def test_bez_kontextu_sluzby_nie_je_dopyt(self) -> None:
        sprava = {
            "id": "x1",
            "odosielatel": "Jan Novak <jan@example.com>",
            "predmet": "Ahoj",
            "text": "Len pozdravujem.",
        }
        self.assertEqual(zarad_vetvu(sprava)[0], VETVA_MIMO)
        vysledok = skontroluj_schranku(FakeGmailKlient([sprava]), dry_run=True)
        self.assertEqual(vysledok.get("vlakna"), [])
        self.assertEqual(len(vysledok.get("mimo_dopytov") or []), 1)

    def test_stitok_fakturacie_len_po_potvrdeni(self) -> None:
        klient = FakeGmailKlient()
        blok = oznac_stitkom(["f1"], klient, nazov_stitku=LABEL_FAKTURACIA, potvrdene_clovekom=True, dry_run=True)
        self.assertTrue(blok.get("blocked"))
        self.assertEqual(klient.pridelene, [])
        hotovo = oznac_stitkom(
            ["f1"],
            klient,
            nazov_stitku=LABEL_FAKTURACIA,
            potvrdene_clovekom=True,
            dry_run=False,
        )
        self.assertTrue(hotovo.get("ok"))
        self.assertEqual(klient.pridelene, [("f1", LABEL_FAKTURACIA)])


if __name__ == "__main__":
    unittest.main()

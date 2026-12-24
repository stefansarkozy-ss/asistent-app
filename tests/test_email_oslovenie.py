# E-mailové oslovenie pri chýbajúcom mene klienta.
from __future__ import annotations

import unittest

from moduly.preview_hub_modul import build_inquiry_payload, render_channel_preview


class EmailOslovenieTests(unittest.TestCase):
    def test_prazdny_klient_ma_neutralne_oslovenie(self) -> None:
        payload = build_inquiry_payload({"datum": "2026-12-24", "email": "skola@example.com"})
        nahlad = render_channel_preview("email", payload)
        self.assertTrue(nahlad.text.startswith("Dobrý deň,"))
        self.assertNotIn("Dobrý deň, neuvedené", nahlad.text)
        self.assertNotIn("klient: neuvedené", nahlad.text)
        self.assertNotIn("neuvedené", nahlad.subject)
        self.assertIn("Dobrý deň,", nahlad.html)
        self.assertNotIn("neuvedené,", nahlad.html)
        self.assertTrue(any("Chýba meno klienta" in w for w in nahlad.warnings))

    def test_neuvedene_meno_ostava_neutralne(self) -> None:
        payload = build_inquiry_payload({"klient": "neuvedené", "datum": "2026-12-24"})
        nahlad = render_channel_preview("email", payload)
        self.assertTrue(nahlad.text.startswith("Dobrý deň,"))
        self.assertNotIn("Dobrý deň, neuvedené", nahlad.text)
        self.assertNotIn("klient: neuvedené", nahlad.text)
        self.assertNotIn("neuvedené", nahlad.subject)
        self.assertTrue(any("Chýba meno klienta" in w for w in nahlad.warnings))

    def test_uvedeny_klient_ostava_v_osloveni(self) -> None:
        payload = build_inquiry_payload({"klient": "Škola Trnava", "datum": "2026-12-24"})
        nahlad = render_channel_preview("email", payload)
        self.assertIn("Dobrý deň, Škola Trnava,", nahlad.text)
        self.assertIn("klient: Škola Trnava", nahlad.text)
        self.assertIn("Škola Trnava", nahlad.subject)


if __name__ == "__main__":
    unittest.main()

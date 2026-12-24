# Konzistencia kanonických polí naprieč E-mail / SMS / WhatsApp náhľadmi.
from __future__ import annotations

import unittest

from moduly.preview_hub_modul import (
    FALLBACK_NEUVEDENE,
    build_inquiry_payload,
    render_channel_preview,
)


class PreviewHubConsistencyTests(unittest.TestCase):
    def test_rovnake_polia_a_fallback_napriec_kanalmi(self) -> None:
        payload = build_inquiry_payload(
            {
                "klient": "Škola Trnava",
                "datum": "2026-12-24",
                "cas_od": "09:00",
                "cas_do": "11:00",
                "trasa": "Bratislava → Trnava",
                "rozsah_prace": "Supervízia (2 h)",
                "suma": "110,00 €",
                "email": "skola@example.com",
                "telefon": "+421901123456",
            }
        )
        email = render_channel_preview("email", payload)
        sms = render_channel_preview("sms", payload)
        whatsapp = render_channel_preview("whatsapp", payload)
        for kluc in ("klient", "datum", "casove_okno", "rozsah_prace", "trasa", "suma", "email", "telefon_e164"):
            hodnota = payload[kluc]
            self.assertIn(hodnota, email.text)
            self.assertIn(hodnota, sms.text)
            self.assertIn(hodnota, whatsapp.text)

        prazdny = build_inquiry_payload({})
        email_p = render_channel_preview("email", prazdny)
        sms_p = render_channel_preview("sms", prazdny)
        wa_p = render_channel_preview("whatsapp", prazdny)
        self.assertTrue(email_p.text.startswith("Dobrý deň,"))
        self.assertNotIn("Dobrý deň, neuvedené", email_p.text)
        self.assertNotIn(f"klient: {FALLBACK_NEUVEDENE}", email_p.text)
        self.assertNotIn("– neuvedené", email_p.subject)
        for nahlad in (sms_p, wa_p):
            self.assertIn(f"klient: {FALLBACK_NEUVEDENE}", nahlad.text)
        for nahlad in (email_p, sms_p, wa_p):
            self.assertIn(f"datum: {FALLBACK_NEUVEDENE}", nahlad.text)
            self.assertIn(f"suma: {FALLBACK_NEUVEDENE}", nahlad.text)

    def test_whatsapp_sablona_pouziva_rovnake_premenne(self) -> None:
        payload = build_inquiry_payload(
            {
                "klient": "Škola Trnava",
                "datum": "2026-12-24",
                "cas_od": "09:00",
                "cas_do": "11:00",
                "suma": "110,00 €",
                "telefon": "+421901123456",
                "pouzit_sablonu": True,
                "sablona": "preview_template",
            }
        )
        nahlad = render_channel_preview("whatsapp", payload, template_mode="sablona")
        self.assertIn("sablona: preview_template", nahlad.text)
        self.assertIn("klient: Škola Trnava", nahlad.text)
        self.assertIn("datum: 2026-12-24", nahlad.text)
        self.assertIn("suma: 110,00 €", nahlad.text)
        self.assertIn("whatsapp: whatsapp:+421901123456", nahlad.text)
        self.assertTrue(nahlad.meta.get("pouzit_sablonu"))


if __name__ == "__main__":
    unittest.main()

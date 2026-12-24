# Property / invariant kontroly: payload_hash, E.164, fallback neuvedené.
from __future__ import annotations

import unittest

from moduly.connectors_modul import validuj_telefon_e164, whatsapp_adresa
from moduly.preview_hub_modul import (
    FALLBACK_NEUVEDENE,
    build_inquiry_payload,
    hitl_potvrdenie_plati,
    payload_hash,
    rediguj_chybu,
    render_channel_preview,
)


class HitlInvariantTests(unittest.TestCase):
    def test_payload_hash_stabilny_a_citlivy_na_klucove_pole(self) -> None:
        zaklad = {
            "klient": "Trnava",
            "datum": "2026-12-24",
            "cas_od": "09:00",
            "cas_do": "11:00",
            "email": "skola@example.com",
            "telefon": "+421901123456",
        }
        a = build_inquiry_payload(zaklad)
        b = build_inquiry_payload(dict(zaklad))
        self.assertEqual(payload_hash(a), payload_hash(b))
        self.assertEqual(a.get("payload_hash"), payload_hash(a))
        zmena = build_inquiry_payload({**zaklad, "suma": "120,00 €"})
        self.assertNotEqual(payload_hash(a), payload_hash(zmena))
        self.assertTrue(hitl_potvrdenie_plati(a, payload_hash(a)))
        self.assertFalse(hitl_potvrdenie_plati(zmena, payload_hash(a)))

    def test_e164_invariant(self) -> None:
        platne = ("+421901123456", "+420777123456", "+43123456789")
        for cislo in platne:
            self.assertEqual(validuj_telefon_e164(cislo), cislo)
            self.assertTrue(whatsapp_adresa(cislo).startswith("whatsapp:+"))
        for zle in ("", "0901123456", "421901123456", "123", "whatsapp:0901"):
            self.assertEqual(validuj_telefon_e164(zle), "")

    def test_neuvedene_napriec_kanalmi(self) -> None:
        payload = build_inquiry_payload({})
        email = render_channel_preview("email", payload)
        self.assertTrue(email.text.startswith("Dobrý deň,"))
        self.assertNotIn("Dobrý deň, neuvedené", email.text)
        self.assertNotIn(f"klient: {FALLBACK_NEUVEDENE}", email.text)
        self.assertIn(f"email: {FALLBACK_NEUVEDENE}", email.text)
        self.assertIn(f"telefon_e164: {FALLBACK_NEUVEDENE}", email.text)
        for kanal in ("sms", "whatsapp"):
            nahlad = render_channel_preview(kanal, payload)
            self.assertIn(f"klient: {FALLBACK_NEUVEDENE}", nahlad.text)
            self.assertIn(f"email: {FALLBACK_NEUVEDENE}", nahlad.text)
            self.assertIn(f"telefon_e164: {FALLBACK_NEUVEDENE}", nahlad.text)
            self.assertNotIn("neuvedený", nahlad.text)
            self.assertNotIn("neuvedená", nahlad.text)

    def test_redakcia_chyby_skryje_kontakt_a_token(self) -> None:
        text = rediguj_chybu("Chyba pre skola@example.com tel +421901123456 token=abc123")
        self.assertNotIn("skola@example.com", text)
        self.assertNotIn("+421901123456", text)
        self.assertNotIn("abc123", text)
        self.assertIn("[email]", text)
        self.assertIn("[telefon]", text)
        self.assertIn("[secret]", text)


if __name__ == "__main__":
    unittest.main()

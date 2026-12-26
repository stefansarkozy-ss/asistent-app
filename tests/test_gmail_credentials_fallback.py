# Fallback tokenov a OAuth klienta. Žiadne reálne OAuth ani živé Gmail volanie.
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import patch

from moduly.gmail_filter_modul import (
    GMAIL_NEPRIPOJENY,
    gmail_credentials_cesty,
    gmail_je_pripojeny,
    gmail_token_cesty,
    najdi_gmail_credentials,
    najdi_gmail_token,
    skontroluj_schranku,
)


def _zapis_json(cesta: str, data: dict) -> None:
    os.makedirs(os.path.dirname(cesta), exist_ok=True)
    with open(cesta, "w", encoding="utf-8") as subor:
        json.dump(data, subor)


def _gmail_token() -> dict:
    return {
        "token": "x",
        "refresh_token": "y",
        "client_id": "cid",
        "client_secret": "csec",
        "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
    }


def _calendar_token() -> dict:
    return {
        "token": "x",
        "refresh_token": "y",
        "client_id": "cid",
        "client_secret": "csec",
        "scopes": ["https://www.googleapis.com/auth/calendar"],
    }


def _oauth_klient() -> dict:
    return {"installed": {"client_id": "cid", "client_secret": "csec"}}


class GmailCredentialsFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = self._tmp.name
        self._env_patch = patch.dict(os.environ, {}, clear=False)
        self._env_patch.start()
        for kluc in (
            "ETIEN_GMAIL_TOKEN_JSON",
            "GMAIL_TOKEN_JSON",
            "GMAIL_TOKEN",
            "ETIEN_GMAIL_CREDENTIALS_JSON",
            "GMAIL_CREDENTIALS_JSON",
            "GMAIL_CREDENTIALS",
        ):
            os.environ.pop(kluc, None)
        self._base_patch = patch("moduly.gmail_filter_modul.BASE_DIR", self.base)
        self._env_path_patch = patch(
            "moduly.gmail_filter_modul.ENV_PATH",
            os.path.join(self.base, ".env"),
        )
        self._base_patch.start()
        self._env_path_patch.start()

    def tearDown(self) -> None:
        self._env_path_patch.stop()
        self._base_patch.stop()
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_token_fallback_poradie(self) -> None:
        _zapis_json(os.path.join(self.base, "token.json"), _gmail_token())
        _zapis_json(os.path.join(self.base, "credentials", "gmail_token.json"), _gmail_token())
        _zapis_json(os.path.join(self.base, "token_gmail.json"), _gmail_token())
        _zapis_json(os.path.join(self.base, "gmail_token.json"), _gmail_token())
        self.assertEqual(najdi_gmail_token(), os.path.join(self.base, "gmail_token.json"))
        os.remove(os.path.join(self.base, "gmail_token.json"))
        self.assertEqual(najdi_gmail_token(), os.path.join(self.base, "token_gmail.json"))
        os.remove(os.path.join(self.base, "token_gmail.json"))
        self.assertEqual(
            najdi_gmail_token(),
            os.path.join(self.base, "credentials", "gmail_token.json"),
        )
        os.remove(os.path.join(self.base, "credentials", "gmail_token.json"))
        self.assertEqual(najdi_gmail_token(), os.path.join(self.base, "token.json"))

    def test_calendar_token_json_nie_je_gmail(self) -> None:
        _zapis_json(os.path.join(self.base, "token.json"), _calendar_token())
        self.assertEqual(najdi_gmail_token(), "")
        self.assertFalse(gmail_je_pripojeny())
        vysledok = skontroluj_schranku(dry_run=True)
        self.assertEqual(vysledok.get("sprava"), GMAIL_NEPRIPOJENY)
        self.assertFalse(vysledok.get("pripojeny"))
        self.assertFalse(vysledok.get("odoslane"))
        self.assertFalse(vysledok.get("stitky_pridelene"))

    def test_chybajuci_token_vrati_nepripojeny(self) -> None:
        self.assertEqual(najdi_gmail_token(), "")
        self.assertFalse(gmail_je_pripojeny())
        vysledok = skontroluj_schranku(dry_run=True)
        self.assertEqual(vysledok.get("sprava"), GMAIL_NEPRIPOJENY)
        self.assertEqual(vysledok.get("vlakna"), [])
        self.assertTrue(vysledok.get("dry_run"))

    def test_credentials_fallback_poradie(self) -> None:
        _zapis_json(os.path.join(self.base, "moduly", "credentials.json"), _oauth_klient())
        _zapis_json(os.path.join(self.base, "credentials", "credentials.json"), _oauth_klient())
        _zapis_json(os.path.join(self.base, "credentials.json"), _oauth_klient())
        self.assertEqual(najdi_gmail_credentials(), os.path.join(self.base, "credentials.json"))
        os.remove(os.path.join(self.base, "credentials.json"))
        self.assertEqual(
            najdi_gmail_credentials(),
            os.path.join(self.base, "credentials", "credentials.json"),
        )
        os.remove(os.path.join(self.base, "credentials", "credentials.json"))
        self.assertEqual(
            najdi_gmail_credentials(),
            os.path.join(self.base, "moduly", "credentials.json"),
        )

    def test_env_cesta_ma_prednost_ak_je_nastavena(self) -> None:
        env_token = os.path.join(self.base, "custom_gmail_token.json")
        env_creds = os.path.join(self.base, "custom_credentials.json")
        _zapis_json(env_token, _gmail_token())
        _zapis_json(env_creds, _oauth_klient())
        _zapis_json(os.path.join(self.base, "gmail_token.json"), _gmail_token())
        _zapis_json(os.path.join(self.base, "credentials.json"), _oauth_klient())
        os.environ["ETIEN_GMAIL_TOKEN_JSON"] = env_token
        os.environ["ETIEN_GMAIL_CREDENTIALS_JSON"] = env_creds
        self.assertEqual(gmail_token_cesty()[0], env_token)
        self.assertEqual(gmail_credentials_cesty()[0], env_creds)
        self.assertEqual(najdi_gmail_token(), env_token)
        self.assertEqual(najdi_gmail_credentials(), env_creds)

    def test_chybajuce_env_nemeni_fallback(self) -> None:
        _zapis_json(os.path.join(self.base, "gmail_token.json"), _gmail_token())
        self.assertEqual(najdi_gmail_token(), os.path.join(self.base, "gmail_token.json"))
        self.assertNotIn(
            os.path.join(self.base, "gmail_token.json"),
            [c for c in gmail_token_cesty() if c.endswith("custom_gmail_token.json")],
        )


if __name__ == "__main__":
    unittest.main()

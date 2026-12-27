# Fallback tokenov a OAuth klienta. Žiadne reálne OAuth ani živé Gmail volanie.
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from moduly.gmail_filter_modul import (
    GMAIL_NEPRIPOJENY,
    GMAIL_TOKEN_EXPIROVANY,
    gmail_credentials_cesty,
    gmail_je_pripojeny,
    gmail_secrets_hladane_kluce,
    gmail_stav_pripojenia,
    gmail_token_cesty,
    gmail_token_zo_secrets,
    najdi_gmail_credentials,
    najdi_gmail_token,
    nacitaj_gmail_token_data,
    skontroluj_schranku,
    _GMAIL_CREDS_PAMAT,
    _obnov_gmail_credentials_v_pamati,
    _zostav_gmail_service,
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
        self._secrets_patch = patch(
            "moduly.gmail_filter_modul._nacitaj_streamlit_secrets",
            return_value={},
        )
        self._secrets_patch.start()
        _GMAIL_CREDS_PAMAT.clear()

    def tearDown(self) -> None:
        _GMAIL_CREDS_PAMAT.clear()
        self._secrets_patch.stop()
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

    def test_secrets_maju_prednost_pred_suborom(self) -> None:
        _zapis_json(os.path.join(self.base, "gmail_token.json"), _gmail_token())
        secrets_token = _gmail_token()
        secrets_token["token"] = "secrets-token"
        with patch(
            "moduly.gmail_filter_modul._nacitaj_streamlit_secrets",
            return_value={"gmail_token": secrets_token},
        ):
            data = nacitaj_gmail_token_data()
            self.assertIsInstance(data, dict)
            self.assertEqual((data or {}).get("token"), "secrets-token")
            self.assertEqual((gmail_token_zo_secrets() or {}).get("token"), "secrets-token")
            self.assertTrue(gmail_je_pripojeny())
            stav = gmail_stav_pripojenia()
            self.assertTrue(stav.get("pripojeny"))
            self.assertEqual(stav.get("zdroj"), "secrets")
            self.assertNotIn("secrets-token", str(stav))

    def test_google_oauth_secrets_stacia_bez_suboru(self) -> None:
        with patch(
            "moduly.gmail_filter_modul._nacitaj_streamlit_secrets",
            return_value={"google_oauth": _gmail_token()},
        ):
            self.assertTrue(gmail_je_pripojeny())
            self.assertEqual(najdi_gmail_token(), "")
            stav = gmail_stav_pripojenia()
            self.assertEqual(stav.get("zdroj"), "secrets")
            self.assertNotIn("refresh_token", str(stav.get("sprava") or ""))

    def test_secrets_kluce_su_presne(self) -> None:
        kluce = gmail_secrets_hladane_kluce()
        self.assertEqual(
            kluce.get("token"),
            (
                "gmail_token",
                "GMAIL_TOKEN_JSON",
                "ETIEN_GMAIL_TOKEN_JSON",
                "gmail",
                "google_oauth",
            ),
        )
        self.assertEqual(
            kluce.get("credentials"),
            (
                "google_oauth",
                "gmail_credentials",
                "GMAIL_CREDENTIALS_JSON",
                "ETIEN_GMAIL_CREDENTIALS_JSON",
                "credentials",
                "gmail",
            ),
        )

    def test_kazdy_token_kluc_zo_secrets_staci(self) -> None:
        for kluc in gmail_secrets_hladane_kluce()["token"]:
            with patch(
                "moduly.gmail_filter_modul._nacitaj_streamlit_secrets",
                return_value={kluc: _gmail_token()},
            ):
                self.assertTrue(gmail_je_pripojeny(), kluc)
                self.assertEqual(gmail_stav_pripojenia().get("zdroj"), "secrets")

    def test_expirovany_token_s_refresh_ostava_pripojeny(self) -> None:
        token = _gmail_token()
        token["expiry"] = "2020-01-01T00:00:00Z"
        with patch(
            "moduly.gmail_filter_modul._nacitaj_streamlit_secrets",
            return_value={"gmail_token": token},
        ):
            stav = gmail_stav_pripojenia()
            self.assertTrue(stav.get("pripojeny"))
            self.assertEqual(stav.get("stav"), "ok")
            self.assertNotIn("refresh_token", str(stav))

    def test_expirovany_token_bez_refresh_hlasi_stav(self) -> None:
        token = _gmail_token()
        token["expiry"] = "2020-01-01T00:00:00Z"
        token.pop("refresh_token", None)
        with patch(
            "moduly.gmail_filter_modul._nacitaj_streamlit_secrets",
            return_value={"gmail_token": token},
        ):
            stav = gmail_stav_pripojenia()
            self.assertFalse(stav.get("pripojeny"))
            self.assertEqual(stav.get("stav"), "expirovany")
            self.assertEqual(stav.get("sprava"), GMAIL_TOKEN_EXPIROVANY)
            vysledok = skontroluj_schranku(dry_run=True)
            self.assertFalse(vysledok.get("pripojeny"))
            self.assertEqual(vysledok.get("sprava"), GMAIL_TOKEN_EXPIROVANY)
            self.assertFalse(vysledok.get("odoslane"))

    def test_tichy_refresh_nezapisuje_token_subory(self) -> None:
        token = _gmail_token()
        token["expiry"] = "2020-01-01T00:00:00Z"
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        chranene = [
            os.path.join(koren, "token.json"),
            os.path.join(koren, "gmail_token.json"),
            os.path.join(koren, ".env"),
            os.path.join(koren, "asistent.db"),
        ]
        pred = {
            cesta: (os.path.getmtime(cesta), os.path.getsize(cesta))
            for cesta in chranene
            if os.path.isfile(cesta)
        }
        creds = MagicMock()
        creds.valid = False
        creds.expired = True
        creds.refresh_token = "y"
        creds.token = None
        creds.scopes = ["https://www.googleapis.com/auth/gmail.readonly"]

        def _refresh(_request) -> None:
            creds.valid = True
            creds.expired = False
            creds.token = "nove"

        creds.refresh.side_effect = _refresh
        with patch(
            "moduly.gmail_filter_modul._nacitaj_streamlit_secrets",
            return_value={"gmail_token": token},
        ), patch(
            "google.oauth2.credentials.Credentials.from_authorized_user_info",
            return_value=creds,
        ), patch(
            "googleapiclient.discovery.build",
            return_value=MagicMock(),
        ):
            sluzba = _zostav_gmail_service()
            self.assertIsNotNone(sluzba)
            creds.refresh.assert_called()
        po = {
            cesta: (os.path.getmtime(cesta), os.path.getsize(cesta))
            for cesta in chranene
            if os.path.isfile(cesta)
        }
        self.assertEqual(pred, po)

    def test_refresh_bez_refresh_token_nepadne_von(self) -> None:
        creds = MagicMock()
        creds.valid = False
        creds.expired = True
        creds.refresh_token = None
        with self.assertRaises(RuntimeError) as ctx:
            _obnov_gmail_credentials_v_pamati(creds)
        self.assertEqual(str(ctx.exception), GMAIL_TOKEN_EXPIROVANY)
        creds.refresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()

# Priamy zápis do Google Kalendára. Bez app.py, bez živého API, bez produkčnej DB.
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from moduly.calendar_guard_modul import kolizny_precheck, priprav_zapis
from moduly.connectors_modul import zapis_do_kalendara
from moduly.dispatch_policy_modul import vyhodnot_pre_nahlad
from moduly.gcal_zapis_modul import (
    _credentials_z_dat,
    _token_z_hodnoty,
    gcal_hladane_kluce,
    nacitaj_gcal_poverenia,
    nacitaj_gcal_stav,
    nacitaj_gcal_token_data,
    nastav_test_zapisovac,
    pocet_test_zapisov,
    zapis_udalost,
)
from moduly.outbox_modul import KANALY


def _calendar_token() -> dict:
    return {
        "token": "x",
        "refresh_token": "y",
        "client_id": "cid",
        "client_secret": "csec",
        "scopes": ["https://www.googleapis.com/auth/calendar"],
    }


def _gmail_only_token() -> dict:
    return {
        "token": "x",
        "refresh_token": "y",
        "client_id": "cid",
        "client_secret": "csec",
        "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
    }


class TestGcalPriamyZapis(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = self._tmp.name
        self.db_path = os.path.join(self.base, "test.db")
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "CREATE TABLE dopyty (id INTEGER PRIMARY KEY, gcal_event_id TEXT, gcal_url TEXT)"
            )
            conn.execute("INSERT INTO dopyty (id) VALUES (11)")
            conn.commit()
        finally:
            conn.close()
        self._env_patch = patch.dict(os.environ, {}, clear=False)
        self._env_patch.start()
        for kluc in (
            "GCAL_CALENDAR_ID",
            "ETIEN_GCAL_CALENDAR_ID",
            "GOOGLE_CALENDAR_ID",
            "calendar_id",
            "GCAL_TOKEN_JSON",
            "ETIEN_GCAL_TOKEN_JSON",
            "gcal_token",
            "GCAL_TOKEN",
            "calendar_token",
            "google_calendar",
            "GCAL_SERVICE_ACCOUNT_JSON",
            "gcal_service_account",
            "GOOGLE_SERVICE_ACCOUNT_JSON",
            "ETIEN_GCAL_SERVICE_ACCOUNT_JSON",
        ):
            os.environ.pop(kluc, None)
        self._base_patch = patch("moduly.gcal_zapis_modul.BASE_DIR", self.base)
        self._env_path_patch = patch(
            "moduly.gcal_zapis_modul.ENV_PATH",
            os.path.join(self.base, ".env"),
        )
        self._secrets_patch = patch(
            "moduly.gcal_zapis_modul._nacitaj_streamlit_secrets",
            return_value={},
        )
        self._base_patch.start()
        self._env_path_patch.start()
        self._secrets_patch.start()
        nastav_test_zapisovac(None)

    def tearDown(self) -> None:
        nastav_test_zapisovac(None)
        self._secrets_patch.stop()
        self._env_path_patch.stop()
        self._base_patch.stop()
        self._env_patch.stop()
        self._tmp.cleanup()

    def _uloz_token(self, data: dict) -> None:
        with open(os.path.join(self.base, "token.json"), "w", encoding="utf-8") as subor:
            json.dump(data, subor)

    def test_nahlad_ostava_dry_run_a_nezapisuje(self) -> None:
        volania = []

        def _zapis(payload: dict) -> dict:
            volania.append(payload)
            return {"ok": True, "id": "evt-1"}

        nastav_test_zapisovac(_zapis)
        vys = zapis_udalost(
            {"dopyt_id": 11, "datum": "2027-01-12", "cas": "09:00", "koniec": "11:00"},
            dry_run=True,
            schvalene_clovekom=True,
            calendar_id="primary",
            db_path=self.db_path,
        )
        self.assertEqual(vys.get("reason"), "dry_run")
        self.assertFalse(vys.get("zapisane_do_kalendara"))
        self.assertEqual(volania, [])
        nahlad = vyhodnot_pre_nahlad(
            {"datum": "2027-01-12", "cas": "09:00", "koniec": "11:00", "miesto": "Nitra"},
            existujuce=[],
            dry_run=True,
        )
        self.assertTrue(nahlad.get("dry_run"))
        self.assertFalse(nahlad.get("zapis_povoleny"))

    def test_priamy_zapis_nejde_do_outboxu(self) -> None:
        self._uloz_token(_calendar_token())
        os.environ["GCAL_CALENDAR_ID"] = "primary"

        def _zapis(payload: dict) -> dict:
            self.assertEqual(payload.get("calendar_id"), "primary")
            self.assertNotIn("email", str(payload.get("body") or {}))
            return {"ok": True, "id": "evt-priamy", "htmlLink": "https://calendar.google.com/event?eid=x"}

        nastav_test_zapisovac(_zapis)
        vys = zapis_do_kalendara(
            {
                "dopyt_id": 11,
                "datum": "2027-01-12",
                "cas": "09:00",
                "koniec": "11:00",
                "sluzba": "SI",
                "org": "Centrum Nitra",
                "miesto": "Nitra",
            },
            rezim="live",
            potvrdene=True,
            db_path=self.db_path,
        )
        self.assertTrue(vys.get("zapisane_do_kalendara"))
        self.assertEqual(vys.get("gcal_event_id"), "evt-priamy")
        self.assertFalse(vys.get("outbox"))
        self.assertEqual(pocet_test_zapisov(), 1)
        self.assertNotIn("gcal", KANALY)
        conn = sqlite3.connect(self.db_path)
        try:
            event_id = conn.execute("SELECT gcal_event_id FROM dopyty WHERE id = 11").fetchone()[0]
            vazby = conn.execute("SELECT gcal_event_id, sync_stav FROM gcal_vazby").fetchone()
        finally:
            conn.close()
        self.assertEqual(event_id, "evt-priamy")
        self.assertEqual(vazby[0], "evt-priamy")
        self.assertEqual(vazby[1], "ZAPISANE")

    def test_chybajuci_scope_vrati_explicitny_dovod(self) -> None:
        self._uloz_token(_gmail_only_token())
        os.environ["GCAL_CALENDAR_ID"] = "primary"
        nastav_test_zapisovac(lambda payload: {"ok": True, "id": "nesmie"})
        stav = nacitaj_gcal_stav()
        self.assertFalse(stav.get("scope_ok"))
        self.assertEqual(stav.get("reason"), "gcal_scope_missing")
        vys = zapis_udalost(
            {"dopyt_id": 11, "datum": "2027-01-12", "cas": "09:00"},
            dry_run=False,
            schvalene_clovekom=True,
            db_path=self.db_path,
        )
        self.assertFalse(vys.get("zapisane_do_kalendara"))
        self.assertEqual(vys.get("reason"), "gcal_scope_missing")
        self.assertIn("NEZAPÍSANÉ DO KALENDÁRA", vys.get("dovod") or "")
        self.assertEqual(pocet_test_zapisov(), 0)
        self.assertNotIn("gcal", KANALY)

    def test_chybajuci_calendar_id_vrati_explicitny_dovod(self) -> None:
        self._uloz_token(_calendar_token())
        nastav_test_zapisovac(lambda payload: {"ok": True, "id": "nesmie"})
        vys = zapis_udalost(
            {"dopyt_id": 11, "datum": "2027-01-12", "cas": "09:00"},
            dry_run=False,
            schvalene_clovekom=True,
            calendar_id="",
            db_path=self.db_path,
        )
        self.assertFalse(vys.get("zapisane_do_kalendara"))
        self.assertEqual(vys.get("reason"), "calendar_id_missing")
        self.assertEqual(pocet_test_zapisov(), 0)

    def test_kolizia_ostava_upozornenie_s_akciami(self) -> None:
        navrh = {"datum": "2027-01-12", "cas": "09:00", "koniec": "13:00", "miesto": "Nitra"}
        existujuce = [{"id": 7, "datum": "2027-01-12", "od": "08:30", "do": "09:30", "miesto": "Iné"}]
        precheck = kolizny_precheck(navrh, existujuce, buffer_minut=0)
        self.assertTrue(precheck.get("ma_koliziu"))
        zapis = priprav_zapis(navrh, existujuce, dry_run=True, buffer_minut=0)
        self.assertTrue(zapis.get("ma_koliziu"))
        self.assertFalse(zapis.get("kolizia_blokuje"))
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "app.py"), encoding="utf-8") as subor:
            app_zdroj = subor.read()
        self.assertIn("Ignorovať", app_zdroj)
        self.assertIn("Upraviť", app_zdroj)
        self.assertIn("Zmazať", app_zdroj)
        preview_idx = app_zdroj.find("dispatch_vysledok = vyhodnot_pre_nahlad(")
        zapis_idx = app_zdroj.find('key="btn_uloz_dopyt_mostik"')
        self.assertGreater(preview_idx, 0)
        self.assertGreater(zapis_idx, preview_idx)
        preview_blok = app_zdroj[preview_idx:zapis_idx]
        self.assertNotIn("zapis_do_kalendara(", preview_blok)
        self.assertNotIn("zapis_udalost(", preview_blok)
        zapis_blok = app_zdroj[zapis_idx:zapis_idx + 12000]
        self.assertIn("zapis_do_kalendara(", zapis_blok)
        self.assertNotIn("zarad_a_skus_gcal", app_zdroj)
        self.assertNotIn("zarad_job(\n            \"gcal\"", app_zdroj)

    def test_service_account_json_string_s_backslash_n(self) -> None:
        sa = {
            "type": "service_account",
            "client_email": "gcal@example.iam.gserviceaccount.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\\nABC\\n-----END PRIVATE KEY-----\\n",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
        os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"] = json.dumps(sa)
        os.environ["GCAL_CALENDAR_ID"] = "primary"
        data, zdroj = nacitaj_gcal_token_data()
        self.assertEqual(zdroj, "env")
        self.assertIsNotNone(data)
        self.assertIn("\n", str((data or {}).get("private_key") or ""))
        self.assertNotIn("\\n", str((data or {}).get("private_key") or ""))
        stav = nacitaj_gcal_stav()
        self.assertTrue(stav.get("token_nastaveny"))
        self.assertTrue(stav.get("scope_ok"))
        self.assertNotEqual(stav.get("reason"), "gcal_token_missing")

    def test_service_account_attrdict_zo_secrets(self) -> None:
        class AttrDict(dict):
            def __getattr__(self, nazov: str):
                return self[nazov]

        secrets = AttrDict(
            {
                "gcal_service_account": AttrDict(
                    {
                        "type": "service_account",
                        "client_email": "gcal@example.iam.gserviceaccount.com",
                        "private_key": "-----BEGIN PRIVATE KEY-----\\nXYZ\\n-----END PRIVATE KEY-----\\n",
                        "token_uri": "https://oauth2.googleapis.com/token",
                    }
                )
            }
        )
        with patch("moduly.gcal_zapis_modul._nacitaj_streamlit_secrets", return_value=secrets):
            data, zdroj = nacitaj_gcal_token_data()
        self.assertEqual(zdroj, "secrets")
        self.assertEqual((data or {}).get("client_email"), "gcal@example.iam.gserviceaccount.com")
        self.assertIn("\n", str((data or {}).get("private_key") or ""))

    def test_token_kluce_ostavaju_ako_fallback(self) -> None:
        os.environ["GCAL_TOKEN_JSON"] = json.dumps(_calendar_token())
        data, zdroj = nacitaj_gcal_token_data()
        self.assertEqual(zdroj, "env")
        self.assertEqual((data or {}).get("refresh_token"), "y")
        kluce = gcal_hladane_kluce()
        self.assertIn("GOOGLE_SERVICE_ACCOUNT_JSON", kluce.get("service_account") or ())
        self.assertIn("GCAL_SERVICE_ACCOUNT_JSON", kluce.get("service_account") or ())
        self.assertIn("gcal_service_account", kluce.get("service_account") or ())
        for kluc in (
            "GCAL_TOKEN_JSON",
            "ETIEN_GCAL_TOKEN_JSON",
            "gcal_token",
            "GCAL_TOKEN",
            "calendar_token",
            "google_calendar",
        ):
            self.assertIn(kluc, kluce.get("token") or ())

    def test_credentials_vola_from_service_account_info(self) -> None:
        data = _token_z_hodnoty(
            {
                "type": "service_account",
                "client_email": "gcal@example.iam.gserviceaccount.com",
                "private_key": "-----BEGIN PRIVATE KEY-----\\nABC\\n-----END PRIVATE KEY-----\\n",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        )
        with patch(
            "google.oauth2.service_account.Credentials.from_service_account_info",
            return_value=object(),
        ) as mock_sa:
            _credentials_z_dat(data or {})
        self.assertTrue(mock_sa.called)
        info = mock_sa.call_args[0][0]
        self.assertIn("\n", str(info.get("private_key") or ""))
        self.assertEqual(mock_sa.call_args[1].get("scopes"), ["https://www.googleapis.com/auth/calendar"])

    def test_diagnostika_uvadi_service_account(self) -> None:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "app.py"), encoding="utf-8") as subor:
            zdroj = subor.read()
        diag_idx = zdroj.find('elif "Systém & Diagnostika" in menu:')
        mostik_idx = zdroj.find('elif "Veliteľský mostík" in menu:')
        diag = zdroj[diag_idx:mostik_idx]
        self.assertIn("Service Account", diag)
        self.assertIn("AttrDict", diag)
        self.assertIn("service_account", diag)
        kluce = gcal_hladane_kluce()
        self.assertIn("GOOGLE_SERVICE_ACCOUNT_JSON", kluce.get("service_account") or ())
        self.assertIn("gcal_service_account", kluce.get("service_account") or ())

    def test_secrets_bez_get_nacita_service_account(self) -> None:
        class SecretsBezGet:
            def __init__(self, data: dict) -> None:
                self._data = data

            def __contains__(self, kluc: object) -> bool:
                return kluc in self._data

            def __getitem__(self, kluc: str):
                return self._data[kluc]

            def keys(self):
                return self._data.keys()

        secrets = SecretsBezGet(
            {
                "GCAL_SERVICE_ACCOUNT_JSON": {
                    "type": "service_account",
                    "client_email": "gcal@example.iam.gserviceaccount.com",
                    "private_key": "-----BEGIN PRIVATE KEY-----\\nABC\\n-----END PRIVATE KEY-----\\n",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
        )
        with patch("moduly.gcal_zapis_modul._nacitaj_streamlit_secrets", return_value=secrets):
            vys = nacitaj_gcal_poverenia()
        self.assertEqual(vys.get("zdroj"), "secrets")
        self.assertEqual(vys.get("kluc"), "GCAL_SERVICE_ACCOUNT_JSON")
        self.assertTrue((vys.get("data") or {}).get("client_email"))
        self.assertFalse(vys.get("reason"))

    def test_neplatny_sa_json_nie_je_token_missing(self) -> None:
        os.environ["GCAL_SERVICE_ACCOUNT_JSON"] = "{nie-je-json"
        os.environ["GCAL_CALENDAR_ID"] = "primary"
        stav = nacitaj_gcal_stav()
        self.assertEqual(stav.get("reason"), "gcal_sa_json_invalid")
        self.assertNotEqual(stav.get("reason"), "gcal_token_missing")
        vys = zapis_udalost(
            {"dopyt_id": 11, "datum": "2027-01-12", "cas": "09:00"},
            dry_run=False,
            schvalene_clovekom=True,
            db_path=self.db_path,
        )
        self.assertEqual(vys.get("reason"), "gcal_sa_json_invalid")
        self.assertFalse(vys.get("zapisane_do_kalendara"))

    def test_zapis_pouziva_jednotne_poverenia(self) -> None:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "moduly", "gcal_zapis_modul.py"), encoding="utf-8") as subor:
            zdroj = subor.read()
        self.assertIn("GCAL_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
]


def _normalizuj_sa_dict(raw):
    if raw is None:
        return None
    data = None
    if isinstance(raw, dict) or hasattr(raw, "to_dict"):
        data = raw.to_dict() if hasattr(raw, "to_dict") else dict(raw)
    elif isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        try:
            data = json.loads(s)
        except Exception:
            try:
                data = json.loads(base64.b64decode(s).decode("utf-8"))
            except Exception:
                return None
    if not isinstance(data, dict):
        return None
    pk = data.get("private_key")
    if isinstance(pk, str):
        data["private_key"] = pk.replace("\n", "
").strip() + "
"
    if data.get("type") == "service_account" and data.get("private_key") and data.get("client_email"):
        return data
    return None


def nacitaj_gcal_poverenia():
    import streamlit as st
    from google.oauth2 import service_account

    calendar_id = None
    for k in ("GCAL_CALENDAR_ID", "ETIEN_GCAL_CALENDAR_ID", "GOOGLE_CALENDAR_ID", "calendar_id"):
        if k in st.secrets:
            val = str(st.secrets[k]).strip()
            if val:
                calendar_id = val
                break

    sa_keys = (
        "gcal_service_account",
        "GCAL_SERVICE_ACCOUNT_JSON",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "ETIEN_GCAL_SERVICE_ACCOUNT_JSON",
        "GCAL_SERVICE_ACCOUNT_B64",
    )
    sa_found = False
    sa_info = None
    for k in sa_keys:
        if k in st.secrets:
            sa_found = True
            sa_info = _normalizuj_sa_dict(st.secrets[k])
            if sa_info is not None:
                break

    if not sa_found:
        return None, calendar_id, "gcal_token_missing"
    if sa_info is None:
        return None, calendar_id, "gcal_sa_json_invalid"
    if not calendar_id:
        return None, None, "calendar_id_missing"

    try:
        creds = service_account.Credentials.from_service_account_info(sa_info, scopes=GCAL_SCOPES)
        return creds, calendar_id, None
    except Exception:
        return None, calendar_id, "gcal_auth_invalid"


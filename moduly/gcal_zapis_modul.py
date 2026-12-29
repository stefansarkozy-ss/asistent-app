# ==============================================================================
# moduly/gcal_zapis_modul.py - PRIAMY ZÁPIS DO GOOGLE KALENDÁRA
# Náhľad ostáva dry-run. Reálny zápis ide priamo do API, nie do outboxu.
# Tajomstvá sa nelogujú a token sa na disk neukladá.
# ==============================================================================

from __future__ import annotations

import ast
import json
import base64
import os
from datetime import datetime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(BASE_DIR, ".env")

CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar"
CALENDAR_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
POVOLENE_SCOPES = (CALENDAR_SCOPE, CALENDAR_EVENTS_SCOPE)

GCAL_TOKEN_KLUCE = (
    "gcal_token",
    "GCAL_TOKEN_JSON",
    "ETIEN_GCAL_TOKEN_JSON",
    "calendar_token",
    "google_calendar",
    "GCAL_TOKEN",
)
GCAL_SERVICE_ACCOUNT_KLUCE = (
    "gcal_service_account",
    "GCAL_SERVICE_ACCOUNT_JSON",
    "GOOGLE_SERVICE_ACCOUNT_JSON",
    "ETIEN_GCAL_SERVICE_ACCOUNT_JSON",
)
GCAL_CALENDAR_ID_KLUCE = (
    "GCAL_CALENDAR_ID",
    "ETIEN_GCAL_CALENDAR_ID",
    "GOOGLE_CALENDAR_ID",
    "calendar_id",
)
GCAL_SECRETS_SEKCIE = (
    "gcal",
    "calendar",
    "google_calendar",
    "gcal_service_account",
    "service_account",
    "gcp",
    "google",
)

_TEST_ZAPISOVAC: Callable[[dict[str, Any]], dict[str, Any]] | None = None
_TEST_VOLANIA = 0


def nastav_test_zapisovac(fn: Callable[[dict[str, Any]], dict[str, Any]] | None) -> None:
    global _TEST_ZAPISOVAC, _TEST_VOLANIA
    _TEST_ZAPISOVAC = fn
    _TEST_VOLANIA = 0


def pocet_test_zapisov() -> int:
    return int(_TEST_VOLANIA)


def gcal_hladane_kluce() -> dict[str, tuple[str, ...]]:
    """Názvy kľúčov bez hodnôt. Vhodné pre diagnostiku."""
    return {
        "token": GCAL_TOKEN_KLUCE,
        "service_account": GCAL_SERVICE_ACCOUNT_KLUCE,
        "calendar_id": GCAL_CALENDAR_ID_KLUCE,
        "scopes": POVOLENE_SCOPES,
    }


def _nacitaj_lokalne_env() -> None:
    if not os.path.isfile(ENV_PATH):
        return
    try:
        with open(ENV_PATH, encoding="utf-8-sig") as subor:
            riadky = subor.readlines()
    except OSError:
        return
    for riadok in riadky:
        text = riadok.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        kluc, hodnota = text.split("=", 1)
        kluc = kluc.strip()
        hodnota = hodnota.strip().strip("'").strip('"')
        if kluc and kluc not in os.environ:
            os.environ[kluc] = hodnota


def _nacitaj_streamlit_secrets() -> Any:
    try:
        import streamlit as st

        return st.secrets
    except Exception:
        return None


def _plain_hodnota(hodnota: Any) -> Any:
    if isinstance(hodnota, dict):
        return {str(kluc): _plain_hodnota(hodnota[kluc]) for kluc in hodnota}
    if isinstance(hodnota, (list, tuple)):
        return [_plain_hodnota(polozka) for polozka in hodnota]
    return hodnota


def _normalizuj_privatny_kluc(kluc):
    if not isinstance(kluc, str):
        return kluc
    pk = kluc.strip().strip(chr(34)).strip(chr(39))
    if not pk:
        return ""
    pk = pk.replace(chr(92) + "r" + chr(92) + "n", chr(10))
    pk = pk.replace(chr(92) + "n", chr(10))
    pk = pk.replace(chr(13) + chr(10), chr(10))
    pk = pk.strip()
    return pk + chr(10)

def _json_z_textu(text: str) -> Any:
    raw = str(text or "").strip()
    if not raw:
        return None
    kandidati = [raw]
    if (raw.startswith("'") and raw.endswith("'")) or (raw.startswith('"') and raw.endswith('"')):
        kandidati.append(raw[1:-1])
    for kandidat in kandidati:
        try:
            data = json.loads(kandidat)
        except (TypeError, ValueError):
            data = None
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                data = None
        if data is not None:
            return data
        try:
            data = ast.literal_eval(kandidat)
        except (TypeError, ValueError, SyntaxError, MemoryError):
            continue
        if isinstance(data, (dict, list)):
            return data
    return None


def _secrets_ako_dict(hodnota: Any) -> dict[str, Any] | None:
    if hodnota is None:
        return None
    if isinstance(hodnota, dict):
        return _normalizuj_privatny_kluc(_plain_hodnota(hodnota))
    if isinstance(hodnota, str):
        data = _json_z_textu(hodnota)
        if isinstance(data, dict):
            return _normalizuj_privatny_kluc(_plain_hodnota(data))
        return None
    try:
        data = dict(hodnota)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return _normalizuj_privatny_kluc(_plain_hodnota(data))


def _secrets_text(hodnota: Any) -> str:
    if hodnota is None or isinstance(hodnota, (dict, list, tuple, set)):
        return ""
    return str(hodnota).strip()


def _secrets_kluce(zdroj: Any) -> list[str]:
    if zdroj is None:
        return []
    try:
        if hasattr(zdroj, "keys"):
            return [str(k) for k in zdroj.keys()]
    except Exception:
        pass
    try:
        return [str(k) for k in zdroj]
    except Exception:
        return []


def _secrets_polozka(zdroj: Any, kluc: str) -> Any:
    if zdroj is None or not kluc:
        return None
    try:
        if kluc in zdroj:
            return zdroj[kluc]
    except Exception:
        pass
    try:
        if hasattr(zdroj, "get"):
            hodnota = zdroj.get(kluc)
            if hodnota is not None:
                return hodnota
    except Exception:
        pass
    ciel = str(kluc).lower()
    for existujuci in _secrets_kluce(zdroj):
        if existujuci.lower() == ciel:
            try:
                return zdroj[existujuci]
            except Exception:
                return None
    return None


def _hodnota_pritomna(hodnota: Any) -> bool:
    if hodnota is None:
        return False
    if isinstance(hodnota, str) and not hodnota.strip():
        return False
    return True


def _zaloguj_gcal_poverenia(reason: str, zdroj: str = "", kluc: str = "") -> None:
    """Len stavový kód. Žiadne tajomstvá, JSON ani private_key."""
    print(
        "gcal_poverenia",
        f"reason={reason or '-'}",
        f"zdroj={zdroj or '-'}",
        f"kluc={kluc or '-'}",
    )


def _env_text(*nazvy: str) -> str:
    _nacitaj_lokalne_env()
    for nazov in nazvy:
        hodnota = str(os.getenv(nazov) or "").strip()
        if hodnota:
            return hodnota
    tajomstva = _nacitaj_streamlit_secrets()
    for nazov in nazvy:
        hodnota = _secrets_text(_secrets_polozka(tajomstva, nazov))
        if hodnota:
            return hodnota
    for sekcia_nazov in GCAL_SECRETS_SEKCIE:
        sekcia = _secrets_ako_dict(_secrets_polozka(tajomstva, sekcia_nazov))
        if not sekcia:
            continue
        for nazov in nazvy:
            hodnota = _secrets_text(sekcia.get(nazov))
            if hodnota:
                return hodnota
            kratky = nazov.split("_")[-1].lower()
            hodnota = _secrets_text(sekcia.get(kratky))
            if hodnota:
                return hodnota
    return ""


def _je_service_account(data: dict[str, Any] | None) -> bool:
    if not data:
        return False
    return bool(data.get("private_key") and data.get("client_email"))


def _token_z_hodnoty(hodnota: Any) -> dict[str, Any] | None:
    data = _secrets_ako_dict(hodnota)
    if not data:
        return None
    if data.get("refresh_token") or data.get("token") or _je_service_account(data) or data.get("private_key"):
        return data
    for vnoreny in (
        "gcal_service_account",
        "service_account",
        "gcal_token",
        "calendar_token",
        "token",
        "authorized_user",
        "google_oauth",
    ):
        vnorene = _secrets_ako_dict(data.get(vnoreny))
        if vnorene and (
            vnorene.get("refresh_token")
            or vnorene.get("token")
            or _je_service_account(vnorene)
            or vnorene.get("private_key")
        ):
            return vnorene
    return None


def _token_scopes(data: dict[str, Any] | None) -> list[str]:
    if not data:
        return []
    scopes = data.get("scopes") or data.get("scope") or []
    if isinstance(scopes, str):
        return [cast.strip() for cast in scopes.replace(",", " ").split() if cast.strip()]
    if isinstance(scopes, (list, tuple)):
        return [str(cast).strip() for cast in scopes if str(cast).strip()]
    return []


def _ma_calendar_scope(scopes: list[str]) -> bool:
    if not scopes:
        return False
    povolene = {s.lower() for s in POVOLENE_SCOPES}
    for scope in scopes:
        nizke = scope.lower()
        if nizke in povolene or nizke.endswith("/auth/calendar") or nizke.endswith("/auth/calendar.events"):
            return True
    return False


def _nacitaj_json_subor(cesta: str) -> dict[str, Any] | None:
    if not cesta or not os.path.isfile(cesta):
        return None
    try:
        with open(cesta, encoding="utf-8") as subor:
            data = json.load(subor)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    return _normalizuj_privatny_kluc(_plain_hodnota(data))


def _sa_kluc(kluc: str) -> bool:
    return str(kluc or "") in GCAL_SERVICE_ACCOUNT_KLUCE


def _vyhodnot_hodnotu(hodnota: Any, kluc: str) -> tuple[dict[str, Any] | None, str]:
    if not _hodnota_pritomna(hodnota):
        return None, ""
    data = _token_z_hodnoty(hodnota)
    if data:
        if _sa_kluc(kluc) and not _je_service_account(data) and not (data.get("refresh_token") or data.get("token")):
            return None, "gcal_sa_neuplne"
        return data, ""
    if isinstance(hodnota, str) and os.path.isfile(hodnota.strip()):
        data = _nacitaj_json_subor(hodnota.strip())
        if data:
            return data, ""
        return None, "gcal_sa_json_invalid" if _sa_kluc(kluc) else "gcal_token_json_invalid"
    vyzera_ako_json = isinstance(hodnota, str) and str(hodnota).strip().startswith("{")
    if _sa_kluc(kluc) or vyzera_ako_json:
        return None, "gcal_sa_json_invalid" if _sa_kluc(kluc) else "gcal_token_json_invalid"
    if isinstance(hodnota, dict) or hasattr(hodnota, "keys"):
        pola = set(_secrets_kluce(hodnota))
        if pola & {"private_key", "client_email", "refresh_token", "token", "type"}:
            return None, "gcal_sa_neuplne" if _sa_kluc(kluc) else "gcal_token_neuplny"
        return None, ""
    return None, ""


def _hladaj_v_secrets(zdroj: Any, kluce: tuple[str, ...], hlbka: int = 0) -> tuple[Any, str]:
    if zdroj is None or hlbka > 4:
        return None, ""
    for kluc in kluce:
        hodnota = _secrets_polozka(zdroj, kluc)
        if _hodnota_pritomna(hodnota):
            return hodnota, kluc
    if hlbka >= 4:
        return None, ""
    for nazov in _secrets_kluce(zdroj):
        dieta = _secrets_polozka(zdroj, nazov)
        if dieta is None or isinstance(dieta, (str, bytes, int, float, bool)):
            continue
        najdene, kluc = _hladaj_v_secrets(dieta, kluce, hlbka + 1)
        if _hodnota_pritomna(najdene):
            return najdene, kluc
    return None, ""


def _poverenia_zo_secrets() -> dict[str, Any]:
    tajomstva = _nacitaj_streamlit_secrets()
    if tajomstva is None:
        return {}
    hodnota, kluc = _hladaj_v_secrets(tajomstva, GCAL_SERVICE_ACCOUNT_KLUCE)
    if _hodnota_pritomna(hodnota):
        data, chyba = _vyhodnot_hodnotu(hodnota, kluc)
        if data:
            return {"data": data, "zdroj": "secrets", "kluc": kluc, "reason": ""}
        return {"data": None, "zdroj": "secrets", "kluc": kluc, "reason": chyba or "gcal_sa_json_invalid"}
    hodnota, kluc = _hladaj_v_secrets(tajomstva, GCAL_TOKEN_KLUCE)
    if _hodnota_pritomna(hodnota):
        data, chyba = _vyhodnot_hodnotu(hodnota, kluc)
        if data:
            return {"data": data, "zdroj": "secrets", "kluc": kluc, "reason": ""}
        if chyba:
            return {"data": None, "zdroj": "secrets", "kluc": kluc, "reason": chyba}
    for sekcia_nazov in GCAL_SECRETS_SEKCIE:
        sekcia = _secrets_polozka(tajomstva, sekcia_nazov)
        data = _token_z_hodnoty(sekcia)
        if data:
            return {"data": data, "zdroj": "secrets", "kluc": sekcia_nazov, "reason": ""}
    return {}


def _poverenia_z_env() -> dict[str, Any]:
    _nacitaj_lokalne_env()
    for kluc in GCAL_SERVICE_ACCOUNT_KLUCE + GCAL_TOKEN_KLUCE:
        hodnota = os.getenv(kluc)
        if not _hodnota_pritomna(hodnota):
            continue
        data, chyba = _vyhodnot_hodnotu(hodnota, kluc)
        if data:
            return {"data": data, "zdroj": "env", "kluc": kluc, "reason": ""}
        if chyba:
            return {"data": None, "zdroj": "env", "kluc": kluc, "reason": chyba}
    return {}


def _token_zo_secrets() -> dict[str, Any] | None:
    vys = _poverenia_zo_secrets()
    data = vys.get("data")
    return data if isinstance(data, dict) else None


def _token_z_env() -> dict[str, Any] | None:
    vys = _poverenia_z_env()
    data = vys.get("data")
    return data if isinstance(data, dict) else None


def gcal_token_cesty() -> list[str]:
    return [
        os.path.join(BASE_DIR, "gcal_token.json"),
        os.path.join(BASE_DIR, "token.json"),
        os.path.join(BASE_DIR, "credentials", "token.json"),
        os.path.join(BASE_DIR, "credentials", "gcal_token.json"),
    ]


def _token_zo_suboru() -> tuple[dict[str, Any] | None, str]:
    for cesta in gcal_token_cesty():
        data = _nacitaj_json_subor(cesta)
        if data and (data.get("refresh_token") or data.get("token") or data.get("private_key")):
            return data, os.path.basename(cesta)
    for rel in ("gcal_service_account.json", "service_account.json", os.path.join("credentials", "service_account.json")):
        data = _nacitaj_json_subor(os.path.join(BASE_DIR, rel))
        if data and data.get("private_key"):
            return data, os.path.basename(rel)
    return None, ""


GCAL_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
]



def nacitaj_gcal_poverenia():
    """Jednotny loader pre GCal poverenia (dict: data, zdroj, kluc, reason)."""
    def _empty(reason, zdroj=None, kluc=None):
        return {"data": None, "zdroj": zdroj, "kluc": kluc, "reason": reason}

    secrets_obj = {}
    if "_nacitaj_streamlit_secrets" in globals() and callable(globals()["_nacitaj_streamlit_secrets"]):
        try:
            secrets_obj = globals()["_nacitaj_streamlit_secrets"]() or {}
        except Exception:
            secrets_obj = {}
    else:
        try:
            import streamlit as st
            secrets_obj = st.secrets
        except Exception:
            secrets_obj = {}

    def _get_secret(mapping, key):
        if mapping is None:
            return None
        try:
            if hasattr(mapping, "get"):
                return mapping.get(key)
            return mapping[key]
        except Exception:
            return None

    def _to_dict(raw):
        if raw is None:
            return None
        if hasattr(raw, "to_dict"):
            try:
                raw = raw.to_dict()
            except Exception:
                pass
        if isinstance(raw, dict):
            d = dict(raw)
        elif isinstance(raw, str):
            s = raw.strip().strip('"').strip("'")
            if not s:
                return None
            d = None
            try:
                import json
                d = json.loads(s)
            except Exception:
                try:
                    import json
                    decoded = base64.b64decode(s).decode("utf-8")
                    d = json.loads(decoded)
                except Exception:
                    return None
            if not isinstance(d, dict):
                return None
        else:
            return None

        if "private_key" in d:
            d["private_key"] = _normalizuj_privatny_kluc(d.get("private_key"))
        return d

    sa_keys = (
        "gcal_service_account",
        "GCAL_SERVICE_ACCOUNT_JSON",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "ETIEN_GCAL_SERVICE_ACCOUNT_JSON",
        "GCAL_SERVICE_ACCOUNT_B64",
    )

    # 1. Secrets (vr?tane vnorenej [gcal])
    gcal_sec = _get_secret(secrets_obj, "gcal")
    for k in sa_keys:
        raw = _get_secret(secrets_obj, k)
        if raw is None and gcal_sec is not None:
            raw = _get_secret(gcal_sec, k)
        if raw is not None:
            parsed = _to_dict(raw)
            if isinstance(parsed, dict) and parsed.get("client_email") and parsed.get("private_key"):
                return {"data": parsed, "zdroj": "secrets", "kluc": k, "reason": None}
            return _empty("gcal_sa_json_invalid", "secrets", k)

    # 2. ENV
    for k in sa_keys:
        raw = os.environ.get(k)
        if raw:
            parsed = _to_dict(raw)
            if isinstance(parsed, dict) and parsed.get("client_email") and parsed.get("private_key"):
                return {"data": parsed, "zdroj": "env", "kluc": k, "reason": None}
            return _empty("gcal_sa_json_invalid", "env", k)

    return _empty("gcal_token_missing")


def nacitaj_gcal_token_data() -> tuple[dict[str, Any] | None, str]:
    """Spätná kompatibilita. Používa jednotné nacitaj_gcal_poverenia()."""
    vys = nacitaj_gcal_poverenia()
    data = vys.get("data")
    return (data if isinstance(data, dict) else None), str(vys.get("zdroj") or "")


def nacitaj_calendar_id() -> str:
    return _env_text(*GCAL_CALENDAR_ID_KLUCE)


def _kniznice_dostupne() -> bool:
    try:
        from google.oauth2 import service_account  # noqa: F401
        from google.oauth2.credentials import Credentials  # noqa: F401
        from googleapiclient.discovery import build  # noqa: F401

        return True
    except Exception:
        return False


def nacitaj_gcal_stav() -> dict[str, Any]:
    """Stav pripojenia bez tajomstiev."""
    poverenia = nacitaj_gcal_poverenia()
    data = poverenia.get("data") if isinstance(poverenia.get("data"), dict) else None
    zdroj = str(poverenia.get("zdroj") or "")
    scopes = _token_scopes(data)
    calendar_id = nacitaj_calendar_id()
    token_ok = bool(data)
    service_account = _je_service_account(data)
    scope_ok = service_account or _ma_calendar_scope(scopes)
    kniznice = _kniznice_dostupne()
    calendar_id_ok = bool(calendar_id)
    pripravene = bool(kniznice and token_ok and scope_ok and calendar_id_ok)
    dovod = ""
    reason = ""
    if not kniznice:
        reason = "gcal_libs_missing"
        dovod = "Chýbajú knižnice google-api-python-client / google-auth."
    elif not token_ok:
        reason = str(poverenia.get("reason") or "gcal_token_missing")
        if reason == "gcal_sa_json_invalid":
            dovod = "Service Account JSON sa nepodarilo naparsovať."
        elif reason == "gcal_sa_neuplne":
            dovod = "Service Account JSON nemá private_key alebo client_email."
        elif reason == "gcal_token_json_invalid":
            dovod = "Token JSON sa nepodarilo naparsovať."
        elif reason == "gcal_token_neuplny":
            dovod = "Token JSON nemá refresh_token ani token."
        else:
            reason = "gcal_token_missing"
            dovod = "Chýba token alebo service account pre Google Kalendár."
    elif not scope_ok:
        reason = "gcal_scope_missing"
        dovod = "Token nemá scope Google Kalendára (calendar alebo calendar.events)."
    elif not calendar_id_ok:
        reason = "calendar_id_missing"
        dovod = "Chýba calendar_id. Nastavte GCAL_CALENDAR_ID alebo calendar_id (môže byť primary)."
    return {
        "pripravene": pripravene,
        "kniznice": kniznice,
        "token_nastaveny": token_ok,
        "scope_ok": scope_ok,
        "calendar_id_nastaveny": calendar_id_ok,
        "zdroj": zdroj,
        "kluc": str(poverenia.get("kluc") or ""),
        "reason": reason,
        "dovod": dovod,
    }


def _vysledok(
    *,
    ok: bool,
    zapisane: bool,
    reason: str = "",
    dovod: str = "",
    status: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = {
        "ok": ok,
        "zapisane_do_kalendara": zapisane,
        "reason": reason,
        "dovod": dovod,
        "status": status or ("ZAPISANE" if zapisane else "NEZAPISANE_DO_KALENDARA"),
        "message": dovod,
        "outbox": False,
    }
    if extra:
        data.update(extra)
    return data


def _timezone(krajina: str) -> ZoneInfo:
    kod = str(krajina or "").upper()
    if any(znak in kod for znak in ("ČR", "CZ", "PRAHA", "BRNO")):
        return ZoneInfo("Europe/Prague")
    return ZoneInfo("Europe/Bratislava")


def _iso_cas(datum: str, cas: str, krajina: str) -> str:
    d_iso = str(datum or "")[:10]
    hhmm = str(cas or "09:00")[:5]
    try:
        start = datetime.strptime(f"{d_iso} {hhmm}", "%Y-%m-%d %H:%M")
    except ValueError:
        start = datetime.now().replace(second=0, microsecond=0)
    return start.replace(tzinfo=_timezone(krajina)).isoformat()


def _telo_udalosti(payload: dict[str, Any]) -> dict[str, Any]:
    datum = str(payload.get("datum") or payload.get("datum_akcie") or payload.get("datum_vyjazdu") or "")[:10]
    zaciatok = str(payload.get("cas") or payload.get("cas_od") or payload.get("cas_vyjazdu") or "09:00")[:5]
    koniec = str(payload.get("koniec") or payload.get("cas_do") or payload.get("cas_koniec") or "")[:5]
    if not koniec:
        try:
            hodiny = float(str(payload.get("hodiny") or payload.get("hodiny_sluzby") or 0).replace(",", "."))
        except (TypeError, ValueError):
            hodiny = 0.0
        try:
            start = datetime.strptime(f"{datum} {zaciatok}", "%Y-%m-%d %H:%M")
            koniec = (start + timedelta(hours=hodiny if hodiny > 0 else 1.0)).strftime("%H:%M")
        except ValueError:
            koniec = "15:00"
    sluzba = str(payload.get("sluzba") or payload.get("sluzby") or payload.get("typ_sluzby") or "Výjazd").strip()
    org = str(payload.get("org") or payload.get("partner") or payload.get("organizacia") or "").strip()
    miesto = str(payload.get("miesto") or payload.get("lokalita") or org).strip()
    krajina = str(payload.get("krajina") or "SR")
    nazov = " – ".join(cast for cast in (sluzba, org) if cast) or "Etien výjazd"
    popis_casti = [
        f"Dátum: {datum}",
        f"Čas: {zaciatok}–{koniec}",
        f"Miesto: {miesto}" if miesto else "",
        f"Zdroj: dopyt #{payload.get('dopyt_id')}" if payload.get("dopyt_id") else "",
        f"Zdroj: výjazd #{payload.get('vyjazd_id')}" if payload.get("vyjazd_id") else "",
    ]
    return {
        "summary": nazov,
        "location": miesto,
        "description": "\n".join(cast for cast in popis_casti if cast),
        "start": {"dateTime": _iso_cas(datum, zaciatok, krajina), "timeZone": str(_timezone(krajina))},
        "end": {"dateTime": _iso_cas(datum, koniec, krajina), "timeZone": str(_timezone(krajina))},
    }


def _credentials_z_dat(data: dict[str, Any]) -> Any:
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account
    from google.oauth2.credentials import Credentials

    if _je_service_account(data):
        info = _normalizuj_privatny_kluc(_plain_hodnota(data))
        return service_account.Credentials.from_service_account_info(info, scopes=[CALENDAR_SCOPE])
    creds = Credentials.from_authorized_user_info(data, scopes=list(POVOLENE_SCOPES))
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as _ref_exc:
            print("GCAL_REFRESH_FAILED:", type(_ref_exc).__name__)
            return None
    return creds


def _priamy_api_zapis(calendar_id: str, telo: dict[str, Any], token_data: dict[str, Any]) -> dict[str, Any]:
    from googleapiclient.discovery import build

    creds = _credentials_z_dat(token_data)
    if creds is None or not getattr(creds, "valid", False):
        return _vysledok(
            ok=False,
            zapisane=False,
            reason="gcal_auth_invalid",
            dovod="Google Kalendár: poverenia nie sú platné.",
        )
    service = build("calendar", "v3", credentials=creds, cache_discovery=False)
    event = service.events().insert(calendarId=calendar_id, body=telo).execute()
    event_id = str((event or {}).get("id") or "").strip()
    html_link = str((event or {}).get("htmlLink") or "").strip()
    if not event_id:
        return _vysledok(
            ok=False,
            zapisane=False,
            reason="gcal_api_empty_id",
            dovod="Google Calendar API nevrátilo ID udalosti.",
        )
    return _vysledok(
        ok=True,
        zapisane=True,
        status="ZAPISANE",
        dovod="Udalosť bola zapísaná do Google Kalendára.",
        extra={"gcal_event_id": event_id, "gcal_url": html_link, "calendar_id": calendar_id},
    )


def _uloz_vazbu(
    *,
    dopyt_id: int | None,
    vyjazd_id: int | None,
    event_id: str,
    calendar_id: str,
    payload: dict[str, Any],
    gcal_url: str,
    db_path: str | None = None,
) -> None:
    sqlite3 = __import__("sqlite3")
    try:
        if db_path:
            conn = sqlite3.connect(db_path)
        else:
            from databaze import get_connection

            conn = get_connection()
        try:
            if dopyt_id:
                try:
                    conn.execute(
                        "UPDATE dopyty SET gcal_event_id = ?, gcal_url = ? WHERE id = ?",
                        (event_id, gcal_url, int(dopyt_id)),
                    )
                except Exception:
                    pass
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS gcal_vazby (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_key TEXT UNIQUE,
                    gcal_event_id TEXT,
                    calendar_id TEXT,
                    zdroj_modul TEXT,
                    zdroj_id INTEGER,
                    organizacia TEXT,
                    sluzba TEXT,
                    datum_akcie TEXT,
                    zaciatok_cas TEXT,
                    koniec_cas TEXT,
                    miesto TEXT,
                    krajina TEXT,
                    sync_stav TEXT,
                    aktualizovane TEXT
                )
                """
            )
            zdroj_id = int(dopyt_id or vyjazd_id or 0)
            zdroj_modul = "dopyt" if dopyt_id else "vyjazd"
            dedup = f"{zdroj_modul}:{zdroj_id}:{payload.get('datum') or payload.get('datum_akcie') or ''}"
            cur.execute(
                """
                INSERT INTO gcal_vazby (
                    dedup_key, gcal_event_id, calendar_id, zdroj_modul, zdroj_id,
                    organizacia, sluzba, datum_akcie, zaciatok_cas, koniec_cas,
                    miesto, krajina, sync_stav, aktualizovane
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dedup_key) DO UPDATE SET
                    gcal_event_id = excluded.gcal_event_id,
                    calendar_id = excluded.calendar_id,
                    sync_stav = excluded.sync_stav,
                    aktualizovane = excluded.aktualizovane
                """,
                (
                    dedup,
                    event_id,
                    calendar_id,
                    zdroj_modul,
                    zdroj_id,
                    str(payload.get("org") or payload.get("partner") or ""),
                    str(payload.get("sluzba") or payload.get("sluzby") or ""),
                    str(payload.get("datum") or payload.get("datum_akcie") or payload.get("datum_vyjazdu") or ""),
                    str(payload.get("cas") or payload.get("cas_od") or payload.get("cas_vyjazdu") or ""),
                    str(payload.get("koniec") or payload.get("cas_do") or payload.get("cas_koniec") or ""),
                    str(payload.get("miesto") or payload.get("lokalita") or ""),
                    str(payload.get("krajina") or "SR"),
                    "ZAPISANE",
                    datetime.now().strftime("%Y-%m-%d %H:%M"),
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def zapis_udalost(
    payload: dict[str, Any] | None,
    *,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
    calendar_id: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Priamy zápis. Náhľad a dry-run nič nezapisujú. Outbox sa nepoužíva."""
    global _TEST_VOLANIA
    data = payload if isinstance(payload, dict) else {}
    if dry_run is not False:
        return _vysledok(
            ok=True,
            zapisane=False,
            reason="dry_run",
            status="DRY_RUN",
            dovod="Náhľad je read-only. Kalendár sa nezapisuje.",
        )
    if schvalene_clovekom is not True:
        return _vysledok(
            ok=False,
            zapisane=False,
            reason="chyba_potvrdenie",
            dovod="Zápis do kalendára vyžaduje výslovné uloženie človekom.",
        )

    ciel_calendar_id = str(calendar_id if calendar_id is not None else nacitaj_calendar_id()).strip()
    stav = nacitaj_gcal_stav()
    if calendar_id is not None and not ciel_calendar_id:
        return _vysledok(
            ok=False,
            zapisane=False,
            reason="calendar_id_missing",
            dovod="Chýba calendar_id. Nastavte GCAL_CALENDAR_ID alebo calendar_id (môže byť primary).",
        )
    if not ciel_calendar_id:
        return _vysledok(
            ok=False,
            zapisane=False,
            reason="calendar_id_missing",
            dovod="NEZAPÍSANÉ DO KALENDÁRA: calendar_id_missing. Chýba GCAL_CALENDAR_ID / calendar_id.",
        )
    if not stav.get("token_nastaveny"):
        reason = str(stav.get("reason") or "gcal_token_missing")
        return _vysledok(
            ok=False,
            zapisane=False,
            reason=reason,
            dovod=f"NEZAPÍSANÉ DO KALENDÁRA: {reason}. {stav.get('dovod') or 'Chýba token alebo service account.'}",
        )
    if not stav.get("scope_ok"):
        return _vysledok(
            ok=False,
            zapisane=False,
            reason="gcal_scope_missing",
            dovod="NEZAPÍSANÉ DO KALENDÁRA: gcal_scope_missing. Token nemá calendar scope.",
        )
    if not stav.get("kniznice") and _TEST_ZAPISOVAC is None:
        return _vysledok(
            ok=False,
            zapisane=False,
            reason="gcal_libs_missing",
            dovod="NEZAPÍSANÉ DO KALENDÁRA: gcal_libs_missing.",
        )

    telo = _telo_udalosti(data)
    try:
        if _TEST_ZAPISOVAC is not None:
            _TEST_VOLANIA += 1
            api_vysledok = _TEST_ZAPISOVAC({"calendar_id": ciel_calendar_id, "body": telo, "payload": data}) or {}
        else:
            poverenia = nacitaj_gcal_poverenia()
            token_data = poverenia.get("data") if isinstance(poverenia.get("data"), dict) else {}
            api_vysledok = _priamy_api_zapis(ciel_calendar_id, telo, token_data)
    except Exception as exc:
        return _vysledok(
            ok=False,
            zapisane=False,
            reason = "gcal_forbidden" if getattr(getattr(err, "resp", None), "status", None) == 403 else ("gcal_not_found" if getattr(getattr(err, "resp", None), "status", None) == 404 else "gcal_api_error"),
            dovod=f"NEZAPÍSANÉ DO KALENDÁRA: gcal_api_error ({type(exc).__name__}).",
        )

    if not api_vysledok.get("ok") and not api_vysledok.get("zapisane_do_kalendara") and not api_vysledok.get("id"):
        reason = str(api_vysledok.get("reason") or "gcal_api_error")
        dovod = str(api_vysledok.get("dovod") or api_vysledok.get("message") or "")
        return _vysledok(
            ok=False,
            zapisane=False,
            reason=reason,
            dovod=dovod or f"NEZAPÍSANÉ DO KALENDÁRA: {reason}.",
        )

    event_id = str(api_vysledok.get("gcal_event_id") or api_vysledok.get("id") or "").strip()
    gcal_url = str(api_vysledok.get("gcal_url") or api_vysledok.get("htmlLink") or "").strip()
    if not event_id:
        return _vysledok(
            ok=False,
            zapisane=False,
            reason="gcal_api_empty_id",
            dovod="NEZAPÍSANÉ DO KALENDÁRA: gcal_api_empty_id.",
        )
    _uloz_vazbu(
        dopyt_id=int(data["dopyt_id"]) if data.get("dopyt_id") else None,
        vyjazd_id=int(data["vyjazd_id"]) if data.get("vyjazd_id") else None,
        event_id=event_id,
        calendar_id=ciel_calendar_id,
        payload=data,
        gcal_url=gcal_url,
        db_path=db_path,
    )
    return _vysledok(
        ok=True,
        zapisane=True,
        status="ZAPISANE",
        dovod="Udalosť bola zapísaná do Google Kalendára.",
        extra={"gcal_event_id": event_id, "gcal_url": gcal_url, "calendar_id": ciel_calendar_id},
    )

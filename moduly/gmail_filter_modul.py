# Gmail jedna záložka: in:inbox -label:Etien/Spracované + vylúčenie zjavného šumu
# Ostré čítanie dopytov. Nič sa neodosiela, štítok sa neprideľuje bez potvrdenia.
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import unicodedata
from datetime import date
from typing import Any, Protocol

from moduly.citlivost_modul import priprav_text_na_spracovanie

GMAIL_QUERY = (
    "in:inbox -label:Etien/Spracované -label:Etien/Fakturacia -label:Etien/Citlive "
    "-category:promotions -category:social -category:forums -from:noreply"
)
LABEL_SPRACOVANE = "Etien/Spracované"
LABEL_FAKTURACIA = "Etien/Fakturacia"
LABEL_CITLIVE = "Etien/Citlive"
POVOLENE_STITKY = (LABEL_SPRACOVANE, LABEL_FAKTURACIA, LABEL_CITLIVE)
VETVA_DOPYT = "dopyt"
VETVA_FAKTURACIA = "fakturacia"
VETVA_CITLIVE = "citlive"
VETVA_MIMO = "mimo"
CITLIVE_UPOZORNENIE = (
    "Citlivý obsah vyžaduje ručné spracovanie mimo AI. "
    "Nič sa neodosiela a cloud sa nevolá."
)
PRAZDNA_SCHRANKA = "V schránke nie je nový relevantný e-mail."
GMAIL_NEPRIPOJENY = "Gmail nie je pripojený."
GMAIL_TOKEN_EXPIROVANY = "Gmail token vypršal. Postup je v Systém & Diagnostika."
GMAIL_TOKEN_URI = "https://oauth2.googleapis.com/token"
_SECRETS_TOKEN_KLUCE = (
    "gmail_token",
    "GMAIL_TOKEN_JSON",
    "ETIEN_GMAIL_TOKEN_JSON",
    "gmail",
    "google_oauth",
)
_SECRETS_CREDENTIALS_KLUCE = (
    "google_oauth",
    "gmail_credentials",
    "GMAIL_CREDENTIALS_JSON",
    "ETIEN_GMAIL_CREDENTIALS_JSON",
    "credentials",
    "gmail",
)
_GMAIL_CREDS_PAMAT: dict[str, Any] = {}
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(BASE_DIR, ".env")

_GMAIL_SCOPE_VZORY = (
    "googleapis.com/auth/gmail",
    "mail.google.com",
)
_ENV_TOKEN_KLUCE = (
    "ETIEN_GMAIL_TOKEN_JSON",
    "GMAIL_TOKEN_JSON",
    "GMAIL_TOKEN",
)
_ENV_CREDENTIALS_KLUCE = (
    "ETIEN_GMAIL_CREDENTIALS_JSON",
    "GMAIL_CREDENTIALS_JSON",
    "GMAIL_CREDENTIALS",
)

_NEWSLETTER_VZORY = (
    "newsletter",
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "mailer-daemon",
    "notifications@",
    "notification@",
    "unsubscribe",
)
_PODPIS_ODDELOVAC = re.compile(r"\n-- \n|\nS pozdravom|\nS pozdravem|\nBest regards", re.I)
_EMAIL_VZOR = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)
DOVOD_NABOR = "šum: nábor"
DOVOD_ESHOP = "šum: e-shop"
DOVOD_MARKETING = "šum: marketing"
DOVOD_VLASTNY_TEST = "šum: vlastný test"
DOVOD_BEZ_DOPYTU = "šum: bez dopytu"
_NABOR_VZORY = (
    "hiring",
    "contractor",
    "recruiter",
    "recruitment",
    "nábor",
    "nabor",
    "pracovná ponuka",
    "pracovna ponuka",
    "job offer",
    "monisaenterprise.com",
)
_ESHOP_VZORY = (
    "alza.sk",
    "alza.cz",
    "zásielka",
    "zasielka",
    "doprava zdarma",
    "sledovanie zásielky",
    "sledovanie zasielky",
    "reklamáci",
    "reklamaci",
)
_FAKTURACIA_VZORY = (
    "faktúr",
    "faktur",
    "invoice",
    "výzva na úhradu",
    "vyzva na uhradu",
    "úhrad",
    "uhrad",
    "účtenk",
    "uctenk",
    "stripe",
    "websupport",
    "csas",
    "hosting",
)
_CITLIVE_NAVYSE = (
    "liek",
    "recept",
    "diagnóz",
    "diagnoz",
    "lekársk",
    "lekarsk",
    "zdravotn",
)
_INSTITUCNE_VZORY = (
    "cdr",
    "dss",
    "škola",
    "skola",
    "úrad",
    "urad",
    "centrum",
    "inštitút",
    "institut",
    "rodina",
)
_MARKETING_VZORY = (
    "vianoce",
    "vianoc",
    "šťastný nový rok",
    "stastny novy rok",
    "šťastné a veselé",
    "stastne a vesele",
    "newsletter",
    "unsubscribe",
    "odhlásiť",
    "odhlasit",
    "marketing",
    "akciová ponuka",
    "akciova ponuka",
)
_SLUZBA_VZORY = (
    "superviz",
    "metasuperv",
    "konzult",
    "kriz",
    "intervenc",
    "low arousal",
    "lowarousal",
    "vzdelav",
    "trening",
    "skolen",
    "seminar",
    "vycvik",
    "vikendov",
    "pobyt",
    "kouc",
    "psychosoci",
    "poradenstv",
    "kurz",
    "hodin",
)
_ZAMER_VZORY = (
    "spoluprac",
    "poziadav",
    "ziadost",
    "ziadam",
    "objednav",
    "ponuk",
    "navrh",
    "prosim",
    "prosime",
    "potrebuj",
    "hladame",
    "hladam",
    "zaujem",
    "termin",
    "rezerv",
    "dopyt",
)


class GmailKlient(Protocol):
    def vyhladaj(self, query: str) -> list[dict[str, Any]]:
        ...

    def zoznam_stitkov(self) -> list[str]:
        ...

    def vytvor_stitok(self, nazov: str) -> None:
        ...

    def pridaj_stitok(self, message_id: str, nazov: str) -> None:
        ...


def _env_hodnota(*nazvy: str) -> str:
    """Číta voliteľnú premennú z prostredia alebo lokálneho .env. Hodnotu neloguje."""
    for nazov in nazvy:
        hodnota = str(os.environ.get(nazov) or "").strip()
        if hodnota:
            return hodnota
    if not os.path.isfile(ENV_PATH):
        return ""
    try:
        with open(ENV_PATH, encoding="utf-8-sig") as subor:
            riadky = subor.readlines()
    except OSError:
        return ""
    hladane = {nazov for nazov in nazvy}
    for riadok in riadky:
        text = riadok.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        kluc, hodnota = text.split("=", 1)
        if kluc.strip() in hladane:
            return hodnota.strip().strip("'").strip('"')
    return ""


def _absolutna_cesta(cesta: str) -> str:
    text = str(cesta or "").strip()
    if not text:
        return ""
    if os.path.isabs(text):
        return text
    return os.path.join(BASE_DIR, text)


def _nacitaj_json_subor(cesta: str) -> dict[str, Any] | None:
    if not cesta or not os.path.isfile(cesta):
        return None
    try:
        with open(cesta, encoding="utf-8") as subor:
            data = json.load(subor)
    except (OSError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _token_scopes(data: dict[str, Any] | None) -> list[str]:
    raw = (data or {}).get("scopes")
    if isinstance(raw, str):
        return [cast.strip() for cast in raw.replace(",", " ").split() if cast.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(cast).strip() for cast in raw if str(cast).strip()]
    return []


def _ma_gmail_scope(scopes: list[str]) -> bool:
    for scope in scopes:
        nizke = scope.lower()
        if any(vzor in nizke for vzor in _GMAIL_SCOPE_VZORY):
            return True
    return False


def gmail_secrets_hladane_kluce() -> dict[str, tuple[str, ...]]:
    """Presné kľúče, ktoré Gmail hľadá v st.secrets. Bez hodnôt tajomstiev."""
    return {
        "token": _SECRETS_TOKEN_KLUCE,
        "credentials": _SECRETS_CREDENTIALS_KLUCE,
    }


def _secrets_ako_dict(hodnota: Any) -> dict[str, Any] | None:
    if hodnota is None:
        return None
    if isinstance(hodnota, dict):
        return {str(kluc): hodnota[kluc] for kluc in hodnota}
    if isinstance(hodnota, str):
        text = hodnota.strip()
        if not text:
            return None
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    try:
        data = dict(hodnota)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return {str(kluc): data[kluc] for kluc in data}


def _nacitaj_streamlit_secrets() -> Any:
    try:
        import streamlit as st

        return st.secrets
    except Exception:
        return None


def _secrets_polozka(kluce: tuple[str, ...]) -> Any:
    tajomstva = _nacitaj_streamlit_secrets()
    if tajomstva is None:
        return None
    for kluc in kluce:
        try:
            if kluc in tajomstva:
                return tajomstva[kluc]
        except Exception:
            continue
    return None


def _token_z_hodnoty(hodnota: Any) -> dict[str, Any] | None:
    data = _secrets_ako_dict(hodnota)
    if not data:
        return None
    if data.get("refresh_token") or data.get("token"):
        return data
    for vnoreny in ("gmail_token", "token", "authorized_user", "google_oauth"):
        vnorene = _secrets_ako_dict(data.get(vnoreny))
        if vnorene and (vnorene.get("refresh_token") or vnorene.get("token")):
            return vnorene
    return None


def _credentials_z_hodnoty(hodnota: Any) -> dict[str, Any] | None:
    data = _secrets_ako_dict(hodnota)
    if not data:
        return None
    if isinstance(data.get("installed"), dict) or isinstance(data.get("web"), dict):
        return data
    if data.get("client_id") and data.get("client_secret") and not (data.get("refresh_token") or data.get("token")):
        return {"installed": {"client_id": data.get("client_id"), "client_secret": data.get("client_secret")}}
    for vnoreny in ("credentials", "google_oauth", "installed", "web"):
        vnorene = _secrets_ako_dict(data.get(vnoreny))
        if not vnorene:
            continue
        if isinstance(vnorene.get("installed"), dict) or isinstance(vnorene.get("web"), dict):
            return vnorene
        if vnorene.get("client_id") and vnorene.get("client_secret"):
            return {"installed": vnorene}
    return None


def je_platny_gmail_oauth_token_data(data: dict[str, Any] | None, *, vyzaduj_gmail_scope: bool = True) -> bool:
    """Overí authorized-user JSON. Calendar token bez Gmail scope neprejde."""
    if not data:
        return False
    if not (data.get("refresh_token") or data.get("token")):
        return False
    scopes = _token_scopes(data)
    if _ma_gmail_scope(scopes):
        return True
    if scopes:
        return False
    return not vyzaduj_gmail_scope


def je_platny_gmail_oauth_token(cesta: str, *, vyzaduj_gmail_scope: bool = True) -> bool:
    """Overí authorized-user JSON. Calendar token.json bez Gmail scope neprejde."""
    return je_platny_gmail_oauth_token_data(
        _nacitaj_json_subor(cesta),
        vyzaduj_gmail_scope=vyzaduj_gmail_scope,
    )


def _secrets_hodnoty(kluce: tuple[str, ...]) -> list[Any]:
    tajomstva = _nacitaj_streamlit_secrets()
    if tajomstva is None:
        return []
    hodnoty: list[Any] = []
    for kluc in kluce:
        try:
            if kluc in tajomstva:
                hodnoty.append(tajomstva[kluc])
        except Exception:
            continue
    return hodnoty


def gmail_token_zo_secrets() -> dict[str, Any] | None:
    for hodnota in _secrets_hodnoty(_SECRETS_TOKEN_KLUCE):
        data = _token_z_hodnoty(hodnota)
        if je_platny_gmail_oauth_token_data(data, vyzaduj_gmail_scope=False):
            return data
    return None


def gmail_credentials_zo_secrets() -> dict[str, Any] | None:
    for hodnota in _secrets_hodnoty(_SECRETS_CREDENTIALS_KLUCE):
        data = _credentials_z_hodnoty(hodnota)
        if data:
            return data
    return None


def je_platny_oauth_klient(cesta: str) -> bool:
    data = _nacitaj_json_subor(cesta)
    if not data:
        return False
    blok = data.get("installed") if isinstance(data.get("installed"), dict) else data.get("web")
    if not isinstance(blok, dict):
        return False
    return bool(str(blok.get("client_id") or "").strip())


def gmail_token_cesty() -> list[str]:
    cesty: list[str] = []
    env_cesta = _absolutna_cesta(_env_hodnota(*_ENV_TOKEN_KLUCE))
    if env_cesta:
        cesty.append(env_cesta)
    cesty.extend(
        [
            os.path.join(BASE_DIR, "gmail_token.json"),
            os.path.join(BASE_DIR, "token_gmail.json"),
            os.path.join(BASE_DIR, "credentials", "gmail_token.json"),
            os.path.join(BASE_DIR, "token.json"),
        ]
    )
    videne: set[str] = set()
    unikatne: list[str] = []
    for cesta in cesty:
        kluc = os.path.normcase(os.path.abspath(cesta))
        if kluc in videne:
            continue
        videne.add(kluc)
        unikatne.append(cesta)
    return unikatne


def gmail_credentials_cesty() -> list[str]:
    cesty: list[str] = []
    env_cesta = _absolutna_cesta(_env_hodnota(*_ENV_CREDENTIALS_KLUCE))
    if env_cesta:
        cesty.append(env_cesta)
    cesty.extend(
        [
            os.path.join(BASE_DIR, "credentials.json"),
            os.path.join(BASE_DIR, "credentials", "credentials.json"),
            os.path.join(BASE_DIR, "moduly", "credentials.json"),
        ]
    )
    videne: set[str] = set()
    unikatne: list[str] = []
    for cesta in cesty:
        kluc = os.path.normcase(os.path.abspath(cesta))
        if kluc in videne:
            continue
        videne.add(kluc)
        unikatne.append(cesta)
    return unikatne


def najdi_gmail_token() -> str:
    for cesta in gmail_token_cesty():
        je_token_json = os.path.normcase(os.path.basename(cesta)) == os.path.normcase("token.json")
        # token.json je GCal fallback: Gmail len pri explicitnom Gmail scope.
        if je_platny_gmail_oauth_token(cesta, vyzaduj_gmail_scope=je_token_json):
            return cesta
    return ""


def najdi_gmail_credentials() -> str:
    for cesta in gmail_credentials_cesty():
        if je_platny_oauth_klient(cesta):
            return cesta
    return ""


def nacitaj_gmail_token_data() -> dict[str, Any] | None:
    """Najprv st.secrets, potom lokálne súbory. Tajomstvá sa nezapisujú na disk."""
    secrets_data = gmail_token_zo_secrets()
    if secrets_data:
        return secrets_data
    cesta = najdi_gmail_token()
    return _nacitaj_json_subor(cesta) if cesta else None


def nacitaj_gmail_credentials_data() -> dict[str, Any] | None:
    secrets_data = gmail_credentials_zo_secrets()
    if secrets_data:
        return secrets_data
    cesta = najdi_gmail_credentials()
    return _nacitaj_json_subor(cesta) if cesta else None


def gmail_je_pripojeny() -> bool:
    return bool(nacitaj_gmail_token_data())


def _expiry_uz_preslo(data: dict[str, Any] | None) -> bool:
    expiry = (data or {}).get("expiry")
    if expiry is None or expiry == "":
        return False
    try:
        from datetime import datetime, timezone

        if hasattr(expiry, "isoformat") and not isinstance(expiry, str):
            koniec = expiry
            if getattr(koniec, "tzinfo", None) is None:
                koniec = koniec.replace(tzinfo=timezone.utc)
        else:
            koniec = datetime.fromisoformat(str(expiry).strip().replace("Z", "+00:00"))
            if koniec.tzinfo is None:
                koniec = koniec.replace(tzinfo=timezone.utc)
        return koniec <= datetime.now(timezone.utc)
    except Exception:
        return False


def gmail_stav_pripojenia() -> dict[str, Any]:
    """Stručný stav bez tajomstiev. Vhodné pre UI a diagnostiku."""
    data = nacitaj_gmail_token_data()
    if not data:
        return {
            "pripojeny": False,
            "zdroj": "",
            "stav": "chyba",
            "sprava": GMAIL_NEPRIPOJENY,
        }
    zdroj = "secrets" if gmail_token_zo_secrets() else "subor"
    if _expiry_uz_preslo(data) and not data.get("refresh_token"):
        return {
            "pripojeny": False,
            "zdroj": zdroj,
            "stav": "expirovany",
            "sprava": GMAIL_TOKEN_EXPIROVANY,
        }
    return {
        "pripojeny": True,
        "zdroj": zdroj,
        "stav": "ok",
        "sprava": "Gmail je pripojený.",
    }


def _je_gmail_auth_chyba(chyba: BaseException) -> bool:
    text = str(chyba or "").lower()
    return any(
        vzor in text
        for vzor in (
            "invalid_grant",
            "expired",
            "unauthorized",
            "invalid credentials",
            "token has been expired",
            "refresh",
        )
    )


def _hash_id(hodnota: Any) -> str:
    return hashlib.sha256(str(hodnota or "").encode("utf-8")).hexdigest()[:12]


def _bezpecny_text(hodnota: Any) -> str:
    return str(hodnota or "").strip()


def _bez_diakritiky(text: Any) -> str:
    rozlozeny = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(znak for znak in rozlozeny if not unicodedata.combining(znak)).lower()


def _obsahuje_kmen(text: Any, kmene: tuple[str, ...]) -> bool:
    nizke = _bez_diakritiky(text)
    return any(_bez_diakritiky(kmen) in nizke for kmen in kmene if str(kmen or "").strip())


def _odstran_podpis(text: str) -> str:
    cast = _PODPIS_ODDELOVAC.split(str(text or ""), maxsplit=1)[0]
    return cast.strip()


def _spoj_spravu(sprava: dict[str, Any] | None) -> str:
    data = sprava if isinstance(sprava, dict) else {}
    headers = data.get("headers") if isinstance(data.get("headers"), dict) else {}
    return " ".join(
        [
            _bezpecny_text(data.get("odosielatel")),
            _bezpecny_text(data.get("predmet")),
            _bezpecny_text(data.get("text")),
            _bezpecny_text(headers.get("From")),
            _bezpecny_text(headers.get("Subject")),
            _bezpecny_text(headers.get("List-Unsubscribe")),
            _bezpecny_text(headers.get("Precedence")),
            _bezpecny_text(headers.get("Auto-Submitted")),
        ]
    ).lower()


def _emaily_z_textu(text: str) -> set[str]:
    return {najdeny.group(0).lower() for najdeny in _EMAIL_VZOR.finditer(str(text or ""))}


def _vlastne_ucty() -> set[str]:
    ucty: set[str] = set()
    for kluc in (
        "ETIEN_SMTP_FROM",
        "SMTP_FROM",
        "ETIEN_SMTP_USER",
        "SMTP_USER",
        "ETIEN_IMAP_USER",
        "EMAIL_USER",
        "ETIEN_GMAIL_UCET",
    ):
        ucty.update(_emaily_z_textu(_env_hodnota(kluc)))
    return ucty


def _ma_jasny_dopyt_sluzby(text: str) -> bool:
    return _obsahuje_kmen(text, _SLUZBA_VZORY)


def _ma_zamer_dopytu(text: str) -> bool:
    return _obsahuje_kmen(text, _ZAMER_VZORY)


def _ma_kontext_institucie(text: str) -> bool:
    return _obsahuje_kmen(text, _INSTITUCNE_VZORY)


def _ma_kontext_dopytu(sprava: dict[str, Any] | None) -> bool:
    spoj = _spoj_spravu(sprava)
    if _ma_jasny_dopyt_sluzby(spoj):
        return True
    return _ma_zamer_dopytu(spoj) and _ma_kontext_institucie(spoj)


def je_citliva_sprava(sprava: dict[str, Any] | None) -> bool:
    data = sprava if isinstance(sprava, dict) else {}
    predmet = _bezpecny_text(data.get("predmet"))
    telo = _odstran_podpis(_bezpecny_text(data.get("text")))
    odosielatel = _bezpecny_text(data.get("odosielatel") or data.get("institucia"))
    kontrola = priprav_text_na_spracovanie(f"{odosielatel}\n{predmet}\n{telo}")
    if not kontrola.get("povolene"):
        return True
    spoj = f"{odosielatel}\n{predmet}\n{telo}"
    return _obsahuje_kmen(spoj, _CITLIVE_NAVYSE)


def je_fakturacia_sprava(sprava: dict[str, Any] | None) -> bool:
    return _obsahuje_kmen(_spoj_spravu(sprava), _FAKTURACIA_VZORY)


def zarad_vetvu(sprava: dict[str, Any] | None) -> tuple[str, str]:
    """Pred extrakciou: citlivé, fakturácia, mimo dopytov, alebo dopyt."""
    if je_citliva_sprava(sprava):
        return VETVA_CITLIVE, "citlivé"
    if je_fakturacia_sprava(sprava):
        return VETVA_FAKTURACIA, "fakturácia"
    dovod = dovod_mimo_dopytov(sprava)
    if dovod:
        return VETVA_MIMO, dovod
    if _ma_kontext_dopytu(sprava):
        return VETVA_DOPYT, ""
    return VETVA_MIMO, DOVOD_BEZ_DOPYTU


def _je_vlastny_odosielatel(sprava: dict[str, Any] | None) -> bool:
    data = sprava if isinstance(sprava, dict) else {}
    headers = data.get("headers") if isinstance(data.get("headers"), dict) else {}
    odosielatel = " ".join(
        [
            _bezpecny_text(data.get("odosielatel")),
            _bezpecny_text(headers.get("From")),
        ]
    )
    vlastne = _vlastne_ucty()
    if not vlastne:
        return False
    return bool(_emaily_z_textu(odosielatel) & vlastne)


def dovod_mimo_dopytov(sprava: dict[str, Any] | None) -> str:
    """Predfilter pred extrakciou. Vráti dôvod vyradenia, alebo prázdny reťazec."""
    data = sprava if isinstance(sprava, dict) else {}
    headers = data.get("headers") if isinstance(data.get("headers"), dict) else {}
    spoj = _spoj_spravu(data)
    if _je_vlastny_odosielatel(data) and not _ma_jasny_dopyt_sluzby(spoj):
        return DOVOD_VLASTNY_TEST
    if any(vzor in spoj for vzor in _NABOR_VZORY) or re.search(r"\bjob\b", spoj):
        return DOVOD_NABOR
    if any(vzor in spoj for vzor in _ESHOP_VZORY):
        return DOVOD_ESHOP
    if headers.get("List-Unsubscribe") or str(headers.get("Precedence") or "").lower() in {"bulk", "junk", "list"}:
        return DOVOD_MARKETING
    if str(headers.get("Auto-Submitted") or "").lower() not in {"", "no"}:
        return DOVOD_MARKETING
    if any(vzor in spoj for vzor in _MARKETING_VZORY) or any(vzor in spoj for vzor in _NEWSLETTER_VZORY):
        return DOVOD_MARKETING
    return ""


def je_sumova_sprava(sprava: dict[str, Any] | None) -> bool:
    return bool(dovod_mimo_dopytov(sprava))


def _mimo_dopyt_zaznam(sprava: dict[str, Any], dovod: str) -> dict[str, Any]:
    msg_id = _bezpecny_text(sprava.get("id"))
    return {
        "id": msg_id,
        "id_hash": _hash_id(msg_id),
        "dovod": dovod,
        "vetva": VETVA_MIMO,
        "mimo_dopytov": True,
        "navrh_odpovede": "",
        "navrh_stitku": LABEL_SPRACOVANE,
        "stitok_prideleny": False,
        "dry_run": True,
    }


def _citlive_zaznam(sprava: dict[str, Any]) -> dict[str, Any]:
    msg_id = _bezpecny_text(sprava.get("id"))
    return {
        "id": msg_id,
        "id_hash": _hash_id(msg_id),
        "vetva": VETVA_CITLIVE,
        "citlive": True,
        "odmietnute": True,
        "odosielatel": "",
        "predmet": "",
        "prehlad": [CITLIVE_UPOZORNENIE],
        "navrh_odpovede": "",
        "priorita": "",
        "navrh_stitku": LABEL_CITLIVE,
        "stitok_prideleny": False,
        "dry_run": True,
    }


def _fakturacia_zaznam(sprava: dict[str, Any]) -> dict[str, Any]:
    msg_id = _bezpecny_text(sprava.get("id"))
    return {
        "id": msg_id,
        "id_hash": _hash_id(msg_id),
        "vetva": VETVA_FAKTURACIA,
        "odosielatel": _bezpecny_text(sprava.get("odosielatel")),
        "predmet": _bezpecny_text(sprava.get("predmet")),
        "datum": _bezpecny_text(sprava.get("datum")),
        "prehlad": [
            f"Odosielateľ: {_bezpecny_text(sprava.get('odosielatel')) or 'neuvedené'}",
            f"Predmet a dátum: {_bezpecny_text(sprava.get('predmet')) or 'bez predmetu'} · {_bezpecny_text(sprava.get('datum')) or 'bez dátumu'}",
            "Typ: fakturácia / administratíva",
            f"Navrhovaný štítok: {LABEL_FAKTURACIA}",
        ],
        "navrh_odpovede": "",
        "priorita": "",
        "navrh_stitku": LABEL_FAKTURACIA,
        "stitok_prideleny": False,
        "dry_run": True,
    }


def _typ_sluzby(text: str) -> str:
    nizke = _bez_diakritiky(text)
    if "metasuperv" in nizke:
        return "metasupervízia"
    if "superviz" in nizke:
        return "supervízia"
    if "kriz" in nizke or "intervenc" in nizke:
        return "krízová intervencia"
    if "low arousal" in nizke or "lowarousal" in nizke:
        return "Low Arousal poradenstvo"
    if any(v in nizke for v in ("vzdelav", "trening", "skolen", "seminar", "vycvik", "kurz", "vikendov")):
        return "vzdelávanie"
    if "kouc" in nizke:
        return "koučing"
    if "psychosoci" in nizke or "poradenstv" in nizke:
        return "psychosociálne poradenstvo"
    if "konzult" in nizke:
        return "konzultácia"
    return "neuvedené"


def _chybajuce_udaje(text: str, typ_sluzby: str) -> list[str]:
    nizke = text.lower()
    chyba: list[str] = []
    if typ_sluzby == "supervízia":
        if not any(v in nizke for v in ("skupin", "individu")):
            chyba.append("skupinová vs. individuálna")
    if not any(v in nizke for v in ("online", "výjazd", "vyjazd", "osobne", "na mieste")):
        chyba.append("online vs. výjazd")
    if not any(v in nizke for v in (" sr", "sr ", "čr", "cr ", "slovens", "česk", "cesk")):
        if not re.search(r"\b(sr|čr|cr)\b", nizke):
            chyba.append("SR/ČR")
    if not re.search(r"\d{1,2}[./-]\d{1,2}([./-]\d{2,4})?|\b(január|február|marec|apríl|máj|jún|júl|august|september|október|november|december|pondelok|utorok|streda|štvrtok|piatok)\b", nizke):
        chyba.append("termín")
    return chyba


def _priorita(text: str) -> str:
    nizke = text.lower()
    if any(v in nizke for v in ("akút", "akut", "kríz", "kriz", "urgent", "hneď", "hned")):
        return "akútna kríza"
    return "plánovaný termín"


def navrh_odpovede(prehlad: dict[str, Any] | None) -> str:
    data = prehlad if isinstance(prehlad, dict) else {}
    if data.get("citlive") is True:
        return CITLIVE_UPOZORNENIE
    chyba = [str(x) for x in (data.get("chybajuce_udaje") or []) if str(x).strip()]
    riadky = ["Dobrý deň,", "", "ďakujem za správu."]
    if data.get("priorita") == "akútna kríza":
        riadky.append("Správu som prijal. Ozveme sa v najbližšom pracovnom čase.")
    elif chyba:
        riadky.append("Aby sme vedeli pripraviť návrh termínu, potrebujem doplniť:")
        riadky.extend(f"- {polozka}" for polozka in chyba)
    else:
        riadky.append("Pripravím návrh termínu na kontrolu. Nič zatiaľ nepotvrdzujem.")
    riadky.extend(
        [
            "",
            "Dostupnosť: Po–Pi 09:00–18:00 (SR/ČR).",
            "Etien Institut · Dôvera – Istota – Bezpečie",
        ]
    )
    return "\n".join(riadky)


def spracuj_spravu_dry_run(sprava: dict[str, Any] | None) -> dict[str, Any]:
    data = sprava if isinstance(sprava, dict) else {}
    predmet = _bezpecny_text(data.get("predmet"))
    telo = _odstran_podpis(_bezpecny_text(data.get("text")))
    odosielatel = _bezpecny_text(data.get("odosielatel") or data.get("institucia"))
    datum = _bezpecny_text(data.get("datum"))
    msg_id = _bezpecny_text(data.get("id"))
    kontrola = priprav_text_na_spracovanie(f"{odosielatel}\n{predmet}\n{telo}")
    if not kontrola.get("povolene"):
        return {
            "id": msg_id,
            "id_hash": _hash_id(msg_id),
            "citlive": True,
            "odmietnute": True,
            "odosielatel": "",
            "predmet": "",
            "datum": datum,
            "typ_sluzby": "",
            "chybajuce_udaje": [],
            "priorita": "",
            "prehlad": [CITLIVE_UPOZORNENIE],
            "navrh_odpovede": "",
            "vetva": VETVA_CITLIVE,
            "navrh_stitku": LABEL_CITLIVE,
            "stitok_prideleny": False,
            "dry_run": True,
        }
    bezpecny = _bezpecny_text(kontrola.get("text"))
    typ = _typ_sluzby(bezpecny)
    chyba = _chybajuce_udaje(bezpecny, typ)
    priorita = _priorita(bezpecny)
    prehlad = {
        "id": msg_id,
        "id_hash": _hash_id(msg_id),
        "citlive": False,
        "odmietnute": False,
        "odosielatel": odosielatel,
        "predmet": predmet,
        "datum": datum,
        "typ_sluzby": typ,
        "chybajuce_udaje": chyba,
        "priorita": priorita,
        "dry_run": True,
        "stitok_prideleny": False,
        "vetva": VETVA_DOPYT,
        "navrh_stitku": LABEL_SPRACOVANE,
    }
    prehlad["prehlad"] = [
        f"Odosielateľ / inštitúcia: {odosielatel or 'neuvedené'}",
        f"Predmet a dátum: {predmet or 'bez predmetu'} · {datum or 'bez dátumu'}",
        f"Typ služby: {typ}",
        f"Chýbajúce údaje: {', '.join(chyba) if chyba else 'žiadne zistené'}",
        f"Priorita: {priorita}",
    ]
    prehlad["navrh_odpovede"] = navrh_odpovede(prehlad)
    prehlad["formular"] = extrahuj_polia_formulara(data)
    return prehlad


def _prazdny_vysledok(sprava: str, *, pripojeny: bool, dry_run: bool) -> dict[str, Any]:
    return {
        "ok": True,
        "dry_run": dry_run is not False,
        "query": GMAIL_QUERY,
        "pripojeny": pripojeny,
        "pocet": 0,
        "sprava": sprava,
        "vlakna": [],
        "fakturacia": [],
        "citlive": [],
        "mimo_dopytov": [],
        "stitok_vytvoreny": False,
        "stitky_pridelene": False,
        "odoslane": False,
        "cloud": False,
        "dopyty_zapis": False,
        "outbox": False,
    }


def skontroluj_schranku(
    klient: GmailKlient | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Načíta inbox podľa jednej záložky. Štítok sa neprideľuje a e-mail sa neodosiela."""
    dry = dry_run is True
    if klient is None:
        stav = gmail_stav_pripojenia()
        if not stav.get("pripojeny"):
            return _prazdny_vysledok(str(stav.get("sprava") or GMAIL_NEPRIPOJENY), pripojeny=False, dry_run=dry)
        try:
            klient = LiveGmailKlient()
        except Exception as chyba:
            sprava = GMAIL_TOKEN_EXPIROVANY if _je_gmail_auth_chyba(chyba) else GMAIL_NEPRIPOJENY
            return _prazdny_vysledok(sprava, pripojeny=False, dry_run=dry)
    try:
        najdene = klient.vyhladaj(GMAIL_QUERY)
    except Exception as chyba:
        sprava = GMAIL_TOKEN_EXPIROVANY if _je_gmail_auth_chyba(chyba) else "Kontrola e-mailov sa nespustila."
        return _prazdny_vysledok(sprava, pripojeny=False, dry_run=dry)
    vlakna: list[dict[str, Any]] = []
    citlive: list[dict[str, Any]] = []
    mimo_dopytov: list[dict[str, Any]] = []
    for sprava in najdene or []:
        if not isinstance(sprava, dict):
            continue
        vetva, dovod = zarad_vetvu(sprava)
        if vetva == VETVA_CITLIVE:
            citlive.append(_citlive_zaznam(sprava))
            continue
        if vetva == VETVA_FAKTURACIA:
            continue
        if vetva == VETVA_MIMO:
            mimo_dopytov.append(_mimo_dopyt_zaznam(sprava, dovod))
            continue
        spracovane = spracuj_spravu_dry_run(sprava)
        if spracovane.get("citlive") is True:
            citlive.append(_citlive_zaznam(sprava))
            continue
        spracovane["formular"] = extrahuj_polia_formulara(sprava)
        vlakna.append(spracovane)
    if not vlakna:
        vysledok = _prazdny_vysledok(PRAZDNA_SCHRANKA, pripojeny=True, dry_run=dry)
        vysledok["query"] = GMAIL_QUERY
        vysledok["fakturacia"] = []
        vysledok["citlive"] = citlive
        vysledok["mimo_dopytov"] = mimo_dopytov
        return vysledok
    return {
        "ok": True,
        "dry_run": dry,
        "query": GMAIL_QUERY,
        "pripojeny": True,
        "pocet": len(vlakna),
        "sprava": f"Nájdené dopyty: {len(vlakna)}.",
        "vlakna": vlakna,
        "fakturacia": [],
        "citlive": citlive,
        "mimo_dopytov": mimo_dopytov,
        "stitok_vytvoreny": False,
        "stitky_pridelene": False,
        "odoslane": False,
        "cloud": False,
        "dopyty_zapis": False,
        "outbox": False,
    }


def oznac_stitkom(
    message_ids: list[str] | None,
    klient: GmailKlient | None = None,
    *,
    nazov_stitku: str = LABEL_SPRACOVANE,
    potvrdene_clovekom: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Etien štítok až po náhľade a explicitnom potvrdení. Dry-run nič nezapisuje."""
    stitok = _bezpecny_text(nazov_stitku) or LABEL_SPRACOVANE
    if stitok not in POVOLENE_STITKY:
        return {
            "ok": False,
            "blocked": True,
            "stitok_vytvoreny": False,
            "stitky_pridelene": False,
            "dovod": "Povolené sú len štítky Etien/Spracované, Etien/Fakturacia a Etien/Citlive.",
        }
    if potvrdene_clovekom is not True:
        return {
            "ok": False,
            "blocked": True,
            "stitok_vytvoreny": False,
            "stitky_pridelene": False,
            "dovod": f"Štítok {stitok} sa prideľuje len po ľudskom potvrdení.",
        }
    if dry_run is not False:
        return {
            "ok": False,
            "blocked": True,
            "stitok_vytvoreny": False,
            "stitky_pridelene": False,
            "dovod": "Dry-run štítok neprideľuje.",
        }
    if klient is None:
        if not gmail_je_pripojeny():
            return {
                "ok": False,
                "blocked": True,
                "stitok_vytvoreny": False,
                "stitky_pridelene": False,
                "dovod": GMAIL_NEPRIPOJENY,
            }
        try:
            klient = LiveGmailKlient()
        except Exception:
            return {
                "ok": False,
                "blocked": True,
                "stitok_vytvoreny": False,
                "stitky_pridelene": False,
                "dovod": GMAIL_NEPRIPOJENY,
            }
    vytvoreny = False
    if stitok not in set(klient.zoznam_stitkov()):
        klient.vytvor_stitok(stitok)
        vytvoreny = True
    pridelene = 0
    for msg_id in message_ids or []:
        cid = _bezpecny_text(msg_id)
        if not cid:
            continue
        klient.pridaj_stitok(cid, stitok)
        pridelene += 1
    return {
        "ok": True,
        "blocked": False,
        "stitok_vytvoreny": vytvoreny,
        "stitky_pridelene": pridelene > 0,
        "pocet": pridelene,
        "stitok": stitok,
        "dovod": "",
    }


def oznac_spracovane(
    message_ids: list[str] | None,
    klient: GmailKlient | None = None,
    *,
    potvrdene_clovekom: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Štítok Etien/Spracované až po náhľade a explicitnom potvrdení."""
    return oznac_stitkom(
        message_ids,
        klient,
        nazov_stitku=LABEL_SPRACOVANE,
        potvrdene_clovekom=potvrdene_clovekom,
        dry_run=dry_run,
    )


class LiveGmailKlient:
    """Živé Gmail API. Volá sa len keď existuje gmail token. Nevytvára kľúče."""

    def __init__(self) -> None:
        self._service = _zostav_gmail_service()

    def _s_tichym_refreshom(self, akcia):
        try:
            return akcia(self._service)
        except Exception as chyba:
            if not _je_gmail_auth_chyba(chyba):
                raise
            self._service = _zostav_gmail_service(vynutit_obnovu=True)
            return akcia(self._service)

    def vyhladaj(self, query: str) -> list[dict[str, Any]]:
        if query != GMAIL_QUERY:
            raise ValueError("Gmail filter musí ostať in:inbox -label:Etien/Spracované s vylúčením šumu.")

        def _beh(service: Any) -> list[dict[str, Any]]:
            odpoved = (
                service.users()
                .messages()
                .list(userId="me", q=GMAIL_QUERY, maxResults=20)
                .execute()
            )
            vysledok: list[dict[str, Any]] = []
            for polozka in odpoved.get("messages") or []:
                msg_id = _bezpecny_text((polozka or {}).get("id"))
                if not msg_id:
                    continue
                raw = (
                    service.users()
                    .messages()
                    .get(userId="me", id=msg_id, format="full")
                    .execute()
                )
                vysledok.append(_rozbal_gmail_spravu(raw))
            return vysledok

        return self._s_tichym_refreshom(_beh)

    def zoznam_stitkov(self) -> list[str]:
        def _beh(service: Any) -> list[str]:
            odpoved = service.users().labels().list(userId="me").execute()
            return [
                _bezpecny_text(s.get("name"))
                for s in (odpoved.get("labels") or [])
                if isinstance(s, dict)
            ]

        return self._s_tichym_refreshom(_beh)

    def vytvor_stitok(self, nazov: str) -> None:
        def _beh(service: Any) -> None:
            service.users().labels().create(
                userId="me",
                body={"name": nazov, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
            ).execute()

        self._s_tichym_refreshom(_beh)

    def pridaj_stitok(self, message_id: str, nazov: str) -> None:
        def _beh(service: Any) -> None:
            labels = service.users().labels().list(userId="me").execute()
            label_id = ""
            for stitok in labels.get("labels") or []:
                if isinstance(stitok, dict) and _bezpecny_text(stitok.get("name")) == nazov:
                    label_id = _bezpecny_text(stitok.get("id"))
                    break
            if not label_id:
                raise RuntimeError("Štítok Etien/Spracované sa nepodarilo nájsť.")
            service.users().messages().modify(
                userId="me",
                id=message_id,
                body={"addLabelIds": [label_id]},
            ).execute()

        self._s_tichym_refreshom(_beh)


def _dopln_klienta_do_tokenu(token_data: dict[str, Any]) -> dict[str, Any]:
    data = dict(token_data)
    expiry = data.get("expiry")
    if hasattr(expiry, "isoformat") and not isinstance(expiry, str):
        data["expiry"] = expiry.isoformat()
    if not data.get("client_id") or not data.get("client_secret"):
        klient = nacitaj_gmail_credentials_data()
        blok = None
        if isinstance(klient, dict):
            if isinstance(klient.get("installed"), dict):
                blok = klient.get("installed")
            elif isinstance(klient.get("web"), dict):
                blok = klient.get("web")
        if isinstance(blok, dict):
            data.setdefault("client_id", blok.get("client_id"))
            data.setdefault("client_secret", blok.get("client_secret"))
            data.setdefault("token_uri", blok.get("token_uri") or GMAIL_TOKEN_URI)
    data.setdefault("token_uri", GMAIL_TOKEN_URI)
    return data


def _gmail_creds_odtlacok(token_data: dict[str, Any]) -> str:
    zaklad = "|".join(
        [
            str(token_data.get("refresh_token") or ""),
            str(token_data.get("client_id") or ""),
            str(token_data.get("token_uri") or ""),
        ]
    )
    return hashlib.sha256(zaklad.encode("utf-8")).hexdigest()


def _obnov_gmail_credentials_v_pamati(creds: Any, *, vynutit: bool = False) -> Any:
    """Obnoví access token cez refresh_token. Nič nezapisuje na disk."""
    platne = bool(getattr(creds, "valid", False)) and not bool(getattr(creds, "expired", False))
    if platne and not vynutit:
        return creds
    if not getattr(creds, "refresh_token", None):
        raise RuntimeError(GMAIL_TOKEN_EXPIROVANY)
    try:
        from google.auth.transport.requests import Request

        creds.refresh(Request())
    except Exception as chyba:
        raise RuntimeError(GMAIL_TOKEN_EXPIROVANY) from chyba
    if not getattr(creds, "token", None):
        raise RuntimeError(GMAIL_TOKEN_EXPIROVANY)
    return creds


def _zostav_gmail_service(*, vynutit_obnovu: bool = False) -> Any:
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    token_data = nacitaj_gmail_token_data()
    if not token_data:
        raise RuntimeError(GMAIL_NEPRIPOJENY)
    token_data = _dopln_klienta_do_tokenu(token_data)
    odtlacok = _gmail_creds_odtlacok(token_data)
    creds = None if vynutit_obnovu else _GMAIL_CREDS_PAMAT.get(odtlacok)
    if creds is None:
        creds = Credentials.from_authorized_user_info(token_data)
    scopes = [str(s) for s in (getattr(creds, "scopes", None) or [])] or _token_scopes(token_data)
    if scopes and not _ma_gmail_scope(scopes):
        raise RuntimeError(GMAIL_NEPRIPOJENY)
    creds = _obnov_gmail_credentials_v_pamati(creds, vynutit=vynutit_obnovu)
    _GMAIL_CREDS_PAMAT[odtlacok] = creds
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _dekoduj_gmail_data(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        padded = text + "=" * (-len(text) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _text_z_gmail_payload(payload: dict[str, Any] | None) -> str:
    data = payload if isinstance(payload, dict) else {}
    mime = str(data.get("mimeType") or "").lower()
    telo = data.get("body") if isinstance(data.get("body"), dict) else {}
    if mime.startswith("text/plain"):
        dekod = _dekoduj_gmail_data(telo.get("data"))
        if dekod.strip():
            return dekod
    for cast in data.get("parts") or []:
        if isinstance(cast, dict):
            najdene = _text_z_gmail_payload(cast)
            if najdene.strip():
                return najdene
    return _dekoduj_gmail_data(telo.get("data"))


def _rozbal_gmail_spravu(raw: dict[str, Any] | None) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    headers = {}
    for item in payload.get("headers") or []:
        if isinstance(item, dict) and item.get("name"):
            headers[str(item.get("name"))] = str(item.get("value") or "")
    telo = _text_z_gmail_payload(payload) or _bezpecny_text(data.get("snippet"))
    return {
        "id": _bezpecny_text(data.get("id")),
        "odosielatel": headers.get("From", ""),
        "predmet": headers.get("Subject", ""),
        "datum": headers.get("Date", ""),
        "text": _bezpecny_text(telo) or _bezpecny_text(data.get("snippet")),
        "headers": headers,
    }


_EMAIL_KONTAKT = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)
_TEL_KONTAKT = re.compile(r"(?:\+|00)?\d[\d\s\-/]{7,}\d")
_CAS_VZOR = re.compile(r"\b(?:o|od|zaciatok|začiatok)?\s*(\d{1,2})[:.](\d{2})\b", re.I)
_HODINY_VZOR = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:h|hod|hodin|hodín|hodiny)\b", re.I)
_DATUM_ISO = re.compile(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b")
_DATUM_SK = re.compile(r"\b(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d{2})\b")
_MIESTO_VZOR = re.compile(
    r"(?:miesto|mieste|v meste|lokalita)\s*[:\-]?\s*([A-ZÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ][\wÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽáäčďéíĺľňóôŕšťúýž\- ]{1,40})",
    re.I,
)
_V_MESTE = re.compile(
    r"\b(?:v|vo)\s+([A-ZÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ][\wÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽáäčďéíĺľňóôŕšťúýž\-]{2,30})\b"
)


def sluzba_pre_formular(typ_sluzby: str, text: str = "") -> str:
    nizke = _bez_diakritiky(f"{typ_sluzby} {text}")
    if "skupin" in nizke:
        return "Skupinová supervízia (SS)"
    if "individu" in nizke:
        return "Individuálna supervízia (SI)"
    if "kriz" in nizke or "intervenc" in nizke:
        return "Krízová intervencia (KI)"
    if any(v in nizke for v in ("vzdelav", "skolen", "seminar", "vycvik", "kurz", "trening", "vikendov")):
        return "Vzdelávanie / Kurz (V)"
    if "konzult" in nizke or "kouc" in nizke or "poraden" in nizke:
        return "Konzultácia v teréne (K)"
    if "superviz" in nizke:
        return "Supervízia"
    return "Iné"


def _najdi_datum(text: str) -> str:
    m_iso = _DATUM_ISO.search(text)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).isoformat()
        except ValueError:
            pass
    m_sk = _DATUM_SK.search(text)
    if m_sk:
        try:
            return date(int(m_sk.group(3)), int(m_sk.group(2)), int(m_sk.group(1))).isoformat()
        except ValueError:
            pass
    mesiace = {
        "januar": 1,
        "februar": 2,
        "marec": 3,
        "april": 4,
        "maj": 5,
        "jun": 6,
        "jul": 7,
        "august": 8,
        "september": 9,
        "oktober": 10,
        "november": 11,
        "december": 12,
    }
    nizke = _bez_diakritiky(text)
    for nazov, cislo in mesiace.items():
        if nazov in nizke:
            rok = date.today().year
            if cislo < date.today().month:
                rok += 1
            return date(rok, cislo, 1).isoformat()
    return ""


def _najdi_cas(text: str) -> str:
    zhoda = _CAS_VZOR.search(text)
    if not zhoda:
        return ""
    try:
        hod = int(zhoda.group(1))
        minuta = int(zhoda.group(2))
    except ValueError:
        return ""
    if 0 <= hod <= 23 and 0 <= minuta <= 59:
        return f"{hod:02d}:{minuta:02d}"
    return ""


def _najdi_hodiny(text: str) -> float:
    zhoda = _HODINY_VZOR.search(text)
    if not zhoda:
        return 0.0
    try:
        return max(0.0, min(24.0, float(zhoda.group(1).replace(",", "."))))
    except ValueError:
        return 0.0


def _najdi_miesto(text: str) -> str:
    zhoda = _MIESTO_VZOR.search(text)
    if zhoda:
        return zhoda.group(1).strip(" .,;")
    zhoda = _V_MESTE.search(text)
    if zhoda:
        kandidat = zhoda.group(1).strip(" .,;")
        if _bez_diakritiky(kandidat) not in {"marci", "januari", "praxi", "skole", "centre"}:
            return kandidat
    return ""


def _organizacia_z_odosielatela(odosielatel: str) -> str:
    text = _bezpecny_text(odosielatel)
    if "<" in text:
        meno = text.split("<", 1)[0].strip().strip('"')
        if meno:
            return meno
    email = _EMAIL_KONTAKT.search(text)
    if email:
        return email.group(0)
    return text


def extrahuj_polia_formulara(sprava: dict[str, Any] | None) -> dict[str, Any]:
    """Vytiahne polia existujúceho formulára. Citlivý obsah vráti prázdny formulár."""
    data = sprava if isinstance(sprava, dict) else {}
    if je_citliva_sprava(data):
        return {
            "organizacia": "",
            "klient": "",
            "kontakt_email": "",
            "kontakt_telefon": "",
            "typ_sluzby": "",
            "sluzba": "",
            "datum": "",
            "cas": "",
            "hodiny": 0.0,
            "miesto": "",
            "poznamka": "",
            "citlive": True,
        }
    odosielatel = _bezpecny_text(data.get("odosielatel") or data.get("institucia"))
    predmet = _bezpecny_text(data.get("predmet"))
    telo = _odstran_podpis(_bezpecny_text(data.get("text")))
    spoj = f"{predmet}\n{telo}"
    org = _organizacia_z_odosielatela(odosielatel)
    emaily = _EMAIL_KONTAKT.findall(f"{odosielatel}\n{spoj}")
    telefony = []
    for najdeny in _TEL_KONTAKT.findall(spoj):
        cislice = re.sub(r"\D", "", najdeny)
        if len(cislice) >= 9:
            telefony.append(najdeny.strip())
    typ = _typ_sluzby(spoj)
    hodiny = _najdi_hodiny(spoj)
    miesto = _najdi_miesto(spoj) or org
    return {
        "organizacia": org,
        "klient": org,
        "kontakt_email": emaily[0] if emaily else "",
        "kontakt_telefon": telefony[0] if telefony else "",
        "typ_sluzby": typ,
        "sluzba": sluzba_pre_formular(typ, spoj),
        "datum": _najdi_datum(spoj),
        "cas": _najdi_cas(spoj),
        "hodiny": hodiny,
        "miesto": miesto,
        "poznamka": predmet,
        "citlive": False,
        "message_id": _bezpecny_text(data.get("id")),
    }


def predvyplnenie_formulara(zdroj: dict[str, Any] | None) -> dict[str, Any]:
    """Namapuje dopyt alebo extrakciu na kľúče existujúceho formulára."""
    data = zdroj if isinstance(zdroj, dict) else {}
    formular = data.get("formular") if isinstance(data.get("formular"), dict) else data
    org = _bezpecny_text(
        formular.get("organizacia")
        or formular.get("klient")
        or data.get("org")
        or data.get("miesto")
        or data.get("partner")
    )
    miesto = _bezpecny_text(formular.get("miesto") or data.get("miesto") or org)
    hodiny = formular.get("hodiny") if formular.get("hodiny") not in (None, "") else data.get("hodiny")
    try:
        hodiny_f = max(0.0, min(24.0, float(hodiny or 0.0)))
    except (TypeError, ValueError):
        hodiny_f = 0.0
    sluzba = _bezpecny_text(formular.get("sluzba") or data.get("sluzby") or data.get("sluzba"))
    if not sluzba:
        sluzba = sluzba_pre_formular(str(formular.get("typ_sluzby") or ""), str(data.get("predmet") or ""))
    return {
        "partner": org or miesto,
        "miesto": miesto or org,
        "organizacia": org,
        "email": _bezpecny_text(formular.get("kontakt_email") or data.get("email")),
        "telefon": _bezpecny_text(formular.get("kontakt_telefon") or data.get("telefon")),
        "sluzba": sluzba,
        "sluzby": sluzba,
        "datum_akcie": _bezpecny_text(formular.get("datum") or data.get("datum_akcie") or data.get("datum")),
        "cas": _bezpecny_text(formular.get("cas") or data.get("cas")),
        "hodiny": hodiny_f if hodiny_f > 0 else 6.0,
        "poznamka": _bezpecny_text(formular.get("poznamka") or data.get("poznamka") or data.get("predmet")),
        "dopyt_id": data.get("id") or data.get("dopyt_id"),
        "krajina": _bezpecny_text(data.get("krajina") or "SR") or "SR",
    }


def zapis_dopyty_z_vysledku(vysledok: dict[str, Any] | None) -> list[int]:
    """Uloží nájdené dopyty do zoznamu. Citlivé vlákna a faktúry sa nezapisujú."""
    data = vysledok if isinstance(vysledok, dict) else {}
    ulozene: list[int] = []
    try:
        from databaze import vloz_dopyt
    except Exception:
        return ulozene
    for vlakno in data.get("vlakna") or []:
        if not isinstance(vlakno, dict):
            continue
        if vlakno.get("citlive") is True or vlakno.get("odmietnute") is True:
            continue
        formular = vlakno.get("formular") if isinstance(vlakno.get("formular"), dict) else extrahuj_polia_formulara(vlakno)
        if formular.get("citlive") is True:
            continue
        msg_id = _bezpecny_text(vlakno.get("id") or formular.get("message_id"))
        if not msg_id:
            continue
        dopyt_id = vloz_dopyt(
            {
                "message_id": msg_id,
                "thread_subject": _bezpecny_text(vlakno.get("predmet")),
                "odosielatel": _bezpecny_text(vlakno.get("odosielatel")),
                "predmet": _bezpecny_text(vlakno.get("predmet")),
                "org": _bezpecny_text(formular.get("organizacia")),
                "email": _bezpecny_text(formular.get("kontakt_email")),
                "telefon": _bezpecny_text(formular.get("kontakt_telefon")),
                "sluzby": _bezpecny_text(formular.get("sluzba") or vlakno.get("typ_sluzby")),
                "hodiny": float(formular.get("hodiny") or 0.0),
                "miesto": _bezpecny_text(formular.get("miesto") or formular.get("organizacia")),
                "datum_akcie": _bezpecny_text(formular.get("datum")),
                "cas": _bezpecny_text(formular.get("cas")),
                "poznamka": _bezpecny_text(formular.get("poznamka")),
                "stav": "NOVÝ",
                "krajina": "SR",
            }
        )
        if dopyt_id:
            vlakno["dopyt_id"] = int(dopyt_id)
            ulozene.append(int(dopyt_id))
    return ulozene

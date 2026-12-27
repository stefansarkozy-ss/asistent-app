# Perzistentný cache jednosmerných trás. Žiadny zápis do asistent.db.
from __future__ import annotations

import json
import os
import tempfile
import threading
import unicodedata
from typing import Any, Callable, MutableMapping
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pravidla import PRIEMERNA_RYCHLOST_KMH, kod_krajiny

CACHE_ENV = "ETIEN_TRASY_CACHE_PATH"
CACHE_TIMEOUT_S = 3.0
KM_MIN = 1.0
KM_MAX = 1500.0
CAS_MIN_H = 0.05
CAS_MAX_H = 24.0
ORG_KEY = "form_miesto"
SERVICE_ROWS_KEY = "etien_service_rows_state"
ZDROJ_CACHE = "cache"
ZDROJ_TABULKA = "tabulka"
ZDROJ_AUTO = "auto"
ZDROJ_OSRM = "osrm"
ZDROJ_GOOGLE = "google_maps"
ZDROJ_RUCNE = "rucne"
GOOGLE_MAPS_ENV_KEYS = ("GOOGLE_MAPS_API_KEY", "GOOGLE_MAPS_KEY")
POPIS_ZDROJA = {
    ZDROJ_CACHE: "z cache",
    ZDROJ_TABULKA: "z tabuľky trás",
    ZDROJ_AUTO: "osrm",
    ZDROJ_OSRM: "osrm",
    ZDROJ_GOOGLE: "google_maps",
    ZDROJ_RUCNE: "ručne",
}

_LOCK = threading.Lock()
_PAMAT: dict[str, dict[str, Any]] = {}
_CESTA_PREPIS: str | None = None
_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HttpFn = Callable[[str, float], Any]
DohladajFn = Callable[..., Any]


def nastav_cestu_cache(cesta: str | None) -> None:
    """Testovací prepis cesty. None vráti predvolené hľadanie súboru."""
    global _CESTA_PREPIS
    _CESTA_PREPIS = str(cesta) if cesta else None


def vycisti_pamat_cache() -> None:
    with _LOCK:
        _PAMAT.clear()


def kod_regionu(krajina: Any) -> str:
    return "cz" if kod_krajiny(krajina) == "ČR" else "sk"


def normalizuj_obec(obec: Any) -> str:
    text = " ".join(str(obec or "").strip().split())
    rozlozeny = unicodedata.normalize("NFKD", text)
    bez = "".join(ch for ch in rozlozeny if not unicodedata.combining(ch))
    return bez.casefold()


def kluc_trasy(krajina: Any, obec: Any) -> str:
    obec_n = normalizuj_obec(obec)
    if not obec_n:
        return ""
    return f"{kod_regionu(krajina)}|{obec_n}"


def popis_zdroja(zdroj: Any, zdroj_povodny: Any = None) -> str:
    raw = str(zdroj or "").strip().lower()
    povod = str(zdroj_povodny or "").strip().lower()
    if raw in {ZDROJ_RUCNE, "ručne", "rucne", "ručné"}:
        return POPIS_ZDROJA[ZDROJ_RUCNE]
    if raw == ZDROJ_CACHE or raw.startswith("z cache"):
        if povod in {ZDROJ_OSRM, ZDROJ_GOOGLE, ZDROJ_AUTO, ZDROJ_RUCNE, ZDROJ_TABULKA}:
            return f"z cache ({POPIS_ZDROJA.get(povod, povod)})"
        return POPIS_ZDROJA[ZDROJ_CACHE]
    return POPIS_ZDROJA.get(raw, raw or POPIS_ZDROJA[ZDROJ_RUCNE])


def _platne_km(hodnota: Any) -> float | None:
    try:
        km = float(hodnota)
    except (TypeError, ValueError):
        return None
    if km < KM_MIN or km > KM_MAX:
        return None
    return round(km, 1)


def _platny_cas_h(hodnota: Any) -> float | None:
    try:
        cas = float(hodnota)
    except (TypeError, ValueError):
        return None
    if cas < CAS_MIN_H or cas > CAS_MAX_H:
        return None
    return round(cas, 2)


def _cas_z_km(km: float) -> float:
    rychlost = max(1.0, float(PRIEMERNA_RYCHLOST_KMH or 70.0))
    return round(max(CAS_MIN_H, km / rychlost), 2)


def _kandidati_ciest() -> list[str]:
    if _CESTA_PREPIS:
        return [_CESTA_PREPIS]
    env = str(os.environ.get(CACHE_ENV) or "").strip()
    if env:
        return [env]
    lokalna = os.path.join(_APP_ROOT, "data", "trasy_cache.json")
    zaloha = os.path.join(tempfile.gettempdir(), "etien_trasy_cache.json")
    return [lokalna, zaloha]


def _citaj_subor(cesta: str) -> dict[str, dict[str, Any]]:
    if not cesta or not os.path.isfile(cesta):
        return {}
    try:
        with open(cesta, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    vysledok: dict[str, dict[str, Any]] = {}
    for kluc, zaznam in raw.items():
        if not isinstance(zaznam, dict):
            continue
        km = _platne_km(zaznam.get("km_jednosmerne"))
        if km is None:
            continue
        cas = _platny_cas_h(zaznam.get("cas_jednosmerne_h"))
        vysledok[str(kluc)] = {
            "km_jednosmerne": km,
            "cas_jednosmerne_h": cas if cas is not None else _cas_z_km(km),
            "cas_odhadnuty": cas is None,
            "obec": str(zaznam.get("obec") or ""),
            "region": str(zaznam.get("region") or ""),
            "zdroj": str(zaznam.get("zdroj") or ZDROJ_CACHE),
        }
    return vysledok


def _zapis_subor(cesta: str, data: dict[str, dict[str, Any]]) -> bool:
    if not cesta:
        return False
    priecinok = os.path.dirname(os.path.abspath(cesta))
    try:
        if priecinok:
            os.makedirs(priecinok, exist_ok=True)
        docasny = cesta + ".tmp"
        cisty = {}
        for kluc, zaznam in data.items():
            cisty[kluc] = {
                "km_jednosmerne": zaznam.get("km_jednosmerne"),
                "cas_jednosmerne_h": zaznam.get("cas_jednosmerne_h"),
                "obec": zaznam.get("obec"),
                "region": zaznam.get("region"),
                "zdroj": zaznam.get("zdroj"),
            }
        with open(docasny, "w", encoding="utf-8") as fh:
            json.dump(cisty, fh, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(docasny, cesta)
        return True
    except OSError:
        try:
            if os.path.isfile(cesta + ".tmp"):
                os.remove(cesta + ".tmp")
        except OSError:
            pass
        return False


def _nacitaj_ulozisko() -> tuple[dict[str, dict[str, Any]], str | None]:
    spojene = dict(_PAMAT)
    pouzitelna: str | None = None
    for cesta in _kandidati_ciest():
        obsah = _citaj_subor(cesta)
        if obsah:
            spojene.update(obsah)
        if pouzitelna is None:
            priecinok = os.path.dirname(os.path.abspath(cesta)) or "."
            if os.path.isfile(cesta) or os.access(priecinok, os.W_OK) or not os.path.exists(priecinok):
                pouzitelna = cesta
    return spojene, pouzitelna


def nacitaj_z_cache(krajina: Any, obec: Any) -> dict[str, Any] | None:
    kluc = kluc_trasy(krajina, obec)
    if not kluc:
        return None
    with _LOCK:
        data, _ = _nacitaj_ulozisko()
        zaznam = data.get(kluc)
        if not zaznam:
            return None
        km = _platne_km(zaznam.get("km_jednosmerne"))
        if km is None:
            return None
        cas = _platny_cas_h(zaznam.get("cas_jednosmerne_h")) or _cas_z_km(km)
        return {
            "kluc": kluc,
            "km_jednosmerne": km,
            "cas_jednosmerne_h": cas,
            "zdroj": ZDROJ_CACHE,
            "zdroj_povodny": str(zaznam.get("zdroj") or ZDROJ_CACHE),
            "obec": str(zaznam.get("obec") or obec or ""),
        }


def uloz_do_cache(
    krajina: Any,
    obec: Any,
    km_jednosmerne: Any,
    *,
    cas_jednosmerne_h: Any = None,
    zdroj: str = ZDROJ_RUCNE,
) -> dict[str, Any] | None:
    """Uloží jednosmerné km aj čas. Hodnoty nikdy nenásobí ×2."""
    kluc = kluc_trasy(krajina, obec)
    km = _platne_km(km_jednosmerne)
    if not kluc or km is None:
        return None
    cas = _platny_cas_h(cas_jednosmerne_h)
    if cas is None:
        cas = _cas_z_km(km)
    zaznam = {
        "km_jednosmerne": km,
        "cas_jednosmerne_h": cas,
        "obec": str(obec or "").strip(),
        "region": kod_regionu(krajina),
        "zdroj": str(zdroj or ZDROJ_RUCNE),
    }
    with _LOCK:
        data, cesta = _nacitaj_ulozisko()
        data[kluc] = zaznam
        _PAMAT[kluc] = zaznam
        if cesta:
            if not _zapis_subor(cesta, data):
                for zaloha in _kandidati_ciest()[1:]:
                    if _zapis_subor(zaloha, data):
                        break
        return {
            "kluc": kluc,
            "km_jednosmerne": km,
            "cas_jednosmerne_h": cas,
            "zdroj": zaznam["zdroj"],
        }


def zmaz_z_cache(krajina: Any, obec: Any) -> bool:
    kluc = kluc_trasy(krajina, obec)
    if not kluc:
        return False
    with _LOCK:
        data, cesta = _nacitaj_ulozisko()
        existoval = kluc in data or kluc in _PAMAT
        data.pop(kluc, None)
        _PAMAT.pop(kluc, None)
        if cesta:
            _zapis_subor(cesta, data)
        return existoval


def _http_json(url: str, timeout: float) -> Any:
    poziadavka = Request(
        url,
        headers={"User-Agent": "EtienAsistent/1.0 (local route cache)", "Accept": "application/json"},
    )
    with urlopen(poziadavka, timeout=max(0.5, float(timeout))) as odpoved:
        raw = odpoved.read()
    return json.loads(raw.decode("utf-8"))


def _google_maps_kluc() -> str:
    for kluc in GOOGLE_MAPS_ENV_KEYS:
        hodnota = str(os.environ.get(kluc) or "").strip()
        if hodnota:
            return hodnota
    try:
        import streamlit as st

        tajomstva = st.secrets
        for kluc in GOOGLE_MAPS_ENV_KEYS:
            try:
                hodnota = str(tajomstva.get(kluc) or "").strip()
            except Exception:
                hodnota = ""
            if hodnota:
                return hodnota
    except Exception:
        return ""
    return ""


def parsuj_osrm_odpoved(data: Any) -> tuple[float, float] | None:
    routes = data.get("routes") if isinstance(data, dict) else None
    if not isinstance(routes, list) or not routes:
        return None
    prva = routes[0] if isinstance(routes[0], dict) else {}
    try:
        km = _platne_km(float(prva.get("distance") or 0.0) / 1000.0)
        cas = _platny_cas_h(float(prva.get("duration") or 0.0) / 3600.0)
    except (TypeError, ValueError):
        return None
    if km is None or cas is None:
        return None
    return km, cas


def parsuj_google_distance_matrix(data: Any) -> tuple[float, float] | None:
    if not isinstance(data, dict) or str(data.get("status") or "") != "OK":
        return None
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        return None
    elements = rows[0].get("elements") if isinstance(rows[0], dict) else None
    if not isinstance(elements, list) or not elements:
        return None
    prvok = elements[0] if isinstance(elements[0], dict) else {}
    if str(prvok.get("status") or "") != "OK":
        return None
    try:
        metre = float((prvok.get("distance") or {}).get("value") or 0.0)
        sekundy = float((prvok.get("duration") or {}).get("value") or 0.0)
    except (TypeError, ValueError, AttributeError):
        return None
    km = _platne_km(metre / 1000.0)
    cas = _platny_cas_h(sekundy / 3600.0)
    if km is None or cas is None:
        return None
    return km, cas


def _geokoduj(miesto: str, krajina: str, timeout: float, http_get: HttpFn) -> tuple[float, float] | None:
    kraj = "Czechia" if kod_regionu(krajina) == "cz" else "Slovakia"
    dopyt = urlencode({"q": f"{miesto}, {kraj}", "format": "json", "limit": 1})
    data = http_get(f"https://nominatim.openstreetmap.org/search?{dopyt}", timeout)
    if not isinstance(data, list) or not data:
        return None
    prvy = data[0] if isinstance(data[0], dict) else {}
    try:
        return float(prvy["lat"]), float(prvy["lon"])
    except (KeyError, TypeError, ValueError):
        return None


def dohladaj_trasu_google(
    obec: str,
    krajina: str,
    vychodisko: str = "Bratislava",
    timeout: float = CACHE_TIMEOUT_S,
    *,
    http_get: HttpFn | None = None,
    api_key: str | None = None,
) -> tuple[float, float, str] | None:
    kluc = str(api_key if api_key is not None else _google_maps_kluc()).strip()
    if not kluc:
        return None
    obec_cista = str(obec or "").strip()
    if not obec_cista:
        return None
    getter = http_get or _http_json
    kraj_ciel = "Czechia" if kod_regionu(krajina) == "cz" else "Slovakia"
    dopyt = urlencode(
        {
            "origins": f"{str(vychodisko or 'Bratislava').strip() or 'Bratislava'}, Slovakia",
            "destinations": f"{obec_cista}, {kraj_ciel}",
            "mode": "driving",
            "key": kluc,
        }
    )
    try:
        data = getter(f"https://maps.googleapis.com/maps/api/distancematrix/json?{dopyt}", timeout)
        parsovane = parsuj_google_distance_matrix(data)
        if not parsovane:
            return None
        return parsovane[0], parsovane[1], ZDROJ_GOOGLE
    except Exception:
        return None


def dohladaj_trasu_osrm(
    obec: str,
    krajina: str,
    vychodisko: str = "Bratislava",
    timeout: float = CACHE_TIMEOUT_S,
    *,
    http_get: HttpFn | None = None,
) -> tuple[float, float, str] | None:
    obec_cista = str(obec or "").strip()
    if not obec_cista:
        return None
    getter = http_get or _http_json
    limit = max(0.5, float(timeout or CACHE_TIMEOUT_S))
    try:
        start = _geokoduj(str(vychodisko or "Bratislava").strip() or "Bratislava", "SR", limit, getter)
        ciel = _geokoduj(obec_cista, krajina, limit, getter)
        if not start or not ciel:
            return None
        url = (
            "https://router.project-osrm.org/route/v1/driving/"
            f"{start[1]},{start[0]};{ciel[1]},{ciel[0]}?overview=false"
        )
        parsovane = parsuj_osrm_odpoved(getter(url, limit))
        if not parsovane:
            return None
        return parsovane[0], parsovane[1], ZDROJ_OSRM
    except Exception:
        return None


def dohladaj_km_sietou(
    obec: str,
    krajina: str,
    vychodisko: str = "Bratislava",
    timeout: float = CACHE_TIMEOUT_S,
) -> float | None:
    vysledok = dohladaj_trasu_sietou(obec, krajina, vychodisko, timeout)
    return None if vysledok is None else vysledok[0]


def dohladaj_trasu_sietou(
    obec: str,
    krajina: str,
    vychodisko: str = "Bratislava",
    timeout: float = CACHE_TIMEOUT_S,
    *,
    http_get: HttpFn | None = None,
    api_key: str | None = None,
) -> tuple[float, float, str] | None:
    """Google Maps len s existujúcim kľúčom, inak OSM. Pri chybe vráti None."""
    google = dohladaj_trasu_google(
        obec,
        krajina,
        vychodisko,
        timeout,
        http_get=http_get,
        api_key=api_key,
    )
    if google:
        return google
    return dohladaj_trasu_osrm(obec, krajina, vychodisko, timeout, http_get=http_get)


def _normalizuj_dohladanie(surove: Any) -> tuple[float, float, str] | None:
    if surove is None:
        return None
    if isinstance(surove, dict):
        km = _platne_km(surove.get("km_jednosmerne"))
        cas = _platny_cas_h(surove.get("cas_jednosmerne_h"))
        zdroj = str(surove.get("zdroj") or ZDROJ_OSRM)
        if km is None:
            return None
        return km, cas if cas is not None else _cas_z_km(km), zdroj
    if isinstance(surove, (tuple, list)) and len(surove) >= 2:
        km = _platne_km(surove[0])
        cas = _platny_cas_h(surove[1])
        zdroj = str(surove[2] if len(surove) > 2 else ZDROJ_OSRM)
        if km is None:
            return None
        return km, cas if cas is not None else _cas_z_km(km), zdroj
    km = _platne_km(surove)
    if km is None:
        return None
    return km, _cas_z_km(km), ZDROJ_AUTO


def najdi_trasu_pre_obec(
    obec: Any,
    krajina: Any,
    *,
    vychodisko: str = "Bratislava",
    dohladaj: DohladajFn | None = dohladaj_trasu_sietou,
    timeout: float = CACHE_TIMEOUT_S,
    ulozit: bool = True,
) -> dict[str, Any]:
    """Poradie: cache → Google Maps (ak je kľúč) → OSM. Výsledok je vždy jednosmerný."""
    obec_cista = str(obec or "").strip()
    prazdny = {
        "kluc": "",
        "km_jednosmerne": 0.0,
        "cas_jednosmerne_h": 0.0,
        "zdroj": ZDROJ_RUCNE,
        "zdroj_povodny": ZDROJ_RUCNE,
        "najdene": False,
    }
    if not obec_cista:
        return prazdny

    z_cache = nacitaj_z_cache(krajina, obec_cista)
    if z_cache:
        return {**z_cache, "najdene": True}

    if dohladaj is None:
        return {**prazdny, "kluc": kluc_trasy(krajina, obec_cista)}

    try:
        surove = dohladaj(obec_cista, str(krajina or "SR"), vychodisko, float(timeout))
    except Exception:
        surove = None
    parsovane = _normalizuj_dohladanie(surove)
    if parsovane is None:
        return {**prazdny, "kluc": kluc_trasy(krajina, obec_cista)}
    km_ok, cas_ok, zdroj = parsovane
    if ulozit:
        uloz_do_cache(krajina, obec_cista, km_ok, cas_jednosmerne_h=cas_ok, zdroj=zdroj)
    return {
        "kluc": kluc_trasy(krajina, obec_cista),
        "km_jednosmerne": km_ok,
        "cas_jednosmerne_h": cas_ok,
        "zdroj": zdroj,
        "zdroj_povodny": zdroj,
        "najdene": True,
    }


def najdi_km_pre_obec(
    obec: Any,
    krajina: Any,
    *,
    vychodisko: str = "Bratislava",
    dohladaj: DohladajFn | None = dohladaj_trasu_sietou,
    timeout: float = CACHE_TIMEOUT_S,
    ulozit: bool = True,
) -> dict[str, Any]:
    return najdi_trasu_pre_obec(
        obec,
        krajina,
        vychodisko=vychodisko,
        dohladaj=dohladaj,
        timeout=timeout,
        ulozit=ulozit,
    )


def aplikuj_zmenu_organizacie(stav: MutableMapping[str, Any], organizacia: Any) -> None:
    """Zmena Organizácia / partner nesmie prepisovať Služba 1 ani riadky služieb."""
    stav[ORG_KEY] = str(organizacia or "").strip()

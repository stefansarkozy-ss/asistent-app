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

from pravidla import km_tam_jednosmerne, kod_krajiny

CACHE_ENV = "ETIEN_TRASY_CACHE_PATH"
CACHE_TIMEOUT_S = 3.0
KM_MIN = 1.0
KM_MAX = 1500.0
ORG_KEY = "form_miesto"
SERVICE_ROWS_KEY = "etien_service_rows_state"
ZDROJ_CACHE = "cache"
ZDROJ_TABULKA = "tabulka"
ZDROJ_AUTO = "auto"
ZDROJ_RUCNE = "rucne"
POPIS_ZDROJA = {
    ZDROJ_CACHE: "z cache",
    ZDROJ_TABULKA: "z tabuľky trás",
    ZDROJ_AUTO: "automaticky dohľadané",
    ZDROJ_RUCNE: "ručné",
}

_LOCK = threading.Lock()
_PAMAT: dict[str, dict[str, Any]] = {}
_CESTA_PREPIS: str | None = None
_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DohladajFn = Callable[[str, str, str, float], float | None]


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


def popis_zdroja(zdroj: Any) -> str:
    return POPIS_ZDROJA.get(str(zdroj or "").strip(), POPIS_ZDROJA[ZDROJ_RUCNE])


def _platne_km(hodnota: Any) -> float | None:
    try:
        km = float(hodnota)
    except (TypeError, ValueError):
        return None
    if km < KM_MIN or km > KM_MAX:
        return None
    return round(km, 1)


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
        vysledok[str(kluc)] = {
            "km_jednosmerne": km,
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
        with open(docasny, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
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
        return {
            "kluc": kluc,
            "km_jednosmerne": km,
            "zdroj": ZDROJ_CACHE,
            "obec": str(zaznam.get("obec") or obec or ""),
        }


def uloz_do_cache(
    krajina: Any,
    obec: Any,
    km_jednosmerne: Any,
    *,
    zdroj: str = ZDROJ_RUCNE,
) -> dict[str, Any] | None:
    """Uloží jednosmerné km. Hodnotu nikdy nenásobí ×2."""
    kluc = kluc_trasy(krajina, obec)
    km = _platne_km(km_jednosmerne)
    if not kluc or km is None:
        return None
    zaznam = {
        "km_jednosmerne": km,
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
        return {"kluc": kluc, "km_jednosmerne": km, "zdroj": zaznam["zdroj"]}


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


def _geokoduj(miesto: str, krajina: str, timeout: float) -> tuple[float, float] | None:
    kraj = "Czechia" if kod_regionu(krajina) == "cz" else "Slovakia"
    dopyt = urlencode({"q": f"{miesto}, {kraj}", "format": "json", "limit": 1})
    data = _http_json(f"https://nominatim.openstreetmap.org/search?{dopyt}", timeout)
    if not isinstance(data, list) or not data:
        return None
    prvy = data[0] if isinstance(data[0], dict) else {}
    try:
        return float(prvy["lat"]), float(prvy["lon"])
    except (KeyError, TypeError, ValueError):
        return None


def dohladaj_km_sietou(
    obec: str,
    krajina: str,
    vychodisko: str = "Bratislava",
    timeout: float = CACHE_TIMEOUT_S,
) -> float | None:
    """Krátke sieťové dohľadanie. Pri chybe alebo timeoute vráti None."""
    obec_cista = str(obec or "").strip()
    if not obec_cista:
        return None
    limit = max(0.5, float(timeout or CACHE_TIMEOUT_S))
    try:
        start = _geokoduj(str(vychodisko or "Bratislava").strip() or "Bratislava", "SR", limit)
        ciel = _geokoduj(obec_cista, krajina, limit)
        if not start or not ciel:
            return None
        url = (
            "https://router.project-osrm.org/route/v1/driving/"
            f"{start[1]},{start[0]};{ciel[1]},{ciel[0]}?overview=false"
        )
        data = _http_json(url, limit)
        routes = data.get("routes") if isinstance(data, dict) else None
        if not isinstance(routes, list) or not routes:
            return None
        metre = float((routes[0] or {}).get("distance") or 0.0)
        return _platne_km(metre / 1000.0)
    except Exception:
        return None


def najdi_km_pre_obec(
    obec: Any,
    krajina: Any,
    *,
    vychodisko: str = "Bratislava",
    dohladaj: DohladajFn | None = dohladaj_km_sietou,
    timeout: float = CACHE_TIMEOUT_S,
    ulozit: bool = True,
) -> dict[str, Any]:
    """Poradie: cache → existujúca tabuľka trás → sieť. Výsledok je vždy jednosmerný."""
    obec_cista = str(obec or "").strip()
    prazdny = {"kluc": "", "km_jednosmerne": 0.0, "zdroj": ZDROJ_RUCNE, "najdene": False}
    if not obec_cista:
        return prazdny

    z_cache = nacitaj_z_cache(krajina, obec_cista)
    if z_cache:
        return {**z_cache, "najdene": True}

    km_tab = _platne_km(km_tam_jednosmerne(obec_cista))
    if km_tab is not None:
        if ulozit:
            uloz_do_cache(krajina, obec_cista, km_tab, zdroj=ZDROJ_TABULKA)
        return {
            "kluc": kluc_trasy(krajina, obec_cista),
            "km_jednosmerne": km_tab,
            "zdroj": ZDROJ_TABULKA,
            "najdene": True,
        }

    if dohladaj is None:
        return {**prazdny, "kluc": kluc_trasy(krajina, obec_cista)}

    try:
        km_siet = dohladaj(obec_cista, str(krajina or "SR"), vychodisko, float(timeout))
    except Exception:
        km_siet = None
    km_ok = _platne_km(km_siet)
    if km_ok is None:
        return {**prazdny, "kluc": kluc_trasy(krajina, obec_cista)}
    if ulozit:
        uloz_do_cache(krajina, obec_cista, km_ok, zdroj=ZDROJ_AUTO)
    return {
        "kluc": kluc_trasy(krajina, obec_cista),
        "km_jednosmerne": km_ok,
        "zdroj": ZDROJ_AUTO,
        "najdene": True,
    }


def aplikuj_zmenu_organizacie(stav: MutableMapping[str, Any], organizacia: Any) -> None:
    """Zmena Organizácia / partner nesmie prepisovať Služba 1 ani riadky služieb."""
    stav[ORG_KEY] = str(organizacia or "").strip()

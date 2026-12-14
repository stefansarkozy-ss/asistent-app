# ==============================================================================
# moduly/dopyty_modul.py - SONDÁR, ČAKÁREŇ DOPYTOV, 4-ZÓNOVÝ SEMAFOR
# & NADVÄZNOSŤ NA GCAL / Fa / KNIHU JÁZD
# Prepojené na app.py, pravidla.py, validator.py, vstup_brana.py a databaze.py
# ==============================================================================

from __future__ import annotations

import contextlib
import datetime as dt
from difflib import SequenceMatcher
import email
from email.header import decode_header
import hashlib
import imaplib
import json
import os
import re
import threading
import time
import unicodedata
from typing import Any, Iterator

import pandas as pd
import streamlit as st

from databaze import get_connection

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_DIR = os.path.join(BASE_DIR, "Archív")
SMS_FILE = os.path.join(ARCHIVE_DIR, "sms_vstup.json")
GCAL_FEEDBACK_FILE = os.path.join(ARCHIVE_DIR, "gcal_spatna_vazba.json")
IDOKLADY_PODKLADY_FILE = os.path.join(ARCHIVE_DIR, "idoklady_podklady.json")

INTERVAL_HODIN = 2.0
PREDVOLENE_HODINY_DOPYTU = 6.0
MAX_DIAGNOSTIK = 15

_BG_THREAD_LOCK = threading.Lock()
_BG_THREAD_STARTED = False
_ZAZNAMNIK_DIAGNOSTIKY: list[dict[str, str]] = []

# Napojenie na pravidla.py
try:
    from pravidla import (  # type: ignore
        LEGISLATIVA,
        MAX_DENNY_LIMIT_HODIN,
        PREDVOLENA_SPOTREBA,
        PREDVOLENE_PALIVO,
        ZONA_CERVENA,
        ZONA_ODZNAK,
        ZONA_ORANZOVA,
        ZONA_ZELENA,
        ZONA_ZLTA,
        ako_cas,
        ako_datum,
        casove_okno_sluzby_a_cesty,
        kod_krajiny,
        vypocitaj_naklady,
        vypocitaj_polozky_sluzieb,
        ziskaj_pravidlo,
    )
except Exception:
    LEGISLATIVA = {
        "SR": {"mena": "EUR", "phm_benzin": 1.65, "phm_nafta": 1.58},
        "ČR": {"mena": "CZK", "phm_benzin": 41.80, "phm_nafta": 44.50},
    }
    MAX_DENNY_LIMIT_HODIN = 10.0
    PREDVOLENA_SPOTREBA = 7.5
    PREDVOLENE_PALIVO = "benzin"
    ZONA_CERVENA = "ČERVENÁ"
    ZONA_ORANZOVA = "ORANŽOVÁ"
    ZONA_ZLTA = "ŽLTÁ"
    ZONA_ZELENA = "ZELENÁ"
    ZONA_ODZNAK = {
        ZONA_CERVENA: "🔴",
        ZONA_ORANZOVA: "🟠",
        ZONA_ZLTA: "🟡",
        ZONA_ZELENA: "🟢",
    }
    ako_cas = None  # type: ignore
    ako_datum = None  # type: ignore
    casove_okno_sluzby_a_cesty = None  # type: ignore
    kod_krajiny = None  # type: ignore
    vypocitaj_naklady = None  # type: ignore
    vypocitaj_polozky_sluzieb = None  # type: ignore
    ziskaj_pravidlo = None  # type: ignore

DENNY_LIMIT_HODIN = float(MAX_DENNY_LIMIT_HODIN)

# Napojenie na validator.py
try:
    from validator import EtienAsistentValidator, PRAHY_VALIDATORA  # type: ignore
except Exception:
    EtienAsistentValidator = None  # type: ignore
    PRAHY_VALIDATORA = {"max_hodin_den": 10.0, "max_hodin_tyzden": 32.0}

# Voliteľné externé moduly
try:
    from moduly import vstup_brana as _vstup_brana  # type: ignore
except Exception:
    try:
        import vstup_brana as _vstup_brana  # type: ignore
    except Exception:
        _vstup_brana = None  # type: ignore

try:
    from moduly import gcal_sync_modul as _gcal_sync  # type: ignore
except Exception:
    try:
        import gcal_sync_modul as _gcal_sync  # type: ignore
    except Exception:
        _gcal_sync = None  # type: ignore

try:
    from moduly import fakturacia_modul as _fakturacia_modul  # type: ignore
except Exception:
    try:
        import fakturacia_modul as _fakturacia_modul  # type: ignore
    except Exception:
        _fakturacia_modul = None  # type: ignore

_VALIDATOR_INSTANCE: Any = None


@contextlib.contextmanager
def _db_spojenie() -> Iterator[Any]:
    """Bezpečne spravuje databázové spojenie z get_connection()."""
    raw_conn = get_connection()
    if hasattr(raw_conn, "__enter__") and hasattr(raw_conn, "__exit__"):
        with raw_conn as conn:
            yield conn
    else:
        try:
            yield raw_conn
        finally:
            try:
                raw_conn.close()
            except Exception:
                pass


def _get_validator() -> Any:
    """Vráti zdieľanú inštanciu EtienAsistentValidator, ak je dostupná."""
    global _VALIDATOR_INSTANCE
    if _VALIDATOR_INSTANCE is not None:
        return _VALIDATOR_INSTANCE
    if callable(EtienAsistentValidator):
        try:
            _VALIDATOR_INSTANCE = EtienAsistentValidator()
            return _VALIDATOR_INSTANCE
        except Exception as exc:
            _zaznamenaj_diagnostiku("validator_init", "CHYBA", str(exc))
    return None


PARTNERI_SR = [
    "partizanske",
    "jelka",
    "piestany",
    "pezinok",
    "trnava",
    "nitra",
    "bratislava",
    "trencin",
    "zilina",
    "banska bystrica",
    "kosice",
]

PARTNERI_CZ = [
    "praha",
    "brno",
    "ostrava",
    "bystrice nad pernstejnem",
    "bystrice",
    "zlobice",
    "orlova",
    "olomouc",
    "plzen",
    "liberec",
    "zlin",
]

OPRAVY_PREKLEPOV: dict[str, str] = {
    "supwerviziu": "supervizia",
    "superviz": "supervizia",
    "supervzia": "supervizia",
    "superivzia": "supervizia",
    "konzulat": "konzultacia",
    "konzultac": "konzultacia",
    "intervenic": "intervencia",
    "vzdelavnie": "vzdelavanie",
    "vzdelavan": "vzdelavanie",
    "kazuistik": "kazuistika",
    "objednav": "objednavka",
    "potvrz": "potvrdit",
    "vyjadz": "vyjazd",
    "ubytko": "ubytovanie",
    "noclah": "ubytovanie",
    "termin": "termin",
    "hodin": "hodin",
}

SLOVNIK_DOPYTOV = OPRAVY_PREKLEPOV

KLZUCOVE_SLOVA_PRAX: set[str] = {
    "supervizia",
    "vzdelavanie",
    "konzultacia",
    "intervencia",
    "kazuistika",
    "koucing",
    "termin",
    "cas",
    "hodin",
    "cena",
    "odmena",
    "faktura",
    "ubytovanie",
    "vyjazd",
    "dohoda",
    "potvrdit",
    "objednavka",
    "kurz",
}
KLUCove_SLOVA_PRAX = KLZUCOVE_SLOVA_PRAX

KRIZOVE_SLOVA: set[str] = {
    "kriza",
    "krizova",
    "akutne",
    "urgentne",
    "okamzite",
    "zasah",
    "zavazny problem",
}

ZONY_SEMAFORA = ["ORANZOVA", "ZLTA", "ZELENA", "CERVENA"]
ZOZNAMY_DOPYTOV = ["dop", "Fa", "nedokončene", "Archív"]


def _normalizuj_kod_zony(zona_raw: Any) -> str:
    """Normalizuje zónu semafora na kanonický kód ZONY_SEMAFORA."""
    txt = str(zona_raw or "").strip().upper()
    if txt in {"CERVENA", "ČERVENÁ", "RED"}:
        return "CERVENA"
    if txt in {"ORANZOVA", "ORANŽOVÁ", "ORANGE"}:
        return "ORANZOVA"
    if txt in {"ZELENA", "ZELENÁ", "GREEN"}:
        return "ZELENA"
    if txt in {"ZLTA", "ŽLTÁ", "YELLOW"}:
        return "ZLTA"
    return "ORANZOVA"


def _odznak_pre_zonu(zona_kod: str) -> str:
    kod = _normalizuj_kod_zony(zona_kod)
    mapa_nazvov = {
        "CERVENA": ZONA_CERVENA,
        "ORANZOVA": ZONA_ORANZOVA,
        "ZLTA": ZONA_ZLTA,
        "ZELENA": ZONA_ZELENA,
    }
    nazov = mapa_nazvov.get(kod, ZONA_ORANZOVA)
    return str(
        ZONA_ODZNAK.get(nazov)
        or {"CERVENA": "🔴", "ORANZOVA": "🟠", "ZLTA": "🟡", "ZELENA": "🟢"}.get(kod, "🟠")
    )


def _zaznamenaj_diagnostiku(zdroj: str, uroven: str, sprava: str) -> None:
    """Uloží diagnostickú udalosť bez tichého prepisovania predchádzajúcich chýb."""
    cas = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    zaznam = {
        "cas": cas,
        "zdroj": str(zdroj or "dopyty_modul"),
        "uroven": str(uroven or "INFO").upper(),
        "sprava": str(sprava or "").strip(),
    }
    _ZAZNAMNIK_DIAGNOSTIKY.insert(0, zaznam)
    if len(_ZAZNAMNIK_DIAGNOSTIKY) > MAX_DIAGNOSTIK:
        del _ZAZNAMNIK_DIAGNOSTIKY[MAX_DIAGNOSTIK:]


def get_posledne_diagnostiky() -> list[dict[str, str]]:
    """Vráti zoznam posledných diagnostických záznamov modulu."""
    return list(_ZAZNAMNIK_DIAGNOSTIKY)


def _bez_diakritiky(text: str) -> str:
    if not text:
        return ""
    return "".join(
        ch
        for ch in unicodedata.normalize("NFKD", str(text))
        if not unicodedata.combining(ch)
    )


def ocisti_a_normalizuj_text(text: str) -> str:
    """Odstráni diakritiku, zjednotí interpunkciu, malé písmená a známe preklepy."""
    if not text:
        return ""
    cisty = _bez_diakritiky(text).lower()
    cisty = re.sub(r"[-_/]+", " ", cisty)
    cisty = re.sub(r"\s+", " ", cisty).strip()
    if not cisty:
        return ""
    slova = [OPRAVY_PREKLEPOV.get(token, token) for token in cisty.split(" ")]
    return " ".join(slova)


def _ocisti_telo_spravy(text: str) -> str:
    """Odstráni citované riadky a typické hlavičky odpovedí pred extrakciou údajov."""
    if not text:
        return ""
    riadky: list[str] = []
    for riadok in str(text).splitlines():
        strip_r = riadok.strip()
        if strip_r.startswith(">"):
            continue
        low_r = _bez_diakritiky(strip_r).lower()
        if low_r.startswith(("from:", "sent:", "to:", "subject:", "dňa ", "predmet:", "od:")):
            continue
        if re.match(r"^-{2,}\s*(original message|povodna sprava|preposlana sprava)", low_r):
            break
        riadky.append(riadok)
    return "\n".join(riadky).strip()


def _ma_podobne_klucove_slovo(token: str, cielove_slova: set[str], min_pomer: float = 0.84) -> bool:
    """Bezpečná kontrola preklepu len pre slová aspoň 6 znakov dlhé."""
    if len(token) < 6:
        return False
    for ciel in cielove_slova:
        if len(ciel) < 6:
            continue
        if abs(len(token) - len(ciel)) <= 2:
            if SequenceMatcher(None, token, ciel).ratio() >= min_pomer:
                return True
    return False


def _detekuj_krajinu_a_menu(text: str, partner: str = "") -> tuple[str, str]:
    """Rozpozná SR (EUR) a ČR (CZK) na základe textu, partnera a samostatných kódov."""
    norm = ocisti_a_normalizuj_text(f"{partner} {text}")
    if "czk" in norm or " kc" in f" {norm}" or re.search(r"\bcr\b", norm):
        return "ČR", "CZK"
    if any(p in norm for p in PARTNERI_CZ):
        return "ČR", "CZK"
    if "eur" in norm or "€" in str(text) or re.search(r"\bsr\b", norm):
        return "SR", "EUR"
    if any(p in norm for p in PARTNERI_SR):
        return "SR", "EUR"
    if callable(kod_krajiny):
        k = kod_krajiny(f"{partner} {text}")
        return k, ("CZK" if k == "ČR" else "EUR")
    return "SR", "EUR"


def _detekuj_partnera_a_miesto(subject: str, body: str) -> tuple[str, str]:
    """Vytiahne odhad partnera/organizácie a lokality z predmetu a tela správy."""
    cisty_body = _ocisti_telo_spravy(body)
    norm_full = ocisti_a_normalizuj_text(f"{subject} {cisty_body}")

    najdeny_partner = ""
    for p in PARTNERI_CZ + PARTNERI_SR:
        if p in norm_full:
            najdeny_partner = p.title()
            break

    miesto = najdeny_partner
    m_miesto = re.search(
        r"(?:miesto|lokalita|v meste|v obci|adresa)\s*[:\-]?\s*([^\n,;]+)",
        cisty_body,
        flags=re.IGNORECASE,
    )
    if m_miesto:
        miesto = m_miesto.group(1).strip()

    if not najdeny_partner:
        m_org = re.search(
            r"(?:organizacia|organizácia|zariadenie|skola|škola|klient|partner)\s*[:\-]?\s*([^\n,;]+)",
            cisty_body,
            flags=re.IGNORECASE,
        )
        if m_org:
            najdeny_partner = m_org.group(1).strip()

    return najdeny_partner, miesto


def _extrakt_datum_akcie(text: str) -> str:
    """Extrahuje dátum akcie v tvare YYYY-MM-DD, ak sa v texte nachádza."""
    cisty = _ocisti_telo_spravy(text)
    m_iso = re.search(r"\b(20\d{2})[-./](\d{1,2})[-./](\d{1,2})\b", cisty)
    if m_iso:
        try:
            d = dt.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return d.isoformat()
        except ValueError:
            pass

    m_eu = re.search(r"\b(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d{2})\b", cisty)
    if m_eu:
        try:
            d = dt.date(int(m_eu.group(3)), int(m_eu.group(2)), int(m_eu.group(1)))
            return d.isoformat()
        except ValueError:
            pass

    norm_low = ocisti_a_normalizuj_text(cisty)
    dnes = dt.date.today()
    if "pozajtra" in norm_low:
        return (dnes + dt.timedelta(days=2)).isoformat()
    if "zajtra" in norm_low:
        return (dnes + dt.timedelta(days=1)).isoformat()
    return ""


def _extrakt_hodiny_a_km(text: str) -> tuple[float, float]:
    """Extrahuje odhad hodín a kilometrov zo správy."""
    cisty = _ocisti_telo_spravy(text)
    norm = ocisti_a_normalizuj_text(cisty)

    hodiny = PREDVOLENE_HODINY_DOPYTU
    m_hod = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(?:hod|hodin|hodiny|h)\b", norm)
    if m_hod:
        try:
            val = float(m_hod.group(1).replace(",", "."))
            if 0.25 <= val <= 48.0:
                hodiny = round(val, 2)
        except ValueError:
            pass

    km = 0.0
    m_km = re.search(r"\b(\d+(?:[.,]\d+)?)\s*km\b", norm)
    if m_km:
        try:
            km = round(float(m_km.group(1).replace(",", ".")), 1)
        except ValueError:
            pass

    return hodiny, km


def _parsuj_polozky_sluzieb_json(raw_val: Any) -> list[dict[str, Any]]:
    """Načíta viacriadkové položky služieb z JSON reťazca alebo zoznamu."""
    if not raw_val:
        return []
    data = raw_val
    if isinstance(raw_val, str):
        try:
            data = json.loads(raw_val)
        except Exception:
            return []
    if not isinstance(data, list):
        return []
    vysledok: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict):
            naz = str(item.get("sluzba") or item.get("nazov") or "").strip()
            if naz:
                vysledok.append(
                    {
                        "sluzba": naz,
                        "hodiny": round(max(0.0, float(item.get("hodiny") or 0.0)), 2),
                        "sadzba": round(max(0.0, float(item.get("sadzba") or 0.0)), 2),
                    }
                )
        elif isinstance(item, (list, tuple)) and len(item) >= 3:
            naz = str(item[0] or "").strip()
            if naz:
                vysledok.append(
                    {
                        "sluzba": naz,
                        "hodiny": round(max(0.0, float(item[1] or 0.0)), 2),
                        "sadzba": round(max(0.0, float(item[2] or 0.0)), 2),
                    }
                )
    return vysledok


def _vypocitaj_casy_sluzby_a_cesty(
    datum_akcie: str,
    sluzba_od: str,
    hodiny: float,
    km_efektivne: float,
    hodiny_cesta: float = 0.0,
) -> dict[str, Any]:
    """Vypočíta konzistentné časové okná služby a cesty cez pravidla.py alebo fallback."""
    datum_obj = dt.date.today()
    if datum_akcie:
        if callable(ako_datum):
            d_parsed = ako_datum(datum_akcie)
            if d_parsed is not None:
                datum_obj = d_parsed
        else:
            try:
                datum_obj = dt.date.fromisoformat(datum_akcie[:10])
            except Exception:
                pass

    if callable(casove_okno_sluzby_a_cesty):
        okno = casove_okno_sluzby_a_cesty(
            datum_obj=datum_obj,
            zaciatok_sluzby=sluzba_od or "09:00",
            hodiny_sluzby=hodiny,
            km_efektivne=km_efektivne,
            hodiny_cesty_zadane=hodiny_cesta,
        )
        return {
            "sluzba_od": okno["sluzba_od"].strftime("%H:%M"),
            "sluzba_do": okno["sluzba_do"].strftime("%H:%M"),
            "cesta_od": okno["cesta_od"].strftime("%H:%M") if (km_efektivne > 0 or hodiny_cesta > 0) else "",
            "cesta_do": okno["cesta_do"].strftime("%H:%M") if (km_efektivne > 0 or hodiny_cesta > 0) else "",
            "hodiny_cesta": float(okno["hodiny_cesty"]),
        }

    t_start = dt.time(9, 0)
    if sluzba_od:
        try:
            hh, mm = [int(x) for x in sluzba_od.strip()[:5].split(":")]
            t_start = dt.time(hh, mm)
        except Exception:
            pass
    dt_start = dt.datetime.combine(datum_obj, t_start)
    dt_end = dt_start + dt.timedelta(hours=max(0.0, hodiny))
    hod_c = round(hodiny_cesta if hodiny_cesta > 0 else (km_efektivne / 70.0), 2)
    pol_min = int(round((hod_c * 60.0) / 2.0)) + (15 if hod_c > 0 else 0)
    return {
        "sluzba_od": dt_start.strftime("%H:%M"),
        "sluzba_do": dt_end.strftime("%H:%M"),
        "cesta_od": (dt_start - dt.timedelta(minutes=pol_min)).strftime("%H:%M") if hod_c > 0 else "",
        "cesta_do": (dt_end + dt.timedelta(minutes=pol_min)).strftime("%H:%M") if hod_c > 0 else "",
        "hodiny_cesta": hod_c,
    }


def _urci_zonu_dopytu(
    partner: str,
    miesto: str,
    sluzby: str,
    datum_akcie: str,
    krizove_slova: list[str] | None = None,
    vynimka_potvrdena: bool = False,
    hodiny: float = PREDVOLENE_HODINY_DOPYTU,
    km: float = 0.0,
    krajina: str = "SR",
    text_spravy: str = "",
    sluzba_od: str = "",
    sluzba_do: str = "",
    cesta_od: str = "",
    cesta_do: str = "",
    hodiny_cesta: float = 0.0,
    tam_a_spat: bool = False,
    spotreba_l_100km: float = 0.0,
    cena_paliva: float = 0.0,
    polozky_sluzieb: list[dict[str, Any]] | None = None,
) -> str:
    """
    Určí zónu semafora cez EtienAsistentValidator (s posunom ORANZOVA -> ZLTA
    po doplnení údajov) alebo cez bezpečný lokálny fallback.
    """
    val = _get_validator()
    if val is not None and hasattr(val, "audit_request"):
        try:
            datum_obj = dt.date.today()
            ma_datum = False
            if datum_akcie:
                if callable(ako_datum):
                    parsed_d = ako_datum(datum_akcie)
                else:
                    try:
                        parsed_d = dt.date.fromisoformat(str(datum_akcie).strip()[:10])
                    except Exception:
                        parsed_d = None
                if parsed_d is not None:
                    datum_obj = parsed_d
                    ma_datum = True

            kriz_text = " ".join(krizove_slova or [])
            polozky_tuples = (
                [(p["sluzba"], float(p["hodiny"]), float(p["sadzba"])) for p in polozky_sluzieb]
                if polozky_sluzieb
                else None
            )
            audit_res = val.audit_request(
                surovy_text=f"{text_spravy} {kriz_text}".strip() or (sluzby or partner or miesto),
                hodiny=float(hodiny or 0.0),
                datum_obj=datum_obj,
                service_type=sluzby or "Supervízia",
                krajina=krajina or partner or miesto or "SR",
                hodiny_cesta=float(hodiny_cesta or 0.0),
                km=float(km or 0.0),
                ulozit_log=False,
                vynimka_potvrdena=bool(vynimka_potvrdena),
                komplet_spracovane=bool((partner or miesto) and (sluzby or "").strip() and ma_datum),
                partner_nazov=(partner or miesto).strip(),
                ma_datum=ma_datum,
                cas_zaciatku=sluzba_od or None,
                sluzba_od=sluzba_od or None,
                sluzba_do=sluzba_do or None,
                cesta_od=cesta_od or None,
                cesta_do=cesta_do or None,
                tam_a_spat=bool(tam_a_spat),
                spotreba_l_100km=float(spotreba_l_100km or 0.0),
                cena_paliva=float(cena_paliva or 0.0),
                polozky_sluzieb=polozky_tuples,
            )
            zona_kod = _normalizuj_kod_zony(audit_res.get("zona"))
            if zona_kod == "ZELENA":
                return "ZLTA"
            return zona_kod
        except Exception as exc:
            _zaznamenaj_diagnostiku("validator_zona", "CHYBA", str(exc))

    if krizove_slova and not vynimka_potvrdena:
        return "CERVENA"
    ma_identitu = bool((partner or "").strip() or (miesto or "").strip())
    ma_obsah = bool((sluzby or "").strip() and (datum_akcie or "").strip())
    if not ma_identitu or not ma_obsah:
        return "ORANZOVA"
    return "ZLTA"


def vyhodnot_text_sondara(subject: str, body: str) -> dict[str, Any]:
    """Vyhodnotí dopyt s ohľadom na diakritiku, preklepy, kľúčové slová a krízové signály."""
    cisty_body = _ocisti_telo_spravy(body)
    cisty_text = ocisti_a_normalizuj_text(f"{subject or ''} {cisty_body}")
    tokeny = set(cisty_text.split())

    najdene_klucove = sorted(
        s
        for s in KLZUCOVE_SLOVA_PRAX
        if s in cisty_text or any(_ma_podobne_klucove_slovo(t, {s}) for t in tokeny)
    )
    najdene_krizove = sorted(
        s
        for s in KRIZOVE_SLOVA
        if s in cisty_text or any(_ma_podobne_klucove_slovo(t, {s}) for t in tokeny)
    )

    partner, miesto = _detekuj_partnera_a_miesto(subject, cisty_body)
    krajina, mena = _detekuj_krajinu_a_menu(f"{subject} {cisty_body}", partner=partner)
    datum_akcie = _extrakt_datum_akcie(f"{subject} {cisty_body}")
    hodiny, km = _extrakt_hodiny_a_km(f"{subject} {cisty_body}")

    sluzby_casti = [
        k.title()
        for k in najdene_klucove
        if k
        in {
            "supervizia",
            "vzdelavanie",
            "konzultacia",
            "intervencia",
            "kazuistika",
            "koucing",
            "ubytovanie",
            "vyjazd",
            "kurz",
        }
    ]
    sluzby = ", ".join(dict.fromkeys(sluzby_casti)) or (subject or "").strip()

    val = _get_validator()
    relevantny_val = False
    if val is not None and hasattr(val, "je_relevantny_podnet"):
        try:
            relevantny_val = bool(
                val.je_relevantny_podnet(f"{subject or ''} {cisty_body}", ma_partnera=bool(partner))
            )
        except Exception:
            relevantny_val = False

    je_relevantny = (
        len(najdene_klucove) > 0
        or len(najdene_krizove) > 0
        or bool(partner)
        or relevantny_val
    )
    navrh_zony = _urci_zonu_dopytu(
        partner=partner,
        miesto=miesto,
        sluzby=sluzby,
        datum_akcie=datum_akcie,
        krizove_slova=najdene_krizove,
        vynimka_potvrdena=False,
        hodiny=hodiny,
        km=km,
        krajina=krajina,
        text_spravy=cisty_body,
    )

    return {
        "je_relevantny": je_relevantny,
        "navrh_zony": navrh_zony,
        "klucove_slova": najdene_klucove,
        "krizove_slova": najdene_krizove,
        "partner": partner,
        "miesto": miesto,
        "sluzby": sluzby,
        "datum_akcie": datum_akcie,
        "hodiny": hodiny,
        "km": km,
        "krajina": krajina,
        "mena": mena,
        "normalizovany_text": cisty_text,
    }


def _normalizuj_polozku_dopytu(raw: dict[str, Any]) -> dict[str, Any]:
    """Zjednotí kanonický slovník dopytu naprieč modulmi, časovými oknami a palivom."""
    partner = str(raw.get("partner") or raw.get("org") or raw.get("organizacia") or "").strip()
    miesto = str(raw.get("miesto") or raw.get("lokalita") or partner).strip()
    datum_akcie = str(
        raw.get("datum_akcie") or raw.get("datum_zisteny") or raw.get("datum") or ""
    ).strip()

    krajina_raw = str(raw.get("krajina") or "").strip()
    mena_raw = str(raw.get("mena") or "").strip()
    if not krajina_raw or not mena_raw:
        krajina_det, mena_det = _detekuj_krajinu_a_menu(
            f"{partner} {miesto} {raw.get('sluzby', '')} {raw.get('text_spravy', '')}",
            partner=partner,
        )
        krajina = krajina_raw or krajina_det
        mena = mena_raw or mena_det
    else:
        krajina = krajina_raw
        mena = mena_raw

    polozky_sluzieb = _parsuj_polozky_sluzieb_json(raw.get("polozky_sluzieb"))
    sluzby = str(raw.get("sluzby") or raw.get("sluzba") or raw.get("predmet") or "").strip()
    if polozky_sluzieb:
        sluzby = " + ".join(p["sluzba"] for p in polozky_sluzieb)
        hodiny = round(sum(float(p["hodiny"]) for p in polozky_sluzieb), 2)
    else:
        try:
            hodiny = float(
                raw.get("hodiny") if raw.get("hodiny") is not None else PREDVOLENE_HODINY_DOPYTU
            )
        except Exception:
            hodiny = PREDVOLENE_HODINY_DOPYTU

    try:
        km = float(raw.get("km") if raw.get("km") is not None else 0.0)
    except Exception:
        km = 0.0

    tam_a_spat = bool(raw.get("tam_a_spat", False))
    km_efektivne = round(km * 2.0 if tam_a_spat else km, 1)

    try:
        celkova_suma = float(
            raw.get("celkova_suma") if raw.get("celkova_suma") is not None else raw.get("suma") or 0.0
        )
    except Exception:
        celkova_suma = 0.0

    info_kraj = LEGISLATIVA.get("ČR" if krajina == "ČR" else "SR", LEGISLATIVA["SR"])
    predvolena_cena_phm = float(info_kraj.get("phm_benzin", 1.65))
    try:
        spotreba = float(raw.get("spotreba_l_100km") or PREDVOLENA_SPOTREBA)
    except Exception:
        spotreba = float(PREDVOLENA_SPOTREBA)
    try:
        cena_paliva = float(raw.get("cena_paliva") or predvolena_cena_phm)
    except Exception:
        cena_paliva = predvolena_cena_phm

    naklady_phm = round((km_efektivne / 100.0) * max(0.0, spotreba) * max(0.0, cena_paliva), 2)

    sluzba_od = str(raw.get("sluzba_od") or "09:00").strip()
    hod_cesta_raw = float(raw.get("hodiny_cesta") or 0.0)
    casy = _vypocitaj_casy_sluzby_a_cesty(
        datum_akcie=datum_akcie,
        sluzba_od=sluzba_od,
        hodiny=hodiny,
        km_efektivne=km_efektivne,
        hodiny_cesta=hod_cesta_raw,
    )
    sluzba_do = str(raw.get("sluzba_do") or casy["sluzba_do"]).strip()
    cesta_od = str(raw.get("cesta_od") or casy["cesta_od"]).strip()
    cesta_do = str(raw.get("cesta_do") or casy["cesta_do"]).strip()
    hodiny_cesta = round(hod_cesta_raw if hod_cesta_raw > 0 else float(casy["hodiny_cesta"]), 2)

    kanal = str(raw.get("kanal") or raw.get("zdroj_kanal") or "email").strip().lower()
    vynimka_potvrdena = bool(raw.get("vynimka_potvrdena", False))
    text_spravy = str(raw.get("text_spravy") or raw.get("body") or raw.get("text") or "").strip()

    zona_raw = raw.get("zona")
    if zona_raw is not None and str(zona_raw).strip() != "":
        zona = _normalizuj_kod_zony(zona_raw)
    else:
        zona = _urci_zonu_dopytu(
            partner=partner,
            miesto=miesto,
            sluzby=sluzby,
            datum_akcie=datum_akcie,
            vynimka_potvrdena=vynimka_potvrdena,
            hodiny=hodiny,
            km=km,
            krajina=krajina,
            text_spravy=text_spravy,
            sluzba_od=sluzba_od,
            sluzba_do=sluzba_do,
            cesta_od=cesta_od,
            cesta_do=cesta_do,
            hodiny_cesta=hodiny_cesta,
            tam_a_spat=tam_a_spat,
            spotreba_l_100km=spotreba,
            cena_paliva=cena_paliva,
            polozky_sluzieb=polozky_sluzieb,
        )

    return {
        "dopyt_id": raw.get("dopyt_id") or raw.get("id"),
        "partner": partner,
        "miesto": miesto,
        "sluzby": sluzby,
        "datum_akcie": datum_akcie,
        "sluzba_od": sluzba_od,
        "sluzba_do": sluzba_do,
        "cesta_od": cesta_od,
        "cesta_do": cesta_do,
        "hodiny_cesta": hodiny_cesta,
        "hodiny": round(hodiny, 2),
        "km": round(km, 1),
        "tam_a_spat": tam_a_spat,
        "km_efektivne": km_efektivne,
        "spotreba_l_100km": round(spotreba, 2),
        "cena_paliva": round(cena_paliva, 2),
        "naklady_phm": naklady_phm,
        "celkova_suma": round(celkova_suma, 2),
        "mena": mena,
        "krajina": krajina,
        "kanal": kanal,
        "zona": zona,
        "stav": str(raw.get("stav") or "NOVÝ").strip(),
        "zoznam": str(raw.get("zoznam") or "dop").strip(),
        "vynimka_potvrdena": vynimka_potvrdena,
        "text_spravy": text_spravy,
        "thread_key": str(raw.get("thread_key") or "").strip(),
        "polozky_sluzieb": polozky_sluzieb,
    }


def _ensure_column(conn: Any, table: str, column: str, col_type: str) -> None:
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    existujuce = {row[1] for row in cur.fetchall()}
    if column not in existujuce:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")


def init_db() -> None:
    """Inicializuje a bezpečne migruje tabuľky pre dopyty, knihu jázd, notifikácie a spracované správy."""
    try:
        with _db_spojenie() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS dopyty (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    partner TEXT,
                    miesto TEXT,
                    sluzby TEXT,
                    datum_akcie TEXT,
                    sluzba_od TEXT DEFAULT '09:00',
                    sluzba_do TEXT DEFAULT '15:00',
                    cesta_od TEXT DEFAULT '',
                    cesta_do TEXT DEFAULT '',
                    hodiny_cesta REAL DEFAULT 0.0,
                    hodiny REAL DEFAULT 6.0,
                    km REAL DEFAULT 0.0,
                    tam_a_spat INTEGER DEFAULT 0,
                    spotreba_l_100km REAL DEFAULT 7.5,
                    cena_paliva REAL DEFAULT 1.65,
                    naklady_phm REAL DEFAULT 0.0,
                    celkova_suma REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    kanal TEXT DEFAULT 'email',
                    zona TEXT DEFAULT 'ORANZOVA',
                    stav TEXT DEFAULT 'NOVÝ',
                    zoznam TEXT DEFAULT 'dop',
                    vynimka_potvrdena INTEGER DEFAULT 0,
                    text_spravy TEXT,
                    polozky_sluzieb TEXT DEFAULT '[]',
                    thread_key TEXT,
                    message_id TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS kniha_jazd (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dopyt_id INTEGER,
                    datum_jazdy TEXT,
                    vychodisko TEXT DEFAULT 'Bratislava a okolie',
                    ciel TEXT,
                    ucel_jazdy TEXT,
                    rezim_trasy TEXT DEFAULT 'jednosmer',
                    km_spolu REAL DEFAULT 0.0,
                    cesta_od TEXT DEFAULT '',
                    cesta_do TEXT DEFAULT '',
                    sluzba_od TEXT DEFAULT '',
                    sluzba_do TEXT DEFAULT '',
                    spotreba_l_100km REAL DEFAULT 7.5,
                    cena_paliva REAL DEFAULT 1.65,
                    naklady_palivo REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    stav TEXT DEFAULT 'PLÁNOVANÉ',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dopyt_id INTEGER,
                    titulok TEXT,
                    sprava TEXT,
                    uroven TEXT DEFAULT 'INFO',
                    precitane INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sondar_spracovane_spravy (
                    sprava_hash TEXT PRIMARY KEY,
                    kanal TEXT,
                    dopyt_id INTEGER,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            for col_name, col_def in (
                ("miesto", "TEXT"),
                ("sluzby", "TEXT"),
                ("datum_akcie", "TEXT"),
                ("sluzba_od", "TEXT DEFAULT '09:00'"),
                ("sluzba_do", "TEXT DEFAULT '15:00'"),
                ("cesta_od", "TEXT DEFAULT ''"),
                ("cesta_do", "TEXT DEFAULT ''"),
                ("hodiny_cesta", "REAL DEFAULT 0.0"),
                ("hodiny", "REAL DEFAULT 6.0"),
                ("km", "REAL DEFAULT 0.0"),
                ("tam_a_spat", "INTEGER DEFAULT 0"),
                ("spotreba_l_100km", "REAL DEFAULT 7.5"),
                ("cena_paliva", "REAL DEFAULT 1.65"),
                ("naklady_phm", "REAL DEFAULT 0.0"),
                ("celkova_suma", "REAL DEFAULT 0.0"),
                ("mena", "TEXT DEFAULT 'EUR'"),
                ("krajina", "TEXT DEFAULT 'SR'"),
                ("kanal", "TEXT DEFAULT 'email'"),
                ("zona", "TEXT DEFAULT 'ORANZOVA'"),
                ("stav", "TEXT DEFAULT 'NOVÝ'"),
                ("zoznam", "TEXT DEFAULT 'dop'"),
                ("vynimka_potvrdena", "INTEGER DEFAULT 0"),
                ("text_spravy", "TEXT"),
                ("polozky_sluzieb", "TEXT DEFAULT '[]'"),
                ("thread_key", "TEXT"),
                ("message_id", "TEXT"),
                ("updated_at", "TEXT"),
            ):
                _ensure_column(conn, "dopyty", col_name, col_def)
            conn.commit()
    except Exception as exc:
        _zaznamenaj_diagnostiku("init_db", "CHYBA", str(exc))


def _synchronizuj_knihu_jazd(dopyt_id: int, norm: dict[str, Any]) -> tuple[bool, str]:
    """Vytvorí alebo aktualizuje nadväzný záznam v knihe jázd pri terénnom dopyte."""
    km_ef = float(norm.get("km_efektivne") or 0.0)
    if km_ef <= 0.0:
        return False, "Bez kilometrov – zápis do knihy jázd nie je potrebný."

    try:
        with _db_spojenie() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM kniha_jazd WHERE dopyt_id = ? LIMIT 1", (int(dopyt_id),))
            exist = cur.fetchone()
            teraz = dt.datetime.now().isoformat(timespec="seconds")
            rezim = "tam_a_spat" if norm.get("tam_a_spat") else "jednosmer"
            stav_jazdy = "POTVRDENÉ" if norm.get("zona") == "ZELENA" else "PLÁNOVANÉ"
            ciel = (norm.get("miesto") or norm.get("partner") or "").strip()
            ucel = (norm.get("sluzby") or "Výjazd v teréne").strip()

            if exist:
                cur.execute(
                    """
                    UPDATE kniha_jazd
                    SET datum_jazdy = ?, ciel = ?, ucel_jazdy = ?, rezim_trasy = ?,
                        km_spolu = ?, cesta_od = ?, cesta_do = ?, sluzba_od = ?, sluzba_do = ?,
                        spotreba_l_100km = ?, cena_paliva = ?, naklady_palivo = ?,
                        mena = ?, krajina = ?, stav = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        norm.get("datum_akcie") or dt.date.today().isoformat(),
                        ciel,
                        ucel,
                        rezim,
                        km_ef,
                        norm.get("cesta_od") or "",
                        norm.get("cesta_do") or "",
                        norm.get("sluzba_od") or "",
                        norm.get("sluzba_do") or "",
                        float(norm.get("spotreba_l_100km") or PREDVOLENA_SPOTREBA),
                        float(norm.get("cena_paliva") or 1.65),
                        float(norm.get("naklady_phm") or 0.0),
                        norm.get("mena") or "EUR",
                        norm.get("krajina") or "SR",
                        stav_jazdy,
                        teraz,
                        int(exist[0]),
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO kniha_jazd (
                        dopyt_id, datum_jazdy, vychodisko, ciel, ucel_jazdy, rezim_trasy,
                        km_spolu, cesta_od, cesta_do, sluzba_od, sluzba_do,
                        spotreba_l_100km, cena_paliva, naklady_palivo, mena, krajina, stav, updated_at
                    )
                    VALUES (?, ?, 'Bratislava a okolie', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(dopyt_id),
                        norm.get("datum_akcie") or dt.date.today().isoformat(),
                        ciel,
                        ucel,
                        rezim,
                        km_ef,
                        norm.get("cesta_od") or "",
                        norm.get("cesta_do") or "",
                        norm.get("sluzba_od") or "",
                        norm.get("sluzba_do") or "",
                        float(norm.get("spotreba_l_100km") or PREDVOLENA_SPOTREBA),
                        float(norm.get("cena_paliva") or 1.65),
                        float(norm.get("naklady_phm") or 0.0),
                        norm.get("mena") or "EUR",
                        norm.get("krajina") or "SR",
                        stav_jazdy,
                        teraz,
                    ),
                )
            conn.commit()
        return (
            True,
            f"Kniha jázd aktualizovaná ({km_ef:g} km, palivo {float(norm.get('naklady_phm') or 0.0):.2f} {norm.get('mena') or 'EUR'}).",
        )
    except Exception as exc:
        _zaznamenaj_diagnostiku("kniha_jazd", "CHYBA", str(exc))
        return False, f"Chyba zápisu do knihy jázd: {exc}"


def _zapis_notifikaciu(dopyt_id: int | None, titulok: str, sprava: str, uroven: str = "INFO") -> None:
    try:
        with _db_spojenie() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO notifikacie (dopyt_id, titulok, sprava, uroven, precitane, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (
                    dopyt_id,
                    str(titulok or "Oznámenie").strip(),
                    str(sprava or "").strip(),
                    str(uroven or "INFO").upper(),
                    dt.datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
    except Exception as exc:
        _zaznamenaj_diagnostiku("notifikacie", "CHYBA", str(exc))


def _vypocitaj_odhad_sumy(
    hodiny: float,
    km: float,
    mena: str,
    krajina: str = "SR",
    sluzba: str = "Supervízia",
    tam_a_spat: bool = False,
    spotreba_l_100km: float | None = None,
    cena_paliva: float | None = None,
    polozky_sluzieb: list[dict[str, Any]] | None = None,
) -> float:
    """Vypočíta odhad odmeny za služby cez pravidla.py (zjednotené s celkom / odmena_orientacna)."""
    if polozky_sluzieb:
        if callable(vypocitaj_polozky_sluzieb):
            rozpis = vypocitaj_polozky_sluzieb(polozky_sluzieb, krajina=krajina)
            if rozpis.get("suma_spolu", 0.0) > 0:
                return round(float(rozpis["suma_spolu"]), 2)
        sucet = sum(
            float(p.get("hodiny") or 0.0) * float(p.get("sadzba") or 0.0)
            for p in polozky_sluzieb
        )
        if sucet > 0:
            return round(sucet, 2)

    if callable(vypocitaj_naklady):
        try:
            kraj_kod = (
                "ČR"
                if str(mena or "").upper() == "CZK" or "ČR" in str(krajina or "").upper()
                else "SR"
            )
            res = vypocitaj_naklady(
                krajina=kraj_kod,
                sluzba=sluzba or "Supervízia",
                hodiny_sluzby=max(0.0, float(hodiny or 0.0)),
                km_tam=max(0.0, float(km or 0.0)),
                spatocna=bool(tam_a_spat),
                spotreba_l_100km=spotreba_l_100km,
                cena_paliva=cena_paliva,
            )
            if isinstance(res, dict):
                hodnota = (
                    res.get("celkom")
                    if res.get("celkom") is not None
                    else res.get("odmena_orientacna")
                )
                if hodnota is not None and float(hodnota) > 0:
                    return round(float(hodnota), 2)
        except Exception:
            pass

    sadzba_hod = 1400.0 if str(mena or "").upper() == "CZK" else 55.0
    return round(max(0.0, float(hodiny or 0.0)) * sadzba_hod, 2)


def _spust_zapis_do_gcal_po_zelenej(polozka: dict[str, Any]) -> tuple[bool, str]:
    """Po prechode do ZELENÁ odošle kalendárový blok cez gcal_sync_modul (okrem gcal spätnej väzby)."""
    norm = _normalizuj_polozku_dopytu(polozka)
    if norm["kanal"] == "gcal":
        return False, "Spätná väzba z Google Kalendára – bez spätného odoslania do GCAL."

    if _gcal_sync is None:
        return False, "Modul gcal_sync_modul nie je načítaný (ponechaný lokálny zápis)."

    payload = {
        "dopyt_id": norm["dopyt_id"],
        "partner": norm["partner"] or norm["miesto"],
        "miesto": norm["miesto"] or norm["partner"],
        "sluzby": norm["sluzby"],
        "datum_akcie": norm["datum_akcie"],
        "sluzba_od": norm["sluzba_od"],
        "sluzba_do": norm["sluzba_do"],
        "cesta_od": norm["cesta_od"],
        "cesta_do": norm["cesta_do"],
        "hodiny": norm["hodiny"],
        "km": norm["km_efektivne"],
        "celkova_suma": norm["celkova_suma"],
        "mena": norm["mena"],
        "krajina": norm["krajina"],
        "vynimka_potvrdena": norm["vynimka_potvrdena"],
    }

    for fn_name in (
        "uloz_udalost_z_dopytu",
        "sync_outgoing_event",
        "vytvor_udalost_z_dopytu",
        "sync_dopyt_do_kalendara",
        "zapis_dopyt_do_kalendara",
    ):
        fn = getattr(_gcal_sync, fn_name, None)
        if callable(fn):
            try:
                res = fn(payload)
                _zaznamenaj_diagnostiku("gcal_sync", "INFO", f"Odoslané cez {fn_name}: {norm['partner']}")
                return True, f"Zapísané do Google Kalendára ({fn_name}): {res or 'OK'}"
            except Exception as exc:
                _zaznamenaj_diagnostiku("gcal_sync", "CHYBA", f"{fn_name}: {exc}")
                return False, f"Chyba pri zápise do Google Kalendára ({fn_name}): {exc}"

    return False, "V gcal_sync_modul nebola nájdená kompatibilná funkcia pre dopyt."


def _prenes_do_fakturacie(polozka: dict[str, Any]) -> tuple[bool, str]:
    """Overí pripravenosť pre Fa cez validátor a uloží podklad do vnutorne_faktury + fakturacia_modul."""
    norm = _normalizuj_polozku_dopytu(polozka)
    suma = (
        norm["celkova_suma"]
        if norm["celkova_suma"] > 0
        else _vypocitaj_odhad_sumy(
            norm["hodiny"],
            norm["km"],
            norm["mena"],
            krajina=norm["krajina"],
            sluzba=norm["sluzby"],
            tam_a_spat=norm["tam_a_spat"],
            spotreba_l_100km=norm["spotreba_l_100km"],
            cena_paliva=norm["cena_paliva"],
            polozky_sluzieb=norm["polozky_sluzieb"],
        )
    )
    norm["celkova_suma"] = suma

    val = _get_validator()
    if val is not None and hasattr(val, "over_pripravenost_fakturacie"):
        try:
            fa_check = val.over_pripravenost_fakturacie(
                {
                    "partner": norm["partner"] or norm["miesto"],
                    "celkova_suma": suma,
                    "hodiny": norm["hodiny"],
                    "km": norm["km_efektivne"],
                    "krajina": norm["krajina"],
                    "mena": norm["mena"],
                }
            )
            if isinstance(fa_check, dict) and not fa_check.get("pripravene_pre_fa", True):
                dovody = ", ".join(
                    list(fa_check.get("chybajuce") or []) + list(fa_check.get("financne_chyby") or [])
                )
                return False, f"Podklad pre Fa nie je kompletný ({dovody or 'skontrolujte údaje'})."
        except Exception as exc:
            _zaznamenaj_diagnostiku("validator_fa", "CHYBA", str(exc))

    try:
        with _db_spojenie() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS vnutorne_faktury (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dopyt_id INTEGER,
                    partner TEXT,
                    sluzby TEXT,
                    datum_akcie TEXT,
                    hodiny REAL DEFAULT 0.0,
                    km REAL DEFAULT 0.0,
                    suma REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    parovaci_kluc TEXT,
                    stav TEXT DEFAULT 'PRIPRAVENE',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            _ensure_column(conn, "vnutorne_faktury", "parovaci_kluc", "TEXT")
            _ensure_column(conn, "vnutorne_faktury", "krajina", "TEXT DEFAULT 'SR'")

            par_kluc = (
                f"gcal_{norm['dopyt_id']}"
                if norm["kanal"] == "gcal" and norm["dopyt_id"] is not None
                else f"dopyt_{norm['dopyt_id']}"
            )
            cur.execute("SELECT id FROM vnutorne_faktury WHERE parovaci_kluc = ?", (par_kluc,))
            exist = cur.fetchone()
            if exist:
                cur.execute(
                    """
                    UPDATE vnutorne_faktury
                    SET partner = ?, sluzby = ?, datum_akcie = ?, hodiny = ?, km = ?,
                        suma = ?, mena = ?, krajina = ?, stav = 'PRIPRAVENE'
                    WHERE id = ?
                    """,
                    (
                        norm["partner"] or norm["miesto"],
                        norm["sluzby"],
                        norm["datum_akcie"],
                        norm["hodiny"],
                        norm["km_efektivne"],
                        suma,
                        norm["mena"],
                        norm["krajina"],
                        exist[0],
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO vnutorne_faktury
                    (dopyt_id, partner, sluzby, datum_akcie, hodiny, km, suma, mena, krajina, parovaci_kluc, stav)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PRIPRAVENE')
                    """,
                    (
                        norm["dopyt_id"],
                        norm["partner"] or norm["miesto"],
                        norm["sluzby"],
                        norm["datum_akcie"],
                        norm["hodiny"],
                        norm["km_efektivne"],
                        suma,
                        norm["mena"],
                        norm["krajina"],
                        par_kluc,
                    ),
                )
            conn.commit()
    except Exception as exc:
        _zaznamenaj_diagnostiku("fakturacia_db", "CHYBA", str(exc))
        return False, f"Chyba zápisu do vnutorne_faktury: {exc}"

    if _fakturacia_modul is not None:
        for fn_name in (
            "spracuj_udalost_z_kalendara_pre_fakturaciu",
            "uloz_podklad_fakturacie",
            "pridaj_do_fakturacie",
        ):
            fn = getattr(_fakturacia_modul, fn_name, None)
            if callable(fn):
                try:
                    fn(norm)
                    break
                except Exception as exc:
                    _zaznamenaj_diagnostiku("fakturacia_modul", "CHYBA", f"{fn_name}: {exc}")

    return True, f"Podklad uložený do fakturácie ({suma:.2f} {norm['mena']}, {norm['krajina']})."


def uloz_alebo_zluc_dopyt(polozka: dict[str, Any]) -> tuple[int | None, str]:
    """Uloží nový dopyt alebo zlúči aktualizáciu do otvoreného vlákna a zosynchronizuje knihu jázd."""
    init_db()
    norm = _normalizuj_polozku_dopytu(polozka)
    if norm["celkova_suma"] <= 0:
        norm["celkova_suma"] = _vypocitaj_odhad_sumy(
            norm["hodiny"],
            norm["km"],
            norm["mena"],
            krajina=norm["krajina"],
            sluzba=norm["sluzby"],
            tam_a_spat=norm["tam_a_spat"],
            spotreba_l_100km=norm["spotreba_l_100km"],
            cena_paliva=norm["cena_paliva"],
            polozky_sluzieb=norm["polozky_sluzieb"],
        )

    teraz = dt.datetime.now().isoformat(timespec="seconds")
    thread_key = norm["thread_key"] or ocisti_a_normalizuj_text(
        f"{norm['partner']} {norm['sluzby']} {norm['datum_akcie']}"
    )[:120]
    polozky_json = json.dumps(norm.get("polozky_sluzieb") or [], ensure_ascii=False)

    try:
        with _db_spojenie() as conn:
            cur = conn.cursor()
            if norm["dopyt_id"] is not None:
                cur.execute(
                    """
                    UPDATE dopyty
                    SET partner = ?, miesto = ?, sluzby = ?, datum_akcie = ?,
                        sluzba_od = ?, sluzba_do = ?, cesta_od = ?, cesta_do = ?, hodiny_cesta = ?,
                        hodiny = ?, km = ?, tam_a_spat = ?, spotreba_l_100km = ?, cena_paliva = ?, naklady_phm = ?,
                        celkova_suma = ?, mena = ?, krajina = ?,
                        kanal = ?, zona = ?, stav = ?, zoznam = ?,
                        vynimka_potvrdena = ?, text_spravy = ?, polozky_sluzieb = ?, thread_key = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        norm["partner"],
                        norm["miesto"],
                        norm["sluzby"],
                        norm["datum_akcie"],
                        norm["sluzba_od"],
                        norm["sluzba_do"],
                        norm["cesta_od"],
                        norm["cesta_do"],
                        norm["hodiny_cesta"],
                        norm["hodiny"],
                        norm["km"],
                        1 if norm["tam_a_spat"] else 0,
                        norm["spotreba_l_100km"],
                        norm["cena_paliva"],
                        norm["naklady_phm"],
                        norm["celkova_suma"],
                        norm["mena"],
                        norm["krajina"],
                        norm["kanal"],
                        norm["zona"],
                        norm["stav"],
                        norm["zoznam"],
                        1 if norm["vynimka_potvrdena"] else 0,
                        norm["text_spravy"],
                        polozky_json,
                        thread_key,
                        teraz,
                        norm["dopyt_id"],
                    ),
                )
                conn.commit()
                saved_id = int(norm["dopyt_id"])
                _synchronizuj_knihu_jazd(saved_id, norm)
                return saved_id, "Aktualizované"

            if thread_key:
                cur.execute(
                    """
                    SELECT id, hodiny, km, celkova_suma, text_spravy, zona, zoznam
                    FROM dopyty
                    WHERE thread_key = ? AND zoznam != 'Archív'
                    ORDER BY id DESC LIMIT 1
                    """,
                    (thread_key,),
                )
                row = cur.fetchone()
                if row:
                    exist_id = int(row[0])
                    nove_hod = round(max(float(row[1] or 0.0), norm["hodiny"]), 2)
                    nove_km = round(max(float(row[2] or 0.0), norm["km"]), 1)
                    nova_suma = _vypocitaj_odhad_sumy(
                        nove_hod,
                        nove_km,
                        norm["mena"],
                        krajina=norm["krajina"],
                        sluzba=norm["sluzby"],
                        tam_a_spat=norm["tam_a_spat"],
                        spotreba_l_100km=norm["spotreba_l_100km"],
                        cena_paliva=norm["cena_paliva"],
                        polozky_sluzieb=norm["polozky_sluzieb"],
                    )
                    spojeny_text = "\n---\n".join(
                        [t for t in [str(row[4] or "").strip(), norm["text_spravy"]] if t]
                    )
                    nova_zona = _urci_zonu_dopytu(
                        partner=norm["partner"],
                        miesto=norm["miesto"],
                        sluzby=norm["sluzby"],
                        datum_akcie=norm["datum_akcie"],
                        vynimka_potvrdena=norm["vynimka_potvrdena"],
                        hodiny=nove_hod,
                        km=nove_km,
                        krajina=norm["krajina"],
                        text_spravy=spojeny_text,
                        sluzba_od=norm["sluzba_od"],
                        sluzba_do=norm["sluzba_do"],
                        cesta_od=norm["cesta_od"],
                        cesta_do=norm["cesta_do"],
                        hodiny_cesta=norm["hodiny_cesta"],
                        tam_a_spat=norm["tam_a_spat"],
                        spotreba_l_100km=norm["spotreba_l_100km"],
                        cena_paliva=norm["cena_paliva"],
                        polozky_sluzieb=norm["polozky_sluzieb"],
                    )
                    if _normalizuj_kod_zony(row[5]) == "CERVENA" and not norm["vynimka_potvrdena"]:
                        nova_zona = "CERVENA"

                    cur.execute(
                        """
                        UPDATE dopyty
                        SET partner = COALESCE(NULLIF(?, ''), partner),
                            miesto = COALESCE(NULLIF(?, ''), miesto),
                            sluzby = COALESCE(NULLIF(?, ''), sluzby),
                            datum_akcie = COALESCE(NULLIF(?, ''), datum_akcie),
                            sluzba_od = ?, sluzba_do = ?, cesta_od = ?, cesta_do = ?, hodiny_cesta = ?,
                            hodiny = ?, km = ?, tam_a_spat = ?, spotreba_l_100km = ?, cena_paliva = ?, naklady_phm = ?,
                            celkova_suma = ?, mena = ?, krajina = ?, zona = ?, text_spravy = ?, polozky_sluzieb = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            norm["partner"],
                            norm["miesto"],
                            norm["sluzby"],
                            norm["datum_akcie"],
                            norm["sluzba_od"],
                            norm["sluzba_do"],
                            norm["cesta_od"],
                            norm["cesta_do"],
                            norm["hodiny_cesta"],
                            nove_hod,
                            nove_km,
                            1 if norm["tam_a_spat"] else 0,
                            norm["spotreba_l_100km"],
                            norm["cena_paliva"],
                            norm["naklady_phm"],
                            nova_suma,
                            norm["mena"],
                            norm["krajina"],
                            nova_zona,
                            spojeny_text,
                            polozky_json,
                            teraz,
                            exist_id,
                        ),
                    )
                    conn.commit()
                    norm["km"] = nove_km
                    norm["km_efektivne"] = round(nove_km * 2.0 if norm["tam_a_spat"] else nove_km, 1)
                    _synchronizuj_knihu_jazd(exist_id, norm)
                    return exist_id, "Zlúčené do vlákna"

            cur.execute(
                """
                INSERT INTO dopyty
                (partner, miesto, sluzby, datum_akcie, sluzba_od, sluzba_do, cesta_od, cesta_do, hodiny_cesta,
                 hodiny, km, tam_a_spat, spotreba_l_100km, cena_paliva, naklady_phm, celkova_suma,
                 mena, krajina, kanal, zona, stav, zoznam, vynimka_potvrdena,
                 text_spravy, polozky_sluzieb, thread_key, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm["partner"],
                    norm["miesto"],
                    norm["sluzby"],
                    norm["datum_akcie"],
                    norm["sluzba_od"],
                    norm["sluzba_do"],
                    norm["cesta_od"],
                    norm["cesta_do"],
                    norm["hodiny_cesta"],
                    norm["hodiny"],
                    norm["km"],
                    1 if norm["tam_a_spat"] else 0,
                    norm["spotreba_l_100km"],
                    norm["cena_paliva"],
                    norm["naklady_phm"],
                    norm["celkova_suma"],
                    norm["mena"],
                    norm["krajina"],
                    norm["kanal"],
                    norm["zona"],
                    norm["stav"],
                    norm["zoznam"],
                    1 if norm["vynimka_potvrdena"] else 0,
                    norm["text_spravy"],
                    polozky_json,
                    thread_key,
                    teraz,
                    teraz,
                ),
            )
            conn.commit()
            new_id = int(cur.lastrowid)
            _synchronizuj_knihu_jazd(new_id, norm)
            return new_id, "Uložené"
    except Exception as exc:
        _zaznamenaj_diagnostiku("uloz_alebo_zluc_dopyt", "CHYBA", str(exc))
        return None, f"Chyba uloženia: {exc}"


def _oznac_spravu_ako_spracovanu(sprava_hash: str, kanal: str, dopyt_id: int | None) -> None:
    try:
        with _db_spojenie() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT OR IGNORE INTO sondar_spracovane_spravy (sprava_hash, kanal, dopyt_id, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (sprava_hash, kanal, dopyt_id, dt.datetime.now().isoformat(timespec="seconds")),
            )
            conn.commit()
    except Exception as exc:
        _zaznamenaj_diagnostiku("sondar_hash", "CHYBA", str(exc))


def _je_sprava_uz_spracovana(sprava_hash: str) -> bool:
    try:
        with _db_spojenie() as conn:
            cur = conn.cursor()
            cur.execute("SELECT 1 FROM sondar_spracovane_spravy WHERE sprava_hash = ?", (sprava_hash,))
            return cur.fetchone() is not None
    except Exception as exc:
        _zaznamenaj_diagnostiku("sondar_hash_check", "CHYBA", str(exc))
        return False


def _nacitaj_sms_z_archivu() -> list[dict[str, Any]]:
    if not os.path.exists(SMS_FILE):
        return []
    try:
        with open(SMS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except Exception as exc:
        _zaznamenaj_diagnostiku("sms_vstup", "CHYBA", str(exc))
    return []


def _decode_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    parts = decode_header(str(val))
    out: list[str] = []
    for part, enc in parts:
        if isinstance(part, bytes):
            out.append(part.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(part))
    return "".join(out)


def _get_email_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "").lower()
            if ctype == "text/plain" and "attachment" not in disp:
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace")
    payload = msg.get_payload(decode=True)
    if isinstance(payload, bytes):
        charset = msg.get_content_charset() or "utf-8"
        return payload.decode(charset, errors="replace")
    return str(msg.get_payload() or "")


def skontrolovat_imap_schranku(limit: int = 15) -> list[dict[str, Any]]:
    """Bezpečne načíta správy z IMAP schránky v režime len na čítanie (vrátane už prečítaných)."""
    host = os.environ.get("IMAP_HOST", "").strip()
    user = os.environ.get("IMAP_USER", "").strip()
    password = os.environ.get("IMAP_PASSWORD", "").strip()
    if not host or not user or not password:
        return []

    port = int(os.environ.get("IMAP_PORT", "993"))
    mailbox = os.environ.get("IMAP_MAILBOX", "INBOX").strip() or "INBOX"
    since_days = max(1, int(os.environ.get("IMAP_SINCE_DAYS", "14")))
    since_datum = (dt.date.today() - dt.timedelta(days=since_days)).strftime("%d-%b-%Y")
    vysledky: list[dict[str, Any]] = []

    try:
        mail = imaplib.IMAP4_SSL(host, port, timeout=15)
        try:
            mail.login(user, password)
            mail.select(mailbox, readonly=True)
            status, data = mail.search(None, f'(SINCE "{since_datum}")')
            if status != "OK" or not data or not data[0]:
                status, data = mail.search(None, "ALL")
            if status == "OK" and data and data[0]:
                ids = data[0].split()[-max(1, limit) :]
                for num in reversed(ids):
                    st_fetch, msg_data = mail.fetch(num, "(BODY.PEEK[])")
                    if st_fetch != "OK" or not msg_data:
                        continue
                    raw_email = b""
                    for item in msg_data:
                        if isinstance(item, tuple) and isinstance(item[1], bytes):
                            raw_email = item[1]
                            break
                    if not raw_email:
                        continue
                    msg = email.message_from_bytes(raw_email)
                    subj = _decode_str(msg.get("Subject") or "")
                    sender = _decode_str(msg.get("From") or "")
                    msg_id = _decode_str(msg.get("Message-ID") or num.decode("utf-8", errors="ignore"))
                    body = _get_email_body(msg)
                    vysledky.append(
                        {
                            "kanal": "email",
                            "sender": sender,
                            "subject": subj,
                            "body": body,
                            "message_id": msg_id,
                        }
                    )
        finally:
            try:
                mail.logout()
            except Exception:
                pass
    except Exception as exc:
        _zaznamenaj_diagnostiku("imap", "CHYBA", str(exc))

    return vysledky


def nacitaj_viackanalove_spravy() -> list[dict[str, Any]]:
    """Načíta nové správy cez vstup_brana.py s fallbackom na SMS súbor a IMAP."""
    if _vstup_brana is not None and callable(getattr(_vstup_brana, "nacitaj_nove", None)):
        try:
            polozky = _vstup_brana.nacitaj_nove()
            if isinstance(polozky, list):
                return [p for p in polozky if isinstance(p, dict)]
        except Exception as exc:
            _zaznamenaj_diagnostiku("vstup_brana", "CHYBA", str(exc))

    spravy: list[dict[str, Any]] = []
    for sms in _nacitaj_sms_z_archivu():
        spravy.append(
            {
                "kanal": str(sms.get("kanal") or "sms"),
                "sender": str(sms.get("odosielatel") or sms.get("sender") or ""),
                "subject": str(sms.get("predmet") or sms.get("subject") or "Mobilná správa"),
                "body": str(sms.get("text") or sms.get("body") or ""),
                "message_id": str(sms.get("id") or sms.get("message_id") or ""),
            }
        )
    spravy.extend(skontrolovat_imap_schranku(limit=15))
    return spravy


def spracuj_nove_spravy_sondarom() -> int:
    """Vyhodnotí nové správy zo vstupnej brány/kanálov a uloží relevantné dopyty."""
    init_db()
    spravy = nacitaj_viackanalove_spravy()
    ulozenych = 0
    posledne_nove_id: int | None = None

    for spr in spravy:
        kanal = str(spr.get("kanal") or spr.get("zdroj_kanal") or "email").strip().lower()
        subj = str(spr.get("subject") or spr.get("predmet") or "").strip()
        body = str(spr.get("body") or spr.get("text") or spr.get("text_spravy") or "").strip()
        msg_id = str(spr.get("message_id") or spr.get("id") or "").strip()

        raw_hash = hashlib.sha256(f"{kanal}|{msg_id}|{subj}|{body}".encode("utf-8")).hexdigest()
        if _je_sprava_uz_spracovana(raw_hash):
            continue

        hodnotenie = vyhodnot_text_sondara(subj, body)
        ma_predspracovane = bool(
            str(spr.get("partner") or "").strip()
            or str(spr.get("miesto") or "").strip()
            or str(spr.get("sluzba") or spr.get("sluzby") or "").strip()
        )
        if not hodnotenie["je_relevantny"] and not ma_predspracovane:
            _oznac_spravu_ako_spracovanu(raw_hash, kanal, None)
            continue

        partner_val = str(spr.get("partner") or hodnotenie["partner"] or "").strip()
        miesto_val = str(spr.get("miesto") or hodnotenie["miesto"] or partner_val).strip()
        sluzby_val = str(spr.get("sluzby") or spr.get("sluzba") or hodnotenie["sluzby"] or "").strip()
        datum_val = str(
            spr.get("datum_akcie") or spr.get("datum_zisteny") or hodnotenie["datum_akcie"] or ""
        ).strip()
        hodiny_val = float(spr.get("hodiny") if spr.get("hodiny") is not None else hodnotenie["hodiny"])
        km_val = float(spr.get("km") if spr.get("km") is not None else hodnotenie["km"])
        krajina_val = str(spr.get("krajina") or hodnotenie["krajina"] or "SR").strip()
        mena_val = str(spr.get("mena") or hodnotenie["mena"] or ("CZK" if krajina_val == "ČR" else "EUR")).strip()

        zona_val = _normalizuj_kod_zony(spr.get("zona") or hodnotenie["navrh_zony"])
        if bool(spr.get("zvuk", False)):
            zona_val = "CERVENA"

        polozka = _normalizuj_polozku_dopytu(
            {
                "partner": partner_val,
                "miesto": miesto_val,
                "sluzby": sluzby_val,
                "datum_akcie": datum_val,
                "hodiny": hodiny_val,
                "km": km_val,
                "krajina": krajina_val,
                "mena": mena_val,
                "kanal": kanal,
                "zona": zona_val,
                "stav": "NOVÝ",
                "zoznam": "dop",
                "text_spravy": _ocisti_telo_spravy(body) or subj,
            }
        )
        dopyt_id, vysl = uloz_alebo_zluc_dopyt(polozka)
        _oznac_spravu_ako_spracovanu(raw_hash, kanal, dopyt_id)
        if dopyt_id is not None:
            ulozenych += 1
            posledne_nove_id = int(dopyt_id)
            uroven = "KRIZA" if polozka["zona"] == "CERVENA" else "INFO"
            _zapis_notifikaciu(
                dopyt_id,
                f"[{polozka['zona']}] {polozka['partner'] or 'Nový dopyt'} ({vysl})",
                f"{polozka['sluzby']} | {polozka['datum_akcie'] or 'bez dátumu'} | {polozka['hodiny']} h",
                uroven=uroven,
            )

    if posledne_nove_id is not None:
        try:
            st.session_state["dopyty_aktivny_id"] = posledne_nove_id
        except Exception:
            pass

    return ulozenych


def _slucka_pozadia() -> None:
    """Vlákno na pozadí pre pravidelnú kontrolu správ bez blokovania hlavného vlákna."""
    if os.environ.get("ETIEN_DISABLE_BG_POLLER", "").strip() == "1":
        return
    try:
        interval_sec = float(
            os.environ.get("ETIEN_POLL_INTERVAL_SEC", str(INTERVAL_HODIN * 3600.0))
        )
    except Exception:
        interval_sec = INTERVAL_HODIN * 3600.0
    interval_sec = max(60.0, interval_sec)

    while True:
        time.sleep(interval_sec)
        try:
            spracuj_nove_spravy_sondarom()
        except Exception as exc:
            _zaznamenaj_diagnostiku("bg_poller", "CHYBA", str(exc))


def _spusti_24_7_pozadie() -> None:
    global _BG_THREAD_STARTED
    with _BG_THREAD_LOCK:
        if _BG_THREAD_STARTED:
            return
        if os.environ.get("ETIEN_DISABLE_BG_POLLER", "").strip() == "1":
            return
        t = threading.Thread(target=_slucka_pozadia, name="EtienSondar247", daemon=True)
        t.start()
        _BG_THREAD_STARTED = True


def _celodenny_kontext_dna(
    datum_akcie: str,
    aktualny_dopyt_id: int | None = None,
    lokalita: str = "",
    sluzby: str = "",
    hodiny: float = 0.0,
    cas_zaciatku: str = "",
    cesta_od: str = "",
    cesta_do: str = "",
) -> dict[str, Any]:
    """Skontroluje ostatné dopyty v rovnaký deň, časové prekryvy, duplicitu a zreťazenie trasy."""
    if not datum_akcie:
        return {
            "pocet": 0,
            "hodiny_spolu": 0.0,
            "miesta": [],
            "upozornenia": [],
            "upozornenie": "",
        }

    upozornenia: list[str] = []
    val = _get_validator()
    if val is not None:
        try:
            if hasattr(val, "skontroluj_tyzden_a_duplicity"):
                dup_info = val.skontroluj_tyzden_a_duplicity(
                    datum_obj=datum_akcie,
                    lokalita=lokalita,
                    service_type=sluzby,
                    nove_hodiny=hodiny,
                )
                if isinstance(dup_info, dict):
                    if dup_info.get("mozna_duplicita"):
                        upozornenia.append(
                            f"Možná duplicita: pre `{lokalita or sluzby}` už existuje zhodný záznam v časovom okne."
                        )
                    elif dup_info.get("paralelna_sluzba"):
                        upozornenia.append(
                            f"Paralelná služba: v danom časovom okne už beží iná služba pre `{lokalita or sluzby}`."
                        )
                    max_tyz = float(PRAHY_VALIDATORA.get("max_hodin_tyzden", 32.0))
                    if float(dup_info.get("tyzden_hodiny") or 0.0) > max_tyz:
                        upozornenia.append(
                            f"Týždenný súčet {float(dup_info['tyzden_hodiny']):.1f} h prekračuje hranicu {max_tyz:.0f} h."
                        )
            if hasattr(val, "navrhni_spajanie_vyjazdov"):
                for navrh in val.navrhni_spajanie_vyjazdov(
                    datum_akcie,
                    lokalita,
                    cas_zaciatku=cas_zaciatku or None,
                    hodiny=hodiny,
                    cesta_od=cesta_od or None,
                    cesta_do=cesta_do or None,
                ):
                    if navrh and navrh not in upozornenia:
                        upozornenia.append(str(navrh))
        except Exception as exc:
            _zaznamenaj_diagnostiku("validator_kontext", "CHYBA", str(exc))

    try:
        with _db_spojenie() as conn:
            cur = conn.cursor()
            if aktualny_dopyt_id is not None:
                cur.execute(
                    """
                    SELECT id, partner, miesto, hodiny, km, zona, zoznam
                    FROM dopyty
                    WHERE datum_akcie = ? AND id != ? AND zoznam != 'Archív'
                    """,
                    (datum_akcie, aktualny_dopyt_id),
                )
            else:
                cur.execute(
                    """
                    SELECT id, partner, miesto, hodiny, km, zona, zoznam
                    FROM dopyty
                    WHERE datum_akcie = ? AND zoznam != 'Archív'
                    """,
                    (datum_akcie,),
                )
            rows = cur.fetchall()
    except Exception as exc:
        _zaznamenaj_diagnostiku("celodenny_kontext", "CHYBA", str(exc))
        return {
            "pocet": 0,
            "hodiny_spolu": 0.0,
            "miesta": [],
            "upozornenia": upozornenia,
            "upozornenie": " ; ".join(upozornenia),
        }

    hodiny_spolu = sum(float(r[3] or 0.0) for r in rows)
    miesta = [str(r[2] or r[1] or "").strip() for r in rows if (r[2] or r[1])]
    if hodiny_spolu > DENNY_LIMIT_HODIN:
        upozornenia.append(
            f"Súčet ostatných položiek v deň {datum_akcie} je {hodiny_spolu:.1f} h (nad denný strop {DENNY_LIMIT_HODIN:.1f} h)."
        )
    elif len(miesta) >= 1:
        den_msg = f"V deň {datum_akcie} už existuje záznam ({', '.join(miesta)}) – zvážte reťazenie trasy."
        if den_msg not in upozornenia:
            upozornenia.append(den_msg)

    unikatne = list(dict.fromkeys(upozornenia))
    return {
        "pocet": len(rows),
        "hodiny_spolu": round(hodiny_spolu, 2),
        "miesta": miesta,
        "upozornenia": unikatne,
        "upozornenie": " | ".join(unikatne),
    }


def _nacitaj_dopyty(filter_zona: str = "Všetky", filter_zoznam: str = "Všetky") -> pd.DataFrame:
    init_db()
    query = "SELECT * FROM dopyty WHERE 1=1"
    params: list[Any] = []
    if filter_zona and filter_zona != "Všetky":
        query += " AND zona = ?"
        params.append(_normalizuj_kod_zony(filter_zona))
    if filter_zoznam and filter_zoznam != "Všetky":
        query += " AND zoznam = ?"
        params.append(filter_zoznam)
    query += " ORDER BY id DESC"

    try:
        with _db_spojenie() as conn:
            return pd.read_sql_query(query, conn, params=params)
    except Exception as exc:
        _zaznamenaj_diagnostiku("nacitaj_dopyty", "CHYBA", str(exc))
        return pd.DataFrame()


def _chybajuce_polia_dopytu(row: Any) -> list[str]:
    """Vráti zoznam údajov, ktoré je vhodné doplniť alebo overiť pred schválením."""
    chybajuce: list[str] = []
    if not str(row.get("partner") or "").strip() and not str(row.get("miesto") or "").strip():
        chybajuce.append("partner / miesto")
    if not str(row.get("datum_akcie") or "").strip():
        chybajuce.append("dátum akcie")
    if not str(row.get("sluzby") or "").strip():
        chybajuce.append("služba")
    if float(row.get("hodiny") or 0.0) <= 0.0:
        chybajuce.append("hodiny")
    return chybajuce


def render() -> None:
    """Hlavné Streamlit rozhranie pre Sondára, čakáreň dopytov, 4 zóny semafora a knihu jázd."""
    init_db()
    _spusti_24_7_pozadie()

    val = _get_validator()
    if val is not None and hasattr(val, "audit_systemovej_plynulosti"):
        try:
            sys_audit = val.audit_systemovej_plynulosti()
            if isinstance(sys_audit, dict) and not sys_audit.get("system_healthy", True):
                for w in sys_audit.get("system_warnings") or []:
                    st.warning(str(w))
        except Exception as exc:
            _zaznamenaj_diagnostiku("validator_watchdog", "CHYBA", str(exc))

    st.subheader("📡 Sondár a čakáreň dopytov (4 zóny semafora)")

    col_top1, col_top2, col_top3 = st.columns([2, 2, 3])
    with col_top1:
        if st.button("🔄 Skontrolovať nové správy teraz", use_container_width=True):
            pocet = spracuj_nove_spravy_sondarom()
            st.success(f"Kontrola dokončená – spracovaných nových dopytov: {pocet}")
            st.rerun()

    with col_top2:
        filter_zona = st.selectbox("Zóna semafora", ["Všetky"] + ZONY_SEMAFORA, index=0)

    with col_top3:
        filter_zoznam = st.selectbox("Zoznam / stav", ["Všetky"] + ZOZNAMY_DOPYTOV, index=0)

    # Notifikácie s možnosťou priamo otvoriť príslušný dopyt na dokončenie
    try:
        with _db_spojenie() as conn:
            notif_df = pd.read_sql_query(
                "SELECT id, dopyt_id, titulok, sprava, uroven, created_at FROM notifikacie WHERE precitane = 0 ORDER BY id DESC LIMIT 5",
                conn,
            )
    except Exception:
        notif_df = pd.DataFrame()

    if not notif_df.empty:
        with st.expander(f"🔔 Neprečítané notifikácie ({len(notif_df)})", expanded=False):
            for _, nr in notif_df.iterrows():
                n_col1, n_col2 = st.columns([4, 1])
                with n_col1:
                    st.write(f"**[{nr['uroven']}] {nr['titulok']}** – {nr['sprava']} ({nr['created_at']})")
                with n_col2:
                    if pd.notna(nr.get("dopyt_id")) and int(nr["dopyt_id"]) > 0:
                        if st.button("✏️ Dokončiť", key=f"open_notif_dopyt_{nr['id']}"):
                            st.session_state["dopyty_aktivny_id"] = int(nr["dopyt_id"])
                            st.rerun()
            if st.button("Označiť notifikácie ako prečítané"):
                try:
                    with _db_spojenie() as conn:
                        conn.execute("UPDATE notifikacie SET precitane = 1 WHERE precitane = 0")
                        conn.commit()
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    # Ručný alebo rýchly vstup nového dopytu
    with st.expander("➕ Nový dopyt / rýchle vyhodnotenie textu", expanded=False):
        with st.form("form_novy_dopyt", clear_on_submit=True):
            f_partner = st.text_input("Partner / organizácia")
            f_miesto = st.text_input("Miesto / lokalita")
            f_sluzby = st.text_input("Služba / predmet", value="Supervízia")
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                f_datum = st.text_input("Dátum akcie (YYYY-MM-DD)", value=dt.date.today().isoformat())
            with c2:
                f_sluzba_od = st.text_input("Začiatok služby (HH:MM)", value="09:00")
            with c3:
                f_hodiny = st.number_input(
                    "Hodiny",
                    min_value=0.0,
                    max_value=48.0,
                    value=PREDVOLENE_HODINY_DOPYTU,
                    step=0.5,
                )
            with c4:
                f_krajina = st.selectbox("Krajina / mena", ["SR (EUR)", "ČR (CZK)"], index=0)

            t1, t2, t3, t4 = st.columns(4)
            with t1:
                f_km = st.number_input(
                    "Kilometre jednosmer (km)",
                    min_value=0.0,
                    max_value=2000.0,
                    value=0.0,
                    step=5.0,
                )
            with t2:
                f_tam_spat = st.checkbox("Tam a späť (2× km)", value=True)
            with t3:
                f_spotreba = st.number_input(
                    "Spotreba (l/100 km)",
                    min_value=0.0,
                    max_value=30.0,
                    value=float(PREDVOLENA_SPOTREBA),
                    step=0.1,
                )
            with t4:
                predv_phm = float(
                    LEGISLATIVA["ČR"]["phm_benzin"]
                    if f_krajina.startswith("ČR")
                    else LEGISLATIVA["SR"]["phm_benzin"]
                )
                f_cena_phm = st.number_input(
                    "Cena paliva / l",
                    min_value=0.0,
                    max_value=200.0,
                    value=predv_phm,
                    step=0.05,
                )

            f_text = st.text_area("Text správy / poznámka pre Sondára")
            f_vynimka = st.checkbox(
                "Potvrdiť výnimku / krízový signál (posun z ČERVENEJ)", value=False
            )
            submitted = st.form_submit_button("Vyhodnotiť a uložiť dopyt")

            if submitted:
                eval_res = vyhodnot_text_sondara(f_sluzby, f_text)
                krajina_val = "ČR" if f_krajina.startswith("ČR") else "SR"
                mena_val = "CZK" if krajina_val == "ČR" else "EUR"
                partner_val = (f_partner or eval_res["partner"]).strip()
                miesto_val = (f_miesto or eval_res["miesto"] or partner_val).strip()
                sluzby_val = (f_sluzby or eval_res["sluzby"]).strip()
                datum_val = (f_datum or eval_res["datum_akcie"]).strip()
                hod_val = float(f_hodiny if f_hodiny is not None else eval_res["hodiny"])
                km_val = float(f_km if f_km is not None else eval_res["km"])
                suma_val = _vypocitaj_odhad_sumy(
                    hod_val,
                    km_val,
                    mena_val,
                    krajina=krajina_val,
                    sluzba=sluzby_val,
                    tam_a_spat=f_tam_spat,
                    spotreba_l_100km=f_spotreba,
                    cena_paliva=f_cena_phm,
                )
                zona_val = _urci_zonu_dopytu(
                    partner=partner_val,
                    miesto=miesto_val,
                    sluzby=sluzby_val,
                    datum_akcie=datum_val,
                    krizove_slova=eval_res["krizove_slova"],
                    vynimka_potvrdena=f_vynimka,
                    hodiny=hod_val,
                    km=km_val,
                    krajina=krajina_val,
                    text_spravy=f_text,
                    sluzba_od=f_sluzba_od,
                    tam_a_spat=f_tam_spat,
                    spotreba_l_100km=f_spotreba,
                    cena_paliva=f_cena_phm,
                )
                d_id, status_msg = uloz_alebo_zluc_dopyt(
                    {
                        "partner": partner_val,
                        "miesto": miesto_val,
                        "sluzby": sluzby_val,
                        "datum_akcie": datum_val,
                        "sluzba_od": f_sluzba_od,
                        "hodiny": hod_val,
                        "km": km_val,
                        "tam_a_spat": f_tam_spat,
                        "spotreba_l_100km": f_spotreba,
                        "cena_paliva": f_cena_phm,
                        "celkova_suma": suma_val,
                        "mena": mena_val,
                        "krajina": krajina_val,
                        "kanal": "manual",
                        "zona": zona_val,
                        "stav": "NOVÝ",
                        "zoznam": "dop",
                        "vynimka_potvrdena": f_vynimka,
                        "text_spravy": f_text,
                    }
                )
                if d_id is not None:
                    st.session_state["dopyty_aktivny_id"] = int(d_id)
                st.success(f"{status_msg} (ID: {d_id}, zóna: {_odznak_pre_zonu(zona_val)} {zona_val})")
                st.rerun()

    # Zoznam a predvyplnený formulár na dokončenie dopytu
    df = _nacitaj_dopyty(filter_zona=filter_zona, filter_zoznam=filter_zoznam)
    if df.empty:
        st.info("Pre zvolený filter zatiaľ nie sú k dispozícii žiadne dopyty.")
    else:
        zobrazene_stlpce = [
            c
            for c in [
                "id",
                "zona",
                "zoznam",
                "partner",
                "miesto",
                "sluzby",
                "datum_akcie",
                "sluzba_od",
                "sluzba_do",
                "hodiny",
                "km",
                "naklady_phm",
                "celkova_suma",
                "mena",
                "krajina",
                "kanal",
            ]
            if c in df.columns
        ]
        st.dataframe(df[zobrazene_stlpce], use_container_width=True, hide_index=True)

        id_zoznam = [int(x) for x in df["id"].tolist()]
        aktivny_id = st.session_state.get("dopyty_aktivny_id")
        if aktivny_id not in id_zoznam:
            aktivny_id = id_zoznam[0]
            st.session_state["dopyty_aktivny_id"] = aktivny_id

        def _format_dopyt_label(rec_id: int) -> str:
            sub = df[df["id"] == rec_id]
            if sub.empty:
                return f"#{rec_id}"
            r_item = sub.iloc[0]
            zn_kod = _normalizuj_kod_zony(r_item.get("zona"))
            partner_txt = str(r_item.get("partner") or r_item.get("miesto") or "Bez partnera").strip()
            dat_txt = str(r_item.get("datum_akcie") or "bez dátumu").strip()
            sl_txt = str(r_item.get("sluzby") or "").strip()
            return f"#{rec_id} {_odznak_pre_zonu(zn_kod)} {partner_txt} | {sl_txt} | {dat_txt}"

        vybrane_id = int(
            st.selectbox(
                "Predvyplnený formulár na dokončenie (vyberte dopyt)",
                options=id_zoznam,
                index=id_zoznam.index(aktivny_id),
                format_func=_format_dopyt_label,
                key="dopyty_vyber_selectbox",
            )
        )
        st.session_state["dopyty_aktivny_id"] = vybrane_id
        row = df[df["id"] == vybrane_id].iloc[0]

        chybajuce = _chybajuce_polia_dopytu(row)
        if chybajuce:
            st.info(
                f"📝 Formulár je predvyplnený pre dopyt **#{vybrane_id}** – na dokončenie doplňte alebo overte: **{', '.join(chybajuce)}**."
            )
        else:
            st.success(
                f"✅ Formulár je predvyplnený pre dopyt **#{vybrane_id}** a pripravený na potvrdenie alebo úpravu."
            )

        kontext = _celodenny_kontext_dna(
            str(row.get("datum_akcie") or ""),
            aktualny_dopyt_id=int(vybrane_id),
            lokalita=str(row.get("miesto") or row.get("partner") or ""),
            sluzby=str(row.get("sluzby") or ""),
            hodiny=float(row.get("hodiny") or 0.0),
            cas_zaciatku=str(row.get("sluzba_od") or ""),
            cesta_od=str(row.get("cesta_od") or ""),
            cesta_do=str(row.get("cesta_do") or ""),
        )
        if kontext["upozornenie"]:
            st.warning(f"📅 Celodenný kontext: {kontext['upozornenie']}")

        with st.form(f"form_uprav_dopyt_{vybrane_id}"):
            u_partner = st.text_input("Partner", value=str(row.get("partner") or ""))
            u_miesto = st.text_input("Miesto", value=str(row.get("miesto") or ""))
            u_sluzby = st.text_input("Služby", value=str(row.get("sluzby") or ""))

            uc1, uc2, uc3, uc4 = st.columns(4)
            with uc1:
                u_datum = st.text_input("Dátum akcie", value=str(row.get("datum_akcie") or ""))
            with uc2:
                u_sluzba_od = st.text_input("Služba od", value=str(row.get("sluzba_od") or "09:00"))
            with uc3:
                u_sluzba_do = st.text_input("Služba do", value=str(row.get("sluzba_do") or ""))
            with uc4:
                u_hodiny = st.number_input(
                    "Hodiny",
                    min_value=0.0,
                    max_value=48.0,
                    value=float(row.get("hodiny") or 0.0),
                    step=0.5,
                )

            uc_t1, uc_t2, uc_t3, uc_t4 = st.columns(4)
            with uc_t1:
                u_km = st.number_input(
                    "Km jednosmer",
                    min_value=0.0,
                    max_value=2000.0,
                    value=float(row.get("km") or 0.0),
                    step=5.0,
                )
            with uc_t2:
                u_tam_spat = st.checkbox("Tam a späť (2× km)", value=bool(row.get("tam_a_spat") or 0))
            with uc_t3:
                u_spotreba = st.number_input(
                    "Spotreba (l/100 km)",
                    min_value=0.0,
                    max_value=30.0,
                    value=float(row.get("spotreba_l_100km") or PREDVOLENA_SPOTREBA),
                    step=0.1,
                )
            with uc_t4:
                u_cena_phm = st.number_input(
                    "Cena paliva / l",
                    min_value=0.0,
                    max_value=200.0,
                    value=float(row.get("cena_paliva") or 1.65),
                    step=0.05,
                )

            uc_c1, uc_c2, uc_c3, uc_c4 = st.columns(4)
            with uc_c1:
                u_cesta_od = st.text_input("Cesta od", value=str(row.get("cesta_od") or ""))
            with uc_c2:
                u_cesta_do = st.text_input("Cesta do", value=str(row.get("cesta_do") or ""))
            with uc_c3:
                u_suma = st.number_input(
                    "Suma služby",
                    min_value=0.0,
                    max_value=1000000.0,
                    value=float(row.get("celkova_suma") or 0.0),
                    step=10.0,
                )
            with uc_c4:
                akt_zona = _normalizuj_kod_zony(row.get("zona") or "ORANZOVA")
                u_zona = st.selectbox(
                    "Zóna",
                    ZONY_SEMAFORA,
                    index=ZONY_SEMAFORA.index(akt_zona) if akt_zona in ZONY_SEMAFORA else 0,
                )

            uc5, uc6, uc7, uc8 = st.columns(4)
            with uc5:
                akt_zoz = str(row.get("zoznam") or "dop")
                u_zoznam = st.selectbox(
                    "Zoznam",
                    ZOZNAMY_DOPYTOV,
                    index=ZOZNAMY_DOPYTOV.index(akt_zoz) if akt_zoz in ZOZNAMY_DOPYTOV else 0,
                )
            with uc6:
                u_mena = st.selectbox(
                    "Mena",
                    ["EUR", "CZK"],
                    index=0 if str(row.get("mena") or "EUR") == "EUR" else 1,
                )
            with uc7:
                u_krajina = st.selectbox(
                    "Krajina",
                    ["SR", "ČR"],
                    index=0 if str(row.get("krajina") or "SR") == "SR" else 1,
                )
            with uc8:
                u_vynimka = st.checkbox(
                    "Výnimka potvrdená", value=bool(row.get("vynimka_potvrdena") or 0)
                )

            u_text = st.text_area("Text správy", value=str(row.get("text_spravy") or ""))

            b_save, b_green, b_del = st.columns(3)
            btn_save = b_save.form_submit_button("💾 Uložiť zmeny")
            btn_green = b_green.form_submit_button("🟢 Schváliť (ZELENÁ + GCAL / Fa)")
            btn_del = b_del.form_submit_button("🗑️ Zmazať dopyt")

            if btn_save or btn_green:
                if val is not None and hasattr(val, "zaznamenaj_rozhodnutie_super_bossa"):
                    try:
                        kluc = f"{u_datum}|{(u_partner or u_miesto).strip()}|{u_sluzby.strip()}|{u_krajina}"
                        val.zaznamenaj_rozhodnutie_super_bossa(kluc, schvalene=bool(u_vynimka or btn_green))
                    except Exception:
                        pass

                nova_zona = "ZELENA" if btn_green else _normalizuj_kod_zony(u_zona)
                if not btn_green and nova_zona == "ORANZOVA":
                    nova_zona = _urci_zonu_dopytu(
                        partner=u_partner,
                        miesto=u_miesto,
                        sluzby=u_sluzby,
                        datum_akcie=u_datum,
                        vynimka_potvrdena=u_vynimka,
                        hodiny=float(u_hodiny or 0.0),
                        km=float(u_km or 0.0),
                        krajina=u_krajina,
                        text_spravy=u_text,
                        sluzba_od=u_sluzba_od,
                        sluzba_do=u_sluzba_do,
                        cesta_od=u_cesta_od,
                        cesta_do=u_cesta_do,
                        tam_a_spat=u_tam_spat,
                        spotreba_l_100km=u_spotreba,
                        cena_paliva=u_cena_phm,
                    )

                km_ef = round(float(u_km or 0.0) * (2.0 if u_tam_spat else 1.0), 1)
                casy_prepocet = _vypocitaj_casy_sluzby_a_cesty(
                    datum_akcie=u_datum,
                    sluzba_od=u_sluzba_od,
                    hodiny=float(u_hodiny or 0.0),
                    km_efektivne=km_ef,
                )

                aktualny_payload = _normalizuj_polozku_dopytu(
                    {
                        "dopyt_id": int(vybrane_id),
                        "partner": u_partner,
                        "miesto": u_miesto,
                        "sluzby": u_sluzby,
                        "datum_akcie": u_datum,
                        "sluzba_od": u_sluzba_od,
                        "sluzba_do": (u_sluzba_do or "").strip() or casy_prepocet["sluzba_do"],
                        "cesta_od": (u_cesta_od or "").strip() or casy_prepocet["cesta_od"],
                        "cesta_do": (u_cesta_do or "").strip() or casy_prepocet["cesta_do"],
                        "hodiny": u_hodiny,
                        "km": u_km,
                        "tam_a_spat": u_tam_spat,
                        "spotreba_l_100km": u_spotreba,
                        "cena_paliva": u_cena_phm,
                        "celkova_suma": (
                            u_suma
                            if u_suma > 0
                            else _vypocitaj_odhad_sumy(
                                u_hodiny,
                                u_km,
                                u_mena,
                                krajina=u_krajina,
                                sluzba=u_sluzby,
                                tam_a_spat=u_tam_spat,
                                spotreba_l_100km=u_spotreba,
                                cena_paliva=u_cena_phm,
                            )
                        ),
                        "mena": u_mena,
                        "krajina": u_krajina,
                        "kanal": str(row.get("kanal") or "email"),
                        "zona": nova_zona,
                        "stav": (
                            "SCHVÁLENÉ"
                            if nova_zona == "ZELENA"
                            else str(row.get("stav") or "ROZPRACOVANÉ")
                        ),
                        "zoznam": u_zoznam,
                        "vynimka_potvrdena": u_vynimka,
                        "text_spravy": u_text,
                        "thread_key": str(row.get("thread_key") or ""),
                    }
                )
                _, msg_u = uloz_alebo_zluc_dopyt(aktualny_payload)
                st.success(f"{msg_u} (zóna: {_odznak_pre_zonu(nova_zona)} {nova_zona}).")

                if nova_zona == "ZELENA":
                    ok_gcal, msg_gcal = _spust_zapis_do_gcal_po_zelenej(aktualny_payload)
                    st.info(msg_gcal if ok_gcal else f"GCAL: {msg_gcal}")

                if u_zoznam == "Fa" or (btn_green and u_zoznam == "Fa"):
                    ok_fa, msg_fa = _prenes_do_fakturacie(aktualny_payload)
                    if ok_fa:
                        st.success(msg_fa)
                    else:
                        st.warning(msg_fa)

                st.rerun()

            if btn_del:
                try:
                    with _db_spojenie() as conn:
                        conn.execute("DELETE FROM dopyty WHERE id = ?", (int(vybrane_id),))
                        conn.execute("DELETE FROM kniha_jazd WHERE dopyt_id = ?", (int(vybrane_id),))
                        conn.commit()
                    if st.session_state.get("dopyty_aktivny_id") == int(vybrane_id):
                        st.session_state.pop("dopyty_aktivny_id", None)
                    st.success(f"Dopyt ID {vybrane_id} (aj nadväzný záznam v knihe jázd) bol zmazaný.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Chyba pri mazaní: {exc}")

    # Diagnostický panel
    diag = get_posledne_diagnostiky()
    if diag:
        with st.expander(f"🛠️ Diagnostika modulu ({len(diag)})", expanded=False):
            for item in diag:
                st.text(f"[{item['cas']}] [{item['uroven']}] ({item['zdroj']}) {item['sprava']}")
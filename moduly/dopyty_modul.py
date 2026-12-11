from __future__ import annotations

import datetime as dt
import email
from email.header import decode_header
from email.utils import parsedate_to_datetime
import hashlib
import imaplib
import json
import os
import re
import threading
import time
import unicodedata
from typing import Any

import pandas as pd
import streamlit as st

from databaze import get_connection

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_DIR = os.path.join(BASE_DIR, "Archív")
SMS_FILE = os.path.join(ARCHIVE_DIR, "sms_vstup.json")
GCAL_FEEDBACK_FILE = os.path.join(ARCHIVE_DIR, "gcal_spatna_vazba.json")
IDOKLADY_PODKLADY_FILE = os.path.join(ARCHIVE_DIR, "idoklady_podklady.json")

INTERVAL_HODIN = 2.0
DENNY_LIMIT_HODIN = 6.0
MAX_DIAGNOSTIK = 10

_BG_THREAD_LOCK = threading.Lock()
_BG_THREAD_STARTED = False
_ZAZNAMNIK_DIAGNOSTIKY: list[dict[str, str]] = []

# Voliteľné externé moduly
try:
    from validator import EtienAsistentValidator  # type: ignore
except Exception:
    EtienAsistentValidator = None  # type: ignore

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
    from difflib import SequenceMatcher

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

    hodiny = DENNY_LIMIT_HODIN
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


def _urci_zonu_dopytu(
    partner: str,
    miesto: str,
    sluzby: str,
    datum_akcie: str,
    krizove_slova: list[str] | None = None,
    vynimka_potvrdena: bool = False,
) -> str:
    """Určí zónu semafora: CERVENA, ORANZOVA, ZLTA alebo ZELENA."""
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

    sluzby_casti = [k.title() for k in najdene_klucove if k in {
        "supervizia", "vzdelavanie", "konzultacia", "intervencia",
        "kazuistika", "koucing", "ubytovanie", "vyjazd", "kurz",
    }]
    sluzby = ", ".join(dict.fromkeys(sluzby_casti)) or (subject or "").strip()

    je_relevantny = len(najdene_klucove) > 0 or len(najdene_krizove) > 0 or bool(partner)
    navrh_zony = _urci_zonu_dopytu(
        partner=partner,
        miesto=miesto,
        sluzby=sluzby,
        datum_akcie=datum_akcie,
        krizove_slova=najdene_krizove,
        vynimka_potvrdena=False,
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
    """Zjednotí kanonický slovník dopytu naprieč modulmi."""
    partner = str(raw.get("partner") or raw.get("org") or raw.get("organizacia") or "").strip()
    miesto = str(raw.get("miesto") or raw.get("lokalita") or partner).strip()
    sluzby = str(raw.get("sluzby") or raw.get("sluzba") or raw.get("predmet") or "").strip()
    datum_akcie = str(
        raw.get("datum_akcie") or raw.get("datum_zisteny") or raw.get("datum") or ""
    ).strip()

    try:
        hodiny = float(raw.get("hodiny") if raw.get("hodiny") is not None else DENNY_LIMIT_HODIN)
    except Exception:
        hodiny = DENNY_LIMIT_HODIN

    try:
        km = float(raw.get("km") if raw.get("km") is not None else 0.0)
    except Exception:
        km = 0.0

    try:
        celkova_suma = float(
            raw.get("celkova_suma") if raw.get("celkova_suma") is not None else raw.get("suma") or 0.0
        )
    except Exception:
        celkova_suma = 0.0

    krajina_raw = str(raw.get("krajina") or "").strip()
    mena_raw = str(raw.get("mena") or "").strip()
    if not krajina_raw or not mena_raw:
        krajina_det, mena_det = _detekuj_krajinu_a_menu(
            f"{partner} {miesto} {sluzby} {raw.get('text_spravy', '')}",
            partner=partner,
        )
        krajina = krajina_raw or krajina_det
        mena = mena_raw or mena_det
    else:
        krajina = krajina_raw
        mena = mena_raw

    kanal = str(raw.get("kanal") or raw.get("zdroj_kanal") or "email").strip().lower()
    zona = str(raw.get("zona") or "").strip().upper()
    if zona not in ZONY_SEMAFORA:
        zona = _urci_zonu_dopytu(
            partner=partner,
            miesto=miesto,
            sluzby=sluzby,
            datum_akcie=datum_akcie,
            vynimka_potvrdena=bool(raw.get("vynimka_potvrdena", False)),
        )

    return {
        "dopyt_id": raw.get("dopyt_id") or raw.get("id"),
        "partner": partner,
        "miesto": miesto,
        "sluzby": sluzby,
        "datum_akcie": datum_akcie,
        "hodiny": round(hodiny, 2),
        "km": round(km, 1),
        "celkova_suma": round(celkova_suma, 2),
        "mena": mena,
        "krajina": krajina,
        "kanal": kanal,
        "zona": zona,
        "stav": str(raw.get("stav") or "NOVÝ").strip(),
        "zoznam": str(raw.get("zoznam") or "dop").strip(),
        "vynimka_potvrdena": bool(raw.get("vynimka_potvrdena", False)),
        "text_spravy": str(raw.get("text_spravy") or raw.get("body") or "").strip(),
        "thread_key": str(raw.get("thread_key") or "").strip(),
    }


def _ensure_column(conn: Any, table: str, column: str, col_type: str) -> None:
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    existujuce = {row[1] for row in cur.fetchall()}
    if column not in existujuce:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")


def init_db() -> None:
    """Inicializuje a bezpečne migruje tabuľky pre dopyty, vlákna, notifikácie a spracované správy."""
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS dopyty (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    partner TEXT,
                    miesto TEXT,
                    sluzby TEXT,
                    datum_akcie TEXT,
                    hodiny REAL DEFAULT 6.0,
                    km REAL DEFAULT 0.0,
                    celkova_suma REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    kanal TEXT DEFAULT 'email',
                    zona TEXT DEFAULT 'ORANZOVA',
                    stav TEXT DEFAULT 'NOVÝ',
                    zoznam TEXT DEFAULT 'dop',
                    vynimka_potvrdena INTEGER DEFAULT 0,
                    text_spravy TEXT,
                    thread_key TEXT,
                    message_id TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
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
            _ensure_column(conn, "dopyty", "miesto", "TEXT")
            _ensure_column(conn, "dopyty", "sluzby", "TEXT")
            _ensure_column(conn, "dopyty", "datum_akcie", "TEXT")
            _ensure_column(conn, "dopyty", "hodiny", "REAL DEFAULT 6.0")
            _ensure_column(conn, "dopyty", "km", "REAL DEFAULT 0.0")
            _ensure_column(conn, "dopyty", "celkova_suma", "REAL DEFAULT 0.0")
            _ensure_column(conn, "dopyty", "mena", "TEXT DEFAULT 'EUR'")
            _ensure_column(conn, "dopyty", "krajina", "TEXT DEFAULT 'SR'")
            _ensure_column(conn, "dopyty", "kanal", "TEXT DEFAULT 'email'")
            _ensure_column(conn, "dopyty", "zona", "TEXT DEFAULT 'ORANZOVA'")
            _ensure_column(conn, "dopyty", "stav", "TEXT DEFAULT 'NOVÝ'")
            _ensure_column(conn, "dopyty", "zoznam", "TEXT DEFAULT 'dop'")
            _ensure_column(conn, "dopyty", "vynimka_potvrdena", "INTEGER DEFAULT 0")
            _ensure_column(conn, "dopyty", "text_spravy", "TEXT")
            _ensure_column(conn, "dopyty", "thread_key", "TEXT")
            _ensure_column(conn, "dopyty", "message_id", "TEXT")
            _ensure_column(conn, "dopyty", "updated_at", "TEXT")
            conn.commit()
    except Exception as exc:
        _zaznamenaj_diagnostiku("init_db", "CHYBA", str(exc))


def _zapis_notifikaciu(dopyt_id: int | None, titulok: str, sprava: str, uroven: str = "INFO") -> None:
    try:
        with get_connection() as conn:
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


def _vypocitaj_odhad_sumy(hodiny: float, km: float, mena: str) -> float:
    sadzba_hod = 950.0 if mena == "CZK" else 45.0
    sadzba_km = 12.0 if mena == "CZK" else 0.45
    return round(max(0.0, hodiny) * sadzba_hod + max(0.0, km) * sadzba_km, 2)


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
        "hodiny": norm["hodiny"],
        "km": norm["km"],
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
    """Zapíše alebo aktualizuje podklad vo vnutorne_faktury a prepojí na fakturacia_modul."""
    norm = _normalizuj_polozku_dopytu(polozka)
    suma = norm["celkova_suma"] if norm["celkova_suma"] > 0 else _vypocitaj_odhad_sumy(
        norm["hodiny"], norm["km"], norm["mena"]
    )
    norm["celkova_suma"] = suma

    try:
        with get_connection() as conn:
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
                        norm["km"],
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
                        norm["km"],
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
    """Uloží nový dopyt alebo zlúči aktualizáciu do otvoreného vlákna."""
    init_db()
    norm = _normalizuj_polozku_dopytu(polozka)
    if norm["celkova_suma"] <= 0:
        norm["celkova_suma"] = _vypocitaj_odhad_sumy(norm["hodiny"], norm["km"], norm["mena"])

    teraz = dt.datetime.now().isoformat(timespec="seconds")
    thread_key = norm["thread_key"] or ocisti_a_normalizuj_text(
        f"{norm['partner']} {norm['sluzby']} {norm['datum_akcie']}"
    )[:120]

    try:
        with get_connection() as conn:
            cur = conn.cursor()
            if norm["dopyt_id"] is not None:
                cur.execute(
                    """
                    UPDATE dopyty
                    SET partner = ?, miesto = ?, sluzby = ?, datum_akcie = ?,
                        hodiny = ?, km = ?, celkova_suma = ?, mena = ?, krajina = ?,
                        kanal = ?, zona = ?, stav = ?, zoznam = ?,
                        vynimka_potvrdena = ?, text_spravy = ?, thread_key = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        norm["partner"],
                        norm["miesto"],
                        norm["sluzby"],
                        norm["datum_akcie"],
                        norm["hodiny"],
                        norm["km"],
                        norm["celkova_suma"],
                        norm["mena"],
                        norm["krajina"],
                        norm["kanal"],
                        norm["zona"],
                        norm["stav"],
                        norm["zoznam"],
                        1 if norm["vynimka_potvrdena"] else 0,
                        norm["text_spravy"],
                        thread_key,
                        teraz,
                        norm["dopyt_id"],
                    ),
                )
                conn.commit()
                return int(norm["dopyt_id"]), "Aktualizované"

            # Skús zlúčiť do otvoreného vlákna, ak existuje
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
                    nova_suma = _vypocitaj_odhad_sumy(nove_hod, nove_km, norm["mena"])
                    spojeny_text = "\n---\n".join(
                        [t for t in [str(row[4] or "").strip(), norm["text_spravy"]] if t]
                    )
                    nova_zona = _urci_zonu_dopytu(
                        partner=norm["partner"],
                        miesto=norm["miesto"],
                        sluzby=norm["sluzby"],
                        datum_akcie=norm["datum_akcie"],
                        vynimka_potvrdena=norm["vynimka_potvrdena"],
                    )
                    if str(row[5] or "") == "CERVENA" and not norm["vynimka_potvrdena"]:
                        nova_zona = "CERVENA"

                    cur.execute(
                        """
                        UPDATE dopyty
                        SET partner = COALESCE(NULLIF(?, ''), partner),
                            miesto = COALESCE(NULLIF(?, ''), miesto),
                            sluzby = COALESCE(NULLIF(?, ''), sluzby),
                            datum_akcie = COALESCE(NULLIF(?, ''), datum_akcie),
                            hodiny = ?, km = ?, celkova_suma = ?,
                            mena = ?, krajina = ?, zona = ?, text_spravy = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            norm["partner"],
                            norm["miesto"],
                            norm["sluzby"],
                            norm["datum_akcie"],
                            nove_hod,
                            nove_km,
                            nova_suma,
                            norm["mena"],
                            norm["krajina"],
                            nova_zona,
                            spojeny_text,
                            teraz,
                            exist_id,
                        ),
                    )
                    conn.commit()
                    return exist_id, "Zlúčené do vlákna"

            cur.execute(
                """
                INSERT INTO dopyty
                (partner, miesto, sluzby, datum_akcie, hodiny, km, celkova_suma,
                 mena, krajina, kanal, zona, stav, zoznam, vynimka_potvrdena,
                 text_spravy, thread_key, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm["partner"],
                    norm["miesto"],
                    norm["sluzby"],
                    norm["datum_akcie"],
                    norm["hodiny"],
                    norm["km"],
                    norm["celkova_suma"],
                    norm["mena"],
                    norm["krajina"],
                    norm["kanal"],
                    norm["zona"],
                    norm["stav"],
                    norm["zoznam"],
                    1 if norm["vynimka_potvrdena"] else 0,
                    norm["text_spravy"],
                    thread_key,
                    teraz,
                    teraz,
                ),
            )
            conn.commit()
            new_id = int(cur.lastrowid)
            return new_id, "Uložené"
    except Exception as exc:
        _zaznamenaj_diagnostiku("uloz_alebo_zluc_dopyt", "CHYBA", str(exc))
        return None, f"Chyba uloženia: {exc}"


def _oznac_spravu_ako_spracovanu(sprava_hash: str, kanal: str, dopyt_id: int | None) -> None:
    try:
        with get_connection() as conn:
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
        with get_connection() as conn:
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
    """Bezpečne načíta najnovšie správy z IMAP schránky v režime len na čítanie."""
    host = os.environ.get("IMAP_HOST", "").strip()
    user = os.environ.get("IMAP_USER", "").strip()
    password = os.environ.get("IMAP_PASSWORD", "").strip()
    if not host or not user or not password:
        return []

    port = int(os.environ.get("IMAP_PORT", "993"))
    mailbox = os.environ.get("IMAP_MAILBOX", "INBOX").strip() or "INBOX"
    vysledky: list[dict[str, Any]] = []

    try:
        mail = imaplib.IMAP4_SSL(host, port, timeout=15)
        try:
            mail.login(user, password)
            mail.select(mailbox, readonly=True)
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

    for spr in spravy:
        kanal = str(spr.get("kanal") or "email").strip().lower()
        subj = str(spr.get("subject") or spr.get("predmet") or "").strip()
        body = str(spr.get("body") or spr.get("text") or spr.get("text_spravy") or "").strip()
        msg_id = str(spr.get("message_id") or "").strip()

        raw_hash = hashlib.sha256(f"{kanal}|{msg_id}|{subj}|{body}".encode("utf-8")).hexdigest()
        if _je_sprava_uz_spracovana(raw_hash):
            continue

        hodnotenie = vyhodnot_text_sondara(subj, body)
        if not hodnotenie["je_relevantny"]:
            _oznac_spravu_ako_spracovanu(raw_hash, kanal, None)
            continue

        polozka = _normalizuj_polozku_dopytu(
            {
                "partner": hodnotenie["partner"],
                "miesto": hodnotenie["miesto"],
                "sluzby": hodnotenie["sluzby"],
                "datum_akcie": hodnotenie["datum_akcie"],
                "hodiny": hodnotenie["hodiny"],
                "km": hodnotenie["km"],
                "krajina": hodnotenie["krajina"],
                "mena": hodnotenie["mena"],
                "kanal": kanal,
                "zona": hodnotenie["navrh_zony"],
                "stav": "NOVÝ",
                "zoznam": "dop",
                "text_spravy": _ocisti_telo_spravy(body) or subj,
            }
        )
        dopyt_id, vysl = uloz_alebo_zluc_dopyt(polozka)
        _oznac_spravu_ako_spracovanu(raw_hash, kanal, dopyt_id)
        if dopyt_id is not None:
            ulozenych += 1
            uroven = "KRIZA" if polozka["zona"] == "CERVENA" else "INFO"
            _zapis_notifikaciu(
                dopyt_id,
                f"[{polozka['zona']}] {polozka['partner'] or 'Nový dopyt'} ({vysl})",
                f"{polozka['sluzby']} | {polozka['datum_akcie'] or 'bez dátumu'} | {polozka['hodiny']} h",
                uroven=uroven,
            )

    return ulozenych


def _slucka_pozadia() -> None:
    """Vlákno na pozadí pre pravidelnú kontrolu správ bez blokovania hlavného vlákna."""
    if os.environ.get("ETIEN_DISABLE_BG_POLLER", "").strip() == "1":
        return
    try:
        interval_sec = float(os.environ.get("ETIEN_POLL_INTERVAL_SEC", str(INTERVAL_HODIN * 3600.0)))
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


def _celodenny_kontext_dna(datum_akcie: str, aktualny_dopyt_id: int | None = None) -> dict[str, Any]:
    """Skontroluje ostatné dopyty v rovnaký deň kvôli hodinám a nadväznosti trás."""
    if not datum_akcie:
        return {"pocet": 0, "hodiny_spolu": 0.0, "miesta": [], "upozornenie": ""}

    try:
        with get_connection() as conn:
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
        return {"pocet": 0, "hodiny_spolu": 0.0, "miesta": [], "upozornenie": ""}

    hodiny_spolu = sum(float(r[3] or 0.0) for r in rows)
    miesta = [str(r[2] or r[1] or "").strip() for r in rows if (r[2] or r[1])]
    upozornenie = ""
    if hodiny_spolu > DENNY_LIMIT_HODIN:
        upozornenie = f"Súčet ostatných položiek v deň {datum_akcie} je {hodiny_spolu:.1f} h (nad limit {DENNY_LIMIT_HODIN:.1f} h)."
    elif len(miesta) >= 1:
        upozornenie = f"V deň {datum_akcie} už existuje záznam ({', '.join(miesta)}) – zvážte reťazenie trasy."

    return {
        "pocet": len(rows),
        "hodiny_spolu": round(hodiny_spolu, 2),
        "miesta": miesta,
        "upozornenie": upozornenie,
    }


def _nacitaj_dopyty(filter_zona: str = "Všetky", filter_zoznam: str = "Všetky") -> pd.DataFrame:
    init_db()
    query = "SELECT * FROM dopyty WHERE 1=1"
    params: list[Any] = []
    if filter_zona and filter_zona != "Všetky":
        query += " AND zona = ?"
        params.append(filter_zona)
    if filter_zoznam and filter_zoznam != "Všetky":
        query += " AND zoznam = ?"
        params.append(filter_zoznam)
    query += " ORDER BY id DESC"

    try:
        with get_connection() as conn:
            return pd.read_sql_query(query, conn, params=params)
    except Exception as exc:
        _zaznamenaj_diagnostiku("nacitaj_dopyty", "CHYBA", str(exc))
        return pd.DataFrame()


def render() -> None:
    """Hlavné Streamlit rozhranie pre Sondára, čakáreň dopytov, 4 zóny semafora a diagnostiku."""
    init_db()
    _spusti_24_7_pozadie()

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

    # Notifikácie
    try:
        with get_connection() as conn:
            notif_df = pd.read_sql_query(
                "SELECT id, dopyt_id, titulok, sprava, uroven, created_at FROM notifikacie WHERE precitane = 0 ORDER BY id DESC LIMIT 5",
                conn,
            )
    except Exception:
        notif_df = pd.DataFrame()

    if not notif_df.empty:
        with st.expander(f"🔔 Neprečítané notifikácie ({len(notif_df)})", expanded=False):
            for _, nr in notif_df.iterrows():
                st.write(f"**[{nr['uroven']}] {nr['titulok']}** – {nr['sprava']} ({nr['created_at']})")
            if st.button("Označiť notifikácie ako prečítané"):
                try:
                    with get_connection() as conn:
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
            f_sluzby = st.text_input("Služba / predmet")
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                f_datum = st.text_input("Dátum akcie (YYYY-MM-DD)", value=dt.date.today().isoformat())
            with c2:
                f_hodiny = st.number_input("Hodiny", min_value=0.0, max_value=48.0, value=DENNY_LIMIT_HODIN, step=0.5)
            with c3:
                f_km = st.number_input("Kilometre (km)", min_value=0.0, max_value=2000.0, value=0.0, step=5.0)
            with c4:
                f_krajina = st.selectbox("Krajina / mena", ["SR (EUR)", "ČR (CZK)"], index=0)

            f_text = st.text_area("Text správy / poznámka pre Sondára")
            f_vynimka = st.checkbox("Potvrdiť výnimku / krízový signál (posun z ČERVENEJ)", value=False)
            submitted = st.form_submit_button("Vyhodnotiť a uložiť dopyt")

            if submitted:
                eval_res = vyhodnot_text_sondara(f_sluzby, f_text)
                krajina_val = "ČR" if f_krajina.startswith("ČR") else "SR"
                mena_val = "CZK" if krajina_val == "ČR" else "EUR"
                partner_val = (f_partner or eval_res["partner"]).strip()
                miesto_val = (f_miesto or eval_res["miesto"] or partner_val).strip()
                sluzby_val = (f_sluzby or eval_res["sluzby"]).strip()
                datum_val = (f_datum or eval_res["datum_akcie"]).strip()
                hod_val = float(f_hodiny or eval_res["hodiny"])
                km_val = float(f_km or eval_res["km"])
                suma_val = _vypocitaj_odhad_sumy(hod_val, km_val, mena_val)
                zona_val = _urci_zonu_dopytu(
                    partner=partner_val,
                    miesto=miesto_val,
                    sluzby=sluzby_val,
                    datum_akcie=datum_val,
                    krizove_slova=eval_res["krizove_slova"],
                    vynimka_potvrdena=f_vynimka,
                )
                d_id, status_msg = uloz_alebo_zluc_dopyt(
                    {
                        "partner": partner_val,
                        "miesto": miesto_val,
                        "sluzby": sluzby_val,
                        "datum_akcie": datum_val,
                        "hodiny": hod_val,
                        "km": km_val,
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
                st.success(f"{status_msg} (ID: {d_id}, zóna: {zona_val})")
                st.rerun()

    # Zoznam a spracovanie dopytov
    df = _nacitaj_dopyty(filter_zona=filter_zona, filter_zoznam=filter_zoznam)
    if df.empty:
        st.info("Pre zvolený filter zatiaľ nie sú k dispozícii žiadne dopyty.")
    else:
        st.dataframe(
            df[
                [
                    "id",
                    "zona",
                    "zoznam",
                    "partner",
                    "miesto",
                    "sluzby",
                    "datum_akcie",
                    "hodiny",
                    "km",
                    "celkova_suma",
                    "mena",
                    "krajina",
                    "kanal",
                ]
            ],
            use_container_width=True,
            hide_index=True,
        )

        vybrane_id = st.selectbox("Vybrať dopyt na úpravu / schválenie (ID)", options=df["id"].tolist())
        row = df[df["id"] == vybrane_id].iloc[0]

        kontext = _celodenny_kontext_dna(str(row.get("datum_akcie") or ""), aktualny_dopyt_id=int(vybrane_id))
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
                u_hodiny = st.number_input("Hodiny", min_value=0.0, max_value=48.0, value=float(row.get("hodiny") or 0.0), step=0.5)
            with uc3:
                u_km = st.number_input("Km", min_value=0.0, max_value=2000.0, value=float(row.get("km") or 0.0), step=5.0)
            with uc4:
                u_suma = st.number_input("Suma", min_value=0.0, max_value=1000000.0, value=float(row.get("celkova_suma") or 0.0), step=10.0)

            uc5, uc6, uc7, uc8 = st.columns(4)
            with uc5:
                akt_zona = str(row.get("zona") or "ORANZOVA")
                u_zona = st.selectbox("Zóna", ZONY_SEMAFORA, index=ZONY_SEMAFORA.index(akt_zona) if akt_zona in ZONY_SEMAFORA else 0)
            with uc6:
                akt_zoz = str(row.get("zoznam") or "dop")
                u_zoznam = st.selectbox("Zoznam", ZOZNAMY_DOPYTOV, index=ZOZNAMY_DOPYTOV.index(akt_zoz) if akt_zoz in ZOZNAMY_DOPYTOV else 0)
            with uc7:
                u_mena = st.selectbox("Mena", ["EUR", "CZK"], index=0 if str(row.get("mena") or "EUR") == "EUR" else 1)
            with uc8:
                u_krajina = st.selectbox("Krajina", ["SR", "ČR"], index=0 if str(row.get("krajina") or "SR") == "SR" else 1)

            u_vynimka = st.checkbox("Výnimka potvrdená", value=bool(row.get("vynimka_potvrdena") or 0))
            u_text = st.text_area("Text správy", value=str(row.get("text_spravy") or ""))

            b_save, b_green, b_del = st.columns(3)
            btn_save = b_save.form_submit_button("💾 Uložiť zmeny")
            btn_green = b_green.form_submit_button("🟢 Schváliť (ZELENÁ + GCAL / Fa)")
            btn_del = b_del.form_submit_button("🗑️ Zmazať dopyt")

            if btn_save or btn_green:
                nova_zona = "ZELENA" if btn_green else u_zona
                if not btn_green and u_zona == "ORANZOVA":
                    nova_zona = _urci_zonu_dopytu(
                        partner=u_partner,
                        miesto=u_miesto,
                        sluzby=u_sluzby,
                        datum_akcie=u_datum,
                        vynimka_potvrdena=u_vynimka,
                    )

                aktualny_payload = _normalizuj_polozku_dopytu(
                    {
                        "dopyt_id": int(vybrane_id),
                        "partner": u_partner,
                        "miesto": u_miesto,
                        "sluzby": u_sluzby,
                        "datum_akcie": u_datum,
                        "hodiny": u_hodiny,
                        "km": u_km,
                        "celkova_suma": u_suma if u_suma > 0 else _vypocitaj_odhad_sumy(u_hodiny, u_km, u_mena),
                        "mena": u_mena,
                        "krajina": u_krajina,
                        "kanal": str(row.get("kanal") or "email"),
                        "zona": nova_zona,
                        "stav": "SCHVÁLENÉ" if nova_zona == "ZELENA" else str(row.get("stav") or "ROZPRACOVANÉ"),
                        "zoznam": u_zoznam,
                        "vynimka_potvrdena": u_vynimka,
                        "text_spravy": u_text,
                        "thread_key": str(row.get("thread_key") or ""),
                    }
                )
                _, msg_u = uloz_alebo_zluc_dopyt(aktualny_payload)
                st.success(f"{msg_u} (zóna: {nova_zona}).")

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
                    with get_connection() as conn:
                        conn.execute("DELETE FROM dopyty WHERE id = ?", (int(vybrane_id),))
                        conn.commit()
                    st.success(f"Dopyt ID {vybrane_id} bol zmazaný.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Chyba pri mazaní: {exc}")

    # Diagnostický panel
    diag = get_posledne_diagnostiky()
    if diag:
        with st.expander(f"🛠️ Diagnostika modulu ({len(diag)})", expanded=False):
            for item in diag:

                st.text(f"[{item['cas']}] [{item['uroven']}] ({item['zdroj']}) {item['sprava']}")
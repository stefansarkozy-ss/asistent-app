# ==============================================================================
# moduly/dopyty_modul.py - 24/7 SONDÁR, ZÓNY SEMAFORA, NOTIFIKÁCIE & VALIDÁTOR
# ==============================================================================
from __future__ import annotations

import email
from email.header import decode_header
import hashlib
import imaplib
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

import pandas as pd
import streamlit as st

try:
    from databaze import get_connection
except Exception:
    def get_connection(db_path: str = "asistent.db") -> sqlite3.Connection:
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

try:
    from validator import EtienAsistentValidator
except Exception:
    EtienAsistentValidator = None  # type: ignore[misc, assignment]

try:
    from pravidla import (
        HODINOVE_SADZBY,
        KM_TAM,
        MESTA_CR,
        PRIEMERNA_RYCHLOST_KMH,
    )
except Exception:
    KM_TAM = {
        "jelka": 90,
        "cífer": 100,
        "piešťany": 160,
        "príbeta": 220,
        "šaľa": 130,
        "dss javorinská": 20,
        "pezinok": 50,
        "partizánske": 290,
        "trnava": 90,
        "nitra": 180,
        "brno": 260,
        "praha": 660,
        "bystřice nad pernštejnem": 220,
        "zlobice": 190,
        "orlová": 340,
        "trenčín": 240,
        "žilina": 400,
        "bratislava": 10,
    }
    MESTA_CR = {"brno", "praha", "bystřice nad pernštejnem", "zlobice", "orlová"}
    PRIEMERNA_RYCHLOST_KMH = 70
    HODINOVE_SADZBY = {
        "SR": {
            "Supervízia": 55.0,
            "Krízová intervencia": 70.0,
            "Vzdelávanie / Kurz": 80.0,
            "Konzultácia v teréne": 55.0,
            "Iné": 55.0,
        },
        "ČR": {
            "Supervízia": 1400.0,
            "Krízová intervencia": 1800.0,
            "Vzdelávanie / Kurz": 2000.0,
            "Konzultácia v teréne": 1400.0,
            "Iné": 1400.0,
        },
    }

# ==============================================================================
# SLOVNÍKY PREKLEPOV, KĽÚČOVÝCH SLOV, ZÓN SEMAFORA & ZOZNAMOV PO AKCII
# ==============================================================================
OPRAVY_PREKLEPOV: dict[str, str] = {
    "supwerviziu": "supervizia",
    "superviz": "supervizia",
    "supervzia": "supervizia",
    "superivzia": "supervizia",
    "skuponovu": "skupinovu",
    "skupinova": "skupinova",
    "konzulat": "konzultacia",
    "konzultac": "konzultacia",
    "konzultcia": "konzultacia",
    "intervenic": "intervencia",
    "intervenci": "intervencia",
    "vzdelavnie": "vzdelavanie",
    "vzdelavan": "vzdelavanie",
    "skoleni": "vzdelavanie",
    "kazuistik": "kazuistika",
    "kouc": "koucing",
    "coach": "koucing",
    "objednav": "objednavka",
    "objednavk": "objednavka",
    "potvrz": "potvrdit",
    "potvrdeni": "potvrdit",
    "tmerin": "termin",
    "termn": "termin",
    "vyjadz": "vyjazd",
    "ubytko": "ubytovanie",
    "noclah": "ubytovanie",
    "hod": "hodin",
    "hod.": "hodin",
    "kc": "czk",
    "kč": "czk",
}

KLUCove_SLOVA_PRAX: set[str] = {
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
    "sadzba",
    "faktura",
    "ubytovanie",
    "vyjazd",
    "dohoda",
    "potvrdit",
    "objednavka",
    "kurz",
    "km",
}

KRIZOVE_SLOVA: set[str] = {
    "kriza",
    "krizova",
    "krizovy",
    "akutne",
    "akutny",
    "urgentne",
    "okamzite",
    "zasah",
    "zavazny problem",
}

ZONY_SEMAFORA: dict[str, dict[str, str]] = {
    "ORANZOVA": {
        "ikona": "🟠",
        "nazov": "Oranžová — Doplniť chýbajúce",
        "popis": "Chýba kľúčový údaj (partner/organizácia, dátum, miesto alebo rozsah hodín).",
    },
    "ZLTA": {
        "ikona": "🟡",
        "nazov": "Žltá — Doladenie & návrhy",
        "popis": "Kľúčové údaje sú doplnené; prebieha doladenie, celodenný kontext alebo návrhy.",
    },
    "ZELENA": {
        "ikona": "🟢",
        "nazov": "Zelená — Komplet spracované",
        "popis": "Schválené a pripravené na uloženie a zápis do Google Kalendára.",
    },
    "CERVENA": {
        "ikona": "🔴",
        "nazov": "Červená — Reálna kríza / pravidlo",
        "popis": "Akútny podnet, kríza alebo výnimka z pravidla vyžadujúca pozornosť.",
    },
}

ZOZNAMY_PO_UKONCENI_AKCIE: list[tuple[str, str]] = [
    ("Fa", "Na fakturáciu (Fa)"),
    ("dop", "Doplniť podklady (dop)"),
    ("nedokončene", "Nedokončené (nedokončene)"),
    ("ARCHIV", "Archív / Uzavreté"),
]

_UZAVRETE_STAVY_PROTOKOLU: set[str] = {
    "Fa",
    "dop",
    "nedokončene",
    "ARCHIV",
    "VYMAZANE",
}

_DB_LOCK = threading.Lock()
_POZADIE_LOCK = threading.Lock()
_POZADIE_STARTED = False
_LAST_AUTO_CHECK_TS = 0.0
_LAST_STATUS_MSG = "24/7 Sondár pripravený."


def ocisti_a_normalizuj_text(text: str | None) -> str:
    """Odstráni diakritiku, zjednotí interpunkciu, malé písmená a známe preklepy."""
    if not text:
        return ""
    bez_diakritiky = "".join(
        ch
        for ch in unicodedata.normalize("NFKD", str(text))
        if not unicodedata.combining(ch)
    ).lower()
    bez_diakritiky = re.sub(r"[-_/]+", " ", bez_diakritiky)
    bez_diakritiky = re.sub(r"\s+", " ", bez_diakritiky).strip()
    if not bez_diakritiky:
        return ""

    slova: list[str] = []
    for token in bez_diakritiky.split(" "):
        opraveny = OPRAVY_PREKLEPOV.get(token, token)
        slova.append(opraveny)
    return " ".join(slova)


def _ma_podobne_klucove_slovo(
    token: str,
    cielove_slova: set[str],
    min_pomer: float = 0.84,
) -> bool:
    """Bezpečná kontrola preklepu len pre slová aspoň 6 znakov dlhé."""
    if len(token) < 6:
        return False
    for ciel in cielove_slova:
        if len(ciel) < 5:
            continue
        if abs(len(token) - len(ciel)) <= 2:
            if SequenceMatcher(None, token, ciel).ratio() >= min_pomer:
                return True
    return False


def vyhodnot_text_sondara(subject: str | None, body: str | None) -> dict[str, Any]:
    """Vyhodnotí dopyt s ohľadom na diakritiku, preklepy, kľúčové slová a krízu."""
    cisty_text = ocisti_a_normalizuj_text(f"{subject or ''} {body or ''}")
    tokeny = set(cisty_text.split())

    najdene_klucove = sorted(
        s
        for s in KLUCove_SLOVA_PRAX
        if (s in cisty_text if len(s) >= 3 else bool(re.search(rf"\b{re.escape(s)}\b", cisty_text)))
        or any(_ma_podobne_klucove_slovo(t, {s}) for t in tokeny)
    )
    najdene_krizove = sorted(
        s
        for s in KRIZOVE_SLOVA
        if (s in cisty_text if len(s) >= 3 else bool(re.search(rf"\b{re.escape(s)}\b", cisty_text)))
        or any(_ma_podobne_klucove_slovo(t, {s}) for t in tokeny)
    )

    je_relevantny = len(najdene_klucove) > 0 or len(najdene_krizove) > 0
    if najdene_krizove:
        navrh_zony = "CERVENA"
    elif je_relevantny:
        navrh_zony = "ZLTA"
    else:
        navrh_zony = "ORANZOVA"

    return {
        "je_relevantny": je_relevantny,
        "navrh_zony": navrh_zony,
        "klucove_slova": najdene_klucove,
        "krizove_slova": najdene_krizove,
        "normalizovany_text": cisty_text,
    }


def _detekuj_krajinu_menu_a_miesto(text_spojeny: str) -> tuple[str, str, str]:
    """Určí krajinu (SR/ČR), menu (EUR/CZK) a odhadované miesto podľa normalizovaného textu."""
    cisty = ocisti_a_normalizuj_text(text_spojeny)

    ma_czk = bool(re.search(r"\b(czk|kc|korun|koruny|korunach)\b", cisty))
    ma_cr = bool(re.search(r"\b(cr|ceska republika|cesko)\b", cisty))

    for mesto in sorted(MESTA_CR, key=len, reverse=True):
        m_ciste = ocisti_a_normalizuj_text(mesto)
        if m_ciste and re.search(rf"\b{re.escape(m_ciste)}\b", cisty):
            return "ČR", "CZK", mesto.title()

    if ma_czk or ma_cr:
        return "ČR", "CZK", "Klient ČR"

    for klic in sorted(KM_TAM.keys(), key=len, reverse=True):
        k_ciste = ocisti_a_normalizuj_text(klic)
        if k_ciste and re.search(rf"\b{re.escape(k_ciste)}\b", cisty):
            return "SR", "EUR", klic.title()

    return "SR", "EUR", ""


def _extrahuj_hodiny(text_spojeny: str, predvolene: float = 6.0) -> float:
    """Pokúsi sa extrahovať počet hodín z textu (vrátane zápisov bez diakritiky)."""
    cisty = ocisti_a_normalizuj_text(text_spojeny)
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:hodin|hod|h)\b", cisty)
    if m:
        try:
            val = float(m.group(1).replace(",", "."))
            if 0.5 <= val <= 40.0:
                return val
        except ValueError:
            pass
    return predvolene


def _extrahuj_datum_akcie(text_spojeny: str) -> str:
    """Pokúsi sa nájsť dátum (DD.MM.YYYY alebo YYYY-MM-DD) v texte."""
    m_iso = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text_spojeny)
    if m_iso:
        return m_iso.group(1)
    m_sk = re.search(r"\b(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d{2})\b", text_spojeny)
    if m_sk:
        den = int(m_sk.group(1))
        mes = int(m_sk.group(2))
        rok = int(m_sk.group(3))
        try:
            return datetime(rok, mes, den).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return datetime.now().strftime("%Y-%m-%d")


def _decode_mime_header(raw_val: str | None) -> str:
    if not raw_val:
        return ""
    parts = decode_header(raw_val)
    out: list[str] = []
    for data, charset in parts:
        if isinstance(data, bytes):
            enc = charset or "utf-8"
            try:
                out.append(data.decode(enc, errors="replace"))
            except LookupError:
                out.append(data.decode("utf-8", errors="replace"))
        else:
            out.append(str(data))
    return "".join(out).strip()


def _extract_email_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        plain_parts: list[str] = []
        html_parts: list[str] = []
        for part in msg.walk():
            c_disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in c_disp:
                continue
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(re.sub(r"<[^>]+>", " ", decoded))
        if plain_parts:
            return "\n".join(plain_parts).strip()
        if html_parts:
            return re.sub(r"\s+", " ", " ".join(html_parts)).strip()
        return ""
    payload = msg.get_payload(decode=True)
    if payload is None:
        return str(msg.get_payload() or "").strip()
    charset = msg.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace").strip()
    except LookupError:
        return payload.decode("utf-8", errors="replace").strip()


# ==============================================================================
# DATABÁZOVÁ VRSTVA PRE DOPYTY, VLÁKNA, ZÓNY, NOTIFIKÁCIE & SONDÁR LOG
# ==============================================================================
def init_db() -> None:
    """Inicializuje tabuľky pre dopyty, spracované správy Sondára a notifikácie."""
    with _DB_LOCK:
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS dopyty (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT,
                    thread_key TEXT,
                    datum_vytvorenia TEXT,
                    datum_akcie TEXT,
                    partner TEXT,
                    miesto TEXT,
                    krajina TEXT DEFAULT 'SR',
                    mena TEXT DEFAULT 'EUR',
                    sluzby TEXT,
                    hodiny REAL DEFAULT 6.0,
                    celkova_suma REAL DEFAULT 0.0,
                    stav TEXT DEFAULT 'ZLTA',
                    zona TEXT DEFAULT 'ZLTA',
                    poznamka TEXT,
                    celodenny_kontext TEXT DEFAULT ''
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sondar_spracovane_spravy (
                    msg_hash TEXT PRIMARY KEY,
                    message_id TEXT,
                    odosielatel TEXT,
                    predmet TEXT,
                    dopyt_id INTEGER,
                    spracovane_at TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS dopyty_notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    notif_key TEXT UNIQUE,
                    dopyt_id INTEGER,
                    zona TEXT DEFAULT 'ZLTA',
                    titulok TEXT,
                    sprava TEXT,
                    precitane INTEGER DEFAULT 0,
                    vytvorene_at TEXT
                )
                """
            )
            cur.execute("PRAGMA table_info(dopyty)")
            existujuce_stlpce = {row[1] for row in cur.fetchall()}
            pozadovane_stlpce = {
                "message_id": "TEXT",
                "thread_key": "TEXT",
                "datum_vytvorenia": "TEXT",
                "datum_akcie": "TEXT",
                "partner": "TEXT",
                "miesto": "TEXT",
                "krajina": "TEXT DEFAULT 'SR'",
                "mena": "TEXT DEFAULT 'EUR'",
                "sluzby": "TEXT",
                "hodiny": "REAL DEFAULT 6.0",
                "celkova_suma": "REAL DEFAULT 0.0",
                "stav": "TEXT DEFAULT 'ZLTA'",
                "zona": "TEXT DEFAULT 'ZLTA'",
                "poznamka": "TEXT",
                "celodenny_kontext": "TEXT DEFAULT ''",
            }
            for stlpec, typ_sql in pozadovane_stlpce.items():
                if stlpec not in existujuce_stlpce:
                    cur.execute(f"ALTER TABLE dopyty ADD COLUMN {stlpec} {typ_sql}")

            conn.commit()
        finally:
            conn.close()


def _urci_zonu_dopytu(
    partner: str | None,
    datum_akcie: str | None,
    miesto: str | None,
    hodiny: float,
    text_spojeny: str = "",
    aktualny_stav: str = "",
) -> tuple[str, list[str]]:
    """Určí zónu semafora (ČERVENÁ, ORANŽOVÁ, ŽLTÁ, ZELENÁ) a zoznam chýbajúcich/rizikových bodov."""
    vyhodnotenie = vyhodnot_text_sondara("", f"{partner or ''} {miesto or ''} {text_spojeny or ''}")
    dovody: list[str] = []

    if vyhodnotenie["krizove_slova"] or "CERVEN" in str(aktualny_stav or "").upper():
        dovody.append("Detekovaný akútny/krízový signál alebo výnimka z pravidla.")
        return "CERVENA", dovody

    chybajuce: list[str] = []
    if not (partner or "").strip() or partner.strip().lower() in {"neznáma organizácia", "neznama organizacia", "-"}:
        chybajuce.append("partner/organizácia")
    if not (datum_akcie or "").strip():
        chybajuce.append("dátum akcie")
    if not (miesto or "").strip():
        chybajuce.append("miesto/trasa")
    if float(hodiny or 0.0) <= 0.0:
        chybajuce.append("rozsah hodín")

    if chybajuce:
        dovody.append("Chýba: " + ", ".join(chybajuce))
        return "ORANZOVA", dovody

    if str(aktualny_stav or "").upper() in {"ZELENA", "SCHVÁLENÉ", "SCHVALENE", "UZAVRETÉ", "UZAVRETE"}:
        return "ZELENA", ["Komplet spracované a potvrdené."]

    dovody.append("Kľúčové údaje prítomné — pripravené na doladenie a celodenný kontext.")
    return "ZLTA", dovody


def _zapis_notifikaciu(
    dopyt_id: int | None,
    zona: str,
    titulok: str,
    sprava: str,
    notif_key: str | None = None,
) -> None:
    """Zapíše notifikáciu bez duplicity (len pri reálnych podnetoch / zmenách)."""
    init_db()
    key = notif_key or hashlib.sha256(
        f"{dopyt_id}|{zona}|{titulok}|{sprava}".encode("utf-8")
    ).hexdigest()[:24]
    with _DB_LOCK:
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT OR IGNORE INTO dopyty_notifikacie
                (notif_key, dopyt_id, zona, titulok, sprava, precitane, vytvorene_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    key,
                    dopyt_id,
                    zona,
                    titulok,
                    sprava,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            conn.commit()
        finally:
            conn.close()


def _spust_zapis_do_gcal_po_zelenej(dopyt_id: int, zaznam: dict[str, Any]) -> str:
    """Bezpečný hook pre zápis do Google Kalendára po schválení ZELENEJ zóny."""
    try:
        import gcal_sync_modul  # type: ignore[import-not-found]
        for fn_name in ("uloz_dopyt_do_kalendara", "vytvor_udalost_z_dopytu", "sync_dopyt"):
            fn = getattr(gcal_sync_modul, fn_name, None)
            if callable(fn):
                fn(dopyt_id, zaznam)
                return f"Zapísané do Google Kalendára (dopyt #{dopyt_id})."
    except Exception:
        pass
    return f"Dopyt #{dopyt_id} je v ZELENEJ zóne (pripravené na synchronizáciu s Google Kalendárom)."


def _odovzdaj_do_fakturacie_ak_treba(dopyt_id: int, zaznam: dict[str, Any], cielovy_stav: str) -> None:
    """Bezpečný hook na odovzdanie do fakturacia_modul.py pri zaradení do zoznamu 'Fa'."""
    if cielovy_stav != "Fa":
        return
    try:
        from moduly import fakturacia_modul  # type: ignore[import-not-found]
        for fn_name in ("pridaj_do_fakturacie", "vytvor_podklad_faktury", "uloz_do_fa"):
            fn = getattr(fakturacia_modul, fn_name, None)
            if callable(fn):
                fn(dopyt_id, zaznam)
                return
    except Exception:
        pass


# ==============================================================================
# SONDÁR — KONTROLA SCHRÁNKY, VLÁKIEN, DUPLICÍT A VALIDÁTORA
# ==============================================================================
def _vypocitaj_msg_hash(message_id: str, sender: str, subject: str, date_str: str) -> str:
    raw = f"{message_id.strip()}|{sender.strip().lower()}|{subject.strip().lower()}|{date_str.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _je_uz_spracovane(msg_hash: str, message_id: str) -> bool:
    init_db()
    with _DB_LOCK:
        conn = get_connection()
        try:
            cur = conn.cursor()
            row = cur.execute(
                "SELECT 1 FROM sondar_spracovane_spravy WHERE msg_hash = ? LIMIT 1",
                (msg_hash,),
            ).fetchone()
            if row:
                return True
            if message_id:
                row_mid = cur.execute(
                    "SELECT 1 FROM sondar_spracovane_spravy WHERE message_id = ? LIMIT 1",
                    (message_id,),
                ).fetchone()
                if row_mid:
                    return True
            return False
        finally:
            conn.close()


def _oznac_spravu_ako_spracovanu(
    msg_hash: str,
    message_id: str,
    sender: str,
    subject: str,
    dopyt_id: int | None,
) -> None:
    init_db()
    with _DB_LOCK:
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT OR IGNORE INTO sondar_spracovane_spravy
                (msg_hash, message_id, odosielatel, predmet, dopyt_id, spracovane_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_hash,
                    message_id,
                    sender,
                    subject,
                    dopyt_id,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            conn.commit()
        finally:
            conn.close()


def _spracuj_alebo_pripoj_dopyt(
    *,
    sender: str,
    subject: str,
    body: str,
    message_id: str = "",
    datum_akcie: str | None = None,
    partner: str | None = None,
    miesto: str | None = None,
    krajina: str | None = None,
    mena: str | None = None,
    hodiny: float | None = None,
    celodenny_kontext: str = "",
    validator: Any = None,
) -> tuple[str, int]:
    """Vytvorí nový dopyt alebo pripojí odpoveď k existujúcemu vláknu. Vráti ('NEW'|'THREAD'|'SKIP', id)."""
    init_db()
    spojeny_text = f"{subject or ''}\n{body or ''}".strip()
    vyhodnotenie = vyhodnot_text_sondara(subject, body)
    if not vyhodnotenie["je_relevantny"]:
        return "SKIP", 0

    det_krajina, det_mena, det_miesto = _detekuj_krajinu_menu_a_miesto(
        f"{partner or ''} {miesto or ''} {spojeny_text}"
    )
    final_krajina = (krajina or det_krajina or "SR").strip()
    final_mena = (mena or det_mena or ("CZK" if final_krajina == "ČR" else "EUR")).strip()
    final_miesto = (miesto or det_miesto or "").strip()
    final_partner = (partner or sender or "Neznáma organizácia").strip()
    final_hodiny = float(hodiny if hodiny is not None else _extrahuj_hodiny(spojeny_text, 6.0))
    final_datum = (datum_akcie or _extrahuj_datum_akcie(spojeny_text)).strip()

    sadzby_krajiny = HODINOVE_SADZBY.get("ČR" if final_mena == "CZK" else "SR", HODINOVE_SADZBY["SR"])
    sadzba = sadzby_krajiny.get("Supervízia", 55.0)
    if "kriz" in vyhodnotenie["normalizovany_text"]:
        sadzba = sadzby_krajiny.get("Krízová intervencia", sadzba)
    elif "vzdelav" in vyhodnotenie["normalizovany_text"] or "kurz" in vyhodnotenie["normalizovany_text"]:
        sadzba = sadzby_krajiny.get("Vzdelávanie / Kurz", sadzba)
    elif "konzultac" in vyhodnotenie["normalizovany_text"]:
        sadzba = sadzby_krajiny.get("Konzultácia v teréne", sadzba)
    suma = round(final_hodiny * sadzba, 2)

    if validator is not None:
        for fn_name in ("skontroluj_dopyt", "audit_dopytu", "vyhodnot"):
            fn = getattr(validator, fn_name, None)
            if callable(fn):
                try:
                    fn(
                        {
                            "partner": final_partner,
                            "miesto": final_miesto,
                            "krajina": final_krajina,
                            "mena": final_mena,
                            "hodiny": final_hodiny,
                            "datum_akcie": final_datum,
                            "text": spojeny_text,
                        }
                    )
                except Exception:
                    pass
                break

    cisty_predmet = re.sub(r"^(re|fw|fwd)\s*:\s*", "", subject or "", flags=re.IGNORECASE).strip()
    thread_key = ocisti_a_normalizuj_text(cisty_predmet or final_partner)[:120]

    zona, dovody = _urci_zonu_dopytu(
        partner=final_partner,
        datum_akcie=final_datum,
        miesto=final_miesto,
        hodiny=final_hodiny,
        text_spojeny=spojeny_text,
        aktualny_stav="CERVENA" if vyhodnotenie["krizove_slova"] else "",
    )

    with _DB_LOCK:
        conn = get_connection()
        try:
            cur = conn.cursor()
            existujuci = None
            if thread_key:
                existujuci = cur.execute(
                    "SELECT id, poznamka, stav, zona FROM dopyty WHERE thread_key = ? ORDER BY id DESC LIMIT 1",
                    (thread_key,),
                ).fetchone()

            if existujuci:
                dopyt_id = int(existujuci["id"])
                nova_poznamka = (
                    f"{existujuci['poznamka'] or ''}\n--- Aktualizácia ({datetime.now().strftime('%Y-%m-%d %H:%M')}) ---\n{spojeny_text[:1500]}"
                ).strip()
                nova_zona = "CERVENA" if vyhodnotenie["krizove_slova"] else (
                    existujuci["zona"] if existujuci["zona"] == "ZELENA" else zona
                )
                cur.execute(
                    """
                    UPDATE dopyty
                    SET datum_akcie = ?, miesto = ?, krajina = ?, mena = ?,
                        hodiny = ?, celkova_suma = ?, stav = ?, zona = ?, poznamka = ?
                    WHERE id = ?
                    """,
                    (
                        final_datum,
                        final_miesto or "",
                        final_krajina,
                        final_mena,
                        final_hodiny,
                        suma,
                        nova_zona,
                        nova_zona,
                        nova_poznamka,
                        dopyt_id,
                    ),
                )
                conn.commit()
                if nova_zona == "CERVENA":
                    _zapis_notifikaciu(
                        dopyt_id=dopyt_id,
                        zona="CERVENA",
                        titulok=f"Kríza / pravidlo vo vlákne #{dopyt_id}",
                        sprava="; ".join(dovody),
                        notif_key=f"thread-red-{dopyt_id}-{hashlib.sha256(spojeny_text.encode('utf-8')).hexdigest()[:10]}",
                    )
                return "THREAD", dopyt_id

            teraz = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            sluzby_popis = (subject or spojeny_text.splitlines()[0] if spojeny_text else "Dopyt z komunikácie")[:200]
            poznamka = f"ID: {message_id}\nOd: {sender}\n\n{body or subject}".strip()

            cur.execute(
                """
                INSERT INTO dopyty (
                    message_id, thread_key, datum_vytvorenia, datum_akcie,
                    partner, miesto, krajina, mena, sluzby, hodiny,
                    celkova_suma, stav, zona, poznamka, celodenny_kontext
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_id,
                    thread_key,
                    teraz,
                    final_datum,
                    final_partner,
                    final_miesto,
                    final_krajina,
                    final_mena,
                    sluzby_popis,
                    final_hodiny,
                    suma,
                    zona,
                    zona,
                    poznamka,
                    celodenny_kontext,
                ),
            )
            dopyt_id = int(cur.lastrowid)
            conn.commit()

            if zona == "CERVENA":
                _zapis_notifikaciu(
                    dopyt_id=dopyt_id,
                    zona="CERVENA",
                    titulok=f"ČERVENÁ zóna: {final_partner}",
                    sprava="; ".join(dovody) or "Vyžaduje okamžitú pozornosť.",
                    notif_key=f"new-red-{dopyt_id}",
                )
            elif zona == "ORANZOVA":
                _zapis_notifikaciu(
                    dopyt_id=dopyt_id,
                    zona="ORANZOVA",
                    titulok=f"Doplniť údaje: {final_partner}",
                    sprava="; ".join(dovody),
                    notif_key=f"new-orange-{dopyt_id}",
                )

            return "NEW", dopyt_id
        finally:
            conn.close()


def skontrolovat_imap_schranku(
    validator: Any = None,
    okno_hodin: int = 24,
) -> str:
    """Sondár: Prehľadá schránku za posledné okno_hodin (ignoruje stav prečítania), overí duplicity a spojí vlákna."""
    global _LAST_STATUS_MSG, _LAST_AUTO_CHECK_TS
    init_db()
    _LAST_AUTO_CHECK_TS = time.time()

    imap_host = (os.getenv("ETIEN_IMAP_HOST") or "imap.gmail.com").strip()
    imap_user = (os.getenv("ETIEN_IMAP_USER") or os.getenv("EMAIL_USER") or "").strip()
    imap_pass = (
        os.getenv("ETIEN_IMAP_PASS")
        or os.getenv("EMAIL_APP_PASS")
        or os.getenv("ETIEN_EMAIL_PASS")
        or ""
    ).strip()

    if not imap_user or not imap_pass:
        msg = (
            "ℹ️ Sondár bežal v lokálnom režime (nie sú nastavené premenné ETIEN_IMAP_USER / ETIEN_IMAP_PASS). "
            "Zóna semafora, duplicity aj notifikácie sú aktívne."
        )
        _LAST_STATUS_MSG = msg
        return msg

    val = validator
    if val is None and EtienAsistentValidator is not None:
        try:
            val = EtienAsistentValidator()
        except Exception:
            val = None

    pridane_count = 0
    aktualizovane_count = 0
    preskocene_count = 0

    mail: imaplib.IMAP4_SSL | None = None
    try:
        mail = imaplib.IMAP4_SSL(imap_host)
        mail.login(imap_user, imap_pass)
        mail.select("INBOX")

        since_date = (datetime.now() - timedelta(hours=max(1, int(okno_hodin)))).strftime("%d-%b-%Y")
        status, data = mail.search(None, f'(SINCE "{since_date}")')
        if status != "OK" or not data or not data[0]:
            msg = f"✅ Schránka skontrolovaná (okno {okno_hodin} h). Nové dopyty: 0 | Aktualizované vlákna: 0"
            _LAST_STATUS_MSG = msg
            return msg

        msg_nums = data[0].split()
        for num in msg_nums:
            st_fetch, msg_data = mail.fetch(num, "(RFC822)")
            if st_fetch != "OK" or not msg_data:
                continue
            raw_bytes: bytes | None = None
            for part in msg_data:
                if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                    raw_bytes = bytes(part[1])
                    break
            if not raw_bytes:
                continue

            parsed = email.message_from_bytes(raw_bytes)
            message_id = str(parsed.get("Message-ID") or "").strip()
            sender = _decode_mime_header(parsed.get("From"))
            subject = _decode_mime_header(parsed.get("Subject"))
            date_hdr = str(parsed.get("Date") or "").strip()
            body = _extract_email_body(parsed)

            msg_hash = _vypocitaj_msg_hash(message_id, sender, subject, date_hdr)
            if _je_uz_spracovane(msg_hash, message_id):
                preskocene_count += 1
                continue

            vysledok, dopyt_id = _spracuj_alebo_pripoj_dopyt(
                sender=sender,
                subject=subject,
                body=body,
                message_id=message_id,
                validator=val,
            )
            _oznac_spravu_ako_spracovanu(
                msg_hash=msg_hash,
                message_id=message_id,
                sender=sender,
                subject=subject,
                dopyt_id=dopyt_id if dopyt_id else None,
            )
            if vysledok == "NEW":
                pridane_count += 1
            elif vysledok == "THREAD":
                aktualizovane_count += 1

        msg = (
            f"✅ Schránka skontrolovaná (okno {okno_hodin} h, vrátane prečítaných). "
            f"Nové dopyty: {pridane_count} | Aktualizované vlákna: {aktualizovane_count} | Preskočené: {preskocene_count}"
        )
        _LAST_STATUS_MSG = msg
        return msg
    except Exception as exc:
        msg = f"⚠️ Chyba pri kontrole schránky: {exc}"
        _LAST_STATUS_MSG = msg
        return msg
    finally:
        if mail is not None:
            try:
                mail.logout()
            except Exception:
                pass


# ==============================================================================
# 24/7 VLÁKNO NA POZADÍ (PREDVOLENE KAŽDÉ 2 HODINY = 7200 SEKÚND)
# ==============================================================================
def _24_7_cyklus_krok() -> None:
    """Jeden autonómny cyklus na pozadí."""
    try:
        skontrolovat_imap_schranku()
    except Exception:
        pass


def _slucka_pozadia(interval_sekundy: int = 7200) -> None:
    """Beží nepretržite v pomocnom vlákne (predvolene každé 2 hodiny = 7200 s)."""
    bezpecny_interval = max(60, int(interval_sekundy))
    while True:
        time.sleep(bezpecny_interval)
        _24_7_cyklus_krok()


def _spusti_24_7_pozadie(interval_sekundy: int | None = None) -> None:
    """Spustí 24/7 vlákno na pozadí iba raz na proces."""
    global _POZADIE_STARTED
    if os.getenv("ETIEN_DISABLE_BG_POLLER", "").strip().lower() in {"1", "true", "yes", "ano"}:
        return

    env_interval = os.getenv("ETIEN_POLL_INTERVAL_SEC", "").strip()
    if interval_sekundy is not None:
        raw_sec = int(interval_sekundy)
    elif env_interval.isdigit():
        raw_sec = int(env_interval)
    else:
        raw_sec = 7200

    with _POZADIE_LOCK:
        if _POZADIE_STARTED:
            return
        _POZADIE_STARTED = True
        vlakno = threading.Thread(
            target=_slucka_pozadia,
            args=(raw_sec,),
            name="etien-24-7-dopyty-sondar",
            daemon=True,
        )
        vlakno.start()


def stav_pozadia_a_radaru() -> dict[str, Any]:
    """Vráti stručný stav pre bočnú lištu alebo pozadie."""
    _spusti_24_7_pozadie()
    return {
        "radar_stav": "Prediktívny radar: 100 % aktívny",
        "sondar_sprava": _LAST_STATUS_MSG,
        "posledna_kontrola": (
            datetime.fromtimestamp(_LAST_AUTO_CHECK_TS).strftime("%H:%M:%S")
            if _LAST_AUTO_CHECK_TS > 0
            else "čaká na cyklus"
        ),
    }


def vykresli_stav_radaru_v_bocnej_liste() -> None:
    """Vykreslí stručný stav radaru a pozadia v bočnej lište bez zahltenia hlavnej plochy."""
    stav = stav_pozadia_a_radaru()
    with st.sidebar:
        st.caption(f"🟢 {stav['radar_stav']}")
        st.caption(stav["sondar_sprava"])


# ==============================================================================
# ZARADENIE PO SKONČENÍ AKCIE, VYMAZANIE & ZOBRAZENIE PROTOKOLU DOPYT
# ==============================================================================
def nacitaj_otvorene_dopyty_protokolu() -> list[dict[str, Any]]:
    """Načíta dopyty, ktoré ešte neboli zaradené do zoznamu po akcii ani vymazané."""
    init_db()
    with _DB_LOCK:
        conn = get_connection()
        try:
            cur = conn.cursor()
            rows = cur.execute("SELECT * FROM dopyty ORDER BY id DESC").fetchall()
            otvorene: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                stav = str(d.get("stav") or "").strip()
                if stav not in _UZAVRETE_STAVY_PROTOKOLU:
                    otvorene.append(d)
            return otvorene
        finally:
            conn.close()


def zarad_dopyt_po_akcii(
    dopyt_id: int,
    cielovy_zoznam: str,
    poznamka_po_akcii: str = "",
) -> bool:
    """Zaradí ukončenú akciu/dopyt do zvoleného zoznamu ('Fa', 'dop', 'nedokončene', 'ARCHIV')."""
    init_db()
    with _DB_LOCK:
        conn = get_connection()
        try:
            cur = conn.cursor()
            row = cur.execute("SELECT * FROM dopyty WHERE id = ?", (int(dopyt_id),)).fetchone()
            if not row:
                return False
            d = dict(row)
            nova_poznamka = str(d.get("poznamka") or "").strip()
            if (poznamka_po_akcii or "").strip():
                cas_zapisu = datetime.now().strftime("%Y-%m-%d %H:%M")
                zaznam = f"[{cas_zapisu} -> {cielovy_zoznam}] {poznamka_po_akcii.strip()}"
                nova_poznamka = f"{nova_poznamka}\n{zaznam}".strip() if nova_poznamka else zaznam

            nova_zona = "ZELENA" if cielovy_zoznam in {"Fa", "ARCHIV"} else str(d.get("zona") or "ZLTA")
            cur.execute(
                """
                UPDATE dopyty
                SET stav = ?, zona = ?, poznamka = ?
                WHERE id = ?
                """,
                (cielovy_zoznam, nova_zona, nova_poznamka, int(dopyt_id)),
            )
            conn.commit()
            d["stav"] = cielovy_zoznam
            d["zona"] = nova_zona
            d["poznamka"] = nova_poznamka
        finally:
            conn.close()

    _odovzdaj_do_fakturacie_ak_treba(int(dopyt_id), d, cielovy_zoznam)
    return True


def vymaz_dopyt_po_precitani(dopyt_id: int) -> bool:
    """Po prečítaní odstráni irelevantný alebo nechcený dopyt z aktívneho protokolu."""
    init_db()
    with _DB_LOCK:
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE dopyty SET stav = 'VYMAZANE' WHERE id = ?",
                (int(dopyt_id),),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def _detekuj_kanal_a_zhrnutie(dopyt: dict[str, Any]) -> tuple[str, str]:
    """Vráti (kanál, stručné zhrnutie) pre prehľadnú kartu dopytu."""
    poznamka = str(dopyt.get("poznamka") or "")
    spojene = f"{dopyt.get('sluzby') or ''} {poznamka}".lower()
    if "whatsapp" in spojene:
        kanal = "WhatsApp"
    elif "messenger" in spojene:
        kanal = "Messenger"
    elif "sms" in spojene:
        kanal = "SMS"
    else:
        kanal = "E-mail"

    cisty_text = re.sub(r"^(ID:|Od:).*$", "", poznamka, flags=re.MULTILINE).strip()
    prvy_riadok = next((line.strip() for line in cisty_text.splitlines() if line.strip()), "")
    zhrnutie = (prvy_riadok or str(dopyt.get("sluzby") or "Nový dopyt")).strip()
    if len(zhrnutie) > 160:
        zhrnutie = zhrnutie[:157].rstrip() + "..."
    return kanal, zhrnutie


# ==============================================================================
# STREAMLIT ROZHRANIE MODULU DOPYTY
# ==============================================================================
def render() -> None:
    """Vykreslí protokol DOPYT (aktívne dopyty s dokončením a vymazaním) a doplnkové sekcie."""
    _spusti_24_7_pozadie()
    init_db()

    st.markdown("## 📋 Protokol DOPYT")

    aktivny_rezim_key = "etien_dokoncovany_dopyt_id"
    if aktivny_rezim_key not in st.session_state:
        st.session_state[aktivny_rezim_key] = None

    otvorene_dopyty = nacitaj_otvorene_dopyty_protokolu()

    if not otvorene_dopyty:
        st.info("Aktuálne nie sú v protokole žiadne otvorené dopyty na spracovanie.")
    else:
        for d in otvorene_dopyty:
            d_id = int(d["id"])
            partner = str(d.get("partner") or "Neznámy kontakt").strip()
            datum_akcie = str(d.get("datum_akcie") or d.get("datum_vytvorenia") or "").strip()
            kanal, zhrnutie = _detekuj_kanal_a_zhrnutie(d)
            sluzba = str(d.get("sluzby") or "Odborná spolupráca").strip()
            krajina = str(d.get("krajina") or "SR").strip()
            miesto = str(d.get("miesto") or "").strip()
            hodiny = float(d.get("hodiny") or 0.0)
            suma = float(d.get("celkova_suma") or 0.0)
            mena = str(d.get("mena") or "EUR").strip()

            with st.container(border=True):
                if st.session_state[aktivny_rezim_key] == d_id:
                    # STAV 2: Po kliknutí na „Dokončiť“ — zaradenie akcie do zoznamu po skončení
                    st.markdown(f"**{partner}** · {datum_akcie}")
                    volby_hodnoty = [k for k, _ in ZOZNAMY_PO_UKONCENI_AKCIE]
                    volby_popisy = {k: v for k, v in ZOZNAMY_PO_UKONCENI_AKCIE}
                    zvoleny_zoznam = st.selectbox(
                        "Zaradiť akciu po skončení do zoznamu:",
                        options=volby_hodnoty,
                        format_func=lambda x: volby_popisy.get(x, x),
                        key=f"zoznam_po_akcii_{d_id}",
                    )
                    poznamka_input = st.text_input(
                        "Poznámka k zaradeniu akcie (voliteľne)",
                        key=f"poznamka_po_akcii_{d_id}",
                    )
                    b_uloz, b_spat = st.columns(2)
                    with b_uloz:
                        if st.button("Uložiť a zaradiť", key=f"uloz_dopyt_{d_id}", type="primary"):
                            if zarad_dopyt_po_akcii(d_id, zvoleny_zoznam, poznamka_input):
                                st.session_state[aktivny_rezim_key] = None
                                st.rerun()
                    with b_spat:
                        if st.button("Späť", key=f"spat_dopyt_{d_id}"):
                            st.session_state[aktivny_rezim_key] = None
                            st.rerun()
                else:
                    # STAV 1: Pred kliknutím na „Dokončiť“ — prehľadné riadky + Dokončiť / Vymazať
                    st.markdown(f"**{partner}** · {datum_akcie}")
                    lokalita_cast = f" · {miesto} ({krajina})" if miesto else f" · {krajina}"
                    st.caption(f"Kanál: {kanal} · {sluzba}{lokalita_cast}")
                    st.write(zhrnutie)
                    st.caption(f"Rozsah: {hodiny:g} hod. · Orientačný výnos: {suma:.2f} {mena}")

                    b_dok, b_vym = st.columns(2)
                    with b_dok:
                        if st.button("Dokončiť", key=f"dokoncit_dopyt_{d_id}"):
                            st.session_state[aktivny_rezim_key] = d_id
                            st.rerun()
                    with b_vym:
                        if st.button("Vymazať", key=f"vymazat_dopyt_{d_id}"):
                            if vymaz_dopyt_po_precitani(d_id):
                                st.rerun()

    # Doplnkové nástroje (ručný sondár, notifikácie, manuálny vstup, prehľad všetkých záznamov)
    with st.expander("Sondár, notifikácie, nový dopyt a prehľad záznamov"):
        st.caption(_LAST_STATUS_MSG)

        with _DB_LOCK:
            conn = get_connection()
            try:
                neprecitane = conn.execute(
                    "SELECT * FROM dopyty_notifikacie WHERE precitane = 0 ORDER BY id DESC"
                ).fetchall()
            finally:
                conn.close()

        if neprecitane:
            st.markdown(f"**Neprečítané notifikácie ({len(neprecitane)})**")
            for n in neprecitane:
                row_dict = dict(n)
                nid = int(row_dict["id"])
                zona = str(row_dict.get("zona") or "ZLTA")
                ikona = ZONY_SEMAFORA.get(zona, ZONY_SEMAFORA["ZLTA"])["ikona"]
                c1, c2 = st.columns([5, 1.5])
                with c1:
                    st.markdown(f"**{ikona} {row_dict.get('titulok') or 'Upozornenie'}** — {row_dict.get('sprava') or ''}")
                with c2:
                    if st.button("Prečítané", key=f"read_notif_{nid}"):
                        with _DB_LOCK:
                            c_upd = get_connection()
                            try:
                                c_upd.execute(
                                    "UPDATE dopyty_notifikacie SET precitane = 1 WHERE id = ?",
                                    (nid,),
                                )
                                c_upd.commit()
                            finally:
                                c_upd.close()
                        st.rerun()

        if st.button("Spustiť kontrolu schránky a vlákien (Sondár)", type="primary"):
            vysledok_text = skontrolovat_imap_schranku()
            st.success(vysledok_text)
            st.rerun()

        st.divider()
        st.markdown("**Nový dopyt (manuálny vstup)**")
        with st.form("novy_dopyt_formular", clear_on_submit=True):
            f_col1, f_col2, f_col3 = st.columns(3)
            with f_col1:
                krajina = st.selectbox("Krajina / jurisdikcia", ["SR", "ČR"], index=0)
            with f_col2:
                partner = st.text_input("Partner / organizácia", placeholder="napr. DSS Partizánske / Klient ČR")
            with f_col3:
                miesto = st.text_input("Miesto / trasa", placeholder="napr. Partizánske, Jelka, Brno...")

            f_col4, f_col5, f_col6 = st.columns(3)
            with f_col4:
                datum_akcie = st.text_input("Dátum akcie (RRRR-MM-DD)", value=datetime.now().strftime("%Y-%m-%d"))
            with f_col5:
                hodiny = st.number_input("Rozsah hodín", min_value=0.0, max_value=40.0, value=6.0, step=0.5)
            with f_col6:
                celodenny = st.text_input("Celodenný kontext dňa", placeholder="napr. voľné dopoludnie / nadväzný výjazd")

            text_spravy = st.text_area(
                "Text správy / e-mailu / SMS / poznámky",
                height=100,
                placeholder="Vložte text správy alebo požiadavky...",
            )
            submitted = st.form_submit_button("Uložiť a vyhodnotiť dopyt")

            if submitted:
                mena = "CZK" if krajina == "ČR" else "EUR"
                predmet = partner.strip() or "Nový dopyt"
                vysledok, new_id = _spracuj_alebo_pripoj_dopyt(
                    sender=partner.strip() or "Manuálny vstup",
                    subject=predmet,
                    body=text_spravy.strip(),
                    datum_akcie=datum_akcie.strip(),
                    partner=partner.strip(),
                    miesto=miesto.strip(),
                    krajina=krajina,
                    mena=mena,
                    hodiny=float(hodiny),
                    celodenny_kontext=celodenny.strip(),
                )
                if vysledok == "SKIP":
                    with _DB_LOCK:
                        c_ins = get_connection()
                        try:
                            teraz = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            c_ins.execute(
                                """
                                INSERT INTO dopyty (
                                    datum_vytvorenia, datum_akcie, partner, miesto,
                                    krajina, mena, sluzby, hodiny, celkova_suma,
                                    stav, zona, poznamka, celodenny_kontext
                                )
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'ORANZOVA', 'ORANZOVA', ?, ?)
                                """,
                                (
                                    teraz,
                                    datum_akcie.strip(),
                                    partner.strip() or "Neznáma organizácia",
                                    miesto.strip(),
                                    krajina,
                                    mena,
                                    predmet[:200],
                                    float(hodiny),
                                    text_spravy.strip(),
                                    celodenny.strip(),
                                ),
                            )
                            new_id = int(c_ins.lastrowid)
                            c_ins.commit()
                        finally:
                            c_ins.close()
                    st.info(f"Dopyt #{new_id} uložený v ORANŽOVEJ zóne na doplnenie údajov.")
                else:
                    st.success(f"Dopyt #{new_id} spracovaný ({vysledok}).")
                st.rerun()

        st.divider()
        st.markdown("**Všetky záznamy v databáze dopytov (vrátane zaradených `Fa` / `dop` / `nedokončene` / `ARCHIV`)**")
        with _DB_LOCK:
            conn = get_connection()
            try:
                rows = conn.execute("SELECT * FROM dopyty ORDER BY id DESC").fetchall()
            finally:
                conn.close()

        if rows:
            df = pd.DataFrame([dict(r) for r in rows])
            display_cols = [
                c
                for c in [
                    "id",
                    "stav",
                    "zona",
                    "datum_akcie",
                    "partner",
                    "miesto",
                    "krajina",
                    "mena",
                    "hodiny",
                    "celkova_suma",
                ]
                if c in df.columns
            ]
            st.dataframe(df[display_cols], use_container_width=True, hide_index=True)

            dopyt_ids = [int(r["id"]) for r in rows]
            predvoleny_id = st.session_state.get("vybrany_dopyt_id")
            default_idx = dopyt_ids.index(predvoleny_id) if predvoleny_id in dopyt_ids else 0

            vybrany_id = st.selectbox("Vyberte ID dopytu na podrobnú úpravu", dopyt_ids, index=default_idx)
            vybrany_row = next((dict(r) for r in rows if int(r["id"]) == int(vybrany_id)), {})

            with st.form(f"uprav_dopyt_{vybrany_id}"):
                u1, u2, u3 = st.columns(3)
                with u1:
                    u_partner = st.text_input("Partner / organizácia", value=str(vybrany_row.get("partner") or ""))
                with u2:
                    u_miesto = st.text_input("Miesto / trasa", value=str(vybrany_row.get("miesto") or ""))
                with u3:
                    u_datum = st.text_input("Dátum akcie", value=str(vybrany_row.get("datum_akcie") or ""))

                u4, u5, u6 = st.columns(3)
                with u4:
                    u_hodiny = st.number_input(
                        "Hodiny",
                        min_value=0.0,
                        max_value=40.0,
                        value=float(vybrany_row.get("hodiny") or 0.0),
                        step=0.5,
                    )
                with u5:
                    u_krajina = st.selectbox(
                        "Krajina",
                        ["SR", "ČR"],
                        index=0 if str(vybrany_row.get("krajina") or "SR") != "ČR" else 1,
                    )
                with u6:
                    mozne_stavy = ["ZLTA", "ORANZOVA", "ZELENA", "CERVENA", "Fa", "dop", "nedokončene", "ARCHIV"]
                    akt_stav = str(vybrany_row.get("stav") or "ZLTA")
                    s_idx = mozne_stavy.index(akt_stav) if akt_stav in mozne_stavy else 0
                    u_stav = st.selectbox("Stav / zoznam", mozne_stavy, index=s_idx)

                u_kontext = st.text_input("Celodenný kontext", value=str(vybrany_row.get("celodenny_kontext") or ""))
                u_poznamka = st.text_area("Poznámka / vlákno", value=str(vybrany_row.get("poznamka") or ""), height=100)

                b1, b2 = st.columns(2)
                ulozit_zmeny = b1.form_submit_button("Uložiť zmeny")
                zmazat_dopyt = b2.form_submit_button("Trvalo zmazať záznam")

                if ulozit_zmeny:
                    u_mena = "CZK" if u_krajina == "ČR" else "EUR"
                    final_zona = u_stav if u_stav in {"ORANZOVA", "ZLTA", "ZELENA", "CERVENA"} else str(vybrany_row.get("zona") or "ZLTA")
                    with _DB_LOCK:
                        c_up = get_connection()
                        try:
                            c_up.execute(
                                """
                                UPDATE dopyty
                                SET partner = ?, miesto = ?, datum_akcie = ?, hodiny = ?,
                                    krajina = ?, mena = ?, zona = ?, stav = ?,
                                    celodenny_kontext = ?, poznamka = ?
                                WHERE id = ?
                                """,
                                (
                                    u_partner.strip(),
                                    u_miesto.strip(),
                                    u_datum.strip(),
                                    float(u_hodiny),
                                    u_krajina,
                                    u_mena,
                                    final_zona,
                                    u_stav,
                                    u_kontext.strip(),
                                    u_poznamka,
                                    int(vybrany_id),
                                ),
                            )
                            c_up.commit()
                        finally:
                            c_up.close()

                    if final_zona == "ZELENA":
                        gcal_info = _spust_zapis_do_gcal_po_zelenej(int(vybrany_id), vybrany_row)
                        st.success(f"Dopyt #{vybrany_id} uložený. {gcal_info}")
                    else:
                        st.success(f"Dopyt #{vybrany_id} aktualizovaný (stav: {u_stav}).")
                    st.rerun()

                if zmazat_dopyt:
                    with _DB_LOCK:
                        c_del = get_connection()
                        try:
                            c_del.execute("DELETE FROM dopyty WHERE id = ?", (int(vybrany_id),))
                            c_del.commit()
                        finally:
                            c_del.close()
                    st.warning(f"Dopyt #{vybrany_id} bol trvalo zmazaný.")
                    st.rerun()


_spusti_24_7_pozadie()
from __future__ import annotations

import datetime as dt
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

MAX_DIAGNOSTIK = 10
_ZAZNAMNIK_DIAGNOSTIKY: list[dict[str, str]] = []
_LAST_STATUS_MSG = "Pripravené."
_LAST_AUTO_CHECK_TS = 0.0
_POZADIE_STARTED = False
_POZADIE_LOCK = threading.Lock()


def _zaznamenaj_diagnostiku(zdroj: str, uroven: str, sprava: str) -> None:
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
    return list(_ZAZNAMNIK_DIAGNOSTIKY)


def _bez_diakritiky(text: str | None) -> str:
    if not text:
        return ""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(ch)
    )


def ocisti_a_normalizuj_text(text: str | None) -> str:
    if not text:
        return ""
    cisty = _bez_diakritiky(text).lower()
    cisty = re.sub(r"[-*/]+", " ", cisty)
    cisty = re.sub(r"\s+", " ", cisty).strip()
    if not cisty:
        return ""
    slova = [OPRAVY_PREKLEPOV.get(token, token) for token in cisty.split(" ")]
    return " ".join(slova)


def _ocisti_telo_spravy(text: str | None) -> str:
    if not text:
        return ""
    riadky: list[str] = []
    for riadok in str(text).splitlines():
        strip_r = riadok.strip()
        if strip_r.startswith(">"):
            continue
        low_r = _bez_diakritiky(strip_r).lower()
        if low_r.startswith(("from:", "sent:", "to:", "subject:", "dna ", "predmet:", "od:")):
            continue
        if re.match(r"^-{2,}\s*(original message|povodna sprava|preposlana sprava)", low_r):
            break
        riadky.append(riadok)
    return "\n".join(riadky).strip()


def _decode_mime_header(val: Any) -> str:
    if not val:
        return ""
    parts = decode_header(str(val))
    out: list[str] = []
    for raw, enc in parts:
        if isinstance(raw, bytes):
            try:
                out.append(raw.decode(enc or "utf-8", errors="replace"))
            except Exception:
                out.append(raw.decode("utf-8", errors="replace"))
        else:
            out.append(str(raw))
    return "".join(out).strip()


def _extract_email_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            cdisp = str(part.get("Content-Disposition") or "").lower()
            if ctype == "text/plain" and "attachment" not in cdisp:
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    charset = part.get_content_charset() or "utf-8"
                    try:
                        return payload.decode(charset, errors="replace")
                    except Exception:
                        return payload.decode("utf-8", errors="replace")
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    txt = payload.decode("utf-8", errors="replace")
                    return re.sub(r"<[^>]+>", " ", txt)
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            charset = msg.get_content_charset() or "utf-8"
            try:
                return payload.decode(charset, errors="replace")
            except Exception:
                return payload.decode("utf-8", errors="replace")
    return str(msg.get_payload() or "")


def _detekuj_krajinu_a_menu(text_norm: str, miesto: str = "") -> tuple[str, str]:
    spoj = f"{text_norm} {ocisti_a_normalizuj_text(miesto)}".strip()
    for m in MESTA_CR:
        if _bez_diakritiky(m).lower() in spoj:
            return "ČR", "CZK"
    for m in PARTNERI_CZ:
        if m in spoj:
            return "ČR", "CZK"
    if any(tok in spoj for tok in (" cesk", " czk", " kc ", " praha", " brno", " cr ")):
        return "ČR", "CZK"
    return "SR", "EUR"


def _odhadni_sluzbu(text_norm: str) -> str:
    if "kriz" in text_norm or "akut" in text_norm or "urgent" in text_norm:
        return "Krízová intervencia"
    if "vzdelav" in text_norm or "kurz" in text_norm or "skolen" in text_norm:
        return "Vzdelávanie / Kurz"
    if "konzult" in text_norm or "kazuistik" in text_norm:
        return "Konzultácia v teréne"
    if "superviz" in text_norm:
        return "Supervízia"
    return "Supervízia"


def _odhadni_miesto_a_partnera(sender: str, subject: str, body: str) -> tuple[str, str]:
    cisty_body = _ocisti_telo_spravy(body)
    spoj_raw = f"{subject} {cisty_body}"
    spoj_norm = ocisti_a_normalizuj_text(spoj_raw)
    miesto = ""
    for k in KM_TAM:
        k_norm = _bez_diakritiky(k).lower()
        if re.search(rf"\b{re.escape(k_norm)}\b", spoj_norm):
            miesto = k.title()
            break
    if not miesto:
        for p in PARTNERI_SR + PARTNERI_CZ:
            if re.search(rf"\b{re.escape(p)}\b", spoj_norm):
                miesto = p.title()
                break
    partner = ""
    if sender:
        m_name = re.match(r'^"?([^"<]+?)"?\s*<', sender.strip())
        if m_name and m_name.group(1).strip():
            partner = m_name.group(1).strip()
        else:
            partner = sender.strip()
    if not partner:
        partner = miesto or "Neznámy partner"
    return partner, miesto


def _odhadni_datum_a_hodiny(text_raw: str) -> tuple[str, float]:
    cisty = _ocisti_telo_spravy(text_raw)
    datum_str = ""
    m_dmy = re.search(r"\b(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})\b", cisty)
    if m_dmy:
        try:
            d_obj = dt.date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
            datum_str = d_obj.isoformat()
        except ValueError:
            datum_str = ""
    if not datum_str:
        m_iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", cisty)
        if m_iso:
            datum_str = m_iso.group(0)

    hodiny = 0.0
    m_hod = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(?:hod|hodin|h)\b", ocisti_a_normalizuj_text(cisty))
    if m_hod:
        try:
            hodiny = float(m_hod.group(1).replace(",", "."))
        except ValueError:
            hodiny = 0.0
    return datum_str, hodiny


def vyhodnot_text_sondara(predmet: str, telo: str) -> dict[str, Any]:
    ciste_telo = _ocisti_telo_spravy(telo)
    norm = ocisti_a_normalizuj_text(f"{predmet or ''} {ciste_telo}")
    krizove_zhody = [w for w in KRIZOVE_SLOVA if w in norm]
    klucove_zhody = [
        w for w in KLZUCOVE_SLOVA_PRAX if re.search(rf"\b{re.escape(w)}", norm)
    ]
    je_krizove = len(krizove_zhody) > 0
    je_relevantne = je_krizove or len(klucove_zhody) > 0
    return {
        "normalizovany_text": norm,
        "je_relevantne": je_relevantne,
        "je_krizove": je_krizove,
        "klucove_zhody": klucove_zhody,
        "krizove_zhody": krizove_zhody,
    }


def _vypocitaj_odhad_sumy(hodiny: float, km: float, mena: str, sluzba: str = "Supervízia", krajina: str = "SR") -> float:
    h = max(0.0, float(hodiny or 0.0))
    k = max(0.0, float(km or 0.0))
    kr = "ČR" if str(mena or "").upper() == "CZK" or "ČR" in str(krajina or "") else "SR"
    sadzby_kr = HODINOVE_SADZBY.get(kr, HODINOVE_SADZBY["SR"])
    sadzba_h = float(sadzby_kr.get(sluzba, next(iter(sadzby_kr.values()))))
    km_sadzba = 8.0 if kr == "ČR" else 0.35
    return round(h * sadzba_h + k * km_sadzba, 2)


def _normalizuj_polozku_dopytu(polozka: dict[str, Any] | None) -> dict[str, Any]:
    d = dict(polozka or {})
    partner = str(d.get("partner") or d.get("org") or d.get("odberatel") or "").strip()
    miesto = str(d.get("miesto") or d.get("lokalita") or "").strip()
    sluzby = str(d.get("sluzby") or d.get("sluzba") or d.get("typ_sluzby") or "Supervízia").strip()
    datum_akcie = str(d.get("datum_akcie") or d.get("datum") or d.get("datum_zisteny") or "").strip()
    try:
        hodiny = float(d.get("hodiny") or 0.0)
    except Exception:
        hodiny = 0.0
    try:
        km = float(d.get("km") or 0.0)
    except Exception:
        km = 0.0
    if km <= 0.0 and miesto:
        km = float(KM_TAM.get(_bez_diakritiky(miesto).lower(), 0.0))
    krajina = str(d.get("krajina") or "").strip()
    mena = str(d.get("mena") or "").strip().upper()
    if not krajina or not mena:
        det_kr, det_m = _detekuj_krajinu_a_menu(ocisti_a_normalizuj_text(f"{partner} {miesto} {sluzby}"), miesto)
        krajina = krajina or det_kr
        mena = mena or det_m
    try:
        celkova_suma = float(d.get("celkova_suma") or d.get("suma_celkom") or 0.0)
    except Exception:
        celkova_suma = 0.0
    if celkova_suma <= 0.0 and hodiny > 0.0:
        celkova_suma = _vypocitaj_odhad_sumy(hodiny, km, mena, sluzby, krajina)

    kanal = str(d.get("kanal") or d.get("zdroj_kanal") or "imap").strip().lower()
    predmet = str(d.get("predmet") or d.get("subject") or "").strip()
    obsah = _ocisti_telo_spravy(str(d.get("obsah") or d.get("text") or d.get("body") or ""))
    vynimka_potvrdena = bool(d.get("vynimka_potvrdena"))
    zona = str(d.get("zona") or "ZLTA").strip().upper()
    if zona not in ZONY_SEMAFORA:
        zona = "ZLTA"
    stav = str(d.get("stav") or d.get("zoznam") or zona).strip()

    return {
        "dopyt_id": d.get("dopyt_id") or d.get("id"),
        "partner": partner,
        "miesto": miesto,
        "sluzby": sluzby,
        "datum_akcie": datum_akcie,
        "hodiny": hodiny,
        "km": km,
        "celkova_suma": celkova_suma,
        "mena": mena,
        "krajina": krajina,
        "kanal": kanal,
        "predmet": predmet,
        "obsah": obsah,
        "vynimka_potvrdena": vynimka_potvrdena,
        "zona": zona,
        "stav": stav,
        "thread_key": str(d.get("thread_key") or "").strip(),
    }


def _urci_zonu_dopytu(
    partner: str,
    miesto: str,
    sluzba: str,
    datum_akcie: str,
    text_spojeny: str,
    vynimka_potvrdena: bool = False,
) -> tuple[str, str]:
    hodn = vyhodnot_text_sondara("", f"{partner or ''} {miesto or ''} {text_spojeny or ''}")
    if hodn["je_krizove"] and not vynimka_potvrdena:
        return "CERVENA", "Zistený krízový alebo akútny podnet – vyžaduje okamžitú pozornosť."

    chyba_partner = not partner.strip() or partner.strip().lower() in {"neznamy partner", "neznámy partner"}
    chyba_miesto = not miesto.strip()
    chyba_datum = not datum_akcie.strip()
    chyba_sluzba = not sluzba.strip()

    if chyba_partner or chyba_miesto or chyba_datum or chyba_sluzba:
        chyba_list = []
        if chyba_partner:
            chyba_list.append("partner")
        if chyba_miesto:
            chyba_list.append("miesto")
        if chyba_datum:
            chyba_list.append("dátum")
        if chyba_sluzba:
            chyba_list.append("služba")
        return "ORANZOVA", f"Chýbajú kľúčové údaje: {', '.join(chyba_list)}."

    if "potvrden" in ocisti_a_normalizuj_text(text_spojeny) or "schvalen" in ocisti_a_normalizuj_text(text_spojeny):
        return "ZELENA", "Základné údaje sú kompletné a zosúladené."

    return "ZLTA", "Základné údaje sú doplnené – pripravené na doladenie alebo schválenie."


def _get_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(r["name"] if isinstance(r, sqlite3.Row) else r[1]) for r in rows}
    except Exception:
        return set()


def init_db() -> None:
    try:
        with get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dopyty (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    datum_vytvorenia TEXT,
                    partner TEXT,
                    miesto TEXT,
                    sluzby TEXT,
                    datum_akcie TEXT,
                    hodiny REAL DEFAULT 0.0,
                    km REAL DEFAULT 0.0,
                    celkova_suma REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    kanal TEXT DEFAULT 'imap',
                    predmet TEXT,
                    obsah TEXT,
                    thread_key TEXT,
                    zona TEXT DEFAULT 'ZLTA',
                    stav TEXT DEFAULT 'ZLTA',
                    vynimka_potvrdena INTEGER DEFAULT 0,
                    poznamka TEXT,
                    aktualizovane TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dopyty_notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dopyt_id INTEGER,
                    zona TEXT,
                    sprava TEXT,
                    vytvorene TEXT,
                    precitane INTEGER DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sondar_spracovane_spravy (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    msg_hash TEXT UNIQUE,
                    message_id TEXT,
                    sender TEXT,
                    subject TEXT,
                    dopyt_id INTEGER,
                    spracovane TEXT
                )
                """
            )
            stlpce = _get_columns(conn, "dopyty")
            doplnky: dict[str, str] = {
                "datum_vytvorenia": "TEXT",
                "partner": "TEXT",
                "miesto": "TEXT",
                "sluzby": "TEXT",
                "datum_akcie": "TEXT",
                "hodiny": "REAL DEFAULT 0.0",
                "km": "REAL DEFAULT 0.0",
                "celkova_suma": "REAL DEFAULT 0.0",
                "mena": "TEXT DEFAULT 'EUR'",
                "krajina": "TEXT DEFAULT 'SR'",
                "kanal": "TEXT DEFAULT 'imap'",
                "predmet": "TEXT",
                "obsah": "TEXT",
                "thread_key": "TEXT",
                "zona": "TEXT DEFAULT 'ZLTA'",
                "stav": "TEXT DEFAULT 'ZLTA'",
                "vynimka_potvrdena": "INTEGER DEFAULT 0",
                "poznamka": "TEXT",
                "aktualizovane": "TEXT",
            }
            for col, typ in doplnky.items():
                if col not in stlpce:
                    conn.execute(f"ALTER TABLE dopyty ADD COLUMN {col} {typ}")
            conn.commit()
    except Exception as exc:
        _zaznamenaj_diagnostiku("init_db", "ERROR", str(exc))


def _vypocitaj_msg_hash(message_id: str, sender: str, subject: str, date_hdr: str) -> str:
    raw = f"{message_id or ''}|{sender or ''}|{subject or ''}|{date_hdr or ''}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def _je_uz_spracovane(msg_hash: str, message_id: str = "") -> bool:
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT id FROM sondar_spracovane_spravy WHERE msg_hash = ? OR (? != '' AND message_id = ?)",
                (msg_hash, message_id, message_id),
            ).fetchone()
            return row is not None
    except Exception as exc:
        _zaznamenaj_diagnostiku("_je_uz_spracovane", "WARN", str(exc))
        return False


def _oznac_spravu_ako_spracovanu(
    msg_hash: str,
    message_id: str,
    sender: str,
    subject: str,
    dopyt_id: int | None,
) -> None:
    try:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO sondar_spracovane_spravy
                (msg_hash, message_id, sender, subject, dopyt_id, spracovane)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_hash,
                    message_id,
                    sender,
                    subject,
                    dopyt_id,
                    dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            conn.commit()
    except Exception as exc:
        _zaznamenaj_diagnostiku("_oznac_spravu_ako_spracovanu", "WARN", str(exc))


def _zapis_notifikaciu(dopyt_id: int | None, zona: str, sprava: str) -> None:
    try:
        with get_connection() as conn:
            exists = conn.execute(
                """
                SELECT id FROM dopyty_notifikacie
                WHERE COALESCE(dopyt_id, -1) = COALESCE(?, -1)
                  AND zona = ?
                  AND sprava = ?
                  AND precitane = 0
                """,
                (dopyt_id, zona, sprava),
            ).fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO dopyty_notifikacie (dopyt_id, zona, sprava, vytvorene, precitane)
                    VALUES (?, ?, ?, ?, 0)
                    """,
                    (dopyt_id, zona, sprava, dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                )
                conn.commit()
    except Exception as exc:
        _zaznamenaj_diagnostiku("_zapis_notifikaciu", "WARN", str(exc))


def _najdi_otvorene_vlakno(conn: sqlite3.Connection, partner: str, miesto: str, datum_akcie: str, predmet: str) -> sqlite3.Row | None:
    cisty_predmet = re.sub(r"^(re:|fw:|fwd:)\s*", "", ocisti_a_normalizuj_text(predmet)).strip()
    rows = conn.execute(
        "SELECT * FROM dopyty WHERE stav NOT IN ('Archív', 'FAKTUROVANÉ', 'ZAMIETNUTÉ') ORDER BY id DESC LIMIT 100"
    ).fetchall()
    for r in rows:
        r_partner = ocisti_a_normalizuj_text(r["partner"])
        r_predmet = re.sub(r"^(re:|fw:|fwd:)\s*", "", ocisti_a_normalizuj_text(r["predmet"])).strip()
        r_datum = str(r["datum_akcie"] or "").strip()
        if datum_akcie and r_datum and datum_akcie == r_datum and (
            (partner and ocisti_a_normalizuj_text(partner) in r_partner)
            or (miesto and ocisti_a_normalizuj_text(miesto) in ocisti_a_normalizuj_text(r["miesto"]))
        ):
            return r
        if cisty_predmet and r_predmet and len(cisty_predmet) >= 4:
            if SequenceMatcher(None, cisty_predmet, r_predmet).ratio() >= 0.82:
                return r
    return None


def uloz_alebo_zluc_dopyt(polozka: dict[str, Any]) -> tuple[int | None, str]:
    from moduly.citlivost_modul import priprav_payload_pre_zapis

    kontrola = priprav_payload_pre_zapis(polozka if isinstance(polozka, dict) else {})
    if not kontrola.get("povolene"):
        return None, "ODMIETNUTE"
    init_db()
    norm = _normalizuj_polozku_dopytu(dict(kontrola.get("payload") or {}))
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text_spoj = f"{norm['predmet']} {norm['obsah']}".strip()

    try:
        with get_connection() as conn:
            vlakno = _najdi_otvorene_vlakno(
                conn,
                partner=norm["partner"],
                miesto=norm["miesto"],
                datum_akcie=norm["datum_akcie"],
                predmet=norm["predmet"],
            )
            if vlakno is not None:
                d_id = int(vlakno["id"])
                novy_partner = norm["partner"] if (norm["partner"] and not str(vlakno["partner"] or "").strip()) else str(vlakno["partner"] or norm["partner"])
                nove_miesto = norm["miesto"] or str(vlakno["miesto"] or "")
                nove_sluzby = norm["sluzby"] or str(vlakno["sluzby"] or "Supervízia")
                novy_datum = norm["datum_akcie"] or str(vlakno["datum_akcie"] or "")
                nove_hodiny = norm["hodiny"] if norm["hodiny"] > 0 else float(vlakno["hodiny"] or 0.0)
                nove_km = norm["km"] if norm["km"] > 0 else float(vlakno["km"] or 0.0)
                nove_krajina, nova_mena = _detekuj_krajinu_a_menu(
                    ocisti_a_normalizuj_text(f"{novy_partner} {nove_miesto} {nove_sluzby}"),
                    nove_miesto,
                )
                nove_krajina = norm["krajina"] or nove_krajina
                nova_mena = norm["mena"] or nova_mena
                nova_suma = norm["celkova_suma"] if norm["celkova_suma"] > 0 else _vypocitaj_odhad_sumy(
                    nove_hodiny, nove_km, nova_mena, nove_sluzby, nove_krajina
                )
                spoj_obsah = f"{str(vlakno['obsah'] or '').strip()}\n---\n{norm['obsah']}".strip()
                vynimka_flag = 1 if (norm["vynimka_potvrdena"] or int(vlakno["vynimka_potvrdena"] or 0) == 1) else 0
                zona, dovod = _urci_zonu_dopytu(
                    novy_partner, nove_miesto, nove_sluzby, novy_datum, f"{spoj_obsah} {dovod_tmp}",
                ) if False else _urci_zonu_dopytu(
                    novy_partner, nove_miesto, nove_sluzby, novy_datum, f"{norm['predmet']} {spoj_obsah}", bool(vynimka_flag)
                )
                stav_aktualny = str(vlakno["stav"] or zona)
                if stav_aktualny in ZONY_SEMAFORA:
                    stav_aktualny = zona

                conn.execute(
                    """
                    UPDATE dopyty
                    SET partner = ?, miesto = ?, sluzby = ?, datum_akcie = ?, hodiny = ?, km = ?,
                        celkova_suma = ?, mena = ?, krajina = ?, obsah = ?, zona = ?, stav = ?,
                        vynimka_potvrdena = ?, aktualizovane = ?
                    WHERE id = ?
                    """,
                    (
                        novy_partner,
                        nove_miesto,
                        nove_sluzby,
                        novy_datum,
                        nove_hodiny,
                        nove_km,
                        nova_suma,
                        nova_mena,
                        nove_krajina,
                        spoj_obsah,
                        zona,
                        stav_aktualny,
                        vynimka_flag,
                        now_str,
                        d_id,
                    ),
                )
                conn.commit()
                if zona in {"CERVENA", "ORANZOVA"}:
                    _zapis_notifikaciu(d_id, zona, f"#{d_id} ({novy_partner or 'Bez partnera'}): {dovod}")
                return d_id, "THREAD"

            zona, dovod = _urci_zonu_dopytu(
                norm["partner"],
                norm["miesto"],
                norm["sluzby"],
                norm["datum_akcie"],
                text_spoj,
                norm["vynimka_potvrdena"],
            )
            stav_init = norm["stav"] if norm["stav"] not in {"", "ZLTA"} or norm["stav"] in ZOZNAMY_DOPYTOV else zona
            if stav_init not in ZONY_SEMAFORA + ZOZNAMY_DOPYTOV:
                stav_init = zona

            cur = conn.execute(
                """
                INSERT INTO dopyty (
                    datum_vytvorenia, partner, miesto, sluzby, datum_akcie, hodiny, km,
                    celkova_suma, mena, krajina, kanal, predmet, obsah, thread_key,
                    zona, stav, vynimka_potvrdena, aktualizovane
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_str,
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
                    norm["predmet"],
                    norm["obsah"],
                    norm["thread_key"] or hashlib.md5(f"{norm['partner']}|{norm['predmet']}|{now_str}".encode("utf-8")).hexdigest()[:12],
                    zona,
                    stav_init,
                    1 if norm["vynimka_potvrdena"] else 0,
                    now_str,
                ),
            )
            conn.commit()
            novy_id = int(cur.lastrowid)
            if zona in {"CERVENA", "ORANZOVA"}:
                _zapis_notifikaciu(novy_id, zona, f"#{novy_id} ({norm['partner'] or 'Bez partnera'}): {dovod}")
            return novy_id, "NEW"
    except Exception as exc:
        _zaznamenaj_diagnostiku("uloz_alebo_zluc_dopyt", "ERROR", str(exc))
        return None, "ERROR"


def _spracuj_alebo_pripoj_dopyt(
    sender: str,
    subject: str,
    body: str,
    message_id: str = "",
    validator: Any = None,
    kanal: str = "imap",
) -> tuple[str, int | None]:
    hodn = vyhodnot_text_sondara(subject, body)
    if not hodn["je_relevantne"]:
        return "IGNORED", None

    partner, miesto = _odhadni_miesto_a_partnera(sender, subject, body)
    sluzba = _odhadni_sluzbu(hodn["normalizovany_text"])
    datum_akcie, hodiny = _odhadni_datum_a_hodiny(f"{subject}\n{body}")
    krajina, mena = _detekuj_krajinu_a_menu(hodn["normalizovany_text"], miesto)
    km = float(KM_TAM.get(_bez_diakritiky(miesto).lower(), 0.0))
    suma = _vypocitaj_odhad_sumy(hodiny, km, mena, sluzba, krajina)

    if validator is not None:
        try:
            d_obj = dt.date.fromisoformat(datum_akcie) if datum_akcie else dt.date.today()
            if hasattr(validator, "audit_request"):
                validator.audit_request(
                    _ocisti_telo_spravy(body) or subject,
                    hodiny,
                    d_obj,
                    sluzba,
                    krajina,
                )
        except Exception as exc:
            _zaznamenaj_diagnostiku("validator.audit_request", "WARN", str(exc))

    return uloz_alebo_zluc_dopyt(
        {
            "partner": partner,
            "miesto": miesto,
            "sluzby": sluzba,
            "datum_akcie": datum_akcie,
            "hodiny": hodiny,
            "km": km,
            "celkova_suma": suma,
            "mena": mena,
            "krajina": krajina,
            "kanal": kanal,
            "predmet": subject,
            "obsah": _ocisti_telo_spravy(body),
            "thread_key": message_id[:64] if message_id else "",
        }
    )


def zarad_dopyt_do_zoznamu(
    dopyt_id: int,
    cielovy_zoznam: str,
    poznamka: str = "",
    potvrd_vynimku: bool = False,
) -> tuple[bool, str]:
    init_db()
    zoznam = str(cielovy_zoznam or "").strip()
    if zoznam not in ZOZNAMY_DOPYTOV:
        return False, f"Neplatný cieľový zoznam: {zoznam}"

    try:
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM dopyty WHERE id = ?", (int(dopyt_id),)).fetchone()
            if row is None:
                return False, f"Dopyt #{dopyt_id} sa nenašiel."

            now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            vynimka_val = 1 if (potvrd_vynimku or int(row["vynimka_potvrdena"] or 0) == 1) else 0
            nova_zona = "ZELENA" if zoznam in {"Fa", "dop"} and str(row["zona"] or "") != "CERVENA" else str(row["zona"] or "ZLTA")
            if zoznam == "Fa" and vynimka_val == 1:
                nova_zona = "ZELENA"

            spoj_pozn = "\n".join(
                [p for p in [str(row["poznamka"] or "").strip(), str(poznamka or "").strip()] if p]
            )

            conn.execute(
                """
                UPDATE dopyty
                SET stav = ?, zona = ?, vynimka_potvrdena = ?, poznamka = ?, aktualizovane = ?
                WHERE id = ?
                """,
                (zoznam, nova_zona, vynimka_val, spoj_pozn, now_str, int(dopyt_id)),
            )

            if zoznam == "Fa":
                cols_vf = _get_columns(conn, "vnutorne_faktury")
                if cols_vf:
                    suma = float(row["celkova_suma"] or 0.0)
                    mena = str(row["mena"] or "EUR")
                    krajina = str(row["krajina"] or "SR")
                    odberatel = str(row["partner"] or row["miesto"] or "Odberateľ")
                    popis = f"{row['sluzby'] or 'Služba'} ({row['datum_akcie'] or 'bez dátumu'})"
                    payload = json.dumps(
                        {
                            "dopyt_id": int(dopyt_id),
                            "OdberatelNazov": odberatel,
                            "SumaZaSluzby": suma,
                            "Mena": mena,
                            "Krajina": krajina,
                            "PopisSluzieb": popis,
                        },
                        ensure_ascii=False,
                    )
                    if "dopyt_id" in cols_vf:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO vnutorne_faktury
                            (dopyt_id, datum_generovania, entita, odberatel, popis_sluzieb, suma_celkom, mena, stav_podkladu, json_payload)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                int(dopyt_id),
                                now_str[:10],
                                krajina,
                                odberatel,
                                popis,
                                suma,
                                mena,
                                "PRIPRAVENÉ_PRE_IDOKLADY",
                                payload,
                            ),
                        )

            conn.commit()

            if zoznam == "Fa" and _fakturacia_modul is not None:
                for fn_name in ("pridaj_do_fakturacie", "zapis_podklad_z_dopytu", "priprav_podklad_pre_fakturu"):
                    fn = getattr(_fakturacia_modul, fn_name, None)
                    if callable(fn):
                        try:
                            fn(dict(row))
                            break
                        except Exception as exc:
                            _zaznamenaj_diagnostiku(f"fakturacia_modul.{fn_name}", "WARN", str(exc))

            if zoznam == "dop" and str(row["kanal"] or "").lower() != "gcal" and _gcal_sync is not None:
                for fn_name in ("synchronizuj_dopyt_do_kalendara", "zapis_do_kalendara", "vytvor_udalost_z_dopytu"):
                    fn = getattr(_gcal_sync, fn_name, None)
                    if callable(fn):
                        try:
                            fn(dict(row))
                            break
                        except Exception as exc:
                            _zaznamenaj_diagnostiku(f"gcal_sync_modul.{fn_name}", "WARN", str(exc))

        return True, f"Dopyt #{dopyt_id} bol zaradený do zoznamu '{zoznam}'."
    except Exception as exc:
        _zaznamenaj_diagnostiku("zarad_dopyt_do_zoznamu", "ERROR", str(exc))
        return False, f"Chyba pri zaraďovaní dopytu #{dopyt_id}: {exc}"


def vymaz_dopyt(dopyt_id: int) -> tuple[bool, str]:
    init_db()
    try:
        with get_connection() as conn:
            conn.execute("DELETE FROM dopyty_notifikacie WHERE dopyt_id = ?", (int(dopyt_id),))
            cur = conn.execute("DELETE FROM dopyty WHERE id = ?", (int(dopyt_id),))
            conn.commit()
            if cur.rowcount and cur.rowcount > 0:
                return True, f"Dopyt #{dopyt_id} bol vymazaný."
            return False, f"Dopyt #{dopyt_id} sa nenašiel."
    except Exception as exc:
        _zaznamenaj_diagnostiku("vymaz_dopyt", "ERROR", str(exc))
        return False, f"Chyba pri mazaní dopytu #{dopyt_id}: {exc}"


SONDAR_IMAP_POVOLENY = False


def skontrolovat_imap_schranku(
    validator: Any = None,
    okno_hodin: int = 24,
) -> str:
    global _LAST_STATUS_MSG, _LAST_AUTO_CHECK_TS
    if SONDAR_IMAP_POVOLENY is not True:
        msg = "Sondár IMAP je vypnutý. Ostáva jeden kontrolovaný vstupný tok."
        _LAST_STATUS_MSG = msg
        return msg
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
        except Exception as exc:
            _zaznamenaj_diagnostiku("EtienAsistentValidator", "WARN", str(exc))
            val = None

    pridane_count = 0
    aktualizovane_count = 0
    preskocene_count = 0

    mail: imaplib.IMAP4_SSL | None = None
    try:
        mail = imaplib.IMAP4_SSL(imap_host)
        mail.login(imap_user, imap_pass)
        mail.select("INBOX")

        since_date = (dt.datetime.now() - dt.timedelta(hours=max(1, int(okno_hodin)))).strftime("%d-%b-%Y")
        status, data = mail.search(None, f'(SINCE "{since_date}")')
        if status != "OK" or not data or not data[0]:
            msg = f"✅ Schránka skontrolovaná (okno {okno_hodin} h). Nové dopyty: 0 | Aktualizované vlákna: 0"
            _LAST_STATUS_MSG = msg
            return msg

        for num in data[0].split():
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
                kanal="imap",
            )
            _oznac_spravu_ako_spracovanu(
                msg_hash=msg_hash,
                message_id=message_id,
                sender=sender,
                subject=subject,
                dopyt_id=dopyt_id,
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
        _zaznamenaj_diagnostiku("skontrolovat_imap_schranku", "ERROR", str(exc))
        msg = f"⚠️ Chyba pri kontrole schránky: {exc}"
        _LAST_STATUS_MSG = msg
        return msg
    finally:
        if mail is not None:
            try:
                mail.logout()
            except Exception:
                pass


def _24_7_cyklus_krok() -> None:
    try:
        skontrolovat_imap_schranku()
    except Exception as exc:
        _zaznamenaj_diagnostiku("_24_7_cyklus_krok", "WARN", str(exc))


def _slucka_pozadia(interval_sekundy: int = 7200) -> None:
    bezpecny_interval = max(60, int(interval_sekundy))
    while True:
        time.sleep(bezpecny_interval)
        _24_7_cyklus_krok()


def _spusti_24_7_pozadie(interval_sekundy: int | None = None) -> None:
    global _POZADIE_STARTED
    if SONDAR_IMAP_POVOLENY is not True:
        return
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


def render() -> None:
    _spusti_24_7_pozadie()
    init_db()

    st.header("📥 24/7 Sondár, Zóny Semafora & Správa Dopytov")
    st.caption(
        "Automatický zber, triedenie do 4 zón (🔴 ČERVENÁ, 🟠 ORANŽOVÁ, 🟡 ŽLTÁ, 🟢 ZELENÁ), "
        "spájanie vlákien a zaradenie ukončených akcií do zoznamov."
    )

    col_ctrl1, col_ctrl2, col_ctrl3 = st.columns([2, 1, 1])
    with col_ctrl1:
        st.info(_LAST_STATUS_MSG)
    with col_ctrl2:
        okno_h = st.number_input("Okno (h)", min_value=1, max_value=168, value=24, step=1, key="dopyty_okno_h")
    with col_ctrl3:
        st.write("")
        if st.button("🔄 Skontrolovať teraz", use_container_width=True, key="btn_sondar_teraz"):
            res_msg = skontrolovat_imap_schranku(okno_hodin=int(okno_h))
            st.toast(res_msg)
            st.rerun()

    try:
        with get_connection() as conn:
            notifs = conn.execute(
                "SELECT * FROM dopyty_notifikacie WHERE precitane = 0 ORDER BY id DESC LIMIT 15"
            ).fetchall()
    except Exception:
        notifs = []

    if notifs:
        with st.expander(f"🔔 Aktívne notifikácie ({len(notifs)})", expanded=True):
            for n in notifs:
                c_n1, c_n2 = st.columns([5, 1])
                with c_n1:
                    st.write(f"**{n['zona']}** – {n['sprava']} ({n['vytvorene']})")
                with c_n2:
                    if st.button("Prečítať", key=f"notif_read_{n['id']}"):
                        try:
                            with get_connection() as conn:
                                conn.execute("UPDATE dopyty_notifikacie SET precitane = 1 WHERE id = ?", (n["id"],))
                                conn.commit()
                        except Exception:
                            pass
                        st.rerun()

    with st.expander("➕ Pridať alebo spracovať dopyt / správu", expanded=False):
        with st.form("form_novy_dopyt_sondar"):
            f1, f2, f3 = st.columns(3)
            with f1:
                v_partner = st.text_input("Partner / Organizácia", placeholder="napr. DSS Pezinok")
            with f2:
                v_miesto = st.text_input("Miesto / Lokalita", placeholder="napr. Pezinok alebo Brno")
            with f3:
                v_sluzba = st.selectbox(
                    "Služba",
                    ["Supervízia", "Krízová intervencia", "Vzdelávanie / Kurz", "Konzultácia v teréne", "Iné"],
                )
            d1, d2, d3, d4 = st.columns(4)
            with d1:
                v_datum = st.text_input("Dátum akcie (RRRR-MM-DD)", placeholder="napr. 2026-12-18")
            with d2:
                v_hodiny = st.number_input("Hodiny", min_value=0.0, max_value=24.0, value=0.0, step=0.5)
            with d3:
                v_km = st.number_input("Km", min_value=0.0, max_value=2000.0, value=0.0, step=5.0)
            with d4:
                v_kanal = st.selectbox("Kanál", ["manual", "imap", "sms", "whatsapp", "messenger"])

            v_predmet = st.text_input("Predmet / Stručný názov", placeholder="napr. Supervízia tím")
            v_text = st.text_area("Text správy / požiadavka", placeholder="Vložte e-mail, SMS alebo poznámku...")
            v_vynimka = st.checkbox("Potvrdená výnimka / krízový súhlas")

            if st.form_submit_button("💾 Uložiť alebo zlúčiť dopyt"):
                d_id, rez = uloz_alebo_zluc_dopyt(
                    {
                        "partner": v_partner,
                        "miesto": v_miesto,
                        "sluzby": v_sluzba,
                        "datum_akcie": v_datum,
                        "hodiny": v_hodiny,
                        "km": v_km,
                        "kanal": v_kanal,
                        "predmet": v_predmet,
                        "obsah": v_text,
                        "vynimka_potvrdena": v_vynimka,
                    }
                )
                if rez != "ERROR":
                    st.success(f"Spracované (#{d_id}, režim: {rez}).")
                    st.rerun()
                else:
                    st.error("Nepodarilo sa uložiť dopyt.")

    try:
        with get_connection() as conn:
            df = pd.read_sql("SELECT * FROM dopyty ORDER BY id DESC", conn)
    except Exception as exc:
        df = pd.DataFrame()
        st.error(f"Chyba pri čítaní tabuľky dopyty: {exc}")

    st.subheader("📋 Zoznam dopytov a zaradenie")
    if df.empty:
        st.info("Zatiaľ nie sú zaevidované žiadne dopyty.")
    else:
        filt1, filt2 = st.columns(2)
        with filt1:
            zona_filter = st.multiselect("Filter podľa zóny", ZONY_SEMAFORA, default=[])
        with filt2:
            stav_moznosti = sorted({str(x) for x in df["stav"].dropna().unique() if str(x).strip()})
            stav_filter = st.multiselect("Filter podľa stavu / zoznamu", stav_moznosti, default=[])

        view_df = df.copy()
        if zona_filter:
            view_df = view_df[view_df["zona"].isin(zona_filter)]
        if stav_filter:
            view_df = view_df[view_df["stav"].isin(stav_filter)]

        stlpce_zobrazenie = [
            c
            for c in [
                "id",
                "zona",
                "stav",
                "partner",
                "miesto",
                "sluzby",
                "datum_akcie",
                "hodiny",
                "celkova_suma",
                "mena",
                "kanal",
            ]
            if c in view_df.columns
        ]
        st.dataframe(view_df[stlpce_zobrazenie], use_container_width=True, hide_index=True)

        if not view_df.empty:
            st.markdown("#### ⚙️ Dokončenie, zaradenie do zoznamu alebo vymazanie")
            id_list = [int(x) for x in view_df["id"].tolist()]
            vybrany_id = st.selectbox(
                "Vyber dopyt (#ID)",
                id_list,
                format_func=lambda i: f"#{i} | {str(df.loc[df['id'] == i, 'partner'].iloc[0] or 'Bez partnera')} | {str(df.loc[df['id'] == i, 'stav'].iloc[0] or '')}",
                key="dopyty_vyber_id",
            )
            r_row = df[df["id"] == vybrany_id].iloc[0]
            with st.expander(f"Detail dopytu #{vybrany_id}", expanded=False):
                st.write(f"**Partner:** {r_row.get('partner') or '-'} | **Miesto:** {r_row.get('miesto') or '-'}")
                st.write(f"**Služba:** {r_row.get('sluzby') or '-'} | **Dátum akcie:** {r_row.get('datum_akcie') or '-'}")
                st.write(f"**Suma:** {r_row.get('celkova_suma') or 0} {r_row.get('mena') or 'EUR'} | **Zóna:** {r_row.get('zona') or '-'}")
                st.text(str(r_row.get("obsah") or ""))

            a1, a2, a3 = st.columns([2, 2, 1])
            with a1:
                ciel_zoznam = st.selectbox("Zaradiť do zoznamu", ZOZNAMY_DOPYTOV, key="dopyty_ciel_zoznam")
            with a2:
                pozn_text = st.text_input("Poznámka k zaradeniu", key="dopyty_pozn_text")
            with a3:
                st.write("")
                if st.button("✅ Dokončiť / Zaradiť", use_container_width=True, key="btn_dokoncit_dopyt"):
                    ok, spr = zarad_dopyt_do_zoznamu(int(vybrany_id), ciel_zoznam, poznamka=pozn_text)
                    if ok:
                        st.success(spr)
                        st.rerun()
                    else:
                        st.error(spr)

            if st.button("🗑️ Vymazať vybraný dopyt", type="secondary", key="btn_zmazat_dopyt"):
                ok_d, spr_d = vymaz_dopyt(int(vybrany_id))
                if ok_d:
                    st.success(spr_d)
                    st.rerun()
                else:
                    st.error(spr_d)

    diag = get_posledne_diagnostiky()
    if diag:
        with st.expander(f"🛠️ Diagnostický denník ({len(diag)})", expanded=False):
            st.dataframe(pd.DataFrame(diag), use_container_width=True, hide_index=True)
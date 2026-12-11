# ==============================================================================
# moduly/dopyty_modul.py - 24/7 SONDÁR, 4-ZÓNOVÝ SEMAFOR, VLÁKNA & VALIDÁTOR
# ==============================================================================
from __future__ import annotations

import datetime as dt
from difflib import SequenceMatcher
import email
from email.header import decode_header
from email.utils import parsedate_to_datetime
import hashlib
import imaplib
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
from typing import Any

import pandas as pd
import streamlit as st

try:
    from databaze import get_connection, init_all_tables, vloz_dopyt
except Exception:
    def get_connection(db_path: str = "asistent.db") -> sqlite3.Connection:
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def init_all_tables() -> None:
        pass

    def vloz_dopyt(data: dict[str, Any]) -> int:
        return 0

try:
    from validator import EtienAsistentValidator
except Exception:
    EtienAsistentValidator = None  # type: ignore[misc, assignment]

try:
    from pravidla import (
        HODINOVE_SADZBY,
        KM_TAM,
        LEGISLATIVA,
        MAX_DENNY_LIMIT_HODIN,
        MESTA_CR,
        ZONA_CERVENA,
        ZONA_ODZNAK,
        ZONA_ORANZOVA,
        ZONA_POPIS,
        ZONA_PORADIE,
        ZONA_ZELENA,
        ZONA_ZLTA,
        _cislo,
        ako_datum,
        bez_diakritiky,
        je_krizovy_text,
        kategoria_sluzby,
        kod_krajiny,
        navrhni_zretazenie_trasy,
        peniaze,
        rozpoznej_kontext_lokality,
        vyhodnot_harmonogram,
        vyhodnot_zonu_semafora,
        vypocitaj_naklady,
        zostav_hlavicku_idoklady,
    )
except Exception:
    HODINOVE_SADZBY = {
        "SR": {"Supervízia": 55.0, "Krízová intervencia": 70.0, "Vzdelávanie / Kurz": 80.0, "Konzultácia v teréne": 55.0, "Iné": 55.0},
        "ČR": {"Supervízia": 1400.0, "Krízová intervencia": 1800.0, "Vzdelávanie / Kurz": 2000.0, "Konzultácia v teréne": 1400.0, "Iné": 1400.0},
    }
    KM_TAM = {"bratislava": 10, "trnava": 90, "nitra": 180, "brno": 260, "praha": 660}
    LEGISLATIVA = {
        "SR": {"mena": "EUR", "symbol": "€", "entita": "PhDr. Štefan Šarközy (SR)", "idoklady_okruh": "SR_EUR"},
        "ČR": {"mena": "CZK", "symbol": "Kč", "entita": "Etien Institut s.r.o. (ČR)", "idoklady_okruh": "CR_CZK"},
    }
    MAX_DENNY_LIMIT_HODIN = 10.0
    MESTA_CR = {"brno", "praha"}
    ZONA_CERVENA, ZONA_ORANZOVA, ZONA_ZLTA, ZONA_ZELENA = "ČERVENÁ", "ORANŽOVÁ", "ŽLTÁ", "ZELENÁ"
    ZONA_ODZNAK = {"ČERVENÁ": "🔴", "ORANŽOVÁ": "🟠", "ŽLTÁ": "🟡", "ZELENÁ": "🟢"}
    ZONA_POPIS = {
        "ČERVENÁ": "Akútny podnet / kríza / pravidlo na potvrdenie",
        "ORANŽOVÁ": "Chýbajú údaje (po doplnení automaticky prejde do žltej)",
        "ŽLTÁ": "Doladenie, návrhy, zreťazenie a nadväznosti",
        "ZELENÁ": "Komplet spracované (uložené / Google Kalendár / iDoklady)",
    }
    ZONA_PORADIE = {"ČERVENÁ": 0, "ORANŽOVÁ": 1, "ŽLTÁ": 2, "ZELENÁ": 3}

    def _cislo(h: Any, predvolene: float = 0.0) -> float:
        try:
            return float(str(h).replace(",", "."))
        except Exception:
            return float(predvolene)

    def ako_datum(h: Any) -> dt.date | None:
        if isinstance(h, dt.datetime):
            return h.date()
        if isinstance(h, dt.date):
            return h
        s = str(h or "").strip()[:10]
        try:
            return dt.datetime.strptime(s, "%Y-%m-%d").date() if s else None
        except Exception:
            return None

    def bez_diakritiky(t: str | None) -> str:
        n = unicodedata.normalize("NFKD", str(t or ""))
        return "".join(c for c in n if not unicodedata.combining(c)).lower()

    def je_krizovy_text(t: str | None) -> bool:
        return any(k in bez_diakritiky(t) for k in ("kriza", "akutn", "okamzit", "incident", "ohrozen", "urgent"))

    def kategoria_sluzby(n: str | None) -> str:
        t = bez_diakritiky(n)
        if "kriz" in t:
            return "Krízová intervencia"
        if "vzdel" in t or "kurz" in t:
            return "Vzdelávanie / Kurz"
        if "konzult" in t:
            return "Konzultácia v teréne"
        return "Iné" if t.startswith("ine") else "Supervízia"

    def kod_krajiny(h: Any) -> str:
        u = str(h or "").upper()
        return "ČR" if ("ČR" in u or "CZ" in u or "CZK" in u or any(m in bez_diakritiky(h) for m in MESTA_CR)) else "SR"

    def navrhni_zretazenie_trasy(miesta: list[str]) -> dict[str, Any]:
        return {"da_sa_zretazit": False, "skupina": "", "poradie_zastavok": miesta, "poznamka": ""}

    def peniaze(s: Any, m: str = "EUR") -> str:
        return f"{_cislo(s, 0.0):,.2f} {m}".replace(",", " ").replace(".", ",")

    def rozpoznej_kontext_lokality(t: str | None) -> dict[str, Any]:
        raw = str(t or "").strip()
        kraj = kod_krajiny(raw)
        km = 0
        for k, v in KM_TAM.items():
            if k in bez_diakritiky(raw):
                km = int(v)
                break
        return {"lokalita": raw, "krajina": kraj, "mena": LEGISLATIVA[kraj]["mena"], "km_tam": km}

    def vyhodnot_harmonogram(d: dt.date, h: Any, s: str | None, km_tam: Any = 0.0) -> dict[str, Any]:
        return {"vyzaduje_vynimku": False, "varovania": []}

    def vyhodnot_zonu_semafora(
        chybajuce_udaje: list[str] | None = None,
        je_kriza: bool = False,
        vyzaduje_vynimku: bool = False,
        vynimka_potvrdena: bool = False,
        komplet_spracovane: bool = False,
    ) -> dict[str, Any]:
        chyba = [str(x).strip() for x in (chybajuce_udaje or []) if str(x or "").strip()]
        if je_kriza or (vyzaduje_vynimku and not vynimka_potvrdena):
            z = ZONA_CERVENA
        elif chyba:
            z = ZONA_ORANZOVA
        elif komplet_spracovane:
            z = ZONA_ZELENA
        else:
            z = ZONA_ZLTA
        return {"zona": z, "odznak": ZONA_ODZNAK[z], "popis": ZONA_POPIS[z], "poradie": ZONA_PORADIE[z], "chybajuce_udaje": chyba}

    def vypocitaj_naklady(krajina: Any, sluzba: str | None, hodiny_sluzby: Any, km_tam: Any, spatocna: bool = False) -> dict[str, Any]:
        kraj = kod_krajiny(krajina)
        h = max(0.0, _cislo(hodiny_sluzby, 0.0))
        sadzba = HODINOVE_SADZBY[kraj].get(kategoria_sluzby(sluzba), 55.0)
        cena = round(h * sadzba, 2)
        return {"krajina": kraj, "mena": LEGISLATIVA[kraj]["mena"], "sadzba": sadzba, "cena_sluzby": cena, "celkom": cena}

    def zostav_hlavicku_idoklady(krajina: Any) -> dict[str, str]:
        kraj = kod_krajiny(krajina)
        return {"krajina": kraj, **LEGISLATIVA[kraj]}

try:
    from moduly import gcal_sync_modul as _gcal_sync_modul
except Exception:
    _gcal_sync_modul = None

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_DIR = os.path.join(BASE_DIR, "Archív")
GCAL_QUEUE_FILE = os.path.join(ARCHIVE_DIR, "gcal_schvalene_podklady.json")
SMS_QUEUE_FILE = os.path.join(ARCHIVE_DIR, "sms_vstup.json")

PARTNERI_SR: list[str] = [
    "DSS Partizánske",
    "Spojená škola Partizánske",
    "CDR Partizánske",
    "KC Jelka",
    "CDR Piešťany",
    "Pezinok",
    "Trnava",
    "Nitra",
]

PARTNERI_CZ: list[str] = [
    "Brno - Klient ČR",
    "Praha - Klient ČR",
    "Ostrava - Klient ČR",
    "Zlobice / Bystřice - ČR",
]

CIELOVE_ZOZNAMY: tuple[str, ...] = (
    "Fa",
    "dop",
    "nedokončene",
    "Archív",
    "SCHVÁLENÉ",
    "VYJEDNÁVANIE",
)

OPRAVY_PREKLEPOV: dict[str, str] = {
    "supwervizia": "supervizia",
    "supwerviziu": "supervizia",
    "superviz": "supervizia",
    "superviziu": "supervizia",
    "supervizie": "supervizia",
    "supervzia": "supervizia",
    "superivzia": "supervizia",
    "skuponovu": "skupinovu",
    "skupinova": "skupinova",
    "konzulat": "konzultacia",
    "konzultac": "konzultacia",
    "konzultacia": "konzultacia",
    "konzultaciu": "konzultacia",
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
    "vyjazd": "vyjazd",
    "vyjadz": "vyjazd",
    "ubytko": "ubytovanie",
    "noclah": "ubytovanie",
    "hod": "hodin",
    "hod.": "hodin",
    "krizova": "kriza",
    "akutne": "akutne",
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
    "incident",
    "ohrozen",
    "kolaps",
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

_POZADIE_LOCK = threading.Lock()
_POZADIE_STARTED = False
_VALIDATOR_CACHE: Any = None
_LAST_CYCLE_TS: float = 0.0
_LAST_CYCLE_STATUS: str = "24/7 Sondár pripravený."


def _get_validator() -> Any:
    global _VALIDATOR_CACHE
    if _VALIDATOR_CACHE is None and EtienAsistentValidator is not None:
        try:
            _VALIDATOR_CACHE = EtienAsistentValidator()
        except Exception:
            _VALIDATOR_CACHE = False
    return _VALIDATOR_CACHE if _VALIDATOR_CACHE else None


def _ensure_column(cursor: Any, table: str, column: str, col_def: str) -> None:
    cursor.execute(f"PRAGMA table_info({table})")
    existing = {r[1] for r in cursor.fetchall()}
    if column not in existing:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def _init_modul_tabulky() -> None:
    try:
        init_all_tables()
    except Exception:
        pass
    try:
        conn = get_connection()
        cur = conn.cursor()
        _ensure_column(cur, "dopyty", "zona", "TEXT DEFAULT 'ŽLTÁ'")
        _ensure_column(cur, "dopyty", "thread_key", "TEXT DEFAULT ''")
        _ensure_column(cur, "dopyty", "kanal", "TEXT DEFAULT 'manuálny'")
        _ensure_column(cur, "dopyty", "zoznam_zaradenia", "TEXT DEFAULT ''")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS dopyty_notifikacie (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                notif_key TEXT UNIQUE,
                dopyt_id INTEGER,
                zona TEXT,
                sprava TEXT,
                precitane INTEGER DEFAULT 0,
                vytvorene TEXT
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS sondar_spracovane_spravy (
                msg_hash TEXT PRIMARY KEY,
                kanal TEXT,
                thread_key TEXT,
                dopyt_id INTEGER,
                spracovane_kedy TEXT
            )
            """
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def ocisti_a_normalizuj_text(text: str | None) -> str:
    """Odstráni diakritiku, zjednotí medzery a opraví známe preklepy."""
    norm = bez_diakritiky(text)
    if not norm:
        return ""
    norm = re.sub(r"[-_/]+", " ", norm)
    tokens = re.findall(r"[a-z0-9_]+|[^\s\w]", norm)
    opravene = [OPRAVY_PREKLEPOV.get(tok, tok) for tok in tokens]
    return re.sub(r"\s+", " ", " ".join(opravene)).strip()


def _ma_podobne_klucove_slovo(token: str, cielove_slova: set[str], min_pomer: float = 0.84) -> bool:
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


def semanticka_kontrola_dopytu(subject: str | None, body: str | None) -> dict[str, Any]:
    """Overí prítomnosť kľúčových a krízových výrazov v texte po normalizácii."""
    cisty = ocisti_a_normalizuj_text(f"{subject or ''} {body or ''}")
    tokeny = set(cisty.split())
    zhody_kluc = sorted(
        {
            t
            for t in tokeny
            if t in KLUCove_SLOVA_PRAX or _ma_podobne_klucove_slovo(t, KLUCove_SLOVA_PRAX)
        }
    )
    zhody_kriza = sorted(
        {
            k
            for k in KRIZOVE_SLOVA
            if k in cisty or any(t in KRIZOVE_SLOVA or _ma_podobne_klucove_slovo(t, KRIZOVE_SLOVA) for t in tokeny)
        }
    )
    return {
        "cisty_text": cisty,
        "ma_klucove_slova": bool(zhody_kluc),
        "zhody_klucove": zhody_kluc,
        "je_kriza": bool(zhody_kriza) or je_krizovy_text(cisty),
        "zhody_kriza": zhody_kriza,
    }


def vytvor_thread_key(odosielatel: str, predmet: str, miesto: str, datum_akcie: str) -> str:
    """Vytvorí kľúč na spájanie odpovedí do rovnakého vlákna."""
    cisty_predmet = re.sub(r"^(re|fw|fwd)\s*:\s*", "", ocisti_a_normalizuj_text(predmet), flags=re.IGNORECASE)
    kandidat = f"{bez_diakritiky(odosielatel)[:30]}|{cisty_predmet[:40]}|{bez_diakritiky(miesto)[:20]}|{str(datum_akcie or '')[:10]}"
    return hashlib.sha1(kandidat.encode("utf-8")).hexdigest()[:16]


def _vypocitaj_msg_hash(kanal: str, msg_id: str, odosielatel: str, text: str) -> str:
    raw = f"{bez_diakritiky(kanal)}|{str(msg_id or '').strip()}|{bez_diakritiky(odosielatel)[:50]}|{ocisti_a_normalizuj_text(text)[:240]}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def vyhodnot_text_sondara(text: str | None, sluzba_predvolena: str = "Supervízia") -> dict[str, Any]:
    """Vyhodnotí text dopytu: kríza, kategória služby, hodiny, krajina, mena a odhad sumy."""
    raw = str(text or "").strip()
    sem = semanticka_kontrola_dopytu("", raw)
    norm = sem["cisty_text"]
    kriza = bool(sem["je_kriza"]) or je_krizovy_text(raw)

    kat = kategoria_sluzby(f"{sluzba_predvolena} {norm}")
    match_hod = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(?:h|hod|hodin|hodiny|hodín)\b", norm)
    hodiny = max(0.5, _cislo(match_hod.group(1), 6.0)) if match_hod else 6.0

    kontext = rozpoznej_kontext_lokality(raw)
    krajina = kontext.get("krajina") or kod_krajiny(raw)
    mena = kontext.get("mena") or LEGISLATIVA.get(krajina, LEGISLATIVA["SR"])["mena"]
    km_tam = _cislo(kontext.get("km_tam"), 0.0)

    nakl = vypocitaj_naklady(krajina, kat, hodiny, km_tam, spatocna=False)
    odhad_suma = _cislo(nakl.get("celkom"), round(hodiny * HODINOVE_SADZBY[krajina].get(kat, 55.0), 2))

    return {
        "kriza": kriza,
        "ma_klucove_slova": sem["ma_klucove_slova"],
        "zhody_klucove": sem["zhody_klucove"],
        "kategoria_sluzby": kat,
        "hodiny": hodiny,
        "krajina": krajina,
        "mena": mena,
        "km_tam": km_tam,
        "lokalita": kontext.get("lokalita") or "",
        "odhad_suma": odhad_suma,
    }


def urci_zonu_dopytu(
    partner_text: str,
    sluzba_text: str,
    datum_akcie_str: str,
    stav_text: str,
    text_spravy: str,
    komplet_odsúhlasene: bool = False,
    vynimka_potvrdena: bool = False,
) -> tuple[str, list[str], dict[str, Any]]:
    """
    Určí 4-zónový semafor pre dopyt:
    - ČERVENÁ: kríza / akútny zásah alebo nepotvrdená výnimka / porušenie režimu
    - ORANŽOVÁ: chýba kľúčový údaj (po doplnení automaticky prejde do ŽLTEJ)
    - ŽLTÁ: základné údaje doplnené, prebieha doladenie / návrhy
    - ZELENÁ: komplet spracované a odsúhlasené bez otvorených chýb
    """
    chybajuce: list[str] = []
    p_clean = str(partner_text or "").strip()
    if not p_clean or bez_diakritiky(p_clean) in {
        "neznama organizacia",
        "neznamy",
        "n/a",
        "-- vlastny / novy partner --",
        "manualny vstup",
    }:
        chybajuce.append("partner / organizácia / lokalita")

    if not str(sluzba_text or "").strip():
        chybajuce.append("typ služby")

    d_obj = ako_datum(datum_akcie_str)
    if d_obj is None:
        chybajuce.append("dátum akcie")

    if not p_clean and not str(text_spravy or "").strip():
        chybajuce.append("text dopytu alebo organizácia")

    spojeny = f"{partner_text or ''} {sluzba_text or ''} {text_spravy or ''} {stav_text or ''}"
    sem = semanticka_kontrola_dopytu("", spojeny)
    kriza = bool(sem["je_kriza"]) or je_krizovy_text(spojeny)

    kontext = rozpoznej_kontext_lokality(f"{partner_text} {text_spravy}")
    harm = vyhodnot_harmonogram(
        d_obj or dt.date.today(),
        hodiny=6.0,
        sluzba=sluzba_text,
        km_tam=kontext.get("km_tam", 0.0),
    )
    vyzaduje_vynimku = bool(harm.get("vyzaduje_vynimku", False))

    val = _get_validator()
    if val is not None and hasattr(val, "audit_request"):
        try:
            res = val.audit_request(
                surovy_text=spojeny,
                hodiny=6.0,
                datum_obj=d_obj or dt.date.today(),
                service_type=sluzba_text or "Supervízia",
                krajina=kontext.get("krajina", "SR"),
                vynimka_potvrdena=vynimka_potvrdena,
            )
            if isinstance(res, dict) and res.get("requires_override") and not vynimka_potvrdena:
                vyzaduje_vynimku = True
        except Exception:
            pass

    stav_up = str(stav_text or "").strip().upper()
    komplet_flag = bool(komplet_odsúhlasene or stav_up in {"SCHVÁLENÉ", "SCHVÁLENÉ (VÝNIMKA)", "FA", "ARCHÍV", "UZAVRETÉ"})

    info = vyhodnot_zonu_semafora(
        chybajuce_udaje=chybajuce,
        je_kriza=kriza,
        vyzaduje_vynimku=vyzaduje_vynimku,
        vynimka_potvrdena=vynimka_potvrdena,
        komplet_spracovane=komplet_flag and not chybajuce,
    )
    return info["zona"], chybajuce, info


def celodenny_kontext_dopytu(
    datum_akcie_str: str,
    aktualne_miesto: str = "",
    aktualne_hodiny: float = 0.0,
    ignoruj_id: int | None = None,
) -> dict[str, Any]:
    """Vyhodnotí celodenný kontext dňa (ostatné akcie, súčet hodín, návrh zreťazenia trasy)."""
    d_obj = ako_datum(datum_akcie_str)
    if d_obj is None:
        return {"den_hodiny": 0.0, "pocet_akcii": 0, "miesta": [], "upozornenia": [], "zretazenie": {}}

    d_str = d_obj.strftime("%Y-%m-%d")
    miesta: list[str] = []
    hodiny_ostatne = 0.0
    pocet = 0

    try:
        conn = get_connection()
        cur = conn.cursor()
        if ignoruj_id is not None:
            rows = cur.execute(
                "SELECT id, miesto, hodiny, sluzby FROM dopyty WHERE datum_akcie = ? AND id != ?",
                (d_str, int(ignoruj_id)),
            ).fetchall()
        else:
            rows = cur.execute(
                "SELECT id, miesto, hodiny, sluzby FROM dopyty WHERE datum_akcie = ?",
                (d_str,),
            ).fetchall()
        conn.close()
        for r in rows or []:
            pocet += 1
            m_txt = str(r[1] or "").strip()
            if m_txt:
                miesta.append(m_txt)
            hodiny_ostatne += max(0.0, _cislo(r[2], 0.0))
    except Exception:
        pass

    if str(aktualne_miesto or "").strip():
        miesta.append(str(aktualne_miesto).strip())

    spolu_hodiny = round(hodiny_ostatne + max(0.0, _cislo(aktualne_hodiny, 0.0)), 1)
    zretaz = navrhni_zretazenie_trasy(miesta)
    upozornenia: list[str] = []

    if spolu_hodiny > MAX_DENNY_LIMIT_HODIN:
        upozornenia.append(f"Súčet hodín v deň {d_str} ({spolu_hodiny:g} h) presahuje denný limit {MAX_DENNY_LIMIT_HODIN:g} h.")
    if zretaz.get("da_sa_zretazit") and zretaz.get("poznamka"):
        upozornenia.append(str(zretaz["poznamka"]))

    return {
        "datum": d_str,
        "den_hodiny": spolu_hodiny,
        "pocet_akcii": pocet + (1 if str(aktualne_miesto or "").strip() else 0),
        "miesta": list(dict.fromkeys(miesta)),
        "upozornenia": upozornenia,
        "zretazenie": zretaz,
    }


def _spust_zapis_do_gcal_po_zelenej(dopyt_id: int, zaznam: dict[str, Any]) -> str:
    """Zapíše odsúhlasený dopyt do Google Kalendára alebo uloží podklad do archívu pre kalendár."""
    if _gcal_sync_modul is not None:
        for fn_name in ("sync_dopyt_do_kalendara", "zapis_dopyt_do_kalendara", "uloz_udalost_z_dopytu"):
            fn = getattr(_gcal_sync_modul, fn_name, None)
            if callable(fn):
                try:
                    res = fn(zaznam)
                    if isinstance(res, str) and res.strip():
                        return res.strip()
                    return "Zapísané cez gcal_sync_modul."
                except Exception as e:
                    return f"Kalendár vrátený s hlásením: {e}"

    try:
        os.makedirs(ARCHIVE_DIR, exist_ok=True)
        polozky: list[dict[str, Any]] = []
        if os.path.exists(GCAL_QUEUE_FILE):
            with open(GCAL_QUEUE_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    polozky = loaded
        polozky.append(
            {
                "dopyt_id": dopyt_id,
                "zapisane": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                **zaznam,
            }
        )
        with open(GCAL_QUEUE_FILE, "w", encoding="utf-8") as f:
            json.dump(polozky[-200:], f, ensure_ascii=False, indent=2)
        return "Podklad pre Google Kalendár pripravený v Archív/gcal_schvalene_podklady.json."
    except Exception as e:
        return f"Podklad pre kalendár sa nepodarilo zapísať: {e}"


def _zapis_notifikaciu(dopyt_id: int | None, zona: str, sprava: str) -> None:
    if not sprava:
        return
    notif_key = hashlib.sha1(f"{dopyt_id}|{zona}|{sprava}".encode("utf-8")).hexdigest()[:20]
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            """
            INSERT OR IGNORE INTO dopyty_notifikacie (notif_key, dopyt_id, zona, sprava, precitane, vytvorene)
            VALUES (?, ?, ?, ?, 0, ?)
            """,
            (notif_key, dopyt_id, zona, sprava[:300], dt.datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def uloz_alebo_zluc_dopyt(
    partner: str,
    sluzby: str,
    datum_akcie: str,
    hodiny: float = 6.0,
    celkova_suma: float | None = None,
    krajina: str | None = None,
    mena: str | None = None,
    km: float | None = None,
    stav: str = "VYJEDNÁVANIE",
    poznamka: str = "",
    kanal: str = "manuálny",
    msg_id: str = "",
    predmet: str = "",
    komplet_odsúhlasene: bool = False,
    vynimka_potvrdena: bool = False,
) -> dict[str, Any]:
    """
    Vloží nový dopyt alebo pripojí aktualizáciu k existujúcemu vláknu (thread_key),
    chráni pred duplicitami a automaticky určuje zónu semafora.
    """
    _init_modul_tabulky()
    msg_hash = _vypocitaj_msg_hash(kanal, msg_id, partner, f"{predmet} {poznamka} {sluzby}")

    try:
        conn = get_connection()
        cur = conn.cursor()
        if msg_hash:
            uz_bol = cur.execute(
                "SELECT dopyt_id FROM sondar_spracovane_spravy WHERE msg_hash = ?",
                (msg_hash,),
            ).fetchone()
            if uz_bol:
                conn.close()
                return {"ok": True, "duplicita": True, "dopyt_id": uz_bol[0], "zona": ZONA_ZLTA}
        conn.close()
    except Exception:
        pass

    analyza = vyhodnot_text_sondara(f"{partner} {predmet} {sluzby} {poznamka}", sluzba_predvolena=sluzby)
    kontext = rozpoznej_kontext_lokality(f"{partner} {poznamka}")

    kraj = kod_krajiny(krajina or kontext.get("krajina") or analyza.get("krajina") or "SR")
    men = str(mena or LEGISLATIVA.get(kraj, LEGISLATIVA["SR"])["mena"]).upper()
    hod_v = max(0.0, _cislo(hodiny, analyza.get("hodiny", 6.0)))
    km_v = max(0.0, _cislo(km if km is not None else kontext.get("km_tam"), 0.0))

    nakl = vypocitaj_naklady(kraj, sluzby, hod_v, km_v, spatocna=False)
    suma_v = max(0.0, _cislo(celkova_suma if celkova_suma is not None else nakl.get("celkom"), analyza.get("odhad_suma", 0.0)))

    d_obj = ako_datum(datum_akcie) or dt.date.today()
    d_str = d_obj.strftime("%Y-%m-%d")
    t_key = vytvor_thread_key(partner, predmet or sluzby, partner, d_str)

    zona, chybajuce, sem_info = urci_zonu_dopytu(
        partner_text=partner,
        sluzba_text=sluzby,
        datum_akcie_str=d_str,
        stav_text=stav,
        text_spravy=f"{predmet} {poznamka}",
        komplet_odsúhlasene=komplet_odsúhlasene,
        vynimka_potvrdena=vynimka_potvrdena,
    )

    dopyt_id: int | None = None
    zluceny = False

    try:
        conn = get_connection()
        cur = conn.cursor()
        exist_row = cur.execute(
            "SELECT id, poznamka, hodiny, celkova_suma FROM dopyty WHERE thread_key = ? AND thread_key != '' ORDER BY id DESC LIMIT 1",
            (t_key,),
        ).fetchone()

        if exist_row and kanal != "manuálny":
            dopyt_id = int(exist_row[0])
            stara_pozn = str(exist_row[1] or "")
            nova_pozn = f"{stara_pozn}\n[Aktualizácia {dt.datetime.now().strftime('%Y-%m-%d %H:%M')} | {kanal}]: {poznamka}".strip()
            cur.execute(
                "UPDATE dopyty SET poznamka = ?, zona = ?, stav = ? WHERE id = ?",
                (nova_pozn, zona, stav, dopyt_id),
            )
            zluceny = True
        else:
            dopyt_id = int(
                vloz_dopyt(
                    {
                        "datum_vytvorenia": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "sluzby": str(sluzby or "Supervízia").strip(),
                        "hodiny": hod_v,
                        "miesto": str(partner or "").strip(),
                        "krajina": kraj,
                        "datum_akcie": d_str,
                        "stav": str(stav or "VYJEDNÁVANIE").strip(),
                        "mena": men,
                        "celkova_suma": suma_v,
                        "km": km_v,
                        "poznamka": str(poznamka or "").strip(),
                    }
                )
                or 0
            )
            if dopyt_id > 0:
                cur.execute(
                    "UPDATE dopyty SET zona = ?, thread_key = ?, kanal = ? WHERE id = ?",
                    (zona, t_key, kanal, dopyt_id),
                )

        if msg_hash:
            cur.execute(
                "INSERT OR IGNORE INTO sondar_spracovane_spravy (msg_hash, kanal, thread_key, dopyt_id, spracovane_kedy) VALUES (?, ?, ?, ?, ?)",
                (msg_hash, kanal, t_key, dopyt_id, dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            )
        conn.commit()
        conn.close()
    except Exception:
        pass

    gcal_info = ""
    if zona == ZONA_ZELENA and dopyt_id:
        gcal_info = _spust_zapis_do_gcal_po_zelenej(
            dopyt_id,
            {
                "partner": partner,
                "sluzby": sluzby,
                "datum_akcie": d_str,
                "hodiny": hod_v,
                "celkova_suma": suma_v,
                "mena": men,
                "krajina": kraj,
            },
        )

    if zona in {ZONA_CERVENA, ZONA_ORANZOVA}:
        odznak = ZONA_ODZNAK.get(zona, "🟠")
        popis_chyb = f" (chýba: {', '.join(chybajuce)})" if chybajuce else ""
        _zapis_notifikaciu(dopyt_id, zona, f"{odznak} {partner or 'Nový dopyt'} – {sluzby}{popis_chyb}")

    return {
        "ok": True,
        "duplicita": False,
        "zluceny": zluceny,
        "dopyt_id": dopyt_id,
        "zona": zona,
        "chybajuce": chybajuce,
        "semafor": sem_info,
        "gcal_info": gcal_info,
    }


def aktualizuj_a_zarad_dopyt(
    dopyt_id: int,
    partner: str,
    sluzby: str,
    datum_akcie: str,
    hodiny: float,
    celkova_suma: float,
    krajina: str,
    mena: str,
    km: float,
    stav: str,
    cielovy_zoznam: str,
    poznamka: str = "",
    komplet_odsúhlasene: bool = False,
    vynimka_potvrdena: bool = False,
) -> dict[str, Any]:
    """Uloží zmeny konkrétneho dopytu, prepočíta zónu a zaradí ho do zoznamu (Fa, dop, nedokončene, Archív...)."""
    if int(dopyt_id) <= 0:
        return {"ok": False, "gcal_info": ""}
    _init_modul_tabulky()

    kraj = kod_krajiny(krajina or partner)
    men = str(mena or LEGISLATIVA.get(kraj, LEGISLATIVA["SR"])["mena"]).upper()
    hod_v = max(0.0, _cislo(hodiny, 0.0))
    suma_v = max(0.0, _cislo(celkova_suma, 0.0))
    km_v = max(0.0, _cislo(km, 0.0))
    d_obj = ako_datum(datum_akcie)
    d_str = d_obj.strftime("%Y-%m-%d") if d_obj else str(datum_akcie or "").strip()

    ciel = str(cielovy_zoznam or "").strip()
    efektivny_stav = "FAKTUROVANÉ" if ciel == "Fa" else ("ARCHIVOVANÉ" if ciel == "Archív" else (ciel or stav))

    zona, chybajuce, _ = urci_zonu_dopytu(
        partner_text=partner,
        sluzba_text=sluzby,
        datum_akcie_str=d_str,
        stav_text=efektivny_stav,
        text_spravy=poznamka,
        komplet_odsúhlasene=komplet_odsúhlasene or (efektivny_stav.upper() in {"SCHVÁLENÉ", "FAKTUROVANÉ", "ARCHIVOVANÉ"}),
        vynimka_potvrdena=vynimka_potvrdena,
    )

    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE dopyty
            SET miesto = ?, sluzby = ?, datum_akcie = ?, hodiny = ?, celkova_suma = ?,
                krajina = ?, mena = ?, km = ?, stav = ?, zona = ?, zoznam_zaradenia = ?, poznamka = ?
            WHERE id = ?
            """,
            (
                str(partner or "").strip(),
                str(sluzby or "").strip(),
                d_str,
                hod_v,
                suma_v,
                kraj,
                men,
                km_v,
                efektivny_stav,
                zona,
                ciel,
                str(poznamka or "").strip(),
                int(dopyt_id),
            ),
        )

        if ciel == "Fa":
            exist_fa = cur.execute("SELECT 1 FROM vnutorne_faktury WHERE dopyt_id = ? LIMIT 1", (int(dopyt_id),)).fetchone()
            if not exist_fa:
                hlav = zostav_hlavicku_idoklady(kraj)
                odberatel = str(partner or "Klient")
                popis = f"• {sluzby} ({d_str}): {hod_v:g} hod."
                payload = json.dumps(
                    {
                        "OdberatelNazov": odberatel,
                        "DatumAkcie": d_str,
                        "SumaZaSluzby": suma_v,
                        "Kilometre": km_v,
                        "Krajina": kraj,
                        "IdokladyOkruh": hlav["idoklady_okruh"],
                    },
                    ensure_ascii=False,
                )
                cur.execute(
                    """
                    INSERT INTO vnutorne_faktury (
                        dopyt_id, datum_generovania, entita, odberatel, popis_sluzieb,
                        suma_celkom, mena, stav_podkladu, json_payload
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'PODKLAD FA (DOPYTY)', ?)
                    """,
                    (
                        int(dopyt_id),
                        dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                        hlav["entita"],
                        odberatel,
                        popis,
                        suma_v,
                        men,
                        payload,
                    ),
                )

        conn.commit()
        conn.close()
    except Exception:
        return {"ok": False, "gcal_info": ""}

    gcal_info = ""
    if zona == ZONA_ZELENA:
        gcal_info = _spust_zapis_do_gcal_po_zelenej(
            int(dopyt_id),
            {
                "partner": partner,
                "sluzby": sluzby,
                "datum_akcie": d_str,
                "hodiny": hod_v,
                "celkova_suma": suma_v,
                "mena": men,
                "krajina": kraj,
                "zoznam": ciel,
            },
        )

    return {"ok": True, "zona": zona, "chybajuce": chybajuce, "gcal_info": gcal_info}


def zarad_dopyt_do_zoznamu(dopyt_id: int, cielovy_zoznam: str, poznamka_doplnok: str = "") -> bool:
    """Rýchle zaradenie dopytu do cieľového zoznamu (Fa, dop, nedokončene, Archív...)."""
    if int(dopyt_id) <= 0:
        return False
    _init_modul_tabulky()
    try:
        conn = get_connection()
        cur = conn.cursor()
        row = cur.execute(
            "SELECT miesto, sluzby, datum_akcie, hodiny, celkova_suma, krajina, mena, km, stav, poznamka FROM dopyty WHERE id = ?",
            (int(dopyt_id),),
        ).fetchone()
        conn.close()
        if not row:
            return False
        stara = str(row[9] or "")
        doplnok = f"[{dt.datetime.now().strftime('%Y-%m-%d %H:%M')} -> {cielovy_zoznam}] {poznamka_doplnok}".strip()
        spoj_pozn = f"{stara}\n{doplnok}".strip() if stara else doplnok
        res = aktualizuj_a_zarad_dopyt(
            dopyt_id=int(dopyt_id),
            partner=str(row[0] or ""),
            sluzby=str(row[1] or "Supervízia"),
            datum_akcie=str(row[2] or ""),
            hodiny=_cislo(row[3], 6.0),
            celkova_suma=_cislo(row[4], 0.0),
            krajina=str(row[5] or "SR"),
            mena=str(row[6] or "EUR"),
            km=_cislo(row[7], 0.0),
            stav=str(row[8] or "VYJEDNÁVANIE"),
            cielovy_zoznam=cielovy_zoznam,
            poznamka=spoj_pozn,
            komplet_odsúhlasene=cielovy_zoznam in {"Fa", "Archív", "SCHVÁLENÉ"},
        )
        return bool(res.get("ok"))
    except Exception:
        return False


def zmaz_dopyt(dopyt_id: int) -> bool:
    """Vymaže dopyt podľa ID."""
    if int(dopyt_id) <= 0:
        return False
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("DELETE FROM dopyty WHERE id = ?", (int(dopyt_id),))
        conn.commit()
        ok = cur.rowcount > 0
        conn.close()
        return ok
    except Exception:
        return False


def _nacitaj_zberne_mobilne_spravy() -> list[dict[str, Any]]:
    """Načíta preposlané alebo uložené SMS/WhatsApp/Messenger správy zo zberného JSON súboru."""
    if not os.path.exists(SMS_QUEUE_FILE):
        return []
    try:
        with open(SMS_QUEUE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        vystup: list[dict[str, Any]] = []
        for idx, s in enumerate(data):
            if isinstance(s, dict):
                vystup.append(
                    {
                        "id": str(s.get("id") or s.get("id_sms") or f"MOB-{idx}"),
                        "kanal": str(s.get("kanal") or "SMS").strip(),
                        "odosielatel": str(s.get("odosielatel") or "Mobilný kontakt").strip(),
                        "predmet": str(s.get("predmet") or "").strip(),
                        "text": str(s.get("text") or "").strip(),
                        "cas_prijatia": str(s.get("cas_prijatia") or dt.datetime.now().strftime("%Y-%m-%d %H:%M")).strip(),
                    }
                )
        return vystup
    except Exception:
        return []


def nacitaj_viackanalove_spravy(
    imap_konfig: dict[str, Any] | None = None,
    externé_spravy: list[dict[str, Any]] | None = None,
    len_neprecitane: bool = False,
) -> list[dict[str, Any]]:
    """Načíta správy z viacerých kanálov (IMAP e-mail + zberný súbor SMS/WhatsApp/Messenger + externé vstupy)."""
    vystup: list[dict[str, Any]] = _nacitaj_zberne_mobilne_spravy()

    for s in externé_spravy or []:
        if isinstance(s, dict):
            vystup.append(
                {
                    "id": str(s.get("id") or hashlib.md5(str(s).encode("utf-8")).hexdigest()[:10]),
                    "kanal": str(s.get("kanal") or "správa").strip(),
                    "odosielatel": str(s.get("odosielatel") or "Kontakt").strip(),
                    "predmet": str(s.get("predmet") or "").strip(),
                    "text": str(s.get("text") or "").strip(),
                    "cas_prijatia": str(s.get("cas_prijatia") or dt.datetime.now().strftime("%Y-%m-%d %H:%M")).strip(),
                }
            )

    if isinstance(imap_konfig, dict) and imap_konfig.get("imap_server") and imap_konfig.get("email_adresa") and imap_konfig.get("heslo"):
        try:
            srv = str(imap_konfig["imap_server"]).strip()
            port = int(imap_konfig.get("imap_port") or 993)
            addr = str(imap_konfig["email_adresa"]).strip()
            pwd = str(imap_konfig["heslo"])
            folder = str(imap_konfig.get("priecinok") or "INBOX").strip()
            limit = max(1, min(50, int(imap_konfig.get("limit") or 15)))

            mail = imaplib.IMAP4_SSL(srv, port, timeout=15)
            mail.login(addr, pwd)
            mail.select(folder)
            kriterium = "UNSEEN" if len_neprecitane else "ALL"
            typ, data = mail.search(None, kriterium)
            ids = (data[0] or b"").split()[-limit:] if typ == "OK" else []

            for num in reversed(ids):
                f_typ, msg_data = mail.fetch(num, "(RFC822)")
                if f_typ != "OK" or not msg_data:
                    continue
                raw_bytes = msg_data[0][1] if isinstance(msg_data[0], tuple) else b""
                msg = email.message_from_bytes(raw_bytes)

                def _dekoduj(h_val: str | None) -> str:
                    if not h_val:
                        return ""
                    parts = []
                    for chunk, enc in decode_header(h_val):
                        if isinstance(chunk, bytes):
                            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
                        else:
                            parts.append(str(chunk))
                    return "".join(parts).strip()

                odos = _dekoduj(msg.get("From")) or "Neznámy odosielateľ"
                predm = _dekoduj(msg.get("Subject")) or "(Bez predmetu)"
                msg_id_hdr = str(msg.get("Message-ID") or num.decode("utf-8", errors="ignore")).strip()

                try:
                    dt_parsed = parsedate_to_datetime(msg.get("Date"))
                    cas_str = dt_parsed.strftime("%Y-%m-%d %H:%M")
                except Exception:
                    cas_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")

                telo = ""
                if msg.is_multipart():
                    for part in msg.walk():
                        if part.get_content_type() == "text/plain" and not part.get("Content-Disposition"):
                            payload_b = part.get_payload(decode=True) or b""
                            telo = payload_b.decode(part.get_content_charset() or "utf-8", errors="replace")
                            break
                else:
                    payload_b = msg.get_payload(decode=True) or b""
                    telo = payload_b.decode(msg.get_content_charset() or "utf-8", errors="replace")

                vystup.append(
                    {
                        "id": msg_id_hdr,
                        "kanal": "e-mail",
                        "odosielatel": odos,
                        "predmet": predm,
                        "text": telo.strip()[:1500],
                        "cas_prijatia": cas_str,
                    }
                )
            try:
                mail.logout()
            except Exception:
                pass
        except Exception:
            pass

    return vystup


def skontrolovat_imap_schranku(len_neprecitane: bool = False) -> dict[str, Any]:
    """Spracuje nové správy z IMAP schránky a zberných mobilných kanálov (SMS/WhatsApp/Messenger)."""
    global _LAST_CYCLE_TS, _LAST_CYCLE_STATUS
    _init_modul_tabulky()
    _LAST_CYCLE_TS = time.time()

    srv = (os.getenv("ETIEN_IMAP_SERVER") or os.getenv("ETIEN_IMAP_HOST") or "").strip()
    addr = (os.getenv("ETIEN_IMAP_EMAIL") or os.getenv("ETIEN_IMAP_USER") or os.getenv("EMAIL_USER") or "").strip()
    pwd = os.getenv("ETIEN_IMAP_PASS") or os.getenv("EMAIL_APP_PASS") or ""

    imap_cfg = (
        {"imap_server": srv, "email_adresa": addr, "heslo": pwd, "limit": 15}
        if (srv and addr and pwd)
        else None
    )
    spravy = nacitaj_viackanalove_spravy(imap_konfig=imap_cfg, len_neprecitane=len_neprecitane)

    spracovanych = 0
    duplicit = 0
    for s in spravy:
        analyza = vyhodnot_text_sondara(f"{s.get('odosielatel')} {s.get('predmet')} {s.get('text')}")
        res = uloz_alebo_zluc_dopyt(
            partner=str(s.get("odosielatel") or ""),
            sluzby=str(analyza.get("kategoria_sluzby") or "Supervízia"),
            datum_akcie=str(s.get("cas_prijatia") or dt.date.today().isoformat())[:10],
            hodiny=_cislo(analyza.get("hodiny"), 6.0),
            celkova_suma=_cislo(analyza.get("odhad_suma"), 0.0),
            krajina=str(analyza.get("krajina") or "SR"),
            mena=str(analyza.get("mena") or "EUR"),
            km=_cislo(analyza.get("km_tam"), 0.0),
            stav="VYJEDNÁVANIE",
            poznamka=f"{s.get('predmet')}\n{s.get('text')}".strip(),
            kanal=str(s.get("kanal") or "e-mail"),
            msg_id=str(s.get("id") or ""),
            predmet=str(s.get("predmet") or ""),
        )
        if res.get("duplicita"):
            duplicit += 1
        elif res.get("ok"):
            spracovanych += 1

    status_txt = (
        f"24/7 Sondár: spracované {spracovanych}, duplicity {duplicit} "
        f"({dt.datetime.now().strftime('%H:%M:%S')})"
    )
    _LAST_CYCLE_STATUS = status_txt
    return {"ok": True, "spracovanych": spracovanych, "duplicit": duplicit, "status": status_txt}


def _24_7_cyklus_krok() -> None:
    """Jeden autonómny cyklus na pozadí."""
    try:
        skontrolovat_imap_schranku(len_neprecitane=True)
    except Exception:
        pass


def _slucka_pozadia(interval_sekundy: int = 7200) -> None:
    bezpecny_interval = max(60, int(interval_sekundy))
    while True:
        time.sleep(bezpecny_interval)
        _24_7_cyklus_krok()


def spusti_24_7_pozadie(interval_sekundy: int | None = None) -> None:
    """Spustí 24/7 vlákno na pozadí nanajvýš raz na proces."""
    global _POZADIE_STARTED
    if os.getenv("ETIEN_DISABLE_BG_POLLER", "").strip().lower() in {"1", "true", "yes", "ano"}:
        return
    env_int = os.getenv("ETIEN_POLL_INTERVAL_SEC", "").strip()
    int_sec = interval_sekundy if interval_sekundy is not None else (int(env_int) if env_int.isdigit() else 7200)
    with _POZADIE_LOCK:
        if _POZADIE_STARTED:
            return
        _POZADIE_STARTED = True
        t = threading.Thread(target=_slucka_pozadia, args=(int_sec,), daemon=True, name="EtienSondar24x7")
        t.start()


def _nacitaj_dopyty_df() -> pd.DataFrame:
    _init_modul_tabulky()
    try:
        conn = get_connection()
        df = pd.read_sql("SELECT * FROM dopyty ORDER BY id DESC", conn)
        conn.close()
        return df
    except Exception:
        return pd.DataFrame()


def _nacitaj_notifikacie_df() -> pd.DataFrame:
    _init_modul_tabulky()
    try:
        conn = get_connection()
        df = pd.read_sql("SELECT * FROM dopyty_notifikacie WHERE precitane = 0 ORDER BY id DESC LIMIT 15", conn)
        conn.close()
        return df
    except Exception:
        return pd.DataFrame()


def render() -> None:
    """Vykreslí modul Sondár a správu dopytov pre app.py."""
    _init_modul_tabulky()
    spusti_24_7_pozadie()

    st.header("📥 Sondár & Správa dopytov (4-zónový semafor)")
    st.caption(
        f"{ZONA_ODZNAK[ZONA_CERVENA]} {ZONA_CERVENA}: {ZONA_POPIS[ZONA_CERVENA]} • "
        f"{ZONA_ODZNAK[ZONA_ORANZOVA]} {ZONA_ORANZOVA}: {ZONA_POPIS[ZONA_ORANZOVA]} • "
        f"{ZONA_ODZNAK[ZONA_ZLTA]} {ZONA_ZLTA}: {ZONA_POPIS[ZONA_ZLTA]} • "
        f"{ZONA_ODZNAK[ZONA_ZELENA]} {ZONA_ZELENA}: {ZONA_POPIS[ZONA_ZELENA]}"
    )

    s_col1, s_col2 = st.columns([3, 1])
    s_col1.caption(f"⏱️ {_LAST_CYCLE_STATUS}")
    if s_col2.button("🔄 Spustiť sondár teraz", key="dop_btn_run_sondar"):
        res_s = skontrolovat_imap_schranku(len_neprecitane=False)
        st.success(res_s.get("status") or "Sondár prebehol.")
        st.rerun()

    df_all = _nacitaj_dopyty_df()
    notif_df = _nacitaj_notifikacie_df()

    if not notif_df.empty:
        with st.expander(f"🔔 Aktívne notifikácie ({len(notif_df)})", expanded=True):
            for _, nr in notif_df.iterrows():
                nc1, nc2, nc3 = st.columns([4, 1, 1])
                nc1.write(str(nr.get("sprava") or ""))
                nid = nr.get("dopyt_id")
                if nid and nc2.button("Otvoriť", key=f"notif_open_{nr.get('id')}"):
                    st.session_state["dopyt_vybrany_id"] = int(nid)
                    st.rerun()
                if nc3.button("OK", key=f"notif_ok_{nr.get('id')}"):
                    try:
                        conn = get_connection()
                        cur = conn.cursor()
                        cur.execute("UPDATE dopyty_notifikacie SET precitane = 1 WHERE id = ?", (int(nr.get("id")),))
                        conn.commit()
                        conn.close()
                        st.rerun()
                    except Exception:
                        pass

    with st.expander("➕ Nový dopyt / Rýchly zachytávací formulár (Oranžová → Žltá → Zelená)", expanded=True):
        p_zoznam = ["-- Vlastný / nový partner --"] + PARTNERI_SR + PARTNERI_CZ
        c1, c2, c3 = st.columns([2, 1.5, 1.5])
        p_vyber = c1.selectbox("Známy partner / lokalita", p_zoznam, key="dop_p_vyber")
        p_vlastny = c1.text_input(
            "Partner / organizácia / lokalita",
            value="" if p_vyber == "-- Vlastný / nový partner --" else p_vyber,
            placeholder="napr. DSS Partizánske, Brno, Trnava...",
            key="dop_p_vlastny",
        )
        sluzba_v = c2.selectbox(
            "Typ služby",
            ["Supervízia", "Krízová intervencia", "Konzultácia v teréne", "Vzdelávanie / Kurz", "Iné"],
            key="dop_sluzba",
        )
        datum_v = c3.date_input("Dátum akcie", value=dt.date.today(), key="dop_datum")

        c4, c5, c6, c7 = st.columns(4)
        hod_v = c4.number_input("Hodiny", min_value=0.0, max_value=24.0, step=0.5, value=6.0, key="dop_hodiny")
        kanal_v = c5.selectbox("Kanál", ["manuálny", "e-mail", "SMS", "WhatsApp", "Messenger"], key="dop_kanal")
        predmet_v = c6.text_input("Predmet / téma", value="", key="dop_predmet")
        text_v = c7.text_input("Text správy / poznámka", value="", key="dop_text")

        analyza_live = vyhodnot_text_sondara(f"{p_vlastny} {predmet_v} {text_v}", sluzba_predvolena=sluzba_v)
        kraj_live = kod_krajiny(p_vlastny or analyza_live.get("krajina") or "SR")
        mena_live = LEGISLATIVA.get(kraj_live, LEGISLATIVA["SR"])["mena"]
        km_live = _cislo(analyza_live.get("km_tam"), 0.0)
        nakl_live = vypocitaj_naklady(kraj_live, sluzba_v, hod_v, km_live, spatocna=False)
        odhad_live = _cislo(nakl_live.get("celkom"), analyza_live.get("odhad_suma", 0.0))

        suma_v = st.number_input(
            f"Odhadovaná / dohodnutá suma ({mena_live})",
            min_value=0.0,
            step=10.0,
            value=max(0.0, odhad_live),
            key="dop_suma",
        )
        ods_v = st.checkbox("Všetko overené a odsúhlasené (pripravené na ZELENÚ – komplet spracované)", value=False, key="dop_ods")
        vyn_v = st.checkbox("Potvrdzujem výnimku / akútny režim (pri ČERVENEJ zóne)", value=False, key="dop_vyn")

        zona_live, chybajuce_live, sem_live = urci_zonu_dopytu(
            partner_text=p_vlastny,
            sluzba_text=sluzba_v,
            datum_akcie_str=datum_v.strftime("%Y-%m-%d"),
            stav_text="SCHVÁLENÉ" if ods_v else "VYJEDNÁVANIE",
            text_spravy=f"{predmet_v} {text_v}",
            komplet_odsúhlasene=ods_v,
            vynimka_potvrdena=vyn_v,
        )

        chyb_txt = f" — chýba: {', '.join(chybajuce_live)}" if chybajuce_live else ""
        st.info(
            f"{sem_live.get('odznak', '🟡')} **Aktuálna zóna: {zona_live}**{chyb_txt} • "
            f"Región: **{kraj_live}** ({mena_live}) • Odhad: **{peniaze(suma_v, mena_live)}**"
        )

        den_ctx = celodenny_kontext_dopytu(datum_v.strftime("%Y-%m-%d"), aktualne_miesto=p_vlastny, aktualne_hodiny=hod_v)
        if den_ctx["upozornenia"]:
            st.warning(f"📅 **Celodenný kontext ({den_ctx['datum']}, spolu {den_ctx['den_hodiny']:g} h):** " + " | ".join(den_ctx["upozornenia"]))
        elif den_ctx["pocet_akcii"] > 1:
            st.caption(f"📅 Celodenný kontext ({den_ctx['datum']}): {den_ctx['pocet_akcii']} položky, spolu {den_ctx['den_hodiny']:g} h.")

        btn_label = "🟢 Uložiť (Komplet spracované)" if zona_live == ZONA_ZELENA else "💾 Uložiť dopyt"
        if st.button(btn_label, type="primary", use_container_width=True, key="dop_btn_uloz"):
            res = uloz_alebo_zluc_dopyt(
                partner=p_vlastny,
                sluzby=sluzba_v,
                datum_akcie=datum_v.strftime("%Y-%m-%d"),
                hodiny=hod_v,
                celkova_suma=suma_v,
                krajina=kraj_live,
                mena=mena_live,
                km=km_live,
                stav="SCHVÁLENÉ" if (zona_live == ZONA_ZELENA or ods_v) else "VYJEDNÁVANIE",
                poznamka=text_v,
                kanal=kanal_v,
                predmet=predmet_v,
                komplet_odsúhlasene=ods_v,
                vynimka_potvrdena=vyn_v,
            )
            if res.get("ok"):
                extra_gcal = f" ({res.get('gcal_info')})" if res.get("gcal_info") else ""
                st.success(f"Dopyt #{res.get('dopyt_id')} uložený v zóne **{res.get('zona')}**.{extra_gcal}")
                st.rerun()
            else:
                st.error("Dopyt sa nepodarilo uložiť.")

    st.markdown("---")
    f1, f2, f3 = st.columns([1.5, 1.5, 2])
    filter_zona = f1.selectbox(
        "Filter zóny semafora",
        ["VŠETKY", ZONA_CERVENA, ZONA_ORANZOVA, ZONA_ZLTA, ZONA_ZELENA],
        key="dop_filter_zona",
    )
    filter_kraj = f2.selectbox("Filter krajiny", ["VŠETKY", "SR", "ČR"], key="dop_filter_kraj")
    hladany_txt = f3.text_input("Hľadať partnera, službu alebo poznámku", value="", key="dop_hladat")

    if df_all.empty:
        st.info("Zatiaľ nie sú zaevidované žiadne dopyty.")
        return

    df_view = df_all.copy()
    if "zona" not in df_view.columns:
        df_view["zona"] = ZONA_ZLTA

    def _dopocitaj_zonu_riadok(r: pd.Series) -> str:
        z_db = str(r.get("zona") or "").strip().upper()
        z_calc, _, _ = urci_zonu_dopytu(
            partner_text=str(r.get("miesto") or ""),
            sluzba_text=str(r.get("sluzby") or ""),
            datum_akcie_str=str(r.get("datum_akcie") or ""),
            stav_text=str(r.get("stav") or ""),
            text_spravy=str(r.get("poznamka") or ""),
            komplet_odsúhlasene=str(r.get("stav") or "").upper() in {"SCHVÁLENÉ", "FAKTUROVANÉ", "ARCHIVOVANÉ"},
        )
        if z_db == ZONA_ORANZOVA and z_calc == ZONA_ZLTA:
            return ZONA_ZLTA
        if z_db in {ZONA_CERVENA, ZONA_ORANZOVA, ZONA_ZLTA, ZONA_ZELENA}:
            return z_db
        return z_calc

    df_view["zona_efektivna"] = df_view.apply(_dopocitaj_zonu_riadok, axis=1)
    df_view["semafor"] = df_view["zona_efektivna"].map(lambda z: f"{ZONA_ODZNAK.get(z, '🟡')} {z}")

    if filter_zona != "VŠETKY":
        df_view = df_view[df_view["zona_efektivna"] == filter_zona]
    if filter_kraj != "VŠETKY" and "krajina" in df_view.columns:
        df_view = df_view[df_view["krajina"].astype(str).str.upper() == filter_kraj]
    if hladany_txt.strip():
        q = bez_diakritiky(hladany_txt.strip())
        mask = df_view.apply(lambda r: q in bez_diakritiky(" ".join(str(v) for v in r.values)), axis=1)
        df_view = df_view[mask]

    zobraz_stlpce = [
        c
        for c in ["id", "semafor", "datum_akcie", "miesto", "krajina", "sluzby", "hodiny", "celkova_suma", "mena", "stav"]
        if c in df_view.columns
    ]
    st.dataframe(df_view[zobraz_stlpce], use_container_width=True, hide_index=True)

    valid_ids = [int(x) for x in df_view["id"].dropna().tolist() if _cislo(x, 0) > 0] if "id" in df_view.columns else []
    if valid_ids:
        st.subheader("⚙️ Detail, celodenný kontext, zaradenie a zmazanie vybraného dopytu")
        predvol_id = int(st.session_state.get("dopyt_vybrany_id") or valid_ids[0])
        if predvol_id not in valid_ids:
            predvol_id = valid_ids[0]

        sel_id = st.selectbox("Vyberte ID dopytu", valid_ids, index=valid_ids.index(predvol_id), key="dop_sel_id")
        row_sel = df_view[df_view["id"] == sel_id].iloc[0]

        e1, e2, e3 = st.columns(3)
        u_partner = e1.text_input("Partner / lokalita", value=str(row_sel.get("miesto") or ""), key=f"u_p_{sel_id}")
        u_sluzba = e2.text_input("Služba / aktivita", value=str(row_sel.get("sluzby") or "Supervízia"), key=f"u_s_{sel_id}")
        u_datum = e3.text_input("Dátum akcie (RRRR-MM-DD)", value=str(row_sel.get("datum_akcie") or ""), key=f"u_d_{sel_id}")

        e4, e5, e6, e7 = st.columns(4)
        u_hod = e4.number_input("Hodiny", min_value=0.0, max_value=24.0, step=0.5, value=max(0.0, _cislo(row_sel.get("hodiny"), 6.0)), key=f"u_h_{sel_id}")
        u_suma = e5.number_input("Suma", min_value=0.0, step=10.0, value=max(0.0, _cislo(row_sel.get("celkova_suma"), 0.0)), key=f"u_sum_{sel_id}")
        u_km = e6.number_input("Km", min_value=0.0, step=5.0, value=max(0.0, _cislo(row_sel.get("km"), 0.0)), key=f"u_km_{sel_id}")
        u_zoznam = e7.selectbox(
            "Zaradiť do zoznamu",
            list(CIELOVE_ZOZNAMY),
            index=list(CIELOVE_ZOZNAMY).index(str(row_sel.get("zoznam_zaradenia"))) if str(row_sel.get("zoznam_zaradenia")) in CIELOVE_ZOZNAMY else 4,
            key=f"u_zoz_{sel_id}",
        )

        u_pozn = st.text_area("Poznámka", value=str(row_sel.get("poznamka") or ""), height=75, key=f"u_pozn_{sel_id}")
        u_ods = st.checkbox("Potvrdzujem kompletné spracovanie (ZELENÁ)", value=False, key=f"u_ods_{sel_id}")
        u_vyn = st.checkbox("Potvrdzujem výnimku / akútny režim", value=False, key=f"u_vyn_{sel_id}")

        u_ctx = celodenny_kontext_dopytu(u_datum, aktualne_miesto=u_partner, aktualne_hodiny=u_hod, ignoruj_id=sel_id)
        if u_ctx["upozornenia"]:
            st.warning(f"📅 **Celodenný kontext ({u_ctx['datum']}, spolu {u_ctx['den_hodiny']:g} h):** " + " | ".join(u_ctx["upozornenia"]))

        b_save, b_del = st.columns([3, 1])
        if b_save.button("💾 Uložiť zmeny a zaradiť", type="primary", use_container_width=True, key=f"btn_save_u_{sel_id}"):
            res_u = aktualizuj_a_zarad_dopyt(
                dopyt_id=sel_id,
                partner=u_partner,
                sluzby=u_sluzba,
                datum_akcie=u_datum,
                hodiny=u_hod,
                celkova_suma=u_suma,
                krajina=str(row_sel.get("krajina") or "SR"),
                mena=str(row_sel.get("mena") or "EUR"),
                km=u_km,
                stav=str(row_sel.get("stav") or "VYJEDNÁVANIE"),
                cielovy_zoznam=u_zoznam,
                poznamka=u_pozn,
                komplet_odsúhlasene=u_ods,
                vynimka_potvrdena=u_vyn,
            )
            if res_u.get("ok"):
                extra_gcal = f" ({res_u.get('gcal_info')})" if res_u.get("gcal_info") else ""
                st.success(f"Dopyt #{sel_id} aktualizovaný (zóna: **{res_u.get('zona')}**, zoznam: `{u_zoznam}`).{extra_gcal}")
                st.rerun()
            else:
                st.error("Nepodarilo sa uložiť zmeny dopytu.")

        if b_del.button("🗑️ Zmazať", use_container_width=True, key=f"btn_del_u_{sel_id}"):
            if zmaz_dopyt(sel_id):
                st.success(f"Dopyt #{sel_id} bol zmazaný.")
                st.rerun()
            else:
                st.warning("Nepodarilo sa zmazať dopyt.")
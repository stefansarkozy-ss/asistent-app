# ==============================================================================
# moduly/vstup_brana.py - ZJEDNOTENÁ AUTONÓMNA VSTUPNÁ BRÁNA (MÉDIÁ/DOPYTY & GCAL)
# ==============================================================================

from __future__ import annotations

import datetime as dt
import email
from email.header import decode_header
from email.utils import parsedate_to_datetime
import hashlib
import imaplib
import json
import math
import os
import re
import unicodedata
from typing import Any

import pandas as pd
import streamlit as st

from databaze import get_connection

try:
    from pravidla import (  # type: ignore
        _cislo as _pr_cislo,
        ako_datum as _pr_ako_datum,
        bez_diakritiky as _pr_bez_diakritiky,
        kategoria_sluzby as _pr_kategoria_sluzby,
        kod_krajiny as _pr_kod_krajiny,
        odhadni_km as _pr_odhadni_km,
    )
except Exception:
    _pr_cislo = None
    _pr_ako_datum = None
    _pr_bez_diakritiky = None
    _pr_kategoria_sluzby = None
    _pr_kod_krajiny = None
    _pr_odhadni_km = None

try:
    from validator import skontroluj_zaznam as _val_skontroluj_zaznam  # type: ignore
except Exception:
    _val_skontroluj_zaznam = None

try:
    from moduly.fakturacia_modul import (  # type: ignore
        spracuj_udalost_z_kalendara_pre_fakturaciu as _fa_spracuj_gcal,
    )
except Exception:
    try:
        from fakturacia_modul import (  # type: ignore
            spracuj_udalost_z_kalendara_pre_fakturaciu as _fa_spracuj_gcal,
        )
    except Exception:
        _fa_spracuj_gcal = None


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_DIR = os.path.join(BASE_DIR, "Archív")
STATE_FILE = os.path.join(ARCHIVE_DIR, "vstup_brana_stav.json")
SMS_FILE = os.path.join(ARCHIVE_DIR, "sms_vstup.json")

INTERVAL_HODIN = 2.0
IMAP_TIMEOUT_SEKUND = 20.0

# Len reálne krízové / akútne slová (bez bežných názvov inštitúcií CDR / DSS)
KRIZOVE_KLUCOVE_SLOVA: tuple[str, ...] = (
    "kriza",
    "krizova",
    "krizovy",
    "akutne",
    "akutna",
    "okamzite",
    "incident",
    "ohrozenie",
    "kolaps",
    "urgentne",
    "zlyhanie",
)

SLUZBY_KLUC: dict[str, tuple[str, ...]] = {
    "Supervízia": ("supervizia", "metasupervizia", "supervizor"),
    "Vzdelávanie / Kurz": ("vzdelavanie", "kurz", "skolenie", "seminar", "workshop"),
    "Krízová intervencia": ("kriza", "krizova", "krizovy", "akutne", "akutna", "intervencia", "incident", "ohrozenie"),
    "Konzultácia / Koučing": ("konzultacia", "koucing", "poradenstvo"),
}

LOKALITY_SR: tuple[tuple[str, str], ...] = (
    ("dss partizanske", "DSS Partizánske"),
    ("spojena skola partizanske", "Spojená škola Partizánske"),
    ("cdr partizanske", "CDR Partizánske"),
    ("kc jelka", "KC Jelka"),
    ("cdr piestany", "CDR Piešťany"),
    ("dss javorinska", "DSS Javorinská"),
    ("partizanske", "Partizánske"),
    ("jelka", "Jelka"),
    ("piestany", "Piešťany"),
    ("pezinok", "Pezinok"),
    ("trnava", "Trnava"),
    ("nitra", "Nitra"),
    ("bratislava", "Bratislava"),
    ("trencin", "Trenčín"),
    ("zilina", "Žilina"),
    ("sala", "Šaľa"),
    ("cifer", "Cífer"),
    ("pribeta", "Príbeta"),
)

LOKALITY_CZ: tuple[tuple[str, str], ...] = (
    ("praha - klient cr", "Praha - Klient ČR"),
    ("brno - klient cr", "Brno - Klient ČR"),
    ("ostrava - klient cr", "Ostrava - Klient ČR"),
    ("brno - domov socialnych sluzieb", "Brno - Domov sociálnych služieb"),
    ("bystrice nad pernstejnem", "Bystřice nad Pernštejnem"),
    ("zlobice", "Zlobice"),
    ("orlova", "Orlová"),
    ("praha", "Praha"),
    ("brno", "Brno"),
    ("ostrava", "Ostrava"),
)

_DATUM_RE = re.compile(r"\b(20\d{2}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}\.\d{1,2}\.20\d{2})\b")
_CAS_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_HOD_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:h|hod|hodin|hodiny|hodina)\b")
_KM_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*km\b")


def _zaznamenaj_chybu(sprava: str) -> None:
    try:
        st.session_state["vstup_brana_posledna_chyba"] = str(sprava)
    except Exception:
        pass


def _nacitaj_poslednu_chybu() -> str:
    try:
        return str(st.session_state.get("vstup_brana_posledna_chyba") or "")
    except Exception:
        return ""


def _bez_diakritiky(hodnota: str | None) -> str:
    if callable(_pr_bez_diakritiky):
        try:
            return str(_pr_bez_diakritiky(hodnota))
        except Exception:
            pass
    txt = str(hodnota or "").strip()
    if not txt:
        return ""
    decomposed = unicodedata.normalize("NFKD", txt)
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return without_marks.lower()


def _bezpecny_int(hodnota: Any, predvolene: int) -> int:
    if hodnota is None or isinstance(hodnota, bool):
        return predvolene
    if isinstance(hodnota, (int, float)):
        if isinstance(hodnota, float) and (math.isnan(hodnota) or math.isinf(hodnota)):
            return predvolene
        return int(hodnota)
    txt = str(hodnota).strip()
    if not txt:
        return predvolene
    try:
        return int(float(txt.replace(",", ".")))
    except ValueError:
        return predvolene


def _bezpecny_float(hodnota: Any, predvolene: float) -> float:
    if callable(_pr_cislo):
        try:
            return float(_pr_cislo(hodnota, predvolene))
        except Exception:
            pass
    if hodnota is None or isinstance(hodnota, bool):
        return predvolene
    if isinstance(hodnota, (int, float)):
        val = float(hodnota)
        return predvolene if (math.isnan(val) or math.isinf(val)) else val
    txt = str(hodnota).strip().replace(",", ".")
    if not txt:
        return predvolene
    try:
        val = float(txt)
        return predvolene if (math.isnan(val) or math.isinf(val)) else val
    except ValueError:
        return predvolene


def _parsuj_iso_bez_tz(hodnota: str | None) -> dt.datetime | None:
    if not hodnota:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(hodnota).strip())
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone().replace(tzinfo=None)
        return parsed
    except ValueError:
        return None


def _get_table_columns(cur: Any, table: str) -> set[str]:
    try:
        return {r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception as exc:
        _zaznamenaj_chybu(f"Chyba pri čítaní stĺpcov tabuľky '{table}': {exc}")
        return set()


def _ensure_dopyty_table(cur: Any) -> set[str]:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS dopyty (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            datum_vytvorenia TEXT,
            odosielatel TEXT,
            predmet TEXT,
            text TEXT,
            stav TEXT DEFAULT 'ROZPRACOVANÉ',
            zona TEXT DEFAULT 'ŽLTÁ',
            org TEXT,
            miesto TEXT,
            celkova_suma REAL DEFAULT 0.0,
            hodiny REAL DEFAULT 0.0,
            mena TEXT DEFAULT 'EUR',
            krajina TEXT DEFAULT 'SR',
            datum_akcie TEXT,
            sluzby TEXT,
            km REAL DEFAULT 0.0,
            ext_id TEXT,
            zdroj_kanal TEXT DEFAULT 'manual',
            poznamka TEXT DEFAULT ''
        )
        """
    )
    stlpce = _get_table_columns(cur, "dopyty")
    for col, col_def in (
        ("zona", "TEXT DEFAULT 'ŽLTÁ'"),
        ("org", "TEXT"),
        ("miesto", "TEXT"),
        ("celkova_suma", "REAL DEFAULT 0.0"),
        ("hodiny", "REAL DEFAULT 0.0"),
        ("mena", "TEXT DEFAULT 'EUR'"),
        ("krajina", "TEXT DEFAULT 'SR'"),
        ("datum_akcie", "TEXT"),
        ("sluzby", "TEXT"),
        ("km", "REAL DEFAULT 0.0"),
        ("ext_id", "TEXT"),
        ("zdroj_kanal", "TEXT DEFAULT 'manual'"),
        ("poznamka", "TEXT DEFAULT ''"),
    ):
        if col not in stlpce:
            cur.execute(f"ALTER TABLE dopyty ADD COLUMN {col} {col_def}")
            stlpce.add(col)
    return stlpce


def _nacitaj_stav() -> dict[str, Any]:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    spracovane = data.get("spracovane_id")
                    if not isinstance(spracovane, list):
                        spracovane = []
                    hashe = data.get("obsahove_hashe")
                    if not isinstance(hashe, dict):
                        hashe = {}
                    return {
                        "spracovane_id": [str(x) for x in spracovane if str(x).strip()],
                        "obsahove_hashe": {str(k): str(v) for k, v in hashe.items() if str(k).strip()},
                        "posledna_kontrola": data.get("posledna_kontrola"),
                    }
        except Exception as exc:
            _zaznamenaj_chybu(f"Chyba pri čítaní stavu vstupnej brány: {exc}")
    return {"spracovane_id": [], "obsahove_hashe": {}, "posledna_kontrola": None}


def _uloz_stav(stav: dict[str, Any]) -> None:
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    tmp_path = f"{STATE_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(stav, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, STATE_FILE)


def _oznac_id_ako_spracovane(msg_id: str, obsah_hash: str = "") -> None:
    ident = str(msg_id or "").strip()
    if not ident:
        return
    stav = _nacitaj_stav()
    poradie: list[str] = [x for x in stav.get("spracovane_id", []) if x != ident]
    poradie.append(ident)
    hashe: dict[str, str] = dict(stav.get("obsahove_hashe") or {})
    if obsah_hash:
        hashe[ident] = obsah_hash
    stav["spracovane_id"] = poradie[-3000:]
    stav["obsahove_hashe"] = {k: hashe[k] for k in stav["spracovane_id"] if k in hashe}
    stav["posledna_kontrola"] = dt.datetime.now().isoformat(timespec="seconds")
    _uloz_stav(stav)


def _obsahovy_hash(polozka: dict[str, Any]) -> str:
    klucove = {
        "datum_akcie": str(polozka.get("datum_akcie") or polozka.get("datum_zisteny") or ""),
        "predmet": str(polozka.get("predmet") or ""),
        "text": str(polozka.get("text") or ""),
        "hodiny": _bezpecny_float(polozka.get("hodiny"), 0.0),
        "partner": str(polozka.get("partner") or ""),
        "miesto": str(polozka.get("miesto") or ""),
    }
    return hashlib.sha256(
        json.dumps(klucove, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]


def _nacitaj_zname_gcal_udalosti() -> set[str]:
    zname: set[str] = set()
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            stlpce = _get_table_columns(cur, "gcal_vazby")
            if "gcal_event_id" in stlpce:
                rows = cur.execute(
                    "SELECT gcal_event_id FROM gcal_vazby WHERE gcal_event_id IS NOT NULL AND TRIM(gcal_event_id) != ''"
                ).fetchall()
                zname = {str(r[0]).strip() for r in rows if r and str(r[0]).strip()}
    except Exception as exc:
        _zaznamenaj_chybu(f"Chyba pri načítaní gcal_vazby: {exc}")
    return zname


def _nacitaj_partnerov_z_db() -> list[str]:
    nazvy: list[str] = []
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            stlpce = _get_table_columns(cur, "partneri")
            if "nazov" in stlpce:
                rows = cur.execute("SELECT nazov FROM partneri").fetchall()
                for (nazov,) in rows:
                    n_str = str(nazov or "").strip()
                    if len(_bez_diakritiky(n_str)) >= 3:
                        nazvy.append(n_str)
    except Exception as exc:
        _zaznamenaj_chybu(f"Chyba pri čítaní partnerov: {exc}")
    return nazvy


def _nacitaj_alias_mapu() -> list[dict[str, Any]]:
    """Načíta naučené väzby partnerov, služieb, priemerných hodín a krajiny z ai_alias_map."""
    zaznamy: list[dict[str, Any]] = []
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            stlpce = _get_table_columns(cur, "ai_alias_map")
            if {"partner_nazov", "typ_sluzby", "avg_hodiny", "krajina"}.issubset(stlpce):
                rows = cur.execute(
                    "SELECT klucove_slovo, partner_nazov, typ_sluzby, avg_hodiny, krajina FROM ai_alias_map"
                ).fetchall()
                for r in rows:
                    zaznamy.append(
                        {
                            "kluc": _bez_diakritiky(str(r[0] or "")),
                            "partner": str(r[1] or "").strip(),
                            "sluzba": str(r[2] or "").strip(),
                            "hodiny": _bezpecny_float(r[3], 4.0),
                            "krajina": str(r[4] or "SR").strip(),
                        }
                    )
    except Exception:
        pass
    return zaznamy


def ma_uplynuty_interval(interval_hodin: float = INTERVAL_HODIN) -> bool:
    """Vráti True, ak od poslednej kontroly e-mailov/SMS ubehli aspoň zadané hodiny (predvolene 2h)."""
    stav = _nacitaj_stav()
    dt_posledna = _parsuj_iso_bez_tz(stav.get("posledna_kontrola"))
    if not dt_posledna:
        return True
    interval = max(0.0, _bezpecny_float(interval_hodin, INTERVAL_HODIN))
    uplynulo_sekund = (dt.datetime.now() - dt_posledna).total_seconds()
    return uplynulo_sekund >= (interval * 3600.0)


def zostava_do_dalsiej_kontroly(interval_hodin: float = INTERVAL_HODIN) -> str:
    """Vráti textový prehľad, kedy prebehne ďalšia kontrola."""
    stav = _nacitaj_stav()
    dt_posledna = _parsuj_iso_bez_tz(stav.get("posledna_kontrola"))
    if not dt_posledna:
        return "Ešte neprebehla prvá kontrola."
    interval = max(0.0, _bezpecny_float(interval_hodin, INTERVAL_HODIN))
    zostava_sek = max(0, int((interval * 3600.0) - (dt.datetime.now() - dt_posledna).total_seconds()))
    hod = zostava_sek // 3600
    minuty = (zostava_sek % 3600) // 60
    return f"Ďalšia kontrola za ~{hod}h {minuty}min (posledná: {dt_posledna.strftime('%H:%M:%S')})"


def _dekoduj_hlavicku(hodnota: str | None) -> str:
    if not hodnota:
        return ""
    casti = decode_header(hodnota)
    vysledok: list[str] = []
    for text, kodovanie in casti:
        if isinstance(text, bytes):
            vysledok.append(text.decode(kodovanie or "utf-8", errors="replace"))
        else:
            vysledok.append(str(text))
    return "".join(vysledok).strip()


def _vytiahni_text_z_emailu(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            typ = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if typ == "text/plain" and "attachment" not in disp.lower():
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace").strip()
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    html_txt = payload.decode(charset, errors="replace")
                    cisty = re.sub(r"<style.*?>.*?</style>|<script.*?>.*?</script>", " ", html_txt, flags=re.S | re.I)
                    cisty = re.sub(r"<[^>]+>", " ", cisty)
                    return re.sub(r"\s+", " ", cisty).strip()
        return ""
    payload = msg.get_payload(decode=True)
    if payload:
        charset = msg.get_content_charset() or "utf-8"
        return payload.decode(charset, errors="replace").strip()
    return str(msg.get_payload() or "").strip()


def _vyhodnot_zvuk(text: str, predmet: str = "", je_vynimka: bool = False) -> bool:
    if je_vynimka:
        return True
    spojeny_norm = _bez_diakritiky(f"{predmet} {text}")
    return any(slovo in spojeny_norm for slovo in KRIZOVE_KLUCOVE_SLOVA)


def pridaj_realnu_sms(
    odosielatel: str,
    text: str,
    id_sms: str | None = None,
    cas_prijatia: str | None = None,
    precitane: bool = False,
) -> dict[str, Any]:
    """Zapíše reálnu prijatú SMS do Archív/sms_vstup.json s unikátnym ID a časom."""
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    sms_zoznam: list[dict[str, Any]] = []
    if os.path.exists(SMS_FILE):
        try:
            with open(SMS_FILE, "r", encoding="utf-8") as f:
                nacitane = json.load(f)
                if isinstance(nacitane, list):
                    sms_zoznam = nacitane
        except Exception as exc:
            _zaznamenaj_chybu(f"Chyba pri čítaní SMS súboru: {exc}")
            sms_zoznam = []

    cas = cas_prijatia or dt.datetime.now().isoformat(timespec="seconds")
    identifikator = (str(id_sms).strip() if id_sms else "") or f"sms_{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    zaznam: dict[str, Any] = {
        "id": identifikator,
        "kanal": "sms",
        "odosielatel": str(odosielatel or "").strip(),
        "cas_prijatia": cas,
        "precitane": bool(precitane),
        "text": str(text or "").strip(),
    }
    sms_zoznam.append(zaznam)
    tmp_path = f"{SMS_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(sms_zoznam, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, SMS_FILE)
    return zaznam


def nacitaj_realne_sms() -> list[dict[str, Any]]:
    if not os.path.exists(SMS_FILE):
        return []
    try:
        with open(SMS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as exc:
        _zaznamenaj_chybu(f"Chyba pri načítaní SMS: {exc}")
        return []


IMAP_SEARCH_ALL_POVOLENY = False


def nacitaj_realne_emaily(
    imap_server: str,
    email_adresa: str,
    heslo_alebo_app_heslo: str,
    imap_port: int = 993,
    priecinok: str = "INBOX",
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Načíta reálne e-maily cez IMAP bez označovania ako prečítané v schránke."""
    if IMAP_SEARCH_ALL_POVOLENY is not True:
        return []
    server = str(imap_server or "").strip()
    adresa = str(email_adresa or "").strip()
    heslo = str(heslo_alebo_app_heslo or "")
    if not (server and adresa and heslo):
        return []

    port = _bezpecny_int(imap_port, 993)
    pocet_limit = max(1, _bezpecny_int(limit, 25))
    folder = str(priecinok or "INBOX").strip() or "INBOX"

    spravy: list[dict[str, Any]] = []
    mail = imaplib.IMAP4_SSL(server, port, timeout=IMAP_TIMEOUT_SEKUND)
    try:
        mail.login(adresa, heslo)
        status, _ = mail.select(folder, readonly=True)
        if status != "OK":
            _zaznamenaj_chybu(f"IMAP priečinok '{folder}' nie je dostupný.")
            return []

        typ, cisla = mail.search(None, "ALL")
        if typ != "OK" or not cisla or not cisla[0]:
            return []

        ids_list = cisla[0].split()[-pocet_limit:]
        for num in reversed(ids_list):
            f_typ, f_data = mail.fetch(num, "(FLAGS BODY.PEEK[])")
            if f_typ != "OK" or not f_data:
                continue

            flags_raw = ""
            raw_email = b""
            for item in f_data:
                if isinstance(item, tuple):
                    flags_raw = item[0].decode("utf-8", errors="ignore")
                    raw_email = item[1]

            if not raw_email:
                continue

            precitane = r"\Seen" in flags_raw
            msg = email.message_from_bytes(raw_email)

            msg_id = (
                _dekoduj_hlavicku(msg.get("Message-ID"))
                or f"imap_{folder}_{num.decode('utf-8', errors='ignore')}"
            )
            odosielatel = _dekoduj_hlavicku(msg.get("From")) or "Neznámy odosielateľ"
            predmet = _dekoduj_hlavicku(msg.get("Subject")) or "(Bez predmetu)"

            datum_hlavicka = msg.get("Date")
            try:
                cas_dt = parsedate_to_datetime(datum_hlavicka)
                if cas_dt.tzinfo is not None:
                    cas_dt = cas_dt.astimezone().replace(tzinfo=None)
                cas_iso = cas_dt.isoformat(timespec="seconds")
            except Exception:
                cas_iso = dt.datetime.now().isoformat(timespec="seconds")

            telo = _vytiahni_text_z_emailu(msg)
            obsah = f"{predmet}\n{telo}".strip()

            spravy.append(
                {
                    "id": msg_id,
                    "kanal": "email",
                    "odosielatel": odosielatel,
                    "predmet": predmet,
                    "cas_prijatia": cas_iso,
                    "precitane": precitane,
                    "text": obsah,
                }
            )
    except Exception as exc:
        _zaznamenaj_chybu(f"Chyba pri čítaní e-mailov z IMAP: {exc}")
    finally:
        try:
            mail.logout()
        except Exception:
            pass

    return spravy


# ==========================================
# 5-KROKOVÝ MOTOR NAD DVOMA SAMOSTATNÝMI VSTUPMI
# (1. Analýza -> 2. Indukcia -> 3. Dedukcia -> 4. Overenie -> 5. Aplikácia)
# ==========================================


def _normalizuj_datum(hodnota: str) -> str:
    txt = str(hodnota or "").strip()
    if not txt:
        return ""
    if callable(_pr_ako_datum):
        try:
            d_obj = _pr_ako_datum(txt)
            if isinstance(d_obj, dt.date):
                return d_obj.strftime("%Y-%m-%d")
        except Exception:
            pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return dt.datetime.strptime(txt[:10], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return txt


def _krok_1_analyza(surovy_vstup: dict[str, Any], vetva: str) -> dict[str, Any]:
    """Krok 1: Analýza štruktúry, textu, času, dátumu, hodín, km a lokality vstupu."""
    text = str(surovy_vstup.get("text") or surovy_vstup.get("summary") or "").strip()
    predmet = str(surovy_vstup.get("predmet") or surovy_vstup.get("summary") or "").strip()
    odosielatel = str(surovy_vstup.get("odosielatel") or surovy_vstup.get("organizer") or "").strip()
    lokalita_raw = str(surovy_vstup.get("location") or surovy_vstup.get("miesto") or "").strip()
    cas_prijatia = str(
        surovy_vstup.get("cas_prijatia")
        or surovy_vstup.get("start")
        or dt.datetime.now().isoformat(timespec="seconds")
    )

    datum_zisteny = _normalizuj_datum(str(surovy_vstup.get("datum_akcie") or ""))
    if not datum_zisteny:
        datum_match = _DATUM_RE.search(f"{predmet} {text} {cas_prijatia}")
        datum_zisteny = _normalizuj_datum(datum_match.group(1)) if datum_match else ""

    cas_match = _CAS_RE.search(f"{predmet} {text} {cas_prijatia}")
    cas_zisteny = f"{int(cas_match.group(1)):02d}:{cas_match.group(2)}" if cas_match else ""

    spojeny_norm = _bez_diakritiky(f"{predmet} {text}")
    hod_match = _HOD_RE.search(spojeny_norm)
    hodiny_zistene = _bezpecny_float(hod_match.group(1), 0.0) if hod_match else 0.0
    if hodiny_zistene <= 0.0 and surovy_vstup.get("hodiny") is not None:
        hodiny_zistene = max(0.0, _bezpecny_float(surovy_vstup.get("hodiny"), 0.0))

    km_match = _KM_RE.search(spojeny_norm)
    km_zistene = _bezpecny_float(km_match.group(1), 0.0) if km_match else 0.0
    if km_zistene <= 0.0 and surovy_vstup.get("km") is not None:
        km_zistene = max(0.0, _bezpecny_float(surovy_vstup.get("km"), 0.0))

    return {
        "vetva": vetva,
        "id": str(surovy_vstup.get("id") or surovy_vstup.get("event_id") or "").strip(),
        "kanal": str(surovy_vstup.get("kanal") or ("gcal" if vetva == "gcal" else "media")).strip(),
        "odosielatel": odosielatel,
        "predmet": predmet,
        "text": text,
        "lokalita_raw": lokalita_raw,
        "cas_prijatia": cas_prijatia,
        "datum_zisteny": datum_zisteny,
        "cas_zisteny": cas_zisteny,
        "hodiny_zistene": hodiny_zistene,
        "km_zistene": km_zistene,
    }


def _krok_2_indukcia(
    analyza: dict[str, Any],
    znami_partneri: list[str] | None = None,
    alias_mapa: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Krok 2: Indukcia partnera, krajiny (SR/ČR), meny (EUR/CZK), služby a pamäťových väzieb."""
    spojeny_norm = _bez_diakritiky(
        f"{analyza['odosielatel']} {analyza['predmet']} {analyza['text']} {analyza['lokalita_raw']}"
    )

    krajina = "SR"
    mena = "EUR"
    partner = ""
    sluzba_z_pamate = ""
    hodiny_z_pamate = 0.0

    aliasy = alias_mapa if alias_mapa is not None else _nacitaj_alias_mapu()
    for al in aliasy:
        p_al = str(al.get("partner") or "").strip()
        k_al = str(al.get("kluc") or "").strip()
        p_al_norm = _bez_diakritiky(p_al)
        if (len(p_al_norm) >= 3 and p_al_norm in spojeny_norm) or (len(k_al) >= 3 and k_al in spojeny_norm):
            partner = p_al
            sluzba_z_pamate = str(al.get("sluzba") or "")
            hodiny_z_pamate = _bezpecny_float(al.get("hodiny"), 0.0)
            if str(al.get("krajina") or "").upper() in {"ČR", "CZ"}:
                krajina = "ČR"
                mena = "CZK"
            break

    if not partner:
        for kluc, nazov in LOKALITY_CZ:
            if kluc in spojeny_norm:
                krajina = "ČR"
                mena = "CZK"
                partner = nazov
                break

    if not partner:
        for kluc, nazov in LOKALITY_SR:
            if kluc in spojeny_norm:
                krajina = "SR"
                mena = "EUR"
                partner = nazov
                break

    if callable(_pr_kod_krajiny):
        try:
            k_det = _pr_kod_krajiny(f"{partner} {analyza['lokalita_raw']} {spojeny_norm}")
            if k_det == "ČR":
                krajina = "ČR"
                mena = "CZK"
        except Exception:
            pass
    elif any(tok in spojeny_norm for tok in ("kc", "czk", "cr", "ceska republika", "czech")):
        krajina = "ČR"
        mena = "CZK"
    elif any(tok in spojeny_norm for tok in ("eur", "€", "slovensko", "sr")):
        krajina = "SR"
        mena = "EUR"

    if not partner:
        partner_zoznam = znami_partneri if znami_partneri is not None else _nacitaj_partnerov_z_db()
        for n_str in partner_zoznam:
            n_norm = _bez_diakritiky(n_str)
            if len(n_norm) >= 3 and n_norm in spojeny_norm:
                partner = n_str
                break

    if not partner and analyza["lokalita_raw"]:
        partner = analyza["lokalita_raw"]

    zvolena_sluzba = sluzba_z_pamate or "Konzultácia / Koučing"
    for sluzba_nazov, slova in SLUZBY_KLUC.items():
        if any(s in spojeny_norm for s in slova):
            zvolena_sluzba = sluzba_nazov
            break

    hodiny = (
        analyza["hodiny_zistene"]
        if analyza["hodiny_zistene"] > 0
        else (hodiny_z_pamate if hodiny_z_pamate > 0 else 4.0)
    )

    miesto_final = analyza["lokalita_raw"] or partner
    km_final = _bezpecny_float(analyza.get("km_zistene"), 0.0)
    if km_final <= 0.0 and callable(_pr_odhadni_km) and miesto_final:
        try:
            km_final = max(0.0, float(_pr_odhadni_km(miesto_final)))
        except Exception:
            km_final = 0.0

    return {
        **analyza,
        "partner": partner,
        "miesto": miesto_final,
        "krajina": krajina,
        "mena": mena,
        "sluzba": zvolena_sluzba,
        "hodiny": hodiny,
        "km": km_final,
    }


def _krok_3_dedukcia(indukcia: dict[str, Any]) -> dict[str, Any]:
    """Krok 3: Dedukcia cieľového spracovania a návrhu zóny semafora."""
    vetva = indukcia["vetva"]
    spojeny_norm = _bez_diakritiky(f"{indukcia['predmet']} {indukcia['text']}")
    je_kriza = any(slovo in spojeny_norm for slovo in KRIZOVE_KLUCOVE_SLOVA)

    chybajuce: list[str] = []
    if not str(indukcia.get("partner") or "").strip():
        chybajuce.append("partner / organizácia / lokalita")
    if not str(indukcia.get("datum_zisteny") or "").strip():
        chybajuce.append("dátum akcie")
    if not str(indukcia.get("text") or "").strip() and not str(indukcia.get("predmet") or "").strip():
        chybajuce.append("obsah / popis")

    if vetva == "gcal":
        if any(w in spojeny_norm for w in ("faktur", "predfaktur", "kalkul")):
            cielovy_objekt = "KALKULACIA_PREDFAKTURA"
        else:
            cielovy_objekt = "DOPYT_A_KALKULACIA"
    else:
        cielovy_objekt = "NOVY_DOPYT"

    if je_kriza:
        zona = "ČERVENÁ"
    elif chybajuce:
        zona = "ORANŽOVÁ"
    else:
        zona = "ŽLTÁ"

    if callable(_val_skontroluj_zaznam) and not je_kriza and not chybajuce:
        try:
            audit = _val_skontroluj_zaznam(
                {
                    "partner": indukcia.get("partner"),
                    "miesto": indukcia.get("miesto"),
                    "sluzby": indukcia.get("sluzba"),
                    "datum_akcie": indukcia.get("datum_zisteny"),
                    "hodiny": indukcia.get("hodiny"),
                    "km": indukcia.get("km"),
                    "krajina": indukcia.get("krajina"),
                    "mena": indukcia.get("mena"),
                }
            )
            if isinstance(audit, dict) and str(audit.get("zona") or "").upper() in {"ČERVENÁ", "CERVENA"}:
                zona = "ČERVENÁ"
        except Exception:
            pass

    return {
        **indukcia,
        "je_kriza": je_kriza,
        "chybajuce_udaje": chybajuce,
        "cielovy_objekt": cielovy_objekt,
        "zona": zona,
    }


def _krok_4_overenie(
    dedukcia: dict[str, Any],
    zname_id: set[str],
    obsahove_hashe: dict[str, str] | None = None,
    zname_gcal_udalosti: set[str] | None = None,
) -> dict[str, Any]:
    """Krok 4: Overenie duplicít, zmeny obsahu, slučiek zo systémových kalendárových udalostí a pravidiel."""
    ev_id = str(dedukcia.get("id") or "").strip()
    aktualny_hash = _obsahovy_hash(dedukcia)
    hashe = obsahove_hashe or {}
    predosly_hash = hashe.get(ev_id, "")
    obsah_zmeneny = bool(ev_id and ev_id in zname_id and predosly_hash and predosly_hash != aktualny_hash)

    je_duplicita = bool(ev_id and ev_id in zname_id and not obsah_zmeneny)
    je_systemova_gcal_udalost = False

    if dedukcia.get("vetva") == "gcal" and ev_id:
        gcal_zn = zname_gcal_udalosti if zname_gcal_udalosti is not None else _nacitaj_zname_gcal_udalosti()
        if ev_id in gcal_zn:
            je_systemova_gcal_udalost = True

    moze_pokracovat = (not je_duplicita) and (not je_systemova_gcal_udalost)
    dovod_blokovania = ""
    if je_duplicita:
        dovod_blokovania = "DUPLICITA_ID"
    elif je_systemova_gcal_udalost:
        dovod_blokovania = "SYSTEMOVA_GCAL_UDALOST_BEZ_SLUCKY"

    return {
        **dedukcia,
        "obsah_hash": aktualny_hash,
        "obsah_zmeneny": obsah_zmeneny,
        "je_duplicita": je_duplicita,
        "je_systemova_gcal_udalost": je_systemova_gcal_udalost,
        "moze_pokracovat": moze_pokracovat,
        "dovod_blokovania": dovod_blokovania,
    }


def _krok_5_aplikacia(overenie: dict[str, Any]) -> dict[str, Any]:
    """Krok 5: Aplikácia výsledku do štruktúrovaného výstupu pre nadväzujúce moduly."""
    if not overenie.get("moze_pokracovat"):
        stav_spracovania = "PRESKOCENE"
    elif overenie.get("obsah_zmeneny"):
        stav_spracovania = "AKTUALIZOVANE"
    else:
        stav_spracovania = "NOVE"

    return {
        "id": overenie.get("id"),
        "vetva": overenie.get("vetva"),
        "kanal": overenie.get("kanal"),
        "odosielatel": overenie.get("odosielatel") or "Neznámy",
        "predmet": overenie.get("predmet") or "",
        "partner": overenie.get("partner") or "",
        "miesto": overenie.get("miesto") or "",
        "krajina": overenie.get("krajina") or "SR",
        "mena": overenie.get("mena") or "EUR",
        "sluzba": overenie.get("sluzba") or "Konzultácia / Koučing",
        "hodiny": overenie.get("hodiny") or 4.0,
        "km": overenie.get("km") or 0.0,
        "datum_zisteny": overenie.get("datum_zisteny") or "",
        "cas_zisteny": overenie.get("cas_zisteny") or "",
        "cas_prijatia": overenie.get("cas_prijatia") or dt.datetime.now().isoformat(timespec="seconds"),
        "precitane": bool(overenie.get("precitane", False)),
        "text": overenie.get("text") or "",
        "zona": overenie.get("zona") or "ŽLTÁ",
        "chybajuce_udaje": overenie.get("chybajuce_udaje") or [],
        "cielovy_objekt": overenie.get("cielovy_objekt") or "NOVY_DOPYT",
        "zvuk": _vyhodnot_zvuk(
            str(overenie.get("text") or ""),
            predmet=str(overenie.get("predmet") or ""),
            je_vynimka=bool(overenie.get("je_kriza", False)),
        ),
        "obsah_hash": overenie.get("obsah_hash") or "",
        "obsah_zmeneny": bool(overenie.get("obsah_zmeneny", False)),
        "moze_pokracovat": bool(overenie.get("moze_pokracovat", False)),
        "dovod_blokovania": overenie.get("dovod_blokovania") or "",
        "stav_spracovania": stav_spracovania,
    }


def spracuj_vstup_cez_5_krokov(
    surovy_vstup: dict[str, Any],
    vetva: str = "media",
    zname_id: set[str] | None = None,
    obsahove_hashe: dict[str, str] | None = None,
    znami_partneri: list[str] | None = None,
    zname_gcal_udalosti: set[str] | None = None,
    alias_mapa: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Spustí jednotný 5-krokový motor (analýza -> indukcia -> dedukcia -> overenie -> aplikácia)."""
    stav = _nacitaj_stav()
    zn = zname_id if zname_id is not None else set(stav.get("spracovane_id", []))
    hashe = obsahove_hashe if obsahove_hashe is not None else dict(stav.get("obsahove_hashe") or {})
    k1 = _krok_1_analyza(surovy_vstup, vetva=vetva)
    k2 = _krok_2_indukcia(k1, znami_partneri=znami_partneri, alias_mapa=alias_mapa)
    k3 = _krok_3_dedukcia(k2)
    k4 = _krok_4_overenie(
        k3,
        zname_id=zn,
        obsahove_hashe=hashe,
        zname_gcal_udalosti=zname_gcal_udalosti,
    )
    return _krok_5_aplikacia(k4)


def _odovzdaj_gcal_do_fakturacie_ak_treba(polozka: dict[str, Any]) -> None:
    """Pri udalostiach z GCal určených na podklad/predfaktúru prepojí záznam do fakturacia_modul.py."""
    if not callable(_fa_spracuj_gcal):
        return
    if str(polozka.get("cielovy_objekt") or "") == "KALKULACIA_PREDFAKTURA":
        try:
            _fa_spracuj_gcal(polozka)
        except Exception as exc:
            _zaznamenaj_chybu(f"Chyba pri prepojení udalosti GCal do fakturácie: {exc}")


def spracuj_vstup(
    surovy_vstup: dict[str, Any],
    vetva: str | None = None,
    zname_id: set[str] | None = None,
    obsahove_hashe: dict[str, str] | None = None,
    znami_partneri: list[str] | None = None,
    zname_gcal_udalosti: set[str] | None = None,
) -> dict[str, Any]:
    """
    Jednotný vstupný bod pre externé moduly (napr. gcal_sync_modul.py):
    Preženie vstup cez 5-krokový motor a pri vetve 'gcal' uloží alebo aktualizuje záznam v dopyty.
    """
    if not isinstance(surovy_vstup, dict):
        return {"moze_pokracovat": False, "stav_spracovania": "CHYBA_VSTUPU"}

    zvolena_vetva = str(
        vetva
        or (
            "gcal"
            if str(surovy_vstup.get("zdroj_kanal") or surovy_vstup.get("kanal") or "").lower() == "gcal"
            else "media"
        )
    ).strip()

    stav = _nacitaj_stav()
    poradie_id: list[str] = list(stav.get("spracovane_id", []))
    zn = zname_id if zname_id is not None else set(poradie_id)
    hashe = obsahove_hashe if obsahove_hashe is not None else dict(stav.get("obsahove_hashe") or {})

    raw_id = str(surovy_vstup.get("id") or surovy_vstup.get("event_id") or "").strip()
    if not raw_id and zvolena_vetva == "gcal":
        digest = hashlib.sha256(
            json.dumps(surovy_vstup, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        raw_id = f"gcal_{digest}"

    polozka = {
        **surovy_vstup,
        "id": raw_id,
        "kanal": "gcal" if zvolena_vetva == "gcal" else str(surovy_vstup.get("kanal") or "media"),
    }
    spracovane = spracuj_vstup_cez_5_krokov(
        polozka,
        vetva=zvolena_vetva,
        zname_id=zn,
        obsahove_hashe=hashe,
        znami_partneri=znami_partneri,
        zname_gcal_udalosti=zname_gcal_udalosti,
    )

    datum_akcie_norm = str(
        surovy_vstup.get("datum_akcie")
        or spracovane.get("datum_zisteny")
        or dt.date.today().strftime("%Y-%m-%d")
    )[:10]
    spracovane["datum_akcie"] = datum_akcie_norm

    if zvolena_vetva == "gcal" and spracovane.get("moze_pokracovat"):
        dopyt_id = _uloz_gcal_spatnu_vazbu_do_dopytov(spracovane)
        if dopyt_id > 0:
            spracovane["dopyt_id"] = dopyt_id
        _odovzdaj_gcal_do_fakturacie_ak_treba(spracovane)
        if raw_id:
            zn.add(raw_id)
            if raw_id not in poradie_id:
                poradie_id.append(raw_id)
            hashe[raw_id] = str(spracovane.get("obsah_hash") or _obsahovy_hash(spracovane))
            stav["spracovane_id"] = poradie_id[-3000:]
            stav["obsahove_hashe"] = {k: hashe[k] for k in stav["spracovane_id"] if k in hashe}
            stav["posledna_kontrola"] = dt.datetime.now().isoformat(timespec="seconds")
            _uloz_stav(stav)

    return spracovane


# ==========================================
# SAMOSTATNÁ AUTONÓMNA VETVA 2: GOOGLE KALENDÁR (SPÄTNÁ VÄZBA)
# ==========================================


def _uloz_gcal_spatnu_vazbu_do_dopytov(polozka: dict[str, Any]) -> int:
    """Zapíše alebo aktualizuje spätnú väzbu z Google Kalendára v tabuľke dopyty pre ďalší tok."""
    ev_id = str(polozka.get("id") or polozka.get("event_id") or "").strip()
    if not ev_id:
        return 0
    teraz = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    datum_akcie = str(
        polozka.get("datum_akcie") or polozka.get("datum_zisteny") or dt.date.today().strftime("%Y-%m-%d")
    )[:10]
    predmet = str(polozka.get("predmet") or "Udalosť z Google Kalendára").strip()
    partner = str(polozka.get("partner") or "").strip()
    miesto = str(polozka.get("miesto") or "").strip()
    krajina = str(polozka.get("krajina") or "SR").strip()
    mena = str(polozka.get("mena") or ("CZK" if krajina == "ČR" else "EUR")).strip()
    sluzba = str(polozka.get("sluzba") or "Konzultácia / Koučing").strip()
    hodiny = _bezpecny_float(polozka.get("hodiny"), 4.0)
    km = _bezpecny_float(polozka.get("km"), 0.0)
    zona = str(polozka.get("zona") or "ŽLTÁ").strip()
    text_obsah = str(polozka.get("text") or predmet).strip()
    odosielatel = str(polozka.get("odosielatel") or "Google Kalendár").strip()

    try:
        with get_connection() as conn:
            cur = conn.cursor()
            _ensure_dopyty_table(cur)

            existing = cur.execute(
                "SELECT id FROM dopyty WHERE ext_id = ? AND zdroj_kanal = 'gcal' LIMIT 1",
                (ev_id,),
            ).fetchone()
            if existing:
                rec_id = int(existing[0])
                cur.execute(
                    """
                    UPDATE dopyty
                    SET odosielatel = ?, predmet = ?, text = ?, zona = ?, org = ?, miesto = ?,
                        hodiny = ?, km = ?, mena = ?, krajina = ?, datum_akcie = ?, sluzby = ?
                    WHERE id = ?
                    """,
                    (
                        odosielatel,
                        predmet,
                        text_obsah,
                        zona,
                        partner,
                        miesto,
                        hodiny,
                        km,
                        mena,
                        krajina,
                        datum_akcie,
                        sluzba,
                        rec_id,
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO dopyty (
                        datum_vytvorenia, odosielatel, predmet, text, stav, zona,
                        org, miesto, celkova_suma, hodiny, mena, krajina,
                        datum_akcie, sluzby, km, ext_id, zdroj_kanal, poznamka
                    )
                    VALUES (?, ?, ?, ?, 'SPÄTNÁ VÄZBA Z GCAL', ?, ?, ?, 0.0, ?, ?, ?, ?, ?, ?, ?, 'gcal', ?)
                    """,
                    (
                        teraz,
                        odosielatel,
                        predmet,
                        text_obsah,
                        zona,
                        partner,
                        miesto,
                        hodiny,
                        mena,
                        krajina,
                        datum_akcie,
                        sluzba,
                        km,
                        ev_id,
                        f"GCal spätná väzba | {polozka.get('cielovy_objekt') or 'DOPYT_A_KALKULACIA'}",
                    ),
                )
                rec_id = int(cur.lastrowid or 0)
            conn.commit()
            return rec_id
    except Exception as exc:
        _zaznamenaj_chybu(f"Chyba pri zápise spätnej väzby z GCal do dopyty: {exc}")
        return 0


def spracuj_spatnu_vazbu_z_kalendara(udalosti_z_kalendara: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Samostatný autonómny vstup z Google Kalendára:
    Analyzuje zmeny/nové udalosti z kalendára, vyfiltruje tie, ktoré už vytvoril sám systém
    (ochrana pred slučkou a duplicitou), a pripraví podklady pre dopyt / kalkuláciu / predfaktúru.
    """
    if not isinstance(udalosti_z_kalendara, list) or not udalosti_z_kalendara:
        return []

    stav = _nacitaj_stav()
    poradie_id: list[str] = list(stav.get("spracovane_id", []))
    zname_id: set[str] = set(poradie_id)
    hashe: dict[str, str] = dict(stav.get("obsahove_hashe") or {})
    znami_partneri = _nacitaj_partnerov_z_db()
    alias_mapa = _nacitaj_alias_mapu()
    zname_gcal_udalosti = _nacitaj_zname_gcal_udalosti()
    vysledky: list[dict[str, Any]] = []

    for ud in udalosti_z_kalendara:
        if not isinstance(ud, dict):
            continue
        raw_ev_id = str(ud.get("event_id") or ud.get("id") or "").strip()
        if not raw_ev_id:
            digest = hashlib.sha256(
                json.dumps(ud, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            raw_ev_id = f"gcal_{digest}"

        polozka = {**ud, "id": raw_ev_id, "kanal": "gcal"}
        spracovane = spracuj_vstup_cez_5_krokov(
            polozka,
            vetva="gcal",
            zname_id=zname_id,
            obsahove_hashe=hashe,
            znami_partneri=znami_partneri,
            zname_gcal_udalosti=zname_gcal_udalosti,
            alias_mapa=alias_mapa,
        )
        if not spracovane.get("moze_pokracovat"):
            continue

        datum_akcie_norm = str(
            spracovane.get("datum_akcie") or spracovane.get("datum_zisteny") or dt.date.today().strftime("%Y-%m-%d")
        )[:10]
        spracovane["datum_akcie"] = datum_akcie_norm
        dopyt_id = _uloz_gcal_spatnu_vazbu_do_dopytov(spracovane)
        if dopyt_id > 0:
            spracovane["dopyt_id"] = dopyt_id
        _odovzdaj_gcal_do_fakturacie_ak_treba(spracovane)

        zname_id.add(raw_ev_id)
        if raw_ev_id not in poradie_id:
            poradie_id.append(raw_ev_id)
        hashe[raw_ev_id] = str(spracovane.get("obsah_hash") or _obsahovy_hash(spracovane))
        vysledky.append(spracovane)

    stav["spracovane_id"] = poradie_id[-3000:]
    stav["obsahove_hashe"] = {k: hashe[k] for k in stav["spracovane_id"] if k in hashe}
    stav["posledna_kontrola"] = dt.datetime.now().isoformat(timespec="seconds")
    _uloz_stav(stav)
    return vysledky


# ==========================================
# SAMOSTATNÁ AUTONÓMNA VETVA 1: MÉDIÁ / DOPYTY (E-MAIL + SMS)
# ==========================================


def nacitaj_nove(
    imap_konfig: dict[str, Any] | None = None,
    len_neprecitane: bool = False,
    od_casu: str | None = None,
    zahrnut_sms: bool = True,
    interval_hodin: float = INTERVAL_HODIN,
    vynutit: bool = False,
) -> list[dict[str, Any]]:
    """
    Autonómny mediálny vstup (e-maily a SMS):
    Kontroluje reálne správy v intervaloch (alebo pri vynútení), filtruje podľa ID, času a stavu,
    preženie ich cez 5-krokový motor a vráti štruktúrované nové dopytové vstupy.
    """
    if not vynutit and not ma_uplynuty_interval(interval_hodin):
        return []

    stav = _nacitaj_stav()
    poradie_id: list[str] = list(stav.get("spracovane_id", []))
    zname_id: set[str] = set(poradie_id)
    hashe: dict[str, str] = dict(stav.get("obsahove_hashe") or {})
    znami_partneri = _nacitaj_partnerov_z_db()
    alias_mapa = _nacitaj_alias_mapu()
    dt_od_casu = _parsuj_iso_bez_tz(od_casu)

    kandidati: list[dict[str, Any]] = []
    if isinstance(imap_konfig, dict) and imap_konfig:
        kandidati.extend(
            nacitaj_realne_emaily(
                imap_server=str(imap_konfig.get("imap_server") or ""),
                email_adresa=str(imap_konfig.get("email_adresa") or ""),
                heslo_alebo_app_heslo=str(imap_konfig.get("heslo") or ""),
                imap_port=_bezpecny_int(imap_konfig.get("imap_port"), 993),
                priecinok=str(imap_konfig.get("priecinok") or "INBOX"),
                limit=_bezpecny_int(imap_konfig.get("limit"), 25),
            )
        )

    if zahrnut_sms:
        kandidati.extend(nacitaj_realne_sms())

    nove_spravy: list[dict[str, Any]] = []
    for s in kandidati:
        if not isinstance(s, dict):
            continue
        msg_id = str(s.get("id") or "").strip()
        if not msg_id:
            continue

        precitane = bool(s.get("precitane", False))
        if len_neprecitane and precitane:
            continue

        cas_prijatia = str(s.get("cas_prijatia") or dt.datetime.now().isoformat(timespec="seconds"))
        if dt_od_casu is not None:
            dt_spravy = _parsuj_iso_bez_tz(cas_prijatia)
            if dt_spravy is not None and dt_spravy < dt_od_casu:
                continue

        spracovane = spracuj_vstup_cez_5_krokov(
            s,
            vetva="media",
            zname_id=zname_id,
            obsahove_hashe=hashe,
            znami_partneri=znami_partneri,
            alias_mapa=alias_mapa,
        )
        if not spracovane.get("moze_pokracovat"):
            continue

        if bool(s.get("je_vynimka", False)):
            spracovane["zvuk"] = True
            spracovane["zona"] = "ČERVENÁ"

        nove_spravy.append(spracovane)
        zname_id.add(msg_id)
        if msg_id not in poradie_id:
            poradie_id.append(msg_id)
        hashe[msg_id] = str(spracovane.get("obsah_hash") or _obsahovy_hash(spracovane))

    nove_spravy.sort(key=lambda x: str(x.get("cas_prijatia") or ""))

    stav["spracovane_id"] = poradie_id[-3000:]
    stav["obsahove_hashe"] = {k: hashe[k] for k in stav["spracovane_id"] if k in hashe}
    stav["posledna_kontrola"] = dt.datetime.now().isoformat(timespec="seconds")
    _uloz_stav(stav)
    return nove_spravy


def render() -> None:
    """Diagnostické a ovládacie zobrazenie autonómnej vstupnej brány (médiá + spätná väzba z GCal)."""
    st.header("🚪 Autonómna vstupná brána (Médiá & Google Kalendár)")
    st.caption(
        "5-krokový motor (Analýza → Indukcia → Dedukcia → Overenie → Aplikácia) "
        "s ochranou pred slučkami zo systémových udalostí Google Kalendára."
    )
    st.info(zostava_do_dalsiej_kontroly())

    posledna_chyba = _nacitaj_poslednu_chybu()
    if posledna_chyba:
        st.warning(f"Posledné diagnostické upozornenie: {posledna_chyba}")

    with st.form("vstup_brana_sms_form"):
        s1, s2 = st.columns([1.5, 2.5])
        odos = s1.text_input("Odosielateľ SMS / zdroja", value="Koordinátor")
        txt = s2.text_input("Text správy / podnetu", placeholder="napr. DSS Partizánske – supervízia 4 hod 18.12.2026")
        if st.form_submit_button("📥 Zaevidovať správu a spustiť 5-krokový motor"):
            if txt.strip():
                sms_rec = pridaj_realnu_sms(odosielatel=odos.strip() or "Koordinátor", text=txt.strip())
                res = spracuj_vstup_cez_5_krokov(sms_rec, vetva="media")
                _oznac_id_ako_spracovane(
                    str(sms_rec.get("id") or ""),
                    obsah_hash=str(res.get("obsah_hash") or ""),
                )
                st.success(
                    f"Spracované ({res.get('stav_spracovania')}): partner={res.get('partner') or '—'}, "
                    f"krajina={res.get('krajina')}, zóna={res.get('zona')}, cieľ={res.get('cielovy_objekt')}."
                )
            else:
                st.warning("Zadajte text správy.")

    st.markdown("---")
    st.subheader("📋 Posledné záznamy zo spätnej väzby z Google Kalendára (`dopyty`)")
    try:
        with get_connection() as conn:
            df = pd.read_sql(
                "SELECT id, datum_vytvorenia, datum_akcie, odosielatel, predmet, org, miesto, hodiny, km, krajina, mena, zona, stav FROM dopyty WHERE zdroj_kanal = 'gcal' ORDER BY id DESC LIMIT 25",
                conn,
            )
    except Exception as exc:
        _zaznamenaj_chybu(f"Chyba pri načítaní záznamov GCal z dopyty: {exc}")
        df = pd.DataFrame()

    if df.empty:
        st.info("Zatiaľ neboli zo spätnej väzby z Google Kalendára uložené žiadne záznamy.")
    else:
        st.dataframe(df, use_container_width=True, hide_index=True)
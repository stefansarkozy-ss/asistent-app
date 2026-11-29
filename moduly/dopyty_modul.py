# ==========================================
# moduly/dopyty_modul.py - 24/7 SONDÁR, VLÁKNA, ZÓNY, NOTIFIKÁCIE & VALIDÁTOR
# ==========================================

from __future__ import annotations

import datetime as dt
import email
from email.header import decode_header
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
import hashlib
import imaplib
import math
import os
import smtplib
import threading
import time
from typing import Any

import pandas as pd
import streamlit as st

from databaze import get_connection
from validator import EtienAsistentValidator

try:
    from moduly import vyjazd_modul as _vyjazd_modul
except Exception:
    _vyjazd_modul = None

try:
    from moduly import gcal_sync_modul as _gcal_sync_modul
except Exception:
    _gcal_sync_modul = None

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
    "Praha - Klient ČR",
    "Brno - Klient ČR",
    "Ostrava - Klient ČR",
    "Brno - Domov sociálnych služieb",
]

_POZADIE_LOCK = threading.Lock()
_POZADIE_STARTED = False
_LAST_AUTO_CHECK_TS: float = 0.0


def _num(hodnota: Any, default: float = 0.0) -> float:
    """Bezpečne prevedie hodnotu na float a ošetrí None, NaN, inf aj čiarku."""
    if hodnota is None or isinstance(hodnota, bool):
        return default
    if isinstance(hodnota, (int, float)):
        val = float(hodnota)
        return default if (math.isnan(val) or math.isinf(val)) else val
    text = str(hodnota).strip().replace(",", ".")
    if not text or text.lower() in {"nan", "none", "null"}:
        return default
    try:
        val = float(text)
        return default if (math.isnan(val) or math.isinf(val)) else val
    except ValueError:
        return default


def _to_date(datum_str: Any) -> dt.date:
    """Bezpečne prevedie dátum na dt.date."""
    if isinstance(datum_str, dt.datetime):
        return datum_str.date()
    if isinstance(datum_str, dt.date):
        return datum_str
    txt = str(datum_str or "").strip()
    if txt:
        try:
            return dt.datetime.strptime(txt[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    return dt.datetime.now().date()


def _ensure_column(cursor: Any, table: str, column: str, col_def: str) -> None:
    cursor.execute(f"PRAGMA table_info({table})")
    existing = {r[1] for r in cursor.fetchall()}
    if column not in existing:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def _urci_zonu_dopytu(
    partner_text: str,
    sluzba_text: str,
    datum_akcie_str: str,
    stav_text: str,
    text_spravy: str,
    audit: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """
    Určí zónu semafora pre dopyt:
    - ČERVENÁ: reálna kríza / akútny zásah / porušenie kľúčového pravidla
    - ORANŽOVÁ: chýba kľúčový údaj (partner/organizácia/miesto, služba, dátum alebo obsah)
    - ŽLTÁ: základné údaje sú doplnené (automatický posun z oranžovej), prebieha doladenie / návrhy
    - ZELENÁ: komplet spracované / schválené / uzavreté bez otvorených chýb
    """
    chyba_udaje: list[str] = []
    p_clean = str(partner_text or "").strip()
    if not p_clean or p_clean.lower() in {
        "neznáma organizácia",
        "neznámy",
        "n/a",
        "-- vlastný / nový partner --",
        "manuálny vstup",
    }:
        chyba_udaje.append("partner / organizácia / lokalita")
    if not str(sluzba_text or "").strip():
        chyba_udaje.append("typ služby")
    if not str(datum_akcie_str or "").strip():
        chyba_udaje.append("dátum akcie")
    if not p_clean and not str(text_spravy or "").strip():
        chyba_udaje.append("text správy alebo organizácia")

    spojeny = f"{partner_text or ''} {sluzba_text or ''} {text_spravy or ''} {stav_text or ''}".lower()
    je_kriza_alebo_pravidlo = any(
        k in spojeny for k in ["kríza", "kriza", "akút", "akut", "porušenie", "porusenie", "výnimka", "vynimka"]
    ) or bool((audit or {}).get("requires_override"))

    stav_up = str(stav_text or "").strip().upper()
    if stav_up in {"SCHVÁLENÉ", "UZAVRETÉ", "KOMPLET SPRACOVANÉ"} and not chyba_udaje and not je_kriza_alebo_pravidlo:
        return "ZELENÁ", []

    if je_kriza_alebo_pravidlo:
        return "ČERVENÁ", chyba_udaje

    if chyba_udaje:
        return "ORANŽOVÁ", chyba_udaje

    return "ŽLTÁ", []


def _zapis_notifikaciu(
    zona: str,
    typ_udalosti: str,
    titulok: str,
    sprava: str,
    dopyt_id: int | None = None,
    poslat_externu: bool = False,
) -> None:
    """Zapíše notifikáciu do DB (s ochranou proti duplicite) a pri ČERVENEJ zóne môže poslať externý alert."""
    teraz_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    notif_key = hashlib.sha256(
        f"{zona}|{typ_udalosti}|{titulok}|{sprava}|{dopyt_id}".encode("utf-8")
    ).hexdigest()[:24]

    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    notif_key TEXT UNIQUE,
                    dopyt_id INTEGER,
                    zona TEXT,
                    typ_udalosti TEXT,
                    titulok TEXT,
                    sprava TEXT,
                    precitane INTEGER DEFAULT 0,
                    vytvorene TEXT
                )
                """
            )
            cur.execute(
                """
                INSERT OR IGNORE INTO notifikacie (
                    notif_key, dopyt_id, zona, typ_udalosti, titulok, sprava, precitane, vytvorene
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (notif_key, dopyt_id, zona, typ_udalosti, titulok, sprava, teraz_str),
            )
            conn.commit()
    except Exception:
        pass

    if poslat_externu and os.getenv("ETIEN_EXT_NOTIF_ENABLED", "").strip().lower() in {"1", "true", "yes", "ano"}:
        smtp_host = os.getenv("ETIEN_SMTP_SERVER", "smtp.gmail.com")
        smtp_port = int(os.getenv("ETIEN_SMTP_PORT", "587"))
        smtp_user = os.getenv("ETIEN_IMAP_EMAIL", os.getenv("ETIEN_SMTP_USER", ""))
        smtp_pass = os.getenv("ETIEN_IMAP_PASS", os.getenv("EMAIL_APP_PASS", ""))
        notif_to = os.getenv("ETIEN_NOTIF_EMAIL", smtp_user)
        if smtp_user and smtp_pass and notif_to:
            try:
                msg = EmailMessage()
                msg["Subject"] = f"[Etien | {zona}] {titulok}"
                msg["From"] = smtp_user
                msg["To"] = notif_to
                msg.set_content(f"Zóna: {zona}\nTyp: {typ_udalosti}\nČas: {teraz_str}\n\n{sprava}")
                with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
                    server.starttls()
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
            except Exception:
                pass


def _nacitaj_notifikacie(len_neprecitane: bool = False, limit: int = 20) -> list[dict[str, Any]]:
    vysledok: list[dict[str, Any]] = []
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    notif_key TEXT UNIQUE,
                    dopyt_id INTEGER,
                    zona TEXT,
                    typ_udalosti TEXT,
                    titulok TEXT,
                    sprava TEXT,
                    precitane INTEGER DEFAULT 0,
                    vytvorene TEXT
                )
                """
            )
            where_sql = "WHERE precitane = 0" if len_neprecitane else ""
            rows = cur.execute(
                f"""
                SELECT id, dopyt_id, zona, typ_udalosti, titulok, sprava, precitane, vytvorene
                FROM notifikacie
                {where_sql}
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            for r in rows:
                vysledok.append(
                    {
                        "id": r[0],
                        "dopyt_id": r[1],
                        "zona": str(r[2] or "ŽLTÁ"),
                        "typ_udalosti": str(r[3] or ""),
                        "titulok": str(r[4] or ""),
                        "sprava": str(r[5] or ""),
                        "precitane": int(r[6] or 0),
                        "vytvorene": str(r[7] or ""),
                    }
                )
    except Exception:
        pass
    return vysledok


def _oznac_notifikaciu_precitanu(notif_id: int | None = None) -> None:
    try:
        with get_connection() as conn:
            if notif_id is None:
                conn.execute("UPDATE notifikacie SET precitane = 1 WHERE precitane = 0")
            else:
                conn.execute("UPDATE notifikacie SET precitane = 1 WHERE id = ?", (notif_id,))
            conn.commit()
    except Exception:
        pass


def _nacitaj_dopyty_df() -> pd.DataFrame:
    try:
        with get_connection() as conn:
            return pd.read_sql("SELECT * FROM dopyty ORDER BY id DESC", conn)
    except Exception:
        return pd.DataFrame()


def _celodenny_kontext(df: pd.DataFrame, datum_str: str, aktualne_id: int | None = None) -> list[str]:
    """Vráti stručný prehľad iných dopytov v ten istý deň na posúdenie celého dňa."""
    if df.empty or "datum_akcie" not in df.columns or not str(datum_str or "").strip():
        return []
    den = str(datum_str).strip()[:10]
    zhody: list[str] = []
    for _, row in df.iterrows():
        r_id = int(_num(row.get("id"), 0))
        if aktualne_id is not None and r_id == aktualne_id:
            continue
        r_den = str(row.get("datum_akcie") or "")[:10]
        r_stav = str(row.get("stav") or "").upper()
        if r_den == den and r_stav != "UZAVRETÉ":
            hod = _num(row.get("hodiny"), 0.0)
            km_v = _num(row.get("km"), 0.0)
            org_v = str(row.get("org") or row.get("miesto") or "Položka").strip()
            sl_v = str(row.get("sluzby") or "").splitlines()[0][:35]
            zhody.append(f"#{r_id} {org_v} ({sl_v}, {hod:.1f} h, {km_v:.0f} km, {row.get('stav')})")
    return zhody


def _spust_zapis_do_gcal_po_zelenej(
    dopyt_id: int | None,
    sluzba: str,
    organizacia: str,
    miesto: str,
    datum_str: str,
    cas_str: str,
    hodiny: float,
    cesta_h: float,
    poznamka: str,
    krajina: str,
) -> str:
    """Po potvrdení v zelenej zóne vyvolá zápis do Google Kalendára cez výjazdový / gcal sync modul."""
    if _vyjazd_modul is not None and hasattr(_vyjazd_modul, "DispecerEngine"):
        eng = _vyjazd_modul.DispecerEngine
        if hasattr(eng, "zostav_kalendarovy_blok"):
            blok = eng.zostav_kalendarovy_blok(
                title=sluzba,
                date_str=datum_str,
                time_str=cas_str or "09:00",
                duration_hours=hodiny,
                location=miesto or organizacia,
                organization=organizacia,
                travel_hours=cesta_h,
                return_hours=cesta_h,
                details=poznamka,
            )
            if hasattr(eng, "zapis_do_google_kalendara_pri_ulozeni"):
                res = eng.zapis_do_google_kalendara_pri_ulozeni(
                    vyjazd_id=dopyt_id,
                    blok=blok,
                    krajina_kod=krajina,
                )
                if isinstance(res, dict) and res.get("message"):
                    return str(res["message"])

    if _gcal_sync_modul is not None:
        for fn_name in ("uloz_udalost_z_dopytu", "vytvor_udalost_z_dopytu", "sync_outgoing_event"):
            fn = getattr(_gcal_sync_modul, fn_name, None)
            if callable(fn):
                try:
                    res = fn(
                        dopyt_id=dopyt_id,
                        datum=datum_str,
                        zaciatok=cas_str or "09:00",
                        hodiny=hodiny,
                        sluzba=sluzba,
                        organizacia=organizacia,
                        miesto=miesto or organizacia,
                        popis=poznamka,
                        krajina=krajina,
                    )
                    if isinstance(res, dict) and res.get("message"):
                        return str(res["message"])
                    return "Udalosť bola odovzdaná na zápis do Google Kalendára."
                except Exception as exc:
                    return f"Zápis do Google Kalendára čaká na synchronizáciu: {exc}"

    return "Pripravený podklad pre Google Kalendár (služba, čas, miesto, organizácia, odchod)."


def init_db() -> None:
    """Zabezpečí databázu pre sledovanie vlákien, statusov dopytov a kompatibilitu stĺpcov."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS dopyty (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT UNIQUE,
                    thread_subject TEXT,
                    datum_vytvorenia TEXT,
                    odosielatel TEXT,
                    predmet TEXT,
                    text TEXT,
                    stav TEXT DEFAULT 'ROZPRACOVANÉ',
                    org TEXT,
                    miesto TEXT,
                    celkova_suma REAL DEFAULT 0.0,
                    hodiny REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    datum_akcie TEXT,
                    sluzby TEXT,
                    km REAL DEFAULT 0.0,
                    poznamka TEXT
                )
                """
            )
            _ensure_column(cursor, "dopyty", "message_id", "TEXT")
            _ensure_column(cursor, "dopyty", "thread_subject", "TEXT")
            _ensure_column(cursor, "dopyty", "odosielatel", "TEXT")
            _ensure_column(cursor, "dopyty", "predmet", "TEXT")
            _ensure_column(cursor, "dopyty", "text", "TEXT")
            _ensure_column(cursor, "dopyty", "org", "TEXT")
            _ensure_column(cursor, "dopyty", "datum_akcie", "TEXT")
            _ensure_column(cursor, "dopyty", "sluzby", "TEXT")
            _ensure_column(cursor, "dopyty", "km", "REAL DEFAULT 0.0")
            _ensure_column(cursor, "dopyty", "poznamka", "TEXT")
            conn.commit()
    except Exception:
        pass


def decode_str(s: Any) -> str:
    if not s:
        return ""
    decoded_list = decode_header(s)
    result = ""
    for text, encoding in decoded_list:
        if isinstance(text, bytes):
            if encoding:
                try:
                    result += text.decode(encoding)
                except Exception:
                    result += text.decode("utf-8", errors="ignore")
            else:
                result += text.decode("utf-8", errors="ignore")
        else:
            result += str(text)
    return result


def get_email_body(msg: Any) -> str:
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition")):
                try:
                    payload = part.get_payload(decode=True)
                    if payload is not None:
                        body = payload.decode("utf-8", errors="ignore")
                        break
                except Exception:
                    pass
    else:
        try:
            payload = msg.get_payload(decode=True)
            if payload is not None:
                body = payload.decode("utf-8", errors="ignore")
        except Exception:
            pass
    return body


def semanticka_kontrola_validatora(subject: Any, body: Any) -> bool:
    """
    Sémantický validátor: Overuje, či text správy reálne obsahuje
    prvky vyjednávania o čase, termíne, službe, výjazde, ubytovaní alebo cene.
    """
    celkovy_text = f"{subject or ''} {body or ''}".lower()
    klucove_slova = [
        "supervízia",
        "supervizia",
        "vzdelávanie",
        "vzdelavanie",
        "termin",
        "termín",
        "čas",
        "hodin",
        "cena",
        "ubytovanie",
        "vyjazd",
        "výjazd",
        "dohoda",
        "potvrdiť",
        "objednávka",
        "konzultácia",
        "kríza",
        "kriza",
    ]
    return any(slovo in celkovy_text for slovo in klucove_slova)


def _detekuj_partnera_a_krajinu(text_spojeny: str, validator: EtienAsistentValidator) -> tuple[str, str, str]:
    low = str(text_spojeny or "").lower()

    for p in PARTNERI_SR:
        if p.lower() in low:
            return p, "SR", "EUR"
    for p in PARTNERI_CZ:
        if p.lower() in low:
            return p, "ČR", "CZK"

    for tok in ["partizánske", "jelka", "piešťany", "pezinok", "trnava", "nitra", "bratislava"]:
        if tok in low:
            return tok.capitalize(), "SR", "EUR"

    for tok in ["praha", "brno", "ostrava", "kč", "czk"]:
        if tok in low:
            return "Klient ČR" if tok in {"kč", "czk"} else tok.capitalize(), "ČR", "CZK"

    navrh = validator.navrhni_podla_partnera(text_spojeny)
    if navrh:
        kraj = str(navrh.get("krajina") or "SR")
        mena = "CZK" if any(x in kraj.upper() for x in ["ČR", "CZ", "ČESK"]) else "EUR"
        return str(navrh.get("partner") or "Neznáma organizácia"), ("ČR" if mena == "CZK" else "SR"), mena

    return "Neznáma organizácia", "SR", "EUR"


def skontrolovat_imap_schranku(validator: EtienAsistentValidator | None = None) -> str:
    """
    Sondár: Prehľadá schránku za posledné 24 hodín (s ochranou proti duplicite podľa Message-ID),
    spojí vlákna, určí zónu semafora, zapíše notifikáciu a spustí audit validátora.
    """
    init_db()
    val = validator or EtienAsistentValidator()

    imap_server = os.getenv("ETIEN_IMAP_SERVER", "imap.gmail.com")
    email_user = os.getenv("ETIEN_IMAP_EMAIL", "stefan.sarkozy@gmail.com")
    email_pass = os.getenv("ETIEN_IMAP_PASS", os.getenv("EMAIL_APP_PASS", ""))

    if not email_pass:
        return "ℹ️ 24/7 tichý režim: chýba heslo/App Password v premennej prostredia (`ETIEN_IMAP_PASS` alebo `EMAIL_APP_PASS`)."

    mail: imaplib.IMAP4_SSL | None = None
    try:
        mail = imaplib.IMAP4_SSL(imap_server)
        mail.login(email_user, email_pass)
        mail.select("inbox")

        now_dt = dt.datetime.now()
        date_since = (now_dt - dt.timedelta(days=1)).strftime("%d-%b-%Y")
        status, messages = mail.search(None, f"(SINCE {date_since})")
        if status != "OK" or not messages or not messages[0]:
            return "ℹ️ V schránke neboli nájdené nové správy na spracovanie."

        pridane_count = 0
        aktualizovane_count = 0
        vynimky_count = 0
        hranica_okno = now_dt - dt.timedelta(hours=24)
        dnes_datum = now_dt.strftime("%Y-%m-%d")
        dnes_cas = now_dt.strftime("%Y-%m-%d %H:%M")

        with get_connection() as conn:
            cursor = conn.cursor()

            for num in messages[0].split():
                fetch_status, data = mail.fetch(num, "(RFC822)")
                if fetch_status != "OK" or not data:
                    continue

                for response_part in data:
                    if not isinstance(response_part, tuple):
                        continue

                    msg = email.message_from_bytes(response_part[1])
                    raw_msg_id = str(msg.get("Message-ID") or "").strip()
                    msg_id = raw_msg_id if raw_msg_id else f"generated-{num.decode('utf-8', errors='ignore')}"

                    cursor.execute("SELECT id FROM dopyty WHERE message_id = ?", (msg_id,))
                    if cursor.fetchone():
                        continue

                    msg_date_str = msg.get("Date")
                    if msg_date_str:
                        try:
                            msg_dt = parsedate_to_datetime(msg_date_str)
                            if msg_dt.tzinfo is not None:
                                msg_dt = msg_dt.astimezone().replace(tzinfo=None)
                            if msg_dt < hranica_okno:
                                continue
                        except Exception:
                            pass

                    subject = decode_str(msg.get("Subject", "Bez predmetu"))
                    sender = decode_str(msg.get("From", "Neznámy"))
                    body = get_email_body(msg)

                    if not semanticka_kontrola_validatora(subject, body):
                        continue

                    cisty_predmet = (
                        subject.replace("Re:", "").replace("RE:", "").replace("Fwd:", "").replace("FWD:", "").strip()
                    )
                    org_detekovana, krajina, mena = _detekuj_partnera_a_krajinu(
                        f"{sender} {subject} {body}", val
                    )

                    audit = val.audit_request(
                        surovy_text=f"{org_detekovana} {subject} {body}",
                        hodiny=6.0,
                        datum_obj=now_dt.date(),
                        service_type=subject,
                        krajina=krajina,
                        ulozit_log=True,
                    )
                    ma_vynimku = bool(audit.get("requires_override"))
                    stav_dopytu = "VÝNIMKA – NA SCHVÁLENIE" if ma_vynimku else "VYJEDNÁVANIE"
                    if ma_vynimku:
                        vynimky_count += 1

                    val.ucis_sa_z_interakcie(
                        klucove_slovo=org_detekovana,
                        partner_nazov=org_detekovana,
                        typ_sluzby=subject,
                        hodiny=6.0,
                        krajina=krajina,
                    )

                    cursor.execute(
                        "SELECT id, stav FROM dopyty WHERE thread_subject = ? AND stav != 'UZAVRETÉ' ORDER BY id DESC LIMIT 1",
                        (cisty_predmet,),
                    )
                    existujuce_vlakno = cursor.fetchone()

                    if existujuce_vlakno:
                        vlakno_id = int(existujuce_vlakno[0])
                        cursor.execute(
                            """
                            UPDATE dopyty
                            SET text = COALESCE(text, '') || ? || ?,
                                stav = ?,
                                krajina = ?,
                                mena = ?
                            WHERE id = ?
                            """,
                            (
                                f"\n\n--- NOVÁ SPRÁVA VO VLÁKNE ({dnes_cas}) ---\n",
                                body,
                                stav_dopytu,
                                krajina,
                                mena,
                                vlakno_id,
                            ),
                        )
                        aktualizovane_count += 1
                        zona_v, chyby_v = _urci_zonu_dopytu(
                            org_detekovana, cisty_predmet, dnes_datum, stav_dopytu, body, audit
                        )
                        _zapis_notifikaciu(
                            zona=zona_v,
                            typ_udalosti="NOVÁ SPRÁVA VO VLÁKNE",
                            titulok=f"Vlákno #{vlakno_id}: {cisty_predmet}",
                            sprava=(
                                f"Pribudla správa od {sender} ({org_detekovana}). "
                                + (f"Chýba: {', '.join(chyby_v)}." if chyby_v else "Pripravené na posúdenie.")
                            ),
                            dopyt_id=vlakno_id,
                            poslat_externu=(zona_v == "ČERVENÁ"),
                        )
                    else:
                        cursor.execute(
                            """
                            INSERT INTO dopyty (
                                message_id, thread_subject, datum_vytvorenia, datum_akcie,
                                odosielatel, predmet, text, stav, org, miesto,
                                sluzby, celkova_suma, hodiny, mena, krajina
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 6.0, ?, ?)
                            """,
                            (
                                msg_id,
                                cisty_predmet,
                                dnes_cas,
                                dnes_datum,
                                sender,
                                subject,
                                body,
                                stav_dopytu,
                                org_detekovana,
                                org_detekovana,
                                subject,
                                mena,
                                krajina,
                            ),
                        )
                        new_d_id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
                        pridane_count += 1
                        zona_n, chyby_n = _urci_zonu_dopytu(
                            org_detekovana, cisty_predmet, dnes_datum, stav_dopytu, body, audit
                        )
                        _zapis_notifikaciu(
                            zona=zona_n,
                            typ_udalosti="NOVÝ DOPYT",
                            titulok=f"Dopyt #{new_d_id or ''}: {org_detekovana} – {cisty_predmet}",
                            sprava=(
                                f"Nová požiadavka od {sender} ({krajina}/{mena}). "
                                + (f"Treba doplniť: {', '.join(chyby_n)}." if chyby_n else "Základné údaje sú prítomné.")
                            ),
                            dopyt_id=new_d_id,
                            poslat_externu=(zona_n == "ČERVENÁ"),
                        )

            conn.commit()

       # ==========================================
# moduly/dopyty_modul.py - 24/7 SONDÁR, VLÁKNA, ZÓNY, NOTIFIKÁCIE & VALIDÁTOR
# ==========================================

from __future__ import annotations

import datetime as dt
import email
from email.header import decode_header
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
import hashlib
import imaplib
import math
import os
import smtplib
import threading
import time
from typing import Any

import pandas as pd
import streamlit as st

from databaze import get_connection
from validator import EtienAsistentValidator

try:
    from moduly import vyjazd_modul as _vyjazd_modul
except Exception:
    _vyjazd_modul = None

try:
    from moduly import gcal_sync_modul as _gcal_sync_modul
except Exception:
    _gcal_sync_modul = None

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
    "Praha - Klient ČR",
    "Brno - Klient ČR",
    "Ostrava - Klient ČR",
    "Brno - Domov sociálnych služieb",
]

_POZADIE_LOCK = threading.Lock()
_POZADIE_STARTED = False
_LAST_AUTO_CHECK_TS: float = 0.0


def _num(hodnota: Any, default: float = 0.0) -> float:
    """Bezpečne prevedie hodnotu na float a ošetrí None, NaN, inf aj čiarku."""
    if hodnota is None or isinstance(hodnota, bool):
        return default
    if isinstance(hodnota, (int, float)):
        val = float(hodnota)
        return default if (math.isnan(val) or math.isinf(val)) else val
    text = str(hodnota).strip().replace(",", ".")
    if not text or text.lower() in {"nan", "none", "null"}:
        return default
    try:
        val = float(text)
        return default if (math.isnan(val) or math.isinf(val)) else val
    except ValueError:
        return default


def _to_date(datum_str: Any) -> dt.date:
    """Bezpečne prevedie dátum na dt.date."""
    if isinstance(datum_str, dt.datetime):
        return datum_str.date()
    if isinstance(datum_str, dt.date):
        return datum_str
    txt = str(datum_str or "").strip()
    if txt:
        try:
            return dt.datetime.strptime(txt[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    return dt.datetime.now().date()


def _ensure_column(cursor: Any, table: str, column: str, col_def: str) -> None:
    cursor.execute(f"PRAGMA table_info({table})")
    existing = {r[1] for r in cursor.fetchall()}
    if column not in existing:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def _urci_zonu_dopytu(
    partner_text: str,
    sluzba_text: str,
    datum_akcie_str: str,
    stav_text: str,
    text_spravy: str,
    audit: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """
    Určí zónu semafora pre dopyt:
    - ČERVENÁ: reálna kríza / akútny zásah / porušenie kľúčového pravidla
    - ORANŽOVÁ: chýba kľúčový údaj (partner/organizácia/miesto, služba, dátum alebo obsah)
    - ŽLTÁ: základné údaje sú doplnené (automatický posun z oranžovej), prebieha doladenie / návrhy
    - ZELENÁ: komplet spracované / schválené / uzavreté bez otvorených chýb
    """
    chyba_udaje: list[str] = []
    p_clean = str(partner_text or "").strip()
    if not p_clean or p_clean.lower() in {
        "neznáma organizácia",
        "neznámy",
        "n/a",
        "-- vlastný / nový partner --",
        "manuálny vstup",
    }:
        chyba_udaje.append("partner / organizácia / lokalita")
    if not str(sluzba_text or "").strip():
        chyba_udaje.append("typ služby")
    if not str(datum_akcie_str or "").strip():
        chyba_udaje.append("dátum akcie")
    if not p_clean and not str(text_spravy or "").strip():
        chyba_udaje.append("text správy alebo organizácia")

    spojeny = f"{partner_text or ''} {sluzba_text or ''} {text_spravy or ''} {stav_text or ''}".lower()
    je_kriza_alebo_pravidlo = any(
        k in spojeny for k in ["kríza", "kriza", "akút", "akut", "porušenie", "porusenie", "výnimka", "vynimka"]
    ) or bool((audit or {}).get("requires_override"))

    stav_up = str(stav_text or "").strip().upper()
    if stav_up in {"SCHVÁLENÉ", "UZAVRETÉ", "KOMPLET SPRACOVANÉ"} and not chyba_udaje and not je_kriza_alebo_pravidlo:
        return "ZELENÁ", []

    if je_kriza_alebo_pravidlo:
        return "ČERVENÁ", chyba_udaje

    if chyba_udaje:
        return "ORANŽOVÁ", chyba_udaje

    return "ŽLTÁ", []


def _zapis_notifikaciu(
    zona: str,
    typ_udalosti: str,
    titulok: str,
    sprava: str,
    dopyt_id: int | None = None,
    poslat_externu: bool = False,
) -> None:
    """Zapíše notifikáciu do DB (s ochranou proti duplicite) a pri ČERVENEJ zóne môže poslať externý alert."""
    teraz_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    notif_key = hashlib.sha256(
        f"{zona}|{typ_udalosti}|{titulok}|{sprava}|{dopyt_id}".encode("utf-8")
    ).hexdigest()[:24]

    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    notif_key TEXT UNIQUE,
                    dopyt_id INTEGER,
                    zona TEXT,
                    typ_udalosti TEXT,
                    titulok TEXT,
                    sprava TEXT,
                    precitane INTEGER DEFAULT 0,
                    vytvorene TEXT
                )
                """
            )
            cur.execute(
                """
                INSERT OR IGNORE INTO notifikacie (
                    notif_key, dopyt_id, zona, typ_udalosti, titulok, sprava, precitane, vytvorene
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (notif_key, dopyt_id, zona, typ_udalosti, titulok, sprava, teraz_str),
            )
            conn.commit()
    except Exception:
        pass

    if poslat_externu and os.getenv("ETIEN_EXT_NOTIF_ENABLED", "").strip().lower() in {"1", "true", "yes", "ano"}:
        smtp_host = os.getenv("ETIEN_SMTP_SERVER", "smtp.gmail.com")
        smtp_port = int(os.getenv("ETIEN_SMTP_PORT", "587"))
        smtp_user = os.getenv("ETIEN_IMAP_EMAIL", os.getenv("ETIEN_SMTP_USER", ""))
        smtp_pass = os.getenv("ETIEN_IMAP_PASS", os.getenv("EMAIL_APP_PASS", ""))
        notif_to = os.getenv("ETIEN_NOTIF_EMAIL", smtp_user)
        if smtp_user and smtp_pass and notif_to:
            try:
                msg = EmailMessage()
                msg["Subject"] = f"[Etien | {zona}] {titulok}"
                msg["From"] = smtp_user
                msg["To"] = notif_to
                msg.set_content(f"Zóna: {zona}\nTyp: {typ_udalosti}\nČas: {teraz_str}\n\n{sprava}")
                with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
                    server.starttls()
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
            except Exception:
                pass


def _nacitaj_notifikacie(len_neprecitane: bool = False, limit: int = 20) -> list[dict[str, Any]]:
    vysledok: list[dict[str, Any]] = []
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    notif_key TEXT UNIQUE,
                    dopyt_id INTEGER,
                    zona TEXT,
                    typ_udalosti TEXT,
                    titulok TEXT,
                    sprava TEXT,
                    precitane INTEGER DEFAULT 0,
                    vytvorene TEXT
                )
                """
            )
            where_sql = "WHERE precitane = 0" if len_neprecitane else ""
            rows = cur.execute(
                f"""
                SELECT id, dopyt_id, zona, typ_udalosti, titulok, sprava, precitane, vytvorene
                FROM notifikacie
                {where_sql}
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            for r in rows:
                vysledok.append(
                    {
                        "id": r[0],
                        "dopyt_id": r[1],
                        "zona": str(r[2] or "ŽLTÁ"),
                        "typ_udalosti": str(r[3] or ""),
                        "titulok": str(r[4] or ""),
                        "sprava": str(r[5] or ""),
                        "precitane": int(r[6] or 0),
                        "vytvorene": str(r[7] or ""),
                    }
                )
    except Exception:
        pass
    return vysledok


def _oznac_notifikaciu_precitanu(notif_id: int | None = None) -> None:
    try:
        with get_connection() as conn:
            if notif_id is None:
                conn.execute("UPDATE notifikacie SET precitane = 1 WHERE precitane = 0")
            else:
                conn.execute("UPDATE notifikacie SET precitane = 1 WHERE id = ?", (notif_id,))
            conn.commit()
    except Exception:
        pass


def _nacitaj_dopyty_df() -> pd.DataFrame:
    try:
        with get_connection() as conn:
            return pd.read_sql("SELECT * FROM dopyty ORDER BY id DESC", conn)
    except Exception:
        return pd.DataFrame()


def _celodenny_kontext(df: pd.DataFrame, datum_str: str, aktualne_id: int | None = None) -> list[str]:
    """Vráti stručný prehľad iných dopytov v ten istý deň na posúdenie celého dňa."""
    if df.empty or "datum_akcie" not in df.columns or not str(datum_str or "").strip():
        return []
    den = str(datum_str).strip()[:10]
    zhody: list[str] = []
    for _, row in df.iterrows():
        r_id = int(_num(row.get("id"), 0))
        if aktualne_id is not None and r_id == aktualne_id:
            continue
        r_den = str(row.get("datum_akcie") or "")[:10]
        r_stav = str(row.get("stav") or "").upper()
        if r_den == den and r_stav != "UZAVRETÉ":
            hod = _num(row.get("hodiny"), 0.0)
            km_v = _num(row.get("km"), 0.0)
            org_v = str(row.get("org") or row.get("miesto") or "Položka").strip()
            sl_v = str(row.get("sluzby") or "").splitlines()[0][:35]
            zhody.append(f"#{r_id} {org_v} ({sl_v}, {hod:.1f} h, {km_v:.0f} km, {row.get('stav')})")
    return zhody


def _spust_zapis_do_gcal_po_zelenej(
    dopyt_id: int | None,
    sluzba: str,
    organizacia: str,
    miesto: str,
    datum_str: str,
    cas_str: str,
    hodiny: float,
    cesta_h: float,
    poznamka: str,
    krajina: str,
) -> str:
    """Po potvrdení v zelenej zóne vyvolá zápis do Google Kalendára cez výjazdový / gcal sync modul."""
    if _vyjazd_modul is not None and hasattr(_vyjazd_modul, "DispecerEngine"):
        eng = _vyjazd_modul.DispecerEngine
        if hasattr(eng, "zostav_kalendarovy_blok"):
            blok = eng.zostav_kalendarovy_blok(
                title=sluzba,
                date_str=datum_str,
                time_str=cas_str or "09:00",
                duration_hours=hodiny,
                location=miesto or organizacia,
                organization=organizacia,
                travel_hours=cesta_h,
                return_hours=cesta_h,
                details=poznamka,
            )
            if hasattr(eng, "zapis_do_google_kalendara_pri_ulozeni"):
                res = eng.zapis_do_google_kalendara_pri_ulozeni(
                    vyjazd_id=dopyt_id,
                    blok=blok,
                    krajina_kod=krajina,
                )
                if isinstance(res, dict) and res.get("message"):
                    return str(res["message"])

    if _gcal_sync_modul is not None:
        for fn_name in ("uloz_udalost_z_dopytu", "vytvor_udalost_z_dopytu", "sync_outgoing_event"):
            fn = getattr(_gcal_sync_modul, fn_name, None)
            if callable(fn):
                try:
                    res = fn(
                        dopyt_id=dopyt_id,
                        datum=datum_str,
                        zaciatok=cas_str or "09:00",
                        hodiny=hodiny,
                        sluzba=sluzba,
                        organizacia=organizacia,
                        miesto=miesto or organizacia,
                        popis=poznamka,
                        krajina=krajina,
                    )
                    if isinstance(res, dict) and res.get("message"):
                        return str(res["message"])
                    return "Udalosť bola odovzdaná na zápis do Google Kalendára."
                except Exception as exc:
                    return f"Zápis do Google Kalendára čaká na synchronizáciu: {exc}"

    return "Pripravený podklad pre Google Kalendár (služba, čas, miesto, organizácia, odchod)."


def init_db() -> None:
    """Zabezpečí databázu pre sledovanie vlákien, statusov dopytov a kompatibilitu stĺpcov."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS dopyty (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT UNIQUE,
                    thread_subject TEXT,
                    datum_vytvorenia TEXT,
                    odosielatel TEXT,
                    predmet TEXT,
                    text TEXT,
                    stav TEXT DEFAULT 'ROZPRACOVANÉ',
                    org TEXT,
                    miesto TEXT,
                    celkova_suma REAL DEFAULT 0.0,
                    hodiny REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    datum_akcie TEXT,
                    sluzby TEXT,
                    km REAL DEFAULT 0.0,
                    poznamka TEXT
                )
                """
            )
            _ensure_column(cursor, "dopyty", "message_id", "TEXT")
            _ensure_column(cursor, "dopyty", "thread_subject", "TEXT")
            _ensure_column(cursor, "dopyty", "odosielatel", "TEXT")
            _ensure_column(cursor, "dopyty", "predmet", "TEXT")
            _ensure_column(cursor, "dopyty", "text", "TEXT")
            _ensure_column(cursor, "dopyty", "org", "TEXT")
            _ensure_column(cursor, "dopyty", "datum_akcie", "TEXT")
            _ensure_column(cursor, "dopyty", "sluzby", "TEXT")
            _ensure_column(cursor, "dopyty", "km", "REAL DEFAULT 0.0")
            _ensure_column(cursor, "dopyty", "poznamka", "TEXT")
            conn.commit()
    except Exception:
        pass


def decode_str(s: Any) -> str:
    if not s:
        return ""
    decoded_list = decode_header(s)
    result = ""
    for text, encoding in decoded_list:
        if isinstance(text, bytes):
            if encoding:
                try:
                    result += text.decode(encoding)
                except Exception:
                    result += text.decode("utf-8", errors="ignore")
            else:
                result += text.decode("utf-8", errors="ignore")
        else:
            result += str(text)
    return result


def get_email_body(msg: Any) -> str:
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition")):
                try:
                    payload = part.get_payload(decode=True)
                    if payload is not None:
                        body = payload.decode("utf-8", errors="ignore")
                        break
                except Exception:
                    pass
    else:
        try:
            payload = msg.get_payload(decode=True)
            if payload is not None:
                body = payload.decode("utf-8", errors="ignore")
        except Exception:
            pass
    return body


def semanticka_kontrola_validatora(subject: Any, body: Any) -> bool:
    """
    Sémantický validátor: Overuje, či text správy reálne obsahuje
    prvky vyjednávania o čase, termíne, službe, výjazde, ubytovaní alebo cene.
    """
    celkovy_text = f"{subject or ''} {body or ''}".lower()
    klucove_slova = [
        "supervízia",
        "supervizia",
        "vzdelávanie",
        "vzdelavanie",
        "termin",
        "termín",
        "čas",
        "hodin",
        "cena",
        "ubytovanie",
        "vyjazd",
        "výjazd",
        "dohoda",
        "potvrdiť",
        "objednávka",
        "konzultácia",
        "kríza",
        "kriza",
    ]
    return any(slovo in celkovy_text for slovo in klucove_slova)


def _detekuj_partnera_a_krajinu(text_spojeny: str, validator: EtienAsistentValidator) -> tuple[str, str, str]:
    low = str(text_spojeny or "").lower()

    for p in PARTNERI_SR:
        if p.lower() in low:
            return p, "SR", "EUR"
    for p in PARTNERI_CZ:
        if p.lower() in low:
            return p, "ČR", "CZK"

    for tok in ["partizánske", "jelka", "piešťany", "pezinok", "trnava", "nitra", "bratislava"]:
        if tok in low:
            return tok.capitalize(), "SR", "EUR"

    for tok in ["praha", "brno", "ostrava", "kč", "czk"]:
        if tok in low:
            return "Klient ČR" if tok in {"kč", "czk"} else tok.capitalize(), "ČR", "CZK"

    if hasattr(validator, "navrhni_podla_partnera"):
        try:
            navrh = validator.navrhni_podla_partnera(text_spojeny)
            if isinstance(navrh, dict) and navrh.get("najdeny", True):
                kraj = str(navrh.get("krajina") or "SR")
                mena = "CZK" if any(x in kraj.upper() for x in ["ČR", "CZ", "ČESK"]) else "EUR"
                p_nazov = str(navrh.get("partner_nazov") or navrh.get("partner") or "Neznáma organizácia")
                return p_nazov, ("ČR" if mena == "CZK" else "SR"), mena
        except Exception:
            pass

    return "Neznáma organizácia", "SR", "EUR"


def skontrolovat_imap_schranku(validator: EtienAsistentValidator | None = None) -> str:
    """
    Sondár: Prehľadá schránku za posledné 24 hodín (s ochranou proti duplicite podľa Message-ID),
    spojí vlákna, určí zónu semafora, zapíše notifikáciu a spustí audit validátora.
    """
    init_db()
    val = validator or EtienAsistentValidator()

    imap_server = os.getenv("ETIEN_IMAP_SERVER", "imap.gmail.com")
    email_user = os.getenv("ETIEN_IMAP_EMAIL", "stefan.sarkozy@gmail.com")
    email_pass = os.getenv("ETIEN_IMAP_PASS", os.getenv("EMAIL_APP_PASS", ""))

    if not email_pass:
        return "ℹ️ 24/7 tichý režim: chýba heslo/App Password v premennej prostredia (`ETIEN_IMAP_PASS` alebo `EMAIL_APP_PASS`)."

    mail: imaplib.IMAP4_SSL | None = None
    try:
        mail = imaplib.IMAP4_SSL(imap_server)
        mail.login(email_user, email_pass)
        mail.select("inbox")

        now_dt = dt.datetime.now()
        date_since = (now_dt - dt.timedelta(days=1)).strftime("%d-%b-%Y")
        status, messages = mail.search(None, f"(SINCE {date_since})")
        if status != "OK" or not messages or not messages[0]:
            return "ℹ️ V schránke neboli nájdené nové správy na spracovanie."

        pridane_count = 0
        aktualizovane_count = 0
        vynimky_count = 0
        hranica_okno = now_dt - dt.timedelta(hours=24)
        dnes_datum = now_dt.strftime("%Y-%m-%d")
        dnes_cas = now_dt.strftime("%Y-%m-%d %H:%M")

        with get_connection() as conn:
            cursor = conn.cursor()

            for num in messages[0].split():
                fetch_status, data = mail.fetch(num, "(RFC822)")
                if fetch_status != "OK" or not data:
                    continue

                for response_part in data:
                    if not isinstance(response_part, tuple):
                        continue

                    msg = email.message_from_bytes(response_part[1])
                    raw_msg_id = str(msg.get("Message-ID") or "").strip()
                    msg_id = raw_msg_id if raw_msg_id else f"generated-{num.decode('utf-8', errors='ignore')}"

                    cursor.execute("SELECT id FROM dopyty WHERE message_id = ?", (msg_id,))
                    if cursor.fetchone():
                        continue

                    msg_date_str = msg.get("Date")
                    if msg_date_str:
                        try:
                            msg_dt = parsedate_to_datetime(msg_date_str)
                            if msg_dt.tzinfo is not None:
                                msg_dt = msg_dt.astimezone().replace(tzinfo=None)
                            if msg_dt < hranica_okno:
                                continue
                        except Exception:
                            pass

                    subject = decode_str(msg.get("Subject", "Bez predmetu"))
                    sender = decode_str(msg.get("From", "Neznámy"))
                    body = get_email_body(msg)

                    if not semanticka_kontrola_validatora(subject, body):
                        continue

                    cisty_predmet = (
                        subject.replace("Re:", "").replace("RE:", "").replace("Fwd:", "").replace("FWD:", "").strip()
                    )
                    org_detekovana, krajina, mena = _detekuj_partnera_a_krajinu(
                        f"{sender} {subject} {body}", val
                    )

                    audit: dict[str, Any] = {}
                    if hasattr(val, "audit_request"):
                        try:
                            audit = val.audit_request(
                                f"{org_detekovana} {subject} {body}",
                                6.0,
                                now_dt.date(),
                                subject,
                                krajina,
                            ) or {}
                        except Exception:
                            audit = {}

                    ma_vynimku = bool(audit.get("requires_override"))
                    stav_dopytu = "VÝNIMKA – NA SCHVÁLENIE" if ma_vynimku else "VYJEDNÁVANIE"
                    if ma_vynimku:
                        vynimky_count += 1

                    if hasattr(val, "ucis_sa_z_interakcie"):
                        try:
                            val.ucis_sa_z_interakcie(
                                org_detekovana,
                                org_detekovana,
                                subject,
                                6.0,
                                krajina,
                            )
                        except Exception:
                            pass

                    cursor.execute(
                        "SELECT id, stav FROM dopyty WHERE thread_subject = ? AND stav != 'UZAVRETÉ' ORDER BY id DESC LIMIT 1",
                        (cisty_predmet,),
                    )
                    existujuce_vlakno = cursor.fetchone()

                    if existujuce_vlakno:
                        vlakno_id = int(existujuce_vlakno[0])
                        cursor.execute(
                            """
                            UPDATE dopyty
                            SET text = COALESCE(text, '') || ? || ?,
                                stav = ?,
                                krajina = ?,
                                mena = ?
                            WHERE id = ?
                            """,
                            (
                                f"\n\n--- NOVÁ SPRÁVA VO VLÁKNE ({dnes_cas}) ---\n",
                                body,
                                stav_dopytu,
                                krajina,
                                mena,
                                vlakno_id,
                            ),
                        )
                        aktualizovane_count += 1
                        zona_v, chyby_v = _urci_zonu_dopytu(
                            org_detekovana, cisty_predmet, dnes_datum, stav_dopytu, body, audit
                        )
                        _zapis_notifikaciu(
                            zona=zona_v,
                            typ_udalosti="NOVÁ SPRÁVA VO VLÁKNE",
                            titulok=f"Vlákno #{vlakno_id}: {cisty_predmet}",
                            sprava=(
                                f"Pribudla správa od {sender} ({org_detekovana}). "
                                + (f"Chýba: {', '.join(chyby_v)}." if chyby_v else "Pripravené na posúdenie.")
                            ),
                            dopyt_id=vlakno_id,
                            poslat_externu=(zona_v == "ČERVENÁ"),
                        )
                    else:
                        cursor.execute(
                            """
                            INSERT INTO dopyty (
                                message_id, thread_subject, datum_vytvorenia, datum_akcie,
                                odosielatel, predmet, text, stav, org, miesto,
                                sluzby, celkova_suma, hodiny, mena, krajina
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 6.0, ?, ?)
                            """,
                            (
                                msg_id,
                                cisty_predmet,
                                dnes_cas,
                                dnes_datum,
                                sender,
                                subject,
                                body,
                                stav_dopytu,
                                org_detekovana,
                                org_detekovana,
                                subject,
                                mena,
                                krajina,
                            ),
                        )
                        new_d_id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
                        pridane_count += 1
                        zona_n, chyby_n = _urci_zonu_dopytu(
                            org_detekovana, cisty_predmet, dnes_datum, stav_dopytu, body, audit
                        )
                        _zapis_notifikaciu(
                            zona=zona_n,
                            typ_udalosti="NOVÝ DOPYT",
                            titulok=f"Dopyt #{new_d_id or ''}: {org_detekovana} – {cisty_predmet}",
                            sprava=(
                                f"Nová požiadavka od {sender} ({krajina}/{mena}). "
                                + (f"Treba doplniť: {', '.join(chyby_n)}." if chyby_n else "Základné údaje sú prítomné.")
                            ),
                            dopyt_id=new_d_id,
                            poslat_externu=(zona_n == "ČERVENÁ"),
                        )

            conn.commit()

        return (
            f"✅ Schránka skontrolovaná. Nové dopyty: {pridane_count} | "
            f"Aktualizované vlákna: {aktualizovane_count} | Výnimky na posúdenie: {vynimky_count}"
        )

    except Exception as e:
        return f"❌ Chyba pri komunikácii: {e}"
    finally:
        if mail is not None:
            try:
                mail.logout()
            except Exception:
                pass


def _24_7_cyklus_krok() -> None:
    """Jeden autonómny cyklus na pozadí (každé 2 hodiny štandardne)."""
    global _LAST_AUTO_CHECK_TS
    _LAST_AUTO_CHECK_TS = time.time()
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
        raw_sec = interval_sekundy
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
    validator = EtienAsistentValidator()

    if "vybrany_dopyt_id" not in st.session_state:
        st.session_state["vybrany_dopyt_id"] = None

    st.markdown(
        """
        <div class="neuro-banner">
            <h2 style="color: #ffffff !important; margin-bottom: 0.5rem; font-size: 1.8rem;">📥 24/7 Sondár, Zóny Semafora & Notifikácie Dopytov</h2>
            <p style="color: #e2e8f0 !important; font-size: 1.05rem; margin-bottom: 0.4rem;">
                🟠 Doplniť chýbajúce → automaticky 🟡 Doladenie & návrhy (vrátane celého dňa) → 🟢 Komplet spracované + zápis do kalendára • 🔴 Reálna kríza / pravidlo.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 1. Panel notifikácií s preklikom na konkrétny dopyt
    neprecitane = _nacitaj_notifikacie(len_neprecitane=True, limit=15)
    with st.expander(f"🔔 Notifikácie ({len(neprecitane)} neprečítaných)", expanded=len(neprecitane) > 0):
        if not neprecitane:
            st.caption("Žiadne nové neprečítané notifikácie – pokojný režim.")
        else:
            _, c_n2 = st.columns([4, 1])
            with c_n2:
                if st.button("✓ Všetky vybavené", key="btn_notif_all_read", use_container_width=True):
                    _oznac_notifikaciu_precitanu(None)
                    st.rerun()
            for nf in neprecitane:
                z_icon = {"ČERVENÁ": "🔴", "ORANŽOVÁ": "🟠", "ŽLTÁ": "🟡", "ZELENÁ": "🟢"}.get(nf["zona"], "🟡")
                nc1, nc2, nc3 = st.columns([4.5, 1.3, 0.7])
                with nc1:
                    st.markdown(f"{z_icon} **{nf['titulok']}** *({nf['vytvorene']} – {nf['typ_udalosti']})*")
                    st.caption(nf["sprava"])
                with nc2:
                    if nf["dopyt_id"]:
                        if st.button("Otvoriť dopyt", key=f"btn_notif_open_{nf['id']}", use_container_width=True):
                            st.session_state["vybrany_dopyt_id"] = int(nf["dopyt_id"])
                            _oznac_notifikaciu_precitanu(nf["id"])
                            st.rerun()
                with nc3:
                    if st.button("OK", key=f"btn_notif_ok_{nf['id']}", use_container_width=True):
                        _oznac_notifikaciu_precitanu(nf["id"])
                        st.rerun()

    col_b1, col_b2 = st.columns([2, 1])
    with col_b1:
        if st.button("🔄 Spustiť kontrolu schránky a vlákien (Sondár)", use_container_width=True, type="primary"):
            vysledok = skontrolovat_imap_schranku(validator=validator)
            if "✅" in vysledok:
                st.success(vysledok)
            else:
                st.warning(vysledok)
            st.rerun()
    with col_b2:
        st.caption("24/7 automatika: cyklus každé 2 h • okno 24 h • bez duplicít")

    st.markdown("---")
    st.markdown("### ✍️ Nový dopyt (SMS, e-mail alebo akákoľvek správa – jeden formulár)")

    kraj_volba = st.radio("Krajina / jurisdikcia:", ["🇸🇰 SR (EUR)", "🇨🇿 ČR (CZK)"], horizontal=True)
    je_cr = "ČR" in kraj_volba
    krajina = "ČR" if je_cr else "SR"
    mena = "CZK" if je_cr else "EUR"
    partner_ponuka = ["-- Vlastný / nový partner --"] + (PARTNERI_CZ if je_cr else PARTNERI_SR)

    partner_vyber = st.selectbox("Partner / organizácia:", partner_ponuka)
    hladany_partner = st.text_input(
        "Partner / odosielateľ / lokalita (pre návrh z učenia):",
        value="" if partner_vyber.startswith("--") else partner_vyber,
        placeholder="Napr. CDR Partizánske, Brno, +421... alebo názov inštitúcie",
    )

    navrh: dict[str, Any] | None = None
    if hladany_partner.strip() and hasattr(validator, "navrhni_podla_partnera"):
        try:
            res_navrh = validator.navrhni_podla_partnera(hladany_partner)
            if isinstance(res_navrh, dict) and res_navrh.get("najdeny", True):
                navrh = res_navrh
        except Exception:
            navrh = None

    if navrh:
        p_nazov = navrh.get("partner_nazov") or navrh.get("partner") or hladany_partner
        p_sluzba = navrh.get("typ_sluzby") or navrh.get("sluzba") or "Supervízia"
        p_hod = navrh.get("avg_hodiny") or navrh.get("hodiny") or 6.0
        p_kraj = navrh.get("krajina") or krajina
        st.info(
            f"🧠 **Návrh podľa partnera (`{p_nazov}`)** [{navrh.get('zdroj', 'pamäť')}]: "
            f"Služba **{p_sluzba}**, odhad **{p_hod} h**, krajina **{p_kraj}**."
        )

    default_hod = _num((navrh or {}).get("avg_hodiny") or (navrh or {}).get("hodiny"), 6.0)
    if default_hod <= 0:
        default_hod = 6.0
    default_km = _num((navrh or {}).get("km"), 80.0)
    default_odmena = default_hod * (1250.0 if je_cr else 50.0)

    c1, c2, c3, c4 = st.columns(4)
    sluzba = c1.selectbox(
        "Typ služby:",
        [
            "Supervízia",
            "Vzdelávanie / Kurz",
            "Krízová intervencia",
            "Konzultácia / Koučing",
        ],
    )
    datum_str = c2.text_input("Dátum akcie (RRRR-MM-DD):", value=dt.datetime.now().strftime("%Y-%m-%d"))
    cas_akcie_str = c3.text_input("Čas začiatku (HH:MM):", value="09:00")
    hodiny_in = c4.text_input("Hodiny služby:", value=f"{default_hod:.1f}")

    c5, c6, c7, c8 = st.columns(4)
    odmena_in = c5.text_input(f"Odmena ({mena}):", value=f"{default_odmena:.2f}")
    cas_cesta_in = c6.text_input("Čas na ceste (h):", value="1.5")
    km_in = c7.text_input("Kilometre (km):", value=f"{default_km:.1f}")
    ubytovanie_in = c8.text_input(f"Ubytovanie ({mena}):", value="0.0")

    predmet_vlakna = st.text_input("Názov vlákna / téma:", placeholder="Napr. Dohoda supervízie")
    sprava_text = st.text_area(
        "Text správy / požiadavky (SMS, e-mail alebo poznámka):",
        height=90,
        placeholder="Sem vlož alebo napíš text správy bez ohľadu na to, či je to SMS alebo e-mail...",
    )

    hodiny = max(0.5, _num(hodiny_in, default_hod))
    odmena = max(0.0, _num(odmena_in, default_odmena))
    cas_cesta_h = max(0.0, _num(cas_cesta_in, 1.5))
    km = max(0.0, _num(km_in, default_km))
    ubytovanie = max(0.0, _num(ubytovanie_in, 0.0))
    dt_obj = _to_date(datum_str)

    audit: dict[str, Any] = {}
    if hasattr(validator, "audit_request"):
        try:
            audit = validator.audit_request(
                f"{hladany_partner} {predmet_vlakna} {sprava_text}",
                hodiny,
                dt_obj,
                sluzba,
                krajina,
            ) or {}
        except Exception:
            audit = {}

    zona_form, chybajuce_polia = _urci_zonu_dopytu(
        partner_text=hladany_partner,
        sluzba_text=sluzba,
        datum_akcie_str=datum_str,
        stav_text="VYJEDNÁVANIE",
        text_spravy=sprava_text,
        audit=audit,
    )

    if zona_form == "ORANŽOVÁ":
        st.warning(
            f"🟠 **Oranžová zóna (chýba údaj):** Doplňte **{', '.join(chybajuce_polia)}** – po doplnení systém automaticky prejde do žltej zóny."
        )
    elif zona_form == "ČERVENÁ":
        st.error("🔴 **Červená zóna:** Zistená kríza / akútny zásah alebo porušenie pravidla – vyžaduje vašu pozornosť / výnimku.")
    else:
        st.info("🟡 **Žltá zóna (doladenie & návrhy):** Základné údaje sú doplnené; skontrolujte návrhy a potvrďte posun do zelenej.")

    for w in audit.get("warnings", []):
        st.warning(w)

    for sp in audit.get("spajanie_navrhy", audit.get("spojenia", [])):
        st.caption(f"🔗 Nadväzujúca cesta / poznámka: {sp}")

    df_all = _nacitaj_dopyty_df()
    ine_v_den = _celodenny_kontext(df_all, datum_str)
    if ine_v_den:
        st.caption(f"📅 Iné položky v deň `{datum_str[:10]}`: {' | '.join(ine_v_den)}")

    if st.button("💾 Uložiť dopyt do čakárne", type="primary", use_container_width=True):
        teraz_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        celkova_suma = odmena + ubytovanie
        stav_pri_ulozeni = "VÝNIMKA – NA SCHVÁLENIE" if zona_form == "ČERVENÁ" else "VYJEDNÁVANIE"
        try:
            with get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """
                    INSERT INTO dopyty (
                        thread_subject, datum_vytvorenia, datum_akcie, odosielatel,
                        predmet, text, stav, org, miesto, sluzby,
                        celkova_suma, hodiny, mena, krajina, km, poznamka
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        predmet_vlakna.strip() or sluzba,
                        teraz_str,
                        datum_str.strip()[:10],
                        hladany_partner.strip() or "Manuálny vstup",
                        predmet_vlakna.strip() or sluzba,
                        sprava_text.strip(),
                        stav_pri_ulozeni,
                        hladany_partner.strip() or "Neznáma organizácia",
                        hladany_partner.strip() or "Neznáma organizácia",
                        f"{sluzba} ({cas_akcie_str.strip() or '09:00'})",
                        celkova_suma,
                        hodiny,
                        mena,
                        krajina,
                        km,
                        f"Zóna: {zona_form} | Cesta: {cas_cesta_h:.1f} h | Začiatok: {cas_akcie_str.strip() or '09:00'}",
                    ),
                )
                new_id = int(cur.lastrowid) if cur.lastrowid is not None else None
                conn.commit()

            if hladany_partner.strip() and hasattr(validator, "ucis_sa_z_interakcie"):
                try:
                    validator.ucis_sa_z_interakcie(
                        hladany_partner.strip(),
                        hladany_partner.strip(),
                        sluzba,
                        hodiny,
                        krajina,
                    )
                except Exception:
                    pass

            _zapis_notifikaciu(
                zona=zona_form,
                typ_udalosti="NOVÝ DOPYT",
                titulok=f"Dopyt #{new_id or ''}: {hladany_partner.strip() or 'Nová položka'}",
                sprava=(
                    f"Uložené v zóne {zona_form}."
                    + (f" Chýba: {', '.join(chybajuce_polia)}." if chybajuce_polia else " Pripravené na doladenie.")
                ),
                dopyt_id=new_id,
                poslat_externu=(zona_form == "ČERVENÁ"),
            )
            st.session_state["vybrany_dopyt_id"] = new_id
            st.success(f"✅ Dopyt #{new_id} bol uložený v zóne **{zona_form}**.")
            st.rerun()
        except Exception as exc:
            st.error(f"❌ Nepodarilo sa uložiť dopyt: {exc}")

    # 2. Prehľad a spracovanie konkrétneho dopytu po prekliku z notifikácie alebo výbere zo zoznamu
    st.markdown("---")
    st.markdown("### 📋 Prehľad dopytov a spracovanie vybranej položky")

    df_dopyty = _nacitaj_dopyty_df()
    if df_dopyty.empty:
        st.info("Zatiaľ nie sú zaevidované žiadne dopyty.")
        return

    st.dataframe(df_dopyty, use_container_width=True)

    dopyt_ids = [int(_num(x, 0)) for x in df_dopyty["id"].tolist() if _num(x, 0) > 0]
    if not dopyt_ids:
        return

    predvolene_id = st.session_state.get("vybrany_dopyt_id")
    default_idx = dopyt_ids.index(predvolene_id) if predvolene_id in dopyt_ids else 0

    vybrany_id = st.selectbox(
        "Vyber dopyt na spracovanie (otvorí sa aj po kliknutí na notifikáciu):",
        options=dopyt_ids,
        index=default_idx,
        format_func=lambda did: (
            f"#{did} | {str(df_dopyty.loc[df_dopyty['id'] == did, 'org'].iloc[0] or 'Bez org')} | "
            f"{str(df_dopyty.loc[df_dopyty['id'] == did, 'datum_akcie'].iloc[0] or '')} | "
            f"{str(df_dopyty.loc[df_dopyty['id'] == did, 'stav'].iloc[0] or '')}"
        ),
    )
    st.session_state["vybrany_dopyt_id"] = vybrany_id

    row_sel = df_dopyty.loc[df_dopyty["id"] == vybrany_id].iloc[0]
    cur_org = str(row_sel.get("org") or row_sel.get("miesto") or "")
    cur_sluzba = str(row_sel.get("sluzby") or row_sel.get("predmet") or "")
    cur_datum = str(row_sel.get("datum_akcie") or dt.datetime.now().strftime("%Y-%m-%d"))[:10]
    cur_stav = str(row_sel.get("stav") or "VYJEDNÁVANIE")
    cur_text = str(row_sel.get("text") or "")
    cur_hod = _num(row_sel.get("hodiny"), 6.0)
    cur_km = _num(row_sel.get("km"), 0.0)
    cur_suma = _num(row_sel.get("celkova_suma"), 0.0)
    cur_mena = str(row_sel.get("mena") or "EUR")
    cur_kraj = str(row_sel.get("krajina") or "SR")
    cur_pozn = str(row_sel.get("poznamka") or "")

    zona_item, chyby_item = _urci_zonu_dopytu(cur_org, cur_sluzba, cur_datum, cur_stav, cur_text)
    st.markdown(f"**Aktuálna zóna dopytu #{vybrany_id}:** `{zona_item}` • **Stav:** `{cur_stav}`")

    if zona_item == "ORANŽOVÁ" and chyby_item:
        st.warning(f"🟠 Chýba doplniť: **{', '.join(chyby_item)}**. Po doplnení sa automaticky posunie do **ŽLTEJ** zóny.")
    elif zona_item == "ŽLTÁ":
        st.info("🟡 Údaje sú doplnené – skontrolujte návrh, prípadný vplyv na celý deň a potvrďte posun do **ZELENEJ** zóny.")
    elif zona_item == "ČERVENÁ":
        st.error("🔴 Vyžaduje vaše rozhodnutie (kríza / výnimka / pravidlo).")
    else:
        st.success("🟢 Dopyt je v zelenej zóne.")

    in_den = _celodenny_kontext(df_dopyty, cur_datum, aktualne_id=vybrany_id)
    if in_den:
        st.info(
            f"📅 **Celodenný kontext ({cur_datum}):** V tento deň sú evidované aj: {', '.join(in_den)}. "
            "Zvážte zreťazenie, prehodnotenie alebo presun celého dňa."
        )

    with st.form(f"form_spracuj_dopyt_{vybrany_id}"):
        e1, e2, e3 = st.columns(3)
        u_org = e1.text_input("Organizácia / miesto", value=cur_org)
        u_sluzba = e2.text_input("Služba / téma", value=cur_sluzba)
        u_datum = e3.text_input("Dátum akcie (RRRR-MM-DD)", value=cur_datum)

        e4, e5, e6, e7 = st.columns(4)
        u_cas = e4.text_input("Čas začiatku (HH:MM)", value="09:00")
        u_hod = e5.number_input("Hodiny", min_value=0.0, value=max(0.0, cur_hod), step=0.5)
        u_km = e6.number_input("Kilometre (km)", min_value=0.0, value=max(0.0, cur_km), step=5.0)
        u_suma = e7.number_input(f"Suma ({cur_mena})", min_value=0.0, value=max(0.0, cur_suma), step=10.0)

        u_pozn = st.text_area("Poznámka / návrh / rozhodnutie o dni", value=cur_pozn, height=70)

        b_save, b_green, b_del = st.columns([1.2, 1.5, 0.8])
        ulozeny_klik = b_save.form_submit_button("💾 Uložiť úpravy (auto-zóna)")
        zelena_klik = b_green.form_submit_button("🟢 Potvrdiť ZELENÚ + Google Kalendár", type="primary")
        zmazat_klik = b_del.form_submit_button("🗑️ Zmazať")

        if zmazat_klik:
            with get_connection() as conn:
                conn.execute("DELETE FROM dopyty WHERE id = ?", (vybrany_id,))
                conn.commit()
            st.session_state["vybrany_dopyt_id"] = None
            st.success(f"Dopyt #{vybrany_id} bol odstránený.")
            st.rerun()

        if ulozeny_klik or zelena_klik:
            nova_zona, nove_chyby = _urci_zonu_dopytu(u_org, u_sluzba, u_datum, cur_stav, cur_text)
            if zelena_klik and nove_chyby:
                st.error(f"Nedá sa posunúť do ZELENEJ – ešte chýba: {', '.join(nove_chyby)}.")
            else:
                novy_stav = "SCHVÁLENÉ" if zelena_klik else ("VYJEDNÁVANIE" if nova_zona == "ŽLTÁ" else cur_stav)
                final_zona = "ZELENÁ" if zelena_klik else nova_zona
                with get_connection() as conn:
                    conn.execute(
                        """
                        UPDATE dopyty
                        SET org = ?, miesto = ?, sluzby = ?, datum_akcie = ?,
                            hodiny = ?, km = ?, celkova_suma = ?, stav = ?, poznamka = ?
                        WHERE id = ?
                        """,
                        (
                            u_org.strip(),
                            u_org.strip(),
                            u_sluzba.strip(),
                            u_datum.strip()[:10],
                            float(u_hod),
                            float(u_km),
                            float(u_suma),
                            novy_stav,
                            u_pozn.strip(),
                            vybrany_id,
                        ),
                    )
                    conn.commit()

                gcal_msg = ""
                if zelena_klik:
                    gcal_msg = _spust_zapis_do_gcal_po_zelenej(
                        dopyt_id=vybrany_id,
                        sluzba=u_sluzba.strip(),
                        organizacia=u_org.strip(),
                        miesto=u_org.strip(),
                        datum_str=u_datum.strip()[:10],
                        cas_str=u_cas.strip() or "09:00",
                        hodiny=float(u_hod),
                        cesta_h=1.5,
                        poznamka=u_pozn.strip(),
                        krajina=cur_kraj,
                    )

                _zapis_notifikaciu(
                    zona=final_zona,
                    typ_udalosti="POSUN ZÓNY" if not zelena_klik else "SCHVÁLENÉ DO KALENDÁRA",
                    titulok=f"Dopyt #{vybrany_id}: {u_org.strip() or 'Položka'} → {final_zona}",
                    sprava=(
                        f"Stav: {novy_stav}."
                        + (f" {gcal_msg}" if gcal_msg else "")
                    ),
                    dopyt_id=vybrany_id,
                    poslat_externu=(final_zona == "ČERVENÁ"),
                )
                st.success(f"✅ Dopyt #{vybrany_id} aktualizovaný ({final_zona}). {gcal_msg}")
                st.rerun()


_spusti_24_7_pozadie()

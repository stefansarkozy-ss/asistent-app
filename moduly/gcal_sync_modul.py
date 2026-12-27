# ==============================================================================
# moduly/gcal_sync_modul.py - SYNCHRONIZÁCIA S GOOGLE KALENDÁROM, VÝNIMKY & KOLÍZIE
# ==============================================================================

from __future__ import annotations

import datetime as dt
import hashlib
import os
import sqlite3
import urllib.parse
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from databaze import get_connection

try:
    from pravidla import (  # type: ignore
        _cislo as _pr_cislo,
        ako_datum as _pr_ako_datum,
        kategoria_sluzby as _pr_kategoria_sluzby,
        kod_krajiny as _pr_kod_krajiny,
        odhadni_km as _pr_odhadni_km,
        rozhodnutie_dna as _pr_rozhodnutie_dna,
    )
except Exception:
    _pr_cislo = None
    _pr_ako_datum = None
    _pr_kategoria_sluzby = None
    _pr_kod_krajiny = None
    _pr_odhadni_km = None
    _pr_rozhodnutie_dna = None

try:
    from validator import skontroluj_zaznam as _val_skontroluj_zaznam  # type: ignore
except Exception:
    _val_skontroluj_zaznam = None

try:
    from moduly import vstup_brana as _vstup_brana
except Exception:
    try:
        import vstup_brana as _vstup_brana  # type: ignore
    except Exception:
        _vstup_brana = None

try:
    from moduly import fakturacia_modul as _fakturacia_modul
except Exception:
    try:
        import fakturacia_modul as _fakturacia_modul  # type: ignore
    except Exception:
        _fakturacia_modul = None

try:
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    GCAL_LIBS_AVAILABLE = True
except Exception:
    GCAL_LIBS_AVAILABLE = False

SCOPES: list[str] = ["https://www.googleapis.com/auth/calendar"]
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHRÁNENÉ_GCAL_VAZBY_ID = frozenset({1, 3})
CHRÁNENÉ_GCAL_OKNA = (
    {"id": 1, "organizacia": "trnava", "datum_akcie": "2026-12-23"},
    {"id": 3, "organizacia": "piešťany", "datum_akcie": "2026-12-28"},
)


# Automatický / dispečerský zápis ostáva vypnutý. Ostrý zápis platí len po odsúhlasení formulára.
GCAL_OSTRY_ZAPIS_POVOLENY = False
GCAL_HITL_ZAPIS_POVOLENY = True


def gcal_zapis_povoleny(
    gcal_write_enabled: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
) -> bool:
    """Ostrý zápis len pri odsúhlasení človekom, dry_run=False a jednorazovom povolení."""
    return gcal_write_enabled is True and dry_run is False and schvalene_clovekom is True


def _je_chranene_gcal_okno(
    organizacia: Any = "",
    datum_akcie: Any = "",
    vazba_id: Any = None,
) -> bool:
    try:
        if vazba_id is not None and int(vazba_id) in CHRÁNENÉ_GCAL_VAZBY_ID:
            return True
    except (TypeError, ValueError):
        pass
    org = str(organizacia or "").strip().lower()
    datum = _normalizuj_datum_iso(str(datum_akcie or "")) if str(datum_akcie or "").strip() else ""
    for okno in CHRÁNENÉ_GCAL_OKNA:
        if datum == okno["datum_akcie"] and okno["organizacia"] in org:
            return True
    return False


def _osviez_cache_ak_existuje() -> None:
    try:
        import app as _app_mod  # type: ignore

        if hasattr(_app_mod, "osviez_dirigent_cache") and callable(_app_mod.osviez_dirigent_cache):
            _app_mod.osviez_dirigent_cache()
    except Exception:
        pass


def _get_table_columns(cur: Any, table: str) -> set[str]:
    try:
        return {r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        return set()


def _cas_na_minuty(hodnota: str, fallback: str = "09:00") -> int:
    txt = str(hodnota or fallback).strip()[:5]
    try:
        hod, minuta = txt.split(":")
        return max(0, int(hod) * 60 + int(minuta))
    except Exception:
        hod, minuta = fallback.split(":")
        return int(hod) * 60 + int(minuta)


def _minuty_na_cas(minuty: int) -> str:
    hodnota = max(0, min(23 * 60 + 59, int(minuty)))
    return f"{hodnota // 60:02d}:{hodnota % 60:02d}"


def _navrat_pre_koliziu(
    datum_str: str,
    odchod_str: str,
    zaciatok_str: str,
    koniec_str: str,
    navrat_str: str = "",
    buffer_minut: int = 15,
) -> str:
    """Kolízne okno končí návratom. Ak návrat chýba, dopočíta cestu späť a rezervu."""
    zadany = str(navrat_str or "").strip()
    if zadany:
        return zadany[:5]
    odchod_m = _cas_na_minuty(odchod_str or zaciatok_str)
    zaciatok_m = _cas_na_minuty(zaciatok_str)
    koniec_m = _cas_na_minuty(koniec_str, "15:00")
    cesta_tam = max(0, zaciatok_m - odchod_m)
    rezerva = max(0, int(buffer_minut or 0))
    return _minuty_na_cas(koniec_m + cesta_tam + rezerva)


def _normalizuj_datum_iso(datum_str: str | None) -> str:
    txt = str(datum_str or "").strip()
    if not txt:
        return dt.date.today().isoformat()
    if callable(_pr_ako_datum):
        try:
            d_obj = _pr_ako_datum(txt)
            if isinstance(d_obj, dt.date):
                return d_obj.isoformat()
        except Exception:
            pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return dt.datetime.strptime(txt[:10], fmt).date().isoformat()
        except ValueError:
            continue
    return dt.date.today().isoformat()


def _normalizuj_krajinu(krajina: str | None, kontext: str = "") -> str:
    if callable(_pr_kod_krajiny):
        try:
            kod = _pr_kod_krajiny(f"{krajina or ''} {kontext}".strip())
            if kod in ("SR", "ČR"):
                return str(kod)
        except Exception:
            pass
    raw = f"{krajina or ''} {kontext}".strip().upper()
    if any(x in raw for x in ("ČR", "CZ", "PRAHA", "BRNO", "OSTRAVA", "KČ", "CZK")):
        return "ČR"
    return "SR"


def _timezone_pre_krajinu(krajina: str | None) -> ZoneInfo:
    kod = _normalizuj_krajinu(krajina)
    if kod == "ČR":
        return ZoneInfo("Europe/Prague")
    return ZoneInfo("Europe/Bratislava")


def _parse_hhmm(cas_str: str | None, default_hod: int = 9, default_min: int = 0) -> tuple[int, int]:
    raw = str(cas_str or "").strip()
    if not raw:
        return default_hod, default_min
    try:
        parts = raw[:5].split(":")
        hod = max(0, min(23, int(parts[0])))
        min_ = max(0, min(59, int(parts[1]))) if len(parts) > 1 else 0
        return hod, min_
    except Exception:
        return default_hod, default_min


def _zostav_iso_cas(
    datum_str: str,
    cas_str: str,
    krajina: str = "SR",
    default_hod: int = 9,
    default_min: int = 0,
) -> str:
    tz = _timezone_pre_krajinu(krajina)
    d_iso = _normalizuj_datum_iso(datum_str)
    d = dt.date.fromisoformat(d_iso)
    hod, min_ = _parse_hhmm(cas_str, default_hod=default_hod, default_min=default_min)
    return dt.datetime.combine(d, dt.time(hod, min_), tzinfo=tz).isoformat()


def init_gcal_db() -> None:
    """Zabezpečí tabuľku gcal_vazby pre párovanie udalostí a ochranu pred slučkami."""
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS gcal_vazby (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_key TEXT UNIQUE,
                    gcal_event_id TEXT,
                    calendar_id TEXT DEFAULT 'primary',
                    zdroj_modul TEXT,
                    zdroj_id INTEGER,
                    organizacia TEXT,
                    sluzba TEXT,
                    datum_akcie TEXT,
                    odchod_cas TEXT,
                    zaciatok_cas TEXT,
                    koniec_cas TEXT,
                    miesto TEXT,
                    krajina TEXT DEFAULT 'SR',
                    sync_stav TEXT DEFAULT 'PRIPRAVENE',
                    aktualizovane TEXT
                )
                """
            )
            stlpce = _get_table_columns(cur, "gcal_vazby")
            for col, col_def in (
                ("gcal_event_id", "TEXT"),
                ("calendar_id", "TEXT DEFAULT 'primary'"),
                ("zdroj_modul", "TEXT"),
                ("zdroj_id", "INTEGER"),
                ("organizacia", "TEXT"),
                ("sluzba", "TEXT"),
                ("datum_akcie", "TEXT"),
                ("odchod_cas", "TEXT"),
                ("zaciatok_cas", "TEXT"),
                ("koniec_cas", "TEXT"),
                ("miesto", "TEXT"),
                ("krajina", "TEXT DEFAULT 'SR'"),
                ("sync_stav", "TEXT DEFAULT 'PRIPRAVENE'"),
                ("aktualizovane", "TEXT"),
            ):
                if col not in stlpce:
                    cur.execute(f"ALTER TABLE gcal_vazby ADD COLUMN {col} {col_def}")
            conn.commit()
    except Exception:
        pass


def _zapis_notifikaciu_gcal(
    zona: str,
    typ_udalosti: str,
    titulok: str,
    sprava: str,
    zdroj_id: int | None = None,
) -> None:
    """Zapíše notifikáciu pri dôležitých zmenách v synchronizácii s Google Kalendárom."""
    teraz_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    notif_key = hashlib.sha256(
        f"gcal|{zona}|{typ_udalosti}|{titulok}|{sprava}|{zdroj_id}".encode("utf-8")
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
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (notif_key, zdroj_id, zona, typ_udalosti, titulok, sprava, teraz_str),
            )
            conn.commit()
    except Exception:
        pass


def _najdi_subor(env_var: str, kandidati: list[str]) -> str | None:
    env_val = str(os.getenv(env_var) or "").strip()
    if env_val and os.path.exists(env_val):
        return env_val
    for rel in kandidati:
        cesta = os.path.join(BASE_DIR, rel)
        if os.path.exists(cesta):
            return cesta
        if os.path.exists(rel):
            return rel
    return None


def _ziskaj_gcal_sluzbu(allow_interactive_auth: bool = False) -> tuple[Any | None, str]:
    """Vytvorí autorizovaný klient Google Calendar API cez OAuth token/credentials alebo Service Account JSON."""
    if not GCAL_LIBS_AVAILABLE:
        return None, "Chýbajú knižnice google-api-python-client / google-auth / google-auth-oauthlib."

    sa_path = _najdi_subor(
        "ETIEN_GCAL_SERVICE_ACCOUNT_JSON",
        ["credentials/service_account.json", "service_account.json", "gcal_service_account.json"],
    )
    if sa_path:
        try:
            creds = service_account.Credentials.from_service_account_file(sa_path, scopes=SCOPES)
            return build("calendar", "v3", credentials=creds, cache_discovery=False), "Service Account OK"
        except Exception as exc:
            return None, f"Chyba Service Account: {exc}"

    token_path = _najdi_subor(
        "ETIEN_GCAL_TOKEN_JSON",
        ["credentials/token.json", "token.json", "gcal_token.json", "moduly/token.json"],
    ) or os.path.join(BASE_DIR, "token.json")
    creds_path = _najdi_subor(
        "ETIEN_GCAL_CREDENTIALS_JSON",
        ["credentials/credentials.json", "credentials.json", "moduly/credentials.json"],
    )

    creds: Credentials | None = None
    if token_path and os.path.exists(token_path):
        try:
            creds = Credentials.from_authorized_user_file(token_path, SCOPES)
        except Exception:
            creds = None

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            with open(token_path, "w", encoding="utf-8") as f:
                f.write(creds.to_json())
        except Exception:
            creds = None

    if not creds or not creds.valid:
        if allow_interactive_auth and creds_path and os.path.exists(creds_path):
            try:
                flow = InstalledAppFlow.from_client_secrets_file(creds_path, SCOPES)
                creds = flow.run_local_server(port=0)
                with open(token_path, "w", encoding="utf-8") as f:
                    f.write(creds.to_json())
            except Exception as exc:
                return None, f"OAuth prihlásenie zlyhalo: {exc}"
        else:
            return None, "Chýba platný token alebo credentials pre Google Kalendár."

    try:
        return build("calendar", "v3", credentials=creds, cache_discovery=False), "OAuth OK"
    except Exception as exc:
        return None, f"Chyba inicializácie klienta GCal: {exc}"


def vytvor_rýchly_gcal_odkaz(
    datum_str: str,
    zaciatok_str: str,
    koniec_str: str,
    sluzba: str,
    organizacia: str,
    miesto: str,
    odchod_str: str = "",
    popis: str = "",
    krajina_kod: str = "SR",
) -> str:
    """Vytvorí rýchly odkaz na pridanie udalosti do webového Google Kalendára."""
    krajina_norm = _normalizuj_krajinu(krajina_kod, f"{organizacia} {miesto}")
    start_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_str, zaciatok_str, krajina=krajina_norm))
    end_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_str, koniec_str, krajina=krajina_norm))
    if end_dt <= start_dt:
        end_dt = start_dt + dt.timedelta(hours=4)

    fmt = "%Y%m%dT%H%M%SZ"
    dates_param = f"{start_dt.astimezone(dt.timezone.utc).strftime(fmt)}/{end_dt.astimezone(dt.timezone.utc).strftime(fmt)}"
    title = f"{sluzba} – {organizacia}".strip(" –")
    details_parts = [p for p in [popis, f"Odchod: {odchod_str}" if odchod_str else ""] if p]
    params = {
        "action": "TEMPLATE",
        "text": title,
        "dates": dates_param,
        "location": miesto or organizacia,
        "details": "\n".join(details_parts),
    }
    return f"https://calendar.google.com/calendar/render?{urllib.parse.urlencode(params)}"


vytvor_rychly_gcal_odkaz = vytvor_rýchly_gcal_odkaz


def _uloz_alebo_aktualizuj_vazbu(
    dedup_key: str,
    gcal_event_id: str,
    calendar_id: str,
    zdroj_modul: str,
    zdroj_id: int | None,
    organizacia: str,
    sluzba: str,
    datum_akcie: str,
    odchod_cas: str,
    zaciatok_cas: str,
    koniec_cas: str,
    miesto: str,
    krajina: str,
    sync_stav: str,
) -> None:
    init_gcal_db()
    teraz_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    krajina_norm = _normalizuj_krajinu(krajina, f"{organizacia} {miesto}")
    if _je_chranene_gcal_okno(organizacia, datum_akcie):
        return
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            existujuce = cur.execute(
                "SELECT id, organizacia, datum_akcie FROM gcal_vazby WHERE dedup_key = ? LIMIT 1",
                (dedup_key,),
            ).fetchone()
            if existujuce and _je_chranene_gcal_okno(existujuce[1], existujuce[2], existujuce[0]):
                return
            cur.execute(
                """
                INSERT INTO gcal_vazby (
                    dedup_key, gcal_event_id, calendar_id, zdroj_modul, zdroj_id,
                    organizacia, sluzba, datum_akcie, odchod_cas, zaciatok_cas,
                    koniec_cas, miesto, krajina, sync_stav, aktualizovane
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dedup_key) DO UPDATE SET
                    gcal_event_id = CASE
                        WHEN excluded.gcal_event_id != '' THEN excluded.gcal_event_id
                        ELSE gcal_vazby.gcal_event_id
                    END,
                    calendar_id = excluded.calendar_id,
                    organizacia = excluded.organizacia,
                    sluzba = excluded.sluzba,
                    datum_akcie = excluded.datum_akcie,
                    odchod_cas = excluded.odchod_cas,
                    zaciatok_cas = excluded.zaciatok_cas,
                    koniec_cas = excluded.koniec_cas,
                    miesto = excluded.miesto,
                    krajina = excluded.krajina,
                    sync_stav = excluded.sync_stav,
                    aktualizovane = excluded.aktualizovane
                """,
                (
                    dedup_key,
                    gcal_event_id,
                    calendar_id,
                    zdroj_modul,
                    zdroj_id,
                    organizacia,
                    sluzba,
                    _normalizuj_datum_iso(datum_akcie),
                    odchod_cas,
                    zaciatok_cas,
                    koniec_cas,
                    miesto,
                    krajina_norm,
                    sync_stav,
                    teraz_str,
                ),
            )
            conn.commit()
    except Exception:
        pass


def skontroluj_kolizie_v_kalendari(
    datum_str: str,
    zaciatok_str: str,
    koniec_str: str,
    krajina_kod: str = "SR",
    buffer_minut: int = 30,
    dry_run: bool = False,
    vynechaj_zdroj_id: int | None = None,
    vynechaj_event_id: str = "",
) -> dict[str, Any]:
    """Skontroluje časový prekryv. Lokálna DB a Google Kalendár ostávajú oddelené."""
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    krajina_norm = _normalizuj_krajinu(krajina_kod)
    tz = _timezone_pre_krajinu(krajina_norm)
    d_iso = _normalizuj_datum_iso(datum_str)

    start_iso = _zostav_iso_cas(d_iso, zaciatok_str, krajina=krajina_norm, default_hod=9, default_min=0)
    end_iso = _zostav_iso_cas(d_iso, koniec_str, krajina=krajina_norm, default_hod=15, default_min=0)
    req_start = dt.datetime.fromisoformat(start_iso).astimezone(tz) - dt.timedelta(minutes=max(0, int(buffer_minut)))
    req_end = dt.datetime.fromisoformat(end_iso).astimezone(tz) + dt.timedelta(minutes=max(0, int(buffer_minut)))

    kolizie: list[dict[str, str]] = []
    service = None
    gcal_nacitany = False
    if dry_run is not True:
        service, _ = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
        gcal_nacitany = service is not None
    if service is not None:
        try:
            day_start = dt.datetime.combine(req_start.date(), dt.time(0, 0), tzinfo=tz).isoformat()
            day_end = dt.datetime.combine(req_start.date(), dt.time(23, 59, 59), tzinfo=tz).isoformat()
            items = (
                service.events()
                .list(calendarId=calendar_id, timeMin=day_start, timeMax=day_end, singleEvents=True)
                .execute()
                .get("items")
                or []
            )
            for ev in items:
                if not isinstance(ev, dict) or ev.get("status") == "cancelled":
                    continue
                if vynechaj_event_id and str(ev.get("id") or "").strip() == str(vynechaj_event_id).strip():
                    continue
                s_raw = str((ev.get("start") or {}).get("dateTime") or "")
                e_raw = str((ev.get("end") or {}).get("dateTime") or "")
                if not s_raw or not e_raw:
                    continue
                try:
                    ev_s = dt.datetime.fromisoformat(s_raw).astimezone(tz)
                    ev_e = dt.datetime.fromisoformat(e_raw).astimezone(tz)
                    if ev_s < req_end and ev_e > req_start:
                        kolizie.append(
                            {
                                "zdroj": "Google Kalendár",
                                "nazov": str(ev.get("summary") or "Udalosť"),
                                "od": ev_s.strftime("%H:%M"),
                                "do": ev_e.strftime("%H:%M"),
                            }
                        )
                except Exception:
                    continue
        except Exception:
            pass

    try:
        with get_connection() as conn:
            cur = conn.cursor()
            rows = cur.execute(
                """
                SELECT organizacia, sluzba, odchod_cas, zaciatok_cas, koniec_cas, gcal_event_id, sync_stav, zdroj_id
                FROM gcal_vazby
                WHERE datum_akcie = ?
                  AND sync_stav IN ('SYNCHRONIZOVANE', 'CAKA_NA_PRIHLASENIE', 'PRIPRAVENE', 'UNVERIFIED_NO_GCAL', 'KOLIZIA_KALENDARA')
                """,
                (d_iso,),
            ).fetchall()
            for org_v, sluz_v, odch_v, zac_v, kon_v, event_v, stav_v, zdroj_v in rows:
                if vynechaj_zdroj_id is not None:
                    try:
                        if int(zdroj_v) == int(vynechaj_zdroj_id):
                            continue
                    except (TypeError, ValueError):
                        pass
                if vynechaj_event_id and str(event_v or "").strip() == str(vynechaj_event_id).strip():
                    continue
                od_c = str(odch_v or zac_v or "09:00")[:5]
                do_c = str(kon_v or "11:00")[:5]
                try:
                    v_s = dt.datetime.fromisoformat(
                        _zostav_iso_cas(d_iso, od_c, krajina=krajina_norm)
                    ).astimezone(tz)
                    v_e = dt.datetime.fromisoformat(
                        _zostav_iso_cas(d_iso, do_c, krajina=krajina_norm)
                    ).astimezone(tz)
                    if v_s < req_end and v_e > req_start:
                        event_id = str(event_v or "").strip()
                        stav = str(stav_v or "").strip()
                        lokalna_caka = (not event_id) or stav in {
                            "CAKA_NA_PRIHLASENIE",
                            "UNVERIFIED_NO_GCAL",
                            "PRIPRAVENE",
                            "KOLIZIA_KALENDARA",
                        }
                        kolizie.append(
                            {
                                "zdroj": "Lokálna DB (gcal_vazby)",
                                "nazov": f"{sluz_v or 'Výjazd'} – {org_v or ''}".strip(" –"),
                                "od": v_s.strftime("%H:%M"),
                                "do": v_e.strftime("%H:%M"),
                                "sync_stav": stav,
                                "gcal_event_id": event_id,
                                "lokalna_caka": lokalna_caka,
                            }
                        )
                except Exception:
                    continue
    except Exception:
        pass

    gcal_kolizie = [k for k in kolizie if str(k.get("zdroj") or "") == "Google Kalendár"]
    lokalne_kolizie = [k for k in kolizie if str(k.get("zdroj") or "") != "Google Kalendár"]
    if dry_run is True or not gcal_nacitany:
        gcal_kolizie = []
    return {
        "ma_koliziu": len(gcal_kolizie) > 0,
        "ma_koliziu_gcal": len(gcal_kolizie) > 0,
        "ma_koliziu_db": len(lokalne_kolizie) > 0,
        "pocet": len(gcal_kolizie) + len(lokalne_kolizie),
        "kolizie": gcal_kolizie + lokalne_kolizie,
        "gcal_kolizie": gcal_kolizie,
        "lokalne_kolizie": lokalne_kolizie,
        "gcal_dostupny": gcal_nacitany,
        "gcal_prazdny": bool(gcal_nacitany and not gcal_kolizie),
        "dry_run": dry_run is True,
    }


def _hhmm_na_minuty(cas_str: str | None, fallback: int) -> int:
    hod, minuta = _parse_hhmm(cas_str, default_hod=fallback // 60, default_min=fallback % 60)
    return hod * 60 + minuta


def _okna_sa_prekryvaju(od_a: int, do_a: int, od_b: int, do_b: int) -> bool:
    if do_a <= od_a:
        do_a = od_a + 1
    if do_b <= od_b:
        do_b = od_b + 1
    return od_a < do_b and od_b < do_a


def _lokalne_diagnostiky_terminu(
    datum_iso: str,
    zaciatok_min: int,
    koniec_min: int,
) -> list[str]:
    """Read-only zoznam interných záznamov. Nie je to tvrdé prekrytie termínu."""
    riadky: list[str] = []
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            tabulky = {
                str(r[0])
                for r in cur.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            if "dopyty" in tabulky:
                stlpce = {str(r[1]) for r in cur.execute("PRAGMA table_info(dopyty)").fetchall()}
                cas_od = "odchod" if "odchod" in stlpce else ("cas" if "cas" in stlpce else None)
                select_cas = f", {cas_od}" if cas_od else ""
                for row in cur.execute(
                    f"SELECT id, miesto, sluzby{select_cas} FROM dopyty WHERE datum_akcie = ? ORDER BY id DESC LIMIT 20",
                    (datum_iso,),
                ).fetchall():
                    cas_txt = str(row[3] or "").strip()[:5] if cas_od else ""
                    if cas_txt:
                        od_m = _hhmm_na_minuty(cas_txt, zaciatok_min)
                        if not _okna_sa_prekryvaju(zaciatok_min, koniec_min, od_m, od_m + 60):
                            continue
                    popis_casu = f", {cas_txt}" if cas_txt else ""
                    riadky.append(
                        f"Diagnostika dopyt #{row[0]}: {row[2] or 'dopyt'} · {row[1] or '—'}{popis_casu}."
                    )
            if "kniha_jazd" in tabulky:
                stlpce = {str(r[1]) for r in cur.execute("PRAGMA table_info(kniha_jazd)").fetchall()}
                od_col = "odchod_cas" if "odchod_cas" in stlpce else None
                do_col = "prichod_cas" if "prichod_cas" in stlpce else None
                ciel_col = "ciel" if "ciel" in stlpce else None
                if od_col and do_col and ciel_col:
                    for row in cur.execute(
                        f"SELECT id, {ciel_col}, {od_col}, {do_col} FROM kniha_jazd WHERE datum_jazdy = ? ORDER BY id DESC LIMIT 20",
                        (datum_iso,),
                    ).fetchall():
                        od_txt = str(row[2] or "").strip()[:5]
                        do_txt = str(row[3] or "").strip()[:5]
                        if od_txt and do_txt:
                            od_m = _hhmm_na_minuty(od_txt, zaciatok_min)
                            do_m = _hhmm_na_minuty(do_txt, koniec_min)
                            if not _okna_sa_prekryvaju(zaciatok_min, koniec_min, od_m, do_m):
                                continue
                            riadky.append(
                                f"Diagnostika kniha jázd #{row[0]}: {row[1] or '—'} · {od_txt}–{do_txt}."
                            )
                        else:
                            riadky.append(f"Diagnostika kniha jázd #{row[0]}: {row[1] or '—'} · rovnaký deň.")
            if "vnutorne_faktury" in tabulky and "dopyty" in tabulky:
                for row in cur.execute(
                    """
                    SELECT f.id, f.odberatel, f.stav_podkladu
                    FROM vnutorne_faktury f
                    JOIN dopyty d ON d.id = f.dopyt_id
                    WHERE d.datum_akcie = ?
                      AND upper(COALESCE(f.stav_podkladu, '')) LIKE '%DRAFT%'
                    ORDER BY f.id DESC
                    LIMIT 10
                    """,
                    (datum_iso,),
                ).fetchall():
                    riadky.append(
                        f"Diagnostika koncept FA #{row[0]}: {row[1] or '—'} · {row[2] or 'DRAFT'}."
                    )
    except Exception:
        return riadky
    return riadky


def over_prekrytie_gcal_readonly(
    datum_str: str,
    zaciatok_str: str,
    koniec_str: str,
    krajina_kod: str = "SR",
) -> dict[str, Any]:
    """Read-only kontrola okna v Google Kalendári. Do kalendára ani do schémy nezapisuje."""
    vysledok: dict[str, Any] = {
        "gcal_dostupny": False,
        "gcal_kolizie": [],
        "lokalne_diagnostiky": [],
        "dovod": "",
    }
    try:
        krajina_norm = _normalizuj_krajinu(krajina_kod)
        tz = _timezone_pre_krajinu(krajina_norm)
        d_iso = _normalizuj_datum_iso(datum_str)
        zaciatok_min = _hhmm_na_minuty(zaciatok_str, 9 * 60)
        koniec_min = _hhmm_na_minuty(koniec_str, 15 * 60)
        if koniec_min <= zaciatok_min:
            koniec_min = zaciatok_min + 60
        vysledok["lokalne_diagnostiky"] = _lokalne_diagnostiky_terminu(d_iso, zaciatok_min, koniec_min)

        service, dovod_sluzby = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
        if service is None:
            vysledok["dovod"] = "Google Kalendár sa nepodarilo overiť. Chýba token alebo kalendár nie je dostupný."
            _ = dovod_sluzby
            return vysledok

        calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
        den = dt.date.fromisoformat(d_iso)
        day_start = dt.datetime.combine(den, dt.time(0, 0), tzinfo=tz).isoformat()
        day_end = dt.datetime.combine(den, dt.time(23, 59, 59), tzinfo=tz).isoformat()
        items = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=day_start,
                timeMax=day_end,
                singleEvents=True,
            )
            .execute()
            .get("items")
            or []
        )
        kolizie: list[dict[str, str]] = []
        for ev in items:
            if not isinstance(ev, dict) or ev.get("status") == "cancelled":
                continue
            start = ev.get("start") if isinstance(ev.get("start"), dict) else {}
            end = ev.get("end") if isinstance(ev.get("end"), dict) else {}
            nazov = str(ev.get("summary") or "Udalosť").strip() or "Udalosť"
            s_raw = str(start.get("dateTime") or "")
            e_raw = str(end.get("dateTime") or "")
            if s_raw and e_raw:
                try:
                    ev_s = dt.datetime.fromisoformat(s_raw.replace("Z", "+00:00")).astimezone(tz)
                    ev_e = dt.datetime.fromisoformat(e_raw.replace("Z", "+00:00")).astimezone(tz)
                except Exception:
                    continue
                od_m = ev_s.hour * 60 + ev_s.minute
                do_m = ev_e.hour * 60 + ev_e.minute
                if ev_e.date() > ev_s.date():
                    do_m = 24 * 60
                if not _okna_sa_prekryvaju(zaciatok_min, koniec_min, od_m, do_m):
                    continue
                kolizie.append(
                    {
                        "zdroj": "Google Kalendár",
                        "nazov": nazov,
                        "od": ev_s.strftime("%H:%M"),
                        "do": ev_e.strftime("%H:%M"),
                    }
                )
                continue
            den_udalosti = str(start.get("date") or "")
            if den_udalosti == d_iso:
                kolizie.append(
                    {
                        "zdroj": "Google Kalendár",
                        "nazov": nazov,
                        "od": "celý deň",
                        "do": "",
                    }
                )
        vysledok["gcal_dostupny"] = True
        vysledok["gcal_kolizie"] = kolizie
        return vysledok
    except Exception:
        vysledok["gcal_dostupny"] = False
        vysledok["dovod"] = "Google Kalendár sa nepodarilo overiť."
        return vysledok


def _vyhodnot_kalendarove_pravidla(
    datum_str: str,
    zaciatok_str: str,
    koniec_str: str,
    odchod_str: str,
    sluzba: str,
    popis: str,
    krajina_kod: str,
    miesto: str = "",
) -> dict[str, Any]:
    """Vyhodnotí pravidlá dňa (Home Office pondelok/piatok, víkendy), strop 10 h, presuny a validátor."""
    dovody: list[str] = []
    odporucania: list[str] = []
    vyzaduje_vynimku = False

    d_iso = _normalizuj_datum_iso(datum_str)
    d = dt.date.fromisoformat(d_iso)
    weekday = d.weekday()
    krajina_norm = _normalizuj_krajinu(krajina_kod, f"{miesto} {popis}")
    tz = _timezone_pre_krajinu(krajina_norm)

    start_dt = dt.datetime.fromisoformat(_zostav_iso_cas(d_iso, zaciatok_str, krajina=krajina_norm)).astimezone(tz)
    end_dt = dt.datetime.fromisoformat(_zostav_iso_cas(d_iso, koniec_str, krajina=krajina_norm)).astimezone(tz)
    if end_dt <= start_dt:
        end_dt = start_dt + dt.timedelta(hours=4)

    dep_dt = dt.datetime.fromisoformat(
        _zostav_iso_cas(d_iso, odchod_str or zaciatok_str, krajina=krajina_norm)
    ).astimezone(tz)

    spojeny_text = f"{sluzba} {popis} {miesto}".lower()
    ma_presun_alebo_ubyt = (dep_dt < start_dt) or any(
        k in spojeny_text for k in ("presun", "cesta", "km", "ubyt", "hotel", "nocľah", "noclah")
    )

    if callable(_pr_rozhodnutie_dna):
        vyzaduje_vynimku = bool(_pr_rozhodnutie_dna(d).get("vyzaduje_vynimku"))
    else:
        vyzaduje_vynimku = weekday >= 4
    if weekday in (0, 4) and ma_presun_alebo_ubyt:
        den_nazov = "Pondelok" if weekday == 0 else "Piatok"
        dovody.append(f"{den_nazov}: presun alebo ubytovanie je informácia, nie zákaz zápisu.")

    if weekday in (5, 6):
        dovody.append("Víkend: čas a práca sú informačný radar. Kalendár čaká na schválenie, zápis nie je zakázaný.")

    trvanie_h = max(0.0, (end_dt - start_dt).total_seconds() / 3600.0)
    celkove_okno_h = max(trvanie_h, (end_dt - min(dep_dt, start_dt)).total_seconds() / 3600.0)
    if trvanie_h > 10.0 or celkove_okno_h > 10.0:
        dovody.append(f"Prekročený denný strop 10 hodín (trvanie {trvanie_h:.1f} h, okno s odchodom {celkove_okno_h:.1f} h).")
        odporucania.append("Rozdeľte blok na viac dní alebo skráťte aktívne okno pod 10 hodín.")

    if dep_dt < start_dt:
        presun_h = (start_dt - dep_dt).total_seconds() / 3600.0
        if presun_h >= 4.0:
            odporucania.append(f"Presun trvá približne {presun_h:.1f} h – zvážte zreťazenie trás alebo ubytovanie.")

    if callable(_val_skontroluj_zaznam):
        try:
            km_odhad = float(_pr_odhadni_km(miesto)) if (callable(_pr_odhadni_km) and miesto) else 0.0
            audit = _val_skontroluj_zaznam(
                {
                    "partner": miesto,
                    "miesto": miesto,
                    "sluzby": sluzba,
                    "datum_akcie": d_iso,
                    "hodiny": round(trvanie_h, 2),
                    "km": km_odhad,
                    "krajina": krajina_norm,
                    "mena": "CZK" if krajina_norm == "ČR" else "EUR",
                }
            )
            if isinstance(audit, dict):
                for w in audit.get("warnings") or []:
                    w_txt = str(w).strip()
                    if w_txt and w_txt not in dovody:
                        dovody.append(w_txt)
        except Exception:
            pass

    return {
        "vyzaduje_vynimku": vyzaduje_vynimku,
        "dovody": dovody,
        "odporucania": odporucania,
    }


def _odosli_udalost_do_google_kalendara(
    zdroj_modul: str,
    zdroj_id: int | None,
    sluzba: str,
    organizacia: str,
    miesto: str,
    datum_str: str,
    zaciatok_str: str,
    koniec_str: str,
    odchod_str: str,
    popis: str,
    krajina_kod: str,
    gcal_write_enabled: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
) -> dict[str, Any]:
    """Zapíše alebo aktualizuje udalosť v Google Kalendári a uloží väzbu v gcal_vazby."""
    if not gcal_zapis_povoleny(gcal_write_enabled, dry_run, schvalene_clovekom):
        return {
            "ok": False,
            "blocked": True,
            "status": "DRY_RUN",
            "zapisane_do_kalendara": False,
            "message": "Zápis do Google Kalendára je vypnutý (DRY-RUN / bez jednorazového povolenia).",
        }
    if _je_chranene_gcal_okno(organizacia or miesto, datum_str):
        return {
            "ok": False,
            "blocked": True,
            "status": "CHRÁNENÁ_VÄZBA",
            "zapisane_do_kalendara": False,
            "message": "Chránené väzby id 1 a id 3 sa automaticky neodosielajú ani neprepisujú.",
        }
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    org_clean = str(organizacia or miesto or "Partner").strip()
    sluzba_clean = str(sluzba or "Služba").strip()
    miesto_clean = str(miesto or org_clean).strip()
    datum_clean = _normalizuj_datum_iso(datum_str)
    zac_clean = str(zaciatok_str or "09:00").strip()
    kon_clean = str(koniec_str or "15:00").strip()
    odch_clean = str(odchod_str or zac_clean).strip()
    krajina_norm = _normalizuj_krajinu(krajina_kod, f"{org_clean} {miesto_clean}")

    dedup_key = hashlib.sha256(
        f"{zdroj_modul}|{zdroj_id}|{datum_clean}|{zac_clean}|{org_clean}|{sluzba_clean}".encode("utf-8")
    ).hexdigest()[:24]

    gcal_url = vytvor_rýchly_gcal_odkaz(
        datum_str=datum_clean,
        zaciatok_str=zac_clean,
        koniec_str=kon_clean,
        sluzba=sluzba_clean,
        organizacia=org_clean,
        miesto=miesto_clean,
        odchod_str=odch_clean,
        popis=popis,
        krajina_kod=krajina_norm,
    )

    service, status_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
    if service is None:
        _uloz_alebo_aktualizuj_vazbu(
            dedup_key=dedup_key,
            gcal_event_id="",
            calendar_id=calendar_id,
            zdroj_modul=zdroj_modul,
            zdroj_id=zdroj_id,
            organizacia=org_clean,
            sluzba=sluzba_clean,
            datum_akcie=datum_clean,
            odchod_cas=odch_clean,
            zaciatok_cas=zac_clean,
            koniec_cas=kon_clean,
            miesto=miesto_clean,
            krajina=krajina_norm,
            sync_stav="CAKA_NA_PRIHLASENIE",
        )
        return {
            "ok": False,
            "blocked": False,
            "status": "CAKA_NA_PRIHLASENIE",
            "dedup_key": dedup_key,
            "url": gcal_url,
            "message": f"Udalosť je uložená na neskoršiu synchronizáciu ({status_msg}).",
        }

    tz = _timezone_pre_krajinu(krajina_norm)
    start_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_clean, zac_clean, krajina=krajina_norm)).astimezone(tz)
    end_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_clean, kon_clean, krajina=krajina_norm)).astimezone(tz)
    if end_dt <= start_dt:
        end_dt = start_dt + dt.timedelta(hours=4)

    popis_lines = [p for p in [popis, f"Odchod: {odch_clean}" if odch_clean else "", f"Zdroj: {zdroj_modul}"] if p]
    body = {
        "summary": f"{sluzba_clean} – {org_clean}".strip(" –"),
        "location": miesto_clean,
        "description": "\n".join(popis_lines),
        "start": {"dateTime": start_dt.isoformat(), "timeZone": tz.key},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": tz.key},
        "reminders": {
            "useDefault": False,
            "overrides": [
                {"method": "popup", "minutes": 60},
                {"method": "popup", "minutes": 1440},
            ],
        },
    }

    existujuce_id = ""
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            row = cur.execute(
                "SELECT gcal_event_id FROM gcal_vazby WHERE dedup_key = ? LIMIT 1",
                (dedup_key,),
            ).fetchone()
            if row and row[0]:
                existujuce_id = str(row[0]).strip()
    except Exception as lookup_exc:
        _uloz_alebo_aktualizuj_vazbu(
            dedup_key=dedup_key,
            gcal_event_id="",
            calendar_id=calendar_id,
            zdroj_modul=zdroj_modul,
            zdroj_id=zdroj_id,
            organizacia=org_clean,
            sluzba=sluzba_clean,
            datum_akcie=datum_clean,
            odchod_cas=odch_clean,
            zaciatok_cas=zac_clean,
            koniec_cas=kon_clean,
            miesto=miesto_clean,
            krajina=krajina_norm,
            sync_stav="CHYBA_SYNCHRONIZACIE",
        )
        _zapis_notifikaciu_gcal(
            zona="ORANŽOVÁ",
            typ_udalosti="GCAL LOOKUP",
            titulok="Lookup event_id zlyhal",
            sprava=f"dedup={dedup_key} | {type(lookup_exc).__name__}",
            zdroj_id=zdroj_id,
        )
        return {
            "ok": False,
            "blocked": False,
            "status": "CHYBA_SYNCHRONIZACIE",
            "dedup_key": dedup_key,
            "url": gcal_url,
            "message": "Lookup event_id zlyhal. Nový insert sa nespustil, väzba ostáva na bezpečný retry.",
        }

    try:
        if existujuce_id:
            ev = (
                service.events()
                .update(calendarId=calendar_id, eventId=existujuce_id, body=body, sendUpdates="none")
                .execute()
            )
        else:
            ev = service.events().insert(calendarId=calendar_id, body=body, sendUpdates="none").execute()
        ev_id = str((ev or {}).get("id") or existujuce_id or "").strip()
        html_link = str((ev or {}).get("htmlLink") or gcal_url or "").strip()
        _uloz_alebo_aktualizuj_vazbu(
            dedup_key=dedup_key,
            gcal_event_id=ev_id,
            calendar_id=calendar_id,
            zdroj_modul=zdroj_modul,
            zdroj_id=zdroj_id,
            organizacia=org_clean,
            sluzba=sluzba_clean,
            datum_akcie=datum_clean,
            odchod_cas=odch_clean,
            zaciatok_cas=zac_clean,
            koniec_cas=kon_clean,
            miesto=miesto_clean,
            krajina=krajina_norm,
            sync_stav="SYNCHRONIZOVANE",
        )
        _zapis_notifikaciu_gcal(
            zona="ZELENÁ",
            typ_udalosti="SYNC GCAL",
            titulok=f"Synchronizované do Google Kalendára ({org_clean})",
            sprava=f"{datum_clean} ({zac_clean}–{kon_clean}) | {sluzba_clean}",
            zdroj_id=zdroj_id,
        )
        _osviez_cache_ak_existuje()
        return {
            "ok": True,
            "blocked": False,
            "status": "SYNCHRONIZOVANE",
            "gcal_event_id": ev_id,
            "dedup_key": dedup_key,
            "url": html_link or gcal_url,
            "htmlLink": html_link or gcal_url,
            "message": f"Udalosť bola zapísaná do Google Kalendára ({datum_clean}).",
        }
    except Exception as exc:
        _uloz_alebo_aktualizuj_vazbu(
            dedup_key=dedup_key,
            gcal_event_id=existujuce_id,
            calendar_id=calendar_id,
            zdroj_modul=zdroj_modul,
            zdroj_id=zdroj_id,
            organizacia=org_clean,
            sluzba=sluzba_clean,
            datum_akcie=datum_clean,
            odchod_cas=odch_clean,
            zaciatok_cas=zac_clean,
            koniec_cas=kon_clean,
            miesto=miesto_clean,
            krajina=krajina_norm,
            sync_stav="CHYBA_SYNCHRONIZACIE",
        )
        return {
            "ok": False,
            "blocked": False,
            "status": "CHYBA_SYNCHRONIZACIE",
            "dedup_key": dedup_key,
            "url": gcal_url,
            "message": f"Chyba pri zápise do Google Kalendára: {exc}",
        }


def odosli_udalost_s_kontrolou(
    zdroj_modul: str = "gcal_ui",
    zdroj_id: int | None = None,
    sluzba: str = "Služba",
    organizacia: str = "",
    miesto: str = "",
    datum_str: str = "",
    zaciatok_str: str = "09:00",
    koniec_str: str = "15:00",
    odchod_str: str = "",
    popis: str = "",
    krajina_kod: str = "SR",
    vyzaduje_vynimku: bool = False,
    vynimka_potvrdena: bool = False,
    kolizia_potvrdena: bool = False,
    kontrola_kolizii: bool = True,
    buffer_minut: int = 30,
    navrat_str: str = "",
    gcal_write_enabled: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
    payload_hash: str = "",
    ocakavany_hash: str = "",
    ocakavany_etag: str = "",
    verzia: str = "1",
    existujuce_terminy: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Vyhodnotí pravidlá, kolízie a odošle udalosť do Google Kalendára."""
    if not gcal_zapis_povoleny(gcal_write_enabled, dry_run, schvalene_clovekom):
        return {
            "ok": False,
            "blocked": True,
            "status": "DRY_RUN",
            "zapisane_do_kalendara": False,
            "reason": "dry_run",
            "message": "Zápis do Google Kalendára je vypnutý (DRY-RUN / bez jednorazového povolenia).",
        }
    try:
        from moduly.calendar_guard_modul import over_pred_zapisom, vypocitaj_payload_hash_zapisu
        from moduly.dispatch_policy_modul import nacitaj_lokalne_terminy, travel_buffer_minut

        guard_zaznam = {
            "datum": datum_str,
            "datum_akcie": datum_str,
            "cas": zaciatok_str,
            "cas_od": zaciatok_str,
            "koniec": koniec_str,
            "cas_do": koniec_str,
            "miesto": miesto or organizacia,
            "partner": organizacia or miesto,
            "klient": organizacia or miesto,
            "sluzba": sluzba,
            "payload_hash": payload_hash,
            "verzia": verzia or payload_hash or "1",
        }
        aktualny_hash = str(payload_hash or "").strip() or vypocitaj_payload_hash_zapisu(guard_zaznam)
        existujuce = existujuce_terminy if isinstance(existujuce_terminy, list) else nacitaj_lokalne_terminy(
            str(datum_str or ""),
            vynechaj_id=zdroj_id,
        )
        guard = over_pred_zapisom(
            guard_zaznam,
            existujuce,
            ocakavany_etag=ocakavany_etag,
            aktualny_zaznam=guard_zaznam,
            ocakavany_hash=ocakavany_hash or payload_hash,
            aktualny_hash=aktualny_hash,
            buffer_minut=travel_buffer_minut(0) if buffer_minut is None else int(buffer_minut or 30),
            gcal_write_enabled=True,
            dry_run=False,
            schvalene_clovekom=True,
            kolizia_potvrdena=bool(kolizia_potvrdena),
        )
        if guard.get("zapis_povoleny") is not True:
            return {
                "ok": False,
                "blocked": True,
                "status": "GUARD",
                "zapisane_do_kalendara": False,
                "reason": str((guard.get("etag") or {}).get("reason") or (guard.get("payload_hash") or {}).get("reason") or "calendar_guard"),
                "message": str(guard.get("dovod") or "Calendar guard zastavil zápis do kalendára."),
                "calendar_guard": guard,
            }
    except Exception as exc:
        return {
            "ok": False,
            "blocked": True,
            "status": "GUARD",
            "zapisane_do_kalendara": False,
            "reason": "calendar_guard",
            "message": f"Calendar guard sa nepodarilo spustiť: {type(exc).__name__}.",
        }
    if _je_chranene_gcal_okno(organizacia or miesto, datum_str):
        return {
            "ok": False,
            "blocked": True,
            "status": "CHRÁNENÁ_VÄZBA",
            "zapisane_do_kalendara": False,
            "reason": "chranena_vazba",
            "message": "Chránené väzby id 1 a id 3 sa automaticky neodosielajú ani neprepisujú.",
        }
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    org_clean = str(organizacia or miesto or "Partner").strip()
    sluzba_clean = str(sluzba or "Služba").strip()
    miesto_clean = str(miesto or org_clean).strip()
    datum_clean = _normalizuj_datum_iso(datum_str)
    zac_clean = str(zaciatok_str or "09:00").strip()
    kon_clean = str(koniec_str or "15:00").strip()
    odch_clean = str(odchod_str or zac_clean).strip()
    navrat_clean = _navrat_pre_koliziu(
        datum_clean,
        odch_clean,
        zac_clean,
        kon_clean,
        navrat_str,
        buffer_minut,
    )
    krajina_clean = _normalizuj_krajinu(krajina_kod, f"{org_clean} {miesto_clean}")

    dedup_key = hashlib.sha256(
        f"{zdroj_modul}|{zdroj_id}|{datum_clean}|{zac_clean}|{org_clean}|{sluzba_clean}".encode("utf-8")
    ).hexdigest()[:24]

    gcal_url = vytvor_rýchly_gcal_odkaz(
        datum_str=datum_clean,
        zaciatok_str=zac_clean,
        koniec_str=kon_clean,
        sluzba=sluzba_clean,
        organizacia=org_clean,
        miesto=miesto_clean,
        odchod_str=odch_clean,
        popis=popis,
        krajina_kod=krajina_clean,
    )

    pravidla_res = _vyhodnot_kalendarove_pravidla(
        datum_str=datum_clean,
        zaciatok_str=zac_clean,
        koniec_str=kon_clean,
        odchod_str=odch_clean,
        sluzba=sluzba_clean,
        popis=popis,
        krajina_kod=krajina_clean,
        miesto=miesto_clean,
    )
    celkova_vynimka = bool(vyzaduje_vynimku) or bool(pravidla_res.get("vyzaduje_vynimku"))
    dovody_vynimky = list(pravidla_res.get("dovody") or [])
    odporucania = list(pravidla_res.get("odporucania") or [])

    if celkova_vynimka and not bool(vynimka_potvrdena):
        dovod_txt = " ".join(dovody_vynimky) if dovody_vynimky else "Udalosť vyžaduje potvrdenie výnimky."
        _uloz_alebo_aktualizuj_vazbu(
            dedup_key=dedup_key,
            gcal_event_id="",
            calendar_id=calendar_id,
            zdroj_modul=zdroj_modul,
            zdroj_id=zdroj_id,
            organizacia=org_clean,
            sluzba=sluzba_clean,
            datum_akcie=datum_clean,
            odchod_cas=odch_clean,
            zaciatok_cas=zac_clean,
            koniec_cas=kon_clean,
            miesto=miesto_clean,
            krajina=krajina_clean,
            sync_stav="CAKA_NA_VYBER_VYNIMKY",
        )
        _zapis_notifikaciu_gcal(
            zona="ČERVENÁ",
            typ_udalosti="VÝNIMKA GCAL",
            titulok=f"Zablokované odoslanie do GCal ({org_clean})",
            sprava=f"{datum_clean} ({zac_clean}–{kon_clean}) | {dovod_txt}",
            zdroj_id=zdroj_id,
        )
        return {
            "ok": False,
            "blocked": True,
            "reason": "vynimka_nepotvrdena",
            "dovody": dovody_vynimky,
            "odporucania": odporucania,
            "dedup_key": dedup_key,
            "url": gcal_url,
            "message": f"Odoslanie do Google Kalendára bolo pozastavené: {dovod_txt}",
        }

    potvrdenie_kolizie = bool(kolizia_potvrdena) or bool(vynimka_potvrdena)
    if bool(kontrola_kolizii):
        vlastny_event_id = ""
        try:
            with get_connection() as conn:
                row_vlastny = conn.execute(
                    "SELECT gcal_event_id FROM gcal_vazby WHERE dedup_key = ? LIMIT 1",
                    (dedup_key,),
                ).fetchone()
                if row_vlastny and row_vlastny[0]:
                    vlastny_event_id = str(row_vlastny[0]).strip()
        except Exception:
            vlastny_event_id = ""
        kol_res = skontroluj_kolizie_v_kalendari(
            datum_str=datum_clean,
            zaciatok_str=odch_clean or zac_clean,
            koniec_str=navrat_clean or kon_clean,
            krajina_kod=krajina_clean,
            buffer_minut=0,
            dry_run=False,
            vynechaj_zdroj_id=zdroj_id,
            vynechaj_event_id=vlastny_event_id,
        )
        prekrytie_blokuje_zapis = True
        if prekrytie_blokuje_zapis and (kol_res.get("ma_koliziu_gcal") or kol_res.get("ma_koliziu_db")) and not potvrdenie_kolizie:
            kol_popis = ", ".join(
                f"{k.get('zdroj')}: {k.get('nazov')} ({k.get('od')}–{k.get('do')})"
                for k in (kol_res.get("kolizie") or [])
            )
            gcal_popis = ", ".join(
                f"{k.get('zdroj')}: {k.get('nazov')} ({k.get('od')}–{k.get('do')})"
                for k in (kol_res.get("gcal_kolizie") or [])
            )
            lokal_popis = ", ".join(
                f"{k.get('zdroj')}: {k.get('nazov')} ({k.get('od')}–{k.get('do')})"
                for k in (kol_res.get("lokalne_kolizie") or [])
            )
            if kol_res.get("ma_koliziu_gcal"):
                kol_sprava = f"Zistená kolízia v Google Kalendári ({gcal_popis}). Potvrďte výnimku alebo upravte čas."
                if lokal_popis:
                    kol_sprava += f" Lokálna DB, nie Google Kalendár: {lokal_popis}."
                kol_titulok = f"Kolízia v Google Kalendári ({org_clean})"
            else:
                kol_sprava = (
                    f"Zistená kolízia v lokálnej DB, nie v Google Kalendári ({lokal_popis or kol_popis}). "
                    "Potvrďte výnimku alebo upravte čas."
                )
                kol_titulok = f"Kolízia v lokálnej DB ({org_clean})"
            _uloz_alebo_aktualizuj_vazbu(
                dedup_key=dedup_key,
                gcal_event_id="",
                calendar_id=calendar_id,
                zdroj_modul=zdroj_modul,
                zdroj_id=zdroj_id,
                organizacia=org_clean,
                sluzba=sluzba_clean,
                datum_akcie=datum_clean,
                odchod_cas=odch_clean,
                zaciatok_cas=zac_clean,
                koniec_cas=kon_clean,
                miesto=miesto_clean,
                krajina=krajina_clean,
                sync_stav="KOLIZIA_KALENDARA",
            )
            _zapis_notifikaciu_gcal(
                zona="ORANŽOVÁ",
                typ_udalosti="KOLÍZIA GCAL" if kol_res.get("ma_koliziu_gcal") else "KOLÍZIA LOKALNA DB",
                titulok=kol_titulok,
                sprava=f"{datum_clean} | {kol_sprava}",
                zdroj_id=zdroj_id,
            )
            return {
                "ok": False,
                "blocked": True,
                "reason": "kolizia_v_kalendari",
                "kolizie": kol_res.get("kolizie") or [],
                "dovody": dovody_vynimky,
                "odporucania": odporucania,
                "dedup_key": dedup_key,
                "url": gcal_url,
                "message": kol_sprava,
            }

    vysledok = _odosli_udalost_do_google_kalendara(
        zdroj_modul=zdroj_modul,
        zdroj_id=zdroj_id,
        sluzba=sluzba_clean,
        organizacia=org_clean,
        miesto=miesto_clean,
        datum_str=datum_clean,
        zaciatok_str=zac_clean,
        koniec_str=kon_clean,
        odchod_str=odch_clean,
        popis=popis,
        krajina_kod=krajina_clean,
        gcal_write_enabled=gcal_write_enabled,
        dry_run=dry_run,
        schvalene_clovekom=schvalene_clovekom,
    )
    vysledok["dovody"] = dovody_vynimky
    vysledok["odporucania"] = odporucania
    vysledok["zapisane_do_kalendara"] = bool(vysledok.get("ok") and str(vysledok.get("gcal_event_id") or "").strip())
    return vysledok


def uloz_udalost_z_vyjazdu(
    vyjazd_id: int | None = None,
    blok: dict[str, Any] | None = None,
    krajina_kod: str = "SR",
    **kwargs: Any,
) -> dict[str, Any]:
    """Vstupný bod pre výjazdový modul po uložení v zelenej zóne."""
    b: dict[str, Any] = {**kwargs, **(blok or {})}
    return odosli_udalost_s_kontrolou(
        zdroj_modul="vyjazd_modul",
        zdroj_id=vyjazd_id,
        sluzba=str(b.get("title") or b.get("sluzba") or "Výjazd"),
        organizacia=str(b.get("organization") or b.get("organizacia") or b.get("location") or ""),
        miesto=str(b.get("location") or b.get("miesto") or b.get("organization") or ""),
        datum_str=str(b.get("date") or b.get("datum") or dt.date.today().strftime("%Y-%m-%d")),
        zaciatok_str=str(b.get("start_time") or b.get("zaciatok_sluzby") or b.get("zaciatok") or "09:00"),
        koniec_str=str(b.get("end_time") or b.get("koniec_sluzby") or b.get("koniec") or "15:00"),
        odchod_str=str(
            b.get("departure_time")
            or b.get("navrhovany_odchod")
            or b.get("odchod")
            or b.get("start_time")
            or b.get("zaciatok_sluzby")
            or "09:00"
        ),
        popis=str(b.get("details") or b.get("popis") or ""),
        krajina_kod=str(b.get("krajina") or krajina_kod or "SR"),
        vyzaduje_vynimku=bool(b.get("vyzaduje_vynimku", b.get("requires_override", False))),
        vynimka_potvrdena=bool(b.get("vynimka_potvrdena", b.get("override_confirmed", False))),
        kolizia_potvrdena=bool(b.get("kolizia_potvrdena", False)),
        kontrola_kolizii=bool(b.get("kontrola_kolizii", True)),
        buffer_minut=int(b.get("buffer_minut", 30) or 30),
    )


def uloz_udalost_z_dopytu(
    dopyt_id: int | None = None,
    datum: str = "",
    zaciatok: str = "09:00",
    koniec: str = "15:00",
    odchod: str = "",
    hodiny: float = 4.0,
    sluzba: str = "Supervízia",
    organizacia: str = "",
    miesto: str = "",
    popis: str = "",
    krajina: str = "SR",
    **kwargs: Any,
) -> dict[str, Any]:
    """Vstupný bod pre dopytový modul po uložení v zelenej zóne."""
    kon_vyp = koniec
    if not koniec:
        try:
            dt_s = dt.datetime.strptime(
                f"{_normalizuj_datum_iso(datum)} {zaciatok or '09:00'}",
                "%Y-%m-%d %H:%M",
            )
            kon_vyp = (dt_s + dt.timedelta(hours=max(1.0, float(hodiny or 4.0)))).strftime("%H:%M")
        except Exception:
            kon_vyp = "15:00"

    return odosli_udalost_s_kontrolou(
        zdroj_modul="dopyty_modul",
        zdroj_id=dopyt_id,
        sluzba=sluzba,
        organizacia=organizacia or miesto,
        miesto=miesto or organizacia,
        datum_str=_normalizuj_datum_iso(datum),
        zaciatok_str=zaciatok or "09:00",
        koniec_str=kon_vyp,
        odchod_str=odchod or zaciatok or "09:00",
        popis=popis or str(kwargs.get("poznamka") or ""),
        krajina_kod=krajina,
        vyzaduje_vynimku=bool(kwargs.get("vyzaduje_vynimku", kwargs.get("requires_override", False))),
        vynimka_potvrdena=bool(kwargs.get("vynimka_potvrdena", kwargs.get("override_confirmed", False))),
        kolizia_potvrdena=bool(kwargs.get("kolizia_potvrdena", False)),
        kontrola_kolizii=bool(kwargs.get("kontrola_kolizii", True)),
        buffer_minut=int(kwargs.get("buffer_minut", 30) or 30),
        navrat_str=str(kwargs.get("navrat") or kwargs.get("navrat_str") or kwargs.get("cesta_do") or ""),
        gcal_write_enabled=kwargs.get("gcal_write_enabled") is True,
        dry_run=kwargs.get("dry_run", True) is not False,
        schvalene_clovekom=kwargs.get("schvalene_clovekom") is True,
        payload_hash=str(kwargs.get("payload_hash") or ""),
        ocakavany_hash=str(kwargs.get("ocakavany_hash") or kwargs.get("payload_hash") or ""),
        ocakavany_etag=str(kwargs.get("ocakavany_etag") or kwargs.get("etag") or ""),
        verzia=str(kwargs.get("verzia") or kwargs.get("payload_hash") or "1"),
    )


def zapis_formular_po_odsuhlaseni(
    formular: dict[str, Any] | None,
    *,
    potvrdene_clovekom: bool = False,
) -> dict[str, Any]:
    """Zapíše formulár do Google Kalendára až po explicitnom odsúhlasení."""
    if GCAL_HITL_ZAPIS_POVOLENY is not True or potvrdene_clovekom is not True:
        return {
            "ok": False,
            "blocked": True,
            "status": "DRY_RUN",
            "zapisane_do_kalendara": False,
            "odoslane": False,
            "message": "Najprv odsúhlaste vyplnený formulár.",
        }
    data = formular if isinstance(formular, dict) else {}
    from moduly.calendar_guard_modul import vypocitaj_etag, vypocitaj_payload_hash_zapisu

    datum = _normalizuj_datum_iso(str(data.get("datum") or data.get("datum_akcie") or "").strip())
    zaciatok = str(data.get("cas") or data.get("cas_od") or data.get("zaciatok") or "09:00").strip()
    hodiny = data.get("hodiny") or 4.0
    koniec = str(data.get("koniec") or data.get("cas_do") or "").strip()
    if not koniec:
        try:
            dt_s = dt.datetime.strptime(f"{_normalizuj_datum_iso(datum)} {zaciatok or '09:00'}", "%Y-%m-%d %H:%M")
            koniec = (dt_s + dt.timedelta(hours=max(1.0, float(hodiny or 4.0)))).strftime("%H:%M")
        except Exception:
            koniec = "15:00"
    org = str(data.get("organizacia") or data.get("partner") or data.get("miesto") or "")
    miesto = str(data.get("miesto") or data.get("organizacia") or "")
    sluzba = str(data.get("sluzba") or data.get("sluzby") or "Služba")
    guard_zaznam = {
        "datum": datum,
        "cas": zaciatok,
        "cas_od": zaciatok,
        "koniec": koniec,
        "cas_do": koniec,
        "miesto": miesto,
        "partner": org,
        "klient": str(data.get("klient") or org),
        "sluzba": sluzba,
        "email": str(data.get("email") or ""),
        "telefon": str(data.get("telefon") or ""),
    }
    payload_hash = vypocitaj_payload_hash_zapisu(guard_zaznam)
    etag = vypocitaj_etag(
        {
            "datum": datum,
            "datum_akcie": datum,
            "cas": zaciatok,
            "cas_od": zaciatok,
            "koniec": koniec,
            "cas_do": koniec,
            "miesto": miesto or org,
            "partner": org or miesto,
            "klient": org or miesto,
            "sluzba": sluzba,
            "payload_hash": payload_hash,
            "verzia": payload_hash or "1",
        }
    )
    vysledok = uloz_udalost_z_dopytu(
        dopyt_id=data.get("dopyt_id") or data.get("id"),
        datum=datum,
        zaciatok=zaciatok,
        koniec=koniec,
        odchod=str(data.get("odchod") or zaciatok),
        hodiny=float(hodiny or 4.0),
        sluzba=sluzba,
        organizacia=org,
        miesto=miesto,
        popis=str(data.get("poznamka") or data.get("popis") or ""),
        krajina=str(data.get("krajina") or "SR"),
        vyzaduje_vynimku=bool(data.get("vyzaduje_vynimku", False)),
        vynimka_potvrdena=bool(data.get("vynimka_potvrdena", False)),
        kolizia_potvrdena=bool(data.get("kolizia_potvrdena", False)),
        navrat=str(data.get("navrat") or data.get("cesta_do") or data.get("cas_navratu") or ""),
        gcal_write_enabled=True,
        dry_run=False,
        schvalene_clovekom=True,
        payload_hash=payload_hash,
        ocakavany_hash=payload_hash,
        ocakavany_etag=etag,
        verzia=payload_hash or "1",
    )
    vysledok["odoslane"] = False
    return vysledok


vytvor_udalost_z_dopytu = uloz_udalost_z_dopytu
sync_outgoing_event = uloz_udalost_z_dopytu


def zosynchronizuj_cakajuce_vazby(limit: int = 25) -> dict[str, Any]:
    """Doplní do Google Kalendára udalosti uložené lokálne v stave CAKA_NA_PRIHLASENIE alebo CHYBA_SYNCHRONIZACIE."""
    init_gcal_db()
    service, status_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
    if service is None:
        return {"ok": False, "odoslane": 0, "message": f"Nie je možné odoslať čakajúce väzby: {status_msg}"}

    try:
        with get_connection() as conn:
            cur = conn.cursor()
            rows = cur.execute(
                """
                SELECT id, zdroj_modul, zdroj_id, sluzba, organizacia, miesto, datum_akcie,
                       zaciatok_cas, koniec_cas, odchod_cas, krajina
                FROM gcal_vazby
                WHERE sync_stav IN ('CAKA_NA_PRIHLASENIE', 'CHYBA_SYNCHRONIZACIE', 'PRIPRAVENE')
                ORDER BY id ASC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            cakajuce = [
                {
                    "id": r[0],
                    "zdroj_modul": r[1],
                    "zdroj_id": r[2],
                    "sluzba": r[3],
                    "organizacia": r[4],
                    "miesto": r[5],
                    "datum_akcie": r[6],
                    "zaciatok_cas": r[7],
                    "koniec_cas": r[8],
                    "odchod_cas": r[9],
                    "krajina": r[10],
                }
                for r in rows
                if not _je_chranene_gcal_okno(r[4], r[6], r[0])
            ]
    except Exception as exc:
        return {"ok": False, "odoslane": 0, "message": f"Chyba pri čítaní čakajúcich väzieb: {exc}"}

    odoslane = 0
    for row in cakajuce:
        res = _odosli_udalost_do_google_kalendara(
            zdroj_modul=str(row.get("zdroj_modul") or "gcal_sync"),
            zdroj_id=row.get("zdroj_id"),
            sluzba=str(row.get("sluzba") or "Služba"),
            organizacia=str(row.get("organizacia") or ""),
            miesto=str(row.get("miesto") or ""),
            datum_str=str(row.get("datum_akcie") or dt.date.today().strftime("%Y-%m-%d")),
            zaciatok_str=str(row.get("zaciatok_cas") or "09:00"),
            koniec_str=str(row.get("koniec_cas") or "15:00"),
            odchod_str=str(row.get("odchod_cas") or row.get("zaciatok_cas") or "09:00"),
            popis="Doplnené z frontu čakajúcich kalendárových väzieb.",
            krajina_kod=str(row.get("krajina") or "SR"),
            gcal_write_enabled=False,
            dry_run=True,
            schvalene_clovekom=False,
        )
        if res.get("ok"):
            odoslane += 1

    return {
        "ok": True,
        "odoslane": odoslane,
        "celkom": len(cakajuce),
        "message": f"Fronta čakajúcich väzieb spracovaná: synchronizovaných {odoslane} z {len(cakajuce)}.",
    }


def _format_cas_z_iso(raw_str: str, fallback: str = "09:00") -> str:
    txt = str(raw_str or "").strip()
    if not txt:
        return fallback
    try:
        return dt.datetime.fromisoformat(txt).strftime("%H:%M")
    except Exception:
        return txt[11:16] if len(txt) >= 16 else fallback


def nacitaj_a_spracuj_spatnu_vazbu(dni_dozadu: int = 7, dni_dopredu: int = 30) -> dict[str, Any]:
    """
    Načíta udalosti z Google Kalendára, odfiltruje tie, ktoré už vytvoril systém v gcal_vazby,
    a odovzdá ich do vstup_brana.py a fakturacia_modul.py.
    """
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    service, status_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
    if service is None:
        return {"ok": False, "pocet": 0, "message": f"Spätná väzba z Google Kalendára neprebehla: {status_msg}"}

    tz = _timezone_pre_krajinu("SR")
    now_local = dt.datetime.now(tz)
    t_min = (now_local - dt.timedelta(days=max(1, int(dni_dozadu)))).isoformat()
    t_max = (now_local + dt.timedelta(days=max(1, int(dni_dopredu)))).isoformat()

    try:
        items = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=t_min,
                timeMax=t_max,
                singleEvents=True,
                maxResults=250,
            )
            .execute()
            .get("items")
            or []
        )
    except Exception as exc:
        return {"ok": False, "pocet": 0, "message": f"Chyba pri čítaní Google Kalendára: {exc}"}

    zname_event_ids: set[str] = set()
    try:
        with get_connection() as conn:
            for r in conn.execute(
                "SELECT gcal_event_id FROM gcal_vazby WHERE gcal_event_id IS NOT NULL AND gcal_event_id != ''"
            ).fetchall():
                zname_event_ids.add(str(r[0]).strip())
    except Exception:
        pass

    spracovane_pocet = 0
    chyby_integracie: list[str] = []

    for ev in items:
        if not isinstance(ev, dict) or ev.get("status") == "cancelled":
            continue
        ev_id = str(ev.get("id") or "").strip()
        if not ev_id or ev_id in zname_event_ids:
            continue

        summary = str(ev.get("summary") or "").strip()
        description = str(ev.get("description") or "").strip()
        location = str(ev.get("location") or "").strip()
        s_raw = str((ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or "").strip()
        e_raw = str((ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date") or "").strip()

        datum_akcie = _normalizuj_datum_iso(s_raw[:10] if len(s_raw) >= 10 else dt.date.today().isoformat())
        krajina_ev = _normalizuj_krajinu("SR", f"{summary} {location} {description}")
        sluzba_ev = (
            str(_pr_kategoria_sluzby(f"{summary} {description}"))
            if callable(_pr_kategoria_sluzby)
            else (summary or "Udalosť z kalendára")
        )

        hodiny_odhad = 2.0
        try:
            if "T" in s_raw and "T" in e_raw:
                dt_s = dt.datetime.fromisoformat(s_raw)
                dt_e = dt.datetime.fromisoformat(e_raw)
                diff_h = (dt_e - dt_s).total_seconds() / 3600.0
                if diff_h > 0:
                    hodiny_odhad = round(diff_h, 2)
        except Exception:
            pass

        vysledok_brany: dict[str, Any] = {}
        if _vstup_brana is not None and hasattr(_vstup_brana, "spracuj_vstup"):
            try:
                vysledok_brany = (
                    _vstup_brana.spracuj_vstup(
                        {
                            "id": ev_id,
                            "event_id": ev_id,
                            "zdroj_kanal": "gcal",
                            "odosielatel": "Google Kalendár",
                            "predmet": summary or "Udalosť z Google Kalendára",
                            "text": f"{summary}\n{location}\n{description}".strip(),
                            "datum_akcie": datum_akcie,
                            "miesto": location,
                            "krajina": krajina_ev,
                            "hodiny": hodiny_odhad,
                        }
                    )
                    or {}
                )
            except Exception as exc:
                chyby_integracie.append(f"vstup_brana ({ev_id}): {exc}")

        if _fakturacia_modul is not None and hasattr(
            _fakturacia_modul, "spracuj_udalost_z_kalendara_pre_fakturaciu"
        ):
            try:
                _fakturacia_modul.spracuj_udalost_z_kalendara_pre_fakturaciu(
                    {
                        "gcal_event_id": ev_id,
                        "summary": summary,
                        "description": description,
                        "location": location,
                        "datum_akcie": datum_akcie,
                        "krajina": krajina_ev,
                        "hodiny": hodiny_odhad,
                        "vstup_brana": vysledok_brany,
                    }
                )
            except Exception as exc:
                chyby_integracie.append(f"fakturacia_modul ({ev_id}): {exc}")

        dedup_key = hashlib.sha256(f"gcal_in|{ev_id}|{datum_akcie}".encode("utf-8")).hexdigest()[:24]
        _uloz_alebo_aktualizuj_vazbu(
            dedup_key=dedup_key,
            gcal_event_id=ev_id,
            calendar_id=calendar_id,
            zdroj_modul="gcal_spatna_vazba",
            zdroj_id=None,
            organizacia=location or summary or "Google Kalendár",
            sluzba=sluzba_ev,
            datum_akcie=datum_akcie,
            odchod_cas="",
            zaciatok_cas=_format_cas_z_iso(s_raw, "09:00"),
            koniec_cas=_format_cas_z_iso(e_raw, "11:00"),
            miesto=location,
            krajina=krajina_ev,
            sync_stav="SPRACOVANE_Z_GCAL",
        )
        _zapis_notifikaciu_gcal(
            zona="ŽLTÁ",
            typ_udalosti="SPÄTNÁ VÄZBA GCAL",
            titulok=f"Nová udalosť z Google Kalendára ({summary or ev_id})",
            sprava=f"Dátum {datum_akcie} ({krajina_ev}) | Odhad {hodiny_odhad} h | Miesto: {location or '-'}.",
            zdroj_id=None,
        )
        zname_event_ids.add(ev_id)
        spracovane_pocet += 1

    if spracovane_pocet > 0:
        _osviez_cache_ak_existuje()

    msg = f"Spätná väzba z Google Kalendára dokončená: spracovaných {spracovane_pocet} nových udalostí."
    if chyby_integracie:
        msg += f" Upozornenia: {'; '.join(chyby_integracie)}"

    return {
        "ok": True,
        "pocet": spracovane_pocet,
        "chyby": chyby_integracie,
        "message": msg,
    }


def render() -> None:
    """Prehľad väzieb Google Kalendára, kontrola pravidiel/kolízií s checkboxom a spätná väzba."""
    init_gcal_db()
    st.header("📅 Google Kalendár – synchronizácia, výnimky & kolízie")
    st.caption(
        "Stráži Home Office, víkendy, strop 10 h, presuny a kolízie pred zápisom do Google Kalendára a spracúva spätnú väzbu."
    )

    col1, col2, col3 = st.columns(3)
    with col1:
        if st.button("🔄 Synchronizovať čakajúce väzby", use_container_width=True):
            res = zosynchronizuj_cakajuce_vazby()
            st.info(res.get("message", ""))
            st.rerun()
    with col2:
        if st.button("📥 Načítať spätnú väzbu z GCal", use_container_width=True):
            res = nacitaj_a_spracuj_spatnu_vazbu()
            st.info(res.get("message", ""))
            st.rerun()
    with col3:
        _, auth_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
        st.caption(f"Stav API: {auth_msg}")

    with st.expander("🛡️ Overenie a odoslanie udalosti s potvrdením výnimky", expanded=False):
        f_col1, f_col2, f_col3 = st.columns(3)
        with f_col1:
            u_datum = st.date_input("Dátum akcie", value=dt.date.today(), key="gcal_ui_datum")
            u_odchod = st.text_input("Čas odchodu (HH:MM)", value="08:30", key="gcal_ui_odchod")
        with f_col2:
            u_zaciatok = st.text_input("Začiatok (HH:MM)", value="09:00", key="gcal_ui_zaciatok")
            u_koniec = st.text_input("Koniec (HH:MM)", value="15:00", key="gcal_ui_koniec")
        with f_col3:
            u_sluzba = st.text_input("Služba", value="Supervízia", key="gcal_ui_sluzba")
            u_org = st.text_input("Organizácia / miesto", value="", key="gcal_ui_org")

        u_krajina = st.selectbox("Krajina / entita", options=["SR", "ČR"], index=0, key="gcal_ui_krajina")
        u_popis = st.text_area("Poznámka / trasa / ubytovanie", value="", height=70, key="gcal_ui_popis")
        u_potvrd = st.checkbox(
            "Potvrdzujem výnimku / prekryv v kalendári (povoliť zápis aj pri upozornení alebo kolízii)",
            value=False,
            key="gcal_ui_vynimka_potvrdena",
        )

        if st.button("📤 Skontrolovať a odoslať do Google Kalendára", type="primary", key="gcal_ui_odoslat"):
            res = odosli_udalost_s_kontrolou(
                zdroj_modul="gcal_ui",
                zdroj_id=None,
                sluzba=u_sluzba,
                organizacia=u_org,
                miesto=u_org,
                datum_str=u_datum.strftime("%Y-%m-%d"),
                zaciatok_str=u_zaciatok,
                koniec_str=u_koniec,
                odchod_str=u_odchod,
                popis=u_popis,
                krajina_kod=u_krajina,
                vynimka_potvrdena=u_potvrd,
                kolizia_potvrdena=u_potvrd,
            )
            for odp in res.get("odporucania") or []:
                st.info(odp)
            if res.get("blocked"):
                st.warning(res.get("message", "Odoslanie bolo pozastavené."))
                for dv in res.get("dovody") or []:
                    st.write(f"• {dv}")
            elif res.get("ok"):
                st.success(res.get("message", "Udalosť bola spracovaná."))
            else:
                st.info(res.get("message", ""))
            if res.get("url"):
                st.link_button("Otvoriť rýchly odkaz v Google Kalendári", res["url"])

    try:
        with get_connection() as conn:
            df_vazby = pd.read_sql(
                """
                SELECT id, datum_akcie, odchod_cas, zaciatok_cas, koniec_cas,
                       organizacia, sluzba, miesto, krajina, sync_stav, gcal_event_id, aktualizovane
                FROM gcal_vazby
                ORDER BY id DESC
                LIMIT 100
                """,
                conn,
            )
    except Exception:
        df_vazby = pd.DataFrame()

    if df_vazby.empty:
        st.info("Zatiaľ nie sú zapísané žiadne kalendárové väzby.")
        return

    st.dataframe(df_vazby, use_container_width=True, hide_index=True)
from __future__ import annotations

import datetime as dt
import hashlib
import os
import urllib.parse
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from databaze import get_connection

try:
    from moduly import vstup_brana as _vstup_brana
except Exception:
    _vstup_brana = None

try:
    from moduly import fakturacia_modul as _fakturacia_modul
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


def _get_table_columns(cur: Any, table: str) -> set[str]:
    try:
        return {r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        return set()


def _timezone_pre_krajinu(krajina: str | None) -> ZoneInfo:
    kod = str(krajina or "SR").strip().upper()
    if any(x in kod for x in ("ČR", "CZ", "PRAHA", "BRNO", "KČ", "CZK")):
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
    try:
        d = dt.date.fromisoformat(str(datum_str or dt.date.today().isoformat())[:10])
    except Exception:
        d = dt.date.today()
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
        ["credentials/token.json", "token.json", "gcal_token.json"],
    ) or os.path.join(BASE_DIR, "token.json")
    creds_path = _najdi_subor(
        "ETIEN_GCAL_CREDENTIALS_JSON",
        ["credentials/credentials.json", "credentials.json"],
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
    start_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_str, zaciatok_str, krajina=krajina_kod))
    end_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_str, koniec_str, krajina=krajina_kod))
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
    try:
        with get_connection() as conn:
            cur = conn.cursor()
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
                    datum_akcie,
                    odchod_cas,
                    zaciatok_cas,
                    koniec_cas,
                    miesto,
                    krajina,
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
) -> dict[str, Any]:
    """Skontroluje časový prekryv alebo tesnú rezervu v Google Kalendári a v lokálnych väzbách."""
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    tz = _timezone_pre_krajinu(krajina_kod)

    start_iso = _zostav_iso_cas(datum_str, zaciatok_str, krajina=krajina_kod, default_hod=9, default_min=0)
    end_iso = _zostav_iso_cas(datum_str, koniec_str, krajina=krajina_kod, default_hod=15, default_min=0)
    req_start = dt.datetime.fromisoformat(start_iso).astimezone(tz) - dt.timedelta(minutes=max(0, int(buffer_minut)))
    req_end = dt.datetime.fromisoformat(end_iso).astimezone(tz) + dt.timedelta(minutes=max(0, int(buffer_minut)))

    kolizie: list[dict[str, str]] = []
    service, _ = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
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
            cur.row_factory = None
            rows = cur.execute(
                """
                SELECT organizacia, sluzba, odchod_cas, zaciatok_cas, koniec_cas
                FROM gcal_vazby
                WHERE datum_akcie = ?
                  AND sync_stav IN ('SYNCHRONIZOVANE', 'CAKA_NA_PRIHLASENIE', 'PRIPRAVENE')
                """,
                (str(datum_str or "")[:10],),
            ).fetchall()
            for org_v, sluz_v, odch_v, zac_v, kon_v in rows:
                od_c = str(odch_v or zac_v or "09:00")[:5]
                do_c = str(kon_v or "11:00")[:5]
                try:
                    v_s = dt.datetime.fromisoformat(
                        _zostav_iso_cas(datum_str, od_c, krajina=krajina_kod)
                    ).astimezone(tz)
                    v_e = dt.datetime.fromisoformat(
                        _zostav_iso_cas(datum_str, do_c, krajina=krajina_kod)
                    ).astimezone(tz)
                    if v_s < req_end and v_e > req_start:
                        kolizie.append(
                            {
                                "zdroj": "gcal_vazby",
                                "nazov": f"{sluz_v or 'Výjazd'} – {org_v or ''}".strip(" –"),
                                "od": v_s.strftime("%H:%M"),
                                "do": v_e.strftime("%H:%M"),
                            }
                        )
                except Exception:
                    continue
    except Exception:
        pass

    return {"ma_koliziu": len(kolizie) > 0, "pocet": len(kolizie), "kolizie": kolizie}


def _vyhodnot_kalendarove_pravidla(
    datum_str: str,
    zaciatok_str: str,
    koniec_str: str,
    odchod_str: str,
    sluzba: str,
    popis: str,
    krajina_kod: str,
) -> dict[str, Any]:
    """Vyhodnotí pravidlá dňa (Home Office pondelok/piatok, víkendy), strop 10 h a presuny."""
    dovody: list[str] = []
    odporucania: list[str] = []
    vyzaduje_vynimku = False

    try:
        d = dt.date.fromisoformat(str(datum_str)[:10])
    except Exception:
        d = dt.date.today()

    weekday = d.weekday()
    tz = _timezone_pre_krajinu(krajina_kod)
    start_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_str, zaciatok_str, krajina=krajina_kod)).astimezone(tz)
    end_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_str, koniec_str, krajina=krajina_kod)).astimezone(tz)
    if end_dt <= start_dt:
        end_dt = start_dt + dt.timedelta(hours=4)

    dep_dt = dt.datetime.fromisoformat(
        _zostav_iso_cas(datum_str, odchod_str or zaciatok_str, krajina=krajina_kod)
    ).astimezone(tz)

    spojeny_text = f"{sluzba} {popis}".lower()
    ma_presun_alebo_ubyt = (dep_dt < start_dt) or any(
        k in spojeny_text for k in ("presun", "cesta", "km", "ubyt", "hotel", "nocľah", "noclah")
    )

    if weekday in (0, 4) and ma_presun_alebo_ubyt:
        vyzaduje_vynimku = True
        den_nazov = "Pondelok" if weekday == 0 else "Piatok"
        dovody.append(f"{den_nazov} je nastavený ako Home Office režim; terénny presun alebo odchýlka vyžaduje výnimku.")
        odporucania.append("Zvážte presun terénneho bloku na utorok–štvrtok alebo potvrďte výnimku.")

    if weekday in (5, 6):
        povolene_vikend = any(k in spojeny_text for k in ("supervíz", "superviz", "vzdeláv", "vzdelav", "kurz"))
        if not povolene_vikend:
            vyzaduje_vynimku = True
            dovody.append("Víkendová udalosť mimo supervízie, vzdelávania alebo kurzu vyžaduje potvrdenie výnimky.")

    trvanie_h = max(0.0, (end_dt - start_dt).total_seconds() / 3600.0)
    celkove_okno_h = max(trvanie_h, (end_dt - min(dep_dt, start_dt)).total_seconds() / 3600.0)
    if trvanie_h > 10.0 or celkove_okno_h > 10.0:
        vyzaduje_vynimku = True
        dovody.append(f"Prekročený denný strop 10 hodín (trvanie {trvanie_h:.1f} h, okno s odchodom {celkove_okno_h:.1f} h).")
        odporucania.append("Rozdeľte blok na viac dní alebo skráťte aktívne okno pod 10 hodín.")

    if dep_dt < start_dt:
        presun_h = (start_dt - dep_dt).total_seconds() / 3600.0
        if presun_h >= 4.0:
            odporucania.append(f"Presun trvá približne {presun_h:.1f} h – zvážte zreťazenie trás alebo ubytovanie.")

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
) -> dict[str, Any]:
    """Zapíše alebo aktualizuje udalosť v Google Kalendári a uloží väzbu v gcal_vazby."""
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    org_clean = str(organizacia or miesto or "Partner").strip()
    sluzba_clean = str(sluzba or "Služba").strip()
    miesto_clean = str(miesto or org_clean).strip()
    datum_clean = str(datum_str or dt.date.today().strftime("%Y-%m-%d")).strip()[:10]
    zac_clean = str(zaciatok_str or "09:00").strip()
    kon_clean = str(koniec_str or "15:00").strip()
    odch_clean = str(odchod_str or zac_clean).strip()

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
        krajina_kod=krajina_kod,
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
            krajina=krajina_kod,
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

    tz = _timezone_pre_krajinu(krajina_kod)
    start_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_clean, zac_clean, krajina=krajina_kod)).astimezone(tz)
    end_dt = dt.datetime.fromisoformat(_zostav_iso_cas(datum_clean, kon_clean, krajina=krajina_kod)).astimezone(tz)
    if end_dt <= start_dt:
        end_dt = start_dt + dt.timedelta(hours=4)

    popis_lines = [p for p in [popis, f"Odchod: {odch_clean}" if odch_clean else "", f"Zdroj: {zdroj_modul}"] if p]
    body = {
        "summary": f"{sluzba_clean} – {org_clean}".strip(" –"),
        "location": miesto_clean,
        "description": "\n".join(popis_lines),
        "start": {"dateTime": start_dt.isoformat(), "timeZone": tz.key},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": tz.key},
    }

    existujuce_id = ""
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.row_factory = None
            row = cur.execute(
                "SELECT gcal_event_id FROM gcal_vazby WHERE dedup_key = ? LIMIT 1",
                (dedup_key,),
            ).fetchone()
            if row and row[0]:
                existujuce_id = str(row[0]).strip()
    except Exception:
        existujuce_id = ""

    try:
        if existujuce_id:
            ev = service.events().update(calendarId=calendar_id, eventId=existujuce_id, body=body).execute()
        else:
            ev = service.events().insert(calendarId=calendar_id, body=body).execute()
        ev_id = str((ev or {}).get("id") or existujuce_id or "").strip()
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
            krajina=krajina_kod,
            sync_stav="SYNCHRONIZOVANE",
        )
        _zapis_notifikaciu_gcal(
            zona="ZELENÁ",
            typ_udalosti="SYNC GCAL",
            titulok=f"Synchronizované do Google Kalendára ({org_clean})",
            sprava=f"{datum_clean} ({zac_clean}–{kon_clean}) | {sluzba_clean}",
            zdroj_id=zdroj_id,
        )
        return {
            "ok": True,
            "blocked": False,
            "status": "SYNCHRONIZOVANE",
            "gcal_event_id": ev_id,
            "dedup_key": dedup_key,
            "url": gcal_url,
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
            krajina=krajina_kod,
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
) -> dict[str, Any]:
    """Vyhodnotí pravidlá, kolízie a odošle udalosť do Google Kalendára."""
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    org_clean = str(organizacia or miesto or "Partner").strip()
    sluzba_clean = str(sluzba or "Služba").strip()
    miesto_clean = str(miesto or org_clean).strip()
    datum_clean = str(datum_str or dt.date.today().strftime("%Y-%m-%d")).strip()[:10]
    zac_clean = str(zaciatok_str or "09:00").strip()
    kon_clean = str(koniec_str or "15:00").strip()
    odch_clean = str(odchod_str or zac_clean).strip()
    krajina_clean = str(krajina_kod or "SR").strip() or "SR"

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
        kol_res = skontroluj_kolizie_v_kalendari(
            datum_str=datum_clean,
            zaciatok_str=odch_clean or zac_clean,
            koniec_str=kon_clean,
            krajina_kod=krajina_clean,
            buffer_minut=buffer_minut,
        )
        if kol_res.get("ma_koliziu") and not potvrdenie_kolizie:
            kol_popis = ", ".join(
                f"{k.get('nazov')} ({k.get('od')}–{k.get('do')})"
                for k in (kol_res.get("kolizie") or [])
            )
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
                typ_udalosti="KOLÍZIA GCAL",
                titulok=f"Kolízia v kalendári ({org_clean})",
                sprava=f"{datum_clean} | Zistená kolízia: {kol_popis}",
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
                "message": f"Zistená kolízia v kalendári ({kol_popis}). Potvrďte výnimku alebo upravte čas.",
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
    )
    vysledok["dovody"] = dovody_vynimky
    vysledok["odporucania"] = odporucania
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
                f"{datum or dt.date.today().strftime('%Y-%m-%d')} {zaciatok or '09:00'}",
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
        datum_str=datum or dt.date.today().strftime("%Y-%m-%d"),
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
    )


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
            conn.row_factory = None
            cur = conn.cursor()
            rows = cur.execute(
                """
                SELECT zdroj_modul, zdroj_id, sluzba, organizacia, miesto, datum_akcie,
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
                    "zdroj_modul": r[0],
                    "zdroj_id": r[1],
                    "sluzba": r[2],
                    "organizacia": r[3],
                    "miesto": r[4],
                    "datum_akcie": r[5],
                    "zaciatok_cas": r[6],
                    "koniec_cas": r[7],
                    "odchod_cas": r[8],
                    "krajina": r[9],
                }
                for r in rows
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
            .list(calendarId=calendar_id, timeMin=t_min, timeMax=t_max, singleEvents=True)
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

        datum_akcie = s_raw[:10] if len(s_raw) >= 10 else dt.date.today().strftime("%Y-%m-%d")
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
            sluzba=summary or "Udalosť z kalendára",
            datum_akcie=datum_akcie,
            odchod_cas="",
            zaciatok_cas=_format_cas_z_iso(s_raw, "09:00"),
            koniec_cas=_format_cas_z_iso(e_raw, "11:00"),
            miesto=location,
            krajina="SR",
            sync_stav="SPRACOVANE_Z_GCAL",
        )
        _zapis_notifikaciu_gcal(
            zona="ŽLTÁ",
            typ_udalosti="SPÄTNÁ VÄZBA GCAL",
            titulok=f"Nová udalosť z Google Kalendára ({summary or ev_id})",
            sprava=f"Dátum {datum_akcie} | Odhad {hodiny_odhad} h | Miesto: {location or '-'}.",
            zdroj_id=None,
        )
        zname_event_ids.add(ev_id)
        spracovane_pocet += 1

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
            rows = conn.execute(
                """
                SELECT id, datum_akcie, odchod_cas, zaciatok_cas, koniec_cas,
                       organizacia, sluzba, miesto, krajina, sync_stav, gcal_event_id, aktualizovane
                FROM gcal_vazby
                ORDER BY id DESC
                LIMIT 100
                """
            ).fetchall()
        data = [dict(r) for r in rows]
    except Exception:
        data = []

    if not data:
        st.info("Zatiaľ nie sú zapísané žiadne kalendárové väzby.")
        return

    st.dataframe(pd.DataFrame(data), use_container_width=True, hide_index=True)
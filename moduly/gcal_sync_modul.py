# ==============================================================================
# moduly/gcal_sync_modul.py - GOOGLE KALENDÁR SYNCHRONIZÁCIA & SPÄTNÁ VÄZBA
# ==============================================================================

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
    u = str(krajina or "").upper()
    tz_name = "Europe/Prague" if ("ČR" in u or "CZ" in u or "CZK" in u) else "Europe/Bratislava"
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return dt.datetime.now().astimezone().tzinfo or dt.timezone.utc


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
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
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
    """
    Vytvorí autorizovaný klient Google Calendar API cez OAuth token/credentials
    alebo Service Account JSON.
    """
    if not GCAL_LIBS_AVAILABLE:
        return None, "Chýbajú knižnice google-api-python-client / google-auth / google-auth-oauthlib."

    sa_file = _najdi_subor(
        "ETIEN_GCAL_SERVICE_ACCOUNT_FILE",
        ["service_account.json", "Archív/service_account.json", "gcal_service_account.json"],
    )
    if sa_file:
        try:
            creds = service_account.Credentials.from_service_account_file(sa_file, scopes=SCOPES)
            service = build("calendar", "v3", credentials=creds, cache_discovery=False)
            return service, f"Pripojené cez Service Account ({os.path.basename(sa_file)})."
        except Exception as exc:
            return None, f"Chyba Service Account pripojenia: {exc}"

    token_file = _najdi_subor(
        "ETIEN_GCAL_TOKEN_FILE",
        ["token.json", "Archív/token.json", "gcal_token.json"],
    ) or os.path.join(BASE_DIR, "token.json")

    creds_file = _najdi_subor(
        "ETIEN_GCAL_CREDENTIALS_FILE",
        ["credentials.json", "Archív/credentials.json", "client_secret.json"],
    )

    creds: Any = None
    if os.path.exists(token_file):
        try:
            creds = Credentials.from_authorized_user_file(token_file, SCOPES)
        except Exception:
            creds = None

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            with open(token_file, "w", encoding="utf-8") as f:
                f.write(creds.to_json())
        except Exception:
            creds = None

    if not creds or not creds.valid:
        if allow_interactive_auth and creds_file and os.path.exists(creds_file):
            try:
                flow = InstalledAppFlow.from_client_secrets_file(creds_file, SCOPES)
                creds = flow.run_local_server(port=0)
                with open(token_file, "w", encoding="utf-8") as f:
                    f.write(creds.to_json())
            except Exception as exc:
                return None, f"Nepodarilo sa dokončiť OAuth prihlásenie: {exc}"
        else:
            return None, "Nie je aktívny Google token / credentials (nastavte token.json, credentials.json alebo service_account.json)."

    try:
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return service, "Pripojené k Google Kalendáru cez OAuth token."
    except Exception as exc:
        return None, f"Chyba pri vytváraní Google Calendar klienta: {exc}"


def _zostav_iso_cas(
    datum_str: str,
    cas_str: str,
    krajina: str = "SR",
    default_hod: int = 9,
    default_min: int = 0,
) -> str:
    d_clean = str(datum_str or "").strip()[:10]
    try:
        d_obj = dt.datetime.strptime(d_clean, "%Y-%m-%d").date()
    except Exception:
        d_obj = dt.date.today()

    c_clean = str(cas_str or "").strip()
    h_val, m_val = default_hod, default_min
    if ":" in c_clean:
        parts = c_clean.split(":", 1)
        try:
            h_val = max(0, min(23, int(parts[0])))
            m_val = max(0, min(59, int(parts[1][:2])))
        except Exception:
            pass

    tz = _timezone_pre_krajinu(krajina)
    start_local = dt.datetime.combine(d_obj, dt.time(h_val, m_val), tzinfo=tz)
    return start_local.isoformat(timespec="seconds")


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
    """Vygeneruje priamy odkaz na pridanie udalosti do Google Kalendára bez potreby API."""
    tz = _timezone_pre_krajinu(krajina_kod)
    start_iso = _zostav_iso_cas(datum_str, zaciatok_str, krajina=krajina_kod, default_hod=9, default_min=0)
    end_iso = _zostav_iso_cas(datum_str, koniec_str, krajina=krajina_kod, default_hod=15, default_min=0)
    dt_s = dt.datetime.fromisoformat(start_iso).astimezone(tz)
    dt_e = dt.datetime.fromisoformat(end_iso).astimezone(tz)
    if dt_e <= dt_s:
        dt_e = dt_s + dt.timedelta(hours=2)

    org_clean = str(organizacia or miesto or "Partner").strip()
    sluzba_clean = str(sluzba or "Služba").strip()
    summary = f"{sluzba_clean} – {org_clean}" if org_clean else sluzba_clean
    details = (
        f"Organizácia: {org_clean}\n"
        f"Služba: {sluzba_clean}\n"
        f"Miesto: {str(miesto or org_clean).strip()}\n"
        f"Navrhovaný čas odchodu: {str(odchod_str or zaciatok_str or '').strip()}\n"
        f"Entita / krajina: {krajina_kod}\n"
        f"{str(popis or '').strip()}"
    ).strip()

    params = {
        "action": "TEMPLATE",
        "text": summary,
        "dates": f"{dt_s.strftime('%Y%m%dT%H%M%S')}/{dt_e.strftime('%Y%m%dT%H%M%S')}",
        "details": details,
        "location": str(miesto or org_clean).strip(),
        "ctz": getattr(tz, "key", "Europe/Bratislava"),
    }
    return "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode(params)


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
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dedup_key) DO UPDATE SET
                    gcal_event_id = excluded.gcal_event_id,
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
    """
    Zapíše alebo aktualizuje udalosť v Google Kalendári a uloží väzbu v gcal_vazby.
    """
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    org_clean = str(organizacia or miesto or "Partner").strip()
    sluzba_clean = str(sluzba or "Služba").strip()
    miesto_clean = str(miesto or org_clean).strip()
    datum_clean = str(datum_str or dt.date.today().strftime("%Y-%m-%d")).strip()[:10]
    zac_clean = str(zaciatok_str or "09:00").strip()[:5]
    kon_clean = str(koniec_str or "15:00").strip()[:5]
    odch_clean = str(odchod_str or zac_clean).strip()[:5]

    dedup_key = hashlib.sha256(
        f"{zdroj_modul}|{zdroj_id}|{datum_clean}|{zac_clean}|{org_clean}|{sluzba_clean}".encode("utf-8")
    ).hexdigest()[:24]

    existing_event_id = ""
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT gcal_event_id FROM gcal_vazby WHERE dedup_key = ? LIMIT 1",
                (dedup_key,),
            ).fetchone()
            if row and row[0]:
                existing_event_id = str(row[0]).strip()
    except Exception:
        pass

    start_iso = _zostav_iso_cas(datum_clean, zac_clean, krajina=krajina_kod, default_hod=9, default_min=0)
    end_iso = _zostav_iso_cas(datum_clean, kon_clean, krajina=krajina_kod, default_hod=15, default_min=0)
    if end_iso <= start_iso:
        dt_start = dt.datetime.fromisoformat(start_iso)
        end_iso = (dt_start + dt.timedelta(hours=4)).isoformat(timespec="seconds")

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

    summary = f"{sluzba_clean} – {org_clean}" if org_clean else sluzba_clean
    description_lines = [
        f"Organizácia: {org_clean}",
        f"Služba: {sluzba_clean}",
        f"Miesto výkonu: {miesto_clean}",
        f"Navrhovaný čas odchodu: {odch_clean}",
        f"Čas služby: {zac_clean} – {kon_clean}",
        f"Entita / krajina: {krajina_kod}",
        f"Zdroj: {zdroj_modul} #{zdroj_id or ''}",
    ]
    if str(popis or "").strip():
        description_lines.append(str(popis).strip())
    description = "\n".join(description_lines).strip()

    event_body: dict[str, Any] = {
        "summary": summary,
        "location": miesto_clean,
        "description": description,
        "start": {"dateTime": start_iso},
        "end": {"dateTime": end_iso},
    }

    service, status_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
    if service is None:
        _uloz_alebo_aktualizuj_vazbu(
            dedup_key=dedup_key,
            gcal_event_id=existing_event_id,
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
            "event_id": existing_event_id,
            "dedup_key": dedup_key,
            "url": gcal_url,
            "message": f"Google Kalendár: podklad uložený (odchod {odch_clean}, {zac_clean}–{kon_clean}), čaká na prihlásenie ({status_msg}).",
        }

    try:
        if existing_event_id:
            updated = service.events().update(calendarId=calendar_id, eventId=existing_event_id, body=event_body).execute()
            ev_id = str(updated.get("id") or existing_event_id)
            akcia_txt = "aktualizovaná"
        else:
            created = service.events().insert(calendarId=calendar_id, body=event_body).execute()
            ev_id = str(created.get("id") or "")
            akcia_txt = "zapísaná"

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
            typ_udalosti="GOOGLE KALENDÁR",
            titulok=f"Google Kalendár: udalosť {akcia_txt} ({org_clean})",
            sprava=f"{sluzba_clean} | {datum_clean} | Odchod {odch_clean} | Čas {zac_clean}–{kon_clean} | {miesto_clean}.",
            zdroj_id=zdroj_id,
        )
        return {
            "ok": True,
            "event_id": ev_id,
            "dedup_key": dedup_key,
            "url": gcal_url,
            "message": f"Google Kalendár: udalosť {akcia_txt} ({datum_clean}, odchod {odch_clean}, {zac_clean}–{kon_clean}).",
        }
    except Exception as exc:
        _uloz_alebo_aktualizuj_vazbu(
            dedup_key=dedup_key,
            gcal_event_id=existing_event_id,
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
            "event_id": existing_event_id,
            "dedup_key": dedup_key,
            "url": gcal_url,
            "message": f"Google Kalendár: chyba zápisu ({exc}), väzba bola uložená.",
        }


def uloz_udalost_z_vyjazdu(
    vyjazd_id: int | None = None,
    blok: dict[str, Any] | None = None,
    krajina_kod: str = "SR",
    **kwargs: Any,
) -> dict[str, Any]:
    """Vstupný bod pre výjazdový modul po uložení v zelenej zóne."""
    b: dict[str, Any] = {**kwargs, **(blok or {})}
    return _odosli_udalost_do_google_kalendara(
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

    return _odosli_udalost_do_google_kalendara(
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
    )


vytvor_udalost_z_dopytu = uloz_udalost_z_dopytu
sync_outgoing_event = uloz_udalost_z_dopytu


def skontroluj_kolizie_v_kalendari(
    datum_str: str,
    zaciatok_str: str,
    koniec_str: str,
    krajina_kod: str = "SR",
    buffer_minut: int = 30,
) -> dict[str, Any]:
    """Skontroluje prekryv alebo príliš tesný odstup udalostí v Google Kalendári (vrátane rezervy)."""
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
            rows = conn.execute(
                "SELECT organizacia, sluzba, odchod_cas, zaciatok_cas, koniec_cas FROM gcal_vazby WHERE datum_akcie = ?",
                (str(datum_str or "")[:10],),
            ).fetchall()
            for r in rows:
                od_c = str(r["odchod_cas"] or r["zaciatok_cas"] or "09:00")[:5]
                do_c = str(r["koniec_cas"] or "11:00")[:5]
                try:
                    v_s = dt.datetime.fromisoformat(_zostav_iso_cas(datum_str, od_c, krajina=krajina_kod)).astimezone(tz)
                    v_e = dt.datetime.fromisoformat(_zostav_iso_cas(datum_str, do_c, krajina=krajina_kod)).astimezone(tz)
                    if v_s < req_end and v_e > req_start:
                        kolizie.append(
                            {
                                "zdroj": "gcal_vazby",
                                "nazov": f"{r['sluzba'] or 'Výjazd'} – {r['organizacia'] or ''}".strip(" –"),
                                "od": v_s.strftime("%H:%M"),
                                "do": v_e.strftime("%H:%M"),
                            }
                        )
                except Exception:
                    continue
    except Exception:
        pass

    return {"ma_koliziu": len(kolizie) > 0, "pocet": len(kolizie), "kolizie": kolizie}


def zosynchronizuj_cakajuce_vazby(limit: int = 25) -> dict[str, Any]:
    """Doplní do Google Kalendára udalosti uložené lokálne v stave CAKA_NA_PRIHLASENIE alebo CHYBA_SYNCHRONIZACIE."""
    init_gcal_db()
    service, status_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
    if service is None:
        return {"ok": False, "odoslane": 0, "message": f"Nie je možné odoslať čakajúce väzby: {status_msg}"}

    try:
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM gcal_vazby
                WHERE sync_stav IN ('CAKA_NA_PRIHLASENIE', 'CHYBA_SYNCHRONIZACIE', 'PRIPRAVENE')
                ORDER BY id ASC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            cakajuce = [dict(r) for r in rows]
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


def nacitaj_a_spracuj_spatnu_vazbu(dni_dozadu: int = 7, dni_dopredu: int = 30) -> dict[str, Any]:
    """
    Načíta udalosti z Google Kalendára, odfiltruje tie, ktoré už vytvoril systém v gcal_vazby,
    a odovzdá ich do vstup_brana.py (5-krokový motor) a fakturacia_modul.py (pre iDoklady).
    """
    init_gcal_db()
    calendar_id = str(os.getenv("ETIEN_GCAL_CALENDAR_ID") or "primary").strip() or "primary"
    service, status_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
    if service is None:
        return {"ok": False, "pocet": 0, "message": f"Spätná väzba z Google Kalendára neprebehla: {status_msg}"}

    zname_event_ids: set[str] = set()
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT gcal_event_id FROM gcal_vazby WHERE gcal_event_id IS NOT NULL AND gcal_event_id != ''"
            ).fetchall()
            zname_event_ids = {str(r[0]).strip() for r in rows if r and r[0]}
    except Exception:
        zname_event_ids = set()

    tz_local = _timezone_pre_krajinu("SR")
    now_local = dt.datetime.now(tz_local)
    time_min = (now_local - dt.timedelta(days=max(1, int(dni_dozadu)))).isoformat()
    time_max = (now_local + dt.timedelta(days=max(1, int(dni_dopredu)))).isoformat()

    try:
        events_resp = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=time_min,
                timeMax=time_max,
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
        items = events_resp.get("items") or []
    except Exception as exc:
        return {"ok": False, "pocet": 0, "message": f"Chyba pri čítaní Google Kalendára: {exc}"}

    externe_udalosti: list[dict[str, Any]] = []
    for ev in items:
        if not isinstance(ev, dict) or ev.get("status") == "cancelled":
            continue
        ev_id = str(ev.get("id") or "").strip()
        if not ev_id or ev_id in zname_event_ids:
            continue

        start_raw = str((ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or "")
        end_raw = str((ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date") or "")
        hodiny_odhad = 4.0
        try:
            if "T" in start_raw and "T" in end_raw:
                dt_s = dt.datetime.fromisoformat(start_raw)
                dt_e = dt.datetime.fromisoformat(end_raw)
                rozdiely_h = (dt_e - dt_s).total_seconds() / 3600.0
                if rozdiely_h > 0:
                    hodiny_odhad = round(rozdiely_h, 2)
        except Exception:
            pass

        summary = str(ev.get("summary") or "Udalosť z Google Kalendára").strip()
        desc = str(ev.get("description") or "").strip()
        loc = str(ev.get("location") or "").strip()
        org_email = str(((ev.get("organizer") or {}).get("email")) or "").strip()

        externe_udalosti.append(
            {
                "id": ev_id,
                "event_id": ev_id,
                "kanal": "gcal",
                "odosielatel": org_email or loc or "Google Kalendár",
                "predmet": summary,
                "location": loc,
                "cas_prijatia": start_raw or dt.datetime.now(tz_local).isoformat(timespec="seconds"),
                "hodiny": hodiny_odhad,
                "text": f"{summary}\n{loc}\n{desc}".strip(),
            }
        )

    spracovane: list[dict[str, Any]] = []
    if externe_udalosti and _vstup_brana is not None and hasattr(_vstup_brana, "spracuj_spatnu_vazbu_z_kalendara"):
        spracovane = _vstup_brana.spracuj_spatnu_vazbu_z_kalendara(externe_udalosti)
    else:
        spracovane = externe_udalosti

    podklady_vytvorene = 0
    if _fakturacia_modul is not None and hasattr(_fakturacia_modul, "spracuj_udalost_z_kalendara_pre_fakturaciu"):
        for sp in spracovane:
            res_f = _fakturacia_modul.spracuj_udalost_z_kalendara_pre_fakturaciu(sp)
            if res_f:
                podklady_vytvorene += 1

    if spracovane:
        _zapis_notifikaciu_gcal(
            zona="ŽLTÁ",
            typ_udalosti="SPÄTNÁ VÄZBA Z KALENDÁRA",
            titulok=f"Google Kalendár: spracovaných {len(spracovane)} nových/zmenených udalostí",
            sprava=f"Vytvorených alebo doplnených podkladov pre iDoklady: {podklady_vytvorene}.",
        )

    return {
        "ok": True,
        "pocet": len(spracovane),
        "podklady": podklady_vytvorene,
        "message": f"Google Kalendár skontrolovaný. Nové/zmenené udalosti: {len(spracovane)} | Podklady pre iDoklady: {podklady_vytvorene}.",
    }


def render() -> None:
    init_gcal_db()
    st.header("🗓️ Google Kalendár – Synchronizácia & Spätná väzba")
    st.caption(
        "Priamy zápis udalostí po zelenej zóne (služba, začiatok a koniec, miesto, organizácia, čas odchodu), "
        "kontrola kolízií, fronta čakajúcich väzieb a spätná väzba z Google Kalendára bez slučiek a duplicít."
    )

    service, status_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=False)
    if service is not None:
        st.success(f"🟢 {status_msg}")
    else:
        st.warning(f"🟠 {status_msg}")

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("🔄 Spätná väzba z GCal", use_container_width=True, type="primary"):
            res = nacitaj_a_spracuj_spatnu_vazbu()
            if res.get("ok"):
                st.success(res.get("message", "Hotovo."))
            else:
                st.warning(res.get("message", "Nepodarilo sa vykonať synchronizáciu."))
            st.rerun()
    with c2:
        if st.button("📤 Odoslať čakajúce väzby", use_container_width=True):
            res_q = zosynchronizuj_cakajuce_vazby()
            if res_q.get("ok"):
                st.success(res_q.get("message", "Hotovo."))
            else:
                st.warning(res_q.get("message", "Nepodarilo sa odoslať čakajúce väzby."))
            st.rerun()
    with c3:
        if st.button("🔐 Autorizovať OAuth", use_container_width=True):
            srv_auth, auth_msg = _ziskaj_gcal_sluzbu(allow_interactive_auth=True)
            if srv_auth is not None:
                st.success(f"🟢 {auth_msg}")
            else:
                st.error(auth_msg)
            st.rerun()

    st.markdown("---")
    st.subheader("➕ Rýchly zápis udalosti a kontrola kolízií")
    with st.form("gcal_rychly_zapis_form"):
        f1, f2, f3, f4 = st.columns([2, 2, 1.3, 1.2])
        org_in = f1.text_input("Organizácia / klient", placeholder="napr. DSS Partizánske")
        sluzba_in = f2.text_input("Služba / typ akcie", value="Supervízia")
        datum_in = f3.date_input("Dátum", value=dt.date.today())
        kraj_in = f4.selectbox("Krajina", ["SR", "ČR"], index=0)

        t1, t2, t3, t4 = st.columns([1.2, 1.2, 1.2, 2.4])
        odchod_in = t1.time_input("Odchod", value=dt.time(8, 0))
        zac_in = t2.time_input("Začiatok", value=dt.time(9, 0))
        kon_in = t3.time_input("Koniec", value=dt.time(13, 0))
        miesto_in = t4.text_input("Miesto výkonu", placeholder="napr. Partizánske")

        popis_in = st.text_input("Poznámka / podklad", placeholder="Voliteľná poznámka do popisu udalosti")
        sub_gcal = st.form_submit_button("📅 Skontrolovať kolízie a uložiť / odoslať")

        if sub_gcal:
            d_txt = datum_in.strftime("%Y-%m-%d")
            z_txt = zac_in.strftime("%H:%M")
            k_txt = kon_in.strftime("%H:%M")
            o_txt = odchod_in.strftime("%H:%M")
            kol = skontroluj_kolizie_v_kalendari(d_txt, o_txt, k_txt, krajina_kod=kraj_in, buffer_minut=30)
            if kol.get("ma_koliziu"):
                for k_item in kol.get("kolizie") or []:
                    st.warning(
                        f"⚠️ Možná kolízia ({k_item.get('zdroj')}): {k_item.get('nazov')} "
                        f"v čase {k_item.get('od')}–{k_item.get('do')} (vrátane rezervy)."
                    )
            res_u = _odosli_udalost_do_google_kalendara(
                zdroj_modul="gcal_sync_modul",
                zdroj_id=None,
                sluzba=sluzba_in,
                organizacia=org_in,
                miesto=miesto_in or org_in,
                datum_str=d_txt,
                zaciatok_str=z_txt,
                koniec_str=k_txt,
                odchod_str=o_txt,
                popis=popis_in,
                krajina_kod=kraj_in,
            )
            if res_u.get("ok"):
                st.success(res_u.get("message", "Udalosť bola zapísaná."))
            else:
                st.info(res_u.get("message", "Väzba bola uložená."))
            if res_u.get("url"):
                st.link_button("🔗 Otvoriť šablónu v Google Kalendári", res_u["url"])

    st.markdown("---")
    st.subheader("🔗 Prepojené udalosti a väzby (`gcal_vazby`)")
    try:
        with get_connection() as conn:
            df_vazby = pd.read_sql("SELECT * FROM gcal_vazby ORDER BY id DESC", conn)
    except Exception:
        df_vazby = pd.DataFrame()

    if df_vazby.empty:
        st.info("Zatiaľ nie sú zaevidované žiadne kalendárové väzby.")
    else:
        st.dataframe(df_vazby, use_container_width=True, hide_index=True)
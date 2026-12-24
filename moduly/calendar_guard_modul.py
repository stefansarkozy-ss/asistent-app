# ==============================================================================
# moduly/calendar_guard_modul.py - PRE-CHECK ZÁPISU DO KALENDÁRA
# Kolízie, travel buffer a optimistický concurrency token (ETag / verzia).
# Predvolený režim ostáva dry_run. Modul sám do Google Kalendára nezapisuje.
# ==============================================================================

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

PREDVOLENY_BUFFER_MIN = 30


def _cas(datum: str, hhmm: str) -> datetime | None:
    try:
        return datetime.strptime(f"{str(datum)[:10]} {str(hhmm)[:5]}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def vypocitaj_etag(zaznam: dict[str, Any] | None) -> str:
    data = zaznam if isinstance(zaznam, dict) else {}
    telo = {
        "id": str(data.get("id") or data.get("gcal_event_id") or ""),
        "datum": str(data.get("datum") or data.get("datum_akcie") or ""),
        "od": str(data.get("od") or data.get("cas") or data.get("zaciatok") or ""),
        "do": str(data.get("do") or data.get("koniec") or ""),
        "verzia": str(data.get("verzia") or data.get("version") or "1"),
        "miesto": str(data.get("miesto") or data.get("partner") or ""),
    }
    surove = json.dumps(telo, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(surove.encode("utf-8")).hexdigest()


def over_etag(ocakavany: str | None, aktualny_zaznam: dict[str, Any] | None) -> dict[str, Any]:
    aktualny = vypocitaj_etag(aktualny_zaznam)
    ocak = str(ocakavany or "").strip()
    if not ocak:
        return {"ok": True, "etag": aktualny, "dovod": ""}
    if ocak != aktualny:
        return {
            "ok": False,
            "etag": aktualny,
            "reason": "etag_mismatch",
            "dovod": "ETag/verzia sa zmenila. Zápis sa zastavil, treba znova načítať termín.",
        }
    return {"ok": True, "etag": aktualny, "dovod": ""}


def _okno_s_bufferom(
    datum: str,
    zaciatok: str,
    koniec: str,
    buffer_minut: int,
) -> tuple[datetime, datetime] | None:
    start = _cas(datum, zaciatok)
    end = _cas(datum, koniec)
    if start is None or end is None:
        return None
    if end <= start:
        end = start + timedelta(minutes=1)
    buf = max(0, int(buffer_minut))
    return start - timedelta(minutes=buf), end + timedelta(minutes=buf)


def kolizny_precheck(
    navrh: dict[str, Any] | None,
    existujuce: list[dict[str, Any]] | None = None,
    *,
    buffer_minut: int = PREDVOLENY_BUFFER_MIN,
    travel_buffer_min: int | None = None,
) -> dict[str, Any]:
    data = navrh if isinstance(navrh, dict) else {}
    datum = str(data.get("datum") or data.get("datum_akcie") or "")
    zaciatok = str(data.get("cas") or data.get("zaciatok") or data.get("cas_od") or "09:00")
    koniec = str(data.get("koniec") or data.get("cas_do") or "15:00")
    buffer = int(travel_buffer_min if travel_buffer_min is not None else buffer_minut)
    okno = _okno_s_bufferom(datum, zaciatok, koniec, buffer)
    kolizie: list[dict[str, Any]] = []
    if okno is None:
        return {
            "ok": False,
            "ma_koliziu": False,
            "kolizie": [],
            "buffer_minut": buffer,
            "dovod": "Chýba platný dátum alebo čas pre kolízny pre-check.",
        }
    req_start, req_end = okno
    for polozka in existujuce or []:
        if not isinstance(polozka, dict):
            continue
        p_datum = str(polozka.get("datum") or polozka.get("datum_akcie") or datum)
        p_od = str(polozka.get("od") or polozka.get("cas") or polozka.get("zaciatok") or "09:00")
        p_do = str(polozka.get("do") or polozka.get("koniec") or "15:00")
        p_okno = _okno_s_bufferom(p_datum, p_od, p_do, 0)
        if p_okno is None:
            continue
        ev_s, ev_e = p_okno
        if ev_s < req_end and ev_e > req_start:
            kolizie.append(
                {
                    "id": polozka.get("id") or polozka.get("gcal_event_id") or "",
                    "nazov": polozka.get("nazov") or polozka.get("miesto") or "Udalosť",
                    "od": p_od,
                    "do": p_do,
                    "etag": vypocitaj_etag(polozka),
                }
            )
    return {
        "ok": len(kolizie) == 0,
        "ma_koliziu": len(kolizie) > 0,
        "kolizie": kolizie,
        "buffer_minut": buffer,
        "dovod": "Termín koliduje s existujúcou udalosťou alebo travel bufferom." if kolizie else "",
    }


def zapis_povoleny(
    *,
    gcal_write_enabled: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
) -> bool:
    return gcal_write_enabled is True and dry_run is False and schvalene_clovekom is True


def priprav_zapis(
    navrh: dict[str, Any] | None,
    existujuce: list[dict[str, Any]] | None = None,
    *,
    ocakavany_etag: str | None = None,
    aktualny_zaznam: dict[str, Any] | None = None,
    buffer_minut: int = PREDVOLENY_BUFFER_MIN,
    gcal_write_enabled: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
    kolizia_potvrdena: bool = False,
) -> dict[str, Any]:
    """Pripraví rozhodnutie o zápise. Pri dry_run nikdy nepovolí zápis."""
    precheck = kolizny_precheck(navrh, existujuce, buffer_minut=buffer_minut)
    etag = over_etag(ocakavany_etag, aktualny_zaznam if aktualny_zaznam is not None else navrh)
    povolene = zapis_povoleny(
        gcal_write_enabled=gcal_write_enabled,
        dry_run=dry_run,
        schvalene_clovekom=schvalene_clovekom,
    )
    blokovane = (not etag["ok"]) or (precheck["ma_koliziu"] and not kolizia_potvrdena) or (not povolene)
    dovod = ""
    if dry_run is not False:
        dovod = "Zápis do kalendára je vypnutý (DRY-RUN)."
    elif not povolene:
        dovod = "Zápis vyžaduje gcal_write_enabled, dry_run=False a schválenie človekom."
    elif not etag["ok"]:
        dovod = str(etag.get("dovod") or "")
    elif precheck["ma_koliziu"] and not kolizia_potvrdena:
        dovod = str(precheck.get("dovod") or "")
    return {
        "ok": not blokovane,
        "zapis_povoleny": povolene and not blokovane,
        "dry_run": dry_run is not False,
        "precheck": precheck,
        "etag": etag,
        "dovod": dovod,
    }

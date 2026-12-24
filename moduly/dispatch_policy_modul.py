# ==============================================================================
# moduly/dispatch_policy_modul.py - DISPEČERSKÁ POLITIKA PRED ZÁPISOM
# Kolízny pre-check, travel buffer a ETag. Predvolene dry_run, bez zápisu do GCal.
# ==============================================================================

from __future__ import annotations

import os
import sqlite3
from typing import Any

from moduly.calendar_guard_modul import (
    PREDVOLENY_BUFFER_MIN,
    kolizny_precheck,
    over_pred_zapisom,
    priprav_zapis,
    vypocitaj_etag,
    vypocitaj_payload_hash_zapisu,
)
from pravidla import minuty_jazdy, rozhodnutie_dna

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREDVOLENA_DB = os.path.join(BASE_DIR, "asistent.db")


def travel_buffer_minut(km: Any = 0, rychlost_kmh: float = 70.0) -> int:
    try:
        vzdialenost = max(0.0, float(str(km or 0).replace(",", ".")))
    except (TypeError, ValueError):
        vzdialenost = 0.0
    try:
        jazda = int(minuty_jazdy(vzdialenost))
    except Exception:
        jazda = int(round((vzdialenost / max(1.0, float(rychlost_kmh))) * 60))
    return max(PREDVOLENY_BUFFER_MIN, jazda)


def vyhodnot_dispatch(
    navrh: dict[str, Any] | None,
    existujuce: list[dict[str, Any]] | None = None,
    *,
    dry_run: bool = True,
    gcal_write_enabled: bool = False,
    schvalene_clovekom: bool = False,
    ocakavany_etag: str | None = None,
    kolizia_potvrdena: bool = False,
    payload_hash: str | None = None,
    ocakavany_hash: str | None = None,
) -> dict[str, Any]:
    data = navrh if isinstance(navrh, dict) else {}
    buffer = travel_buffer_minut(data.get("km") or data.get("km_tam") or 0)
    precheck = kolizny_precheck(data, existujuce, travel_buffer_min=buffer)
    aktualny_hash = str(payload_hash or data.get("payload_hash") or "").strip() or vypocitaj_payload_hash_zapisu(data)
    ocak_hash = str(ocakavany_hash or aktualny_hash).strip()
    zapis = priprav_zapis(
        data,
        existujuce,
        ocakavany_etag=ocakavany_etag,
        aktualny_zaznam=data,
        buffer_minut=buffer,
        gcal_write_enabled=gcal_write_enabled,
        dry_run=dry_run is not False,
        schvalene_clovekom=schvalene_clovekom is True,
        kolizia_potvrdena=kolizia_potvrdena is True,
        ocakavany_hash=ocak_hash,
        aktualny_hash=aktualny_hash,
    )
    hash_zhoda = (not ocak_hash) or ocak_hash == aktualny_hash
    den = rozhodnutie_dna(data.get("datum") or data.get("datum_akcie"))
    return {
        "ok": bool(precheck.get("ok")) and (dry_run is not False or zapis.get("ok")) and hash_zhoda,
        "dry_run": dry_run is not False,
        "buffer_minut": buffer,
        "etag": vypocitaj_etag(data),
        "payload_hash": aktualny_hash,
        "hash_zhoda": hash_zhoda,
        "precheck": precheck,
        "zapis": zapis,
        "den": den,
        "dovod": zapis.get("dovod") or precheck.get("dovod") or "",
        "zapis_povoleny": bool(zapis.get("zapis_povoleny")) and hash_zhoda,
        "vysvetlenie": vysvetlenie_dispatch_hodnot(precheck, buffer, zapis, hash_zhoda, aktualny_hash),
    }


def vysvetlenie_dispatch_hodnot(
    precheck: dict[str, Any] | None,
    buffer: int,
    zapis: dict[str, Any] | None,
    hash_zhoda: bool,
    payload_hash: str,
) -> str:
    kontrola = precheck if isinstance(precheck, dict) else {}
    zapis_data = zapis if isinstance(zapis, dict) else {}
    hash_kratky = (payload_hash or "")[:12] or "—"
    if not hash_zhoda:
        return f"Náhľad sa zmenil (payload_hash {hash_kratky}). Dispatch treba prepočítať."
    if kontrola.get("ma_koliziu"):
        return (
            f"Kolízia termínu pri travel bufferi {buffer} min. "
            f"{kontrola.get('dovod') or ''} payload_hash {hash_kratky}."
        ).strip()
    if zapis_data.get("dry_run") is not False:
        return f"Termín je voľný. Travel buffer {buffer} min. Dry-run, kalendár sa nezapisuje. payload_hash {hash_kratky}."
    return str(zapis_data.get("dovod") or f"Travel buffer {buffer} min. payload_hash {hash_kratky}.")


def vysvetlenie_dispatch(vysledok: dict[str, Any] | None) -> str:
    data = vysledok if isinstance(vysledok, dict) else {}
    if data.get("vysvetlenie"):
        return str(data.get("vysvetlenie"))
    return vysvetlenie_dispatch_hodnot(
        data.get("precheck") if isinstance(data.get("precheck"), dict) else {},
        int(data.get("buffer_minut") or PREDVOLENY_BUFFER_MIN),
        data.get("zapis") if isinstance(data.get("zapis"), dict) else data,
        data.get("hash_zhoda") is not False,
        str(data.get("payload_hash") or ""),
    )


def _db_cesta(db_path: str | None = None) -> str:
    if db_path:
        return db_path
    try:
        from databaze import DB_PATH

        return str(DB_PATH)
    except Exception:
        return PREDVOLENA_DB


def nacitaj_lokalne_terminy(
    datum: str,
    *,
    db_path: str | None = None,
    vynechaj_id: Any = None,
) -> list[dict[str, Any]]:
    """Načíta lokálne termíny pre daný deň. Iba čítanie, bez zmeny schémy."""
    d_iso = str(datum or "")[:10]
    if not d_iso:
        return []
    conn = sqlite3.connect(_db_cesta(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    vysledky: list[dict[str, Any]] = []
    try:
        try:
            riadky = conn.execute(
                "SELECT * FROM dopyty WHERE datum_akcie = ?",
                (d_iso,),
            ).fetchall()
        except sqlite3.Error:
            riadky = []
        for riadok in riadky:
            data = dict(riadok)
            if vynechaj_id is not None and str(data.get("id")) == str(vynechaj_id):
                continue
            cas = str(data.get("cas") or "09:00")[:5]
            vysledky.append(
                {
                    "id": data.get("id"),
                    "datum": data.get("datum_akcie") or d_iso,
                    "od": cas,
                    "do": "15:00",
                    "cas": cas,
                    "miesto": data.get("miesto") or "",
                    "nazov": data.get("sluzby") or data.get("miesto") or "Dopyt",
                    "verzia": 1,
                }
            )
    finally:
        conn.close()
    return vysledky


def vyhodnot_pre_nahlad(
    navrh: dict[str, Any] | None,
    *,
    payload_hash: str | None = None,
    ocakavany_hash: str | None = None,
    existujuce: list[dict[str, Any]] | None = None,
    db_path: str | None = None,
    dry_run: bool = True,
    gcal_write_enabled: bool = False,
    schvalene_clovekom: bool = False,
) -> dict[str, Any]:
    data = dict(navrh or {})
    if payload_hash:
        data["payload_hash"] = payload_hash
    datum = str(data.get("datum") or data.get("datum_akcie") or "")
    terminy = existujuce if existujuce is not None else nacitaj_lokalne_terminy(datum, db_path=db_path)
    vysledok = vyhodnot_dispatch(
        data,
        terminy,
        dry_run=dry_run,
        gcal_write_enabled=gcal_write_enabled,
        schvalene_clovekom=schvalene_clovekom,
        payload_hash=payload_hash,
        ocakavany_hash=ocakavany_hash or payload_hash,
    )
    vysledok["guard"] = over_pred_zapisom(
        data,
        terminy,
        ocakavany_etag=vysledok.get("etag"),
        aktualny_zaznam=data,
        ocakavany_hash=ocakavany_hash or payload_hash or vysledok.get("payload_hash"),
        aktualny_hash=vysledok.get("payload_hash"),
        buffer_minut=int(vysledok.get("buffer_minut") or PREDVOLENY_BUFFER_MIN),
        gcal_write_enabled=gcal_write_enabled,
        dry_run=dry_run,
        schvalene_clovekom=schvalene_clovekom,
    )
    return vysledok

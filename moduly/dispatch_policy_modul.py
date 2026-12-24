# ==============================================================================
# moduly/dispatch_policy_modul.py - DISPEČERSKÁ POLITIKA PRED ZÁPISOM
# Kolízny pre-check, travel buffer a ETag. Predvolene dry_run, bez zápisu do GCal.
# ==============================================================================

from __future__ import annotations

from typing import Any

from moduly.calendar_guard_modul import (
    PREDVOLENY_BUFFER_MIN,
    kolizny_precheck,
    priprav_zapis,
    vypocitaj_etag,
)
from pravidla import minuty_jazdy, rozhodnutie_dna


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
) -> dict[str, Any]:
    data = navrh if isinstance(navrh, dict) else {}
    buffer = travel_buffer_minut(data.get("km") or data.get("km_tam") or 0)
    precheck = kolizny_precheck(data, existujuce, travel_buffer_min=buffer)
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
    )
    den = rozhodnutie_dna(data.get("datum") or data.get("datum_akcie"))
    return {
        "ok": bool(precheck.get("ok")) and (dry_run is not False or zapis.get("ok")),
        "dry_run": dry_run is not False,
        "buffer_minut": buffer,
        "etag": vypocitaj_etag(data),
        "precheck": precheck,
        "zapis": zapis,
        "den": den,
        "dovod": zapis.get("dovod") or precheck.get("dovod") or "",
        "zapis_povoleny": bool(zapis.get("zapis_povoleny")),
    }

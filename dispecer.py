# ==========================================
# dispecer.py - DISPEČER (plánovanie a zápis)
# Deterministický Python bez LLM a bez API kľúča.
# Google Kalendár sa zapisuje iba pri dry_run=False a schvalene_clovekom is True.
# Predvolený režim je dry_run=True. Modul nesiaha na asistent.db ani Archív/.
# ==========================================

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any


def _prve_neprazdne(data: dict[str, Any], *kluce: str) -> Any:
    for kluc in kluce:
        if kluc not in data:
            continue
        hodnota = data.get(kluc)
        if hodnota is None:
            continue
        if isinstance(hodnota, str) and not hodnota.strip():
            continue
        return hodnota
    return None


def _cislo(hodnota: Any, default: float = 0.0) -> float:
    try:
        if hodnota is None or isinstance(hodnota, bool):
            return float(default)
        return float(str(hodnota).strip().replace(",", "."))
    except (TypeError, ValueError):
        return float(default)


def _normalizuj_datum(hodnota: Any) -> str:
    text = str(hodnota or "").strip()
    if not text:
        return ""
    for vzor in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text[:10], vzor).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def _normalizuj_cas(hodnota: Any, predvolene: str = "09:00") -> str:
    text = str(hodnota or "").strip()
    if not text:
        return predvolene
    for vzor in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, vzor).strftime("%H:%M")
        except ValueError:
            continue
    return predvolene


def _koniec_z_hodin(datum: str, zaciatok: str, hodiny: float) -> str:
    try:
        start = datetime.strptime(f"{datum} {zaciatok}", "%Y-%m-%d %H:%M")
        return (start + timedelta(hours=max(0.5, hodiny or 1.0))).strftime("%H:%M")
    except ValueError:
        return "15:00"


def _priprav_plan(obj: dict[str, Any]) -> dict[str, Any]:
    partner = str(_prve_neprazdne(obj, "partner", "organizacia", "org", "miesto") or "").strip()
    miesto = str(_prve_neprazdne(obj, "miesto", "partner") or partner).strip()
    sluzba = str(_prve_neprazdne(obj, "sluzba", "sluzby") or "Supervízia").strip()
    datum = _normalizuj_datum(_prve_neprazdne(obj, "datum", "datum_akcie"))
    zaciatok = _normalizuj_cas(_prve_neprazdne(obj, "cas", "zaciatok", "sluzba_od"), "09:00")
    hodiny = max(0.0, _cislo(_prve_neprazdne(obj, "hodiny"), 0.0))
    koniec = _normalizuj_cas(_prve_neprazdne(obj, "koniec", "sluzba_do"), "") or _koniec_z_hodin(
        datum or datetime.now().strftime("%Y-%m-%d"),
        zaciatok,
        hodiny,
    )
    krajina = str(_prve_neprazdne(obj, "krajina") or "SK").strip()
    return {
        "partner": partner,
        "miesto": miesto,
        "sluzba": sluzba,
        "datum": datum,
        "zaciatok": zaciatok,
        "koniec": koniec,
        "hodiny": hodiny,
        "krajina": krajina,
        "nazov_udalosti": f"{sluzba} | {partner or miesto or 'Partner'}",
    }


def naplanuj_a_zapis(obj: dict[str, Any] | None, dry_run: bool = True) -> dict[str, Any]:
    """
    Naplánuje udalosť z objednávky.

    Bezpečnostná brzda:
    - dry_run=True (predvolené) nikdy nezapisuje do Google Kalendára
    - zápis je povolený iba keď dry_run=False a schvalene_clovekom is True
    """
    if not isinstance(obj, dict):
        obj = {}

    plan = _priprav_plan(obj)
    schvalene = obj.get("schvalene_clovekom") is True
    dry_run_aktivny = dry_run is not False

    vysledok: dict[str, Any] = {
        "ok": False,
        "dry_run": dry_run_aktivny,
        "schvalene_clovekom": schvalene,
        "zapisane_do_kalendara": False,
        "plan": plan,
        "dovod": "",
    }

    if not plan["datum"] or not plan["partner"]:
        vysledok["dovod"] = "Chýba dátum alebo partner; plán nie je kompletný."
        obj["dispecing"] = vysledok
        return obj

    if dry_run_aktivny:
        vysledok["ok"] = True
        vysledok["dovod"] = "dry_run=True: udalosť je iba naplánovaná, do Google Kalendára sa nezapisuje."
        obj["dispecing"] = vysledok
        return obj

    if not schvalene:
        vysledok["dovod"] = "Zápis do Google Kalendára je zablokovaný: schvalene_clovekom nie je True."
        obj["dispecing"] = vysledok
        return obj

    # Izolovaný modul nesmie volať gcal_sync_modul, lebo ten zapisuje do asistent.db.
    vysledok["dovod"] = (
        "Schválenie je True a dry_run=False, ale tento izolovaný Dispečer "
        "nezapisuje do Google Kalendára, kým nie je povolené napojenie bez zásahu do asistent.db."
    )
    obj["dispecing"] = vysledok
    return obj


if __name__ == "__main__":
    ukazka = {
        "partner": "Fiktívny partner Trnava",
        "miesto": "Trnava",
        "sluzba": "Individuálna supervízia (SI)",
        "datum": "2026-12-22",
        "cas": "09:00",
        "hodiny": 6,
        "krajina": "SK",
        "schvalene_clovekom": True,
    }
    vysledok = naplanuj_a_zapis(ukazka, dry_run=True)
    print(json.dumps(vysledok.get("dispecing"), ensure_ascii=False, indent=2))

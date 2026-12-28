# ==========================================
# dispecer.py - DISPEČER (plánovanie termínu)
# Deterministický Python bez LLM a bez API kľúča.
# Termín sa iba navrhne. Lokálny zápis ostáva v databáze.
# ==========================================

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from pravidla import (
    PREDVOLENA_CENA_NAFTY_EUR,
    PREDVOLENA_SPOTREBA,
    PREDVOLENE_PALIVO,
    minuty_jazdy,
    vypocitaj_naklady,
)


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


def _km_a_rezim(obj: dict[str, Any]) -> tuple[float, bool, bool]:
    """Vráti (km_tam, tam_a_spat, km_chyba). Nulu ani prázdnu trasu nedopočítava z času."""
    raw = _prve_neprazdne(obj, "km_tam", "vzdialenost_km", "km")
    km = _cislo(raw, 0.0) if raw is not None else 0.0
    tam_a_spat = obj.get("tam_a_spat") is True or obj.get("spatocna") in {1, True, "1"}
    if obj.get("tam_a_spat") is False or obj.get("spatocna") in {0, False, "0"}:
        tam_a_spat = False
    if raw is None and obj.get("tam_a_spat") is None and obj.get("spatocna") is None:
        tam_a_spat = True
    km_chyba = raw is None or km <= 0.0
    return max(0.0, km), bool(tam_a_spat), bool(km_chyba)


def _vypocet_trasy(obj: dict[str, Any], krajina: str) -> dict[str, Any]:
    km_tam, tam_a_spat, km_chyba = _km_a_rezim(obj)
    vysledok: dict[str, Any] = {
        "km_tam": km_tam,
        "tam_a_spat": tam_a_spat,
        "km_chyba": km_chyba,
        "trasa_oznacenie": "CHYBA_TRASY" if km_chyba else "OK",
        "uctovane_km": 0.0,
        "hodiny_cesty": None,
        "minuty_cesty": None,
        "naklad_phm": None,
        "cestovne": None,
        "spotreba_l_100km": PREDVOLENA_SPOTREBA,
        "palivo": PREDVOLENE_PALIVO,
        "cena_paliva": PREDVOLENA_CENA_NAFTY_EUR,
        "upozornenie": "",
    }
    if km_chyba:
        vysledok["upozornenie"] = (
            "Chýbajú kilometre alebo trasa. Čas cesty a náklady sa nepočítajú "
            "z časového okna ani tichým odhadom."
        )
        return vysledok

    naklady = vypocitaj_naklady(
        krajina,
        str(_prve_neprazdne(obj, "sluzba", "sluzby") or "Supervízia"),
        _prve_neprazdne(obj, "hodiny") or 0,
        km_tam,
        spatocna=tam_a_spat,
        spotreba_l_100km=PREDVOLENA_SPOTREBA,
        palivo=PREDVOLENE_PALIVO,
    )
    uctovane = float(naklady.get("uctovane_km") or 0.0)
    vysledok.update(
        {
            "uctovane_km": uctovane,
            "hodiny_cesty": naklady.get("hodiny_cesty"),
            "minuty_cesty": minuty_jazdy(uctovane),
            "naklad_phm": naklady.get("naklad_phm"),
            "cestovne": naklady.get("nahrada_za_km"),
            "spotreba_l_100km": naklady.get("spotreba_l_100km"),
            "cena_paliva": naklady.get("cena_paliva"),
            "mena": naklady.get("mena"),
        }
    )
    return vysledok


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
    trasa = _vypocet_trasy(obj, krajina)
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
        "trasa": trasa,
    }


def naplanuj_a_zapis(obj: dict[str, Any] | None, dry_run: bool = True) -> dict[str, Any]:
    """Naplánuje termín z objednávky. Nič sa nezapisuje mimo lokálnej databázy."""
    if not isinstance(obj, dict):
        obj = {}

    plan = _priprav_plan(obj)
    vysledok: dict[str, Any] = {
        "ok": False,
        "dry_run": True,
        "schvalene_clovekom": False,
        "zapisane_do_kalendara": False,
        "plan": plan,
        "dovod": "",
        "trasa": plan.get("trasa"),
    }

    if not plan["datum"] or not plan["partner"]:
        vysledok["dovod"] = "Chýba dátum alebo partner, preto sa termín ešte nedá naplánovať."
        obj["dispecing"] = vysledok
        return obj

    try:
        from moduly.dispatch_policy_modul import vyhodnot_pre_nahlad

        vysledok["dispatch_policy"] = vyhodnot_pre_nahlad(
            {
                **obj,
                "datum": plan.get("datum"),
                "cas": plan.get("zaciatok"),
                "koniec": plan.get("koniec"),
                "miesto": plan.get("miesto"),
                "partner": plan.get("partner"),
                "km": (plan.get("trasa") or {}).get("km_tam") or obj.get("km"),
            },
            payload_hash=str(obj.get("payload_hash") or ""),
            existujuce=obj.get("existujuce_terminy") if isinstance(obj.get("existujuce_terminy"), list) else None,
            dry_run=True,
            schvalene_clovekom=False,
        )
    except Exception:
        vysledok["dispatch_policy"] = {}

    vysledok["ok"] = True
    vysledok["dovod"] = "Termín je iba navrhnutý. Lokálny zápis ostáva v databáze."
    if (plan.get("trasa") or {}).get("km_chyba"):
        vysledok["dovod"] += " " + str((plan.get("trasa") or {}).get("upozornenie") or "")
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
        "km": 90,
        "tam_a_spat": True,
        "krajina": "SK",
        "schvalene_clovekom": True,
    }
    vysledok = naplanuj_a_zapis(ukazka, dry_run=True)
    print(json.dumps(vysledok.get("dispecing"), ensure_ascii=False, indent=2))

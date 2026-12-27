# ==========================================
# uctovnicka.py - ÚČTOVNÍČKA (deterministické vyúčtovanie)
# Bez LLM, bez API kľúča, bez zápisu do databázy.
# ==========================================

from __future__ import annotations

import json
import math
from typing import Any

from pravidla import (
    KONTROLA_MIN_HODINOVEHO_VYNOSU,
    KURZ_EUR_CZK,
    LEGISLATIVA,
    MIN_HODINOVY_VYNOS_EUR,
    kod_krajiny,
    minuty_jazdy,
    sadzba_za_hodinu,
    stravne_za_cas,
    km_efektivne,
    cas_efektivne,
    vypocitaj_spolocnu_ekonomiku,
)


def _hodiny_cesty_efektivne(obj: dict[str, Any], km_spolu: float) -> float:
    """Rovnaký efektívny čas cesty ako formulár: zadaný čas, inak cas_efektivne, inak km."""
    zadane = _prve_neprazdne(obj, "hodiny_cesty", "cas_cesta_h", "cas_cesta", "cestovny_cas")
    if zadane is not None and _cislo(zadane, 0.0) > 0.0:
        return round(_cislo(zadane, 0.0), 2)
    jednosmerne = _prve_neprazdne(obj, "cas_jednosmerne_h", "hodiny_cesty_jednosmerne")
    if jednosmerne is not None and _cislo(jednosmerne, 0.0) > 0.0:
        return cas_efektivne(jednosmerne, obj.get("tam_a_spat") is True)
    return round(minuty_jazdy(km_spolu) / 60.0, 2)


def _cislo(hodnota: Any, default: float = 0.0) -> float:
    if hodnota is None or isinstance(hodnota, bool):
        return float(default)
    if isinstance(hodnota, (int, float)):
        val = float(hodnota)
        return float(default) if (math.isnan(val) or math.isinf(val)) else val
    text = str(hodnota).strip().replace(",", ".")
    if not text:
        return float(default)
    try:
        val = float(text)
        return float(default) if (math.isnan(val) or math.isinf(val)) else val
    except ValueError:
        return float(default)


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


def _kod_krajiny_objednavky(obj: dict[str, Any]) -> str:
    raw = str(
        _prve_neprazdne(obj, "krajina", "stat", "country", "mena", "miesto", "partner") or "SK"
    ).strip()
    velke = raw.upper().replace("Č", "C")
    if velke in {"CZ", "CR", "CZE", "CZK"} or "CESK" in velke:
        return "ČR"
    if velke in {"SK", "SR", "SVK", "EUR"}:
        return "SR"
    return kod_krajiny(raw)


def _mena_pre_krajinu(kod: str) -> str:
    return "CZK" if kod == "ČR" else "EUR"


def _na_eur(suma: float, mena: str) -> float:
    if str(mena).upper() == "CZK":
        kurz = max(1.0, float(KURZ_EUR_CZK or 25.0))
        return round(suma / kurz, 2)
    return round(suma, 2)


def _zabezpec_validaciu(obj: dict[str, Any]) -> list[str]:
    validacia = obj.get("validacia")
    if not isinstance(validacia, dict):
        validacia = {}
        obj["validacia"] = validacia
    upozornenia = validacia.get("upozornenia")
    if not isinstance(upozornenia, list):
        upozornenia = []
        validacia["upozornenia"] = upozornenia
    return upozornenia


def vypocitaj_vyuctovanie(obj: dict[str, Any] | None) -> dict[str, Any]:
    """
    Vypočíta vyúčtovanie objednávky v zdieľanom slovníku.

    Mena: EUR pre SK/SR, CZK pre CZ/ČR.
    Položky: cena_sluzby, cestovne_naklady (zo vzdialenost_km), diety, celkom.
    Ak je hodinový výnos pod 50 €/h, doplní upozornenie do obj["validacia"]["upozornenia"].
    """
    if not isinstance(obj, dict):
        obj = {}

    if _cislo(_prve_neprazdne(obj, "hodiny"), 0.0) < 0.0 or _cislo(
        _prve_neprazdne(obj, "vzdialenost_km", "km", "km_tam"), 0.0
    ) < 0.0:
        upozornenia = _zabezpec_validaciu(obj)
        sprava = "Hodiny ani kilometre nesmú byť záporné. Do výpočtu idú ako nula."
        if sprava not in upozornenia:
            upozornenia.append(sprava)

    kod = _kod_krajiny_objednavky(obj)
    mena = _mena_pre_krajinu(kod)
    info = LEGISLATIVA.get(kod, LEGISLATIVA["SR"])

    sluzba = str(_prve_neprazdne(obj, "sluzba", "sluzby", "typ_sluzby") or "Supervízia").strip()
    hodiny = max(0.0, _cislo(_prve_neprazdne(obj, "hodiny"), 0.0))
    km_vstup = _prve_neprazdne(obj, "vzdialenost_km", "km", "km_tam")
    km_tam = max(0.0, _cislo(km_vstup, 0.0))
    km_chyba = km_vstup is None or km_tam <= 0.0
    km = km_tam
    if obj.get("tam_a_spat") is True and not km_chyba:
        km = km_efektivne(km_tam, True)

    sadzba = _cislo(_prve_neprazdne(obj, "hodinova_sadzba", "sadzba"), 0.0)
    if sadzba <= 0.0:
        sadzba = float(sadzba_za_hodinu(sluzba, kod))

    cena_sluzby_vstup = _prve_neprazdne(obj, "cena_sluzby")
    if cena_sluzby_vstup is None:
        cena_sluzby = round(hodiny * sadzba, 2)
    else:
        cena_sluzby = round(max(0.0, _cislo(cena_sluzby_vstup, 0.0)), 2)

    sadzba_km = _cislo(info.get("nahrada_za_km"), 0.0)
    if km_chyba:
        cestovne_naklady = 0.0
        hodiny_cesty = 0.0
        upozornenia_km = _zabezpec_validaciu(obj)
        sprava_km = "Chýbajú kilometre alebo trasa. Cestovné a čas cesty sa nepočítajú z časového okna."
        if sprava_km not in upozornenia_km:
            upozornenia_km.append(sprava_km)
    else:
        hodiny_cesty = _hodiny_cesty_efektivne(obj, km)
    hodiny_pre_diety = max(0.0, _cislo(_prve_neprazdne(obj, "hodiny_mimo", "hodiny_diety"), 0.0))
    if hodiny_pre_diety <= 0.0:
        hodiny_pre_diety = round(hodiny + hodiny_cesty, 2)
    diety = round(float(stravne_za_cas(kod, hodiny_pre_diety)), 2)

    ekonomika = vypocitaj_spolocnu_ekonomiku(
        krajina=kod,
        suma_sluzby=cena_sluzby,
        hodiny_sluzby=hodiny,
        hodiny_cesty=hodiny_cesty,
        kilometre_spolu=0.0 if km_chyba else km,
        ubytovanie=_cislo(_prve_neprazdne(obj, "ubytovanie"), 0.0),
        korekcia=0.0,
        uprava_ceny_casu_cesty=_cislo(
            _prve_neprazdne(obj, "uprava_ceny_casu_cesty", "uprava_cesta"),
            0.0,
        ),
        spotreba_l_100km=_prve_neprazdne(obj, "spotreba_l_100km", "spotreba"),
        cena_paliva=_prve_neprazdne(obj, "cena_paliva"),
        palivovy_rezim=True,
    )
    cestovne_naklady = float(ekonomika["naklad_km"])
    celkom = float(ekonomika["celkova_suma"])
    hodinovy_vynos = float(ekonomika["realny_hod_vynos"])
    hodinovy_vynos_eur = _na_eur(hodinovy_vynos, mena)
    min_vynos_eur = float(MIN_HODINOVY_VYNOS_EUR or 50.0)

    upozornenia = _zabezpec_validaciu(obj)
    if (
        KONTROLA_MIN_HODINOVEHO_VYNOSU
        and hodiny > 0.0
        and hodinovy_vynos_eur < min_vynos_eur
    ):
        sprava = (
            f"Hodinový výnos je pod cieľom {min_vynos_eur:g} €/h "
            f"(teraz {hodinovy_vynos_eur:.2f} €/h)."
        )
        if sprava not in upozornenia:
            upozornenia.append(sprava)

    vyuctovanie = {
        "krajina": "CZ" if kod == "ČR" else "SK",
        "mena": mena,
        "sluzba": sluzba,
        "hodiny": hodiny,
        "hodinova_sadzba": round(sadzba, 2),
        "vzdialenost_km": km_tam,
        "uctovane_km": km,
        "sadzba_km": sadzba_km,
        "cena_sluzby": cena_sluzby,
        "cestovne_naklady": cestovne_naklady,
        "hodiny_cesty": None if km_chyba else hodiny_cesty,
        "km_chyba": km_chyba,
        "diety": diety,
        "celkom": celkom,
        "hodinovy_vynos": hodinovy_vynos,
        "hodinovy_vynos_eur": hodinovy_vynos_eur,
        "min_hodinovy_vynos_eur": min_vynos_eur,
        "pod_minimalnym_vynosom": bool(
            KONTROLA_MIN_HODINOVEHO_VYNOSU and hodiny > 0.0 and hodinovy_vynos_eur < min_vynos_eur
        ),
    }

    obj["krajina"] = vyuctovanie["krajina"]
    obj["mena"] = mena
    obj["vzdialenost_km"] = km_tam
    obj["uctovane_km"] = km
    obj["vyuctovanie"] = vyuctovanie
    return obj


if __name__ == "__main__":
    ukazka = {
        "partner": "Fiktívny partner Trnava",
        "sluzba": "Individuálna supervízia (SI)",
        "datum": "2026-12-22",
        "hodiny": 6,
        "vzdialenost_km": 90,
        "krajina": "SK",
        "validacia": {"upozornenia": []},
    }
    vysledok = vypocitaj_vyuctovanie(ukazka)
    print(json.dumps(vysledok, ensure_ascii=False, indent=2))

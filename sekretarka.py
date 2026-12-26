# ==========================================
# sekretarka.py - SEKRETÁRKA (extrakcia objednávky)
# API kľúč sa číta iba z lokálneho .env alebo z os.getenv.
# Nevytvára kľúče, proxy ani cloudové služby.
# ==========================================

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")

AKCEPTOVANE_PREMENNE: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "GOOGLE_API_KEY",
    "XAI_API_KEY",
)


def _nacitaj_lokalne_env(cesta: str | None = None) -> None:
    """Načíta KEY=VALUE z lokálneho .env bez prepísania už nastavených premenných."""
    cesta = cesta or ENV_PATH
    if not os.path.isfile(cesta):
        return
    try:
        with open(cesta, encoding="utf-8-sig") as subor:
            riadky = subor.readlines()
    except OSError:
        return
    for riadok in riadky:
        text = riadok.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        kluc, hodnota = text.split("=", 1)
        kluc = kluc.strip()
        hodnota = hodnota.strip().strip("'").strip('"')
        if kluc and kluc not in os.environ:
            os.environ[kluc] = hodnota


def _najdi_api_kluc() -> tuple[str, str]:
    """Vráti (názov_premennej, hodnota). Hodnota je prázdna, ak kľúč chýba."""
    _nacitaj_lokalne_env()
    for nazov in AKCEPTOVANE_PREMENNE:
        hodnota = str(os.getenv(nazov) or "").strip()
        if hodnota:
            return nazov, hodnota
    return "", ""


def _prazdna_objednavka(surovy_text: str) -> dict[str, Any]:
    return {
        "partner": "",
        "miesto": "",
        "sluzba": "",
        "datum": "",
        "cas": "",
        "hodiny": 0.0,
        "km": 0.0,
        "vzdialenost_km": 0.0,
        "krajina": "",
        "mena": "",
        "surovy_text": str(surovy_text or ""),
        "schvalene_clovekom": False,
        "poznamka": "",
    }


def _chyba(
    surovy_text: str,
    *,
    chyba: str,
    sprava: str,
    chyba_premenna: str = "",
) -> dict[str, Any]:
    objednavka = _prazdna_objednavka(surovy_text)
    vysledok: dict[str, Any] = {
        "ok": False,
        "chyba": chyba,
        "sprava": sprava,
        "objednavka": objednavka,
    }
    if chyba_premenna:
        vysledok["chyba_premenna"] = chyba_premenna
        vysledok["akceptovane_premenne"] = list(AKCEPTOVANE_PREMENNE)
    return vysledok


def _chyba_kluca(surovy_text: str) -> dict[str, Any]:
    return _chyba(
        surovy_text,
        chyba="CHYBAJUCI_API_KLUC",
        chyba_premenna="GEMINI_API_KEY",
        sprava=(
            "Chýba prístupový kľúč k službe na čítanie objednávky. "
            "Doplňte GEMINI_API_KEY do lokálneho súboru .env alebo do nastavení počítača."
        ),
    )


def _kluc_vyzera_neplatne(hodnota: str) -> bool:
    text = str(hodnota or "").strip()
    if len(text) < 12:
        return True
    if " " in text:
        return True
    nizke = text.lower()
    return nizke in {"your_api_key", "changeme", "placeholder", "xxx", "gemini_api_key"}


def _cislo(hodnota: Any, default: float = 0.0) -> float:
    try:
        if hodnota is None or isinstance(hodnota, bool):
            return float(default)
        return float(str(hodnota).strip().replace(",", "."))
    except (TypeError, ValueError):
        return float(default)


def _normalizuj_vystup(surovy_text: str, data: dict[str, Any] | None) -> dict[str, Any]:
    zdroj = data if isinstance(data, dict) else {}
    krajina_raw = str(zdroj.get("krajina") or "").strip().upper().replace("Č", "C")
    if krajina_raw in {"CZ", "CR", "CZE", "CZK"}:
        krajina = "CZ"
        mena = "CZK"
    elif krajina_raw in {"SK", "SR", "SVK", "EUR"}:
        krajina = "SK"
        mena = "EUR"
    else:
        krajina = str(zdroj.get("krajina") or "").strip()
        mena = str(zdroj.get("mena") or "").strip().upper()
    km = max(0.0, _cislo(zdroj.get("vzdialenost_km", zdroj.get("km")), 0.0))
    datum_txt = str(zdroj.get("datum") or "").strip()
    if not datum_txt:
        try:
            from pravidla import najdi_datum_v_texte

            najdeny = najdi_datum_v_texte(surovy_text)
            if najdeny is not None:
                datum_txt = najdeny.isoformat()
        except Exception:
            datum_txt = ""
    objednavka = {
        "partner": str(zdroj.get("partner") or zdroj.get("miesto") or "").strip(),
        "miesto": str(zdroj.get("miesto") or zdroj.get("partner") or "").strip(),
        "sluzba": str(zdroj.get("sluzba") or "").strip(),
        "datum": datum_txt,
        "cas": str(zdroj.get("cas") or "").strip(),
        "hodiny": max(0.0, _cislo(zdroj.get("hodiny"), 0.0)),
        "km": km,
        "vzdialenost_km": km,
        "krajina": krajina,
        "mena": mena,
        "surovy_text": str(surovy_text or ""),
        "schvalene_clovekom": False,
        "poznamka": str(zdroj.get("poznamka") or "").strip(),
    }
    missing: list[str] = []
    if not objednavka["partner"]:
        missing.append("partner")
    if not objednavka["sluzba"]:
        missing.append("sluzba")
    if not objednavka["datum"]:
        missing.append("datum")
    if objednavka["hodiny"] <= 0:
        missing.append("hodiny")
    flags: list[str] = []
    if not objednavka["krajina"]:
        flags.append("CHYBA_KRAJINA")
    text = str(surovy_text or "").lower()
    if ("trnava" in text or "bratislava" in text) and ("brno" in text or "praha" in text):
        flags.append("NEJASNA_LOKALITA_SR_CZ")
    vstup_hash = hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()
    return {
        "ok": True,
        "objednavka": objednavka,
        **objednavka,
        "missing_fields": missing,
        "ambiguity_flags": flags,
        "vstup_hash": vstup_hash,
        "hold": bool(missing),
    }


def _prompt(surovy_text: str) -> str:
    return (
        "Extrahuj objednávku z textu a vráť iba JSON objekt s kľúčmi: "
        "partner, miesto, sluzba, datum (YYYY-MM-DD), cas (HH:MM), hodiny, "
        "vzdialenost_km, krajina (SK alebo CZ), poznamka.\n\n"
        f"Text:\n{surovy_text}"
    )


def _volaj_gemini(api_key: str, surovy_text: str) -> dict[str, Any]:
    import requests

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-3.5-flash-lite:generateContent"
    )
    odpoved = requests.post(
        url,
        params={"key": api_key},
        json={"contents": [{"parts": [{"text": _prompt(surovy_text)}]}]},
        timeout=30,
    )
    odpoved.raise_for_status()
    payload = odpoved.json()
    text = (
        payload.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "")
    )
    return _parsuj_json_objekt(text)


def _volaj_openai_kompatibilne(api_key: str, surovy_text: str, url: str, model: str) -> dict[str, Any]:
    import requests

    odpoved = requests.post(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "Vráť iba JSON objekt objednávky."},
                {"role": "user", "content": _prompt(surovy_text)},
            ],
        },
        timeout=30,
    )
    odpoved.raise_for_status()
    payload = odpoved.json()
    text = payload.get("choices", [{}])[0].get("message", {}).get("content", "")
    return _parsuj_json_objekt(text)


def _parsuj_json_objekt(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("API nevrátilo JSON objekt.")
    return data


RYCHLE_SABLONY: dict[str, dict[str, Any]] = {
    "SR Trnava SI": {
        "partner": "Trnava",
        "miesto": "Trnava",
        "sluzba": "Individuálna supervízia (SI)",
        "cas": "09:00",
        "hodiny": 6,
        "vzdialenost_km": 90,
        "tam_a_spat": True,
        "krajina": "SK",
    },
    "SR Piešťany SS": {
        "partner": "Piešťany",
        "miesto": "Piešťany",
        "sluzba": "Skupinová supervízia (SS)",
        "cas": "09:00",
        "hodiny": 6,
        "vzdialenost_km": 160,
        "tam_a_spat": True,
        "krajina": "SK",
    },
    "CZ Brno SI": {
        "partner": "Brno",
        "miesto": "Brno",
        "sluzba": "Individuálna supervízia (SI)",
        "cas": "09:00",
        "hodiny": 6,
        "vzdialenost_km": 130,
        "tam_a_spat": True,
        "krajina": "CZ",
    },
    "CZ Praha SS": {
        "partner": "Praha",
        "miesto": "Praha",
        "sluzba": "Skupinová supervízia (SS)",
        "cas": "09:00",
        "hodiny": 6,
        "vzdialenost_km": 330,
        "tam_a_spat": True,
        "krajina": "CZ",
    },
}


def simuluj_zo_sablony(nazov: str, datum: str = "2026-12-22") -> dict[str, Any]:
    """Rýchla šablóna bez API kľúča. Výstup ostáva v režime simulácie / DRY-RUN."""
    data = dict(RYCHLE_SABLONY.get(str(nazov or "").strip()) or RYCHLE_SABLONY["SR Trnava SI"])
    data["datum"] = str(datum or "2026-12-22")
    data["poznamka"] = f"SABLONA: {nazov}"
    text = (
        f"SABLONA {nazov}: {data['sluzba']} v {data['miesto']}, "
        f"{data['hodiny']} hodín, {data['datum']}."
    )
    vysledok = _normalizuj_vystup(text, data)
    vysledok["objednavka"]["tam_a_spat"] = True
    vysledok["tam_a_spat"] = True
    vysledok["simulacia"] = True
    vysledok["sablona"] = True
    vysledok["rezim"] = "[SIMULÁCIA]"
    vysledok["sprava"] = "Rýchla šablóna. API kľúč sa nepoužil. Ostáva DRY-RUN."
    return vysledok


def simuluj_objednavku(krajina: str = "SK", scenar: str = "ok") -> dict[str, Any]:
    """Vráti označenú simuláciu objednávky bez API kľúča a bez volania služby."""
    kod = str(krajina or "SK").strip().upper().replace("Č", "C")
    typ = str(scenar or "ok").strip().lower()
    if kod in {"CZ", "CR", "CZE", "CZK"}:
        data = {
            "partner": "Simulovaný partner Brno",
            "miesto": "Brno",
            "sluzba": "Individuálna supervízia (SI)",
            "datum": "2026-12-22",
            "cas": "09:00",
            "hodiny": 6,
            "vzdialenost_km": 130,
            "krajina": "CZ",
            "poznamka": "SIMULACIA: vzorový dopyt CZ, bez API kľúča.",
        }
        text = "SIMULÁCIA CZ: utorok, individuálna supervízia v Brne, 6 hodín."
    else:
        data = {
            "partner": "Simulovaný partner Trnava",
            "miesto": "Trnava",
            "sluzba": "Individuálna supervízia (SI)",
            "datum": "2026-12-22",
            "cas": "09:00",
            "hodiny": 6,
            "vzdialenost_km": 90,
            "krajina": "SK",
            "poznamka": "SIMULACIA: vzorový dopyt SR, bez API kľúča.",
        }
        text = "SIMULÁCIA SR: utorok, individuálna supervízia v Trnave, 6 hodín."
    if typ == "piatok":
        data["datum"] = "2026-12-18"
        text = text.replace("utorok", "piatok")
    elif typ == "vikend":
        data["datum"] = "2026-12-19"
        data["sluzba"] = "Konzultácia"
        text = "SIMULÁCIA: sobota, konzultácia, návrh náhradného termínu."
    elif typ == "hold":
        data["partner"] = ""
        data["miesto"] = ""
        data["datum"] = ""
        data["hodiny"] = 0
        text = "SIMULÁCIA HOLD: neúplný dopyt bez partnera, dátumu a hodín."
    elif typ == "mena":
        data["mena"] = "CZK" if data.get("krajina") == "SK" else "EUR"
        text = text + " mena nesedí s krajinou."
    vysledok = _normalizuj_vystup(text, data)
    if typ == "mena":
        vysledok["mena"] = data["mena"]
        vysledok["objednavka"]["mena"] = data["mena"]
    vysledok["simulacia"] = True
    vysledok["rezim"] = "[SIMULÁCIA]"
    vysledok["sprava"] = "Toto je simulácia. API kľúč sa nepoužil."
    return vysledok


def extrahuj_objednavku(surovy_text: str) -> dict[str, Any]:
    """
    Z textu vytiahne zdieľaný slovník objednávka.
    Ak vstup alebo kľúč chýba, nespadne a vráti zrozumiteľnú slovenskú hlášku.
    """
    text = str(surovy_text or "").strip()
    if not text:
        return _chyba(
            text,
            chyba="PRAZDNY_VSTUP",
            sprava="Najprv vložte text objednávky. Prázdny formulár sa nespracúva.",
        )

    from moduly.citlivost_modul import priprav_text_na_spracovanie

    kontrola = priprav_text_na_spracovanie(text)
    if not kontrola.get("povolene"):
        return _chyba(
            "",
            chyba="CITLIVE_UDAJE",
            sprava=str(kontrola.get("dovod") or "Citlivý obsah vyžaduje ručné spracovanie mimo AI."),
        )
    text = str(kontrola.get("text") or text)

    nazov, kluc = _najdi_api_kluc()
    if not kluc:
        return _chyba_kluca(text)
    if _kluc_vyzera_neplatne(kluc):
        return _chyba(
            text,
            chyba="NEPLATNY_API_KLUC",
            chyba_premenna=nazov or "GEMINI_API_KEY",
            sprava=(
                "Prístupový kľúč vyzerá neplatne. Skontrolujte GEMINI_API_KEY "
                "v lokálnom súbore .env. Kľúč sa nikam neukladá ani nevypisuje."
            ),
        )

    try:
        if nazov in {"GEMINI_API_KEY", "GOOGLE_API_KEY"}:
            data = _volaj_gemini(kluc, text)
        elif nazov == "XAI_API_KEY":
            data = _volaj_openai_kompatibilne(
                kluc, text, "https://api.x.ai/v1/chat/completions", "grok-2-latest"
            )
        else:
            data = _volaj_openai_kompatibilne(
                kluc, text, "https://api.openai.com/v1/chat/completions", "gpt-4o-mini"
            )
        vysledok = _normalizuj_vystup(text, data)
        vysledok["simulacia"] = False
        vysledok["rezim"] = "[LIVE_DRY_RUN]"
        return vysledok
    except Exception as exc:
        nazov_chyby = type(exc).__name__
        text_chyby = str(exc).lower()
        if "timeout" in nazov_chyby.lower() or "timed out" in text_chyby:
            return _chyba(
                text,
                chyba="TIMEOUT",
                chyba_premenna=nazov,
                sprava="Služba na čítanie objednávky neodpovedala včas. Skúste to o chvíľu znova.",
            )
        if "401" in text_chyby or "403" in text_chyby or "unauthorized" in text_chyby or "invalid" in text_chyby:
            return _chyba(
                text,
                chyba="NEPLATNY_API_KLUC",
                chyba_premenna=nazov or "GEMINI_API_KEY",
                sprava="Prístupový kľúč služba odmietla. Skontrolujte GEMINI_API_KEY v lokálnom súbore .env.",
            )
        if isinstance(exc, (json.JSONDecodeError, ValueError, KeyError, IndexError, TypeError)):
            return _chyba(
                text,
                chyba="NEVALIDNE_DATA",
                chyba_premenna=nazov,
                sprava="Z odpovede sa nepodarilo prečítať objednávku. Skúste text upraviť a odoslať znova.",
            )
        return _chyba(
            text,
            chyba="CHYBA_EXTRAKCIE",
            chyba_premenna=nazov,
            sprava="Objednávku sa teraz nepodarilo prečítať. Skúste to znova neskôr.",
        )


if __name__ == "__main__":
    # Lokálny test bez plateného API: v tomto procese ignorujeme .env aj kľúče.
    ENV_PATH = os.path.join(BASE_DIR, ".env.test-neexistuje")
    for nazov in AKCEPTOVANE_PREMENNE:
        os.environ.pop(nazov, None)
    vysledok = extrahuj_objednavku(
        "Dopyt: individuálna supervízia v Trnave 22.12.2026 o 9:00, 6 hodín, 90 km."
    )
    print(json.dumps(vysledok, ensure_ascii=False, indent=2))
    assert vysledok.get("ok") is False
    assert vysledok.get("chyba") == "CHYBAJUCI_API_KLUC"
    assert vysledok.get("chyba_premenna") in {"GEMINI_API_KEY", "OPENAI_API_KEY"}
    assert isinstance(vysledok.get("objednavka"), dict)
    print("TEST_OK: chýbajúci kľúč vrátil štruktúrovanú chybu bez volania API.")

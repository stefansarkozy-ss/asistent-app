# ==========================================
# sekretarka.py - SEKRETÁRKA (extrakcia objednávky)
# API kľúč sa číta iba z lokálneho .env alebo z os.getenv.
# Nevytvára kľúče, proxy ani cloudové služby.
# ==========================================

from __future__ import annotations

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
        with open(cesta, encoding="utf-8") as subor:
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


def _chyba_kluca(surovy_text: str) -> dict[str, Any]:
    objednavka = _prazdna_objednavka(surovy_text)
    return {
        "ok": False,
        "chyba": "CHYBAJUCI_API_KLUC",
        "chyba_premenna": "GEMINI_API_KEY",
        "akceptovane_premenne": list(AKCEPTOVANE_PREMENNE),
        "sprava": (
            "Chýba API kľúč. Doplňte GEMINI_API_KEY alebo OPENAI_API_KEY "
            "do lokálneho súboru .env alebo do premenných prostredia."
        ),
        "objednavka": objednavka,
    }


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
    objednavka = {
        "partner": str(zdroj.get("partner") or zdroj.get("miesto") or "").strip(),
        "miesto": str(zdroj.get("miesto") or zdroj.get("partner") or "").strip(),
        "sluzba": str(zdroj.get("sluzba") or "").strip(),
        "datum": str(zdroj.get("datum") or "").strip(),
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
    return {"ok": True, "objednavka": objednavka, **objednavka}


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
        "gemini-2.0-flash:generateContent"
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


def extrahuj_objednavku(surovy_text: str) -> dict[str, Any]:
    """
    Z textu vytiahne zdieľaný slovník objednávka.
    Ak API kľúč chýba, nespadne a vráti štruktúrovanú chybu s názvom premennej.
    """
    text = str(surovy_text or "").strip()
    nazov, kluc = _najdi_api_kluc()
    if not kluc:
        return _chyba_kluca(text)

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
        return _normalizuj_vystup(text, data)
    except Exception as exc:
        objednavka = _prazdna_objednavka(text)
        return {
            "ok": False,
            "chyba": "CHYBA_EXTRAKCIE",
            "chyba_premenna": nazov,
            "sprava": f"Extrakcia zlyhala: {type(exc).__name__}: {exc}",
            "objednavka": objednavka,
            **objednavka,
        }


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

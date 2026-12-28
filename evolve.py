# ==========================================
# evolve.py - v4/v5 návrhy, Action Packet a tieňové testy
# Izolovaný Python bez LLM. Nesmie siahať na asistent.db, dopyty.db ani Archív/.
# Kalendár ostáva v dry_run=True a schvalene_clovekom=False.
# ==========================================

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from pravidla import (
    KM_TAM,
    LEGISLATIVA,
    MEDZI_UZLY_KM,
    ako_datum,
    kod_krajiny,
    najdi_trasu,
    vypocitaj_naklady,
)
from validator import skontroluj_objednavku

STAV_DRAFT = "DRAFT"
STAV_REVIEW = "REVIEW_REQUIRED"
STAV_APPROVED = "APPROVED_DRY_RUN"
STAV_ARCHIVED = "ARCHIVED"
STAV_HOLD = "HOLD"

REZIM_SIMULACIA = "[SIMULÁCIA]"
REZIM_LIVE = "[LIVE_DRY_RUN]"

PRECHODY: dict[str, tuple[str, ...]] = {
    STAV_DRAFT: (STAV_REVIEW, STAV_HOLD, STAV_APPROVED),
    STAV_HOLD: (STAV_REVIEW, STAV_DRAFT),
    STAV_REVIEW: (STAV_APPROVED, STAV_HOLD, STAV_DRAFT),
    STAV_APPROVED: (STAV_ARCHIVED, STAV_REVIEW),
    STAV_ARCHIVED: (),
}

POPISY_POLI: dict[str, str] = {
    "partner": "partner alebo miesto",
    "sluzba": "typ služby",
    "datum": "dátum",
    "hodiny": "počet hodín",
    "krajina": "krajina SR alebo CZ",
    "mena": "mena EUR alebo CZK",
}


def hash_vstupu(surovy_text: str) -> str:
    """SHA-256 odtlačok normalizovaného vstupu."""
    text = " ".join(str(surovy_text or "").strip().lower().split())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def rezim_behu(simulacia: bool) -> str:
    return REZIM_SIMULACIA if simulacia else REZIM_LIVE


def _prve(data: dict[str, Any], *kluce: str) -> Any:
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


def diagnostika_extrakcie(obj: dict[str, Any] | None, surovy_text: str = "") -> dict[str, Any]:
    data = obj if isinstance(obj, dict) else {}
    missing: list[str] = []
    if not str(data.get("partner") or data.get("miesto") or "").strip():
        missing.append("partner")
    if not str(data.get("sluzba") or "").strip():
        missing.append("sluzba")
    if not str(data.get("datum") or "").strip():
        missing.append("datum")
    try:
        hodiny = float(data.get("hodiny") or 0)
    except (TypeError, ValueError):
        hodiny = 0.0
    if hodiny <= 0:
        missing.append("hodiny")

    flags: list[str] = []
    text = f"{surovy_text} {data.get('surovy_text') or ''} {data.get('poznamka') or ''}".lower()
    krajina = str(data.get("krajina") or "").strip()
    mena = str(data.get("mena") or "").strip().upper()
    if not krajina:
        flags.append("CHYBA_KRAJINA")
    if ("trnava" in text or "bratislava" in text or "žilina" in text or "zilina" in text) and (
        "brno" in text or "praha" in text
    ):
        flags.append("NEJASNA_LOKALITA_SR_CZ")
    if mena in {"EUR", "€"} and krajina in {"CZ", "ČR", "CR"}:
        flags.append("MENA_NESEDI")
    if mena in {"CZK", "KČ", "KC"} and krajina in {"SK", "SR"}:
        flags.append("MENA_NESEDI")
    if data.get("datum") and ako_datum(data.get("datum")) is None:
        flags.append("NEJASNY_DATUM")
    if "alebo" in text or "asi" in text or "niekedy" in text:
        flags.append("NEJASNY_TEXT")
    return {
        "missing_fields": missing,
        "ambiguity_flags": flags,
        "vstup_hash": hash_vstupu(surovy_text or str(data.get("surovy_text") or "")),
    }


def dopln_validaciu(validacia: dict[str, Any] | None, obj: dict[str, Any] | None = None) -> dict[str, Any]:
    vysledok = dict(validacia) if isinstance(validacia, dict) else {}
    data = obj if isinstance(obj, dict) else (vysledok.get("objednavka") if isinstance(vysledok.get("objednavka"), dict) else {})
    diag = diagnostika_extrakcie(data, str(data.get("surovy_text") or ""))
    missing = list(vysledok.get("chybajuce") or diag["missing_fields"])
    flags = list(diag["ambiguity_flags"])
    konflikty: list[str] = []
    if vysledok.get("je_piatok_home_office") is True:
        konflikty.append("PIATOK_HOME_OFFICE")
    if vysledok.get("je_vikend") is True:
        konflikty.append("VIKEND")
    if any("Mena nesedí" in str(v) for v in (vysledok.get("varovania") or [])) or "MENA_NESEDI" in flags:
        konflikty.append("MENA_KRAJINA")
        if "MENA_NESEDI" not in flags:
            flags.append("MENA_NESEDI")
    hold = bool(missing) or "NEJASNY_DATUM" in flags or "NEJASNA_LOKALITA_SR_CZ" in flags
    stav = STAV_HOLD if hold else ("REVIEW_REQUIRED" if konflikty or flags else "OK")
    vysledok["missing_fields"] = missing
    vysledok["ambiguity_flags"] = flags
    vysledok["konflikty"] = konflikty
    vysledok["stav"] = stav
    vysledok["hold"] = hold
    return vysledok


def _km_pre_miesto(obj: dict[str, Any]) -> tuple[float, str]:
    try:
        km = float(obj.get("km_tam") or obj.get("vzdialenost_km") or obj.get("km") or 0)
    except (TypeError, ValueError):
        km = 0.0
    if km > 0:
        return km, "ZADANE"
    trasa = najdi_trasu(str(obj.get("miesto") or obj.get("partner") or ""))
    if trasa:
        return float(trasa[1]), "ODHAD_Z_MIESTA"
    return 0.0, "CHYBA_TRASY"


def odhad_cestovneho(obj: dict[str, Any] | None) -> dict[str, Any]:
    data = obj if isinstance(obj, dict) else {}
    krajina = kod_krajiny(data.get("krajina") or data.get("miesto") or "SR")
    km, km_zdroj = _km_pre_miesto(data)
    info = LEGISLATIVA.get(krajina, LEGISLATIVA["SR"])
    if km <= 0:
        return {
            "krajina": krajina,
            "mena": info["mena"],
            "km_tam": 0.0,
            "uctovane_km": 0.0,
            "cestovne": None,
            "phm": None,
            "stravne": None,
            "priame_naklady": None,
            "hodiny_cesty": None,
            "km_chyba": True,
            "km_zdroj": km_zdroj,
            "upozornenie": "Chýba trasa alebo kilometre. Čas cesty a náklady sa nepočítajú z časového okna.",
            "len_navrh": True,
            "zapis_do_db": False,
        }
    naklady = vypocitaj_naklady(
        krajina,
        str(data.get("sluzba") or "Supervízia"),
        data.get("hodiny") or 0,
        km,
        spatocna=True,
    )
    return {
        "krajina": krajina,
        "mena": info["mena"],
        "km_tam": km,
        "uctovane_km": naklady.get("uctovane_km"),
        "cestovne": naklady.get("nahrada_za_km"),
        "phm": naklady.get("naklad_phm"),
        "stravne": naklady.get("stravne"),
        "priame_naklady": naklady.get("priame_naklady"),
        "hodiny_cesty": naklady.get("hodiny_cesty"),
        "km_chyba": False,
        "km_zdroj": km_zdroj,
        "len_navrh": True,
        "zapis_do_db": False,
    }


def prekryv_tras(obj: dict[str, Any] | None) -> dict[str, Any]:
    data = obj if isinstance(obj, dict) else {}
    miesto = str(data.get("miesto") or data.get("partner") or "").strip().lower()
    uzol = ""
    for nazov in KM_TAM:
        if nazov in miesto or miesto in nazov:
            uzol = nazov
            break
    susedia: list[str] = []
    if uzol:
        for (a, b), km in MEDZI_UZLY_KM.items():
            if a == uzol and km <= 90:
                susedia.append(b)
            elif b == uzol and km <= 90:
                susedia.append(a)
    krajina = kod_krajiny(data.get("krajina") or miesto or "SR")
    upozornenie = ""
    if susedia:
        upozornenie = (
            f"Možný prekryv trás pre {krajina}: {uzol} je blízko {', '.join(sorted(set(susedia)))}. "
            "Zvážte zreťazenie výjazdu. Toto je len návrh, do DB sa nič nezapisuje."
        )
    elif uzol:
        upozornenie = (
            f"Lokalita {uzol} ({krajina}) nemá v matici blízky uzol do 90 km. "
            "Prekryv trás sa teraz nenavrhuje."
        )
    return {
        "uzol": uzol,
        "susedia": sorted(set(susedia)),
        "upozornenie": upozornenie,
        "len_navrh": True,
        "zapis_do_db": False,
    }


def nahradne_terminy(datum: str, dovod: str) -> list[dict[str, str]]:
    start = ako_datum(datum) or datetime.now().date()
    navrhy: list[dict[str, str]] = []
    den = start
    while len(navrhy) < 3:
        den = den + timedelta(days=1)
        if den.weekday() in {1, 2, 3}:  # utorok–štvrtok
            navrhy.append(
                {
                    "datum": den.isoformat(),
                    "den": ("pondelok", "utorok", "streda", "štvrtok", "piatok", "sobota", "nedeľa")[den.weekday()],
                    "dovod": dovod,
                }
            )
    return navrhy


def sablona_hold(missing_fields: list[str] | None) -> dict[str, Any]:
    polia = [str(p) for p in (missing_fields or [])]
    otazky = [f"Doplňte prosím: {POPISY_POLI.get(p, p)}." for p in polia]
    if not otazky:
        otazky = ["Doplňte chýbajúce údaje objednávky."]
    sablona = (
        "Dobrý deň,\n"
        "ďakujem za dopyt. Na spracovanie ešte potrebujem doplniť:\n- "
        + "\n- ".join(POPISY_POLI.get(p, p) for p in (polia or ["chýbajúce údaje"]))
        + "\nPo doplnení pripravím návrh v režime DRY-RUN."
    )
    return {"otazky": otazky, "sablona": sablona, "missing_fields": polia}


def navrhy_rieseni(
    obj: dict[str, Any] | None,
    validacia: dict[str, Any] | None,
    kolizia: bool = False,
) -> list[dict[str, Any]]:
    data = obj if isinstance(obj, dict) else {}
    kontrola = dopln_validaciu(validacia, data)
    navrhy: list[dict[str, Any]] = []
    cestovne = odhad_cestovneho(data)
    prekryv = prekryv_tras(data)

    if kontrola.get("hold") is True:
        hold = sablona_hold(kontrola.get("missing_fields") or [])
        navrhy.append(
            {
                "typ": "HOLD_DOPLNENIE",
                "nadpis": "Doplnenie chýbajúcich polí",
                "otazky": hold["otazky"],
                "sablona": hold["sablona"],
            }
        )

    konflikty = list(kontrola.get("konflikty") or [])
    if konflikty or kolizia:
        dovod = "kolízia termínu" if kolizia else (
            "piatok Home Office" if "PIATOK_HOME_OFFICE" in konflikty else (
                "víkend" if "VIKEND" in konflikty else "konflikt pravidiel"
            )
        )
        if "PIATOK_HOME_OFFICE" in konflikty or "VIKEND" in konflikty or kolizia:
            navrhy.append(
                {
                    "typ": "NAHRADNE_TERMINY",
                    "nadpis": "Náhradné termíny",
                    "terminy": nahradne_terminy(str(data.get("datum") or ""), dovod),
                    "cestovne": cestovne,
                    "prekryv_tras": prekryv,
                }
            )

    if "MENA_KRAJINA" in konflikty:
        ocakavana = "CZK" if kod_krajiny(data.get("krajina") or "") == "ČR" else "EUR"
        navrhy.append(
            {
                "typ": "MENA_KRAJINA",
                "nadpis": "Nesúlad SR/EUR vs CZ/CZK",
                "upozornenie": (
                    f"Krajina {data.get('krajina') or '—'} a mena {data.get('mena') or '—'} nesedia. "
                    f"Očakávaná mena je {ocakavana}."
                ),
            }
        )

    if not navrhy:
        navrhy.append(
            {
                "typ": "CESTOVNE_INFO",
                "nadpis": "Odhad cestovných nákladov",
                "cestovne": cestovne,
                "prekryv_tras": prekryv,
            }
        )
    return navrhy


def copy_ready_text(packet: dict[str, Any]) -> str:
    obj = packet.get("objednavka") if isinstance(packet.get("objednavka"), dict) else {}
    vy = packet.get("uctovny_riadok") if isinstance(packet.get("uctovny_riadok"), dict) else {}
    return (
        f"Dobrý deň,\n"
        f"ďakujem za dopyt. Navrhujem termín {obj.get('datum') or '—'} o {obj.get('cas') or '—'}.\n"
        f"Služba: {obj.get('sluzba') or '—'}\n"
        f"Miesto: {obj.get('miesto') or obj.get('partner') or '—'}\n"
        f"Suma: {vy.get('celkom', '—')} {vy.get('mena') or ''}\n"
        f"Stav: {packet.get('stav_automat') or '—'}\n"
        f"Režim: {packet.get('rezim') or REZIM_LIVE}\n"
        f"Toto je návrh v režime DRY-RUN. Do kalendára sa nič nezapisuje."
    )


def zostav_action_packet(
    *,
    objednavka: dict[str, Any] | None,
    validacia: dict[str, Any] | None,
    simulacia: bool,
    vstup_hash: str,
    duplicita: bool = False,
    kolizia: bool = False,
    stav_automat: str = STAV_DRAFT,
) -> dict[str, Any]:
    obj = dict(objednavka) if isinstance(objednavka, dict) else {}
    obj["schvalene_clovekom"] = False
    kontrola = dopln_validaciu(validacia, obj)
    vy = obj.get("vyuctovanie") if isinstance(obj.get("vyuctovanie"), dict) else {}
    if kontrola.get("hold") is True:
        stav = STAV_HOLD
        automat = STAV_REVIEW
    elif kontrola.get("konflikty"):
        stav = STAV_REVIEW
        automat = STAV_REVIEW
    else:
        stav = "OK"
        automat = stav_automat if stav_automat in PRECHODY else STAV_DRAFT
    packet = {
        "rezim": rezim_behu(simulacia),
        "simulacia": bool(simulacia),
        "live_dry_run": not bool(simulacia),
        "vstup_hash": vstup_hash,
        "duplicita": bool(duplicita),
        "stav": stav,
        "stav_automat": automat,
        "missing_fields": list(kontrola.get("missing_fields") or []),
        "ambiguity_flags": list(kontrola.get("ambiguity_flags") or []),
        "konflikty": list(kontrola.get("konflikty") or []),
        "hold": bool(kontrola.get("hold")),
        "objednavka": obj,
        "validacia": kontrola,
        "uctovny_riadok": {
            "partner": obj.get("partner"),
            "miesto": obj.get("miesto"),
            "sluzba": obj.get("sluzba"),
            "datum": obj.get("datum"),
            "hodiny": obj.get("hodiny"),
            "krajina": vy.get("krajina") or obj.get("krajina"),
            "mena": vy.get("mena") or obj.get("mena"),
            "cestovne_naklady": vy.get("cestovne_naklady"),
            "celkom": vy.get("celkom"),
            "dry_run": True,
            "schvalene_clovekom": False,
            "zapisane_do_kalendara": False,
        },
        "navrhy_rieseni": navrhy_rieseni(obj, kontrola, kolizia=kolizia),
        "kolizia": bool(kolizia),
        "kolizia_blokuje": False,
        "dry_run": True,
        "schvalene_clovekom": False,
        "zapisane_do_kalendara": False,
    }
    packet["odpoved"] = copy_ready_text(packet)
    return packet


def posun_stav(aktualny: str, ciel: str) -> str:
    teraz = str(aktualny or STAV_DRAFT)
    cielovy = str(ciel or "")
    if cielovy in PRECHODY.get(teraz, ()):
        return cielovy
    return teraz


class EvolvePamet:
    """Izolovaná pamäť korekcií mimo živých databáz."""

    def __init__(self) -> None:
        self.videne_hashe: dict[str, int] = {}
        self.korekcie: list[dict[str, Any]] = []
        self.navrhy: list[dict[str, Any]] = []
        self.posledny_packet: dict[str, Any] | None = None
        self.datumy: list[str] = []

    def je_duplicita(self, vstup_hash: str) -> bool:
        return vstup_hash in self.videne_hashe

    def zapamataj_hash(self, vstup_hash: str) -> None:
        self.videne_hashe[vstup_hash] = int(self.videne_hashe.get(vstup_hash, 0)) + 1

    def kolizia_terminu(self, datum: str) -> bool:
        """Pamäť náhľadu nie je zdroj kolízie. Termín sa počíta z aktuálnych dát."""
        return False

    def zapamataj_datum(self, datum: str) -> None:
        den = str(datum or "").strip()
        if den and den not in self.datumy:
            self.datumy.append(den)

    def zaznamenaj_korekciu(self, typ: str, povodne: Any, opravene: Any, poznamka: str = "") -> dict[str, Any]:
        zaznam = {
            "typ": str(typ or "INE"),
            "povodne": povodne,
            "opravene": opravene,
            "poznamka": str(poznamka or ""),
            "cas": datetime.now().isoformat(timespec="seconds"),
        }
        self.korekcie.append(zaznam)
        return zaznam

    def detekuj_opakovane_chyby(self, prah: int = 2) -> list[dict[str, Any]]:
        pocty: dict[str, int] = {}
        for item in self.korekcie:
            typ = str(item.get("typ") or "INE")
            pocty[typ] = int(pocty.get(typ, 0)) + 1
        return [{"typ": typ, "pocet": pocet} for typ, pocet in pocty.items() if pocet >= prah]

    def generuj_systemove_navrhy(self) -> list[dict[str, Any]]:
        navrhy: list[dict[str, Any]] = []
        for chyba in self.detekuj_opakovane_chyby():
            navrhy.append(
                {
                    "id": f"pravidlo-{chyba['typ']}",
                    "typ": "PRAVIDLO",
                    "nadpis": f"Opakovaná korekcia: {chyba['typ']}",
                    "popis": (
                        f"Rovnaká korekcia {chyba['typ']} sa objavila {chyba['pocet']}×. "
                        "Navrhujem doplniť kontrolu do validácie."
                    ),
                    "stav": "CAKA",
                    "tienovy_test": None,
                }
            )
        navrhy.append(
            {
                "id": "red-team-slepe-miesto",
                "typ": "RED_TEAM",
                "nadpis": "red-team riziko/slepé miesto",
                "popis": (
                    "Slepé miesto: simulácia môže vyzerať ako živý dopyt a HOLD môže prejsť, "
                    "ak chýba krajina. Návrh ostáva v dry_run, bez zápisu do kalendára."
                ),
                "stav": "CAKA",
                "tienovy_test": None,
            }
        )
        existujuce = {str(n.get("id")): n for n in self.navrhy}
        spojene: list[dict[str, Any]] = []
        for navrh in navrhy:
            stary = existujuce.get(str(navrh["id"]))
            if isinstance(stary, dict) and stary.get("stav") in {"SCHVALENE_NAVRH", "ZAMIETNUTE"}:
                spojene.append(stary)
            else:
                spojene.append(navrh)
        self.navrhy = spojene
        return self.navrhy

    def tienovy_test(self, navrh_id: str) -> dict[str, Any]:
        vzorky = [
            {
                "partner": "Vzorka SR",
                "miesto": "Trnava",
                "sluzba": "Individuálna supervízia (SI)",
                "datum": "2026-12-22",
                "hodiny": 6,
                "km": 90,
                "krajina": "SK",
                "mena": "EUR",
                "schvalene_clovekom": False,
            },
            {
                "partner": "Vzorka CZ",
                "miesto": "Brno",
                "sluzba": "Individuálna supervízia (SI)",
                "datum": "2026-12-22",
                "hodiny": 6,
                "km": 130,
                "krajina": "CZ",
                "mena": "CZK",
                "schvalene_clovekom": False,
            },
            {
                "partner": "Vzorka piatok",
                "miesto": "Trnava",
                "sluzba": "Individuálna supervízia (SI)",
                "datum": "2026-12-18",
                "hodiny": 6,
                "km": 90,
                "krajina": "SK",
                "mena": "EUR",
                "schvalene_clovekom": False,
            },
            {
                "partner": "",
                "miesto": "",
                "sluzba": "Konzultácia",
                "datum": "",
                "hodiny": 0,
                "krajina": "SK",
                "mena": "EUR",
                "schvalene_clovekom": False,
            },
        ]
        vysledky = []
        for vzorka in vzorky:
            kontrola = dopln_validaciu(skontroluj_objednavku(vzorka), vzorka)
            vysledky.append(
                {
                    "partner": vzorka.get("partner") or "HOLD",
                    "zona": kontrola.get("zona"),
                    "stav": kontrola.get("stav"),
                    "missing_fields": kontrola.get("missing_fields"),
                    "konflikty": kontrola.get("konflikty"),
                    "dry_run": True,
                }
            )
        report = {
            "navrh_id": navrh_id,
            "ok": True,
            "vzorky": vysledky,
            "dry_run": True,
            "zapis_do_db": False,
        }
        for navrh in self.navrhy:
            if str(navrh.get("id")) == str(navrh_id):
                navrh["tienovy_test"] = report
        return report

    def rozhodni_navrh(self, navrh_id: str, schvalit: bool) -> dict[str, Any] | None:
        for navrh in self.navrhy:
            if str(navrh.get("id")) == str(navrh_id):
                navrh["stav"] = "SCHVALENE_NAVRH" if schvalit else "ZAMIETNUTE"
                return navrh
        return None


def packet_json(packet: dict[str, Any]) -> str:
    return json.dumps(packet, ensure_ascii=False, indent=2, default=str)

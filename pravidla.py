# ==========================================
# pravidla.py - VARIABILNÉ PRAVIDLÁ, LEGISLATÍVA, TRASY & iDOKLADY (SR / ČR, 2026)
# ==========================================

from __future__ import annotations

import copy
import csv
import math
import os
import re
import unicodedata
from datetime import date, datetime, time, timedelta
from typing import Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Kilometre TAM (východisko pri Bratislave).
# Účtovaná vzdialenosť je táto hodnota, alebo jej násobok pri spiatočnej / zreťazenej trase.
KM_TAM: dict[str, int] = {
    "jelka": 90,
    "cífer": 100,
    "piešťany": 160,
    "príbeta": 220,
    "šaľa": 130,
    "dss javorinská": 20,
    "pezinok": 50,
    "partizánske": 290,
    "trnava": 90,
    "nitra": 180,
    "brno": 260,
    "praha": 660,
    "bystřice nad pernštejnem": 220,
    "zlobice": 190,
    "orlová": 340,
    "trenčín": 240,
    "žilina": 400,
    "bratislava": 10,
}

# Orientačné vzdialenosti (km) medzi vybranými uzlami pre zreťazené trasy
MEDZI_UZLY_KM: dict[tuple[str, str], float] = {
    ("bratislava", "trnava"): 50.0,
    ("bratislava", "piešťany"): 85.0,
    ("bratislava", "nitra"): 95.0,
    ("bratislava", "partizánske"): 155.0,
    ("bratislava", "brno"): 130.0,
    ("bratislava", "praha"): 330.0,
    ("trnava", "piešťany"): 40.0,
    ("trnava", "nitra"): 55.0,
    ("trnava", "partizánske"): 115.0,
    ("piešťany", "trnava"): 40.0,
    ("piešťany", "nitra"): 50.0,
    ("piešťany", "partizánske"): 85.0,
    ("nitra", "partizánske"): 75.0,
    ("nitra", "piešťany"): 50.0,
    ("brno", "praha"): 205.0,
    ("brno", "bystřice nad pernštejnem"): 65.0,
    ("brno", "zlobice"): 55.0,
    ("brno", "orlová"): 185.0,
}

MESTA_CR: set[str] = {
    "brno",
    "praha",
    "bystřice nad pernštejnem",
    "zlobice",
    "orlová",
}

VYCHODISKO = "Bratislava a okolie"
PRIEMERNA_RYCHLOST_KMH = 70

# Hodinové sadzby pre SR (EUR) a ČR (CZK)
HODINOVE_SADZBY: dict[str, dict[str, float]] = {
    "SR": {
        "Supervízia": 55.0,
        "Krízová intervencia": 70.0,
        "Vzdelávanie / Kurz": 80.0,
        "Konzultácia v teréne": 55.0,
        "Iné": 55.0,
    },
    "ČR": {
        "Supervízia": 1400.0,
        "Krízová intervencia": 1800.0,
        "Vzdelávanie / Kurz": 2000.0,
        "Konzultácia v teréne": 1400.0,
        "Iné": 1400.0,
    },
}

# Legislatíva, cestovné náhrady a okruhy iDoklady (2026)
LEGISLATIVA: dict[str, dict[str, Any]] = {
    "SR": {
        "mena": "EUR",
        "symbol": "€",
        "nahrada_za_km": 0.313,
        "phm_benzin": 1.65,
        "phm_nafta": 1.58,
        "stravne": ((5, 12, 7.80), (12, 18, 11.60), (18, 10_000, 17.40)),
        "entita": "PhDr. Štefan Šarközy (SR)",
        "idoklady_okruh": "SR_EUR",
        "timezone": "Europe/Bratislava",
    },
    "ČR": {
        "mena": "CZK",
        "symbol": "Kč",
        "nahrada_za_km": 5.90,
        "phm_benzin": 41.80,
        "phm_nafta": 44.50,
        "stravne": ((5, 12, 155.0), (12, 18, 236.0), (18, 10_000, 370.0)),
        "entita": "Etien Institut s.r.o. (ČR)",
        "idoklady_okruh": "CR_CZK",
        "timezone": "Europe/Prague",
    },
}

KURZ_EUR_CZK: float = 25.0
PREDVOLENA_SPOTREBA: float = 7.5
PREDVOLENE_PALIVO: str = "benzin"
MAX_DENNY_LIMIT_HODIN: float = 10.0

# Jednotné pracovné stavy naprieč databázou a modulmi
STAV_KONTROLA = "NA_KONTROLU"
STAV_DOLADENIE = "NA_DOLADENIE"
STAV_VYUCTOVANY = "VYÚČTOVANÝ"
STAV_FAKTUROVANE = "FAKTUROVANÉ"
STAV_ARCHIV = "ARCHIVOVANÉ"

STAVY_DOPYTU: list[str] = [
    "VYJEDNÁVANIE",
    "SCHVÁLENÉ",
    "SCHVÁLENÉ (VÝNIMKA)",
    "FAKTUROVANÉ",
    "ZAMIETNUTÉ",
]

# Jednotný 4-zónový semafor
ZONA_CERVENA = "ČERVENÁ"
ZONA_ORANZOVA = "ORANŽOVÁ"
ZONA_ZLTA = "ŽLTÁ"
ZONA_ZELENA = "ZELENÁ"

ZONA_ODZNAK: dict[str, str] = {
    ZONA_CERVENA: "🔴",
    ZONA_ORANZOVA: "🟠",
    ZONA_ZLTA: "🟡",
    ZONA_ZELENA: "🟢",
}

ZONA_POPIS: dict[str, str] = {
    ZONA_CERVENA: "Akútny podnet / kríza / pravidlo na potvrdenie",
    ZONA_ORANZOVA: "Chýbajú údaje (po doplnení automaticky prejde do žltej)",
    ZONA_ZLTA: "Doladenie, návrhy, zreťazenie a nadväznosti",
    ZONA_ZELENA: "Komplet spracované (uložené / Google Kalendár / iDoklady)",
}

ZONA_PORADIE: dict[str, int] = {
    ZONA_CERVENA: 0,
    ZONA_ORANZOVA: 1,
    ZONA_ZLTA: 2,
    ZONA_ZELENA: 3,
}

# Reálne krízové výrazy (bez mien bežných partnerov ako CDR / DSS)
KRIZOVE_VYRAZY: tuple[str, ...] = (
    "kríza",
    "krízová",
    "krízový",
    "akútne",
    "akútna",
    "okamžite",
    "incident",
    "ohrozenie",
    "kolaps",
    "urgentne",
    "zlyhanie",
)

# Regionálne / smerové skupiny pre zreťazenie výjazdov
SMEROVE_SKUPINY: dict[str, tuple[str, ...]] = {
    "Považie / Horná Nitra": ("trnava", "piešťany", "trenčín", "partizánske", "žilina"),
    "Podunajsko / Nitra": ("jelka", "cífer", "šaľa", "nitra", "príbeta"),
    "Bratislava a okolie": ("bratislava", "pezinok", "dss javorinská"),
    "Morava (ČR)": ("brno", "bystřice nad pernštejnem", "zlobice", "orlová"),
    "Čechy (ČR)": ("praha",),
}

# Variabilná konfigurácia pre beh aplikácie (možnosť úpravy za behu bez zásahu do kódu)
_PREDVOLENA_KONFIGURACIA: dict[str, Any] = {
    "harmonogram": {
        "home_office_dni": [0, 4],     # Pondelok (0), Piatok (4)
        "hlavne_dni": [1, 2, 3],        # Utorok (1), Streda (2), Štvrtok (3)
        "vikend_dni": [5, 6],           # Sobota (5), Nedeľa (6)
        "min_hodin_hlavny_den": 4.0,
        "ideal_hodin_od": 5.0,
        "ideal_hodin_do": 8.0,
        "max_hodin_den": MAX_DENNY_LIMIT_HODIN,
        "upozornovat_na_rozsah_hodin": False,
        "piatok_vyjazd_vyzaduje_vynimku": True,
        "pondelok_vyjazd_upozornenie": True,
        "vikend_povolene_sluzby": ("superviz", "vzdel", "kurz", "kriz"),
    },
    "ekonomika": {
        "kurz_eur_czk": KURZ_EUR_CZK,
        "priemerna_rychlost_kmh": PRIEMERNA_RYCHLOST_KMH,
        "predvolena_spotreba": PREDVOLENA_SPOTREBA,
        "predvolene_palivo": PREDVOLENE_PALIVO,
        "zretazenie_nasobok_km": 1.0,
        "spatocna_nasobok_km": 2.0,
        "samostatna_nasobok_km": 1.0,
        "min_hodinovy_vynos_eur": 50.0,
        "sadzba_cesta_hod_eur": 25.0,
    },
    "ciele": {
        "mesacny_eur": 5000.0,
        "tyzdenny_eur": 1250.0,
        "denny_eur": 400.0,
        "tyzdenny_limit_hodin": 32.0,
        "mesacny_limit_hodin": 120.0,
    },
    "semafor": {
        "kriza_pred_chybajucimi_udajmi": True,
    },
}

PRAVIDLA_KONFIG: dict[str, Any] = copy.deepcopy(_PREDVOLENA_KONFIGURACIA)


def nastav_pravidlo(cesta_bodkova: str, hodnota: Any) -> None:
    """Nastaví parameter v PRAVIDLA_KONFIG cez bodkovú cestu (napr. 'harmonogram.max_hodin_den')."""
    casti = [c.strip() for c in str(cesta_bodkova or "").split(".") if c.strip()]
    if not casti:
        return
    ciel = PRAVIDLA_KONFIG
    for kluc in casti[:-1]:
        if kluc not in ciel or not isinstance(ciel[kluc], dict):
            ciel[kluc] = {}
        ciel = ciel[kluc]
    ciel[casti[-1]] = copy.deepcopy(hodnota)


def ziskaj_pravidlo(cesta_bodkova: str, predvolene: Any = None) -> Any:
    """Bezpečne vráti hodnotu z PRAVIDLA_KONFIG podľa bodkovej cesty."""
    casti = [c.strip() for c in str(cesta_bodkova or "").split(".") if c.strip()]
    if not casti:
        return predvolene
    aktual: Any = PRAVIDLA_KONFIG
    for kluc in casti:
        if not isinstance(aktual, dict) or kluc not in aktual:
            return predvolene
        aktual = aktual[kluc]
    return aktual


def resetuj_pravidla() -> None:
    """Obnoví predvolenú konfiguráciu pravidiel."""
    global PRAVIDLA_KONFIG
    PRAVIDLA_KONFIG = copy.deepcopy(_PREDVOLENA_KONFIGURACIA)


# ---------------------------------------------------------------------------
# Pomocné pretypovania, stavy a formátovanie
# ---------------------------------------------------------------------------
def _cislo(hodnota: Any, predvolene: float = 0.0) -> float:
    """Bezpečne prevedie hodnotu na float; pri None, NaN, inf alebo chybnom texte vráti predvolenú hodnotu."""
    if hodnota is None or isinstance(hodnota, bool):
        return float(predvolene)
    if isinstance(hodnota, (int, float)):
        val = float(hodnota)
        return float(predvolene) if (math.isnan(val) or math.isinf(val)) else val
    txt = str(hodnota).strip().replace("\xa0", "").replace(" ", "").replace(",", ".")
    if not txt or txt.lower() in {"nan", "none", "null", "-"}:
        return float(predvolene)
    try:
        val = float(txt)
        return float(predvolene) if (math.isnan(val) or math.isinf(val)) else val
    except ValueError:
        match = re.search(r"[-+]?\d+(?:\.\d+)?", txt)
        if not match:
            return float(predvolene)
        try:
            val = float(match.group(0))
            return float(predvolene) if (math.isnan(val) or math.isinf(val)) else val
        except ValueError:
            return float(predvolene)


def bez_diakritiky(text: str | None) -> str:
    rozlozeny = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(znak for znak in rozlozeny if not unicodedata.combining(znak)).lower()


def normalizuj_stav_dopytu(stav: Any) -> str:
    """Zjednotí zápis stavu dopytu pre dopyty_modul, dirigent, fakturáciu a UI."""
    txt = str(stav or "").strip().upper()
    if not txt:
        return "VYJEDNÁVANIE"
    if "SCHVALENE" in txt or "SCHVÁLENÉ" in txt:
        if "VÝNIMKA" in txt or "VYNIMKA" in txt:
            return "SCHVÁLENÉ (VÝNIMKA)"
        return "SCHVÁLENÉ"
    if "FAKTUROV" in txt:
        return STAV_FAKTUROVANE
    if "ZAMIETN" in txt:
        return "ZAMIETNUTÉ"
    if "ARCHIV" in txt:
        return STAV_ARCHIV
    return txt


def kod_krajiny(hodnota: Any) -> str:
    text = str(hodnota or "")
    velke = text.upper()
    norm = bez_diakritiky(text)
    if (
        "ČR" in text
        or "CZ" in velke
        or "CZK" in velke
        or "ČESK" in velke
        or "CESK" in norm.upper()
        or any(m in norm for m in (bez_diakritiky(x) for x in MESTA_CR))
    ):
        return "ČR"
    return "SR"


def nazov_krajiny(kod: Any) -> str:
    return "Česká republika (ČR)" if kod_krajiny(kod) == "ČR" else "Slovensko (SR)"


def prevod_meny(suma: Any, z_meny: str, do_meny: str, kurz: float | None = None) -> float:
    """Prepočíta sumu medzi EUR a CZK."""
    val = _cislo(suma, 0.0)
    z_m = str(z_meny or "EUR").strip().upper().replace("€", "EUR").replace("KČ", "CZK").replace("KC", "CZK")
    do_m = str(do_meny or "EUR").strip().upper().replace("€", "EUR").replace("KČ", "CZK").replace("KC", "CZK")
    if z_m == do_m:
        return round(val, 2)
    k = _cislo(
        kurz if kurz is not None else ziskaj_pravidlo("ekonomika.kurz_eur_czk", KURZ_EUR_CZK),
        KURZ_EUR_CZK,
    )
    if k <= 0:
        k = KURZ_EUR_CZK
    if z_m == "EUR" and do_m == "CZK":
        return round(val * k, 2)
    if z_m == "CZK" and do_m == "EUR":
        return round(val / k, 2)
    return round(val, 2)


def peniaze(suma: Any, mena: str = "EUR") -> str:
    val = _cislo(suma, 0.0)
    m_up = str(mena or "EUR").strip().upper()
    if m_up in {"CZK", "KČ", "KC"}:
        text = f"{val:,.2f}".replace(",", " ").replace(".", ",")
        return f"{text} Kč"
    text = f"{val:,.2f}".replace(",", " ").replace(".", ",")
    return f"{text} €"


def ako_datum(hodnota: Any) -> date | None:
    if hodnota is None or isinstance(hodnota, bool):
        return None
    if isinstance(hodnota, datetime):
        return hodnota.date()
    if isinstance(hodnota, date):
        return hodnota
    txt = str(hodnota or "").strip()
    if not txt:
        return None
    for vzor in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(txt[:10], vzor).date()
        except ValueError:
            continue
    return None


def ako_cas(hodnota: Any) -> time | None:
    if hodnota is None or isinstance(hodnota, bool):
        return None
    if isinstance(hodnota, datetime):
        return hodnota.time().replace(second=0, microsecond=0)
    if isinstance(hodnota, time):
        return hodnota.replace(second=0, microsecond=0)
    txt = str(hodnota or "").strip()
    if not txt:
        return None
    match = re.search(r"\b(\d{1,2}):(\d{2})\b", txt)
    if not match:
        return None
    try:
        return datetime.strptime(f"{int(match.group(1)):02d}:{int(match.group(2)):02d}", "%H:%M").time()
    except ValueError:
        return None


def odchod_a_koniec(
    datum_obj: date,
    cas_obj: time,
    hodiny: Any,
    minuty_tam: Any,
    minuty_po: Any = 0,
) -> tuple[datetime, datetime, datetime]:
    """Vypočíta čas odchodu, začiatku akcie a konca (vrátane presunov)."""
    hod_val = max(0.0, _cislo(hodiny, 0.0))
    pred_min = int(round(max(0.0, _cislo(minuty_tam, 0.0))))
    po_min = int(round(max(0.0, _cislo(minuty_po, 0.0))))
    zaciatok = datetime.combine(datum_obj, cas_obj)
    odchod = zaciatok - timedelta(minutes=pred_min)
    koniec = zaciatok + timedelta(hours=hod_val, minutes=po_min)
    return odchod, zaciatok, koniec


# ---------------------------------------------------------------------------
# Partneri, lokality, trasy a služby
# ---------------------------------------------------------------------------
def nacitaj_csv_partnerov(chyby: list[str] | None = None) -> list[dict[str, str]]:
    """Načíta zoznam známych partnerov z partneri_sr.csv a partneri_cz.csv."""
    partneri: list[dict[str, str]] = []
    for fname, krajina in (("partneri_sr.csv", "SR"), ("partneri_cz.csv", "ČR")):
        path = os.path.join(BASE_DIR, fname)
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if not isinstance(row, dict):
                        continue
                    nazov = str(
                        row.get("nazov")
                        or row.get("partner")
                        or row.get("organizacia")
                        or next(iter(row.values()), "")
                    ).strip()
                    if not nazov:
                        continue
                    partneri.append(
                        {
                            "nazov": nazov,
                            "krajina": krajina,
                            "ico": str(row.get("ico") or "").strip(),
                            "adresa": str(row.get("adresa") or row.get("miesto") or nazov).strip(),
                        }
                    )
        except Exception as e:
            if chyby is not None:
                chyby.append(f"{fname}: {type(e).__name__}: {e}")
            continue
    return partneri


def najdi_trasu(text: str | None) -> tuple[str, int] | None:
    """Vráti najpresnejší (najdlhší) zásah z tabuľky kilometrov."""
    normalizovany = bez_diakritiky(text)
    if not normalizovany:
        return None
    najlepsi: tuple[str, int] | None = None
    for miesto, km in KM_TAM.items():
        kluc = bez_diakritiky(miesto)
        if kluc and kluc in normalizovany:
            if najlepsi is None or len(kluc) > len(bez_diakritiky(najlepsi[0])):
                najlepsi = (miesto, int(km))
    return najlepsi


def _kluc_uzla(miesto: str | None) -> str:
    norm = bez_diakritiky(miesto)
    trasa = najdi_trasu(norm)
    return bez_diakritiky(trasa[0]) if trasa else norm


def minuty_jazdy(km: Any) -> int:
    km_val = max(0.0, _cislo(km, 0.0))
    if km_val <= 0:
        return 0
    rychlost = max(1.0, _cislo(ziskaj_pravidlo("ekonomika.priemerna_rychlost_kmh", PRIEMERNA_RYCHLOST_KMH), PRIEMERNA_RYCHLOST_KMH))
    return int(round((km_val / rychlost) * 60.0))


def rozpoznej_kontext_lokality(text: str | None) -> dict[str, Any]:
    """
    Spojí KM_TAM, CSV partnerov a legislatívu SR/ČR do jedného kontextu
    pre validator.py, vstup_brana.py a moduly.
    """
    raw = str(text or "").strip()
    norm = bez_diakritiky(raw)
    trasa = najdi_trasu(raw)
    csv_zhoda: dict[str, str] | None = None
    for p in nacitaj_csv_partnerov():
        p_norm = bez_diakritiky(p["nazov"])
        if p_norm and (p_norm in norm or (norm and norm in p_norm)):
            csv_zhoda = p
            break

    krajina = csv_zhoda["krajina"] if csv_zhoda else kod_krajiny(raw)
    info = LEGISLATIVA[krajina]
    km_tam = int(trasa[1]) if trasa else 0
    lokalita = csv_zhoda["nazov"] if csv_zhoda else (trasa[0].title() if trasa else raw)

    return {
        "lokalita": lokalita,
        "krajina": krajina,
        "mena": info["mena"],
        "symbol": info["symbol"],
        "entita": info["entita"],
        "idoklady_okruh": info["idoklady_okruh"],
        "km_tam": km_tam,
        "minuty_tam": minuty_jazdy(km_tam),
        "ico": csv_zhoda["ico"] if csv_zhoda else "",
        "adresa": csv_zhoda["adresa"] if csv_zhoda else lokalita,
    }


def vypocitaj_zretazenu_trasu(miesta: list[str], navrat_do_vychodiska: bool = True) -> dict[str, Any]:
    """Vypočíta orientačnú vzdialenosť a čas jazdy pre zreťazený výjazd cez viac zastávok."""
    ciste: list[str] = []
    for m in miesta or []:
        txt = str(m or "").strip()
        if txt and bez_diakritiky(txt) not in {bez_diakritiky(x) for x in ciste}:
            ciste.append(txt)

    if not ciste:
        return {"zastavky": [], "odhad_km": 0.0, "odhad_minuty": 0, "presne_z_matice": False}

    uzly = [_kluc_uzla(m) or "bratislava" for m in ciste]
    km_spolu = 0.0
    presne_vsetky = True

    def _vzdialenost(u1: str, u2: str) -> float:
        nonlocal presne_vsetky
        if u1 == u2:
            return 0.0
        if (u1, u2) in MEDZI_UZLY_KM:
            return float(MEDZI_UZLY_KM[(u1, u2)])
        if (u2, u1) in MEDZI_UZLY_KM:
            return float(MEDZI_UZLY_KM[(u2, u1)])
        presne_vsetky = False
        km1 = float(KM_TAM.get(u1, 0))
        km2 = float(KM_TAM.get(u2, 0))
        if km1 > 0 and km2 > 0:
            return max(15.0, abs(km2 - km1))
        return max(km1, km2, 20.0)

    km_spolu += _vzdialenost("bratislava", uzly[0])
    for idx in range(len(uzly) - 1):
        km_spolu += _vzdialenost(uzly[idx], uzly[idx + 1])
    if navrat_do_vychodiska:
        km_spolu += _vzdialenost(uzly[-1], "bratislava")

    km_round = round(km_spolu, 1)
    return {
        "zastavky": ciste,
        "odhad_km": km_round,
        "odhad_minuty": minuty_jazdy(km_round),
        "presne_z_matice": presne_vsetky,
    }


def navrhni_zretazenie_trasy(miesta: list[str]) -> dict[str, Any]:
    """
    Vyhodnotí, či sú miesta na rovnakej trase / v jednom regióne a oplatí sa ich zreťaziť.
    """
    ciste: list[str] = []
    for m in miesta or []:
        txt = str(m or "").strip()
        if txt and bez_diakritiky(txt) not in {bez_diakritiky(x) for x in ciste}:
            ciste.append(txt)

    if len(ciste) < 2:
        return {
            "da_sa_zretazit": False,
            "skupina": "",
            "poradie_zastavok": ciste,
            "odhad_km": 0.0,
            "poznamka": "",
        }

    skupiny: set[str] = set()
    for m in ciste:
        norm = bez_diakritiky(m)
        for grp_nazov, klucove in SMEROVE_SKUPINY.items():
            if any(bez_diakritiky(k) in norm for k in klucove):
                skupiny.add(grp_nazov)

    if len(skupiny) == 1:
        nazov_skupiny = next(iter(skupiny))
        trasa_info = vypocitaj_zretazenu_trasu(ciste, navrat_do_vychodiska=True)
        return {
            "da_sa_zretazit": True,
            "skupina": nazov_skupiny,
            "poradie_zastavok": ciste,
            "odhad_km": trasa_info["odhad_km"],
            "poznamka": (
                f"Zastávky ({', '.join(ciste)}) ležia na spoločnej trase ({nazov_skupiny}) – "
                f"vhodné na zreťazenie výjazdu (~{trasa_info['odhad_km']:g} km s návratom až po poslednej zastávke)."
            ),
        }
    return {
        "da_sa_zretazit": False,
        "skupina": "",
        "poradie_zastavok": ciste,
        "odhad_km": 0.0,
        "poznamka": "",
    }


def kategoria_sluzby(nazov: str | None) -> str:
    text = bez_diakritiky(nazov)
    if any(k in text for k in ("kriz", "debrief", "intervenci")):
        return "Krízová intervencia"
    if any(k in text for k in ("vzdel", "kurz")):
        return "Vzdelávanie / Kurz"
    if any(k in text for k in ("konzult", "metod")):
        return "Konzultácia v teréne"
    if text == "ine" or text.startswith("ine"):
        return "Iné"
    return "Supervízia"


def sadzba_za_hodinu(sluzba: str | None, krajina: Any) -> float:
    kod = kod_krajiny(krajina)
    return float(HODINOVE_SADZBY[kod][kategoria_sluzby(sluzba)])


def stravne_za_cas(krajina: Any, hodiny_mimo: Any) -> float:
    """Stravné podľa času od odchodu po návrat. Pod 5 hodín je 0."""
    hod = max(0.0, _cislo(hodiny_mimo, 0.0))
    pasma = LEGISLATIVA[kod_krajiny(krajina)]["stravne"]
    for od_hod, do_hod, suma in pasma:
        if od_hod <= hod < do_hod:
            return float(suma)
    return 0.0


def je_krizovy_text(text: str | None) -> bool:
    norm = bez_diakritiky(text)
    if not norm:
        return False
    return any(bez_diakritiky(slovo) in norm for slovo in KRIZOVE_VYRAZY)


# ---------------------------------------------------------------------------
# Harmonogram, 4-zónový semafor, ekonomika a iDoklady
# ---------------------------------------------------------------------------
def vyhodnot_harmonogram(
    datum_obj: date,
    hodiny: Any,
    sluzba: str | None,
    km_tam: Any = 0.0,
) -> dict[str, Any]:
    """
    Vyhodnotí pravidlá harmonogramu podľa variabilnej konfigurácie.
    Výnimku vyžaduje iba reálne porušenie režimu (piatok terén, víkend mimo supervízie/vzdelávania, >10 h).
    """
    den = ako_datum(datum_obj) or date.today()
    weekday = den.weekday()
    hod = max(0.0, _cislo(hodiny, 0.0))
    km_val = max(0.0, _cislo(km_tam, 0.0))
    varovania: list[str] = []
    vyzaduje_vynimku = False

    harm_cfg = ziskaj_pravidlo("harmonogram", {}) or {}
    ho_dni = set(harm_cfg.get("home_office_dni") or [0, 4])
    hlavne_dni = set(harm_cfg.get("hlavne_dni") or [1, 2, 3])
    vikend_dni = set(harm_cfg.get("vikend_dni") or [5, 6])
    min_h = max(0.0, _cislo(harm_cfg.get("min_hodin_hlavny_den"), 4.0))
    ideal_od = max(0.0, _cislo(harm_cfg.get("ideal_hodin_od"), 5.0))
    ideal_do = max(ideal_od, _cislo(harm_cfg.get("ideal_hodin_do"), 8.0))
    max_h = max(0.5, _cislo(harm_cfg.get("max_hodin_den"), MAX_DENNY_LIMIT_HODIN))
    upozornovat_rozsah = bool(harm_cfg.get("upozornovat_na_rozsah_hodin", False))
    piatok_vyzaduje = bool(harm_cfg.get("piatok_vyjazd_vyzaduje_vynimku", True))
    pondelok_upozornenie = bool(harm_cfg.get("pondelok_vyjazd_upozornenie", True))
    vikend_povolene = tuple(
        bez_diakritiky(x)
        for x in (harm_cfg.get("vikend_povolene_sluzby") or ("superviz", "vzdel", "kurz", "kriz"))
    )

    if weekday == 4 and weekday in ho_dni and km_val > 0.0:
        varovania.append("Piatok je štandardne vyhradený pre Home Office – výjazd v teréne vyžaduje výnimku.")
        if piatok_vyzaduje:
            vyzaduje_vynimku = True
    elif weekday == 0 and weekday in ho_dni and km_val > 0.0:
        if pondelok_upozornenie:
            varovania.append("Pondelok je štandardne v režime Home Office – terénny presun je odchýlka od bežného režimu.")
    elif weekday in vikend_dni:
        text = bez_diakritiky(sluzba)
        povolene = any(k in text for k in vikend_povolene if k)
        if not povolene:
            varovania.append("Víkend je určený pre supervíziu a vzdelávanie – iný typ aktivity vyžaduje výnimku.")
            vyzaduje_vynimku = True

    if hod > max_h:
        varovania.append(f"Denný limit služby je {max_h:g} h, zadaných je {hod:g} h.")
        vyzaduje_vynimku = True
    elif upozornovat_rozsah and weekday in hlavne_dni and hod > 0.0:
        if hod < min_h:
            varovania.append(f"Rozsah {hod:g} h je pod denným minimom {min_h:g} h pre UT–ŠT (ideál {ideal_od:g}–{ideal_do:g} h).")
        elif not (ideal_od <= hod <= ideal_do):
            varovania.append(f"Rozsah {hod:g} h je mimo ideálneho pásma {ideal_od:g}–{ideal_do:g} h.")

    return {"vyzaduje_vynimku": vyzaduje_vynimku, "varovania": varovania}


def vyhodnot_zonu_semafora(
    chybajuce_udaje: list[str] | None = None,
    je_kriza: bool = False,
    vyzaduje_vynimku: bool = False,
    vynimka_potvrdena: bool = False,
    komplet_spracovane: bool = False,
) -> dict[str, Any]:
    """
    Jednotný vyhodnocovač 4 zón semafora pre validator.py a všetky moduly:
- ČERVENÁ: reálna kríza alebo nepotvrdené porušenie kľúčového pravidla
- ORANŽOVÁ: chýba niektorý údaj (po doplnení automaticky prejde do ŽLTEJ)
- ŽLTÁ: všetky povinné údaje sú zadané, prebieha doladenie / návrh
- ZELENÁ: komplet spracované a potvrdené (uložené / Google Kalendár / iDoklady)
    """
    chyba = [str(x).strip() for x in (chybajuce_udaje or []) if str(x or "").strip()]
    kriza_alebo_vynimka = bool(je_kriza or (vyzaduje_vynimku and not vynimka_potvrdena))
    kriza_ma_prednost = bool(ziskaj_pravidlo("semafor.kriza_pred_chybajucimi_udajmi", True))

    if kriza_ma_prednost:
        if kriza_alebo_vynimka:
            zona = ZONA_CERVENA
        elif chyba:
            zona = ZONA_ORANZOVA
        elif komplet_spracovane:
            zona = ZONA_ZELENA
        else:
            zona = ZONA_ZLTA
    else:
        if chyba:
            zona = ZONA_ORANZOVA
        elif kriza_alebo_vynimka:
            zona = ZONA_CERVENA
        elif komplet_spracovane:
            zona = ZONA_ZELENA
        else:
            zona = ZONA_ZLTA

    return {
        "zona": zona,
        "odznak": ZONA_ODZNAK[zona],
        "popis": ZONA_POPIS[zona],
        "poradie": ZONA_PORADIE[zona],
        "chybajuce_udaje": chyba,
    }


def zostav_hlavicku_idoklady(krajina: Any) -> dict[str, str]:
    """Vráti entitu, menu a účtovný okruh pre iDoklady (SR aj ČR)."""
    kod = kod_krajiny(krajina)
    info = LEGISLATIVA[kod]
    return {
        "system": "iDoklady",
        "krajina": kod,
        "mena": str(info["mena"]),
        "symbol": str(info["symbol"]),
        "entita": str(info["entita"]),
        "idoklady_okruh": str(info["idoklady_okruh"]),
    }


def vypocitaj_naklady(
    krajina: Any,
    sluzba: str | None,
    hodiny_sluzby: Any,
    km_tam: Any,
    spatocna: bool,
    spotreba_l_100km: Any = PREDVOLENA_SPOTREBA,
    palivo: str | None = PREDVOLENE_PALIVO,
    zretazena_trasa: bool = False,
) -> dict[str, Any]:
    kod = kod_krajiny(krajina)
    info = LEGISLATIVA[kod]
    ekon_cfg = ziskaj_pravidlo("ekonomika", {}) or {}

    hod_sluzby = max(0.0, _cislo(hodiny_sluzby, 0.0))
    km_tam_val = max(0.0, _cislo(km_tam, 0.0))
    spotreba_val = max(
        0.0,
        _cislo(
            spotreba_l_100km if spotreba_l_100km is not None else ekon_cfg.get("predvolena_spotreba"),
            PREDVOLENA_SPOTREBA,
        ),
    )
    palivo_raw = palivo if palivo is not None else ekon_cfg.get("predvolene_palivo", PREDVOLENE_PALIVO)
    palivo_kod = "nafta" if str(palivo_raw or "").strip().lower() == "nafta" else "benzin"

    je_spatocna = bool(spatocna) and km_tam_val > 0.0
    if zretazena_trasa and km_tam_val > 0.0:
        nasobok = max(0.1, _cislo(ekon_cfg.get("zretazenie_nasobok_km"), 1.0))
    elif je_spatocna:
        nasobok = max(0.1, _cislo(ekon_cfg.get("spatocna_nasobok_km"), 2.0))
    else:
        nasobok = max(0.1, _cislo(ekon_cfg.get("samostatna_nasobok_km"), 1.0)) if km_tam_val > 0.0 else 0.0

    km_uctovane = round(km_tam_val * nasobok, 2)
    min_tam = minuty_jazdy(km_tam_val)
    min_spolu = int(round(min_tam * nasobok)) if km_tam_val > 0.0 else 0
    hodiny_cesty = min_spolu / 60.0
    hodiny_mimo = hod_sluzby + hodiny_cesty

    nahrada_km = float(info["nahrada_za_km"])
    amortizacia = round(km_uctovane * nahrada_km, 2)
    cena_litra = float(info["phm_nafta"] if palivo_kod == "nafta" else info["phm_benzin"])
    litre = round((km_uctovane / 100.0) * spotreba_val, 2)
    phm = round(litre * cena_litra, 2)
    stravne = round(stravne_za_cas(kod, hodiny_mimo), 2)
    sadzba = sadzba_za_hodinu(sluzba, kod)
    cena_sluzby = round(hod_sluzby * sadzba, 2)
    cestovne = round(amortizacia + phm + stravne, 2)
    celkom = round(cena_sluzby + cestovne, 2)

    rychlost = max(
        1.0,
        _cislo(ekon_cfg.get("priemerna_rychlost_kmh"), PRIEMERNA_RYCHLOST_KMH),
    )

    return {
        "krajina": kod,
        "mena": info["mena"],
        "symbol": info["symbol"],
        "entita": info["entita"],
        "idoklady_okruh": info["idoklady_okruh"],
        "timezone": info["timezone"],
        "kategoria": kategoria_sluzby(sluzba),
        "sadzba": sadzba,
        "hodiny_sluzby": hod_sluzby,
        "cena_sluzby": cena_sluzby,
        "km_tam": km_tam_val,
        "km_uctovane": km_uctovane,
        "spatocna": je_spatocna,
        "zretazena_trasa": bool(zretazena_trasa),
        "minuty_tam": min_tam,
        "minuty_spolu": min_spolu,
        "hodiny_cesty": round(hodiny_cesty, 2),
        "hodiny_mimo": round(hodiny_mimo, 2),
        "amortizacia": amortizacia,
        "nahrada_za_km": nahrada_km,
        "litre": litre,
        "cena_litra": cena_litra,
        "palivo": palivo_kod,
        "spotreba": spotreba_val,
        "phm": phm,
        "stravne": stravne,
        "cena_cestovne": cestovne,
        "celkom": celkom,
        "rychlost_kmh": rychlost,
    }


__all__ = [
    "BASE_DIR",
    "HODINOVE_SADZBY",
    "KM_TAM",
    "KRIZOVE_VYRAZY",
    "KURZ_EUR_CZK",
    "LEGISLATIVA",
    "MAX_DENNY_LIMIT_HODIN",
    "MEDZI_UZLY_KM",
    "MESTA_CR",
    "PRAVIDLA_KONFIG",
    "PREDVOLENA_SPOTREBA",
    "PREDVOLENE_PALIVO",
    "PRIEMERNA_RYCHLOST_KMH",
    "SMEROVE_SKUPINY",
    "STAV_ARCHIV",
    "STAV_DOLADENIE",
    "STAV_FAKTUROVANE",
    "STAV_KONTROLA",
    "STAV_VYUCTOVANY",
    "STAVY_DOPYTU",
    "VYCHODISKO",
    "ZONA_CERVENA",
    "ZONA_ODZNAK",
    "ZONA_ORANZOVA",
    "ZONA_POPIS",
    "ZONA_PORADIE",
    "ZONA_ZELENA",
    "ZONA_ZLTA",
    "_cislo",
    "ako_cas",
    "ako_datum",
    "bez_diakritiky",
    "je_krizovy_text",
    "kategoria_sluzby",
    "kod_krajiny",
    "minuty_jazdy",
    "nacitaj_csv_partnerov",
    "najdi_trasu",
    "nastav_pravidlo",
    "navrhni_zretazenie_trasy",
    "nazov_krajiny",
    "normalizuj_stav_dopytu",
    "odchod_a_koniec",
    "peniaze",
    "prevod_meny",
    "resetuj_pravidla",
    "rozpoznej_kontext_lokality",
    "sadzba_za_hodinu",
    "stravne_za_cas",
    "vyhodnot_harmonogram",
    "vyhodnot_zonu_semafora",
    "vypocitaj_naklady",
    "vypocitaj_zretazenu_trasu",
    "ziskaj_pravidlo",
    "zostav_hlavicku_idoklady",
]
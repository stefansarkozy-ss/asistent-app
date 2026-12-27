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
        "phm_nafta": 1.80,
        "stravne": ((5, 12, 7.80), (12, 18, 11.60), (18, 10_000, 17.40)),
        "entita": "PhDr. Štefan Šarközy (SR)",
        "idoklady_okruh": "SR_EUR",
        "timezone": "Europe/Bratislava",
        "sadzba_cesta_hod": 25.0,
    },
    "ČR": {
        "mena": "CZK",
        "symbol": "Kč",
        "nahrada_za_km": 5.90,
        "phm_benzin": 41.80,
        "phm_nafta": 45.00,
        "stravne": ((5, 12, 155.0), (12, 18, 236.0), (18, 10_000, 370.0)),
        "entita": "Etien Institut s.r.o. (ČR)",
        "idoklady_okruh": "CR_CZK",
        "timezone": "Europe/Prague",
        "sadzba_cesta_hod": 625.0,
    },
}

KURZ_EUR_CZK: float = 25.0
PREDVOLENA_SPOTREBA: float = 8.3
PREDVOLENE_PALIVO: str = "nafta"
PREDVOLENA_CENA_NAFTY_EUR: float = 1.80
MAX_DENNY_LIMIT_HODIN: float = 10.0
MIN_HODINOVY_VYNOS_EUR: float = 50.0
KONTROLA_MIN_HODINOVEHO_VYNOSU: bool = False
SADZBA_CAS_CESTY_EUR: float = 25.0

# Jednotné pracovné stavy naprieč databázou a modulmi
STAV_KONTROLA = "NA_KONTROLU"
STAV_DOLADENIE = "NA_DOLADENIE"
STAV_VYUCTOVANY = "VYÚČTOVANÝ"
STAV_FAKTUROVANE = "FAKTUROVANÉ"
STAV_ARCHIV = "ARCHIVOVANÉ"

STAVY_DOPYTU: list[str] = [
    "NOVÝ",
    "ROZPRACOVANÉ",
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

# Variabilná konfigurácia pre beh aplikácie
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
        "min_hodinovy_vynos_eur": MIN_HODINOVY_VYNOS_EUR,
        "sadzba_cesta_hod_eur": SADZBA_CAS_CESTY_EUR,
        "kombinacia_plus_rezim": "max",
        "pouzit_palivo_ako_hlavny_naklad_km": True,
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
    global PRAVIDLA_KONFIG
    PRAVIDLA_KONFIG = copy.deepcopy(_PREDVOLENA_KONFIGURACIA)


def _cislo(hodnota: Any, predvolene: float = 0.0) -> float:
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


def najdi_datum_v_texte(hodnota: Any) -> date | None:
    """Nájde dátum v voľnom texte dopytu (29.12.2026 aj 2026-12-29)."""
    s = str(hodnota or "").strip()
    if not s:
        return None
    m_iso = re.search(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", s)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass
    m_sk = re.search(r"\b(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d{2})\b", s)
    if m_sk:
        try:
            return date(int(m_sk.group(3)), int(m_sk.group(2)), int(m_sk.group(1)))
        except ValueError:
            pass
    return None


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
    return najdi_datum_v_texte(txt)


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
    *,
    po_min: Any | None = None,
) -> tuple[datetime, datetime, datetime]:
    """Vypočíta odchod, začiatok služby a koniec. `po_min` je alias pre `minuty_po`."""
    if po_min is not None:
        minuty_po = po_min
    hod_val = max(0.0, _cislo(hodiny, 0.0))
    pred_min = int(round(max(0.0, _cislo(minuty_tam, 0.0))))
    po_min_val = int(round(max(0.0, _cislo(minuty_po, 0.0))))
    zaciatok = datetime.combine(datum_obj, cas_obj)
    odchod = zaciatok - timedelta(minutes=pred_min)
    koniec = zaciatok + timedelta(hours=hod_val, minutes=po_min_val)
    return odchod, zaciatok, koniec


def casove_okno_sluzby_a_cesty(
    datum_obj: date,
    zaciatok_sluzby: Any,
    hodiny_sluzby: Any,
    km_efektivne: Any = 0.0,
    hodiny_cesty_zadane: Any = 0.0,
    rezerva_minuty: Any = 15,
) -> dict[str, Any]:
    """Vypočíta jednotné časové okno služby a cesty (odchod, začiatok, koniec, návrat)."""
    t_start = ako_cas(zaciatok_sluzby) or time(9, 0)
    hod_s = max(0.0, _cislo(hodiny_sluzby, 0.0))
    km_val = max(0.0, _cislo(km_efektivne, 0.0))
    hod_c_zad = max(0.0, _cislo(hodiny_cesty_zadane, 0.0))
    rezerva_m = int(round(max(0.0, _cislo(rezerva_minuty, 15.0))))

    min_jazdy = minuty_jazdy(km_val)
    hod_cesty = round(hod_c_zad if hod_c_zad > 0 else (min_jazdy / 60.0), 2)
    polovica_cesty_min = int(round((hod_cesty * 60.0) / 2.0)) if km_val > 0 or hod_c_zad > 0 else 0

    odchod, sluzba_od_dt, sluzba_do_dt = odchod_a_koniec(
        datum_obj,
        t_start,
        hod_s,
        polovica_cesty_min + (rezerva_m if polovica_cesty_min > 0 else 0),
        minuty_po=0,
    )
    navrat_dt = sluzba_do_dt + timedelta(minutes=polovica_cesty_min + (rezerva_m if polovica_cesty_min > 0 else 0))

    return {
        "sluzba_od": sluzba_od_dt.time(),
        "sluzba_do": sluzba_do_dt.time(),
        "cesta_od": odchod.time(),
        "cesta_do": navrat_dt.time(),
        "hodiny_cesty": hod_cesty,
        "minuty_jazdy": min_jazdy,
    }


def nacitaj_csv_partnerov(chyby: list[str] | None = None) -> list[dict[str, str]]:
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


def km_efektivne(km_zadane: Any, tam_a_spat: bool = False) -> float:
    """Jediný bod násobenia ×2. Vstup je jednosmerná vzdialenosť, ak je tam_a_spat zapnuté."""
    km = max(0.0, _cislo(km_zadane, 0.0))
    if bool(tam_a_spat):
        return round(km * 2.0, 2)
    return round(km, 2)


def cas_efektivne(cas_jednosmerne_h: Any, tam_a_spat: bool = False) -> float:
    """Jediný bod násobenia ×2 pre čas jazdy. Vstup je jednosmerný čas v hodinách."""
    cas = max(0.0, _cislo(cas_jednosmerne_h, 0.0))
    if bool(tam_a_spat):
        return round(cas * 2.0, 2)
    return round(cas, 2)


def uprava_ceny_casu_cesty_z_hodnoty(hodnota: Any, krajina: Any = "SR") -> float:
    """Úprava položky Cesta (čas). Chýbajúca hodnota = 0. CZ drží krok 50 Kč."""
    uprava = _cislo(hodnota, 0.0)
    if kod_krajiny(krajina) == "ČR":
        return float(int(round(uprava / 50.0) * 50.0))
    return round(uprava, 2)


def km_tam_jednosmerne(miesto: str | None) -> float:
    """Jednosmerné km z východiska. KM_TAM je historicky spiatočná vzdialenosť."""
    trasa = najdi_trasu(miesto)
    if not trasa:
        return 0.0
    return round(max(0.0, float(trasa[1])) / 2.0, 1)


def km_zo_stareho_zaznamu(zaznam: dict[str, Any] | None) -> dict[str, Any]:
    """Načíta km zo staršieho záznamu. Chýbajúce pole cez nesmie zhodiť výpočet."""
    d = zaznam if isinstance(zaznam, dict) else {}
    km_raw = max(0.0, _cislo(d.get("km_spolu", d.get("km")), 0.0))
    cez = d.get("cez", d.get("medzizastavky", []))
    if not isinstance(cez, list):
        cez = []
    tam_a_spat = bool(d.get("tam_a_spat")) and not bool(d.get("km_je_spolu"))
    if d.get("km_spolu") not in (None, "") or d.get("km_je_spolu"):
        tam_a_spat = False
        km_spolu = round(km_raw, 2)
        km_zadane = km_spolu
    else:
        km_zadane = km_raw
        km_spolu = km_efektivne(km_zadane, tam_a_spat)
    return {
        "km_zadane": km_zadane,
        "tam_a_spat": tam_a_spat,
        "km_spolu": km_spolu,
        "cez": [str(x).strip() for x in cez if str(x or "").strip()],
        "korekcia": 0.0,
        "uprava_ceny_casu_cesty": uprava_ceny_casu_cesty_z_hodnoty(
            d.get("uprava_ceny_casu_cesty", d.get("uprava_cesta")),
            d.get("krajina") or "SR",
        ),
    }


def najdi_trasu(text: str | None) -> tuple[str, int] | None:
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
    rychlost = max(
        1.0,
        _cislo(ziskaj_pravidlo("ekonomika.priemerna_rychlost_kmh", PRIEMERNA_RYCHLOST_KMH), PRIEMERNA_RYCHLOST_KMH),
    )
    return int(round((km_val / rychlost) * 60.0))


def rozpoznej_kontext_lokality(text: str | None) -> dict[str, Any]:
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
        km1 = float(KM_TAM.get(u1, 0)) / 2.0
        km2 = float(KM_TAM.get(u2, 0)) / 2.0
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
    prv = str(nazov or "").split("+")[0].strip()
    text = bez_diakritiky(prv)
    if not text:
        return "Supervízia"

    tokeny = set(re.findall(r"[a-z0-9]+", text))

    if "ki" in tokeny or any(k in text for k in ("kriz", "debrief", "intervenci")):
        return "Krízová intervencia"
    if "v" in tokeny or any(k in text for k in ("vzdel", "kurz", "skol", "semin", "workshop")):
        return "Vzdelávanie / Kurz"
    if "k" in tokeny or any(k in text for k in ("konzult", "metod", "kouc", "porad")):
        return "Konzultácia v teréne"
    if "ine" in tokeny or text.startswith("ine"):
        return "Iné"
    if "ss" in tokeny or "si" in tokeny or any(k in text for k in ("superviz", "metasuperviz")):
        return "Supervízia"
    return "Supervízia"


def rozloz_kombinaciu_sluzieb(sluzba: str | None, krajina: Any = "SR") -> dict[str, Any]:
    kod = kod_krajiny(krajina)
    cennik = HODINOVE_SADZBY.get(kod, HODINOVE_SADZBY["SR"])
    raw = str(sluzba or "").strip()
    casti = [c.strip() for c in raw.split("+") if c.strip()] if "+" in raw else ([raw] if raw else ["Supervízia"])

    polozky: list[dict[str, Any]] = []
    for c in casti:
        kat = kategoria_sluzby(c)
        sadzba = float(cennik.get(kat, cennik.get("Supervízia", 55.0)))
        polozky.append({"vstup": c, "kategoria": kat, "sadzba": sadzba})

    sadzby = [p["sadzba"] for p in polozky] if polozky else [float(cennik["Supervízia"])]
    rezim = str(ziskaj_pravidlo("ekonomika.kombinacia_plus_rezim", "max") or "max").lower()

    if len(sadzby) == 1:
        efektivna = sadzby[0]
    elif rezim == "first":
        efektivna = sadzby[0]
    elif rezim == "avg":
        efektivna = round(sum(sadzby) / len(sadzby), 2)
    else:
        efektivna = max(sadzby)

    return {
        "krajina": kod,
        "mena": LEGISLATIVA[kod]["mena"],
        "polozky": polozky,
        "sadzba_max": max(sadzby),
        "sadzba_prva": sadzby[0],
        "sadzba_priemer": round(sum(sadzby) / len(sadzby), 2),
        "efektivna_sadzba": float(efektivna),
    }


def sadzba_za_hodinu(sluzba: str | None, krajina: Any) -> float:
    rozklad = rozloz_kombinaciu_sluzieb(sluzba, krajina)
    return float(rozklad["efektivna_sadzba"])


def vypocitaj_polozky_sluzieb(
    polozky: list[dict[str, Any]] | list[tuple[Any, Any, Any]] | None,
    krajina: Any = "SR",
) -> dict[str, Any]:
    """Spracuje viacero riadkov služieb s vlastnými hodinami a sadzbami."""
    kod = kod_krajiny(krajina)
    cennik = HODINOVE_SADZBY.get(kod, HODINOVE_SADZBY["SR"])
    spracovane: list[dict[str, Any]] = []
    hodiny_spolu = 0.0
    suma_spolu = 0.0

    for item in polozky or []:
        if isinstance(item, dict):
            nazov = str(item.get("sluzba") or item.get("nazov") or "Supervízia").strip() or "Supervízia"
            hod = max(0.0, _cislo(item.get("hodiny"), 0.0))
            kat = kategoria_sluzby(nazov)
            predvolena = float(cennik.get(kat, cennik.get("Supervízia", 55.0)))
            sadzba = max(0.0, _cislo(item.get("sadzba"), predvolena))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            nazov = str(item[0] or "Supervízia").strip() or "Supervízia"
            hod = max(0.0, _cislo(item[1], 0.0))
            kat = kategoria_sluzby(nazov)
            predvolena = float(cennik.get(kat, cennik.get("Supervízia", 55.0)))
            sadzba = max(0.0, _cislo(item[2] if len(item) >= 3 else predvolena, predvolena))
        else:
            continue

        medzisucet = round(hod * sadzba, 2)
        hodiny_spolu = round(hodiny_spolu + hod, 2)
        suma_spolu = round(suma_spolu + medzisucet, 2)
        spracovane.append(
            {
                "sluzba": nazov,
                "kategoria": kat,
                "hodiny": round(hod, 2),
                "sadzba": round(sadzba, 2),
                "medzisucet": medzisucet,
            }
        )

    efektivna_sadzba = round(suma_spolu / hodiny_spolu, 2) if hodiny_spolu > 0 else 0.0
    return {
        "polozky": spracovane,
        "hodiny_spolu": hodiny_spolu,
        "suma_spolu": suma_spolu,
        "efektivna_sadzba": efektivna_sadzba,
    }


def stravne_za_cas(krajina: Any, hodiny_mimo: Any) -> float:
    hod = max(0.0, _cislo(hodiny_mimo, 0.0))
    pasma = LEGISLATIVA[kod_krajiny(krajina)]["stravne"]
    for od_hod, do_hod, suma in pasma:
        if od_hod <= hod < do_hod:
            return float(suma)
    return 0.0


def vypocitaj_naklady(
    krajina: Any,
    sluzba: str | None,
    hodiny_sluzby: Any,
    km_tam: Any,
    spatocna: bool = False,
    zretazene_km: Any = None,
    hodiny_mimo: Any = None,
    spotreba_l_100km: Any = None,
    palivo: str | None = None,
    cena_paliva: Any = None,
    ubytovanie: Any = 0.0,
    polozky_sluzieb: list[dict[str, Any]] | list[tuple[Any, Any, Any]] | None = None,
) -> dict[str, Any]:
    kod = kod_krajiny(krajina)
    info = LEGISLATIVA[kod]
    km_base = max(0.0, _cislo(km_tam, 0.0))
    ubyt = max(0.0, _cislo(ubytovanie, 0.0))

    rozpis_poloziek = vypocitaj_polozky_sluzieb(polozky_sluzieb, kod) if polozky_sluzieb else None
    hod_s = max(0.0, rozpis_poloziek["hodiny_spolu"] if rozpis_poloziek else _cislo(hodiny_sluzby, 0.0))

    if zretazene_km is not None and _cislo(zretazene_km, -1.0) >= 0:
        nasobok = _cislo(ziskaj_pravidlo("ekonomika.zretazenie_nasobok_km", 1.0), 1.0)
        uctovane_km = round(_cislo(zretazene_km, 0.0) * nasobok, 1)
    elif spatocna:
        nasobok = _cislo(ziskaj_pravidlo("ekonomika.spatocna_nasobobok_km", 2.0), 2.0)
        uctovane_km = round(km_base * nasobok, 1)
    else:
        nasobok = _cislo(ziskaj_pravidlo("ekonomika.samostatna_nasobok_km", 1.0), 1.0)
        uctovane_km = round(km_base * nasobok, 1)

    hod_cesty = round(minuty_jazdy(uctovane_km) / 60.0, 2)
    mimo_hod = max(hod_s + hod_cesty, _cislo(hodiny_mimo, 0.0)) if hodiny_mimo is not None else round(hod_s + hod_cesty, 2)

    if rozpis_poloziek and rozpis_poloziek["polozky"]:
        sadzba_h = rozpis_poloziek["efektivna_sadzba"]
        odmena_orientacna = rozpis_poloziek["suma_spolu"]
    else:
        sadzba_h = sadzba_za_hodinu(sluzba, kod)
        odmena_orientacna = round(hod_s * sadzba_h, 2)

    nahrada_km_sadzba = _cislo(info.get("nahrada_za_km"), 0.0)
    nahrada_za_km = round(uctovane_km * nahrada_km_sadzba, 2)

    spotreba = max(
        0.0,
        _cislo(
            spotreba_l_100km if spotreba_l_100km is not None else ziskaj_pravidlo("ekonomika.predvolena_spotreba", PREDVOLENA_SPOTREBA),
            PREDVOLENA_SPOTREBA,
        ),
    )
    typ_paliva = str(palivo or ziskaj_pravidlo("ekonomika.predvolene_palivo", PREDVOLENE_PALIVO) or "benzin").strip().lower()
    predvolena_cena_phm = _cislo(info.get("phm_nafta" if "naft" in typ_paliva or "dies" in typ_paliva else "phm_benzin"), 0.0)
    cena_phm = max(0.0, _cislo(cena_paliva, predvolena_cena_phm)) if cena_paliva is not None else predvolena_cena_phm
    naklad_phm = round((uctovane_km / 100.0) * spotreba * cena_phm, 2)

    stravne = stravne_za_cas(kod, mimo_hod)
    hlavny_naklad_km = (
        naklad_phm
        if (bool(ziskaj_pravidlo("ekonomika.pouzit_palivo_ako_hlavny_naklad_km", True)) and naklad_phm > 0.0)
        else nahrada_za_km
    )
    priame_naklady = round(hlavny_naklad_km + stravne + ubyt, 2)

    return {
        "krajina": kod,
        "mena": info["mena"],
        "symbol": info["symbol"],
        "kategoria_sluzby": kategoria_sluzby(sluzba),
        "hodinova_sadzba": sadzba_h,
        "odmena_orientacna": odmena_orientacna,
        "cena_sluzby": odmena_orientacna,
        "celkom": odmena_orientacna,
        "uctovane_km": uctovane_km,
        "hodiny_cesty": hod_cesty,
        "hodiny_mimo": mimo_hod,
        "nahrada_za_km": nahrada_za_km,
        "naklady_km": hlavny_naklad_km,
        "naklad_phm": naklad_phm,
        "cena_paliva": cena_phm,
        "spotreba_l_100km": spotreba,
        "stravne": stravne,
        "ubytovanie": ubyt,
        "priame_naklady": priame_naklady,
        "polozky_sluzieb": rozpis_poloziek["polozky"] if rozpis_poloziek else [],
    }


MENOVATEL_HODINOVEHO_VYNOSU = "sluzba"


def sadzba_cesty_za_hodinu(krajina: Any) -> float:
    """Sadzba času cesty v mene krajiny: 25 €/h SR, 625 Kč/h ČR."""
    kod = kod_krajiny(krajina)
    return float(LEGISLATIVA.get(kod, LEGISLATIVA["SR"]).get("sadzba_cesta_hod") or SADZBA_CAS_CESTY_EUR)


def cena_nafty_pre_krajinu(krajina: Any) -> float:
    kod = kod_krajiny(krajina)
    return float(LEGISLATIVA.get(kod, LEGISLATIVA["SR"]).get("phm_nafta") or PREDVOLENA_CENA_NAFTY_EUR)


def vypocitaj_sucet_formulara(
    polozky_sluzieb: list[tuple[str, float, float]],
    *,
    km_zadane: float,
    tam_a_spat: bool,
    hodiny_cesty: float = 0.0,
    cas_jednosmerne_h: float | None = None,
    ubytovanie: float = 0.0,
    korekcia: float = 0.0,
    uprava_ceny_casu_cesty: float = 0.0,
    spotreba_l_100km: float = PREDVOLENA_SPOTREBA,
    cena_paliva: float | None = None,
    krajina: str = "SR",
) -> dict[str, Any]:
    """Súčet formulára: služby + čas cesty + palivo z km_efektivne + ubytovanie."""
    _ = korekcia
    km_spolu = km_efektivne(km_zadane, tam_a_spat)
    if cas_jednosmerne_h is not None:
        hodiny_cesty_ef = cas_efektivne(cas_jednosmerne_h, tam_a_spat)
    else:
        hodiny_cesty_ef = max(0.0, _cislo(hodiny_cesty, 0.0))
    suma_sluzby = round(
        sum(max(0.0, _cislo(h, 0.0)) * max(0.0, _cislo(s, 0.0)) for _n, h, s in polozky_sluzieb),
        2,
    )
    hodiny_sluzby = round(sum(max(0.0, _cislo(h, 0.0)) for _n, h, _s in polozky_sluzieb), 2)
    ekonomika = vypocitaj_spolocnu_ekonomiku(
        krajina=krajina,
        suma_sluzby=suma_sluzby,
        hodiny_sluzby=hodiny_sluzby,
        hodiny_cesty=hodiny_cesty_ef,
        kilometre_spolu=km_spolu,
        ubytovanie=ubytovanie,
        korekcia=0.0,
        uprava_ceny_casu_cesty=uprava_ceny_casu_cesty,
        spotreba_l_100km=spotreba_l_100km,
        cena_paliva=cena_paliva,
        palivovy_rezim=True,
    )
    sucet_riadkov = round(
        float(ekonomika["suma_sluzby"])
        + float(ekonomika["suma_cesta"])
        + float(ekonomika["suma_km"])
        + float(ekonomika["ubytovanie"]),
        2,
    )
    return {
        "km_spolu": km_spolu,
        "hodiny_sluzby": hodiny_sluzby,
        "hodiny_cesty": hodiny_cesty_ef,
        "suma_sluzby": float(ekonomika["suma_sluzby"]),
        "suma_cesta": float(ekonomika["suma_cesta"]),
        "suma_cesta_zaklad": float(ekonomika.get("suma_cesta_zaklad") or 0.0),
        "uprava_ceny_casu_cesty": float(ekonomika.get("uprava_ceny_casu_cesty") or 0.0),
        "suma_km": float(ekonomika["suma_km"]),
        "ubytovanie": float(ekonomika["ubytovanie"]),
        "korekcia": 0.0,
        "sucet_riadkov": sucet_riadkov,
        "spolu": float(ekonomika["spolu"]),
        "rozdiel": round(sucet_riadkov - float(ekonomika["spolu"]), 2),
        "mena": ekonomika["mena"],
        "ekonomika": ekonomika,
    }


def vypocitaj_spolocnu_ekonomiku(
    krajina: Any,
    suma_sluzby: Any,
    hodiny_sluzby: Any,
    hodiny_cesty: Any,
    kilometre_spolu: Any,
    ubytovanie: Any = 0.0,
    korekcia: Any = 0.0,
    uprava_ceny_casu_cesty: Any = 0.0,
    spotreba_l_100km: Any = None,
    cena_paliva: Any = None,
    palivovy_rezim: bool = True,
) -> dict[str, Any]:
    """
    Jednotný prepočet Spolu, Cesta, Km, priamych nákladov, čistého výnosu
    a reálneho hodinového výnosu.

    Palivový režim: nafta 8,3 l/100 km, 1,80 €/l SR, 45 Kč/l ČR.
    Menovateľ reálneho hodinového výnosu: len čas služby.
    Hodnota času cesty sa od čistého výnosu odpočítava rovnako vo všetkých moduloch.
    Pri 0 km sa čas cesty ani náklad km nedopočítavajú z časového okna.
    """
    kod = kod_krajiny(krajina)
    info = LEGISLATIVA.get(kod, LEGISLATIVA["SR"])
    hod_sl = max(0.0, _cislo(hodiny_sluzby, 0.0))
    km = max(0.0, _cislo(kilometre_spolu, 0.0))
    km_chyba = km <= 0.0
    hod_cs = 0.0 if km_chyba else max(0.0, _cislo(hodiny_cesty, 0.0))
    ubyt = max(0.0, _cislo(ubytovanie, 0.0))
    _ = korekcia
    kor = 0.0
    uprava_cesty = uprava_ceny_casu_cesty_z_hodnoty(uprava_ceny_casu_cesty, kod)
    sluzba = max(0.0, _cislo(suma_sluzby, 0.0))
    spotreba = max(
        0.0,
        _cislo(
            PREDVOLENA_SPOTREBA if spotreba_l_100km is None else spotreba_l_100km,
            PREDVOLENA_SPOTREBA,
        ),
    )
    cena_l = max(
        0.0,
        _cislo(
            cena_nafty_pre_krajinu(kod) if cena_paliva is None else cena_paliva,
            cena_nafty_pre_krajinu(kod),
        ),
    )
    sadzba_cesta = sadzba_cesty_za_hodinu(kod)
    naklad_km = 0.0
    if not km_chyba:
        if palivovy_rezim and spotreba > 0.0 and cena_l > 0.0:
            naklad_km = round((km / 100.0) * spotreba * cena_l, 2)
        else:
            naklad_km = round(km * _cislo(info.get("nahrada_za_km"), 0.0), 2)
    suma_cesta_zaklad = round(hod_cs * sadzba_cesta, 2)
    suma_cesta = round(suma_cesta_zaklad + uprava_cesty, 2)
    spolu = round(sluzba + suma_cesta + naklad_km + ubyt + kor, 2)
    priame = round(naklad_km + ubyt, 2)
    cisty = round(spolu - priame, 2)
    hodnota_cesty = suma_cesta
    if hod_sl > 0.0:
        realny = round((cisty - hodnota_cesty) / hod_sl, 2)
    else:
        realny = 0.0
    return {
        "krajina": kod,
        "mena": info["mena"],
        "symbol": info["symbol"],
        "hodiny_sluzby": hod_sl,
        "hodiny_cesty": hod_cs,
        "kilometre_spolu": km,
        "km_chyba": km_chyba,
        "spotreba_l_100km": spotreba,
        "cena_paliva": cena_l,
        "sadzba_cesta_hod": sadzba_cesta,
        "suma_sluzby": round(sluzba, 2),
        "suma_cesta": suma_cesta,
        "suma_cesta_zaklad": suma_cesta_zaklad,
        "uprava_ceny_casu_cesty": uprava_cesty,
        "naklad_km": naklad_km,
        "suma_km": naklad_km,
        "ubytovanie": round(ubyt, 2),
        "korekcia": 0.0,
        "spolu": spolu,
        "celkova_suma": spolu,
        "priame_naklady": priame,
        "priame_naklady_spolu": priame,
        "cisty_vynos": cisty,
        "hodnota_casu_cesta": hodnota_cesty,
        "realny_hod_vynos": realny,
        "menovatel_hodin": hod_sl,
        "menovatel_typ": MENOVATEL_HODINOVEHO_VYNOSU,
        "palivovy_rezim": bool(palivovy_rezim),
    }


def je_krizovy_text(text: str | None) -> bool:
    norm = bez_diakritiky(text)
    if not norm:
        return False
    return any(bez_diakritiky(slovo) in norm for slovo in KRIZOVE_VYRAZY)


def rozhodnutie_dna(datum_obj: Any) -> dict[str, Any]:
    """Jediný zdroj: Po–Št voľný režim, Pi–Ne len schválenie času a práce."""
    den = datum_obj if isinstance(datum_obj, date) else ako_datum(datum_obj)
    if den is None:
        return {
            "volny_rezim": True,
            "pi_ne": False,
            "vyzaduje_schvalenie": False,
            "vyzaduje_vynimku": False,
            "requires_override": False,
        }
    pi_ne = den.weekday() >= 4
    return {
        "volny_rezim": not pi_ne,
        "pi_ne": pi_ne,
        "vyzaduje_schvalenie": pi_ne,
        "vyzaduje_vynimku": pi_ne,
        "requires_override": pi_ne,
    }


def vyhodnot_harmonogram(
    datum_obj: date,
    hodiny: Any,
    sluzba: str | None,
    km_tam: Any = 0.0,
    krajina: Any = None,
    **kwargs: Any,
) -> dict[str, Any]:
    _ = (krajina, kwargs)
    weekday = datum_obj.weekday()
    hod = max(0.0, _cislo(hodiny, 0.0))
    km_val = max(0.0, _cislo(km_tam, 0.0))
    varovania: list[str] = []
    vyzaduje_vynimku = False

    ho_dni = list(ziskaj_pravidlo("harmonogram.home_office_dni", [0, 4]) or [0, 4])
    hlavne_dni = list(ziskaj_pravidlo("harmonogram.hlavne_dni", [1, 2, 3]) or [1, 2, 3])
    vikend_dni = list(ziskaj_pravidlo("harmonogram.vikend_dni", [5, 6]) or [5, 6])
    min_h = _cislo(ziskaj_pravidlo("harmonogram.min_hodin_hlavny_den", 4.0), 4.0)
    ideal_od = _cislo(ziskaj_pravidlo("harmonogram.ideal_hodin_od", 5.0), 5.0)
    ideal_do = _cislo(ziskaj_pravidlo("harmonogram.ideal_hodin_do", 8.0), 8.0)
    max_h = _cislo(ziskaj_pravidlo("harmonogram.max_hodin_den", MAX_DENNY_LIMIT_HODIN), MAX_DENNY_LIMIT_HODIN)
    upozornit_rozsah = bool(ziskaj_pravidlo("harmonogram.upozornovat_na_rozsah_hodin", False))
    piatok_vynimka = bool(ziskaj_pravidlo("harmonogram.piatok_vyjazd_vyzaduje_vynimku", True))
    pondelok_var = bool(ziskaj_pravidlo("harmonogram.pondelok_vyjazd_upozornenie", True))
    vikend_povolene = tuple(
        ziskaj_pravidlo("harmonogram.vikend_povolene_sluzby", ("superviz", "vzdel", "kurz", "kriz")) or ()
    )

    if weekday in vikend_dni:
        text = bez_diakritiky(sluzba)
        povolene = any(bez_diakritiky(str(k)) in text for k in vikend_povolene)
        if not povolene:
            varovania.append("Víkend: služba je len informácia. Zápis čaká na schválenie času a práce.")
    elif weekday == 4 and 4 in ho_dni and piatok_vynimka:
        varovania.append("Piatok: čas, rozsah, trasa a práca sú informačný radar. Zápis čaká na schválenie.")
    elif weekday == 0 and 0 in ho_dni and pondelok_var:
        varovania.append("Pondelok je voľný režim. Deň, čas ani práca zápis neblokujú.")

    if weekday in hlavne_dni and 0 < hod < min_h:
        varovania.append(f"Plánovaných je len {hod:g} h, obvyklé minimum pre hlavný deň je {min_h:g} h.")
    elif upozornit_rozsah and hod > 0 and not (ideal_od <= hod <= ideal_do):
        varovania.append(f"Hodiny ({hod:g} h) sú mimo ideálneho rozsahu {ideal_od:g}–{ideal_do:g} h.")

    if hod > max_h:
        varovania.append(f"Denný limit služby je {max_h:g} h, zadaných je {hod:g} h.")

    vyzaduje_vynimku = bool(rozhodnutie_dna(datum_obj)["vyzaduje_vynimku"])

    if km_val >= 500:
        varovania.append(f"Dlhý presun ({km_val:g} km) – odporúča sa zvážiť nocľah alebo zreťazenie trasy.")

    return {
        "vyzaduje_vynimku": vyzaduje_vynimku,
        "varovania": varovania,
    }


def vyhodnot_semafor(
    *,
    je_kriza: bool = False,
    vyzaduje_potvrdenie: bool = False,
    chyba_datum: bool = False,
    chyba_miesto: bool = False,
    chyba_sluzba: bool = False,
    ma_nadvaznost_alebo_navrh: bool = False,
    je_komplet_spracovane: bool = False,
) -> dict[str, str]:
    kriza_prioritne = bool(ziskaj_pravidlo("semafor.kriza_pred_chybajucimi_udajmi", True))
    chybaju_udaje = bool(chyba_datum or chyba_miesto or chyba_sluzba)

    if je_kriza and (kriza_prioritne or not chybaju_udaje):
        zona = ZONA_CERVENA
    elif chybaju_udaje:
        zona = ZONA_ORANZOVA
    elif vyzaduje_potvrdenie:
        zona = ZONA_CERVENA
    elif je_komplet_spracovane and not ma_nadvaznost_alebo_navrh:
        zona = ZONA_ZELENA
    elif ma_nadvaznost_alebo_navrh:
        zona = ZONA_ZLTA
    else:
        zona = ZONA_ZELENA if je_komplet_spracovane else ZONA_ZLTA

    return {
        "zona": zona,
        "odznak": ZONA_ODZNAK[zona],
        "popis": ZONA_POPIS[zona],
    }


def vyhodnot_zonu_semafora(
    chybajuce_udaje: list[str] | tuple[str, ...] | bool = False,
    je_kriza: bool = False,
    vyzaduje_vynimku: bool = False,
    vynimka_potvrdena: bool = False,
    komplet_spracovane: bool = False,
    *,
    chyba_datum: bool = False,
    chyba_miesto: bool = False,
    chyba_sluzba: bool = False,
    ma_nadvaznost_alebo_navrh: bool = False,
    je_komplet_spracovane: bool | None = None,
) -> dict[str, Any]:
    ma_chybajuce = (
        bool(chybajuce_udaje)
        if isinstance(chybajuce_udaje, (list, tuple, set, bool))
        else bool(chyba_datum or chyba_miesto or chyba_sluzba)
    )
    komplet = bool(komplet_spracovane if je_komplet_spracovane is None else je_komplet_spracovane) and not ma_chybajuce
    vyzaduje_potvrdenie = bool(vyzaduje_vynimku and not vynimka_potvrdena)

    vysledok = vyhodnot_semafor(
        je_kriza=je_kriza,
        vyzaduje_potvrdenie=vyzaduje_potvrdenie,
        chyba_datum=ma_chybajuce or chyba_datum,
        chyba_miesto=chyba_miesto,
        chyba_sluzba=chyba_sluzba,
        ma_nadvaznost_alebo_navrh=ma_nadvaznost_alebo_navrh,
        je_komplet_spracovane=komplet,
    )
    zona = vysledok["zona"]
    return {
        "zona": zona,
        "odznak": vysledok["odznak"],
        "popis": vysledok["popis"],
        "poradie": ZONA_PORADIE.get(zona, 2),
        "mozny_posun_do_zelenej": (not ma_chybajuce) and (not vyzaduje_potvrdenie),
        "potrebuje_super_bossa": bool(je_kriza or vyzaduje_potvrdenie),
    }


def zostav_hlavicku_idoklady(
    krajina: Any = "SR",
    partner: str | None = None,
    sluzba: str | None = None,
    datum_akcie: Any = None,
    suma: Any = 0.0,
    mena: str | None = None,
    poznamka: str | None = None,
) -> dict[str, Any]:
    kod = kod_krajiny(krajina or partner or mena)
    info = LEGISLATIVA.get(kod, LEGISLATIVA["SR"])
    ciel_mena = str(mena or info.get("mena") or ("CZK" if kod == "ČR" else "EUR")).strip().upper()
    if ciel_mena in {"€"}:
        ciel_mena = "EUR"
    elif ciel_mena in {"KČ", "KC"}:
        ciel_mena = "CZK"

    hodnota = _cislo(suma, 0.0)
    if ciel_mena != info.get("mena"):
        hodnota = prevod_meny(hodnota, ciel_mena, str(info.get("mena") or "EUR"))
        ciel_mena = str(info.get("mena") or "EUR")

    dt_obj = ako_datum(datum_akcie) or date.today()
    kat_sluzby = kategoria_sluzby(sluzba)

    return {
        "krajina": kod,
        "nazov_krajiny": nazov_krajiny(kod),
        "entita": info.get("entita", ""),
        "idoklady_okruh": info.get("idoklady_okruh", "SR_EUR" if kod == "SR" else "CR_CZK"),
        "mena": ciel_mena,
        "symbol": info.get("symbol", "€" if ciel_mena == "EUR" else "Kč"),
        "timezone": info.get("timezone", "Europe/Bratislava" if kod == "SR" else "Europe/Prague"),
        "partner": str(partner or "").strip(),
        "sluzba": str(sluzba or kat_sluzby).strip(),
        "kategoria_sluzby": kat_sluzby,
        "datum_akcie": dt_obj.isoformat(),
        "suma": round(hodnota, 2),
        "poznamka": str(poznamka or "").strip(),
    }
# ==============================================================================
# moduly/vyjazd_modul.py - ROBUSTNÝ DISPEČER VÝJAZDOV, TRÁS & NÁHRAD (2026)
# Prepojené na app.py, pravidla.py, validator.py, databaze.py a dopyty_modul.py
# ==============================================================================
from __future__ import annotations

import datetime as dt
import hashlib
import math
import os
import sqlite3
import urllib.parse
from typing import Any

import pandas as pd
import streamlit as st

try:
    from databaze import DB_PATH, get_connection, init_all_tables
except Exception:
    try:
        from databaze import DB_PATH
    except Exception:
        DB_PATH = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "asistent.db",
        )

    def get_connection(db_path: str | None = None) -> sqlite3.Connection:
        conn = sqlite3.connect(db_path or DB_PATH, check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def init_all_tables() -> None:
        pass

try:
    from validator import EtienAsistentValidator, PRAHY_VALIDATORA  # type: ignore
except Exception:
    EtienAsistentValidator = None  # type: ignore[misc, assignment]
    PRAHY_VALIDATORA = {"max_hodin_den": 10.0, "max_hodin_tyzden": 32.0}

try:
    from pravidla import (  # type: ignore
        HODINOVE_SADZBY,
        KM_TAM,
        LEGISLATIVA,
        MAX_DENNY_LIMIT_HODIN,
        MESTA_CR,
        PREDVOLENA_SPOTREBA,
        PREDVOLENE_PALIVO,
        PRIEMERNA_RYCHLOST_KMH,
        VYCHODISKO,
        ZONA_CERVENA,
        ZONA_ODZNAK,
        ZONA_ORANZOVA,
        ZONA_POPIS,
        ZONA_PORADIE,
        ZONA_ZELENA,
        ZONA_ZLTA,
        _cislo,
        ako_datum,
        bez_diakritiky,
        casove_okno_sluzby_a_cesty,
        je_krizovy_text,
        kategoria_sluzby,
        kod_krajiny,
        navrhni_zretazenie_trasy,
        peniaze,
        rozhodnutie_dna,
        rozpoznej_kontext_lokality,
        vyhodnot_harmonogram,
        vyhodnot_zonu_semafora,
        vypocitaj_naklady,
    )
except Exception:
    KM_TAM = {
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
    MESTA_CR = {"brno", "praha", "bystřice nad pernštejnem", "zlobice", "orlová"}
    VYCHODISKO = "Bratislava a okolie"
    PRIEMERNA_RYCHLOST_KMH = 70
    MAX_DENNY_LIMIT_HODIN = 10.0
    PREDVOLENA_SPOTREBA = 7.5
    PREDVOLENE_PALIVO = "benzin"
    HODINOVE_SADZBY = {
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
    LEGISLATIVA = {
        "SR": {
            "mena": "EUR",
            "symbol": "€",
            "zakladna_nahrada_km": 0.313,
            "stravne_5_12h": 9.80,
            "stravne_12_18h": 14.60,
            "stravne_nad_18h": 21.70,
            "phm_benzin": 1.65,
            "phm_nafta": 1.58,
            "entita": "PhDr. Štefan Šarközy (SR)",
            "idoklady_okruh": "SR_EUR",
        },
        "ČR": {
            "mena": "CZK",
            "symbol": "Kč",
            "zakladna_nahrada_km": 5.90,
            "stravne_5_12h": 155.0,
            "stravne_12_18h": 235.0,
            "stravne_nad_18h": 365.0,
            "phm_benzin": 41.80,
            "phm_nafta": 44.50,
            "entita": "Etien Institut s.r.o. (ČR)",
            "idoklady_okruh": "CR_CZK",
        },
    }
    ZONA_CERVENA, ZONA_ORANZOVA, ZONA_ZLTA, ZONA_ZELENA = "ČERVENÁ", "ORANŽOVÁ", "ŽLTÁ", "ZELENÁ"
    ZONA_ODZNAK = {"ČERVENÁ": "🔴", "ORANŽOVÁ": "🟠", "ŽLTÁ": "🟡", "ZELENÁ": "🟢"}
    ZONA_POPIS = {
        "ČERVENÁ": "Akútny podnet / kríza / pravidlo na potvrdenie",
        "ORANŽOVÁ": "Chýbajú údaje (po doplnení automaticky prejde do žltej)",
        "ŽLTÁ": "Doladenie, návrhy, zreťazenie a nadväznosti",
        "ZELENÁ": "Komplet spracované (uložené / Google Kalendár / iDoklady)",
    }
    ZONA_PORADIE = {"ČERVENÁ": 0, "ORANŽOVÁ": 1, "ŽLTÁ": 2, "ZELENÁ": 3}

    def _cislo(h: Any, predvolene: float = 0.0) -> float:
        try:
            v = float(str(h).replace(",", "."))
            return predvolene if (math.isnan(v) or math.isinf(v)) else v
        except Exception:
            return float(predvolene)

    def ako_datum(h: Any) -> dt.date | None:
        if isinstance(h, dt.datetime):
            return h.date()
        if isinstance(h, dt.date):
            return h
        s = str(h or "").strip()[:10]
        try:
            return dt.datetime.strptime(s, "%Y-%m-%d").date() if s else None
        except Exception:
            return None

    def bez_diakritiky(t: str | None) -> str:
        return "".join(c for c in str(t or "") if c.isalnum() or c.isspace()).lower()

    def casove_okno_sluzby_a_cesty(
        datum_obj: dt.date,
        zaciatok_sluzby: Any,
        hodiny_sluzby: Any,
        km_efektivne: Any = 0.0,
        hodiny_cesty_zadane: Any = 0.0,
        rezerva_minuty: Any = 15,
    ) -> dict[str, Any]:
        t_start = dt.time(9, 0)
        if isinstance(zaciatok_sluzby, dt.time):
            t_start = zaciatok_sluzby
        elif isinstance(zaciatok_sluzby, str) and ":" in zaciatok_sluzby:
            try:
                hh, mm = [int(x) for x in zaciatok_sluzby.strip()[:5].split(":")]
                t_start = dt.time(hh, mm)
            except Exception:
                pass
        hod_s = max(0.0, float(hodiny_sluzby or 0.0))
        km_val = max(0.0, float(km_efektivne or 0.0))
        hod_c_zad = max(0.0, float(hodiny_cesty_zadane or 0.0))
        try:
            rezerva_m = int(round(max(0.0, float(rezerva_minuty if rezerva_minuty is not None else 15))))
        except (TypeError, ValueError):
            rezerva_m = 15
        s_od = dt.datetime.combine(datum_obj, t_start)
        s_do = s_od + dt.timedelta(hours=hod_s)
        hod_c = round(hod_c_zad if hod_c_zad > 0 else (km_val / 70.0), 2)
        pol_min = int(round((hod_c * 60.0) / 2.0)) if km_val > 0 or hod_c_zad > 0 else 0
        if pol_min > 0:
            pol_min += rezerva_m
        cesta_od = s_od - dt.timedelta(minutes=pol_min)
        cesta_do = s_do + dt.timedelta(minutes=pol_min)
        return {
            "sluzba_od": s_od.time(),
            "sluzba_do": s_do.time(),
            "cesta_od": cesta_od.time(),
            "cesta_do": cesta_do.time(),
            "hodiny_cesty": hod_c,
            "minuty_jazdy": int(round(hod_c * 60.0)),
        }

    def je_krizovy_text(t: str | None) -> bool:
        return any(k in bez_diakritiky(t) for k in ("kriza", "akutn", "okamzit", "incident", "ohrozen", "urgent"))

    def kategoria_sluzby(n: str | None) -> str:
        t = bez_diakritiky(n)
        if "kriz" in t:
            return "Krízová intervencia"
        if "vzdel" in t or "kurz" in t:
            return "Vzdelávanie / Kurz"
        if "konzult" in t:
            return "Konzultácia v teréne"
        return "Iné" if t.startswith("ine") else "Supervízia"

    def kod_krajiny(h: Any) -> str:
        u = str(h or "").upper()
        return "ČR" if ("ČR" in u or "CZ" in u or "CZK" in u or any(m in bez_diakritiky(h) for m in MESTA_CR)) else "SR"

    def navrhni_zretazenie_trasy(miesta: list[str]) -> dict[str, Any]:
        clean = [str(m).strip() for m in miesta if str(m or "").strip()]
        return {"da_sa_zretazit": len(clean) > 1, "skupina": "", "poradie_zastavok": clean, "poznamka": ""}

    def peniaze(s: Any, m: str = "EUR") -> str:
        return f"{_cislo(s, 0.0):,.2f} {m}".replace(",", " ").replace(".", ",")

    def rozpoznej_kontext_lokality(t: str | None) -> dict[str, Any]:
        raw = str(t or "").strip()
        kraj = kod_krajiny(raw)
        km = 0
        for k, v in KM_TAM.items():
            if k in bez_diakritiky(raw):
                km = int(v)
                break
        return {"lokalita": raw, "krajina": kraj, "mena": LEGISLATIVA[kraj]["mena"], "km_tam": km}

    def rozhodnutie_dna(datum_obj: Any) -> dict[str, Any]:
        den = datum_obj if hasattr(datum_obj, "weekday") else None
        pi_ne = bool(den is not None and den.weekday() >= 4)
        return {"vyzaduje_vynimku": pi_ne, "requires_override": pi_ne, "pi_ne": pi_ne}

    def vyhodnot_harmonogram(d: dt.date, h: Any, s: str | None, km_tam: Any = 0.0) -> dict[str, Any]:
        return {"vyzaduje_vynimku": False, "varovania": []}

    def vyhodnot_zonu_semafora(
        chybajuce_udaje: list[str] | None = None,
        je_kriza: bool = False,
        vyzaduje_vynimku: bool = False,
        vynimka_potvrdena: bool = False,
        komplet_spracovane: bool = False,
    ) -> dict[str, Any]:
        chyba = [str(x).strip() for x in (chybajuce_udaje or []) if str(x or "").strip()]
        if je_kriza or (vyzaduje_vynimku and not vynimka_potvrdena):
            z = ZONA_CERVENA
        elif chyba:
            z = ZONA_ORANZOVA
        elif komplet_spracovane:
            z = ZONA_ZELENA
        else:
            z = ZONA_ZLTA
        return {"zona": z, "odznak": ZONA_ODZNAK[z], "popis": ZONA_POPIS[z], "poradie": ZONA_PORADIE[z], "chybajuce_udaje": chyba}

    def vypocitaj_naklady(
        krajina: Any,
        sluzba: str | None,
        hodiny_sluzby: Any,
        km_tam: Any,
        spatocna: bool = False,
        spotreba_l_100km: float | None = None,
        cena_paliva: float | None = None,
    ) -> dict[str, Any]:
        kraj = kod_krajiny(krajina)
        h = max(0.0, _cislo(hodiny_sluzby, 0.0))
        km_one = max(0.0, _cislo(km_tam, 0.0))
        try:
            from pravidla import km_efektivne as _km_efektivne
            km_total = float(_km_efektivne(km_one, spatocna))
        except Exception:
            km_total = km_one * (2.0 if spatocna else 1.0)
        sadzba = HODINOVE_SADZBY[kraj].get(kategoria_sluzby(sluzba), 55.0)
        cena_sluzby = round(h * sadzba, 2)
        cestovne = round(km_total * (0.313 if kraj == "SR" else 5.90), 2)
        spot = float(spotreba_l_100km if spotreba_l_100km is not None else PREDVOLENA_SPOTREBA)
        c_phm = float(cena_paliva if cena_paliva is not None else LEGISLATIVA[kraj]["phm_benzin"])
        naklad_phm = round((km_total / 100.0) * spot * c_phm, 2)
        return {
            "krajina": kraj,
            "mena": LEGISLATIVA[kraj]["mena"],
            "sadzba": sadzba,
            "km_celkom": km_total,
            "cena_sluzby": cena_sluzby,
            "cestovne": cestovne,
            "naklad_phm": naklad_phm,
            "celkom": round(cena_sluzby + cestovne + naklad_phm, 2),
        }

try:
    from moduly import gcal_sync_modul as _gcal_sync_modul  # type: ignore
except Exception:
    try:
        import gcal_sync_modul as _gcal_sync_modul  # type: ignore
    except Exception:
        _gcal_sync_modul = None  # type: ignore

try:
    from moduly import dopyty_modul as _dopyty_modul  # type: ignore
except Exception:
    try:
        import dopyty_modul as _dopyty_modul  # type: ignore
    except Exception:
        _dopyty_modul = None  # type: ignore

ZAKLADNA_REZERVA_H: float = 0.25
KM_DB: dict[str, float] = {k: float(v) for k, v in KM_TAM.items()}

PARTNERI_SR: list[str] = [
    "DSS Partizánske",
    "Spojená škola Partizánske",
    "CDR Partizánske",
    "KC Jelka",
    "CDR Piešťany",
    "DSS Javorinská",
    "Pezinok",
    "Trnava",
    "Nitra",
]

PARTNERI_CZ: list[str] = [
    "Praha - Klient ČR",
    "Brno - Klient ČR",
    "Ostrava - Klient ČR",
    "Brno - Domov sociálnych služieb",
    "Bystřice nad Pernštejnem",
    "Zlobice",
    "Orlová",
]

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

_VALIDATOR_CACHE: Any = None


def _get_validator() -> Any:
    global _VALIDATOR_CACHE
    if _VALIDATOR_CACHE is None and EtienAsistentValidator is not None:
        try:
            _VALIDATOR_CACHE = EtienAsistentValidator()
        except Exception:
            _VALIDATOR_CACHE = False
    return _VALIDATOR_CACHE if _VALIDATOR_CACHE else None


def _to_time(cas_obj: Any, default: dt.time = dt.time(9, 0)) -> dt.time:
    if isinstance(cas_obj, dt.time):
        return cas_obj
    if isinstance(cas_obj, dt.datetime):
        return cas_obj.time()
    txt = str(cas_obj or "").strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return dt.datetime.strptime(txt[: len(fmt)], fmt).time()
        except ValueError:
            continue
    return default


def _ensure_column(cur: Any, table: str, column: str, col_def: str) -> None:
    cur.execute(f"PRAGMA table_info({table})")
    existing = {r[1] for r in cur.fetchall()}
    if column not in existing:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def _zapis_notifikaciu_vyjazdu(titulok: str, sprava: str, uroven: str = "INFO") -> None:
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dopyt_id INTEGER,
                    titulok TEXT,
                    sprava TEXT,
                    uroven TEXT DEFAULT 'INFO',
                    precitane INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cur.execute(
                """
                INSERT INTO notifikacie (dopyt_id, titulok, sprava, uroven, precitane, created_at)
                VALUES (NULL, ?, ?, ?, 0, ?)
                """,
                (
                    str(titulok or "Dispečer výjazdov").strip(),
                    str(sprava or "").strip(),
                    str(uroven or "INFO").upper(),
                    dt.datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
    except Exception:
        pass


def _init_vyjazdy_tabulku() -> None:
    try:
        init_all_tables()
    except Exception:
        pass
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS vyjazdy (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    datum_vytvorenia TEXT,
                    datum_vyjazdu TEXT,
                    cas_vyjazdu TEXT DEFAULT '09:00',
                    cas_koniec TEXT DEFAULT '15:00',
                    cesta_od TEXT DEFAULT '',
                    cesta_do TEXT DEFAULT '',
                    partner TEXT,
                    lokalita TEXT,
                    krajina TEXT DEFAULT 'SR',
                    mena TEXT DEFAULT 'EUR',
                    typ_sluzby TEXT DEFAULT 'Supervízia',
                    hodiny_sluzby REAL DEFAULT 6.0,
                    km_tam REAL DEFAULT 0.0,
                    km_spolu REAL DEFAULT 0.0,
                    spatocna_cesta INTEGER DEFAULT 1,
                    cas_cesta_hod REAL DEFAULT 0.0,
                    spotreba_l_100km REAL DEFAULT 7.5,
                    cena_paliva REAL DEFAULT 1.65,
                    naklady_phm REAL DEFAULT 0.0,
                    ubytovanie_suma REAL DEFAULT 0.0,
                    cestovne_suma REAL DEFAULT 0.0,
                    stravne_suma REAL DEFAULT 0.0,
                    odmena_sluzby REAL DEFAULT 0.0,
                    celkova_suma REAL DEFAULT 0.0,
                    zona TEXT DEFAULT 'ŽLTÁ',
                    stav TEXT DEFAULT 'NAPLÁNOVANÉ',
                    poznamka TEXT DEFAULT ''
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS kniha_jazd (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dopyt_id INTEGER,
                    vyjazd_id INTEGER,
                    datum_jazdy TEXT,
                    vychodisko TEXT DEFAULT 'Bratislava a okolie',
                    ciel TEXT,
                    ucel_jazdy TEXT,
                    rezim_trasy TEXT DEFAULT 'tam_a_spat',
                    km_spolu REAL DEFAULT 0.0,
                    cesta_od TEXT DEFAULT '',
                    cesta_do TEXT DEFAULT '',
                    sluzba_od TEXT DEFAULT '',
                    sluzba_do TEXT DEFAULT '',
                    spotreba_l_100km REAL DEFAULT 7.5,
                    cena_paliva REAL DEFAULT 1.65,
                    naklady_palivo REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    stav TEXT DEFAULT 'PLÁNOVANÉ',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            for col_name, col_def in (
                ("cas_vyjazdu", "TEXT DEFAULT '09:00'"),
                ("cas_koniec", "TEXT DEFAULT '15:00'"),
                ("cesta_od", "TEXT DEFAULT ''"),
                ("cesta_do", "TEXT DEFAULT ''"),
                ("spotreba_l_100km", "REAL DEFAULT 7.5"),
                ("cena_paliva", "REAL DEFAULT 1.65"),
                ("naklady_phm", "REAL DEFAULT 0.0"),
                ("ubytovanie_suma", "REAL DEFAULT 0.0"),
                ("zona", "TEXT DEFAULT 'ŽLTÁ'"),
                ("stav", "TEXT DEFAULT 'NAPLÁNOVANÉ'"),
                ("poznamka", "TEXT DEFAULT ''"),
                ("cestovne_suma", "REAL DEFAULT 0.0"),
                ("stravne_suma", "REAL DEFAULT 0.0"),
                ("odmena_sluzby", "REAL DEFAULT 0.0"),
            ):
                _ensure_column(cur, "vyjazdy", col_name, col_def)
            _ensure_column(cur, "kniha_jazd", "vyjazd_id", "INTEGER")
            conn.commit()
    except Exception:
        pass


def _vypocitaj_stravne_2026(
    kraj: str,
    celkovy_cas_h: float,
    zahrnut_stravne: bool = True,
    zabezpecene_ranajky: bool = False,
    zabezpeceny_obed: bool = False,
    zabezpecena_vecera: bool = False,
) -> float:
    """Vypočíta stravné podľa časového pásma (5–12 h, >12–18 h, >18 h) a prípadného krátenia za poskytnutú stravu."""
    if not zahrnut_stravne or celkovy_cas_h < 5.0:
        return 0.0
    leg = LEGISLATIVA.get(kraj, LEGISLATIVA["SR"])
    if celkovy_cas_h > 18.0:
        zaklad = float(leg.get("stravne_nad_18h") or (21.70 if kraj == "SR" else 365.0))
    elif celkovy_cas_h > 12.0:
        zaklad = float(leg.get("stravne_12_18h") or (14.60 if kraj == "SR" else 235.0))
    else:
        zaklad = float(leg.get("stravne_5_12h") or (9.80 if kraj == "SR" else 155.0))

    koef_kratenia = 0.0
    if zabezpecene_ranajky:
        koef_kratenia += 0.25
    if zabezpeceny_obed:
        koef_kratenia += 0.40
    if zabezpecena_vecera:
        koef_kratenia += 0.35

    vysledok = zaklad * max(0.0, 1.0 - koef_kratenia)
    return round(vysledok, 2)


class DispecerEngine:
    """
    Komplexný dispečer výjazdov a trás:
    - čerpá priamo z pravidla.py (sadzby, ceny palív ŠÚ SR / ČSÚ, časové okná, zóny semafora),
    - overuje pravidlá, časové prekryvy a výnimky cez EtienAsistentValidator,
    - počíta cestovné náhrady, palivo (PHM), pásma stravného (2026), ubytovanie a reťazové trasy,
    - udržiava nadväznosť na kniha_jazd, dopyty, fakturáciu a Google Kalendár bez duplicít.
    """

    def __init__(self) -> None:
        self.validator = _get_validator()

    def najdi_km_tam(self, lokalita_alebo_partner: str | None) -> float:
        kontext = rozpoznej_kontext_lokality(lokalita_alebo_partner)
        try:
            from pravidla import km_tam_jednosmerne
        except Exception:
            km_tam_jednosmerne = None  # type: ignore[assignment]
        if callable(km_tam_jednosmerne):
            km_one = float(km_tam_jednosmerne(lokalita_alebo_partner) or 0.0)
            if km_one > 0:
                return km_one
        km_val = _cislo(kontext.get("km_tam"), 0.0)
        if km_val > 0:
            return round(km_val / 2.0, 1)
        low = bez_diakritiky(lokalita_alebo_partner)
        for key, val in KM_DB.items():
            if bez_diakritiky(key) in low:
                return round(float(val) / 2.0, 1)
        return 0.0

    def vzdialenost_medzi_miestami(self, bod_a: str, bod_b: str) -> float:
        na = bez_diakritiky(bod_a).strip()
        nb = bez_diakritiky(bod_b).strip()
        if not na or not nb or na == nb:
            return 0.0
        if (na, nb) in MEDZI_UZLY_KM:
            return float(MEDZI_UZLY_KM[(na, nb)])
        if (nb, na) in MEDZI_UZLY_KM:
            return float(MEDZI_UZLY_KM[(nb, na)])
        km_a = self.najdi_km_tam(bod_a)
        km_b = self.najdi_km_tam(bod_b)
        if km_a > 0 and km_b > 0:
            return round(abs(km_b - km_a) + 25.0, 1)
        return max(km_a, km_b)

    def _optimalizuj_poradie_zastavok(self, zastavky: list[str]) -> list[str]:
        """Usporiada zastávky metódou najbližšieho suseda od Bratislavy pre kratší nájazd km."""
        if len(zastavky) <= 2:
            return list(zastavky)
        ostavajuce = list(dict.fromkeys(zastavky))
        usporiadane: list[str] = []
        aktualny = "bratislava"
        while ostavajuce:
            najblizsia = min(ostavajuce, key=lambda z: self.vzdialenost_medzi_miestami(aktualny, z))
            usporiadane.append(najblizsia)
            ostavajuce.remove(najblizsia)
            aktualny = najblizsia
        return usporiadane

    def planuj_retazovu_trasu(self, zastavky: list[str], navrat_do_vychodiska: bool = True) -> dict[str, Any]:
        ciste = [str(z).strip() for z in zastavky if str(z or "").strip()]
        if not ciste:
            return {"zastavky": [], "optimalne_poradie": [], "km_celkom": 0.0, "km_optimalne": 0.0, "uspora_km": 0.0, "cas_cesta_hod": 0.0, "navrh": {}}

        def _spocitaj_km(trasa: list[str]) -> float:
            km_sum = 0.0
            akt = "bratislava"
            for z in trasa:
                km_sum += self.vzdialenost_medzi_miestami(akt, z)
                akt = z
            if navrat_do_vychodiska:
                km_sum += self.vzdialenost_medzi_miestami(akt, "bratislava")
            return round(km_sum, 1)

        km_celkom = _spocitaj_km(ciste)
        optimalne = self._optimalizuj_poradie_zastavok(ciste)
        km_optimalne = _spocitaj_km(optimalne)
        uspora_km = round(max(0.0, km_celkom - km_optimalne), 1)
        cas_cesta_hod = round(km_optimalne / max(1.0, float(PRIEMERNA_RYCHLOST_KMH)), 2)
        navrh = navrhni_zretazenie_trasy(optimalne)
        return {
            "zastavky": ciste,
            "optimalne_poradie": optimalne,
            "km_celkom": km_celkom,
            "km_optimalne": km_optimalne,
            "uspora_km": uspora_km,
            "cas_cesta_hod": cas_cesta_hod,
            "navrat_do_vychodiska": navrat_do_vychodiska,
            "navrh": navrh,
        }

    def vypocitaj_trasy_a_nahrady(
        self,
        partner: str,
        lokalita: str,
        datum_vyjazdu: dt.date | str,
        typ_sluzby: str,
        hodiny_sluzby: float,
        km_tam_override: float | None = None,
        spatocna_cesta: bool = True,
        zahrnut_stravne: bool = True,
        zabezpecene_ranajky: bool = False,
        zabezpeceny_obed: bool = False,
        zabezpecena_vecera: bool = False,
        spotreba_l_100km: float | None = None,
        cena_paliva: float | None = None,
        ubytovanie_suma: float = 0.0,
        cas_vyjazdu: dt.time | str = dt.time(9, 0),
        krajina_override: str | None = None,
        komplet_odsuhlasene: bool = False,
        komplet_odsúhlasene: bool | None = None,
        vynimka_potvrdena: bool = False,
    ) -> dict[str, Any]:
        if komplet_odsúhlasene is not None:
            komplet_odsuhlasene = bool(komplet_odsúhlasene)

        d_obj = ako_datum(datum_vyjazdu) or dt.date.today()
        d_str = d_obj.strftime("%Y-%m-%d")
        cas_t = _to_time(cas_vyjazdu, dt.time(9, 0))

        text_kontext = f"{partner or ''} {lokalita or ''}".strip()
        kontext = rozpoznej_kontext_lokality(text_kontext)
        kraj = kod_krajiny(krajina_override or kontext.get("krajina") or text_kontext)
        leg = LEGISLATIVA.get(kraj, LEGISLATIVA["SR"])
        mena = str(leg["mena"])

        km_tam = (
            max(0.0, _cislo(km_tam_override, 0.0))
            if km_tam_override is not None and _cislo(km_tam_override, -1.0) >= 0.0
            else self.najdi_km_tam(text_kontext)
        )
        try:
            from pravidla import km_efektivne
        except Exception:
            km_efektivne = None  # type: ignore[assignment]
        if callable(km_efektivne):
            km_spolu = float(km_efektivne(km_tam, spatocna_cesta))
        else:
            km_spolu = round(km_tam * (2.0 if spatocna_cesta else 1.0), 1)

        spot_val = round(max(0.0, _cislo(spotreba_l_100km, float(PREDVOLENA_SPOTREBA))), 2)
        predv_phm = float(leg.get("phm_nafta" if PREDVOLENE_PALIVO == "nafta" else "phm_benzin", 1.65))
        cena_phm_val = round(max(0.0, _cislo(cena_paliva, predv_phm)), 2)

        hod_v = max(0.0, _cislo(hodiny_sluzby, 0.0))
        okno = casove_okno_sluzby_a_cesty(
            datum_obj=d_obj,
            zaciatok_sluzby=cas_t,
            hodiny_sluzby=hod_v,
            km_efektivne=km_spolu,
        )
        cas_cesta_hod = round(float(okno.get("hodiny_cesty") or (km_spolu / max(1.0, float(PRIEMERNA_RYCHLOST_KMH)))), 2)

        nakl = vypocitaj_naklady(
            kraj,
            typ_sluzby,
            hod_v,
            km_tam,
            spatocna=spatocna_cesta,
            spotreba_l_100km=spot_val,
            cena_paliva=cena_phm_val,
        )
        odmena_sluzby = round(_cislo(nakl.get("cena_sluzby"), 0.0), 2)
        cestovne_suma = round(_cislo(nakl.get("cestovne"), km_spolu * float(leg.get("zakladna_nahrada_km", 0.313))), 2)
        naklady_phm = round(_cislo(nakl.get("naklad_phm"), (km_spolu / 100.0) * spot_val * cena_phm_val), 2)

        celkovy_cas_cesty_a_sluzby = round(hod_v + cas_cesta_hod, 2)
        stravne_suma = _vypocitaj_stravne_2026(
            kraj=kraj,
            celkovy_cas_h=celkovy_cas_cesty_a_sluzby,
            zahrnut_stravne=zahrnut_stravne,
            zabezpecene_ranajky=zabezpecene_ranajky,
            zabezpeceny_obed=zabezpeceny_obed,
            zabezpecena_vecera=zabezpecena_vecera,
        )

        ubyt_suma = round(max(0.0, _cislo(ubytovanie_suma, 0.0)), 2)
        nahrady_spolu = round(cestovne_suma + naklady_phm + stravne_suma + ubyt_suma, 2)
        celkova_suma = round(odmena_sluzby + nahrady_spolu, 2)

        harm = vyhodnot_harmonogram(d_obj, hod_v, typ_sluzby, km_tam=km_tam)
        varovania: list[str] = [str(w) for w in (harm.get("varovania") or []) if str(w or "").strip()]
        vyzaduje_vynimku = bool(rozhodnutie_dna(d_obj)["vyzaduje_vynimku"])

        if celkovy_cas_cesty_a_sluzby > MAX_DENNY_LIMIT_HODIN:
            varovania.append(
                f"Celkový čas dňa ({celkovy_cas_cesty_a_sluzby:g} h vrátane cesty) presahuje limit {MAX_DENNY_LIMIT_HODIN:g} h."
            )

        chybajuce: list[str] = []
        if not str(partner or "").strip() and not str(lokalita or "").strip():
            chybajuce.append("partner / lokalita")
        if hod_v <= 0:
            chybajuce.append("rozsah hodín")
        if km_tam <= 0 and not str(lokalita or "").strip():
            chybajuce.append("vzdialenosť / lokalita")

        cesta_od_str = okno["cesta_od"].strftime("%H:%M") if km_spolu > 0 else ""
        cesta_do_str = okno["cesta_do"].strftime("%H:%M") if km_spolu > 0 else ""
        sluzba_od_str = okno["sluzba_od"].strftime("%H:%M")
        sluzba_do_str = okno["sluzba_do"].strftime("%H:%M")

        audit_res: dict[str, Any] = {}
        if self.validator is not None:
            try:
                kluc_vynimky = f"{d_str}|{(partner or lokalita).strip()}|{typ_sluzby}|{kraj}"
                if vynimka_potvrdena and hasattr(self.validator, "zaznamenaj_rozhodnutie_super_bossa"):
                    self.validator.zaznamenaj_rozhodnutie_super_bossa(kluc_vynimky, schvalene=True)
                if hasattr(self.validator, "audit_request"):
                    res = self.validator.audit_request(
                        surovy_text=f"{partner} {lokalita} {typ_sluzby} {d_str}",
                        hodiny=hod_v,
                        datum_obj=d_obj,
                        service_type=typ_sluzby,
                        krajina=kraj,
                        hodiny_cesta=cas_cesta_hod,
                        km=km_tam,
                        ubytovanie_eur=ubyt_suma,
                        odmena_eur=celkova_suma,
                        ulozit_log=False,
                        vynimka_potvrdena=vynimka_potvrdena,
                        komplet_spracovane=bool(komplet_odsuhlasene and not chybajuce),
                        partner_nazov=str(partner or lokalita or "").strip(),
                        ma_datum=True,
                        cas_zaciatku=cas_t,
                        sluzba_od=sluzba_od_str,
                        sluzba_do=sluzba_do_str,
                        cesta_od=cesta_od_str or None,
                        cesta_do=cesta_do_str or None,
                        tam_a_spat=spatocna_cesta,
                        spotreba_l_100km=spot_val,
                        cena_paliva=cena_phm_val,
                    )
                    if isinstance(res, dict):
                        audit_res = res
                        for note in res.get("warnings") or []:
                            if str(note or "").strip() and str(note).strip() not in varovania:
                                varovania.append(str(note).strip())
                        for sp in res.get("spojenia") or []:
                            if str(sp or "").strip() and str(sp).strip() not in varovania:
                                varovania.append(str(sp).strip())
            except Exception:
                pass

        kriza = je_krizovy_text(f"{partner} {lokalita} {typ_sluzby}")
        semafor = vyhodnot_zonu_semafora(
            chybajuce_udaje=chybajuce,
            je_kriza=kriza and not vynimka_potvrdena,
            vyzaduje_vynimku=vyzaduje_vynimku,
            vynimka_potvrdena=vynimka_potvrdena,
            komplet_spracovane=bool(
                komplet_odsuhlasene
                and not chybajuce
                and not (kriza and not vynimka_potvrdena)
                and not (vyzaduje_vynimku and not vynimka_potvrdena)
            ),
        )

        blok = self.zostav_kalendarovy_blok(
            title=f"{typ_sluzby} – {lokalita or partner or 'Výjazd'}",
            date_str=d_str,
            time_str=sluzba_od_str,
            duration_hours=hod_v,
            location=str(lokalita or partner or ""),
            organization=str(partner or ""),
            travel_hours=round(cas_cesta_hod / 2.0, 2) if spatocna_cesta else cas_cesta_hod,
            return_hours=round(cas_cesta_hod / 2.0, 2) if spatocna_cesta else 0.0,
            details=(
                f"Km spolu: {km_spolu:g} km | Odmena: {peniaze(odmena_sluzby, mena)} | "
                f"Náhrady + PHM: {peniaze(nahrady_spolu, mena)} | Spolu: {peniaze(celkova_suma, mena)}"
            ),
        )

        return {
            "datum_vyjazdu": d_str,
            "cas_vyjazdu": sluzba_od_str,
            "cas_koniec": sluzba_do_str,
            "cesta_od": cesta_od_str,
            "cesta_do": cesta_do_str,
            "partner": str(partner or "").strip(),
            "lokalita": str(lokalita or partner or "").strip(),
            "typ_sluzby": str(typ_sluzby or "Supervízia").strip(),
            "krajina": kraj,
            "mena": mena,
            "symbol": str(leg.get("symbol") or ("€" if kraj == "SR" else "Kč")),
            "entita": str(leg.get("entita") or ""),
            "hodiny_sluzby": hod_v,
            "km_tam": km_tam,
            "km_spolu": km_spolu,
            "spatocna_cesta": bool(spatocna_cesta),
            "cas_cesta_hod": cas_cesta_hod,
            "spotreba_l_100km": spot_val,
            "cena_paliva": cena_phm_val,
            "naklady_phm": naklady_phm,
            "odmena_sluzby": odmena_sluzby,
            "cestovne_suma": cestovne_suma,
            "stravne_suma": stravne_suma,
            "ubytovanie_suma": ubyt_suma,
            "nahrady_spolu": nahrady_spolu,
            "celkova_suma": celkova_suma,
            "zona": semafor["zona"],
            "odznak": semafor["odznak"],
            "semafor": semafor,
            "varovania": varovania,
            "audit": audit_res,
            "kalendar_blok": blok,
        }

    @staticmethod
    def zostav_kalendarovy_blok(
        title: str,
        date_str: str,
        time_str: str,
        duration_hours: float,
        location: str,
        details: str = "",
        organization: str = "",
        travel_hours: float = 0.0,
        return_hours: float = 0.0,
    ) -> dict[str, Any]:
        den = ako_datum(date_str) or dt.date.today()
        cas_t = _to_time(time_str, dt.time(9, 0))
        start_dt = dt.datetime.combine(den, cas_t)
        dur_h = max(0.5, _cislo(duration_hours, 1.0))
        end_dt = start_dt + dt.timedelta(hours=dur_h)

        cesta_odchod_h = max(0.0, _cislo(travel_hours, 0.0))
        cesta_navrat_h = max(0.0, _cislo(return_hours, cesta_odchod_h))

        odchod_dt = start_dt - dt.timedelta(hours=cesta_odchod_h + ZAKLADNA_REZERVA_H)
        blok_koniec_dt = end_dt + dt.timedelta(hours=cesta_navrat_h + ZAKLADNA_REZERVA_H)

        org_clean = str(organization or location or "").strip()
        miesto_clean = str(location or org_clean).strip()
        sluzba_clean = str(title or "Výjazd").strip()

        popis = (
            f"Služba: {sluzba_clean}\n"
            f"Organizácia: {org_clean or '-'}\n"
            f"Miesto výkonu: {miesto_clean or '-'}\n"
            f"Čas služby: {start_dt.strftime('%H:%M')} – {end_dt.strftime('%H:%M')}\n"
            f"Navrhovaný čas odchodu: {odchod_dt.strftime('%H:%M')}\n"
            f"Reálny blok s cestou a návratom: {odchod_dt.strftime('%H:%M')} – {blok_koniec_dt.strftime('%H:%M')}"
        )
        if str(details or "").strip():
            popis += f"\n\nPoznámka / podklady:\n{str(details).strip()}"

        return {
            "datum": den.strftime("%Y-%m-%d"),
            "zaciatok_sluzby": start_dt.strftime("%H:%M"),
            "koniec_sluzby": end_dt.strftime("%H:%M"),
            "navrhovany_odchod": odchod_dt.strftime("%H:%M"),
            "blok_zaciatok": odchod_dt.strftime("%H:%M"),
            "blok_koniec": blok_koniec_dt.strftime("%H:%M"),
            "start_dt": start_dt,
            "end_dt": end_dt,
            "odchod_dt": odchod_dt,
            "blok_koniec_dt": blok_koniec_dt,
            "sluzba": sluzba_clean,
            "organizacia": org_clean,
            "miesto_vykonu": miesto_clean,
            "popis": popis,
        }

    @classmethod
    def vygeneruj_gcal_url(
        cls,
        title: str,
        date_str: str,
        time_str: str,
        duration_hours: float,
        location: str,
        details: str = "",
        organization: str = "",
        travel_hours: float = 0.0,
        return_hours: float = 0.0,
        blokovat_cely_blok: bool = False,
    ) -> str:
        blok = cls.zostav_kalendarovy_blok(
            title=title,
            date_str=date_str,
            time_str=time_str,
            duration_hours=duration_hours,
            location=location,
            details=details,
            organization=organization,
            travel_hours=travel_hours,
            return_hours=return_hours,
        )
        ev_start = blok["odchod_dt"] if blokovat_cely_blok else blok["start_dt"]
        ev_end = blok["blok_koniec_dt"] if blokovat_cely_blok else blok["end_dt"]
        fmt = "%Y%m%dT%H%M%S"
        params = {
            "action": "TEMPLATE",
            "text": blok["sluzba"],
            "dates": f"{ev_start.strftime(fmt)}/{ev_end.strftime(fmt)}",
            "details": blok["popis"],
            "location": blok["miesto_vykonu"],
        }
        return "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode(params)

    @staticmethod
    def zapis_do_google_kalendara_pri_ulozeni(
        vyjazd_id: int | None,
        blok: dict[str, Any],
        krajina_kod: str = "SR",
    ) -> dict[str, Any]:
        dedup_key = hashlib.sha256(
            f"{vyjazd_id}|{blok.get('datum')}|{blok.get('zaciatok_sluzby')}|{blok.get('miesto_vykonu')}|{blok.get('sluzba')}".encode(
                "utf-8"
            )
        ).hexdigest()[:24]

        event_id: str | None = None
        stav_zapisu = "PRIPRAVENÉ_PRE_GCAL"
        sprava = "Pripravený kalendárový blok (vrátane navrhovaného odchodu a cesty)."

        try:
            from moduly.gcal_sync_modul import GCAL_OSTRY_ZAPIS_POVOLENY
        except Exception:
            GCAL_OSTRY_ZAPIS_POVOLENY = False
        if GCAL_OSTRY_ZAPIS_POVOLENY is not True:
            return {
                "ok": False,
                "blocked": True,
                "status": "DRY_RUN",
                "event_id": "",
                "message": "Zápis do Google Kalendára je vypnutý (DRY-RUN / bez jednorazového povolenia).",
            }

        if _gcal_sync_modul is not None:
            for fn_name in ("uloz_udalost_z_vyjazdu", "vytvor_udalost_z_dopytu", "sync_outgoing_event"):
                fn = getattr(_gcal_sync_modul, fn_name, None)
                if callable(fn):
                    try:
                        res = fn(
                            vyjazd_id=vyjazd_id,
                            datum=blok.get("datum"),
                            zaciatok=blok.get("zaciatok_sluzby"),
                            koniec=blok.get("koniec_sluzby"),
                            navrhovany_odchod=blok.get("navrhovany_odchod"),
                            blok_zaciatok=blok.get("blok_zaciatok"),
                            blok_koniec=blok.get("blok_koniec"),
                            sluzba=blok.get("sluzba"),
                            organizacia=blok.get("organizacia"),
                            miesto=blok.get("miesto_vykonu"),
                            popis=blok.get("popis"),
                            krajina=krajina_kod,
                            dedup_key=dedup_key,
                        )
                        if isinstance(res, dict):
                            event_id = res.get("event_id") or res.get("id")
                            stav_zapisu = str(res.get("status") or "ZAPISANÉ_DO_GCAL")
                            sprava = str(res.get("message") or "Udalosť bola zapísaná do Google Kalendára.")
                        elif res:
                            event_id = str(res)
                            stav_zapisu = "ZAPISANÉ_DO_GCAL"
                            sprava = "Udalosť bola zapísaná do Google Kalendára."
                        break
                    except Exception as exc:
                        stav_zapisu = "ČAKÁ_NA_GCAL_SYNC"
                        sprava = f"Záznam uložený lokálne, sync do Google Kalendára čaká: {exc}"
                        _zapis_notifikaciu_vyjazdu(
                            titulok=f"GCAL sync čaká ({blok.get('miesto_vykonu') or 'Výjazd'})",
                            sprava=sprava,
                            uroven="VAROVANIE",
                        )

        if not event_id:
            event_id = f"gcal-{dedup_key}"

        try:
            with get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS gcal_vazby (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        vyjazd_id INTEGER,
                        dedup_key TEXT UNIQUE,
                        gcal_event_id TEXT,
                        datum_akcie TEXT,
                        navrhovany_odchod TEXT,
                        blok_od TEXT,
                        blok_do TEXT,
                        stav TEXT,
                        vytvorene TEXT
                    )
                    """
                )
                for col_n, col_d in (
                    ("vyjazd_id", "INTEGER"),
                    ("datum_akcie", "TEXT"),
                    ("navrhovany_odchod", "TEXT"),
                    ("blok_od", "TEXT"),
                    ("blok_do", "TEXT"),
                    ("stav", "TEXT"),
                    ("vytvorene", "TEXT"),
                ):
                    _ensure_column(cur, "gcal_vazby", col_n, col_d)
                cur.execute(
                    """
                    INSERT OR REPLACE INTO gcal_vazby (
                        vyjazd_id, dedup_key, gcal_event_id, datum_akcie,
                        navrhovany_odchod, blok_od, blok_do, stav, vytvorene
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        vyjazd_id,
                        dedup_key,
                        event_id,
                        blok.get("datum"),
                        blok.get("navrhovany_odchod"),
                        blok.get("blok_zaciatok"),
                        blok.get("blok_koniec"),
                        stav_zapisu,
                        dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                    ),
                )
                conn.commit()
        except Exception:
            pass

        return {
            "event_id": event_id,
            "dedup_key": dedup_key,
            "status": stav_zapisu,
            "message": sprava,
        }


def _synchronizuj_vyjazd_do_knihy_jazd(vyjazd_id: int, vypocet: dict[str, Any], stav: str) -> None:
    """Vytvorí alebo aktualizuje nadväzný záznam v kniha_jazd bez duplikácie."""
    km_spolu = _cislo(vypocet.get("km_spolu"), 0.0)
    if km_spolu <= 0.0 or vyjazd_id <= 0:
        return
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM kniha_jazd WHERE vyjazd_id = ? LIMIT 1", (int(vyjazd_id),))
            exist = cur.fetchone()
            teraz = dt.datetime.now().isoformat(timespec="seconds")
            rezim = "tam_a_spat" if vypocet.get("spatocna_cesta") else "jednosmer"
            stav_kj = "POTVRDENÉ" if str(vypocet.get("zona") or "") == ZONA_ZELENA else str(stav or "PLÁNOVANÉ")
            ciel = str(vypocet.get("lokalita") or vypocet.get("partner") or "").strip()
            ucel = str(vypocet.get("typ_sluzby") or "Výjazd v teréne").strip()
            datum_j = str(vypocet.get("datum_vyjazdu") or dt.date.today().isoformat())

            if exist:
                cur.execute(
                    """
                    UPDATE kniha_jazd
                    SET datum_jazdy = ?, ciel = ?, ucel_jazdy = ?, rezim_trasy = ?,
                        km_spolu = ?, cesta_od = ?, cesta_do = ?, sluzba_od = ?, sluzba_do = ?,
                        spotreba_l_100km = ?, cena_paliva = ?, naklady_palivo = ?,
                        mena = ?, krajina = ?, stav = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        datum_j,
                        ciel,
                        ucel,
                        rezim,
                        km_spolu,
                        str(vypocet.get("cesta_od") or ""),
                        str(vypocet.get("cesta_do") or ""),
                        str(vypocet.get("cas_vyjazdu") or ""),
                        str(vypocet.get("cas_koniec") or ""),
                        _cislo(vypocet.get("spotreba_l_100km"), float(PREDVOLENA_SPOTREBA)),
                        _cislo(vypocet.get("cena_paliva"), 1.65),
                        _cislo(vypocet.get("naklady_phm"), 0.0),
                        str(vypocet.get("mena") or "EUR"),
                        str(vypocet.get("krajina") or "SR"),
                        stav_kj,
                        teraz,
                        int(exist[0]),
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO kniha_jazd (
                        dopyt_id, vyjazd_id, datum_jazdy, vychodisko, ciel, ucel_jazdy, rezim_trasy,
                        km_spolu, cesta_od, cesta_do, sluzba_od, sluzba_do,
                        spotreba_l_100km, cena_paliva, naklady_palivo, mena, krajina, stav, updated_at
                    )
                    VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(vyjazd_id),
                        datum_j,
                        VYCHODISKO,
                        ciel,
                        ucel,
                        rezim,
                        km_spolu,
                        str(vypocet.get("cesta_od") or ""),
                        str(vypocet.get("cesta_do") or ""),
                        str(vypocet.get("cas_vyjazdu") or ""),
                        str(vypocet.get("cas_koniec") or ""),
                        _cislo(vypocet.get("spotreba_l_100km"), float(PREDVOLENA_SPOTREBA)),
                        _cislo(vypocet.get("cena_paliva"), 1.65),
                        _cislo(vypocet.get("naklady_phm"), 0.0),
                        str(vypocet.get("mena") or "EUR"),
                        str(vypocet.get("krajina") or "SR"),
                        stav_kj,
                        teraz,
                    ),
                )
            conn.commit()
    except Exception:
        pass


def _zapis_do_dopytov_a_faktur(vypocet: dict[str, Any], stav: str, poznamka: str, vyjazd_id: int = 0) -> None:
    teraz = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    partner_val = str(vypocet.get("partner") or vypocet.get("lokalita") or "").strip()
    lokalita_val = str(vypocet.get("lokalita") or partner_val).strip()
    sluzba_val = str(vypocet.get("typ_sluzby") or "Supervízia").strip()
    datum_val = str(vypocet.get("datum_vyjazdu") or dt.date.today().isoformat()).strip()
    kraj_val = str(vypocet.get("krajina") or "SR").strip()
    mena_val = str(vypocet.get("mena") or "EUR").strip()
    hod_val = _cislo(vypocet.get("hodiny_sluzby"), 0.0)
    km_val = _cislo(vypocet.get("km_spolu"), 0.0)
    suma_val = _cislo(vypocet.get("celkova_suma"), 0.0)
    zona_val = str(vypocet.get("zona") or ZONA_ZLTA).strip()
    text_val = poznamka or f"Výjazd {partner_val} ({datum_val})"
    thread_key = f"vyjazd_{vyjazd_id}" if vyjazd_id > 0 else f"vyjazd_{datum_val}_{bez_diakritiky(partner_val)}"

    dopyt_id: int | None = None
    if _dopyty_modul is not None and callable(getattr(_dopyty_modul, "uloz_alebo_zluc_dopyt", None)):
        try:
            dopyt_id, _ = _dopyty_modul.uloz_alebo_zluc_dopyt(
                {
                    "partner": partner_val,
                    "miesto": lokalita_val,
                    "sluzby": sluzba_val,
                    "datum_akcie": datum_val,
                    "sluzba_od": str(vypocet.get("cas_vyjazdu") or "09:00"),
                    "sluzba_do": str(vypocet.get("cas_koniec") or "15:00"),
                    "cesta_od": str(vypocet.get("cesta_od") or ""),
                    "cesta_do": str(vypocet.get("cesta_do") or ""),
                    "hodiny_cesta": _cislo(vypocet.get("cas_cesta_hod"), 0.0),
                    "hodiny": hod_val,
                    "km": _cislo(vypocet.get("km_tam"), 0.0),
                    "tam_a_spat": bool(vypocet.get("spatocna_cesta", True)),
                    "spotreba_l_100km": _cislo(vypocet.get("spotreba_l_100km"), float(PREDVOLENA_SPOTREBA)),
                    "cena_paliva": _cislo(vypocet.get("cena_paliva"), 1.65),
                    "celkova_suma": suma_val,
                    "mena": mena_val,
                    "krajina": kraj_val,
                    "kanal": "dispecer",
                    "zona": zona_val,
                    "stav": stav,
                    "zoznam": "Fa",
                    "text_spravy": text_val,
                    "thread_key": thread_key,
                }
            )
        except Exception:
            dopyt_id = None

    try:
        with get_connection() as conn:
            cur = conn.cursor()
            if dopyt_id is None:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS dopyty (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        partner TEXT,
                        miesto TEXT,
                        sluzby TEXT,
                        datum_akcie TEXT,
                        hodiny REAL DEFAULT 0.0,
                        km REAL DEFAULT 0.0,
                        celkova_suma REAL DEFAULT 0.0,
                        mena TEXT DEFAULT 'EUR',
                        krajina TEXT DEFAULT 'SR',
                        kanal TEXT DEFAULT 'dispecer',
                        zona TEXT DEFAULT 'ŽLTÁ',
                        stav TEXT DEFAULT 'ROZPRACOVANÉ',
                        zoznam TEXT DEFAULT 'Fa',
                        vynimka_potvrdena INTEGER DEFAULT 0,
                        text_spravy TEXT,
                        thread_key TEXT,
                        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                _ensure_column(cur, "dopyty", "thread_key", "TEXT")
                cur.execute("SELECT id FROM dopyty WHERE thread_key = ? LIMIT 1", (thread_key,))
                exist_dop = cur.fetchone()
                if exist_dop:
                    dopyt_id = int(exist_dop[0])
                    cur.execute(
                        """
                        UPDATE dopyty
                        SET partner = ?, miesto = ?, sluzby = ?, datum_akcie = ?, hodiny = ?,
                            km = ?, celkova_suma = ?, mena = ?, krajina = ?, zona = ?, stav = ?,
                            zoznam = 'Fa', text_spravy = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            partner_val,
                            lokalita_val,
                            sluzba_val,
                            datum_val,
                            hod_val,
                            km_val,
                            suma_val,
                            mena_val,
                            kraj_val,
                            zona_val,
                            stav,
                            text_val,
                            teraz,
                            dopyt_id,
                        ),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO dopyty (
                            partner, miesto, sluzby, datum_akcie, hodiny, km, celkova_suma,
                            mena, krajina, kanal, zona, stav, zoznam, text_spravy, thread_key, created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'dispecer', ?, ?, 'Fa', ?, ?, ?, ?)
                        """,
                        (
                            partner_val,
                            lokalita_val,
                            sluzba_val,
                            datum_val,
                            hod_val,
                            km_val,
                            suma_val,
                            mena_val,
                            kraj_val,
                            zona_val,
                            stav,
                            text_val,
                            thread_key,
                            teraz,
                            teraz,
                        ),
                    )
                    dopyt_id = int(cur.lastrowid or 0)

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS vnutorne_faktury (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dopyt_id INTEGER,
                    partner TEXT,
                    sluzby TEXT,
                    datum_akcie TEXT,
                    hodiny REAL DEFAULT 0.0,
                    km REAL DEFAULT 0.0,
                    suma REAL DEFAULT 0.0,
                    mena TEXT DEFAULT 'EUR',
                    krajina TEXT DEFAULT 'SR',
                    parovaci_kluc TEXT,
                    stav TEXT DEFAULT 'PRIPRAVENE',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            for col_n, col_d in (
                ("partner", "TEXT"),
                ("sluzby", "TEXT"),
                ("datum_akcie", "TEXT"),
                ("hodiny", "REAL DEFAULT 0.0"),
                ("km", "REAL DEFAULT 0.0"),
                ("suma", "REAL DEFAULT 0.0"),
                ("mena", "TEXT DEFAULT 'EUR'"),
                ("krajina", "TEXT DEFAULT 'SR'"),
                ("parovaci_kluc", "TEXT"),
                ("stav", "TEXT DEFAULT 'PRIPRAVENE'"),
            ):
                _ensure_column(cur, "vnutorne_faktury", col_n, col_d)

            popis = (
                f"{sluzba_val} ({hod_val:g} h) + "
                f"cestovné ({km_val:g} km) + PHM + stravné + ubytovanie"
            )
            par_kluc = (
                f"vyjazd_{vyjazd_id}"
                if vyjazd_id > 0
                else hashlib.sha256(f"vyjazd|{datum_val}|{partner_val}|{sluzba_val}".encode("utf-8")).hexdigest()[:24]
            )
            cur.execute("SELECT id FROM vnutorne_faktury WHERE parovaci_kluc = ?", (par_kluc,))
            exist = cur.fetchone()
            if exist:
                cur.execute(
                    """
                    UPDATE vnutorne_faktury
                    SET dopyt_id = ?, partner = ?, sluzby = ?, datum_akcie = ?, hodiny = ?, km = ?,
                        suma = ?, mena = ?, krajina = ?, stav = ?
                    WHERE id = ?
                    """,
                    (dopyt_id, partner_val, popis, datum_val, hod_val, km_val, suma_val, mena_val, kraj_val, stav, exist[0]),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO vnutorne_faktury (
                        dopyt_id, partner, sluzby, datum_akcie, hodiny, km,
                        suma, mena, krajina, parovaci_kluc, stav, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (dopyt_id, partner_val, popis, datum_val, hod_val, km_val, suma_val, mena_val, kraj_val, par_kluc, stav, teraz),
                )
            conn.commit()
    except Exception:
        pass


def uloz_vyjazd(
    vypocet: dict[str, Any],
    stav: str = "NAPLÁNOVANÉ",
    poznamka: str = "",
    preniest_do_dopytov_a_faktur: bool = False,
) -> int:
    _init_vyjazdy_tabulku()
    vyjazd_id = 0
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO vyjazdy (
                    datum_vytvorenia, datum_vyjazdu, cas_vyjazdu, cas_koniec, cesta_od, cesta_do,
                    partner, lokalita, krajina, mena, typ_sluzby, hodiny_sluzby, km_tam, km_spolu,
                    spatocna_cesta, cas_cesta_hod, spotreba_l_100km, cena_paliva, naklady_phm,
                    ubytovanie_suma, cestovne_suma, stravne_suma, odmena_sluzby, celkova_suma,
                    zona, stav, poznamka
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                    str(vypocet.get("datum_vyjazdu") or dt.date.today().isoformat()),
                    str(vypocet.get("cas_vyjazdu") or "09:00"),
                    str(vypocet.get("cas_koniec") or "15:00"),
                    str(vypocet.get("cesta_od") or ""),
                    str(vypocet.get("cesta_do") or ""),
                    str(vypocet.get("partner") or "").strip(),
                    str(vypocet.get("lokalita") or "").strip(),
                    str(vypocet.get("krajina") or "SR").strip(),
                    str(vypocet.get("mena") or "EUR").strip(),
                    str(vypocet.get("typ_sluzby") or "Supervízia").strip(),
                    _cislo(vypocet.get("hodiny_sluzby"), 0.0),
                    _cislo(vypocet.get("km_tam"), 0.0),
                    _cislo(vypocet.get("km_spolu"), 0.0),
                    1 if vypocet.get("spatocna_cesta", True) else 0,
                    _cislo(vypocet.get("cas_cesta_hod"), 0.0),
                    _cislo(vypocet.get("spotreba_l_100km"), float(PREDVOLENA_SPOTREBA)),
                    _cislo(vypocet.get("cena_paliva"), 1.65),
                    _cislo(vypocet.get("naklady_phm"), 0.0),
                    _cislo(vypocet.get("ubytovanie_suma"), 0.0),
                    _cislo(vypocet.get("cestovne_suma"), 0.0),
                    _cislo(vypocet.get("stravne_suma"), 0.0),
                    _cislo(vypocet.get("odmena_sluzby"), 0.0),
                    _cislo(vypocet.get("celkova_suma"), 0.0),
                    str(vypocet.get("zona") or ZONA_ZLTA).strip(),
                    str(stav or "NAPLÁNOVANÉ").strip(),
                    str(poznamka or "").strip(),
                ),
            )
            vyjazd_id = int(cur.lastrowid or 0)
            conn.commit()
    except Exception:
        vyjazd_id = 0

    if vyjazd_id > 0:
        _synchronizuj_vyjazd_do_knihy_jazd(vyjazd_id, vypocet, stav=stav)

    blok = vypocet.get("kalendar_blok")
    if isinstance(blok, dict):
        try:
            from moduly.outbox_modul import zarad_a_skus_gcal

            gcal_write_enabled = False
            dry_run = True
            schvalene_clovekom = False
            gcal_payload = {
                    "partner": str(blok.get("organizacia") or vypocet.get("partner") or ""),
                    "miesto": str(blok.get("miesto_vykonu") or vypocet.get("lokalita") or ""),
                    "sluzba": str(blok.get("sluzba") or vypocet.get("typ_sluzby") or "Výjazd"),
                    "datum": str(blok.get("datum") or vypocet.get("datum_vyjazdu") or ""),
                    "cas": str(blok.get("zaciatok_sluzby") or vypocet.get("cas_vyjazdu") or "09:00"),
                    "koniec": str(blok.get("koniec_sluzby") or vypocet.get("cas_koniec") or "15:00"),
                    "odchod": str(blok.get("navrhovany_odchod") or vypocet.get("cesta_od") or ""),
                    "krajina": str(vypocet.get("krajina") or "SR"),
                    "poznamka": str(blok.get("popis") or ""),
                    "vyzaduje_vynimku": bool(vypocet.get("vyzaduje_vynimku")),
                    "vynimka_potvrdena": bool(vypocet.get("vynimka_potvrdena")),
                    "klient": str(blok.get("organizacia") or vypocet.get("partner") or ""),
                    "cas_od": str(blok.get("zaciatok_sluzby") or vypocet.get("cas_vyjazdu") or "09:00"),
                    "cas_do": str(blok.get("koniec_sluzby") or vypocet.get("cas_koniec") or "15:00"),
                }
            try:
                from moduly.calendar_guard_modul import vypocitaj_etag, vypocitaj_payload_hash_zapisu

                gcal_hash = vypocitaj_payload_hash_zapisu(gcal_payload)
                gcal_payload["payload_hash"] = gcal_hash
                gcal_payload["potvrdeny_hash"] = gcal_hash
                gcal_payload["verzia"] = gcal_hash or "1"
                gcal_payload["etag"] = vypocitaj_etag({**gcal_payload, "verzia": gcal_hash or "1"})
            except Exception:
                pass
            zarad_a_skus_gcal(
                entity_id=f"vyjazd-{vyjazd_id}",
                payload=gcal_payload,
                gcal_write_enabled=gcal_write_enabled,
                dry_run=dry_run,
                schvalene_clovekom=schvalene_clovekom,
            )
        except Exception:
            pass

    if preniest_do_dopytov_a_faktur:
        _zapis_do_dopytov_a_faktur(vypocet, stav=stav, poznamka=poznamka, vyjazd_id=vyjazd_id)

    return vyjazd_id


def zmaz_vyjazd(vyjazd_id: int) -> bool:
    if int(vyjazd_id) <= 0:
        return False
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM vyjazdy WHERE id = ?", (int(vyjazd_id),))
            ok = cur.rowcount > 0
            try:
                cur.execute("DELETE FROM kniha_jazd WHERE vyjazd_id = ?", (int(vyjazd_id),))
            except Exception:
                pass
            try:
                cur.execute("UPDATE gcal_vazby SET stav = 'ZRUŠENÉ' WHERE vyjazd_id = ?", (int(vyjazd_id),))
            except Exception:
                pass
            conn.commit()
            return ok
    except Exception:
        return False


def _nacitaj_vyjazdy_df() -> pd.DataFrame:
    _init_vyjazdy_tabulku()
    try:
        with get_connection() as conn:
            return pd.read_sql("SELECT * FROM vyjazdy ORDER BY datum_vyjazdu DESC, id DESC", conn)
    except Exception:
        return pd.DataFrame()


def render() -> None:
    """Vykreslí modul Dispečer výjazdov, trás a cestovných náhrad pre app.py."""
    _init_vyjazdy_tabulku()
    engine = DispecerEngine()

    st.header("🚗 Dispečer výjazdov, trás a cestovných náhrad")
    st.caption(
        f"Východisko: **{VYCHODISKO}** • Priemerná rýchlosť: **{PRIEMERNA_RYCHLOST_KMH} km/h** • "
        f"Zóny: {ZONA_ODZNAK[ZONA_CERVENA]} {ZONA_CERVENA}, {ZONA_ODZNAK[ZONA_ORANZOVA]} {ZONA_ORANZOVA}, "
        f"{ZONA_ODZNAK[ZONA_ZLTA]} {ZONA_ZLTA}, {ZONA_ODZNAK[ZONA_ZELENA]} {ZONA_ZELENA}"
    )

    kraj_volba = st.radio("Región a zoznam partnerov", ["SR (EUR)", "ČR (CZK)"], horizontal=True, key="vyj_region")
    je_cr = kraj_volba.startswith("ČR")
    kraj_kod = "ČR" if je_cr else "SR"
    leg = LEGISLATIVA.get(kraj_kod, LEGISLATIVA["SR"])
    zoznam_partnerov = ["-- Vlastný / nový partner --"] + (PARTNERI_CZ if je_cr else PARTNERI_SR)

    c1, c2, c3, c4 = st.columns([2, 2, 1.3, 1.2])
    p_sel = c1.selectbox("Partner / organizácia", zoznam_partnerov, key="vyj_partner_sel")
    partner_txt = c1.text_input(
        "Názov partnera / organizácie",
        value="" if p_sel == "-- Vlastný / nový partner --" else p_sel,
        key="vyj_partner_txt",
    )
    lokalita_txt = c2.text_input(
        "Lokalita / cieľové mesto",
        value="" if p_sel == "-- Vlastný / nový partner --" else p_sel.split(" - ")[0],
        placeholder="napr. Partizánske, Brno, Trnava, Pezinok...",
        key="vyj_lokalita_txt",
    )
    datum_vyj = c3.date_input("Dátum výjazdu", value=dt.date.today(), key="vyj_datum")
    cas_vyj = c4.time_input("Začiatok", value=dt.time(9, 0), key="vyj_cas")

    c5, c6, c7, c8, c9 = st.columns([2, 1.1, 1.1, 1.3, 1.1])
    sluzba_vyj = c5.selectbox(
        "Typ služby",
        ["Supervízia", "Krízová intervencia", "Konzultácia v teréne", "Vzdelávanie / Kurz", "Iné"],
        key="vyj_sluzba",
    )
    hod_vyj = c6.number_input("Hodiny", min_value=0.0, max_value=24.0, step=0.5, value=6.0, key="vyj_hodiny")
    auto_km = engine.najdi_km_tam(f"{lokalita_txt} {partner_txt}")
    km_vyj = c7.number_input("Km TAM", min_value=0.0, max_value=2000.0, step=5.0, value=max(0.0, auto_km), key="vyj_km")
    ubyt_vyj = c8.number_input(
        "Ubytovanie (CZK)" if je_cr else "Ubytovanie (EUR)",
        min_value=0.0,
        max_value=50000.0,
        step=10.0,
        value=0.0,
        key="vyj_ubyt",
    )
    spatocna_vyj = c9.checkbox("Spiatočne", value=True, key="vyj_spatocna")

    p1, p2, p3, p4 = st.columns([1.2, 1.2, 1.2, 1.4])
    spotreba_vyj = p1.number_input(
        "Spotreba (l/100 km)",
        min_value=0.0,
        max_value=30.0,
        step=0.1,
        value=float(PREDVOLENA_SPOTREBA),
        key="vyj_spotreba",
    )
    predv_phm = float(leg.get("phm_nafta" if PREDVOLENE_PALIVO == "nafta" else "phm_benzin", 1.65))
    cena_phm_vyj = p2.number_input(
        "Cena paliva / l",
        min_value=0.0,
        max_value=200.0,
        step=0.05,
        value=predv_phm,
        key="vyj_cena_phm",
    )
    stravne_vyj = p3.checkbox("Stravné (≥ 5 h)", value=True, key="vyj_stravne")
    with p4:
        st.caption("Zabezpečené jedlo (krátenie):")
        jc1, jc2, jc3 = st.columns(3)
        ranajky_vyj = jc1.checkbox("R", value=False, help="Raňajky (-25 %)", key="vyj_ranajky")
        obed_vyj = jc2.checkbox("O", value=False, help="Obed (-40 %)", key="vyj_obed")
        vecera_vyj = jc3.checkbox("V", value=False, help="Večera (-35 %)", key="vyj_vecera")

    c11, c12, c13 = st.columns([1.5, 1.6, 1.8])
    ods_vyj = c11.checkbox("Komplet schválené", value=False, key="vyj_ods")
    vyn_vyj = c12.checkbox("Potvrdiť výnimku", value=False, key="vyj_vyn")
    preniest_vyj = c13.checkbox("Zapísať aj do dopytov/faktúr", value=False, key="vyj_preniest")
    poznamka_vyj = st.text_input("Poznámka k výjazdu / trase", value="", key="vyj_poznamka")

    vypocet = engine.vypocitaj_trasy_a_nahrady(
        partner=partner_txt,
        lokalita=lokalita_txt,
        datum_vyjazdu=datum_vyj,
        typ_sluzby=sluzba_vyj,
        hodiny_sluzby=hod_vyj,
        km_tam_override=km_vyj,
        spatocna_cesta=spatocna_vyj,
        zahrnut_stravne=stravne_vyj,
        zabezpecene_ranajky=ranajky_vyj,
        zabezpeceny_obed=obed_vyj,
        zabezpecena_vecera=vecera_vyj,
        spotreba_l_100km=spotreba_vyj,
        cena_paliva=cena_phm_vyj,
        ubytovanie_suma=ubyt_vyj,
        cas_vyjazdu=cas_vyj,
        krajina_override=kraj_kod,
        komplet_odsuhlasene=ods_vyj,
        vynimka_potvrdena=vyn_vyj,
    )

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Zóna semafora", f"{vypocet['odznak']} {vypocet['zona']}")
    m2.metric("Km spolu / Cesta", f"{vypocet['km_spolu']:g} km ({vypocet['cas_cesta_hod']:g} h)")
    m3.metric("Odmena služby", peniaze(vypocet["odmena_sluzby"], vypocet["mena"]))
    m4.metric("Náhrady + PHM + stravné", peniaze(vypocet["nahrady_spolu"], vypocet["mena"]))
    m5.metric("Odhad spolu", peniaze(vypocet["celkova_suma"], vypocet["mena"]))

    blok = vypocet["kalendar_blok"]
    st.caption(
        f"🕒 Navrhovaný odchod: **{blok['navrhovany_odchod']}** • "
        f"Služba: **{blok['zaciatok_sluzby']} – {blok['koniec_sluzby']}** • "
        f"Blok s cestou a rezervou: **{blok['blok_zaciatok']} – {blok['blok_koniec']}** • "
        f"PHM: **{peniaze(vypocet['naklady_phm'], vypocet['mena'])}** | Stravné: **{peniaze(vypocet['stravne_suma'], vypocet['mena'])}**"
    )

    for var in vypocet["varovania"]:
        st.warning(f"⚠️ {var}")

    df_vyj = _nacitaj_vyjazdy_df()
    den_miesta = [str(lokalita_txt or partner_txt).strip()] if str(lokalita_txt or partner_txt).strip() else []
    if not df_vyj.empty and "datum_vyjazdu" in df_vyj.columns and "lokalita" in df_vyj.columns:
        stejny_den = df_vyj[df_vyj["datum_vyjazdu"].astype(str) == datum_vyj.strftime("%Y-%m-%d")]
        for _, r_den in stejny_den.iterrows():
            m_d = str(r_den.get("lokalita") or r_den.get("partner") or "").strip()
            if m_d and m_d not in den_miesta:
                den_miesta.append(m_d)

    retaz = engine.planuj_retazovu_trasu(den_miesta, navrat_do_vychodiska=spatocna_vyj)
    zretaz = retaz.get("navrh") or {}
    if len(den_miesta) > 1:
        opt_trasa = " → ".join(retaz.get("optimalne_poradie") or den_miesta)
        uspora_txt = f" (úspora {retaz['uspora_km']:g} km oproti pôvodnému poradiu)" if retaz.get("uspora_km", 0) > 0 else ""
        st.info(
            f"🧭 **Reťazová trasa dňa ({datum_vyj.strftime('%Y-%m-%d')}):** "
            f"{opt_trasa} (odhad {retaz['km_optimalne']:g} km / {retaz['cas_cesta_hod']:g} h){uspora_txt}. "
            f"{zretaz.get('poznamka') or ''}"
        )

    b1, b2 = st.columns([2, 2])
    if b1.button("💾 Uložiť výjazd", type="primary", use_container_width=True, key="vyj_btn_uloz"):
        novy_id = uloz_vyjazd(
            vypocet,
            stav="SCHVÁLENÉ" if vypocet["zona"] == ZONA_ZELENA else "NAPLÁNOVANÉ",
            poznamka=poznamka_vyj,
            preniest_do_dopytov_a_faktur=preniest_vyj,
        )
        if novy_id > 0:
            st.success(f"Výjazd #{novy_id} uložený aj do knihy jázd ({vypocet['odznak']} {vypocet['zona']}).")
            st.rerun()
        else:
            st.error("Výjazd sa nepodarilo uložiť.")

    gcal_url = engine.vygeneruj_gcal_url(
        title=blok["sluzba"],
        date_str=blok["datum"],
        time_str=blok["zaciatok_sluzby"],
        duration_hours=hod_vyj,
        location=blok["miesto_vykonu"],
        details=blok["popis"],
        organization=blok["organizacia"],
        travel_hours=round(vypocet["cas_cesta_hod"] / 2.0, 2) if spatocna_vyj else vypocet["cas_cesta_hod"],
        return_hours=round(vypocet["cas_cesta_hod"] / 2.0, 2) if spatocna_vyj else 0.0,
        blokovat_cely_blok=True,
    )
    b2.link_button("📅 Otvoriť v Google Kalendári", gcal_url, use_container_width=True)

    st.markdown("---")
    st.subheader("📋 Zaevidované výjazdy")
    if df_vyj.empty:
        st.info("Zatiaľ nie sú uložené žiadne výjazdy.")
        return

    stlpce = [
        c
        for c in [
            "id",
            "datum_vyjazdu",
            "cas_vyjazdu",
            "cas_koniec",
            "partner",
            "lokalita",
            "krajina",
            "typ_sluzby",
            "hodiny_sluzby",
            "km_spolu",
            "naklady_phm",
            "stravne_suma",
            "ubytovanie_suma",
            "celkova_suma",
            "mena",
            "zona",
            "stav",
        ]
        if c in df_vyj.columns
    ]
    st.dataframe(df_vyj[stlpce], use_container_width=True, hide_index=True)

    valid_ids = [int(x) for x in df_vyj["id"].dropna().tolist() if _cislo(x, 0) > 0] if "id" in df_vyj.columns else []
    if valid_ids:
        del_id = st.selectbox("Vyberte ID výjazdu na zmazanie", valid_ids, key="vyj_del_id")
        if st.button("🗑️ Zmazať vybraný výjazd", key="vyj_btn_del"):
            if zmaz_vyjazd(del_id):
                st.success(f"Výjazd #{del_id} (aj nadväzný záznam v knihe jázd) bol zmazaný.")
                st.rerun()
            else:
                st.warning("Výjazd sa nepodarilo zmazať.")
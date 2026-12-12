# ==========================================
# dirigent.py - ETIEN AI DIRIGENT ENGINE (2026)
# Samostatný riadiaci, analytický a dátový modul praxe
# ==========================================

from __future__ import annotations

import importlib
import inspect
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from databaze import get_connection, vloz_dopyt
from pravidla import (
    HODINOVE_SADZBY,
    KURZ_EUR_CZK,
    LEGISLATIVA,
    MAX_DENNY_LIMIT_HODIN,
    ZONA_ODZNAK,
    ZONA_POPIS,
    ZONA_PORADIE,
    ZONA_ZLTA,
    _cislo,
    ako_datum,
    je_krizovy_text,
    kod_krajiny,
    navrhni_zretazenie_trasy,
    rozpoznej_kontext_lokality,
    vyhodnot_harmonogram,
    vyhodnot_zonu_semafora,
    vypocitaj_naklady,
    zostav_hlavicku_idoklady,
)
from validator import EtienAsistentValidator

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ARCHIVE_DIR = os.path.join(BASE_DIR, "Archív")
PARTNER_MEMORY_FILE = os.path.join(ARCHIVE_DIR, "partner_memory.json")
CONDUCTOR_LOG_FILE = os.path.join(ARCHIVE_DIR, "dirigent_rozhodnutia.json")

STAVY_DOPYTU = [
    "VYJEDNÁVANIE",
    "SCHVÁLENÉ",
    "SCHVÁLENÉ (VÝNIMKA)",
    "FAKTUROVANÉ",
    "ZAMIETNUTÉ",
]


def normalizuj_stav(stav: Any) -> str:
    txt = str(stav or "").strip().upper()
    if not txt:
        return "VYJEDNÁVANIE"
    if "SCHVALENE" in txt or "SCHVÁLENÉ" in txt:
        if "VÝNIMKA" in txt or "VYNIMKA" in txt:
            return "SCHVÁLENÉ (VÝNIMKA)"
        return "SCHVÁLENÉ"
    if "FAKTUROV" in txt:
        return "FAKTUROVANÉ"
    if "ZAMIETN" in txt:
        return "ZAMIETNUTÉ"
    return txt


def je_schvaleny_stav(stav: Any) -> bool:
    return normalizuj_stav(stav) in {"SCHVÁLENÉ", "SCHVÁLENÉ (VÝNIMKA)"}


def na_eur(suma: float, mena: str | None) -> float:
    val = _cislo(suma, 0.0)
    m = str(mena or "EUR").strip().upper()
    if m in {"CZK", "KČ", "KC"}:
        kurz = max(_cislo(KURZ_EUR_CZK, 25.0), 1.0)
        return round(val / kurz, 2)
    return round(val, 2)


def z_eur(suma_eur: float, cielova_mena: str | None) -> float:
    val = _cislo(suma_eur, 0.0)
    m = str(cielova_mena or "EUR").strip().upper()
    if m in {"CZK", "KČ", "KC"}:
        kurz = max(_cislo(KURZ_EUR_CZK, 25.0), 1.0)
        return round(val * kurz, 2)
    return round(val, 2)


def _atomicky_zapis_json(cesta_suboru: str, data: Any) -> tuple[bool, str]:
    try:
        adresar = os.path.dirname(cesta_suboru)
        os.makedirs(adresar, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".tmp_etien_", suffix=".json", dir=adresar)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, cesta_suboru)
            return True, ""
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


@contextmanager
def db_spojenie():
    """Bezpečne spravuje spojenie z databaze.get_connection()."""
    raw = get_connection()
    cm = raw.__enter__() if hasattr(raw, "__enter__") else None
    conn = cm if cm is not None else raw
    try:
        yield conn
    finally:
        if cm is not None and hasattr(raw, "__exit__"):
            try:
                raw.__exit__(None, None, None)
            except Exception:
                pass
        elif conn is not None and hasattr(conn, "close"):
            try:
                conn.close()
            except Exception:
                pass


def bezpecne_nacitaj_modul(cesta: str):
    try:
        return importlib.import_module(cesta), None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


class EtienNeurosytemConductor:
    """
    Hlavný dirigent pre Etien AI:
    - Riadi tok dát, odhaľuje anomálie a optimalizuje vyťaženie.
    - Rešpektuje PO/PIA Home Office, UT-ŠT hlavný pracovný čas (min 4h, max 10h, ideál 5-8h)
      a víkendy vyhradené len pre vzdelávanie alebo supervíziu.
    - Oceňuje čas na ceste, započítava ubytovanie, navrhuje spájanie výjazdov/služieb
      a učí sa návrh ciest a služieb podľa partnera (SR/ČR).
    - Pri výnimkách necháva posledné slovo na používateľovi (Human-in-the-Loop).
    """

    MESACNY_CIEL_EUR = 5000.0
    TYZDENNY_CIEL_EUR = 1250.0
    DENNY_CIEL_EUR = 400.0
    HOME_OFFICE_DNI = (0, 4)
    HLAVNE_DNI = (1, 2, 3)
    VIKEND_DNI = (5, 6)
    INTERVAL_KONTROLY_HODIN = 2.0

    def __init__(self) -> None:
        self.validator = EtienAsistentValidator()
        self.vstup_brana, self.vstup_brana_err = bezpecne_nacitaj_modul("moduly.vstup_brana")
        self.gcal_modul, self.gcal_modul_err = bezpecne_nacitaj_modul("moduly.gcal_sync_modul")
        self.last_io_error: str = ""
        self.partner_memory = self._nacitaj_partner_pamet()

    def _nacitaj_partner_pamet(self) -> dict:
        if os.path.exists(PARTNER_MEMORY_FILE):
            try:
                with open(PARTNER_MEMORY_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception as e:
                self.last_io_error = f"Chyba čítania pamäte partnerov: {type(e).__name__}: {e}"
        return {}

    def _uloz_partner_pamet(self) -> None:
        ok, err = _atomicky_zapis_json(PARTNER_MEMORY_FILE, self.partner_memory)
        if not ok:
            self.last_io_error = f"Chyba uloženia pamäte partnerov: {err}"

    def zapis_rozhodnutie_dirigenta(self, typ_udalosti: str, detail: dict) -> None:
        """Atomicky uloží rozhodnutie alebo výnimku do archívu pre spätnú kontrolu."""
        zaznamy: list[Any] = []
        if os.path.exists(CONDUCTOR_LOG_FILE):
            try:
                with open(CONDUCTOR_LOG_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, list):
                        zaznamy = loaded
            except Exception as e:
                self.last_io_error = f"Chyba čítania logu dirigenta: {type(e).__name__}: {e}"

        zaznamy.append(
            {
                "cas": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "typ": typ_udalosti,
                "detail": detail,
            }
        )
        ok, err = _atomicky_zapis_json(CONDUCTOR_LOG_FILE, zaznamy[-200:])
        if not ok:
            self.last_io_error = f"Chyba zápisu logu dirigenta: {err}"

    def nacitaj_rozhodnutia_dirigenta(self, limit: int = 15) -> list[dict[str, Any]]:
        """Načíta posledné rozhodnutia a výnimky dirigenta z archívu (od najnovších)."""
        max_poloziek = max(1, min(int(limit or 15), 200))
        if not os.path.exists(CONDUCTOR_LOG_FILE):
            return []
        try:
            with open(CONDUCTOR_LOG_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if not isinstance(loaded, list):
                return []

            vystup: list[dict[str, Any]] = []
            for polozka in reversed(loaded):
                if isinstance(polozka, dict):
                    detail_raw = polozka.get("detail")
                    if isinstance(detail_raw, dict):
                        detail_text = ", ".join(f"{k}: {v}" for k, v in detail_raw.items() if v not in (None, ""))
                    else:
                        detail_text = str(detail_raw or "")
                    vystup.append(
                        {
                            "cas": str(polozka.get("cas") or ""),
                            "typ": str(polozka.get("typ") or "ROZHODNUTIE"),
                            "detail": detail_text,
                        }
                    )
                else:
                    vystup.append(
                        {
                            "cas": "",
                            "typ": "ZÁZNAM",
                            "detail": str(polozka),
                        }
                    )
                if len(vystup) >= max_poloziek:
                    break
            return vystup
        except Exception as e:
            self.last_io_error = f"Chyba čítania logu dirigenta: {type(e).__name__}: {e}"
            return []

    def bezpecny_audit_plynulosti(self) -> dict:
        if hasattr(self.validator, "audit_systemovej_plynulosti"):
            try:
                res = self.validator.audit_systemovej_plynulosti()
                if isinstance(res, dict):
                    return res
            except Exception as e:
                return {"system_healthy": False, "system_warnings": [f"Chyba auditu validátora: {e}"]}
        return {"system_healthy": True, "system_warnings": []}

    def learn_partner_pattern(
        self,
        partner: str,
        krajina: str = "SR",
        sluzba: str = "Supervízia",
        hodiny: float = 6.0,
        km: float = 0.0,
        cas_cesta_h: float = 0.0,
        ubytovanie_eur: float = 0.0,
        odmena: float = 400.0,
    ) -> None:
        """Učí sa preferovaný profil partnera (trasa, služba, hodiny, ubytovanie, odmena)."""
        kluc = (partner or "").strip()
        if not kluc:
            return
        kraj_kod = kod_krajiny(krajina or kluc)
        hod_val = max(0.0, _cislo(hodiny, 6.0))
        km_val = max(0.0, _cislo(km, 0.0))
        cesta_val = max(0.0, _cislo(cas_cesta_h, 0.0))
        ubyt_val = max(0.0, _cislo(ubytovanie_eur, 0.0))
        odm_val = max(0.0, _cislo(odmena, 0.0))

        profil = self.partner_memory.get(
            kluc,
            {
                "pocet": 0,
                "krajina": kraj_kod,
                "sluzba": sluzba,
                "avg_hodiny": hod_val,
                "avg_km": km_val,
                "avg_cas_cesta_h": cesta_val,
                "avg_ubytovanie_eur": ubyt_val,
                "avg_odmena": odm_val,
                "historia": [],
            },
        )
        n = int(_cislo(profil.get("pocet"), 0))
        profil["pocet"] = n + 1
        profil["krajina"] = kraj_kod
        profil["sluzba"] = sluzba
        profil["avg_hodiny"] = round(((_cislo(profil.get("avg_hodiny"), hod_val) * n) + hod_val) / (n + 1), 1)
        profil["avg_km"] = round(((_cislo(profil.get("avg_km"), km_val) * n) + km_val) / (n + 1), 1)
        profil["avg_cas_cesta_h"] = round(
            ((_cislo(profil.get("avg_cas_cesta_h"), cesta_val) * n) + cesta_val) / (n + 1), 1
        )
        profil["avg_ubytovanie_eur"] = round(
            ((_cislo(profil.get("avg_ubytovanie_eur"), ubyt_val) * n) + ubyt_val) / (n + 1), 2
        )
        profil["avg_odmena"] = round(((_cislo(profil.get("avg_odmena"), odm_val) * n) + odm_val) / (n + 1), 2)

        hist = list(profil.get("historia") or [])
        hist.append(
            {
                "datum": datetime.now().strftime("%Y-%m-%d"),
                "krajina": kraj_kod,
                "sluzba": sluzba,
                "hodiny": hod_val,
                "km": km_val,
                "cesta_h": cesta_val,
                "ubytovanie_eur": ubyt_val,
                "odmena": odm_val,
            }
        )
        profil["historia"] = hist[-20:]

        self.partner_memory[kluc] = profil
        self._uloz_partner_pamet()

        if hasattr(self.validator, "ucis_sa_z_interakcie"):
            try:
                self.validator.ucis_sa_z_interakcie(kluc, kluc, sluzba, hod_val, kraj_kod)
            except Exception as e:
                self.last_io_error = f"Chyba zápisu učenia do validátora: {type(e).__name__}: {e}"

    def recommend_for_partner(self, partner_text: str) -> dict | None:
        """Navrhne službu, trasu, hodiny a náklady na základe pravidiel, pamäte partnera alebo histórie."""
        q = (partner_text or "").strip().lower()
        if not q:
            return None

        kontext_lok = rozpoznej_kontext_lokality(partner_text)

        for nazov, profil in self.partner_memory.items():
            if q in nazov.lower() or nazov.lower() in q:
                kraj = kod_krajiny(profil.get("krajina") or kontext_lok.get("krajina") or "SR")
                hod_v = _cislo(profil.get("avg_hodiny"), 6.0)
                km_v = _cislo(profil.get("avg_km"), kontext_lok.get("km_tam", 0.0))
                nakl = vypocitaj_naklady(kraj, profil.get("sluzba") or "Supervízia", hod_v, km_v, spatocna=False)
                odm_v = _cislo(profil.get("avg_odmena"), nakl["celkom"])
                return {
                    "partner": nazov,
                    "zdroj": f"Naučený profil partnera ({int(_cislo(profil.get('pocet'), 1))}×)",
                    "krajina": kraj,
                    "sluzba": profil.get("sluzba") or "Supervízia",
                    "hodiny": hod_v,
                    "km": km_v,
                    "cas_cesta_h": _cislo(profil.get("avg_cas_cesta_h"), round(nakl["hodiny_cesty"], 1)),
                    "ubytovanie_eur": _cislo(profil.get("avg_ubytovanie_eur"), 0.0),
                    "odmena": odm_v if odm_v > 0 else nakl["celkom"],
                }

        with db_spojenie() as conn:
            df = pd.read_sql(
                "SELECT miesto, krajina, sluzby, hodiny, celkova_suma, km FROM dopyty WHERE LOWER(COALESCE(miesto, '')) LIKE ? ORDER BY id DESC LIMIT 5",
                conn,
                params=(f"%{q}%",),
            )
            if not df.empty:
                r0 = df.iloc[0]
                kraj = kod_krajiny(r0.get("krajina") or kontext_lok.get("krajina") or "SR")
                hod_v = _cislo(r0.get("hodiny"), 6.0)
                km_v = _cislo(r0.get("km"), kontext_lok.get("km_tam", 0.0))
                nakl = vypocitaj_naklady(kraj, r0.get("sluzby") or "Supervízia", hod_v, km_v, spatocna=False)
                odm_v = _cislo(r0.get("celkova_suma"), nakl["celkom"])
                return {
                    "partner": r0.get("miesto") or partner_text,
                    "zdroj": "Historický záznam z databázy",
                    "krajina": kraj,
                    "sluzba": r0.get("sluzby") or "Supervízia",
                    "hodiny": hod_v,
                    "km": km_v,
                    "cas_cesta_h": round(nakl["hodiny_cesty"], 1),
                    "ubytovanie_eur": 0.0,
                    "odmena": odm_v if odm_v > 0 else nakl["celkom"],
                }

        if kontext_lok.get("km_tam", 0) > 0 or kontext_lok.get("ico"):
            kraj = kontext_lok["krajina"]
            km_v = float(kontext_lok["km_tam"])
            nakl = vypocitaj_naklady(kraj, "Supervízia", 6.0, km_v, spatocna=False)
            return {
                "partner": kontext_lok.get("lokalita") or partner_text,
                "zdroj": "Centrálny register lokalít / partnerov (pravidla.py)",
                "krajina": kraj,
                "sluzba": "Supervízia",
                "hodiny": 6.0,
                "km": km_v,
                "cas_cesta_h": round(nakl["hodiny_cesty"], 1),
                "ubytovanie_eur": 0.0,
                "odmena": nakl["celkom"],
            }

        return None

    def suggest_trip_bundling(self, datum_str: str, nove_miesto: str) -> list[str]:
        """Navrhne spájanie výjazdov a prepojenie služieb v ten istý deň alebo týždeň."""
        navrhy: list[str] = []
        dalsie_miesta: list[str] = [str(nove_miesto or "").strip()] if str(nove_miesto or "").strip() else []
        dt_target = ako_datum(datum_str) or datetime.now().date()

        with db_spojenie() as conn:
            w_start = (dt_target - timedelta(days=dt_target.weekday())).strftime("%Y-%m-%d")
            w_end = (dt_target + timedelta(days=6 - dt_target.weekday())).strftime("%Y-%m-%d")

            df = pd.read_sql(
                "SELECT datum_akcie, miesto, sluzby, hodiny FROM dopyty WHERE datum_akcie BETWEEN ? AND ?",
                conn,
                params=(w_start, w_end),
            )

            if not df.empty:
                same_day = df[df["datum_akcie"] == dt_target.strftime("%Y-%m-%d")]
                if not same_day.empty:
                    miesta_den = [str(x).strip() for x in same_day["miesto"] if str(x or "").strip()]
                    dalsie_miesta.extend(miesta_den)
                    if miesta_den:
                        navrhy.append(
                            f"V rovnaký deň ({dt_target}) už máte položku ({', '.join(sorted(set(miesta_den)))}) – zvážte spojenie ciest a prepojenie služieb v jednej trase."
                        )
                for _, r in df.iterrows():
                    m_hist = str(r.get("miesto") or "").strip()
                    m_low = m_hist.lower()
                    n_low = (nove_miesto or "").strip().lower()
                    if m_low and n_low and (m_low[:5] in n_low or n_low[:5] in m_low):
                        dalsie_miesta.append(m_hist)
                        navrhy.append(
                            f"V rovnakom týždni je už naplánovaný smer `{m_hist}` ({r.get('datum_akcie')}) – oplatí sa spojiť výjazdy a znížiť prejazdy/ubytovanie."
                        )

        zretaz = navrhni_zretazenie_trasy(dalsie_miesta)
        if zretaz.get("da_sa_zretazit") and zretaz.get("poznamka"):
            navrhy.append(str(zretaz["poznamka"]))

        return list(dict.fromkeys(navrhy))

    def self_heal_and_optimize(self) -> dict:
        """Synchronizuje schválené dopyty bez fakturačného podkladu (spúšťa sa na požiadavku)."""
        fixes_report: dict[str, Any] = {"invoices_fixed": 0, "status": "OPTIMAL"}
        with db_spojenie() as conn:
            try:
                cursor = conn.cursor()
                missing = pd.read_sql(
                    """
                    SELECT d.* FROM dopyty d
                    LEFT JOIN vnutorne_faktury f ON d.id = f.dopyt_id
                    WHERE (UPPER(COALESCE(d.stav, '')) LIKE '%SCHVÁLENÉ%' OR UPPER(COALESCE(d.stav, '')) LIKE '%SCHVALENE%')
                      AND f.id IS NULL
                    """,
                    conn,
                )

                for _, r in missing.iterrows():
                    kraj = kod_krajiny(r.get("krajina") or r.get("mena") or r.get("miesto"))
                    hlav = zostav_hlavicku_idoklady(kraj)
                    mena = r.get("mena") if r.get("mena") else hlav["mena"]
                    entita = hlav["entita"]
                    odberatel = r.get("miesto") if r.get("miesto") else "Klient"
                    suma = _cislo(r.get("celkova_suma"), 0.0)
                    hodiny_v = _cislo(r.get("hodiny"), 6.0)
                    sluzba_t = r.get("sluzby") if r.get("sluzby") else "Supervízia"
                    datum_akcie_v = (
                        str(r.get("datum_akcie"))[:10] if r.get("datum_akcie") else datetime.now().strftime("%Y-%m-%d")
                    )
                    km_v = _cislo(r.get("km"), 0.0)
                    poznamka_v = str(r.get("poznamka") or "").strip() or "Zosynchronizované Etien AI."

                    popis = f"• {sluzba_t} ({datum_akcie_v}): {hodiny_v:g} hod."
                    payload = json.dumps(
                        {
                            "OdberatelNazov": odberatel,
                            "OdberatelMiesto": odberatel,
                            "DatumAkcie": datum_akcie_v,
                            "SumaZaSluzby": suma,
                            "Kilometre": km_v,
                            "Krajina": kraj,
                            "IdokladyOkruh": hlav["idoklady_okruh"],
                            "Poznamka": poznamka_v,
                        },
                        ensure_ascii=False,
                    )

                    cursor.execute(
                        """
                        INSERT INTO vnutorne_faktury (
                            dopyt_id, datum_generovania, entita, odberatel, popis_sluzieb,
                            suma_celkom, mena, stav_podkladu, json_payload
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'SCHVÁLENÉ (ETIEN-SYNC)', ?)
                        """,
                        (
                            r.get("id"),
                            datetime.now().strftime("%Y-%m-%d %H:%M"),
                            entita,
                            odberatel,
                            popis,
                            suma,
                            mena,
                            payload,
                        ),
                    )
                    fixes_report["invoices_fixed"] += 1

                conn.commit()
            except Exception as e:
                fixes_report["status"] = f"CHYBA: {type(e).__name__}: {e}"

        return fixes_report

    def get_period_stats(self, start_date_str: str, end_date_str: str) -> dict:
        stats = {"hodiny": 0.0, "sluzby": 0, "eur": 0.0, "czk": 0.0, "km": 0.0, "spolu_eur": 0.0}
        with db_spojenie() as conn:
            df = pd.read_sql(
                """
                SELECT hodiny, celkova_suma, mena, km
                FROM dopyty
                WHERE datum_akcie BETWEEN ? AND ?
                """,
                conn,
                params=(start_date_str, end_date_str),
            )
            if not df.empty:
                stats["hodiny"] = float(df["hodiny"].fillna(0).sum())
                stats["sluzby"] = int(df.shape[0])
                stats["km"] = float(df["km"].fillna(0).sum())
                eur_df = df[df["mena"].astype(str).str.upper() == "EUR"]
                czk_df = df[df["mena"].astype(str).str.upper().isin(["CZK", "KČ", "KC"])]
                stats["eur"] = float(eur_df["celkova_suma"].fillna(0).sum())
                stats["czk"] = float(czk_df["celkova_suma"].fillna(0).sum())
                stats["spolu_eur"] = round(stats["eur"] + na_eur(stats["czk"], "CZK"), 2)
        return stats

    def comprehensive_psychohygiene_audit(self) -> dict:
        report: dict[str, Any] = {}
        try:
            today = datetime.now().date()
            w_start = today.strftime("%Y-%m-%d")
            w_end = (today + timedelta(days=7)).strftime("%Y-%m-%d")
            w_stats = self.get_period_stats(w_start, w_end)
            report["weekly"] = {
                **w_stats,
                "limit": 32.0,
                "status": "PRETÍŽENIE" if w_stats["hodiny"] > 32.0 else "V NORME",
            }

            m_start = today.replace(day=1).strftime("%Y-%m-%d")
            m_end = (
                today.replace(year=today.year + 1, month=1, day=1).strftime("%Y-%m-%d")
                if today.month == 12
                else today.replace(month=today.month + 1, day=1).strftime("%Y-%m-%d")
            )
            m_stats = self.get_period_stats(m_start, m_end)
            report["monthly"] = {
                **m_stats,
                "limit": 120.0,
                "status": "VYSOKÉ NASADENIE" if m_stats["hodiny"] > 100.0 else "VYVÁŽENÉ",
            }

            q_num = (today.month - 1) // 3 + 1
            q_start = today.replace(month=3 * (q_num - 1) + 1, day=1).strftime("%Y-%m-%d")
            q_stats = self.get_period_stats(q_start, today.strftime("%Y-%m-%d"))
            report["quarterly"] = {
                **q_stats,
                "q": f"Q{q_num} {today.year}",
                "evaluácia": "Priebežná supervízna rovnováha a diverzifikácia partnerov.",
            }

            h_start = (today - timedelta(days=180)).strftime("%Y-%m-%d")
            h_stats = self.get_period_stats(h_start, today.strftime("%Y-%m-%d"))
            report["half_year"] = {
                **h_stats,
                "evaluácia": "Polročný audit rovnováhy: zvážte plánovaný útlm a čerpanie Home Office.",
            }

            y_start = f"{today.year}-01-01"
            y_end = f"{today.year}-12-31"
            y_stats = self.get_period_stats(y_start, y_end)
            report["yearly"] = {**y_stats, "rok": today.year, "strategia": "Udržateľná prax v SR a ČR."}
        except Exception as e:
            report["error"] = f"{type(e).__name__}: {e}"
        return report

    def scan_anomalies(self) -> list:
        anomalies = []
        with db_spojenie() as conn:
            missing = pd.read_sql(
                """
                SELECT d.id, d.miesto, d.datum_akcie, d.celkova_suma, d.mena
                FROM dopyty d
                LEFT JOIN vnutorne_faktury f ON d.id = f.dopyt_id
                WHERE (UPPER(COALESCE(d.stav, '')) LIKE '%SCHVÁLENÉ%' OR UPPER(COALESCE(d.stav, '')) LIKE '%SCHVALENE%')
                  AND f.id IS NULL
                """,
                conn,
            )
            for _, r in missing.iterrows():
                anomalies.append(
                    {
                        "typ": "CHÝBAJÚCA FAKTURÁCIA",
                        "popis": f"Výjazd #{r.get('id')} ({r.get('miesto') or 'Klient'}) zo dňa {r.get('datum_akcie')} je schválený, ale chýba fakturačný podklad!",
                    }
                )
        return anomalies

    def predict_needs(self) -> list:
        predictions = []
        with db_spojenie() as conn:
            df_hist = pd.read_sql(
                """
                SELECT miesto, MAX(datum_akcie) as pos, AVG(hodiny) as h, AVG(celkova_suma) as s, mena
                FROM dopyty WHERE miesto IS NOT NULL AND miesto != '' GROUP BY miesto
                """,
                conn,
            )
            today = datetime.now().date()
            for _, row in df_hist.iterrows():
                d_pos = ako_datum(row.get("pos"))
                if d_pos is not None:
                    d_diff = (today - d_pos).days
                    if d_diff >= 25:
                        predictions.append(
                            {
                                "partner": row.get("miesto"),
                                "dni": d_diff,
                                "hodiny": round(_cislo(row.get("h"), 6.0), 1),
                                "vynos": round(_cislo(row.get("s"), 300.0), 2),
                                "mena": row.get("mena") or "EUR",
                            }
                        )
        return predictions

    def _volaj_validator_audit(
        self,
        surovy_text: str,
        hodiny: float,
        dt_val,
        sluzba_typ: str,
        krajina: str,
        hodiny_cesta: float,
        km: float,
        ubytovanie_eur: float,
        suma_eur: float,
        min_hod_vynos: float,
        sadzba_cesta_eur: float,
        vynimka_potvrdena: bool = False,
        partner_nazov: str = "",
    ) -> dict | None:
        if not hasattr(self.validator, "audit_request"):
            return None
        try:
            sig = inspect.signature(self.validator.audit_request)
            kwargs: dict[str, Any] = {}
            if "hodiny_cesta" in sig.parameters:
                kwargs["hodiny_cesta"] = float(hodiny_cesta)
            if "km" in sig.parameters:
                kwargs["km"] = float(km)
            if "ubytovanie_eur" in sig.parameters:
                kwargs["ubytovanie_eur"] = float(ubytovanie_eur)
            if "odmena_eur" in sig.parameters:
                kwargs["odmena_eur"] = float(suma_eur)
            if "min_hod_vynos" in sig.parameters:
                kwargs["min_hod_vynos"] = float(min_hod_vynos)
            if "sadzba_cesta_eur" in sig.parameters:
                kwargs["sadzba_cesta_eur"] = float(sadzba_cesta_eur)
            if "ulozit_log" in sig.parameters:
                kwargs["ulozit_log"] = False
            if "vynimka_potvrdena" in sig.parameters:
                kwargs["vynimka_potvrdena"] = bool(vynimka_potvrdena)
            if "partner_nazov" in sig.parameters:
                kwargs["partner_nazov"] = str(partner_nazov or "")

            res = self.validator.audit_request(
                surovy_text=surovy_text,
                hodiny=float(hodiny),
                datum_obj=dt_val,
                service_type=sluzba_typ,
                krajina=krajina,
                **kwargs,
            )
            if isinstance(res, dict):
                return res
        except Exception as e:
            self.last_io_error = f"Chyba volania validator.audit_request: {type(e).__name__}: {e}"
        return None

    def evaluate_schedule_and_economics(
        self,
        datum_str: str,
        sluzba_typ: str,
        suma_eur: float,
        hodiny_sluzba: float,
        hodiny_cesta: float,
        km: float,
        ubytovanie_eur: float = 0.0,
        min_hod_vynos: float = 50.0,
        sadzba_cesta_eur: float = 25.0,
        krajina: str = "SR",
        vynimka_potvrdena: bool = False,
        partner_nazov: str = "",
        mena_vstupu: str | None = None,
    ) -> dict:
        """
        Vyhodnotí režim dňa, pravidlá z pravidla.py, ocenenie času na ceste,
        priame náklady (km + ubytovanie), semafor cez validator.py a výnimky.
        """
        dt_val = ako_datum(datum_str) or datetime.now().date()
        den_tyzdna = dt_val.weekday()
        kraj_kod = kod_krajiny(krajina or partner_nazov or sluzba_typ)
        info_kraj = LEGISLATIVA.get(kraj_kod, LEGISLATIVA["SR"])
        mena_vystupu = info_kraj["mena"]

        je_home_office = den_tyzdna in self.HOME_OFFICE_DNI
        je_hlavny_den = den_tyzdna in self.HLAVNE_DNI
        je_vikend = den_tyzdna in self.VIKEND_DNI

        km_val = max(0.0, _cislo(km, 0.0))
        hod_sl = max(0.0, _cislo(hodiny_sluzba, 0.0))
        hod_cs = max(0.0, _cislo(hodiny_cesta, 0.0))

        vstup_mena = mena_vstupu or mena_vystupu
        suma_v_mene = z_eur(na_eur(max(0.0, _cislo(suma_eur, 0.0)), vstup_mena), mena_vystupu)
        ubyt_v_mene = z_eur(na_eur(max(0.0, _cislo(ubytovanie_eur, 0.0)), vstup_mena), mena_vystupu)

        naklady_pravidla = vypocitaj_naklady(
            krajina=kraj_kod,
            sluzba=sluzba_typ or "Supervízia",
            hodiny_sluzby=hod_sl,
            km_tam=km_val,
            spatocna=False,
        )
        nahrada_km = _cislo(info_kraj.get("nahrada_za_km"), 0.313)
        sadzba_cesta_eur_norm = na_eur(
            _cislo(sadzba_cesta_eur, _cislo(info_kraj.get("sadzba_cesta_hod"), 25.0)),
            "EUR",
        )
        sadzba_cesta_v_mene = z_eur(sadzba_cesta_eur_norm, mena_vystupu)

        min_vynos_v_mene = z_eur(
            na_eur(_cislo(min_hod_vynos, 50.0), "EUR"),
            mena_vystupu,
        )

        naklady_km = round(km_val * nahrada_km, 2)
        hodnota_casu_cesta = round(hod_cs * sadzba_cesta_v_mene, 2)
        priame_naklady_spolu = round(naklady_km + ubyt_v_mene, 2)
        spolu_hodiny = max(hod_sl + hod_cs, 0.5)
        cisty_vynos = round(suma_v_mene - priame_naklady_spolu, 2)
        realny_hod_vynos = round(cisty_vynos / spolu_hodiny, 2)
        odporucany_doplatok = round(max(0.0, (min_vynos_v_mene * spolu_hodiny) - cisty_vynos), 2)

        val_audit = self._volaj_validator_audit(
            surovy_text=f"{partner_nazov} {sluzba_typ}".strip(),
            hodiny=hod_sl,
            dt_val=dt_val,
            sluzba_typ=sluzba_typ or "Supervízia",
            krajina=kraj_kod,
            hodiny_cesta=hod_cs,
            km=km_val,
            ubytovanie_eur=na_eur(ubyt_v_mene, mena_vystupu),
            suma_eur=na_eur(suma_v_mene, mena_vystupu),
            min_hod_vynos=na_eur(min_vynos_v_mene, mena_vystupu),
            sadzba_cesta_eur=sadzba_cesta_eur_norm,
            vynimka_potvrdena=vynimka_potvrdena,
            partner_nazov=partner_nazov,
        )

        vynimky: list[str] = []
        if val_audit:
            for w in val_audit.get("warnings") or []:
                w_str = str(w)
                if w_str and w_str not in vynimky:
                    vynimky.append(w_str)
            semafor = {
                "zona": val_audit.get("zona", ZONA_ZLTA),
                "odznak": val_audit.get("odznak", ZONA_ODZNAK.get(ZONA_ZLTA, "🟡")),
                "popis": val_audit.get("popis_zony", ZONA_POPIS.get(ZONA_ZLTA, "")),
                "poradie": val_audit.get("poradie_zony", ZONA_PORADIE.get(ZONA_ZLTA, 2)),
            }
            vyzaduje_schvalenie = bool(
                val_audit.get("requires_override") and not val_audit.get("vynimka_potvrdena")
            )
            chybajuce = list(val_audit.get("chybajuce_udaje") or [])
        else:
            harm = vyhodnot_harmonogram(dt_val, hod_sl, sluzba_typ, km_tam=km_val)
            for v in harm.get("varovania") or []:
                if str(v) not in vynimky:
                    vynimky.append(str(v))

            if je_home_office and (km_val > 0 or ubyt_v_mene > 0):
                msg_ho = "Pondelok alebo piatok je vyhradený na Home Office (terénny výjazd/ubytovanie vyžaduje váš súhlas)."
                if msg_ho not in vynimky:
                    vynimky.append(msg_ho)
            if je_hlavny_den and hod_sl > MAX_DENNY_LIMIT_HODIN:
                msg_max = f"Prekročený denný strop {MAX_DENNY_LIMIT_HODIN:g} hodín ({hod_sl:.1f} h)."
                if msg_max not in vynimky:
                    vynimky.append(msg_max)
            elif je_hlavny_den and 0 < hod_sl < 4.0:
                msg_min = f"Rozsah {hod_sl:.1f} h je pod denným minimom 4 hodiny pre UT–ŠT (ideál 5–8 h)."
                if msg_min not in vynimky:
                    vynimky.append(msg_min)
            if suma_v_mene > 0 and realny_hod_vynos < min_vynos_v_mene:
                msg_vyn = (
                    f"Čistý hodinový výnos (po km a ubytovaní, vrátane cesty) je {realny_hod_vynos:.2f} {info_kraj['symbol']}/h "
                    f"(pod cieľom {min_vynos_v_mene:.0f} {info_kraj['symbol']}/h)."
                )
                if msg_vyn not in vynimky:
                    vynimky.append(msg_vyn)

            je_kriza = je_krizovy_text(f"{partner_nazov} {sluzba_typ}")
            chybajuce = [] if str(partner_nazov or "").strip() else ["cieľ / partner / región"]
            vyzaduje_schvalenie = (len(vynimky) > 0 or je_kriza) and not bool(vynimka_potvrdena)
            semafor = vyhodnot_zonu_semafora(
                chybajuce_udaje=chybajuce,
                je_kriza=je_kriza and not bool(vynimka_potvrdena),
                vyzaduje_vynimku=vyzaduje_schvalenie,
                vynimka_potvrdena=bool(vynimka_potvrdena),
                komplet_spracovane=not chybajuce and not vyzaduje_schvalenie,
            )

        return {
            "je_home_office": je_home_office,
            "je_hlavny_den": je_hlavny_den,
            "je_vikend": je_vikend,
            "krajina": kraj_kod,
            "mena": mena_vystupu,
            "symbol": info_kraj["symbol"],
            "naklady_km": naklady_km,
            "hodnota_casu_cesta": hodnota_casu_cesta,
            "priame_naklady_spolu": priame_naklady_spolu,
            "naklady_spolu": priame_naklady_spolu,
            "cisty_vynos": cisty_vynos,
            "realny_hod_vynos": realny_hod_vynos,
            "odporucany_doplatok": odporucany_doplatok,
            "orientacna_odmena_pravidla": naklady_pravidla.get("cena_sluzby", 0.0),
            "semafor": semafor,
            "vynimky": vynimky,
            "vyzaduje_schvalenie": vyzaduje_schvalenie,
            "chybajuce_udaje": chybajuce,
        }

    def _je_sprava_uz_v_dopytoch(self, msg_id: str, obsah: str) -> bool:
        with db_spojenie() as conn:
            cursor = conn.cursor()
            if msg_id:
                row = cursor.execute(
                    "SELECT 1 FROM dopyty WHERE poznamka LIKE ? LIMIT 1",
                    (f"%ID: {msg_id}%",),
                ).fetchone()
                if row:
                    return True
            if obsah:
                row = cursor.execute(
                    "SELECT 1 FROM dopyty WHERE sluzby = ? ORDER BY id DESC LIMIT 1",
                    (obsah,),
                ).fetchone()
                if row:
                    return True
            return False

    def uloz_nove_spravy_do_dopytov(
        self,
        imap_konfig: dict | None = None,
        len_neprecitane: bool = False,
        vynutit: bool = False,
    ) -> dict:
        if not self.vstup_brana or not hasattr(self.vstup_brana, "nacitaj_nove"):
            return {
                "ok": False,
                "msg": "Modul `moduly/vstup_brana.py` nie je dostupný.",
                "items": [],
                "ulozenych": 0,
                "preskocenych": 0,
            }

        try:
            items = self.vstup_brana.nacitaj_nove(
                imap_konfig=imap_konfig,
                len_neprecitane=len_neprecitane,
                zahrnut_sms=True,
                interval_hodin=self.INTERVAL_KONTROLY_HODIN,
                vynutit=vynutit,
            )
        except Exception as e:
            return {
                "ok": False,
                "msg": f"Chyba pri kontrole e-mailu/SMS: {type(e).__name__}: {e}",
                "items": [],
                "ulozenych": 0,
                "preskocenych": 0,
            }

        ulozenych = 0
        preskocenych = 0
        chyby_zapisu = 0

        for s in items or []:
            if not isinstance(s, dict):
                continue
            msg_id = str(s.get("id") or "").strip()
            kanal = str(s.get("kanal") or "email").strip()
            odosielatel = str(s.get("odosielatel") or "Klient / Inštitúcia").strip()
            predmet = str(s.get("predmet") or "").strip()
            text = str(s.get("text") or "").strip()
            cas_prijatia = str(s.get("cas_prijatia") or datetime.now().strftime("%Y-%m-%d %H:%M")).strip()

            obsah = f"{predmet}\n{text}".strip() if predmet and predmet not in text else (text or predmet or "Správa bez textu")
            if self._je_sprava_uz_v_dopytoch(msg_id, obsah):
                preskocenych += 1
                continue

            try:
                self.save_message_to_db(
                    {
                        "id": msg_id,
                        "kanal": kanal,
                        "odosielatel": odosielatel,
                        "cas_prijatia": cas_prijatia,
                        "text": obsah,
                    },
                    sluzby=obsah,
                    hodiny=6.0,
                    datum_akcie=cas_prijatia[:10],
                )
                ulozenych += 1
            except Exception as e:
                chyby_zapisu += 1
                self.last_io_error = f"Chyba zápisu správy do DB: {type(e).__name__}: {e}"

        status_txt = (
            self.vstup_brana.zostava_do_dalsiej_kontroly(self.INTERVAL_KONTROLY_HODIN)
            if hasattr(self.vstup_brana, "zostava_do_dalsiej_kontroly")
            else "Kontrola prebehla."
        )
        chyba_txt = f" | Chyby zápisu: {chyby_zapisu}" if chyby_zapisu else ""
        return {
            "ok": True,
            "msg": f"{status_txt} | Uložené do dopytov: {ulozenych} (duplicity: {preskocenych}){chyba_txt}",
            "items": items,
            "ulozenych": ulozenych,
            "preskocenych": preskocenych,
        }

    def run_2h_mail_sms_check(
        self,
        imap_konfig: dict | None = None,
        len_neprecitane: bool = False,
        vynutit: bool = False,
    ) -> dict:
        return self.uloz_nove_spravy_do_dopytov(
            imap_konfig=imap_konfig,
            len_neprecitane=len_neprecitane,
            vynutit=vynutit,
        )

    def save_message_to_db(
        self,
        sprava: dict,
        sluzby: str = "Dopyt z komunikácie",
        hodiny: float = 6.0,
        datum_akcie: str | None = None,
    ) -> int:
        odosielatel = str(sprava.get("odosielatel") or "Klient / Inštitúcia")[:120]
        text_spravy = str(sprava.get("text") or "")
        kontext = rozpoznej_kontext_lokality(f"{odosielatel} | {text_spravy}")
        krajina = kontext["krajina"]
        mena = kontext["mena"]
        km_tam = float(kontext["km_tam"] or 0.0)
        hod_val = max(0.0, _cislo(hodiny, 6.0))
        nakl = vypocitaj_naklady(krajina, sluzby, hod_val, km_tam, spatocna=False)
        celkova_suma = (
            nakl["celkom"]
            if nakl["celkom"] > 0
            else round(hod_val * HODINOVE_SADZBY[krajina]["Supervízia"], 2)
        )

        return vloz_dopyt(
            {
                "datum_vytvorenia": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "sluzby": sluzby,
                "hodiny": hod_val,
                "miesto": odosielatel,
                "krajina": krajina,
                "datum_akcie": (datum_akcie or datetime.now().strftime("%Y-%m-%d"))[:10],
                "stav": "VYJEDNÁVANIE",
                "mena": mena,
                "celkova_suma": celkova_suma,
                "km": km_tam,
                "poznamka": f"[{str(sprava.get('kanal') or 'správa').upper()} | ID: {sprava.get('id', '')} | Prijaté: {sprava.get('cas_prijatia', '')}] {text_spravy}",
            }
        )

    def query_dopyty_db(self, filter_stav: str | None = None, limit: int = 20) -> pd.DataFrame:
        with db_spojenie() as conn:
            if filter_stav and filter_stav != "VŠETKY":
                return pd.read_sql(
                    "SELECT id, datum_vytvorenia, sluzby, hodiny, miesto, krajina, datum_akcie, stav, mena, celkova_suma, km FROM dopyty WHERE stav = ? ORDER BY id DESC LIMIT ?",
                    conn,
                    params=(filter_stav, int(limit)),
                )
            return pd.read_sql(
                "SELECT id, datum_vytvorenia, sluzby, hodiny, miesto, krajina, datum_akcie, stav, mena, celkova_suma, km FROM dopyty ORDER BY id DESC LIMIT ?",
                conn,
                params=(int(limit),),
            )

    def nacitaj_dopyt_podla_id(self, dopyt_id: int) -> dict[str, Any]:
        if dopyt_id is None or int(dopyt_id) <= 0:
            return {}
        with db_spojenie() as conn:
            df = pd.read_sql(
                "SELECT id, datum_vytvorenia, sluzby, hodiny, miesto, krajina, datum_akcie, stav, mena, celkova_suma, km, poznamka FROM dopyty WHERE id = ? LIMIT 1",
                conn,
                params=(int(dopyt_id),),
            )
            if not df.empty:
                return df.iloc[0].to_dict()
        return {}

    def nacitaj_prehladove_metriky(self) -> dict[str, Any]:
        pocet_vsetky = 0
        pocet_schvalene = 0
        obrat_sr = 0.0
        obrat_cr = 0.0
        with db_spojenie() as conn:
            df_m = pd.read_sql("SELECT stav, mena, celkova_suma FROM dopyty", conn)
            if not df_m.empty:
                pocet_vsetky = int(df_m.shape[0])
                pocet_schvalene = int(df_m["stav"].apply(je_schvaleny_stav).sum())
                obrat_sr = float(df_m.loc[df_m["mena"].astype(str).str.upper() == "EUR", "celkova_suma"].fillna(0).sum())
                obrat_cr = float(
                    df_m.loc[df_m["mena"].astype(str).str.upper().isin(["CZK", "KČ", "KC"]), "celkova_suma"].fillna(0).sum()
                )
        return {
            "pocet_vsetky": pocet_vsetky,
            "pocet_schvalene": pocet_schvalene,
            "obrat_sr": obrat_sr,
            "obrat_cr": obrat_cr,
        }

    def update_dopyt_stav_db(self, dopyt_id: int, novy_stav: str) -> bool:
        if dopyt_id is None or int(dopyt_id) <= 0:
            return False
        with db_spojenie() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE dopyty SET stav = ? WHERE id = ?", (str(novy_stav), int(dopyt_id)))
            conn.commit()
            return cursor.rowcount > 0

    def delete_dopyt_db(self, dopyt_id: int) -> bool:
        if dopyt_id is None or int(dopyt_id) <= 0:
            return False
        with db_spojenie() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM dopyty WHERE id = ?", (int(dopyt_id),))
            conn.commit()
            return cursor.rowcount > 0

    def _build_null_id_where(self, datum_vytvorenia: str, miesto: str, datum_akcie: str) -> tuple[str, list]:
        clauses = ["id IS NULL"]
        params: list[Any] = []
        if datum_vytvorenia:
            clauses.append("COALESCE(CAST(datum_vytvorenia AS TEXT), '') = ?")
            params.append(str(datum_vytvorenia))
        if miesto:
            clauses.append("COALESCE(CAST(miesto AS TEXT), '') = ?")
            params.append(str(miesto))
        if datum_akcie:
            clauses.append("COALESCE(CAST(datum_akcie AS TEXT), '') = ?")
            params.append(str(datum_akcie))
        return " AND ".join(clauses), params

    def update_dopyt_stav_null_id(self, datum_vytvorenia: str, miesto: str, datum_akcie: str, novy_stav: str) -> int:
        where_sql, params = self._build_null_id_where(datum_vytvorenia, miesto, datum_akcie)
        with db_spojenie() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE dopyty SET stav = ? WHERE {where_sql}", [str(novy_stav)] + params)
            conn.commit()
            return int(cursor.rowcount or 0)

    def delete_dopyt_null_id(self, datum_vytvorenia: str, miesto: str, datum_akcie: str) -> int:
        where_sql, params = self._build_null_id_where(datum_vytvorenia, miesto, datum_akcie)
        with db_spojenie() as conn:
            cursor = conn.cursor()
            cursor.execute(f"DELETE FROM dopyty WHERE {where_sql}", params)
            conn.commit()
            return int(cursor.rowcount or 0)

    def repair_null_ids_db(self) -> int:
        with db_spojenie() as conn:
            cursor = conn.cursor()
            max_id_row = cursor.execute(
                "SELECT COALESCE(MAX(id), 0) FROM dopyty WHERE id IS NOT NULL AND id > 0"
            ).fetchone()
            next_id = int(max_id_row[0] or 0) + 1
            null_rows = cursor.execute("SELECT rowid FROM dopyty WHERE id IS NULL ORDER BY rowid ASC").fetchall()
            repaired = 0
            for (rid,) in null_rows:
                cursor.execute("UPDATE dopyty SET id = ? WHERE rowid = ? AND id IS NULL", (next_id, rid))
                if cursor.rowcount > 0:
                    next_id += 1
                    repaired += 1
            conn.commit()
            return repaired


EtienNeurosystemConductor = EtienNeurosytemConductor
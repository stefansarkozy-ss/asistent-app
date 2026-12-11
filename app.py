# ==========================================
# app.py - ETIEN AI DIRIGENT (2026)
# Hlavný riadiaci mozog praxe (Human-in-the-Loop)
# ==========================================

from __future__ import annotations

import importlib
import inspect
import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
import streamlit as st

from databaze import get_connection, init_all_tables, vloz_dopyt
from pravidla import (
    HODINOVE_SADZBY,
    KURZ_EUR_CZK,
    LEGISLATIVA,
    MAX_DENNY_LIMIT_HODIN,
    _cislo,
    ako_datum,
    je_krizovy_text,
    kod_krajiny,
    navrhni_zretazenie_trasy,
    peniaze,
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

# 1. KONFIGURÁCIA STRÁNKY
st.set_page_config(
    page_title="Etien AI Dirigent | Autonómny Sprievodca Praxe",
    page_icon="🧠",
    layout="wide",
    initial_sidebar_state="expanded",
)

# 2. NEURONÁLNY VIP DIZAJN (Glassmorphism & Cyber-Dark)
st.markdown(
    """
    <style>
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #050811 0%, #0f172a 100%);
        border-right: 1px solid rgba(56, 189, 248, 0.2);
    }
    [data-testid="stSidebar"] * {
        color: #f8fafc !important;
    }
    .neuro-banner {
        background: linear-gradient(135deg, #090d16 0%, #1e1b4b 50%, #0369a1 100%);
        padding: 2rem;
        border-radius: 16px;
        color: #ffffff;
        margin-bottom: 1.5rem;
        border: 1px solid rgba(56, 189, 248, 0.4);
        box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.5);
    }
    .neuro-card {
        background: rgba(30, 41, 59, 0.75);
        backdrop-filter: blur(12px);
        border: 1px solid rgba(255, 255, 255, 0.1);
        padding: 1.4rem;
        border-radius: 12px;
        margin-bottom: 1.2rem;
        color: #f8fafc;
        box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.2);
    }
    .prediction-card {
        background: #f8fafc;
        border-left: 5px solid #0284c7;
        padding: 1.1rem;
        border-radius: 10px;
        margin-bottom: 0.9rem;
        color: #0f172a;
    }
    .alert-card {
        background: #fef2f2;
        border-left: 5px solid #dc2626;
        padding: 1.1rem;
        border-radius: 10px;
        margin-bottom: 0.9rem;
        color: #7f1d1d;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

init_all_tables()


@contextmanager
def _db_spojenie():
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


dopyty_modul, _err_dopyty = bezpecne_nacitaj_modul("moduly.dopyty_modul")
vyjazd_modul, _err_vyjazd = bezpecne_nacitaj_modul("moduly.vyjazd_modul")
fakturacia_modul, _err_fakt = bezpecne_nacitaj_modul("moduly.fakturacia_modul")
gcal_sync_modul, _err_gcal = bezpecne_nacitaj_modul("moduly.gcal_sync_modul")

MODULY_OK = all(m is not None for m in (dopyty_modul, vyjazd_modul, fakturacia_modul))
IMPORT_ERROR_MSG = "; ".join(x for x in (_err_dopyty, _err_vyjazd, _err_fakt) if x)


def prehraj_zvuk_vynimky(zapnute: bool) -> None:
    """Selektívny pokojný tón (Low Arousal) výhradne pri výnimke alebo kríze."""
    if not zapnute:
        return
    st.components.v1.html(
        """
        <script>
        try {
            const ctx = new (window.AudioContext || window.webkitAudioContext)();
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = 'sine';
            osc.frequency.setValueAtTime(528, ctx.currentTime);
            gain.gain.setValueAtTime(0.05, ctx.currentTime);
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.28);
        } catch (e) {}
        </script>
        """,
        height=0,
    )


class EtienNeurosytemConductor:
    """
    Hlavný dirigent pre Etien AI:
    - Riadi tok dát, lieči anomálie a optimalizuje vyťaženie.
    - Rešpektuje PO/PIA Home Office, UT-ŠT hlavný pracovný čas (min 4h, max 10h, ideál 5-8h)
      a víkendy vyhradené len pre vzdelávanie alebo supervíziu.
    - Oceňuje čas na ceste, započítava ubytovanie, navrhuje spájanie výjazdov/služieb
      a učí sa návrh ciest a služieb podľa partnera (SR/ČR).
    - Pri výnimkách necháva posledné slovo na vás (Human-in-the-Loop).
    """

    MESACNY_CIEL_EUR = 5000.0
    TYZDENNY_CIEL_EUR = 1250.0
    DENNY_CIEL_EUR = 400.0
    HOME_OFFICE_DNI = (0, 4)   # Pondelok (0), Piatok (4)
    HLAVNE_DNI = (1, 2, 3)     # Utorok (1), Streda (2), Štvrtok (3)
    VIKEND_DNI = (5, 6)        # Sobota (5), Nedeľa (6)
    INTERVAL_KONTROLY_HODIN = 2.0

    def __init__(self) -> None:
        self.validator = EtienAsistentValidator()
        self.vstup_brana, self.vstup_brana_err = bezpecne_nacitaj_modul("moduly.vstup_brana")
        self.gcal_modul, self.gcal_modul_err = gcal_sync_modul, _err_gcal
        self.partner_memory = self._nacitaj_partner_pamet()

    def _nacitaj_partner_pamet(self) -> dict:
        if os.path.exists(PARTNER_MEMORY_FILE):
            try:
                with open(PARTNER_MEMORY_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception:
                pass
        return {}

    def _uloz_partner_pamet(self) -> None:
        try:
            os.makedirs(ARCHIVE_DIR, exist_ok=True)
            with open(PARTNER_MEMORY_FILE, "w", encoding="utf-8") as f:
                json.dump(self.partner_memory, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def zapis_rozhodnutie_dirigenta(self, typ_udalosti: str, detail: dict) -> None:
        """Uloží rozhodnutie alebo výnimku do archívu pre spätnú kontrolu."""
        try:
            os.makedirs(ARCHIVE_DIR, exist_ok=True)
            zaznamy = []
            if os.path.exists(CONDUCTOR_LOG_FILE):
                with open(CONDUCTOR_LOG_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, list):
                        zaznamy = loaded
            zaznamy.append(
                {
                    "cas": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "typ": typ_udalosti,
                    "detail": detail,
                }
            )
            with open(CONDUCTOR_LOG_FILE, "w", encoding="utf-8") as f:
                json.dump(zaznamy[-200:], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def bezpecny_audit_plynulosti(self) -> dict:
        if hasattr(self.validator, "audit_systemovej_plynulosti"):
            try:
                res = self.validator.audit_systemovej_plynulosti()
                if isinstance(res, dict):
                    return res
            except Exception:
                pass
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
            except Exception:
                pass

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

        with _db_spojenie() as conn:
            try:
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
            except Exception:
                pass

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

        with _db_spojenie() as conn:
            try:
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
            except Exception:
                pass

        zretaz = navrhni_zretazenie_trasy(dalsie_miesta)
        if zretaz.get("da_sa_zretazit") and zretaz.get("poznamka"):
            navrhy.append(str(zretaz["poznamka"]))

        return list(dict.fromkeys(navrhy))

    def self_heal_and_optimize(self) -> dict:
        fixes_report = {"invoices_fixed": 0, "status": "OPTIMAL"}
        with _db_spojenie() as conn:
            try:
                cursor = conn.cursor()

                missing = pd.read_sql(
                    """
                    SELECT d.* FROM dopyty d
                    LEFT JOIN vnutorne_faktury f ON d.id = f.dopyt_id
                    WHERE (d.stav LIKE '%SCHVÁLENÉ%' OR d.stav LIKE '%SCHVALENE%') AND f.id IS NULL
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
                    poznamka_v = str(r.get("poznamka") or "").strip() or "Autonómne zosynchronizované Etien AI."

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
                fixes_report["status"] = f"CHYBA: {str(e)}"

        return fixes_report

    def get_period_stats(self, start_date_str: str, end_date_str: str) -> dict:
        stats = {"hodiny": 0.0, "sluzby": 0, "eur": 0.0, "czk": 0.0, "km": 0.0}
        with _db_spojenie() as conn:
            try:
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

                    eur_df = df[df["mena"] == "EUR"]
                    czk_df = df[df["mena"] == "CZK"]
                    stats["eur"] = float(eur_df["celkova_suma"].fillna(0).sum())
                    stats["czk"] = float(czk_df["celkova_suma"].fillna(0).sum())
            except Exception:
                pass
        return stats

    def comprehensive_psychohygiene_audit(self) -> dict:
        report: dict[str, Any] = {}
        try:
            today = datetime.now().date()

            w_start = today.strftime("%Y-%m-%d")
            w_end = (today + timedelta(days=7)).strftime("%Y-%m-%d")
            w_stats = self.get_period_stats(w_start, w_end)
            report["weekly"] = {**w_stats, "limit": 32.0, "status": "PRETÍŽENIE" if w_stats["hodiny"] > 32.0 else "V NORME"}

            m_start = today.replace(day=1).strftime("%Y-%m-%d")
            if today.month == 12:
                m_end = today.replace(year=today.year + 1, month=1, day=1).strftime("%Y-%m-%d")
            else:
                m_end = today.replace(month=today.month + 1, day=1).strftime("%Y-%m-%d")
            m_stats = self.get_period_stats(m_start, m_end)
            report["monthly"] = {
                **m_stats,
                "limit": 120.0,
                "status": "VYSOKÉ NASADENIE" if m_stats["hodiny"] > 100.0 else "VYVÁŽENÉ",
            }

            q_num = (today.month - 1) // 3 + 1
            q_start_month = 3 * (q_num - 1) + 1
            q_start = today.replace(month=q_start_month, day=1).strftime("%Y-%m-%d")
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
                "evaluácia": "Povinný polročný reštart a audit. Odporúča sa 14-dňový útlm a čerpanie Home Office.",
            }

            y_start = f"{today.year}-01-01"
            y_end = f"{today.year}-12-31"
            y_stats = self.get_period_stats(y_start, y_end)
            report["yearly"] = {**y_stats, "rok": today.year, "strategia": "Konsolidácia pozície lídra v SR a ČR."}

        except Exception as e:
            report["error"] = str(e)
        return report

    def scan_anomalies(self) -> list:
        anomalies = []
        with _db_spojenie() as conn:
            try:
                missing = pd.read_sql(
                    """
                    SELECT d.id, d.miesto, d.datum_akcie, d.celkova_suma, d.mena 
                    FROM dopyty d
                    LEFT JOIN vnutorne_faktury f ON d.id = f.dopyt_id
                    WHERE (d.stav LIKE '%SCHVÁLENÉ%' OR d.stav LIKE '%SCHVALENE%') AND f.id IS NULL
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
            except Exception:
                pass
        return anomalies

    def predict_needs(self) -> list:
        predictions = []
        with _db_spojenie() as conn:
            try:
                df_hist = pd.read_sql(
                    """
                    SELECT miesto, MAX(datum_akcie) as pos, AVG(hodiny) as h, AVG(celkova_suma) as s, mena
                    FROM dopyty WHERE miesto IS NOT NULL AND miesto != '' GROUP BY miesto
                    """,
                    conn,
                )
                today = datetime.now().date()
                for _, row in df_hist.iterrows():
                    if row.get("pos"):
                        try:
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
                        except Exception:
                            pass
            except Exception:
                pass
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
        except Exception:
            pass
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
    ) -> dict:
        """
        Vyhodnotí režim dňa, pravidlá z pravidla.py, ocenenie času na ceste,
        náklady na km + ubytovanie, semafor a prípadné výnimky.
        """
        dt_val = ako_datum(datum_str) or datetime.now().date()
        den_tyzdna = dt_val.weekday()
        kraj_kod = kod_krajiny(krajina or partner_nazov or sluzba_typ)
        info_kraj = LEGISLATIVA.get(kraj_kod, LEGISLATIVA["SR"])

        je_home_office = den_tyzdna in self.HOME_OFFICE_DNI
        je_hlavny_den = den_tyzdna in self.HLAVNE_DNI
        je_vikend = den_tyzdna in self.VIKEND_DNI

        km_val = max(0.0, _cislo(km, 0.0))
        ubyt_val = max(0.0, _cislo(ubytovanie_eur, 0.0))
        hod_sl = max(0.0, _cislo(hodiny_sluzba, 0.0))
        hod_cs = max(0.0, _cislo(hodiny_cesta, 0.0))
        suma_val = max(0.0, _cislo(suma_eur, 0.0))

        naklady_pravidla = vypocitaj_naklady(
            krajina=kraj_kod,
            sluzba=sluzba_typ or "Supervízia",
            hodiny_sluzby=hod_sl,
            km_tam=km_val,
            spatocna=False,
        )
        nahrada_km = _cislo(info_kraj.get("nahrada_za_km"), 0.313)
        sadzba_cesta = _cislo(sadzba_cesta_eur, _cislo(info_kraj.get("sadzba_cesta_hod"), 25.0))
        min_vynos = _cislo(min_hod_vynos, _cislo(HODINOVE_SADZBY[kraj_kod].get(sluzba_typ), 55.0))

        naklady_km = round(km_val * nahrada_km, 2)
        hodnota_casu_cesta = round(hod_cs * sadzba_cesta, 2)
        naklady_spolu = round(naklady_km + ubyt_val, 2)
        spolu_hodiny = max(hod_sl + hod_cs, 0.5)
        cisty_vynos = round(suma_val - naklady_spolu, 2)
        realny_hod_vynos = round(cisty_vynos / spolu_hodiny, 2)
        odporucany_doplatok = round(max(0.0, (min_vynos * spolu_hodiny) - cisty_vynos), 2)

        vynimky: list[str] = []
        harm = vyhodnot_harmonogram(dt_val, hod_sl, sluzba_typ, km_tam=km_val)
        for v in harm.get("varovania") or []:
            if str(v) not in vynimky:
                vynimky.append(str(v))

        if je_home_office and (km_val > 0 or ubyt_val > 0):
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
        if suma_val > 0 and realny_hod_vynos < min_vynos:
            msg_vyn = (
                f"Čistý hodinový výnos (po km a ubytovaní, vrátane cesty) je {realny_hod_vynos:.2f} {info_kraj['symbol']}/h "
                f"(pod cieľom {min_vynos:.0f} {info_kraj['symbol']}/h)."
            )
            if msg_vyn not in vynimky:
                vynimky.append(msg_vyn)

        val_audit = self._volaj_validator_audit(
            surovy_text=f"{partner_nazov} {sluzba_typ}".strip(),
            hodiny=hod_sl,
            dt_val=dt_val,
            sluzba_typ=sluzba_typ or "Supervízia",
            krajina=kraj_kod,
            hodiny_cesta=hod_cs,
            km=km_val,
            ubytovanie_eur=ubyt_val,
            suma_eur=suma_val,
            min_hod_vynos=min_vynos,
            sadzba_cesta_eur=sadzba_cesta,
            vynimka_potvrdena=vynimka_potvrdena,
            partner_nazov=partner_nazov,
        )
        if val_audit:
            for w in val_audit.get("warnings") or []:
                w_str = str(w)
                if w_str and w_str not in vynimky:
                    vynimky.append(w_str)

        je_kriza = je_krizovy_text(f"{partner_nazov} {sluzba_typ}")
        vyzaduje_schvalenie = len(vynimky) > 0 or je_kriza or bool((val_audit or {}).get("requires_override"))
        chybajuce = [] if str(partner_nazov or "").strip() else ["cieľ / partner / región"]
        semafor = vyhodnot_zonu_semafora(
            chybajuce_udaje=chybajuce,
            je_kriza=je_kriza,
            vyzaduje_vynimku=vyzaduje_schvalenie,
            vynimka_potvrdena=bool(vynimka_potvrdena),
            komplet_spracovane=not chybajuce and (not vyzaduje_schvalenie or bool(vynimka_potvrdena)),
        )

        return {
            "je_home_office": je_home_office,
            "je_hlavny_den": je_hlavny_den,
            "je_vikend": je_vikend,
            "krajina": kraj_kod,
            "mena": info_kraj["mena"],
            "symbol": info_kraj["symbol"],
            "naklady_km": naklady_km,
            "hodnota_casu_cesta": hodnota_casu_cesta,
            "naklady_spolu": naklady_spolu,
            "cisty_vynos": cisty_vynos,
            "realny_hod_vynos": realny_hod_vynos,
            "odporucany_doplatok": odporucany_doplatok,
            "orientacna_odmena_pravidla": naklady_pravidla.get("cena_sluzby", 0.0),
            "semafor": semafor,
            "vynimky": vynimky,
            "vyzaduje_schvalenie": vyzaduje_schvalenie,
        }

    def _je_sprava_uz_v_dopytoch(self, msg_id: str, obsah: str) -> bool:
        """Zabráni opätovnému uloženiu tej istej správy z e-mailu alebo SMS do tabuľky dopyty."""
        with _db_spojenie() as conn:
            try:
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
            except Exception:
                return False

    def uloz_nove_spravy_do_dopytov(
        self,
        imap_konfig: dict | None = None,
        len_neprecitane: bool = False,
        vynutit: bool = False,
    ) -> dict:
        """Načíta nové správy z IMAP/SMS cez vstup_brana a automaticky ich uloží do dopyty."""
        if not self.vstup_brana or not hasattr(self.vstup_brana, "nacitaj_nove"):
            return {
                "ok": False,
                "msg": "Modul `moduly/vstup_brana.py` nie je dostupný (zostáva v bezpečnom režime).",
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
                "msg": f"Chyba pri kontrole e-mailu/SMS: {e}",
                "items": [],
                "ulozenych": 0,
                "preskocenych": 0,
            }

        ulozenych = 0
        preskocenych = 0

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
            except Exception:
                pass

        status_txt = (
            self.vstup_brana.zostava_do_dalsiej_kontroly(self.INTERVAL_KONTROLY_HODIN)
            if hasattr(self.vstup_brana, "zostava_do_dalsiej_kontroly")
            else "Kontrola prebehla."
        )
        return {
            "ok": True,
            "msg": f"{status_txt} | Automaticky uložené do dopytov: {ulozenych} (preskočené duplicity: {preskocenych})",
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
        """Kontroluje reálne e-maily a SMS každé 2 hodiny a automaticky ich ukladá do dopyty."""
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
        """Samostatný databázový dopyt: zapíše správu z e-mailu/SMS do tabuľky `dopyty`."""
        odosielatel = str(sprava.get("odosielatel") or "Klient / Inštitúcia")[:120]
        text_spravy = str(sprava.get("text") or "")
        kontext = rozpoznej_kontext_lokality(f"{odosielatel} | {text_spravy}")
        krajina = kontext["krajina"]
        mena = kontext["mena"]
        km_tam = float(kontext["km_tam"] or 0.0)
        hod_val = max(0.0, _cislo(hodiny, 6.0))
        nakl = vypocitaj_naklady(krajina, sluzby, hod_val, km_tam, spatocna=False)
        celkova_suma = nakl["celkom"] if nakl["celkom"] > 0 else round(hod_val * HODINOVE_SADZBY[krajina]["Supervízia"], 2)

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
        """Samostatný databázový dopyt na čítanie záznamov z tabuľky `dopyty`."""
        with _db_spojenie() as conn:
            try:
                if filter_stav and filter_stav != "VŠETKY":
                    df = pd.read_sql(
                        "SELECT id, datum_vytvorenia, sluzby, hodiny, miesto, krajina, datum_akcie, stav, mena, celkova_suma, km FROM dopyty WHERE stav = ? ORDER BY id DESC LIMIT ?",
                        conn,
                        params=(filter_stav, int(limit)),
                    )
                else:
                    df = pd.read_sql(
                        "SELECT id, datum_vytvorenia, sluzby, hodiny, miesto, krajina, datum_akcie, stav, mena, celkova_suma, km FROM dopyty ORDER BY id DESC LIMIT ?",
                        conn,
                        params=(int(limit),),
                    )
                return df
            except Exception:
                return pd.DataFrame()

    def update_dopyt_stav_db(self, dopyt_id: int, novy_stav: str) -> bool:
        """Aktualizuje stav dopytu podľa ID (napr. SCHVÁLENÉ, VYJEDNÁVANIE, ZAMIETNUTÉ, FAKTUROVANÉ)."""
        if dopyt_id is None or int(dopyt_id) <= 0:
            return False
        with _db_spojenie() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("UPDATE dopyty SET stav = ? WHERE id = ?", (str(novy_stav), int(dopyt_id)))
                conn.commit()
                return cursor.rowcount > 0
            except Exception:
                return False

    def delete_dopyt_db(self, dopyt_id: int) -> bool:
        """Vymaže dopyt podľa ID."""
        if dopyt_id is None or int(dopyt_id) <= 0:
            return False
        with _db_spojenie() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM dopyty WHERE id = ?", (int(dopyt_id),))
                conn.commit()
                return cursor.rowcount > 0
            except Exception:
                return False

    def _build_null_id_where(self, datum_vytvorenia: str, miesto: str, datum_akcie: str) -> tuple[str, list]:
        """Vytvorí bezpečnú podmienku pre riadky, ktoré majú id IS NULL."""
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
        """Aktualizuje stav riadkov s id IS NULL zhodujúcich sa podľa kľúčových údajov."""
        where_sql, params = self._build_null_id_where(datum_vytvorenia, miesto, datum_akcie)
        with _db_spojenie() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute(f"UPDATE dopyty SET stav = ? WHERE {where_sql}", [str(novy_stav)] + params)
                conn.commit()
                return int(cursor.rowcount or 0)
            except Exception:
                return 0

    def delete_dopyt_null_id(self, datum_vytvorenia: str, miesto: str, datum_akcie: str) -> int:
        """Vymaže riadky s id IS NULL zhodujúce sa podľa kľúčových údajov."""
        where_sql, params = self._build_null_id_where(datum_vytvorenia, miesto, datum_akcie)
        with _db_spojenie() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute(f"DELETE FROM dopyty WHERE {where_sql}", params)
                conn.commit()
                return int(cursor.rowcount or 0)
            except Exception:
                return 0

    def repair_null_ids_db(self) -> int:
        """Priradí chýbajúce kladné číselné ID všetkým riadkom v tabuľke dopyty, kde je id IS NULL."""
        with _db_spojenie() as conn:
            try:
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
            except Exception:
                return 0

    def update_dopyt_stav_by_rowid_null_id(self, rowid: int, novy_stav: str) -> bool:
        """Bezpečne aktualizuje stav konkrétneho riadku s id IS NULL podľa rowid."""
        if rowid is None or int(rowid) <= 0:
            return False
        with _db_spojenie() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("UPDATE dopyty SET stav = ? WHERE rowid = ? AND id IS NULL", (str(novy_stav), int(rowid)))
                conn.commit()
                return cursor.rowcount > 0
            except Exception:
                return False

    def delete_dopyt_by_rowid_null_id(self, rowid: int) -> bool:
        """Bezpečne vymaže konkrétny riadok s id IS NULL podľa rowid."""
        if rowid is None or int(rowid) <= 0:
            return False
        with _db_spojenie() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM dopyty WHERE rowid = ? AND id IS NULL", (int(rowid),))
                conn.commit()
                return cursor.rowcount > 0
            except Exception:
                return False


@st.cache_resource
def get_etien_conductor() -> EtienNeurosytemConductor:
    return EtienNeurosytemConductor()


@st.cache_data(ttl=60, show_spinner=False)
def nacitaj_dirigent_snimku(_conductor: EtienNeurosytemConductor, cache_token: int = 0) -> dict:
    return {
        "psych_report": _conductor.comprehensive_psychohygiene_audit(),
        "anomalies": _conductor.scan_anomalies(),
        "predictions": _conductor.predict_needs(),
        "watchdog": _conductor.bezpecny_audit_plynulosti(),
    }


def osviez_dirigent_cache() -> None:
    nacitaj_dirigent_snimku.clear()
    st.session_state["dirigent_cache_token"] = int(st.session_state.get("dirigent_cache_token", 0)) + 1


# Inicializácia Etien AI dirigenta
neuro = get_etien_conductor()
neuro_fixes = neuro.self_heal_and_optimize()
if neuro_fixes.get("invoices_fixed", 0) > 0:
    nacitaj_dirigent_snimku.clear()
_snimka = nacitaj_dirigent_snimku(neuro, int(st.session_state.get("dirigent_cache_token", 0)))
psych_report = _snimka["psych_report"]
anomalies = _snimka["anomalies"]
predictions = _snimka["predictions"]
watchdog = _snimka["watchdog"]

# ==========================================
# NEURONÁLNY BOČNÝ PANEL
# ==========================================
st.sidebar.markdown("## 🧠 ETIEN AI DIRIGENT")
st.sidebar.caption("PO & PIA Home Office • UT–ŠT Hlavný čas • Víkend: Vzdelávanie/Supervízia")
st.sidebar.markdown("---")

if st.sidebar.button("🏠 Domov (Veliteľský mostík)", use_container_width=True, type="primary"):
    st.rerun()

st.sidebar.markdown("---")

if neuro_fixes["invoices_fixed"] > 0:
    st.sidebar.success(f"🧬 Etien-Sync: Opravených {neuro_fixes['invoices_fixed']} relácií.")
elif watchdog.get("system_healthy") and not anomalies:
    st.sidebar.success("🟢 Etien-Stav: 100% Homeostáza")
else:
    st.sidebar.warning(f"🟠 Anomálie: {len(anomalies)} na vyriešenie")

w_status = psych_report.get("weekly", {})
if w_status.get("status") == "PRETÍŽENIE":
    st.sidebar.error(f"🚨 Psychohygiena (Týždeň): {_cislo(w_status.get('hodiny'), 0.0):g}h / 32h!")
else:
    st.sidebar.info(f"🧘 Týždenná záťaž: {_cislo(w_status.get('hodiny'), 0.0):g}h / 32h")

zvuk_vynimky = st.sidebar.checkbox("🔊 Zvuk iba pri výnimkách / kríze", value=True)
st.sidebar.caption("🟢 vstup_brana aktívna" if neuro.vstup_brana else "🟡 vstup_brana čaká")
st.sidebar.caption("🟢 gcal_sync aktívny" if neuro.gcal_modul else "🟡 gcal_sync čaká")

st.sidebar.markdown("---")

menu_moznosti = [
    "⚡ Veliteľský mostík (Dashboard)",
    "🧬 Štatistický & Psychohygienický Radar",
    "📥 Sondár (Inteligentný záchyt)",
    "🚗 Dispečer (Trasy & SR/ČR)",
    "💶 Financmajster (Ekonomika)",
]
if neuro.gcal_modul is not None and hasattr(neuro.gcal_modul, "render"):
    menu_moznosti.append("🗓️ Google Kalendár")

menu = st.sidebar.radio("Neuronálna navigácia:", menu_moznosti)

st.sidebar.markdown("---")
if st.sidebar.button("⚡ Vynútiť samo-opravu systému", use_container_width=True):
    res = neuro.self_heal_and_optimize()
    osviez_dirigent_cache()
    st.sidebar.success(f"Repozitár prečistený. Opravené: {res['invoices_fixed']}")
    st.rerun()

if not MODULY_OK:
    st.error(f"Kritická chyba modulov: {IMPORT_ERROR_MSG}")
    st.stop()

# ==========================================
# HLAVNÝ OBSAH PODĽA VÝBERU
# ==========================================
if "Veliteľský mostík" in menu:
    st.markdown(
        """
        <div class="neuro-banner">
            <h1 style="color: #ffffff !important; margin: 0; font-size: 2.3rem;">🧠 Etien AI – Veliteľský Mostík</h1>
            <p style="color: #93c5fd !important; margin-top: 0.5rem; font-size: 1.1rem;">
                Cieľ ~5 000 €/mes. (~1 250 €/týždeň, ~400 €/deň) • PO & PIA Home Office • UT–ŠT 4–10h (ideál 5–8h) • Víkend: len vzdelávanie/supervízia • Čas na ceste, ubytovanie, spájanie výjazdov a učenie podľa partnera.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("📬 Reálny E-mail & SMS vstup (kontrola každé 2 hodiny) + Databázový dopyt", expanded=False):
        if neuro.vstup_brana and hasattr(neuro.vstup_brana, "zostava_do_dalsiej_kontroly"):
            st.caption(neuro.vstup_brana.zostava_do_dalsiej_kontroly(neuro.INTERVAL_KONTROLY_HODIN))

        im1, im2, im3, im4 = st.columns(4)
        imap_server = im1.text_input("IMAP server", value=os.environ.get("ETIEN_IMAP_SERVER", ""))
        imap_email = im2.text_input("E-mailová adresa", value=os.environ.get("ETIEN_IMAP_EMAIL", ""))
        imap_pass = im3.text_input("Heslo / App heslo", value=os.environ.get("ETIEN_IMAP_PASS", ""), type="password")
        len_neprec = im4.checkbox("Len neprečítané", value=False)

        auto_2h = st.checkbox("⏱️ Automaticky spúšťať kontrolu každé 2 hodiny", value=False)
        if auto_2h:
            st.components.v1.html(
                """
                <script>
                setTimeout(function() {
                    window.parent.location.reload();
                }, 7200000);
                </script>
                """,
                height=0,
            )

        b_col1, b_col2 = st.columns(2)
        imap_cfg = (
            {
                "imap_server": imap_server.strip(),
                "email_adresa": imap_email.strip(),
                "heslo": imap_pass,
                "imap_port": 993,
                "priecinok": "INBOX",
                "limit": 25,
            }
            if (imap_server.strip() and imap_email.strip() and imap_pass)
            else None
        )

        if b_col1.button("🕒 Kontrola podľa 2h intervalu", use_container_width=True):
            st.session_state["mail_sms_result"] = neuro.run_2h_mail_sms_check(
                imap_konfig=imap_cfg,
                len_neprecitane=len_neprec,
                vynutit=False,
            )
        if b_col2.button("🔄 Skontrolovať e-maily & SMS hneď", type="primary", use_container_width=True):
            st.session_state["mail_sms_result"] = neuro.run_2h_mail_sms_check(
                imap_konfig=imap_cfg,
                len_neprecitane=len_neprec,
                vynutit=True,
            )

        res_mail = st.session_state.get("mail_sms_result")
        if isinstance(res_mail, dict):
            if res_mail.get("ok"):
                st.info(res_mail.get("msg") or "Kontrola prebehla.")
            else:
                st.warning(res_mail.get("msg") or "Kontrola neprebehla.")

            items = res_mail.get("items") or []
            if items:
                any_sound = any(bool(it.get("zvuk")) for it in items if isinstance(it, dict))
                prehraj_zvuk_vynimky(zvuk_vynimky and any_sound)
                for idx, it in enumerate(items):
                    if not isinstance(it, dict):
                        continue
                    with st.container():
                        st.markdown(
                            f"**[{str(it.get('kanal') or 'správa').upper()}]** {it.get('odosielatel') or 'Neznámy'} ({it.get('cas_prijatia') or ''})"
                        )
                        st.text(str(it.get("text") or ""))
                        if st.button("💾 Uložiť do dopytov", key=f"save_msg_{idx}_{it.get('id', idx)}"):
                            novy_id = neuro.save_message_to_db(it)
                            osviez_dirigent_cache()
                            st.success(f"Správa uložená ako dopyt #{novy_id}.")

    # Databázový dopyt (čítanie z tabuľky dopyty)
    with st.expander("🗄️ Rýchly databázový dopyt (tabuľka dopyty)", expanded=False):
        q1, q2 = st.columns([2, 1])
        stav_filter = q1.selectbox(
            "Filter stavu",
            ["VŠETKY", "VYJEDNÁVANIE", "SCHVÁLENÉ", "SCHVÁLENÉ (VÝNIMKA)"],
            key="q_stav_select",
        )
        limit_rows = q2.number_input("Počet riadkov", min_value=5, max_value=200, value=20, step=5, key="q_limit_num")
        if st.button("🔍 Načítať záznamy z DB", key="btn_query_db"):
            st.session_state["db_query_df"] = neuro.query_dopyty_db(filter_stav=stav_filter, limit=int(limit_rows))
        df_q = st.session_state.get("db_query_df")
        if isinstance(df_q, pd.DataFrame) and not df_q.empty:
            st.dataframe(df_q, use_container_width=True, hide_index=True)

            valid_ids = []
            if "id" in df_q.columns:
                for val in df_q["id"].dropna().tolist():
                    try:
                        iv = int(val)
                        if iv > 0 and iv not in valid_ids:
                            valid_ids.append(iv)
                    except Exception:
                        pass

            if valid_ids:
                st.markdown("**Spracovanie / vymazanie vybraného dopytu (podľa ID):**")
                ac1, ac2, ac3, ac4 = st.columns([1, 2, 1, 1])
                vybrane_id = ac1.selectbox("ID dopytu", valid_ids, key="act_dopyt_id")
                novy_stav = ac2.selectbox(
                    "Nový stav",
                    ["SCHVÁLENÉ", "VYJEDNÁVANIE", "FAKTUROVANÉ", "ZAMIETNUTÉ"],
                    key="act_dopyt_stav",
                )
                if ac3.button("✅ Spracovať", key="btn_spracovat_dopyt"):
                    if neuro.update_dopyt_stav_db(vybrane_id, novy_stav):
                        st.session_state["db_query_df"] = neuro.query_dopyty_db(
                            filter_stav=stav_filter, limit=int(limit_rows)
                        )
                        osviez_dirigent_cache()
                        st.success(f"Dopyt #{vybrane_id} bol spracovaný na stav `{novy_stav}`.")
                        st.rerun()
                    else:
                        st.warning(f"Dopyt #{vybrane_id} sa nepodarilo aktualizovať.")

                if ac4.button("🗑️ Vymazať", key="btn_vymazat_dopyt"):
                    if neuro.delete_dopyt_db(vybrane_id):
                        st.session_state["db_query_df"] = neuro.query_dopyty_db(
                            filter_stav=stav_filter, limit=int(limit_rows)
                        )
                        osviez_dirigent_cache()
                        st.success(f"Dopyt #{vybrane_id} bol vymazaný.")
                        st.rerun()
                    else:
                        st.warning(f"Dopyt #{vybrane_id} sa nepodarilo vymazať.")
            else:
                st.info("V načítanom výbere nie sú žiadne riadky s platným číselným `id`.")

            null_df = df_q[df_q["id"].isna()] if "id" in df_q.columns else pd.DataFrame()
            if not null_df.empty:
                st.markdown("---")
                st.markdown(f"**Spracovanie / vymazanie riadkov bez ID (`id: None`, nájdené: {len(null_df)}):**")
                null_options = []
                for _, r_null in null_df.iterrows():
                    dt_v = str(r_null.get("datum_vytvorenia") or "")
                    mi_v = str(r_null.get("miesto") or "")
                    da_v = str(r_null.get("datum_akcie") or "")
                    sl_v = str(r_null.get("sluzby") or "")
                    st_v = str(r_null.get("stav") or "")
                    lbl = f"{dt_v} | {mi_v} | {da_v} | {sl_v} ({st_v})"
                    null_options.append((lbl, dt_v, mi_v, da_v))

                n1, n2, n3, n4, n5 = st.columns([3, 1.5, 1, 1, 1.5])
                vybrany_null_lbl = n1.selectbox(
                    "Riadok s id: None",
                    [x[0] for x in null_options],
                    key="act_null_dopyt_select",
                )
                null_novy_stav = n2.selectbox(
                    "Nový stav (id: None)",
                    ["SCHVÁLENÉ", "VYJEDNÁVANIE", "FAKTUROVANÉ", "ZAMIETNUTÉ"],
                    key="act_null_dopyt_stav",
                )
                sel_tuple = next((x for x in null_options if x[0] == vybrany_null_lbl), ("", "", "", ""))
                _, n_dt_v, n_mi_v, n_da_v = sel_tuple

                if n3.button("✅ Spracovať None", key="btn_spracovat_null_dopyt"):
                    upravenych = neuro.update_dopyt_stav_null_id(n_dt_v, n_mi_v, n_da_v, null_novy_stav)
                    if upravenych > 0:
                        st.session_state["db_query_df"] = neuro.query_dopyty_db(
                            filter_stav=stav_filter, limit=int(limit_rows)
                        )
                        osviez_dirigent_cache()
                        st.success(f"Aktualizovaných riadkov bez ID: {upravenych} (nový stav: `{null_novy_stav}`).")
                        st.rerun()
                    else:
                        st.warning("Nepodarilo sa aktualizovať žiadny riadok s `id: None`.")

                if n4.button("🗑️ Vymazať None", key="btn_vymazat_null_dopyt"):
                    vymazanych = neuro.delete_dopyt_null_id(n_dt_v, n_mi_v, n_da_v)
                    if vymazanych > 0:
                        st.session_state["db_query_df"] = neuro.query_dopyty_db(
                            filter_stav=stav_filter, limit=int(limit_rows)
                        )
                        osviez_dirigent_cache()
                        st.success(f"Vymazaných riadkov bez ID: {vymazanych}.")
                        st.rerun()
                    else:
                        st.warning("Nepodarilo sa vymazať žiadny riadok s `id: None`.")

                if n5.button("🔧 Priradiť ID všetkým None", key="btn_repair_null_ids"):
                    opravenych = neuro.repair_null_ids_db()
                    st.session_state["db_query_df"] = neuro.query_dopyty_db(
                        filter_stav=stav_filter, limit=int(limit_rows)
                    )
                    osviez_dirigent_cache()
                    st.success(f"Priradené nové číselné ID pre {opravenych} riadkov.")
                    st.rerun()

    # Etien-Command: návrh podľa partnera, plánovanie & zápis
    with st.container(border=True):
        st.subheader("🎯 Etien-Command (Návrh podľa partnera, plánovanie & zápis)")
        ec1, ec2, ec3 = st.columns([2, 1, 1])
        cmd_dotaz = ec1.text_input(
            "Požiadavka / partner / trasa",
            value="",
            placeholder="napr. Supervízia Trnava 6h, DSS Partizánske, Brno...",
            key="cmd_dotaz_in",
        )
        cmd_sluzba = ec2.selectbox(
            "Typ služby",
            ["Supervízia", "Krízová intervencia", "Konzultácia v teréne", "Vzdelávanie / Kurz", "Iné"],
            key="cmd_sluzba_in",
        )
        cmd_datum = ec3.date_input("Dátum (RRRR-MM-DD)", value=datetime.now().date(), key="cmd_datum_in")

        if st.button("Spravovať Etienom", key="btn_spravovat_etienom"):
            odporucanie = neuro.recommend_for_partner(cmd_dotaz)
            if odporucanie:
                st.session_state["cmd_odporucanie"] = odporucanie
                st.info(
                    f"Návrh ({odporucanie.get('zdroj')}): **{odporucanie.get('partner')}** – "
                    f"{odporucanie.get('sluzba')}, {_cislo(odporucanie.get('hodiny'), 6.0):g} h, "
                    f"{_cislo(odporucanie.get('km'), 0.0):g} km ({odporucanie.get('krajina')})"
                )
            else:
                kontext_cmd = rozpoznej_kontext_lokality(cmd_dotaz)
                kraj_cmd = kontext_cmd["krajina"]
                km_cmd = float(kontext_cmd["km_tam"] or 0.0)
                nakl_cmd = vypocitaj_naklady(kraj_cmd, cmd_sluzba, 6.0, km_cmd, spatocna=False)
                st.session_state["cmd_odporucanie"] = {
                    "partner": cmd_dotaz.strip() or "Nový dopyt",
                    "sluzba": cmd_sluzba,
                    "hodiny": 6.0,
                    "km": km_cmd,
                    "cas_cesta_h": round(nakl_cmd["hodiny_cesty"], 1),
                    "ubytovanie_eur": 0.0,
                    "odmena": nakl_cmd["celkom"],
                    "krajina": kraj_cmd,
                }
                st.info("Návrh pripravený zo zadaných údajov – skontrolujte parametre nižšie a uložte dopyt.")

    # Prehľadové metriky
    pocet_vsetky = 0
    pocet_schvalene = 0
    obrat_sr = 0.0
    obrat_cr = 0.0
    with _db_spojenie() as conn_m:
        try:
            df_m = pd.read_sql("SELECT stav, mena, celkova_suma FROM dopyty", conn_m)
            if not df_m.empty:
                pocet_vsetky = int(df_m.shape[0])
                stavy_u = df_m["stav"].astype(str).str.upper()
                pocet_schvalene = int(stavy_u.str.contains("SCHVÁLENÉ|SCHVALENE").sum())
                obrat_sr = float(df_m.loc[df_m["mena"].astype(str).str.upper() == "EUR", "celkova_suma"].fillna(0).sum())
                obrat_cr = float(
                    df_m.loc[df_m["mena"].astype(str).str.upper().isin(["CZK", "KČ", "KC"]), "celkova_suma"].fillna(0).sum()
                )
        except Exception:
            pass

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Všetky dopyty", pocet_vsetky)
    m2.metric("Schválené / Podklady", pocet_schvalene)
    m3.metric("Obrat SR", peniaze(obrat_sr, "EUR"))
    m4.metric("Obrat ČR", peniaze(obrat_cr, "CZK"))

    # Formulár plánovania a ekonomiky
    odp = st.session_state.get("cmd_odporucanie") if isinstance(st.session_state.get("cmd_odporucanie"), dict) else {}
    with st.container(border=True):
        st.caption(
            "PO & PIA Home Office • UT–ŠT 4–10h (ideál 5–8h) • Víkend: len vzdelávanie/supervízia • Čas na ceste, ubytovanie a spájanie výjazdov"
        )
        f1, f2, f3, f4 = st.columns(4)
        form_datum = f1.date_input("Dátum akcie (RRRR-MM-DD)", value=cmd_datum, key="form_datum_akcie")
        sluzby_moznosti = ["Supervízia", "Krízová intervencia", "Konzultácia v teréne", "Vzdelávanie / Kurz", "Iné"]
        predvol_sluzba = str(odp.get("sluzba") or cmd_sluzba)
        idx_sluzba = sluzby_moznosti.index(predvol_sluzba) if predvol_sluzba in sluzby_moznosti else 0
        form_sluzba = f2.selectbox("Služba / úkon", sluzby_moznosti, index=idx_sluzba, key="form_sluzba")
        form_miesto = f3.text_input("Cieľ / partner / región", value=str(odp.get("partner") or cmd_dotaz), key="form_miesto")
        form_odmena = f4.number_input(
            "Plánovaná odmena",
            min_value=0.0,
            step=10.0,
            value=max(0.0, _cislo(odp.get("odmena"), 300.0)),
            key="form_odmena",
        )

        n1, n2, n3, n4 = st.columns(4)
        form_hodiny = n1.number_input(
            "Hodiny práce/služby",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            value=max(0.0, _cislo(odp.get("hodiny"), 6.0)),
            key="form_hodiny",
        )
        form_cesta = n2.number_input(
            "Čas na ceste tam+späť (h)",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            value=max(0.0, _cislo(odp.get("cas_cesta_h"), 1.5)),
            key="form_cesta",
        )
        form_km = n3.number_input(
            "Kilometer (km)",
            min_value=0.0,
            step=5.0,
            value=max(0.0, _cislo(odp.get("km"), 0.0)),
            key="form_km",
        )
        form_ubyt = n4.number_input(
            "Ubytovanie",
            min_value=0.0,
            step=5.0,
            value=max(0.0, _cislo(odp.get("ubytovanie_eur"), 0.0)),
            key="form_ubyt",
        )

        kontext_form = rozpoznej_kontext_lokality(f"{form_miesto} {form_sluzba}")
        kraj_kod = kod_krajiny(odp.get("krajina") if odp.get("partner") == form_miesto else kontext_form["krajina"])
        mena_kod = LEGISLATIVA[kraj_kod]["mena"]
        sym_kod = LEGISLATIVA[kraj_kod]["symbol"]

        potvrdena_vynimka = bool(st.session_state.get("chk_potvrd_vynimku", False))
        ekon = neuro.evaluate_schedule_and_economics(
            datum_str=form_datum.strftime("%Y-%m-%d"),
            sluzba_typ=form_sluzba,
            suma_eur=form_odmena,
            hodiny_sluzba=form_hodiny,
            hodiny_cesta=form_cesta,
            km=form_km,
            ubytovanie_eur=form_ubyt,
            krajina=kraj_kod,
            vynimka_potvrdena=potvrdena_vynimka,
            partner_nazov=form_miesto,
        )

        sem = ekon.get("semafor") or {}
        st.markdown(
            f"{sem.get('odznak', '🟡')} **Zóna: {sem.get('zona', 'ŽLTÁ')}** — "
            f"**Čistý výnos (po km a ubytovaní):** {peniaze(ekon['cisty_vynos'], mena_kod)} | "
            f"**Hodnota času na ceste:** {peniaze(ekon['hodnota_casu_cesta'], mena_kod)} | "
            f"**Reálny hodinový výnos (vrátane cesty):** {peniaze(ekon['realny_hod_vynos'], mena_kod)}/h"
        )

        spojenia = neuro.suggest_trip_bundling(form_datum.strftime("%Y-%m-%d"), form_miesto)
        if spojenia:
            st.info("🔗 **Spájanie výjazdov / prepojenie:** " + " | ".join(spojenia))

        if ekon["vynimky"]:
            prehraj_zvuk_vynimky(zvuk_vynimky)
        for v in ekon["vynimky"]:
            st.warning(f"⚠️ **Výnimka:** {v}")

        if ekon["odporucany_doplatok"] > 0:
            st.caption(
                f"Odporúčaná úprava / príplatok na dorovnanie efektivity: +{peniaze(ekon['odporucany_doplatok'], mena_kod)} (alebo presun na UT–ŠT / spojenie trás)."
            )

        potvrdena_vynimka_val = False
        if ekon["vyzaduje_schvalenie"]:
            potvrdena_vynimka_val = st.checkbox(
                "Potvrdzujem túto výnimku (posledné slovo mám ja – Human-in-the-Loop)",
                value=potvrdena_vynimka,
                key="chk_potvrd_vynimku",
            )

        if st.button("💾 Zapísať dopyt / výjazd", type="primary", use_container_width=True, key="btn_uloz_dopyt_mostik"):
            if not str(form_miesto or "").strip():
                st.error("Zadajte cieľ, partnera alebo región.")
            elif ekon["vyzaduje_schvalenie"] and not potvrdena_vynimka_val:
                st.error("Tento záznam vyžaduje výnimku – zaškrtnite potvrdenie výnimky (posledné slovo máte vy).")
            else:
                stav_zapisu = "SCHVÁLENÉ (VÝNIMKA)" if potvrdena_vynimka_val else "SCHVÁLENÉ"

                novy_id = vloz_dopyt(
                    {
                        "datum_vytvorenia": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "sluzby": form_sluzba,
                        "hodiny": float(form_hodiny),
                        "miesto": str(form_miesto).strip(),
                        "krajina": kraj_kod,
                        "datum_akcie": form_datum.strftime("%Y-%m-%d"),
                        "stav": stav_zapisu,
                        "mena": mena_kod,
                        "celkova_suma": float(form_odmena),
                        "km": float(form_km),
                        "poznamka": f"Cesta: {form_cesta:.1f}h | Ubytovanie: {form_ubyt:.2f} {sym_kod}",
                    }
                )
                neuro.learn_partner_pattern(
                    partner=str(form_miesto).strip(),
                    krajina=kraj_kod,
                    sluzba=form_sluzba,
                    hodiny=float(form_hodiny),
                    km=float(form_km),
                    cas_cesta_h=float(form_cesta),
                    ubytovanie_eur=float(form_ubyt),
                    odmena=float(form_odmena),
                )
                if potvrdena_vynimka_val:
                    neuro.zapis_rozhodnutie_dirigenta(
                        "VYNIMKA_SCHVALENA",
                        {"dopyt_id": novy_id, "miesto": form_miesto, "datum": form_datum.strftime("%Y-%m-%d")},
                    )
                osviez_dirigent_cache()
                st.success(f"Záznam #{novy_id} bol uložený so stavom `{stav_zapisu}`.")
                st.rerun()

    # Akčný radar & Prediktívny radar
    r1, r2 = st.columns(2)
    with r1.container(border=True):
        st.subheader("🚨 Akčný radar & Samooprava")
        if anomalies:
            for a in anomalies:
                st.error(f"**{a.get('typ')}:** {a.get('popis')}")
        else:
            st.success("Systém monitoruje žiadne kritické anomálie; všetky schválené výjazdy sú zosynchronizované.")

    with r2.container(border=True):
        st.subheader("🔮 Prediktívny radar (Učiaca sa pamäť)")
        if predictions:
            for p in predictions[:5]:
                st.info(
                    f"**{p.get('partner')}** – posledný záznam pred {p.get('dni')} dňami "
                    f"(odhad ~{_cislo(p.get('hodiny'), 6.0):g} h, {_cislo(p.get('vynos'), 300.0):.2f} {p.get('mena')})"
                )
        else:
            st.info("Systém priebežne analyzuje cykly partnerov pre budúce výjazdy.")

elif "Štatistický & Psychohygienický Radar" in menu:
    st.header("🧬 Štatistický & Psychohygienický Radar")
    st.caption("Týždenná, mesačná, štvrťročná, polročná a ročná bilancia zaťaženia a výkonu.")

    for kluc, label in [
        ("weekly", "Týždenný prehľad"),
        ("monthly", "Mesačný prehľad"),
        ("quarterly", "Štvrťročný prehľad"),
        ("half_year", "Polročný prehľad"),
        ("yearly", "Ročný prehľad"),
    ]:
        data_sec = psych_report.get(kluc, {})
        with st.container(border=True):
            st.subheader(label)
            st.write(data_sec)

elif "Sondár" in menu:
    dopyty_modul.render()

elif "Dispečer" in menu:
    vyjazd_modul.render()

elif "Financmajster" in menu:
    fakturacia_modul.render()

elif "Google Kalendár" in menu:
    neuro.gcal_modul.render()
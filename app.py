# ==========================================
# app.py - ETIEN AI DIRIGENT (2026)
# Čistý koordinátor a používateľské rozhranie (Human-in-the-Loop)
# ==========================================

from __future__ import annotations

import html
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
from datetime import datetime, time, timedelta
from typing import Any

import pandas as pd
import streamlit as st

# Streamlit Cloud spúšťa app z koreňa repozitára, ale sys.path nemusí obsahovať
# priečinok app.py. Lokálny modul databaze.py preto načítame vedľa tohto súboru.
_APP_ROOT = os.path.dirname(os.path.abspath(__file__))
if _APP_ROOT not in sys.path:
    sys.path.insert(0, _APP_ROOT)

_DATABAZE_PATH = os.path.join(_APP_ROOT, "databaze.py")
if "databaze" not in sys.modules:
    if not os.path.isfile(_DATABAZE_PATH):
        raise ImportError(f"Chýba databaze.py vedľa app.py: {_DATABAZE_PATH}")
    _databaze_spec = importlib.util.spec_from_file_location("databaze", _DATABAZE_PATH)
    if _databaze_spec is None or _databaze_spec.loader is None:
        raise ImportError(f"Nepodarilo sa načítať databaze.py: {_DATABAZE_PATH}")
    _databaze_mod = importlib.util.module_from_spec(_databaze_spec)
    sys.modules["databaze"] = _databaze_mod
    try:
        _databaze_spec.loader.exec_module(_databaze_mod)
    except Exception:
        sys.modules.pop("databaze", None)
        raise

from databaze import get_connection, pocet_novych_dopytov, vloz_dopyt, zaisti_zakladne_tabulky
from dirigent import (
    EtienNeurosytemConductor,
    na_eur,
)
from pravidla import (
    KM_TAM,
    LEGISLATIVA,
    MEDZI_UZLY_KM,
    ZONA_CERVENA,
    ZONA_ORANZOVA,
    ZONA_ZELENA,
    ZONA_ZLTA,
    _cislo,
    ako_datum,
    bez_diakritiky,
    najdi_datum_v_texte,
    cas_efektivne,
    km_efektivne,
    km_tam_jednosmerne,
    km_zo_stareho_zaznamu,
    najdi_trasu,
    kod_krajiny,
    peniaze,
    rozhodnutie_dna,
    rozpoznej_kontext_lokality,
    sadzba_cesty_za_hodinu,
    sadzba_za_hodinu,
    vypocitaj_naklady,
    vypocitaj_spolocnu_ekonomiku,
)
from sekretarka import RYCHLE_SABLONY, extrahuj_objednavku, simuluj_objednavku, simuluj_zo_sablony
from validator import EtienAsistentValidator, skontroluj_objednavku
from uctovnicka import vypocitaj_vyuctovanie
from moduly.trasy_cache_modul import (
    ZDROJ_RUCNE,
    aplikuj_zmenu_organizacie,
    najdi_trasu_pre_obec,
    popis_zdroja,
    uloz_do_cache,
    zmaz_z_cache,
)
from dispecer import naplanuj_a_zapis
from evolve import (
    EvolvePamet,
    STAV_APPROVED,
    STAV_ARCHIVED,
    STAV_DRAFT,
    STAV_HOLD,
    STAV_REVIEW,
    hash_vstupu,
    packet_json,
    posun_stav,
    rezim_behu,
    zostav_action_packet,
)

RETAZEC_VYSLEDOK_KEY = "etien_retazec_vysledok"
RETAZEC_NAVRH_KEY = "etien_retazec_navrh_pripraveny"
EVOLVE_PAMET_KEY = "etien_evolve_pamet"
EVOLVE_KOREKCIA_KEY = "etien_evolve_korekcia"
ETIEN_COMMAND_PREFILL_KEY = "etien_command_prefill"
ETIEN_COMMAND_PREFILL_APPLIED_KEY = "etien_command_prefill_applied_sig"
NAV_MENU_KEY = "etien_nav_menu"
NAV_DIAG_KEY = "etien_diag_view"
LAST_AUTO_PARTNER_SIG_KEY = "etien_last_auto_partner_sig"
LAST_AUTO_PARTNER_INFO_KEY = "etien_last_auto_partner_info"
CUSTOM_SERVICES_KEY = "etien_custom_services_list"
MISSING_TARGET_ATTEMPT_KEY = "etien_missing_target_attempt"
SERVICE_ROWS_KEY = "etien_service_rows_state"
VYNIMKA_KONTEXT_KEY = "etien_vynimka_kontext"
VYNIMKA_KEEP_PREFILL_KEY = "etien_vynimka_keep_prefill"
AKTIVNY_DOPYT_ID_KEY = "etien_aktivny_dopyt_id"
FRAGMENT_AKCIA_KEY = "etien_fragment_akcia"
PREDVOLBA_MANUAL_KEY = "etien_manualne_polia"
PREDVOLBA_STAV_KEY = "etien_predvolba_stav"
CEZ_KEY = "etien_medzizastavky"
NAVRAT_KEY = "form_navrat_do_vychodiska"

PRAZDNE_SLUZBY = {"", "—", "-", "Žiadna", "Nie"}

DNI_SK = ["Po", "Ut", "St", "Št", "Pi", "So", "Ne"]

ZAKLADNE_SLUZBY: list[str] = [
    "Individuálna supervízia (SI)",
    "Skupinová supervízia (SS)",
    "Krízová intervencia (KI)",
    "Vzdelávanie / Kurz (V)",
    "Konzultácia v teréne (K)",
    "Supervízia",
    "Iné",
]

# Orientačné referenčné ceny palív podľa oficiálnych štatistík (ŠÚ SR / ČSÚ) – plne upraviteľné
REFERENCNE_CENY_PALIV: dict[str, dict[str, float]] = {
    "SR": {
        "Nafta (ŠÚ SR ref.)": 1.80,
        "Benzín 95 (ŠÚ SR ref.)": 1.58,
        "LPG (ŠÚ SR ref.)": 0.72,
    },
    "ČR": {
        "Motorová nafta (ČSÚ ref.)": 45.00,
        "Natural 95 (ČSÚ ref.)": 38.50,
        "LPG (ČSÚ ref.)": 17.50,
    },
}

DEFAULT_SPOTREBA_L_100KM = 8.3
DEFAULT_PALIVO_TYP = {
    "SR": "Nafta (ŠÚ SR ref.)",
    "ČR": "Motorová nafta (ČSÚ ref.)",
}

st.set_page_config(
    page_title="Etien AI Dirigent | Autonómny Sprievodca Praxe",
    page_icon="🧠",
    layout="wide",
    initial_sidebar_state="expanded",
)

if "gcal_write_enabled" not in st.session_state:
    st.session_state["gcal_write_enabled"] = False
if "gcal_dry_run" not in st.session_state:
    st.session_state["gcal_dry_run"] = True
if "gcal_schvalene_clovekom" not in st.session_state:
    st.session_state["gcal_schvalene_clovekom"] = False
if "chk_sync_gcal" not in st.session_state:
    st.session_state["chk_sync_gcal"] = False
if "chk_koncept_fa" not in st.session_state:
    st.session_state["chk_koncept_fa"] = False

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.4rem !important;
        padding-bottom: 2.2rem !important;
        padding-left: 1.35rem !important;
        padding-right: 1.35rem !important;
        max-width: 100% !important;
    }
    .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
        background-color: #f8fafc !important;
        color: #0f172a !important;
    }
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #060b16 0%, #0f172a 100%) !important;
        border-right: 1px solid rgba(56, 189, 248, 0.22) !important;
    }
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] span,
    [data-testid="stSidebar"] div[data-testid="stMarkdownContainer"] {
        color: #f8fafc !important;
    }
    [data-testid="stAppViewContainer"] .stButton > button,
    [data-testid="stAppViewContainer"] button[kind="secondary"] {
        background-color: #1e293b !important;
        color: #ffffff !important;
        border: 1px solid #475569 !important;
        font-weight: 600 !important;
        border-radius: 9px !important;
        transition: all 0.15s ease;
    }
    [data-testid="stAppViewContainer"] .stButton > button *,
    [data-testid="stAppViewContainer"] button[kind="secondary"] * {
        color: #ffffff !important;
    }
    [data-testid="stAppViewContainer"] .stButton > button:hover {
        background-color: #334155 !important;
        border-color: #38bdf8 !important;
        color: #ffffff !important;
    }
    [data-testid="stAppViewContainer"] .stButton > button[kind="primary"],
    [data-testid="stAppViewContainer"] button[kind="primary"] {
        background: linear-gradient(135deg, #0284c7 0%, #1d4ed8 100%) !important;
        color: #ffffff !important;
        border: none !important;
        font-weight: 600 !important;
        border-radius: 9px !important;
        box-shadow: 0 4px 12px rgba(29, 78, 216, 0.22);
    }
    [data-testid="stAppViewContainer"] .stButton > button[kind="primary"] * {
        color: #ffffff !important;
    }
    [data-testid="stSidebar"] .stButton > button {
        background-color: rgba(30, 41, 59, 0.9) !important;
        color: #f8fafc !important;
        border: 1px solid rgba(148, 163, 184, 0.35) !important;
        border-radius: 9px !important;
    }
    [data-testid="stSidebar"] .stButton > button * {
        color: #f8fafc !important;
    }
    [data-testid="stSidebar"] .stButton > button[kind="primary"] {
        background: linear-gradient(135deg, #0284c7 0%, #1d4ed8 100%) !important;
        color: #ffffff !important;
        border: none !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"] {
        background-color: #ffffff !important;
        border-radius: 14px !important;
        border: 1px solid #e2e8f0 !important;
        box-shadow: 0 4px 16px rgba(15, 23, 42, 0.035) !important;
        padding: 0.25rem 0.35rem;
    }
    [data-testid="stTextInput"] input,
    [data-testid="stNumberInput"] input,
    [data-testid="stDateInput"] input,
    [data-testid="stTimeInput"] input,
    [data-testid="stSelectbox"] > div > div {
        border-radius: 8px !important;
        border-color: #cbd5e1 !important;
    }
    [data-testid="stMetric"] {
        background-color: #ffffff !important;
        padding: 0.65rem 0.8rem !important;
        border-radius: 10px !important;
        border: 1px solid #e2e8f0 !important;
        box-shadow: 0 2px 6px rgba(15, 23, 42, 0.03) !important;
    }
    [data-testid="stSidebar"] [data-testid="stMetric"] {
        background-color: rgba(15, 23, 42, 0.8) !important;
        border: 1px solid rgba(56, 189, 248, 0.24) !important;
        box-shadow: none !important;
    }
    [data-testid="stAppViewContainer"] [data-testid="stCheckbox"] label p {
        color: #0f172a !important;
        font-weight: 600 !important;
    }
    .etien-sidebar-alert {
        background: rgba(127, 29, 29, 0.55);
        border: 1px solid rgba(248, 113, 113, 0.5);
        border-radius: 10px;
        padding: 0.55rem 0.72rem;
        font-size: 0.79rem;
        line-height: 1.45;
        color: #fecaca;
        margin-bottom: 0.55rem;
    }
    .etien-day-badge {
        display: inline-block;
        background: #e0f2fe;
        color: #0369a1;
        border: 1px solid #bae6fd;
        border-radius: 7px;
        padding: 0.25rem 0.6rem;
        font-size: 0.79rem;
        font-weight: 600;
        margin-bottom: 0.35rem;
    }
    .etien-ho-check {
        background: #fff7ed;
        border: 1px solid #fdba74;
        border-radius: 8px;
        padding: 0.75rem 0.95rem;
        margin: 0.35rem 0 0.65rem 0;
        color: #9a3412;
        font-size: 0.95rem;
        line-height: 1.5;
        width: 100%;
        max-width: 100%;
        box-sizing: border-box;
        overflow: visible;
        white-space: normal;
        overflow-wrap: anywhere;
        word-break: break-word;
    }
    .etien-zona-stav {
        display: block;
        width: 100%;
        margin: 0.45rem 0 0.35rem 0;
        color: #0f172a;
        font-size: 1.02rem;
        font-weight: 700;
        line-height: 1.5;
        white-space: normal;
        overflow: visible;
        overflow-wrap: anywhere;
    }
    [data-testid="stAlert"],
    [data-testid="stAlert"] [data-testid="stMarkdownContainer"],
    [data-testid="stAlert"] p {
        width: 100% !important;
        max-width: 100% !important;
        height: auto !important;
        min-height: 0 !important;
        overflow: visible !important;
        white-space: normal !important;
        overflow-wrap: anywhere !important;
        word-break: break-word !important;
        line-height: 1.5 !important;
    }
    .etien-section-box {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 0.55rem 0.75rem;
        margin: 0.2rem 0 0.4rem 0;
    }
    .st-key-time_row_box [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
        padding-right: 0.35rem;
        box-sizing: border-box;
    }
    .st-key-time_row_box [data-testid="stHorizontalBlock"],
    .st-key-time_row_box [data-testid="stColumn"] {
        overflow: visible;
    }
    .st-key-time_row_box .st-key-form_cesta [data-testid="stNumberInput"] {
        width: 100%;
        max-width: 100%;
    }
    .etien-predvolba-stav,
    .etien-trasa-stav {
        color: #64748b;
        font-size: 0.78rem;
        line-height: 1.3;
        margin: 0.05rem 0 0.35rem 0;
    }
    .st-key-btn_pridaj_sluzbu_riadok {
        margin: 0.05rem 0 0.2rem 0;
    }
    [data-testid="stAppViewContainer"] .st-key-btn_pridaj_sluzbu_riadok .stButton > button,
    [data-testid="stAppViewContainer"] .st-key-btn_pridaj_sluzbu_riadok .stButton > button * {
        background: #f8fafc !important;
        color: #475569 !important;
        border-color: #e2e8f0 !important;
        box-shadow: none !important;
        font-weight: 500 !important;
    }
    [data-testid="stAppViewContainer"] .st-key-btn_pridaj_sluzbu_riadok .stButton > button {
        border: 1px solid #e2e8f0 !important;
        min-height: 1.7rem !important;
        padding: 0.12rem 0.7rem !important;
    }
    [data-testid="stAppViewContainer"] .st-key-btn_pridaj_sluzbu_riadok .stButton > button * {
        background: transparent !important;
        border: none !important;
    }
    .etien-line-subtotal {
        display: flex;
        align-items: center;
        justify-content: flex-end;
        box-sizing: border-box;
        width: 100%;
        min-height: 2.5rem;
        height: 2.5rem;
        padding: 0 0.15rem;
        background: transparent;
        border: none;
        border-radius: 0;
        font-size: 1.05rem;
        font-weight: 800;
        color: #0f172a;
        text-align: right;
        letter-spacing: -0.01em;
        white-space: nowrap;
    }
    .etien-summary-bar {
        background: #f8fafc;
        border: 1px solid #cbd5e1;
        border-left: 4px solid #0284c7;
        border-radius: 10px;
        padding: 0.72rem 0.95rem;
        margin: 0.55rem 0 0.7rem 0;
        color: #0f172a;
    }
    .etien-summary-detail {
        display: flex;
        flex-direction: column;
        gap: 0.38rem;
        font-size: 0.95rem;
        line-height: 1.5;
        color: #334155;
    }
    .etien-summary-detail span {
        display: block;
        white-space: normal;
        overflow-wrap: anywhere;
        word-break: break-word;
    }
    [data-testid="stExpander"] summary,
    [data-testid="stExpander"] summary p,
    [data-testid="stExpander"] [data-testid="stMarkdownContainer"] p {
        font-size: 0.98rem !important;
        line-height: 1.45 !important;
        color: #0f172a !important;
        white-space: normal !important;
        overflow-wrap: anywhere !important;
    }
    .etien-summary-result {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        flex-wrap: wrap;
        gap: 0.45rem 1rem;
        margin-top: 0.6rem;
        padding-top: 0.55rem;
        border-top: 1px solid #cbd5e1;
    }
    .etien-summary-total {
        font-size: 1.16rem;
        font-weight: 800;
        color: #0f172a;
        white-space: nowrap;
    }
    .etien-summary-yield {
        font-size: 1.02rem;
        font-weight: 700;
        color: #0369a1;
        text-align: right;
        white-space: nowrap;
    }
    .neuro-banner {
        background: linear-gradient(135deg, #090d16 0%, #1e1b4b 55%, #0369a1 100%);
        padding: 1.25rem 1.65rem;
        border-radius: 15px;
        color: #ffffff;
        margin-bottom: 1.0rem;
        border: 1px solid rgba(56, 189, 248, 0.35);
        box-shadow: 0 12px 26px -10px rgba(15, 23, 42, 0.32);
    }
    .st-key-inbox_dopyty_grid,
    .st-key-email_check_toolbar,
    .st-key-db_query_toolbar {
        margin-top: 0.1rem !important;
        margin-bottom: 0.25rem !important;
    }
    .st-key-inbox_dopyty_grid [data-testid="stVerticalBlock"],
    .st-key-email_check_toolbar [data-testid="stVerticalBlock"],
    .st-key-db_query_toolbar [data-testid="stVerticalBlock"] {
        gap: 0.35rem !important;
    }
    .st-key-inbox_dopyty_grid [data-testid="stHorizontalBlock"],
    .st-key-db_query_toolbar [data-testid="stHorizontalBlock"],
    .st-key-email_check_toolbar [data-testid="stHorizontalBlock"] {
        align-items: center !important;
    }
    .st-key-inbox_dopyty_grid [data-testid="stMarkdownContainer"],
    .st-key-db_query_toolbar [data-testid="stMarkdownContainer"],
    .st-key-email_check_toolbar [data-testid="stMarkdownContainer"] {
        margin-bottom: 0 !important;
    }
    .st-key-inbox_dopyty_grid .stButton > button {
        min-height: 2.5rem !important;
        height: 2.5rem !important;
        padding-top: 0.35rem !important;
        padding-bottom: 0.35rem !important;
        white-space: normal !important;
        overflow-wrap: anywhere !important;
    }
    .compact-section-title {
        margin: 0;
        padding: 0;
        min-height: 2.5rem;
        display: flex;
        align-items: center;
        font-size: 1.15rem;
        font-weight: 700;
        line-height: 1.25;
        color: #0f172a;
        overflow-wrap: anywhere;
        white-space: nowrap;
    }
    .db-query-title {
        width: 100%;
        min-height: 2.5rem;
        display: flex;
        align-items: center;
        justify-content: flex-start;
        overflow-wrap: anywhere;
    }
    .db-query-badge {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        box-sizing: border-box;
        max-width: 100%;
        min-height: 2.5rem;
        height: 2.5rem;
        padding: 0.45rem 0.9rem;
        border-radius: 12px;
        font-size: 0.95rem;
        line-height: 1.25;
        overflow-wrap: anywhere;
        text-align: center;
    }
    .st-key-db_query_toolbar .stButton > button {
        min-height: 2.5rem !important;
        height: 2.5rem !important;
    }
    .db-query-badge-idle {
        background: #e2e8f0;
        border: 1px solid #cbd5e1;
        color: #475569;
        font-weight: 600;
    }
    .db-query-badge-alert {
        background: linear-gradient(135deg, #dc2626 0%, #ea580c 100%);
        border: 2px solid #7f1d1d;
        color: #ffffff;
        font-weight: 800;
        letter-spacing: 0.04em;
        box-shadow: 0 0 0 3px rgba(220, 38, 38, 0.35), 0 10px 22px rgba(185, 28, 28, 0.32);
    }
    .st-key-email_check_toolbar .stButton > button {
        min-height: 2.5rem !important;
        white-space: normal !important;
        overflow-wrap: anywhere !important;
    }
    .email-check-status {
        height: auto;
        min-height: 2.5rem;
        max-width: 100%;
        white-space: normal;
        overflow-wrap: anywhere;
        word-break: break-word;
        text-align: left;
        justify-content: flex-start;
    }
    .service-row-del-spacer {
        display: block;
        width: 100%;
        min-height: 2.5rem;
        height: 2.5rem;
    }
    .dopyt-akcia-suhrn {
        margin: 0;
        padding: 0.15rem 0;
        color: #0f172a;
        font-size: 0.95rem;
        line-height: 1.35;
        overflow-wrap: anywhere;
        word-break: break-word;
        white-space: normal;
    }
    .st-key-dopyty_akcne_riadky .stButton > button,
    .st-key-dopyty_akcne_riadky [data-testid="stPopover"] button {
        min-height: 2.35rem !important;
        white-space: normal !important;
        overflow-wrap: anywhere !important;
    }
    @media (max-width: 768px) {
        .st-key-inbox_dopyty_grid [data-testid="stHorizontalBlock"],
        .st-key-email_check_toolbar [data-testid="stHorizontalBlock"],
        .st-key-db_query_toolbar [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
        }
        .st-key-inbox_dopyty_grid [data-testid="stColumn"],
        .st-key-inbox_dopyty_grid [data-testid="column"],
        .st-key-email_check_toolbar [data-testid="stColumn"],
        .st-key-email_check_toolbar [data-testid="column"],
        .st-key-db_query_toolbar [data-testid="stColumn"],
        .st-key-db_query_toolbar [data-testid="column"] {
            min-width: min(100%, 11rem) !important;
            flex: 1 1 11rem !important;
        }
        .compact-section-title {
            white-space: normal;
        }
        .st-key-dopyty_akcne_riadky [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
        }
        .st-key-dopyty_akcne_riadky [data-testid="stColumn"],
        .st-key-dopyty_akcne_riadky [data-testid="column"] {
            min-width: min(100%, 7.5rem) !important;
            flex: 1 1 7.5rem !important;
        }
        .st-key-service_rows_block [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
        }
        .st-key-service_rows_block [data-testid="stColumn"],
        .st-key-service_rows_block [data-testid="column"] {
            min-width: min(100%, 8.5rem) !important;
            flex: 1 1 8.5rem !important;
            max-width: 100% !important;
            width: auto !important;
        }
        .st-key-service_rows_block [data-testid="stColumn"]:nth-child(1),
        .st-key-service_rows_block [data-testid="column"]:nth-child(1) {
            flex: 1 1 100% !important;
            min-width: 100% !important;
        }
        .block-container {
            padding-left: 0.85rem !important;
            padding-right: 0.85rem !important;
        }
    }
    .st-key-service_rows_block [data-testid="stVerticalBlock"] {
        gap: 0.35rem !important;
    }
    .st-key-service_rows_block [data-testid="stHorizontalBlock"] {
        align-items: flex-end !important;
        gap: 0.45rem !important;
    }
    .st-key-service_rows_block [data-testid="stMarkdownContainer"] {
        margin-bottom: 0 !important;
    }
    @media (min-width: 769px) {
        .st-key-service_rows_block [data-testid="stHorizontalBlock"] {
            flex-wrap: nowrap !important;
        }
        .st-key-service_rows_block [data-testid="stColumn"]:nth-child(1),
        .st-key-service_rows_block [data-testid="column"]:nth-child(1) {
            flex: 2.3 1 0 !important;
            min-width: 0 !important;
        }
        .st-key-service_rows_block [data-testid="stColumn"]:nth-child(2),
        .st-key-service_rows_block [data-testid="column"]:nth-child(2) {
            flex: 0.85 1 0 !important;
            min-width: 6.2rem !important;
        }
        .st-key-service_rows_block [data-testid="stColumn"]:nth-child(3),
        .st-key-service_rows_block [data-testid="column"]:nth-child(3) {
            flex: 1.1 1 0 !important;
            min-width: 7.4rem !important;
        }
        .st-key-service_rows_block [data-testid="stColumn"]:nth-child(4),
        .st-key-service_rows_block [data-testid="column"]:nth-child(4) {
            flex: 1 1 0 !important;
            min-width: 6.4rem !important;
            align-self: flex-end !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: flex-end !important;
        }
        .st-key-service_rows_block [data-testid="stColumn"]:nth-child(5),
        .st-key-service_rows_block [data-testid="column"]:nth-child(5) {
            flex: 0 0 2.6rem !important;
            width: 2.6rem !important;
            min-width: 2.6rem !important;
            max-width: 2.6rem !important;
            align-self: flex-end !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: flex-end !important;
        }
    }
    .st-key-service_rows_block [data-testid="stSelectbox"] [role="group"],
    .st-key-service_rows_block [data-testid="stNumberInputContainer"] {
        min-height: 2.5rem !important;
        height: 2.5rem !important;
        box-sizing: border-box !important;
    }
    .st-key-service_rows_block .stButton > button {
        min-height: 2.5rem !important;
        height: 2.5rem !important;
    }
    .st-key-service_rows_block [class*="st-key-btn_del_row_"] .stButton > button,
    .st-key-service_rows_block [class*="st-key-btn_del_row_"] button {
        width: 2.5rem !important;
        min-width: 2.5rem !important;
        padding-left: 0 !important;
        padding-right: 0 !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ==========================================
# AUTOMATICKÁ & NADVÄZNÁ KNIHA JÁZD (DB VRSTVA)
# ==========================================
def init_kniha_jazd_table() -> None:
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS kniha_jazd (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dopyt_id INTEGER,
                    datum_jazdy TEXT NOT NULL,
                    odchod_cas TEXT,
                    prichod_cas TEXT,
                    sluzba_cas TEXT,
                    vychodisko TEXT,
                    ciel TEXT NOT NULL,
                    krajina TEXT DEFAULT 'SR',
                    ucel TEXT,
                    km_spolu REAL DEFAULT 0,
                    rezim_trasy TEXT DEFAULT 'Tam a späť',
                    spotreba_l_100km REAL DEFAULT 6.5,
                    palivo_typ TEXT,
                    cena_paliva REAL DEFAULT 0,
                    naklad_palivo REAL DEFAULT 0,
                    mena TEXT DEFAULT 'EUR',
                    stav TEXT DEFAULT 'AUTOMATICKY',
                    poznamka TEXT,
                    datum_zapisu TEXT
                )
                """
            )
            conn.commit()
    except Exception:
        pass


init_kniha_jazd_table()
try:
    zaisti_zakladne_tabulky()
except Exception:
    pass


def _zapis_gcal_log(dopyt_id: int | None, stav: str, sprava: str) -> None:
    """Zapíše stav GCal do lokálneho auditu. Chyba logu nesmie zablokovať uloženie dopytu."""
    try:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO etien_audit_logs (
                    timestamp, jurisdikcia, eticky_status, pravny_status,
                    ekonomicky_status, psychologicky_status, detaily
                ) VALUES (?, 'SR', 'GCAL', ?, '', '', ?)
                """,
                (
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    str(stav or "CHYBA")[:80],
                    f"dopyt_id={dopyt_id} | {sprava}"[:500],
                ),
            )
            conn.commit()
    except Exception:
        pass


def _uloz_koncept_faktury(
    dopyt_id: int,
    odberatel: str,
    popis: str,
    suma: float,
    mena: str,
    krajina: str,
) -> int | None:
    """Nový DRAFT naviazaný na dopyt_id. Nečísluje, neodosiela a existujúce faktúry neprepisuje."""
    payload = json.dumps(
        {
            "dopyt_id": int(dopyt_id),
            "stav": "DRAFT",
            "cislo_faktury": None,
            "odoslane": False,
        },
        ensure_ascii=False,
    )
    zaisti_zakladne_tabulky()
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO vnutorne_faktury (
                dopyt_id, datum_generovania, entita, odberatel, popis_sluzieb,
                suma_celkom, mena, stav_podkladu, json_payload
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'DRAFT', ?)
            """,
            (
                int(dopyt_id),
                datetime.now().strftime("%Y-%m-%d %H:%M"),
                str(krajina or "SR"),
                str(odberatel or "").strip(),
                str(popis or "DRAFT"),
                float(suma or 0.0),
                str(mena or "EUR"),
                payload,
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0) or None


def vloz_zaznam_knihy_jazd(zaznam: dict[str, Any]) -> int | None:
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            dopyt_id = zaznam.get("dopyt_id")
            if dopyt_id not in (None, "", 0, "0"):
                existujuci = cur.execute(
                    "SELECT id FROM kniha_jazd WHERE dopyt_id = ? ORDER BY id DESC LIMIT 1",
                    (dopyt_id,),
                ).fetchone()
                if existujuci:
                    return int(existujuci[0])
            cur.execute(
                """
                INSERT INTO kniha_jazd (
                    dopyt_id, datum_jazdy, odchod_cas, prichod_cas, sluzba_cas,
                    vychodisko, ciel, krajina, ucel, km_spolu, rezim_trasy,
                    spotreba_l_100km, palivo_typ, cena_paliva, naklad_palivo,
                    mena, stav, poznamka, datum_zapisu
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    zaznam.get("dopyt_id"),
                    str(zaznam.get("datum_jazdy") or datetime.now().date().isoformat()),
                    str(zaznam.get("odchod_cas") or ""),
                    str(zaznam.get("prichod_cas") or ""),
                    str(zaznam.get("sluzba_cas") or ""),
                    str(zaznam.get("vychodisko") or "Bratislava"),
                    str(zaznam.get("ciel") or ""),
                    str(zaznam.get("krajina") or "SR"),
                    str(zaznam.get("ucel") or ""),
                    round(max(0.0, _cislo(zaznam.get("km_spolu"), 0.0)), 2),
                    str(zaznam.get("rezim_trasy") or "Tam a späť"),
                    round(max(0.0, _cislo(zaznam.get("spotreba_l_100km"), DEFAULT_SPOTREBA_L_100KM)), 2),
                    str(zaznam.get("palivo_typ") or ""),
                    round(max(0.0, _cislo(zaznam.get("cena_paliva"), 0.0)), 3),
                    round(max(0.0, _cislo(zaznam.get("naklad_palivo"), 0.0)), 2),
                    str(zaznam.get("mena") or "EUR"),
                    str(zaznam.get("stav") or "AUTOMATICKY"),
                    str(zaznam.get("poznamka") or ""),
                    datetime.now().strftime("%Y-%m-%d %H:%M"),
                ),
            )
            new_id = cur.lastrowid
            conn.commit()
            return int(new_id) if new_id is not None else None
    except Exception:
        return None


def nacitaj_knihu_jazd_df(krajina_filter: str = "VŠETKY", limit: int = 200) -> pd.DataFrame:
    try:
        with get_connection() as conn:
            if krajina_filter in {"SR", "ČR"}:
                df = pd.read_sql_query(
                    "SELECT * FROM kniha_jazd WHERE krajina = ? ORDER BY datum_jazdy DESC, id DESC LIMIT ?",
                    conn,
                    params=(krajina_filter, int(limit)),
                )
            else:
                df = pd.read_sql_query(
                    "SELECT * FROM kniha_jazd ORDER BY datum_jazdy DESC, id DESC LIMIT ?",
                    conn,
                    params=(int(limit),),
                )
            return df
    except Exception:
        return pd.DataFrame()


def _bezpecne_nacitaj_modul(cesta: str):
    try:
        return importlib.import_module(cesta), None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


vyjazd_modul, _err_vyjazd = _bezpecne_nacitaj_modul("moduly.vyjazd_modul")
fakturacia_modul, _err_fakt = _bezpecne_nacitaj_modul("moduly.fakturacia_modul")

MODULY_OK = all(m is not None for m in (vyjazd_modul, fakturacia_modul))
IMPORT_ERROR_MSG = "; ".join(x for x in (_err_vyjazd, _err_fakt) if x)


def _ziskaj_sluzby_moznosti() -> list[str]:
    extra = st.session_state.get(CUSTOM_SERVICES_KEY)
    if not isinstance(extra, list):
        extra = []
        st.session_state[CUSTOM_SERVICES_KEY] = extra
    vysledok: list[str] = []
    for item in list(ZAKLADNE_SLUZBY) + [str(x).strip() for x in extra if str(x).strip()]:
        if item not in vysledok:
            vysledok.append(item)
    return vysledok or list(ZAKLADNE_SLUZBY)


def _normalizuj_jednu_sluzbu(cast: str, predvolena: str = "Iné") -> str:
    raw = str(cast or "").strip()
    if not raw:
        return predvolena
    low = raw.lower()
    tokeny = set(re.findall(r"[a-z0-9áčďéíĺľňóôŕšťúýž]+", low))
    if "ss" in tokeny or "skupinova" in low or "skupinová" in low:
        return "Skupinová supervízia (SS)"
    if "si" in tokeny or "individualna" in low or "individuálna" in low:
        return "Individuálna supervízia (SI)"
    if "ki" in tokeny or "kriz" in low or "kríz" in low or "interv" in low:
        return "Krízová intervencia (KI)"
    if "v" in tokeny or "vzdel" in low or "kurz" in low or "skol" in low or "škol" in low:
        return "Vzdelávanie / Kurz (V)"
    if "k" in tokeny or "konzult" in low or "kouc" in low or "kouč" in low or "porad" in low:
        return "Konzultácia v teréne (K)"
    if "superv" in low:
        return "Supervízia"
    if "ine" in tokeny or "iné" in tokeny:
        return "Iné"
    return raw


def _rozpoznaj_sluzby_zo_skratky_alebo_textu(
    text: str,
    predvolena: str = "Individuálna supervízia (SI)",
) -> list[str]:
    raw = str(text or "").strip()
    if not raw:
        return [predvolena]
    if "+" in raw:
        casti = [_normalizuj_jednu_sluzbu(c, predvolena="") for c in raw.split("+")]
        ciste = [c for c in casti if c]
        if ciste:
            return ciste[:6]
    tokeny = re.findall(r" (?:SS|SI|KI|V|K) ", raw, flags=re.IGNORECASE)
    if tokeny:
        najdene: list[str] = []
        for tok in tokeny:
            norm = _normalizuj_jednu_sluzbu(tok, predvolena="")
            if norm and norm not in najdene:
                najdene.append(norm)
        if najdene:
            return najdene[:6]
    return [_normalizuj_jednu_sluzbu(raw, predvolena=predvolena)]


def _rozpoznaj_sluzbu_zo_skratky_alebo_textu(
    text: str,
    predvolena: str = "Individuálna supervízia (SI)",
) -> str:
    polozky = _rozpoznaj_sluzby_zo_skratky_alebo_textu(text, predvolena=predvolena)
    return " + ".join(polozky) if polozky else predvolena


def _rozparsuj_datum_z_textu(text: str):
    return najdi_datum_v_texte(text)


def _vycisti_partnera_zo_vstupu(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    s = re.sub(r"\b20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}\b", " ", s)
    s = re.sub(r"\b\d{1,2}\.\s*\d{1,2}\.\s*20\d{2}\b", " ", s)
    s = re.sub(r"\s*\+\s*", " ", s)
    s = re.sub(r"\b(?:SS|SI|KI|V|K)\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s{2,}", " ", s).strip(" ,;-/")
    return s or str(text or "").strip()


def _zakladna_sluzba_pre_cennik(sluzba_text: str) -> str:
    prv = str(sluzba_text or "").split("+")[0].strip().lower()
    tokeny = set(re.findall(r"[a-z0-9]+", prv))
    if "ki" in tokeny or "(ki)" in prv or "kríz" in prv or "kriz" in prv or "interv" in prv:
        return "Krízová intervencia"
    if "v" in tokeny or "(v)" in prv or "vzdel" in prv or "kurz" in prv or "škol" in prv or "skol" in prv:
        return "Vzdelávanie / Kurz"
    if "k" in tokeny or "(k)" in prv or "konzult" in prv or "kouč" in prv or "kouc" in prv or "porad" in prv:
        return "Konzultácia v teréne"
    if "ss" in tokeny or "si" in tokeny or "(ss)" in prv or "(si)" in prv or "superv" in prv:
        return "Supervízia"
    if "iné" in tokeny or "ine" in tokeny:
        return "Iné"
    return "Supervízia"


def _predvolena_sadzba_pre_sluzbu(sluzba_nazov: str, krajina_kod: str) -> float:
    return round(max(0.0, _cislo(sadzba_za_hodinu(_zakladna_sluzba_pre_cennik(sluzba_nazov), krajina_kod), 0.0)), 2)


def _krok_ceny_za_hodinu(kraj_kod: str) -> float:
    return 50.0 if str(kraj_kod or "") == "ČR" else 5.0


def _format_ceny_za_hodinu(kraj_kod: str) -> str:
    return "%.0f" if str(kraj_kod or "") == "ČR" else "%.2f"


def _zaokruhli_cenu_za_hodinu(hodnota: Any, kraj_kod: str) -> float:
    krok = _krok_ceny_za_hodinu(kraj_kod)
    cislo = max(0.0, _cislo(hodnota, 0.0))
    if krok >= 50.0:
        return float(int(round(cislo / krok) * krok))
    return round(cislo, 2)


def _vypocitaj_naklad_km_z_paliva(
    kilometre: float,
    spotreba_l_100km: float,
    cena_paliva: float,
) -> float:
    km_c = max(0.0, _cislo(kilometre, 0.0))
    spot_c = max(0.0, _cislo(spotreba_l_100km, 0.0))
    cena_c = max(0.0, _cislo(cena_paliva, 0.0))
    if km_c <= 0.0 or spot_c <= 0.0 or cena_c <= 0.0:
        return 0.0
    return round((km_c / 100.0) * spot_c * cena_c, 2)


def _odhadni_cas_cesty_z_km(km_spolu: float) -> float:
    km_c = max(0.0, _cislo(km_spolu, 0.0))
    if km_c <= 0.0:
        return 0.0
    raw_h = km_c / 65.0
    return round(max(0.5, round(raw_h * 2.0) / 2.0), 1)


def _pridaj_hodiny_k_casu(cas_start: time, hodiny: float) -> time:
    base_dt = datetime(2026, 1, 1, cas_start.hour, cas_start.minute)
    res_dt = base_dt + timedelta(minutes=int(round(max(0.0, hodiny) * 60)))
    return res_dt.time()


def _odcitaj_hodiny_od_casu(cas_ref: time, hodiny: float) -> time:
    base_dt = datetime(2026, 1, 1, cas_ref.hour, cas_ref.minute)
    res_dt = base_dt - timedelta(minutes=int(round(max(0.0, hodiny) * 60)))
    return res_dt.time()


def _rozdiel_casov_v_hodinach(cas_od: time, cas_do: time) -> float:
    dt_od = datetime(2026, 1, 1, cas_od.hour, cas_od.minute)
    dt_do = datetime(2026, 1, 1, cas_do.hour, cas_do.minute)
    if dt_do < dt_od:
        dt_do += timedelta(days=1)
    return round((dt_do - dt_od).total_seconds() / 3600.0, 2)


def _prepocitaj_casy_sluzby_a_cesty(
    spolu_hodiny_sluzieb: float,
    *,
    prepis_koniec_sluzby: bool = True,
) -> None:
    sl_start = st.session_state.get("form_sluzba_od") or time(9, 0)
    if not isinstance(sl_start, time):
        sl_start = time(9, 0)
    hod_sl = max(0.0, _cislo(spolu_hodiny_sluzieb, 6.0))
    if prepis_koniec_sluzby:
        sl_end = _pridaj_hodiny_k_casu(sl_start, hod_sl)
        st.session_state["form_sluzba_do"] = sl_end
    else:
        sl_end = st.session_state.get("form_sluzba_do") or _pridaj_hodiny_k_casu(sl_start, hod_sl)
        if not isinstance(sl_end, time):
            sl_end = _pridaj_hodiny_k_casu(sl_start, hod_sl)

    cas_cesta_spolu = max(0.0, _cislo(st.session_state.get("form_cesta"), 0.0))
    tam_a_spat = bool(st.session_state.get("form_km_tam_a_spat", False))
    rezerva_h = 0.25 if cas_cesta_spolu > 0 else 0.0
    if tam_a_spat:
        jedna_cesta_h = cas_cesta_spolu / 2.0
        cesta_od = _odcitaj_hodiny_od_casu(sl_start, jedna_cesta_h + rezerva_h)
        cesta_do = _pridaj_hodiny_k_casu(sl_end, jedna_cesta_h + rezerva_h)
    else:
        cesta_od = _odcitaj_hodiny_od_casu(sl_start, cas_cesta_spolu + rezerva_h)
        cesta_do = _pridaj_hodiny_k_casu(sl_end, rezerva_h)
    st.session_state["form_cesta_od"] = cesta_od
    st.session_state["form_cesta_do"] = cesta_do


def _aktualna_krajina_kod() -> str:
    volba = str(st.session_state.get("form_krajina_sel") or "").strip()
    if volba in {"SR", "ČR"}:
        return volba
    miesto = str(st.session_state.get("form_miesto") or st.session_state.get("cmd_dotaz_in") or "").strip()
    return kod_krajiny(miesto) if miesto else "SR"


def _medzizastavky_zaznamy() -> list[dict[str, str]]:
    raw = st.session_state.get(CEZ_KEY) or []
    if not isinstance(raw, list):
        return []
    zoznam: list[dict[str, str]] = []
    for idx, polozka in enumerate(raw):
        if isinstance(polozka, dict):
            zid = str(polozka.get("id") or f"cez_{idx}")
            nazov = str(polozka.get("nazov") or "")
        else:
            zid = f"cez_{idx}"
            nazov = str(polozka or "")
        zoznam.append({"id": zid, "nazov": nazov})
    return zoznam


def _medzizastavky_ciste() -> list[str]:
    return [z["nazov"].strip() for z in _medzizastavky_zaznamy() if z["nazov"].strip()]


def _aktualne_km_spolu() -> float:
    km_zadane = max(0.0, _cislo(st.session_state.get("form_km"), 0.0))
    if _medzizastavky_ciste():
        return km_efektivne(km_zadane, False)
    tam_a_spat = bool(st.session_state.get("form_km_tam_a_spat", False))
    return km_efektivne(km_zadane, tam_a_spat)


def _sluzba_z_riadkov_formulara() -> str:
    rows = st.session_state.get(SERVICE_ROWS_KEY) or []
    nazvy: list[str] = []
    for idx, r in enumerate(rows):
        rid = str(r.get("id") or f"srv_{idx}")
        nazov = str(st.session_state.get(f"row_sluzba_{rid}", r.get("sluzba")) or "").strip()
        if nazov:
            nazvy.append(nazov)
    return " + ".join(nazvy)


def _kluc_aktualneho_dopytu(miesto: str | None = None) -> str:
    dopyt_id = st.session_state.get(AKTIVNY_DOPYT_ID_KEY)
    miesto_txt = str(miesto if miesto is not None else (st.session_state.get("form_miesto") or "")).strip()
    cmd_txt = str(st.session_state.get("cmd_dotaz_in") or "").strip()
    if dopyt_id not in (None, "", 0, "0"):
        zaklad = f"dopyt:{dopyt_id}"
    elif miesto_txt:
        zaklad = f"miesto:{miesto_txt.casefold()}"
    elif cmd_txt:
        zaklad = f"cmd:{cmd_txt.casefold()}"
    else:
        zaklad = "novy"
    return f"{zaklad}|{miesto_txt.casefold()}"


def _kontext_vynimky(datum: Any, miesto: str | None = None) -> str:
    den = ako_datum(datum) or datetime.now().date()
    return f"{den.isoformat()}|{_kluc_aktualneho_dopytu(miesto)}"


def _kluc_widgetu_vynimky(kontext: str) -> str:
    bezpecny = re.sub(r"[^a-zA-Z0-9_|.-]+", "_", str(kontext or "novy"))
    return f"chk_potvrd_vynimku__{bezpecny[:120]}"


def _synchronizuj_suhlas_vynimky(kontext: str) -> bool:
    widget_key = _kluc_widgetu_vynimky(kontext)
    predosly = str(st.session_state.get(VYNIMKA_KONTEXT_KEY) or "")
    keep_prefill = bool(st.session_state.pop(VYNIMKA_KEEP_PREFILL_KEY, False))
    if predosly != kontext:
        st.session_state[VYNIMKA_KONTEXT_KEY] = kontext
        if not keep_prefill:
            st.session_state[widget_key] = False
            st.session_state["chk_potvrd_vynimku"] = False
    suhlas = bool(st.session_state.get(widget_key, st.session_state.get("chk_potvrd_vynimku", False)))
    st.session_state["chk_potvrd_vynimku"] = suhlas
    return suhlas


def _sk_cislo(hodnota: float, desatiny: int = 2) -> str:
    return f"{float(hodnota):,.{desatiny}f}".replace(",", " ").replace(".", ",")


def _text_rezie_km(km_jednosmerne: float, km_spolu: float, tam_a_spat: bool) -> str:
    if _medzizastavky_ciste():
        navrat = "návrat do východiska" if bool(st.session_state.get(NAVRAT_KEY, True)) else "bez návratu"
        return f"súčet úsekov · {navrat} · {_sk_cislo(km_spolu)} km"
    if tam_a_spat:
        return f"Tam a späť (×2) · {_sk_cislo(km_jednosmerne)} km × 2 = {_sk_cislo(km_spolu)} km"
    return f"jednosmerne · {_sk_cislo(km_spolu)} km"


def _ciel_mimo_vychodiska(miesto: str) -> bool:
    ciel = str(miesto or "").strip().casefold()
    start = str(st.session_state.get("form_vychodisko") or "Bratislava").strip().casefold()
    return bool(ciel) and ciel != start


def _zasah_do_home_office(
    datum: Any,
    sluzba: str,
    km: float,
    cesta_h: float,
    ubytovanie: float,
    miesto: str,
) -> tuple[bool, list[str]]:
    """Pi–Ne: informačný radar a schválenie času aj práce. Po–Št bez výnimky."""
    _ = (sluzba, km, cesta_h, ubytovanie)
    den = ako_datum(datum)
    if den is None or not bool(rozhodnutie_dna(den).get("pi_ne")):
        return False, []
    if not str(miesto or "").strip():
        return False, []
    nazvy = ("Piatok", "Sobota", "Nedeľa")
    den_nazov = nazvy[den.weekday() - 4]
    return True, [f"{den_nazov}: čas, rozsah, trasa a práca sú informačný radar. Schváľte čas aj prácu."]


def _audit_vynimky_formulara(
    *,
    datum: Any,
    miesto: str,
    sluzba: str,
    hodiny: float,
    cesta_h: float,
    km: float,
    ubytovanie: float,
    krajina: str,
    vynimka_potvrdena: bool,
) -> dict[str, Any]:
    try:
        audit = EtienAsistentValidator().audit_request(
            surovy_text=f"{miesto} {sluzba}".strip(),
            hodiny=float(hodiny),
            datum_obj=datum,
            service_type=sluzba or "Supervízia",
            krajina=krajina,
            hodiny_cesta=float(cesta_h),
            km=float(km),
            ubytovanie_eur=float(ubytovanie),
            ulozit_log=False,
            vynimka_potvrdena=bool(vynimka_potvrdena),
            partner_nazov=str(miesto or ""),
        )
        return audit if isinstance(audit, dict) else {}
    except Exception:
        return {}


def _je_ticha_poznamka(text: str) -> bool:
    nizke = str(text or "").lower()
    if not nizke:
        return False
    if "hodinový výnos" in nizke or "hodinovy vynos" in nizke or "doplatok" in nizke:
        return False
    if "upresnite typ superv" in nizke:
        return False
    if "piatok" in nizke and "home office" in nizke:
        return False
    tokeny = (
        "pondelok",
        "víkend",
        "vikend",
        "ideál",
        "ideal",
        "denný rozsah",
        "denny rozsah",
        "denným minimom",
        "dennym minimom",
        "denný strop",
        "denny strop",
        "dlhý presun",
        "dlhy presun",
        "rezerv",
        "zreťaz",
        "zretaz",
        "nocľah",
        "noclah",
    )
    return any(tok in nizke for tok in tokeny)


def _tiche_info_rezimu(datum: Any, audit: dict[str, Any], konflikt: bool, ma_ciel: bool) -> list[str]:
    info: list[str] = []
    den = ako_datum(datum)
    if ma_ciel and den is not None and den.weekday() <= 3:
        info.append("Po–Št je voľný režim. Deň, čas ani práca zápis neblokujú.")
    if ma_ciel and den is not None and bool(rozhodnutie_dna(den).get("pi_ne")):
        info.append("Pi–Ne: čas, rozsah, trasa a práca sú informačný radar.")
    for w in audit.get("warnings") or []:
        text = str(w or "").strip()
        nizke = text.lower()
        if "pondelok" in nizke and any("pondelok" in i.lower() for i in info):
            continue
        if ("víkend" in nizke or "vikend" in nizke) and any("víkend" in i.lower() or "vikend" in i.lower() for i in info):
            continue
        if text and text not in info and _je_ticha_poznamka(text):
            info.append(text)
    _ = konflikt
    return info


def _rozhodnutie_zapisu(
    *,
    ma_ciel: bool,
    piatok_zasah: bool,
    dovody_piatok: list[str],
    potvrdena: bool,
    info: list[str],
) -> dict[str, Any]:
    """Jediný objekt zóny, requires_override a súhlasu pred tlačidlom zápisu."""
    requires_override = bool(piatok_zasah)
    suhlas = bool(potvrdena) if requires_override else False
    if not ma_ciel:
        zona = ZONA_ORANZOVA
    elif requires_override and not suhlas:
        zona = ZONA_CERVENA
    elif info or suhlas:
        zona = ZONA_ZLTA
    else:
        zona = ZONA_ZELENA
    odznaky = {
        ZONA_CERVENA: "🔴",
        ZONA_ORANZOVA: "🟠",
        ZONA_ZLTA: "🟡",
        ZONA_ZELENA: "🟢",
    }
    return {
        "zona": zona,
        "odznak": odznaky.get(zona, "🟡"),
        "requires_override": requires_override,
        "vynimka_potvrdena": suhlas,
        "blokovat_zapis": bool(requires_override and not suhlas),
        "dovody": list(dovody_piatok) if requires_override else [],
        "info": list(info),
    }


def _karta_je_rozpracovana() -> bool:
    manual = st.session_state.get(PREDVOLBA_MANUAL_KEY) or set()
    if manual:
        return True
    if str(st.session_state.get("form_miesto") or "").strip():
        return True
    if _cislo(st.session_state.get("form_km"), 0.0) > 0.0:
        return True
    return bool(_medzizastavky_ciste())


def _over_prekrytie_terminu(datum: Any, miesto: str, krajina: str, zaciatok: str, koniec: str) -> dict[str, Any]:
    prazdne = {
        "gcal_dostupny": False,
        "gcal_kolizie": [],
        "lokalne_diagnostiky": [],
        "dovod": "",
    }
    if not str(miesto or "").strip():
        return prazdne
    den = ako_datum(datum) or datetime.now().date()
    try:
        from moduly.gcal_sync_modul import over_prekrytie_gcal_readonly

        vysledok = over_prekrytie_gcal_readonly(
            datum_str=den.strftime("%Y-%m-%d"),
            zaciatok_str=zaciatok,
            koniec_str=koniec,
            krajina_kod=krajina,
        )
        return vysledok if isinstance(vysledok, dict) else prazdne
    except Exception:
        prazdne["dovod"] = "Google Kalendár sa nepodarilo overiť."
        return prazdne


GMAIL_AUTO_TIMEOUT_S = 6.0
GMAIL_RUCNE_TIMEOUT_S = 8.0


def _gmail_prazdny_vysledok(sprava: str) -> dict[str, Any]:
    return {
        "ok": True,
        "dry_run": False,
        "pripojeny": False,
        "pocet": 0,
        "sprava": sprava,
        "vlakna": [],
        "fakturacia": [],
        "citlive": [],
        "mimo_dopytov": [],
        "odoslane": False,
        "stitky_pridelene": False,
    }


def _gmail_ma_secrets() -> bool:
    try:
        tajomstva = st.secrets
        from moduly.gmail_filter_modul import gmail_secrets_hladane_kluce

        kluce = gmail_secrets_hladane_kluce().get("token") or ()
    except Exception:
        return False
    for kluc in kluce:
        try:
            if kluc in tajomstva:
                return True
        except Exception:
            continue
    return False


def _gmail_ma_token() -> bool:
    try:
        from moduly.gmail_filter_modul import gmail_je_pripojeny, gmail_stav_pripojenia

        stav = gmail_stav_pripojenia()
        if stav.get("stav") == "expirovany":
            return False
        return bool(gmail_je_pripojeny())
    except Exception:
        return False


def _gmail_kontrola_s_timeoutom(timeout_s: float) -> dict[str, Any]:
    """Ostré čítanie schránky v daemon vlákne. UI čaká najviac timeout_s."""
    vysledok: dict[str, Any] = {}

    def _beh() -> None:
        try:
            from moduly.gmail_filter_modul import skontroluj_schranku

            vysledok["data"] = skontroluj_schranku(dry_run=False)
        except Exception:
            vysledok["chyba"] = True

    vlakno = threading.Thread(target=_beh, daemon=True)
    vlakno.start()
    vlakno.join(float(timeout_s))
    if vlakno.is_alive():
        return _gmail_prazdny_vysledok("Kontrola e-mailov trvala príliš dlho.")
    data = vysledok.get("data")
    if isinstance(data, dict):
        return data
    return _gmail_prazdny_vysledok("Kontrola e-mailov sa nespustila.")


def _gmail_auto_kontrola() -> dict[str, Any]:
    """Jednorazové ostré čítanie po prvom vykreslení. Bez tokenu nespúšťa sieť."""
    try:
        from moduly.gmail_filter_modul import gmail_stav_pripojenia

        stav = gmail_stav_pripojenia()
    except Exception:
        stav = {"pripojeny": False, "sprava": "Gmail nie je pripojený."}
    if not stav.get("pripojeny"):
        return _gmail_prazdny_vysledok(str(stav.get("sprava") or "Gmail nie je pripojený."))
    if _gmail_ma_token() or _gmail_ma_secrets():
        return _gmail_kontrola_s_timeoutom(GMAIL_AUTO_TIMEOUT_S)
    return _gmail_prazdny_vysledok("Gmail nie je pripojený.")


def _gmail_dokonci_uvodnu_kontrolu() -> None:
    """Až po prvom vykreslení UI. Pri chybe alebo chýbajúcom tokene ticho preskočí."""
    if not st.session_state.get("gmail_ui_pripravene"):
        st.session_state["gmail_ui_pripravene"] = True
        st.rerun()
        return
    if st.session_state.get("gmail_dry_run_nacitane"):
        return
    st.session_state["gmail_dry_run_nacitane"] = True
    try:
        with st.spinner("Prebieha kontrola e-mailov…"):
            st.session_state["gmail_dry_run_vysledok"] = _gmail_auto_kontrola()
    except Exception:
        st.session_state["gmail_dry_run_vysledok"] = _gmail_prazdny_vysledok(
            "Kontrola e-mailov sa nespustila."
        )
    gmail_vysledok = st.session_state.get("gmail_dry_run_vysledok")
    if isinstance(gmail_vysledok, dict):
        try:
            from moduly.gmail_filter_modul import zapis_dopyty_z_vysledku

            if gmail_vysledok.get("pripojeny") is not False:
                zapis_dopyty_z_vysledku(gmail_vysledok)
        except Exception:
            pass
    st.rerun()


def _zobraz_blok_vynimky(dovody: list[str], kontext: str, uz_potvrdene: bool) -> bool:
    st.markdown(
        '<div class="etien-ho-check"><strong>Výnimka z pravidiel</strong><br>'
        + "<br>".join(dovody or ["Dopyt vyžaduje ručné odsúhlasenie výnimky."])
        + "</div>",
        unsafe_allow_html=True,
    )
    widget_key = _kluc_widgetu_vynimky(kontext)
    suhlas = st.checkbox(
        "Odsúhlasujem výnimku na tomto dopyte",
        key=widget_key,
    )
    st.session_state["chk_potvrd_vynimku"] = bool(suhlas)
    if uz_potvrdene and suhlas:
        st.caption("Výnimka je odsúhlasená pre aktuálny dátum a dopyt.")
    return bool(suhlas)


def _vypocitaj_kompletny_balík_sum(
    polozky_s_hodinami_a_sadzbou: list[tuple[str, float, float]],
    cas_cesta_h: float,
    kilometre_spolu: float,
    spotreba_l_100km: float,
    cena_paliva: float,
    ubytovanie: float,
    krajina_kod: str,
    korekcia: float = 0.0,
    uprava_ceny_casu_cesty: float = 0.0,
) -> dict[str, Any]:
    kraj = kod_krajiny(krajina_kod or "SR")
    mena = LEGISLATIVA.get(kraj, LEGISLATIVA["SR"])["mena"]
    cesta_c = max(0.0, _cislo(cas_cesta_h, 0.0))
    km_c = max(0.0, _cislo(kilometre_spolu, 0.0))
    ubyt_c = max(0.0, _cislo(ubytovanie, 0.0))

    suma_sluzba = round(
        sum(
            max(0.0, _cislo(hod, 0.0)) * max(0.0, _cislo(sadzba, 0.0))
            for naz, hod, sadzba in polozky_s_hodinami_a_sadzbou
            if str(naz or "").strip() and str(naz or "").strip() not in PRAZDNE_SLUZBY
        ),
        2,
    )
    ekonomika = vypocitaj_spolocnu_ekonomiku(
        krajina=kraj,
        suma_sluzby=suma_sluzba,
        hodiny_sluzby=sum(
            max(0.0, _cislo(hod, 0.0))
            for naz, hod, _sadzba in polozky_s_hodinami_a_sadzbou
            if str(naz or "").strip() and str(naz or "").strip() not in PRAZDNE_SLUZBY
        ),
        hodiny_cesty=cesta_c,
        kilometre_spolu=km_c,
        ubytovanie=ubyt_c,
        korekcia=0.0,
        uprava_ceny_casu_cesty=uprava_ceny_casu_cesty,
        spotreba_l_100km=spotreba_l_100km,
        cena_paliva=cena_paliva,
        palivovy_rezim=True,
    )
    suma_km = float(ekonomika["suma_km"])
    suma_cesta = float(ekonomika["suma_cesta"])
    celkova_suma = float(ekonomika["celkova_suma"])
    _ = sadzba_cesty_za_hodinu(kraj)

    return {
        "krajina": kraj,
        "mena": mena,
        "suma_sluzba": suma_sluzba,
        "suma_cesta": suma_cesta,
        "suma_km": suma_km,
        "suma_ubytovanie": round(ubyt_c, 2),
        "korekcia": 0.0,
        "uprava_ceny_casu_cesty": float(ekonomika.get("uprava_ceny_casu_cesty") or 0.0),
        "celkova_suma": celkova_suma,
        "ekonomika": ekonomika,
    }


def _spusti_tichy_predstartovy_audit(
    ciel: str,
    hodiny: float,
    cas_cesta_h: float,
    kilometre_spolu: float,
    ubytovanie: float,
    celkova_suma: float,
) -> list[str]:
    zavazne: list[str] = []
    if not str(ciel or "").strip():
        zavazne.append("Chýba Organizácia / partner – doplňte kľúčový údaj pred uložením.")
    if (
        _cislo(hodiny, 0.0) < 0
        or _cislo(cas_cesta_h, 0.0) < 0
        or _cislo(kilometre_spolu, 0.0) < 0
        or _cislo(ubytovanie, 0.0) < 0
    ):
        zavazne.append("Číselné údaje (hodiny, čas na ceste, km, ubytovanie) nesmú byť záporné.")
    if _cislo(kilometre_spolu, 0.0) > 0 and _cislo(cas_cesta_h, 0.0) == 0:
        zavazne.append("Zadané sú kilometre bez času na ceste – skontrolujte údaje pre výjazdy a kalendár.")
    if _cislo(hodiny, 0.0) == 0 and _cislo(cas_cesta_h, 0.0) == 0 and _cislo(celkova_suma, 0.0) == 0:
        zavazne.append("Chýba výkon aj výsledná suma – zadajte odpracované hodiny alebo parametre výjazdu.")
    if _chyba_trasy_bez_km():
        zavazne.append(
            "CHYBA_TRASY: cieľ je mimo východiska a chýbajú kilometre alebo trasa. "
            "Doplňte km ručne. Zhodné časy služby a cesty nie sú kompletný výjazd."
        )
    return zavazne


def prehraj_zvuk_vynimky(zapnute: bool) -> None:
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


def _zostav_prediktivny_navrh(
    conductor: EtienNeurosytemConductor,
    dotaz_text: str,
    vybrana_sluzba: str,
    sluzby_moznosti: list[str],
    preferovana_krajina: str | None = None,
) -> dict[str, Any] | None:
    cisty = str(dotaz_text or "").strip()
    if not cisty:
        return None
    rozpoznane_sluzby = _rozpoznaj_sluzby_zo_skratky_alebo_textu(
        cisty,
        predvolena=vybrana_sluzba if vybrana_sluzba in sluzby_moznosti else "Individuálna supervízia (SI)",
    )
    rozpoznana_sluzba = " + ".join(rozpoznane_sluzby)
    rozpoznany_datum = _rozparsuj_datum_z_textu(cisty)
    partner_cisty = _vycisti_partnera_zo_vstupu(cisty)

    odporucanie = None
    try:
        fn_rec = getattr(conductor, "recommend_for_partner", None)
        if callable(fn_rec):
            odporucanie = fn_rec(partner_cisty) or fn_rec(cisty)
    except Exception:
        odporucanie = None

    if isinstance(odporucanie, dict) and odporucanie:
        raw_sl = str(odporucanie.get("sluzba") or rozpoznana_sluzba).strip()
        sluzby_zoz = _rozpoznaj_sluzby_zo_skratky_alebo_textu(raw_sl, predvolena=rozpoznana_sluzba)
        sluzba_out = " + ".join(sluzby_zoz)
        kraj_out = (
            preferovana_krajina
            if preferovana_krajina in {"SR", "ČR"}
            else kod_krajiny(odporucanie.get("krajina") or partner_cisty or cisty)
        )
        hod_out = max(0.5, min(24.0, _cislo(odporucanie.get("hodiny"), 6.0)))
        km_out = max(0.0, _cislo(odporucanie.get("km"), 0.0))
        nakl_out = vypocitaj_naklady(kraj_out, _zakladna_sluzba_pre_cennik(sluzba_out), hod_out, km_out, spatocna=False)
        cesta_out = round(
            max(
                0.0,
                min(
                    24.0,
                    _cislo(
                        odporucanie.get("cas_cesta_h"),
                        nakl_out.get("hodiny_cesty") or _odhadni_cas_cesty_z_km(km_out),
                    ),
                ),
            ),
            1,
        )
        ubyt_out = max(0.0, _cislo(odporucanie.get("ubytovanie_eur"), 0.0))
        return {
            "partner": str(odporucanie.get("partner") or partner_cisty or cisty).strip(),
            "sluzba": sluzba_out,
            "sluzby_zoznam": sluzby_zoz,
            "datum_akcie": rozpoznany_datum,
            "hodiny": hod_out,
            "km": km_out,
            "cas_cesta_h": cesta_out,
            "ubytovanie_eur": ubyt_out,
            "krajina": kraj_out,
            "mena": LEGISLATIVA.get(kraj_out, LEGISLATIVA["SR"])["mena"],
        }

    kontext_cmd = rozpoznej_kontext_lokality(partner_cisty or cisty)
    kraj_cmd = (
        preferovana_krajina
        if preferovana_krajina in {"SR", "ČR"}
        else kod_krajiny(kontext_cmd.get("krajina") or partner_cisty or cisty)
    )
    km_cmd = float(km_tam_jednosmerne(partner_cisty or cisty) or 0.0)
    hod_cmd = 6.0
    km_cmd_spolu = km_efektivne(km_cmd, True) if km_cmd > 0.0 else 0.0
    nakl_cmd = vypocitaj_naklady(kraj_cmd, _zakladna_sluzba_pre_cennik(rozpoznana_sluzba), hod_cmd, km_cmd, spatocna=True)
    cesta_cmd = round(
        _cislo(nakl_cmd.get("hodiny_cesty"), _odhadni_cas_cesty_z_km(km_cmd_spolu)),
        1,
    )
    return {
        "partner": partner_cisty or cisty,
        "sluzba": rozpoznana_sluzba,
        "sluzby_zoznam": rozpoznane_sluzby,
        "datum_akcie": rozpoznany_datum,
        "hodiny": hod_cmd,
        "km": km_cmd_spolu,
        "cas_cesta_h": cesta_cmd,
        "ubytovanie_eur": 0.0,
        "krajina": kraj_cmd,
        "mena": LEGISLATIVA.get(kraj_cmd, LEGISLATIVA["SR"])["mena"],
    }


def _inicializuj_riadky_sluzieb(
    sluzby_zoz: list[str],
    celkove_hodiny: float,
    krajina_kod: str,
    sluzby_moznosti: list[str],
) -> None:
    ciste_zoz = [s for s in sluzby_zoz if s and s not in PRAZDNE_SLUZBY]
    if not ciste_zoz:
        ciste_zoz = [sluzby_moznosti[0]]

    for pol in ciste_zoz:
        if pol not in sluzby_moznosti:
            extra = st.session_state.setdefault(CUSTOM_SERVICES_KEY, [])
            if pol not in extra:
                extra.append(pol)

    ponuka = _ziskaj_sluzby_moznosti()
    hod_spolu = max(0.0, min(24.0, round(_cislo(celkove_hodiny, 6.0), 1)))
    podiel = round(hod_spolu / max(1, len(ciste_zoz)), 1)

    rows: list[dict[str, Any]] = []
    for idx, sl_raw in enumerate(ciste_zoz):
        sl_val = sl_raw if sl_raw in ponuka else ponuka[0]
        if idx < len(ciste_zoz) - 1:
            h_val = podiel
        else:
            h_val = round(max(0.0, hod_spolu - podiel * (len(ciste_zoz) - 1)), 1)
        s_val = _predvolena_sadzba_pre_sluzbu(sl_val, krajina_kod)
        row_id = f"srv_{idx}_{datetime.now().strftime('%H%M%S%f')}"
        rows.append({"id": row_id, "sluzba": sl_val, "hodiny": h_val, "sadzba": s_val})
        st.session_state[f"row_sluzba_{row_id}"] = sl_val
        st.session_state[f"row_hodiny_{row_id}"] = h_val
        st.session_state[f"row_sadzba_{row_id}"] = s_val

    st.session_state[SERVICE_ROWS_KEY] = rows


def _aktualny_sucet_hodin_z_riadkov() -> float:
    rows = st.session_state.get(SERVICE_ROWS_KEY) or []
    total = 0.0
    for idx, r in enumerate(rows):
        rid = str(r.get("id") or f"srv_{idx}")
        total += max(0.0, _cislo(st.session_state.get(f"row_hodiny_{rid}", r.get("hodiny")), 0.0))
    return round(total, 1)


def _pridaj_riadok_sluzby() -> None:
    _oznac_manualne_pole("sluzba")
    ponuka = _ziskaj_sluzby_moznosti()
    kraj_kod = _aktualna_krajina_kod()
    rows = st.session_state.get(SERVICE_ROWS_KEY)
    if not isinstance(rows, list) or not rows:
        rows = []
    pouzite = {str(st.session_state.get(f"row_sluzba_{r['id']}") or r.get("sluzba") or "") for r in rows}
    dalsia_sluzba = next((s for s in ponuka if s not in pouzite), ponuka[min(len(rows), len(ponuka) - 1)])
    nova_sadzba = _predvolena_sadzba_pre_sluzbu(dalsia_sluzba, kraj_kod)
    row_id = f"srv_{len(rows)}_{datetime.now().strftime('%H%M%S%f')}"
    rows.append({"id": row_id, "sluzba": dalsia_sluzba, "hodiny": 1.0, "sadzba": nova_sadzba})
    st.session_state[f"row_sluzba_{row_id}"] = dalsia_sluzba
    st.session_state[f"row_hodiny_{row_id}"] = 1.0
    st.session_state[f"row_sadzba_{row_id}"] = nova_sadzba
    st.session_state[SERVICE_ROWS_KEY] = rows
    _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())


def _odstran_riadok_sluzby(row_id: str) -> None:
    _oznac_manualne_pole("sluzba")
    rows = st.session_state.get(SERVICE_ROWS_KEY)
    if not isinstance(rows, list) or len(rows) <= 1:
        return
    nove = [r for r in rows if r.get("id") != row_id]
    if nove:
        st.session_state[SERVICE_ROWS_KEY] = nove
        _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())


def _manualne_polia() -> set[str]:
    raw = st.session_state.get(PREDVOLBA_MANUAL_KEY) or []
    if not isinstance(raw, (list, set, tuple)):
        return set()
    return {str(x) for x in raw}


def _oznac_manualne_pole(pole: str) -> None:
    pola = _manualne_polia()
    pola.add(str(pole))
    st.session_state[PREDVOLBA_MANUAL_KEY] = sorted(pola)


def _on_riadok_sluzba_change(row_id: str) -> None:
    _oznac_manualne_pole("sluzba")
    sl_val = str(st.session_state.get(f"row_sluzba_{row_id}") or "Individuálna supervízia (SI)")
    kraj_kod = _aktualna_krajina_kod()
    st.session_state[f"row_sadzba_{row_id}"] = _predvolena_sadzba_pre_sluzbu(sl_val, kraj_kod)


def _on_riadok_hodiny_change() -> None:
    _oznac_manualne_pole("hodiny")
    _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())


def _on_riadok_sadzba_change(row_id: str) -> None:
    kraj_kod = _aktualna_krajina_kod()
    st.session_state[f"row_sadzba_{row_id}"] = _zaokruhli_cenu_za_hodinu(
        st.session_state.get(f"row_sadzba_{row_id}"),
        kraj_kod,
    )


def _vykresli_riadok_sluzby(
    *,
    idx_r: int,
    rid: str,
    sluzby_moznosti: list[str],
    kraj_kod: str,
    mena_kod: str,
    sym_kod: str,
    moze_zmazat: bool,
) -> tuple[str, float, float]:
    c_sl, c_hd, c_sz, c_sub, c_del = st.columns(
        [2.3, 0.85, 1.1, 1.0, 0.42],
        vertical_alignment="bottom",
        gap="small",
        wrap=True,
    )
    sl_sel = c_sl.selectbox(
        f"Služba {idx_r + 1}",
        sluzby_moznosti,
        key=f"row_sluzba_{rid}",
        on_change=_on_riadok_sluzba_change,
        args=(rid,),
    )
    hd_val = c_hd.number_input(
        "Hodiny (h)",
        min_value=0.0,
        max_value=24.0,
        step=0.5,
        key=f"row_hodiny_{rid}",
        on_change=_on_riadok_hodiny_change,
    )
    sz_val = c_sz.number_input(
        f"Cena / 1h ({sym_kod})",
        min_value=0.0,
        step=_krok_ceny_za_hodinu(kraj_kod),
        format=_format_ceny_za_hodinu(kraj_kod),
        key=f"row_sadzba_{rid}",
        on_change=_on_riadok_sadzba_change,
        args=(rid,),
    )
    desatiny = 0 if mena_kod == "CZK" else 2
    medzisucet_r = round(
        max(0.0, _cislo(hd_val, 0.0)) * max(0.0, _cislo(sz_val, 0.0)),
        desatiny,
    )
    c_sub.markdown(
        f'<div class="etien-line-subtotal">{peniaze(medzisucet_r, mena_kod)}</div>',
        unsafe_allow_html=True,
    )
    if moze_zmazat:
        c_del.button(
            "✕",
            key=f"btn_del_row_{rid}",
            help="Odstrániť tento riadok služby",
            on_click=_odstran_riadok_sluzby,
            args=(rid,),
        )
    else:
        c_del.markdown(
            '<div class="service-row-del-spacer" aria-hidden="true"></div>',
            unsafe_allow_html=True,
        )
    return str(sl_sel), max(0.0, _cislo(hd_val, 0.0)), max(0.0, _cislo(sz_val, 0.0))


def _on_sluzba_od_change() -> None:
    _oznac_manualne_pole("casy")
    _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())


def _on_sluzba_do_change() -> None:
    _oznac_manualne_pole("casy")
    _oznac_manualne_pole("hodiny")
    sl_od = st.session_state.get("form_sluzba_od") or time(9, 0)
    sl_do = st.session_state.get("form_sluzba_do") or time(15, 0)
    trvanie = _rozdiel_casov_v_hodinach(sl_od, sl_do)
    rows = st.session_state.get(SERVICE_ROWS_KEY) or []
    if len(rows) == 1:
        rid = str(rows[0].get("id"))
        st.session_state[f"row_hodiny_{rid}"] = round(max(0.0, min(24.0, trvanie)), 1)
    _prepocitaj_casy_sluzby_a_cesty(
        _aktualny_sucet_hodin_z_riadkov(),
        prepis_koniec_sluzby=False,
    )


def _nastav_cas_cesty_z_jednosmerneho(cas_jednosmerne_h: float, tam_a_spat: bool) -> None:
    st.session_state["form_cas_jednosmerne_h"] = max(0.0, _cislo(cas_jednosmerne_h, 0.0))
    st.session_state["form_cesta"] = cas_efektivne(st.session_state["form_cas_jednosmerne_h"], tam_a_spat)


def _on_km_alebo_rezim_change() -> None:
    _oznac_manualne_pole("km")
    st.session_state["form_km_zdroj"] = ZDROJ_RUCNE
    st.session_state["form_km_zdroj_povodny"] = ZDROJ_RUCNE
    tam_a_spat = bool(st.session_state.get("form_km_tam_a_spat", False))
    km_spolu = _aktualne_km_spolu()
    if "cesta" not in _manualne_polia():
        cas_jedno = max(0.0, _cislo(st.session_state.get("form_cas_jednosmerne_h"), 0.0))
        if cas_jedno > 0.0:
            _nastav_cas_cesty_z_jednosmerneho(cas_jedno, tam_a_spat)
        else:
            st.session_state["form_cesta"] = _odhadni_cas_cesty_z_km(km_spolu) if km_spolu > 0.0 else 0.0
    if "casy" not in _manualne_polia():
        _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())


def _on_tam_a_spat_change() -> None:
    tam_a_spat = bool(st.session_state.get("form_km_tam_a_spat", False))
    cas_jedno = max(0.0, _cislo(st.session_state.get("form_cas_jednosmerne_h"), 0.0))
    if "cesta" not in _manualne_polia() and cas_jedno > 0.0:
        _nastav_cas_cesty_z_jednosmerneho(cas_jedno, tam_a_spat)
    elif "cesta" not in _manualne_polia():
        km_spolu = _aktualne_km_spolu()
        st.session_state["form_cesta"] = _odhadni_cas_cesty_z_km(km_spolu) if km_spolu > 0.0 else 0.0
    if "casy" not in _manualne_polia():
        _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())


def _on_cesta_hodiny_change() -> None:
    _oznac_manualne_pole("cesta")
    tam_a_spat = bool(st.session_state.get("form_km_tam_a_spat", False))
    cas_ui = max(0.0, _cislo(st.session_state.get("form_cesta"), 0.0))
    st.session_state["form_cas_jednosmerne_h"] = round(cas_ui / 2.0, 2) if tam_a_spat else cas_ui
    st.session_state["form_km_zdroj"] = ZDROJ_RUCNE
    if "casy" not in _manualne_polia():
        _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())


def _on_casy_cesty_change() -> None:
    _oznac_manualne_pole("casy")


def _on_vychodisko_change() -> None:
    _oznac_manualne_pole("vychodisko")


def _on_ubyt_change() -> None:
    _oznac_manualne_pole("ubyt")


def _on_uprava_ceny_cesty_change() -> None:
    _oznac_manualne_pole("uprava_cesta")


def _on_spotreba_change() -> None:
    _oznac_manualne_pole("palivo")


def _on_cena_paliva_change() -> None:
    _oznac_manualne_pole("palivo")


def _predvolene_palivo(kraj_kod: str) -> tuple[str, float]:
    paliva = REFERENCNE_CENY_PALIV.get(kraj_kod, REFERENCNE_CENY_PALIV["SR"])
    nazov = DEFAULT_PALIVO_TYP.get(kraj_kod, DEFAULT_PALIVO_TYP["SR"])
    if nazov not in paliva:
        nazov = next(iter(paliva.keys()))
    return nazov, float(paliva[nazov])


def _km_tam_pre_miesto(miesto: str) -> float | None:
    vysledok = najdi_trasu_pre_obec(
        miesto,
        _aktualna_krajina_kod(),
        vychodisko=str(st.session_state.get("form_vychodisko") or "Bratislava").strip() or "Bratislava",
    )
    if not vysledok.get("najdene"):
        return None
    km = max(0.0, _cislo(vysledok.get("km_jednosmerne"), 0.0))
    if km > 0.0:
        st.session_state["form_km_zdroj"] = str(vysledok.get("zdroj") or ZDROJ_RUCNE)
        st.session_state["form_km_zdroj_povodny"] = str(
            vysledok.get("zdroj_povodny") or vysledok.get("zdroj") or ZDROJ_RUCNE
        )
        st.session_state["form_cas_jednosmerne_h"] = max(0.0, _cislo(vysledok.get("cas_jednosmerne_h"), 0.0))
        return km
    return None


def _uzol_trasy(text: str) -> str:
    najdene = najdi_trasu(text)
    if najdene:
        return str(najdene[0]).strip().casefold()
    return str(text or "").strip().casefold()


def _km_useku(odkial: str, kam: str) -> float | None:
    u1 = _uzol_trasy(odkial)
    u2 = _uzol_trasy(kam)
    if not u1 or not u2:
        return None
    if u1 == u2:
        return 0.0
    if (u1, u2) in MEDZI_UZLY_KM:
        return float(MEDZI_UZLY_KM[(u1, u2)])
    if (u2, u1) in MEDZI_UZLY_KM:
        return float(MEDZI_UZLY_KM[(u2, u1)])
    km1 = float(KM_TAM.get(u1, 0)) / 2.0
    km2 = float(KM_TAM.get(u2, 0)) / 2.0
    if "bratislav" in u1 and km2 > 0:
        return km2
    if "bratislav" in u2 and km1 > 0:
        return km1
    if km1 > 0 and km2 > 0:
        return max(15.0, abs(km2 - km1))
    return None


def _ciel_pre_trasu() -> str:
    mesto = str(st.session_state.get("form_miesto_akcie") or "").strip()
    org = str(st.session_state.get("form_miesto") or "").strip()
    return mesto or org


def _body_retaze() -> list[str]:
    start = str(st.session_state.get("form_vychodisko") or "Bratislava").strip() or "Bratislava"
    ciel = _ciel_pre_trasu()
    body = [start]
    for bod in _medzizastavky_ciste() + ([ciel] if ciel else []):
        if bez_diakritiky(bod) != bez_diakritiky(body[-1]):
            body.append(bod)
    if len(body) < 2:
        return body
    if bool(st.session_state.get(NAVRAT_KEY, True)) and bez_diakritiky(body[-1]) != bez_diakritiky(body[0]):
        body.append(body[0])
    return body


def _odhad_km_retaze() -> float | None:
    """Súčet úsekov z tabuľky. None = jeden cieľ, nech platí Tam a späť."""
    if not _medzizastavky_ciste():
        return None
    body = _body_retaze()
    if len(body) < 2:
        return 0.0
    spolu = 0.0
    for idx in range(len(body) - 1):
        usek = _km_useku(body[idx], body[idx + 1])
        if usek is None:
            return 0.0
        spolu += usek
    return round(spolu, 1)


def _chyba_trasy_bez_km() -> bool:
    if _aktualne_km_spolu() > 0.0:
        return False
    start = str(st.session_state.get("form_vychodisko") or "Bratislava").strip().casefold()
    ciel = _ciel_pre_trasu()
    if ciel and ciel.casefold() != start:
        return True
    return any(bod.casefold() != start for bod in _medzizastavky_ciste())


def _uvolni_km_pre_trasu() -> None:
    pola = _manualne_polia()
    if "km" in pola:
        pola.discard("km")
        st.session_state[PREDVOLBA_MANUAL_KEY] = sorted(pola)


def _aktualizuj_menu_a_legislativu(*, prepis_palivo: bool = True) -> None:
    kraj_kod = _aktualna_krajina_kod()
    info = LEGISLATIVA.get(kraj_kod, LEGISLATIVA["SR"])
    st.session_state["form_mena"] = str(info.get("mena") or ("CZK" if kraj_kod == "ČR" else "EUR"))
    rows = st.session_state.get(SERVICE_ROWS_KEY)
    if isinstance(rows, list):
        for r in rows:
            rid = r.get("id")
            if rid:
                sl_val = str(st.session_state.get(f"row_sluzba_{rid}") or r.get("sluzba") or "Individuálna supervízia (SI)")
                st.session_state[f"row_sadzba_{rid}"] = _predvolena_sadzba_pre_sluzbu(sl_val, kraj_kod)

    if prepis_palivo:
        nazov, cena = _predvolene_palivo(kraj_kod)
        st.session_state["form_palivo_typ"] = nazov
        st.session_state["form_cena_paliva"] = cena
        st.session_state["form_spotreba_100km"] = DEFAULT_SPOTREBA_L_100KM


def _spusti_trasovanie_z_formulara(*, prepis_km: bool = True, prepis_cestu: bool = True, prepis_casy: bool = True) -> None:
    """Doplní km z tabuľky trás. Pri reťazi bodov nenasobí ×2; pri 0 km nechá ručný vstup."""
    km_retaze = _odhad_km_retaze()
    if km_retaze is not None:
        if prepis_km:
            st.session_state["form_km"] = float(km_retaze)
            st.session_state["form_km_tam_a_spat"] = False
    else:
        miesto = _ciel_pre_trasu()
        km_najdene = _km_tam_pre_miesto(miesto) if miesto else None
        if prepis_km and km_najdene is not None:
            st.session_state["form_km"] = float(km_najdene)
            st.session_state["form_km_tam_a_spat"] = True
        elif prepis_km and miesto:
            st.session_state["form_km"] = 0.0
            st.session_state["form_km_zdroj"] = ZDROJ_RUCNE
            st.session_state["form_km_zdroj_povodny"] = ZDROJ_RUCNE
            st.session_state["form_cas_jednosmerne_h"] = 0.0
    km_spolu = _aktualne_km_spolu()
    if prepis_cestu:
        if km_spolu <= 0.0:
            st.session_state["form_cesta"] = 0.0
            st.session_state["form_cas_jednosmerne_h"] = 0.0
        else:
            cas_jedno = max(0.0, _cislo(st.session_state.get("form_cas_jednosmerne_h"), 0.0))
            tam_a_spat = bool(st.session_state.get("form_km_tam_a_spat", False)) and not _medzizastavky_ciste()
            if cas_jedno > 0.0:
                _nastav_cas_cesty_z_jednosmerneho(cas_jedno, tam_a_spat)
            else:
                st.session_state["form_cesta"] = _odhadni_cas_cesty_z_km(km_spolu)
    if prepis_casy:
        _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())


def _on_krajina_alebo_palivo_change() -> None:
    _aktualizuj_menu_a_legislativu()
    _spusti_trasovanie_z_formulara(prepis_km=True)


def _pridaj_medzizastavku() -> None:
    zoznam = _medzizastavky_zaznamy()
    if len(zoznam) >= 4:
        return
    zid = f"cez_{datetime.now().strftime('%H%M%S%f')}"
    zoznam.append({"id": zid, "nazov": ""})
    st.session_state[CEZ_KEY] = zoznam
    st.session_state.setdefault(NAVRAT_KEY, True)


def _zmaz_medzizastavku(zid: str) -> None:
    zoznam = [z for z in _medzizastavky_zaznamy() if z["id"] != zid]
    st.session_state[CEZ_KEY] = zoznam
    st.session_state.pop(f"form_cez_{zid}", None)
    _uvolni_km_pre_trasu()
    _spusti_trasovanie_z_formulara(prepis_km=True)


def _on_cez_change(zid: str) -> None:
    zoznam = _medzizastavky_zaznamy()
    nazov = str(st.session_state.get(f"form_cez_{zid}") or "").strip()
    for z in zoznam:
        if z["id"] == zid:
            z["nazov"] = nazov
    st.session_state[CEZ_KEY] = zoznam
    _uvolni_km_pre_trasu()
    _spusti_trasovanie_z_formulara(prepis_km=True)


def _on_navrat_change() -> None:
    _uvolni_km_pre_trasu()
    _spusti_trasovanie_z_formulara(prepis_km=True)


def _vycisti_medzizastavky() -> None:
    for z in _medzizastavky_zaznamy():
        st.session_state.pop(f"form_cez_{z['id']}", None)
    st.session_state[CEZ_KEY] = []
    st.session_state[NAVRAT_KEY] = True


def _sluzba_z_textu_zaznamu(text: str, fallback: str, moznosti: list[str]) -> str:
    low = str(text or "").casefold()
    for kod in moznosti:
        if kod and kod.casefold() in low:
            return kod
    if "(ss)" in low or "skupinov" in low:
        for kod in moznosti:
            if "SS" in kod:
                return kod
    if "(si)" in low or "individu" in low:
        for kod in moznosti:
            if "SI" in kod:
                return kod
    return fallback


def _posledny_zaznam_dopytu(miesto: str) -> dict[str, Any] | None:
    """Len čítanie. Posledný dopyt s rovnakým cieľom, inak None."""
    ciel = str(miesto or "").strip()
    if not ciel:
        return None
    try:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, miesto, krajina, sluzby, hodiny, km, ubytovanie, cestovny_cas
                FROM dopyty
                WHERE lower(trim(coalesce(miesto, ''))) = lower(trim(?))
                ORDER BY id DESC
                LIMIT 1
                """,
                (ciel,),
            ).fetchone()
    except Exception:
        return None
    if not row or not hasattr(row, "keys"):
        return None
    return {str(k): row[k] for k in row.keys()}


def _dopln_riadky_predvolby(sluzba: str | None, hodiny: float | None, kraj: str, moznosti: list[str]) -> None:
    rows = st.session_state.get(SERVICE_ROWS_KEY)
    if not isinstance(rows, list) or len(rows) != 1:
        return
    rid = rows[0].get("id")
    if not rid:
        return
    if sluzba:
        rows[0]["sluzba"] = sluzba
        st.session_state[f"row_sluzba_{rid}"] = sluzba
        sadzba = _predvolena_sadzba_pre_sluzbu(sluzba, kraj)
        rows[0]["sadzba"] = sadzba
        st.session_state[f"row_sadzba_{rid}"] = sadzba
    if hodiny is not None:
        h_val = max(0.0, min(24.0, round(float(hodiny), 1)))
        rows[0]["hodiny"] = h_val
        st.session_state[f"row_hodiny_{rid}"] = h_val
    st.session_state[SERVICE_ROWS_KEY] = rows
    _ = moznosti


def _nastav_krajinu_rychlo(kod: str) -> None:
    kraj = "ČR" if str(kod or "").strip().upper() in {"CZ", "ČR", "CR", "CZK"} else "SR"
    st.session_state["form_krajina_sel"] = kraj
    _on_krajina_alebo_palivo_change()


def _aplikuj_rychlu_predvolbu_formulara(nazov: str) -> None:
    data = dict(RYCHLE_SABLONY.get(str(nazov or "").strip()) or {})
    if not data:
        return
    kraj = "ČR" if str(data.get("krajina") or "").strip().upper() in {"CZ", "ČR", "CR", "CZK"} else "SR"
    moznosti = _ziskaj_sluzby_moznosti()
    miesto = str(data.get("miesto") or data.get("partner") or "").strip()
    manual = _manualne_polia()
    zaznam = _posledny_zaznam_dopytu(miesto)
    sluzba = str(data.get("sluzba") or moznosti[0]).strip()
    hodiny = max(0.0, min(24.0, _cislo(data.get("hodiny"), 6.0)))
    km = max(0.0, _cislo(data.get("vzdialenost_km"), 0.0))
    km_hist = 0.0
    trasa_sablony = najdi_trasu(miesto)
    if trasa_sablony:
        km_hist = max(0.0, _cislo(trasa_sablony[1], 0.0))
    if bool(data.get("tam_a_spat", True)) and km_hist > 0.0 and abs(km - km_hist) < 0.01:
        km = round(km_hist / 2.0, 1)
    km_je_spolu = False
    cesta_db: float | None = None
    if zaznam:
        sluzba = _sluzba_z_textu_zaznamu(str(zaznam.get("sluzby") or ""), sluzba, moznosti)
        hod_db = _cislo(zaznam.get("hodiny"), 0.0)
        if hod_db > 0.0:
            hodiny = max(0.0, min(24.0, hod_db))
        km_info = km_zo_stareho_zaznamu({**zaznam, "km_je_spolu": True})
        km_db = _cislo(km_info.get("km_spolu"), 0.0)
        if km_db > 0.0:
            km = km_db
            km_je_spolu = True
        cesta_raw = _cislo(zaznam.get("cestovny_cas"), 0.0)
        if cesta_raw > 0.0:
            cesta_db = max(0.0, min(24.0, cesta_raw))
    st.session_state["cmd_dotaz_in"] = miesto
    st.session_state["form_miesto"] = miesto
    st.session_state["form_miesto_akcie"] = miesto
    st.session_state.pop(AKTIVNY_DOPYT_ID_KEY, None)
    st.session_state["form_krajina_sel"] = kraj
    if "vychodisko" not in manual:
        st.session_state["form_vychodisko"] = "Bratislava"
    rows_teraz = st.session_state.get(SERVICE_ROWS_KEY) or []
    viac_riadkov = isinstance(rows_teraz, list) and len(rows_teraz) > 1
    if viac_riadkov or "sluzba" in manual or "hodiny" in manual:
        if not viac_riadkov:
            _dopln_riadky_predvolby(
                None if "sluzba" in manual else sluzba,
                None if "hodiny" in manual else hodiny,
                kraj,
                moznosti,
            )
    else:
        _inicializuj_riadky_sluzieb([sluzba], hodiny, kraj, moznosti)
    if "km" not in manual:
        st.session_state["form_km"] = km
        st.session_state["form_km_tam_a_spat"] = False if km_je_spolu else bool(data.get("tam_a_spat", True))
    if zaznam and "ubyt" not in manual:
        st.session_state["form_ubyt"] = max(0.0, _cislo(zaznam.get("ubytovanie"), 0.0))
    st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
    _vycisti_medzizastavky()
    _aktualizuj_menu_a_legislativu(prepis_palivo="palivo" not in manual)
    pouzi_cestu_db = cesta_db is not None and "cesta" not in manual and _aktualne_km_spolu() > 0.0
    _spusti_trasovanie_z_formulara(
        prepis_km=False,
        prepis_cestu="cesta" not in manual and not pouzi_cestu_db,
        prepis_casy="casy" not in manual,
    )
    if pouzi_cestu_db:
        st.session_state["form_cesta"] = float(cesta_db)
        if "casy" not in manual:
            _prepocitaj_casy_sluzby_a_cesty(_aktualny_sucet_hodin_z_riadkov())
    preskocene = [
        stitok
        for nazov_pola, stitok in (
            ("km", "km"),
            ("cesta", "čas cesty"),
            ("hodiny", "hodiny"),
            ("sluzba", "služba"),
            ("ubyt", "ubytovanie"),
            ("uprava_cesta", "úprava ceny cesty"),
            ("palivo", "palivo"),
            ("vychodisko", "východisko"),
            ("casy", "časy"),
        )
        if nazov_pola in manual or (viac_riadkov and nazov_pola == "sluzba")
    ]
    zdroj = "posledný záznam z DB" if zaznam else "predvolený fallback"
    text = f"{miesto} · {zdroj}"
    if preskocene:
        text += " · ručné úpravy ostali: " + ", ".join(preskocene)
    st.session_state[PREDVOLBA_STAV_KEY] = text


def _on_typ_paliva_change() -> None:
    _oznac_manualne_pole("palivo")
    kraj_kod = _aktualna_krajina_kod()
    paliva = REFERENCNE_CENY_PALIV.get(kraj_kod, REFERENCNE_CENY_PALIV["SR"])
    vybrany = str(st.session_state.get("form_palivo_typ") or "")
    if vybrany in paliva:
        st.session_state["form_cena_paliva"] = float(paliva[vybrany])


def _vycisti_kartu_dopytu() -> None:
    ponuka = _ziskaj_sluzby_moznosti()
    kraj_default = "SR"
    prvy_p, predvolena_cena = _predvolene_palivo(kraj_default)
    st.session_state["cmd_dotaz_in"] = ""
    st.session_state["form_datum_akcie"] = datetime.now().date()
    st.session_state["form_krajina_sel"] = kraj_default
    st.session_state["form_miesto"] = ""
    st.session_state["form_vychodisko"] = "Bratislava"
    st.session_state["form_sluzba_od"] = time(9, 0)
    _inicializuj_riadky_sluzieb([ponuka[0]], 6.0, kraj_default, ponuka)
    st.session_state["form_km"] = 0.0
    st.session_state["form_km_tam_a_spat"] = False
    st.session_state["form_cesta"] = 0.0
    _vycisti_medzizastavky()
    st.session_state["form_spotreba_100km"] = DEFAULT_SPOTREBA_L_100KM
    st.session_state["form_palivo_typ"] = prvy_p
    st.session_state["form_cena_paliva"] = predvolena_cena
    st.session_state["form_mena"] = "EUR"
    st.session_state["form_korekcia"] = 0.0
    st.session_state["form_uprava_ceny_cesty"] = 0.0
    st.session_state["form_ubyt"] = 0.0
    st.session_state["chk_potvrd_vynimku"] = False
    st.session_state[VYNIMKA_KONTEXT_KEY] = ""
    st.session_state.pop(AKTIVNY_DOPYT_ID_KEY, None)
    st.session_state.pop("form_preview_email", None)
    st.session_state.pop("form_preview_telefon", None)
    st.session_state["form_kontakt_email"] = ""
    st.session_state["form_kontakt_telefon"] = ""
    st.session_state["form_miesto_akcie"] = ""
    st.session_state["form_poznamka"] = ""
    st.session_state.pop("etien_preview_kanal_stav", None)
    st.session_state.pop(VYNIMKA_KEEP_PREFILL_KEY, None)
    st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
    st.session_state.pop(LAST_AUTO_PARTNER_SIG_KEY, None)
    st.session_state.pop(LAST_AUTO_PARTNER_INFO_KEY, None)
    st.session_state.pop(PREDVOLBA_MANUAL_KEY, None)
    st.session_state.pop(PREDVOLBA_STAV_KEY, None)
    _prepocitaj_casy_sluzby_a_cesty(6.0)


def _aplikuj_navrh_do_policok_karty(
    navrh: dict[str, Any],
    sluzby_moznosti: list[str],
    aktualizuj_miesto: bool = True,
) -> None:
    sluzba_v = str(navrh.get("sluzba") or "Individuálna supervízia (SI)").strip()
    sluzby_zoz = navrh.get("sluzby_zoznam") if isinstance(navrh.get("sluzby_zoznam"), list) else [sluzba_v]
    kraj_v = kod_krajiny(navrh.get("krajina") or "SR")
    hod_v = max(0.0, min(24.0, _cislo(navrh.get("hodiny"), 6.0)))

    st.session_state["form_krajina_sel"] = kraj_v
    parsed_navrh = ako_datum(navrh.get("datum_akcie")) or najdi_datum_v_texte(navrh.get("datum_akcie"))
    if parsed_navrh is not None:
        st.session_state["form_datum_akcie"] = parsed_navrh
    if aktualizuj_miesto and navrh.get("partner"):
        st.session_state["form_miesto"] = str(navrh["partner"]).strip()

    _inicializuj_riadky_sluzieb(sluzby_zoz, hod_v, kraj_v, sluzby_moznosti)
    st.session_state["form_km_tam_a_spat"] = False
    st.session_state["form_km"] = max(0.0, _cislo(navrh.get("km"), 0.0))
    st.session_state["form_cesta"] = max(0.0, min(24.0, _cislo(navrh.get("cas_cesta_h"), 1.5)))
    st.session_state["form_ubyt"] = max(0.0, _cislo(navrh.get("ubytovanie_eur"), 0.0))
    st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
    _prepocitaj_casy_sluzby_a_cesty(hod_v)


def prenes_dopyt_do_etien_command(polozka: dict[str, Any], prepni_na_mostik: bool = True) -> None:
    d = polozka if isinstance(polozka, dict) else {}
    kraj = kod_krajiny(d.get("krajina") or d.get("mena") or d.get("miesto") or d.get("partner") or "SR")
    info = LEGISLATIVA.get(kraj, LEGISLATIVA["SR"])
    hod = max(0.0, _cislo(d.get("hodiny"), 6.0))
    km_v = max(0.0, _cislo(d.get("km"), 0.0))
    sluzba_raw = str(d.get("sluzby") or d.get("sluzba") or "Individuálna supervízia (SI)").strip()
    sluzba_norm = _rozpoznaj_sluzbu_zo_skratky_alebo_textu(sluzba_raw, predvolena="Individuálna supervízia (SI)")
    nakl = vypocitaj_naklady(
        krajina=kraj,
        sluzba=_zakladna_sluzba_pre_cennik(sluzba_norm),
        hodiny_sluzby=hod,
        km_tam=km_v,
        spatocna=False,
    )
    ciel_id = d.get("id")
    aktivny = st.session_state.get(AKTIVNY_DOPYT_ID_KEY)
    if _karta_je_rozpracovana() and str(aktivny or "") != str(ciel_id or ""):
        st.session_state[FRAGMENT_AKCIA_KEY] = (
            f"Rozpracovaná karta ostáva. Prenos dopytu #{ciel_id} sa nepoužil."
        )
        return
    st.session_state[FRAGMENT_AKCIA_KEY] = f"Do karty je prenesený dopyt #{ciel_id}."
    stav_txt = str(d.get("stav") or "").upper()
    vyn_potvrdena = bool(
        d.get("vynimka_potvrdena", False) or ("VÝNIMKA" in stav_txt) or ("VYNIMKA" in stav_txt)
    )
    payload = {
        "partner": str(d.get("org") or d.get("partner") or d.get("organizacia") or d.get("miesto") or "").strip(),
        "miesto": str(d.get("miesto") or d.get("partner") or "").strip(),
        "org": str(d.get("org") or d.get("partner") or d.get("organizacia") or "").strip(),
        "sluzba": sluzba_norm,
        "datum_akcie": str(d.get("datum_akcie") or d.get("datum") or datetime.now().date().isoformat())[:10],
        "hodiny": hod,
        "km": km_v,
        "cas_cesta_h": round(_cislo(d.get("cas_cesta_h") or d.get("hodiny_cesta"), nakl.get("hodiny_cesty", 1.5)), 1),
        "ubytovanie_eur": max(0.0, _cislo(d.get("ubytovanie_eur") or d.get("ubytovanie"), 0.0)),
        "krajina": kraj,
        "mena": info["mena"],
        "vynimka_potvrdena": vyn_potvrdena,
        "dopyt_id": d.get("id"),
        "email": str(d.get("email") or "").strip(),
        "telefon": str(d.get("telefon") or "").strip(),
        "cas": str(d.get("cas") or "").strip(),
        "poznamka": str(d.get("poznamka") or "").strip(),
        "miesto_akcie": str(d.get("miesto_akcie") or d.get("miesto") or "").strip(),
    }
    sig = json.dumps(payload, ensure_ascii=False, sort_keys=True) + f"|{datetime.now().timestamp()}"
    st.session_state[ETIEN_COMMAND_PREFILL_KEY] = {"sig": sig, "data": payload}
    if prepni_na_mostik:
        st.session_state[NAV_MENU_KEY] = "⚡ Veliteľský mostík (Dashboard)"


def _aplikuj_predvyplnenie_etien_command(sluzby_moznosti: list[str]) -> None:
    wrapper = st.session_state.get(ETIEN_COMMAND_PREFILL_KEY)
    if not isinstance(wrapper, dict):
        return
    sig = str(wrapper.get("sig") or "")
    prefill = wrapper.get("data")
    if not sig or not isinstance(prefill, dict):
        st.session_state.pop(ETIEN_COMMAND_PREFILL_KEY, None)
        return
    if st.session_state.get(ETIEN_COMMAND_PREFILL_APPLIED_KEY) == sig:
        st.session_state.pop(ETIEN_COMMAND_PREFILL_KEY, None)
        return

    partner_val = str(prefill.get("partner") or prefill.get("org") or prefill.get("miesto") or "").strip()
    kraj_val = kod_krajiny(prefill.get("krajina") or partner_val or "SR")
    sluzby_zoz = _rozpoznaj_sluzby_zo_skratky_alebo_textu(
        str(prefill.get("sluzba") or "Individuálna supervízia (SI)").strip()
    )
    parsed_dt = ako_datum(prefill.get("datum_akcie")) or datetime.now().date()
    hod_val = max(0.0, min(24.0, _cislo(prefill.get("hodiny"), 6.0)))
    cesta_val = max(0.0, min(24.0, _cislo(prefill.get("cas_cesta_h"), 1.5)))
    km_info = km_zo_stareho_zaznamu({**prefill, "km_je_spolu": True})
    km_val = max(0.0, _cislo(km_info.get("km_spolu"), 0.0))
    ubyt_val = max(0.0, _cislo(prefill.get("ubytovanie_eur"), 0.0))
    vynimka_val = bool(prefill.get("vynimka_potvrdena", False))

    st.session_state["cmd_dotaz_in"] = partner_val
    st.session_state["form_datum_akcie"] = parsed_dt
    st.session_state["form_krajina_sel"] = kraj_val
    st.session_state["form_miesto"] = partner_val
    _inicializuj_riadky_sluzieb(sluzby_zoz, hod_val, kraj_val, sluzby_moznosti)
    st.session_state["form_km_tam_a_spat"] = False
    st.session_state["form_cesta"] = cesta_val
    st.session_state["form_km"] = km_val
    st.session_state["form_ubyt"] = ubyt_val
    dopyt_id = prefill.get("dopyt_id")
    if dopyt_id not in (None, "", 0, "0"):
        st.session_state[AKTIVNY_DOPYT_ID_KEY] = dopyt_id
    else:
        st.session_state.pop(AKTIVNY_DOPYT_ID_KEY, None)
    kontext_vynimky = _kontext_vynimky(parsed_dt, partner_val)
    st.session_state[VYNIMKA_KONTEXT_KEY] = kontext_vynimky
    st.session_state[_kluc_widgetu_vynimky(kontext_vynimky)] = bool(vynimka_val)
    st.session_state["chk_potvrd_vynimku"] = bool(vynimka_val)
    st.session_state[VYNIMKA_KEEP_PREFILL_KEY] = True
    st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
    if str(prefill.get("email") or "").strip():
        st.session_state["form_preview_email"] = str(prefill.get("email") or "").strip()
        st.session_state["form_kontakt_email"] = str(prefill.get("email") or "").strip()
    if str(prefill.get("telefon") or "").strip():
        st.session_state["form_preview_telefon"] = str(prefill.get("telefon") or "").strip()
        st.session_state["form_kontakt_telefon"] = str(prefill.get("telefon") or "").strip()
    if str(prefill.get("poznamka") or "").strip():
        st.session_state["form_poznamka"] = str(prefill.get("poznamka") or "").strip()
    miesto_akcie = str(prefill.get("miesto_akcie") or prefill.get("miesto") or "").strip()
    if miesto_akcie:
        st.session_state["form_miesto_akcie"] = miesto_akcie
    _prepocitaj_casy_sluzby_a_cesty(hod_val)
    cas_txt = str(prefill.get("cas") or "").strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", cas_txt):
        hod_c, min_c = cas_txt.split(":", 1)
        try:
            st.session_state["form_sluzba_od"] = time(int(hod_c), int(min_c))
            _prepocitaj_casy_sluzby_a_cesty(hod_val)
        except ValueError:
            pass
    st.session_state[ETIEN_COMMAND_PREFILL_APPLIED_KEY] = sig
    st.session_state.pop(ETIEN_COMMAND_PREFILL_KEY, None)


def _krok_retazca(nazov: str, stav: str, sprava: str) -> dict[str, str]:
    return {"nazov": nazov, "stav": stav, "sprava": sprava}


def _pravidlo_dna(validacia: dict[str, Any] | None) -> str:
    data = validacia if isinstance(validacia, dict) else {}
    if data.get("je_piatok_home_office") is True:
        return "Piatok"
    if data.get("je_vikend") is True:
        return "Víkend"
    if data.get("je_pondelok_home_office") is True:
        return "Pondelok"
    if data:
        return "OK"
    return "—"


def _copy_ready_text(vysledok: dict[str, Any]) -> str:
    obj = vysledok.get("objednavka") if isinstance(vysledok.get("objednavka"), dict) else {}
    vyuctovanie = obj.get("vyuctovanie") if isinstance(obj.get("vyuctovanie"), dict) else {}
    dispecing = obj.get("dispecing") if isinstance(obj.get("dispecing"), dict) else {}
    plan = dispecing.get("plan") if isinstance(dispecing.get("plan"), dict) else {}
    mena = str(vyuctovanie.get("mena") or obj.get("mena") or "")
    return (
        f"Dobrý deň,\n"
        f"ďakujem za dopyt. Navrhujem termín {plan.get('datum') or obj.get('datum') or '—'} "
        f"o {plan.get('zaciatok') or obj.get('cas') or '—'}.\n"
        f"Služba: {obj.get('sluzba') or '—'}\n"
        f"Miesto: {obj.get('miesto') or obj.get('partner') or '—'}\n"
        f"Suma: {vyuctovanie.get('celkom', '—')} {mena}\n"
        f"Stav: {vysledok.get('zona') or '—'}"
    )


def _copy_ready_riadok(vysledok: dict[str, Any]) -> dict[str, Any]:
    obj = vysledok.get("objednavka") if isinstance(vysledok.get("objednavka"), dict) else {}
    vyuctovanie = obj.get("vyuctovanie") if isinstance(obj.get("vyuctovanie"), dict) else {}
    return {
        "partner": obj.get("partner"),
        "miesto": obj.get("miesto"),
        "sluzba": obj.get("sluzba"),
        "datum": obj.get("datum"),
        "hodiny": obj.get("hodiny"),
        "krajina": obj.get("krajina"),
        "mena": vyuctovanie.get("mena") or obj.get("mena"),
        "celkom": vyuctovanie.get("celkom"),
        "zona": vysledok.get("zona"),
        "simulacia": bool(vysledok.get("simulacia")),
        "dry_run": True,
        "schvalene_clovekom": False,
        "zapisane_do_kalendara": False,
    }


def _evolve_pamet() -> EvolvePamet:
    pamet = st.session_state.get(EVOLVE_PAMET_KEY)
    if not isinstance(pamet, EvolvePamet):
        pamet = EvolvePamet()
        st.session_state[EVOLVE_PAMET_KEY] = pamet
    return pamet


def _spusti_retazec_objednavky(
    surovy_text: str,
    schvalene_clovekom: bool = False,
    simulacia_krajina: str | None = None,
    simulacia_scenar: str = "ok",
    sablona_nazov: str | None = None,
    sablona_datum: str | None = None,
    pamet: EvolvePamet | None = None,
) -> dict[str, Any]:
    """Spustí sekretárka → validátor → účtovníčka → dispečer iba raz pri odoslaní formulára."""
    text = str(surovy_text or "").strip()
    kroky = [
        _krok_retazca("Extrakcia", "caka", "Čaká na odoslanie."),
        _krok_retazca("Validácia", "caka", "Čaká na extrakciu."),
        _krok_retazca("Vyúčtovanie", "caka", "Čaká na validáciu."),
        _krok_retazca("Dispečing", "caka", "Čaká na vyúčtovanie."),
    ]
    simulacia = bool(simulacia_krajina) or bool(sablona_nazov)
    if sablona_nazov:
        vstup_pre_hash = f"SABLONA:{sablona_nazov}:{sablona_datum or ''}"
    elif simulacia:
        vstup_pre_hash = f"SIMULACIA:{simulacia_krajina}:{simulacia_scenar}"
    else:
        vstup_pre_hash = text
    vstup_hash = hash_vstupu(vstup_pre_hash)
    ulozisko = pamet if isinstance(pamet, EvolvePamet) else None
    # Simulácia a šablóna sa môžu spustiť znova; duplicitu hlásime len pri živom texte.
    duplicita = bool((not simulacia) and ulozisko and ulozisko.je_duplicita(vstup_hash))
    if duplicita and ulozisko and isinstance(ulozisko.posledny_packet, dict):
        posledny = dict(ulozisko.posledny_packet)
        posledny["duplicita"] = True
        posledny["sprava"] = "Duplicitný vstup: rovnaký SHA-256 odtlačok už bol spracovaný."
        posledny["vstup_hash"] = vstup_hash
        return posledny
    if not text and not simulacia:
        kroky[0] = _krok_retazca("Extrakcia", "chyba", "Najprv vložte text objednávky.")
        return {
            "ok": False,
            "krok": "sekretarka",
            "zona": "ČERVENÁ",
            "sprava": "Najprv vložte text objednávky. Prázdny formulár sa nespracúva.",
            "sekretarka": {"ok": False, "chyba": "PRAZDNY_VSTUP"},
            "kroky": kroky,
            "simulacia": False,
        }

    if sablona_nazov:
        sekretarka_vysledok = simuluj_zo_sablony(sablona_nazov, sablona_datum or "2026-12-22")
    elif simulacia:
        sekretarka_vysledok = simuluj_objednavku(simulacia_krajina or "SK", simulacia_scenar)
    else:
        sekretarka_vysledok = extrahuj_objednavku(text)
    if not isinstance(sekretarka_vysledok, dict) or sekretarka_vysledok.get("ok") is not True:
        sek = sekretarka_vysledok if isinstance(sekretarka_vysledok, dict) else {}
        kroky[0] = _krok_retazca(
            "Extrakcia",
            "chyba",
            str(sek.get("sprava") or "Objednávku sa nepodarilo prečítať."),
        )
        return {
            "ok": False,
            "krok": "sekretarka",
            "zona": "ČERVENÁ",
            "sprava": str(sek.get("sprava") or "Reťazec sa zastavil pri čítaní objednávky."),
            "sekretarka": sek,
            "kroky": kroky,
            "simulacia": simulacia,
            "rezim": rezim_behu(simulacia),
            "vstup_hash": vstup_hash,
        }

    kroky[0] = _krok_retazca(
        "Extrakcia",
        "hotovo",
        "Simulácia bez API kľúča." if simulacia else "Text objednávky je prečítaný.",
    )
    obj = dict(sekretarka_vysledok.get("objednavka") or sekretarka_vysledok)
    if sekretarka_vysledok.get("tam_a_spat") is True or obj.get("tam_a_spat") is True:
        obj["tam_a_spat"] = True
    parsed_z_textu = najdi_datum_v_texte(text) if not simulacia else None
    if parsed_z_textu is not None:
        obj["datum"] = parsed_z_textu.isoformat()
        obj["datum_akcie"] = parsed_z_textu.isoformat()
    zapis_povoleny = _gcal_jednorazovy_zapis_povoleny()
    obj["schvalene_clovekom"] = True if zapis_povoleny else False
    obj["gcal_write_enabled"] = True if zapis_povoleny else False
    validacia = skontroluj_objednavku(obj)
    zona = str(validacia.get("zona") or "ORANŽOVÁ")
    if validacia.get("kompletna") is not True:
        kroky[1] = _krok_retazca("Validácia", "pozor", "Chýbajú údaje alebo pravidlá ešte nie sú splnené.")
    elif validacia.get("vyzaduje_rucne_schvalenie") is True:
        kroky[1] = _krok_retazca("Validácia", "chyba", "Táto objednávka potrebuje vaše ručné schválenie.")
    elif validacia.get("varovania"):
        kroky[1] = _krok_retazca("Validácia", "pozor", "Kontrola prebehla s upozornením.")
    else:
        kroky[1] = _krok_retazca("Validácia", "hotovo", "Pravidlá sú v poriadku.")

    obj["validacia"] = {
        "upozornenia": list(validacia.get("varovania") or []),
        "vysledok": validacia,
    }
    obj = vypocitaj_vyuctovanie(obj)
    vyuctovanie = obj.get("vyuctovanie") if isinstance(obj.get("vyuctovanie"), dict) else {}
    if vyuctovanie.get("pod_minimalnym_vynosom") is True:
        kroky[2] = _krok_retazca("Vyúčtovanie", "pozor", "Suma je spočítaná, výnos je pod cieľom.")
        if zona == "ZELENÁ":
            zona = "ORANŽOVÁ"
    else:
        kroky[2] = _krok_retazca("Vyúčtovanie", "hotovo", "Suma je spočítaná.")

    obj = naplanuj_a_zapis(obj, dry_run=not zapis_povoleny)
    if zapis_povoleny:
        _obnov_bezpecny_gcal_rezim()
    dispecing = obj.get("dispecing") if isinstance(obj.get("dispecing"), dict) else {}
    if dispecing.get("zapisane_do_kalendara") is True:
        kroky[3] = _krok_retazca("Dispečing", "hotovo", "Udalosť bola zapísaná do Google Kalendára.")
    elif dispecing.get("ok") is True and dispecing.get("zapisane_do_kalendara") is not True:
        kroky[3] = _krok_retazca("Dispečing", "hotovo", "Termín je navrhnutý, kalendár ostáva bez zápisu.")
    else:
        kroky[3] = _krok_retazca(
            "Dispečing",
            "pozor",
            str(dispecing.get("dovod") or "Termín sa nepodarilo kompletne naplánovať."),
        )
    kolizia = bool(ulozisko and ulozisko.kolizia_terminu(str(obj.get("datum") or "")))
    packet = zostav_action_packet(
        objednavka=obj,
        validacia=validacia,
        simulacia=simulacia,
        vstup_hash=vstup_hash,
        duplicita=False,
        kolizia=kolizia,
        stav_automat=STAV_DRAFT,
    )
    vysledok = {
        "ok": True,
        "krok": "hotovo",
        "zona": zona,
        "sekretarka": sekretarka_vysledok,
        "validacia": packet.get("validacia") or validacia,
        "objednavka": obj,
        "kroky": kroky,
        "simulacia": simulacia,
        "pravidlo_dna": _pravidlo_dna(validacia),
        "rezim": rezim_behu(simulacia),
        "vstup_hash": vstup_hash,
        "duplicita": False,
        "sprava": (
            "Najprv treba vyriešiť výnimku."
            if zona == "ČERVENÁ"
            else ("Najprv skontrolujte upozornenia." if zona != "ZELENÁ" else "")
        ),
        "action_packet": packet,
        "stav_automat": packet.get("stav_automat"),
        "hold": packet.get("hold"),
    }
    if ulozisko:
        ulozisko.zapamataj_hash(vstup_hash)
        ulozisko.zapamataj_datum(str(obj.get("datum") or ""))
        ulozisko.posledny_packet = vysledok
    return vysledok


def _gcal_jednorazovy_zapis_povoleny() -> bool:
    try:
        from moduly.gcal_sync_modul import GCAL_OSTRY_ZAPIS_POVOLENY

        if GCAL_OSTRY_ZAPIS_POVOLENY is not True:
            return False
    except Exception:
        return False
    return (
        st.session_state.get("gcal_write_enabled") is True
        and st.session_state.get("gcal_dry_run") is False
        and st.session_state.get("gcal_schvalene_clovekom") is True
    )


def _obnov_bezpecny_gcal_rezim() -> None:
    st.session_state["gcal_write_enabled"] = False
    st.session_state["gcal_dry_run"] = True
    st.session_state["gcal_dry_run_ui"] = True
    st.session_state["gcal_schvalene_clovekom"] = False
    st.session_state["gcal_write_enabled_ui"] = False
    st.session_state["gcal_schvalene_clovekom_ui"] = False
    try:
        neuro.obnov_bezpecny_gcal_rezim()
    except Exception:
        pass


def _text_bez_hashu(text: str) -> str:
    cisty = re.sub(r"\s*payload_hash\s+\S+\.?", "", str(text or ""), flags=re.I)
    return re.sub(r"\s{2,}", " ", cisty).strip(" .")


def _outbox_pocty() -> dict[str, int]:
    try:
        from moduly.outbox_modul import zoznam_jobov

        joby = zoznam_jobov(limit=200)
    except Exception:
        return {}
    pocty: dict[str, int] = {}
    for job in joby:
        stav = str(job.get("status") or "NEZNAMY")
        pocty[stav] = int(pocty.get(stav, 0)) + 1
    return pocty


def _vykresli_outbox_suhrn() -> None:
    st.sidebar.markdown("**Outbox**")
    pocty = _outbox_pocty()
    if not pocty:
        st.sidebar.caption("Fronta je prázdna.")
        return
    st.sidebar.caption(" · ".join(f"{stav} {pocet}" for stav, pocet in pocty.items()))
    zlyhania = int(pocty.get("FAILED_RETRY", 0)) + int(pocty.get("DLQ", 0))
    if zlyhania:
        st.sidebar.markdown(
            f'<div class="etien-sidebar-alert">Outbox: {zlyhania} zlyhaní alebo DLQ</div>',
            unsafe_allow_html=True,
        )


def _vykresli_outbox_detail() -> None:
    st.markdown("**Outbox externých akcií**")
    try:
        from moduly.outbox_modul import archivuj_dlq_job, requeue_dlq_job, retry_job, zoznam_jobov

        outbox_joby = zoznam_jobov(limit=20)
        if not outbox_joby:
            st.caption("Fronta je prázdna.")
            return
        for job in outbox_joby:
            kanal = str(job.get("channel") or "")
            stav = str(job.get("status") or "")
            pokusy = int(job.get("attempts") or 0)
            max_pokusy = int(job.get("max_attempts") or 0)
            st.caption(f"#{job.get('id')} · {kanal} · {stav} · pokusy {pokusy}/{max_pokusy}")
            dovod = str(job.get("last_error") or "").strip()
            if dovod:
                st.caption(dovod)
            if stav in {"FAILED_RETRY", "PENDING"}:
                if st.button(
                    "Skúsiť znova (Retry)",
                    use_container_width=True,
                    key=f"btn_outbox_retry_{job.get('id')}",
                ):
                    retry_job(int(job.get("id") or 0))
                    st.rerun()
            if stav == "DLQ":
                st.caption("DLQ: retry limit ostáva vyčerpaný. Archivácia nič neodošle. Nový koncept vyžaduje potvrdenie.")
                potvrd_requeue = st.checkbox(
                    "Potvrdzujem prípravu nového konceptu z DLQ",
                    value=False,
                    key=f"chk_outbox_dlq_requeue_{job.get('id')}",
                )
                if st.button(
                    "Archivovať DLQ",
                    use_container_width=True,
                    key=f"btn_outbox_dlq_archive_{job.get('id')}",
                ):
                    archivuj_dlq_job(int(job.get("id") or 0))
                    st.rerun()
                if st.button(
                    "Pripraviť nový koncept z DLQ",
                    use_container_width=True,
                    key=f"btn_outbox_dlq_requeue_{job.get('id')}",
                ):
                    requeue_dlq_job(int(job.get("id") or 0), potvrdene_clovekom=bool(potvrd_requeue))
                    st.rerun()
    except Exception as exc:
        st.caption(f"Outbox sa nepodarilo načítať: {type(exc).__name__}")


def _nazov_git_vetvy() -> str:
    """Vráti názov aktuálnej Git vetvy. Iba čítanie, bez zápisu."""
    try:
        head_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".git", "HEAD")
        with open(head_path, encoding="utf-8") as head_file:
            head = head_file.read().strip()
    except OSError:
        return ""
    prefix = "ref: refs/heads/"
    if head.startswith(prefix):
        return head[len(prefix):].strip()
    return head[:12]


def _vykresli_navrhy_rieseni(packet: dict[str, Any] | None) -> None:
    data = packet if isinstance(packet, dict) else {}
    navrhy = data.get("navrhy_rieseni") if isinstance(data.get("navrhy_rieseni"), list) else []
    if not navrhy:
        return
    st.markdown("**Návrhy riešení**")
    for navrh in navrhy:
        if not isinstance(navrh, dict):
            continue
        st.caption(str(navrh.get("nadpis") or navrh.get("typ") or "Návrh"))
        if navrh.get("terminy"):
            for termin in navrh.get("terminy") or []:
                if isinstance(termin, dict):
                    st.write(f"- {termin.get('datum')} ({termin.get('den')}) — {termin.get('dovod')}")
        cestovne = navrh.get("cestovne") if isinstance(navrh.get("cestovne"), dict) else {}
        if cestovne:
            st.write(
                f"Odhad cestovného: {cestovne.get('cestovne')} {cestovne.get('mena')} "
                f"({cestovne.get('uctovane_km')} km, len návrh, bez zápisu do DB)."
            )
        prekryv = navrh.get("prekryv_tras") if isinstance(navrh.get("prekryv_tras"), dict) else {}
        if prekryv.get("upozornenie"):
            st.caption(str(prekryv.get("upozornenie")))
        for otazka in navrh.get("otazky") or []:
            st.write(f"- {otazka}")
        if navrh.get("sablona"):
            st.text_area(
                "Šablóna na doplnenie",
                value=str(navrh.get("sablona")),
                height=120,
                key=f"etien_hold_sablona_{navrh.get('typ')}",
            )
        if navrh.get("upozornenie"):
            st.warning(str(navrh.get("upozornenie")))


def _vykresli_evolve_kartu(pamet: EvolvePamet) -> None:
    korekcia_typ = st.selectbox(
        "Typ korekcie",
        options=["MENA_KRAJINA", "CHYBAJUCI_UDAJ", "TERMIN", "INE"],
        key="etien_evolve_korekcia_typ",
    )
    korekcia_text = st.text_input("Poznámka ku korekcii", key="etien_evolve_korekcia_text")
    if st.button("Zaznamenať korekciu", key="etien_evolve_korekcia_btn"):
        pamet.zaznamenaj_korekciu(korekcia_typ, "povodne", "opravene", korekcia_text)
        st.session_state[EVOLVE_PAMET_KEY] = pamet
    navrhy = pamet.generuj_systemove_navrhy()
    for navrh in navrhy:
        if not isinstance(navrh, dict):
            continue
        with st.container(border=True):
            st.markdown(f"**{navrh.get('nadpis')}**")
            st.caption(str(navrh.get("popis") or ""))
            st.caption(f"Stav návrhu: {navrh.get('stav')}")
            test = navrh.get("tienovy_test") if isinstance(navrh.get("tienovy_test"), dict) else None
            c1, c2, c3 = st.columns(3)
            if c1.button("Tieňový test", key=f"etien_evolve_shadow_{navrh.get('id')}"):
                pamet.tienovy_test(str(navrh.get("id")))
                st.session_state[EVOLVE_PAMET_KEY] = pamet
                st.rerun()
            if c2.button("Schváliť do návrhu", key=f"etien_evolve_ok_{navrh.get('id')}"):
                pamet.rozhodni_navrh(str(navrh.get("id")), True)
                st.session_state[EVOLVE_PAMET_KEY] = pamet
                st.rerun()
            if c3.button("Zamietnuť", key=f"etien_evolve_no_{navrh.get('id')}"):
                pamet.rozhodni_navrh(str(navrh.get("id")), False)
                st.session_state[EVOLVE_PAMET_KEY] = pamet
                st.rerun()
            if test:
                st.caption("Tieňový test prebehol na vzorkách, bez zápisu do DB.")


def _vykresli_retazec_vysledok(vysledok: dict[str, Any] | None) -> None:
    if not isinstance(vysledok, dict) or not vysledok:
        return

    zona = str(vysledok.get("zona") or "ORANŽOVÁ")
    kroky = vysledok.get("kroky") if isinstance(vysledok.get("kroky"), list) else []
    vynimky = [
        krok for krok in kroky
        if isinstance(krok, dict) and str(krok.get("stav")) in {"pozor", "chyba"}
    ]

    rezim = str(vysledok.get("rezim") or rezim_behu(vysledok.get("simulacia") is True))
    st.info(rezim)
    with st.expander("Technický detail reťazca", expanded=False):
        st.caption(f"SHA-256 {str(vysledok.get('vstup_hash') or '')[:12]}")
    if vysledok.get("duplicita") is True:
        st.warning(str(vysledok.get("sprava") or "Duplicitný vstup."))
    if vysledok.get("hold") is True:
        st.warning("HOLD: najprv treba doplniť chýbajúce údaje.")

    if zona == "ČERVENÁ" or vysledok.get("ok") is not True:
        st.error(str(vysledok.get("sprava") or "Najprv treba vyriešiť výnimku."))
    elif zona != "ZELENÁ" or vynimky:
        st.warning("Najprv skontrolujte oranžové alebo červené kroky.")

    if kroky:
        stavy_stlpcov = st.columns(4)
        farby = {"hotovo": "🟢", "pozor": "🟠", "chyba": "🔴", "caka": "⚪"}
        for stlpec, krok in zip(stavy_stlpcov, kroky):
            if not isinstance(krok, dict):
                continue
            stav = str(krok.get("stav") or "")
            with stlpec:
                st.markdown(f"**{farby.get(stav, '⚪')} {krok.get('nazov') or ''}**")
                if stav != "hotovo":
                    st.caption(str(krok.get("sprava") or ""))

    if vysledok.get("ok") is not True:
        sek = vysledok.get("sekretarka") if isinstance(vysledok.get("sekretarka"), dict) else {}
        if sek.get("chyba_premenna"):
            st.caption(f"Chýba nastavenie: {sek.get('chyba_premenna')}")
        with st.expander("Detail reťazca", expanded=False):
            st.json({"sekretarka": sek, "kroky": kroky})
        return

    obj = vysledok.get("objednavka") if isinstance(vysledok.get("objednavka"), dict) else {}
    validacia = vysledok.get("validacia") if isinstance(vysledok.get("validacia"), dict) else {}
    vyuctovanie = obj.get("vyuctovanie") if isinstance(obj.get("vyuctovanie"), dict) else {}
    dispecing = obj.get("dispecing") if isinstance(obj.get("dispecing"), dict) else {}
    mena = str(vyuctovanie.get("mena") or obj.get("mena") or "")
    suma = vyuctovanie.get("celkom", "—")
    pravidlo = str(vysledok.get("pravidlo_dna") or _pravidlo_dna(validacia))

    m1, m2, m3 = st.columns(3)
    m1.metric("Stav", zona)
    m2.metric("Suma + mena", f"{suma} {mena}".strip())
    m3.metric("Pravidlo dňa", pravidlo)

    popisy = validacia.get("popisy_chybajucich") if isinstance(validacia.get("popisy_chybajucich"), dict) else {}
    chybajuce = validacia.get("chybajuce") if isinstance(validacia.get("chybajuce"), list) else []
    if chybajuce:
        citatelne = [str(popisy.get(str(p), p)) for p in chybajuce]
        st.warning("Doplňte: " + ", ".join(citatelne) + ".")
    for varovanie in validacia.get("varovania") or []:
        st.caption(str(varovanie))

    packet = vysledok.get("action_packet") if isinstance(vysledok.get("action_packet"), dict) else {}
    stav_automat = str(vysledok.get("stav_automat") or packet.get("stav_automat") or STAV_DRAFT)
    st.caption(f"Stavový automat: {stav_automat}")
    _vykresli_navrhy_rieseni(packet)

    b1, b2, b3 = st.columns(3)
    if b1.button("Posunúť na REVIEW_REQUIRED", key="etien_stav_review"):
        stav_automat = posun_stav(stav_automat, STAV_REVIEW)
        vysledok["stav_automat"] = stav_automat
        if packet:
            packet["stav_automat"] = stav_automat
        st.session_state[RETAZEC_VYSLEDOK_KEY] = vysledok
    if b2.button("Schváliť návrh na odoslanie", key="etien_retazec_schvalit_navrh"):
        stav_automat = posun_stav(stav_automat, STAV_APPROVED) if stav_automat != STAV_DRAFT else posun_stav(posun_stav(stav_automat, STAV_REVIEW), STAV_APPROVED)
        vysledok["stav_automat"] = stav_automat
        if packet:
            packet["stav_automat"] = stav_automat
        st.session_state[RETAZEC_NAVRH_KEY] = True
        st.session_state[RETAZEC_VYSLEDOK_KEY] = vysledok
    if b3.button("Archivovať dry-run", key="etien_stav_archive"):
        stav_automat = posun_stav(stav_automat, STAV_ARCHIVED)
        vysledok["stav_automat"] = stav_automat
        if packet:
            packet["stav_automat"] = stav_automat
        st.session_state[RETAZEC_VYSLEDOK_KEY] = vysledok

    if st.session_state.get(RETAZEC_NAVRH_KEY) is True or stav_automat in {STAV_APPROVED, STAV_ARCHIVED}:
        copy_text = str(packet.get("odpoved") or _copy_ready_text(vysledok))
        riadok = packet.get("uctovny_riadok") if isinstance(packet.get("uctovny_riadok"), dict) else _copy_ready_riadok(vysledok)
        st.text_area("Copy-ready odpoveď", value=copy_text, height=160, key="etien_retazec_copy_text")
        d1, d2 = st.columns(2)
        d1.download_button(
            "Stiahnuť JSON",
            data=packet_json(packet or riadok),
            file_name="objednavka_navrh.json",
            mime="application/json",
            key="etien_retazec_json",
        )
        csv_data = pd.DataFrame([riadok]).to_csv(index=False)
        d2.download_button(
            "Stiahnuť CSV",
            data=csv_data,
            file_name="objednavka_navrh.csv",
            mime="text/csv",
            key="etien_retazec_csv",
        )

    with st.expander("Detail reťazca", expanded=False):
        st.json(
            {
                "objednavka": {
                    "partner": obj.get("partner"),
                    "sluzba": obj.get("sluzba"),
                    "datum": obj.get("datum"),
                    "hodiny": obj.get("hodiny"),
                    "krajina": obj.get("krajina"),
                    "mena": obj.get("mena"),
                    "schvalene_clovekom": False,
                },
                "validacia": validacia,
                "vyuctovanie": vyuctovanie,
                "dispecing": dispecing,
                "dispatch_policy": dispecing.get("dispatch_policy") if isinstance(dispecing, dict) else {},
                "kroky": kroky,
            }
        )
    policy = dispecing.get("dispatch_policy") if isinstance(dispecing.get("dispatch_policy"), dict) else {}
    if policy:
        st.caption(_text_bez_hashu(str(policy.get("vysvetlenie") or policy.get("dovod") or "Dispatch policy je pripravená.")))
        st.caption(f"Buffer {policy.get('buffer_minut') or '—'} min")
        with st.expander("Technický detail dispečingu", expanded=False):
            st.caption(f"payload_hash {(str(policy.get('payload_hash') or '')[:12] or '—')}")


@st.cache_resource
def get_etien_conductor() -> EtienNeurosytemConductor:
    return EtienNeurosytemConductor()


@st.cache_data(ttl=60, show_spinner=False)
def nacitaj_dirigent_snimku(_conductor: EtienNeurosytemConductor, cache_token: int = 0) -> dict:
    def _bezpecne_volaj(fn_name: str, default: Any, *args: Any, **kwargs: Any) -> Any:
        fn = getattr(_conductor, fn_name, None)
        if not callable(fn):
            return default
        try:
            res = fn(*args, **kwargs)
            return res if res is not None else default
        except Exception:
            return default

    psych = _bezpecne_volaj("comprehensive_psychohygiene_audit", {})
    anom = _bezpecne_volaj("scan_anomalies", [])
    pred = _bezpecne_volaj("predict_needs", [])
    watch = _bezpecne_volaj("bezpecny_audit_plynulosti", {"system_healthy": True, "system_warnings": []})
    metr = _bezpecne_volaj("nacitaj_prehladove_metriky", {})
    rozh = _bezpecne_volaj("nacitaj_rozhodnutia_dirigenta", [], limit=30)

    return {
        "psych_report": psych if isinstance(psych, dict) else {},
        "anomalies": anom if isinstance(anom, list) else [],
        "predictions": pred if isinstance(pred, list) else [],
        "watchdog": watch if isinstance(watch, dict) else {"system_healthy": True, "system_warnings": []},
        "metrics": metr if isinstance(metr, dict) else {},
        "rozhodnutia": rozh if isinstance(rozh, (list, tuple)) else [],
    }


def osviez_dirigent_cache() -> None:
    nacitaj_dirigent_snimku.clear()
    st.session_state["dirigent_cache_token"] = int(st.session_state.get("dirigent_cache_token", 0)) + 1


def _bezpecne_volaj_dirigenta(conductor: EtienNeurosytemConductor, fn_name: str, default: Any, *args: Any, **kwargs: Any) -> Any:
    fn = getattr(conductor, fn_name, None)
    if not callable(fn):
        return default
    try:
        res = fn(*args, **kwargs)
        return res if res is not None else default
    except Exception:
        return default


def _text_pola_dopytu(hodnota: Any) -> str:
    if hodnota is None:
        return ""
    try:
        if pd.isna(hodnota):
            return ""
    except Exception:
        pass
    return str(hodnota).strip()


def _suhrn_dopytu(zaznam: dict[str, Any]) -> str:
    d = zaznam if isinstance(zaznam, dict) else {}
    did = _text_pola_dopytu(d.get("id")) or "—"
    datum = (_text_pola_dopytu(d.get("datum_akcie") or d.get("datum_vytvorenia")) or "—")[:10]
    sluzba = _text_pola_dopytu(d.get("sluzby") or d.get("sluzba")) or "—"
    org = _text_pola_dopytu(d.get("org") or d.get("organizacia") or d.get("partner"))
    sluzba_org = f"{sluzba} / {org}" if org and org != sluzba else sluzba
    mesto = _text_pola_dopytu(d.get("miesto")) or "—"
    krajina = _text_pola_dopytu(d.get("krajina")) or "—"
    stav = _text_pola_dopytu(d.get("stav")) or "—"
    return f"#{did} · {datum} · {sluzba_org} · {mesto} · {krajina} · {stav}"


def _obnov_zoznam_dopytov(stav_filter: str, limit_rows: int) -> None:
    try:
        from moduly.search_index_modul import nacitaj_pre_ui

        hladanie = nacitaj_pre_ui(
            "",
            filter_stav=stav_filter,
            limit=int(limit_rows),
        )
        st.session_state["db_query_df"] = pd.DataFrame(hladanie.get("vysledky") or [])
        st.session_state["db_query_index_stav"] = str(hladanie.get("popis") or "")
    except Exception:
        st.session_state["db_query_df"] = _bezpecne_volaj_dirigenta(
            neuro,
            "query_dopyty_db",
            pd.DataFrame(),
            filter_stav=stav_filter,
            limit=int(limit_rows),
        )
        st.session_state["db_query_index_stav"] = "Index: fallback cez pôvodný výpis."


def _nacitaj_dopyt_pre_akciu(dopyt_id: int, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        from databaze import nacitaj_dopyt

        zaznam = nacitaj_dopyt(int(dopyt_id))
        if isinstance(zaznam, dict) and zaznam:
            return zaznam
    except Exception:
        pass
    if isinstance(fallback, dict) and fallback:
        return fallback
    nacitany = _bezpecne_volaj_dirigenta(neuro, "nacitaj_dopyt_podla_id", {}, dopyt_id)
    return nacitany if isinstance(nacitany, dict) else {}


neuro = get_etien_conductor()
_snimka = nacitaj_dirigent_snimku(neuro, int(st.session_state.get("dirigent_cache_token", 0)))
psych_report = _snimka["psych_report"]
anomalies = _snimka["anomalies"]
predictions = _snimka["predictions"]
watchdog = _snimka["watchdog"]
metriky = _snimka["metrics"]
rozhodnutia_log = _snimka.get("rozhodnutia") or []


def _on_cmd_partner_change() -> None:
    moznosti = _ziskaj_sluzby_moznosti()
    cisty = str(st.session_state.get("cmd_dotaz_in") or "").strip()
    if not cisty:
        st.session_state.pop(LAST_AUTO_PARTNER_INFO_KEY, None)
        return
    sig = f"cmd:{cisty.lower()}"
    if st.session_state.get(LAST_AUTO_PARTNER_SIG_KEY) == sig:
        return
    st.session_state[LAST_AUTO_PARTNER_SIG_KEY] = sig
    navrh = _zostav_prediktivny_navrh(neuro, cisty, moznosti[0], moznosti, preferovana_krajina=None)
    if navrh:
        _aplikuj_navrh_do_policok_karty(navrh, moznosti, aktualizuj_miesto=True)
        _aktualizuj_menu_a_legislativu()
        _spusti_trasovanie_z_formulara(prepis_km=_cislo(st.session_state.get("form_km"), 0.0) <= 0.0)


def _ciel_cache_obce() -> str:
    mesto = str(st.session_state.get("form_miesto_akcie") or "").strip()
    org = str(st.session_state.get("form_miesto") or "").strip()
    return mesto or org


def _uloz_aktualne_km_do_cache() -> None:
    obec = _ciel_cache_obce()
    km = max(0.0, _cislo(st.session_state.get("form_km"), 0.0))
    if not obec or km <= 0.0:
        return
    tam_a_spat = bool(st.session_state.get("form_km_tam_a_spat", False))
    cas_ui = max(0.0, _cislo(st.session_state.get("form_cesta"), 0.0))
    cas_jedno = max(0.0, _cislo(st.session_state.get("form_cas_jednosmerne_h"), 0.0))
    if cas_jedno <= 0.0 and cas_ui > 0.0:
        cas_jedno = round(cas_ui / 2.0, 2) if tam_a_spat else cas_ui
    uloz_do_cache(
        _aktualna_krajina_kod(),
        obec,
        km,
        cas_jednosmerne_h=cas_jedno,
        zdroj=ZDROJ_RUCNE,
    )
    st.session_state["form_km_zdroj"] = ZDROJ_RUCNE
    st.session_state["form_km_zdroj_povodny"] = ZDROJ_RUCNE


def _zmaz_aktualnu_trasu_z_cache() -> None:
    obec = _ciel_cache_obce()
    if not obec:
        return
    zmaz_z_cache(_aktualna_krajina_kod(), obec)
    st.session_state["form_km_zdroj"] = ZDROJ_RUCNE
    st.session_state["form_km_zdroj_povodny"] = ZDROJ_RUCNE


def _on_mesto_change() -> None:
    cisty = str(st.session_state.get("form_miesto_akcie") or "").strip()
    if cisty:
        st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
        if najdi_trasu(cisty):
            st.session_state["form_krajina_sel"] = kod_krajiny(cisty)
        _aktualizuj_menu_a_legislativu()
    _spusti_trasovanie_z_formulara(prepis_km=True)


def _on_form_miesto_change() -> None:
    cisty = str(st.session_state.get("form_miesto") or "").strip()
    aplikuj_zmenu_organizacie(st.session_state, cisty)
    if not cisty:
        return
    st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
    if not str(st.session_state.get("form_miesto_akcie") or "").strip():
        _spusti_trasovanie_z_formulara(prepis_km=True)


sluzby_moznosti = _ziskaj_sluzby_moznosti()

st.session_state.setdefault("cmd_dotaz_in", "")
st.session_state.setdefault("form_datum_akcie", datetime.now().date())
_datum_z_dopytu = najdi_datum_v_texte(st.session_state.get("cmd_dotaz_in"))
if _datum_z_dopytu is not None:
    st.session_state["form_datum_akcie"] = _datum_z_dopytu
st.session_state.setdefault("form_krajina_sel", "SR")
st.session_state.setdefault("form_miesto", "")
st.session_state.setdefault("form_miesto_akcie", "")
st.session_state.setdefault("form_kontakt_email", "")
st.session_state.setdefault("form_kontakt_telefon", "")
st.session_state.setdefault("form_poznamka", "")
st.session_state.setdefault("form_vychodisko", "Bratislava")
st.session_state.setdefault("form_sluzba_od", time(9, 0))
st.session_state.setdefault("form_sluzba_do", time(15, 0))
st.session_state.setdefault("form_cesta_od", time(8, 0))
st.session_state.setdefault("form_cesta_do", time(16, 0))
st.session_state.setdefault("form_cesta", 0.0)
st.session_state.setdefault("form_km", 0.0)
st.session_state.setdefault("form_km_tam_a_spat", False)
st.session_state.setdefault("form_km_zdroj", ZDROJ_RUCNE)
st.session_state.setdefault("form_km_zdroj_povodny", ZDROJ_RUCNE)
st.session_state.setdefault("form_cas_jednosmerne_h", 0.0)
st.session_state.setdefault(CEZ_KEY, [])
st.session_state.setdefault(NAVRAT_KEY, True)
st.session_state.setdefault("form_spotreba_100km", DEFAULT_SPOTREBA_L_100KM)
st.session_state.setdefault("form_palivo_typ", DEFAULT_PALIVO_TYP["SR"])
st.session_state.setdefault("form_cena_paliva", 1.80)
st.session_state.setdefault("form_mena", "EUR")
st.session_state.setdefault("form_korekcia", 0.0)
st.session_state.setdefault("form_uprava_ceny_cesty", 0.0)
st.session_state.setdefault("form_ubyt", 0.0)
st.session_state.setdefault("chk_potvrd_vynimku", False)
st.session_state.setdefault(MISSING_TARGET_ATTEMPT_KEY, False)

if SERVICE_ROWS_KEY not in st.session_state or not st.session_state[SERVICE_ROWS_KEY]:
    _inicializuj_riadky_sluzieb(
        [sluzby_moznosti[0]],
        6.0,
        str(st.session_state.get("form_krajina_sel") or "SR"),
        sluzby_moznosti,
    )
    _prepocitaj_casy_sluzby_a_cesty(6.0)

_aplikuj_predvyplnenie_etien_command(sluzby_moznosti)

# ==========================================
# STAV POZADIA & PODMIENENÉ UPOZORNENIA
# ==========================================
sys_warnings: list[str] = [str(w) for w in (watchdog.get("system_warnings") or []) if str(w).strip()]
if getattr(neuro, "last_io_error", ""):
    sys_warnings.append(f"Diagnostika úložiska: {neuro.last_io_error}")

anomalie_blokujuce = [
    a for a in anomalies if (isinstance(a, dict) and a.get("blokuje", True)) or not isinstance(a, dict)
]
je_problem_na_pozadi = bool(
    (watchdog.get("system_healthy") is False)
    or bool(anomalie_blokujuce)
    or bool(sys_warnings)
)

# ==========================================
# BOČNÝ PANEL (čistý pracovný & štatistický režim)
# ==========================================
st.sidebar.markdown("## 🧠 ETIEN AI DIRIGENT")

if st.sidebar.button("🏠 Domov (Veliteľský mostík)", use_container_width=True, type="primary"):
    st.session_state[NAV_MENU_KEY] = "⚡ Veliteľský mostík (Dashboard)"
    st.session_state[NAV_DIAG_KEY] = ""
    st.rerun()

menu_moznosti = [
    "⚡ Veliteľský mostík (Dashboard)",
    "🗺️ Dispečer (Trasy & SR/ČR)",
    "🚗 Kniha jázd (Automatická)",
    "💶 Financmajster (Ekonomika)",
    "🛠️ Systém & Diagnostika",
]

if NAV_MENU_KEY not in st.session_state or st.session_state[NAV_MENU_KEY] not in menu_moznosti:
    st.session_state[NAV_MENU_KEY] = menu_moznosti[0]

def _on_hlavna_navigacia() -> None:
    st.session_state[NAV_DIAG_KEY] = ""


def _otvor_system_diagnostiku() -> None:
    st.session_state[NAV_MENU_KEY] = "🛠️ Systém & Diagnostika"
    st.session_state[NAV_DIAG_KEY] = ""


def _spat_na_system_diagnostiku() -> None:
    st.session_state[NAV_DIAG_KEY] = ""
    st.session_state[NAV_MENU_KEY] = "🛠️ Systém & Diagnostika"


menu = st.sidebar.radio(
    "Pracovné sekcie:",
    menu_moznosti,
    key=NAV_MENU_KEY,
    on_change=_on_hlavna_navigacia,
)

st.sidebar.markdown("---")
st.sidebar.button(
    "🛠️ Systém & Diagnostika",
    use_container_width=True,
    key="btn_otvor_system",
    on_click=_otvor_system_diagnostiku,
)

with st.sidebar.expander("Rýchla karta", expanded=False):
    st.text_input(
        "Požiadavka / partner / skratka / trasa",
        placeholder="napr. Piešťany SI + SS 22.12.2026, SS Trnava, 15.12.2026 Brno...",
        key="cmd_dotaz_in",
        on_change=_on_cmd_partner_change,
    )
    st.button(
        "🧹 Vyčistiť",
        use_container_width=True,
        help="Vráti kartu do čistého stavu",
        key="btn_vycistit_kartu_dopytu",
        on_click=_vycisti_kartu_dopytu,
    )

zvuk_vynimky = st.sidebar.checkbox("🔊 Zvuk pri výnimkách / kríze", value=True)

if not MODULY_OK:
    st.error(f"Kritická chyba modulov: {IMPORT_ERROR_MSG}")
    st.stop()

# ==========================================
# HLAVNÝ OBSAH PODĽA VÝBERU
# ==========================================
diag_view = str(st.session_state.get(NAV_DIAG_KEY) or "")

if diag_view:
    st.button(
        "← Späť na Systém & Diagnostika",
        key="btn_diag_spat",
        on_click=_spat_na_system_diagnostiku,
    )

if diag_view == "samooprava":
    st.header("🚨 Akčný radar & Samooprava")
    st.caption("Diagnostika je mimo bežného dispečingu.")
    if sys_warnings:
        for sw in sys_warnings:
            st.error(sw)
    if anomalies:
        for a in anomalies:
            a_dict = a if isinstance(a, dict) else {}
            sprava = f"**{a_dict.get('typ') or 'Podnet'}:** {a_dict.get('popis') or str(a)}"
            if a_dict.get("blokuje", True):
                st.error(sprava)
            else:
                st.info(sprava)
    else:
        st.success("Žiadne anomálie na diagnostiku.")
    st.caption("Samooprava je vypnutá. Live databáza sa bez ručnej kontroly nemení.")
    st.button("🛠️ Opraviť problémy na pozadí", key="btn_fix_anomalies_diag", disabled=True)

elif diag_view == "sondar":
    st.header("📥 Sondár – stav")
    st.caption("Sondár je v diagnostike. Nespúšťa 24/7 zber, IMAP ani zápis do databázy.")
    try:
        with get_connection() as conn:
            pocet_dopytov = conn.execute("SELECT COUNT(*) FROM dopyty").fetchone()[0]
        st.metric("Dopyty v lokálnej DB", int(pocet_dopytov or 0))
    except Exception:
        st.info("Stav Sondára sa číta len z existujúcej lokálnej DB.")

elif diag_view == "gcal":
    st.header("🗓️ Google Kalendár – stav")
    try:
        with get_connection() as conn:
            try:
                pocet_vazieb = conn.execute("SELECT COUNT(*) FROM gcal_vazby").fetchone()[0]
            except Exception:
                pocet_vazieb = 0
        st.metric("Lokálne väzby", int(pocet_vazieb or 0))
    except Exception:
        st.info("Lokálne väzby sa nepodarilo načítať.")
    st.caption("Zápis do Google Kalendára prebehne až po odsúhlasení formulára.")
    st.session_state["gcal_write_enabled"] = False
    st.session_state["gcal_dry_run"] = True
    st.session_state["gcal_schvalene_clovekom"] = False
    st.session_state["gcal_write_enabled_ui"] = False
    st.session_state["gcal_dry_run_ui"] = True
    st.session_state["gcal_schvalene_clovekom_ui"] = False
    c_gcal_1, c_gcal_2, c_gcal_3 = st.columns(3)
    with c_gcal_1:
        st.checkbox("gcal_write_enabled", key="gcal_write_enabled_ui", disabled=True)
    with c_gcal_2:
        st.checkbox("dry_run", key="gcal_dry_run_ui", disabled=True)
    with c_gcal_3:
        st.checkbox("schvalene_clovekom", key="gcal_schvalene_clovekom_ui", disabled=True)
    st.button(
        "Obnoviť bezpečný režim",
        key="btn_gcal_obnov_dry_run",
        on_click=_obnov_bezpecny_gcal_rezim,
    )

elif diag_view == "retazec":
    st.header("🔗 Reťazec objednávky")
    st.caption("Textový parser a simulácia sú v diagnostike. Hlavný formulár dopytu ostáva na Veliteľskom mostíku.")
    with st.form("etien_retazec_form", clear_on_submit=False):
        retazec_text = st.text_area(
            "Text objednávky",
            height=100,
            key="etien_retazec_text",
            placeholder="Napr. utorok, individuálna supervízia v Trnave, 6 hodín",
        )
        retazec_schvalene = st.checkbox(
            "Ručne schvaľujem túto objednávku",
            value=False,
            key="etien_retazec_schvalene",
            disabled=True,
            help="V tomto režime ostáva schvalene_clovekom=False. Kalendár sa nezapisuje.",
        )
        vzor_krajina = st.radio(
            "Vzor pre simuláciu",
            options=["SR", "CZ"],
            horizontal=True,
            key="etien_retazec_vzor_krajina",
        )
        c_run, c_vzor = st.columns(2)
        retazec_odoslane = c_run.form_submit_button("Spustiť reťazec")
        vzor_odoslany = c_vzor.form_submit_button("Vzorový dopyt (SR/CZ)")
    st.caption("Rýchle šablóny: menej polí ako textový dopyt, bez API kľúča, stále len návrh.")
    s1, s2, s3, s4 = st.columns(4)
    sablona_klik = None
    if s1.button("SR Trnava SI", key="btn_sablona_trnava", use_container_width=True):
        sablona_klik = "SR Trnava SI"
    if s2.button("SR Piešťany SS", key="btn_sablona_piestany", use_container_width=True):
        sablona_klik = "SR Piešťany SS"
    if s3.button("CZ Brno SI", key="btn_sablona_brno", use_container_width=True):
        sablona_klik = "CZ Brno SI"
    if s4.button("CZ Praha SS", key="btn_sablona_praha", use_container_width=True):
        sablona_klik = "CZ Praha SS"
    if retazec_odoslane or vzor_odoslany or sablona_klik:
        st.session_state[RETAZEC_NAVRH_KEY] = False
        st.session_state[RETAZEC_VYSLEDOK_KEY] = _spusti_retazec_objednavky(
            retazec_text,
            schvalene_clovekom=False,
            simulacia_krajina=("CZ" if vzor_krajina == "CZ" else "SK") if vzor_odoslany else None,
            simulacia_scenar=str(st.session_state.get("etien_retazec_vzor_scenar") or "ok") if vzor_odoslany else "ok",
            sablona_nazov=sablona_klik,
            sablona_datum="2026-12-22",
            pamet=_evolve_pamet(),
        )
    _vykresli_retazec_vysledok(st.session_state.get(RETAZEC_VYSLEDOK_KEY))

elif diag_view == "radar":
    st.header("🧬 Štatistický & Psychohygienický Radar")
    st.caption("Týždenná, mesačná, štvrťročná, polročná a ročná bilancia zaťaženia a výkonu. Len čítanie.")

    def _najdi_cislo_z_sekcie(sec: dict[str, Any], kluce: tuple[str, ...]) -> float | None:
        normalized_map = {str(k).strip().lower(): v for k, v in sec.items()}
        for k in kluce:
            nk = str(k).strip().lower()
            if nk in normalized_map and normalized_map[nk] is not None and normalized_map[nk] != "":
                try:
                    return float(normalized_map[nk])
                except (TypeError, ValueError):
                    pass
        return None

    def _najdi_text_z_sekcie(sec: dict[str, Any], kluce: tuple[str, ...]) -> str | None:
        normalized_map = {str(k).strip().lower(): v for k, v in sec.items()}
        for k in kluce:
            nk = str(k).strip().lower()
            if nk in normalized_map and normalized_map[nk] is not None and str(normalized_map[nk]).strip() != "":
                return str(normalized_map[nk]).strip()
        return None

    for kluc, label in [
        ("weekly", "Týždenný prehľad"),
        ("monthly", "Mesačný prehľad"),
        ("quarterly", "Štvrťročný prehľad"),
        ("half_year", "Polročný prehľad"),
        ("yearly", "Ročný prehľad"),
    ]:
        data_sec = psych_report.get(kluc, {}) if isinstance(psych_report, dict) else {}
        with st.container(border=True):
            st.subheader(label)
            if isinstance(data_sec, dict) and data_sec:
                hod_val = _najdi_cislo_z_sekcie(
                    data_sec,
                    ("hodiny", "odpracovane_hodiny", "hodiny_spolu", "hodiny_tento_tyzden", "hours"),
                )
                obrat_val = _najdi_cislo_z_sekcie(
                    data_sec,
                    ("obrat", "prijem", "suma", "celkova_suma", "obrat_eur", "revenue"),
                )
                pocet_val = _najdi_cislo_z_sekcie(
                    data_sec,
                    ("pocet", "pocet_dopytov", "pocet_akcii", "pocet_zaznamov", "count"),
                )
                stav_val = _najdi_text_z_sekcie(
                    data_sec,
                    ("status", "stav", "rezim", "psychohygiena", "stav_tyzdna"),
                )

                m_cols = st.columns(4)
                m_cols[0].metric(
                    "Odpracované hodiny",
                    f"{hod_val:g} h" if hod_val is not None else "—",
                )
                m_cols[1].metric(
                    "Objem / Obrat",
                    peniaze(obrat_val, "EUR") if obrat_val is not None else "—",
                )
                m_cols[2].metric(
                    "Počet záznamov",
                    f"{int(pocet_val)}" if pocet_val is not None else "—",
                )
                m_cols[3].metric(
                    "Stav",
                    stav_val if stav_val is not None else "—",
                )

                with st.expander("Všetky ukazovatele obdobia", expanded=False):
                    for k_item, v_item in data_sec.items():
                        st.write(f"**{k_item}:** {v_item}")
            else:
                st.caption("Žiadne dáta pre toto obdobie.")

    with st.container(border=True):
        st.subheader("📜 Posledné rozhodnutia a výnimky dirigenta")
        st.caption("Zdroj: `Archív/dirigent_rozhodnutia.json` (len čítanie)")
        pocet_zobrazit = st.selectbox(
            "Počet zobrazených záznamov",
            [5, 10, 15, 30],
            index=1,
            key="radar_log_limit",
        )
        log_list = list(rozhodnutia_log) if isinstance(rozhodnutia_log, (list, tuple)) else []
        vybrane_rozhodnutia = list(reversed(log_list))[: int(pocet_zobrazit)]
        if vybrane_rozhodnutia:
            df_log = pd.DataFrame(vybrane_rozhodnutia).rename(
                columns={"cas": "Čas", "typ": "Typ udalosti", "detail": "Detail"}
            )
            st.dataframe(df_log, use_container_width=True, hide_index=True)
        else:
            st.info("Zatiaľ nie sú zapísané žiadne rozhodnutia ani potvrdené výnimky dirigenta.")

elif "Systém & Diagnostika" in menu:
    st.header("🛠️ Systém & Diagnostika")
    st.caption("Radar, Sondár, Kalendár, samooprava a detailný Outbox ostávajú mimo bežného dispečingu.")
    try:
        from moduly.gmail_filter_modul import (
            GMAIL_QUERY,
            gmail_secrets_hladane_kluce,
            gmail_stav_pripojenia,
        )

        st.caption(f"Gmail filter: {GMAIL_QUERY}")
        gmail_stav = gmail_stav_pripojenia()
        st.caption(str(gmail_stav.get("sprava") or "Gmail nie je pripojený."))
        with st.expander("Gmail pripojenie", expanded=not bool(gmail_stav.get("pripojeny"))):
            secrets_kluce = gmail_secrets_hladane_kluce()
            token_kluce = ", ".join(f"`{kluc}`" for kluc in secrets_kluce.get("token") or ())
            creds_kluce = ", ".join(f"`{kluc}`" for kluc in secrets_kluce.get("credentials") or ())
            st.caption(
                "Streamlit Cloud / mobil: token v Secrets hľadá kľúče "
                f"{token_kluce} (authorized-user JSON alebo vnorený token). "
                f"OAuth klienta hľadá kľúče {creds_kluce}. "
                "Tajomstvá nepatria do git repozitára."
            )
            st.caption(
                "Ak access token vyprší, aplikácia ho ticho obnoví cez `refresh_token` v pamäti. "
                "Súbory `token.json` a `gmail_token.json` sa pri tom nemenia."
            )
            st.caption(
                "Lokálne: použite `gmail_token.json` v koreni projektu. "
                "Po doplnení tokenu stlačte na mostíku `Skontrolovať e-maily`."
            )
            if gmail_stav.get("zdroj") == "secrets":
                st.caption("Zdroj tokenu: Streamlit secrets.")
            elif gmail_stav.get("zdroj") == "subor":
                st.caption("Zdroj tokenu: lokálny súbor.")
    except Exception:
        st.caption("Gmail nie je pripojený.")
    git_vetva = _nazov_git_vetvy()
    if git_vetva:
        st.caption(f"Git vetva: {git_vetva}")
    st.caption(
        f"Štart výjazdu: {str(st.session_state.get('form_vychodisko') or 'Bratislava').strip() or 'Bratislava'}"
    )
    d1, d2, d3, d4, d5 = st.columns(5)
    if d1.button("🧬 Radar (len čítanie)", use_container_width=True, key="btn_diag_radar"):
        st.session_state[NAV_DIAG_KEY] = "radar"
        st.rerun()
    if d2.button("📥 Sondár (stav)", use_container_width=True, key="btn_diag_sondar"):
        st.session_state[NAV_DIAG_KEY] = "sondar"
        st.rerun()
    if d3.button("🗓️ Google Kalendár (stav)", use_container_width=True, key="btn_diag_gcal"):
        st.session_state[NAV_DIAG_KEY] = "gcal"
        st.rerun()
    if d4.button("🚨 Samooprava a anomálie", use_container_width=True, key="btn_diag_samooprava"):
        st.session_state[NAV_DIAG_KEY] = "samooprava"
        st.rerun()
    if d5.button("🔗 Reťazec objednávky", use_container_width=True, key="btn_diag_retazec"):
        st.session_state[NAV_DIAG_KEY] = "retazec"
        st.rerun()

    _vykresli_outbox_detail()

    df_kj_side = nacitaj_knihu_jazd_df(limit=500)
    km_jazdy_spolu = float(df_kj_side["km_spolu"].sum()) if (not df_kj_side.empty and "km_spolu" in df_kj_side.columns) else 0.0
    w_status = psych_report.get("weekly", {}) if isinstance(psych_report, dict) else {}
    tyzden_h = _cislo(w_status.get("hodiny"), 0.0)
    with st.expander("Štatistiky & prehľad výkonu", expanded=False):
        s_m1, s_m2 = st.columns(2)
        s_m1.metric("Všetky dopyty", metriky.get("pocet_vsetky", 0))
        s_m2.metric("Schválené", metriky.get("pocet_schvalene", 0))
        s_m3, s_m4 = st.columns(2)
        s_m3.metric("Obrat SR", peniaze(metriky.get("obrat_sr", 0.0), "EUR"))
        s_m4.metric("Obrat ČR", peniaze(metriky.get("obrat_cr", 0.0), "CZK"))
        s_m5, s_m6 = st.columns(2)
        s_m5.metric("Týždeň (h)", f"{tyzden_h:g} / 32 h")
        s_m6.metric("Kniha jázd", f"{km_jazdy_spolu:g} km")

    with st.expander("Pravidlá, režim, cenník & skratky", expanded=False):
        st.caption(
            "Cieľ ~5 000 €/mes. (~1 250 €/týždeň, ~400 €/deň)\n\n"
            "PO & PIA Home Office • UT–ŠT 4–10h (ideál 5–8h) • Víkend: len vzdelávanie/supervízia • "
            "Čas na ceste, buffer, ubytovanie, cenník SR/ČR a spájanie výjazdov\n\n"
            f"Cenník SR: {peniaze(sadzba_za_hodinu('Supervízia', 'SR'), 'EUR')}/h • "
            f"Cenník ČR: {peniaze(sadzba_za_hodinu('Supervízia', 'ČR'), 'CZK')}/h\n\n"
            "Skratky: SS = Skupinová supervízia, SI = Individuálna supervízia, KI = Krízová intervencia, "
            "V = Vzdelávanie, K = Konzultácia, Iné"
        )
        st.caption("Palivo, cena a spotreba sa upravujú priamo vo formulári dopytu pod výpočtom.")

    index_stav = str(st.session_state.get("db_query_index_stav") or "").strip()
    if not index_stav:
        try:
            from moduly.search_index_modul import stav_indexu

            index_stav = str((stav_indexu() or {}).get("popis") or "").strip()
        except Exception:
            index_stav = ""
    if index_stav:
        st.caption(index_stav)
    df_diag = st.session_state.get("db_query_df")
    if isinstance(df_diag, pd.DataFrame) and not df_diag.empty:
        with st.expander("Hromadný prehľad dopytov", expanded=False):
            st.dataframe(df_diag, use_container_width=True, hide_index=True)

elif "Veliteľský mostík" in menu:
    st.markdown(
        """
        <div class="neuro-banner">
            <h1 style="color: #ffffff !important; margin: 0; font-size: 1.9rem; letter-spacing: -0.01em;">🧠 Etien AI</h1>
        </div>
        """,
        unsafe_allow_html=True,
    )

    @st.fragment(run_every="30s")
    def _sekcia_databazovy_dopyt() -> None:
        try:
            pocet_novych = int(pocet_novych_dopytov())
        except Exception:
            pocet_novych = 0
        if pocet_novych < 0:
            pocet_novych = 0

        with st.container(key="inbox_dopyty_grid"):
            col_nazov, col_btn, col_info = st.columns(
                [1.2, 1.8, 2.2],
                vertical_alignment="center",
                gap="small",
                wrap=True,
            )
            if "q_search_text" not in st.session_state:
                st.session_state["q_search_text"] = ""
            if "stav_filter_dopytov" not in st.session_state:
                st.session_state["stav_filter_dopytov"] = "VŠETKY"
            q_hladaj = st.text_input(
                "Hľadať dopyt",
                key="q_search_text",
                placeholder="partner, mesto, služba…",
            )
            stav_filter = st.selectbox(
                "Filter stavu",
                ["VŠETKY", "NOVÝ", "ROZPRACOVANÉ", "SCHVÁLENÉ", "VYJEDNÁVANIE", "FAKTUROVANÉ", "ZAMIETNUTÉ"],
                key="stav_filter_dopytov",
            )
            limit_rows = 20
            col_nazov.markdown('<div class="compact-section-title">E-maily</div>', unsafe_allow_html=True)
            col_nazov.markdown('<div class="compact-section-title">Dopyty</div>', unsafe_allow_html=True)
            with col_btn:
                skontrolovat_emaily = st.button(
                    "Skontrolovať e-maily",
                    key="btn_gmail_dry_run",
                    use_container_width=True,
                )
                nacitat = st.button("Načítať záznam", key="btn_query_db", use_container_width=True)
            if skontrolovat_emaily:
                try:
                    with st.spinner("Prebieha kontrola e-mailov…"):
                        st.session_state["gmail_dry_run_vysledok"] = _gmail_kontrola_s_timeoutom(
                            GMAIL_RUCNE_TIMEOUT_S
                        )
                except Exception:
                    st.session_state["gmail_dry_run_vysledok"] = _gmail_prazdny_vysledok(
                        "Kontrola e-mailov sa nespustila."
                    )
                gmail_vysledok = st.session_state.get("gmail_dry_run_vysledok")
                if isinstance(gmail_vysledok, dict) and gmail_vysledok.get("pripojeny") is not False:
                    try:
                        from moduly.gmail_filter_modul import zapis_dopyty_z_vysledku

                        zapis_dopyty_z_vysledku(gmail_vysledok)
                    except Exception:
                        pass
                st.rerun()
            gmail_vysledok_riadok = st.session_state.get("gmail_dry_run_vysledok")
            gmail_sprava = ""
            if isinstance(gmail_vysledok_riadok, dict):
                gmail_sprava = str(gmail_vysledok_riadok.get("sprava") or "")
            with col_info:
                if gmail_sprava:
                    st.markdown(
                        f'<div class="db-query-title"><span class="db-query-badge db-query-badge-idle email-check-status">{html.escape(gmail_sprava)}</span></div>',
                        unsafe_allow_html=True,
                    )
                if pocet_novych > 0:
                    st.markdown(
                        f'<div class="db-query-title"><span class="db-query-badge db-query-badge-alert">Databázový dopyt · {pocet_novych}</span></div>',
                        unsafe_allow_html=True,
                    )
                else:
                    st.markdown(
                        '<div class="db-query-title"><span class="db-query-badge db-query-badge-idle">Databázový dopyt · 0</span></div>',
                        unsafe_allow_html=True,
                    )

        if nacitat:
            st.session_state.pop("dopyt_vymaz_pending_id", None)
            try:
                from moduly.search_index_modul import nacitaj_pre_ui

                hladanie = nacitaj_pre_ui(
                    str(q_hladaj or ""),
                    filter_stav=stav_filter,
                    limit=int(limit_rows),
                )
                st.session_state["db_query_df"] = pd.DataFrame(hladanie.get("vysledky") or [])
                st.session_state["db_query_index_stav"] = str(hladanie.get("popis") or "")
            except Exception:
                st.session_state["db_query_df"] = _bezpecne_volaj_dirigenta(
                    neuro,
                    "query_dopyty_db",
                    pd.DataFrame(),
                    filter_stav=stav_filter,
                    limit=int(limit_rows),
                )
                st.session_state["db_query_index_stav"] = "Index: fallback cez pôvodný výpis."
        df_q = st.session_state.get("db_query_df")
        if isinstance(df_q, pd.DataFrame) and not df_q.empty:
            with st.container(key="dopyty_akcne_riadky"):
                for zaznam in df_q.to_dict(orient="records"):
                    try:
                        dopyt_id = int(zaznam.get("id"))
                    except Exception:
                        continue
                    if dopyt_id <= 0:
                        continue
                    with st.container(border=True, key=f"dopyt_riadok_{dopyt_id}"):
                        c_sum, c_open, c_stav, c_cmd, c_del = st.columns(
                            [4.6, 0.85, 1.05, 1.1, 1.0],
                            vertical_alignment="center",
                            wrap=True,
                        )
                        c_sum.markdown(
                            f'<p class="dopyt-akcia-suhrn">{html.escape(_suhrn_dopytu(zaznam))}</p>',
                            unsafe_allow_html=True,
                        )
                        if c_open.button("Otvoriť", key=f"btn_dopyt_otvor_{dopyt_id}", use_container_width=True):
                            st.session_state.pop("dopyt_vymaz_pending_id", None)
                            celkovy_zaznam = _nacitaj_dopyt_pre_akciu(dopyt_id, zaznam)
                            if celkovy_zaznam:
                                prenes_dopyt_do_etien_command(celkovy_zaznam, prepni_na_mostik=True)
                                if not str(st.session_state.get(FRAGMENT_AKCIA_KEY) or "").startswith("Rozpracovaná"):
                                    st.session_state[AKTIVNY_DOPYT_ID_KEY] = dopyt_id
                                    st.session_state[FRAGMENT_AKCIA_KEY] = f"Dopyt #{dopyt_id} je otvorený."
                                    st.toast(f"Dopyt #{dopyt_id} je otvorený.")
                                st.rerun()
                            else:
                                st.session_state[FRAGMENT_AKCIA_KEY] = f"Dopyt #{dopyt_id} sa nepodarilo načítať."
                                st.rerun()
                        with c_stav.popover("Spracovať", use_container_width=True):
                            novy_stav = st.selectbox(
                                "Nový stav",
                                ["SCHVÁLENÉ", "VYJEDNÁVANIE", "FAKTUROVANÉ", "ZAMIETNUTÉ"],
                                key=f"act_dopyt_stav_{dopyt_id}",
                            )
                            if st.button("Uložiť stav", key=f"btn_dopyt_uloz_stav_{dopyt_id}", use_container_width=True):
                                if _bezpecne_volaj_dirigenta(neuro, "update_dopyt_stav_db", False, dopyt_id, novy_stav):
                                    _obnov_zoznam_dopytov(stav_filter, int(limit_rows))
                                    osviez_dirigent_cache()
                                    st.session_state[FRAGMENT_AKCIA_KEY] = f"Dopyt #{dopyt_id} má stav {novy_stav}."
                                    st.toast(f"Dopyt #{dopyt_id} má stav {novy_stav}.")
                                    st.rerun()
                                else:
                                    st.session_state[FRAGMENT_AKCIA_KEY] = (
                                        f"Dopyt #{dopyt_id} sa nepodarilo aktualizovať."
                                    )
                                    st.rerun()
                        if c_cmd.button("Do Command", key=f"btn_dopyt_command_{dopyt_id}", use_container_width=True):
                            st.session_state.pop("dopyt_vymaz_pending_id", None)
                            celkovy_zaznam = _nacitaj_dopyt_pre_akciu(dopyt_id, zaznam)
                            if celkovy_zaznam:
                                prenes_dopyt_do_etien_command(celkovy_zaznam, prepni_na_mostik=True)
                                if str(st.session_state.get(FRAGMENT_AKCIA_KEY) or "").startswith("Do karty"):
                                    st.toast(f"Dopyt #{dopyt_id} je v Command.")
                                st.rerun()
                            else:
                                st.session_state[FRAGMENT_AKCIA_KEY] = f"Dopyt #{dopyt_id} sa nepodarilo načítať."
                                st.rerun()
                        pending_vymaz = st.session_state.get("dopyt_vymaz_pending_id")
                        if pending_vymaz == dopyt_id:
                            if c_del.button("Potvrdiť", key=f"btn_dopyt_potvrd_vymaz_{dopyt_id}", use_container_width=True):
                                if _bezpecne_volaj_dirigenta(neuro, "delete_dopyt_db", False, dopyt_id):
                                    st.session_state.pop("dopyt_vymaz_pending_id", None)
                                    _obnov_zoznam_dopytov(stav_filter, int(limit_rows))
                                    osviez_dirigent_cache()
                                    st.session_state[FRAGMENT_AKCIA_KEY] = f"Dopyt #{dopyt_id} je vymazaný."
                                    st.toast(f"Dopyt #{dopyt_id} je vymazaný.")
                                    st.rerun()
                                else:
                                    st.session_state[FRAGMENT_AKCIA_KEY] = f"Dopyt #{dopyt_id} sa nepodarilo vymazať."
                                    st.rerun()
                        elif c_del.button("Vymazať", key=f"btn_dopyt_vymaz_{dopyt_id}", use_container_width=True):
                            st.session_state["dopyt_vymaz_pending_id"] = dopyt_id
                            st.session_state[FRAGMENT_AKCIA_KEY] = f"Dopyt #{dopyt_id}: potvrďte vymazanie."
                            st.rerun()

        akcia_fragmentu = str(st.session_state.get(FRAGMENT_AKCIA_KEY) or "").strip()
        if akcia_fragmentu:
            st.caption(akcia_fragmentu)

    _sekcia_databazovy_dopyt()

    gmail_vysledok = st.session_state.get("gmail_dry_run_vysledok")
    if isinstance(gmail_vysledok, dict):
        from moduly.gmail_filter_modul import predvyplnenie_formulara

        dopyty = [v for v in (gmail_vysledok.get("vlakna") or []) if isinstance(v, dict)]
        for vlakno in dopyty:
            id_hash = str(vlakno.get("id_hash") or "x")
            with st.expander(f"Karta dopytu {id_hash}", expanded=False):
                for riadok in vlakno.get("prehlad") or []:
                    st.write(f"- {riadok}")
                formular = vlakno.get("formular") if isinstance(vlakno.get("formular"), dict) else {}
                if formular and formular.get("citlive") is not True:
                    st.caption(
                        f"{formular.get('organizacia') or '—'} · {formular.get('sluzba') or '—'} · "
                        f"{formular.get('datum') or 'bez dátumu'} · {formular.get('hodiny') or '—'} h"
                    )
                if st.button("Otvoriť", key=f"btn_gmail_otvor_{id_hash}"):
                    from databaze import nacitaj_dopyt

                    zaznam = None
                    if vlakno.get("dopyt_id"):
                        zaznam = nacitaj_dopyt(int(vlakno.get("dopyt_id")))
                    payload = predvyplnenie_formulara(zaznam or vlakno)
                    payload["id"] = vlakno.get("dopyt_id") or payload.get("dopyt_id")
                    prenes_dopyt_do_etien_command(payload, prepni_na_mostik=True)
                    st.rerun()
        ids_na_stitok = [
            str(v.get("id") or "")
            for v in dopyty
            if str(v.get("id") or "").strip() and v.get("odmietnute") is not True
        ]
        if ids_na_stitok:
            potvrd_stitok = st.checkbox(
                "Potvrdzujem označenie náhľadu štítkom Etien/Spracované",
                value=False,
                key="chk_gmail_stitok",
            )
            if st.button("Označiť Etien/Spracované", key="btn_gmail_stitok", disabled=not potvrd_stitok):
                from moduly.gmail_filter_modul import oznac_spracovane

                st.session_state["gmail_stitok_vysledok"] = oznac_spracovane(
                    ids_na_stitok,
                    potvrdene_clovekom=True,
                    dry_run=False,
                )
        if dopyty:
            for vlakno in dopyty:
                if vlakno.get("odmietnute") is True or vlakno.get("citlive") is True:
                    continue
                id_hash = str(vlakno.get("id_hash") or "x")
                exp_key = f"exp_gmail_odpoved_{id_hash}"
                with st.expander(
                    "Odpoveď (na vyžiadanie)",
                    expanded=False,
                    key=exp_key,
                    on_change="rerun",
                ):
                    if st.session_state.get(exp_key):
                        from moduly.gmail_filter_modul import navrh_odpovede

                        navrh = navrh_odpovede(vlakno)
                        if "+421 908 166 828" not in navrh:
                            navrh = navrh.rstrip() + "\nTel.: +421 908 166 828"
                        st.text(navrh)
        stitok_vysledok = st.session_state.get("gmail_stitok_vysledok")
        if isinstance(stitok_vysledok, dict) and stitok_vysledok.get("dovod"):
            st.caption(str(stitok_vysledok.get("dovod")))

    # ==========================================
    # ETIEN-COMMAND & KARTA DOPYTU
    # ==========================================
    with st.container(border=True):
        st.markdown("**Krajina / región**")
        kraj_teraz = str(st.session_state.get("form_krajina_sel") or "SR")
        k_sr, k_cz = st.columns(2)
        k_sr.button(
            "SR",
            key="btn_krajina_sr",
            use_container_width=True,
            type="primary" if kraj_teraz == "SR" else "secondary",
            on_click=_nastav_krajinu_rychlo,
            args=("SR",),
        )
        k_cz.button(
            "CZ",
            key="btn_krajina_cz",
            use_container_width=True,
            type="primary" if kraj_teraz == "ČR" else "secondary",
            on_click=_nastav_krajinu_rychlo,
            args=("CZ",),
        )
        p1, p2, p3, p4 = st.columns(4)
        p1.button("SR Trnava", key="btn_predvolba_sr_trnava", use_container_width=True, on_click=_aplikuj_rychlu_predvolbu_formulara, args=("SR Trnava SI",))
        p2.button("SR Piešťany", key="btn_predvolba_sr_piestany", use_container_width=True, on_click=_aplikuj_rychlu_predvolbu_formulara, args=("SR Piešťany SS",))
        p3.button("CZ Brno", key="btn_predvolba_cz_brno", use_container_width=True, on_click=_aplikuj_rychlu_predvolbu_formulara, args=("CZ Brno SI",))
        p4.button("CZ Praha", key="btn_predvolba_cz_praha", use_container_width=True, on_click=_aplikuj_rychlu_predvolbu_formulara, args=("CZ Praha SS",))
        stav_predvolby = str(st.session_state.get(PREDVOLBA_STAV_KEY) or "").strip()
        if stav_predvolby:
            st.markdown(
                f'<p class="etien-predvolba-stav">{html.escape(stav_predvolby)}</p>',
                unsafe_allow_html=True,
            )

        f1, f2, f3 = st.columns([1.05, 1.85, 1.35])
        cmd_datum = f1.date_input("Dátum akcie", key="form_datum_akcie")
        form_miesto = f2.text_input(
            "Organizácia / partner",
            key="form_miesto",
            on_change=_on_form_miesto_change,
        )
        form_miesto_akcie = f3.text_input(
            "Mesto / obec",
            key="form_miesto_akcie",
            on_change=_on_mesto_change,
        )
        if not str(st.session_state.get("form_vychodisko") or "").strip():
            st.session_state["form_vychodisko"] = "Bratislava"
        form_vychodisko = str(st.session_state.get("form_vychodisko") or "Bratislava").strip() or "Bratislava"
        kraj_kod = str(st.session_state.get("form_krajina_sel") or "SR")
        if kraj_kod not in LEGISLATIVA:
            kraj_kod = "SR"
            st.session_state["form_krajina_sel"] = kraj_kod
        mena_kod = LEGISLATIVA[kraj_kod]["mena"]
        sym_kod = LEGISLATIVA[kraj_kod]["symbol"]
        if str(st.session_state.get("form_mena") or "") != mena_kod:
            _aktualizuj_menu_a_legislativu()
            mena_kod = LEGISLATIVA[kraj_kod]["mena"]
            sym_kod = LEGISLATIVA[kraj_kod]["symbol"]

        with st.container(key="time_row_box"):
            t1, t2, t3, t4, t5 = st.columns([0.96, 0.96, 1.02, 1.02, 1.28], gap="small")
            sluzba_od_val = t1.time_input(
                "Začiatok služby",
                key="form_sluzba_od",
                on_change=_on_sluzba_od_change,
            )
            sluzba_do_val = t2.time_input(
                "Koniec služby",
                key="form_sluzba_do",
                on_change=_on_sluzba_do_change,
            )
            cesta_od_val = t3.time_input(
                "Odchod",
                key="form_cesta_od",
                on_change=_on_casy_cesty_change,
            )
            cesta_do_val = t4.time_input(
                "Návrat",
                key="form_cesta_do",
                on_change=_on_casy_cesty_change,
            )
            form_cesta = t5.number_input(
                "Čas na ceste tam+späť (h)",
                min_value=0.0,
                max_value=24.0,
                step=0.1,
                key="form_cesta",
                on_change=_on_cesta_hodiny_change,
            )

        rows_state = st.session_state.get(SERVICE_ROWS_KEY) or []
        polozky_s_hodinami_a_sadzbou: list[tuple[str, float, float]] = []

        with st.container(key="service_rows_block"):
            for idx_r, r_item in enumerate(rows_state):
                rid = str(r_item.get("id") or f"srv_{idx_r}")
                st.session_state.setdefault(f"row_sluzba_{rid}", r_item.get("sluzba") or sluzby_moznosti[0])
                st.session_state.setdefault(f"row_hodiny_{rid}", _cislo(r_item.get("hodiny"), 1.0))
                st.session_state.setdefault(
                    f"row_sadzba_{rid}",
                    _cislo(
                        r_item.get("sadzba"),
                        _predvolena_sadzba_pre_sluzbu(str(st.session_state[f"row_sluzba_{rid}"]), kraj_kod),
                    ),
                )
                st.session_state[f"row_sadzba_{rid}"] = _zaokruhli_cenu_za_hodinu(
                    st.session_state.get(f"row_sadzba_{rid}"),
                    kraj_kod,
                )

                sl_sel, hd_val, sz_val = _vykresli_riadok_sluzby(
                    idx_r=idx_r,
                    rid=rid,
                    sluzby_moznosti=sluzby_moznosti,
                    kraj_kod=kraj_kod,
                    mena_kod=mena_kod,
                    sym_kod=sym_kod,
                    moze_zmazat=idx_r > 0,
                )

                polozky_s_hodinami_a_sadzbou.append((sl_sel, hd_val, sz_val))

            with st.container(key="add_service_wrap"):
                add_col, _add_rest = st.columns([1.55, 3.45])
                add_col.button(
                    "➕ Pridať ďalšiu službu",
                    key="btn_pridaj_sluzbu_riadok",
                    type="tertiary",
                    on_click=_pridaj_riadok_sluzby,
                )

        kontext_vynimky = _kontext_vynimky(cmd_datum, str(form_miesto or form_miesto_akcie or "").strip())
        potvrdena_vynimka = _synchronizuj_suhlas_vynimky(kontext_vynimky)
        sluzba_pre_kontrolu = _sluzba_z_riadkov_formulara()
        km_pre_kontrolu = _aktualne_km_spolu()
        cesta_pre_kontrolu = 0.0 if km_pre_kontrolu <= 0.0 else max(0.0, _cislo(form_cesta, 0.0))
        ubyt_pre_kontrolu = max(0.0, _cislo(st.session_state.get("form_ubyt"), 0.0))
        zasah_ho, dovody_ho = _zasah_do_home_office(
            cmd_datum,
            sluzba_pre_kontrolu,
            km_pre_kontrolu,
            cesta_pre_kontrolu,
            ubyt_pre_kontrolu,
            str(form_miesto or form_miesto_akcie or "").strip(),
        )
        audit_vynimky = _audit_vynimky_formulara(
            datum=cmd_datum,
            miesto=str(form_miesto or form_miesto_akcie or "").strip(),
            sluzba=sluzba_pre_kontrolu,
            hodiny=_aktualny_sucet_hodin_z_riadkov(),
            cesta_h=cesta_pre_kontrolu,
            km=km_pre_kontrolu,
            ubytovanie=ubyt_pre_kontrolu,
            krajina=kraj_kod,
            vynimka_potvrdena=bool(potvrdena_vynimka and zasah_ho),
        )

        k1, k2 = st.columns([1.4, 1.1])
        k1.text_input("Kontakt e-mail", key="form_kontakt_email")
        k2.text_input("Kontakt telefón", key="form_kontakt_telefon")
        st.text_input("Poznámka", key="form_poznamka")
        st.session_state.setdefault(CEZ_KEY, [])
        st.session_state.setdefault(NAVRAT_KEY, True)
        if _medzizastavky_zaznamy():
            _vycisti_medzizastavky()

        st.markdown('<div class="etien-section-box">', unsafe_allow_html=True)
        k1, k2, k6 = st.columns([1.2, 1.0, 1.0])
        form_km = k1.number_input(
            "Kilometre (km)",
            min_value=0.0,
            step=5.0,
            key="form_km",
            on_change=_on_km_alebo_rezim_change,
        )
        k2.markdown('<div style="padding-top:1.85rem;"></div>', unsafe_allow_html=True)
        if _medzizastavky_ciste():
            km_tam_a_spat = False
            k2.caption("Súčet úsekov, bez ×2.")
        else:
            km_tam_a_spat = k2.checkbox(
                "Tam a späť (×2)",
                key="form_km_tam_a_spat",
                on_change=_on_tam_a_spat_change,
            )
        form_ubyt = k6.number_input(
            f"Ubytovanie ({sym_kod})",
            min_value=0.0,
            step=5.0,
            key="form_ubyt",
            on_change=_on_ubyt_change,
        )
        if _chyba_trasy_bez_km():
            st.warning(
                "CHYBA_TRASY: cieľ je mimo východiska a chýbajú kilometre alebo trasa. "
                "Zhodné časy služby a cesty sa nepočítajú ako kompletný výjazd."
            )
        st.caption(
            "Zdroj trasy: "
            f"{popis_zdroja(st.session_state.get('form_km_zdroj'), st.session_state.get('form_km_zdroj_povodny'))}"
            " · cache drží jednosmerné km aj čas jazdy."
        )
        cache_a, cache_b = st.columns(2)
        cache_a.button(
            "Uložiť km do cache",
            key="btn_uloz_km_cache",
            use_container_width=True,
            on_click=_uloz_aktualne_km_do_cache,
        )
        cache_b.button(
            "Zmazať z cache",
            key="btn_zmaz_km_cache",
            use_container_width=True,
            on_click=_zmaz_aktualnu_trasu_z_cache,
        )
        st.markdown("</div>", unsafe_allow_html=True)

        with st.expander("Úprava výpočtu, palivo, cena a spotreba", expanded=True):
            u1, u2, u3, u4 = st.columns(4)
            u1.number_input(
                f"Úprava ceny za čas na ceste ({sym_kod})",
                step=50.0 if kraj_kod == "ČR" else 1.0,
                key="form_uprava_ceny_cesty",
                on_change=_on_uprava_ceny_cesty_change,
            )
            u2.number_input(
                "Spotreba (l/100 km)",
                min_value=0.0,
                max_value=50.0,
                step=0.1,
                key="form_spotreba_100km",
                on_change=_on_spotreba_change,
            )
            paliva_kraj = REFERENCNE_CENY_PALIV.get(kraj_kod, REFERENCNE_CENY_PALIV["SR"])
            if str(st.session_state.get("form_palivo_typ") or "") not in paliva_kraj:
                prvy_p, predvolena_cena = _predvolene_palivo(kraj_kod)
                st.session_state["form_palivo_typ"] = prvy_p
                st.session_state["form_cena_paliva"] = predvolena_cena
            u3.selectbox(
                "Palivo",
                list(paliva_kraj.keys()),
                key="form_palivo_typ",
                on_change=_on_typ_paliva_change,
            )
            u4.number_input(
                f"Cena paliva za liter ({sym_kod})",
                min_value=0.0,
                step=0.02,
                key="form_cena_paliva",
                on_change=_on_cena_paliva_change,
            )

        form_spotreba = max(0.0, _cislo(st.session_state.get("form_spotreba_100km"), DEFAULT_SPOTREBA_L_100KM))
        palivo_typ_sel = str(st.session_state.get("form_palivo_typ") or DEFAULT_PALIVO_TYP.get(kraj_kod, DEFAULT_PALIVO_TYP["SR"]))
        form_cena_paliva = max(0.0, _cislo(st.session_state.get("form_cena_paliva"), _predvolene_palivo(kraj_kod)[1]))
        st.session_state["form_korekcia"] = 0.0
        form_uprava_cesty = _cislo(st.session_state.get("form_uprava_ceny_cesty"), 0.0)

        km_spolu_efektivne = _aktualne_km_spolu()
        form_cesta_pre_vypocet = 0.0 if km_spolu_efektivne <= 0.0 else form_cesta
        spolu_hodiny = round(sum(hd for _, hd, _ in polozky_s_hodinami_a_sadzbou), 1)
        sluzba_kombi = " + ".join(naz for naz, _, _ in polozky_s_hodinami_a_sadzbou if naz) or sluzby_moznosti[0]
        rozpis_sluzieb_txt = " + ".join(
            f"{naz} ({_sk_cislo(hd, 1)} h × {peniaze(sz, mena_kod)}/h)" for naz, hd, sz in polozky_s_hodinami_a_sadzbou
        )
        text_km = _text_rezie_km(float(form_km), km_spolu_efektivne, bool(km_tam_a_spat))

        balík = _vypocitaj_kompletny_balík_sum(
            polozky_s_hodinami_a_sadzbou=polozky_s_hodinami_a_sadzbou,
            cas_cesta_h=form_cesta_pre_vypocet,
            kilometre_spolu=km_spolu_efektivne,
            spotreba_l_100km=form_spotreba,
            cena_paliva=form_cena_paliva,
            ubytovanie=form_ubyt,
            krajina_kod=kraj_kod,
            korekcia=0.0,
            uprava_ceny_casu_cesty=form_uprava_cesty,
        )
        sucet_poloziek = round(
            float(balík["suma_sluzba"])
            + float(balík["suma_cesta"])
            + float(balík["suma_km"])
            + float(balík["suma_ubytovanie"]),
            2,
        )
        celkova_suma_balika = round(float(balík["celkova_suma"]), 2)
        if abs(celkova_suma_balika - sucet_poloziek) > 0.001:
            celkova_suma_balika = sucet_poloziek

        sluzba_cas_str = f"{sluzba_od_val.strftime('%H:%M')}–{sluzba_do_val.strftime('%H:%M')}"
        cesta_cas_str = f"{cesta_od_val.strftime('%H:%M')}–{cesta_do_val.strftime('%H:%M')}"
        okno_cesty_h = _rozdiel_casov_v_hodinach(cesta_od_val, cesta_do_val)
        rezerva_okna_h = round(max(0.0, okno_cesty_h - float(spolu_hodiny) - float(form_cesta_pre_vypocet)), 2)
        priame_naklady_val = round(float(balík["suma_km"]) + float(balík["suma_ubytovanie"]), 2)
        cisty_vynos_val = round(float(celkova_suma_balika) - priame_naklady_val, 2)
        hodnota_cesty_val = float(balík["suma_cesta"])
        if spolu_hodiny > 0:
            realny_hod_vynos_val = round((cisty_vynos_val - hodnota_cesty_val) / float(spolu_hodiny), 2)
        else:
            realny_hod_vynos_val = 0.0

        st.markdown(
            f"""
            <div class="etien-summary-bar">
                <div class="etien-summary-detail">
                    <span>Čas služby: {sluzba_cas_str} ({_sk_cislo(spolu_hodiny, 1)} h)</span>
                    <span>Čas cesty: {cesta_cas_str} (okno {_sk_cislo(okno_cesty_h, 1)} h = služba {_sk_cislo(spolu_hodiny, 1)} h + cesta {_sk_cislo(form_cesta_pre_vypocet, 1)} h + rezerva {_sk_cislo(rezerva_okna_h, 1)} h)</span>
                    <span>Trasa: {html.escape(text_km)}</span>
                    <span>Služby ({html.escape(rozpis_sluzieb_txt)}): {peniaze(balík["suma_sluzba"], mena_kod)}</span>
                    <span>Cesta (čas): {peniaze(balík["suma_cesta"], mena_kod)}</span>
                    <span>Cesta (palivo/km, {_sk_cislo(km_spolu_efektivne)} km · {_sk_cislo(form_spotreba)} l/100 km · {peniaze(form_cena_paliva, mena_kod)}/l): {peniaze(balík["suma_km"], mena_kod)}</span>
                    <span>Ubytovanie: {peniaze(balík["suma_ubytovanie"], mena_kod)}</span>
                    <span>Súčet položiek: {peniaze(balík["suma_sluzba"], mena_kod)} + {peniaze(balík["suma_cesta"], mena_kod)} + {peniaze(balík["suma_km"], mena_kod)} + {peniaze(balík["suma_ubytovanie"], mena_kod)} = {peniaze(sucet_poloziek, mena_kod)}</span>
                </div>
                <div class="etien-summary-result">
                    <span class="etien-summary-total">Spolu {peniaze(celkova_suma_balika, mena_kod)}</span>
                    <span class="etien-summary-yield">Reálny výnos / h {peniaze(realny_hod_vynos_val, mena_kod)}</span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        ma_vyplneny_ciel = bool(str(form_miesto or form_miesto_akcie or "").strip())
        prekrytie = _over_prekrytie_terminu(
            cmd_datum,
            str(form_miesto or form_miesto_akcie or "").strip(),
            kraj_kod,
            cesta_od_val.strftime("%H:%M"),
            sluzba_do_val.strftime("%H:%M"),
        )
        info_rezimu = _tiche_info_rezimu(cmd_datum, audit_vynimky, False, ma_vyplneny_ciel)
        rozhodnutie = _rozhodnutie_zapisu(
            ma_ciel=ma_vyplneny_ciel,
            piatok_zasah=zasah_ho,
            dovody_piatok=dovody_ho,
            potvrdena=bool(st.session_state.get("chk_potvrd_vynimku", False)),
            info=info_rezimu,
        )
        _bezpecne_volaj_dirigenta(
            neuro,
            "evaluate_schedule_and_economics",
            {},
            datum_str=cmd_datum.strftime("%Y-%m-%d"),
            sluzba_typ=_zakladna_sluzba_pre_cennik(sluzba_kombi),
            suma_eur=round(float(balík["suma_sluzba"]), 2),
            hodiny_sluzba=spolu_hodiny,
            hodiny_cesta=form_cesta_pre_vypocet,
            km=km_spolu_efektivne,
            ubytovanie_eur=form_ubyt,
            krajina=kraj_kod,
            vynimka_potvrdena=bool(rozhodnutie["vynimka_potvrdena"]),
            partner_nazov=form_miesto,
            mena_vstupu=mena_kod,
        )
        if ma_vyplneny_ciel or rozhodnutie["requires_override"]:
            st.markdown(
                f'<div class="etien-zona-stav">{html.escape(str(rozhodnutie["odznak"]))} '
                f'Zóna: {html.escape(str(rozhodnutie["zona"]))}</div>',
                unsafe_allow_html=True,
            )
        if bool(st.session_state.get(MISSING_TARGET_ATTEMPT_KEY, False)) and not ma_vyplneny_ciel:
            st.warning("🟠 Doplňte cieľ, partnera alebo región.")
        if rozhodnutie["requires_override"]:
            _zobraz_blok_vynimky(list(rozhodnutie["dovody"]), kontext_vynimky, bool(rozhodnutie["vynimka_potvrdena"]))
            rozhodnutie = _rozhodnutie_zapisu(
                ma_ciel=ma_vyplneny_ciel,
                piatok_zasah=True,
                dovody_piatok=dovody_ho,
                potvrdena=bool(st.session_state.get("chk_potvrd_vynimku", False)),
                info=info_rezimu,
            )
        for poznamka in rozhodnutie["info"]:
            st.caption(poznamka)
        if ma_vyplneny_ciel:
            gcal_kolizie = prekrytie.get("gcal_kolizie") if isinstance(prekrytie.get("gcal_kolizie"), list) else []
            if gcal_kolizie:
                for kolizia in gcal_kolizie:
                    if not isinstance(kolizia, dict):
                        continue
                    od_k = str(kolizia.get("od") or "").strip()
                    do_k = str(kolizia.get("do") or "").strip()
                    cas_k = f"{od_k}–{do_k}" if do_k else od_k
                    nazov_k = str(kolizia.get("nazov") or "Udalosť").strip()
                    st.warning(f"Google Kalendár: {cas_k} · {nazov_k}")
            elif not bool(prekrytie.get("gcal_dostupny")):
                st.caption(str(prekrytie.get("dovod") or "Google Kalendár sa nepodarilo overiť."))
            if not gcal_kolizie:
                for diagnostika in prekrytie.get("lokalne_diagnostiky") or []:
                    text_diag = str(diagnostika or "").strip()
                    if text_diag:
                        st.caption(text_diag)
        if rozhodnutie["blokovat_zapis"]:
            prehraj_zvuk_vynimky(zvuk_vynimky)

        blokovane_bez_potvrdenia = bool(rozhodnutie["blokovat_zapis"])
        vyzaduje_odsuhlasenie = bool(rozhodnutie["requires_override"])
        potvrdena_vynimka_val = bool(rozhodnutie["vynimka_potvrdena"])

        try:
            from moduly.calendar_guard_modul import vypocitaj_etag
            from moduly.dispatch_policy_modul import vyhodnot_pre_nahlad, vysvetlenie_dispatch
            from moduly.preview_hub_modul import PREVIEW_HASH_KEY, build_inquiry_payload, payload_hash

            nahlad_payload = build_inquiry_payload(
                {
                    "dopyt_id": st.session_state.get(AKTIVNY_DOPYT_ID_KEY) or "",
                    "klient": str(form_miesto or form_miesto_akcie or "").strip(),
                    "partner": str(form_miesto or form_miesto_akcie or "").strip(),
                    "datum": cmd_datum.strftime("%Y-%m-%d"),
                    "cas_od": sluzba_od_val.strftime("%H:%M"),
                    "cas_do": sluzba_do_val.strftime("%H:%M"),
                    "trasa": f"{str(form_vychodisko or 'Bratislava').strip()} → {_ciel_pre_trasu()} · {text_km}",
                    "rozsah_prace": f"{sluzba_kombi} ({_sk_cislo(spolu_hodiny, 1)} h)",
                    "suma": peniaze(celkova_suma_balika, mena_kod),
                    "email": str(st.session_state.get("form_preview_email") or ""),
                    "telefon": str(st.session_state.get("form_preview_telefon") or ""),
                    "mena": mena_kod,
                    "pouzit_sablonu": bool(st.session_state.get("preview_whatsapp_sablona")),
                    "template_id": "preview_template" if st.session_state.get("preview_whatsapp_sablona") else "",
                }
            )
            aktualny_hash = str(st.session_state.get(PREVIEW_HASH_KEY) or payload_hash(nahlad_payload))
            dispatch_navrh = {
                "datum": cmd_datum.strftime("%Y-%m-%d"),
                "cas": sluzba_od_val.strftime("%H:%M"),
                "cas_od": sluzba_od_val.strftime("%H:%M"),
                "koniec": sluzba_do_val.strftime("%H:%M"),
                "cas_do": sluzba_do_val.strftime("%H:%M"),
                "miesto": str(form_miesto_akcie or form_miesto or "").strip(),
                "partner": str(form_miesto or form_miesto_akcie or "").strip(),
                "klient": str(form_miesto or form_miesto_akcie or "").strip(),
                "km": float(km_spolu_efektivne),
                "payload_hash": aktualny_hash,
                "verzia": aktualny_hash or "1",
            }
            dispatch_vysledok = vyhodnot_pre_nahlad(
                dispatch_navrh,
                payload_hash=aktualny_hash,
                ocakavany_hash=aktualny_hash,
                dry_run=True,
            )
            aktualny_etag = vypocitaj_etag(dispatch_navrh)
            st.session_state["calendar_payload_hash"] = aktualny_hash
            st.session_state["calendar_etag"] = aktualny_etag
            st.session_state["dispatch_policy_vysledok"] = dispatch_vysledok
            precheck = dispatch_vysledok.get("precheck") if isinstance(dispatch_vysledok.get("precheck"), dict) else {}
            kolizie = precheck.get("kolizie") if isinstance(precheck.get("kolizie"), list) else []
            chyba_termin = bool(precheck.get("ma_koliziu") or kolizie)
            hash_ok = dispatch_vysledok.get("hash_zhoda") is not False
            lokalita_chyba = (not ma_vyplneny_ciel) and bool(st.session_state.get(MISSING_TARGET_ATTEMPT_KEY, False))
            problem = ""
            navrh = ""
            if lokalita_chyba:
                problem = "Chýba lokalita, termín sa nedá spoľahlivo overiť."
                navrh = "Čo s tým: doplniť lokalitu."
            elif chyba_termin:
                problem = "Termín koliduje alebo travel buffer nesedí."
                navrh = "Čo s tým: posun termínu alebo online forma."
            elif not hash_ok:
                problem = "Náhľad sa zmenil, dispečing treba prepočítať."
                navrh = "Čo s tým: skontrolujte údaje a zopakujte náhľad."
            if problem:
                st.warning(problem)
                st.caption(navrh)
                with st.expander("Detail problému", expanded=False):
                    if kolizie:
                        for kolizia in kolizie:
                            if isinstance(kolizia, dict):
                                st.caption(
                                    f"Kolízia: {kolizia.get('od') or '—'}–{kolizia.get('do') or '—'} · {kolizia.get('nazov') or 'Udalosť'}"
                                )
                    st.caption(_text_bez_hashu(vysvetlenie_dispatch(dispatch_vysledok)))
                    st.caption(f"Travel buffer {dispatch_vysledok.get('buffer_minut') or '—'} min")
                    st.caption(
                        f"ETag {(aktualny_etag or '')[:12]} · payload_hash {(aktualny_hash or '')[:12]}"
                    )
        except Exception as exc:
            st.warning("Dispečing sa nepodarilo vyhodnotiť.")
            st.caption("Čo s tým: skontrolujte údaje a skúste znova.")
            with st.expander("Detail problému", expanded=False):
                st.caption(type(exc).__name__)

        sync_col, fa_col, _sync_rest = st.columns([1.15, 1.4, 2.45])
        with sync_col:
            sync_do_gcal = st.checkbox(
                "Sync do GCal",
                value=False,
                key="chk_sync_gcal",
                disabled=True,
                help="Kalendár sa zapisuje až po odsúhlasení formulára.",
            )
            sync_do_gcal = False
        with fa_col:
            pripravit_koncept_fa = st.checkbox(
                "Pripraviť koncept FA",
                value=False,
                key="chk_koncept_fa",
            )

        if st.button("💾 Zapísať dopyt / výjazd (+ Kniha jázd)", type="primary", use_container_width=True, key="btn_uloz_dopyt_mostik"):
            predstartove_chyby = _spusti_tichy_predstartovy_audit(
                ciel=str(form_miesto or form_miesto_akcie or "").strip(),
                hodiny=spolu_hodiny,
                cas_cesta_h=form_cesta_pre_vypocet,
                kilometre_spolu=km_spolu_efektivne,
                ubytovanie=form_ubyt,
                celkova_suma=celkova_suma_balika,
            )
            if not ma_vyplneny_ciel:
                st.session_state[MISSING_TARGET_ATTEMPT_KEY] = True
                st.rerun()
            elif predstartove_chyby:
                for p_err in predstartove_chyby:
                    st.warning(f"⚠️ {p_err}")
            elif blokovane_bez_potvrdenia:
                st.warning("Tento záznam vyžaduje potvrdenie výnimky.")
            else:
                stav_zapisu = (
                    "SCHVÁLENÉ (VÝNIMKA)"
                    if (vyzaduje_odsuhlasenie and potvrdena_vynimka_val)
                    else "SCHVÁLENÉ"
                )
                odmena_v_mene = round(max(0.0, float(celkova_suma_balika)), 2)
                ubyt_v_mene = round(max(0.0, float(form_ubyt)), 2)
                sluzba_na_zapis = _rozpoznaj_sluzbu_zo_skratky_alebo_textu(
                    str(sluzba_kombi or "").strip(), predvolena="Individuálna supervízia (SI)"
                )
                celkove_okno_h = round(max(0.0, _cislo(spolu_hodiny, 0.0)) + max(0.0, _cislo(form_cesta, 0.0)), 1)
                buffer_min = (
                    45
                    if (celkove_okno_h >= 6.0 or "ki" in str(sluzba_kombi).lower() or "kríz" in str(sluzba_kombi).lower())
                    else 30
                )
                ciel_cisty = str(form_miesto or form_miesto_akcie or "").strip()
                vychodisko_ciste = str(form_vychodisko or "Bratislava").strip()
                datum_akcie_str = cmd_datum.strftime("%Y-%m-%d")
                poznamka_zapis = (
                    f"Služba: {sluzba_cas_str} | Cesta: {cesta_cas_str} ({form_cesta:.1f}h) | "
                    f"Rozpis: {rozpis_sluzieb_txt} | Trasa: {text_km} | "
                    f"Palivo: {_sk_cislo(form_spotreba)} l/100 km × {peniaze(form_cena_paliva, mena_kod)}/l "
                    f"({peniaze(balík['suma_km'], mena_kod)}) | Buffer: {buffer_min} min | "
                    f"Ubytovanie: {peniaze(ubyt_v_mene, mena_kod)}"
                )
                if vyzaduje_odsuhlasenie and potvrdena_vynimka_val:
                    poznamka_zapis += (
                        " | Schválenie Pi–Ne: čas + práca "
                        f"({datetime.now().strftime('%Y-%m-%d %H:%M')})"
                    )

                novy_id = vloz_dopyt(
                    {
                        "datum_vytvorenia": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "sluzby": sluzba_na_zapis,
                        "hodiny": float(spolu_hodiny),
                        "miesto": str(st.session_state.get("form_miesto_akcie") or ciel_cisty).strip() or ciel_cisty,
                        "org": ciel_cisty,
                        "email": str(st.session_state.get("form_kontakt_email") or st.session_state.get("form_preview_email") or "").strip(),
                        "telefon": str(st.session_state.get("form_kontakt_telefon") or st.session_state.get("form_preview_telefon") or "").strip(),
                        "krajina": kraj_kod,
                        "datum_akcie": datum_akcie_str,
                        "cas": sluzba_od_val.strftime("%H:%M"),
                        "stav": stav_zapisu,
                        "mena": mena_kod,
                        "celkova_suma": float(odmena_v_mene),
                        "km": float(km_spolu_efektivne),
                        "poznamka": str(st.session_state.get("form_poznamka") or "").strip() or poznamka_zapis,
                    }
                )
                if novy_id:
                    st.session_state[AKTIVNY_DOPYT_ID_KEY] = int(novy_id)

                kj_id = vloz_zaznam_knihy_jazd(
                    {
                        "dopyt_id": novy_id,
                        "datum_jazdy": datum_akcie_str,
                        "odchod_cas": cesta_od_val.strftime("%H:%M"),
                        "prichod_cas": cesta_do_val.strftime("%H:%M"),
                        "sluzba_cas": sluzba_cas_str,
                        "vychodisko": vychodisko_ciste,
                        "ciel": ciel_cisty,
                        "krajina": kraj_kod,
                        "ucel": sluzba_na_zapis,
                        "km_spolu": km_spolu_efektivne,
                        "rezim_trasy": (
                            (
                                "Cez "
                                + ", ".join(_medzizastavky_ciste())
                                + (" · návrat" if bool(st.session_state.get(NAVRAT_KEY, True)) else " · bez návratu")
                            )
                            if _medzizastavky_ciste()
                            else ("Tam a späť" if km_tam_a_spat else "Zadané km spolu")
                        ),
                        "spotreba_l_100km": form_spotreba,
                        "palivo_typ": palivo_typ_sel,
                        "cena_paliva": form_cena_paliva,
                        "naklad_palivo": balík["suma_km"],
                        "mena": mena_kod,
                        "stav": "AUTOMATICKY",
                        "poznamka": f"Nadväznosť na dopyt #{novy_id} ({stav_zapisu})",
                    }
                )

                gcal_msg = ""
                if sync_do_gcal:
                    try:
                        from moduly.calendar_guard_modul import over_pred_zapisom, vypocitaj_etag
                        from moduly.dispatch_policy_modul import nacitaj_lokalne_terminy, travel_buffer_minut
                        from moduly.outbox_modul import zarad_a_skus_gcal
                        from moduly.preview_hub_modul import PREVIEW_HASH_KEY, build_inquiry_payload, payload_hash

                        nahlad_payload = build_inquiry_payload(
                            {
                                "dopyt_id": novy_id,
                                "klient": ciel_cisty,
                                "partner": ciel_cisty,
                                "datum": datum_akcie_str,
                                "cas_od": sluzba_od_val.strftime("%H:%M"),
                                "cas_do": sluzba_do_val.strftime("%H:%M"),
                                "trasa": f"{vychodisko_ciste} → {ciel_cisty} · {text_km}",
                                "rozsah_prace": f"{sluzba_kombi} ({_sk_cislo(spolu_hodiny, 1)} h)",
                                "suma": peniaze(celkova_suma_balika, mena_kod),
                                "email": str(st.session_state.get("form_preview_email") or ""),
                                "telefon": str(st.session_state.get("form_preview_telefon") or ""),
                                "mena": mena_kod,
                                "pouzit_sablonu": bool(st.session_state.get("preview_whatsapp_sablona")),
                                "template_id": "preview_template" if st.session_state.get("preview_whatsapp_sablona") else "",
                            }
                        )
                        aktualny_hash = payload_hash(nahlad_payload)
                        ocakavany_hash = str(
                            st.session_state.get("calendar_payload_hash")
                            or st.session_state.get(PREVIEW_HASH_KEY)
                            or ""
                        )
                        guard_zaznam = {
                            "datum": datum_akcie_str,
                            "cas": sluzba_od_val.strftime("%H:%M"),
                            "cas_od": sluzba_od_val.strftime("%H:%M"),
                            "koniec": sluzba_do_val.strftime("%H:%M"),
                            "cas_do": sluzba_do_val.strftime("%H:%M"),
                            "miesto": ciel_cisty,
                            "partner": ciel_cisty,
                            "klient": ciel_cisty,
                            "km": float(km_spolu_efektivne),
                            "payload_hash": aktualny_hash,
                            "verzia": aktualny_hash or "1",
                        }
                        aktualny_etag = vypocitaj_etag(guard_zaznam)
                        ocakavany_etag = str(st.session_state.get("calendar_etag") or "")
                        live_zapis = (
                            st.session_state.get("gcal_write_enabled") is True
                            and st.session_state.get("gcal_dry_run") is False
                            and st.session_state.get("gcal_schvalene_clovekom") is True
                        )
                        guard = over_pred_zapisom(
                            guard_zaznam,
                            nacitaj_lokalne_terminy(datum_akcie_str, vynechaj_id=novy_id),
                            ocakavany_etag=ocakavany_etag,
                            aktualny_zaznam=guard_zaznam,
                            ocakavany_hash=ocakavany_hash,
                            aktualny_hash=aktualny_hash,
                            buffer_minut=travel_buffer_minut(km_spolu_efektivne),
                            gcal_write_enabled=st.session_state.get("gcal_write_enabled") is True,
                            dry_run=st.session_state.get("gcal_dry_run") is not False,
                            schvalene_clovekom=st.session_state.get("gcal_schvalene_clovekom") is True,
                            kolizia_potvrdena=bool(potvrdena_vynimka_val),
                        )
                        if live_zapis and guard.get("zapis_povoleny") is not True:
                            _zapis_gcal_log(novy_id, "GUARD", str(guard.get("dovod") or "Calendar guard zastavil zápis."))
                            gcal_msg = " + GCal zastavený guardom (DB ostáva uložená)"
                        else:
                            gcal_job = zarad_a_skus_gcal(
                                entity_id=int(novy_id),
                                payload={
                                    "partner": ciel_cisty,
                                    "miesto": ciel_cisty,
                                    "sluzba": sluzba_na_zapis,
                                    "datum": datum_akcie_str,
                                    "cas": sluzba_od_val.strftime("%H:%M"),
                                    "koniec": sluzba_do_val.strftime("%H:%M"),
                                    "odchod": cesta_od_val.strftime("%H:%M"),
                                    "hodiny": float(spolu_hodiny),
                                    "km": float(km_spolu_efektivne),
                                    "krajina": kraj_kod,
                                    "poznamka": poznamka_zapis,
                                    "vyzaduje_vynimku": bool(vyzaduje_odsuhlasenie),
                                    "vynimka_potvrdena": bool(potvrdena_vynimka_val),
                                    "payload_hash": aktualny_hash,
                                    "potvrdeny_hash": ocakavany_hash or aktualny_hash,
                                    "etag": ocakavany_etag or aktualny_etag,
                                    "verzia": aktualny_hash or "1",
                                    "klient": ciel_cisty,
                                    "cas_od": sluzba_od_val.strftime("%H:%M"),
                                    "cas_do": sluzba_do_val.strftime("%H:%M"),
                                },
                                gcal_write_enabled=st.session_state.get("gcal_write_enabled") is True,
                                dry_run=st.session_state.get("gcal_dry_run") is not False,
                                schvalene_clovekom=st.session_state.get("gcal_schvalene_clovekom") is True,
                            )
                            if gcal_job.get("status") == "SENT":
                                gcal_msg = " + GCal"
                            else:
                                dovod_gcal = str(gcal_job.get("last_error") or "GCal ostáva vo fronte.")
                                _zapis_gcal_log(novy_id, str(gcal_job.get("status") or "CHYBA"), dovod_gcal)
                                gcal_msg = " + GCal čaká vo fronte (DB ostáva uložená)"
                    except Exception as exc:
                        _zapis_gcal_log(novy_id, "CHYBA", f"{type(exc).__name__}: {exc}")
                        gcal_msg = " + GCal sa nepodaril (DB ostáva uložená)"
                else:
                    gcal_msg = ""

                fa_msg = ""
                if pripravit_koncept_fa:
                    try:
                        fa_id = _uloz_koncept_faktury(
                            dopyt_id=int(novy_id),
                            odberatel=ciel_cisty,
                            popis=f"DRAFT • {sluzba_na_zapis} ({datum_akcie_str}): {spolu_hodiny:g} h",
                            suma=float(odmena_v_mene),
                            mena=mena_kod,
                            krajina=kraj_kod,
                        )
                        fa_msg = f" + koncept FA #{fa_id}" if fa_id else " + koncept FA"
                    except Exception as exc:
                        _zapis_gcal_log(novy_id, "FA_DRAFT_CHYBA", f"{type(exc).__name__}: {exc}")
                        fa_msg = " + koncept FA sa nepodaril (DB ostáva uložená)"

                st.session_state["gcal_write_enabled"] = False
                st.session_state["gcal_dry_run"] = True
                st.session_state["gcal_schvalene_clovekom"] = False

                st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
                st.session_state.pop(LAST_AUTO_PARTNER_INFO_KEY, None)
                osviez_dirigent_cache()
                kj_msg = f" + Kniha jázd #{kj_id}" if kj_id else ""
                st.toast(f"Záznam #{novy_id}{kj_msg}{gcal_msg}{fa_msg} bol uložený ({stav_zapisu}).")
                st.rerun()

        st.checkbox(
            "Odsúhlasujem vyplnený formulár",
            value=False,
            key="chk_odsuhlas_formular",
        )
        if st.button(
            "Odsúhlasiť a zapísať do Google Kalendára",
            key="btn_odsuhlas_gcal",
            disabled=not bool(st.session_state.get("chk_odsuhlas_formular")),
            use_container_width=True,
        ):
            if not ma_vyplneny_ciel:
                st.session_state[MISSING_TARGET_ATTEMPT_KEY] = True
                st.rerun()
            elif blokovane_bez_potvrdenia:
                st.warning("Tento záznam vyžaduje potvrdenie výnimky.")
            else:
                from databaze import aktualizuj_dopyt
                from moduly.gcal_sync_modul import zapis_formular_po_odsuhlaseni

                ciel_cisty = str(form_miesto or form_miesto_akcie or "").strip()
                datum_akcie_str = cmd_datum.strftime("%Y-%m-%d")
                sluzba_na_zapis = _rozpoznaj_sluzbu_zo_skratky_alebo_textu(
                    str(sluzba_kombi or "").strip(), predvolena="Individuálna supervízia (SI)"
                )
                aktivny_id = st.session_state.get(AKTIVNY_DOPYT_ID_KEY)
                try:
                    aktivny_id = int(aktivny_id) if aktivny_id not in (None, "", 0, "0") else 0
                except (TypeError, ValueError):
                    aktivny_id = 0
                if not aktivny_id:
                    aktivny_id = vloz_dopyt(
                        {
                            "datum_vytvorenia": datetime.now().strftime("%Y-%m-%d %H:%M"),
                            "sluzby": sluzba_na_zapis,
                            "hodiny": float(spolu_hodiny),
                            "miesto": str(st.session_state.get("form_miesto_akcie") or ciel_cisty).strip() or ciel_cisty,
                            "org": ciel_cisty,
                            "email": str(st.session_state.get("form_kontakt_email") or "").strip(),
                            "telefon": str(st.session_state.get("form_kontakt_telefon") or "").strip(),
                            "krajina": kraj_kod,
                            "datum_akcie": datum_akcie_str,
                            "cas": sluzba_od_val.strftime("%H:%M"),
                            "stav": "SCHVÁLENÉ",
                            "poznamka": str(st.session_state.get("form_poznamka") or "").strip(),
                        }
                    )
                    if aktivny_id:
                        st.session_state[AKTIVNY_DOPYT_ID_KEY] = aktivny_id
                elif aktivny_id:
                    aktualizuj_dopyt(
                        int(aktivny_id),
                        {
                            "sluzby": sluzba_na_zapis,
                            "hodiny": float(spolu_hodiny),
                            "miesto": str(st.session_state.get("form_miesto_akcie") or ciel_cisty).strip() or ciel_cisty,
                            "org": ciel_cisty,
                            "email": str(st.session_state.get("form_kontakt_email") or "").strip(),
                            "telefon": str(st.session_state.get("form_kontakt_telefon") or "").strip(),
                            "datum_akcie": datum_akcie_str,
                            "cas": sluzba_od_val.strftime("%H:%M"),
                            "poznamka": str(st.session_state.get("form_poznamka") or "").strip(),
                            "stav": "SCHVÁLENÉ",
                        },
                    )
                vysledok_gcal = zapis_formular_po_odsuhlaseni(
                    {
                        "dopyt_id": aktivny_id,
                        "datum": datum_akcie_str,
                        "cas": sluzba_od_val.strftime("%H:%M"),
                        "cas_od": sluzba_od_val.strftime("%H:%M"),
                        "koniec": sluzba_do_val.strftime("%H:%M"),
                        "cas_do": sluzba_do_val.strftime("%H:%M"),
                        "hodiny": float(spolu_hodiny),
                        "sluzba": sluzba_na_zapis,
                        "organizacia": ciel_cisty,
                        "partner": ciel_cisty,
                        "klient": ciel_cisty,
                        "miesto": str(st.session_state.get("form_miesto_akcie") or ciel_cisty).strip() or ciel_cisty,
                        "email": str(st.session_state.get("form_kontakt_email") or "").strip(),
                        "telefon": str(st.session_state.get("form_kontakt_telefon") or "").strip(),
                        "poznamka": str(st.session_state.get("form_poznamka") or "").strip(),
                        "krajina": kraj_kod,
                        "odchod": cesta_od_val.strftime("%H:%M"),
                        "navrat": cesta_do_val.strftime("%H:%M"),
                        "cesta_do": cesta_do_val.strftime("%H:%M"),
                        "vyzaduje_vynimku": bool(vyzaduje_odsuhlasenie),
                        "vynimka_potvrdena": bool(potvrdena_vynimka_val),
                        "kolizia_potvrdena": bool(potvrdena_vynimka_val),
                    },
                    potvrdene_clovekom=True,
                )
                st.session_state["gcal_odsuhlasenie_vysledok"] = vysledok_gcal
                if vysledok_gcal.get("zapisane_do_kalendara") or (
                    vysledok_gcal.get("ok") and str(vysledok_gcal.get("gcal_event_id") or "").strip()
                ):
                    sprava_gcal = str(vysledok_gcal.get("message") or "Udalosť je v Google Kalendári.")
                    st.success(sprava_gcal)
                    st.toast(sprava_gcal)
                    odkaz = str(vysledok_gcal.get("htmlLink") or vysledok_gcal.get("url") or "").strip()
                    if odkaz:
                        st.markdown(f"[Otvoriť udalosť v kalendári]({odkaz})")
                else:
                    st.warning(str(vysledok_gcal.get("message") or "Zápis do kalendára sa nevykonal."))
        gcal_odsuhlasenie = st.session_state.get("gcal_odsuhlasenie_vysledok")
        if isinstance(gcal_odsuhlasenie, dict) and gcal_odsuhlasenie.get("message") and not st.session_state.get("btn_odsuhlas_gcal"):
            if gcal_odsuhlasenie.get("zapisane_do_kalendara"):
                st.success(str(gcal_odsuhlasenie.get("message")))
                odkaz = str(gcal_odsuhlasenie.get("htmlLink") or gcal_odsuhlasenie.get("url") or "").strip()
                if odkaz:
                    st.markdown(f"[Otvoriť udalosť v kalendári]({odkaz})")

    _gmail_dokonci_uvodnu_kontrolu()

elif "Kniha jázd" in menu:
    st.header("🚗 Automatická Kniha jázd (SR & ČR)")
    st.caption("Automaticky generovaná evidencia jázd nadväzná na uložené dopyty a výjazdy z Veliteľského mostíka.")

    f_col1, f_col2 = st.columns([1.4, 2.6])
    kj_kraj_filter = f_col1.selectbox("Filter krajiny", ["VŠETKY", "SR", "ČR"], key="kj_kraj_filter")
    df_kj = nacitaj_knihu_jazd_df(krajina_filter=kj_kraj_filter, limit=500)

    if df_kj.empty:
        st.info("Zatiaľ nie sú v knihe jázd žiadne záznamy. Vytvoria sa automaticky pri uložení terénneho výjazdu na Veliteľskom mostíku.")
    else:
        km_tot = float(df_kj["km_spolu"].sum()) if "km_spolu" in df_kj.columns else 0.0
        eur_palivo = float(df_kj[df_kj["mena"] == "EUR"]["naklad_palivo"].sum()) if {"mena", "naklad_palivo"}.issubset(df_kj.columns) else 0.0
        czk_palivo = float(df_kj[df_kj["mena"] == "CZK"]["naklad_palivo"].sum()) if {"mena", "naklad_palivo"}.issubset(df_kj.columns) else 0.0

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Počet jázd", len(df_kj))
        m2.metric("Najazdené spolu", f"{km_tot:g} km")
        m3.metric("Palivo SR", peniaze(eur_palivo, "EUR"))
        m4.metric("Palivo ČR", peniaze(czk_palivo, "CZK"))

        st.dataframe(df_kj, use_container_width=True, hide_index=True)

        csv_bytes = df_kj.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            "📥 Exportovať knihu jázd (CSV)",
            data=csv_bytes,
            file_name=f"kniha_jazd_{datetime.now().strftime('%Y_%m_%d')}.csv",
            mime="text/csv",
        )

elif "Dispečer" in menu:
    if vyjazd_modul is not None and hasattr(vyjazd_modul, "render"):
        vyjazd_modul.render()

elif "Financmajster" in menu:
    if fakturacia_modul is not None and hasattr(fakturacia_modul, "render"):
        fakturacia_modul.render()
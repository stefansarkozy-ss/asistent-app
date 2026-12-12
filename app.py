# ==========================================
# app.py - ETIEN AI DIRIGENT (2026)
# Čistý koordinátor a používateľské rozhranie (Human-in-the-Loop)
# ==========================================

from __future__ import annotations

import importlib
import json
import os
import re
from datetime import datetime
from typing import Any

import pandas as pd
import streamlit as st

from databaze import init_all_tables, vloz_dopyt
from dirigent import (
    STAVY_DOPYTU,
    EtienNeurosytemConductor,
    na_eur,
    z_eur,
)
from pravidla import (
    LEGISLATIVA,
    ZONA_ZLTA,
    _cislo,
    ako_datum,
    kod_krajiny,
    peniaze,
    rozpoznej_kontext_lokality,
    vypocitaj_naklady,
)

ETIEN_COMMAND_PREFILL_KEY = "etien_command_prefill"
ETIEN_COMMAND_PREFILL_APPLIED_KEY = "etien_command_prefill_applied_sig"
NAV_MENU_KEY = "etien_nav_menu"
LAST_AUTO_PARTNER_SIG_KEY = "etien_last_auto_partner_sig"
LAST_AUTO_PARTNER_INFO_KEY = "etien_last_auto_partner_info"

SLUZBY_MOZNOSTI = [
    "Supervízia",
    "Krízová intervencia",
    "Konzultácia v teréne",
    "Vzdelávanie / Kurz",
    "Iné",
]

st.set_page_config(
    page_title="Etien AI Dirigent | Autonómny Sprievodca Praxe",
    page_icon="🧠",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
        background-color: #f8fafc !important;
        color: #0f172a !important;
    }
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #050811 0%, #0f172a 100%) !important;
        border-right: 1px solid rgba(56, 189, 248, 0.25) !important;
    }
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] span,
    [data-testid="stSidebar"] div[data-testid="stMarkdownContainer"] {
        color: #f8fafc !important;
    }
    /* Všetky tlačidlá v hlavnej časti (okrem primárnych) */
    [data-testid="stAppViewContainer"] .stButton > button,
    [data-testid="stAppViewContainer"] button[kind="secondary"] {
        background-color: #1e293b !important;
        color: #ffffff !important;
        border: 1px solid #475569 !important;
        font-weight: 600 !important;
        border-radius: 8px !important;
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
    /* Primárne tlačidlá */
    [data-testid="stAppViewContainer"] .stButton > button[kind="primary"],
    [data-testid="stAppViewContainer"] button[kind="primary"] {
        background: linear-gradient(135deg, #0284c7 0%, #1d4ed8 100%) !important;
        color: #ffffff !important;
        border: none !important;
        font-weight: 600 !important;
        border-radius: 8px !important;
    }
    [data-testid="stAppViewContainer"] .stButton > button[kind="primary"] * {
        color: #ffffff !important;
    }
    /* Tlačidlá v bočnom paneli */
    [data-testid="stSidebar"] .stButton > button {
        background-color: #1e293b !important;
        color: #f8fafc !important;
        border: 1px solid rgba(148, 163, 184, 0.4) !important;
    }
    [data-testid="stSidebar"] .stButton > button * {
        color: #f8fafc !important;
    }
    [data-testid="stSidebar"] .stButton > button[kind="primary"] {
        background: linear-gradient(135deg, #0284c7 0%, #1d4ed8 100%) !important;
        color: #ffffff !important;
        border: none !important;
    }
    /* Karty a metriky */
    [data-testid="stVerticalBlockBorderWrapper"] {
        background-color: #ffffff !important;
        border-radius: 12px !important;
        border: 1px solid #e2e8f0 !important;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04) !important;
    }
    [data-testid="stMetric"] {
        background-color: #ffffff !important;
        padding: 0.9rem 1.1rem !important;
        border-radius: 12px !important;
        border: 1px solid #e2e8f0 !important;
        box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04) !important;
    }
    /* Čitateľnejší text pri checkboxe (Human-in-the-Loop potvrdenie výnimky) */
    [data-testid="stAppViewContainer"] [data-testid="stCheckbox"] label p {
        color: #0f172a !important;
        font-weight: 600 !important;
    }
    /* Kompaktnejší stavový blok v bočnom paneli */
    .etien-sidebar-status {
        background: rgba(15, 23, 42, 0.65);
        border: 1px solid rgba(56, 189, 248, 0.28);
        border-radius: 10px;
        padding: 0.6rem 0.75rem;
        font-size: 0.80rem;
        line-height: 1.5;
        color: #e2e8f0;
        margin-bottom: 0.5rem;
    }
    .etien-memory-pill {
        background-color: #eff6ff;
        border: 1px solid #bfdbfe;
        color: #1e3a8a;
        border-radius: 8px;
        padding: 0.45rem 0.75rem;
        font-size: 0.86rem;
        margin-bottom: 0.65rem;
    }
    .neuro-banner {
        background: linear-gradient(135deg, #090d16 0%, #1e1b4b 55%, #0369a1 100%);
        padding: 1.65rem 1.9rem;
        border-radius: 16px;
        color: #ffffff;
        margin-bottom: 1.15rem;
        border: 1px solid rgba(56, 189, 248, 0.4);
        box-shadow: 0 14px 28px -8px rgba(15, 23, 42, 0.35);
    }
    </style>
    """,
    unsafe_allow_html=True,
)

init_all_tables()


def _bezpecne_nacitaj_modul(cesta: str):
    try:
        return importlib.import_module(cesta), None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


dopyty_modul, _err_dopyty = _bezpecne_nacitaj_modul("moduly.dopyty_modul")
vyjazd_modul, _err_vyjazd = _bezpecne_nacitaj_modul("moduly.vyjazd_modul")
fakturacia_modul, _err_fakt = _bezpecne_nacitaj_modul("moduly.fakturacia_modul")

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


def _zostav_prediktivny_navrh(
    conductor: EtienNeurosytemConductor,
    dotaz_text: str,
    vybrana_sluzba: str,
    sluzby_moznosti: list[str],
) -> dict[str, Any] | None:
    """Vyhľadá návrh z prediktívnej pamäte partnerov alebo kontextu lokality."""
    cisty = str(dotaz_text or "").strip()
    if not cisty:
        return None

    odporucanie = conductor.recommend_for_partner(cisty)
    if isinstance(odporucanie, dict) and odporucanie:
        sluzba_out = str(odporucanie.get("sluzba") or vybrana_sluzba or "Supervízia").strip()
        if sluzba_out not in sluzby_moznosti:
            sluzba_out = vybrana_sluzba if vybrana_sluzba in sluzby_moznosti else "Supervízia"
        kraj_out = kod_krajiny(odporucanie.get("krajina") or cisty)
        hod_out = max(0.5, min(24.0, _cislo(odporucanie.get("hodiny"), 6.0)))
        km_out = max(0.0, _cislo(odporucanie.get("km"), 0.0))
        nakl_out = vypocitaj_naklady(kraj_out, sluzba_out, hod_out, km_out, spatocna=False)
        cesta_out = round(
            max(0.0, min(24.0, _cislo(odporucanie.get("cas_cesta_h"), nakl_out.get("hodiny_cesty", 1.5)))),
            1,
        )
        ubyt_out = max(0.0, _cislo(odporucanie.get("ubytovanie_eur"), 0.0))
        odmena_out = _cislo(odporucanie.get("odmena"), 0.0)
        if odmena_out <= 0.0:
            odmena_out = _cislo(nakl_out.get("celkom"), 300.0)
        return {
            "partner": str(odporucanie.get("partner") or cisty).strip(),
            "sluzba": sluzba_out,
            "hodiny": hod_out,
            "km": km_out,
            "cas_cesta_h": cesta_out,
            "ubytovanie_eur": ubyt_out,
            "odmena": round(odmena_out, 2),
            "krajina": kraj_out,
            "mena": str(odporucanie.get("mena") or LEGISLATIVA[kraj_out]["mena"]),
            "zdroj": str(odporucanie.get("zdroj") or "prediktívna pamäť"),
        }

    kontext_cmd = rozpoznej_kontext_lokality(cisty)
    kraj_cmd = kod_krajiny(kontext_cmd.get("krajina") or cisty)
    km_cmd = float(kontext_cmd.get("km_tam") or 0.0)
    sluzba_cmd = vybrana_sluzba if vybrana_sluzba in sluzby_moznosti else "Supervízia"
    nakl_cmd = vypocitaj_naklady(kraj_cmd, sluzba_cmd, 6.0, km_cmd, spatocna=False)
    return {
        "partner": cisty,
        "sluzba": sluzba_cmd,
        "hodiny": 6.0,
        "km": km_cmd,
        "cas_cesta_h": round(_cislo(nakl_cmd.get("hodiny_cesty"), 1.5), 1),
        "ubytovanie_eur": 0.0,
        "odmena": round(_cislo(nakl_cmd.get("celkom"), 300.0), 2),
        "krajina": kraj_cmd,
        "mena": LEGISLATIVA[kraj_cmd]["mena"],
        "zdroj": "kontext lokality",
    }


def _aplikuj_navrh_do_policok_karty(
    navrh: dict[str, Any],
    sluzby_moznosti: list[str],
    aktualizuj_miesto: bool = True,
    aktualizuj_cmd_sluzbu: bool = False,
) -> None:
    """Zapíše prediktívny návrh do session_state bezpečne (pred vykreslením widgetov)."""
    sluzba_v = str(navrh.get("sluzba") or "Supervízia").strip()
    if sluzba_v not in sluzby_moznosti:
        sluzba_v = "Supervízia"

    st.session_state["cmd_odporucanie"] = navrh
    if aktualizuj_cmd_sluzbu:
        st.session_state["cmd_sluzba_in"] = sluzba_v
    st.session_state["form_sluzba"] = sluzba_v
    if aktualizuj_miesto and navrh.get("partner"):
        st.session_state["form_miesto"] = str(navrh["partner"]).strip()
    st.session_state["form_odmena"] = max(0.0, _cislo(navrh.get("odmena"), 300.0))
    st.session_state["form_hodiny"] = max(0.0, min(24.0, _cislo(navrh.get("hodiny"), 6.0)))
    st.session_state["form_cesta"] = max(0.0, min(24.0, _cislo(navrh.get("cas_cesta_h"), 1.5)))
    st.session_state["form_km"] = max(0.0, _cislo(navrh.get("km"), 0.0))
    st.session_state["form_ubyt"] = max(0.0, _cislo(navrh.get("ubytovanie_eur"), 0.0))
    st.session_state[LAST_AUTO_PARTNER_INFO_KEY] = (
        f"🧠 Prediktívna pamäť ({navrh.get('zdroj', 'história')}): "
        f"<strong>{navrh.get('partner')}</strong> • {navrh.get('sluzba')} • "
        f"{_cislo(navrh.get('hodiny'), 6.0):g} h • {_cislo(navrh.get('km'), 0.0):g} km • "
        f"{peniaze(_cislo(navrh.get('odmena'), 0.0), str(navrh.get('mena') or 'EUR'))}"
    )


def prenes_dopyt_do_etien_command(polozka: dict[str, Any], prepni_na_mostik: bool = True) -> None:
    """Zapíše normalizovaný payload dopytu do session_state pre predvyplnenie Etien-Command."""
    d = polozka if isinstance(polozka, dict) else {}
    kraj = kod_krajiny(d.get("krajina") or d.get("mena") or d.get("miesto") or d.get("partner") or "SR")
    info = LEGISLATIVA.get(kraj, LEGISLATIVA["SR"])
    hod = max(0.0, _cislo(d.get("hodiny"), 6.0))
    km_v = max(0.0, _cislo(d.get("km"), 0.0))
    nakl = vypocitaj_naklady(
        krajina=kraj,
        sluzba=str(d.get("sluzby") or d.get("sluzba") or "Supervízia"),
        hodiny_sluzby=hod,
        km_tam=km_v,
        spatocna=False,
    )
    suma_v = _cislo(
        d.get("celkova_suma") if d.get("celkova_suma") is not None else d.get("suma_celkom"),
        0.0,
    )
    if suma_v <= 0.0:
        suma_v = _cislo(nakl.get("celkom"), 300.0)

    stav_txt = str(d.get("stav") or "").upper()
    vyn_potvrdena = bool(d.get("vynimka_potvrdena", False) or ("VÝNIMKA" in stav_txt) or ("VYNIMKA" in stav_txt))

    payload = {
        "partner": str(d.get("partner") or d.get("miesto") or d.get("organizacia") or "").strip(),
        "miesto": str(d.get("miesto") or d.get("partner") or "").strip(),
        "sluzba": str(d.get("sluzby") or d.get("sluzba") or "Supervízia").strip(),
        "datum_akcie": str(d.get("datum_akcie") or d.get("datum") or datetime.now().date().isoformat())[:10],
        "hodiny": hod,
        "km": km_v,
        "cas_cesta_h": round(_cislo(d.get("cas_cesta_h") or d.get("hodiny_cesta"), nakl.get("hodiny_cesty", 1.5)), 1),
        "ubytovanie_eur": max(0.0, _cislo(d.get("ubytovanie_eur") or d.get("ubytovanie"), 0.0)),
        "odmena": max(0.0, suma_v),
        "krajina": kraj,
        "mena": info["mena"],
        "vynimka_potvrdena": vyn_potvrdena,
    }
    sig = json.dumps(payload, ensure_ascii=False, sort_keys=True) + f"|{datetime.now().timestamp()}"
    st.session_state[ETIEN_COMMAND_PREFILL_KEY] = {"sig": sig, "data": payload}
    if prepni_na_mostik:
        st.session_state[NAV_MENU_KEY] = "⚡ Veliteľský mostík (Dashboard)"


def _aplikuj_predvyplnenie_etien_command(sluzby_moznosti: list[str]) -> None:
    """Aplikuje čakajúci prefill payload na widgety Etien-Command len raz pre daný podpis."""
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

    partner_val = str(prefill.get("miesto") or prefill.get("partner") or "").strip()
    sluzba_val = str(prefill.get("sluzba") or "Supervízia").strip()
    if sluzba_val not in sluzby_moznosti:
        sluzba_val = "Supervízia"

    parsed_dt = ako_datum(prefill.get("datum_akcie")) or datetime.now().date()
    hod_val = max(0.0, min(24.0, _cislo(prefill.get("hodiny"), 6.0)))
    cesta_val = max(0.0, min(24.0, _cislo(prefill.get("cas_cesta_h"), 1.5)))
    km_val = max(0.0, _cislo(prefill.get("km"), 0.0))
    ubyt_val = max(0.0, _cislo(prefill.get("ubytovanie_eur"), 0.0))
    odmena_val = max(0.0, _cislo(prefill.get("odmena"), 300.0))
    vynimka_val = bool(prefill.get("vynimka_potvrdena", False))

    st.session_state["cmd_dotaz_in"] = partner_val
    st.session_state["cmd_sluzba_in"] = sluzba_val
    st.session_state["cmd_datum_in"] = parsed_dt
    st.session_state["form_datum_akcie"] = parsed_dt
    st.session_state["form_sluzba"] = sluzba_val
    st.session_state["form_miesto"] = partner_val
    st.session_state["form_odmena"] = odmena_val
    st.session_state["form_hodiny"] = hod_val
    st.session_state["form_cesta"] = cesta_val
    st.session_state["form_km"] = km_val
    st.session_state["form_ubyt"] = ubyt_val
    st.session_state["chk_potvrd_vynimku"] = vynimka_val
    st.session_state[LAST_AUTO_PARTNER_SIG_KEY] = partner_val.lower()
    st.session_state["cmd_odporucanie"] = {
        "partner": partner_val,
        "sluzba": sluzba_val,
        "hodiny": hod_val,
        "km": km_val,
        "cas_cesta_h": cesta_val,
        "ubytovanie_eur": ubyt_val,
        "odmena": odmena_val,
        "krajina": str(prefill.get("krajina") or "SR"),
        "zdroj": "Prenos z dopytu",
    }
    st.session_state[ETIEN_COMMAND_PREFILL_APPLIED_KEY] = sig
    st.session_state.pop(ETIEN_COMMAND_PREFILL_KEY, None)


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
        "metrics": _conductor.nacitaj_prehladove_metriky(),
        "rozhodnutia": _conductor.nacitaj_rozhodnutia_dirigenta(limit=30),
    }


def osviez_dirigent_cache() -> None:
    nacitaj_dirigent_snimku.clear()
    st.session_state["dirigent_cache_token"] = int(st.session_state.get("dirigent_cache_token", 0)) + 1


neuro = get_etien_conductor()
_snimka = nacitaj_dirigent_snimku(neuro, int(st.session_state.get("dirigent_cache_token", 0)))
psych_report = _snimka["psych_report"]
anomalies = _snimka["anomalies"]
predictions = _snimka["predictions"]
watchdog = _snimka["watchdog"]
metriky = _snimka["metrics"]
rozhodnutia_log = _snimka.get("rozhodnutia") or []


def _on_cmd_partner_change() -> None:
    """Callback pred vykreslením widgetov: predvyplní kartu po zadaní partnera v Etien-Command."""
    cisty = str(st.session_state.get("cmd_dotaz_in") or "").strip()
    sluzba_akt = str(st.session_state.get("cmd_sluzba_in") or "Supervízia")
    if not cisty:
        st.session_state.pop(LAST_AUTO_PARTNER_INFO_KEY, None)
        return
    sig = f"cmd:{cisty.lower()}|{sluzba_akt}"
    if st.session_state.get(LAST_AUTO_PARTNER_SIG_KEY) == sig:
        return
    st.session_state[LAST_AUTO_PARTNER_SIG_KEY] = sig
    navrh = _zostav_prediktivny_navrh(neuro, cisty, sluzba_akt, SLUZBY_MOZNOSTI)
    if navrh:
        _aplikuj_navrh_do_policok_karty(
            navrh,
            SLUZBY_MOZNOSTI,
            aktualizuj_miesto=True,
            aktualizuj_cmd_sluzbu=True,
        )


def _on_form_miesto_change() -> None:
    """Callback pred vykreslením widgetov: predvyplní zvyšné polia karty pri priamej zmene miesta/partnera."""
    cisty = str(st.session_state.get("form_miesto") or "").strip()
    sluzba_akt = str(st.session_state.get("form_sluzba") or "Supervízia")
    if not cisty:
        return
    sig = f"miesto:{cisty.lower()}|{sluzba_akt}"
    if st.session_state.get(LAST_AUTO_PARTNER_SIG_KEY) == sig:
        return
    st.session_state[LAST_AUTO_PARTNER_SIG_KEY] = sig
    navrh = _zostav_prediktivny_navrh(neuro, cisty, sluzba_akt, SLUZBY_MOZNOSTI)
    if navrh:
        _aplikuj_navrh_do_policok_karty(
            navrh,
            SLUZBY_MOZNOSTI,
            aktualizuj_miesto=False,
            aktualizuj_cmd_sluzbu=False,
        )


if neuro.last_io_error:
    st.warning(f"⚠️ Diagnostika úložiska: {neuro.last_io_error}")

# ==========================================
# BOČNÝ PANEL (čistý režim bez horných veľkých boxov)
# ==========================================
st.sidebar.markdown("## 🧠 ETIEN AI DIRIGENT")
st.sidebar.caption("PO & PIA Home Office • UT–ŠT Hlavný čas • Víkend: Vzdelávanie/Supervízia")
st.sidebar.markdown("---")

if st.sidebar.button("🏠 Domov (Veliteľský mostík)", use_container_width=True, type="primary"):
    st.session_state[NAV_MENU_KEY] = "⚡ Veliteľský mostík (Dashboard)"
    st.rerun()

w_status = psych_report.get("weekly", {})
tyzden_h = _cislo(w_status.get("hodiny"), 0.0)
stav_txt_side = (
    "🟢 100 % Homeostáza"
    if (watchdog.get("system_healthy") and not anomalies)
    else f"🟠 {len(anomalies)} anomálií"
)
psych_txt_side = (
    f"🚨 {tyzden_h:g}h / 32h"
    if w_status.get("status") == "PRETÍŽENIE"
    else f"🧘 {tyzden_h:g}h / 32h"
)
brana_txt = "🟢 vstup_brana" if neuro.vstup_brana else "🟡 vstup_brana"
gcal_txt = "🟢 gcal_sync" if neuro.gcal_modul else "🟡 gcal_sync"

st.sidebar.markdown(
    f"""
    <div class="etien-sidebar-status">
        <div><strong>Systémy na pozadí:</strong> {stav_txt_side} • {psych_txt_side}</div>
        <div>🔮 Prediktívna pamäť: <strong>100 % aktívna</strong> ({len(predictions)} cyklov)</div>
        <div>{brana_txt} • {gcal_txt}</div>
    </div>
    """,
    unsafe_allow_html=True,
)

zvuk_vynimky = st.sidebar.checkbox("🔊 Zvuk iba pri výnimkách / kríze", value=True)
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

if NAV_MENU_KEY not in st.session_state or st.session_state[NAV_MENU_KEY] not in menu_moznosti:
    st.session_state[NAV_MENU_KEY] = menu_moznosti[0]

menu = st.sidebar.radio("Neuronálna navigácia:", menu_moznosti, key=NAV_MENU_KEY)

st.sidebar.markdown("---")
if st.sidebar.button("⚡ Vynútiť samo-opravu systému", use_container_width=True):
    res = neuro.self_heal_and_optimize()
    osviez_dirigent_cache()
    if str(res.get("status", "")).startswith("CHYBA"):
        st.sidebar.error(res["status"])
    else:
        st.sidebar.success(f"Synchronizácia hotová. Opravené podklady: {res['invoices_fixed']}")
    st.rerun()

if not MODULY_OK:
    st.error(f"Kritická chyba modulov: {IMPORT_ERROR_MSG}")
    st.stop()

_aplikuj_predvyplnenie_etien_command(SLUZBY_MOZNOSTI)

# ==========================================
# HLAVNÝ OBSAH PODĽA VÝBERU
# ==========================================
if "Veliteľský mostík" in menu:
    st.markdown(
        """
        <div class="neuro-banner">
            <h1 style="color: #ffffff !important; margin: 0; font-size: 2.2rem;">🧠 Etien AI – Veliteľský Mostík</h1>
            <p style="color: #93c5fd !important; margin-top: 0.45rem; font-size: 1.05rem;">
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

        auto_2h = st.checkbox("⏱️ Sledovať stav 2h intervalu počas relácie", value=False)
        if auto_2h and neuro.vstup_brana and hasattr(neuro.vstup_brana, "zostava_do_dalsiej_kontroly"):
            st.caption(f"Stav intervalu: {neuro.vstup_brana.zostava_do_dalsiej_kontroly(neuro.INTERVAL_KONTROLY_HODIN)}")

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

    with st.expander("🗄️ Rýchly databázový dopyt (tabuľka dopyty)", expanded=False):
        q1, q2 = st.columns([2, 1])
        stav_filter = q1.selectbox(
            "Filter stavu",
            ["VŠETKY"] + STAVY_DOPYTU,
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
                st.markdown("**Spracovanie / prenos / vymazanie vybraného dopytu (podľa ID):**")
                ac1, ac2, ac3, ac4, ac5 = st.columns([1.1, 1.8, 1.1, 1.1, 1.0])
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

                if ac4.button("🎯 Do Command", key="btn_prenes_dopyt_command"):
                    celkovy_zaznam = neuro.nacitaj_dopyt_podla_id(vybrane_id)
                    if not celkovy_zaznam:
                        match_df = df_q[df_q["id"] == vybrane_id]
                        celkovy_zaznam = match_df.iloc[0].to_dict() if not match_df.empty else {}
                    if celkovy_zaznam:
                        prenes_dopyt_do_etien_command(celkovy_zaznam, prepni_na_mostik=True)
                        st.rerun()
                    else:
                        st.warning(f"Nepodarilo sa načítať údaje dopytu #{vybrane_id}.")

                if ac5.button("🗑️ Vymazať", key="btn_vymazat_dopyt"):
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
                st.markdown(f"**Spracovanie / prenos / vymazanie riadkov bez ID (`id: None`, nájdené: {len(null_df)}):**")
                null_options = []
                for _, r_null in null_df.iterrows():
                    dt_v = str(r_null.get("datum_vytvorenia") or "")
                    mi_v = str(r_null.get("miesto") or "")
                    da_v = str(r_null.get("datum_akcie") or "")
                    sl_v = str(r_null.get("sluzby") or "")
                    st_v = str(r_null.get("stav") or "")
                    lbl = f"{dt_v} | {mi_v} | {da_v} | {sl_v} ({st_v})"
                    null_options.append((lbl, dt_v, mi_v, da_v, r_null.to_dict()))

                n1, n2, n3, n4, n5, n6 = st.columns([2.7, 1.4, 1.0, 1.0, 1.0, 1.4])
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
                sel_tuple = next((x for x in null_options if x[0] == vybrany_null_lbl), ("", "", "", "", {}))
                _, n_dt_v, n_mi_v, n_da_v, n_dict = sel_tuple

                if n3.button("✅ Spracovať", key="btn_spracovat_null_dopyt"):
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

                if n4.button("🎯 Do Command", key="btn_prenes_null_dopyt_command"):
                    if n_dict:
                        prenes_dopyt_do_etien_command(n_dict, prepni_na_mostik=True)
                        st.rerun()
                    else:
                        st.warning("Nepodarilo sa preniesť riadok s `id: None`.")

                if n5.button("🗑️ Vymazať", key="btn_vymazat_null_dopyt"):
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

                if n6.button("🔧 Priradiť ID None", key="btn_repair_null_ids"):
                    opravenych = neuro.repair_null_ids_db()
                    st.session_state["db_query_df"] = neuro.query_dopyty_db(
                        filter_stav=stav_filter, limit=int(limit_rows)
                    )
                    osviez_dirigent_cache()
                    st.success(f"Priradené nové číselné ID pre {opravenych} riadkov.")
                    st.rerun()

    # ==========================================
    # ETIEN-COMMAND: PREDIKTÍVNE PREDVYPLNENIE KARTY DOPYTU
    # ==========================================
    with st.container(border=True):
        st.subheader("🎯 Etien-Command (Prediktívne vyplnenie karty dopytu)")
        ec1, ec2, ec3 = st.columns([2, 1, 1])
        cmd_dotaz = ec1.text_input(
            "Požiadavka / partner / trasa",
            value="",
            placeholder="napr. Charita Piešťany, Supervízia Trnava, DSS Partizánske...",
            key="cmd_dotaz_in",
            on_change=_on_cmd_partner_change,
        )
        cmd_sluzba = ec2.selectbox(
            "Typ služby",
            SLUZBY_MOZNOSTI,
            key="cmd_sluzba_in",
        )
        cmd_datum = ec3.date_input("Dátum (RRRR-MM-DD)", value=datetime.now().date(), key="cmd_datum_in")

        if st.button("🔄 Obnoviť návrh z pamäte", key="btn_spravovat_etienom"):
            c_txt = str(cmd_dotaz or st.session_state.get("form_miesto") or "").strip()
            navrh_manual = _zostav_prediktivny_navrh(neuro, c_txt, cmd_sluzba, SLUZBY_MOZNOSTI)
            if navrh_manual:
                st.session_state[LAST_AUTO_PARTNER_SIG_KEY] = (
                    f"manual:{c_txt.lower()}|{cmd_sluzba}|{datetime.now().timestamp()}"
                )
                _aplikuj_navrh_do_policok_karty(
                    navrh_manual,
                    SLUZBY_MOZNOSTI,
                    aktualizuj_miesto=True,
                    aktualizuj_cmd_sluzbu=False,
                )
                st.rerun()

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Všetky dopyty", metriky.get("pocet_vsetky", 0))
    m2.metric("Schválené / Podklady", metriky.get("pocet_schvalene", 0))
    m3.metric("Obrat SR", peniaze(metriky.get("obrat_sr", 0.0), "EUR"))
    m4.metric("Obrat ČR", peniaze(metriky.get("obrat_cr", 0.0), "CZK"))

    odp = st.session_state.get("cmd_odporucanie") if isinstance(st.session_state.get("cmd_odporucanie"), dict) else {}
    with st.container(border=True):
        st.caption(
            "PO & PIA Home Office • UT–ŠT 4–10h (ideál 5–8h) • Víkend: len vzdelávanie/supervízia • Čas na ceste, ubytovanie a spájanie výjazdov"
        )
        navrh_info_txt = str(st.session_state.get(LAST_AUTO_PARTNER_INFO_KEY) or "").strip()
        if navrh_info_txt:
            st.markdown(f'<div class="etien-memory-pill">{navrh_info_txt}</div>', unsafe_allow_html=True)

        f1, f2, f3, f4 = st.columns(4)
        form_datum = f1.date_input("Dátum akcie (RRRR-MM-DD)", value=cmd_datum, key="form_datum_akcie")
        predvol_sluzba = str(odp.get("sluzba") or cmd_sluzba)
        idx_sluzba = SLUZBY_MOZNOSTI.index(predvol_sluzba) if predvol_sluzba in SLUZBY_MOZNOSTI else 0
        form_sluzba = f2.selectbox("Služba / úkon", SLUZBY_MOZNOSTI, index=idx_sluzba, key="form_sluzba")
        form_miesto = f3.text_input(
            "Cieľ / partner / región",
            value=str(odp.get("partner") or cmd_dotaz),
            key="form_miesto",
            on_change=_on_form_miesto_change,
        )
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
        mena_vstup = str(odp.get("mena") or mena_kod) if odp.get("partner") == form_miesto else mena_kod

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
            mena_vstupu=mena_vstup,
        )

        sem = ekon.get("semafor") or {}
        st.markdown(
            f"{sem.get('odznak', '🟡')} **Zóna: {sem.get('zona', ZONA_ZLTA)}** — "
            f"**Čistý výnos (po priamych nákladoch):** {peniaze(ekon['cisty_vynos'], mena_kod)} | "
            f"**Priame náklady (km + ubytovanie):** {peniaze(ekon['priame_naklady_spolu'], mena_kod)} | "
            f"**Hodnota času na ceste:** {peniaze(ekon['hodnota_casu_cesta'], mena_kod)} | "
            f"**Reálny hodinový výnos (vrátane cesty):** {peniaze(ekon['realny_hod_vynos'], mena_kod)}/h"
        )

        spojenia = neuro.suggest_trip_bundling(form_datum.strftime("%Y-%m-%d"), form_miesto)
        if spojenia:
            st.info("🔗 **Spájanie výjazdov / prepojenie:** " + " | ".join(spojenia))

        # Zjednotenie odporúčaného doplatku na jedinú konzistentnú hodnotu
        doplatok_val = _cislo(ekon.get("odporucany_doplatok"), 0.0)
        doplatok_txt = peniaze(doplatok_val, mena_kod)
        vynimky_ciste: list[str] = []
        for v in ekon.get("vynimky") or []:
            v_str = str(v)
            if doplatok_val > 0 and ("odporúčaná úprava" in v_str.lower() or "doplatok" in v_str.lower()):
                v_str = re.sub(
                    r"(odporúčaná\s+úprava/doplatok:\s*)\+?[0-9\s.,]+\s*(?:€|EUR|Kč|CZK)",
                    rf"\1+{doplatok_txt}",
                    v_str,
                    flags=re.IGNORECASE,
                )
            vynimky_ciste.append(v_str)

        if vynimky_ciste:
            prehraj_zvuk_vynimky(zvuk_vynimky)
        for v in vynimky_ciste:
            st.warning(f"⚠️ **Výnimka:** {v}")

        if doplatok_val > 0 and not any("doplatok" in x.lower() for x in vynimky_ciste):
            st.caption(
                f"Odporúčaná úprava / príplatok na dorovnanie efektivity: +{doplatok_txt} (alebo presun na UT–ŠT / spojenie trás)."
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
                odmena_v_mene = z_eur(na_eur(float(form_odmena), mena_vstup), mena_kod)
                ubyt_v_mene = z_eur(na_eur(float(form_ubyt), mena_vstup), mena_kod)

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
                        "celkova_suma": float(odmena_v_mene),
                        "km": float(form_km),
                        "poznamka": f"Cesta: {form_cesta:.1f}h | Ubytovanie: {ubyt_v_mene:.2f} {sym_kod}",
                    }
                )
                neuro.learn_partner_pattern(
                    partner=str(form_miesto).strip(),
                    krajina=kraj_kod,
                    sluzba=form_sluzba,
                    hodiny=float(form_hodiny),
                    km=float(form_km),
                    cas_cesta_h=float(form_cesta),
                    ubytovanie_eur=na_eur(float(ubyt_v_mene), mena_kod),
                    odmena=float(odmena_v_mene),
                )
                if potvrdena_vynimka_val:
                    neuro.zapis_rozhodnutie_dirigenta(
                        "VYNIMKA_SCHVALENA",
                        {"dopyt_id": novy_id, "miesto": form_miesto, "datum": form_datum.strftime("%Y-%m-%d")},
                    )
                st.session_state.pop(LAST_AUTO_PARTNER_INFO_KEY, None)
                osviez_dirigent_cache()
                st.success(f"Záznam #{novy_id} bol uložený so stavom `{stav_zapisu}`.")
                st.rerun()

    # Akčný radar & Samooprava v plnej šírke (Prediktívny radar beží ticho na pozadí)
    with st.container(border=True):
        st.subheader("🚨 Akčný radar & Samooprava")
        if anomalies:
            for a in anomalies:
                st.error(f"**{a.get('typ')}:** {a.get('popis')}")
            if st.button("🛠️ Opraviť chýbajúce fakturačné podklady", key="btn_fix_anomalies_radar"):
                res_fix = neuro.self_heal_and_optimize()
                osviez_dirigent_cache()
                st.success(f"Opravených podkladov: {res_fix.get('invoices_fixed', 0)}")
                st.rerun()
        else:
            st.success("Systém monitoruje žiadne kritické anomálie; všetky schválené výjazdy sú zosynchronizované.")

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

    with st.container(border=True):
        st.subheader("📜 Posledné rozhodnutia a výnimky dirigenta")
        st.caption("Zdroj: `Archív/dirigent_rozhodnutia.json`")
        pocet_zobrazit = st.selectbox(
            "Počet zobrazených záznamov",
            [5, 10, 15, 30],
            index=1,
            key="radar_log_limit",
        )
        vybrane_rozhodnutia = rozhodnutia_log[: int(pocet_zobrazit)]
        if vybrane_rozhodnutia:
            df_log = pd.DataFrame(vybrane_rozhodnutia).rename(
                columns={"cas": "Čas", "typ": "Typ udalosti", "detail": "Detail"}
            )
            st.dataframe(df_log, use_container_width=True, hide_index=True)
        else:
            st.info("Zatiaľ nie sú zapísané žiadne rozhodnutia ani potvrdené výnimky dirigenta.")

elif "Sondár" in menu:
    dopyty_modul.render()

elif "Dispečer" in menu:
    vyjazd_modul.render()

elif "Financmajster" in menu:
    fakturacia_modul.render()

elif "Google Kalendár" in menu:
    neuro.gcal_modul.render()
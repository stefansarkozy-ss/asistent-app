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
    ZONA_CERVENA,
    ZONA_ORANZOVA,
    ZONA_ZLTA,
    _cislo,
    ako_datum,
    kod_krajiny,
    peniaze,
    rozpoznej_kontext_lokality,
    sadzba_za_hodinu,
    vypocitaj_naklady,
)

ETIEN_COMMAND_PREFILL_KEY = "etien_command_prefill"
ETIEN_COMMAND_PREFILL_APPLIED_KEY = "etien_command_prefill_applied_sig"
NAV_MENU_KEY = "etien_nav_menu"
LAST_AUTO_PARTNER_SIG_KEY = "etien_last_auto_partner_sig"
LAST_AUTO_PARTNER_INFO_KEY = "etien_last_auto_partner_info"
CUSTOM_SERVICES_KEY = "etien_custom_services_list"
MISSING_TARGET_ATTEMPT_KEY = "etien_missing_target_attempt"

PRAZDNE_SLUZBY = {"", "—", "-", "Žiadna", "Nie"}

ZAKLADNE_SLUZBY: list[str] = [
    "Individuálna supervízia (SI)",
    "Skupinová supervízia (SS)",
    "Krízová intervencia (KI)",
    "Vzdelávanie / Kurz (V)",
    "Konzultácia v teréne (K)",
    "Supervízia",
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
    .block-container {
        padding-top: 1.5rem !important;
        padding-bottom: 2.2rem !important;
        max-width: 1280px;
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
    .etien-sidebar-status {
        background: rgba(15, 23, 42, 0.72);
        border: 1px solid rgba(56, 189, 248, 0.26);
        border-radius: 11px;
        padding: 0.65rem 0.78rem;
        font-size: 0.80rem;
        line-height: 1.55;
        color: #e2e8f0;
        margin-bottom: 0.6rem;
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
    .etien-summary-grid {
        display: flex;
        flex-wrap: wrap;
        gap: 0.75rem 1.25rem;
        align-items: baseline;
        font-size: 0.88rem;
    }
    .etien-summary-total {
        margin-left: auto;
        font-size: 1.02rem;
        font-weight: 700;
        color: #0f172a;
    }
    .neuro-banner {
        background: linear-gradient(135deg, #090d16 0%, #1e1b4b 55%, #0369a1 100%);
        padding: 1.35rem 1.7rem;
        border-radius: 15px;
        color: #ffffff;
        margin-bottom: 1.05rem;
        border: 1px solid rgba(56, 189, 248, 0.35);
        box-shadow: 0 12px 26px -10px rgba(15, 23, 42, 0.32);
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
            return ciste[:3]
    tokeny = re.findall(r"\b(?:SS|SI|KI|V|K)\b", raw, flags=re.IGNORECASE)
    if tokeny:
        najdene: list[str] = []
        for tok in tokeny:
            norm = _normalizuj_jednu_sluzbu(tok, predvolena="")
            if norm and norm not in najdene:
                najdene.append(norm)
        if najdene:
            return najdene[:3]
    return [_normalizuj_jednu_sluzbu(raw, predvolena=predvolena)]


def _rozpoznaj_sluzbu_zo_skratky_alebo_textu(
    text: str,
    predvolena: str = "Individuálna supervízia (SI)",
) -> str:
    polozky = _rozpoznaj_sluzby_zo_skratky_alebo_textu(text, predvolena=predvolena)
    return " + ".join(polozky) if polozky else predvolena


def _rozparsuj_datum_z_textu(text: str):
    s = str(text or "").strip()
    if not s:
        return None
    m_iso = re.search(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", s)
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).date()
        except ValueError:
            pass
    m_sk = re.search(r"\b(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d{2})\b", s)
    if m_sk:
        try:
            return datetime(int(m_sk.group(3)), int(m_sk.group(2)), int(m_sk.group(1))).date()
        except ValueError:
            pass
    return None


def _zloz_kombinovanu_sluzbu_z_troch(s1: str, s2: str, s3: str) -> str:
    polozky: list[str] = []
    for val in (s1, s2, s3):
        txt = str(val or "").strip()
        if txt and txt not in PRAZDNE_SLUZBY and txt not in polozky:
            polozky.append(txt)
    if not polozky:
        return "Individuálna supervízia (SI)"
    return " + ".join(polozky)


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


def _vypocitaj_cennikovu_odmenu_za_polozku(sluzba_nazov: str, hodiny: float, krajina_kod: str) -> float:
    hod_c = max(0.0, _cislo(hodiny, 0.0))
    if hod_c <= 0.0:
        return 0.0
    sadzba = sadzba_za_hodinu(_zakladna_sluzba_pre_cennik(sluzba_nazov), krajina_kod)
    return round(hod_c * sadzba, 2)


def _vypocitaj_cennikovu_odmenu(sluzba_text: str, hodiny: float, krajina_kod: str) -> float:
    hod_c = max(0.0, _cislo(hodiny, 0.0))
    if hod_c <= 0.0:
        return 0.0
    if "+" in str(sluzba_text or ""):
        casti = [c.strip() for c in str(sluzba_text).split("+") if c.strip()]
        if casti:
            hod_na_cast = hod_c / len(casti)
            return round(
                sum(_vypocitaj_cennikovu_odmenu_za_polozku(c, hod_na_cast, krajina_kod) for c in casti),
                2,
            )
    return _vypocitaj_cennikovu_odmenu_za_polozku(sluzba_text, hod_c, krajina_kod)


def _vypocitaj_odmenu_z_rozpisu_sluzieb(
    polozky_s_hodinami: list[tuple[str, float]],
    krajina_kod: str,
) -> float:
    total = 0.0
    for nazov_sl, hod_sl in polozky_s_hodinami:
        txt = str(nazov_sl or "").strip()
        if not txt or txt in PRAZDNE_SLUZBY:
            continue
        total += _vypocitaj_cennikovu_odmenu_za_polozku(txt, max(0.0, _cislo(hod_sl, 0.0)), krajina_kod)
    return round(total, 2)


def _aktualna_krajina_kod() -> str:
    volba = str(st.session_state.get("form_krajina_sel") or "").strip()
    if volba in {"SR", "ČR"}:
        return volba
    miesto = str(st.session_state.get("form_miesto") or st.session_state.get("cmd_dotaz_in") or "").strip()
    return kod_krajiny(miesto) if miesto else "SR"


def _vypocitaj_kompletny_balík_sum(
    sluzba_kombi: str,
    hodiny: float,
    cas_cesta_h: float,
    kilometre: float,
    ubytovanie: float,
    krajina_kod: str,
    odmena_override: float | None = None,
    polozky_s_hodinami: list[tuple[str, float]] | None = None,
) -> dict[str, Any]:
    kraj = kod_krajiny(krajina_kod or "SR")
    mena = LEGISLATIVA.get(kraj, LEGISLATIVA["SR"])["mena"]
    hod_c = max(0.0, _cislo(hodiny, 0.0))
    cesta_c = max(0.0, _cislo(cas_cesta_h, 0.0))
    km_c = max(0.0, _cislo(kilometre, 0.0))
    ubyt_c = max(0.0, _cislo(ubytovanie, 0.0))

    if odmena_override is not None and _cislo(odmena_override, -1.0) >= 0.0:
        suma_sluzba = round(_cislo(odmena_override, 0.0), 2)
    elif polozky_s_hodinami:
        suma_sluzba = _vypocitaj_odmenu_z_rozpisu_sluzieb(polozky_s_hodinami, kraj)
    else:
        suma_sluzba = _vypocitaj_cennikovu_odmenu(sluzba_kombi, hod_c, kraj)

    nakl = vypocitaj_naklady(
        krajina=kraj,
        sluzba=_zakladna_sluzba_pre_cennik(sluzba_kombi),
        hodiny_sluzby=hod_c,
        km_tam=km_c,
        spatocna=False,
    )
    suma_km = round(_cislo(nakl.get("km_naklady"), 0.0), 2)
    sadzba_cesta_h = _cislo(
        LEGISLATIVA.get(kraj, {}).get("sadzba_cesta_h")
        or LEGISLATIVA.get(kraj, {}).get("cesta_sadzba"),
        15.0 if kraj == "SR" else 350.0,
    )
    suma_cesta = round(cesta_c * sadzba_cesta_h, 2)
    celkova_suma = round(suma_sluzba + suma_cesta + suma_km + ubyt_c, 2)

    return {
        "krajina": kraj,
        "mena": mena,
        "suma_sluzba": suma_sluzba,
        "suma_cesta": suma_cesta,
        "suma_km": suma_km,
        "suma_ubytovanie": round(ubyt_c, 2),
        "celkova_suma": celkova_suma,
    }


def _spusti_tichy_predstartovy_audit(
    ciel: str,
    sluzba_kombi: str,
    hodiny: float,
    cas_cesta_h: float,
    kilometre: float,
    ubytovanie: float,
    celkova_suma: float,
    krajina_kod: str,
) -> list[str]:
    zavazne: list[str] = []
    if not str(ciel or "").strip():
        zavazne.append("Chýba Cieľ / partner / región – doplňte kľúčový údaj pred uložením.")
    if (
        _cislo(hodiny, 0.0) < 0
        or _cislo(cas_cesta_h, 0.0) < 0
        or _cislo(kilometre, 0.0) < 0
        or _cislo(ubytovanie, 0.0) < 0
    ):
        zavazne.append("Číselné údaje (hodiny, čas na ceste, km, ubytovanie) nesmú byť záporné.")
    if _cislo(kilometre, 0.0) > 0 and _cislo(cas_cesta_h, 0.0) == 0:
        zavazne.append("Zadané sú kilometre bez času na ceste – skontrolujte údaje pre výjazdy a kalendár.")
    if _cislo(hodiny, 0.0) == 0 and _cislo(cas_cesta_h, 0.0) == 0 and _cislo(celkova_suma, 0.0) == 0:
        zavazne.append("Chýba výkon aj výsledná suma – zadajte odpracované hodiny alebo parametre výjazdu.")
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

    odporucanie = conductor.recommend_for_partner(cisty)
    if isinstance(odporucanie, dict) and odporucanie:
        raw_sl = str(odporucanie.get("sluzba") or rozpoznana_sluzba).strip()
        sluzba_out = _rozpoznaj_sluzbu_zo_skratky_alebo_textu(raw_sl, predvolena=rozpoznana_sluzba)
        kraj_out = (
            preferovana_krajina
            if preferovana_krajina in {"SR", "ČR"}
            else kod_krajiny(odporucanie.get("krajina") or cisty)
        )
        hod_out = max(0.5, min(24.0, _cislo(odporucanie.get("hodiny"), 6.0)))
        km_out = max(0.0, _cislo(odporucanie.get("km"), 0.0))
        nakl_out = vypocitaj_naklady(kraj_out, _zakladna_sluzba_pre_cennik(sluzba_out), hod_out, km_out, spatocna=False)
        cesta_out = round(
            max(0.0, min(24.0, _cislo(odporucanie.get("cas_cesta_h"), nakl_out.get("hodiny_cesty", 1.5)))),
            1,
        )
        ubyt_out = max(0.0, _cislo(odporucanie.get("ubytovanie_eur"), 0.0))
        odmena_out = _cislo(odporucanie.get("odmena"), 0.0)
        if odmena_out <= 0.0:
            odmena_out = _vypocitaj_cennikovu_odmenu(sluzba_out, hod_out, kraj_out)
        return {
            "partner": str(odporucanie.get("partner") or cisty).strip(),
            "sluzba": sluzba_out,
            "sluzby_zoznam": rozpoznane_sluzby,
            "datum_akcie": rozpoznany_datum,
            "hodiny": hod_out,
            "km": km_out,
            "cas_cesta_h": cesta_out,
            "ubytovanie_eur": ubyt_out,
            "odmena": round(odmena_out, 2),
            "krajina": kraj_out,
            "mena": LEGISLATIVA[kraj_out]["mena"],
            "zdroj": str(odporucanie.get("zdroj") or "prediktívna pamäť"),
        }

    kontext_cmd = rozpoznej_kontext_lokality(cisty)
    kraj_cmd = (
        preferovana_krajina
        if preferovana_krajina in {"SR", "ČR"}
        else kod_krajiny(kontext_cmd.get("krajina") or cisty)
    )
    km_cmd = float(kontext_cmd.get("km_tam") or 0.0)
    hod_cmd = 6.0
    nakl_cmd = vypocitaj_naklady(kraj_cmd, _zakladna_sluzba_pre_cennik(rozpoznana_sluzba), hod_cmd, km_cmd, spatocna=False)
    odmena_cmd = _vypocitaj_cennikovu_odmenu(rozpoznana_sluzba, hod_cmd, kraj_cmd)
    return {
        "partner": cisty,
        "sluzba": rozpoznana_sluzba,
        "sluzby_zoznam": rozpoznane_sluzby,
        "datum_akcie": rozpoznany_datum,
        "hodiny": hod_cmd,
        "km": km_cmd,
        "cas_cesta_h": round(_cislo(nakl_cmd.get("hodiny_cesty"), 1.5), 1),
        "ubytovanie_eur": 0.0,
        "odmena": odmena_cmd,
        "krajina": kraj_cmd,
        "mena": LEGISLATIVA[kraj_cmd]["mena"],
        "zdroj": "kontext lokality + cenník",
    }


def _nastav_hodiny_pre_sluzby(sluzby_zoz: list[str], celkove_hodiny: float) -> None:
    hod_spolu = max(0.0, min(24.0, round(_cislo(celkove_hodiny, 6.0), 1)))
    aktivne = [s for s in sluzby_zoz[:3] if s and s not in PRAZDNE_SLUZBY]
    pocet_akt = max(1, len(aktivne))
    podiel = round(hod_spolu / pocet_akt, 1)
    h1 = podiel if len(aktivne) >= 1 else hod_spolu
    h2 = podiel if len(aktivne) >= 2 else 0.0
    h3 = round(max(0.0, hod_spolu - h1 - h2), 1) if len(aktivne) >= 3 else 0.0
    st.session_state["form_hodiny_s1"] = h1
    st.session_state["form_hodiny_s2"] = h2
    st.session_state["form_hodiny_s3"] = h3
    st.session_state["form_hodiny"] = round(h1 + h2 + h3, 1)


def _aplikuj_navrh_do_policok_karty(
    navrh: dict[str, Any],
    sluzby_moznosti: list[str],
    aktualizuj_miesto: bool = True,
    aktualizuj_cmd_sluzbu: bool = False,
) -> None:
    sluzba_v = str(navrh.get("sluzba") or "Individuálna supervízia (SI)").strip()
    sluzby_zoz = navrh.get("sluzby_zoznam") if isinstance(navrh.get("sluzby_zoznam"), list) else [sluzba_v]
    for pol in sluzby_zoz:
        if pol and pol not in sluzby_moznosti and "+" not in pol:
            extra = st.session_state.setdefault(CUSTOM_SERVICES_KEY, [])
            if pol not in extra:
                extra.append(pol)

    aktualna_ponuka = _ziskaj_sluzby_moznosti()
    s1_val = sluzby_zoz[0] if len(sluzby_zoz) >= 1 and sluzby_zoz[0] in aktualna_ponuka else aktualna_ponuka[0]
    s2_val = sluzby_zoz[1] if len(sluzby_zoz) >= 2 and sluzby_zoz[1] in aktualna_ponuka else "—"
    s3_val = sluzby_zoz[2] if len(sluzby_zoz) >= 3 and sluzby_zoz[2] in aktualna_ponuka else "—"

    kraj_v = kod_krajiny(navrh.get("krajina") or "SR")
    st.session_state["cmd_odporucanie"] = navrh
    st.session_state["form_krajina_sel"] = kraj_v
    if navrh.get("datum_akcie") is not None:
        st.session_state["form_datum_akcie"] = navrh["datum_akcie"]
    st.session_state["form_s1"] = s1_val
    st.session_state["form_s2"] = s2_val
    st.session_state["form_s3"] = s3_val
    st.session_state["form_sluzba"] = _zloz_kombinovanu_sluzbu_z_troch(s1_val, s2_val, s3_val)
    if aktualizuj_miesto and navrh.get("partner"):
        st.session_state["form_miesto"] = str(navrh["partner"]).strip()

    hod_v = max(0.0, min(24.0, _cislo(navrh.get("hodiny"), 6.0)))
    _nastav_hodiny_pre_sluzby([s1_val, s2_val, s3_val], hod_v)
    polozky_h = [
        (s1_val, _cislo(st.session_state.get("form_hodiny_s1"), 0.0)),
        (s2_val, _cislo(st.session_state.get("form_hodiny_s2"), 0.0)),
        (s3_val, _cislo(st.session_state.get("form_hodiny_s3"), 0.0)),
    ]
    st.session_state["form_odmena"] = _vypocitaj_odmenu_z_rozpisu_sluzieb(polozky_h, kraj_v)
    st.session_state["form_cesta"] = max(0.0, min(24.0, _cislo(navrh.get("cas_cesta_h"), 1.5)))
    st.session_state["form_km"] = max(0.0, _cislo(navrh.get("km"), 0.0))
    st.session_state["form_ubyt"] = max(0.0, _cislo(navrh.get("ubytovanie_eur"), 0.0))
    st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False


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
    suma_v = _cislo(
        d.get("celkova_suma") if d.get("celkova_suma") is not None else d.get("suma_celkom"),
        0.0,
    )
    if suma_v <= 0.0:
        suma_v = _vypocitaj_cennikovu_odmenu(sluzba_norm, hod, kraj)
    stav_txt = str(d.get("stav") or "").upper()
    vyn_potvrdena = bool(
        d.get("vynimka_potvrdena", False) or ("VÝNIMKA" in stav_txt) or ("VYNIMKA" in stav_txt)
    )
    payload = {
        "partner": str(d.get("partner") or d.get("miesto") or d.get("organizacia") or "").strip(),
        "miesto": str(d.get("miesto") or d.get("partner") or "").strip(),
        "sluzba": sluzba_norm,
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
    kraj_val = kod_krajiny(prefill.get("krajina") or partner_val or "SR")
    sluzby_zoz = _rozpoznaj_sluzby_zo_skratky_alebo_textu(
        str(prefill.get("sluzba") or "Individuálna supervízia (SI)").strip()
    )
    for pol in sluzby_zoz:
        if pol and pol not in sluzby_moznosti and "+" not in pol:
            extra = st.session_state.setdefault(CUSTOM_SERVICES_KEY, [])
            if pol not in extra:
                extra.append(pol)

    aktualna_ponuka = _ziskaj_sluzby_moznosti()
    s1_val = sluzby_zoz[0] if len(sluzby_zoz) >= 1 and sluzby_zoz[0] in aktualna_ponuka else aktualna_ponuka[0]
    s2_val = sluzby_zoz[1] if len(sluzby_zoz) >= 2 and sluzby_zoz[1] in aktualna_ponuka else "—"
    s3_val = sluzby_zoz[2] if len(sluzby_zoz) >= 3 and sluzby_zoz[2] in aktualna_ponuka else "—"
    sluzba_val = _zloz_kombinovanu_sluzbu_z_troch(s1_val, s2_val, s3_val)

    parsed_dt = ako_datum(prefill.get("datum_akcie")) or datetime.now().date()
    hod_val = max(0.0, min(24.0, _cislo(prefill.get("hodiny"), 6.0)))
    cesta_val = max(0.0, min(24.0, _cislo(prefill.get("cas_cesta_h"), 1.5)))
    km_val = max(0.0, _cislo(prefill.get("km"), 0.0))
    ubyt_val = max(0.0, _cislo(prefill.get("ubytovanie_eur"), 0.0))
    vynimka_val = bool(prefill.get("vynimka_potvrdena", False))

    st.session_state["cmd_dotaz_in"] = partner_val
    st.session_state["form_datum_akcie"] = parsed_dt
    st.session_state["form_krajina_sel"] = kraj_val
    st.session_state["form_s1"] = s1_val
    st.session_state["form_s2"] = s2_val
    st.session_state["form_s3"] = s3_val
    st.session_state["form_sluzba"] = sluzba_val
    st.session_state["form_miesto"] = partner_val
    _nastav_hodiny_pre_sluzby([s1_val, s2_val, s3_val], hod_val)
    polozky_h = [
        (s1_val, _cislo(st.session_state.get("form_hodiny_s1"), 0.0)),
        (s2_val, _cislo(st.session_state.get("form_hodiny_s2"), 0.0)),
        (s3_val, _cislo(st.session_state.get("form_hodiny_s3"), 0.0)),
    ]
    odmena_val = max(0.0, _cislo(prefill.get("odmena"), _vypocitaj_odmenu_z_rozpisu_sluzieb(polozky_h, kraj_val)))
    st.session_state["form_odmena"] = odmena_val
    st.session_state["form_cesta"] = cesta_val
    st.session_state["form_km"] = km_val
    st.session_state["form_ubyt"] = ubyt_val
    st.session_state["chk_potvrd_vynimku"] = vynimka_val
    st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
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
    moznosti = _ziskaj_sluzby_moznosti()
    cisty = str(st.session_state.get("cmd_dotaz_in") or "").strip()
    sluzba_akt = _zloz_kombinovanu_sluzbu_z_troch(
        str(st.session_state.get("form_s1") or "Individuálna supervízia (SI)"),
        str(st.session_state.get("form_s2") or "—"),
        str(st.session_state.get("form_s3") or "—"),
    )
    kraj_akt = str(st.session_state.get("form_krajina_sel") or "")
    if not cisty:
        st.session_state.pop(LAST_AUTO_PARTNER_INFO_KEY, None)
        return
    sig = f"cmd:{cisty.lower()}|{sluzba_akt}|{kraj_akt}"
    if st.session_state.get(LAST_AUTO_PARTNER_SIG_KEY) == sig:
        return
    st.session_state[LAST_AUTO_PARTNER_SIG_KEY] = sig
    navrh = _zostav_prediktivny_navrh(neuro, cisty, sluzba_akt, moznosti, preferovana_krajina=None)
    if navrh:
        _aplikuj_navrh_do_policok_karty(
            navrh,
            moznosti,
            aktualizuj_miesto=True,
            aktualizuj_cmd_sluzbu=False,
        )


def _prepocitaj_z_ciastkovych_hodin() -> None:
    s1_txt = str(st.session_state.get("form_s1") or "Individuálna supervízia (SI)")
    s2_txt = str(st.session_state.get("form_s2") or "—")
    s3_txt = str(st.session_state.get("form_s3") or "—")
    h1 = max(0.0, _cislo(st.session_state.get("form_hodiny_s1"), 0.0))
    h2 = max(0.0, _cislo(st.session_state.get("form_hodiny_s2"), 0.0)) if s2_txt not in PRAZDNE_SLUZBY else 0.0
    h3 = max(0.0, _cislo(st.session_state.get("form_hodiny_s3"), 0.0)) if s3_txt not in PRAZDNE_SLUZBY else 0.0

    spolu_h = round(h1 + h2 + h3, 1)
    st.session_state["form_hodiny"] = spolu_h
    kombi = _zloz_kombinovanu_sluzbu_z_troch(s1_txt, s2_txt, s3_txt)
    st.session_state["form_sluzba"] = kombi
    kraj_v = _aktualna_krajina_kod()
    st.session_state["form_odmena"] = _vypocitaj_odmenu_z_rozpisu_sluzieb(
        [(s1_txt, h1), (s2_txt, h2), (s3_txt, h3)],
        kraj_v,
    )


def _on_trojica_sluzieb_change() -> None:
    s1_txt = str(st.session_state.get("form_s1") or "Individuálna supervízia (SI)")
    s2_txt = str(st.session_state.get("form_s2") or "—")
    s3_txt = str(st.session_state.get("form_s3") or "—")
    if s2_txt in PRAZDNE_SLUZBY:
        st.session_state["form_hodiny_s2"] = 0.0
    elif _cislo(st.session_state.get("form_hodiny_s2"), 0.0) <= 0.0:
        st.session_state["form_hodiny_s2"] = 2.0
    if s3_txt in PRAZDNE_SLUZBY:
        st.session_state["form_hodiny_s3"] = 0.0
    elif _cislo(st.session_state.get("form_hodiny_s3"), 0.0) <= 0.0:
        st.session_state["form_hodiny_s3"] = 2.0
    _prepocitaj_z_ciastkovych_hodin()


def _on_ciastkove_hodiny_change() -> None:
    _prepocitaj_z_ciastkovych_hodin()


def _on_form_hodiny_change() -> None:
    s1_txt = str(st.session_state.get("form_s1") or "Individuálna supervízia (SI)")
    s2_txt = str(st.session_state.get("form_s2") or "—")
    s3_txt = str(st.session_state.get("form_s3") or "—")
    hod_v = max(0.0, _cislo(st.session_state.get("form_hodiny"), 0.0))
    _nastav_hodiny_pre_sluzby([s1_txt, s2_txt, s3_txt], hod_v)
    _prepocitaj_z_ciastkovych_hodin()


def _on_form_krajina_change() -> None:
    _prepocitaj_z_ciastkovych_hodin()


def _on_form_miesto_change() -> None:
    moznosti = _ziskaj_sluzby_moznosti()
    cisty = str(st.session_state.get("form_miesto") or "").strip()
    if cisty:
        st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
        st.session_state["form_krajina_sel"] = kod_krajiny(cisty)
    sluzba_akt = _zloz_kombinovanu_sluzbu_z_troch(
        str(st.session_state.get("form_s1") or "Individuálna supervízia (SI)"),
        str(st.session_state.get("form_s2") or "—"),
        str(st.session_state.get("form_s3") or "—"),
    )
    if not cisty:
        return
    sig = f"miesto:{cisty.lower()}|{sluzba_akt}"
    if st.session_state.get(LAST_AUTO_PARTNER_SIG_KEY) == sig:
        return
    st.session_state[LAST_AUTO_PARTNER_SIG_KEY] = sig
    navrh = _zostav_prediktivny_navrh(neuro, cisty, sluzba_akt, moznosti, preferovana_krajina=None)
    if navrh:
        _aplikuj_navrh_do_policok_karty(
            navrh,
            moznosti,
            aktualizuj_miesto=False,
            aktualizuj_cmd_sluzbu=False,
        )


sluzby_moznosti = _ziskaj_sluzby_moznosti()
moznosti_trojica = ["—"] + sluzby_moznosti

st.session_state.setdefault("form_datum_akcie", datetime.now().date())
st.session_state.setdefault("form_krajina_sel", "SR")
st.session_state.setdefault("form_s1", sluzby_moznosti[0])
st.session_state.setdefault("form_s2", "—")
st.session_state.setdefault("form_s3", "—")
st.session_state.setdefault("form_sluzba", sluzby_moznosti[0])
st.session_state.setdefault("form_miesto", "")
st.session_state.setdefault("form_hodiny_s1", 6.0)
st.session_state.setdefault("form_hodiny_s2", 0.0)
st.session_state.setdefault("form_hodiny_s3", 0.0)
st.session_state.setdefault("form_hodiny", 6.0)
st.session_state.setdefault("form_odmena", 330.0)
st.session_state.setdefault("form_cesta", 1.5)
st.session_state.setdefault("form_km", 0.0)
st.session_state.setdefault("form_ubyt", 0.0)
st.session_state.setdefault("chk_potvrd_vynimku", False)
st.session_state.setdefault(MISSING_TARGET_ATTEMPT_KEY, False)

_aplikuj_predvyplnenie_etien_command(sluzby_moznosti)

# ==========================================
# STAV POZADIA & PODMIENENÉ UPOZORNENIA
# ==========================================
sys_warnings: list[str] = [str(w) for w in (watchdog.get("system_warnings") or []) if str(w).strip()]
if getattr(neuro, "last_io_error", ""):
    sys_warnings.append(f"Diagnostika úložiska: {neuro.last_io_error}")

je_problem_na_pozadi = bool(
    (watchdog.get("system_healthy") is False)
    or bool(anomalies)
    or bool(sys_warnings)
)

# ==========================================
# BOČNÝ PANEL (štatistiky, pravidlá, cenník & skratky, pozadie)
# ==========================================
st.sidebar.markdown("## 🧠 ETIEN AI DIRIGENT")

if st.sidebar.button("🏠 Domov (Veliteľský mostík)", use_container_width=True, type="primary"):
    st.session_state[NAV_MENU_KEY] = "⚡ Veliteľský mostík (Dashboard)"
    st.rerun()

w_status = psych_report.get("weekly", {}) if isinstance(psych_report, dict) else {}
tyzden_h = _cislo(w_status.get("hodiny"), 0.0)
stav_txt_side = (
    "🟢 100 % Homeostáza"
    if not je_problem_na_pozadi
    else f"🟠 {len(anomalies) + len(sys_warnings)} podnetov"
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
        <div><strong>Pozadie:</strong> {stav_txt_side} • {psych_txt_side}</div>
        <div>🔮 Prediktívna pamäť: <strong>100 % aktívna</strong> ({len(predictions)} cyklov)</div>
        <div>{brana_txt} • {gcal_txt}</div>
    </div>
    """,
    unsafe_allow_html=True,
)

s_m1, s_m2 = st.sidebar.columns(2)
s_m1.metric("Všetky dopyty", metriky.get("pocet_vsetky", 0))
s_m2.metric("Schválené", metriky.get("pocet_schvalene", 0))

s_m3, s_m4 = st.sidebar.columns(2)
s_m3.metric("Obrat SR", peniaze(metriky.get("obrat_sr", 0.0), "EUR"))
s_m4.metric("Obrat ČR", peniaze(metriky.get("obrat_cr", 0.0), "CZK"))

with st.sidebar.expander("ℹ️ Pravidlá, režim, cenník & skratky", expanded=False):
    st.caption(
        "Cieľ ~5 000 €/mes. (~1 250 €/týždeň, ~400 €/deň)\n\n"
        "PO & PIA Home Office • UT–ŠT 4–10h (ideál 5–8h) • Víkend: len vzdelávanie/supervízia • "
        "Čas na ceste, buffer, ubytovanie, cenník SR/ČR a spájanie výjazdov\n\n"
        f"Cenník SR: {peniaze(sadzba_za_hodinu('Supervízia', 'SR'), 'EUR')}/h • "
        f"Cenník ČR: {peniaze(sadzba_za_hodinu('Supervízia', 'ČR'), 'CZK')}/h\n\n"
        "Skratky: SS = Skupinová supervízia, SI = Individuálna supervízia, KI = Krízová intervencia, "
        "V = Vzdelávanie, K = Konzultácia, Iné • Kombinácia až 3 služieb cez '+'"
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

if je_problem_na_pozadi:
    st.sidebar.markdown("---")
    if st.sidebar.button("⚡ Opraviť zistené problémy na pozadí", use_container_width=True):
        res = neuro.self_heal_and_optimize()
        osviez_dirigent_cache()
        if str(res.get("status", "")).startswith("CHYBA"):
            st.sidebar.error(res["status"])
        else:
            st.sidebar.success(f"Opravené podklady: {res['invoices_fixed']}")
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
            <h1 style="color: #ffffff !important; margin: 0; font-size: 1.95rem; letter-spacing: -0.01em;">🧠 Etien AI – Veliteľský Mostík</h1>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if je_problem_na_pozadi:
        with st.container(border=True):
            st.subheader("🚨 Akčný radar & Samooprava")
            for sw in sys_warnings:
                st.error(sw)
            for a in anomalies:
                st.error(f"**{a.get('typ')}:** {a.get('popis')}")
            if st.button("🛠️ Opraviť chýbajúce fakturačné podklady", key="btn_fix_anomalies_radar"):
                res_fix = neuro.self_heal_and_optimize()
                osviez_dirigent_cache()
                st.success(f"Opravených podkladov: {res_fix.get('invoices_fixed', 0)}")
                st.rerun()

    with st.expander("📬 Reálny E-mail & SMS vstup + Databázový dopyt", expanded=False):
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
            if not res_mail.get("ok") and res_mail.get("msg"):
                st.warning(res_mail.get("msg"))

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
                            st.toast(f"Správa uložená ako dopyt #{novy_id}.")

        st.markdown("---")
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
                        st.rerun()
                    else:
                        st.warning(f"Dopyt #{vybrane_id} sa nepodarilo vymazať.")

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
                        st.rerun()
                    else:
                        st.warning("Nepodarilo sa vymazať žiadny riadok s `id: None`.")

                if n6.button("🔧 Priradiť ID None", key="btn_repair_null_ids"):
                    opravenych = neuro.repair_null_ids_db()
                    st.session_state["db_query_df"] = neuro.query_dopyty_db(
                        filter_stav=stav_filter, limit=int(limit_rows)
                    )
                    osviez_dirigent_cache()
                    st.toast(f"Priradené nové číselné ID pre {opravenych} riadkov.")
                    st.rerun()

    # ==========================================
    # ETIEN-COMMAND & KARTA DOPYTU
    # ==========================================
    with st.container(border=True):
        # 1. riadok: Požiadavka / partner / skratka / dátum / trasa
        cmd_dotaz = st.text_input(
            "Požiadavka / partner / skratka / trasa",
            value="",
            placeholder="napr. Charita Piešťany SI + KI 18.12.2026, SS Trnava, 15.12.2026 Brno...",
            key="cmd_dotaz_in",
            on_change=_on_cmd_partner_change,
        )

        # 2. riadok: Dátum akcie | Cieľ / partner / región | Krajina
        f1, f2, f3 = st.columns([1.1, 2.2, 0.85])
        cmd_datum = f1.date_input("Dátum akcie", key="form_datum_akcie")
        form_miesto = f2.text_input(
            "Cieľ / partner / región",
            key="form_miesto",
            on_change=_on_form_miesto_change,
        )
        kraj_kod = f3.selectbox(
            "Krajina",
            ["SR", "ČR"],
            key="form_krajina_sel",
            on_change=_on_form_krajina_change,
        )
        mena_kod = LEGISLATIVA[kraj_kod]["mena"]
        sym_kod = LEGISLATIVA[kraj_kod]["symbol"]

        # 3. riadok: 3 rovnaké rozbaľovacie zoznamy pre služby (Služba 1, Služba 2 (+), Služba 3 (+))
        s_col1, s_col2, s_col3 = st.columns(3)
        form_s1 = s_col1.selectbox(
            "Služba 1",
            sluzby_moznosti,
            key="form_s1",
            on_change=_on_trojica_sluzieb_change,
        )
        form_s2 = s_col2.selectbox(
            "Služba 2 (+)",
            moznosti_trojica,
            key="form_s2",
            on_change=_on_trojica_sluzieb_change,
        )
        form_s3 = s_col3.selectbox(
            "Služba 3 (+)",
            moznosti_trojica,
            key="form_s3",
            on_change=_on_trojica_sluzieb_change,
        )
        sluzba_kombi = _zloz_kombinovanu_sluzbu_z_troch(form_s1, form_s2, form_s3)

        # 4. riadok: Hodiny ku každej zvolenej službe (Služba 1 vždy, Služba 2 a 3 len ak sú zvolené)
        ma_s2 = str(form_s2 or "").strip() not in PRAZDNE_SLUZBY
        ma_s3 = str(form_s3 or "").strip() not in PRAZDNE_SLUZBY
        pocet_hod_policok = 1 + (1 if ma_s2 else 0) + (1 if ma_s3 else 0)
        h_cols = st.columns(max(1, pocet_hod_policok))

        hod_s1 = h_cols[0].number_input(
            f"Hodiny – {form_s1}",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            key="form_hodiny_s1",
            on_change=_on_ciastkove_hodiny_change,
        )
        col_idx = 1
        if ma_s2:
            hod_s2 = h_cols[col_idx].number_input(
                f"Hodiny – {form_s2}",
                min_value=0.0,
                max_value=24.0,
                step=0.5,
                key="form_hodiny_s2",
                on_change=_on_ciastkove_hodiny_change,
            )
            col_idx += 1
        else:
            hod_s2 = 0.0

        if ma_s3:
            hod_s3 = h_cols[col_idx].number_input(
                f"Hodiny – {form_s3}",
                min_value=0.0,
                max_value=24.0,
                step=0.5,
                key="form_hodiny_s3",
                on_change=_on_ciastkove_hodiny_change,
            )
        else:
            hod_s3 = 0.0

        polozky_s_hodinami: list[tuple[str, float]] = [(form_s1, max(0.0, _cislo(hod_s1, 0.0)))]
        if ma_s2:
            polozky_s_hodinami.append((form_s2, max(0.0, _cislo(hod_s2, 0.0))))
        if ma_s3:
            polozky_s_hodinami.append((form_s3, max(0.0, _cislo(hod_s3, 0.0))))

        spolu_hodiny_sluzieb = round(sum(h for _, h in polozky_s_hodinami), 1)
        st.session_state["form_hodiny"] = spolu_hodiny_sluzieb

        # 5. riadok: Odpracované hodiny (spolu) | Čas na ceste tam+späť (h) | Kilometer (km) | Ubytovanie
        n1, n2, n3, n4 = st.columns(4)
        form_hodiny = n1.number_input(
            "Odpracované hodiny (spolu)",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            key="form_hodiny",
            on_change=_on_form_hodiny_change,
        )
        form_cesta = n2.number_input(
            "Čas na ceste tam+späť (h)",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            key="form_cesta",
        )
        form_km = n3.number_input(
            "Kilometer (km)",
            min_value=0.0,
            step=5.0,
            key="form_km",
        )
        form_ubyt = n4.number_input(
            "Ubytovanie",
            min_value=0.0,
            step=5.0,
            key="form_ubyt",
        )

        # Predposledný súhrnný riadok: Služba + Cesta + Km + Ubytovanie -> Spolu
        vypocitana_odmena = _vypocitaj_odmenu_z_rozpisu_sluzieb(polozky_s_hodinami, kraj_kod)
        st.session_state["form_odmena"] = vypocitana_odmena

        balík = _vypocitaj_kompletny_balík_sum(
            sluzba_kombi=sluzba_kombi,
            hodiny=form_hodiny,
            cas_cesta_h=form_cesta,
            kilometre=form_km,
            ubytovanie=form_ubyt,
            krajina_kod=kraj_kod,
            odmena_override=vypocitana_odmena,
            polozky_s_hodinami=polozky_s_hodinami,
        )
        celkova_suma_balika = balík["celkova_suma"]
        rozpis_sluzieb_txt = " + ".join(f"{naz} ({hd:g}h)" for naz, hd in polozky_s_hodinami)

        st.markdown(
            f"""
            <div class="etien-summary-bar">
                <div class="etien-summary-grid">
                    <span><strong>Služba ({rozpis_sluzieb_txt}):</strong> {peniaze(balík["suma_sluzba"], mena_kod)}</span>
                    <span><strong>Cesta:</strong> {peniaze(balík["suma_cesta"], mena_kod)}</span>
                    <span><strong>Km:</strong> {peniaze(balík["suma_km"], mena_kod)}</span>
                    <span><strong>Ubytovanie:</strong> {peniaze(balík["suma_ubytovanie"], mena_kod)}</span>
                    <span class="etien-summary-total">Spolu: {peniaze(celkova_suma_balika, mena_kod)}</span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        potvrdena_vynimka = bool(st.session_state.get("chk_potvrd_vynimku", False))
        ma_vyplneny_ciel = bool(str(form_miesto or "").strip())

        ekon = neuro.evaluate_schedule_and_economics(
            datum_str=cmd_datum.strftime("%Y-%m-%d"),
            sluzba_typ=_zakladna_sluzba_pre_cennik(sluzba_kombi),
            suma_eur=celkova_suma_balika,
            hodiny_sluzba=form_hodiny,
            hodiny_cesta=form_cesta,
            km=form_km,
            ubytovanie_eur=form_ubyt,
            krajina=kraj_kod,
            vynimka_potvrdena=potvrdena_vynimka,
            partner_nazov=form_miesto,
            mena_vstupu=mena_kod,
        )

        surove_vynimky = [str(v) for v in (ekon.get("vynimky") or []) if str(v).strip()]
        je_konkretna_supervizia = any(tok in str(sluzba_kombi).lower() for tok in ("(si)", "(ss)", "individuáln", "skupinov"))
        vynimky_filtrovane: list[str] = []
        for v_str in surove_vynimky:
            if je_konkretna_supervizia and "upresnite typ supervízie" in v_str.lower():
                continue
            vynimky_filtrovane.append(v_str)

        doplatok_val = _cislo(ekon.get("odporucany_doplatok"), 0.0)
        doplatok_txt = peniaze(doplatok_val, mena_kod)
        vynimky_ciste: list[str] = []
        for v_str in vynimky_filtrovane:
            if doplatok_val > 0 and ("odporúčaná úprava" in v_str.lower() or "doplatok" in v_str.lower()):
                v_str = re.sub(
                    r"(odporúčaná\s+úprava/doplatok:\s*)\+?[0-9\s.,]+\s*(?:€|EUR|Kč|CZK)",
                    rf"\1+{doplatok_txt}",
                    v_str,
                    flags=re.IGNORECASE,
                )
            vynimky_ciste.append(v_str)

        je_kriza_stav = bool(ekon.get("je_kriza"))
        ma_realnu_vynimku = bool(vynimky_ciste)
        if not ma_vyplneny_ciel and not je_kriza_stav:
            zobrazena_zona = ZONA_ORANZOVA
            zobrazeny_odznak = "🟠"
        elif je_kriza_stav or (ma_realnu_vynimku and not potvrdena_vynimka):
            zobrazena_zona = ZONA_CERVENA
            zobrazeny_odznak = "🔴"
        else:
            zobrazena_zona = str((ekon.get("semafor") or {}).get("zona") or ZONA_ZLTA)
            if zobrazena_zona == ZONA_CERVENA and not ma_realnu_vynimku:
                zobrazena_zona = ZONA_ZLTA
            zobrazeny_odznak = "🟢" if zobrazena_zona == "ZELENÁ" else ("🟠" if zobrazena_zona == ZONA_ORANZOVA else "🟡")

        zobraz_ekon_hlasenie = bool(
            ma_vyplneny_ciel and (ma_realnu_vynimku or je_kriza_stav or bool(ekon.get("vyzaduje_schvalenie")))
        )
        if zobraz_ekon_hlasenie:
            st.markdown(
                f"{zobrazeny_odznak} **Zóna: {zobrazena_zona}** — "
                f"**Čistý výnos:** {peniaze(ekon['cisty_vynos'], mena_kod)} | "
                f"**Priame náklady:** {peniaze(ekon['priame_naklady_spolu'], mena_kod)} | "
                f"**Reálny výnos:** {peniaze(ekon['realny_hod_vynos'], mena_kod)}/h"
            )

        spojenia = neuro.suggest_trip_bundling(cmd_datum.strftime("%Y-%m-%d"), form_miesto)
        if spojenia and ma_vyplneny_ciel:
            st.warning("🔗 **Spájanie výjazdov / kolízia:** " + " | ".join(spojenia))

        if bool(st.session_state.get(MISSING_TARGET_ATTEMPT_KEY, False)) and not ma_vyplneny_ciel:
            st.warning("🟠 Doplňte cieľ, partnera alebo región.")

        if ma_vyplneny_ciel and vynimky_ciste:
            prehraj_zvuk_vynimky(zvuk_vynimky)
            for v in vynimky_ciste:
                st.warning(f"⚠️ **Výnimka:** {v}")

        vyzaduje_schvalenie_efektivne = bool(ma_vyplneny_ciel and (ma_realnu_vynimku or ekon.get("vyzaduje_schvalenie")))
        potvrdena_vynimka_val = False
        if vyzaduje_schvalenie_efektivne and ma_realnu_vynimku:
            potvrdena_vynimka_val = st.checkbox(
                "Potvrdzujem túto výnimku (posledné slovo mám ja – Human-in-the-Loop)",
                value=potvrdena_vynimka,
                key="chk_potvrd_vynimku",
            )

        blokovane_bez_potvrdenia = bool(ma_vyplneny_ciel and ma_realnu_vynimku and not potvrdena_vynimka_val)

        if st.button("💾 Zapísať dopyt / výjazd", type="primary", use_container_width=True, key="btn_uloz_dopyt_mostik"):
            predstartove_chyby = _spusti_tichy_predstartovy_audit(
                ciel=form_miesto,
                sluzba_kombi=sluzba_kombi,
                hodiny=form_hodiny,
                cas_cesta_h=form_cesta,
                kilometre=form_km,
                ubytovanie=form_ubyt,
                celkova_suma=celkova_suma_balika,
                krajina_kod=kraj_kod,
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
                stav_zapisu = "SCHVÁLENÉ (VÝNIMKA)" if potvrdena_vynimka_val else "SCHVÁLENÉ"
                odmena_v_mene = round(max(0.0, float(celkova_suma_balika)), 2)
                ubyt_v_mene = round(max(0.0, float(form_ubyt)), 2)
                sluzba_na_zapis = _rozpoznaj_sluzbu_zo_skratky_alebo_textu(
                    str(sluzba_kombi or "").strip(), predvolena="Individuálna supervízia (SI)"
                )
                celkove_okno_h = round(max(0.0, _cislo(form_hodiny, 0.0)) + max(0.0, _cislo(form_cesta, 0.0)), 1)
                buffer_min = (
                    45
                    if (celkove_okno_h >= 6.0 or "ki" in str(sluzba_kombi).lower() or "kríz" in str(sluzba_kombi).lower())
                    else 30
                )
                ciel_cisty = str(form_miesto).strip()
                datum_akcie_str = cmd_datum.strftime("%Y-%m-%d")

                novy_id = vloz_dopyt(
                    {
                        "datum_vytvorenia": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "sluzby": sluzba_na_zapis,
                        "hodiny": float(form_hodiny),
                        "miesto": ciel_cisty,
                        "krajina": kraj_kod,
                        "datum_akcie": datum_akcie_str,
                        "stav": stav_zapisu,
                        "mena": mena_kod,
                        "celkova_suma": float(odmena_v_mene),
                        "km": float(form_km),
                        "poznamka": f"Rozpis: {rozpis_sluzieb_txt} | Cesta: {form_cesta:.1f}h | Buffer: {buffer_min}min | Ubytovanie: {ubyt_v_mene:.2f} {sym_kod}",
                    }
                )
                neuro.learn_partner_pattern(
                    partner=ciel_cisty,
                    krajina=kraj_kod,
                    sluzba=sluzba_na_zapis,
                    hodiny=float(form_hodiny),
                    km=float(form_km),
                    cas_cesta_h=float(form_cesta),
                    ubytovanie_eur=na_eur(float(ubyt_v_mene), mena_kod),
                    odmena=na_eur(float(odmena_v_mene), mena_kod),
                )
                if potvrdena_vynimka_val:
                    neuro.zapis_rozhodnutie_dirigenta(
                        "VYNIMKA_SCHVALENA",
                        {
                            "dopyt_id": novy_id,
                            "miesto": ciel_cisty,
                            "sluzba": sluzba_na_zapis,
                            "datum": datum_akcie_str,
                            "dovody": vynimky_ciste,
                        },
                    )
                st.session_state[MISSING_TARGET_ATTEMPT_KEY] = False
                st.session_state.pop(LAST_AUTO_PARTNER_INFO_KEY, None)
                osviez_dirigent_cache()
                st.toast(f"Záznam #{novy_id} bol uložený ({stav_zapisu}).")
                st.rerun()

elif "Štatistický & Psychohygienický Radar" in menu:
    st.header("🧬 Štatistický & Psychohygienický Radar")
    st.caption("Týždenná, mesačná, štvrťročná, polročná a ročná bilancia zaťaženia a výkonu.")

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
        st.caption("Zdroj: `Archív/dirigent_rozhodnutia.json`")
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

elif "Sondár" in menu:
    dopyty_modul.render()

elif "Dispečer" in menu:
    vyjazd_modul.render()

elif "Financmajster" in menu:
    fakturacia_modul.render()

elif "Google Kalendár" in menu:
    neuro.gcal_modul.render()
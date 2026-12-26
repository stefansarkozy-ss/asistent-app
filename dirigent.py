# ==========================================
# dirigent.py - ETIEN AI DIRIGENT SUPERSTAR ENGINE (2026)
# Autonómny riadiaci, analytický, prediktívny a dátový mozog praxe
# ==========================================

from __future__ import annotations

import importlib
import inspect
import json
import math
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from databaze import get_connection, init_all_tables, vloz_dopyt
from pravidla import (
    HODINOVE_SADZBY,
    KURZ_EUR_CZK,
    LEGISLATIVA,
    MAX_DENNY_LIMIT_HODIN,
    KONTROLA_MIN_HODINOVEHO_VYNOSU,
    MIN_HODINOVY_VYNOS_EUR,
    SADZBA_CAS_CESTY_EUR,
    ZONA_CERVENA,
    ZONA_ODZNAK,
    ZONA_ORANZOVA,
    ZONA_POPIS,
    ZONA_PORADIE,
    ZONA_ZLTA,
    _cislo,
    ako_datum,
    je_krizovy_text,
    kod_krajiny,
    navrhni_zretazenie_trasy,
    peniaze,
    rozpoznej_kontext_lokality,
    sadzba_za_hodinu,
    rozhodnutie_dna,
    vyhodnot_harmonogram,
    vyhodnot_zonu_semafora,
    vypocitaj_naklady,
    vypocitaj_spolocnu_ekonomiku,
    zostav_hlavicku_idoklady,
)
from validator import EtienAsistentValidator

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ARCHIVE_DIR = os.path.join(BASE_DIR, "Archív")
PARTNER_MEMORY_FILE = os.path.join(ARCHIVE_DIR, "partner_memory.json")
CONDUCTOR_LOG_FILE = os.path.join(ARCHIVE_DIR, "dirigent_rozhodnutia.json")

STAVY_DOPYTU: list[str] = [
    "NOVÝ",
    "ROZPRACOVANÉ",
    "VYJEDNÁVANIE",
    "SCHVÁLENÉ",
    "SCHVÁLENÉ (VÝNIMKA)",
    "FAKTUROVANÉ",
    "ZAMIETNUTÉ",
]


def _bezpecne_cislo(val: Any, default: float = 0.0) -> float:
    """Bezpečne pretypuje hodnotu na konečné float číslo bez NaN/inf."""
    try:
        if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
            return float(default)
        num = _cislo(val, default)
        if math.isnan(num) or math.isinf(num):
            return float(default)
        return float(num)
    except Exception:
        return float(default)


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


def na_eur(suma: Any, mena: str | None) -> float:
    val = _bezpecne_cislo(suma, 0.0)
    m = str(mena or "EUR").strip().upper()
    if m in {"CZK", "KČ", "KC"}:
        kurz = max(_bezpecne_cislo(KURZ_EUR_CZK, 25.0), 1.0)
        return round(val / kurz, 2)
    return round(val, 2)


def z_eur(suma_eur: Any, cielova_mena: str | None) -> float:
    val = _bezpecne_cislo(suma_eur, 0.0)
    m = str(cielova_mena or "EUR").strip().upper()
    if m in {"CZK", "KČ", "KC"}:
        kurz = max(_bezpecne_cislo(KURZ_EUR_CZK, 25.0), 1.0)
        return round(val * kurz, 2)
    return round(val, 2)


def _normalizuj_jednu_sluzbu(cast: str, predvolena: str = "Individuálna supervízia (SI)") -> str:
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


def _rozloz_kombinaciu_sluzieb(sluzba_typ: str) -> list[str]:
    text = str(sluzba_typ or "").strip()
    if not text:
        return ["Individuálna supervízia (SI)"]
    if "+" in text:
        casti = [_normalizuj_jednu_sluzbu(c, predvolena="") for c in text.split("+")]
        ciste = [c for c in casti if c]
        return ciste if ciste else [text]
    return [_normalizuj_jednu_sluzbu(text)]


def _hlavna_kategoria_cennika(sluzba_nazov: str) -> str:
    low = str(sluzba_nazov or "").strip().lower()
    tokeny = set(re.findall(r"[a-z0-9]+", low))
    if "ki" in tokeny or "kríz" in low or "kriz" in low or "interv" in low:
        return "Krízová intervencia"
    if "v" in tokeny or "vzdel" in low or "kurz" in low or "škol" in low or "skol" in low:
        return "Vzdelávanie / Kurz"
    if "k" in tokeny or "konzult" in low or "kouč" in low or "kouc" in low or "porad" in low:
        return "Konzultácia v teréne"
    if "iné" in tokeny or "ine" in tokeny:
        return "Iné"
    return "Supervízia"


def _vypocitaj_odporucany_doplatok(
    suma_v_mene: float,
    priame_naklady_v_mene: float,
    hodiny_sluzba: float,
    hodiny_cesta: float,
    min_hod_vynos: float,
    sadzba_cesta_v_mene: float,
) -> float:
    """Jednotný výpočet doplatku na dosiahnutie cieľového hodinového výnosu."""
    celkove_hodiny = max(0.0, float(hodiny_sluzba))
    if celkove_hodiny <= 0.0:
        return 0.0
    hodnota_cesty = max(0.0, float(hodiny_cesta)) * max(0.0, float(sadzba_cesta_v_mene))
    cisty_vynos = float(suma_v_mene) - float(priame_naklady_v_mene)
    efektivny_vynos = cisty_vynos - hodnota_cesty
    cielovy_vynos = celkove_hodiny * max(0.0, float(min_hod_vynos))
    return round(max(0.0, cielovy_vynos - efektivny_vynos), 2)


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
    Super-hviezda medzi dirigentmi pre Etien AI:
    - Riadi tok dát, odhaľuje anomálie a optimalizuje vyťaženie.
    - Rešpektuje PO/PIA Home Office, UT-ŠT hlavný pracovný čas (min 4h, max 10h, ideál 5-8h)
      a víkendy vyhradené len pre vzdelávanie alebo supervíziu.
    - Podporuje skratky (SS, SI, KI, V, K, Iné), kombinácie cez '+' a cenníky SR/ČR.
    - Oceňuje čas na ceste, počíta dekompresný buffer, započítava ubytovanie,
      navrhuje spájanie výjazdov a učí sa profil partnera.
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
        self.last_io_error: str = ""
        self.validator = EtienAsistentValidator()
        # Skryté moduly sa nenačítavajú pri štarte, aby nespúšťali tiché zápisy.
        self.vstup_brana = None
        self.vstup_brana_err = ""
        self.gcal_modul = None
        self.gcal_modul_err = ""
        self.gcal_write_enabled = False
        self.gcal_dry_run = True
        self.gcal_schvalene_clovekom = False
        self.partner_memory = self._nacitaj_partner_pamet()

    def obnov_bezpecny_gcal_rezim(self) -> dict[str, bool]:
        """Predvolený bezpečný režim: DRY-RUN, bez schválenia a bez zápisu."""
        self.gcal_write_enabled = False
        self.gcal_dry_run = True
        self.gcal_schvalene_clovekom = False
        return {
            "gcal_write_enabled": False,
            "dry_run": True,
            "schvalene_clovekom": False,
        }

    def povol_gcal_zapis_jednorazovo(self) -> dict[str, bool]:
        """Jednorazové povolenie zápisu. Ďalší beh musí znova začať v DRY-RUN."""
        self.gcal_write_enabled = True
        self.gcal_dry_run = False
        self.gcal_schvalene_clovekom = True
        return {
            "gcal_write_enabled": True,
            "dry_run": False,
            "schvalene_clovekom": True,
        }

    def gcal_zapis_je_povoleny(self) -> bool:
        return (
            self.gcal_write_enabled is True
            and self.gcal_dry_run is False
            and self.gcal_schvalene_clovekom is True
        )

    @staticmethod
    def _platne_id(val: Any) -> int | None:
        if val is None or isinstance(val, bool):
            return None
        try:
            if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
                return None
            iv = int(float(str(val).strip()))
            return iv if iv > 0 else None
        except Exception:
            return None

    @staticmethod
    def _text_zaznamu_dopytu(r: Any) -> str:
        casti: list[str] = []
        for kluc in ("stav", "poznamka", "zdrojovy_text", "text", "predmet", "sluzby", "miesto"):
            try:
                hodnota = r.get(kluc) if hasattr(r, "get") else None
            except Exception:
                hodnota = None
            if hodnota is not None:
                casti.append(str(hodnota))
        return " ".join(casti)

    def _je_dry_run_alebo_rozpracovany(self, r: Any) -> bool:
        """Rozpracovaný, testovací alebo DRY-RUN návrh nie je reálne schválený výjazd."""
        stav = str((r.get("stav") if hasattr(r, "get") else "") or "").upper()
        if any(znacka in stav for znacka in ("DRY", "DRAFT", "NÁVRH", "NAVRH", "TEST", "SIMUL", "ROZPRAC", "HOLD")):
            return True
        text = self._text_zaznamu_dopytu(r).upper()
        znacky = (
            "DRY-RUN",
            "DRY_RUN",
            "DRY RUN",
            "SIMULÁCIA",
            "SIMULACIA",
            "ŠABLÓNA",
            "SABLONA",
            "[TEST]",
            "TESTOVAC",
            "LIVE_DRY_RUN",
        )
        return any(znacka in text for znacka in znacky)

    def _je_realne_schvaleny_vyjazd(self, r: Any) -> bool:
        stav = str((r.get("stav") if hasattr(r, "get") else "") or "").upper()
        if "SCHVÁLEN" not in stav and "SCHVALEN" not in stav:
            return False
        return not self._je_dry_run_alebo_rozpracovany(r)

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

        zaznam = {
            "cas": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "typ": typ_udalosti,
            "detail": detail,
        }
        zaznamy.append(zaznam)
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
                    res.setdefault("system_healthy", True)
                    return res
            except Exception as e:
                return {"system_healthy": False, "system_warnings": [f"Chyba auditu validátora: {e}"]}
        return {"system_healthy": True, "system_warnings": []}

    def learn_partner_pattern(
        self,
        partner: str,
        krajina: str = "SR",
        sluzba: str = "Individuálna supervízia (SI)",
        hodiny: float = 6.0,
        km: float = 0.0,
        cas_cesta_h: float = 0.0,
        ubytovanie_eur: float = 0.0,
        odmena: float = 330.0,
    ) -> None:
        """Učí sa preferovaný profil partnera (trasa, služba, hodiny, ubytovanie, odmena)."""
        kluc = str(partner or "").strip()
        if not kluc:
            return
        kraj_kod = kod_krajiny(krajina or kluc)
        sluzba_norm = " + ".join(_rozloz_kombinaciu_sluzieb(sluzba))
        hod_val = max(0.0, _bezpecne_cislo(hodiny, 6.0))
        km_val = max(0.0, _bezpecne_cislo(km, 0.0))
        cesta_val = max(0.0, _bezpecne_cislo(cas_cesta_h, 0.0))
        ubyt_val = max(0.0, _bezpecne_cislo(ubytovanie_eur, 0.0))
        odm_val = max(0.0, _bezpecne_cislo(odmena, 0.0))

        profil = self.partner_memory.get(
            kluc,
            {
                "pocet": 0,
                "krajina": kraj_kod,
                "sluzba": sluzba_norm,
                "avg_hodiny": hod_val,
                "avg_km": km_val,
                "avg_cas_cesta_h": cesta_val,
                "avg_ubytovanie_eur": ubyt_val,
                "avg_odmena": odm_val,
                "historia": [],
            },
        )
        n = int(_bezpecne_cislo(profil.get("pocet"), 0))
        profil["pocet"] = n + 1
        profil["krajina"] = kraj_kod
        profil["sluzba"] = sluzba_norm
        profil["avg_hodiny"] = round(((_bezpecne_cislo(profil.get("avg_hodiny"), hod_val) * n) + hod_val) / (n + 1), 1)
        profil["avg_km"] = round(((_bezpecne_cislo(profil.get("avg_km"), km_val) * n) + km_val) / (n + 1), 1)
        profil["avg_cas_cesta_h"] = round(
            ((_bezpecne_cislo(profil.get("avg_cas_cesta_h"), cesta_val) * n) + cesta_val) / (n + 1), 1
        )
        profil["avg_ubytovanie_eur"] = round(
            ((_bezpecne_cislo(profil.get("avg_ubytovanie_eur"), ubyt_val) * n) + ubyt_val) / (n + 1), 2
        )
        profil["avg_odmena"] = round(((_bezpecne_cislo(profil.get("avg_odmena"), odm_val) * n) + odm_val) / (n + 1), 2)

        hist = list(profil.get("historia") or [])
        hist.append(
            {
                "datum": datetime.now().strftime("%Y-%m-%d"),
                "krajina": kraj_kod,
                "sluzba": sluzba_norm,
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
                sig = inspect.signature(self.validator.ucis_sa_z_interakcie)
                if len(sig.parameters) >= 5:
                    self.validator.ucis_sa_z_interakcie(kluc, kluc, sluzba_norm, hod_val, kraj_kod)
            except Exception as e:
                self.last_io_error = f"Chyba zápisu učenia do validátora: {type(e).__name__}: {e}"

    def recommend_for_partner(self, partner_text: str) -> dict | None:
        """Navrhne službu, trasu, hodiny a náklady na základe pravidiel, pamäte partnera alebo histórie."""
        q = str(partner_text or "").strip().lower()
        if not q:
            return None

        kontext_lok = rozpoznej_kontext_lokality(partner_text)
        rozpoznana_sluzba_z_dotazu = " + ".join(_rozloz_kombinaciu_sluzieb(partner_text)) if any(
            k in q for k in ("ss", "si", "ki", "superv", "kríz", "kriz", "kurz", "vzdel", "konzult", "+")
        ) else ""

        for nazov, profil in self.partner_memory.items():
            if not isinstance(profil, dict):
                continue
            low_n = str(nazov or "").lower()
            if low_n and (q in low_n or low_n in q):
                kraj = kod_krajiny(profil.get("krajina") or kontext_lok.get("krajina") or "SR")
                sluzba_v = rozpoznana_sluzba_z_dotazu or str(profil.get("sluzba") or "Individuálna supervízia (SI)")
                hod_v = _bezpecne_cislo(profil.get("avg_hodiny"), 6.0)
                km_v = _bezpecne_cislo(profil.get("avg_km"), kontext_lok.get("km_tam", 0.0))
                kat_cennik = _hlavna_kategoria_cennika(sluzba_v)
                nakl = vypocitaj_naklady(kraj, kat_cennik, hod_v, km_v, spatocna=False)
                cennikova_odmena = round(hod_v * sadzba_za_hodinu(kat_cennik, kraj), 2)
                odm_v = _bezpecne_cislo(profil.get("avg_odmena"), cennikova_odmena)
                return {
                    "partner": nazov,
                    "zdroj": f"Naučený profil partnera ({int(_bezpecne_cislo(profil.get('pocet'), 1))}×)",
                    "krajina": kraj,
                    "mena": LEGISLATIVA[kraj]["mena"],
                    "sluzba": sluzba_v,
                    "hodiny": hod_v,
                    "km": km_v,
                    "cas_cesta_h": _bezpecne_cislo(profil.get("avg_cas_cesta_h"), round(nakl.get("hodiny_cesty", 1.5), 1)),
                    "ubytovanie_eur": _bezpecne_cislo(profil.get("avg_ubytovanie_eur"), 0.0),
                    "odmena": odm_v if odm_v > 0 else cennikova_odmena,
                }

        try:
            with db_spojenie() as conn:
                df = pd.read_sql(
                    "SELECT miesto, krajina, sluzby, hodiny, celkova_suma, km FROM dopyty WHERE LOWER(COALESCE(miesto, '')) LIKE ? ORDER BY id DESC LIMIT 5",
                    conn,
                    params=(f"%{q}%",),
                )
            if not df.empty:
                r0 = df.iloc[0]
                kraj = kod_krajiny(r0.get("krajina") or kontext_lok.get("krajina") or "SR")
                sluzba_v = rozpoznana_sluzba_z_dotazu or str(r0.get("sluzby") or "Individuálna supervízia (SI)")
                hod_v = _bezpecne_cislo(r0.get("hodiny"), 6.0)
                km_v = _bezpecne_cislo(r0.get("km"), kontext_lok.get("km_tam", 0.0))
                kat_cennik = _hlavna_kategoria_cennika(sluzba_v)
                nakl = vypocitaj_naklady(kraj, kat_cennik, hod_v, km_v, spatocna=False)
                cennikova_odmena = round(hod_v * sadzba_za_hodinu(kat_cennik, kraj), 2)
                odm_v = _bezpecne_cislo(r0.get("celkova_suma"), cennikova_odmena)
                return {
                    "partner": str(r0.get("miesto") or partner_text).strip(),
                    "zdroj": "Historický záznam z databázy",
                    "krajina": kraj,
                    "mena": LEGISLATIVA[kraj]["mena"],
                    "sluzba": sluzba_v,
                    "hodiny": hod_v,
                    "km": km_v,
                    "cas_cesta_h": round(_bezpecne_cislo(nakl.get("hodiny_cesty"), 1.5), 1),
                    "ubytovanie_eur": 0.0,
                    "odmena": odm_v if odm_v > 0 else cennikova_odmena,
                }
        except Exception:
            pass

        if _bezpecne_cislo(kontext_lok.get("km_tam"), 0.0) > 0 or kontext_lok.get("ico"):
            kraj = kod_krajiny(kontext_lok.get("krajina") or "SR")
            sluzba_v = rozpoznana_sluzba_z_dotazu or "Individuálna supervízia (SI)"
            km_v = float(kontext_lok.get("km_tam") or 0.0)
            kat_cennik = _hlavna_kategoria_cennika(sluzba_v)
            nakl = vypocitaj_naklady(kraj, kat_cennik, 6.0, km_v, spatocna=False)
            cennikova_odmena = round(6.0 * sadzba_za_hodinu(kat_cennik, kraj), 2)
            return {
                "partner": str(kontext_lok.get("lokalita") or partner_text).strip(),
                "zdroj": "Centrálny register lokalít / partnerov (pravidla.py)",
                "krajina": kraj,
                "mena": LEGISLATIVA[kraj]["mena"],
                "sluzba": sluzba_v,
                "hodiny": 6.0,
                "km": km_v,
                "cas_cesta_h": round(_bezpecne_cislo(nakl.get("hodiny_cesty"), 1.5), 1),
                "ubytovanie_eur": 0.0,
                "odmena": cennikova_odmena,
            }

        return None

    def suggest_trip_bundling(self, datum_str: str, nove_miesto: str) -> list[str]:
        """Navrhne spájanie výjazdov a prepojenie služieb v ten istý deň alebo týždeň."""
        navrhy: list[str] = []
        dalsie_miesta: list[str] = [str(nove_miesto or "").strip()] if str(nove_miesto or "").strip() else []
        dt_target = ako_datum(datum_str) or datetime.now().date()

        try:
            with db_spojenie() as conn:
                w_start = (dt_target - timedelta(days=dt_target.weekday())).strftime("%Y-%m-%d")
                w_end = (dt_target + timedelta(days=6 - dt_target.weekday())).strftime("%Y-%m-%d")

                df = pd.read_sql(
                    "SELECT datum_akcie, miesto, sluzby, hodiny FROM dopyty WHERE datum_akcie BETWEEN ? AND ? AND UPPER(COALESCE(stav, '')) NOT LIKE '%ZAMIETN%'",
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
                            f"Lokálna DB (dopyty): v rovnaký deň ({dt_target}) už máte položku ({', '.join(sorted(set(miesta_den)))}) – zvážte spojenie ciest a prepojenie služieb v jednej trase."
                        )
                n_low = (nove_miesto or "").strip().lower()
                for _, r in df.iterrows():
                    m_hist = str(r.get("miesto") or "").strip()
                    m_low = m_hist.lower()
                    if m_low and n_low and len(m_low) >= 4 and len(n_low) >= 4 and (m_low[:5] in n_low or n_low[:5] in m_low):
                        dalsie_miesta.append(m_hist)
                        navrhy.append(
                            f"Lokálna DB (dopyty): v rovnakom týždni je už naplánovaný smer `{m_hist}` ({r.get('datum_akcie')}) – oplatí sa spojiť výjazdy a znížiť prejazdy/ubytovanie."
                        )
        except Exception:
            pass

        zretaz = navrhni_zretazenie_trasy(dalsie_miesta)
        if zretaz.get("da_sa_zretazit") and zretaz.get("poznamka"):
            navrhy.append(str(zretaz["poznamka"]))

        return list(dict.fromkeys(navrhy))

    def self_heal_and_optimize(self) -> dict:
        """Samooprava je vypnutá: live DB sa bez ručnej kontroly nemení."""
        return {
            "invoices_fixed": 0,
            "null_ids_repaired": 0,
            "status": "VYPNUTE",
            "dovod": "Samooprava je vypnutá. Live DB sa bez kontroly nemení.",
        }
        fixes_report: dict[str, Any] = {"invoices_fixed": 0, "null_ids_repaired": 0, "status": "OPTIMAL"}
        try:
            repaired_cnt = self.repair_null_ids_db()
            fixes_report["null_ids_repaired"] = repaired_cnt

            with db_spojenie() as conn:
                cursor = conn.cursor()
                cursor.execute("UPDATE dopyty SET stav = 'NOVÝ' WHERE stav IS NULL OR TRIM(stav) = ''")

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
                    if not self._je_realne_schvaleny_vyjazd(r):
                        continue
                    d_id = self._platne_id(r.get("id"))
                    kraj = kod_krajiny(r.get("krajina") or r.get("mena") or r.get("miesto"))
                    hlav = zostav_hlavicku_idoklady(kraj)
                    mena = r.get("mena") if r.get("mena") else hlav["mena"]
                    entita = hlav["entita"]
                    odberatel = str(r.get("miesto") or "").strip() or "Klient"
                    suma = _bezpecne_cislo(r.get("celkova_suma"), 0.0)
                    hodiny_v = _bezpecne_cislo(r.get("hodiny"), 6.0)
                    sluzba_t = str(r.get("sluzby") or "").strip() or "Supervízia"
                    datum_akcie_v = (
                        str(r.get("datum_akcie"))[:10] if r.get("datum_akcie") else datetime.now().strftime("%Y-%m-%d")
                    )
                    km_v = _bezpecne_cislo(r.get("km"), 0.0)
                    poznamka_v = str(r.get("poznamka") or "").strip() or "Zosynchronizované Etien AI."

                    if d_id is not None:
                        existing_f = cursor.execute(
                            "SELECT id FROM vnutorne_faktury WHERE dopyt_id = ? LIMIT 1",
                            (d_id,),
                        ).fetchone()
                        if existing_f:
                            continue

                    popis = f"• {sluzba_t} ({datum_akcie_v}): {hodiny_v:g} hod."
                    payload = json.dumps(
                        {
                            "DopytId": d_id,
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
                            d_id,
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
        try:
            with db_spojenie() as conn:
                df = pd.read_sql(
                    """
                    SELECT hodiny, celkova_suma, mena, km
                    FROM dopyty
                    WHERE datum_akcie BETWEEN ? AND ?
                      AND UPPER(COALESCE(stav, '')) NOT LIKE '%ZAMIETN%'
                    """,
                    conn,
                    params=(start_date_str, end_date_str),
                )
            if not df.empty:
                stats["hodiny"] = round(float(pd.to_numeric(df["hodiny"], errors="coerce").fillna(0.0).sum()), 1)
                stats["sluzby"] = int(df.shape[0])
                stats["km"] = round(float(pd.to_numeric(df["km"], errors="coerce").fillna(0.0).sum()), 1)
                s_num = pd.to_numeric(df["celkova_suma"], errors="coerce").fillna(0.0)
                m_up = df["mena"].astype(str).str.upper()
                stats["eur"] = round(float(s_num[m_up == "EUR"].sum()), 2)
                stats["czk"] = round(float(s_num[m_up.isin(["CZK", "KČ", "KC"])].sum()), 2)
                stats["spolu_eur"] = round(stats["eur"] + na_eur(stats["czk"], "CZK"), 2)
        except Exception:
            pass
        return stats

    def comprehensive_psychohygiene_audit(self) -> dict:
        report: dict[str, Any] = {}
        try:
            today = datetime.now().date()
            w_start = (today - timedelta(days=today.weekday())).strftime("%Y-%m-%d")
            w_end = (today + timedelta(days=6 - today.weekday())).strftime("%Y-%m-%d")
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
        try:
            with db_spojenie() as conn:
                missing = pd.read_sql(
                    """
                    SELECT d.*
                    FROM dopyty d
                    LEFT JOIN vnutorne_faktury f ON d.id = f.dopyt_id
                    WHERE (UPPER(COALESCE(d.stav, '')) LIKE '%SCHVÁLENÉ%' OR UPPER(COALESCE(d.stav, '')) LIKE '%SCHVALENE%')
                      AND f.id IS NULL
                    """,
                    conn,
                )
            for idx, r in missing.iterrows():
                d_id = self._platne_id(r.get("id"))
                oznacenie = f"#{d_id}" if d_id is not None else f"(bez ID #{int(idx) + 1})"
                miesto_txt = str(r.get("miesto") or "").strip() or "Klient"
                datum_txt = str(r.get("datum_akcie") or "").strip() or "neznámy dátum"
                if self._je_realne_schvaleny_vyjazd(r):
                    anomalies.append(
                        {
                            "typ": "CHÝBAJÚCA FAKTURÁCIA",
                            "blokuje": True,
                            "popis": (
                                f"Reálne schválený výjazd {oznacenie} ({miesto_txt}) zo dňa {datum_txt} "
                                "nemá fakturačný podklad."
                            ),
                        }
                    )
                else:
                    anomalies.append(
                        {
                            "typ": "DIAGNOSTIKA DRY-RUN",
                            "blokuje": False,
                            "popis": (
                                f"Návrh {oznacenie} ({miesto_txt}) zo dňa {datum_txt} je rozpracovaný "
                                "alebo testovací v DRY-RUN, preto sa neberie ako chýbajúci podklad reálneho výjazdu."
                            ),
                        }
                    )
        except Exception:
            pass
        return anomalies

    def predict_needs(self) -> list:
        predictions: list[dict[str, Any]] = []
        seen_partners: set[str] = set()
        try:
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
                        partner_n = str(row.get("miesto") or "").strip()
                        seen_partners.add(partner_n.lower())
                        predictions.append(
                            {
                                "partner": partner_n,
                                "dni": d_diff,
                                "hodiny": round(_bezpecne_cislo(row.get("h"), 6.0), 1),
                                "vynos": round(_bezpecne_cislo(row.get("s"), 300.0), 2),
                                "mena": row.get("mena") or "EUR",
                            }
                        )
        except Exception:
            pass

        for nazov, profil in self.partner_memory.items():
            if not isinstance(profil, dict):
                continue
            p_clean = str(nazov or "").strip()
            if p_clean and p_clean.lower() not in seen_partners:
                kraj = kod_krajiny(profil.get("krajina") or p_clean)
                predictions.append(
                    {
                        "partner": p_clean,
                        "pocet": int(_bezpecne_cislo(profil.get("pocet"), 1)),
                        "krajina": kraj,
                        "hodiny": round(_bezpecne_cislo(profil.get("avg_hodiny"), 6.0), 1),
                        "vynos": round(_bezpecne_cislo(profil.get("avg_odmena"), 330.0), 2),
                        "mena": LEGISLATIVA[kraj]["mena"],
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
        min_hod_vynos: float = MIN_HODINOVY_VYNOS_EUR,
        sadzba_cesta_eur: float = SADZBA_CAS_CESTY_EUR,
        krajina: str = "SR",
        vynimka_potvrdena: bool = False,
        partner_nazov: str = "",
        mena_vstupu: str | None = None,
    ) -> dict:
        """
        Vyhodnotí režim dňa, pravidlá z pravidla.py, ocenenie času na ceste,
        priame náklady (km + ubytovanie), kombinácie služieb (+), buffer, semafor a výnimky.
        """
        dt_val = ako_datum(datum_str) or datetime.now().date()
        den_tyzdna = dt_val.weekday()
        kraj_kod = kod_krajiny(krajina or partner_nazov or sluzba_typ)
        info_kraj = LEGISLATIVA.get(kraj_kod, LEGISLATIVA["SR"])
        mena_vystupu = info_kraj["mena"]

        je_home_office = den_tyzdna in self.HOME_OFFICE_DNI
        je_hlavny_den = den_tyzdna in self.HLAVNE_DNI
        je_vikend = den_tyzdna in self.VIKEND_DNI

        km_val = max(0.0, _bezpecne_cislo(km, 0.0))
        hod_sl = max(0.0, _bezpecne_cislo(hodiny_sluzba, 0.0))
        hod_cs = max(0.0, _bezpecne_cislo(hodiny_cesta, 0.0))

        sluzby_zoznam = _rozloz_kombinaciu_sluzieb(sluzba_typ)
        je_kombinacia = len(sluzby_zoznam) > 1
        kategorie_cennika = [_hlavna_kategoria_cennika(s) for s in sluzby_zoznam]
        hlavna_sluzba = max(
            kategorie_cennika,
            key=lambda kat: sadzba_za_hodinu(kat, kraj_kod),
        )

        vstup_mena = mena_vstupu or mena_vystupu
        suma_v_mene = z_eur(na_eur(max(0.0, _bezpecne_cislo(suma_eur, 0.0)), vstup_mena), mena_vystupu)
        ubyt_v_mene = z_eur(na_eur(max(0.0, _bezpecne_cislo(ubytovanie_eur, 0.0)), vstup_mena), mena_vystupu)

        naklady_pravidla = vypocitaj_naklady(
            krajina=kraj_kod,
            sluzba=hlavna_sluzba,
            hodiny_sluzby=hod_sl,
            km_tam=km_val,
            spatocna=False,
        )
        nahrada_km = _bezpecne_cislo(info_kraj.get("nahrada_za_km"), 0.313)
        sadzba_cesta_eur_norm = na_eur(
            _bezpecne_cislo(sadzba_cesta_eur, _bezpecne_cislo(info_kraj.get("sadzba_cesta_hod"), SADZBA_CAS_CESTY_EUR)),
            "EUR",
        )
        sadzba_cesta_v_mene = z_eur(sadzba_cesta_eur_norm, mena_vystupu)

        min_vynos_v_mene = z_eur(
            na_eur(_bezpecne_cislo(min_hod_vynos, MIN_HODINOVY_VYNOS_EUR), "EUR"),
            mena_vystupu,
        )

        ekonomika = vypocitaj_spolocnu_ekonomiku(
            krajina=kraj_kod,
            suma_sluzby=suma_v_mene,
            hodiny_sluzby=hod_sl,
            hodiny_cesty=hod_cs,
            kilometre_spolu=km_val,
            ubytovanie=ubyt_v_mene,
            palivovy_rezim=True,
        )
        naklady_km = float(ekonomika["naklad_km"])
        hodnota_casu_cesta = float(ekonomika["hodnota_casu_cesta"])
        priame_naklady_spolu = float(ekonomika["priame_naklady_spolu"])
        cisty_vynos = float(ekonomika["cisty_vynos"])
        celkove_hodiny = float(ekonomika["menovatel_hodin"])
        realny_hod_vynos = float(ekonomika["realny_hod_vynos"])
        if KONTROLA_MIN_HODINOVEHO_VYNOSU:
            odporucany_doplatok = _vypocitaj_odporucany_doplatok(
                suma_v_mene=suma_v_mene,
                priame_naklady_v_mene=priame_naklady_spolu,
                hodiny_sluzba=hod_sl,
                hodiny_cesta=hod_cs,
                min_hod_vynos=min_vynos_v_mene,
                sadzba_cesta_v_mene=sadzba_cesta_v_mene,
            )
        else:
            odporucany_doplatok = 0.0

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
                rozhodnutie_dna(dt_val)["vyzaduje_schvalenie"] and not val_audit.get("vynimka_potvrdena")
            )
            chybajuce = list(val_audit.get("chybajuce_udaje") or [])
        else:
            harm = vyhodnot_harmonogram(dt_val, hod_sl, sluzba_typ, km_tam=km_val)
            for v in harm.get("varovania") or []:
                if str(v) not in vynimky:
                    vynimky.append(str(v))

            if den_tyzdna == 0 and (km_val > 0 or ubyt_v_mene > 0):
                msg_ho = "Pondelok: presun alebo ubytovanie je informácia. Deň, čas ani práca zápis neblokujú."
                if msg_ho not in vynimky:
                    vynimky.append(msg_ho)
            elif den_tyzdna >= 4:
                msg_ho = "Pi–Ne: čas, rozsah, trasa a práca sú informačný radar. Zápis čaká na schválenie."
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
            if (
                KONTROLA_MIN_HODINOVEHO_VYNOSU
                and suma_v_mene > 0
                and celkove_hodiny > 0
                and realny_hod_vynos < min_vynos_v_mene
            ):
                msg_vyn = (
                    f"Reálny hodinový výnos ({peniaze(realny_hod_vynos, mena_vystupu)}/h) je pod cieľovou hranicou "
                    f"{peniaze(min_vynos_v_mene, mena_vystupu)}/h – odporúčaná úprava/doplatok: +{peniaze(odporucany_doplatok, mena_vystupu)}."
                )
                if msg_vyn not in vynimky:
                    vynimky.append(msg_vyn)

            je_kriza = je_krizovy_text(f"{partner_nazov} {sluzba_typ}")
            chybajuce = [] if str(partner_nazov or "").strip() else ["cieľ / partner / región"]
            vyzaduje_schvalenie = bool(rozhodnutie_dna(dt_val)["vyzaduje_schvalenie"] and not vynimka_potvrdena)
            semafor = vyhodnot_zonu_semafora(
                chybajuce_udaje=chybajuce,
                je_kriza=je_kriza and not bool(vynimka_potvrdena),
                vyzaduje_vynimku=vyzaduje_schvalenie,
                vynimka_potvrdena=bool(vynimka_potvrdena),
                komplet_spracovane=not chybajuce and not vyzaduje_schvalenie,
            )

        je_kriza_stav = bool(je_krizovy_text(f"{partner_nazov} {sluzba_typ}"))
        ma_partnera = bool(str(partner_nazov or "").strip())
        if not ma_partnera and not je_kriza_stav:
            semafor = {
                **semafor,
                "zona": ZONA_ORANZOVA,
                "odznak": ZONA_ODZNAK.get(ZONA_ORANZOVA, "🟠"),
            }
        elif semafor.get("zona") == ZONA_CERVENA and not vynimky and not je_kriza_stav:
            semafor = {
                **semafor,
                "zona": ZONA_ZLTA,
                "odznak": ZONA_ODZNAK.get(ZONA_ZLTA, "🟡"),
            }

        celkove_okno_h = round(hod_sl + hod_cs, 1)
        buffer_min = (
            45
            if (
                celkove_okno_h >= 6.0
                or je_kombinacia
                or any(k in str(sluzba_typ).lower() for k in ("ki", "kríz", "kriz", "interv"))
            )
            else 30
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
            "je_kombinacia": je_kombinacia,
            "sluzby_zoznam": sluzby_zoznam,
            "buffer_min": buffer_min,
            "celkove_okno_h": celkove_okno_h,
            "semafor": semafor,
            "vynimky": vynimky,
            "vyzaduje_schvalenie": vyzaduje_schvalenie,
            "chybajuce_udaje": chybajuce,
        }

    def _je_sprava_uz_v_dopytoch(self, msg_id: str, obsah: str) -> bool:
        try:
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
        except Exception:
            pass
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
            from moduly.citlivost_modul import priprav_text_na_spracovanie

            kontrola = priprav_text_na_spracovanie(f"{odosielatel}\n{obsah}")
            if not kontrola.get("povolene"):
                preskocenych += 1
                self.last_io_error = str(kontrola.get("dovod") or "Citlivý obsah vyžaduje ručné spracovanie mimo AI.")
                continue
            obsah = str(priprav_text_na_spracovanie(obsah).get("text") or obsah)
            odosielatel = str(priprav_text_na_spracovanie(odosielatel).get("text") or odosielatel)
            if self._je_sprava_uz_v_dopytoch(msg_id, obsah):
                preskocenych += 1
                continue

            try:
                nove_id = self.save_message_to_db(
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
                if int(nove_id or 0) > 0:
                    ulozenych += 1
                else:
                    preskocenych += 1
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
        from moduly.citlivost_modul import priprav_text_na_spracovanie

        kontrola = priprav_text_na_spracovanie(f"{odosielatel}\n{text_spravy}\n{sluzby}")
        if not kontrola.get("povolene"):
            self.last_io_error = str(kontrola.get("dovod") or "Citlivý obsah vyžaduje ručné spracovanie mimo AI.")
            return 0
        text_spravy = str(priprav_text_na_spracovanie(text_spravy).get("text") or "")
        odosielatel = str(priprav_text_na_spracovanie(odosielatel).get("text") or odosielatel)[:120]
        sluzby = str(priprav_text_na_spracovanie(sluzby).get("text") or sluzby)
        kontext = rozpoznej_kontext_lokality(f"{odosielatel} | {text_spravy}")
        krajina = kod_krajiny(kontext.get("krajina") or "SR")
        mena = LEGISLATIVA[krajina]["mena"]
        km_tam = float(kontext.get("km_tam") or 0.0)
        hod_val = max(0.0, _bezpecne_cislo(hodiny, 6.0))
        kat_cennik = _hlavna_kategoria_cennika(sluzby)
        nakl = vypocitaj_naklady(krajina, kat_cennik, hod_val, km_tam, spatocna=False)
        celkova_suma = (
            _bezpecne_cislo(nakl.get("celkom"), 0.0)
            if _bezpecne_cislo(nakl.get("celkom"), 0.0) > 0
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
        try:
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
        except Exception:
            return pd.DataFrame()

    def nacitaj_dopyt_podla_id(self, dopyt_id: int) -> dict[str, Any]:
        if dopyt_id is None or int(dopyt_id) <= 0:
            return {}
        try:
            with db_spojenie() as conn:
                df = pd.read_sql(
                    "SELECT id, datum_vytvorenia, sluzby, hodiny, miesto, krajina, datum_akcie, stav, mena, celkova_suma, km, poznamka FROM dopyty WHERE id = ? LIMIT 1",
                    conn,
                    params=(int(dopyt_id),),
                )
                if not df.empty:
                    return df.iloc[0].to_dict()
        except Exception:
            pass
        return {}

    def nacitaj_prehladove_metriky(self) -> dict[str, Any]:
        pocet_vsetky = 0
        pocet_schvalene = 0
        obrat_sr = 0.0
        obrat_cr = 0.0
        try:
            with db_spojenie() as conn:
                df_m = pd.read_sql("SELECT stav, mena, celkova_suma FROM dopyty", conn)
            if not df_m.empty:
                pocet_vsetky = int(df_m.shape[0])
                pocet_schvalene = int(df_m["stav"].apply(je_schvaleny_stav).sum())
                s_num = pd.to_numeric(df_m["celkova_suma"], errors="coerce").fillna(0.0)
                m_up = df_m["mena"].astype(str).str.upper()
                obrat_sr = round(float(s_num[m_up == "EUR"].sum()), 2)
                obrat_cr = round(float(s_num[m_up.isin(["CZK", "KČ", "KC"])].sum()), 2)
        except Exception:
            pass
        return {
            "pocet_vsetky": pocet_vsetky,
            "pocet_schvalene": pocet_schvalene,
            "obrat_sr": obrat_sr,
            "obrat_cr": obrat_cr,
        }

    def update_dopyt_stav_db(self, dopyt_id: int, novy_stav: str) -> bool:
        if dopyt_id is None or int(dopyt_id) <= 0:
            return False
        try:
            with db_spojenie() as conn:
                cursor = conn.cursor()
                cursor.execute("UPDATE dopyty SET stav = ? WHERE id = ?", (str(novy_stav), int(dopyt_id)))
                conn.commit()
                return cursor.rowcount > 0
        except Exception:
            return False

    def delete_dopyt_db(self, dopyt_id: int) -> bool:
        if dopyt_id is None or int(dopyt_id) <= 0:
            return False
        try:
            with db_spojenie() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM dopyty WHERE id = ?", (int(dopyt_id),))
                conn.commit()
                return cursor.rowcount > 0
        except Exception:
            return False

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
        try:
            with db_spojenie() as conn:
                cursor = conn.cursor()
                cursor.execute(f"UPDATE dopyty SET stav = ? WHERE {where_sql}", [str(novy_stav)] + params)
                conn.commit()
                return int(cursor.rowcount or 0)
        except Exception:
            return 0

    def delete_dopyt_null_id(self, datum_vytvorenia: str, miesto: str, datum_akcie: str) -> int:
        where_sql, params = self._build_null_id_where(datum_vytvorenia, miesto, datum_akcie)
        try:
            with db_spojenie() as conn:
                cursor = conn.cursor()
                cursor.execute(f"DELETE FROM dopyty WHERE {where_sql}", params)
                conn.commit()
                return int(cursor.rowcount or 0)
        except Exception:
            return 0

    def repair_null_ids_db(self) -> int:
        try:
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
        except Exception:
            return 0


EtienNeurosystemConductor = EtienNeurosytemConductor
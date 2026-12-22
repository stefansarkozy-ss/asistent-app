# ==============================================================================
# moduly/fakturacia_modul.py - ROBUSTNÝ HLAVNÝ FINANCMAJSTER (SR / ČR & iDOKLADY)
# ==============================================================================

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import math
import os
import re
from typing import Any

import pandas as pd
import streamlit as st

from databaze import get_connection

try:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.shared import Inches, Pt, RGBColor

    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False

try:
    from pravidla import (
        _cislo,
        ako_datum,
        bez_diakritiky,
        kod_krajiny,
        peniaze,
        rozhodnutie_dna,
        vypocitaj_naklady,
    )
except Exception:
    _cislo = None
    ako_datum = None
    bez_diakritiky = None
    kod_krajiny = None
    peniaze = None
    rozhodnutie_dna = None
    vypocitaj_naklady = None


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_DIR = os.path.join(BASE_DIR, "Archív")
IDOKLADY_EXPORT_FILE = os.path.join(ARCHIVE_DIR, "idoklady_podklady.json")

DEFAULT_CZK_RATE = 25.0
_KM_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*km\b")
_STAVY_PODKLADU = [
    "PRIPRAVENÉ_PRE_IDOKLADY",
    "ŽLTÁ – NA DOLADENIE",
    "ZELENÁ – SCHVÁLENÉ PRE iDOKLADY",
    "ODOSLANÉ_DO_IDOKLADOV",
]


def _num(hodnota: Any, default: float = 0.0) -> float:
    """Bezpečne prevedie hodnotu na float a ošetrí None, NaN, inf aj čiarku."""
    if hodnota is None or isinstance(hodnota, bool):
        return default
    if isinstance(hodnota, (int, float)):
        val = float(hodnota)
        return default if (math.isnan(val) or math.isinf(val)) else val
    text = str(hodnota).strip().replace(",", ".")
    if not text or text.lower() in {"nan", "none", "null"}:
        return default
    try:
        val = float(text)
        return default if (math.isnan(val) or math.isinf(val)) else val
    except ValueError:
        return default


def _to_date(datum_obj: Any) -> dt.date:
    """Bezpečne prevedie vstup na dt.date."""
    if isinstance(datum_obj, dt.datetime):
        return datum_obj.date()
    if isinstance(datum_obj, dt.date):
        return datum_obj
    txt = str(datum_obj or "").strip()
    if txt:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%d.%m.%Y", "%d.%m.%y"):
            try:
                return dt.datetime.strptime(txt[:10], fmt).date()
            except ValueError:
                continue
    return dt.datetime.now().date()


def _is_cz_region(text: Any) -> bool:
    if isinstance(text, dict):
        spoj = " ".join(
            str(text.get(k) or "")
            for k in ("krajina", "mena", "partner", "miesto", "predmet", "text")
        )
        return _is_cz_region(spoj)
    up = str(text or "").strip().upper()
    return any(tok in up for tok in ["ČESK", "CESK", "CZ", "ČR", "CR", "CZK"])


def _format_peniaze(suma: Any, mena: str = "EUR") -> str:
    if callable(peniaze):
        try:
            return str(peniaze(suma, mena))
        except Exception:
            pass
    return f"{_num(suma, 0.0):,.2f} {mena}".replace(",", " ").replace(".", ",")


def _get_table_columns(cur: Any, table: str) -> set[str]:
    try:
        return {r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        return set()


def _ensure_faktury_schema(cur: Any) -> set[str]:
    """Zabezpečí existenciu a spätnú kompatibilitu tabuľky vnutorne_faktury."""
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS vnutorne_faktury (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dopyt_id INTEGER UNIQUE,
            datum_generovania TEXT,
            entita TEXT,
            odberatel TEXT,
            popis_sluzieb TEXT,
            suma_celkom REAL DEFAULT 0.0,
            mena TEXT DEFAULT 'EUR',
            stav_podkladu TEXT,
            json_payload TEXT,
            parovaci_kluc TEXT,
            idoklady_stav TEXT DEFAULT 'PRIPRAVENÉ_PRE_IDOKLADY',
            zona TEXT DEFAULT 'ŽLTÁ'
        )
        """
    )
    stlpce = _get_table_columns(cur, "vnutorne_faktury")
    for col, col_def in (
        ("json_payload", "TEXT"),
        ("parovaci_kluc", "TEXT"),
        ("idoklady_stav", "TEXT DEFAULT 'PRIPRAVENÉ_PRE_IDOKLADY'"),
        ("zona", "TEXT DEFAULT 'ŽLTÁ'"),
    ):
        if col not in stlpce:
            cur.execute(f"ALTER TABLE vnutorne_faktury ADD COLUMN {col} {col_def}")
    return _get_table_columns(cur, "vnutorne_faktury")


def _zapis_notifikaciu_faktury(
    zona: str,
    typ_udalosti: str,
    titulok: str,
    sprava: str,
    podklad_id: int | None = None,
) -> None:
    """Zapíše notifikáciu pri dôležitých zmenách v podkladoch / iDokladoch."""
    teraz_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    notif_key = hashlib.sha256(
        f"fin|{zona}|{typ_udalosti}|{titulok}|{sprava}|{podklad_id}".encode("utf-8")
    ).hexdigest()[:24]
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notifikacie (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    notif_key TEXT UNIQUE,
                    dopyt_id INTEGER,
                    zona TEXT,
                    typ_udalosti TEXT,
                    titulok TEXT,
                    sprava TEXT,
                    precitane INTEGER DEFAULT 0,
                    vytvorene TEXT
                )
                """
            )
            cur.execute(
                """
                INSERT OR IGNORE INTO notifikacie (
                    notif_key, dopyt_id, zona, typ_udalosti, titulok, sprava, precitane, vytvorene
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (notif_key, podklad_id, zona, typ_udalosti, titulok, sprava, teraz_str),
            )
            conn.commit()
    except Exception:
        pass


def _urci_zonu_podkladu(
    odberatel: str,
    suma_celkom: float,
    datum_akcie: str,
    popis_sluzieb: str,
    stav_podkladu: str = "",
    requires_override: bool = False,
) -> tuple[str, list[str]]:
    """
    4-zónový semafor pre finančné podklady a iDoklady (SR aj ČR):
    - ČERVENÁ: reálny rozpor / nezrovnalosť / pravidlo
    - ORANŽOVÁ: chýba kľúčový údaj (odberateľ, suma, dátum alebo položka) -> po doplnení automaticky do ŽLTEJ
    - ŽLTÁ: doladenie položiek, náhrad alebo prepojenia
    - ZELENÁ: komplet spracované a pripravené na uloženie / iDoklady
    """
    chyba_udaje: list[str] = []
    if not str(odberatel or "").strip() or str(odberatel).strip().lower() in {"odberateľ", "neznámy"}:
        chyba_udaje.append("odberateľ / partner")
    if _num(suma_celkom, 0.0) <= 0.0:
        chyba_udaje.append("suma položiek / podkladu")
    if not str(datum_akcie or "").strip():
        chyba_udaje.append("dátum akcie / dokladu")
    if not str(popis_sluzieb or "").strip() or str(popis_sluzieb).strip() == "-":
        chyba_udaje.append("popis služby / položky")

    spojeny = f"{odberatel or ''} {popis_sluzieb or ''} {stav_podkladu or ''}".lower()
    je_rozpor = requires_override or any(
        k in spojeny for k in ["rozpor", "chyba", "porušenie", "porusenie", "kríza", "kriza"]
    )

    if je_rozpor:
        return "ČERVENÁ", chyba_udaje
    if chyba_udaje:
        return "ORANŽOVÁ", chyba_udaje
    if str(stav_podkladu or "").strip().upper() in {
        "SCHVÁLENÉ",
        "KOMPLET SPRACOVANÉ",
        "PRIPRAVENÉ_PRE_IDOKLADY_POTVRDENÉ",
        "ZELENÁ – SCHVÁLENÉ PRE iDOKLADY",
        "ODOSLANÉ_DO_IDOKLADOV",
    }:
        return "ZELENÁ", []
    return "ŽLTÁ", []


def _nacitaj_udaje_partnera_podla_nazvu(partner_text: str, krajina_kod: str) -> dict[str, str]:
    """Doplní IČO, DIČ a adresu partnera z tabuľky partneri, ak je k dispozícii."""
    p_clean = str(partner_text or "").strip()
    p_low = p_clean.lower()
    vysledok = {
        "nazov": p_clean or "Odberateľ",
        "ico": "Nezadané",
        "dic": "",
        "adresa": p_clean,
    }
    if not p_clean:
        return vysledok
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            stlpce = _get_table_columns(cur, "partneri")
            if "nazov" in stlpce:
                col_ico = "ico" if "ico" in stlpce else "''"
                col_dic = "dic" if "dic" in stlpce else "''"
                col_adr = "adresa" if "adresa" in stlpce else "''"
                rows = cur.execute(
                    f"SELECT nazov, {col_ico}, {col_dic}, {col_adr} FROM partneri"
                ).fetchall()
                for nazov, ico, dic, adresa in rows:
                    n_str = str(nazov or "").strip()
                    if n_str and (n_str.lower() in p_low or p_low in n_str.lower()):
                        return {
                            "nazov": n_str,
                            "ico": str(ico).strip() if ico else "Nezadané",
                            "dic": str(dic).strip() if dic else "",
                            "adresa": str(adresa).strip() if adresa else p_clean,
                        }
    except Exception:
        pass
    return vysledok


def zostav_idoklady_podklad(
    json_data: dict[str, Any],
    parovaci_kluc: str | None = None,
) -> dict[str, Any]:
    """
    Pripraví štruktúrovaný podklad / predfaktúru pre systém iDoklady (pre SR aj ČR)
    so zachovaním oddelenej entity, meny (EUR / CZK) a párovacieho kľúča proti duplicite.
    """
    krajina_raw = json_data.get("Krajina") or json_data.get("entita") or "SR"
    is_cz = _is_cz_region(krajina_raw) or str(json_data.get("Mena") or "").upper() == "CZK"
    krajina = "ČR" if is_cz else "SR"
    mena = "CZK" if is_cz else "EUR"
    entita = "Etien Institut s.r.o. (ČR)" if is_cz else "PhDr. Štefan Šarközy (SR)"

    odberatel = str(json_data.get("OdberatelNazov") or json_data.get("odberatel") or "Odberateľ").strip()
    datum_akcie = str(
        json_data.get("DatumAkcie") or json_data.get("datum") or dt.date.today().strftime("%Y-%m-%d")
    )[:10]
    suma_sluzby = max(0.0, _num(json_data.get("SumaZaSluzby", json_data.get("suma_celkom", 0.0)), 0.0))
    cena_cestovne = max(0.0, _num(json_data.get("CenaCestovne", 0.0), 0.0))
    ubytovanie = max(0.0, _num(json_data.get("Ubytovanie", 0.0), 0.0))
    celkom = round(suma_sluzby + cena_cestovne + ubytovanie, 2)
    if celkom <= 0.0:
        celkom = round(max(0.0, _num(json_data.get("suma_celkom", 0.0), 0.0)), 2)

    kluc = (
        parovaci_kluc
        or str(json_data.get("ParovaciKluc") or "").strip()
        or hashlib.sha256(
            f"{entita}|{mena}|{odberatel}|{datum_akcie}|{celkom}|{json_data.get('PopisSluzieb') or ''}".encode(
                "utf-8"
            )
        ).hexdigest()[:20]
    )

    polozky: list[dict[str, Any]] = []
    if suma_sluzby > 0 or not (cena_cestovne > 0 or ubytovanie > 0):
        polozky.append(
            {
                "nazov": str(json_data.get("PopisSluzieb") or "Odborná činnosť / Supervízia / Konzultácia"),
                "mnozstvo": 1.0,
                "jednotka": "úkon",
                "jednotkova_cena": suma_sluzby,
                "suma": suma_sluzby,
                "mena": mena,
            }
        )
    if cena_cestovne > 0:
        polozky.append(
            {
                "nazov": f"Cestovné náhrady a stravné ({_num(json_data.get('Kilometre'), 0.0):g} km)",
                "mnozstvo": 1.0,
                "jednotka": "výjazd",
                "jednotkova_cena": cena_cestovne,
                "suma": cena_cestovne,
                "mena": mena,
            }
        )
    if ubytovanie > 0:
        polozky.append(
            {
                "nazov": "Ubytovanie",
                "mnozstvo": 1.0,
                "jednotka": "nocľah",
                "jednotkova_cena": ubytovanie,
                "suma": ubytovanie,
                "mena": mena,
            }
        )

    return {
        "system": "iDoklady",
        "typ_dokladu": "predfaktura_podklad",
        "parovaci_kluc": kluc,
        "entita": entita,
        "krajina": krajina,
        "mena": mena,
        "datum_vystavenia": dt.date.today().strftime("%Y-%m-%d"),
        "datum_zdanitelneho_plnenia": datum_akcie,
        "odberatel": {
            "nazov": odberatel,
            "ico": str(json_data.get("OdberatelICO") or "Nezadané"),
            "dic": str(json_data.get("OdberatelDIC") or ""),
            "adresa": str(json_data.get("OdberatelMiesto") or odberatel),
        },
        "polozky": polozky,
        "suma_celkom": celkom,
        "poznamka": str(json_data.get("Poznamka") or ""),
    }


def _uloz_json_export_podkladov() -> str:
    """Uloží aktuálne podklady z vnutorne_faktury do Archív/idoklady_podklady.json cez bezpečný prepis."""
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    riadky: list[dict[str, Any]] = []
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            _ensure_faktury_schema(cur)
            rows = cur.execute("SELECT * FROM vnutorne_faktury ORDER BY id DESC").fetchall()
            riadky = [dict(r) for r in rows]
    except Exception:
        riadky = []

    tmp_path = f"{IDOKLADY_EXPORT_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(riadky, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, IDOKLADY_EXPORT_FILE)
    return IDOKLADY_EXPORT_FILE


def aktualizuj_stav_podkladu(
    podklad_id: int,
    novy_stav: str,
    nova_zona: str | None = None,
) -> bool:
    """Aktualizuje stav podkladu / iDoklady a zónu v tabuľke vnutorne_faktury."""
    rec_id = int(podklad_id)
    stav_clean = str(novy_stav or "PRIPRAVENÉ_PRE_IDOKLADY").strip()
    with get_connection() as conn:
        cur = conn.cursor()
        stlpce = _ensure_faktury_schema(cur)
        row = cur.execute(
            "SELECT odberatel, suma_celkom, datum_generovania, popis_sluzieb, zona FROM vnutorne_faktury WHERE id = ?",
            (rec_id,),
        ).fetchone()
        if not row:
            return False

        odb, suma, dat_gen, popis, akt_zona = row
        urcena_zona, _ = _urci_zonu_podkladu(
            odberatel=str(odb or ""),
            suma_celkom=_num(suma, 0.0),
            datum_akcie=str(dat_gen or ""),
            popis_sluzieb=str(popis or ""),
            stav_podkladu=stav_clean,
        )
        zona_vysledna = str(nova_zona or urcena_zona or akt_zona or "ŽLTÁ").strip()

        sets = ["stav_podkladu = ?"]
        params: list[Any] = [stav_clean]
        if "idoklady_stav" in stlpce:
            sets.append("idoklady_stav = ?")
            params.append(stav_clean)
        if "zona" in stlpce:
            sets.append("zona = ?")
            params.append(zona_vysledna)
        params.append(rec_id)
        cur.execute(f"UPDATE vnutorne_faktury SET {', '.join(sets)} WHERE id = ?", params)
        conn.commit()

    _uloz_json_export_podkladov()
    _zapis_notifikaciu_faktury(
        zona=zona_vysledna,
        typ_udalosti="ZMENA STAVU PODKLADU",
        titulok=f"Podklad #{rec_id}: {stav_clean}",
        sprava=f"Odberateľ: {odb} | Zóna: {zona_vysledna}",
        podklad_id=rec_id,
    )
    return True


def zmaz_podklad_z_databazy(podklad_id: int) -> bool:
    """Bezpečne odstráni podklad z tabuľky vnutorne_faktury a aktualizuje JSON export."""
    rec_id = int(podklad_id)
    with get_connection() as conn:
        cur = conn.cursor()
        _ensure_faktury_schema(cur)
        row = cur.execute(
            "SELECT odberatel, suma_celkom, mena FROM vnutorne_faktury WHERE id = ?",
            (rec_id,),
        ).fetchone()
        if not row:
            return False
        cur.execute("DELETE FROM vnutorne_faktury WHERE id = ?", (rec_id,))
        conn.commit()

    _uloz_json_export_podkladov()
    _zapis_notifikaciu_faktury(
        zona="ŽLTÁ",
        typ_udalosti="ZMAZANIE PODKLADU",
        titulok=f"Odstránený podklad #{rec_id}",
        sprava=f"Odberateľ: {row[0]} ({_num(row[1], 0.0):.2f} {row[2] or 'EUR'})",
        podklad_id=rec_id,
    )
    return True


def uloz_podklad_do_databazy(
    odberatel: str,
    sluzba: str,
    krajina_text: str,
    datum_akcie: Any,
    hodiny: float,
    km: float,
    cesta_h: float,
    ubytovanie: float,
    suma_sluzby: float,
    suma_cestovne: float,
    poznamka: str = "",
    dopyt_id: int | None = None,
    parovaci_kluc: str | None = None,
    zona: str = "ZELENÁ",
) -> dict[str, Any]:
    """
    Zapíše alebo aktualizuje finančný podklad / predfaktúru pre iDoklady (SR aj ČR)
    v tabuľke vnutorne_faktury s ochranou proti duplicite podľa parovaci_kluc alebo dopyt_id.
    """
    is_cz = _is_cz_region(krajina_text)
    krajina_kod = "ČR" if is_cz else "SR"
    mena_kod = "CZK" if is_cz else "EUR"
    entita_nazov = "Etien Institut s.r.o. (ČR)" if is_cz else "PhDr. Štefan Šarközy (SR)"
    datum_str = _to_date(datum_akcie).strftime("%Y-%m-%d")

    partner_info = _nacitaj_udaje_partnera_podla_nazvu(odberatel, krajina_kod)
    odb_nazov = partner_info["nazov"] or "Odberateľ"

    s_sluzby = max(0.0, _num(suma_sluzby, 0.0))
    s_cestovne = max(0.0, _num(suma_cestovne, 0.0))
    s_ubyt = max(0.0, _num(ubytovanie, 0.0))
    celkom = round(s_sluzby + s_cestovne + s_ubyt, 2)

    kluc = (
        str(parovaci_kluc or "").strip()
        or (f"dopyt_{dopyt_id}" if dopyt_id is not None else "")
        or hashlib.sha256(
            f"{entita_nazov}|{mena_kod}|{odb_nazov}|{datum_str}|{sluzba}".encode("utf-8")
        ).hexdigest()[:20]
    )

    popis_sluzieb = (
        f"• {sluzba} ({_num(hodiny, 0.0):.1f} h): {s_sluzby:.2f} {mena_kod} "
        f"| Cestovné & náhrady ({_num(km, 0.0):g} km, {_num(cesta_h, 0.0):.1f} h cesta): {s_cestovne:.2f} {mena_kod} "
        f"| Ubytovanie: {s_ubyt:.2f} {mena_kod}"
    )

    payload_dict: dict[str, Any] = {
        "OdberatelNazov": odb_nazov,
        "OdberatelICO": partner_info["ico"],
        "OdberatelDIC": partner_info["dic"],
        "OdberatelMiesto": partner_info["adresa"],
        "DatumAkcie": datum_str,
        "CasNaCesteHod": round(_num(cesta_h, 0.0), 2),
        "Ubytovanie": round(s_ubyt, 2),
        "SumaZaSluzby": round(s_sluzby, 2),
        "CenaCestovne": round(s_cestovne, 2),
        "Kilometre": round(_num(km, 0.0), 1),
        "Krajina": krajina_kod,
        "Mena": mena_kod,
        "PopisSluzieb": popis_sluzieb,
        "Poznamka": str(poznamka or "").strip(),
        "ParovaciKluc": kluc,
    }
    payload_dict["iDokladyPodklad"] = zostav_idoklady_podklad(payload_dict, parovaci_kluc=kluc)
    json_str = json.dumps(payload_dict, ensure_ascii=False)
    teraz_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    stav_podkladu = "ZELENÁ – SCHVÁLENÉ PRE iDOKLADY" if zona == "ZELENÁ" else f"PODKLAD iDOKLADY ({zona})"

    podklad_id: int | None = None
    with get_connection() as conn:
        cur = conn.cursor()
        stlpce = _ensure_faktury_schema(cur)

        existujuci_id: int | None = None
        if dopyt_id is not None:
            r = cur.execute("SELECT id FROM vnutorne_faktury WHERE dopyt_id = ? LIMIT 1", (dopyt_id,)).fetchone()
            if r:
                existujuci_id = int(r[0])
        if existujuci_id is None and "parovaci_kluc" in stlpce:
            r = cur.execute("SELECT id FROM vnutorne_faktury WHERE parovaci_kluc = ? LIMIT 1", (kluc,)).fetchone()
            if r:
                existujuci_id = int(r[0])

        if existujuci_id is not None:
            upd_parts = [
                "datum_generovania = ?",
                "entita = ?",
                "odberatel = ?",
                "popis_sluzieb = ?",
                "suma_celkom = ?",
                "mena = ?",
                "stav_podkladu = ?",
            ]
            upd_vals: list[Any] = [teraz_str, entita_nazov, odb_nazov, popis_sluzieb, celkom, mena_kod, stav_podkladu]
            if "json_payload" in stlpce:
                upd_parts.append("json_payload = ?")
                upd_vals.append(json_str)
            if "parovaci_kluc" in stlpce:
                upd_parts.append("parovaci_kluc = ?")
                upd_vals.append(kluc)
            if "idoklady_stav" in stlpce:
                upd_parts.append("idoklady_stav = ?")
                upd_vals.append(stav_podkladu)
            if "zona" in stlpce:
                upd_parts.append("zona = ?")
                upd_vals.append(zona)
            upd_vals.append(existujuci_id)
            cur.execute(f"UPDATE vnutorne_faktury SET {', '.join(upd_parts)} WHERE id = ?", upd_vals)
            podklad_id = existujuci_id
        else:
            ins_cols = [
                "datum_generovania",
                "entita",
                "odberatel",
                "popis_sluzieb",
                "suma_celkom",
                "mena",
                "stav_podkladu",
            ]
            ins_vals: list[Any] = [teraz_str, entita_nazov, odb_nazov, popis_sluzieb, celkom, mena_kod, stav_podkladu]
            if dopyt_id is not None and "dopyt_id" in stlpce:
                ins_cols.append("dopyt_id")
                ins_vals.append(dopyt_id)
            if "json_payload" in stlpce:
                ins_cols.append("json_payload")
                ins_vals.append(json_str)
            if "parovaci_kluc" in stlpce:
                ins_cols.append("parovaci_kluc")
                ins_vals.append(kluc)
            if "idoklady_stav" in stlpce:
                ins_cols.append("idoklady_stav")
                ins_vals.append(stav_podkladu)
            if "zona" in stlpce:
                ins_cols.append("zona")
                ins_vals.append(zona)
            placeholders = ", ".join(["?"] * len(ins_cols))
            cur.execute(f"INSERT INTO vnutorne_faktury ({', '.join(ins_cols)}) VALUES ({placeholders})", ins_vals)
            podklad_id = int(cur.lastrowid) if cur.lastrowid is not None else None

        conn.commit()

    _zapis_notifikaciu_faktury(
        zona=zona,
        typ_udalosti="PODKLAD PRE iDOKLADY",
        titulok=f"Podklad #{podklad_id or ''}: {odb_nazov} ({celkom:.2f} {mena_kod})",
        sprava=f"Entita: {entita_nazov} | Dátum: {datum_str} | Stav: {stav_podkladu}.",
        podklad_id=podklad_id,
    )

    return {
        "podklad_id": podklad_id,
        "parovaci_kluc": kluc,
        "entita": entita_nazov,
        "krajina": krajina_kod,
        "mena": mena_kod,
        "suma_celkom": celkom,
        "zona": zona,
    }


def pridaj_do_fakturacie(dopyt_id: int, zaznam: dict[str, Any]) -> dict[str, Any] | None:
    """
    Prepojenie z protokolu DOPYT pri zaradení ukončenej akcie do zoznamu 'Fa':
    vytvorí alebo aktualizuje podklad v vnutorne_faktury bez vytvárania duplicít.
    """
    if not isinstance(zaznam, dict):
        return None
    partner = str(zaznam.get("partner") or zaznam.get("odberatel") or "Odberateľ").strip()
    sluzba = str(zaznam.get("sluzby") or zaznam.get("sluzba") or "Odborná činnosť").strip()
    krajina_kod = str(zaznam.get("krajina") or ("ČR" if _is_cz_region(zaznam.get("mena")) else "SR")).strip()
    datum_akcie = _to_date(zaznam.get("datum_akcie") or zaznam.get("datum_vytvorenia"))
    hodiny = max(0.5, _num(zaznam.get("hodiny"), 6.0))
    suma_sluzby = max(0.0, _num(zaznam.get("celkova_suma"), 0.0))
    poznamka = str(zaznam.get("poznamka") or "").strip()

    zona_vysledna, _ = _urci_zonu_podkladu(
        odberatel=partner,
        suma_celkom=suma_sluzby,
        datum_akcie=datum_akcie.strftime("%Y-%m-%d"),
        popis_sluzieb=sluzba,
        stav_podkladu="KOMPLET SPRACOVANÉ",
    )

    return uloz_podklad_do_databazy(
        odberatel=partner,
        sluzba=sluzba,
        krajina_text=krajina_kod,
        datum_akcie=datum_akcie,
        hodiny=hodiny,
        km=0.0,
        cesta_h=0.0,
        ubytovanie=0.0,
        suma_sluzby=suma_sluzby,
        suma_cestovne=0.0,
        poznamka=poznamka,
        dopyt_id=int(dopyt_id),
        parovaci_kluc=f"dopyt_{int(dopyt_id)}",
        zona=zona_vysledna,
    )


class FinancmajsterEngine:
    """
    Hlavný Financmajster: Komplexný finančný engine pre SR a ČR prax (2026).
    Zabezpečuje správu cenníkov, prepočty stravného, cestovných náhrad,
    času na ceste, ubytovania, kurzové konverzie, podklady pre iDoklady a finančné analýzy.
    """

    def __init__(self, czk_rate: float | None = None) -> None:
        self.default_czk_rate = self._resolve_rate(czk_rate)

    @staticmethod
    def _resolve_rate(czk_rate: float | None = None) -> float:
        if czk_rate is not None:
            return max(1.0, _num(czk_rate, DEFAULT_CZK_RATE))
        try:
            sess_rate = st.session_state.get("financmajster_czk_rate")
            if sess_rate is not None:
                return max(1.0, _num(sess_rate, DEFAULT_CZK_RATE))
        except Exception:
            pass
        return DEFAULT_CZK_RATE

    def get_exchange_rate(self) -> float:
        return self._resolve_rate(self.default_czk_rate)

    def set_exchange_rate(self, rate: float) -> float:
        clean_rate = max(1.0, _num(rate, DEFAULT_CZK_RATE))
        self.default_czk_rate = clean_rate
        try:
            st.session_state["financmajster_czk_rate"] = clean_rate
        except Exception:
            pass
        return clean_rate

    def calculate_travel_and_per_diem(
        self,
        country: str,
        km: float,
        hours: float,
        travel_hours: float = 0.0,
        accommodation: float = 0.0,
    ) -> dict[str, Any]:
        is_cz = _is_cz_region(country)
        km_val = max(0.0, _num(km, 0.0))
        hod_val = max(0.0, _num(hours, 0.0))
        cesta_val = max(0.0, _num(travel_hours, 0.0))
        ubyt = max(0.0, _num(accommodation, 0.0))

        if not is_cz:
            stravne_sazba = 7.80
            stravne = round((hod_val / 8.0) * stravne_sazba, 2) if hod_val > 0 else 0.0
            km_sazba = 0.313
            cestovne_km = round(km_val * km_sazba, 2)
            cas_na_ceste = round(cesta_val * 25.0, 2)
            mena = "EUR"
            legislativa = "Zákonník práce SR 2026 (Cestovné náhrady, Stravné, Čas na ceste & Ubytovanie)"
        else:
            stravne_sazba_czk = 155.0
            stravne = round((hod_val / 8.0) * stravne_sazba_czk, 2) if hod_val > 0 else 0.0
            km_sazba_czk = 5.90
            cestovne_km = round(km_val * km_sazba_czk, 2)
            cas_na_ceste = round(cesta_val * 625.0, 2)
            mena = "CZK"
            legislativa = "Zákoník práce ČR 2026 (Cestovní náhrady, Stravné, Čas na ceste & Ubytování)"

        celkove_naklady = round(stravne + cestovne_km + cas_na_ceste + ubyt, 2)
        return {
            "stravne": stravne,
            "cestovne_km": cestovne_km,
            "cas_na_ceste": cas_na_ceste,
            "ubytovanie": ubyt,
            "celkom_naklady": celkove_naklady,
            "mena": mena,
            "legislativa": legislativa,
        }

    def get_service_price(self, service_name: str, country: str) -> tuple[float, str]:
        is_cz = _is_cz_region(country)

        catalog: dict[str, dict[str, tuple[float, str]]] = {
            "Supervízia": {"SR": (120.0, "EUR"), "ČR": (3000.0, "CZK")},
            "Krízová intervencia": {"SR": (150.0, "EUR"), "ČR": (3750.0, "CZK")},
            "Vzdelávanie / Kurz": {"SR": (200.0, "EUR"), "ČR": (5000.0, "CZK")},
            "Konzultácia v teréne": {"SR": (100.0, "EUR"), "ČR": (2500.0, "CZK")},
            "Reflektujúci tím": {"SR": (130.0, "EUR"), "ČR": (3200.0, "CZK")},
        }

        region = "ČR" if is_cz else "SR"
        serv_low = str(service_name or "").lower()
        for key, prices in catalog.items():
            if key.lower() in serv_low:
                return prices[region]

        return (100.0, "EUR") if region == "SR" else (2500.0, "CZK")

    @staticmethod
    def navrhni_podla_partnera(partner_text: str) -> dict[str, Any] | None:
        clean_p = str(partner_text or "").strip()
        if not clean_p:
            return None
        low = clean_p.lower()
        try:
            with get_connection() as conn:
                cur = conn.cursor()
                stlpce = _get_table_columns(cur, "ai_alias_map")
                if {"partner_nazov", "typ_sluzby", "avg_hodiny", "krajina"}.issubset(stlpce):
                    rows = cur.execute(
                        "SELECT partner_nazov, typ_sluzby, avg_hodiny, krajina FROM ai_alias_map"
                    ).fetchall()
                    for r in rows:
                        p_nazov = str(r[0] or "").strip()
                        if p_nazov and (p_nazov.lower() in low or low in p_nazov.lower()):
                            return {
                                "partner": p_nazov,
                                "sluzba": str(r[1] or "Supervízia"),
                                "hodiny": _num(r[2], 6.0),
                                "krajina": str(r[3] or "SR"),
                            }
        except Exception:
            pass
        return None

    @staticmethod
    def uloz_interakciu_partnera(partner_text: str, sluzba: str, hodiny: float, krajina_kod: str) -> None:
        clean_p = str(partner_text or "").strip()
        if not clean_p:
            return
        hod_val = _num(hodiny, 0.0)
        try:
            with get_connection() as conn:
                cur = conn.cursor()
                stlpce = _get_table_columns(cur, "ai_alias_map")
                if not stlpce:
                    return
                kluc = clean_p.lower()[:80]
                teraz = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                row = cur.execute(
                    "SELECT id, avg_hodiny, pocet_interakcii FROM ai_alias_map WHERE klucove_slovo = ?",
                    (kluc,),
                ).fetchone()
                if row:
                    pocet = int(_num(row[2], 1.0)) + 1
                    priemer = round(((_num(row[1], hod_val) * (pocet - 1)) + hod_val) / pocet, 2)
                    sets = ["partner_nazov = ?", "typ_sluzby = ?", "avg_hodiny = ?", "krajina = ?"]
                    params: list[Any] = [clean_p, str(sluzba or "Supervízia"), priemer, krajina_kod]
                    if "pocet_interakcii" in stlpce:
                        sets.append("pocet_interakcii = ?")
                        params.append(pocet)
                    if "posledna_interakcia" in stlpce:
                        sets.append("posledna_interakcia = ?")
                        params.append(teraz)
                    params.append(row[0])
                    cur.execute(f"UPDATE ai_alias_map SET {', '.join(sets)} WHERE id = ?", params)
                else:
                    cols = ["klucove_slovo", "partner_nazov", "typ_sluzby", "avg_hodiny", "krajina"]
                    vals: list[Any] = [kluc, clean_p, str(sluzba or "Supervízia"), hod_val, krajina_kod]
                    if "pocet_interakcii" in stlpce:
                        cols.append("pocet_interakcii")
                        vals.append(1)
                    if "posledna_interakcia" in stlpce:
                        cols.append("posledna_interakcia")
                        vals.append(teraz)
                    placeholders = ", ".join(["?"] * len(cols))
                    cur.execute(f"INSERT INTO ai_alias_map ({', '.join(cols)}) VALUES ({placeholders})", vals)
                conn.commit()
        except Exception:
            pass

    @staticmethod
    def vyhodnot_pravidla_a_spojenia(
        date_obj: Any,
        hours: float,
        service_type: str,
        travel_hours: float,
        accommodation: float,
        partner_text: str,
    ) -> dict[str, Any]:
        den = _to_date(date_obj)
        wd = den.weekday()
        hod = _num(hours, 0.0)
        cesta_h = _num(travel_hours, 0.0)
        ubyt = _num(accommodation, 0.0)
        serv_low = str(service_type or "").lower()
        p_low = str(partner_text or "").lower()

        warnings: list[str] = []
        spojenia: list[str] = []
        if callable(rozhodnutie_dna):
            requires_override = bool(rozhodnutie_dna(den).get("requires_override"))
        else:
            requires_override = wd >= 4

        if wd == 4 and (cesta_h >= 0.5 or ubyt > 0):
            warnings.append("Piatok: čas, rozsah, trasa a práca sú informačný radar. Podklad čaká na schválenie.")
        elif wd == 0 and (cesta_h >= 0.5 or ubyt > 0):
            warnings.append("Pondelok je voľný režim. Deň, čas ani práca zápis neblokujú.")
        elif wd in (5, 6):
            if not any(
                k in serv_low for k in ["supervízia", "supervizia", "vzdelávanie", "vzdelavanie", "kurz"]
            ):
                warnings.append("Víkend: typ služby je informácia. Podklad čaká na schválenie času a práce.")
            else:
                warnings.append("Víkend: čas, rozsah, trasa a práca sú informačný radar. Podklad čaká na schválenie.")

        if hod > 10.0:
            warnings.append(f"Rozsah ({hod:.1f} h) presahuje denný strop (10 h). Ide o informáciu, nie zákaz zápisu.")

        if cesta_h > 4.0:
            warnings.append(f"Dlhší presun ({cesta_h:.1f} h) – zvážte zreťazenie aktivít alebo presun celého dňa.")
        if ubyt > 0:
            spojenia.append(f"Započítané ubytovanie: {ubyt:.2f}.")

        if p_low and any(k in p_low for k in ["partizánske", "brno", "praha", "jelka", "piešťany", "trnava"]):
            spojenia.append(
                "Ak máte v tom istom smere alebo regióne viac klientov alebo služieb, zvážte ich zreťazenie."
            )

        return {"requires_override": requires_override, "warnings": warnings, "spojenia": spojenia}


def spracuj_udalost_z_kalendara_pre_fakturaciu(udalost: dict[str, Any] | None) -> dict[str, Any] | None:
    """
    Zo spätnej väzby z Google Kalendára (po 5-krokovom spracovaní v vstup_brana.py)
    založí alebo doplní kalkuláciu / predfaktúru pre iDoklady (SR aj ČR) bez vytvárania duplicít.
    """
    if not isinstance(udalost, dict) or not udalost:
        return None
    ev_id = str(udalost.get("id") or udalost.get("event_id") or "").strip()
    parovaci_kluc = f"gcal_{ev_id}" if ev_id else None

    engine = FinancmajsterEngine()
    krajina_kod = str(udalost.get("krajina") or ("ČR" if _is_cz_region(udalost) else "SR"))
    sluzba = str(udalost.get("sluzba") or udalost.get("sluzby") or udalost.get("predmet") or "Konzultácia v teréne")
    partner = str(udalost.get("partner") or udalost.get("org") or udalost.get("miesto") or udalost.get("odosielatel") or "Odberateľ")
    hodiny = max(0.5, _num(udalost.get("hodiny"), 4.0))

    text_spoj = f"{udalost.get('predmet') or ''} {udalost.get('text') or ''}"
    km_match = _KM_RE.search(text_spoj.lower())
    km = max(0.0, _num(udalost.get("km") or (km_match.group(1) if km_match else 0.0), 0.0))
    cesta_h = max(0.0, _num(udalost.get("cas_cesta_h"), 0.0))
    ubyt = max(0.0, _num(udalost.get("ubytovanie"), 0.0))
    datum_akcie = _to_date(udalost.get("datum_zisteny") or udalost.get("datum_akcie") or udalost.get("cas_prijatia"))

    zakladna_cena, _ = engine.get_service_price(sluzba, krajina_kod)
    naklady = engine.calculate_travel_and_per_diem(
        country=krajina_kod,
        km=km,
        hours=hodiny,
        travel_hours=cesta_h,
        accommodation=ubyt,
    )

    zona, _ = _urci_zonu_podkladu(
        odberatel=partner,
        suma_celkom=zakladna_cena + _num(naklady.get("celkom_naklady"), 0.0),
        datum_akcie=datum_akcie.strftime("%Y-%m-%d"),
        popis_sluzieb=sluzba,
        stav_podkladu=str(udalost.get("stav") or ""),
    )

    dopyt_id_raw = udalost.get("dopyt_id")
    dopyt_id = int(dopyt_id_raw) if str(dopyt_id_raw or "").isdigit() else None

    vysledok = uloz_podklad_do_databazy(
        odberatel=partner,
        sluzba=sluzba,
        krajina_text=krajina_kod,
        datum_akcie=datum_akcie,
        hodiny=hodiny,
        km=km,
        cesta_h=cesta_h,
        ubytovanie=ubyt,
        suma_sluzby=zakladna_cena,
        suma_cestovne=_num(naklady.get("celkom_naklady"), 0.0),
        poznamka=str(udalost.get("text") or udalost.get("predmet") or ""),
        dopyt_id=dopyt_id,
        parovaci_kluc=parovaci_kluc,
        zona=zona,
    )
    _uloz_json_export_podkladov()
    return vysledok


def set_cell_background(cell: Any, hex_color: str) -> None:
    """Nastaví hexadecimálne pozadie bunky vo Word tabuľke."""
    if not DOCX_AVAILABLE:
        return
    tcPr = cell._tc.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    tcPr.append(shd)


def generovat_word_protokol(json_data: dict[str, Any]) -> io.BytesIO:
    """
    Vygeneruje robustný, profesionálne naformátovaný .docx protokol
    pre internú fakturáciu, podklady pre iDoklady a účtovné podklady.
    """
    if not DOCX_AVAILABLE:
        raise RuntimeError("Knižnica python-docx nie je nainštalovaná.")

    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
        section.left_margin = Inches(0.8)
        section.right_margin = Inches(0.8)

    krajina = str(json_data.get("Krajina") or "SR").upper()
    is_cz = _is_cz_region(krajina) or str(json_data.get("Mena") or "").upper() == "CZK"

    mena = "CZK" if is_cz else "EUR"
    entita_nazov = "Etien Institut s.r.o. (ČR)" if is_cz else "PhDr. Štefan Šarközy (SR)"

    p_title = doc.add_paragraph()
    run_title = p_title.add_run("VÝKAZ ODBORNEJ ČINNOSTI A CESTOVNÝCH NÁHRAD")
    run_title.font.name = "Arial"
    run_title.font.size = Pt(15)
    run_title.font.bold = True
    run_title.font.color.rgb = RGBColor(30, 58, 138)
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    p_sub = doc.add_paragraph()
    run_sub = p_sub.add_run(f"Oficiálny účtovný podklad (iDoklady / evidencia) / {entita_nazov}")
    run_sub.font.name = "Arial"
    run_sub.font.size = Pt(10)
    run_sub.font.italic = True
    run_sub.font.color.rgb = RGBColor(100, 116, 139)
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_paragraph()

    box_table = doc.add_table(rows=1, cols=2)
    box_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    box_table.autofit = False
    cells = box_table.rows[0].cells
    cells[0].width = Inches(3.3)
    cells[1].width = Inches(3.3)

    p_dod = cells[0].paragraphs[0]
    p_dod.add_run("DODÁVATEĽ / ENTITA:\n").bold = True
    p_dod.add_run(f"{entita_nazov}\n")
    p_dod.add_run(f"Dátum akcie: {json_data.get('DatumAkcie') or json_data.get('datum') or 'Nezadaný'}\n")

    p_odb = cells[1].paragraphs[0]
    p_odb.add_run("ODBERATEĽ / MIESTO:\n").bold = True
    p_odb.add_run(f"{json_data.get('OdberatelNazov') or json_data.get('odberatel') or 'Nezadaný'}\n")
    p_odb.add_run(f"Miesto / Adresa: {json_data.get('OdberatelMiesto') or json_data.get('miesto') or ''}\n")
    ico = str(json_data.get("OdberatelICO") or "Nezadané")
    if ico and ico != "Nezadané":
        p_odb.add_run(f"IČO: {ico}\n")

    set_cell_background(cells[0], "F8FAFC")
    set_cell_background(cells[1], "F8FAFC")

    doc.add_paragraph()

    table = doc.add_table(rows=1, cols=4)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    col_widths = [Inches(3.2), Inches(1.1), Inches(1.1), Inches(1.2)]

    hdr_cells = table.rows[0].cells
    headers = ["Popis položky / Služby", "Rozsah / Km", "Sadzba", f"Spolu ({mena})"]
    for i, title in enumerate(headers):
        hdr_cells[i].width = col_widths[i]
        p = hdr_cells[i].paragraphs[0]
        r = p.add_run(title)
        r.bold = True
        r.font.color.rgb = RGBColor(255, 255, 255)
        set_cell_background(hdr_cells[i], "1E3A8A")
        if i >= 1:
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    suma_sluzby = max(0.0, _num(json_data.get("SumaZaSluzby", json_data.get("suma_celkom", 0.0)), 0.0))
    cena_km = max(0.0, _num(json_data.get("CenaCestovne", 0.0), 0.0))
    cas_cesta_hod = max(0.0, _num(json_data.get("CasNaCesteHod", 0.0), 0.0))
    ubytovanie_val = max(0.0, _num(json_data.get("Ubytovanie", 0.0), 0.0))

    r1 = table.add_row().cells
    r1[0].paragraphs[0].add_run(
        str(json_data.get("PopisSluzieb") or "Odborná činnosť / Supervízia / Konzultácia")
    )
    r1[1].paragraphs[0].add_run("1 úkon")
    r1[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r1[2].paragraphs[0].add_run("-")
    r1[2].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r1[3].paragraphs[0].add_run(f"{suma_sluzby:.2f}")
    r1[3].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

    km = max(0.0, _num(json_data.get("Kilometre", 0.0), 0.0))
    if cena_km > 0 or km > 0:
        r2 = table.add_row().cells
        r2[0].paragraphs[0].add_run("Cestovné náhrady a stravné")
        r2[1].paragraphs[0].add_run(f"{km:.0f} km" if km > 0 else "Paušál")
        r2[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

        sadzba_text = f"{(cena_km / km):.2f}" if km > 0 else "-"
        r2[2].paragraphs[0].add_run(sadzba_text)
        r2[2].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

        r2[3].paragraphs[0].add_run(f"{cena_km:.2f}")
        r2[3].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

    if cas_cesta_hod > 0 or ubytovanie_val > 0:
        r3 = table.add_row().cells
        r3[0].paragraphs[0].add_run(
            f"Doplňujúce údaje: Čas na ceste {cas_cesta_hod:.1f} h | Ubytovanie {ubytovanie_val:.2f} {mena}"
        )
        r3[1].paragraphs[0].add_run(f"{cas_cesta_hod:.1f} h")
        r3[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
        r3[2].paragraphs[0].add_run("-")
        r3[2].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
        r3[3].paragraphs[0].add_run(f"{ubytovanie_val:.2f}")
        r3[3].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

    doc.add_paragraph()

    celkom = round(suma_sluzby + cena_km + ubytovanie_val, 2)
    p_sum = doc.add_paragraph()
    p_sum.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_sum.add_run("CELKOVÁ SUMA NA ÚHRADU: ").bold = True
    r_sum_val = p_sum.add_run(f"{celkom:.2f} {mena}")
    r_sum_val.bold = True
    r_sum_val.font.size = Pt(14)
    r_sum_val.font.color.rgb = RGBColor(30, 58, 138)

    poznamka = str(json_data.get("Poznamka") or "").strip()
    if poznamka:
        doc.add_paragraph()
        p_poz = doc.add_paragraph()
        p_poz.add_run("Poznámka / Kazuistika k výjazdu:\n").bold = True
        p_poz.add_run(poznamka)

    file_stream = io.BytesIO()
    doc.save(file_stream)
    file_stream.seek(0)
    return file_stream


def render() -> None:
    st.header("💶 Hlavný Ekonom & Financmajster (SR / ČR • iDoklady)")
    st.caption(
        "Centrálny finančný modul pre SR (EUR) aj ČR (CZK): podklady & predfaktúry pre iDoklady, "
        "cestovné náhrady, stravné, čas na ceste, ubytovanie, 4-zónový semafor & Word protokoly (2026)."
    )

    financmajster = FinancmajsterEngine()

    kurz_col1, kurz_col2 = st.columns([1.4, 2.6])
    with kurz_col1:
        zadany_kurz = st.number_input(
            "Kurz CZK / EUR (pre konsolidáciu):",
            min_value=1.0,
            max_value=100.0,
            value=float(financmajster.get_exchange_rate()),
            step=0.1,
            format="%.2f",
            key="financmajster_czk_rate_input",
        )
        akt_kurz = financmajster.set_exchange_rate(zadany_kurz)
    with kurz_col2:
        st.info(
            f"Aktuálny konsolidačný kurz: **1 EUR = {akt_kurz:.2f} CZK** "
            "(používa sa na prepočet sumy v CZK do konsolidovaného prehľadu v EUR)."
        )

    tab_prehlad, tab_analytika, tab_kalkulacka = st.tabs(
        [
            "💰 Zoznam, iDoklady & Word protokoly",
            "📊 Finančná analytika & Konsolidácia",
            "🧮 Pokročilá kalkulačka & Podklad (SR vs ČR)",
        ]
    )

    with tab_prehlad:
        try:
            with get_connection() as conn:
                cur = conn.cursor()
                _ensure_faktury_schema(cur)
                df = pd.read_sql("SELECT * FROM vnutorne_faktury ORDER BY id DESC", conn)
        except Exception as e:
            df = pd.DataFrame()
            st.error(f"Chyba pri načítaní databázy: {e}")

        if df.empty:
            st.info("Zatiaľ nie sú zaevidované žiadne finančné podklady v databáze.")
        else:
            if st.button("💾 Exportovať JSON podklady pre iDoklady", key="btn_export_idoklady_tab1"):
                cesta = _uloz_json_export_podkladov()
                st.success(f"JSON podklady uložené do: {cesta}")

            st.subheader("📋 Pripravené podklady / predfaktúry pre iDoklady a účtovníctvo")
            for idx, row in df.iterrows():
                rec_id = int(_num(row.get("id"), idx + 1))
                odberatel = str(row.get("odberatel") or "Odberateľ")
                suma_celkom = _num(row.get("suma_celkom"), 0.0)
                mena_row = str(row.get("mena") or "EUR")
                entita_row = str(row.get("entita") or "SR")
                popis_row = str(row.get("popis_sluzieb") or "-")
                datum_gen = str(row.get("datum_generovania") or "-")
                stav_row = str(row.get("stav_podkladu") or "PRIPRAVENÉ_PRE_IDOKLADY")

                zona_r, chyby_r = _urci_zonu_podkladu(
                    odberatel=odberatel,
                    suma_celkom=suma_celkom,
                    datum_akcie=datum_gen,
                    popis_sluzieb=popis_row,
                    stav_podkladu=stav_row,
                )
                z_badge = {"ČERVENÁ": "🔴", "ORANŽOVÁ": "🟠", "ŽLTÁ": "🟡", "ZELENÁ": "🟢"}.get(zona_r, "🟡")

                with st.expander(f"{z_badge} Podklad #{rec_id} | {odberatel} ({suma_celkom:.2f} {mena_row})"):
                    if chyby_r:
                        st.warning(f"🟠 Chýba údaj: {', '.join(chyby_r)}")
                    col_a, col_b = st.columns(2)
                    with col_a:
                        st.markdown(f"**Právna entita / iDoklady:** `{entita_row}` (`{mena_row}`)")
                        st.markdown(f"**Popis služieb:** {popis_row}")
                    with col_b:
                        st.markdown(f"**Celková suma:** `{suma_celkom:.2f} {mena_row}`")
                        st.markdown(f"**Dátum vygenerovania:** {datum_gen} | **Stav:** `{stav_row}`")

                    st.markdown("**Správa stavu a bezpečné odstránenie podkladu:**")
                    stav_moznosti = list(_STAVY_PODKLADU)
                    if stav_row not in stav_moznosti:
                        stav_moznosti.insert(0, stav_row)

                    col_st1, col_st2 = st.columns([2, 1])
                    with col_st1:
                        vybrany_stav = st.selectbox(
                            "Stav podkladu / iDoklady:",
                            stav_moznosti,
                            index=stav_moznosti.index(stav_row),
                            key=f"stav_sel_{rec_id}_{idx}",
                        )
                    with col_st2:
                        st.write("")
                        st.write("")
                        if st.button("🔄 Uložiť stav", key=f"btn_stav_{rec_id}_{idx}", use_container_width=True):
                            if aktualizuj_stav_podkladu(rec_id, vybrany_stav):
                                st.success(f"Stav podkladu #{rec_id} bol aktualizovaný na `{vybrany_stav}`.")
                                st.rerun()
                            else:
                                st.error(f"Podklad #{rec_id} sa nepodarilo aktualizovať.")

                    potvrd_mazanie = st.checkbox(
                        f"Potvrdzujem trvalé odstránenie podkladu #{rec_id} ({odberatel})",
                        value=False,
                        key=f"potvrd_zmaz_{rec_id}_{idx}",
                    )
                    if st.button(
                        f"🗑️ Odstrániť podklad #{rec_id}",
                        key=f"btn_zmaz_{rec_id}_{idx}",
                        disabled=not potvrd_mazanie,
                    ):
                        if zmaz_podklad_z_databazy(rec_id):
                            st.success(f"Podklad #{rec_id} bol odstránený z databázy.")
                            st.rerun()
                        else:
                            st.error(f"Podklad #{rec_id} sa nepodarilo odstrániť.")

                    raw_payload = row.get("json_payload")
                    if raw_payload and pd.notna(raw_payload):
                        try:
                            json_data = json.loads(str(raw_payload))
                            if not isinstance(json_data, dict):
                                json_data = {}
                        except Exception:
                            json_data = {}
                    else:
                        json_data = {}

                    json_data.setdefault("OdberatelNazov", odberatel)
                    json_data.setdefault("SumaZaSluzby", suma_celkom)
                    json_data.setdefault("Mena", mena_row)
                    json_data.setdefault("Krajina", entita_row)
                    json_data.setdefault("PopisSluzieb", popis_row)

                    idoklady_podklad = zostav_idoklady_podklad(json_data)
                    with st.expander("🧾 Podklad / JSON štruktúra pre iDoklady (SR & ČR)"):
                        st.json(idoklady_podklad)

                    if DOCX_AVAILABLE:
                        try:
                            docx_stream = generovat_word_protokol(json_data)
                            safe_odb = (
                                "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in odberatel).strip("_")
                                or "odberatel"
                            )
                            st.download_button(
                                label=f"💾 Stiahnuť Word protokol (.docx) #{rec_id}",
                                data=docx_stream,
                                file_name=f"Uctovny_Protokol_{rec_id}_{safe_odb}.docx",
                                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                key=f"dl_fin_{rec_id}_{idx}",
                            )
                        except Exception as e:
                            st.warning(f"Nepodarilo sa vygenerovať Word protokol: {e}")
                    else:
                        st.warning("Knižnica python-docx nie je k dispozícii.")

    with tab_analytika:
        st.subheader("📊 Konsolidovaný prehľad príjmov (SR & ČR)")
        try:
            with get_connection() as conn:
                cur = conn.cursor()
                _ensure_faktury_schema(cur)
                df_analytika = pd.read_sql(
                    "SELECT entita, mena, SUM(suma_celkom) as celkovo, COUNT(id) as pocet "
                    "FROM vnutorne_faktury GROUP BY entita, mena",
                    conn,
                )

            if not df_analytika.empty:
                st.dataframe(df_analytika, use_container_width=True)

                kurz_akt = financmajster.get_exchange_rate()
                total_eur = 0.0
                for _, r in df_analytika.iterrows():
                    val = _num(r.get("celkovo"), 0.0)
                    if str(r.get("mena") or "").upper() == "CZK":
                        total_eur += val / kurz_akt
                    else:
                        total_eur += val
                st.metric(
                    f"Celkový obrat praxe (konsolidovaný v EUR pri kurze {kurz_akt:.2f})",
                    f"{total_eur:,.2f} EUR",
                )
            else:
                st.info("Zatiaľ žiadne dáta na analytické vyhodnotenie.")
        except Exception as e:
            st.info(f"Analytické dáta sa zatiaľ nepodarilo načítať ({e}).")

    with tab_kalkulacka:
        st.subheader("🧮 Pokročilá kalkulačka & podklad pre iDoklady (SR vs ČR)")

        col1, col2, col3 = st.columns(3)
        with col1:
            zvolena_krajina = st.selectbox(
                "Jurisdikcia (iDoklady SR / ČR):",
                ["Slovensko (SR)", "Česká republika (ČR)"],
                key="calc_krajina",
            )
            zvolena_sluzba = st.selectbox(
                "Typ odbornej služby:",
                [
                    "Supervízia",
                    "Krízová intervencia",
                    "Vzdelávanie / Kurz",
                    "Konzultácia v teréne",
                    "Reflektujúci tím",
                ],
                key="calc_sluzba",
            )
        with col2:
            partner_calc = st.text_input(
                "Partner / odberateľ:",
                placeholder="Napr. DSS Partizánske, Brno...",
                key="calc_partner",
            )
            datum_calc = st.date_input("Dátum akcie:", value=dt.date.today(), key="calc_datum")
        with col3:
            km_in = st.text_input("Najazdené kilometre (km):", value="80.0", key="calc_km")
            hodiny_in = st.text_input("Trvanie úkonu (hodiny):", value="6.0", key="calc_hod")

        c_d1, c_d2 = st.columns(2)
        cas_cesta_in = c_d1.text_input("Čas na ceste (hodiny):", value="1.5", key="calc_cesta")
        ubyt_in = c_d2.text_input("Ubytovanie (v mene jurisdikcie):", value="0.0", key="calc_ubyt")

        km_vstup = max(0.0, _num(km_in, 80.0))
        hodiny_vstup = max(0.5, _num(hodiny_in, 6.0))
        cas_cesta_calc = max(0.0, _num(cas_cesta_in, 1.5))
        ubyt_calc = max(0.0, _num(ubyt_in, 0.0))

        navrh = financmajster.navrhni_podla_partnera(partner_calc)
        if navrh:
            st.info(
                f"🧠 **Návrh podľa partnera (`{navrh['partner']}`):** "
                f"služba **{navrh['sluzba']}**, priemer **{_num(navrh['hodiny'], 6.0):.1f} h**, krajina **{navrh['krajina']}**."
            )

        audit = financmajster.vyhodnot_pravidla_a_spojenia(
            date_obj=datum_calc,
            hours=hodiny_vstup,
            service_type=zvolena_sluzba,
            travel_hours=cas_cesta_calc,
            accommodation=ubyt_calc,
            partner_text=partner_calc,
        )
        for sp in audit["spojenia"]:
            st.info(f"🔗 **Spájanie výjazdov / prepojenie:** {sp}")
        for w in audit["warnings"]:
            st.warning(w)

        zakladna_cena, mena = financmajster.get_service_price(zvolena_sluzba, zvolena_krajina)
        naklady = financmajster.calculate_travel_and_per_diem(
            country=zvolena_krajina,
            km=km_vstup,
            hours=hodiny_vstup,
            travel_hours=cas_cesta_calc,
            accommodation=ubyt_calc,
        )
        celkova_suma = round(zakladna_cena + _num(naklady["celkom_naklady"], 0.0), 2)

        zona_calc, chyby_calc = _urci_zonu_podkladu(
            odberatel=partner_calc,
            suma_celkom=celkova_suma,
            datum_akcie=datum_calc.strftime("%Y-%m-%d"),
            popis_sluzieb=zvolena_sluzba,
            requires_override=bool(audit["requires_override"]),
        )
        if zona_calc == "ORANŽOVÁ":
            st.warning(
                f"🟠 **Oranžová zóna:** Doplňte **{', '.join(chyby_calc)}** – po doplnení automaticky prejde do žltej."
            )
        elif zona_calc == "ČERVENÁ":
            st.error("🔴 **Červená zóna:** Vyžaduje vašu pozornosť / potvrdenie výnimky.")
        else:
            st.info("🟡 **Žltá zóna:** Kalkulácia je pripravená; môžete ju uložiť ako podklad pre iDoklady.")

        potvrd_calc = True
        if audit["requires_override"] or zona_calc == "ČERVENÁ":
            potvrd_calc = st.checkbox(
                "🔓 Potvrdzujem výnimku pre tento výpočet / podklad (posledné slovo mám ja)",
                value=False,
                key="calc_override",
            )

        col_btn1, col_btn2 = st.columns(2)
        with col_btn1:
            calc_clicked = st.button("🧮 Vypočítať finálnu kalkuláciu", key="btn_calc", use_container_width=True)
        with col_btn2:
            uloz_podklad_clicked = st.button(
                "🟢 Uložiť podklad pre iDoklady",
                key="btn_uloz_podklad_idoklady",
                use_container_width=True,
                type="primary",
            )

        if calc_clicked or uloz_podklad_clicked:
            if (audit["requires_override"] or zona_calc == "ČERVENÁ") and not potvrd_calc:
                st.error(
                    "Pre potvrdenie výpočtu / podkladu s výnimkou je potrebné tvoje zaškrtnutie (posledné slovo máš ty)."
                )
            elif uloz_podklad_clicked and not str(partner_calc or "").strip():
                st.error("🟠 Chýba údaj: zadajte partnera / odberateľa pred uložením podkladu pre iDoklady.")
            else:
                kraj_kod = "ČR" if _is_cz_region(zvolena_krajina) else "SR"
                financmajster.uloz_interakciu_partnera(partner_calc, zvolena_sluzba, hodiny_vstup, kraj_kod)

                st.success(f"Aplikovaná legislatíva: {naklady['legislativa']}")
                st.markdown(
                    f"""
- **Cena za odbornú službu ({zvolena_sluzba}):** {zakladna_cena:.2f} {mena}
- **Stravné:** {_num(naklady['stravne']):.2f} {mena}
- **Cestovné za km:** {_num(naklady['cestovne_km']):.2f} {mena}
- **Čas na ceste:** {_num(naklady['cas_na_ceste']):.2f} {mena}
- **Ubytovanie:** {_num(naklady['ubytovanie']):.2f} {mena}
- **CELKOVÁ SUMA NA PODKLAD / FAKTÚRU:** **{celkova_suma:.2f} {mena}**
                    """
                )

                if uloz_podklad_clicked:
                    vysledok_podkladu = uloz_podklad_do_databazy(
                        odberatel=partner_calc.strip(),
                        sluzba=zvolena_sluzba,
                        krajina_text=zvolena_krajina,
                        datum_akcie=datum_calc,
                        hodiny=hodiny_vstup,
                        km=km_vstup,
                        cesta_h=cas_cesta_calc,
                        ubytovanie=ubyt_calc,
                        suma_sluzby=zakladna_cena,
                        suma_cestovne=_num(naklady["celkom_naklady"], 0.0),
                        poznamka=f"Kalkulácia z modulu fakturácie ({zvolena_krajina} / {mena})",
                        zona="ZELENÁ",
                    )
                    _uloz_json_export_podkladov()
                    st.success(
                        f"🟢 Podklad #{vysledok_podkladu['podklad_id'] or ''} pre **iDoklady** ({vysledok_podkladu['entita']}, "
                        f"{celkova_suma:.2f} {mena}) bol uložený."
                    )
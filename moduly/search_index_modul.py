# ==============================================================================
# moduly/search_index_modul.py - VYHĽADÁVANIE DOPYTOV
# FTS5 so sidecar indexom. Zdrojová tabuľka dopyty ostáva len na čítanie.
# Pri nedostupnom FTS5 sa použije bezpečný fallback a normalizácia diakritiky.
# ==============================================================================

from __future__ import annotations

import os
import sqlite3
import unicodedata
from typing import Any

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREDVOLENA_DB = os.path.join(BASE_DIR, "asistent.db")

HLADANE_STLPCE = (
    "id",
    "miesto",
    "org",
    "sluzby",
    "datum_akcie",
    "stav",
    "poznamka",
    "text",
    "predmet",
    "email",
    "telefon",
    "meno",
)


def bez_diakritiky(text: Any) -> str:
    rozlozeny = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(znak for znak in rozlozeny if not unicodedata.combining(znak)).lower().strip()


def _db_cesta(db_path: str | None = None) -> str:
    if db_path:
        return db_path
    try:
        from databaze import DB_PATH

        return str(DB_PATH)
    except Exception:
        return PREDVOLENA_DB


def _index_cesta(db_path: str | None = None) -> str:
    return _db_cesta(db_path) + ".search.db"


def _zdroj(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(_db_cesta(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _index(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(_index_cesta(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def fts5_dostupne(db_path: str | None = None) -> bool:
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(obsah)")
        return True
    except sqlite3.Error:
        return False
    finally:
        conn.close()
        _ = db_path


def _riadok_text(riadok: sqlite3.Row | dict[str, Any]) -> str:
    data = dict(riadok)
    casti = [bez_diakritiky(data.get(stlpec)) for stlpec in HLADANE_STLPCE if stlpec != "id"]
    return " ".join(c for c in casti if c)


def obnov_index(db_path: str | None = None) -> dict[str, Any]:
    """Zostaví sidecar FTS index. Zdrojovú DB nemení."""
    zdroj = _zdroj(db_path)
    try:
        try:
            riadky = zdroj.execute("SELECT * FROM dopyty").fetchall()
        except sqlite3.Error:
            return {"ok": False, "fts": False, "pocet": 0, "dovod": "Tabuľka dopyty nie je dostupná."}
    finally:
        zdroj.close()

    if not fts5_dostupne():
        return {"ok": True, "fts": False, "pocet": len(riadky), "dovod": "FTS5 nie je dostupné, použije sa fallback."}

    conn = _index(db_path)
    try:
        conn.execute("DROP TABLE IF EXISTS dopyty_fts")
        conn.execute(
            "CREATE VIRTUAL TABLE dopyty_fts USING fts5(dopyt_id UNINDEXED, obsah, tokenize='unicode61')"
        )
        for riadok in riadky:
            conn.execute(
                "INSERT INTO dopyty_fts (dopyt_id, obsah) VALUES (?, ?)",
                (str(riadok["id"]), _riadok_text(riadok)),
            )
        conn.commit()
        return {"ok": True, "fts": True, "pocet": len(riadky), "dovod": ""}
    except sqlite3.Error as exc:
        return {"ok": False, "fts": False, "pocet": 0, "dovod": f"FTS index sa nepodarilo obnoviť: {type(exc).__name__}"}
    finally:
        conn.close()


def _fallback_hladaj(dotaz: str, db_path: str | None, limit: int) -> list[dict[str, Any]]:
    needle = bez_diakritiky(dotaz)
    if not needle:
        return []
    zdroj = _zdroj(db_path)
    try:
        try:
            riadky = zdroj.execute("SELECT * FROM dopyty ORDER BY id DESC").fetchall()
        except sqlite3.Error:
            return []
    finally:
        zdroj.close()
    vysledky: list[dict[str, Any]] = []
    for riadok in riadky:
        if needle in _riadok_text(riadok):
            vysledky.append(dict(riadok))
        if len(vysledky) >= limit:
            break
    return vysledky


def stav_indexu(db_path: str | None = None) -> dict[str, Any]:
    """Stručný stav sidecar indexu. Zdrojovú DB nemení."""
    fts = fts5_dostupne(db_path)
    sidecar = _index_cesta(db_path)
    pocet = 0
    if fts and os.path.isfile(sidecar):
        conn = _index(db_path)
        try:
            riadok = conn.execute("SELECT COUNT(*) AS n FROM dopyty_fts").fetchone()
            pocet = int((riadok["n"] if riadok is not None else 0) or 0)
        except sqlite3.Error:
            pocet = 0
        finally:
            conn.close()
    if pocet <= 0:
        zdroj = _zdroj(db_path)
        try:
            try:
                riadok = zdroj.execute("SELECT COUNT(*) AS n FROM dopyty").fetchone()
                pocet = int((riadok["n"] if riadok is not None else 0) or 0)
            except sqlite3.Error:
                pocet = 0
        finally:
            zdroj.close()
    rezim = "FTS5" if fts else "fallback"
    return {
        "ok": True,
        "fts": fts,
        "fallback": not fts,
        "sidecar": os.path.basename(sidecar),
        "pocet": pocet,
        "popis": f"Index: {rezim} · {pocet} záznamov · sidecar {os.path.basename(sidecar)}",
    }


def _zoznam_dopytov(
    *,
    db_path: str | None,
    filter_stav: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    zdroj = _zdroj(db_path)
    try:
        try:
            if filter_stav and filter_stav != "VŠETKY":
                riadky = zdroj.execute(
                    "SELECT * FROM dopyty WHERE stav = ? ORDER BY id DESC LIMIT ?",
                    (str(filter_stav), int(limit)),
                ).fetchall()
            else:
                riadky = zdroj.execute(
                    "SELECT * FROM dopyty ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        except sqlite3.Error:
            return []
    finally:
        zdroj.close()
    return [dict(r) for r in riadky]


def nacitaj_pre_ui(
    dotaz: str = "",
    *,
    filter_stav: str | None = None,
    limit: int = 20,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Načíta záznamy pre UI. Obnoví sidecar index, pri dopyte použije FTS/fallback."""
    limit_n = max(1, int(limit))
    stav_obnovy = obnov_index(db_path)
    index = stav_indexu(db_path)
    if stav_obnovy.get("fts") is True:
        index["fts"] = True
        index["fallback"] = False
        index["pocet"] = int(stav_obnovy.get("pocet") or index.get("pocet") or 0)
        index["popis"] = (
            f"Index: FTS5 · {index['pocet']} záznamov · sidecar {index.get('sidecar')}"
        )
    elif stav_obnovy.get("ok") is True:
        index["fts"] = False
        index["fallback"] = True
        index["pocet"] = int(stav_obnovy.get("pocet") or index.get("pocet") or 0)
        index["popis"] = (
            f"Index: fallback · {index['pocet']} záznamov · sidecar {index.get('sidecar')}"
        )
    cisty = str(dotaz or "").strip()
    if cisty:
        vysledok = hladaj_dopyty(cisty, db_path=db_path, limit=limit_n)
        zaznamy = list(vysledok.get("vysledky") or [])
        if filter_stav and filter_stav != "VŠETKY":
            zaznamy = [z for z in zaznamy if str(z.get("stav") or "") == str(filter_stav)]
        return {
            "ok": True,
            "fts": bool(vysledok.get("fts")),
            "fallback": bool(vysledok.get("fallback")),
            "vysledky": zaznamy[:limit_n],
            "dotaz": cisty,
            "index": index,
            "popis": str(index.get("popis") or ""),
        }
    zaznamy = _zoznam_dopytov(db_path=db_path, filter_stav=filter_stav, limit=limit_n)
    return {
        "ok": True,
        "fts": bool(index.get("fts")),
        "fallback": bool(index.get("fallback")),
        "vysledky": zaznamy,
        "dotaz": "",
        "index": index,
        "popis": str(index.get("popis") or ""),
    }


def hladaj_dopyty(
    dotaz: str,
    *,
    db_path: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Vyhľadá dopyty. FTS5, pri chybe fallback. Diakritika sa normalizuje."""
    cisty = str(dotaz or "").strip()
    limit_n = max(1, int(limit))
    if not cisty:
        return {"ok": True, "fts": False, "fallback": False, "vysledky": [], "dotaz": ""}

    stav = obnov_index(db_path)
    if stav.get("fts") is True:
        conn = _index(db_path)
        try:
            fts_dotaz = bez_diakritiky(cisty).replace('"', " ")
            ids = [
                int(r["dopyt_id"])
                for r in conn.execute(
                    "SELECT dopyt_id FROM dopyty_fts WHERE dopyty_fts MATCH ? LIMIT ?",
                    (fts_dotaz, limit_n),
                ).fetchall()
            ]
        except sqlite3.Error:
            ids = []
            stav = {"fts": False}
        finally:
            conn.close()
        if stav.get("fts") is True:
            zdroj = _zdroj(db_path)
            try:
                vysledky = []
                for dopyt_id in ids:
                    riadok = zdroj.execute("SELECT * FROM dopyty WHERE id = ?", (dopyt_id,)).fetchone()
                    if riadok is not None:
                        vysledky.append(dict(riadok))
            except sqlite3.Error:
                vysledky = []
            finally:
                zdroj.close()
            return {
                "ok": True,
                "fts": True,
                "fallback": False,
                "vysledky": vysledky,
                "dotaz": cisty,
            }

    return {
        "ok": True,
        "fts": False,
        "fallback": True,
        "vysledky": _fallback_hladaj(cisty, db_path, limit_n),
        "dotaz": cisty,
    }

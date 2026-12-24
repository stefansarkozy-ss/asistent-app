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

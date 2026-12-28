# ==============================================================================
# moduly/reset_dat_modul.py - BEZPEČNÝ RESET TESTOVACÍCH DÁT
# Predvolene dry-run. Mazanie až po zálohe a výslovnom potvrdení.
# Do logu idú len počty a cesty záloh, nie obsah správ.
# ==============================================================================

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import datetime
from typing import Any

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREDVOLENA_DB = os.path.join(BASE_DIR, "asistent.db")
ZALOHY_DIR = os.path.join(BASE_DIR, "zalohy_db")
ARCHIVE_DIR = os.path.join(BASE_DIR, "Archív")
ARCHIVE_DIR_ASCII = os.path.join(BASE_DIR, "Archiv")

TABULKY_RESET = (
    "dopyty",
    "kniha_jazd",
    "vyjazdy",
    "vnutorne_faktury",
    "outbox_queue",
    "sondar_history",
    "gcal_vazby",
)

ARCHIVNE_SUBORY = (
    "dirigent_rozhodnutia.json",
    "vstup_brana_stav.json",
)

SESSION_KLUCE_RESET = (
    "calendar_payload_hash",
    "calendar_etag",
    "dispatch_policy_vysledok",
    "etien_evolve_pamet",
    "etien_retazec_vysledok",
    "etien_retazec_navrh_pripraveny",
    "dispatch_kolizia_ignorovana",
    "dispatch_kolizia_poznamka",
    "dispatch_kolizia_sig",
    "dispatch_upravit_termin",
    "dirigent_cache_token",
    "db_query_df",
    "db_query_index_stav",
)


def _db_cesta(db_path: str | None = None) -> str:
    if db_path:
        return db_path
    try:
        from databaze import DB_PATH

        return str(DB_PATH)
    except Exception:
        return PREDVOLENA_DB


def _archiv_priecinky(archiv_dir: str | None = None) -> list[str]:
    if archiv_dir:
        return [archiv_dir] if os.path.isdir(archiv_dir) else []
    cesty = []
    for cesta in (ARCHIVE_DIR, ARCHIVE_DIR_ASCII):
        if os.path.isdir(cesta) and cesta not in cesty:
            cesty.append(cesta)
    return cesty


def _sidecar_cesty(db_path: str) -> list[str]:
    cesty = [
        db_path + ".search.db",
        db_path + ".runtime.db",
        db_path + ".audit.jsonl",
    ]
    if os.path.abspath(db_path) == os.path.abspath(PREDVOLENA_DB):
        cesty.append(os.path.join(BASE_DIR, "logs", "outbox_audit.jsonl"))
    return cesty


def _tabulky(conn: sqlite3.Connection) -> set[str]:
    return {
        str(r[0])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    }


def _pocet(conn: sqlite3.Connection, tabulka: str) -> int:
    try:
        riadok = conn.execute(f"SELECT COUNT(*) FROM {tabulka}").fetchone()
        return int(riadok[0] if riadok else 0)
    except sqlite3.Error:
        return 0


def _velkost(cesta: str) -> int:
    try:
        return int(os.path.getsize(cesta))
    except OSError:
        return 0


def _povinna_zaloha_zdroje(
    db_path: str,
    *,
    archiv_dir: str | None = None,
    zalohy_dir: str | None = None,
) -> list[dict[str, Any]]:
    """Zdroje, ktoré sa pred resetom musia zálohovať. Obsah súborov sa nečíta."""
    koren_zaloh = zalohy_dir or ZALOHY_DIR
    zdroje = [
        {"kluc": "asistent.db", "cesta": db_path, "ciel_nazov": os.path.basename(db_path), "typ": "subor"},
        {
            "kluc": "asistent.db.search.db",
            "cesta": db_path + ".search.db",
            "ciel_nazov": os.path.basename(db_path) + ".search.db",
            "typ": "subor",
        },
        {
            "kluc": "asistent.db.runtime.db",
            "cesta": db_path + ".runtime.db",
            "ciel_nazov": os.path.basename(db_path) + ".runtime.db",
            "typ": "subor",
        },
        {
            "kluc": "logs/outbox_audit.jsonl",
            "cesta": os.path.join(BASE_DIR, "logs", "outbox_audit.jsonl")
            if os.path.abspath(db_path) == os.path.abspath(PREDVOLENA_DB)
            else db_path + ".outbox_audit.jsonl",
            "ciel_nazov": "outbox_audit.jsonl",
            "typ": "subor",
        },
        {
            "kluc": "zalohy_db",
            "cesta": koren_zaloh,
            "ciel_nazov": "predchadzajuce_zalohy",
            "typ": "priecinok",
        },
    ]
    audit_sidecar = db_path + ".audit.jsonl"
    if os.path.isfile(audit_sidecar):
        zdroje.append(
            {
                "kluc": "asistent.db.audit.jsonl",
                "cesta": audit_sidecar,
                "ciel_nazov": os.path.basename(db_path) + ".audit.jsonl",
                "typ": "subor",
            }
        )
    archivne = _archiv_priecinky(archiv_dir)
    if not archivne and archiv_dir:
        archivne = [archiv_dir]
    if not archivne:
        archivne = [ARCHIVE_DIR]
    for nazov in ARCHIVNE_SUBORY:
        najdeny = ""
        for priecinok in archivne:
            kandidat = os.path.join(priecinok, nazov)
            if os.path.isfile(kandidat):
                najdeny = kandidat
                break
        zdroje.append(
            {
                "kluc": f"Archív/{nazov}",
                "cesta": najdeny or os.path.join(archivne[0], nazov),
                "ciel_nazov": f"{os.path.basename(archivne[0])}_{nazov}",
                "typ": "subor",
            }
        )
    return zdroje


def plan_zalohy(
    db_path: str | None = None,
    *,
    archiv_dir: str | None = None,
    zalohy_dir: str | None = None,
) -> dict[str, Any]:
    """Pripraví zoznam súborov zálohy. Nič nekopíruje a nič nemaže."""
    cesta = _db_cesta(db_path)
    polozky: list[dict[str, Any]] = []
    for zdroj in _povinna_zaloha_zdroje(cesta, archiv_dir=archiv_dir, zalohy_dir=zalohy_dir):
        existuje = os.path.isfile(zdroj["cesta"]) if zdroj["typ"] == "subor" else os.path.isdir(zdroj["cesta"])
        pocet_vnorenych = 0
        if zdroj["typ"] == "priecinok" and existuje:
            try:
                pocet_vnorenych = len(os.listdir(zdroj["cesta"]))
            except OSError:
                pocet_vnorenych = 0
        polozky.append(
            {
                "kluc": zdroj["kluc"],
                "cesta": zdroj["cesta"],
                "ciel_nazov": zdroj["ciel_nazov"],
                "typ": zdroj["typ"],
                "existuje": existuje,
                "velkost": _velkost(zdroj["cesta"]) if zdroj["typ"] == "subor" and existuje else 0,
                "pocet_poloziek": pocet_vnorenych,
            }
        )
    return {
        "db": cesta,
        "ciel_vzor": "zalohy_db/reset_YYYYMMDD_HHMMSS/",
        "polozky": polozky,
        "pripravene": [p["kluc"] for p in polozky if p["existuje"]],
        "chybajuce": [p["kluc"] for p in polozky if not p["existuje"]],
    }


def nahlad_resetu(
    db_path: str | None = None,
    archiv_dir: str | None = None,
    zalohy_dir: str | None = None,
) -> dict[str, Any]:
    """Vráti počty záznamov na vyčistenie. Nič nemaže."""
    cesta = _db_cesta(db_path)
    pocty: dict[str, int] = {}
    if os.path.isfile(cesta):
        conn = sqlite3.connect(cesta, timeout=30)
        try:
            existujuce = _tabulky(conn)
            for tabulka in TABULKY_RESET:
                pocty[tabulka] = _pocet(conn, tabulka) if tabulka in existujuce else 0
        finally:
            conn.close()
    sidecary = [p for p in _sidecar_cesty(cesta) if os.path.isfile(p)]
    archiv = []
    for priecinok in _archiv_priecinky(archiv_dir):
        for nazov in ARCHIVNE_SUBORY:
            subor = os.path.join(priecinok, nazov)
            if os.path.isfile(subor):
                archiv.append(subor)
    return {
        "db": cesta,
        "pocty": pocty,
        "sidecary": sidecary,
        "archiv": archiv,
        "zaloha": plan_zalohy(cesta, archiv_dir=archiv_dir, zalohy_dir=zalohy_dir),
        "dry_run": True,
    }


def zalohuj_pred_resetom(
    db_path: str | None = None,
    *,
    archiv_dir: str | None = None,
    zalohy_dir: str | None = None,
) -> dict[str, Any]:
    """Skopíruje DB, sidecary, archívne JSON a existujúci zalohy_db. Pôvodné súbory nemení."""
    cesta = _db_cesta(db_path)
    koren_zaloh = zalohy_dir or ZALOHY_DIR
    os.makedirs(koren_zaloh, exist_ok=True)
    plan = plan_zalohy(cesta, archiv_dir=archiv_dir, zalohy_dir=koren_zaloh)
    znacka = datetime.now().strftime("%Y%m%d_%H%M%S")
    ciel_dir = os.path.join(koren_zaloh, f"reset_{znacka}")
    os.makedirs(ciel_dir, exist_ok=True)
    zalohy: list[str] = []
    chyby: list[str] = []
    for polozka in plan.get("polozky") or []:
        if not polozka.get("existuje"):
            continue
        ciel = os.path.join(ciel_dir, str(polozka.get("ciel_nazov") or "zaloha"))
        try:
            if polozka.get("typ") == "priecinok":
                os.makedirs(ciel, exist_ok=True)
                for nazov in os.listdir(str(polozka.get("cesta"))):
                    zdroj = os.path.join(str(polozka.get("cesta")), nazov)
                    if os.path.abspath(zdroj) == os.path.abspath(ciel_dir):
                        continue
                    ciel_polozka = os.path.join(ciel, nazov)
                    if os.path.isdir(zdroj):
                        shutil.copytree(zdroj, ciel_polozka, dirs_exist_ok=True)
                    elif os.path.isfile(zdroj):
                        shutil.copy2(zdroj, ciel_polozka)
                    zalohy.append(ciel_polozka)
            else:
                shutil.copy2(str(polozka.get("cesta")), ciel)
                zalohy.append(ciel)
                if _velkost(ciel) != int(polozka.get("velkost") or 0):
                    chyby.append(str(polozka.get("kluc")))
        except OSError:
            chyby.append(str(polozka.get("kluc")))
    nahlad = nahlad_resetu(cesta, archiv_dir=archiv_dir, zalohy_dir=koren_zaloh)
    manifest = {
        "vytvorene": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "priecinok": ciel_dir,
        "pocty": nahlad.get("pocty") or {},
        "skarovane": [os.path.basename(p) for p in zalohy],
        "chybajuce_zdroje": plan.get("chybajuce") or [],
        "poznamka": "Záloha pred resetom. Partneri, .env, tokeny a connectors_modul sa nezálohujú ani nemenia.",
    }
    manifest_cesta = os.path.join(ciel_dir, "manifest.json")
    with open(manifest_cesta, "w", encoding="utf-8") as subor:
        json.dump(manifest, subor, ensure_ascii=False, indent=2)
    zalohy.append(manifest_cesta)
    if not os.path.isfile(os.path.join(ciel_dir, os.path.basename(cesta))) and os.path.isfile(cesta):
        chyby.append("asistent.db")
    return {
        "ok": not chyby,
        "priecinok": ciel_dir,
        "zalohy": zalohy,
        "plan": plan,
        "manifest": manifest_cesta,
        "chyby": chyby,
        "dovod": "" if not chyby else "Záloha je neúplná: " + ", ".join(chyby),
    }


def _vycisti_tabulky(db_path: str) -> dict[str, int]:
    zmazane: dict[str, int] = {}
    if not os.path.isfile(db_path):
        return zmazane
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        existujuce = _tabulky(conn)
        for tabulka in TABULKY_RESET:
            if tabulka not in existujuce:
                zmazane[tabulka] = 0
                continue
            pred = _pocet(conn, tabulka)
            conn.execute(f"DELETE FROM {tabulka}")
            zmazane[tabulka] = pred
        conn.commit()
        try:
            conn.execute("VACUUM")
        except sqlite3.Error:
            pass
    finally:
        conn.close()
    return zmazane


def _reset_archiv(archiv_dir: str | None = None) -> list[str]:
    upravene: list[str] = []
    for priecinok in _archiv_priecinky(archiv_dir):
        rozhodnutia = os.path.join(priecinok, "dirigent_rozhodnutia.json")
        if os.path.isfile(rozhodnutia) or priecinok in {ARCHIVE_DIR, archiv_dir}:
            os.makedirs(priecinok, exist_ok=True)
            with open(rozhodnutia, "w", encoding="utf-8") as subor:
                json.dump([], subor, ensure_ascii=False, indent=2)
            upravene.append(rozhodnutia)
        brana = os.path.join(priecinok, "vstup_brana_stav.json")
        if os.path.isfile(brana):
            with open(brana, "w", encoding="utf-8") as subor:
                json.dump({}, subor, ensure_ascii=False, indent=2)
            upravene.append(brana)
    return upravene


def _zmaz_sidecary(db_path: str) -> list[str]:
    zmazane: list[str] = []
    for sidecar in _sidecar_cesty(db_path):
        if os.path.isfile(sidecar):
            os.remove(sidecar)
            zmazane.append(sidecar)
    return zmazane


def vykonaj_reset(
    *,
    db_path: str | None = None,
    dry_run: bool = True,
    potvrdene: bool = False,
    zaloha: bool = True,
    archiv_dir: str | None = None,
    zalohy_dir: str | None = None,
) -> dict[str, Any]:
    """Vyčistí testovacie výjazdy, koncepty, outbox a lokálne indexy. Predvolene dry-run."""
    nahlad = nahlad_resetu(db_path, archiv_dir=archiv_dir, zalohy_dir=zalohy_dir)
    vysledok: dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run is not False or potvrdene is not True,
        "nahlad": nahlad,
        "zaloha": {},
        "zmazane": {},
        "archiv": [],
        "sidecary": [],
        "dovod": "",
    }
    if dry_run is not False or potvrdene is not True:
        vysledok["dovod"] = "Dry-run: nič sa nemazalo. Reset vyžaduje dry_run=False a potvrdene=True."
        return vysledok
    if not zaloha:
        vysledok["ok"] = False
        vysledok["dry_run"] = True
        vysledok["dovod"] = "Reset zastavený: záloha pred mazaním je povinná."
        return vysledok
    vysledok["zaloha"] = zalohuj_pred_resetom(
        db_path,
        archiv_dir=archiv_dir,
        zalohy_dir=zalohy_dir,
    )
    if not vysledok["zaloha"].get("ok"):
        vysledok["ok"] = False
        vysledok["dry_run"] = True
        vysledok["dovod"] = str(vysledok["zaloha"].get("dovod") or "Záloha zlyhala, reset sa nespustil.")
        return vysledok
    cesta = _db_cesta(db_path)
    vysledok["zmazane"] = _vycisti_tabulky(cesta)
    vysledok["archiv"] = _reset_archiv(archiv_dir)
    vysledok["sidecary"] = _zmaz_sidecary(cesta)
    vysledok["dry_run"] = False
    vysledok["dovod"] = "Reset dokončený po zálohe a potvrdení."
    return vysledok


def vycisti_session_kolizie(session_state: Any) -> list[str]:
    """Odstráni session kľúče, ktoré držia staré kolízie, ETag a hash."""
    odstranene: list[str] = []
    if session_state is None:
        return odstranene
    for kluc in SESSION_KLUCE_RESET:
        if kluc in session_state:
            session_state.pop(kluc, None)
            odstranene.append(kluc)
    return odstranene

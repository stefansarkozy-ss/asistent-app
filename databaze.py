# ==========================================
# databaze.py - Centrálna SQLite databáza (ETIENs Neurosystém)
# ==========================================

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from typing import Any

__all__ = [
    "get_connection",
    "init_all_tables",
    "init_db",
    "pocet_novych_dopytov",
    "vloz_dopyt",
    "zaisti_zakladne_tabulky",
]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "asistent.db")

NOVE_STLPCE_DOPYTOV = {
    "message_id": "TEXT",
    "thread_subject": "TEXT",
    "odosielatel": "TEXT",
    "predmet": "TEXT",
    "text": "TEXT",
    "org": "TEXT",
    "meno": "TEXT",
    "email": "TEXT",
    "telefon": "TEXT",
    "adresa": "TEXT",
    "popis": "TEXT",
    "zdrojovy_text": "TEXT",
    "hodiny_zdroj": "TEXT",
    "km_tam": "REAL",
    "spatocna": "INTEGER DEFAULT 1",
    "spotreba": "REAL",
    "palivo": "TEXT",
    "gcal_url": "TEXT",
    "gcal_event_id": "TEXT",
    "chybajuce_udaje": "TEXT",
    "naklady_json": "TEXT",
}

POVOLENE_POLIA = {
    "datum_vytvorenia",
    "sluzby",
    "hodiny",
    "miesto",
    "krajina",
    "datum_akcie",
    "cas",
    "cestovny_cas",
    "odchod",
    "cena_sluzby",
    "cena_cestovne",
    "ubytovanie",
    "strava",
    "km",
    "stav",
    "poznamka",
    "mena",
    "celkova_suma",
    *NOVE_STLPCE_DOPYTOV.keys(),
}

OCAKAVANE_STLPCE_DOPYTOV = {
    "datum_vytvorenia": "TEXT",
    "sluzby": "TEXT",
    "hodiny": "REAL DEFAULT 0.0",
    "miesto": "TEXT",
    "krajina": "TEXT",
    "datum_akcie": "TEXT",
    "cas": "TEXT",
    "cestovny_cas": "REAL",
    "odchod": "TEXT",
    "cena_sluzby": "REAL",
    "cena_cestovne": "REAL",
    "ubytovanie": "REAL",
    "strava": "REAL",
    "km": "REAL DEFAULT 0.0",
    "stav": "TEXT DEFAULT 'ROZPRACOVANÉ'",
    "poznamka": "TEXT",
    "mena": "TEXT DEFAULT 'EUR'",
    "celkova_suma": "REAL DEFAULT 0.0",
    **NOVE_STLPCE_DOPYTOV,
}

POVOLENE_POLIA_FAKTURY = {
    "dopyt_id",
    "datum_generovania",
    "entita",
    "odberatel",
    "popis_sluzieb",
    "suma_celkom",
    "mena",
    "stav_podkladu",
    "json_payload",
}

STLPCE_VNUTORNE_FAKTURY = {
    "dopyt_id": "INTEGER",
    "datum_generovania": "TEXT",
    "entita": "TEXT",
    "odberatel": "TEXT",
    "popis_sluzieb": "TEXT",
    "suma_celkom": "REAL DEFAULT 0.0",
    "mena": "TEXT DEFAULT 'EUR'",
    "stav_podkladu": "TEXT DEFAULT 'PRIPRAVENÉ'",
    "json_payload": "TEXT",
    "parovaci_kluc": "TEXT",
    "idoklady_stav": "TEXT",
    "zona": "TEXT",
}

STLPCE_PARTNERI = {
    "ico": "TEXT",
    "dic": "TEXT",
    "nazov": "TEXT",
    "adresa": "TEXT",
    "krajina": "TEXT",
    "zdroj": "TEXT",
    "datum_pridania": "TEXT",
}

STLPCE_KNIHA_JAZD = {
    "dopyt_id": "INTEGER",
    "datum_jazdy": "TEXT",
    "cas_odchodu": "TEXT",
    "cas_prichodu": "TEXT",
    "vychodisko": "TEXT",
    "ciel": "TEXT",
    "krajina": "TEXT",
    "ucel": "TEXT",
    "km": "REAL DEFAULT 0.0",
    "spatocna": "INTEGER DEFAULT 1",
    "spotreba": "REAL DEFAULT 8.3",
    "palivo": "TEXT DEFAULT 'nafta'",
    "cena_paliva": "REAL DEFAULT 0.0",
    "naklad_palivo": "REAL DEFAULT 0.0",
    "nahrada_km": "REAL DEFAULT 0.0",
    "mena": "TEXT DEFAULT 'EUR'",
    "stav": "TEXT DEFAULT 'AUTOMATICKY'",
    "poznamka": "TEXT",
}


def get_connection() -> sqlite3.Connection:
    """Vráti pripojenie do SQLite databázy s bezpečnostným timeoutom."""
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000")
    except sqlite3.Error:
        pass
    return conn


def _existujuce_stlpce(conn: sqlite3.Connection, tabulka: str) -> set[str]:
    return {riadok[1] for riadok in conn.execute(f"PRAGMA table_info({tabulka})")}


def _dopln_stlpce(conn: sqlite3.Connection, tabulka: str, stlpce: dict[str, str]) -> None:
    existujuce = _existujuce_stlpce(conn, tabulka)
    for nazov, typ in stlpce.items():
        if nazov not in existujuce:
            conn.execute(f"ALTER TABLE {tabulka} ADD COLUMN {nazov} {typ}")


def _zaisti_vnutorne_faktury(conn: sqlite3.Connection) -> None:
    """Vytvorí chýbajúcu tabuľku vnutorne_faktury a doplní stĺpce. Riadky nemení."""
    existujuce = _existujuce_stlpce(conn, "vnutorne_faktury")
    if not existujuce:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vnutorne_faktury (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dopyt_id INTEGER,
                datum_generovania TEXT,
                entita TEXT,
                odberatel TEXT,
                popis_sluzieb TEXT,
                suma_celkom REAL DEFAULT 0.0,
                mena TEXT DEFAULT 'EUR',
                stav_podkladu TEXT DEFAULT 'PRIPRAVENÉ',
                json_payload TEXT,
                parovaci_kluc TEXT,
                idoklady_stav TEXT,
                zona TEXT
            )
            """
        )
    _dopln_stlpce(conn, "vnutorne_faktury", STLPCE_VNUTORNE_FAKTURY)


def _zaisti_partnerov(conn: sqlite3.Connection) -> None:
    """Vytvorí chýbajúcu tabuľku partneri a doplní stĺpce. Riadky nemení."""
    existujuce = _existujuce_stlpce(conn, "partneri")
    if not existujuce:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS partneri (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ico TEXT,
                dic TEXT,
                nazov TEXT,
                adresa TEXT,
                krajina TEXT,
                zdroj TEXT,
                datum_pridania TEXT
            )
            """
        )
    _dopln_stlpce(conn, "partneri", STLPCE_PARTNERI)


def zaisti_zakladne_tabulky() -> None:
    """Idempotentne vytvorí chýbajúce dopyty, vnutorne_faktury a partneri. Existujúce riadky nemení."""
    conn = get_connection()
    try:
        _zaisti_stlpce_dopytov(conn)
        _zaisti_vnutorne_faktury(conn)
        _zaisti_partnerov(conn)
        conn.commit()
    finally:
        conn.close()


def _zaisti_stlpce_dopytov(conn: sqlite3.Connection) -> set[str]:
    """Doplní chýbajúce stĺpce dopyty bez mazania a bez prepisu existujúcich riadkov."""
    existujuce = _existujuce_stlpce(conn, "dopyty")
    if not existujuce:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dopyty (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT UNIQUE,
                thread_subject TEXT,
                datum_vytvorenia TEXT,
                odosielatel TEXT,
                predmet TEXT,
                text TEXT,
                org TEXT,
                sluzby TEXT,
                hodiny REAL DEFAULT 0.0,
                miesto TEXT,
                krajina TEXT,
                datum_akcie TEXT,
                cas TEXT,
                cestovny_cas REAL,
                odchod TEXT,
                cena_sluzby REAL,
                cena_cestovne REAL,
                ubytovanie REAL,
                strava REAL,
                km REAL DEFAULT 0.0,
                stav TEXT DEFAULT 'ROZPRACOVANÉ',
                poznamka TEXT,
                mena TEXT DEFAULT 'EUR',
                celkova_suma REAL DEFAULT 0.0
            )
            """
        )
    _dopln_stlpce(conn, "dopyty", OCAKAVANE_STLPCE_DOPYTOV)
    _zaisti_unique_message_id(conn)
    return _existujuce_stlpce(conn, "dopyty")


def _zaisti_unique_message_id(conn: sqlite3.Connection) -> None:
    """Doplní UNIQUE index na neprázdne message_id. Existujúce NULL riadky nemení ani nezlučuje."""
    try:
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_dopyty_message_id
            ON dopyty(message_id)
            WHERE message_id IS NOT NULL AND message_id != ''
            """
        )
    except sqlite3.Error:
        # Duplicitné neprázdne message_id sa nemažú; index sa doplní až po ručnej kontrole.
        pass


def _filtruj_polia_podla_schemy(polia: dict[str, Any], existujuce: set[str]) -> dict[str, Any]:
    return {k: v for k, v in polia.items() if k in existujuce and k != "id"}


def _sprava_operational_error_dopyty(
    exc: sqlite3.OperationalError,
    stlpce: list[str] | tuple[str, ...],
    existujuce: set[str],
) -> str:
    pouzite = [str(s) for s in stlpce]
    chybaju = sorted(s for s in pouzite if s not in existujuce)
    return (
        f"Zápis do tabuľky dopyty zlyhal: {exc}. "
        f"Stĺpce v príkaze: {', '.join(pouzite) or 'žiadne'}. "
        f"Chýbajúce v schéme: {', '.join(chybaju) if chybaju else 'žiadne'}."
    )


def normalizuj_menu(mena: Any, krajina: Any = "") -> str:
    """Zjednotí formát meny na 'EUR' alebo 'CZK'."""
    hodnota = str(mena or "").strip().upper()
    if hodnota in {"CZK", "KČ", "KC"}:
        return "CZK"
    if hodnota in {"EUR", "€", "E"}:
        return "EUR"
    kraj = str(krajina or "").strip().upper()
    if "ČR" in kraj or "CR" in kraj or "CZ" in kraj:
        return "CZK"
    return "EUR"


def _bezpecne_cislo(hodnota: Any, default: float = 0.0) -> float:
    if hodnota is None or isinstance(hodnota, bool):
        return default
    if isinstance(hodnota, (int, float)):
        if hodnota != hodnota:  # NaN check
            return default
        return float(hodnota)
    text = str(hodnota).strip().replace(",", ".")
    if not text or text.lower() in {"nan", "none", "null"}:
        return default
    try:
        val = float(text)
        return default if val != val else val
    except ValueError:
        return default


def oprav_prazdne_id_dopytov(conn: sqlite3.Connection | None = None) -> int:
    """Priradí platné kladné ID riadkom v tabuľke dopyty, ktoré majú id IS NULL alebo id <= 0."""
    vlastne_spojenie = conn is None
    spoj = conn if conn is not None else get_connection()
    opravenych = 0
    try:
        cursor = spoj.cursor()
        max_row = cursor.execute(
            "SELECT COALESCE(MAX(id), 0) FROM dopyty WHERE id IS NOT NULL AND id > 0"
        ).fetchone()
        dalsie_id = int((max_row[0] if max_row else 0) or 0) + 1

        chybne_riadky = cursor.execute(
            "SELECT rowid FROM dopyty WHERE id IS NULL OR id <= 0 ORDER BY rowid ASC"
        ).fetchall()

        for (rid,) in chybne_riadky:
            cursor.execute(
                "UPDATE dopyty SET id = ? WHERE rowid = ?",
                (dalsie_id, rid),
            )
            if cursor.rowcount > 0:
                opravenych += 1
                dalsie_id += 1

        if vlastne_spojenie:
            spoj.commit()
    except sqlite3.Error:
        return opravenych
    finally:
        if vlastne_spojenie:
            spoj.close()
    return opravenych


def synchronizuj_knihu_jazd(conn: sqlite3.Connection | None = None) -> int:
    """Doplní do tabuľky kniha_jazd chýbajúce záznamy pre terénne dopyty s nenulovými km."""
    vlastne_spojenie = conn is None
    spoj = conn if conn is not None else get_connection()
    doplnenych = 0
    try:
        cursor = spoj.cursor()
        oprav_prazdne_id_dopytov(spoj)

        stlpce_dopyty = _existujuce_stlpce(spoj, "dopyty")
        km_expr = "COALESCE(km, 0)"
        if "km_tam" in stlpce_dopyty:
            km_expr = "CASE WHEN COALESCE(km, 0) > 0 THEN COALESCE(km, 0) ELSE COALESCE(km_tam, 0) END"

        spatocna_expr = "COALESCE(spatocna, 1)" if "spatocna" in stlpce_dopyty else "1"
        spotreba_expr = "COALESCE(spotreba, 8.3)" if "spotreba" in stlpce_dopyty else "8.3"
        palivo_expr = "COALESCE(NULLIF(TRIM(palivo), ''), 'nafta')" if "palivo" in stlpce_dopyty else "'nafta'"
        cena_cest_expr = "COALESCE(cena_cestovne, 0.0)" if "cena_cestovne" in stlpce_dopyty else "0.0"
        odchod_expr = "COALESCE(odchod, cas, '07:30')" if "odchod" in stlpce_dopyty else "COALESCE(cas, '07:30')"

        dopyty_bez_jazdy = cursor.execute(
            f"""
            SELECT
                d.id,
                d.datum_akcie,
                d.datum_vytvorenia,
                {odchod_expr} AS cas_odchodu,
                d.miesto,
                d.krajina,
                d.sluzby,
                d.mena,
                d.poznamka,
                {km_expr} AS efektivne_km,
                {spatocna_expr} AS efektivna_spatocna,
                {spotreba_expr} AS efektivna_spotreba,
                {palivo_expr} AS efektivne_palivo,
                {cena_cest_expr} AS efektivna_cena_cestovne
            FROM dopyty d
            WHERE UPPER(COALESCE(d.stav, '')) NOT LIKE '%ZAMIETN%'
              AND ({km_expr}) > 0
              AND NOT EXISTS (
                  SELECT 1 FROM kniha_jazd k
                  WHERE k.dopyt_id = d.id
                     OR (
                         COALESCE(k.datum_jazdy, '') = COALESCE(NULLIF(TRIM(d.datum_akcie), ''), SUBSTR(COALESCE(d.datum_vytvorenia, ''), 1, 10))
                         AND LOWER(TRIM(COALESCE(k.ciel, ''))) = LOWER(TRIM(COALESCE(d.miesto, '')))
                         AND ABS(COALESCE(NULLIF(k.km_spolu, 0), k.km, 0) - ({km_expr})) < 0.01
                     )
              )
            ORDER BY d.id ASC
            """
        ).fetchall()

        for r in dopyty_bez_jazdy:
            d_id = int(r["id"]) if r["id"] is not None else None
            datum_raw = str(r["datum_akcie"] or "").strip()
            if not datum_raw:
                datum_raw = str(r["datum_vytvorenia"] or "")[:10].strip()
            if not datum_raw:
                datum_raw = datetime.now().strftime("%Y-%m-%d")

            mena = normalizuj_menu(r["mena"], r["krajina"])
            km_val = _bezpecne_cislo(r["efektivne_km"], 0.0)
            spatocna_val = int(_bezpecne_cislo(r["efektivna_spatocna"], 1))
            spotreba_val = _bezpecne_cislo(r["efektivna_spotreba"], 8.3)
            palivo_val = str(r["efektivne_palivo"] or "nafta").strip().lower()
            nahrada_val = _bezpecne_cislo(r["efektivna_cena_cestovne"], 0.0)

            if km_val <= 0:
                continue
            celkove_km = km_val * (2 if spatocna_val == 2 else 1)
            je_nafta = "naft" in palivo_val or "dies" in palivo_val
            if mena == "CZK":
                cena_phm = 41.80 if not je_nafta else 45.00
            else:
                cena_phm = 1.65 if not je_nafta else 1.80
            naklad_palivo = round((celkove_km / 100.0) * spotreba_val * cena_phm, 2)

            cursor.execute(
                """
                INSERT INTO kniha_jazd (
                    dopyt_id, datum_jazdy, cas_odchodu, cas_prichodu, vychodisko, ciel,
                    krajina, ucel, km, spatocna, spotreba, palivo, cena_paliva,
                    naklad_palivo, nahrada_km, mena, stav, poznamka
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'AUTOMATICKY', ?)
                """,
                (
                    d_id,
                    datum_raw[:10],
                    str(r["cas_odchodu"] or "07:30"),
                    "",
                    "Bratislava a okolie",
                    str(r["miesto"] or "Klient").strip(),
                    str(r["krajina"] or ("ČR" if mena == "CZK" else "SR")).strip(),
                    str(r["sluzby"] or "Terénny výjazd").strip(),
                    km_val,
                    spatocna_val,
                    spotreba_val,
                    palivo_val,
                    cena_phm,
                    naklad_palivo,
                    nahrada_val,
                    mena,
                    str(r["poznamka"] or "Automaticky doplnené pre terénny dopyt."),
                ),
            )
            doplnenych += 1

        if vlastne_spojenie:
            spoj.commit()
    except sqlite3.Error:
        return doplnenych
    finally:
        if vlastne_spojenie:
            spoj.close()
    return doplnenych


def init_db() -> None:
    """Inicializuje všetky potrebné tabuľky a automaticky doplní chýbajúce stĺpce."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS dopyty (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT UNIQUE,
                thread_subject TEXT,
                datum_vytvorenia TEXT,
                odosielatel TEXT,
                predmet TEXT,
                text TEXT,
                org TEXT,
                sluzby TEXT,
                hodiny REAL DEFAULT 0.0,
                miesto TEXT,
                krajina TEXT,
                datum_akcie TEXT,
                cas TEXT,
                cestovny_cas REAL,
                odchod TEXT,
                cena_sluzby REAL,
                cena_cestovne REAL,
                ubytovanie REAL,
                strava REAL,
                km REAL DEFAULT 0.0,
                stav TEXT DEFAULT 'ROZPRACOVANÉ',
                poznamka TEXT,
                mena TEXT DEFAULT 'EUR',
                celkova_suma REAL DEFAULT 0.0
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS vnutorne_faktury (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dopyt_id INTEGER,
                datum_generovania TEXT,
                entita TEXT,
                odberatel TEXT,
                popis_sluzieb TEXT,
                suma_celkom REAL DEFAULT 0.0,
                mena TEXT DEFAULT 'EUR',
                stav_podkladu TEXT DEFAULT 'PRIPRAVENÉ',
                json_payload TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS kniha_jazd (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dopyt_id INTEGER,
                datum_jazdy TEXT,
                cas_odchodu TEXT,
                cas_prichodu TEXT,
                vychodisko TEXT,
                ciel TEXT,
                krajina TEXT,
                ucel TEXT,
                km REAL DEFAULT 0.0,
                spatocna INTEGER DEFAULT 1,
                spotreba REAL DEFAULT 7.5,
                palivo TEXT DEFAULT 'benzin',
                cena_paliva REAL DEFAULT 0.0,
                naklad_palivo REAL DEFAULT 0.0,
                nahrada_km REAL DEFAULT 0.0,
                mena TEXT DEFAULT 'EUR',
                stav TEXT DEFAULT 'AUTOMATICKY',
                poznamka TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS partneri (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ico TEXT,
                dic TEXT,
                nazov TEXT,
                adresa TEXT,
                krajina TEXT,
                zdroj TEXT,
                datum_pridania TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS sondar_history (
                message_id TEXT PRIMARY KEY,
                sender TEXT,
                timestamp TEXT,
                status TEXT,
                dopyt_id INTEGER
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_kroky (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dopyt_id INTEGER,
                cas TEXT,
                agent TEXT,
                sprava TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_alias_map (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                klucove_slovo TEXT UNIQUE,
                partner_nazov TEXT,
                typ_sluzby TEXT,
                avg_hodiny REAL,
                krajina TEXT
            )
            """
        )
        _dopln_stlpce(conn, "dopyty", NOVE_STLPCE_DOPYTOV)
        _dopln_stlpce(conn, "kniha_jazd", STLPCE_KNIHA_JAZD)
        _dopln_stlpce(conn, "sondar_history", {"dopyt_id": "INTEGER"})
        _dopln_stlpce(
            conn,
            "ai_alias_map",
            {"pocet_interakcii": "INTEGER DEFAULT 1", "posledna_interakcia": "TEXT"},
        )
        oprav_prazdne_id_dopytov(conn)
        conn.commit()
    finally:
        conn.close()
    importuj_partnerov_z_csv()


def init_all_tables() -> None:
    """Alias pre spätnú kompatibilitu (vyžadovaný v app.py)."""
    init_db()


def importuj_partnerov_z_csv() -> None:
    try:
        import pandas as pd
    except ImportError:
        return

    conn = get_connection()
    try:
        cursor = conn.cursor()
        for subor, krajina in (("partneri_sr.csv", "SR"), ("partneri_cz.csv", "ČR")):
            cesta = os.path.join(BASE_DIR, subor)
            if not os.path.exists(cesta) or os.path.getsize(cesta) < 10:
                continue
            try:
                df = pd.read_csv(cesta)
            except Exception:
                continue
            if df is None or df.empty:
                continue
            for _, row in df.iterrows():
                nazov = _csv_bunka(row, "Nazov", "Název", "Názov", "Firma")
                if not nazov:
                    continue
                uz_je = cursor.execute(
                    "SELECT 1 FROM partneri WHERE nazov = ? AND krajina = ?",
                    (nazov, krajina),
                ).fetchone()
                if uz_je:
                    continue
                adresa = _csv_bunka(row, "Adresa")
                if not adresa:
                    ulica = _csv_bunka(row, "Ulice", "Ulica")
                    mesto = _csv_bunka(row, "Město", "Mesto")
                    adresa = ", ".join(cast for cast in (ulica, mesto) if cast)
                cursor.execute(
                    """
                    INSERT INTO partneri (ico, dic, nazov, adresa, krajina, zdroj, datum_pridania)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _csv_bunka(row, "ICO", "IČO"),
                        _csv_bunka(row, "DIC", "DIČ"),
                        nazov,
                        adresa,
                        krajina,
                        subor,
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    ),
                )
        conn.commit()
    finally:
        conn.close()


def _csv_bunka(row, *nazvy: str) -> str:
    indexy = {str(k).lower(): k for k in row.index}
    for nazov in nazvy:
        kluc = indexy.get(nazov.lower())
        if kluc is None:
            continue
        hodnota = row[kluc]
        if hodnota is None or (isinstance(hodnota, float) and hodnota != hodnota):
            continue
        text = str(hodnota).strip()
        if text and text.lower() != "nan":
            return text
    return ""


def pridaj_krok(dopyt_id: int, agent: str, sprava: str) -> None:
    if not sprava:
        return
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO agent_kroky (dopyt_id, cas, agent, sprava) VALUES (?, ?, ?, ?)",
            (int(dopyt_id or 0), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), str(agent or "SYSTÉM"), str(sprava)),
        )
        conn.commit()
    finally:
        conn.close()


def kroky_dopytu(dopyt_id: int) -> list[dict]:
    conn = get_connection()
    try:
        riadky = conn.execute(
            "SELECT * FROM agent_kroky WHERE dopyt_id = ? ORDER BY id",
            (int(dopyt_id),),
        ).fetchall()
        return [dict(r) for r in riadky]
    finally:
        conn.close()


def posledne_kroky(limit: int = 12) -> list[dict]:
    conn = get_connection()
    try:
        riadky = conn.execute(
            "SELECT * FROM agent_kroky ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(r) for r in riadky]
    finally:
        conn.close()


def najdi_dopyt_podla_textu(text: str) -> int | None:
    """Nájde existujúci dopyt podľa zhodného zdrojového textu alebo textu dopytu."""
    cisty = str(text or "").strip()
    if not cisty:
        return None
    conn = get_connection()
    try:
        riadok = conn.execute(
            "SELECT id FROM dopyty WHERE zdrojovy_text = ? OR text = ? ORDER BY id DESC LIMIT 1",
            (cisty, cisty),
        ).fetchone()
        return int(riadok["id"]) if riadok else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def zapis_historiu_spravy(
    message_id: str,
    sender: str,
    dopyt_id: int | None,
    status: str,
    timestamp: str | None = None,
) -> None:
    """Zapíše alebo aktualizuje záznam o spracovanej správe v sondar_history."""
    mid = str(message_id or "").strip()
    if not mid:
        return
    cas = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO sondar_history (message_id, sender, timestamp, status, dopyt_id)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                sender = excluded.sender,
                timestamp = excluded.timestamp,
                status = excluded.status,
                dopyt_id = COALESCE(excluded.dopyt_id, sondar_history.dopyt_id)
            """,
            (mid, str(sender or ""), cas, str(status or "SPRACOVANÉ"), dopyt_id),
        )
        conn.commit()
    finally:
        conn.close()


def vloz_dopyt(*args, **kwargs) -> int:
    """
    Univerzálne vloženie dopytu:
    Podporuje volanie cez slovník vloz_dopyt({'org': ...})
    aj priame volanie s 10 parametrami vloz_dopyt(message_id, thread_subject, ...).
    """
    if len(args) == 1 and isinstance(args[0], dict):
        polia = dict(args[0])
    elif len(args) >= 10:
        polia = {
            "message_id": args[0],
            "thread_subject": args[1],
            "datum_vytvorenia": args[2],
            "odosielatel": args[3],
            "predmet": args[4],
            "text": args[5],
            "stav": args[6],
            "org": args[7],
            "miesto": args[8],
            "celkova_suma": args[9],
        }
    else:
        polia = dict(kwargs)

    ciste = {k: v for k, v in polia.items() if k in POVOLENE_POLIA and k != "id"}
    if not ciste:
        return 0

    from moduly.citlivost_modul import priprav_payload_pre_zapis

    kontrola = priprav_payload_pre_zapis(ciste)
    if not kontrola.get("povolene"):
        return 0
    ciste = {k: v for k, v in dict(kontrola.get("payload") or {}).items() if k in POVOLENE_POLIA and k != "id"}
    if not ciste:
        return 0

    if not ciste.get("datum_vytvorenia"):
        ciste["datum_vytvorenia"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not ciste.get("stav"):
        ciste["stav"] = "ROZPRACOVANÉ"
    if "mena" in ciste or "krajina" in ciste:
        ciste["mena"] = normalizuj_menu(ciste.get("mena"), ciste.get("krajina"))
    if "hodiny" in ciste:
        ciste["hodiny"] = _bezpecne_cislo(ciste.get("hodiny"), 0.0)
    if "celkova_suma" in ciste:
        ciste["celkova_suma"] = _bezpecne_cislo(ciste.get("celkova_suma"), 0.0)
    if "km" in ciste:
        ciste["km"] = _bezpecne_cislo(ciste.get("km"), 0.0)

    conn = get_connection()
    try:
        existujuce = _zaisti_stlpce_dopytov(conn)
        ciste = _filtruj_polia_podla_schemy(ciste, existujuce)
        if not ciste:
            return 0
        stlpce = list(ciste.keys())
        zastupky = ", ".join("?" for _ in stlpce)
        try:
            cursor = conn.execute(
                f"INSERT OR IGNORE INTO dopyty ({', '.join(stlpce)}) VALUES ({zastupky})",
                tuple(ciste.values()),
            )
        except sqlite3.OperationalError as exc:
            raise sqlite3.OperationalError(
                _sprava_operational_error_dopyty(exc, stlpce, existujuce)
            ) from exc
        dopyt_id = int(cursor.lastrowid or 0)
        if dopyt_id == 0 and ciste.get("message_id"):
            riadok = conn.execute(
                "SELECT id FROM dopyty WHERE message_id = ?",
                (ciste["message_id"],),
            ).fetchone()
            if riadok and riadok["id"] is not None:
                dopyt_id = int(riadok["id"])
        conn.commit()
        return dopyt_id
    finally:
        conn.close()


def aktualizuj_dopyt(dopyt_id: int, polia: dict) -> None:
    try:
        zaznam_id = int(dopyt_id)
    except (TypeError, ValueError):
        return
    if zaznam_id <= 0 or not isinstance(polia, dict):
        return

    ciste = {k: v for k, v in polia.items() if k in POVOLENE_POLIA and k != "id"}
    if not ciste:
        return

    from moduly.citlivost_modul import priprav_payload_pre_zapis

    kontrola = priprav_payload_pre_zapis(ciste)
    if not kontrola.get("povolene"):
        return
    ciste = {k: v for k, v in dict(kontrola.get("payload") or {}).items() if k in POVOLENE_POLIA and k != "id"}
    if not ciste:
        return

    if "mena" in ciste:
        ciste["mena"] = normalizuj_menu(ciste.get("mena"), ciste.get("krajina"))
    for ciselne_pole in ("hodiny", "celkova_suma", "km", "cena_sluzby", "cena_cestovne", "ubytovanie", "strava"):
        if ciselne_pole in ciste:
            ciste[ciselne_pole] = _bezpecne_cislo(ciste.get(ciselne_pole), 0.0)

    conn = get_connection()
    try:
        existujuce = _zaisti_stlpce_dopytov(conn)
        ciste = _filtruj_polia_podla_schemy(ciste, existujuce)
        if not ciste:
            return
        stlpce = list(ciste.keys())
        priradenie = ", ".join(f"{k} = ?" for k in stlpce)
        try:
            conn.execute(
                f"UPDATE dopyty SET {priradenie} WHERE id = ?",
                (*ciste.values(), zaznam_id),
            )
        except sqlite3.OperationalError as exc:
            raise sqlite3.OperationalError(
                _sprava_operational_error_dopyty(exc, stlpce, existujuce)
            ) from exc
        conn.commit()
    finally:
        conn.close()


def nacitaj_dopyt(dopyt_id: int) -> dict | None:
    try:
        zaznam_id = int(dopyt_id)
    except (TypeError, ValueError):
        return None
    if zaznam_id <= 0:
        return None
    conn = get_connection()
    try:
        riadok = conn.execute("SELECT * FROM dopyty WHERE id = ?", (zaznam_id,)).fetchone()
        return dict(riadok) if riadok else None
    finally:
        conn.close()


def vsetky_dopyty() -> list[dict]:
    conn = get_connection()
    try:
        riadky = conn.execute("SELECT * FROM dopyty ORDER BY id DESC").fetchall()
        return [dict(r) for r in riadky]
    finally:
        conn.close()


# Nové / nespracované dopyty: predvolený stav pri vložení je ROZPRACOVANÉ,
# prázdny stav dirigent opraví na NOVÝ. Spracované stavy sem nepatria.
STAVY_NOVYCH_DOPYTOV = frozenset({"NOVY", "ROZPRACOVANE"})


def _normalizuj_stav_dopytu(stav: Any) -> str:
    text = str(stav or "").strip().upper()
    return (
        text.replace("Ý", "Y")
        .replace("É", "E")
        .replace("Á", "A")
        .replace("Í", "I")
        .replace("Ó", "O")
        .replace("Ú", "U")
    )


def pocet_novych_dopytov() -> int:
    """Vráti počet nových alebo nespracovaných dopytov. Iba čítanie."""
    conn = get_connection()
    try:
        tabulka = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dopyty'"
        ).fetchone()
        if not tabulka:
            return 0
        stlpce = _existujuce_stlpce(conn, "dopyty")
        if "stav" not in stlpce:
            return 0
        pocet = 0
        for riadok in conn.execute("SELECT stav FROM dopyty"):
            stav = _normalizuj_stav_dopytu(riadok["stav"])
            if not stav or stav in STAVY_NOVYCH_DOPYTOV:
                pocet += 1
        return pocet
    except sqlite3.Error:
        return 0
    finally:
        conn.close()


def uloz_fakturu(dopyt_id: int, polia: dict) -> int:
    """Vloží alebo aktualizuje účtovný podklad v tabuľke vnutorne_faktury."""
    try:
        zaznam_id = int(dopyt_id)
    except (TypeError, ValueError):
        zaznam_id = 0

    ciste = {k: v for k, v in dict(polia or {}).items() if k in POVOLENE_POLIA_FAKTURY}
    ciste["dopyt_id"] = zaznam_id
    if not ciste.get("datum_generovania"):
        ciste["datum_generovania"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ciste["mena"] = normalizuj_menu(ciste.get("mena"), ciste.get("entita"))
    ciste["suma_celkom"] = _bezpecne_cislo(ciste.get("suma_celkom"), 0.0)

    conn = get_connection()
    try:
        existujuca = (
            conn.execute(
                "SELECT id FROM vnutorne_faktury WHERE dopyt_id = ? ORDER BY id DESC LIMIT 1",
                (zaznam_id,),
            ).fetchone()
            if zaznam_id > 0
            else None
        )
        if existujuca:
            faktura_id = int(existujuca["id"])
            priradenie = ", ".join(f"{k} = ?" for k in ciste)
            conn.execute(
                f"UPDATE vnutorne_faktury SET {priradenie} WHERE id = ?",
                (*ciste.values(), faktura_id),
            )
        else:
            stlpce = ", ".join(ciste.keys())
            zastupky = ", ".join("?" for _ in ciste)
            cursor = conn.execute(
                f"INSERT INTO vnutorne_faktury ({stlpce}) VALUES ({zastupky})",
                tuple(ciste.values()),
            )
            faktura_id = int(cursor.lastrowid or 0)
        conn.commit()
        return faktura_id
    finally:
        conn.close()


def vsetky_vnutorne_faktury(dopyt_id: int | None = None) -> list[dict]:
    """Vráti záznamy z tabuľky vnutorne_faktury (voliteľne filtrované podľa dopyt_id)."""
    conn = get_connection()
    try:
        if dopyt_id is not None:
            zaznam_id = int(dopyt_id)
            riadky = conn.execute(
                "SELECT * FROM vnutorne_faktury WHERE dopyt_id = ? ORDER BY id DESC",
                (zaznam_id,),
            ).fetchall()
        else:
            riadky = conn.execute(
                "SELECT * FROM vnutorne_faktury ORDER BY id DESC"
            ).fetchall()
        return [dict(r) for r in riadky]
    except (sqlite3.Error, TypeError, ValueError):
        return []
    finally:
        conn.close()


def vsetci_partneri(krajina: str | None = None) -> list[dict]:
    """Vráti partnerov z tabuľky partneri (voliteľne filtrovaných podľa krajiny, napr. 'SR' alebo 'ČR')."""
    conn = get_connection()
    try:
        if krajina and str(krajina).strip():
            riadky = conn.execute(
                "SELECT * FROM partneri WHERE krajina = ? ORDER BY nazov ASC, id DESC",
                (str(krajina).strip(),),
            ).fetchall()
        else:
            riadky = conn.execute(
                "SELECT * FROM partneri ORDER BY nazov ASC, id DESC"
            ).fetchall()
        return [dict(r) for r in riadky]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def zapamataj_partnera(organizacia: str, sluzba: str, hodiny: float, krajina: str) -> None:
    if not organizacia:
        return
    kluc = str(organizacia).strip().lower()[:80]
    if not kluc:
        return
    hod = _bezpecne_cislo(hodiny, 0.0)
    conn = get_connection()
    try:
        teraz = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        existujuci = conn.execute(
            "SELECT id, avg_hodiny, pocet_interakcii FROM ai_alias_map WHERE klucove_slovo = ?",
            (kluc,),
        ).fetchone()
        if existujuci and "pocet_interakcii" in existujuci.keys() and existujuci["pocet_interakcii"]:
            pocet = int(existujuci["pocet_interakcii"]) + 1
            priemer = round(((_bezpecne_cislo(existujuci["avg_hodiny"], 0.0) * (pocet - 1)) + hod) / pocet, 2)
            conn.execute(
                """
                UPDATE ai_alias_map
                SET partner_nazov = ?, typ_sluzby = ?, avg_hodiny = ?, krajina = ?,
                    pocet_interakcii = ?, posledna_interakcia = ?
                WHERE id = ?
                """,
                (organizacia, sluzba, priemer, krajina, pocet, teraz, existujuci["id"]),
            )
        elif existujuci:
            conn.execute(
                """
                UPDATE ai_alias_map
                SET partner_nazov = ?, typ_sluzby = ?, avg_hodiny = ?, krajina = ?,
                    pocet_interakcii = 1, posledna_interakcia = ?
                WHERE id = ?
                """,
                (organizacia, sluzba, hod, krajina, teraz, existujuci["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO ai_alias_map (
                    klucove_slovo, partner_nazov, typ_sluzby, avg_hodiny, krajina,
                    pocet_interakcii, posledna_interakcia
                ) VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (kluc, organizacia, sluzba, hod, krajina, teraz),
            )
        conn.commit()
    finally:
        conn.close()


def zmaz_dopyt(dopyt_id: int) -> bool:
    """Zmaže dopyt a nadväzné záznamy v knihe jázd. Náhľad termínu sem nič nezapisuje."""
    try:
        zaznam_id = int(dopyt_id)
    except (TypeError, ValueError):
        return False
    if zaznam_id <= 0:
        return False
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM dopyty WHERE id = ?", (zaznam_id,))
        zmazane = cur.rowcount > 0
        try:
            cur.execute("DELETE FROM kniha_jazd WHERE dopyt_id = ?", (zaznam_id,))
        except sqlite3.Error:
            pass
        conn.commit()
        return zmazane
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def zmaz_zaznam_knihy_jazd(zaznam_id: int) -> bool:
    """Zmaže jeden záznam knihy jázd z perzistentného úložiska, aby sa po rerune nevrátil."""
    try:
        kj_id = int(zaznam_id)
    except (TypeError, ValueError):
        return False
    if kj_id <= 0:
        return False
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM kniha_jazd WHERE id = ?", (kj_id,))
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.Error:
        return False
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
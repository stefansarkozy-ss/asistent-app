# Jednorazové čistenie starých dopytov a PARKED gcal položiek.
# Predvolene --dry-run: záloha + výpis. Mazanie až po --apply --potvrdene a konkrétnych ID.
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "asistent.db")
ZALOHY_DIR = os.path.join(BASE_DIR, "zalohy_db")


def _dnes() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _zaloha(db_path: str) -> str:
    os.makedirs(ZALOHY_DIR, exist_ok=True)
    ciel = os.path.join(
        ZALOHY_DIR,
        f"asistent_pred_cistenim_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db",
    )
    shutil.copy2(db_path, ciel)
    return ciel


def _nacitaj_stare_dopyty(conn: sqlite3.Connection, pred: str) -> list[tuple]:
    stlpce = {str(r[1]) for r in conn.execute("PRAGMA table_info(dopyty)").fetchall()}
    datum_col = "datum_akcie" if "datum_akcie" in stlpce else "datum_vytvorenia"
    stav_col = "stav" if "stav" in stlpce else "''"
    return conn.execute(
        f"""
        SELECT id, {datum_col}, {stav_col}
        FROM dopyty
        WHERE COALESCE({datum_col}, '') < ?
        ORDER BY id
        """,
        (pred,),
    ).fetchall()


def _nacitaj_parked_gcal(conn: sqlite3.Connection, pred: str) -> list[tuple]:
    tabulky = {
        str(r[0])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    }
    if "outbox_queue" not in tabulky:
        return []
    return conn.execute(
        """
        SELECT id, entity_id, status, created_at
        FROM outbox_queue
        WHERE channel = 'gcal'
          AND status = 'PARKED'
          AND COALESCE(created_at, '') < ?
        ORDER BY id
        """,
        (pred + " 00:00:00",),
    ).fetchall()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Záloha asistent.db a výpis starých dopytov / PARKED gcal položiek."
    )
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--potvrdene", action="store_true")
    parser.add_argument("--pred", default=_dnes(), help="Hranica dátumu YYYY-MM-DD, predvolene dnes.")
    parser.add_argument("--dopyt-id", action="append", type=int, default=[])
    parser.add_argument("--outbox-id", action="append", type=int, default=[])
    parser.add_argument("--db", default=DB_PATH)
    args = parser.parse_args(argv)

    if not os.path.isfile(args.db):
        print(f"Chýba databáza: {args.db}")
        return 1

    zaloha = _zaloha(args.db)
    print(f"Záloha: {zaloha}")

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        dopyty = _nacitaj_stare_dopyty(conn, str(args.pred))
        parked = _nacitaj_parked_gcal(conn, str(args.pred))
    finally:
        conn.close()

    print(f"Staré dopyty pred {args.pred}: {len(dopyty)}")
    for dopyt_id, datum, stav in dopyty:
        print(f"  dopyt #{dopyt_id} · {datum or '—'} · {stav or '—'}")
    print(f"PARKED gcal pred {args.pred}: {len(parked)}")
    for job_id, entity_id, status, created_at in parked:
        print(f"  outbox #{job_id} · entity {entity_id or '—'} · {status} · {created_at or '—'}")

    if not args.apply:
        print("Dry-run: nič sa nemazalo. Na zmazanie treba --apply --potvrdene a konkrétne ID.")
        return 0
    if not args.potvrdene:
        print("Mazanie zastavené: chýba --potvrdene.")
        return 2
    if not args.dopyt_id and not args.outbox_id:
        print("Mazanie zastavené: zadajte --dopyt-id a/alebo --outbox-id.")
        return 2

    povolene_dopyty = {int(r[0]) for r in dopyty}
    povolene_outbox = {int(r[0]) for r in parked}
    conn = sqlite3.connect(args.db)
    try:
        for dopyt_id in args.dopyt_id:
            if int(dopyt_id) not in povolene_dopyty:
                print(f"Preskočené dopyt #{dopyt_id}: nie je v zozname starých záznamov.")
                continue
            conn.execute("DELETE FROM dopyty WHERE id = ?", (int(dopyt_id),))
            print(f"Zmazaný dopyt #{dopyt_id}")
        for job_id in args.outbox_id:
            if int(job_id) not in povolene_outbox:
                print(f"Preskočený outbox #{job_id}: nie je PARKED gcal v zozname.")
                continue
            conn.execute(
                "DELETE FROM outbox_queue WHERE id = ? AND channel = 'gcal' AND status = 'PARKED'",
                (int(job_id),),
            )
            print(f"Zmazaný outbox #{job_id}")
        conn.commit()
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

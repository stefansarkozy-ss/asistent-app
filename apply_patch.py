from __future__ import annotations

import datetime as dt
import os
import py_compile
import shutil
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STAGING_DIR = os.path.join(BASE_DIR, "navrhy_zmeny")
BACKUP_ROOT = os.path.join(BASE_DIR, "Archív", "zalohy_kodu")


def aplikuj_zmeny() -> None:
    if not os.path.isdir(STAGING_DIR):
        os.makedirs(STAGING_DIR, exist_ok=True)
        print(f"Vytvorený priečinok {STAGING_DIR}. Vložte doň súbory podľa cieľovej cesty projektu.")
        return

    peciatka = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    aplikovane = 0

    for root, _, files in os.walk(STAGING_DIR):
        for fname in sorted(files):
            zdroj = os.path.join(root, fname)
            rel_cesta = os.path.relpath(zdroj, STAGING_DIR)
            ciel = os.path.join(BASE_DIR, rel_cesta)

            if os.path.exists(ciel):
                zaloha = os.path.join(BACKUP_ROOT, peciatka, rel_cesta)
                os.makedirs(os.path.dirname(zaloha), exist_ok=True)
                shutil.copy2(ciel, zaloha)

            os.makedirs(os.path.dirname(ciel), exist_ok=True)
            shutil.copy2(zdroj, ciel)

            if ciel.endswith(".py"):
                py_compile.compile(ciel, doraise=True)

            print(f"OK: {rel_cesta}")
            aplikovane += 1

    print(f"Hotovo. Aplikovaných súborov: {aplikovane} (záloha: {os.path.join(BACKUP_ROOT, peciatka)})")


if __name__ == "__main__":
    try:
        aplikuj_zmeny()
    except Exception as exc:
        print(f"CHYBA: {exc}", file=sys.stderr)
        sys.exit(1)


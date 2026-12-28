# ==========================================
# database.py - kompatibilný alias pre databaze.py
# ==========================================

from databaze import (
    get_connection,
    init_all_tables,
    init_db,
    pocet_novych_dopytov,
    vloz_dopyt,
    zaisti_zakladne_tabulky,
)

__all__ = [
    "get_connection",
    "init_all_tables",
    "init_db",
    "pocet_novych_dopytov",
    "vloz_dopyt",
    "zaisti_zakladne_tabulky",
]

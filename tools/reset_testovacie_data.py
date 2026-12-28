# Bezpečný reset testovacích výjazdov, konceptov, outboxu a lokálnych indexov.
# Predvolene --dry-run: výpis počtov a plánu zálohy. Mazanie až po --apply --potvrdene.
from __future__ import annotations

import argparse
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from moduly.reset_dat_modul import nahlad_resetu, vykonaj_reset, zalohuj_pred_resetom  # noqa: E402


def _vypis_nahlad(nahlad: dict) -> None:
    print(f"Databáza: {nahlad.get('db')}")
    print("Počty na vyčistenie:")
    for tabulka, pocet in (nahlad.get("pocty") or {}).items():
        print(f"  {tabulka}: {pocet}")
    print(f"Sidecar súbory: {len(nahlad.get('sidecary') or [])}")
    print(f"Archívne JSON: {len(nahlad.get('archiv') or [])}")
    zaloha = nahlad.get("zaloha") or {}
    print(f"Záloha sa vytvorí v: {zaloha.get('ciel_vzor') or 'zalohy_db/reset_YYYYMMDD_HHMMSS/'}")
    for polozka in zaloha.get("polozky") or []:
        stav = "pripravené" if polozka.get("existuje") else "chýba"
        if polozka.get("typ") == "priecinok":
            print(
                f"  {polozka.get('kluc')}: {stav}, "
                f"{int(polozka.get('pocet_poloziek') or 0)} položiek -> {polozka.get('ciel_nazov')}/"
            )
        else:
            print(
                f"  {polozka.get('kluc')}: {stav}, "
                f"{int(polozka.get('velkost') or 0)} B -> {polozka.get('ciel_nazov')}"
            )
    chybajuce = zaloha.get("chybajuce") or []
    if chybajuce:
        print("Chýbajúce zdroje zálohy: " + ", ".join(str(x) for x in chybajuce))
    else:
        print("Chýbajúce zdroje zálohy: žiadne")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Záloha a reset testovacích dát. Predvolene dry-run, nič nemaže."
    )
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--zaloha", action="store_true", help="Len vytvorí zálohu, nič nemaže.")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--potvrdene", action="store_true")
    parser.add_argument("--bez-zalohy", action="store_true")
    parser.add_argument("--db", default="")
    args = parser.parse_args(argv)

    db_path = str(args.db or "").strip() or None
    nahlad = nahlad_resetu(db_path)
    _vypis_nahlad(nahlad)

    if args.bez_zalohy:
        print("Reset zastavený: záloha pred mazaním je povinná.")
        return 2

    if args.zaloha and not args.apply:
        vysledok = zalohuj_pred_resetom(db_path)
        print(f"Záloha: {vysledok.get('priecinok')}")
        print(f"Súbory v zálohe: {len(vysledok.get('zalohy') or [])}")
        if not vysledok.get("ok"):
            print(str(vysledok.get("dovod") or "Záloha zlyhala."))
            return 1
        print("Záloha hotová. Dáta sa nemazali.")
        return 0

    if not args.apply:
        print("Dry-run: nič sa nemazalo. Na zálohu treba --zaloha. Na reset treba --apply --potvrdene.")
        return 0
    if not args.potvrdene:
        print("Reset zastavený: chýba --potvrdene.")
        return 2

    vysledok = vykonaj_reset(
        db_path=db_path,
        dry_run=False,
        potvrdene=True,
        zaloha=True,
    )
    zaloha = vysledok.get("zaloha") or {}
    if zaloha.get("priecinok"):
        print(f"Záloha: {zaloha.get('priecinok')}")
    if not vysledok.get("ok"):
        print(str(vysledok.get("dovod") or "Reset zlyhal."))
        return 1
    print(str(vysledok.get("dovod") or "Reset dokončený."))
    return 0


if __name__ == "__main__":
    sys.exit(main())

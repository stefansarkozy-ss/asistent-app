# ==========================================
# moduly/most_sync_modul.py
# Pomocný diagnostický & exportný modul pre Etien AI Dirigent
# ==========================================

from __future__ import annotations

import json
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ARCHIVE_DIR = PROJECT_ROOT / "Archív"

KLUCOVE_SUBORY = [
    "app.py",
    "dirigent.py",
    "validator.py",
    "pravidla.py",
    "databaze.py",
    "apply_patch.py",
    "spustit.bat",
    "moduly/dopyty_modul.py",
    "moduly/vyjazd_modul.py",
    "moduly/fakturacia_modul.py",
    "moduly/vstup_brana.py",
    "moduly/gcal_sync_modul.py",
]


def _bezpecne_precitaj_text(path: Path, max_znakov: int = 25000) -> str:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
        if len(raw) > max_znakov:
            return raw[:max_znakov] + f"\n\n... [skrátené, celková dĺžka: {len(raw)} znakov] ..."
        return raw
    except Exception as e:
        return f"[Chyba pri čítaní súboru: {e}]"


def ziskaj_prehlad_suborov() -> list[dict[str, Any]]:
    riadky: list[dict[str, Any]] = []
    for rel in KLUCOVE_SUBORY:
        p = PROJECT_ROOT / rel
        if p.exists() and p.is_file():
            stat = p.stat()
            riadky.append(
                {
                    "súbor": rel,
                    "veľkosť_B": stat.st_size,
                    "upravené": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "stav": "OK",
                }
            )
        else:
            riadky.append(
                {
                    "súbor": rel,
                    "veľkosť_B": 0,
                    "upravené": "—",
                    "stav": "CHÝBA",
                }
            )
    return riadky


def vytvor_diagnosticky_zip(vybrane_subory: list[str], extra_poznamka: str = "") -> Path:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = ARCHIVE_DIR / f"etien_balík_{stamp}.zip"

    meta = {
        "vytvorené": datetime.now().isoformat(timespec="seconds"),
        "projekt": str(PROJECT_ROOT),
        "poznámka": extra_poznamka.strip(),
        "súbory": vybrane_subory,
    }

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(meta, ensure_ascii=False, indent=2))
        for rel in vybrane_subory:
            p = PROJECT_ROOT / rel
            if p.exists() and p.is_file():
                zf.write(p, arcname=rel.replace("\\", "/"))

    return zip_path


def vytvor_zdruzeny_text_report(vybrane_subory: list[str]) -> str:
    casti: list[str] = [
        f"ETIEN AI DIRIGENT – ZDRUŽENÝ VÝPIS ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})",
        f"Priečinok: {PROJECT_ROOT}",
        "=" * 60,
    ]
    for rel in vybrane_subory:
        p = PROJECT_ROOT / rel
        casti.append(f"\n--- SÚBOR: {rel} ---")
        if p.exists() and p.is_file():
            casti.append(_bezpecne_precitaj_text(p))
        else:
            casti.append("[Súbor neexistuje]")
    return "\n".join(casti)


def render(conductor: Any = None) -> None:
    st.header("🔌 Mostík & Zber dát z projektu")
    st.caption(
        "Pomocný modul na kontrolu kľúčových súborov aplikácie a rýchlu prípravu zberného balíka (.zip alebo text) na zdieľanie."
    )

    prehlad = ziskaj_prehlad_suborov()
    st.dataframe(prehlad, use_container_width=True, hide_index=True)

    dostupne_subory = [r["súbor"] for r in prehlad if r["stav"] == "OK"]
    predvolene = [s for s in ["app.py", "dirigent.py", "validator.py"] if s in dostupne_subory]

    vybrane = st.multiselect(
        "Vyber súbory do balíka / výpisu",
        options=dostupne_subory,
        default=predvolene,
        key="most_sync_vybrane_subory",
    )
    poznamka = st.text_input(
        "Krátka poznámka k aktuálnemu stavu / problému",
        placeholder="napr. Riešime prepojenie služieb + v dirigent.py a validator.py",
        key="most_sync_poznamka",
    )

    c1, c2 = st.columns(2)
    if c1.button("📦 Vytvoriť ZIP balík v Archív/", type="primary", use_container_width=True, key="btn_most_zip"):
        if not vybrane:
            st.warning("Vyber aspoň jeden súbor.")
        else:
            zip_file = vytvor_diagnosticky_zip(vybrane, extra_poznamka=poznamka)
            st.success(f"Balík vytvorený: `{zip_file}`")

    if c2.button("📄 Vygenerovať združený text na kopírovanie", use_container_width=True, key="btn_most_text"):
        if not vybrane:
            st.warning("Vyber aspoň jeden súbor.")
        else:
            st.session_state["most_sync_report_txt"] = vytvor_zdruzeny_text_report(vybrane)

    report_txt = st.session_state.get("most_sync_report_txt")
    if isinstance(report_txt, str) and report_txt:
        st.text_area("Združený výpis vybraných súborov", value=report_txt, height=320, key="most_sync_area")
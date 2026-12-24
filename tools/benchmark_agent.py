# Hodnotí 10 disciplín asistenta. Nič nezapisuje do asistent.db ani Archívu.
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REPORT_PATH = ROOT / "reports" / "benchmark_report.md"

DISCIPLINY = (
    "functionality",
    "stability",
    "verification",
    "inquiry_search",
    "dispatch",
    "calendar_writes",
    "security_hygiene",
    "observability",
    "resilience",
    "hitl_integrity",
)


def _citaj(rel: str) -> str:
    cesta = ROOT / rel
    try:
        return cesta.read_text(encoding="utf-8")
    except OSError:
        return ""


def _skore(body: int, maximum: int = 10) -> int:
    return max(0, min(maximum, int(body)))


def _hodnot_functionality() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    preview = _citaj("moduly/preview_hub_modul.py")
    if "def build_inquiry_payload" in preview and "def render_channel_preview" in preview:
        body += 3
    else:
        medzery.append("Chýba kanonický payload alebo spoločný renderer náhľadov.")
    if all(k in preview for k in ('kanal == "email"', 'kanal == "sms"', 'kanal == "whatsapp"')):
        body += 3
    else:
        medzery.append("Niektorý komunikačný kanál nemá vlastný náhľad.")
    if (ROOT / "moduly/outbox_modul.py").is_file() and (ROOT / "moduly/connectors_modul.py").is_file():
        body += 2
    else:
        medzery.append("Chýba outbox alebo konektory.")
    try:
        from moduly.preview_hub_modul import build_inquiry_payload, render_channel_preview

        payload = build_inquiry_payload({"klient": "Trnava", "datum": "2026-12-24"})
        if render_channel_preview("email", payload).text and render_channel_preview("sms", payload).text:
            body += 2
        else:
            medzery.append("Náhľad e-mailu alebo SMS je prázdny.")
    except Exception as exc:
        medzery.append(f"Funkčný beh náhľadu zlyhal: {type(exc).__name__}")
    return _skore(body), medzery


def _hodnot_stability() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    outbox = _citaj("moduly/outbox_modul.py")
    if "except Exception" in outbox and "FAILED_RETRY" in outbox:
        body += 4
    else:
        medzery.append("Outbox nemá zachytenie výnimky alebo retry stav.")
    if "dry_run" in _citaj("dispecer.py") and "dry_run: bool = True" in _citaj("moduly/gcal_sync_modul.py"):
        body += 3
    else:
        medzery.append("Predvolený dry-run nie je viditeľný v dispečingu alebo GCal module.")
    if "if __name__" in _citaj("app.py") or (ROOT / "app.py").is_file():
        body += 3
    return _skore(body), medzery


def _hodnot_verification() -> tuple[int, list[str]]:
    medzery: list[str] = []
    testy = list((ROOT / "tests").glob("test_*.py"))
    body = min(6, len(testy) * 2)
    if len(testy) < 4:
        medzery.append("Málo unit testov pre nové disciplíny.")
    try:
        import pytest  # noqa: F401

        body += 2
    except Exception:
        medzery.append("pytest nie je dostupný v prostredí.")
    if (ROOT / "tests/test_hitl_invariants.py").is_file():
        body += 2
    else:
        medzery.append("Chýbajú invariant testy pre payload_hash / E.164 / neuvedené.")
    return _skore(body), medzery


def _hodnot_inquiry_search() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    src = _citaj("moduly/search_index_modul.py")
    if "fts5" in src.lower() and "fallback" in src.lower():
        body += 4
    else:
        medzery.append("Vyhľadávanie nemá FTS5 a fallback.")
    if "bez_diakritiky" in src:
        body += 2
    else:
        medzery.append("Chýba normalizácia diakritiky.")
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        import sqlite3

        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE dopyty (id INTEGER PRIMARY KEY, miesto TEXT, org TEXT, sluzby TEXT, datum_akcie TEXT, stav TEXT, poznamka TEXT, text TEXT, predmet TEXT, email TEXT, telefon TEXT, meno TEXT)"
        )
        conn.execute("INSERT INTO dopyty (id, miesto) VALUES (1, 'Piešťany')")
        conn.commit()
        conn.close()
        from moduly.search_index_modul import hladaj_dopyty

        vysledok = hladaj_dopyty("piestany", db_path=db_path)
        if any(int(r.get("id") or 0) == 1 for r in vysledok.get("vysledky") or []):
            body += 4
        else:
            medzery.append("Vyhľadanie 'piestany' nenašlo Piešťany.")
    except Exception as exc:
        medzery.append(f"Search beh zlyhal: {type(exc).__name__}")
    finally:
        for cesta in (db_path, db_path + ".search.db"):
            try:
                os.remove(cesta)
            except OSError:
                pass
    return _skore(body), medzery


def _hodnot_dispatch() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    src = _citaj("moduly/dispatch_policy_modul.py")
    if "travel_buffer" in src and "kolizny_precheck" in src:
        body += 4
    else:
        medzery.append("Dispatch policy nemá travel buffer alebo kolízny pre-check.")
    try:
        from moduly.dispatch_policy_modul import vyhodnot_dispatch

        kolizia = vyhodnot_dispatch(
            {"datum": "2026-12-24", "cas": "10:00", "koniec": "12:00", "km": 90},
            [{"datum": "2026-12-24", "od": "12:05", "do": "13:00"}],
        )
        if kolizia.get("precheck", {}).get("ma_koliziu"):
            body += 3
        else:
            medzery.append("Travel buffer neodhalil tesnú nadväznosť termínov.")
        if kolizia.get("dry_run") is True and kolizia.get("zapis_povoleny") is False:
            body += 3
        else:
            medzery.append("Dispatch v predvolenom režime povoľuje zápis.")
    except Exception as exc:
        medzery.append(f"Dispatch beh zlyhal: {type(exc).__name__}")
    return _skore(body), medzery


def _hodnot_calendar_writes() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    gcal = _citaj("moduly/gcal_sync_modul.py")
    guard = _citaj("moduly/calendar_guard_modul.py")
    if "gcal_write_enabled is True and dry_run is False and schvalene_clovekom is True" in gcal:
        body += 4
    else:
        medzery.append("GCal zápis nemá trojitú bránu.")
    if "etag" in guard.lower() and "dry_run" in guard:
        body += 3
    else:
        medzery.append("Calendar guard nemá ETag alebo dry-run.")
    try:
        from moduly.calendar_guard_modul import priprav_zapis

        vysledok = priprav_zapis({"datum": "2026-12-24", "cas": "09:00", "koniec": "10:00"})
        if vysledok.get("dry_run") is True and vysledok.get("zapis_povoleny") is False:
            body += 3
        else:
            medzery.append("Calendar guard v dry-run povolil zápis.")
    except Exception as exc:
        medzery.append(f"Calendar guard beh zlyhal: {type(exc).__name__}")
    return _skore(body), medzery


def _hodnot_security() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    outbox = _citaj("moduly/outbox_modul.py")
    preview = _citaj("moduly/preview_hub_modul.py")
    if "POVOLENE_SECRET_ENV" in outbox:
        body += 3
    else:
        medzery.append("Chýba allowlist secrets.")
    if "maskuj_citlive" in outbox and "rediguj_chybu" in preview:
        body += 3
    else:
        medzery.append("Chýba maskovanie kontaktov alebo tokenov.")
    try:
        from moduly.outbox_modul import maskuj_citlive, secret_je_povoleny
        from moduly.preview_hub_modul import rediguj_chybu

        maska = maskuj_citlive("mail a@b.sk tel +421901123456 token=xyz")
        if "a@b.sk" not in maska and "+421901123456" not in maska:
            body += 2
        else:
            medzery.append("Maskovanie nechalo kontakt v texte.")
        if secret_je_povoleny("TWILIO_AUTH_TOKEN") and not secret_je_povoleny("RANDOM_SECRET"):
            body += 2
        else:
            medzery.append("Allowlist secrets nepúšťa očakávané kľúče.")
        _ = rediguj_chybu
    except Exception as exc:
        medzery.append(f"Security beh zlyhal: {type(exc).__name__}")
    return _skore(body), medzery


def _hodnot_observability() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    outbox = _citaj("moduly/outbox_modul.py")
    if "correlation_id" in outbox:
        body += 3
    else:
        medzery.append("Outbox nemá correlation_id.")
    if "idempotency_key" in outbox:
        body += 3
    else:
        medzery.append("Outbox nemá idempotency_key.")
    if "_zapis_audit" in outbox:
        body += 2
    else:
        medzery.append("Chýba audit zápis outboxu.")
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        from moduly.outbox_modul import zarad_job

        job = zarad_job("email", "bench", {"to": "a@example.com", "text": "x"}, db_path=db_path)
        if job.get("correlation_id") and job.get("idempotency_key"):
            body += 2
        else:
            medzery.append("Zaradený job nemá correlation_id alebo idempotency_key.")
    except Exception as exc:
        medzery.append(f"Observability beh zlyhal: {type(exc).__name__}")
    finally:
        for cesta in (db_path, db_path + ".runtime.db", db_path + ".audit.jsonl"):
            try:
                os.remove(cesta)
            except OSError:
                pass
    return _skore(body), medzery


def _hodnot_resilience() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    outbox = _citaj("moduly/outbox_modul.py")
    for token, popis in (
        ("timeout", "timeout"),
        ("vypocitaj_backoff", "backoff"),
        ("jitter", "jitter"),
        ("circuit_otvoreny", "circuit/retry guard"),
        ("DLQ", "DLQ"),
        ("claim_job", "claim/release"),
    ):
        if token in outbox:
            body += 1
        else:
            medzery.append(f"Outbox nemá {popis}.")
    try:
        from moduly.outbox_modul import circuit_otvoreny, vypocitaj_backoff

        if vypocitaj_backoff(2) > 0 and circuit_otvoreny(5) and not circuit_otvoreny(1):
            body += 4
        else:
            medzery.append("Backoff alebo circuit guard nevracia očakávané hodnoty.")
    except Exception as exc:
        medzery.append(f"Resilience beh zlyhal: {type(exc).__name__}")
    return _skore(body), medzery


def _hodnot_hitl() -> tuple[int, list[str]]:
    medzery: list[str] = []
    body = 0
    preview = _citaj("moduly/preview_hub_modul.py")
    if "def payload_hash" in preview:
        body += 3
    else:
        medzery.append("Chýba payload_hash pre HITL.")
    if "preview_odoslanie_potvrdene" in preview and "PREVIEW_HASH_KEY" in preview:
        body += 2
    else:
        medzery.append("Potvrdenie nie je viazané na hash náhľadu.")
    if "Koncept / Dry-run" in preview:
        body += 2
    else:
        medzery.append("Predvolený Koncept / Dry-run nie je v Preview Hub.")
    if "template_id" in preview:
        body += 1
    else:
        medzery.append("WhatsApp náhľad nemá template_id.")
    try:
        from moduly.preview_hub_modul import build_inquiry_payload, hitl_potvrdenie_plati, payload_hash

        a = build_inquiry_payload({"klient": "Trnava", "datum": "2026-12-24"})
        b = build_inquiry_payload({"klient": "Nitra", "datum": "2026-12-24"})
        if hitl_potvrdenie_plati(a, payload_hash(a)) and not hitl_potvrdenie_plati(b, payload_hash(a)):
            body += 2
        else:
            medzery.append("Zmena kľúčového poľa nezruší platnosť HITL hashu.")
    except Exception as exc:
        medzery.append(f"HITL beh zlyhal: {type(exc).__name__}")
    return _skore(body), medzery


HODNOTENIA = {
    "functionality": _hodnot_functionality,
    "stability": _hodnot_stability,
    "verification": _hodnot_verification,
    "inquiry_search": _hodnot_inquiry_search,
    "dispatch": _hodnot_dispatch,
    "calendar_writes": _hodnot_calendar_writes,
    "security_hygiene": _hodnot_security,
    "observability": _hodnot_observability,
    "resilience": _hodnot_resilience,
    "hitl_integrity": _hodnot_hitl,
}


def spusti() -> dict[str, Any]:
    vysledky: dict[str, Any] = {}
    vsetky_medzery: list[str] = []
    for nazov in DISCIPLINY:
        skore, medzery = HODNOTENIA[nazov]()
        vysledky[nazov] = {"score": skore, "gaps": medzery}
        vsetky_medzery.extend(f"{nazov}: {m}" for m in medzery)
    spolu = sum(int(vysledky[n]["score"]) for n in DISCIPLINY)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    riadky = [
        "# Benchmark report",
        "",
        f"Celkom: **{spolu} / 100**",
        "",
        "| Disciplína | Skóre |",
        "|---|---|",
    ]
    for nazov in DISCIPLINY:
        riadky.append(f"| {nazov} | {vysledky[nazov]['score']} / 10 |")
    riadky.extend(["", "## Najväčšie medzery", ""])
    if vsetky_medzery:
        riadky.extend(f"- {m}" for m in vsetky_medzery)
    else:
        riadky.append("- Žiadne otvorené medzery v meraných kontrolách.")
    riadky.extend(
        [
            "",
            "Predvolený režim ostáva Koncept / Dry-run. Benchmark nezapisuje do asistent.db ani do Archívu.",
            "",
        ]
    )
    REPORT_PATH.write_text("\n".join(riadky), encoding="utf-8")
    return {"total": spolu, "disciplines": vysledky, "gaps": vsetky_medzery, "report": str(REPORT_PATH)}


def main() -> int:
    vysledok = spusti()
    print(f"Benchmark: {vysledok['total']} / 100")
    for nazov in DISCIPLINY:
        info = vysledok["disciplines"][nazov]
        print(f"- {nazov}: {info['score']} / 10")
        for medzera in info["gaps"]:
            print(f"    gap: {medzera}")
    print(f"Report: {vysledok['report']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

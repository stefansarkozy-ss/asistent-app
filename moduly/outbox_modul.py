# ==============================================================================
# moduly/outbox_modul.py - ODOLNÝ OUTBOX PRE EXTERNÉ AKCIE (najprv Google Kalendár)
# Hlavný zápis dopytu ostáva nezávislý od tokenu, siete aj API.
# Existujúce tabuľky dopyty / kniha_jazd a Archív sa nemenia.
# ==============================================================================

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime
from typing import Any, Callable

KANALY = ("gcal", "email", "sms", "whatsapp")
STAVY = ("PENDING", "SENT", "FAILED_RETRY", "PARKED")
PREDVOLENE_MAX_POKUSY = 5

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREDVOLENA_DB = os.path.join(BASE_DIR, "asistent.db")

Odosielatel = Callable[[dict[str, Any]], dict[str, Any]]


def _teraz() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _db_cesta(db_path: str | None = None) -> str:
    if db_path:
        return db_path
    try:
        from databaze import DB_PATH

        return str(DB_PATH)
    except Exception:
        return PREDVOLENA_DB


def _spojenie(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(_db_cesta(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000")
    except sqlite3.Error:
        pass
    return conn


def init_outbox_table(db_path: str | None = None) -> None:
    """Vytvorí samostatnú tabuľku outbox_queue. Existujúce tabuľky nemení."""
    conn = _spojenie(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outbox_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                idempotency_key TEXT NOT NULL UNIQUE,
                channel TEXT NOT NULL,
                entity_id TEXT,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING',
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 5,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def _kanonicky_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    data = payload if isinstance(payload, dict) else {}
    return {
        "partner": str(data.get("partner") or data.get("miesto") or "").strip(),
        "miesto": str(data.get("miesto") or data.get("partner") or "").strip(),
        "sluzba": str(data.get("sluzba") or "").strip(),
        "datum": str(data.get("datum") or "").strip(),
        "cas": str(data.get("cas") or "").strip(),
        "koniec": str(data.get("koniec") or "").strip(),
        "odchod": str(data.get("odchod") or "").strip(),
        "krajina": str(data.get("krajina") or "").strip(),
        "to": str(data.get("to") or data.get("email") or "").strip(),
        "telefon": str(data.get("telefon") or data.get("telefon_e164") or "").strip(),
        "subject": str(data.get("subject") or "").strip(),
        "text": str(data.get("text") or data.get("copy_text") or "").strip(),
        "rezim": str(data.get("rezim") or "").strip(),
    }


def make_idempotency_key(
    channel: str,
    entity_id: Any,
    payload: dict[str, Any] | None = None,
) -> str:
    """Stabilný kľúč proti duplicitnej udalosti pri opakovanom kliknutí alebo retry."""
    telo = {
        "channel": str(channel or "").strip().lower(),
        "entity_id": str(entity_id or "").strip(),
        "payload": _kanonicky_payload(payload),
    }
    surove = json.dumps(telo, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(surove.encode("utf-8")).hexdigest()


def _riadok_na_dict(riadok: sqlite3.Row | None) -> dict[str, Any] | None:
    if riadok is None:
        return None
    zaznam = dict(riadok)
    try:
        zaznam["payload"] = json.loads(str(zaznam.get("payload_json") or "{}"))
    except json.JSONDecodeError:
        zaznam["payload"] = {}
    return zaznam


def najdi_job_podla_kluca(idempotency_key: str, db_path: str | None = None) -> dict[str, Any] | None:
    init_outbox_table(db_path)
    conn = _spojenie(db_path)
    try:
        riadok = conn.execute(
            "SELECT * FROM outbox_queue WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        return _riadok_na_dict(riadok)
    finally:
        conn.close()


def najdi_job(job_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    init_outbox_table(db_path)
    conn = _spojenie(db_path)
    try:
        riadok = conn.execute("SELECT * FROM outbox_queue WHERE id = ?", (int(job_id),)).fetchone()
        return _riadok_na_dict(riadok)
    finally:
        conn.close()


def zarad_job(
    channel: str,
    entity_id: Any,
    payload: dict[str, Any] | None,
    *,
    max_attempts: int = PREDVOLENE_MAX_POKUSY,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Zaradí job. Rovnaký idempotency_key vráti existujúci záznam."""
    kanal = str(channel or "").strip().lower()
    if kanal not in KANALY:
        raise ValueError(f"Neznámy outbox kanál: {channel}")
    init_outbox_table(db_path)
    kluc = make_idempotency_key(kanal, entity_id, payload)
    existujuci = najdi_job_podla_kluca(kluc, db_path)
    if existujuci is not None:
        existujuci["created"] = False
        return existujuci

    teraz = _teraz()
    conn = _spojenie(db_path)
    try:
        try:
            cur = conn.execute(
                """
                INSERT INTO outbox_queue (
                    idempotency_key, channel, entity_id, payload_json, status,
                    attempts, max_attempts, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'PENDING', 0, ?, '', ?, ?)
                """,
                (
                    kluc,
                    kanal,
                    str(entity_id or ""),
                    json.dumps(payload or {}, ensure_ascii=False),
                    int(max_attempts or PREDVOLENE_MAX_POKUSY),
                    teraz,
                    teraz,
                ),
            )
            conn.commit()
            job_id = int(cur.lastrowid or 0)
        except sqlite3.IntegrityError:
            conn.rollback()
            existujuci = najdi_job_podla_kluca(kluc, db_path)
            if existujuci is None:
                raise
            existujuci["created"] = False
            return existujuci
    finally:
        conn.close()

    job = najdi_job(job_id, db_path) or {}
    job["created"] = True
    return job


def zoznam_jobov(limit: int = 20, db_path: str | None = None) -> list[dict[str, Any]]:
    init_outbox_table(db_path)
    conn = _spojenie(db_path)
    try:
        riadky = conn.execute(
            """
            SELECT * FROM outbox_queue
            ORDER BY id DESC
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()
        return [_riadok_na_dict(r) or {} for r in riadky]
    finally:
        conn.close()


def _aktualizuj_job(
    job_id: int,
    *,
    status: str,
    attempts: int,
    last_error: str,
    db_path: str | None = None,
) -> dict[str, Any]:
    conn = _spojenie(db_path)
    try:
        conn.execute(
            """
            UPDATE outbox_queue
            SET status = ?, attempts = ?, last_error = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, int(attempts), str(last_error or ""), _teraz(), int(job_id)),
        )
        conn.commit()
    finally:
        conn.close()
    return najdi_job(job_id, db_path) or {}


def _cititelny_dovod(vysledok: dict[str, Any] | None, vynimka: BaseException | None = None) -> str:
    if vynimka is not None:
        text = str(vynimka).strip() or type(vynimka).__name__
        nizke = text.lower()
        if "token" in nizke or "credential" in nizke:
            return f"Chýba alebo je neplatný token Google Kalendára: {text}"
        if "scope" in nizke or "insufficient" in nizke:
            return f"Chýba oprávnenie (scope) pre Google Kalendár: {text}"
        if any(k in nizke for k in ("timed out", "timeout", "network", "connection", "unreachable")):
            return f"Sieť alebo Google API nie sú dostupné: {text}"
        return f"{type(vynimka).__name__}: {text}"

    data = vysledok if isinstance(vysledok, dict) else {}
    sprava = str(data.get("message") or data.get("dovod") or data.get("reason") or "").strip()
    if "Chýba platný token alebo credentials pre Google Kalendár." in sprava:
        return "Chýba platný token alebo credentials pre Google Kalendár."
    if sprava:
        return sprava
    if data.get("blocked") and str(data.get("reason") or "") == "dry_run":
        return "Zápis do Google Kalendára je vypnutý (DRY-RUN / bez jednorazového povolenia)."
    return "Externá akcia sa nepodarila."


def _je_parkovanie(dovod: str, vysledok: dict[str, Any] | None = None) -> bool:
    data = vysledok if isinstance(vysledok, dict) else {}
    reason = str(data.get("reason") or data.get("status") or "").strip().lower()
    if reason in {
        "dry_run",
        "chranena_vazba",
        "vynimka_nepotvrdena",
        "draft",
        "preview_only",
        "chyba_potvrdenie",
        "neplatny_prijemca",
        "neplatny_telefon",
        "neplatny_whatsapp",
        "chyba_sablona",
        "block_needs_human",
    }:
        return True
    nizke = dovod.lower()
    park_tokeny = (
        "dry-run",
        "dry_run",
        "gcal_write_enabled",
        "jednorazového povolenia",
        "jednorazoveho povolenia",
        "ručnom schválení",
        "rucnom schvaleni",
        "scope",
        "insufficient",
        "oprávnenie",
        "opravnenie",
        "chránené väzby",
        "chranene vazby",
        "koncept",
        "draft",
        "preview_only",
        "queued_draft",
        "potvrdenie človekom",
        "potvrdenie clovekom",
        "neplatný e-mail",
        "neplatny e-mail",
        "príjemcu",
        "prijemcu",
        "block_needs_human",
        "e.164",
        "whatsapp:+",
        "príznak šablóny",
        "priznak sablony",
    )
    return any(tok in nizke for tok in park_tokeny)


def _uspech(vysledok: dict[str, Any] | None) -> bool:
    data = vysledok if isinstance(vysledok, dict) else {}
    if data.get("ok") is True and data.get("zapisane_do_kalendara") is True:
        return True
    if data.get("ok") is True and str(data.get("gcal_event_id") or "").strip():
        return True
    return data.get("status") == "SENT"


def _predvoleny_gcal_odosielatel(job: dict[str, Any]) -> dict[str, Any]:
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    from moduly.gcal_sync_modul import odosli_udalost_s_kontrolou

    zdroj_id = None
    try:
        if str(job.get("entity_id") or "").strip():
            zdroj_id = int(job.get("entity_id"))
    except (TypeError, ValueError):
        zdroj_id = None

    return odosli_udalost_s_kontrolou(
        zdroj_modul="outbox",
        zdroj_id=zdroj_id,
        sluzba=str(payload.get("sluzba") or "Služba"),
        organizacia=str(payload.get("partner") or payload.get("miesto") or ""),
        miesto=str(payload.get("miesto") or payload.get("partner") or ""),
        datum_str=str(payload.get("datum") or ""),
        zaciatok_str=str(payload.get("cas") or "09:00"),
        koniec_str=str(payload.get("koniec") or "15:00"),
        odchod_str=str(payload.get("odchod") or payload.get("cas") or "09:00"),
        popis=str(payload.get("poznamka") or ""),
        krajina_kod=str(payload.get("krajina") or "SR"),
        vyzaduje_vynimku=bool(payload.get("vyzaduje_vynimku")),
        vynimka_potvrdena=bool(payload.get("vynimka_potvrdena")),
        gcal_write_enabled=payload.get("gcal_write_enabled") is True,
        dry_run=payload.get("dry_run") is not False,
        schvalene_clovekom=payload.get("schvalene_clovekom") is True,
    )


def spracuj_job(
    job_id: int,
    *,
    odosielatel: Odosielatel | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Jednorazový pokus. Chyba ostane v outboxe a nezhodí volajúci tok."""
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    if job.get("status") == "SENT":
        job["ok"] = True
        return job

    attempts = int(job.get("attempts") or 0) + 1
    max_attempts = int(job.get("max_attempts") or PREDVOLENE_MAX_POKUSY)
    kanal = str(job.get("channel") or "")
    vysledok: dict[str, Any] = {}
    dovod = ""
    try:
        if odosielatel is not None:
            vysledok = odosielatel(job) or {}
        elif kanal == "gcal":
            vysledok = _predvoleny_gcal_odosielatel(job)
        elif kanal in {"email", "sms", "whatsapp"}:
            from moduly.connectors_modul import spracuj_kanalovy_job

            vysledok = spracuj_kanalovy_job(job)
        else:
            vysledok = {
                "ok": False,
                "blocked": True,
                "reason": "kanal_nie_je_aktivny",
                "message": f"Kanál {kanal} je pripravený, ale ešte nie je zapnutý.",
            }
        if _uspech(vysledok):
            job = _aktualizuj_job(job_id, status="SENT", attempts=attempts, last_error="", db_path=db_path)
            job["ok"] = True
            job["vysledok"] = vysledok
            return job
        dovod = _cititelny_dovod(vysledok)
    except Exception as exc:
        dovod = _cititelny_dovod(None, exc)
        vysledok = {"ok": False, "message": dovod}

    explicit = str(vysledok.get("status") or "").strip().upper()
    if explicit == "BLOCK_NEEDS_HUMAN":
        status = "PARKED"
        if "BLOCK_NEEDS_HUMAN" not in dovod:
            dovod = f"BLOCK_NEEDS_HUMAN: {dovod}"
    elif explicit == "FAILED_RETRY" and attempts < max_attempts:
        status = "FAILED_RETRY"
    elif _je_parkovanie(dovod, vysledok) or attempts >= max_attempts:
        status = "PARKED"
    else:
        status = "FAILED_RETRY"
    job = _aktualizuj_job(job_id, status=status, attempts=attempts, last_error=dovod, db_path=db_path)
    job["ok"] = False
    job["vysledok"] = vysledok
    return job


def retry_job(
    job_id: int,
    *,
    odosielatel: Odosielatel | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    if job.get("status") not in {"PENDING", "FAILED_RETRY"}:
        job["ok"] = job.get("status") == "SENT"
        return job
    return spracuj_job(job_id, odosielatel=odosielatel, db_path=db_path)


def zarad_a_skus_gcal(
    entity_id: Any,
    payload: dict[str, Any] | None,
    *,
    gcal_write_enabled: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
    odosielatel: Odosielatel | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """
    Zaradí GCal job a spraví jeden pokus.
    Trojitá brána ostáva v payload; ostrý zápis sa nezapína natvrdo.
    """
    telo = dict(payload or {})
    telo["gcal_write_enabled"] = gcal_write_enabled is True
    telo["dry_run"] = dry_run is not False
    telo["schvalene_clovekom"] = schvalene_clovekom is True
    job = zarad_job("gcal", entity_id, telo, db_path=db_path)
    if job.get("status") == "SENT":
        job["ok"] = True
        return job
    if job.get("created") is False and job.get("status") == "PARKED":
        job["ok"] = False
        return job
    return spracuj_job(int(job["id"]), odosielatel=odosielatel, db_path=db_path)


KANALY_KONCEPT = ("email", "sms", "whatsapp")
KONCEPT_DOVOD = "Koncept je pripravený. Ostré odosielanie ešte nie je zapnuté."


def queue_channel_draft(
    channel: str,
    entity_id: Any,
    payload: dict[str, Any] | None,
    *,
    db_path: str | None = None,
    last_error: str | None = None,
) -> dict[str, Any]:
    """
    Pripraví koncept e-mailu / SMS / WhatsApp vo fronte.
    Job ostane PARKED a žiadny konektor sa nespustí.
    """
    kanal = str(channel or "").strip().lower()
    if kanal not in KANALY_KONCEPT:
        raise ValueError(f"Koncept možno pripraviť len pre kanály: {', '.join(KANALY_KONCEPT)}")
    telo = dict(payload or {})
    telo["draft"] = True
    telo["odosielanie"] = False
    job = zarad_job(kanal, entity_id, telo, db_path=db_path)
    if job.get("status") == "SENT":
        job["ok"] = True
        return job
    job = _aktualizuj_job(
        int(job["id"]),
        status="PARKED",
        attempts=int(job.get("attempts") or 0),
        last_error=str(last_error or KONCEPT_DOVOD),
        db_path=db_path,
    )
    job["ok"] = True
    job["draft"] = True
    return job

# ==============================================================================
# moduly/outbox_modul.py - ODOLNÝ OUTBOX PRE EXTERNÉ AKCIE (najprv Google Kalendár)
# Hlavný zápis dopytu ostáva nezávislý od tokenu, siete aj API.
# Existujúce tabuľky dopyty / kniha_jazd a Archív sa nemenia.
# Runtime zámky a audit ostávajú v sidecar súboroch mimo schémy asistent.db.
# ==============================================================================

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable

KANALY = ("gcal", "email", "sms", "whatsapp")
STAVY = ("PENDING", "SENT", "FAILED_RETRY", "PARKED", "DLQ", "ARCHIVED")
PREDVOLENE_MAX_POKUSY = 5
PREDVOLENY_LOCK_TTL_S = 30
PREDVOLENY_TIMEOUT_S = 20
CIRCUIT_PRAH = 5

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREDVOLENA_DB = os.path.join(BASE_DIR, "asistent.db")

Odosielatel = Callable[[dict[str, Any]], dict[str, Any]]

POVOLENE_SECRET_ENV = frozenset(
    {
        "ETIEN_TWILIO_ACCOUNT_SID",
        "TWILIO_ACCOUNT_SID",
        "ETIEN_TWILIO_AUTH_TOKEN",
        "TWILIO_AUTH_TOKEN",
        "ETIEN_TWILIO_FROM",
        "TWILIO_FROM",
        "TWILIO_SMS_FROM",
        "ETIEN_TWILIO_WHATSAPP_FROM",
        "TWILIO_WHATSAPP_FROM",
        "ETIEN_SMTP_HOST",
        "SMTP_HOST",
        "ETIEN_SMTP_PORT",
        "SMTP_PORT",
        "ETIEN_SMTP_USER",
        "SMTP_USER",
        "ETIEN_SMTP_PASSWORD",
        "SMTP_PASSWORD",
        "SMTP_PASS",
        "ETIEN_SMTP_PASS",
        "ETIEN_SMTP_FROM",
        "SMTP_FROM",
        "ETIEN_GCAL_CALENDAR_ID",
    }
)

_EMAIL_RE = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)
_TEL_RE = re.compile(r"\+?\d[\d\s\-]{7,}\d")
_TOKEN_RE = re.compile(
    r"(?i)(bearer\s+[a-z0-9._\-]+|token[=:]\s*\S+|auth[_-]?token[=:]\s*\S+|password[=:]\s*\S+|sid[=:]\s*\S+)"
)


def _teraz() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _teraz_dt() -> datetime:
    return datetime.now()


def _db_cesta(db_path: str | None = None) -> str:
    if db_path:
        return db_path
    try:
        from databaze import DB_PATH

        return str(DB_PATH)
    except Exception:
        return PREDVOLENA_DB


def _runtime_cesta(db_path: str | None = None) -> str:
    return _db_cesta(db_path) + ".runtime.db"


def _audit_cesta(db_path: str | None = None) -> str:
    if db_path:
        return db_path + ".audit.jsonl"
    logs = os.path.join(BASE_DIR, "logs")
    os.makedirs(logs, exist_ok=True)
    return os.path.join(logs, "outbox_audit.jsonl")


def _spojenie(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(_db_cesta(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000")
    except sqlite3.Error:
        pass
    return conn


def _runtime_spojenie(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(_runtime_cesta(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000")
    except sqlite3.Error:
        pass
    return conn


def maskuj_citlive(text: Any) -> str:
    """Skryje e-maily, telefóny a tokeny v chybových správach."""
    surove = str(text or "")
    surove = _EMAIL_RE.sub("[email]", surove)
    surove = _TEL_RE.sub("[telefon]", surove)
    surove = _TOKEN_RE.sub("[secret]", surove)
    return surove


def secret_je_povoleny(nazov: str) -> bool:
    return str(nazov or "").strip() in POVOLENE_SECRET_ENV


def vypocitaj_backoff(
    pokus: int,
    *,
    zaklad_s: float = 0.5,
    strop_s: float = 30.0,
    jitter: bool = True,
) -> float:
    """Exponenciálny backoff s voliteľným jitterom."""
    n = max(0, int(pokus))
    hodnota = min(float(strop_s), float(zaklad_s) * (2 ** n))
    if jitter:
        hodnota = hodnota * (0.5 + random.random() * 0.5)
    return round(hodnota, 3)


def circuit_otvoreny(zlyhania: int, prah: int = CIRCUIT_PRAH) -> bool:
    return int(zlyhania or 0) >= int(prah)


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
    _init_runtime(db_path)


def _init_runtime(db_path: str | None = None) -> None:
    conn = _runtime_spojenie(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outbox_runtime (
                job_id INTEGER PRIMARY KEY,
                correlation_id TEXT NOT NULL,
                lock_owner TEXT,
                lock_until TEXT,
                claimed_at TEXT,
                circuit_failures INTEGER NOT NULL DEFAULT 0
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


def _zapis_audit(udalost: dict[str, Any], db_path: str | None = None) -> None:
    zaznam = dict(udalost)
    zaznam["ts"] = _teraz()
    if "last_error" in zaznam:
        zaznam["last_error"] = maskuj_citlive(zaznam.get("last_error"))
    try:
        with open(_audit_cesta(db_path), "a", encoding="utf-8") as subor:
            subor.write(json.dumps(zaznam, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _runtime_riadok(job_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    _init_runtime(db_path)
    conn = _runtime_spojenie(db_path)
    try:
        riadok = conn.execute(
            "SELECT * FROM outbox_runtime WHERE job_id = ?",
            (int(job_id),),
        ).fetchone()
        return dict(riadok) if riadok is not None else None
    finally:
        conn.close()


def _uloz_runtime(
    job_id: int,
    *,
    correlation_id: str,
    lock_owner: str = "",
    lock_until: str = "",
    claimed_at: str = "",
    circuit_failures: int | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    _init_runtime(db_path)
    exist = _runtime_riadok(job_id, db_path) or {}
    failures = int(exist.get("circuit_failures") or 0) if circuit_failures is None else int(circuit_failures)
    conn = _runtime_spojenie(db_path)
    try:
        conn.execute(
            """
            INSERT INTO outbox_runtime (
                job_id, correlation_id, lock_owner, lock_until, claimed_at, circuit_failures
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                correlation_id = excluded.correlation_id,
                lock_owner = excluded.lock_owner,
                lock_until = excluded.lock_until,
                claimed_at = excluded.claimed_at,
                circuit_failures = excluded.circuit_failures
            """,
            (
                int(job_id),
                str(correlation_id or exist.get("correlation_id") or uuid.uuid4().hex),
                str(lock_owner or ""),
                str(lock_until or ""),
                str(claimed_at or ""),
                failures,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return _runtime_riadok(job_id, db_path) or {}


def _dopln_runtime(job: dict[str, Any] | None, db_path: str | None = None) -> dict[str, Any] | None:
    if job is None:
        return None
    runtime = _runtime_riadok(int(job.get("id") or 0), db_path) or {}
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    job["correlation_id"] = str(
        runtime.get("correlation_id") or payload.get("correlation_id") or ""
    )
    job["lock_owner"] = str(runtime.get("lock_owner") or "")
    job["lock_until"] = str(runtime.get("lock_until") or "")
    job["circuit_failures"] = int(runtime.get("circuit_failures") or 0)
    return job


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
        return _dopln_runtime(_riadok_na_dict(riadok), db_path)
    finally:
        conn.close()


def najdi_job(job_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    init_outbox_table(db_path)
    conn = _spojenie(db_path)
    try:
        riadok = conn.execute("SELECT * FROM outbox_queue WHERE id = ?", (int(job_id),)).fetchone()
        return _dopln_runtime(_riadok_na_dict(riadok), db_path)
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
    from moduly.citlivost_modul import priprav_payload_pre_zapis

    kontrola = priprav_payload_pre_zapis(payload)
    if not kontrola.get("povolene"):
        return {
            "ok": False,
            "created": False,
            "status": "PARKED",
            "channel": kanal,
            "last_error": str(kontrola.get("dovod") or "Citlivý obsah vyžaduje ručné spracovanie mimo AI."),
            "odmietnute": True,
        }
    init_outbox_table(db_path)
    telo = dict(kontrola.get("payload") or {})
    correlation_id = str(telo.get("correlation_id") or "").strip() or uuid.uuid4().hex
    telo["correlation_id"] = correlation_id
    kluc = make_idempotency_key(kanal, entity_id, telo)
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
                    json.dumps(telo, ensure_ascii=False),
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

    _uloz_runtime(job_id, correlation_id=correlation_id, db_path=db_path)
    job = najdi_job(job_id, db_path) or {}
    job["created"] = True
    _zapis_audit(
        {
            "event": "enqueue",
            "job_id": job_id,
            "channel": kanal,
            "idempotency_key": kluc,
            "correlation_id": correlation_id,
        },
        db_path,
    )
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
        return [_dopln_runtime(_riadok_na_dict(r), db_path) or {} for r in riadky]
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
            (status, int(attempts), maskuj_citlive(last_error), _teraz(), int(job_id)),
        )
        conn.commit()
    finally:
        conn.close()
    return najdi_job(job_id, db_path) or {}


def uvolni_stale_locky(
    *,
    ttl_s: int = PREDVOLENY_LOCK_TTL_S,
    db_path: str | None = None,
    teraz: datetime | None = None,
) -> int:
    """Uvoľní zámky, ktorým vypršal TTL."""
    _init_runtime(db_path)
    hranica = (teraz or _teraz_dt()) - timedelta(seconds=0)
    conn = _runtime_spojenie(db_path)
    uvolnene = 0
    try:
        riadky = conn.execute(
            "SELECT job_id, lock_until FROM outbox_runtime WHERE lock_owner IS NOT NULL AND lock_owner != ''"
        ).fetchall()
        for riadok in riadky:
            lock_until = str(riadok["lock_until"] or "")
            stale = False
            if not lock_until:
                stale = True
            else:
                try:
                    stale = datetime.strptime(lock_until, "%Y-%m-%d %H:%M:%S") <= hranica
                except ValueError:
                    stale = True
            if stale:
                conn.execute(
                    """
                    UPDATE outbox_runtime
                    SET lock_owner = '', lock_until = '', claimed_at = ''
                    WHERE job_id = ?
                    """,
                    (int(riadok["job_id"]),),
                )
                uvolnene += 1
        conn.commit()
    finally:
        conn.close()
    _ = ttl_s
    return uvolnene


def claim_job(
    job_id: int,
    owner: str,
    *,
    ttl_s: int = PREDVOLENY_LOCK_TTL_S,
    db_path: str | None = None,
    teraz: datetime | None = None,
) -> dict[str, Any]:
    """Idempotentný claim. Rovnaký owner môže claim zopakovať; cudzí zámok platí do TTL."""
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    uvolni_stale_locky(ttl_s=ttl_s, db_path=db_path, teraz=teraz)
    runtime = _runtime_riadok(int(job_id), db_path) or {}
    aktualny_owner = str(runtime.get("lock_owner") or "")
    vlastnik = str(owner or "").strip() or "worker"
    if aktualny_owner and aktualny_owner != vlastnik:
        job["ok"] = False
        job["claimed"] = False
        job["last_error"] = "Job je zamknutý iným workerom."
        return job
    now = teraz or _teraz_dt()
    until = (now + timedelta(seconds=max(1, int(ttl_s)))).strftime("%Y-%m-%d %H:%M:%S")
    correlation_id = str(job.get("correlation_id") or runtime.get("correlation_id") or uuid.uuid4().hex)
    _uloz_runtime(
        int(job_id),
        correlation_id=correlation_id,
        lock_owner=vlastnik,
        lock_until=until,
        claimed_at=now.strftime("%Y-%m-%d %H:%M:%S"),
        db_path=db_path,
    )
    job = najdi_job(job_id, db_path) or job
    job["ok"] = True
    job["claimed"] = True
    _zapis_audit(
        {
            "event": "claim",
            "job_id": int(job_id),
            "owner": vlastnik,
            "correlation_id": correlation_id,
            "idempotency_key": job.get("idempotency_key"),
        },
        db_path,
    )
    return job


def release_job(
    job_id: int,
    owner: str,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Idempotentný release. Cudzí owner zámok neuvoľní."""
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    runtime = _runtime_riadok(int(job_id), db_path) or {}
    aktualny_owner = str(runtime.get("lock_owner") or "")
    vlastnik = str(owner or "").strip() or "worker"
    if aktualny_owner and aktualny_owner != vlastnik:
        job["ok"] = False
        job["released"] = False
        job["last_error"] = "Release môže spraviť len vlastník zámku."
        return job
    _uloz_runtime(
        int(job_id),
        correlation_id=str(job.get("correlation_id") or runtime.get("correlation_id") or uuid.uuid4().hex),
        lock_owner="",
        lock_until="",
        claimed_at="",
        db_path=db_path,
    )
    job = najdi_job(job_id, db_path) or job
    job["ok"] = True
    job["released"] = True
    _zapis_audit(
        {
            "event": "release",
            "job_id": int(job_id),
            "owner": vlastnik,
            "correlation_id": job.get("correlation_id"),
        },
        db_path,
    )
    return job


def presun_do_dlq(
    job_id: int,
    dovod: str,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    job = _aktualizuj_job(
        int(job_id),
        status="DLQ",
        attempts=int(job.get("attempts") or 0),
        last_error=dovod,
        db_path=db_path,
    )
    job["ok"] = False
    _zapis_audit(
        {
            "event": "dlq",
            "job_id": int(job_id),
            "correlation_id": job.get("correlation_id"),
            "last_error": dovod,
        },
        db_path,
    )
    return job


def _cititelny_dovod(vysledok: dict[str, Any] | None, vynimka: BaseException | None = None) -> str:
    if vynimka is not None:
        text = str(vynimka).strip() or type(vynimka).__name__
        nizke = text.lower()
        if "token" in nizke or "credential" in nizke:
            return maskuj_citlive(f"Chýba alebo je neplatný token Google Kalendára: {text}")
        if "scope" in nizke or "insufficient" in nizke:
            return maskuj_citlive(f"Chýba oprávnenie (scope) pre Google Kalendár: {text}")
        if any(k in nizke for k in ("timed out", "timeout", "network", "connection", "unreachable")):
            return maskuj_citlive(f"Sieť alebo Google API nie sú dostupné: {text}")
        return maskuj_citlive(f"{type(vynimka).__name__}: {text}")

    data = vysledok if isinstance(vysledok, dict) else {}
    sprava = str(data.get("message") or data.get("dovod") or data.get("reason") or "").strip()
    if "Chýba platný token alebo credentials pre Google Kalendár." in sprava:
        return "Chýba platný token alebo credentials pre Google Kalendár."
    if sprava:
        return maskuj_citlive(sprava)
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
        "payload_hash_mismatch",
        "etag_mismatch",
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
        "payload_hash",
        "etag",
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
        payload_hash=str(payload.get("payload_hash") or ""),
        ocakavany_hash=str(payload.get("potvrdeny_hash") or payload.get("ocakavany_hash") or payload.get("payload_hash") or ""),
        ocakavany_etag=str(payload.get("etag") or payload.get("ocakavany_etag") or ""),
        verzia=str(payload.get("verzia") or payload.get("payload_hash") or "1"),
        existujuce_terminy=payload.get("existujuce_terminy") if isinstance(payload.get("existujuce_terminy"), list) else None,
    )


def spracuj_job(
    job_id: int,
    *,
    odosielatel: Odosielatel | None = None,
    db_path: str | None = None,
    owner: str = "outbox-worker",
    timeout_s: float = PREDVOLENY_TIMEOUT_S,
) -> dict[str, Any]:
    """Jednorazový pokus. Chyba ostane v outboxe a nezhodí volajúci tok."""
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    if job.get("status") == "SENT":
        job["ok"] = True
        return job
    if job.get("status") in {"DLQ", "ARCHIVED"}:
        job["ok"] = False
        return job

    if circuit_otvoreny(int(job.get("circuit_failures") or 0)):
        return presun_do_dlq(job_id, "Circuit guard: opakované zlyhania, job je v DLQ.", db_path=db_path)

    claimed = claim_job(job_id, owner, db_path=db_path)
    if claimed.get("claimed") is not True:
        claimed["ok"] = False
        return claimed

    attempts = int(job.get("attempts") or 0) + 1
    max_attempts = int(job.get("max_attempts") or PREDVOLENE_MAX_POKUSY)
    kanal = str(job.get("channel") or "")
    vysledok: dict[str, Any] = {}
    dovod = ""
    try:
        if timeout_s is not None and float(timeout_s) <= 0:
            raise TimeoutError("Outbox timeout vypršal pred odoslaním.")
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
            release_job(job_id, owner, db_path=db_path)
            _zapis_audit(
                {
                    "event": "sent",
                    "job_id": job_id,
                    "correlation_id": job.get("correlation_id"),
                    "idempotency_key": job.get("idempotency_key"),
                },
                db_path,
            )
            return job
        dovod = _cititelny_dovod(vysledok)
    except Exception as exc:
        dovod = _cititelny_dovod(None, exc)
        vysledok = {"ok": False, "message": dovod}

    explicit = str(vysledok.get("status") or "").strip().upper()
    failures = int(job.get("circuit_failures") or 0) + 1
    runtime = _runtime_riadok(job_id, db_path) or {}
    _uloz_runtime(
        job_id,
        correlation_id=str(job.get("correlation_id") or runtime.get("correlation_id") or uuid.uuid4().hex),
        lock_owner=str(runtime.get("lock_owner") or ""),
        lock_until=str(runtime.get("lock_until") or ""),
        claimed_at=str(runtime.get("claimed_at") or ""),
        circuit_failures=failures,
        db_path=db_path,
    )
    if explicit == "BLOCK_NEEDS_HUMAN":
        status = "PARKED"
        if "BLOCK_NEEDS_HUMAN" not in dovod:
            dovod = f"BLOCK_NEEDS_HUMAN: {dovod}"
    elif explicit == "FAILED_RETRY" and attempts < max_attempts:
        status = "FAILED_RETRY"
    elif _je_parkovanie(dovod, vysledok):
        status = "PARKED"
    elif attempts >= max_attempts or circuit_otvoreny(failures):
        status = "DLQ"
    else:
        status = "FAILED_RETRY"
    job = _aktualizuj_job(job_id, status=status, attempts=attempts, last_error=dovod, db_path=db_path)
    job["ok"] = False
    job["vysledok"] = vysledok
    job["backoff_s"] = vypocitaj_backoff(attempts)
    release_job(job_id, owner, db_path=db_path)
    _zapis_audit(
        {
            "event": "attempt",
            "job_id": job_id,
            "status": status,
            "correlation_id": job.get("correlation_id"),
            "idempotency_key": job.get("idempotency_key"),
            "last_error": dovod,
        },
        db_path,
    )
    return job


def retry_job(
    job_id: int,
    *,
    odosielatel: Odosielatel | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Retry platí len pre PENDING a FAILED_RETRY. DLQ limit pokusov ostáva vyčerpaný."""
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    if job.get("status") not in {"PENDING", "FAILED_RETRY"}:
        job["ok"] = job.get("status") == "SENT"
        return job
    return spracuj_job(job_id, odosielatel=odosielatel, db_path=db_path)


def archivuj_dlq_job(
    job_id: int,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    """
    Bezpečne uzavrie starý DLQ záznam. Pokusy ostávajú, odoslanie sa nespúšťa.
    Postup: retry_job DLQ nespúšťa; archivácia nič neodošle; re-queue vyžaduje
    potvrdenie človekom a pripraví nový PARKED koncept bez resetu starého limitu.
    """
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    if job.get("status") == "ARCHIVED":
        job["ok"] = True
        return job
    if job.get("status") != "DLQ":
        job["ok"] = False
        job["last_error"] = "Archivovať možno len záznam v stave DLQ."
        return job
    job = _aktualizuj_job(
        int(job_id),
        status="ARCHIVED",
        attempts=int(job.get("attempts") or 0),
        last_error=maskuj_citlive(str(job.get("last_error") or "DLQ záznam bol archivovaný.")),
        db_path=db_path,
    )
    job["ok"] = True
    _zapis_audit(
        {
            "event": "dlq_archive",
            "job_id": int(job_id),
            "correlation_id": job.get("correlation_id"),
            "attempts": int(job.get("attempts") or 0),
        },
        db_path,
    )
    return job


def requeue_dlq_job(
    job_id: int,
    *,
    potvrdene_clovekom: bool = False,
    db_path: str | None = None,
) -> dict[str, Any]:
    """
    Pripraví nový koncept z DLQ. Vyžaduje ľudské potvrdenie.
    Pôvodný job ostane s vyčerpanými pokusmi a archivuje sa.
    Nový záznam je PARKED koncept, bez odoslania a bez resetu starého limitu.
    """
    job = najdi_job(job_id, db_path)
    if job is None:
        return {"ok": False, "status": "PARKED", "last_error": f"Outbox job #{job_id} neexistuje."}
    if job.get("status") != "DLQ":
        job["ok"] = False
        job["last_error"] = "Znova pripraviť možno len záznam v stave DLQ."
        return job
    if potvrdene_clovekom is not True:
        job["ok"] = False
        job["last_error"] = "Re-queue z DLQ vyžaduje potvrdenie človekom."
        return job

    povodny_payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    telo = dict(povodny_payload)
    telo.pop("correlation_id", None)
    telo["requeue_of"] = int(job_id)
    telo["draft"] = True
    telo["odosielanie"] = False
    telo["rezim"] = "draft"
    telo["dry_run"] = True
    telo["potvrdene_clovekom"] = False
    telo["gcal_write_enabled"] = False
    telo["schvalene_clovekom"] = False
    kanal = str(job.get("channel") or "").strip().lower()
    entity = f"{job.get('entity_id') or 'dlq'}#requeue-{job_id}"
    if kanal in KANALY_KONCEPT:
        novy = queue_channel_draft(
            kanal,
            entity,
            telo,
            db_path=db_path,
            last_error="DLQ re-queue: nový koncept čaká na náhľad a potvrdenie človekom.",
        )
    else:
        novy = zarad_job(kanal, entity, telo, db_path=db_path)
        novy = _aktualizuj_job(
            int(novy["id"]),
            status="PARKED",
            attempts=0,
            last_error="DLQ re-queue: nový koncept čaká na náhľad a potvrdenie človekom.",
            db_path=db_path,
        )
        novy["ok"] = True
        novy["draft"] = True
    archiv = archivuj_dlq_job(int(job_id), db_path=db_path)
    novy["povodny_job_id"] = int(job_id)
    novy["povodny_status"] = archiv.get("status")
    novy["povodne_attempts"] = int(job.get("attempts") or 0)
    _zapis_audit(
        {
            "event": "dlq_requeue",
            "job_id": int(job_id),
            "novy_job_id": novy.get("id"),
            "correlation_id": novy.get("correlation_id"),
            "potvrdene_clovekom": True,
        },
        db_path,
    )
    return novy


def zarad_gcal_ak_sync_zapnuty(
    sync_do_gcal: Any,
    entity_id: Any,
    payload: dict[str, Any] | None,
    *,
    gcal_write_enabled: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
    odosielatel: Odosielatel | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """GCal job vznikne len pri výslovne zapnutom Sync do GCal."""
    if sync_do_gcal is not True:
        return {
            "ok": True,
            "created": False,
            "skipped": True,
            "status": "SKIPPED",
            "channel": "gcal",
            "entity_id": entity_id,
        }
    return zarad_a_skus_gcal(
        entity_id,
        payload,
        gcal_write_enabled=gcal_write_enabled,
        dry_run=dry_run,
        schvalene_clovekom=schvalene_clovekom,
        odosielatel=odosielatel,
        db_path=db_path,
    )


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
    if job.get("created") is False and job.get("status") in {"PARKED", "DLQ"}:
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

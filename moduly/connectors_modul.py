# ==============================================================================
# moduly/connectors_modul.py - KONEKTORY PRE E-MAIL, SMS A WHATSAPP
# Náhľad ostáva pred odoslaním. Ostrý e-mail ide len po potvrdení človekom.
# Konfigurácia sa číta z env / lokálneho .env, potom zo Streamlit secrets. Kľúče sa nevytvárajú.
# ==============================================================================

from __future__ import annotations

import os
import re
import smtplib
from email.message import EmailMessage
from typing import Any, Callable
from urllib.parse import urlencode

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(BASE_DIR, ".env")

REZIM_DRAFT = "draft"
REZIM_DRY_RUN = "dry_run"
REZIM_LIVE = "live"
REZIMY = (REZIM_DRAFT, REZIM_DRY_RUN, REZIM_LIVE)
PREDVOLENY_REZIM = REZIM_DRAFT

SmtpOdosielatel = Callable[[dict[str, Any]], dict[str, Any]]
TwilioOdosielatel = Callable[[dict[str, Any]], dict[str, Any]]
_TEST_SMTP_ODOSIELATEL: SmtpOdosielatel | None = None
_TEST_SMTP_VOLANIA = 0
_TEST_TWILIO_ODOSIELATEL: TwilioOdosielatel | None = None
_TEST_TWILIO_VOLANIA = 0


def nastav_test_smtp_odosielatel(fn: SmtpOdosielatel | None) -> None:
    global _TEST_SMTP_ODOSIELATEL, _TEST_SMTP_VOLANIA
    _TEST_SMTP_ODOSIELATEL = fn
    _TEST_SMTP_VOLANIA = 0


def pocet_test_smtp_volani() -> int:
    return int(_TEST_SMTP_VOLANIA)


def nastav_test_twilio_odosielatel(fn: TwilioOdosielatel | None) -> None:
    global _TEST_TWILIO_ODOSIELATEL, _TEST_TWILIO_VOLANIA
    _TEST_TWILIO_ODOSIELATEL = fn
    _TEST_TWILIO_VOLANIA = 0


def pocet_test_twilio_volani() -> int:
    return int(_TEST_TWILIO_VOLANIA)


def _nacitaj_lokalne_env() -> None:
    if not os.path.isfile(ENV_PATH):
        return
    try:
        with open(ENV_PATH, encoding="utf-8-sig") as subor:
            riadky = subor.readlines()
    except OSError:
        return
    for riadok in riadky:
        text = riadok.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        kluc, hodnota = text.split("=", 1)
        kluc = kluc.strip()
        hodnota = hodnota.strip().strip("'").strip('"')
        if kluc and kluc not in os.environ:
            os.environ[kluc] = hodnota


_SMTP_SECRETS_SEKCIE = ("smtp", "etien_smtp", "email")
SMTP_HOST_KLUCE = ("ETIEN_SMTP_HOST", "SMTP_HOST", "EMAIL_HOST")
SMTP_PORT_KLUCE = ("ETIEN_SMTP_PORT", "SMTP_PORT", "EMAIL_PORT")
SMTP_USER_KLUCE = ("ETIEN_SMTP_USER", "SMTP_USER", "ETIEN_IMAP_USER", "EMAIL_USER")
SMTP_PASS_KLUCE = (
    "ETIEN_SMTP_PASS",
    "ETIEN_SMTP_PASSWORD",
    "SMTP_PASS",
    "SMTP_PASSWORD",
    "EMAIL_APP_PASS",
    "EMAIL_PASSWORD",
    "EMAIL_PASS",
    "ETIEN_EMAIL_PASS",
)
SMTP_FROM_KLUCE = (
    "ETIEN_SMTP_FROM",
    "SMTP_FROM",
    "ETIEN_SMTP_USER",
    "SMTP_USER",
    "EMAIL_FROM",
    "EMAIL_USER",
)
SMTP_TLS_KLUCE = (
    "ETIEN_SMTP_TLS",
    "SMTP_TLS",
    "ETIEN_SMTP_USE_TLS",
    "SMTP_USE_TLS",
    "EMAIL_TLS",
)
_SMTP_VNORENE_KRATKE = {
    "HOST": ("host",),
    "PORT": ("port",),
    "USER": ("user",),
    "PASS": ("password", "pass"),
    "PASSWORD": ("password", "pass"),
    "FROM": ("from", "from_addr"),
    "TLS": ("tls", "use_tls"),
    "USE_TLS": ("tls", "use_tls"),
}


def smtp_hladane_kluce() -> dict[str, tuple[str, ...]]:
    """Názvy SMTP kľúčov bez hodnôt. Vhodné pre diagnostiku."""
    return {
        "host": SMTP_HOST_KLUCE,
        "port": SMTP_PORT_KLUCE,
        "user": SMTP_USER_KLUCE,
        "password": SMTP_PASS_KLUCE,
        "from": SMTP_FROM_KLUCE,
        "tls": SMTP_TLS_KLUCE,
    }


def _vnorene_kratke_aliasy(nazov: str) -> tuple[str, ...]:
    horne = str(nazov or "").upper()
    for pripona, aliasy in _SMTP_VNORENE_KRATKE.items():
        if horne == pripona or horne.endswith("_" + pripona) or horne.endswith(pripona):
            return aliasy
    return ()


def _secrets_text(hodnota: Any) -> str:
    if hodnota is None or isinstance(hodnota, (dict, list, tuple, set)):
        return ""
    return str(hodnota).strip()


def _secrets_polozka(zdroj: Any, kluc: str) -> Any:
    try:
        if hasattr(zdroj, "get"):
            return zdroj.get(kluc)
        return zdroj[kluc]
    except Exception:
        return None


def _env_zo_secrets(*nazvy: str) -> str:
    """Fallback na Streamlit secrets. Hodnoty sa nelogujú."""
    try:
        import streamlit as st

        tajomstva = st.secrets
    except Exception:
        return ""
    for nazov in nazvy:
        hodnota = _secrets_text(_secrets_polozka(tajomstva, nazov))
        if hodnota:
            return hodnota
    for sekcia_nazov in _SMTP_SECRETS_SEKCIE:
        sekcia = _secrets_polozka(tajomstva, sekcia_nazov)
        if sekcia is None:
            continue
        for nazov in nazvy:
            hodnota = _secrets_text(_secrets_polozka(sekcia, nazov))
            if hodnota:
                return hodnota
            for alias in _vnorene_kratke_aliasy(nazov):
                hodnota = _secrets_text(_secrets_polozka(sekcia, alias))
                if hodnota:
                    return hodnota
    return ""


def _env(*nazvy: str) -> str:
    _nacitaj_lokalne_env()
    for nazov in nazvy:
        hodnota = str(os.getenv(nazov) or "").strip()
        if hodnota:
            return hodnota
    try:
        return _env_zo_secrets(*nazvy)
    except Exception:
        return ""


def nacitaj_konfiguraciu() -> dict[str, Any]:
    """Vráti stav konfigurácie bez hesiel a kľúčov."""
    host = _env(*SMTP_HOST_KLUCE)
    user = _env(*SMTP_USER_KLUCE)
    from_addr = _env(*SMTP_FROM_KLUCE)
    port_raw = _env(*SMTP_PORT_KLUCE) or "587"
    try:
        port = int(port_raw)
    except ValueError:
        port = 587
    heslo_nastavene = bool(_env(*SMTP_PASS_KLUCE))
    tls_raw = _env(*SMTP_TLS_KLUCE)
    return {
        "smtp_host_nastaveny": bool(host),
        "smtp_user_nastaveny": bool(user),
        "smtp_from_nastaveny": bool(from_addr),
        "smtp_heslo_nastavene": heslo_nastavene,
        "smtp_port": port,
        "smtp_tls": tls_raw.lower() not in {"0", "false", "no", "nie"} if tls_raw else True,
        "email_live_pripraveny": bool(host and from_addr and heslo_nastavene),
        "sms_provider": "twilio",
        "whatsapp_provider": "twilio",
        "twilio_sid_nastaveny": bool(_env("ETIEN_TWILIO_ACCOUNT_SID", "TWILIO_ACCOUNT_SID")),
        "twilio_token_nastaveny": bool(_env("ETIEN_TWILIO_AUTH_TOKEN", "TWILIO_AUTH_TOKEN")),
        "twilio_sms_from_nastaveny": bool(_env("ETIEN_TWILIO_FROM", "TWILIO_FROM", "TWILIO_SMS_FROM")),
        "twilio_whatsapp_from_nastaveny": bool(
            _env("ETIEN_TWILIO_WHATSAPP_FROM", "TWILIO_WHATSAPP_FROM", "ETIEN_TWILIO_FROM", "TWILIO_FROM")
        ),
        "sms_live_pripraveny": bool(
            _env("ETIEN_TWILIO_ACCOUNT_SID", "TWILIO_ACCOUNT_SID")
            and _env("ETIEN_TWILIO_AUTH_TOKEN", "TWILIO_AUTH_TOKEN")
            and _env("ETIEN_TWILIO_FROM", "TWILIO_FROM", "TWILIO_SMS_FROM")
        ),
        "whatsapp_live_pripraveny": bool(
            _env("ETIEN_TWILIO_ACCOUNT_SID", "TWILIO_ACCOUNT_SID")
            and _env("ETIEN_TWILIO_AUTH_TOKEN", "TWILIO_AUTH_TOKEN")
            and _env("ETIEN_TWILIO_WHATSAPP_FROM", "TWILIO_WHATSAPP_FROM", "ETIEN_TWILIO_FROM", "TWILIO_FROM")
        ),
    }


def _email_ok(adresa: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", str(adresa or "").strip()))


def _rezim(hodnota: Any) -> str:
    rezim = str(hodnota or PREDVOLENY_REZIM).strip().lower()
    if rezim in {"koncept", "draft", "dry-run", "dry_run", "preview"}:
        return REZIM_DRAFT if rezim != "dry_run" and rezim != "dry-run" else REZIM_DRY_RUN
    if rezim in {"live", "odoslat", "odoslať"}:
        return REZIM_LIVE
    return REZIM_DRAFT


def _vysledok(
    *,
    ok: bool,
    message: str,
    blocked: bool = False,
    reason: str = "",
    status: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = {
        "ok": ok,
        "blocked": blocked,
        "reason": reason,
        "status": status,
        "message": message,
        "zapisane_do_kalendara": False,
    }
    if extra:
        data.update(extra)
    return data


def _smtp_nastavenie() -> dict[str, Any]:
    cfg = nacitaj_konfiguraciu()
    return {
        "host": _env(*SMTP_HOST_KLUCE),
        "port": int(cfg["smtp_port"]),
        "user": _env(*SMTP_USER_KLUCE),
        "password": _env(*SMTP_PASS_KLUCE),
        "from_addr": _env(*SMTP_FROM_KLUCE),
        "tls": bool(cfg["smtp_tls"]),
        "pripravene": bool(cfg["email_live_pripraveny"]),
    }


def _odosli_smtp(payload: dict[str, Any]) -> dict[str, Any]:
    global _TEST_SMTP_VOLANIA
    if _TEST_SMTP_ODOSIELATEL is not None:
        _TEST_SMTP_VOLANIA += 1
        return _TEST_SMTP_ODOSIELATEL(payload) or {}

    nastavenie = _smtp_nastavenie()
    if not nastavenie["pripravene"]:
        return _vysledok(
            ok=False,
            blocked=True,
            reason="smtp_chyba_nastavenie",
            status="FAILED_RETRY",
            message="Chýba SMTP nastavenie pre e-mail (host, odosielateľ alebo heslo v env / lokálnom .env).",
        )

    prijemca = str(payload.get("to") or payload.get("email") or "").strip()
    sprava = EmailMessage()
    sprava["Subject"] = str(payload.get("subject") or "Správa")
    sprava["From"] = str(nastavenie["from_addr"])
    sprava["To"] = prijemca
    text = str(payload.get("text") or "")
    html = str(payload.get("html") or "")
    sprava.set_content(text or " ")
    if html:
        sprava.add_alternative(html, subtype="html")

    try:
        with smtplib.SMTP(str(nastavenie["host"]), int(nastavenie["port"]), timeout=20) as klient:
            if nastavenie["tls"]:
                klient.starttls()
            if nastavenie["user"] and nastavenie["password"]:
                klient.login(str(nastavenie["user"]), str(nastavenie["password"]))
            klient.send_message(sprava)
    except Exception as exc:
        return _vysledok(
            ok=False,
            blocked=False,
            reason="smtp_chyba",
            status="FAILED_RETRY",
            message=f"E-mail sa nepodarilo odoslať: {type(exc).__name__}: {exc}",
        )
    return _vysledok(
        ok=True,
        status="SENT",
        message="E-mail bol odoslaný.",
        extra={"zapisane_do_kalendara": False},
    )


def odosli_email(payload: dict[str, Any] | None, *, rezim: str = REZIM_DRAFT, potvrdene: bool = False) -> dict[str, Any]:
    data = payload if isinstance(payload, dict) else {}
    mode = _rezim(rezim or data.get("rezim"))
    if mode in {REZIM_DRAFT, REZIM_DRY_RUN}:
        return _vysledok(
            ok=False,
            blocked=True,
            reason="draft",
            status="PARKED",
            message="Koncept e-mailu je pripravený. Ostré odoslanie sa nespustilo.",
        )
    if potvrdene is not True and data.get("potvrdene_clovekom") is not True:
        return _vysledok(
            ok=False,
            blocked=True,
            reason="chyba_potvrdenie",
            status="PARKED",
            message="Odoslanie e-mailu vyžaduje explicitné potvrdenie človekom.",
        )
    prijemca = str(data.get("to") or data.get("email") or "").strip()
    if not _email_ok(prijemca):
        return _vysledok(
            ok=False,
            blocked=True,
            reason="neplatny_prijemca",
            status="PARKED",
            message="Chýba alebo je neplatný e-mail príjemcu.",
        )
    return _odosli_smtp(data)


def validuj_telefon_e164(telefon: Any) -> str:
    raw = str(telefon or "").strip()
    if raw.lower().startswith("whatsapp:"):
        raw = raw.split(":", 1)[1].strip()
    if not raw:
        return ""
    cislice = re.sub(r"[^\d+]", "", raw)
    if cislice.startswith("00"):
        cislice = "+" + cislice[2:]
    if not cislice.startswith("+"):
        return ""
    digits = re.sub(r"\D", "", cislice)
    if 8 <= len(digits) <= 15 and not digits.startswith("0"):
        return f"+{digits}"
    return ""


def whatsapp_adresa(telefon: Any) -> str:
    raw = str(telefon or "").strip()
    if raw.lower().startswith("whatsapp:"):
        e164 = validuj_telefon_e164(raw)
        return f"whatsapp:{e164}" if e164 else ""
    e164 = validuj_telefon_e164(raw)
    return f"whatsapp:{e164}" if e164 else ""


def _twilio_nastavenie(kanal: str) -> dict[str, Any]:
    sid = _env("ETIEN_TWILIO_ACCOUNT_SID", "TWILIO_ACCOUNT_SID")
    token = _env("ETIEN_TWILIO_AUTH_TOKEN", "TWILIO_AUTH_TOKEN")
    if kanal == "whatsapp":
        from_addr = _env("ETIEN_TWILIO_WHATSAPP_FROM", "TWILIO_WHATSAPP_FROM", "ETIEN_TWILIO_FROM", "TWILIO_FROM")
        if from_addr and not from_addr.lower().startswith("whatsapp:"):
            e164 = validuj_telefon_e164(from_addr)
            from_addr = f"whatsapp:{e164}" if e164 else from_addr
    else:
        from_addr = _env("ETIEN_TWILIO_FROM", "TWILIO_FROM", "TWILIO_SMS_FROM")
    return {
        "sid": sid,
        "token": token,
        "from_addr": from_addr,
        "pripravene": bool(sid and token and from_addr),
    }


def _odosli_twilio(kanal: str, payload: dict[str, Any]) -> dict[str, Any]:
    global _TEST_TWILIO_VOLANIA
    if _TEST_TWILIO_ODOSIELATEL is not None:
        _TEST_TWILIO_VOLANIA += 1
        return _TEST_TWILIO_ODOSIELATEL({"channel": kanal, **payload}) or {}

    nastavenie = _twilio_nastavenie(kanal)
    if not nastavenie["pripravene"]:
        nazov = "SMS" if kanal == "sms" else "WhatsApp"
        return _vysledok(
            ok=False,
            blocked=True,
            reason="twilio_chyba_nastavenie",
            status="FAILED_RETRY",
            message=(
                f"Chýbajú Twilio secrets pre {nazov} "
                "(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN alebo odosielateľ v env / secrets)."
            ),
        )

    try:
        import requests
    except Exception as exc:
        return _vysledok(
            ok=False,
            blocked=False,
            reason="twilio_chyba",
            status="FAILED_RETRY",
            message=f"Twilio klient nie je dostupný: {type(exc).__name__}.",
        )

    url = f"https://api.twilio.com/2010-04-01/Accounts/{nastavenie['sid']}/Messages.json"
    data = {
        "From": nastavenie["from_addr"],
        "To": payload.get("to"),
        "Body": str(payload.get("text") or payload.get("body") or ""),
    }
    if kanal == "whatsapp" and payload.get("sablona"):
        data["ContentSid"] = str(payload.get("sablona"))
    try:
        odpoved = requests.post(
            url,
            data=urlencode(data),
            auth=(str(nastavenie["sid"]), str(nastavenie["token"])),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=20,
        )
        if odpoved.status_code >= 400:
            return _vysledok(
                ok=False,
                blocked=False,
                reason="twilio_chyba",
                status="FAILED_RETRY",
                message=f"{'SMS' if kanal == 'sms' else 'WhatsApp'} sa nepodarilo odoslať (HTTP {odpoved.status_code}).",
            )
    except Exception as exc:
        return _vysledok(
            ok=False,
            blocked=False,
            reason="twilio_chyba",
            status="FAILED_RETRY",
            message=f"{'SMS' if kanal == 'sms' else 'WhatsApp'} sa nepodarilo odoslať: {type(exc).__name__}.",
        )
    return _vysledok(
        ok=True,
        status="SENT",
        message=f"{'SMS' if kanal == 'sms' else 'WhatsApp'} bola odoslaná.",
    )


def _priprav_sms_whatsapp_branu(
    payload: dict[str, Any],
    *,
    kanal: str,
    rezim: str,
    potvrdene: bool,
) -> dict[str, Any] | None:
    mode = _rezim(rezim or payload.get("rezim"))
    nazov = "SMS" if kanal == "sms" else "WhatsApp"
    if mode in {REZIM_DRAFT, REZIM_DRY_RUN}:
        return _vysledok(
            ok=False,
            blocked=True,
            reason="draft",
            status="PARKED",
            message=f"Koncept {nazov} je pripravený. Ostré odoslanie sa nespustilo.",
        )
    if potvrdene is not True and payload.get("potvrdene_clovekom") is not True:
        return _vysledok(
            ok=False,
            blocked=True,
            reason="chyba_potvrdenie",
            status="BLOCK_NEEDS_HUMAN",
            message=f"BLOCK_NEEDS_HUMAN: Odoslanie {nazov} vyžaduje explicitné potvrdenie človekom.",
        )
    return None


def odosli_sms(payload: dict[str, Any] | None, *, rezim: str = REZIM_DRAFT, potvrdene: bool = False) -> dict[str, Any]:
    data = dict(payload or {})
    brana = _priprav_sms_whatsapp_branu(data, kanal="sms", rezim=rezim, potvrdene=potvrdene)
    if brana is not None:
        return brana
    telefon = validuj_telefon_e164(data.get("to") or data.get("telefon") or data.get("telefon_e164"))
    if not telefon:
        return _vysledok(
            ok=False,
            blocked=True,
            reason="neplatny_telefon",
            status="BLOCK_NEEDS_HUMAN",
            message="BLOCK_NEEDS_HUMAN: Telefón pre SMS nie je v platnom tvare E.164.",
        )
    data["to"] = telefon
    return _odosli_twilio("sms", data)


def odosli_whatsapp(payload: dict[str, Any] | None, *, rezim: str = REZIM_DRAFT, potvrdene: bool = False) -> dict[str, Any]:
    data = dict(payload or {})
    brana = _priprav_sms_whatsapp_branu(data, kanal="whatsapp", rezim=rezim, potvrdene=potvrdene)
    if brana is not None:
        return brana
    adresa = whatsapp_adresa(data.get("to") or data.get("whatsapp") or data.get("telefon") or data.get("telefon_e164"))
    if not adresa.startswith("whatsapp:+"):
        return _vysledok(
            ok=False,
            blocked=True,
            reason="neplatny_whatsapp",
            status="BLOCK_NEEDS_HUMAN",
            message="BLOCK_NEEDS_HUMAN: WhatsApp príjemca musí byť v tvare whatsapp:+...",
        )
    proaktivna = data.get("proaktivna") is not False and data.get("odpoved_v_okne") is not True
    ma_sablonu = bool(data.get("sablona") or data.get("pouzit_sablonu") is True or data.get("template"))
    if proaktivna and not ma_sablonu:
        return _vysledok(
            ok=False,
            blocked=True,
            reason="chyba_sablona",
            status="BLOCK_NEEDS_HUMAN",
            message="BLOCK_NEEDS_HUMAN: Proaktívna WhatsApp správa vyžaduje príznak šablóny.",
        )
    data["to"] = adresa
    return _odosli_twilio("whatsapp", data)


def spracuj_kanalovy_job(job: dict[str, Any] | None) -> dict[str, Any]:
    zaznam = job if isinstance(job, dict) else {}
    payload = zaznam.get("payload") if isinstance(zaznam.get("payload"), dict) else {}
    kanal = str(zaznam.get("channel") or payload.get("channel") or "").strip().lower()
    rezim = str(payload.get("rezim") or REZIM_DRAFT)
    potvrdene = payload.get("potvrdene_clovekom") is True
    if kanal == "email":
        return odosli_email(payload, rezim=rezim, potvrdene=potvrdene)
    if kanal == "sms":
        return odosli_sms(payload, rezim=rezim, potvrdene=potvrdene)
    if kanal == "whatsapp":
        return odosli_whatsapp(payload, rezim=rezim, potvrdene=potvrdene)
    return _vysledok(
        ok=False,
        blocked=True,
        reason="neznamy_kanal",
        status="PARKED",
        message=f"Neznámy konektorový kanál: {kanal or '—'}.",
    )


def zarad_a_skus_kanal(
    channel: str,
    entity_id: Any,
    payload: dict[str, Any] | None,
    *,
    rezim: str = REZIM_DRAFT,
    potvrdene_clovekom: bool = False,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Zaradí kanál do outboxu a spraví jeden bezpečný pokus. UI nesmie spadnúť."""
    from moduly.outbox_modul import queue_channel_draft, spracuj_job, zarad_job

    kanal = str(channel or "").strip().lower()
    mode = _rezim(rezim)
    telo = dict(payload or {})
    telo["channel"] = kanal
    telo["rezim"] = mode
    telo["potvrdene_clovekom"] = potvrdene_clovekom is True
    telo["odosielanie"] = mode == REZIM_LIVE and potvrdene_clovekom is True
    try:
        if mode in {REZIM_DRAFT, REZIM_DRY_RUN}:
            job = queue_channel_draft(kanal, entity_id, telo, db_path=db_path)
            job["ok"] = True
            job["draft"] = True
            return job
        job = zarad_job(kanal, entity_id, telo, db_path=db_path)
        if job.get("status") == "SENT":
            job["ok"] = True
            return job
        if job.get("created") is False and job.get("status") in {"PARKED", "FAILED_RETRY", "PENDING"}:
            if job.get("status") == "PARKED":
                job["ok"] = False
                return job
        return spracuj_job(int(job["id"]), db_path=db_path)
    except Exception as exc:
        return {
            "ok": False,
            "status": "FAILED_RETRY",
            "last_error": f"Konektor nespadol do UI, ale zlyhal: {type(exc).__name__}: {exc}",
        }


def zapis_do_kalendara(
    payload: dict[str, Any] | None,
    *,
    rezim: str = REZIM_DRAFT,
    potvrdene: bool = False,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Priamy zápis do Google Kalendára. Náhľad ostáva dry-run. Outbox sa nepoužíva."""
    from moduly.gcal_zapis_modul import zapis_udalost

    mode = _rezim(rezim)
    dry_run = mode in {REZIM_DRAFT, REZIM_DRY_RUN}
    return zapis_udalost(
        payload,
        dry_run=dry_run,
        schvalene_clovekom=potvrdene is True and not dry_run,
        db_path=db_path,
    )

# ==============================================================================
# moduly/calendar_guard_modul.py - PRE-CHECK LOKÁLNEHO TERMÍNU
# Kolízie, travel buffer a optimistický concurrency token (ETag / verzia).
# Predvolený režim ostáva dry_run. Modul sám nič nezapisuje.
# ==============================================================================

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

PREDVOLENY_BUFFER_MIN = 30


def _cas(datum: str, hhmm: str) -> datetime | None:
    try:
        return datetime.strptime(f"{str(datum)[:10]} {str(hhmm)[:5]}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def vypocitaj_etag(zaznam: dict[str, Any] | None) -> str:
    data = zaznam if isinstance(zaznam, dict) else {}
    telo = {
        "id": str(data.get("id") or ""),
        "datum": str(data.get("datum") or data.get("datum_akcie") or ""),
        "od": str(data.get("od") or data.get("cas") or data.get("zaciatok") or ""),
        "do": str(data.get("do") or data.get("koniec") or ""),
        "verzia": str(data.get("verzia") or data.get("version") or "1"),
        "miesto": str(data.get("miesto") or data.get("partner") or ""),
    }
    surove = json.dumps(telo, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(surove.encode("utf-8")).hexdigest()


def vypocitaj_payload_hash_zapisu(zaznam: dict[str, Any] | None) -> str:
    """Hash kalendárového zápisu. Ak je k dispozícii HITL payload_hash, viaže sa naň."""
    data = zaznam if isinstance(zaznam, dict) else {}
    try:
        from moduly.preview_hub_modul import build_inquiry_payload, payload_hash

        if any(data.get(k) for k in ("klient", "email", "telefon_e164", "cas_od", "trasa", "partner")):
            return payload_hash(build_inquiry_payload(data))
    except Exception:
        pass
    hitl = str(data.get("payload_hash") or data.get("potvrdeny_hash") or "").strip()
    if hitl:
        return hitl
    telo = {
        "datum": str(data.get("datum") or data.get("datum_akcie") or ""),
        "cas": str(data.get("cas") or data.get("cas_od") or data.get("zaciatok") or ""),
        "koniec": str(data.get("koniec") or data.get("cas_do") or ""),
        "miesto": str(data.get("miesto") or data.get("partner") or data.get("klient") or ""),
        "sluzba": str(data.get("sluzba") or data.get("sluzby") or ""),
        "km": str(data.get("km") or data.get("km_tam") or ""),
        "verzia": str(data.get("verzia") or data.get("version") or "1"),
    }
    surove = json.dumps(telo, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(surove.encode("utf-8")).hexdigest()


def over_payload_hash(ocakavany: str | None, aktualny: str | None) -> dict[str, Any]:
    ocak = str(ocakavany or "").strip()
    akt = str(aktualny or "").strip()
    if not ocak or not akt:
        return {
            "ok": False,
            "payload_hash": akt,
            "reason": "payload_hash_missing",
            "dovod": "Zápis do kalendára vyžaduje zhodu payload_hash s náhľadom.",
        }
    if ocak != akt:
        return {
            "ok": False,
            "payload_hash": akt,
            "reason": "payload_hash_mismatch",
            "dovod": "payload_hash sa zmenil. Zápis sa zastavil, treba znova skontrolovať náhľad.",
        }
    return {"ok": True, "payload_hash": akt, "dovod": ""}


def over_etag(ocakavany: str | None, aktualny_zaznam: dict[str, Any] | None) -> dict[str, Any]:
    aktualny = vypocitaj_etag(aktualny_zaznam)
    ocak = str(ocakavany or "").strip()
    if not ocak:
        return {"ok": True, "etag": aktualny, "dovod": ""}
    if ocak != aktualny:
        return {
            "ok": False,
            "etag": aktualny,
            "reason": "etag_mismatch",
            "dovod": "ETag/verzia sa zmenila. Zápis sa zastavil, treba znova načítať termín.",
        }
    return {"ok": True, "etag": aktualny, "dovod": ""}


def _okno_s_bufferom(
    datum: str,
    zaciatok: str,
    koniec: str,
    buffer_minut: int,
) -> tuple[datetime, datetime] | None:
    start = _cas(datum, zaciatok)
    end = _cas(datum, koniec)
    if start is None or end is None:
        return None
    if end <= start:
        end = start + timedelta(minutes=1)
    buf = max(0, int(buffer_minut))
    return start - timedelta(minutes=buf), end + timedelta(minutes=buf)


def kolizny_precheck(
    navrh: dict[str, Any] | None,
    existujuce: list[dict[str, Any]] | None = None,
    *,
    buffer_minut: int = PREDVOLENY_BUFFER_MIN,
    travel_buffer_min: int | None = None,
) -> dict[str, Any]:
    data = navrh if isinstance(navrh, dict) else {}
    datum = str(data.get("datum") or data.get("datum_akcie") or "")
    zaciatok = str(data.get("cas") or data.get("zaciatok") or data.get("cas_od") or "09:00")
    koniec = str(data.get("koniec") or data.get("cas_do") or "15:00")
    buffer = int(travel_buffer_min if travel_buffer_min is not None else buffer_minut)
    okno = _okno_s_bufferom(datum, zaciatok, koniec, buffer)
    kolizie: list[dict[str, Any]] = []
    if okno is None:
        return {
            "ok": False,
            "ma_koliziu": False,
            "kolizie": [],
            "buffer_minut": buffer,
            "dovod": "Chýba platný dátum alebo čas pre kolízny pre-check.",
        }
    req_start, req_end = okno
    for polozka in existujuce or []:
        if not isinstance(polozka, dict):
            continue
        p_datum = str(polozka.get("datum") or polozka.get("datum_akcie") or datum)
        p_od = str(polozka.get("od") or polozka.get("cas") or polozka.get("zaciatok") or "09:00")
        p_do = str(polozka.get("do") or polozka.get("koniec") or "15:00")
        p_okno = _okno_s_bufferom(p_datum, p_od, p_do, 0)
        if p_okno is None:
            continue
        ev_s, ev_e = p_okno
        if ev_s < req_end and ev_e > req_start:
            kolizie.append(
                {
                    "id": polozka.get("id") or "",
                    "zdroj": polozka.get("zdroj") or "",
                    "nazov": polozka.get("nazov") or polozka.get("miesto") or "Udalosť",
                    "od": p_od,
                    "do": p_do,
                    "etag": vypocitaj_etag(polozka),
                }
            )
    return {
        "ok": len(kolizie) == 0,
        "ma_koliziu": len(kolizie) > 0,
        "kolizie": kolizie,
        "buffer_minut": buffer,
        "dovod": "Termín koliduje s existujúcou udalosťou alebo travel bufferom." if kolizie else "",
    }


def zapis_povoleny(
    *,
    live_zapis: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
) -> bool:
    return live_zapis is True and dry_run is False and schvalene_clovekom is True


def priprav_zapis(
    navrh: dict[str, Any] | None,
    existujuce: list[dict[str, Any]] | None = None,
    *,
    ocakavany_etag: str | None = None,
    aktualny_zaznam: dict[str, Any] | None = None,
    buffer_minut: int = PREDVOLENY_BUFFER_MIN,
    travel_buffer_min: int | None = None,
    live_zapis: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
    kolizia_potvrdena: bool = False,
    ocakavany_hash: str | None = None,
    aktualny_hash: str | None = None,
) -> dict[str, Any]:
    """Pripraví rozhodnutie o zápise. Pri dry_run nikdy nepovolí zápis."""
    precheck = kolizny_precheck(
        navrh,
        existujuce,
        buffer_minut=buffer_minut,
        travel_buffer_min=travel_buffer_min,
    )
    zaznam = aktualny_zaznam if aktualny_zaznam is not None else navrh
    etag = over_etag(ocakavany_etag, zaznam)
    hash_aktualny = str(aktualny_hash or "").strip() or vypocitaj_payload_hash_zapisu(
        zaznam if isinstance(zaznam, dict) else navrh
    )
    hash_kontrola = over_payload_hash(ocakavany_hash, hash_aktualny) if (ocakavany_hash or aktualny_hash) else {
        "ok": True,
        "payload_hash": hash_aktualny,
        "dovod": "",
    }
    povolene = zapis_povoleny(
        live_zapis=live_zapis,
        dry_run=dry_run,
        schvalene_clovekom=schvalene_clovekom,
    )
    hash_blok = povolene and not hash_kontrola.get("ok")
    # Kolízia / travel buffer je upozornenie. Lokálny tok a náhľad tým neblokujeme.
    blokovane = (not etag["ok"]) or (not povolene) or hash_blok
    dovod = ""
    if dry_run is not False:
        dovod = "Zápis do kalendára je vypnutý (DRY-RUN)."
    elif not povolene:
        dovod = "Zápis vyžaduje live_zapis, dry_run=False a schválenie človekom."
    elif not etag["ok"]:
        dovod = str(etag.get("dovod") or "")
    elif hash_blok:
        dovod = str(hash_kontrola.get("dovod") or "")
    elif precheck["ma_koliziu"] and not kolizia_potvrdena:
        dovod = str(precheck.get("dovod") or "Kolízia termínu je upozornenie, nie tvrdý blok.")
    return {
        "ok": not blokovane,
        "zapis_povoleny": povolene and not blokovane,
        "dry_run": dry_run is not False,
        "precheck": precheck,
        "etag": etag,
        "payload_hash": hash_kontrola,
        "dovod": dovod,
        "ma_koliziu": bool(precheck.get("ma_koliziu")),
        "kolizia_blokuje": False,
        "kolizia_potvrdena": kolizia_potvrdena is True,
    }


def over_pred_zapisom(
    navrh: dict[str, Any] | None,
    existujuce: list[dict[str, Any]] | None = None,
    *,
    ocakavany_etag: str | None = None,
    aktualny_zaznam: dict[str, Any] | None = None,
    ocakavany_hash: str | None = None,
    aktualny_hash: str | None = None,
    buffer_minut: int = PREDVOLENY_BUFFER_MIN,
    live_zapis: bool = False,
    dry_run: bool = True,
    schvalene_clovekom: bool = False,
    kolizia_potvrdena: bool = False,
) -> dict[str, Any]:
    """Povinný pre-check pred zápisom. Dry-run ostáva predvolený a nič nezapisuje."""
    data = navrh if isinstance(navrh, dict) else {}
    zaznam = aktualny_zaznam if isinstance(aktualny_zaznam, dict) else data
    hash_aktualny = str(aktualny_hash or "").strip() or vypocitaj_payload_hash_zapisu(zaznam)
    hash_ocakavany = str(ocakavany_hash or data.get("payload_hash") or data.get("potvrdeny_hash") or "").strip()
    etag_ocakavany = str(ocakavany_etag or data.get("etag") or data.get("ocakavany_etag") or "").strip()
    live = zapis_povoleny(
        live_zapis=live_zapis,
        dry_run=dry_run,
        schvalene_clovekom=schvalene_clovekom,
    )
    if live and not hash_ocakavany:
        hash_ocakavany = ""
    if live and not etag_ocakavany:
        etag_vysledok = {
            "ok": False,
            "etag": vypocitaj_etag(zaznam),
            "reason": "etag_missing",
            "dovod": "Zápis do kalendára vyžaduje ETag/verziu z náhľadu.",
        }
    else:
        etag_vysledok = over_etag(etag_ocakavany or None, zaznam)
    priprava = priprav_zapis(
        data,
        existujuce,
        ocakavany_etag=etag_ocakavany or None,
        aktualny_zaznam=zaznam,
        buffer_minut=buffer_minut,
        live_zapis=live_zapis,
        dry_run=dry_run,
        schvalene_clovekom=schvalene_clovekom,
        kolizia_potvrdena=kolizia_potvrdena,
        ocakavany_hash=hash_ocakavany if live else (hash_ocakavany or None),
        aktualny_hash=hash_aktualny,
    )
    if live and not etag_vysledok.get("ok"):
        priprava["ok"] = False
        priprava["zapis_povoleny"] = False
        priprava["etag"] = etag_vysledok
        priprava["dovod"] = str(etag_vysledok.get("dovod") or priprava.get("dovod") or "")
    if live and not hash_ocakavany:
        hash_kontrola = over_payload_hash("", hash_aktualny)
        priprava["ok"] = False
        priprava["zapis_povoleny"] = False
        priprava["payload_hash"] = hash_kontrola
        priprava["dovod"] = str(hash_kontrola.get("dovod") or "")
    priprava["guard"] = True
    priprava["aktualny_hash"] = hash_aktualny
    priprava["ocakavany_hash"] = hash_ocakavany
    return priprava

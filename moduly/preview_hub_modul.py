# ==============================================================================
# moduly/preview_hub_modul.py - NÁHĽADY KLIENTSKEJ KOMUNIKÁCIE PRED ODOSLANÍM
# Pripraví texty pre e-mail, SMS, WhatsApp a interný report.
# Nič sa automaticky neodosiela.
# ==============================================================================

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

SMS_LIMIT = 160
SMS_SEGMENT_GSM = 153
SMS_LIMIT_UCS2 = 70
SMS_SEGMENT_UCS2 = 67
FALLBACK_NEUVEDENE = "neuvedené"
KANONICKE_POLIA = (
    "objednavka",
    "klient",
    "datum",
    "cas_od",
    "cas_do",
    "casove_okno",
    "trasa",
    "rozsah_prace",
    "suma",
    "poznamka_pi_ne",
    "telefon_e164",
    "email",
    "dopyt_id",
    "vyzaduje_pi_ne",
    "mena",
    "poznamka",
    "whatsapp",
    "proaktivna",
    "pouzit_sablonu",
    "sablona",
    "template_id",
)
HITL_KLUCVE_POLIA = (
    "klient",
    "datum",
    "cas_od",
    "cas_do",
    "casove_okno",
    "trasa",
    "rozsah_prace",
    "suma",
    "email",
    "telefon_e164",
    "whatsapp",
    "sablona",
    "template_id",
    "pouzit_sablonu",
)
PREVIEW_HASH_KEY = "preview_payload_hash"
_EMAIL_RE = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)
_TEL_RE = re.compile(r"\+?\d[\d\s\-]{7,}\d")
_TOKEN_RE = re.compile(
    r"(?i)(bearer\s+[a-z0-9._\-]+|token[=:]\s*\S+|auth[_-]?token[=:]\s*\S+|password[=:]\s*\S+)"
)

_GSM_ZAKLAD = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM_ROZSIRENE = set("^{}\\[~]|€")


@dataclass
class DispatchContext:
    objednavka: str = ""
    klient: str = ""
    datum: str = ""
    cas_od: str = ""
    cas_do: str = ""
    trasa: str = ""
    rozsah_prace: str = ""
    suma: str = ""
    poznamka_pi_ne: str = ""
    telefon_e164: str = ""
    email: str = ""
    dopyt_id: str = ""
    vyzaduje_pi_ne: bool = False
    mena: str = "EUR"
    poznamka: str = ""


@dataclass
class ChannelPreview:
    channel: str
    title: str
    subject: str = ""
    text: str = ""
    html: str = ""
    warnings: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    copy_text: str = ""
    ready: bool = True


def _text(hodnota: Any) -> str:
    return str(hodnota or "").strip()


def rediguj_chybu(sprava: Any) -> str:
    """Skryje e-mail, telefón a token v chybovej správe náhľadu."""
    text = str(sprava or "")
    text = _EMAIL_RE.sub("[email]", text)
    text = _TEL_RE.sub("[telefon]", text)
    text = _TOKEN_RE.sub("[secret]", text)
    return text


def payload_hash(payload: dict[str, Any] | None) -> str:
    """Stabilný hash kľúčových polí pre HITL potvrdenie."""
    data = payload if isinstance(payload, dict) else {}
    telo = {kluc: data.get(kluc) for kluc in HITL_KLUCVE_POLIA}
    surove = json.dumps(telo, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(surove.encode("utf-8")).hexdigest()


def hitl_potvrdenie_plati(payload: dict[str, Any] | None, potvrdeny_hash: str | None) -> bool:
    aktualny = payload_hash(payload)
    ocakavany = str(potvrdeny_hash or "").strip()
    return bool(ocakavany) and ocakavany == aktualny


def _datum_iso(hodnota: Any) -> str:
    if isinstance(hodnota, datetime):
        return hodnota.date().isoformat()
    if isinstance(hodnota, date):
        return hodnota.isoformat()
    raw = _text(hodnota)
    if not raw:
        return ""
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(raw[:10] if fmt == "%Y-%m-%d" else raw, fmt).date().isoformat()
        except ValueError:
            continue
    return raw


def _je_pi_ne(datum_txt: str) -> bool:
    try:
        return datetime.strptime(datum_txt[:10], "%Y-%m-%d").date().weekday() >= 4
    except ValueError:
        return False


def normalizuj_telefon_e164(telefon: Any) -> str:
    raw = _text(telefon)
    if not raw:
        return ""
    cislice = re.sub(r"[^\d+]", "", raw)
    if cislice.startswith("00"):
        cislice = "+" + cislice[2:]
    if cislice.startswith("+"):
        digits = re.sub(r"\D", "", cislice)
        return f"+{digits}" if 8 <= len(digits) <= 15 else ""
    digits = re.sub(r"\D", "", cislice)
    if digits.startswith("421") and 11 <= len(digits) <= 15:
        return f"+{digits}"
    if digits.startswith("420") and 11 <= len(digits) <= 15:
        return f"+{digits}"
    if digits.startswith("09") and len(digits) == 10:
        return "+421" + digits[1:]
    if digits.startswith("9") and len(digits) == 9:
        return "+421" + digits
    return ""


def _email_ok(adresa: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", adresa or ""))


def _okno(cas_od: Any, cas_do: Any) -> str:
    od = _text(cas_od)
    do = _text(cas_do)
    if od and do:
        return f"{od}–{do}"
    return od or do or FALLBACK_NEUVEDENE


def _hodnota(payload: dict[str, Any], kluc: str) -> str:
    return _text(payload.get(kluc)) or FALLBACK_NEUVEDENE


def _klient_je_uvedeny(payload: dict[str, Any] | None) -> bool:
    klient = _text((payload or {}).get("klient"))
    return bool(klient) and klient.casefold() != FALLBACK_NEUVEDENE


def _state_dict(state: Any) -> dict[str, Any]:
    if isinstance(state, DispatchContext):
        return {
            "objednavka": state.objednavka,
            "klient": state.klient,
            "datum": state.datum,
            "cas_od": state.cas_od,
            "cas_do": state.cas_do,
            "trasa": state.trasa,
            "rozsah_prace": state.rozsah_prace,
            "suma": state.suma,
            "poznamka_pi_ne": state.poznamka_pi_ne,
            "telefon_e164": state.telefon_e164,
            "email": state.email,
            "dopyt_id": state.dopyt_id,
            "vyzaduje_pi_ne": state.vyzaduje_pi_ne,
            "mena": state.mena,
            "poznamka": state.poznamka,
        }
    if isinstance(state, dict):
        return dict(state)
    return {}


def build_inquiry_payload(state: Any) -> dict[str, Any]:
    """Zostaví jeden kanonický slovník z formulára dopytu pre všetky kanály."""
    data = _state_dict(state)
    telefon = normalizuj_telefon_e164(data.get("telefon_e164") or data.get("telefon") or data.get("to_phone"))
    datum = _datum_iso(data.get("datum") or data.get("datum_akcie"))
    cas_od = _text(data.get("cas_od") or data.get("cas"))
    cas_do = _text(data.get("cas_do") or data.get("koniec"))
    pouzit_sablonu = bool(data.get("pouzit_sablonu") or data.get("sablona") or data.get("template_id"))
    sablona = _text(data.get("sablona") or data.get("template_id")) or ("preview_template" if pouzit_sablonu else "")
    template_id = _text(data.get("template_id") or sablona)
    payload = {
        "objednavka": _text(data.get("objednavka") or data.get("dopyt_id")),
        "klient": _text(data.get("klient") or data.get("partner") or data.get("miesto")),
        "datum": datum,
        "cas_od": cas_od,
        "cas_do": cas_do,
        "casove_okno": _okno(cas_od, cas_do),
        "trasa": _text(data.get("trasa")),
        "rozsah_prace": _text(data.get("rozsah_prace") or data.get("sluzba")),
        "suma": _text(data.get("suma")),
        "poznamka_pi_ne": _text(data.get("poznamka_pi_ne")),
        "telefon_e164": telefon,
        "email": _text(data.get("email")),
        "dopyt_id": _text(data.get("dopyt_id")),
        "vyzaduje_pi_ne": bool(data.get("vyzaduje_pi_ne")),
        "mena": _text(data.get("mena") or "EUR") or "EUR",
        "poznamka": _text(data.get("poznamka")),
        "whatsapp": f"whatsapp:{telefon}" if telefon else "",
        "proaktivna": bool(data.get("proaktivna", True)),
        "pouzit_sablonu": pouzit_sablonu,
        "sablona": sablona,
        "template_id": template_id,
    }
    payload["payload_hash"] = payload_hash(payload)
    return payload


def _kanonicke_riadky(payload: dict[str, Any], *, vynechat_prazdneho_klienta: bool = False) -> list[str]:
    riadky: list[str] = []
    if not (vynechat_prazdneho_klienta and not _klient_je_uvedeny(payload)):
        riadky.append(f"klient: {_hodnota(payload, 'klient')}")
    riadky.extend(
        [
            f"datum: {_hodnota(payload, 'datum')}",
            f"casove_okno: {_hodnota(payload, 'casove_okno')}",
            f"rozsah_prace: {_hodnota(payload, 'rozsah_prace')}",
            f"trasa: {_hodnota(payload, 'trasa')}",
            f"suma: {_hodnota(payload, 'suma')}",
            f"email: {_hodnota(payload, 'email')}",
            f"telefon_e164: {_hodnota(payload, 'telefon_e164')}",
        ]
    )
    if _text(payload.get("objednavka")):
        riadky.insert(0, f"objednavka: {_text(payload.get('objednavka'))}")
    if _text(payload.get("poznamka_pi_ne")):
        riadky.append(f"poznamka_pi_ne: {_text(payload.get('poznamka_pi_ne'))}")
    if _text(payload.get("poznamka")):
        riadky.append(f"poznamka: {_text(payload.get('poznamka'))}")
    return riadky


def _gsm_sms(text: str) -> bool:
    for znak in text:
        if znak in _GSM_ZAKLAD or znak in _GSM_ROZSIRENE:
            continue
        return False
    return True


def sms_segmenty(text: str) -> dict[str, Any]:
    telo = str(text or "")
    gsm = _gsm_sms(telo)
    dlzka = len(telo)
    if gsm:
        limit = SMS_LIMIT
        segment = 1 if dlzka <= SMS_LIMIT else max(1, (dlzka + SMS_SEGMENT_GSM - 1) // SMS_SEGMENT_GSM)
        kodovanie = "GSM-7"
    else:
        limit = SMS_LIMIT_UCS2
        segment = 1 if dlzka <= SMS_LIMIT_UCS2 else max(1, (dlzka + SMS_SEGMENT_UCS2 - 1) // SMS_SEGMENT_UCS2)
        kodovanie = "UCS-2"
    return {
        "dlzka": dlzka,
        "limit_160": SMS_LIMIT,
        "prekrocene_160": dlzka > SMS_LIMIT,
        "segmenty": segment,
        "kodovanie": kodovanie,
        "limit_segmentu": limit,
    }


def _whatsapp_odkaz(telefon_e164: str, text: str) -> str:
    digits = re.sub(r"\D", "", telefon_e164 or "")
    if not digits:
        return ""
    return f"https://wa.me/{digits}?text={quote(text or '')}"


def _spolocne_upozornenia(payload: dict[str, Any]) -> list[str]:
    upozornenia: list[str] = []
    if not _klient_je_uvedeny(payload):
        upozornenia.append("Chýba meno klienta. Náhľad ostáva dostupný, pred ostrým odoslaním ho skontrolujte.")
    if not _text(payload.get("datum")):
        upozornenia.append("Chýba dátum akcie. Náhľad ostáva dostupný.")
    datum_txt = _text(payload.get("datum"))
    potrebuje_pi_ne = bool(payload.get("vyzaduje_pi_ne")) or _je_pi_ne(datum_txt)
    if potrebuje_pi_ne and not _text(payload.get("poznamka_pi_ne")):
        upozornenia.append("Pi–Ne termín ešte nemá poznámku o schválení. Náhľad sa vykreslí aj bez nej.")
    return upozornenia


def _whatsapp_sablona(payload: dict[str, Any]) -> str:
    return "\n".join(
        [
            f"sablona: {_hodnota(payload, 'sablona')}",
            f"template_id: {_hodnota(payload, 'template_id')}",
            "proaktivna: true",
            *_kanonicke_riadky(payload),
            f"whatsapp: {_hodnota(payload, 'whatsapp')}",
        ]
    )


def render_channel_preview(
    channel: str,
    payload: dict[str, Any] | None,
    template_mode: str | None = None,
) -> ChannelPreview:
    """Vykreslí náhľad jedného kanála z kanonického payloadu."""
    kanal = str(channel or "").strip().lower()
    data = payload if isinstance(payload, dict) and "casove_okno" in payload else build_inquiry_payload(payload)
    riadky = _kanonicke_riadky(data)
    warnings = _spolocne_upozornenia(data)
    rezim_sablony = str(template_mode or "").strip().lower()

    if kanal == "email":
        ma_klienta = _klient_je_uvedeny(data)
        riadky = _kanonicke_riadky(data, vynechat_prazdneho_klienta=True)
        oslovenie = f"Dobrý deň, {_text(data.get('klient'))}," if ma_klienta else "Dobrý deň,"
        predmet = (
            f"Potvrdenie termínu {_hodnota(data, 'datum')} – {_text(data.get('klient'))}"
            if ma_klienta
            else f"Potvrdenie termínu {_hodnota(data, 'datum')}"
        )
        telo = "\n".join(
            [
                oslovenie,
                "",
                "posielam náhľad potvrdenia termínu:",
                *riadky,
                "",
                "Prosím o krátke potvrdenie.",
                "",
                "S pozdravom",
            ]
        )
        html_riadky = "".join(f"<li>{html.escape(r)}</li>" for r in riadky)
        html_telo = (
            "<div>"
            f"<p>{html.escape(oslovenie)}</p>"
            "<p>posielam náhľad potvrdenia termínu:</p>"
            f"<ul>{html_riadky}</ul>"
            "<p>Prosím o krátke potvrdenie.</p>"
            "<p>S pozdravom</p>"
            "</div>"
        )
        email = _text(data.get("email"))
        if not email:
            warnings.append("Chýba e-mail klienta. Náhľad ostáva dostupný, odoslanie sa nespúšťa.")
        elif not _email_ok(email):
            warnings.append("E-mail nemá očakávaný tvar. Náhľad ostáva dostupný.")
        return ChannelPreview(
            channel="email",
            title="E-mail",
            subject=predmet,
            text=telo,
            html=html_telo,
            warnings=warnings,
            meta={"email": email, "payload": data, "odosielanie": False},
            copy_text=f"Predmet: {predmet}\n\n{telo}",
            ready=True,
        )

    if kanal == "sms":
        jadro = " | ".join(riadky)
        info = sms_segmenty(jadro)
        if not _text(data.get("telefon_e164")):
            warnings.append("Chýba telefón v tvare E.164. SMS náhľad ostáva dostupný.")
        if info["prekrocene_160"]:
            warnings.append(
                f"SMS má {info['dlzka']} znakov, čo je viac ako 160. "
                f"Počet segmentov: {info['segmenty']} ({info['kodovanie']})."
            )
        else:
            warnings.append(
                f"SMS má {info['dlzka']} / 160 znakov, segmenty: {info['segmenty']} ({info['kodovanie']})."
            )
        return ChannelPreview(
            channel="sms",
            title="SMS",
            text=jadro,
            warnings=warnings,
            meta={**info, "telefon_e164": _text(data.get("telefon_e164")), "payload": data, "odosielanie": False},
            copy_text=jadro,
            ready=True,
        )

    if kanal == "whatsapp":
        pouzit_sablonu = rezim_sablony in {"sablona", "template", "schvalena"} or bool(data.get("pouzit_sablonu"))
        telo = _whatsapp_sablona(data) if pouzit_sablonu else "\n".join(["Dobrý deň,", "posielam náhľad termínu:", *riadky])
        telefon = _text(data.get("telefon_e164"))
        odkaz = _whatsapp_odkaz(telefon, telo) if telefon else ""
        if not telefon:
            warnings.append("Chýba telefón, preto sa WhatsApp odkaz nevytvoril. Text náhľadu ostáva dostupný.")
        if data.get("proaktivna") and not pouzit_sablonu:
            warnings.append("Proaktívne WhatsApp odoslanie vyžaduje schválenú šablónu.")
        return ChannelPreview(
            channel="whatsapp",
            title="WhatsApp",
            text=telo,
            warnings=warnings,
            meta={
                "telefon_e164": telefon,
                "whatsapp": _text(data.get("whatsapp")),
                "wa_url": odkaz,
                "sablona": _text(data.get("sablona")),
                "template_id": _text(data.get("template_id") or data.get("sablona")),
                "payload_hash": payload_hash(data),
                "pouzit_sablonu": pouzit_sablonu,
                "proaktivna": bool(data.get("proaktivna")),
                "payload": data,
                "odosielanie": False,
            },
            copy_text=telo if not odkaz else f"{telo}\n\n{odkaz}",
            ready=True,
        )

    telo = "\n".join(
        [
            "Interný prehľad pre dispečing / účtovný podklad",
            f"dopyt_id: {_hodnota(data, 'dopyt_id')}",
            *riadky,
            "Stav: náhľad pred odoslaním, bez automatického odoslania.",
        ]
    )
    return ChannelPreview(
        channel="report",
        title="Report",
        text=telo,
        warnings=warnings,
        meta={"payload": data, "odosielanie": False},
        copy_text=telo,
        ready=True,
    )


def build_channel_previews(ctx: DispatchContext | dict[str, Any] | None) -> dict[str, ChannelPreview]:
    payload = build_inquiry_payload(ctx)
    wa_mode = "sablona" if payload.get("pouzit_sablonu") else None
    return {
        "email": render_channel_preview("email", payload),
        "sms": render_channel_preview("sms", payload),
        "whatsapp": render_channel_preview("whatsapp", payload, template_mode=wa_mode),
        "report": render_channel_preview("report", payload),
    }


PREVIEW_STAV_KEY = "etien_preview_kanal_stav"
PREVIEW_EMAIL_KEY = "form_preview_email"
PREVIEW_TEL_KEY = "form_preview_telefon"


def render_preview_hub(ctx: DispatchContext | dict[str, Any] | None) -> dict[str, ChannelPreview]:
    """Vykreslí kartu Náhľady pred odoslaním. Nič sa neodosiela."""
    import streamlit as st

    kontext = ctx if isinstance(ctx, DispatchContext) else kontext_z_formulara(ctx if isinstance(ctx, dict) else {})
    st.markdown("**Náhľady pred odoslaním**")
    st.caption("Najprv náhľad. Ostré odoslanie e-mailu, SMS alebo WhatsApp ide len po výbere režimu a potvrdení človekom.")
    wa_sablona = st.checkbox(
        "WhatsApp: použiť šablónu pri proaktívnej správe",
        value=False,
        key="preview_whatsapp_sablona",
    )
    c_mail, c_tel = st.columns(2)
    with c_mail:
        st.text_input("E-mail klienta", key=PREVIEW_EMAIL_KEY, placeholder="klient@example.com")
    with c_tel:
        st.text_input("Telefón klienta", key=PREVIEW_TEL_KEY, placeholder="+4219…")
    kontext.email = _text(st.session_state.get(PREVIEW_EMAIL_KEY) or kontext.email)
    kontext.telefon_e164 = _text(st.session_state.get(PREVIEW_TEL_KEY) or kontext.telefon_e164)
    payload = build_inquiry_payload(
        {
            **_state_dict(kontext),
            "email": kontext.email,
            "telefon_e164": kontext.telefon_e164,
            "pouzit_sablonu": bool(wa_sablona),
            "sablona": "preview_template" if wa_sablona else "",
            "template_id": "preview_template" if wa_sablona else "",
            "proaktivna": True,
        }
    )
    aktualny_hash = payload_hash(payload)
    predchadzajuci = str(st.session_state.get(PREVIEW_HASH_KEY) or "")
    if predchadzajuci and predchadzajuci != aktualny_hash:
        st.session_state["preview_odoslanie_potvrdene"] = False
    st.session_state[PREVIEW_HASH_KEY] = aktualny_hash
    rezim_ui = st.radio(
        "Režim odoslania",
        ["Koncept / Dry-run", "Odoslať (vyžaduje potvrdenie)"],
        horizontal=True,
        key="preview_odoslanie_rezim",
    )
    potvrdene = False
    if rezim_ui == "Odoslať (vyžaduje potvrdenie)":
        potvrdene = st.checkbox(
            "Potvrdzujem odoslanie vybranej správy",
            value=False,
            key="preview_odoslanie_potvrdene",
        )
        if potvrdene:
            st.session_state[PREVIEW_HASH_KEY] = aktualny_hash
    nahlady = {
        "email": render_channel_preview("email", payload),
        "sms": render_channel_preview("sms", payload),
        "whatsapp": render_channel_preview(
            "whatsapp",
            payload,
            template_mode="sablona" if payload.get("pouzit_sablonu") else None,
        ),
        "report": render_channel_preview("report", payload),
    }
    stav = st.session_state.get(PREVIEW_STAV_KEY)
    if not isinstance(stav, dict):
        stav = {}
        st.session_state[PREVIEW_STAV_KEY] = stav

    tab_mail, tab_sms, tab_wa, tab_rep = st.tabs(
        ["E-mail (Text / HTML)", "SMS", "WhatsApp", "Report"]
    )
    with tab_mail:
        _vykresli_kanal(st, nahlady["email"], stav, ukaz_html=True, rezim_ui=rezim_ui, potvrdene=potvrdene, payload=payload)
    with tab_sms:
        _vykresli_kanal(st, nahlady["sms"], stav, ukaz_html=False, rezim_ui=rezim_ui, potvrdene=potvrdene, payload=payload)
    with tab_wa:
        _vykresli_kanal(st, nahlady["whatsapp"], stav, ukaz_html=False, rezim_ui=rezim_ui, potvrdene=potvrdene, payload=payload)
        odkaz = str((nahlady["whatsapp"].meta or {}).get("wa_url") or "")
        if odkaz:
            st.caption(odkaz)
    with tab_rep:
        _vykresli_kanal(st, nahlady["report"], stav, ukaz_html=False, rezim_ui=rezim_ui, potvrdene=False, payload=payload)
    return nahlady


def _vykresli_kanal(
    st: Any,
    nahlad: ChannelPreview,
    stav: dict[str, Any],
    *,
    ukaz_html: bool,
    rezim_ui: str = "Koncept / Dry-run",
    potvrdene: bool = False,
    payload: dict[str, Any] | None = None,
) -> None:
    for warning in nahlad.warnings:
        st.caption(warning)
    if nahlad.subject:
        st.caption(f"Predmet: {nahlad.subject}")
    if ukaz_html:
        rezim = st.radio(
            "Formát e-mailu",
            ["Text", "HTML"],
            horizontal=True,
            key="preview_email_format",
        )
        if rezim == "HTML":
            st.code(nahlad.html, language="html")
            st.markdown(nahlad.html, unsafe_allow_html=True)
        else:
            st.code(nahlad.text)
    else:
        st.code(nahlad.copy_text or nahlad.text)
    aktualny = str(stav.get(nahlad.channel) or "pripravené")
    st.caption(f"Stav náhľadu: {aktualny}")
    if st.button("Označiť ako skontrolované", key=f"btn_preview_checked_{nahlad.channel}"):
        stav[nahlad.channel] = "skontrolované"
        st.session_state[PREVIEW_STAV_KEY] = stav
        st.rerun()
    if nahlad.channel in {"email", "sms", "whatsapp"}:
        if st.button("Zaradiť do outboxu", key=f"btn_preview_draft_{nahlad.channel}"):
            try:
                from moduly.connectors_modul import zarad_a_skus_kanal

                live = rezim_ui == "Odoslať (vyžaduje potvrdenie)"
                data = payload if isinstance(payload, dict) else build_inquiry_payload(payload)
                aktualny_hash = payload_hash(data)
                potvrdeny_hash = str(st.session_state.get(PREVIEW_HASH_KEY) or "")
                if live and not hitl_potvrdenie_plati(data, potvrdeny_hash):
                    st.caption("Potvrdenie už neplatí, lebo sa zmenili kľúčové polia dopytu. Skontrolujte náhľad znova.")
                    return
                if live and not potvrdene:
                    st.caption("Ostré odoslanie vyžaduje potvrdenie človekom.")
                    return
                if live and not _klient_je_uvedeny(data):
                    st.warning("Chýba meno klienta. Pred ostrým odoslaním doplňte klienta alebo potvrďte neutrálne oslovenie.")
                job = zarad_a_skus_kanal(
                    nahlad.channel,
                    st.session_state.get("etien_aktivny_dopyt_id") or "preview",
                    {
                        **data,
                        "subject": nahlad.subject,
                        "text": nahlad.text,
                        "html": nahlad.html,
                        "copy_text": nahlad.copy_text,
                        "to": data.get("email") if nahlad.channel == "email" else data.get("whatsapp") or data.get("telefon_e164"),
                        "email": data.get("email"),
                        "telefon": data.get("telefon_e164"),
                        "whatsapp": data.get("whatsapp"),
                        "proaktivna": nahlad.channel == "whatsapp",
                        "pouzit_sablonu": bool(data.get("pouzit_sablonu")),
                        "sablona": data.get("sablona") or "",
                        "template_id": data.get("template_id") or data.get("sablona") or "",
                        "payload_hash": aktualny_hash,
                        "potvrdeny_hash": potvrdeny_hash if live else "",
                        "partner": data.get("klient"),
                        "miesto": data.get("klient"),
                        "datum": data.get("datum"),
                        "cas": data.get("cas_od"),
                        "koniec": data.get("cas_do"),
                    },
                    rezim="live" if live else "draft",
                    potvrdene_clovekom=bool(potvrdene) if live else False,
                )
                stav[nahlad.channel] = "pripravené"
                st.session_state[PREVIEW_STAV_KEY] = stav
                dovod = str(job.get("last_error") or "").strip()
                if job.get("status") == "SENT":
                    st.caption("Správa bola odoslaná a zapísaná vo fronte.")
                elif dovod:
                    st.caption(rediguj_chybu(dovod))
                else:
                    st.caption("Akcia je vo fronte. Náhľad ostáva pred odoslaním.")
            except Exception as exc:
                st.caption(rediguj_chybu(f"Zaradenie do fronty sa nepodarilo: {type(exc).__name__}: {exc}"))


def kontext_z_formulara(data: dict[str, Any] | None) -> DispatchContext:
    d = data if isinstance(data, dict) else {}
    return DispatchContext(
        objednavka=_text(d.get("objednavka") or d.get("dopyt_id")),
        klient=_text(d.get("klient") or d.get("partner") or d.get("miesto")),
        datum=_datum_iso(d.get("datum") or d.get("datum_akcie")),
        cas_od=_text(d.get("cas_od") or d.get("cas")),
        cas_do=_text(d.get("cas_do") or d.get("koniec")),
        trasa=_text(d.get("trasa")),
        rozsah_prace=_text(d.get("rozsah_prace") or d.get("sluzba")),
        suma=_text(d.get("suma")),
        poznamka_pi_ne=_text(d.get("poznamka_pi_ne")),
        telefon_e164=_text(d.get("telefon_e164") or d.get("telefon")),
        email=_text(d.get("email")),
        dopyt_id=_text(d.get("dopyt_id")),
        vyzaduje_pi_ne=bool(d.get("vyzaduje_pi_ne")),
        mena=_text(d.get("mena") or "EUR"),
        poznamka=_text(d.get("poznamka")),
    )

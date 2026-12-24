# ==============================================================================
# moduly/preview_hub_modul.py - NÁHĽADY KLIENTSKEJ KOMUNIKÁCIE PRED ODOSLANÍM
# Pripraví texty pre e-mail, SMS, WhatsApp a interný report.
# Nič sa automaticky neodosiela.
# ==============================================================================

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

SMS_LIMIT = 160
SMS_SEGMENT_GSM = 153
SMS_LIMIT_UCS2 = 70
SMS_SEGMENT_UCS2 = 67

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


def _okno(ctx: DispatchContext) -> str:
    od = _text(ctx.cas_od)
    do = _text(ctx.cas_do)
    if od and do:
        return f"{od}–{do}"
    return od or do or "čas bude doplnený"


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


def _riadky_kontextu(ctx: DispatchContext) -> list[str]:
    riadky = [
        f"Klient / miesto: {_text(ctx.klient) or 'neuvedené'}",
        f"Dátum: {_datum_iso(ctx.datum) or 'neuvedený'}",
        f"Časové okno: {_okno(ctx)}",
        f"Rozsah práce: {_text(ctx.rozsah_prace) or 'neuvedený'}",
        f"Trasa: {_text(ctx.trasa) or 'neuvedená'}",
        f"Suma: {_text(ctx.suma) or 'neuvedená'}",
    ]
    if _text(ctx.objednavka):
        riadky.insert(0, f"Objednávka: {_text(ctx.objednavka)}")
    if _text(ctx.poznamka_pi_ne):
        riadky.append(_text(ctx.poznamka_pi_ne))
    if _text(ctx.poznamka):
        riadky.append(f"Poznámka: {_text(ctx.poznamka)}")
    return riadky


def _spolocne_upozornenia(ctx: DispatchContext) -> list[str]:
    upozornenia: list[str] = []
    if not _text(ctx.klient):
        upozornenia.append("Chýba klient alebo miesto. Náhľad ostáva dostupný.")
    if not _datum_iso(ctx.datum):
        upozornenia.append("Chýba dátum akcie. Náhľad ostáva dostupný.")
    datum_txt = _datum_iso(ctx.datum)
    potrebuje_pi_ne = bool(ctx.vyzaduje_pi_ne) or _je_pi_ne(datum_txt)
    if potrebuje_pi_ne and not _text(ctx.poznamka_pi_ne):
        upozornenia.append("Pi–Ne termín ešte nemá poznámku o schválení. Náhľad sa vykreslí aj bez nej.")
    return upozornenia


def _email_preview(ctx: DispatchContext) -> ChannelPreview:
    predmet = (
        f"Potvrdenie termínu {_datum_iso(ctx.datum) or ''} – {_text(ctx.klient) or 'klient'}".strip(" –")
    )
    telo = "\n".join(
        [
            f"Dobrý deň{', ' + _text(ctx.klient) if _text(ctx.klient) else ''},",
            "",
            "posielam náhľad potvrdenia termínu:",
            *_riadky_kontextu(ctx),
            "",
            "Prosím o krátke potvrdenie.",
            "",
            "S pozdravom",
        ]
    )
    html_riadky = "".join(f"<li>{html.escape(r)}</li>" for r in _riadky_kontextu(ctx))
    html_telo = (
        "<div>"
        f"<p>Dobrý deň{html.escape(', ' + _text(ctx.klient) if _text(ctx.klient) else '')},</p>"
        "<p>posielam náhľad potvrdenia termínu:</p>"
        f"<ul>{html_riadky}</ul>"
        "<p>Prosím o krátke potvrdenie.</p>"
        "<p>S pozdravom</p>"
        "</div>"
    )
    warnings = _spolocne_upozornenia(ctx)
    email = _text(ctx.email)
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
        meta={"email": email, "odosielanie": False},
        copy_text=f"Predmet: {predmet}\n\n{telo}",
        ready=True,
    )


def _sms_preview(ctx: DispatchContext) -> ChannelPreview:
    jadro = (
        f"{_datum_iso(ctx.datum) or 'dátum?'} {_okno(ctx)} "
        f"{_text(ctx.klient) or 'klient'} {_text(ctx.rozsah_prace) or ''} {_text(ctx.suma) or ''}"
    ).strip()
    if _text(ctx.poznamka_pi_ne):
        jadro = f"{jadro} | Pi-Ne schválené"
    info = sms_segmenty(jadro)
    warnings = _spolocne_upozornenia(ctx)
    telefon = normalizuj_telefon_e164(ctx.telefon_e164)
    if not telefon:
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
        meta={**info, "telefon_e164": telefon, "odosielanie": False},
        copy_text=jadro,
        ready=True,
    )


def _whatsapp_preview(ctx: DispatchContext) -> ChannelPreview:
    telo = "\n".join(
        [
            "Dobrý deň,",
            "posielam náhľad termínu:",
            *_riadky_kontextu(ctx),
        ]
    )
    warnings = _spolocne_upozornenia(ctx)
    telefon = normalizuj_telefon_e164(ctx.telefon_e164)
    odkaz = _whatsapp_odkaz(telefon, telo) if telefon else ""
    if not telefon:
        warnings.append("Chýba telefón, preto sa WhatsApp odkaz nevytvoril. Text náhľadu ostáva dostupný.")
    return ChannelPreview(
        channel="whatsapp",
        title="WhatsApp",
        text=telo,
        warnings=warnings,
        meta={"telefon_e164": telefon, "wa_url": odkaz, "odosielanie": False},
        copy_text=telo if not odkaz else f"{telo}\n\n{odkaz}",
        ready=True,
    )


def _report_preview(ctx: DispatchContext) -> ChannelPreview:
    telo = "\n".join(
        [
            "Interný prehľad pre dispečing / účtovný podklad",
            f"Dopyt: {_text(ctx.dopyt_id) or 'ešte neuložený'}",
            *_riadky_kontextu(ctx),
            f"E-mail: {_text(ctx.email) or 'neuvedený'}",
            f"Telefón: {normalizuj_telefon_e164(ctx.telefon_e164) or _text(ctx.telefon_e164) or 'neuvedený'}",
            "Stav: náhľad pred odoslaním, bez automatického odoslania.",
        ]
    )
    return ChannelPreview(
        channel="report",
        title="Report",
        text=telo,
        warnings=_spolocne_upozornenia(ctx),
        meta={"odosielanie": False},
        copy_text=telo,
        ready=True,
    )


def build_channel_previews(ctx: DispatchContext | dict[str, Any] | None) -> dict[str, ChannelPreview]:
    if isinstance(ctx, DispatchContext):
        kontext = ctx
    elif isinstance(ctx, dict):
        povolene = {f.name for f in DispatchContext.__dataclass_fields__.values()}
        kontext = DispatchContext(**{k: v for k, v in ctx.items() if k in povolene})
    else:
        kontext = DispatchContext()
    kontext.telefon_e164 = normalizuj_telefon_e164(kontext.telefon_e164) or _text(kontext.telefon_e164)
    kontext.datum = _datum_iso(kontext.datum)
    return {
        "email": _email_preview(kontext),
        "sms": _sms_preview(kontext),
        "whatsapp": _whatsapp_preview(kontext),
        "report": _report_preview(kontext),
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
    c_mail, c_tel = st.columns(2)
    with c_mail:
        st.text_input("E-mail klienta", key=PREVIEW_EMAIL_KEY, placeholder="klient@example.com")
    with c_tel:
        st.text_input("Telefón klienta", key=PREVIEW_TEL_KEY, placeholder="+4219…")
    kontext.email = _text(st.session_state.get(PREVIEW_EMAIL_KEY) or kontext.email)
    kontext.telefon_e164 = _text(st.session_state.get(PREVIEW_TEL_KEY) or kontext.telefon_e164)
    nahlady = build_channel_previews(kontext)
    stav = st.session_state.get(PREVIEW_STAV_KEY)
    if not isinstance(stav, dict):
        stav = {}
        st.session_state[PREVIEW_STAV_KEY] = stav

    tab_mail, tab_sms, tab_wa, tab_rep = st.tabs(
        ["E-mail (Text / HTML)", "SMS", "WhatsApp", "Report"]
    )
    with tab_mail:
        _vykresli_kanal(st, nahlady["email"], stav, ukaz_html=True, rezim_ui=rezim_ui, potvrdene=potvrdene, kontext=kontext)
    with tab_sms:
        _vykresli_kanal(st, nahlady["sms"], stav, ukaz_html=False, rezim_ui=rezim_ui, potvrdene=potvrdene, kontext=kontext)
    with tab_wa:
        _vykresli_kanal(st, nahlady["whatsapp"], stav, ukaz_html=False, rezim_ui=rezim_ui, potvrdene=potvrdene, kontext=kontext)
        odkaz = str((nahlady["whatsapp"].meta or {}).get("wa_url") or "")
        if odkaz:
            st.caption(odkaz)
    with tab_rep:
        _vykresli_kanal(st, nahlady["report"], stav, ukaz_html=False, rezim_ui=rezim_ui, potvrdene=False, kontext=kontext)
    return nahlady


def _vykresli_kanal(
    st: Any,
    nahlad: ChannelPreview,
    stav: dict[str, Any],
    *,
    ukaz_html: bool,
    rezim_ui: str = "Koncept / Dry-run",
    potvrdene: bool = False,
    kontext: DispatchContext | None = None,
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
                ctx = kontext if isinstance(kontext, DispatchContext) else DispatchContext()
                telefon_e164 = normalizuj_telefon_e164(ctx.telefon_e164)
                job = zarad_a_skus_kanal(
                    nahlad.channel,
                    st.session_state.get("etien_aktivny_dopyt_id") or "preview",
                    {
                        "subject": nahlad.subject,
                        "text": nahlad.text,
                        "html": nahlad.html,
                        "copy_text": nahlad.copy_text,
                        "to": ctx.email,
                        "email": ctx.email,
                        "telefon": telefon_e164 or ctx.telefon_e164,
                        "whatsapp": f"whatsapp:{telefon_e164}" if telefon_e164 else "",
                        "proaktivna": nahlad.channel == "whatsapp",
                        "pouzit_sablonu": bool(st.session_state.get("preview_whatsapp_sablona")),
                        "sablona": "preview_template" if st.session_state.get("preview_whatsapp_sablona") else "",
                        "partner": ctx.klient,
                        "miesto": ctx.klient,
                        "datum": ctx.datum,
                        "cas": ctx.cas_od,
                        "koniec": ctx.cas_do,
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
                    st.caption(dovod)
                else:
                    st.caption("Akcia je vo fronte. Náhľad ostáva pred odoslaním.")
            except Exception as exc:
                st.caption(f"Zaradenie do fronty sa nepodarilo: {type(exc).__name__}: {exc}")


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

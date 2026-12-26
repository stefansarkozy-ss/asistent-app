# Deterministická kontrola citlivých údajov pred zápisom alebo cloudom.
# Žiadny LLM, žiadne logovanie surového textu.
from __future__ import annotations

import re
import unicodedata
from typing import Any

ODMIETNUTE_DOVOD = (
    "Citlivý obsah vyžaduje ručné spracovanie mimo AI. "
    "Surový text sa neukladá a cloud sa nevolá."
)

_EMAIL_RE = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)
_TEL_RE = re.compile(r"\+?\d[\d\s\-]{7,}\d")
_RC_RE = re.compile(r"\b\d{6}/?\d{3,4}\b")

_KATEGORIE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("rodne_cislo", ()),
    ("diagnoza", ("diagnoz", "mkch", "f32", "f41", "psychiatrick", "zdravotn dokument")),
    ("spis", ("kazuistik", "spisova dokument", "originaln spis", "osobny spis")),
    ("deti", ("malolet", "dieta klient", "deti klient", "nezletil")),
    ("rodina", ("pestun", "pestunsk", "rodina klienta", "rodic klienta")),
    ("tim", ("supervidovan tim", "kazuistika timu", "pripad timu")),
    ("akreditacia", ("akredit", "akris")),
    ("posudok", ("posudok", "posudky", "znaleck")),
    ("staznost", ("staznost", "staznosti")),
)

_PREVADZKOVE_POLIA = frozenset(
    {"to", "email", "telefon", "telefon_e164", "whatsapp", "from_addr"}
)


def _bez_diakritiky(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").lower()


def najdi_citlive_kategorie(text: Any) -> list[str]:
    surove = str(text or "")
    if not surove.strip():
        return []
    najdene: list[str] = []
    if _RC_RE.search(surove):
        najdene.append("rodne_cislo")
    norm = _bez_diakritiky(surove)
    for nazov, vzory in _KATEGORIE:
        if nazov == "rodne_cislo":
            continue
        if any(vzor in norm for vzor in vzory):
            najdene.append(nazov)
    return najdene


def _nahrad_telefon(zhoda: re.Match[str]) -> str:
    surove = zhoda.group(0)
    cislice = re.sub(r"\D", "", surove)
    if len(cislice) < 9:
        return surove
    return "[telefon]"


def anonymizuj_text(text: Any) -> str:
    vysledok = str(text or "")
    vysledok = _EMAIL_RE.sub("[email]", vysledok)
    vysledok = _TEL_RE.sub(_nahrad_telefon, vysledok)
    vysledok = _RC_RE.sub("[rc]", vysledok)
    return vysledok


def priprav_text_na_spracovanie(text: Any) -> dict[str, Any]:
    surove = str(text or "")
    kategorie = najdi_citlive_kategorie(surove)
    if kategorie:
        return {
            "povolene": False,
            "akcia": "odmietnute",
            "text": "",
            "dovod": ODMIETNUTE_DOVOD,
            "kategorie": kategorie,
        }
    anonym = anonymizuj_text(surove)
    zmena = anonym != surove
    return {
        "povolene": True,
        "akcia": "anonymizovane" if zmena else "ok",
        "text": anonym,
        "dovod": "",
        "kategorie": [],
    }


def _text_z_payloadu(payload: dict[str, Any] | None) -> str:
    data = payload if isinstance(payload, dict) else {}
    casti: list[str] = []
    for kluc, hodnota in data.items():
        if kluc in _PREVADZKOVE_POLIA:
            continue
        if isinstance(hodnota, str) and hodnota.strip():
            casti.append(hodnota)
    return "\n".join(casti)


def priprav_payload_pre_zapis(payload: dict[str, Any] | None) -> dict[str, Any]:
    telo = dict(payload or {})
    kontrola = priprav_text_na_spracovanie(_text_z_payloadu(telo))
    if not kontrola["povolene"]:
        return {
            "povolene": False,
            "payload": {},
            "dovod": kontrola["dovod"],
            "kategorie": kontrola["kategorie"],
            "akcia": "odmietnute",
        }
    vycistene = dict(telo)
    for kluc, hodnota in list(vycistene.items()):
        if kluc in _PREVADZKOVE_POLIA:
            continue
        if isinstance(hodnota, str) and hodnota:
            vycistene[kluc] = anonymizuj_text(hodnota)
    return {
        "povolene": True,
        "payload": vycistene,
        "dovod": "",
        "kategorie": [],
        "akcia": kontrola["akcia"],
    }

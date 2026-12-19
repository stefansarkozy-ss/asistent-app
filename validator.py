# ==========================================
# validator.py - ETIEN AI VALIDÁTOR (VRCHOLOVÝ ŠÉF, DOZOR & ROZHODCA)
# Prepojené priamo na pravidla.py, dirigent.py, databaze.py a app.py
# ==========================================

from __future__ import annotations

import datetime as dt
import hashlib
import math
import sqlite3
from typing import Any

from databaze import get_connection
from pravidla import (
    HODINOVE_SADZBY,
    KURZ_EUR_CZK,
    LEGISLATIVA,
    MAX_DENNY_LIMIT_HODIN,
    KONTROLA_MIN_HODINOVEHO_VYNOSU,
    MIN_HODINOVY_VYNOS_EUR,
    SADZBA_CAS_CESTY_EUR,
    ZONA_CERVENA,
    ZONA_ODZNAK,
    ZONA_ORANZOVA,
    ZONA_POPIS,
    ZONA_PORADIE,
    ZONA_ZELENA,
    ZONA_ZLTA,
    _cislo as _pravidla_cislo,
    ako_cas,
    ako_datum,
    najdi_datum_v_texte,
    je_krizovy_text,
    kod_krajiny,
    navrhni_zretazenie_trasy,
    odchod_a_koniec,
    peniaze,
    rozpoznej_kontext_lokality,
    vyhodnot_harmonogram,
    vyhodnot_zonu_semafora,
    vypocitaj_naklady,
    vypocitaj_spolocnu_ekonomiku,
    ziskaj_pravidlo,
    zostav_hlavicku_idoklady,
)

SUPERVIZNE_MODALITY_MAP: dict[str, str] = {
    "reflektujúci": "Individuálna supervízia (Reflektujúci tím)",
    "debriefing": "Akútny krízový debriefing",
    "manažérsk": "Manažérska a riadiaca supervízia",
    "metodick": "Metodické vedenie a konzultácia",
    "vyhoreni": "Supervízia zameraná na syndróm vyhorenia a prevenciu",
    "etick": "Supervízia etických dilem v pomáhajúcej profesii",
    "trauma": "TIR / Trauma-informed supervízia kazuistík",
    "intervenci": "Krízová intervencia v teréne",
    "kouč": "Odborný koučing a mentoring",
}

KLUC_SLOVA_PRAXE: tuple[str, ...] = (
    "supervízi",
    "supervizi",
    "kazuistik",
    "konzultáci",
    "konzultaci",
    "teré",
    "teren",
    "výjazd",
    "vyjazd",
    "termín",
    "termin",
    "faktúr",
    "faktur",
    "ponuk",
    "objednávk",
    "objednavk",
    "tím",
    "tim",
    "škol",
    "skol",
    "zariadeni",
    "kríz",
    "kriz",
)

PRAHY_VALIDATORA: dict[str, float | int] = {
    "min_hodin_den": 4.0,
    "ideal_min_hodin_den": 5.0,
    "ideal_max_hodin_den": 8.0,
    "max_hodin_den": float(MAX_DENNY_LIMIT_HODIN),
    "max_hodin_tyzden": 32.0,
    "min_hodinovy_vynos_eur": float(MIN_HODINOVY_VYNOS_EUR),
    "sadzba_cesta_hod_eur": float(SADZBA_CAS_CESTY_EUR),
    "tolerancia_km": 5.0,
    "duplicita_okno_dni": 0,
}


def _num(hodnota: Any, default: float = 0.0) -> float:
    """Bezpečne prevedie hodnotu na float a ošetrí None, NaN, inf aj čiarku."""
    if hodnota is None or isinstance(hodnota, bool):
        return float(default)
    if isinstance(hodnota, (int, float)):
        val = float(hodnota)
        return float(default) if (math.isnan(val) or math.isinf(val)) else val
    text = str(hodnota).strip().replace(",", ".")
    if not text or text.lower() in {"nan", "none", "null"}:
        return float(default)
    try:
        val = float(text)
        return float(default) if (math.isnan(val) or math.isinf(val)) else val
    except ValueError:
        return _pravidla_cislo(hodnota, default)


def _to_date(datum_obj: Any) -> dt.date:
    """Normalizuje dátum na dt.date bez rizika chyby pri neštandardnom vstupe."""
    parsed = ako_datum(datum_obj) or najdi_datum_v_texte(datum_obj)
    if parsed is not None:
        return parsed
    if isinstance(datum_obj, dt.datetime):
        return datum_obj.date()
    if isinstance(datum_obj, dt.date):
        return datum_obj
    return dt.datetime.now().date()


def _to_time(cas_obj: Any) -> dt.time | None:
    """Bezpečne prevedie vstup na dt.time alebo vráti None."""
    if cas_obj is None:
        return None
    if isinstance(cas_obj, dt.time):
        return cas_obj
    if isinstance(cas_obj, dt.datetime):
        return cas_obj.time()
    parsed = ako_cas(cas_obj)
    if isinstance(parsed, dt.time):
        return parsed
    if isinstance(parsed, dt.datetime):
        return parsed.time()
    return None


def _trvanie_hodin_medzi_casmi(cas_od: dt.time | None, cas_do: dt.time | None) -> float | None:
    if cas_od is None or cas_do is None:
        return None
    dt_od = dt.datetime(2026, 1, 1, cas_od.hour, cas_od.minute)
    dt_do = dt.datetime(2026, 1, 1, cas_do.hour, cas_do.minute)
    if dt_do < dt_od:
        dt_do += dt.timedelta(days=1)
    return round((dt_do - dt_od).total_seconds() / 3600.0, 2)


class _SpojenieContext:
    """Kontextový manažér pre spojenie z databaze.get_connection()."""

    def __init__(self) -> None:
        self._raw = get_connection()
        self._entered = False
        self.conn = None

    def __enter__(self) -> Any:
        if hasattr(self._raw, "__enter__") and hasattr(self._raw, "__exit__"):
            self.conn = self._raw.__enter__()
            self._entered = True
            return self.conn
        self.conn = self._raw
        return self.conn

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._entered:
            try:
                self._raw.__exit__(exc_type, exc_val, exc_tb)
            except Exception:
                pass
        elif self.conn is not None and hasattr(self.conn, "close"):
            try:
                self.conn.close()
            except Exception:
                pass


class EtienAsistentValidator:
    """
    Zjednotený vrcholový validátor, rozhodca a dozor pre Etien AI:
    - Stojí nad pravidlami (pravidla.py) a pod dirigentom (dirigent.py / app.py).
    - Rozhoduje v 4-zónovom semafore (🔴, 🟠, 🟡, 🟢) s automatickým posunom
      🟠 -> 🟡 po doplnení chýbajúcich údajov.
    - Kontroluje harmonogram, týždennú kapacitu, duplicity, zreťazenie trás,
      časové okná služby aj cesty, viacriadkové položky, palivo a náklady,
      jurisdikcie SR/ČR (EUR/CZK), nadväznosť na knihu jázd, dátovú integritu
      a pripravenosť pre Google Kalendár a iDoklady.
    - Pri výnimkách a krízach má vždy posledné slovo super boss.
    """

    HOME_OFFICE_DNI = (0, 4)  # Pondelok (0), Piatok (4)
    HLAVNE_DNI = (1, 2, 3)  # Utorok (1), Streda (2), Štvrtok (3)
    VIKEND_DNI = (5, 6)  # Sobota (5), Nedeľa (6)

    def __init__(self, prahy: dict[str, Any] | None = None) -> None:
        self._potvrdene_vynimky: set[str] = set()
        self.last_db_error: str = ""
        self.prahy: dict[str, float | int] = dict(PRAHY_VALIDATORA)
        if isinstance(prahy, dict) and prahy:
            self.nastav_prahy(**prahy)
        self._init_audit_tables()

    def nastav_prahy(self, **kwargs: Any) -> dict[str, float | int]:
        """Upraví prahové hodnoty validátora a vráti ich aktuálny stav."""
        for k, v in kwargs.items():
            if k not in self.prahy:
                continue
            if k == "duplicita_okno_dni":
                self.prahy[k] = max(0, int(round(_num(v, float(self.prahy[k])))))
            else:
                self.prahy[k] = max(0.0, _num(v, float(self.prahy[k])))
        return dict(self.prahy)

    def _aktualne_prahy(self) -> dict[str, float | int]:
        """Spojí predvolené/upravené prahy s hodnotami z pravidla.py."""
        p = dict(self.prahy)
        p["min_hodin_den"] = max(
            0.0,
            _num(ziskaj_pravidlo("harmonogram.min_hodin_den", p["min_hodin_den"]), float(p["min_hodin_den"])),
        )
        p["ideal_min_hodin_den"] = max(
            0.0,
            _num(
                ziskaj_pravidlo("harmonogram.ideal_min_hodin_den", p["ideal_min_hodin_den"]),
                float(p["ideal_min_hodin_den"]),
            ),
        )
        p["ideal_max_hodin_den"] = max(
            float(p["ideal_min_hodin_den"]),
            _num(
                ziskaj_pravidlo("harmonogram.ideal_max_hodin_den", p["ideal_max_hodin_den"]),
                float(p["ideal_max_hodin_den"]),
            ),
        )
        p["max_hodin_den"] = max(
            0.5,
            _num(ziskaj_pravidlo("harmonogram.max_hodin_den", p["max_hodin_den"]), float(p["max_hodin_den"])),
        )
        p["max_hodin_tyzden"] = max(
            1.0,
            _num(ziskaj_pravidlo("harmonogram.max_hodin_tyzden", p["max_hodin_tyzden"]), float(p["max_hodin_tyzden"])),
        )
        p["min_hodinovy_vynos_eur"] = max(
            0.0,
            _num(
                ziskaj_pravidlo("ekonomika.min_hodinovy_vynos_eur", p["min_hodinovy_vynos_eur"]),
                float(p["min_hodinovy_vynos_eur"]),
            ),
        )
        p["sadzba_cesta_hod_eur"] = max(
            0.0,
            _num(
                ziskaj_pravidlo("ekonomika.sadzba_cesta_hod_eur", p["sadzba_cesta_hod_eur"]),
                float(p["sadzba_cesta_hod_eur"]),
            ),
        )
        p["tolerancia_km"] = max(
            0.0,
            _num(ziskaj_pravidlo("trasy.tolerancia_km", p["tolerancia_km"]), float(p["tolerancia_km"])),
        )
        p["duplicita_okno_dni"] = max(
            0,
            int(
                round(
                    _num(
                        ziskaj_pravidlo("duplicity.okno_dni", p["duplicita_okno_dni"]),
                        float(p["duplicita_okno_dni"]),
                    )
                )
            ),
        )
        return p

    def _init_audit_tables(self) -> None:
        try:
            with _SpojenieContext() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ai_alias_map (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        klucove_slovo TEXT UNIQUE,
                        partner_nazov TEXT,
                        typ_sluzby TEXT,
                        avg_hodiny REAL,
                        krajina TEXT,
                        pocet_interakcii INTEGER DEFAULT 1,
                        posledna_interakcia TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS etien_audit_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp TEXT,
                        jurisdikcia TEXT,
                        eticky_status TEXT,
                        pravny_status TEXT,
                        ekonomicky_status TEXT,
                        psychologicky_status TEXT,
                        detaily TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS notifikacie (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        notif_key TEXT UNIQUE,
                        dopyt_id INTEGER,
                        zona TEXT,
                        typ_udalosti TEXT,
                        titulok TEXT,
                        sprava TEXT,
                        precitane INTEGER DEFAULT 0,
                        vytvorene TEXT
                    )
                    """
                )
                conn.commit()
        except Exception as e:
            self.last_db_error = f"{type(e).__name__}: {e}"

    @staticmethod
    def rozpoznaj_modalitu_supervizie(text_alebo_sluzba: str) -> str | None:
        """Vyhľadá zhodu v SUPERVIZNE_MODALITY_MAP pre spresnenie odborného zamerania."""
        q = str(text_alebo_sluzba or "").strip().lower()
        if not q:
            return None
        for koren, popis_modality in SUPERVIZNE_MODALITY_MAP.items():
            if koren in q:
                return popis_modality
        return None

    @staticmethod
    def je_relevantny_podnet(text_alebo_sluzba: str, ma_partnera: bool = False) -> bool:
        """Overí, či text súvisí s praxou alebo má jasného partnera / krízový kontext."""
        q = str(text_alebo_sluzba or "").strip().lower()
        if not q:
            return bool(ma_partnera)
        if je_krizovy_text(q):
            return True
        if any(k in q for k in KLUC_SLOVA_PRAXE):
            return True
        return bool(ma_partnera and len(q) >= 2)

    def zaznamenaj_rozhodnutie_super_bossa(self, kluc_kontextu: str, schvalene: bool = True) -> None:
        """Uloží rozhodnutie super bossa pre daný kontext v rámci aktívneho behu."""
        k = str(kluc_kontextu or "").strip().lower()
        if not k:
            return
        if schvalene:
            self._potvrdene_vynimky.add(k)
        else:
            self._potvrdene_vynimky.discard(k)

    def je_vynimka_potvrdena(self, kluc_kontextu: str, aktualny_priznak: bool = False) -> bool:
        if aktualny_priznak:
            return True
        k = str(kluc_kontextu or "").strip().lower()
        return bool(k and k in self._potvrdene_vynimky)

    def posud_prechod_zony(
        self,
        chybajuce_udaje: list[str],
        je_kriza: bool,
        vyzaduje_vynimku: bool,
        vynimka_potvrdena: bool,
        komplet_spracovane: bool = False,
    ) -> dict[str, Any]:
        """
        Jednotný rozhodovací mostík pre zóny semafora:
        - ak chýbajú kľúčové údaje -> ORANŽOVÁ (po doplnení automaticky do ŽLTEJ)
        - pri kríze alebo nevyriešenej výnimke -> ČERVENÁ (posledné slovo má super boss)
        - pri doplnených údajoch bez blokujúcej výnimky -> ŽLTÁ alebo ZELENÁ
        """
        semafor = vyhodnot_zonu_semafora(
            chybajuce_udaje=chybajuce_udaje,
            je_kriza=je_kriza,
            vyzaduje_vynimku=vyzaduje_vynimku,
            vynimka_potvrdena=vynimka_potvrdena,
            komplet_spracovane=komplet_spracovane and not chybajuce_udaje,
        )
        mozny_posun_do_zelenej = (not chybajuce_udaje) and (not vyzaduje_vynimku or vynimka_potvrdena)
        return {
            "zona": semafor["zona"],
            "odznak": semafor["odznak"],
            "popis": semafor["popis"],
            "poradie": semafor["poradie"],
            "mozny_posun_do_zelenej": mozny_posun_do_zelenej,
            "potrebuje_super_bossa": bool(je_kriza or (vyzaduje_vynimku and not vynimka_potvrdena)),
        }

    def _zapis_notifikaciu(
        self,
        zona: str,
        typ_udalosti: str,
        titulok: str,
        sprava: str,
        dopyt_id: int | None = None,
    ) -> None:
        """Zapíše notifikáciu pri dôležitých zmenách (kríza, výnimka, chyba watchdoga)."""
        teraz_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        notif_key = hashlib.sha256(
            f"val|{zona}|{typ_udalosti}|{titulok}|{sprava}|{dopyt_id}".encode("utf-8")
        ).hexdigest()[:24]
        try:
            with _SpojenieContext() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO notifikacie (
                        notif_key, dopyt_id, zona, typ_udalosti, titulok, sprava, precitane, vytvorene
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (notif_key, dopyt_id, zona, typ_udalosti, titulok, sprava, teraz_str),
                )
                conn.commit()
        except Exception as e:
            self.last_db_error = f"{type(e).__name__}: {e}"

    def _uloz_audit_log(
        self,
        jurisdikcia: str,
        eticky_status: str,
        pravny_status: str,
        ekonomicky_status: str,
        psychologicky_status: str,
        detaily: str,
    ) -> None:
        try:
            with _SpojenieContext() as conn:
                conn.execute(
                    """
                    INSERT INTO etien_audit_logs (
                        timestamp, jurisdikcia, eticky_status, pravny_status,
                        ekonomicky_status, psychologicky_status, detaily
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        str(jurisdikcia or ""),
                        str(eticky_status or ""),
                        str(pravny_status or ""),
                        str(ekonomicky_status or ""),
                        str(psychologicky_status or ""),
                        str(detaily or ""),
                    ),
                )
                conn.commit()
        except Exception as e:
            self.last_db_error = f"{type(e).__name__}: {e}"

    def ucis_sa_z_interakcie(
        self,
        klucove_slovo: str,
        partner_nazov: str,
        typ_sluzby: str,
        hodiny: float,
        krajina: str = "SR",
    ) -> None:
        kluc = str(klucove_slovo or "").strip().lower()
        if not kluc:
            return
        hod = _num(hodiny, 0.0)
        kraj_kod = kod_krajiny(krajina or partner_nazov)
        teraz = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with _SpojenieContext() as conn:
                conn.execute(
                    """
                    INSERT INTO ai_alias_map (
                        klucove_slovo, partner_nazov, typ_sluzby, avg_hodiny, krajina,
                        pocet_interakcii, posledna_interakcia
                    )
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(klucove_slovo) DO UPDATE SET
                        partner_nazov = excluded.partner_nazov,
                        typ_sluzby = excluded.typ_sluzby,
                        avg_hodiny = excluded.avg_hodiny,
                        krajina = excluded.krajina,
                        pocet_interakcii = COALESCE(ai_alias_map.pocet_interakcii, 0) + 1,
                        posledna_interakcia = excluded.posledna_interakcia
                    """,
                    (
                        kluc,
                        str(partner_nazov or ""),
                        str(typ_sluzby or ""),
                        hod,
                        kraj_kod,
                        teraz,
                    ),
                )
                conn.commit()
            self._uloz_audit_log(
                jurisdikcia=kraj_kod,
                eticky_status="ZÁZNAM",
                pravny_status=kraj_kod,
                ekonomicky_status=f"{hod:g} h",
                psychologicky_status="UČENIE",
                detaily=f"Partner: {partner_nazov or kluc} | Služba: {typ_sluzby} | Hod: {hod:g}h",
            )
        except Exception as e:
            self.last_db_error = f"{type(e).__name__}: {e}"

    def navrhni_podla_partnera(self, dotaz: str) -> dict[str, Any] | None:
        """Navrhne službu, krajinu, hodiny, menu, entitu a trasu podľa profilu partnera alebo pravidiel."""
        q = str(dotaz or "").strip().lower()
        if not q:
            return None
        try:
            with _SpojenieContext() as conn:
                conn.row_factory = sqlite3.Row
                riadky_alias = conn.execute(
                    "SELECT klucove_slovo, partner_nazov, typ_sluzby, avg_hodiny, krajina FROM ai_alias_map"
                ).fetchall()
                for r in riadky_alias:
                    kluc = str(r["klucove_slovo"] or "").strip().lower()
                    pat = str(r["partner_nazov"] or "").strip().lower()
                    if (kluc and (kluc in q or q in kluc)) or (pat and (pat in q or q in pat)):
                        kraj = kod_krajiny(r["krajina"] or q)
                        hlavicka = zostav_hlavicku_idoklady(kraj)
                        kontext = rozpoznej_kontext_lokality(r["partner_nazov"] or dotaz)
                        sluzba_val = r["typ_sluzby"] or "Supervízia"
                        return {
                            "partner": r["partner_nazov"] or dotaz,
                            "sluzba": sluzba_val,
                            "modalita": self.rozpoznaj_modalitu_supervizie(sluzba_val),
                            "hodiny": _num(r["avg_hodiny"], 6.0),
                            "krajina": kraj,
                            "mena": hlavicka["mena"],
                            "entita": hlavicka["entita"],
                            "km": kontext["km_tam"],
                            "zdroj": "ai_alias_map",
                        }

                tabulky = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "dopyty" in tabulky:
                    stlpce = {r[1] for r in conn.execute("PRAGMA table_info(dopyty)").fetchall()}
                    if {"miesto", "sluzby", "hodiny", "krajina", "km"}.issubset(stlpce):
                        riadok_hist = conn.execute(
                            "SELECT miesto, sluzby, hodiny, krajina, km FROM dopyty WHERE LOWER(COALESCE(miesto, '')) LIKE ? ORDER BY id DESC LIMIT 1",
                            (f"%{q}%",),
                        ).fetchone()
                        if riadok_hist:
                            kraj = kod_krajiny(riadok_hist["krajina"] or q)
                            hlavicka = zostav_hlavicku_idoklady(kraj)
                            sluzba_val = riadok_hist["sluzby"] or "Supervízia"
                            return {
                                "partner": riadok_hist["miesto"] or dotaz,
                                "sluzba": sluzba_val,
                                "modalita": self.rozpoznaj_modalitu_supervizie(sluzba_val),
                                "hodiny": _num(riadok_hist["hodiny"], 6.0),
                                "krajina": kraj,
                                "mena": hlavicka["mena"],
                                "entita": hlavicka["entita"],
                                "km": _num(riadok_hist["km"], 0.0),
                                "zdroj": "história dopytov",
                            }
        except Exception as e:
            self.last_db_error = f"{type(e).__name__}: {e}"

        kontext_fallback = rozpoznej_kontext_lokality(dotaz)
        if kontext_fallback["lokalita"] and (kontext_fallback["km_tam"] > 0 or kontext_fallback["ico"]):
            return {
                "partner": kontext_fallback["lokalita"],
                "sluzba": "Supervízia",
                "modalita": self.rozpoznaj_modalitu_supervizie("Supervízia"),
                "hodiny": 6.0,
                "krajina": kontext_fallback["krajina"],
                "mena": kontext_fallback["mena"],
                "entita": kontext_fallback["entita"],
                "km": kontext_fallback["km_tam"],
                "zdroj": "pravidla & register partnerov",
            }
        return None

    def skontroluj_tyzden_a_duplicity(
        self,
        datum_obj: Any,
        lokalita: str,
        service_type: str = "",
        nove_hodiny: float = 0.0,
        okno_dni: int | None = None,
    ) -> dict[str, Any]:
        """
        Overí týždenné zaťaženie (psychohygiena) a rozlíši zhodnú službu (duplicitu)
        od inej služby / paralelného úkonu v tom istom okne dní.
        """
        parsed_den = ako_datum(datum_obj) or najdi_datum_v_texte(datum_obj)
        if parsed_den is None:
            return {
                "tyzden_hodiny": round(max(0.0, _num(nove_hodiny, 0.0)), 2),
                "mozna_duplicita": False,
                "paralelna_sluzba": False,
            }
        den = parsed_den
        prahy = self._aktualne_prahy()
        okno = max(0, int(okno_dni if okno_dni is not None else prahy["duplicita_okno_dni"]))
        d_min = (den - dt.timedelta(days=okno)).strftime("%Y-%m-%d")
        d_max = (den + dt.timedelta(days=okno)).strftime("%Y-%m-%d")
        w_start = (den - dt.timedelta(days=den.weekday())).strftime("%Y-%m-%d")
        w_end = (den + dt.timedelta(days=6 - den.weekday())).strftime("%Y-%m-%d")
        lok_low = str(lokalita or "").strip().lower()
        srv_low = str(service_type or "").strip().lower()

        tyzden_hodiny = 0.0
        mozna_duplicita = False
        paralelna_sluzba = False
        try:
            with _SpojenieContext() as conn:
                conn.row_factory = sqlite3.Row
                tabulky = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "dopyty" not in tabulky:
                    return {
                        "tyzden_hodiny": round(max(0.0, _num(nove_hodiny, 0.0)), 2),
                        "mozna_duplicita": False,
                        "paralelna_sluzba": False,
                    }
                stlpce = {r[1] for r in conn.execute("PRAGMA table_info(dopyty)").fetchall()}
                if not {"datum_akcie", "miesto"}.issubset(stlpce):
                    return {
                        "tyzden_hodiny": round(max(0.0, _num(nove_hodiny, 0.0)), 2),
                        "mozna_duplicita": False,
                        "paralelna_sluzba": False,
                    }

                has_hod = "hodiny" in stlpce
                has_srv = "sluzby" in stlpce
                cols = "datum_akcie, miesto"
                if has_hod:
                    cols += ", hodiny"
                if has_srv:
                    cols += ", sluzby"

                rows = conn.execute(
                    f"SELECT {cols} FROM dopyty WHERE datum_akcie BETWEEN ? AND ?",
                    (min(w_start, d_min), max(w_end, d_max)),
                ).fetchall()

                for r in rows:
                    d_akcie = str(r["datum_akcie"] or "").strip()
                    if has_hod and w_start <= d_akcie <= w_end:
                        tyzden_hodiny += max(0.0, _num(r["hodiny"], 0.0))
                    m_low = str(r["miesto"] or "").strip().lower()
                    s_low = str(r["sluzby"] or "").strip().lower() if has_srv else ""
                    if d_min <= d_akcie <= d_max and lok_low and m_low and (lok_low == m_low):
                        if not srv_low or not s_low or srv_low == s_low or srv_low in s_low or s_low in srv_low:
                            mozna_duplicita = True
                        else:
                            paralelna_sluzba = True
        except Exception as e:
            self.last_db_error = f"{type(e).__name__}: {e}"

        return {
            "tyzden_hodiny": round(tyzden_hodiny + max(0.0, _num(nove_hodiny, 0.0)), 2),
            "mozna_duplicita": mozna_duplicita,
            "paralelna_sluzba": paralelna_sluzba and not mozna_duplicita,
        }

    def navrhni_spajanie_vyjazdov(
        self,
        datum_obj: Any,
        lokalita: str,
        cas_zaciatku: Any = None,
        hodiny: Any = 0.0,
        cesta_od: Any = None,
        cesta_do: Any = None,
    ) -> list[str]:
        """Navrhne zreťazenie výjazdov a upozorní na časový prekryv alebo neskorý návrat/skorý odchod."""
        navrhy: list[str] = []
        den = _to_date(datum_obj)
        lok_txt = str(lokalita or "").strip()
        lok_low = lok_txt.lower()
        dalsie_miesta: list[str] = [lok_txt] if lok_txt else []

        t_cesta_od = _to_time(cesta_od)
        t_cesta_do = _to_time(cesta_do)
        if t_cesta_od is not None and t_cesta_od < dt.time(6, 30):
            navrhy.append(
                f"Skorý ranný odchod cesty ({t_cesta_od.strftime('%H:%M')}) – zvážte ubytovanie deň vopred alebo posun začiatku služby."
            )
        if t_cesta_do is not None and (t_cesta_do >= dt.time(19, 30) or t_cesta_do < dt.time(6, 0)):
            navrhy.append(
                f"Neskorý návrat cesty ({t_cesta_do.strftime('%H:%M')}) – skontrolujte únavu a regeneráciu po výjazde."
            )

        try:
            w_start = (den - dt.timedelta(days=den.weekday())).strftime("%Y-%m-%d")
            w_end = (den + dt.timedelta(days=6 - den.weekday())).strftime("%Y-%m-%d")
            den_str = den.strftime("%Y-%m-%d")

            with _SpojenieContext() as conn:
                conn.row_factory = sqlite3.Row
                tabulky = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "dopyty" not in tabulky:
                    return navrhy
                stlpce = {r[1] for r in conn.execute("PRAGMA table_info(dopyty)").fetchall()}
                if not {"datum_akcie", "miesto", "sluzby"}.issubset(stlpce):
                    return navrhy
                has_cas = "cas_zaciatku" in stlpce
                has_hod = "hodiny" in stlpce
                sel_cols = "datum_akcie, miesto, sluzby"
                if has_cas:
                    sel_cols += ", cas_zaciatku"
                if has_hod:
                    sel_cols += ", hodiny"
                riadky = conn.execute(
                    f"SELECT {sel_cols} FROM dopyty WHERE datum_akcie BETWEEN ? AND ?",
                    (w_start, w_end),
                ).fetchall()

                miesta_rovnaky_den: list[str] = []
                novy_cas = _to_time(cas_zaciatku)
                novy_hod = max(0.0, _num(hodiny, 0.0))

                for r in riadky:
                    d_akcie = str(r["datum_akcie"] or "").strip()
                    m_txt = str(r["miesto"] or "").strip()
                    m_low = m_txt.lower()
                    if d_akcie == den_str and m_txt:
                        miesta_rovnaky_den.append(m_txt)
                        dalsie_miesta.append(m_txt)
                        if novy_cas is not None and novy_hod > 0 and has_cas:
                            ex_cas = _to_time(r["cas_zaciatku"])
                            ex_hod = max(1.0, _num(r["hodiny"] if has_hod else 2.0, 2.0))
                            if ex_cas is not None:
                                _, s_new, e_new = odchod_a_koniec(den, novy_cas, novy_hod, 0)
                                _, s_ex, e_ex = odchod_a_koniec(den, ex_cas, ex_hod, 0)
                                if s_new < e_ex and s_ex < e_new:
                                    navrhy.append(
                                        f"Lokálna DB (dopyty): časový prekryv v deň {den_str} s existujúcou položkou ({m_txt}, {ex_cas.strftime('%H:%M')}) – overte poradie a presuny."
                                    )
                    if m_low and lok_low and (m_low in lok_low or lok_low in m_low):
                        navrhy.append(
                            f"Lokálna DB (dopyty): v rovnakom týždni je už naplánovaný smer `{m_txt}` ({d_akcie}) – zvážte zreťazenie výjazdu."
                        )

                if miesta_rovnaky_den:
                    miesta_den = ", ".join(sorted(set(miesta_rovnaky_den)))
                    navrhy.insert(
                        0,
                        f"Lokálna DB (dopyty): v rovnaký deň ({den_str}) už máte položku ({miesta_den}) – odporúča sa zreťaziť trasu a prepojiť služby.",
                    )
        except Exception as e:
            self.last_db_error = f"{type(e).__name__}: {e}"

        zretazenie = navrhni_zretazenie_trasy(dalsie_miesta)
        if zretazenie.get("da_sa_zretazit") and zretazenie.get("poznamka"):
            navrhy.append(str(zretazenie["poznamka"]))

        return list(dict.fromkeys(navrhy))

    def over_financnu_integritu(
        self,
        krajina: str,
        mena: str,
        suma: float = 0.0,
        hodiny: float = 0.0,
        km: float = 0.0,
    ) -> dict[str, Any]:
        """Overí konzistenciu meny, sadzieb a kladných hodnôt pre SR (EUR) / ČR (CZK)."""
        kraj = kod_krajiny(krajina or mena)
        ocakavana_mena = LEGISLATIVA[kraj]["mena"]
        zadana_mena = str(mena or ocakavana_mena).strip().upper()
        chyby: list[str] = []

        if _num(suma, 0.0) < 0.0 or _num(hodiny, 0.0) < 0.0 or _num(km, 0.0) < 0.0:
            chyby.append("záporná finančná, časová alebo kilometrická hodnota")
        if mena and zadana_mena != ocakavana_mena.upper():
            chyby.append(f"nesúlad meny ({mena}) s jurisdikciou {kraj} ({ocakavana_mena})")

        return {
            "ok": len(chyby) == 0,
            "chyby": chyby,
            "krajina": kraj,
            "ocakavana_mena": ocakavana_mena,
        }

    def over_datovu_integritu(self) -> dict[str, Any]:
        """Overí integritu záznamov naprieč tabuľkami dopyty, vnutorne_faktury, partneri a kniha_jazd."""
        upozornenia: list[str] = []
        ok = True
        try:
            with _SpojenieContext() as conn:
                cur = conn.cursor()
                tabulky = {
                    row[0] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "dopyty" in tabulky:
                    stlpce_dopyty = {r[1] for r in cur.execute("PRAGMA table_info(dopyty)")}
                    if "id" in stlpce_dopyty:
                        null_id = int(cur.execute("SELECT COUNT(*) FROM dopyty WHERE id IS NULL").fetchone()[0] or 0)
                        if null_id > 0:
                            ok = False
                            upozornenia.append(f"🚨 [Integrita]: {null_id} záznamov v `dopyty` bez platného `id`.")
                    if {"stav", "hodiny"}.issubset(stlpce_dopyty):
                        zaseknute = int(
                            cur.execute(
                                "SELECT COUNT(*) FROM dopyty WHERE (UPPER(COALESCE(stav, '')) LIKE '%VYJEDNÁVANIE%' OR UPPER(COALESCE(stav, '')) LIKE '%KONTROL%') AND (hodiny IS NULL OR hodiny = 0)"
                            ).fetchone()[0]
                            or 0
                        )
                        if zaseknute > 0:
                            upozornenia.append(
                                f"🟠 [Dozor]: {zaseknute} rozpracovaných dopytov bez hodinovej dotácie."
                            )
                    if "kniha_jazd" in tabulky and {"id", "km"}.issubset(stlpce_dopyty):
                        stlpce_kj = {r[1] for r in cur.execute("PRAGMA table_info(kniha_jazd)")}
                        if {"dopyt_id", "km_spolu"}.issubset(stlpce_kj):
                            chybajuce_jazdy = int(
                                cur.execute(
                                    """
                                    SELECT COUNT(*) FROM dopyty d
                                    WHERE COALESCE(d.km, 0) > 0
                                      AND d.id IS NOT NULL
                                      AND NOT EXISTS (
                                          SELECT 1 FROM kniha_jazd k WHERE k.dopyt_id = d.id
                                      )
                                    """
                                ).fetchone()[0]
                                or 0
                            )
                            if chybajuce_jazdy > 0:
                                upozornenia.append(
                                    f"🟠 [Kniha jázd]: {chybajuce_jazdy} terénnych dopytov s km bez nadväzného záznamu v `kniha_jazd`."
                                )
        except Exception as e:
            ok = False
            self.last_db_error = f"{type(e).__name__}: {e}"
            upozornenia.append(f"🚨 [Integrita]: Chyba kontroly databázy: {e}")

        return {"ok": ok, "upozornenia": upozornenia}

    def audit_systemovej_plynulosti(self) -> dict[str, Any]:
        system_warnings: list[str] = []
        is_healthy = True

        try:
            with _SpojenieContext() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
                tabulky = {row[0] for row in cursor.fetchall()}

                povinne_tabulky = ["dopyty", "vnutorne_faktury", "ai_alias_map", "partneri"]
                chybajuce = [t for t in povinne_tabulky if t not in tabulky]

                if chybajuce:
                    system_warnings.append(
                        f"🚨 [Watchdog]: Chýbajú kľúčové tabuľky: {', '.join(chybajuce)}"
                    )
                    is_healthy = False
                    self._zapis_notifikaciu(
                        zona=ZONA_CERVENA,
                        typ_udalosti="WATCHDOG",
                        titulok="Chýbajú kľúčové tabuľky v databáze",
                        sprava=f"Chýbajú: {', '.join(chybajuce)}.",
                    )

            integrita = self.over_datovu_integritu()
            if not integrita["ok"]:
                is_healthy = False
            for u in integrita["upozornenia"]:
                if u not in system_warnings:
                    system_warnings.append(u)
        except sqlite3.Error as e:
            system_warnings.append(f"🚨 [Watchdog]: Chyba databázového auditu: {e}")
            is_healthy = False
            self._zapis_notifikaciu(
                zona=ZONA_CERVENA,
                typ_udalosti="WATCHDOG",
                titulok="Chyba databázového auditu",
                sprava=str(e),
            )
        except Exception as e:
            system_warnings.append(f"🚨 [Watchdog]: Neočakávaná chyba auditu: {e}")
            is_healthy = False

        return {
            "system_healthy": is_healthy,
            "system_warnings": system_warnings,
        }

    def prehlad_dozoru(self) -> dict[str, Any]:
        """Vráti kompaktný prehľad dozoru pre pozadie a bočnú lištu bez zahlcovania hlavného protokolu."""
        audit = self.audit_systemovej_plynulosti()
        neprecitane = 0
        try:
            with _SpojenieContext() as conn:
                tabulky = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "notifikacie" in tabulky:
                    row = conn.execute(
                        "SELECT COUNT(*) FROM notifikacie WHERE COALESCE(precitane, 0) = 0"
                    ).fetchone()
                    neprecitane = int(row[0] or 0) if row else 0
        except Exception as e:
            self.last_db_error = f"{type(e).__name__}: {e}"
            neprecitane = 0

        return {
            "system_healthy": audit["system_healthy"],
            "system_warnings": audit["system_warnings"],
            "neprecitane_notifikacie": neprecitane,
        }

    def over_pripravenost_fakturacie(self, zaznam: dict[str, Any] | None) -> dict[str, Any]:
        """Overí pripravenosť záznamu zaradeného do 'Fa' pre podklady SR/ČR a iDoklady."""
        d = zaznam if isinstance(zaznam, dict) else {}
        partner = str(
            d.get("partner") or d.get("org") or d.get("odberatel") or d.get("odosielatel") or ""
        ).strip()
        suma = _num(d.get("celkova_suma") if "celkova_suma" in d else d.get("suma_celkom"), 0.0)
        hodiny = _num(d.get("hodiny"), 0.0)
        km = _num(d.get("km"), 0.0)
        kraj = kod_krajiny(d.get("krajina") or d.get("mena") or d.get("entita") or partner)
        hlavicka = zostav_hlavicku_idoklady(kraj)
        fin = self.over_financnu_integritu(
            krajina=kraj,
            mena=str(d.get("mena") or hlavicka["mena"]),
            suma=suma,
            hodiny=hodiny,
            km=km,
        )

        chybajuce: list[str] = []
        if not partner:
            chybajuce.append("partner / odberateľ")
        if suma <= 0.0 and hodiny <= 0.0:
            chybajuce.append("suma alebo rozsah hodín")

        return {
            "pripravene_pre_fa": len(chybajuce) == 0 and fin["ok"],
            "chybajuce": chybajuce,
            "financne_chyby": fin["chyby"],
            "krajina": kraj,
            "mena": hlavicka["mena"],
            "entita": hlavicka["entita"],
            "idoklady_okruh": hlavicka["idoklady_okruh"],
        }

    def audit_request(
        self,
        surovy_text: str,
        hodiny: float,
        datum_obj: Any,
        service_type: str,
        krajina: str,
        hodiny_cesta: float = 0.0,
        km: float = 0.0,
        ubytovanie_eur: float = 0.0,
        odmena_eur: float = 0.0,
        min_hod_vynos: float | None = None,
        sadzba_cesta_eur: float | None = None,
        ulozit_log: bool = False,
        vynimka_potvrdena: bool = False,
        komplet_spracovane: bool = False,
        partner_nazov: str = "",
        ma_datum: bool = True,
        cas_zaciatku: Any = None,
        sluzba_od: Any = None,
        sluzba_do: Any = None,
        cesta_od: Any = None,
        cesta_do: Any = None,
        tam_a_spat: bool = False,
        spotreba_l_100km: float = 0.0,
        cena_paliva: float = 0.0,
        polozky_sluzieb: list[tuple[str, float, float]] | None = None,
    ) -> dict[str, Any]:
        den = _to_date(datum_obj)
        prahy = self._aktualne_prahy()
        t_lower = str(surovy_text or "").lower()
        serv_lower = str(service_type or "").lower()
        kombinovany_text = f"{t_lower} {serv_lower}".strip()

        # Viacriadkové položky služieb (ak sú zadané), inak hlavná služba + hodiny
        ciste_polozky: list[tuple[str, float, float]] = []
        if isinstance(polozky_sluzieb, list) and polozky_sluzieb:
            for naz_p, hod_p, sz_p in polozky_sluzieb:
                naz_c = str(naz_p or "").strip()
                hod_c = max(0.0, _num(hod_p, 0.0))
                sz_c = max(0.0, _num(sz_p, 0.0))
                if naz_c:
                    ciste_polozky.append((naz_c, hod_c, sz_c))

        hod_z_poloziek = round(sum(h for _, h, _ in ciste_polozky), 2) if ciste_polozky else 0.0
        suma_z_poloziek = round(sum(h * s for _, h, s in ciste_polozky), 2) if ciste_polozky else 0.0

        hod = max(0.0, hod_z_poloziek if ciste_polozky else _num(hodiny, 0.0))
        hod_cesta = max(0.0, _num(hodiny_cesta, 0.0))
        km_raw = max(0.0, _num(km, 0.0))
        km_val = round(km_raw * 2.0 if tam_a_spat else km_raw, 2)
        ubyt_val = max(0.0, _num(ubytovanie_eur, 0.0))
        odmena_val = max(0.0, suma_z_poloziek if ciste_polozky else _num(odmena_eur, 0.0))
        spotreba_val = max(0.0, _num(spotreba_l_100km, 0.0))
        cena_paliva_val = max(0.0, _num(cena_paliva, 0.0))

        kod_kraj = kod_krajiny(krajina or kombinovany_text)
        hlavicka_idok = zostav_hlavicku_idoklady(kod_kraj)
        info_kraj = LEGISLATIVA[kod_kraj]
        mena = hlavicka_idok["mena"]
        jurisdikcia_nazov = hlavicka_idok["entita"]

        kurz_val = max(1.0, _num(ziskaj_pravidlo("ekonomika.kurz_eur_czk", KURZ_EUR_CZK), KURZ_EUR_CZK))
        cfg_min_eur = float(prahy["min_hodinovy_vynos_eur"])
        cfg_cesta_eur = float(prahy["sadzba_cesta_hod_eur"])
        min_den_h = float(prahy["min_hodin_den"])
        ideal_min_h = float(prahy["ideal_min_hodin_den"])
        ideal_max_h = float(prahy["ideal_max_hodin_den"])
        max_den_h = float(prahy["max_hodin_den"])
        max_tyzden_h = float(prahy["max_hodin_tyzden"])

        predvolena_min_hod = round(cfg_min_eur * kurz_val, 2) if kod_kraj == "ČR" else round(cfg_min_eur, 2)
        predvolena_cesta_sadzba = round(cfg_cesta_eur * kurz_val, 2) if kod_kraj == "ČR" else round(cfg_cesta_eur, 2)
        min_vynos = _num(min_hod_vynos, predvolena_min_hod) if min_hod_vynos is not None else predvolena_min_hod
        sadzba_cesta = (
            _num(sadzba_cesta_eur, predvolena_cesta_sadzba)
            if sadzba_cesta_eur is not None
            else predvolena_cesta_sadzba
        )

        naklady_pravidla = vypocitaj_naklady(
            krajina=kod_kraj,
            sluzba=service_type or "Supervízia",
            hodiny_sluzby=hod,
            km_tam=km_val,
            spatocna=False,
        )

        warnings: list[str] = []
        chybajuce_udaje: list[str] = []
        requires_override = False

        partner_cisty = str(partner_nazov or "").strip()
        if not partner_cisty and not str(surovy_text or "").strip():
            chybajuce_udaje.append("partner / organizácia alebo text podnetu")
        elif not self.je_relevantny_podnet(kombinovany_text, ma_partnera=bool(partner_cisty)):
            warnings.append("Text podnetu nesúvisí priamo so supervíznou alebo výjazdovou praxou – overte zaradenie.")

        if not ma_datum:
            chybajuce_udaje.append("dátum akcie")
        if hod <= 0.0 and odmena_val <= 0.0:
            chybajuce_udaje.append("rozsah hodín alebo suma")
        elif hod <= 0.0:
            chybajuce_udaje.append("rozsah hodín")

        # Kontrola časového okna služby (ak je zadané Od - Do)
        t_sl_od = _to_time(sluzba_od)
        t_sl_do = _to_time(sluzba_do)
        trvanie_okna_sluzby = _trvanie_hodin_medzi_casmi(t_sl_od, t_sl_do)
        if trvanie_okna_sluzby is not None and hod > 0.0 and abs(trvanie_okna_sluzby - hod) > 0.55:
            warnings.append(
                f"Časové okno služby ({t_sl_od.strftime('%H:%M')}–{t_sl_do.strftime('%H:%M')} = {trvanie_okna_sluzby:g} h) sa líši od súčtu hodín ({hod:g} h)."
            )

        t_cesta_od = _to_time(cesta_od)
        t_cesta_do = _to_time(cesta_do)

        modalita = self.rozpoznaj_modalitu_supervizie(kombinovany_text)
        if ("supervízi" in kombinovany_text or "supervizi" in kombinovany_text) and not any(
            upresnenie in kombinovany_text
            for upresnenie in [
                "skupinov",
                "individuáln",
                "individualn",
                "reflektujúc",
                "debriefing",
                "manažérsk",
                "metodick",
                "vyhoreni",
                "etick",
                "trauma",
                "intervenci",
                "kouč",
            ]
        ):
            warnings.append("Upresnite typ supervízie (skupinová alebo individuálna).")

        harm = vyhodnot_harmonogram(den, hod, service_type, km_tam=km_val)
        for v in harm.get("varovania") or []:
            v_str = str(v)
            if v_str and v_str not in warnings:
                warnings.append(v_str)
        if harm.get("vyzaduje_vynimku"):
            requires_override = True

        if den.weekday() in self.HLAVNE_DNI and hod > 0.0:
            if hod > max_den_h:
                msg_max_d = f"Denný rozsah ({hod:g} h) prekračuje strop {max_den_h:g} h/deň."
                if msg_max_d not in warnings:
                    warnings.append(msg_max_d)
                requires_override = True
            elif hod < min_den_h:
                msg_min_d = f"Denný rozsah ({hod:g} h) je pod minimom {min_den_h:g} h (ideál {ideal_min_h:g}–{ideal_max_h:g} h)."
                if msg_min_d not in warnings:
                    warnings.append(msg_min_d)
            elif not (ideal_min_h <= hod <= ideal_max_h):
                msg_ideal = f"Denný rozsah ({hod:g} h) je mimo ideálneho pásma {ideal_min_h:g}–{ideal_max_h:g} h."
                if msg_ideal not in warnings:
                    warnings.append(msg_ideal)

        kapacita_info = self.skontroluj_tyzden_a_duplicity(
            datum_obj=den,
            lokalita=partner_cisty or surovy_text,
            service_type=service_type,
            nove_hodiny=hod,
        )
        if kapacita_info["mozna_duplicita"]:
            warnings.append(
                f"Možná duplicita: v okne ±{prahy['duplicita_okno_dni']} dňa okolo {den.isoformat()} už existuje zhodný záznam pre `{partner_cisty or surovy_text}`."
            )
            requires_override = True
        elif kapacita_info["paralelna_sluzba"]:
            warnings.append(
                f"Paralelný úkon: pre `{partner_cisty or surovy_text}` už existuje iná služba v danom okne – overte nadväznosť."
            )
        if kapacita_info["tyzden_hodiny"] > max_tyzden_h:
            warnings.append(
                f"Týždenné zaťaženie ({kapacita_info['tyzden_hodiny']:g} h) prekračuje hranicu psychohygieny ({max_tyzden_h:g} h/týždeň)."
            )
            requires_override = True

        je_kriza = je_krizovy_text(kombinovany_text)
        if je_kriza:
            msg_kriza = "Detekovaný krízový / akútny kontext – žiada vašu pozornosť (posledné slovo máte vy)."
            if msg_kriza not in warnings:
                warnings.append(msg_kriza)
            requires_override = True

        ekonomika = vypocitaj_spolocnu_ekonomiku(
            krajina=kod_kraj,
            suma_sluzby=odmena_val,
            hodiny_sluzby=hod,
            hodiny_cesty=hod_cesta,
            kilometre_spolu=km_val,
            ubytovanie=ubyt_val,
            spotreba_l_100km=spotreba_val if spotreba_val > 0.0 else None,
            cena_paliva=cena_paliva_val if cena_paliva_val > 0.0 else None,
            palivovy_rezim=True,
        )
        _ = sadzba_cesta
        naklady_palivo = float(ekonomika["naklad_km"])
        naklady_km = naklady_palivo
        naklady_ubytovanie = float(ekonomika["ubytovanie"])
        hodnota_casu_cesta = float(ekonomika["hodnota_casu_cesta"])
        naklady_spolu = float(ekonomika["priame_naklady"])
        spolu_hodiny = float(ekonomika["menovatel_hodin"])
        cisty_vynos = float(ekonomika["cisty_vynos"]) if odmena_val > 0 else 0.0
        realny_hod_vynos = float(ekonomika["realny_hod_vynos"]) if odmena_val > 0 else 0.0
        if KONTROLA_MIN_HODINOVEHO_VYNOSU:
            odporucany_doplatok = (
                round(max(0.0, (min_vynos * spolu_hodiny) - (cisty_vynos - hodnota_casu_cesta)), 2) if odmena_val > 0 else 0.0
            )
            if odmena_val > 0 and realny_hod_vynos < min_vynos:
                warnings.append(
                    f"Reálny hodinový výnos ({peniaze(realny_hod_vynos, mena)}/h) je pod cieľovou hranicou {peniaze(min_vynos, mena)}/h – "
                    f"odporúčaná úprava/doplatok: +{peniaze(odporucany_doplatok, mena)}."
                )
                requires_override = True
        else:
            odporucany_doplatok = 0.0

        spojenia = self.navrhni_spajanie_vyjazdov(
            den,
            partner_cisty or surovy_text,
            cas_zaciatku=cas_zaciatku or t_sl_od,
            hodiny=hod,
            cesta_od=t_cesta_od,
            cesta_do=t_cesta_do,
        )

        kluc_kontextu = f"{den.isoformat()}|{partner_cisty or surovy_text}|{service_type}|{kod_kraj}"
        efektivne_potvrdenie = self.je_vynimka_potvrdena(kluc_kontextu, bool(vynimka_potvrdena))
        efektivna_vynimka = bool(requires_override and not efektivne_potvrdenie)

        semafor = self.posud_prechod_zony(
            chybajuce_udaje=chybajuce_udaje,
            je_kriza=je_kriza and not efektivne_potvrdenie,
            vyzaduje_vynimku=efektivna_vynimka,
            vynimka_potvrdena=efektivne_potvrdenie,
            komplet_spracovane=bool(komplet_spracovane),
        )

        sadzba_sluzby = (
            round(sum(s for _, _, s in ciste_polozky) / len(ciste_polozky), 2)
            if ciste_polozky
            else HODINOVE_SADZBY[kod_kraj].get(service_type, 55.0 if kod_kraj == "SR" else 1400.0)
        )
        cas_okno_info = ""
        if t_sl_od and t_sl_do:
            cas_okno_info += f" | Služba: {t_sl_od.strftime('%H:%M')}–{t_sl_do.strftime('%H:%M')}"
        if t_cesta_od and t_cesta_do:
            cas_okno_info += f" | Cesta: {t_cesta_od.strftime('%H:%M')}–{t_cesta_do.strftime('%H:%M')}"

        role_reports: dict[str, list[str]] = {
            "manazer": [
                f"Režim dňa ({den.isoformat()}): denný strop {max_den_h:g} h (UT–ŠT min {min_den_h:g} h, ideál {ideal_min_h:g}–{ideal_max_h:g} h){cas_okno_info}."
            ],
            "psycholog_socialny": [
                f"Týždenné zaťaženie: {kapacita_info['tyzden_hodiny']:g} / {max_tyzden_h:g} h"
                f"{f' | Modalita: {modalita}' if modalita else ''}."
            ],
            "dispecer_trasy": (
                spojenia if spojenia else ["Žiadna kolízia trás; možno naplánovať samostatne alebo zreťaziť."]
            ),
            "ekonom": [
                f"iDoklady okruh: {hlavicka_idok['idoklady_okruh']} ({mena}) | Sadzba: {peniaze(sadzba_sluzby, mena)}/h | Km: {km_val:g} km."
            ],
            "etik_pravnik": [
                f"Entita: {jurisdikcia_nazov} | Posledné slovo pri výnimkách má super boss."
            ],
        }

        if ulozit_log:
            self._uloz_audit_log(
                jurisdikcia=jurisdikcia_nazov,
                eticky_status=semafor["zona"],
                pravny_status=hlavicka_idok["idoklady_okruh"],
                ekonomicky_status=f"Čistý: {peniaze(cisty_vynos, mena)} | Doplatok: +{peniaze(odporucany_doplatok, mena)}",
                psychologicky_status="KRÍZA / VÝNIMKA" if efektivna_vynimka else semafor["zona"],
                detaily=f"Zóna: {semafor['zona']} | Dátum: {den} | Služba: {service_type} | Hod: {hod}h | Km: {km_val}{cas_okno_info}",
            )
            if semafor["zona"] == ZONA_CERVENA or (je_kriza and not efektivne_potvrdenie):
                self._zapis_notifikaciu(
                    zona=semafor["zona"],
                    typ_udalosti="VALIDÁTOR – VÝNIMKA / KRÍZA",
                    titulok=f"{semafor['odznak']} {partner_cisty or service_type or 'Podnet'} ({kod_kraj})",
                    sprava=" ; ".join(warnings) if warnings else "Vyžaduje potvrdenie výnimky.",
                )

        return {
            "zona": semafor["zona"],
            "odznak": semafor["odznak"],
            "popis_zony": semafor["popis"],
            "poradie_zony": semafor["poradie"],
            "modalita": modalita,
            "chybajuce_udaje": chybajuce_udaje,
            "mozny_posun_do_zelenej": semafor["mozny_posun_do_zelenej"],
            "pripraveny_na_zelenu": semafor["mozny_posun_do_zelenej"],
            "pripraveny_pre_idoklady": semafor["mozny_posun_do_zelenej"],
            "potrebuje_super_bossa": semafor["potrebuje_super_bossa"],
            "idoklady_okruh": hlavicka_idok["idoklady_okruh"],
            "idoklady_hlavicka": hlavicka_idok,
            "requires_override": requires_override,
            "vynimka_potvrdena": efektivne_potvrdenie,
            "warnings": warnings,
            "role_reports": role_reports,
            "krajina": kod_kraj,
            "krajina_kod": kod_kraj,
            "entita": jurisdikcia_nazov,
            "krajina_zistena": jurisdikcia_nazov,
            "mena": mena,
            "kurz_eur_czk": kurz_val,
            "min_hod_vynos": min_vynos,
            "tyzden_hodiny": kapacita_info["tyzden_hodiny"],
            "mozna_duplicita": kapacita_info["mozna_duplicita"],
            "paralelna_sluzba": kapacita_info["paralelna_sluzba"],
            "km_efektivne": km_val,
            "naklady_palivo": naklady_palivo,
            "naklady_km": naklady_km,
            "naklady_ubytovanie": naklady_ubytovanie,
            "hodnota_casu_cesta": hodnota_casu_cesta,
            "naklady_spolu": naklady_spolu,
            "cisty_vynos": cisty_vynos,
            "realny_hod_vynos": realny_hod_vynos,
            "odporucany_doplatok": odporucany_doplatok,
            "spojenia": spojenia,
            "prahy": prahy,
            "summary": (
                f"{semafor['odznak']} {semafor['zona']} | {jurisdikcia_nazov} | "
                f"Čistý výnos: {peniaze(cisty_vynos, mena)}"
            ),
        }

    def vyhodnot_celok(self, zaznam: dict[str, Any] | None) -> dict[str, Any]:
        """
        Jednotný vstup pre dirigenta (dirigent.py / app.py) a všetky moduly (dopyty, výjazdy,
        fakturácia/iDoklady, vstupná brána, Google Kalendár).
        """
        d = zaznam if isinstance(zaznam, dict) else {}
        partner = str(
            d.get("organizacia") or d.get("odberatel") or d.get("miesto") or d.get("partner") or ""
        ).strip()
        text = str(d.get("text") or d.get("predmet") or d.get("popis") or d.get("poznamka") or partner).strip()
        sluzba = str(d.get("sluzba") or d.get("sluzby") or d.get("typ_sluzby") or "Supervízia").strip()
        krajina = str(d.get("krajina") or d.get("entita") or partner or text).strip()
        hodiny = _num(d.get("hodiny"), 0.0)
        km = _num(d.get("km"), 0.0)
        cesta_h = _num(d.get("hodiny_cesta") if "hodiny_cesta" in d else d.get("cas_cesta_h"), 0.0)
        ubyt = _num(d.get("ubytovanie_eur") if "ubytovanie_eur" in d else d.get("ubytovanie"), 0.0)
        odmena = _num(
            d.get("odmena_eur")
            if "odmena_eur" in d
            else (d.get("celkova_suma") if "celkova_suma" in d else d.get("suma_celkom")),
            0.0,
        )
        raw_datum = d.get("datum") or d.get("datum_akcie") or d.get("datum_zisteny")
        ma_datum = ako_datum(raw_datum) is not None

        return self.audit_request(
            surovy_text=text,
            hodiny=hodiny,
            datum_obj=raw_datum or dt.date.today(),
            service_type=sluzba,
            krajina=krajina,
            hodiny_cesta=cesta_h,
            km=km,
            ubytovanie_eur=ubyt,
            odmena_eur=odmena,
            ulozit_log=bool(d.get("ulozit_log", False)),
            vynimka_potvrdena=bool(d.get("vynimka_potvrdena")),
            komplet_spracovane=bool(d.get("komplet_spracovane")),
            partner_nazov=partner,
            ma_datum=ma_datum,
            cas_zaciatku=d.get("cas_zaciatku") or d.get("zaciatok") or d.get("sluzba_od"),
            sluzba_od=d.get("sluzba_od"),
            sluzba_do=d.get("sluzba_do"),
            cesta_od=d.get("cesta_od"),
            cesta_do=d.get("cesta_do"),
            tam_a_spat=bool(d.get("tam_a_spat", False)),
            spotreba_l_100km=_num(d.get("spotreba_l_100km"), 0.0),
            cena_paliva=_num(d.get("cena_paliva"), 0.0),
            polozky_sluzieb=d.get("polozky_sluzieb"),
        )

    def balicek_pre_dirigenta(self, zaznamy: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Pripraví prehľadný súhrn pre dirigenta naprieč 4 zónami a iDokladmi SR/ČR."""
        polozky = [z for z in (zaznamy or []) if isinstance(z, dict)]
        vyhodnotenia = [self.vyhodnot_celok(p) for p in polozky]
        pocty = {
            ZONA_CERVENA: sum(1 for v in vyhodnotenia if v["zona"] == ZONA_CERVENA),
            ZONA_ORANZOVA: sum(1 for v in vyhodnotenia if v["zona"] == ZONA_ORANZOVA),
            ZONA_ZLTA: sum(1 for v in vyhodnotenia if v["zona"] == ZONA_ZLTA),
            ZONA_ZELENA: sum(1 for v in vyhodnotenia if v["zona"] == ZONA_ZELENA),
        }
        vsetky_spojenia: list[str] = []
        for v in vyhodnotenia:
            vsetky_spojenia.extend(v.get("spojenia") or [])

        return {
            "pocty_zon": pocty,
            "vyzaduju_super_bossa": pocty[ZONA_CERVENA] + pocty[ZONA_ORANZOVA],
            "odporucane_zretazenia": list(dict.fromkeys(vsetky_spojenia)),
            "idoklady_okruhy": {
                "SR": zostav_hlavicku_idoklady("SR"),
                "ČR": zostav_hlavicku_idoklady("ČR"),
            },
        }

    def je_kompletne(self, org_val: Any, hodiny_val: Any) -> bool:
        """Spätná kompatibilita pre overenie úplnosti záznamu."""
        org_str = str(org_val or "").strip()
        if not org_str or org_str == "-- Vyberte zo zoznamu --":
            return False
        if _num(hodiny_val, 0.0) <= 0:
            return False
        return True

    def skontroluj(self, polia: dict[str, Any] | None) -> tuple[bool, str]:
        """Spätná kompatibilita pre jednoduchú validáciu dopytu / záznamu."""
        data = polia if isinstance(polia, dict) else {}
        partner = str(
            data.get("organizacia")
            or data.get("org")
            or data.get("odberatel")
            or data.get("miesto")
            or data.get("partner")
            or ""
        ).strip()
        text = str(
            data.get("text") or data.get("predmet") or data.get("popis") or data.get("poznamka") or ""
        ).strip()
        hodiny = _num(data.get("hodiny"), 0.0)
        suma = _num(
            data.get("celkova_suma") if "celkova_suma" in data else data.get("suma_celkom"),
            0.0,
        )
        km = _num(data.get("km"), 0.0)
        kraj = str(data.get("krajina") or data.get("entita") or partner or text).strip()
        mena = str(data.get("mena") or "")

        if not partner and not text:
            return False, "Chýba partner / organizácia alebo popis dopytu."
        if hodiny <= 0.0 and suma <= 0.0:
            return False, "Doplňte počet hodín alebo sumu."
        fin = self.over_financnu_integritu(
            krajina=kraj,
            mena=mena,
            suma=suma,
            hodiny=hodiny,
            km=km,
        )
        if not fin["ok"]:
            return False, " ; ".join(fin["chyby"])
        return True, "Údaje sú v poriadku."


def _prve_neprazdne(data: dict[str, Any], *kluce: str) -> Any:
    for kluc in kluce:
        if kluc not in data:
            continue
        hodnota = data.get(kluc)
        if hodnota is None:
            continue
        if isinstance(hodnota, str) and not hodnota.strip():
            continue
        return hodnota
    return None


def _ako_bool_true(hodnota: Any) -> bool:
    """Schválenie platí iba pri striktnom True (Streamlit checkbox / explicitný príznak)."""
    return hodnota is True


def normalizuj_objednavku(obj: dict[str, Any] | None) -> dict[str, Any]:
    """Zjednotí vstupné kľúče na zdieľaný slovník objednávka."""
    data = obj if isinstance(obj, dict) else {}
    partner = str(
        _prve_neprazdne(data, "partner", "organizacia", "org", "odberatel", "miesto") or ""
    ).strip()
    miesto = str(_prve_neprazdne(data, "miesto", "partner", "organizacia", "org") or partner).strip()
    sluzba = str(
        _prve_neprazdne(data, "sluzba", "sluzby", "typ_sluzby", "service_type") or ""
    ).strip()
    datum_raw = _prve_neprazdne(data, "datum", "datum_akcie", "datum_zisteny")
    surovy_pre_datum = str(
        _prve_neprazdne(data, "surovy_text", "text", "predmet", "popis", "poznamka") or ""
    ).strip()
    datum_obj = ako_datum(datum_raw) or najdi_datum_v_texte(datum_raw) or najdi_datum_v_texte(surovy_pre_datum)
    krajina_zdroj = _prve_neprazdne(data, "krajina", "entita", "miesto", "partner") or partner or miesto
    krajina = kod_krajiny(krajina_zdroj)
    mena_raw = str(_prve_neprazdne(data, "mena") or "").strip().upper()
    if mena_raw in {"CZK", "KČ", "KC"}:
        mena = "CZK"
    elif mena_raw in {"EUR", "€"}:
        mena = "EUR"
    else:
        mena = "CZK" if krajina == "ČR" else "EUR"
    hodiny = _num(_prve_neprazdne(data, "hodiny"), 0.0)
    km = _num(_prve_neprazdne(data, "km", "km_tam"), 0.0)
    surovy_text = str(
        _prve_neprazdne(data, "surovy_text", "text", "predmet", "popis", "poznamka") or ""
    ).strip()
    cas = _prve_neprazdne(data, "cas", "cas_zaciatku", "zaciatok", "sluzba_od")
    schvalene = _ako_bool_true(data.get("schvalene_clovekom"))
    return {
        "partner": partner,
        "miesto": miesto,
        "sluzba": sluzba,
        "datum": datum_obj.isoformat() if datum_obj is not None else "",
        "datum_raw": datum_raw,
        "hodiny": hodiny,
        "km": km,
        "krajina": krajina,
        "mena": mena,
        "cas": str(cas).strip() if cas is not None else "",
        "surovy_text": surovy_text,
        "schvalene_clovekom": schvalene,
        "poznamka": str(data.get("poznamka") or "").strip(),
    }


def skontroluj_objednavku(obj: dict[str, Any] | None) -> dict[str, Any]:
    """
    Deterministická kontrola objednávky bez LLM a bez zápisu do databázy.

    Kontroluje chýbajúce polia, pravidlo piatok Home Office / víkend
    a vyžaduje ručné schválenie (schvalene_clovekom is True), keď je výnimka.
    Streamlit má zobraziť checkbox, keď vyzaduje_rucne_schvalenie je True.
    """
    objednavka = normalizuj_objednavku(obj)
    chybajuce: list[str] = []
    varovania: list[str] = []

    if not objednavka["partner"]:
        chybajuce.append("partner")
    if not objednavka["sluzba"]:
        chybajuce.append("sluzba")
    if not objednavka["datum"]:
        if objednavka.get("datum_raw"):
            chybajuce.append("datum")
            varovania.append("Dátum nie je zrozumiteľný. Použite napríklad 22.12.2026.")
        else:
            chybajuce.append("datum")
    if objednavka["hodiny"] <= 0.0:
        chybajuce.append("hodiny")
    if objednavka["hodiny"] < 0.0 or objednavka["km"] < 0.0:
        varovania.append("Hodiny ani kilometre nesmú byť záporné.")
        if "hodiny" not in chybajuce:
            chybajuce.append("hodiny")

    ocakavana_mena = "CZK" if objednavka["krajina"] == "ČR" else "EUR"
    zadana_mena = str((obj or {}).get("mena") or "").strip().upper()
    if zadana_mena in {"KČ", "KC"}:
        zadana_mena = "CZK"
    if zadana_mena in {"€"}:
        zadana_mena = "EUR"
    mena_nesedi = bool(zadana_mena and zadana_mena != ocakavana_mena)
    if mena_nesedi:
        varovania.append(
            f"Mena nesedí s krajinou: pre {objednavka['krajina']} má byť {ocakavana_mena}, zadané je {zadana_mena}."
        )

    datum_obj = ako_datum(objednavka["datum"]) if objednavka["datum"] else None
    je_piatok_home_office = False
    je_pondelok_home_office = False
    je_vikend = False
    vyzaduje_vynimku = bool(mena_nesedi)
    pravidla_dna: dict[str, Any] = {
        "vyzaduje_vynimku": False,
        "varovania": [],
        "den_tyzdna": None,
        "den_nazov": "",
    }

    if datum_obj is not None:
        den_tyzdna = datum_obj.weekday()
        dni = ("pondelok", "utorok", "streda", "štvrtok", "piatok", "sobota", "nedeľa")
        je_piatok_home_office = den_tyzdna == 4
        je_pondelok_home_office = den_tyzdna == 0
        je_vikend = den_tyzdna in {5, 6}
        pravidla_dna["den_tyzdna"] = den_tyzdna
        pravidla_dna["den_nazov"] = dni[den_tyzdna]
        harm = vyhodnot_harmonogram(
            datum_obj,
            objednavka["hodiny"],
            objednavka["sluzba"],
            km_tam=objednavka["km"],
            krajina=objednavka["krajina"],
        )
        for v in harm.get("varovania") or []:
            v_str = str(v).strip()
            if v_str and v_str not in varovania:
                varovania.append(v_str)
        vyzaduje_vynimku = bool(harm.get("vyzaduje_vynimku"))
        pravidla_dna["vyzaduje_vynimku"] = vyzaduje_vynimku
        pravidla_dna["varovania"] = list(harm.get("varovania") or [])

        if je_piatok_home_office:
            msg_piatok = "Piatok je vyhradený na prácu z domu. Výjazd alebo odchýlka vyžaduje vaše ručné schválenie."
            if msg_piatok not in varovania:
                varovania.append(msg_piatok)
            vyzaduje_vynimku = True
        if je_vikend:
            text_sluzby = f"{objednavka['sluzba']} {objednavka['surovy_text']}".lower()
            povolene_vikend = any(
                k in text_sluzby for k in ("supervíz", "superviz", "vzdeláv", "vzdelav", "kurz", "kríz", "kriz")
            )
            if not povolene_vikend:
                msg_vikend = "Víkend je otvorený len pre vzdelávanie, supervíziu alebo krízu. Iná služba vyžaduje ručné schválenie."
                if msg_vikend not in varovania:
                    varovania.append(msg_vikend)
                vyzaduje_vynimku = True

    if mena_nesedi:
        vyzaduje_vynimku = True

    schvalene = bool(objednavka["schvalene_clovekom"])
    vyzaduje_rucne_schvalenie = bool(vyzaduje_vynimku and not schvalene)
    kompletna = len(chybajuce) == 0
    mena_nesedi = any("Mena nesedí" in v for v in varovania)
    ok = bool(kompletna and not vyzaduje_rucne_schvalenie and not mena_nesedi)

    if not kompletna:
        zona = ZONA_ORANZOVA
    elif vyzaduje_rucne_schvalenie:
        zona = ZONA_CERVENA
    elif vyzaduje_vynimku and schvalene:
        zona = ZONA_ZLTA
    else:
        zona = ZONA_ZELENA

    return {
        "ok": ok,
        "kompletna": kompletna,
        "chybajuce": chybajuce,
        "chybajuce_udaje": list(chybajuce),
        "varovania": varovania,
        "warnings": list(varovania),
        "vyzaduje_vynimku": vyzaduje_vynimku,
        "vyzaduje_rucne_schvalenie": vyzaduje_rucne_schvalenie,
        "schvalene_clovekom": schvalene,
        "ui_rucne_schvalenie": {
            "zobrazit_checkbox": vyzaduje_rucne_schvalenie,
            "kluc": "schvalene_clovekom",
            "popis": "Potvrdzujem objednávku ručne. Posledné slovo mám ja.",
        },
        "mena_ocakavana": ocakavana_mena,
        "popisy_chybajucich": {
            "partner": "partner alebo miesto",
            "sluzba": "typ služby",
            "datum": "dátum",
            "hodiny": "počet hodín",
        },
        "je_piatok_home_office": je_piatok_home_office,
        "je_pondelok_home_office": je_pondelok_home_office,
        "je_vikend": je_vikend,
        "pravidla_dna": pravidla_dna,
        "zona": zona,
        "odznak": ZONA_ODZNAK.get(zona, ""),
        "objednavka": objednavka,
        "missing_fields": list(chybajuce),
        "ambiguity_flags": (
            (["NEJASNY_DATUM"] if objednavka.get("datum_raw") and not objednavka.get("datum") else [])
            + (["MENA_NESEDI"] if mena_nesedi else [])
            + (["CHYBA_KRAJINA"] if not str((obj or {}).get("krajina") or "").strip() else [])
        ),
        "konflikty": (
            (["PIATOK_HOME_OFFICE"] if je_piatok_home_office else [])
            + (["VIKEND"] if je_vikend else [])
            + (["MENA_KRAJINA"] if mena_nesedi else [])
        ),
        "stav": (
            "HOLD"
            if chybajuce
            else (
                "REVIEW_REQUIRED"
                if (je_piatok_home_office or je_vikend or mena_nesedi)
                else "OK"
            )
        ),
        "hold": bool(chybajuce),
    }


def skontroluj_zaznam(zaznam: dict[str, Any] | None) -> dict[str, Any]:
    """Spätná kompatibilita pre moduly, ktoré importujú skontroluj_zaznam."""
    return skontroluj_objednavku(zaznam)


__all__ = [
    "EtienAsistentValidator",
    "PRAHY_VALIDATORA",
    "SUPERVIZNE_MODALITY_MAP",
    "ZONA_CERVENA",
    "ZONA_ORANZOVA",
    "ZONA_ZLTA",
    "ZONA_ZELENA",
    "ZONA_ODZNAK",
    "ZONA_POPIS",
    "ZONA_PORADIE",
    "normalizuj_objednavku",
    "skontroluj_objednavku",
    "skontroluj_zaznam",
]
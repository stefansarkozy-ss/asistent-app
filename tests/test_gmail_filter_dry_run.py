# Gmail filter, dry-run bez štítku a citlivostná brána. Žiadne živé Gmail volanie.
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from moduly.gmail_filter_modul import (
    GMAIL_QUERY,
    LABEL_SPRACOVANE,
    PRAZDNA_SCHRANKA,
    oznac_spracovane,
    skontroluj_schranku,
    spracuj_spravu_dry_run,
)


class FakeGmailKlient:
    def __init__(self, spravy: list[dict] | None = None, stitky: list[str] | None = None) -> None:
        self.spravy = list(spravy or [])
        self.stitky = list(stitky or ["INBOX"])
        self.posledny_query = ""
        self.vytvorene_stitky: list[str] = []
        self.pridelene: list[tuple[str, str]] = []

    def vyhladaj(self, query: str) -> list[dict]:
        self.posledny_query = query
        return list(self.spravy)

    def zoznam_stitkov(self) -> list[str]:
        return list(self.stitky)

    def vytvor_stitok(self, nazov: str) -> None:
        self.vytvorene_stitky.append(nazov)
        self.stitky.append(nazov)

    def pridaj_stitok(self, message_id: str, nazov: str) -> None:
        self.pridelene.append((message_id, nazov))


class GmailFilterDryRunTests(unittest.TestCase):
    def test_filter_pouziva_jednu_zalozku(self) -> None:
        klient = FakeGmailKlient(
            [
                {
                    "id": "m1",
                    "odosielatel": "Centrum Trnava",
                    "predmet": "Supervízia v marci",
                    "datum": "2026-12-26",
                    "text": "Dobrý deň, prosíme o supervíziu v marci.",
                }
            ]
        )
        vysledok = skontroluj_schranku(klient, dry_run=True)
        self.assertEqual(klient.posledny_query, GMAIL_QUERY)
        self.assertIn("in:inbox -label:Etien/Spracované", GMAIL_QUERY)
        self.assertIn("-label:Etien/Fakturacia", GMAIL_QUERY)
        self.assertIn("-label:Etien/Citlive", GMAIL_QUERY)
        self.assertTrue(GMAIL_QUERY.startswith("in:inbox -label:Etien/Spracované"))
        self.assertIn("-category:promotions", GMAIL_QUERY)
        self.assertIn("-category:social", GMAIL_QUERY)
        self.assertIn("-category:forums", GMAIL_QUERY)
        self.assertIn("-from:noreply", GMAIL_QUERY)
        self.assertEqual(vysledok.get("query"), GMAIL_QUERY)
        self.assertEqual(vysledok.get("pocet"), 1)

    def test_dry_run_neprideli_stitok_ani_nevytvori_label(self) -> None:
        klient = FakeGmailKlient(
            [
                {
                    "id": "m2",
                    "odosielatel": "Škola",
                    "predmet": "Termín",
                    "datum": "2026-12-26",
                    "text": "Individuálna supervízia online SR 12.1.2027.",
                }
            ]
        )
        vysledok = skontroluj_schranku(klient, dry_run=True)
        self.assertTrue(vysledok.get("dry_run"))
        self.assertFalse(vysledok.get("stitky_pridelene"))
        self.assertFalse(vysledok.get("stitok_vytvoreny"))
        self.assertEqual(klient.pridelene, [])
        self.assertEqual(klient.vytvorene_stitky, [])
        blok = oznac_spracovane(["m2"], klient, potvrdene_clovekom=True, dry_run=True)
        self.assertTrue(blok.get("blocked"))
        self.assertEqual(klient.pridelene, [])
        self.assertEqual(klient.vytvorene_stitky, [])

    def test_stitok_az_po_potvrdeni_a_mimo_dry_run(self) -> None:
        klient = FakeGmailKlient(stitky=["INBOX"])
        bez_podpisu = oznac_spracovane(["m3"], klient, potvrdene_clovekom=False, dry_run=False)
        self.assertTrue(bez_podpisu.get("blocked"))
        self.assertEqual(klient.vytvorene_stitky, [])
        hotovo = oznac_spracovane(["m3"], klient, potvrdene_clovekom=True, dry_run=False)
        self.assertTrue(hotovo.get("ok"))
        self.assertEqual(klient.vytvorene_stitky, [LABEL_SPRACOVANE])
        self.assertEqual(klient.pridelene, [("m3", LABEL_SPRACOVANE)])

    def test_citliva_sprava_nejde_do_cloudu_ani_dopytov(self) -> None:
        with patch("sekretarka._volaj_gemini") as gemini, patch("databaze.vloz_dopyt") as vloz, patch(
            "moduly.outbox_modul.zarad_job"
        ) as outbox:
            vysledok = spracuj_spravu_dry_run(
                {
                    "id": "m4",
                    "odosielatel": "Centrum",
                    "predmet": "Posudok",
                    "datum": "2026-12-26",
                    "text": "Posudok k dieťaťu klienta, r.č. 850101/1234.",
                }
            )
        self.assertTrue(vysledok.get("odmietnute"))
        self.assertEqual(vysledok.get("predmet"), "")
        self.assertEqual(vysledok.get("odosielatel"), "")
        gemini.assert_not_called()
        vloz.assert_not_called()
        outbox.assert_not_called()

    def test_prazdna_schranka_vrati_jednu_vetu(self) -> None:
        vysledok = skontroluj_schranku(FakeGmailKlient([]), dry_run=True)
        self.assertEqual(vysledok.get("sprava"), PRAZDNA_SCHRANKA)
        self.assertEqual(vysledok.get("vlakna"), [])

    def test_newsletter_sa_odfiltruje(self) -> None:
        klient = FakeGmailKlient(
            [
                {
                    "id": "n1",
                    "odosielatel": "noreply@example.com",
                    "predmet": "Newsletter",
                    "datum": "2026-12-26",
                    "text": "Akcia",
                    "headers": {"List-Unsubscribe": "<mailto:off@example.com>"},
                }
            ]
        )
        vysledok = skontroluj_schranku(klient, dry_run=True)
        self.assertEqual(vysledok.get("sprava"), PRAZDNA_SCHRANKA)
        self.assertEqual(vysledok.get("pocet"), 0)
        self.assertEqual(vysledok.get("vlakna"), [])
        mimo = vysledok.get("mimo_dopytov") or []
        self.assertEqual(len(mimo), 1)
        self.assertEqual(mimo[0].get("dovod"), "šum: marketing")
        self.assertEqual(mimo[0].get("navrh_odpovede"), "")

    def test_supervizia_hlasi_chybajuce_udaje(self) -> None:
        vysledok = spracuj_spravu_dry_run(
            {
                "id": "m5",
                "odosielatel": "Centrum Nitra",
                "predmet": "Supervízia v marci",
                "datum": "2026-12-26",
                "text": "Dobrý deň, potrebujeme supervíziu v marci.",
            }
        )
        self.assertIn("skupinová vs. individuálna", vysledok.get("chybajuce_udaje") or [])
        self.assertIn("online vs. výjazd", vysledok.get("chybajuce_udaje") or [])
        self.assertIn("SR/ČR", vysledok.get("chybajuce_udaje") or [])
        self.assertIn("Dôvera – Istota – Bezpečie", vysledok.get("navrh_odpovede") or "")
        self.assertIn("Po–Pi 09:00–18:00", vysledok.get("navrh_odpovede") or "")
        self.assertNotIn("potvrdzujem termín", (vysledok.get("navrh_odpovede") or "").lower())

    def test_hlavny_tok_nema_fa_ani_cervene_citlive_a_nacitava_raz(self) -> None:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "app.py"), encoding="utf-8") as subor:
            zdroj = subor.read()
        self.assertNotIn("Fakturácia / administratíva", zdroj)
        self.assertNotIn("Citlivé / mimo AI", zdroj)
        self.assertNotIn("Tvrdá stopka Etien/Citlive", zdroj)
        self.assertIn("gmail_dry_run_nacitane", zdroj)
        self.assertIn("compact-section-title\">E-maily", zdroj)
        self.assertIn("compact-section-title\">Dopyty", zdroj)
        self.assertIn("Skontrolovať e-maily", zdroj)
        self.assertIn("Načítať záznam", zdroj)
        self.assertIn("Prebieha kontrola e-mailov…", zdroj)
        self.assertNotIn('st.spinner("Prebieha kontrola e-mailov…")', zdroj)
        self.assertIn("skontroluj_schranku(dry_run=False)", zdroj)
        self.assertIn('key="inbox_dopyty_grid"', zdroj)
        self.assertIn("st.columns(\n                [1.2, 1.8, 2.2]", zdroj)
        self.assertIn('vertical_alignment="center"', zdroj)
        self.assertIn("email-check-status", zdroj)
        self.assertIn("db-query-badge db-query-badge-idle email-check-status", zdroj)
        self.assertIn("Krajina / región", zdroj)
        self.assertIn('key="btn_krajina_sr"', zdroj)
        self.assertIn('key="btn_krajina_cz"', zdroj)
        self.assertIn("_nastav_krajinu_rychlo", zdroj)
        self.assertIn("Organizácia / partner", zdroj)
        self.assertIn("Mesto / obec", zdroj)
        self.assertIn('key="form_miesto_akcie"', zdroj)
        datum_idx = zdroj.find('date_input("Dátum akcie"')
        cas_idx = zdroj.find('key="time_row_box"')
        sluzba_idx = zdroj.find('key="service_rows_block"')
        kontakt_idx = zdroj.find('text_input("Kontakt e-mail"')
        km_idx = zdroj.find('number_input(\n            "Kilometre (km)"')
        self.assertGreater(datum_idx, 0)
        self.assertGreater(cas_idx, datum_idx)
        self.assertGreater(sluzba_idx, cas_idx)
        self.assertGreater(kontakt_idx, sluzba_idx)
        self.assertGreater(km_idx, kontakt_idx)
        self.assertNotIn('key="cez_panel"', zdroj)
        self.assertNotIn('"+ Cez"', zdroj)
        self.assertIn("max-width: 100% !important", zdroj)
        self.assertNotIn("Odsúhlasujem vyplnený formulár", zdroj)
        self.assertNotIn("Detail problému", zdroj)
        self.assertIn("Začiatok služby", zdroj)
        self.assertIn("Koniec služby", zdroj)
        self.assertIn("Odchod", zdroj)
        self.assertIn("Návrat", zdroj)
        self.assertIn("Úprava ceny za čas na ceste", zdroj)
        self.assertNotIn("Úprava / korekcia sumy", zdroj)
        self.assertIn("Čas na ceste tam+späť (h)", zdroj)
        self.assertIn("➕ Pridať ďalšiu službu", zdroj)
        self.assertIn("def _vykresli_riadok_sluzby(", zdroj)
        self.assertIn("on_click=_odstran_riadok_sluzby", zdroj)
        self.assertIn("def _krok_ceny_za_hodinu(", zdroj)
        self.assertIn("return 50.0 if str(kraj_kod or \"\") == \"ČR\" else 5.0", zdroj)
        self.assertIn("[2.3, 0.85, 1.1, 1.0, 0.42]", zdroj)
        self.assertIn("vertical_alignment=\"bottom\"", zdroj)
        self.assertIn("wrap=True", zdroj)
        self.assertNotIn("[2.5, 0.9, 1.15, 1.05]", zdroj)
        self.assertIn("Tam a späť (×2)", zdroj)
        self.assertIn("Úprava výpočtu, palivo, cena a spotreba", zdroj)
        self.assertIn("Štart výjazdu:", zdroj)
        self.assertIn('setdefault("form_vychodisko", "Bratislava")', zdroj)
        self.assertNotIn("Rýchle predvoľby SR / CZ", zdroj)
        self.assertNotIn("Cieľ / partner / región", zdroj)
        self.assertNotIn("Východisko (štart)", zdroj)
        self.assertNotIn('selectbox(\n            "Krajina"', zdroj)
        self.assertNotIn('k3.text_input("Miesto"', zdroj)
        self.assertNotIn('st.subheader("E-maily")', zdroj)
        self.assertNotIn('st.subheader("Dopyty")', zdroj)
        self.assertNotIn("st.info(gmail_sprava)", zdroj)
        self.assertNotIn("Hľadať záznam", zdroj)
        self.assertNotIn("Miesto, služba, dátum", zdroj)
        self.assertNotIn("Filter stavu", zdroj)
        self.assertNotIn("Hľadať dopyt", zdroj)
        self.assertNotIn("Počet riadkov", zdroj)
        self.assertIn('key="dopyty_akcne_riadky"', zdroj)
        self.assertIn("dopyt-akcia-suhrn", zdroj)
        self.assertIn('btn_dopyt_otvor_', zdroj)
        self.assertIn('btn_dopyt_command_', zdroj)
        self.assertIn('btn_dopyt_vymaz_', zdroj)
        self.assertIn("Potvrdiť", zdroj)
        self.assertIn("dopyt_vymaz_pending_id", zdroj)
        self.assertIn("Hromadný prehľad dopytov", zdroj)
        self.assertNotIn('selectbox("ID dopytu"', zdroj)
        self.assertNotIn("Spracovanie / prenos / vymazanie vybraného dopytu", zdroj)
        self.assertNotIn("st.dataframe(df_q", zdroj)
        mostik_idx = zdroj.find('elif "Veliteľský mostík" in menu:')
        diag_idx = zdroj.find('elif "Systém & Diagnostika" in menu:')
        self.assertGreater(mostik_idx, 0)
        self.assertGreater(diag_idx, 0)
        self.assertLess(diag_idx, mostik_idx)
        diag_blok = zdroj[diag_idx:mostik_idx]
        mostik_blok = zdroj[mostik_idx:]
        self.assertIn("db_query_index_stav", diag_blok)
        self.assertIn("Hromadný prehľad dopytov", diag_blok)
        self.assertNotIn("st.caption(index_stav)", mostik_blok)
        self.assertNotIn("Index: FTS5", mostik_blok)
        self.assertNotIn("q_stav_select", zdroj)
        self.assertNotIn("q_limit_num", zdroj)
        self.assertNotIn("Gmail dry-run", zdroj)
        self.assertNotIn("Filter: in:inbox", zdroj)
        self.assertNotIn("Skontrolovať Gmail (dry-run)", zdroj)
        self.assertIn("GMAIL_QUERY", zdroj)
        self.assertIn("GMAIL_AUTO_TIMEOUT_S", zdroj)
        self.assertIn("_gmail_auto_kontrola", zdroj)
        self.assertIn("vlakno.join", zdroj)
        self.assertIn('st.session_state["gmail_dry_run_nacitane"] = True', zdroj)
        self.assertIn("gmail_ui_pripravene", zdroj)
        self.assertIn("_gmail_dokonci_uvodnu_kontrolu", zdroj)
        mostik_idx_gmail = zdroj.find('elif "Veliteľský mostík" in menu:')
        formular_idx = zdroj.find('date_input("Dátum akcie"')
        auto_volanie_idx = zdroj.find("_gmail_dokonci_uvodnu_kontrolu()", mostik_idx_gmail)
        tlacidlo_idx = zdroj.find("skontrolovat_emaily = st.button(")
        self.assertGreater(mostik_idx_gmail, 0)
        self.assertGreater(tlacidlo_idx, mostik_idx_gmail)
        self.assertGreater(formular_idx, tlacidlo_idx)
        self.assertGreater(auto_volanie_idx, formular_idx)
        auto_def_idx = zdroj.find("def _gmail_dokonci_uvodnu_kontrolu()")
        auto_blok = zdroj[auto_def_idx:zdroj.find("def _zobraz_blok_vynimky")]
        self.assertIn("try:", auto_blok)
        self.assertIn("except Exception:", auto_blok)
        self.assertNotIn("st.spinner", auto_blok)
        self.assertIn("Prebieha kontrola e-mailov…", auto_blok)
        self.assertLess(
            auto_blok.find('st.session_state["gmail_dry_run_nacitane"] = True'),
            auto_blok.find("_gmail_auto_kontrola()"),
        )
        self.assertIn("Gmail pripojenie", zdroj)
        self.assertIn("gmail_secrets_hladane_kluce", zdroj)
        self.assertIn("refresh_token", zdroj)
        with open(os.path.join(koren, "moduly", "gmail_filter_modul.py"), encoding="utf-8") as gmail_subor:
            gmail_zdroj = gmail_subor.read()
        self.assertIn("-label:Etien/Fakturacia", gmail_zdroj)
        self.assertIn("Etien/Spracované", gmail_zdroj)
        self.assertIn("Etien/Citlive", gmail_zdroj)
        self.assertIn('"gmail_token"', gmail_zdroj)
        self.assertIn('"google_oauth"', gmail_zdroj)
        self.assertIn('"GMAIL_TOKEN_JSON"', gmail_zdroj)
        self.assertIn('"ETIEN_GMAIL_TOKEN_JSON"', gmail_zdroj)
        self.assertIn('"gmail_credentials"', gmail_zdroj)
        self.assertIn("_obnov_gmail_credentials_v_pamati", gmail_zdroj)
        self.assertNotIn("creds.to_json()", gmail_zdroj)


if __name__ == "__main__":
    unittest.main()

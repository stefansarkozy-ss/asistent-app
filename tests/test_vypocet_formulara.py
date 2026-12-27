# Regresia výpočtu formulára: km ×2 raz, časy služieb, Spolu, meny, starý záznam bez cez.
from __future__ import annotations

import unittest

from pravidla import (
    KM_TAM,
    km_efektivne,
    km_tam_jednosmerne,
    km_zo_stareho_zaznamu,
    sadzba_cesty_za_hodinu,
    uprava_ceny_casu_cesty_z_hodnoty,
    vypocitaj_sucet_formulara,
)
from uctovnicka import vypocitaj_vyuctovanie
from validator import EtienAsistentValidator


class TestKmTamASpat(unittest.TestCase):
    def test_zapnute_nasobi_presne_raz(self) -> None:
        self.assertEqual(km_efektivne(80.0, True), 160.0)
        self.assertEqual(km_tam_jednosmerne("Piešťany"), 80.0)
        self.assertEqual(km_efektivne(km_tam_jednosmerne("Piešťany"), True), float(KM_TAM["piešťany"]))

    def test_vypnute_necha_jednosmernu_vzdialenost(self) -> None:
        self.assertEqual(km_efektivne(80.0, False), 80.0)
        zap = vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 6.0, 55.0)],
            km_zadane=80.0,
            tam_a_spat=True,
            hodiny_cesty=2.5,
            spotreba_l_100km=8.3,
            cena_paliva=1.80,
            krajina="SR",
        )
        vyp = vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 6.0, 55.0)],
            km_zadane=80.0,
            tam_a_spat=False,
            hodiny_cesty=2.5,
            spotreba_l_100km=8.3,
            cena_paliva=1.80,
            krajina="SR",
        )
        self.assertEqual(zap["km_spolu"], 160.0)
        self.assertEqual(vyp["km_spolu"], 80.0)
        self.assertAlmostEqual(zap["suma_km"], round((160.0 / 100.0) * 8.3 * 1.80, 2))
        self.assertAlmostEqual(vyp["suma_km"], round((80.0 / 100.0) * 8.3 * 1.80, 2))
        self.assertNotAlmostEqual(zap["suma_km"], round((320.0 / 100.0) * 8.3 * 1.80, 2))
        self.assertEqual(zap["rozdiel"], 0.0)
        self.assertEqual(vyp["rozdiel"], 0.0)

    def test_validator_nedoplni_druhe_nasobenie(self) -> None:
        vys = EtienAsistentValidator().audit_request(
            surovy_text="Piešťany supervízia individuálna",
            hodiny=6.0,
            datum_obj="2026-12-22",
            service_type="Individuálna supervízia (SI)",
            krajina="SR",
            hodiny_cesta=2.5,
            km=80.0,
            tam_a_spat=True,
            odmena_eur=330.0,
            ulozit_log=False,
            partner_nazov="Piešťany",
            ma_datum=True,
            spotreba_l_100km=8.3,
            cena_paliva=1.80,
        )
        self.assertEqual(float(vys["km_efektivne"]), 160.0)


class TestSluzbyACasCesty(unittest.TestCase):
    def test_tri_sluzby_oddelene_od_casu_cesty(self) -> None:
        polozky = [
            ("Skupinová supervízia (SS)", 6.0, 55.0),
            ("Individuálna supervízia (SI)", 1.0, 55.0),
            ("Krízová intervencia (KI)", 1.0, 70.0),
        ]
        vys = vypocitaj_sucet_formulara(
            polozky,
            km_zadane=80.0,
            tam_a_spat=True,
            hodiny_cesty=5.0,
            ubytovanie=0.0,
            korekcia=0.0,
            spotreba_l_100km=8.3,
            cena_paliva=1.80,
            krajina="SR",
        )
        self.assertEqual(vys["hodiny_sluzby"], 8.0)
        self.assertEqual(vys["suma_sluzby"], 455.0)
        self.assertEqual(vys["suma_cesta"], 125.0)
        self.assertEqual(vys["km_spolu"], 160.0)
        self.assertEqual(vys["rozdiel"], 0.0)
        self.assertEqual(vys["spolu"], vys["sucet_riadkov"])

    def test_zmena_casu_cesty_nemeni_medzisucet_sluzieb(self) -> None:
        polozky = [("Individuálna supervízia (SI)", 6.0, 55.0)]
        a = vypocitaj_sucet_formulara(
            polozky,
            km_zadane=80.0,
            tam_a_spat=True,
            hodiny_cesty=2.0,
            krajina="SR",
            cena_paliva=1.80,
        )
        b = vypocitaj_sucet_formulara(
            polozky,
            km_zadane=80.0,
            tam_a_spat=True,
            hodiny_cesty=5.0,
            krajina="SR",
            cena_paliva=1.80,
        )
        self.assertEqual(a["suma_sluzby"], b["suma_sluzby"])
        self.assertEqual(a["km_spolu"], b["km_spolu"])
        self.assertNotEqual(a["suma_cesta"], b["suma_cesta"])


class TestSpoluMenaAStaryZaznam(unittest.TestCase):
    def test_sr_eur_sucet_sedi_na_cent(self) -> None:
        vys = vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 6.0, 55.0)],
            km_zadane=80.0,
            tam_a_spat=True,
            hodiny_cesty=2.5,
            ubytovanie=20.0,
            uprava_ceny_casu_cesty=-5.5,
            spotreba_l_100km=8.3,
            cena_paliva=1.80,
            krajina="SR",
        )
        self.assertEqual(vys["mena"], "EUR")
        self.assertEqual(vys["rozdiel"], 0.0)
        self.assertEqual(vys["korekcia"], 0.0)
        self.assertEqual(
            vys["spolu"],
            round(vys["suma_sluzby"] + vys["suma_cesta"] + vys["suma_km"] + vys["ubytovanie"], 2),
        )

    def test_cz_krok_50_kc_a_sucet_sedi(self) -> None:
        sadzba = 1400.0
        self.assertEqual(sadzba % 50.0, 0.0)
        vys = vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 2.0, sadzba)],
            km_zadane=130.0,
            tam_a_spat=True,
            hodiny_cesty=4.0,
            ubytovanie=0.0,
            uprava_ceny_casu_cesty=50.0,
            spotreba_l_100km=8.3,
            cena_paliva=45.0,
            krajina="ČR",
        )
        self.assertEqual(vys["mena"], "CZK")
        self.assertEqual(vys["suma_sluzby"], 2800.0)
        self.assertEqual(vys["km_spolu"], 260.0)
        self.assertEqual(vys["rozdiel"], 0.0)
        vyuct = vypocitaj_vyuctovanie(
            {
                "krajina": "CZ",
                "hodiny": 2.0,
                "hodinova_sadzba": 1400.0,
                "vzdialenost_km": 130.0,
                "tam_a_spat": True,
                "spotreba_l_100km": 8.3,
                "cena_paliva": 45.0,
            }
        )
        self.assertEqual(vyuct["vyuctovanie"]["mena"], "CZK")

    def test_starsi_zaznam_bez_pola_cez(self) -> None:
        stary = {
            "id": 12,
            "miesto": "Piešťany",
            "km": 160.0,
            "hodiny": 6.0,
            "krajina": "SR",
        }
        nacitane = km_zo_stareho_zaznamu(stary)
        self.assertEqual(nacitane["cez"], [])
        self.assertEqual(nacitane["km_spolu"], 160.0)
        self.assertFalse(nacitane["tam_a_spat"])
        vys = vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 6.0, 55.0)],
            km_zadane=nacitane["km_zadane"],
            tam_a_spat=nacitane["tam_a_spat"],
            hodiny_cesty=2.5,
            krajina="SR",
            cena_paliva=1.80,
        )
        self.assertEqual(vys["km_spolu"], 160.0)
        self.assertEqual(vys["rozdiel"], 0.0)

    def test_starsi_zaznam_s_prazdnym_cez_nespadne(self) -> None:
        nacitane = km_zo_stareho_zaznamu({"km": 90.0, "cez": None, "tam_a_spat": False})
        self.assertEqual(nacitane["cez"], [])
        self.assertEqual(nacitane["km_spolu"], 90.0)
        self.assertEqual(nacitane["uprava_ceny_casu_cesty"], 0.0)
        self.assertEqual(nacitane["korekcia"], 0.0)


class TestUpravaCenyCasuCesty(unittest.TestCase):
    def _sucet(self, krajina: str, uprava: float, sadzba: float) -> dict:
        return vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 6.0, sadzba)],
            km_zadane=80.0,
            tam_a_spat=True,
            hodiny_cesty=2.5,
            uprava_ceny_casu_cesty=uprava,
            spotreba_l_100km=8.3,
            cena_paliva=1.80 if krajina == "SR" else 45.0,
            krajina=krajina,
        )

    def test_sr_kladna_zaporna_nulova(self) -> None:
        zaklad = round(2.5 * sadzba_cesty_za_hodinu("SR"), 2)
        for uprava in (12.5, -7.0, 0.0):
            vys = self._sucet("SR", uprava, 55.0)
            self.assertEqual(vys["hodiny_sluzby"], 6.0)
            self.assertEqual(vys["km_spolu"], 160.0)
            self.assertEqual(vys["suma_cesta"], round(zaklad + uprava, 2))
            self.assertEqual(vys["uprava_ceny_casu_cesty"], uprava)
            self.assertEqual(vys["rozdiel"], 0.0)
            self.assertEqual(vys["spolu"], vys["sucet_riadkov"])
            self.assertEqual(vys["mena"], "EUR")

    def test_cz_kladna_zaporna_nulova_krok_50(self) -> None:
        zaklad = round(2.5 * sadzba_cesty_za_hodinu("ČR"), 2)
        for uprava in (50.0, -100.0, 0.0):
            vys = self._sucet("ČR", uprava, 1400.0)
            self.assertEqual(vys["hodiny_sluzby"], 6.0)
            self.assertEqual(vys["km_spolu"], 160.0)
            self.assertEqual(uprava % 50.0, 0.0)
            self.assertEqual(vys["suma_cesta"], round(zaklad + uprava, 2))
            self.assertEqual(vys["uprava_ceny_casu_cesty"], uprava)
            self.assertEqual(vys["rozdiel"], 0.0)
            self.assertEqual(vys["spolu"], vys["sucet_riadkov"])
            self.assertEqual(vys["mena"], "CZK")
        self.assertEqual(uprava_ceny_casu_cesty_z_hodnoty(50.0, "ČR") % 50.0, 0.0)

    def test_uprava_nemeni_sluzby_km_ani_palivo(self) -> None:
        bez = self._sucet("SR", 0.0, 55.0)
        s_upravou = self._sucet("SR", 15.0, 55.0)
        self.assertEqual(bez["suma_sluzby"], s_upravou["suma_sluzby"])
        self.assertEqual(bez["hodiny_sluzby"], s_upravou["hodiny_sluzby"])
        self.assertEqual(bez["km_spolu"], s_upravou["km_spolu"])
        self.assertEqual(bez["suma_km"], s_upravou["suma_km"])
        self.assertEqual(s_upravou["suma_cesta"], round(bez["suma_cesta"] + 15.0, 2))
        self.assertEqual(s_upravou["spolu"], round(bez["spolu"] + 15.0, 2))

    def test_starsi_zaznam_bez_upravy_nespadne(self) -> None:
        stary = {"km": 160.0, "hodiny": 6.0, "krajina": "SR", "korekcia": 25.0}
        nacitane = km_zo_stareho_zaznamu(stary)
        self.assertEqual(nacitane["uprava_ceny_casu_cesty"], 0.0)
        self.assertEqual(nacitane["korekcia"], 0.0)
        vys = vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 6.0, 55.0)],
            km_zadane=nacitane["km_zadane"],
            tam_a_spat=nacitane["tam_a_spat"],
            hodiny_cesty=2.5,
            krajina="SR",
            cena_paliva=1.80,
        )
        self.assertEqual(vys["uprava_ceny_casu_cesty"], 0.0)
        self.assertEqual(vys["korekcia"], 0.0)
        self.assertEqual(vys["rozdiel"], 0.0)
        vyuct = vypocitaj_vyuctovanie(
            {
                "krajina": "SR",
                "hodiny": 6.0,
                "hodinova_sadzba": 55.0,
                "vzdialenost_km": 80.0,
                "tam_a_spat": True,
            }
        )
        self.assertEqual(vyuct["vyuctovanie"]["mena"], "EUR")


if __name__ == "__main__":
    unittest.main()

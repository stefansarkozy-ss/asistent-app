# Cache trás: routing km+čas, Tam a späť raz, cache bez siete, cena cesty a Spolu.
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import Mock

from moduly.trasy_cache_modul import (
    ORG_KEY,
    SERVICE_ROWS_KEY,
    ZDROJ_CACHE,
    ZDROJ_OSRM,
    aplikuj_zmenu_organizacie,
    dohladaj_trasu_osrm,
    kluc_trasy,
    nacitaj_z_cache,
    najdi_trasu_pre_obec,
    nastav_cestu_cache,
    parsuj_osrm_odpoved,
    uloz_do_cache,
    vycisti_pamat_cache,
)
from pravidla import cas_efektivne, km_efektivne, sadzba_cesty_za_hodinu, vypocitaj_sucet_formulara

OSRM_ODPOVED = {
    "code": "Ok",
    "routes": [{"distance": 299000.0, "duration": 12600.0}],
}


class TestTrasyCache(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cache_cesta = os.path.join(self._tmp.name, "trasy_cache.json")
        nastav_cestu_cache(self.cache_cesta)
        vycisti_pamat_cache()
        self._env_povodne = os.environ.get("ETIEN_TRASY_CACHE_PATH")
        os.environ["ETIEN_TRASY_CACHE_PATH"] = self.cache_cesta

    def tearDown(self) -> None:
        nastav_cestu_cache(None)
        vycisti_pamat_cache()
        if self._env_povodne is None:
            os.environ.pop("ETIEN_TRASY_CACHE_PATH", None)
        else:
            os.environ["ETIEN_TRASY_CACHE_PATH"] = self._env_povodne
        self._tmp.cleanup()

    def test_kluc_normalizuje_region_a_obec(self) -> None:
        self.assertEqual(kluc_trasy("ČR", "  Svitavy "), "cz|svitavy")
        self.assertEqual(kluc_trasy("CZ", "SVITAVY"), "cz|svitavy")
        self.assertEqual(kluc_trasy("SR", "Piešťany"), "sk|piestany")

    def test_parsovanie_osrm_jednosmerne(self) -> None:
        parsovane = parsuj_osrm_odpoved(OSRM_ODPOVED)
        self.assertIsNotNone(parsovane)
        km, cas = parsovane
        self.assertAlmostEqual(km, 299.0, places=1)
        self.assertAlmostEqual(cas, 3.5, places=2)

        volania: list[str] = []

        def fake_http(url: str, timeout: float):
            volania.append(url)
            if "nominatim" in url:
                return [{"lat": "48.1486", "lon": "17.1077"}]
            return OSRM_ODPOVED

        vysledok = dohladaj_trasu_osrm("Ostrava", "ČR", http_get=fake_http)
        self.assertIsNotNone(vysledok)
        self.assertAlmostEqual(vysledok[0], 299.0, places=1)
        self.assertAlmostEqual(vysledok[1], 3.5, places=2)
        self.assertEqual(vysledok[2], ZDROJ_OSRM)
        self.assertTrue(any("router.project-osrm.org/route/v1/driving/" in u for u in volania))

    def test_tam_a_spat_nasobi_km_aj_cas_raz(self) -> None:
        self.assertEqual(km_efektivne(299.0, True), 598.0)
        self.assertEqual(km_efektivne(299.0, False), 299.0)
        self.assertEqual(cas_efektivne(3.5, True), 7.0)
        self.assertEqual(cas_efektivne(3.5, False), 3.5)

    def test_prve_dohladanie_ulozi_jednosmerne_km_a_cas(self) -> None:
        mock = Mock(return_value=(299.0, 3.5, ZDROJ_OSRM))
        vysledok = najdi_trasu_pre_obec("Ostrava", "ČR", dohladaj=mock)
        self.assertTrue(vysledok["najdene"])
        self.assertEqual(vysledok["zdroj"], ZDROJ_OSRM)
        self.assertEqual(vysledok["km_jednosmerne"], 299.0)
        self.assertEqual(vysledok["cas_jednosmerne_h"], 3.5)
        mock.assert_called_once()
        ulozene = nacitaj_z_cache("ČR", "Ostrava")
        self.assertIsNotNone(ulozene)
        self.assertEqual(ulozene["km_jednosmerne"], 299.0)
        self.assertEqual(ulozene["cas_jednosmerne_h"], 3.5)
        with open(self.cache_cesta, encoding="utf-8") as fh:
            obsah = fh.read()
        self.assertIn("cz|ostrava", obsah)
        self.assertIn("cas_jednosmerne_h", obsah)
        self.assertNotIn("598", obsah)
        self.assertNotIn("7.0", obsah)

    def test_druhe_nacitanie_ide_z_cache_bez_siete(self) -> None:
        mock = Mock(return_value=(299.0, 3.5, ZDROJ_OSRM))
        najdi_trasu_pre_obec("Ostrava", "ČR", dohladaj=mock)
        mock.reset_mock()
        vycisti_pamat_cache()
        druhe = najdi_trasu_pre_obec("ostrava", "CZ", dohladaj=mock)
        self.assertTrue(druhe["najdene"])
        self.assertEqual(druhe["zdroj"], ZDROJ_CACHE)
        self.assertEqual(druhe["zdroj_povodny"], ZDROJ_OSRM)
        self.assertEqual(druhe["km_jednosmerne"], 299.0)
        self.assertEqual(druhe["cas_jednosmerne_h"], 3.5)
        mock.assert_not_called()

    def test_stary_cache_bez_casu_ostane_pouzitelny(self) -> None:
        with open(self.cache_cesta, "w", encoding="utf-8") as fh:
            json.dump(
                {"cz|ostrava": {"km_jednosmerne": 299.0, "obec": "Ostrava", "region": "cz", "zdroj": "auto"}},
                fh,
            )
        vycisti_pamat_cache()
        nacitane = nacitaj_z_cache("ČR", "Ostrava")
        self.assertIsNotNone(nacitane)
        self.assertEqual(nacitane["km_jednosmerne"], 299.0)
        self.assertGreater(nacitane["cas_jednosmerne_h"], 0.0)

    def test_cena_casu_cesty_sedi_so_spolu(self) -> None:
        sluzby = [("Individuálna supervízia (SI)", 6.0, 55.0)]
        zap = vypocitaj_sucet_formulara(
            sluzby,
            km_zadane=299.0,
            tam_a_spat=True,
            cas_jednosmerne_h=3.5,
            spotreba_l_100km=8.3,
            cena_paliva=1.80,
            krajina="SR",
        )
        vyp = vypocitaj_sucet_formulara(
            sluzby,
            km_zadane=299.0,
            tam_a_spat=False,
            cas_jednosmerne_h=3.5,
            spotreba_l_100km=8.3,
            cena_paliva=1.80,
            krajina="SR",
        )
        self.assertEqual(zap["km_spolu"], 598.0)
        self.assertEqual(vyp["km_spolu"], 299.0)
        self.assertEqual(zap["hodiny_cesty"], 7.0)
        self.assertEqual(vyp["hodiny_cesty"], 3.5)
        self.assertEqual(zap["hodiny_sluzby"], 6.0)
        self.assertEqual(vyp["hodiny_sluzby"], 6.0)
        self.assertEqual(zap["suma_cesta"], round(7.0 * sadzba_cesty_za_hodinu("SR"), 2))
        self.assertEqual(vyp["suma_cesta"], round(3.5 * sadzba_cesty_za_hodinu("SR"), 2))
        self.assertEqual(zap["rozdiel"], 0.0)
        self.assertEqual(vyp["rozdiel"], 0.0)
        self.assertEqual(
            zap["spolu"],
            round(zap["suma_sluzby"] + zap["suma_cesta"] + zap["suma_km"] + zap["ubytovanie"] + zap["korekcia"], 2),
        )

        cz = vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 6.0, 1400.0)],
            km_zadane=299.0,
            tam_a_spat=True,
            cas_jednosmerne_h=3.5,
            spotreba_l_100km=8.3,
            cena_paliva=45.0,
            krajina="ČR",
        )
        self.assertEqual(cz["mena"], "CZK")
        self.assertEqual(cz["suma_cesta"], round(7.0 * sadzba_cesty_za_hodinu("ČR"), 2))
        self.assertEqual(cz["hodiny_sluzby"], 6.0)
        self.assertEqual(cz["rozdiel"], 0.0)
        self.assertEqual(1400.0 % 50.0, 0.0)

    def test_km_efektivne_nenasobi_cache_druhykrat(self) -> None:
        uloz_do_cache("ČR", "Ostrava", 299.0, cas_jednosmerne_h=3.5, zdroj=ZDROJ_OSRM)
        z_cache = nacitaj_z_cache("ČR", "Ostrava")
        self.assertIsNotNone(z_cache)
        self.assertEqual(km_efektivne(z_cache["km_jednosmerne"], True), 598.0)
        self.assertEqual(cas_efektivne(z_cache["cas_jednosmerne_h"], True), 7.0)
        znova = nacitaj_z_cache("ČR", "Ostrava")
        self.assertEqual(znova["km_jednosmerne"], 299.0)
        self.assertEqual(znova["cas_jednosmerne_h"], 3.5)

    def test_zmena_organizacie_neprepise_sluzbu_1(self) -> None:
        stav = {
            ORG_KEY: "Pôvodný partner",
            SERVICE_ROWS_KEY: [{"id": "r1", "sluzba": "Skupinová supervízia (SS)"}],
            "row_sluzba_r1": "Skupinová supervízia (SS)",
            "row_hodiny_r1": 6.0,
        }
        aplikuj_zmenu_organizacie(stav, "Nová organizácia")
        self.assertEqual(stav[ORG_KEY], "Nová organizácia")
        self.assertEqual(stav["row_sluzba_r1"], "Skupinová supervízia (SS)")
        self.assertEqual(stav[SERVICE_ROWS_KEY][0]["sluzba"], "Skupinová supervízia (SS)")
        self.assertEqual(stav["row_hodiny_r1"], 6.0)


if __name__ == "__main__":
    unittest.main()

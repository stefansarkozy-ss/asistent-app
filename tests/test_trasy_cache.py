# Cache trás: prvé dohľadanie, opakované čítanie, km ×2 raz, nezávislosť Služba 1.
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import Mock

from moduly.trasy_cache_modul import (
    ORG_KEY,
    SERVICE_ROWS_KEY,
    ZDROJ_AUTO,
    ZDROJ_CACHE,
    aplikuj_zmenu_organizacie,
    kluc_trasy,
    nacitaj_z_cache,
    najdi_km_pre_obec,
    nastav_cestu_cache,
    uloz_do_cache,
    vycisti_pamat_cache,
)
from pravidla import km_efektivne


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

    def test_prve_dohladanie_ulozi_jednosmerne_km(self) -> None:
        mock = Mock(return_value=248.4)
        vysledok = najdi_km_pre_obec("Svitavy", "ČR", dohladaj=mock)
        self.assertTrue(vysledok["najdene"])
        self.assertEqual(vysledok["zdroj"], ZDROJ_AUTO)
        self.assertEqual(vysledok["km_jednosmerne"], 248.4)
        mock.assert_called_once()
        ulozene = nacitaj_z_cache("ČR", "Svitavy")
        self.assertIsNotNone(ulozene)
        self.assertEqual(ulozene["km_jednosmerne"], 248.4)
        self.assertTrue(os.path.isfile(self.cache_cesta))
        with open(self.cache_cesta, encoding="utf-8") as fh:
            obsah = fh.read()
        self.assertIn("cz|svitavy", obsah)
        self.assertNotIn("496.8", obsah)

    def test_druhe_nacitanie_ide_z_cache_bez_siete(self) -> None:
        mock = Mock(return_value=248.4)
        najdi_km_pre_obec("Svitavy", "ČR", dohladaj=mock)
        mock.reset_mock()
        vycisti_pamat_cache()
        druhe = najdi_km_pre_obec("svitavy", "CZ", dohladaj=mock)
        self.assertTrue(druhe["najdene"])
        self.assertEqual(druhe["zdroj"], ZDROJ_CACHE)
        self.assertEqual(druhe["km_jednosmerne"], 248.4)
        mock.assert_not_called()

    def test_km_efektivne_nenasobi_cache_druhykrat(self) -> None:
        uloz_do_cache("ČR", "Svitavy", 248.4, zdroj=ZDROJ_AUTO)
        z_cache = nacitaj_z_cache("ČR", "Svitavy")
        self.assertIsNotNone(z_cache)
        jednosmerne = float(z_cache["km_jednosmerne"])
        self.assertEqual(jednosmerne, 248.4)
        self.assertEqual(km_efektivne(jednosmerne, True), 496.8)
        self.assertEqual(km_efektivne(jednosmerne, False), 248.4)
        znova = nacitaj_z_cache("ČR", "Svitavy")
        self.assertEqual(znova["km_jednosmerne"], 248.4)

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

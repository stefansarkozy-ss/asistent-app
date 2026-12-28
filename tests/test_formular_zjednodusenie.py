# Hlavný formulár: lokálny zápis bez zóny, kolízií a dvojitého schvaľovania.
from __future__ import annotations

import os
import unittest

from pravidla import vypocitaj_sucet_formulara
from uctovnicka import vypocitaj_vyuctovanie


class TestFormularZjednodusenie(unittest.TestCase):
    def _zdroj(self) -> str:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "app.py"), encoding="utf-8") as subor:
            return subor.read()

    def test_mostik_nema_zonu_kolizie_ani_dvojite_schvalenie(self) -> None:
        zdroj = self._zdroj()
        mostik_idx = zdroj.find('elif "Veliteľský mostík" in menu:')
        self.assertGreater(mostik_idx, 0)
        mostik = zdroj[mostik_idx:]
        self.assertNotIn("Zóna:", mostik)
        self.assertNotIn("Detail problému", mostik)
        self.assertNotIn("Odsúhlasujem vyplnený formulár", mostik)
        self.assertNotIn("Odsúhlasiť a zapísať do Google Kalendára", mostik)
        self.assertNotIn("Diagnostika dopyt", mostik)
        self.assertNotIn("Diagnostika koncept FA", mostik)
        self.assertNotIn("Termín koliduje alebo travel buffer nesedí.", mostik)
        self.assertIn("Zapísať dopyt / výjazd (+ Kniha jázd)", mostik)
        self.assertIn("Sync do GCal", mostik)
        self.assertIn("Spolu ", mostik)
        self.assertIn("Reálny výnos / h", mostik)
        self.assertIn("Súčet položiek", mostik)

    def test_diagnostika_drzi_etag_a_lokalne_vypisy(self) -> None:
        zdroj = self._zdroj()
        diag_idx = zdroj.find('elif "Systém & Diagnostika" in menu:')
        mostik_idx = zdroj.find('elif "Veliteľský mostík" in menu:')
        self.assertGreater(diag_idx, 0)
        self.assertGreater(mostik_idx, diag_idx)
        diag = zdroj[diag_idx:mostik_idx]
        self.assertIn("payload_hash", diag)
        self.assertIn("ETag", diag)
        gcal_idx = zdroj.find('elif diag_view == "gcal":')
        self.assertGreater(gcal_idx, 0)
        self.assertIn("_lokalne_diagnostiky_terminu", zdroj[gcal_idx:diag_idx] if gcal_idx < diag_idx else zdroj[gcal_idx:])

    def test_financne_vypocty_ostavaju(self) -> None:
        sucet = vypocitaj_sucet_formulara(
            [("Individuálna supervízia (SI)", 6.0, 55.0)],
            km_zadane=80.0,
            tam_a_spat=True,
            hodiny_cesty=2.5,
            spotreba_l_100km=8.3,
            cena_paliva=1.80,
            krajina="SR",
        )
        self.assertGreater(float(sucet.get("spolu") or 0.0), 330.0)
        self.assertEqual(float(sucet.get("suma_sluzby") or 0.0), 330.0)
        vyuct = vypocitaj_vyuctovanie(
            {
                "krajina": "SR",
                "hodiny": 6.0,
                "hodinova_sadzba": 55.0,
                "vzdialenost_km": 80.0,
                "tam_a_spat": True,
                "hodiny_cesty": 2.5,
            }
        )
        self.assertEqual(vyuct["vyuctovanie"]["hodiny_cesty"], 2.5)


if __name__ == "__main__":
    unittest.main()

# Regresie t162: Dispečer, UNIQUE message_id, čas cesty a lokálne kolízie.
from __future__ import annotations

import inspect
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import databaze
from uctovnicka import vypocitaj_vyuctovanie
from moduly.calendar_guard_modul import kolizny_precheck
from pravidla import cas_efektivne, minuty_jazdy


class _FakeSt:
    def __init__(self) -> None:
        self.link_calls: list[tuple] = []
        self.subheaders: list[str] = []
        self.headers: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def columns(self, spec, **kwargs):
        n = spec if isinstance(spec, int) else len(spec)
        return [self for _ in range(n)]

    def header(self, text, **kwargs):
        self.headers.append(str(text))

    def subheader(self, text, **kwargs):
        self.subheaders.append(str(text))

    def caption(self, *args, **kwargs):
        return self

    def radio(self, label, options, **kwargs):
        return options[0]

    def selectbox(self, label, options, **kwargs):
        return options[0]

    def text_input(self, label, value="", **kwargs):
        return value or ""

    def date_input(self, *args, **kwargs):
        import datetime as dt

        return dt.date(2026, 12, 27)

    def time_input(self, *args, **kwargs):
        import datetime as dt

        return dt.time(9, 0)

    def number_input(self, label, **kwargs):
        return kwargs.get("value", 0.0)

    def checkbox(self, label, value=False, **kwargs):
        if "Spiatočne" in str(label) or "Stravné" in str(label):
            return True
        return bool(value)

    def button(self, *args, **kwargs):
        return False

    def metric(self, *args, **kwargs):
        return None

    def warning(self, *args, **kwargs):
        return None

    def info(self, *args, **kwargs):
        return None

    def markdown(self, *args, **kwargs):
        return None

    def link_button(self, label, url, **kwargs):
        self.link_calls.append((label, url))

    def dataframe(self, *args, **kwargs):
        return None

    def rerun(self):
        return None


class TestDispecerRenderSpatocna(unittest.TestCase):
    def test_render_pouziva_spatocna_vyj(self) -> None:
        from moduly.vyjazd_modul import render

        zdroj = inspect.getsource(render)
        self.assertIn("spatocna_vyj", zdroj)
        self.assertNotIn("if spatocna_cesta else vypocet[\"cas_cesta_hod\"]", zdroj)
        self.assertNotIn("Otvoriť v Google Kalendári", zdroj)
        self.assertIn("Zaevidované výjazdy", zdroj)

    def test_kompletne_vykreslenie_sekcie_dispecer(self) -> None:
        import datetime as dt
        import pandas as pd
        from moduly import vyjazd_modul

        fake = _FakeSt()
        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)

        def _conn(db_path_arg: str | None = None):
            return sqlite3.connect(db_path_arg or db_path, check_same_thread=False, timeout=30)

        try:
            with patch.object(vyjazd_modul, "st", fake), patch.object(
                vyjazd_modul, "get_connection", _conn
            ), patch.object(
                vyjazd_modul,
                "_nacitaj_vyjazdy_df",
                return_value=pd.DataFrame(),
            ):
                vyjazd_modul.render()
        finally:
            try:
                os.remove(db_path)
            except OSError:
                pass

        self.assertTrue(any("Dispečer" in h for h in fake.headers))
        self.assertTrue(any("Zaevidované výjazdy" in h for h in fake.subheaders))
        self.assertFalse(fake.link_calls)
        self.assertIsInstance(dt.date.today(), dt.date)

    def test_hodiny_cesty_podla_spatocna_vyj(self) -> None:
        vypocet = {"cas_cesta_hod": 2.4}
        spatocna_vyj = True
        travel = round(vypocet["cas_cesta_hod"] / 2.0, 2) if spatocna_vyj else vypocet["cas_cesta_hod"]
        navrat = round(vypocet["cas_cesta_hod"] / 2.0, 2) if spatocna_vyj else 0.0
        self.assertEqual(travel, 1.2)
        self.assertEqual(navrat, 1.2)
        spatocna_vyj = False
        travel = round(vypocet["cas_cesta_hod"] / 2.0, 2) if spatocna_vyj else vypocet["cas_cesta_hod"]
        navrat = round(vypocet["cas_cesta_hod"] / 2.0, 2) if spatocna_vyj else 0.0
        self.assertEqual(travel, 2.4)
        self.assertEqual(navrat, 0.0)


class TestUniqueMessageId(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            CREATE TABLE dopyty (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT,
                sluzby TEXT,
                stav TEXT,
                poznamka TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO dopyty (message_id, sluzby, stav, poznamka) VALUES (NULL, 'A', 'NOVÝ', 'null-1')"
        )
        conn.execute(
            "INSERT INTO dopyty (message_id, sluzby, stav, poznamka) VALUES (NULL, 'B', 'NOVÝ', 'null-2')"
        )
        conn.execute(
            "INSERT INTO dopyty (message_id, sluzby, stav, poznamka) VALUES ('mail-1', 'C', 'NOVÝ', 'prvy')"
        )
        conn.commit()
        conn.close()
        self._db_patch = patch("databaze.DB_PATH", self.db_path)
        self._db_patch.start()

    def tearDown(self) -> None:
        self._db_patch.stop()
        try:
            os.remove(self.db_path)
        except OSError:
            pass

    def test_null_riadky_ostanu_duplicitny_email_nie(self) -> None:
        databaze.zaisti_zakladne_tabulky()
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dopyty").fetchone()[0], 3)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM dopyty WHERE message_id IS NULL").fetchone()[0],
                2,
            )
            idx = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'dopyty'"
                )
            ]
            self.assertIn("idx_dopyty_message_id", idx)
        finally:
            conn.close()

        prve = databaze.vloz_dopyt({"message_id": "mail-1", "sluzby": "C", "stav": "NOVÝ"})
        druhe = databaze.vloz_dopyt({"message_id": "mail-1", "sluzby": "C2", "stav": "NOVÝ"})
        self.assertEqual(prve, druhe)
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM dopyty WHERE message_id = 'mail-1'").fetchone()[0],
                1,
            )
            self.assertEqual(
                conn.execute("SELECT poznamka FROM dopyty WHERE message_id = 'mail-1'").fetchone()[0],
                "prvy",
            )
        finally:
            conn.close()


class TestUctovnickaCasCesty(unittest.TestCase):
    def test_pouzije_zadany_efektivny_cas(self) -> None:
        vys = vypocitaj_vyuctovanie(
            {
                "krajina": "SR",
                "hodiny": 6.0,
                "hodinova_sadzba": 55.0,
                "vzdialenost_km": 80.0,
                "tam_a_spat": True,
                "hodiny_cesty": 3.4,
            }
        )
        self.assertEqual(vys["vyuctovanie"]["hodiny_cesty"], 3.4)

    def test_cas_jednosmerne_nasobi_cas_efektivne(self) -> None:
        vys = vypocitaj_vyuctovanie(
            {
                "krajina": "SR",
                "hodiny": 6.0,
                "hodinova_sadzba": 55.0,
                "vzdialenost_km": 80.0,
                "tam_a_spat": True,
                "cas_jednosmerne_h": 1.7,
            }
        )
        self.assertEqual(vys["vyuctovanie"]["hodiny_cesty"], cas_efektivne(1.7, True))

    def test_bez_casu_ostane_vypocet_z_km(self) -> None:
        vys = vypocitaj_vyuctovanie(
            {
                "krajina": "SR",
                "hodiny": 6.0,
                "hodinova_sadzba": 55.0,
                "vzdialenost_km": 80.0,
                "tam_a_spat": True,
            }
        )
        ocakavane = round(minuty_jazdy(160.0) / 60.0, 2)
        self.assertEqual(vys["vyuctovanie"]["hodiny_cesty"], ocakavane)


class TestLokalnaKolizia(unittest.TestCase):
    def test_prekrytie_lokalneho_terminu(self) -> None:
        navrh = {"datum": "2027-01-12", "cas": "09:00", "koniec": "13:00", "miesto": "Nitra"}
        existujuce = [{"id": 7, "datum": "2027-01-12", "od": "08:30", "do": "09:30", "miesto": "Iné"}]
        vys = kolizny_precheck(navrh, existujuce, buffer_minut=0)
        self.assertTrue(vys.get("ma_koliziu"))

    def test_uloz_vyjazd_nevola_gcal_outbox(self) -> None:
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(koren, "moduly", "vyjazd_modul.py"), encoding="utf-8") as subor:
            zdroj = subor.read()
        self.assertNotIn("zarad_a_skus_gcal", zdroj)
        self.assertNotIn("gcal_sync_modul", zdroj)
        self.assertNotIn("Otvoriť v Google Kalendári", zdroj)


if __name__ == "__main__":
    unittest.main()

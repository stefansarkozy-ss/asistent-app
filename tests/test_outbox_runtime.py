# Outbox DLQ, claim/release, stale-lock a correlation_id. Temp DB, žiadny ostrý zápis.
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta

from moduly.outbox_modul import (
    archivuj_dlq_job,
    claim_job,
    make_idempotency_key,
    najdi_job,
    release_job,
    requeue_dlq_job,
    retry_job,
    spracuj_job,
    uvolni_stale_locky,
    vypocitaj_backoff,
    zarad_job,
)


class OutboxRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)

    def tearDown(self) -> None:
        for cesta in (
            self.db_path,
            self.db_path + ".runtime.db",
            self.db_path + ".audit.jsonl",
        ):
            try:
                os.remove(cesta)
            except OSError:
                pass

    def test_correlation_id_a_idempotencia(self) -> None:
        payload = {"partner": "Trnava", "datum": "2026-12-24", "cas": "09:00"}
        prvy = zarad_job("email", "inq-1", payload, db_path=self.db_path)
        druhy = zarad_job("email", "inq-1", payload, db_path=self.db_path)
        self.assertTrue(prvy.get("correlation_id"))
        self.assertEqual(prvy.get("id"), druhy.get("id"))
        self.assertEqual(prvy.get("idempotency_key"), make_idempotency_key("email", "inq-1", payload))
        self.assertEqual(druhy.get("created"), False)

    def test_claim_release_a_stale_lock(self) -> None:
        job = zarad_job("sms", "inq-2", {"telefon": "+421901123456", "text": "x"}, db_path=self.db_path)
        claim_a = claim_job(int(job["id"]), "worker-a", ttl_s=30, db_path=self.db_path)
        self.assertTrue(claim_a.get("claimed"))
        claim_b = claim_job(int(job["id"]), "worker-b", ttl_s=30, db_path=self.db_path)
        self.assertFalse(claim_b.get("claimed"))
        znova = claim_job(int(job["id"]), "worker-a", ttl_s=30, db_path=self.db_path)
        self.assertTrue(znova.get("claimed"))
        cudzi_release = release_job(int(job["id"]), "worker-b", db_path=self.db_path)
        self.assertFalse(cudzi_release.get("released"))
        vlastny = release_job(int(job["id"]), "worker-a", db_path=self.db_path)
        self.assertTrue(vlastny.get("released"))

        claim_job(int(job["id"]), "worker-a", ttl_s=1, db_path=self.db_path)
        neskoro = datetime.now() + timedelta(seconds=5)
        uvolnene = uvolni_stale_locky(db_path=self.db_path, teraz=neskoro)
        self.assertGreaterEqual(uvolnene, 1)
        po_ttl = claim_job(int(job["id"]), "worker-b", ttl_s=30, db_path=self.db_path)
        self.assertTrue(po_ttl.get("claimed"))

    def test_vycerpane_pokusy_idu_do_dlq(self) -> None:
        job = zarad_job(
            "email",
            "inq-dlq",
            {"to": "a@example.com", "text": "dlq"},
            max_attempts=1,
            db_path=self.db_path,
        )

        def zlyhaj(_job):
            return {"ok": False, "status": "FAILED_RETRY", "message": "siet timeout"}

        vysledok = spracuj_job(int(job["id"]), odosielatel=zlyhaj, db_path=self.db_path)
        self.assertEqual(vysledok.get("status"), "DLQ")
        retry = retry_job(int(job["id"]), odosielatel=zlyhaj, db_path=self.db_path)
        self.assertEqual(retry.get("status"), "DLQ")
        self.assertEqual(najdi_job(int(job["id"]), db_path=self.db_path).get("status"), "DLQ")

    def test_dlq_requeue_vyzaduje_potvrdenie_a_nemeni_limit(self) -> None:
        job = zarad_job(
            "email",
            "inq-dlq-requeue",
            {"to": "a@example.com", "text": "dlq"},
            max_attempts=1,
            db_path=self.db_path,
        )

        def zlyhaj(_job):
            return {"ok": False, "status": "FAILED_RETRY", "message": "siet timeout"}

        spracuj_job(int(job["id"]), odosielatel=zlyhaj, db_path=self.db_path)
        bez_potvrdenia = requeue_dlq_job(int(job["id"]), potvrdene_clovekom=False, db_path=self.db_path)
        self.assertEqual(bez_potvrdenia.get("status"), "DLQ")
        self.assertIn("potvrdenie", str(bez_potvrdenia.get("last_error") or "").lower())
        novy = requeue_dlq_job(int(job["id"]), potvrdene_clovekom=True, db_path=self.db_path)
        self.assertEqual(novy.get("status"), "PARKED")
        self.assertTrue(novy.get("draft") or (novy.get("payload") or {}).get("draft"))
        self.assertNotEqual(novy.get("id"), job.get("id"))
        povodny = najdi_job(int(job["id"]), db_path=self.db_path)
        self.assertEqual(povodny.get("status"), "ARCHIVED")
        self.assertEqual(int(povodny.get("attempts") or 0), 1)
        retry_povodny = retry_job(int(job["id"]), odosielatel=zlyhaj, db_path=self.db_path)
        self.assertEqual(retry_povodny.get("status"), "ARCHIVED")
        retry_novy = retry_job(int(novy["id"]), odosielatel=zlyhaj, db_path=self.db_path)
        self.assertEqual(retry_novy.get("status"), "PARKED")

    def test_dlq_archivacia_neodosiela(self) -> None:
        job = zarad_job(
            "sms",
            "inq-dlq-archive",
            {"telefon": "+421901123456", "text": "x"},
            max_attempts=1,
            db_path=self.db_path,
        )

        def zlyhaj(_job):
            return {"ok": False, "status": "FAILED_RETRY", "message": "siet timeout"}

        spracuj_job(int(job["id"]), odosielatel=zlyhaj, db_path=self.db_path)
        archiv = archivuj_dlq_job(int(job["id"]), db_path=self.db_path)
        self.assertEqual(archiv.get("status"), "ARCHIVED")
        self.assertEqual(int(archiv.get("attempts") or 0), 1)
        znova = spracuj_job(int(job["id"]), odosielatel=zlyhaj, db_path=self.db_path)
        self.assertEqual(znova.get("status"), "ARCHIVED")

    def test_backoff_jitter_v_rozsahu(self) -> None:
        hodnota = vypocitaj_backoff(3, zaklad_s=0.5, strop_s=30.0, jitter=True)
        self.assertGreaterEqual(hodnota, 0.5)
        self.assertLessEqual(hodnota, 30.0)


if __name__ == "__main__":
    unittest.main()

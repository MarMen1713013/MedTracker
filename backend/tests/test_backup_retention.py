import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.routers import backup


class BackupRetentionTests(unittest.TestCase):
    def setUp(self):
        self.original_backup_dir = backup.BACKUP_DIR
        self.temp_dir = tempfile.TemporaryDirectory()
        backup.BACKUP_DIR = Path(self.temp_dir.name)

    def tearDown(self):
        backup.BACKUP_DIR = self.original_backup_dir
        self.temp_dir.cleanup()

    def _create(self, filename: str):
        (backup.BACKUP_DIR / filename).write_bytes(b"backup")

    def test_deletes_expired_files_and_preserves_recent_one(self):
        self._create("medtracker_20260101_020000.sql.gz")
        self._create("medtracker_20261020_020000.sql.gz")

        deleted = backup.prune_expired_backups(
            30,
            now=datetime(2026, 10, 25, 3, tzinfo=ZoneInfo("Europe/Rome")),
        )

        self.assertEqual(deleted, ["medtracker_20260101_020000.sql.gz"])
        self.assertTrue((backup.BACKUP_DIR / "medtracker_20261020_020000.sql.gz").exists())

    def test_always_preserves_newest_backup(self):
        self._create("medtracker_20250101_020000.sql.gz")

        deleted = backup.prune_expired_backups(
            1,
            now=datetime(2026, 10, 25, 3, tzinfo=ZoneInfo("Europe/Rome")),
        )

        self.assertEqual(deleted, [])
        self.assertTrue((backup.BACKUP_DIR / "medtracker_20250101_020000.sql.gz").exists())

    def test_zero_disables_retention(self):
        self._create("medtracker_20250101_020000.sql.gz")

        self.assertEqual(backup.prune_expired_backups(0), [])

    def test_legacy_medication_copy_is_kept_for_restore(self):
        legacy_dump = """\
SET client_encoding = 'UTF8';
COPY public.medications (id, name, unit, notification_threshold_days, notes, created_at) FROM stdin;
1\tFarmaco legacy\tcompresse\t10\t\\N\t2025-01-01 00:00:00
\\.
COPY public.stock_entries (id, medication_id, quantity, notes, created_at) FROM stdin;
\\.
COPY public.users (id, username) FROM stdin;
1\tignored
\\.
COPY public.therapies (id, medication_id) FROM stdin;
20\t1
\\.
"""

        sanitized = backup._build_restore_sql(legacy_dump).decode()

        self.assertIn(
            "COPY restore_medications (id, name, unit, notification_threshold_days, notes, created_at) FROM stdin;",
            sanitized,
        )
        self.assertIn("Farmaco legacy", sanitized)
        self.assertNotIn("COPY public.users", sanitized)
        self.assertNotIn("COPY public.therapies", sanitized)

    def test_incomplete_current_backup_is_not_imported_as_legacy(self):
        filename = "medtracker_incomplete.sql"
        (backup.BACKUP_DIR / filename).write_text(
            backup.BACKUP_HEADER + "\n"
            "COPY public.medications (id, name) FROM stdin;\n\\.\n"
            "COPY public.stock_entries (id) FROM stdin;\n\\.\n"
        )
        with patch.object(backup, "_run_backup_sql") as run_sql:
            with self.assertRaises(HTTPException) as error:
                backup.restore_backup(filename, None)

        self.assertEqual(error.exception.status_code, 400)
        run_sql.assert_not_called()

    def test_medication_copy_with_dosage_is_kept_for_restore(self):
        current_dump = """\
COPY public.medications (id, name, unit, notification_threshold_days, notes, created_at, active_ingredient, dosage) FROM stdin;
1\tTachipirina\tcompresse\t10\t\\N\t2026-10-25 00:00:00\tParacetamolo\t1000 mg
\\.
COPY public.stock_entries (id, medication_id, quantity, notes, created_at) FROM stdin;
\\.
"""

        sanitized = backup._build_restore_sql(current_dump).decode()

        self.assertIn("active_ingredient, dosage", sanitized)
        self.assertIn("Paracetamolo\t1000 mg", sanitized)

    def test_incomplete_backup_never_calls_postgres(self):
        filename = "medtracker_incomplete.sql"
        (backup.BACKUP_DIR / filename).write_text(
            "COPY public.medications (id, name) FROM stdin;\n1\tFarmaco\n"
        )
        with patch.object(backup, "_run_backup_sql") as run_sql:
            with self.assertRaises(HTTPException) as error:
                backup.restore_backup(filename, None)

        self.assertEqual(error.exception.status_code, 400)
        run_sql.assert_not_called()

    def test_postgres_command_wraps_restore_in_one_transaction(self):
        sql = b"TRUNCATE TABLE public.stock_entries;\n"
        with patch.object(backup.subprocess, "run") as run:
            backup._run_backup_sql(sql)

        args, kwargs = run.call_args
        self.assertIn("--single-transaction", args[0])
        self.assertIn("--set=ON_ERROR_STOP=1", args[0])
        self.assertIn("--file=-", args[0])
        self.assertEqual(kwargs["input"], sql)


if __name__ == "__main__":
    unittest.main()

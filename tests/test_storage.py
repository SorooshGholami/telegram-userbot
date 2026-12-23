"""Unit tests for SQLite WAL persistence (kv, notes, and persistent scheduled jobs)."""
from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import storage


class TestStorage(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_file = Path(self._tmp.name) / "test_userbot.db"
        storage.init(str(self.db_file))

    def tearDown(self) -> None:
        storage.close()
        self._tmp.cleanup()

    def test_wal_mode_enabled_for_disk_db(self) -> None:
        conn = sqlite3.connect(str(self.db_file))
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(mode.lower(), "wal")

    def test_kv_round_trip_and_overwrite(self) -> None:
        self.assertIsNone(storage.get_key("missing"))
        self.assertEqual(storage.get_key("missing", "fallback"), "fallback")

        storage.set_key("afk", {"since": 123.5, "reason": "In a meeting"})
        self.assertEqual(storage.get_key("afk"), {"since": 123.5, "reason": "In a meeting"})

        storage.set_key("afk", {"since": 456.0, "reason": "Updated"})
        self.assertEqual(storage.get_key("afk")["reason"], "Updated")

        storage.del_key("afk")
        self.assertIsNone(storage.get_key("afk"))

    def test_notes_case_insensitive_and_sorted(self) -> None:
        storage.save_note("B_Note", "second")
        storage.save_note("a_note", "first")
        self.assertEqual(storage.list_notes(), ["a_note", "b_note"])
        self.assertEqual(storage.get_note("A_NOTE"), "first")
        self.assertTrue(storage.del_note("B_NOTE"))
        self.assertFalse(storage.del_note("B_NOTE"))

    def test_scheduled_jobs_persist_across_reopen(self) -> None:
        now = time.time()
        past_id = storage.add_scheduled(1001, "due now", now - 5)
        future_id = storage.add_scheduled(1002, "due later", now + 600)

        # Simulate process restart
        storage.close()
        storage.init(str(self.db_file))

        all_jobs = storage.list_scheduled()
        self.assertEqual([j["id"] for j in all_jobs], [past_id, future_id])

        due = storage.due_scheduled(now=now)
        self.assertEqual([j["id"] for j in due], [past_id])
        self.assertEqual(due[0]["text"], "due now")

        self.assertTrue(storage.del_scheduled(past_id))
        self.assertFalse(storage.del_scheduled(past_id))
        self.assertEqual([j["id"] for j in storage.list_scheduled()], [future_id])


if __name__ == "__main__":
    unittest.main()

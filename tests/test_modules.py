"""Unit tests for config anchoring, upload hardening, persistent scheduler, and regex registry."""
from __future__ import annotations

import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import config
import storage


class TestConfigAndSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._env_backup = {
            k: os.environ.get(k) for k in ("API_ID", "API_HASH", "UPLOAD_ROOT")
        }
        os.environ["API_ID"] = "123456"
        os.environ["API_HASH"] = "a" * 32
        os.environ["UPLOAD_ROOT"] = ""
        config.reset_config()

    def tearDown(self) -> None:
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        config.reset_config()
        self._tmp.cleanup()

    def test_anchor_path_keeps_absolute_and_anchors_relative(self) -> None:
        rel = config.anchor_path("notify_spool")
        self.assertEqual(rel, config.PROJECT_ROOT / "notify_spool")
        abs_p = Path(self._tmp.name).resolve()
        self.assertEqual(config.anchor_path(str(abs_p)), abs_p)

    def test_upload_guard_blocks_secrets_and_enforces_upload_root(self) -> None:
        try:
            from modules.tools import validate_upload_path
        except ModuleNotFoundError:
            self.skipTest("telethon not installed in this environment")

        root = Path(self._tmp.name)
        safe_file = root / "report.txt"
        safe_file.write_text("ok", encoding="utf-8")
        env_file = root / ".env"
        env_file.write_text("API_HASH=secret", encoding="utf-8")
        session_file = root / "userbot.session"
        session_file.write_text("binary", encoding="utf-8")
        db_file = root / "userbot.db"
        db_file.write_text("sqlite", encoding="utf-8")
        key_file = root / "id_ed25519"
        key_file.write_text("key", encoding="utf-8")

        resolved, err = validate_upload_path(str(safe_file))
        self.assertIsNone(err)
        self.assertEqual(resolved, safe_file.resolve())

        for forbidden in (env_file, session_file, db_file, key_file):
            res, err = validate_upload_path(str(forbidden))
            self.assertIsNone(res)
            self.assertIsNotNone(err)
            self.assertIn("Refused", err)

        # Enforce UPLOAD_ROOT jail
        sub = root / "allowed"
        sub.mkdir()
        inside = sub / "ok.txt"
        inside.write_text("allowed", encoding="utf-8")
        os.environ["UPLOAD_ROOT"] = str(sub)
        config.reset_config()

        res_in, err_in = validate_upload_path(str(inside))
        self.assertIsNone(err_in)
        self.assertEqual(res_in, inside.resolve())

        res_out, err_out = validate_upload_path(str(safe_file))
        self.assertIsNone(res_out)
        self.assertIn("UPLOAD_ROOT", err_out or "")


class TestSchedulerAndRegistry(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        storage.init(str(Path(self._tmp.name) / "sched.db"))

    def tearDown(self) -> None:
        storage.close()
        self._tmp.cleanup()

    async def test_process_due_scheduled_delivers_and_removes_job(self) -> None:
        try:
            from modules.sender import process_due_scheduled
        except ModuleNotFoundError:
            self.skipTest("telethon not installed in this environment")

        now = time.time()
        due_id = storage.add_scheduled(777, "Scheduled ping", now - 1)
        later_id = storage.add_scheduled(888, "Future ping", now + 300)

        fake_client = AsyncMock()
        fake_client.send_message = AsyncMock()

        count = await process_due_scheduled(fake_client, now=now)
        self.assertEqual(count, 1)
        fake_client.send_message.assert_awaited_once_with(777, "Scheduled ping")

        remaining = [j["id"] for j in storage.list_scheduled()]
        self.assertNotIn(due_id, remaining)
        self.assertIn(later_id, remaining)

    async def test_all_commands_load_with_zero_regex_conflicts(self) -> None:
        try:
            from telethon import TelegramClient
            from telethon.sessions import MemorySession

            from core import REGISTRY, load_modules
        except ModuleNotFoundError:
            self.skipTest("telethon not installed in this environment")

        os.environ.setdefault("API_ID", "123456")
        os.environ.setdefault("API_HASH", "0" * 32)
        config.reset_config()

        client = TelegramClient(MemorySession(), 123456, "0" * 32)
        count = load_modules(client, ".")
        self.assertGreaterEqual(count, 20)

        compiled = [
            (c.usage, re.compile(rf"^\.{c.pattern}$", re.IGNORECASE | re.DOTALL))
            for c in REGISTRY
        ]
        for usage, _ in compiled:
            probe = usage.split(" ")[0]
            hits = [u for u, p in compiled if p.match(probe)]
            self.assertLessEqual(len(hits), 1, f"Pattern conflict on {probe}: {hits}")


if __name__ == "__main__":
    unittest.main()

"""Unit tests for the zero-dependency atomic spool queue (notify_client & modules/notify)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import config
import notify_client


class TestNotifyClient(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._prev = os.environ.get("NOTIFY_SPOOL_DIR")
        os.environ["NOTIFY_SPOOL_DIR"] = self._tmp.name

    def tearDown(self) -> None:
        if self._prev is None:
            os.environ.pop("NOTIFY_SPOOL_DIR", None)
        else:
            os.environ["NOTIFY_SPOOL_DIR"] = self._prev
        self._tmp.cleanup()

    def test_notify_writes_atomic_json_payload(self) -> None:
        queued = notify_client.notify("@alice", "Deployment finished.")
        self.assertTrue(queued.is_file())
        self.assertEqual(queued.suffix, ".json")
        self.assertFalse(queued.name.startswith("."))

        payload = json.loads(queued.read_text(encoding="utf-8"))
        self.assertEqual(payload["target"], "@alice")
        self.assertEqual(payload["text"], "Deployment finished.")
        self.assertIn("queued_at", payload)

    def test_notify_rejects_empty_target_or_text(self) -> None:
        with self.assertRaises(ValueError):
            notify_client.notify("", "hello")
        with self.assertRaises(ValueError):
            notify_client.notify("@alice", "")


class TestNotifySpoolProcessing(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "API_ID",
                "API_HASH",
                "NOTIFY_SPOOL_DIR",
                "NOTIFY_MIN_DELAY",
                "NOTIFY_MAX_DELAY",
            )
        }
        os.environ["API_ID"] = "123456"
        os.environ["API_HASH"] = "0" * 32
        os.environ["NOTIFY_SPOOL_DIR"] = self._tmp.name
        os.environ["NOTIFY_MIN_DELAY"] = "0"
        os.environ["NOTIFY_MAX_DELAY"] = "0"
        config.reset_config()

    def tearDown(self) -> None:
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        config.reset_config()
        self._tmp.cleanup()

    async def test_deliver_quarantine_and_retry_flow(self) -> None:
        try:
            from modules import notify as notify_mod
        except ModuleNotFoundError:
            self.skipTest("telethon not installed in this environment")

        # 1. Valid notification -> delivered and deleted
        good = notify_client.notify("@alice", "Server healthy")
        # 2. Malformed JSON -> quarantined with .error.txt
        bad_json = Path(self._tmp.name) / "000-bad.json"
        bad_json.write_text("{not valid json", encoding="utf-8")
        # 3. In-progress dotfile -> ignored
        dotfile = Path(self._tmp.name) / ".inprogress.json"
        dotfile.write_text('{"target":"@x","text":"y"}', encoding="utf-8")

        fake_client = AsyncMock()
        fake_client.get_entity = AsyncMock(return_value="entity-alice")
        fake_client.send_message = AsyncMock()

        await notify_mod._process_pending(fake_client)

        self.assertFalse(good.exists())
        fake_client.send_message.assert_awaited_once_with("entity-alice", "Server healthy")
        self.assertTrue(dotfile.exists())

        failed_file = notify_mod.failed_dir() / "000-bad.json"
        self.assertTrue(failed_file.is_file())
        self.assertTrue(failed_file.with_suffix(".error.txt").is_file())

        # Retry moves quarantined JSON back to spool and cleans .error.txt
        requeued = notify_mod.retry_failed_queue()
        self.assertEqual(requeued, 1)
        self.assertTrue((Path(self._tmp.name) / "000-bad.json").is_file())
        self.assertFalse(failed_file.with_suffix(".error.txt").exists())

    async def test_floodwait_keeps_file_queued_without_quarantine(self) -> None:
        try:
            from telethon.errors import FloodWaitError

            from modules import notify as notify_mod
        except ModuleNotFoundError:
            self.skipTest("telethon not installed in this environment")

        queued = notify_client.notify("@bob", "Transient rate limit test")

        fake_client = AsyncMock()
        fake_client.get_entity = AsyncMock(return_value="entity-bob")

        exc = FloodWaitError(request=None, capture=12)
        fake_client.send_message = AsyncMock(side_effect=exc)

        with patch("modules.notify.resolve_peer", AsyncMock(return_value="entity-bob")):
            await notify_mod._process_pending(fake_client)

        # File must remain in spool (NOT quarantined)
        self.assertTrue(queued.is_file())
        self.assertEqual(list(notify_mod.failed_dir().glob("*.json")) if notify_mod.failed_dir().exists() else [], [])


if __name__ == "__main__":
    unittest.main()

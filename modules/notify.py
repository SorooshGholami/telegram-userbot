"""Local notification queue - lets your own scripts trigger Telegram messages
without importing Telethon or touching the running client directly.

Other scripts drop a JSON file into the spool directory (see notify_client.py
at the project root for a zero-dependency helper) and this module picks it up
within NOTIFY_POLL_INTERVAL seconds and sends it using the already-authenticated
session.

Queue file format: {"target": "@username or id or phone", "text": "message"}
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import random
import time
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import FloodWaitError, PeerFloodError

from config import anchor_path, get_config
from core import command, register_task, resolve_peer

log = logging.getLogger("userbot.notify")

GROUP = "Automation"


def spool_dir() -> Path:
    """Resolve the active spool directory anchored to PROJECT_ROOT."""
    return anchor_path(get_config().notify_spool_dir)


def failed_dir() -> Path:
    """Resolve the quarantine directory for permanently undeliverable files."""
    return spool_dir() / "failed"


def setup(client: TelegramClient) -> None:
    sdir = spool_dir()
    fdir = failed_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    fdir.mkdir(parents=True, exist_ok=True)
    # Queue files carry recipient identifiers and message text - keep them private
    # regardless of the process umask.
    os.chmod(sdir, 0o700)
    os.chmod(fdir, 0o700)

    # load_modules() is called from async main() at runtime and from selftest.py
    # where no event loop exists. Only start the poller when a loop is running.
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        log.debug("No running event loop - notification poller not started.")
        return

    register_task(loop.create_task(_poll_loop(client), name="notify-spool-poller"))


async def _poll_loop(client: TelegramClient) -> None:
    cfg = get_config()
    log.info("Notification queue watching %s every %ss", spool_dir(), cfg.notify_poll_interval)
    while True:
        try:
            await _process_pending(client)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the poll loop must never die
            log.exception("Notification poll cycle failed")
        await asyncio.sleep(get_config().notify_poll_interval)


async def _process_pending(client: TelegramClient) -> None:
    cfg = get_config()
    sdir = spool_dir()
    if not sdir.is_dir():
        return

    # Dotfiles are in-progress atomic writes from notify_client.py - never read those.
    files = sorted(p for p in sdir.glob("*.json") if not p.name.startswith("."))

    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Bad queue file %s: %s", path.name, exc)
            _quarantine(path, str(exc))
            continue

        if not isinstance(payload, dict):
            _quarantine(path, "JSON payload must be an object")
            continue

        target = str(payload.get("target", "")).strip()
        text = str(payload.get("text", "")).strip()
        if not target or not text:
            _quarantine(path, "missing 'target' or 'text'")
            continue

        entity = await resolve_peer(client, target)
        if entity is None:
            _quarantine(path, f"could not resolve target '{target}'")
            continue

        try:
            await client.send_message(entity, text)
            log.info("Notification sent to %s", target)
            path.unlink(missing_ok=True)
        except FloodWaitError as exc:
            # Transient, not a bad message. Leave the file queued and back off;
            # quarantining here would silently drop a perfectly valid notification.
            log.warning("FloodWait %ss - pausing this cycle, %s stays queued", exc.seconds, path.name)
            return
        except PeerFloodError:
            log.error("PeerFloodError - Telegram flagged this account. Halting this cycle.")
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("Send to %s failed: %s", target, exc)
            _quarantine(path, str(exc))
            continue

        # A small randomised gap between queued sends, even at low daily volume -
        # a burst of perfectly back-to-back sends is still an unnatural pattern.
        await asyncio.sleep(random.uniform(cfg.notify_min_delay, cfg.notify_max_delay))


def _quarantine(path: Path, reason: str) -> None:
    """Move an unsendable file to failed/ and record why, for later inspection."""
    try:
        fdir = failed_dir()
        fdir.mkdir(parents=True, exist_ok=True)
        dest = fdir / path.name
        path.replace(dest)
        dest.with_suffix(".error.txt").write_text(f"{time.ctime()}  {reason}\n", encoding="utf-8")
    except OSError:
        log.exception("Could not quarantine %s - deleting it to avoid a retry loop", path.name)
        path.unlink(missing_ok=True)


def retry_failed_queue() -> int:
    """Move all quarantined .json files from failed/ back into the active spool."""
    sdir = spool_dir()
    fdir = failed_dir()
    if not fdir.is_dir():
        return 0
    sdir.mkdir(parents=True, exist_ok=True)
    moved = 0
    for item in sorted(fdir.glob("*.json")):
        err_file = item.with_suffix(".error.txt")
        item.replace(sdir / item.name)
        err_file.unlink(missing_ok=True)
        moved += 1
    return moved


def clear_failed_queue() -> int:
    """Delete all quarantined files in failed/."""
    fdir = failed_dir()
    if not fdir.is_dir():
        return 0
    removed = 0
    for item in list(fdir.iterdir()):
        if item.is_file():
            item.unlink(missing_ok=True)
            if item.suffix == ".json":
                removed += 1
    return removed


@command(
    r"queue(?: (retry|clear))?",
    usage=".queue [retry|clear]",
    desc="Inspect, retry, or clear the local notification spool",
    group=GROUP,
)
async def queue_cmd(event) -> None:
    action = (event.pattern_match.group(1) or "").lower()
    if action == "retry":
        count = retry_failed_queue()
        await event.edit(f"Re-queued <b>{count}</b> failed notification(s).", parse_mode="html")
        return
    if action == "clear":
        count = clear_failed_queue()
        await event.edit(f"Cleared <b>{count}</b> failed notification(s).", parse_mode="html")
        return

    sdir = spool_dir()
    fdir = failed_dir()
    pending = sorted(p for p in sdir.glob("*.json") if not p.name.startswith(".")) if sdir.is_dir() else []
    failed = sorted(fdir.glob("*.json")) if fdir.is_dir() else []

    lines = [
        "<b>Notification Queue</b>",
        f"Pending: <b>{len(pending)}</b>",
        f"Quarantined (failed): <b>{len(failed)}</b>",
    ]
    for item in failed[:5]:
        err_path = item.with_suffix(".error.txt")
        reason = err_path.read_text(encoding="utf-8").strip() if err_path.is_file() else "unknown"
        lines.append(f"  <code>{html.escape(item.name)}</code> - {html.escape(reason[:90])}")
    if failed:
        lines.append("\nUse <code>.queue retry</code> or <code>.queue clear</code>.")
    await event.edit("\n".join(lines), parse_mode="html")

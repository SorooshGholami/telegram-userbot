"""Sending: single messages, persistent SQLite scheduled messages, and rate-limited bulk delivery.

Design note: bulk sending deliberately only delivers to peers you already have a
dialog with. Group-member scraping and cold DMs are not implemented - they lead
to PeerFloodError and account bans, not to reliable operations.
"""
from __future__ import annotations

import asyncio
import html
import logging
import random
import time

from telethon import TelegramClient
from telethon.errors import FloodWaitError, PeerFloodError

import storage
from config import PROJECT_ROOT, get_config
from core import command, register_task, resolve_peer

log = logging.getLogger("userbot.sender")

GROUP = "Sending"
SCHED_POLL_INTERVAL = 2.0


def _human_remaining(seconds: float) -> str:
    rem = max(0, int(seconds))
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


async def _known_dialog_ids(client) -> set[int]:
    """Fetch the dialog list once. Repeated iter_dialogs calls invite FloodWait."""
    return {dialog.entity.id async for dialog in client.iter_dialogs() if dialog.entity}


async def _resolve_known_peer(client, raw: str, known: set[int] | None = None):
    """Return the target only if it already appears in your dialog list. Used by .bulk."""
    entity = await resolve_peer(client, raw)
    if entity is None:
        return None
    if known is None:
        known = await _known_dialog_ids(client)
    return entity if entity.id in known else None


async def _copy_to(client, entity, source) -> None:
    """Send an existing message to another peer, preserving media and formatting."""
    if source.media:
        await client.send_file(
            entity,
            source.media,
            caption=source.message or "",
            formatting_entities=source.entities,
        )
    else:
        await client.send_message(entity, source.message, formatting_entities=source.entities)


def setup(client: TelegramClient) -> None:
    """Start the persistent SQLite scheduled-message dispatcher when an event loop exists."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        log.debug("No running event loop - scheduled dispatcher not started.")
        return
    register_task(loop.create_task(_scheduler_loop(client), name="scheduled-dispatcher"))


async def _scheduler_loop(client: TelegramClient) -> None:
    log.info("Persistent scheduler active (poll every %.1fs)", SCHED_POLL_INTERVAL)
    while True:
        try:
            await process_due_scheduled(client)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - background loop must never die
            log.exception("Scheduler poll cycle failed")
        await asyncio.sleep(SCHED_POLL_INTERVAL)


async def process_due_scheduled(client: TelegramClient, now: float | None = None) -> int:
    """Deliver all due scheduled messages stored in SQLite. Returns count sent."""
    due = storage.due_scheduled(now=now)
    sent = 0
    for job in due:
        try:
            await client.send_message(job["chat_id"], job["text"])
            storage.del_scheduled(job["id"])
            sent += 1
            log.info("Delivered scheduled job #%s to chat %s", job["id"], job["chat_id"])
        except FloodWaitError as exc:
            log.warning("FloodWait %ss delivering scheduled job #%s; retrying later", exc.seconds, job["id"])
            return sent
        except PeerFloodError:
            log.error("PeerFloodError delivering scheduled job #%s; pausing scheduler", job["id"])
            return sent
        except Exception:  # noqa: BLE001
            log.exception("Dropping undeliverable scheduled job #%s", job["id"])
            storage.del_scheduled(job["id"])
    return sent


@command(
    r"send (\S+) ([\s\S]+)",
    usage=".send <@user|id> <text>",
    desc="Send a message to anyone Telegram can resolve",
    group=GROUP,
)
async def send_cmd(event) -> None:
    target_raw, text = event.pattern_match.group(1), event.pattern_match.group(2)

    entity = await resolve_peer(event.client, target_raw)
    if entity is None:
        await event.edit(
            "Couldn't resolve that target. It may not exist, or their privacy "
            "settings block messages from you."
        )
        return

    await event.client.send_message(entity, text)
    await event.edit(f"Sent to <code>{html.escape(target_raw)}</code>", parse_mode="html")


@command(
    r"sched (\d+)([smh]) ([\s\S]+)",
    usage=".sched <10m> <text>",
    desc="Schedule a persistent message to this chat (survives restarts)",
    group=GROUP,
)
async def sched_cmd(event) -> None:
    amount = int(event.pattern_match.group(1))
    unit = event.pattern_match.group(2).lower()
    text = event.pattern_match.group(3)

    seconds = amount * {"s": 1, "m": 60, "h": 3600}[unit]
    if seconds <= 0 or seconds > 7 * 86_400:
        await event.edit("Delay must be between 1s and 7 days (168h).")
        return

    job_id = storage.add_scheduled(event.chat_id, text, time.time() + seconds)
    await event.edit(
        f"Scheduled job <code>#{job_id}</code> in <b>{amount}{unit}</b> (persisted in SQLite).",
        parse_mode="html",
    )


@command(
    r"scheds",
    usage=".scheds",
    desc="List pending scheduled messages",
    group=GROUP,
)
async def list_sched_cmd(event) -> None:
    jobs = storage.list_scheduled()
    if not jobs:
        await event.edit("No pending scheduled messages.")
        return

    now = time.time()
    lines = ["<b>Scheduled messages</b>"]
    for job in jobs:
        preview = html.escape(job["text"][:48] + ("..." if len(job["text"]) > 48 else ""))
        eta = _human_remaining(job["send_at"] - now)
        lines.append(f"  <code>#{job['id']}</code> in <b>{eta}</b> (chat <code>{job['chat_id']}</code>) - {preview}")
    await event.edit("\n".join(lines), parse_mode="html")


@command(
    r"unsched (\d+)",
    usage=".unsched <id>",
    desc="Cancel a pending scheduled message",
    group=GROUP,
)
async def unsched_cmd(event) -> None:
    job_id = int(event.pattern_match.group(1))
    ok = storage.del_scheduled(job_id)
    await event.edit(
        f"Cancelled scheduled job <code>#{job_id}</code>." if ok else f"No scheduled job <code>#{job_id}</code>.",
        parse_mode="html",
    )


@command(
    r"bulk",
    usage=".bulk (as a reply)",
    desc="Rate-limited bulk send to targets.txt",
    group=GROUP,
)
async def bulk_cmd(event) -> None:
    cfg = get_config()
    reply = await event.get_reply_message()
    if not reply:
        await event.edit("Reply to the message you want to send.")
        return

    targets_file = PROJECT_ROOT / "targets.txt"
    try:
        with targets_file.open(encoding="utf-8") as handle:
            raw_targets = [
                line.strip()
                for line in handle
                if line.strip() and not line.lstrip().startswith("#")
            ]
    except FileNotFoundError:
        await event.edit("<code>targets.txt</code> not found.", parse_mode="html")
        return

    if len(raw_targets) > cfg.bulk_cap:
        await event.edit(
            f"You have {len(raw_targets)} targets but the safe cap is <b>{cfg.bulk_cap}</b>.\n"
            "Shorten the list, or raise BULK_CAP in .env at your own risk.",
            parse_mode="html",
        )
        return

    status = await event.edit(f"Starting delivery to {len(raw_targets)} targets...")
    known = await _known_dialog_ids(event.client)  # fetched once, not per target
    sent = skipped = failed = 0

    for index, raw in enumerate(raw_targets, start=1):
        entity = await _resolve_known_peer(event.client, raw, known)
        if entity is None:
            skipped += 1
            continue

        try:
            await _copy_to(event.client, entity, reply)
            sent += 1
        except PeerFloodError:
            await status.edit(
                f"<b>Stopped at {index}/{len(raw_targets)}</b>\n"
                "Telegram flagged this account as a spammer. Stand down for a few hours.",
                parse_mode="html",
            )
            return
        except FloodWaitError as exc:
            if exc.seconds > 300:
                await status.edit(f"Stopped: FloodWait of {exc.seconds}s.")
                return
            await asyncio.sleep(exc.seconds + 2)
            failed += 1
        except Exception:  # noqa: BLE001
            failed += 1

        if index % 5 == 0:
            await status.edit(f"{index}/{len(raw_targets)} - delivered: {sent}")

        # Randomised delay: a machine-regular cadence is exactly what anti-spam looks for.
        await asyncio.sleep(random.uniform(cfg.bulk_min_delay, cfg.bulk_max_delay))

    await status.edit(
        f"<b>Done</b>\nDelivered: {sent}\nSkipped (no dialog): {skipped}\nErrors: {failed}",
        parse_mode="html",
    )

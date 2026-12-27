# Telegram Userbot (Telethon v2.0)

[![CI](https://github.com/SorooshGholami/telegram-userbot/actions/workflows/ci.yml/badge.svg)](https://github.com/SorooshGholami/telegram-userbot/actions/workflows/ci.yml)
![Python 3.10–3.13](https://img.shields.io/badge/Python-3.10--3.13-3776ab)
![Telethon](https://img.shields.io/badge/MTProto-Telethon-26a5e4)
![License](https://img.shields.io/badge/License-Proprietary-slate)

A modular, self-hosted **Telethon userbot** running on your personal Telegram account — dot-command automation, persistent SQLite (WAL) scheduling, hardened systemd deployment, and a zero-dependency **atomic file-spool queue** so your own Linux/Python/Bash scripts can push Telegram notifications without touching Telethon or conflicting with the live session.

Target platform: any Linux with Python 3.10 or newer — desktop, Raspberry Pi, or VPS.

![Telegram Userbot v2.0 — Architecture & Runtime Overview](docs/preview-overview.png)

---

## Architecture

```mermaid
flowchart LR
    A[External Scripts<br/>cron / Bash / Python] -->|"notify_client.py<br/>(atomic .tmp → .json)"| B[(notify_spool/)]
    B -->|polled every 5s| C[modules/notify.py<br/>FloodWait-safe + failed/]
    D[Your Telegram<br/>Dot-Commands] --> E[core.py<br/>@command + autoloader + safe]
    E --> F[(SQLite WAL<br/>userbot.db: kv · notes · scheduled)]
    F -->|persistent dispatcher| G[modules/sender.py<br/>.send · .sched · .bulk]
    C --> H[Single Telethon MTProto Session]
    E --> H
    G --> H
```

### What is new in v2.0

- **Persistent SQLite (WAL) Scheduler:** `.sched` jobs are now stored in SQLite (`scheduled` table) and dispatched by a background loop, surviving restarts cleanly — with `.scheds` to list pending jobs and `.unsched <id>` to cancel them.
- **Interactive Queue Management (`.queue`):** Inspect pending/quarantined `notify_spool/` items directly from Telegram, re-queue failed deliveries with `.queue retry`, or purge them with `.queue clear`.
- **Hardened File Upload Guard:** `.up <path>` now blocks accidental uploads of credentials, sessions, databases, and SSH keys (`.env`, `*.session`, `userbot.db*`, `*.pem`/`*.key`) and supports an optional `UPLOAD_ROOT` directory jail.
- **Lazy Config & Clean Shutdown:** Removed import-time `.env` crashes, anchored all relative paths (`targets.txt`, `downloads/`, `userbot.db`, `notify_spool/`) to the project root, and added clean cancellation of background tasks + SQLite close on exit.
- **Full Test Suite, Linting & Docker:** Added `tests/` (`pytest` / `unittest`), `ruff` + `shellcheck` in GitHub Actions CI across Python 3.10–3.13, `pyproject.toml`, and `Dockerfile`.

---

## Requirements

| | |
|---|---|
| Python | 3.10+ (`slots=True` on dataclasses) |
| System packages | `python3`, `python3-venv`, `python3-pip` |
| Credentials | `API_ID` and `API_HASH` from [my.telegram.org](https://my.telegram.org) → API development tools |
| Network | Outbound access to Telegram data centres |

On Debian/Ubuntu:

```bash
sudo apt install python3 python3-venv python3-pip
```

---

## Quick start

```bash
git clone https://github.com/SorooshGholami/telegram-userbot.git
cd telegram-userbot
bash install.sh
source .venv/bin/activate
python selftest.py          # offline health check, no network calls
python userbot.py           # first run: asks for phone number and login code
```

Then, in Saved Messages, send `.ping` followed by `.help`.

> **`userbot.session` is equivalent to full access to your account.** Anyone holding that file logs in without a phone number or code. It is covered by `.gitignore`. Keep its permissions at `600` and never copy it to a shared machine.

---

## Notifications from your own scripts

Push a Telegram message from any Bash or Python script without importing Telethon or opening a second MTProto connection:

```bash
python3 notify_client.py "@username" "Order #4821 just shipped."
```

```python
from notify_client import notify
notify("@username", "Order #4821 just shipped.")
```

`notify_client.py` writes a small JSON file atomically (`.tmp` → rename) into `notify_spool/`. The running userbot (`modules/notify.py`) polls that directory (`NOTIFY_POLL_INTERVAL`, default `5s`) and sends each message over its single authenticated session with a randomised gap (`NOTIFY_MIN_DELAY`–`NOTIFY_MAX_DELAY`, default `2–6s`).

- **Why a file queue instead of an HTTP API:** A Telethon session tolerates one active connection. A local `0700` spool directory needs no open port, no auth token, and zero dependencies in calling scripts.
- **Failure handling:** Permanently undeliverable files move to `notify_spool/failed/` alongside a `.error.txt` reason (inspect/retry anytime via `.queue`). Transient `FloodWaitError` pauses the cycle and leaves the message safely queued.

---

## Commands

| Group | Command | What it does |
|---|---|---|
| Basic | `.ping` | Round-trip latency |
| | `.help [command]` | List commands, or details for one |
| | `.id` | Your ID, the chat ID, or the replied user's ID |
| | `.info` | Details about the replied user |
| | `.me` | Account summary and dialog counts |
| Sending | `.send @user text` | Send to anyone Telegram can resolve |
| | `.sched 10m text` | Persistent delayed send (`s` / `m` / `h`, survives restarts) |
| | `.scheds` | List pending scheduled messages and ETAs |
| | `.unsched <id>` | Cancel a pending scheduled message |
| | `.bulk` | Rate-limited bulk send from `targets.txt`, known dialogs only |
| Automation | `.afk [reason]` | Auto-reply while away (120s per-chat cooldown) |
| | `.unafk` | Turn it off (any manual message also does) |
| | `.queue [retry\|clear]` | Inspect, retry, or clear `notify_spool/` & `failed/` |
| Chat | `.purge` | Delete your messages from the reply up to now (cap 1000) |
| | `.del` | Delete the replied message |
| | `.pin [loud]` | Pin a message |
| | `.mute` / `.unmute` | Mute a user (supergroups/channels, needs admin rights) |
| Tools | `.save <name>` / `.get` / `.notes` / `.delnote` | Quick SQLite notes |
| | `.dl` | Download media from a replied message |
| | `.up <path>` | Upload a host file (blocks secrets/sessions + optional `UPLOAD_ROOT`) |

---

## Running it permanently (systemd or Docker)

### systemd (recommended)

`install.sh --service` renders a hardened unit file with your actual user and directory baked in:

```bash
bash install.sh --service
source .venv/bin/activate && python userbot.py    # log in interactively once, then Ctrl+C
sudo cp systemd/userbot.rendered.service /etc/systemd/system/userbot.service
sudo systemctl daemon-reload
sudo systemctl enable --now userbot
journalctl -u userbot -f
```

The unit ships with `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`, `ProtectHome=read-only`, and `StartLimitBurst=5` / `300s`.

### Without systemd

```bash
bash run.sh     # nohup in the background, logs to userbot.log
bash stop.sh    # SIGTERM
```

### Docker

Create `.env` and log in interactively once to generate `userbot.session`, then run:

```bash
docker build -t telegram-userbot .
docker run -d --name telegram-userbot --restart unless-stopped \
  --env-file .env \
  -v "$(pwd)/userbot.session:/app/userbot.session" \
  -v "$(pwd)/userbot.db:/app/userbot.db" \
  -v "$(pwd)/notify_spool:/app/notify_spool" \
  telegram-userbot
```

---

## What is deliberately not included, and why

**Group-member scraping, cold DMs, and mass group-adding.** Those patterns trigger `PeerFloodError`, messaging restrictions, and permanent account bans while breaching Telegram's terms of service. Instead, `.bulk` only delivers to peers already in your dialog list, with a randomised 15–40 second delay, a cap of 50 targets per run, and an immediate halt on `PeerFloodError`.

---

## Adding a module

Create a file under `modules/`:

```python
from core import command

@command(r"echo ([\s\S]+)", usage=".echo <text>", desc="Repeat text", group="Tools")
async def echo(event):
    await event.edit(event.pattern_match.group(1))
```

Loading is automatic — no manual registration. For non-command handlers or background loops, define `setup(client)` in the same file (see `modules/afk.py` and `modules/notify.py`).

---

## Verification & tests

```bash
pytest -v
ruff check config.py core.py storage.py notify_client.py selftest.py userbot.py modules tests
shellcheck *.sh
python selftest.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) for guidelines and security reporting.

---

## License

**Proprietary — All Rights Reserved.** This repository is a **public source-available preview**; no licence is granted to use, copy, modify, or distribute the software without prior written permission. See [LICENSE](LICENSE).

## Disclaimer

Automating a personal Telegram account carries risk that no amount of code can remove. Sending at machine pace or volume triggers Telegram's anti-spam systems and can get the account restricted or banned, whatever tool is used. This project caps and randomises its bulk paths for that reason. You are responsible for how you use it and for staying within Telegram's terms of service.

<div align="center">

# ItsMrULPBot ⚙️

**Telegram ULP toolkit** — search, extract and process text databases with a
fully asynchronous [Telethon](https://docs.telethon.dev) bot powered by
[ripgrep](https://github.com/BurntSushi/ripgrep).

**Creator & maintainer:** [hithmast](https://github.com/hithmast) (Ali Emara)

</div>

---

## 👋 About

`ItsMrULPBot` keeps a folder of `.txt` databases on the server and lets you
query it from Telegram:

- **`/ulp`** – ripgrep the whole datastore for a keyword and return the matching
  ULP records as a text file.
- **`/extract`** – pull a specific format out of the datastore *or* out of a
  `.txt` file you reply to (mail:pass, user:pass, number:pass, domains, URLs).
- **`/cmb`** – turn keyword matches into combo files (`user:pass` pairs).
- **`/add` / `/files` / `/clean`** – owner/admin tools to upload, browse and
  purge the databases.

Everything runs server-side: the bot only ships the result file back to you.

## ✨ Highlights

| | |
|---|---|
| 🚀 **Fully async** | `asyncio` + `uvloop`, CPU work pushed to a thread pool |
| ⚡ **ripgrep powered** | Millisecond full-database search, hard 60s timeout |
| 🧹 **No leftovers** | Generated files are removed from `downloads/` after delivery |
| 🧠 **Deduplicated** | Case-insensitive de-duplication with per-run statistics |
| 🛡️ **TLD filter** | Targeted blocking of noisy `.eg`, `.gov`, `.edu` records |
| ⏳ **Session TTL** | Temporary command state expires after 5 minutes of inactivity |
| 🔐 **Private by default** | `/add`, `/files`, `/clean` and `/cmb` are owner/admin only |
| 📦 **No hard dependencies** | Only `telethon`, `uvloop` and `cryptg` |

## 📖 Commands

Every command accepts the prefixes `/`, `!`, `.`, `,`, `$`, `#`.

| Command | Who | Description |
|---|---|---|
| `/start` | everyone | Welcome message + main menu |
| `/help`, `/cmds` | everyone | Show the command list |
| `/ulp <keyword>` | everyone | Search the datastore, returns a ULP file |
| `/extract <keyword>` | everyone | Extract a format from the datastore |
| `/extract` + reply | everyone | Extract a format from the replied `.txt` file |
| `/cmb <keyword>` | owner/admin* | Build combo files for a keyword |
| `/add <count>` | owner/admin | Receive and store `<count>` `.txt` databases |
| `/files` | owner/admin | Browse the stored databases |
| `/clean` | owner/admin | Show storage stats and purge `data/`/`downloads/` |

\* `/cmb` is restricted by default because it produces credential material.
Set `COMBO_REQUIRE_AUTH=0` to open it to every user.

## ✅ Requirements

- Python **3.9+** (3.11 recommended)
- [`rg`](https://github.com/BurntSushi/ripgrep) **on `PATH`** — without it
  every search command fails with *"ripgrep binary not found"*
- Telegram `API_ID` / `API_HASH` and a bot token from [@BotFather](https://t.me/BotFather)

```bash
# Debian/Ubuntu
sudo apt install ripgrep
# Amazon Linux 2023 (aarch64)
sudo dnf install -y python3.11 python3.11-pip
curl -fsSL -o /tmp/rg.tar.gz \
  https://github.com/BurntSushi/ripgrep/releases/download/14.1.1/ripgrep-14.1.1-aarch64-unknown-linux-gnu.tar.gz
tar -xzf /tmp/rg.tar.gz -C /tmp
sudo install -m 0755 /tmp/ripgrep-14.1.1-aarch64-unknown-linux-gnu/rg /usr/local/bin/rg
```

## 🚀 Installation

```bash
git clone https://github.com/hithmast/ItsMrULPBot.git
cd ItsMrULPBot

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp config.example.py config.py   # then fill in your credentials
$EDITOR config.py

python main.py
```

`config.py` is **git-ignored**. Every value can also be supplied through the
environment, which is what the systemd unit below does:

| Setting | Env var | Default | Purpose |
|---|---|---|---|
| `API_ID` | `API_ID` | – | Telegram API id |
| `API_HASH` | `API_HASH` | – | Telegram API hash |
| `BOT_TOKEN` | `BOT_TOKEN` | – | Bot token from @BotFather |
| `OWNER_ID` | `OWNER_ID` | – | Telegram user id of the owner |
| `ADMIN_ID` | `ADMIN_ID` | – | Telegram user id of the admin |
| `UPDATE_CHANNEL_URL` | `UPDATE_CHANNEL_URL` | `t.me/LegioNLeakeRs` | Announcements channel |
| `COMBO_REQUIRE_AUTH` | `COMBO_REQUIRE_AUTH` | `1` | Restrict `/cmb` to admins |
| `RG_TIMEOUT_SECONDS` | `RG_TIMEOUT_SECONDS` | `60` | ripgrep timeout |
| `SESSION_TTL_SECONDS` | `SESSION_TTL_SECONDS` | `300` | Command session TTL |

## 🖥️ VPS deployment (systemd)

```ini
# /etc/systemd/system/itsmrulpbot.service
[Unit]
Description=ItsMrULPBot Telegram bot
After=network-online.target

[Service]
Type=simple
User=ec2-user
WorkingDirectory=/home/ec2-user/ItsMrULPBot
ExecStart=/home/ec2-user/ItsMrULPBot/.venv/bin/python main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now itsmrulpbot
sudo journalctl -u itsmrulpbot -f
```

## 🗂️ Project layout

```
ItsMrULPBot/
├── main.py            # entry point: starts the client, loads handlers
├── bot.py             # shared Telethon client
├── config.py          # runtime configuration (git-ignored)
├── config.example.py  # configuration template
├── core/              # /start handler
├── modules/           # /ulp, /extract, /cmb, /add, /files, /clean, menus
├── helpers/           # buttons, branding, logging, progress bar, wrappers
├── utils/             # ripgrep engine, de-duplication, datastore helpers
├── data/              # searched databases (*.txt)
└── downloads/         # generated files (auto-cleaned)
```

## 🔒 Security notes

- `config.py`, `*.session`, `*.pem` and `data/*.txt` are git-ignored — never
  commit credentials, API sessions or the databases.
- Rotate the bot token if it was ever shared in a chat, a screenshot or a
  commit; a token is a full takeover of the bot.
- `OWNER_ID` / `ADMIN_ID` are the only accounts allowed to upload, browse or
  delete databases, and to build combos.
- Keep `ripgrep` timeouts and the session TTL in place: they are the two
  guards against runaway CPU usage and unbounded memory growth.

## 📜 Credits & license

Originally created by **Abir Arafat Chawdhury** ([@abirxdhack](https://github.com/abirxdhack))
as [ItsMrULPBot](https://github.com/abirxdhack/ItsMrULPBot). This fork is
maintained, rebranded and hardened by **hithmast**
([Ali Emara](https://github.com/hithmast)).

Released under the [MIT License](LICENSE).

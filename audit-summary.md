# ULPHunter Audit & Rebrand Summary

**Owner / creator:** [hithmast](https://github.com/hithmast) (Ali Emara)
**Upstream base:** [abirxdhack/ItsMrULPBot](https://github.com/abirxdhack/ItsMrULPBot) (MIT)
**Status:** re-branded, hardened, renamed to **ULPHunter**, deployed and verified on the VPS (`ec2-user@44.233.153.144`).

### Naming

| Layer | Value |
|---|---|
| Project / package | `ULPHunter` (`config.PROJECT_NAME`, `pyproject.toml`) |
| GitHub repository | https://github.com/hithmast/ULPHunter |
| Telegram display name | `ULPHunter` (Bot API `setMyName`) |
| Telegram @username | still `@lololololalalalalaulpbot` — a username change must be made through @BotFather (`/setusername`) |
| VPS directory | `~/ULPHunter` |

---

## 1. Configuration

| Setting | Value |
|---|---|
| `API_ID` | `25326018` |
| `API_HASH` | set in `config.py` (git-ignored) |
| `BOT_TOKEN` | set in `config.py` (git-ignored) |
| `OWNER_ID` | `5202910246` |
| `ADMIN_ID` | `5202910246` |
| Bot identity | `@lololololalalalalaulpbot` (display name `ULPHunter`) |
| `UPDATE_CHANNEL_URL` | `t.me/LegioNLeakeRs` |

`config.py` now reads every value from the environment first, so the repository
can stay secret-free. `config.example.py` is the template for fresh checkouts.

---

## 2. Fixed in this pass

### Runtime bugs (would break the bot)

| # | Issue | Fix |
|---|---|---|
| 1 | `modules/clean.py` used `time.time()` **without importing `time`** and referenced an undefined `_sessions` dict → `NameError` on every `/files` and `/clean` call | Added `import time` and `_sessions: Dict[int, Dict] = {}` |
| 2 | `helpers/buttons.py` imported `KeyboardButtonUrl` / `KeyboardButtonCallback` — removed in Telethon 1.46 → `ImportError`, the bot could not even start | Rebuilt on `telethon.Button.inline` / `Button.url` |
| 3 | Circular import: `bot.py` → `helpers` → `helpers.botutils` → `bot.py`. `import bot` (or any tool importing it first) crashed with `ImportError` | `helpers/botutils.py` now resolves the client lazily through `_get_client()` |
| 4 | `main.py` imported `uvloop` unconditionally → crash on Windows / minimal installs | Optional import with a fallback to the default loop |
| 5 | `main.py` logged a mangled emoji (`"Bot Successfully Started! 💥"` → `??`) and hid the bot username | Clean log line: `Bot Successfully Started! (@handle | id=...)` |
| 6 | `data/` and `downloads/` were only created on demand → "Database Empty" on a fresh install | `main.ensure_directories()` creates both at startup |
| 7 | `pyproject.toml` pointed at a missing `README.md` and declared an invalid console script (`main:asyncio.run(run_bot())`) → `pip install .` failed | Real `README.md`, `LICENSE`, and a `main:main` entry point |

### Correctness / integrity

| # | Issue | Fix |
|---|---|---|
| 8 | Blocked TLDs (`eg`, `gov`, `edu`) were only enforced by `/cmb`; `/ulp` and `/extract` still emitted them | Single helper `_is_blocked_domain_value()` applied to the ULP filter and to the domain/URL extraction formats (emails are never blocked) |
| 9 | The main menu advertised `/broadcast`, `/stats`, `/restart`, `/stop` — **none of these handlers exist** | Removed from the menu; `AGENTS.md` now records that they must not be advertised |
| 10 | `/cmb` was documented as owner/admin only but the code had **no auth check** → anyone could pull credential material | Auth gate added, controlled by `COMBO_REQUIRE_AUTH` (default on) |
| 11 | Session dicts never expired → unbounded memory growth | 5-minute inactivity TTL (`config.SESSION_TTL_SECONDS`) on all four session stores, with `last_activity` tracking |
| 12 | ripgrep could run for 300s, blocking a request for 5 minutes | Timeout reduced to 60s (`config.RG_TIMEOUT_SECONDS`) |
| 13 | `/cmb` supported fewer formats than `/extract` | `domain` and `url` formats added to `/cmb` |

### Branding & repository hygiene

| # | Issue | Fix |
|---|---|---|
| 14 | Upstream attribution everywhere (`@ISmartCoder`, `@abirxdhackz`, "Abir Arafat Chawdhury" in the About panel, `pyproject.toml`, `config.py`) | All attribution now points to **hithmast** — `config.py` + `helpers/branding.py` are the single source of truth |
| 15 | No `README.md`, no `LICENSE`, no `.gitignore` | Added all three; `config.py`, `*.session`, `*.pem`, `data/*.txt`, `downloads/` are git-ignored |
| 16 | Secrets (`API_HASH`, `BOT_TOKEN`) and a live `ULPHunter.session` file sat in the project folder | Excluded via `.gitignore`; credentials now overridable through environment variables |
| 17 | `omnixeg_space_login.pem` (SSH private key) inside the project folder | Excluded via `.gitignore` — **move it out of the repo** before pushing |
| 18 | No way to validate an install without hand-written scripts | `scripts/healthcheck.py` — 31 automated checks (config, imports, filters, TTLs, keyboards, live ripgrep round-trip) |

---

## 3. Verification performed

| Environment | Result |
|---|---|
| Windows (Python 3.13, Telethon 1.46) | `scripts/healthcheck.py` → **all checks passed** (31/31, ripgrep 16.0.0) |
| Linux VPS (Amazon Linux 2023, aarch64, Python 3.11, ripgrep 14.1.1) | `scripts/healthcheck.py` → **all checks passed** (31/31) |
| VPS runtime | `Bot Successfully Started! (@lololololalalalalaulpbot | id=9291591047)`; `/start` and `/help` confirmed in `bot.log` from user `TNT (5202910246)` |
| Packaging | `pip install --no-deps --dry-run .` → `Would install ULPHunter-1.0.0` |

---

## 4. Open items / recommendations

| Priority | Item | Why |
|---|---|---|
| P0 | **Rotate the bot token** | It was shared in a chat and written to `config.py`; if this repo becomes public, anyone with the token controls the bot |
| P0 | **Move `omnixeg_space_login.pem` out of the project folder** | A private key must never sit inside a repository |
| P1 | Add the bot to `LegioNLeakeRs` (`-1001596796736`) as admin | The bot cannot resolve the channel today (`Could not find the input entity`), so the "Updates Channel" button only works once the bot is a member |
| P1 | Size limit for `/add` uploads | A 2 GB document can still fill the VPS disk |
| P2 | Per-user rate limiting for `/ulp`, `/extract`, `/cmb` | Protects CPU and Telegram flood limits on a 2-vCPU box |
| P2 | `data/` quotas / retention | The databases grow without bound |
| P3 | Report bot-specific disk usage instead of the whole root partition in `/clean` | Cosmetic accuracy |
| P3 | Add `/stats`, `/broadcast`, `/restart`, `/stop` handlers | They are advertised by many forks but are not implemented here |

---

## 5. Deployment reference

```bash
# Amazon Linux 2023 (aarch64)
sudo dnf install -y python3.11 python3.11-pip
curl -fsSL -o /tmp/rg.tar.gz \
  https://github.com/BurntSushi/ripgrep/releases/download/14.1.1/ripgrep-14.1.1-aarch64-unknown-linux-gnu.tar.gz
tar -xzf /tmp/rg.tar.gz -C /tmp
sudo install -m 0755 /tmp/ripgrep-14.1.1-aarch64-unknown-linux-gnu/rg /usr/local/bin/rg

cd ~/ULPHunter
/usr/bin/python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/healthcheck.py

setsid nohup .venv/bin/python main.py > bot.log 2>&1 < /dev/null &
```

---

*Audit performed on the working tree at `E:\ttte\ULPHunter`; every fix listed above is deployed on the VPS and covered by `scripts/healthcheck.py`.*

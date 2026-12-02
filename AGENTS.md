# ItsMrULPBot AGENTS.md

Compact guidance for future OpenCode sessions working in this repo.

**Owner/creator:** hithmast (Ali Emara) - https://github.com/hithmast
**Upstream base:** https://github.com/abirxdhack/ItsMrULPBot (MIT)

## Branding

All user-visible attribution lives in `config.py` (`CREATOR_NAME`,
`CREATOR_DISPLAY_NAME`, `CREATOR_URL`, `REPO_URL`, `UPDATE_CHANNEL_URL`,
`VERSION`) and in `helpers/branding.py`. Change it there once - never hard-code
names in modules. `README.md`, `LICENSE` and `pyproject.toml` carry the same
metadata.

## Commands

All commands use prefix characters from `config.COMMAND_PREFIXES` = `['/', '!', '.', ',', '$', '#']`.

| Command | Handler | Key behavior |
|---------|---------|-------------|
| `/start` | `core.start.start_handler` | Welcomes user, shows main menu |
| `/help` or `/cmds` | `modules.help.help_handler` | Shows all available commands |
| `/add` | `modules.add.add_command_handler` | Authorized users send `.txt` files; bot saves `data/*.txt` |
| `/files` | `modules.clean.files_handler` | Authorized users navigate database file list |
| `/clean` | `modules.clean.clean_handler` | Authorized users clean `data/` or `downloads/` |
| `/ulp <keyword>` | `modules.ulp.ulp_handler` | Ripgrep search across `data/*.txt`; writes ULP file |
| `/extract <keyword>` | `modules.extract.extract_command_handler` | Reply to `.txt` file **or** provide keyword; chooses format picker |
| `/cmb <keyword>` | `modules.cmb.cmb_handler` | Owner/admin only (unless `COMBO_REQUIRE_AUTH=0`); output formats: mailpass/userpass/num_pass/domain/url |

**Important**: Commands only work in private chats when the bot is online. There is no
`/broadcast`, `/stats`, `/restart` or `/stop` handler - do not advertise them.

## Search engine: ripgrep (`rg`)

- The entire search pipeline depends on the `rg` binary being on PATH (see `utils/engine.py`).
- Search commands (`/ulp`, `/extract`, `/cmb`) build `["rg", "-i", "--no-heading", "--no-line-number", "--no-filename", ...]` arguments.
- If `rg` is missing, `invoke_search_engine()` returns `(-2, "", "ripgrep binary not found")`.
- **Without `rg`, no search commands work.** Verify it is installed before assuming search functionality.
- Timeout comes from `config.RG_TIMEOUT_SECONDS` (default 60s).

## Data directories (computed from caller file location)

| Directory | Purpose | Computed from |
|-----------|---------|---------------|
| `data/` | Database `.txt` files searched by ripgrep | `Path(caller_file).resolve().parent.parent / "data"` |
| `downloads/` | Processed download files | `Path(caller_file).resolve().parent.parent / "downloads"` |

- `helpers.utils.clean_download(*files)` removes files inside `downloads/` (or any path containing `downloads` in its parts).
- `helpers.engine.collect_datastore_paths(caller_file)` returns `List[str]` of `data/*.txt` paths, or `[]` if dir missing.
- `main.ensure_directories()` creates both directories at startup.

## Key helper patterns

- **`new_task` decorator** (`helpers/utils.py:7`): Wraps handler functions to log unhandled exceptions via `LOGGER.error`. Always use `@new_task` on event handlers - the wrapped function must accept `(event, bot=None)`.

- **Lazy client import** (`helpers/botutils.py`): `_get_client()` imports `bot` inside the function. `bot.py` imports `helpers`, so a module-level `from bot import ItsMrULPBot` creates a circular import (`import bot` alone would fail).

- **`_AUTHORIZED_IDS`** check: `/add`, `/files`, `/clean` (and `/cmb` when `COMBO_REQUIRE_AUTH` is on) verify `user_id in {config.OWNER_ID, config.ADMIN_ID}`. Unauthorized users get a silent return (no error sent).

- **Session dicts**: Temporary state lives in module-level dicts keyed by `chat_id` (`_add_sessions`, `_cmb_sessions`, `_pending_sessions`, `_sessions` in `modules/clean.py`). Each entry carries `last_activity` and expires after `config.SESSION_TTL_SECONDS` (default 300s).

- **Blocked TLDs**: `helpers/func.py:_BLOCKED_TLDS` (`eg`, `gov`, `edu`) is enforced through `_is_blocked_domain_value()` for `/ulp`, `/cmb` and `/extract` domain/URL output. Emails are never blocked.

## Configuration

- `config.py` is git-ignored and holds the real credentials; `config.example.py` is the template.
- Every value can be overridden by an environment variable of the same name (`API_ID`, `API_HASH`, `BOT_TOKEN`, `OWNER_ID`, `ADMIN_ID`, `UPDATE_CHANNEL_URL`, `COMBO_REQUIRE_AUTH`, `RG_TIMEOUT_SECONDS`, `SESSION_TTL_SECONDS`).
- Never commit `config.py`, `*.session`, `*.pem` or `data/*.txt`.

## Execution flow (high level)

1. `main.py:main()` -> `ensure_directories()` -> `run_bot()` -> `start_bot()` -> `load_handlers()`
2. `load_handlers()` iterates `core/` and `modules/` glob `*.py` files (excluding `__init__.py`) and imports them dynamically.
3. Each module registers Telethon event handlers (`@ItsMrULPBot.on(events.NewMessage(...))`) with command regex patterns.
4. Events fire in the Telegram client -> handler executes -> may call `send_message`, `edit_message`, `send_file`, etc.
5. Search handlers invoke `utils.engine.invoke_search_engine(rg_arguments)` which spawns `rg` as a subprocess.

## Deployment

- VPS path used so far: `~/ItsMrULPBot` on `ec2-user` (Amazon Linux 2023, aarch64).
- Runtime: `python3.11 -m venv .venv` + `pip install -r requirements.txt`; `rg` installed to `/usr/local/bin/rg`.
- Start: `setsid nohup .venv/bin/python main.py > bot.log 2>&1 < /dev/null &`.
- Python 3.11 is required by `pyproject.toml` (`requires-python = ">=3.9"`, tested on 3.11).

## Common gotchas

- **FloodWait errors**: Telethon raises `FloodWaitError` which `botutils.send_message`/`edit_message` catch and log, returning `None`. Callers must check return values.
- **`edit_message` return**: Can return `None` if message was not modified or ID invalid. Downstream code often assumes a message object exists - verify before chaining.
- **`send_file` file path**: Many handlers pass a file path string; `send_file` in `botutils` forwards it to `ItsMrULPBot.send_file`. Ensure the file actually exists on disk.
- **Thread pool**: `THREAD_POOL = ThreadPoolExecutor(max_workers=max(8, (os.cpu_count() or 4) * 2))` in `utils/engine.py`. Long-running CPU work (dedup, reformat) runs in this pool via `run_in_executor`. Do not block the event loop with sync I/O in handlers.
- **`data/` must exist**: `collect_datastore_paths` returns `[]` if the directory doesn't exist. If the bot was run without data files, search commands will report "Database Empty".
- **`/add` flow**: User sends `/add N`, bot expects `N` `.txt` documents in the same chat. After collecting `N` files, they are downloaded to `data/` with sanitized names (non-alphanumeric -> `_`).
- **Blacklisted records**: `engine.is_record_blacklisted()` checks against signatures like `file:///`, `google.com/maps`, `mailto:`, etc. Records containing these are silently dropped during extraction/combo operations.
- **Telethon compatibility**: `helpers/buttons.py` uses `telethon.Button` (not the low-level `KeyboardButton*` aliases that changed in Telethon 1.46).

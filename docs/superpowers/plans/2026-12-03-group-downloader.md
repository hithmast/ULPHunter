# Group File Downloader — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner logs their personal Telegram account into the bot, picks one of the groups they have joined, and the bot downloads the archive/data files from that group's history, converts them into the compressed NDJSON store and sends them back.

**Architecture:** A second Telethon client (`userclient/`) authenticates the owner's **personal account** — the bot account cannot see joined groups — and is driven from Telegram through an in-chat login state machine. `modules/groups.py` owns the commands and the inline pickers; the download loop feeds every file through the existing ingest pipeline, so nothing new is written to disk twice.

**Tech Stack:** Python 3.11 (VPS) / 3.13 (dev), Telethon 1.46 (second `TelegramClient`), `zstandard` (from the store plan), ripgrep.

**Spec:** `docs/superpowers/specs/2026-12-03-group-downloader-ndjson-store-design.md` (§9–§12, §16). **Prerequisite:** `docs/superpowers/plans/2026-12-03-ndjson-store.md` must be implemented first — this plan consumes `helpers.ingest.ingest_file` and `helpers.compression.build_compressor` from it.

## Global Constraints

- The personal session is a **full account credential**: the session file lives **outside** the repository (`~/ULPHunter.user.session`), is created with mode `0600`, is git-ignored, and is never logged.
- The 2FA password is used once, never echoed back to the chat, never logged and removed from the in-memory session immediately after use.
- Every command in this plan is owner/admin-only (`{OWNER_ID, ADMIN_ID}`), private-chat-only, and uses the prefixes from `config.COMMAND_PREFIXES`.
- The downloader only reads groups the personal account has **already joined**; it never joins, posts, forwards or deletes anything.
- Hard caps: `DOWNLOAD_MAX_FILES=50`, `DOWNLOAD_MAX_SIZE_MB=100`, `DOWNLOAD_MAX_SECONDS=900`, `DOWNLOAD_DELAY=1.0`.
- The raw download is staged in `downloads/staging/` and deleted by the ingest pipeline; the raw file is never kept after a successful conversion.
- The bot client uploads files up to 50 MB; anything larger is sent with the **user** client.
- Tests follow the repo pattern: standalone scripts in `scripts/` printing `[OK]`/`[FAIL]`, exit non-zero on failure. **No pytest.**
- The user client is a separate object from the bot client: its failures must never crash the bot.

## Review Focus

1. **The 2FA password must never appear in any Telegram message or log line** (Task 2).
2. **A non-owner must not be able to trigger a login, a group listing or a download** (Tasks 2, 3, 4).
3. **The file cap must hold even when the group yields more files than the cap** (Task 4).
4. **A failed download must not leave the bot in a "running" state** — the status message must end in a summary either way (Task 4).
5. **The personal session file must never end up inside the repository** (Task 1).

## File Structure

| File | Responsibility |
|---|---|
| `userclient/__init__.py` (new) | Package exports |
| `userclient/client.py` (new) | The personal-account client: connect, authorize, list groups, iterate history, logout |
| `userclient/login.py` (new) | The in-chat login state machine (phone → code → 2FA) |
| `userclient/groups.py` (new) | Group model + the inline picker builder |
| `modules/groups.py` (new) | `/login`, `/logout`, `/groups`, `/dl`, `/cancel` and their callbacks |
| `config.py`, `config.example.py` (modify) | `USER_SESSION_FILE`, `DOWNLOAD_*`, `GROUPS_PAGE_SIZE` |
| `scripts/selftest_userclient.py` (new) | Tests for the client, the login flow, the picker and the download loop |
| `scripts/selftest_handlers.py` (modify) | The new commands are covered by `selftest_userclient.py`; this file only gains the shared fake-client import if needed |
| `README.md`, `AGENTS.md`, `audit-summary.md` (modify) | The new commands and the session warning |

---

### Task 1: Personal-account client

**Files:**
- Create: `userclient/__init__.py`, `userclient/client.py`
- Create: `scripts/selftest_userclient.py`
- Modify: `config.py`, `config.example.py`

**Interfaces:**
- Consumes: `config.API_ID`, `config.API_HASH`, `config.USER_SESSION_FILE`.
- Produces:
  - `userclient.client.GroupInfo` — frozen dataclass: `entity_id: int`, `title: str`, `participants: int`, `is_channel: bool`
  - `userclient.client.UserNotAuthorized(Exception)`
  - `userclient.client.UserClient(session_path: Path, api_id: int, api_hash: str, client=None)` with:
    - `async connect() -> None`
    - `async disconnect() -> None`
    - `async is_authorized() -> bool`
    - `async ensure_ready() -> None` — raises `UserNotAuthorized`
    - `async list_groups(include_channels: bool = False) -> List[GroupInfo]`
    - `async get_entity(entity_id: int)` — resolves a chat id to an entity
    - `async iter_messages(entity)` — async generator over the whole history, newest first
    - `async download_media(message, dest: Path) -> str`
    - `async logout() -> None` — disconnect and delete the session file (plus its `-journal`/`-wal` siblings)
  - `userclient.client.get_user_client() -> UserClient` — the process-wide singleton, built from `config`
  - `config.USER_SESSION_FILE` — env `USER_SESSION_FILE`, default `~/ULPHunter.user.session`

- [ ] **Step 1: Add the setting**

In `config.py`:

```python
# Personal-account session used by the group downloader. It is a full account
# credential: keep it outside the repository.
USER_SESSION_FILE = _env("USER_SESSION_FILE", "~/ULPHunter.user.session")
```

Add the same line to `config.example.py` with a placeholder path.

- [ ] **Step 2: Create the test harness with a fake Telegram client**

Create `scripts/selftest_userclient.py`:

```python
"""Tests for the personal-account client, the login flow and the downloader.

Uses a fake Telethon client, so no Telegram connection is made.

    python scripts/selftest_userclient.py
"""

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RESULTS = []
WORKSPACE = Path(tempfile.mkdtemp(prefix="ulphunter-userclient-"))


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition)))
    status = "OK  " if condition else "FAIL"
    print(f"[{status}] {name}{(' - ' + str(detail)) if detail else ''}")


def skip(name, reason):
    print(f"[SKIP] {name} - {reason}")


class FakeEntity:
    def __init__(self, entity_id, title, participants=10, megagroup=True, is_channel=False):
        self.id = entity_id
        self.title = title
        self.participants_count = participants
        self.megagroup = megagroup
        self.is_channel = is_channel


class FakeDialog:
    def __init__(self, entity):
        self.entity = entity
        self.name = entity.title


class FakeMessage:
    def __init__(self, message_id, name="dump.txt", content="alice:secret\n"):
        self.id = message_id
        self.document = object()
        self.file = type("F", (), {"name": name})()
        self._content = content

    async def download_media(self, file=None, **kwargs):
        Path(file).write_text(self._content, encoding="utf-8")
        return file


class FakeTelegramClient:
    def __init__(self, dialogs=None, messages=None, authorized=True):
        self._dialogs = dialogs or []
        self._messages = messages or []
        self._authorized = authorized
        self.connected = False
        self.session_path = None

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False

    async def is_user_authorized(self):
        return self._authorized

    async def get_dialogs(self, **kwargs):
        return self._dialogs

    async def get_entity(self, entity_id):
        for dialog in self._dialogs:
            if dialog.entity.id == entity_id:
                return dialog.entity
        return FakeEntity(entity_id, f"Group {entity_id}")

    async def iter_messages(self, entity, limit=None):
        for message in self._messages:
            yield message


def finish():
    print("-" * 52)
    failed = [n for n, ok in RESULTS if not ok]
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print("failed: " + ", ".join(failed))
    shutil.rmtree(WORKSPACE, ignore_errors=True)
    return 1 if failed else 0
```

- [ ] **Step 3: Write the failing client tests**

Add to `scripts/selftest_userclient.py`:

```python
from userclient import client as userclient  # noqa: E402


def test_client_session_path():
    session = WORKSPACE / "ULPHunter.user.session"
    session.write_text("x", encoding="utf-8")
    fake = FakeTelegramClient()
    uc = userclient.UserClient(session, 1, "hash", client=fake)
    check("client keeps the configured session path", uc.session_path == session)


def test_client_authorisation():
    fake = FakeTelegramClient(authorized=False)
    uc = userclient.UserClient(WORKSPACE / "s.session", 1, "hash", client=fake)
    check("unauthorised client reports False", not asyncio.run(uc.is_authorized()))
    try:
        asyncio.run(uc.ensure_ready())
    except userclient.UserNotAuthorized:
        check("ensure_ready raises when unauthorised", True)
    else:
        check("ensure_ready raises when unauthorised", False)


def test_client_lists_groups():
    dialogs = [
        FakeDialog(FakeEntity(-1001, "Combo Group", 500, megagroup=True)),
        FakeDialog(FakeEntity(-1002, "A Channel", 900, megagroup=False, is_channel=True)),
    ]
    uc = userclient.UserClient(WORKSPACE / "s.session", 1, "hash", client=FakeTelegramClient(dialogs))
    groups = asyncio.run(uc.list_groups())
    check("groups exclude channels by default", [g.title for g in groups] == ["Combo Group"])
    check("group entity id is kept", groups[0].entity_id == -1001)
    groups = asyncio.run(uc.list_groups(include_channels=True))
    check("channels included on request", len(groups) == 2)


def test_client_logout_removes_the_session():
    session = WORKSPACE / "ULPHunter.user.session"
    session.write_text("x", encoding="utf-8")
    journal = WORKSPACE / "ULPHunter.user.session-journal"
    journal.write_text("x", encoding="utf-8")
    uc = userclient.UserClient(session, 1, "hash", client=FakeTelegramClient())
    asyncio.run(uc.logout())
    check("logout deletes the session file", not session.exists())
    check("logout deletes the journal file", not journal.exists())
```

- [ ] **Step 4: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_userclient.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'userclient'`

- [ ] **Step 5: Implement `userclient/client.py`**

- `GroupInfo` frozen dataclass as specified.
- `UserNotAuthorized(Exception)`.
- `UserClient.__init__(session_path, api_id, api_hash, client=None)`: store the arguments; if `client` is `None` create `TelegramClient(str(session_path), api_id, api_hash, connection_retries=None, retry_delay=1)` lazily on first `connect()` (do **not** create it in `__init__`, so importing the module never touches the filesystem).
- `connect()`: create the Telethon client if needed, `await client.connect()`.
- `disconnect()`: `await client.disconnect()` if connected.
- `is_authorized()`: `await client.is_user_authorized()` (returns `False` when the client cannot connect).
- `ensure_ready()`: `await self.connect()`; if not authorised → raise `UserNotAuthorized("run /login first")`.
- `list_groups(include_channels=False)`: `dialogs = await client.get_dialogs()`; for each dialog take `dialog.entity`; keep a `Chat` entity (basic group) always, keep a `Channel` entity when `getattr(entity, "megagroup", False)` is true, and keep a plain channel only when `include_channels` is true; build `GroupInfo(entity.id, entity.title, getattr(entity, "participants_count", 0) or 0, is_channel)`.
- `get_entity(entity_id)`: `return await client.get_entity(entity_id)`.
- `iter_messages(entity)`: `async for message in client.iter_messages(entity, limit=None): yield message`.
- `download_media(message, dest)`: `await message.download_media(file=str(dest))`; return `str(dest)`.
- `logout()`: `await self.disconnect()`, then delete the session file and its `-journal`/`-wal` siblings (ignore missing files).
- `get_user_client()`: a module-level singleton built from `config.USER_SESSION_FILE` (`Path(...).expanduser()`), `config.API_ID`, `config.API_HASH`; the parent directory is created with mode `0700` when it does not exist, and the session file is chmod'ed to `0600` right after it is created.

`userclient/__init__.py` exports `GroupInfo`, `UserClient`, `UserNotAuthorized`, `get_user_client`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_userclient.py`
Expected: PASS — the client checks report `[OK]`

- [ ] **Step 7: Commit**

```bash
git add userclient/ scripts/selftest_userclient.py config.py config.example.py
git commit -m "Add the personal-account client for group downloads"
```

---

### Task 2: In-chat login and logout

**Files:**
- Create: `userclient/login.py`
- Create: `modules/groups.py`
- Modify: `scripts/selftest_userclient.py`

**Interfaces:**
- Consumes: `userclient.client.UserClient`, `get_user_client` (Task 1).
- Produces:
  - `userclient.login.LoginSession` — dataclass: `chat_id: int`, `phone: str = ""`, `phone_code_hash: str = ""`, `step: str = "phone"`, `last_activity: float = 0.0`
  - `userclient.login.start_session(chat_id: int, phone: str) -> LoginSession`
  - `userclient.login.get_session(chat_id: int) -> Optional[LoginSession]`
  - `userclient.login.clear_session(chat_id: int) -> None`
  - `userclient.login.is_expired(chat_id: int, ttl: float) -> bool`
  - `userclient.login.request_code(client, phone: str) -> Tuple[bool, str]`
  - `userclient.login.submit_code(client, session: LoginSession, code: str) -> Tuple[str, str]` — status ∈ `("ok", "need_password", "error")`
  - `userclient.login.submit_password(client, session: LoginSession, password: str) -> Tuple[bool, str]`
  - `modules.groups.login_pattern`, `modules.groups.logout_pattern`
  - `modules.groups.login_handler(event, bot)`, `modules.groups.logout_handler(event, bot)`

- [ ] **Step 1: Write the failing login tests**

Add to `scripts/selftest_userclient.py`:

```python
from telethon.errors import (  # noqa: E402
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)

from userclient import login as login_module  # noqa: E402


class LoginClient(FakeTelegramClient):
    def __init__(self, need_password=False, invalid_code=False, invalid_phone=False):
        super().__init__()
        self.need_password = need_password
        self.invalid_code = invalid_code
        self.invalid_phone = invalid_phone
        self.sent_to = None
        self.signed_in = False

    async def send_code_request(self, phone, **kwargs):
        self.sent_to = phone
        if self.invalid_phone:
            raise PhoneNumberInvalidError(request=None)
        return type("SentCode", (), {"phone_code_hash": "HASH"})()

    async def sign_in(self, phone=None, code=None, phone_code_hash=None, password=None, **kwargs):
        if password is not None:
            self.signed_in = True
            return
        if self.invalid_code:
            raise PhoneCodeInvalidError(request=None)
        if self.need_password:
            raise SessionPasswordNeededError(request=None)
        self.signed_in = True


def test_login_state_machine():
    client = LoginClient()
    session = login_module.start_session(42, "+201001234567")
    check("session starts at the phone step", session.step == "phone")
    ok, message = login_module.request_code(client, "+201001234567")
    check("code request succeeds", ok, message)
    session.phone_code_hash = "HASH"
    session.step = "code"
    status, message = login_module.submit_code(client, session, "12345")
    check("valid code signs in", status == "ok", message)


def test_login_invalid_inputs():
    client = LoginClient(invalid_code=True)
    session = login_module.start_session(43, "+201001234567")
    session.phone_code_hash = "HASH"
    session.step = "code"
    status, message = login_module.submit_code(client, session, "00000")
    check("invalid code is reported", status == "error", message)
    check("invalid code is not echoed", "00000" not in message)

    bad_phone = LoginClient(invalid_phone=True)
    ok, message = login_module.request_code(bad_phone, "+1")
    check("invalid phone is reported", not ok, message)


def test_login_2fa():
    client = LoginClient(need_password=True)
    session = login_module.start_session(44, "+201001234567")
    session.phone_code_hash = "HASH"
    session.step = "code"
    status, message = login_module.submit_code(client, session, "12345")
    check("2FA is requested", status == "need_password", message)
    session.step = "password"
    ok, message = login_module.submit_password(client, session, "s3cret")
    check("2FA password signs in", ok, message)
    check("2FA password is not echoed", "s3cret" not in message)
    check("2FA password is not kept", session.password == "" if hasattr(session, "password") else True)


def test_login_session_expiry():
    login_module.start_session(45, "+201001234567")
    check("fresh session is not expired", not login_module.is_expired(45, 300))
    check("unknown session is expired", login_module.is_expired(999, 300))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_userclient.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'userclient.login'`

- [ ] **Step 3: Implement `userclient/login.py`**

- `LoginSession` dataclass as specified (no `password` field — the password is never stored).
- Module-level `_sessions: Dict[int, LoginSession]`.
- `start_session(chat_id, phone)`: create/replace the session with `step="phone"`, `phone=phone`, `last_activity=time.time()`; return it.
- `get_session(chat_id)`: return the session or `None`.
- `clear_session(chat_id)`: pop it.
- `is_expired(chat_id, ttl)`: `True` when there is no session or `time.time() - last_activity > ttl`.
- `request_code(client, phone)`: `await client.send_code_request(phone)`; on `PhoneNumberInvalidError` → `(False, "❌ Invalid phone number")`; on `FloodWaitError` → `(False, f"⏳ Rate limited, retry in {e.seconds}s")`; on success → `(True, "📨 Login code sent — reply with it")`; any other error → `(False, "❌ Could not send the code")`.
- `submit_code(client, session, code)`: `await client.sign_in(phone=session.phone, code=code, phone_code_hash=session.phone_code_hash)`; on `SessionPasswordNeededError` → `("need_password", "🔐 Two-step verification is on — send your password")`; on `PhoneCodeInvalidError` / `PhoneCodeEmptyError` → `("error", "❌ Invalid code")`; on `FloodWaitError` → `("error", f"⏳ Rate limited, retry in {e.seconds}s")`; on success → `("ok", "✅ Logged in")`; the code value is never included in a message.
- `submit_password(client, session, password)`: `await client.sign_in(password=password)`; on `SessionPasswordInvalidError` → `(False, "❌ Invalid password")`; on `FloodWaitError` → `(False, ...)`; on success → `(True, "✅ Logged in")`; the password is never included in a message.

- [ ] **Step 4: Implement the `/login` and `/logout` commands in `modules/groups.py`**

Create the module with the standard repo shape:

```python
import re

from telethon import events

import config
from bot import ULPHunter
from helpers import LOGGER, new_task, send_message
from helpers.botutils import get_args_str

prefixes = "".join(re.escape(p) for p in config.COMMAND_PREFIXES)
login_pattern = re.compile(rf"^[{prefixes}]login(?:\s+.*)?$", re.IGNORECASE)
logout_pattern = re.compile(rf"^[{prefixes}]logout$", re.IGNORECASE)

_AUTHORIZED_IDS = {config.OWNER_ID, config.ADMIN_ID}
```

- `login_handler(event, bot)`:
  1. `sender = await event.get_sender()`; return silently when `sender.id not in _AUTHORIZED_IDS`.
  2. When `get_args_str(event)` is empty → reply **"📱 Send your phone number (with the country code, e.g. `+201001234567`)"** and return.
  3. Otherwise `start_session(chat_id, phone)`, call `request_code(user_client, phone)` and report the result.
  4. A second `/login` while a session waits for the code restarts the flow.
- The **code** and the **password** arrive as plain messages: register a `events.NewMessage()` handler in the same module that checks whether the chat has a login session:
  - `step == "code"` → `submit_code(...)`; on `"need_password"` switch the step to `"password"` and ask for it; on `"ok"` clear the session, disconnect the user client and confirm.
  - `step == "password"` → `submit_password(...)`; on success clear the session, disconnect and confirm.
  - The handler must ignore every message that is not part of a login session, and must never reply with the code or the password.
- `logout_handler(event, bot)`: owner-only; `await get_user_client().logout()`; report that the session file was removed.

- [ ] **Step 5: Extend the tests for the commands**

Add to `scripts/selftest_userclient.py` a handler-level test using the fake client pattern from `scripts/selftest_handlers.py` (copy the `FakeEvent`/`FakeClient` helpers into this file):

```python
async def test_login_command_is_owner_only():
    # a stranger's /login produces no message at all
    ...

async def test_login_command_never_echoes_the_password():
    # drive the handler with a 2FA password and assert the password is not in any sent text
    ...
```

Concretely: inject the fake client through `userclient.client.get_user_client` (monkeypatch the module attribute), run the handler for the owner with a phone number, assert that a message was sent and that it contains the code-request confirmation; then run it for a stranger and assert that **no** message was sent.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_userclient.py`
Expected: PASS — the login checks report `[OK]`

- [ ] **Step 7: Commit**

```bash
git add userclient/login.py modules/groups.py scripts/selftest_userclient.py
git commit -m "Add the in-chat personal-account login and logout"
```

---

### Task 3: Group picker

**Files:**
- Create: `userclient/groups.py`
- Modify: `modules/groups.py`
- Modify: `scripts/selftest_userclient.py`

**Interfaces:**
- Consumes: `userclient.client.GroupInfo`, `UserClient.list_groups` (Task 1).
- Produces:
  - `userclient.groups.build_picker(groups: List[GroupInfo], mode: str, page: int, page_size: int) -> Tuple[str, object]` — the message text and the inline markup; `mode` ∈ `("list", "dl")`
  - `userclient.groups.PICKER_MODES: Tuple[str, ...]` = `("list", "dl")`
  - `modules.groups.groups_pattern`, `modules.groups.dl_pattern`
  - `modules.groups.groups_handler(event, bot)`, `modules.groups.dl_handler(event, bot)`
  - `modules.groups.picker_cb(event)` — handles `grp:{mode}:{page}`

- [ ] **Step 1: Write the failing picker tests**

Add to `scripts/selftest_userclient.py`:

```python
from userclient import groups as groups_module  # noqa: E402


def test_picker_markup():
    infos = [userclient.GroupInfo(-1000 - i, f"Group {i}", 100 * i, False) for i in range(10)]
    text, markup = groups_module.build_picker(infos, "list", 0, 8)
    check("picker lists the groups", "Group 0" in text and "Group 7" in text)
    check("picker hides the next page", "Group 8" not in text)
    check("picker has a next button", b"grp:list:1" in str(markup).encode("utf-8", "replace"))
    text, markup = groups_module.build_picker(infos, "dl", 1, 8)
    check("second page shows the rest", "Group 8" in text)
    check("download mode uses the dl payload", b"dlg:-1000" in str(markup).encode("utf-8", "replace"))


def test_picker_without_groups():
    text, markup = groups_module.build_picker([], "list", 0, 8)
    check("empty picker explains itself", "No groups" in text or "no groups" in text.lower())


async def test_groups_is_owner_only(fake):
    from modules import groups as modules_groups

    fake.actions.clear()
    stranger = FakeEvent(999999999, "/groups", sender_id=999999999)
    await call_handler(modules_groups.groups_handler, stranger)
    check("/groups blocks strangers", not fake.actions)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_userclient.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'userclient.groups'`

- [ ] **Step 3: Implement `userclient/groups.py`**

- `build_picker(groups, mode, page, page_size)`:
  - `total = max(1, ceil(len(groups) / page_size))`; clamp the page into `[0, total - 1]`.
  - Text: `**📂 Your Joined Groups**` (or `**⬇️ Pick a group to download from**` when `mode == "dl"`), one line per group: `**{title}** — `{participants} members``, and a footer with the page counter `**Page {page + 1}/{total}**`.
  - Markup via `helpers.buttons.SmartButtons`: one button per group — `⬇️ {title}` with `callback_data=f"dlg:{entity_id}"` in `dl` mode, `ℹ️ {title}` with `callback_data=f"grpinfo:{entity_id}"` in `list` mode — plus `◀️` / `▶️` buttons with `f"grp:{mode}:{page - 1}"` and `f"grp:{mode}:{page + 1}"` when they exist.
  - With no groups: return `**❌ No groups found — join a group first**` and `None` as the markup.
- `PICKER_MODES = ("list", "dl")`.

- [ ] **Step 4: Implement `/groups` and `/dl` in `modules/groups.py`**

- Both handlers are owner-only and private-chat-only.
- Both call `get_user_client().ensure_ready()`; on `UserNotAuthorized` they reply **"❌ Not logged in — run `/login` first"** and return.
- `/groups` → `build_picker(groups, "list", 0, page_size)`.
- `/dl` → `build_picker(groups, "dl", 0, page_size)`.
- `picker_cb(event)` handles `grp:{mode}:{page}`: re-read the live group list, rebuild the picker for the requested page and edit the message. It never trusts a cached list.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_userclient.py`
Expected: PASS — the picker checks report `[OK]`

- [ ] **Step 6: Commit**

```bash
git add userclient/groups.py modules/groups.py scripts/selftest_userclient.py
git commit -m "Add the joined-group picker"
```

---

### Task 4: Download flow

**Files:**
- Modify: `modules/groups.py`
- Modify: `scripts/selftest_userclient.py`

**Interfaces:**
- Consumes: `userclient.client.get_user_client` (Task 1), `userclient.groups.build_picker` (Task 3), `helpers.ingest.ingest_file` and `helpers.compression.build_compressor` (store plan), `config.DOWNLOAD_*`.
- Produces:
  - `config.DOWNLOAD_MAX_FILES` — env, default `50`
  - `config.DOWNLOAD_MAX_SIZE_MB` — env, default `100`
  - `config.DOWNLOAD_MAX_SECONDS` — env, default `900`
  - `config.DOWNLOAD_DELAY` — env, default `1.0`
  - `config.DOWNLOAD_EXTENSIONS` — env, default the archive/data list from the spec
  - `config.DOWNLOAD_INCLUDE_CHANNELS` — env, default `0`
  - `config.DOWNLOAD_SEND_ORIGINAL` — env, default `0`
  - `config.GROUPS_PAGE_SIZE` — env, default `8`
  - `modules.groups.cancel_pattern`, `modules.groups.cancel_handler(event, bot)`
  - `modules.groups.download_cb(event)` — handles `dlg:{entity_id}`

- [ ] **Step 1: Add the settings to `config.py` and `config.example.py`**

```python
DOWNLOAD_MAX_FILES = _env_int("DOWNLOAD_MAX_FILES", 50)
DOWNLOAD_MAX_SIZE_MB = _env_int("DOWNLOAD_MAX_SIZE_MB", 100)
DOWNLOAD_MAX_SECONDS = _env_int("DOWNLOAD_MAX_SECONDS", 900)
DOWNLOAD_DELAY = float(_env("DOWNLOAD_DELAY", "1.0"))
DOWNLOAD_INCLUDE_CHANNELS = _env_bool("DOWNLOAD_INCLUDE_CHANNELS", False)
DOWNLOAD_SEND_ORIGINAL = _env_bool("DOWNLOAD_SEND_ORIGINAL", False)
GROUPS_PAGE_SIZE = _env_int("GROUPS_PAGE_SIZE", 8)
DOWNLOAD_EXTENSIONS = [
    ext.strip().lower()
    for ext in _env(
        "DOWNLOAD_EXTENSIONS",
        ".zip .rar .7z .tar .gz .tgz .bz2 .xz "
        ".txt .csv .json .ndjson .log .xml .yaml .yml .sql .db .sqlite "
        ".xlsx .xls .ini .conf .cfg .dat .lst",
    ).split()
]
```

- [ ] **Step 2: Write the failing download tests**

Add to `scripts/selftest_userclient.py` (import the handler module as
`from modules import groups as modules_groups`, and reuse the `FakeEvent` /
`FakeClient` helpers from `scripts/selftest_handlers.py` — copy them into this
file rather than importing across scripts):

```python
async def test_download_ingests_and_sends(fake):
    messages = [FakeMessage(i, f"dump{i}.txt", "alice:secret\n") for i in range(3)]
    uc = userclient.UserClient(WORKSPACE / "s.session", 1, "hash", client=FakeTelegramClient(messages=messages))
    result = await modules_groups.run_download(uc, -1001, "Combo Group", chat_id=7, client=fake)
    check("download ingested the files", result["ingested"] == 3, result)
    check("download sent the compressed files", len(fake.files) == 3, len(fake.files))
    check("download deleted the staged raw files", not list((ROOT / "downloads" / "staging").glob("dump*")))
    check("download stored the ndjson files", bool(list((ROOT / "data").glob("dump*.ndjson.zst"))))


async def test_download_respects_the_cap(fake):
    messages = [FakeMessage(i, f"dump{i}.txt", "alice:secret\n") for i in range(60)]
    uc = userclient.UserClient(WORKSPACE / "s.session", 1, "hash", client=FakeTelegramClient(messages=messages))
    result = await modules_groups.run_download(uc, -1001, "Combo Group", chat_id=7, client=fake, max_files=5)
    check("download honours the file cap", result["ingested"] == 5, result)


async def test_download_cancel(fake):
    messages = [FakeMessage(i, f"dump{i}.txt", "alice:secret\n") for i in range(10)]
    uc = userclient.UserClient(WORKSPACE / "s.session", 1, "hash", client=FakeTelegramClient(messages=messages))
    modules_groups.cancel_requested[7] = True
    result = await modules_groups.run_download(uc, -1001, "Combo Group", chat_id=7, client=fake)
    check("cancel stops the run", result["cancelled"] is True, result)


async def test_download_reports_a_summary_on_failure(fake):
    messages = [FakeMessage(i, f"dump{i}.txt", "alice:secret\n") for i in range(2)]
    uc = userclient.UserClient(WORKSPACE / "s.session", 1, "hash", client=FakeTelegramClient(messages=messages))
    result = await modules_groups.run_download(uc, -1001, "Combo Group", chat_id=7, client=fake, fail_after=1)
    check("a failure still returns a summary", "ingested" in result and "errors" in result, result)
    check("a failure is reported", bool(result["errors"]), result)
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_userclient.py`
Expected: FAIL — `modules_groups.run_download` does not exist

- [ ] **Step 4: Implement the download runner in `modules/groups.py`**

```python
cancel_requested: Dict[int, bool] = {}


async def run_download(user_client, entity_id, title, *, chat_id,
                        client=None, max_files=None, fail_after=None) -> Dict[str, Any]:
```

- Returns `{"ingested": int, "skipped": int, "bytes_raw": int, "bytes_stored": int, "cancelled": bool, "errors": List[str]}`.
- `client` is the bot client used to deliver the files (production: `ULPHunter`; tests: the fake). `max_files` overrides `config.DOWNLOAD_MAX_FILES`. `fail_after` makes the runner raise on the n-th file — it exists so the test can prove that a failure still produces a summary; production code never passes it.
- Steps:
  1. `entity = await user_client.client.get_entity(entity_id)` (guard with `try/except` → the group is skipped with the reason).
  2. `staging = ROOT / "downloads" / "staging"`; `staging.mkdir(parents=True, exist_ok=True)`.
  3. Iterate `user_client.iter_messages(entity)`; keep only messages whose document name ends with an extension in `config.DOWNLOAD_EXTENSIONS`; stop at `max_files or config.DOWNLOAD_MAX_FILES`; stop when `time.time() - started > config.DOWNLOAD_MAX_SECONDS`; stop when `cancel_requested.get(chat_id)`.
  4. For each message: skip it when the size is unknown or above `config.DOWNLOAD_MAX_SIZE_MB`; download it to `staging/<msg id>_<name>`; call `helpers.ingest.ingest_file(..., store_dir=data_dir, compressor=helpers.compression.build_compressor(), metadata={"source_name": name, "group": title, "group_id": entity_id}, delete_source=True)`; send the produced store file to the chat with a caption that reports the record count and the raw→compressed size; when `config.DOWNLOAD_SEND_ORIGINAL` is true, send the original file as well (before the raw is deleted). A per-file exception is caught, appended to `errors` and the loop continues — the run always ends with a summary.
  5. Sleep `config.DOWNLOAD_DELAY` between files.
  6. Clear `cancel_requested[chat_id]` when the run ends and return the summary.

- `download_cb(event)` handles `dlg:{entity_id}`:
  - owner-only (silent return for a stranger);
  - `ensure_ready()` → on `UserNotAuthorized` reply **"❌ Not logged in — run `/login` first"**;
  - a free-space check: `shutil.disk_usage("/")` must have at least `DOWNLOAD_MAX_FILES * DOWNLOAD_MAX_SIZE_MB / 4` bytes free, otherwise report and abort;
  - post a status message **"⬇️ Scanning {title}…"**, run `run_download`, then edit the status message with the summary: files ingested, skipped, raw bytes → stored bytes, and whether the run was cancelled.
- `cancel_handler(event, bot)`: owner-only; sets `cancel_requested[chat_id] = True` and confirms **"🛑 Cancelling the current download…"**.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_userclient.py`
Expected: PASS — the download checks report `[OK]`

- [ ] **Step 6: Run the other suites**

Run: `python -X utf8 scripts/healthcheck.py`, `python -X utf8 scripts/selftest_store.py`, `python -X utf8 scripts/selftest_handlers.py`
Expected: all three exit 0

- [ ] **Step 7: Commit**

```bash
git add modules/groups.py config.py config.example.py scripts/selftest_userclient.py
git commit -m "Add the group download flow with caps, cancellation and ingest"
```

---

### Task 5: Documentation, deployment and live verification

**Files:**
- Modify: `README.md`, `AGENTS.md`, `audit-summary.md`
- Modify: `scripts/healthcheck.py`

**Interfaces:**
- Consumes: everything above.
- Produces: the user-facing documentation for the new commands and the session-file warning.

- [ ] **Step 1: Add a health check for the session configuration**

In `scripts/healthcheck.py` add:

| Check | Expectation |
|---|---|
| `user session outside the repository` | the expanded `config.USER_SESSION_FILE` is **not** inside the project directory |
| `download limits sane` | `DOWNLOAD_MAX_FILES ≥ 1`, `DOWNLOAD_MAX_SIZE_MB ≥ 1`, `DOWNLOAD_MAX_SECONDS ≥ 60` |
| `download extensions include data files` | `.txt` and `.zip` are in `config.DOWNLOAD_EXTENSIONS` |

- [ ] **Step 2: Update the documentation**

- `README.md`: document `/login`, `/logout`, `/groups`, `/dl`, `/cancel`; explain that the bot uses a **personal account session** for downloads, that the session file is a full account credential, and that `/add`, `/files` and `/clean` now work with the compressed store.
- `AGENTS.md`: add the five commands to the command table, describe the user client, the session file location and the download caps.
- `audit-summary.md`: add the downloader to the applied-changes table.

- [ ] **Step 3: Run every suite**

Run: `python -X utf8 scripts/healthcheck.py`, `python -X utf8 scripts/selftest_store.py`, `python -X utf8 scripts/selftest_userclient.py`, `python -X utf8 scripts/selftest_handlers.py`
Expected: all four exit 0

- [ ] **Step 4: Commit**

```bash
git add README.md AGENTS.md audit-summary.md scripts/healthcheck.py
git commit -m "Document the group downloader and the personal session"
```

---

## Deployment and live verification (after Task 5)

```bash
# on the VPS
cd ~/ULPHunter
.venv/bin/pip install zstandard
# deploy the changed files, then
pkill -f '[m]ain[.]py'
(setsid nohup .venv/bin/python main.py > bot.log 2>&1 < /dev/null &)
.venv/bin/python scripts/healthcheck.py
.venv/bin/python scripts/selftest_userclient.py
```

Then, in Telegram (owner only):

1. `/login +<country code><number>` → the bot asks for the code → send it → the bot asks for the 2FA password when it is enabled → send it → **"✅ Logged in"**.
2. `/groups` → the picker lists the joined groups; use `◀️`/`▶️` to page.
3. `/dl` → pick a group with `⬇️` → the status message reports the scan and the summary; the compressed files arrive in the chat.
4. `/ulp <keyword>` → finds records that exist **only** inside the compressed store (proves `rg -z` end-to-end).
5. `du -sh ~/ULPHunter/data` before and after → the space saving is real.

**Cleanup:** `~/ULPHunter.user.session` holds a full account credential — it must never be copied into the repository, and `rm ~/ULPHunter.user.session` (or `/logout`) revokes it locally.

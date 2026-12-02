"""Handler self-test for ItsMrULPBot.

Exercises every command handler against a fake Telegram client, so the full
command flow (authorisation, session state, ripgrep pipeline, file delivery,
cleanup) is verified without touching Telegram.

    python scripts/selftest_handlers.py

By default the test runs inside a throw-away copy of the project, so the real
`data/` and `downloads/` folders are never modified. Pass `--in-place` to run
directly in the current checkout (destructive commands included).

Exit code 0 means every check passed.
"""

import asyncio
import inspect
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

for _stream in (sys.stdout, sys.stderr):
    try:  # the bot UI is full of emoji - keep Windows consoles happy
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent


def ensure_ripgrep_on_path():
    """Make `rg` reachable even when the shell PATH is stale."""
    if shutil.which("rg"):
        return shutil.which("rg")
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
        Path.home() / "scoop" / "shims",
    ]
    for base in candidates:
        if not base or not base.exists():
            continue
        for found in (
            base.rglob("rg.exe") if base.name == "Packages" else base.glob("rg")
        ):
            if found.is_file():
                os.environ["PATH"] = (
                    str(found.parent) + os.pathsep + os.environ.get("PATH", "")
                )
                return str(found)
    return None


if "--in-place" not in sys.argv:
    sandbox = Path(tempfile.mkdtemp(prefix="ulp-selftest-")) / "ItsMrULPBot"
    shutil.copytree(
        ROOT,
        sandbox,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "__pycache__", "*.pyc", "*.session", "*.pem", "bot.log*"
        ),
    )
    for folder in ("data", "downloads"):
        target = sandbox / folder
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
    print(f"isolated sandbox: {sandbox}", flush=True)
    proc = subprocess.run(
        [
            sys.executable,
            str(sandbox / "scripts" / "selftest_handlers.py"),
            "--in-place",
        ]
    )
    shutil.rmtree(sandbox.parent, ignore_errors=True)
    sys.exit(proc.returncode)

sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import config  # noqa: E402
from core import start as start_module  # noqa: E402
from modules import add as add_module  # noqa: E402
from modules import callback as callback_module  # noqa: E402
from modules import clean as clean_module  # noqa: E402
from modules import cmb as cmb_module  # noqa: E402
from modules import extract as extract_module  # noqa: E402
from modules import help as help_module  # noqa: E402
from modules import ulp as ulp_module  # noqa: E402

OWNER = config.OWNER_ID
STRANGER = 999999999
RESULTS = []


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition)))
    status = "OK  " if condition else "FAIL"
    print(f"[{status}] {name}{(' - ' + str(detail)) if detail else ''}")


def unwrap(func):
    """Return the raw coroutine function behind @new_task / @client.on."""
    while hasattr(func, "__wrapped__"):
        func = func.__wrapped__
    return func


async def call_handler(func, event):
    """Call a handler with the argument list it expects."""
    raw = unwrap(func)
    try:
        params = len(inspect.signature(raw).parameters)
    except (TypeError, ValueError):
        params = 1
    if params >= 2:
        return await raw(event, None)
    return await raw(event)


class FakeMessage:
    def __init__(self, msg_id, text=""):
        self.id = msg_id
        self.text = text
        self.edits = []

    async def edit(self, text, **kwargs):
        self.edits.append(text)
        self.text = text
        return self


class FakeClient:
    """Records everything the handlers try to send to Telegram."""

    def __init__(self):
        self.actions = []
        self.messages = []
        self.files = []
        self.edits = []
        self.deletes = []
        self._next_id = 900

    def _new_id(self):
        self._next_id += 1
        return self._next_id

    async def send_message(self, entity, message, **kwargs):
        msg = FakeMessage(self._new_id(), message)
        record = {
            "type": "message",
            "chat_id": entity,
            "text": message,
            "buttons": kwargs.get("buttons"),
        }
        self.actions.append(record)
        self.messages.append(record)
        return msg

    async def edit_message(self, entity, message, text=None, **kwargs):
        record = {
            "type": "edit",
            "chat_id": entity,
            "message": message,
            "text": text,
            "buttons": kwargs.get("buttons"),
        }
        self.actions.append(record)
        self.edits.append(record)
        return FakeMessage(
            message if isinstance(message, int) else self._new_id(), text or ""
        )

    async def send_file(self, entity, file, caption=None, **kwargs):
        path = Path(file)
        content = (
            path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        )
        record = {
            "type": "file",
            "chat_id": entity,
            "path": str(path),
            "caption": caption,
            "content": content,
        }
        self.actions.append(record)
        self.files.append(record)
        progress = kwargs.get("progress_callback")
        if progress:
            await progress(1, 1)
        return FakeMessage(self._new_id(), caption or "")

    async def delete_messages(self, entity, message_ids, **kwargs):
        self.deletes.append({"chat_id": entity, "ids": message_ids})
        return True

    def texts(self):
        return [a.get("text") or a.get("caption") or "" for a in self.actions]

    def body(self):
        return " ".join(self.texts())


class FakeSender:
    def __init__(self, user_id, first_name="TNT", last_name=""):
        self.id = user_id
        self.first_name = first_name
        self.last_name = last_name


class FakeFile:
    def __init__(self, name, content="probeuser:pass123\nprobeuser.eg:pass999\n"):
        self.name = name
        self._content = content

    async def download_media(self, file=None, **kwargs):
        if file:
            Path(file).write_text(self._content, encoding="utf-8")
        return file


class FakeEvent:
    def __init__(self, chat_id, text="", sender_id=OWNER, reply=None, document=None):
        self.chat_id = chat_id
        self.text = text
        self._sender = FakeSender(sender_id)
        self._reply = reply
        self.document = document
        self.file = document

    async def get_sender(self):
        return self._sender

    async def get_reply_message(self):
        return self._reply

    async def download_media(self, file=None, **kwargs):
        """Telethon messages expose download_media directly."""
        if file and self.file is not None:
            Path(file).write_text(self.file._content, encoding="utf-8")
        return file


class FakeCallback:
    def __init__(self, data, chat_id=OWNER, msg_id=42, sender_id=OWNER):
        self.data = data
        self.chat_id = chat_id
        self.query = SimpleNamespace(msg_id=msg_id)
        self._sender = FakeSender(sender_id)
        self._message = FakeMessage(msg_id)
        self.edits = []
        self.answers = []

    async def get_sender(self):
        return self._sender

    async def get_message(self):
        return self._message

    async def edit(self, text, **kwargs):
        self.edits.append(text)
        self._message.text = text
        return self._message

    async def answer(self, text=None, alert=False, **kwargs):
        self.answers.append((text, alert))
        return True


def install_fake_client():
    fake = FakeClient()
    bot.ItsMrULPBot = fake
    clean_module.ItsMrULPBot = fake
    return fake


async def test_start(fake):
    event = FakeEvent(OWNER, "/start")
    await call_handler(start_module.start_handler, event)
    body = fake.body()
    check("/start answers", "Welcome" in body, body[:70])
    check("/start credits hithmast", "hithmast" in body)
    check("/start links the repo", config.REPO_URL in body)


async def test_help(fake):
    fake.actions.clear()
    event = FakeEvent(OWNER, "/help")
    await call_handler(help_module.help_handler, event)
    body = fake.body()
    check("/help answers", "ULP toolkit" in body, body[:70])
    check("/help credits hithmast", "hithmast" in body)


async def test_callbacks(fake):
    about = FakeCallback(b"about")
    await call_handler(callback_module.callback_handler, about)
    check("about panel names hithmast", "hithmast" in about.edits[0])
    check("about panel has version", f"v{config.VERSION}" in about.edits[0])
    check("about panel drops upstream name", "ISmartCoder" not in about.edits[0])

    policy = FakeCallback(b"policy")
    await call_handler(callback_module.callback_handler, policy)
    check("policy panel renders", "Privacy Policy" in policy.edits[0])

    menu = FakeCallback(b"main_menu")
    await call_handler(callback_module.callback_handler, menu)
    body = menu.edits[0]
    check(
        "menu lists real commands",
        "/ulp" in body and "/extract" in body and "/cmb" in body,
    )
    check(
        "menu drops non-existent commands",
        not any(cmd in body for cmd in ("/broadcast", "/stats", "/restart", "/stop")),
    )

    back = FakeCallback(b"back_to_start")
    await call_handler(callback_module.callback_handler, back)
    check("back button returns to welcome", "Welcome" in back.edits[0])


async def test_ulp(fake):
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "_selftest.txt").write_text(
        "probeuser:pass123\nprobeuser.eg:pass999\n", encoding="utf-8"
    )
    fake.actions.clear()
    event = FakeEvent(OWNER, "/ulp probeuser")
    await call_handler(ulp_module.ulp_handler, event)
    check("/ulp sends a file", bool(fake.files), len(fake.files))
    if fake.files:
        sent = fake.files[-1]
        check(
            "/ulp output contains match",
            "probeuser:pass123" in sent["content"],
            sent["content"][:60],
        )
        check("/ulp drops blocked tld", "probeuser.eg" not in sent["content"])
        check("/ulp caption reports stats", "Matched Lines" in (sent["caption"] or ""))
        check(
            "/ulp cleans its output file", not Path(sent["path"]).exists(), sent["path"]
        )


async def test_extract(fake):
    fake.actions.clear()
    event = FakeEvent(OWNER, "/extract probeuser")
    await call_handler(extract_module.extract_command_handler, event)
    check("/extract shows a format picker", any(a.get("buttons") for a in fake.actions))
    check("/extract picker session stored", OWNER in extract_module._pending_sessions)

    cb = FakeCallback(b"exfmt:domain")
    await call_handler(extract_module.extract_format_callback, cb)
    check("/extract domain delivers a file", bool(fake.files))
    if fake.files:
        sent = fake.files[-1]
        check(
            "/extract keeps allowed domain",
            "probeuser" in sent["content"],
            sent["content"][:60],
        )
        check("/extract drops blocked tld", "probeuser.eg" not in sent["content"])
        check("/extract cleans its output file", not Path(sent["path"]).exists())


async def test_extract_reply(fake):
    reply = FakeEvent(
        OWNER, document=FakeFile("reply.txt", "john.doe@gmail.com:secret9\n")
    )
    event = FakeEvent(OWNER, "/extract", reply=reply)
    await call_handler(extract_module.extract_command_handler, event)
    check("/extract accepts a replied file", OWNER in extract_module._pending_sessions)

    cb = FakeCallback(b"exfmt:mailpass")
    await call_handler(extract_module.extract_format_callback, cb)
    check("/extract mailpass delivers a file", bool(fake.files))
    if fake.files:
        sent = fake.files[-1]
        check(
            "/extract mailpass keeps email",
            "john.doe@gmail.com" in sent["content"],
            sent["content"][:60],
        )


async def test_cmb(fake):
    fake.actions.clear()
    event = FakeEvent(OWNER, "/cmb probeuser")
    await call_handler(cmb_module.cmb_handler, event)
    check("/cmb owner gets a picker", any(a.get("buttons") for a in fake.actions))

    cb = FakeCallback(b"cmbfmt:mailpass")
    await call_handler(cmb_module.cmb_format_cb, cb)
    check("/cmb delivers a file", bool(fake.files))
    if fake.files:
        sent = fake.files[-1]
        check(
            "/cmb keeps allowed combo",
            "probeuser:pass123" in sent["content"],
            sent["content"][:60],
        )
        check("/cmb drops blocked tld", "probeuser.eg" not in sent["content"])

    fake.actions.clear()
    stranger = FakeEvent(STRANGER, "/cmb probeuser", sender_id=STRANGER)
    await call_handler(cmb_module.cmb_handler, stranger)
    check("/cmb blocks strangers", not fake.actions, len(fake.actions))


async def test_add_and_files(fake):
    fake.actions.clear()
    event = FakeEvent(OWNER, "/add 1")
    await call_handler(add_module.add_command_handler, event)
    check("/add asks for files", bool(fake.actions))

    doc = FakeEvent(
        OWNER, document=FakeFile("selftest_upload.txt", "probeuser:pass123\n")
    )
    await call_handler(add_module.add_file_receiver, doc)
    stored = list((ROOT / "data").glob("selftest_upload*.txt"))
    check("/add stores the uploaded database", bool(stored), stored)

    fake.actions.clear()
    files_event = FakeEvent(OWNER, "/files")
    await call_handler(clean_module.files_handler, files_event)
    check("/files answers the owner", bool(fake.actions))

    nav = FakeCallback(f"dbpg:next:{OWNER}:0".encode())
    await call_handler(clean_module.files_nav_cb, nav)
    check("/files navigation works", bool(nav.edits) or bool(fake.actions))

    fake.actions.clear()
    clean_event = FakeEvent(OWNER, "/clean")
    await call_handler(clean_module.clean_handler, clean_event)
    check("/clean shows storage stats", bool(fake.actions))

    fake.actions.clear()
    stranger = FakeEvent(STRANGER, "/files", sender_id=STRANGER)
    await call_handler(clean_module.files_handler, stranger)
    check("/files blocks strangers", not fake.actions, len(fake.actions))


async def test_cleanup_callbacks(fake):
    (ROOT / "downloads").mkdir(exist_ok=True)
    junk = ROOT / "downloads" / "junk.txt"
    junk.write_text("junk", encoding="utf-8")
    cb = FakeCallback(b"dbclean:downloads")
    await call_handler(clean_module.clean_action_cb, cb)
    check("/clean callback removes downloads", not junk.exists())

    db_file = ROOT / "data" / "_selftest.txt"
    if db_file.exists():
        db_cb = FakeCallback(b"dbclean:data")
        await call_handler(clean_module.clean_action_cb, db_cb)
        check("/clean callback removes databases", not db_file.exists())


async def test_session_expiry(fake):
    fake.actions.clear()
    event = FakeEvent(OWNER, "/cmb probeuser")
    await call_handler(cmb_module.cmb_handler, event)
    session = cmb_module._cmb_sessions.get(OWNER)
    check("/cmb session created", session is not None)
    if session:
        session["last_activity"] = time.time() - (config.SESSION_TTL_SECONDS + 60)
        cb = FakeCallback(b"cmbfmt:mailpass")
        await call_handler(cmb_module.cmb_format_cb, cb)
        check("expired session is refused", "Expired" in " ".join(cb.edits), cb.edits)


async def main():
    print("ItsMrULPBot handler self-test")
    print(f"project root: {ROOT}")
    rg = ensure_ripgrep_on_path()
    print(f"ripgrep: {rg or 'NOT FOUND - search tests will fail'}")
    print("-" * 52)
    fake = install_fake_client()

    await test_start(fake)
    await test_help(fake)
    await test_callbacks(fake)
    await test_ulp(fake)
    await test_extract(fake)
    await test_extract_reply(fake)
    await test_cmb(fake)
    await test_add_and_files(fake)
    await test_cleanup_callbacks(fake)
    await test_session_expiry(fake)

    print("-" * 52)
    failed = [name for name, ok in RESULTS if not ok]
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print("failed: " + ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

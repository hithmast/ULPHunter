import asyncio
import re
import time
from pathlib import Path
from typing import Dict, Optional

from telethon import events

import config
from bot import ItsMrULPBot
from helpers import (
    LOGGER,
    SmartButtons,
    build_source_markup,
    clean_download,
    delete_messages,
    edit_message,
    new_task,
    progress_bar,
    send_file,
    send_message,
)
from helpers.botutils import get_args_str
from helpers.func import run_combo_search, get_file_size_str, write_result_file

prefixes = "".join(re.escape(p) for p in config.COMMAND_PREFIXES)
_cmb_pattern = re.compile(rf"^[{prefixes}]cmb(?:\s+.*)?$", re.IGNORECASE)

_CMB_FORMATS = {
    "mailpass": "📥 Mail Pass",
    "userpass": "📥 User Pass",
    "num_pass": "📥 Number Pass",
    "domain": "📥 Domain",
    "url": "📥 URL",
}

_cmb_sessions: Dict[int, Dict] = {}

_AUTHORIZED_IDS = {config.OWNER_ID, config.ADMIN_ID}

# Session timeout: 5 minutes (300 seconds) of inactivity before auto-cleanup
_CMB_SESSION_TTL: float = float(config.SESSION_TTL_SECONDS)


def _is_cmb_session_expired(chat_id: int) -> bool:
    """Check if a CMB session has expired due to inactivity."""
    session = _cmb_sessions.get(chat_id)
    if session is None:
        return True
    elapsed = time.time() - session.get("last_activity", 0)
    return elapsed > _CMB_SESSION_TTL


def _prune_expired_sessions() -> None:
    """Drop sessions that were abandoned, so the dict cannot grow forever."""
    now = time.time()
    stale = [
        chat_id
        for chat_id, session in _cmb_sessions.items()
        if now - session.get("last_activity", 0) > _CMB_SESSION_TTL
    ]
    for chat_id in stale:
        _cmb_sessions.pop(chat_id, None)


def _build_picker():
    sb = SmartButtons()
    sb.button("📥 Mail Pass", callback_data="cmbfmt:mailpass")
    sb.button("📥 User Pass", callback_data="cmbfmt:userpass")
    sb.button("📥 Number Pass", callback_data="cmbfmt:num_pass")
    sb.button("📥 Domain", callback_data="cmbfmt:domain")
    sb.button("📥 URL", callback_data="cmbfmt:url")
    sb.button("❌ Cancel", callback_data="cmbfmt:cancel")
    return sb.build_menu(b_cols=2)


def _build_channel_button():
    return build_source_markup()


@ItsMrULPBot.on(events.NewMessage(pattern=_cmb_pattern))
@new_task
async def cmb_handler(event, bot):
    keyword = get_args_str(event).strip()
    chat_id = event.chat_id

    if config.COMBO_REQUIRE_AUTH:
        sender = await event.get_sender()
        if sender is None or sender.id not in _AUTHORIZED_IDS:
            LOGGER.warning(
                f"Rejected /cmb from unauthorized user {getattr(sender, 'id', None)}"
            )
            return

    if not keyword:
        await send_message(chat_id, "**❌ Please Provide Keyword After The Command**")
        return

    _prune_expired_sessions()
    _cmb_sessions[chat_id] = {"keyword": keyword, "last_activity": time.time()}

    msg = await send_message(chat_id, "**🔍 Please Choose Output Format 📥**")
    if not msg:
        return
    _cmb_sessions[chat_id]["picker_msg_id"] = msg.id
    await edit_message(
        chat_id,
        msg.id,
        "**🔍 Please Choose Output Format 📥**",
        buttons=_build_picker(),
    )


@ItsMrULPBot.on(events.CallbackQuery(data=re.compile(rb"^cmbfmt:")))
async def cmb_format_cb(event):
    chat_id = event.chat_id
    # The session must be validated *before* the activity timestamp is
    # refreshed, otherwise an expired session would be revived by the click.
    was_expired = _is_cmb_session_expired(chat_id)
    if chat_id in _cmb_sessions:
        _cmb_sessions[chat_id]["last_activity"] = time.time()
    fmt_key = event.data.decode().split(":", 1)[1]
    session = _cmb_sessions.pop(chat_id, None)

    if fmt_key == "cancel":
        await event.edit("**❌ Cancelled**")
        return

    if fmt_key not in _CMB_FORMATS:
        await event.edit("**❌ Unknown Format**")
        return

    if session is None or was_expired:
        await event.edit("**❌ Session Expired — Run The Command Again**")
        return

    keyword = session["keyword"]
    await event.edit("**Searching Whole Database For Keyword 🔍**")
    status_msg = await event.get_message()

    try:
        matched, dupes, elapsed_ms = await run_combo_search(keyword, __file__)
    except Exception as exc:
        LOGGER.error(f"cmb_format_cb error: {exc}")
        await event.edit("**❌ Sorry Database Empty**")
        return

    if not matched:
        await event.edit("**❌ Sorry Database Empty**")
        return

    await event.edit("**Found ☑️ Processing...**")

    try:
        file_path = await asyncio.get_running_loop().run_in_executor(
            None, write_result_file, f"CMB_{fmt_key.upper()}", keyword, matched
        )
    except Exception as exc:
        LOGGER.error(f"cmb write error: {exc}")
        await event.edit("**❌ Failed To Write Output File**")
        return

    fname = Path(file_path).name
    fsize = get_file_size_str(file_path)
    fmt_label = _CMB_FORMATS[fmt_key]
    last_upd = [time.time()]
    t_start = time.time()

    async def _prog(cur, tot):
        await progress_bar(cur, tot, status_msg, t_start, last_upd)

    await send_file(
        chat_id,
        file_path,
        caption=(
            f"**🔍 Showing Processed File's Info 📋**\n"
            f"**━━━━━━━━━━━━━━━━**\n"
            f"**File Name** : `{fname}`\n"
            f"**File Size** : `{fsize}`\n"
            f"**File Format** : `{fmt_label}`\n"
            f"**Matched Lines** : `{len(matched)}`\n"
            f"**Duplicates Removed** : `{dupes}`\n"
            f"**Time Taken** : `{elapsed_ms}ms`\n"
            f"**━━━━━━━━━━━━━━━━**\n"
            f"**Thanks For Using Smart Service 📥**"
        ),
        force_document=True,
        buttons=_build_channel_button(),
        progress_callback=_prog,
    )

    await delete_messages(chat_id, status_msg.id)
    clean_download(file_path)

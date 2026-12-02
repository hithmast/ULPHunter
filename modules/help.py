import re

from telethon import events

import config
from bot import ItsMrULPBot
from helpers import LOGGER, SmartButtons, edit_message, new_task, send_message

prefixes = "".join(re.escape(p) for p in config.COMMAND_PREFIXES)
help_pattern = re.compile(rf"^[{prefixes}](help|cmds)(?:\s+.+)?$", re.IGNORECASE)


def build_help_markup():
    sb = SmartButtons()
    sb.button("⚙ Main Menu", callback_data="main_menu", position="header")
    sb.button("ℹ️ About Me", callback_data="about")
    sb.button("📄 Policy & Terms", callback_data="policy")
    return sb.build_menu(b_cols=2, h_cols=1)


@ItsMrULPBot.on(events.NewMessage(pattern=help_pattern))
@new_task
async def help_handler(event, bot=None):
    sender = await event.get_sender()
    first_name = sender.first_name or ""
    last_name = sender.last_name or ""
    name = f"{first_name} {last_name}".strip() or "User"
    LOGGER.info(f"Help command | User: {name} ({sender.id})")

    text = (
        f"**Hi** {name} **Welcome To This Bot!**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"**{config.PROJECT_NAME} ⚙️** is your ultimate ULP toolkit on Telegram — process files & more with ease!\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"Maintained by [{config.CREATOR_NAME}]({config.CREATOR_URL}) — "
        f"[source code]({config.REPO_URL})"
    )

    msg = await send_message(event.chat_id, "**Loading...**")
    if not msg:
        return
    await edit_message(
        event.chat_id, msg.id, text, link_preview=False, buttons=build_help_markup()
    )

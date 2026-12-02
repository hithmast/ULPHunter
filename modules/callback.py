import re

from telethon import events

import config
from bot import ItsMrULPBot
from helpers import LOGGER, SmartButtons, build_about_text, new_task

prefixes = "".join(re.escape(p) for p in config.COMMAND_PREFIXES)


def build_back_markup():
    sb = SmartButtons()
    sb.button("◀️ Back", callback_data="back_to_start")
    return sb.build_menu(b_cols=1)


def build_start_markup():
    sb = SmartButtons()
    sb.button("⚙ Main Menu", callback_data="main_menu", position="header")
    sb.button("ℹ️ About Me", callback_data="about")
    sb.button("📄 Policy & Terms", callback_data="policy")
    return sb.build_menu(b_cols=2, h_cols=1)


@ItsMrULPBot.on(
    events.CallbackQuery(data=re.compile(rb"^(about|policy|main_menu|back_to_start)$"))
)
@new_task
async def callback_handler(event, bot=None):
    data = event.data

    if data == b"about":
        await event.edit(
            build_about_text(), link_preview=False, buttons=build_back_markup()
        )

    elif data == b"policy":
        text = (
            f"**📜 Privacy Policy for {config.PROJECT_NAME}**\n\n"
            f"Welcome to **{config.PROJECT_NAME}**. By using our services, you agree to this privacy policy.\n\n"
            "**1. Information We Collect:**\n"
            "   • **Personal Information:** User ID and username for personalization.\n"
            "   • **Usage Data:** Information on how you use the bot to improve our services.\n\n"
            "**2. Usage of Information:**\n"
            "   • **Service Enhancement:** To provide and improve the bot.\n"
            "   • **Communication:** Updates and new features.\n"
            "   • **Security:** To prevent unauthorized access.\n\n"
            "**3. Data Security:**\n"
            "   • This bot does not permanently store any media or personal data.\n"
            "   • Temporary files are cleaned up after each task automatically.\n"
            "   • We use strong security measures, although no system is 100% secure.\n\n"
            f"Maintained by [{config.CREATOR_NAME}]({config.CREATOR_URL}) — "
            f"[source code]({config.REPO_URL})\n\n"
            f"Thank you for using **{config.PROJECT_NAME}**. We prioritize your privacy and security."
        )
        await event.edit(text, link_preview=False, buttons=build_back_markup())

    elif data == b"main_menu":
        text = (
            f"**🤖 {config.PROJECT_NAME} Commands**\n\n"
            "**Basic Commands:**\n"
            "`/start` - **Show welcome message**\n"
            "`/help` - **Show help message**\n"
            "`/cmds` - **Show all commands**\n\n"
            f"**{config.PROJECT_NAME} Commands:**\n"
            "`/ulp` - **Search ULP based on keyword**\n"
            "`/extract` - **Extract specific format from keyword or file**\n"
            "`/cmb` - **Generate combo for specific keyword**\n\n"
            "**Admin Commands:**\n"
            "`/add` - **Add textual databases to the server**\n"
            "`/files` - **View all database files with navigation**\n"
            "`/clean` - **View DB stats and clean up files**\n\n"
            "**📌 Note:** All commands work only in private chats when the bot is online."
        )
        await event.edit(text, link_preview=False, buttons=build_back_markup())

    elif data == b"back_to_start":
        sender = await event.get_sender()
        first_name = sender.first_name or ""
        last_name = sender.last_name or ""
        name = f"{first_name} {last_name}".strip() or "User"
        text = (
            f"**Hi** {name} **Welcome To This Bot!**\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"**{config.PROJECT_NAME} ⚙️** is your ultimate ULP toolkit on Telegram — process files & more with ease!\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"Maintained by [{config.CREATOR_NAME}]({config.CREATOR_URL}) — "
            f"[source code]({config.REPO_URL})"
        )
        await event.edit(text, link_preview=False, buttons=build_start_markup())

"""Branding helpers - single source of truth for creator and project links.

Maintained by hithmast (Ali Emara) - https://github.com/hithmast
"""

import config
from helpers.buttons import SmartButtons


def creator_line() -> str:
    """Markdown line naming the creator and linking to their profile."""
    return (
        f"• Creator: [{config.CREATOR_DISPLAY_NAME}]({config.CREATOR_URL})\n"
        f"• Source: [{config.REPO_URL}]({config.REPO_URL})"
    )


def build_source_markup():
    """Footer buttons with the updates channel and the source repository."""
    sb = SmartButtons()
    if config.UPDATE_CHANNEL_URL:
        sb.button("Updates Channel", url=f"https://{config.UPDATE_CHANNEL_URL}")
    sb.button("GitHub", url=config.REPO_URL)
    return sb.build_menu(b_cols=2)


def build_about_text() -> str:
    """The `/about` panel content."""
    return (
        f"**ℹ️ About {config.PROJECT_NAME}**\n"
        "**━━━━━━━━━━━━━━━━━**\n"
        f"**Name:** {config.PROJECT_NAME} ⚙️\n"
        f"**Version:** v{config.VERSION} 🛠\n\n"
        "**Development Team:**\n"
        f"{creator_line()}\n\n"
        "**Technical Stack:**\n"
        "• Language: Python 🐍\n"
        "• Libraries: Telethon, ripgrep 📚\n\n"
        "**About:** A powerful ULP utility bot for Telegram - search, process & more!"
    )

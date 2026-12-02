"""Template configuration for ItsMrULPBot.

Copy this file to `config.py` and fill in your own values, or export the same
names as environment variables (the runtime reads `config.py` first and lets
the environment win).

    cp config.example.py config.py
"""

import os
from typing import List


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = _env(name, "1" if default else "0").strip().lower()
    return value not in ("0", "false", "no", "off")


# --- Telegram credentials (get them from @BotFather / my.telegram.org) ---
API_ID = _env_int("API_ID", 0)
API_HASH = _env("API_HASH", "YOUR_API_HASH")
BOT_TOKEN = _env("BOT_TOKEN", "YOUR_BOT_TOKEN")

# --- Project identity ---
PROJECT_NAME = "ItsMrULPBot"
VERSION = "1.0.0"
DESCRIPTION = "Telegram ULP toolkit - search, extract and process text databases"

CREATOR_NAME = "hithmast"
CREATOR_DISPLAY_NAME = "Ali Emara (hithmast)"
CREATOR_HANDLE = "@hithmast"
CREATOR_URL = "https://github.com/hithmast"
REPO_URL = "https://github.com/hithmast/ItsMrULPBot"

UPDATE_CHANNEL_URL = _env("UPDATE_CHANNEL_URL", "t.me/YourUpdatesChannel")

# --- Bot behaviour ---
COMMAND_PREFIXES: List[str] = ["/", "!", ".", ",", "$", "#"]

OWNER_ID = _env_int("OWNER_ID", 0)
ADMIN_ID = _env_int("ADMIN_ID", 0)

COMBO_REQUIRE_AUTH = _env_bool("COMBO_REQUIRE_AUTH", True)
RG_TIMEOUT_SECONDS = _env_int("RG_TIMEOUT_SECONDS", 60)
SESSION_TTL_SECONDS = _env_int("SESSION_TTL_SECONDS", 300)

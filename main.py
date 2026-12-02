"""Entry point for ItsMrULPBot.

Maintained by hithmast (Ali Emara) - https://github.com/hithmast
"""

import asyncio
import importlib.util
import sys
from pathlib import Path

try:  # uvloop is a Linux-only speed-up; fall back to the default loop.
    import uvloop

    asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())
except ImportError:  # pragma: no cover - depends on the platform
    pass

from helpers.logger import LOGGER
from bot import ItsMrULPBot, start_bot

BASE_DIR = Path(__file__).resolve().parent

HANDLER_DIRS = [
    BASE_DIR / "core",
    BASE_DIR / "modules",
]


def load_handlers():
    """Import every handler module so its Telethon decorators register."""
    for directory in HANDLER_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.py")):
            if path.name == "__init__.py":
                continue
            module_name = f"{directory.name}.{path.stem}"
            if module_name in sys.modules:
                continue
            try:
                spec = importlib.util.spec_from_file_location(module_name, path)
                if spec is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
            except Exception as e:
                LOGGER.error(f"Failed to load {module_name}: {e}")


def ensure_directories() -> None:
    """Create the working directories used by the commands."""
    for name in ("data", "downloads"):
        try:
            (BASE_DIR / name).mkdir(parents=True, exist_ok=True)
        except Exception as e:
            LOGGER.error(f"Could not create {name}/ directory: {e}")


async def run_bot():
    await start_bot()
    load_handlers()
    me = await ItsMrULPBot.get_me()
    LOGGER.info(f"Bot Successfully Started! (@{me.username} | id={me.id})")
    await ItsMrULPBot.run_until_disconnected()


def main() -> None:
    """Console-script entry point."""
    ensure_directories()
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        LOGGER.info("Bot stopped by user (KeyboardInterrupt)")
    except Exception as e:
        LOGGER.error(f"Fatal error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()

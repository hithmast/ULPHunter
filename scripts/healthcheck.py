"""Self-test for ItsMrULPBot.

Run it from the project root:

    python scripts/healthcheck.py

It verifies configuration, imports, filtering rules, session timeouts and the
inline keyboards, and - when a datastore is present - performs one live
ripgrep round-trip. It never contacts Telegram, so it is safe to run anywhere.

Exit code 0 means every check passed.
"""

import asyncio
import importlib
import pkgutil
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import helpers.func as func  # noqa: E402
import utils.engine as engine  # noqa: E402

FAILURES = []
SKIPPED = []
RG_AVAILABLE = False


def check(name, condition, detail=""):
    status = "OK  " if condition else "FAIL"
    print(f"[{status}] {name}{(' - ' + str(detail)) if detail else ''}")
    if not condition:
        FAILURES.append(name)


def skip(name, detail=""):
    print(f"[SKIP] {name}{(' - ' + str(detail)) if detail else ''}")
    SKIPPED.append(name)


def check_config():
    check("config.API_ID set", bool(config.API_ID), config.API_ID)
    check(
        "config.API_HASH set",
        bool(config.API_HASH) and "YOUR_API_HASH" not in config.API_HASH,
    )
    check(
        "config.BOT_TOKEN set",
        bool(config.BOT_TOKEN) and "YOUR_BOT_TOKEN" not in config.BOT_TOKEN,
    )
    check("config.OWNER_ID set", bool(config.OWNER_ID), config.OWNER_ID)
    check("config.ADMIN_ID set", bool(config.ADMIN_ID), config.ADMIN_ID)
    check(
        "branding points to hithmast",
        config.CREATOR_URL.rstrip("/") == "https://github.com/hithmast",
        config.CREATOR_URL,
    )
    check(
        "ripgrep timeout sane",
        5 <= config.RG_TIMEOUT_SECONDS <= 300,
        config.RG_TIMEOUT_SECONDS,
    )
    check(
        "session ttl sane",
        30 <= config.SESSION_TTL_SECONDS <= 3600,
        config.SESSION_TTL_SECONDS,
    )


def check_imports():
    for pkg_name in ("core", "modules"):
        pkg = importlib.import_module(pkg_name)
        for info in pkgutil.iter_modules(pkg.__path__):
            if info.name.startswith("_"):
                continue
            try:
                importlib.import_module(f"{pkg_name}.{info.name}")
                check(f"import {pkg_name}.{info.name}", True)
            except Exception as exc:
                check(f"import {pkg_name}.{info.name}", False, exc)


def check_filters():
    blocked = func._is_blocked_domain_value
    check("tld .eg blocked", blocked("mike.eg"))
    check("tld .gov blocked", blocked("mike.gov"))
    check("tld .edu blocked", blocked("mike.edu"))
    check("normal tld kept", not blocked("mike.com"))
    check("emails never blocked", not blocked("john.doe@mike.eg"))

    results, rejected = func._scan_combo_batch(
        ["mike.com:pass123", "mike.eg:pass123", "mike.gov:pass123", "mike.edu:pass123"]
    )
    check("combo keeps allowed record", results == ["mike.com:pass123"], results)
    check("combo rejects blocked tlds", rejected == 3, rejected)

    kept = func._filter_batch(
        ["mike.com:pass123", "mike.eg:pass123", "ok.net:user:pass"]
    )
    check(
        "ulp filter drops blocked tlds",
        kept == ["mike.com:pass123", "ok.net:user:pass"],
        kept,
    )


def check_sessions():
    targets = {
        "modules.add": ("_add_sessions", "_is_session_expired"),
        "modules.cmb": ("_cmb_sessions", "_is_cmb_session_expired"),
        "modules.extract": ("_pending_sessions", "_is_extract_session_expired"),
        "modules.clean": ("_sessions", "_is_clean_session_expired"),
    }
    for name, (dict_name, check_name) in targets.items():
        module = importlib.import_module(name)
        store = getattr(module, dict_name)
        is_expired = getattr(module, check_name)
        probe = -999999
        store[probe] = {
            "last_activity": time.time() - (config.SESSION_TTL_SECONDS + 60)
        }
        expired = is_expired(probe) is True
        store[probe]["last_activity"] = time.time()
        alive = is_expired(probe) is False
        store.pop(probe, None)
        check(f"session ttl {name}", expired and alive)


def check_buttons():
    from helpers.branding import build_about_text, build_source_markup

    about = build_about_text()
    check("about panel names the creator", config.CREATOR_NAME in about)
    check("about panel has version", f"v{config.VERSION}" in about)
    markup = build_source_markup()
    check("source markup built", markup is not None and len(markup.rows) >= 1)


def check_engine():
    global RG_AVAILABLE
    rg = shutil.which(engine.RG_BINARY)
    if not rg:
        skip(
            "ripgrep installed",
            "not found on PATH - install ripgrep to enable the search commands",
        )
        return
    check("ripgrep installed", True, rg)

    async def probe():
        return await engine.invoke_search_engine(["rg", "--version"])

    code, out, err = asyncio.run(probe())
    check(
        "ripgrep executable",
        code == 0,
        (out or err).splitlines()[0] if (out or err) else "",
    )
    RG_AVAILABLE = code == 0


def check_search_pipeline():
    data_dir = ROOT / "data"
    paths = engine.collect_datastore_paths(str(ROOT / "modules" / "ulp.py"))
    if not paths:
        skip("datastore search", "no data/*.txt files present")
        return
    if not RG_AVAILABLE:
        skip("datastore search", "ripgrep is not available on this machine")
        return

    probe_file = data_dir / "_healthcheck_probe.txt"
    try:
        probe_file.write_text(
            "probe.example.com:pass123\nprobe.example.eg:pass123\n", encoding="utf-8"
        )

        async def run():
            combos, _, _ = await func.run_combo_search(
                "probe.example", str(ROOT / "modules" / "cmb.py")
            )
            domains, _, _ = await func.run_extract_on_datastore(
                "probe.example", "domain", str(ROOT / "modules" / "extract.py")
            )
            return combos, domains

        combos, domains = asyncio.run(run())
        check(
            "live search returns allowed combo",
            "probe.example.com:pass123" in combos,
            combos,
        )
        check(
            "live search drops blocked tld", "probe.example.eg" not in domains, domains
        )
    finally:
        probe_file.unlink(missing_ok=True)


def main():
    print("ItsMrULPBot health check")
    print(f"project root: {ROOT}")
    print("-" * 52)
    check_config()
    check_imports()
    check_filters()
    check_sessions()
    check_buttons()
    check_engine()
    check_search_pipeline()
    print("-" * 52)
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed: {', '.join(FAILURES)}")
        return 1
    if SKIPPED:
        print(f"all checks passed ({len(SKIPPED)} skipped: {', '.join(SKIPPED)})")
        return 0
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

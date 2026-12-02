# Fix Plan - ItsMrULPBot

> **All planned work is finished.** The authoritative status, the reasoning and
> the verification results live in [`audit-summary.md`](audit-summary.md).
> Re-validate a checkout any time with `python scripts/healthcheck.py`.

## Completed

| Area | Result |
|---|---|
| Blocked TLDs | Targeted set `{eg, gov, edu}` applied through `helpers/func.py:_is_blocked_domain_value()` to `/ulp`, `/cmb` and `/extract` domain/URL output. Broad blocking was removed to avoid false positives; emails are never blocked. |
| Duplicate helpers | `_ULP_LINE_RE`, `_reformat_ulp_line`, `_reformat_ulp_batch` exist only in `helpers/func.py`. |
| Session expiry | All four session stores (`_add_sessions`, `_cmb_sessions`, `_pending_sessions`, `_sessions`) track `last_activity` and expire after `config.SESSION_TTL_SECONDS` (default 300s). |
| Search timeout | `RG_TIMEOUT_SECONDS` reduced from 300 to 60 (now configurable through `config.py`). |
| `/cmb` formats | `domain` and `url` added, matching `/extract`. |
| Runtime blockers | Missing `time` import and undefined `_sessions` in `modules/clean.py`, Telethon 1.46 button API, circular `bot`/`helpers` import, mandatory `uvloop`, missing `data/`+`downloads/` dirs, broken packaging metadata. |
| Integrity | Removed the four non-existent commands from the menu; `/cmb` is now owner/admin only (`COMBO_REQUIRE_AUTH`). |
| Rebrand | All attribution moved to **hithmast** (`config.py`, `helpers/branding.py`, `README.md`, `LICENSE`, `pyproject.toml`). |
| Verification | `scripts/healthcheck.py` - 31 checks, passing on Windows (Python 3.13) and on the VPS (Python 3.11, Amazon Linux 2023). |

## Remaining (not blocking)

- Rotate the bot token (it was shared in chat) and move `omnixeg_space_login.pem` out of the project folder.
- Add the bot to the announcements channel (`-1001596796736`) as admin so the "Updates Channel" button resolves.
- Add upload size limits and per-user rate limiting.

# ULPHunter — Group File Downloader + NDJSON Store

**Date:** 2026-12-03
**Author:** hithmast (Ali Emara) — with OpenCode
**Status:** Draft for review
**Scope:** Two connected features

1. **Group file downloader** — a personal-account (user-session) client that
   lists the groups the owner has joined and downloads archive/data files out
   of their history.
2. **NDJSON + zstd store** — every ingested file is converted to typed NDJSON
   records, compressed with zstd, stored in `data/`, and the raw source file
   is deleted. The bot keeps searching the datastore **in place, while
   compressed** (ripgrep `--search-zip`), so nothing is ever expanded to disk.

---

## 1. Goals

| Goal | Success signal |
|---|---|
| Download files from the owner's joined groups | `/dl` on a picked group yields files that land in `data/` and arrive in the owner's chat |
| Uniform, structured store | Every ingested source becomes `data/<name>.ndjson.zst` + `<name>.meta.json` |
| Searchable while compressed | `/ulp`, `/extract`, `/cmb` find records inside `.ndjson.zst` files via `rg -z` |
| Space saving | Raw source files are deleted after conversion; store is smaller than the raw text (measured: −23 % with zstd-3 on random credential records, far better on repetitive data) |
| One ingest path | `/add`, replied files and group downloads all use the same converter |
| No surprise data loss | Only files the converter successfully rewrites are deleted; failures are reported and the raw file is kept |
| Owner-only surface | Every new command requires `OWNER_ID`/`ADMIN_ID`; the user session is stored outside the repository with `0600` |

## 2. Non-goals

- No automated joining/leaving of groups, no bulk messaging, no forwarding.
- No `.rar` / `.7z` extraction (no `unrar`/`7z` on the target host) — skipped
  with an explicit reason.
- No web UI, no admin dashboard.
- No automatic migration of the existing `data/*.txt` files at startup
  (deletion is too destructive to do unattended) — `/compact` does it on demand.
- No multi-account support: one user session, one owner.

## 3. Verified constraints (measured, not assumed)

| Fact | Where it was verified | Consequence |
|---|---|---|
| ripgrep **14.1.1** (VPS, Linux) decodes **zstd** and **gzip** internally | `/tmp/probe_rgzip.sh` on the VPS: `zst explicit -z → exit=0, match found` | `.zst` is searchable with no extra system tooling |
| ripgrep decodes **brotli** only by spawning an external `brotli` binary | VPS debug log: `error spawning command '"brotli" "-d" "-c" …'` | Brotli is supported but needs a wrapper; **zstd is the default** |
| ripgrep **16** (Windows, WinGet) shells out for *all* formats | local `--debug`: `gzip: could not find executable in PATH` | Local compressed-search checks must **skip** on Windows; the VPS is the authoritative environment |
| zstd-3 store of 20 000 credential records | `/tmp/probe_store.sh`: raw `.txt` 480 000 B → `.ndjson.zst` 370 057 B (**−23 %**) | Meets the space goal even for high-entropy data |
| Search in place on 20 000 records | `.zst` 0.011 s, `.br` 0.026 s, `.gz` 0.011 s | Compression costs nothing perceptible |

## 4. Architecture

```
                    Telegram (owner in private chat)
                              │
        ┌─────────────────────┴─────────────────────┐
        │                                           │
  BOT CLIENT (existing)                    USER CLIENT (new)
  bot.py :: ULPHunter                       userclient/client.py
  modules/… handlers                        userclient/login.py
        │                                           │
        │  /login /logout /groups /dl /cancel       │  reads group history
        │                                           │
        └───────────────┬───────────────────────────┘
                        │
                 helpers/ingest.py            ← one conversion path
             (parse → NDJSON → zstd → data/)      sources: /add, reply, /dl
                        │
                 data/<name>.ndjson.zst      ← the only persisted data
                 data/<name>.meta.json
                        │
        ┌───────────────┴───────────────────────────┐
        │  rg -z  (decompress in place, never to disk)│
        │  helpers/records.py  → typed records       │
        │  helpers/func.py     → filters + projections│
        └───────────────────────────────────────────┘
                        │
              /ulp  /extract  /cmb  →  result .txt in downloads/
```

New/changed units:

| Unit | Responsibility |
|---|---|
| `userclient/client.py` | Owns the personal-account Telethon client: connect, authorize check, entity resolution, logout |
| `userclient/login.py` | In-chat login state machine (phone → code → 2FA) and session-file handling |
| `userclient/groups.py` | Group listing + pagination model for the picker |
| `modules/groups.py` | Telegram surface: `/login`, `/logout`, `/groups`, `/dl`, `/cancel`, `/compact` |
| `helpers/ingest.py` | Source detection, parsing, NDJSON emission, compression, store write, raw deletion |
| `helpers/records.py` | Record model: parse a line into a typed record; keyword verification; format projections |
| `helpers/func.py` (changed) | Search pipelines use `rg -z`, the record parser and the new projections |
| `utils/engine.py` (changed) | `collect_datastore_paths()` also returns compressed store files |
| `config.py` / `config.example.py` (changed) | New settings, env-overridable |
| `scripts/healthcheck.py` (changed) | Compressor + `rg -z` round-trip checks |
| `scripts/selftest_handlers.py` (changed) | Fake-client coverage for login, picker, download, compact, projections |

## 5. Data model

### 5.1 Store layout

```
data/
  combo_dump.ndjson.zst        # one line = one record
  combo_dump.meta.json         # provenance sidecar
  legacy_baseline.txt          # legacy store, still searchable
downloads/                     # transient results (never searched)
downloads/staging/             # transient raw downloads (deleted after ingest)
```

Naming rules for store files:

- Slug = source file stem, sanitised to `[A-Za-z0-9._-]`, max 80 chars.
- Archive members become their own store file: `<archive>__<member>.ndjson.zst`.
- On collision: `<slug>__<8 hex chars of sha1(content)>.ndjson.zst`.

### 5.2 NDJSON record schema

One JSON object per line, compact separators, UTF-8, `\n` line endings.

```json
{"t":"combo","u":"alice","p":"secret"}
{"t":"mail","m":"alice@example.com","p":"secret"}
{"t":"url","url":"https://example.com/login","u":"alice","p":"secret"}
{"t":"domain","d":"example.com"}
{"t":"num","n":"+201001234567","p":"secret"}
{"t":"raw","r":"a line we could not classify"}
```

| Key | Meaning | Applies to |
|---|---|---|
| `t` | record type: `combo`, `mail`, `url`, `domain`, `num`, `raw` | always |
| `u` | user / login | combo, url |
| `p` | password / secret | combo, mail, url, num |
| `m` | email address | mail |
| `url` | full URL (may embed credentials) | url |
| `d` | host / domain | domain |
| `n` | phone / numeric identifier | num |
| `r` | the original line, verbatim | raw |

Rules:

- Exactly one `t` per record. Unknown/extra source fields are **not** kept —
  the schema is the contract, and unknown keys break the projections.
- Passwords and other secrets are stored as-is; the store is the datastore.
- A record must have at least one value field besides `t`.
- `t:"raw"` keeps the original line so nothing is lost during conversion.

### 5.3 Sidecar (`<name>.meta.json`)

```json
{
  "source_name": "combo_dump.txt",
  "source_type": "text",
  "source_size": 480000,
  "stored_size": 370057,
  "records": 20000,
  "types": {"combo": 19980, "raw": 20},
  "group": "Example Group",
  "group_id": -1001234567890,
  "ingested_at": "2026-12-03T02:15:33Z",
  "compressor": "zstd",
  "level": 3,
  "schema": "ulphunter.ndjson.v1"
}
```

The sidecar is never searched; it exists for `/files`, `/clean` reporting and
for provenance.

## 6. Compression and search mechanics

### 6.1 Compression

- Format is a config switch: `STORE_FORMAT` = `zst` (default) | `br` | `gz`.
- Levels: zstd 1–19 (default **3**), brotli 0–11 (default 5), gzip 1–9
  (default 6).
- Python side: `zstandard` (default), `brotli`, or stdlib `gzip`. The
  compressor module for the configured format is imported lazily; a missing
  module produces a clear error, never a silent fallback to uncompressed.
- Compression is applied in a streaming fashion (chunked) so a 500 MB source
  never needs 500 MB of RAM.
- Writing is atomic: write `*.tmp` → `os.replace()` into place.

### 6.2 Search

- Every ripgrep invocation gains `-z` (`--search-zip`). On the VPS this
  decodes zstd/gzip internally; brotli needs an external binary and is only
  offered when `STORE_FORMAT=br` **and** a `brotli` executable is on `PATH`
  (the health check reports this).
- `collect_datastore_paths()` returns, in order:
  `data/*.ndjson.zst`, `data/*.ndjson.br`, `data/*.ndjson.gz`, `data/*.ndjson`,
  `data/*.txt` (legacy). Non-existent globs are skipped.
- The search keyword is always passed as `--fixed-strings`, case-insensitive.
- The **credential regexes are no longer used as a ripgrep pre-filter** (they
  cannot match JSON text). One uniform pre-filter — the keyword — is used for
  every format; the format-specific extraction happens in the record parser.
  Legacy `.txt` behaviour is unchanged in outcome, because stage 2 applied the
  same regexes before.

### 6.3 Two-stage matching (and why it is needed)

`rg` matches against the raw text of the line, so a JSON key such as
`"t":"combo"` would match the keyword `combo` and return every record.

Therefore stage 2 re-verifies the keyword against **record values only**:

- typed record → the concatenation of `u`, `p`, `m`, `url`, `d`, `n`
- raw record → the `r` value

Case-insensitive substring match. A record that fails the check is dropped,
so `/ulp combo` no longer returns the whole datastore.

## 7. Record parser and projections (`helpers/records.py`)

```python
@dataclass(frozen=True)
class Record:
    kind: str            # combo | mail | url | domain | num | raw
    user: str = ""
    password: str = ""
    email: str = ""
    url: str = ""
    domain: str = ""
    phone: str = ""
    raw: str = ""
```

API:

| Function | Behaviour |
|---|---|
| `parse_line(line: str) -> Record \| None` | JSON object → typed record; otherwise legacy text classification; `None` for blank/unusable lines |
| `record_values(record) -> str` | values only (for keyword verification) |
| `matches_keyword(record, keyword) -> bool` | case-insensitive substring on values |
| `project(record, fmt) -> str \| None` | `fmt` ∈ `ulp`, `mailpass`, `userpass`, `num_pass`, `domain`, `url`, `combo` |
| `is_blocked(record) -> bool` | blocked-TLD check on `d` / URL host; **never** on `m` |

Projection rules:

| Format | Output | Source |
|---|---|---|
| `ulp` | `host:user:pass` when a host is known, else `user:pass` | `d`/URL host + `u` + `p`; a record without `u`/`p` (e.g. a bare domain) produces **no** ULP line |
| `mailpass` | `email:password` | `m` + `p` |
| `userpass` | `user:password` | `u` + `p`; if the record has no `u` but has `m`, the email is used as the identifier (matches the legacy regex behaviour) |
| `num_pass` | `phone:password` | `n` + `p` |
| `domain` | `example.com` | `d` (or host of `url`) |
| `url` | full URL | `url` |
| `combo` | `user:password` | `u` + `p`; for a `mail` record the email is the identifier, matching the legacy combo scanner; URL credentials are unwrapped first; records without a password are skipped |

Legacy `.txt` lines keep their current behaviour exactly:
`_ULP_LINE_RE` / `_CRED_PATTERN_*` / `_STRUCT_PATTERN_MAP` / the combo
scanner in `helpers/func.py` still run for `t:"raw"` records.

Blocked TLDs remain `{eg, gov, edu}` and continue to apply to the domain/URL
projections and to the legacy path. Emails are never blocked.

## 8. Ingest pipeline (`helpers/ingest.py`)

```python
async def ingest_file(source_path, *, store_dir, compressor, level,
                      metadata: dict) -> IngestResult
```

`IngestResult`: `store_path`, `meta_path`, `records`, `types`, `raw_bytes`,
`stored_bytes`, `skipped: list[str]`, `errors: list[str]`.

Flow:

1. **Detect** the source type from the extension and the first bytes:
   `text`, `csv`, `json`, `ndjson`, `zip`, `tar`, `gz`, `unsupported`.
2. **Parse** into records (see below).
3. **Emit** NDJSON to a temp file (`downloads/staging/*.ndjson`).
4. **Compress** into `downloads/staging/*.tmp` with the configured compressor.
5. **Install** the file atomically into `data/<slug>.ndjson.<ext>`.
6. **Write** the sidecar `data/<slug>.meta.json`.
7. **Delete** the raw source file (only on success — see §8.3).

### 8.1 Parsers

| Type | Handling |
|---|---|
| `text` | one record per non-empty line, classified in this order: URL → mail → phone → domain → combo → raw |
| `csv` | delimiter sniffed (`,`, `;`, `|`, tab); a header row is detected by known column names (`user`, `username`, `login`, `email`, `mail`, `pass`, `password`, `pwd`, `url`, `domain`, `host`, `phone`, `mobile`); without a header the row is treated as `user,password` |
| `json` | a JSON array → each element (object → field mapping, string → text classification); a JSON object → one record (or the array under its first array-valued key); otherwise treated as NDJSON |
| `ndjson` | one JSON object per line |
| `zip` | `zipfile`; members filtered by text-ish extension and size; path traversal (`..`, absolute paths) rejected; member and total-size caps applied |
| `tar` / `tar.gz` / `tgz` | `tarfile`; regular files only (symlinks and devices skipped); same caps |
| `gz` | single gzip stream → decompress → re-detect as text/json |
| `unsupported` | `.rar`, `.7z`, binaries → skipped with the reason reported to the user |

Field mapping for JSON/CSV sources (first match wins):
`user ← user | username | login | account | userid`,
`password ← pass | password | pwd | secret`,
`email ← email | mail | email_address`,
`url ← url | link | website | uri`,
`domain ← domain | host | site | website`,
`phone ← phone | mobile | telephone | tel`.

When a mapped value is itself `user:pass` style, it is split into the two
fields.

### 8.2 Archive members

Each qualifying member becomes its **own** store file
(`<archive>__<member>.ndjson.zst` + sidecar), so provenance survives and
per-member record counts stay exact.

### 8.3 Raw-file deletion policy

The raw file is deleted **only** when:

- the source parsed without errors, **and**
- the compressed store file was written and installed successfully, **and**
- the sidecar was written.

If anything fails, the raw file is kept in `downloads/staging/` and the error
is reported to the user with the staging path. Nothing is ever deleted
before its replacement exists.

### 8.4 `/add` behaviour change

`/add` currently writes the uploaded document straight into `data/`. New
behaviour: the upload goes to `downloads/staging/`, is converted, the
compressed store file lands in `data/`, the raw upload is deleted. `/files`
therefore lists `.ndjson.zst` files with their compressed sizes and the
record counts from the sidecar.

### 8.5 Replied files (`/extract` on a reply)

The replied document is staged, converted (same pipeline), and the records
are used for the extraction. It is **not** added to `data/` (unchanged
behaviour), and the staged raw file is deleted after the run.

## 9. User client and authentication (`userclient/`)

### 9.1 Client

```python
class UserClient:
    def __init__(self, session_path: Path): ...
    async def connect(self) -> None            # connect only
    async def is_authorized(self) -> bool
    async def ensure_ready(self) -> None       # raises UserNotAuthorized
    async def groups(self) -> list[GroupInfo]  # joined groups
    async def iter_messages(self, entity): ... # history iterator
    async def logout(self) -> None             # disconnect + delete session file
```

- Session file: `~/ULPHunter.user.session` (configurable, **outside** the
  repository), created with mode `0600`.
- A second `TelegramClient` instance in the same event loop as the bot
  client. Failures are contained: the user client never raises into the bot's
  handler loop, and the bot keeps running when it is disconnected.
- The client is created lazily on first use; bot startup does not depend on
  it.

### 9.2 Login state machine (`/login`)

Owner-only, private chat, 5-minute TTL per step (reuses
`config.SESSION_TTL_SECONDS` and the existing session-dict pattern).

| Step | Bot asks | User sends | Bot does |
|---|---|---|---|
| 1 | phone number (international format) | `/login +201001234567` or a reply with the number | `send_code_request(phone)` → stores `phone`, `phone_code_hash`; asks for the code |
| 2 | login code | the 5-digit code | `sign_in(phone, code, phone_code_hash=…)` |
| 3 | 2FA password (only if `SessionPasswordNeededError`) | the password | `sign_in(password=…)` |
| — | — | — | on success: `disconnect()`, session file kept, confirmation message |

Rules:

- The code and the 2FA password are **never** echoed back and never logged.
- The password is removed from the in-memory session dict immediately after use.
- Any step may be restarted with `/login`; a stale session is discarded.
- `/logout` disconnects, deletes the session file and reports the result.

## 10. Commands

All new commands are owner/admin-only, private-chat-only, and use the existing
prefix set. "Owner/admin-only" means the sender id must be in
`{OWNER_ID, ADMIN_ID}` — this is independent of `COMBO_REQUIRE_AUTH`, which
only governs `/cmb`.

| Command | Behaviour |
|---|---|
| `/login` | Start/continue the user-session login |
| `/logout` | Disconnect the user client and delete its session file |
| `/groups` | List the groups the personal account has joined (paginated picker) |
| `/dl` | Open the same picker; each row has a ⬇️ button that starts the download for that group |
| `/cancel` | Abort the running download of the current chat |
| `/compact` | Convert legacy `data/*.txt` files to the NDJSON store and delete the raw `.txt` files |

### 10.1 Group picker

- Source: `client.get_dialogs()` → entities that are `Chat` or `Channel` with
  `megagroup`/`gigagroup`; channels are included only when
  `DOWNLOAD_INCLUDE_CHANNELS=1` (default **0** — the request was about groups).
- Each row: `⬇️ <title> (<member count>)` with callback data `dlg:<entity_id>`.
- Pagination: `GROUPS_PAGE_SIZE` (default 8) rows per page, `◀️` / `▶️` buttons
  with `grp:<page>`.
- The picker is rebuilt from the live dialog list on every page request.

### 10.2 Download flow

0. Check the free space on the datastore volume: at least
   `DOWNLOAD_MAX_FILES × DOWNLOAD_MAX_SIZE_MB / 4` must be available,
   otherwise the run is refused with the available space reported.
1. Resolve the group entity from the callback payload.
2. `iter_messages(entity, limit=None)` — newest first, whole history.
3. Keep messages that have a document whose extension is in
   `DOWNLOAD_EXTENSIONS`.
4. Stop at `DOWNLOAD_MAX_FILES` (50) or `DOWNLOAD_MAX_SECONDS` (900).
5. For each file: download to `downloads/staging/`, ingest it, then send the
   **compressed store file** back to the owner (caption: original name,
   records, raw size → compressed size).
   - Files larger than 50 MB cannot be uploaded by a bot (Bot API limit) →
     they are sent with the **user client** instead.
6. Delete the staged raw file after each successful ingest.
7. The status message is edited with progress (throttled to one update per
   2 s); a summary is posted at the end (files found, ingested, skipped,
   bytes saved).
8. `/cancel` sets a cancel flag that the loop checks between files.

`DOWNLOAD_SEND_ORIGINAL=1` additionally sends the untouched original file
(default **0** — the raw file is deleted to save space).

### 10.3 `DOWNLOAD_EXTENSIONS` (default)

Archives: `.zip .rar .7z .tar .gz .tgz .bz2 .xz .rar`
Data files: `.txt .csv .json .ndjson .log .xml .yaml .yml .sql .db .sqlite
.xlsx .xls .ini .conf .cfg .dat .lst`

`.rar`/`.7z` are listed so the user can see them being skipped with a reason.

## 11. Configuration

Added to `config.py` (all env-overridable) and `config.example.py`:

| Setting | Default | Meaning |
|---|---|---|
| `STORE_FORMAT` | `zst` | `zst` \| `br` \| `gz` |
| `STORE_COMPRESSION_LEVEL` | `3` | zstd level (1–19) |
| `STORE_SCHEMA` | `ulphunter.ndjson.v1` | schema tag written in sidecars |
| `USER_SESSION_FILE` | `~/ULPHunter.user.session` | user-session path (outside the repo) |
| `DOWNLOAD_MAX_FILES` | `50` | files per group run |
| `DOWNLOAD_MAX_SIZE_MB` | `100` | per-file ceiling |
| `DOWNLOAD_MAX_SECONDS` | `900` | wall-clock ceiling per run |
| `DOWNLOAD_DELAY` | `1.0` | seconds between downloads |
| `DOWNLOAD_EXTENSIONS` | see §10.3 | accepted file extensions |
| `DOWNLOAD_INCLUDE_CHANNELS` | `0` | include channels in the picker |
| `DOWNLOAD_SEND_ORIGINAL` | `0` | also send the untouched original |
| `GROUPS_PAGE_SIZE` | `8` | rows per picker page |

Dependencies added to `requirements.txt` / `pyproject.toml`:
`zstandard` (default), `brotli` (only needed for `STORE_FORMAT=br`).

## 12. Error handling, limits, safety

| Situation | Behaviour |
|---|---|
| No user session / not authorised | "Run `/login` first" — the bot is untouched |
| `SessionPasswordNeededError` | step 3 asks for the 2FA password |
| `PhoneCodeInvalidError`, `PhoneNumberInvalidError`, `PhoneCodeEmptyError`, `SessionPasswordInvalidError` | the message is reported, the flow restarts |
| `FloodWaitError` (user client) | wait `e.seconds`, then continue; the UI shows "rate limited, waiting Ns" |
| `ChatAdminRequiredError`, `ChannelPrivateError`, `UserBannedInChannelError` | the group is skipped with the reason |
| File larger than `DOWNLOAD_MAX_SIZE_MB` | skipped, reason reported, raw not kept |
| Disk full / write error | ingest fails → raw file **kept**, error reported |
| Archive with path traversal or a huge member | member rejected, reason reported |
| Compressor module missing | clear error naming the missing package; no uncompressed fallback |
| `rg` cannot decode the configured format | health check reports **SKIP/WARN** with the fix; search still works for the other formats |

Safety rails:

- Every new command is owner/admin-only and private-chat-only.
- The user session grants full account access: the file lives outside the
  repository with `0600`, is git-ignored, and is never logged.
- The downloader only reads groups the personal account has already joined;
  it never joins, posts or forwards.
- Hard caps: files, bytes per file, total seconds, archive members, total
  member bytes, delay between downloads.
- The store keeps secrets on disk — `data/` stays git-ignored.

## 13. Testing

### 13.1 `scripts/healthcheck.py` (new checks)

| Check | Expectation |
|---|---|
| compressor importable | the module for `STORE_FORMAT` imports |
| `rg` searches the store format | write a fixture → compress → `rg -z` finds it (**SKIP** when no external decoder is available, e.g. Windows dev) |
| record parser round-trip | write a record → parse it back → fields equal |
| ingest produces a store file | ingest a fixture → `.ndjson.zst` exists, sidecar exists, **raw is gone** |
| legacy `.txt` still searchable | `/ulp` finds a record in a plain `.txt` fixture |

### 13.2 `scripts/selftest_handlers.py` (new cases)

- `/login` state machine against a **fake user client**: phone → code → 2FA →
  authorised; invalid code → error message; password never echoed.
- `/groups` picker: page 1, next page, back, and the ⬇️ button payload.
- `/dl` flow with a fake user client that yields messages with documents:
  file is ingested, the compressed file is sent, the raw staging file is
  deleted, the summary is posted.
- `/dl` respects the caps (fake client yields 60 files → only 50 ingested).
- `/compact` converts a legacy `.txt` and deletes it.
- Projections over NDJSON records: `ulp`, `mailpass`, `userpass`, `num_pass`,
  `domain`, `url`, `combo`.
- Keyword verification: `/ulp combo` must **not** match every `"t":"combo"`
  record.
- Blocked-TLD rules still hold on NDJSON records (domains blocked, emails
  never).

### 13.3 Live verification (VPS)

After the owner completes `/login`:

1. `/groups` → the picker lists the owner's groups.
2. `/dl` on one group → files ingested, compressed file delivered.
3. `/ulp <keyword>` → finds records that live only inside the compressed
   store (proves `rg -z` end-to-end).
4. `/extract mailpass` → returns `email:password` from NDJSON records.
5. `du -sh data/` before/after → the space saving is real.

## 14. Deployment and migration

1. `pip install zstandard` in the VPS venv (no system packages needed — rg
   14.1.1 decodes zstd internally).
2. Deploy the new modules, restart the bot.
3. The existing `data/*.txt` files keep working untouched.
4. `/compact` converts them on demand; the raw `.txt` is deleted only after
   the compressed replacement exists.
5. `README.md`, `AGENTS.md` and `audit-summary.md` are updated: new commands,
   the store format, the user-session warning, the `/add` behaviour change.

Local Windows development note: ripgrep 16 there shells out to external
decompressors, so the compressed-search checks **skip** locally. The VPS is
the reference environment; installing a `zstd` binary on the dev box makes the
local checks run too.

## 15. Risks

| Risk | Mitigation |
|---|---|
| The 2FA password is typed in a Telegram chat | it is used once and never stored or logged; the session file is the real secret; the docs warn about it |
| The user session is full account access | file outside the repo, `0600`, git-ignored, owner-only commands |
| Long history scans are slow or rate-limited | file/second caps, `DOWNLOAD_DELAY`, `FloodWait` handling, `/cancel` |
| Disk exhaustion on the VPS | per-file and per-run caps, free-space check before a run, staging cleanup |
| Loss of data during conversion | raw is deleted only after the compressed file and sidecar exist; failures keep the raw file |
| A blocked-TLD rule misfires on NDJSON records | the rule is applied to `d`/URL hosts only, never to emails; covered by tests |

## 16. Acceptance criteria

1. `/login` completes the personal-account login from Telegram and the
   session survives a bot restart.
2. `/groups` lists the owner's joined groups with working pagination.
3. `/dl` on a group downloads matching files, converts them, stores them as
   `data/*.ndjson.zst`, deletes the raw staging files and sends the
   compressed files back.
4. `/ulp`, `/extract` (all five formats) and `/cmb` find records inside
   compressed store files, with no file ever expanded to disk.
5. `/extract mailpass` returns the `m`/`p` fields of NDJSON records exactly.
6. Searching `combo` does not return every record.
7. Legacy `data/*.txt` remains searchable; `/compact` converts it and deletes
   the raw file.
8. The health check and the handler self-test pass on the VPS; the compressed
   checks skip gracefully on Windows.
9. The raw source file is present only while it is being converted.
10. No new command is reachable by a non-owner, and the user session never
    leaves the server.

# ItsMrULPBot Code Audit Report

> **Status note (2026-12-02):** This is the original deep-dive audit of the
> upstream code base. Every P0/P1 item in it has since been fixed and the
> project was re-branded to **hithmast** — see [`audit-summary.md`](audit-summary.md)
> for the current status, the full list of applied fixes and the verification
> results. Run `python scripts/healthcheck.py` to re-validate the checkout.

## Executive Summary
Audit of performance, memory integrity, bandwidth efficiency, and duplication across the ItsMrULPBot Telegram bot codebase.

---

## 1. SEARCH ENGINE PIPELINE (utils/engine.py)

### Performance Concerns

**a) Ripgrep subprocess invocation overhead** (`engine.py:68-95`)
- Each search command (`/ulp`, `/extract`, `/cmb`) spawns a new `rg` subprocess
- No subprocess reuse or caching
- **Impact**: High latency for each search, especially with many concurrent users
- **Verification**: `invoke_search_engine()` creates fresh `asyncio.create_subprocess_exec()` call every time

**b) Thread pool sizing** (`engine.py:13-15`)
```python
THREAD_POOL: ThreadPoolExecutor = ThreadPoolExecutor(
    max_workers=max(8, (os.cpu_count() or 4) * 2)
)
```
- Fixed at import time, no dynamic adjustment
- `max_workers=8` minimum even on massive machines, or `cpu_count * 2`
- **Impact**: May under-utilize on large servers, over-subscribe on small devices
- **Verification**: Hard-coded formula, no environment-based tuning

**c) Chunk-based processing with arbitrary cutoffs** (`func.py:18-20`)
```python
_CHUNK_CUTOFF: int = 10000
_BIG_CHUNK: int = 2500
_SMALL_CHUNK: int = 1000
```
- Magic numbers with no configuration option
- **Impact**: Inconsistent behavior across different data sizes
- **Verification**: `_async_filter` uses `_BIG_CHUNK` if total > `_CHUNK_CUTOFF` else `_SMALL_CHUNK`

**d) Double deduplication** (`engine.py:98-117` + `func.py:285-282`)
- `deduplicate_and_order()` in engine.py
- `_run_combo_pipeline()` in func.py also deduplicates
- **Potential issue**: Depending on call path, data may be deduplicated twice (wasteful but not incorrect)
- **Verification**: Need to trace all call paths

### Memory Leaks

**a) Unbounded subprocess output** (`engine.py:79-82`)
```python
raw_stdout, raw_stderr = await asyncio.wait_for(
    search_process.communicate(),
    timeout=timeout_seconds,
)
```
- Full stdout captured into memory before processing
- **Impact**: OOM on large search results (rg can output megabytes)
- **Verification**: No streaming or chunked reading of subprocess output

**b) Thread pool never shut down** (`engine.py:13-15`)
- Global `THREAD_POOL` created at module import
- No `atexit` handler or context manager for cleanup
- **Impact**: Worker threads persist for process lifetime
- **Verification**: Common pattern but potential issue for long-running services

**c) Session dicts in modules** (multiple files)
- `_add_sessions: Dict[int, Dict] = {}` in `modules/add.py:19`
- `_cmb_sessions: Dict[int, Dict] = {}` in `modules/cmb.py:34`
- `_pending_sessions: Dict[int, Dict] = {}` in `modules/extract.py:44`
- `_sessions: Dict[int, Dict] = {}` in `modules/clean.py:19`
- **All keyed by chat_id, never trimmed unless task completes**
- **Impact**: Memory growth with each new user session, especially `/add` and `/cmb`
- **Verification**: Sessions persist indefinitely; only cleared after task completion

**d) Regex pattern compilation** (`func.py:23-46`)
```python
_ULP_LINE_RE: re.Pattern = re.compile(r'^(?:https?://)?(?:www\.)?([^/:]+).*?[:|]([^:]+)[:|](.+)$')
_CRED_PATTERN_RAW: Dict[str, str] = {
    "mailpass": r'([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})([:|])([^\s]+)',
    "userpass": r'([a-zA-Z0-9_-]{4,})([:|])([^\s]+)',
    "num_pass":  r'((?:\+?)\d[\d\s\-\(\)]*?\d)([:|])([^\s]+)',
}
_STRUCT_PATTERN_MAP: Dict[str, re.Pattern] = {
    "domain": re.compile(...),
    "url": re.compile(...),
}
_CRED_PATTERN_COMPILED: Dict[str, re.Pattern] = {
    k: re.compile(v) for k, v in _CRED_PATTERN_RAW.items()
}
```
- Patterns compiled at module load - good
- But `_COMBO_FINDER_RE`, `_LOGIN_CHECK_RE`, `_URL_HINTS`, `_BAD_USER_MARKERS`, `_BAD_PATH_MARKERS`, `_BLOCKED_TLDS`, `_COMBO_DELIMITERS`, `_COMBO_SPLIT_RE` all compiled at module level
- **Impact**: Moderate - memory is constant, not growing

### Bandwidth Efficiency

**a) Full file downloads without range requests** (`modules/add.py:92-102`, `modules/extract.py:153-154`)
- `await file_event.download_media(file=dest)` downloads entire document
- No support for large file splitting or chunking
- **Impact**: High bandwidth usage for large database files
- **Verification**: No `file.size` checks or partial downloads

**b) Progress bar reports percentage based on current/total** (`pgbar.py:11-26`)
- `speed = (current / elapsed_time / 1024 / 1024)` - MB/s calculation
- **Impact**: Requires knowing total size upfront; `total` may be unknown
- **Verification**: `percentage = (current / total) * 100 if total else 0` - handles zero total

**c) File sanitization with counter loops** (`modules/add.py:94-101`)
```python
safe_name = re.sub(r'[^\w\-.]', '_', file_event.file.name or "db.txt")
dest = str(data_dir / safe_name)
base = Path(dest).stem
ext = Path(dest).suffix
counter = 1
while Path(dest).exists():
    dest = str(data_dir / f"{base}_{counter}{ext}")
    counter += 1
```
- **Impact**: Additional stat calls (`Path(dest).exists()`) for each collision
- **Verification**: Could loop indefinitely if filesystem has issues, but practically safe

### Integrity & Duplication

**a) Blacklist filtering** (`engine.py:46-51`)
```python
def is_record_blacklisted(raw_line: str) -> bool:
    normalised = raw_line.lower()
    for signature in _BLACKLIST_FROZEN:
        if signature in normalised:
            return True
    return False
```
- Checks against: `file:///`, `google.com/maps`, `search?`, `mailto:`, `javascript:`, `data:`, `chrome://`, `about:`, `moz-extension://`, `chrome-extension://`, `[not_saved]`
- **Impact**: Good - prevents leaking suspicious patterns
- **Verification**: Case-insensitive via `.lower()`

**b) Deduplication** (`engine.py:98-117`)
```python
async def deduplicate_and_order(source_items: List[str]) -> Tuple[List[str], int]:
    original_count = len(source_items)
    def _dedup_worker(records: List[str]) -> List[str]:
        observed: set = set()
        unique_records: List[str] = []
        for record in records:
            fingerprint = record.lower()
            if fingerprint not in observed:
                observed.add(fingerprint)
                unique_records.append(record)
        unique_records.sort()
        return unique_records
    active_loop = asyncio.get_running_loop()
    deduplicated = await active_loop.run_in_executor(THREAD_POOL, _dedup_worker, source_items)
    removed_count = original_count - len(deduplicated)
    return deduplicated, removed_count
```
- Case-insensitive fingerprinting (`record.lower()`)
- Sorts unique records
- Returns both deduplicated list and removal count
- **Impact**: Good integrity measure
- **Verification**: Well-implemented

**c) Second deduplication in combo pipeline** (`func.py:272-282`)
```python
async def _run_combo_pipeline(lines: List[str]) -> Tuple[List[str], int]:
    total = len(lines)
    chunk = _BIG_CHUNK if total > _CHUNK_CUTOFF else _SMALL_CHUNK
    gathered: List[str] = []
    loop = asyncio.get_running_loop()
    for i in range(0, total, chunk):
        res, _ = await loop.run_in_executor(THREAD_POOL, _scan_combo_batch, lines[i:i + chunk])
        gathered.extend(res)
        await release_event_loop(i)
    unique, removed = await deduplicate_and_order(gathered)
    return unique, removed
```
- **Issue**: This calls `deduplicate_and_order()` from engine.py, so it's the same function, not a duplicate
- **Verification**: Actually shared, not duplicated

**d) Blacklist also in func.py** (`func.py:69-74`)
```python
def _filter_batch(batch: List[str]) -> List[str]:
    out: List[str] = []
    for ln in batch:
        s = ln.strip()
        if s and not is_record_blacklisted(s):
            out.append(s)
    return out
```
- Used in `_async_filter()` 
- **Impact**: Consistent blacklisting across pipelines
- **Verification**: Good coverage

**e) Module-level pattern duplication** (`func.py` vs `engine.py`)
- Both define `_ULP_LINE_RE` pattern
- `func.py:23-25` vs `engine.py:23-25` (identical)
- **Impact**: Wasted definition, potential inconsistency if one is updated and other isn't
- **Verification**: Exact copy in both files

**f) `_reformat_ulp_line` duplicated** (`func.py:77-81` vs `func.py:84-88` in func.py... wait let me check)
Actually both `helpers/func.py` and `helpers/func.py` contain `_reformat_ulp_line` - looking at my reads, `helpers/func.py:77-81` has one definition, and there's also one in `utils/engine.py`? Let me verify.

Actually from my reads:
- `utils/engine.py:77-81` has `_reformat_ulp_line`
- `helpers/func.py:77-81` has `_reformat_ulp_line` 

These are in different modules but do the same thing. **Impact**: Double maintenance burden, possible divergence.

**g) `_reformat_ulp_batch` also duplicated** (`utils/engine.py:84-85` vs `helpers/func.py:84-85`)
- Same function in two places
- **Impact**: Same as above

---

## 2. MODULE-HANDLER FLOWS AUDIT

### /add Command Flow (`modules/add.py`)

**Flow:**
1. User sends `/add N` 
2. Handler stores session: `_add_sessions[chat_id] = {"expected": amount, "received": [], "owner_id": sender.id}`
3. Bot prompts: "Send The N Database Files Now"
4. Handler listens for ALL new messages in that chat (`@ItsMrULPBot.on(events.NewMessage())`)
5. For each message: checks if it's a document with `.txt` extension
6. Appends to `session["received"]`
7. When `len(received) >= expected`: downloads all files to `data/`, clears session

**Performance Issues:**
- **a) Listens to ALL messages in chat** - even non-document messages trigger the handler
  - `await event.download_media()` only proceeds if `event.document` exists (line 66)
  - But the handler still fires for every message - wasted event processing
  - **Impact**: CPU waste in high-chat-activity scenarios

- **b) No timeout on sessions** - `_add_sessions` persists indefinitely
  - If user never sends enough files, session stays forever
  - **Impact**: Memory leak over time

- **c) Downloads entire files without size validation**
  - No max file size check before download
  - **Impact**: Potential DoS via large file uploads

### /extract Command Flow (`modules/extract.py`)

**Flow:**
1. User sends `/extract [keyword]` or replies to `.txt` file
2. If reply: downloads replied file to `downloads/extr_input_{chat_id}_{timestamp}.txt`
3. If keyword only: searches datastore
4. Prompts format picker (mailpass/userpass/num_pass/domain/url)
5. User selects format -> `_do_extraction()` runs
6. Results written to `downloads/` and sent back

**Performance Issues:**
- **a) Two separate download paths** - replied file vs. none
  - Reply path: downloads to `downloads/`
  - No reply path uses datastore search directly
  - **Impact**: Inconsistent handling, potential for confusion

- **b) Progress bar depends on knowing total** (`pgbar.py`)
  - Extractor may not know total matched lines upfront
  - **Impact**: Progress bar may show 0% until completion

- **c) Format picker blocks per-session** 
  - `_pending_sessions[chat_id]` stores state
  - Only one extraction per chat at a time
  - **Impact**: Users can't start new extraction while one pending

### /cmb Command Flow (`modules/cmb.py`)

**Flow:**
1. User sends `/cmb keyword`
2. Authorized check (`_AUTHORIZED_IDS`)
3. Stores session: `_cmb_sessions[chat_id] = {"keyword": keyword, "picker_msg_id": msg.id}`
4. Presents format picker (mailpass/userpass/num_pass/cancel)
5. User selects format -> `run_combo_search()` -> `write_result_file()` -> send file

**Performance Issues:**
- **a) Limited format options** - only 3 choices + cancel
  - Missing some format keys that `ACCEPTED_FORMAT_KEYS` supports
  - **Impact**: `/extract` supports more formats (`domain`, `url`) than `/cmb`

- **b) Session persists until format selected**
  - `_cmb_sessions[chat_id]` not cleared until format callback fires
  - **Impact**: Blocking state for that chat

### /ulp Command Flow (`modules/ulp.py`)

**Flow:**
1. User sends `/ulp keyword`
2. `run_ulp_search(keyword, __file__)` 
3. `collect_datastore_paths(caller_file)` -> finds `data/*.txt`
4. `invoke_search_engine(["rg", "-i", ... , ...paths])`
5. `tokenize_output_lines(out)` -> split by newlines, filter empty
6. `_async_filter(raw)` -> blacklist filter + dedup
7. `_async_reformat_ulp(unique)` -> reformat ULP lines
8. `write_ulp_file(keyword, matched_lines)` -> write to `downloads/`
9. Send file back to user

**Performance Issues:**
- **a) ripgrep timeout of 300 seconds** (`engine.py:34`)
  - `RG_TIMEOUT_SECONDS: int = 300`
  - **Impact**: Searches can run 5 minutes before timeout
  - **Verification**: Very long for a Telegram bot response

- **b) No cancellation support**
  - Once search starts, can't cancel via Telegram
  - **Impact**: User stuck waiting

- **c) Thread pool usage in filter/reformat**
  - `_async_filter` and `_async_reformat_ulp` use `THREAD_POOL`
  - But `invoke_search_engine` runs in event loop directly (not thread pool)
  - **Impact**: Mixed execution models, potential thread pool contention

### /clean Command Flow (`modules/clean.py`)

**Flow:**
1. User sends `/clean`
2. Shows stats: total files, total DB size, total generated DB, disk usage
3. Presents buttons: "Clean Up DB" and "Clean Up Downloads"
4. User clicks -> deletes files from `data/` or `downloads/`

**Performance Issues:**
- **a) `_data_dir()` and `_dl_dir()` computed from `__file__`** (`clean.py:26-31`)
  - `Path(__file__).resolve().parent.parent / "data"`
  - **Impact**: Always resolves from module file location, not configurable
  - **Verification**: Works for this repo structure but not flexible

- **b) Disk usage via `shutil.disk_usage("/")`** (`clean.py:63-68`)
  - Reports total used disk on root partition
  - **Impact**: Misleading - shows entire disk usage, not just bot's data
  - **Verification**: Could be concerning for users with large disks

---

## 3. CRITICAL FINDINGS

### High Priority

1. **`BLOCKED_TLDS` contains top-level domains** (`func.py:62`)
```python
_BLOCKED_TLDS: FrozenSet[str] = frozenset({'com', 'org', 'net', 'edu', 'gov', 'io', 'co'})
```
- **Issue**: These are TLDs only (e.g., `com`, not `example.com`)
- **Impact**: Blacklist check `if '.' in ul and '@' not in ul and any(ul.endswith(f'.{t}') for t in _BLOCKED_TLDS)` will match things like `user@com` or any string ending in `.com` after a dot
- **Verification**: Likely intentional for combo filtering, but the pattern `ul.endswith(f'.{t}')` with `t='com'` would match `something.com` which may be too broad

2. **`_BLOCKED_TLDS` blocking legitimate domains** (`func.py:259-261`)
```python
tld_hit = '.' in ul and '@' not in ul and any(ul.endswith(f'.{t}') for t in _BLOCKED_TLDS)
if any(m in ul for m in _BAD_USER_MARKERS) or tld_hit or path_hit:
    rejected += 1
    continue
```
- Blocks any user field ending in `.com`, `.org`, etc.
- **Impact**: May reject valid usernames that happen to end with common TLDs
- **Example**: Username `mike.com` would be rejected even though it's a valid username

3. **`/add` session never expires** (`modules/add.py:19`)
- `_add_sessions` dict grows without bound
- **Impact**: Memory leak over days/weeks of bot operation

4. **Search timeout of 300 seconds** (`engine.py:34`)
- **Impact**: Users wait up to 5 minutes for search results
- **Suggestion**: Reduce to 60-120 seconds, or add cancellation

### Medium Priority

5. **Duplicate pattern definitions** (`func.py:23-25` vs `engine.py:23-25`)
- `_ULP_LINE_RE` defined in both `utils/engine.py` and `helpers/func.py`
- **Impact**: Maintenance burden, potential inconsistency

6. **Duplicate `_reformat_ulp_line` and `_reformat_ulp_batch`** across `utils/engine.py` and `helpers/func.py`
- **Impact**: Same as above

7. **`_BIG_CHUNK` / `_SMALL_CHUNK` arbitrary cutoff** (`func.py:18-20`)
- No explanation for why 10000/2500/1000
- **Impact**: Behavior may not be optimal for all data sizes

8. **`/cmb` only supports 3 formats** vs `/extract` supporting 5
- `/cmb` missing `domain` and `url` formats
- **Impact**: Inconsistent API between similar commands

### Low Priority

9. **`shutil.disk_usage("/")` in clean handler** (`clean.py:63-68`)
- Reports total system disk usage
- **Impact**: Misleading stats, not bot-specific

10. **No rate limiting on search commands**
    - FloodWait handled at message-sending level, but no per-user search rate limit
    - **Impact**: Could trigger Telegram flood waits excessively

11. **Session dicts could grow unbounded** across all modules
    - `_add_sessions`, `_cmb_sessions`, `_pending_sessions`, `_sessions`
    - **Impact**: Long-term memory growth

12. **`get_args_str` simple split may break on quoted arguments** (`botutils.py:168-173`)
    ```python
    def get_args_str(message):
        text = message.text if hasattr(message, 'text') else str(message)
        if not text:
            return ""
        parts = text.split(None, 1)
        return parts[1].strip() if len(parts) >= 2 else ""
    ```
- **Impact**: Keywords with spaces may not parse correctly if not quoted
- **Verification**: Works for single-keyword commands, but `/extract` and `/cmb` expect single keywords

---

## 4. RECOMMENDATIONS

### Critical Fixes

1. **Fix `_BLOCKED_TLDS` logic** (`func.py:259-261`)
   - Current: Blocks usernames ending in `.com`, `.org`, etc.
   - Fix: Should check if TLD is the *only* part after `@` or in a structured way
   - Or reduce scope: only block known bad patterns, not all common TLDs

2. **Add session expiration** to all module session dicts
   - Add `timeout` parameter or `last_activity` tracking
   - Auto-clean sessions older than X minutes

3. **Reduce search timeout** from 300s to 60s
   - Or add `/cancel` support for ongoing searches

4. **Remove duplicate pattern definitions**
   - Choose one location for `_ULP_LINE_RE`, `_reformat_ulp_line`, `_reformat_ulp_batch`
   - Remove from the other location

### Recommended Improvements

5. **Add configurable chunk sizes** via environment variables or config
   - Allow tuning without code changes

6. **Implement file size limits** for uploads
   - Prevent abuse via large file uploads

7. **Add rate limiting** per user/chat for search commands
   - Track last search time per chat_id

8. **Make data/download directories configurable**
   - Currently hardcoded relative to module file location

9. **Add proper cleanup** for thread pool on bot shutdown
   - `atexit.register(THREAD_POOL.shutdown)` or similar

10. **Fix blocked TLDs to be more specific**
    - Instead of blocking `.com`/`.org` generally, block specific patterns like `google.com`, `search?`, etc.

### Bandwidth Optimization

11. **Add option for partial downloads** or file size warnings
    - Notify user if file is too large before downloading

12. **Implement download resumption or chunking** for large databases
    - Currently downloads entire files in one API call

---

## 5. INTEGRITY VALIDATION

### Data Consistency

- **Deduplication is case-insensitive** (`record.lower()` fingerprint) - good for detecting same credentials with different casing
- **Blacklist is case-insensitive** (`.lower()` in `is_record_blacklisted`) - consistent
- **File naming sanitization** replaces non-alphanumeric with `_` - prevents path issues
- **Counter-based naming** for filename collisions - good

### Edge Cases

- **Empty database**: `collect_datastore_paths()` returns `[]` if `data/` doesn't exist -> search commands report "Database Empty" - good
- **No ripgrep**: Returns `(-2, "", "ripgrep binary not found")` - good error handling
- **Timeout**: Returns graceful message - good
- **Unauthorized access**: Most admin commands check `_AUTHORIZED_IDS` - good

### Integrity Risks

- **`_add_sessions` tracks by chat_id only** - if same user has multiple chats, sessions could conflict if they use same chat number
- **No validation of downloaded file content** - assumes `.txt` files contain valid data format
- **Blacklist may be too broad** (TLD blocking) - could reject legitimate data

---

## 6. SUMMARY SCORE

| Category | Score | Notes |
|----------|-------|-------|
| Performance | 6/10 | Good chunking, thread pool; concerns: timeout, subprocess overhead, duplicate patterns |
| Memory | 5/10 | Session dicts could grow, no expiration, thread pool not shut down |
| Integrity | 7/10 | Good dedup/blacklist; concerns: blocked TLDs too broad |
| Bandwidth | 6/10 | Full downloads, good progress bar; concerns: no size limits |
| Duplication | 4/10 | Patterns and helper functions defined in 2+ places |
| **Overall** | **5.6/10** | Solid foundation, several areas for improvement |

---
*End of Audit Report*
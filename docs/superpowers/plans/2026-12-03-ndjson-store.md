# NDJSON + zstd Store — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every ingested file becomes a typed NDJSON file compressed with zstd in `data/`, the raw source is deleted, and `/ulp`, `/extract` and `/cmb` keep searching the datastore **in place, while compressed**.

**Architecture:** A new `helpers/records.py` turns any matched line into a typed `Record` (NDJSON object or legacy text classification); a new `helpers/ingest.py` converts raw sources into NDJSON and compresses them through `helpers/compression.py`; `helpers/func.py` keeps using ripgrep but adds `-z` so ripgrep decompresses on the fly, then projects the typed records into the existing output formats.

**Tech Stack:** Python 3.11 (VPS) / 3.13 (dev), Telethon 1.46, ripgrep 14.1.1 (`-z`), `zstandard` (new dependency), stdlib `gzip`, optional `brotli`.

**Spec:** `docs/superpowers/specs/2026-12-03-group-downloader-ndjson-store-design.md` (§5–§8, §11–§14). This plan covers the store half; the downloader half is `docs/superpowers/plans/2026-12-03-group-downloader.md`.

## Global Constraints

- Python `>= 3.9` (`pyproject.toml`); developed on 3.13/Windows, deployed on 3.11/Linux.
- The only new runtime dependency is `zstandard` (required for the default `zst` store); `brotli` is optional and only needed when `STORE_FORMAT=br`.
- `STORE_FORMAT` default `zst`; `STORE_COMPRESSION_LEVEL` default `3`; `STORE_SCHEMA` default `ulphunter.ndjson.v1`.
- Blocked TLDs are exactly `{eg, gov, edu}`; **emails are never blocked**.
- A raw source file is deleted **only after** its compressed store file **and** its sidecar exist. On any failure the raw file stays and the error is reported.
- Searches never expand a store file to disk — ripgrep decompresses in place (`-z`).
- The datastore stays git-ignored (`data/`, `downloads/`); transient raw files live in `downloads/staging/`.
- Legacy `data/*.txt` stays searchable; only `/compact` converts it (and then deletes the raw).
- Tests follow the repo pattern: standalone scripts in `scripts/` that print `[OK]`/`[FAIL]` and exit non-zero on failure. **No pytest.**
- Every new command is owner/admin-only (`{OWNER_ID, ADMIN_ID}`) and private-chat-only; prefixes come from `config.COMMAND_PREFIXES`.

## Review Focus

Five failure modes the spec implies; each is pinned by a test in the task that owns the code.

1. **A keyword that only appears as a JSON key** (`combo`) must not return every record — the value-only keyword check (Task 4).
2. **A raw file must survive a failed conversion** — never deleted before the replacement exists (Task 3).
3. **A search must never write an expanded copy** of a store file to disk (Task 4).
4. **A domain ending in `.eg` is dropped, an email `a@x.eg` is kept** (Task 1 and Task 4).
5. **A binary, empty or non-UTF-8 source produces a clear error** — never a crash and never a silently empty store (Task 3).

## File Structure

| File | Responsibility |
|---|---|
| `helpers/domains.py` (new) | The single blocked-TLD rule, shared by the new record code and the legacy code |
| `helpers/records.py` (new) | `Record` model, line classification, keyword check, format projections |
| `helpers/compression.py` (new) | Streaming zstd/br/gzip compressor + one-shot decompressor |
| `helpers/ingest.py` (new) | Source detection, parsers, NDJSON emission, store + sidecar write, raw deletion |
| `helpers/func.py` (modify) | Search pipelines use `-z`, the record parser and the projections |
| `utils/engine.py` (modify) | `collect_datastore_paths()` also returns compressed store files |
| `modules/add.py` (modify) | Uploads are staged, converted and the raw deleted |
| `modules/clean.py` (modify) | `/files` and `/clean` know about compressed store files |
| `modules/compact.py` (new) | `/compact` converts legacy `.txt` files and deletes them |
| `config.py`, `config.example.py` (modify) | `STORE_FORMAT`, `STORE_COMPRESSION_LEVEL`, `STORE_SCHEMA` |
| `requirements.txt`, `pyproject.toml` (modify) | `zstandard` dependency |
| `scripts/selftest_store.py` (new) | Unit tests for records, compression, ingest and search |
| `scripts/healthcheck.py` (modify) | Compressor + `rg -z` round-trip checks |
| `scripts/selftest_handlers.py` (modify) | `/add`, `/files`, `/clean`, `/compact` handler tests |

---

### Task 1: Blocked-domain rule + typed record model

**Files:**
- Create: `helpers/domains.py`
- Create: `helpers/records.py`
- Create: `scripts/selftest_store.py`
- Modify: `helpers/func.py` (delete the local `_is_blocked_domain_value` + `_BLOCKED_TLDS`, import from `helpers.domains`)

**Interfaces:**
- Consumes: nothing (first task).
- Produces:
  - `helpers.domains.BLOCKED_TLDS: FrozenSet[str]` = `frozenset({"eg", "gov", "edu"})`
  - `helpers.domains.is_blocked_domain_value(value: str) -> bool` — unchanged behaviour, moved verbatim from `helpers/func.py`
  - `helpers.records.Record` — frozen dataclass, fields in this order: `kind: str`, `user: str = ""`, `password: str = ""`, `email: str = ""`, `url: str = ""`, `domain: str = ""`, `phone: str = ""`, `raw: str = ""`
  - `helpers.records.parse_line(line: str) -> Optional[Record]` — JSON object → typed record; otherwise `classify_text_line`; `None` for blank lines
  - `helpers.records.classify_text_line(line: str) -> Record`
  - `helpers.records.record_values(record: Record) -> str`
  - `helpers.records.matches_keyword(record: Record, keyword: str) -> bool`
  - `helpers.records.project(record: Record, fmt: str) -> Optional[str]`
  - `helpers.records.is_blocked(record: Record) -> bool`
  - `helpers.records.to_ndjson_line(record: Record) -> str`
  - `helpers.records.PROJECTION_FORMATS: Tuple[str, ...]` = `("ulp", "mailpass", "userpass", "num_pass", "domain", "url", "combo")`

- [ ] **Step 1: Create the store test harness**

Create `scripts/selftest_store.py` with this shape (no test framework):

```python
"""Unit tests for the NDJSON store (records, compression, ingest, search).

Runs against a throw-away directory; the real data/ and downloads/ folders
are never touched.  Exit code 0 means every check passed.

    python scripts/selftest_store.py [--keep]
"""

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RESULTS = []
WORKSPACE = Path(tempfile.mkdtemp(prefix="ulphunter-store-"))


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition)))
    status = "OK  " if condition else "FAIL"
    print(f"[{status}] {name}{(' - ' + str(detail)) if detail else ''}")


def skip(name, reason):
    print(f"[SKIP] {name} - {reason}")


def finish():
    print("-" * 52)
    failed = [n for n, ok in RESULTS if not ok]
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print("failed: " + ", ".join(failed))
    if "--keep" not in sys.argv:
        shutil.rmtree(WORKSPACE, ignore_errors=True)
    else:
        print(f"workspace kept: {WORKSPACE}")
    return 1 if failed else 0
```

- [ ] **Step 2: Write the failing record tests**

Add to `scripts/selftest_store.py`:

```python
from helpers import records  # noqa: E402


def test_record_parsing():
    combo = records.parse_line('{"t":"combo","u":"alice","p":"secret"}')
    check("parse ndjson combo", combo is not None and combo.kind == "combo")
    check("parse ndjson combo user", combo.user == "alice")
    check("parse ndjson combo password", combo.password == "secret")

    mail = records.parse_line('{"t":"mail","m":"a@example.com","p":"secret"}')
    check("parse ndjson mail", mail is not None and mail.kind == "mail")
    check("parse ndjson mail email", mail.email == "a@example.com")

    check("parse blank line", records.parse_line("   ") is None)
    check("parse invalid json falls back to text",
          records.parse_line("not json").kind == "raw")


def test_classification():
    check("classify user pass", records.classify_text_line("alice:secret").kind == "combo")
    check("classify host user pass",
          records.classify_text_line("site.com:alice:secret").domain == "site.com")
    check("classify host user pass user",
          records.classify_text_line("site.com:alice:secret").user == "alice")
    check("classify mail pass", records.classify_text_line("a@example.com:secret").kind == "mail")
    check("classify bare domain", records.classify_text_line("example.com").kind == "domain")
    check("classify url", records.classify_text_line("https://example.com/login").kind == "url")
    check("classify url creds user",
          records.classify_text_line("https://alice:secret@example.com/login").user == "alice")
    check("classify unknown is raw", records.classify_text_line("hello world").kind == "raw")


def test_keyword_matching():
    record = records.parse_line('{"t":"combo","u":"alice","p":"secret"}')
    check("values exclude the type key", "combo" not in records.record_values(record))
    check("keyword matches value", records.matches_keyword(record, "ALICE"))
    check("keyword ignores type key", not records.matches_keyword(record, "combo"))


def test_projections():
    combo = records.parse_line('{"t":"combo","u":"alice","p":"secret"}')
    check("project ulp", records.project(combo, "ulp") == "alice:secret")
    host = records.parse_line('{"t":"combo","u":"alice","p":"secret","d":"site.com"}')
    check("project ulp with host", records.project(host, "ulp") == "site.com:alice:secret")
    check("project ulp skips domain only",
          records.project(records.parse_line('{"t":"domain","d":"site.com"}'), "ulp") is None)
    mail = records.parse_line('{"t":"mail","m":"a@example.com","p":"secret"}')
    check("project mailpass", records.project(mail, "mailpass") == "a@example.com:secret")
    check("project userpass uses email", records.project(mail, "userpass") == "a@example.com:secret")
    check("project combo uses email", records.project(mail, "combo") == "a@example.com:secret")
    num = records.parse_line('{"t":"num","n":"+201001234567","p":"secret"}')
    check("project num_pass", records.project(num, "num_pass") == "+201001234567:secret")
    check("project domain", records.project(records.parse_line('{"t":"domain","d":"site.com"}'), "domain") == "site.com")
    check("project url", records.project(records.parse_line('{"t":"url","url":"https://x.com/a"}'), "url") == "https://x.com/a")


def test_blocking():
    check("blocked domain record", records.is_blocked(records.parse_line('{"t":"domain","d":"x.eg"}')))
    check("blocked gov domain", records.is_blocked(records.parse_line('{"t":"domain","d":"x.gov"}')))
    check("blocked edu domain", records.is_blocked(records.parse_line('{"t":"domain","d":"x.edu"}')))
    check("email never blocked", not records.is_blocked(records.parse_line('{"t":"mail","m":"a@x.eg","p":"s"}')))
    check("normal domain kept", not records.is_blocked(records.parse_line('{"t":"domain","d":"x.com"}')))


def test_ndjson_line():
    line = records.to_ndjson_line(records.parse_line('{"t":"combo","u":"alice","p":"secret"}'))
    check("ndjson line is compact", line == '{"t":"combo","u":"alice","p":"secret"}')
    check("ndjson line round trips", records.parse_line(line).password == "secret")
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_store.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'helpers.records'`

- [ ] **Step 4: Implement `helpers/domains.py`**

Move `_BLOCKED_TLDS` and `_is_blocked_domain_value` from `helpers/func.py` verbatim into `helpers/domains.py`, renamed to the public names `BLOCKED_TLDS` and `is_blocked_domain_value`. Keep the docstring explaining that emails are never blocked.

In `helpers/func.py`: delete both definitions, add
`from helpers.domains import BLOCKED_TLDS as _BLOCKED_TLDS, is_blocked_domain_value as _is_blocked_domain_value`
so the two existing call sites keep working unchanged.

- [ ] **Step 5: Implement `helpers/records.py`**

Create the module with:

- The `Record` frozen dataclass exactly as specified above.
- `PROJECTION_FORMATS = ("ulp", "mailpass", "userpass", "num_pass", "domain", "url", "combo")`.
- `parse_line(line)`: strip; return `None` for empty; try `json.loads`; if the result is a dict → build the record from the known keys (`t`, `u`, `p`, `m`, `url`, `d`, `n`, `r`); a dict without a usable `t` or without any value field → fall through to `classify_text_line`; otherwise `classify_text_line`.
- `classify_text_line(line)`: classification order **URL → mail → phone → host:user:pass → user:pass → bare domain → raw**. Reuse the existing regexes from `helpers/func.py` (`_ULP_LINE_RE`, `_CRED_PATTERN_RAW["mailpass"]`, `_CRED_PATTERN_RAW["num_pass"]`, `_STRUCT_PATTERN_MAP["domain"]`) — copy them into `helpers/records.py` and have `helpers/func.py` import them from there, so the two modules never disagree about what a record is. URL credentials are unwrapped into `user`/`password` and the host into `domain`.
- `record_values(record)`: space-joined `user, password, email, url, domain, phone` (and `raw` for a raw record). Never the `kind`.
- `matches_keyword(record, keyword)`: case-insensitive substring of the keyword in `record_values(record)`; an empty keyword matches everything.
- `project(record, fmt)`:
  - `ulp` → `host:user:pass` when a host is known, else `user:pass`; `None` when the record has no user **and** no password (a bare domain produces no ULP line).
  - `mailpass` → `email:password`; `userpass` → `user:password`, falling back to the email when there is no user; `num_pass` → `phone:password`; `domain` → the domain (or the URL host); `url` → the URL; `combo` → `user:password`, using the email as the identifier for a `mail` record and unwrapping URL credentials first.
  - A projection that needs a field the record does not have returns `None`.
  - `fmt` not in `PROJECTION_FORMATS` raises `ValueError`.
- `is_blocked(record)`: `is_blocked_domain_value(record.domain)` or, for a URL record, `is_blocked_domain_value(record.url)`; a `mail` record is never blocked.
- `to_ndjson_line(record)`: `json.dumps` with `separators=(",", ":")`, `ensure_ascii=False`, keys emitted in the order `t, u, p, m, url, d, n, r`, empty fields omitted.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_store.py`
Expected: PASS — all record checks report `[OK]`, exit code 0

- [ ] **Step 7: Run the existing suites to catch regressions**

Run: `python -X utf8 scripts/healthcheck.py` and `python -X utf8 scripts/selftest_handlers.py`
Expected: healthcheck "all checks passed"; handler self-test `41/41 checks passed`

- [ ] **Step 8: Commit**

```bash
git add helpers/domains.py helpers/records.py helpers/func.py scripts/selftest_store.py
git commit -m "Add typed record model and shared blocked-domain rule"
```

---

### Task 2: Streaming compressor

**Files:**
- Create: `helpers/compression.py`
- Modify: `requirements.txt`, `pyproject.toml`
- Modify: `scripts/selftest_store.py`

**Interfaces:**
- Consumes: `config.STORE_FORMAT`, `config.STORE_COMPRESSION_LEVEL` (added in Task 6 — until then the tests pass the format explicitly).
- Produces:
  - `helpers.compression.SUPPORTED_FORMATS: Tuple[str, ...]` = `("zst", "br", "gz")`
  - `helpers.compression.store_extension(fmt: str) -> str` — `"zst"`, `"br"` or `"gz"`
  - `helpers.compression.StoreCompressor(fmt: str, level: int)` with
    - `.compress_file(src: Path, dst: Path) -> int` — chunked, returns bytes written
    - `.compress_bytes(data: bytes) -> bytes`
    - `.decompress_bytes(data: bytes) -> bytes`
  - `helpers.compression.build_compressor() -> StoreCompressor` — reads `config.STORE_FORMAT` / `config.STORE_COMPRESSION_LEVEL`

- [ ] **Step 1: Write the failing compression tests**

Add to `scripts/selftest_store.py`:

```python
from helpers import compression  # noqa: E402


def test_compression_roundtrip():
    payload = ("alice:secret\n" * 500).encode()
    for fmt in ("zst", "gz"):
        comp = compression.StoreCompressor(fmt, 3 if fmt == "zst" else 6)
        blob = comp.compress_bytes(payload)
        check(f"{fmt} round trip", comp.decompress_bytes(blob) == payload)
        check(f"{fmt} shrinks repetitive data", len(blob) < len(payload) // 4)
    try:
        brotli_comp = compression.StoreCompressor("br", 5)
    except RuntimeError:
        skip("br round trip", "brotli is not installed")
    else:
        blob = brotli_comp.compress_bytes(payload)
        check("br round trip", brotli_comp.decompress_bytes(blob) == payload)


def test_compression_file(tmp_name="sample.ndjson"):
    src = WORKSPACE / tmp_name
    src.write_text("alice:secret\n" * 500, encoding="utf-8")
    dst = WORKSPACE / "sample.ndjson.zst"
    comp = compression.StoreCompressor("zst", 3)
    written = comp.compress_file(src, dst)
    check("compress_file writes bytes", written == dst.stat().st_size)
    check("compress_file output is smaller", dst.stat().st_size < src.stat().st_size)
    check("compress_file round trip",
          comp.decompress_bytes(dst.read_bytes()) == src.read_bytes())


def test_compression_errors():
    try:
        compression.StoreCompressor("rar", 3)
    except ValueError:
        check("unknown format rejected", True)
    else:
        check("unknown format rejected", False)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_store.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'helpers.compression'`

- [ ] **Step 3: Add the dependency**

In `requirements.txt` add `zstandard>=0.22.0`. In `pyproject.toml` add `dependencies = ["telethon>=1.34", "uvloop>=0.19", "zstandard>=0.22.0"]` (keep the existing entries, add the new one).

Install locally: `pip install zstandard`

- [ ] **Step 4: Implement `helpers/compression.py`**

- `SUPPORTED_FORMATS = ("zst", "br", "gz")`.
- `store_extension(fmt)` returns the extension for a supported format; raises `ValueError` otherwise.
- `StoreCompressor.__init__(fmt, level)`: validate the format (raise `ValueError` for an unknown one) and the level per format (zstd 1–19, brotli 0–11, gzip 1–9 → `ValueError` outside the range). Import the backend lazily inside the methods and raise `RuntimeError(f"missing compressor package: ...")` when it is not installed — never fall back to uncompressed.
- `compress_file(src, dst)`: read the source in 1 MiB chunks and write through the backend writer:
  - `zst` → `zstandard.ZstdCompressor(level=level).stream_writer(fh)`
  - `br` → `brotli.Compressor(quality=level)` with `.process(chunk)` and a final `.finish()`
  - `gz` → `gzip.GzipFile(fileobj=fh, mode="wb", compresslevel=level)`
  Return the number of bytes written to `dst`.
- `compress_bytes(data)` / `decompress_bytes(data)`: one-shot equivalents (`zstandard.ZstdDecompressor().decompress(data)`, `brotli.decompress(data)`, `gzip.decompress(data)`).
- `build_compressor()`: `StoreCompressor(config.STORE_FORMAT, config.STORE_COMPRESSION_LEVEL)` — read the values with `getattr(config, ..., default)` so the module works before Task 6 lands.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_store.py`
Expected: PASS — the compression checks report `[OK]`

- [ ] **Step 6: Commit**

```bash
git add helpers/compression.py requirements.txt pyproject.toml scripts/selftest_store.py
git commit -m "Add streaming zstd/brotli/gzip compressor for the store"
```

---

### Task 3: Ingest pipeline

**Files:**
- Create: `helpers/ingest.py`
- Modify: `scripts/selftest_store.py`

**Interfaces:**
- Consumes: `helpers.records.Record` / `parse_line` / `to_ndjson_line` (Task 1), `helpers.compression.StoreCompressor` (Task 2).
- Produces:
  - `helpers.ingest.IngestResult` — dataclass: `store_path: str`, `meta_path: str`, `source_name: str`, `records: int`, `types: Dict[str, int]`, `raw_bytes: int`, `stored_bytes: int`, `skipped: List[str]`, `errors: List[str]`
  - `helpers.ingest.detect_source_type(path: Path) -> str` — one of `text`, `csv`, `json`, `ndjson`, `zip`, `tar`, `gz`, `unsupported`
  - `helpers.ingest.parse_source(path: Path) -> Tuple[List[Record], List[str], List[str]]` — records, skipped messages, errors
  - `helpers.ingest.ingest_file(source_path: Path, *, store_dir: Path, compressor: StoreCompressor, metadata: Optional[dict] = None, delete_source: bool = True) -> List[IngestResult]` — one result per produced store file (an archive produces one per member)

- [ ] **Step 1: Write the failing ingest tests**

Add to `scripts/selftest_store.py`:

```python
import json  # noqa: E402

from helpers import ingest  # noqa: E402
from helpers.compression import StoreCompressor  # noqa: E402


def _ingest(path, store_dir, delete_source=True):
    return ingest.ingest_file(
        path,
        store_dir=store_dir,
        compressor=StoreCompressor("zst", 3),
        metadata={},
        delete_source=delete_source,
    )


def test_ingest_text():
    src = WORKSPACE / "combo.txt"
    src.write_text("alice:secret\na@example.com:secret2\nhello world\n", encoding="utf-8")
    store = WORKSPACE / "store"
    results = _ingest(src, store)
    check("ingest produced one store file", len(results) == 1)
    result = results[0]
    check("ingest counted three records", result.records == 3)
    check("ingest counted combo type", result.types.get("combo") == 2)
    check("ingest counted raw type", result.types.get("raw") == 1)
    check("ingest wrote the store file", Path(result.store_path).exists())
    check("ingest wrote the sidecar", Path(result.meta_path).exists())
    check("ingest deleted the raw", not src.exists())
    lines = Path(result.store_path).read_bytes()
    check("store file is zstd", lines[:2] == b"\x28\xb5")
    meta = json.loads(Path(result.meta_path).read_text(encoding="utf-8"))
    check("sidecar has the record count", meta["records"] == 3)
    check("sidecar has the schema", meta["schema"] == "ulphunter.ndjson.v1")


def test_ingest_keeps_raw_on_failure():
    src = WORKSPACE / "broken.txt"
    src.write_bytes(b"\x00\x01\x02\x03binary")
    store = WORKSPACE / "store2"
    results = _ingest(src, store)
    check("binary ingest reports an error", bool(results[0].errors))
    check("binary ingest keeps the raw", src.exists())
    check("binary ingest wrote no store", not list(store.glob("*.ndjson.zst")))


def test_ingest_empty_source():
    src = WORKSPACE / "empty.txt"
    src.write_text("", encoding="utf-8")
    store = WORKSPACE / "store3"
    results = _ingest(src, store)
    check("empty ingest reports an error", bool(results[0].errors))
    check("empty ingest keeps the raw", src.exists())


def test_ingest_csv():
    src = WORKSPACE / "creds.csv"
    src.write_text("user,pass,email\nalice,secret,a@example.com\n", encoding="utf-8")
    results = _ingest(src, WORKSPACE / "store4")
    check("csv ingest counted a record", results[0].records == 1)
    check("csv ingest kept the user", results[0].types.get("combo") == 1)


def test_ingest_json_array():
    src = WORKSPACE / "creds.json"
    src.write_text(json.dumps([{"username": "alice", "password": "secret"}]), encoding="utf-8")
    results = _ingest(src, WORKSPACE / "store5")
    check("json ingest counted a record", results[0].records == 1)


def test_ingest_zip_members():
    import zipfile

    src = WORKSPACE / "bundle.zip"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("one.txt", "alice:secret\n")
        zf.writestr("two.txt", "bob:secret2\n")
        zf.writestr("image.png", b"\x89PNG\r\n")
    results = _ingest(src, WORKSPACE / "store6")
    check("zip produced one store per text member", len(results) == 2)
    check("zip skipped the binary member", all("image.png" in r.skipped[0] or not r.skipped for r in results))
    check("zip deleted the archive", not src.exists())


def test_ingest_rejects_zip_slip():
    import zipfile

    src = WORKSPACE / "evil.zip"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("../escape.txt", "alice:secret\n")
    results = _ingest(src, WORKSPACE / "store7")
    check("zip slip rejected", bool(results[0].skipped) or bool(results[0].errors))
    check("zip slip wrote nothing outside", not (WORKSPACE / "escape.txt").exists())
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_store.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'helpers.ingest'`

- [ ] **Step 3: Implement `helpers/ingest.py`**

- `detect_source_type(path)` by extension first (`.zip` → `zip`, `.tar`/`.tar.gz`/`.tgz` → `tar`, `.gz` → `gz`, `.csv` → `csv`, `.json` → `json`, `.ndjson`/`.jsonl` → `ndjson`, `.txt`/`.log`/`.lst`/`.dat`/`.xml`/`.yaml`/`.yml`/`.sql`/`.ini`/`.conf`/`.cfg` → `text`), then by content: a file that starts with `{` or `[` is `json`/`ndjson`, a file with NUL bytes is `unsupported`.
- `parse_source(path)`:
  - `text` → one record per non-empty line via `records.parse_line`.
  - `ndjson` → one record per line via `records.parse_line`.
  - `json` → `json.loads` the whole file: a list → one record per element (dict → mapped fields, str → classified); a dict → one record, or the first array-valued key is treated as the record list.
  - `csv` → sniff the delimiter among `,`, `;`, `|`, tab; detect a header row by the known column names (`user`, `username`, `login`, `account`, `email`, `mail`, `pass`, `password`, `pwd`, `secret`, `url`, `link`, `domain`, `host`, `phone`, `mobile`); without a header treat each row as `user,password`.
  - `zip` → `zipfile.ZipFile`; `tar` → `tarfile.open`; only regular files, only text-ish members, reject any member whose resolved path escapes the archive root, cap the member count (`200`) and the total member bytes (`256 MB`).
  - `gz` → decompress with `gzip` and re-detect the inner type.
  - `unsupported` → return an error `"unsupported source type: <ext>"` and no records.
  - A binary payload (NUL bytes) or a decode failure → an error entry `"unreadable source: <reason>"` and no records.
- `ingest_file(source_path, *, store_dir, compressor, metadata=None, delete_source=True)`:
  1. Parse the source into records plus skipped/errors.
  2. If there are no records → return one `IngestResult` carrying the errors and **no** store path; keep the raw file.
  3. Write the NDJSON to `downloads/staging/<slug>.ndjson` (create the staging directory), one `records.to_ndjson_line(record)` per line.
  4. Compress it into `downloads/staging/<slug>.ndjson.<ext>` with `compressor.compress_file`.
  5. Move it into `store_dir` as `<slug>.ndjson.<ext>` with `os.replace()` (atomic); on a name collision append `__<8 hex chars of sha1(content)>`.
  6. Write the sidecar `<slug>.meta.json` next to it with the keys from the spec: `source_name`, `source_type`, `source_size`, `stored_size`, `records`, `types`, `group`, `group_id`, `ingested_at` (UTC ISO-8601), `compressor`, `level`, `schema` (from `config.STORE_SCHEMA`, default `ulphunter.ndjson.v1`).
  7. Only when the store file **and** the sidecar exist: delete the raw source (when `delete_source=True`) and the staging NDJSON; otherwise keep both and report the error.
  8. For an archive, repeat steps 3–7 per member, producing one `IngestResult` per member; the slug is `<archive>__<member>`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_store.py`
Expected: PASS — every ingest check reports `[OK]`

- [ ] **Step 5: Commit**

```bash
git add helpers/ingest.py scripts/selftest_store.py
git commit -m "Add NDJSON ingest pipeline with raw-file deletion after success"
```

---

### Task 4: Search the compressed store

**Files:**
- Modify: `helpers/func.py`
- Modify: `utils/engine.py`
- Modify: `scripts/selftest_store.py`

**Interfaces:**
- Consumes: `helpers.records` (Task 1), `helpers.compression` (Task 2), `helpers.ingest` (Task 3).
- Produces:
  - `utils.engine.DATA_PATTERNS: Tuple[str, ...]` = `("*.ndjson.zst", "*.ndjson.br", "*.ndjson.gz", "*.ndjson", "*.txt")`
  - `utils.engine.collect_datastore_paths(caller_file: str) -> List[str]` — now returns every existing file matching `DATA_PATTERNS` in the datastore directory (sorted), not only `*.txt`
  - `helpers.func.run_ulp_search(keyword, caller_file) -> Tuple[List[str], int, float]` — unchanged signature; the returned lines are ULP projections
  - `helpers.func.run_extract_on_datastore(keyword, fmt, caller_file) -> Tuple[List[str], int, float]` — unchanged signature
  - `helpers.func.run_combo_search(keyword, caller_file) -> Tuple[List[str], int, float]` — unchanged signature

- [ ] **Step 1: Write the failing search tests**

Add to `scripts/selftest_store.py`:

```python
import shutil as _shutil  # noqa: E402

from helpers import func as helpers_func  # noqa: E402
from utils import engine  # noqa: E402


def test_search_inside_compressed_store():
    if not _shutil.which("rg"):
        skip("compressed search", "ripgrep is not available")
        return
    src = WORKSPACE / "store_src.txt"
    src.write_text("alice:secret\nbob:secret2\n", encoding="utf-8")
    store = WORKSPACE / "search_store"
    store.mkdir(exist_ok=True)
    _ingest(src, store)
    paths = engine.collect_datastore_paths(str(ROOT / "modules" / "ulp.py"))
    check("datastore paths include the store", any(p.endswith(".ndjson.zst") for p in paths))
    lines, removed, elapsed = helpers_func.run_ulp_search("alice", str(ROOT / "modules" / "ulp.py"))
    check("search found the compressed record", any("alice" in ln for ln in lines))
    check("search returned no raw expansion", not list(store.glob("*.ndjson")))
    check("search timing is sane", elapsed < 5000)


def test_search_ignores_record_type_key():
    if not _shutil.which("rg"):
        skip("keyword check", "ripgrep is not available")
        return
    src = WORKSPACE / "types_src.txt"
    src.write_text("alice:secret\nbob:secret2\n", encoding="utf-8")
    store = WORKSPACE / "types_store"
    store.mkdir(exist_ok=True)
    _ingest(src, store)
    lines, _, _ = helpers_func.run_ulp_search("combo", str(ROOT / "modules" / "ulp.py"))
    check("type key is not a keyword hit", not any("alice" in ln or "bob" in ln for ln in lines))


def test_legacy_txt_still_searchable():
    if not _shutil.which("rg"):
        skip("legacy search", "ripgrep is not available")
        return
    data_dir = ROOT / "data"
    fixture = data_dir / "_selftest_legacy.txt"
    fixture.write_text("legacy:secret\n", encoding="utf-8")
    try:
        lines, _, _ = helpers_func.run_ulp_search("legacy", str(ROOT / "modules" / "ulp.py"))
        check("legacy txt still searchable", any("legacy" in ln for ln in lines))
    finally:
        fixture.unlink(missing_ok=True)


def test_extract_and_combo_over_ndjson():
    if not _shutil.which("rg"):
        skip("projections", "ripgrep is not available")
        return
    src = WORKSPACE / "proj_src.txt"
    src.write_text("alice:secret\na@example.com:secret2\nsite.com:alice:secret3\n", encoding="utf-8")
    store = WORKSPACE / "proj_store"
    store.mkdir(exist_ok=True)
    _ingest(src, store)
    caller = str(ROOT / "modules" / "ulp.py")
    mails, _, _ = helpers_func.run_extract_on_datastore("a@example.com", "mailpass", caller)
    check("mailpass from ndjson", any("a@example.com:secret2" in ln for ln in mails))
    combos, _, _ = helpers_func.run_combo_search("alice", caller)
    check("combo from ndjson", any(ln.startswith("alice:") for ln in combos))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_store.py`
Expected: FAIL — the compressed record is not found (`datastore paths include the store` fails, because `collect_datastore_paths` still returns only `*.txt`)

- [ ] **Step 3: Extend `utils/engine.py`**

- Add `DATA_PATTERNS = ("*.ndjson.zst", "*.ndjson.br", "*.ndjson.gz", "*.ndjson", "*.txt")`.
- Rewrite `collect_datastore_paths(caller_file)` to return every existing file in the datastore directory matching `DATA_PATTERNS`, sorted by name. The datastore directory stays `Path(caller_file).resolve().parent.parent / "data"`.

- [ ] **Step 4: Extend `helpers/func.py`**

- Add `-z` to every ripgrep invocation in `run_ulp_search`, `run_extract_on_datastore` and `run_combo_search`.
- Replace the credential regex pre-filters in `run_extract_on_datastore` with the uniform `--fixed-strings keyword` pre-filter (the ripgrep regexes cannot match JSON text; stage 2 does the extraction).
- After ripgrep returns the candidate lines:
  1. `record = records.parse_line(line)`; skip `None`.
  2. Keep the line only when `records.matches_keyword(record, keyword)` is true — for a raw record this is the substring check against the original line, so legacy behaviour is unchanged.
  3. Drop the record when `records.is_blocked(record)` is true (for a raw record use the existing `_is_blocked_ulp_line`).
  4. Project the record: `records.project(record, fmt)` for the extraction and combo pipelines; for `/ulp` use the `ulp` projection and fall back to the legacy `_reformat_ulp_line` for raw records.
  5. Drop `None` projections and empty lines.
- Keep the existing de-duplication, the blacklist (`is_record_blacklisted`) and the statistics (`duplicates_removed`) behaviour.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_store.py`
Expected: PASS — the search, projection and legacy checks report `[OK]` (on a machine without `rg` they report `[SKIP]`)

- [ ] **Step 6: Run the whole suite**

Run: `python -X utf8 scripts/healthcheck.py` and `python -X utf8 scripts/selftest_handlers.py`
Expected: healthcheck "all checks passed"; handler self-test `41/41 checks passed`

- [ ] **Step 7: Commit**

```bash
git add helpers/func.py utils/engine.py scripts/selftest_store.py
git commit -m "Search the compressed NDJSON store in place with rg -z"
```

---

### Task 5: Convert uploads and replied files, list the store, add /compact

**Files:**
- Modify: `modules/add.py`
- Modify: `modules/extract.py`
- Modify: `modules/clean.py`
- Create: `modules/compact.py`
- Modify: `scripts/selftest_handlers.py`

**Interfaces:**
- Consumes: `helpers.ingest.ingest_file` (Task 3), `helpers.compression.build_compressor` (Task 2).
- Produces:
  - `modules/compact.compact_pattern` — the compiled `/compact` command pattern
  - `modules/compact.compact_handler(event, bot)` — the `/compact` handler
  - `modules/clean._data_files() -> List[Path]` — now returns every store file (`*.ndjson.*` **and** legacy `*.txt`)
  - `modules/add.add_file_receiver` — now stages, converts and deletes the raw upload
  - `modules/extract.extract_command_handler` — the replied-file branch now converts the file before extracting

- [ ] **Step 1: Write the failing handler tests**

Add to `scripts/selftest_handlers.py`:

```python
async def test_add_converts_upload(fake):
    from modules import add as add_module  # already imported at module level

    fake.actions.clear()
    event = FakeEvent(OWNER, "/add 1")
    await call_handler(add_module.add_command_handler, event)
    doc = FakeEvent(OWNER, document=FakeFile("upload_probe.txt", "alice:secret\n"))
    await call_handler(add_module.add_file_receiver, doc)
    store = list((ROOT / "data").glob("upload_probe*.ndjson.zst"))
    check("/add stores a compressed ndjson file", bool(store), store)
    if store:
        check("/add deletes the raw upload",
              not list((ROOT / "downloads" / "staging").glob("upload_probe*")))
        check("/add writes a sidecar",
              bool(list((ROOT / "data").glob("upload_probe*.meta.json"))))


async def test_compact_converts_legacy(fake):
    from modules import compact as compact_module

    legacy = ROOT / "data" / "_selftest_legacy_compact.txt"
    legacy.write_text("legacy:secret\n", encoding="utf-8")
    fake.actions.clear()
    event = FakeEvent(OWNER, "/compact")
    await call_handler(compact_module.compact_handler, event)
    check("/compact converted the legacy file", bool(list((ROOT / "data").glob("_selftest_legacy_compact*.ndjson.zst"))))
    check("/compact deleted the legacy file", not legacy.exists())


async def test_compact_blocks_non_owner(fake):
    from modules import compact as compact_module

    fake.actions.clear()
    stranger = FakeEvent(STRANGER, "/compact", sender_id=STRANGER)
    await call_handler(compact_module.compact_handler, stranger)
    check("/compact blocks strangers", not fake.actions)


async def test_files_lists_compressed_store(fake):
    from modules import clean as clean_module

    fake.actions.clear()
    files_event = FakeEvent(OWNER, "/files")
    await call_handler(clean_module.files_handler, files_event)
    body = fake.body()
    check("/files mentions the ndjson store", "Ndjson" in body or "ndjson" in body, body[:120])


async def test_extract_reply_converts_and_cleans(fake):
    from modules import extract as extract_module

    reply = FakeEvent(OWNER, document=FakeFile("reply_probe.txt", "john.doe@gmail.com:secret9\n"))
    event = FakeEvent(OWNER, "/extract", reply=reply)
    await call_handler(extract_module.extract_command_handler, event)
    cb = FakeCallback(b"exfmt:mailpass")
    await call_handler(extract_module.extract_format_callback, cb)
    check("/extract reply keeps the email", any("john.doe@gmail.com" in (f.get("content") or "") for f in fake.files))
    check("/extract reply deleted the staged raw",
          not list((ROOT / "downloads" / "staging").glob("reply_probe*")))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -X utf8 scripts/selftest_handlers.py`
Expected: FAIL — `/add stores a compressed ndjson file` fails (the upload is still written as a raw `.txt` into `data/`) and the `/compact` import fails

- [ ] **Step 3: Convert uploads in `modules/add.py`**

- Accept uploads whose extension is `.txt` **or** one of the archive/data extensions listed in `config.DOWNLOAD_EXTENSIONS` (falling back to a built-in default list when the setting is absent).
- Download each document into `downloads/staging/<sanitised name>` instead of `data/`.
- Call `helpers.ingest.ingest_file(...)` with `store_dir=data/`, `compressor=helpers.compression.build_compressor()` and `metadata={"source_name": <original name>}`.
- Report the outcome per file: the record count and the raw→compressed size, or the error.
- Keep the raw file when the conversion fails, and say where it was kept.
- Remove the old counter loop that renamed files with `_1`, `_2` suffixes — the ingest pipeline owns collision naming now.

- [ ] **Step 4: Make `/files` and `/clean` store-aware in `modules/clean.py`**

- `_data_files()` returns every file matching `*.ndjson.*` and legacy `*.txt` in `data/`.
- `_page_text()` shows the compressed size and, when a sidecar exists, the record count: `**1. Combo Dump** — `12.4 KB` — `20000 records``.
- The `/clean` statistics count every store file, and the "Clean Up DB" action deletes store files **and** their sidecars.

- [ ] **Step 5: Convert replied files in `modules/extract.py`**

The replied-document branch downloads the document into `downloads/staging/` today. Change it to:

- Stage the reply in `downloads/staging/` and convert it with `helpers.ingest.ingest_file(..., store_dir=<a temporary directory>, delete_source=True)` — the replied file is **not** added to `data/` (that behaviour is unchanged), it is only converted so the extraction runs over typed records.
- The extraction then reads the converted records instead of the raw lines, so `mailpass` comes from the `m` field.
- The staged raw file is deleted by the ingest pipeline; the temporary store file is deleted when the extraction finishes.
- A conversion failure falls back to the current raw-line behaviour and reports the reason.

- [ ] **Step 6: Add `/compact` in `modules/compact.py`**

- Pattern: `^[{prefixes}]compact$`, owner/admin only, private chat only.
- For every legacy `data/*.txt`: ingest it with `helpers.ingest.ingest_file(..., delete_source=True)`, then report a summary: files converted, records written, bytes before → bytes after.
- A failure keeps the raw file and is listed in the summary.

- [ ] **Step 7: Run the tests to verify they pass**

Run: `python -X utf8 scripts/selftest_handlers.py`
Expected: PASS — the new checks report `[OK]` and the total is now `47/47 checks passed`

- [ ] **Step 8: Commit**

```bash
git add modules/add.py modules/extract.py modules/clean.py modules/compact.py scripts/selftest_handlers.py
git commit -m "Convert uploads and replies to the NDJSON store, list it in /files, add /compact"
```

---

### Task 6: Configuration, health checks and documentation

**Files:**
- Modify: `config.py`, `config.example.py`
- Modify: `scripts/healthcheck.py`
- Modify: `README.md`, `AGENTS.md`, `audit-summary.md`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `config.STORE_FORMAT` — env `STORE_FORMAT`, default `"zst"`
  - `config.STORE_COMPRESSION_LEVEL` — env `STORE_COMPRESSION_LEVEL`, default `3`
  - `config.STORE_SCHEMA` — env `STORE_SCHEMA`, default `"ulphunter.ndjson.v1"`

- [ ] **Step 1: Add the settings to `config.py` and `config.example.py`**

```python
# ---------------------------------------------------------------------------
# Store format
# ---------------------------------------------------------------------------
# "zst" (zstd, default) | "br" (brotli) | "gz" (gzip)
STORE_FORMAT = _env("STORE_FORMAT", "zst").strip().lower()
STORE_COMPRESSION_LEVEL = _env_int("STORE_COMPRESSION_LEVEL", 3)
STORE_SCHEMA = _env("STORE_SCHEMA", "ulphunter.ndjson.v1")
```

`config.example.py` gets the same three lines with empty/placeholder values, following its existing style.

- [ ] **Step 2: Add the health checks**

In `scripts/healthcheck.py` add:

| Check | Expectation |
|---|---|
| `store format supported` | `config.STORE_FORMAT` ∈ `("zst", "br", "gz")` |
| `compressor available` | the backend module for the format imports (`zstandard` / `brotli` / stdlib `gzip`) |
| `record round trip` | a record survives `to_ndjson_line` → `parse_line` |
| `ingest writes a store file` | a fixture is converted, the `.ndjson.<ext>` and the sidecar exist, **the raw is gone** |
| `rg searches the store format` | a compressed fixture is found by `rg -z`; **SKIP** when no external decoder is available (Windows ripgrep 16) |

- [ ] **Step 3: Run the health check**

Run: `python -X utf8 scripts/healthcheck.py`
Expected: "all checks passed" (with the `rg searches the store format` check reporting `[SKIP]` on Windows when no decoder is installed)

- [ ] **Step 4: Update the documentation**

- `README.md`: document the store format, the `/add` behaviour change (uploads are converted and the raw deleted), the `/compact` command, and the new `STORE_*` settings in the configuration table. Correct the "no hard dependencies" claim — `zstandard` is now required.
- `AGENTS.md`: add `/compact` to the command table, describe the store layout (`data/*.ndjson.zst` + `.meta.json`), the ingest path and the `rg -z` search rule.
- `audit-summary.md`: add a row for the NDJSON store (conversion, zstd, in-place search, raw deletion).

- [ ] **Step 5: Run everything**

Run: `python -X utf8 scripts/healthcheck.py`, `python -X utf8 scripts/selftest_store.py`, `python -X utf8 scripts/selftest_handlers.py`
Expected: all three exit 0

- [ ] **Step 6: Commit**

```bash
git add config.py config.example.py scripts/healthcheck.py README.md AGENTS.md audit-summary.md
git commit -m "Wire the store settings into config, health check and docs"
```

---

## Deployment (after Task 6)

```bash
# on the VPS
cd ~/ULPHunter
.venv/bin/pip install zstandard
# deploy the changed files, then
pkill -f '[m]ain[.]py'
(setsid nohup .venv/bin/python main.py > bot.log 2>&1 < /dev/null &)
.venv/bin/python scripts/healthcheck.py
.venv/bin/python scripts/selftest_store.py
```

Verify that ripgrep decodes zstd on the VPS (it must — rg 14.1.1 has zstd built in):

```bash
cd ~/ULPHunter && printf '{"t":"combo","u":"alice","p":"secret"}\n' > /tmp/t.ndjson \
  && .venv/bin/python -c "import zstandard,pathlib; pathlib.Path('/tmp/t.ndjson.zst').write_bytes(zstandard.ZstdCompressor().compress(pathlib.Path('/tmp/t.ndjson').read_bytes()))" \
  && rg -z alice /tmp/t.ndjson.zst && rm -f /tmp/t.ndjson /tmp/t.ndjson.zst
```

Expected: the record is printed (proving `rg -z` works with zstd on the server).

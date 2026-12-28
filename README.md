# Exchange Calendar Registry

**A versioned, schema-validated registry of trading calendars for 74 exchanges across 6 continents, with the evidence for each calendar kept next to it: a fetcher status per exchange, a confidence level per exchange-year, and a divergence report against two reference libraries.**

One JSON file per exchange is the source of truth. Everything else — `calendar.json`, SQL, CSV, TSV, Parquet, four language wrappers — is regenerated from it and re-checked on every push. The registry does not claim all 74 calendars are verified. It says which ones an independent reference covers, which it does not, and how many disagreements remain.

[![Validate](https://github.com/slimissa/exchange-calendar/actions/workflows/validate.yml/badge.svg)](https://github.com/slimissa/exchange-calendar/actions/workflows/validate.yml)
[![Update](https://github.com/slimissa/exchange-calendar/actions/workflows/update-exchange.yml/badge.svg)](https://github.com/slimissa/exchange-calendar/actions/workflows/update-exchange.yml)
[![Divergence](https://github.com/slimissa/exchange-calendar/actions/workflows/divergence.yml/badge.svg)](https://github.com/slimissa/exchange-calendar/actions/workflows/divergence.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Schema Version](https://img.shields.io/badge/schema-2.3.3-green.svg)](./schema.json)
[![Registry Version](https://img.shields.io/badge/registry-2.44.2-orange.svg)](./CHANGELOG.md)
[![Tests](https://img.shields.io/badge/tests-5625-green.svg)](./tests/)
[![Exchanges](https://img.shields.io/badge/exchanges-74-blue.svg)](./exchanges/)
[![Fetchers](https://img.shields.io/badge/fetchers-41_CI--verified-green.svg)](./.github/workflows/live-fetcher-check.yml)
[![Blocked](https://img.shields.io/badge/blocked-30-lightgrey.svg)](./BLOCKED.md)

---

## Contents

1. [At a glance](#1-at-a-glance)
2. [Why this exists](#2-why-this-exists)
3. [Where to start](#3-where-to-start)
4. [Quick start](#4-quick-start)
5. [The data model: five layers](#5-the-data-model-five-layers)
6. [The registry file](#6-the-registry-file)
7. [The coverage boundary](#7-the-coverage-boundary)
8. [Sessions and holidays](#8-sessions-and-holidays)
9. [Flat exports: SQL, CSV, TSV, Parquet](#9-flat-exports-sql-csv-tsv-parquet)
10. [The Tier 3 execution gate](#10-the-tier-3-execution-gate)
11. [Divergence testing](#11-divergence-testing)
12. [Worked example: a year of one exchange](#12-worked-example-a-year-of-one-exchange)
13. [Examples](#13-examples)
14. [Command-line interface](#14-command-line-interface)
15. [Language wrappers](#15-language-wrappers)
16. [Validation](#16-validation)
17. [Continuous integration](#17-continuous-integration)
18. [Release pipeline](#18-release-pipeline)
19. [Versioning](#19-versioning)
20. [Project structure](#20-project-structure)
21. [Documentation index](#21-documentation-index)
22. [Contributing](#22-contributing)
23. [Known limitations](#23-known-limitations)
24. [Consumed by](#24-consumed-by)
25. [What's next](#25-whats-next)

Every number below comes from a one-line command in the audit that accompanies this README (`audit-readme.sh`, output in `SPEC.md`). If a number here disagrees with the tree, the tree wins; `tools/check_doc_facts.py` checks the counts it can.

---

## 1. At a glance

| | |
|---|---|
| **Exchanges** | 74, across 6 continents, one JSON file each in [`exchanges/`](./exchanges) |
| **Fetcher status** (`fetcher_status`) | 42 `implemented`, 3 `ci_unreachable`, 3 `blocked`, 26 `none`. 48 have a registered fetcher; 29 are listed in [`BLOCKED.md`](./BLOCKED.md) (the 26 with no fetcher plus the 3 `blocked`). |
| **Independent reference** | 50 exchanges are compared against at least one reference library; 24 have none ([`docs/DIVERGENCE.md`](./docs/DIVERGENCE.md)) |
| **The reference is thinner than it looks** | `pandas_market_calendars` serves 46 of the exchanges both libraries cover straight from `exchange_calendars`. For those, "two references" is one reference counted twice. |
| **Verification class as a field** | The field is `verification.class` (schema 2.2.0); see [`docs/VERIFICATION_CONTRACT.md`](./docs/VERIFICATION_CONTRACT.md) for the class definitions. The 50 / 24 split is a separate reading of the divergence report; [Section 7](#7-the-coverage-boundary) says how |
| **Per-year confidence** | 564 exchange-year rows: 560 `medium` (source `manual`), 4 `high` (source `fetcher`: XBUD, XDFM, XIST, XWBO for 2026) |
| **Divergence** | At v2.43.0 ([`docs/DIVERGENCE.md`](./docs/DIVERGENCE.md), regenerated weekly): 73,724 trading days compared, 2024-2029; all available sources agree on 73,440 (99.6%). 284 disagreeing days remain: 184 triaged `unpublished`, 80 library error, 1 convention difference, and 19 held by the exchange's `contradicted_by` (XNSE 2024-11-01; 18 XSHG days of 2027). Unclassified: 0. |
| **What 99.6% is not** | Agreement with a library is not agreement with the exchange. 184 of the 284 are triaged `unpublished` (one in 2025, the rest in 2027-2029): the exchange has not published that year, and the registry value there rests on a rule or a precedent, not on a notice. The verdict is about the year, not the entry flag `predicted` ([ADR 0016](./docs/decisions/0016-predicted-entries.md) R1). |
| **Registry errors found by the comparison** | 411 dates across 41 exchanges, recorded in `docs/divergence_triage.json` as `registry_error`, all fixed |
| **Coverage window** | `generation_range` ends 2029-12-31; it starts in 2010 or earlier for 50 exchanges (XASX, XHKG, XLON, XNAS, XNYS from 1990; XTKS from 1997), in 2021 for XSAU and in 2025 for 23 ([Known limitations](#23-known-limitations)) |
| **Sessions in the data** | 74 `regular`, 30 `pre_market`, 29 `post_market`, 22 `auction`, 11 `lunch_break` |
| **Flat exports** | 29 files: 4 SQL (one per dialect, all five tables in each), 20 CSV/TSV (5 tables × 4 dialects), 5 Parquet (one per table) |
| **Wrappers** | 4: Python, JavaScript, Go, Rust. One shared fixture of 24 queries. |
| **Tests** | 5,625 in the root suite (includes the 95 Python wrapper tests); JavaScript 100 more; Go 86 and Rust 83 declarations, counted statically |
| **Release gate** | 18 local checks in `scripts/release.sh`, plus 3 static preflight checks |
| **Version** | 2.23.13 (schema 2.3.3) |
| **Sources** | Many: each exchange's own publication, one primary per exchange. This is a many-source registry, not a one-source registry like the ISO family. |
| **Runtime dependencies** | None. The JSON is the contract. Tool time: `jsonschema`, `pyarrow`, `sqlglot`, and the fetchers' own libraries. |
| **License** | Apache 2.0 |

The row to read twice is the third and fourth: **50 of 74 have an independent reference and 24 do not.** Of those 24, nine have a working CI fetcher against the exchange's own page, two have a fetcher that cannot run in CI, and thirteen have no fetcher at all. [Section 7](#7-the-coverage-boundary) has the table.

---

## 2. Why this exists

Every trading system, quant library and fintech app keeps its own exchange holiday list. They go out of date, they disagree, and some include national holidays the exchange does not observe. This registry is one versioned, schema-validated file set that any tool can depend on.

**Time is the join dimension.** Every fact table needs a trading calendar and none should own it. A fact table that carries only `(mic, date)` inherits from this registry whether the exchange was open, whether the session closed early, and how much evidence stands behind that answer, instead of copying holiday lists into every project.

**Correctness has a boundary, and the registry draws it.** A calendar is a claim, and most of what a calendar claims about is the future. The registry does not say "all 74 exchanges are verified". It says:

- For **50 of 74** exchanges an external reference library has the calendar, and the comparison for 2024-2029 is public in `docs/DIVERGENCE.md`. At v2.43.0, 28 of those 50 show no disagreement. The other 22 show 284 disagreeing days, each covered by a triage verdict or by a `contradicted_by` entry.
- For **24 of 74** no reference library knows the exchange. There the only checks are the exchange's own published pages (via a fetcher, for nine of them) or manual curation (for the rest).
- A reference library is not the exchange. The report says so itself: a disagreement does not say which side is right, and nothing in it has been checked against the exchange's calendar unless the triage entry says so.

A consumer who reads the registry should be able to see that boundary, not discover it later. The data carries `fetcher_status` per exchange and `confidence` per exchange-year; the divergence report carries the rest.

---

## 3. Where to start

| If you are... | Start with |
|---------------|------------|
| A programmer who wants a library | [Language wrappers](#15-language-wrappers) |
| A database engineer | [`exchange_calendar.postgresql.sql`](./exchange_calendar.postgresql.sql) and the other dialects; see [Flat exports](#9-flat-exports-sql-csv-tsv-parquet) |
| An analyst in Excel, Sheets, pandas or DuckDB | The CSV or Parquet files; see [Flat exports](#9-flat-exports-sql-csv-tsv-parquet) |
| A shell user | There is no `exchange-calendar` command; see [Command-line interface](#14-command-line-interface) for what exists |
| Asking "what does the registry know, and what can it prove?" | [The coverage boundary](#7-the-coverage-boundary), [`docs/DIVERGENCE.md`](./docs/DIVERGENCE.md) and [Known limitations](#23-known-limitations) |
| Asking "was XNYS open on 2030-01-01?" | It cannot say: `generation_range` ends 2029-12-31. See [The coverage boundary](#7-the-coverage-boundary) |
| Evaluating whether to trust a date | [`docs/DIVERGENCE.md`](./docs/DIVERGENCE.md), [`docs/FETCHERS.md`](./docs/FETCHERS.md), [`BLOCKED.md`](./BLOCKED.md) |
| Adding or fixing an exchange | [`CONTRIBUTING.md`](./CONTRIBUTING.md) and [`docs/contributing_exchange.md`](./docs/contributing_exchange.md) |
| Joining to MICs or country codes | [Consumed by](#24-consumed-by) and [`docs/CONSUMERS.md`](./docs/CONSUMERS.md) |
| Building a registry with the same release discipline | [`RELEASE_PATTERN.md`](./RELEASE_PATTERN.md) |

---

## 4. Quick start

Nothing is published to PyPI, npm, crates.io or a Go proxy: `.github/workflows/publish.yml.disabled` is disabled. Every path starts from a clone.

```bash
git clone https://github.com/slimissa/exchange-calendar.git
cd exchange-calendar
pip install -r requirements.txt
python3 tools/validate.py          # validate exchanges/*.json against schema.json
python3 tools/build.py             # rebuild calendar.json
```

### Python (3.8+ wrapper, no dependencies)

```bash
pip install ./wrappers/python
```

```python
from exchange_calendar import CalendarRegistry

reg = CalendarRegistry()                       # bundled calendar.json
xnys = reg.get("XNYS")

print(xnys.is_holiday("2026-07-03"))           # True  (Independence Day, observed)
print(xnys.early_close_time("2026-11-27"))     # 13:00
print(xnys.next_trading_day("2026-07-02"))     # 2026-07-06
print(reg.confidence("XNYS", 2026))            # {'last_verified': None, 'level': 'medium', 'source': 'manual'}
print(reg.confidence("XNYS", 2028)["note"])    # predicted
```

`confidence(mic, year)` is the verification signal the wrappers expose: a level, a source, a `last_verified` date and, for future years, a `note` of `predicted`. The field is `verification.class` (schema 2.2.0); see [`docs/VERIFICATION_CONTRACT.md`](./docs/VERIFICATION_CONTRACT.md) for the class definitions. Every wrapper returns it through `verification(mic)`. **No wrapper exposes the 50 / 24 reference split or the divergence verdict**, because neither is a field in the data ([Section 7](#7-the-coverage-boundary)).

### JavaScript (Node)

```javascript
const { CalendarRegistry } = require('./wrappers/javascript');
const reg = new CalendarRegistry();
const xlon = reg.get('XLON');
console.log(xlon.isOpen('2025-12-24', '12:00'));   // true  (before the 12:30 close)
console.log(reg.confidence('XLON', 2026));
```

### Rust (edition 2021)

```toml
[dependencies]
exchange-calendar-registry = { path = "wrappers/rust" }
```

```rust
use exchange_calendar::Registry;
```

### Go (1.21+)

```go
import exchangecalendar "github.com/slimissa/exchange-calendar/wrappers/go"

registry, _ := exchangecalendar.LoadRegistry("calendar.json")
```

Each wrapper README has the full API, and the cross-language fixture pins the behaviour all four share ([Section 15](#15-language-wrappers)).

### Any SQL database

```bash
psql -f exchange_calendar.postgresql.sql              # PostgreSQL
mysql < exchange_calendar.mysql.sql                   # MySQL 8 / MariaDB
sqlite3 registry.db < exchange_calendar.sqlite.sql    # SQLite
psql -f exchange_calendar.sql                         # generic dialect
```

```sql
-- Closed days of one exchange in 2026, with the confidence recorded for that year.
SELECT e.mic, h.date, h.name, c.level, c.source
FROM exchanges e
JOIN holidays   h ON h.exchange_code = e.code
JOIN confidence c ON c.exchange_code = e.code
                 AND c.year = CAST(substr(h.date, 1, 4) AS INTEGER)
WHERE e.mic = 'XNYS' AND h.status = 'closed' AND h.date LIKE '2026-%';
```

(`CAST ... AS INTEGER` is the SQLite spelling; use the integer cast of your engine.)

### pandas

```python
import pandas as pd
h = pd.read_parquet("exchange_calendar.holidays.parquet")
c = pd.read_parquet("exchange_calendar.confidence.parquet")
print(c.groupby(["level", "source"]).size())
# level   source
# high    fetcher      4
# medium  manual     560
```

---

## 5. The data model: five layers

The registry is several files with different authority. There is no `docs/LAYERS.md` in this tree; this section is the layer model. Where a layer is not enforced by a tool, it says so.

| Layer | Name | Lives at | Committed | Authority |
|-------|------|----------|-----------|-----------|
| 0 | **Raw** | Each exchange's own publication (HTML, PDF, CSV) | No | Fetched on demand by `tools/update_from_exchange.py`; `fetcher_manifest.json` records hash and fetch date for four of them |
| 1 | **Curated** | [`exchanges/*.json`](./exchanges) | Yes | The registry. 74 files; single source of truth for everything below |
| 2 | **Bundled** | `calendar.json`, `wrappers/python/exchange_calendar/calendar.json`, `checksums.json` | Yes | Projections of Layer 1 consumed by the wrappers |
| 3 | **Derived** | 29 flat files at the repository root | Yes | Projections of `calendar.json`: 4 SQL, 20 CSV/TSV, 5 Parquet |
| 4 | **Reports** | `docs/DIVERGENCE.md`, `docs/FETCHERS.md`, `BLOCKED.md`, `docs/facts.json` | Yes | Evidence about Layer 1, not data. `DIVERGENCE.md` is generated; `FETCHERS.md` and `BLOCKED.md` are written by hand |

**Where the rule is enforced by a tool, not by convention:**

| Edge | Tool | Mode |
|------|------|------|
| Layer 0 → 1 | `tools/update_from_exchange.py` (one fetcher per exchange) | Opens a pull request; the updater calls `tools/check_removed_entries.py` to refuse silent deletions ([ADR 0008](./docs/decisions/0008-removal-guard-semantics.md)). That guard is not a separate CI or release-gate step |
| Layer 1 → 2 | `tools/build.py`, `make package` | Deterministic: sorted keys and exchanges, no timestamps. `tools/check_wrapper_snapshot.py` compares the Python wrapper's copy; `tools/generate_checksums.py` and `tools/verify_checksums.py` cover `checksums.json` |
| Layer 2 → 3 | `tools/export_sql.py`, `tools/export_csv.py`, `tools/export_parquet.py` | Each has `--check`; the Parquet check compares logical content, not bytes |
| Layer 3 consistency | `tests/test_cross_format_consistency.py` | Loads each table from SQLite, CSV and Parquet and requires identical values |
| Layer 3 execution | `tools/check_sql_dialects.py` | Runs the PostgreSQL and MySQL files on real servers ([Section 10](#10-the-tier-3-execution-gate)) |
| Layer 1 → 4 | `tools/divergence_test.py`, `tools/divergence_report.py` | Weekly workflow opens a pull request when the report changes |
| Layer 4 prose | `tools/update_facts.py --check`, `tools/check_doc_facts.py`, `tools/check_doc_links.py` | Counts in prose are compared with `docs/facts.json`; links and the 74-row table are resolved |

**Not enforced by a tool:**

- **Layer 0 is not reproducible.** Nothing in the tree stores the raw publications; the sources change, expire or sit behind a bot wall. Replaying history means checking out a tag.
- **Layer 1 → `exchanges/*.json` for 28 exchanges has no fetcher.** Their data is curated by hand against sources the notes in `BLOCKED.md` describe. No tool re-reads those sources.
- **`docs/FETCHERS.md` and `BLOCKED.md` verdicts are hand-written.** `tools/check_stale_verifications.py` flags old `Last verified` dates; nothing re-tests the verdict itself.

---

## 6. The registry file

There are two shapes, and both are committed:

- [`exchanges/<MIC>.json`](./exchanges) — 74 files, one per exchange. The source of truth.
- [`calendar.json`](./calendar.json) — one file built from them: `{"exchanges": [...], "meta": {"exchange_count": 74, "version": "2.23.13"}}`. The wrappers and the flat exports read this file, not the 74.

### An exchange file

`exchanges/XNYS.json`, with the 315 `Historical Holiday` entries and the per-year `confidence` rows elided:

```json
{
  "code": "XNYS",
  "mic": "XNYS",
  "name": "New York Stock Exchange",
  "country": "United States of America",
  "country_code": "US",
  "timezone": "America/New_York",
  "weekend_days": [5, 6],
  "generation_range": ["1990-01-01", "2029-12-31"],
  "fetcher_status": "implemented",
  "regular_hours": { "open": "09:30", "close": "16:00" },
  "extended_hours": {
    "pre_market":  { "open": "04:00", "close": "09:30" },
    "after_hours": { "open": "16:00", "close": "20:00" }
  },
  "sessions": [
    { "type": "pre_market",  "open": "04:00", "close": "09:30" },
    { "type": "regular",     "open": "09:30", "close": "16:00" },
    { "type": "post_market", "open": "16:00", "close": "20:00" }
  ],
  "holidays": {
    "explicit": [
      { "date": "1990-01-01", "name": "Historical Holiday", "status": "closed",
        "source_url": "https://github.com/gerrymanoim/exchange_calendars" }
    ],
    "recurrence_rules": [
      { "name": "New Year's Day", "rule": "fixed_with_sunday_observance",
        "month": 1, "day": 1, "effective_from": "2025-01-01", "status": "closed",
        "source_url": "https://www.nyse.com/markets/hours-calendars" }
    ]
  },
  "ad_hoc_closures": [],
  "confidence": {
    "2026": { "level": "medium", "source": "manual", "last_verified": null },
    "2027": { "level": "medium", "source": "manual", "last_verified": null, "note": "predicted" }
  }
}
```

### An unusual exchange

`exchanges/XTKS.json` has a lunch break, an hours change inside its history, and the only `regular_hours` shape that is a list:

```json
"regular_hours": [
  { "open": "09:00", "close": "15:00", "effective_from": "1997-01-01" },
  { "open": "09:00", "close": "15:30", "effective_from": "2024-11-05" }
],
"sessions": [
  { "type": "regular",     "open": "09:00", "close": "15:30" },
  { "type": "lunch_break", "open": "11:30", "close": "12:30" }
],
"generation_range": ["1997-01-01", "2029-12-31"]
```

`exchanges/XSAU.json` shows the other unusual case: a Friday-Saturday weekend (`"weekend_days": [4, 5]`) and an Islamic holiday entered from the exchange's own page, with an explicit `predicted: false` ([ADR 0016](./docs/decisions/0016-predicted-entries.md) R6): `{"date": "2027-03-09", "name": "Eid al-Fitr Holiday", "predicted": false, "source_url": "https://www.saudiexchange.sa/wps/portal/saudiexchange/about-saudi-exchange/exchange-media-centre/events", "status": "closed"}`. `exchanges/DSMD.json` (the same weekend) still has the date as a prediction, derived with no notice read (R1), so it carries the flag and the name suffix (R7): `{"date": "2027-03-09", "name": "Eid al-Fitr (predicted)", "predicted": true, "source_url": "https://www.qe.com.qa/trading-calendar", "status": "closed"}`.

### Field reference

Counts are over the 74 exchange files. No top-level field is `null` in any file.

| Field | Present in | Meaning |
|-------|-----------:|---------|
| `code`, `mic` | 74 | Exchange code and ISO 10383 MIC. Joined to the ISO 10383 snapshot by `tools/check_mic_codes.py` |
| `name`, `country`, `country_code` | 74 | `country_code` joined to the ISO 3166 snapshot; `country` must equal ISO 3166's `name` |
| `timezone` | 74 | IANA time zone |
| `weekend_days` | 74 | Weekday numbers, Monday = 0. 67 exchanges use `[5, 6]`, 7 use `[4, 5]` |
| `generation_range` | 74 | `[start, end]`: the dates the registry is willing to answer for ([Section 7](#7-the-coverage-boundary)) |
| `fetcher_status` | 74 | `implemented`, `ci_unreachable`, `blocked` or `none` |
| `regular_hours` | 74 | An object, or a list of objects with `effective_from` |
| `sessions` | 74 | List of typed intervals; see [Enums](#enums) |
| `extended_hours` | 30 | Legacy pre- and post-market block, kept beside `sessions` |
| `holidays.explicit` | 74 | Dated entries: 14,091 in all (13,127 `closed`, 957 `early_close`, 7 `delayed_open`; 310 flagged `predicted`) |
| `holidays.recurrence_rules` | 74 | 319 rules in all; see [Enums](#enums) |
| `ad_hoc_closures` | 74 | One-off closures. **Empty in all 74 files today** (0 rows) |
| `confidence` | 74 | One row per year inside `generation_range`: 564 rows in all |

### `calendar.json`

`calendar.json` carries one object per exchange, plus a `meta` object with `exchange_count` and `version`. The build step (`tools/build.py`) is a projection with one change to `holidays`: the object holds `explicit` (14,091 entries in all) and `generated` (55 in all, dates `tools/generate_dates.py` derives from recurrence rules), and `recurrence_rules` itself is not carried. The wrappers and every export read this shape.

### Coverage

| `fetcher_status` | Exchanges | Verified how |
|------------------|----------:|--------------|
| `implemented` | 41 | A fetcher reads the exchange's own page or file; `live-fetcher-check.yml` runs the stable set weekly and blocks on failure |
| `ci_unreachable` | 3 | XHKG, XNSA, XSHG: a fetcher exists but the source is not reachable from CI |
| `blocked` | 2 | XKUW, XSAU: a fetcher exists; HTTP 403 on 2026-09-17 |
| `none` | 28 | No fetcher. Documented in `BLOCKED.md` |

### Enums

**`weekend_days`**: `[5, 6]` (Saturday-Sunday) or `[4, 5]` (Friday-Saturday: DSMD, XBAH, XCAI, XDHA, XKUW, XMUS, XSAU).

**`holidays.*[].status`**: `closed` (13,127), `early_close` (957), `delayed_open` (7), counted over `holidays.explicit`.

**`sessions[].type`**: `regular`, `pre_market`, `post_market`, `auction`, `lunch_break`.

**`holidays.recurrence_rules[].rule`**: `fixed_date` (186), `easter_offset` (64), `fixed_with_weekend_adjustment` (26), `nth_weekday` (20), `fixed_with_sunday_observance` (13), `fixed_with_thursday_observance` (5), `last_weekday` (5). Rule semantics are in [`docs/recurrence_rules.md`](./docs/recurrence_rules.md).

**`confidence[year].level`**: `medium` (560) and `high` (4). **`.source`**: `manual` (560) and `fetcher` (4).

The field-level schema is [`schema.json`](./schema.json) (schema 2.3.3), documented in [`docs/exchange_schema.md`](./docs/exchange_schema.md). Design decisions are in [`docs/decisions/`](./docs/decisions).

---

## 7. The coverage boundary

This section is what the ISO registries do not need. They reproduce one source. This registry has 74.

### What exists in the data

- **`generation_range`** per exchange: the dates the registry answers for. The registry does not answer outside it.
- **`fetcher_status`** per exchange: whether a program re-reads the exchange's own publication.
- **`confidence`** per exchange-year: `medium` / `manual` for 560 rows; `high` / `fetcher` for 4 (XBUD, XDFM, XIST and XWBO for 2026). `last_verified` is `null` on the `medium` rows. Years after 2026 carry the note `predicted`.

### What does not exist in the data

Each exchange carries a derived `verification.class`, which every wrapper returns through `verification(mic)`; [`docs/VERIFICATION_CONTRACT.md`](docs/VERIFICATION_CONTRACT.md) says what each class does and does not mean. The 50 / 24 split below is a different reading: it is derived from `docs/DIVERGENCE.md` ("Exchanges with at least one reference library: 50; with none: 24") joined to `fetcher_status`, and the class is not the same split (a `ci_unreachable` exchange can have a reference library).

### The 50 and the 24

| | `implemented` | `ci_unreachable` | `blocked` | `none` | Total |
|---|---:|---:|---:|---:|---:|
| **Has a reference library** | 33 | 2 | 1 | 14 | **50** |
| **No reference library** | 9 | 1 | 2 | 12 | **24** |
| Total | 42 | 3 | 3 | 26 | 74 |

**The 24 with no reference library** (the report names them all): DSMD, XATH, XBAH, XBEY, XBRV, XBSP, XBUL, XCAI, XCAS, XCAY, XCOL, XDFM, XDHA, XGSE, XJKT, XKUW, XMAL, XMUS, XNAI, XNSA, XSHE, XSTC, XTAD, XTUN.

- **9 have a fetcher that runs in CI** against the exchange's own page: XBRV, XBSP, XCAY, XCOL, XDFM, XGSE, XMAL, XSHE, XSTC. For these the fetcher is the only independent check.
- **3 have a fetcher that cannot run in CI**: XNSA (`ci_unreachable`), XKUW and XBUL (`blocked`).
- **12 have no fetcher and no reference**: DSMD, XATH, XBAH, XBEY, XCAI, XCAS, XDHA, XJKT, XMUS, XNAI, XTAD, XTUN. Their dates rest on manual curation against the sources `BLOCKED.md` records. Nothing re-reads them.

So "24 single-source" is true in one sense (no reference library), but only 9 of the 24 have a live check against the exchange. The other 15 have none that runs.

**The 50 with a reference library** are the rest: most of Europe, the Americas, and Asia-Pacific that `exchange_calendars` covers, plus XBOM, XNSE, XSES and XSHG (covered by `pandas_market_calendars` only) and XNAS and XSGO (covered by `exchange_calendars` only). Of the 50, 30 show no disagreement for 2024-2029 and 20 do. 14 of the 50 have no fetcher, so for them the reference library is the only independent check.

### What a reference match means

Two caveats govern how far "has a reference" can be read:

1. **The two libraries are mostly one.** `pandas_market_calendars` serves 46 of the exchanges that both libraries cover from `exchange_calendars`. Only XBOM and XNSE have a PMC-native implementation. For the rest, agreement of PMC and EC is not independent confirmation.
2. **A library is not the exchange.** The 99.6% figure counts days on which every available source agrees. It says nothing about which side is right when they differ, and it says nothing when both are wrong.

A third caveat concerns the **historical backfill**. Six exchanges carry `Historical Holiday` entries copied from `exchange_calendars` (XNYS 315, XNAS 315, XLON 287, XASX 273, XTKS 441, XHKG 497). Those entries are sourced from the library itself, and `docs/DIVERGENCE.md` compares only 2024-2029, so the pre-2024 part of those files has no independent check at all in this tree.

### The limit

A consumer querying a date can read the exchange's `fetcher_status` and the year's `confidence`, and can look the exchange up in the divergence report. A date for an exchange in the 24, or for any year after 2026, has no independent confirmation that this registry can show. For 2027-2029, wherever the exchange has not published, the registry value rests on a rule or a precedent, not on a notice; at v2.43.0, 184 disagreeing days are triaged `unpublished` with a `recheck_date` for that reason (a verdict about the year, not the entry flag `predicted`).

### The 74 exchanges

One row per exchange, from `exchanges/*.json`. The icon is `fetcher_status`: ✅ `implemented`, ⚠️ `ci_unreachable`, ⛔ `blocked` or `none`. `tools/check_doc_links.py` fails CI if this table disagrees with the JSON or with `BLOCKED.md`.

The table is generated by `tools/gen_readme_table.py` (`--check` is in the release gate); the Exchange and Source cells are the only hand-written ones. **Verification** is `verification.class` from the exchange file. `reference_compared` means a reference library covers the exchange and the registry is compared with it, not that the two agree and not that the exchange's own calendar was checked. **Disagreements** is the count in the `docs/DIVERGENCE.md` Summary table for that exchange, so read the two columns together; `n/a` means no reference library covers it, which is not the same as 0.

| Exchange | MIC | Status | Source | Notes | Verification | Disagreements |
|----------|-----|:------:|--------|-------|--------------|--------------:|
| Qatar Exchange | DSMD | ⛔ | qe.com.qa | [BLOCKED.md#dsmd](BLOCKED.md#dsmd) | single_source | n/a |
| Euronext Amsterdam | XAMS | ✅ | euronext.com | [#xams](docs/FETCHERS.md#xams) | reference_compared | 0 |
| Australian Securities Exchange | XASX | ✅ | asx.com.au | [#xasx](docs/FETCHERS.md#xasx) | reference_compared | 0 |
| Athens Exchange | XATH | ⛔ | athens.euronext.com | [BLOCKED.md#xath](BLOCKED.md#xath) | single_source | n/a |
| Bahrain Bourse | XBAH | ⛔ | bahrainbourse.com | [BLOCKED.md#xbah](BLOCKED.md#xbah) | single_source | n/a |
| Bermuda Stock Exchange | XBDA | ✅ | bsx.com | [#xbda](docs/FETCHERS.md#xbda) | reference_compared | 0 |
| Beirut Stock Exchange | XBEY | ⛔ | bse.com.lb | [BLOCKED.md#xbey](BLOCKED.md#xbey) | single_source | n/a |
| Stock Exchange of Thailand | XBKK | ⛔ | set.or.th | [BLOCKED.md#xbkk](BLOCKED.md#xbkk) | reference_compared | 2 |
| Bolsa de Valores de Colombia | XBOG | ⛔ | bvc.com.co | [BLOCKED.md#xbog](BLOCKED.md#xbog) | reference_compared | 1 |
| BSE India | XBOM | ⛔ | bseindia.com | [BLOCKED.md#xbom](BLOCKED.md#xbom) | reference_compared | 35 |
| Euronext Brussels | XBRU | ✅ | euronext.com | [#xbru](docs/FETCHERS.md#xbru) | reference_compared | 0 |
| BRVM (8 UEMOA countries) | XBRV | ✅ | brvm.org | [#xbrv](docs/FETCHERS.md#xbrv) | source_verified | n/a |
| B3 (Brazil) | XBSP | ✅ | b3.com.br | [#xbsp](docs/FETCHERS.md#xbsp) | source_verified | n/a |
| Budapest Stock Exchange | XBUD | ✅ | bse.hu | [#xbud](docs/FETCHERS.md#xbud) | reference_compared | 4 |
| Bolsas y Mercados Argentinos | XBUE | ✅ | byma.com.ar | [#xbue](docs/FETCHERS.md#xbue) | reference_compared | 21 |
| Bulgarian Stock Exchange | XBUL | ⛔ | bse-sofia.bg | [#xbul](docs/FETCHERS.md#xbul), [BLOCKED.md#xbul](BLOCKED.md#xbul) | single_source | n/a |
| Egyptian Exchange | XCAI | ⛔ | egx.com.eg | [BLOCKED.md#xcai](BLOCKED.md#xcai) | single_source | n/a |
| Bourse de Casablanca | XCAS | ⛔ | casablanca-bourse.com | [BLOCKED.md#xcas](BLOCKED.md#xcas) | single_source | n/a |
| Cayman Islands Stock Exchange | XCAY | ✅ | csx.ky | [#xcay](docs/FETCHERS.md#xcay) | source_verified | n/a |
| Colombo Stock Exchange | XCOL | ✅ | cdn.cse.lk | [#xcol](docs/FETCHERS.md#xcol) | source_verified | n/a |
| Nasdaq Copenhagen | XCSE | ✅ | nasdaq.com | [#xcse](docs/FETCHERS.md#xcse) | reference_compared | 0 |
| Dubai Financial Market | XDFM | ✅ | assets.dfm.ae | [#xdfm](docs/FETCHERS.md#xdfm) | source_verified | n/a |
| Dhaka Stock Exchange | XDHA | ⛔ | dsebd.org | [BLOCKED.md#xdha](BLOCKED.md#xdha) | single_source | n/a |
| Euronext Dublin | XDUB | ✅ | euronext.com | [#xdub](docs/FETCHERS.md#xdub) | reference_compared | 0 |
| Deutsche Boerse Xetra | XETR | ✅ | cashmarket.deutsche-boerse.com | [#xetr](docs/FETCHERS.md#xetr) | reference_compared | 0 |
| Ghana Stock Exchange | XGSE | ✅ | gse.com.gh | [#xgse](docs/FETCHERS.md#xgse) | source_verified | n/a |
| Nasdaq Helsinki | XHEL | ✅ | nasdaq.com | [#xhel](docs/FETCHERS.md#xhel) | reference_compared | 0 |
| Hong Kong Exchange | XHKG | ⚠️ | hkex.com.hk | [#xhkg](docs/FETCHERS.md#xhkg), [BLOCKED.md#xhkg](BLOCKED.md#xhkg) | ci_unreachable | 3 |
| Nasdaq Iceland | XICE | ✅ | nasdaq.com | [#xice](docs/FETCHERS.md#xice) | reference_compared | 0 |
| Borsa Istanbul | XIST | ✅ | borsaistanbul.com | [#xist](docs/FETCHERS.md#xist) | reference_compared | 0 |
| Indonesia Stock Exchange | XJKT | ⛔ | idx.co.id | [BLOCKED.md#xjkt](BLOCKED.md#xjkt) | single_source | n/a |
| Johannesburg Stock Exchange | XJSE | ⛔ | jse.co.za | [BLOCKED.md#xjse](BLOCKED.md#xjse) | reference_compared | 2 |
| Pakistan Stock Exchange | XKAR | ⛔ | psx.com.pk | [BLOCKED.md#xkar](BLOCKED.md#xkar) | reference_compared | 22 |
| Bursa Malaysia | XKLS | ⛔ | bursamalaysia.com | [BLOCKED.md#xkls](BLOCKED.md#xkls) | reference_compared | 13 |
| Korea Exchange | XKRX | ⛔ | global.krx.co.kr | [BLOCKED.md#xkrx](BLOCKED.md#xkrx) | reference_compared | 7 |
| Boursa Kuwait | XKUW | ⛔ | boursakuwait.com.kw | [#xkuw](docs/FETCHERS.md#xkuw), [BLOCKED.md#xkuw](BLOCKED.md#xkuw) | single_source | n/a |
| Bolsa de Valores de Lima | XLIM | ⛔ | bvl.com.pe | [BLOCKED.md#xlim](BLOCKED.md#xlim) | reference_compared | 6 |
| Euronext Lisbon | XLIS | ✅ | euronext.com | [#xlis](docs/FETCHERS.md#xlis) | reference_compared | 0 |
| Nasdaq Vilnius | XLIT | ✅ | nasdaqbaltic.com | [#xlit](docs/FETCHERS.md#xlit) | reference_compared | 4 |
| London Stock Exchange | XLON | ✅ | gov.uk | [#xlon](docs/FETCHERS.md#xlon) | reference_compared | 0 |
| Luxembourg Stock Exchange | XLUX | ✅ | luxse.com | [#xlux](docs/FETCHERS.md#xlux) | reference_compared | 0 |
| BME (Bolsa de Madrid) | XMAD | ✅ | bolsasymercados.es | [#xmad](docs/FETCHERS.md#xmad) | reference_compared | 0 |
| Malta Stock Exchange | XMAL | ✅ | borzamalta.com.mt | [#xmal](docs/FETCHERS.md#xmal) | source_verified | n/a |
| Bolsa Mexicana de Valores | XMEX | ✅ | bmv.com.mx | [#xmex](docs/FETCHERS.md#xmex) | reference_compared | 0 |
| Moscow Exchange | XMOS | ✅ | moex.com | [#xmos](docs/FETCHERS.md#xmos) | reference_compared | 4 |
| Muscat Securities Market | XMUS | ⛔ | msx.om | [BLOCKED.md#xmus](BLOCKED.md#xmus) | single_source | n/a |
| Nairobi Securities Exchange | XNAI | ⛔ | nse.co.ke | [BLOCKED.md#xnai](BLOCKED.md#xnai) | single_source | n/a |
| NASDAQ | XNAS | ✅ | ir.theice.com | [#xnas](docs/FETCHERS.md#xnas) | reference_compared | 0 |
| Nigerian Exchange Group | XNSA | ⚠️ | ngxgroup.com | [#xnsa](docs/FETCHERS.md#xnsa), [BLOCKED.md#xnsa](BLOCKED.md#xnsa) | ci_unreachable | n/a |
| NSE India | XNSE | ⛔ | nseindia.com | [BLOCKED.md#xnse](BLOCKED.md#xnse) | reference_compared | 37 |
| New York Stock Exchange | XNYS | ✅ | ir.theice.com | [#xnys](docs/FETCHERS.md#xnys) | reference_compared | 0 |
| New Zealand Exchange | XNZE | ⛔ | nzx.com | [BLOCKED.md#xnze](BLOCKED.md#xnze) | reference_compared | 0 |
| Oslo Bors (Euronext Oslo) | XOSL | ✅ | euronext.com | [#xosl](docs/FETCHERS.md#xosl) | reference_compared | 0 |
| Euronext Paris | XPAR | ✅ | euronext.com | [#xpar](docs/FETCHERS.md#xpar) | reference_compared | 0 |
| Philippine Stock Exchange | XPHS | ⛔ | pse.com.ph | [BLOCKED.md#xphs](BLOCKED.md#xphs) | reference_compared | 7 |
| Prague Stock Exchange | XPRA | ✅ | pse.cz | [#xpra](docs/FETCHERS.md#xpra) | reference_compared | 0 |
| Nasdaq Riga | XRIS | ✅ | nasdaqbaltic.com | [#xris](docs/FETCHERS.md#xris) | reference_compared | 7 |
| Saudi Exchange (Tadawul) | XSAU | ⛔ | saudiexchange.sa | [#xsau](docs/FETCHERS.md#xsau), [BLOCKED.md#xsau](BLOCKED.md#xsau) | reference_compared | 9 |
| Singapore Exchange | XSES | ⛔ | sgx.com | [BLOCKED.md#xses](BLOCKED.md#xses) | reference_compared | 29 |
| Santiago Stock Exchange | XSGO | ⛔ | bolsadesantiago.com | [BLOCKED.md#xsgo](BLOCKED.md#xsgo) | reference_compared | 1 |
| Shenzhen Stock Exchange | XSHE | ✅ | szse.cn | [#xshe](docs/FETCHERS.md#xshe) | source_verified | n/a |
| Shanghai Stock Exchange | XSHG | ⚠️ | english.sse.com.cn | [#xshg](docs/FETCHERS.md#xshg), [BLOCKED.md#xshg](BLOCKED.md#xshg) | ci_unreachable | 45 |
| Ho Chi Minh Stock Exchange | XSTC | ✅ | staticfile.hsx.vn | [#xstc](docs/FETCHERS.md#xstc) | source_verified | n/a |
| Nasdaq Stockholm | XSTO | ✅ | nasdaq.com | [#xsto](docs/FETCHERS.md#xsto) | reference_compared | 0 |
| SIX Swiss Exchange | XSWX | ✅ | six-group.com | [#xswx](docs/FETCHERS.md#xswx) | reference_compared | 0 |
| Abu Dhabi Securities Exchange | XTAD | ⛔ | adx.ae | [BLOCKED.md#xtad](BLOCKED.md#xtad) | single_source | n/a |
| Taiwan Stock Exchange | XTAI | ⛔ | twse.com.tw | [BLOCKED.md#xtai](BLOCKED.md#xtai) | reference_compared | 20 |
| Nasdaq Tallinn | XTAL | ✅ | nasdaqbaltic.com | [#xtal](docs/FETCHERS.md#xtal) | reference_compared | 5 |
| Tokyo Stock Exchange | XTKS | ✅ | jpx.co.jp | [#xtks](docs/FETCHERS.md#xtks) | reference_compared | 0 |
| Toronto Stock Exchange | XTSE | ✅ | tsx.com | [#xtse](docs/FETCHERS.md#xtse) | reference_compared | 0 |
| Bourse de Tunis | XTUN | ⛔ | bvmt.com.tn | [BLOCKED.md#xtun](BLOCKED.md#xtun) | single_source | n/a |
| Warsaw Stock Exchange | XWAR | ✅ | gpw.pl | [#xwar](docs/FETCHERS.md#xwar) | reference_compared | 0 |
| Vienna Stock Exchange | XWBO | ✅ | wienerborse.at | [#xwbo](docs/FETCHERS.md#xwbo) | reference_compared | 0 |
| Zagreb Stock Exchange | XZAG | ✅ | zse.hr | [#xzag](docs/FETCHERS.md#xzag) | reference_compared | 0 |

**48 of 74 registry exchanges have automated fetchers as of v2.44.2** — 42 verified against live sources from CI on every run, plus 6 documented as CI-unreachable (XHKG, XSHG, XNSA, XBUL) or blocked, HTTP 403 on 2026-09-17 (XKUW, XSAU). The remaining 26 have no fetcher and are documented as blocked sources (29 exchanges are blocked in total, counting XKUW and XSAU) in [`BLOCKED.md`](./BLOCKED.md), with the reasoning for each verdict recorded per exchange. Per-exchange fetcher notes are in [`docs/FETCHERS.md`](./docs/FETCHERS.md).

---

## 8. Sessions and holidays

**Grain.** One file per exchange. Inside it, a day is identified by `(exchange, date)`. A *session* is one open interval of a trading day; an exchange has one `regular` session and optionally pre-market, post-market, auction and lunch-break sessions. Sessions describe the regular day. Which dates are not regular is described by holidays.

### `sessions`

```json
{ "type": "regular",     "open": "09:00", "close": "15:30" },
{ "type": "lunch_break", "open": "11:30", "close": "12:30" }
```

(XTKS.) 74 exchanges have a `regular` session; 30 have `pre_market`, 29 `post_market`, 22 `auction`, 11 `lunch_break`. Times are exchange-local `HH:MM`. `regular_hours` can be a list with `effective_from`, so a past change of hours (XTKS 2024-11-05, XHKG 2011) answers correctly by date.

### `holidays.explicit`

A dated entry. All 14,091 entries have `status` `closed`, `early_close` or `delayed_open`:

```json
{ "date": "2026-11-27", "name": "Day after Thanksgiving", "status": "early_close", "early_close_time": "13:00" }
```

That is the NYSE entry the wrapper reads: `early_close_time("2026-11-27")` returns `13:00`. A `delayed_open` entry (7 in the registry) carries `delayed_open_time`. An entry can carry `predicted: true` (310 do: a date or time derived from a rule or a precedent with no exchange notice for that year read, [ADR 0016](./docs/decisions/0016-predicted-entries.md) R1) and `weekend_exception` for the few days the exchange trades on its weekend.

### `holidays.recurrence_rules`

319 rules, which `tools/build.py` expands with `tools/generate_dates.py` into `holidays.generated` in `calendar.json` (55 entries in all; the exchanges' explicit lists already carry most dated entries inside `generation_range`, and the exporters refuse a date that is both explicit and generated). Example from XNYS:

```json
{ "name": "Martin Luther King Jr. Day", "rule": "nth_weekday",
  "month": 1, "n": 3, "weekday": "monday", "effective_from": "2025-01-01", "status": "closed" }
```

The seven rule types are listed in [Enums](#enums); semantics, including observance direction, are in [`docs/recurrence_rules.md`](./docs/recurrence_rules.md).

### `ad_hoc_closures`

A list of one-off closures (a storm, a national day of mourning). **It is empty in all 74 files**, so the `ad_hoc_closures` table in every export has 0 rows. The exporters insert a synthetic row only in tests, to prove the constraints accept one.

### Querying a day

`status_at(date, time)` returns a `SessionStatus` for a date and a local time; `is_holiday(date)` returns true for a date on the exchange's own `weekend_days` before any holiday data is read, so `is_holiday("2026-07-04")` on XNYS is `True` for a Saturday ([`docs/CONSUMERS.md`](./docs/CONSUMERS.md), "Weekend dates and holiday lookups"); `status_at` rules are in [`docs/status_at_semantics.md`](./docs/status_at_semantics.md). Semantics of how the registry updates a day are in [`docs/update_semantics.md`](./docs/update_semantics.md).

---

## 9. Flat exports: SQL, CSV, TSV, Parquet

All 29 flat files are regenerated from `calendar.json`, committed, and compared in CI. The layout is decided in [ADR 0012](./docs/decisions/0012-export-shapes.md). There are **five tables**: `exchanges`, `sessions`, `holidays`, `ad_hoc_closures` and `confidence`.

| Format | Files | Per file | Generator | `--check` |
|--------|------:|----------|-----------|-----------|
| SQL | 4 | all five tables | `tools/export_sql.py` | yes, in CI |
| CSV/TSV | 20 | one table, one dialect | `tools/export_csv.py` | yes, in CI |
| Parquet | 5 | one table | `tools/export_parquet.py` | yes, in CI (logical content) |

| Table | Rows | Columns |
|-------|-----:|--------:|
| `exchanges` | 74 | 11 |
| `sessions` | 166 | 6 |
| `holidays` | 6,344 | 11 |
| `ad_hoc_closures` | 0 | 7 |
| `confidence` | 564 | 6 |

(Parquet row and column counts.) `holidays` has 6,344 rows: 6,290 with `origin` `explicit` and 54 with `origin` `generated`, matching `calendar.json`.

### SQL

Four files, one per dialect, each self-contained and idempotent (`DROP TABLE IF EXISTS`, then create and insert):

| File | Target |
|------|--------|
| `exchange_calendar.sql` | Generic dialect |
| `exchange_calendar.postgresql.sql` | PostgreSQL |
| `exchange_calendar.mysql.sql` | MySQL 8 / MariaDB |
| `exchange_calendar.sqlite.sql` | SQLite |

PostgreSQL, MySQL and SQLite files wrap the load in a transaction. Booleans are `SMALLINT` with `CHECK IN (0, 1)`. The files carry the registry version in a header, so a version bump regenerates them (`release.sh` does this).

```sql
SELECT mic, regular_open, regular_close FROM exchanges WHERE country_code = 'JP';
```

### CSV and TSV

Twenty files named `exchange_calendar.<table>.<dialect>`, in four dialects per table:

| Suffix | Audience |
|--------|----------|
| `.csv` | Every CSV parser: RFC 4180, UTF-8 without BOM |
| `.excel.csv` | Excel on Windows: UTF-8 BOM |
| `.european.csv` | European Excel locales: semicolon-delimited |
| `.tsv` | Terminal, clipboard, Sheets: tab-separated |

LF line endings; a header row always. **Formula-injection guard:** the exporter exits 2, writing no file, if any field in any table begins with `=`, `+`, `-` or `@`.

### Parquet

One file per table: `exchange_calendar.<table>.parquet`. Typed columns; nulls are real nulls. The footer carries `exchange_calendar.version` and `exchange_calendar.table`, so a file received alone can be traced to its release.

```python
import pyarrow.parquet as pq
print(pq.read_table("exchange_calendar.confidence.parquet").schema.metadata[b"exchange_calendar.version"])
# b'2.23.13'
```

### Comparison semantics

`export_sql.py --check` and `export_csv.py --check` regenerate and compare text. `export_parquet.py --check` compares logical content (loading both tables and comparing), because equivalent Parquet files can differ in bytes.

### Cross-format consistency

[`tests/test_cross_format_consistency.py`](./tests/test_cross_format_consistency.py) loads each of the five tables from the SQLite file, the RFC CSV and the Parquet file, normalises each cell by column kind (null, bool, int, date, string) and requires identical columns, row counts and values in the same order. The normalisers are strict: a `True` where the format should say `true` is an error. Self-tests inside the file alter one source at a time and require the comparison to notice, so a pass means something. ISO 4217 and ISO 3166 have no equivalent: their exports are compared with their generators, not with each other.

---

## 10. The Tier 3 execution gate

Parsing a SQL file with a library shows the syntax is plausible. It does not show a database accepts it. `tools/check_sql_dialects.py` runs the PostgreSQL and MySQL files on real servers and reads back what the engines stored.

**What it does.** For each dialect, it loads the file into a disposable database, then checks:

1. the row counts of the five tables equal the counts derived from `calendar.json`;
2. every stored row equals the row the exporter derives from `calendar.json` (this covers quote escaping and non-ASCII text);
3. the engine enforces its constraints: a foreign key, a primary key, `NOT NULL`, a `CHECK`, a time `CHECK` and an invalid calendar date are all rejected, and a valid synthetic `ad_hoc_closures` row is accepted. Each probe runs in a transaction that is rolled back.

**Where it runs.** The `check-sql-execution` job in `validate.yml`, with `postgres:15` and `mysql:8.0` service containers (`MYSQL_DATABASE: exchange_calendar`), calling `python3 tools/check_sql_dialects.py --wait-seconds 120`. Connecting is retried because service containers start slowly.

**What it costs.** One extra job per push. It needs `psycopg2-binary` and `PyMySQL` (in `requirements-dev.txt`, not `requirements.txt`).

**Failure mode.** It fails if the connection cannot be made; it never skips. Each file DROPs and recreates the five tables, so the target must be disposable. Defaults point at the CI service containers (`postgresql://postgres:postgres@localhost:5432/postgres`, `mysql://root:root@127.0.0.1:3306/exchange_calendar`); the MySQL database is created if missing so the `mysql` system schema is never touched.

**What it does not do.** It is **not part of the release gate** in `scripts/release.sh`, which has no database. CI runs it on the release commit, and `release.sh` waits for `validate.yml`, so a tag still implies a green run. The SQLite and generic files are covered by `tests/test_export_sql.py` (sqlglot) and the cross-format test, not by a server.

---

## 11. Divergence testing

`tools/divergence_test.py` compares the registry with two reference libraries, and `tools/divergence_report.py` turns the output into [`docs/DIVERGENCE.md`](./docs/DIVERGENCE.md). Libraries and versions at v2.23.13: `exchange_calendars` 4.13.2 and `pandas_market_calendars` 5.6.0, both dev-only dependencies.

**What it compares.** For each exchange and year, the set of trading days. In the registry a trading day is a date that is not a `weekend_days` day and not a `closed` holiday or ad-hoc closure; `early_close` and `delayed_open` days are trading days, so half days are not disagreements. Only regular working days are compared: weekend dates are skipped for all three sources, because the libraries model one-off weekend sessions (Budget Day, Muhurat) that the registry does not. `--mode sessions` also compares open and close times, half days and the Tokyo lunch break; the weekly workflow runs it for nine exchanges (XNYS, XNAS, XLON, XTKS, XASX, XHKG, XIST, XMAD, XBKK).

**What it reports at v2.43.0.**

- 73,724 trading days compared across 2024-2029; **73,440 (99.6%)** are days on which every available source agrees.
- 50 of 74 exchanges have at least one reference library; 24 have none; 28 of the 50 show no disagreement.
- 284 days still disagree: 9 in 2024, 20 in 2025, 27 in 2026, 67 in 2027, 78 in 2028, 83 in 2029.

**The two references are mostly one.** `pandas_market_calendars` serves 46 of the exchanges both libraries cover straight from `exchange_calendars`, so for those the "two libraries" are one source counted twice. PMC has its own implementation for XBOM and XNSE only. The report states this in its own header: "effectively the registry is being compared against one reference for the rest." Coverage is also uneven: XNAS and XSGO exist only in `exchange_calendars`; XBOM, XNSE, XSES and XSHG exist only in PMC (and `exchange_calendars` stops at 2026 for XBOM, XSES and XSHG).

**How disagreements are classified.** Every disagreeing date needs a verdict in [`docs/divergence_triage.json`](./docs/divergence_triage.json), which cites the exchange's own publication:

| Verdict | Meaning | Dates listed |
|---------|---------|------:|
| `registry_error` | The registry was wrong; fixed. The fixed dates no longer appear as disagreements | 411 (41 exchanges) |
| `library_error` | The registry matches the exchange; the libraries are wrong | 90 (15 exchanges) |
| `convention_difference` | Both defensible; sources use different conventions | 1 |
| `unpublished` | The exchange or government has not published that year, so the date cannot be checked yet; carries `recheck_date`. A verdict about the year, not the entry flag `predicted` ([ADR 0016](./docs/decisions/0016-predicted-entries.md) R1): the registry's value may be a predicted entry, a date from a recurrence rule or a plain trading day, and only an entry carries the flag | 198 (16 exchanges) |

**Dates listed** counts the date strings under each verdict in `docs/divergence_triage.json`, one per string; the triage file lists 198 dates as `unpublished`. A listed date can stop disagreeing (every fixed `registry_error` date, and any date the registry or a library has changed since), so the column does not count disagreeing days. Of the 284 days that disagree at v2.43.0, 184 carry `unpublished`, 80 `library_error` and 1 `convention_difference`. The other 19 carry no verdict; each is held by the exchange's `contradicted_by`, a date the exchange's own source supports against both libraries: XNSE 2024-11-01 and 18 XSHG days of 2027. One date, XSGO 2027-09-17, is listed under two verdicts (`library_error` and `unpublished`); the report shows the later entry, `unpublished`.

Unclassified disagreements are 0 for every year 2010-2029 once `contradicted_by` is counted (the report's "Triage coverage 2010-2029" table). The 2024-2029 table counts verdicts only, so it shows the 19 above as unclassified (1 in 2024, 18 in 2027).

**What this means.** The comparison found 411 registry-error dates, so the 100% rows in the summary are what remains after those fixes, not what the registry started with. Even NYSE had one: Christmas Day 2027 is observed on Friday 24 December and 2028 has no New Year's closure (fixed in 2.23.2). Of the 284 days that disagree at v2.43.0, 184 cannot be checked until the exchanges publish.

**Not claimed.** The engine does not run against the exchange itself. A `library_error` verdict is a hand check against a published page, not a program. The engine covers 2024-2029; the 1990-2023 backfill for six exchanges is not compared (see [Section 7](#7-the-coverage-boundary)). `docs/DIVERGENCE.md` is regenerated every Monday 08:00 UTC by the Divergence workflow, which opens a pull request when it changes.

---

## 12. Worked example: a year of one exchange

A real session against the NYSE for 2026, run from the repository root against v2.23.13. Output is as printed, except that the holiday list is reflowed to one entry per line and the SQL query is abbreviated.

```text
$ python3 - <<'EOF'
import sys; sys.path.insert(0, "wrappers/python")
from exchange_calendar import CalendarRegistry
reg = CalendarRegistry(); x = reg.get("XNYS")
print(len(reg), "exchanges loaded")
print(x.is_holiday("2026-07-03"), x.is_early_close("2026-11-27"), x.early_close_time("2026-11-27"))
print(x.next_trading_day("2026-07-02"), x.status_at("2026-12-24", "12:59"))
print(reg.confidence("XNYS", 2026)); print(reg.confidence("XNYS", 2028))
EOF
74 exchanges loaded
True True 13:00
2026-07-06 early_close
{'last_verified': None, 'level': 'medium', 'source': 'manual'}
{'last_verified': None, 'level': 'medium', 'note': 'predicted', 'source': 'manual'}
```

2026-07-03 is a closure (Independence Day observed), 2026-11-27 closes at 13:00, and the next trading day after 2 July is Monday 6 July. The confidence for 2026 is `medium` / `manual`; 2028 carries the note `predicted`.

The year's holidays, from the wrapper:

```text
>>> [(h['date'], h['name'], h['status']) for h in x.list_holidays(2026)]
2026-01-01 New Year's Day closed
2026-01-19 Martin Luther King Jr. Day closed
2026-02-16 Presidents Day closed
2026-04-03 Good Friday closed
2026-05-25 Memorial Day closed
2026-06-19 Juneteenth National Independence Day closed
2026-07-03 Independence Day (observed) closed
2026-09-07 Labor Day closed
2026-11-26 Thanksgiving Day closed
2026-11-27 Day after Thanksgiving early_close
2026-12-24 Christmas Eve early_close
2026-12-25 Christmas Day closed
```

The same year from the Parquet file:

```text
>>> h = pd.read_parquet("exchange_calendar.holidays.parquet")
>>> x = h[(h.exchange_code == "XNYS") & h.date.astype(str).str.startswith("2026")]
>>> x.status.value_counts()
closed         10
early_close     2
>>> x[x.status == "early_close"][["date", "name", "early_close_time"]]
      date                   name early_close_time
2026-11-27 Day after Thanksgiving            13:00
2026-12-24          Christmas Eve            13:00
```

Ad-hoc closures for the year: there are none, in any exchange (`ad_hoc_closures` has 0 rows).

The verification class, from the data and the report:

```text
>>> c = pd.read_parquet("exchange_calendar.confidence.parquet")
>>> c[(c.exchange_code == "XNYS") & c.year.isin([2026, 2027])]
exchange_code  year  level source last_verified      note
         XNYS  2026 medium manual          None       NaN
         XNYS  2027 medium manual          None predicted
```

XNYS has `fetcher_status` `implemented` and a reference library. In `docs/DIVERGENCE.md`:

```text
| XNYS | 1506 | 1506 | 1506 | 0 | 100.0% |
```

Registry, PMC and EC each count 1,506 trading days over 2024-2029 and agree on all of them. The one triage entry for XNYS is the registry error above (2 dates, fixed in 2.23.2). The same query against the SQLite file, joined to the confidence table:

```text
>>> db.executescript(open("exchange_calendar.sqlite.sql").read())
>>> db.execute(<the Section 4 query, with h.date BETWEEN '2026-11-01' AND '2026-12-31'>).fetchall()
[('XNYS', '2026-11-26', 'Thanksgiving Day', 'closed', 'medium', 'manual'),
 ('XNYS', '2026-11-27', 'Day after Thanksgiving', 'early_close', 'medium', 'manual'),
 ('XNYS', '2026-12-24', 'Christmas Eve', 'early_close', 'medium', 'manual'),
 ('XNYS', '2026-12-25', 'Christmas Day', 'closed', 'medium', 'manual')]
```

What this example does not show: the same questions for an exchange in the 24. For XCAY, say, there is no row in the divergence table to join to (`No reference data`), and only the fetcher and the `confidence` row speak for the dates.

---

## 13. Examples

**There is no `examples/` directory in this tree.** The ISO 4217 and ISO 10383 registries each ship one runnable companion (`examples/stores-200`, `examples/orders-5k`); Exchange Calendar does not yet. [Section 12](#12-worked-example-a-year-of-one-exchange) is a reproducible session against the committed files, and the wrapper test suites and `tests/cross_language_queries.json` serve as executable examples of the API. A companion that joins a fact table to the calendar and shows what a missing or `predicted` day does to it is listed in [What's next](#25-whats-next).

---

## 14. Command-line interface

**There is no command-line interface for querying the registry.** No `bin/` directory, no console script in the Python wrapper, no `exchange-calendar` command. The ISO 4217, ISO 3166 and ISO 10383 registries each have one.

What exists are repository tools, run with `python3 tools/<name>.py`, none of which queries a date:

| Tool | Use |
|------|-----|
| `validate.py` | Validate `exchanges/*.json`. Exit 0 valid, 1 errors, 2 schema missing, 3 directory missing |
| `build.py` | Build `calendar.json` |
| `update_from_exchange.py` | Run fetchers: `--list-fetchers`, `--exchange XNYS`, `--all`, `--dry-run`, `--force` (bypass cache) |
| `divergence_test.py`, `divergence_report.py` | Divergence engine and report |
| `export_sql.py`, `export_csv.py`, `export_parquet.py` | Exporters, each with `--check` (`export_sql.py --help` lists its dialect option) |
| `check_*.py`, `verify_*.py` | The checks in [Section 16](#16-validation) |

To query a date from the shell today, use a wrapper (`python3 -c ...`) or the SQL and Parquet files. A CLI is in [What's next](#25-whats-next).

---

## 15. Language wrappers

Four wrappers, one contract.

| Language | Package | Source | Import | Tests |
|----------|---------|--------|--------|------:|
| Python | `exchange-calendar-registry` | [`wrappers/python`](./wrappers/python) | `from exchange_calendar import CalendarRegistry` | 103 declarations (root suite, `tests/test_wrappers.py`) |
| JavaScript | `exchange-calendar-registry` | [`wrappers/javascript`](./wrappers/javascript) | `require('exchange-calendar-registry')` | 105 declarations |
| Go | `github.com/slimissa/exchange-calendar/wrappers/go` | [`wrappers/go`](./wrappers/go) | `import exchangecalendar "..."` | 93 declarations |
| Rust | `exchange-calendar-registry` | [`wrappers/rust`](./wrappers/rust) | `use exchange_calendar::Registry;` | 91 declarations |

None is published ([Section 4](#4-quick-start)). The counts are test declarations, counted statically the same way for all four (`def test_`, `test(`/`it(`, `func Test`, `#[test]`) by `tools/wrapper_test_counts.py`, which the CI and the local gate run with `--check`; parametrized cases, Go subtests and Rust doctests make the number of tests run larger. CI runs every suite. The Python wrapper bundles `calendar.json` (`make package` keeps it current).

### One API, four spellings

| Operation | Python | JavaScript | Go | Rust |
|-----------|--------|------------|----|------|
| Load | `CalendarRegistry()` | `new CalendarRegistry()` | `LoadRegistry(path)` | `Registry` |
| Open at a time | `.is_open(date, time)` | `.isOpen(date, time)` | `IsOpen` | `.is_open` |
| In any session (registry) | `.in_session(mic, date, time)` | `.inSession(mic, date, time)` | `InSession` | `.in_session` |
| Next trading day | `.next_trading_day(d)` | `.nextTradingDay(d)` | `NextTradingDay` | `.next_trading_day` |
| Confidence of a year | `.confidence(mic, year)` | `.confidence(mic, year)` | `Confidence` | `.confidence` |
| As of a date | `.as_of(mic, date)` | `.asOf(mic, date)` | `AsOf` | `.as_of` |

The registry-level call (`registry.is_open(mic, date, time)` and its spellings) counts pre- and post-market and ignores early closes and lunch breaks, with the same answer in all four wrappers; for regular hours, use the exchange-level call (`registry.get(mic).is_open(date, time)`).

**The registry-level `is_open` changes meaning in 3.0.0.** In 2.x it means "in any session" (pre-market, regular or post-market). In 3.0.0 it will mean regular hours, the answer the exchange-level call gives today, and `in_session` will keep the any-session meaning. `in_session` exists now (since 2.29.0) with the same signature and the same result as the registry-level `is_open` for every input, so callers who want "in any session" should switch to it now; callers who want regular hours can use the exchange-level call today. Nothing is emitted at run time (no deprecation warning in any language); the change is recorded here and in the CHANGELOG.

| Meaning | Python | JavaScript | Go | Rust |
|---------|--------|------------|----|------|
| Any session, 2.x and 3.0.0 | `registry.in_session(mic, date, time)` | `registry.inSession(mic, date, time)` | `registry.InSession(mic, date, time)` | `registry.in_session(mic, date, time)` |
| Regular hours, today | `registry.get(mic).is_open(date, time)` | `registry.get(mic).isOpen(date, time)` | `ex, _ := registry.Get(mic); ex.IsOpen(date, time)` | `registry.get(mic).unwrap().is_open(date, Some(time))` |
| Registry `is_open` | any session in 2.x; regular hours from 3.0.0 | same | same | same |

Method names for the less common operations are in each wrapper's README. A wrapper accepts `regular_hours` as an object or as a list with `effective_from`, so the shape change did not break callers.

### The shared fixture

[`tests/cross_language_queries.json`](./tests/cross_language_queries.json) holds 35 queries. `tools/check_cross_language.sh` runs the Python and JavaScript runners (`tools/cross_lang/`), the Rust runner (`wrappers/rust/examples/cross_lang.rs`) and the Go runner (`wrappers/go/cmd/cross_lang`), and diffs each against the Python output. A missing runner prints `SKIP` and does not fail the script; `tools/check_fixture_labels.py` fails first on duplicate labels. The release gate runs the script; in this audit environment the Go and Rust legs could not run.

### What the wrappers do not expose

No wrapper exposes the divergence verdict, `fetcher_status` or the reference split. They expose `confidence(mic, year)` and `as_of`. If you need the class of an answer, read `fetcher_status` from the JSON or Parquet and the divergence report.

---

## 16. Validation

Every check that runs in CI or the release gate, one row each.

| Check | What it catches | Runs in |
|-------|-----------------|---------|
| `tools/validate.py` | Schema, business-rule and cross-exchange errors in `exchanges/*.json` | CI, release gate |
| `tools/check_country_codes.py` | `country_code` not in the ISO 3166 snapshot, or `country` not equal to its `name` | CI, release gate |
| `tools/check_mic_codes.py` | `mic` not in the ISO 10383 snapshot | CI, release gate |
| `tools/check_snapshot_freshness.py` | A vendored snapshot past `review_by` (ISO 10383 2027-03-29, ISO 3166 2027-12-29) | CI (ISO 3166 step), release gate |
| `tools/check_snapshot_pins.py` | A vendored snapshot whose bytes differ from the sha256 pinned in its `.meta.json` (`source_sha256` for a copy, `snapshot_sha256` for an extract), or whose meta lacks `source_commit` or `source_sha256` | CI, local gate |
| `tools/check_release_claims.py` | A claim in `tools/release_claims.json` for this version that is false (12 for 2.23.13) | release gate |
| `tools/check_mojibake.py` | UTF-8 / Latin-1 corruption in text files | CI, release gate |
| `tools/check_stale_verifications.py` | Old `Last verified` dates in `BLOCKED.md` | CI, release gate |
| `tools/check_stale_year_urls.py` | A year-stamped source URL past its allowlist expiry | CI, release gate |
| `tools/check_expiring_sources.py` | A row of the `Expiring sources` table in `docs/FETCHERS.md` whose expiry has passed | CI only |
| `tools/check_recheck_dates.py` | A `recheck_date` in `exchanges/*.json` (a value held on doubt, e.g. an `unconfirmed` span) that is earlier than today; warns 14 days ahead (ADR 0016 R14) | CI, release gate |
| `tools/check_doc_facts.py` | A number in the prose of 5 documents (26 claims) that differs from `docs/facts.json` | CI only |
| `tools/update_facts.py --check` | `docs/facts.json` out of step with the tree | CI only (through the facts step) |
| `tools/check_doc_links.py` | A broken link or anchor; the README's 74-row table disagreeing with `fetcher_status` or `BLOCKED.md` | CI, release gate |
| `tools/check_wrapper_snapshot.py` | The Python wrapper's `calendar.json` differing from the root file | CI, release gate |
| `tools/migrate_sessions.py --check` | `sessions` out of step with `regular_hours` / `extended_hours` | release gate |
| `tools/derive_confidence.py --check` | `confidence` out of step with its derivation | release gate |
| `tools/check_fetcher_freshness.py` | A fetched source older than its `max_age_days` in `fetcher_manifest.json` (four entries) | CI, release gate |
| `tools/verify_checksums.py` | `checksums.json` drifting from the files | CI |
| `tools/export_sql.py --check`, `export_csv.py --check`, `export_parquet.py --check` | A stale export | CI only |
| `tests/test_cross_format_consistency.py` | SQL, CSV and Parquet disagreeing | CI, release gate (pytest) |
| `tools/check_sql_dialects.py` | A SQL file a real PostgreSQL or MySQL rejects | CI only |
| `tools/check_cross_language.sh` | A wrapper answering the 24 fixture queries differently | release gate |
| `python3 -m pytest tests/` | 5,625 tests, including the 74 per-exchange holiday suites | CI, release gate |
| Wrapper suites (JavaScript, Go, Rust) | Each wrapper's own tests | CI, release gate |
| `tools/divergence_test.py` + `divergence_report.py` | Disagreement with reference libraries | Weekly workflow (opens a PR); `tests/test_divergence*.py` run in pytest |
| `tools/live_fetcher_check.py` | A fetcher failing against its live source: PASS, FAIL (deterministic) or TRANSIENT (retried 3 times in the run) | Weekly workflow |
| `tools/live_check_escalate.py` | The weekly check failing deterministically, or transiently in two consecutive scheduled runs (one `live-check` issue, closed on the next green run) | Weekly workflow |
| `tools/check_tier_coverage.py` | A tier MIC in the live-check workflow that is neither registered nor in BLOCKED.md | Weekly workflow |
| Version consistency (CI job) | `VERSION`, `CHANGELOG.md` top entry, README badge and `build.py` output disagreeing | CI |
| Workflow coverage, orphan variables, manifest precondition | Static preflight of `release.sh` | release gate |
| Data-integrity job | Weekend dates in explicit arrays, duplicate dates, entries without a source URL | CI |

**What is not checked.** There is no `check_version_consistency.py`; the CI job checks three sites, not nine. No check re-tests a `BLOCKED.md` verdict. No check compares the 1990-2023 backfill with anything. The vendored snapshots have no reproduction check.

---

## 17. Continuous integration

Six active workflows in [`.github/workflows`](./.github/workflows) (a seventh, `publish.yml.disabled`, is not enumerated).

| Workflow | Runs on | Jobs | Guards |
|----------|---------|------|--------|
| **`validate.yml`** | push to `main`, pull requests to `main`, manual | 8: `python-core`, `python-wrapper`, `javascript`, `go`, `rust`, `data-integrity`, `version-consistency`, `check-sql-execution` | The data, the exports, the wrappers, the docs' counts and links |
| **`rust-verify.yml`** | push touching `wrappers/rust/**`, `schema.json`, `exchanges/**`, `tools/build.py` or `VERSION`; manual | 1 | The Rust wrapper on real `calendar.json`, with clippy |
| **`update-exchange.yml`** | Sundays 00:00 UTC; manual; push touching `exchanges/**` or the updater | 3: `validate`, `update`, `notify` | Fetches every fetcher and opens a pull request |
| **`live-fetcher-check.yml`** | Sundays 00:00 UTC; manual | 5: coverage verification, stable fetchers (blocking), CI-unreachable (informational), blocked (informational), summary | A fetcher breaking against its live source |
| **`divergence.yml`** | Mondays 08:00 UTC; manual | 1 | Regenerates `DIVERGENCE.md` and opens a pull request when it changes |
| **`scheduled-checks.yml`** | Daily 05:41 UTC; manual; push and pull requests to `main` touching `wrappers/rust/Cargo.lock` or `wrappers/rust/Cargo.toml` | 1: `cargo-audit` | A RustSec advisory against the Rust wrapper's committed `Cargo.lock` (cargo-audit 0.23.0). A scheduled failure keeps one issue, "Scheduled cargo audit failing" (label `security-audit`), closed by the next green scheduled run; on a push or pull request the audit blocks |

### CI versus the release gate

They differ, and the reasons are structural:

- **CI only:** `check_expiring_sources.py`, `check_doc_facts.py`, the three export `--check` modes, `check_sql_dialects.py`, `verify_checksums.py`, `cargo audit` (`scheduled-checks.yml`; the local gate builds with `--locked` but does not audit). `release.sh` has no database and does not re-run the export checks; it regenerates SQL and Parquet and relies on the pytest run and on CI for the drift checks. The CSV and TSV files carry no version and are not regenerated at release.
- **Release gate only:** `migrate_sessions.py --check`, `derive_confidence.py --check`, `check_release_claims.py`, `check_cross_language.sh`.
- **The release waits for `validate.yml` and `rust-verify.yml`**, the two workflows that fire on a push to `main` (`POLLED_WORKFLOWS`). The release poll cannot see the other four, which are scheduled or path-limited; `scheduled-checks.yml` fires on push only for the two Rust lock files, which a release commit never touches.

---

## 18. Release pipeline

Releases are cut by [`scripts/release.sh`](./scripts/release.sh):

```bash
scripts/release.sh 2.23.14                # release
DRY_RUN=1 scripts/release.sh 2.23.14      # print every step; changes nothing
```

The dry run is an environment variable, not a flag. Steps:

0. **Static preflight (3 checks):** no orphan variables (`$CONSTANT` expanded but never assigned), every workflow that fires on a push to `main` is in `POLLED_WORKFLOWS`, and `tools/release_claims.json` has an entry for the version.
1. **Preconditions:** on `main`, clean tree, `HEAD` equals `origin/main`, `VERSION` differs from the target, `CHANGELOG.md` has a `## [<version>]` section.
2. **Version bump:** `VERSION`, the README badge, the README sentence "automated fetchers as of v2.44.2…", and the CHANGELOG top-entry check.
3. **Rebuild:** `tools/build.py`, `tools/export_sql.py`, `tools/export_parquet.py`, `make package`; both `calendar.json` copies are checked for `meta.version`.
4. **Local gate (`tools/local_gate.sh`): 22 checks**, in order: `validate.py`, `check_country_codes.py`, `check_release_claims.py`, `check_mojibake.py`, `check_mic_codes.py`, `check_snapshot_freshness.py`, `check_snapshot_pins.py`, `check_stale_verifications.py`, `check_stale_year_urls.py`, `check_doc_links.py`, `gen_readme_table.py --check`, `check_wrapper_snapshot.py`, `check_cross_language.sh`, `migrate_sessions.py --check`, `derive_confidence.py --check`, `check_verification.py`, `check_recheck_dates.py`, `check_fetcher_freshness.py`, `pytest tests/`, the JavaScript suite (`npm ci && npm test`), `go test ./...`, `cargo test --locked` (cargo also runs `--locked` in `check_cross_language.sh`, so it fails rather than rewrite `Cargo.lock`).
   Then **no stray changes:** every tracked file the gate or the rebuild modified must be in the release's staged list (`RELEASE_FILES`); otherwise the run stops before the commit and names the files (4e3).
5. **Commit and push** `Release v<version>`; on any failure after the bump, a trap restores the mutable files, and reverts a pushed release commit.
6. **Poll CI:** both polled workflows must succeed on the release SHA (15 s interval, 900 s timeout).
7. **Tag** `v<version>` with the CHANGELOG section as message, read back with `git for-each-ref` and compared; a mismatch stops before the push. Then push the tag.

**What this tree does not have:** a verification report per release (`docs/v<version>-verification.md` does not exist), and a recorded exit code per gate check. The tag and the CI run are the record. Tags are immutable ([`RELEASE_PATTERN.md`](./RELEASE_PATTERN.md)).

---

## 19. Versioning

One registry version, the Semantic Versioning of the **data** and tooling together, plus a separate schema version.

**Registry axis** — sites that carry the registry version:

| Site | How it stays right |
|------|--------------------|
| `VERSION` | Source of truth; written by `release.sh` |
| `CHANGELOG.md` top released heading | Written by hand before the release; the CI job and `release.sh` check it |
| README badge `registry-<version>-orange` | `release.sh` rewrites it; CI checks it |
| README "automated fetchers as of v2.44.2<version>" | `release.sh` rewrites it; `check_doc_facts.py` compares it with `VERSION` |
| `calendar.json` `meta.version` | `tools/build.py`; CI checks `build.py` output |
| `wrappers/python/exchange_calendar/calendar.json` | `make package`; `check_wrapper_snapshot.py` |
| Four SQL file headers | `export_sql.py`; `--check` fails if stale |
| Five Parquet footers `exchange_calendar.version` | `export_parquet.py`; `--check` fails if stale |

That is eight kinds of site, thirteen files. **There is no single consistency script**: the CI `version-consistency` job checks `VERSION` against the CHANGELOG, the README badge and `build.py` output; the others are checked by the tool that writes them. The wrapper package versions (`wrappers/javascript/package.json` is `1.0.0`) do **not** track the registry version. Go has no version site; the version is the git tag.

**Schema axis:** `schema.json` `version` (2.3.3), shown in the schema badge. It moves separately: a schema change bumps it without moving the registry axis alone, and CI and tooling changes do not bump the registry version by rule 8 of [`RELEASE_PATTERN.md`](./RELEASE_PATTERN.md).

**Semantic Versioning:** major for breaking schema changes, minor for new exchanges, new optional fields or new exports, patch for data corrections. Release notes are in [`CHANGELOG.md`](./CHANGELOG.md).

---

## 20. Project structure

```text
exchange-calendar/
├── VERSION                       # Registry version
├── calendar.json                 # Bundled: all 74 exchanges, built from exchanges/
├── checksums.json                # Checksums of the registry files (verify_checksums.py)
├── fetcher_manifest.json         # Hash and fetch date of four fetched sources (freshness check)
├── schema.json                   # JSON Schema, schema version 2.3.3
├── README.md                     # This file
├── CHANGELOG.md                  # Release history
├── CONTRIBUTING.md               # How to contribute, how to cite a source
├── BLOCKED.md                    # Blocked exchanges, by blocker class, with per-exchange findings
├── RELEASE_PATTERN.md            # Release invariants shared across the registry family
├── SECURITY.md                   # Security policy
├── LICENSE                       # Apache 2.0
├── Makefile                      # package, build-wheel, release
├── requirements.txt              # jsonschema, pyarrow, pytest, sqlglot
├── requirements-dev.txt          # Reference libraries and SQL drivers
├── exchange_calendar.sql         # Derived: SQL, generic (all five tables)
├── exchange_calendar.postgresql.sql
├── exchange_calendar.mysql.sql
├── exchange_calendar.sqlite.sql
├── exchange_calendar.<table>.csv         # Derived: 5 tables x 4 dialects = 20 files
├── exchange_calendar.<table>.excel.csv   #   .csv RFC, .excel.csv BOM,
├── exchange_calendar.<table>.european.csv#   .european.csv semicolon,
├── exchange_calendar.<table>.tsv         #   .tsv tab-separated
├── exchange_calendar.<table>.parquet     # Derived: 5 files, one per table
│                                         #   tables: exchanges, sessions, holidays,
│                                         #           ad_hoc_closures, confidence
├── exchanges/                    # Curated: 74 files, <MIC>.json
├── docs/
│   ├── DIVERGENCE.md             # Generated: divergence report
│   ├── divergence_triage.json    # Hand-checked verdicts per disagreeing date
│   ├── FETCHERS.md               # One note per exchange or group; expiring sources table
│   ├── facts.json                # Machine-readable counts (update_facts.py)
│   ├── CONSUMERS.md              # Who depends on the registry
│   ├── DRIFT.md                  # Drift notes
│   ├── AUDIT_FIX_REPORT.md       # Report of an audit pass
│   ├── schema-audit.md           # Schema freeze audit
│   ├── exchange_schema.md        # Field-level schema documentation
│   ├── recurrence_rules.md       # Rule types and observance
│   ├── status_at_semantics.md    # status_at / is_holiday behaviour
│   ├── update_semantics.md       # How updates apply
│   ├── fetcher_verification.md   # How fetchers were verified
│   ├── contributing_exchange.md  # Adding an exchange
│   ├── las_shell_integration.md  # LAS_Shell consumer notes
│   ├── MARKET_CONTEXT_SPEC.md    # Tempus @market_context specification
│   ├── task-20-holiday-rule-sweep.md  # Holiday-rule sweep tracking
│   ├── verifications/            # 5 dated verification artifacts (2026-09-17 to 2026-10-01)
│   └── decisions/                # ADRs 0008 to 0012
├── tools/                        # 45 entries: updater, builder, exporters, checks, divergence engine
│   ├── update_from_exchange.py   # Fetchers, one per exchange
│   ├── build.py                  # calendar.json builder
│   ├── generate_dates.py         # Recurrence engine
│   ├── validate.py               # Validator
│   ├── export_sql.py, export_csv.py, export_parquet.py
│   ├── check_*.py, verify_*.py   # The checks of Section 16
│   ├── divergence_test.py, divergence_report.py
│   ├── live_fetcher_check.py, update_facts.py, generate_checksums.py
│   ├── iso3166_snapshot.json (+ .meta.json), iso10383_snapshot.json (+ .meta.json)
│   ├── country_mapping.json, mic_allowlist.json, release_claims.json
│   └── cross_lang/               # run_python.py, run_javascript.js
├── scripts/
│   └── release.sh                # Release pipeline
├── tests/
│   ├── cross_language_queries.json   # Shared fixture, 24 queries
│   ├── fixtures/, ground_truth/      # Test inputs
│   ├── test_<exchange>_holidays.py   # 74 per-exchange suites
│   └── test_*.py                     # Tooling, export, wrapper, divergence tests (111 files in all)
├── wrappers/
│   ├── python/                   # exchange_calendar/, pyproject.toml, setup.py
│   ├── javascript/               # src/, tests/, package.json
│   ├── go/                       # exchange.go, registry.go, session.go, cmd/cross_lang, tests/
│   └── rust/                     # src/, examples/cross_lang.rs
└── .github/
    ├── workflows/                # validate, rust-verify, update-exchange, live-fetcher-check, divergence, scheduled-checks, publish.yml.disabled
    ├── ISSUE_TEMPLATE/           # 6 files
    ├── PULL_REQUEST_TEMPLATE.md
    └── dependabot.yml
```

There is no `examples/`, `bin/`, `docs/LAYERS.md` or `docs/v*-verification.md`.

---

## 21. Documentation index

| Document | What does it answer? |
|----------|----------------------|
| [`docs/DIVERGENCE.md`](./docs/DIVERGENCE.md) | Where does the registry disagree with the reference libraries, and what was decided? |
| [`docs/divergence_triage.json`](./docs/divergence_triage.json) | Which verdict, and which source, for each disagreeing date? |
| [`docs/FETCHERS.md`](./docs/FETCHERS.md) | What does the fetcher for each exchange read, and which sources expire? |
| [`BLOCKED.md`](./BLOCKED.md) | Why can an exchange not be fetched automatically, and when was that last checked? |
| [`docs/facts.json`](./docs/facts.json) | What are the counts that prose documents must agree with? |
| [`docs/exchange_schema.md`](./docs/exchange_schema.md) | What does each field of an exchange file mean? |
| [`docs/recurrence_rules.md`](./docs/recurrence_rules.md) | What do the recurrence rule types do, including observance? |
| [`docs/status_at_semantics.md`](./docs/status_at_semantics.md) | What do `status_at` and `is_holiday` return on a weekend? |
| [`docs/update_semantics.md`](./docs/update_semantics.md) | How does an update apply to existing data? |
| [`docs/decisions/0016-predicted-entries.md`](./docs/decisions/0016-predicted-entries.md) | What does `predicted` mean, and what happens when a predicted date passes? |
| [`docs/fetcher_verification.md`](./docs/fetcher_verification.md) | How was each fetcher verified? |
| [`docs/contributing_exchange.md`](./docs/contributing_exchange.md) | How do I add an exchange? |
| [`docs/CONSUMERS.md`](./docs/CONSUMERS.md) | Who depends on the registry, and what do they read? |
| [`docs/DRIFT.md`](./docs/DRIFT.md) | What drift notes are recorded? |
| [`docs/schema-audit.md`](./docs/schema-audit.md) | What did the schema-freeze audit find? |
| [`docs/AUDIT_FIX_REPORT.md`](./docs/AUDIT_FIX_REPORT.md) | What did an earlier audit pass fix? |
| [`docs/las_shell_integration.md`](./docs/las_shell_integration.md) | How does LAS_Shell consume the registry? |
| [`docs/MARKET_CONTEXT_SPEC.md`](./docs/MARKET_CONTEXT_SPEC.md) | What is the `@market_context` specification? |
| [`docs/task-20-holiday-rule-sweep.md`](./docs/task-20-holiday-rule-sweep.md) | What did the holiday-rule sweep cover, and what is left? |
| [`docs/verifications/`](./docs/verifications) | What did dated one-off verification passes find? |
| [`docs/decisions/`](./docs/decisions) | Why was each design choice made (ADRs 0008 to 0012)? |
| [`CHANGELOG.md`](./CHANGELOG.md) | What changed in each release? |
| [`CONTRIBUTING.md`](./CONTRIBUTING.md) | How do I correct data, cite a source or add an exchange? |
| [`RELEASE_PATTERN.md`](./RELEASE_PATTERN.md) | What invariants does a release refuse on? |
| [`SECURITY.md`](./SECURITY.md) | How do I report a vulnerability? |
| `wrappers/*/README.md` | What is the full API of each wrapper? |

---

## 22. Contributing

Open an issue before a large change. [`CONTRIBUTING.md`](./CONTRIBUTING.md) covers adding an exchange, common data errors, how to cite a source (a hierarchy of source levels) and the pull request process. The quick workflow:

1. **Set up:** `pip install -r requirements.txt -r requirements-dev.txt` (and `tools/requirements.txt` to run fetchers).
2. **Change the data** in `exchanges/<MIC>.json`, citing the exchange's own publication in `source_url`. For a disagreement with a reference library, record the verdict in `docs/divergence_triage.json`.
3. **Validate:** `python3 tools/validate.py`.
4. **Rebuild and regenerate:**
   ```bash
   python3 tools/build.py && make package
   python3 tools/export_sql.py && python3 tools/export_csv.py && python3 tools/export_parquet.py
   python3 tools/generate_checksums.py
   python3 tools/update_facts.py
   ```
5. **Check drift:** the three exporters with `--check`, `python3 tools/update_facts.py --check`, `python3 tools/check_doc_facts.py`, `python3 tools/check_doc_links.py`.
6. **Divergence (if you changed 2024-2029 dates):** `python3 tools/divergence_test.py --exchanges all --year 2024-2029 && python3 tools/divergence_report.py`. The weekly workflow does this too; do it locally to see your change.
7. **Test:** `python3 -m pytest tests/ -q`.
8. **Rehearse a release:** `DRY_RUN=1 scripts/release.sh <version>`.

CI and tooling changes never bump the version alone ([`RELEASE_PATTERN.md`](./RELEASE_PATTERN.md) rule 8). Commit messages with several lines go through `git commit -F`.

---

## 23. Known limitations

Stated plainly, because a calendar is a claim and a claim needs its edges drawn.

- **24 of 74 exchanges have no reference library.** For 15 of them nothing independent re-reads the dates: XATH, XBAH, XBEY, XCAI, XCAS, XDHA, XJKT, XMUS, XNAI, XTAD, XTUN, DSMD (no fetcher), plus XNSA, XKUW and XBUL (a fetcher that cannot run in CI).
- **The two references are largely one.** PMC serves 46 of the exchanges both libraries cover from `exchange_calendars`; only XBOM and XNSE are PMC-native.
- **A reference is not the exchange.** The 99.6% agreement is agreement with libraries. `library_error` verdicts are hand checks against published pages.
- **184 disagreeing days (at v2.43.0) are in years the exchange has not published** (one in 2025, the rest in 2027-2029), triaged `unpublished` with a recheck date. The registry value there rests on a rule or a precedent; they are not errors found, they are claims not yet checkable. The verdict is about the year, not the entry flag `predicted` ([ADR 0016](./docs/decisions/0016-predicted-entries.md) R1).
- **The class is not the 50 / 24 split.** The field is `verification.class` (schema 2.2.0); see [`docs/VERIFICATION_CONTRACT.md`](./docs/VERIFICATION_CONTRACT.md) for the class definitions. The split itself exists only in the divergence report and cannot be queried from the data or any wrapper.
- **`confidence` is coarse.** 560 of 564 rows are `medium` / `manual` with `last_verified` null; 4 are `high` / `fetcher`. It does not say which dates are verified.
- **The 2010-2024 backfills come from `exchange_calendars`** (1990-2023 for XNYS, XNAS, XLON, XASX, XHKG; 1997-2023 for XTKS) and are not independently verified, except the dates each exchange's note lists as corrected against its own documents. Every disagreement with the libraries in 2010-2029 is classified in [`docs/DIVERGENCE.md`](./docs/DIVERGENCE.md) (triage verdict or `contradicted_by`); agreement there is still agreement with a library.
- **Coverage is uneven in time.** 50 exchanges have data from 2010 (six of them from 1990 or 1997); 1 exchange has data from 2021 (XSAU: `exchange_calendars` starts it in 2021; 2010-2020 is Phase 4h); 23 exchanges have data from 2025 only, with no reference library to compare them against: DSMD, XATH, XBAH, XBEY, XBRV, XBSP, XBUL, XCAI, XCAS, XCAY, XCOL, XDFM, XDHA, XGSE, XJKT, XKUW, XMAL, XMUS, XNAI, XNSA, XSTC, XTAD, XTUN (Phase 4h; [`docs/phase-4f-schema-backlog.md`](./docs/phase-4f-schema-backlog.md)). `generation_range` ends 2029-12-31; outside it the registry does not answer.
- **Regular hours are mostly unverified.** Current hours verified (ADR 0014): 50 of 74 exchanges: the entry in force today is backed by the exchange's own document (XBUE, XHKG, XMOS; XAMS, XBRU, XDUB, XLIS, XOSL and XPAR from Euronext's trading-manual appendix; XCSE, XETR, XHEL, XICE, XLIT, XLUX, XNYS, XPRA; XRIS, XSHG, XSTO, XSWX, XTAL, XTKS, XTSE, XWBO; XBDA, XBUD, XJSE, XNZE, XPHS, XSES, XTAI, XZAG; XKLS; XKUW, XCAY, XNSA, XBRV, DSMD, XIST, XMAD, XBKK, XATH, XSHE; XKRX, XNAS, XSAU; XASX from 2026-11-22; XLON from 2026-11-27; XWAR). Amsterdam, Brussels, Paris and Lisbon count from 4b8: the appendix edition effective 3 August 2026 gives the same hours as the edition effective 23 November 2026. History verified (ADR 0014): 0 of 74 exchanges: no exchange has every `regular_hours` entry proven from the day it starts (`verified_from`, schema 2.3.2). The rest were entered by hand; `is_open` and `in_session` are only as good as them. Evidence lives in `verification.hours` and `tools/check_verification.py` reports it as check 6, blocking for every `reference_compared` exchange since Phase 4b-lite closed on 2026-11-28 (ADR 0015).
- **Five exchanges' current hours are unverified.** XNSE, XBOM, XSGO, XLIM and XBOG are `reference_compared`, but their official hours could not be read; each passes check 6 only on an expiring exemption (ADR 0015, `tools/hours_evidence_exemptions.json`): XNSE until 2027-01-27 (renewed in R-Dec2; first expiry 2026-12-28), XBOM, XSGO, XLIM and XBOG until 2027-02-06. An exemption is not evidence: their `regular_hours` are the hand-entered values. XNSE: its close may predate a closing-auction change NSE announced in 2026; not yet verified.
- **Extended sessions are modelled only in part.** The registry-level `is_open` / `in_session` (contract b1) answer true only inside the sessions the registry models (`pre_market`, `regular`, `post_market`); a session the registry does not model reads as closed. Known gaps:
  - **XNAS, from 6 December 2026.** Nasdaq's [23/5 Trading Information Hub](https://www.nasdaq.com/23-5-trading) (printed 2026-11-26): "the Nasdaq Stock Market will introduce new trading hours from 9:00 pm-3:55 am ET". With the extended hours 4:00-9:30 am and 4:00-8:00 pm ET, they form Nasdaq's Global Trading Session. The registry does not model the new session: `is_open` / `in_session` return false 21:00-03:55 ET on those nights, starting Sunday 6 December 2026.
  - **XKRX.** KRX's off-hours sessions, 08:00-09:00 and 15:40/16:00-20:00 KST (KRX, Trading Hours, read in session 4b9), are only partly modelled (the registry has 08:30-09:00 and 15:30-16:00): `is_open` / `in_session` return false 08:00-08:29 and 16:00-19:59 KST.
  - **Cause:** a session cannot yet carry a date (nor cross midnight, nor start on a weekend day), so adding one would rewrite every earlier year. Planned fix: "Dated sessions", the first item of Phase 4f ([`docs/phase-4f-schema-backlog.md`](./docs/phase-4f-schema-backlog.md)).
- **The registry is a snapshot, not a history.** Holidays are not versioned per release; replaying a past state means checking out a tag.
- **8 fetchers do not run in CI as reliable checks** (`STABLE_EXCLUDE` in `.github/workflows/live-fetcher-check.yml`; only informational jobs run them): XHKG, XNSA and XSHG are `ci_unreachable`; XKUW and XSAU are `blocked` (HTTP 403 on 2026-09-17); XBUL is `blocked` (its robots.txt disallows all paths); XSWX (`implemented`, rendered with Playwright) runs only in the CI-unreachable job; XMOS (`implemented`) moved there in 4e2.3 after two consecutive transient failures from GitHub runners.
- **29 exchanges are blocked** or have no fetcher ([`BLOCKED.md`](./BLOCKED.md)): 7 JS-rendered, 14 bot-walled, 3 PDF-grid, 5 dead-source, none behind a closed API. Of these, 7 were probed with the render fetcher (see [`BLOCKED.md`](./BLOCKED.md) for the per-exchange result); an eighth probe, XSWX, was resolved by it and is no longer blocked. Findings are dated snapshots, not permanent facts.
- **Predicted entries.** 310 explicit entries are flagged `predicted`: each date or time was derived from a rule or a precedent with no exchange notice for that year read (ADR 0016 R1), for example Islamic and lunar dates that can move by a day when the moon is sighted, holidays projected from a standing rule and half days projected from an earlier year's notice. ADR 0016 governs them: `tools/validate.py` warns 14 days before a predicted date and fails a past-due one that is not held on doubt. Not every prediction carries the flag yet (R3): at v2.44.1, 817 explicit entries in the 2027-2029 coverage spans labelled as a standing pattern (33 exchanges) have none, and the 27 exchanges without coverage spans state no basis for their 2027-2029 entries (R8); flagging and holding them at scale is the next Phase 4e session.
- **Source URLs expire.** Several sources are year-stamped; `docs/FETCHERS.md` lists them, and the first expiries are 2027-03-31 (XWBO, XBUD, XZAG) and 2027-06-01 (XDFM, XCAI, XMAD URLs).
- **Only four fetchers have a freshness entry** in `fetcher_manifest.json` (XBUD, XDFM, XIST, XWBO).
- **Ad-hoc closures are recorded for 7 exchanges** (XBDA, XBKK, XLIM, XRIS, XSGO, XTAI, XZAG) in `ad_hoc_closures`; a future unscheduled closure still needs a release.
- **Session times are compared for nine exchanges only** (XNYS, XNAS, XLON, XTKS, XASX, XHKG, XIST, XMAD, XBKK), in the weekly workflow's `--mode sessions` run. Lunch breaks exist for 11 exchanges, auctions for 22; the report does not cover most.
- **No CLI**, no `examples/` directory, no per-release verification report.
- **Vendored snapshots are refreshed by hand.** `tools/iso3166_snapshot.json` (ISO 3166 v1.15.10) and `tools/iso10383_snapshot.json` (ISO 10383 v1.2.0) are pinned by commit and sha256 and checked by `check_snapshot_pins.py`, but nothing fetches a newer sibling release: the maintainer runs `--refresh-from` on a file from a tagged release (see "Cross-registry edges" in [`docs/CONSUMERS.md`](./docs/CONSUMERS.md)). Both vendored 2026-12-29; `review_by` follows each meta's `refresh_cadence` (ISO 10383 quarterly, 2027-03-29; ISO 3166 yearly, 2027-12-29).
- **The release gate does not run the export `--check` modes, the SQL execution gate or the doc-facts check;** CI does, and `release.sh` waits for `validate.yml`.
- **Wrapper versions do not track the registry.** The JavaScript package is `1.0.0`.
- **Language packages are not published** to PyPI, npm, crates.io or a Go proxy.
- **Go and Rust tests were not run in the audit environment**; their counts are static.

---

## 24. Consumed by

Exchange Calendar sits between registries. It **references** ISO 3166 and ISO 10383 and is **referenced** by consumers. "Verified" below means a check that runs in this repository's CI; "stated" means the claim lives elsewhere.

| Project | Edge | Status | Proof |
|---------|------|--------|-------|
| [ISO 3166](https://github.com/slimissa/iso3166) | `country_code` resolves to an active entry in a vendored snapshot, and `country` equals its `name` | **Verified** in this tree | `tools/iso3166_snapshot.json` (v1.15.10, a byte-for-byte copy of `iso3166.json` at tag commit 39241a98, sha256 pinned in its `.meta.json`; vendored 2026-12-29, refresh yearly, `review_by` 2027-12-29), `tools/check_country_codes.py`, `tools/check_snapshot_pins.py`, CI and release gate |
| [ISO 10383](https://github.com/slimissa/iso10383) | `mic` resolves to an entry (active or expired, operating or segment) in a vendored snapshot | **Verified** in this tree | `tools/iso10383_snapshot.json` (v1.2.0, the MIC list extracted from `iso10383.json` at tag commit e2117544; upstream file and extract both pinned by sha256 in its `.meta.json`; vendored 2026-12-29, refresh quarterly, `review_by` 2027-03-29), `tools/check_mic_codes.py`, `tools/check_snapshot_pins.py`, CI and release gate |
| ISO 10383 (reverse edge) | ISO 10383 vendors a snapshot of this registry's MICs and fails its validator if one is missing | **Stated**; proof is in that repository | Its `tools/exchange_calendar_snapshot.json` (74 MICs, v2.15.4 at the time of its README), its README and CI. Not checkable from this tree. The snapshot there is behind this registry (2.23.13) |
| ISO 3166 (reverse edge) | ISO 3166 lists this registry as a consumer of `alpha_2`, `name` | **Stated** | Its README section 22 and `docs/JOINS.md`. Not checkable from this tree |
| ISO 4217 | No direct edge: exchanges carry no currency field | **None** | `docs/CONSUMERS.md` says "no direct edge today". A listing currency is not stored |
| Tempus | `@market_context` type-level validation; reads `sessions`, `confidence`, `as_of`, MICs | **Stated** (aspirational as far as this tree shows) | `docs/CONSUMERS.md` and `docs/MARKET_CONTEXT_SPEC.md`. No artifact in this tree depends on it, and ISO 3166 records the repository as not publicly reachable |
| LAS_Shell | Market status, scheduling and prompt display; reads `sessions`, `is_open`, `holidays.explicit`, MICs | **Stated** | `docs/CONSUMERS.md` and `docs/las_shell_integration.md`. Not checkable from this tree |
| Corporate Actions | No exchange-calendar edge found | **None** | ISO 10383 records no `exchange` field in its public data |
| Asset Identifiers | `exchange` references a MIC, so the join to this registry would go through the MIC | **Planned** | Declared in that repository's schema; no edge to this registry in the tree |

No external adopter is recorded. *Using this registry? Open a pull request to add a row.*

---

## 25. What's next

Each item starts when its trigger fires. The phase order (4b-lite, closed on 2026-11-28; then 4e, 4f, 4h, 4b full, 5, 4g, 6) is in [`docs/phase-4f-schema-backlog.md`](./docs/phase-4f-schema-backlog.md); a trigger that names a phase follows that order.

| Deferred item | Trigger to start |
|---------------|------------------|
| **A second check for the 15 exchanges with neither a reference nor a running fetcher** | A fetcher becomes buildable for one of them (a source leaves a bot wall, or a page becomes static); `BLOCKED.md` records the dates of the last check |
| **The 30 blocked exchanges** | A browser-rendering fetcher is accepted for CI ([ADR 0009](./docs/decisions/0009-playwright-fetcher-category.md), [ADR 0010](./docs/decisions/0010-render-mode.md)) or an exchange publishes a machine-readable calendar |
| **Compare the 1990-2023 backfill with a source that is not `exchange_calendars`** | A primary source (an exchange archive) is found for any of the six exchanges |
| **Divergence for session times beyond nine exchanges** | The weekly `--mode sessions` run is extended and its output joined to the report |
| **Formalise predicted Islamic and lunar dates** | An exchange publishes a year the registry predicts; `recheck_date` is the prompt |
| **`ad_hoc_closures` content** | The first unscheduled closure after v2.23.13 |
| **A CLI** (`ecal`) | Phase 4g, with consumer alignment (QLF, DeBou, Tempus), after the Phase 5 verification contract (roadmap in [`docs/phase-4f-schema-backlog.md`](./docs/phase-4f-schema-backlog.md)) |
| **A companion example** (a fact table joined to the calendar) | The example is written; the ISO 4217 and ISO 10383 registries have one each |
| **Fetching snapshot sources by tag** (`--refresh-from` takes a local file today) | A sibling release the snapshots depend on, or a `review_by` (ISO 10383 2027-03-29) approaching |
| **A single version-consistency script covering every site** | A fourth implementation of the release pattern, or a drift the CI job misses |
| **Per-release verification reports** | Adopting the ISO family's `docs/v<version>-verification.md` |
| **Publication to PyPI, npm, crates.io and a Go proxy** | Phase 6, the last phase of the roadmap, after 4g has a real consumer on the API |
| **Phase 4f: the schema and data items from the 4c rechecks** ([`docs/phase-4f-schema-backlog.md`](./docs/phase-4f-schema-backlog.md), which also holds the roadmap after 4b-lite: 4e, 4f, 4h, 4b full, 5, 4g, 6): dated sessions, unconfirmed hours, continuous close, timed special sessions, and data leads | Schema v3 (4f), or a consumer needs one of the fields earlier |

See [`CHANGELOG.md`](./CHANGELOG.md) for release history and [`docs/decisions/`](./docs/decisions) for locked decisions.

---

## License and author

Apache 2.0. See [`LICENSE`](./LICENSE). Schedule facts are public information published by each exchange; the compilation, schema, tooling and wrappers are licensed works.

**Le P'tit** — [github.com/slimissa](https://github.com/slimissa)

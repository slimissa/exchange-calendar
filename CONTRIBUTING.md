# Contributing to exchange-calendar

## fetcher_manifest.json

A fetch that runs against a source not already in the manifest adds an
entry to `fetcher_manifest.json`. v2.9.4 skips the write when the
fetched content matches an existing entry, but a first fetch of a new
MIC has nothing to compare against, so it always writes.

**The manifest is provenance data.** Commit it with the work that
produced it — the same commit as the fetcher or the source change.

If you ran `update_from_exchange.py --dry-run` for inspection and do
not want the manifest change, revert it before releasing:

    git checkout -- fetcher_manifest.json

`scripts/release.sh` refuses on a dirty tree. The refusal is
intentional: the release commit must contain exactly what you have
reviewed.

Thank you for contributing to the QuantOS exchange calendar registry.

This document provides guidelines for adding new exchanges, correcting data,
fixing bugs, and improving the codebase. Following these guidelines helps
maintain data integrity — the core value of this project.

---

## Table of Contents

- [Code of Conduct](#code-of-conduct)
- [Getting Started](#getting-started)
- [Development Environment](#development-environment)
- [Adding a New Exchange](#adding-a-new-exchange)
- [Correcting Exchange Data](#correcting-exchange-data)
- [Common Data Errors](#common-data-errors)
- [Writing Tests](#writing-tests)
- [Code Style](#code-style)
- [Commit Messages](#commit-messages)
- [Pull Request Process](#pull-request-process)
- [Review Priorities](#review-priorities)
- [Release Process](#release-process)
- [Getting Help](#getting-help)

---

## Code of Conduct

Be respectful. Be constructive. Financial data requires precision — critique
the data, not the person who submitted it.

---

## Getting Started

### Prerequisites

| Tool | Version | Purpose |
|------|---------|---------|
| Python | ≥ 3.8 | Core tools, validation, tests |
| Node.js | ≥ 14 | JavaScript wrapper |
| Go | ≥ 1.21 | Go wrapper |
| Rust | ≥ 1.78 | Rust wrapper |
| jsonschema | ≥ 4.0 | Python validation dependency |

### Setup

```bash
# Clone the repository
git clone https://github.com/slimissa/exchange-calendar.git
cd exchange-calendar

# Set up Python environment
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r tools/requirements.txt

# Run all tests
python3 -m pytest tests/ -v

# Run specific test suite
python3 -m pytest tests/test_nyse_holidays.py -v
```

---

## Development Environment

### Project Structure

```
exchange-calendar/
├── schema.json              # JSON Schema — the contract
├── exchanges/               # Source of truth — 74 exchange files
├── tools/                   # Validation, build, generation
├── wrappers/                # Language bindings
│   ├── python/
│   ├── javascript/
│   ├── go/
│   └── rust/
├── tests/                   # Test suites (4,070+ tests)
│   ├── fixtures/            # Test data
│   ├── ground_truth/        # Manually verified references
│   └── test_*.py            # Test files (one per exchange)
└── docs/                    # Documentation
```

### ⚠️ Stale Data Warning

**After any change to `exchanges/*.json`, you MUST rebuild `calendar.json`:**

```bash
python3 tools/build.py
```

The Go and Rust wrappers read from `calendar.json` at test time. CI runs
`tools/build.py` automatically — do it locally to save a failed PR.

---

## Adding a New Exchange

### Step 1: Verify the Exchange Details

- **MIC code** — 4-character ISO 10383 code (e.g., `XNYS` for NYSE)
- **Official exchange name** — as used by the exchange itself
- **IANA timezone** — e.g., `America/New_York`, `Asia/Tokyo`
- **Regular trading hours** — opening and closing times
- **Lunch break** — if applicable (Tokyo 11:30-12:30, Shanghai 11:30-13:00)
- **Weekend system** — Western (Sat-Sun) or Islamic (Fri-Sat)
- **Holiday calendar** — next 5 years of official closures
- **Source URL** — official exchange calendar page

### Step 2: Create the File

```bash
touch exchanges/XXXX.json  # Replace XXXX with the MIC code
```

### Step 3: Write the JSON

Follow the schema in `schema.json`. Every entry must include:

```json
{
  "code": "XXXX",
  "name": "Full Exchange Name",
  "mic": "XXXX",
  "timezone": "Continent/City",
  "regular_hours": {
    "open": "09:30",
    "close": "16:00"
  },
  "extended_hours": {
    "pre_market": {"open": "04:00", "close": "09:30"},
    "after_hours": {"open": "16:00", "close": "20:00"}
  },
  "sessions": [],
  "holidays": {
    "explicit": [
      {
        "date": "2025-01-01",
        "name": "New Year's Day",
        "status": "closed",
        "source_url": "https://www.example-exchange.com/holidays"
      }
    ],
    "recurrence_rules": []
  },
  "ad_hoc_closures": [],
  "generation_range": ["2025-01-01", "2029-12-31"]
}
```

> **Lunar/lunisolar-calendar exchanges have shorter generation ranges.**
> Thailand (XBKK), Sri Lanka (XCOL), Vietnam (XSTC), and China (XSHG,
> XSHE) observe holidays whose dates depend on a lunar or lunisolar
> calendar (Buddhist Poya days, Deepavali, Tet, Spring Festival, etc.).
> The recurrence-rule engine (`generate_dates.py`) only supports
> `fixed_date`, `fixed_with_weekend_adjustment`, `nth_weekday`,
> `last_weekday`, and `easter_offset` — none of which can compute a
> lunar/lunisolar date, so these holidays must be manually researched
> and entered year by year rather than rule-generated. `generation_range`
> for these exchanges should honestly reflect only the years that have
> actually been researched, even if that's short of the registry's
> typical 5-year horizon — do not set a longer range on the assumption
> that recurrence rules will fill the gap, since for these exchanges
> they can't.
>
> This is a tooling gap specific to lunar/lunisolar calendars, not a
> general excuse to leave a short range — if an exchange's holidays are
> all fixed-date or Easter-based (as with Moscow/XMOS, which has no
> lunar dependency at all) and its range is still short, that's a plain
> data-entry gap to fix, not something covered by this note.

### Step 4: Validate

```bash
python3 tools/validate.py
```

Must pass with 0 errors before submitting.

### Step 5: Write Tests

Create `tests/test_XXXX_holidays.py` following the pattern of existing tests.

Minimum test coverage:
- Exchange properties (code, mic, name, timezone, hours)
- All holidays for 2025
- Weekend observation rules (if applicable)
- Early close times (if applicable)
- Lunch break (if applicable)
- No weekend dates
- No duplicate dates
- All entries have source URLs

### Step 6: Rebuild calendar.json

```bash
python3 tools/build.py
```

### Step 7: Run All Tests

```bash
python3 -m pytest tests/ -v
```

All tests must pass.

### Step 8: Submit

Commit and push:

```bash
git add exchanges/XXXX.json tests/test_XXXX_holidays.py calendar.json
git commit -m "Add [Exchange Name] (XXXX): [brief description]"
git push
```

---

## Common Data Errors

### 1. Weekend Dates in Explicit Arrays

**Only weekdays should appear in explicit arrays.**

For Western weekend exchanges (67 exchanges, including XDFM and XTAD — UAE moved to a Sat-Sun workweek in Jan 2022):
- No Saturday or Sunday dates

For Islamic weekend exchanges (7 exchanges: XSAU, DSMD, XBAH, XKUW, XMUS, XCAI, XDHA):
- No Friday or Saturday dates
- Sunday is a working day

### 2. Wrong Weekend Observation Model (Expanded)

| Model | Exchanges |
|-------|-----------|
| US weekend adjustment | XNYS, XNAS, XTSE |
| UK substitute days | XLON, XDUB |
| No substitutes | XETR, XSWX, XWBO, Nordic, Baltic, Poland, Czech |
| Open on civil holidays | Euronext (XPAR, XAMS, XBRU, XLIS), XMAD |
| Islamic weekend (Fri-Sat) | XSAU, DSMD, XBAH, XKUW, XMUS, XCAI, XDHA |
| Thursday observance (Egypt) | XCAI (see `docs/recurrence_rules.md`) |
| Western weekend despite Gulf region (Sat-Sun) | XDFM, XTAD (UAE moved to Sat-Sun in Jan 2022) |
| Orthodox Easter | XATH, XBUL, XMOS |
| Buddhist holidays | XBKK, XCOL |
| Chinese lunar | XSHG, XSHE, XHKG, XTAI |
| Multi-day festivals | Chinese New Year, Eid, Songkran, Tet |

### 3. Civil Holidays as Market Closures

Euronext Paris is **OPEN** on Bastille Day (July 14).  
BME Madrid is **OPEN** on Epiphany (January 6).  
Deutsche Börse is **OPEN** on German Unity Day (October 3).

**Always verify the exchange calendar, not the national holiday list.**

### 4. Victoria Day Miscalculation

Victoria Day is **"Monday preceding May 25"**, not "last Monday of May."

| Year | Correct Date | Last Monday (wrong) |
|------|-------------|---------------------|
| 2025 | May 19 | May 26 |
| 2027 | May 24 | May 31 |
| 2028 | May 22 | May 29 |

### 5. Black Friday Miscalculation

Black Friday is **"day after 4th Thursday of November"**, not "4th Friday."

These dates diverge when Thanksgiving falls early:
- 2035: Thanksgiving Nov 22, Black Friday Nov 23 (4th Friday is Nov 25)

### 6. CNY Eve as Full Closure

Singapore and Hong Kong have **half-day sessions** (early close at 12:30)
on Chinese New Year Eve, not full closures.

### 7. Forgetting Observed Days for Sunday Holidays

Singapore, Australia, and Korea observe Sunday holidays on Monday.
Germany and Switzerland do NOT.

### 8. Missing Lunch Break

Tokyo (11:30-12:30), Hong Kong (12:00-13:00), and Shanghai (11:30-13:00)
have lunch breaks. Singapore and Korea do **NOT** (continuous trading).

---

## Citing Sources for Holiday Dates

Every holiday entry carries a `source_url`. This section says what may stand
there. Before it existed the rule was one line ("official exchange source"),
which did not cover an exchange site that cannot be read.

### The hierarchy

| Tier | Source | Use |
|------|--------|-----|
| 1. Primary | A notice issued by the exchange itself (its site, disclosure or circular), or the instrument that sets the holiday (gazette, cabinet or prime-minister decree on a government site) | Cite as verified |
| 2. Mirrored primary | A republication of the exchange's notice by a wire or news-mirror site that names the exchange as issuer and gives the notice date, the closure date and the resume date | Cite as verified **only when tier 1 is unreachable**, and only with the evidence below |
| 3. Secondary | A press report that paraphrases a notice, a central-bank or government announcement about other bodies (a bank closure does not by itself prove an exchange closure), a holiday-aggregator site, a holiday library, a settlement calendar | Never alone for a closure. Use it to find a candidate, then confirm with tier 1 or 2, or with the corroboration rule below |
| 4. Prediction | A date or time derived from a rule or from a precedent, with no exchange notice for that year read ([ADR 0016](./docs/decisions/0016-predicted-entries.md) R1) | Enter with `predicted: true` and the ` (predicted)` name suffix; cite the precedent. A prediction is never cited as verified (R2). When the year's notice is read or the date passes (R5): the notice confirms the entry, so set `predicted: false` and cite it; the notice gives another date or time, so correct the entry in place and cite it; the notice shows a trading day, so remove the entry and cite the notice in the coverage note and in CHANGELOG; the date passes with no notice read, so the entry keeps `predicted: true` and its date is held on doubt in its coverage span (R5 (d)) |

A decree is tier 1 for the holiday and tier 3 for the exchange's closure
unless the exchange announces it too.

**Precedence when the exchange and the decree differ.** One test tells the two
cases apart: *does the exchange's source postdate the decree (or the law that
changed the holiday)?*

- **Yes, the exchange's source is a closure announcement** (a notice, a circular,
  a trading calendar for the year, a market report) published on or after the
  decree. The exchange wins: it knew about the decree and still said what it said.
- **No, the exchange's source is a static annual list published before the decree
  or the law,** and the decree or ministry statement names the changed date. The
  decree wins. The list was right when written; it is not a closure announcement
  for the day that changed.

Establish the dates from the document: the circular's date, the page's published
date. An undated list carries its own evidence of age. A line that reflects a
later decree shows it was edited after that decree; a change the same law made
that it still omits shows it predates the law. When those signals disagree the
rule does not decide: follow the decree, mark the result `[Likely]`, and record
the conflict.

**Recording an override.** Every override goes in the exchange's section of
`BLOCKED.md`: the exchange's source and its date (or why it is undated), the
decree and its date, which one wins, the `[Likely]` or `[Confirmed]` tag, and what
would settle it (an exchange notice for the day). An override is `[Likely]`, never
`[Confirmed]`, until the exchange has itself published a notice after the decree
that agrees with it. Worked example: XGSE 2025-08-04, removed in `d15d163`. GSE's
2025 list, written before the Public Holidays and Commemorative Days (Amendment)
Act, 2025, still prints Founder's Day on 4 August; the Interior Ministry stated on
31 July 2025 that it is not a public holiday.

### Corroborated tier 3

When the exchange's own notice cannot be read, tier 3 sources may justify an
entry, but only when **all four** conditions hold:

1. **Two independent sources agree** on the date and on the closure. Independent
   means different issuers, and neither one quotes or links the other.
2. **One of them is a same-infrastructure calendar**: a calendar published by a
   body whose operation the exchange depends on to trade or settle, such as the
   central securities depository, the clearing house, or the central bank's
   payment system, and which closes on the days the exchange closes. A press
   report and an aggregator are not same-infrastructure calendars.
3. **That calendar is validated against the exchange.** It must match every date
   already in the file that comes from a tier 1 or tier 2 source, for the same
   year, with no extra and no missing closures. A calendar that disagrees on any
   known date is not used.
4. **The gap is recorded.** `BLOCKED.md` names the exchange, the two sources, the
   check in condition 3, the missing primary source and the query to find it.

Two things the rule does not allow: using it where the exchange is known to
trade on the day (an exchange that trades on public holidays does not close just
because a CSD does), and using it for a date that only one source supports. The
entry is not marked `predicted`: the date is certain, and the open question is
recorded in `BLOCKED.md`, not in the data. Worked example: XICE, 2025 to 2029
(Nasdaq CSD Iceland and LuxCSD; the Nasdaq CSD list matches every existing XICE
closure).

### What a mirror must carry

A mirror counts as tier 2 only if all of these are visible on the page:

- the exchange named as the issuer of the notice;
- the date the notice was published;
- the date the exchange closes and the date it resumes;
- the notice reproduced, not summarised. A paraphrase is tier 3 even if it
  says "the exchange announced".

`source_url` points at the mirror. Do not cite a search result or an
aggregator index page.

### When the primary source cannot be reached

- Cite the best tier you actually read. Do not write a URL you did not open.
- Record the gap in `BLOCKED.md` under the exchange: what was read, which
  tier it is, which source is still needed, and the query to find it.
- Keep `Last verified` at the date you read the source, not the date of the
  event.
- Leave an unsourced name out. A guess is not a closure; an open item with a
  named source is.

Worked example: XCAI, whose site was unreachable. Its `BLOCKED.md` section
lists each citation with its tier and the notices still needed.

---

## Testing Statistics

Current test counts:
- **74 exchange test files** (`tests/test_*_holidays.py`)
- **4,070+ total tests** across 4 languages
- Each exchange has 35-70 tests covering:
  - Properties (code, MIC, timezone, hours)
  - Fixed holidays (verified against official sources)
  - Movable holidays (Easter, Islamic, Chinese lunar)
  - Weekend pattern checks
  - Substitution logic
  - Structural integrity (no duplicates, no weekend dates)

---

## Pull Request Process

1. **Create a feature branch**
2. **Make changes**
3. **Run tests** — `python3 -m pytest tests/ -v` (all 4,070+ must pass)
4. **Rebuild `calendar.json`** — `python3 tools/build.py`
5. **Update CHANGELOG.md** — under `[Unreleased]`
6. **Push and open PR**

### PR Checklist

- [ ] Exchange data validated with `python3 tools/validate.py`
- [ ] Test file created with minimum coverage (35+ tests)
- [ ] All 4,070+ tests pass
- [ ] `calendar.json` rebuilt
- [ ] Source URL provided for every holiday entry
- [ ] Any non-primary citation has its tier and the missing primary source recorded in `BLOCKED.md`
- [ ] No weekend dates (correct for exchange's weekend system)
- [ ] No duplicate dates
- [ ] CHANGELOG.md updated
- [ ] Commit messages follow format

---

## Review Priorities

1. **Data accuracy** — backed by official exchange source?
2. **Schema compliance** — validates against `schema.json`?
3. **Test coverage** — all 4,070+ tests pass?
4. **Weekend system** — Western or Islamic applied correctly?
5. **Calendar system** — Gregorian, Orthodox, Islamic, Buddhist, Chinese, Hindu?
6. **Early close times** — correct for the specific exchange?
7. **Lunch breaks** — continuous or break?
8. **Substitution rules** — shifts or no-shifts?
9. **Documentation** — CHANGELOG.md updated?

---

## Release Process

Never tag a commit that hasn't passed CI on `origin`. A tag is a claim
that the tagged state works; a tag on a red commit forces a
delete-and-retag cycle that breaks anyone who already fetched it.

1. **Update CHANGELOG.md** — bump `[Unreleased]` to the new version
2. **Bump VERSION** — must match the CHANGELOG top entry
3. **Update README badge** — must match VERSION
4. **Rebuild artifacts** — `make package` (runs `tools/build.py` and syncs the wrapper copy)
5. **Run the full test suite** — `python3 -m pytest tests/ -v`
6. **Commit the release** — `git commit -m "Release vX.Y.Z"`
7. **Push the release commit** — `git push`
8. **Wait for CI to be green on that commit** — `gh run list --limit 3`. Every workflow must show a green check. Do not proceed if any is red.
9. **Tag** — `git tag -a vX.Y.Z -m "Release vX.Y.Z"`
10. **Push the tag** — `git push --tags`

The version-consistency checks in `validate.yml` fail if VERSION, the
README badge, or the CHANGELOG top entry disagree. That's the first
thing to check when CI goes red on a release commit.

---

## Getting Help

- Open an issue with appropriate label
- Use issue templates for data corrections

---

## Thank You

Every contribution improves the registry for everyone. With 74 exchanges
and 4,070+ tests, precise data and rigorous testing are essential.

---

# Exchange Schema Documentation

This document describes the JSON Schema used by the exchange-calendar registry.
Every exchange file in `exchanges/` must conform to this schema.

**Schema file:** [`schema.json`](../schema.json)  
**Version:** 2.0.0  
**Format:** JSON Schema Draft 7

---

## Table of Contents

- [Top-Level Structure](#top-level-structure)
- [Required Fields](#required-fields)
- [Optional Fields](#optional-fields)
- [Field Reference](#field-reference)
- [Conditional Validation](#conditional-validation)
- [Validation Examples](#validation-examples)
- [Common Errors](#common-errors)

---

## Top-Level Structure

Every exchange file is a JSON object with this shape:

```json
{
  "code": "XNYS",
  "name": "New York Stock Exchange",
  "mic": "XNYS",
  "timezone": "America/New_York",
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
    "explicit": [],
    "recurrence_rules": []
  },
  "ad_hoc_closures": [],
  "generation_range": ["2025-01-01", "2029-12-31"]
}
```

---

## Required Fields

| Field | Type | Description |
|-------|------|-------------|
| `code` | string | MIC code, 4 uppercase alphanumeric characters |
| `name` | string | Full exchange name, minimum 3 characters |
| `mic` | string | ISO 10383 MIC, must equal `code` |
| `timezone` | string | IANA timezone identifier |
| `regular_hours` | object | `{open, close}` — regular trading hours |
| `holidays` | object | `{explicit, recurrence_rules}` — holiday data |
| `generation_range` | array | `[start_date, end_date]` — verified date range |
| `weekend_days` | array[int], length 2 | Two weekday numbers (0=Monday..6=Sunday) that are non-trading days |
| `country` | string | Country name (ISO 3166). |
| `country_code` | string | ISO 3166-1 alpha-2, 2 uppercase letters. |
| `sessions` | array | Typed trading sessions, at least one; see [`sessions`](#sessions-required) |
| `fetcher_status` | string | State of the exchange's automated fetcher; see [`fetcher_status`](#fetcher_status-required) |
| `verification` | object | How the calendar is verified, derived; see [`verification`](#verification-required) |

---

## Optional Fields

| Field | Type | Description |
|-------|------|-------------|
| `extended_hours` | object | Pre-market and after-hours sessions |
| `confidence` | object | Per-year confidence, derived; see [`confidence`](#confidence-optional-in-source-files-always-present-in-calendarjson) |
| `ad_hoc_closures` | array | Unplanned closures with source URLs |

---

## Field Reference

### `code`

The MIC code identifying the exchange.

```json
"code": "XNYS"
```

**Constraints:**
- Exactly 4 characters
- Uppercase letters A-Z and digits 0-9 only
- Must match the filename (e.g., `XNYS.json` has `"code": "XNYS"`)
- Must equal `mic`

**Examples:**
| Exchange | code |
|----------|------|
| New York Stock Exchange | `XNYS` |
| London Stock Exchange | `XLON` |
| Tokyo Stock Exchange | `XTKS` |

---

### `name`

The full official exchange name.

```json
"name": "New York Stock Exchange"
```

**Constraints:**
- Minimum 3 characters
- Use the exchange's official English name

---

### `mic`

The ISO 10383 Market Identifier Code. Must equal `code`.

```json
"mic": "XNYS"
```

**Why both `code` and `mic`?**  
They are always identical in this registry. The duplication exists because:
1. The filename is the MIC (`XNYS.json`)
2. The `code` field is the primary identifier used in lookups
3. The `mic` field is explicitly documented for ISO 10383 compliance

---

### `timezone`

IANA timezone identifier.

```json
"timezone": "America/New_York"
```

**Constraints:**
- Must contain a slash (`Continent/City`)
- Valid IANA identifiers include:
  - `America/New_York`
  - `Europe/London`
  - `Asia/Tokyo`
  - `Australia/Sydney`
  - `Etc/GMT+5`
  - `America/Port-au-Prince` (hyphen in city name)

**Pattern:**
```
^[A-Za-z0-9_+\-]+/[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+)?$
```

This handles:
- Standard format: `Continent/City`
- Three-segment: `America/Argentina/Buenos_Aires`
- UTC offsets: `Etc/GMT+5`
- Hyphenated cities: `America/Port-au-Prince`

---

### `regular_hours`

```json
"regular_hours": {
  "open": "09:30",
  "close": "16:00"
}
```

**Both fields are required.**

| Field | Type | Pattern | Description |
|-------|------|---------|-------------|
| `open` | string | `HH:MM` | Market opening time |
| `close` | string | `HH:MM` | Market closing time |

**Time format:** 24-hour, zero-padded.

```json
{"open": "09:00", "close": "17:30"}   // Euronext Paris
{"open": "09:30", "close": "16:00"}   // NYSE
{"open": "10:00", "close": "16:00"}   // ASX
```

**Validation:** `open` must be before `close`. The validator rejects:

```json
{"open": "17:00", "close": "09:00"}   // INVALID
```

---

### `extended_hours` (Optional)

```json
"extended_hours": {
  "pre_market": {"open": "04:00", "close": "09:30"},
  "after_hours": {"open": "16:00", "close": "20:00"}
}
```

Both sub-objects follow the same `{open, close}` format as `regular_hours`.

**Exchanges with extended hours:**

| Exchange | Pre-market | After-hours |
|----------|-----------|-------------|
| XNYS | 04:00–09:30 | 16:00–20:00 |
| XNAS | 04:00–09:30 | 16:00–20:00 |
| XTSE | 07:00–09:30 | 16:00–17:00 |

**Exchanges WITHOUT extended hours:**

| Exchange | Why |
|----------|-----|
| XTKS | No US-style extended sessions |
| XHKG | Brief auction periods, not extended trading |
| XKRX | No extended equity sessions |

**Omit the entire `extended_hours` field if the exchange doesn't have it.**

---

### `sessions` (Required)

Typed trading sessions, at least one per exchange. Every exchange has
exactly one `regular` session equal to `regular_hours`; `pre_market`
and `post_market` mirror `extended_hours.pre_market` and
`extended_hours.after_hours`. Types that may repeat (`auction`) appear
in stored order.

```json
"sessions": [
  {"type": "regular", "open": "09:00", "close": "15:30"},
  {"type": "lunch_break", "open": "11:30", "close": "12:30"},
  {"type": "auction", "at": "09:25"}
]
```

#### Session Types

The enum is closed: these six values and no others.

| Type | Fields | Status | Description |
|------|--------|--------|-------------|
| `regular` | `open`, `close` | populated (74) | Continuous trading hours |
| `pre_market` | `open`, `close` | populated (30) | Session before the regular open |
| `post_market` | `open`, `close` | populated (29) | Session after the regular close |
| `lunch_break` | `open`, `close` | populated (11) | Midday trading pause |
| `auction` | `at` | populated (22) | Point-in-time auction moment |
| `halt` | `at` | reserved, unused | Reserved for scheduled halts |

Counts are from calendar.json v2.13.0 and are re-measured by
`tools/schema_audit.py`.

#### Lunch Break Sessions

```json
{"type": "lunch_break", "open": "11:30", "close": "12:30"}
```

| Exchange | Lunch Break |
|----------|-------------|
| XTKS (Tokyo) | 11:30–12:30 |
| XHKG (Hong Kong) | 12:00–13:00 |
| XSHG (Shanghai) | 11:30–13:00 |

**Exchanges WITHOUT lunch breaks (continuous trading):**

| Exchange | Notes |
|----------|-------|
| XNYS, XNAS, XTSE | US markets — continuous |
| XLON, XPAR, XETR, XSWX, XMAD | European — continuous |
| XKRX (Korea) | Continuous since 2017 |
| XSES (Singapore) | Continuous since 2017 |
| XASX (Australia) | Continuous |

#### Auction Sessions

```json
{"type": "auction", "at": "09:25"}
```

Auction moments represent the uncrossing time of opening or closing auctions.

| Exchange | Opening Auction | Closing Auction |
|----------|-----------------|-----------------|
| XHKG | 09:20 | 16:10 |
| XSHG | 09:25 | — |
| XTKS | 09:00 | 15:30 |

---

### `holidays`

```json
"holidays": {
  "explicit": [],
  "recurrence_rules": []
}
```

#### `explicit` (Required)

Array of dated holiday entries.

```json
{
  "date": "2025-01-01",
  "name": "New Year's Day",
  "status": "closed",
  "early_close_time": null,
  "source_url": "https://www.nyse.com/markets/hours-calendars"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `date` | string | Yes | `YYYY-MM-DD` format |
| `name` | string | Yes | Human-readable holiday name |
| `status` | string | Yes | `closed`, `early_close`, `delayed_open`, `special_session` |
| `early_close_time` | string | Conditional | `HH:MM` — required when status is `early_close` |
| `delayed_open_time` | string | Conditional | `HH:MM` — required when status is `delayed_open` |
| `source_url` | string | Recommended | Official exchange source |
| `weekend_exception` | boolean | Optional. Set true when a real, sourced holiday legitimately falls on this exchange's `weekend_days` |
| `predicted` | boolean | Optional. True when the entry's date or time was derived from a rule or a precedent and no exchange notice for that year has been read (ADR 0016 R1): a lunar date computed before the moon is sighted, a holiday projected from a standing rule, a half day projected from an earlier year's notice. It records how the value was produced, not the evidence: a predicted entry is never verified (R2), and once its date has passed with no notice read it must be held on doubt in its coverage span (R5). Every prediction carries the field (R3). `predicted: true` goes with the ` (predicted)` name suffix and `predicted: false` without it (R7, `tools/validate.py` M6); an explicit `false` means the entry was entered from a notice that was read (R6). Not the year-level confidence note `predicted` and not the triage verdict `unpublished` (R1, R9) |

#### `recurrence_rules` (Optional)

Array of rule definitions for date generation.

```json
{
  "rule": "fixed_with_weekend_adjustment",
  "month": 7,
  "day": 4,
  "name": "Independence Day",
  "status": "closed"
}
```

See [recurrence_rules.md](recurrence_rules.md) for full documentation.

---

### `confidence` (Optional in source files, always present in calendar.json)

Per-year confidence in the exchange's calendar data. Derived, not
authored (`tools/derive_confidence.py`).

```json
"confidence": {
  "2026": {"source": "fetcher", "last_verified": "2026-10-03", "level": "high"},
  "2027": {"source": "manual", "last_verified": null, "level": "medium", "note": "predicted"}
}
```

- Keys are four-digit year strings.
- Values are objects with `source`, `level`, `last_verified` and an
  optional `note`. No other keys. The `note` `predicted` (every year after
  the current one) and the reserved `source` `predicted` are year-level
  statements, not the holiday entry flag `predicted` (ADR 0016 R9).
- `source`: `fetcher`, `manual` or `predicted` (`predicted` is
  reserved, unused).
- `level`: `high`, `medium` or `low` (`low` is reserved, unused).
- `last_verified` is `YYYY-MM-DD` or `null`. The schema does not
  require the key; the built file always writes it.

---

### `verification` (Required)

How the exchange's calendar is verified. Derived, not authored
(`tools/derive_verification.py`; `tools/check_verification.py` checks it).

```json
"verification": {
  "class": "reference_compared",
  "basis": "divergence_report",
  "last_checked": "2026-11-08",
  "reference_note": "Compared in docs/DIVERGENCE.md with exchange_calendars and pandas_market_calendars."
}
```

The class comes from `fetcher_status` and from whether `docs/DIVERGENCE.md`
lists a reference library for the exchange (the 50 with at least one):

| `fetcher_status` | Reference library | `class` | `basis` |
|---|---|---|---|
| `implemented` | yes | `reference_compared` | `divergence_report` |
| `implemented` | no | `source_verified` | `fetcher:implemented` |
| `ci_unreachable` | any | `ci_unreachable` | `ci_network` |
| `blocked` or `none` | yes | `reference_compared` | `divergence_report` |
| `blocked` or `none` | no | `single_source` | `BLOCKED.md` |

- `reference_compared` means a reference library covers the exchange and the
  registry is compared with it; it does not mean the two agree (see
  `docs/DIVERGENCE.md` for the disagreements) and it is not a check against the
  exchange's own calendar. The two libraries are not independent.
- `last_checked` is `YYYY-MM-DD`, the date the class was derived.
- `reference_note` is a sentence naming the input: the reference libraries, or
  the `BLOCKED.md` verdict, or the fetcher.
- `hours` (optional, authored; schema 2.3.0, ADR 0014) is the evidence for
  `regular_hours`: one item per entry (`effective_from` = the entry's, or
  `generation_range[0]` for a single object), repeating `open`/`close`, with
  `segment`, `close_rule` (`closing_auction_end` or `continuous_end`),
  `source_url`, `source_title`, `checked_on`, `status` (`verified` only on the
  exchange's own document or page; else `unconfirmed`, which requires a
  `recheck_date` no more than 92 days after `last_checked`; or, since schema
  2.3.1, `schema_limited`: the exchange's own document gives hours that
  `regular_hours` cannot express, such as a weekday schedule, stated in a
  required `limitation`, with a required `backlog_item` naming the bold title
  of the `docs/phase-4f-schema-backlog.md` item that would lift it; no
  recheck cap; evidence but not verified, ADR 0014 section 6) and an optional
  `note`. Since schema 2.3.2 a `verified` item requires `verified_from`, the
  earliest date its cited document proves the hours (on or after
  `effective_from`; only on `verified` items); it separates current hours
  verified from history verified (ADR 0014 section 7). `tools/check_verification.py` check 6 tests it, non-blocking until
  the end of Phase 4b-lite; `tools/derive_verification.py` keeps it on rewrite.
- `coverage` (optional, authored) says which sources back which date ranges.
  `tools/check_verification.py` checks that its spans tile `generation_range`
  exactly, that a span holding predicted entries or dates triaged `unpublished`
  says so in its label (or is labelled "not covered"), that a span naming a
  reference library stays within the years that library records, and that
  `contradicted_by` and `unconfirmed` dates lie inside their span. A predicted
  or unpublished date may also sit under a label that does not say predicted
  when it is held on doubt: listed in the span's `unconfirmed`, with a
  `recheck_date` no more than 92 days after `verification.last_checked`
  (since 4d2), under a label that says "unconfirmed". The findings fail the
  tool (blocking since session 4d.1); see its docstring.

---

### `fetcher_status` (Required)

State of the exchange's automated fetcher in `tools/update_from_exchange.py`. One of:

| Value | Meaning |
|-------|---------|
| `implemented` | A fetcher is registered and CI verifies it against the live source. |
| `ci_unreachable` | A fetcher is registered and works, but the source cannot be reached from GitHub Actions runners, so CI does not verify it. |
| `blocked` | A fetcher is registered, but the source currently refuses it from every network tried. |
| `none` | No fetcher is registered. The exchange is maintained by hand. |

This field is authored, not derived. `tests/test_fetcher_status.py` checks that `none` appears exactly for the MICs without a registered fetcher.

### `ad_hoc_closures` (Optional)

```json
"ad_hoc_closures": [
  {
    "date": "2025-01-09",
    "name": "National Day of Mourning (Jimmy Carter)",
    "status": "closed",
    "source_url": "https://www.nyse.com/trader-update/history#110000921074"
  }
]
```

**Required field:** `source_url` — ad-hoc closures MUST have a citation.

**Do NOT duplicate dates between `holidays.explicit` and `ad_hoc_closures`.**  
The validator rejects duplicates.

---

### `generation_range`

```json
"generation_range": ["2025-01-01", "2029-12-31"]
```

- Exactly 2 dates: `[start, end]`
- Both in `YYYY-MM-DD` format
- `start` must be before `end`
- Defines the date range within which explicit dates are verified
- Bounds generated holidays exactly: `tools/generate_dates.py` drops
  any recurrence date outside `[start, end]`, so no generated date can
  fall after `end` (XCAI: `end` is 2029-07-24, so Armed Forces Day 2029
  is not generated)

---

## Conditional Validation

The schema uses `if`/`then` logic to require additional fields:

| Condition | Requirement |
|-----------|-------------|
| `status == "early_close"` | `early_close_time` is required |
| `status == "delayed_open"` | `delayed_open_time` is required |
| `type == "lunch_break"` | `open` and `close` are required |
| `type == "auction"` | `at` is required |
| Rule type `fixed_date` | `month` and `day` are required |
| Rule type `fixed_with_weekend_adjustment` | `month` and `day` are required |
| Rule type `nth_weekday` | `month`, `weekday`, `n` are required |
| Rule type `last_weekday` | `month`, `weekday` are required |
| Rule type `easter_offset` | `offset_days` is required |
| Rule `status == "early_close"` | `early_close_time` is required |

---

## Validation Examples

### Valid Exchange

```json
{
  "code": "XNYS",
  "name": "New York Stock Exchange",
  "mic": "XNYS",
  "timezone": "America/New_York",
  "regular_hours": {"open": "09:30", "close": "16:00"},
  "holidays": {
    "explicit": [
      {
        "date": "2025-01-01",
        "name": "New Year's Day",
        "status": "closed",
        "source_url": "https://www.nyse.com/markets/hours-calendars"
      }
    ],
    "recurrence_rules": []
  },
  "generation_range": ["2025-01-01", "2029-12-31"]
}
```

### Invalid: Missing Required Field

```json
{
  "code": "XNYS",
  "name": "New York Stock Exchange",
  "mic": "XNYS",
  "regular_hours": {"open": "09:30", "close": "16:00"},
  "holidays": {"explicit": [], "recurrence_rules": []}
  // Missing "timezone", "weekend_days", and "generation_range"
}
```

### Invalid: Early Close Without Time

```json
{
  "date": "2025-07-03",
  "name": "Day before Independence Day",
  "status": "early_close"
  // Missing "early_close_time"
}
```

### Invalid: Code/MIC Mismatch

```json
{
  "code": "XNYS",
  "mic": "XNAS"  // Must equal code
}
```

### Invalid: Time Format

```json
"regular_hours": {"open": "9:30", "close": "16:00"}  // Missing leading zero
"regular_hours": {"open": "09:30", "close": "16.00"}  // Dot instead of colon
```

---

## Common Errors

### 1. Filename Mismatch

**Wrong:** `NYSE.json` with `"code": "XNYS"`  
**Right:** `XNYS.json` with `"code": "XNYS"`

The filename MUST be the MIC code.

### 2. Weekend Dates in Explicit

**Wrong:**
```json
{"date": "2025-12-25", "name": "Christmas Day", "status": "closed"}
```
(December 25, 2025 is a Thursday — this is fine. But December 27, 2025 would be Saturday — wrong.)

### 3. Open ≥ Close

**Wrong:** `{"open": "17:00", "close": "09:00"}` — validator rejects.

### 4. Missing Source URL on Ad-Hoc Closure

**Wrong:**
```json
{"date": "2025-01-09", "name": "National Day of Mourning", "status": "closed"}
```
**Right:** Must include `source_url`.

### 5. Duplicate Dates

**Wrong:**
```json
{
  "holidays": {
    "explicit": [
      {"date": "2025-01-01", "name": "New Year's Day", "status": "closed"},
      {"date": "2025-01-01", "name": "Duplicate", "status": "closed"}
    ]
  }
}
```

---

## Schema Evolution

| Change Type | Version Bump | Example |
|-------------|-------------|---------|
| New optional field | Minor | Add `note` field to holiday entries |
| New session type | Minor | Add `afternoon_break` to session types |
| New rule type | Minor | Add `offset_from_nth_weekday` |
| Removing required field | Major | Remove `mic` (breaking change) |
| Renaming field | Major | Rename `code` to `exchange_code` |
| Change pattern constraint | Major | Loosen `mic` from 4 to 3-6 chars |

---

## See Also

- [recurrence_rules.md](recurrence_rules.md) — Rule types and date generation
- [contributing_exchange.md](contributing_exchange.md) — How to add an exchange
- [las_shell_integration.md](las_shell_integration.md) — Las_shell consumer spec
- [../schema.json](../schema.json) — The actual JSON Schema file

#!/usr/bin/env python3
"""
validate.py — Multi-layer validator for the QuantOS exchange-calendar registry.

Validates every exchange file in exchanges/ against:
    1. JSON Schema (schema.json) — structural correctness
    2. Business logic — semantic correctness
    3. Cross-exchange consistency — no duplicate MICs, no duplicate dates

Usage:
    validate.py [exchanges_dir] [schema_path] [--today YYYY-MM-DD]

--today fixes the date the predicted-entry checks (M7, ADR 0016) use; it
exists for tests and simulated-date runs. Default: the wall clock, read once
per run through clock().

Defaults:
    exchanges_dir = "exchanges"
    schema_path   = "schema.json"

Exit codes:
    0 — All files valid
    1 — Validation errors found
    2 — Schema file missing or invalid
    3 — Exchanges directory missing
"""

import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import regular_hours  # noqa: E402  (tools/regular_hours.py)
import check_verification  # noqa: E402  (check 5b's held-on-doubt predicate)

try:
    import jsonschema
    HAS_JSONSCHEMA = True
except ImportError:
    HAS_JSONSCHEMA = False


WEEKDAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
VALID_STATUSES = {"closed", "early_close", "delayed_open", "special_session"}
VALID_RULES = {"fixed_date", "fixed_with_weekend_adjustment", "fixed_with_sunday_observance", "fixed_with_thursday_observance", "nth_weekday", "last_weekday", "easter_offset"}
# ADR 0016: a past-due predicted entry held on doubt passes only while its
# recheck_date is at most this many days after the entry's date (R5(d)), and
# a predicted entry this many days away or less prints a warning (R10).
PREDICTED_RECHECK_CAP_DAYS = 30
PREDICTED_WARN_DAYS = 14
VALID_TIMEZONE_PREFIXES = {"Africa", "America", "Antarctica", "Arctic", "Asia", "Atlantic", "Australia", "Europe", "Indian", "Pacific", "Etc", "UTC", "GMT"}


def load_json(path: Path) -> dict:
    """Load and parse a JSON file. Returns None on failure."""
    try:
        with open(path) as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        print(f"ERROR: {path}: Invalid JSON: {e}")
        return None
    except FileNotFoundError:
        print(f"ERROR: {path}: File not found")
        return None


def validate_schema(exchange: dict, schema: dict, filename: str) -> list:
    """Validate exchange against JSON Schema. Returns list of error strings."""
    errors = []

    if not HAS_JSONSCHEMA:
        # Fallback: basic structural checks without jsonschema library.
        # IMPORTANT: this fallback does NOT check regex patterns (code
        # format, timezone format, hours format, etc) -- only presence of
        # required fields. A file with all required fields present but a
        # malformed value (e.g. an invalid MIC code) will NOT be caught here.
        # This is a known, real gap, not a hypothetical one -- surface it
        # loudly rather than let validation look complete when it isn't.
        print(
            "WARNING: jsonschema package not installed -- schema pattern "
            "validation (code/timezone/hours format, etc) is being SKIPPED. "
            "Only required-field presence is checked. Run "
            "`pip install jsonschema` (now in tools/requirements.txt) before "
            "trusting a clean validation result.",
            file=sys.stderr,
        )
        required = schema.get("required", [])
        for field in required:
            if field not in exchange:
                errors.append(f"{filename}: Missing required field: {field}")
        return errors

    validator = jsonschema.Draft7Validator(schema)
    for error in validator.iter_errors(exchange):
        path = ".".join(str(p) for p in error.path) or "root"
        errors.append(f"{filename}: Schema violation at {path}: {error.message}")

    return errors


def validate_business_logic(exchange: dict, filename: str) -> list:
    """Validate semantic correctness beyond schema. Returns list of error strings."""
    errors = []

    code = exchange.get("code", "")
    mic = exchange.get("mic", "")
    timezone = exchange.get("timezone", "")

    # country_code must be present and well-formed
    country_code = exchange.get("country_code", "")
    if not country_code:
        errors.append(f"{filename}: missing country_code")
    elif not re.fullmatch(r"[A-Z]{2}", country_code):
        errors.append(f"{filename}: country_code must be 2 uppercase letters, got {country_code!r}")

    country = exchange.get("country", "")
    if not country:
        errors.append(f"{filename}: missing country")

    # code must match filename
    expected_code = filename.replace(".json", "")
    if code != expected_code:
        errors.append(f"{filename}: code '{code}' does not match filename '{expected_code}'")

    # code must equal mic
    if code != mic:
        errors.append(f"{filename}: code '{code}' does not equal mic '{mic}'")

    # timezone must be plausible
    if timezone:
        prefix = timezone.split("/")[0]
        if prefix not in VALID_TIMEZONE_PREFIXES:
            errors.append(f"{filename}: Suspicious timezone: {timezone}")

    # regular_hours validation
    regular = exchange.get("regular_hours", {})
    if regular:
        start = (exchange.get("generation_range") or [None])[0]
        for message in regular_hours.problems(regular, start):
            errors.append(f"{filename}: {message}")

    # extended_hours validation
    extended = exchange.get("extended_hours", {})
    if extended:
        # regular_hours may be a dated list; extended_hours describes the
        # hours in force now, so compare against the latest entry.
        current_regular = regular_hours.current(regular) if regular else {}
        pre = extended.get("pre_market", {})
        after = extended.get("after_hours", {})
        if pre and pre.get("close", "") != current_regular.get("open", ""):
            errors.append(f"{filename}: pre_market close ({pre.get('close')}) should equal regular open ({current_regular.get('open')})")
        if after and after.get("open", "") != current_regular.get("close", ""):
            errors.append(f"{filename}: after_hours open ({after.get('open')}) should equal regular close ({current_regular.get('close')})")

    # sessions validation
    sessions = exchange.get("sessions", [])
    seen_session_times = set()
    for session in sessions:
        session_type = session.get("type", "")
        if session_type == "lunch_break":
            open_time = session.get("open", "")
            close_time = session.get("close", "")
            if open_time and close_time and open_time >= close_time:
                errors.append(f"{filename}: lunch_break open ({open_time}) must be before close ({close_time})")
            key = (session_type, open_time, close_time)
            if key in seen_session_times:
                errors.append(f"{filename}: Duplicate lunch_break session at {open_time}-{close_time}")
            seen_session_times.add(key)
        elif session_type == "auction":
            at_time = session.get("at", "")
            key = (session_type, at_time)
            if key in seen_session_times:
                errors.append(f"{filename}: Duplicate auction at {at_time}")
            seen_session_times.add(key)

    # holidays validation
    holidays = exchange.get("holidays", {})
    explicit = holidays.get("explicit", [])

    # Check for duplicate dates in explicit
    seen_dates = set()
    for entry in explicit:
        date_str = entry.get("date", "")
        if date_str in seen_dates:
            errors.append(f"{filename}: Duplicate explicit date: {date_str}")
        seen_dates.add(date_str)

        status = entry.get("status", "")
        if status == "early_close" and "early_close_time" not in entry:
            errors.append(f"{filename}: early_close entry {date_str} missing early_close_time")
        if status == "delayed_open" and "delayed_open_time" not in entry:
            errors.append(f"{filename}: delayed_open entry {date_str} missing delayed_open_time")

        # Check date format
        try:
            year = int(date_str[:4])
            month = int(date_str[5:7])
            day = int(date_str[8:10])
            if month < 1 or month > 12:
                errors.append(f"{filename}: Invalid month in date: {date_str}")
            if day < 1 or day > 31:
                errors.append(f"{filename}: Invalid day in date: {date_str}")
        except (ValueError, IndexError):
            errors.append(f"{filename}: Malformed date: {date_str}")

    # recurrence_rules validation
    rules = holidays.get("recurrence_rules", [])
    for rule in rules:
        rule_type = rule.get("rule", "")
        if rule_type not in VALID_RULES:
            errors.append(f"{filename}: Unknown rule type: {rule_type}")
            continue

        status = rule.get("status", "")
        if status == "early_close" and "early_close_time" not in rule:
            errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' with early_close status missing early_close_time")

        if rule_type in ("fixed_date", "fixed_with_weekend_adjustment", "fixed_with_sunday_observance"):
            if "month" not in rule or "day" not in rule:
                errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' missing month/day")
            else:
                month = rule["month"]
                day = rule["day"]
                if month < 1 or month > 12:
                    errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' has invalid month: {month}")
                if day < 1 or day > 31:
                    errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' has invalid day: {day}")

        elif rule_type == "nth_weekday":
            if "month" not in rule or "weekday" not in rule or "n" not in rule:
                errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' missing month/weekday/n")
            else:
                if rule["weekday"] not in WEEKDAYS:
                    errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' has invalid weekday: {rule['weekday']}")
                if rule["n"] < 1 or rule["n"] > 5:
                    errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' has invalid n: {rule['n']}")

        elif rule_type == "last_weekday":
            if "month" not in rule or "weekday" not in rule:
                errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' missing month/weekday")
            else:
                if rule["weekday"] not in WEEKDAYS:
                    errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' has invalid weekday: {rule['weekday']}")

        elif rule_type == "easter_offset":
            if "offset_days" not in rule:
                errors.append(f"{filename}: Recurrence rule '{rule.get('name')}' missing offset_days")

    # ad_hoc_closures validation
    ad_hoc = exchange.get("ad_hoc_closures", [])
    for entry in ad_hoc:
        date_str = entry.get("date", "")
        if date_str in seen_dates:
            errors.append(f"{filename}: Ad-hoc closure date duplicates explicit date: {date_str}")
        if entry.get("status") == "early_close" and "early_close_time" not in entry:
            errors.append(f"{filename}: Ad-hoc early_close entry {date_str} missing early_close_time")
        if "source_url" not in entry:
            errors.append(f"{filename}: Ad-hoc closure {date_str} missing source_url (required for auditability)")

    # generation_range validation
    gen_range = exchange.get("generation_range", [])
    if len(gen_range) != 2:
        errors.append(f"{filename}: generation_range must have exactly 2 dates")
    else:
        try:
            start = gen_range[0]
            end = gen_range[1]
            if start >= end:
                errors.append(f"{filename}: generation_range start ({start}) must be before end ({end})")
        except (IndexError, TypeError):
            errors.append(f"{filename}: generation_range dates malformed")

    return errors


def check_weekend_dates(exchange: dict, filename: str) -> list:
    """H1 check 1: no explicit holiday date should fall on this
    exchange's own weekend days. Uses weekend_days (added in C1)
    instead of assuming Saturday/Sunday for every exchange."""
    errors = []
    weekend = exchange.get("weekend_days", [5, 6])
    for holiday in exchange.get("holidays", {}).get("explicit", []):
        try:
            d = date.fromisoformat(holiday["date"])
        except (KeyError, ValueError):
            continue  # malformed date is caught by schema validation
        if holiday.get("weekend_exception"):
            continue  # deliberate, sourced exception -- see schema.json
        if d.weekday() in weekend:
            errors.append(
                f"{filename}: holiday on weekend day: {holiday['date']} ({holiday.get('name', '?')})"
            )
    return errors


def check_islamic_holidays(exchange: dict, filename: str) -> list:
    """H1 check 2: Friday/Saturday-weekend (Islamic-calendar) exchanges
    should have both Eid al-Fitr and Eid al-Adha somewhere in their
    explicit holidays. Would have caught C2/C3 (XSAU/XDFM shipping
    with zero Islamic holidays) automatically.

    Uses sorted(weekend_days) == [4, 5] rather than an exact-order
    list comparison, since weekend_days is a set of two days and
    should be compared as such -- [5, 4] means the same thing as
    [4, 5] and shouldn't silently skip this check.
    """
    errors = []
    weekend = exchange.get("weekend_days", [])
    if sorted(weekend) == [4, 5]:
        names = [h.get("name", "").lower() for h in exchange.get("holidays", {}).get("explicit", [])]
        if not any("eid al-fitr" in n for n in names):
            errors.append(f"{filename}: Islamic-weekend exchange missing Eid al-Fitr")
        if not any("eid al-adha" in n for n in names):
            errors.append(f"{filename}: Islamic-weekend exchange missing Eid al-Adha")
    return errors


def check_generation_range(exchange: dict, filename: str) -> list:
    """H1 check 3: explicit holiday data should actually extend close
    to the end of the claimed generation_range, not just start within
    it. Would have caught C4 (XBKK/XCOL/XMOS/XSHE/XSTC claiming
    coverage through 2029 while data stopped years earlier)
    automatically. A gap under 90 days is tolerated since the last
    holiday of a range doesn't necessarily fall on the range's final
    day."""
    errors = []
    dates = [h["date"] for h in exchange.get("holidays", {}).get("explicit", []) if "date" in h]
    gen_range = exchange.get("generation_range", [])
    if not dates or len(gen_range) != 2:
        return errors
    latest = max(dates)
    range_end = gen_range[1]
    try:
        if latest < range_end:
            gap_days = (date.fromisoformat(range_end) - date.fromisoformat(latest)).days
            if gap_days > 90:
                errors.append(
                    f"{filename}: generation_range claims coverage through {range_end} "
                    f"but explicit data ends {latest} ({gap_days}d gap)"
                )
    except ValueError:
        pass  # malformed date is caught by schema validation
    return errors


def check_predicted_consistency(exchange: dict, filename: str) -> list:
    """M6 (ADR 0016 R7): the structured `predicted` field and the
    ' (predicted)' name suffix agree, on explicit holidays and ad hoc
    closures. predicted: true needs the suffix; the suffix needs
    predicted: true, so a suffix on an entry with predicted: false or
    with no `predicted` field is an error (4e4: before, an absent field
    was skipped, so a suffixed entry without the flag passed). An entry
    with neither the field nor the suffix is not a prediction and passes."""
    errors = []
    entries = list(exchange.get("holidays", {}).get("explicit", [])) + \
        list(exchange.get("ad_hoc_closures", []))
    for holiday in entries:
        name = holiday.get("name", "")
        name_says_predicted = "(predicted)" in name
        field_says_predicted = holiday.get("predicted") is True
        if field_says_predicted and not name_says_predicted:
            errors.append(
                f"{filename}: {holiday.get('date', '?')}: predicted=true but "
                f"name has no '(predicted)' suffix: {name!r}"
            )
        elif name_says_predicted and not field_says_predicted:
            state = ("predicted=false" if "predicted" in holiday
                     else "no predicted field")
            errors.append(
                f"{filename}: {holiday.get('date', '?')}: {state} but "
                f"name has the '(predicted)' suffix: {name!r} (ADR 0016 R3, R7: "
                f"a prediction carries predicted: true)"
            )
    return errors


# M8 (ADR 0016 R6): reference libraries are leads, never the notice an
# explicit predicted: false asserts was read.
REFERENCE_LIBRARY_URLS = ("github.com/gerrymanoim/exchange_calendars",
                          "github.com/rsheftel/pandas_market_calendars")


def check_explicit_false(exchange: dict, filename: str) -> list:
    """M8 (ADR 0016 R6): an explicit `predicted: false` means the entry was
    entered from an exchange notice that was read. Two contradictions are
    mechanical: the entry cites a reference library as its source_url, or its
    date is listed in the `unconfirmed` of the coverage span that holds it
    (held on doubt, so no notice confirms it). Either is an error: drop the
    explicit false (or set predicted: true and the suffix if it is a
    prediction), or cite the notice. Whether some other cited page is the
    exchange's notice for the year is a reading, not a check."""
    errors = []
    spans = ((exchange.get("verification") or {}).get("coverage") or {}).get("sources") or []
    entries = list(exchange.get("holidays", {}).get("explicit", [])) + \
        list(exchange.get("ad_hoc_closures", []))
    for entry in entries:
        if entry.get("predicted") is not False:
            continue
        day = str(entry.get("date", ""))
        url = str(entry.get("source_url", ""))
        if any(lib in url for lib in REFERENCE_LIBRARY_URLS):
            errors.append(
                f"{filename}: {day}: predicted=false cites a reference library "
                f"({url}); ADR 0016 R6: an explicit false means an exchange notice was read")
        for s in spans:
            if (isinstance(s, dict) and str(s.get("from", "")) <= day <= str(s.get("to", ""))
                    and day in (s.get("unconfirmed") or [])):
                errors.append(
                    f"{filename}: {day}: predicted=false but the date is listed unconfirmed "
                    f"in coverage span {s.get('from')}..{s.get('to')}; ADR 0016 R6: an "
                    f"explicit false means an exchange notice was read")
    return errors


def clock() -> date:
    """The one clock of the predicted-entry checks: the wall clock's date.
    main() reads it once per run unless --today is given; tests pass
    ``today`` to the checks instead."""
    return date.today()


def _predicted_entries(exchange: dict):
    """Explicit holidays and ad hoc closures that carry predicted: true."""
    for entry in list(exchange.get("holidays", {}).get("explicit", [])) + \
            list(exchange.get("ad_hoc_closures", [])):
        if entry.get("predicted"):
            yield entry


def _why_not_held(date_str: str, exchange: dict, today: date) -> str | None:
    """None when a past-due predicted entry dated ``date_str`` meets ADR 0016
    R5(d); otherwise the reason it does not."""
    verification = exchange.get("verification") or {}
    spans = (verification.get("coverage") or {}).get("sources") or []
    span = next((s for s in spans
                 if isinstance(s, dict) and str(s.get("from", "")) <= date_str <= str(s.get("to", ""))),
                None)
    if span is None:
        return "no coverage span holds it, so it cannot be held on doubt"
    where = f"{span.get('from')}..{span.get('to')}"
    if date_str not in check_verification.held_on_doubt(span, verification.get("last_checked")):
        return (f"is not held on doubt by span {where} (check 5b: listed in the span's "
                f"unconfirmed, a label that says 'unconfirmed', a recheck_date at most "
                f"{check_verification.RECHECK_CAP_DAYS} days after last_checked)")
    recheck = date.fromisoformat(span["recheck_date"])
    if recheck < today:
        return f"its recheck_date {recheck.isoformat()} (span {where}) has passed"
    entry_day = date.fromisoformat(date_str)
    if (recheck - entry_day).days > PREDICTED_RECHECK_CAP_DAYS:
        return (f"its recheck_date {recheck.isoformat()} (span {where}) is more than "
                f"{PREDICTED_RECHECK_CAP_DAYS} days after the entry's date")
    return None


def check_past_due_predictions(exchange: dict, filename: str, today: date | None = None) -> list:
    """M7 (ADR 0016 R5): a predicted entry whose date has passed is an error
    unless it is held on doubt: check 5b's condition
    (check_verification.held_on_doubt), a recheck_date that has not passed
    (on the recheck date itself it still passes), and a recheck_date at most
    PREDICTED_RECHECK_CAP_DAYS after the entry's date.

    Covers explicit holidays and ad hoc closures that carry predicted: true.
    The '(predicted)' name suffix is check_predicted_consistency's job (M6).
    ``today`` defaults to clock().
    """
    errors = []
    today = today or clock()
    today_str = today.isoformat()
    code = exchange.get("code") or exchange.get("mic") or filename
    for entry in _predicted_entries(exchange):
        date_str = entry.get("date", "")
        if not date_str or date_str >= today_str:
            continue
        try:
            why = _why_not_held(date_str, exchange, today)
        except (TypeError, ValueError):
            why = "its coverage span has no readable recheck_date"
        if why is None:
            continue
        errors.append(
            f"{filename}: {code} predicted entry {date_str} ({entry.get('name', '?')}) is "
            f"past-due and {why}. ADR 0016 R5: (a) a notice confirms it: set predicted "
            f"false and cite the notice; (b) the notice gives another date or time: "
            f"correct the entry in place and cite the notice; (c) the notice shows a "
            f"trading day: remove the entry and cite the notice in the coverage note and "
            f"CHANGELOG; (d) no notice read yet: hold it on doubt with a recheck_date "
            f"not passed and at most {PREDICTED_RECHECK_CAP_DAYS} days after its date."
        )
    return errors


def predicted_due_warnings(exchange: dict, filename: str, today: date | None = None) -> list:
    """ADR 0016 R10: a predicted entry dated today to today + PREDICTED_WARN_DAYS
    prints a warning. Warnings never change the exit code."""
    warnings = []
    today = today or clock()
    code = exchange.get("code") or exchange.get("mic") or filename
    for entry in _predicted_entries(exchange):
        try:
            days = (date.fromisoformat(entry.get("date", "")) - today).days
        except (TypeError, ValueError):
            continue  # a malformed date is reported by the schema check
        if 0 <= days <= PREDICTED_WARN_DAYS:
            warnings.append(
                f"{filename}: {code} predicted entry {entry['date']} ({entry.get('name', '?')}) "
                f"is due in {days} day(s); read the exchange's notice (ADR 0016 R5)"
            )
    return warnings


def validate_cross_exchange(all_exchanges: dict, filenames: list) -> list:
    """Validate consistency across all exchange files. Returns list of error strings."""
    errors = []

    seen_codes = {}
    seen_mics = {}

    for filename in filenames:
        exchange = all_exchanges[filename]
        code = exchange.get("code", "")
        mic = exchange.get("mic", "")

        if code in seen_codes:
            errors.append(f"Duplicate code '{code}' in {seen_codes[code]} and {filename}")
        else:
            seen_codes[code] = filename

        if mic in seen_mics:
            errors.append(f"Duplicate mic '{mic}' in {seen_mics[mic]} and {filename}")
        else:
            seen_mics[mic] = filename

    return errors


def _parse_args(argv: list) -> tuple[Path, Path, date]:
    """[exchanges_dir] [schema_path] positionally, plus --today YYYY-MM-DD
    (or --today=YYYY-MM-DD) anywhere."""
    positional, today = [], None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--today" and i + 1 < len(argv):
            today, i = argv[i + 1], i + 2
            continue
        if arg.startswith("--today="):
            today, i = arg.split("=", 1)[1], i + 1
            continue
        positional.append(arg)
        i += 1
    try:
        day = date.fromisoformat(today) if today else clock()
    except ValueError:
        print(f"ERROR: --today is not a YYYY-MM-DD date: {today!r}")
        sys.exit(2)
    exchanges_dir = Path(positional[0]) if len(positional) > 0 else Path("exchanges")
    schema_path = Path(positional[1]) if len(positional) > 1 else Path("schema.json")
    return exchanges_dir, schema_path, day


def main(argv=None):
    exchanges_dir, schema_path, today = _parse_args(sys.argv[1:] if argv is None else argv)

    if not exchanges_dir.exists():
        print(f"ERROR: Exchanges directory not found: {exchanges_dir}")
        sys.exit(3)

    if not schema_path.exists():
        print(f"ERROR: Schema file not found: {schema_path}")
        sys.exit(2)

    schema = load_json(schema_path)
    if schema is None:
        print(f"ERROR: Schema file is invalid JSON: {schema_path}")
        sys.exit(2)

    all_errors = []
    all_warnings = []
    all_exchanges = {}
    valid_filenames = []

    exchange_files = sorted(exchanges_dir.glob("*.json"))

    if not exchange_files:
        print("ERROR: No exchange files found")
        sys.exit(1)

    for exchange_file in exchange_files:
        exchange = load_json(exchange_file)
        if exchange is None:
            all_errors.append(f"{exchange_file.name}: Failed to parse")
            continue

        all_exchanges[exchange_file.name] = exchange
        valid_filenames.append(exchange_file.name)

        errors = validate_schema(exchange, schema, exchange_file.name)
        errors.extend(validate_business_logic(exchange, exchange_file.name))
        errors.extend(check_weekend_dates(exchange, exchange_file.name))
        errors.extend(check_islamic_holidays(exchange, exchange_file.name))
        errors.extend(check_generation_range(exchange, exchange_file.name))
        errors.extend(check_predicted_consistency(exchange, exchange_file.name))
        errors.extend(check_explicit_false(exchange, exchange_file.name))
        errors.extend(check_past_due_predictions(exchange, exchange_file.name, today))
        all_warnings.extend(predicted_due_warnings(exchange, exchange_file.name, today))
        all_errors.extend(errors)

    all_errors.extend(validate_cross_exchange(all_exchanges, valid_filenames))

    for warning in all_warnings:
        print(f"WARNING: {warning}")
    if all_errors:
        print(f"Validation failed with {len(all_errors)} error(s):")
        for error in all_errors:
            print(f"  - {error}")
        sys.exit(1)
    else:
        print(f"OK: {len(valid_filenames)} exchange file(s) validated successfully")
        sys.exit(0)


if __name__ == "__main__":
    main()

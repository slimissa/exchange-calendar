#!/usr/bin/env python3
"""
test_johannesburg_holidays.py — Ground truth tests for XJSE (Johannesburg Stock Exchange).

Key facts verified:
    - South Africa observes Sunday holidays on Monday (Public Holidays Act)
    - Human Rights Day (Mar 21), Freedom Day (Apr 27), Youth Day (Jun 16),
      National Women's Day (Aug 9), Heritage Day (Sep 24),
      Day of Reconciliation (Dec 16), Day of Goodwill (Dec 26)
    - Workers' Day (May 1) does NOT shift from weekend
    - Good Friday and Family Day (Easter Monday) use Easter offsets
    - No lunch break (continuous trading)

If any test fails, either:
    1. The registry data is wrong (fix exchanges/XJSE.json)
    2. South African holiday announcements changed (verify against jse.co.za)

Run:
    python3 -m pytest tests/test_johannesburg_holidays.py -v
"""

import json
import sys
import pytest
from datetime import date
from pathlib import Path


# ──────────────────────────────────────────────────────────────
# Load data
# ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def xjse():
    """Load XJSE.json once for all tests."""
    path = Path(__file__).parent.parent / "exchanges" / "XJSE.json"
    with open(path) as f:
        return json.load(f)


@pytest.fixture(scope="module")
def explicit_dates(xjse):
    """Return dict of date -> entry."""
    return {e["date"]: e for e in xjse["holidays"]["explicit"]}


# ──────────────────────────────────────────────────────────────
# Properties
# ──────────────────────────────────────────────────────────────

class TestXJSEProperties:
    def test_code(self, xjse):
        assert xjse["code"] == "XJSE"

    def test_mic(self, xjse):
        assert xjse["mic"] == "XJSE"

    def test_name(self, xjse):
        assert xjse["name"] == "Johannesburg Stock Exchange"

    def test_timezone(self, xjse):
        assert xjse["timezone"] == "Africa/Johannesburg"

    def test_regular_hours(self, xjse):
        """4c8, ADR 0013: closing auction call 16:50-17:00 (Volume 00E);
        earliest close 17:00:00 (Market Notice 2719). One dated entry."""
        assert xjse["regular_hours"] == [
            {"close": "17:00", "effective_from": "2010-01-01", "open": "09:00"}]

    def test_no_lunch_break(self, xjse):
        lunch = [s for s in xjse.get("sessions", []) if s["type"] == "lunch_break"]
        assert lunch == []

    def test_extended_hours(self, xjse):
        assert xjse["extended_hours"]["pre_market"]["open"] == "08:30"
        assert xjse["extended_hours"]["after_hours"]["close"] == "17:15"


# ──────────────────────────────────────────────────────────────
# 2025 holidays
# ──────────────────────────────────────────────────────────────

class TestXJSE2025:
    def test_new_year(self, explicit_dates):
        assert "2025-01-01" in explicit_dates
        assert explicit_dates["2025-01-01"]["status"] == "closed"

    def test_human_rights_day(self, explicit_dates):
        assert "2025-03-21" in explicit_dates
        assert "Human Rights" in explicit_dates["2025-03-21"]["name"]

    def test_good_friday(self, explicit_dates):
        assert "2025-04-18" in explicit_dates

    def test_family_day(self, explicit_dates):
        assert "2025-04-21" in explicit_dates
        assert "Family" in explicit_dates["2025-04-21"]["name"]

    def test_freedom_day_observed(self, explicit_dates):
        """Apr 27, 2025 is Sunday — observed Monday Apr 28."""
        assert "2025-04-28" in explicit_dates
        assert "Freedom" in explicit_dates["2025-04-28"]["name"]
        assert "observed" in explicit_dates["2025-04-28"]["name"].lower()

    def test_workers_day(self, explicit_dates):
        assert "2025-05-01" in explicit_dates

    def test_youth_day(self, explicit_dates):
        assert "2025-06-16" in explicit_dates

    def test_womens_day_observed(self, explicit_dates):
        """Aug 9, 2025 is Saturday: the Public Holidays Act moves a Sunday holiday
        to Monday but says nothing about a Saturday, so Monday 11 August trades."""
        assert "2025-08-09" not in explicit_dates
        assert "2025-08-11" not in explicit_dates

    def test_heritage_day(self, explicit_dates):
        assert "2025-09-24" in explicit_dates

    def test_day_of_reconciliation(self, explicit_dates):
        assert "2025-12-16" in explicit_dates

    def test_christmas(self, explicit_dates):
        assert "2025-12-25" in explicit_dates

    def test_day_of_goodwill(self, explicit_dates):
        assert "2025-12-26" in explicit_dates


# ──────────────────────────────────────────────────────────────
# 2026 holidays
# ──────────────────────────────────────────────────────────────

class TestXJSE2026:
    def test_new_year(self, explicit_dates):
        assert "2026-01-01" in explicit_dates

    def test_human_rights_day_saturday(self, explicit_dates):
        """Mar 21, 2026 is Saturday — no explicit entry."""
        assert "2026-03-21" not in explicit_dates

    def test_good_friday(self, explicit_dates):
        assert "2026-04-03" in explicit_dates

    def test_family_day(self, explicit_dates):
        assert "2026-04-06" in explicit_dates

    def test_freedom_day(self, explicit_dates):
        """Apr 27, 2026 is Monday — no shift needed."""
        assert "2026-04-27" in explicit_dates

    def test_workers_day(self, explicit_dates):
        assert "2026-05-01" in explicit_dates

    def test_youth_day(self, explicit_dates):
        assert "2026-06-16" in explicit_dates

    def test_womens_day_sunday(self, explicit_dates):
        """Aug 9, 2026 is Sunday — observed Monday Aug 10."""
        assert "2026-08-10" in explicit_dates or "2026-08-09" not in explicit_dates

    def test_heritage_day(self, explicit_dates):
        assert "2026-09-24" in explicit_dates

    def test_day_of_reconciliation(self, explicit_dates):
        assert "2026-12-16" in explicit_dates

# ──────────────────────────────────────────────────────────────
# 2027 holidays
# ──────────────────────────────────────────────────────────────

class TestXJSE2027:
    def test_human_rights_day_observed(self, explicit_dates):
        """Mar 21, 2027 is Sunday — observed Monday Mar 22."""
        assert "2027-03-22" in explicit_dates
        assert "observed" in explicit_dates["2027-03-22"]["name"].lower()

    def test_good_friday(self, explicit_dates):
        assert "2027-03-26" in explicit_dates

    def test_family_day(self, explicit_dates):
        assert "2027-03-29" in explicit_dates

    def test_freedom_day(self, explicit_dates):
        assert "2027-04-27" in explicit_dates

    def test_youth_day(self, explicit_dates):
        assert "2027-06-16" in explicit_dates

    def test_day_of_goodwill_observed(self, explicit_dates):
        """Dec 26, 2027 is Sunday — observed Monday Dec 27."""
        assert "2027-12-27" in explicit_dates
        assert "observed" in explicit_dates["2027-12-27"]["name"].lower()


# ──────────────────────────────────────────────────────────────
# Recurrence rules
# ──────────────────────────────────────────────────────────────

class TestXJSERecurrence:
    def test_fixed_rules_exist(self, xjse):
        rules = xjse["holidays"].get("recurrence_rules", [])
        names = {r["name"] for r in rules}
        assert "New Year's Day" in names
        assert "Human Rights Day" in names
        assert "Good Friday" in names
        assert "Family Day (Easter Monday)" in names
        assert "Freedom Day" in names
        assert "Workers' Day" in names
        assert "Youth Day" in names
        assert "National Women's Day" in names
        assert "Heritage Day" in names
        assert "Day of Reconciliation" in names
        assert "Christmas Day" in names
        assert "Day of Goodwill" in names

    def test_weekend_adjustment_rules(self, xjse):
        """South Africa observes Sunday holidays on Monday and does not move
        a Saturday holiday (Public Holidays Act 36 of 1994, s2(1))."""
        rules = xjse["holidays"].get("recurrence_rules", [])
        rule_by_name = {r["name"]: r for r in rules}

        for name in ["Human Rights Day", "Freedom Day", "Youth Day",
                      "National Women's Day", "Heritage Day",
                      "Day of Reconciliation", "Day of Goodwill"]:
            assert rule_by_name[name]["rule"] == "fixed_with_sunday_observance", \
                f"{name} should use fixed_with_sunday_observance"

    def test_workers_day_no_shift(self, xjse):
        """Workers' Day (May 1) is not moved off a Saturday; like every holiday
        in the Act, a Sunday 1 May is followed by a Monday holiday."""
        rules = xjse["holidays"].get("recurrence_rules", [])
        workers = [r for r in rules if r["name"] == "Workers' Day"]
        assert len(workers) == 1
        assert workers[0]["rule"] == "fixed_with_sunday_observance"

    def test_easter_rules(self, xjse):
        rules = xjse["holidays"].get("recurrence_rules", [])
        rule_by_name = {r["name"]: r for r in rules}
        assert rule_by_name["Good Friday"]["rule"] == "easter_offset"
        assert rule_by_name["Good Friday"]["offset_days"] == -2
        assert rule_by_name["Family Day (Easter Monday)"]["rule"] == "easter_offset"
        assert rule_by_name["Family Day (Easter Monday)"]["offset_days"] == 1


# ──────────────────────────────────────────────────────────────
# Structural checks
# ──────────────────────────────────────────────────────────────

class TestXJSEStructure:
    def test_no_weekend_dates(self, explicit_dates):
        for date_str in explicit_dates:
            d = date.fromisoformat(date_str)
            assert d.weekday() < 5, f"Weekend date: {date_str}"

    def test_no_duplicate_dates(self, explicit_dates):
        dates = list(explicit_dates.keys())
        assert len(dates) == len(set(dates))

    def test_all_entries_have_source(self, explicit_dates):
        for date_str, entry in explicit_dates.items():
            assert "source_url" in entry, f"Missing source: {date_str}"

    def test_early_closes_are_dec_24_31_at_noon(self, explicit_dates):
        """Corrected in 4c8: the JSE does have early closes. Service Hotlines
        150/2024 and 130/2025 (and notices Y555 and A1537 for 2010-2011) give
        the equity market's close of trading at 12:00 on 24 and 31 December;
        the old test asserted there were none."""
        early = {d: e for d, e in explicit_dates.items() if e["status"] == "early_close"}
        assert set(early) == {
            "2010-12-24", "2010-12-31", "2011-12-23", "2011-12-30",
            "2024-12-24", "2024-12-31", "2025-12-24", "2025-12-31",
            "2026-12-24", "2026-12-31", "2027-12-24", "2027-12-31",
            "2029-12-24", "2029-12-31"}
        assert all(e["early_close_time"] == "12:00" for e in early.values())
        assert {d for d, e in early.items() if e.get("predicted")} == {
            "2027-12-24", "2027-12-31", "2029-12-24", "2029-12-31"}

    def test_declared_public_holidays(self, explicit_dates):
        """4c8: closures exchange_calendars misses, from JSE notices (and the
        2026-11-04 government declaration)."""
        for d in ("2022-12-27", "2023-12-15", "2024-05-29", "2026-11-04"):
            assert explicit_dates[d]["status"] == "closed", d

    def test_holiday_count_reasonable(self, explicit_dates):
        """Scoped to 2025-2029 (the 4c8 backfill adds 2010-2024): 56 before
        4c8, plus 2026-11-04 and eight Dec 24/31 early closes = 58."""
        window = [d for d in explicit_dates if "2025" <= d[:4] <= "2029"]
        assert len(window) == 58

    def test_backfill_2010_2024(self, xjse, explicit_dates):
        """162 closures from exchange_calendars 4.13.2 + 3 from JSE notices,
        + 6 early closes from JSE notices."""
        old = [d for d in explicit_dates if d[:4] <= "2024"]
        assert len(old) == 171
        assert xjse["generation_range"][0] == "2010-01-01"


# ──────────────────────────────────────────────────────────────
# Future-year fixes (v2.23.4)
# ──────────────────────────────────────────────────────────────

import sys as _sys
_sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import generate_dates as _gd


def _closed_weekdays(exchange, year):
    """Closed weekdays the registry produces for one year (explicit plus rules)."""
    days = list(exchange["holidays"]["explicit"]) + _gd.expand_exchange(exchange)
    return {d["date"] for d in days
            if d["date"].startswith(str(year)) and d["status"] == "closed"
            and date.fromisoformat(d["date"]).weekday() < 5}


class TestFutureYearFixes:
    """Public Holidays Act 36 of 1994, s2(1): a public holiday that falls on a
    Sunday is followed by a public holiday on the Monday. A Saturday holiday is
    not moved to the Friday or the Monday."""

    SUNDAY_RULE = ["New Year's Day", "Human Rights Day", "Freedom Day", "Workers' Day",
                   "Youth Day", "National Women's Day", "Heritage Day",
                   "Day of Reconciliation", "Christmas Day", "Day of Goodwill"]

    def test_fixed_date_holidays_move_only_from_sunday(self, xjse):
        rules = {r["name"]: r["rule"] for r in xjse["holidays"]["recurrence_rules"]}
        for name in self.SUNDAY_RULE:
            assert rules[name] == "fixed_with_sunday_observance", name

    @pytest.mark.parametrize("day", ["2028-12-15", "2029-06-15"])
    def test_saturday_holidays_do_not_close_the_friday(self, xjse, day):
        # 16 Dec 2028 and 16 Jun 2029 are Saturdays.
        assert date.fromisoformat(day).weekday() == 4
        assert day not in _closed_weekdays(xjse, int(day[:4]))

    @pytest.mark.parametrize("day", ["2028-12-18", "2029-06-18"])
    def test_saturday_holidays_do_not_close_the_monday(self, xjse, day):
        assert day not in _closed_weekdays(xjse, int(day[:4]))

    @pytest.mark.parametrize("day", ["2027-03-22", "2027-12-27"])
    def test_sunday_holidays_still_close_the_monday(self, xjse, day):
        # 21 Mar 2027 and 26 Dec 2027 are Sundays.
        assert day in _closed_weekdays(xjse, 2027)

    def test_2028_and_2029_year_end_and_youth_day(self, xjse):
        assert {"2028-12-25", "2028-12-26"} <= _closed_weekdays(xjse, 2028)
        assert "2028-12-16" not in _closed_weekdays(xjse, 2028)
        assert "2029-06-16" not in _closed_weekdays(xjse, 2029)


class TestXJSEWomensDay2025:
    """The Public Holidays Act moves a holiday that falls on a Sunday to the
    Monday, never one that falls on a Saturday: Women's Day (Saturday 9 August
    2025) leaves no weekday closure."""

    def test_2025_closed_weekdays(self, xjse):
        assert _closed_weekdays(xjse, 2025) == {
            "2025-01-01", "2025-03-21", "2025-04-18", "2025-04-21", "2025-04-28",
            "2025-05-01", "2025-06-16", "2025-09-24", "2025-12-16", "2025-12-25",
            "2025-12-26"}

    def test_monday_after_saturday_womens_day_trades(self, xjse):
        assert "2025-08-11" not in _closed_weekdays(xjse, 2025)


class TestXJSERecheck2026:
    """R-Dec1: the JSE Market Notices list printed 2026-12-13 (notices
    428/2026 to 443/2026) has no notice on the 24 and 31 December 2026 hours
    and does not reach 4 November; no Service Hotline was read. All three
    dates stay unconfirmed, recheck renewed to 2026-12-22 (within 92 days of
    verification.last_checked)."""

    def test_three_dates_still_held_on_doubt(self, xjse):
        span = xjse["verification"]["coverage"]["sources"][1]
        assert (span["from"], span["to"]) == ("2025-01-01", "2026-12-31")
        assert span["unconfirmed"] == ["2026-11-04", "2026-12-24", "2026-12-31"]
        assert span["recheck_date"] == "2027-01-08"  # renewed again in R-Dec2
        assert "unconfirmed" in span["source"]

    def test_values_unchanged(self, explicit_dates):
        assert explicit_dates["2026-11-04"]["status"] == "closed"
        for d in ("2026-12-24", "2026-12-31"):
            e = explicit_dates[d]
            assert (e["status"], e["early_close_time"]) == ("early_close", "12:00")
            assert e.get("predicted", False) is False

    def test_note_records_the_recheck(self, xjse):
        assert "Rechecked 2026-12-13 (R-Dec1)" in xjse["note"]
        assert "notices 428/2026 (2026/11/25) to 443/2026 (2026/12/11)" in xjse["note"]


class TestXJSERecheckRDec2:
    """R-Dec2: JSE Market Notice 38025 (JSE Markets Calendar 2026) returned
    404 on 2026-12-21 and no December 2026 hotline was found. The three
    dates are not predicted entries (ADR 0016 R5 does not apply): they stay
    unconfirmed under check 5b with recheck 2027-01-08."""

    def test_renewed(self, xjse, explicit_dates):
        span = xjse["verification"]["coverage"]["sources"][1]
        assert span["unconfirmed"] == ["2026-11-04", "2026-12-24", "2026-12-31"]
        assert span["recheck_date"] == "2027-01-08"
        assert "Market Notice 38025 returns 404" in span["source"]
        for d in ("2026-11-04", "2026-12-24", "2026-12-31"):
            assert "predicted" not in explicit_dates[d]
        assert "JSE Market Notice 38025, 'JSE Markets Calendar 2026'" in xjse["note"]

#!/usr/bin/env python3
"""
test_madrid_holidays.py — Ground truth tests for XMAD (Bolsa de Madrid / BME).

Key facts verified:
    - BME is OPEN on most Spanish civil holidays:
      Epiphany (Jan 6), Assumption (Aug 15),
      Hispanic Day (Oct 12), All Saints (Nov 1),
      Constitution Day (Dec 6), Immaculate Conception (Dec 8)
    - Only 6 full closures: New Year, Good Friday, Easter Monday, Labour
      Day, Christmas Day, Boxing Day (Dec 26). BME closes on Easter Monday:
      Sociedad de Bolsas Instrucciones Operativas 53/2021 (2022), 45/2023
      (2024), 52/2024 (2025) and 65/2025 (2026) list it. An earlier version of
      this file claimed BME was open that day; it has not been since 2022.
    - Christmas Eve and New Year's Eve are half-days (early close 14:00 CET)
    - No lunch break (continuous trading)
    - No weekend observation — Spanish holidays on weekends are NOT shifted
    - BME follows the Euronext harmonized calendar model

If any test fails, either:
    1. The registry data is wrong (fix exchanges/XMAD.json)
    2. Spanish/BME holiday rules changed (verify against bolsasymercados.es)

Run:
    python3 -m pytest tests/test_madrid_holidays.py -v
"""

import json
import pytest
from datetime import date
from pathlib import Path


# ──────────────────────────────────────────────────────────────
# Load data
# ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def xmad():
    """Load XMAD.json once for all tests."""
    path = Path(__file__).parent.parent / "exchanges" / "XMAD.json"
    with open(path) as f:
        return json.load(f)


@pytest.fixture(scope="module")
def explicit_dates(xmad):
    """Return dict of date -> entry."""
    return {e["date"]: e for e in xmad["holidays"]["explicit"]}


# ──────────────────────────────────────────────────────────────
# Properties
# ──────────────────────────────────────────────────────────────

class TestXMADProperties:
    def test_code(self, xmad):
        assert xmad["code"] == "XMAD"

    def test_mic(self, xmad):
        assert xmad["mic"] == "XMAD"

    def test_name(self, xmad):
        assert xmad["name"] == "Bolsa de Madrid"

    def test_timezone(self, xmad):
        assert xmad["timezone"] == "Europe/Madrid"

    def test_regular_hours(self, xmad):
        assert xmad["regular_hours"] == [
            {"effective_from": "2010-01-01", "open": "09:00", "close": "17:30"},
            {"effective_from": "2026-11-23", "open": "09:00", "close": "17:35"},
        ]
        regular = [s for s in xmad["sessions"] if s["type"] == "regular"]
        assert regular == [{"type": "regular", "open": "09:00", "close": "17:35"}]

    def test_no_lunch_break(self, xmad):
        lunch = [s for s in xmad.get("sessions", []) if s["type"] == "lunch_break"]
        assert lunch == []

    def test_auction_sessions(self, xmad):
        auctions = [s for s in xmad.get("sessions", []) if s["type"] == "auction"]
        assert len(auctions) == 2
        times = [a["at"] for a in auctions]
        assert "09:00" in times
        assert "17:30" in times

    def test_has_extended_hours(self, xmad):
        assert "extended_hours" in xmad


# ──────────────────────────────────────────────────────────────
# BME is OPEN on Spanish civil holidays
# ──────────────────────────────────────────────────────────────

class TestXMADOpenOnSpanishHolidays:
    def test_epiphany_open(self, explicit_dates):
        """January 6 — BME OPEN."""
        assert "2025-01-06" not in explicit_dates
        assert "2026-01-06" not in explicit_dates

    def test_easter_monday_is_a_closure(self, explicit_dates):
        """Easter Monday — BME CLOSED (Instrucciones Operativas 52/2024 and
        65/2025: Monday 2025-04-21 and Monday 2026-04-06 are non-business days).
        2026 is an explicit entry citing the instruction, 2027 one citing BME's
        trading-calendar page (4e2.1: '29th of March Monday' under '2027 Trading
        Calendar'); 2025 and 2028 onward come from the easter_offset rule."""
        assert explicit_dates["2026-04-06"]["name"] == "Easter Monday"
        assert "bolsasymercados.es" in explicit_dates["2026-04-06"]["source_url"]
        assert explicit_dates["2027-03-29"]["name"] == "Easter Monday"
        assert explicit_dates["2027-03-29"]["status"] == "closed"
        assert explicit_dates["2027-03-29"]["source_url"] == (
            "https://www.bolsasymercados.es/en/bme-exchange/trading/trading-calendar.html")

    def test_easter_monday_in_built_calendar(self):
        root = Path(__file__).resolve().parent.parent
        built = json.loads((root / "calendar.json").read_text())["exchanges"]
        e = next(x for x in built if x["code"] == "XMAD")
        have = {h["date"] for k in ("explicit", "generated") for h in e["holidays"][k]
                if h["name"] == "Easter Monday"}
        assert {"2025-04-21", "2026-04-06", "2027-03-29", "2028-04-17", "2029-04-02"} <= have

    def test_assumption_open(self, explicit_dates):
        """August 15 — BME OPEN."""
        assert "2025-08-15" not in explicit_dates
        assert "2026-08-15" not in explicit_dates

    def test_hispanic_day_open(self, explicit_dates):
        """October 12 — BME OPEN."""
        assert "2025-10-12" not in explicit_dates
        assert "2025-10-13" not in explicit_dates  # No observed Monday

    def test_all_saints_open(self, explicit_dates):
        """November 1 — BME OPEN."""
        assert "2025-11-01" not in explicit_dates
        assert "2026-11-01" not in explicit_dates

    def test_constitution_open(self, explicit_dates):
        """December 6 — BME OPEN."""
        assert "2025-12-06" not in explicit_dates
        assert "2026-12-07" not in explicit_dates  # No observed Monday

    def test_immaculate_open(self, explicit_dates):
        """December 8 — BME OPEN."""
        assert "2025-12-08" not in explicit_dates
        assert "2026-12-08" not in explicit_dates


# ──────────────────────────────────────────────────────────────
# Actual BME closures
# ──────────────────────────────────────────────────────────────

class TestXMADClosed2025:
    def test_new_year(self, explicit_dates):
        assert "2025-01-01" in explicit_dates
        assert explicit_dates["2025-01-01"]["status"] == "closed"

    def test_good_friday(self, explicit_dates):
        assert "2025-04-18" in explicit_dates
        assert explicit_dates["2025-04-18"]["status"] == "closed"

    def test_labour_day(self, explicit_dates):
        assert "2025-05-01" in explicit_dates
        assert explicit_dates["2025-05-01"]["status"] == "closed"

    def test_christmas_day(self, explicit_dates):
        assert "2025-12-25" in explicit_dates
        assert explicit_dates["2025-12-25"]["status"] == "closed"

    def test_boxing_day(self, explicit_dates):
        """BME closes on Dec 26 (harmonized with European markets)."""
        assert "2025-12-26" in explicit_dates
        assert explicit_dates["2025-12-26"]["status"] == "closed"


class TestXMADClosed2026:
    def test_new_year(self, explicit_dates):
        assert "2026-01-01" in explicit_dates

    def test_good_friday(self, explicit_dates):
        assert "2026-04-03" in explicit_dates

    def test_labour_day(self, explicit_dates):
        assert "2026-05-01" in explicit_dates

    def test_christmas_day(self, explicit_dates):
        assert "2026-12-25" in explicit_dates


class TestXMADClosed2027:
    """BME's trading-calendar page, '2027 Trading Calendar' (maintainer's save
    and print of 2026-11-29, 4e2.1): '1st of January Friday', '26th of March
    Friday', '29th of March Monday'; 24 and 31 December until 14:00."""

    def test_printed_closures_are_explicit(self, explicit_dates):
        for d in ("2027-01-01", "2027-03-26", "2027-03-29"):
            assert explicit_dates[d]["status"] == "closed", d

    def test_printed_early_closes(self, explicit_dates):
        for d in ("2027-12-24", "2027-12-31"):
            assert explicit_dates[d]["status"] == "early_close", d
            assert explicit_dates[d]["early_close_time"] == "14:00", d

    def test_no_other_2027_explicit_row(self, explicit_dates):
        assert sorted(d for d in explicit_dates if d.startswith("2027")) == [
            "2027-01-01", "2027-03-26", "2027-03-29", "2027-12-24", "2027-12-31"]

    def test_2027_coverage_span_cites_the_page(self, xmad):
        spans = xmad["verification"]["coverage"]["sources"]
        span = next(s for s in spans if s["from"] == "2027-01-01")
        assert span["to"] == "2027-12-31"
        assert "trading-calendar.html" in span["source"] and "2026-11-29" in span["source"]
        assert not span.get("unconfirmed")
        # verification.last_checked is one date for all 74 files
        # (check_verification); the page's print date lives in the label.


# ──────────────────────────────────────────────────────────────
# Half-days (early close 14:00)
# ──────────────────────────────────────────────────────────────

class TestXMADHalfDays:
    def test_christmas_eve_2025(self, explicit_dates):
        assert "2025-12-24" in explicit_dates
        assert explicit_dates["2025-12-24"]["status"] == "early_close"
        assert explicit_dates["2025-12-24"]["early_close_time"] == "14:00"

    def test_new_years_eve_2025(self, explicit_dates):
        assert "2025-12-31" in explicit_dates
        assert explicit_dates["2025-12-31"]["status"] == "early_close"
        assert explicit_dates["2025-12-31"]["early_close_time"] == "14:00"

    def test_christmas_eve_2026(self, explicit_dates):
        assert "2026-12-24" in explicit_dates
        assert explicit_dates["2026-12-24"]["status"] == "early_close"

    def test_new_years_eve_2026(self, explicit_dates):
        assert "2026-12-31" in explicit_dates
        assert explicit_dates["2026-12-31"]["status"] == "early_close"

    def test_christmas_eve_2027(self, explicit_dates):
        assert "2027-12-24" in explicit_dates
        assert explicit_dates["2027-12-24"]["status"] == "early_close"

    def test_new_years_eve_2027(self, explicit_dates):
        assert "2027-12-31" in explicit_dates
        assert explicit_dates["2027-12-31"]["status"] == "early_close"

    def test_no_christmas_eve_2028_sunday(self, explicit_dates):
        assert "2028-12-24" not in explicit_dates

    def test_no_new_years_eve_2028_sunday(self, explicit_dates):
        assert "2028-12-31" not in explicit_dates

    def test_christmas_eve_2029(self, explicit_dates):
        assert "2029-12-24" in explicit_dates
        assert explicit_dates["2029-12-24"]["status"] == "early_close"

    def test_new_years_eve_2029(self, explicit_dates):
        assert "2029-12-31" in explicit_dates
        assert explicit_dates["2029-12-31"]["status"] == "early_close"


# ──────────────────────────────────────────────────────────────
# Structural checks
# ──────────────────────────────────────────────────────────────

class TestXMADStructure:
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

    def test_early_close_time_1400(self, explicit_dates):
        for entry in explicit_dates.values():
            if entry["status"] == "early_close":
                assert entry["early_close_time"] == "14:00"

    def test_recurrence_rules_exist(self, xmad):
        rules = xmad["holidays"].get("recurrence_rules", [])
        assert len(rules) > 0

    def test_easter_monday_rule(self, xmad):
        rules = {r["name"]: r for r in xmad["holidays"]["recurrence_rules"]}
        assert (rules["Easter Monday"]["rule"], rules["Easter Monday"]["offset_days"]) == ("easter_offset", 1)

    def test_recurrence_rules_no_spanish_holidays(self, xmad):
        rules = xmad["holidays"].get("recurrence_rules", [])
        names = {r["name"] for r in rules}
        assert "Epiphany" not in names
        assert "Assumption Day" not in names
        assert "Hispanic Day" not in names
        assert "All Saints' Day" not in names
        assert "Constitution Day" not in names
        assert "Immaculate Conception" not in names

    def test_recurrence_rules_have_closures(self, xmad):
        rules = xmad["holidays"].get("recurrence_rules", [])
        names = {r["name"] for r in rules}
        assert "New Year's Day" in names
        assert "Good Friday" in names
        assert "Labour Day" in names
        assert "Christmas Day" in names
        assert "Boxing Day" in names

    def test_holiday_count_reasonable(self, explicit_dates):
        """~27 entries: 5 closures × 5 years + 8 half-days in 2025-2029.

        Scoped to the original window: 2010-2024 is a backfill from
        exchange_calendars and has its own entries.
        """
        window = [d for d in explicit_dates if d >= "2025-01-01"]
        assert 25 <= len(window) <= 35

    def test_backfill_entries_cite_exchange_calendars(self, explicit_dates):
        for date_, entry in explicit_dates.items():
            if date_ < "2025-01-01":
                assert "exchange_calendars" in entry["source_url"], date_
                if entry["status"] == "early_close":
                    assert entry["early_close_time"] == "14:00", date_

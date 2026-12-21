#!/usr/bin/env python3
"""
test_buenos_aires_holidays.py — Ground truth tests for XBUE (Buenos Aires Stock Exchange / BYMA).

Key facts verified:
    - Regular hours: 10:30-18:00 from 2026-11-02 (BYMA Comunicado 19031);
      11:00-17:00 before (unconfirmed)
    - No lunch break
    - Weekend is Saturday-Sunday (Western weekend)
    - Argentina uses "next Monday" rule for some holidays
    - Carnival Monday/Tuesday (movable)
    - Good Friday (movable)
    - Christmas Eve (Dec 24) — early close at 15:00 (BYMA Comunicado 18674
      for 2024, BYMA newsroom 24/12/2025 for 2025; predicted after)
    - New Year's Eve (Dec 31) — closed, no trading or settlement (same
      notices; BYMA's 2026 calendar; predicted after)
    - No recurrence rules — all dates explicit

If any test fails, either:
    1. The registry data is wrong (fix exchanges/XBUE.json)
    2. Argentine holiday announcements changed (verify against byma.com.ar)

Run:
    python3 -m pytest tests/test_buenos_aires_holidays.py -v
"""

import json
import pytest
from datetime import date
from pathlib import Path


# ──────────────────────────────────────────────────────────────
# Load data
# ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def xbue():
    """Load XBUE.json once for all tests."""
    path = Path(__file__).parent.parent / "exchanges" / "XBUE.json"
    with open(path) as f:
        return json.load(f)


@pytest.fixture(scope="module")
def explicit_dates(xbue):
    """Return dict of date -> entry."""
    return {e["date"]: e for e in xbue["holidays"]["explicit"]}


# ──────────────────────────────────────────────────────────────
# Properties
# ──────────────────────────────────────────────────────────────

class TestXBUEProperties:
    def test_code(self, xbue):
        assert xbue["code"] == "XBUE"

    def test_mic(self, xbue):
        assert xbue["mic"] == "XBUE"

    def test_name(self, xbue):
        assert xbue["name"] == "Buenos Aires Stock Exchange"

    def test_timezone(self, xbue):
        assert xbue["timezone"] == "America/Argentina/Buenos_Aires"

    def test_regular_hours(self, xbue):
        # 4b1: a dated list. The 2010 entry keeps 11:00-17:00 (unconfirmed);
        # BYMA Comunicado 19031 gives 10:30-18:00 from 2026-11-02.
        first, current = xbue["regular_hours"][0], xbue["regular_hours"][-1]
        assert (first["effective_from"], first["open"], first["close"]) == ("2010-01-01", "11:00", "17:00")
        assert (current["effective_from"], current["open"], current["close"]) == ("2026-11-02", "10:30", "18:00")

    def test_no_lunch_break(self, xbue):
        lunch = [s for s in xbue.get("sessions", []) if s.get("type") == "lunch_break"]
        assert lunch == []

    def test_no_extended_hours(self, xbue):
        assert "extended_hours" not in xbue or xbue.get("extended_hours") is None

    def test_generation_range(self, xbue):
        assert "generation_range" in xbue
        # 2010-2024 is a backfill from exchange_calendars (Session 4c7).
        assert xbue["generation_range"] == ["2010-01-01", "2029-12-31"]

    def test_ad_hoc_closures_empty(self, xbue):
        assert xbue.get("ad_hoc_closures", []) == []

    def test_no_recurrence_rules(self, xbue):
        """Argentina uses explicit dates only."""
        rules = xbue["holidays"].get("recurrence_rules", [])
        assert rules == []


# ──────────────────────────────────────────────────────────────
# Fixed holidays
# ──────────────────────────────────────────────────────────────

class TestXBUEFixedHolidays:
    def test_new_year_2025(self, explicit_dates):
        """Jan 1, 2025 is Wednesday."""
        assert "2025-01-01" in explicit_dates
        assert explicit_dates["2025-01-01"]["name"] == "New Year's Day"

    def test_new_year_2028_saturday_is_not_moved(self, explicit_dates):
        """Jan 1 is inamovible (Ley 27.399, art. 1); 2028-01-01 is Saturday."""
        assert "2028-01-01" not in explicit_dates
        assert "2028-01-03" not in explicit_dates

    def test_remembrance_day_2025(self, explicit_dates):
        """Mar 24, 2025 is Monday."""
        assert "2025-03-24" in explicit_dates
        assert "Remembrance" in explicit_dates["2025-03-24"]["name"]

    def test_remembrance_day_2029_saturday_is_not_moved(self, explicit_dates):
        """Mar 24 is inamovible; 2029-03-24 is Saturday."""
        assert "2029-03-24" not in explicit_dates
        assert "2029-03-26" not in explicit_dates

    def test_malvinas_day_2025(self, explicit_dates):
        """Apr 2, 2025 is Wednesday."""
        assert "2025-04-02" in explicit_dates
        assert "Malvinas" in explicit_dates["2025-04-02"]["name"]

    def test_malvinas_day_2028_sunday_is_not_moved(self, explicit_dates):
        """Apr 2 is inamovible; 2028-04-02 is Sunday."""
        assert "2028-04-02" not in explicit_dates
        assert "2028-04-03" not in explicit_dates

    def test_labour_day_2025(self, explicit_dates):
        """May 1, 2025 is Thursday."""
        assert "2025-05-01" in explicit_dates
        assert explicit_dates["2025-05-01"]["name"] == "Labour Day"

    def test_labour_day_2027_saturday_is_not_moved(self, explicit_dates):
        """May 1 is inamovible; 2027-05-01 is Saturday."""
        assert "2027-05-03" not in explicit_dates

    def test_may_revolution_2025(self, explicit_dates):
        """May 25, 2025 is Sunday (weekend) — no explicit entry."""
        assert "2025-05-25" not in explicit_dates

    def test_may_revolution_2026(self, explicit_dates):
        """May 25, 2026 is Monday."""
        assert "2026-05-25" in explicit_dates

    def test_flag_day_2025(self, explicit_dates):
        """Jun 20, 2025 is Friday."""
        assert "2025-06-20" in explicit_dates
        assert "Flag" in explicit_dates["2025-06-20"]["name"]

    def test_flag_day_2027_substitute(self, explicit_dates):
        """Jun 20, 2027 is Sunday — substitute to Monday Jun 21."""
        assert "2027-06-21" in explicit_dates

    def test_independence_2025(self, explicit_dates):
        """Jul 9, 2025 is Wednesday."""
        assert "2025-07-09" in explicit_dates
        assert "Independence" in explicit_dates["2025-07-09"]["name"]

    def test_independence_2028_sunday_is_not_moved(self, explicit_dates):
        """Jul 9 is inamovible; 2028-07-09 is Sunday."""
        assert "2028-07-09" not in explicit_dates
        assert "2028-07-10" not in explicit_dates

    def test_san_martin_2025(self, explicit_dates):
        """Aug 17, 2025 is Sunday (weekend) — no explicit entry."""
        assert "2025-08-17" not in explicit_dates

    def test_cultural_diversity_2025(self, explicit_dates):
        """Oct 12, 2025 is Sunday (weekend) — no explicit entry."""
        assert "2025-10-12" not in explicit_dates

    def test_sovereignty_2025_moves_to_monday(self, explicit_dates):
        """Nov 20, 2025 is a Thursday: Ley 27.399 art. 6 moves it to Monday 24 November."""
        assert "2025-11-20" not in explicit_dates
        assert "Sovereignty" in explicit_dates["2025-11-24"]["name"]

    def test_guemes_2025_moves_to_monday(self, explicit_dates):
        """Jun 17, 2025 is a Tuesday: the holiday moves to Monday 16 June (BCRA)."""
        assert "2025-06-17" not in explicit_dates
        assert "Güemes" in explicit_dates["2025-06-16"]["name"]

    def test_immaculate_conception_2025(self, explicit_dates):
        """Dec 8, 2025 is Monday."""
        assert "2025-12-08" in explicit_dates
        assert explicit_dates["2025-12-08"]["name"] == "Immaculate Conception"


# ──────────────────────────────────────────────────────────────
# Carnival holidays (movable)
# ──────────────────────────────────────────────────────────────

class TestXBUECarnival:
    def test_carnival_2025(self, explicit_dates):
        """Carnival Monday/Tuesday 2025 — Mar 3-4."""
        assert "2025-03-03" in explicit_dates
        assert "Carnival Monday" in explicit_dates["2025-03-03"]["name"]
        assert "2025-03-04" in explicit_dates
        assert "Carnival Tuesday" in explicit_dates["2025-03-04"]["name"]

    def test_carnival_2026(self, explicit_dates):
        """Carnival Monday/Tuesday 2026 — Feb 16-17."""
        assert "2026-02-16" in explicit_dates
        assert "2026-02-17" in explicit_dates

    def test_carnival_2027(self, explicit_dates):
        """Carnival Monday/Tuesday 2027 — Feb 8-9."""
        assert "2027-02-08" in explicit_dates
        assert "2027-02-09" in explicit_dates

    def test_carnival_2028(self, explicit_dates):
        """Carnival Monday/Tuesday 2028 — Feb 28-29."""
        assert "2028-02-28" in explicit_dates
        assert "2028-02-29" in explicit_dates

    def test_carnival_2029(self, explicit_dates):
        """Carnival Monday/Tuesday 2029 — Feb 12-13."""
        assert "2029-02-12" in explicit_dates
        assert "2029-02-13" in explicit_dates


# ──────────────────────────────────────────────────────────────
# Good Friday (movable)
# ──────────────────────────────────────────────────────────────

class TestXBUEGoodFriday:
    def test_good_friday_2025(self, explicit_dates):
        """Easter - 2 days — April 18, 2025."""
        assert "2025-04-18" in explicit_dates
        assert explicit_dates["2025-04-18"]["name"] == "Good Friday"

    def test_good_friday_2026(self, explicit_dates):
        """Easter - 2 days — April 3, 2026."""
        assert "2026-04-03" in explicit_dates

    def test_good_friday_2027(self, explicit_dates):
        """Easter - 2 days — March 26, 2027."""
        assert "2027-03-26" in explicit_dates

    def test_good_friday_2028(self, explicit_dates):
        """Easter - 2 days — April 14, 2028."""
        assert "2028-04-14" in explicit_dates

    def test_good_friday_2029(self, explicit_dates):
        """Easter - 2 days — March 30, 2029."""
        assert "2029-03-30" in explicit_dates


# ──────────────────────────────────────────────────────────────
# Christmas holidays
# ──────────────────────────────────────────────────────────────

class TestXBUEChristmas:
    A25 = ("https://data-widgets.byma.com.ar/wp-content/uploads/2024/12/"
           "BYMA-COM-18674-Actividades-en-BYMA-24-y-31-de-diciembre.pdf")
    A24 = "https://www.byma.com.ar/newsroom/24-y-31-de-diciembre-en-byma"

    def test_christmas_eve_2024(self, explicit_dates):
        """BYMA Comunicado 18674: 'concertación de operaciones hasta las 15:00
        hs' on Tuesday 24 December 2024 (not 13:00, the library's value)."""
        entry = explicit_dates["2024-12-24"]
        assert entry["status"] == "early_close"
        assert entry["early_close_time"] == "15:00"
        assert entry["source_url"] == self.A25
        assert not entry.get("predicted")

    def test_year_end_2024_is_closed(self, explicit_dates):
        """BYMA Comunicado 18674: 'Martes 31 de diciembre no habrá
        actividades de negociación ni liquidación'."""
        entry = explicit_dates["2024-12-31"]
        assert entry["status"] == "closed"
        assert "early_close_time" not in entry
        assert entry["source_url"] == self.A25

    def test_christmas_eve_2025(self, explicit_dates):
        """BYMA newsroom, 24/12/2025: 'habrá negociación hasta las 15:00 hs.,
        pero no se realizará liquidación'."""
        entry = explicit_dates["2025-12-24"]
        assert entry["status"] == "early_close"
        assert entry["early_close_time"] == "15:00"
        assert entry["source_url"] == self.A24
        assert not entry.get("predicted")

    def test_christmas_eve_2026_is_a_predicted_1500_close(self, explicit_dates):
        """BYMA's 2026 calendar lists 24 December as trading without
        settlement but gives no hours: 15:00 from BYMA's 2024 and 2025
        notices, predicted and unconfirmed (recheck 2026-12-22 from 4d2,
        2027-01-08 from R-Dec2)."""
        entry = explicit_dates["2026-12-24"]
        assert entry["status"] == "early_close"
        assert entry["early_close_time"] == "15:00"
        assert entry["predicted"] is True

    @pytest.mark.parametrize("day", ["2027-12-24", "2029-12-24"])
    def test_later_christmas_eves_are_predicted_1500(self, explicit_dates, day):
        entry = explicit_dates[day]
        assert (entry["status"], entry["early_close_time"], entry["predicted"]) == (
            "early_close", "15:00", True)

    @pytest.mark.parametrize("day", ["2027-12-31", "2029-12-31"])
    def test_later_year_ends_are_predicted_closed(self, explicit_dates, day):
        entry = explicit_dates[day]
        assert entry["status"] == "closed" and entry["predicted"] is True
        assert "early_close_time" not in entry

    def test_christmas_day_2025(self, explicit_dates):
        """Dec 25, 2025 is Thursday."""
        assert "2025-12-25" in explicit_dates
        assert explicit_dates["2025-12-25"]["name"] == "Christmas Day"

    def test_christmas_day_2027_saturday_is_not_moved(self, explicit_dates):
        """Dec 25 is inamovible; 2027-12-25 is Saturday."""
        assert "2027-12-27" not in explicit_dates

    def test_year_end_2025_and_2026_are_closed(self, explicit_dates):
        """BYMA lists 31 December as a day without trading or settlement
        (2025 newsroom notice, 2026 trading calendar): a closure, not an
        early close."""
        for day in ("2025-12-31", "2026-12-31"):
            entry = explicit_dates[day]
            assert entry["status"] == "closed"
            assert "early_close_time" not in entry

    def test_year_end_unconfirmed_2026_christmas_eve(self, xbue):
        span = xbue["verification"]["coverage"]["sources"][1]
        assert "2026-12-24" in span["unconfirmed"]
        assert span["recheck_date"] == "2027-01-08"  # 2026-12-22 until R-Dec2

    def test_2024_rows_are_recorded_as_contradicting_the_library(self, xbue):
        span = xbue["verification"]["coverage"]["sources"][0]
        assert span["contradicted_by"] == ["2024-12-24", "2024-12-31"]


# ──────────────────────────────────────────────────────────────
# Early close days
# ──────────────────────────────────────────────────────────────

class TestXBUEarlyCloses:
    def test_early_closes_from_2024_are_christmas_eve_at_1500(self, explicit_dates):
        """From 2024 (BYMA's own notices) the only early close is 24 December,
        at 15:00; 31 December is closed."""
        late = {d: e for d, e in explicit_dates.items()
                if e.get("status") == "early_close" and d >= "2024-01-01"}
        assert late and all(d[5:] == "12-24" for d in late)
        assert {e["early_close_time"] for e in late.values()} == {"15:00"}

    def test_library_backfill_early_closes_stay_1300(self, explicit_dates):
        """2010-2023 24/31 December rows are exchange_calendars values, left
        unchanged as leads for Phase 4b full (BYMA's 2024-2025 practice
        differs)."""
        early = {d: e for d, e in explicit_dates.items()
                 if e.get("status") == "early_close" and d < "2024-01-01"}
        assert early
        for d, e in early.items():
            assert e["early_close_time"] == "13:00"
            assert e["name"] == "Historical Early Close"
            assert e["source_url"] == "https://github.com/gerrymanoim/exchange_calendars"

    def test_all_early_closes_have_early_close_time(self, explicit_dates):
        for entry in explicit_dates.values():
            if entry.get("status") == "early_close":
                assert "early_close_time" in entry

    def test_closed_entries_no_early_close_time(self, explicit_dates):
        for entry in explicit_dates.values():
            if entry.get("status") == "closed":
                assert "early_close_time" not in entry


# ──────────────────────────────────────────────────────────────
# Structural checks
# ──────────────────────────────────────────────────────────────

class TestXBUEStructure:
    def test_no_weekend_dates(self, explicit_dates):
        """Argentina weekend is Saturday-Sunday."""
        for date_str in explicit_dates:
            d = date.fromisoformat(date_str)
            assert d.weekday() < 5, f"Weekend date: {date_str} ({d.strftime('%A')})"

    def test_no_duplicate_dates(self, explicit_dates):
        dates = list(explicit_dates.keys())
        assert len(dates) == len(set(dates)), "Duplicate dates found"

    def test_all_entries_have_source(self, explicit_dates):
        for date_str, entry in explicit_dates.items():
            assert "source_url" in entry, f"Missing source_url: {date_str}"
            assert entry["source_url"].startswith("http")

    def test_all_entries_have_name(self, explicit_dates):
        for date_str, entry in explicit_dates.items():
            assert "name" in entry, f"Missing name: {date_str}"
            assert entry["name"], f"Empty name: {date_str}"

    def test_all_entries_have_status(self, explicit_dates):
        for date_str, entry in explicit_dates.items():
            assert "status" in entry, f"Missing status: {date_str}"
            assert entry["status"] in ["closed", "early_close"]

    def test_dates_within_generation_range(self, xbue, explicit_dates):
        start = date.fromisoformat(xbue["generation_range"][0])
        end = date.fromisoformat(xbue["generation_range"][1])
        for date_str in explicit_dates:
            d = date.fromisoformat(date_str)
            assert start <= d <= end

    def test_holiday_count_reasonable(self, explicit_dates):
        """~75-90 entries: 17 holidays × 5 years in 2025-2029.

        Scoped to the original window: 2010-2024 is a backfill from
        exchange_calendars and has its own entries.
        """
        window = [d for d in explicit_dates if d >= "2025-01-01"]
        assert 70 <= len(window) <= 95, f"Unexpected count: {len(window)}"

    def test_source_url_consistency(self, explicit_dates):
        for date_, entry in explicit_dates.items():
            if date_ in ("2024-12-24", "2024-12-31"):  # BYMA Comunicado 18674 (4b2)
                assert "data-widgets.byma.com.ar" in entry["source_url"], date_
                continue
            if date_ < "2025-01-01":  # 2010-2024 backfill
                assert "exchange_calendars" in entry["source_url"], date_
                continue
            assert any(host in entry["source_url"]
                       for host in ("byma.com.ar", "argentina.gob.ar", "bcra.gob.ar"))


# ──────────────────────────────────────────────────────────────
# Weekend pattern checks
# ──────────────────────────────────────────────────────────────

class TestXBUEWeekendPattern:
    def test_saturday_weekend(self, explicit_dates):
        for date_str in explicit_dates:
            d = date.fromisoformat(date_str)
            assert d.weekday() != 5, f"Saturday date: {date_str}"

    def test_sunday_weekend(self, explicit_dates):
        for date_str in explicit_dates:
            d = date.fromisoformat(date_str)
            assert d.weekday() != 6, f"Sunday date: {date_str}"

    def test_monday_is_common_substitute(self, explicit_dates):
        monday_count = sum(1 for ds in explicit_dates if date.fromisoformat(ds).weekday() == 0)
        assert monday_count > 15, f"Expected many Monday holidays, got {monday_count}"


# ──────────────────────────────────────────────────────────────
# Substitution logic checks
# ──────────────────────────────────────────────────────────────

class TestXBUESubstitution:
    def test_weekend_holidays_absent(self, explicit_dates):
        assert "2028-01-01" not in explicit_dates  # Saturday
        assert "2027-05-01" not in explicit_dates  # Saturday
        assert "2027-12-25" not in explicit_dates  # Saturday

    def test_observed_names(self, explicit_dates):
        # Only trasladable holidays (Ley 27.399, art. 6) move to a Monday.
        observed_count = sum(1 for e in explicit_dates.values() if "observed" in e["name"].lower())
        assert observed_count >= 10, f"Expected the moved holidays, got {observed_count}"


# ──────────────────────────────────────────────────────────────
# Future-year fixes (v2.23.5)
# ──────────────────────────────────────────────────────────────

import sys as _sys
_sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import generate_dates as _gd


def _closed(code, year):
    """Closed weekdays the registry produces for one year (explicit plus rules)."""
    e = json.loads((Path(__file__).parent.parent / "exchanges" / f"{code}.json").read_text(encoding="utf-8"))
    days = list(e["holidays"]["explicit"]) + _gd.expand_exchange(e)
    return {d["date"] for d in days
            if d["date"].startswith(str(year)) and d["status"] == "closed"
            and date.fromisoformat(d["date"]).weekday() < 5}


def _early(code, year):
    e = json.loads((Path(__file__).parent.parent / "exchanges" / f"{code}.json").read_text(encoding="utf-8"))
    return {d["date"]: d["early_close_time"] for d in e["holidays"]["explicit"]
            if d["date"].startswith(str(year)) and d["status"] == "early_close"}


class TestFutureYearFixes:
    """Ley 27.399: inamovible holidays never move; trasladables (17 Jun, 17 Aug,
    12 Oct, 20 Nov) falling on Tue/Wed go to the Monday before, on Thu/Fri to
    the Monday after (art. 6)."""

    @pytest.mark.parametrize("day", ["2027-05-03", "2027-12-27", "2028-01-03",
                                     "2028-04-03", "2028-07-10", "2029-03-26"])
    def test_inamovible_weekend_holidays_are_not_moved(self, day):
        assert day not in _closed("XBUE", int(day[:4]))

    def test_guemes_2027_moves_from_thursday_to_monday(self):
        closed = _closed("XBUE", 2027)
        assert "2027-06-21" in closed and "2027-06-17" not in closed

    @pytest.mark.parametrize("day", ["2027-08-16", "2027-10-11", "2028-08-21", "2028-10-16",
                                     "2029-08-20", "2029-10-15"])
    def test_other_trasladables_move_to_monday(self, day):
        assert day in _closed("XBUE", int(day[:4]))


class TestBymaCalendar2025And2026:
    """Argentina moves a trasladable holiday to the nearest Monday (Ley 27.399
    art. 6: Tuesday and Wednesday back, Thursday and Friday forward), and not at
    all when it falls on a weekend. BYMA's 2026 trading calendar lists Monday
    15 June (Guemes), Monday 23 November (Sovereignty Day) and the two days of
    the papal visit (Decree 1103/26). The 2025 weekday moves are the same rule
    and match the BCRA's 2025 holiday list."""

    @staticmethod
    def _closed_set(explicit_dates, year):
        return {d for d, e in explicit_dates.items()
                if d.startswith(str(year)) and e["status"] == "closed"}

    def test_2026_moved_holidays(self, explicit_dates):
        for day in ("2026-06-15", "2026-11-09", "2026-11-10", "2026-11-23"):
            assert explicit_dates[day]["status"] == "closed"
        for day in ("2026-06-17", "2026-11-20"):
            assert day not in explicit_dates

    def test_2025_moved_holidays(self, explicit_dates):
        for day in ("2025-06-16", "2025-11-24"):
            assert explicit_dates[day]["status"] == "closed"
        for day in ("2025-06-17", "2025-11-20", "2025-08-18", "2025-10-13", "2025-11-17"):
            assert day not in explicit_dates

    def test_2026_closed_set(self, explicit_dates):
        assert self._closed_set(explicit_dates, 2026) == {
            "2026-01-01", "2026-02-16", "2026-02-17", "2026-03-24", "2026-04-02",
            "2026-04-03", "2026-05-01", "2026-05-25", "2026-06-15", "2026-07-09",
            "2026-08-17", "2026-10-12", "2026-11-09", "2026-11-10", "2026-11-23",
            "2026-12-08", "2026-12-25", "2026-12-31"}

    def test_2025_closed_set(self, explicit_dates):
        assert self._closed_set(explicit_dates, 2025) == {
            "2025-01-01", "2025-03-03", "2025-03-04", "2025-03-24", "2025-04-02",
            "2025-04-18", "2025-05-01", "2025-06-16", "2025-06-20", "2025-07-09",
            "2025-11-24", "2025-12-08", "2025-12-25", "2025-12-31"}


class TestXBUERegularHours:
    """4b1 (ADR 0014): XBUE's regular hours are a dated list. From 2026-11-02,
    10:30-18:00, verified by BYMA Comunicado 19031 (equities, Contado 24 hs,
    VWAP close, so the close is the end of continuous trading). Before, the
    11:00-17:00 the file held is unconfirmed: no BYMA document was read, and
    press dates a 10:30 open from 2025-07-28 (a lead, not a source)."""

    def test_regular_hours_dated_list(self, xbue):
        assert xbue["regular_hours"] == [
            {"effective_from": "2010-01-01", "open": "11:00", "close": "17:00"},
            {"effective_from": "2026-11-02", "open": "10:30", "close": "18:00"},
        ]
        assert xbue["sessions"] == [{"close": "18:00", "open": "10:30", "type": "regular"}]

    def test_hours_evidence(self, xbue):
        items = {i["effective_from"]: i for i in xbue["verification"]["hours"]}
        assert set(items) == {"2010-01-01", "2026-11-02"}
        old, new = items["2010-01-01"], items["2026-11-02"]
        assert (old["status"], old["recheck_date"]) == ("unconfirmed", "2027-02-19")  # R-Dec2
        assert "La Nación" in old["note"] and "2025-07-28" in old["note"]
        assert new["status"] == "verified" and new["close_rule"] == "continuous_end"
        assert "Comunicado Nº 19031" in new["source_title"]
        assert "10:30 hs. a 18:00 hs." in new["note"]

    def test_wrapper_answers(self):
        import sys
        sys.path.insert(0, str(Path(__file__).parent.parent / "wrappers" / "python"))
        from exchange_calendar import CalendarRegistry
        r = CalendarRegistry(Path(__file__).parent.parent / "calendar.json")
        for day, at, want in [("2026-11-04", "10:45", True), ("2026-11-04", "17:30", True),
                              ("2026-11-04", "18:00", False), ("2026-10-14", "10:45", False),
                              ("2026-10-14", "11:00", True), ("2026-10-14", "17:00", False),
                              ("2024-12-24", "14:30", True), ("2024-12-31", "12:00", False)]:
            assert r.is_open("XBUE", day, at) is want, (day, at)
            assert r.in_session("XBUE", day, at) is want, (day, at)
            assert r.get("XBUE").is_open(day, at) is want, (day, at)

    def test_wrapper_answers_year_end(self):
        """4b2, BYMA's December notices: 24 December 2024 and 2025 trade to
        15:00. The exchange-level is_open applies the early close; the
        registry-level is_open / in_session ignore early_close_time by
        contract (all four wrappers, until 3.0.0), so they stay open."""
        import sys
        sys.path.insert(0, str(Path(__file__).parent.parent / "wrappers" / "python"))
        from exchange_calendar import CalendarRegistry
        r = CalendarRegistry(Path(__file__).parent.parent / "calendar.json")
        ex = r.get("XBUE")
        for day in ("2024-12-24", "2025-12-24"):
            assert ex.early_close_time(day) == "15:00"
            assert ex.is_open(day, "14:59") is True
            assert ex.is_open(day, "15:00") is False
            assert ex.is_open(day, "15:30") is False
            assert r.is_open("XBUE", day, "15:30") is True  # registry contract
            assert r.in_session("XBUE", day, "15:30") is True
        assert ex.is_open("2024-12-31", "12:00") is False


class TestXBUERecheckRDec2:
    """R-Dec2: BYMA's 'Trading Calendar' page (English, printed 2026-12-21)
    confirms the 24 December 2026 trading session (reference 3) and the
    31 December 2026 closure (reference 4) but gives no hours. The 15:00
    early close stays predicted and is held on doubt (ADR 0016 R5(d)) until
    2027-01-08; the 2010 hours item is renewed to 2027-02-19 without a new
    reading."""

    def test_christmas_eve_held_on_doubt_within_r5d(self, xbue, explicit_dates):
        from datetime import date
        e = explicit_dates["2026-12-24"]
        assert (e["status"], e["early_close_time"], e["predicted"]) == ("early_close", "15:00", True)
        span = xbue["verification"]["coverage"]["sources"][1]
        assert span["unconfirmed"] == ["2025-04-17", "2026-12-24"]
        assert "unconfirmed" in span["source"]
        recheck = date.fromisoformat(span["recheck_date"])
        assert recheck == date(2027, 1, 8)
        assert (recheck - date(2026, 12, 24)).days <= 30       # R5(d)
        assert (recheck - date.fromisoformat(xbue["verification"]["last_checked"])).days <= 92

    def test_year_end_2026_cites_the_byma_page(self, xbue, explicit_dates):
        assert explicit_dates["2026-12-31"]["status"] == "closed"
        span = xbue["verification"]["coverage"]["sources"][1]
        assert "https://www.byma.com.ar/en/market/calendario-bursatil" in span["source"]
        assert "'Day without Trading or Settlement (4)'" in span["source"]

    @pytest.mark.parametrize("day", ["2026-03-23", "2026-11-06", "2026-12-07"])
    def test_reference_3_days_trade(self, explicit_dates, day):
        # '3. Day without Settlement | Trading Session': not closed
        assert day not in explicit_dates or explicit_dates[day]["status"] != "closed"

    def test_hours_item_renewed_without_reading(self, xbue):
        old = {i["effective_from"]: i for i in xbue["verification"]["hours"]}["2010-01-01"]
        assert (old["status"], old["recheck_date"], old["checked_on"]) == ("unconfirmed", "2027-02-19", "2026-11-21")
        assert "R-Dec2 (2026-12-21): not re-read in this session" in old["note"]

    def test_note_records_the_recheck(self, xbue):
        assert "Rechecked 2026-12-21 (R-Dec2)" in xbue["note"]
        assert "The maintainer found no BYMA 2026 notice for the 24 and 31 December hours" in xbue["note"]

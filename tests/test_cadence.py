"""tools/cadence.py, the ecosystem's review_by rule (session SENT-A).

Copied from slimissa/iso3166 at v1.15.10 (39241a9): refresh_cadence is
monthly, quarterly or yearly, and review_by = vendored_at + 1, 3 or 12
calendar months, same day of month, clamped to the month's last day.
"""
import sys
from datetime import date
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import cadence  # noqa: E402


@pytest.mark.parametrize("vendored_at, cad, review_by", [
    ("2026-12-29", "monthly", "2027-01-29"),
    ("2026-12-29", "quarterly", "2027-03-29"),
    ("2026-12-29", "yearly", "2027-12-29"),
    ("2027-01-31", "monthly", "2027-02-28"),    # clamp
    ("2028-01-31", "monthly", "2028-02-29"),    # clamp, leap year
    ("2027-11-30", "quarterly", "2028-02-29"),  # clamp, leap year, year rollover
    ("2028-02-29", "yearly", "2029-02-28"),     # clamp from a leap day
])
def test_review_by(vendored_at, cad, review_by):
    assert cadence.review_by(vendored_at, cad) == review_by


def test_add_months_matches_review_by():
    assert cadence.add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)


@pytest.mark.parametrize("cad", ["rare", "weekly", "Monthly", "", None])
def test_invalid_cadence_rejected(cad):
    with pytest.raises(ValueError):
        cadence.review_by("2026-12-29", cad)


def test_vocabulary():
    assert cadence.CADENCE_MONTHS == {"monthly": 1, "quarterly": 3, "yearly": 12}


def test_header_names_the_source():
    first = (TOOLS / "cadence.py").read_text(encoding="utf-8").splitlines()[0]
    assert "slimissa/iso3166" in first and "v1.15.10" in first and "39241a980cab" in first

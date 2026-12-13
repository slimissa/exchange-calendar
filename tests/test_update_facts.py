#!/usr/bin/env python3
"""
test_update_facts.py — Unit tests for update_facts.py.

Tests that the facts generator:
    1. Counts exchanges and each fetcher_status from calendar.json
    2. Derives fetchers_registered and exchanges_blocked_total from them
    3. Counts export files by extension at the repository root only
    4. Writes sorted, stable JSON, and --check passes right after a write
    5. --check exits 1 and names the fact when the tree has moved on
    6. --check compares tests_total by default and catches a stale count;
       --no-tests skips it and says so (4c-R5)
    7. Exits 2 for an unreadable calendar.json, an unknown status, a missing
       facts.json, and a failed test collection
    8. The real docs/facts.json matches the real tree

Run:
    python3 -m pytest tests/test_update_facts.py -v
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import update_facts as uf


def make_tree(tmp_path, statuses=("implemented", "implemented", "ci_unreachable", "blocked", "none", "none")):
    exchanges = [{"code": f"X{i:03d}", "fetcher_status": s} for i, s in enumerate(statuses)]
    (tmp_path / "calendar.json").write_text(json.dumps({"exchanges": exchanges, "meta": {}}))
    (tmp_path / "docs").mkdir()
    for name in ("a.sql", "b.sql", "t.csv", "t.european.csv", "t.tsv", "t.parquet"):
        (tmp_path / name).write_text("x")
    (tmp_path / "tests").mkdir()
    for name in ("test_xaaa_holidays.py", "test_xbbb_holidays.py", "test_validate.py", "helper_holidays.py"):
        (tmp_path / "tests" / name).write_text("x")
    return tmp_path


class TestDerive:
    def test_counts(self, tmp_path):
        f = uf.derive(make_tree(tmp_path), with_tests=False)
        assert f["exchanges_total"] == 6
        assert f["fetchers_implemented"] == 2
        assert f["fetchers_ci_unreachable"] == 1
        assert f["fetchers_blocked"] == 1
        assert f["exchanges_no_fetcher"] == 2

    def test_derived_totals(self, tmp_path):
        f = uf.derive(make_tree(tmp_path), with_tests=False)
        assert f["fetchers_registered"] == 4
        assert f["exchanges_blocked_total"] == 3
        assert f["fetchers_registered"] + f["exchanges_no_fetcher"] == f["exchanges_total"]

    def test_file_counts(self, tmp_path):
        f = uf.derive(make_tree(tmp_path), with_tests=False)
        assert (f["sql_files"], f["csv_tsv_files"], f["parquet_files"]) == (2, 3, 1)

    def test_test_files_count_matches_only_holiday_test_files(self, tmp_path):
        assert uf.derive(make_tree(tmp_path), with_tests=False)["test_files_count"] == 2

    def test_files_in_subdirectories_are_not_counted(self, tmp_path):
        root = make_tree(tmp_path)
        (root / "docs" / "nested.sql").write_text("x")
        assert uf.derive(root, with_tests=False)["sql_files"] == 2

    def test_no_tests_key_without_tests(self, tmp_path):
        assert "tests_total" not in uf.derive(make_tree(tmp_path), with_tests=False)

    def test_keys_are_sorted(self, tmp_path):
        keys = list(uf.derive(make_tree(tmp_path), with_tests=False))
        assert keys == sorted(keys)


def add_holidays(root):
    """Holiday entries and a triage file for the 4e3 facts."""
    cal = json.loads((root / "calendar.json").read_text())
    cal["exchanges"][0]["holidays"] = {
        "explicit": [
            {"date": "2027-01-01", "status": "closed", "predicted": True},
            {"date": "2027-03-09", "status": "closed", "predicted": False},
            {"date": "2027-12-24", "status": "early_close"},
            {"date": "2027-12-31", "status": "delayed_open", "predicted": True},
        ],
        "generated": [{"date": "2027-05-01", "status": "closed"}],
    }
    cal["exchanges"][1]["holidays"] = {"explicit": [{"date": "2028-01-01", "status": "closed"}]}
    (root / "calendar.json").write_text(json.dumps(cal))
    (root / "docs" / "divergence_triage.json").write_text(json.dumps({"entries": [
        {"exchange": "X000", "verdict": "unpublished", "dates": ["2027-01-01", "2028-01-01"]},
        {"exchange": "X001", "verdict": "unpublished", "dates": ["2027-01-01"]},
        {"exchange": "X001", "verdict": "library_error", "dates": ["2026-01-01"]},
    ]}))
    return root


class TestHolidayFacts:
    """Session 4e3 (ADR 0016 R13): holiday entry counts and the triage count."""

    def test_explicit_counts(self, tmp_path):
        f = uf.derive(add_holidays(make_tree(tmp_path)), with_tests=False)
        assert f["holidays_explicit"] == 5
        assert (f["holidays_explicit_closed"], f["holidays_explicit_early_close"],
                f["holidays_explicit_delayed_open"]) == (3, 1, 1)
        assert f["holidays_generated"] == 1

    def test_predicted_counts_only_true(self, tmp_path):
        # An explicit `predicted: false` (ADR 0016 R6) and an absent field are not predicted.
        assert uf.derive(add_holidays(make_tree(tmp_path)), with_tests=False)["holidays_predicted"] == 2

    def test_unpublished_counts_each_listed_string(self, tmp_path):
        # One per date string, across entries; library_error dates do not count.
        f = uf.derive(add_holidays(make_tree(tmp_path)), with_tests=False)
        assert f["triage_unpublished_dates"] == 3

    def test_no_triage_file_omits_the_fact(self, tmp_path):
        assert "triage_unpublished_dates" not in uf.derive(make_tree(tmp_path), with_tests=False)

    def test_exchanges_without_holidays_count_zero(self, tmp_path):
        f = uf.derive(make_tree(tmp_path), with_tests=False)
        assert f["holidays_explicit"] == 0 and f["holidays_predicted"] == 0

    def test_malformed_triage_is_exit_two(self, tmp_path, capsys):
        root = make_tree(tmp_path)
        (root / "docs" / "divergence_triage.json").write_text("{\"entries\": [{\"verdict\": \"unpublished\"}]}")
        assert uf.main(["--root", str(root), "--check", "--no-tests"]) == 2
        assert "divergence_triage.json" in capsys.readouterr().err


class TestCheck:
    COLLECTED = 7  # stand-in for `pytest --collect-only` in a tmp tree

    @pytest.fixture(autouse=True)
    def fake_collection(self, monkeypatch):
        monkeypatch.setattr(uf, "count_tests", lambda root: self.COLLECTED)

    def write(self, root):
        assert uf.main(["--root", str(root)]) == 0
        assert json.loads((root / "docs" / "facts.json").read_text())["tests_total"] == self.COLLECTED

    def test_passes_right_after_write(self, tmp_path, capsys):
        root = make_tree(tmp_path)
        self.write(root)
        assert uf.main(["--root", str(root), "--check"]) == 0
        out = capsys.readouterr().out
        # 15: + exchanges_from_2010, _2021, _2025 (4c-final); 16: + hours
        # verified (4b1); 17: + hours history verified (4b3); 23: + six holiday
        # entry counts (4e3; no triage file in this tree)
        assert "(23 facts)" in out and "not compared" not in out

    def test_fails_when_tree_moves(self, tmp_path, capsys):
        root = make_tree(tmp_path)
        self.write(root)
        (root / "c.sql").write_text("x")
        assert uf.main(["--root", str(root), "--check"]) == 1
        assert "sql_files" in capsys.readouterr().out

    def test_fails_when_facts_json_is_edited(self, tmp_path, capsys):
        root = make_tree(tmp_path)
        self.write(root)
        p = root / "docs" / "facts.json"
        d = json.loads(p.read_text()); d["exchanges_total"] = 99; p.write_text(json.dumps(d))
        assert uf.main(["--root", str(root), "--check"]) == 1
        assert "exchanges_total" in capsys.readouterr().out

    def test_stale_tests_total_is_caught(self, tmp_path, capsys):
        """The 4c-R4 miss: facts.json said 5718, the tree had 5720, and the
        bare --check passed. It must now fail and name the fact."""
        root = make_tree(tmp_path)
        self.write(root)
        p = root / "docs" / "facts.json"
        d = json.loads(p.read_text()); d["tests_total"] = self.COLLECTED - 2; p.write_text(json.dumps(d))
        assert uf.main(["--root", str(root), "--check"]) == 1
        out = capsys.readouterr().out
        assert f"DIFF  tests_total: facts.json has {self.COLLECTED - 2}, the tree has {self.COLLECTED}" in out

    def test_no_tests_skips_tests_total_and_says_so(self, tmp_path, capsys):
        root = make_tree(tmp_path)
        self.write(root)
        p = root / "docs" / "facts.json"
        d = json.loads(p.read_text()); d["tests_total"] = 1; p.write_text(json.dumps(d))
        assert uf.main(["--root", str(root), "--check", "--no-tests"]) == 0
        # 14: + exchanges_from_2010, _2021, _2025 (4c-final)
        assert "(22 facts) (tests_total not compared: --no-tests)" in capsys.readouterr().out

    def test_with_tests_is_a_no_op_alias(self, tmp_path):
        root = make_tree(tmp_path)
        self.write(root)
        p = root / "docs" / "facts.json"
        d = json.loads(p.read_text()); d["tests_total"] = 1; p.write_text(json.dumps(d))
        assert uf.main(["--root", str(root), "--check", "--with-tests"]) == 1


class TestCollection:
    def test_failed_collection_exits_2(self, tmp_path, capsys):
        root = make_tree(tmp_path)  # no tests/ directory: collection must fail loudly
        (root / "docs" / "facts.json").write_text(uf.render(uf.derive(root, with_tests=False)))
        assert uf.main(["--root", str(root), "--check"]) == 2
        assert "pytest --collect-only failed" in capsys.readouterr().err


class TestExitTwo:
    def test_missing_calendar(self, tmp_path, capsys):
        (tmp_path / "docs").mkdir()
        assert uf.main(["--root", str(tmp_path), "--check"]) == 2
        assert "calendar.json" in capsys.readouterr().err

    def test_unknown_status(self, tmp_path, capsys):
        root = make_tree(tmp_path, statuses=("working",))
        assert uf.main(["--root", str(root), "--check"]) == 2
        assert "fetcher_status" in capsys.readouterr().err

    def test_missing_facts_json(self, tmp_path, capsys):
        root = make_tree(tmp_path)
        assert uf.main(["--root", str(root), "--check"]) == 2
        assert "facts.json" in capsys.readouterr().err


class TestRealTree:
    def test_real_facts_match_the_tree(self):
        assert uf.main(["--check"]) == 0

    def test_real_facts_are_consistent(self):
        f = json.loads((ROOT / "docs" / "facts.json").read_text())
        assert f["fetchers_registered"] + f["exchanges_no_fetcher"] == f["exchanges_total"]
        assert f["exchanges_blocked_total"] == f["fetchers_blocked"] + f["exchanges_no_fetcher"]

    def test_real_predicted_count_matches_the_exchange_files(self):
        # calendar.json is a projection of exchanges/*.json; the count must agree.
        n = sum(1 for p in (ROOT / "exchanges").glob("*.json")
                for h in json.loads(p.read_text())["holidays"]["explicit"] if h.get("predicted") is True)
        assert json.loads((ROOT / "docs" / "facts.json").read_text())["holidays_predicted"] == n

    def test_one_holiday_test_file_per_exchange(self):
        f = json.loads((ROOT / "docs" / "facts.json").read_text())
        assert f["test_files_count"] == f["exchanges_total"]

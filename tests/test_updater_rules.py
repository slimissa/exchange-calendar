"""The automated updater's write rules (session 4e2.3; maintainer rules of
2026-12-07).

U1 a fetched row with the same date, status and times as an existing explicit
   row changes nothing: the existing row is kept byte for byte.
U2 an existing explicit row the fetch lacks is kept and reported "not on page".
U3 a row the registry already answers identically through a recurrence rule
   adds nothing ("covered by rule").
U4 a new row, or one that differs in status or time, is written as fetched and
   flagged "needs evidence".
U6 the summary (the PR body) lists every change per MIC, grouped.
D1 for an existing file only holidays.explicit is written; every other key is
   copied unchanged.
D2 files are written in the repo's canonical form; a run that changes no row
   leaves the file byte-identical.
D3 an exchange without a current file is reported only.
D4 a row dated on one of the exchange's weekend_days adds nothing.
D5 an early_close without early_close_time (or a delayed_open without
   delayed_open_time) is refused.
D8 the XIST and XSTC fetchers are report-only.

Synthetic registries in tmp_path; no live fetch; exchanges/*.json is only read.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from update_from_exchange import (  # noqa: E402
    BMEMadridFetcher, ExchangeData, ExchangeFetcher, FetchStatus, HolidayEntry,
    REPORT_ONLY_FETCHERS, RegistryUpdater, apply_explicit_plan,
    canonical_exchange_json, plan_explicit_update, summary_markdown,
)

URL = "https://example.invalid/calendar"


def _file(explicit, **extra):
    """A current file carrying every curated key the updater must not touch."""
    data = {
        "code": "XTST", "mic": "XTST", "name": "Curated Exchange Name",
        "timezone": "Europe/Paris", "weekend_days": [5, 6],
        "regular_hours": {"open": "09:00", "close": "11:30"},   # dict form
        "extended_hours": {}, "sessions": [],
        "holidays": {
            "explicit": explicit,
            "recurrence_rules": [
                {"rule": "fixed_date", "month": 12, "day": 25,
                 "name": "Christmas Day", "status": "closed"},
            ],
        },
        "ad_hoc_closures": [],
        "generation_range": ["2026-01-01", "2027-12-31"],
        "verification": {"last_checked": "2026-11-21", "coverage": {"sources": [
            {"from": "2026-01-01", "to": "2027-12-31", "source": "curated label"}]}},
        "note": "Curated note.",
        "confidence": {"2026": {"source": "manual", "note": "verified"}},
        "country": "Testland", "country_code": "TL", "fetcher_status": "stable",
    }
    data.update(extra)
    return data


CURATED_ROW = {"date": "2026-05-01", "name": "Fête du Travail (curated)", "status": "closed",
               "source_url": "https://exchange.invalid/notice-123", "predicted": False}
CURATED_EARLY = {"date": "2026-12-24", "name": "Christmas Eve", "status": "early_close",
                 "early_close_time": "13:00", "source_url": "https://exchange.invalid/notice-9"}


def _row(date, name="Fetched", status="closed", **kw):
    row = {"date": date, "name": name, "status": status, "source_url": URL}
    row.update(kw)
    return row


# --- U1 -----------------------------------------------------------------------

def test_u1_identical_row_is_kept_byte_for_byte():
    cur = _file([CURATED_ROW, CURATED_EARLY])
    plan = plan_explicit_update("XTST", cur, [
        _row("2026-05-01", "Labour Day"),
        _row("2026-12-24", "Xmas Eve", "early_close", early_close_time="13:00")])
    assert not plan.writes and plan.unchanged == 2
    assert plan.explicit[0] is CURATED_ROW and plan.explicit[1] is CURATED_EARLY


# --- U2 -----------------------------------------------------------------------

def test_u2_row_absent_from_fetch_is_kept_and_reported():
    cur = _file([CURATED_ROW, CURATED_EARLY])
    plan = plan_explicit_update("XTST", cur, [_row("2026-05-01")])
    assert plan.kept_not_on_page == [CURATED_EARLY]
    assert CURATED_EARLY in plan.explicit and not plan.writes
    assert any(l.startswith("- kept (not on page): 2026-12-24") for l in plan.lines())


# --- U3 -----------------------------------------------------------------------

def test_u3_rule_covered_date_adds_no_row():
    cur = _file([CURATED_ROW])
    plan = plan_explicit_update("XTST", cur, [_row("2026-05-01"), _row("2026-12-25", "Xmas")])
    assert [r["date"] for r in plan.covered_by_rule] == ["2026-12-25"]
    assert not plan.writes and len(plan.explicit) == 1


def test_u3_rule_date_with_other_status_is_u4():
    cur = _file([CURATED_ROW])
    plan = plan_explicit_update("XTST", cur, [
        _row("2026-12-25", "Xmas", "early_close", early_close_time="12:00")])
    assert [r["date"] for r in plan.added] == ["2026-12-25"] and plan.writes


# --- D4 -----------------------------------------------------------------------

def test_d4_weekend_row_adds_no_row():
    cur = _file([CURATED_ROW])
    plan = plan_explicit_update("XTST", cur, [_row("2026-05-02", "Saturday holiday")])
    assert [r["date"] for r in plan.covered_by_weekend] == ["2026-05-02"]
    assert not plan.writes


def test_d4_uses_the_files_own_weekend_days():
    cur = _file([CURATED_ROW], weekend_days=[4, 5])          # Friday-Saturday
    plan = plan_explicit_update("XTST", cur, [_row("2026-05-03", "Sunday holiday")])
    assert [r["date"] for r in plan.added] == ["2026-05-03"]


# --- D5 -----------------------------------------------------------------------

@pytest.mark.parametrize("row,why", [
    (_row("2026-12-31", status="early_close"), "early_close without early_close_time"),
    (_row("2026-12-31", status="delayed_open"), "delayed_open without delayed_open_time"),
])
def test_d5_status_without_time_is_refused(row, why):
    cur = _file([CURATED_EARLY])
    plan = plan_explicit_update("XTST", cur, [row])
    assert plan.refused == [(row, f"fetcher defect: {why}")] and not plan.writes


def test_d5_refusal_does_not_erase_an_existing_time():
    cur = _file([CURATED_EARLY])
    plan = plan_explicit_update("XTST", cur, [_row("2026-12-24", status="early_close")])
    assert plan.refused and plan.explicit == [CURATED_EARLY] and not plan.writes


# --- U4 -----------------------------------------------------------------------

def test_u4_new_and_changed_rows_are_written_and_flagged():
    cur = _file([CURATED_ROW, CURATED_EARLY])
    new = _row("2026-08-07", "Independence Day")
    changed = _row("2026-12-24", "Christmas Eve", "closed")
    plan = plan_explicit_update("XTST", cur, [_row("2026-05-01"), new, changed])
    assert plan.writes and plan.added == [new] and plan.changed == [(CURATED_EARLY, changed)]
    assert plan.explicit == [CURATED_ROW, new, changed]          # date order, in place
    text = "\n".join(plan.lines())
    assert "- added (needs evidence): 2026-08-07 closed \"Independence Day\"" in text
    assert "- changed (needs evidence): 2026-12-24 early_close 13:00" in text


def test_u4_time_change_is_a_change():
    cur = _file([CURATED_EARLY])
    plan = plan_explicit_update("XTST", cur, [
        _row("2026-12-24", status="early_close", early_close_time="14:00")])
    assert len(plan.changed) == 1 and plan.writes


# --- D8 -----------------------------------------------------------------------

@pytest.mark.parametrize("mic", sorted(REPORT_ONLY_FETCHERS))
def test_d8_report_only_fetchers_never_write(mic):
    cur = _file([CURATED_EARLY], code=mic, mic=mic)
    plan = plan_explicit_update(mic, cur, [_row("2026-08-07"),
                                           _row("2026-12-24", "Eve", "closed")])
    assert plan.added and plan.changed and not plan.writes
    assert plan.explicit == [CURATED_EARLY]
    lines = plan.lines()
    assert lines[0].startswith("- **report only (D8)**")
    assert "needs evidence" not in "\n".join(lines)


# --- D1, D2, D3 through update_exchange -----------------------------------------

class _StubFetcher(ExchangeFetcher):
    def __init__(self, mic, rows):
        super().__init__(mic=mic, name="Fetcher's own name", source_url=URL)
        self.rows = rows

    def parse_html(self, html):
        return []

    def fetch(self):
        return ExchangeData(code=self.mic, mic=self.mic, name="Fetcher's own name",
                            timezone="UTC", regular_open="10:00", regular_close="16:00",
                            holidays=[HolidayEntry(**r) for r in self.rows])


def _registry(tmp_path, data, rows, mic="XTST"):
    (tmp_path / "exchanges").mkdir()
    path = tmp_path / "exchanges" / f"{mic}.json"
    if data is not None:
        path.write_text(canonical_exchange_json(data), encoding="utf-8")
    updater = RegistryUpdater(tmp_path, use_cache=False)
    updater.fetchers.register(_StubFetcher(mic, rows))
    return updater, path


def test_d1_only_explicit_changes_and_curated_keys_stay(tmp_path):
    cur = _file([CURATED_ROW, CURATED_EARLY])
    before_text = canonical_exchange_json(cur)
    updater, path = _registry(tmp_path, cur, [
        dict(date="2026-05-01", name="Labour Day", source_url=URL),
        dict(date="2026-08-07", name="Independence Day", source_url=URL)])
    status, _ = updater.update_exchange("XTST", dry_run=False)
    assert status == FetchStatus.UPDATED
    after = json.loads(path.read_text(encoding="utf-8"))
    before = json.loads(before_text)
    for key in set(before) | set(after):
        if key != "holidays":
            assert after.get(key) == before.get(key), key
    assert after["holidays"]["recurrence_rules"] == before["holidays"]["recurrence_rules"]
    assert after["regular_hours"] == {"open": "09:00", "close": "11:30"}
    assert after["name"] == "Curated Exchange Name"
    assert after["holidays"]["explicit"] == [CURATED_ROW, {
        "date": "2026-08-07", "name": "Independence Day", "status": "closed",
        "source_url": URL}, CURATED_EARLY]
    assert path.read_text(encoding="utf-8") == canonical_exchange_json(after)   # D2


def test_d2_no_change_run_is_byte_identical(tmp_path):
    cur = _file([CURATED_ROW, CURATED_EARLY])
    updater, path = _registry(tmp_path, cur, [
        dict(date="2026-05-01", name="Other name", source_url="https://other.invalid"),
        dict(date="2026-12-25", name="Xmas", source_url=URL)])           # U1 + U3
    before = path.read_bytes()
    status, _ = updater.update_exchange("XTST", dry_run=False)
    assert status == FetchStatus.UNCHANGED
    assert path.read_bytes() == before


def test_d2_canonical_form_is_the_repos_own():
    for path in sorted((ROOT / "exchanges").glob("*.json")):
        text = path.read_text(encoding="utf-8")
        assert canonical_exchange_json(json.loads(text)) == text, path.name


def test_d3_new_exchange_creates_no_file(tmp_path):
    updater, path = _registry(tmp_path, None, [dict(date="2026-05-01", name="X", source_url=URL)])
    status, message = updater.update_exchange("XTST", dry_run=False)
    assert status == FetchStatus.NEW_EXCHANGE and "D3" in message
    assert not path.exists()


# --- U6 -------------------------------------------------------------------------

def test_u6_summary_groups_per_mic(tmp_path):
    cur = _file([CURATED_ROW, CURATED_EARLY])
    plans = {
        "XTST": plan_explicit_update("XTST", cur, [
            _row("2026-08-07", "Independence Day"), _row("2026-12-25", "Xmas"),
            _row("2026-05-02", "Sat"), _row("2026-12-31", status="early_close")]),
        "XIST": plan_explicit_update("XIST", _file([], code="XIST", mic="XIST"),
                                     [_row("2026-01-02", "will take place on Friday")]),
    }
    results = {"XTST": (FetchStatus.UPDATED, "Added 1 date(s): 2026-08-07"),
               "XIST": (FetchStatus.UNCHANGED, None),
               "XNEW": (FetchStatus.NEW_EXCHANGE, "New exchange: X"),
               "XFAIL": (FetchStatus.FAILED, "Failed to fetch page"),
               "XOK": (FetchStatus.UNCHANGED, None)}
    text = summary_markdown(results, plans)
    assert "Files written: XTST." in text
    xtst = text.split("### XTST\n")[1].split("\n\n")[0].splitlines()
    assert xtst == [
        '- added (needs evidence): 2026-08-07 closed "Independence Day" <https://example.invalid/calendar>',
        '- kept (not on page): 2026-05-01 closed "Fête du Travail (curated)"',
        '- kept (not on page): 2026-12-24 early_close 13:00 "Christmas Eve"',
        '- covered by rule: 2026-12-25 closed "Xmas"',
        '- covered by weekend: 2026-05-02 closed "Sat"',
        '- refused (fetcher defect: early_close without early_close_time): '
        '2026-12-31 early_close "Fetched" <https://example.invalid/calendar>',
    ]
    assert "### XIST\n- **report only (D8)**" in text
    assert "### XNEW\n- new exchange: no file exists; nothing written (D3)." in text
    assert "### XFAIL\n- failed: Failed to fetch page" in text
    assert "Unchanged: XOK." in text


def test_u6_write_summary_default_path_is_git_ignored(tmp_path):
    updater = RegistryUpdater(tmp_path, use_cache=False)
    path = updater.write_summary({})
    assert path == tmp_path / "logs" / "update-summary.md"
    assert "logs/" in (ROOT / ".gitignore").read_text().splitlines()


def test_workflow_passes_the_summary_as_body_path():
    wf = (ROOT / ".github" / "workflows" / "update-exchange.yml").read_text()
    assert "body-path: logs/update-summary.md" in wf
    assert "\n          body: |" not in wf


# --- real data --------------------------------------------------------------------

def test_xmad_2026_11_29_fixture_writes_nothing():
    html = (ROOT / "tests" / "fixtures" / "xmad_calendar_2026-11-29.html").read_text(encoding="utf-8")
    rows = [h.to_dict() for h in BMEMadridFetcher().parse_html(html)]
    cur = json.loads((ROOT / "exchanges" / "XMAD.json").read_text(encoding="utf-8"))
    plan = plan_explicit_update("XMAD", cur, rows)
    assert len(rows) == 12 and plan.unchanged == 12
    assert not (plan.writes or plan.added or plan.changed or plan.refused
                or plan.kept_not_on_page or plan.covered_by_rule or plan.covered_by_weekend)


def test_idempotence_over_every_real_file():
    """Fetched rows = the file's own explicit rows: nothing to write, and the
    write path reproduces every file byte for byte."""
    for path in sorted((ROOT / "exchanges").glob("*.json")):
        text = path.read_text(encoding="utf-8")
        cur = json.loads(text)
        plan = plan_explicit_update(cur["code"], cur, list(cur["holidays"]["explicit"]))
        assert not plan.writes and not plan.refused, path.name
        assert canonical_exchange_json(apply_explicit_plan(cur, plan)) == text, path.name

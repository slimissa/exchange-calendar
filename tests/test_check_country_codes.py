"""Tests for tools/check_country_codes.py."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import check_country_codes as ccc  # noqa: E402


# ── Fixtures ────────────────────────────────────────────────────────

def _make_snapshot(tmp_path: Path, entries: list[tuple[str, str]]) -> Path:
    """entries is a list of (alpha_2, name) tuples."""
    snap = tmp_path / "iso3166_snapshot.json"
    snap.write_text(json.dumps({
        "meta": {"version": "0.0.0-test"},
        "countries": {
            "active": [{"alpha_2": c, "name": n} for c, n in entries]
        },
    }, indent=2))
    return snap


def _make_exchange(tmp_path: Path, mic: str, code: str | None, name: str | None) -> Path:
    d = {
        "code": mic, "mic": mic, "name": f"Test {mic}",
        "timezone": "UTC",
        "regular_hours": {"open": "09:00", "close": "17:00"},
        "holidays": {"explicit": [], "recurrence_rules": []},
        "generation_range": ["2025-01-01", "2025-12-31"],
    }
    if code is not None:
        d["country_code"] = code
    if name is not None:
        d["country"] = name
    exch = tmp_path / "exchanges"
    exch.mkdir(exist_ok=True)
    (exch / f"{mic}.json").write_text(json.dumps(d, indent=2))
    return exch


# ── Happy path ──────────────────────────────────────────────────────

def test_all_match_passes(tmp_path):
    snap = _make_snapshot(tmp_path, [("US", "United States of America"),
                                     ("GB", "United Kingdom")])
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    _make_exchange(tmp_path, "XLON", "GB", "United Kingdom")
    assert ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)]) == 0


def test_quiet_mode_passes(tmp_path, capsys):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch), "--quiet"])
    assert rc == 0
    assert "OK" in capsys.readouterr().out


def test_json_mode_shape(tmp_path, capsys):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["exchanges_checked"] == 1
    assert out["errors"] == []


# ── Failure cases ───────────────────────────────────────────────────

def test_unknown_country_code_fails(tmp_path, capsys):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "ZZ", "Nowhere")
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)])
    assert rc == 1
    assert "not in ISO 3166" in capsys.readouterr().out


def test_mismatched_country_name_fails(tmp_path, capsys):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States")  # short form
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)])
    assert rc == 1
    assert "does not match" in capsys.readouterr().out


def test_missing_country_code_fails(tmp_path, capsys):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", None, "United States of America")
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)])
    assert rc == 1
    assert "missing country_code" in capsys.readouterr().out


def test_missing_country_name_fails(tmp_path, capsys):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "US", None)
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)])
    assert rc == 1
    assert "missing country" in capsys.readouterr().out


def test_lowercase_country_code_fails(tmp_path):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "us", "United States of America")
    assert ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)]) == 1


def test_three_letter_country_code_fails(tmp_path):
    snap = _make_snapshot(tmp_path, [("USA", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "USA", "United States of America")
    assert ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)]) == 1


# ── Environment failure cases (exit 2) ──────────────────────────────

def test_missing_snapshot_exits_2(tmp_path):
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    rc = ccc.main(["--snapshot", str(tmp_path / "nope.json"),
                   "--exchanges-dir", str(exch)])
    assert rc == 2


def test_invalid_snapshot_json_exits_2(tmp_path):
    snap = tmp_path / "iso3166_snapshot.json"
    snap.write_text("not json at all {")
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    assert ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)]) == 2


def test_snapshot_missing_active_array_exits_2(tmp_path):
    snap = tmp_path / "iso3166_snapshot.json"
    snap.write_text(json.dumps({"meta": {}, "countries": {}}))
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    assert ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch)]) == 2


def test_missing_exchanges_dir_exits_2(tmp_path):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    rc = ccc.main(["--snapshot", str(snap),
                   "--exchanges-dir", str(tmp_path / "nope")])
    assert rc == 2


def test_empty_exchanges_dir_exits_2(tmp_path):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    empty = tmp_path / "exchanges"
    empty.mkdir()
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(empty)])
    assert rc == 2


# ── Refresh snapshot ────────────────────────────────────────────────

def test_refresh_from_copies_file(tmp_path, monkeypatch):
    monkeypatch.setattr(ccc, "today", lambda: "2027-01-31")
    source = _make_snapshot(tmp_path, [("US", "United States of America")])
    dest = tmp_path / "dest" / "iso3166_snapshot.json"
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    rc = ccc.main(["--snapshot", str(dest), "--exchanges-dir", str(exch),
                   "--refresh-from", str(source), "--source-commit", "a" * 40, "--quiet"])
    assert rc == 0
    assert dest.exists()
    assert dest.read_bytes() == source.read_bytes()  # byte for byte (SNAP1)
    meta = json.loads(dest.with_name("iso3166_snapshot.meta.json").read_text())["meta"]
    assert meta["source_commit"] == "a" * 40
    assert meta["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    # SENT-A (Sentinel CC-2): no existing meta, so the default cadence (yearly),
    # vendored_at today, review_by = vendored_at + 1 year; source written.
    assert meta["source"] == "github.com/slimissa/iso3166"
    assert (meta["vendored_at"], meta["refresh_cadence"], meta["review_by"]) == \
        ("2027-01-31", "yearly", "2028-01-31")


def test_refresh_keeps_cadence_and_source_and_computes_review_by(tmp_path, monkeypatch):
    """SENT-A: the existing meta's refresh_cadence and source are kept;
    review_by is recomputed from vendored_at (the old one is not kept)."""
    monkeypatch.setattr(ccc, "today", lambda: "2027-11-30")
    source = _make_snapshot(tmp_path, [("US", "United States of America")])
    dest = tmp_path / "dest" / "iso3166_snapshot.json"
    dest.parent.mkdir()
    dest.with_name("iso3166_snapshot.meta.json").write_text(json.dumps(
        {"meta": {"source": "https://github.com/slimissa/iso3166",
                  "refresh_cadence": "quarterly", "review_by": "2027-03-01"}}))
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    assert ccc.main(["--snapshot", str(dest), "--exchanges-dir", str(exch),
                     "--refresh-from", str(source), "--source-commit", "b" * 40, "--quiet"]) == 0
    meta = json.loads(dest.with_name("iso3166_snapshot.meta.json").read_text())["meta"]
    assert meta["source"] == "https://github.com/slimissa/iso3166"
    assert (meta["vendored_at"], meta["refresh_cadence"], meta["review_by"]) == \
        ("2027-11-30", "quarterly", "2028-02-29")


@pytest.mark.parametrize("bad", ["rare", "weekly"])
def test_refresh_refuses_a_cadence_outside_the_three(tmp_path, capsys, bad):
    """SENT-A: refresh_cadence must be monthly, quarterly or yearly; nothing
    is copied or written otherwise."""
    source = _make_snapshot(tmp_path, [("US", "United States of America")])
    dest = tmp_path / "dest" / "iso3166_snapshot.json"
    dest.parent.mkdir()
    meta_file = dest.with_name("iso3166_snapshot.meta.json")
    meta_file.write_text(json.dumps({"meta": {"refresh_cadence": bad}}))
    before = meta_file.read_text()
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    assert ccc.main(["--snapshot", str(dest), "--exchanges-dir", str(exch),
                     "--refresh-from", str(source), "--source-commit", "b" * 40]) == 2
    assert not dest.exists() and meta_file.read_text() == before
    assert "refresh_cadence" in capsys.readouterr().err


@pytest.mark.parametrize("commit", [None, "abc123", "A" * 40])
def test_refresh_without_a_valid_commit_copies_nothing(tmp_path, capsys, commit):
    """SNAP1: no silent copy; --refresh-from requires --source-commit."""
    source = _make_snapshot(tmp_path, [("US", "United States of America")])
    dest = tmp_path / "dest" / "iso3166_snapshot.json"
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    args = ["--snapshot", str(dest), "--exchanges-dir", str(exch), "--refresh-from", str(source)]
    if commit:
        args += ["--source-commit", commit]
    assert ccc.main(args) == 2
    assert not dest.exists() and "--source-commit" in capsys.readouterr().err


def test_refresh_from_invalid_source_exits_2(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    dest = tmp_path / "dest.json"
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    rc = ccc.main(["--snapshot", str(dest), "--exchanges-dir", str(exch),
                   "--refresh-from", str(bad), "--source-commit", "a" * 40])
    assert rc == 2


def test_refresh_from_same_path_exits_2(tmp_path):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch),
                   "--refresh-from", str(snap), "--source-commit", "a" * 40])
    assert rc == 2


# ── Argument handling ───────────────────────────────────────────────

def test_quiet_and_json_mutually_exclusive(tmp_path, capsys):
    snap = _make_snapshot(tmp_path, [("US", "United States of America")])
    exch = _make_exchange(tmp_path, "XNYS", "US", "United States of America")
    rc = ccc.main(["--snapshot", str(snap), "--exchanges-dir", str(exch),
                   "--quiet", "--json"])
    assert rc == 2
    assert "mutually exclusive" in capsys.readouterr().err

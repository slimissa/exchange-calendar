"""Vendoring metadata of every snapshot (qlf-sentinel client contract CC-2).

Modelled on slimissa/iso10383 tests/test_snapshot_meta.py at tag v1.2.0
(commit e21175441cb3be8db0ba8c2bd0071794755e6757), session SENT-A. For every
tools/*_snapshot.meta.json, the "meta" object carries source, source_version,
vendored_at, review_by and refresh_cadence; vendored_at and review_by are ISO
dates; refresh_cadence is monthly, quarterly or yearly; review_by is
vendored_at plus one cadence period (tools/cadence.py); and source_version is
the snapshot's own version. Extra keys (source_commit, source_sha256,
snapshot_sha256) are allowed; check_snapshot_pins.py checks them.

Adapted from the iso10383 test: the snapshot's own version is read where each
snapshot keeps it (meta.version in the ISO 3166 copy, meta.source_version in
the ISO 10383 extract), and every *_snapshot.meta.json is checked, not a fixed
list of names. The metas here have no top-level copies of the keys; the rule
that top-level copies agree is kept for when they do.
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import cadence  # noqa: E402  (the rule lives once, in tools/cadence.py)

KEYS = ("source", "source_version", "vendored_at", "review_by", "refresh_cadence")
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
METAS = sorted(TOOLS.glob("*_snapshot.meta.json"))


def _iso_date(v):
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def _snapshot_version(snap: dict):
    m = snap.get("meta") or {}
    return snap.get("source_version") or m.get("source_version") or m.get("version")


def problems(meta_path: Path, snapshot_path: Path) -> list[str]:
    """Every rule the meta file breaks; empty when it is valid."""
    doc = json.loads(meta_path.read_text(encoding="utf-8"))
    meta = doc.get("meta")
    if not isinstance(meta, dict):
        return ["no meta object"]
    out = [f"meta lacks {k}" for k in KEYS if k not in meta]
    if "source" in meta and not isinstance(meta["source"], str):
        out.append("meta.source is not a string")
    if "source_version" in meta and not (isinstance(meta["source_version"], str)
                                         and SEMVER.match(meta["source_version"])):
        out.append("meta.source_version is not SemVer")
    for k in ("vendored_at", "review_by"):
        if k in meta and _iso_date(meta[k]) is None:
            out.append(f"meta.{k} is not a YYYY-MM-DD date")
    cad = meta.get("refresh_cadence")
    if "refresh_cadence" in meta and cad not in cadence.CADENCE_MONTHS:
        out.append(f"meta.refresh_cadence {cad!r} not in {sorted(cadence.CADENCE_MONTHS)}")
    va, rb = _iso_date(meta.get("vendored_at")), _iso_date(meta.get("review_by"))
    if va and rb and cad in cadence.CADENCE_MONTHS:
        want = cadence.review_by(va.isoformat(), cad)
        if rb.isoformat() != want:
            out.append(f"meta.review_by {rb} != vendored_at + 1 {cad} period ({want})")
    for k in sorted(set(meta) & (set(doc) - {"meta"})):
        if doc[k] != meta[k]:
            out.append(f"{k}: top level {doc[k]!r} != meta {meta[k]!r}")
    snap = json.loads(snapshot_path.read_text(encoding="utf-8"))
    if meta.get("source_version") != _snapshot_version(snap):
        out.append(f"meta.source_version {meta.get('source_version')!r} != "
                   f"snapshot version {_snapshot_version(snap)!r}")
    return out


def test_both_snapshots_have_a_meta():
    assert [p.name for p in METAS] == ["iso10383_snapshot.meta.json", "iso3166_snapshot.meta.json"]


@pytest.mark.parametrize("meta_path", METAS, ids=lambda p: p.name)
def test_meta_file_satisfies_cc2_and_the_cadence_rule(meta_path):
    snapshot = meta_path.with_name(meta_path.name.replace(".meta.json", ".json"))
    assert problems(meta_path, snapshot) == []


GOOD = {"meta": {"source": "x", "source_version": "1.2.3", "vendored_at": "2027-11-30",
                 "review_by": "2028-02-29", "refresh_cadence": "quarterly",
                 "source_commit": "a" * 40}}


def _write(tmp_path, doc, snapshot_version="1.2.3"):
    m, s = tmp_path / "x_snapshot.meta.json", tmp_path / "x_snapshot.json"
    m.write_text(json.dumps(doc), encoding="utf-8")
    s.write_text(json.dumps({"meta": {"version": snapshot_version}}), encoding="utf-8")
    return m, s


def test_good_fixture_passes_with_extra_keys_and_the_month_end_clamp(tmp_path):
    assert problems(*_write(tmp_path, GOOD)) == []


def _bad(change):
    doc = json.loads(json.dumps(GOOD))
    change(doc)
    return doc


@pytest.mark.parametrize("doc, snapshot_version, expect", [
    (_bad(lambda d: d.pop("meta")), "1.2.3", "no meta object"),
    (_bad(lambda d: d["meta"].pop("vendored_at")), "1.2.3", "meta lacks vendored_at"),
    (_bad(lambda d: d["meta"].pop("refresh_cadence")), "1.2.3", "meta lacks refresh_cadence"),
    (_bad(lambda d: d["meta"].update(source=7)), "1.2.3", "meta.source is not a string"),
    (_bad(lambda d: d["meta"].update(source_version="1.2")), "1.2.3", "meta.source_version is not SemVer"),
    (_bad(lambda d: d["meta"].update(review_by="2028-02-30")), "1.2.3", "meta.review_by is not a YYYY-MM-DD date"),
    (_bad(lambda d: d["meta"].update(vendored_at="29/12/2026")), "1.2.3", "meta.vendored_at is not a YYYY-MM-DD date"),
    (_bad(lambda d: d["meta"].update(refresh_cadence="rare")), "1.2.3", "not in ['monthly', 'quarterly', 'yearly']"),
    (_bad(lambda d: d["meta"].update(review_by="2028-03-01")), "1.2.3", "!= vendored_at + 1 quarterly period (2028-02-29)"),
    (_bad(lambda d: d["meta"].update(refresh_cadence="yearly")), "1.2.3", "!= vendored_at + 1 yearly period (2028-11-30)"),
    (_bad(lambda d: d.update(source_version="9.9.9")), "1.2.3", "source_version: top level '9.9.9' != meta '1.2.3'"),
    (GOOD, "1.2.4", "!= snapshot version '1.2.4'"),
], ids=["no-meta", "missing-vendored_at", "missing-cadence", "source-type", "semver", "review_by-date",
        "vendored_at-date", "cadence-vocabulary", "month-end-clamp", "wrong-period", "copies-differ",
        "snapshot-version"])
def test_each_rule_is_enforced(tmp_path, doc, snapshot_version, expect):
    found = problems(*_write(tmp_path, doc, snapshot_version))
    assert any(expect in p for p in found), found

"""tools/check_snapshot_pins.py (SNAP1): vendored snapshots pinned by commit and sha256."""
import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_snapshot_pins as csp  # noqa: E402

COMMIT = "6699afb1d3ebc3864fca528d0a3ec36933f4b452"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def make(tmp_path, name="demo", body=b'{"countries": {}}\n', **meta):
    d = tmp_path / "tools"
    d.mkdir(exist_ok=True)
    (d / f"{name}_snapshot.json").write_bytes(body)
    if meta is not None:
        (d / f"{name}_snapshot.meta.json").write_text(json.dumps({"meta": meta}))
    return d


def run(d, capsys):
    rc = csp.main(["--tools-dir", str(d)])
    return rc, capsys.readouterr()


def test_real_tree_is_pinned(capsys):
    rc, out = run(ROOT / "tools", capsys)
    assert rc == 0, out.out + out.err
    assert "ok iso3166_snapshot.json: copy of github.com/slimissa/iso3166 1.15.1 @ 6699afb1d3eb" in out.out
    assert "ok iso10383_snapshot.json: extract of github.com/slimissa/iso10383 1.1.10 @ 44cf79cbb2d0" in out.out


def test_copy_matches(tmp_path, capsys):
    body = b'{"a": 1}\n'
    d = make(tmp_path, body=body, source_commit=COMMIT, source_sha256=sha(body))
    assert run(d, capsys)[0] == 0


def test_copy_mismatch_fails(tmp_path, capsys):
    d = make(tmp_path, body=b'{"a": 2}\n', source_commit=COMMIT, source_sha256=sha(b'{"a": 1}\n'))
    rc, out = run(d, capsys)
    assert rc == 1 and "differs from source_sha256" in out.out


def test_extract_matches_snapshot_sha(tmp_path, capsys):
    body = b'{"mics": ["XNYS"]}\n'
    d = make(tmp_path, body=body, source_commit=COMMIT, source_sha256="a" * 64, snapshot_sha256=sha(body))
    assert run(d, capsys)[0] == 0


def test_extract_mismatch_fails(tmp_path, capsys):
    d = make(tmp_path, body=b'{"mics": ["XNYS", "XXXX"]}\n', source_commit=COMMIT,
             source_sha256="a" * 64, snapshot_sha256=sha(b'{"mics": ["XNYS"]}\n'))
    rc, out = run(d, capsys)
    assert rc == 1 and "differs from snapshot_sha256" in out.out


@pytest.mark.parametrize("missing", ["source_commit", "source_sha256"])
def test_missing_field_fails(tmp_path, capsys, missing):
    body = b"{}\n"
    meta = {"source_commit": COMMIT, "source_sha256": sha(body)}
    del meta[missing]
    rc, out = run(make(tmp_path, body=body, **meta), capsys)
    assert rc == 1 and f"has no {missing}" in out.out


@pytest.mark.parametrize("field,value", [("source_commit", "6699afb"), ("source_commit", COMMIT.upper()),
                                         ("source_sha256", "abc"), ("snapshot_sha256", 42)])
def test_malformed_field_fails(tmp_path, capsys, field, value):
    body = b"{}\n"
    meta = {"source_commit": COMMIT, "source_sha256": sha(body), field: value}
    rc, out = run(make(tmp_path, body=body, **meta), capsys)
    assert rc == 1 and field in out.out


def test_no_sibling_meta_fails(tmp_path, capsys):
    d = tmp_path / "tools"
    d.mkdir()
    (d / "x_snapshot.json").write_text('{"meta": {"review_by": "2027-03-01"}}')
    rc, out = run(d, capsys)
    assert rc == 1 and "cannot carry its own hash" in out.out


def test_no_snapshots_is_fatal(tmp_path, capsys):
    (tmp_path / "tools").mkdir()
    assert run(tmp_path / "tools", capsys)[0] == 2


def test_malformed_meta_is_fatal(tmp_path, capsys):
    d = make(tmp_path, source_commit=COMMIT)
    (d / "demo_snapshot.meta.json").write_text("{not json")
    assert run(d, capsys)[0] == 2


def test_corrupted_copy_of_the_real_snapshot_fails(tmp_path, capsys):
    """VERIFY (SNAP1): one byte changed in a copy of the real ISO 3166
    snapshot, its real meta beside it: the check fails."""
    d = tmp_path / "tools"
    d.mkdir()
    for f in ("iso3166_snapshot.json", "iso3166_snapshot.meta.json"):
        shutil.copy(ROOT / "tools" / f, d / f)
    data = bytearray((d / "iso3166_snapshot.json").read_bytes())
    data[-2:-1] = b" "  # replace the last "}" before the final newline
    (d / "iso3166_snapshot.json").write_bytes(bytes(data))
    rc, out = run(d, capsys)
    assert rc == 1
    assert "iso3166_snapshot.json: sha256" in out.out and "differs from source_sha256 36ea7998" in out.out

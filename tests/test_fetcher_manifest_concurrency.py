"""fetcher_manifest.json under concurrent writers (session 4e2.3, rule D6).

update_all runs fetchers in a ThreadPoolExecutor (--workers, default 4), and
each successful fetch calls ExchangeFetcher._record_manifest. Before 4e2.3 the
read-modify-write had no lock and every writer used the one temporary file
fetcher_manifest.json.tmp; the PR #21 branch (fb5b88f) carried a manifest
with a stray tail after its closing brace. D6: writes are serialised and use
a unique temporary file in the same directory, renamed atomically.
"""
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import update_from_exchange as ufe  # noqa: E402


class _Fetcher(ufe.ExchangeFetcher):
    def __init__(self, mic):
        super().__init__(mic=mic, name=mic, source_url=f"https://example.invalid/{mic}")

    def parse_html(self, html):
        return []

    def fetch(self):
        raise NotImplementedError


@pytest.fixture
def manifest(tmp_path, monkeypatch):
    path = tmp_path / "fetcher_manifest.json"
    path.write_text(json.dumps({"fetches": {}, "meta": {"schema_version": "1.0.0"}},
                               indent=2, sort_keys=True) + "\n")
    monkeypatch.setattr(ufe, "_FETCHER_MANIFEST_PATH", path)
    monkeypatch.delenv("FETCHER_MANIFEST_DISABLE", raising=False)
    return path


def _hammer(n_mics, rounds, workers):
    mics = [f"X{i:03d}" for i in range(n_mics)]
    fetchers = {m: _Fetcher(m) for m in mics}
    start = threading.Barrier(workers)

    def write(i):
        if i < workers:
            start.wait()
        m = mics[i % n_mics]
        # vary the content so every call really writes
        fetchers[m]._record_manifest(f"{m}-{i}-{'x' * (i % 97)}".encode())

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(write, range(n_mics * rounds)))
    return mics


def test_concurrent_writers_leave_valid_json_with_every_mic(manifest):
    for _ in range(5):
        mics = _hammer(n_mics=40, rounds=3, workers=8)
        data = json.loads(manifest.read_text())          # valid JSON, nothing after it
        assert sorted(data["fetches"]) == mics
        assert data["meta"] == {"schema_version": "1.0.0"}
        assert manifest.read_text().endswith("}\n")


def test_no_temporary_file_is_left_behind(manifest):
    _hammer(n_mics=10, rounds=2, workers=4)
    assert sorted(p.name for p in manifest.parent.iterdir()) == ["fetcher_manifest.json"]


def test_temporary_file_is_unique_and_in_the_same_directory(manifest, monkeypatch):
    seen = []
    real = ufe.os.replace

    def spy(src, dst):
        seen.append((Path(src), Path(dst)))
        return real(src, dst)

    monkeypatch.setattr(ufe.os, "replace", spy)
    _Fetcher("XAAA")._record_manifest(b"a")
    _Fetcher("XBBB")._record_manifest(b"b")
    assert len(seen) == 2
    (src1, dst1), (src2, dst2) = seen
    assert dst1 == dst2 == manifest
    assert src1.parent == src2.parent == manifest.parent
    assert src1 != src2 and src1.name != "fetcher_manifest.json.tmp"


def test_manifest_keeps_its_file_mode(manifest):
    manifest.chmod(0o644)
    _Fetcher("XAAA")._record_manifest(b"a")
    assert manifest.stat().st_mode & 0o777 == 0o644

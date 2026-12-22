#!/usr/bin/env python3
"""
tools/check_snapshot_pins.py

Verifies that every vendored snapshot (tools/*_snapshot.json) is pinned to
the sibling release it came from (session SNAP1).

Each snapshot needs a sibling tools/<stem>.meta.json whose `meta` block
carries:

  source_commit     the upstream tag's commit: 40 lowercase hex characters
  source_sha256     sha256 of the upstream file at that commit: 64 lowercase hex
  snapshot_sha256   optional; sha256 of the committed snapshot when the
                    snapshot is extracted from the upstream file rather than
                    copied (the ISO 10383 MIC list)

The check, per snapshot:

  - copy (no snapshot_sha256): sha256 of the snapshot bytes == source_sha256
    (the ISO 3166 snapshot, a byte-for-byte copy of iso3166.json)
  - extract (snapshot_sha256 present): sha256 of the snapshot bytes ==
    snapshot_sha256; source_sha256 records the upstream file the extract was
    made from, which this check cannot re-read (it is not in the tree)

A missing sibling meta file, a missing or malformed field, or a hash that
does not match fails. A snapshot cannot carry its own hash, so a snapshot
with only an embedded meta block cannot be pinned and fails too.

Separate from tools/check_snapshot_freshness.py on purpose: freshness asks
whether a copy is due for review (a date, three states); this asks whether
the bytes in the tree are the bytes that were pinned (RELEASE_PATTERN:
"The two questions want two names").

Refreshing writes the pins: check_country_codes.py --refresh-from PATH
--source-commit SHA and check_mic_codes.py --refresh-from PATH
--source-commit SHA.

Usage:
    python3 tools/check_snapshot_pins.py
    python3 tools/check_snapshot_pins.py --tools-dir DIR

Exit codes:
    0  every snapshot matches its pins
    1  at least one snapshot is unpinned or does not match
    2  fatal (no snapshots found, unreadable or malformed JSON)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOOLS = PROJECT_ROOT / "tools"
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def meta_path(snapshot: Path) -> Path:
    return snapshot.with_name(snapshot.stem + ".meta.json")


def check(snapshot: Path) -> list[str]:
    """Problems for one snapshot; empty when it matches its pins.
    Raises ValueError for unreadable or malformed JSON (fatal)."""
    name = snapshot.name
    sibling = meta_path(snapshot)
    if not sibling.exists():
        return [f"{name}: no sibling {sibling.name}; a snapshot cannot carry its own hash"]
    try:
        meta = json.loads(sibling.read_text(encoding="utf-8")).get("meta")
    except (OSError, json.JSONDecodeError, AttributeError) as exc:
        raise ValueError(f"{sibling.name}: cannot read meta: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError(f"{sibling.name}: no `meta` object")
    problems = []
    commit, source_sha = meta.get("source_commit"), meta.get("source_sha256")
    if commit is None:
        problems.append(f"{name}: {sibling.name} has no source_commit")
    elif not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        problems.append(f"{name}: source_commit {commit!r} is not a 40-character lowercase hex commit")
    if source_sha is None:
        problems.append(f"{name}: {sibling.name} has no source_sha256")
    elif not isinstance(source_sha, str) or not SHA256_RE.fullmatch(source_sha):
        problems.append(f"{name}: source_sha256 {source_sha!r} is not a 64-character lowercase hex sha256")
    if problems:
        return problems
    actual = sha256_file(snapshot)
    if "snapshot_sha256" in meta:
        pinned = meta["snapshot_sha256"]
        if not isinstance(pinned, str) or not SHA256_RE.fullmatch(pinned):
            return [f"{name}: snapshot_sha256 {pinned!r} is not a 64-character lowercase hex sha256"]
        if actual != pinned:
            return [f"{name}: sha256 {actual} differs from snapshot_sha256 {pinned} (extract of {commit[:12]})"]
    elif actual != source_sha:
        return [f"{name}: sha256 {actual} differs from source_sha256 {source_sha} (copy of {commit[:12]})"]
    return []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip())
    ap.add_argument("--tools-dir", type=Path, default=DEFAULT_TOOLS)
    args = ap.parse_args(argv)
    snapshots = sorted(args.tools_dir.glob("*_snapshot.json"))
    if not snapshots:
        print(f"ERROR: no *_snapshot.json in {args.tools_dir}", file=sys.stderr)
        return 2
    problems = []
    try:
        for s in snapshots:
            got = check(s)
            problems += got
            if not got:
                meta = json.loads(meta_path(s).read_text(encoding="utf-8"))["meta"]
                kind = "extract" if "snapshot_sha256" in meta else "copy"
                print(f"  ok {s.name}: {kind} of {meta.get('source', '?')} "
                      f"{meta.get('source_version', '?')} @ {meta['source_commit'][:12]}")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    for p in problems:
        print(f"FAIL: {p}")
    if problems:
        return 1
    print(f"OK: {len(snapshots)} snapshot(s) match their pins")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

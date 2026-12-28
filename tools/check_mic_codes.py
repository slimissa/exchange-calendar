#!/usr/bin/env python3
"""
check_mic_codes.py — Cross-registry check: exchange mic fields resolve
to entries in the ISO 10383 MIC registry.

Loads a snapshot of the ISO 10383 registry (tools/iso10383_snapshot.json,
a flat list of MIC codes), and iterates exchanges/*.json verifying:

  1. mic is present and matches ^[A-Z0-9]{4}$
  2. mic equals the file's stem (filename minus .json)
  3. code equals mic, when code is present
  4. mic is in the ISO 10383 snapshot, or on the local allowlist

Usage:
    check_mic_codes.py                    # default snapshot + exchanges/
    check_mic_codes.py --refresh-from PATH --source-commit SHA
                                          # re-extract from a local
                                          # iso10383.json, pin the file and
                                          # the extract in
                                          # iso10383_snapshot.meta.json, then check
    check_mic_codes.py --snapshot PATH    # custom snapshot
    check_mic_codes.py --allowlist PATH   # custom allowlist
    check_mic_codes.py --exchanges-dir PATH
    check_mic_codes.py --quiet
    check_mic_codes.py --json

Exit codes:
    0 — all checks pass
    1 — one or more exchanges failed the check
    2 — snapshot missing or invalid, or exchanges dir missing
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT = REPO_ROOT / "tools" / "iso10383_snapshot.json"
DEFAULT_ALLOWLIST = REPO_ROOT / "tools" / "mic_allowlist.json"
DEFAULT_EXCHANGES = REPO_ROOT / "exchanges"
MIC_RE = re.compile(r"^[A-Z0-9]{4}$")


def load_snapshot(path: Path) -> dict | None:
    """Load and validate the ISO 10383 snapshot. Returns None on failure."""
    if not path.exists():
        print(
            f"ERROR: ISO 10383 snapshot not found: {path}\n"
            f"Run with --refresh-from PATH to create it from a local clone,\n"
            f"e.g. --refresh-from ~/Documents/iso10383/iso10383.json",
            file=sys.stderr,
        )
        return None
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        print(f"ERROR: snapshot {path} is not valid JSON: {e}", file=sys.stderr)
        return None
    if not isinstance(data.get("mics"), list):
        print(f"ERROR: snapshot {path} missing 'mics' array", file=sys.stderr)
        return None
    return data


def build_mic_set(snapshot: dict) -> set[str] | None:
    """Return the set of MIC codes, or None if the shape is wrong."""
    out: set[str] = set()
    for entry in snapshot["mics"]:
        if not isinstance(entry, str):
            return None
        out.add(entry)
    return out


def load_allowlist(path: Path | None) -> set[str]:
    """Return the set of allowlisted MICs. Missing file is not an error."""
    if path is None or not path.exists():
        return set()
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        print(f"ERROR: allowlist {path} is not valid JSON: {e}", file=sys.stderr)
        raise
    allowed = data.get("allowed", {})
    if not isinstance(allowed, dict):
        print(f"ERROR: allowlist {path} 'allowed' must be an object", file=sys.stderr)
        raise ValueError("bad allowlist shape")
    return set(allowed.keys())


def check_exchange(
    exchange: dict,
    filename: str,
    mics: set[str],
    allowlist: set[str],
) -> list[str]:
    """Return a list of error strings for one exchange."""
    errors: list[str] = []
    stem = Path(filename).stem
    mic = exchange.get("mic")
    code = exchange.get("code")

    if not mic:
        errors.append(f"{filename}: missing mic")
        return errors
    if not isinstance(mic, str) or not MIC_RE.fullmatch(mic):
        errors.append(f"{filename}: mic not ^[A-Z0-9]{{4}}$: {mic!r}")
        return errors
    if mic != stem:
        errors.append(f"{filename}: mic {mic!r} does not match filename stem {stem!r}")
    if code is not None and code != mic:
        errors.append(f"{filename}: code {code!r} does not match mic {mic!r}")
    if mic not in mics and mic not in allowlist:
        errors.append(
            f"{filename}: mic {mic!r} not in ISO 10383 snapshot "
            f"and not in allowlist"
        )
    return errors


sys.path.insert(0, str(Path(__file__).resolve().parent))
import cadence  # noqa: E402  (tools/cadence.py: the ecosystem review_by rule)


def today() -> str:
    """vendored_at for a refresh: the local date, ISO (a function so tests can pin it)."""
    return date.today().isoformat()


def cadence_fields(meta_file: Path, default_cadence: str) -> dict | None:
    """vendored_at, review_by and refresh_cadence for a refresh (SENT-A, Sentinel
    CC-2). The cadence is the existing meta's refresh_cadence (default_cadence
    when there is no meta); review_by = vendored_at + 1 cadence period
    (tools/cadence.py). None, with a message, for a cadence outside monthly,
    quarterly and yearly."""
    old = {}
    if meta_file.exists():
        old = json.loads(meta_file.read_text(encoding="utf-8")).get("meta", {})
    cad = old.get("refresh_cadence", default_cadence)
    if cad not in cadence.CADENCE_MONTHS:
        print(f"ERROR: {meta_file.name}: refresh_cadence {cad!r} is not one of "
              f"{sorted(cadence.CADENCE_MONTHS)}; set it before refreshing", file=sys.stderr)
        return None
    vendored_at = today()
    return {"old": old, "vendored_at": vendored_at, "refresh_cadence": cad,
            "review_by": cadence.review_by(vendored_at, cad)}


COMMIT_RE = re.compile(r"[0-9a-f]{40}")


def write_pins(source: Path, dest: Path, commit: str, version: str, fields: dict) -> None:
    """Record the upstream file and the extract in tools/<stem>.meta.json:
    source, source_version, vendored_at, review_by, refresh_cadence (Sentinel
    CC-2, SENT-A) and the two pins (SNAP1): source_commit and source_sha256
    for iso10383.json, snapshot_sha256 for the extracted list. An existing
    source is kept; a missing one gets the upstream repository."""
    meta_file = dest.with_name(dest.stem + ".meta.json")
    meta = {
        "source": fields["old"].get("source", "github.com/slimissa/iso10383"),
        "source_version": version,
        "vendored_at": fields["vendored_at"],
        "source_commit": commit,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "snapshot_sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
        "refresh_cadence": fields["refresh_cadence"],
        "review_by": fields["review_by"],
    }
    meta_file.write_text(json.dumps({"meta": meta}, indent=2) + "\n", encoding="utf-8")


def refresh_snapshot(source: Path, dest: Path, commit: str | None = None) -> bool:
    """Re-extract the MIC set from a local iso10383.json and pin both the
    upstream file and the extract in the sibling meta file."""
    if not commit or not COMMIT_RE.fullmatch(commit):
        print("ERROR: --refresh-from needs --source-commit: the 40-character commit "
              "of the iso10383 release tag the file comes from (SNAP1: no unpinned "
              "extract)", file=sys.stderr)
        return False
    if not source.exists():
        print(f"ERROR: source not found: {source}", file=sys.stderr)
        return False
    try:
        data = json.loads(source.read_text())
    except json.JSONDecodeError as e:
        print(f"ERROR: source {source} is not valid JSON: {e}", file=sys.stderr)
        return False
    if not isinstance(data.get("mics"), list):
        print(f"ERROR: source {source} missing 'mics' array", file=sys.stderr)
        return False

    mics = sorted({
        e["mic"]
        for e in data["mics"]
        if isinstance(e, dict)
        and isinstance(e.get("mic"), str)
        and len(e["mic"]) == 4
    })
    fields = cadence_fields(dest.with_name(dest.stem + ".meta.json"), "quarterly")
    if fields is None:
        return False
    meta_src = data.get("meta", {})
    # The extract's own meta carries the same cadence and review_by as the
    # sibling .meta.json (they were hard-coded "monthly" / "2027-03-01").
    out = {
        "meta": {
            "source": "github.com/slimissa/iso10383",
            "source_version": meta_src.get("version", "unknown"),
            "refresh_cadence": fields["refresh_cadence"],
            "review_by": fields["review_by"],
        },
        "mics": mics,
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2) + "\n")
    write_pins(source, dest, commit, out["meta"]["source_version"], fields)
    print(f"Refreshed snapshot: {dest} ({len(mics)} MICs, "
          f"source_version {out['meta']['source_version']})")
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--snapshot",
        type=Path,
        default=DEFAULT_SNAPSHOT,
        help=f"ISO 10383 snapshot path (default: {DEFAULT_SNAPSHOT.name})",
    )
    ap.add_argument(
        "--allowlist",
        type=Path,
        default=DEFAULT_ALLOWLIST,
        help=f"Local allowlist path (default: {DEFAULT_ALLOWLIST.name})",
    )
    ap.add_argument(
        "--exchanges-dir",
        type=Path,
        default=DEFAULT_EXCHANGES,
        help=f"Directory of exchange JSON files (default: {DEFAULT_EXCHANGES.name}/)",
    )
    ap.add_argument(
        "--refresh-from",
        type=Path,
        default=None,
        metavar="PATH",
        help="Re-extract the snapshot from PATH (a local iso10383.json), pin it, then check",
    )
    ap.add_argument(
        "--source-commit",
        default=None,
        metavar="SHA",
        help="With --refresh-from: the 40-character commit of the release tag PATH comes from",
    )
    ap.add_argument(
        "--quiet",
        action="store_true",
        help="Print only the final OK/FAIL line",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="Emit a machine-readable summary to stdout",
    )
    args = ap.parse_args(argv)

    if args.quiet and args.json:
        print("ERROR: --quiet and --json are mutually exclusive", file=sys.stderr)
        return 2

    if args.refresh_from is not None:
        if not refresh_snapshot(args.refresh_from, args.snapshot, args.source_commit):
            return 2

    snapshot = load_snapshot(args.snapshot)
    if snapshot is None:
        return 2
    mics = build_mic_set(snapshot)
    if mics is None:
        print(f"ERROR: snapshot {args.snapshot} has malformed MIC entries",
              file=sys.stderr)
        return 2

    try:
        allowlist = load_allowlist(args.allowlist)
    except (json.JSONDecodeError, ValueError):
        return 2

    if not args.exchanges_dir.exists():
        print(f"ERROR: exchanges dir not found: {args.exchanges_dir}", file=sys.stderr)
        return 2

    files = sorted(args.exchanges_dir.glob("*.json"))
    if not files:
        print(f"ERROR: no exchange files found in {args.exchanges_dir}", file=sys.stderr)
        return 2

    all_errors: list[str] = []
    per_file: list[dict] = []

    for p in files:
        try:
            d = json.loads(p.read_text())
        except json.JSONDecodeError as e:
            msg = f"{p.name}: not valid JSON: {e}"
            all_errors.append(msg)
            per_file.append({"file": p.name, "ok": False, "errors": [msg]})
            continue
        errors = check_exchange(d, p.name, mics, allowlist)
        per_file.append({"file": p.name, "ok": not errors, "errors": errors})
        all_errors.extend(errors)

    version = snapshot.get("meta", {}).get("source_version", "unknown")

    if args.json:
        print(json.dumps({
            "snapshot": str(args.snapshot),
            "iso10383_version": version,
            "exchanges_checked": len(files),
            "allowlist_size": len(allowlist),
            "errors": all_errors,
            "results": per_file,
        }, indent=2, ensure_ascii=False))
        return 0 if not all_errors else 1

    if all_errors:
        if args.quiet:
            print(f"FAIL — {len(all_errors)} error(s) across {len(files)} exchanges")
        else:
            print(f"MIC-code check failed with {len(all_errors)} error(s):")
            for e in all_errors:
                print(f"  - {e}")
        return 1

    if args.quiet:
        print(f"OK — {len(files)} exchanges, all MICs resolve")
    else:
        print(f"OK: {len(files)} exchange(s) resolved against ISO 10383 v{version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

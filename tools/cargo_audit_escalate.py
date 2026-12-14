#!/usr/bin/env python3
"""Escalate the scheduled cargo audit to one issue (session CI1).

Reads the JSON report of `cargo audit --json` (run in wrappers/rust against the
committed Cargo.lock), the exit code of that run, and the body of the open
"Scheduled cargo audit failing" issue, if any, and decides:

  failing    the audit exited non-zero or reported a vulnerability: the
             scheduled workflow fails.
  action     "upsert" -- failing: create or update the issue (one issue,
                         label `security-audit`) with the advisory IDs and
                         the run URL
             "close"  -- green and an issue is open: close it
             "none"   -- green and no issue to close

A non-zero exit with no readable report (the advisory database could not be
fetched, cargo-audit could not be installed) is failing too: the body says the
report is missing rather than claiming the lock is clean. Warnings
(unmaintained, unsound, yanked) do not fail the run, as `cargo audit` does not
fail on them by default; a failing body lists them for context.

The issue is the only state: no commits from CI, so the workflow needs
`issues: write` and nothing else. Same shape as tools/live_check_escalate.py
(the weekly live check), which cannot be reused unchanged: its title, label
and result format are its own.

Usage:
  python3 tools/cargo_audit_escalate.py --audit-json audit.json --exit-code 1 \\
      --previous-body prev.md --body-out body.md --decision-out decision.json \\
      [--run-url URL]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

TITLE = "Scheduled cargo audit failing"
LABEL = "security-audit"


def read_report(text: str) -> dict | None:
    """The parsed `cargo audit --json` report, or None when there is none."""
    if not text.strip():
        return None
    try:
        report = json.loads(text)
    except ValueError:
        return None
    return report if isinstance(report, dict) else None


def advisories(report: dict | None) -> tuple[list[dict], list[dict]]:
    """(vulnerabilities, warnings) as flat rows: id, crate, version, kind,
    title, patched. Rows without an advisory (a yanked crate) have id None."""
    if report is None:
        return [], []

    def row(entry: dict, kind: str) -> dict:
        adv = entry.get("advisory") or {}
        pkg = entry.get("package") or {}
        versions = entry.get("versions") or {}
        return {"id": adv.get("id"), "crate": pkg.get("name"), "version": pkg.get("version"),
                "kind": kind, "title": adv.get("title") or "",
                "patched": list(versions.get("patched") or [])}

    vulns = [row(v, "vulnerability")
             for v in ((report.get("vulnerabilities") or {}).get("list") or [])]
    warns = [row(w, kind)
             for kind, entries in sorted((report.get("warnings") or {}).items())
             for w in (entries or [])]
    return vulns, warns


def decide(report: dict | None, exit_code: int, issue_open: bool) -> dict:
    vulns, warns = advisories(report)
    failing = exit_code != 0 or bool(vulns)
    action = "upsert" if failing else ("close" if issue_open else "none")
    return {
        "failing": failing,
        "action": action,
        "exit_code": exit_code,
        "report": report is not None,
        "advisories": sorted({v["id"] for v in vulns if v["id"]}),
        "warnings": sorted({w["id"] for w in warns if w["id"]}),
    }


def _cell(text: str) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ")[:160]


def render_body(report: dict | None, decision: dict, run_url: str = "") -> str:
    vulns, warns = advisories(report)
    lines = [f"Status: **Failing**: `cargo audit` in `wrappers/rust` exited {decision['exit_code']} "
             "against the committed `Cargo.lock`.", ""]
    if decision["advisories"]:
        lines.append("Advisories: " + ", ".join(decision["advisories"]))
    if not decision["report"]:
        lines.append("No audit report was produced (the advisory database fetch or the "
                     "cargo-audit install may have failed); see the run log. This says nothing "
                     "about whether the lock is clean.")
    elif not vulns:
        lines.append("The report lists no vulnerability; the non-zero exit came from elsewhere "
                     "(see the run log).")
    if run_url:
        lines.append(f"Run: {run_url}")
    if vulns:
        lines += ["", "| Advisory | Crate | Version | Patched | Title |",
                  "|----------|-------|---------|---------|-------|"]
        for v in vulns:
            lines.append(f"| {_cell(v['id'])} | {_cell(v['crate'])} | {_cell(v['version'])} | "
                         f"{_cell(', '.join(v['patched']) or 'none')} | {_cell(v['title'])} |")
    if warns:
        lines += ["", "Warnings (do not fail the run):", "",
                  "| Kind | Advisory | Crate | Version |", "|------|----------|-------|---------|"]
        for w in warns:
            lines.append(f"| {_cell(w['kind'])} | {_cell(w['id'] or '-')} | {_cell(w['crate'])} | "
                         f"{_cell(w['version'])} |")
    lines += ["", "Closed automatically on the next green scheduled run.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--audit-json", required=True, type=Path,
                    help="output of `cargo audit --json` (missing or empty: no report)")
    ap.add_argument("--exit-code", required=True, type=int, help="exit code of that cargo audit run")
    ap.add_argument("--previous-body", type=Path, default=None,
                    help="body of the open issue (missing or empty file: no open issue)")
    ap.add_argument("--body-out", required=True, type=Path)
    ap.add_argument("--decision-out", required=True, type=Path)
    ap.add_argument("--run-url", default="")
    args = ap.parse_args(argv)
    text = args.audit_json.read_text(encoding="utf-8") if args.audit_json.exists() else ""
    report = read_report(text)
    prev = (args.previous_body.read_text(encoding="utf-8")
            if args.previous_body and args.previous_body.exists() else "")
    decision = decide(report, args.exit_code, issue_open=bool(prev.strip()))
    body = render_body(report, decision, args.run_url) if decision["failing"] else ""
    args.body_out.write_text(body, encoding="utf-8")
    args.decision_out.write_text(json.dumps(decision, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(decision))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

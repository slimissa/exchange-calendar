"""tools/cargo_audit_escalate.py (session CI1): the scheduled cargo audit's issue."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import cargo_audit_escalate as esc  # noqa: E402

# Real `cargo audit --json` shape (trimmed): serde_json 1.0.151 in the v2.43.2 lock.
VULN = json.loads((ROOT / "tests" / "fixtures" / "cargo_audit_serde_json_1.0.151.json").read_text(encoding="utf-8"))
CLEAN = {"vulnerabilities": {"found": False, "count": 0, "list": []},
         "warnings": {"unmaintained": VULN["warnings"]["unmaintained"]}}


def test_clean_report_no_issue():
    assert esc.decide(CLEAN, 0, issue_open=False) == {
        "failing": False, "action": "none", "exit_code": 0, "report": True,
        "advisories": [], "warnings": ["RUSTSEC-2026-0543"]}


def test_clean_report_closes_the_open_issue():
    d = esc.decide(CLEAN, 0, issue_open=True)
    assert d["failing"] is False and d["action"] == "close"


def test_vulnerabilities_fail_and_name_the_advisories():
    d = esc.decide(VULN, 1, issue_open=False)
    assert d["failing"] is True and d["action"] == "upsert"
    assert d["advisories"] == ["RUSTSEC-2026-0649", "RUSTSEC-2026-0650", "RUSTSEC-2026-0659"]


def test_body_lists_ids_crate_patched_and_run_url():
    d = esc.decide(VULN, 1, issue_open=True)
    body = esc.render_body(VULN, d, "https://github.com/o/r/actions/runs/42")
    assert "Advisories: RUSTSEC-2026-0649, RUSTSEC-2026-0650, RUSTSEC-2026-0659" in body
    assert "| RUSTSEC-2026-0650 | serde_json | 1.0.151 | >=1.0.157 |" in body
    assert "Run: https://github.com/o/r/actions/runs/42" in body
    assert "| yanked | - | serde | 1.0.229 |" in body  # warnings shown, not counted


def test_warnings_alone_do_not_fail():
    d = esc.decide({"vulnerabilities": {"list": []}, "warnings": VULN["warnings"]}, 0, issue_open=False)
    assert d["failing"] is False and d["action"] == "none"
    assert d["warnings"] == ["RUSTSEC-2026-0486", "RUSTSEC-2026-0543"]


def test_no_report_with_nonzero_exit_fails_without_claiming_clean():
    for text in ("", "error: couldn't fetch advisory database", "[]"):
        report = esc.read_report(text)
        assert report is None
        d = esc.decide(report, 1, issue_open=False)
        assert d["failing"] is True and d["action"] == "upsert" and d["report"] is False
        body = esc.render_body(report, d)
        assert "No audit report was produced" in body and "says nothing" in body


def test_nonzero_exit_with_an_empty_vulnerability_list_still_fails():
    d = esc.decide(CLEAN, 2, issue_open=False)
    assert d["failing"] is True and d["advisories"] == []
    assert "non-zero exit came from elsewhere" in esc.render_body(CLEAN, d)


def test_pipe_in_title_is_escaped():
    rep = {"vulnerabilities": {"list": [{"advisory": {"id": "RUSTSEC-0000-0001", "title": "a | b"},
                                         "package": {"name": "x", "version": "1.0.0"}}]}}
    body = esc.render_body(rep, esc.decide(rep, 1, issue_open=False))
    assert "a \\| b" in body and "| none |" in body


def test_main_writes_body_and_decision(tmp_path, capsys):
    report = tmp_path / "audit.json"
    report.write_text(json.dumps(VULN))
    prev = tmp_path / "prev.md"
    prev.write_text("Status: **Failing** ...")
    body, dec = tmp_path / "body.md", tmp_path / "decision.json"
    assert esc.main(["--audit-json", str(report), "--exit-code", "1", "--previous-body", str(prev),
                     "--body-out", str(body), "--decision-out", str(dec), "--run-url", "U"]) == 0
    d = json.loads(dec.read_text())
    assert d["action"] == "upsert" and "RUSTSEC-2026-0650" in body.read_text()


def test_main_green_with_open_issue_closes_and_writes_empty_body(tmp_path):
    report = tmp_path / "audit.json"
    report.write_text(json.dumps(CLEAN))
    prev = tmp_path / "prev.md"
    prev.write_text("old body")
    body, dec = tmp_path / "body.md", tmp_path / "decision.json"
    esc.main(["--audit-json", str(report), "--exit-code", "0", "--previous-body", str(prev),
              "--body-out", str(body), "--decision-out", str(dec)])
    assert json.loads(dec.read_text())["action"] == "close" and body.read_text() == ""


def test_main_missing_report_file_is_no_report(tmp_path):
    body, dec = tmp_path / "body.md", tmp_path / "decision.json"
    esc.main(["--audit-json", str(tmp_path / "absent.json"), "--exit-code", "1",
              "--body-out", str(body), "--decision-out", str(dec)])
    d = json.loads(dec.read_text())
    assert d["failing"] is True and d["report"] is False


def test_title_and_label_match_the_workflow():
    text = (ROOT / ".github" / "workflows" / "scheduled-checks.yml").read_text(encoding="utf-8")
    assert f'title="{esc.TITLE}"' in text
    assert f"--label {esc.LABEL}" in text

"""The scheduled checks workflow: daily cargo audit (session CI1)."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TEXT = (ROOT / ".github" / "workflows" / "scheduled-checks.yml").read_text(encoding="utf-8")
WF = yaml.safe_load(TEXT)
ON = WF.get("on", WF.get(True))  # YAML 1.1 reads a bare `on:` as True
JOB = WF["jobs"]["cargo-audit"]
STEPS = JOB["steps"]


def _step(name):
    return next(s for s in STEPS if s.get("name") == name)


def test_daily_cron_not_on_the_hour():
    crons = [c["cron"] for c in ON["schedule"]]
    assert len(crons) == 1
    minute, hour, dom, month, dow = crons[0].split()
    assert minute.isdigit() and int(minute) != 0 and (dom, month, dow) == ("*", "*", "*")


def test_manual_trigger():
    assert "workflow_dispatch" in ON


def test_permissions_are_minimal():
    assert WF["permissions"] == {"contents": "read"}
    assert JOB["permissions"] == {"contents": "read", "issues": "write"}


def test_cargo_audit_pinned_and_installed_locked():
    version = WF["env"]["CARGO_AUDIT_VERSION"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    install = _step("Install cargo-audit (pinned)")["run"]
    assert install == 'cargo install --locked cargo-audit --version "$CARGO_AUDIT_VERSION"'
    assert "@latest" not in TEXT and "cargo binstall" not in TEXT
    cache = _step("Cache cargo-audit binary")
    assert cache["with"]["key"].endswith("${{ env.CARGO_AUDIT_VERSION }}")
    assert "CARGO_AUDIT_VERSION" in _step("Check the cargo-audit version")["run"]


def test_audit_runs_in_the_rust_wrapper_against_the_committed_lock():
    for name in ("Audit (push, pull request, manual run)", "Audit (scheduled)"):
        s = _step(name)
        assert s["working-directory"] == "wrappers/rust"
        assert "cargo audit" in s["run"]
        # no lock regeneration: nothing that would rewrite Cargo.lock
        assert "cargo update" not in s["run"] and "generate-lockfile" not in s["run"]
        assert "--fix" not in s["run"]


def test_escalation_only_on_schedule():
    esc = _step("Escalate (one issue, label security-audit)")
    assert esc["if"] == "always() && github.event_name == 'schedule'"
    assert _step("Audit (scheduled)")["if"] == "github.event_name == 'schedule'"
    assert _step("Audit (push, pull request, manual run)")["if"] == "github.event_name != 'schedule'"
    # Every step that touches issues is the escalation step.
    for s in STEPS:
        if "gh issue" in s.get("run", ""):
            assert s is esc


def test_escalation_keeps_one_issue_and_never_commits():
    run = _step("Escalate (one issue, label security-audit)")["run"]
    assert "tools/cargo_audit_escalate.py" in run
    assert 'gh issue create --title "$title" --label security-audit' in run
    assert "gh issue edit" in run and "gh issue close" in run and "exit 1" in run
    assert "git push" not in TEXT and "git commit" not in TEXT


def test_actions_pinned_like_the_rest_of_the_repo():
    uses = [s["uses"] for s in STEPS if "uses" in s]
    assert uses == ["actions/checkout@v5", "dtolnay/rust-toolchain@stable", "actions/cache@v4"]
    validate = (ROOT / ".github" / "workflows" / "validate.yml").read_text(encoding="utf-8")
    for u in uses:
        assert u in validate, u  # no action the repository does not already use


RUST_FILES = ["wrappers/rust/Cargo.lock", "wrappers/rust/Cargo.toml"]


def test_push_and_pull_request_filtered_to_the_two_rust_files():
    for event in ("push", "pull_request"):
        assert ON[event]["branches"] == ["main"], event
        assert ON[event]["paths"] == RUST_FILES, event
        assert "paths-ignore" not in ON[event]


def test_push_and_pull_request_audit_blocks():
    s = _step("Audit (push, pull request, manual run)")
    assert s["run"] == "cargo audit"  # its exit status fails the job
    assert "continue-on-error" not in s and "continue-on-error" not in JOB


def test_triggers_are_exactly_these():
    assert set(ON) == {"schedule", "workflow_dispatch", "push", "pull_request"}


def test_readme_lists_every_active_workflow():
    """CI1: README section 17's table and the repository tree name every
    active workflow, and the count sentence matches."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    active = sorted(p.name for p in (ROOT / ".github" / "workflows").glob("*.yml"))
    words = {5: "Five", 6: "Six", 7: "Seven", 8: "Eight"}
    assert f"{words[len(active)]} active workflows in [`.github/workflows`]" in readme
    tree = next(line for line in readme.splitlines() if "├── workflows/" in line)
    for name in active:
        assert f"| **`{name}`** |" in readme, name
        assert name[: -len(".yml")] in tree, name


def test_escalation_runs_even_when_an_earlier_step_failed():
    """CI1: always() on the escalation step, and a missing exit-code file
    (the audit never ran) counts as exit 1, so a broken install opens the
    issue as "no report" instead of failing silently."""
    esc = _step("Escalate (one issue, label security-audit)")
    assert esc["if"].startswith("always() && ")
    assert '"$(cat "$RUNNER_TEMP/audit-exit" 2>/dev/null || echo 1)"' in esc["run"]

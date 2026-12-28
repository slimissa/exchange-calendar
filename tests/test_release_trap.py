"""scripts/release.sh in a throwaway git repo with a bare "origin" (4b7).

On 2026-11-24 `scripts/release.sh 2.34.0` ran on a tree already released as
v2.34.0. The precondition failed ("VERSION is already 2.34.0"), and the
failure trap, which decided from HEAD's subject and origin/main's contents,
reverted the existing release commit and pushed the revert. These tests run
the real script against a scratch repository: every tool it calls is a stub,
`gh` is a stub that reports a CI result, and `sleep` is a no-op, so nothing
reaches the network or GitHub.
"""
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

if shutil.which("jq") is None or shutil.which("git") is None:  # pragma: no cover
    pytest.skip("release.sh needs git and jq", allow_module_level=True)

RELEASE_FILES = [
    "exchange_calendar.sql", "exchange_calendar.postgresql.sql", "exchange_calendar.mysql.sql",
    "exchange_calendar.sqlite.sql", "exchange_calendar.exchanges.parquet",
    "exchange_calendar.sessions.parquet", "exchange_calendar.holidays.parquet",
    "exchange_calendar.ad_hoc_closures.parquet", "exchange_calendar.confidence.parquet",
]
STUB_TOOLS = [
    "check_country_codes.py", "check_doc_facts.py", "check_doc_links.py", "check_fetcher_freshness.py",
    "check_verification.py",  # 4b13: in tools/local_gate.sh
    "check_recheck_dates.py",  # 4e2: in tools/local_gate.sh (ADR 0016 R14)
    "check_mic_codes.py", "check_mojibake.py", "check_release_claims.py", "check_snapshot_freshness.py",
    "check_snapshot_pins.py",  # SNAP1: in tools/local_gate.sh
    "check_stale_verifications.py", "check_stale_year_urls.py", "check_wrapper_snapshot.py",
    "derive_confidence.py", "export_parquet.py", "export_sql.py", "gen_readme_table.py",
    "migrate_sessions.py", "validate.py",
]
BUILD = '''import json
v = open("VERSION").read().strip()
json.dump({"meta": {"version": v}}, open("calendar.json", "w"))
'''


def git(cwd, *args, check=True):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and r.returncode:
        raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
    return r.stdout.strip()


def write(path, text, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode:
        path.chmod(path.stat().st_mode | mode)


def changelog(*versions):
    body = "# Changelog\n\n"
    for v in versions:
        body += f"## [{v}] - 2026-11-24\n\n- entry\n\n"
    return body


@pytest.fixture
def repo(tmp_path):
    """A releasable scratch repo at 1.0.0 with CHANGELOG [1.1.0] ready, pushed to a bare origin."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    bin_ = tmp_path / "bin"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "init", "-q", "-b", "main", str(work))
    for k, v in (("user.name", "release-test"), ("user.email", "release-test@localhost")):
        git(work, "config", k, v)
    (work / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "release.sh", work / "scripts" / "release.sh")
    shutil.copytree(ROOT / ".github" / "workflows", work / ".github" / "workflows")
    (work / "tools").mkdir()
    shutil.copy(ROOT / "tools" / "check_changelog_order.py", work / "tools" / "check_changelog_order.py")
    # 4b11.1: release.sh runs the shared gate file.
    shutil.copy(ROOT / "tools" / "local_gate.sh", work / "tools" / "local_gate.sh")
    for name in STUB_TOOLS:
        write(work / "tools" / name, "pass\n")
    write(work / "tools" / "build.py", BUILD)
    write(work / "tools" / "check_cross_language.sh", "exit 0\n")
    write(work / "tools" / "release_claims.json", json.dumps({"1.1.0": []}) + "\n")
    write(work / ".gitignore", "__pycache__/\n.pytest_cache/\n")
    write(work / "VERSION", "1.0.0\n")
    write(work / "README.md", "![registry](https://img.shields.io/badge/registry-1.0.0-orange)\n"
                              "automated fetchers as of v1.0.0\n")
    write(work / "CHANGELOG.md", changelog("1.1.0", "1.0.0"))
    write(work / "calendar.json", json.dumps({"meta": {"version": "1.0.0"}}))
    write(work / "wrappers" / "python" / "exchange_calendar" / "calendar.json", "{}")
    for d in ("javascript", "go", "rust"):
        (work / "wrappers" / d).mkdir(parents=True, exist_ok=True)
        write(work / "wrappers" / d / ".keep", "")
    for f in RELEASE_FILES:
        write(work / f, "x\n")
    write(work / "tests" / "test_ok.py", "def test_ok():\n    pass\n")
    write(work / "Makefile", "package:\n\tcp calendar.json wrappers/python/exchange_calendar/calendar.json\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "init")
    git(work, "remote", "add", "origin", str(origin))
    git(work, "push", "-q", "origin", "main")
    git(work, "branch", "-q", "--set-upstream-to=origin/main", "main")
    # PATH stubs: no network, no real CI, no waiting.
    for name in ("npm", "go", "cargo"):
        write(bin_ / name, "#!/bin/sh\nexit 0\n", stat.S_IEXEC)
    write(bin_ / "sleep", "#!/bin/sh\nexit 0\n", stat.S_IEXEC)
    write(bin_ / "gh", '#!/bin/sh\ncat "$GH_STUB_JSON"\n', stat.S_IEXEC)
    write(tmp_path / "ci.json", '[{"status": "completed", "conclusion": "success", "databaseId": 1}]')
    return {"work": work, "origin": origin, "bin": bin_, "ci": tmp_path / "ci.json"}


def release(r, version, ci="success", dry=False):
    r["ci"].write_text(json.dumps([{"status": "completed", "conclusion": ci, "databaseId": 7}]))
    env = dict(os.environ, PATH=f"{r['bin']}:{os.environ['PATH']}", GH_STUB_JSON=str(r["ci"]),
               POLL_TIMEOUT="5", DRY_RUN="1" if dry else "0")
    env.pop("GIT_DIR", None)
    return subprocess.run(["bash", "scripts/release.sh", version], cwd=r["work"], env=env,
                          capture_output=True, text=True, timeout=300)


def snapshot(r):
    return {
        "head": git(r["work"], "rev-parse", "HEAD"),
        "origin": git(r["origin"], "rev-parse", "main"),
        "log": git(r["origin"], "log", "--format=%s", "main"),
        "status": git(r["work"], "status", "--porcelain"),
        "version": (r["work"] / "VERSION").read_text().strip(),
    }


def test_a_normal_release_succeeds(repo):
    """Harness sanity: 1.0.0 -> 1.1.0 commits, pushes, polls the stub CI and tags."""
    p = release(repo, "1.1.0")
    assert p.returncode == 0, p.stdout + p.stderr
    s = snapshot(repo)
    assert s["log"].splitlines()[0] == "Release v1.1.0" and s["version"] == "1.1.0"
    assert git(repo["origin"], "tag", "--list") == "v1.1.0"


def test_rerun_on_a_released_tree_reverts_nothing(repo):
    """(1) The 2026-11-24 incident: release again a version that is already
    released. Run twice: once with the tag in place, once with the tag gone
    (so only "VERSION is already" stops it). Neither run may touch history."""
    assert release(repo, "1.1.0").returncode == 0
    before = snapshot(repo)
    p = release(repo, "1.1.0")
    assert p.returncode != 0
    assert "VERSION is already 1.1.0" in p.stderr
    assert "reverting" not in p.stderr and "history untouched" in p.stderr
    assert snapshot(repo) == before
    # Without the tag: the old trap reverted here (HEAD "Release v1.1.0", on origin/main).
    git(repo["work"], "tag", "-d", "v1.1.0")
    git(repo["work"], "push", "-q", "origin", ":refs/tags/v1.1.0")
    before = snapshot(repo)
    p = release(repo, "1.1.0")
    assert p.returncode != 0 and "reverting" not in p.stderr
    assert snapshot(repo) == before
    assert "Revert" not in before["log"]


def test_existing_tag_stops_before_any_change(repo):
    """(2) A tag v1.1.0 on origin only (not local, VERSION still 1.0.0) stops
    the run before the version bump; a local-only tag does too."""
    git(repo["work"], "tag", "v1.1.0")
    git(repo["work"], "push", "-q", "origin", "v1.1.0")
    git(repo["work"], "tag", "-d", "v1.1.0")
    before = snapshot(repo)
    p = release(repo, "1.1.0")
    assert p.returncode != 0
    assert "tag v1.1.0 already exists on origin" in p.stderr
    assert "Bumping version sites" not in p.stdout
    assert snapshot(repo) == before and before["version"] == "1.0.0"
    git(repo["work"], "push", "-q", "origin", ":refs/tags/v1.1.0")
    git(repo["work"], "tag", "v1.1.0")
    p = release(repo, "1.1.0")
    assert p.returncode != 0 and "tag v1.1.0 already exists locally" in p.stderr
    assert snapshot(repo) == before


def test_failure_after_own_commit_and_push_reverts_it(repo):
    """(3) CI fails on the release commit this run pushed: the trap reverts
    that commit on origin and no tag is made."""
    before = snapshot(repo)
    p = release(repo, "1.1.0", ci="failure")
    assert p.returncode != 0
    assert "this run pushed release commit" in p.stderr and "reverting it" in p.stderr
    log = git(repo["origin"], "log", "--format=%s", "main").splitlines()
    assert log[:3] == ['Revert "Release v1.1.0"', "Release v1.1.0", "init"]
    assert git(repo["origin"], "tag", "--list") == ""
    assert (repo["work"] / "VERSION").read_text().strip() == "1.0.0" == before["version"]
    assert git(repo["work"], "status", "--porcelain") == ""


def test_failure_before_the_commit_restores_files_only(repo):
    """A gate failure after the bump but before the commit restores the version
    sites and leaves history alone."""
    write(repo["work"] / "tools" / "validate.py", "raise SystemExit(3)\n")
    git(repo["work"], "commit", "-q", "-am", "make validate fail")
    git(repo["work"], "push", "-q", "origin", "main")
    before = snapshot(repo)
    p = release(repo, "1.1.0")
    assert p.returncode != 0
    assert "Restored version sites and artifacts on failure" in p.stderr
    assert snapshot(repo) == before



def _commit_and_push(r, path, text, msg):
    write(r["work"] / path, text)
    git(r["work"], "commit", "-q", "-am", msg)
    git(r["work"], "push", "-q", "origin", "main")


@pytest.mark.parametrize("path, text, message", [
    # A step after the bump clobbers VERSION (SENT-A guard).
    ("Makefile", "package:\n\tcp calendar.json wrappers/python/exchange_calendar/calendar.json\n"
                 "\techo 1.0.0 > VERSION\n",
     "VERSION reads 1.0.0 after the bump, expected 1.1.0"),
    # build.py writes a stale meta.version (the existing check fires).
    ("tools/build.py", 'import json\njson.dump({"meta": {"version": "1.0.0"}}, open("calendar.json", "w"))\n',
     "calendar.json meta.version is 1.0.0, expected 1.1.0"),
    # The wrapper copy is not refreshed (the existing check fires).
    ("Makefile", "package:\n\techo '{\"meta\": {\"version\": \"1.0.0\"}}' > "
                 "wrappers/python/exchange_calendar/calendar.json\n",
     "wrappers/python/exchange_calendar/calendar.json meta.version is 1.0.0, expected 1.1.0"),
], ids=["VERSION", "calendar.json", "wrapper-copy"])
def test_version_read_back_aborts_with_nothing_committed(repo, path, text, message):
    """SENT-A: after the bump and rebuild, VERSION, calendar.json meta.version
    and the wrapper copy must read back as the target, else the release stops
    before its commit and the version sites are restored. The release
    commits of v2.1.12 and v2.1.13 carry VERSION 2.1.10."""
    _commit_and_push(repo, path, text, "break the version read-back")
    before = snapshot(repo)
    p = release(repo, "1.1.0")
    assert p.returncode != 0
    assert message in p.stderr
    assert "Restored version sites and artifacts on failure" in p.stderr
    assert snapshot(repo) == before
    assert git(repo["origin"], "tag", "--list") == ""


def test_release_runs_the_shared_local_gate():
    """4b11.1: one gate. release.sh calls tools/local_gate.sh and keeps no
    inline copy of its commands; CI's validate.yml runs the same file."""
    release_sh = (ROOT / "scripts" / "release.sh").read_text(encoding="utf-8")
    gate = (ROOT / "tools" / "local_gate.sh").read_text(encoding="utf-8")
    assert 'bash tools/local_gate.sh "$VERSION"' in release_sh
    for line in gate.splitlines():
        if line.strip().startswith("run "):
            assert line.strip() not in release_sh, line
    assert "run python3 tools/migrate_sessions.py --check --quiet" in gate
    assert "bash tools/local_gate.sh" in (ROOT / ".github" / "workflows" / "validate.yml").read_text(encoding="utf-8")



def test_dry_run_runs_the_gate_and_changes_nothing(repo):
    """4b12: a dry run executes the read-only checks (the gate's stub tools
    run and leave a mark) and changes neither the tree nor origin."""
    write(repo["work"] / "tools" / "migrate_sessions.py",
          "open('gate-ran.marker', 'w').write('x')\n")
    write(repo["work"] / ".gitignore", "__pycache__/\n.pytest_cache/\ngate-ran.marker\n")
    git(repo["work"], "commit", "-q", "-am", "mark gate runs")
    git(repo["work"], "push", "-q", "origin", "main")
    before = snapshot(repo)
    p = release(repo, "1.1.0", dry=True)
    assert p.returncode == 0, p.stderr
    assert (repo["work"] / "gate-ran.marker").exists()
    assert "DRY RUN — stopping before commit" in p.stdout
    assert snapshot(repo) == before


def test_failing_gate_check_fails_a_dry_run(repo):
    """4b12: before, DRY_RUN=1 only printed the gate, so a failing check
    passed a dry run (4b11: migrate_sessions --check). Now it fails it, and
    nothing changes."""
    write(repo["work"] / "tools" / "migrate_sessions.py", "raise SystemExit(4)\n")
    git(repo["work"], "commit", "-q", "-am", "make migrate_sessions fail")
    git(repo["work"], "push", "-q", "origin", "main")
    before = snapshot(repo)
    p = release(repo, "1.1.0", dry=True)
    assert p.returncode != 0
    assert "DRY RUN — stopping before commit" not in p.stdout
    assert "nothing to restore" in p.stderr
    assert snapshot(repo) == before


def test_failing_changelog_order_fails_a_dry_run(repo):
    """4b12: the CHANGELOG order check runs in a dry run (it was printed only)."""
    write(repo["work"] / "CHANGELOG.md", changelog("1.0.0", "1.1.0"))
    git(repo["work"], "commit", "-q", "-am", "break the order")
    git(repo["work"], "push", "-q", "origin", "main")
    p = release(repo, "1.1.0", dry=True)
    assert p.returncode != 0
    assert "DRY RUN — stopping before commit" not in p.stdout


# --- 4e3: stray changes to tracked files, cargo --locked ------------------------

def _cargo_rewrites_lock(r):
    """A tracked lock file, and a `cargo` stub that rewrites it when the gate
    runs (the 2026-12-07 shape: a package manager rewriting its lock file)."""
    write(r["work"] / "wrappers" / "rust" / "Cargo.lock", "# lock v1\n")
    git(r["work"], "add", "wrappers/rust/Cargo.lock")
    git(r["work"], "commit", "-q", "-m", "track a lock file")
    git(r["work"], "push", "-q", "origin", "main")
    write(r["bin"] / "cargo", "#!/bin/sh\necho '# rewritten' >> Cargo.lock\nexit 0\n", stat.S_IEXEC)


def test_stray_change_to_a_tracked_file_stops_the_release(repo):
    """4e3: a tracked file outside RELEASE_FILES modified during the gate stops
    the run before the commit, names the file, restores the version sites and
    leaves history alone."""
    _cargo_rewrites_lock(repo)
    before = snapshot(repo)
    p = release(repo, "1.1.0")
    assert p.returncode != 0
    assert "not in the release's staged list: wrappers/rust/Cargo.lock" in p.stderr
    assert "Committing release" not in p.stdout
    assert "Restored version sites and artifacts on failure" in p.stderr
    after = snapshot(repo)
    assert {k: after[k] for k in ("head", "origin", "log", "version")} == \
           {k: before[k] for k in ("head", "origin", "log", "version")}
    # The stray change itself is left in place for the maintainer to inspect.
    assert after["status"] == "M wrappers/rust/Cargo.lock"
    assert git(repo["origin"], "tag", "--list") == ""


def test_stray_change_fails_a_dry_run(repo):
    """4e3: the check is read-only, so a dry run runs it too."""
    _cargo_rewrites_lock(repo)
    p = release(repo, "1.1.0", dry=True)
    assert p.returncode != 0
    assert "wrappers/rust/Cargo.lock" in p.stderr
    assert "DRY RUN — stopping before commit" not in p.stdout


def test_every_stray_file_is_named(repo):
    """4e3: two stray files, both named; the release files the rebuild
    rewrites (calendar.json, the wrapper copy, VERSION, README.md) are not."""
    write(repo["work"] / "notes.txt", "a\n")
    git(repo["work"], "add", "notes.txt")
    git(repo["work"], "commit", "-q", "-m", "track notes")
    git(repo["work"], "push", "-q", "origin", "main")
    write(repo["work"] / "tools" / "migrate_sessions.py",
          "open('notes.txt', 'a').write('b')\nopen('tests/test_ok.py', 'a').write('# x')\n")
    git(repo["work"], "commit", "-q", "-am", "gate touches two tracked files")
    git(repo["work"], "push", "-q", "origin", "main")
    p = release(repo, "1.1.0")
    assert p.returncode != 0
    assert "not in the release's staged list: notes.txt, tests/test_ok.py" in p.stderr
    for staged in ("calendar.json", "VERSION", "README.md"):
        assert staged not in p.stderr.split("staged list:")[1]


def test_untracked_files_from_the_gate_do_not_stop_the_release(repo):
    """4e3: only tracked files are checked; an untracked file the gate leaves
    (not ignored) is not taken by `git add` either."""
    write(repo["work"] / "tools" / "migrate_sessions.py", "open('scratch.out', 'w').write('x')\n")
    git(repo["work"], "commit", "-q", "-am", "gate writes an untracked file")
    git(repo["work"], "push", "-q", "origin", "main")
    p = release(repo, "1.1.0")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "no tracked file outside the release's staged list changed" in p.stdout


def test_cargo_runs_locked_in_the_gate():
    """4e3: every cargo command the gate runs, directly or through the
    cross-language runner, passes --locked, so cargo fails instead of
    rewriting wrappers/rust/Cargo.lock."""
    for rel in ("tools/local_gate.sh", "tools/check_cross_language.sh"):
        lines = [l for l in (ROOT / rel).read_text(encoding="utf-8").splitlines()
                 if "cargo " in l and not l.lstrip().startswith("#")]
        assert lines, rel
        for line in lines:
            assert "--locked" in line, f"{rel}: {line.strip()}"


# --- CI1: the path-filtered scheduled-checks workflow ---------------------------

def test_scheduled_checks_is_path_filtered_and_not_polled(repo):
    """CI1: scheduled-checks.yml fires on push only for the two Rust lock files,
    which the release commit never touches: the static preflight accepts it
    as path-filtered without a POLLED_WORKFLOWS entry. The fixture copies the
    real workflows directory, so this is the real file."""
    assert (repo["work"] / ".github" / "workflows" / "scheduled-checks.yml").exists()
    p = release(repo, "1.1.0", dry=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "scheduled-checks.yml: push-triggered but path-filtered, cannot fire on release commit" in p.stdout
    assert "scheduled-checks.yml is polled" not in p.stdout


def test_scheduled_checks_would_be_required_if_its_filter_matched_a_release_file(repo):
    """CI1: the classification is real, not a pass-through: the same workflow
    with VERSION in its push paths fires on the release commit, and the
    preflight stops because it is not polled."""
    wf = repo["work"] / ".github" / "workflows" / "scheduled-checks.yml"
    text = wf.read_text(encoding="utf-8")
    text = text.replace("      - 'wrappers/rust/Cargo.toml'\n", "      - 'wrappers/rust/Cargo.toml'\n      - 'VERSION'\n", 1)
    assert "- 'VERSION'" in text
    wf.write_text(text, encoding="utf-8")
    git(repo["work"], "commit", "-q", "-am", "widen the filter")
    git(repo["work"], "push", "-q", "origin", "main")
    p = release(repo, "1.1.0", dry=True)
    assert p.returncode != 0
    assert "per-push workflow scheduled-checks.yml is not in POLLED_WORKFLOWS" in p.stderr

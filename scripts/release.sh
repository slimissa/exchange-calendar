#!/usr/bin/env bash

# State this run sets, read by the failure trap (4b7). The trap acts only on
# what THIS run did, never on what HEAD looks like:
#   TREE_MUTATED=1  once this run starts writing version sites/artifacts;
#   RELEASE_SHA     the release commit this run created (empty before);
#   RELEASE_PUSHED=1 once this run pushed RELEASE_SHA to origin/main;
#   RELEASE_COMPLETE=1 once the release has been tagged and pushed: a
#   non-zero exit after that is a post-success hiccup and must NOT revert.
TREE_MUTATED=0
RELEASE_SHA=""
RELEASE_PUSHED=0
RELEASE_COMPLETE=0
#
# release.sh — cut a release for the exchange-calendar registry.
#
# Runs through: static preflight (orphan variables, workflow coverage,
# manifest precondition) →
# preconditions → version bump → rebuild → local gate (incl. release
# claims) → commit → push → poll CI → tag → push tag.
#
# Usage:
#   scripts/release.sh 2.3.0
#   DRY_RUN=1 scripts/release.sh 2.3.0
#
# DRY_RUN=1 (4b12) runs every read-only check for real: static preflight,
# CHANGELOG order, preconditions and tools/local_gate.sh on the current tree.
# It skips only what changes the tree or the remote: version bump, rebuild
# writes, commit, push, CI poll and tag. A dry run that passes means the gate
# passes; a failing check fails the dry run.
#
# Preconditions (all enforced):
#   - on main, clean tree, up to date with origin
#   - VERSION differs from the target, and tag v<target> exists neither
#     locally nor on origin (checked first)
#   - CHANGELOG.md already has a "## [<target>]" section
#
# Refuses on any failure. Does not force-push. Never tags a commit whose
# CI has not passed on origin.

set -euo pipefail

VERSION="${1:-}"
DRY_RUN="${DRY_RUN:-0}"
POLL_TIMEOUT="${POLL_TIMEOUT:-900}"   # 15 min
POLL_INTERVAL=15

# On any non-zero exit after the version sites have been bumped, restore
# the four mutable files to their committed state. Prevents a failed gate
# from leaving the tree dirty and blocking a retry.
cleanup_on_failure() {
    local rc=$?
    if (( rc == 0 )); then exit 0; fi
    if [[ "${RELEASE_COMPLETE:-0}" == "1" ]]; then
        printf '\033[1;33m==>\033[0m non-zero exit after release completion; no recovery needed\n' >&2
        exit $rc
    fi

    # v2.10.1: distinguish pre-commit from post-commit failure.
    # Before this, `git checkout HEAD -- <files>` was a no-op when
    # HEAD was the release commit itself, leaving the tree half-bumped
    # and the next release.sh refusing on `VERSION is already X`.
    local files="VERSION README.md CHANGELOG.md calendar.json wrappers/python/exchange_calendar/calendar.json"
    files="$files exchange_calendar.sql exchange_calendar.postgresql.sql"
    files="$files exchange_calendar.mysql.sql exchange_calendar.sqlite.sql"
    files="$files exchange_calendar.exchanges.parquet exchange_calendar.sessions.parquet"
    files="$files exchange_calendar.holidays.parquet exchange_calendar.ad_hoc_closures.parquet"
    files="$files exchange_calendar.confidence.parquet"

    # 4b7: decide from this run's own state. Until 4b7 this branch read
    # HEAD's subject ("Release v...") and origin/main's contents, so a run
    # that failed a precondition on an already released tree reverted the
    # existing release commit and pushed the revert (5010ff7, 2026-11-24).
    if [[ -n "${RELEASE_SHA:-}" ]]; then
        if [[ "$(git rev-parse HEAD 2>/dev/null)" != "$RELEASE_SHA" ]]; then
            printf '\033[1;31m==>\033[0m HEAD is no longer the release commit this run made (%s); not touching history, manual recovery needed\n' "$RELEASE_SHA" >&2
            exit $rc
        fi
        if [[ "${RELEASE_PUSHED:-0}" == "1" ]]; then
            printf '\033[1;33m==>\033[0m this run pushed release commit %s; reverting it\n' "$RELEASE_SHA" >&2
            # Discard working-tree changes before reverting; `git revert`
            # refuses on a dirty tree.
            git reset --hard HEAD 2>/dev/null || true
            git revert "$RELEASE_SHA" --no-edit || {
                printf '\033[1;31m==>\033[0m revert failed; manual recovery needed\n' >&2
                exit $rc
            }
            git push origin main || {
                printf '\033[1;31m==>\033[0m push failed; manual recovery needed\n' >&2
                exit $rc
            }
        else
            printf '\033[1;33m==>\033[0m the release commit this run made (%s) was local-only; resetting\n' "$RELEASE_SHA" >&2
            git reset --hard HEAD~1
        fi
    elif [[ "${TREE_MUTATED:-0}" == "1" ]]; then
        for f in $files; do
            git checkout HEAD -- "$f" 2>/dev/null || true
        done
    else
        printf '\033[1;33m==>\033[0m failed before any change; nothing to restore, history untouched\n' >&2
        exit $rc
    fi
    printf '\033[1;33m==>\033[0m Restored version sites and artifacts on failure\n' >&2

}
trap cleanup_on_failure EXIT

# Workflows the release waits on. Single source of truth: the poll loop
# below iterates this array, and check_workflows_covered() fails if a
# per-push workflow exists that is not listed here.
POLLED_WORKFLOWS=(
    "validate.yml"
    "rust-verify.yml"
)

# Files the release commit touches. Used by `git add` below and by
# check_workflows_covered() to decide which path-filtered push workflows
# can fire on the release commit.
RELEASE_FILES=(
    VERSION README.md CHANGELOG.md
    calendar.json wrappers/python/exchange_calendar/calendar.json
    exchange_calendar.sql exchange_calendar.postgresql.sql
    exchange_calendar.mysql.sql exchange_calendar.sqlite.sql
    exchange_calendar.exchanges.parquet exchange_calendar.sessions.parquet
    exchange_calendar.holidays.parquet exchange_calendar.ad_hoc_closures.parquet
    exchange_calendar.confidence.parquet
)

# ── helpers ────────────────────────────────────────────────────────
say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m  ✓\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }
run() {
    if [[ "$DRY_RUN" == "1" ]]; then
        printf '\033[1;33m  [dry-run]\033[0m %s\n' "$*"
    else
        "$@"
    fi
}

# Detect template variables that were renamed but not updated everywhere.
# A heredoc referencing an undefined variable only fails at expansion time,
# not parse time, which can be after the tree has been mutated. Ported from
# ISO 3166 v1.6.7 (scripts/release.sh). Scans the whole script, not only
# heredocs.
check_no_orphan_variables() {
    local orphans
    # grep -n prefixes line numbers, so the comment filter must strip
    # them before matching '^\s*#'. Without this, a $VAR in a comment
    # fires the check. Both upper- and lower-case variable names are
    # matched; the original upper-only pattern missed $version, $root.
    # Uppercase-only match is intentional: the check looks for
    # ${CONSTANT_STYLE} variables, which is the heredoc convention.
    # Lowercase names are almost always loop locals (`for f in ...`),
    # which this check cannot distinguish from real orphans.
    orphans="$(grep -nE '\$\{[A-Z_]+\}|\$[A-Z_]{3,}' scripts/release.sh \
        | grep -vE '^[0-9]+:[[:space:]]*#' \
        | grep -oE '\$\{?[A-Z_]+' \
        | sort -u \
        | while read -r v; do
            v="${v#\$}"
            v="${v#\{}"
            # A variable is defined if it appears as assignment anywhere.
            if ! grep -qE "(^|[[:space:]])${v}=" scripts/release.sh; then
                echo "$v"
            fi
        done || true)"

    if [[ -n "$orphans" ]]; then
        echo "orphan variables (defined nowhere, expanded somewhere):" >&2
        echo "$orphans" | sed 's/^/  /' >&2
        die "release script references undefined variables"
    fi
}

# 4e3: after the gate and the rebuild, every modified tracked file must be
# one the release commit stages. `git add` below takes RELEASE_FILES only, so a
# tracked file the gate or the rebuild changed (a lock file rewritten by a
# package manager, as on 2026-12-07) would be left out of the release commit
# with no message. Untracked files are not checked: git add does not take them
# either, and the gate's caches are ignored.
check_no_stray_changes() {
    local changed stray f r staged
    changed="$(git diff --name-only HEAD --)"
    stray=""
    while IFS= read -r f; do
        [[ -n "$f" ]] || continue
        staged=0
        for r in "${RELEASE_FILES[@]}"; do
            if [[ "$f" == "$r" ]]; then staged=1; break; fi
        done
        [[ "$staged" == "1" ]] || stray="${stray:+$stray, }$f"
    done <<< "$changed"
    [[ -z "$stray" ]] || die "tracked file(s) changed during the gate or the rebuild and not in the release's staged list: $stray"
    ok "no tracked file outside the release's staged list changed"
}

# Every workflow that fires on a push to main must be in POLLED_WORKFLOWS,
# otherwise the release can be tagged while that workflow is red or still
# running. *.yml.disabled files are not enumerated. Fails closed: an
# unparseable workflow or a missing PyYAML is an error, not a pass.
# A push workflow with a `paths:` filter only counts when at least one
# RELEASE_FILES entry matches it (a workflow that cannot fire on the release
# commit has no run to poll). Prints WARN when a polled workflow cannot fire.
check_workflows_covered() {
    local classified kind wf found d triggers_seen
    classified="$(python3 - "${RELEASE_FILES[@]}" <<'PY'
import fnmatch, re, sys
from pathlib import Path

RELEASE_FILES = sys.argv[1:]

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is required for the workflow-coverage check (pip install pyyaml)")

def triggers(doc):
    # YAML 1.1 loads a bare `on:` key as boolean True.
    on = doc.get("on", doc.get(True))
    if on is None:
        raise ValueError("no 'on:' block")
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return {k: None for k in on}
    if isinstance(on, dict):
        return on
    raise ValueError("unrecognised 'on:' shape")

def fires_on_main_push(trig):
    if "push" not in trig:
        return False
    cfg = trig["push"]
    if not isinstance(cfg, dict):
        return True
    if cfg.get("branches") is not None:
        return any(fnmatch.fnmatch("main", pat) for pat in cfg["branches"])
    if cfg.get("branches-ignore") is not None:
        return not any(fnmatch.fnmatch("main", pat) for pat in cfg["branches-ignore"])
    if "tags" in cfg or "tags-ignore" in cfg:
        return False  # tag-only filter: branch pushes do not trigger it
    return True

def glob_re(pat):
    out, i = "", 0
    while i < len(pat):
        if pat.startswith("**", i):
            out += ".*"; i += 2
        elif pat[i] == "*":
            out += "[^/]*"; i += 1
        elif pat[i] == "?":
            out += "[^/]"; i += 1
        else:
            out += re.escape(pat[i]); i += 1
    return re.compile("^" + out + "$")

def fires_on_release_commit(trig):
    cfg = trig["push"]
    if not isinstance(cfg, dict):
        return True
    paths, ignore = cfg.get("paths"), cfg.get("paths-ignore")
    if paths is not None:
        if any(p.startswith("!") for p in paths):
            return True  # negation patterns not evaluated: assume it fires
        return any(glob_re(p).match(f) for p in paths for f in RELEASE_FILES)
    if ignore is not None:
        return any(not any(glob_re(p).match(f) for p in ignore)
                   for f in RELEASE_FILES)
    return True

files = sorted(list(Path(".github/workflows").glob("*.yml"))
               + list(Path(".github/workflows").glob("*.yaml")))
for f in files:
    try:
        trig = triggers(yaml.safe_load(f.read_text(encoding="utf-8")))
    except Exception as exc:
        sys.exit("cannot classify %s: %s" % (f.name, exc))
    if not fires_on_main_push(trig):
        kind = "OTHER"
    elif fires_on_release_commit(trig):
        kind = "PUSH"
    else:
        kind = "PATHFILTERED"
    print(kind, f.name, ",".join(str(k) for k in trig))
PY
)" || die "workflow-coverage check could not run"

    while read -r kind wf triggers_seen; do
        [[ -n "$kind" ]] || continue
        found=0
        for d in "${POLLED_WORKFLOWS[@]}"; do
            [[ "$d" == "$wf" ]] && found=1
        done
        if [[ "$kind" == "OTHER" ]]; then
            ok "$wf: not per-push (on: $triggers_seen), not required in poll list"
            continue
        fi
        if [[ "$kind" == "PATHFILTERED" ]]; then
            if [[ "$found" -eq 1 ]]; then
                printf '\033[1;33m  WARN\033[0m %s is polled but its push paths filter matches no RELEASE_FILES entry; it will not run on the release commit and the poll will time out\n' "$wf"
            else
                ok "$wf: push-triggered but path-filtered, cannot fire on release commit"
            fi
            continue
        fi
        [[ "$found" -eq 1 ]] \
            || die "per-push workflow $wf is not in POLLED_WORKFLOWS; add it to the array"
        ok "$wf: per-push, in poll list"
    done <<< "$classified"
}

# ── arguments ──────────────────────────────────────────────────────
[[ -n "$VERSION" ]] || die "usage: $0 <x.y.z>   (e.g. 2.3.0)"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "version must be x.y.z, got: $VERSION"

cd "$(git rev-parse --show-toplevel)"
ROOT="$(pwd)"
say "Releasing exchange-calendar v$VERSION (dry_run=$DRY_RUN)"

# Fail early if the target version has no entry in the claims manifest.
# Ported from ISO 3166 v1.6.6. Catches a missing manifest entry at
# preflight, before the version bump and rebuild mutate the tree.
check_manifest_has_version() {
    local manifest="$ROOT/tools/release_claims.json"
    [[ -f "$manifest" ]] || die "claims manifest not found: $manifest"
    if ! python3 - "$manifest" "$VERSION" <<'PYINNER'
import json, sys
path, version = sys.argv[1], sys.argv[2]
sys.exit(0 if version in json.load(open(path)) else 1)
PYINNER
    then
        die "version $VERSION missing from tools/release_claims.json"
    fi
    ok "claims manifest has entry for $VERSION"
}

# ── static preflight ───────────────────────────────────────────────
# File-only checks; they need no git state and run before anything mutates
# the tree.
say "Static preflight"

check_no_orphan_variables
ok "no orphan variables in release.sh"

check_workflows_covered
check_manifest_has_version

# [Unreleased] first, released headings strictly descending, no duplicates.
# Read-only: runs in a dry run too (4b12).
python3 tools/check_changelog_order.py
ok "CHANGELOG heading order"

# ── preconditions ──────────────────────────────────────────────────
say "Checking preconditions"

# 4b7: refuse an already released version before anything else, plainly.
CURRENT="$(cat VERSION)"
[[ "$CURRENT" != "$VERSION" ]] || die "VERSION is already $VERSION: v$VERSION looks released; nothing to do"
if git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null; then
    die "tag v$VERSION already exists locally; refusing to release it again"
fi
if git ls-remote --exit-code --tags origin "refs/tags/v$VERSION" >/dev/null 2>&1; then
    die "tag v$VERSION already exists on origin; refusing to release it again"
fi
ok "v$VERSION is not tagged locally or on origin; VERSION is $CURRENT"

[[ "$(git branch --show-current)" == "main" ]] || die "not on main"
ok "on main"

[[ -z "$(git status --porcelain)" ]] || die "working tree is dirty: $(git status --porcelain | head -1)"
ok "working tree clean"

git fetch origin main --quiet
LOCAL="$(git rev-parse HEAD)"
REMOTE="$(git rev-parse origin/main)"
[[ "$LOCAL" == "$REMOTE" ]] || die "local main ($LOCAL) is not origin/main ($REMOTE)"
ok "main is up to date with origin"


grep -q "^## \[$VERSION\]" CHANGELOG.md \
    || die "CHANGELOG.md has no '## [$VERSION]' section — write it first"
ok "CHANGELOG has [${VERSION}] section"

# ── version bump ───────────────────────────────────────────────────
say "Bumping version sites"

# From here on a failure restores the version sites and artifacts.
[[ "$DRY_RUN" == "1" ]] || TREE_MUTATED=1

run bash -c "echo '$VERSION' > VERSION"
ok "VERSION → $VERSION"

run bash -c "sed -i 's|registry-[0-9.]*-orange|registry-${VERSION}-orange|' README.md"
[[ "$DRY_RUN" == "1" ]] || grep -q "registry-${VERSION}-orange" README.md \
    || die "README badge not updated"
ok "README badge → $VERSION"

# tools/check_doc_facts.py compares "as of vX.Y.Z" in the README prose with
# VERSION, so the sentence moves with the badge or CI fails after the release.
run bash -c "sed -i 's|automated fetchers as of v[0-9.]*|automated fetchers as of v${VERSION}|' README.md"
[[ "$DRY_RUN" == "1" ]] || grep -q "automated fetchers as of v${VERSION}" README.md \
    || die "README 'as of v...' sentence not updated"
ok "README 'as of' sentence → v$VERSION"

# CHANGELOG top entry is already correct (checked above). Verify
# it's still the first dated version heading.
TOP="$(grep -m1 '^## \[' CHANGELOG.md | sed -E 's/^## \[([^]]+)\].*/\1/')"
[[ "$TOP" == "$VERSION" ]] || die "CHANGELOG top entry is $TOP, expected $VERSION"
ok "CHANGELOG top entry = $VERSION"

# ── rebuild artifacts ──────────────────────────────────────────────
say "Rebuilding distribution artifacts"

run python3 tools/build.py
# The SQL exports carry calendar.json's meta.version in their header, so they
# are stale as soon as build.py has bumped it. Rewrite them (not --check) so
# the pytest gate and the CI drift check see matching files.
run python3 tools/export_sql.py
# The Parquet footers carry meta.version too (ADR 0012 section 4), so the five
# files are stale as soon as build.py has bumped it. Needs pyarrow
# (pip install -r requirements.txt). The CSV and TSV files carry no version and
# are not regenerated here.
run python3 tools/export_parquet.py
run make package

if [[ "$DRY_RUN" != "1" ]]; then
    # Verify both the root artifact and the wrapper's bundled copy. The
    # wrapper copy is a plain file copy, not a generator output — if
    # `make package` fails silently, the two can disagree and the wheel
    # ships stale data.
    # SENT-A: VERSION itself is read back as well. The release commits of
    # v2.1.12 (645bedb) and v2.1.13 (d78f5a7) carry VERSION 2.1.10, and
    # calendar.json with it: nothing read either back then.
    V="$(tr -d '[:space:]' < VERSION)"
    [[ "$V" == "$VERSION" ]] || die "VERSION reads $V after the bump, expected $VERSION"
    ok "VERSION reads back $VERSION"
    for f in calendar.json wrappers/python/exchange_calendar/calendar.json; do
        V="$(python3 -c "import json; print(json.load(open('$f'))['meta']['version'])")"
        [[ "$V" == "$VERSION" ]] || die "$f meta.version is $V, expected $VERSION"
        ok "$f meta.version = $VERSION"
    done
fi

# ── local gate ─────────────────────────────────────────────────────
# tools/local_gate.sh holds the gate (4b11.1): the same file runs in CI
# (validate.yml, job local-gate) and in work sessions. Every check in it is
# read-only, so it runs for real in a dry run too (4b12): a dry run checks
# the current tree; a release checks the bumped and rebuilt one.
DRY_RUN=0 bash tools/local_gate.sh "$VERSION"

# Read-only, so it runs in a dry run too (4e3).
check_no_stray_changes

# ── commit + push ──────────────────────────────────────────────────
say "Committing release"

run git add "${RELEASE_FILES[@]}"

if [[ "$DRY_RUN" == "1" ]]; then
    say "DRY RUN — stopping before commit. Would run:"
    echo "    git commit -m 'Release v$VERSION'"
    echo "    git push origin main"
    echo "    (poll CI on the pushed SHA)"
    echo "    # tag message derived from CHANGELOG into /tmp/release-tag-message.txt"
    echo "    git tag -a v$VERSION -F /tmp/release-tag-message.txt"
    echo "    git push origin v$VERSION"
    exit 0
fi

git commit -m "Release v$VERSION"
SHA="$(git rev-parse HEAD)"
RELEASE_SHA="$SHA"
say "Commit: $SHA"

git push origin main
RELEASE_PUSHED=1
ok "pushed to origin/main"

# ── poll CI ────────────────────────────────────────────────────────
# Gate on the workflows listed in POLLED_WORKFLOWS. check_workflows_covered()
# (static preflight) fails the release if a per-push workflow is missing.
say "Polling CI on $SHA (timeout ${POLL_TIMEOUT}s)"

poll_workflow() {
    local workflow="$1"
    local deadline=$(( $(date +%s) + POLL_TIMEOUT ))

    while :; do
        # Read every run for the SHA, not just the first. A rerun or a
        # simultaneous push+dispatch produces multiple runs per workflow;
        # the older "--limit 1" form returned green on whichever was
        # newest while a sibling run could still be pending or failed.
        local json total pending failed first_fail
        json="$(gh run list --workflow="$workflow" --commit="$SHA" \
                    --limit 100 --json status,conclusion,databaseId \
                    2>/dev/null || echo '[]')"

        total="$(jq 'length'                                                          <<< "$json" 2>/dev/null || echo 0)"
        pending="$(jq '[.[] | select(.status != "completed")] | length'                <<< "$json" 2>/dev/null || echo 0)"
        # Only terminal failure conclusions count. A queued/in-progress
        # run may report conclusion as null OR "" — neither is a failure.
        failed="$(jq '[.[] | select(.conclusion == "failure" or .conclusion == "cancelled" or .conclusion == "timed_out" or .conclusion == "startup_failure" or .conclusion == "action_required")] | length' <<< "$json" 2>/dev/null || echo 0)"
        first_fail="$(jq -r '[.[] | select(.conclusion == "failure" or .conclusion == "cancelled" or .conclusion == "timed_out" or .conclusion == "startup_failure" or .conclusion == "action_required")][0].databaseId // ""' <<< "$json" 2>/dev/null || echo "")"

        if (( total == 0 )); then
            printf '\033[1;33m  …\033[0m %s: no run visible yet\n' "$workflow"

        elif (( failed > 0 )); then
            # GitHub's API occasionally reports a non-success conclusion
            # transiently on a run that then settles to success. Confirm
            # with one re-check 20s later before dying.
            sleep 20
            local recheck failed2
            recheck="$(gh run list --workflow="$workflow" --commit="$SHA" \
                          --limit 100 --json status,conclusion,databaseId \
                          2>/dev/null || echo '[]')"
            failed2="$(jq '[.[] | select(.conclusion == "failure" or .conclusion == "cancelled" or .conclusion == "timed_out" or .conclusion == "startup_failure" or .conclusion == "action_required")] | length' <<< "$recheck" 2>/dev/null || echo 0)"
            if (( failed2 > 0 )); then
                die "$workflow: run $first_fail conclusion != success on $SHA (confirmed after recheck)"
            fi
            # transient — fall through and keep polling

        elif (( pending > 0 )); then
            printf '\033[1;33m  …\033[0m %s: %d run(s), %d pending\n' "$workflow" "$total" "$pending"

        else
            ok "$workflow: $total run(s), all success"
            return 0
        fi

        if (( $(date +%s) > deadline )); then
            die "$workflow: timed out after ${POLL_TIMEOUT}s on $SHA"
        fi
        sleep "$POLL_INTERVAL"
    done
}

for wf in "${POLLED_WORKFLOWS[@]}"; do
    poll_workflow "$wf"
done

# ── tag ────────────────────────────────────────────────────────────
say "Tagging (CI green on $SHA)"

# Generate the tag message from the CHANGELOG
TAG_MESSAGE_FILE="/tmp/release-tag-message.txt"
python3 - "$VERSION" > "$TAG_MESSAGE_FILE" <<'PYEOF'
import re, sys
from pathlib import Path
version = sys.argv[1]
text = Path("CHANGELOG.md").read_text(encoding="utf-8")
pattern = rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)"
m = re.search(pattern, text, re.M | re.S)
if not m: sys.exit(f"CHANGELOG section for {version} not found")
print(f"Exchange Calendar Registry v{version}")
print()
print(m.group(1).strip())
PYEOF

# Tag using the file
git tag -a "v$VERSION" -F "$TAG_MESSAGE_FILE" --cleanup=verbatim

# Verify git recorded the same message. Compare after stripping trailing
# newlines: `git for-each-ref` appends one newline to its output, and the
# tag message may add another. Bash's $(...) strips them, so the two
# strings are equal when the messages are equal.
if [ "$(git for-each-ref "refs/tags/v$VERSION" --format='%(contents)')" != \
     "$(cat "$TAG_MESSAGE_FILE")" ]; then
    die "tag message in git does not match the file; delete the tag and retry"
fi

# Push the specific tag
git push origin "v$VERSION"

# ── summary ────────────────────────────────────────────────────────
say "Done."
RELEASE_COMPLETE=1
echo "  Version: v$VERSION"
echo "  Commit:  $SHA"
echo "  Origin:  $(git config --get remote.origin.url)"
echo "  Runs:    gh run list --commit $SHA"

exit 0

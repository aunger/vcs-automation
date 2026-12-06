#!/usr/bin/env bash
# test_session_start.sh: tests for the session-start hook and .claude/install-plugins.sh,
# the lines it runs that fetch aunger/dot-and-tilde's install-plugins.sh at the commit
# .claude/vcs-automation-tools pins and run it.
#
# Without the network: a copy of .claude/install-plugins.sh in a fixture checkout,
# beside a fixture marketplace, fetches from a local repository that git's
# url.<base>.insteadOf (set through GIT_CONFIG_COUNT) puts in place of
# https://github.com/. That repository's install-plugins.sh at the pinned commit is a
# stand-in that records its arguments; a later commit, the branch tip, holds another.
# The hook cases run a copy of the hook beside a stand-in install-plugins.sh.
#
# Always exits 0 on success, non-zero on failure.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
BOOTSTRAP="$REPO_ROOT/.claude/install-plugins.sh"
HOOK="$REPO_ROOT/.claude/hooks/session-start.sh"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/session-start-test-XXXXXX")"
TMP="$(cd "$TMP" && pwd -P)"
trap 'rm -rf "$TMP"' EXIT

# Git that reads no configuration but what a case gives it.
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
fixture_git() {
    git -c user.name=test -c user.email=test@example.invalid -c init.defaultBranch=main "$@"
}

echo "=== (a) install-plugins.sh runs dot-and-tilde's script at the url and commit the marketplace pins ==="
# The "remote": $TMP/remote/fixture/tools, standing for https://github.com/fixture/tools.
UPSTREAM="$TMP/remote/fixture/tools"
mkdir -p "$UPSTREAM/.claude"
fixture_git init -q "$UPSTREAM"
fixture_git -C "$UPSTREAM" config uploadpack.allowAnySHA1InWant true
cat > "$UPSTREAM/.claude/install-plugins.sh" << 'EOF'
printf 'pinned %s|%s|%s\n' "$0" "$#" "$1"
exit "$(cat "$1/exit-code")"
EOF
fixture_git -C "$UPSTREAM" add -A
fixture_git -C "$UPSTREAM" commit -q -m pinned
PINNED_SHA=$(git -C "$UPSTREAM" rev-parse HEAD)
echo 'echo tip; exit 9' > "$UPSTREAM/.claude/install-plugins.sh"
fixture_git -C "$UPSTREAM" commit -q -a -m tip

# The checkout: a copy of the bootstrap beside a marketplace pinning $PINNED_SHA.
CHECKOUT="$TMP/checkout"
MARKETPLACE_DIR="$CHECKOUT/.claude/vcs-automation-tools"
mkdir -p "$MARKETPLACE_DIR/.claude-plugin"
cp "$BOOTSTRAP" "$CHECKOUT/.claude/install-plugins.sh"
write_marketplace() {
    python3 - "$MARKETPLACE_DIR/.claude-plugin/marketplace.json" "$1" << 'PY'
import json
import sys

path, sha = sys.argv[1], sys.argv[2]
source = {"source": "git-subdir", "url": "fixture/tools", "path": "plugins/alpha", "sha": sha}
marketplace = {"name": "fixture-tools", "plugins": [{"name": "alpha", "source": source}]}
with open(path, "w", encoding="utf-8") as handle:
    json.dump(marketplace, handle)
PY
}

# Runs the copy from /, with git sending https://github.com/ to $TMP/remote/ and the
# stand-in exiting $1, and TMPDIR an empty $TMP/tmpdir. Leaves stdout and stderr in $TMP.
run_bootstrap() {
    printf '%s\n' "$1" > "$MARKETPLACE_DIR/exit-code"
    rm -rf "$TMP/tmpdir" && mkdir "$TMP/tmpdir"
    (cd / && TMPDIR="$TMP/tmpdir" GIT_CONFIG_COUNT=1 \
        GIT_CONFIG_KEY_0="url.file://$TMP/remote/.insteadOf" \
        GIT_CONFIG_VALUE_0="https://github.com/" \
        bash "$CHECKOUT/.claude/install-plugins.sh" > "$TMP/stdout" 2> "$TMP/stderr")
}

write_marketplace "$PINNED_SHA"
if run_bootstrap 0; then
    pass "it exits 0 when the fetched script does"
else
    fail "it should exit 0 when the fetched script does; stderr: $(cat "$TMP/stderr")"
fi
if [[ "$(cat "$TMP/stdout")" == "pinned install-plugins.sh|1|$MARKETPLACE_DIR" ]]; then
    pass "it runs the script at the pinned commit, not the tip, with the marketplace directory as its one argument"
else
    fail "it should run the pinned commit's script with the marketplace directory, got: $(cat "$TMP/stdout")"
fi
if [[ -z "$(ls -A "$TMP/tmpdir")" ]]; then
    pass "it removes its temporary repository"
else
    fail "it should remove its temporary repository, left: $(ls -A "$TMP/tmpdir")"
fi
if run_bootstrap 4; then
    fail "it should exit with the fetched script's status, 4, but exited 0"
else
    rc=$?
    if [[ "$rc" -eq 4 ]]; then
        pass "it exits with the fetched script's status"
    else
        fail "it should exit with the fetched script's status, 4, not $rc"
    fi
fi
write_marketplace 0000000000000000000000000000000000000000
if run_bootstrap 0; then
    fail "a pin the remote does not have should fail the run"
elif [[ -s "$TMP/stdout" ]]; then
    fail "a pin the remote does not have should run no script, got: $(cat "$TMP/stdout")"
else
    pass "a pin the remote does not have fails the run without running a script"
fi

echo ""
echo "=== (b) the session-start hook runs install-plugins.sh only in a cloud session, and reports its failure ==="
# A copy of the hook in its own .claude/hooks/, beside a stand-in install-plugins.sh
# that records each run and exits with the code in its directory's exit-code file.
CASE_B="$TMP/b"
mkdir -p "$CASE_B/.claude/hooks"
cp "$HOOK" "$CASE_B/.claude/hooks/session-start.sh"
cat > "$CASE_B/.claude/install-plugins.sh" << EOF
#!/usr/bin/env bash
echo ran >> "$CASE_B/runs"
echo "[install-plugins] stand-in"
exit "\$(cat "$CASE_B/exit-code")"
EOF
chmod +x "$CASE_B/.claude/install-plugins.sh"
# Runs the copy of the hook from /, with CLAUDE_CODE_REMOTE unset, the stand-in
# exiting $1, and the rest of the arguments as variables to set.
run_hook() {
    rm -f "$CASE_B/runs"
    printf '%s\n' "$1" > "$CASE_B/exit-code"
    shift
    (cd / && env -u CLAUDE_CODE_REMOTE "$@" bash "$CASE_B/.claude/hooks/session-start.sh" \
        > "$CASE_B/stdout" 2> "$CASE_B/stderr")
}
for remote in "" "CLAUDE_CODE_REMOTE=false"; do
    if run_hook 0 $remote && [[ ! -e "$CASE_B/runs" && ! -s "$CASE_B/stdout" ]]; then
        pass "with ${remote:-CLAUDE_CODE_REMOTE unset}, the hook exits 0 without running the script"
    else
        fail "with ${remote:-CLAUDE_CODE_REMOTE unset}, the hook should exit 0 without running the script; stdout: $(cat "$CASE_B/stdout")"
    fi
done
if run_hook 0 CLAUDE_CODE_REMOTE=true && [[ "$(cat "$CASE_B/runs" 2> /dev/null)" == ran ]] \
        && [[ "$(cat "$CASE_B/stdout")" == "[install-plugins] stand-in" ]]; then
    pass "with CLAUDE_CODE_REMOTE=true, the hook runs the script once and passes on its stdout"
else
    fail "with CLAUDE_CODE_REMOTE=true, the hook should run the script once and pass on its stdout, got: $(cat "$CASE_B/stdout")"
fi
if run_hook 3 CLAUDE_CODE_REMOTE=true \
        && grep -Fq "[session-start] warning: installing the plugins failed (exit 3)" "$CASE_B/stdout"; then
    pass "a failing script is reported on stdout with its exit code, and the hook exits 0"
else
    fail "a failing script should be reported on stdout with its exit code, the hook exiting 0, got: $(cat "$CASE_B/stdout")"
fi
if [[ -x "$HOOK" && -x "$BOOTSTRAP" ]]; then
    pass "the hook and install-plugins.sh are executable"
else
    fail "the hook and install-plugins.sh should be executable, since each is run by its path"
fi
if python3 - "$REPO_ROOT/.claude/settings.json" << 'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    hooks = json.load(handle)["hooks"]["SessionStart"]
commands = [hook.get("command") for group in hooks for hook in group.get("hooks", [])]
sys.exit(0 if commands == ['"$CLAUDE_PROJECT_DIR"/.claude/hooks/session-start.sh'] else 1)
PY
then
    pass ".claude/settings.json runs the hook as its one SessionStart hook"
else
    fail ".claude/settings.json should run \"\$CLAUDE_PROJECT_DIR\"/.claude/hooks/session-start.sh, quoted for a path with a space, as its one SessionStart hook"
fi

# Summary
echo ""
echo "test_session_start.sh: $PASS passed, $FAIL failed"
[[ "$FAIL" -eq 0 ]] && exit 0
exit 1

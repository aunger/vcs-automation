#!/usr/bin/env bash
# .claude/install-plugins.sh: install the Claude Code plugins .claude/vcs-automation-tools
# pins, or move them to its pin, with aunger/dot-and-tilde's .claude/install-plugins.sh
# fetched at that pin, so this repository keeps no copy of it. These are the lines in
# dot-and-tilde's plugins/orchestrate/README.md, "Installing from a `SessionStart`
# hook", with the marketplace found beside this file rather than through
# CLAUDE_PROJECT_DIR, so a person can run it from anywhere; the hook reports a
# failure instead.
#
# The session-start hook runs it in cloud sessions; anyone can run it again. The
# comment at the top of dot-and-tilde's script says what it does and prints: one
# line on stdout, and the claude commands' own output on stderr.
#
# Exit status: the fetched script's, or the first failing step's before it runs.

set -uo pipefail

marketplace_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/vcs-automation-tools"
script=$(
    tmp=$(mktemp -d) && trap 'rm -rf "$tmp"' EXIT &&
    read -r url sha < <(python3 -c 'import json, sys; s = json.load(open(sys.argv[1]))["plugins"][0]["source"]; print(s["url"], s["sha"])' "$marketplace_dir/.claude-plugin/marketplace.json") &&
    git init -q --bare "$tmp" &&
    timeout 120 git --git-dir "$tmp" fetch -q --depth 1 "https://github.com/$url" "$sha" &&
    git --git-dir "$tmp" show FETCH_HEAD:.claude/install-plugins.sh
) &&
bash -c "$script" install-plugins.sh "$marketplace_dir"

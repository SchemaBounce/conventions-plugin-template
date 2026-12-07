#!/bin/sh
# Adapter for Claude Code and Codex (they share plugins/conventions/hooks/hooks.json).
# usage: claude-codex.sh <SessionStart|PreToolUse> <body script, relative to the plugin root or absolute>
#
# Reads the tool's hook JSON on stdin (fields used: cwd, tool_input.command),
# builds {"event","command","cwd"}, pipes it to the body and passes the body's
# exit code through (2 blocks, 0 allows). The body's stdout is passed through;
# for SessionStart both tools add it to the model's context.
# Stdin fields: https://learn.chatgpt.com/docs/hooks (Codex) and
# https://code.claude.com/docs/en/hooks (Claude Code).
#
# Failure: on PreToolUse the adapter blocks (exit 2, one stderr line) when stdin
# is not a JSON object, tool_input.command is present but not a string,
# python3 is missing, the body is missing or not executable, or the body exits
# with anything but 0 or 2, because both tools treat every other failure as
# "allow". On SessionStart it stays quiet and exits 0.
EVENT=$1
BODY=$2

fail() {
  if [ "$EVENT" = "PreToolUse" ]; then
    echo "conventions hook: $1; blocking the command" >&2
    exit 2
  fi
  exit 0
}

case "$BODY" in
  /*) ;;
  *) BODY="$(cd "$(dirname "$0")/../.." && pwd)/$BODY" ;;
esac
command -v python3 >/dev/null 2>&1 || fail "python3 is not installed"
[ -f "$BODY" ] && [ -x "$BODY" ] || fail "hook body $BODY is missing or not executable"
INPUT=$(cat)
NEUTRAL=$(printf '%s' "$INPUT" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(3)
if not isinstance(d, dict):
    sys.exit(3)
ti = d.get("tool_input")
cmd = ti.get("command", "") if isinstance(ti, dict) else ""
if not isinstance(cmd, str):
    sys.exit(3)
print(json.dumps({"event": sys.argv[1], "command": cmd, "cwd": str(d.get("cwd", ""))}))
' "$EVENT") || fail "hook input is not a JSON object with a text command"
printf '%s\n' "$NEUTRAL" | "$BODY"
RC=$?
case "$RC" in
  0|2) exit "$RC" ;;
  *) fail "hook body exited with status $RC" ;;
esac

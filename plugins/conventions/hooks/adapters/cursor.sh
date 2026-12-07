#!/bin/sh
# Adapter for Cursor. Cursor runs plugin hooks from the plugin install directory.
# usage: cursor.sh <SessionStart|PreToolUse> <body script, relative to the plugin root or absolute>
#
# beforeShellExecution stdin carries command and cwd. sessionStart stdin has no
# cwd; the common field workspace_roots (first entry) is used, else $PWD.
# https://docs.grok.com/build/agents-window/hooks
# SessionStart: the body's stdout goes back as {"additional_context": ...}.
# PreToolUse: exit 2 blocks (body stderr is passed through); exit 0 prints
# {"permission": "allow"} because Cursor treats a permission hook's invalid
# output as a block.
#
# Failure: on PreToolUse the adapter blocks with exit 2 and one stderr line (the
# documented block, equal to permission deny) when stdin is not a JSON object,
# python3 is missing, or the body is missing or not executable. On SessionStart
# it stays quiet and exits 0.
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
import json, os, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(3)
if not isinstance(d, dict):
    sys.exit(3)
cmd = d.get("command", "")
roots = d.get("workspace_roots")
root = roots[0] if isinstance(roots, list) and roots and isinstance(roots[0], str) else ""
print(json.dumps({"event": sys.argv[1], "command": cmd if isinstance(cmd, str) else "", "cwd": str(d.get("cwd") or root or os.getcwd())}))
' "$EVENT") || fail "hook input is not a JSON object"
OUT=$(printf '%s\n' "$NEUTRAL" | "$BODY")
RC=$?
if [ "$RC" -ne 0 ]; then
  exit "$RC"
fi
if [ "$EVENT" = "SessionStart" ]; then
  printf '%s' "$OUT" | python3 -c 'import json, sys; print(json.dumps({"additional_context": sys.stdin.read()}))'
else
  printf '{"permission": "allow"}\n'
fi
exit 0

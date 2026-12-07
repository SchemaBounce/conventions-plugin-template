#!/usr/bin/env bash
# Example SessionStart hook: print the conventions core. Always exits 0.
# Reads one JSON object {"event","command","cwd"} on stdin (unused here).
CORE="$(cd "$(dirname "$0")/.." && pwd)/core.md"
if [ -f "$CORE" ]; then
  cat "$CORE"
else
  echo "conventions: core.md is missing from the plugin"
fi
exit 0

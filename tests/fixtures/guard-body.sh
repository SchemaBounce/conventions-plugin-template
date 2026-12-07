#!/bin/sh
# Test body for the hook adapters. Reads {"event","command","cwd"}; for
# PreToolUse it exits 2 when the command contains "rm -rf /", else 0.
# For SessionStart it prints a line that echoes the event and cwd.
INPUT=$(cat)
python3 -c '
import json, sys
d = json.loads(sys.argv[1])
if d["event"] == "SessionStart":
    print("session cwd=" + d["cwd"])
    sys.exit(0)
if "rm -rf /" in d["command"]:
    sys.stderr.write("blocked: " + d["command"] + "\n")
    sys.exit(2)
' "$INPUT"

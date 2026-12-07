#!/usr/bin/env bash
# Checks the conventions plugin. Run from anywhere; CHECK_ROOT overrides the
# repository root (the tests use it). CHECK_SKIP_CLAUDE=1 skips the
# `claude plugin validate` step.
# Needs bash (pipefail): run it as `bash scripts/check.sh`. Under sh or dash it
# re-runs itself with bash instead of failing on `set -o pipefail`.
[ -n "${BASH_VERSION:-}" ] || exec bash "$0" "$@"
set -euo pipefail

ROOT="${CHECK_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
PLUGIN="$ROOT/plugins/conventions"
LIMIT=9000
errors=0

err() { echo "check: $*" >&2; errors=$((errors + 1)); }

# 1. core.md stays under the SessionStart output cap (10,000 characters; we
#    keep 1,000 of headroom). Counts characters, not bytes.
CORE="$PLUGIN/core.md"
if [ -f "$CORE" ]; then
  count="$(python3 -c 'import sys; print(len(open(sys.argv[1], encoding="utf-8").read()))' "$CORE")"
  if [ "$count" -gt "$LIMIT" ]; then
    echo "check: warning: $CORE has $count characters, over the advised $LIMIT; nothing failed" >&2
  fi
else
  err "$CORE is missing"
fi

# 2. every skill has name and description in its frontmatter
if [ -d "$PLUGIN/skills" ]; then
  while IFS= read -r skill; do
    front="$(awk 'NR==1 && $0!="---" {exit} NR>1 && $0=="---" {exit} NR>1 {print}' "$skill")"
    for key in name description; do
      if ! grep -Eq "^$key:[[:space:]]*[^[:space:]]" <<<"$front"; then
        err "$skill has no '$key' in its frontmatter"
      fi
    done
  done < <(find "$PLUGIN/skills" -name SKILL.md | sort)
fi

# 3. markdown links to local files must resolve and stay inside the plugin
#    (an installed plugin is copied alone, without the rest of the repository)
while IFS= read -r md; do
  dir="$(dirname "$md")"
  while IFS= read -r target; do
    target="${target%%#*}"
    [ -z "$target" ] && continue
    case "$target" in
      http://*|https://*|mailto:*|/*) continue ;;
    esac
    if [ ! -e "$dir/$target" ]; then
      err "$md links to $target, which does not exist"
    elif ! python3 -c 'import os, sys
plugin = os.path.realpath(sys.argv[1])
path = os.path.realpath(os.path.join(sys.argv[2], sys.argv[3]))
sys.exit(0 if path == plugin or path.startswith(plugin + os.sep) else 1)' "$PLUGIN" "$dir" "$target"; then
      err "$md links to $target, which is outside the plugin and will not exist once installed"
    fi
  done < <(grep -oE '\]\([^)[:space:]]+\)' "$md" | sed -E 's/^\]\((.*)\)$/\1/' || true)
done < <(find "$PLUGIN" -name '*.md' | sort)

# 4. the plugin validates under Claude Code
if [ "${CHECK_SKIP_CLAUDE:-}" = 1 ]; then
  echo "check: skipping claude plugin validate (CHECK_SKIP_CLAUDE=1)"
elif command -v claude >/dev/null 2>&1; then
  claude plugin validate "$PLUGIN" >/dev/null 2>&1 || {
    err "claude plugin validate failed for $PLUGIN"
    claude plugin validate "$PLUGIN" >&2 || true
  }
else
  echo "check: claude is not on PATH, skipping claude plugin validate"
fi

# 5. the generator's own source check (frontmatter, limits, hooks). It runs from
#    this checkout's scripts/, against the same root the other steps check.
SELF="$(cd "$(dirname "$0")/.." && pwd)"
if [ -f "$ROOT/plugins/conventions/hooks.map.json" ]; then
  python3 "$SELF/scripts/conventions.py" check >/dev/null 2>"${TMPDIR:-/tmp}/check-conv.$$" \
    || { err "scripts/conventions.py check failed:"; cat "${TMPDIR:-/tmp}/check-conv.$$" >&2; }
  rm -f "${TMPDIR:-/tmp}/check-conv.$$"
fi

if [ "$errors" -gt 0 ]; then
  echo "check: $errors problem(s)" >&2
  exit 1
fi
echo "check: ok"

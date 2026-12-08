#!/usr/bin/env python3
"""Verify a repository against its .conventions.lock. Standard library only, no network.

This one file does two jobs. scripts/conventions.py imports it as conv.consumer_check, and
`sync` copies it into each consuming repository as .conventions/check.py, so a repository
can verify itself without the generator. It must not import anything from scripts/conv.

  python3 .conventions/check.py            compare the working tree to the lock
  python3 .conventions/check.py --staged   compare the index (git show :<path>) to the lock,
                                           but only when the commit stages a conventions file

Exit 1 prints one line per problem, each naming the file and saying to run sync.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

LOCK = ".conventions.lock"
CONFIG = ".conventions.json"
SELF = ".conventions/check.py"
BLOCK_FILES = ("AGENTS.md", "CLAUDE.md")
# File -> the key paths the generator merges into it. The file's hash covers only these values.
MERGED_KEYS = {".gemini/settings.json": [["context", "fileName"]]}
BEGIN_RE = re.compile(rb"^<!-- conventions:begin( .*)? -->\r?$")
END_RE = re.compile(rb"^<!-- conventions:end -->\r?$")
FIX = "run sync (python3 scripts/conventions.py sync --repo <this repo>) from the conventions checkout"


def block_body_hash_bytes(data):
    """sha256 of the CR-stripped block body, or None when there is not exactly one block."""
    lines = data.splitlines(keepends=True)
    b = [i for i, l in enumerate(lines) if BEGIN_RE.match(l.rstrip(b"\n"))]
    e = [i for i, l in enumerate(lines) if END_RE.match(l.rstrip(b"\n"))]
    if len(b) != 1 or len(e) != 1 or b[0] > e[0]:
        return None
    body = b"".join(lines[b[0] + 1: e[0]]).decode("utf-8", "replace")
    return hashlib.sha256(body.replace("\r", "").encode("utf-8")).hexdigest()


def pick(obj, paths):
    """The values of obj at the given key paths, as a nested dict. Absent paths are left out."""
    out = {}
    for path in paths:
        src = obj
        for k in path:
            if not isinstance(src, dict) or k not in src:
                break
            src = src[k]
        else:
            dst = out
            for k in path[:-1]:
                dst = dst.setdefault(k, {})
            dst[path[-1]] = src
    return out


def merged_hash_bytes(data, paths):
    """sha256 of the canonical JSON of only the merged keys' values, or None when the file is not a JSON object."""
    try:
        obj = json.loads(data.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    return hashlib.sha256(json.dumps(pick(obj, paths), sort_keys=True).encode("utf-8")).hexdigest()


def file_hash(rel, data):
    """The lock hash of one file's bytes. None means the bytes cannot carry the generated content."""
    if rel in BLOCK_FILES:
        return block_body_hash_bytes(data)
    if rel in MERGED_KEYS:
        return merged_hash_bytes(data, MERGED_KEYS[rel])
    return hashlib.sha256(data).hexdigest()


def _read_working(repo, rel):
    p = Path(repo) / rel
    return p.read_bytes() if p.is_file() else None


# Variables that can point git at another repository, work tree, object store or index. Everything
# else stays: the hosted sandbox runner trusts the checkout only through GIT_CONFIG_COUNT/KEY_n/VALUE_n
# (safe.directory), so a deny-list keeps new config-style variables working.
_REDIRECTING_GIT_VARS = frozenset({
    "GIT_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_PREFIX", "GIT_INDEX_VERSION", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE", "GIT_REPLACE_REF_BASE",
    "GIT_NO_REPLACE_OBJECTS", "GIT_QUARANTINE_PATH",
})


def _git_env():
    """The caller's environment minus the variables that redirect git. GIT_INDEX_FILE stays: a commit
    by path runs hooks against a temporary index. GIT_CONFIG_* stay: they carry safe.directory trust."""
    return {k: v for k, v in os.environ.items() if k not in _REDIRECTING_GIT_VARS}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=_git_env())


def _read_staged(repo, rel):
    r = _git(repo, "show", f":./{rel}")
    return r.stdout if r.returncode == 0 else None


def _lock_files(data):
    try:
        files = json.loads(data.decode("utf-8"))["files"]
        return set(files) if isinstance(files, dict) else set()
    except (ValueError, KeyError, TypeError, AttributeError):
        return set()


def relevant_staged(repo):
    """True when the staged change touches the lock, this script, the config, or any path the
    lock of the index or of HEAD lists. Anything else cannot change what the check verifies."""
    r = _git(repo, "diff", "--cached", "--name-only", "--no-renames", "--relative")
    if r.returncode != 0:
        return True  # cannot tell, so run the full check
    staged = set(r.stdout.decode("utf-8", "replace").splitlines())
    if staged & {LOCK, SELF, CONFIG}:
        return True
    locked = set()
    for data in (_read_staged(repo, LOCK), _git(repo, "show", f"HEAD:./{LOCK}").stdout):
        locked |= _lock_files(data or b"")
    return bool(staged & locked)


def read_lock(repo, staged=False):
    """Return (lock dict, None) or (None, problem)."""
    data = (_read_staged if staged else _read_working)(repo, LOCK)
    where = "the index" if staged else "the repository"
    if data is None:
        return None, f"{LOCK}: not found in {where}; {FIX}"
    try:
        lock = json.loads(data.decode("utf-8"))
        files = lock["files"]
        if not isinstance(files, dict) or not all(isinstance(v, str) for v in files.values()):
            raise ValueError("files must map paths to hashes")
    except (ValueError, KeyError, TypeError) as e:
        return None, f"{LOCK}: unreadable ({e}); {FIX}"
    return lock, None


def check_repo(repo, staged=False):
    """Compare every locked file with the lock. Returns one line per problem."""
    lock, problem = read_lock(repo, staged)
    if problem:
        return [problem]
    read = _read_staged if staged else _read_working
    errors = []
    for rel, want in sorted(lock["files"].items()):
        data = read(repo, rel)
        if data is None:
            errors.append(f"{rel}: is missing" + (" from the index" if staged else "") + f"; {FIX}")
            continue
        got = file_hash(rel, data)
        if got is None:
            what = "has no single conventions block" if rel in BLOCK_FILES else "no longer holds the generated keys"
            errors.append(f"{rel}: {what}; {FIX}")
        elif got != want:
            errors.append(f"{rel}: was edited by hand (hash {got[:12]}, lock says {want[:12]}); {FIX}")
    return errors


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if any(a not in ("--staged",) for a in args):
        print("usage: check.py [--staged]", file=sys.stderr)
        return 2
    repo = Path(__file__).resolve().parent.parent
    if "--staged" in args and not relevant_staged(repo):
        return 0
    errors = check_repo(repo, staged="--staged" in args)
    for e in errors:
        print(e, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

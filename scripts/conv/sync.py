"""Write the planned files into a consuming repository, record them in .conventions.lock.

sync(repo, to, from_path) plans first, validates and stages everything in memory or a temp
directory, and only then writes. A bad ref, a bad source or a refused file leaves the
repository and its lock as they were. Only files listed in the old lock are ever replaced or
deleted; a planned file that exists and is not in the lock stops the run.
"""
import contextlib
import json
import os
import subprocess
import tempfile
import warnings
from pathlib import Path

from . import consumer_check
from .agents_block import COMMIT_RE, SizeWarning, _atomic_write, write_block
from .consumer_check import BLOCK_FILES, BEGIN_RE, END_RE, MERGED_KEYS, SELF, file_hash, pick
from .emit_repo import merge_json, plan_repo_files
from .lock import LOCK, dump_lock, read_lock
from .source import load_source, validate
from .source import warnings as source_warnings

CONFIG = ".conventions.json"
JOURNAL = ".conventions/sync-journal.json"
FETCH_TIMEOUT = 60
LOCAL_COMMIT = "0000000"  # marker commit when the source is not a git checkout (the lock says "local")


class SyncError(Exception):
    """A plain-language failure. Nothing was written."""


def load_config(repo):
    path = repo / CONFIG
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SyncError(f"{CONFIG} not found in {repo}; create it with source, ref, tools and claude")
    except ValueError as e:
        raise SyncError(f"{CONFIG} is not valid JSON: {e}")
    if not isinstance(config, dict):
        raise SyncError(f"{CONFIG} must be a JSON object")
    for k in ("source", "ref", "tools"):
        if k not in config:
            raise SyncError(f"{CONFIG} needs '{k}'")
    return config


# Variables that can point git at another repository, work tree, object store or index. Everything
# else stays: the hosted sandbox runner trusts the checkout only through GIT_CONFIG_COUNT/KEY_n/VALUE_n
# (safe.directory), so a deny-list keeps new config-style variables working.
_REDIRECTING_GIT_VARS = frozenset({
    "GIT_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_PREFIX", "GIT_INDEX_FILE", "GIT_INDEX_VERSION", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE",
    "GIT_REPLACE_REF_BASE", "GIT_NO_REPLACE_OBJECTS", "GIT_QUARANTINE_PATH",
})


def _clean_git_env():
    """The caller's environment minus the variables that redirect git (a hook or a private-index
    commit must not point our calls at another repository's index or object store). GIT_CONFIG_*
    stay, because they carry safe.directory trust in hosted sandboxes. GIT_TERMINAL_PROMPT is set
    to keep git from asking questions."""
    env = {k: v for k, v in os.environ.items() if k not in _REDIRECTING_GIT_VARS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(args, cwd, timeout=None):
    env = _clean_git_env()
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout, env=env)


def _head(path):
    """HEAD of path when path is itself the top of a git repo, else "local" (never an enclosing repo's)."""
    try:
        top = _git(["rev-parse", "--show-toplevel"], path, timeout=FETCH_TIMEOUT)
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != Path(path).resolve():
            return "local"
        r = _git(["rev-parse", "HEAD"], path, timeout=FETCH_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return "local"
    out = r.stdout.strip()
    return out if r.returncode == 0 and COMMIT_RE.match(out) else "local"


def source_url(source):
    if "://" in source or source.startswith("git@") or Path(source).exists():
        return str(Path(source).resolve()) if Path(source).exists() else source
    return f"https://github.com/{source}.git"


@contextlib.contextmanager
def source_tree(config, to, from_path):
    """Yield (source root, commit for the lock)."""
    if to and from_path:
        raise SyncError("use --to or --from, not both")
    if from_path:
        root = Path(from_path).resolve()
        if not root.is_dir():
            raise SyncError(f"--from {from_path} is not a directory")
        yield root, _head(root)
        return
    if not to:
        root = Path(__file__).resolve().parent.parent.parent
        yield root, _head(root)
        return
    url = source_url(config["source"])
    with tempfile.TemporaryDirectory(prefix="conventions-fetch-") as d:
        try:
            for cmd in (["init", "-q"],
                        ["-c", "protocol.version=2", "fetch", "-q", "--depth", "1", url, to],
                        ["checkout", "-q", "--detach", "FETCH_HEAD"]):
                r = _git(cmd, d, timeout=FETCH_TIMEOUT)
                if r.returncode != 0:
                    why = (r.stderr.strip().splitlines() or ["git failed"])[-1]
                    raise SyncError(f"could not fetch '{to}' from {url}: {why}. "
                                    "Nothing was changed; check the ref and your network, then retry.")
        except subprocess.TimeoutExpired:
            raise SyncError(f"fetching '{to}' from {url} took over {FETCH_TIMEOUT} seconds. Nothing was changed.")
        except OSError as e:
            raise SyncError(f"could not run git to fetch '{to}': {e}. Nothing was changed.")
        yield Path(d), _head(Path(d))


def checker_bytes():
    """consumer_check.py with the generated-file header after the shebang."""
    text = Path(consumer_check.__file__).read_text(encoding="utf-8")
    first, rest = text.split("\n", 1)
    header = "# Generated by conventions.py. Do not edit; run scripts/conventions.py sync."
    return f"{first}\n{header}\n{rest}".encode("utf-8")


def _safe(repo, rel, where=LOCK):
    """Refuse a path that is absolute, climbs out, sits under .git, resolves outside repo or is a symlink."""
    p = Path(rel)
    root = repo.resolve()
    bad = p.is_absolute() or ".." in p.parts or not rel or ".git" in p.parts
    if not bad:
        try:
            (repo / rel).parent.resolve().relative_to(root)
        except ValueError:
            bad = True
    if bad:
        raise SyncError(f"{where} names an unsafe path ({rel}); sync will not touch it. Fix or delete that entry.")
    if (repo / rel).is_symlink():
        raise SyncError(f"{rel} is a symlink; sync will not replace it. Replace it with a regular file or "
                        "remove it, then run sync again.")


def remove_block(data):
    """data without its conventions block (and the one blank line sync put before it), or None."""
    lines = data.splitlines(keepends=True)
    b = [i for i, l in enumerate(lines) if BEGIN_RE.match(l.rstrip(b"\n"))]
    e = [i for i, l in enumerate(lines) if END_RE.match(l.rstrip(b"\n"))]
    if len(b) != 1 or len(e) != 1 or b[0] > e[0]:
        return None
    start = b[0]
    if start > 0 and not lines[start - 1].strip() and e[0] == len(lines) - 1:
        start -= 1
    return b"".join(lines[:start] + lines[e[0] + 1:])


def _leaves(patch, prefix=()):
    for k, v in patch.items():
        if isinstance(v, dict):
            yield from _leaves(v, prefix + (k,))
        else:
            yield list(prefix + (k,))


def _drop_paths(obj, paths):
    for path in paths:
        chain = [obj]
        for k in path[:-1]:
            if not isinstance(chain[-1], dict) or k not in chain[-1]:
                break
            chain.append(chain[-1][k])
        else:
            if isinstance(chain[-1], dict):
                chain[-1].pop(path[-1], None)
            for i in range(len(chain) - 1, 0, -1):
                if chain[i] == {}:
                    chain[i - 1].pop(path[i - 1], None)
    return obj


def _json_bytes(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _read(path):
    return path.read_bytes() if path.is_file() else None


def _prune(repo, rel):
    d = (repo / rel).parent
    while d != repo and d.is_dir() and not any(d.iterdir()):
        d.rmdir()
        d = d.parent


def sync(repo, to=None, from_path=None):
    """Bring repo in step with the source. Returns the plan's notices."""
    repo = Path(repo).resolve()
    config = load_config(repo)
    ref = to or config["ref"]
    cfg = dict(config, ref=ref)
    lock_path = repo / LOCK
    old_files = {}
    if lock_path.exists():
        old, problem = read_lock(repo)
        if problem:
            raise SyncError(problem)
        old_files = old["files"]
    for rel in old_files:
        _safe(repo, rel)
    owned = dict(old_files)
    journal = repo / JOURNAL
    if journal.exists():
        try:
            jl = json.loads(journal.read_text(encoding="utf-8"))
            if not isinstance(jl, dict) or not all(isinstance(v, str) for v in jl.values()):
                raise ValueError("not a map of hashes")
        except ValueError as e:
            raise SyncError(f"{JOURNAL} is unreadable ({e}); delete it and run sync again")
        for rel, h in jl.items():
            _safe(repo, rel, JOURNAL)
            data = _read(repo / rel)
            if rel not in owned and data is not None and file_hash(rel, data) == h:
                owned[rel] = h  # an earlier sync wrote this file and stopped before the lock

    with source_tree(config, to, from_path) as (root, commit):
        try:
            source = load_source(root)
            errors = validate(source)
        except (OSError, ValueError, KeyError) as e:
            raise SyncError(f"the source at {config['source']}@{ref} cannot be read: {e}")
        if errors:
            raise SyncError("the source fails its own check; nothing was changed:\n  " + "\n  ".join(errors))
        for w in source_warnings(source):
            warnings.warn(w, SizeWarning, stacklevel=2)
        try:
            plan = plan_repo_files(source, cfg, commit if COMMIT_RE.match(commit) else LOCAL_COMMIT, repo)
        except ValueError as e:
            raise SyncError(str(e))
        plan.files[SELF] = checker_bytes()
        for rel in sorted(set(plan.files) | set(plan.blocks) | set(plan.merges)):
            _safe(repo, rel, "the plan")
        writes, deletes = _stage(repo, plan, owned)

    new_files = {}
    for rel in sorted(set(plan.files) | set(plan.blocks) | set(plan.merges)):
        data = writes[rel] if rel in writes else _read(repo / rel)
        new_files[rel] = file_hash(rel, data)
    todo = {rel: data for rel, data in writes.items()
            if not ((repo / rel).is_file() and (repo / rel).read_bytes() == data)}
    if todo:  # record what is about to be written, so a stopped run can be finished by the next one
        (repo / JOURNAL).parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(repo / JOURNAL, (json.dumps({r: file_hash(r, d) for r, d in sorted(todo.items())},
                                                  indent=2, sort_keys=True) + "\n").encode("utf-8"))
    for rel, data in todo.items():
        p = repo / rel
        if p.is_file() and p.read_bytes() == data:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(p, data)
    for rel in sorted(deletes):
        (repo / rel).unlink(missing_ok=True)
        _prune(repo, rel)
    lock_text = dump_lock(config["source"], ref, commit, new_files).encode("utf-8")
    if _read(lock_path) != lock_text:
        _atomic_write(lock_path, lock_text)
    if ref != config["ref"]:
        _atomic_write(repo / CONFIG, _json_bytes(cfg))
    journal.unlink(missing_ok=True)
    _prune(repo, JOURNAL)
    return plan.notices


def _guard(repo, rel, owned, new):
    """A locked file is replaced or deleted only while it still has the hash the lock gave it."""
    cur = _read(repo / rel)
    if cur is None or rel not in owned or cur == new:
        return
    got = file_hash(rel, cur)
    if got is not None and got != owned[rel]:
        raise SyncError(f"{rel} was edited by hand since the last sync, so sync will not overwrite or delete it. "
                        "Revert your edit or remove the file, then run sync again.")


def _blocked_path(obj, leaf):
    """True when an object on the way to leaf exists but is not an object."""
    for k in leaf[:-1]:
        if not isinstance(obj, dict) or k not in obj:
            return False
        obj = obj[k]
        if not isinstance(obj, dict):
            return True
    return False


def _stage(repo, plan, old_files):
    """Compute every byte to write and every file to delete, refusing before anything changes."""
    writes, deletes = {}, set()
    for rel, data in plan.files.items():
        if (repo / rel).exists() and rel not in old_files:
            raise SyncError(f"{rel} already exists and is not in {LOCK}; sync will not overwrite it. "
                            "Move or delete it, then run sync again.")
        _guard(repo, rel, old_files, data)
        writes[rel] = data
    with tempfile.TemporaryDirectory(prefix="conventions-stage-") as d:
        for rel, block in plan.blocks.items():
            stage = Path(d) / rel
            current = _read(repo / rel)
            if current is not None:
                stage.write_bytes(current)
            try:
                write_block(stage, block)
            except ValueError as e:
                raise SyncError(str(e))
            writes[rel] = stage.read_bytes()
            _guard(repo, rel, old_files, writes[rel])
    for rel, patch in plan.merges.items():
        current = _read(repo / rel)
        try:
            obj = json.loads(current.decode("utf-8")) if current is not None else {}
        except ValueError:
            raise SyncError(f"{rel} is not valid JSON; fix it, then run sync again")
        if rel not in old_files:
            for leaf in _leaves(patch):
                have, want = pick(obj, [leaf]), pick(patch, [leaf])
                if _blocked_path(obj, leaf) or (have and have != want):
                    raise SyncError(f"{rel} already sets {'.'.join(leaf)} to its own value and is not in {LOCK}; "
                                    "sync will not overwrite it. Remove that key or set it to the generated value, then run sync again.")
        merged = merge_json(obj, patch)
        if current is None or merged != obj:
            writes[rel] = _json_bytes(merged)
            _guard(repo, rel, old_files, writes[rel])
    produced = set(plan.files) | set(plan.blocks) | set(plan.merges)
    for rel in sorted(set(old_files) - produced):
        current = _read(repo / rel)
        if current is None:
            continue
        _guard(repo, rel, old_files, None)
        if rel in BLOCK_FILES:
            rest = remove_block(current)
            if rest is None:
                continue
            if rest.strip():
                writes[rel] = rest
            else:
                deletes.add(rel)
        elif rel in MERGED_KEYS:
            try:
                obj = _drop_paths(json.loads(current.decode("utf-8")), MERGED_KEYS[rel])
            except ValueError:
                continue
            if obj:
                writes[rel] = _json_bytes(obj)
            else:
                deletes.add(rel)
        else:
            deletes.add(rel)
    return writes, deletes

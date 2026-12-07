#!/usr/bin/env python3
"""Generate coding-agent convention files from plugins/conventions/."""
import argparse
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from conv.source import load_source, validate, warnings as warnings_of  # noqa: E402


def _root():
    return Path(__file__).resolve().parent.parent


def cmd_check(args):
    if args.repo:
        from conv.lock import check_repo
        errors = check_repo(Path(args.repo).resolve(), staged=args.staged)
        agents_md = Path(args.repo).resolve() / "AGENTS.md"
        if agents_md.is_file() and not args.staged:
            from conv.agents_block import check_block
            check_block(agents_md)  # only for its size warning; check_repo reports every error
        for e in errors:
            print(e, file=sys.stderr)
        if not errors:
            print("ok")
        return 1 if errors else 0
    if args.staged:
        print("error: --staged needs --repo", file=sys.stderr)
        return 2
    source = load_source(_root())
    errors = validate(source)
    for w in warnings_of(source):
        print(f"warning: {w}", file=sys.stderr)
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    if not errors:
        print("ok")
    return 1 if errors else 0


def cmd_sync(args):
    from conv.sync import SyncError, sync
    try:
        notices = sync(Path(args.repo), to=args.to, from_path=args.from_path)
    except SyncError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for n in notices:
        print(f"notice: {n}")
    print("ok")
    return 0


def cmd_generate(args):
    from conv.emit_plugin import diff_plugin_files, write_plugin_files
    source = load_source(_root())
    errors = validate(source)
    for w in warnings_of(source):
        print(f"warning: {w}", file=sys.stderr)
    if errors:
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        return 1
    if args.check:
        bad = diff_plugin_files(_root(), source)
        for rel in bad:
            print(f"error: {rel} differs from what the source generates; run scripts/conventions.py generate", file=sys.stderr)
        if not bad:
            print("ok")
        return 1 if bad else 0
    for rel in write_plugin_files(_root(), source):
        print(f"wrote {rel}")
    print("ok")
    return 0


def _print_warning(message, category, filename, lineno, file=None, line=None):
    print(f"warning: {message}", file=sys.stderr)


def main(argv=None):
    from conv.agents_block import SizeWarning
    warnings.simplefilter("always", SizeWarning)
    warnings.showwarning = _print_warning
    p = argparse.ArgumentParser(prog="conventions.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--repo", help="verify this consuming repository against its lock (default: check the source)")
    c.add_argument("--staged", action="store_true", help="read the git index instead of the working tree")
    c.set_defaults(func=cmd_check)
    s = sub.add_parser("sync")
    s.add_argument("--repo", required=True, help="the consuming repository")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--to", help="fetch this ref of the configured source with git and sync to it")
    g.add_argument("--from", dest="from_path", help="load the source from this local path")
    s.set_defaults(func=cmd_sync)
    gen = sub.add_parser("generate", help="write the plugin and marketplace files of this repository")
    gen.add_argument("--check", action="store_true", help="write nothing; fail and name every file that differs")
    gen.set_defaults(func=cmd_generate)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

"""Source model for the conventions generator and its validation."""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .frontmatter import FrontmatterError, parse_frontmatter

CORE_MAX_CHARS = 9000
RULE_KEYS = {"description", "scope", "always"}
SKILL_KEYS = {"name", "description", "license", "compatibility", "metadata"}
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
HOOK_EVENTS = ("SessionStart", "PreToolUse")
PLACEHOLDER = r"\$\{env:[A-Za-z_][A-Za-z0-9_]*\}"
ENV_VALUE_RE = re.compile(rf"^{PLACEHOLDER}$")
HEADER_VALUE_RE = re.compile(rf"^([A-Za-z]+ )?{PLACEHOLDER}$")
SECRET_LIKE_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|://[^/\s:@]+:[^/\s@]+@|-----BEGIN [A-Z ]*PRIVATE KEY)"
)


@dataclass
class Skill:
    name: str
    description: str
    dir: Path
    frontmatter: dict


@dataclass
class Rule:
    id: str
    description: str
    scope: list
    always: bool
    body: str


@dataclass
class HookRef:
    script: Path
    matcher: object = None


@dataclass
class Source:
    root: Path
    core: str = ""
    skills: list = field(default_factory=list)
    rules: list = field(default_factory=list)
    hooks: dict = field(default_factory=dict)
    mcp: dict = field(default_factory=dict)
    plugin: dict = field(default_factory=dict)
    load_errors: list = field(default_factory=list)


def _read(path, errors, label):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        errors.append(f"{label}: cannot read as UTF-8 text ({e.__class__.__name__})")
        return None


def _read_json(path, errors):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:  # UnicodeDecodeError is a ValueError
        errors.append(f"{path.name}: {e}")
        return None


def load_source(root):
    root = Path(root)
    base = root / "plugins" / "conventions"
    src = Source(root=base)
    err = src.load_errors
    core = base / "core.md"
    if core.is_file():
        src.core = _read(core, err, "core.md") or ""
    else:
        err.append("core.md: missing")
    pj = base / ".claude-plugin" / "plugin.json"
    if pj.is_file():
        d = _read_json(pj, err)
        src.plugin = d if isinstance(d, dict) else {}
    else:
        err.append(".claude-plugin/plugin.json: missing")
    sdir = base / "skills"
    if sdir.is_dir():
        for d in sorted(p for p in sdir.iterdir() if p.is_dir()):
            f = d / "SKILL.md"
            if not f.is_file():
                err.append(f"skills/{d.name}: SKILL.md missing")
                continue
            txt = _read(f, err, f"skills/{d.name}/SKILL.md")
            if txt is None:
                continue
            try:
                fm, _ = parse_frontmatter(txt)
            except FrontmatterError as e:
                err.append(f"skills/{d.name}/SKILL.md: {e}")
                continue
            src.skills.append(Skill(str(fm.get("name", "")), str(fm.get("description", "")), d, fm))
    rdir = base / "rules"
    if rdir.is_dir():
        for f in sorted(rdir.glob("*.md")):
            txt = _read(f, err, f"rules/{f.name}")
            if txt is None:
                continue
            try:
                fm, body = parse_frontmatter(txt)
            except FrontmatterError as e:
                err.append(f"rules/{f.name}: {e}")
                continue
            for k in fm:
                if k not in RULE_KEYS:
                    err.append(f"rules/{f.name}: key '{k}' is not allowed (allowed: {', '.join(sorted(RULE_KEYS))})")
            scope = fm.get("scope", [])
            if not isinstance(scope, list):
                err.append(f"rules/{f.name}: scope must be a list of globs")
                scope = []
            always = fm.get("always", False)
            if not isinstance(always, bool):
                err.append(f"rules/{f.name}: always must be true or false")
                always = False
            src.rules.append(Rule(f.stem, str(fm.get("description", "")), [str(s) for s in scope], always, body))
    hm = base / "hooks.map.json"
    if hm.is_file():
        d = _read_json(hm, err)
        if isinstance(d, dict):
            for event, entries in d.items():
                if not isinstance(entries, list):
                    err.append(f"hooks.map.json: {event} must be a list")
                    continue
                refs = []
                for e in entries:
                    if not isinstance(e, dict) or not isinstance(e.get("script"), str):
                        err.append(f"hooks.map.json: {event} entries need a string 'script'")
                        continue
                    m = e.get("matcher")
                    if m is not None and not isinstance(m, str):
                        err.append(f"hooks.map.json: {event} matcher must be a string")
                        m = None
                    sp = e["script"]
                    if Path(sp).is_absolute() or not (base / sp).resolve().is_relative_to(base.resolve()):
                        err.append(f"hooks.map.json: script '{sp}' must stay inside plugins/conventions/")
                        continue
                    refs.append(HookRef(base / sp, m))
                src.hooks[event] = refs
        elif d is not None:
            err.append("hooks.map.json: must be an object")
    mj = base / "mcp.json"
    if mj.is_file():
        d = _read_json(mj, err)
        if isinstance(d, dict):
            src.mcp = d
        elif d is not None:
            err.append("mcp.json: must be an object")
    return src


def _check_mcp(node, path, errors, in_kind=None):
    if isinstance(node, dict):
        for k, v in node.items():
            kind = k if k in ("env", "headers") else in_kind
            if k in ("env", "headers") and isinstance(v, dict):
                rx = ENV_VALUE_RE if k == "env" else HEADER_VALUE_RE
                for hk, hv in v.items():
                    if not isinstance(hv, str) or not rx.match(hv):
                        errors.append(f"mcp.json: {path}.{k}.{hk} must be a ${{env:NAME}} placeholder, not a literal value")
                continue
            _check_mcp(v, f"{path}.{k}", errors, kind)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _check_mcp(v, f"{path}[{i}]", errors, in_kind)
    elif isinstance(node, str) and SECRET_LIKE_RE.search(node):
        errors.append(f"mcp.json: {path} looks like a literal secret")


CORE_WARN_TOKENS = 2500


def warnings(source):
    """Advice that does not fail `check`. Codex caps a hook's output near 2,500 tokens
    (https://learn.chatgpt.com/docs/hooks); tokens are estimated as characters / 3.5."""
    out = []
    if len(source.core) > CORE_MAX_CHARS:
        out.append(f"core.md is {len(source.core)} characters, over the advised {CORE_MAX_CHARS}; Claude Code "
                   "caps SessionStart output near 10,000 characters and previews the rest. Nothing failed.")
    est = int(len(source.core) / 3.5)
    if est > CORE_WARN_TOKENS:
        out.append(f"core.md is about {est} tokens (characters / 3.5); Codex caps SessionStart output near "
                   f"{CORE_WARN_TOKENS} tokens and previews the rest")
    return out


def validate(source):
    errors = list(source.load_errors)
    from .agents_block import intro, plugin_name
    pname = plugin_name(source)
    if len(pname) > 40 or not SKILL_NAME_RE.match(pname):
        errors.append(f"plugin.json: name '{pname}' becomes the skill prefix; use lowercase letters, digits and "
                      "hyphens, at most 40 chars")
    else:
        for other in re.findall(r"Skill tool \(`([a-z0-9-]*):<name>`\)", source.core):
            if other != pname:
                errors.append(f"core.md: skill pointer `{other}:<name>` does not match the plugin.json name "
                              f"'{pname}'; skill folders are named {pname}-<skill>: {intro(pname)!r}")
    for s in source.skills:
        loc = f"skills/{s.dir.name}"
        fm = s.frontmatter
        for link in sorted(q for q in s.dir.rglob("*") if q.is_symlink()):
            errors.append(f"{loc}: {link.relative_to(s.dir).as_posix()} is a symlink; skills must hold regular files only")
        for k in fm:
            if k not in SKILL_KEYS:
                errors.append(f"{loc}: key '{k}' is not allowed (allowed: {', '.join(sorted(SKILL_KEYS))})")
        if not s.name:
            errors.append(f"{loc}: name is required")
        else:
            if len(s.name) > 64 or not SKILL_NAME_RE.match(s.name):
                errors.append(f"{loc}: name '{s.name}' must be lowercase letters, digits and hyphens, at most 64 chars")
            if s.name != s.dir.name:
                errors.append(f"{loc}: name '{s.name}' must equal the directory name '{s.dir.name}'")
        if not isinstance(fm.get("description", ""), str) or not s.description:
            errors.append(f"{loc}: description is required")
        elif len(s.description) > 1024:
            errors.append(f"{loc}: description is {len(s.description)} chars, limit 1024")
        if "compatibility" in fm and len(str(fm["compatibility"])) > 500:
            errors.append(f"{loc}: compatibility is over 500 chars")
        md = fm.get("metadata")
        if md is not None and not (isinstance(md, dict) and all(isinstance(v, str) for v in md.values())):
            errors.append(f"{loc}: metadata must be a map of strings")
    for r in source.rules:
        if not r.description:
            errors.append(f"rules/{r.id}.md: description is required")
        if not r.always and not r.scope:
            errors.append(f"rules/{r.id}.md: needs always: true or a non-empty scope")
    for event, refs in source.hooks.items():
        if event not in HOOK_EVENTS:
            errors.append(f"hooks.map.json: event '{event}' is not supported (use SessionStart or PreToolUse)")
        for h in refs:
            if not h.script.is_file():
                errors.append(f"hooks.map.json: script '{h.script.name}' does not exist")
    _check_mcp(source.mcp, "$", errors)
    return errors

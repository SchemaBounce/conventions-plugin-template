"""Plan the plugin and marketplace files of the conventions repository itself.

plan_plugin_files(source) -> {relative POSIX path: bytes}. Pure: reads, never writes.
Each output has a status in scripts/conv/tools.json under the tool's "plugin" key;
anything not "verified" writes nothing. Doc URLs and caveats live in that file.

Hook bodies are the scripts in hooks.map.json. The tool-specific adapters in
plugins/conventions/hooks/adapters/ turn each tool's stdin into the neutral
{"event","command","cwd"} object before calling a body.
"""
import json

from .emit_repo import load_tools

AGENT_PLUGINS_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
PLUGIN_PATH = "./plugins/conventions"
DEFAULT_MATCHER = "Bash"


def _json(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def _verified(tools, tool, key):
    return tools.get(tool, {}).get("plugin", {}).get(key, {}).get("status") == "verified"


def _base(source):
    p = source.plugin
    return {"name": p.get("name") or "conventions",
            "version": p.get("version") or "0.0.0",
            "description": p.get("description") or ""}


def _marketplace_head(source):
    """Marketplace name and owner come from the Claude marketplace file that already exists."""
    repo = source.root.parent.parent
    f = repo / ".claude-plugin" / "marketplace.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    owner = d.get("owner") if isinstance(d.get("owner"), dict) else {}
    return (d.get("name") or "conventions"), {"name": owner.get("name") or "conventions"}


def _rel(source, ref):
    return ref.script.relative_to(source.root).as_posix()


def _command_hooks(source, build):
    """build(event, body_rel) -> handler dict. Returns {event: [(matcher, handler), ...]} in map order."""
    out = {}
    for event in ("SessionStart", "PreToolUse"):
        for ref in source.hooks.get(event, []):
            m = ref.matcher or (DEFAULT_MATCHER if event == "PreToolUse" else None)
            out.setdefault(event, []).append((m, build(event, _rel(source, ref))))
    return out


def _claude_codex_hooks(source):
    def build(event, body):
        return {"type": "command",
                "command": f'sh "${{CLAUDE_PLUGIN_ROOT}}/hooks/adapters/claude-codex.sh" {event} {_q(body)}'}
    hooks = {}
    for event, items in _command_hooks(source, build).items():
        for m, h in items:
            group = {"hooks": [h]}
            if m:
                group = {"matcher": m, "hooks": [h]}
            hooks.setdefault(event, []).append(group)
    return {"hooks": hooks}


def _cursor_hooks(source):
    def build(event, body):
        h = {"command": f"sh ./hooks/adapters/cursor.sh {event} {_q(body)}"}
        if event == "PreToolUse":
            h["failClosed"] = True
        return h
    names = {"SessionStart": "sessionStart", "PreToolUse": "beforeShellExecution"}
    hooks = {}
    for event, items in _command_hooks(source, build).items():
        hooks[names[event]] = [h for _, h in items]
    return {"version": 1, "hooks": hooks}


def plan_plugin_files(source, tools=None):
    tools = load_tools() if tools is None else tools
    base = _base(source)
    mp_name, owner = _marketplace_head(source)
    files = {}

    def put(path, obj):
        files[path] = _json(obj)

    if _verified(tools, "shared", "agent-plugins-manifest"):
        put("plugins/conventions/plugin.json", {"$schema": AGENT_PLUGINS_SCHEMA, **base})
    if _verified(tools, "codex", "marketplace"):
        put(".agents/plugins/marketplace.json", {
            "name": mp_name,
            "plugins": [{"name": base["name"],
                         "source": {"source": "local", "path": PLUGIN_PATH},
                         "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                         "category": "Productivity"}]})
    if _verified(tools, "cursor", "marketplace"):
        put(".cursor-plugin/marketplace.json", {
            "name": mp_name,
            "owner": owner,
            "plugins": [{"name": base["name"], "source": PLUGIN_PATH, "description": base["description"]}]})
    if _verified(tools, "cursor", "manifest"):
        manifest = dict(base)
        if _verified(tools, "cursor", "hooks") and _cursor_hooks(source)["hooks"]:
            manifest["hooks"] = "./hooks/cursor-hooks.json"
        put("plugins/conventions/.cursor-plugin/plugin.json", manifest)
    if _verified(tools, "cursor", "hooks"):
        h = _cursor_hooks(source)
        if h["hooks"]:
            put("plugins/conventions/hooks/cursor-hooks.json", h)
    if _verified(tools, "copilot", "marketplace"):
        put(".github/plugin/marketplace.json", {
            "name": mp_name,
            "plugins": [{"name": base["name"], "description": base["description"],
                         "version": base["version"], "source": PLUGIN_PATH}]})
    if _verified(tools, "gemini-cli", "extension"):
        put("gemini-extension.json", dict(base))
    if _verified(tools, "claude-code", "hooks"):
        h = _claude_codex_hooks(source)
        if h["hooks"]:
            put("plugins/conventions/hooks/hooks.json", h)
    return files


def stale_plugin_files(repo_root, plan, tools=None):
    """Generated output paths (any tools.json plugin output) that exist but are not in the plan."""
    tools = load_tools() if tools is None else tools
    known = {o for t in tools.values() for e in t.get("plugin", {}).values() for o in e.get("outputs", [])}
    return sorted(r for r in known if r not in plan and (repo_root / r).is_file())


def diff_plugin_files(repo_root, source=None):
    """Names of generated files whose bytes on disk differ from the plan (missing counts)."""
    from pathlib import Path

    from .source import load_source
    repo_root = Path(repo_root)
    source = source or load_source(repo_root)
    plan = plan_plugin_files(source)
    bad = [r for r in stale_plugin_files(repo_root, plan)]
    for rel, data in sorted(plan.items()):
        f = repo_root / rel
        try:
            same = f.read_bytes() == data
        except OSError:
            same = False
        if not same:
            bad.append(rel)
    return bad


def write_plugin_files(repo_root, source=None):
    from pathlib import Path

    from .source import load_source
    repo_root = Path(repo_root)
    source = source or load_source(repo_root)
    plan = plan_plugin_files(source)
    written = []
    for rel in stale_plugin_files(repo_root, plan):
        (repo_root / rel).unlink()
        written.append(f"{rel} (removed)")
    for rel, data in sorted(plan.items()):
        f = repo_root / rel
        if f.exists() and f.read_bytes() == data:
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        written.append(rel)
    return written

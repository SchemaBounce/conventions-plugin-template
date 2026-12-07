# conventions-plugin-template

One source, many coding agents. You write your team's conventions once, in the
plugin directory `plugins/conventions/`. A generator turns that source into the
files each coding agent reads: an `AGENTS.md` block, `.agents/skills`, per-tool
rule files and the plugin manifests and hook adapters of the tools that have
plugins. The generator is Python 3 standard library only, with no network call
outside an explicit `sync --to`.

The example content (one core file, one scoped rule, one skill, one SessionStart
hook) is a placeholder. Replace it with your own.

## Three steps

1. **Copy the template.** Copy this repository into your own, or use it as a
   template repository. Keep `scripts/` and `plugins/conventions/hooks/adapters/`
   as they are.
2. **Edit `plugins/conventions/`.** Write `core.md` (aim for under 9,000 characters),
   add skills under `skills/<name>/SKILL.md`, scoped rules under `rules/` and
   hook bodies under `hooks/`, listed in `hooks.map.json`. Then run:

       python3 scripts/conventions.py check
       python3 scripts/conventions.py generate

   `generate` writes the plugin manifests, marketplace files and `hooks.json`.
   `generate --check` fails when any of them differs from the source.
3. **Run `sync` in each repository.** Add a `.conventions.json` to the
   repository, then sync from a release tag of your conventions repository (the
   `v1.0.0` below is a placeholder; use a tag once you have published one):

       python3 scripts/conventions.py sync --repo /path/to/repo --to v1.0.0

   `--to` runs `git fetch --depth 1` with your own credentials and gives up after
   60 seconds. `--from <path>` reads a local checkout instead.

`examples/consumer/` is a small repository produced by `sync`. Its `AGENTS.md`
has hand-written text above the generated block.

### `.conventions.json`

```json
{
  "source": "OWNER/REPO",
  "ref": "v1.0.0",
  "tools": ["claude-code", "codex", "cursor", "copilot", "gemini-cli", "aider"],
  "claude": "plugin"
}
```

`tools` picks the tools to write files for; drop one and the next `sync` removes
only that tool's files. `claude` is `plugin` (Claude Code gets the core and skills
from the plugin) or `files` (Claude Code gets `.claude/skills` and a `CLAUDE.md`
block instead).

## What `sync` does and does not touch

- It writes only the files listed in `.conventions.lock`, with a sha256 each, and
  never a byte outside the `AGENTS.md` markers
  (`<!-- conventions:begin ... -->` to `<!-- conventions:end -->`).
- A file you already have, such as `.aider.conf.yml` or `.gemini/settings.json`,
  is merged by key; a path that exists and is not in the lock stops the run.
- A bad ref or no network fails with a plain message and leaves the repository
  and the lock as they were.
- `python3 .conventions/check.py` (copied into each repository) fails on a hand
  edit to a generated file, names the file, and says to run `sync`. It never uses
  the network. Run it from a pre-commit hook.

## Keep formatters away from generated files

A formatter or linter that rewrites files on commit (prettier through lint-staged,
for example) changes the bytes of a generated file. The hash then no longer matches
`.conventions.lock` and `.conventions/check.py` fails on a clean tree. Exclude every
path listed under `files` in `.conventions.lock` from any tool that rewrites files.
`sync` writes these paths, depending on your `tools` and `claude` settings:
`.agents/skills/`, `.claude/rules/conventions-*`, `.claude/skills/conventions-*`,
`.cursor/rules/conventions-*`, `.github/instructions/conventions-*`,
`.conventions/`, `.aider.conf.yml` and `.gemini/settings.json` when merged by key.
`AGENTS.md` and `CLAUDE.md` hold a hashed block, so a formatter that touches the
block breaks the check; ignore the whole file unless it leaves the block alone.

    # .prettierignore
    .agents/skills/
    .claude/rules/conventions-*
    .cursor/rules/conventions-*
    .github/instructions/conventions-*
    .conventions/
    AGENTS.md
    CLAUDE.md

## Tools

| Tool | Files `sync` writes into your repository | Plugin route |
|---|---|---|
| Claude Code | `.claude/rules/conventions-<id>.md`; with `claude: files`, also `.claude/skills/` and a `CLAUDE.md` block | Marketplace `.claude-plugin/marketplace.json`, hooks in `plugins/conventions/hooks/hooks.json` |
| Codex | `AGENTS.md` block, `.agents/skills/conventions-<name>/` | Marketplace `.agents/plugins/marketplace.json`, shares the Claude Code `hooks.json` |
| Antigravity | `AGENTS.md` block, `.agents/skills/conventions-<name>/`, `.agents/rules/conventions-<id>.md` | None yet |
| OpenCode | `AGENTS.md` block, `.agents/skills/conventions-<name>/` | None yet |
| Cursor | `AGENTS.md` block, `.agents/skills/conventions-<name>/`, `.cursor/rules/conventions-<id>.mdc` | Marketplace `.cursor-plugin/marketplace.json`, manifest `.cursor-plugin/plugin.json`, hooks in `hooks/cursor-hooks.json` |
| GitHub Copilot | `AGENTS.md` block, `.agents/skills/conventions-<name>/`, `.github/instructions/conventions-<id>.instructions.md` | Marketplace `.github/plugin/marketplace.json`, no hooks |
| Gemini CLI | `.gemini/settings.json` (`context.fileName`), plus the shared `AGENTS.md` block and skills | None yet |
| Kiro | `AGENTS.md` block, `.agents/skills/conventions-<name>/`, `.kiro/steering/conventions-<id>.md` | None yet |
| Devin | `AGENTS.md` block, `.agents/skills/conventions-<name>/`, `.devin/rules/conventions-<id>.md` | None yet |
| Cline | `AGENTS.md` block, `.agents/skills/conventions-<name>/`, `.clinerules/conventions-<id>.md` | None yet |
| Zed | `AGENTS.md` block | None yet |
| Aider | `.aider.conf.yml` (`read:` entry), plus the shared `AGENTS.md` block and skills | None yet |

"None yet" means the tool's plugin or extension format is not settled enough to
generate from, so the template writes nothing for it. Those tools still get the
repository files in the middle column. Hooks ship for Claude Code, Codex and
Cursor today. The status of every route, with the documentation it was checked
against, is in `scripts/conv/tools.json`.

Scoped rules (`rules/*.md`) are written only for the tools that have a scoped-rule
file. A rule with `always: true` is already in the `AGENTS.md` block.

### Installing a plugin route

Pin every install to a release tag, never a branch, so an update is a choice you
make. Tag your conventions repository first; `v1.0.0` below is a placeholder until a
release tag is published. For Claude Code, enable it in a repository's committed `.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "conventions-plugin-template": {
      "source": { "source": "github", "repo": "OWNER/REPO", "ref": "v1.0.0" }
    }
  },
  "enabledPlugins": { "conventions@conventions-plugin-template": true }
}
```

For Codex, Cursor and Copilot, add your conventions repository as a plugin
marketplace in the tool, at the same tag. Each tool reads the marketplace file named
in the table; its own documentation, linked from `scripts/conv/tools.json`, gives
the current install command.

## Hooks

A hook body is a shell script that reads one JSON object, `{"event","command","cwd"}`,
on stdin. Exit 2 blocks, exit 0 allows. Two events are supported: `SessionStart` and
`PreToolUse` on shell commands. The scripts in `plugins/conventions/hooks/adapters/`
turn each tool's own stdin into that object. The example plugin ships one harmless
SessionStart hook and no guard; add yours to `hooks.map.json` and run `generate`.

## Limits

- `core.md`: 9,000 characters. The generated `AGENTS.md` block: 20,480 bytes. These
  are advice, not gates: `generate`, `sync` and `check` print a warning that names the
  size and the limit and still succeed. Some tools read only part of a large file.
- Skill frontmatter: `name`, `description`, and optionally `license`,
  `compatibility` and `metadata`. Any other key fails `check`.

## Checks

    python3 -m unittest discover tests
    python3 scripts/conventions.py generate --check
    bash scripts/check.sh

`.githooks/pre-commit` runs them; enable it with `git config core.hooksPath .githooks`.
The workflow in `.github/workflows/check.yml` runs the same checks on push to
`main` and on demand.

## Branches

Work on a development branch and open a pull request to `main`. Release tags (for example `v1.0.0`) are
cut from `main`; `VERSION` and `plugins/conventions/.claude-plugin/plugin.json`
carry the same number.

## License

MIT. Copyright SchemaBounce.

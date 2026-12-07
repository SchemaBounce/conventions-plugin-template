import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import conventions  # noqa: E402
from conv import emit_plugin, emit_repo  # noqa: E402
from conv.emit_plugin import plan_plugin_files  # noqa: E402
from conv.source import load_source  # noqa: E402

ADAPTERS = REPO / "plugins" / "conventions" / "hooks" / "adapters"
BODY = REPO / "tests" / "fixtures" / "guard-body.sh"
DESC = "Coding conventions: a short core printed at session start, plus skills."


def make_repo(root, hooks):
    base = root / "plugins" / "conventions"
    (base / ".claude-plugin").mkdir(parents=True)
    (base / ".claude-plugin" / "plugin.json").write_text(json.dumps(
        {"name": "conventions", "version": "1.0.0", "description": DESC}))
    (root / ".claude-plugin").mkdir()
    (root / ".claude-plugin" / "marketplace.json").write_text(json.dumps(
        {"name": "acme-conv", "owner": {"name": "Acme"}}))
    (base / "core.md").write_text("# Core\n")
    (base / "hooks").mkdir()
    for n in ("session-start.sh", "guard.sh"):
        (base / "hooks" / n).write_text("#!/bin/sh\nexit 0\n")
    (base / "hooks.map.json").write_text(json.dumps(hooks))


def run_adapter(name, event, stdin):
    return subprocess.run(["sh", str(ADAPTERS / name), event, str(BODY)], input=stdin,
                          capture_output=True, text=True)


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def plan(self, hooks, tools=None):
        make_repo(self.tmp, hooks)
        files = plan_plugin_files(load_source(self.tmp), tools)
        return {k: json.loads(v) for k, v in files.items()}

    SESSION = {"SessionStart": [{"script": "hooks/session-start.sh"}], "PreToolUse": []}
    BOTH = {"SessionStart": [{"script": "hooks/session-start.sh"}],
            "PreToolUse": [{"script": "hooks/guard.sh"}]}

    def test_exact_files_session_start_only(self):
        f = self.plan(self.SESSION)
        self.assertEqual(sorted(f), sorted([
            ".agents/plugins/marketplace.json", ".cursor-plugin/marketplace.json",
            ".github/plugin/marketplace.json",
            "plugins/conventions/.cursor-plugin/plugin.json",
            "plugins/conventions/hooks/cursor-hooks.json",
            "plugins/conventions/hooks/hooks.json", "plugins/conventions/plugin.json"]))
        base = {"name": "conventions", "version": "1.0.0", "description": DESC}
        self.assertEqual(f["plugins/conventions/plugin.json"], {
            "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json", **base})
        self.assertEqual(f[".agents/plugins/marketplace.json"], {
            "name": "acme-conv",
            "plugins": [{"name": "conventions", "source": {"source": "local", "path": "./plugins/conventions"},
                         "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                         "category": "Productivity"}]})
        self.assertEqual(f[".cursor-plugin/marketplace.json"], {
            "name": "acme-conv", "owner": {"name": "Acme"},
            "plugins": [{"name": "conventions", "source": "./plugins/conventions", "description": DESC}]})
        self.assertEqual(f[".github/plugin/marketplace.json"], {
            "name": "acme-conv",
            "plugins": [{"name": "conventions", "description": DESC, "version": "1.0.0",
                         "source": "./plugins/conventions"}]})
        self.assertNotIn("gemini-extension.json", f)  # unverified: it would carry no content
        self.assertEqual(f["plugins/conventions/.cursor-plugin/plugin.json"],
                         {**base, "hooks": "./hooks/cursor-hooks.json"})
        for body in f.values():
            self.assertNotIn("_generated", body)

    def test_claude_codex_hooks_json_session_start_matches_what_shipped(self):
        h = self.plan(self.SESSION)["plugins/conventions/hooks/hooks.json"]
        self.assertEqual(h, {"hooks": {"SessionStart": [{"hooks": [{
            "type": "command",
            "command": 'sh "${CLAUDE_PLUGIN_ROOT}/hooks/adapters/claude-codex.sh" SessionStart \'hooks/session-start.sh\''}]}]}})

    def test_pre_tool_use_uses_bash_matcher_and_cursor_event_names(self):
        f = self.plan(self.BOTH)
        h = f["plugins/conventions/hooks/hooks.json"]["hooks"]
        self.assertEqual(h["PreToolUse"], [{"matcher": "Bash", "hooks": [{
            "type": "command",
            "command": 'sh "${CLAUDE_PLUGIN_ROOT}/hooks/adapters/claude-codex.sh" PreToolUse \'hooks/guard.sh\''}]}])
        self.assertEqual(f["plugins/conventions/hooks/cursor-hooks.json"], {"version": 1, "hooks": {
            "sessionStart": [{"command": "sh ./hooks/adapters/cursor.sh SessionStart 'hooks/session-start.sh'"}],
            "beforeShellExecution": [{"command": "sh ./hooks/adapters/cursor.sh PreToolUse 'hooks/guard.sh'",
                                      "failClosed": True}]}})

    def test_unverified_output_writes_nothing(self):
        tools = emit_repo.load_tools()
        tools["cursor"]["plugin"]["hooks"]["status"] = "unverified"
        tools["codex"]["plugin"]["marketplace"]["status"] = "unverified"
        f = self.plan(self.BOTH, tools)
        self.assertNotIn("plugins/conventions/hooks/cursor-hooks.json", f)
        self.assertNotIn("hooks", f["plugins/conventions/.cursor-plugin/plugin.json"])
        self.assertNotIn(".agents/plugins/marketplace.json", f)

    def test_antigravity_plugin_output_is_unverified_and_writes_nothing(self):
        tools = emit_repo.load_tools()
        self.assertEqual(tools["antigravity"]["plugin"]["agent-plugins-manifest"]["status"], "unverified")
        self.assertNotIn("manifest", tools["antigravity"]["plugin"])
        self.assertFalse([k for k in self.plan(self.SESSION) if "antigravity" in k])

    def test_body_path_with_a_space_is_quoted(self):
        make_repo(self.tmp, {"SessionStart": [{"script": "hooks/session-start.sh"}]})
        (self.tmp / "plugins/conventions/hooks/my guard.sh").write_text("#!/bin/sh\n")
        (self.tmp / "plugins/conventions/hooks.map.json").write_text(json.dumps(
            {"PreToolUse": [{"script": "hooks/my guard.sh"}]}))
        f = json.loads(plan_plugin_files(load_source(self.tmp))["plugins/conventions/hooks/hooks.json"])
        self.assertTrue(f["hooks"]["PreToolUse"][0]["hooks"][0]["command"].endswith("PreToolUse 'hooks/my guard.sh'"))

    def test_gemini_and_antigravity_hooks_are_unverified_and_write_nothing(self):
        tools = emit_repo.load_tools()
        self.assertEqual(tools["gemini-cli"]["plugin"]["hooks"]["status"], "unverified")
        self.assertEqual(tools["antigravity"]["plugin"]["hooks"]["status"], "unverified")
        self.assertEqual(tools["gemini-cli"]["plugin"]["hooks"]["outputs"], [])

    def test_every_plugin_entry_has_status_and_doc(self):
        for name, t in emit_repo.load_tools().items():
            for key, o in t.get("plugin", {}).items():
                self.assertIn(o["status"], ("verified", "unverified"), f"{name}.{key}")
                self.assertTrue(o["doc"].startswith("https://"), f"{name}.{key}")


class CoreTokenWarningTest(unittest.TestCase):
    def test_core_over_2500_estimated_tokens_warns(self):
        from conv.source import Source, validate, warnings
        s = Source(root=REPO, core="x" * 9000)  # 9,000 chars / 3.5 is about 2,571 tokens, over the advised limit, so it warns
        self.assertEqual(validate(s), [])
        self.assertEqual(len(warnings(s)), 1)
        self.assertIn("2500", warnings(s)[0])
        self.assertEqual(warnings(Source(root=REPO, core="x" * 100)), [])


class GenerateCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        make_repo(self.tmp, PlanTest.SESSION)
        p = mock.patch.object(conventions, "_root", return_value=self.tmp)
        p.start()
        self.addCleanup(p.stop)

    def run_main(self, *argv):
        err = mock.MagicMock()
        with mock.patch("sys.stderr", new=err), mock.patch("sys.stdout"):
            rc = conventions.main(list(argv))
        return rc, "".join(c.args[0] for c in err.write.call_args_list)

    def test_generate_check_fails_on_drift(self):
        self.assertEqual(self.run_main("generate")[0], 0)
        self.assertEqual(self.run_main("generate", "--check")[0], 0)
        (self.tmp / ".agents/plugins/marketplace.json").write_text("{}\n")
        (self.tmp / ".cursor-plugin" / "marketplace.json").unlink()
        rc, err = self.run_main("generate", "--check")
        self.assertEqual(rc, 1)
        self.assertIn(".agents/plugins/marketplace.json", err)
        self.assertIn(".cursor-plugin/marketplace.json", err)
        self.assertNotIn(".github/plugin/marketplace.json", err)
        self.assertEqual((self.tmp / ".agents/plugins/marketplace.json").read_text(), "{}\n")  # check writes nothing
        self.assertEqual(self.run_main("generate")[0], 0)
        self.assertEqual(self.run_main("generate", "--check")[0], 0)

    def test_check_flags_and_generate_removes_hooks_files_the_map_no_longer_produces(self):
        self.run_main("generate")
        hooks = self.tmp / "plugins/conventions/hooks/hooks.json"
        self.assertTrue(hooks.exists())
        (self.tmp / "plugins/conventions/hooks.map.json").write_text("{}")
        rc, err = self.run_main("generate", "--check")
        self.assertEqual(rc, 1)
        self.assertIn("plugins/conventions/hooks/hooks.json", err)
        self.assertIn("plugins/conventions/hooks/cursor-hooks.json", err)
        self.run_main("generate")
        self.assertFalse(hooks.exists())
        self.assertFalse((self.tmp / "plugins/conventions/hooks/cursor-hooks.json").exists())
        self.assertEqual(self.run_main("generate", "--check")[0], 0)

    def test_repository_files_are_in_step_with_the_source(self):
        from conv.emit_plugin import diff_plugin_files
        self.assertEqual(diff_plugin_files(REPO), [])


CLAUDE_CODEX_SAMPLES = {
    # Codex: https://learn.chatgpt.com/docs/hooks (shared fields cwd, hook_event_name; PreToolUse adds tool_input.command)
    # Claude Code: https://code.claude.com/docs/en/hooks (same field names)
    "block": json.dumps({"session_id": "s1", "transcript_path": "/t.jsonl", "cwd": "/work/app",
                         "hook_event_name": "PreToolUse", "tool_name": "Bash",
                         "tool_input": {"command": "rm -rf / --no-preserve-root"}}),
    "allow": json.dumps({"session_id": "s1", "transcript_path": "/t.jsonl", "cwd": "/work/app",
                         "hook_event_name": "PreToolUse", "tool_name": "Bash",
                         "tool_input": {"command": "ls -la"}}),
    "start": json.dumps({"session_id": "s1", "transcript_path": "/t.jsonl", "cwd": "/work/app",
                         "hook_event_name": "SessionStart", "source": "startup"}),
}

# Cursor: https://docs.grok.com/build/agents-window/hooks (beforeShellExecution: command, cwd, sandbox;
# sessionStart: session_id, is_background_agent, composer_mode, no cwd)
CURSOR_SAMPLES = {
    "block": json.dumps({"command": "sudo rm -rf /", "cwd": "/work/app", "sandbox": False}),
    "allow": json.dumps({"command": "npm test", "cwd": "/work/app", "sandbox": False}),
    "start": json.dumps({"session_id": "s1", "is_background_agent": False, "composer_mode": "agent"}),
}


class AdapterTest(unittest.TestCase):
    def assert_fails_closed(self, adapter):
        for label, stdin in (("empty", ""), ("not json", "not json"), ("not an object", "[1]")):
            r = run_adapter(adapter, "PreToolUse", stdin)
            self.assertEqual(r.returncode, 2, label)
            self.assertIn("blocking the command", r.stderr, label)
        r = subprocess.run(["sh", str(ADAPTERS / adapter), "PreToolUse", str(self.tmp_missing())],
                           input=CLAUDE_CODEX_SAMPLES["allow"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing or not executable", r.stderr)
        r = subprocess.run(["/bin/sh", str(ADAPTERS / adapter), "PreToolUse", str(BODY)],
                           input=CLAUDE_CODEX_SAMPLES["allow"], capture_output=True, text=True,
                           env={"PATH": str(self.tmp_missing().parent)})
        self.assertEqual(r.returncode, 2)
        self.assertIn("python3 is not installed", r.stderr)

    def assert_fails_soft(self, adapter):
        for stdin in ("", "not json"):
            r = run_adapter(adapter, "SessionStart", stdin)
            self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = subprocess.run(["sh", str(ADAPTERS / adapter), "SessionStart", str(self.tmp_missing())],
                           input="{}", capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def tmp_missing(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        return d / "no-such-body.sh"

    def test_claude_codex_adapter_blocks_with_exit_2(self):
        r = run_adapter("claude-codex.sh", "PreToolUse", CLAUDE_CODEX_SAMPLES["block"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("blocked: rm -rf /", r.stderr)

    def test_claude_codex_adapter_allows_with_exit_0(self):
        r = run_adapter("claude-codex.sh", "PreToolUse", CLAUDE_CODEX_SAMPLES["allow"])
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_claude_codex_adapter_passes_session_start_stdout_and_cwd(self):
        r = run_adapter("claude-codex.sh", "SessionStart", CLAUDE_CODEX_SAMPLES["start"])
        self.assertEqual((r.returncode, r.stdout), (0, "session cwd=/work/app\n"))

    def test_claude_codex_adapter_fails_closed_on_pre_tool_use(self):
        self.assert_fails_closed("claude-codex.sh")

    def test_claude_codex_adapter_fails_soft_on_session_start(self):
        self.assert_fails_soft("claude-codex.sh")

    def _body(self, text):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        f = d / "body.sh"
        f.write_text(text)
        f.chmod(0o755)
        return f

    def test_claude_codex_adapter_blocks_when_the_body_crashes(self):
        for code in (1, 3, 127):
            body = self._body(f"#!/bin/sh\ncat >/dev/null\nexit {code}\n")
            r = subprocess.run(["sh", str(ADAPTERS / "claude-codex.sh"), "PreToolUse", str(body)],
                               input=CLAUDE_CODEX_SAMPLES["allow"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, code)
            self.assertIn(f"exited with status {code}", r.stderr)
        # a body that exits 0 or 2 is passed through unchanged
        for code in (0, 2):
            body = self._body(f"#!/bin/sh\ncat >/dev/null\nexit {code}\n")
            r = subprocess.run(["sh", str(ADAPTERS / "claude-codex.sh"), "PreToolUse", str(body)],
                               input=CLAUDE_CODEX_SAMPLES["allow"], capture_output=True, text=True)
            self.assertEqual(r.returncode, code)

    def test_claude_codex_session_start_stays_soft_when_the_body_crashes(self):
        body = self._body("#!/bin/sh\ncat >/dev/null\nexit 1\n")
        r = subprocess.run(["sh", str(ADAPTERS / "claude-codex.sh"), "SessionStart", str(body)],
                           input=CLAUDE_CODEX_SAMPLES["start"], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_claude_codex_adapter_blocks_a_command_that_is_not_text(self):
        for cmd in (["git", "push"], 5, {"a": 1}, None):
            stdin = json.dumps({"cwd": "/w", "tool_input": {"command": cmd}})
            r = run_adapter("claude-codex.sh", "PreToolUse", stdin)
            self.assertEqual(r.returncode, 2, repr(cmd))
            self.assertIn("blocking the command", r.stderr)

    def test_cursor_adapter_fails_closed_on_pre_tool_use(self):
        self.assert_fails_closed("cursor.sh")

    def test_cursor_adapter_fails_soft_on_session_start(self):
        self.assert_fails_soft("cursor.sh")

    def test_cursor_session_start_cwd_is_the_first_workspace_root(self):
        r = run_adapter("cursor.sh", "SessionStart", json.dumps({"workspace_roots": ["/work/app", "/x"]}))
        self.assertEqual(json.loads(r.stdout)["additional_context"], "session cwd=/work/app")

    def test_cursor_adapter_blocks_with_exit_2(self):
        r = run_adapter("cursor.sh", "PreToolUse", CURSOR_SAMPLES["block"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("blocked: sudo rm -rf /", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_cursor_adapter_allows_with_exit_0(self):
        r = run_adapter("cursor.sh", "PreToolUse", CURSOR_SAMPLES["allow"])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout), {"permission": "allow"})

    def test_cursor_adapter_wraps_session_start_context(self):
        r = run_adapter("cursor.sh", "SessionStart", CURSOR_SAMPLES["start"])
        self.assertEqual(r.returncode, 0)
        ctx = json.loads(r.stdout)["additional_context"]
        self.assertTrue(ctx.startswith("session cwd=/"))

    def test_shipped_hooks_run_the_real_session_start_body(self):
        r = subprocess.run(["sh", str(ADAPTERS / "claude-codex.sh"), "SessionStart", "hooks/session-start.sh"],
                           input=CLAUDE_CODEX_SAMPLES["start"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, (REPO / "plugins" / "conventions" / "core.md").read_text())


if __name__ == "__main__":
    unittest.main()

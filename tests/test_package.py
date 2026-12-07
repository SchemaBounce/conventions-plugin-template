import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from conv.sync import sync  # noqa: E402

TOOLS = json.loads((REPO / "scripts" / "conv" / "tools.json").read_text())
README = (REPO / "README.md").read_text(encoding="utf-8")
HYPE = ("seamless", "unlock", "supercharge", "empower", "revolutioniz", "leverage", "delve", "elevate",
        "streamline", "game-changing", "cutting-edge")
INTERNAL = (r"block-forbidden", r"resource-gate", r"sandbox-degrade", r"schemabounce\.com", r"\bws_[a-z0-9]{8}",
            r"\bdec-\d", r"core-api", r"\bfrontend\b", r"engineering-conventions")
TOOL_NAMES = ["Claude Code", "Codex", "Antigravity", "OpenCode", "Cursor", "GitHub Copilot", "Gemini CLI",
              "Kiro", "Devin", "Cline", "Zed", "Aider"]


def tracked_text_files():
    """Every text file in the template (git-tracked when in a repo, else walked), minus .git."""
    out = []
    for p in sorted(REPO.rglob("*")):
        rel = p.relative_to(REPO)
        if p.is_file() and ".git" not in rel.parts and "__pycache__" not in rel.parts:
            out.append(rel)
    return out


class PackageTests(unittest.TestCase):
    def setUp(self):
        scrub = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        patcher = mock.patch.dict(os.environ, scrub, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_example_consumer_in_sync(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        copy = tmp / "consumer"
        shutil.copytree(REPO / "examples" / "consumer", copy)
        sync(copy, from_path=REPO)
        check = subprocess.run([sys.executable, str(copy / ".conventions" / "check.py")], cwd=copy,
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_committed_example_consumer_passes_its_own_check(self):
        c = REPO / "examples" / "consumer"
        r = subprocess.run([sys.executable, str(c / ".conventions" / "check.py")], cwd=c,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_example_consumer_keeps_hand_text_outside_the_markers(self):
        text = (REPO / "examples" / "consumer" / "AGENTS.md").read_text(encoding="utf-8")
        begin = text.index("<!-- conventions:begin")
        end = text.index("<!-- conventions:end -->")
        self.assertIn("## Local setup", text[:begin])
        self.assertIn("## Our own rules", text[:begin])
        self.assertTrue(begin < end)

    def test_sync_from_template_leaves_hand_text_byte_identical(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        copy = tmp / "consumer"
        shutil.copytree(REPO / "examples" / "consumer", copy)
        before = (copy / "AGENTS.md").read_text(encoding="utf-8")
        outside = before[:before.index("<!-- conventions:begin")]
        sync(copy, from_path=REPO)
        after = (copy / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(after.startswith(outside))

    def test_30000_byte_block_syncs_and_checks_clean_with_a_warning(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        src = tmp / "src"
        shutil.copytree(REPO / "plugins", src / "plugins")
        (src / "plugins/conventions/rules/big.md").write_text(
            "---\ndescription: A very long always rule\nalways: true\n---\n" + ("word " * 6000) + "\n")
        repo = tmp / "repo"
        shutil.copytree(REPO / "examples" / "consumer", repo)
        cli = [sys.executable, str(REPO / "scripts" / "conventions.py")]
        r = subprocess.run([*cli, "sync", "--repo", str(repo), "--from", str(src)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stderr, r"warning: the AGENTS\.md block is \d+ bytes, over the advised 20480")
        body = (repo / "AGENTS.md").read_text().split("<!-- conventions:end -->")[0]
        self.assertGreater(len(body.encode()), 30000)
        c = subprocess.run([sys.executable, str(repo / ".conventions" / "check.py")], cwd=repo,
                           capture_output=True, text=True)
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        g = subprocess.run([*cli, "check", "--repo", str(repo)], capture_output=True, text=True)
        self.assertEqual(g.returncode, 0, g.stdout + g.stderr)
        self.assertIn("over the advised 20480", g.stderr)

    def test_oversized_core_warns_from_generate_and_check_and_succeeds(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(REPO, tmp / "t", ignore=shutil.ignore_patterns(".git", "__pycache__"))
        core = tmp / "t" / "plugins/conventions/core.md"
        core.write_text(core.read_text() + "x" * 9500 + "\n")
        for cmd in (["generate", "--check"], ["check"]):
            r = subprocess.run([sys.executable, str(tmp / "t/scripts/conventions.py"), *cmd], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("over the advised 9000", r.stderr)

    def test_readme_has_no_em_dash(self):
        self.assertNotIn("—", README)

    def test_no_em_dash_or_hype_in_user_visible_files(self):
        for rel in tracked_text_files():
            if rel.suffix not in (".md", ".json", ".yml", ".sh") and rel.name not in ("LICENSE", "VERSION"):
                continue
            if rel.parts[0] == "tests":
                continue
            text = (REPO / rel).read_text(encoding="utf-8")
            self.assertNotIn("—", text, f"{rel} has an em dash")
            low = text.lower()
            for w in HYPE:
                self.assertNotIn(w, low, f"{rel} has '{w}'")

    def test_readme_table_lists_all_twelve_tools(self):
        for name in TOOL_NAMES:
            self.assertRegex(README, rf"\| {re.escape(name)} \|", name)
        self.assertEqual(len(TOOL_NAMES), 12)

    def test_readme_says_none_yet_for_every_unverified_route(self):
        for tool, label in (("antigravity", "Antigravity"), ("gemini-cli", "Gemini CLI")):
            plugin = TOOLS[tool].get("plugin", {})
            self.assertTrue(any(v["status"] != "verified" for v in plugin.values()))
            row = next(l for l in README.splitlines() if l.startswith(f"| {label} |"))
            self.assertTrue(row.rstrip().endswith("| None yet |"), row)
        for tool, label in (("opencode", "OpenCode"), ("kiro", "Kiro"), ("zed", "Zed")):
            row = next(l for l in README.splitlines() if l.startswith(f"| {label} |"))
            self.assertTrue(row.rstrip().endswith("| None yet |"), row)

    def test_gemini_extension_is_not_shipped_or_offered(self):
        self.assertFalse((REPO / "gemini-extension.json").exists())
        self.assertNotIn("gemini-extension", README)
        self.assertEqual(TOOLS["gemini-cli"]["plugin"]["extension"]["status"], "unverified")

    def test_version_matches_plugin_manifest(self):
        version = (REPO / "VERSION").read_text().strip()
        plugin = json.loads((REPO / "plugins/conventions/.claude-plugin/plugin.json").read_text())
        self.assertEqual(version, "1.0.0")
        self.assertEqual(plugin["version"], version)

    def test_license_names_the_copyright_holder(self):
        text = (REPO / "LICENSE").read_text()
        self.assertTrue(text.startswith("MIT License"))
        self.assertIn("Copyright (c) 2026 SchemaBounce", text)

    def test_workflow_triggers_and_timeouts(self):
        wf = (REPO / ".github" / "workflows" / "check.yml").read_text()
        on = wf.split("\non:\n", 1)[1].split("\njobs:", 1)[0]
        keys = re.findall(r"^  ([a-z_]+):", on, re.M)
        self.assertEqual(keys, ["push", "workflow_dispatch"])
        self.assertIn("branches: [main]", on)
        jobs = wf.split("\njobs:\n", 1)[1]
        job_names = re.findall(r"^  ([a-z0-9_-]+):\s*$", jobs, re.M)
        self.assertTrue(job_names)
        self.assertEqual(len(re.findall(r"^    timeout-minutes: \d+", jobs, re.M)), len(job_names))
        self.assertIn("python3 -m unittest discover tests", wf)
        self.assertIn("generate --check", wf)

    def test_no_private_guard_hook_or_internal_names(self):
        self.assertEqual(sorted(p.name for p in (REPO / "plugins/conventions/hooks").glob("*.sh")), ["session-start.sh"])
        hooks = json.loads((REPO / "plugins/conventions/hooks/hooks.json").read_text())["hooks"]
        self.assertEqual(list(hooks), ["SessionStart"])
        for rel in tracked_text_files():
            if rel.name == "LICENSE" or rel.as_posix() == "tests/test_package.py":
                continue
            text = (REPO / rel).read_text(encoding="utf-8", errors="replace")
            for pat in INTERNAL:
                self.assertIsNone(re.search(pat, text), f"{rel} matches {pat}")

    def test_marketplace_owner_is_the_only_company_name_outside_license(self):
        owners = [REPO / ".claude-plugin/marketplace.json", REPO / ".cursor-plugin/marketplace.json"]
        for f in owners:
            self.assertEqual(json.loads(f.read_text())["owner"]["name"], "SchemaBounce")

    def test_generated_files_are_current(self):
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "conventions.py"), "generate", "--check"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_file_over_1000_lines(self):
        for rel in tracked_text_files():
            try:
                n = len((REPO / rel).read_text(encoding="utf-8").splitlines())
            except UnicodeDecodeError:
                continue
            self.assertLessEqual(n, 1000, f"{rel} has {n} lines")


if __name__ == "__main__":
    unittest.main()

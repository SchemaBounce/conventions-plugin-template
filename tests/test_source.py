import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from conv.frontmatter import FrontmatterError, parse_frontmatter  # noqa: E402
from conv.source import CORE_MAX_CHARS, load_source, validate  # noqa: E402
from conv.source import warnings as source_warnings  # noqa: E402

CORE = ("# Core\n\nThe detail is in a skill: load it with the Skill tool (`conventions:<name>`) "
        "before you work in its area.\n\n## Skills\n\n- `alpha`: a fixture skill.\n")


def make_tree(root, core=CORE, skill_name="alpha", skill_dir="alpha", skill_fm=None, rule_fm=None, hooks=None):
    """Build a minimal valid plugin source under root, with overrides for one thing at a time."""
    base = Path(root) / "plugins" / "conventions"
    (base / ".claude-plugin").mkdir(parents=True)
    (base / ".claude-plugin" / "plugin.json").write_text('{"name": "conventions", "version": "1.0.0"}')
    (base / "core.md").write_text(core)
    sk = base / "skills" / skill_dir
    sk.mkdir(parents=True)
    fm = skill_fm if skill_fm is not None else f"name: {skill_name}\ndescription: Use for the fixture."
    (sk / "SKILL.md").write_text(f"---\n{fm}\n---\nBody.\n")
    (base / "rules").mkdir()
    rfm = rule_fm if rule_fm is not None else 'description: A rule\nscope: ["**/*.py"]'
    (base / "rules" / "r1.md").write_text(f"---\n{rfm}\n---\nUse four spaces.\n")
    if hooks is not None:
        (base / "hooks").mkdir()
        (base / "hooks" / "h.sh").write_text("#!/bin/sh\nexit 0\n")
        (base / "hooks.map.json").write_text(json.dumps(hooks))
    return Path(root)


class SourceBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.count = 0

    def errors(self, **kw):
        self.count += 1  # each call builds its own tree
        return validate(load_source(make_tree(self.tmp / f"t{self.count}", **kw)))


class SourceTests(SourceBase):
    def test_valid_fixture_loads_with_no_errors(self):
        self.assertEqual(self.errors(), [])

    def test_valid_template_source_loads(self):
        source = load_source(REPO)
        self.assertEqual(validate(source), [])
        self.assertTrue(source.skills)
        self.assertTrue(source.core)

    def test_core_over_limit_warns_and_does_not_fail(self):
        make_tree(self.tmp, core=CORE + "x" * CORE_MAX_CHARS)
        source = load_source(self.tmp)
        self.assertEqual(validate(source), [])
        warns = source_warnings(source)
        self.assertTrue(any("core.md" in w and str(CORE_MAX_CHARS) in w and "Nothing failed" in w for w in warns), warns)

    def test_skill_name_must_match_dir(self):
        errs = self.errors(skill_name="beta", skill_dir="alpha")
        self.assertTrue(any("must equal the directory name" in e for e in errs), errs)

    def test_skill_name_must_be_kebab_case(self):
        errs = self.errors(skill_name="Bad_Name", skill_dir="Bad_Name")
        self.assertTrue(any("lowercase letters" in e for e in errs), errs)

    def test_unknown_skill_key_fails(self):
        errs = self.errors(skill_fm="name: alpha\ndescription: Use it.\npaths: [\"src/**\"]")
        self.assertTrue(any("key 'paths' is not allowed" in e for e in errs), errs)

    def test_skill_description_required_and_capped(self):
        errs = self.errors(skill_fm="name: alpha")
        self.assertTrue(any("description is required" in e for e in errs), errs)
        errs = self.errors(skill_fm="name: alpha\ndescription: " + "d" * 1025)
        self.assertTrue(any("limit 1024" in e for e in errs), errs)

    def test_rule_requires_scope_or_always(self):
        errs = self.errors(rule_fm="description: A rule")
        self.assertTrue(any("needs always: true or a non-empty scope" in e for e in errs), errs)

    def test_rule_with_always_true_is_valid(self):
        self.assertEqual(self.errors(rule_fm="description: A rule\nalways: true"), [])

    def test_unknown_rule_key_fails(self):
        errs = self.errors(rule_fm='description: A rule\nscope: ["**/*.py"]\nglobs: x')
        self.assertTrue(any("key 'globs' is not allowed" in e for e in errs), errs)

    def test_core_pointer_must_match_plugin_name(self):
        errs = self.errors(core=CORE.replace("conventions:<name>", "other:<name>"))
        self.assertTrue(any("does not match the plugin.json name" in e for e in errs), errs)

    def test_hook_event_must_be_supported(self):
        errs = self.errors(hooks={"PostToolUse": [{"script": "hooks/h.sh"}]})
        self.assertTrue(any("not supported" in e for e in errs), errs)

    def test_hook_script_must_exist_and_stay_inside_plugin(self):
        errs = self.errors(hooks={"SessionStart": [{"script": "hooks/missing.sh"}]})
        self.assertTrue(any("does not exist" in e for e in errs), errs)
        errs = self.errors(hooks={"SessionStart": [{"script": "../../outside.sh"}]})
        self.assertTrue(any("must stay inside" in e for e in errs), errs)

    def test_valid_hook_map_loads(self):
        source = load_source(make_tree(self.tmp, hooks={"PreToolUse": [{"matcher": "Bash", "script": "hooks/h.sh"}]}))
        self.assertEqual(validate(source), [])
        self.assertEqual(source.hooks["PreToolUse"][0].matcher, "Bash")

    def test_missing_core_and_plugin_json_are_reported(self):
        root = self.tmp
        (root / "plugins" / "conventions").mkdir(parents=True)
        errs = validate(load_source(root))
        self.assertIn("core.md: missing", errs)
        self.assertIn(".claude-plugin/plugin.json: missing", errs)

    def test_literal_secret_in_mcp_json_fails(self):
        make_tree(self.tmp)
        mcp = {"servers": {"x": {"env": {"TOKEN": "abc123"}}}}
        (self.tmp / "plugins" / "conventions" / "mcp.json").write_text(json.dumps(mcp))
        errs = validate(load_source(self.tmp))
        self.assertTrue(any("placeholder" in e for e in errs), errs)


class FrontmatterTests(unittest.TestCase):
    def test_parses_scalars_lists_and_metadata(self):
        fm, body = parse_frontmatter("---\nname: a\nscope: [x, y]\nmetadata:\n  k: v\n---\nbody\n")
        self.assertEqual(fm["name"], "a")
        self.assertEqual(fm["scope"], ["x", "y"])
        self.assertEqual(fm["metadata"], {"k": "v"})
        self.assertEqual(body.strip(), "body")

    def test_frontmatter_rejects_nested_maps_outside_metadata(self):
        with self.assertRaises(FrontmatterError) as cm:
            parse_frontmatter("---\nname: a\nother:\n  k: v\n---\nbody\n")
        self.assertIn("line", str(cm.exception))


class SourceSyncGitTests(SourceBase):
    """A fixture tree committed in its own git repo can be synced from; git env is scrubbed."""

    def setUp(self):
        super().setUp()
        scrub = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        patcher = mock.patch.dict(os.environ, scrub, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_fixture_commit_loads_from_a_clean_checkout(self):
        src = make_tree(self.tmp / "src")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run([*git, "init", "-q"], cwd=src, check=True, capture_output=True)
        subprocess.run([*git, "add", "."], cwd=src, check=True, capture_output=True)
        subprocess.run([*git, "commit", "-q", "-m", "fixture"], cwd=src, check=True, capture_output=True)
        clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(src), str(clone)], check=True, capture_output=True)
        self.assertEqual(validate(load_source(clone)), [])


if __name__ == "__main__":
    unittest.main()

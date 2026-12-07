import hashlib
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from conv.agents_block import SizeWarning, block_body_hash, check_block, render_block, write_block  # noqa: E402
from conv.source import load_source  # noqa: E402

COMMIT = "898243d48892"
CORE = (
    "# Core: rules\n\n"
    "The detail is in a skill: load it with the Skill tool (`conventions:<name>`) before you work in its area.\n\n"
    "1. Decisions rule. Skill: `writing-tests`.\n"
    "2. Copy rule. Skills: `code-review-checklist`, `writing-tests`. See also `conventions:writing-tests`.\n\n\n"
)


def sha(text):
    return hashlib.sha256(text.replace("\r", "").encode()).hexdigest()


class BlockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        base = self.tmp / "plugins" / "conventions"
        for n in ("writing-tests", "code-review-checklist"):
            (base / "skills" / n).mkdir(parents=True)
            (base / "skills" / n / "SKILL.md").write_text(
                f"---\nname: {n}\ndescription: Use for {n}.\n---\nbody\n")
        (base / "rules").mkdir()
        (base / "rules" / "always-one.md").write_text(
            "---\ndescription: d\nalways: true\n---\n## Always rule\n\nDo the always thing.\n")
        (base / "rules" / "py-style.md").write_text(
            '---\ndescription: d\nscope: ["**/*.py", "tools/*.py"]\n---\nUse four spaces.\n')
        (base / "core.md").write_text(CORE)
        self.source = load_source(self.tmp)
        self.md = self.tmp / "AGENTS.md"
        self.block = render_block(self.source, COMMIT)

    def check(self):
        return check_block(self.md)

    # --- render ---
    def test_block_rewrites_skill_pointers(self):
        b = self.block
        self.assertIn("Skill: `conventions-writing-tests`.", b)
        self.assertIn("Skills: `conventions-code-review-checklist`, `conventions-writing-tests`", b)
        self.assertIn("See also `conventions-writing-tests`", b)
        self.assertIn("open the skill named `conventions-<name>`", b)
        self.assertIsNone(re.search(r"conventions:[a-z<]|Skill tool", b.split("\n", 1)[1].rsplit("<!--", 1)[0]))

    def test_leftover_claude_pointer_raises(self):
        (self.tmp / "plugins/conventions/core.md").write_text(CORE + "Also conventions:other here.\n")
        with self.assertRaises(ValueError):
            render_block(load_source(self.tmp), COMMIT)

    def test_missing_intro_sentence_raises(self):
        (self.tmp / "plugins/conventions/core.md").write_text("# Core\n\nNo sentence.\n")
        with self.assertRaises(ValueError):
            render_block(load_source(self.tmp), COMMIT)

    def test_block_contains_skills_index(self):
        self.assertIn("## Skills\n\n- conventions-code-review-checklist:", self.block)
        self.assertIn("- conventions-writing-tests: Use for writing-tests.\n", self.block)
        self.assertIn("- conventions-code-review-checklist: Use for code-review-checklist.\n", self.block)

    def test_block_contains_always_rules_before_skills(self):
        self.assertIn("Do the always thing.", self.block)
        self.assertLess(self.block.index("Do the always thing."), self.block.index("## Skills"))
        self.assertNotIn("Use four spaces.\n\n## Skills", self.block)

    def test_block_lists_scoped_rule_globs(self):
        self.assertIn("## Scoped rules", self.block)
        self.assertIn("Applies to: **/*.py, tools/*.py", self.block)
        self.assertIn("Use four spaces.", self.block)

    def test_marker_names_commit_and_body_hash(self):
        first, rest = self.block.split("\n", 1)
        body = rest[: rest.rindex("<!-- conventions:end -->")]
        self.assertEqual(first, f"<!-- conventions:begin commit={COMMIT} sha256={sha(body)} -->")
        self.assertTrue(self.block.endswith("<!-- conventions:end -->\n"))

    def test_bad_commit_raises(self):
        with self.assertRaises(ValueError):
            render_block(self.source, "HEAD")

    def test_block_over_20480_bytes_warns_and_succeeds(self):
        (self.tmp / "plugins/conventions/rules/always-one.md").write_text(
            "---\ndescription: d\nalways: true\n---\n" + "x" * 21000 + "\n")
        with self.assertWarns(SizeWarning) as cm:
            block = render_block(load_source(self.tmp), COMMIT)
        self.assertIn("over the advised 20480", str(cm.warning))
        self.assertTrue(block.startswith("<!-- conventions:begin"))
        # and check_block warns, with no error, on a hand-built oversized block whose hash is right
        body = "y" * 20500 + "\n"
        self.md.write_text(f"<!-- conventions:begin commit={COMMIT} sha256={sha(body)} -->\n{body}<!-- conventions:end -->\n")
        with self.assertWarns(SizeWarning):
            self.assertEqual(self.check(), [])

    # --- write ---
    def test_write_creates_file_and_check_passes(self):
        write_block(self.md, self.block)
        self.assertEqual(self.md.read_text(), self.block)
        self.assertEqual(self.check(), [])

    def test_append_after_blank_line_and_text_untouched(self):
        self.md.write_bytes(b"Project rules.")
        write_block(self.md, self.block)
        self.assertTrue(self.md.read_bytes().startswith(b"Project rules.\n\n<!-- conventions:begin "))
        self.assertEqual(self.check(), [])

    def test_text_outside_block_untouched_crlf(self):
        pre = b"Before text\r\nline two\r\n"
        post = b"After text\r\nno final newline"
        self.md.write_bytes(pre + b"<!-- conventions:begin commit=0000000 sha256=" + b"x" * 64
                            + b" -->\nold body\n<!-- conventions:end -->\r\n" + post)
        write_block(self.md, self.block)
        data = self.md.read_bytes()
        self.assertTrue(data.startswith(pre))
        self.assertTrue(data.endswith(post))
        self.assertNotIn(b"old body", data)
        self.assertEqual(self.check(), [])

    def test_resync_is_idempotent(self):
        self.md.write_bytes(b"Top\n\nBottom without newline")
        write_block(self.md, self.block)
        first = self.md.read_bytes()
        write_block(self.md, self.block)
        self.assertEqual(self.md.read_bytes(), first)

    def test_write_refuses_two_begin_markers(self):
        write_block(self.md, self.block)
        self.md.write_text(self.md.read_text() + self.block.split("\n", 1)[0] + "\n")
        before = self.md.read_bytes()
        with self.assertRaises(ValueError):
            write_block(self.md, self.block)
        self.assertEqual(self.md.read_bytes(), before)

    # --- check ---
    def test_missing_file_and_missing_markers(self):
        self.assertTrue(self.check())
        self.md.write_text("Project rules.\n")
        self.assertTrue(any("no conventions block" in e for e in self.check()))

    def test_whole_file_crlf_passes_and_edit_fails(self):
        write_block(self.md, self.block)
        self.md.write_bytes(self.md.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.check(), [])
        self.md.write_bytes(self.md.read_bytes().replace(b"Do the always", b"Do not the always"))
        self.assertTrue(any("edited by hand" in e for e in self.check()))

    def test_hand_edit_inside_block_fails(self):
        write_block(self.md, self.block)
        self.md.write_text(self.md.read_text().replace("Do the always thing.", "Skip it."))
        errs = self.check()
        self.assertEqual(len(errs), 1)
        self.assertIn("edited by hand", errs[0])
        self.assertIn("scripts/conventions.py sync", errs[0])

    def test_begin_without_end(self):
        write_block(self.md, self.block)
        self.md.write_text(self.md.read_text().replace("<!-- conventions:end -->\n", ""))
        self.assertTrue(any("exactly one" in e for e in self.check()))

    def test_two_begin_markers(self):
        write_block(self.md, self.block)
        self.md.write_text(self.md.read_text() + self.block.split("\n", 1)[0] + "\n")
        self.assertTrue(any("exactly one" in e and "2 begin" in e for e in self.check()))

    def test_end_before_begin(self):
        lines = self.block.split("\n")
        self.md.write_text("<!-- conventions:end -->\n" + lines[0] + "\nbody\n")
        self.assertTrue(any("comes before" in e for e in self.check()))

    def test_malformed_marker(self):
        self.md.write_text("<!-- conventions:begin commit=xyz -->\nbody\n<!-- conventions:end -->\n")
        self.assertTrue(any("malformed" in e for e in self.check()))

    def test_check_is_offline(self):
        import socket
        orig = socket.socket
        socket.socket = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used"))
        self.addCleanup(setattr, socket, "socket", orig)
        write_block(self.md, self.block)
        self.assertEqual(self.check(), [])

    def _src_with(self, rel, text):
        (self.tmp / "plugins/conventions" / rel).write_text(text)
        return load_source(self.tmp)

    def test_leftover_pointer_in_always_rule_fails(self):
        src = self._src_with("rules/always-one.md",
                             "---\ndescription: d\nalways: true\n---\nLoad it with the Skill tool.\n")
        with self.assertRaises(ValueError):
            render_block(src, COMMIT)

    def test_pointers_rewritten_in_rules_and_descriptions(self):
        self._src_with("rules/always-one.md",
                       "---\ndescription: d\nalways: true\n---\nSee `conventions:writing-tests`.\n")
        self._src_with("rules/py-style.md",
                       '---\ndescription: d\nscope: ["*.py"]\n---\nSee `writing-tests`.\n')
        src = self._src_with("skills/writing-tests/SKILL.md",
                             "---\nname: writing-tests\ndescription: Pairs with `conventions:code-review-checklist`.\n---\nb\n")
        b = render_block(src, COMMIT)
        self.assertNotIn("conventions:", b.split("\n", 1)[1].rsplit("<!--", 1)[0])
        self.assertIn("See `conventions-writing-tests`.", b)
        self.assertIn("Pairs with `conventions-code-review-checklist`.", b)

    def test_leftover_pointer_in_skill_description_fails(self):
        src = self._src_with("skills/writing-tests/SKILL.md",
                             "---\nname: writing-tests\ndescription: Use conventions:<name> here.\n---\nb\n")
        with self.assertRaises(ValueError):
            render_block(src, COMMIT)

    def test_one_skills_heading_on_core_with_skills_list(self):
        (self.tmp / "plugins/conventions/core.md").write_text(
            CORE + "## Skills\n\n- `writing-tests`: x.\n- `code-review-checklist`: y.\n\n## After\n\nkept\n")
        b = render_block(load_source(self.tmp), COMMIT)
        self.assertEqual(b.split("\n").count("## Skills"), 1)  # the heading line itself, not a substring
        self.assertEqual(b.count("conventions-writing-tests:"), 1)
        self.assertIn("## After\n\nkept", b)
        self.assertNotIn("`conventions-writing-tests`: x.", b)

    def test_real_template_block_has_one_skills_list(self):
        src = load_source(REPO)
        b = render_block(src, COMMIT)
        self.assertEqual(b.split("\n").count("## Skills"), 1)  # the heading line itself, not a substring
        for s in src.skills:
            self.assertEqual(b.count(f"conventions-{s.name}:"), 1, s.name)

    def test_same_content_new_commit_leaves_file_unchanged(self):
        self.md.write_bytes(b"Top\r\n")
        write_block(self.md, render_block(self.source, "aaaaaaa"))
        before = self.md.read_bytes()
        mtime = self.md.stat().st_mtime_ns
        write_block(self.md, render_block(self.source, "bbbbbbb"))
        self.assertEqual(self.md.read_bytes(), before)
        self.assertEqual(self.md.stat().st_mtime_ns, mtime)
        self.assertEqual(self.check(), [])

    def test_changed_content_rewrites_marker(self):
        write_block(self.md, render_block(self.source, "aaaaaaa"))
        (self.tmp / "plugins/conventions/core.md").write_text(CORE + "Extra.\n")
        write_block(self.md, render_block(load_source(self.tmp), "bbbbbbb"))
        self.assertIn("commit=bbbbbbb", self.md.read_text())

    def test_block_body_hash(self):
        self.assertIsNone(block_body_hash(self.md))
        self.md.write_text("no block\n")
        self.assertIsNone(block_body_hash(self.md))
        write_block(self.md, self.block)
        want = re.search(r"sha256=([0-9a-f]{64})", self.block).group(1)
        self.assertEqual(block_body_hash(self.md), want)
        self.md.write_bytes(self.md.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(block_body_hash(self.md), want)

    def test_write_refuses_block_without_markers(self):
        for bad in ("just text\n", "<!-- conventions:begin commit=abcdefa sha256=" + "a" * 64 + " -->\nx\n"):
            with self.assertRaises(ValueError):
                write_block(self.md, bad)
        self.assertFalse(self.md.exists())

    def test_write_leaves_no_temp_files(self):
        write_block(self.md, self.block)
        write_block(self.md, render_block(self.source, "ccccccc"))
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith(".agents-block-")], [])

    def test_marker_matches_shell_version(self):
        fixture = REPO / "tests" / "fixtures" / "agents_shell_block.md"
        shutil.copy(fixture, self.md)
        self.assertEqual(self.check(), [])
        before = self.md.read_bytes()
        # a hand edit of the shell-written block is caught
        self.md.write_bytes(before.replace(b"Never commit secrets", b"Commit secrets"))
        self.assertTrue(any("edited by hand" in e for e in self.check()))
        # and the new writer replaces the shell block, keeping the text around it
        self.md.write_bytes(before)
        write_block(self.md, self.block)
        data = self.md.read_bytes()
        self.assertTrue(data.startswith(b"Project rules above.\n"))
        self.assertTrue(data.endswith(b"\nProject text below.\n"))
        self.assertEqual(self.check(), [])


if __name__ == "__main__":
    unittest.main()

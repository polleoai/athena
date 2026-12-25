"""kb lint's copies and its undo at the edges (review 5, 12-23): two sources of one post, linked
folders, a check that was stopped, purge, and a step that can't be undone.

prebook-scans: bin/lib/_lint_body.py bin/lib/snapshot.py bin/lib/safe_write.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lint_trash_undo import FM, LONG, RAW, ROOT, WP, LintTrash as _Base, page, raw  # noqa: E402

KEEP = {"ATHENA_LINT_KEEP": "1"}


class Vault(unittest.TestCase):
    setUp, put, run_kb = _Base.setUp, _Base.put, _Base.run_kb

    def files(self):
        """Every file of the vault, by its real place, but Athena's own folders."""
        return {p.relative_to(self.kb).as_posix(): p.read_bytes() for p in self.kb.rglob("*") if p.is_file() and not p.is_symlink()
                and p.relative_to(self.kb).parts[0] not in (".kb-trash", ".athena")}

    def settle(self):
        for _ in range(3):
            self.run_kb("lint", **KEEP)
        shutil.rmtree(self.kb / ".kb-trash", ignore_errors=True)

    def held(self, words):
        t = self.kb / ".kb-trash"
        return [p for p in t.rglob("*") if p.is_file() and words.encode() in p.read_bytes()] if t.exists() else []

    def step(self, code):
        """Runs lines on the write layer as lint does: root, k (keep_copies) and w (safe_write)."""
        head = ("import sys, os; sys.path.insert(0, sys.argv[2]); import snapshot, safe_write as w; root = sys.argv[1]\n"
                "k = snapshot.keep_copies(root, 'lint', undo=True); P = lambda r: os.path.join(root, r)\n")
        return subprocess.run([sys.executable, "-c", head + code, str(self.kb), str(ROOT / "bin/lib")], capture_output=True, text=True)


class Undo(Vault):
    def test_two_sources_of_one_post(self):
        for name, body in (("tweet", LONG), ("x-com-someone-status-1234567890", "thin")):
            self.put(f"{RAW}/{name}.md", raw("A post", "https://x.com/someone/status/1234567890", f"![p](../../assets/{name}/1.png)\n\n{body}"))
            self.put(f"raw/assets/{name}/1.png", name.encode())
        self.run_kb("delete", "Keep", "--yes")
        before = self.files()
        self.run_kb("lint")
        self.assertNotEqual(self.files(), before, "the case no longer shows anything")
        r = self.run_kb("undo", "--yes")
        self.assertEqual((r.returncode, self.files()), (0, before), r.stdout)
        self.assertEqual(self.run_kb("undo", "--yes").returncode, 0)
        self.assertTrue((self.kb / WP / "Keep.md").exists())

    def test_a_step_that_cannot_be_undone_never_blocks_the_ones_before_it(self):
        bad = {"started": lambda b, m: m.update(status="started"), "a file where a copy was": lambda b, m: (shutil.rmtree(b / "deleted"), (b / "deleted").symlink_to(self.kb.parent)),
               "no list": lambda b, m: m.clear()}
        for name, spoil in bad.items():
            with self.subTest(name):
                self.put(f"{WP}/First.md", page("First", "https://example.com/first"))
                self.put(f"{WP}/Second.md", page("Second", "https://example.com/second"))
                self.run_kb("delete", "First", "--yes")
                time.sleep(0.01)
                self.run_kb("delete", "Second", "--yes")
                last = sorted((self.kb / ".kb-trash").glob("2*"))[-1]
                m = json.loads((last / "manifest.json").read_text())
                spoil(last, m)
                (last / "manifest.json").write_text(json.dumps(m))
                before = self.files()
                r = self.run_kb("undo", "--yes")
                if r.returncode:
                    self.assertIn("kb undo --skip", r.stdout)
                    self.assertEqual(self.files(), before)
                    show = self.run_kb("undo", "--skip", "--show").stdout
                    self.assertIn("Last operation:", show)
                    r = self.run_kb("undo", "--skip", "--yes")
                    self.assertEqual((r.returncode, self.files()), (0, before), r.stdout)
                    self.run_kb("undo", "--yes")
                elif not (self.kb / WP / "First.md").exists():
                    self.run_kb("undo", "--yes")
                self.assertTrue((self.kb / WP / "First.md").exists())

    def test_an_older_kind_of_batch_that_undo_cannot_finish(self):
        """The plugin's own, up to 1.9: what couldn't go back stays, and so the next undo meets it again."""
        self.run_kb("delete", "Keep", "--yes")
        b = self.kb / ".kb-trash/29991231T235959_kb-remove"
        (b / ".kb-trash").mkdir(parents=True)
        (b / ".kb-trash/x.md").write_text("no place in the vault")
        out = self.run_kb("undo", "--yes").stdout
        self.assertIn("kb undo --skip", out)
        self.assertEqual(self.run_kb("undo", "--skip", "--yes").returncode, 0)
        self.run_kb("undo", "--yes")
        self.assertTrue((self.kb / WP / "Keep.md").exists())

    def test_undo_says_what_it_will_take_back(self):
        self.put("wiki/insights/Contact.md", FM.format("Contact", "insight", "see [[Nowhere At All]]"))
        self.run_kb("lint")
        before = self.files()
        out = self.run_kb("undo", "--show").stdout
        self.assertRegex(out, r"Last operation: kb lint: [\s\S]*Files: [1-9]")
        self.assertEqual(self.files(), before, "it only says it")

    def test_a_linked_folder(self):
        for args in ((WP, "wiki/linked"), ("wiki/insights", "wiki/topics/own")):
            with self.subTest(args):
                (self.kb / args[1]).symlink_to(self.kb / args[0], target_is_directory=True)
                self.put(f"{args[0]}/Note.md", FM.format("Note", "insight", "- [[Not Yet Written]] ask Dora\n- **URL:** x\n\nsee [[Nowhere]]").replace('tags: ["llm"]', "tags: [astronomy, botany, chess, dancing]"))
                self.put(f"{args[0]}/Empty.md", "")
                before = self.files()
                self.run_kb("lint")
                self.assertNotEqual(self.files(), before)
                r = self.run_kb("undo", "--yes")
                now = self.files()
                self.assertEqual([k for k in set(now) | set(before) if now.get(k) != before.get(k)], [], r.stdout)

    def test_a_step_of_another_command_in_a_linked_folder(self):
        """kb merge names a page by the way it was given; lint's own copy by its real place."""
        (self.kb / "wiki/linked").symlink_to(self.kb / WP, target_is_directory=True)
        before = self.files()
        r = self.step("hook, w.before_change = w.before_change, None\nsnapshot.snapshot_files(root, [], [P('wiki/linked/Keep.md')], operation='merge')\n"
                      "w.write_text(root, P('%s/Keep.md'), 'merged'); w.before_change = hook\nk.absorb(); w.write_text(root, P('%s/Keep.md'), 'then lint')" % (WP, WP))
        self.assertEqual(r.stderr, "")
        held = [p.relative_to(self.kb / ".kb-trash").as_posix().split("/", 2)[2] for p in (self.kb / ".kb-trash").rglob("Keep.md")]
        self.assertEqual(held, [f"{WP}/Keep.md"], "one name for one file")
        self.run_kb("undo", "--yes")
        self.assertEqual(self.files(), before)

    def test_a_page_that_is_a_link(self):
        self.put(".notes/Real.md", FM.format("Real", "insight", "see [[Nowhere At All]], my own words"))
        (self.kb / "wiki/insights/Real.md").symlink_to("../../.notes/Real.md")
        self.put("wiki/insights/Hub.md", FM.format("Hub", "topic", "words"))
        self.put("wiki/format/webpages/target.txt", FM.format("Sub", "topic", "words"))
        (self.kb / WP / "Sub.md").symlink_to("target.txt")
        before = self.files()
        self.run_kb("lint")
        self.assertNotEqual(self.files(), before)
        self.assertTrue(self.held("my own words"))
        self.assertTrue((self.kb / WP / "Sub.md").exists(), "a relative link leads nowhere from another folder")
        self.run_kb("undo", "--yes")
        self.assertEqual(self.files(), before)


class Copies(Vault):
    def test_what_the_user_writes_around_a_list(self):
        self.settle()
        c = self.kb / "wiki/topics/_Contents.md"
        clean = c.read_text()
        for env in (KEEP, {}):
            with self.subTest(**env):
                shutil.rmtree(self.kb / ".kb-trash", ignore_errors=True)
                c.write_text(clean + "\n## Connections\n\n- [[Not Yet Written]] ask Dora about the budget\n")
                self.run_kb("lint", **env)
                self.assertTrue("ask Dora about the budget" in c.read_text() or self.held("ask Dora about the budget"))

    def test_a_line_inside_the_list(self):
        """It goes at the next lint, as the region says; but a copy is kept."""
        self.settle()
        c = self.kb / WP / "_Contents.md"
        clean = c.read_text()
        self.assertIn("- [[Keep]]\n", clean)
        ways = {"a line of its own": clean.replace("- [[Keep]]\n", "- [[Keep]]\nask Dora about the budget\n"),
                "after a link": clean.replace("- [[Keep]]\n", "- [[Keep]] ask Dora about the budget\n"),
                "indented": clean.replace("- [[Keep]]\n", "- [[Keep]]\n  ask Dora about the budget\n"),
                "below a list without its end": clean.replace(clean[clean.rindex("<!--"):], "") + "\nask Dora about the budget\n\n" + clean[clean.index("<!--"):]}
        for name, text in ways.items():
            for env in (KEEP, {}):
                with self.subTest(name, **env):
                    shutil.rmtree(self.kb / ".kb-trash", ignore_errors=True)
                    c.write_text(text)
                    self.run_kb("lint", **env)
                    self.assertTrue("ask Dora about the budget" in c.read_text() or self.held("ask Dora about the budget"))

    def test_a_list_alone_leaves_nothing_behind(self):
        self.settle()
        self.put("wiki/topics/New One.md", FM.format("New One", "topic", LONG))
        self.run_kb("lint", **KEEP)
        self.run_kb("lint", **KEEP)
        self.assertEqual([p for p in (self.kb / ".kb-trash").rglob("_Contents.md")] if (self.kb / ".kb-trash").exists() else [], [])

    def test_purge_clears_them(self):
        self.put("wiki/insights/Contact.md", FM.format("Contact", "insight", "see [[Nowhere At All]]"))
        self.run_kb("lint", **KEEP)
        d = next((self.kb / ".kb-trash/.undone").glob("*_before-lint"))
        self.assertEqual([p.name for p in (self.kb / ".kb-trash").glob("2*")], [], "only .undone/ is there")
        self.run_kb("purge")
        self.assertTrue(d.exists(), "too new")
        m = json.loads((d / "manifest.json").read_text())
        (d / "manifest.json").write_text(json.dumps({**m, "undone_at": "2026-10-01 00:00:00"}))
        self.run_kb("purge")
        self.assertFalse(d.exists())

    def test_every_way_of_writing_and_every_folder(self):
        self.put("inbox/notes.txt", "mine")
        self.put("projects/plan/index.md", "mine")
        self.put("other/file.md", "x")
        before = self.files()
        r = self.step("w.write_text(root, P('inbox/notes.txt'), 'a'); w.copy(root, P('other/file.md'), P('projects/plan/index.md')); w.write_text(root, P('index.md'), 'b')\n"
                      "w.write_bytes(root, P('other/file.md'), b'c'); w.rmtree(root, P('raw/webpages')); w.rename(root, P('%s/Keep.md'), P('%s/Kept.md'))\n" % (WP, WP))
        self.assertEqual(r.stderr, "")
        self.assertNotEqual(self.files(), before)
        m = json.loads(next((self.kb / ".kb-trash").glob("*_lint/manifest.json")).read_text())
        self.assertEqual(m["after"]["index.md"], __import__("hashlib").sha256(b"b").hexdigest(), "so undo can tell a later edit")
        self.assertEqual(self.run_kb("undo", "--yes").returncode, 0)
        self.assertEqual(self.files(), before)

    def test_only_the_letter_case_of_a_name(self):
        before = sorted(os.listdir(self.kb / WP))
        self.assertEqual(self.step("w.rename(root, P('%s/Keep.md'), P('%s/KEEP.md'))" % (WP, WP)).stderr, "")
        self.assertIn("KEEP.md", os.listdir(self.kb / WP))
        self.run_kb("undo", "--yes")
        self.assertEqual(sorted(os.listdir(self.kb / WP)), before)

    def test_a_copy_that_is_not_the_same_stops_the_change(self):
        before = self.files()
        r = self.step("snapshot._put = lambda out, data: out.write(data[:9])\nw.write_text(root, P('%s/Keep.md'), 'x')" % WP)
        self.assertIn("is not the same as the file", r.stderr)
        self.assertEqual(self.files(), before)
        self.assertEqual([p for p in (self.kb / ".kb-trash").rglob("Keep.md")], [], "no half copy under the page's name")

    def test_stopped_at_any_point(self):
        """Killed while it copies, after a rename, while it writes its list: undo gives back what there was."""
        ways = {"while it copies": "w.write_text(root, P('{w}/Keep.md'), 'x')\nsnapshot._put = lambda out, data: (out.write(data[:9]), out.flush(), os._exit(9))\nw.write_text(root, P('index.md'), 'x')",
                "after a rename": "w.rename(root, P('{w}/Keep.md'), P('{w}/Kept.md')); w.write_text(root, P('wiki/insights/New.md'), 'n'); os._exit(9)",
                "while it finishes": "w.write_text(root, P('index.md'), 'x'); w.remove(root, P('{w}/Keep.md'))\nk._manifest = lambda *a, **b: os._exit(9)\nk.close()",
                "disk full while it finishes": "w.write_text(root, P('index.md'), 'x'); w.remove(root, P('{w}/Keep.md'))\ndef full(*a, **b): raise OSError('No space left on device')\nk._manifest = full\nk.close()"}
        for name, code in ways.items():
            with self.subTest(name):
                shutil.rmtree(self.kb / ".kb-trash", ignore_errors=True)
                before = self.files()
                r = self.step(code.replace("{w}", WP))
                self.assertNotIn("Traceback", r.stderr)
                self.assertNotEqual(self.files(), before)
                r = self.run_kb("undo", "--yes")
                self.assertEqual((r.returncode, self.files()), (0, before), r.stdout)

    def test_a_check_nobody_typed_clears_no_tags(self):
        # With its own Keywords list: else lint adds one, and the tags are in the text.
        r = self.put(f"{WP}/Tags.md", page("Tags", "https://example.com/tags", body=LONG + "\n\n## Keywords\n\n[[Keep]]").replace('tags: ["llm"]', "tags: [astronomy, botany, chess, dancing]"))
        self.run_kb("lint", **KEEP)
        self.assertIn("dancing", (self.kb / r).read_text())
        self.run_kb("lint")
        self.assertNotIn("dancing", (self.kb / r).read_text(), "a typed lint no longer does it: the case shows nothing")


if __name__ == "__main__":
    unittest.main()

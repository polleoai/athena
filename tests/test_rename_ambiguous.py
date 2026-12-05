"""athena-26: `kb rename` refuses a name that more than one page has.

Witnessed 12-02: wiki/topics/Claude Code.md and wiki/keywords/Claude Code.md.
`kb rename "Claude Code" --to X` took whichever page the glob met first and
rewrote every [[Claude Code]] link in the KB to X, so ~110 links meaning the
topic could have been repointed at the keyword index. Which page a bare
[[name]] means is not knowable from the name, so the rename must stop before
it touches anything and name the pages that share it.

Invariants:
  * two or more wiki pages with the requested filename -> exit non-zero, both
    paths listed, every wiki file byte-for-byte unchanged, nothing in trash;
  * a unique name still renames, links included, [[name|label]] too, and every
    file it rewrites is in the undo snapshot;
  * naming the page by its path renames that page only: links by its path
    follow, bare [[name]] links stay with the page that keeps the name, and no
    redirect stub recreates the clash;
  * every other command that acts on a page or hub by name (remove, merge,
    move, attach, detach, ungroup, refresh-wiki) refuses a shared name the
    same way: same root cause, the first glob match.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))
from ambiguous_vault import AmbiguousVault  # noqa: E402


class RenameAmbiguous(AmbiguousVault):
    def test_a_shared_name_is_refused_untouched(self):
        before = self.files()
        r = self.run_kb("rename", "Claude Code", "--to", "Claude Code (keyword index)", "--yes")
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("wiki/topics/Claude Code.md", out, "names every page sharing the name")
        self.assertIn("wiki/keywords/Claude Code.md", out, "names every page sharing the name")
        self.assertEqual(self.files(), before, "no page renamed, no link rewritten")
        self.assertEqual(self.trash(), [], "nothing trashed")

    def test_names_differing_only_in_case_are_shared(self):
        # Obsidian resolves [[web: solo]] and [[Web: Solo]] to the same page.
        (self.kb / "wiki" / "topics" / "web: solo.md").write_text("---\ntitle: \"web: solo\"\n---\n\nx\n",
                                                                  encoding="utf-8")
        before = self.files()
        r = self.run_kb("rename", "Web: Solo", "--to", "Web: Alone", "--yes")
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("wiki/topics/web: solo.md", out)
        self.assertIn("wiki/webpages/Web: Solo.md", out)
        self.assertEqual(self.files(), before)

    def test_a_path_renames_that_page_only(self):
        w = self.kb / "wiki"
        topic = (w / "topics" / "Claude Code.md").read_bytes()
        r = self.run_kb("rename", "wiki/keywords/Claude Code", "--to", "Claude Code (keyword index)", "--yes")
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertTrue((w / "keywords" / "Claude Code (keyword index).md").exists(), out)
        self.assertFalse((w / "keywords" / "Claude Code.md").exists(), "no redirect stub brings the clash back")
        self.assertEqual((w / "topics" / "Claude Code.md").read_bytes(), topic, "the other page is untouched")
        self.assertIn("[[Claude Code]]", (w / "webpages" / "Web: Linker.md").read_text(encoding="utf-8"),
                      "bare links stay with the page that keeps the name")
        self.assertIn("[[wiki/keywords/Claude Code (keyword index)|the index]]",
                      (w / "webpages" / "Web: ByPath.md").read_text(encoding="utf-8"), "a link by path follows")
        self.assertEqual(len([p for p in self.files() if p.endswith("/Claude Code.md")]), 1)

    def test_a_path_outside_wiki_is_refused(self):
        before = self.files()
        for bad in ("../CLAUDE", "raw/whatever", "wiki/../CLAUDE"):
            with self.subTest(bad=bad):
                r = self.run_kb("rename", bad, "--to", "Elsewhere", "--yes")
                self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.files(), before)
        self.assertTrue((self.kb / "CLAUDE.md").exists())


if __name__ == "__main__":
    unittest.main()

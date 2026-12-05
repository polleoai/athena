"""athena-26: a rename by a unique name still renames, and undo puts back every link.

The rename now finds links through one list of targets (its bare name, its
vault path, each with or without a |label). Before, a page linking only as
[[name|label]] was rewritten but left out of the undo snapshot, so `kb undo`
restored the page name and not that link. Split from test_rename_ambiguous.py
so each fits the Max's 60 s light run.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))
from ambiguous_vault import AmbiguousVault  # noqa: E402


class RenameLinks(AmbiguousVault):
    def test_a_unique_name_still_renames_with_its_links(self):
        r = self.run_kb("rename", "Web: Solo", "--to", "Web: Alone", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        w = self.kb / "wiki" / "webpages"
        self.assertTrue((w / "Web: Alone.md").exists())
        self.assertIn("[[Web: Alone]]", (w / "Web: Points.md").read_text(encoding="utf-8"))
        self.assertIn("[[Web: Alone|that one]]", (w / "Web: Labels.md").read_text(encoding="utf-8"))
        points = (w / "Web: Points.md").read_text(encoding="utf-8")
        self.assertIn("[[Web: Alone#Part|its part]]", points, "a heading link follows the rename")
        self.assertIn("[[Web: Alone#Part]]", points)
        self.assertNotIn("Web: Solo", points)

    def test_undo_restores_every_rewritten_link(self):
        before = self.files()
        self.assertEqual(self.run_kb("rename", "Web: Solo", "--to", "Web: Alone", "--yes").returncode, 0)
        r = self.run_kb("undo", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.files(), before, "a [[name|label]] link is snapshotted, so undo puts it back")


    def test_a_new_name_taken_in_another_case_is_refused(self):
        before = self.files()
        r = self.run_kb("rename", "Web: Solo", "--to", "web: points", "--yes")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already exists", r.stdout + r.stderr)
        self.assertEqual(self.files(), before)


    def test_a_case_only_rename_keeps_the_page(self):
        # On a case-insensitive disk the old name's redirect stub IS the renamed
        # file; writing it wiped the page (review round 2).
        # Where webpage pages live, and where the stub is written.
        w = self.kb / "wiki" / "format" / "webpages"
        w.mkdir(parents=True)
        (w / "Web: Case.md").write_text('---\ntitle: "Web: Case"\nsource_type: "webpage"\n---\n\nThe body.\n',
                                        encoding="utf-8")
        r = self.run_kb("rename", "Web: Case", "--to", "Web: CASE", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Web: CASE.md", [p.name for p in w.iterdir()])
        text = (w / "Web: CASE.md").read_text(encoding="utf-8")
        self.assertIn("The body.", text, "the page survives")
        self.assertNotIn("redirect: true", text)


if __name__ == "__main__":
    unittest.main()

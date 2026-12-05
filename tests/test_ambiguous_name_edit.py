"""athena-26: remove, merge and move refuse a page name two pages share.

Same root cause as `kb rename` (test_rename_ambiguous.py): each took the first
wiki page the glob met with that name. They now go through page_lookup, which
names every page sharing it and stops before anything is touched. Split from
one file so each fits the Max's 60 s light run.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))
from ambiguous_vault import AmbiguousVault  # noqa: E402


class RemoveMergeMove(AmbiguousVault):
    def test_a_shared_name_is_refused_untouched(self):
        cases = {
            "remove": ["remove", "Claude Code", "--yes"],
            "merge": ["merge", "Claude Code", "Web: Solo", "--yes"],
            "move": ["move", "Claude Code", "--into", "Web: Solo"],
            "move into a shared hub": ["move", "Web: Solo", "--into", "Claude Code"],
            "merge into a taken name": ["merge", "Web: Solo", "Web: Points", "--into", "Claude Code", "--yes"],
        }
        for what, argv in cases.items():
            with self.subTest(what=what):
                self.setUp()  # a fresh vault per case: one command's damage must not mask the next
                before = self.files()
                r = self.run_kb(*argv)
                out = r.stdout + r.stderr
                self.assertNotEqual(r.returncode, 0, out)
                self.assertIn("wiki/topics/Claude Code.md", out)
                self.assertIn("wiki/keywords/Claude Code.md", out)
                self.assertEqual(self.files(), before, f"{what} changed nothing")
                self.assertEqual(self.trash(), [], f"{what} trashed nothing")


if __name__ == "__main__":
    unittest.main()

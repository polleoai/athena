"""The vendored #249 oracle sees the markdown shapes #251's guard refuses.

tests/fixtures/obsidian_exec.py is the red-team inertness oracle, vendored (never edited
here). The #251 security reviews found five shapes it read as inert though
Obsidian renders them live; its upstream fixed them in cacdef4. These cases pin
that this repo's copy is that one: through tests/fixtures/inert_check.py
(Athena's wrapper, as the JS tests and the Chromium tests call it) each is
found live.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
import inert_check  # noqa: E402

VENDORED_FROM = "cacdef4"

LIVE = {
    # A fence opened in a blockquote or list item closes when the container ends.
    "fence-in-quote": "> ```\n[[Planted]] and evil:: 1\n```",
    "fence-indented-in-list": "- a\n  ```\n[[Planted]]\n  ```",
    # Only spaces or tabs may follow a closing fence; NBSP makes it content.
    "closer-with-nbsp": "```\nx\n``` \nhidden\n```\n[[Planted]]\n```",
    # A code span runs across lines; its line ending is a space, then JS trim().
    "span-across-lines-query": "text `\n= this.file.name` text",
    # A backslash-escaped backtick opens no span.
    "escaped-backtick-span": "\\`[[Planted]] and <iframe src=x>`",
    # HTML, $$ and %% blocks hold a fence-like line and end before it closes.
    "html-comment-block": "<!--\n```\n-->\n[[Planted]]\n```",
    "math-block": "$$\n```\n$$\n[[Planted]]\n```",
    "obsidian-comment-block": "%%\n```\n%%\n[[Planted]]\n```",
}

INERT = {
    "fenced": "```\n[[not a link]] k:: v\n```",
    "escaped": "See \\[\\[Planted\\]\\] and evil:\\: 1",
    "code-span": "Run ` npm test ` now",
}


class VendoredOracle(unittest.TestCase):
    def test_vendored_from_the_fixed_commit(self):
        head = (ROOT / "tests" / "fixtures" / "obsidian_exec.py").read_text(encoding="utf-8").splitlines()[0]
        m = re.search(r"Vendored from the red-team oracle ([0-9a-f]{7,40})", head)
        self.assertTrue(m, head)
        self.assertTrue(m.group(1).startswith(VENDORED_FROM), head)

    def test_the_251_shapes_are_live(self):
        for k, md in LIVE.items():
            with self.subTest(k=k):
                self.assertTrue(inert_check.problems(md), f"the oracle reads {k} as inert:\n{md}")

    def test_inert_text_stays_inert(self):
        for k, md in INERT.items():
            with self.subTest(k=k):
                self.assertEqual(inert_check.problems(md), [])


if __name__ == "__main__":
    unittest.main()

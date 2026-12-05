"""athena-29 H2: the Slides auto-embed adds missing slides and keeps everything else.

kb lint embeds a capture-deep carousel's slides (`![View image](...)` in the
raw) as a `## Slides` section on the wiki page. When a slide was missing it
replaced the whole section, `## Slides` to the next `## `, with a fresh list,
so a `### My take` and its notes under the slides were lost (sweep, 12-03).

Invariants:
  * missing slide embeds are added, in the raw's order, at the top of the
    section; every other line of the section (notes, ### headings) is kept;
  * a second lint run changes nothing.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = "raw/webpages/artifacts/deck.md"
SLIDES = [f"assets/deck/s{i}.png" for i in range(3)]
PAD = "\n\nPadding so the raw is not a thin orphan for lint's other checks. " * 8


class SlidesKeepNotes(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-29-slides-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "raw/assets/deck", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        for s in SLIDES:
            (self.kb / "raw" / s).write_bytes(b"\x89PNG")
        (self.kb / RAW).write_text('---\ntitle: "Deck"\nsource: "https://linkedin.com/posts/x-123"\n---\n\n# Deck\n\n'
                                   + "\n".join(f"![View image](../../{s})" for s in SLIDES) + PAD, encoding="utf-8")
        self.page = self.kb / "wiki/format/webpages/LinkedIn: Deck.md"
        self.page.write_text(
            f'---\ntitle: "LinkedIn: Deck"\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "https://linkedin.com/posts/x-123"\n'
            'date_added: 2026-12-01\ntags: [webpage]\nrelated: []\nsummary: "s"\n---\n'
            f"[Source](https://linkedin.com/posts/x-123) · [[{RAW}|Local Copy]]\n\n## Key Findings\n\n- one\n\n"
            f"## Slides\n\n![[raw/{SLIDES[0]}]]\n\n### My take\n\nMY NOTE about slide two.\n\n"
            "## Connections\n\n- none\n", encoding="utf-8")
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))

    def lint(self):
        return subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb, capture_output=True,
                              text=True, timeout=120, stdin=subprocess.DEVNULL,
                              env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})

    def test_missing_slides_added_notes_kept_second_run_unchanged(self):
        self.lint()
        text = self.page.read_text(encoding="utf-8")
        for s in SLIDES:
            self.assertIn(f"![[raw/{s}]]", text)
        self.assertIn("### My take\n\nMY NOTE about slide two.", text)
        self.assertEqual(text.count("## Slides"), 1)
        sec = text[text.index("## Slides"):text.index("## Connections")]
        self.assertLess(sec.index(f"![[raw/{SLIDES[2]}]]"), sec.index("### My take"), "slides first, in order")
        self.lint()
        self.assertEqual(self.page.read_text(encoding="utf-8"), text, "a second lint run changes nothing")


    def test_resized_slides_are_ours_and_keep_their_size(self):
        text = self.page.read_text(encoding="utf-8").replace(
            f"## Slides\n\n![[raw/{SLIDES[0]}]]\n",
            f"## Slides\n\n![[raw/{SLIDES[0]}|400]]\n![[raw/{SLIDES[2]}|400]]\n")
        self.page.write_text(text, encoding="utf-8")
        self.lint()
        out = self.page.read_text(encoding="utf-8")
        for s_ in SLIDES:
            self.assertEqual(out.count(f"![[raw/{s_}"), 1, f"{s_} embedded once")
        self.assertIn(f"![[raw/{SLIDES[0]}|400]]", out, "the user's size is kept")
        sec = out[out.index("## Slides"):out.index("## Connections")]
        self.assertLess(sec.index(SLIDES[0]), sec.index(SLIDES[1]))
        self.assertLess(sec.index(SLIDES[1]), sec.index(SLIDES[2]))
        self.assertIn("### My take\n\nMY NOTE about slide two.", out)


    def test_a_slide_embedded_twice_keeps_both_lines(self):
        text = self.page.read_text(encoding="utf-8").replace(
            f"## Slides\n\n![[raw/{SLIDES[0]}]]\n",
            f"## Slides\n\n![[raw/{SLIDES[0]}]]\n![[raw/{SLIDES[0]}|200]]\n")
        self.page.write_text(text, encoding="utf-8")
        self.lint()
        out = self.page.read_text(encoding="utf-8")
        self.assertIn(f"![[raw/{SLIDES[0]}|200]]", out, "a line the fixer did not write is never dropped")
        self.assertEqual(out.count(f"![[raw/{SLIDES[1]}]]"), 1)


if __name__ == "__main__":
    unittest.main()

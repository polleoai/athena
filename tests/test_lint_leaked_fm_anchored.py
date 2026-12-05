"""athena-29 H3: lint #48 strips only the raw frontmatter leaked under the Source line.

A raw's frontmatter sometimes leaked into a wiki body right after the Source
line; #48 cleans that up. It searched the whole body for "---, 2+ key: value
lines, ---", so a YAML example inside a code fence was deleted, one block per
run (a page with two examples changed on every run), and it collapsed blank
lines page-wide, inside code too (sweep, 12-03).

Invariants:
  * a block right under the Source line (blank lines aside) is stripped;
  * the same shape anywhere else, fenced or not, is left alone;
  * #48 changes nothing else, and a second run changes nothing.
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
RAW = "raw/webpages/artifacts/p.md"
FM = (f'---\ntitle: "Web: P"\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "https://e.com/p"\n'
      'date_added: 2026-12-01\ntags: [webpage]\nrelated: []\nsummary: "s"\n---\n')
SRC = f"[Source](https://e.com/p) · [[{RAW}|Local Copy]]\n"
LEAK = '---\ntitle: "P"\nsource: "https://e.com/p"\nclipped_via: "kb-capture"\n---\n'
FENCED = ("## Methods / Architecture\n\n```yaml\n---\ntitle: x\ntags: y\n---\n```\n\n\n\n"
          "```yaml\n---\nname: a\nkind: b\n---\n```\n\n")
TAIL = "## Key Findings\n\n- one\n\n## Connections\n\n- none\n"
PAD = "\n\nPadding so lint's thin-raw checks leave the raw alone. " * 8


class LeakedFrontmatter(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-29-fm48-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        for name in ("leaky", "fenced"):  # one raw per page: a shared raw is another check's business
            (self.kb / f"raw/webpages/artifacts/{name}.md").write_text(
                f'---\ntitle: "{name}"\nsource: "https://e.com/{name}"\n---\n\n# {name}\n{PAD}', encoding="utf-8")
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        self.leaky = self.kb / "wiki/format/webpages/Web: Leaky.md"
        self.fenced = self.kb / "wiki/format/webpages/Web: Fenced.md"
        def page(name):
            return (FM.replace("Web: P", f"Web: {name.title()}").replace(RAW, f"raw/webpages/artifacts/{name}.md")
                    .replace("https://e.com/p", f"https://e.com/{name}"),
                    SRC.replace(RAW, f"raw/webpages/artifacts/{name}.md").replace("https://e.com/p", f"https://e.com/{name}"))
        fm, src = page("leaky")
        self.leaky.write_text(fm + src + "\n" + LEAK + "\n" + TAIL, encoding="utf-8")
        # a leak-shaped block under a later Local Copy link (a Connections bullet) is not the leak
        self.later = self.kb / "wiki/format/webpages/Web: Later.md"
        (self.kb / "raw/webpages/artifacts/later.md").write_text(
            f'---\ntitle: "later"\nsource: "https://e.com/later"\n---\n\n# later\n{PAD}', encoding="utf-8")
        fm2, src2 = page("later")
        self.later.write_text(fm2 + "\n" + src2 + "\n" + LEAK + "\n## Key Findings\n\n- one\n\n## Connections\n\n"
                              "- [[raw/webpages/artifacts/leaky.md|Local Copy]] of a neighbour\n\n" + LEAK + "\n", encoding="utf-8")
        fm, src = page("fenced")
        self.fenced.write_text(fm + src + "\n" + FENCED + TAIL, encoding="utf-8")

    def lint(self):
        subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb, capture_output=True,
                       text=True, timeout=120, stdin=subprocess.DEVNULL,
                       env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})

    def test_only_the_leak_under_the_source_line_goes(self):
        self.lint()
        leaky = self.leaky.read_text(encoding="utf-8")
        self.assertNotIn('clipped_via: "kb-capture"', leaky)
        fenced = self.fenced.read_text(encoding="utf-8")
        self.assertIn("```yaml\n---\ntitle: x\ntags: y\n---\n```", fenced)
        self.assertIn("```yaml\n---\nname: a\nkind: b\n---\n```", fenced)
        # (Other checks, e.g. #20, still collapse blank-line runs page-wide: athena-30, not #48.)
        later = self.later.read_text(encoding="utf-8")
        self.assertEqual(later.count('clipped_via: "kb-capture"'), 1, "the leak under the Source line goes, even "
                         "after a blank first line; the one under a Connections link stays")
        self.assertLess(later.index("## Connections"), later.index('clipped_via: "kb-capture"'))
        self.lint()
        self.assertEqual(self.fenced.read_text(encoding="utf-8"), fenced, "a second run changes nothing")
        self.assertEqual(self.leaky.read_text(encoding="utf-8"), leaky)
        self.assertEqual(self.later.read_text(encoding="utf-8"), later)


if __name__ == "__main__":
    unittest.main()

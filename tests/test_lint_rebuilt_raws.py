"""athena-26: kb lint keeps reporting raws that are a copy of their wiki page.

When a page's raw is missing, lint #15e writes a stand-in raw from the wiki
page's own text so the page keeps a Local Copy. It says so once ("Fixed N:
Missing raw files") and never again, so the stand-in sits in raw/ as if it
were the source: 12-02, two X posts by @gengdaJ held their own wiki summary
instead of the tweet, found only by reading them. 13 such raws were in the
vault (9 labelled `capture_note: "rebuilt by kb lint ..."`, 4 older ones in the
pre-frontmatter "# Title / - **URL:** / - **Captured:** / ## Content" shape).

Invariants:
  * #56 reports every raw that is a lint rebuild, either shape, with its
    source URL, on every run until a capture replaces it; report-only;
  * a real capture is not reported, even one that mentions "Captured:";
  * check() runs only when it found something (#239 parity).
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
sys.path.insert(0, str(ROOT / "bin" / "lib"))
import raw_rebuilds  # noqa: E402

URL_A = "https://x.com/gengdaJ/status/2049437572959744222"
URL_B = "https://github.com/trailofbits/claude-code-skills"
PAD = "\n\nPadding so the raw clears lint's thin-orphan threshold. " * 8

LEGACY = (f"# X: 逸尘\n\n- **URL:** {URL_A}\n- **Captured:** 2026-06-26\n\n## Content\n\n---\n"
          f'title: "X: 逸尘"\nraw_path: "raw/webpages/artifacts/x-com-gengdaj-status-2049437572959744222.md"\nsummary: "s"\n---\n\n## Key Findings\n\n- a{PAD}')
LABELLED = (f'---\ntitle: "GitHub: claude-code-skills"\nsource: "{URL_B}"\ncaptured: "2026-06-01"\n'
            f'capture_note: "rebuilt by kb lint from the wiki page (its raw was missing)"\n---\n\n'
            f"# GitHub: claude-code-skills\n\n## Content\n\n## Key Findings\n\n- b{PAD}")
REAL = (f'---\ntitle: "A post"\nsource: "https://x.com/a/status/1"\n---\n# A post\n\n## Content\n\n'
        f"Release notes.\n\n- **Captured:** in the wild, a line like this is just text.{PAD}")


class Vault(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-26-rebuilt-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "raw/repos/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        self.put("raw/webpages/artifacts/x-com-gengdaj-status-2049437572959744222.md", LEGACY)
        self.put("raw/repos/artifacts/github-com-trailofbits-claude-code-skills.md", LABELLED)
        self.put("raw/webpages/artifacts/x-com-a-status-1.md", REAL)
        # Each raw backs a page, as in the vault: an orphan raw is lint's other business.
        for title, raw, url, sub in (
                ("X: 逸尘", "raw/webpages/artifacts/x-com-gengdaj-status-2049437572959744222.md", URL_A, "webpages"),
                ("GitHub: claude-code-skills", "raw/repos/artifacts/github-com-trailofbits-claude-code-skills.md",
                 URL_B, "repos"),
                ("X: A post", "raw/webpages/artifacts/x-com-a-status-1.md", "https://x.com/a/status/1", "webpages")):
            (self.kb / "wiki" / "format" / sub).mkdir(parents=True, exist_ok=True)
            self.put(f"wiki/format/{sub}/{title}.md",
                     f'---\ntitle: "{title}"\nsource_type: "webpage"\nraw_path: "{raw}"\nurl: "{url}"\n'
                     f'date_added: 2026-06-26\ntags: [webpage]\nrelated: []\nsummary: "s"\n---\n\n'
                     f"## Key Findings\n\n- a finding long enough to count as a body.{PAD}\n\n"
                     f"## Connections\n\n- none\n")

    def put(self, rel, text):
        (self.kb / rel).write_text(text, encoding="utf-8")


class Finder(Vault):
    def test_both_shapes_found_real_capture_not(self):
        self.assertEqual(raw_rebuilds.rebuilt_raws(str(self.kb)), [
            ("raw/repos/artifacts/github-com-trailofbits-claude-code-skills.md", URL_B),
            ("raw/webpages/artifacts/x-com-gengdaj-status-2049437572959744222.md", URL_A),
        ])

    def test_trash_is_not_raw(self):
        (self.kb / ".kb-trash" / "b1" / "deleted" / "raw").mkdir(parents=True)
        (self.kb / ".kb-trash" / "b1" / "deleted" / "raw" / "old.md").write_text(LEGACY, encoding="utf-8")
        self.assertEqual(len(raw_rebuilds.rebuilt_raws(str(self.kb))), 2)


class ThroughKbLint(Vault):
    def test_reported_every_run_and_left_in_place(self):
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        before = {p: (self.kb / p).read_bytes() for p in (
            "raw/webpages/artifacts/x-com-gengdaj-status-2049437572959744222.md",
            "raw/repos/artifacts/github-com-trailofbits-claude-code-skills.md")}
        for run in (1, 2):
            r = subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb,
                               capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                               env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
            out = r.stdout + r.stderr
            with self.subTest(run=run):
                self.assertIn("Raws that are a copy of their wiki page", out)
                self.assertIn(URL_A, out)
                self.assertIn(URL_B, out)
        for p, b in before.items():
            self.assertEqual((self.kb / p).read_bytes(), b, f"{p}: report-only, raws are not edited")


if __name__ == "__main__":
    unittest.main()

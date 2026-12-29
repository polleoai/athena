"""Lint reads #248-escaped frontmatter values whole.

Writers escape a double quote inside a value since #248 (note_safety.yaml_str),
and build_wiki_page now keeps a summary's quotes too. Two lint
checks read summary/title with regexes that stop at the first quote or keep
the backslash:

  * #37 tag drift judged tags against a summary cut at its first quote, and
    clears tags when 3+ look unrelated: tags named after the quote were
    "unrelated";
  * the URL-titled-page fix derived a title from the summary with the
    backslashes left in, and wrote it back as title: "<name>" by f-string, so
    a quote in it broke the frontmatter.

Invariant: lint reads title and summary as YAML reads them, and writes the
title through the serializer.
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RAW = "raw/webpages/artifacts/r.md"
# Past lint #37's 8000-char window, so the ## Keywords block lint adds (which names
# every tag) is out of it, as on any long page.
FILLER = "Plain filler sentence about nothing in particular. " * 200


class LintEscaped(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-lint-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for sub in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / sub).mkdir(parents=True)
        (self.kb / RAW).write_text('---\ntitle: "T"\nsource: "https://e.com/a"\n---\n\n# T\n\nplain words\n',
                                   encoding="utf-8")
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))

    def lint(self, **env):
        return subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb,
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                              env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb), **env})

    def test_tag_drift_reads_the_summary_past_an_escaped_quote(self):
        p = self.kb / "wiki/format/webpages/Web: T.md"
        p.write_text(f'---\ntitle: "Web: T"\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "https://e.com/a"\n'
                     f'date_added: 2026-12-01\ntags: [quantum, biology, chess, opera, webpage]\nrelated: []\n'
                     f'summary: "A talk on \\"stuff\\" covering quantum biology, chess and opera."\n---\n\n'
                     f'## Key Findings\n\n- nothing here names the topics.\n\n{FILLER}', encoding="utf-8")
        self.lint()
        self.assertIn("tags: [quantum, biology, chess, opera, webpage]", p.read_text(encoding="utf-8"))

    def test_without_pyyaml_no_tag_is_cleared_and_lint_says_so(self):
        # PyYAML comes with arcus, so a Python without the add-ons has none.
        (self.kb / "none").mkdir()
        (self.kb / "none/yaml.py").write_text("raise ImportError('no yaml here')\n")
        p = self.kb / "wiki/format/webpages/Web: T.md"
        for summary in ('"A talk on \\"stuff\\" covering quantum biology, chess and opera."', ">-\n  A talk on quantum biology,\n  chess and opera."):
            p.write_text(f'---\ntitle: "Web: T"\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "https://e.com/a"\n'
                         f'date_added: 2026-12-01\ntags: [quantum, biology, chess, opera, webpage]\nrelated: []\n'
                         f'summary: {summary}\n---\n\n'
                         f'## Key Findings\n\n- nothing here names the topics.\n\n{FILLER}', encoding="utf-8")
            r = self.lint(PYTHONPATH=str(self.kb / "none"))
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("tags: [quantum, biology, chess, opera, webpage]", p.read_text(encoding="utf-8"))
            self.assertIn("PyYAML isn't installed", r.stdout)

    def test_url_titled_page_gets_an_unescaped_title_and_valid_frontmatter(self):
        stem = "Web: https:  e.com a"
        p = self.kb / "wiki/format/webpages" / f"{stem}.md"
        p.write_text(f'---\ntitle: "{stem}"\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "https://e.com/a"\n'
                     f'date_added: 2026-12-01\ntags: [webpage]\nrelated: []\n'
                     f'summary: "Notes on \\"release pipelines\\" that ship faster when the boring parts run alone."\n'
                     f'---\n\n## Key Findings\n\n- plain bullet without bold.\n', encoding="utf-8")
        r = self.lint()
        pages = [q for q in glob.glob(str(self.kb / "wiki/format/webpages/*.md"))
                 if not os.path.basename(q).startswith("_")]
        renamed = [q for q in pages if "release pipelines" in os.path.basename(q)]
        self.assertEqual(len(renamed), 1, (sorted(map(os.path.basename, pages)), r.stdout[-2000:]))
        new = Path(renamed[0])
        self.assertNotIn("\\", new.name)
        text = new.read_text(encoding="utf-8")
        fm = yaml.safe_load(text[4:text.index("\n---", 4)])
        self.assertEqual(fm["title"], new.stem)
        self.assertNotIn("\\", fm["title"])

    def test_url_titled_page_title_with_a_real_backslash_is_serialized(self):
        # A name derived from the text of the page loses its backslashes; title and file agree.
        stem = "Web: https:  e.com b"
        p = self.kb / "wiki/format/webpages" / f"{stem}.md"
        p.write_text(f'---\ntitle: "{stem}"\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "https://e.com/a"\n'
                     f'date_added: 2026-12-01\ntags: [webpage]\nrelated: []\n'
                     f'summary: "Install notes for C:\\\\tools\\\\bin on the build machines, step by step."\n'
                     f'---\n\n## Key Findings\n\n- plain bullet without bold.\n', encoding="utf-8")
        r = self.lint()
        pages = [q for q in glob.glob(str(self.kb / "wiki/format/webpages/*.md"))
                 if "Install notes" in os.path.basename(q)]
        self.assertEqual(len(pages), 1, r.stdout[-2000:])
        new = Path(pages[0])
        self.assertIn("C:toolsbin", new.name)
        text = new.read_text(encoding="utf-8")
        fm = yaml.safe_load(text[4:text.index("\n---", 4)])
        self.assertEqual(fm["title"], new.stem)


if __name__ == "__main__":
    unittest.main()

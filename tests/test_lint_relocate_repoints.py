"""Moving a raw into artifacts/ repoints the pages that cite it (2026-11-24).

Lint's drift safety net moves any `raw/<cat>/<file>.md` into
`raw/<cat>/artifacts/<file>.md`, but it updated no wiki page. A page that
cited the old path was left with a broken raw_path / raw_paths entry and a
stale body `Raw:` line. Witnessed 11-24: "Drive: Deep Learning" (moved in
May, never repointed) and two raws restored from trash, which the next lint
moved and broke again.

Rules:
  1. When lint moves a raw, every page citing the old path (raw_path,
     raw_paths entries, body text) is rewritten to the new path, so the
     same run reports no broken raw_path for it.
  2. A page already citing `raw/<cat>/<file>.md` that is missing, while
     `raw/<cat>/artifacts/<file>.md` exists, is repointed (the old moves).

Run from vault root:
    python3 -m pytest tests/test_lint_relocate_repoints.py -v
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
BODY = "\n\n" + "A long guide to agent memory, with enough text to be a real page. " * 10


def page(title, url, raw_field, raw_line):
    return (f'---\ntitle: "{title}"\nsource_type: "webpage"\n{raw_field}'
            f'url: "{url}"\ndate_added: 2026-11-22\nlast_updated: 2026-11-22\n'
            f'related:\nsummary: "s"\n---\n\n## {title}\n{BODY}\n\n'
            f'[Source]({url}) · Raw: `{raw_line}`\n')


class RelocateRepoints(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-relocate-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("wiki/format/webpages", "inbox", "raw/webpages/artifacts"):
            (self.kb / d).mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))

    def lint(self):
        r = subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb,
                           capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, KB_ROOT=str(self.kb)))
        return r.stdout + r.stderr

    def raw(self, rel, url):
        p = self.kb / rel
        p.write_text(f'---\ntitle: "G"\nsource: "{url}"\n---\n\n# G\n{BODY}')
        return p

    def assert_points_only_at_artifacts(self, page_path, base):
        text = page_path.read_text()
        self.assertNotIn(f"raw/webpages/{base}", text)
        self.assertIn(f"raw/webpages/artifacts/{base}", text)

    def test_moved_raw_paths_entry_is_repointed(self):
        url = "https://x.com/a/status/1"
        self.raw("raw/webpages/artifacts/x-com-a-status-1.md", url)
        self.raw("raw/webpages/guide.md", "https://x.com/a/status/1?s=12")
        p = self.kb / "wiki/format/webpages/Guide.md"
        p.write_text(page("Guide", url,
                          'raw_paths:\n  - "raw/webpages/artifacts/x-com-a-status-1.md"\n'
                          '  - "raw/webpages/guide.md"\n', "raw/webpages/guide.md"))
        out = self.lint()
        self.assertTrue((self.kb / "raw/webpages/artifacts/guide.md").exists(), out)
        self.assert_points_only_at_artifacts(p, "guide.md")
        self.assertNotIn("guide.md", out.split("Broken raw_path", 1)[-1].split("\n  ✗", 1)[0]
                         if "Broken raw_path" in out else "")

    def test_moved_single_raw_path_is_repointed(self):
        url = "https://example.org/solo"
        self.raw("raw/webpages/solo.md", url)
        p = self.kb / "wiki/format/webpages/Solo.md"
        p.write_text(page("Solo", url, 'raw_path: "raw/webpages/solo.md"\n', "raw/webpages/solo.md"))
        self.lint()
        self.assertTrue((self.kb / "raw/webpages/artifacts/solo.md").exists())
        self.assert_points_only_at_artifacts(p, "solo.md")

    def test_an_old_move_is_repointed(self):
        url = "https://example.org/old"
        self.raw("raw/webpages/artifacts/old.md", url)
        p = self.kb / "wiki/format/webpages/Old.md"
        p.write_text(page("Old", url, 'raw_paths:\n  - "raw/webpages/old.md"\n', "raw/webpages/old.md"))
        self.lint()
        self.assert_points_only_at_artifacts(p, "old.md")
        self.assertEqual(sorted(x.name for x in (self.kb / "raw/webpages/artifacts").glob("*.md")),
                         ["old.md"], "no backup raw may be written for it")


if __name__ == "__main__":
    unittest.main()

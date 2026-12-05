"""Lint stops trashing the raws it just made (the 15e/30c loop, 2026-11-23).

Lint 15e ("missing raw files") wrote a backup raw from a page's wiki body
with NO frontmatter, and it read only `raw_path`, so a page that lists its
raws under `raw_paths:` got a fresh backup on every run. Lint 30c trashed
every raw without frontmatter, so the next run trashed that backup: 187
`.kb-trash/*_no-frontmatter-lint` dirs by 11-23. Where a page's own raw was
gone, the page was left pointing at a trashed file (Transformers are SSMs,
2405.21060: its raw went to trash on 11-22).

Rules:
  1. A page whose raws (raw_path or raw_paths) exist gets no backup.
  2. A page whose raw is missing but whose source already has a raw is
     pointed at that raw; no new file.
  3. A backup lint does write carries YAML frontmatter (source:), so 30c
     keeps it, and a second lint run changes nothing.
  4. 30c never trashes a raw a wiki page points at; it reports it.

Run from vault root:
    python3 -m pytest tests/test_lint_backup_loop.py -v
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
BODY = "\n\n" + "A paper about agent harness design decisions, with enough text. " * 10


def page(title, url, raw_field):
    return (f'---\ntitle: "{title}"\nsource_type: "paper"\n{raw_field}'
            f'url: "{url}"\ndate_added: 2026-11-22\nlast_updated: 2026-11-22\n'
            f'related:\nsummary: "s"\n---\n\n## {title}\n{BODY}\n')


class BackupLoop(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-lint15e-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("wiki/format/papers", "inbox", "raw/papers/artifacts"):
            (self.kb / d).mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        self.art = self.kb / "raw/papers/artifacts"

    def lint(self):
        r = subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb,
                           capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, KB_ROOT=str(self.kb)))
        return r.stdout + r.stderr

    def nofm_trash(self):
        t = self.kb / ".kb-trash"
        return sorted(p.name for p in t.glob("*no-frontmatter-lint")) if t.exists() else []

    def raws(self):
        return sorted(p.name for p in self.art.glob("*.md"))

    def test_raw_paths_list_page_gets_no_backup(self):
        url = "https://arxiv.org/abs/2604.18071"
        (self.art / "arxiv-2604.18071.md").write_text(f'---\ntitle: "H"\nsource: "{url}"\n---\n{BODY}')
        (self.kb / "wiki/format/papers/arXiv: H.md").write_text(
            page("arXiv: H", url, 'raw_paths:\n  - "raw/papers/artifacts/arxiv-2604.18071.md"\n'))
        self.lint(); self.lint()
        self.assertEqual(self.raws(), ["arxiv-2604.18071.md"])
        self.assertEqual(self.nofm_trash(), [])

    def test_missing_raw_is_repointed_to_the_same_source_raw(self):
        url = "https://arxiv.org/abs/2405.21060"
        (self.art / "arxiv-2405.21060.md").write_text(f'---\ntitle: "SSM"\nsource: "{url}"\n---\n{BODY}')
        p = self.kb / "wiki/format/papers/arXiv: SSM.md"
        p.write_text(page("arXiv: SSM", url, 'raw_path: "raw/papers/artifacts/arxiv-org-abs-2405-21060.md"\n'))
        self.lint()
        self.assertEqual(self.raws(), ["arxiv-2405.21060.md"])
        self.assertIn('raw_path: "raw/papers/artifacts/arxiv-2405.21060.md"', p.read_text())

    def test_a_backup_has_frontmatter_and_survives(self):
        url = "https://arxiv.org/abs/2603.99999"
        p = self.kb / "wiki/format/papers/arXiv: Lost.md"
        p.write_text(page("arXiv: Lost", url, 'raw_path: "raw/papers/artifacts/gone.md"\n'))
        self.lint()
        made = self.raws()
        self.assertEqual(len(made), 1, made)
        text = (self.art / made[0]).read_text()
        self.assertTrue(text.startswith("---\n"), text[:80])
        self.assertIn(f'source: "{url}"', text)
        self.lint()
        self.assertEqual(self.raws(), made)
        self.assertEqual(self.nofm_trash(), [])

    def test_30c_keeps_a_referenced_raw_without_frontmatter(self):
        url = "https://arxiv.org/abs/2603.88888"
        (self.art / "legacy.md").write_text(f"# Legacy\n\n- **URL:** {url}\n{BODY}")
        (self.kb / "wiki/format/papers/arXiv: Legacy.md").write_text(
            page("arXiv: Legacy", url, 'raw_path: "raw/papers/artifacts/legacy.md"\n'))
        self.lint()
        self.assertIn("legacy.md", self.raws())


if __name__ == "__main__":
    unittest.main()

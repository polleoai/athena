"""Building a wiki page never writes the raw it is built from (Security Rule 5).

create_wiki_page rewrote the raw in place whenever pre-processing left less than
90% of the file ("so Local Copy links show clean content"): the frontmatter
header plus the cleaned body. That fired on every capture (kb add, autoingest),
every refresh (kb refresh-wiki, kb-legacy, the plugin's refresh and regen), on
any raw whose frontmatter is a tenth of it. In the owner's vault 67 raws would
change on their next build, one losing 6 KB. Raws are immutable: the cleaned
text belongs in the wiki page only.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
for p in (LIB, ROOT / "tests" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import wiki_page as wp  # noqa: E402
from vault_pages import source_page  # noqa: E402

URL = "https://example.com/a"
PARA = "Release pipelines ship faster when the boring parts are automated and observable, teams find."
RAWS = {
    # Frontmatter, then a blank line: the clean-up dropped the blank line and the trailing newlines.
    "short-capture": '---\ntitle: "X"\nsource: "https://example.com/a"\ncaptured_at: "2026-11-29"\n---\n\n'
                     f"Skip to main content\n\n# X\n\nReal text here that matters. {PARA}\n\n\n",
    # No frontmatter at all, surrounding whitespace.
    "no-frontmatter": f"\n\n# Y\n\nA page clipped without a header. {PARA}\n\n\n",
    # CRLF line endings, as a Windows clipper writes them.
    "crlf": '---\r\ntitle: "Z"\r\nsource: "https://example.com/a"\r\n---\r\n\r\n# Z\r\n\r\nBody. ' + PARA + '\r\n\r\n',
}


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class RawImmutable(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-raw-immutable-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)

    def raw(self, k):
        rel = f"raw/webpages/artifacts/{k}.md"
        (self.kb / rel).write_bytes(RAWS[k].encode("utf-8"))
        return rel

    def test_a_capture_build_leaves_the_raw_byte_identical(self):
        for k in RAWS:
            with self.subTest(k=k):
                rel = self.raw(k)
                before = digest(self.kb / rel)
                r = wp.create_wiki_page(str(self.kb), rel, url=f"{URL}/{k}", source="test")
                self.assertEqual(r["status"], "created", r)
                self.assertEqual(digest(self.kb / rel), before, f"{k}: the build rewrote the raw")
                page = (self.kb / r["wiki_path"]).read_text(encoding="utf-8")
                self.assertIn(f'raw_path: "{rel}"', page)

    def test_a_refresh_leaves_the_raw_byte_identical(self):
        # The builder (plugin refresh / regen, kb-legacy) and the shipped command.
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        for k in RAWS:
            with self.subTest(k=k):
                rel = self.raw(k)
                page = source_page(self.kb, f"Web: Page {k}", url=f"{URL}/{k}", raw_path=rel)
                before = digest(self.kb / rel)
                r = wp.create_wiki_page(str(self.kb), rel, url=f"{URL}/{k}", source="refresh", overwrite=True,
                                        target_path=str(page))
                self.assertEqual(r["status"], "created", r)
                self.assertEqual(digest(self.kb / rel), before, f"{k}: the refresh rewrote the raw")
                p = subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "refresh-wiki", f"Web: Page {k}"],
                                   cwd=self.kb, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                                   env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
                self.assertEqual(p.returncode, 0, (p.stdout + p.stderr)[-1500:])
                self.assertEqual(digest(self.kb / rel), before, f"{k}: kb refresh-wiki rewrote the raw")

    def test_the_page_still_gets_the_cleaned_body(self):
        rel = self.raw("short-capture")
        r = wp.create_wiki_page(str(self.kb), rel, url=URL, source="test")
        page = (self.kb / r["wiki_path"]).read_text(encoding="utf-8")
        self.assertIn("Real text here that matters.", page)


if __name__ == "__main__":
    unittest.main()

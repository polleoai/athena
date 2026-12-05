"""`kb schema-check --fix-urls` canonicalizes wiki URLs and leaves raws as captured.

Security Rule 5: raw sources are never modified. The fixer used to rewrite a
raw's `source:` too (0.9.2), to keep lint's "URL mismatch" quiet; that check
compares canonical forms on both sides, so a wiki-only fix leaves no mismatch.
Values are written through the serializer (#248). Owner run 2026-11-25: the
vault's non-canonical wiki URLs (www., LinkedIn variants, an X /video/1).

Run from vault root:
    python3 -m pytest tests/test_schema_check_fix_urls.py -v
"""
from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
import kb_schema_check  # noqa: E402
from url_canonical import canonicalize  # noqa: E402

CASES = {  # stored url -> what a fresh capture would store
    "www": "https://www.youtube.com/watch?v=WvuLxxDY37U",
    "x-media": "https://x.com/0xk7ro/status/2125349025897738745/video/1",
    "linkedin": "https://www.linkedin.com/feed/update/urn:li:ugcPost:7455651644148686848/",
    "tracking": "https://example.com/post?utm_source=x&id=7",
}


class FixUrls(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="kb-fixurls-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "wiki/format/webpages").mkdir(parents=True)
        (self.kb / "raw/webpages/artifacts").mkdir(parents=True)
        self.raws = {}
        for k, u in CASES.items():
            raw = self.kb / f"raw/webpages/artifacts/{k}.md"
            raw.write_text(f'---\ntitle: "{k}"\nsource: "{u}"\n---\n\n# {k}\n\ntext\n', encoding="utf-8")
            self.raws[k] = raw.read_text(encoding="utf-8")
            (self.kb / f"wiki/format/webpages/{k}.md").write_text(
                f'---\ntitle: "{k}"\nsource_type: "webpage"\nraw_path: "raw/webpages/artifacts/{k}.md"\n'
                f'url: "{u}"\nrelated:\n---\nbody\n', encoding="utf-8")
        (self.kb / "wiki/format/webpages/merged.md").write_text(
            '---\ntitle: "merged"\nsource_type: "webpage"\nurls:\n'
            f'  - "{CASES["www"]}"\n  - "{CASES["x-media"]}"\nrelated:\n---\nbody\n', encoding="utf-8")

    def run_fix(self):
        out = io.StringIO()
        with redirect_stdout(out):
            kb_schema_check.fix_urls(str(self.kb))
        return out.getvalue()

    def fm(self, rel):
        t = (self.kb / rel).read_text(encoding="utf-8")
        return yaml.safe_load(t.split("---\n", 2)[1])

    def test_wiki_canonical_raws_untouched(self):
        self.run_fix()
        for k, u in CASES.items():
            with self.subTest(k=k):
                self.assertEqual(self.fm(f"wiki/format/webpages/{k}.md")["url"], canonicalize(u).url)
                self.assertEqual((self.kb / f"raw/webpages/artifacts/{k}.md").read_text(encoding="utf-8"),
                                 self.raws[k], "a raw is never modified (Security Rule 5)")
        self.assertEqual(self.fm("wiki/format/webpages/merged.md")["urls"],
                         [canonicalize(CASES["www"]).url, canonicalize(CASES["x-media"]).url])

    def test_idempotent_and_then_clean(self):
        self.run_fix()
        before = {p: p.read_text(encoding="utf-8") for p in self.kb.rglob("*.md")}
        out = self.run_fix()
        self.assertIn("already canonical", out)
        self.assertEqual({p: p.read_text(encoding="utf-8") for p in self.kb.rglob("*.md")}, before)


if __name__ == "__main__":
    unittest.main()

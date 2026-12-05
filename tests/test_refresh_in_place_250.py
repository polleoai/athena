"""#250 follow-up: refreshing a page never writes a second page for one raw.

A refresh (kb refresh-wiki, kb-legacy's twin, the plugin's refresh by URL; all
through create_wiki_page(overwrite=True)) derived the target file from the
title, capped at TITLE_MAX_BYTES. A page whose name isn't that derivation (a
pre-#250 page with a 262-byte name, as in the owner's vault, or one kb lint
renamed to the 248-byte budget) got a second page beside the first: two pages
on one raw (Operating Principle 5).

Invariant: under overwrite, the page written is the page that already backs
the raw, under its own file name and title, and it is the only page on the
raw afterwards. When that page can't be told (two pages share the raw and the
caller names none, or the named page isn't on this raw) the refresh is
refused and nothing changes.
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

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import wiki_page as wp  # noqa: E402
import yaml  # noqa: E402

URL = "https://example.com/a"
RAW = "raw/webpages/artifacts/example-com-1.md"
CJK = "長"
BODY = "Ordinary page text with enough words to count as a body. " * 6
SHAPES = {
    # 5 + 246 = 251 bytes: ".md" fits, ".md.tmp" doesn't. The class of the owner's
    # 262-byte page (APFS counts characters; ext4 would refuse that one outright).
    "pre-250-251-bytes": "Web: " + CJK * 82,
    "lint-renamed-248-bytes": "Web: " + CJK * 81,        # 5 + 243 = 248 bytes: at the budget
    "title-201-bytes": "Web: " + "a" * 196,              # just past TITLE_MAX_BYTES, ASCII
}


class RefreshInPlace(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-250-refresh-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        raw_body = "\n\n".join(["Release pipelines ship faster when the boring parts are automated and observable."] * 4)
        (self.kb / RAW).write_text(f'---\ntitle: "X"\nsource: "{URL}"\n---\n\n# X\n\n{raw_body}\n', encoding="utf-8")

    def page(self, stem):
        p = self.kb / "wiki/format/webpages" / f"{stem}.md"
        p.write_text(f'---\ntitle: "{stem}"\nsource_type: "webpage"\nurl: "{URL}"\nraw_path: "{RAW}"\n'
                     f'date_added: 2026-11-28\nlast_updated: 2026-11-28\nrelated:\nsummary: "s"\n---\n\n{BODY}\n',
                     encoding="utf-8")
        return p

    def pages(self):
        # The source pages only: a refresh also rebuilds dashboards such as "All Pages".
        return sorted(os.path.basename(p) for p in glob.glob(str(self.kb / "wiki/format/webpages/*.md"))
                      if not os.path.basename(p).startswith("_"))

    def kb_run(self, *args):
        return subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), *args], cwd=self.kb, capture_output=True,
                              text=True, timeout=120, stdin=subprocess.DEVNULL,
                              env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})

    def assert_rewritten_in_place(self, p, stem, text, before):
        self.assertEqual(self.pages(), before, "a second page for one raw")
        new = p.read_text(encoding="utf-8")
        self.assertNotEqual(new.encode("utf-8"), text, "the page was rewritten")
        fm = yaml.safe_load(new.split("---\n")[1])
        self.assertEqual(fm["title"], stem, "the page keeps its own title")
        self.assertEqual(fm["raw_path"], RAW)

    def test_kb_refresh_wiki_rewrites_the_page_in_place(self):
        for k, stem in SHAPES.items():
            with self.subTest(k=k):
                self.setUp()
                p = self.page(stem)
                before, text = self.pages(), p.read_bytes()
                r = self.kb_run("refresh-wiki", stem)
                out = r.stdout + r.stderr
                self.assertNotIn("Traceback", out, out[-1500:])
                self.assertEqual(r.returncode, 0, out[-1500:])
                self.assert_rewritten_in_place(p, stem, text, before)

    def test_the_builder_rewrites_in_place_too(self):
        # The plugin's refresh by URL (with and without the page it found) and kb-legacy
        # call create_wiki_page(overwrite=True) directly.
        for k, stem in SHAPES.items():
            for given in (True, False):
                with self.subTest(k=k, target_path_given=given):
                    self.setUp()
                    p = self.page(stem)
                    before, text = self.pages(), p.read_bytes()
                    r = wp.create_wiki_page(str(self.kb), RAW, url=URL, source="refresh", overwrite=True,
                                            target_path=str(p) if given else None)
                    self.assertEqual(r["status"], "created", r)
                    self.assertEqual(r["page_name"], stem, "page_name is the file's own name")
                    self.assert_rewritten_in_place(p, stem, text, before)

    def test_two_pages_on_one_raw_and_no_target_is_refused(self):
        a, b = self.page("Web: Page A"), self.page("Web: Page B")
        before = {q: q.read_bytes() for q in (a, b)}
        r = wp.create_wiki_page(str(self.kb), RAW, url=URL, source="refresh", overwrite=True)
        self.assertEqual(r["status"], "failed", r)  # the plugin reports anything else as refreshed
        self.assertIn("Refresh refused", r["summary"], r)
        self.assertEqual({q: q.read_bytes() for q in (a, b)}, before)
        # Named, the one meant is rewritten and the other left alone.
        r = wp.create_wiki_page(str(self.kb), RAW, url=URL, source="refresh", overwrite=True, target_path=str(b))
        self.assertEqual((r["status"], r["page_name"]), ("created", "Web: Page B"), r)
        self.assertEqual(a.read_bytes(), before[a])
        self.assertEqual(self.pages(), ["Web: Page A.md", "Web: Page B.md"])

    def test_kb_refresh_wiki_rewrites_the_page_named_when_two_share_a_raw(self):
        a, b = self.page("Web: Page A"), self.page("Web: Page B")
        ta, tb = a.read_bytes(), b.read_bytes()
        r = self.kb_run("refresh-wiki", "Web: Page B")
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-1500:])
        self.assertEqual(a.read_bytes(), ta, "the other page on the raw is left alone")
        self.assertNotEqual(b.read_bytes(), tb)
        self.assertEqual(self.pages(), ["Web: Page A.md", "Web: Page B.md"])

    def test_a_target_not_on_this_raw_or_outside_wiki_is_refused(self):
        other = self.kb / "wiki/format/webpages/Web: Other.md"
        other.write_text('---\ntitle: "Web: Other"\nsource_type: "webpage"\nurl: "https://example.com/z"\n'
                         'raw_path: "raw/webpages/artifacts/other.md"\nsummary: "s"\n---\n\nx\n', encoding="utf-8")
        outside = self.kb / "CLAUDE.md"
        for target in (other, outside, self.kb / "wiki/format/webpages/../../../CLAUDE.md"):
            with self.subTest(target=target.name):
                before = sorted(q.read_bytes() for q in self.kb.rglob("*.md") if "/bin/" not in str(q))
                r = wp.create_wiki_page(str(self.kb), RAW, url=URL, source="refresh", overwrite=True,
                                        target_path=str(target))
                self.assertEqual(r["status"], "failed", r)
                self.assertEqual(sorted(q.read_bytes() for q in self.kb.rglob("*.md") if "/bin/" not in str(q)), before)

    def test_a_refresh_that_lands_on_its_own_page_still_runs(self):
        stem = "Web: Short page"
        p = self.page(stem)
        before, text = self.pages(), p.read_bytes()
        r = self.kb_run("refresh-wiki", stem)
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-1500:])
        self.assertEqual(self.pages(), before)
        self.assertNotEqual(p.read_bytes(), text, "the page was rewritten in place")


if __name__ == "__main__":
    unittest.main()

"""#250: a title longer than the filesystem's 255-byte name limit writes a page.

a red-team finding (during the #248 verify): `_safe_filename` (wiki_page.py
and wiki_writer.py) named the page file from the title with no byte cap, so
APFS / ext4 refused it (`OSError: [Errno 63] File name too long`) and the
page was never written. create_wiki_page caps titles at 130 characters,
which is 390 bytes of CJK; write_wiki (kb add-content, file and paper
ingest) caps nothing.

Invariants:
  * a title-derived page name is at most FILENAME_MAX_BYTES of UTF-8, cut on
    a character boundary, so the name plus ".md.tmp" fits in 255 bytes;
  * create_wiki_page cuts a long title to TITLE_MAX_BYTES before collision
    handling, so the disambiguating " (url tail)" survives and two long
    titles with one prefix get two files;
  * the full title stays in frontmatter `title:`; the returned page_name is
    the file's name, so a wikilink to it resolves;
  * both _safe_filename copies agree on long names;
  * a name the user types (kb rename --to, kb merge --into) over the budget
    is refused before anything is touched: no page trashed, no link rewritten.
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
import wiki_writer as ww  # noqa: E402

sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
from vault_pages import BODY, source_page  # noqa: E402

NAME_MAX = 255
ASCII_300 = "Long " + ("word " * 59) + "end"                    # 303 bytes
CJK_300 = "長" * 100                                             # 300 bytes, 100 characters
EMOJI_300 = "Notes " + "🧠" * 75                                  # 306 bytes
MIXED = ("Ünïcödé façade " * 20).strip()                          # 2-byte letters across the cut


def fits(stem: str) -> bool:
    return len((stem + ".md.tmp").encode("utf-8")) <= NAME_MAX


class Vault(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-250-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        (self.kb / "bin").mkdir()
        (self.kb / "bin" / "lib").symlink_to(LIB)
        self.n = 0

    def raw(self, url):
        self.n += 1
        rel = f"raw/webpages/artifacts/example-com-{self.n}.md"
        (self.kb / rel).write_text(f'---\ntitle: "X"\nsource: "{url}"\n---\n\n# X\n\nBody.\n', encoding="utf-8")
        return rel

    def create(self, title, url):
        return wp.create_wiki_page(str(self.kb), self.raw(url), url=url,
                                   llm_result={"title": title, "summary": "s", "tags": ["webpage"],
                                               "related": [], "body": "Body text for the page."})

    def pages(self):
        return sorted(p for p in glob.glob(str(self.kb / "wiki/**/*.md"), recursive=True)
                      if not os.path.basename(p).startswith("_"))


class SafeFilename(unittest.TestCase):
    def test_both_copies_cap_long_names_alike(self):
        for t in (ASCII_300, CJK_300, EMOJI_300, MIXED):
            with self.subTest(t=t[:20]):
                a, b = wp._safe_filename(t), ww._safe_filename(t)
                self.assertTrue(fits(a), len(a.encode()))
                self.assertEqual(a, b)
                a.encode("utf-8")  # a character boundary: no half character
                self.assertTrue(t.startswith(a.rstrip()) or a in t, "the name is a prefix of the title")

    def test_the_windows_branch_caps_too(self):
        from unittest import mock
        for t in (ASCII_300, CJK_300, EMOJI_300):
            with self.subTest(t=t[:20]):
                with mock.patch.object(wp.os, "name", "nt"):  # only the call: the branch is pure string work
                    a = wp._safe_filename(t)
                self.assertTrue(fits(a), len(a.encode()))

    def test_short_names_unchanged(self):
        for t in ("Web: Building a release pipeline", "長い題名", "PDF: Gsm 126 Tao5 Measure Book"):
            self.assertEqual(wp._safe_filename(t), t)


class CreateWikiPage(Vault):
    def test_long_titles_write_a_page(self):
        for i, t in enumerate((ASCII_300, CJK_300, EMOJI_300)):
            with self.subTest(t=t[:20]):
                r = self.create(t, f"https://example.com/p{i}")
                self.assertEqual(r["status"], "created", r)
                self.assertTrue(fits(r["page_name"]), len(r["page_name"].encode()))
                path = self.kb / r["wiki_path"]
                self.assertTrue(path.exists())
                self.assertEqual(path.stem, r["page_name"], "page_name is the file's name")

    def test_two_long_titles_with_one_prefix_are_two_pages(self):
        a = self.create(CJK_300 + " A", "https://example.com/a")
        b = self.create(CJK_300 + " B", "https://example.com/b")
        self.assertEqual((a["status"], b["status"]), ("created", "created"), (a, b))
        self.assertNotEqual(a["page_name"], b["page_name"])
        webpages = [p for p in self.pages() if "/wiki/format/webpages/" in p]
        self.assertEqual(len(webpages), 2, webpages)


class WriteWiki(Vault):
    def test_long_titles_write_a_page_and_keep_the_title(self):
        from wiki_schema import write_wiki_page
        import yaml
        for t in (ASCII_300, CJK_300, EMOJI_300):
            with self.subTest(t=t[:20]):
                p = Path(write_wiki_page(vault=self.kb, source_type="webpage", title=t, summary="s",
                                         body="Body text.", raw_path=self.raw("https://example.com/w"),
                                         url="https://example.com/w"))
                self.assertTrue(p.exists())
                self.assertTrue(fits(p.stem))
                fm = yaml.safe_load(p.read_text(encoding="utf-8").split("---\n")[1])
                self.assertEqual(fm["title"], t, "the full title stays in frontmatter")


class UserNames(Vault):
    """Through the shipped command (bin/kb -> kb_dispatch -> run_body), as the user runs it."""

    def setUp(self):
        super().setUp()
        (self.kb / "bin" / "lib").unlink()
        shutil.rmtree(self.kb / "bin")
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))

    def run_kb(self, *args):
        return subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), *args], cwd=self.kb, capture_output=True,
                              text=True, timeout=120, stdin=subprocess.DEVNULL,
                              env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})

    def snapshot(self):
        return {p: Path(p).read_bytes() for p in self.pages()}

    def assert_refused(self, r, before, what):
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("bytes", out.lower(), out[-1500:])
        self.assertNotIn("Traceback", out, out[-1500:])
        self.assertEqual(self.snapshot(), before, f"a refused {what} changed the vault")
        self.assertFalse((self.kb / ".kb-trash").exists() and any((self.kb / ".kb-trash").rglob("*.md")))

    def test_rename_within_the_budget_still_works(self):
        a = self.create("Keeper Page", "https://example.com/k")
        r = self.run_kb("rename", a["page_name"], "--to", "Web: Kept", "--yes")
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-1500:])
        self.assertIn("Web: Kept", [Path(p).stem for p in self.pages()])

    def test_rename_to_an_over_budget_name_is_refused_untouched(self):
        a = self.create("Keeper Page", "https://example.com/k")
        self.create("Linker Page", "https://example.com/l")
        before = self.snapshot()
        self.assert_refused(self.run_kb("rename", a["page_name"], "--to", CJK_300, "--yes"), before, "rename")

    def test_merge_into_an_over_budget_name_is_refused_untouched(self):
        a = self.create("Page A", "https://example.com/a")
        b = self.create("Page B", "https://example.com/b")
        before = self.snapshot()
        self.assert_refused(self.run_kb("merge", a["page_name"], b["page_name"], "--into", CJK_300), before, "merge")

    def test_create_an_over_budget_hub_is_refused(self):
        before = self.snapshot()
        self.assert_refused(self.run_kb("create", CJK_300, "--topic"), before, "create")
        self.assert_refused(self.run_kb("create", CJK_300, "--topic", "--yes"), before, "create --yes")
        import kb_commands  # the in-process callers (MCP server) refuse too
        self.assertEqual(kb_commands.kb_create(str(self.kb), CJK_300)["status"], "error")

    def test_insight_with_an_over_budget_title_is_refused(self):
        before = self.snapshot()
        self.assert_refused(self.run_kb("insight", EMOJI_300), before, "insight")


class LintOverBudget(unittest.TestCase):
    """A page whose name is over the budget (written before the cap: "<name>.md"
    fits in 255 bytes, "<name>.md.tmp" doesn't) is renamed by kb lint, links too."""

    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-250-lint-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("wiki/format/webpages", "inbox", "raw/webpages/artifacts"):
            (self.kb / d).mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))

    def test_lint_renames_an_over_budget_page_and_its_links(self):
        stem = "Web: " + "長" * 82          # 5 + 246 = 251 bytes: .md fits, .md.tmp doesn't
        self.assertGreater(len(stem.encode()), 248)
        w = self.kb / "wiki/format/webpages"
        # Shaped like real captures (raw_path and its raw): the follow-up gaps hid on pages without one.
        source_page(self.kb, stem, url="https://example.com/l")
        source_page(self.kb, "Web: Linker", url="https://example.com/k", body=BODY + f"\nSee [[{stem}]].")
        r = subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb, capture_output=True,
                           text=True, timeout=300, env=dict(os.environ, KB_ROOT=str(self.kb)))
        out = r.stdout + r.stderr
        names = [p.stem for p in w.glob("*.md")]
        self.assertNotIn(stem, names, out[-2000:])
        long = [n for n in names if n.startswith("Web: 長")]
        self.assertEqual(len(long), 1, names)
        self.assertTrue(fits(long[0]))
        self.assertIn(f"[[{long[0]}]]", (w / "Web: Linker.md").read_text(encoding="utf-8"), "the link follows the rename")
        # The checks after the rename read the page under its new name, not the one it left.
        self.assertNotIn("cannot read", out, out[-2000:])
        r2 = subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb, capture_output=True,
                            text=True, timeout=300, env=dict(os.environ, KB_ROOT=str(self.kb)))
        self.assertNotIn("byte budget", r2.stdout + r2.stderr, "a second lint finds nothing over the budget")


if __name__ == "__main__":
    unittest.main()

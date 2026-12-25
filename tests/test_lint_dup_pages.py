"""athena-26: kb lint reports pages that share a name, and X Articles captured twice.

12-02: 20 pages shared 5 titles and nothing said so (see bin/lib/dup_pages.py).
Invariants:
  * #54: two live wiki pages with one frontmatter title, or one file name in
    different folders (Obsidian matches link names case-insensitively, so
    "AI agents" and "AI Agents" collide), are reported with their paths;
    redirect stubs and `_`-prefixed index files are not pages for this;
  * #55: an X Article on two pages, one built from its article link and one
    from a post sharing it (same title, same opening line), is reported as a
    pair; a pair already on one page, or a raw marked merged_into, is not;
    one title with different text is not;
  * both are report-only (lint renames, moves or trashes no page for them), and fire through
    `kb lint` itself; check() runs only when they found something (#239 parity).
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
import dup_pages  # noqa: E402

PAD = ("\n\nPadding paragraph so the raw clears lint's thin-orphan threshold and stays put for "
       "the checks under test. " * 6)
TITLE = "Codex App 从0到1完整入门教程"
OPENING = "最近我发现，很多人第一次接触 Codex App 的反应不是“哇，好强”。"


def page(title, raw_path=None, extra=""):
    rp = f'raw_path: "{raw_path}"\n' if raw_path else ""
    return (f'---\ntitle: "{title}"\nsource_type: "webpage"\n{rp}tags: [webpage]\nrelated: []\n'
            f'summary: "s"\n{extra}---\n\n# {title}\n\nBody.\n\n## Connections\n\n- none\n')


def article_raw(source, opening=OPENING, extra=""):
    return f'---\ntitle: "{TITLE}"\nsource: "{source}"\n{extra}---\n\n# {TITLE}\n\n{opening}\n{PAD}'


def post_raw(source, opening=OPENING, extra=""):
    return (f'---\ntitle: "{TITLE}"\nsource: "{source}"\nauthor: "逸尘 @gengdaJ"\n{extra}---\n'
            f'# {TITLE}\n\n*逸尘 @gengdaJ · X Article*\n\n![Cover](https://pbs.twimg.com/media/a.jpg)\n\n'
            f'{opening}\n{PAD}')


class Vault(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-26-dup-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages", "wiki/topics",
                  "wiki/keywords"):
            (self.kb / d).mkdir(parents=True)

    def put(self, rel, text):
        p = self.kb / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def pair(self, a_extra="", p_extra="", p_opening=OPENING, same_page=False):
        a = "raw/webpages/artifacts/x-com-i-article-1.md"
        p = "raw/webpages/artifacts/x-com-gengdaj-status-2.md"
        self.put(a, article_raw("https://x.com/i/article/1", extra=a_extra))
        self.put(p, post_raw("https://x.com/gengdaJ/status/2", opening=p_opening, extra=p_extra))
        if same_page:
            self.put("wiki/format/webpages/X: Codex.md",
                     page("X: Codex", extra=f'raw_paths:\n  - "{a}"\n  - "{p}"\n'))
        else:
            self.put("wiki/format/webpages/X: Codex.md", page("X: Codex", a))
            self.put("wiki/format/webpages/X: Codex (gengdaj-status-2).md", page("X: Codex (2)", p))


class SharedNames(Vault):
    def test_a_shared_title(self):
        self.put("wiki/format/webpages/X: 逸尘 (1).md", page("X: 逸尘"))
        self.put("wiki/format/webpages/X: 逸尘 (2).md", page("X: 逸尘"))
        self.assertEqual(dup_pages.shared_names(str(self.kb)),
                         [("X: 逸尘", ["wiki/format/webpages/X: 逸尘 (1).md", "wiki/format/webpages/X: 逸尘 (2).md"])])

    def test_one_file_name_in_two_folders_any_case(self):
        self.put("wiki/topics/AI Agents.md", page("AI Agents"))
        self.put("wiki/keywords/AI agents.md", page("AI agents (keyword)"))
        got = dup_pages.shared_names(str(self.kb))
        self.assertEqual([g[1] for g in got], [["wiki/keywords/AI agents.md", "wiki/topics/AI Agents.md"]])

    def test_stubs_and_index_files_are_not_pages(self):
        self.put("wiki/format/webpages/X: A.md", page("X: A"))
        self.put("wiki/format/webpages/X: A old.md",
                 '---\ntitle: "X: A"\nredirect: true\nredirect_to: "X: A"\n---\n\n→ [[X: A]]\n')
        self.put("wiki/topics/_Contents.md", page("Contents"))
        self.put("wiki/keywords/_Contents.md", page("Contents"))
        self.assertEqual(dup_pages.shared_names(str(self.kb)), [])


class DoubleCaptures(Vault):
    def test_article_and_sharing_post_on_two_pages(self):
        self.pair()
        self.assertEqual(dup_pages.double_captures(str(self.kb)),
                         [("wiki/format/webpages/X: Codex.md", "wiki/format/webpages/X: Codex (gengdaj-status-2).md")])

    def test_already_one_page(self):
        self.pair(same_page=True)
        self.assertEqual(dup_pages.double_captures(str(self.kb)), [])

    def test_merged_raw(self):
        self.pair(p_extra='merged_into: "X: Codex"\n')
        self.assertEqual(dup_pages.double_captures(str(self.kb)), [])

    def test_one_title_different_text(self):
        self.pair(p_opening="A different post that happens to use the same headline.")
        self.assertEqual(dup_pages.double_captures(str(self.kb)), [])


class ThroughKbLint(Vault):
    def test_kb_lint_reports_both_and_changes_neither(self):
        self.pair()
        self.put("wiki/topics/AI Agents.md", page("AI Agents"))
        self.put("wiki/keywords/AI agents.md", page("AI agents (keyword)"))
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        watched = ["wiki/topics/AI Agents.md", "wiki/keywords/AI agents.md", "wiki/format/webpages/X: Codex.md",
                   "wiki/format/webpages/X: Codex (gengdaj-status-2).md"]
        r = subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb,
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                           env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
        out = r.stdout + r.stderr
        self.assertIn("Pages sharing a name", out)
        self.assertIn("wiki/keywords/AI agents.md", out)
        self.assertIn("X Article captured twice", out)
        self.assertIn("X: Codex (gengdaj-status-2)", out)
        # Report-only: lint renames, moves and trashes none of them (its other checks
        # may still tidy these scaffold pages' bodies; that is not this check's doing).
        for w in watched:
            self.assertTrue((self.kb / w).exists(), f"{w}: report-only, still where it was")
        self.assertEqual(list((self.kb / ".kb-trash").glob("*/deleted/**/*.md")), [],
                         "nothing trashed (modified/ holds copies of the pages it tidied)")


if __name__ == "__main__":
    unittest.main()

"""athena-25: a wiki page lists its Local Copy's sections, each linking there.

The user, 12-02, on the Perplexity post: the article's Contents sidebar
(built in the browser from its headings) didn't come with the page. Raws are
immutable, so the wiki page carries it: right under the Source · Local Copy
line, a `## Contents` list of the raw's ## and ### headings, each a link
to that heading in the raw ([[raw/...md#Heading|Heading]]), ### nested under
its ##. Only with 3 or more entries; past 30 entries the ### ones go, and
past 30 ## ones the list ends with a line pointing at the Local Copy. All
page types (user's choice, 12-02).

Kept in step everywhere a page body is written:
  - build_wiki_page (new pages, and lint's orphan-raw pages) puts it there;
  - bulk-llm-regen-summaries keeps it when it replaces the digest;
  - `kb lint` adds, updates or removes it on existing pages (a snapshot first,
    so `kb undo` reverses it), which is also the backfill.

Run from vault root:
    python3 -m pytest tests/test_contents_list.py -v
"""
from __future__ import annotations

import importlib.util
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

RAW = "raw/webpages/artifacts/perplexity-defended.md"
PERPLEXITY = """---
title: "How Perplexity defended against an autonomous AI attacker"
source: "https://perplexity.ai/hub/blog/how-perplexity-defended-against-an-autonomous-ai-attacker"
---

# How Perplexity defended against an autonomous AI attacker

Intro paragraph.

## Detection and continuous monitoring

Text.

#### Campaign timeline

Text.

## What the attacker tried

```bash
## not a heading: inside a fence
```

## Inside the attacker's agent harness

### Attack progression

### Worker runtime and autonomy

~~~
### also not a heading
~~~

## Defense takeaways
"""
WANT = f"""## Contents

- [[{RAW}#Detection and continuous monitoring|Detection and continuous monitoring]]
- [[{RAW}#What the attacker tried|What the attacker tried]]
- [[{RAW}#Inside the attacker's agent harness|Inside the attacker's agent harness]]
    - [[{RAW}#Attack progression|Attack progression]]
    - [[{RAW}#Worker runtime and autonomy|Worker runtime and autonomy]]
- [[{RAW}#Defense takeaways|Defense takeaways]]
"""


def _contents():
    import contents_list  # type: ignore
    return contents_list


class Build(unittest.TestCase):
    def test_the_perplexity_post(self):
        self.assertEqual(_contents().contents_section(RAW, PERPLEXITY), WANT)

    def test_fewer_than_three_entries_is_no_list(self):
        self.assertEqual(_contents().contents_section(RAW, "# T\n\n## One\n\n## Two\n\n#### Deep\n"), "")
        self.assertEqual(_contents().contents_section(RAW, "no headings at all\n"), "")

    def test_link_and_label_stay_links(self):
        # A `|` or `]]` would end the link; `#` and `^` start a subpath. The label
        # shows the heading's text; markdown links show their text.
        got = _contents().contents_section(RAW, "## A | B\n\n## [Install](#install)\n\n## C]] ^x #y\n")
        for line in got.splitlines()[2:]:
            self.assertEqual(line.count("[["), 1, line)
            self.assertEqual(line.count("]]"), 1, line)
            self.assertTrue(line.startswith("- [[") and line.endswith("]]"), line)
            target, label = line[4:-2].split("|")
            self.assertTrue(target.startswith(RAW + "#"), line)
            self.assertNotIn("#", target[len(RAW) + 1:], line)
            self.assertNotIn("^", target, line)
        self.assertIn("|Install]]", got)

    def test_emphasis_and_code_are_not_part_of_the_label(self):
        got = _contents().contents_section(RAW, "## **1. Introduction**\n\n## *Italic* and `code`\n\n"
                                                "## __2.1 Under__ snake_case_name\n")
        self.assertIn("|1. Introduction]]", got)
        self.assertIn("|Italic and code]]", got)
        self.assertIn("|2.1 Under snake_case_name]]", got)

    def test_a_repeated_heading_is_listed_once(self):
        got = _contents().contents_section(RAW, "## Usage\n\n## Setup\n\n## Usage\n\n## More\n")
        self.assertEqual(got.count("#Usage|"), 1, got)

    def test_past_thirty_entries_the_subsections_go(self):
        text = "".join(f"## S{i}\n\n### s{i}a\n\n" for i in range(20))
        got = _contents().contents_section(RAW, text)
        self.assertEqual(got.count("\n- [["), 20, got)
        self.assertNotIn("    - ", got)

    def test_past_thirty_sections_the_list_points_at_the_local_copy(self):
        text = "".join(f"## S{i}\n\n" for i in range(45))
        got = _contents().contents_section(RAW, text)
        self.assertEqual(got.count("\n- [["), 30, got)
        self.assertTrue(got.rstrip().endswith(f"- … 15 more sections in the [[{RAW}|Local Copy]]"), got)


class Untouched(unittest.TestCase):
    def test_a_page_without_sections_stays_byte_for_byte(self):
        import contents_list  # type: ignore
        for body in (f"[Source](x) · [[{RAW}|Local Copy]]\n## Key Findings\n",
                     f"[Source](x) · [[{RAW}|Local Copy]]\n\n\n\nText.\n", f"[[{RAW}|Local Copy]]"):
            self.assertEqual(contents_list.replace_contents(body, ""), body)
        self.assertIsNone(contents_list.replace_contents("no source line\n", "## Contents\n\n- x\n"))


class NewPages(unittest.TestCase):
    def test_build_wiki_page_puts_it_under_the_source_line(self):
        import wiki_page  # type: ignore
        page = wiki_page.build_wiki_page(
            title="Web: How Perplexity defended", summary="s", tags=["webpage"], related=[], body="b",
            source_type="webpage", raw_path=RAW, url="https://perplexity.ai/x",
            contents=_contents().contents_section(RAW, PERPLEXITY))
        src = page.index("|Local Copy]]\n")
        self.assertEqual(page[src:].split("\n\n", 1)[1].split("## Key Findings")[0], WANT + "\n")

    def test_build_wiki_page_without_contents_is_unchanged(self):
        import wiki_page  # type: ignore
        kw = dict(title="T", summary="s", tags=["webpage"], related=[], body="b", source_type="webpage",
                  raw_path=RAW, url="https://e.test/x")
        self.assertEqual(wiki_page.build_wiki_page(**kw), wiki_page.build_wiki_page(**kw, contents=""))
        self.assertNotIn("## Contents", wiki_page.build_wiki_page(**kw))


class Regen(unittest.TestCase):
    def test_the_digest_rewrite_keeps_the_contents(self):
        spec = importlib.util.spec_from_file_location("regen", ROOT / "scripts" / "bulk-llm-regen-summaries.py")
        regen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(regen)
        d = Path(tempfile.mkdtemp(prefix="athena-contents-regen-"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        regen.VAULT = d  # it writes only in its own vault
        p = d / "page.md"
        p.write_text('---\ntitle: "T"\nsummary: "old"\n---\n[Source](https://e.test) · '
                     f"[[{RAW}|Local Copy]]\n\n{WANT}\n## Key Findings\n\n*Pending*\n\n## Keywords\n[[webpage]]\n")
        regen.update_wiki_digest(p, "new", "## Key Findings\n\n- a\n\n## Relevance\n\nr")
        text = p.read_text()
        self.assertIn(f"|Local Copy]]\n\n{WANT}\n## Key Findings\n\n- a", text)
        self.assertEqual(text.count("## Contents"), 1)
        self.assertNotIn("*Pending*", text)


class Lint(unittest.TestCase):
    """`kb lint` keeps every page's list in step with its raw, the backfill included."""

    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-contents-lint-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("wiki/format/webpages", "inbox", "raw/webpages/artifacts"):
            (self.kb / d).mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        (self.kb / RAW).write_text(PERPLEXITY)
        self.page = self.kb / "wiki/format/webpages/Web: How Perplexity defended.md"

    def write_page(self, between=""):
        self.page.write_text(
            '---\ntitle: "Web: How Perplexity defended"\nsource_type: "webpage"\n'
            f'raw_path: "{RAW}"\nurl: "https://perplexity.ai/hub/blog/how-perplexity-defended-against-an-autonomous-ai-attacker"\n'
            'date_added: 2026-12-02\nlast_updated: 2026-12-02\ntags: [webpage]\nrelated:\nsummary: "s"\n---\n'
            f"[Source](https://perplexity.ai/x) · [[{RAW}|Local Copy]]\n\n{between}"
            "## Key Findings\n\n- one\n\n## Keywords\n[[webpage]]\n")

    def lint(self):
        r = subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), "lint"], cwd=self.kb,
                           capture_output=True, text=True, timeout=300, env=dict(os.environ, KB_ROOT=str(self.kb)))
        return r.stdout + r.stderr

    def snapshots(self):
        t = self.kb / ".kb-trash"
        return sorted(p.name for p in t.glob("*_lint")) if t.exists() else []

    def test_lint_adds_the_list_and_snapshots_first(self):
        self.write_page()
        before = self.page.read_text()
        out = self.lint()
        self.assertIn(f"|Local Copy]]\n\n{WANT}\n## Key Findings", self.page.read_text(), out)
        self.assertRegex(out, r"Fixed 1: .*Contents")
        snaps = self.snapshots()
        self.assertEqual(len(snaps), 1, (snaps, out))
        kept = list((self.kb / ".kb-trash" / snaps[0]).rglob(self.page.name))
        self.assertTrue(kept and kept[0].read_text() == before, "the old page is in the snapshot for kb undo")
        out2 = self.lint()
        self.assertNotRegex(out2, r"Contents")
        self.assertEqual(len(self.snapshots()), 1, "a second lint changes nothing")

    def test_section_links_are_not_dead_links(self):
        # The broken-link fix unwrapped every [[x#Heading]] (the file "x#Heading"
        # doesn't exist): it would strip each list the moment lint made it.
        other = self.kb / "wiki/format/webpages/Other.md"
        other.write_text('---\ntitle: "Other"\nsource_type: "webpage"\nraw_path: "raw/webpages/artifacts/o.md"\n'
                         'url: "https://e.test/o"\ndate_added: 2026-12-02\nlast_updated: 2026-12-02\ntags: [webpage]\n'
                         'related:\nsummary: "s"\n---\n## A\n')
        self.write_page("## Contents\n\n- [[old#Gone|Gone]]\n\n")
        self.page.write_text(self.page.read_text().replace(
            "## Key Findings\n\n- one\n", "## Key Findings\n\n- see [[Other#A]] and [[#Key Findings]]\n"))
        out = self.lint()
        text = self.page.read_text()
        self.assertIn("[[Other#A]]", text, out)
        self.assertIn("[[#Key Findings]]", text, out)
        self.assertIn(WANT, text, out)

    def test_lint_replaces_a_stale_list_and_removes_one_with_no_sections_left(self):
        self.write_page("## Contents\n\n- [[old#Gone|Gone]]\n\n")
        self.lint()
        text = self.page.read_text()
        self.assertEqual(text.count("## Contents"), 1)
        self.assertIn(WANT, text)
        self.assertNotIn("old#Gone", text)
        (self.kb / RAW).write_text("---\ntitle: x\n---\n\nShort raw, no sections.\n")
        self.lint()
        text = self.page.read_text()
        self.assertNotIn("## Contents", text)
        self.assertIn(f"|Local Copy]]\n\n## Key Findings", text)



class LinkTargetObsidianResolves(unittest.TestCase):
    """The link target is the heading AS WRITTEN with [ ] | # ^ turned into
    spaces (VM row athena-25-vm-e0f62eec-r2, 12-03: Obsidian's resolveSubpath
    reached all 15 fixture headings in that form; the label-based target
    missed '[Linked text](url) heading' and 'Nested [[Wiki Link|alias]]')."""

    def test_targets(self):
        from contents_list import contents_section
        raw = "# T\n\n" + "".join(f"## {h}\n\nx\n\n" for h in (
            "[Linked text](https://example.com) heading", "Nested [[Wiki Link|alias]]", "A | pipe",
            "Hash # inside", "Brackets [x] here", "**1. Bold introduction**"))
        out = contents_section("raw/r.md", raw)
        for target, label in (
                ("Linked text (https://example.com) heading", "Linked text heading"),
                ("Nested Wiki Link alias", "Nested alias"),
                ("A pipe", "A ｜ pipe"),
                ("Hash inside", "Hash # inside"),
                ("Brackets x here", "Brackets ［x］ here"),
                ("**1. Bold introduction**", "1. Bold introduction")):
            self.assertIn(f"[[raw/r.md#{target}|{label}]]", out)


class LongRows(unittest.TestCase):
    def test_a_heading_with_a_long_row_takes_no_time(self):
        import time
        from contents_list import _atx
        for row in (" ", "\t", "#", " #", "# ", "a "):
            for line in ("## a" + row * 50000 + "x", "## " + row * 50000):
                t = time.monotonic()
                _atx(line)
                self.assertLess(time.monotonic() - t, 1, ascii(line[:9]))
        for line, want in (("## a ## ", "a"), ("## a#", "a#"), ("# a b  #  ", "a b"), ("### a # b", "a # b"), ("##a", None), ("    ## a", None), ("## \u00a0a", "\u00a0a")):
            self.assertEqual((_atx(line) or (0, None))[1], want, line)


if __name__ == "__main__":
    unittest.main()

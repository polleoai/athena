"""Every free-text frontmatter reader reads #248-escaped values whole.

Writers escape a quote inside a value (note_safety.yaml_str), and since
then build_wiki_page keeps a summary's quotes. Three more readers used
regexes that stop at the first quote:

  * the All Pages dashboard (wiki_page.generate_page_index): the summary of
    `summary: "Covers the \\"blue/green\\" definition"` matched nothing
    and the page was listed with no summary;
  * kb list --project (kb_commands._list_projects): title/summary cut at the
    first quote, backslash left in;
  * kb reflect's insight dedup (reflect.gather_existing_insights): the same.

Invariant: each reads the value YAML reads (note_safety.fm_value).
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import note_safety  # noqa: E402

SUMMARY = 'Covers the "blue/green" definition and C:\\tools paths'
TITLE = 'Say "hi" to the page'
FM = (f'title: "{note_safety.yaml_inner(TITLE)}"\n'
      f'summary: "{note_safety.yaml_inner(SUMMARY)}"\n')


class FmReaders(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-readers-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)

    def test_fm_value_reads_escaped_quotes_and_backslashes(self):
        text = f"---\n{FM}date_added: 2026-05-07\n---\nbody\n"
        self.assertEqual(note_safety.fm_value(text, "summary"), SUMMARY)
        self.assertEqual(note_safety.fm_value(text, "title"), TITLE)
        self.assertEqual(note_safety.fm_value(text, "date_added"), "2026-05-07")
        self.assertIsNone(note_safety.fm_value(text, "missing"))

    def test_fm_value_reads_a_folded_value_whole(self):
        # Whole frontmatter goes through YAML, so a multi-line scalar reads as one value.
        text = "---\ntitle: T\nsummary: >-\n  first line\n  second line\n---\nbody\n"
        self.assertEqual(note_safety.fm_value(text, "summary"), "first line second line")

    def test_fm_value_reads_a_head_cut_mid_frontmatter(self):
        # Callers read the first N bytes; the closing --- may be past the cut.
        text = f"---\n{FM}tags: [a, b"
        self.assertEqual(note_safety.fm_value(text, "summary"), SUMMARY)

    def test_all_pages_dashboard_shows_the_whole_summary(self):
        import wiki_page
        d = self.kb / "wiki/format/webpages"
        d.mkdir(parents=True)
        (d / "P.md").write_text(f'---\n{FM}date_added: 2026-05-07\n---\nbody\n', encoding="utf-8")
        wiki_page.generate_page_index(str(self.kb))
        out = (self.kb / "wiki/dashboards/All Pages.md").read_text(encoding="utf-8")
        line = next(l for l in out.splitlines() if l.startswith("- [[P|"))
        # Written into the note body as text (md_text): it renders as the value.
        self.assertIn(f"[[P|{note_safety.md_text(TITLE)}]]", line)
        self.assertIn(note_safety.md_text(SUMMARY), line)

    def test_list_projects_reads_title_and_summary(self):
        import kb_commands
        p = self.kb / "projects/alpha"
        p.mkdir(parents=True)
        (p / "index.md").write_text(f'---\n{FM}status: active\n---\n', encoding="utf-8")
        proj = kb_commands._list_projects(str(self.kb))["projects"][0]
        self.assertEqual(proj["title"], TITLE)
        self.assertEqual(proj["summary"], SUMMARY[:80])

    def test_reflect_reads_insight_title_and_summary(self):
        import reflect
        d = self.kb / "wiki/insights"
        d.mkdir(parents=True)
        (d / "I.md").write_text(f'---\n{FM}---\n\n## Rules\n\n- r\n', encoding="utf-8")
        ins = reflect.gather_existing_insights(str(self.kb))[0]
        self.assertEqual(ins["title"], TITLE)
        self.assertEqual(ins["summary"], SUMMARY)


class Round2(unittest.TestCase):
    """The same reading in kb add's raw preprocessing, kb reflect's
    page titles and a head cut inside the summary line; and the kb create / kb insight
    writers that wrote title/summary by f-string (a quote broke the frontmatter)."""

    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-r2-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)

    def fm(self, path):
        import yaml
        t = Path(path).read_text(encoding="utf-8")
        return yaml.safe_load(t[4:t.index("\n---", 4)])

    def test_preprocess_content_decodes_the_raw_title(self):
        import wiki_page
        raw = f'---\n{FM}source: "https://e.com/a"\n---\n\n# x\n\nbody text\n'
        self.assertEqual(wiki_page.preprocess_content(raw)["title"], TITLE)

    def test_reflect_reads_whole_titles(self):
        import reflect
        d = self.kb / "wiki/format/webpages"
        d.mkdir(parents=True)
        (d / "P.md").write_text(f'---\n{FM}---\nbody\n', encoding="utf-8")
        self.assertEqual(reflect.read_referenced_pages(str(self.kb), ["P"])["P"]["title"], TITLE)
        self.assertEqual(reflect.gather_recent_wiki_changes(str(self.kb))[0]["title"], TITLE)

    def test_fm_value_decodes_a_summary_line_the_head_cuts(self):
        text = f'---\ntitle: T\nsummary: "{note_safety.yaml_inner(SUMMARY)}'
        cut = text[: text.index("green") + 3]          # inside the value, after an escaped quote
        self.assertEqual(note_safety.fm_value(cut, "summary"), 'Covers the "blue/gre')
        self.assertEqual(note_safety.fm_value(text[:-2] + "\\", "summary"), SUMMARY[:-2])  # a cut right after a lone backslash drops it

    def test_kb_create_writes_quotes_through_the_serializer(self):
        import kb_commands
        name = 'Say "hi" hub'
        for kind in ("project", "topic", "insight"):
            r = kb_commands.kb_create(str(self.kb), f"{name} {kind}", page_type=kind, description='a "quoted" goal')
            self.assertIn(r["status"], ("created", "ok"), r)
            fm = self.fm(self.kb / r["file_path"])
            self.assertEqual(fm["title"], f"{name} {kind}", kind)
            self.assertEqual(fm["summary"], 'a "quoted" goal', kind)

    def test_kb_insight_writes_a_quoted_title_through_the_serializer(self):
        import wiki_page
        r = wiki_page.create_insight_page(str(self.kb), 'Why "boring" wins')
        fm = self.fm(self.kb / r["file_path"])
        self.assertEqual(fm["title"], 'Why "boring" wins')


if __name__ == "__main__":
    unittest.main()

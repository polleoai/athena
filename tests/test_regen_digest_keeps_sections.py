"""athena-29 H1: the digest regen rewrites the digest and nothing else.

update_wiki_digest (scripts/bulk-llm-regen-summaries.py), which auto-ingest
runs on every new page, replaced everything from the Local Copy line to
"## Connections"/"## Keywords", or to the end of the page when neither was
there. Sweep of 12-03:
  * a page with ## Media (lint #47's images), ## Slides or a user section and no
    Connections/Keywords lost all of it;
  * a user section between the digest and Connections was replaced;
  * a merged page (raw_paths) lost page two's heading and body;
  * a page with no Local Copy line kept only its first line.

Invariants:
  * the regen owns the digest: the text right under the Source line and the
    digest sections (Key Findings, Methods / Architecture, Notable Quotes,
    Relevance, and the older template's Key Points, Capabilities, ...);
  * its region ends at the first heading it does not own; every line from
    there on is kept;
  * merged pages and pages without a Local Copy line are left alone;
  * a second regen with the same digest changes nothing.
"""
from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("regen_h1", ROOT / "scripts" / "bulk-llm-regen-summaries.py")
regen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(regen)

FM = '---\ntitle: "T"\nraw_path: "raw/webpages/artifacts/t.md"\nsummary: "old"\n---\n'
SRC = "[Source](https://e.com) · [[raw/webpages/artifacts/t.md|Local Copy]]"
NEW = "## Key Findings\n\n- fresh\n\n## Relevance\n\nwhy"


class _Page(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="athena-29-h1-"))
        regen.VAULT = self.d  # it writes only in its own vault
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def regen(self, body, fm=FM):
        p = self.d / "p.md"
        p.write_text(fm + body, encoding="utf-8")
        regen.update_wiki_digest(p, "new summary", NEW)
        first = p.read_text(encoding="utf-8")
        regen.update_wiki_digest(p, "new summary", NEW)
        self.assertEqual(p.read_text(encoding="utf-8"), first, "a second regen changes nothing")
        return first


class Digest(_Page):
    def test_media_after_the_digest_without_connections_is_kept(self):
        out = self.regen(f"{SRC}\n\n## Key Findings\n\n- old\n\n## Media\n\n![](https://pbs.twimg.com/a.jpg)\n")
        self.assertIn("## Media\n\n![](https://pbs.twimg.com/a.jpg)", out)
        self.assertIn("- fresh", out)
        self.assertNotIn("- old", out)

    def test_slides_and_their_notes_are_kept(self):
        out = self.regen(f"{SRC}\n\n## Key Findings\n\n- old\n\n## Slides\n\n![[s1.png]]\n\n### My take\n\nnote\n")
        for line in ("## Slides", "![[s1.png]]", "### My take", "note"):
            self.assertIn(line, out)

    def test_a_user_section_before_connections_is_kept(self):
        out = self.regen(f"{SRC}\n\n## Key Findings\n\n- old\n\n## My notes\n\nmine\n\n## Connections\n\n- [[X]]\n")
        self.assertIn("## My notes\n\nmine", out)
        self.assertIn("## Connections\n\n- [[X]]", out)
        self.assertLess(out.index("- fresh"), out.index("## My notes"))

    def test_older_template_sections_are_still_replaced(self):
        out = self.regen(f"{SRC}\n\n## Key Points\n\n- legacy\n\n## Capabilities\n\n- legacy too\n\n## Keywords\n[[webpage]]\n")
        self.assertNotIn("legacy", out)
        self.assertIn("- fresh", out)
        self.assertIn("## Keywords\n[[webpage]]", out)

    def test_a_merged_page_is_left_alone(self):
        fm = ('---\ntitle: "M"\nraw_paths:\n  - "raw/webpages/artifacts/a.md"\n  - "raw/webpages/artifacts/b.md"\n'
              'summary: "old"\n---\n')
        body = (f"{SRC}\n\n## Key Findings\n\n- a\n\n## Page Two\n\n[[raw/webpages/artifacts/b.md|Local Copy]]\n\n"
                "- b\n\n## Connections\n\n- [[X]]\n")
        p = self.d / "m.md"
        p.write_text(fm + body, encoding="utf-8")
        self.assertFalse(regen.update_wiki_digest(p, "new summary", NEW))
        self.assertEqual(p.read_text(encoding="utf-8"), fm + body)

    def test_a_page_without_a_local_copy_line_is_left_alone(self):
        body = "Some first line.\n\n## Key Findings\n\n- old\n\n## Notes\n\nkeep\n"
        p = self.d / "n.md"
        p.write_text(FM + body, encoding="utf-8")
        self.assertFalse(regen.update_wiki_digest(p, "new summary", NEW))
        self.assertEqual(p.read_text(encoding="utf-8"), FM + body)



class ReviewRound1(_Page):
    """Review of c72229fd (12-04 night)."""

    def test_an_off_template_heading_in_the_llm_body_is_rejected(self):
        ok, why = regen.quality_check_body(NEW + "\n\n## Connections\n\n- [[Y]] llm")
        self.assertFalse(ok)
        self.assertIn("heading", why)
        self.assertFalse(regen.quality_check_body(NEW + "\n\n## Limitations\n\nx")[0])
        self.assertTrue(regen.quality_check_body(NEW)[0])

    def test_pages_it_would_skip_are_known_before_the_llm_call(self):
        merged = ('---\ntitle: "M"\nraw_paths:\n  - "raw/a.md"\n  - "raw/b.md"\n---\n'
                  f"{SRC}\n\n## Key Findings\n\n- a\n")
        self.assertEqual(regen.skip_reason(merged), "merged")
        self.assertEqual(regen.skip_reason(FM + "No source line.\n\n## Key Findings\n\n- a\n"), "no-source-line")
        self.assertIsNone(regen.skip_reason(FM + f"{SRC}\n\n## Key Findings\n\n- a\n"))
        src = (ROOT / "scripts" / "bulk-llm-regen-summaries.py").read_text(encoding="utf-8")
        main = src[src.index("def main("):]
        self.assertLess(main.index("skip_reason("), main.index("call_claude_for_digest("),
                        "decided before the LLM is paid for")

    def test_an_older_template_heading_is_a_users_section_on_a_current_template_page(self):
        out = self.regen(f"{SRC}\n\n## Key Findings\n\n- old\n\n## Summary\n\nMY OWN NOTES\n\n## Connections\n\n- [[X]]\n")
        self.assertIn("## Summary\n\nMY OWN NOTES", out)

    def test_a_heading_inside_a_code_fence_does_not_end_the_digest(self):
        out = self.regen(f"{SRC}\n\n## Methods / Architecture\n\n```md\n## Usage\nold code\n```\n\n## Connections\n\n- [[X]]\n")
        self.assertNotIn("old code", out)
        self.assertEqual(out.count("```"), 0, "no half fence left behind")
        self.assertIn("## Connections\n\n- [[X]]", out)

    def test_a_local_copy_link_below_the_first_heading_is_not_the_source_line(self):
        body = ("Intro without a source link.\n\n## Key Findings\n\n- old\n\n## Connections\n\n"
                "- [[raw/webpages/artifacts/t.md|Local Copy]] keep me\n- [[X]] keep me too\n\n## Keywords\n[[w]]\n")
        p = self.d / "s.md"
        p.write_text(FM + body, encoding="utf-8")
        self.assertFalse(regen.update_wiki_digest(p, "new summary", NEW))
        self.assertEqual(p.read_text(encoding="utf-8"), FM + body)



class ReviewRound2(_Page):
    """Review round 2 (12-04): the fence tracker and mixed old/new pages."""

    def test_an_unclosed_fence_never_extends_the_digest(self):
        out = self.regen(f"{SRC}\n\n## Key Findings\n\n```py\nx=1\n\n## Media\n\n![](https://e.com/a.jpg)\n\n"
                         "## Connections\n\n- [[X]]\n")
        self.assertIn("## Media\n\n![](https://e.com/a.jpg)", out)
        self.assertIn("## Connections\n\n- [[X]]", out)

    def test_inline_triple_backticks_are_not_a_fence(self):
        out = self.regen(f"{SRC}\n\n## Key Findings\n\n```ls -la``` quoted\n\n## Media\n\n"
                         "![](https://e.com/a.jpg)\n\n## Connections\n\n- [[X]]\n")
        self.assertIn("## Media\n\n![](https://e.com/a.jpg)", out)
        self.assertIn("## Connections\n\n- [[X]]", out)

    def test_older_headings_before_the_current_ones_are_the_digests(self):
        out = self.regen(f"{SRC}\n\n## Overview\n\nold overview\n\n## Key Findings\n\n- old\n\n## Connections\n\n- [[X]]\n")
        self.assertNotIn("old overview", out)
        self.assertNotIn("- old", out)
        self.assertEqual(out.count("## Key Findings"), 1)


if __name__ == "__main__":
    unittest.main()

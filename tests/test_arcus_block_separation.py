"""Consumer verify for arcus#26: arcus's converter output, through
athena's own webpage post-processing, keeps a block after a list or a quote
as its own paragraph.

athena's path: arcus html2md.mjs (or slide_deck for reveal.js decks)
-> arcus_html._clean_webpage_body -> arcus_html._build_athena_body -> the raw.
Before #26 a paragraph right after </ul> or </blockquote> got no blank line,
so in CommonMark it was a lazy continuation and joined the item or quote.

Also pinned here: athena adds no second escape to arcus's escaped Markdown
(a "\\[" in the raw would show a stray backslash), and an inline-code "::"
keeps html2md's zero-width space (no backslash, which a code span shows).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

try:
    from arcus.provider_runtime.providers.html import _athena_fetch_page as fp  # type: ignore
    from arcus.provider_runtime.providers.html import slide_deck  # type: ignore
    HAVE_ARCUS = True
except ImportError:
    HAVE_ARCUS = False

ZWSP = "​"


def _athena_body(arcus_md: str) -> str:
    import arcus_html  # type: ignore
    cleaned = arcus_html._clean_webpage_body(arcus_md, title="t")
    return arcus_html._build_athena_body(cleaned, date_str="2026-11-26",
                                         content_lines=cleaned.count("\n") + 1)


def _html2md(body: str) -> str:
    html2md = Path(fp.__file__).with_name("html2md.mjs")
    r = subprocess.run(["node", str(html2md), "--base-url", "https://ok.test/p"],
                       input=f"<html><body><article>{body}</article></body></html>",
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return r.stdout.strip()


@unittest.skipUnless(HAVE_ARCUS, "arcus-provider-runtime not installed")
@unittest.skipIf(shutil.which("node") is None, "html2md needs node")
class Html2mdThroughAthena(unittest.TestCase):
    CASES = [
        ("<p>x</p><ul><li>a</li><li>b</li></ul><p>after</p>", "x\n\n- a\n- b\n\nafter"),
        # arcus 0.13.0 keeps a numbered list's numbers (0.12.0 made them bullets),
        # and drops an empty numbered item as it does an empty bullet.
        ("<ol><li>a</li></ol><p>after</p>", "1. a\n\nafter"),
        ("<ol><li>a</li><li></li></ol><p>after</p>", "1. a\n\nafter"),
        ("<ul><li>a</li></ul><div>after</div>", "- a\n\nafter"),
        ("<ul><li>a</li></ul>after", "- a\n\nafter"),
        ("before<ul><li>a</li></ul>", "before\n\n- a"),
        ("<blockquote>q</blockquote><p>after</p>", "> q\n\nafter"),
        ("<blockquote>q</blockquote>after", "> q\n\nafter"),
        ("before<blockquote>q</blockquote>", "before\n\n> q"),
        # The share-button residue athena strips must not cost the blank line.
        ("<ul><li>a</li><li></li></ul><p>after</p>", "- a\n\nafter"),
    ]

    def test_block_after_list_or_quote_is_its_own_paragraph(self):
        for html, want in self.CASES:
            with self.subTest(html=html):
                body = _athena_body(_html2md(html))
                self.assertIn("## Content\n\n" + want + "\n", body)

    def test_no_second_escape(self):
        body = _athena_body(_html2md("<p>a [b] c &lt;d&gt; *e*</p>"))
        self.assertIn("\\[b\\]", body)
        self.assertNotIn("\\\\[", body)

    def test_inline_code_field_has_no_backslash(self):
        body = _athena_body(_html2md("<p>see <code>key::value</code> here</p>"))
        self.assertIn("key:" + ZWSP + ":value", body)
        self.assertNotIn(":\\:", body)


@unittest.skipUnless(HAVE_ARCUS, "arcus-provider-runtime not installed")
class SlideDeckThroughAthena(unittest.TestCase):
    def test_slide_text_after_a_list_is_its_own_paragraph(self):
        slide = "<section><p>x</p><ul><li>a</li><li>b</li></ul><p>after</p></section>"
        page = ("<html><head><title>t</title></head><body><div class=\"reveal\">"
                f"<div class=\"slides\">{slide * 3}</div></div></body></html>")
        deck = slide_deck.parse_deck(page, url="https://ok.test/deck")
        self.assertIsNotNone(deck)
        self.assertIn("x\n\n- a\n- b\n\nafter", _athena_body(deck.markdown))


if __name__ == "__main__":
    unittest.main()

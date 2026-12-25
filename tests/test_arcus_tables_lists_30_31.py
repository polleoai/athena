"""arcus#30 + #31, Athena's side: tables and lists reach Athena's capture as Markdown.

arcus 0.12.0 flattened an HTML table to loose text (#30), lost a child list's
nesting, and renumbered every <ol> from 1, ignoring start, value and reversed
(#31). The fix (arcus 142e273) writes tables as GFM pipe tables in place, child
lists indented under their parent item, and an <ol>'s own numbers.

This runs Athena's own path (bin/lib/arcus_html.extract_html_url, arcus's
Factory, the browser render) on loopback pages, like tests/test_arcus_videos.py.

Invariants:
  * a data table is a pipe table in place, its header row first; with no
    <th>, the first row is the header; a | in a cell is escaped;
  * a child list is indented under its parent item, between the paragraphs
    around it;
  * an <ol> keeps start, value and reversed;
  * a fenced code block keeps its indentation and blank lines (the fetch
    path's cleanup used to flatten indented lines after html2md);
  * a page with no table and no list comes out byte for byte as arcus 0.12.0
    wrote it (tests/fixtures/arcus-0.12.0-plain/*.md, made by 0.12.0 from
    the same pages: --regen-golden below).

Run from vault root (needs arcus and Playwright's Chromium):
    python3 -m pytest tests/test_arcus_tables_lists_30_31.py -v
Golden regeneration (only on arcus 0.12.0, which is what they pin):
    python3 tests/test_arcus_tables_lists_30_31.py --regen-golden
"""
from __future__ import annotations

import http.server
import importlib.metadata
import importlib.util
import sys
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import url_safety  # type: ignore  # noqa: E402

HAVE_ARCUS = importlib.util.find_spec("arcus") is not None
GOLDEN = ROOT / "tests" / "fixtures" / "arcus-0.12.0-plain"

PROSE = [f"Paragraph {n} of the stand-in page. " + ("It says enough to be a real paragraph of prose. " * 4)
         for n in range(4)]


def _page(title: str, inner: str) -> str:
    return (f"<!doctype html><html><head><title>{title}</title></head><body><main><article><h1>{title}</h1>"
            f"<p>{PROSE[0]}</p>{inner}<p>{PROSE[1]}</p></article></main></body></html>")


CODE = "def f(items):\n    for x in items:\n        - not a bullet\n\n    return 1\n"

PAGES = {
    "/table": _page("Table", "<table><thead><tr><th>Name</th><th>Score</th></tr></thead>"
                             "<tbody><tr><td>Ada</td><td>1</td></tr><tr><td>Bob</td><td>2</td></tr></tbody></table>"),
    "/table-noth": _page("Table without th", "<table><tr><td>k</td><td>v</td></tr><tr><td>1</td><td>2</td></tr>"
                                             "<tr><td>a|b</td><td>c</td></tr></table>"),
    "/nested": _page("Nested", "<ul><li>one</li><li>two<ul><li>a</li><li>b</li></ul></li><li>three</li></ul>"),
    "/ol": _page("Ordered", '<ol start="10"><li>ten</li><li>eleven</li></ol><p>between</p>'
                            '<ol reversed><li>x</li><li>y</li><li>z</li></ol><p>and</p>'
                            '<ol><li value="5">five</li><li>six</li></ol>'),
    "/ol-nested": _page("Ordered nested", "<ol><li>fruits<ul><li>apple</li><li>banana</li></ul></li>"
                                          "<li>veg</li></ol>"),
    # Code the fetch path's cleanup used to flatten: 4- and 8-space lines, an
    # indented "- " line, a blank line inside the block.
    "/code": _page("Code", "<pre><code>" + CODE + "</code></pre>"),
    # Neither a table nor a list: must not change by a byte.
    "/plain-prose": _page("Plain prose", f"<h2>Section</h2><p>{PROSE[2]}</p><blockquote><p>{PROSE[3]}</p>"
                                         "</blockquote>"),
    "/plain-mixed": _page("Plain mixed", '<h2>Code and links</h2><p>See <a href="https://example.org/a">a link</a>,'
                                         " <strong>bold</strong>, <em>em</em> and <code>x|y</code>.</p>"
                                         "<pre><code>make\n  test\n</code></pre><h3>Deeper</h3>"
                                         f"<p>{PROSE[2]}</p><hr><p>{PROSE[3]}</p>"),
}
PLAIN = ("/plain-prose", "/plain-mixed")


class _Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = PAGES.get(urlsplit(self.path).path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((body or "not here").encode())

    def log_message(self, *a):
        pass


class _Capture:
    """Athena's own capture path against a loopback server."""

    def __enter__(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        real = url_safety.internal_url_reason
        self.stack = ExitStack()
        # The loopback test server only: every other address keeps Athena's policy.
        self.stack.enter_context(mock.patch.object(
            url_safety, "internal_url_reason",
            lambda u: "" if urlsplit(u).hostname == "127.0.0.1" else real(u)))
        self.stack.enter_context(mock.patch.object(url_safety, "_address_is_internal", lambda ip: False))
        import arcus_html  # type: ignore
        self.arcus_html = arcus_html
        return self

    def body(self, path: str) -> str:
        body, _images, _meta = self.arcus_html.extract_html_url(url=self.base + path)
        # The port is the only part of a capture that differs run to run.
        return body.replace(self.base, "http://127.0.0.1:PORT")

    def __exit__(self, *exc):
        self.stack.close()
        self.srv.shutdown()
        self.srv.server_close()


def _golden_name(path: str) -> str:
    return path.strip("/") + ".md"


@unittest.skipUnless(HAVE_ARCUS, "arcus-provider-runtime not installed")
class TablesAndLists(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cap = _Capture().__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.cap.__exit__(None, None, None)

    def assertBetweenProse(self, body, block):
        at = body.find(block)
        self.assertNotEqual(at, -1, f"{block!r} not in the body:\n{body[:3000]}")
        self.assertLess(body.find(PROSE[0][:60]), at, "comes after the paragraph before it")
        self.assertGreater(body.find(PROSE[1][:60]), at, "comes before the paragraph after it")

    def test_a_data_table_is_a_pipe_table_in_place(self):
        body = self.cap.body("/table")
        self.assertBetweenProse(body, "| Name | Score |\n| --- | --- |\n| Ada | 1 |\n| Bob | 2 |")

    def test_without_th_the_first_row_is_the_header_and_a_pipe_is_escaped(self):
        body = self.cap.body("/table-noth")
        self.assertBetweenProse(body, "| k | v |\n| --- | --- |\n| 1 | 2 |\n| a\\|b | c |")

    def test_a_child_list_is_indented_under_its_parent(self):
        body = self.cap.body("/nested")
        self.assertBetweenProse(body, "- one\n- two\n  - a\n  - b\n- three")

    def test_an_ordered_list_keeps_start_reversed_and_value(self):
        body = self.cap.body("/ol")
        for block in ("10. ten\n11. eleven", "3. x\n2. y\n1. z", "5. five\n6. six"):
            with self.subTest(block=block):
                self.assertBetweenProse(body, block)

    def test_a_list_nested_in_an_ordered_item(self):
        body = self.cap.body("/ol-nested")
        self.assertBetweenProse(body, "1. fruits\n   - apple\n   - banana\n2. veg")

    def test_a_fenced_code_block_keeps_its_indentation_and_blank_lines(self):
        body = self.cap.body("/code")
        self.assertBetweenProse(body, CODE.rstrip("\n"))
        at = body.find(CODE.rstrip("\n"))
        fence = body[:at].rstrip("\n").rsplit("\n", 1)[-1]
        self.assertTrue(fence.startswith("```"), f"the code is not in a fence:\n{body[max(0, at - 200):at + 200]}")

    def test_a_page_without_tables_or_lists_is_byte_identical_to_0_12_0(self):
        for path in PLAIN:
            with self.subTest(page=path):
                want = (GOLDEN / _golden_name(path)).read_text(encoding="utf-8")
                self.assertEqual(self.cap.body(path), want)


def _regen_golden() -> int:
    have = importlib.metadata.version("arcus-provider-runtime")
    if have != "0.12.0":
        print(f"refusing: the goldens are arcus 0.12.0's output; this is {have}", file=sys.stderr)
        return 2
    GOLDEN.mkdir(parents=True, exist_ok=True)
    with _Capture() as cap:
        for path in PLAIN:
            (GOLDEN / _golden_name(path)).write_text(cap.body(path), encoding="utf-8")
            print(f"wrote {GOLDEN / _golden_name(path)}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--regen-golden"]:
        sys.exit(_regen_golden())
    unittest.main()

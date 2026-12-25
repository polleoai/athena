"""In a real browser: a page's relative links keep their address.

Reported 2026-12-14: the browser capture of https://github.com/Example-Org
saved its list of repositories as plain text. GitHub writes those links
as "/Example-Org/Widget"; the walkers (scripts/lib/browser-extract.js) read
the attribute as written and note-safety's markdownUrl accepts http(s) only,
so every relative link lost its address on every browser-captured page.

Here, in headless Chromium (sandbox on, the page served at its real https URL
by a route, every other request aborted), both walkers (the BrowserWindow
walker and the X Article walker) must:
  * resolve relative, root-relative, query-only and protocol-relative links
    against the page (and a <base href>, as the browser does);
  * keep dropping what was never a web link: fragment-only, javascript:, data:,
    mailto: (text only, as before);
  * keep absolute links unchanged;
and the X Article walker resolves a relative image source the same way.
The resolved markdown still passes walker-guard unchanged (scripts/lib/walker-guard.js).

No Chromium is a failure, not a skip.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

SOURCES_JS = r"""
const b = require(require("path").resolve("scripts/lib/browser-extract"));
process.stdout.write(JSON.stringify({ browser: b.BROWSER_EXTRACT_JS, xarticle: b.X_ARTICLE_EXTRACT_JS }));
"""
GUARD_JS = r"""
const g = require(require("path").resolve("scripts/lib/walker-guard")).guardWalkerMarkdown;
let s = ""; process.stdin.on("data", (d) => (s += d)).on("end", () => {
  const out = {}; for (const [k, v] of Object.entries(JSON.parse(s))) out[k] = g(v);
  process.stdout.write(JSON.stringify(out));
});
"""

PAGE_URL = "https://github.com/Example-Org"

# GitHub's profile markup, cut down: each popular repo is a root-relative link.
PROFILE = """<h2>Popular repositories</h2><ol>
<li><div><a href="/Example-Org/Widget"><span class="repo">Widget</span></a> Public</div></li>
<li><div><a href="/Example-Org/Gadget"><span class="repo">Gadget</span></a> Public</div></li>
</ol>"""

# (id, inner html, markdown that must appear, markdown that must not)
LINKS = [
    ("root-relative", '<p><a href="/Example-Org/Widget">Widget</a></p>',
     "[Widget](https://github.com/Example-Org/Widget)", None),
    ("path-relative", '<p><a href="settings">Settings</a></p>',
     "[Settings](https://github.com/settings)", None),
    ("query-only", '<p><a href="?tab=followers">12 followers</a></p>',
     "[12 followers](https://github.com/Example-Org?tab=followers)", None),
    ("protocol-relative", '<p><a href="//example.com/x">Ex</a></p>',
     "[Ex](https://example.com/x)", None),
    ("dot-segments", '<p><a href="../a/./b">Up</a></p>',
     "[Up](https://github.com/a/b)", None),
    ("absolute-unchanged", '<p><a href="https://example.org/p?q=1">Abs</a></p>',
     "[Abs](https://example.org/p?q=1)", None),
    ("fragment-only", '<p><a href="#readme">Readme</a></p>', "Readme", "](https://"),
    ("javascript", '<p><a href="javascript:alert(1)">Click</a></p>', "Click", "]("),
    ("data", '<p><a href="data:text/html,x">Data</a></p>', "Data", "]("),
    ("mailto", '<p><a href="mailto:a@b.c">Mail</a></p>', "Mail", "]("),
    # Disguised schemes go through the resolver and still are no link.
    ("js-tab", '<p><a href="java&#9;script:alert(1)">Tab</a></p>', "Tab", "]("),
    ("js-mixed-case", '<p><a href="JaVaScRiPt:alert(1)">Mixed</a></p>', "Mixed", "]("),
    ("js-leading-space", '<p><a href="  javascript:alert(1)">Space</a></p>', "Space", "]("),
    ("js-control", '<p><a href="&#1;javascript:alert(1)">Ctl</a></p>', "Ctl", "]("),
    ("parens-escaped", '<p><a href="/w/A_(b)">Wiki</a></p>',
     "[Wiki](https://github.com/w/A_%28b%29)", None),
    # An absolute address is kept as written, not normalized (no added "/", no lower-casing).
    ("absolute-as-written", '<p><a href="https://Example.org">Host</a></p>',
     "[Host](https://Example.org)", None),
]
# The browser walker writes a link whose text is its own address as the bare
# address (Obsidian links it), resolved or not.
BARE = ('<p><a href="/Example-Org/Widget">https://github.com/Example-Org/Widget</a></p>',
        "https://github.com/Example-Org/Widget")


X_URL = "https://x.com/someone/article/1"
X_CHROME = """<div><a href="/someone">Some Name</a></div>
<div><a href="/someone">@someone</a></div>
<div><a href="/someone/article/1/analytics">43K</a></div>
<div><a href="/someone/article/1/likes">120</a></div>
<div><a href="/someone/article/1/retweets">16</a></div>
<p>The article body starts here, and it is long enough to be prose.</p>"""

# Linked counters between the title and the body, and a linked "Read N replies".
X_MIDDLE = """<p>A title long enough to read as prose here</p>
<div><a href="/someone/article/1/analytics">43K</a></div>
<div><a href="/someone/article/1/likes">120</a></div>
<div><a href="/someone/article/1/retweets">16</a></div>
<p>The body follows the counters, and it is long enough to be prose.</p>
<div><a href="/someone/status/1">Read 12 replies</a></div>"""


def plain_page(inner: str, head: str = "") -> str:
    return f"<html><head><title>Fixture</title>{head}</head><body><article>{inner}</article></body></html>"


def x_article_page(inner: str, head: str = "") -> str:
    return (f"<html><head>{head}</head><body><div data-testid=\"longformRichTextComponent\">"
            f"<div data-contents=\"true\">{inner}</div></div></body></html>")


def node(code: str, stdin: str = "") -> str:
    return subprocess.run([NODE, "-e", code], cwd=ROOT, input=stdin, capture_output=True,
                          text=True, timeout=60, check=True).stdout


class WalkerLinksChromium(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise AssertionError("node not on PATH: the walker sources are JS")
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise AssertionError(f"playwright not installed: {e}")
        src = json.loads(node(SOURCES_JS))
        fixtures: dict[str, tuple[str, str]] = {}
        for cid, inner, _, _ in LINKS:
            fixtures[f"browser:{cid}"] = (plain_page(inner), src["browser"])
            fixtures[f"xarticle:{cid}"] = (x_article_page(inner), src["xarticle"])
        fixtures["browser:profile"] = (plain_page(PROFILE), src["browser"])
        fixtures["browser:bare"] = (plain_page(BARE[0]), src["browser"])
        for cid, href in (("card-relative", "/blog/post"), ("card-absolute", "https://example.com/blog/post")):
            fixtures[f"browser:{cid}"] = (plain_page(f'<div><a href="{href}"><h3>Title</h3><p>Excerpt</p></a></div>'),
                                          src["browser"])
        # Review 2: text split by <div>/<br> (list items, table cells) is still one link.
        for cid, inner in (("li-divs", '<ul><li><a href="/p"><div>T</div><div>D</div></a></li></ul>'),
                           ("td-divs", '<table><tr><td><a href="/p"><div>T</div><div>D</div></a></td></tr></table>'),
                           ("br-split", '<p><a href="/p">T<br>D</a></p>'),
                           ("solo-heading", '<div><a href="/x"><h3>Solo</h3></a></div>'),
                           ("two-paragraphs", '<div><a href="/p"><p>One</p><p>Two</p></a></div>')):
            fixtures[f"browser:{cid}"] = (plain_page(inner), src["browser"])
        # Review 1: X writes author, handle, counters as relative links; they are chrome, not prose.
        fixtures["browser:x-chrome"] = (plain_page(X_CHROME), src["browser"])
        fixtures["browser:x-middle"] = (plain_page(X_MIDDLE), src["browser"])
        base = '<base href="https://docs.example.com/v2/">'
        fixtures["browser:base-href"] = (plain_page('<p><a href="guide">Guide</a></p>', base), src["browser"])
        fixtures["xarticle:base-href"] = (x_article_page('<p><a href="guide">Guide</a></p>', base), src["xarticle"])
        fixtures["xarticle:img-relative"] = (
            x_article_page('<figure><img src="/media/pic.jpg?name=small"></figure>'), src["xarticle"])

        cls.out: dict[str, object] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, chromium_sandbox=True)  # Security Rule 12; Playwright's default is off
            try:
                ctx = browser.new_context(java_script_enabled=True, service_workers="block")
                for key, (html, js) in fixtures.items():
                    page = ctx.new_page()
                    try:
                        url = X_URL if key.startswith("browser:x-") else PAGE_URL

                        def serve(body, url):  # Playwright passes (route, request): bind the page here
                            def handler(route, *_):
                                if route.request.url == url:
                                    route.fulfill(status=200, content_type="text/html", body=body)
                                else:
                                    route.abort()
                            return handler
                        page.route("**/*", serve(html, url))
                        page.goto(url, wait_until="domcontentloaded")
                        try:
                            v = page.evaluate(js)
                            cls.out[key] = v.get("text") if isinstance(v, dict) else v
                        except Exception as e:  # a walker that throws is no capture
                            cls.out[key] = {"threw": str(e)[:200]}
                    finally:
                        page.close()
            finally:
                browser.close()

    def md(self, key: str) -> str:
        v = self.out[key]
        self.assertIsInstance(v, str, f"{key}: {v}")
        return v

    def test_links_resolve_against_the_page(self):
        for walker in ("browser", "xarticle"):
            for cid, _, want, never in LINKS:
                with self.subTest(walker=walker, case=cid):
                    got = self.md(f"{walker}:{cid}")
                    self.assertIn(want, got, f"{walker}:{cid} got {got!r}")
                    if never:
                        self.assertNotIn(never, got, f"{walker}:{cid} got {got!r}")

    def test_github_profile_keeps_its_repo_links(self):
        got = self.md("browser:profile")
        self.assertIn("[Widget](https://github.com/Example-Org/Widget)", got)
        self.assertIn("[Gadget](https://github.com/Example-Org/Gadget)", got)

    def test_link_text_that_is_its_address_stays_bare(self):
        self.assertEqual(self.md("browser:bare").strip(), BARE[1])

    def test_a_link_around_blocks_keeps_the_blocks(self):
        # Review 1: a card link (<a><h3/><p/></a>) can't be one markdown link (a
        # link can't cross a blank line); its blocks are written as blocks.
        # Review 2: the address is kept, once, on its own line after the blocks.
        for cid, url in (("card-relative", "https://github.com/blog/post"),
                         ("card-absolute", "https://example.com/blog/post")):
            with self.subTest(case=cid):
                got = self.md(f"browser:{cid}")
                self.assertRegex(got, r"(?m)^### Title$", got)
                self.assertNotIn("[###", got)
                self.assertNotIn("](", got)
                self.assertIn("Excerpt", got)
                self.assertRegex(got, rf"(?m)^{url}$", got)
                self.assertEqual(got.count(url), 1, got)
        got = self.md("browser:solo-heading")
        self.assertRegex(got, r"(?m)^### Solo$", got)
        self.assertNotIn("[###", got)
        self.assertRegex(got, r"(?m)^https://github.com/x$", got)
        # Paragraphs alone (a blank line, no block marker) are blocks too.
        got = self.md("browser:two-paragraphs")
        self.assertNotIn("](", got)
        self.assertRegex(got, r"(?m)^One$", got)
        self.assertRegex(got, r"(?m)^Two$", got)
        self.assertRegex(got, r"(?m)^https://github.com/p$", got)

    def test_a_line_break_inside_link_text_is_a_space(self):
        for cid in ("li-divs", "td-divs", "br-split"):
            with self.subTest(case=cid):
                got = self.md(f"browser:{cid}")
                self.assertIn("[T D](https://github.com/p)", got, got)

    def test_x_chrome_links_are_still_stripped(self):
        got = self.md("browser:x-chrome").strip()
        self.assertTrue(got.startswith("The article body starts here"), got)

    def test_x_linked_counters_and_reply_prompt_are_dropped(self):
        got = self.md("browser:x-middle")
        # The title is kept, so the counters go by the after-title counter drop.
        self.assertIn("A title long enough to read as prose here", got)
        self.assertIn("The body follows the counters", got)
        for chrome in ("43K", "[120]", "[16]", "Read 12 replies"):
            self.assertNotIn(chrome, got, got)

    def test_base_href_is_honoured(self):
        for walker in ("browser", "xarticle"):
            with self.subTest(walker=walker):
                self.assertIn("[Guide](https://docs.example.com/v2/guide)", self.md(f"{walker}:base-href"))

    def test_x_article_relative_image_resolves(self):
        self.assertIn("![](https://github.com/media/pic.jpg?name=small)", self.md("xarticle:img-relative"))

    def test_resolved_links_pass_the_guard_unchanged(self):
        texts = {k: v for k, v in self.out.items() if isinstance(v, str)}
        guarded = json.loads(node(GUARD_JS, json.dumps(texts)))
        for k, g in guarded.items():
            with self.subTest(k=k):
                self.assertFalse(g["fellBack"], g["problems"])
                self.assertEqual(g["text"], texts[k])


if __name__ == "__main__":
    unittest.main()

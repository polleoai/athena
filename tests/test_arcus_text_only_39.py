"""arcus#39, Athena's side: text-only captures never start a browser.

arcus (after 0.12.0) takes ``set_fetch_policy(text_only=True)``: no browser,
no page JavaScript, no yt-dlp, no downloads. A web page is read from its
static HTML with the browser path's cleanup. What it can't read that way is
refused, never returned empty, with a TextOnlyRefusal (a UrlRefusedError,
exit URL_REFUSED, 12) or its subclasses NeedsJavaScriptError (almost no text
without scripts) and NotTextError (not a text response). With an upstream
proxy (#36) and robots.txt (#37) both on, the browser and yt-dlp are refused
unless ``allow_browser=True``.

This sets the policy process-wide (Athena never sets or resets it) and runs
Athena's own entry points: bin/lib/arcus_html.extract_html_url (Factory and
deep paths, an X post on the deep path) and arcus_video.ingest_youtube_url,
on a loopback origin. A seam on arcus's browser launch and on Playwright fails
the test if either is called, and the process tree is checked for a Chromium
child afterwards; yt-dlp is checked the same way.

Invariants:
  * a static page is captured from one plain GET, with no browser;
  * a page that needs JavaScript is refused with NeedsJavaScriptError
    (exit 12), never an empty capture;
  * an image response is refused with NotTextError;
  * deep capture, an X post (deep path) and a YouTube video are refused with
    TextOnlyRefusal, and neither a browser nor yt-dlp starts;
  * proxy + robots without text_only refuses the browser path, unless
    allow_browser=True (the *_browser test, through the proxy).
The bound: tests/fixtures/arcus_fetch_stubs.Offline fails any non-loopback
connect or lookup in this process.

Run from vault root (needs arcus with #39, #36 and #37; the *_browser test
needs Playwright's Chromium):
    python3 -m pytest tests/test_arcus_text_only_39.py -v
"""
from __future__ import annotations

import contextlib
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "bin" / "lib", ROOT / "tests" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import arcus_fetch_stubs as st  # noqa: E402

USER, TOKEN = "capture-job", "made-up-token-39"  # a made-up literal
PROSE = " ".join(f"Sentence {n} of the stand-in article, long enough to be prose." for n in range(30))
STATIC = ("<!doctype html><html><head><title>Static</title></head><body><main><article><h1>Static</h1>"
          f"<p>{PROSE}</p><img src=\"/pic.png\" alt=\"a picture\"></article></main></body></html>")
APP = ("<!doctype html><html><head><title>App</title></head><body><div id=\"root\"></div>"
       "<script>document.getElementById('root').textContent = 'rendered by script';</script>"
       "<noscript>Enable JavaScript.</noscript></body></html>")
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
PAGES = {
    "/static": (200, "text/html; charset=utf-8", STATIC),
    "/app": (200, "text/html; charset=utf-8", APP),
    "/pic.png": (200, "image/png", PNG),
    "/download": (200, "image/png", PNG),  # no extension: Athena hands it to the html provider
    "/robots.txt": (200, "text/plain", "User-agent: *\nAllow: /\n"),
}
X_URL = "https://x.com/someone/status/1234567890123456789"
YT_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@unittest.skipUnless(st.HAVE_ARCUS, "arcus-provider-runtime not installed")
class TextOnly39(unittest.TestCase):
    def setUp(self):
        if not st.has_text_only():
            self.fail("this arcus has no set_fetch_policy(text_only=...) (needs arcus with #39)")
        from arcus.provider_runtime import set_fetch_policy
        self.set_policy = set_fetch_policy
        self.addCleanup(set_fetch_policy)
        self.fr = st.fetch_rules()
        self.origin = st.Origin(dict(PAGES))
        self.addCleanup(self.origin.close)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.offline = self.stack.enter_context(st.Offline())
        self.addCleanup(lambda: self.assertEqual(self.offline.violations, [], "something left the machine"))
        import arcus_html  # type: ignore
        self.arcus_html = arcus_html
        self.errors = []

    def capture(self, path, deep=False):
        with st.spy_fetch_page(self.errors):
            return self.arcus_html.extract_html_url(url=self.origin.base + path, deep=deep)

    def refused(self, path, deep=False):
        with self.assertRaises(self.arcus_html.ArcusHtmlError) as cm:
            self.capture(path, deep=deep)
        msg = str(cm.exception)
        self.assertNotIn("returned no content", msg, "a refusal must not read as an empty page")
        self.assertNotIn("returned empty", msg)
        return msg

    def test_a_static_page_is_captured_without_a_browser(self):
        st.athena_policy(self.stack)
        self.set_policy(text_only=True)
        with st.no_browser(self):
            body, images, _m = self.capture("/static")
        self.assertIn("Sentence 29 of the stand-in article", body)
        self.assertEqual(self.origin.paths(), ["/static"], "one GET, and images are listed, not fetched")
        self.assertNotIn("Upgrade-Insecure-Requests", self.origin.hits[0]["headers"], "a browser sent it")
        self.assertIn(self.origin.base + "/pic.png", body + " ".join(map(str, images)))

    def test_a_page_that_needs_javascript_is_refused(self):
        st.athena_policy(self.stack)
        self.set_policy(text_only=True)
        with st.no_browser(self):
            msg = self.refused("/app")
        self.assertIn("(exit 12)", msg)
        self.assertIn("JavaScript", msg)
        self.assertTrue(self.errors, "fetch_page was never called")
        self.assertIsInstance(self.errors[-1], self.fr.NeedsJavaScriptError)
        self.assertNotIn("rendered by script", msg)

    def test_a_response_that_is_not_text_is_refused(self):
        st.athena_policy(self.stack)
        self.set_policy(text_only=True)
        with st.no_browser(self):
            msg = self.refused("/download")
        self.assertIn("(exit 12)", msg)
        self.assertIsInstance(self.errors[-1], self.fr.NotTextError)

    def test_deep_capture_is_refused_without_a_browser(self):
        st.athena_policy(self.stack)
        self.set_policy(text_only=True)
        with st.no_browser(self):
            msg = self.refused("/static", deep=True)
        self.assertIn("TextOnlyRefusal", msg)
        self.assertEqual(self.origin.hits, [])

    def test_an_x_post_on_the_deep_path_is_refused_without_a_browser(self):
        st.athena_policy(self.stack, allow=("127.0.0.1", "x.com"))
        self.set_policy(text_only=True)
        with st.no_browser(self), self.assertRaises(self.arcus_html.ArcusHtmlError) as cm:
            self.arcus_html.extract_html_url(url=X_URL, deep=True)
        self.assertIn("TextOnlyRefusal", str(cm.exception))

    @unittest.skipUnless(importlib.util.find_spec("yt_dlp"), "yt-dlp not installed")
    def test_a_video_is_refused_and_yt_dlp_never_starts(self):
        import yt_dlp
        st.athena_policy(self.stack, allow=("127.0.0.1", "www.youtube.com", "youtube.com"))
        started = []

        def no_ytdlp(*a, **k):
            started.append("yt-dlp")
            raise AssertionError("yt-dlp started in text-only mode")

        def no_nlm(*a, **k):
            started.append("nlm")
            raise AssertionError("NotebookLM ran in text-only mode")

        self.stack.enter_context(mock.patch.object(yt_dlp.YoutubeDL, "__init__", no_ytdlp))
        self.stack.enter_context(mock.patch(
            "arcus.provider_runtime.providers.youtube.nlm_fallback._run_nlm", no_nlm))
        self.set_policy(text_only=True)
        import arcus_video  # type: ignore
        with tempfile.TemporaryDirectory() as vault, st.no_browser(self), \
                self.assertRaises(arcus_video.ArcusVideoError) as cm:
            arcus_video.ingest_youtube_url(vault=Path(vault), url=YT_URL, date_str="2026-12-06")
        self.assertIn("(exit 12)", str(cm.exception))
        self.assertEqual(started, [], "yt-dlp or NotebookLM started")

    def test_proxy_and_robots_refuse_the_browser_path(self):
        if not st.has_upstream_proxy():
            self.fail("needs arcus with upstream_proxy (#36)")
        from arcus.provider_runtime import using_url_guard
        import url_safety  # type: ignore
        st.athena_policy(self.stack)
        proxy = st.ProxyStub(self.origin.port)
        self.addCleanup(proxy.close)
        self.set_policy(robots=True)  # text_only off, allow_browser off
        with st.no_browser(self), using_url_guard(url_safety.arcus_url_policy,
                                                  upstream_proxy=proxy.url(USER, TOKEN)):
            msg = self.refused("/static")
        self.assertIn("(exit 12)", msg)
        self.assertIsInstance(self.errors[-1], self.fr.TextOnlyRefusal)
        self.assertEqual(self.origin.get("/static"), [], "the page was fetched by a refused browser")

    def test_browser_allowed_with_proxy_and_robots_when_asked(self):
        from arcus.provider_runtime import using_url_guard
        import url_safety  # type: ignore
        st.athena_policy(self.stack)
        proxy = st.ProxyStub(self.origin.port)
        self.addCleanup(proxy.close)
        self.set_policy(robots=True, allow_browser=True)
        with using_url_guard(url_safety.arcus_url_policy, upstream_proxy=proxy.url(USER, TOKEN)):
            body, _i, _m = self.capture("/static")
        self.assertIn("Sentence 29", body)
        self.assertTrue(any("Upgrade-Insecure-Requests" in h["headers"] for h in self.origin.get("/static")),
                        "the browser did not fetch the page")
        self.assertEqual([h for h in self.origin.hits if h["port"] not in proxy.out_ports], [],
                         "the browser went past the proxy")


if __name__ == "__main__":
    unittest.main()

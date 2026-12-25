"""arcus#38, Athena's side: a caller-set User-Agent on every fetch Athena hands to arcus.

arcus (after 0.12.0) takes ``set_fetch_policy(user_agent=...)``: every request
arcus makes then carries exactly that agent (plain fetches and their redirect
hops, the headless browser's header and navigator.userAgent, yt-dlp), replacing
any agent a call site set. ``honest_user_agent(contact)`` builds
``arcus/<version> (+<contact>)``. Without a policy every path keeps its own
agent.

This sets the policy process-wide (Athena never sets or resets it) and runs
each of Athena's own entry points that reach arcus, against a loopback origin
or, for the two that only fetch fixed public hosts, against a seam that
records the request and stops it before any connection:

  1. arcus_html.extract_html_url, default path (Factory, browser): the page,
     its image, a script's navigator.userAgent, and the static re-fetch arcus
     makes when the rendered body smells of escaped entities;      [browser]
  2. arcus_html.extract_html_url(deep=True) (fetch_page directly); [browser]
  3. the same entry point in text-only mode (#39): one urllib fetch;
  4. the robots.txt fetch (#37);
  5. an X post URL: arcus's syndication request (urllib), recorded at
     urllib's send point and never sent;
  6. arcus_video.ingest_youtube_url: yt-dlp's requests, recorded at
     YoutubeDL.urlopen (where arcus sets the agent) and never sent.
Not covered, because they do not go through arcus: Athena's own fetchers
(asset_download, url_safety.safe_urlopen when Athena calls it itself).

Also: with no policy, the browser path sends the same Chrome agent arcus
0.12.0 sent, asks for no robots.txt, and goes to the origin directly.

The bound: tests/fixtures/arcus_fetch_stubs.Offline fails any non-loopback
connect or lookup in this process; Athena's policy refuses every name but the
test's own.

Run from vault root (needs arcus with #38, #37 and #39; the *_browser tests
need Playwright's Chromium; the YouTube test needs yt-dlp):
    python3 -m pytest tests/test_arcus_user_agent_38.py -v
"""
from __future__ import annotations

import contextlib
import importlib.metadata
import importlib.util
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "bin" / "lib", ROOT / "tests" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import arcus_fetch_stubs as st  # noqa: E402

CONTACT = "https://example.org/athena-test"
CHROME_0_12 = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")  # fetch_page's own agent in 0.12.0
PROSE = " ".join(f"Sentence {n} of the stand-in article, long enough to be prose." for n in range(30))
PAGE = ("<!doctype html><html><head><title>Agent</title></head><body><main><article><h1>Agent</h1>"
        f"<p>{PROSE}</p><p>Fish &amp;amp; chips, as written on the menu.</p>"
        '<img src="/pic.png" alt="a picture">'
        "<script>new Image().src='/nav?ua='+encodeURIComponent(navigator.userAgent);</script>"
        f"<p>{PROSE}</p></article></main></body></html>")
PLAIN = ("<!doctype html><html><head><title>Plain</title></head><body><main><article><h1>Plain</h1>"
         f"<p>{PROSE}</p></article></main></body></html>")
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
PAGES = {
    "/article": (200, "text/html; charset=utf-8", PAGE),
    "/plain": (200, "text/html; charset=utf-8", PLAIN),
    "/pic.png": (200, "image/png", PNG),
    "/nav": (204, "", b""),
    "/robots.txt": (200, "text/plain", "User-agent: *\nAllow: /\n"),
}
X_URL = "https://x.com/someone/status/1234567890123456789"
YT_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@unittest.skipUnless(st.HAVE_ARCUS, "arcus-provider-runtime not installed")
class UserAgent38(unittest.TestCase):
    def setUp(self):
        if not st.has_fetch_policy():
            self.fail("this arcus has no set_fetch_policy / honest_user_agent (needs arcus with #38)")
        from arcus.provider_runtime import honest_user_agent, set_fetch_policy
        self.set_policy = set_fetch_policy
        self.addCleanup(set_fetch_policy)
        self.agent = honest_user_agent(CONTACT)
        self.origin = st.Origin(dict(PAGES))
        self.addCleanup(self.origin.close)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.offline = self.stack.enter_context(st.Offline())
        self.addCleanup(lambda: self.assertEqual(self.offline.violations, [], "something left the machine"))
        import arcus_html  # type: ignore
        self.arcus_html = arcus_html

    def capture(self, path, deep=False):
        return self.arcus_html.extract_html_url(url=self.origin.base + path, deep=deep)

    def agents(self, path):
        return [h["headers"].get("User-Agent") for h in self.origin.get(path)]

    def test_honest_user_agent_names_arcus_and_its_version(self):
        version = importlib.metadata.version("arcus-provider-runtime")
        self.assertEqual(self.agent, f"arcus/{version} (+{CONTACT})")

    # 3. text-only (urllib)
    def test_text_only_capture_sends_the_agent(self):
        if not st.has_text_only():
            self.fail("needs arcus with text_only (#39)")
        st.athena_policy(self.stack)
        self.set_policy(user_agent=self.agent, text_only=True)
        with st.no_browser(self):
            body, _i, _m = self.capture("/plain")
        self.assertIn("Sentence 29", body)
        self.assertEqual(self.agents("/plain"), [self.agent])

    # 4. robots.txt
    def test_robots_txt_fetch_sends_the_agent(self):
        st.athena_policy(self.stack)
        self.set_policy(user_agent=self.agent, robots=True, text_only=st.has_text_only())
        self.capture("/plain")
        self.assertEqual(self.agents("/robots.txt"), [self.agent])
        self.assertEqual(self.agents("/plain"), [self.agent])

    # 5. X post (arcus's syndication fetch)
    def test_x_post_fetch_sends_the_agent(self):
        st.athena_policy(self.stack, allow=("127.0.0.1", "x.com", "cdn.syndication.twimg.com"))
        sent = []
        real = urllib.request.AbstractHTTPHandler.do_open

        def do_open(handler, http_class, req, **k):
            host = urlsplit(req.full_url).hostname
            if host == "127.0.0.1":
                return real(handler, http_class, req, **k)
            sent.append((req.full_url, req.get_header("User-agent")))
            raise urllib.error.URLError(f"offline test: {host} not contacted")

        self.stack.enter_context(mock.patch.object(urllib.request.AbstractHTTPHandler, "do_open", do_open))
        self.set_policy(user_agent=self.agent)
        with st.no_browser(self), self.assertRaises(self.arcus_html.ArcusHtmlError):
            self.arcus_html.extract_html_url(url=X_URL)
        self.assertTrue(sent, "arcus made no syndication request")
        for url, ua in sent:
            self.assertEqual(urlsplit(url).hostname, "cdn.syndication.twimg.com")
            self.assertEqual(ua, self.agent, f"{url} went with agent {ua!r}")

    # 6. YouTube (yt-dlp)
    @unittest.skipUnless(importlib.util.find_spec("yt_dlp"), "yt-dlp not installed")
    def test_youtube_fetch_sends_the_agent(self):
        import yt_dlp
        st.athena_policy(self.stack, allow=("127.0.0.1", "www.youtube.com", "youtube.com"))
        sent = []

        def urlopen(ydl, req, *a, **k):
            if isinstance(req, str):
                url, ua = req, None
            elif isinstance(req, urllib.request.Request):
                url, ua = req.get_full_url(), req.get_header("User-agent")
            else:  # yt_dlp.networking.Request: case-insensitive headers
                url, ua = req.url, req.headers.get("User-Agent")
            sent.append((url, ua))
            raise urllib.error.URLError("offline test: yt-dlp request not sent")

        def no_nlm(*a, **k):
            from arcus.provider_runtime.providers.youtube.nlm_fallback import NlmUnavailableError
            raise NlmUnavailableError("offline test: nlm is not run")

        self.stack.enter_context(mock.patch.object(yt_dlp.YoutubeDL, "urlopen", urlopen))
        self.stack.enter_context(mock.patch(
            "arcus.provider_runtime.providers.youtube.nlm_fallback._run_nlm", no_nlm))
        self.set_policy(user_agent=self.agent)
        import arcus_video  # type: ignore
        with tempfile.TemporaryDirectory() as vault, self.assertRaises(arcus_video.ArcusVideoError):
            arcus_video.ingest_youtube_url(vault=Path(vault), url=YT_URL, date_str="2026-12-06")
        self.assertTrue(sent, "yt-dlp made no request")
        for url, ua in sent:
            self.assertEqual(ua, self.agent, f"yt-dlp sent {url} with agent {ua!r}")

    # 1. default path (browser)
    def test_browser_page_image_script_and_refetch_send_the_agent(self):
        st.athena_policy(self.stack)
        self.set_policy(user_agent=self.agent)
        body, _i, _m = self.capture("/article")
        self.assertIn("Sentence 29", body)
        pages = self.origin.get("/article")
        # The browser's navigation sends Upgrade-Insecure-Requests; urllib never does.
        nav = [h for h in pages if "Upgrade-Insecure-Requests" in h["headers"]]
        static = [h for h in pages if "Upgrade-Insecure-Requests" not in h["headers"]]
        self.assertTrue(nav, "no browser navigation reached the origin")
        self.assertTrue(static, "arcus made no static re-fetch of the page (the entity smell)")
        for h in pages:
            self.assertEqual(h["headers"].get("User-Agent"), self.agent, h)
        self.assertEqual(self.agents("/pic.png"), [self.agent] * len(self.origin.get("/pic.png")))
        self.assertTrue(self.origin.get("/pic.png"), "the browser never asked for the image")
        beacons = self.origin.get("/nav")
        self.assertTrue(beacons, "the page's script never reported navigator.userAgent")
        for h in beacons:
            self.assertEqual(unquote(h["path"].split("ua=", 1)[1]), self.agent, "navigator.userAgent")

    # 2. deep path (browser)
    def test_browser_deep_capture_sends_the_agent(self):
        st.athena_policy(self.stack)
        self.set_policy(user_agent=self.agent)
        body, _i, _m = self.capture("/plain", deep=True)
        self.assertIn("Sentence 29", body)
        self.assertTrue(self.origin.get("/plain"))
        self.assertEqual(set(self.agents("/plain")), {self.agent})

    # no policy: as before
    def test_browser_without_a_policy_nothing_changes(self):
        st.athena_policy(self.stack)
        self.set_policy()
        proxy = st.ProxyStub(self.origin.port)  # configured nowhere: must see nothing
        self.addCleanup(proxy.close)
        body, _i, _m = self.capture("/plain")
        self.assertIn("Sentence 29", body)
        self.assertEqual(set(self.agents("/plain")), {CHROME_0_12}, "the default agent changed")
        self.assertEqual(self.origin.get("/robots.txt"), [], "robots.txt asked for with no policy")
        self.assertEqual(proxy.connects, [])


if __name__ == "__main__":
    unittest.main()

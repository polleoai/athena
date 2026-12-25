"""arcus#36, Athena's side: every capture fetch can go through an upstream proxy.

arcus (after 0.12.0) takes ``upstream_proxy="http://user:token@host:port"``
with its URL guard (``set_url_guard`` / ``using_url_guard``). Every guarded
connection is then an HTTP CONNECT tunnel through that proxy, with Basic
proxy auth: plain fetches, redirect hops, and the headless browser with every
sub-request. A 403 from the proxy is a refusal (exit URL_REFUSED, 12). An
unreachable proxy fails the fetch (UpstreamProxyError, an OSError) and arcus
never falls back to a direct connection.

This runs Athena's own capture path (bin/lib/arcus_html.extract_html_url:
Athena's up-front URL check, url_safety.install_arcus_guard, arcus's Factory)
on a loopback origin, with a loopback CONNECT proxy written here standing in
for an egress gate. Athena's guard is the process default; the test scopes
arcus's guard with the same Athena policy plus the upstream proxy around the
call (``using_url_guard``). Athena has no setting of its own for this yet:
install_arcus_guard passes ``urlopen=safe_urlopen``, which arcus does not
combine with ``upstream_proxy``, and it resets the process default on every
capture.

Invariants:
  * every request the origin gets came through a tunnel of the proxy stub,
    and every CONNECT carried the Proxy-Authorization for the configured
    user and token; Athena's policy still saw the page URL;
  * the proxy's 403 is arcus exit 12 (URL refused), the token never appears
    in the error;
  * a dead proxy is an error and the origin sees no request at all;
  * text-only fetches (#39) and the browser go through the proxy alike.
The bound: tests/fixtures/arcus_fetch_stubs.Offline fails any non-loopback
connect or lookup in this process; the browser goes only through arcus's
in-process guard proxy.

Run from vault root (needs arcus with #36; the *_browser tests need
Playwright's Chromium):
    python3 -m pytest tests/test_arcus_upstream_proxy_36.py -v
"""
from __future__ import annotations

import base64
import contextlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "bin" / "lib", ROOT / "tests" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import arcus_fetch_stubs as st  # noqa: E402

USER, TOKEN = "capture-job", "made-up-token-36"  # a made-up literal, never a real credential
AUTH = "Basic " + base64.b64encode(f"{USER}:{TOKEN}".encode()).decode()
PROSE = " ".join(f"Sentence {n} of the stand-in article, long enough to be prose." for n in range(30))
PAGE = (f"<!doctype html><html><head><title>Proxied</title></head><body><main><article>"
        f"<h1>Proxied</h1><p>{PROSE}</p><img src=\"/pic.png\" alt=\"a picture\"><p>{PROSE}</p>"
        "</article></main></body></html>")
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
PAGES = {"/article": (200, "text/html; charset=utf-8", PAGE), "/pic.png": (200, "image/png", PNG)}


@unittest.skipUnless(st.HAVE_ARCUS, "arcus-provider-runtime not installed")
class UpstreamProxy36(unittest.TestCase):
    def setUp(self):
        if not st.has_upstream_proxy():
            self.fail("this arcus has no upstream_proxy on using_url_guard (needs arcus with #36)")
        self.origin = st.Origin(PAGES)
        self.addCleanup(self.origin.close)
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.offline = stack.enter_context(st.Offline())
        self.addCleanup(lambda: self.assertEqual(self.offline.violations, [], "something left the machine"))
        st.athena_policy(stack)
        import arcus_html  # type: ignore
        import url_safety  # type: ignore
        self.arcus_html, self.url_safety = arcus_html, url_safety
        self.guard_saw = []

    def guard(self, url):
        self.guard_saw.append(url)
        return self.url_safety.arcus_url_policy(url)

    def capture(self, upstream, path="/article", text_only=False):
        from arcus.provider_runtime import using_url_guard
        policy = contextlib.nullcontext()
        if text_only:
            from arcus.provider_runtime import using_fetch_policy
            policy = using_fetch_policy(text_only=True)
        with policy, using_url_guard(self.guard, upstream_proxy=upstream):
            return self.arcus_html.extract_html_url(url=self.origin.base + path)

    def assertAllThroughProxy(self, proxy):
        self.assertTrue(self.origin.hits, "the origin got no request")
        self.assertTrue(proxy.connects, "the proxy got no CONNECT")
        self.assertEqual(proxy.unexpected, [], "a CONNECT to something other than the origin")
        for c in proxy.connects:
            self.assertEqual(c["auth"], AUTH, f"CONNECT without the configured proxy auth: {c}")
        direct = [h for h in self.origin.hits if h["port"] not in proxy.out_ports]
        self.assertEqual(direct, [], "the origin got a request that did not come through the proxy")
        self.assertIn(self.origin.base + "/article", self.guard_saw, "Athena's policy never saw the page")

    # ── text-only fetch (no browser) ───────────────────────────────────────

    def test_every_fetch_goes_through_the_proxy_with_its_auth(self):
        if not st.has_text_only():
            self.fail("needs arcus with text_only (#39) for the no-browser variant")
        proxy = st.ProxyStub(self.origin.port)
        self.addCleanup(proxy.close)
        with st.no_browser(self):
            body, _images, _meta = self.capture(proxy.url(USER, TOKEN), text_only=True)
        self.assertIn("Sentence 29 of the stand-in article", body)
        self.assertAllThroughProxy(proxy)

    def test_the_proxys_403_is_url_refused(self):
        proxy = st.ProxyStub(self.origin.port, mode="refuse")
        self.addCleanup(proxy.close)
        with self.assertRaises(self.arcus_html.ArcusHtmlError) as cm:
            self.capture(proxy.url(USER, TOKEN), text_only=st.has_text_only())
        msg = str(cm.exception)
        self.assertIn("(exit 12)", msg, "a proxy refusal is URL_REFUSED")
        self.assertIn("403", msg)
        self.assertNotIn(TOKEN, msg, "the proxy token leaked into the error")
        self.assertTrue(proxy.connects, "the proxy was never asked")
        self.assertEqual(self.origin.hits, [], "the origin was reached past a refusing proxy")

    def test_a_dead_proxy_is_an_error_and_nothing_reaches_the_origin(self):
        with self.assertRaises(self.arcus_html.ArcusHtmlError) as cm:
            self.capture(st.dead_proxy_url(USER, TOKEN), text_only=st.has_text_only())
        msg = str(cm.exception)
        self.assertIn("unreachable", msg, msg)
        self.assertNotIn(TOKEN, msg)
        self.assertEqual(self.origin.hits, [], "a dead proxy fell back to a direct connection")

    def test_a_guard_is_required_and_only_http_proxies(self):
        from arcus.provider_runtime import set_url_guard, using_url_guard
        with self.assertRaises(ValueError):
            with using_url_guard(None, upstream_proxy=f"http://127.0.0.1:{self.origin.port}"):
                pass
        with self.assertRaises(ValueError):
            with using_url_guard(self.guard, upstream_proxy=f"https://127.0.0.1:{self.origin.port}"):
                pass
        # Athena's own install (urlopen=safe_urlopen) can't carry an upstream proxy:
        with self.assertRaises(ValueError):
            set_url_guard(self.guard, urlopen=self.url_safety.safe_urlopen,
                          upstream_proxy=f"http://127.0.0.1:{self.origin.port}")

    # ── the browser (default path) ─────────────────────────────────────────

    def test_browser_page_and_subrequests_go_through_the_proxy(self):
        proxy = st.ProxyStub(self.origin.port)
        self.addCleanup(proxy.close)
        body, _images, _meta = self.capture(proxy.url(USER, TOKEN))
        self.assertIn("Sentence 29 of the stand-in article", body)
        self.assertTrue(self.origin.get("/pic.png"), "the browser never asked for the image")
        self.assertAllThroughProxy(proxy)

    def test_browser_proxy_403_is_url_refused(self):
        proxy = st.ProxyStub(self.origin.port, mode="refuse")
        self.addCleanup(proxy.close)
        with self.assertRaises(self.arcus_html.ArcusHtmlError) as cm:
            self.capture(proxy.url(USER, TOKEN))
        self.assertIn("(exit 12)", str(cm.exception))
        self.assertEqual(self.origin.hits, [])

    def test_browser_dead_proxy_is_an_error_and_nothing_reaches_the_origin(self):
        with self.assertRaises(self.arcus_html.ArcusHtmlError):
            self.capture(st.dead_proxy_url(USER, TOKEN))
        self.assertEqual(self.origin.hits, [], "a dead proxy fell back to a direct connection")


if __name__ == "__main__":
    unittest.main()

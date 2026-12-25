"""arcus#37, Athena's side: robots.txt and a per-host interval apply to captures.

arcus (after 0.12.0) takes ``set_fetch_policy(robots=True)``: before every
request it applies the site's robots.txt (RFC 9309) for the agent's product
token, and a disallowed URL raises RobotsDisallowedError, a UrlRefusedError
(exit URL_REFUSED, 12), without being requested. robots.txt itself is fetched
through the same path (guard, upstream proxy, agent). ``min_interval=`` (with
``state_dir=``) keeps requests to one host that many seconds apart, across
processes.

This runs Athena's own capture path (bin/lib/arcus_html.extract_html_url:
Athena's URL check and guard, arcus's Factory, and the deep path that calls
fetch_page directly) on a loopback origin, with the policy set process-wide
(``set_fetch_policy``) the way a deployment would; Athena never sets or
resets it.

Invariants:
  * a disallowed page is refused (exit 12, "robots.txt"), the origin never
    sees it, and the capture is never an empty success; the deep path names
    RobotsDisallowedError;
  * robots.txt is fetched once per origin, with the policy's agent, and
    through the upstream proxy (#36) when one is set;
  * a robots.txt that answers 5xx refuses the whole site;
  * two captures of one host are at least min_interval apart;
  * the browser path checks robots.txt too, also for the page a redirect
    lands on (the *_browser tests).
The bound: tests/fixtures/arcus_fetch_stubs.Offline fails any non-loopback
connect or lookup in this process.

Run from vault root (needs arcus with #37 and #39; the *_browser tests need
Playwright's Chromium):
    python3 -m pytest tests/test_arcus_robots_rate_37.py -v
"""
from __future__ import annotations

import base64
import contextlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "bin" / "lib", ROOT / "tests" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import arcus_fetch_stubs as st  # noqa: E402

AGENT = "AthenaTestBot/1.0 (+https://example.org/athena-test)"
USER, TOKEN = "capture-job", "made-up-token-37"  # a made-up literal
PROSE = " ".join(f"Sentence {n} of the stand-in article, long enough to be prose." for n in range(30))


def _page(title):
    return (200, "text/html; charset=utf-8",
            f"<!doctype html><html><head><title>{title}</title></head><body><main><article>"
            f"<h1>{title}</h1><p>{PROSE}</p></article></main></body></html>")


ROBOTS = "User-agent: *\nDisallow: /private\n\nUser-agent: OtherBot\nDisallow: /\n"
PAGES = {
    "/robots.txt": (200, "text/plain", ROBOTS),
    "/public": _page("Public"), "/public-2": _page("Public two"),
    "/private/page": _page("Private"),
    "/go": (302, "text/plain", "moved", {"Location": "/private/page"}),
}


@unittest.skipUnless(st.HAVE_ARCUS, "arcus-provider-runtime not installed")
class RobotsAndInterval37(unittest.TestCase):
    def setUp(self):
        if not st.has_fetch_policy():
            self.fail("this arcus has no set_fetch_policy (needs arcus with #37)")
        from arcus.provider_runtime import set_fetch_policy
        self.set_policy = set_fetch_policy
        self.addCleanup(set_fetch_policy)  # back to the default: everything off
        self.origin = st.Origin(dict(PAGES))
        self.addCleanup(self.origin.close)
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.offline = stack.enter_context(st.Offline())
        self.addCleanup(lambda: self.assertEqual(self.offline.violations, [], "something left the machine"))
        st.athena_policy(stack)
        import arcus_html  # type: ignore
        self.arcus_html = arcus_html
        self.state = tempfile.mkdtemp(prefix="arcus-37-state-")

    def capture(self, path, deep=False):
        return self.arcus_html.extract_html_url(url=self.origin.base + path, deep=deep)

    def assertRobotsRefusal(self, path, deep=False):
        with self.assertRaises(self.arcus_html.ArcusHtmlError) as cm:
            self.capture(path, deep=deep)
        msg = str(cm.exception)
        self.assertIn("robots.txt", msg, msg)
        self.assertNotIn("returned no content", msg, "a refusal must not read as an empty page")
        return msg

    def test_a_disallowed_page_is_refused_never_requested(self):
        self.set_policy(user_agent=AGENT, robots=True, text_only=True)
        with st.no_browser(self):
            msg = self.assertRobotsRefusal("/private/page")
        self.assertIn("(exit 12)", msg, "a robots refusal is URL_REFUSED")
        self.assertEqual(self.origin.get("/private/page"), [], "the disallowed page was requested")
        robots = self.origin.get("/robots.txt")
        self.assertEqual(len(robots), 1, self.origin.paths())
        self.assertEqual(robots[0]["headers"].get("User-Agent"), AGENT)

    def test_the_deep_path_names_robots_disallowed(self):
        self.set_policy(user_agent=AGENT, robots=True)
        with st.no_browser(self):  # refused before a browser starts
            msg = self.assertRobotsRefusal("/private/page", deep=True)
        self.assertIn("RobotsDisallowedError", msg)
        self.assertEqual(self.origin.get("/private/page"), [])

    def test_the_default_path_refuses_before_the_browser(self):
        self.set_policy(user_agent=AGENT, robots=True)
        with st.no_browser(self):
            msg = self.assertRobotsRefusal("/private/page")
        self.assertIn("(exit 12)", msg)

    def test_an_allowed_page_is_captured_and_robots_is_fetched_once(self):
        self.set_policy(user_agent=AGENT, robots=True, text_only=True)
        with st.no_browser(self):
            body, _i, _m = self.capture("/public")
            body2, _i, _m = self.capture("/public-2")
        self.assertIn("Sentence 29", body)
        self.assertIn("Sentence 29", body2)
        self.assertEqual(len(self.origin.get("/robots.txt")), 1, self.origin.paths())
        self.assertEqual(self.origin.paths()[0], "/robots.txt", "robots.txt comes before the page")

    def test_robots_txt_goes_through_the_upstream_proxy(self):
        if not st.has_upstream_proxy():
            self.fail("needs arcus with upstream_proxy (#36)")
        from arcus.provider_runtime import using_url_guard
        import url_safety  # type: ignore
        proxy = st.ProxyStub(self.origin.port)
        self.addCleanup(proxy.close)
        self.set_policy(user_agent=AGENT, robots=True, text_only=True)
        with st.no_browser(self), using_url_guard(url_safety.arcus_url_policy,
                                                  upstream_proxy=proxy.url(USER, TOKEN)):
            self.assertRobotsRefusal("/private/page")
        self.assertEqual(self.origin.paths(), ["/robots.txt"])
        self.assertEqual([h["port"] for h in self.origin.hits if h["port"] not in proxy.out_ports], [],
                         "robots.txt was fetched past the proxy")
        auth = "Basic " + base64.b64encode(f"{USER}:{TOKEN}".encode()).decode()
        self.assertTrue(proxy.connects and all(c["auth"] == auth for c in proxy.connects))

    def test_a_robots_txt_5xx_refuses_the_site(self):
        self.origin.pages["/robots.txt"] = (503, "text/plain", "down")
        self.set_policy(user_agent=AGENT, robots=True, text_only=True)
        with self.assertRaises(self.arcus_html.ArcusHtmlError) as cm:
            self.capture("/public")
        self.assertIn("(exit 12)", str(cm.exception))
        self.assertEqual(self.origin.get("/public"), [])

    def test_min_interval_spaces_two_captures_of_one_host(self):
        if not st.has_text_only():
            self.fail("needs arcus with text_only (#39)")
        interval = 1.5
        self.set_policy(min_interval=interval, state_dir=self.state, text_only=True)
        with st.no_browser(self):
            self.capture("/public")
            self.capture("/public-2")
        t1 = self.origin.get("/public")[0]["t"]
        t2 = self.origin.get("/public-2")[0]["t"]
        self.assertGreaterEqual(t2 - t1, interval - 0.05, f"two requests {t2 - t1:.3f}s apart")
        self.assertEqual(self.origin.get("/robots.txt"), [], "robots is off: no robots.txt fetch")
        self.assertTrue(any((Path(self.state) / "hosts").iterdir()), "no per-host state kept")

    def test_min_interval_needs_a_state_dir(self):
        with self.assertRaises(ValueError):
            self.set_policy(min_interval=1.0)

    # ── the browser ─────────────────────────────────────────────────────────

    def test_browser_captures_an_allowed_page_with_robots_on(self):
        self.set_policy(user_agent=AGENT, robots=True)
        body, _i, _m = self.capture("/public")
        self.assertIn("Sentence 29", body)
        self.assertEqual(len(self.origin.get("/robots.txt")), 1)

    def test_browser_redirect_to_a_disallowed_page_is_refused(self):
        self.set_policy(user_agent=AGENT, robots=True)
        msg = self.assertRobotsRefusal("/go")
        self.assertIn("(exit 12)", msg)


if __name__ == "__main__":
    unittest.main()

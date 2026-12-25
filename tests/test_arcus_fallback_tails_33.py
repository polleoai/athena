"""arcus#33, Athena's side: the plain-text fallback keeps every word of prose.

When the structured conversion of a rendered page comes back short (200
characters or less), arcus falls back to the page's plain text and cleans it.
arcus 0.12.0's cleanup cut every line from "cookie", "sign in", "log in",
"sign up" or "accept all" to its end, line break included: "The cookie jar is
on the shelf." became "The " and ran into the next line. The fix (arcus
1983c9f) drops only a line that is nothing but such a control label.

This runs Athena's own path (bin/lib/arcus_html.extract_html_url, arcus's
Factory, the browser) on a loopback page, like tests/test_arcus_videos.py,
with arcus's structured render stubbed to come back empty so the fallback
runs. (A page short enough to make the render come back empty on its own is
too short for arcus to accept at all.)

Invariants:
  * prose naming those words keeps its tail and stays its own line;
  * a line that is only a sign-in label is still dropped.

Run from vault root (needs arcus and Playwright's Chromium):
    python3 -m pytest tests/test_arcus_fallback_tails_33.py -v
"""
from __future__ import annotations

import http.server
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

PROSE = ["The cookie jar is on the shelf.", "Please sign in to the portal with your badge."]
FILLER = [f"Paragraph {n} of the stand-in notes. " + ("It says enough to be a real paragraph of prose. " * 4)
          for n in range(3)]
PAGE = ("<!doctype html><html><head><title>Notes</title></head><body><main><article><h1>Notes</h1>"
        f"<p>{FILLER[0]}</p><p>{PROSE[0]}</p><p>{FILLER[1]}</p><p>{PROSE[1]}</p>"
        f"<p><button>Sign in</button></p><p>{FILLER[2]}</p></article></main></body></html>")
FETCH_PAGE = "arcus.provider_runtime.providers.html._athena_fetch_page"


class _Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        ok = urlsplit(self.path).path == "/notes"
        self.send_response(200 if ok else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((PAGE if ok else "not here").encode())

    def log_message(self, *a):
        pass


@unittest.skipUnless(HAVE_ARCUS, "arcus-provider-runtime not installed")
class FallbackKeepsTails(unittest.TestCase):
    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        real = url_safety.internal_url_reason
        stack = ExitStack()
        self.addCleanup(stack.close)
        # The loopback test server only: every other address keeps Athena's policy.
        stack.enter_context(mock.patch.object(
            url_safety, "internal_url_reason",
            lambda u: "" if urlsplit(u).hostname == "127.0.0.1" else real(u)))
        stack.enter_context(mock.patch.object(url_safety, "_address_is_internal", lambda ip: False))
        # The structured render comes back empty: arcus takes its plain-text fallback.
        self.renders = []
        stack.enter_context(mock.patch(FETCH_PAGE + "._render_via_html2md",
                                       lambda *a, **k: self.renders.append(a) or None))
        import arcus_html  # type: ignore
        self.body, _images, _meta = arcus_html.extract_html_url(url=base + "/notes")

    def test_the_capture_went_through_the_fallback(self):
        self.assertTrue(self.renders, "arcus never tried the structured render, so the stub proves nothing")
        self.assertIn(FILLER[0][:60], self.body, self.body)

    def test_prose_naming_cookie_or_sign_in_keeps_its_tail_on_its_own_line(self):
        lines = [ln.strip() for ln in self.body.splitlines()]
        for prose in PROSE:
            with self.subTest(prose=prose):
                self.assertIn(prose, lines, f"not its own whole line:\n{self.body}")

    def test_a_line_that_is_only_a_sign_in_label_is_dropped(self):
        self.assertIn(FILLER[2][:60], self.body, self.body)  # the page was captured past the label
        self.assertNotIn("Sign in", [ln.strip() for ln in self.body.splitlines()], self.body)


if __name__ == "__main__":
    unittest.main()

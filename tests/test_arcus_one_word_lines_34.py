"""arcus#34, Athena's side: a one-word line of article content reaches Athena's capture.

arcus 0.12.0's rendered-page cleanup (`_strip_spa_chrome`) dropped every line
that was exactly one of a list of common words ("Yes", "No", "Code", "Share",
...), so a FAQ's lone "Yes" answer and a "## Code" heading vanished without a
trace. The fix (arcus 7a278cc) keeps them in article content; button, menu and
nav labels are still dropped.

This runs Athena's own path (bin/lib/arcus_html.extract_html_url, arcus's
Factory, the browser render) on a loopback page, like tests/test_arcus_videos.py.

Invariants:
  * a FAQ answer that is just "Yes" stays, under its question;
  * a "## Code" heading stays.

Run from vault root (needs arcus and Playwright's Chromium):
    python3 -m pytest tests/test_arcus_one_word_lines_34.py -v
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

PROSE = [f"Paragraph {n} of the stand-in FAQ. " + ("It says enough to be a real paragraph of prose. " * 4)
         for n in range(3)]
QUESTION = "Can I export my notes?"
PAGE = ("<!doctype html><html><head><title>FAQ</title></head><body><main><article><h1>FAQ</h1>"
        f"<p>{PROSE[0]}</p><h3>{QUESTION}</h3><p>Yes</p><p>{PROSE[1]}</p>"
        f"<h2>Code</h2><p>{PROSE[2]}</p></article></main></body></html>")


class _Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        ok = urlsplit(self.path).path == "/faq"
        self.send_response(200 if ok else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((PAGE if ok else "not here").encode())

    def log_message(self, *a):
        pass


@unittest.skipUnless(HAVE_ARCUS, "arcus-provider-runtime not installed")
class OneWordLines(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        real = url_safety.internal_url_reason
        with ExitStack() as stack:
            # The loopback test server only: every other address keeps Athena's policy.
            stack.enter_context(mock.patch.object(
                url_safety, "internal_url_reason",
                lambda u: "" if urlsplit(u).hostname == "127.0.0.1" else real(u)))
            stack.enter_context(mock.patch.object(url_safety, "_address_is_internal", lambda ip: False))
            try:
                import arcus_html  # type: ignore
                cls.body, _images, _meta = arcus_html.extract_html_url(url=base + "/faq")
            finally:
                srv.shutdown()
                srv.server_close()
        cls.lines = [ln.strip() for ln in cls.body.splitlines()]

    def test_a_faq_keeps_a_lone_yes_answer_under_its_question(self):
        self.assertIn("Yes", self.lines, self.body)
        q = next((i for i, ln in enumerate(self.lines) if ln.endswith(QUESTION)), None)
        self.assertIsNotNone(q, self.body)
        after = [ln for ln in self.lines[q + 1:] if ln]
        self.assertEqual(after[:1], ["Yes"], f"the answer is not the line after its question:\n{self.body}")

    def test_a_code_heading_stays(self):
        self.assertIn("## Code", self.lines, self.body)
        self.assertLess(self.body.find(PROSE[1][:60]), self.body.find("## Code"))


if __name__ == "__main__":
    unittest.main()

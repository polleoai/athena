"""arcus#29, Athena's side: embedded videos reach Athena through its own capture path.

The Perplexity post "How Perplexity defended against an autonomous AI
attacker" (2026-12-02) has three Mux videos. Its HTML has no <video>: each is
an empty <figure> box with a figcaption, and the playback ids sit in the
page's data script (Sanity `videoEmbed` blocks, a desktop and a mobile
variant). Web Clipper and arcus 0.11.0 both dropped them without a trace.

arcus#29 keeps them: each video at its place in the body as
`[Video: <title>](<url>)` with its caption as an italic line under it, and
extractor_detail["videos"], in order, as {url, kind, poster, title, caption}.
This runs Athena's own path (bin/lib/arcus_html.extract_html_url, arcus's
Factory, the browser render) on loopback pages:
  - /post   the Perplexity post's shape: its 3 real playback ids, titles and
            captions, figures between paragraphs (the paragraphs are stand-ins);
  - /embeds a YouTube and a Vimeo iframe;
  - /video  a <video> with <source> children and a poster.
The page is never fetched from Perplexity. athena-27 builds on this (download
to raw/assets/*.mp4); until then Athena's adapter only carries the body.

Run from vault root (needs arcus with #29 and Playwright's Chromium):
    python3 -m pytest tests/test_arcus_videos.py -v
"""
from __future__ import annotations

import http.server
import importlib.util
import json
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

# The post's three videos, as its data script has them.
POST = [
    {"desktop": "3yZh3QDZ7SecebCKqjNo91xQS8vG5tbSKURxmlFZbRM", "mobile": "VollLMtFO6wZFSpbORlwBDL5fo6Oj005oNULiyfKIvSI",
     "title": "Autonomous AI attacker: Hourly request bursts",
     "caption": "Hourly application requests from the attacker's primary addresses and authenticated proxy "
                "sessions, October 24 to November 7 (UTC)."},
    {"desktop": "DJaSkqE9pr8Fj2FiBqFlWQbdzyG01Xe006YaR2HKRZOnI", "mobile": "mDJaSkqE9pr8Fj2FiBqFlWQbdzyG01Xe006YaR2HKRZOn",
     "title": "Autonomous AI attacker: Cairn campaign loop",
     "caption": "Cairn campaign loop reconstructed from recovered graph.yaml snapshots and workspace artifacts."},
    {"desktop": "SuJBS9CkEgIA00ZhGNr1r00WSVxBdew5FCAq8Ukn01gDPA", "mobile": "mSuJBS9CkEgIA00ZhGNr1r00WSVxBdew5FCAq8Ukn01",
     "title": "Autonomous AI attacker: Blocked task follow-ups",
     "caption": "A blocked branch in the Company A task graph spawning three parallel follow-up tasks."},
]
PARAS = [f"Paragraph {n} of the stand-in post. " + ("It says enough to be a real paragraph of prose. " * 4)
         for n in range(4)]


def _post_html() -> str:
    blocks = []
    for i, p in enumerate(PARAS):
        blocks.append({"_key": f"p{i}", "_type": "block", "style": "normal", "markDefs": [],
                       "children": [{"_key": f"s{i}", "_type": "span", "marks": [], "text": p}]})
        if i < len(POST):
            v = POST[i]
            blocks.append({"_key": f"v{i}", "_type": "videoEmbed", "caption": v["caption"], "hideControls": False,
                           "mobileMuxVideo": {"aspectRatio": "390:491", "playbackId": v["mobile"], "thumbnail": None,
                                              "title": v["title"] + " (mobile)"},
                           "muxVideo": {"playbackId": v["desktop"], "thumbnail": None,
                                        "title": v["title"] + " (desktop)"}})
    data = {"post": {"title": "Stand-in post", "body": blocks}}
    article = []
    for i, p in enumerate(PARAS):
        article.append(f"<p>{p}</p>")
        if i < len(POST):
            article.append('<figure class="my-14 flex w-full flex-col gap-3"><div class="relative aspect-video '
                           'w-full overflow-hidden rounded-lg bg-subtle"></div><figcaption class="text-secondary">'
                           f'<span class="mr-1.5" aria-hidden="true">FIG. 0{i + 1}</span>'
                           f"{POST[i]['caption'].replace(chr(39), '&#x27;')}</figcaption></figure>")
    return ("<!doctype html><html><head><title>Stand-in post</title></head><body><main><article>"
            "<h1>Stand-in post</h1>" + "".join(article) + "</article></main>"
            '<script>window.__PPL_INITIAL_SERVER_ROUTE__={"route":"/hub/blog/:slug"};'
            f"window.__PPL_INITIAL_SERVER_DATA__={json.dumps(data)};"
            "window.__PPL_INITIAL_SESSION__=null</script></body></html>")


def _page(inner: str) -> str:
    return ("<!doctype html><html><head><title>Embeds</title></head><body><main><article><h1>Embeds</h1>"
            f"<p>{PARAS[0]}</p>{inner}<p>{PARAS[1]}</p></article></main></body></html>")


PAGES = {
    "/post": _post_html(),
    "/embeds": _page('<iframe src="https://www.youtube.com/embed/dQw4w9WgXcQ?rel=0" title="A YouTube talk" '
                     f'allowfullscreen></iframe><p>{PARAS[2]}</p>'
                     '<iframe src="https://player.vimeo.com/video/76979871?h=8272103f6e" title="A Vimeo talk">'
                     "</iframe>"),
    "/video": _page('<figure><video poster="/media/launch.jpg" title="Launch" controls>'
                    '<source src="/media/launch.webm" type="video/webm"></video>'
                    "<figcaption>The launch, in slow motion.</figcaption></figure>"),
}


class _Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = PAGES.get(urlsplit(self.path).path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((body or "not here").encode())

    def log_message(self, *a):
        pass


@unittest.skipUnless(HAVE_ARCUS, "arcus-provider-runtime not installed")
class EmbeddedVideos(unittest.TestCase):
    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        real = url_safety.internal_url_reason
        stack = ExitStack()
        self.addCleanup(stack.close)
        # The loopback test server only: every other address keeps Athena's policy.
        stack.enter_context(mock.patch.object(
            url_safety, "internal_url_reason",
            lambda u: "" if urlsplit(u).hostname == "127.0.0.1" else real(u)))
        stack.enter_context(mock.patch.object(url_safety, "_address_is_internal", lambda ip: False))
        import arcus_html  # type: ignore
        self.arcus_html = arcus_html
        self.payloads = []
        read = arcus_html._read_arcus_outputs

        def spy(out_dir):
            payload, body = read(out_dir)
            self.payloads.append(payload)
            return payload, body
        stack.enter_context(mock.patch.object(arcus_html, "_read_arcus_outputs", spy))

    def capture(self, path):
        body, _images, _meta = self.arcus_html.extract_html_url(url=self.base + path)
        self.assertTrue(self.payloads, "arcus wrote no payload")
        return body, (self.payloads[-1].get("extractor_detail") or {}).get("videos")

    def assertInPlace(self, body, line, caption, before, after):
        at = body.find(line)
        self.assertNotEqual(at, -1, f"{line!r} not in the body:\n{body[:3000]}")
        self.assertEqual(body.count(line), 1, line)
        if caption:
            self.assertTrue(body[at + len(line):].startswith("\n\n*" + caption + "*\n"), body[at:at + 400])
        self.assertLess(body.find(before[:60]), at, f"{line!r} comes after its paragraph")
        if after:
            self.assertGreater(body.find(after[:60]), at, f"{line!r} comes before the next paragraph")

    def test_the_posts_three_mux_videos_in_order_each_after_its_paragraph(self):
        body, videos = self.capture("/post")
        want = [{"url": f"https://stream.mux.com/{v['desktop']}.m3u8", "kind": "hls",
                 "poster": f"https://image.mux.com/{v['desktop']}/thumbnail.jpg",
                 "title": v["title"] + " (desktop)", "caption": v["caption"]} for v in POST]
        self.assertEqual(videos, want)
        for i, w in enumerate(want):
            self.assertInPlace(body, f"[Video: {w['title']}]({w['url']})", w["caption"], PARAS[i], PARAS[i + 1])
        for v in POST:
            self.assertNotIn(v["mobile"], body, "the desktop variant only, once")

    def test_youtube_and_vimeo_iframes(self):
        body, videos = self.capture("/embeds")
        self.assertEqual(videos, [
            {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "kind": "embed",
             "poster": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg", "title": "A YouTube talk", "caption": ""},
            {"url": "https://vimeo.com/76979871", "kind": "embed", "poster": None, "title": "A Vimeo talk",
             "caption": ""},
        ])
        self.assertInPlace(body, "[Video: A YouTube talk](https://www.youtube.com/watch?v=dQw4w9WgXcQ)", "",
                           PARAS[0], PARAS[2])
        self.assertInPlace(body, "[Video: A Vimeo talk](https://vimeo.com/76979871)", "", PARAS[2], PARAS[1])

    def test_a_video_element_with_source_children(self):
        body, videos = self.capture("/video")
        self.assertEqual(videos, [{"url": self.base + "/media/launch.webm", "kind": "webm",
                                   "poster": self.base + "/media/launch.jpg", "title": "Launch",
                                   "caption": "The launch, in slow motion."}])
        self.assertInPlace(body, f"[Video: Launch]({self.base}/media/launch.webm)", "The launch, in slow motion.",
                           PARAS[0], PARAS[1])


if __name__ == "__main__":
    unittest.main()

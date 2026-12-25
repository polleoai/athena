"""arcus#32, Athena's side: the media embeds #29 left out reach Athena's capture.

arcus 0.12.0 kept YouTube, Vimeo, Loom, Mux and <video> (#29) but dropped,
without a trace, iframes from Wistia, Dailymotion, Twitch and TikTok, every
<audio>, and Spotify / Apple Podcasts / SoundCloud players. The fix (arcus
a51be3d) keeps them at their place in the body:
  * a video iframe as `[Video: <title>](<url>)`, listed in
    extractor_detail["videos"] with kind "embed";
  * audio as `[Audio: <title>](<url>)` with its caption as an italic line,
    listed in extractor_detail["audio"] (the key only when there is audio).

This runs Athena's own path on loopback pages, as tests/test_arcus_videos.py
does: bin/lib/arcus_html.extract_html_url (arcus's Factory, the browser
render), then video_assets.save_videos, which Athena's ingest runs on the
videos. Athena's side of the contract:
  * a new embed video is a player page: never downloaded; one with a poster
    (Dailymotion) gets a `![Player: ...](poster)` line above it;
  * audio stays a link in the body (nothing downloads it; asset_download
    only rewrites image lines);
  * unknown players and non-http(s) sources never reach the body.
Nothing here leaves the machine: the open_url seam fails the test if called.

Run from vault root (needs arcus with #32 and Playwright's Chromium):
    python3 -m pytest tests/test_arcus_media_32.py -v
"""
from __future__ import annotations

import http.server
import importlib.util
import re
import sys
import tempfile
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

PARAS = [f"Paragraph {n} of the stand-in page. " + ("It says enough to be a real paragraph of prose. " * 4)
         for n in range(6)]


def _page(title: str, items: list[str]) -> str:
    """Each item sits after its own paragraph; the last paragraph closes the page."""
    inner = "".join(f"<p>{PARAS[i]}</p>{item}" for i, item in enumerate(items))
    return (f"<!doctype html><html><head><title>{title}</title></head><body><main><article><h1>{title}</h1>"
            f"{inner}<p>{PARAS[len(items)]}</p></article></main></body></html>")


# (iframe src, canonical url, poster), as arcus's integration guide has them.
VIDEOS = [
    ("https://fast.wistia.net/embed/iframe/abc123xyz9?videoFoam=true",
     "https://fast.wistia.net/embed/iframe/abc123xyz9", None),
    ("https://www.dailymotion.com/embed/video/x8abc12?autoplay=1", "https://www.dailymotion.com/video/x8abc12",
     "https://www.dailymotion.com/thumbnail/video/x8abc12"),
    ("https://player.twitch.tv/?video=v1234567890&parent=ex.test", "https://www.twitch.tv/videos/1234567890", None),
    ("https://clips.twitch.tv/embed?clip=FunnyClipSlug-abc_12&parent=ex.test",
     "https://clips.twitch.tv/FunnyClipSlug-abc_12", None),
    ("https://www.tiktok.com/embed/v2/7212345678901234567?lang=en",
     "https://www.tiktok.com/embed/v2/7212345678901234567", None),
]
PLAYERS = [
    ("https://open.spotify.com/embed/episode/4rOoJ6Egrf8K2IrywzwOMk?utm_source=generator",
     "https://open.spotify.com/episode/4rOoJ6Egrf8K2IrywzwOMk"),
    ("https://embed.podcasts.apple.com/us/podcast/the-show/id1234567890?i=1000123456789&theme=auto",
     "https://podcasts.apple.com/us/podcast/the-show/id1234567890?i=1000123456789"),
    ("https://w.soundcloud.com/player/?url=https%3A//soundcloud.com/artist-name/track-name&color=%23ff5500",
     "https://soundcloud.com/artist-name/track-name"),
]

PAGES = {
    "/videos": _page("Videos", [f'<iframe src="{src}" title="Clip {i}" allowfullscreen></iframe>'
                                for i, (src, _u, _p) in enumerate(VIDEOS)]),
    "/audio": _page("Audio", [
        '<audio controls src="/media/ep1.mp3" title="Episode 1"></audio>',
        '<figure><audio controls><source src="/media/talk" type="audio/ogg">'
        '<source src="/media/talk.mp3" type="audio/mpeg"></audio>'
        "<figcaption>The talk, in full.</figcaption></figure>",
    ] + [f'<iframe src="{src}" title="Listen {i}"></iframe>' for i, (src, _u) in enumerate(PLAYERS)]),
    "/unsafe": _page("Unsafe", [
        '<iframe src="https://evil.test/embed/video/x8abc12" title="Fake"></iframe>'
        '<iframe src="https://open.spotify.com.evil.test/embed/track/4rOoJ6Egrf8K2IrywzwOMk"></iframe>'
        '<iframe src="https://w.soundcloud.com/player/?url=javascript%3Aalert(1)"></iframe>'
        '<audio src="javascript:alert(1)"></audio><audio><source src="data:audio/mp3;base64,AAAA"></audio>',
    ]),
    "/no-media": _page("No media", ["<p>Nothing to play here.</p>"]),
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


def _no_fetch(*a, **k):
    raise AssertionError(f"video_assets tried to fetch {a!r}: a player page is never downloaded")


@unittest.skipUnless(HAVE_ARCUS, "arcus-provider-runtime not installed")
class MediaEmbeds32(unittest.TestCase):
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
        body, _images, meta = self.arcus_html.extract_html_url(url=self.base + path)
        self.assertTrue(self.payloads, "arcus wrote no payload")
        return body, meta, self.payloads[-1].get("extractor_detail") or {}

    def assertInPlace(self, body, line, before, after, caption=""):
        at = body.find(line)
        self.assertNotEqual(at, -1, f"{line!r} not in the body:\n{body[:4000]}")
        self.assertEqual(body.count(line), 1, line)
        if caption:
            self.assertTrue(body[at + len(line):].startswith("\n\n*" + caption + "*\n"), body[at:at + 400])
        self.assertLess(body.find(before[:60]), at, f"{line!r} comes after its paragraph")
        self.assertGreater(body.find(after[:60]), at, f"{line!r} comes before the next paragraph")

    def save(self, body, videos):
        from video_assets import save_videos  # type: ignore
        with tempfile.TemporaryDirectory() as vault:
            out, saved, notes = save_videos(vault, "media-32", body, videos, open_url=_no_fetch, ffmpeg=None)
            self.assertFalse(any(Path(vault).rglob("*.*")), "nothing is written for player pages")
        return out, saved, notes

    def test_wistia_dailymotion_twitch_tiktok_iframes_are_embed_videos_in_place(self):
        body, meta, detail = self.capture("/videos")
        want = [{"url": u, "kind": "embed", "poster": p, "title": f"Clip {i}", "caption": ""}
                for i, (_s, u, p) in enumerate(VIDEOS)]
        self.assertEqual(detail.get("videos"), want)
        self.assertEqual(meta["videos"], want, "Athena's metadata carries arcus's list as is")
        self.assertNotIn("audio", detail, "the audio key only when the page has audio")
        for i, w in enumerate(want):
            self.assertInPlace(body, f"[Video: {w['title']}]({w['url']})", PARAS[i], PARAS[i + 1])

    def test_embed_videos_are_never_downloaded_and_a_poster_becomes_a_player_line(self):
        body, meta, _detail = self.capture("/videos")
        out, saved, _notes = self.save(body, meta["videos"])
        self.assertEqual(saved, [])
        dm_url, dm_poster = VIDEOS[1][1], VIDEOS[1][2]
        self.assertIn(f"![Player: Clip 1]({dm_poster})\n[Video: Clip 1]({dm_url})", out)
        self.assertEqual(out.count("![Player:"), 1, "only Dailymotion has a poster")
        self.assertEqual(out.replace(f"![Player: Clip 1]({dm_poster})\n", ""), body,
                         "nothing else in the body changes")

    def test_audio_elements_and_players_are_audio_links_in_place(self):
        body, meta, detail = self.capture("/audio")
        want = [
            {"url": self.base + "/media/ep1.mp3", "kind": "mp3", "poster": None, "title": "Episode 1", "caption": ""},
            {"url": self.base + "/media/talk", "kind": "ogg", "poster": None, "title": "",
             "caption": "The talk, in full."},
        ] + [{"url": u, "kind": "embed", "poster": None, "title": f"Listen {i}", "caption": ""}
             for i, (_s, u) in enumerate(PLAYERS)]
        self.assertEqual(detail.get("audio"), want)
        self.assertFalse(detail.get("videos"), "audio is not listed as video")
        self.assertFalse(meta["videos"])
        self.assertInPlace(body, f"[Audio: Episode 1]({want[0]['url']})", PARAS[0], PARAS[1])
        self.assertInPlace(body, f"[Audio]({want[1]['url']})", PARAS[1], PARAS[2], caption="The talk, in full.")
        for i, w in enumerate(want[2:], start=2):
            self.assertInPlace(body, f"[Audio: {w['title']}]({w['url']})", PARAS[i], PARAS[i + 1])

    def test_audio_stays_a_link_through_athenas_asset_steps(self):
        body, meta, _detail = self.capture("/audio")
        out, saved, _notes = self.save(body, meta["videos"])
        self.assertEqual((out, saved), (body, []))
        import asset_download  # type: ignore
        self.assertFalse(any(asset_download.IMG_RE.search(ln) for ln in body.splitlines() if "[Audio" in ln),
                         "no audio line looks like an image to asset_download")

    def test_unknown_players_and_unsafe_sources_stay_out(self):
        body, meta, detail = self.capture("/unsafe")
        self.assertFalse(detail.get("videos"))
        self.assertNotIn("audio", detail)
        self.assertFalse(meta["videos"])
        for bad in ("evil.test", "javascript", "data:audio", "[Audio", "[Video"):
            self.assertNotIn(bad, body)

    def test_a_page_without_media_has_neither_list(self):
        body, meta, detail = self.capture("/no-media")
        self.assertFalse(detail.get("videos"))
        self.assertNotIn("audio", detail)
        self.assertFalse(re.search(r"\[(Audio|Video)", body), body)


if __name__ == "__main__":
    unittest.main()

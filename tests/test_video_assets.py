"""athena-27: a capture keeps the page's embedded videos as local files, safely.

arcus 0.12.0 (#29) reports each video a page embeds: in the body as
`[Video: <title>](<url>)` (caption under it), and in extractor_detail["videos"]
as {url, kind, poster, title, caption}; kind is "hls", a file type, or "embed".
video_assets.save_videos keeps them under raw/assets/<slug>/.

Invariants (review of 08028702, 12-04: SSRF, clobbered files, injection, no caps):
  * every byte comes through Athena's checked fetcher (url_safety.safe_urlopen:
    the address pinned, every redirect checked): a file video is streamed by
    Python; an HLS video's playlists, init map, keys and segments are each
    fetched that way and ffmpeg only remuxes the local copy
    (-protocol_whitelist file,crypto, -f hls); ffmpeg never opens a network URL;
  * a live playlist (no #EXT-X-ENDLIST) is refused;
  * the file is named by the URL's hash, written to a temp name and renamed:
    an existing file is reused, never overwritten, and a failure never deletes a
    file this run did not create;
  * the title is escaped; a poster that is not a plain http(s) URL is dropped;
  * at most MAX_VIDEOS per page, a per-video and a whole-page byte budget, and
    a whole-page deadline; a video over its budget is a failure, not a save;
  * a player embed is never downloaded: a `![Player: ...]` marker (its poster)
    goes above the link, and lint #57 does not list it;
  * every fallback leaves no file and a note; running it again changes nothing.
"""
from __future__ import annotations

import hashlib
import http.server
import io
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
import video_assets as va  # noqa: E402

SLUG = "perplexity-ai-hub-blog-how-perplexity-defended"
MUX_URL = "https://stream.mux.com/abc123.m3u8"
MUX = {"url": MUX_URL, "kind": "hls", "poster": "https://image.mux.com/abc123/thumbnail.jpg",
       "title": "Attack timeline", "caption": "The attacker's agent, step by step."}
MP4 = {"url": "https://cdn.e.com/launch.mp4", "kind": "mp4", "poster": None, "title": "Launch", "caption": ""}
YT = {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "kind": "embed",
      "poster": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg", "title": "A YouTube talk", "caption": ""}


def body_for(*videos):
    return "Intro.\n\n" + "".join(f"[Video: {v['title']}]({v['url']})\n*cap*\n\nText.\n\n" for v in videos)


def hname(url, ext):
    return f"video-{hashlib.sha256(url.encode()).hexdigest()[:16]}.{ext}"


MASTER = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nlow.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=2000000\nhigh.m3u8\n"
MEDIA = ("#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-TARGETDURATION:4\n#EXT-X-MAP:URI=\"init.mp4\"\n"
         "#EXTINF:4.0,\nseg0.m4s\n#EXTINF:4.0,\nseg1.m4s\n#EXT-X-ENDLIST\n")


class FakeWeb:
    """Stands in for url_safety.safe_urlopen: serves bytes by URL, records every request."""

    def __init__(self, pages, refuse=()):
        self.pages, self.refuse, self.asked = dict(pages), set(refuse), []

    def __call__(self, url, timeout=30):
        self.asked.append(url)
        if url in self.refuse:
            raise va.FetchRefused(f"refusing to fetch {url}: a private address")
        if url not in self.pages:
            raise OSError(f"404 {url}")
        return io.BytesIO(self.pages[url])


def mux_web(media=MEDIA):
    b = "https://stream.mux.com/"
    return FakeWeb({MUX_URL: MASTER.encode(), b + "high.m3u8": media.encode(), b + "low.m3u8": media.encode(),
                    b + "init.mp4": b"INIT", b + "seg0.m4s": b"S0", b + "seg1.m4s": b"S1"})


class FakeFfmpeg:
    def __init__(self, rc=0):
        self.rc, self.calls = rc, []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if "cwd" in kw and "-i" in cmd:  # what ffmpeg would read, kept for the tests
            self.playlist = (Path(kw["cwd"]) / cmd[cmd.index("-i") + 1]).read_text()
        if self.rc == 0:
            Path(cmd[-1]).write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return subprocess.CompletedProcess(cmd, self.rc, "", "boom" if self.rc else "")


class Vault(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-27-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "raw" / "assets").mkdir(parents=True)
        self.dir = self.kb / "raw" / "assets" / SLUG

    def save(self, body, videos, **kw):
        kw.setdefault("ffmpeg", "/opt/fake/ffmpeg")
        kw.setdefault("run", FakeFfmpeg())
        return va.save_videos(self.kb, SLUG, body, list(videos), **kw)

    def files(self):
        return sorted(p.name for p in self.dir.iterdir()) if self.dir.exists() else []


class FileVideos(Vault):
    def test_streamed_by_python_named_by_hash_no_ffmpeg(self):
        web, run = FakeWeb({MP4["url"]: b"MP4DATA"}), FakeFfmpeg()
        body, saved, notes = self.save(body_for(MP4), [MP4], open_url=web, run=run)
        name = hname(MP4["url"], "mp4")
        self.assertEqual(saved, [f"raw/assets/{SLUG}/{name}"], notes)
        self.assertEqual((self.dir / name).read_bytes(), b"MP4DATA")
        self.assertIn(f"![Video: Launch](../../assets/{SLUG}/{name})\n[Video: Launch]({MP4['url']})", body)
        self.assertEqual(run.calls, [], "a file video needs no ffmpeg")
        self.assertEqual(web.asked, [MP4["url"]])

    def test_over_its_byte_budget_is_a_failure_and_leaves_nothing(self):
        web = FakeWeb({MP4["url"]: b"x" * 100})
        body, saved, notes = self.save(body_for(MP4), [MP4], open_url=web, max_bytes=50)
        self.assertEqual(saved, [])
        self.assertEqual(self.files(), [])
        self.assertTrue(any("too large" in n for n in notes), notes)

    def test_an_existing_file_is_reused_not_overwritten(self):
        self.dir.mkdir(parents=True)
        name = hname(MP4["url"], "mp4")
        (self.dir / name).write_bytes(b"EARLIER CAPTURE")
        web = FakeWeb({MP4["url"]: b"NEW BYTES"})
        body, saved, _ = self.save(body_for(MP4), [MP4], open_url=web)
        self.assertEqual((self.dir / name).read_bytes(), b"EARLIER CAPTURE")
        self.assertEqual(web.asked, [], "nothing fetched for a file already kept")
        self.assertIn(f"![Video: Launch](../../assets/{SLUG}/{name})", body)

    def test_a_failure_never_deletes_a_file_it_did_not_create(self):
        self.dir.mkdir(parents=True)
        (self.dir / "video-other.mp4").write_bytes(b"KEEP")
        self.save(body_for(MP4), [MP4], open_url=FakeWeb({}))
        self.assertEqual(self.files(), ["video-other.mp4"])


class HlsVideos(Vault):
    def test_every_byte_comes_through_the_checked_fetcher_and_ffmpeg_stays_local(self):
        web, run = mux_web(), FakeFfmpeg()
        body, saved, notes = self.save(body_for(MUX), [MUX], open_url=web, run=run)
        name = hname(MUX_URL, "mp4")
        self.assertEqual(saved, [f"raw/assets/{SLUG}/{name}"], notes)
        b = "https://stream.mux.com/"
        self.assertEqual(web.asked, [MUX_URL, b + "high.m3u8", b + "init.mp4", b + "seg0.m4s", b + "seg1.m4s"],
                         "the highest variant, its map and segments, each through the fetcher")
        cmd, kw = run.calls[0]
        self.assertNotIn("shell", kw)
        self.assertIn("timeout", kw)
        self.assertEqual(cmd[cmd.index("-protocol_whitelist") + 1], "file,crypto")
        self.assertEqual(cmd[cmd.index("-f") + 1], "hls")
        src = cmd[cmd.index("-i") + 1]
        self.assertFalse(src.startswith(("http:", "https:")), "ffmpeg never opens a network URL")
        self.assertTrue(Path(cmd[-1]).parent.resolve() == self.dir.resolve(), "written beside the final file")
        self.assertEqual(self.files(), [name], "temp renamed; nothing else left")

    def test_a_live_playlist_is_refused(self):
        web = mux_web(MEDIA.replace("#EXT-X-ENDLIST\n", ""))
        body, saved, notes = self.save(body_for(MUX), [MUX], open_url=web)
        self.assertEqual(saved, [])
        self.assertTrue(any("live" in n for n in notes), notes)

    def test_a_refused_segment_fails_the_video_and_leaves_nothing(self):
        web = mux_web()
        web.refuse.add("https://stream.mux.com/seg1.m4s")
        body, saved, notes = self.save(body_for(MUX), [MUX], open_url=web)
        self.assertEqual(saved, [])
        self.assertEqual(self.files(), [])
        self.assertTrue(any("private address" in n for n in notes), notes)
        self.assertIn(f"![Poster: Attack timeline]({MUX['poster']})\n[Video: Attack timeline]({MUX_URL})", body)

    def test_a_segment_on_another_scheme_is_refused(self):
        web = mux_web(MEDIA.replace("seg1.m4s", "file:///etc/passwd"))
        body, saved, notes = self.save(body_for(MUX), [MUX], open_url=web)
        self.assertEqual(saved, [])
        self.assertNotIn("file:///etc/passwd", web.asked)



class HlsLocalFiles(Vault):
    """Review 2 (12-04): with only file,crypto whitelisted ffmpeg could still be
    steered to local files the page chose: a second URI= in a tag, or a tag the
    rewrite left alone (#EXT-X-MEDIA, a nested STREAM-INF). The local playlist
    is now written from an allowlist and checked; anything else is refused."""

    def refused(self, media, extra=None):
        web, run = mux_web(media), FakeFfmpeg()
        web.pages.update(extra or {})
        body, saved, notes = self.save(body_for(MUX), [MUX], open_url=web, run=run)
        self.assertEqual(saved, [], notes)
        self.assertEqual(run.calls, [], "ffmpeg never runs on a playlist that failed the check")
        return notes

    def test_a_second_uri_attribute_is_refused(self):
        self.refused(MEDIA.replace('#EXT-X-MAP:URI="init.mp4"', '#EXT-X-MAP:XURI="init.mp4",URI="/etc/private.ts"'))

    def test_a_media_tag_is_refused(self):
        self.refused(MEDIA.replace("#EXTINF:4.0,\nseg0.m4s", '#EXT-X-MEDIA:TYPE=AUDIO,URI="../secret/a.m3u8"\n#EXTINF:4.0,\nseg0.m4s'))

    def test_a_nested_stream_inf_is_refused(self):
        self.refused(MEDIA.replace("#EXT-X-ENDLIST", "#EXT-X-STREAM-INF:BANDWIDTH=1\nother.m3u8\n#EXT-X-ENDLIST"))

    def test_an_unknown_tag_is_refused(self):
        self.refused(MEDIA.replace("#EXT-X-ENDLIST", "#EXT-X-DEFINE:NAME=\"x\",VALUE=\"/etc\"\n#EXT-X-ENDLIST"))

    def test_an_unquoted_value_with_whitespace_is_refused(self):
        # ffmpeg ends an unquoted value at whitespace; this parser must not see less than it does
        self.refused(MEDIA.replace('#EXT-X-MAP:URI="init.mp4"', '#EXT-X-MAP:URI="init.mp4",BYTERANGE=1 URI=/etc/x.ts'))

    def test_control_characters_are_refused(self):
        for ch in ("\x0b", "\x00", "\x85", "\u2028", "\x1c"):
            with self.subTest(ch=repr(ch)):
                # the split-off piece is served too, so only the control-character check can stop it
                weird = f"seg1.m4s{ch}/etc/private.ts"
                self.refused(MEDIA.replace("seg1.m4s", weird),
                             {"https://stream.mux.com/etc/private.ts": b"P",
                              urllib.parse.urljoin("https://stream.mux.com/x", weird): b"P"})

    def test_every_line_is_rebuilt_from_parsed_parts(self):
        run = FakeFfmpeg()
        noisy = MEDIA.replace("#EXTINF:4.0,", "#EXTINF:4.0,Some Title, with commas")
        self.save(body_for(MUX), [MUX], open_url=mux_web(noisy), run=run)
        self.assertNotIn("Some Title", run.playlist)
        self.assertIn("#EXTINF:4.0,\n", run.playlist)

    def test_ffmpeg_runs_in_the_temp_dir_with_allowed_extensions(self):
        run = FakeFfmpeg()
        self.save(body_for(MUX), [MUX], open_url=mux_web(), run=run)
        cmd, kw = run.calls[0]
        self.assertIn("-allowed_extensions", cmd)
        self.assertTrue(Path(kw["cwd"]).name.startswith("athena-hls-"), kw.get("cwd"))


class PlaylistParts(unittest.TestCase):
    """Each layer of the playlist rebuild on its own (the end-to-end tests pass
    through several layers at once)."""

    def test_an_unquoted_value_with_whitespace_or_quote(self):
        for text in ('BYTERANGE=1 URI=/etc/x.ts', 'METHOD=AES-128 X', 'IV=0x1"2'):
            with self.subTest(text=text), self.assertRaises(va._Fail):
                va._attrs(text)
        self.assertEqual(va._attrs('METHOD=AES-128,URI="k.key"'), [("METHOD", "AES-128"), ("URI", '"k.key"')])

    def test_extinf_keeps_only_its_duration(self):
        self.assertEqual(va._rebuild("#EXTINF", "4.0,A title, with commas", None), "#EXTINF:4.0,")

    def test_key_and_map_keep_only_their_own_attributes(self):
        loc = lambda uri, ext: "p1" + ext  # noqa: E731
        self.assertEqual(va._rebuild("#EXT-X-KEY", 'METHOD=AES-128,URI="k",IV=0xAB', loc),
                         '#EXT-X-KEY:METHOD=AES-128,URI="p1.key",IV=0xAB')
        for tag, value in (("#EXT-X-KEY", 'METHOD=AES-128,URI="k",XURI="/etc/p.ts"'),
                           ("#EXT-X-MAP", 'URI="i",FOO=1'), ("#EXT-X-KEY", 'METHOD=SAMPLE-AES,URI="k"')):
            with self.subTest(value=value), self.assertRaises(va._Fail):
                va._rebuild(tag, value, loc)


class Robust(Vault):
    def test_a_malformed_uri_is_a_note_not_a_failed_capture(self):
        body, saved, notes = self.save(body_for(MUX), [MUX], open_url=mux_web(MEDIA.replace("seg1.m4s", "http://[bad")))
        self.assertEqual(saved, [])
        self.assertTrue(notes)

    def test_a_slow_drip_server_cannot_outlast_the_deadline(self):
        import time as _t

        class Drip:
            def __init__(s):
                s.n = 0

            def read(s, n=-1):
                s.n += 1
                _t.sleep(0.05)
                return b"x" if s.n < 200 else b""

            read1 = read

        body, saved, notes = self.save(body_for(MP4), [MP4], open_url=lambda u, timeout=30: Drip(), page_seconds=0.3)
        self.assertEqual(saved, [])
        self.assertTrue(any("time budget" in n for n in notes), notes)


class PageText(Vault):
    def test_the_title_is_escaped_and_a_bad_poster_dropped(self):
        evil = dict(MP4, title="x](https://evil)\n<script>", poster="javascript:alert(1)")
        body, saved, _ = self.save(f"[Video: x]({MP4['url']})\n", [evil], open_url=FakeWeb({MP4["url"]: b"D"}))
        self.assertEqual(len(saved), 1, "saved, so its title is written into the embed")
        self.assertNotIn("<script>", body)
        self.assertNotIn("](https://evil)", body)
        self.assertNotIn("javascript:", body)


class Limits(Vault):
    def test_at_most_max_videos_per_page(self):
        vids = [dict(MP4, url=f"https://cdn.e.com/v{i}.mp4", title=f"V{i}") for i in range(va.MAX_VIDEOS + 2)]
        web = FakeWeb({v["url"]: b"D" for v in vids})
        body, saved, notes = self.save(body_for(*vids), vids, open_url=web)
        self.assertEqual(len(saved), va.MAX_VIDEOS)
        self.assertTrue(any("more than" in n for n in notes), notes)

    def test_a_page_budget_stops_further_downloads(self):
        vids = [dict(MP4, url=f"https://cdn.e.com/v{i}.mp4", title=f"V{i}") for i in range(3)]
        web = FakeWeb({v["url"]: b"D" * 40 for v in vids})
        body, saved, notes = self.save(body_for(*vids), vids, open_url=web, page_bytes=60)
        self.assertEqual(len(saved), 1)
        self.assertTrue(any("budget" in n for n in notes), notes)

    def test_a_malformed_entry_is_ignored(self):
        body, saved, notes = self.save("x\n", ["not a dict", {"url": 5}, None], open_url=FakeWeb({}))
        self.assertEqual((body, saved), ("x\n", []))


class Embeds(Vault):
    def test_a_player_embed_gets_a_marker_never_a_download(self):
        web = FakeWeb({})
        body, saved, notes = self.save(body_for(YT), [YT], open_url=web)
        self.assertEqual(web.asked, [])
        self.assertIn(f"![Player: A YouTube talk]({YT['poster']})\n[Video: A YouTube talk]({YT['url']})", body)
        self.assertEqual(notes, [])

    def test_running_it_again_changes_nothing(self):
        web = FakeWeb({MP4["url"]: b"D"})
        body, _, _ = self.save(body_for(MP4, YT, MUX), [MP4, YT, MUX], open_url=web)
        again, saved, _ = self.save(body, [MP4, YT, MUX], open_url=FakeWeb({}))
        self.assertEqual(again, body)
        self.assertEqual(saved, [])


class LintListsUnsavedVideos(Vault):
    def test_listed_until_saved_players_never(self):
        art = self.kb / "raw" / "webpages" / "artifacts"
        art.mkdir(parents=True)
        unsaved, _, _ = self.save(body_for(MUX, YT), [MUX, YT], open_url=FakeWeb({}))
        (art / "a.md").write_text(f'---\nsource: "https://e.com/a"\n---\n{unsaved}', encoding="utf-8")
        saved_body, _, _ = self.save(body_for(MP4), [MP4], open_url=FakeWeb({MP4["url"]: b"D"}))
        (art / "b.md").write_text(f'---\nsource: "https://e.com/b"\n---\n{saved_body}', encoding="utf-8")
        self.assertEqual(va.unsaved_videos(self.kb), [("raw/webpages/artifacts/a.md", MUX_URL)])


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class RealHls(Vault):
    """One real run: ffmpeg makes a 2 s HLS stream; it is served on loopback,
    fetched by save_videos (with a test opener allowing loopback) and remuxed."""

    def test_a_real_hls_stream_is_kept(self):
        www = Path(tempfile.mkdtemp(prefix="athena-27-www-"))
        self.addCleanup(shutil.rmtree, www, ignore_errors=True)
        ff = shutil.which("ffmpeg")
        subprocess.run([ff, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc=duration=2:size=64x48:rate=5", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                        "-f", "hls", "-hls_time", "1", "-hls_playlist_type", "vod", str(www / "s.m3u8")],
                       check=True, timeout=120)

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(s, *a, **k):
                super().__init__(*a, directory=str(www), **k)

            def log_message(s, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        url = f"http://127.0.0.1:{srv.server_address[1]}/s.m3u8"
        video = {"url": url, "kind": "hls", "poster": None, "title": "Clip", "caption": ""}
        body, saved, notes = va.save_videos(
            self.kb, SLUG, f"[Video: Clip]({url})\n", [video],
            open_url=lambda u, timeout=30: urllib.request.urlopen(u, timeout=timeout))  # loopback is refused in real use
        self.assertEqual(len(saved), 1, notes)
        probe = subprocess.run([ff, "-nostdin", "-v", "error", "-i", str(self.kb / saved[0]), "-f", "null", "-"],
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(probe.returncode, 0, probe.stderr)


class Wiring(unittest.TestCase):
    def test_print_body_passes_the_videos_and_capture_saves_them(self):
        src = (ROOT / "bin" / "lib" / "arcus_html.py").read_text(encoding="utf-8")
        self.assertTrue('extractor_detail.get("videos")' in src, "extract_html_url carries the videos")
        self.assertTrue('print(f"VIDEO: {json.dumps(v' in src, "--print-body passes them on")
        cap = (ROOT / "bin" / "lib" / "capture.py").read_text(encoding="utf-8")
        self.assertTrue("save_videos(" in cap, "capture saves them")
        self.assertTrue('"VIDEO: "' in cap, "capture reads the VIDEO lines")


if __name__ == "__main__":
    unittest.main()

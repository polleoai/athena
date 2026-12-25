"""Keep a captured page's embedded videos as local files, safely (athena-27).

arcus 0.12.0 (#29) reports each video a page embeds: in the body as
`[Video: <title>](<url>)` (its caption as an italic line under it), and in
extractor_detail["videos"] as {url, kind, poster, title, caption}. kind is
"hls" (a Mux stream), a file type ("mp4", "webm", ...), or "embed" (YouTube,
Vimeo). The Perplexity post of 2026-12-02 lost its three Mux videos to every
capture path before this.

  save_videos(vault, slug, body, videos) -> (body, saved, notes)

The URLs come from an untrusted page, so every byte is fetched by Python
through url_safety.safe_urlopen (the address pinned, every redirect checked;
review of 08028702: ffmpeg's own requests followed redirects and HLS
sub-requests past the up-front check):
  * a file video is streamed straight to disk, no ffmpeg;
  * an HLS video's master and media playlists, init map, keys and segments are
    each fetched that way into a temp dir, the playlist is rewritten to the
    local copies, and ffmpeg only remuxes those (-protocol_whitelist
    file,crypto, -f hls). A live playlist (no #EXT-X-ENDLIST) is refused.
Files are named by the URL's hash (video-<sha256[:16]>.<ext>), written to a temp
name and renamed: one already there is reused, never overwritten, and a failure
removes only what this run wrote. Titles are cleaned and a poster must be a
plain http(s) URL. At most MAX_VIDEOS per page, a per-video and a whole-page
byte budget, and a whole-page deadline. A player embed is never downloaded: a
`![Player: ...]` marker (its poster) goes above its link. Any failure falls back
to `![Poster: ...]` and a note; a capture never fails over a video. Running it
over its own output changes nothing.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import safe_write  # Security Rule 2: nothing is written outside the vault

MAX_VIDEOS = 10
MAX_BYTES = 500 * 1024 * 1024          # one video
PAGE_BYTES = 1536 * 1024 * 1024        # all the page's videos together
PAGE_SECONDS = 1800                    # all the page's videos together
REMUX_TIMEOUT_S = 600
MAX_SEGMENTS = 5000
PLAYLIST_BYTES = 8 * 1024 * 1024
_CHUNK = 64 * 1024
_FILE_KINDS = {"mp4", "webm", "mov", "m4v", "ogg", "ogv", "mkv"}
# ffmpeg's default hls allowed_extensions, for naming the local segment copies
_SEG_EXTS = {".ts", ".m4s", ".mp4", ".m4v", ".m4a", ".aac", ".mp3", ".mpegts", ".mpg", ".mpeg", ".ac3", ".vtt"}
_POSTER_OK = re.compile(r"^https?://[^\s()<>\[\]\"'`]+$")
_DONE_MARKERS = ("![Video: ", "![Poster: ", "![Player: ")
# The only tags written into the local playlist ffmpeg reads (review 2, 12-04:
# any other URI-bearing tag, e.g. #EXT-X-MEDIA or a nested STREAM-INF, could
# point ffmpeg at a local file). Anything else refuses the video.
_HLS_TAGS = {"#EXTM3U", "#EXT-X-VERSION", "#EXT-X-TARGETDURATION", "#EXT-X-MEDIA-SEQUENCE",
             "#EXT-X-DISCONTINUITY-SEQUENCE", "#EXT-X-PLAYLIST-TYPE", "#EXT-X-INDEPENDENT-SEGMENTS",
             "#EXTINF", "#EXT-X-BYTERANGE", "#EXT-X-DISCONTINUITY", "#EXT-X-PROGRAM-DATE-TIME",
             "#EXT-X-ALLOW-CACHE", "#EXT-X-KEY", "#EXT-X-MAP", "#EXT-X-ENDLIST"}
_LOCAL_NAME = re.compile(r"^p\d+\.[a-z0-9]+$")
_FFMPEG_EXTS = "ts,m4s,mp4,m4v,m4a,aac,mp3,mpegts,mpg,mpeg,ac3,vtt,key"


class FetchRefused(Exception):
    """url_safety refused a URL or one of its redirects."""


class _Fail(Exception):
    pass


def _default_open(url: str, timeout: float = 30):
    from url_safety import UnsafeURLError, safe_urlopen
    try:
        return safe_urlopen(url, timeout=timeout)
    except UnsafeURLError as e:
        raise FetchRefused(str(e)) from e


def _checked(url: str) -> str:
    if urlsplit(url).scheme.lower() not in ("http", "https"):
        raise _Fail(f"refusing a non-web URL in the stream: {url[:80]}")
    return url


class _Fetcher:
    """Reads URLs through `open_url`, counting bytes against the video's and
    the page's budgets."""

    def __init__(self, open_url, video_limit: int, page_left: int, deadline: float):
        self.open_url, self.video_limit, self.page_left, self.deadline = open_url, video_limit, page_left, deadline
        self.used = 0

    def _left(self):
        return min(self.video_limit, self.page_left) - self.used

    def to_file(self, url: str, path: Path, cap: int | None = None):
        url = _checked(url)
        left_s = self.deadline - time.monotonic()
        if left_s <= 0:
            raise _Fail("the page's video time budget ran out")
        try:
            resp = self.open_url(url, timeout=max(1.0, min(30.0, left_s)))
        except FetchRefused as e:
            raise _Fail(str(e)) from e
        except Exception as e:  # noqa: BLE001 — a network error is a fallback, never a failed capture
            raise _Fail(f"fetch failed: {type(e).__name__}: {str(e)[:120]}") from e
        try:
            read = getattr(resp, "read1", None) or resp.read
            got = 0
            with open(path, "wb") as out:  # vault-write-ok: a temp folder, or save_videos' own mkstemp file
                while True:
                    # Checked on every read: a server sending a byte every few
                    # seconds never trips a socket timeout (review 2).
                    if time.monotonic() > self.deadline:
                        raise _Fail("the page's video time budget ran out")
                    chunk = read(_CHUNK)
                    if not chunk:
                        break
                    got += len(chunk)
                    if cap is not None and got > cap:
                        raise _Fail("too large: a playlist over its size cap")
                    self.used += len(chunk)
                    if self._left() < 0:
                        which = "page budget" if self.page_left <= self.video_limit else "size cap"
                        raise _Fail(f"too large: over the {which}")
                    out.write(chunk)
        finally:
            close = getattr(resp, "close", None)
            if close:
                close()

    def text(self, url: str, tmp: Path) -> str:
        p = tmp / f"t{len(list(tmp.iterdir()))}"
        self.to_file(url, p, cap=PLAYLIST_BYTES)
        return p.read_text(encoding="utf-8", errors="replace")


def _hls(fetch: _Fetcher, url: str, tmp: Path) -> Path:
    """Fetch a VOD HLS stream's pieces into `tmp`; return the local playlist."""
    playlist = fetch.text(url, tmp)
    base = url
    if "#EXT-X-STREAM-INF" in playlist:
        best, best_bw = None, -1
        lines = playlist.splitlines()
        for i, line in enumerate(lines):
            if line.startswith("#EXT-X-STREAM-INF"):
                m = re.search(r"BANDWIDTH=(\d+)", line)
                bw = int(m.group(1)) if m else 0
                nxt = next((l.strip() for l in lines[i + 1:] if l.strip() and not l.startswith("#")), None)
                if nxt and bw > best_bw:
                    best, best_bw = nxt, bw
        if not best:
            raise _Fail("an HLS master playlist with no variant")
        base = _checked(urljoin(url, best))
        playlist = fetch.text(base, tmp)
    if "#EXT-X-ENDLIST" not in playlist:
        raise _Fail("a live stream (no #EXT-X-ENDLIST): not saved")
    out, n = [], 0

    def local(uri: str, ext_default: str) -> str:
        nonlocal n
        n += 1
        if n > MAX_SEGMENTS:
            raise _Fail(f"more than {MAX_SEGMENTS} stream parts")
        ext = os.path.splitext(urlsplit(uri).path)[1].lower()
        name = f"p{n}{ext if ext in _SEG_EXTS else ext_default}"
        fetch.to_file(_checked(urljoin(base, uri)), tmp / name)
        return name

    playlist = playlist.replace("\r\n", "\n")
    # Python and ffmpeg must see the same lines: refuse any character either
    # might read as a line break or a terminator (automated review, 12-04).
    if re.search("[\x00-\x08\x0b-\x1f\x7f\x85\u2028\u2029]", playlist):
        raise _Fail("an HLS playlist with control characters")
    for line in playlist.split("\n"):
        line = line.strip()
        if not line:
            continue
        if not line.startswith("#"):
            out.append(local(line, ".ts"))
            continue
        if not line.startswith("#EXT"):
            continue  # a comment
        tag, _, value = line.partition(":")
        if tag not in _HLS_TAGS:
            raise _Fail(f"an HLS tag Athena does not keep: {tag[:40]}")
        out.append(_rebuild(tag, value.strip(), local))
    # Every reference ffmpeg could follow must be one of our own local names.
    for line in out:
        if line is None:
            continue
        if line.startswith("#"):
            ok_refs = re.findall(r'(?<![A-Za-z0-9-])URI="p\d+\.[a-z0-9]+"', line)
            if line.upper().count("URI") != len(ok_refs):
                raise _Fail("the rewritten playlist refers outside its own parts")
        elif not _LOCAL_NAME.match(line):
            raise _Fail("the rewritten playlist refers outside its own parts")
    out = [l for l in out if l is not None]
    local_playlist = tmp / "local.m3u8"
    local_playlist.write_text("\n".join(out) + "\n", encoding="utf-8")  # vault-write-ok: a temp folder
    return local_playlist


_NUM = re.compile(r"^\d+$")
_RANGE = re.compile(r"^\d+(?:@\d+)?$")
_KEY_ATTRS = {"METHOD", "URI", "IV", "KEYFORMAT", "KEYFORMATVERSIONS"}
_MAP_ATTRS = {"URI", "BYTERANGE"}


def _rebuild(tag: str, value: str, local):
    """The line for `tag`, rebuilt from parsed, validated parts only (never the
    page's text): numbers for counters, the duration for #EXTINF, allowlisted
    attributes for KEY/MAP. None drops the line. Raises _Fail on anything else."""
    if tag in ("#EXTM3U", "#EXT-X-INDEPENDENT-SEGMENTS", "#EXT-X-DISCONTINUITY", "#EXT-X-ENDLIST"):
        return tag
    if tag in ("#EXT-X-VERSION", "#EXT-X-TARGETDURATION", "#EXT-X-MEDIA-SEQUENCE", "#EXT-X-DISCONTINUITY-SEQUENCE"):
        if not _NUM.match(value):
            raise _Fail(f"a malformed {tag}")
        return f"{tag}:{value}"
    if tag == "#EXT-X-PLAYLIST-TYPE":
        if value not in ("VOD", "EVENT"):
            raise _Fail("a malformed #EXT-X-PLAYLIST-TYPE")
        return f"{tag}:{value}"
    if tag == "#EXTINF":
        m = re.match(r"^(\d+(?:\.\d+)?)\s*(?:,|$)", value)
        if not m:
            raise _Fail("a malformed #EXTINF")
        return f"#EXTINF:{m.group(1)},"
    if tag == "#EXT-X-BYTERANGE":
        if not _RANGE.match(value):
            raise _Fail("a malformed #EXT-X-BYTERANGE")
        return f"{tag}:{value}"
    if tag in ("#EXT-X-PROGRAM-DATE-TIME", "#EXT-X-ALLOW-CACHE"):
        return None  # not needed to remux
    allowed = _KEY_ATTRS if tag == "#EXT-X-KEY" else _MAP_ATTRS
    parts = []
    for k, v in _attrs(value):
        if k not in allowed:
            raise _Fail(f"an HLS {tag} attribute Athena does not keep: {k[:30]}")
        if k == "URI":
            if not (v.startswith('"') and v.endswith('"')):
                raise _Fail(f"an unquoted URI in {tag}")
            v = '"' + local(v[1:-1], ".mp4" if tag == "#EXT-X-MAP" else ".key") + '"'
        elif k == "METHOD" and v not in ("NONE", "AES-128"):
            raise _Fail(f"an HLS key method Athena does not keep: {v[:20]}")
        elif k == "IV" and not re.match(r"^0[xX][0-9a-fA-F]{1,32}$", v):
            raise _Fail("a malformed IV")
        elif k == "BYTERANGE" and not re.match(r'^"\d+(?:@\d+)?"$', v):
            raise _Fail("a malformed MAP BYTERANGE")
        elif k in ("KEYFORMAT", "KEYFORMATVERSIONS") and not re.match(r'^"[A-Za-z0-9./-]{1,40}"$', v):
            raise _Fail(f"a malformed {k}")
        parts.append(f"{k}={v}")
    return f"{tag}:" + ",".join(parts)


def _attrs(text: str) -> list[tuple[str, str]]:
    """An HLS attribute list (KEY=VALUE, comma-separated, commas inside quotes
    kept), in order. Raises _Fail on anything malformed."""
    out, i, n = [], 0, len(text)
    while i < n:
        m = re.match(r"\s*([A-Za-z0-9-]+)=", text[i:])
        if not m:
            raise _Fail("a malformed HLS attribute list")
        key = m.group(1)
        i += m.end()
        if i < n and text[i] == '"':
            j = text.find('"', i + 1)
            if j == -1:
                raise _Fail("a malformed HLS attribute list")
            val, i = text[i:j + 1], j + 1
        else:
            j = text.find(",", i)
            j = n if j == -1 else j
            val, i = text[i:j], j
            # ffmpeg ends an unquoted value at whitespace; refuse anything it
            # could read differently (automated review, 12-04).
            if not re.match(r'^[^",\s=]*$', val):
                raise _Fail("a malformed HLS attribute value")
        out.append((key, val))
        if i < n:
            if text[i] != ",":
                raise _Fail("a malformed HLS attribute list")
            i += 1
    return out


def _clean_title(title) -> str:
    t = re.sub(r"[\[\]()<>`*_|\\]", " ", str(title or ""))
    return re.sub(r"\s+", " ", t).strip()[:120] or "video"


def _poster(video) -> str | None:
    p = video.get("poster")
    return p if isinstance(p, str) and _POSTER_OK.match(p) else None


def save_videos(vault, slug: str, body: str, videos: list, *, open_url=None, run=subprocess.run,
                ffmpeg: str | None | bool = True, max_bytes: int = MAX_BYTES,
                page_bytes: int = PAGE_BYTES, page_seconds: float = PAGE_SECONDS):
    """See the module docstring. `open_url`, `run` and `ffmpeg` (a path, None
    for "not installed", True to look it up) are seams for tests."""
    open_url = open_url or _default_open
    if ffmpeg is True:
        ffmpeg = shutil.which("ffmpeg")
    vault = Path(vault)
    asset_dir = vault / "raw" / "assets" / slug
    saved, notes = [], []
    page_left = page_bytes
    deadline = time.monotonic() + page_seconds
    attempted = 0
    for video in videos or []:
        if not isinstance(video, dict) or not isinstance(video.get("url"), str) or not video["url"]:
            continue
        url = video["url"]
        m = re.compile(r"^\[Video: [^\n]*\]\(" + re.escape(url) + r"\)[ \t]*$", re.M).search(body)
        if not m:
            continue  # arcus put no link line for it: nothing to anchor to
        above = body[:m.start()].rstrip("\n").rsplit("\n", 1)[-1]
        if above.startswith(_DONE_MARKERS):
            continue  # done on an earlier run
        title, poster = _clean_title(video.get("title")), _poster(video)
        kind = (video.get("kind") or "").lower()
        if kind == "embed":  # a player page, not a file: never downloaded
            if poster:
                body = body[:m.start()] + f"![Player: {title}]({poster})\n" + body[m.start():]
            continue
        embed, why = "", ""
        ext = kind if kind in _FILE_KINDS else "mp4"
        final = asset_dir / f"video-{hashlib.sha256(url.encode()).hexdigest()[:16]}.{ext}"
        if final.is_file():
            embed = f"![Video: {title}](../../assets/{slug}/{final.name})"  # kept by an earlier capture
        elif kind != "hls" and kind not in _FILE_KINDS:
            why = f"unknown video kind {kind!r}"
        elif attempted >= MAX_VIDEOS:
            why = f"more than {MAX_VIDEOS} videos on the page"
        elif page_left <= 0:
            why = "the page's video byte budget is used up"
        elif kind == "hls" and not ffmpeg:
            why = "ffmpeg is not installed (needed for a stream)"
        else:
            attempted += 1
            safe_write.makedirs(vault, asset_dir)
            # A new file with a random name: ffmpeg would write through a link planted at a fixed one.
            fd, part_name = tempfile.mkstemp(dir=asset_dir, prefix=".kb-video-", suffix=".part")
            os.close(fd)
            part = Path(part_name)
            fetch = _Fetcher(open_url, max_bytes, page_left, deadline)
            try:
                if kind == "hls":
                    with tempfile.TemporaryDirectory(prefix="athena-hls-") as td:
                        local = _hls(fetch, url, Path(td))
                        left = max(1.0, min(REMUX_TIMEOUT_S, deadline - time.monotonic()))
                        cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                               "-protocol_whitelist", "file,crypto", "-allowed_extensions", _FFMPEG_EXTS,
                               "-f", "hls", "-i", local.name, "-c", "copy", "-f", "mp4", str(part)]
                        try:
                            proc = run(cmd, capture_output=True, text=True, timeout=left, cwd=td)
                        except subprocess.TimeoutExpired as e:
                            raise _Fail("ffmpeg timed out") from e
                        except OSError as e:
                            raise _Fail(f"ffmpeg could not run: {e}") from e
                        if proc.returncode != 0 or not part.is_file() or part.stat().st_size == 0:
                            err = (proc.stderr or "").strip().splitlines()
                            raise _Fail(f"ffmpeg failed (exit {proc.returncode})"
                                        + (f": {err[-1][:160]}" if err else ""))
                        if part.stat().st_size > max_bytes:
                            raise _Fail("too large: over the size cap")
                else:
                    fetch.to_file(url, part)
                os.chmod(part, 0o644)  # mkstemp makes it private
                safe_write.rename(vault, part, final)
                page_left -= final.stat().st_size
                saved.append(final.relative_to(vault).as_posix())
                embed = f"![Video: {title}](../../assets/{slug}/{final.name})"
            except _Fail as e:
                why = str(e)
            except Exception as e:  # noqa: BLE001 — a video never fails the capture (review 2)
                why = f"{type(e).__name__}: {str(e)[:120]}"
            finally:
                part.unlink(missing_ok=True)  # vault-write-ok: only ever this run's temp
                if asset_dir.is_dir() and not any(asset_dir.iterdir()):
                    asset_dir.rmdir()  # vault-write-ok: empty, and checked when it was made
        if not embed and poster:
            embed = f"![Poster: {title}]({poster})"
        if why:
            notes.append(f"video ({url[:100]}): kept as a link, {why}")
        if embed:
            body = body[:m.start()] + embed + "\n" + body[m.start():]
    return body, saved, notes


_VIDEO_LINK = re.compile(r"^\[Video: [^\n]*\]\((https?://[^)\s]+)\)[ \t]*$", re.M)
_PLAYER_HOSTS = re.compile(r"^https?://(?:www\.|m\.)?(?:youtube\.com|youtu\.be|vimeo\.com|player\.vimeo\.com)/", re.I)


def unsaved_videos(kb) -> list[tuple[str, str]]:
    """lint #57: (raw rel path, video url) for every video a raw still holds only
    as a link. A local embed ("![Video: ...]") or a player marker
    ("![Player: ...]") above the link, or a known player host, means it is not
    a video to save."""
    kb = Path(kb)
    out = []
    for p in sorted((kb / "raw").rglob("*.md")):
        if "assets" in p.relative_to(kb).parts or p.name.startswith("_"):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in _VIDEO_LINK.finditer(text):
            url = m.group(1)
            above = text[:m.start()].rstrip("\n").rsplit("\n", 1)[-1]
            if above.startswith(("![Video: ", "![Player: ")) or _PLAYER_HOSTS.match(url):
                continue
            out.append((p.relative_to(kb).as_posix(), url))
    return out

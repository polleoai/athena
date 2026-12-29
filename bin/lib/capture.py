#!/usr/bin/env python3
"""kb-capture — fetch and save a source to the knowledge base (cross-platform).

This is the native Python port of tests/fixtures/kb-capture-legacy (Bash). It is the last
Bash piece on the URL-ingest path, and replacing it is what unblocks native
Windows ingest: no /bin/bash, no sed/jq/awk pipes, no POSIX-isms.

Behaviour is preserved byte-for-byte against tests/fixtures/kb-capture-legacy (the parity
oracle) on every DETERMINISTIC surface: URL sanitization, scheme validation +
`die` messages, canonicalization, type detection, slug generation, and the
exact stdout status lines (`Detected type:`, `Slug:`, `Checking URL...`,
`Saved:` ...). The network branches reuse the SAME shared Python helper modules
the Bash script shelled into (wiki_schema.py, arcus_html.py, arcus_video.py,
ingest-file, asset_download.py, github_readme_postprocess.py) — invoked via
subprocess with an ARG LIST (never a shell string) so they run identically on
macOS, Linux, and Windows.

External tools:
  * yt-dlp  -> [PYBIN, "-m", "yt_dlp", ...]   (module form; works under the
               provisioned interpreter on any OS)
  * gh      -> ["gh", ...]                     (binary by name; FileNotFoundError
               handled, mirroring the Bash `command -v gh` guards)
  * curl    -> ["curl", ...]                   (binary by name; FileNotFoundError
               handled — falls back like the Bash `|| echo ""` guards)

Usage:
    kb-capture <url>
    kb-capture <url> --desc "..." --keywords "k1,k2" --category "c1,c2"
    kb-capture            (interactive mode — prompts for each field)
"""
from __future__ import annotations

from vault_env import code_path, neutral_cwd  # code comes from the code root; the vault root is data only
import safe_write  # Security Rule 2: nothing is written outside the vault
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def _frozen() -> bool:
    """True under a Nuitka/PyInstaller binary (no on-disk .py, no python exe)."""
    return getattr(sys, "frozen", False) or "__compiled__" in globals()

# ── Roots & interpreter ──────────────────────────────────────────────────────
def _resolve_kb_root() -> str:
    """Vault root (the directory holding bin/ and CLAUDE.md).

    Frozen-safe, mirroring kb_dispatch.vault_root(): under a compiled binary
    __file__ points inside the bundle and is useless, so resolve via the
    KB_ROOT env contract, then walk up from CWD to the CLAUDE.md marker. In
    source mode this file lives at <root>/bin/lib/capture.py, so __file__ pins
    the root three levels up. Kept inline (not imported from kb_dispatch) so
    capture.py stays light — importing kb_dispatch would drag every cmd_*
    handler and the analytics/ML stack into the capture path (Phase-2 finding).
    """
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from vault_env import explicit_root
    explicit = explicit_root()  # a launcher's ATHENA_VAULT_ROOT wins, in any mode
    if explicit:
        return explicit
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        env = os.environ.get("KB_ROOT")
        if env and os.path.isdir(env):
            return str(Path(env).resolve())
        cwd = Path.cwd().resolve()
        for cand in (cwd, *cwd.parents):
            if (cand / "CLAUDE.md").is_file():
                return str(cand)
        return str(cwd)
    return str(Path(__file__).resolve().parent.parent.parent)


KB_ROOT = _resolve_kb_root()
LIB = code_path("bin", "lib")
if LIB not in sys.path:
    sys.path.insert(0, LIB)
from note_safety import md_text, unescape_md_text  # noqa: E402  (#248)

# Honor $ATHENA_PYTHON — the interpreter the kb dispatcher runs under — so this
# script's helper subprocesses and yt-dlp call use the SAME Python (critical
# when the system python3 is older than arcus's 3.11 floor). When unset,
# sys.executable IS that interpreter (the dispatcher exec'd us through it).
PYBIN = os.environ.get("ATHENA_PYTHON") or sys.executable

_TMPFILES: list[str] = []
_TMPDIRS: list[str] = []


def _cleanup() -> None:
    import shutil
    for f in _TMPFILES:
        try:
            os.unlink(f)  # vault-write-ok: temp files (_mktemp)
        except OSError:
            pass
    for d in _TMPDIRS:
        shutil.rmtree(d, ignore_errors=True)  # vault-write-ok: temp folders


def _mktemp() -> str:
    fd, path = tempfile.mkstemp()
    os.close(fd)
    _TMPFILES.append(path)
    return path


def _mktempdir() -> str:
    path = tempfile.mkdtemp()
    _TMPDIRS.append(path)
    return path


# ── Helpers ──────────────────────────────────────────────────────────────────
def die(msg: str) -> "None":
    print(f"error: {msg}", file=sys.stderr)
    _cleanup()
    sys.exit(1)


def slug(text: str) -> str:
    """Port of the Bash `slug()`:
        tr A-Z a-z | sed 's/[^a-z0-9]/-/g' | sed 's/--*/-/g' | sed 's/^-//;s/-$//'
    """
    s = text.lower()
    s = re.sub(r"[^a-z0-9]", "-", s)
    s = re.sub(r"-{2,}", "-", s)
    s = re.sub(r"^-+", "", s)
    s = re.sub(r"-+$", "", s)
    return s


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _run(cmd: list[str], **kw):
    """subprocess.run with cwd=KB_ROOT default; raises FileNotFoundError to
    callers that guard for missing external tools."""
    kw.setdefault("cwd", KB_ROOT)
    return subprocess.run(cmd, **kw)


# ── Bundled Python helpers: subprocess in source mode, in-process when frozen ─
# capture shells several bundled helpers as `[PYBIN, <helper>.py, ...]`. In a
# compiled binary PYBIN is the binary itself and the helper .py is not on disk,
# so those must run IN-PROCESS. _helper() returns a subprocess.CompletedProcess
# so every call site is identical across source and frozen builds. Only bundled
# .py helpers route here; real external programs (curl, gh, node, yt-dlp) always
# stay real subprocesses — they live on the user's PATH regardless of packaging.
def _load_ingest_file():
    """Import the URL-file ingest module (download → arcus_file → raw .md).

    The logic now lives in the importable bin/lib/ingest_url.py (bin/ingest-file
    is a thin shim over it), so it compiles into the source-free binary and this
    is a plain import — no on-disk .py needed at runtime.
    """
    import ingest_url
    return ingest_url


def _dispatch_helper_inprocess(args: list[str], *, capture_output: bool):
    """Run a bundled .py helper in-process, mimicking `[PYBIN, *args]`.

    The helper entry points read sys.argv, so we swap it for the call and
    restore it afterward; KB_ROOT is exported for helpers that read the env. A
    handler die()/sys.exit() raises SystemExit — translated to an exit code so
    the caller survives mid-capture. Returns a CompletedProcess.
    """
    script = args[0]
    rest = list(args[1:])
    name = os.path.basename(script)
    buf = io.StringIO()
    errbuf = io.StringIO()
    saved_argv = sys.argv
    saved_env = os.environ.get("KB_ROOT")
    code = 0
    try:
        sys.argv = [script, *rest]
        os.environ["KB_ROOT"] = KB_ROOT
        with contextlib.ExitStack() as stack:
            if capture_output:
                stack.enter_context(contextlib.redirect_stdout(buf))
                stack.enter_context(contextlib.redirect_stderr(errbuf))
            try:
                if name == "arcus_html.py":
                    import arcus_html
                    code = arcus_html._cli() or 0
                elif name == "wiki_schema.py":
                    import wiki_schema
                    code = wiki_schema._cli() or 0
                elif name == "asset_download.py":
                    import asset_download
                    code = asset_download.main() or 0
                elif name == "github_readme_postprocess.py":
                    import github_readme_postprocess
                    code = github_readme_postprocess.main() or 0
                elif name == "ingest-file":
                    code = _load_ingest_file().main() or 0
                elif name == "kb" and rest[:1] == ["capture-deep"]:
                    import cmd_capture_deep
                    code = cmd_capture_deep.handle(rest[1:], KB_ROOT) or 0
                else:
                    raise RuntimeError(
                        f"no in-process handler for bundled helper: {name} {rest}")
            except SystemExit as exc:
                c = exc.code
                code = c if isinstance(c, int) else (0 if c is None else 1)
    finally:
        sys.argv = saved_argv
        if saved_env is None:
            os.environ.pop("KB_ROOT", None)
        else:
            os.environ["KB_ROOT"] = saved_env
    return subprocess.CompletedProcess(
        args=[PYBIN, *args],
        returncode=code,
        stdout=(buf.getvalue() if capture_output else None),
        stderr=(errbuf.getvalue() if capture_output else None),
    )


def _helper(args: list[str], *, capture_output: bool = False, text: bool = True, **kw):
    """Invoke a bundled Python helper.

    Source/dev: subprocess `[PYBIN, *args]` (via _run, cwd=KB_ROOT) — unchanged,
    so the Bash parity oracle and helper subprocess boundaries are preserved.
    Frozen binary: dispatch in-process, returning a CompletedProcess so the call
    site is identical. env/cwd/timeout kwargs apply to the subprocess form only.
    """
    if not _frozen():
        return _run([PYBIN, *args], capture_output=capture_output, text=text, **kw)
    return _dispatch_helper_inprocess(args, capture_output=capture_output)


# ── arcus fallbacks: never silent (2026-11-22) ───────────────────────────────
# With no Playwright Chromium on the Max (about 2026-10 to 11-22) every arcus
# browser capture failed and capture quietly used oembed text, a title-only
# placeholder, the abstract or inline yt-dlp; the raw looked like any other.
# A fallback is allowed, but it prints one WARN line with arcus's reason, and
# the raw carries `extracted_via_fallback:` (lint lists those).
_ADAPTER_LINE = re.compile(r"^\s*(?:arcus_html|arcus_video|arcus_file|ingest-file): (.+)$")


def _arcus_reason(proc) -> str:
    """Why an arcus helper gave nothing usable: the adapter's own error line
    (`<adapter>: <error>` on stderr, carrying arcus's reason), else its exit
    code or how little it returned."""
    from arcus_errors import one_line
    for ln in reversed((getattr(proc, "stderr", "") or "").splitlines()):
        m = _ADAPTER_LINE.match(ln)
        if m:
            return one_line(m.group(1))
    if getattr(proc, "returncode", 0):
        return f"arcus helper exited {proc.returncode} with no reason"
    return f"arcus returned {len((getattr(proc, 'stdout', '') or '').strip())} chars"


def _note_fallback(state: dict, using: str, reason: str) -> None:
    """Record a fallback for the raw's frontmatter and print its one WARN line."""
    from arcus_errors import one_line
    reason = one_line(reason) or "no reason given"
    state.setdefault("fallbacks", []).append(f"{using}: {reason}")
    print(f"  WARN: arcus failed ({reason}); using {using} instead")


def _fallback_extras(state: dict) -> list[str]:
    """The `extracted_via_fallback=` extra for a raw writer, if any."""
    fb = state.get("fallbacks") or []
    return [f"extracted_via_fallback={'; '.join(fb)}"] if fb else []


def _curl(args: list[str], timeout_extra: int = 30) -> str:
    """Run curl, returning stdout (text) or '' on any failure / missing curl —
    mirroring the Bash `curl ... 2>/dev/null || echo ""` pattern.

    A URL argument goes through url_safety.curl_hops (#243): curl's own DNS
    and -L are replaced by a checked, pinned hop loop, so neither a redirect
    nor a name that resolves to a private address reaches the local network.
    """
    def run(cmd):
        return _run(cmd, capture_output=True, text=True,
                    errors="replace", timeout=timeout_extra)
    try:
        if any(a.startswith(("http://", "https://")) for a in args):
            from url_safety import curl_hops
            return curl_hops(args, run)
        return run(["curl", *args]).stdout
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return ""


def _have(tool: str) -> bool:
    import shutil
    return shutil.which(tool) is not None


# ── Type detection (port of detect_type) ─────────────────────────────────────
def detect_type(url: str) -> str:
    bare = url.split("?", 1)[0]
    # Host/path-pattern routes (operate on the full URL, query included).
    if re.search(r"github\.com/[^/]+/", url) or "gist.github.com/" in url:
        return "repo"
    if (re.search(r"youtube\.com/watch", url) or "youtu.be/" in url
            or "youtube.com/shorts/" in url or "youtube.com/playlist" in url):
        return "video"
    if re.search(r"x\.com/[^/]+/status/", url) or re.search(r"twitter\.com/[^/]+/status/", url):
        return "webpage"
    if "arxiv.org/abs/" in url:
        return "paper"
    if "drive.google.com/file/d/" in url:
        return "paper"
    # File-type suffixes — matched on the query-stripped form.
    if bare.endswith(".pdf"):
        return "paper"
    if bare.endswith(".docx") or bare.endswith(".doc"):
        return "doc"
    if bare.endswith(".xlsx") or bare.endswith(".xls"):
        return "spreadsheet"
    if bare.endswith(".pptx") or bare.endswith(".ppt"):
        return "slides"
    if bare.endswith(".epub"):
        return "book"
    return "webpage"


def github_parts(url: str) -> str:
    """Port of github_parts: strip scheme+host, take first two path segments."""
    rest = re.sub(r"^https?://github\.com/", "", url)
    segs = rest.split("/")
    parts = "/".join(segs[:2])
    return parts.rstrip("/")


def url_to_slug(url: str, type_: str) -> str:
    if type_ == "repo":
        parts = github_parts(url)
        return parts.replace("/", "--", 1)
    if type_ == "video":
        if "youtube.com/playlist" in url and "list=" in url:
            m = re.search(r"[?&]list=([^&]+)", url)
            list_id = m.group(1) if m else ""
            return f"playlist-{list_id}"
        vid_id = url
        m = re.search(r"[?&]v=([^&]+)", vid_id)
        if m:
            vid_id = m.group(1)
        m = re.search(r"youtu\.be/([^?]+)", vid_id)
        if m:
            vid_id = m.group(1)
        m = re.search(r"youtube\.com/shorts/([^?]+)", vid_id)
        if m:
            vid_id = m.group(1)
        return f"video-{vid_id}"
    if type_ == "paper":
        if "arxiv.org/abs/" in url:
            paper_id = re.sub(r".*arxiv\.org/abs/", "", url).rstrip("/")
            paper_id = paper_id.replace("/", "-")
            return f"arxiv-{paper_id}"
        if "drive.google.com/file/d/" in url:
            m = re.search(r".*drive\.google\.com/file/d/([^/]+)/.*", url)
            file_id = (m.group(1) if m else "")[:16]
            return f"drive-{file_id}"
        bare = url.split("?", 1)[0]
        base = os.path.basename(bare)
        if base.endswith(".pdf"):
            base = base[: -len(".pdf")]
        return slug(base)
    if type_ in ("doc", "spreadsheet", "slides", "book"):
        bare = url.split("?", 1)[0]
        base = os.path.basename(bare)
        stem = base.rsplit(".", 1)[0] if "." in base else base
        return slug(stem)
    # webpage
    path = re.sub(r"^https?://", "", url).rstrip("/")[:120]
    return slug(path)


def write_user_suggestions(out: list[str], desc: str, keywords: str, category: str) -> None:
    if desc or keywords or category:
        out.append("")
        out.append("## User Suggestions")
        out.append("")
        out.append("<!-- These are user-provided hints. The ingest workflow will independently")
        out.append("     analyze the content and reconcile — do not blindly trust these. -->")
        out.append("")
        if desc:
            out.append(f"- **Description:** {md_text(desc)}")
        if keywords:
            out.append(f"- **Keywords:** {md_text(keywords)}")
        if category:
            out.append(f"- **Category:** {md_text(category)}")


# ── Argument parsing (port of the Bash while-loop) ───────────────────────────
HELP_TEXT = (
    'Usage: capture <url> [--desc "..."] [--keywords "k1,k2"] [--category "c1,c2"]\n'
    "\n"
    "Options:\n"
    "  --desc, -d       Brief description (suggestion for ingest)\n"
    "  --keywords, -k   Comma-separated keywords (suggestion for ingest)\n"
    "  --category, -c   Comma-separated categories (suggestion for ingest)\n"
    "  --help, -h       Show this help\n"
    "\n"
    "Run without arguments for interactive mode.\n"
    "\n"
    "User-provided metadata is saved as suggestions. The ingest workflow\n"
    "independently analyzes the fetched content and reconciles."
)


def parse_args(argv: list[str]):
    url = ""
    desc = ""
    keywords = ""
    category = ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--desc", "--description", "-d"):
            if i + 1 >= len(argv):
                die(f"missing value for {a}")
            desc = argv[i + 1]
            i += 2
        elif a in ("--keywords", "--tags", "-k"):
            if i + 1 >= len(argv):
                die(f"missing value for {a}")
            keywords = argv[i + 1]
            i += 2
        elif a in ("--category", "--cat", "-c"):
            if i + 1 >= len(argv):
                die(f"missing value for {a}")
            category = argv[i + 1]
            i += 2
        elif a in ("--help", "-h"):
            print(HELP_TEXT)
            _cleanup()
            sys.exit(0)
        elif a.startswith("-"):
            die(f"unknown option: {a}")
        else:
            if not url:
                url = a
            else:
                die(f"unexpected argument: {a}")
            i += 1
    return url, desc, keywords, category


def sanitize_url(u: str) -> str:
    """Port of the embedded python URL-sanitizer heredoc."""
    u = u.strip()
    m = re.match(r"^\[(https?://[^\]]+)\]\((https?://[^)]+)\)", u)
    if m:
        u = m.group(2)
    u = re.sub(r"^[\[\(\{`'\"<]+|[\]\)\}`'\">]+$", "", u)
    u = re.sub(r"[\*_.,;!?…]+$", "", u)
    return u


def canonicalize_url(u: str) -> str:
    from url_canonical import canonicalize
    return canonicalize(u).url


def navigable_url(u: str) -> str:
    from url_canonical import resolvable_url
    return resolvable_url(u)


# ── Config-driven raw directories ────────────────────────────────────────────
def raw_dirs() -> dict[str, str]:
    """Mirror athena_raw_dir(): base dir + artifacts_subdir, from the merged
    config. Reuses bin/lib/config.py (the canonical loader)."""
    import config as _config
    out = {}
    for cat in ("papers", "repos", "webpages", "videos", "images"):
        out[cat] = os.path.join(KB_ROOT, _config.raw_dir(cat))
    return out


# ── Collision guard (port of resolve_raw_path) ───────────────────────────────
def _existing_by_source(raw_file: str, url: str, source_type: str) -> str:
    """`raw_file`, or the existing raw that already records this source.

    A changed slug scheme (arxiv-2312.00752 in May, arxiv-2312-00752 in
    October) hid the existing raw from a filename-only check, and a second
    one was written; 5 arXiv papers had twins that way (2026-11-22).
    raw_writer routes the write itself too; this makes the early
    "already exists" branches see it."""
    if os.path.isfile(raw_file):
        return raw_file
    try:
        from raw_writer import existing_raw_for
        found = existing_raw_for(KB_ROOT, source_type, url)
    except Exception:  # noqa: BLE001 — the lookup is a guard, not a gate
        return raw_file
    if found is not None:
        print(f"  Already captured as {_relpath(str(found))} (same source)")
        return str(found)
    return raw_file


def _replaces_rebuild(raw_file: str) -> bool:
    """True when the raw at `raw_file` is a lint rebuild of its wiki page
    (raw_rebuilds), which a capture of the source replaces (athena-26):
    the handlers go on past "already exists" for it, and raw_writer
    snapshots it to .kb-trash before writing over it."""
    if not os.path.isfile(raw_file):
        return False
    from raw_rebuilds import is_rebuild
    if is_rebuild(raw_file):
        print(f"  {_relpath(raw_file)} is a lint rebuild of its wiki page, not the source: capturing it")
        return True
    return False


def resolve_raw_path(raw_file: str, url: str) -> str:
    if not os.path.isfile(raw_file):
        return raw_file
    existing_url = ""
    try:
        with open(raw_file, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = re.search(r"https?://[^\s]+", line)
                if m:
                    existing_url = m.group(0)
                    break
    except OSError:
        pass
    if existing_url and existing_url == url:
        return raw_file  # same URL — caller handles "already exists"
    d = os.path.dirname(raw_file)
    base = os.path.basename(raw_file)
    if "." in base:
        stem, ext = base.rsplit(".", 1)
    else:
        stem, ext = base, ""
    n = 2
    while n < 100:
        candidate = os.path.join(d, f"{stem}-{n}.{ext}" if ext else f"{stem}-{n}")
        if not os.path.isfile(candidate):
            print(f"  ⚠ Slug collision: {stem}.{ext} is taken by a different URL;",
                  file=sys.stderr)
            print(f"    using {stem}-{n}.{ext} instead.", file=sys.stderr)
            return candidate
        n += 1
    return raw_file


# ── wiki_schema writer wrapper ───────────────────────────────────────────────
def wiki_schema_write(*, source_type: str, url: str, title: str,
                      body: str, extras: list[str], slug_arg: str | None = None) -> str:
    body_tmp = _mktemp()
    with open(body_tmp, "w", encoding="utf-8") as fh:  # vault-write-ok: a temp file (_mktemp)
        fh.write(body)
    cmd = [code_path("bin", "lib", "wiki_schema.py"), "write",
           "--vault", KB_ROOT, "--source-type", source_type,
           "--url", url, "--title=" + title]  # in one: a title can begin with "-"
    if slug_arg:
        cmd += ["--slug", slug_arg]
    for e in extras:
        cmd += ["--extra", e]
    cmd += ["--input", body_tmp]
    proc = _helper(cmd, capture_output=True, text=True, errors="replace")
    out = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0:
        die(f"wiki_schema writer failed: {out}")
    return out


# ── Tweet / social resolution ────────────────────────────────────────────────
# A tweet whose only payload is a t.co pointing to ANOTHER tweet's status URL
# (the Atai→Saboo case) used to be dropped by resolve_tweet's blanket "skip any
# x.com link" branch. These helpers carve out that one case so the destination
# tweet is SURFACED (discover-and-surface), not discarded.
_STATUS_URL_RE = re.compile(
    r"^https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)",
    re.IGNORECASE,
)


def _norm_status_url(u: str) -> str:
    """Canonical form `https://x.com/<handle>/status/<id>` (twitter→x, query
    stripped) so two spellings of the same tweet compare equal."""
    m = _STATUS_URL_RE.match(u)
    return f"https://x.com/{m.group(1)}/status/{m.group(2)}" if m else u


def _is_other_status_url(resolved: str, clean_tweet: str) -> bool:
    """True iff `resolved` is a tweet status URL for a DIFFERENT tweet than the
    one being captured. `i` is a reserved x.com path, never a handle."""
    m = _STATUS_URL_RE.match(resolved)
    if not m or m.group(1).lower() == "i":
        return False
    return _norm_status_url(resolved) != _norm_status_url(clean_tweet)


def _queue_destination_tweet(dest_url: str, source_url: str) -> None:
    """Surface a discovered destination tweet to inbox/url-new.txt via the
    shared canonical-source queue (idempotent; dedups against url-new.txt and
    url-resolved.tsv). Never let discovery block the capture."""
    try:
        from canonical_source import queue_canonical_urls  # type: ignore
        queue_canonical_urls(KB_ROOT, source_url, [dest_url])
    except Exception:
        pass


def resolve_tweet(url: str, original_url: str, state: dict) -> str:
    print("Resolving tweet...")
    clean_tweet = re.sub(r"[?&]s=.*", "", url)
    clean_tweet = re.sub(r"[?&]t=.*", "", clean_tweet)
    state["clean_tweet"] = clean_tweet
    oembed = _curl(["-s", "--max-time", "8",
                    f"https://publish.twitter.com/oembed?url={clean_tweet}"])
    tweet_html = ""
    if oembed:
        oembed = oembed.replace("\\n", " ")
        try:
            tweet_html = (json.loads(oembed).get("html") or "")
        except (ValueError, TypeError):
            tweet_html = ""

    discovered_dests: list[str] = []
    for tco in re.findall(r"https://t\.co/[a-zA-Z0-9]+", tweet_html):
        head = _curl(["-sI", "--max-time", "5", tco])
        resolved = ""
        for line in head.splitlines():
            if line.lower().startswith("location:"):
                resolved = re.sub(r"^[Ll]ocation: *", "", line).strip("\r\n").strip()
                break
        if not resolved:
            continue
        if "x.com/i/article/" in resolved:
            pass  # real content — don't skip
        elif _is_other_status_url(resolved, clean_tweet):
            # t.co points to a DIFFERENT tweet — surface it (discover-and-
            # surface) and keep capturing THIS tweet's own content. (C1)
            norm = _norm_status_url(resolved)
            if norm not in discovered_dests:
                discovered_dests.append(norm)
                _queue_destination_tweet(norm, clean_tweet)
                print(f"  Discovered destination tweet → queued: {norm}")
            continue
        elif (re.search(r"twitter\.com/", resolved) or re.search(r"x\.com/", resolved)
              or "twimg.com/" in resolved):
            continue
        else:
            if not re.match(r"^https?://", resolved):
                print(f"  Skipping resolved URL (unsafe scheme): {resolved}")
                continue
            print(f"  Resolved to: {resolved}")
            state["discovered_via"] = url
            return resolved

    # No external link found.
    print("  No external link found — capturing tweet content")
    tweet_text = re.sub(r"<[^<>]*>", "", tweet_html)
    tweet_text = re.sub(r"&mdash;.*", "", tweet_text)
    tweet_text = (tweet_text.replace("&amp;", "&").replace("&lt;", "<")
                  .replace("&gt;", ">"))
    tweet_text = re.sub(r" +", " ", tweet_text)[:2000]

    # Prefer the public syndication CDN (gh-free, no Playwright): full
    # note_tweet text + media for regular tweets, and the real title / preview
    # / cover for long-form X Articles (whose visible body is just a t.co
    # pointer). Same stdlib helper the Obsidian plugin uses, so plugin + CLI
    # tweet captures stay consistent. Falls back to arcus (Playwright) and then
    # the oembed text below if syndication is unavailable.
    syn_body = ""
    syn_incomplete = False
    try:
        import fetch_tweet as _ft
        _parsed = _ft.parse_status_url(clean_tweet)
        if _parsed:
            _data = _ft.fetch_tweet_json(_parsed[1])
            if _data:
                if resolve_x_article(_data):
                    _cleanup()
                    sys.exit(0)   # deep-capture wrote the full-article raw
                syn_body = _ft.build_body(clean_tweet, _data)
                syn_incomplete = _ft.long_text_missing(_data)
                _art_title = _ft.article_title(_data)
                if _art_title and not state.get("desc"):
                    state["desc"] = _art_title
    except Exception:  # noqa: BLE001 — any failure falls back to arcus/oembed
        syn_body = ""

    # >= 80 chars: reject a near-empty/error-shaped syndication body (frontmatter
    # + a stub line clears ~80) and fall through to arcus/oembed for those.
    if syn_body and len(syn_body) >= 80 and not syn_incomplete:
        tweet_text = syn_body
        print(f"  Captured {len(tweet_text)} chars via syndication CDN")
    elif syn_body and syn_incomplete:
        # A long post whose full text syndication no longer serves: its body
        # is only the ~280-char preview. Try arcus (a rendered page) for the
        # full text; keep the marked-incomplete preview if that fails or
        # returns something that isn't this post.
        print("  Syndication served only the preview of a long post — trying arcus for the full text...")
        proc = _helper([code_path("bin", "lib", "arcus_html.py"),
                        "--vault", KB_ROOT, "--url", clean_tweet, "--print-body"],
                       capture_output=True, text=True, errors="replace")
        pw_text = proc.stdout if proc.returncode == 0 else ""
        if _ft.fuller_capture(pw_text, _data):
            tweet_text = pw_text
            print(f"  Captured {len(tweet_text)} chars via arcus (full long post)")
        else:
            tweet_text = syn_body
            state["capture_incomplete"] = _ft.INCOMPLETE_REASON
            reason = (_arcus_reason(proc) if not pw_text
                      else "arcus text was not a fuller copy of this post")
            _note_fallback(state, "only the opening of this long post (marked capture_incomplete; "
                           "paste the full text with `kb add` to replace it)", reason)
    else:
        # ALWAYS prefer arcus for X tweets (oembed truncates). arcus_html
        # --print-body emits the body on stdout and `IMG: <url>` lines on
        # stderr; _helper captures both (subprocess in source mode, in-process
        # when frozen), so the image count reads from proc.stderr in both.
        print("  Fetching tweet via arcus (text + images + paragraph breaks)...")
        proc = _helper([code_path("bin", "lib", "arcus_html.py"),
                        "--vault", KB_ROOT, "--url", clean_tweet, "--print-body"],
                       capture_output=True, text=True, errors="replace")
        pw_text = proc.stdout if proc.returncode == 0 else ""
        truncated = ("…" in tweet_text or "pic.twitter.com" in tweet_text
                     or "x.com/i/article" in tweet_text or len(tweet_text) < 200)
        if pw_text:
            tweet_text = pw_text
            img_count = sum(1 for ln in (proc.stderr or "").splitlines()
                            if ln.startswith("IMG: "))
            print(f"  Captured {len(tweet_text)} chars + {img_count} images")
        else:
            _note_fallback(state, "the oembed text" + (" (truncated)" if truncated else ""),
                           _arcus_reason(proc))
    # Record discovered destination tweet(s) in the pointer's own raw body so
    # extract_canonical_urls + the lint cross-link check can establish the
    # bidirectional reference once the destination is ingested. (C1)
    if discovered_dests:
        tweet_text = (tweet_text.rstrip() + "\n\n## Links Found\n\n"
                      + "\n".join(f"- {u}" for u in discovered_dests) + "\n")
    state["tweet_text"] = tweet_text
    return url


def _og_extract(raw_html: str, prop: str, dotall: bool) -> str:
    from note_safety import unescape
    flags = re.DOTALL if dotall else 0
    m = re.search(rf'{prop}.*?content="(.*?)"', raw_html, flags)
    if m:
        return unescape(m.group(1))
    return ""


def _should_deep_capture_article(data: dict, marker_exists: bool, env: dict) -> bool:
    """Pure: auto-promote an X Article to capture-deep only when it IS an
    article, a Playwright X session marker exists, and the user hasn't disabled
    it via ATHENA_X_DEEPCAPTURE=0."""
    import fetch_tweet as _ft
    if not _ft.is_x_article(data):
        return False
    if not marker_exists:
        return False
    if env.get("ATHENA_X_DEEPCAPTURE", "1") == "0":
        return False
    return True


def ingest_deep_clip(proc) -> bool:
    """Process the clip a successful `kb capture-deep` just wrote, now: its path
    is the last line of its stdout. Writes the raw (process_clip), moves the
    clip to clippings/.processed so autoingest can't take it again, and prints
    `Saved: <raw>` so kb add builds the page and the plugin's chat kb add reads
    it. A path outside clippings/ is not processed; a clip that can't be
    processed stays where it is for autoingest. Returns True iff a raw was
    written."""
    import process_clip as _pc
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return False
    clip = os.path.realpath(lines[-1])
    clip_dir = os.path.realpath(_deep_clip_dir())
    if (os.path.dirname(clip) != clip_dir or not clip.endswith(".md")
            or not os.path.isfile(clip)):
        return False
    try:
        raw = _pc.process_clip(clip, KB_ROOT)
    except _pc.ProcessClipError as exc:
        # Hand it to autoingest (clippings/), and say so on a line of its own:
        # the plugin then doesn't save the preview as a second page.
        inbox = os.path.join(KB_ROOT, "clippings")
        safe_write.makedirs(KB_ROOT, inbox)
        handed = os.path.join(inbox, os.path.basename(clip))
        try:
            safe_write.rename(KB_ROOT, clip, handed)
        except OSError:
            return False
        print(f"  the deep clip could not be processed now ({exc})")
        print(f"Deep clip pending autoingest: {_relpath(handed)}", flush=True)
        return False
    done = os.path.join(clip_dir, ".processed")
    safe_write.makedirs(KB_ROOT, done)
    try:
        safe_write.rename(KB_ROOT, clip, os.path.join(done, os.path.basename(clip)))
    except OSError:
        pass
    print(f"Saved: {_relpath(str(raw))}", flush=True)
    return True


def _deep_clip_dir() -> str:
    """kb add's own deep clips: a folder launchd autoingest and the plugin's
    clip watcher don't watch (they watch clippings/), so only kb add takes them."""
    return os.path.join(KB_ROOT, ".athena", "deep-clips")


def _capture_deep(target: str):
    """Run `kb capture-deep <target>` into _deep_clip_dir(), reading only its
    stdout (the clip's path). Its stderr (progress, login help) streams, which
    also keeps the plugin's idle timer alive."""
    safe_write.makedirs(KB_ROOT, _deep_clip_dir())
    env = dict(os.environ, KB_ROOT=KB_ROOT, ATHENA_DEEP_CLIP_DIR=_deep_clip_dir())
    sys.stdout.flush()
    # The compiled kb runs it in-process and reads stdout through capture_output.
    out = {"capture_output": True} if _frozen() else {"stdout": subprocess.PIPE}
    proc = _helper([code_path("bin", "kb"), "capture-deep", target],
                   cwd=KB_ROOT, env=env, **out)
    if _frozen() and proc.stderr:
        sys.stderr.write(proc.stderr)
    return proc


def resolve_x_article(data: dict) -> bool:
    """If `data` is an X Article and an X session is present, render the full
    article via capture-deep. Returns True iff the deep-capture succeeded (the
    caller should then exit kb-capture — the deep raw is authoritative)."""
    import fetch_tweet as _ft
    marker = os.path.join(os.path.expanduser("~"), ".athena",
                          "playwright-userdata", ".athena-x-auth-confirmed")
    if not _should_deep_capture_article(data, os.path.isfile(marker), os.environ):
        return False
    art_url = _ft.article_url(data)
    if not art_url:
        return False
    print(f"  X Article detected — auto-promoting to capture-deep: {art_url}")
    proc = _capture_deep(art_url)
    if proc.returncode == 0:
        print("  capture-deep succeeded — full article captured")
        ingest_deep_clip(proc)
        return True
    print("  capture-deep failed — keeping syndication preview")
    return False


def resolve_linkedin(url: str, state: dict, nav_url: str = ""):
    """LinkedIn posts: auto-promote to capture-deep if a Playwright session is
    present, else extract og:description. Returns (maybe-new-url, should_exit).

    `url` is the canonical dedup/slug identity; `nav_url` (defaults to `url`) is
    the URL to actually FETCH. They differ for LinkedIn: canonicalize() collapses
    /posts/<author>_<slug>-{share,activity,ugcPost}-<id> to a synthetic
    /posts/ugcpost-<id> key, which LinkedIn does NOT serve for share/activity
    URNs ("Invalid post link"). Fetch the original URL the user's browser
    resolved; keep the canonical for identity. Mirrors
    process_clip._capture_deep_best and the provos.org www-variant fix."""
    nav = nav_url or url
    auth_marker = os.path.join(os.path.expanduser("~"), ".athena",
                               "playwright-userdata", ".athena-auth-confirmed")
    if (os.path.isfile(auth_marker)
            and not os.environ.get("ATHENA_DISABLE_PLAYWRIGHT_PROMOTE")):
        print("  Auto-promoting LinkedIn URL to capture-deep (Playwright session present)...")
        proc = _capture_deep(nav)
        if proc.returncode == 0:
            if not ingest_deep_clip(proc):
                print("  capture-deep succeeded — exiting kb-capture (autoingest handles the clip)")
            return url, True
        print("  capture-deep failed — falling back to curl-based fetch")
    print("Resolving LinkedIn post...")

    ua = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    li_raw = _curl(["-sL", "-A", ua, nav])
    if not li_raw:
        print("  Could not reach LinkedIn")
        return url, False

    li_text = _og_extract(li_raw, "og:description", dotall=True)
    li_title = _og_extract(li_raw, "og:title", dotall=False)

    if li_text and len(li_text) > 50:
        print(f"  Extracted post content ({len(li_text)} chars)")
        found_url = ""
        m = re.search(r"https?://github\.com/[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", li_text)
        if m:
            found_url = m.group(0)
        if not found_url:
            m = re.search(r"https?://arxiv\.org/abs/[0-9.]+", li_text)
            if m:
                found_url = m.group(0)
        if not found_url:
            m = re.search(r"https?://(www\.)?youtube\.com/watch\?v=[a-zA-Z0-9_-]+", li_text)
            if m:
                found_url = m.group(0)
        if found_url:
            print(f"  Found external link: {found_url}")
            state["discovered_via"] = url
            return found_url, False
        # No direct link — capture the post itself. (The Bash paper-discovery
        # branch via DuckDuckGo is best-effort and additive; the post is always
        # captured. We preserve the always-capture outcome.)
        print("  Capturing LinkedIn post content")
        state["tweet_text"] = li_text
        if li_title and not state.get("desc"):
            state["desc"] = li_title
        return url, False

    # og:description empty — try arcus (Playwright).
    print("  og:description empty — trying arcus (Playwright)...")
    proc = _helper([code_path("bin", "lib", "arcus_html.py"),
                    "--vault", KB_ROOT, "--url", nav, "--print-body"],
                   capture_output=True, text=True, errors="replace")
    li_pw = proc.stdout if proc.returncode == 0 else ""
    if li_pw and len(li_pw) > 100:
        print(f"  arcus captured {len(li_pw)} chars")
        state["tweet_text"] = li_pw
        if li_title and not state.get("desc"):
            state["desc"] = li_title
    else:
        _note_fallback(state, "the generic page capture (private post or login required? "
                       "Web Clipper can capture it from your browser)", _arcus_reason(proc))
    return url, False


def resolve_reddit(url: str, state: dict) -> str:
    print("Resolving Reddit post...")
    ua = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    rd_raw = _curl(["-sL", "-A", ua, url])
    rd_text = _og_extract(rd_raw, "og:description", dotall=True) if rd_raw else ""
    rd_title = _og_extract(rd_raw, "og:title", dotall=False) if rd_raw else ""

    if rd_text and len(rd_text) > 30:
        print(f"  Extracted post content ({len(rd_text)} chars)")
        found_url = ""
        m = re.search(r"https?://github\.com/[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", rd_text)
        if m:
            found_url = m.group(0)
        if not found_url and rd_raw:
            m = re.search(r"https?://github\.com/[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", rd_raw)
            if m:
                found_url = m.group(0)
        if found_url:
            print(f"  Found GitHub link: {found_url}")
            state["discovered_via"] = url
            return found_url
        print("  Capturing Reddit post content")
        state["tweet_text"] = rd_text
        if rd_title and not state.get("desc"):
            state["desc"] = rd_title
    else:
        print("  Could not extract content (Reddit CAPTCHA or private)")
        print("  Tip: Use Web Clipper to capture this post from your browser")
        m = re.search(r".*/comments/[^/]*/", url)
        reddit_title = ""
        if m:
            rest = url[m.end():]
            reddit_title = rest.split("/", 1)[0].replace("_", " ")
        if reddit_title:
            if not state.get("desc"):
                state["desc"] = reddit_title
            state["tweet_text"] = (f"Reddit post: {reddit_title}. Full content not "
                                   "captured — Reddit blocks automated access.")
    return url


# ── Title helpers ────────────────────────────────────────────────────────────
def _curl_title(url: str) -> str:
    html = _curl(["-sL", "--max-time", "10", url])
    m = re.search(r"<title[^<>]*>([^<]+)</title>", html, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return ""


def _humanize_url_title(url: str) -> str:
    t = re.sub(r"^https?://", "", url)
    t = re.sub(r"^www\.", "", t)
    t = t.rstrip("/")
    t = re.sub(r"[/?#&=]+", " ", t)
    t = re.sub(r"[._-]+", " ", t)
    parts = t.split()
    parts = [p[:1].upper() + p[1:] for p in parts]
    return " ".join(parts)[:200]


# ── Health check ─────────────────────────────────────────────────────────────
def health_check(url: str, type_: str) -> None:
    if (re.search(r"x\.com/", url) or re.search(r"twitter\.com/", url)
            or "linkedin.com/" in url or "lnkd.in/" in url):
        print("Skipping health check (social media URL)")
        return
    if "drive.google.com/" in url:
        print("Skipping health check (Drive view URL — download handled by ingest-file)")
        return
    print("Checking URL...")
    head_out = _curl(["-sI", "--max-time", "10", "-L", url])
    http_status = "000"
    content_type = ""
    for line in head_out.splitlines():
        low = line.lower()
        parts = line.split()
        if parts and parts[0].lower().startswith("http") and len(parts) >= 2:
            http_status = parts[1]
        elif low.startswith("content-type:"):
            ct = line.split(":", 1)[1].strip()
            ct = ct.split(";", 1)[0].strip().lower()
            ct = re.sub(r"\s", "", ct)
            if content_type == "":
                content_type = ct
    http_status = http_status or "000"

    if http_status == "000":
        die(f"dead link — connection failed (timeout or DNS error): {url}")
    if re.match(r"^[45][0-9][0-9]$", http_status):
        die(f"dead link — HTTP {http_status}: {url}")
    if not re.match(r"^[123][0-9][0-9]$", http_status):
        die(f"dead link — unexpected HTTP status {http_status}: {url}")

    if type_ == "webpage" and content_type:
        if (content_type.startswith("text/")
                or content_type.startswith("application/xhtml")
                or content_type in ("application/xml", "application/json")
                or content_type.startswith("application/rss")
                or content_type.startswith("application/atom")):
            pass
        elif content_type.startswith("image/"):
            die(f"binary URL (image, {content_type}): {url} — Athena doesn't ingest "
                "standalone images. If you want the page that hosts this image, "
                "capture that URL instead.")
        elif content_type == "application/pdf":
            die(f"binary URL (PDF, {content_type}): {url} — re-run with the canonical "
                "paper URL (e.g. arxiv.org/abs/<id>) so it routes through the paper "
                "handler. Direct PDF URLs go through ingest-file separately.")
        elif content_type in ("application/octet-stream", "application/zip",
                              "application/x-tar", "application/x-gzip"):
            die(f"binary URL ({content_type}): {url} — not a webpage. Use ingest-file "
                "for direct downloads of files.")
        else:
            print(f"  warning: unrecognized Content-Type '{content_type}' — "
                  "attempting webpage capture anyway", file=sys.stderr)


# ── Per-type handlers ────────────────────────────────────────────────────────
def handle_webpage(url, slug_, date, dirs, state) -> tuple[str, str]:
    raw_file = os.path.join(dirs["webpages"], f"{slug_}.md")
    raw_file = resolve_raw_path(raw_file, url)
    raw_file = _existing_by_source(raw_file, url, "webpage")
    if os.path.isfile(raw_file) and not _replaces_rebuild(raw_file):
        die(f"already exists: {raw_file}")

    print("Fetching content...")
    content_tmp = _mktemp()
    title = ""
    content_ok = False

    tweet_text = state.get("tweet_text", "")
    if tweet_text:
        with open(content_tmp, "w", encoding="utf-8") as fh:  # vault-write-ok: a temp file (_mktemp)
            fh.write(tweet_text + "\n")
        content_ok = True
        if state.get("desc"):
            title = state["desc"]
        else:
            first = ""
            for ln in tweet_text.splitlines():
                if ln.strip():
                    first = ln
                    break
            first = re.sub(r"^[#*\s]+", "", first)
            first = re.sub(r"[*]+\s*$", "", first)
            title = first[:200] or "Tweet"

    if not content_ok:
        proc = _helper([code_path("bin", "lib", "arcus_html.py"),
                        "--vault", KB_ROOT, "--url", url, "--print-body"],
                       capture_output=True, text=True, errors="replace")
        arcus_body = proc.stdout if proc.returncode == 0 else ""
        # athena-27: arcus_html --print-body reports the page's embedded videos
        # on stderr as "VIDEO: {json}" lines (like its "IMG: " lines).
        for ln in (proc.stderr or "").splitlines() if proc.returncode == 0 else ():
            if ln.startswith("VIDEO: "):
                try:
                    state.setdefault("videos", []).append(json.loads(ln[len("VIDEO: "):]))
                except ValueError:
                    pass
        if arcus_body and len(arcus_body) > 50:
            with open(content_tmp, "w", encoding="utf-8") as fh:  # vault-write-ok: a temp file (_mktemp)
                fh.write(arcus_body + "\n")
            content_ok = True
            print(f"  arcus captured {len(arcus_body)} chars")
            for ln in arcus_body.splitlines():
                if ln.startswith("# "):
                    title = unescape_md_text(ln[2:].lstrip())
                    break
            if not title:
                for ln in arcus_body.splitlines():
                    if ln.strip():
                        title = ln[:200]
                        break
        else:
            _note_fallback(state, "a title-only placeholder", _arcus_reason(proc))

    if not content_ok:
        title = _curl_title(url)
        with open(content_tmp, "w", encoding="utf-8") as fh:  # vault-write-ok: a temp file (_mktemp)
            fh.write("<!-- Content fetch failed (requires authentication or JS rendering). -->\n")

    if not title.replace(" ", ""):
        title = _curl_title(url)
    if not title.replace(" ", ""):
        title = _humanize_url_title(url)
    title = title or "Untitled Page"

    with open(content_tmp, encoding="utf-8", errors="replace") as fh:  # vault-write-ok: a temp file (_mktemp)
        content = fh.read()
    content_lines = content.count("\n")
    content_chars = len(content.encode("utf-8"))
    print(f"Fetched: {content_lines} lines of content")
    state["content_chars"] = content_chars

    if content_lines <= 3 or content_chars < 200:
        print(f"WARNING:THIN_CONTENT:{content_chars} chars captured. "
              "This URL likely requires authentication.")

    # Referenced-repo discovery (npx/npm/pip/github mentions) — queues to inbox.
    _discover_repos(tweet_text or content)

    # The page's embedded videos as local files, before asset_download so a
    # poster fallback is saved with the page's images (athena-27).
    if state.get("videos") and not os.environ.get("ATHENA_SKIP_ASSETS"):
        from video_assets import save_videos
        with open(content_tmp, encoding="utf-8", errors="replace") as fh:  # vault-write-ok: a temp file (_mktemp)
            _body = fh.read()
        _body, _saved, _notes = save_videos(KB_ROOT, slug_, _body, state["videos"])
        with open(content_tmp, "w", encoding="utf-8") as fh:  # vault-write-ok: a temp file (_mktemp)
            fh.write(_body)
        if _saved:
            print(f"  Saved {len(_saved)} video(s) locally")
        for _n in _notes:
            print(f"  {_n}")

    # Local asset download.
    if os.path.getsize(content_tmp) > 0 and not os.environ.get("ATHENA_SKIP_ASSETS"):
        asset_tmp = _mktemp()
        # asset_download prints the rewritten content (local asset paths) to
        # stdout; _helper captures it (subprocess or in-process) and we persist
        # it to asset_tmp — same result as the old stdout=file redirect.
        proc = _helper([code_path("bin", "lib", "asset_download.py"),
                        "--page-slug", slug_, "--vault", KB_ROOT, "--input", content_tmp],
                       capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout:
            with open(asset_tmp, "w", encoding="utf-8") as out:  # vault-write-ok: a temp file (_mktemp)
                out.write(proc.stdout)
        if proc.returncode == 0 and os.path.getsize(asset_tmp) > 0:
            os.replace(asset_tmp, content_tmp)  # vault-write-ok: both are temp files (_mktemp)
            if asset_tmp in _TMPFILES:
                _TMPFILES.remove(asset_tmp)
            meta = os.path.join(KB_ROOT, "raw", "assets", slug_, "_assets.json")
            if os.path.isfile(meta):
                try:
                    d = json.loads(Path(meta).read_text())
                    acount = len(d.get("assets", []))
                    afails = len(d.get("failures", []))
                except (ValueError, OSError):
                    acount, afails = 0, 0
                if acount > 0:
                    suffix = f" ({afails} failed)" if afails else ""
                    print(f"  Downloaded {acount} images locally{suffix}")

    with open(content_tmp, encoding="utf-8", errors="replace") as fh:  # vault-write-ok: a temp file (_mktemp)
        content = fh.read()
    out: list[str] = []
    out.append(f"- **Clipped:** {date}")
    out.append(f"- **Content fetched:** yes ({content_lines} lines)")
    write_user_suggestions(out, state.get("desc", ""), state.get("keywords", ""),
                           state.get("category", ""))
    out.append("")
    out.append("## Content")
    out.append("")
    body = "\n".join(out) + "\n" + content
    raw_file = wiki_schema_write(
        source_type="webpage", url=url, title=title, body=body,
        extras=["clipped_via=kb-capture", f"clipped_at={date}"]
        + ([f"capture_incomplete={state['capture_incomplete']}"]
           if state.get("capture_incomplete") else [])
        + _fallback_extras(state))
    return raw_file, title


def _discover_repos(detect_text: str) -> None:
    if not detect_text:
        return
    found: list[str] = []
    for gh_url in re.findall(r"github\.com/[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", detect_text):
        found.append(f"https://{gh_url}")
    # npx/npm install packages
    pkgs = []
    for m in re.findall(r"npx\s+[a-zA-Z0-9_@/-]+|npm\s+install\s+[a-zA-Z0-9_@/-]+", detect_text):
        p = re.sub(r"^npx ", "", m)
        p = re.sub(r"^npm install ", "", p)
        pkgs.append(p)
    for pkg in pkgs[:3]:
        repo = _npm_repo(pkg)
        if repo:
            found.append(repo)
        else:
            repo = _gh_search(pkg)
            if repo:
                found.append(repo)
    for m in re.findall(r"pip\s+install\s+[a-zA-Z0-9_-]+", detect_text):
        pkg = re.sub(r"^pip install ", "", m)
        repo = _pypi_repo(pkg)
        if repo:
            found.append(repo)
    if found:
        print("")
        print("Referenced repos/packages found:")
        seen = sorted(set(x for x in found if x))
        with safe_write.open_in(KB_ROOT, os.path.join(KB_ROOT, "inbox", "url-new.txt"), "a", encoding="utf-8") as fh:
            for repo_url in seen:
                print(f"  {repo_url}")
                fh.write(repo_url + "\n")
        print("  → Queued to inbox. Run 'kb add' to capture.")


def _npm_repo(pkg: str) -> str:
    out = _curl(["-s", f"https://registry.npmjs.org/{pkg}"])
    try:
        d = json.loads(out)
        repo = d.get("repository", {})
        url = repo.get("url", "") if isinstance(repo, dict) else str(repo)
        url = url.replace("git+", "").replace("git://", "https://").replace(".git", "")
        if "github.com" in url:
            return url
    except (ValueError, TypeError, AttributeError):
        pass
    return ""


def _gh_search(pkg: str) -> str:
    out = _curl(["-s",
                 f"https://api.github.com/search/repositories?q={pkg}&sort=stars&per_page=1"])
    try:
        d = json.loads(out)
        items = d.get("items", [])
        if items and items[0].get("stargazers_count", 0) > 10:
            return items[0]["html_url"]
    except (ValueError, TypeError, KeyError):
        pass
    return ""


def _pypi_repo(pkg: str) -> str:
    out = _curl(["-s", f"https://pypi.org/pypi/{pkg}/json"])
    try:
        d = json.loads(out)
        urls = d.get("info", {}).get("project_urls", {}) or {}
        for key in ("Source", "Repository", "GitHub", "Homepage"):
            url = urls.get(key, "")
            if "github.com" in url:
                return url
    except (ValueError, TypeError, AttributeError):
        pass
    return ""


def handle_repo(url, slug_, date, dirs, state) -> tuple[str, str]:
    raw_file = os.path.join(dirs["repos"], f"{slug_}.md")
    raw_file = resolve_raw_path(raw_file, url)
    raw_file = _existing_by_source(raw_file, url, "repo")
    if os.path.isfile(raw_file) and not _replaces_rebuild(raw_file):
        die(f"already exists: {raw_file}")

    parts = github_parts(url)
    print("Fetching repo metadata...")
    meta = {}
    if _have("gh"):
        try:
            proc = _run(["gh", "repo", "view", parts, "--json",
                         "name,description,stargazerCount,primaryLanguage,"
                         "repositoryTopics,url,updatedAt"],
                        capture_output=True, text=True, errors="replace")
            if proc.returncode == 0 and proc.stdout.strip():
                meta = json.loads(proc.stdout)
        except (FileNotFoundError, ValueError, OSError):
            meta = {}

    repo_desc = meta.get("description") or ""
    repo_stars = meta.get("stargazerCount", "N/A")
    if repo_stars is None:
        repo_stars = "N/A"
    lang = meta.get("primaryLanguage") or {}
    repo_lang = (lang.get("name") if isinstance(lang, dict) else None) or "unknown"
    repo_updated = (meta.get("updatedAt") or "").split("T")[0]
    topics = meta.get("repositoryTopics") or []
    if isinstance(topics, list) and topics:
        repo_topics = ", ".join(t.get("name", "") for t in topics)
    else:
        repo_topics = "none"

    print("Fetching README...")
    readme_tmp = _mktemp()
    readme_ok = False
    repo_branch = ""
    if _have("gh"):
        try:
            proc = _run(["gh", "api", f"repos/{parts}/readme", "--jq", ".content"],
                        capture_output=True, text=True, errors="replace")
            if proc.returncode == 0 and proc.stdout.strip():
                import base64
                decoded = base64.b64decode(proc.stdout.strip())
                if decoded:
                    with open(readme_tmp, "wb") as fh:  # vault-write-ok: a temp file (_mktemp)
                        fh.write(decoded)
                    if os.path.getsize(readme_tmp) > 0:
                        readme_ok = True
        except (FileNotFoundError, ValueError, OSError):
            pass
        try:
            proc = _run(["gh", "api", f"repos/{parts}", "--jq", ".default_branch"],
                        capture_output=True, text=True, errors="replace")
            if proc.returncode == 0:
                repo_branch = proc.stdout.strip()
        except (FileNotFoundError, OSError):
            repo_branch = ""
    if not readme_ok:
        # No gh CLI (or the gh call failed): fetch the README directly from
        # raw.githubusercontent.com. This keeps the README path working on
        # end-user machines without gh — the Obsidian plugin routes repo
        # captures through this code, and Community-Plugin installs can't
        # assume gh is present. Try the common default-branch names + README
        # spellings; -f makes a 404 produce empty stdout (see _curl).
        _owner = parts.split("/", 1)[0]
        _repo = parts.rsplit("/", 1)[-1]
        for _branch in ("main", "master"):
            for _fname in ("README.md", "readme.md", "Readme.md", "README.rst", "README"):
                body = _curl(["-sfL", "--max-time", "15",
                              f"https://raw.githubusercontent.com/{_owner}/{_repo}/{_branch}/{_fname}"])
                if body and body.strip():
                    with open(readme_tmp, "w", encoding="utf-8") as fh:  # vault-write-ok: a temp file (_mktemp)
                        fh.write(body)
                    if os.path.getsize(readme_tmp) > 0:
                        readme_ok = True
                        repo_branch = _branch
                    break
            if readme_ok:
                break
    if not readme_ok:
        with open(readme_tmp, "w", encoding="utf-8") as fh:  # vault-write-ok: a temp file (_mktemp)
            fh.write("<!-- README fetch failed. Paste README manually or run ingest workflow. -->\n")

    if readme_ok and repo_branch:
        owner = parts.split("/", 1)[0]
        repo_name = parts.rsplit("/", 1)[-1]
        try:
            # Rewrites readme_tmp in place; output is discarded either way, so
            # capture_output=True keeps it silent in both source and frozen builds.
            _helper([code_path("bin", "lib", "github_readme_postprocess.py"),
                     owner, repo_name, repo_branch, readme_tmp],
                    capture_output=True)
        except OSError:
            pass

    with open(readme_tmp, encoding="utf-8", errors="replace") as fh:  # vault-write-ok: a temp file (_mktemp)
        readme = fh.read()
    readme_lines = readme.count("\n")
    print(f"Fetched: README ({readme_lines} lines)")

    out: list[str] = []
    out.append(f"- **Stars:** {repo_stars}")
    out.append(f"- **Language:** {md_text(repo_lang)}")
    out.append(f"- **Topics:** {md_text(repo_topics)}")
    out.append(f"- **Last updated:** {repo_updated}")
    out.append(f"- **Clipped:** {date}")
    out.append("- **Content fetched:** yes (metadata + README)")
    out.append("")
    out.append("## Description")
    out.append("")
    out.append(repo_desc or "No description available.")
    write_user_suggestions(out, state.get("desc", ""), state.get("keywords", ""),
                           state.get("category", ""))
    out.append("")
    out.append("## README")
    out.append("")
    body = "\n".join(out) + "\n" + readme
    raw_file = wiki_schema_write(
        source_type="repo", url=url, title=parts, body=body,
        extras=["clipped_via=kb-capture", f"clipped_at={date}",
                f"stars={repo_stars}", f"language={repo_lang}"] + _fallback_extras(state))
    return raw_file, parts


def handle_paper(url, slug_, date, dirs, state) -> tuple[str, str]:
    raw_file = os.path.join(dirs["papers"], f"{slug_}.md")
    raw_file = resolve_raw_path(raw_file, url)
    raw_file = _existing_by_source(raw_file, url, "paper")
    if os.path.isfile(raw_file) and not _replaces_rebuild(raw_file):
        # Idempotent re-capture. The paper is already on disk — most commonly
        # because a second concurrent clip watcher raced us to it (the Obsidian
        # plugin runs an immediate handler + a retry watchdog, and the MCP
        # server runs its own). Returning the existing page as SUCCESS lets the
        # empty-body clip recovery in process_clip see a clean capture instead
        # of a spurious "Clip processing failed" toast. (Prior behaviour:
        # die("already exists") → non-zero exit → recovery reported failure even
        # though the winning watcher had captured the paper fine.)
        # The PDF may carry either name (the slug, or the existing raw's stem
        # when that raw was found by source under an older slug scheme).
        pdf_sibling = next((c for c in (os.path.join(dirs["papers"], f"{slug_}.pdf"),
                                        os.path.join(dirs["papers"], f"{Path(raw_file).stem}.pdf"))
                            if os.path.isfile(c)), "")
        state["pdf_file"] = pdf_sibling
        return raw_file, (_title_from_raw(raw_file) or "Untitled Paper")

    title = ""
    abstract = ""
    authors = ""
    pdf_file = ""

    if "arxiv.org/abs/" in url:
        print("Fetching arxiv page...")
        arxiv_html = _curl(["-sL", "--max-time", "15", url])
        if arxiv_html:
            m = re.search(r"<title[^<>]*>([^<]+)</title>", arxiv_html, re.IGNORECASE)
            if m:
                title = m.group(1).strip()
                title = re.sub(r"^\[.*\] ", "", title)
            m = re.search(r'<blockquote class="abstract mathjax">([\s\S]*?)</blockquote>',
                          arxiv_html)
            if m:
                abstract = re.sub(r"<[^<>]*>", "", m.group(1)).strip()
            if not abstract:
                block = re.search(r'<blockquote class="abstract([\s\S]*?)</blockquote>',
                                  arxiv_html)
                if block:
                    txt = re.sub(r"<[^<>]*>", "", block.group(0))
                    lines = [ln.strip() for ln in txt.splitlines()
                             if ln.strip() and ln.strip() != "Abstract:"]
                    abstract = "\n".join(lines).strip()
            m = re.search(r'<div class="authors">([\s\S]*?)</div>', arxiv_html)
            if m:
                authors = re.sub(r"<[^<>]*>", "", m.group(1)).strip()
                authors = re.sub(r"^Authors:", "", authors).strip()

        arxiv_id = re.sub(r".*arxiv\.org/abs/", "", url).rstrip("/")
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
        pdf_file = os.path.join(dirs["papers"], f"{slug_}.pdf")
        print("Downloading PDF...")
        pdf_tmp = _mktemp()  # curl writes here, not to a name in the vault (it would follow a link)
        got = _curl(["-sL", "--max-time", "30", "-o", pdf_tmp, pdf_url], timeout_extra=60)
        if os.path.isfile(pdf_tmp) and _is_pdf(pdf_tmp):
            safe_write.makedirs(KB_ROOT, dirs["papers"])
            safe_write.copy_temp(KB_ROOT, pdf_tmp, pdf_file)
            size = os.path.getsize(pdf_file)
            print(f"Downloaded: {_relpath(pdf_file)} ({_human_size(size)})")
        else:
            pdf_file = ""
            print("PDF download failed (not a valid PDF)")
    else:
        # Direct PDF / landing page → delegate to bin/ingest-file.
        env = dict(os.environ, KB_ROOT=KB_ROOT)
        proc = _helper([code_path("bin", "ingest-file"), url],
                       cwd=KB_ROOT, env=env, capture_output=True, text=True,
                       errors="replace")
        if proc.returncode == 0:
            raw_rel = proc.stdout.strip()
            if proc.stdout:
                # ingest-file may print its own lines; echo as Bash did via $(...)
                pass
            print(f"Saved: {raw_rel}")
            _cleanup()
            sys.exit(0)
        elif proc.returncode == 2:
            print("ingest-file declined; falling back to webpage flow")
        else:
            die(f"Capture failed ({_arcus_reason(proc)}). Check the URL and try again.")

    # Extract the full paper text from the downloaded PDF via arcus, so the
    # wiki summary and search index see the whole paper — not just the abstract.
    # Its figures (arcus >= 0.8.0) go to raw/assets/<slug>/, beside the raw.
    full_text = (_extract_pdf_fulltext(pdf_file, state, vault=KB_ROOT, asset_slug=slug_)
                 if pdf_file else "")

    title = title or "Untitled Paper"
    out: list[str] = []
    out.append(f"- **Authors:** {md_text(authors) or '(to be filled)'}")
    if pdf_file:
        out.append(f"- **PDF:** ./{slug_}.pdf")
    out.append(f"- **Clipped:** {date}")
    if pdf_file and full_text:
        fetched = "abstract + full text via arcus"
    elif pdf_file:
        fetched = "abstract + PDF"
    else:
        fetched = "abstract"
    out.append(f"- **Content fetched:** yes ({fetched})")
    if state.get("figures_note"):
        out.append(f"- **Figures:** {state['figures_note']}")
    out.append("")
    out.append("## Abstract")
    out.append("")
    if abstract:
        out.append(abstract)
    else:
        out.append("<!-- Abstract fetch failed. Paste abstract here or run ingest workflow. -->")
    if full_text:
        out.append("")
        out.append("## Full Text")
        out.append("")
        out.append(full_text)
    write_user_suggestions(out, state.get("desc", ""), state.get("keywords", ""),
                           state.get("category", ""))
    body = "\n".join(out) + "\n"
    raw_file = wiki_schema_write(
        source_type="paper", url=url, title=title, body=body, slug_arg=slug_,
        extras=["clipped_via=kb-capture", f"clipped_at={date}",
                f"authors={authors}"] + _fallback_extras(state))
    state["pdf_file"] = pdf_file
    return raw_file, title


def handle_file(url, slug_, date, dirs, state) -> tuple[str, str]:
    env = dict(os.environ, KB_ROOT=KB_ROOT)
    proc = _helper([code_path("bin", "ingest-file"), url],
                   cwd=KB_ROOT, env=env, capture_output=True, text=True,
                   errors="replace")
    if proc.returncode == 0:
        raw_rel = proc.stdout.strip()
        print(f"Saved: {raw_rel}")
        _cleanup()
        sys.exit(0)
    else:
        die("Capture failed. Check the URL and try again.")


_YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


def _is_youtube_host(url: str) -> bool:
    from urllib.parse import urlsplit
    try:
        host = (urlsplit(url).hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    return any(host == h or host.endswith("." + h) for h in _YOUTUBE_HOSTS)


def handle_video(url, slug_, date, dirs, state) -> tuple[str, str]:
    raw_file = os.path.join(dirs["videos"], f"{slug_}.md")
    raw_file = resolve_raw_path(raw_file, url)
    raw_file = _existing_by_source(raw_file, url, "video")
    if os.path.isfile(raw_file) and not _replaces_rebuild(raw_file):
        die(f"already exists: {raw_file}")

    title = ""
    vid_desc = ""
    channel = ""
    duration = ""
    transcript = ""

    # #243: detect_type routes on a substring ("youtu.be/" anywhere), and
    # yt-dlp's generic extractor follows redirects with its own DNS. So
    # yt-dlp (and arcus, which wraps it) runs only on YouTube's own hosts,
    # never on a name resolving to a private address; anything else takes
    # the guarded curl page fetch below.
    from url_safety import resolved_url_reason
    _reason = resolved_url_reason(url)
    if _reason:
        die(f"refusing to fetch non-public URL {url}: {_reason}")
    ytdlp_ok = False
    if _is_youtube_host(url):
        try:
            proc = _run([PYBIN, "-m", "yt_dlp", "--version"], cwd=neutral_cwd(),
                        capture_output=True, text=True)
            ytdlp_ok = proc.returncode == 0
        except (FileNotFoundError, OSError):
            ytdlp_ok = False

    used_arcus = False
    if ytdlp_ok:
        print("Fetching video metadata via yt-dlp...")
        yt_json_file = _mktemp()
        with open(yt_json_file, "w", encoding="utf-8") as out:  # vault-write-ok: a temp file (_mktemp)
            _run([PYBIN, "-m", "yt_dlp", "--dump-json", "--no-download", url], cwd=neutral_cwd(),
                 stdout=out, stderr=subprocess.DEVNULL, text=True)

        meta = {}
        if os.path.getsize(yt_json_file) > 0:
            try:
                meta = json.loads(Path(yt_json_file).read_text(errors="replace"))
            except (ValueError, OSError):
                meta = {}

        if meta:
            desc_field = str(meta.get("description", "") or "")
            m = re.search(r"https?://(www\.)?youtube\.com/playlist\?list=[a-zA-Z0-9_-]+",
                          desc_field)
            playlist_url = m.group(0) if m else ""
            vid_title = str(meta.get("title", "") or "")
            if playlist_url or re.search(r"lecture [0-9]|episode [0-9]|part [0-9]|lesson [0-9]",
                                         vid_title, re.IGNORECASE):
                print("")
                print("  *** This video appears to be part of a course ***")
                if playlist_url:
                    cnt = 0
                    pc = _run([PYBIN, "-m", "yt_dlp", "--flat-playlist", "--dump-json",
                               playlist_url], cwd=neutral_cwd(), capture_output=True, text=True)
                    if pc.returncode == 0:
                        cnt = len([ln for ln in pc.stdout.splitlines() if ln.strip()])
                    print(f"  Playlist: {playlist_url}")
                    print(f"  Total videos: {cnt}")
                print("")
                print("  To capture the full course, run:")
                print(f"    In Claude Code: kb add {playlist_url or '<playlist URL>'}")
                print("    Or: yt-dlp --flat-playlist --dump-json "
                      f"\"{playlist_url or '<playlist URL>'}\" | jq -r '.url'")
                print("")
                print("  Continuing with this single lecture for now...")
                print("")

            title = str(meta.get("title", "") or "")
            channel = str(meta.get("channel", "") or "")
            vid_desc = "\n".join(str(meta.get("description", "") or "").splitlines()[:30])
            dur = meta.get("duration")
            try:
                dur_sec = int(float(dur)) if dur not in (None, "") else 0
            except (ValueError, TypeError):
                dur_sec = 0
            if dur_sec > 0:
                duration = f"{dur_sec // 60}m{dur_sec % 60}s"

        # Try arcus for transcript extraction.
        arcus_err = _mktemp()
        cmd = [PYBIN, code_path("bin", "lib", "arcus_video.py"),
               "--vault", KB_ROOT, "--url", url, "--date", date]
        if state.get("desc"):
            cmd += ["--desc", state["desc"]]
        if state.get("keywords"):
            cmd += ["--keywords", state["keywords"]]
        if state.get("category"):
            cmd += ["--category", state["category"]]
        with open(arcus_err, "w", encoding="utf-8") as efh:  # vault-write-ok: a temp file (_mktemp)
            proc = _run(cmd, stdout=subprocess.PIPE, stderr=efh, text=True,
                        errors="replace")
        if proc.returncode == 0 and proc.stdout.strip():
            raw_file = proc.stdout.strip()
            used_arcus = True
            print(f"Extracted via arcus: {_relpath(raw_file)}")
        else:
            with open(arcus_err, encoding="utf-8", errors="replace") as efh:  # vault-write-ok: a temp file (_mktemp)
                err_text = efh.read()
            _note_fallback(state, "inline yt-dlp", _arcus_reason(
                subprocess.CompletedProcess(cmd, proc.returncode, proc.stdout, err_text)))

        if not used_arcus:
            print("Extracting transcript...")
            sub_dir = _mktempdir()
            try:
                _run([PYBIN, "-m", "yt_dlp", "--write-auto-sub", "--sub-lang", "en",
                      "--skip-download", "--sub-format", "vtt",
                      "-o", os.path.join(sub_dir, "sub"), url], cwd=neutral_cwd(),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
            except OSError:
                pass
            vtts = sorted(Path(sub_dir).glob("sub*.vtt"))
            vtt = str(vtts[0]) if vtts else ""
            if vtt and os.path.getsize(vtt) > 0:
                transcript = _vtt_to_transcript(vtt)
                tlines = transcript.count("\n") + (1 if transcript else 0)
                print(f"Transcript: {tlines} lines")
    else:
        print("Fetching video page (install yt-dlp for full transcript)...")
        video_html = _curl(["-sL", "--max-time", "15", url])
        if video_html:
            m = re.search(r"<title[^<>]*>([^<]+)</title>", video_html, re.IGNORECASE)
            if m:
                title = m.group(1).strip()
                if title.endswith(" - YouTube"):
                    title = title[: -len(" - YouTube")]

    if not used_arcus:
        title = title or "Untitled Video"
        fetched = "metadata + transcript" if transcript else "metadata"
        out: list[str] = []
        out.append(f"- **Channel/Speaker:** {md_text(channel) or '(to be filled)'}")
        out.append(f"- **Duration:** {duration or '(unknown)'}")
        out.append(f"- **Clipped:** {date}")
        out.append(f"- **Content fetched:** {fetched}")
        out.append("")
        out.append("## Description")
        out.append("")
        out.append(vid_desc if vid_desc else "<!-- Description not available -->")
        write_user_suggestions(out, state.get("desc", ""), state.get("keywords", ""),
                               state.get("category", ""))
        out.append("")
        out.append("## Transcript")
        out.append("")
        out.append(transcript if transcript else "<!-- Transcript not available -->")
        body = "\n".join(out) + "\n"
        raw_file = wiki_schema_write(
            source_type="video", url=url, title=title, body=body,
            extras=["clipped_via=kb-capture", f"clipped_at={date}",
                    f"channel={channel}", f"duration={duration}"] + _fallback_extras(state))
    return raw_file, title


def _vtt_to_transcript(vtt_path: str) -> str:
    """Port of the sed|awk dedup|fold pipeline."""
    lines = []
    with open(vtt_path, encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            ln = ln.rstrip("\n")
            if ln.startswith("WEBVTT") or ln.startswith("Kind:") or ln.startswith("Language:"):
                continue
            if ln == "" or "-->" in ln:
                continue
            ln = re.sub(r"<[^<>]*>", "", ln)
            lines.append(ln)
    # awk '!seen[$0]++' dedup (preserve order)
    seen = set()
    deduped = []
    for ln in lines:
        if ln not in seen:
            seen.add(ln)
            deduped.append(ln)
    text = " ".join(deduped)
    text = re.sub(r" +", " ", text)
    return _fold_words(text, 80)


def _fold_words(text: str, width: int) -> str:
    """Port of `fold -s -w 80`: wrap on spaces at width, preserving words."""
    out_lines = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            if line == "":
                line = word
            elif len(line) + 1 + len(word) <= width:
                line += " " + word
            else:
                out_lines.append(line)
                line = word
        out_lines.append(line)
    return "\n".join(out_lines)


def _is_pdf(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(5).startswith(b"%PDF")
    except OSError:
        return False


def _extract_pdf_fulltext(pdf_path: str, state: dict | None = None, *,
                          vault: str | None = None, asset_slug: str | None = None) -> str:
    """Return the full extracted text of a local PDF via arcus, or "" on any
    failure.

    The arxiv `paper` branch downloads the PDF but historically wrote only the
    HTML-scraped abstract into the raw body — the wiki summary and search index
    then saw a fraction of the paper. This routes the downloaded PDF through the
    same arcus PdfProvider the direct-file path (`bin/ingest-file` → arcus_file)
    already uses, so both paths land the complete text. Best-effort: if arcus is
    missing or extraction fails, callers keep the abstract-only body.
    """
    try:
        import arcus_file  # bin/lib is already on sys.path (see LIB above)
        result = arcus_file._extract_via_arcus(
            Path(pdf_path), "pdf", vault=Path(vault) if vault else None, asset_slug=asset_slug)
    except Exception as e:  # noqa: BLE001 — best-effort, but never silent
        if state is not None:
            _note_fallback(state, "the abstract only", f"{type(e).__name__}: {e}")
        return ""
    text = (result.get("text") or "").strip()
    if state is not None:
        note = arcus_file.figures_note(result.get("figures") or [], result.get("figures_skipped") or [])
        if note:
            state["figures_note"] = note
    if not text and state is not None:
        _note_fallback(state, "the abstract only", "arcus returned no PDF text")
    return text


def _title_from_raw(raw_file: str) -> str:
    """Read the `title:` frontmatter from an existing raw .md, or "" if absent.

    Used by the idempotent re-capture path so a concurrent second watcher can
    return the already-written paper's real title instead of re-deriving it.
    """
    try:
        with open(raw_file, encoding="utf-8") as fh:
            dashes = 0
            for line in fh:
                if line.strip() == "---":
                    dashes += 1
                    if dashes >= 2:  # end of frontmatter
                        break
                    continue
                m = re.match(r'^title:\s*"?(.*?)"?\s*$', line)
                if m:
                    return m.group(1).strip()
    except OSError:
        pass
    return ""


def _human_size(size: int) -> str:
    """Approximate `du -h` single-file output (K/M/G, 1024-based)."""
    if size < 1024:
        return f"{size}B"
    for unit, div in (("K", 1024), ("M", 1024 ** 2), ("G", 1024 ** 3)):
        if size < div * 1024:
            val = size / div
            if val < 10:
                return f"{val:.1f}{unit}"
            return f"{int(round(val))}{unit}"
    return f"{size}B"


def _relpath(path: str) -> str:
    try:
        return os.path.relpath(path, KB_ROOT)
    except ValueError:
        return path


# ── Output bookkeeping ───────────────────────────────────────────────────────
def partial_warning(raw_file: str) -> None:
    if raw_file and os.path.isfile(raw_file):
        try:
            content = Path(raw_file).read_text(errors="replace")
        except OSError:
            content = ""
        raw_lines = content.count("\n")
        if ("<!-- Content fetch failed" in content
                or "<!-- README fetch failed" in content
                or "<!-- Abstract fetch failed" in content
                or raw_lines < 5):
            print("")
            print("WARNING: Capture is partial — content fetch failed or produced very little output.")
            print("         The raw file is a stub/placeholder. Paste content manually or re-run capture.")


def track_resolved(original_url: str, title: str, content_chars) -> None:
    resolved_tsv = os.path.join(KB_ROOT, "inbox", "url-resolved.tsv")
    status = "captured"
    if content_chars is not None:
        try:
            if int(content_chars) < 200:
                status = "thin"
        except (ValueError, TypeError):
            pass
    if os.path.isfile(resolved_tsv):
        try:
            with open(resolved_tsv, encoding="utf-8", errors="replace") as fh:
                import url_status  # one URL per row (its third column), not a substring
                kept = [ln for ln in fh if not url_status.is_url_row(ln, original_url)]
            with safe_write.open_in(KB_ROOT, resolved_tsv, "w", encoding="utf-8") as fh:
                fh.writelines(kept)
        except OSError:
            pass
    try:
        import url_status  # the row on a line of its own, with its timestamp
        url_status.append_row(KB_ROOT, status, title or "Untitled", original_url)
    except OSError:
        pass


# ── Main ─────────────────────────────────────────────────────────────────────
def main(argv: list[str]) -> int:
    # An untrusted-content vault is never captured ungated (restrict.py), whoever
    # starts this entry: kb add/batch, process_clip's capture-deep hop, or a user.
    import restrict
    why = restrict.restricted(KB_ROOT)
    if why is not None:
        print(restrict.refusal("capture", why), file=sys.stderr)
        return 2
    url, desc, keywords, category = parse_args(argv)

    if not url:
        print("╔═══════════════════════════════════════╗")
        print("║   Knowledge Base — Capture Source     ║")
        print("╚═══════════════════════════════════════╝")
        print("")
        try:
            url = input("URL: ")
        except EOFError:
            url = ""
        if not url:
            die("URL is required")
        try:
            desc = input("Description (optional, suggestion): ")
            keywords = input("Keywords (comma-separated, optional): ")
            category = input("Category (comma-separated, optional): ")
        except EOFError:
            pass
        print("")

    url = sanitize_url(url)
    if not url:
        die("URL is empty after sanitization")

    # Scheme validation.
    if re.match(r"^https?://", url):
        pass
    elif "://" in url:
        scheme = url.split("://", 1)[0]
        die(f"unsupported URL scheme: only http:// and https:// are allowed "
            f"(got: {scheme}://)")
    else:
        die("invalid URL: missing scheme (expected http:// or https://)")

    # Never fetch the local machine or a private network (#242, SSRF; security
    # rules 11-12) — whoever put the URL in the inbox.
    from url_safety import internal_url_reason
    _internal = internal_url_reason(url)
    if _internal:
        die(f"refusing to fetch {url}: {_internal}")

    # Preserve the raw pre-canonicalize URL as the FETCH target for hosts whose
    # canonical dedup form isn't a servable URL (LinkedIn share/activity URNs →
    # synthetic /posts/ugcpost-<id>, which LinkedIn rejects). canonicalize() is
    # for identity/dedup/slug; the network layer must hit the URL the user's
    # browser actually resolved.
    # `resolvable_url` fixes the one case where the URL the user pasted is NOT
    # the best fetch target: LinkedIn's /feed/?highlightedUpdateUrn=<urn> form
    # renders the whole feed, so navigate its single-post permalink instead.
    raw_input_url = navigable_url(url)

    from url_canonical import identity_loss_refusal as _id_refusal
    _refusal = _id_refusal(url)
    if _refusal:
        die(_refusal + " kb add <url>")
    url = canonicalize_url(url)

    original_url = url
    state: dict = {"desc": desc, "keywords": keywords, "category": category,
                   "discovered_via": "", "content_chars": None, "pdf_file": ""}

    # Tweet / social resolution. Each resolver may swap `url` for a link found
    # in the post (t.co destination, LinkedIn external link, Reddit's GitHub
    # link) — content the page controls, and the next resolver FETCHES it. So
    # check after every swap, before the next gate (#242).
    def _refuse_internal(u: str) -> None:
        reason = internal_url_reason(u)
        if reason:
            die(f"refusing to fetch {u} (resolved from {original_url}): {reason}")

    if re.search(r"x\.com/[^/]+/status/", url) or re.search(r"twitter\.com/[^/]+/status/", url):
        url = resolve_tweet(url, original_url, state)
        _refuse_internal(url)

    if "linkedin.com/posts/" in url or "linkedin.com/pulse/" in url:
        new_url, should_exit = resolve_linkedin(url, state, nav_url=raw_input_url)
        if should_exit:
            _cleanup()
            return 0
        url = new_url
        _refuse_internal(url)

    if re.search(r"reddit\.com/r/[^/]+/comments/", url):
        url = resolve_reddit(url, state)
        _refuse_internal(url)

    type_ = detect_type(url)
    slug_ = url_to_slug(url, type_)
    date = today()
    dirs = raw_dirs()

    print(f"Detected type: {type_}")
    print(f"Slug: {slug_}")

    health_check(url, type_)

    handlers = {
        "webpage": handle_webpage,
        "repo": handle_repo,
        "paper": handle_paper,
        "doc": handle_file,
        "spreadsheet": handle_file,
        "slides": handle_file,
        "book": handle_file,
        "video": handle_video,
    }
    handler = handlers[type_]
    raw_file, title = handler(url, slug_, date, dirs, state)

    partial_warning(raw_file)

    print("")
    print(f"Saved: {_relpath(raw_file)}")
    if state.get("pdf_file"):
        print(f"  PDF: {_relpath(state['pdf_file'])}")

    track_resolved(original_url, title, state.get("content_chars"))

    _cleanup()
    return 0


def run_capture(*args: str, vault_root: str | None = None) -> int:
    """In-process capture entry point.

    Programmatic equivalent of invoking `bin/kb-capture <args...>` — the same
    dispatch as main(), callable without a subprocess so the whole ingest path
    works inside a single compiled binary (Phase 4). Callers that need the
    written raw path parse it from stdout exactly as they do for the subprocess
    form, keeping one contract across the source and frozen builds.

    vault_root: operate on this vault for the duration of the call. main() and
    the handlers read the module-global KB_ROOT dynamically, so a caller that
    drives capture in-process (frozen binary) can point it at its own vault even
    when that differs from import-time resolution. Restored afterward.

    A die()/sys.exit() inside a handler raises SystemExit; in-process that would
    tear down the CALLER (which must survive to ingest the next URL), so it is
    translated back to the numeric exit code the subprocess form produced.
    """
    global KB_ROOT
    saved_root = None
    if vault_root and vault_root != KB_ROOT:
        saved_root = KB_ROOT
        KB_ROOT = vault_root
    try:
        return main(list(args))
    except SystemExit as exc:
        code = exc.code
        if isinstance(code, int):
            return code
        return 0 if code is None else 1
    finally:
        if saved_root is not None:
            KB_ROOT = saved_root


if __name__ == "__main__":
    import restrict; restrict.guard_module("capture", __file__)  # an untrusted-content vault (restrict.py)
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        _cleanup()
        sys.exit(130)

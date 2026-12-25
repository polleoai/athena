"""Keep a restored page's URL from reading `removed` in url-resolved.tsv.

`kb remove` appends a `removed` row (Operating Principle #4); `kb undo` used to
leave it as the URL's latest status while the page was back. revive_removed()
appends a `captured` row for every URL whose latest row is `removed` and whose
wiki page exists. It is called by undo (restricted to the pages it restored)
and by `kb lint` (vault-wide auto-fix). reconcile_tracking keeps the last row
per URL, so the appended row wins.

URLs are compared the way wiki_page.reconcile_tracking compares them: trailing
slash and tracking parameters stripped, lowercased.
"""
from __future__ import annotations

import safe_write  # Security Rule 2: nothing is written outside the vault
import os
import re
import time

TSV = os.path.join("inbox", "url-resolved.tsv")
WIKI_DIRS = ("wiki/format/webpages", "wiki/format/repos", "wiki/format/papers",
             "wiki/format/videos", "wiki/format/images")
_TRACKING_RE = re.compile(r'[?&](utm_\w+|s|t|rcm|ref|usp|si|igsh|fbclid)=[^&]*')


def norm_url(url: str) -> str:
    """Lowercased, tracking parameters dropped, then trailing slashes, the
    order cleanCaptureUrl and wiki_page strip them in (so `p/?utm_source=x` and
    `p` are one URL)."""
    u = url.strip().lower()
    u = _TRACKING_RE.sub("", u)
    u = re.sub(r"[?&]$", "", u)
    return u.rstrip("/")


_FM_RE = re.compile(r"^---\s*\n(.*?)\n---", re.DOTALL)
# A frontmatter value: "double-quoted", 'single-quoted' or bare (an apostrophe
# inside a double-quoted URL is part of it: Hilbert's_paradox).
_VALUE = r"""(?:"([^"]*)"|'([^']*)'|(\S+))"""
# Enough of a page to hold its frontmatter (a summary can run long).
HEAD_CHARS = 20000


def _url_of(m) -> str | None:
    v = next((g for g in m.groups() if g is not None), "").strip()
    return v if re.match(r"https?://", v) else None


def page_urls(text: str) -> list[str]:
    """A page's own URLs: its frontmatter `url:` and a merged page's `urls:`
    list. Never a URL its summary or body merely mentions."""
    m = _FM_RE.match(text or "")
    if not m:
        return []
    out: list[str] = []
    in_list = False
    for line in m.group(1).split("\n"):
        if in_list:
            item = re.match(r'^\s+-\s*' + _VALUE + r'\s*$', line)
            if item and _url_of(item):
                out.append(_url_of(item))
                continue
            if line.startswith((" ", "\t")) and line.strip():
                continue
            in_list = False
        one = re.match(r'^url:\s*' + _VALUE + r'\s*$', line)
        if one and _url_of(one):
            out.append(_url_of(one))
        elif re.match(r"^urls:\s*$", line):
            in_list = True
    return out


_RAW_REF_RE = re.compile(r"raw/[^\s\"'|\]\[]*?([^/\s\"'|\]\[]+\.md)")


def raw_names_in(text: str) -> set[str]:
    """The raw file names (`<slug>.md`) a page's text links or lists:
    raw_path:, raw_paths:, [[raw/...|Local Copy]]. Exact names, so
    `ai-agents.md` is not found in `building-ai-agents.md`."""
    return set(_RAW_REF_RE.findall(text or ""))


def raw_source(text: str) -> str | None:
    """A raw's URL: its frontmatter `source:` (or legacy `url:`), else a
    `**URL:**` line."""
    m = _FM_RE.match(text or "")
    if m:
        for line in m.group(1).split("\n"):
            v = re.match(r'^(?:source|url):\s*' + _VALUE + r'\s*$', line)
            if v and _url_of(v):
                return _url_of(v)
    legacy = re.search(r"\*\*URL:\*\*\s*(https?://\S+)", text or "")
    return legacy.group(1) if legacy else None


def find_page_with_url(kb_root: str, url: str) -> str | None:
    """The name of the wiki page (anywhere under wiki/) whose own URLs include
    <url> (norm_url), else None. The dedup for kb add paths that check before
    capturing (the MCP kb_add, kb add-content)."""
    if not url:
        return None
    want = norm_url(url)
    for root_d, _dirs, files in os.walk(os.path.join(kb_root, "wiki")):
        for wf in sorted(files):
            if not wf.endswith(".md"):
                continue
            try:
                with open(os.path.join(root_d, wf), "r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(HEAD_CHARS)
            except OSError:
                continue
            if any(norm_url(u) == want for u in page_urls(head)):
                return wf[:-3]
    return None


def row_url(line: str) -> str | None:
    """The URL a url-resolved.tsv row is about: its third column."""
    parts = line.rstrip("\r\n").split("\t")
    return parts[2] if len(parts) >= 3 and parts[2].strip() else None


def is_url_row(line: str, url: str) -> bool:
    """True iff this row is about <url> (the same URL by norm_url), never a
    longer URL it is a prefix of or a row that only mentions it (12-15:
    capturing github.com/Example-Org dropped github.com/Example-Org/Widget)."""
    u = row_url(line)
    return u is not None and norm_url(u) == norm_url(url)


def append_row(kb_root: str, status: str, name: str, url: str) -> None:
    """Append `status<TAB>name<TAB>url<TAB>UTC timestamp`, the row shape every
    reader expects, on a line of its own."""
    tsv = os.path.join(kb_root, TSV)
    safe_write.makedirs(kb_root, os.path.dirname(tsv))
    lead = ""
    if os.path.isfile(tsv):
        with open(tsv, "rb") as fh:  # never glue a row onto an unterminated last line
            fh.seek(0, os.SEEK_END)
            if fh.tell():
                fh.seek(-1, os.SEEK_END)
                lead = "" if fh.read(1) == b"\n" else "\n"
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with safe_write.open_in(kb_root, tsv, "a", encoding="utf-8") as fh:
        fh.write(f"{lead}{status}\t{name}\t{url}\t{stamp}\n")


def _page_urls_of(path: str) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return page_urls(fh.read(HEAD_CHARS))
    except OSError:
        return []


def revive_removed(kb_root: str, only: list[str] | None = None) -> list[str]:
    """Append `captured` rows; return the page names revived. <only> limits it
    to these vault-relative wiki paths (undo's restored files)."""
    tsv = os.path.join(kb_root, TSV)
    if not os.path.isfile(tsv):
        return []
    pages: dict[str, tuple[str, str]] = {}  # norm url -> (page name, url as on the page)
    if only is not None:
        candidates = [os.path.join(kb_root, rel) for rel in only
                      if rel.startswith("wiki/") and rel.endswith(".md")]
    else:
        candidates = []
        for d in WIKI_DIRS:
            full = os.path.join(kb_root, d)
            if os.path.isdir(full):
                candidates += [os.path.join(full, f) for f in os.listdir(full) if f.endswith(".md")]
    for path in candidates:
        # url:, or each of a merged page's urls: (kb remove records them all)
        for url in (_page_urls_of(path) if os.path.isfile(path) else []):
            pages[norm_url(url)] = (os.path.basename(path)[:-3], url)
    if not pages:
        return []
    last: dict[str, str] = {}
    with open(tsv, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 3 and parts[0] and not parts[0].startswith(("#", "status")):
                last[norm_url(parts[2])] = parts[0]
    revived = [(n, pages[n]) for n in pages if last.get(n) == "removed"]
    if not revived:
        return []
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(tsv, "rb") as fh:  # never glue a row onto an unterminated last line
        fh.seek(0, os.SEEK_END)
        lead = ""
        if fh.tell():
            fh.seek(-1, os.SEEK_END)
            lead = "" if fh.read(1) == b"\n" else "\n"
    with safe_write.open_in(kb_root, tsv, "a", encoding="utf-8") as fh:
        fh.write(lead)
        for _n, (name, url) in sorted(revived, key=lambda x: x[1][0]):
            fh.write(f"captured\t{name}\t{url}\t{stamp}\n")
    return sorted({name for _n, (name, _u) in revived})  # a merged page once

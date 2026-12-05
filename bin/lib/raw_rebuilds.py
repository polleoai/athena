"""Raws that are a copy of their wiki page, not a capture (athena-26 lint #56).

When a page's raw is missing, lint #15e writes a stand-in raw from the wiki
page's own text so the page keeps a Local Copy, and says so once. The stand-in
then sits in raw/ as if it were the source: on 12-02 two X posts by @gengdaJ
held their own wiki summary instead of the tweet, found only by reading them.
Two shapes exist:

  labelled  frontmatter `capture_note: "rebuilt by kb lint ..."` (15e today)
  legacy    no frontmatter; "# <title>", "- **URL:** <url>",
            "- **Captured:** <date>", "## Content", then the wiki page's own
            frontmatter, whose raw_path names this very file (15e before
            frontmatter). The header alone is not enough: the plugin's
            browser capture wrote REAL raws with it before 2026-04-17.

  rebuilt_raws(kb) -> sorted [(raw rel path, source url)]
  is_rebuild(path) -> whether the file at `path` is a lint rebuild
"""
from __future__ import annotations

import os
import re

_NOTE = re.compile(r'^capture_note:\s*"?rebuilt by kb lint', re.M)
_SOURCE = re.compile(r'^source:\s*"?([^"\n]+?)"?\s*$', re.M)
_LEGACY = re.compile(r"\A# [^\n]+\n\n- \*\*URL:\*\* (\S+)\n- \*\*Captured:\*\* [^\n]*\n\n## Content\n")
_EMBEDDED_FM = re.compile(r"\A\n*---\n(.*?)\n---\n", re.S)
_EMBEDDED_RAW_PATH = re.compile(r'^raw_path:\s*"?([^"\n]+?)"?\s*$', re.M)
_EMBEDDED_URL = re.compile(r'^url:\s*"?([^"\n]+?)"?\s*$', re.M)
HEAD_BYTES = 8192  # one size for every reader: a page's frontmatter can pass 2 KB


def _which(text: str, name: str | None = None):
    """The source URL when `text` is a lint rebuild, else None. `name` is the
    file's name: a legacy rebuild's embedded raw_path must end with it."""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        fm = text[4:end] if end != -1 else ""
        if _NOTE.search(fm):
            m = _SOURCE.search(fm)
            return m.group(1).strip() if m else ""
        return None
    m = _LEGACY.match(text)
    if not m:
        return None
    fm = _EMBEDDED_FM.match(text[m.end():])
    if not fm:
        return None
    # The embedded page names this raw (raw_path), or the header's source (url):
    # 15e embedded the page's OLD raw_path, which may be empty or another name.
    rp = _EMBEDDED_RAW_PATH.search(fm.group(1))
    names_file = bool(rp) and (name is None or
                               os.path.basename(rp.group(1).strip().replace("\\", "/")) == name)
    u = _EMBEDDED_URL.search(fm.group(1))
    names_source = bool(u) and u.group(1).strip().rstrip("/").lower() == m.group(1).strip().rstrip("/").lower()
    return m.group(1) if (names_file or names_source) else None


def rebuilt_raws(kb: str) -> list[tuple[str, str]]:
    out = []
    for base, _dirs, files in os.walk(os.path.join(kb, "raw")):
        for f in files:
            if not f.endswith(".md") or f.startswith("_"):
                continue
            p = os.path.join(base, f)
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    head = fh.read(HEAD_BYTES)
            except OSError:
                continue
            url = _which(head, f)
            if url is not None:
                out.append((os.path.relpath(p, kb).replace("\\", "/"), url))
    return sorted(out)


def is_rebuild(path) -> bool:
    """A capture of the source may replace this raw (raw_writer, capture)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return _which(fh.read(HEAD_BYTES), os.path.basename(str(path))) is not None
    except OSError:
        return False

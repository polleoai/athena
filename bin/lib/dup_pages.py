"""Pages that collide by name, and X Articles captured twice (athena-26 lint #54, #55).

12-02: 20 pages shared 5 titles. 12 posts by one author were all "X: 逸尘"
(fixed at the source in x_title), 3 X Articles were each captured once by
their article link and once by the post that shared them, and a topic page
and a keyword page were both "Claude Code", so [[Claude Code]] could mean
either. Nothing reported any of it. These are report-only: which page keeps
the name, and whether two captures are one source, is the user's call
(`kb rename "<path>" --to ...`, `kb merge`).

  shared_names(kb)    -> [(name, [rel paths])]: live pages sharing a frontmatter
                         title, or a file name in different folders
  double_captures(kb) -> [(article rel page, post rel page)]: one X Article on
                         two pages, by its article link and by a sharing post
"""
from __future__ import annotations

import safe_write
import os
import re
from collections import defaultdict

_FM = re.compile(r"^---\s*\n(.*?)\n---", re.S)
_FIELD = re.compile(r'^(title|redirect|raw_path|merged_into|source):\s*"?(.*?)"?\s*$', re.M)
_RAW_PATHS = re.compile(r"^raw_paths:\s*\n((?:\s+-\s+.*\n?)+)", re.M)
_X_ARTICLE = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/(?:i|\w+)/article/\d+", re.I)
_X_POST = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/\w+/status/\d+", re.I)
_SKIP_FILES = {"_TEMPLATE.md", ".gitkeep"}


def _read_head(path: str, n: int = 4096) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(n)
    except OSError:
        return ""


def _fields(text: str) -> dict:
    m = _FM.match(text)
    if not m:
        return {}
    out = {k: v.strip() for k, v in _FIELD.findall(m.group(1))}
    rp = _RAW_PATHS.search(m.group(1) + "\n")
    if rp:
        out["raw_paths"] = [l.strip()[1:].strip().strip('"').strip("'") for l in rp.group(1).splitlines() if l.strip()]
    return out


def _live_pages(kb: str):
    for p in sorted(safe_write.vault_glob(kb).glob(os.path.join(kb, "wiki", "**", "*.md"), recursive=True)):
        # `_Contents.md` and the like are per-folder index files: one per folder by design.
        if os.path.basename(p) in _SKIP_FILES or os.path.basename(p).startswith("_") \
                or "/.kb-trash/" in p.replace("\\", "/"):
            continue
        f = _fields(_read_head(p))
        if f.get("redirect", "").lower() == "true":
            continue
        yield os.path.relpath(p, kb).replace("\\", "/"), f


def shared_names(kb: str) -> list[tuple[str, list[str]]]:
    by_title, by_stem = defaultdict(list), defaultdict(list)
    for rel, f in _live_pages(kb):
        t = f.get("title", "").strip()
        if t:
            by_title[t.casefold()].append((t, rel))
        stem = os.path.splitext(os.path.basename(rel))[0]
        by_stem[stem.casefold()].append((stem, rel))
    groups: dict[frozenset, tuple[str, list[str]]] = {}
    for table in (by_title, by_stem):
        for items in table.values():
            rels = sorted({r for _n, r in items})
            if len(rels) > 1:
                groups.setdefault(frozenset(rels), (items[0][0], rels))
    return sorted(groups.values(), key=lambda g: (g[0].casefold(), g[1]))


def _first_text_line(body: str) -> str:
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "![", "*", "-", ">", "|")) or s == "---":
            continue
        return re.sub(r"\s+", " ", s)
    return ""


def _raw_identity(kb: str, raw_rel: str):
    """(title, first text line, source) of a raw, or None."""
    p = safe_write.raw_source(kb, raw_rel)  # a page can name any file
    text = _read_head(p, 16384) if p else ""
    f = _fields(text)
    if not f or f.get("merged_into"):
        return None
    m = _FM.match(text)
    body = text[m.end():] if m else text
    h1 = re.search(r"^#\s+(.+)$", body, re.M)
    title = (h1.group(1) if h1 else f.get("title", "")).strip()
    return title, _first_text_line(body[h1.end():] if h1 else body), f.get("source", "")


def double_captures(kb: str) -> list[tuple[str, str]]:
    pages_of_raw = defaultdict(set)
    for rel, f in _live_pages(kb):
        for r in ([f["raw_path"]] if f.get("raw_path") else []) + f.get("raw_paths", []):
            pages_of_raw[r].add(rel)
    articles, posts = defaultdict(list), defaultdict(list)
    for raw_rel, pages in pages_of_raw.items():
        ident = _raw_identity(kb, raw_rel)
        if not ident or not ident[0] or not ident[1]:
            continue
        title, first, source = ident
        key = (title.casefold(), first)
        if _X_ARTICLE.match(source):
            articles[key].extend(pages)
        elif _X_POST.match(source):
            posts[key].extend(pages)
    out = set()
    for key, a_pages in articles.items():
        for a in a_pages:
            for p in posts.get(key, []):
                if a != p:
                    out.add((a, p))
    return sorted(out)

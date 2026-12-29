"""The `## Contents` list of a wiki page: its Local Copy's sections (athena-25).

A raw's ## and ### headings, each a link to that heading in the raw
(`[[raw/...md#Heading|Heading]]`), ### nested under its ##. One builder for
every writer (build_wiki_page, the digest regen, kb lint), so a page's list
is a pure function of its raw and never drifts between them.

  contents_section(raw_rel, raw_text) -> "## Contents\\n\\n- ...\\n" or ""
  replace_contents(body, section)     -> body with the list right after the
                                         Source · Local Copy line (or without it)
"""
from __future__ import annotations

import re

MIN_ENTRIES = 3
MAX_ENTRIES = 30
MAX_LENGTH = 1000  # signs: longer than that it is no heading anyone would list, and a row of brackets takes long
HEADING = "## Contents"

_ATX_START = re.compile(r" {0,3}(#{1,6})[ \t]+(?![ \t])")


def _atx(line):
    """(signs, text) of a heading. From the line's end by hand: a pattern would try every blank in the line."""
    m = _ATX_START.match(line)
    if not m:
        return None
    rest = line[m.end():].rstrip(" \t")
    bare = rest.rstrip("#")
    return m.group(1), bare.rstrip(" \t") if bare[-1:] in (" ", "\t") else rest


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_WIKILINK = re.compile(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]")


def _body(text: str) -> str:
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            nl = text.find("\n", end + 4)
            return text[nl + 1:] if nl != -1 else ""
    return text


def _label(raw: str) -> str:
    s = _WIKILINK.sub(lambda m: m.group(2) or m.group(1), raw)
    s = _MD_LINK.sub(lambda m: m.group(1), s)
    # Emphasis and code markers (a paper's "## **1. Introduction**") are styling, not text.
    s = re.sub(r"(\*\*|__|~~)(.+?)\1", r"\2", s)
    s = re.sub(r"(?<![\w*])[*_](?=\S)(.+?)(?<=\S)[*_](?![\w*])", r"\1", s)
    s = s.replace("`", "")
    s = re.sub(r"\s+", " ", s).strip().strip("*_").strip()
    # A label must not end the link or open another one.
    return s.replace("|", "｜").replace("[", "［").replace("]", "］")


def _target(written: str) -> str:
    """The link target for a heading: the heading AS WRITTEN, with [ ] | # ^
    as spaces. They would end or split a [[...]] link, and Obsidian's
    resolveSubpath matches a heading with them as spaces: on the 12-03 VM row
    (athena-25-vm-e0f62eec-r2, Debian and Windows) this form reached all 15
    fixture headings, while one built from the cleaned label missed
    '[Linked text](url) heading' and 'Nested [[Wiki Link|alias]]'."""
    return re.sub(r"\s+", " ", re.sub(r"[\[\]|#^]", " ", written)).strip()


def headings(raw_text: str) -> list[tuple[int, str]]:
    """(level, label) of the raw's ## and ### headings, outside code fences, first occurrence only."""
    return [(lvl, label) for lvl, _text, label in headings_as_written(raw_text)]


def headings_as_written(raw_text: str) -> list[tuple[int, str, str]]:
    """(level, heading text as written, label), as headings()."""
    out, seen = [], set()
    fence = None
    for line in _body(raw_text).splitlines():
        m = _FENCE.match(line)
        if m:
            mark = m.group(1)
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence) and not line.strip()[len(mark):].strip():
                fence = None
            continue
        if fence is not None:
            continue
        h = _atx(line)
        if not h or len(h[0]) not in (2, 3) or len(h[1]) > MAX_LENGTH:
            continue
        written = h[1].strip()
        label = _label(written)
        target = _target(written)
        if not label or not target or target in seen:
            continue
        seen.add(target)
        out.append((len(h[0]), written, label))
    return out


def contents_section(raw_rel: str, raw_text: str) -> str:
    raw_rel = raw_rel.replace("\\", "/")
    hs = [(lvl, written, label) for lvl, written, label in headings_as_written(raw_text)]
    if len(hs) > MAX_ENTRIES:
        hs = [h for h in hs if h[0] == 2]
    if len(hs) < MIN_ENTRIES:
        return ""
    more = 0
    if len(hs) > MAX_ENTRIES:
        more, hs = len(hs) - MAX_ENTRIES, hs[:MAX_ENTRIES]
    lines, have_h2 = [], False
    for level, written, label in hs:
        have_h2 = have_h2 or level == 2
        indent = "    " if level == 3 and have_h2 else ""
        lines.append(f"{indent}- [[{raw_rel}#{_target(written)}|{label}]]")
    if more:
        lines.append(f"- … {more} more sections in the [[{raw_rel}|Local Copy]]")
    return f"{HEADING}\n\n" + "\n".join(lines) + "\n"


_SOURCE_LINE = re.compile(r"^.*\|Local Copy\]\][^\n]*$", re.M)
# Exactly what contents_section writes, and nothing else: the heading, a blank
# line, then its own list lines. A removal takes this and only this, so it can
# never swallow a line it did not write (12-03: "to the next ## heading" took
# 156 pages' intro text on the backfill's second run).
# Our lines link a heading with a label ([[raw#Heading|Label]]) or say how
# many more there are; a list of plain [[Note]] links is someone else's.
_OUR_LINE = (r"(?:    )?- (?:\[\[[^\]\n|#]+#[^\]\n|]+\|[^\]\n]*\]\]"
             r"|… \d+ more sections in the \[\[[^\]\n|]+\|Local Copy\]\])")
_BLOCK = re.compile(r"^" + re.escape(HEADING) + r"\n\n(?:" + _OUR_LINE + r"\n)+\n?", re.M)
_ANY_HEADING = re.compile(r"^" + re.escape(HEADING) + r"[ \t]*$", re.M)
_NEXT_SECTION = re.compile(r"^## ", re.M)
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def fence_mask(lines):
    """For each line, whether it is inside (or opens/closes) a fenced code block,
    by CommonMark's rules: an opener's run of 3+ ` or ~ (a backtick opener's info
    string has no backtick, so "```ls```" is inline code), closed only by a run
    of the same character at least as long with nothing after it."""
    mask, fence = [], None
    for line in lines:
        m = _FENCE_OPEN.match(line)
        if fence is None:
            if m and not (m.group(1)[0] == '`' and '`' in line.strip()[len(m.group(1)):]):
                fence = m.group(1)
                mask.append(True)
                continue
            mask.append(False)
        else:
            mask.append(True)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                    and not line.strip()[len(m.group(1)):]:
                fence = None
    return mask


def _unfenced(pattern, text, offset, fenced_starts):
    """pattern's matches in text whose line (at text offset + offset in the
    whole body) is not in a code block (a "## " line in a
    fenced example placed the Contents block inside the user's code)."""
    return [m for m in pattern.finditer(text) if offset + m.start() not in fenced_starts]


def without_contents(body: str) -> str:
    """`body` with our Contents block taken out (for checks that read the top
    of a page, like lint #37's tag window): the same removal replace_contents uses."""
    return _BLOCK.sub("", body, count=1)


def replace_contents(body: str, section: str) -> str | None:
    """`body` (a page after its frontmatter) with `section` as its Contents
    block, or with the block removed when `section` is "". None when the page
    has no Source · Local Copy line.

    The block goes below any intro text, right before the first "## " heading
    after the Source line (at the end when there is none). Only the block this
    module writes is ever replaced or removed; a "## Contents" section with any
    other line in it is someone's, and the page comes back unchanged. A second
    run over the output changes nothing (athena-25, after the 12-03 backfill).
    """
    m = _SOURCE_LINE.search(body)
    if not m:
        return None
    head, rest = body[:m.end()], body[m.end():]
    starts, pos = [], 0
    lines = body.split("\n")
    for line in lines:
        starts.append(pos)
        pos += len(line) + 1
    fenced = {s for s, f in zip(starts, fence_mask(lines)) if f}
    headings = _unfenced(_ANY_HEADING, rest, m.end(), fenced)
    if len(headings) > 1:
        return body  # two Contents sections: not ours to untangle
    if headings:
        b = _BLOCK.match(rest, headings[0].start())
        if not b:
            return body  # a Contents section of someone else's shape
        runs_to_heading = rest[b.end():].lstrip("\n")[:3] in ("## ", "")
        right_under_source = not rest[:b.start()].strip()
        # Text under our list: either the 12-03 first-run placement (the block
        # right under the Source line, the page's intro below it), which moves,
        # or a note someone wrote under the list, which is theirs: leave it.
        # The old placement ends on a blank line; a list that stops mid-run (a
        # note or a foreign line inside it) is someone's edit (review, 12-03).
        if not runs_to_heading and not (right_under_source and b.group(0).endswith("\n\n")):
            return body
        # The span is exactly what an insertion adds, so removing it restores
        # the page as it was, blank lines included.
        rest = rest[:b.start()] + rest[b.end():]
        cut = b.end() - b.start()
        fenced = {s - cut if s >= m.end() + b.end() else s for s in fenced}
    if not section:
        return head + rest if headings else body
    block = section.rstrip("\n") + "\n\n"
    nxts = _unfenced(_NEXT_SECTION, rest, m.end(), fenced)
    nxt = nxts[0] if nxts else None
    if nxt:
        out = head + rest[:nxt.start()] + block + rest[nxt.start():]
    else:
        tail = rest.rstrip("\n")
        out = head + tail + "\n\n" + block
    return out if out != body else body

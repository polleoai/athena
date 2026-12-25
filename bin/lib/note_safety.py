"""Untrusted captured text -> note text that stays text (#248).

Athena writes captured metadata (titles, authors, channels, descriptions, tweet
text) into notes itself, so arcus's escaping (arcus#23/#24) never reaches it.
Every such value goes through here:

  md_text(s)   one-line body text (a heading, a `- **Label:** value` line)
  md_block(s)  multi-line body text, line structure kept
  yaml_str(s)  a frontmatter value: a quoted scalar from a real serializer
  defuse(s, vault)  whole captured text that keeps its formatting: only what Dataview
               would run is made plain (its JavaScript and query blocks, its inline queries)
  yaml_inner   the same without the surrounding quotes, for `key: "{...}"`

The body rules are arcus's escape_md_text (providers/_shared/markdown_text.py
at e8b1307), plus Dataview inline fields (`key::`), which Dataview reads from
the raw text whatever the markdown escaping.
"""
from __future__ import annotations

import bisect
import json
import os
import re

_ENTITY_START = re.compile(r"&(?=#?[A-Za-z0-9]+;)")
_FENCE_LINE = re.compile(r"^((?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*)(`{3,}|~{3,})", re.M)
_LINE_BREAKS = re.compile(r"[\r\n\u0085\u2028\u2029]+")
_UNESCAPE = re.compile(r"\\([\\\[\]`~:])|&(lt|gt|amp);")
_UNESCAPED = {"lt": "<", "gt": ">", "amp": "&"}


def _escape_line(s: str) -> str:
    # "\" first, so no source backslash can undo an escape. "`": no code span,
    # so no inline query and no backtick fence. "~": no tilde fence. "&" only
    # where it would start an entity. "<": no tag, autolink or Templater (which
    # ignores markdown escapes). "[" "]": no link, embed or wikilink. "::": no
    # Dataview inline field. A line that would still open a fence is escaped.
    s = s.replace("\\", "\\\\").replace("`", "\\`").replace("~", "\\~")
    s = _ENTITY_START.sub("&amp;", s)
    s = s.replace("<", "&lt;").replace("[", "\\[").replace("]", "\\]")
    s = re.sub(r":(?=:)", r":\\", s)
    return _FENCE_LINE.sub(r"\1\\\2", s)


def md_text(s) -> str:
    """Captured text for one line of a note: shows exactly that text."""
    if s is None:
        return ""
    return _escape_line(_LINE_BREAKS.sub(" ", str(s)).strip())


def md_block(s) -> str:
    """Captured multi-line text for a note's body: every line escaped."""
    if s is None:
        return ""
    text = str(s).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\u0085\u2028\u2029]", "\n", text)
    return "\n".join(_escape_line(ln) for ln in text.split("\n"))


# ── defuse: Dataview runs code from any note. Captured text keeps its formatting, so instead of
# escaping it all, what would run is made a plain code sample. Other plugins that run code from
# notes aren't covered. The JS twin is scripts/lib/note-safety.js; tests/dataview-cases.json
# holds both to the same output.
_ZW = "\u200b"  # not a space for JavaScript's trim(), so a span starting with it is no query
_SP = " \t\r\n\f\v\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"  # what trim() removes
_FENCE_RUN = re.compile(r"((?<!`)`{3,}|(?<!~)~{3,})([ \t{.]*)([^" + _SP + r"`~{}]{1,200})")
_LINE_REST = re.compile(r"[^\r\n`]*")
_CODE_TAG = re.compile(r"<(/?)(code|pre)(?=[ \t\r\n\f\v/>]|\Z)", re.I)
_TAG_END = re.compile(r"""(?:[^<>"']|"[^"]*"|'[^']*')*>""")
_ENTITY = re.compile(r"&(?:#x([0-9a-f]{1,6})|#([0-9]{1,7})|([a-z][a-z0-9]*));?", re.I | re.A)
_NAMED = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'", "nbsp": "\u00a0", "dollar": "$", "equals": "="}
_UNKNOWN = "\ue000"  # an entity whose character isn't known here: taken for the worst
_dataview_names: dict = {}


def _entities(s):
    def one(m):
        if m.group(3):
            return _NAMED.get(m.group(3), _UNKNOWN)
        n = int(m.group(1), 16) if m.group(1) else int(m.group(2))
        return chr(n) if 0 < n <= 0x10FFFF and not 0xD800 <= n <= 0xDFFF else ""
    return _ENTITY.sub(one, s)


def dataview_names(vault=None):
    """(block keywords, inline JavaScript prefixes, inline query prefixes): Dataview's own, plus
    the ones the vault's Dataview settings name."""
    key = os.fspath(vault) if vault else ""
    if key not in _dataview_names:
        words, js, query = {"dataviewjs", "dataview"}, {"$="}, {"="}
        try:
            with open(os.path.join(key, ".obsidian", "plugins", "dataview", "data.json"), encoding="utf-8") as fh:
                own = json.load(fh) if key else {}
            for field, names in (("dataviewJsKeyword", words), ("inlineJsQueryPrefix", js), ("inlineQueryPrefix", query)):
                v = own.get(field)
                if isinstance(v, str) and v.strip():
                    names.add(v.strip().lower() if names is words else v.strip())
        except (OSError, ValueError, AttributeError):
            pass
        _dataview_names[key] = (words, tuple(sorted(js)), tuple(sorted(query)))
    return _dataview_names[key]


def _openers(text, a, b, escapes):
    """Where a code span's content starts in text[a:b], pairing runs of backticks as Markdown does."""
    runs = [m for m in re.finditer("`+", text[a:b])]
    later: dict = {}
    for n, m in enumerate(runs):
        later.setdefault(len(m.group()), []).append(n)
    out, n = set(), 0
    while n < len(runs):
        m = runs[n]
        size = len(m.group())
        if escapes and m.start() and text[a + m.start() - 1] == "\\":
            size -= 1  # the first one is an ordinary character
        ends = later.get(size, [])
        k = bisect.bisect_right(ends, n)
        if size and k < len(ends):
            out.add(a + m.end())
            n = ends[k] + 1
        else:
            n += 1
    return out


def defuse(text, vault=None):
    """`text` with nothing left in it that Dataview would run. Words, formatting and other code stay;
    where a query could start, an invisible character goes in front of it."""
    if not text or not ("`" in text or "~~~" in text or "<" in text):
        return text
    words, js, query = dataview_names(vault)

    def fence(m):
        word = _entities(m.group(3)).replace("\\", "").strip("\"'").lower()
        if word not in words and _UNKNOWN not in word:
            return m.group(0)
        after = _LINE_REST.match(m.string, m.end()).end()
        if m.group(1)[0] == "`" and m.string[after:after + 1] == "`":
            return m.group(0)  # `` ```dataview``` `` on one line is a code span, not a block
        return m.group(1) + m.group(2) + "text"
    text = _FENCE_RUN.sub(fence, text)

    starts = "|".join(re.escape(p) for p in sorted(js + query, key=lambda p: (-len(p), p)))
    at, hits = set(), []
    for m in re.finditer("`([" + _SP + ">]*)(" + starts + ")", text):
        gap = m.group(1)
        if ">" in gap and "\n" not in gap[:gap.index(">")]:
            continue  # "`>= 3`"; a quote's ">" follows a new line
        # JavaScript: whichever way the backticks pair up. A query only reads the vault, and
        # "`a`= 3" is ordinary text: only where a span starts, below.
        (at.add if m.group(2) in js else hits.append)(m.start() + 1)
    if hits:
        scopes = set()
        for n, piece in enumerate((r"\n[ \t>]*(?=\n)", r"\n", r"[\n|]")):  # a paragraph, a line, a table cell
            edges = [0] + [m.end() for m in re.finditer(piece, text)] + [len(text) + 1]
            for h in hits:
                k = bisect.bisect_left(edges, h) - 1
                scopes.add((edges[k], min(edges[k + 1], len(text)), n == 0))
        span = set()
        for a, b, paragraph in scopes:
            if paragraph and "<" in text[a:b]:  # a backtick in a tag pairs with none: any may start one
                last = text.rfind("`", a, b)
                span.update(hits[bisect.bisect_right(hits, a):bisect.bisect_right(hits, last)])
            else:
                span |= _openers(text, a, b, True) | _openers(text, a, b, False)
        at |= span & set(hits)

    edits, tags = [], list(_CODE_TAG.finditer(text))
    for n, m in enumerate(tags):
        if m.group(1):
            continue
        end = _TAG_END.match(text[m.end():m.end() + 600]) if len(tags) <= 20000 else None
        if not end:  # no tag as far as one can tell: made none
            edits.append((m.start() + 1, m.start() + 1, _ZW))
            continue
        past = m.end() + end.end()
        tag = _entities(text[m.start():past]).lower()
        if any(re.search(r"(?<![\w-])(?:language-|lang-)?" + re.escape(w) + r"(?![\w-])", tag, re.A) for w in words):
            edits.append((m.start(), past, "<pre>" if tag.startswith("<pre") else "<code>"))
        if m.group(2).lower() == "pre" or text[past:past + 1] == _ZW:
            continue  # Dataview reads code elements; and one done before
        # What the page will show in it can't be told exactly (tags in tags, comments, Markdown
        # marks): with any tag in it, or a prefix anywhere, it is no query.
        k = n + 1
        while k < len(tags) and tags[k].start() < past:  # the word in an attribute of this tag
            k += 1
        inner = text[past:tags[k].start() if k < len(tags) else len(text)]
        shown = _entities(inner.replace("\\", ""))
        if "<" in inner or _UNKNOWN in shown or any(p in shown for p in js + query) or k == len(tags) or not (tags[k].group(1) and tags[k].group(2).lower() == "code"):
            at.add(past)
    if not at and not edits:
        return text
    edits = sorted(edits + [(p, p, _ZW) for p in at], key=lambda e: (e[0], e[1]))
    out, last = [], 0
    for a, b, new in edits:
        out += [text[last:a], new]
        last = max(last, b)
    return "".join(out) + text[last:]


def unescape_md_text(s: str) -> str:
    """Undo md_text, for plain-text uses of a heading (a title read back)."""
    return _UNESCAPE.sub(lambda m: m.group(1) or _UNESCAPED[m.group(2)], s)


def fm_value(text, key):
    """A frontmatter value as YAML reads it, from a note's text or the first
    bytes of it, or None when the key is absent.

    Writers escape quotes and backslashes (yaml_str), so a reader that stops at
    the first quote reads `"a \\"b\\" c"` as `a \\`. Whole frontmatter: parsed with
    YAML. A head cut before the closing --- (or not YAML): the key's own line,
    a double-quoted value decoded as yaml_str wrote it.
    """
    if not text or not text.startswith("---"):
        return None
    m = re.match(r"^---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, re.DOTALL)
    if m:
        try:
            import yaml  # type: ignore
            d = yaml.safe_load(m.group(1))
        except Exception:
            d = None
        if isinstance(d, dict):
            v = d.get(key)
            return None if v is None else (v if isinstance(v, str) else str(v))
    part = m.group(1) if m else text.split("\n", 1)[-1]
    lm = re.search(r"^" + re.escape(key) + r":[ \t]*(.*?)[ \t]*\r?$", part, re.MULTILINE)
    if not lm or not lm.group(1):
        return None
    raw = lm.group(1)
    if raw.startswith('"'):
        q = re.match(r'"((?:[^"\\]|\\.)*)"', raw)
        if not q:  # the head cuts the value: decode what is there
            part = re.match(r'"((?:[^"\\]|\\.)*)', raw).group(1)
            try:
                return json.loads('"' + part + '"')
            except ValueError:
                return part
        try:
            return json.loads('"' + q.group(1) + '"')
        except ValueError:
            return q.group(1)
    if len(raw) >= 2 and raw[0] == raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    return raw


def yaml_str(s) -> str:
    """A frontmatter value as a double-quoted YAML scalar on one physical line.

    JSON's string form is valid YAML: quotes, backslashes and control
    characters (newlines included) come out escaped, so no value can end the
    frontmatter or start a key. YAML's other line breaks (U+0085, U+2028,
    U+2029) are escaped too. "<%" is written "<\\u0025" and "`" "\\u0060": the
    same value once parsed, but the file text holds no Templater command and
    no code span for a plugin that scans raw text (Templater, Dataview).
    """
    out = json.dumps("" if s is None else str(s), ensure_ascii=False)
    for ch in ("\u0085", "\u2028", "\u2029"):
        out = out.replace(ch, "\\u%04x" % ord(ch))
    return out.replace("<%", "<\\u0025").replace("`", "\\u0060")


def yaml_inner(s) -> str:
    """yaml_str without its quotes, for an existing `key: "{...}"` template."""
    return yaml_str(s)[1:-1]


def related_item(name) -> str:
    """One `related:` list line for a page, `  - "[[name]]"`, the name serialized.
    For an ordinary name this is the line athena always wrote, so matchers that
    remove the plain form still find it; related_forms() gives both."""
    return "  - " + yaml_str(f"[[{name}]]")


def related_forms(name) -> tuple[str, ...]:
    """Every way a `related:` line for `name` may be written: the serialized
    form, and the raw f-string form athena wrote before #248."""
    raw = f'  - "[[{name}]]"'  # trusted: the pre-#248 form, matched, never written
    ser = related_item(name)
    return (ser,) if ser == raw else (ser, raw)


def list_item(s) -> str:
    """One quoted list line, `  - "value"`, the value serialized."""
    return "  - " + yaml_str(s)

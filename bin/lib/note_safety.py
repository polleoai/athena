"""Untrusted captured text -> note text that stays text (#248).

Athena writes captured metadata (titles, authors, channels, descriptions, tweet
text) into notes itself, so arcus's escaping (arcus#23/#24) never reaches it.
Every such value goes through here:

  md_text(s)   one-line body text (a heading, a `- **Label:** value` line)
  md_block(s)  multi-line body text, line structure kept
  yaml_str(s)  a frontmatter value: a quoted scalar from a real serializer
  yaml_inner   the same without the surrounding quotes, for `key: "{...}"`

The body rules are arcus's escape_md_text (providers/_shared/markdown_text.py
at e8b1307), plus Dataview inline fields (`key::`), which Dataview reads from
the raw text whatever the markdown escaping.
"""
from __future__ import annotations

import json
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


def unescape_md_text(s: str) -> str:
    """Undo md_text, for plain-text uses of a heading (a title read back)."""
    return _UNESCAPE.sub(lambda m: m.group(1) or _UNESCAPED[m.group(2)], s)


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

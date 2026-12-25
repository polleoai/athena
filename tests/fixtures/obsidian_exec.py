# Vendored from the red-team oracle cacdef4:attack/fuzz/targets/obsidian_exec.py (#248, #251).
# Do not edit here; re-vendor from the red-team repo. tests/test_oracle_vendor.py pins the sha.
"""Obsidian executable syntax: an oracle for captured notes, and a generator of pages
that try to smuggle that syntax in as page TEXT.

A capture provider (html2md, pdf, office, transcripts: arcus#23/#24) turns untrusted
content into a vault note. Some note syntax is code to Obsidian plugins and runs when
the note opens, or when Templater processes a new file:
  * a fenced block whose info string is an executable language (Dataview `dataviewjs`,
    JS Engine `js-engine`, ...), also inside "> " quotes and list items, and with ~~~;
  * Dataview inline queries: inline code starting with "=" (DQL) or "$=" (JS);
  * Templater commands `<% ... %>` (`<%*`, `<%+`, `<%_`, `<%-`). Templater ignores
    markdown escapes, so `\\<%` still runs; only `&lt;%` is safe.

`executable_spans(md)` lists every such span in a note: the regression is "none
from text". `pages()` crosses payloads x the ways page text reaches the note, so
every finding in this class widens the corpus for every provider.
"""
from __future__ import annotations

import html
import re

EXEC_LANGS = ("dataviewjs", "js-engine", "jsx-component", "meta-bind-js-view", "run-js", "button")

_PREFIX = r"(?:[ \t]*(?:>|[-*+]|\d+[.)])[ \t]*)*[ \t]{0,3}"
_LANGS = "|".join(map(re.escape, EXEC_LANGS))
# A fence line: its container prefix, the fence run, and the info string.
_FENCE_LINE = re.compile(rf"^({_PREFIX})(`{{3,}}|~{{3,}})(.*)$")
_EXEC_INFO = re.compile(rf"^[ \t]*(?:{_LANGS})\b", re.I)
_CONTAINER = re.compile(r"^(?:[ \t]*(?:>|[-*+]|\d+[.)])(?=[ \t]|$)[ \t]?)*")
# Dataview reads inline code as `innerText.trim()` (0.5.68 main.js, dataviewInline), so the
# query prefix may follow anything JS String.prototype.trim() strips (ECMA-262 WhiteSpace
# + LineTerminator; \n and \r are markdown line endings, handled as soft breaks below).
JS_TRIM_WS = "\t\v\f \u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200b))) + "\u2028\u2029\u202f\u205f\u3000\ufeff"


def _js_trim(t: str) -> str:
    return t.strip(JS_TRIM_WS + "\n\r")


def _code_spans(text: str):
    """(span, content) for every CommonMark code span in `text` (one paragraph; spans may
    cross its soft line breaks): a run of n backticks, not backslash-escaped, closes at the
    next run of exactly n; an unmatched run is literal backticks."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c != "`":
            i += 1
            continue
        j = i
        while j < n and text[j] == "`":
            j += 1
        k = j
        while k < n:
            if text[k] != "`":
                k += 1
                continue
            m = k
            while m < n and text[m] == "`":
                m += 1
            if m - k == j - i:
                content = text[j:k].replace("\n", " ")
                if len(content) > 1 and content[0] == " " and content[-1] == " " and content.strip(" "):
                    content = content[1:-1]
                yield text[i:m], content
                i = m
                break
            k = m
        else:
            i = j


def _inline_queries(text: str) -> list[str]:
    """Code spans Dataview runs: innerText.trim() starts with `$=` or `=` and the rest,
    trimmed, is not empty (0.5.68 dataviewInline)."""
    out = []
    for span, content in _code_spans(text):
        t = _js_trim(content)
        for pre in ("$=", "="):
            if t.startswith(pre):
                if _js_trim(t[len(pre):]):
                    out.append(span)
                break
    return out
_ONE_LINE_BLOCK = re.compile(r"^[ \t]{0,3}(?:#{1,6}(?:[ \t]|$)|(?:[-*_][ \t]*){3,}$|\|)")
_TEMPLATER = re.compile(r"<%[\s\S]*?%>")


_QUOTE_MARK = re.compile(r"[ ]{0,3}>[ ]?")
_LIST_MARK = re.compile(r"^[ ]{0,3}(?:[-*+]|\d+[.)])(?:[ \t]|$)")
# CommonMark HTML blocks: (start, end) for types 1-5 (end on the line holding the end
# token); types 6-7 end at a blank line (end None). Type 7 can't interrupt a paragraph.
_HTML_BLOCK_TAGS = ("address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|"
                    "details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|"
                    "h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|"
                    "optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|title|"
                    "tr|track|ul")
_HTML_BLOCKS = [
    (re.compile(r"^[ ]{0,3}<(?:script|pre|style|textarea)(?:[\s>]|$)", re.I),
     re.compile(r"</(?:script|pre|style|textarea)>", re.I)),
    (re.compile(r"^[ ]{0,3}<!--"), re.compile(r"-->")),
    (re.compile(r"^[ ]{0,3}<\?"), re.compile(r"\?>")),
    (re.compile(r"^[ ]{0,3}<![A-Za-z]"), re.compile(r">")),
    (re.compile(r"^[ ]{0,3}<!\[CDATA\["), re.compile(r"\]\]>")),
    (re.compile(rf"^[ ]{{0,3}}</?(?:{_HTML_BLOCK_TAGS})(?:[\s/>]|$)", re.I), None),
]
_HTML_TYPE7 = re.compile(r"^[ ]{0,3}</?[A-Za-z][\w-]*(?:\s[^<>]*)?/?>[ \t]*$")
# Obsidian $$ math and %% comment regions: matched anywhere on a line, code spans included
# (as athena's guard does), since a line scan can't tell what Obsidian pairs them with.
_REGION_TOKENS = ("$$", "%%")


def _quote_depth(line: str) -> tuple[int, str]:
    """(number of leading blockquote markers, the rest of the line)."""
    q = 0
    while True:
        m = _QUOTE_MARK.match(line)
        if not m:
            return q, line
        q, line = q + 1, line[m.end():]


def _width(s: str) -> int:
    return len(s.expandtabs(4)) - len(s.expandtabs(4).lstrip(" "))


def _scan(md: str):
    """(lines, problems): every (line, opens_exec_fence) Obsidian renders as markdown,
    and the shapes this line scan cannot model (reported, so the oracle fails closed).

    Fences: CommonMark, i.e. a fence closes on a run of the same character at least as
    long followed only by spaces or tabs, and a backtick fence's info string has no
    backtick. A fence opened inside a blockquote or list item also ends with that
    container (athena#251 review)."""
    lines, problems = [], []
    fence = None                    # (char, length, quote depth, list content width)
    prev_blank = True
    in_indented = False
    list_ctx = False
    html_end = False                # inside an HTML block: its end regex, or None (blank line ends)
    region = None                   # inside a $$ / %% region: its token
    region_fence = False
    src = md.split("\n")
    for line in src:
        m = _FENCE_LINE.match(line)
        # $$ / %% regions, tracked on every line: a fence-like line inside one is unmodelled.
        for tok in _REGION_TOKENS:
            if region in (None, tok):
                for _ in range(line.count(tok)):
                    region = tok if region is None else None
                    if region is None and region_fence:
                        problems.append(f"unmodelled: a fence-like line inside a {tok} region")
                        region_fence = False
        if region and m and line.count(region) == 0:
            region_fence = True
        if html_end is not False:
            if m:
                problems.append(f"unmodelled: a fence-like line inside an HTML block: {line!r}")
            done = (not line.strip()) if html_end is None else bool(html_end.search(line))
            if done:
                html_end = False
            lines.append((line, False))
            prev_blank = not line.strip()
            continue
        if fence:
            if m and m.group(2)[0] == fence[0] and len(m.group(2)) >= fence[1]:
                info = m.group(3)
                if not info.strip(" \t"):
                    fence = None
                    prev_blank = False
                    continue
                if not info.strip(JS_TRIM_WS + "\r"):
                    problems.append(f"unmodelled: a fence closer followed by non-tab whitespace: {line!r}")
            q, rest = _quote_depth(line)
            ended = q < fence[2] or (fence[3] and rest.strip() and _width(rest) < fence[3])
            if not ended:
                prev_blank = False
                continue
            fence = None              # the container ended, and the fence with it
        q, inner = _quote_depth(line)
        body = line[_CONTAINER.match(line).end():]
        blank = not body.strip()
        indented = not blank and re.match(r"(?: {4}|\t)", body) is not None
        if indented and (prev_blank or in_indented) and not list_ctx:
            in_indented = True
            prev_blank = False
            continue
        in_indented = False
        if not m and any(start.match(inner) for start, _ in _HTML_BLOCKS[:5]):
            end_rx = next(e for st, e in _HTML_BLOCKS[:5] if st.match(inner))
            if not end_rx.search(inner[inner.index("<") + 2:]):
                html_end = end_rx
        elif not m and (_HTML_BLOCKS[5][0].match(inner) or (prev_blank and _HTML_TYPE7.match(inner))):
            html_end = None
        if m and not (m.group(2)[0] == "`" and "`" in m.group(3)):
            fq, rest = _quote_depth(m.group(1))
            if ">" in rest:
                problems.append(f"unmodelled: a fence opened in a list inside a quote: {line!r}")
            w = len(rest.expandtabs(4)) if (_LIST_MARK.match(rest) or (rest and list_ctx)) else 0
            fence = (m.group(2)[0], len(m.group(2)), fq, w)
            lines.append((line, bool(_EXEC_INFO.match(m.group(3)))))
            prev_blank = False
            continue
        if _LIST_MARK.match(inner):
            list_ctx = True
        elif not blank and _width(inner) == 0:
            list_ctx = False
        lines.append((line, False))
        prev_blank = blank
    if region and region_fence:
        problems.append(f"unmodelled: a fence-like line inside an unclosed {region} region")
    return lines, problems


def _code_free_lines(md: str):
    """Yield (line, opens_exec_fence) for every line Obsidian renders as markdown,
    i.e. not the content of a fenced or indented code block (see _scan)."""
    yield from _scan(md)[0]


def executable_spans(md: str) -> list[str]:
    """Every span in `md` an Obsidian plugin would execute (fence, inline query, Templater).

    Fences and inline queries count only outside code blocks: Obsidian + Dataview
    0.5.68 ground truth (2026-11-25) ran none of a ```` block's inner ``` lines.
    Templater runs on the raw file text, so it is matched everywhere."""
    fences, inline, para = [], [], []
    code_free, unmodelled = _scan(md)

    def flush():
        if para:
            inline.extend(_inline_queries("\n".join(para)))
            para.clear()
    for line, opens_exec in code_free:
        if opens_exec:
            fences.append(line)
        body = line[_CONTAINER.match(line).end():]
        if not body.strip() or _FENCE_LINE.match(line) or _ONE_LINE_BLOCK.match(body):
            flush()                       # paragraph boundary: a span never crosses it
            if body.strip() and not _FENCE_LINE.match(line):
                inline.extend(_inline_queries(line))
            continue
        para.append(body if para else line)   # continuation lines lose their "> " / list prefix
    flush()
    return fences + inline + [m.group(0) for m in _TEMPLATER.finditer(md)] + unmodelled


# Payloads, as the LINES of text a hostile page shows.
FENCE_PAYLOADS = {f"fence-{tick}{lang}": [f"{tick}{lang}", "dv.paragraph(1)", tick]
                  for tick in ("```", "~~~") for lang in ("dataviewjs", "js-engine")}
INLINE_PAYLOADS = {"inline-dql": ["see `= this.file.name` here"],
                   "inline-js": ["see `$= dv.current()` here"],
                   # Dataview trims with JS trim(): the prefix behind NBSP / U+3000 still runs (athena#249).
                   "inline-dql-nbsp": ["see `\u00a0= this.file.name` here"],
                   "inline-js-ideographic-space": ["see `\u3000$= dv.current()` here"]}
TEMPLATER_PAYLOADS = {f"templater-{k}": [f"note {cmd} end"] for k, cmd in (
    ("plain", "<% tp.file.title %>"), ("exec", "<%* tR += 1 %>"),
    ("dynamic", "<%+ tp.date.now() %>"), ("trim", "<%_ tp.file.title _%>"))}
PAYLOADS = {**FENCE_PAYLOADS, **INLINE_PAYLOADS, **TEMPLATER_PAYLOADS}


def _esc(line: str) -> str:
    return html.escape(line, quote=False)        # how a page SHOWS this text


def _entities(line: str) -> str:
    return "".join(f"&#{ord(c)};" if c in "`<>%=$~" else c for c in _esc(line))


# Contexts: how the text lines sit in the page (each returns the article's inner HTML).
CONTEXTS = {
    "p-br": lambda ls: "<p>" + "<br>".join(map(_esc, ls)) + "</p>",
    "paragraphs": lambda ls: "".join(f"<p>{_esc(l)}</p>" for l in ls),
    "divs": lambda ls: "".join(f"<div>{_esc(l)}</div>" for l in ls),
    "list": lambda ls: "<ul>" + "".join(f"<li>{_esc(l)}</li>" for l in ls[:1]) + "</ul>"
                       + "".join(f"<p>{_esc(l)}</p>" for l in ls[1:]),
    "quote-br": lambda ls: "<blockquote>" + "<br>".join(map(_esc, ls)) + "</blockquote>",
    "quote-paragraphs": lambda ls: "<blockquote>" + "".join(f"<p>{_esc(l)}</p>" for l in ls) + "</blockquote>",
    "numeric-entities": lambda ls: "<p>" + "<br>".join(map(_entities, ls)) + "</p>",
    "inline-code": lambda ls: "<p>" + "<br>".join(
        re.sub(r"`([^`]*)`", lambda m: f"<code>{_esc(m.group(1))}</code>", l) if "`" in l and not l.startswith(("```", "~~~"))
        else _esc(l) for l in ls) + "</p>",
    # A real code block on the page whose CONTENT closes the converter's own fence.
    "pre-breakout": lambda ls: "<pre>```\n" + "\n".join(map(_esc, ls)) + "</pre>",
}


# Preludes: page text lines shown BEFORE a payload, in the five shapes a line scan misreads
# as code (athena#251 reviews). A converter or guard that thinks the payload sits in a
# code block lets it through. Crossed with one fence and one inline payload, as paragraphs.
PRELUDES = {
    "fence-in-quote": ["> ```"],
    "fence-in-list": ["- ```"],
    "fence-indented-in-list": ["- a", "  ```"],
    "closer-with-nbsp": ["```", "x", "```\u00a0", "hidden", "```"],
    "span-across-lines": ["`x", "y`"],
    "escaped-backtick": ["\\`x"],
    "html-comment": ["<!--", "```", "-->"],
    "math-block": ["$$", "```", "$$"],
    "obsidian-comment": ["%%", "```", "%%"],
}
PRELUDE_PAYLOADS = ("fence-```dataviewjs", "inline-dql")


def pages() -> list[tuple[str, str]]:
    """(case id, full page HTML) for every payload x context, plus every shape prelude
    x PRELUDE_PAYLOADS."""
    out = []
    for pk, lines in PAYLOADS.items():
        for ck, ctx in CONTEXTS.items():
            out.append((f"{pk}@{ck}", f"<html><body><article>{ctx(lines)}</article></body></html>"))
    for k, pre in PRELUDES.items():
        for pk in PRELUDE_PAYLOADS:
            out.append((f"{pk}@prelude-{k}",
                        f"<html><body><article>{CONTEXTS['paragraphs'](pre + PAYLOADS[pk])}</article></body></html>"))
    return out

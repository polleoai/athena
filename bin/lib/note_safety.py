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

import html
import json
import os
import re
import secrets
from bisect import bisect_left, bisect_right
from collections import Counter
from functools import lru_cache
from itertools import accumulate, chain

_ENTITY_START = re.compile(r"&(?=#?[A-Za-z0-9]+;)")
_FENCE_LINE = re.compile(r"^((?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*)(`{3,}|~{3,})", re.M)
_LINE_BREAKS = re.compile(r"[\r\n\u0085\u2028\u2029]+")
_UNESCAPE = re.compile(r"(?<=:)\u200b(?=\\?:)|\\([\\\[\]`~:$])|&(lt|gt|amp);(?:(?<=&lt;)\u200b(?=%))?")
_UNESCAPED = {"lt": "<", "gt": ">", "amp": "&"}
# Templater runs what stands after "<%" in a note's raw text, code samples and properties included,
# and "<%+" also in the text as it is shown: there "&lt;%" and "<\\%" are the same two signs (and so are
# more backslashes, once Dataview has read the text as a field and drawn it). One
# zero-width space goes between them, however they are written, in place of any other invisible
# character: a reader sees "<%", and no step that decodes or rewrites brings the pair back.
_TEMPLATER = re.compile("(<|&(?:lt|#0*60|#x0*3c);?|#(?:lt|0*60|x0*3c);)[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f"
                        "\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\U000e0000-\U000e0fff]*(\\\\*%|[&]?#(?:0*37|x0*25|percnt);|&(?:percnt;|#0*37(?![0-9]);?|#x0*25(?![0-9a-f]);?)|<(?=[/a-z!?]))", re.I)  # a comment, or a tag without its other half, is gone when it is drawn


def no_templater(s: str) -> str:
    """A tag or comment right behind the "<" can be gone when the page is drawn, so that counts as well: always, in code too.
    Each exception for honest shell code (`cat <<EOF`) let a page run a command where we saw a code block and Obsidian none."""
    return _TEMPLATER.sub("\\1\u200b\\2", s)


def _no_nought(s):
    """The character 0 goes when a browser reads a page, and what stood on both sides of it touches: U+FFFD, as HTML has it."""
    return s.replace("\0", "\ufffd")


def _escape_line(s: str) -> str:
    # "\" first, so no source backslash can undo an escape. "`": no code span,
    # so no inline query and no backtick fence. "~": no tilde fence. "&" only
    # where it would start an entity. "<": no tag, autolink or Templater (which
    # ignores markdown escapes). "[" "]": no link, embed or wikilink. "::": no
    # Dataview inline field. A line that would still open a fence is escaped.
    s = _no_nought(s).replace("\\", "\\\\").replace("`", "\\`").replace("~", "\\~")
    s = _ENTITY_START.sub("&amp;", s)
    s = s.replace("<", "&lt;").replace("[", "\\[").replace("]", "\\]")
    s = re.sub(r":(?=:)", ":\u200b", s)  # an escape is gone once Dataview reads the drawn note
    return no_templater(_FENCE_LINE.sub(r"\1\\\2", s))


def md_text(s) -> str:
    """Captured text for one line of a note: shows exactly that text."""
    if s is None:
        return ""
    return _escape_line(_LINE_BREAKS.sub(" ", str(s)).strip()).replace("$", "\\$")


def md_block(s) -> str:
    """Captured multi-line text for a note's body: every line escaped."""
    if s is None:
        return ""
    text = str(s).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\u0085\u2028\u2029]", "\n", text)
    return _left_of_an_item("\n".join(_escape_line(ln) for ln in text.split("\n")).replace("$", "\\$"))


# ── defuse: Dataview runs code from any note. Captured text keeps its formatting, so instead of
# escaping it all, what would run is made a plain code sample. Other plugins that run code from
# notes aren't covered. The JS twin is scripts/lib/note-safety.js; tests/dataview-cases.json
# holds both to the same output.
_ZW = "\u200b"  # not a space for JavaScript's trim(), so a span starting with it is no query
_SP = " \t\r\n\f\v\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"  # what trim() removes
_TRIM = "".join(chr(c) for c in range(0x3001) if chr(c).isspace() and not 0x1c <= c <= 0x1f and c != 0x85) + "\ufeff"
# Everything behind three marks in a line, whether or not they open a block there: a block's name is broken in all of it.
_FENCE_INFO = re.compile(r"(?<!`)(`{3,})([^\r\n]*)|(?<!~)(~{3,})([^\r\n]*)")
_DIAGRAMS = ("mermaid",)  # drawn, one puts signs together that the text doesn't hold, and Templater runs them
_OWN_BLOCKS = ("query", "base", *_DIAGRAMS)  # query and base show the vault's notes; with mermaid these are all that Obsidian 1.16.2 draws itself
_CODE_START = re.compile(r"<(?:code|pre)(?=[ \t\r\n\f/>])", re.I)
_ENTITY = re.compile(r"&(?:#x0*([0-9a-f]{1,6})|#0*([0-9]{1,7})|([a-z][a-z0-9]*));?", re.I | re.A)
# Every name in HTML that gives a sign of ASCII (nbsp too), each with the sign's number.
_NAMES = ("amp 26 AMP 26 lt 3c LT 3c nvlt 3c gt 3e GT 3e nvgt 3e quot 22 QUOT 22 apos 27 nbsp a0 dollar 24 equals 3d bne 3d grave 60 DiacriticalGrave 60 Tab 9 "
          "NewLine a excl 21 num 23 percnt 25 lpar 28 rpar 29 ast 2a midast 2a plus 2b comma 2c period 2e sol 2f colon 3a semi 3b quest 3f commat 40 lsqb 5b "
          "lbrack 5b bsol 5c rsqb 5d rbrack 5d Hat 5e lowbar 5f UnderBar 5f lcub 7b lbrace 7b verbar 7c vert 7c VerticalLine 7c rcub 7d rbrace 7d").split()
_NAMED = {name: chr(int(sign, 16)) for name, sign in zip(_NAMES[::2], _NAMES[1::2])}
_UNKNOWN = "\ue000"  # an entity whose character isn't known here: taken for the worst
_dataview_names: dict = {}


def _entities(s):
    def one(m):
        if m.group(3):
            return _NAMED.get(m.group(3), _UNKNOWN)
        n = int(m.group(1), 16) if m.group(1) else int(m.group(2))
        return chr(n) if 0 < n <= 0x10FFFF and not 0xD800 <= n <= 0xDFFF else ""
    return _ENTITY.sub(one, s)


# What a page may bring along: HTML that only formats, pictures and media. A tag that does more is
# shown as text, and so is an embedded note. It doesn't matter whether the place is code: Obsidian
# ends a code span or block early, or sees none, in some cases where Markdown doesn't. A name that is no HTML tag
# (`<path>`, `Vec<T>`) does nothing and stays.
_ACTIVE = "iframe|frame|frameset|noframes|object|embed|applet|param|form|input|button|select|option|optgroup|datalist|textarea|fieldset|script|noscript|style|link|meta|base|"\
          "title|head|body|html|svg|math|template|slot|portal|webview|dialog|menu|menuitem|marquee|bgsound|image|map|area|canvas|plaintext|xmp|listing|noembed|keygen|isindex"
_TAG_START = re.compile(r"<(?=\?|!(?!--)|/?(?ai:" + _ACTIVE + r")(?![A-Za-z0-9-]))")
# The class Obsidian loads a note for, its letters plain or as numbers ("&#101;").
_CLASS = ["(?ai:%s|[&]?#(?:0*(?:%d|%d)(?![0-9])|x0*(?:%x|%x)(?![0-9a-f]));?)" % (c, ord(c), ord(c.upper()), ord(c), ord(c.upper())) for c in "internal-embed"]
_EMBED_CLASS = re.compile("(" + "".join(_CLASS[:8]) + ")(?=" + "".join(_CLASS[8:]) + ")")
_MEDIA = r"\.(?ai:png|apng|jpe?g|jfif|gif|webp|svg|bmp|tiff?|avif|heic|ico|bin|mp4|webm|ogv|mov|mkv|mp3|wav|m4a|ogg|flac|3gp|pdf)"
_EMBED_OK = re.compile(r"!\[\[[^\n\r|#\[\]()<>?\\]{1,500}" + _MEDIA + r"(?=[|#\]])")
# A target of a file: one word or in <>, and nothing in it that could stand for a "#" or "|".
_IMAGE_OK = re.compile(r"[ \t]*(?:<?(?ai:https?://|data:image/)|(?:(?!%23|%7[Cc])[^ \t\r\n\f\v|#()<>?\\&\"'])" "{1,500}" + _MEDIA + r"(?=[ \t\r\n)#?])"
                       r"|<(?:(?!%23|%7[Cc])[^\n\r|#<>?\\&\"']){1,500}" + _MEDIA + r"(?=[>#?]))")
_LABEL = re.compile(r"\\[\s\S]|\]\(?|[\[`<]")  # an escaped sign is none; code or a tag can hide the label's end


# Any tag or comment, but for an address in angle brackets and Athena's own. A page's own HTML is Markdown by now (page_html); what is
# left is text to a reader, and as a tag it would go, or bring down what stands around it. In a code block that surely is
# one a sample keeps its tags, but for those above: nobody has yet named every way in which a block isn't one.
_PICTURE = "".join(part if n % 2 else re.sub("[a-z]", lambda m: f"[{m.group()}{m.group().upper()}]", part) for n, part in enumerate(  # in any case, as JavaScript reads it
    ('<img src="https', r'?://[^"<>` \t\r\n\f\v]{0,3000}', '" alt="', r'[^"<>`\r\n]{0,3000}', '" width="', "[0-9]{1,4}", '">')))  # the one tag Athena writes: only so does Live Preview honor a width
_OWN_COMMENT = r"(?<![^\r\n])<!-- [^<>]{0,3000}-->[ \t]*(?![^\r\n])"  # alone on its lines, as Athena's marks and hints are; any other begins raw HTML
_ANY_TAG = re.compile(_TAG_START.pattern + r"|<(?=/?(?ai:code)(?![A-Za-z0-9-]))" + "|(?!" + _OWN_COMMENT + ")<(?=!--)|(?!" + _PICTURE + r")<(?=/?[a-zA-Z][^ \t\r\n\f\v<>/$\uff04|&;,()\[\]\\]*[ \t\r\n\f\v/>])(?!(?i:https?|ftp|mailto):[^ \t\r\n\f\v<>]*>|[^ \t\r\n\f\v<>@/]+@[^ \t\r\n\f\v<>@/]+>)")
# What only shows something.
_SHOWS = "a|abbr|acronym|address|article|aside|audio|b|bdi|bdo|big|blockquote|br|center|cite|code|col|colgroup|dd|del|details|dfn|dir|div|dl|dt|em|figcaption|figure|font|footer|"\
         "h[1-6]|header|hgroup|hr|i|img|ins|kbd|label|legend|li|main|mark|meter|nav|nobr|ol|output|p|picture|pre|progress|q|rb|rp|rt|rtc|ruby|s|samp|search|section|small|source|"\
         "span|strike|strong|sub|summary|sup|table|tbody|td|tfoot|th|thead|time|tr|track|tt|u|ul|var|video|wbr"
_SURE_FENCE = re.compile(r"(`{3,}(?!`)|~{3,}(?!~))[^`\r\n]*")
# What can go on below: a comment, maths, a fence that isn't surely one, HTML that goes on over empty lines; a definition of a
# link (its name or its address in "<>" still open), a link whose address is. (A title ends at an empty line.)
_OPENS_RAW = r"<(?:pre|script|style|textarea)(?![a-z0-9-])|<[?!]"
_DONE_COMMENT = re.compile(r"<!-- (?:(?!--)[^<>])*-->[ \t]*")
_HIDES_A_FENCE = re.compile(r"%%|\r|\$\$|-->|```|~~~|\\[\[\]]|\]:[ \t]*$|" + _OPENS_RAW, re.I | re.A)
_PLAIN_LINE = re.compile(r"(?:#{1,6} )?[A-Za-z(][^`\[\]<\\|$~\ue000-\uf8ff\U000f0000-\U0010fffd]*")
# In what surely is code too: a code element, and an element of the class "math" (Obsidian lets MathJax draw it, "$" or not).
_TAG_IN_CODE = re.compile(_TAG_START.pattern + r"|<(?=/?(?ai:code)(?![A-Za-z0-9-]))|<(?=[a-zA-Z][^<]*?(?ai:class))(?=[^<]*?(?:(?ai:math)|&))")


def _goes_on(line):
    """Whether a name or an address of a link may still be open at the end of the line."""
    return (line.count("[") != line.count("]") or "](" in line[line.rfind(")") + 1:]
            or bool(re.search(r"\]:[ \t]*<", line[line.rfind(">") + 1:])))


def _sure_code(text):
    """[(start, end)] of what stands in a code block for certain, line ends included. Everything else is text, however much it
    looks like code: twice a page's tags came to life where we saw a block and Obsidian none. When in doubt, it is none.
    The cases stand in tests/dataview-cases.json ("zones"), for JavaScript too (sureCode)."""
    zones, fence, begin, free, at = [], "", 0, True, 0
    for line in re.findall(r"[^\n]*\n|[^\n]+\Z", text) if "```" in text or "~~~" in text else ():
        bare = line.rstrip("\r\n")
        if fence:
            rest = bare.rstrip(" ")
            if rest.startswith(fence) and not rest.strip(fence[0]):
                zones.append((begin, at))
                fence, free = "", False
            elif "```" in bare or "~~~" in bare:  # indented, quoted, longer: it can be the end for Obsidian
                return zones
        elif opened := free and _SURE_FENCE.fullmatch(bare):
            fence, begin = opened.group(1), at + len(line)
        elif _DONE_COMMENT.fullmatch(bare):
            free = False
        elif _HIDES_A_FENCE.search(bare) or _goes_on(bare):
            return zones
        else:  # an empty line, or blanks, a heading, plain words behind such: nothing that stands above goes on. HTML does over blanks
            free = not bare or free and (not bare.strip(" \t") or bool(_PLAIN_LINE.fullmatch(bare)))
        at += len(line)
    return zones


def _no_tags(text, zones=True):
    if "<" not in text:
        return text
    out, at = [], 0
    for a, b in [*(_sure_code(text) if zones else ()), (len(text), len(text))]:
        out += [_ANY_TAG.sub("<" + _ZW, text[at:a]), _TAG_IN_CODE.sub("<" + _ZW, text[a:b])]
        at = b
    return "".join(out)


def _plain_markup(text, zones=True):
    """`text` with the tags and embeds a page may not bring made plain. In code blocks too: where one
    starts and ends for Obsidian can't be told from outside (HTML, a link's definition or a list above
    it changes that), so a code sample gets the invisible characters like any other text."""
    if not ("<" in text or "![" in text or _EMBED_CLASS.search(text)):
        return text
    text = _no_tags(_EMBED_CLASS.sub("\\1\u200b", text), zones)
    out, last, at = [], 0, text.find("![")
    signs, sign = _LABEL.finditer(text), None
    while at >= 0:
        if text.startswith("![[", at):
            ok = _EMBED_OK.match(text, at)
        else:
            while sign is None or sign.start() < at + 2 or sign.group()[0] == "\\":
                sign = next(signs, None)
                if sign is None:
                    signs, sign = iter(()), _LABEL.search("[")  # none is left
                    break
            # "![a][b]" is no embed whatever [b] is: Obsidian shows a picture there, never a note.
            ok = sign.group() == "]" or sign.group() == "](" and _IMAGE_OK.match(text, sign.end())
        if not ok:
            out += [text[last:at + 1], _ZW]
            last = at + 1
        at = text.find("![", at + 2)
    return "".join(out) + text[last:]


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


# ── formulas. MathJax writes text together that the note doesn't hold (two colons with a blank between them, in 4.1.3), before
# Dataview looks at the page. So a page's formulas aren't drawn: they stand as their source.
_DOLLAR = re.compile(r"\\[\s\S]|\$")
_PARAGRAPH = re.compile(r"\n(?=\n|\Z)")  # an empty line and no other: Obsidian doesn't take one with a tab, or a ">" far in, for empty
_LINE_FRONT = re.compile(r"(?<![^\n])[ \t>*+.)0-9-]+\$")  # the blanks before it are taken off
_BEHIND = re.compile(r"\\\$[^\n]*")
_COLON_ALONE = re.compile("(?<!" + _ZW + ")(?=:)|(?<=:)(?!" + _ZW + ")")  # both sides: behind it alone a prime takes the sign away
_LINE_BACK = re.compile(r"\$[ \t]+(?=\n)")
# In a diagram too, so in every code block, but there an invisible sign does it: Obsidian draws "$$" in it as a formula, and it
# takes the name of an icon out ("<fa:fa-x%" becomes "<%").
_IN_DIAGRAM = re.compile(r"\$(?=\$)|fa[a-z]?:(?=fa-)")
_IN_FORMULA = re.compile(r"\\(?=[!-/:-@\[-`{-~])|[_*]")
_FENCE_START = re.compile(r"(?:(?:[-*+]|[0-9]{1,9}[.)])[ \t]+)*(`{3,}|~{3,})")


def _formulas(text):
    """[(start, end)]: each "$" that could open a formula, to behind the sign that would close it. "$": no blank behind it, and in its
    paragraph another one with no blank before it and no digit behind it. "$$" opens one anywhere, over empty lines and up to what stands
    below in the note (Live Preview), so it counts without a second one."""
    signs = [m.start() for m in _DOLLAR.finditer(text) if m.group() == "$"]
    if len(signs) < 2:
        return []
    fronts, backs = {m.end() - 1 for m in _LINE_FRONT.finditer(text)}, {m.start() for m in _LINE_BACK.finditer(text)}
    ends = [m.start() for m in _PARAGRAPH.finditer(text)] + [len(text)]
    closing = [i for i in signs if (text[i - 1:i] not in ("", " ", "\t") or i in fronts) and not "0" <= text[i + 1:i + 2] <= "9"]
    pairs = [a for a, b in zip(signs, signs[1:]) if b == a + 1]
    twice, out = set(pairs), []
    for i in signs:
        if i in twice:
            n = bisect_left(pairs, i + 2)
            out.append((i, pairs[n] + 2 if n < len(pairs) else i + 2))
        elif text[i + 1:i + 2] not in ("", " ", "\t") or i in backs:
            n = bisect_right(closing, i)
            if n < len(closing) and closing[n] < ends[bisect_left(ends, i)]:
                out.append((i, closing[n] + 1))
    return out


def _seems_code(text):
    """[(start, end)] of what looks like code to a reader: between fences, indented, between backticks in a line. A page can fool this: it only decides whether the signs between two "$" get
    a backslash too."""
    out, at, fence, begin = [], 0, "", 0
    for line in text.split("\n"):
        bare = line.lstrip(" \t>")
        m = _FENCE_START.match(bare)
        if fence:
            if m and m.group(1).startswith(fence) and not bare.strip(fence[0] + " \t\r"):
                out.append((begin, at + len(line)))
                fence = ""
        elif m:
            fence, begin = m.group(1), at
        elif line.startswith(("    ", "\t")):
            out.append((at, at + len(line)))
        elif "`" in line:
            runs, first = [(r.start(), r.end()) for r in re.finditer("`+", line)], None
            for a, b in runs:  # a sample ends at the next run as long as its first
                if first is None:
                    first = (a, b)
                elif b - a == first[1] - first[0]:
                    out.append((at + first[0], at + b))
                    first = None
        at += len(line) + 1
    return out + [(begin, len(text))] if fence else out


def formulas_as_source(text, frame=False):
    """A page's text with no "$" that opens a formula. In text every "$" gets a backslash before it, which nobody sees. In what looks
    like code only one that could open a formula if it were none; there it is seen. In a block that surely is code (`_sure_code`)
    they stay, and an invisible sign on both sides of each colon between them keeps MathJax from writing two together, should the block be
    none. No "$$" is left anywhere, and no icon's name.
    `frame`: a list or a table of Athena's, where every "$" counts as text."""
    for n in range(8):  # with one "$" less, two others can be a pair
        was, text = text, _formulas_once(text, 7 if frame else n)
        if n and text == was:
            break
    if ":" in text and (left := _formulas(text)):
        out, last = [], 0
        for a, b in left:
            if b > last:
                out += [text[last:max(a, last)], _COLON_ALONE.sub(_ZW, text[max(a, last):b])]
                last = b
        text = "".join(out) + text[last:]
    return _IN_DIAGRAM.sub("\\g<0>" + _ZW, _left_of_an_item(text))


def _left_of_an_item(text):
    """When Obsidian shows a list's item alone (a link to its block), it takes the item's blanks off every line of it, letters too where a
    line begins further left: a backslash goes, or a "$" comes to stand first and ends a formula. So there each "$" is an entity."""
    if "$" not in text or not _ITEM_ANYWHERE.search(text):
        return text
    out, deep, blank, at, last = [], 0, False, 0, 0
    sure = _sure_code(text)
    froms = [a for a, _ in sure]
    for line in text.split("\n"):
        bare = line.lstrip(_TRIM)
        if bare:
            lead = len(line) - len(bare)
            deep = 0 if blank and not lead else deep  # no list goes on here
            if lead < deep and "$" in line and at >= last:
                k = bisect_right(froms, at)
                if k and at < sure[k - 1][1]:  # in what surely is code nobody would read "&#36;" as "$": the colons are marked
                    a, b = max(text.rfind("\n\n", 0, at) + 1, sure[k - 1][0]), text.find("\n\n", at)
                    b = min(b if b >= 0 else len(text), sure[k - 1][1])
                    first, end = text.find("$", a, b), text.rfind("$", a, b)
                    out += [text[last:max(first, last)], _COLON_ALONE.sub(_ZW, text[max(first, last):end])]
                    last = max(end, last)
                else:
                    out += [text[last:at], re.sub(r"\\?\$", "&#36;", line)]
                    last = at + len(line)
            deep = max([deep, *(len(m.group(1).replace("\t", "    ")) for m in _ITEM.finditer(line))])
        blank = not bare
        at += len(line) + 1
    return "".join(out) + text[last:]


def _formulas_once(text, n):
    if "$" not in text:
        return text
    signs = [m.start() for m in _DOLLAR.finditer(text) if m.group() == "$"]
    looks = _seems_code(text)
    sure = [] if n == 7 else _sure_code(text) if n else looks  # first around what looks like code: a "$$" above would leave no block certain
    sure_froms, froms = [a for a, _ in sure], [a for a, _ in looks]
    links = [m for m in re.finditer(_LINKED, text) if m.group()[0] != "["] if any(x in text for x in ("](", ":", "www.", "<")) else []
    starts = [m.start() for m in links]
    ends = [m.start() for m in _PARAGRAPH.finditer(text)]
    held = lambda begins, zones, a: (k := bisect_right(begins, a)) and a < zones[k - 1][1]
    linked = lambda a: (k := bisect_right(starts, a)) and a < links[k - 1].end()
    # Behind a "\$" no other one in the line stays: inside of a link, Live Preview doesn't heed the backslash.
    behind = [m.start() + d.start() for m in _BEHIND.finditer(text) for d in _DOLLAR.finditer(m.group()) if d.group() == "$"]
    single = [a for a in signs if n == 7 or not held(froms, looks, a)]
    out, last = [], 0
    for a, b in sorted([*_formulas(text), *((a, a + 1) for a in {*behind, *single})], key=lambda f: (f[0], -f[1])):
        if a < last or held(sure_froms, sure, a):
            continue
        if linked(a):
            link = links[bisect_right(starts, a) - 1]
            words = text.find('" alt="', link.start(), link.end()) if link.group()[0] == "<" else -1  # a picture's words
            words = max(a, words) if words >= 0 else link.end()
            out += [text[last:a], text[a:words].replace("$", "%24"), text[words:link.end()].replace("$", "&#36;")]  # the same address
            last = link.end()
            continue
        two = 2 if text[a:a + 2] == "$$" and b > a + 1 else 1
        out += [text[last:a], "\\$" * two]
        last = a + two
        if b - two <= last or bisect_right(froms, a) < bisect_left(froms, b) or held(froms, looks, a) or bisect_left(ends, a) < bisect_left(ends, b) or bisect_right(starts, a) < bisect_left(starts, b):
            continue  # it has no end, or more than a formula stands in between: each "$" for itself
        inner = text[last:b - two]
        if "**" not in inner and re.search(r"[\\^_{}=]", inner) and not any(c in inner for c in "[<"):
            inner = _IN_FORMULA.sub(lambda m: "\\" + m.group(), inner)  # what Markdown would take for itself
        out += [_DOLLAR.sub(lambda m: "\\$" if m.group() == "$" else m.group(), inner), "\\$" * two]
        last = b
    return "".join(out) + text[last:]


def _dollars_apart(value):
    """A property's value with no formula in it: behind each "$" that could open one a blank, where a backslash would be seen. With the
    invisible sign behind it `as_meant` knows it for ours, and " #" begins no comment."""
    out, last = [], 0
    for a, _ in _formulas(value):
        out += [value[last:a + 1], " " + _ZW]
        last = a + 1
    return "".join(out) + value[last:]


_NOUGHTS = re.compile(r"(?<=&#)0+(?=[0-9])|(?<=&#[xX])0+(?=[0-9a-fA-F])")
_HUGE_NUMBER = re.compile(r"&#(?:[0-9]{8,}|[xX][0-9a-fA-F]{7,});?")  # no sign has such a number, and Python refuses to read one of over 4,300 digits


def unescape(text):
    """html.unescape for text that isn't ours: a number that stands for no sign becomes U+FFFD, as in a browser."""
    return html.unescape(_HUGE_NUMBER.sub("\ufffd", _NOUGHTS.sub("", text)) if "&#" in text else text)


def short_rows(text):
    """A page's text with no row of over 1,000 blanks: nobody sees the difference, and many patterns take the square of its length."""
    return _LONG_BLANKS.sub(lambda m: m.group()[:1000], text) if text and len(text) > 1000 else text


def page_title(title):
    """The title a page gives itself, as it is saved: its entities read, no long row of blanks, and at most 2,000 signs."""
    title = re.sub(r"\s{20,}", " ", unescape(title)).strip()
    return title if len(title) <= 2000 else title[:1999].rstrip() + "\u2026"


def defuse(text, vault=None, note=False, frame=False):
    """`text` with nothing left in it that Dataview or Templater would run, no tag that does more than
    format, and no embedded note. Words, formatting and other code stay; where one of these could
    start, an invisible character goes in, in a code sample as well. `note`: it is a whole note, with its properties.
    `frame`: a list or a table that Athena wrote around links to pages (`own_link`)."""
    text = re.sub(r"\r\n?", "\n", short_rows(text or ""))  # each is a line end for Obsidian
    head, body = _parts(text) if note else ("", text)
    if "$" in head:  # a backslash would break a quoted value
        head = "\n".join(line.replace("$", "%24") if "://" in line and _formulas(line) else _dollars_apart(line) for line in head.split("\n"))
    done = _plain(head + formulas_as_source(body, frame), vault)
    return done.replace(_HELD, "$") if frame else done


_MERMAIDS = "\ufb02(?=\u00b0)|\u00b6(?=\u00df)"  # how Mermaid writes an entity for itself while it works: a page can write that at once
_SIGN_OF_ANY = re.compile("[\0`<%&#^\\\\]|~~~|!\\[|::|" + _MERMAIDS)  # a text without one of these, and without a query's sign, is plain


def _plain(text, vault=None, fields=True, zones=True):
    if not text or not (_SIGN_OF_ANY.search(text) or any(p in text for names in dataview_names(vault)[1:] for p in names)):
        return text
    text = _plain_markup(no_templater(_no_nought(text)), zones)
    done = _no_dataview(text, vault, fields=fields)  # it can take a sign away that the step before went by
    return text if done == text else _plain_markup(no_templater(done), zones)


def _no_dataview(text, vault=None, pieces=True, fields=True):
    for step in (_live_fences, *([_live_pieces] if pieces else []), _live_code):
        edits = step(text, vault, fields) if step is _live_pieces else step(text, vault)
        if edits:
            out, last = [], 0
            for a, b, new in edits:
                out += [text[last:a], new]
                last = max(last, b)
            text = "".join(out) + text[last:]
    return text


def _live_fences(text, vault=None, only=None):
    """[(start, end, new)]: each fence whose block would be drawn or run, without its name. `only`: just those blocks."""
    words = () if only else dataview_names(vault)[0]

    names = re.compile("|".join([re.escape(w) for w in sorted(words, key=len, reverse=True)] + [r"(?<![A-Za-z0-9_])(?:" + "|".join(only or _OWN_BLOCKS) + r")(?![A-Za-z0-9_-])"]), re.I | (re.A if "".join(words).isascii() else 0))

    def fence(m):
        run, info = m.group(1) or m.group(3), m.group(2) if m.group(1) else m.group(4)
        shown = _entities(info).replace("\\", "")
        if not (names.search(shown) or names.search(info)):  # Live Preview doesn't decode
            return m.group(0)
        # Anywhere in the line: Obsidian's two views cut the language at different signs.
        if names.fullmatch(shown.strip(" \t{}.\"'")):
            gap = info[:len(info) - len(info.lstrip(" \t{."))]
            return run + gap + "text" + info[len(info.rstrip(" \t}")):]
        info = names.sub(lambda w: w.group()[0] + _ZW + w.group()[1:], info)
        return run + ("text" if names.search(_entities(info).replace("\\", "")) else info)
    return [(m.start(), m.end(), new) for m in _FENCE_INFO.finditer(text) if (new := fence(m)) != m.group(0)]


# Not only a code sample is one for Dataview. It takes a whole code block whose text begins with a prefix,
# and in Live Preview every piece that Obsidian marks as inline code: also an indented line, in a list or a
# block too, and what follows while a backtick further up is still open. Obsidian cuts such a line at more
# places than can be listed. So a prefix that runs JavaScript is broken wherever it stands. "=" stands in too
# much honest code for that; it is broken where a piece can begin:
#   at the start of a line, behind the marks of quotes, lists and headings (but for a heading's underline);
#   for Obsidian's reading view a list's number may have any length;
_BL = " \\t\\f\\v\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff"  # _SP without the line ends
_LONG_BLANKS = re.compile("[%s]{1001,}" % _BL)
_LINE = r"(?:\A|(?<=[\r\n]))"
_BR = r"<[bB][rR](?![A-Za-z0-9-])[^<>\r\n]*>"  # in a cell of a table it is a new line
_MARKS = r"(?:[>%s]|(?:[-*+]|[0-9]+[.)])[%s]" % (_BL, _BL)
_LINE_MARKS = _MARKS + r"|\[[^\]\r\n]*\][-+]?[%s]|#{1,6}[%s])*" % (_BL, _BL)
#   behind four columns of blanks, whatever stands before them: it may be a mark that only Obsidian knows. That costs
#   aligned code (`x    = 1`) an invisible character; there is no exception for it, since one can be got around;
#   behind what ends a comment or a piece of indented code: "%%", a backslash, an open link or note, a mail address,
#   the blanks behind a table's "|";
_CUTS = r"(?:%%%%[%s]*|(?<=[^\r\n%s])(?:[%s]{0,3}\t|[%s]{4})[%s]*|\\|\^\[|\[\^|\[\[|\|[%s]+)" % ((_BL,) * 6)
#   and, since such places can't all be known, everywhere in text that Obsidian may take for code where no plain fence says
#   so: in an indented line, and below three backticks that no plain fence owns. Not right behind a letter, a digit or a
#   hyphen (`href="..."`), and not in an address: a mark would break these.
_LEAD = re.compile(r"(?:[>%s]|[-*+](?=[%s])|[0-9]+[.)](?=[%s])|\[[^\]\r\n]\](?=[%s])|\[\^[^\]%s]+\]:)*" % (_BL, _BL, _BL, _BL, _SP))
_WIDE = re.compile(r"[%s]{4}|\t" % _BL)
_PLAIN_FENCE = re.compile(r"(`{3,}(?!`)|~{3,}(?!~))[^`\r\n]*")
_ONE_PLACE = re.compile(r" *(?:(?:[-*+]|[0-9]+[.)]) +(?:\[[^\]]\] )?)?\Z")  # Live Preview sees a fence behind one mark, not in a quote
# What a mark would break: a link to a note, a link's address, an address.
_LINKED = _PICTURE + r"|\[\[[^\[\]\r\n]*\]\]|\]\([^%s()<>]*(?:\([^%s()<>]*\)[^%s()<>]*)*\)|(?:(?:https?|ftp|mailto|data|file|obsidian|tel):|www\.)[^%s\r\n<>\"]*" % (_SP, _SP, _SP, _BL)


def _left_open(line):
    """Whether a line leaves three or more backticks open. In doubt it does: other signs can hide one."""
    if "```" not in line or re.search(r"[\\$%<>|\[\]]", line):
        return "```" in line
    code = 0
    for run in re.findall("`+", line):
        code = len(run) if not code else 0 if len(run) == code else code
    return code > 2


def _loose_lines(text, code=None):
    """(start, end) of the lines that Obsidian may take for code although no plain fence says so. `code`: gets those of the plain fences."""
    fence, depth, inner, below, seen, maths = "", 0, 0, False, True, False  # seen: Live Preview sees the fence too
    for m in re.finditer(r"[^\r\n]+", text):
        line = m.group()
        lead = _LEAD.match(line).group()
        if fence:  # it ends with its quote or its list as well
            own = re.match("(?: {0,3}>){%d}" % depth, line)
            if own and (not inner or not line[own.end():].strip(_TRIM) or len(re.match(" *", line[own.end():]).group()) >= inner):
                rest = line[own.end():].strip(_TRIM)
                if code is not None:
                    code.append((m.start(), m.end()))
                if rest.startswith(fence) and not rest.strip(fence[0]):
                    fence = ""
                elif not seen:
                    yield m.start(), m.end()
                continue
            fence, below = "", below or not seen
        wide, opened = _WIDE.search(lead), _PLAIN_FENCE.fullmatch(line, len(lead))
        if opened and not wide and not maths:
            if code is not None:
                code.append((m.start(), m.end()))
            fence, depth, seen = opened.group(1), lead.count(">"), bool(_ONE_PLACE.match(lead))
            behind = re.sub(r"\[[^\]]\] ", "", lead[lead.rfind(">") + 1:])  # a task's box takes no room
            inner = len(behind) if behind.strip(" ") else 0
            continue
        below = below or bool(opened and maths) or _left_open(line)
        maths ^= len(re.findall(r"\${2,}", line)) % 2 == 1  # open maths hides a fence
        if wide or below:
            yield m.start(), m.end()


_MAIL = r"(?<=[^\r\n%s])@[\w.\[\]-]+" % _BL
#   and in a link's definition ("[name]: address") and below it, up to a blank line; with no address on its line Live
#   Preview waits for one, over any number of blank lines, so up to the end. In an address the sign before
#   it is written as "%5D" instead, since an invisible character would lead to another page.
_NEAR = re.compile(_LINE + _MARKS + r")*\[(?:[^\]\\\r\n]|\\[^\r\n]|\](?!:))*\]:(?:[%s]*(?:[\r\n][\s\S]*|\Z)|[^\r\n]*)(?:(?:\r\n|\r|\n)(?=[^\r\n]*[^\r\n%s])[^\r\n]*)*" % (_BL, _BL))
_UNDERLINE = re.compile(r"[%s]*=+[%s]*\Z" % (_BL, _BL))
_OWN_ADDRESS = re.compile(r"[>%s]*\[(?:[^\]\\\r\n]|\\[^\r\n])*\]:[%s]*(https?://(?:[^%s\r\n()<>]|\([^%s\r\n()<>]*\))*)" % (_BL, _BL, _BL, _BL), re.I)
_WEB_ADDRESS = r"https?://[^%s\r\n<>]*" % _BL
_SIGN_BEFORE = re.compile(r"\\?([!%*:\[\\\]^_|~])=|(?<=[\"#'()=])=")
_DOLLAR_BEFORE = re.compile(r"(?<=[A-Za-z0-9_&?/=.,~+-])\$(?==)")


# Two colons make a field for Dataview (`key:: value`, `[key:: value]`, `(key:: value)`). It reads fields twice: from the
# text, where a string loses its backslashes; and from the note as it is drawn, where every escape, entity and comment is
# gone. Each time it draws the value once more as Markdown, so no rule for the text here can know what it will be. In a
# page's text there are no fields, then: each pair of colons is broken, however it is written and whatever stands behind it.
# In code too: a block in a list is a part of the list item's text for Dataview, and a field goes on to its closing bracket,
# over empty lines and out of the block.
_COLON = r"(?::|#(?:0*58|x0*3[aA]|colon);|&(?:\\*#0*58|\\*#[xX]0*3[aA]|colon)(?:\\*;)?)"  # in a link's title the backslashes go first
_PAIR = re.compile("(" + _COLON + r")(?=\\*(?:" + _COLON + r"|<[/a-zA-Z!?]|%%))")  # a tag or comment can be gone when it is drawn; why that still counts: see _commands
_HOST6 = re.compile(r"https?://(?:[^/?#@\s]*@)?\[[0-9a-f:.%]*\]", re.I)


def _drawn(v):
    """What `v` can be when it is read or drawn once more, and again: a field may stand in a field's value."""
    said = {v}
    for _ in range(12):
        parts, at = [], 0
        while (a := v.find("<!--", at)) >= 0 and (b := v.find("-->", a + 4)) >= 0:
            parts.append(v[at:a])
            at = b + 3
        was, v = v, _entities(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", re.sub(r"%%[^\r\n]*?%%", "", "".join(parts) + v[at:])))
        if v == was:
            break
        said.add(v)
    else:
        said.add("<%")  # nobody writes that: taken for the worst
    return said | {re.sub(r"""\\(["\\])""", r"\1", x) for x in said}


def _acts_drawn(said, vault):
    return any(_plain(v, vault, False) != v for v in _drawn(said))


def _live_colons(text, vault):
    """{place: (length, new)} for the pairs of colons to break."""
    pairs = list(_PAIR.finditer(text)) if ":" in text or "&" in text or "#" in text else []
    if not pairs:
        return {}
    edits = {}
    links = [m for m in re.finditer(_LINKED, text) if m.group()[0] != "["]
    begins, stays, hosts = [m.start() for m in links], None, {}
    for m in pairs:
        n = bisect_right(begins, m.start()) - 1
        if n >= 0 and m.start() < links[n].end():
            if stays is None:  # an address in a note's properties is drawn by itself: a changed one is another source
                stays = text[:1] in "-\ufeff" and not _parts(text)[1] and not _acts_drawn(text[m.start():], vault)
            if n not in hosts:  # asked once for each address, however many colons it has
                hosts[n] = _HOST6.match(links[n].group())
            host = hosts[n]
            if not stays and (not host or m.start() >= links[n].start() + host.end()):
                edits[m.start()] = (len(m.group(1)), "%3A")
            continue
        edits[m.end()] = (0, _ZW)
    return edits


# A name for a block (`^name` at a line's end): a link to it shows the block alone, and cuts signs off its lines.
_BLOCK_NAME = re.compile(r"\^(?=[A-Za-z0-9-]+[%s]*(?:[\r\n]|\Z))|(?:(?<!#)|(?<=\\#))\^(?=[A-Za-z0-9-]+[%s]*\|)" % (_BL, _BL))  # whatever stands before it: a bold word, a code sample, a link do as well as a blank
# TeX that builds other text when it is drawn, or a link, before the plugins look at the page.
_TEX = re.compile(r"\\(?=(?:[gex]?def|(?:future)?let|(?:re)?new(?:command|environment)|providecommand|DeclareMathOperator|mmlToken|unicode|char|U|require|(?:re)?newtagform|newcolumntype|Newextarrow|DeclarePairedDelimiter[A-Za-z]*|usepackage|RequirePackage|"
                  r"href|class|cssId|style|data|html[A-Za-z]*|csname|expandafter|catcode)(?![A-Za-z]))")


def _live_pieces(text, vault=None, fields=True):
    """(start, end, new) for each prefix that can begin a piece, or a whole code block."""
    _, js, query = dataview_names(vault)
    every, first = [p for p in js if len(p) > 1], [*query, *(p for p in js if len(p) == 1)]
    edits = {}
    if "$=" in text:
        for m in re.finditer(_WEB_ADDRESS, text, re.I):
            for d in _DOLLAR_BEFORE.finditer(m.group()):
                edits[m.start() + d.start()] = (1, "%24")
    for p in every:
        at = text.find(p)
        while at >= 0:
            if at not in edits:
                edits[at + 1] = (0, _ZW)
            at = text.find(p, at + 1)
    # Obsidian's own editor is a mode of its editor: a block in that language is a whole note inside the fence. The name
    # can come from more places than a fence (a filter in another language, a type), so it is broken everywhere but in links.
    for m in re.finditer("(" + _LINKED + ")|hypermd", text) if "hypermd" in text else ():
        if not m.group(1):
            edits[m.start() + 1] = (0, _ZW)
    for m in re.finditer(_MERMAIDS, text):
        edits[m.start() + 1] = (0, _ZW)
    if fields:
        edits.update(_live_colons(text, vault))
        for m in _BLOCK_NAME.finditer(text) if "^" in text else ():
            edits[m.end()] = (0, _ZW)
        for m in _TEX.finditer(text) if "\\" in text else ():  # Obsidian draws an element of the class "math" too, without a "$"
            edits[m.end()] = (0, _ZW)
    if any(p in text for p in first):
        sign = "(?:" + "|".join(re.escape(p) for p in sorted(first, key=lambda p: (-len(p), p))) + ")"
        here = "(?=" + sign + ")" + _no_query(first)
        for before in (_LINE + _LINE_MARKS, _BR + _LINE_MARKS, "(?:" + _CUTS + "|" + _MAIL + ")"):
            for m in re.finditer(before + here, text, re.A):
                edits[m.end()] = (0, _ZW)
        for m in _NEAR.finditer(text) if "]:" in text else ():
            at = m.start()
            for line in re.split(r"(\r\n|\r|\n)", m.group()):
                if any(p in line for p in first) and not _UNDERLINE.match(line):
                    own = _OWN_ADDRESS.match(line)
                    done = 0
                    for k in re.finditer("(" + _WEB_ADDRESS + ")|(?<!\u200b)" + sign, line, re.I):
                        if not k.group(1):
                            edits[at + k.start()] = (0, _ZW)
                            continue
                        done = own.end(1) if own and own.start(1) == k.start() else k.start()
                        for s in _SIGN_BEFORE.finditer(line, done, k.end()):
                            edits[at + s.start()] = (len(s.group()), "%%%02X=" % ord(s.group(1)) if s.group(1) else "%3D")
                at += len(line)
        # Behind a backtick, in the rest of its paragraph, every one: a part of a note can be shown by itself, cut anywhere.
        if "`" in text and fields:
            code, sign_ = [], re.compile("(" + _LINKED + ")|(?<!\u200b)" + sign, re.I)
            for _ in _loose_lines(text, code):
                pass
            fenced, part = {a for a, _ in code}, []
            for m in re.finditer(r"([^\r\n]*)(?:\r\n|\r|\n|(\Z))", text):
                last = m.start() in fenced or not m.group(1).strip(_TRIM + ">") or m.group(2) is not None
                if not last or m.group(2) is not None and m.start() not in fenced:
                    part.append((m.start(), m.end(1)))
                if last and part:  # from its first backtick to its last, or to its end if one is left open
                    ticks = list(re.finditer("`+", text[part[0][0]:part[-1][1]]))
                    begin = part[0][0] + ticks[0].start() if ticks else len(text)
                    end = part[0][0] + ticks[-1].start() if len(ticks) % 2 == 0 and ticks else part[-1][1]
                    for a, b in part:
                        for k in sign_.finditer(text, max(a, begin), b) if a < end and b > begin and not _UNDERLINE.fullmatch(text, a, b) else ():
                            if not k.group(1) and k.start() < end:
                                edits.setdefault(k.start(), (0, _ZW))
                if last:
                    part = []
        for at, n in _cut_off(text, first, sign) if fields else ():
            if not edits.get(at, (0, ""))[0]:
                edits[at] = (0, _ZW * n)
        loose = re.compile("(" + _LINKED + ")|(?<![A-Za-z0-9_=\u200b-])" + here, re.I | re.A)
        for a, b in _loose_lines(text) if fields else ():  # a value drawn by itself is no line of a note
            for m in loose.finditer(text, a, b):
                if not m.group(1):
                    edits.setdefault(m.start(), (0, _ZW))
    out, last = [], 0
    for a, (n, new) in sorted(edits.items()):
        if a >= last:
            out.append((a, a + n, new))
            last = a + n
    return out


_FOOTNOTE = r"\[\^[^\]" + _SP + r"]+\]:"  # its blanks written out: \s isn't the same in JavaScript
_ITEM = re.compile(r"(?:\A|(?<=\r))([%s]+)(?![%s])(?=(?:[>%s]|" % (_BL, _BL, _BL) + _FOOTNOTE + r")*(?:[-*+]|[0-9]+[.)])(?:[%s\r]|\Z))" % _BL)  # in a quote or a footnote too: the blanks before its sign go
_ITEM_ANYWHERE = re.compile(r"(?:\A|(?<=[\r\n]))[%s](?:[>%s]|" % (_BL, _BL) + _FOOTNOTE + r")*(?:[-*+]|[0-9]+[.)])(?:[%s\r\n]|\Z)" % _BL)
_MARK_SIGNS = frozenset(_TRIM + ">*+-.)0123456789#[]!xX" + _ZW)  # what may stand between a line's start and a query, and more
_DEEPEST = 60  # an item further in than this is made plain text: it would take too many marks


def _cut_off(text, first, sign):
    """(place, how many marks more) where a query could begin once Obsidian shows a list's item alone, by a link to its block.
    It takes the item's blanks off every line of it then, a tab for four, and doesn't look what stands there: of a line that
    begins further left it takes letters, and a mark with them. So every sign within its reach has as many marks as can go,
    and one more."""
    signs, deep, blank, at = re.compile(sign), set(), False, 0
    for line in text.split("\n") if _ITEM_ANYWHERE.search(text) else ():
        bare = line.lstrip(_TRIM)
        if not bare:
            blank, at = True, at + len(line) + 1
            continue
        lead = len(line) - len(bare)
        if blank and not lead:
            deep.clear()  # no list goes on here
        blank = False
        if deep and any(p in line for p in first):
            most, wide = max(deep), []  # how many columns are gone behind each sign
            for sign in line:
                if wide and wide[-1] >= most:
                    break
                wide.append((wide[-1] if wide else 0) + (4 if sign == "\t" else 2 if sign > "\uffff" else 1))  # it counts as JavaScript does
            row = -2
            for m in signs.finditer(text, at, at + len(line)) if lead < most else ():
                place, before_it, row = m.start(), row, m.start()
                if before_it == place - 1 and text[place - 1:place + 1] == "==":
                    continue  # it stands in the same row of signs
                while place > at and text[place - 1] == "=" == text[m.start()]:
                    place -= 1  # of "==" the first has the marks: then the second is out of reach
                since = place
                while since > at and text[since - 1] == _ZW:
                    since -= 1
                run = since
                while run > at and text[run - 1] in _MARK_SIGNS:
                    run -= 1
                if run - at > len(wide) or run > at and wide[run - at - 1] > most:
                    break  # so far no item's blanks reach
                before = 0 if since == at else wide[min(since - at, len(wide)) - 1]
                if (n := max(1, most - before + 1) - (place - since)) > 0:
                    yield place, n
        for m in _ITEM.finditer(line):
            n = len(m.group(1).replace("\t", "    "))
            if n <= _DEEPEST:
                deep.add(n)
            else:
                yield at + m.end(), 1
        at += len(line) + 1


def _no_query(prefixes):
    """"===" alone on a line is no query, whatever is before it; unless the vault's own prefix is such: then the query is below."""
    return "" if any(p.startswith("==") for p in prefixes) else r"(?!={2,}[%s]*(?:[\r\n]|\Z))" % _BL


def _live_code(text, vault=None):
    _, js, query = dataview_names(vault)
    starts = "|".join(re.escape(p) for p in sorted(js + query, key=lambda p: (-len(p), p)))
    # Whichever way the backticks pair up: Obsidian ends emphasis, maths and links inside code, so
    # what stands between two code samples can be a query too.
    at = set()
    for m in re.finditer("`([" + _SP + ">]*)" + _no_query(js + query) + "(?:" + starts + ")", text):
        gap = m.group(1)
        if ">" in gap and "\n" not in gap[:gap.index(">")]:
            continue  # "`>= 3`"; a quote's ">" follows a new line
        at.add(m.end(1) if "\n" in gap else m.start() + 1)  # behind a fence it would keep the block open

    return [(p, p, _ZW) for p in sorted(at)]


# ── settle: what safe_write does with every note. The steps above are for the writers, who know what
# is the web's. A writer can forget one, and an edit can bring two harmless parts together (a link
# taken out from between them). So the note is judged once more as it is about to be written: what
# would run in it must have been there before, or it is made plain.
# Where Obsidian has the properties: behind a byte order mark too, a lone "\r" ends a line, and they end at
# the first "---" at a line's start, whatever follows it.
_HEAD = re.compile(r"\A\ufeff?---[ \t]*(?:\r\n|\r|\n)(?:.*?(?:\r\n|\r|\n))??---(?:[ \t]*(?:\r\n|\r|\n|\Z))?", re.S)
_BEHIND_TICK = re.compile("[>$" + re.escape(_TRIM) + "]*")
_BLANK_OR_QUOTE = re.compile("[>" + re.escape(_TRIM) + "]*")
_ANY_MARKS = re.compile("(?:[>*+.)0-9" + re.escape(_TRIM) + r"-]|\[[^\]\n]\]|" + _FOOTNOTE + ")*")
_FENCE_LINE_ANY = re.compile(r"^((?:[ \t>*+.)0-9-]|\[[^\]\n]\][ \t]|" + _FOOTNOTE + r")*)(`{3,}(?=[^`\n]*$)|~{3,})([^\n]*)$", re.M)


# What may stand before a fence so that it is certain which block it is in: at most one list's mark (with a task's box) or
# footnote's name before the quotes and one mark behind them; behind tabs either one mark or quotes. Obsidian reads
# other mixtures in its own way.
_MARK = r"(?:[-*+]|[0-9]{1,9}[.)]) {1,4}(?:\[[^\]\n]\] )?"
_PLAIN = re.compile(r"\A(?:%s {0,4}| *(?:%s)?)(?:(?:> ?)*>(?: +(?:%s)?)?)?\Z" % (_FOOTNOTE, _MARK, _MARK))
_TABBED = re.compile(r"\A(\t*)((?:(?:[-*+]|[0-9]{1,9}[.)])(?:\t| {1,4})| {1,4})?)(?:\[[^\]\n]\] )?\Z")
_TABS_QUOTE = re.compile(r"\A\t+(?:> ?)+\Z")
_BOX = re.compile(r"(?<= )\[[^\]\n]\] ")


def _place(before):
    """Where a fence stands, by what is before it: ([(columns, whether a mark stands there)] for each quote around it and
    behind the last one, or None behind a tab; texts that a line in the same place may begin with instead). None where it isn't plain."""
    if "\t" in before:
        m = _TABBED.match(before)
        if not m:
            return (None, [before]) if _TABS_QUOTE.match(before) else None
        tabs, more = m.groups()
        return None, [tabs + "\t"] if more[-1:] == "\t" else [tabs + " " * len(more), *([tabs + "\t"] if more.strip() else [])]
    if not _PLAIN.match(before):
        return None
    before = _BOX.sub("", re.sub(r"\A" + _FOOTNOTE + " *", "-   ", before))
    columns = [(len(part), bool(part.strip(" "))) for part in before.split(">")]
    return columns, ["\t"] if len(columns) == 1 and columns[0][1] and columns[0][0] <= 4 else []


def _least(columns):
    """How far in a line must stand, at least, to be in the same quotes and lists. One blank belongs to a quote."""
    return [width if mark or width > 1 else 0 for width, mark in columns]


def _closes(place, before):
    """Whether a fence behind `before` would end a block that begins at `place`, for certain."""
    columns, texts = place
    if before in texts:
        return True
    if columns is None or before.strip(" >"):
        return False
    widths = [len(part) for part in before.split(">")]
    return len(widths) == len(columns) and all(low <= width <= (low + 3 if mark else low or (4 if n else 3))
                                               for n, (width, (_, mark), low) in enumerate(zip(widths, columns, _least(columns))))


def _within(place, line):
    """Whether a line stands in the same quotes and lists for certain. An empty one ends no list, but a quote."""
    columns, texts = place
    if any(line.startswith(t) or ">" in t and line.rstrip("\r") == t.rstrip(" ") for t in texts):
        return True
    if columns is None:
        return ">" not in texts[0] and not line.strip(" \r")
    before = re.match("[ >]*", line).group()
    widths, least = [len(part) for part in before.split(">")], _least(columns)
    if not line[len(before):].strip("\r") and len(widths) == len(least):
        widths[-1] = least[-1]
    return len(widths) >= len(least) and all(a >= b for a, b in zip(widths, least))


# A fence is text, and the next one begins a block: in open HTML, when an empty line between the two ends that; where a link's
# definition ("[a]: address") isn't finished above; and behind a list's number other than 1, or a footnote's name, right below
# text. Asked of Obsidian's own parser.
_HTML_LINE = re.compile(r"^(?:[ \t>*+.)0-9-]|\[[^\]\n]\]|" + _FOOTNOTE + ")*<", re.M)
_LINK_NAME = re.compile(r"\]:[>" + re.escape(_TRIM) + "]*")
_NOTE_NAME = re.compile(r"(?:\A|\n)[ \t>*+.)0-9-]*\[\^[^\[\]" + _SP + r"]+\Z")  # "[^1]:" at a line's start is a footnote
_ADDRESS_IN = re.compile(r"\]:[>" + re.escape(_TRIM) + "]*<")


def _unclosed(begin, text):
    """The first place where something begins that no ">" ends on its line: it goes on to a later one. None: the text's end."""
    shut = line = -1
    for m in begin.finditer(text):
        if shut < m.end():
            shut = text.find(">", m.end())
        if line < m.end():
            line = text.find("\n", m.end())
            line = line if line >= 0 else len(text)
        if shut < 0 or shut > line:
            return m.start()
    return len(text)
_OPEN_BRACKET = re.compile(r"\[(?:\\[^\n]|[^\[\]\\\n])*\\?$", re.M)  # an escaped one closes nothing
_NO_LIST_BELOW = re.compile(r"\[\^|(?<![0-9])(?!1[.)])[0-9]+[.)]")
_FENCE_SIGNS = re.compile("```|~~~")
# These go on over empty lines, and end at their own end only: it can stand in what looks like the block.
_LONG = [(re.compile(a, re.I | re.A), re.compile(b, re.I | re.A)) for a, b in (("<!--", "-->"), ("<(?:pre|script|style|textarea)", "</(?:pre|script|style|textarea)>"),
                                                               (r"<\?", r"\?>"), (r"<!\[", r"\]\]>"))]
_DECLARATION = re.compile(r"<![a-z]", re.I | re.A)


def _long(text):
    """A test: whether something that begins before `a` ends in text[a:b]. "$$" and "%%" open and close alike, however many signs: two on a line are a pair."""
    spans = []
    for begin, end in _LONG:
        starts, ends, at = [], [], 0
        while m := begin.search(text, at):
            e = end.search(text, m.end())
            starts.append(m.start())
            ends.append(e.start() if e else len(text) + 1)
            if not e:
                break
            at = e.end()
        spans.append((starts, ends))
    pairs = []
    for sign in (r"\${2,}", "%{2,}"):
        every = [m.start() for m in re.finditer(sign, text)]
        single, k = None, 0
        while k < len(every) and single is None:
            line = text.find("\n", every[k])
            n = bisect_left(every, line if line >= 0 else len(text))
            single = every[k] if (n - k) % 2 else None
            k = n
        pairs.append((every, single))
    declared = _unclosed(_DECLARATION, text)

    def ends_in(a, b):
        for starts, ends in spans:
            k = bisect_left(starts, a) - 1
            if k >= 0 and a <= ends[k] < b:
                return True
        return declared < a or any(single is not None and single < a and bisect_left(every, a) < bisect_left(every, b) for every, single in pairs)
    return ends_in


_INDENTED = re.compile(r"(?:[ \t>]|[-*+](?=[ \t])|[0-9]+[.)](?=[ \t])|\[[^\]\n]\](?=[ \t])|" + _FOOTNOTE + r")*?(?: {4}|\t)")
_INDENTED_BLOCK = re.compile(r"[^\n]*(?:\n|\Z)(?:[ \t>]*(?: {4}|\t)[^\n]*(?:\n|\Z)|[ \t>]*\r?\n)*")
_COMMAND_END = re.compile(r"(?:%|&(?:percnt;|#0*37;?|#x0*25;?))\\*(?:>|&(?:gt|#0*62|#x0*3e);?|&nvgt;)", re.I)


# A quoted value wherever YAML allows one: after a key, in a list, in [a, b] or {a: b}, over several
# lines, with a type (!!str) or a name (&a) before it: behind a ":" at once only where that can't be part of a word, so
# that no head makes this slow; there a quote in a name counts only if no value could begin at it.
_QUOTED = re.compile(r"""((?:(?<![^\r\n])|[,\[{]|(?<=[ \t\r\n]):|[:?-](?![!&]))[ \t]*(?:[!&](?:<[^<>\s]*>|[^\s,\[\]{}]*)[ \t]+){0,3}|(?<=["'\]}]):(?:[!&](?:<(?:[^<>\s"']|["'](?!:[!&"']))*>|(?:[^\s,\[\]{}"']|["'](?!:[!&"']))*)[ \t]+){0,3})("(?:[^"\\]|\\[\s\S])*"|'(?:[^']|'')*')(?=[ \t]*(?:[,\]}:#\r\n]|\Z))""")
# Lines in a quoted value: one line end is a blank, and each empty line after it is a line end. A "\" before the
# line end joins the two, but not over an empty line.
_FOLD = r"(?:(?<![ \t])[ \t]+)?(?:\r\n|\r|\n)((?:[ \t]*(?:\r\n|\r|\n))*)[ \t]*"
_YAML_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|(?:\r\n|\r|\n)[ \t]*|([\s\S]))|" + _FOLD)
_YAML_SIGNS = {"0": "\0", "a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r", "e": "\x1b", "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029"}


def _value(quoted):
    """What a quoted value says, by YAML's rules, which know more spellings than JSON's ("\\x60")."""
    def lines(more):
        return "\n" * len(re.findall(r"\r\n|\r|\n", more)) or " "
    s = quoted[1:-1]
    if quoted[0] == "'":
        return re.sub(_FOLD, lambda m: lines(m.group(1)), s).replace("''", "'")

    def one(m):
        if m.group(5) is not None:
            return lines(m.group(5))
        code = m.group(1) or m.group(2) or m.group(3)
        if code:
            return chr(int(code, 16)) if int(code, 16) <= 0x10FFFF else ""
        return _YAML_SIGNS.get(m.group(4), m.group(4)) if m.group(4) else ""
    s = _YAML_ESCAPE.sub(one, s)
    return s.encode("utf-16", "surrogatepass").decode("utf-16", "replace") if re.search("[\ud800-\udfff]", s) else s


@lru_cache(maxsize=1 << 16)  # each value is asked for several times per note
def _made_plain(v, vault):
    """The value as it may be written, when it would act where it is shown; else None."""
    new = _yaml(v, vault, own=True)  # a formula runs nothing by itself, and this one may be the user's
    return None if json.loads(new) == v else new


# No quoted value runs over a line that begins the next property or list item, no further in than itself: Obsidian gives none
# then, unless all the properties stand in one {...}.
_ONE_MAP = re.compile(r"\A\ufeff?---(?:[!&][^ \t\r\n]*(?=[ \t\r\n])|#[^\r\n]*(?=[\r\n])|[ \t\r\n\ufeff])*\{")
_NEXT_KEY = re.compile(r"[\r\n]( *)(?:-[ \t]|[^\s#][^\r\n]*?:(?=[ \t\r\n]|\Z))")


_COMMENT = re.compile(r"(?:(?<![^\r\n])|[ \t])#")


def _runs_over(head, m, starts):
    """Whether a quoted value would run over a line that begins the next property or list item: one no further in than
    the property or the dash it belongs to. Asked of Obsidian's own cache, form by form."""
    if "\n" not in m.group(2) and "\r" not in m.group(2):
        return False
    q = m.start(2)
    n = bisect_right(starts, q) - 1
    line, in_brackets, end = head[starts[n]:q], False, starts[n]
    while end:  # the last sign above, but for comments
        while end and head[end - 1] in " \t\r\n":
            end -= 1
        in_brackets = head[end - 1:end] in ("{", "[", ",")
        note = None if in_brackets else _COMMENT.search(head, starts[bisect_right(starts, max(end - 1, 0)) - 1], end)
        if not note:
            break
        end = note.start()
    own = re.match(r"( *)((?:- +)*)[ \t]*(.*)", line, re.S)
    if not own.group(2) + own.group(3) or own.group(3)[:1] in tuple("]},") or in_brackets or not own.group(2) and own.group(3)[:1] in ("!", "&", "[", "{"):
        within = 0  # the value on a line of its own, or in brackets that an earlier line opens
    elif own.group(3)[:1] in ("", "{", "[", "!", "&", "?"):
        within = len(own.group(1)) + own.group(2).rstrip(" ").rfind("-") if own.group(2) else len(own.group(1))
    else:
        within = len(own.group(1) + own.group(2))
    return any(len(k.group(1)) <= within for k in _NEXT_KEY.finditer(m.group(2)))


def _live_quotes(head, vault=None):
    """(match, value, value as it may be written) of the quoted values that would act where they are shown. A quote
    in an unquoted value ("2024, '") begins none, but looks like it: so behind a harmless one the search goes on
    right after its first quote, not after its end. (Each quote ends at the next of its kind: no head makes that slow.)"""
    at, lines = 0, not _ONE_MAP.match(head)
    starts = [0, *(k.end() for k in re.finditer(r"[\r\n]", head))]
    while m := _QUOTED.search(head, at):
        v = "" if lines and _runs_over(head, m, starts) else _value(m.group(2))
        new = _made_plain(v, vault) if v else None
        if new:
            yield m, v, new
        at = m.end() if new else m.start(2) + 1


def _live_values(head, vault=None):
    """(match, value) of the properties whose value would act where it is shown: a dashboard draws it
    as Markdown. In the file it can be written so that no other rule sees it ("\\u0060")."""
    return [(m, v) for m, v, _ in _live_quotes(head, vault)]


def _plain_values(head, vault, may):
    for _ in range(4):  # what looked like a value can hold the first quote of a real one
        left, out, last = Counter(may), [], 0
        for m, v, new in _live_quotes(head, vault):
            if left[_key(v)] > 0:
                left[_key(v)] -= 1
                continue
            out += [head[last:m.start(2)], new]
            last = m.end()
        if not out:
            return head
        head = "".join(out) + head[last:]
    return _flat(head)


def _parts(note):
    """The properties and the text: Obsidian reads each by itself."""
    m = _HEAD.match(note)
    return (note[:m.end()], note[m.end():]) if m else ("", note)


def _marked(text, done):
    """Where `done` has an invisible character that `text` hasn't: _plain_markup changes nothing else."""
    out, i = [], 0
    for ch in done:
        if i < len(text) and ch == text[i]:
            i += 1
        else:
            out.append(i)
    return out


# HTML that goes on over empty lines, at the start of a line: a word about `<script>` in a sentence opens nothing.
_RAW = re.compile(r"^(?:[ \t>*+.)0-9-]|\[[^\]\n]\]|" + _FOOTNOTE + r")*<(?:(pre|script|style|textarea)(?![a-z0-9-])|(\?)|(!\[CDATA\[))", re.I | re.M | re.A)
# HTML that Obsidian may take as a block up to the next empty line: a fence in it is text. Which tags it takes, and how whole they must be,
# isn't asked: any at a line's start makes the fence below doubtful, but for one that stands within a line of text.
_HTML_BLOCK = re.compile(r"^(?:[ \t>*+.)0-9-]|\[[^\]\n]\]|" + _FOOTNOTE + r")*</?(?:(?!(?:a|abbr|audio|b|bdi|bdo|big|br|button|cite|code|data|del|dfn|em|font|i|img|ins|kbd|label|mark|nobr|picture|q|ruby|s|samp|small|span|strike|strong|sub|sup|time|tt|u|var|video|wbr)(?![a-z0-9-]))[a-z]|"
                         r"""[a-z](?:"[^"\n]*"|'[^'\n]*'|[^<>"'\n])*>[ \t]*$)""", re.I | re.M | re.A)
_RAW_END = {1: re.compile(r"</(?:pre|script|style|textarea)>", re.I), 2: re.compile(r"\?>"), 3: re.compile(r"\]\]>")}
# What may stand between `<code>` and a query in it, a sign as an entity, and another tag in the paragraph.
_CODE_GAP = re.compile(r"(?:<[^<>]*>|[>*_~`\\" + re.escape(_TRIM) + "\r\n]|&(?:nbsp|Tab|NewLine);)*")
_SIGN_IN_CODE = re.compile("&(?:#|equals|dollar|bne)")
_OTHER_TAG = re.compile(r"</?(?!code|https?:|[^ <>]*@)[a-z]", re.I | re.A)
_OPEN_QUOTE = re.compile(r"""=[ \t\r\n]*(?:(")[^"]*|(')[^']*)\Z""")


def _spans(text, vault=None, zones=True):
    """(start, end) of each piece of `text` that a plugin or Obsidian would act on, as a whole: the
    command, the code block, the code sample, the tag, the embed."""
    if _plain(text, vault) == text and (zones or "<" not in text):
        return []
    text = re.sub(r"\r(?!\n)", "\n", _no_nought(text))  # a line end too, and no place moves

    ahead = {}  # each sign's next place: looked for once, however many pieces lack it

    def find(e, at):
        since, k = ahead.get(e, (0, -2))
        if k == -2 or at < since or 0 <= k < at:
            k = text.find(e, at)
            ahead[e] = at, k
        return k

    behind = {}  # and its last place before one, for places that only go forward

    def back(e, at):
        since, k = behind.get(e, (0, -1))
        if at < since:
            since, k = 0, -1
        k = max(k, text.rfind(e, since, at))
        behind[e] = at, k
        return k

    def until(at, *ends):
        found = [k + len(e) for e in ends if (k := find(e, at)) >= 0]
        line = find("\n", at)
        return min(found) if found else line if line >= 0 else len(text)
    # What ends a paragraph: a line of blanks, but not one with a tab. Open HTML and a link's name go on over blanks too.
    blank, empty, maybe = ([m.start() for m in re.finditer(r"\n(?=%s\n)" % x, text)] for x in ("[ >]*\r?", "\r?", r"[ \t>\r]*"))

    def goes_on(at, stop, html=True):
        """Whether what is open at `at` can reach as far as `stop`: over an empty line only where such HTML may be open. Else its
        piece is its line, and a line that is added below changes nothing of the user's."""
        j = bisect_left(empty, at)
        return j == len(empty) or stop <= empty[j] or html and in_raw(at)

    def in_raw(at):
        k = bisect_left(raw_from, at)
        return k > 0 and at < raw[k - 1][1]

    def line_end(at):
        return line if (line := find("\n", at)) >= 0 else len(text)

    def still_open(tick, a):
        """Whether this backtick opens a code sample that goes on to the line of `a`: one by itself, with no partner above it."""
        k, singles = bisect_left(blank, a), ticks.get(1, ())
        n = bisect_left(singles, tick)
        since = blank[k - 1] if k else -1
        return n < len(singles) and singles[n] == tick and tick > since and (n - bisect_left(singles, since)) % 2 == 0

    ticks = {}
    for m in re.finditer("`+", text):
        ticks.setdefault(len(m.group()), []).append(m.start())

    def sample(tick, a):
        """A code sample from its first backtick, with every one that touches it: no blank line stands in one."""
        k, last = bisect_left(blank, a), tick
        while tick > 0 and text[tick - 1] == "`":
            tick -= 1
        many = last + 1 - tick
        same = ticks.get(many, ())  # it ends at as many as it began with
        n = bisect_left(same, a)
        end = same[n] + many if n < len(same) else len(text)
        end = min([end, *blank[k:k + 1]])
        while text[end - 1] == "`" and text[end:end + 1] == "`":
            end += 1
        return tick, end
    tag_ends = [m.end() for m in re.finditer(r"</(?:code|pre)[ \t]*>", text, re.I)]
    code_ends = [m.end() for m in re.finditer(r"</code[ \t]*>", text, re.I)]
    fences, known = list(_FENCE_LINE_ANY.finditer(text)), {}
    fence_ends, places = [m.end() for m in fences], [_place(m.group(1)) for m in fences]

    def may_close(k, n):
        sign, m = fences[k].group(2), fences[n]
        return m.group(2)[0] == sign[0] and len(m.group(2)) >= len(sign) and not m.group(3).strip(" \t\r")

    def closing(k):
        """The fence that ends the block which this one may open, for certain; none: 0. Every line between must stand in
        the same quotes and lists: Obsidian is generous with one that doesn't."""
        if k not in known:
            n = next((n for n in range(k + 1, min(k + 60, len(fences)) if places[k] is not None else 0) if may_close(k, n) and _closes(places[k], fences[n].group(1))), 0)
            known[k] = n if n and all(_within(places[k], x) for x in text[fence_ends[k] + 1:fences[n].start()].split("\n")[:-1]) else 0
        return known[k]

    def fenced(k):
        """Where the block that this fence may open ends for certain: which fences open one and which close one can't be
        told from outside (a quote or a list ends it too), so any may, and in doubt the block goes on."""
        return fences[closing(k)].start() if closing(k) else len(text)

    def is_text(k, n):
        """Whether the fence `k` may be text, so that `n` begins a block instead of ending one."""
        a, b, info = fences[k].start(), fences[n].start(), fences[k].group(3)
        j = bisect_left(empty, a - 1) - 1
        since = empty[j] if j >= 0 else -1
        def between(places):
            return bisect_right(places, since) < bisect_left(places, a)
        name = bisect_left(names, a) - 1
        above, before = text[text.rfind("\n", 0, max(a - 1, 0)) + 1:max(a - 1, 0)], fences[k].group(1)
        above = above.strip(" >") or above.count(">") > before.count(">")  # a deeper quote's empty line ends no more than that quote
        return (between(html) and bisect_left(maybe, fence_ends[k]) < bisect_left(maybe, b - 1)
                or name >= 0 and (name_ends[name] > since or text[_BLANK_OR_QUOTE.match(text, since + 1).end():a][:1] in tuple("\"'(<"))  # its address or title comes later
                or bool(brackets) and brackets[0] < a and "]:" in text[a:b]
                or address < a
                or before[:1] == " " and "\t" in fences[n].group(1)  # Obsidian takes the item's columns away, and the whole tab
                or "|" in info or bool(above and _NO_LIST_BELOW.search(before)) or ends_in(a, b))

    def closed():
        """Which fences end a block for certain, so that they open none: the one that closes a block whose fence is no
        text. That has a language (such a fence closes nothing), or no block is open above it."""
        sure, k, at, free = [False] * len(fences), 0, 0, True  # free: no block is open here, for certain
        while k + 1 < len(fences):
            free = free and not _FENCE_SIGNS.search(text, at, fences[k].start())
            n = closing(k)
            if n and (free and not any(may_close(k, x) for x in range(k + 1, n)) or n == k + 1 and fences[k].group(3).strip()) and not is_text(k, n):
                sure[n], at, k = True, fence_ends[n], n + 1
            else:
                free, k = False, k + 1
        return sure
    sure = [False] * len(fences)
    if len(fences) > 1:
        html, brackets = ([m.start() for m in x.finditer(text)] for x in (_HTML_LINE, _OPEN_BRACKET))
        def footnote(at):  # and not the end of a name that is open above
            since = bisect_left(empty, at) - 1
            return _NOTE_NAME.search(text, max(0, at - 200), at) and bisect_right(brackets, empty[since] if since >= 0 else -1) == bisect_left(brackets, at)
        links, address = [m for m in _LINK_NAME.finditer(text) if not footnote(m.start())], _unclosed(_ADDRESS_IN, text)
        names, name_ends = [m.start() for m in links], [m.end() for m in links]
        ends_in = _long(text)
        sure = closed()
    raw = []  # from where to where HTML is open that goes on over empty lines
    surely = _sure_code(text) if "<" in text else []

    begins = {}

    def in_block(a, b):
        """Whether this stands in a code block: in what surely is one, or in what a fence surely closes."""
        k, n = bisect_right(surely, (b, len(text) + 1)), bisect_left(fence_ends, a) - 1
        return bool(k and b <= surely[k - 1][1] or n >= 0 and not sure[n] and closing(n) and fences[closing(n)].start() >= b and opens(n))

    def opens(n):
        """Whether this fence begins a block: not where it is text to Obsidian, as below a tag up to the next empty line."""
        if n not in begins:
            a = fences[n].start()
            j = bisect_left(empty, a) - 1
            k = bisect_left(raw, (a, 0))
            begins[n] = not (k and a < raw[k - 1][1] or is_text(n, closing(n)) or _HTML_BLOCK.search(text, empty[j] + 1 if j >= 0 else 0, a))
        return begins[n]
    for m in _RAW.finditer(text) if "<" in text else ():
        if (not raw or m.start() >= raw[-1][1]) and not in_block(m.start(), m.end()):  # in a code block it opens nothing
            shut = _RAW_END[m.lastindex].search(text, m.end())
            raw.append((m.start(m.lastindex) - 1, shut.end() if shut else len(text) + 1))
    raw_from = [a for a, _ in raw]

    run, asked, content = [0, 0], [-1, 0], {}  # the last indented block; the last line; where a fence's text begins

    def block(line, end):
        """The end of the code block that begins at this line, else the line's: Dataview takes it as a whole."""
        if asked[0] != line:
            asked[:] = line, _block(line)
        return max(end, asked[1])

    def _block(line):
        end = 0
        if not run[0] <= line < run[1] and _INDENTED.match(text, line):
            run[:] = line, line + len(_INDENTED_BLOCK.match(text, line).group().rstrip())
        if run[0] <= line < run[1]:
            end = max(end, run[1])  # and it can be the first line in a fence as well
        k = bisect_right(fence_ends, line) - 1
        if k >= 0 and k not in content:
            content[k] = _BLANK_OR_QUOTE.match(text, fence_ends[k]).end()
        if k < 0 or content[k] < line or sure[k]:
            return end
        return max(end, fenced(k))
    spans, end = [], True
    for m in _TEMPLATER.finditer(text):
        if m.expand("\\1\u200b\\2") != m.group(0):
            if end and (end is True or end.start() < m.end()):  # looked for once for all the signs before it
                end = _COMMAND_END.search(text, m.end())  # none behind one: none behind the next
            line = until(m.end(), ">") if m.group(2)[0] == "<" else -1  # only a tag behind it: no command for certain, its end will do
            line = line_end(m.end()) if line > 0 and not goes_on(m.start(), line, html=False) else line
            stop = line if line >= 0 else end.end() if end else line_end(m.end())  # without an end: words about it
            if line < 0 and m.group(0) != "<%" and not goes_on(m.start(), stop):  # "<%" is read in the file's text, any other in the text as drawn
                stop = line_end(m.end())
            spans.append((m.start(), stop))
    html_from, gap = {}, (0, 0)  # whether a paragraph has another tag; the last row of what may stand before a query
    tags, starts = [], tuple(p for names in dataview_names(vault)[1:] for p in names)
    for at in _marked(text, _plain_markup(text, zones)):
        if text.startswith("![", at - 1):
            stop = until(at, "]]") if text.startswith("![[", at - 1) else until(at, ")")
            spans.append((at - 1, stop if goes_on(at, stop, html=False) else line_end(at)))
        else:  # a tag, or the class in one
            start = max(back("<", at), back("\n", at) + 1)  # the class can stand in no tag at all
            stop = max(at, until(at, ">"))
            quoted = at == start + 1 and any(-1 < find(q, start) < stop for q in "\"'") and _TAG_START.match(text, start)
            quote = _OPEN_QUOTE.search(text, max(start, stop - 3000), stop - 1) if quoted else None
            if quote and (shut := find(quote.group(1) or quote.group(2), stop)) >= 0 and (shut := find(">", shut)) >= 0:
                stop = shut + 1  # this ">" stands in a value
            elif not goes_on(start, stop) or text[stop - 1:stop] != ">":  # no ">" in its paragraph (`<?php`)
                stop = max(at, line_end(start))
            elif _CODE_START.match(text, start):  # with what it holds, up to its end or an empty line
                begin, k, j = stop, bisect_left(tag_ends, stop), bisect_left(blank, stop)
                stop = max(stop, min([*tag_ends[k:k + 1], *blank[j:j + 1]], default=len(text)))
                # A query in it that has no end in its paragraph: where another tag is open as well, a browser puts all below into it.
                k = bisect_left(code_ends, begin)
                far = code_ends[k] if k < len(code_ends) else len(text)
                sampled = text[start - 1:start] == "`" == text[begin:begin + 1]  # words about the tag
                if far > stop and text[start + 1:start + 5].lower() == "code" and not sampled and not in_block(start, begin):
                    n = bisect_left(empty, start)
                    if n not in html_from:
                        since, ends = empty[n - 1] + 1 if n else 0, empty[n] if n < len(empty) else len(text)
                        html_from[n] = bool(_OTHER_TAG.search(text, since, ends) or _HTML_BLOCK.search(text, since, max(since, back("\n", start))))
                    if not gap[0] <= begin < gap[1]:
                        gap = begin, _CODE_GAP.match(text, begin).end()
                    first = gap[1]
                    alone = start == back("\n", start) + 1 and begin == line_end(start)
                    below = first > (empty[n] if n < len(empty) else len(text))  # it begins in the next paragraph: the element is still open there
                    if (html_from[n] or below) and (text.startswith(starts, first) or _SIGN_IN_CODE.match(text, first)) or (alone or in_raw(start)) and any(-1 < find(p, start) < far for p in starts):
                        stop = far
            elif at == start + 1 and not _TAG_START.match(text, start) and (line := find("\n", start)) >= 0:
                stop = min(stop, line)  # one that only shows something: a ">" in what is added below is none of its
            spans.append((start, stop))
            if not -1 < find("\n", start) < stop:  # over lines it may be none
                tags.append((start, stop))
    closers = {sign: [(m.start(2), len(m.group(2)), m.end()) for m in fences if m.group(2)[0] == sign and not m.group(3).strip(" \t\r")] for sign in "`~"}
    for a, b, _ in _live_fences(text, vault):
        begin = back("\n", a) + 1
        if _ANY_MARKS.match(text, begin).end() < a or text[a] == "`" and "`" in text[a:line_end(b)].lstrip("`"):
            spans.append((begin, line_end(b)))  # words about a block: none can open here
            continue
        signs = len(text[a:b]) - len(text[a:b].lstrip(text[a]))
        here = closers[text[a]]
        k = bisect_left(here, (b, 0, 0))
        end = next((end for _, size, end in here[k:k + 60] if size >= signs), len(text))  # a line that closes it, not the same signs somewhere
        spans.append((back("\n", a) + 1, end))
    first, marks = "".join(p[0] for p in dataview_names(vault)[1]), (-1, 0)
    tags = [(-1, -1), *_joined(sorted(tags))]
    tag_starts = [list(t) for t in tags]
    lines, seen = set(), (-1, 0)  # a backtick, and where the first sign behind it stands that isn't blank, ">" or "$"
    for a, b, _ in _live_pieces(text, vault):
        if a < tags[bisect_left(tag_starts, [a, 0]) - 1][1]:
            continue  # it stands in a tag, and belongs to that
        tick, line = back("`", a), back("\n", a) + 1
        if tick >= line and tick != seen[0]:
            seen = tick, _BEHIND_TICK.match(text, tick + 1).end()
        if tick >= line and seen[1] >= a:  # a code sample
            spans.append(sample(tick, a))
        else:  # the line, from its start: what stands before the sign can make it one
            end = find("\n", b)
            end = end if end >= 0 else len(text)
            if marks[0] != line:
                marks = line, _ANY_MARKS.match(text, line).end()
            begins = a <= marks[1] or a == marks[1] + 1 and text[marks[1]] in first  # only a sign can begin a query
            spans.append((line, block(line, end) if begins else end))
            lines |= {a, a - 1}
    for a, b, _ in _live_code(text, vault):
        tick = text.rfind("`", 0, a)
        if a not in lines or text[a - 1] == "`" or still_open(tick, a):
            spans.append(sample(tick, a))
    # Open signs in a row all end at the same place, each piece inside the one before. The first says it
    # all and the last few are enough to find the user's behind it: the memory grows with the text, not its square.
    ends = {}
    for a, b in sorted(set(spans)):
        ends.setdefault(b, []).append(a)
    return sorted(((a, b) for b, at in ends.items() for a in (at if len(at) <= 20 else [at[0], *at[-19:]])), key=lambda s: (s[0], -s[1]))


def _key(piece):
    """A piece as it is compared: a command reads a file's "\\r\\n" as "\\n" and writes the system's own."""
    return piece.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def active_pieces(note, vault=None, zones=True):
    """The pieces themselves, with how often each is there. `zones`: False for what is the user's: the tags in their code count too,
    since what a page brings along above can turn a sure code block into an unsure one."""
    head, body = _parts(note)
    all_ = Counter([_key(t[a:b]) for t in (head, body) for a, b in _spans(t, vault, zones)] + [_key(v) for _, v in _live_values(head, vault)])
    return Counter({p: 1 if _ends(p) else n for p, n in all_.items()})


def _ends(piece):
    """An end tag starts nothing, so its number says nothing: the web's `</iframe>` above the user's
    frame doesn't use up the one the user's needs."""
    return piece.startswith("</")


_FLAT = re.compile(r"[<`~%&$=!]|:(?=:)|\](?=\()|#(?=x?[0-9a-zA-Z]+;)|\\(?:x[0-9a-fA-F]{2}|u(?![dD][89a-fA-F])[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})|" + _TEX.pattern + "|" + _BLOCK_NAME.pattern, re.M)


def _flat(text):
    """`text` with no sign left that could start anything. For when the rule itself fails."""
    return _FLAT.sub(lambda m: (_ZW if m.group() == "=" else "") + m.group() + _ZW, text)


_LINE_END = re.compile(r"\r\n|\r|\n")


def _settle(note, was=(), vault=None, relink=None):
    """`note` as it may be written. `was`: the texts it was made from (the note as it is on disk, the
    pages merged into it), whose active pieces are the user's and stay, word for word. `relink`: the
    command's own change of links, which may change such a piece too. A piece that isn't in `was`,
    or only as text there, is made plain. A code block doesn't matter, here or there. A new note
    has no `was`."""
    if note in was:
        return note
    head, body = _parts(note)
    if _plain(head, vault) == head and _plain(body, vault) == body and not _live_values(head, vault):
        return note
    may = Counter()
    for old in was:
        for piece, n in active_pieces(old, vault, zones=False).items():
            may[piece] += n
            if relink and (changed := _key(relink(piece))) != piece:
                may[changed] += n
    mine = _same_lines(body, was)  # not as the command changed them: a link taken out can join two harmless parts
    if not may and not mine:
        return _all_plain(_plain_values(head, vault, may), vault) + _all_plain(body, vault)
    left, out, there = Counter(may), [], set(note)
    hold = next(c for n in chain(range(0xE010, 0xF900), range(0xF0000, 0x10FFFE)) if (c := chr(n)) not in there)
    whole = head, body
    lines = {line for old in was for line in _LINE_END.split(old)}
    head = _plain_values(head, vault, may)
    inside = set()
    if mine:  # what stands in lines of the user's that are still there is theirs before anything else
        pieces = _spans(body, vault, zones=False)
        firsts = [a for a, _ in mine]
        for s, (a, b) in zip(pieces, _without_end(body, pieces)):
            if (k := bisect_right(firsts, a)) and b <= mine[k - 1][1]:
                inside.add(s)
                p = _key(body[s[0]:s[1]])
                left[p] -= left[p] > 0 and not _ends(p)
    for text in (head, body):
        spans, stay = _spans(text, vault, zones=False), set(inside) if text is body else set()
        begins = [0, *(m.end() for m in _LINE_END.finditer(text))]
        old = [line in lines for line in _LINE_END.split(text)]
        for first in (True, False):  # those in a line that was there go first: a page can bring the same piece
            for a, b in spans:
                p = _key(text[a:b])
                if left[p] > 0 and (a, b) not in stay and (not first or old[bisect_right(begins, a) - 1]):
                    left[p] -= not _ends(p)
                    stay.add((a, b))
        if text is body and mine:
            mine = _whole(mine, _without_end(text, [s for s in spans if s not in stay]), text)
        out.append([text, [s for s in spans if s in stay]])
    # A new piece can begin inside one that stays: the end of the user's "`= x`" and a "=" behind it. Then a mark goes
    # between the two; if that doesn't do, the pieces it begins in don't stay.
    marked = [set(), set()]
    for _ in range(8):
        groups = [_joined(pieces) for _, pieces in out]
        parts = [_with(text, stay, marks, hold, vault) for (text, _), stay, marks in zip(out, groups, marked)]
        own = ()
        if mine:  # the rest is judged as if nobody knew of them; now they are put back, word for word
            low, places, own = _put_back(body, *parts[1], groups[1], mine)
            parts[1] = low, places
        done = "".join(part for part, _ in parts)
        new = active_pieces(done, vault) - may
        fresh = [[s for s in _spans(part, vault) if _key(part[s[0]:s[1]]) in new] for part, _ in parts] if new else ()
        if new and mine:  # what stands in the user's own lines, whole, is no new piece
            firsts = [a for a, _ in own]
            fresh[1] = [s for s, (a, b) in zip(fresh[1], _without_end(low, fresh[1])) if not ((k := bisect_right(firsts, a)) and b <= own[k - 1][1])]
            values = [_key(v) for _, v in _live_values(parts[0][0], vault)]
            new &= Counter([_key(part[a:b]) for (part, _), spans in zip(parts, fresh) for a, b in spans] + values)
        if not new:
            return done
        changed = False
        for n, (part, places) in enumerate(parts):
            starts = [a for a, _ in fresh[n]]
            gone = []  # where in the text a new piece begins
            for (a, b), (first, end) in zip(places, groups[n]):
                here = starts[bisect_left(starts, a):bisect_left(starts, b)]
                if here and end in marked[n]:
                    gone += [first + at - a for at in here]
                changed |= bool(here)
                marked[n] |= {end} if here else set()
            out[n][1] = [(a, b) for a, b in out[n][1] if bisect_left(gone, a) == bisect_left(gone, b)]
        if not changed:  # it begins outside them all: the pieces it runs through don't stay
            for n, (part, places) in enumerate(parts):
                over = fresh[n]
                if n and mine:  # lines it runs through are judged piece by piece
                    ran = list(_without_end(part, over))
                    kept = [m for m, (a, b) in zip(mine, own) if not any(x < b and y > a and not (a <= x and y <= b) for x, y in ran)]
                    changed |= len(kept) != len(mine)
                    mine = kept
                reach = [0]  # how far the first k of them go: in order by their start, looked up instead of tried one by one
                for _, y in over:
                    reach.append(max(reach[-1], y))
                froms = [x for x, _ in over]
                drop = [g for (a, b), g in zip(places, groups[n]) if reach[bisect_left(froms, b)] > a]
                begins = [x for x, _ in drop]  # groups don't overlap: only the last that begins before a piece can hold it
                keep = [(a, b) for a, b in out[n][1] if not (k := bisect_right(begins, a)) or b > drop[k - 1][1]]
                changed |= len(keep) != len(out[n][1])
                out[n][1] = keep
        if not changed:
            break
    return _all_plain(_plain_values(whole[0], vault, Counter()), vault) + _all_plain(whole[1], vault)


_WHOLE_LINK = re.compile(r"\[\[[^\[\]\n]*\]\]")
_ONLY_A_LINK = re.compile(r"""[ \t]*(?:-[ \t]+)?(?:[\w-]+:[ \t]+)?(["']?)(\[\[[^\[\]|\r\n]*\]\])\1[ \t]*""")  # a property's line, or its value
_FIRST_LINK = re.compile(r"(?:(?<![^\n])|(?<=\n))(?:[-*+] |\| ?)(\[\[[^\[\]|\n]*\]\])")  # begins a list's item or a table's row: nothing before it can take it in
_INNER_ITEM = re.compile(r"[ \t>]+(?:[-*+]|[0-9]+[.)])[ \t]")
_RAW_DOLLAR = re.compile(r"\$|\\x24|\\u0024|\\U00000024")


def _tex_hides(text):
    """Whether TeX could draw signs of this elsewhere, or not at all: a command, or something above and below. (As one pattern it took the
    square of the length on a row of "^".)"""
    return "\\" in text and bool(re.search(r"\\[A-Za-z]", text)) or "^" in text and ("_" in text or "'" in text)


def _says_nothing(inner):
    """Whether TeX can make no other signs of this than stand there, and no two colons meet: with "%" for a comment, or for a sign."""
    return all(not _tex_hides(text) and all(re.search(r"[^\W_]", part) for part in text.split(":")[1:-1]) for text in (inner, re.sub(r"%[^\n]*", "", inner)))


def _but_for_links(old, now):
    """Whether `now` is `old` with a link renamed or taken out: in each link's place another one stands, or a few plain words."""
    first, *rest = _WHOLE_LINK.split(old)
    if not rest or not now.startswith(first):
        return False
    at, last = len(first), rest.pop()
    for part in [*rest, None]:
        end = len(now) - len(last) if part is None else now.find(part, at)
        said = now[at:end]
        if end < at or not (_WHOLE_LINK.fullmatch(said) or len(said) < 300 and not re.search(r"[$\n]", said) and _says_nothing(f": {said} :")):
            return False
        at = end + len(part or "")
    return now.endswith(last)


def _doubtful(text):
    """[(start, end)] where a "$" may be none to Obsidian, since something can be open there: in each paragraph from a tag, a backtick with a
    backslash or one that nothing closes, and between two backticks."""
    out, at = [], 0
    for end in [*(m.start() for m in re.finditer(r"\n[ \t]*(?=\n)", text)), len(text)] if "`" in text or "<" in text else ():
        first = min((i for i in (text.find("<", at, end), text.find("\\`", at, end)) if i >= 0), default=end)
        runs = [m.span() for m in re.finditer("`+", text[at:end])]
        later = {}
        for k in range(len(runs) - 1, -1, -1):
            later.setdefault(runs[k][1] - runs[k][0], []).append(k)
        k = 0
        while k < len(runs):
            same = later[runs[k][1] - runs[k][0]]
            while same and same[-1] <= k:
                same.pop()
            if not same:
                first = min(first, at + runs[k][0])
                break
            out.append((at + runs[k][0], at + runs[same[-1]][1]))
            k = same[-1] + 1
        if first < end:
            out.append((first, end))
        at = end
    return out


_ANY_LETTER = re.compile(r"[^\W_]|\u200b")
_LOOSE_COLON = re.compile(r"(?<!\u200b):|:(?!\u200b)")
_TEX_COLON = re.compile(r"\\(?:[A-Za-z]*colon[A-Za-z]*|(?:ratio|proportion|tag|label|char|mathchar|mathchoice|sideset|unicode|symbol|U)(?![A-Za-z]))", re.I)


def _joins_no_colons(formula, alone=True):
    """Whether TeX can bring no two colons together in this: between two of them, and beside a lone one, stands a letter or our sign, and nothing
    in it draws a colon (or writes one into the page: a name of `\\tag`) or leaves out what stands between two. `alone`: False for what stands
    between any two "$", where a colon beside one is the text's."""
    for text in {said := unescape(formula), re.sub(r"%[^\n]*", "", said)}:
        parts = text.split(":")
        if _TEX_COLON.search(text) or alone and len(parts) > 1 and not all(_ANY_LETTER.search(part) for part in parts) or len(parts) > 2 and _tex_hides(text) and _LOOSE_COLON.search(text):
            return False
    return True


def _may_stay(text):
    """The formulas in what the user typed, or in a new note, that may stay. Which "$" Obsidian pairs up can differ from what `_formulas` sees
    (an address holds one, a line begins with one). So all of the paragraph is asked: two colons with no letter between them anywhere in it,
    or between any two "$" what TeX could join, and no formula in it stays."""
    ends, signs, asked, budget = [-1, *(m.start() for m in _PARAGRAPH.finditer(text)), len(text)], [i for i, c in enumerate(text) if c == "$"], {}, 3_000_000
    for a, b in _formulas(text):
        end = b if b > a + 2 else len(text)  # a "$$" without a second one takes in all that stands below
        begin, end = ends[bisect_right(ends, a) - 1] + 1, max(end, ends[min(bisect_left(ends, end), len(ends) - 1)])
        if (begin, end) not in asked:
            budget -= end - begin
            some = signs[bisect_left(signs, begin):bisect_left(signs, end)]
            said = unescape(text[begin:end]) if budget > 0 else ""
            asked[begin, end] = budget > 0 and all(_ANY_LETTER.search(part) for one in {said, re.sub(r"%[^\n]*", "", said)} for part in one.split(":")[1:-1]) \
                and all(_joins_no_colons(text[i:k + 1], False) for i, k in zip(some, some[1:]))
        budget -= b - a
        if asked[begin, end] and budget > 0 and _joins_no_colons(text[a:b if b > a + 2 else len(text)]):
            yield a, b


_PRIME, _BASE = 2 ** 61 - 1, 2 ** 40 + secrets.randbits(59)


def _saying(text):
    """What says a formula of this text as it is compared: a long one by its length and a number that every letter changes. One pass over
    the text is enough for all of them: there can be a "$" in every word, all with the same far end."""
    sums = []

    def said(a, b):
        if b - a < 600:
            return text[a:b]
        if not sums:
            sums.extend(accumulate(map(ord, text), lambda h, c: (h * _BASE + c) % _PRIME, initial=0))
        return b - a, (sums[b] - sums[a] * pow(_BASE, b - a, _PRIME)) % _PRIME
    return said


def _as_before(text, was, plain=True, own=(), typed=()):
    """`text` without the formulas that weren't in `was`, the texts it was made from: the "$" that opens such a one gets a backslash, or
    is `＄` where no backslash can be trusted. What keeps a page's "$" harmless stands around it, and a command can take that away.
    A formula counts as one of before if the same stood there, but for the links in it. So does what goes from one link of the user's to
    another, if nothing can come of it: only an older Athena or the user has a "$" in a link. When in doubt it is new.
    `plain`: False in a property, where a backslash would be seen. `own`: links that are a property's whole value.
    `typed`: what the user typed just now, or the whole of a new note: a formula of these counts as one of before if it joins no two colons."""
    if text.count("$") < 2 or not _formulas(text):
        return text
    olds, changing, links, lines = Counter(), {}, set(own), set()
    for old in was:
        lines.update(old.split("\n"))
        said = _saying(old)
        for a, b in _formulas(old):
            olds[said(a, b)] += 1
            link = old.find("[[", a, min(b, a + 5000))
            if link >= 0 and b - a < 5000:
                changing.setdefault(old[a:min(link, a + 8)], []).append((old[a:b], said(a, b)))
        links.update(link for link in _WHOLE_LINK.findall(old) if "$" in link)
    for new in typed:
        said = _saying(new)
        olds.update(said(a, b) for a, b in _may_stay(new))
    for _ in range(12 if len(text) > 50000 else 60):  # with one "$" less, two others can be a pair
        left, other, gone, at, budget = Counter(olds), [], [], 0, 3_000_000
        doubt = _joined(sorted((*_doubtful(text), *_seems_code(text))))
        begins, said = [a for a, _ in doubt], _saying(text)
        for a, b in _formulas(text):
            if a >= at and left[(it := said(a, b))] > 0:
                left[it] -= 1
                # It is read as one, so what closes it opens no other; but not a "$$" without a second one, nor where something may be open.
                at = b if b > a + 2 and not ((k := bisect_right(begins, a)) and a < doubt[k - 1][1]) else a + 1
            elif a >= at:
                other.append((a, b))
        stand = sorted({*(m.span() for m in _WHOLE_LINK.finditer(text) if m.group() in links), *(m.span(1) for m in _FIRST_LINK.finditer(text) if "$" in m.group(1))})
        froms = [a for a, _ in stand]
        linked = lambda i: (k := bisect_right(froms, i)) > 0 and i < stand[k - 1][1]
        rows = [0, *(m.end() for m in re.finditer("\n", text))]
        known, cut, signs = {}, {}, [i for i, c in enumerate(text) if c == "$"]

        def stood(i):  # in a line that was there before
            k = bisect_right(rows, i) - 1
            if k not in known:
                known[k] = text[rows[k]:rows[k + 1] - 1 if k + 1 < len(rows) else len(text)] in lines
            return known[k]

        def cuts(i):
            k = bisect_right(rows, i) - 1
            if k not in cut:
                cut[k] = _cut_line(text, i)
            return cut[k]
        for a, b in other:
            now, budget = text[a:b] if b - a < 5300 else "", budget - 200
            for k in range(1, 9) if now and budget > 0 else ():
                old = next((it for old, it in changing.get(now[:k], ())[:50] if left[it] > 0 and _but_for_links(old, now)), None)
                budget -= len(now) * min(len(changing.get(now[:k], ())), 50)
                if old:
                    left[old] -= 1
                    break
            else:
                if linked(a) and linked(b - 1) and (budget := budget - (b - a)) > 0 and _says_nothing(text[a:b]):
                    continue
                if (linked(a), stood(a), a > 0 and text[a - 1] == "`" and text[a + 1:a + 2] == "=") > (linked(b - 1), stood(b - 1), False):
                    # The user's sign stays: the other one goes, and every one like it that could take its place.
                    end = text.find("\n\n", a)
                    gone += [i for i in signs[bisect_left(signs, b - 1):bisect_left(signs, end if end > b else len(text))] if i == b - 1 or not (linked(i) or stood(i))]
                else:
                    gone.append(a)
        if not gone:
            return text
        out, last = [], 0
        for i in sorted(set(gone)):
            two = 2 if text[i:i + 2] == "$$" else 1
            if i < last:
                continue
            out += [text[last:i], ("\\$" if plain and text[i - 1:i] != "\\" and not cuts(i) else "\uff04") * two]
            last = i + two
        text = "".join(out) + text[last:]
    return text.replace("$", "\uff04")


def _cut_line(text, i):
    """Whether Obsidian may cut letters off this line when it shows a list's item above alone: then a backslash can go too."""
    begin = text.rfind("\n", 0, i) + 1
    flush = text[begin:begin + 1] not in (" ", "\t", ">")
    for _ in range(200):
        if begin <= 0:
            return False
        end, begin = begin - 1, text.rfind("\n", 0, begin - 1) + 1
        line = text[begin:min(end, begin + 300)]
        if not line.strip():
            if flush:
                return False
            continue
        if _INNER_ITEM.match(line):
            return True
        flush = line[0] not in " \t>"
    return True


def _values(head):
    """[(start, end, value)] of every text among the properties, as YAML reads it; None if it can't."""
    m = re.match(r"\ufeff?---[ \t]*(?:\r\n|\r|\n)", head)
    end = re.search(r"---[ \t\r\n]*\Z", head)
    if not m or not end or end.start() < m.end():
        return None
    try:
        import yaml  # type: ignore
        out, todo, seen = [], [yaml.compose(head[m.end():end.start()], Loader=yaml.SafeLoader)], set()
    except Exception:
        return None
    while todo:
        node = todo.pop()
        if node is None or id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node.value, str):
            out.append((m.end() + node.start_mark.index, m.end() + node.end_mark.index, node.value))
        else:
            for part in node.value:
                todo += part if isinstance(part, tuple) else [part]
    return sorted(out)


def _head_as_before(head, was, typed=()):
    if len(_RAW_DOLLAR.findall(head)) < 2:
        return head
    read = _values(head)
    if read is None:
        return _lines_as_before(head, was, typed)
    olds = [v for old in was for _, _, v in (_values(old) or [(0, 0, line) for line in old.split("\n")])]
    for a, b, value in reversed(read):
        made = _as_before(value, olds, False, [value] if _ONLY_A_LINK.fullmatch(value) else (), [value] if typed else ())
        if made == value:
            continue
        raw, kept = head[a:b], [c == "$" for c in made if c in "$\uff04"]
        if len(_RAW_DOLLAR.findall(raw)) + raw.count("\uff04") == len(kept):
            n = iter(kept)
            raw = re.sub(_RAW_DOLLAR.pattern + "|\uff04", lambda m: m.group() if next(n) else "\uff04", raw)
        else:
            raw = _RAW_DOLLAR.sub("\uff04", raw)
        head = head[:a] + raw + head[b:]
    return head


def _lines_as_before(head, was, typed=()):
    """Properties that this YAML can't read, though Obsidian's may: each line as it stands, as quotes say it, and all of them as one text.
    A changed line with a new formula loses every "$"."""
    said = lambda text: re.sub(r"\\([\"\\/])", r"\1", _RAW_DOLLAR.sub("$", text))
    one = lambda text: re.sub(r"\s*\n\s*", " ", said(text))
    olds, lines = [line for old in was for line in old.split("\n")], head.split("\n")
    there, read = set(olds), [said(line) for line in olds]
    own = {m.group(2) for line in lines for m in (_ONLY_A_LINK.fullmatch(line), _ONLY_A_LINK.fullmatch(said(line))) if m}
    same = lambda text, before: _as_before(text, before, False, own, [text] if typed else ()) == text
    lines = [line if same(line, olds) and same(said(line), read) else _RAW_DOLLAR.sub("\uff04", line) for line in lines]
    if not same(one("\n".join(lines)), [one(old) for old in was]):
        lines = [line if line in there else _RAW_DOLLAR.sub("\uff04", line) for line in lines]
    return "\n".join(lines)


def settle(note, was=(), vault=None, relink=None, typed=()):
    """`_settle`, and no formula in it that wasn't in `was`: the last look at every note, whichever command writes it. In a new note, and in
    `typed`, what the user typed into one that is there, a formula stays if it joins no two colons (`_joins_no_colons`)."""
    was = [was] if isinstance(was, str) else [*was]
    done = _settle(note, was, vault, relink)
    if not _RAW_DOLLAR.search(done) or done in was:
        return done
    # A command reads each line end as "\n" and writes the system's own: they are compared as one kind, and each comes back as it was.
    alike = lambda text: _LINE_END.sub("\n", text) if "\r" in text else text
    (head, body), olds, new = _parts(alike(done)), [_parts(alike(old)) for old in was if old], not any(was)
    typed = [body] if new else [alike(_settle(text, (), vault)) for text in typed]
    made = _head_as_before(head, [h for h, _ in olds], new) + _as_before(body, [b for _, b in olds], typed=typed)
    if "\r" in done:
        ends = iter(_LINE_END.findall(done))
        made = re.sub("\n", lambda _: next(ends), made)
    return made


def _without_end(text, spans):
    """The pieces without a line end at their own end: a line of the user's has none either."""
    ends = {}
    for a, b in spans:
        if b not in ends:
            ends[b] = b - len(text[max(b - 9999, 0):b]) + len(text[max(b - 9999, 0):b].rstrip("\r\n"))
        yield a, max(a, ends[b])


def _same_lines(body, was):
    """[(start, end)] of the lines of `body` that stand in one of `was` too, in the same order, each used once."""
    text, runs = _LINE_END.split(body), []
    begins, used = [0, *(m.end() for m in _LINE_END.finditer(body))], [False] * len(text)
    often = Counter(text)
    for old in was:
        lines = _LINE_END.split(_parts(old)[1])
        here, there = Counter(lines), {line: k for k, line in enumerate(lines)}
        n, last, tail, head = 0, -1, 0, 0
        most = min(len(lines), len(text))
        while tail < most and not used[-1 - tail] and lines[-1 - tail] == text[-1 - tail]:
            tail += 1
        while head < most and not used[head] and lines[head] == text[head]:
            head += 1
        end = "\n".join(text[len(text) - tail:])
        if tail > head and f"\n{end}\n" not in "\n" + "\n".join(text[:len(text) - tail]) + "\n":
            # What is new stands above: the lines at the end are the user's, not their likes further up (unless all of them are there too).
            used[len(text) - tail:] = [True] * tail
            lines = lines[:len(lines) - tail]
        for k, line in enumerate(text):
            if used[k]:
                continue
            while n < len(lines) and lines[n] not in often:
                n += 1  # one that the command changed or took out
            if n < len(lines) and line == lines[n]:
                pass
            elif often[line] == 1 == here[line] and n <= there[line] < len(lines):  # it can be no other: go on from there, and take what stands above it
                n, up = there[line], 1
                while k - up > last and n - up >= 0 and not used[k - up] and text[k - up] == lines[n - up]:
                    used[k - up] = True
                    up += 1
            else:
                continue
            used[k], last, n = True, k, n + 1
    for k, one in enumerate(used):
        used[k] = one = one and "\0" not in text[k]  # that sign goes in any case
        if one:
            end = begins[k] + len(text[k])
            if runs and k and used[k - 1]:
                runs[-1][1] = end
            else:
                runs.append([begins[k], end])
    return [(a, b) for a, b in runs if b > a]


def _whole(mine, open_, text):
    """`mine` without the lines that a piece runs into or out of: something open there meets what is new."""
    out, firsts, ends = [], [a for a, _ in mine], [b for _, b in mine]
    cut = []  # what is taken out, as [start, end]
    for x, y in open_:
        k, n = bisect_right(ends, x), bisect_left(firsts, y)  # the lines it touches: from the k-th to before the n-th
        if n > k and not (n == k + 1 and firsts[k] <= x and y <= ends[k]):
            m = _LINE_END.search(text, y)
            cut.append((max(text.rfind("\n", 0, x), text.rfind("\r", 0, x)) + 1, m.end() if m else len(text)))  # whole lines
    cut = _joined(sorted(cut))
    for a, b in mine:
        for x, y in cut[max(bisect_right(cut, [a, 0]) - 1, 0):bisect_left(cut, [b, 0])]:
            if y > a:
                if x > a:
                    out.append((a, x - 2 if text[x - 2:x] == "\r\n" else x - 1))
                a = y
        if b > a:
            out.append((a, b))
    return out


def _put_back(text, done, places, groups, mine):
    """(`done` with the lines `mine` of `text` as they were, the places in it, where these lines are now). A mark adds no line
    and takes none, so the lines are found by their number."""
    from_, to = ([0, *(m.end() for m in _LINE_END.finditer(t))] for t in (text, done))
    old, new = _LINE_END.split(text), _LINE_END.split(done)
    if len(old) != len(new):
        return done, places, []
    theirs = [False] * len(old)
    for a, b in mine:
        for k in range(bisect_right(from_, a) - 1, bisect_right(from_, b)):
            theirs[k] = True
    ends, made, now, size = _LINE_END.findall(done), [], [], 0
    for k, line in enumerate(new):
        now.append(size)
        made += [old[k] if theirs[k] else line, ends[k] if k < len(ends) else ""]
        size += len(made[-1]) + len(made[-2])

    def moved(at, was):
        k = bisect_right(to, at) - 1
        return now[k] + (was - from_[k] if theirs[k] else at - to[k])
    return "".join(made), [(moved(a, x), moved(b, y)) for (a, b), (x, y) in zip(places, groups)], [(now[(k := bisect_right(from_, a) - 1)], now[k] + b - a) for a, b in mine]


def _joined(pieces):
    """Pieces that overlap stay as one: [start, end] of each group."""
    stay = []
    for a, b in pieces:
        if stay and a < stay[-1][1]:
            stay[-1][1] = max(b, stay[-1][1])
        else:
            stay.append([a, b])
    return stay


def _with(text, stay, marks, hold, vault):
    """(`text` made plain but for the pieces that stay, where these are now). `marks`: a mark goes behind those that end there."""
    kept, last, whole = [], 0, stay
    stay = [(a, a + len(text[a:b].rstrip("\r\n"))) for a, b in whole]  # a line end stays outside: what stands on the next line must begin it
    for n, (a, b) in enumerate(stay):
        kept += [text[last:a], f"{hold}{n}{hold}", _ZW if whole[n][1] in marks else ""]
        last = b
    # Without zones: the pieces put aside are out of sight here, so what is surely code can't be told.
    done = _all_plain("".join(kept) + text[last:], vault, zones=not stay)
    made, places, size, last = [], [], 0, 0
    for m in re.finditer(f"{hold}([0-9]+){hold}", done):
        a, b = stay[int(m.group(1))]
        size += m.start() - last
        places.append((size, size + b - a))
        made += [done[last:m.start()], text[a:b]]
        size += b - a
        last = m.end()
    done = "".join(made) + done[last:]
    for step in (_live_pieces, _live_code):  # what stands above or in a text decides too: a link's definition, a code tag
        done, places = _beside(done, places, step(done, vault))
    return done, places


def _beside(done, places, edits):
    """(`done` with the edits outside the places, where these are now)."""
    begins, made, last, shift = [a for a, _ in places], [], 0, []
    for a, b, new in edits:
        k = bisect_right(begins, a) - 1
        if (k < 0 or a >= places[k][1]) and a >= last and (k + 1 == len(places) or b <= places[k + 1][0]):
            made += [done[last:a], new]
            shift.append((a, len(new) - (b - a)))
            last = b
    if not shift:
        return done, places
    moved, k, by = [], 0, 0
    for a, b in places:
        while k < len(shift) and shift[k][0] < b:
            by += shift[k][1]
            k += 1
        moved.append((a + by, b + by))
    return "".join(made) + done[last:], moved


def _all_plain(text, vault, zones=True):
    done = text
    for _ in range(4):  # a mark can make a line another kind of line
        was, done = done, _plain(done, vault, zones=zones)
        if done == was:
            return done
    return done if _plain(done, vault, zones=zones) == done else _flat(text)


# Of the pieces (_live_pieces) the ones that surely act: JavaScript, and a code block that begins with "=".
_BLOCK_QUERY = re.compile(_LINE + r"(?:[>%s]*(?:`{3,}(?!`)|~{3,}(?!~))[^\r\n]*(?:\r\n|\r(?!\n)|\n)(?:[>%s]*(?:\r\n|\r(?!\n)|\n))*[>%s]*|[>%s]*(?:\r\n|\r(?!\n)|\n)[>]?(?: {4}|\t)[%s]*)=(?!=)" % ((_BL,) * 5))
_FRAME = re.compile(r"<\u200b(?:" + _ACTIVE + r")[ \t\r\n/]", re.I)  # `List<Object>` is none


def _runs(was, now, js):
    """Whether a line that the step changed held code, not just "`a` = `b`": there the backtick before
    the sign ends a code sample instead of starting one. Any other line is reported."""
    if any(p in was for p in ("``", "~~~", "<", "\\", *js)) or was.count("`") % 2:
        return True
    return any(m.group(1) and n % 2 == 0 for n, m in enumerate(re.finditer("`+(\u200b?)", now)))


def _field_acts(text, vault):
    """Whether something behind a pair of colons would act when it is drawn once more. For the list of old notes."""
    for m in re.finditer(r"[^\r\n]+", text) if ":" in text or "&" in text or "#" in text else ():
        pair = _PAIR.search(m.group())
        if pair and any(_plain_markup(no_templater(v)) != v or _no_dataview(v, vault, pieces=False) != v for v in _drawn(m.group()[pair.start():])):
            return True
    return False


def active_parts(note, vault=None):
    """What a note saved before these rules holds that a plugin or Obsidian itself would act on."""
    note = _no_nought(note)
    head, body = _parts(note)  # what a property says is drawn as text by a dashboard that shows it
    body = "\n\n".join([v for _, v in _live_values(head, vault) if not v.startswith(("http://", "https://"))] + [body])
    out = []
    if no_templater(note) != note:
        out.append("Templater code")
    for a, b, new in reversed(diagrams := _live_fences(body, only=_DIAGRAMS)):
        body = body[:a] + new + body[b:]  # named for itself, below only what else is there
    if diagrams:
        out.append("a diagram")
    plain = _plain_markup(body)
    js = dataview_names(vault)[1]
    lines = zip(body.split("\n"), _no_dataview(body, vault, pieces=False).split("\n"))
    if any(_runs(was, now, js) for was, now in lines if was != now) or _field_acts(body, vault) or any(p in body for p in js) or _BLOCK_QUERY.search(body):
        out.append("Dataview code")
    if len(_FRAME.findall(plain)) > len(_FRAME.findall(body)):
        out.append("a frame or form")
    if plain.count("!\u200b[[") > body.count("!\u200b[[") or len(_EMBED_CLASS.findall(plain)) < len(_EMBED_CLASS.findall(body)):
        out.append("another note shown inside")
    return out


def unescape_md_text(s: str) -> str:
    """Undo md_text, for plain-text uses of a heading (a title read back)."""
    return _UNESCAPE.sub(lambda m: m.group(1) or _UNESCAPED.get(m.group(2), ""), s)


def as_meant(v):
    """A property's value without what yaml_str puts in: the invisible characters, and the blank behind a "$"."""
    return v.replace("$ " + _ZW, "$").replace(_ZW, "")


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
            return None if v is None else as_meant(v if isinstance(v, str) else str(v))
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
                return as_meant(json.loads('"' + part + '"'))
            except ValueError:
                return part
        try:
            return as_meant(json.loads('"' + q.group(1) + '"'))
        except ValueError:
            return q.group(1)
    if len(raw) >= 2 and raw[0] == raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    return raw


def yaml_str(s, own=False) -> str:
    """A frontmatter value as a double-quoted YAML scalar on one physical line.

    JSON's string form is valid YAML: quotes, backslashes and control
    characters (newlines included) come out escaped, so no value can end the
    frontmatter or start a key. YAML's other line breaks (U+0085, U+2028,
    U+2029) are escaped too. "`" is written "\\u0060": the same value once
    parsed, but no code span for a plugin that scans the file (Dataview).
    The value itself is made plain like a note's text: a dashboard that shows
    a property (Athena's show title and summary) draws it as Markdown, with
    every plugin's code. fm_value takes the invisible characters out again.
    In an address the signs are written as "%3C", "%60", "%5B": the same address.
    `own`: the user typed it, so a formula in it stays one.
    """
    return _yaml(s, own=own)


def _yaml(s, vault=None, own=False) -> str:
    s = "" if s is None else _no_nought(str(s))
    if re.match(r"https?://[^ \t\r\n]+\Z", s):
        s = s.replace("<", "%3C").replace("`", "%60").replace("![", "!%5B")
        s = re.sub(r"&(#?)(?=(?:lt|0*60|x0*3c);?\\*(?:%|&(?:percnt|#0*37|#x0*25)))", lambda m: "%26%23" if m.group(1) else "%26", s, flags=re.I | re.A)  # a "<" too, where it is drawn
        pair = _PAIR.search(s)  # only an address that would act: with "%3A" it is another one for a search by its text
        if pair and _acts_drawn(s[pair.start():], vault):
            s = _PAIR.sub("%3A", s)
        if not own and _formulas(s):
            s = s.replace("$", "%24")
    else:
        # A property keeps its words: a code block or tag gets marks here, not another word.
        if _live_fences(s, vault):
            s = re.sub(r"([`~])(?=\1)", "\\1" + _ZW, s)
        s = s.replace("<img", "<" + _ZW + "img")  # no picture belongs in a property
        s = s if own else _dollars_apart(s)
        s = _plain(s, vault)
    out = json.dumps(s, ensure_ascii=False)
    for ch in ("\u0085", "\u2028", "\u2029"):
        out = out.replace(ch, "\\u%04x" % ord(ch))
    return out.replace("`", "\\u0060")


def yaml_inner(s, own=False) -> str:
    """yaml_str without its quotes, for an existing `key: "{...}"` template."""
    return yaml_str(s, own)[1:-1]


_NAME_TAG = re.compile(r"<(/?(?ai:" + _ACTIVE + "|" + _SHOWS + r")(?![A-Za-z0-9-])[^<>]*)>")
_NAME_SIGNS = re.compile(_TAG_START.pattern + r"|(?<=~~)~+|(?ai:(?<=internal)-(?=embed))")


def one_colon(name: str) -> str:
    """A page's name without two colons in a row: a link to it would be a field for Dataview, so it gets a mark and leads nowhere."""
    return _PAIR.sub("", name)


def link_name(name: str) -> str:
    """A new page's name that a link can hold: one colon, and `‹T›` for `<T>`, which would be a tag for a browser."""
    name = one_colon(name)
    while (inner := re.sub(r"<(?=[?!/a-zA-Z])([^<>]*)>", "\u2039\\1\u203a", name)) != name:
        name = inner
    return re.sub(r"<(?=[?!/a-zA-Z])", "\u2039", name)


def no_dollar(title: str) -> str:
    """A page's title as the title and name of its page in the wiki: with the wide form of "$"."""
    return title.replace("$", "\uff04")


def new_page_name(title: str, own=False) -> str:
    """A title as the name of a new page. Other notes repeat it in their links, where a character put
    in between would lead the link nowhere: so no "<%", no backtick, no square bracket, and no sign that
    starts a frame, a code sample or a block in it, a space or a "'" where a query could begin, and `＄` for "$": commands write
    the name into other pages' text, where a "$" could close a formula. `own`: it is no page's name, or only compared: its "$" stay."""
    title = title if own else no_dollar(title)
    title = link_name(_NAME_TAG.sub(r"\1", title.translate({ord("`"): "'", ord("["): "(", ord("]"): ")"})))
    while (shorter := _NAME_SIGNS.sub("", _TEMPLATER.sub("\\2", title))) != title:
        title = shorter
    for a, b, new in reversed(_live_pieces("[[" + title)):
        if ("[[" + title)[a - 1:].startswith("hypermd"):
            continue  # a mode of the editor, where it names a language: a name of a page may be that
        title = title[:a - 2] + (new if new != _ZW else " " if title[a - 3:a - 2] == "$" else "'") + title[b - 2:]
    return title


def page_link(name, vault=None) -> str:
    """`[[name]]` for a page's text: on one line, and nothing in it that Dataview or Templater would run."""
    link = "[[" + _LINE_BREAKS.sub(" ", str(name)) + "]]"
    if "$" not in link:
        return defuse(link, vault)
    if _CUTS_A_LINK.search(re.sub(r"\\[!-/:-@\[-`{-~]", "x", link[2:-2])) or any(link.count(":", a, b) > 1 for a, b in _formulas(link)):
        return defuse(link, vault)  # something in the name could cut it, and two colons in a formula are written together: it leads nowhere
    return _plain(short_rows(link), vault)  # the user chose the name, or an older Athena did


# What stands for a "$" in a link that Athena writes itself, until `defuse(frame=True)` has been over the text around it. In a page's
# own text no link is left alone: emphasis, a tag or a table's cell that begins before it can end in it, and then its rest is text.
_HELD = "\ue0f3" + secrets.token_hex(8) + "\ue0f3"
_CUTS_A_LINK = re.compile(r"[*~<>`\[\]\\]|%%|==|(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])|['\")][ \t]*\)")


def own_link(name) -> str:
    """`page_link` for a text that goes through `defuse(frame=True)` as a whole: the "$" in the page's name outlive that. The name is a
    page's own title, and two may stand in one line: so only if nothing in the link could end what began before it (emphasis, code, a
    comment, a link's title), and not in what stands behind "|" or "#"."""
    link = page_link(name)
    page = re.match(r"\[\[[^|#\[\]\r\n]*", link).group()  # a name that something could cut has its backslashes already
    return page.replace("$", _HELD) + link[len(page):]


def add_related(note: str, name, vault=None) -> str:
    """`note` with `name` as the first line of its `related:` list, unless it is there."""
    if f"[[{name}]]" in note or page_link(name, vault) in note:
        return note
    return re.sub(r"related:\s*(?:\[\])?\s*\n", lambda _: "related:\n" + related_item(name) + "\n", note, count=1)


_FENCE_ANY = re.compile(r"((?:[ ]{0,3}(?:>(?:[ ]|(?![ ]))|[-*+][ ]|\d{1,9}[.)][ ]))*[ ]{0,3})(`{3,}(?=[^`]*\Z)|~{3,})[ \t]*(.*)")


def closed(part: str) -> str:
    """`part` with what is still open at its end closed (a code block, a comment, <pre>), so the text
    joined to it reads as it did. For the look only: nothing relies on it for safety."""
    fence = lead = ""
    for line in part.split("\n"):
        line = line.rstrip("\r")
        if fence:
            if line.strip() and not line.startswith(lead.rstrip(" ") if ">" in lead else lead):
                fence = ""  # its quote or list has ended, and the block with it
            elif re.fullmatch(re.escape(lead) + " {0,3}" + re.escape(fence[0]) + "{%d,}[ \\t]*" % len(fence), line):
                fence = ""
                continue
        if not fence:
            m = _FENCE_ANY.match(line)
            if m:
                fence, lead = m.group(2), re.sub(r"[^> ]", " ", m.group(1)) if re.search(r"[^ ]", m.group(1)) else ""
    if fence:
        part = part.rstrip("\n") + "\n" + lead + fence + "\n"
    low = part.lower()
    for start, stop in (("<!--", "-->"), ("<pre", "</pre>")):
        if low.rfind(start) > low.rfind(stop):
            part = part.rstrip("\n") + "\n" + stop + "\n"
    return part


def markdown_url(u):
    """An http(s) address safe as a link's target, else None. The twin of note-safety.js's markdownUrl."""
    u = str(u or "").strip()
    if not re.match(r"https?://[^\s/?#]", u, re.I):
        return None
    u = re.sub(r"[\s()<>\[\]`]|\$(?==)", lambda m: "".join("%%%02X" % b for b in m.group().encode("utf-8")), u)
    return re.sub(r"(?<=:):", "%3A", u)


def source_link(url) -> str:
    """The `[Source](address)` line of a page; what is no web address stands there as text."""
    safe = markdown_url(url)
    return f"[Source]({safe})" if safe else "Source: " + md_text(url)


def related_item(name) -> str:
    """One `related:` list line for a page, `  - "[[name]]"`, the name serialized.
    For an ordinary name this is the line athena always wrote, so matchers that
    remove the plain form still find it; related_forms() gives both."""
    return "  - " + yaml_str(f"[[{name}]]", own=True)  # a link leads nowhere with another name


def related_forms(name) -> tuple[str, ...]:
    """Every way a `related:` line for `name` may be written: the serialized
    form, and the raw f-string form athena wrote before #248."""
    raw = f'  - "[[{name}]]"'  # trusted: the pre-#248 form, matched, never written
    ser = related_item(name)
    return (ser,) if ser == raw else (ser, raw)


def list_item(s) -> str:
    """One quoted list line, `  - "value"`, the value serialized."""
    return "  - " + yaml_str(s, own=True)

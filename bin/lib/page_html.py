"""The HTML in a saved page's text, made Markdown.

A README brings tags along. Obsidian draws them, but through a browser and a sanitizer, which move and drop things, and
so do its table editor and its links to a part of a note. What nobody can follow from outside is better not there: the
tags that say something in Markdown become Markdown, the others go, and their words stay. Only for text that comes from
a page, before it is saved; never for a note as it stands in the vault. This is about what a page looks like. That
nothing in it acts is note_safety's work, which has the last word.
"""
from __future__ import annotations

import html
import re
from note_safety import unescape

_TAG = re.compile(r"""<(/?)([a-zA-Z][a-zA-Z0-9]*)((?:\s(?:[^<>"']|"[^"]{0,3000}"|'[^']{0,3000}')*)?)/?>""")
_ATTR = re.compile(r"""([a-zA-Z-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
_FENCE = re.compile(r"^([ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)?)(`{3,}(?=[^`\n]*$)|~{3,})[^\n]*$", re.M)
_CODE = re.compile(r"(?<![`\\])(`+)(?!`)((?:[^`\n]|\n(?![ \t]*\n)|(?!\1(?!`))`)+?)(?<!`)\1(?!`)")
_PICTURE = re.compile(r'<img src="([^"]*)" alt="([^"]*)" width="([0-9]+)">')
_MARKS = {"b": "**", "strong": "**", "i": "*", "em": "*", "del": "~~", "s": "~~", "strike": "~~"}
_SAMPLE = {"code", "kbd", "samp", "tt"}
_BLOCKS = set("p div section article header footer nav main aside center figure figcaption blockquote details ul ol dl dt dd address "
              "thead tbody tfoot caption".split()) - {"ul", "ol"}
_HELD = {*_MARKS, *_SAMPLE, *"a h1 h2 h3 h4 h5 h6 summary table tr td th sup pre".split()}  # their text is needed as a whole
_GONE = set("span sub ins u font small big mark abbr cite q dfn var time wbr nobr ruby rt rp bdi bdo data picture source track colgroup col".split())
_MEDIA = {"video", "audio", "iframe", "embed"}
_KNOWN = _HELD | _BLOCKS | _GONE | _MEDIA | {"br", "hr", "img", "li", "ul", "ol"}
# Marks for the way, single characters that no text has: what is kept (code), a new paragraph, a new line, a table's cells
# and rows, and the empty line around a table
_KEEP, _KEPT, _PAR, _LINE, _CELL, _CELL_END, _ROW, _ROW_END, _APART = "\x02\x03\x04\x05\x0e\x0f\x10\x11\x12"
_OWN = re.compile("[\x02-\x05\x0e-\x12]")
_RAISED = str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")


def as_markdown(text: str) -> str:
    if not (_TAG.search(text) or "<!--" in text or "](<" in text):
        return text
    kept: list[str] = []

    def keep(s):
        kept.append(s)
        return f"{_KEEP}{len(kept) - 1}{_KEPT}"

    page, text = text, text.replace("\r\n", "\n")
    text = _without_code(_OWN.sub("", text), keep)
    bare = re.sub(r"\]\(<([^<>\r\n]*)>(?=[ \t]*[\"')])", lambda m: f"]({_address(m.group(1)) or '#'}", _without_comments(text))
    found, text = bare != text, bare
    out, opened, lists, depth, last = [], [], [], 0, 0
    for m in _TAG.finditer(text):
        name = m.group(2).lower()
        if opened and opened[-1][0] == "pre" and name in _KNOWN and not (name == "pre" and m.group(1)):  # coloured code
            out += [text[last:m.start()], "\n" if name in ("br", "li") or name in _BLOCKS and not m.group(1) else ""]
            last = m.end()
            continue
        if name not in _KNOWN or (len(text[:m.start()]) - len(text[max(0, m.start() - 60):m.start()].rstrip("\\")) - max(0, m.start() - 60)) % 2:
            continue  # no tag of HTML's, one that does more than show something, or an escaped "<"
        found = True
        out.append(_unindented(text[last:m.start()], depth) if not (m.group(1) and name == "pre") else text[last:m.start()])
        last = m.end()
        attrs = {k.lower(): unescape(a or b or c) for k, a, b, c in _ATTR.findall(m.group(3))} if m.group(3).strip() else {}
        if m.group(1):
            depth -= name in _BLOCKS and depth > 0
            if name in _HELD:
                for before in {"table": ("td", "th", "tr"), "tr": ("td", "th")}.get(name, ()):
                    _close(out, opened, before, within="table")
                _close(out, opened, name)
                if name == "pre" and out:
                    out[-1] = re.sub(f"{_KEEP}\\?(.*)", lambda block: _APART + keep(_unkept(block.group(1), kept)) + _APART, out[-1], flags=re.S)
            elif name in _BLOCKS:
                out.append(_PAR)
            elif name in ("ul", "ol") and lists:
                lists.pop()
                out.append("" if lists else _PAR)
        elif name in ("ul", "ol"):
            lists.append([name, 0])
            out.append(_PAR if len(lists) == 1 else "")
        elif name == "li" and lists:
            lists[-1][1] += 1
            out.append(_LINE + "".join("  " if of == "ul" else "   " for of, _ in lists[-20:-1]) + ("- " if lists[-1][0] == "ul" else f"{lists[-1][1]}. "))
        elif name in _HELD:
            if len(opened) > 80 and name in ("table", "tr", "td", "th"):  # so deep it is no table any more
                out.append(_PAR)
                continue
            # HTML lets a cell, a row and a link end where the next begins
            for before in {"td": ("td", "th"), "th": ("td", "th"), "tr": ("td", "th", "tr"), "a": ("a",)}.get(name, ()):
                _close(out, opened, before, within="table")
            if name in ("td", "th") and next((o[0] for o in reversed(opened[-60:]) if o[0] in ("table", "tr")), "") == "table":
                opened.append(("tr", len(out), {}))  # HTML begins the row itself
            opened.append((name, len(out), attrs))
        elif name in _BLOCKS:
            depth += 1
            out.append(_PAR)
        else:
            out.append(_alone(name, attrs))
    if not found:
        return page
    for name in ("td", "th", "tr", "table"):  # a table nobody ended
        while any(o[0] == name for o in opened[-60:]):
            _close(out, opened, name)
    out.append(_unindented(text[last:], depth))
    for name, at, attrs in reversed(opened):  # a link nobody ended: its address by itself
        if name == "a" and (to := _address(attrs.get("href", ""))):
            out.insert(at, f"[{to}]({to}) ")
    done = _laid_out(re.sub(f"[{_CELL}{_CELL_END}{_ROW}{_ROW_END}]", _PAR, "".join(out)))
    return _unkept(done, kept) + "\n" * page.endswith("\n")


def _unkept(text, kept):
    while _KEEP in text:  # what is kept can hold what was kept before
        text = re.sub(f"{_KEEP}(\\d+){_KEPT}", lambda m: kept[int(m.group(1))], text)
    return text


def _without_comments(text):
    """`text` without its comments, but for one alone on its lines with no tag in it: Athena's own marks are such."""
    out, at, a = [], 0, text.find("<!--")
    while a >= 0:
        whole = re.compile(r"<!--(?:-?>|.*?-->)" if text.find("-->", a + 2) >= 0 else "(?!)", re.S).match(text, a)
        if not whole:
            break
        if not (text[a - 1:a] in ("", "\n") and re.match(r"<!-- [^<>]*-->[ \t]*(?:\n|\Z)", text[a:whole.end() + 200])):
            out.append(text[at:a])
            at = whole.end()
        a = text.find("<!--", whole.end())
    return "".join(out) + text[at:]


def _without_code(text, keep):
    """`text` with each code block and code sample put aside: a tag in it is text."""
    out, at = [], 0
    while m := _FENCE.search(text, at):
        end = re.compile(r"^[ \t>]*%s{%d,}[ \t]*$" % (re.escape(m.group(2)[0]), len(m.group(2))), re.M).search(text, m.end())
        stop = end.end() if end else len(text)
        out += [text[at:m.start(2)], keep(text[m.start(2):stop])]
        at = stop
        if not end:
            break
    text = "".join(out) + text[at:]
    lines, item, blank, code = text.split("\n"), False, True, []  # an indented block, but not the text of a list item
    for n, line in enumerate(lines):
        if not line.strip():
            blank = True
            continue
        deep = re.match(r" {4}|\t", line)
        if deep and not item and (blank or code and code[-1][1] == n - 1):
            code = [*code[:-1], [code[-1][0], n]] if code and code[-1][1] == n - 1 else [*code, [n, n]]
        elif not deep:
            item = bool(re.match(r" {0,3}(?:[-*+]|\d+[.)])[ \t]", line)) or item and line[0] == " "
        blank = False
    for a, b in reversed(code):
        lines[a:b + 1] = [keep("\n".join(lines[a:b + 1]))]
    text = "\n".join(lines)
    return "\n\n".join(_CODE.sub(lambda m: keep(m.group()), part) if "`" in part else part for part in text.split("\n\n"))


def _unindented(s, depth):
    """Within an HTML block a line's indentation says nothing; left there it would make the line a code block."""
    return re.sub(r"\n[ \t]+(?![ \t]|[-*+] |\d+[.)] )", "\n", s) if depth else s


def _flat(s):
    return re.sub(rf"[\s{_PAR}{_LINE}{_APART}]+", " ", s).strip()


def _close(out, opened, name, within=None):
    """Ends the last open `name`: what stands since then becomes Markdown. An end without a start is dropped."""
    for n in range(len(opened) - 1, max(-1, len(opened) - 60), -1):
        if opened[n][0] == name:
            _, at, attrs = opened[n]
            inner = "".join(out[at:])
            del opened[n:], out[at:]
            out.append(_held(name, attrs, inner))
            return
        if opened[n][0] == within:
            return


def _held(name, attrs, inner):
    text = _flat(inner)
    if name in ("td", "th"):
        return f"{_CELL}{'h' if name == 'th' else 'd'}{inner}{_CELL_END}"
    if name == "tr":
        return f"{_ROW}{inner}{_ROW_END}"
    if name == "table":
        return _table(inner)
    if name[0] == "h":
        return f"{_PAR}{'#' * int(name[1])} {text}{_PAR}" if text else _PAR
    if name == "pre":
        code = unescape(inner).strip("\n").rstrip()
        fence = "`" * max(3, 1 + max(map(len, re.findall("`+", code)), default=0))
        lang = attrs.get("lang", "")
        return f"{_KEEP}?{fence}{lang if re.fullmatch('[a-zA-Z0-9+#-]{1,20}', lang) else ''}\n{code}\n{fence}" if code.strip() else inner
    if name == "summary":
        return f"{_PAR}{text if '**' in text or not text else f'**{text}**'}{_PAR}"
    if name == "a":
        text = _PICTURE.sub(lambda m: f"![{unescape(m.group(2))}|{m.group(3)}]({unescape(m.group(1))})", text)
        to = _address(attrs.get("href", ""))
        if to and (head := re.fullmatch(r"(#{1,6}) ([^\[\]]+)", text)):
            return f"{_PAR}{head.group(1)} [{head.group(2)}]({to}){_PAR}"
        return inner if not to or re.search(r"(?<!!)\[[^\]]*\]\(", re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)) else f"[{text or to}]({to})"
    if name == "sup":
        return text.translate(_RAISED) if re.fullmatch(r"[0-9+-]+", text) else ("" if text[:1] in ("[", "", _KEEP) else "^") + text
    if not text or _PAR in inner or _APART in inner or "\n\n" in inner:
        return inner
    if name in _SAMPLE:
        return inner if "`" in text or _KEEP in text or "](" in text else f"`{unescape(text)}`"
    mark = _MARKS[name]
    if mark[0] in (text[0], text[-1]):
        return inner
    return inner[:len(inner) - len(inner.lstrip())] + mark + inner.strip() + mark + inner[len(inner.rstrip()):]


def _alone(name, attrs):
    if name == "br":
        return _LINE
    if name == "hr":
        return f"{_PAR}---{_PAR}"
    if name == "li":
        return f"{_LINE}- "
    src = _address(attrs.get("src", ""))
    if name == "img" and src:
        alt = _flat(attrs.get("alt", "")).translate({ord("["): "(", ord("]"): ")", ord("<"): "(", ord(">"): ")", ord("|"): "/", ord("`"): "'", ord('"'): "'", ord("\\"): "/"})
        width = attrs.get("width", "") if re.fullmatch("[0-9]{1,4}", attrs.get("width", "")) else ""
        if width and re.match("https?://", src):  # Live Preview honors a width only in the tag
            return f'<img src="{html.escape(src)}" alt="{html.escape(alt, quote=False)}" width="{width}">'
        return f"![{alt}{'|' + width if width else ''}]({src})"
    return f"[{src}]({src})" if src and (name in _MEDIA or name == "source") else ""


def _address(to):
    """An address as a link can hold it. One that is a program is none."""
    to = to.strip()
    if re.match(r"(?:javascript|vbscript|data(?!:image/)):", re.sub(r"[\0-\x20]", "", to), re.I):
        return ""
    return re.sub(r"[\s()<>\[\]`\\|]", lambda m: "".join("%%%02X" % b for b in m.group().encode()), to)


def _table(inner):
    rows = [re.findall(f"{_CELL}(.)([^{_CELL_END}]*){_CELL_END}", row) for row in re.findall(f"{_ROW}([^{_ROW_END}]*){_ROW_END}", inner)]
    rows = [row for row in rows if row]
    beside = _flat(re.sub(f"{_CELL}[^{_CELL_END}]*{_CELL_END}|[{_ROW}{_ROW_END}]", " ", inner))
    wide = max(map(len, rows), default=0)
    if wide < 2 or re.search(f"{_KEEP}\\d+{_KEPT}[ \\t]*[\\n{_APART}]|\\n#|\\|---", inner):  # one column is layout; a block fits in no cell
        return re.sub(f"[{_CELL}][hd]|[{_ROW}{_ROW_END}{_CELL_END}]", _PAR, inner)
    lines = [[re.sub(r"(?<!\\)\|", r"\\|", _flat(cell)) for _, cell in row] + [""] * (wide - len(row)) for row in rows]
    if all(kind != "h" for kind, _ in rows[0]):
        lines.insert(0, [""] * wide)
    lines.insert(1, None)
    return (_PAR + beside if beside else "") + _APART + "\n".join("|---" * wide + "|" if line is None else "| " + " | ".join(line) + " |" for line in lines) + _APART


def _joined(line, marks, by):
    """`line` with `by` for each of the marks, however many stand in a row, and no blanks around it."""
    parts = re.split(f"[{marks}]", line)
    if len(parts) == 1:
        return line
    kept = [part.strip(" \t" + _PAR + _LINE) for part in parts[1:-1]]
    return by.join([parts[0].rstrip(" \t" + _PAR + _LINE), *(part for part in kept if part), parts[-1].lstrip(" \t" + _PAR + _LINE)])


def _laid_out(text):
    """The marks for a new paragraph and a new line made what they can be where they stand."""
    lines = []
    blanks = f" \t{_PAR}{_LINE}"
    text = "\n\n".join(part.strip(blanks) if 0 < n < text.count(_APART) else part.lstrip(blanks) if n else part.rstrip(blanks) for n, part in enumerate(text.split(_APART))) if _APART in text else text
    for line in text.split("\n"):
        if _PAR in line or _LINE in line:
            lead = re.match(r"[ \t]*(?:>[ \t]?)*", line).group()
            if line[len(lead):].startswith("|"):
                line = _joined(line, _PAR + _LINE, " ")
            elif lead.strip() or re.match(r"(?:[-*+]|\d+[.)]) ", line[len(lead):]):
                line = _joined(line, _PAR, " ").replace(_LINE, "\n" + (lead if ">" in lead else lead + "  "))
            else:
                line = _joined(line, _PAR, "\n\n").replace(_LINE, "\n")
        if line.lstrip(" \t>").startswith("|"):  # in a table a picture's width needs an escape
            line = re.sub(r"(!\[[^\]|\\]*)\|(\d+\]\()", r"\1\\|\2", line)
        lines.append(line)
    text = re.sub(r"\n[ \t]*(?=\n)", "\n", "\n".join(lines))
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n")

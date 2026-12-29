"""A page's links in other notes: found, given another name, taken out. `kb rename`, `merge`, `remove`, `move` and lint share it."""
from __future__ import annotations

import json
import re

from note_safety import _parts, no_dollar, page_link, related_forms

def name_for(m, name, words=None):
    """What stands in a link's place when it is taken out (`words`: its own, else the name): next to a backslash an invisible sign, so that
    this one and another make no pair, and a "$" behind them keeps its own."""
    said = words or no_dollar(name)
    return "\u200b" * (m.string[m.start() - 1:m.start()] == "\\") + said + "\u200b" * said.endswith("\\")


_QUOTED = r'"(?:[^"\\]|\\.)*"|' + r"'(?:[^']|'')*'"
_PROPERTY = re.compile(r"\s*(?:-\s+)*(?:(?:[^\s\"'\[{#|>-][^:\[\n]*|\"[^\"\[\n]*\"[ \t]*|'[^'\[\n]*'[ \t]*):(?=\s))?\s*")  # up to the value: dashes of a list, a key


def link_to(name):
    """A link to the page: `[[name]]`, with a part of the page (`#..`), with other words (`|..`; in a table `\\|..`)."""
    return re.compile(r"\[\[" + re.escape(name) + r"((?:#[^\]|]*)?(?:\\?\|[^\]]*)?)\]\]")


def renamed(text, old, new):
    return link_to(old).sub(lambda m: f"[[{new}{m.group(1)}]]", text) if f"[[{old}" in text else text


_KIND = "webpage|paper|repo|video|image|book|entity|topic|insight|journal|project|comparison|keyword"


def _written(name):
    return "(?:" + "|".join(map(re.escape, sorted({f"[[{name}]]", page_link(name)}))) + ")"


def own_row(line, name) -> bool:
    """A row that `kb move` wrote for the page in a hub's table: link, type, tags. Any other row is the user's."""
    return line.startswith("|") and bool(re.fullmatch(r"\|\s*" + _written(name) + r"\s*\|\s*(?:" + _KIND + r")\s*\|\s*(?:\[[^\]\n]*\])?\s*\|\s*", line))


def own_entry(line, name, reason=True) -> bool:
    """A line of a list that only holds the link, or behind it a dash and the reason, as Athena writes it (in `related:` it writes none:
    `reason=False`). Any other is a sentence of the user's."""
    return line.lstrip().startswith("- ") and bool(re.fullmatch(r"\s*- [\"']?" + _written(name) + r"[\"']?" + r"(?:\s+\u2014.*)?" * reason + r"\s*", line))


def without_related(note, *names):
    """`note` without these pages in its `related:` list, the only list among the properties that is Athena's. An entry with more in it than
    the link, and every other property, is the user's."""
    head, body = _parts(note)
    lines, ours = [], False
    for line in head.split("\n"):
        if re.match(r"[^\s#-]", line):
            ours = line.startswith("related:")
        elif ours and any(line in related_forms(name) or own_entry(line, name, reason=False) for name in names):
            continue
        lines.append(line)
    return "\n".join(lines) + body


#: what `kb merge` puts together by itself, and what makes a page a mere pointer to another
_ATHENAS = {"title", "source_type", "raw_path", "raw_paths", "url", "urls", "date_added", "last_updated", "tags", "related", "summary", "redirect", "redirect_to"}


_KEY = re.compile(r"(\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'|(?:[^\s#\"'\[\]{}?-]|[?-](?=\S))[^\n]*?)[ \t]*:(?=\s|$)")


def own_properties(note, athenas=frozenset(_ATHENAS)):
    """{name: its lines, as they stand} of the properties of a note that are the user's. A remark (`# ..`) is its own name."""
    out, name = {}, None
    for line in _parts(note)[0].split("\n")[1:]:
        if re.match(r"(?:---|\.\.\.)\s*$", line):
            break
        if line.startswith("#"):
            out[line.rstrip()] = line + "\n"
            continue
        key = _KEY.match(line)
        name = key.group(1).strip("\"'") if key else name
        if name is not None and name not in athenas:
            out[name] = out.get(name, "") + line + "\n"
    return out


def _says_the_same(x, y, seen):
    """Whether two values read from YAML are the same. Each pair is looked at once: a few lines can hold one thing a million times, or itself."""
    if type(x) is not type(y):
        return False
    if not isinstance(x, (dict, list)):
        return x == y or x != x
    if (id(x), id(y)) in seen:
        return True
    seen.add((id(x), id(y)))
    if len(x) != len(y):
        return False
    if isinstance(x, dict):
        return all(k in y and _says_the_same(v, y[k], seen) for k, v in x.items())
    return all(_says_the_same(v, w, seen) for v, w in zip(x, y))


def with_own_properties(page, notes):
    """(`page`, a text that Athena put together from `notes`, with the properties of theirs that are the user's; [(note's number, property)]
    of what it can't hold). A property that several notes have is the first one's; one that Athena wrote into `page` stays. Each must say
    there what it said in its note."""
    end = page.index("\n---\n", 3) + 1
    head = page[4:end]
    by_name = lambda text: {str(name): value for name, value in (_read(text) or {}).items()}
    ours = by_name(head)
    lines, left = {}, []
    for n, note in enumerate(notes):
        said_there = by_name(_parts(note)[0])
        for name, said in own_properties(note).items():
            if name in ours or name in lines and lines[name].strip() == said.strip():
                continue
            now = by_name(head + "".join(lines.values()) + said)
            if name in lines or not now or name in said_there and not (name in now and _says_the_same(now[name], said_there[name], set())):
                left.append((n, name))
            else:
                lines[name] = said
    return page[:end] + "".join(lines.values()) + page[end:], left


def with_tags_of(page, note):
    """`page`, a text that Athena put together, with the tags as `note` has them: any of them can be the user's word."""
    said, value = own_properties(note, ()).get("tags"), (_read(_parts(note)[0]) or {}).get("tags")
    if not said or not value:
        return page
    made = re.sub(r"(?<=\n)tags:[^\n]*\n", lambda _: said, page, count=1)
    now = (_read(_parts(made)[0]) or {}).get("tags")
    return made if _says_the_same(now, value, set()) else page


def still_related(note, name):
    """The lines of `related:` that name the page and stay, since more than the link stands in them."""
    lines, ours = [], False
    for line in _parts(note)[0].split("\n"):
        ours = line.startswith("related:") if re.match(r"[^\s#-]", line) else ours
        if ours and f"[[{name}]]" in line:
            lines.append(line.strip())
    return lines


def _no_code(lines):
    """Whether each line stands outside of code blocks."""
    out, code = [], ""
    for line in lines:
        mark = re.match(r"[ \t>]*(`{3,}|~{3,})(.*)", line)
        out.append(not code and not mark)
        if code or mark:
            code = "" if code and mark and mark.group(1).startswith(code) and not mark.group(2).strip() else code or mark.group(1)
    return out


def without_entries(body, name):
    """A group's text without what Athena wrote in it for the page: its row, its line in a list. All else is the user's."""
    lines = body.split("\n")
    return "\n".join(line for line, free in zip(lines, _no_code(lines)) if not (free and (own_row(line, name) or own_entry(line, name))))


def without_tables(body, names):
    """A group's text without the rows Athena wrote in it for these pages; a table in which none is left goes with its head."""
    lines, out, n = body.split("\n"), [], 0
    free = _no_code(lines)
    while n < len(lines):
        if not (free[n] and lines[n].startswith("|")):
            out.append(lines[n])
            n += 1
            continue
        end = n
        while end < len(lines) and free[end] and lines[end].startswith("|"):
            end += 1
        rest = [line for line in lines[n:end] if not any(own_row(line, name) for name in names)]
        gone = len(rest) < end - n and len(rest) <= 2
        out += [] if gone else rest
        n = end  # the empty line behind it stays: it can keep two parts of a page's text apart
    return "\n".join(out)


_LONG = 5000  # signs in a line of properties; a longer one stays as it is


def in_properties(note, link, words):
    """`note` with each `link` (a compiled pattern) among its properties replaced by `words(match)`: in quotes where it had none, since
    a name such as `Web: A` is no YAML by itself. A property stays as it was if they all wouldn't say the same afterwards."""
    head, body = _parts(note)
    if not link.search(head):
        return note
    was, made, starts, depth, text = head.split("\n"), [], [], 0, None
    for n, line in enumerate(was):
        if depth <= 0 and re.match(r"[^\s#\]}-]", line):
            starts.append(n)
        fits = len(line) <= _LONG
        far = len(line) - len(line.lstrip(" "))
        if text is not None and (not line.strip() or far > text):  # a text of several lines, `|` or `>`: all of it is words
            made.append(link.sub(words, line) if fits else line)
            continue
        text = far if fits and re.match(r"[|>][+-]?\d?[+-]?\s*(?:#.*)?$", line[_PROPERTY.match(line).end():]) else None
        made.append(_in_property(line, link, words, depth > 0) if fits and link.search(line) else line)
        if fits and (depth > 0 or line[_PROPERTY.match(line).end():][:1] == "["):  # a list in brackets can go on in the next lines
            depth += line.count("[") - line.count("]")
    if _same(was, made, link, words):
        return "\n".join(made) + body
    for a, b in zip(starts, [*starts[1:], len(was)]):  # not all together: each property by itself
        if was[a:b] != made[a:b] and _same(was, one := was[:a] + made[a:b] + was[b:], link, words, range(a, b)):
            was = one
    return "\n".join(was) + body


def _same(was, made, link, words, lines=None):
    """Whether `made` says what `was` says with a plain word in each link's place, which is good YAML anywhere, and the name for that word."""
    said = []
    plain = [link.sub(lambda m: said.append(words(m)) or f"zqlink{len(said) - 1}zq", line) if (lines is None or n in lines) and len(line) <= _LONG else line for n, line in enumerate(was)]
    should, does = _read("\n".join(plain)), _read("\n".join(made))
    if should is None:  # nobody could read them before either
        return lines is None
    seen = set()

    def same(x, y):
        if (id(x), id(y)) in seen:  # a property can hold itself, or one thing many times
            return True
        if isinstance(x, (dict, list)):
            seen.add((id(x), id(y)))
        if isinstance(x, dict):
            return isinstance(y, dict) and len(x) == len(y) and all(same(k, l) and same(v, w) for (k, v), (l, w) in zip(x.items(), y.items()))
        if isinstance(x, list):
            return isinstance(y, list) and len(x) == len(y) and all(map(same, x, y))
        if isinstance(x, str) and "zqlink" in x:
            parts = re.split(r"zqlink(\d+)zq", x)
            return any(y == "".join(way(said[int(part)]) if n % 2 else part for n, part in enumerate(parts)) for way in _WAYS)
        return x == y or x != x
    try:
        return same(should, does)
    except RecursionError:
        return False


def _as_json(word):
    try:
        return json.loads(f'"{word}"')
    except ValueError:
        return word


_WAYS = (lambda word: word, lambda word: word.replace("''", "'"), _as_json)  # as it stands, or as a text in either kind of quotes says it: all of it is in one kind


def _in_property(line, link, words, in_list):
    at = 0 if in_list else _PROPERTY.match(line).end()
    lead, value = line[:at], line[at:]
    quoted = lambda text: json.dumps(text, ensure_ascii=False)
    if not in_list and not lead.strip():  # a line of a longer text
        return link.sub(words, line)
    if in_list or value[:1] in "\"'[{":
        def part(m):
            piece = m.group()
            return link.sub(words, piece) if piece[0] in "\"'" else quoted(words(link.match(piece)))  # in quotes the words stand as they were written
        return lead + re.sub(_QUOTED + "|" + link.pattern, part, value)
    text, note = re.fullmatch(r"(.*?)(\s+#.*|\s*)", value, re.S).groups()
    return lead + quoted(link.sub(words, text)) + note if link.search(text) else line


def _read(head, as_written=False):
    """The properties, or None. `as_written`: each value as its text, so `3.10`, `yes` and `010` are no number and no truth value."""
    try:
        import yaml  # type: ignore
        read = yaml.load(Loader=yaml.BaseLoader if as_written else yaml.SafeLoader, stream=re.sub(r"^---[ \t]*\r?\n|(?<=\n)---[ \t]*\r?\n?\Z", "", head))
    except Exception:
        return None
    return read if isinstance(read, dict) else None

"""Title a text-only X post from its opening words, not its author (athena-26).

The capture titles an X post "<display name> @handle". Naming strips the
handle and the LLM often keeps the bare name, so every post by one author got
one title: 12 posts by @gengdaJ were all "X: 逸尘" (12-02). The user approved
"X: <author> — <the post's opening words>" for those; create_wiki_page, the
writer every X capture goes through, applies the same shape to new ones.

  author(raw_text)                  -> (display name, handle) or ("", "")
  opening_words(raw_text)           -> the post's first sentence, capped, or ""
  fix_title(title, url, raw_text)   -> the title, or the better one when the
                                       title is only the author
"""
from __future__ import annotations

import re

OPENING_MAX = 40
_X_URL = re.compile(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/", re.I)
_PREFIX = re.compile(r"^\s*X\s*:\s*", re.I)
_TITLE_FM = re.compile(r'^title:\s*"?(.*?)"?\s*$', re.M)
_NAME_HANDLE = re.compile(r"^(.*?)\s*@(\w{1,15})\s*$")
_BOLD_AUTHOR = re.compile(r"^\*\*(.+?)\s+@(\w{1,15})\*\*\s*$")
_SENTENCE_END = re.compile(r"[。！？!?]|\.(?=\s|$)")


def _frontmatter_and_body(raw_text: str) -> tuple[str, str]:
    if raw_text.startswith("---\n"):
        end = raw_text.find("\n---", 4)
        if end != -1:
            return raw_text[4:end], raw_text[end + 4:]
    return "", raw_text


def author(raw_text: str) -> tuple[str, str]:
    fm, body = _frontmatter_and_body(raw_text)
    m = _TITLE_FM.search(fm)
    if m:
        nh = _NAME_HANDLE.match(m.group(1).strip())
        if nh:
            return nh.group(1).strip(), nh.group(2)
    for line in body.splitlines():
        b = _BOLD_AUTHOR.match(line.strip())
        if b:
            return b.group(1).strip(), b.group(2)
    return "", ""


def _post_lines(body: str):
    """Lines of the post's own text: after `## Content` and the bold author
    line, up to the first `---` (a quoted post or thread follows it)."""
    lines = body.splitlines()
    try:
        start = next(i for i, l in enumerate(lines) if l.strip() == "## Content") + 1
    except StopIteration:
        start = 0
    for line in lines[start:]:
        s = line.strip()
        if s == "---":
            return
        if not s or s.startswith(("#", "- **", "![", ">")) or _BOLD_AUTHOR.match(s):
            continue
        yield s


def _plain(s: str) -> str:
    s = re.sub(r"!\[(?:[^\]!]|!(?!\[))*\]\([^)\[]*\)", "", s)
    s = re.sub(r"\[([^\[\]]*)\]\([^)\[]*\)", r"\1", s)
    s = re.sub(r"https?://\S*?(?=[.,;:!?。！？，)]*(?:\s|$))", "", s)  # the URL, not the stop after it
    s = re.sub(r"(\*\*|__|~~|`)", "", s)
    s = re.sub(r"(?<!\w)[*_](\S.*?\S|\S)[*_](?!\w)", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def opening_words(raw_text: str) -> str:
    _fm, body = _frontmatter_and_body(raw_text)
    for line in _post_lines(body):
        text = _plain(line)
        if not text:
            continue
        m = _SENTENCE_END.search(text)
        sentence = (text[:m.start()] if m and m.start() > 0 else text).strip(" ,，:：;；-—")
        if not sentence:
            continue
        if len(sentence) <= OPENING_MAX:
            return sentence
        cut = sentence[:OPENING_MAX]
        if " " in cut and re.match(r"[A-Za-z0-9]", sentence[OPENING_MAX:OPENING_MAX + 1] or " "):
            cut = cut.rsplit(" ", 1)[0]  # Latin words are not cut in half; CJK has no spaces to keep
        return cut.rstrip(" ,，:：;；-—") + "…"
    return ""


def _is_only_author(rest: str, name: str, handle: str) -> bool:
    rest = rest.strip().strip('"“”').strip()
    forms = {"", "(see post)", name, f"@{handle}", f"{name} @{handle}", f"{name} (@{handle})"}
    return rest in {f for f in forms if f is not None} or rest.casefold() in {f.casefold() for f in forms}


def fix_title(title: str, url: str | None, raw_text: str) -> str:
    """`title`, unless it is an X post's author alone and the post has words."""
    if not url or not _X_URL.match(url):
        return title
    name, handle = author(raw_text)
    if not handle or not _is_only_author(_PREFIX.sub("", title or ""), name, handle):
        return title
    words = opening_words(raw_text)
    if not words:
        return title
    return f"X: {name} — {words}" if name else f"X: {words}"

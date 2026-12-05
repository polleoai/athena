"""filename_budget.py: page names that fit the filesystem (#250).

APFS, HFS+ and ext4 refuse a file name over 255 bytes. A page file is
"<name>.md", written as "<name>.md.tmp" first, so a page name gets at most
FILENAME_MAX_BYTES of UTF-8. A name built from a title (capture, kb add-content,
file and paper ingest) is cut to fit; a name the user types (kb rename --to,
kb merge --into) is refused instead, since the user chose it and wikilinks will
spell it.

create_wiki_page cuts a title to TITLE_MAX_BYTES before its collision
handling, which may append " (<url tail>)" (at most 43 bytes), so the tail
survives the final cut and two long titles with one prefix stay two files.
"""
from __future__ import annotations

NAME_MAX_BYTES = 255
FILENAME_MAX_BYTES = NAME_MAX_BYTES - len(".md.tmp")   # 248
TITLE_MAX_BYTES = 200

_TRAILING = " ,;:—-."


def utf8_len(s: str) -> int:
    return len(s.encode("utf-8", "surrogatepass"))


def cap_bytes(s: str, max_bytes: int, *, word_boundary: bool = False) -> str:
    """`s` cut to at most `max_bytes` of UTF-8 on a character boundary, trailing
    punctuation and spaces stripped. With word_boundary, the cut moves back to
    the last space when one is in the second half. Unchanged if it fits."""
    if utf8_len(s) <= max_bytes:
        return s
    out, n = [], 0
    for ch in s:
        k = utf8_len(ch)
        if n + k > max_bytes:
            break
        out.append(ch)
        n += k
    cut = "".join(out)
    if word_boundary:
        sp = cut.rfind(" ")
        if sp > len(cut) // 2:
            cut = cut[:sp]
    return cut.rstrip(_TRAILING) or cut


def name_problem(name: str) -> str | None:
    """Why a user-typed page name can't be a file name, or None."""
    n = utf8_len(name)
    if n > FILENAME_MAX_BYTES:
        return (f"the name is {n} bytes of UTF-8; a page name can be at most {FILENAME_MAX_BYTES} "
                f"(the file system allows {NAME_MAX_BYTES} for '<name>.md.tmp'). Choose a shorter name.")
    return None

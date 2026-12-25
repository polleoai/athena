"""Find a wiki page by the name a user types (athena-26).

A name is a filename without .md, and a bare [[name]] link means "the page
with that name". When two pages share a name (wiki/topics/Claude Code.md and
wiki/keywords/Claude Code.md, 12-02), neither the user's argument nor the
links say which one is meant. Every command that acts on a named page used
to take whichever page the glob met first, so `kb rename`, `kb remove` and
`kb merge` could rename, trash or merge the wrong page. They now go through
here and stop, naming the pages, before anything is touched.

  wiki_pages_named(kb, name) -> sorted paths of every wiki page with that name
                                (any case: Obsidian links ignore case)
  find_unique(kb, name, what) -> the one path, None if there is none;
                                 more than one prints them and exits 1
  name_taken(kb, name)        -> every page a NEW page named
                                 `name` would collide with, in wiki/ or
                                 projects/; folder_in="projects" compares the
                                 folders in that parent instead. [] = free.

Names compare by name_key: NFC, then lower case. The Mac's disk (APFS) and NTFS
ignore case and Unicode normalization, so "foo" / "Foo" and "Café" typed NFC
or stored NFD are one file there: a writer that compared exactly opened the
other page for writing. On a case-sensitive disk they are two
files, and [[foo]] would mean both.
"""
from __future__ import annotations

import glob
import os
import sys
import unicodedata


def name_key(name: str) -> str:
    """The form two names are compared in: NFC, then lower() (as Obsidian's
    link match and the Mac's disk do; casefold would make Straße == strasse)."""
    return unicodedata.normalize("NFC", name).lower()


def wiki_pages_named(kb: str, name: str) -> list[str]:
    """Every wiki page a [[name]] link could mean. Obsidian matches link names
    regardless of case, so "Claude code" and "Claude Code" are one name."""
    return _pages_keyed(kb, name, ("wiki",))


def _pages_keyed(kb: str, name: str, roots) -> list[str]:
    # os.walk, not glob: glob("**/*.md") skips ".plan.md", which a writer
    # would then open over (review 2)
    want = name_key(name)
    found = []
    for root in roots:
        for d, _dirs, files in os.walk(os.path.join(kb, root)):
            found += [os.path.join(d, f) for f in files
                      if f.endswith(".md") and name_key(f[:-3]) == want]
    return sorted(found)


def _same_key(p: str):
    """A path as the disk sees it: its folder, and its name by name_key (a path
    typed in NFC names the same file as one stored NFD, review 1)."""
    return (os.path.normcase(os.path.abspath(os.path.dirname(p))), name_key(os.path.basename(p)))


def name_taken(kb: str, name: str, *, folder_in: str | None = None, within=("wiki", "projects"),
               exclude=()) -> list[str]:
    """The one collision check every writer makes before it writes
    a new page or folder. The sorted paths already holding `name` (any case,
    NFC or NFD): pages under the `within` folders (wiki/ and projects/ unless a
    writer names its own folder), or with folder_in, the folders directly in
    <kb>/<folder_in>. Paths in `exclude` (the page being renamed, the pages
    being merged) don't count. [] means the name is free."""
    skip = {_same_key(p) for p in exclude}
    skip_files = set()
    for p in exclude:
        try:
            st = os.stat(p)
            skip_files.add((st.st_dev, st.st_ino))
        except OSError:
            pass
    if folder_in is not None:
        parent = os.path.join(kb, folder_in)
        want = name_key(name)
        try:
            found = sorted(os.path.join(parent, d) for d in os.listdir(parent)
                           if name_key(d) == want and os.path.isdir(os.path.join(parent, d)))
        except OSError:
            found = []
    else:
        found = _pages_keyed(kb, name, within)
    return [p for p in found if _same_key(p) not in skip and _file_id(p) not in skip_files]


def _file_id(p: str):
    try:
        st = os.stat(p)
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def same_page(a: str, b: str) -> bool:
    """Whether two paths name one page: the same file on disk, or the same
    folder and name_key (merge --into a case variant)."""
    ia = _file_id(a)
    return (ia is not None and ia == _file_id(b)) or _same_key(a) == _same_key(b)


def ambiguity(kb: str, name: str, paths: list[str], what: str = "page") -> str:
    lines = [f"Error: {len(paths)} pages are named '{name}', so this {what} can't tell which one "
             f"you mean (nor which [[{name}]] links mean which):"]
    lines += [f"  {os.path.relpath(p, kb)}" for p in paths]
    lines.append("Nothing was changed. Give one of them a distinct name first, then rerun.")
    return "\n".join(lines)


def find_unique(kb: str, name: str, what: str = "page") -> str | None:
    paths = wiki_pages_named(kb, name)
    if len(paths) > 1:
        print(ambiguity(kb, name, paths, what), file=sys.stderr)
        sys.exit(1)
    # One page, typed in its own case: the page. One page in another case
    # stays "not found", as before (callers edit links by the typed name).
    if paths and os.path.splitext(os.path.basename(paths[0]))[0] == name:
        return paths[0]
    return None

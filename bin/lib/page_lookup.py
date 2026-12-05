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
"""
from __future__ import annotations

import glob
import os
import sys


def wiki_pages_named(kb: str, name: str) -> list[str]:
    """Every wiki page a [[name]] link could mean. Obsidian matches link names
    regardless of case, so "Claude code" and "Claude Code" are one name."""
    want = name.casefold()
    return sorted(f for f in glob.glob(os.path.join(kb, "wiki", "**", "*.md"), recursive=True)
                  if os.path.splitext(os.path.basename(f))[0].casefold() == want)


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

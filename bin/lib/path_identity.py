"""path_identity: compare paths by what they are on disk, not by how they are spelled.

On a case-insensitive filesystem (macOS APFS by default, Windows NTFS)
~/projects/athena and ~/Projects/athena are one directory, but os.path.realpath
keeps the case it is given, so comparing realpath strings sees two (12-20: kb
refused its own vault, and make-vault-launcher's "inside the vault" check let a
differently spelled path through).

  same_path(a, b)  a and b name the same file or directory
  inside(p, root)  p is root or below it (root itself counts unless strict)

Both resolve links first (realpath), then compare (st_dev, st_ino). A path
that doesn't exist yet is placed by its nearest existing ancestor: the part
below it is already normalized by realpath, so `..` can't climb back out.
A root that doesn't exist contains nothing.

Stdlib only: vault_env imports it before anything heavy.
"""
from __future__ import annotations

import os
from typing import Optional


def _key(path, st):
    # Some filesystems (SMB shares, FUSE without use_ino, some FAT setups) report
    # st_ino 0 or reuse it: then every ancestor would "match" the root. Fall back
    # to the case-folded resolved path there (review 12-20).
    if not st.st_ino:
        return ("path", os.path.normcase(os.path.realpath(path)).casefold())
    return (st.st_dev, st.st_ino)


def identity(path):
    """A key for what `path` names after links ((st_dev, st_ino), or the
    case-folded resolved path where inodes aren't usable), or None if it
    doesn't exist."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return _key(path, st)


def _lidentity(path):
    """identity() of the entry itself (a link is not followed)."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return None
    return _key(path, st) if st.st_ino else ("path", os.path.normcase(os.path.abspath(path)).casefold())


def same_path(a, b) -> bool:
    """True when a and b name the same existing file or directory. Two paths that
    don't exist are the same only if they resolve to the same string."""
    ia, ib = identity(a), identity(b)
    if ia is not None and ib is not None:
        return ia == ib
    if ia is None and ib is None:
        return os.path.realpath(a) == os.path.realpath(b)
    return False


def relative_to(path, root) -> Optional[str]:
    """The part of `path` below `root` ("" for root itself), spelled as `path`
    resolves; None when `path` isn't root or below it. Join it to root's own
    spelling to name the file the way the rest of the run names the vault."""
    rid = identity(root)
    if rid is None:
        return None
    p = os.path.realpath(path)
    tail = []
    while True:
        if identity(p) == rid:
            return os.path.join(*reversed(tail)) if tail else ""
        parent, name = os.path.split(p)
        if parent == p:
            return None
        tail.append(name)
        p = parent


def inside(path, root, strict: bool = False) -> bool:
    """True when `path` resolves to `root` or somewhere below it (strict: below only)."""
    rel = relative_to(path, root)
    return rel is not None and not (strict and rel == "")


def respell(path, root, _listings=None) -> Optional[str]:
    """`path` named the way the rest of a run names the vault: root's own
    spelling, then each component as its directory lists it (letter case as on
    disk). The last component is not followed if it is a link. None when the
    path's directory isn't root or below it. A component not on disk yet keeps
    the caller's spelling. `_listings` caches directory listings across calls
    (pass one dict for a batch of paths)."""
    ap = os.path.abspath(path)
    r = os.path.abspath(root)
    if ap == r:
        return r
    if ap.startswith(r.rstrip(os.sep) + os.sep):
        parent_rel = os.path.dirname(ap[len(r.rstrip(os.sep)) + 1:])  # lexical: no link is followed
    else:
        parent_rel = relative_to(os.path.dirname(ap), root)
        if parent_rel is None:
            return None
    parts = [x for x in parent_rel.split(os.sep) if x] + [os.path.basename(ap)]
    cache = {} if _listings is None else _listings
    cur = r
    for comp in parts:
        if cur not in cache:
            try:
                cache[cur] = os.listdir(cur)
            except OSError:
                cache[cur] = []
        names = cache[cur]
        if comp not in names:
            want = _lidentity(os.path.join(cur, comp))
            if want is not None:
                for n in names:
                    if _lidentity(os.path.join(cur, n)) == want:
                        comp = n
                        break
        cur = os.path.join(cur, comp)
    return cur

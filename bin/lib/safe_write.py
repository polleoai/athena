"""safe_write: every write into a vault goes through here.

Security Rule 2: kb never writes outside the vault, links included. A vault can come
from someone else, and a link planted in it at a name kb is about to write sent the
write wherever the link pointed: `Alpha.md.tmp` linked to the code copy's bin/kb made
`kb refresh-wiki Alpha` replace bin/kb, through an --untrusted launcher (security
review of 1.10.0). The same goes for the page itself being a link, and for a
folder on the way.

  replace_text / replace_bytes   whole-file replace: a new file with a random name
                                 next to the target, then os.replace
  open_in                        open() for writing in place ('w', 'a', 'x', 'r+', and 'b')
  write_text / write_bytes       open_in, in one call
  move, copy, rename, makedirs   the os/shutil ones, with both ends checked
  remove, rmtree                 deletes, which must not leave the vault either
  bring_in                       move() for a temp file made outside the vault
  vault_glob                     glob.glob without the files that lead outside
  guard_reads                    no open() in this process follows a link out of the vault

Rules, the same for all of them:
  * the folder the file really is in must be the vault or below it;
  * a target that is a link is written where it points if that is in the vault, and
    refused if it isn't, whether or not the file it points to exists;
  * a target that shares its contents with another name (a hard link) is replaced,
    never written through: the other name may be outside.
A refusal is UnsafePath, an OSError, raised before anything is written.

tests/test_vault_writes.py fails on a new write that doesn't come through here.
What this doesn't do: win a race against a process that changes the vault while kb
runs. Such a process can already write to the vault, and to whatever it can reach.

Stdlib only.
"""
from __future__ import annotations

import errno
import glob as _glob
import io
import os
import shutil
import stat
import sys
import tempfile
import time

import program_search  # noqa: F401  (Windows: no program from the current folder)
from path_identity import inside


class UnsafePath(OSError):
    """The write would land outside the vault."""

    def __init__(self, path, why):
        super().__init__(errno.EPERM, f"refused: {why}", str(path))


class EscapesVault(UnsafePath, ValueError):
    """UnsafePath where callers have always been given a ValueError (snapshot.py)."""


def real_target(root, path) -> str:
    """Where a write to `path` really lands. Raises UnsafePath if that isn't inside `root`."""
    p = os.path.abspath(os.fspath(path))
    if not inside(os.path.dirname(p), root):
        raise UnsafePath(p, "its folder is outside the vault")
    if os.path.islink(p):
        p = os.path.realpath(p)
        if not inside(p, root, strict=True):
            raise UnsafePath(path, "it is a link that leads outside the vault")
        if os.path.islink(p):  # realpath stops at a loop
            raise UnsafePath(path, "it is a link that leads nowhere")
        return p
    return os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))


def is_safe(root, path) -> bool:
    try:
        real_target(root, path)
        return True
    except OSError:
        return False


# What a command writes besides the pages it is about: its trash, its ledgers, its state.
FIXED_PLACES = ("wiki", "raw", "inbox", ".athena", ".kb-trash", ".kb-trash/.undone", "index.md",
                "inbox/url-new.txt", "inbox/url-resolved.tsv", "inbox/url-dead.txt",
                ".athena/audit.jsonl", ".athena/search.db", ".athena/config.json", ".athena/orphan-registry.json")


def linked_out(root) -> list:
    """The FIXED_PLACES that lead outside the vault. Asked before a command starts: found
    at the write, it would stop a remove that has already trashed the page."""
    out = []
    for rel in FIXED_PLACES:
        p = os.path.join(root, *rel.split("/"))
        if os.path.lexists(p) and not (is_safe(root, p) and inside(p, root, strict=True)):
            out.append(rel)
    return out


def _mode_for(target) -> int:
    try:
        return os.stat(target).st_mode & 0o777
    except OSError:
        mask = os.umask(0)
        os.umask(mask)
        return 0o666 & ~mask


def _os_replace(tmp, target) -> None:
    # Windows refuses while another program has the file open for a moment (Obsidian, a scanner).
    for wait in (0.05, 0.1, 0.2, 0.4, None):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if wait is None or os.name != "nt":
                raise
            time.sleep(wait)


def replace_bytes(root, path, data: bytes) -> str:
    """Replace `path`'s whole content in one step; a reader sees the old file or the new one."""
    target = real_target(root, path)
    _changing(root, target)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".kb-write-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            os.chmod(tmp, _mode_for(target))
        except OSError:
            pass
        _os_replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


def _encoded(text, encoding, errors, newline) -> bytes:
    buf = io.BytesIO()
    w = io.TextIOWrapper(buf, encoding=encoding or "utf-8", errors=errors, newline=newline)
    w.write(text)
    w.flush()
    return buf.getvalue()


def replace_text(root, path, text, encoding="utf-8", errors=None, newline=None) -> str:
    """replace_bytes for text. `newline` as in open(): None writes the platform's line ends."""
    return replace_bytes(root, path, _encoded(text, encoding, errors, newline))


def open_in(root, path, mode="w", encoding=None, errors=None, newline=None):
    """open() for writing a file of the vault in place (its created date and other
    metadata stay). For a whole-file rewrite that must not be seen half done, use
    replace_text."""
    if not set(mode) & set("wax+"):
        raise ValueError(f"open_in is for writing, not {mode!r}")
    target = real_target(root, path)
    _changing(root, target)
    if "x" not in mode:
        try:
            st = os.lstat(target)
        except OSError:
            st = None
        if st is not None and st.st_nlink > 1 and not os.path.isdir(target):
            # A hard link: give the vault its own copy, then write that.
            with open(target, "rb") as f:
                replace_bytes(root, target, f.read())

    def opener(p, flags):
        return os.open(p, flags | getattr(os, "O_NOFOLLOW", 0), 0o666)
    if "b" in mode:
        return open(target, mode, opener=opener)
    return open(target, mode, encoding=encoding, errors=errors, newline=newline, opener=opener)


def write_text(root, path, text, encoding="utf-8", errors=None, newline=None) -> int:
    with open_in(root, path, "w", encoding=encoding, errors=errors, newline=newline) as f:
        return f.write(text)


def write_bytes(root, path, data) -> int:
    with open_in(root, path, "wb") as f:
        return f.write(data)


def makedirs(root, path) -> str:
    """os.makedirs(exist_ok=True), refused when the folder is, or would be, outside the vault."""
    p = os.path.abspath(os.fspath(path))
    if not inside(p, root):  # a missing part is placed by its nearest existing folder
        raise UnsafePath(p, "the folder is outside the vault")
    os.makedirs(p, exist_ok=True)
    if not inside(p, root):
        raise UnsafePath(p, "the folder is outside the vault")
    return p


# Called with (root, path) before a file is made, changed, replaced, moved or removed; what it
# raises stops the change. snapshot.keep_copies sets it, for a run that repairs pages.
before_change = None


def _changing(root, *paths) -> None:
    if before_change is not None:
        for p in paths:
            before_change(root, p)


def _entry(root, path) -> str:
    """`path` as a directory entry (a link is the link, not what it points to), its folder in the vault."""
    p = os.path.abspath(os.fspath(path))
    if not inside(os.path.dirname(p), root):
        raise UnsafePath(p, "its folder is outside the vault")
    return p


def rename(root, src, dest) -> None:
    """os.replace within the vault. Links are moved, never followed."""
    s, d = _entry(root, src), _entry(root, dest)
    _changing(root, s, d)
    _os_replace(s, d)


def move(root, src, dest) -> str:
    """shutil.move within the vault. Both ends are checked: moving a file away from
    outside the vault deletes it there (a page's raw_path can name one). A dest that is a
    link is replaced."""
    s = _entry(root, src)
    _changing(root, s)
    return bring_in(root, s, dest)


def bring_in(root, src, dest) -> str:
    """shutil.move from anywhere into the vault: only for a file this run made (a temp folder)."""
    d = _entry(root, dest)
    _changing(root, d)
    if os.path.islink(d):
        os.unlink(d)
    return shutil.move(os.fspath(src), d)


def remove(root, path) -> None:
    """os.remove of a file or link in the vault; the link goes, not what it points to."""
    p = _entry(root, path)
    _changing(root, p)
    os.unlink(p)


def rmtree(root, path) -> None:
    """Delete a folder of the vault. A link to a folder is only unlinked."""
    p = _entry(root, path)
    if not inside(p, root, strict=True) and not os.path.islink(p):
        raise UnsafePath(p, "it is not a folder inside the vault")
    _changing(root, p)
    if os.path.islink(p):
        os.unlink(p)
    else:
        shutil.rmtree(p)


def copy(root, src, dest) -> str:
    """shutil.copy2 to a place in the vault (src may be anywhere); src is followed, dest never is."""
    d = _entry(root, dest)
    _changing(root, d)
    if os.path.lexists(d) and not os.path.isdir(d):
        os.unlink(d)
    return shutil.copy2(os.fspath(src), d)


def copy_temp(root, src, dest) -> str:
    """copy() of a temp file. mkstemp makes those private (0600): the copy gets the mode a new file gets."""
    d = copy(root, src, dest)
    os.chmod(d, _mode_for(os.path.join(d, "none")))
    return d


def stored_rel(rel, under):
    """A path that something in the vault names (frontmatter, the search index, a queue), as
    `<under>/<folder...>/<file>` with forward slashes, or None when it isn't a plain path below
    `under`. One spelling for the check and for every later use: `raw/x/..` was once refused as
    a file and then used for its last part, which is the folder above."""
    if not isinstance(rel, str) or "\0" in rel:
        return None
    parts = rel.replace("\\", "/").split("/")
    if len(parts) < 2 or parts[0] != under or any(p in ("", ".", "..") for p in parts):
        return None
    return "/".join(parts)


def stored_file(root, rel, under):
    """The file such a path names, or None when it isn't a file really in `<root>/<under>/`.
    What names it can come from someone else's vault: followed as it stands, it could bring
    any file on the computer into a page or to a model. Open what this returns, never `rel`."""
    clean = stored_rel(rel, under)
    if clean is None:
        return None
    p, top = os.path.join(root, *clean.split("/")), os.path.join(root, under)
    return p if os.path.isfile(p) and inside(p, top, strict=True) and inside(p, root, strict=True) else None


def raw_rel(rel):
    """stored_rel for a page's raw_path."""
    return stored_rel(rel, "raw")


def raw_source(root, rel):
    """stored_file for a page's raw_path."""
    return stored_file(root, rel, "raw")


def page_file(root, rel):
    """stored_file for a page the search index names: a .md file in wiki/."""
    return stored_file(root, rel, "wiki") if isinstance(rel, str) and rel.endswith(".md") else None


_told = set()


def _skipped(root, p):
    if p not in _told:
        _told.add(p)
        print(f"  Skipped {os.path.relpath(p, root)}: it leads outside the vault", file=sys.stderr)


def ours(root, path) -> bool:
    """Whether a file or folder about to be read is in the vault; says so once when it isn't."""
    if inside(path, root):
        return True
    _skipped(root, os.fspath(path))
    return False


def vault_glob(root):
    """A stand-in for the glob module that leaves out files leading outside the vault,
    and says so once per file. A command that reads or rewrites every page must not
    take one that isn't the vault's."""
    class _VaultGlob:
        _dirs: dict = {}

        def _ok(self, p):
            d = os.path.dirname(os.path.abspath(p))
            if d not in self._dirs:
                self._dirs[d] = inside(d, root)
            if self._dirs[d] and not os.path.islink(p):
                return True
            if self._dirs[d] and inside(p, root):
                return True
            _skipped(root, p)
            return False

        def glob(self, pattern, **kw):
            hits = _glob.glob(os.fspath(pattern), **kw)
            if not os.path.isabs(os.fspath(pattern)) or not os.path.abspath(pattern).startswith(os.path.abspath(root) + os.sep):
                return hits  # not a look into the vault (the code's own files)
            return [p for p in hits if self._ok(p)]

        def iglob(self, pattern, **kw):
            return iter(self.glob(pattern, **kw))

        escape = staticmethod(_glob.escape)
    g = _VaultGlob()
    g._dirs = {}
    return g


# ── reads ────────────────────────────────────────────────────────────

# Folders of a vault that is also Athena's code copy (a cloned repo): code and tools, not
# notes, and their links (a venv's python, a submodule) are the user's own.
_CODE_DIRS = frozenset({"bin", "scripts", "server", "src", "vendor", "node_modules", "tests", "docs", "dist",
                        ".git", ".githooks", ".github", ".venv", "venv", "supabase", "shared"})
_READ_EVENTS = frozenset({"open", "os.listdir", "os.scandir", "sqlite3.connect"})
_guarded: list = []
_hooked = False
_sound: dict = {}  # folders found in the vault, by what they were then (12-23: lint opens 140,000 files)


def _known_folder(d, p):
    """Whether `p`, no link itself, lies in a folder already checked, and that is still the same folder."""
    was = _sound.get(d)
    if was is None:
        return False
    try:
        st = os.stat(d)
        return (st.st_dev, st.st_ino) == was and not stat.S_ISLNK(os.lstat(p).st_mode)
    except OSError:
        return False


def _leads_out(path):
    """The refusal when `path` is named inside a guarded vault and really is outside it, else None."""
    if isinstance(path, int) or path is None:
        return None
    try:
        p = os.path.abspath(os.fsdecode(path))
    except (TypeError, ValueError):
        return None
    # As written, too: abspath takes `link/..` for the folder the link is in, the system for the
    # one above where it leads. (The disk may ignore letter case: a wider net is one more check.)
    raw = os.path.join(os.getcwd(), os.fsdecode(path)) if ".." in os.fsdecode(path) else p
    folder = os.path.dirname(p)
    if raw is p and _known_folder(folder, p):
        return None
    sound = False
    for root, real, code in _guarded:
        top = root.lower() + os.sep
        if not p.lower().startswith(top):
            if raw is p or not raw.lower().startswith(top) or inside(os.path.realpath(raw), real):
                continue
            return UnsafePath(raw, "a link leads outside the vault")
        first = p[len(root) + 1:].split(os.sep, 1)[0]
        if code and first.lower() in _CODE_DIRS:
            continue
        if not inside(p, real) or (raw is not p and not inside(os.path.realpath(raw), real)):
            return UnsafePath(p, "a link leads outside the vault")
        sound = sound or inside(folder, real)
    if sound and raw is p and len(_guarded) <= 2:  # one vault, under its two names at most
        try:
            st = os.stat(folder)
            if st.st_ino:
                _sound[folder] = (st.st_dev, st.st_ino)
        except OSError:
            pass
    return None


def _read_hook(event, args):
    if event in _READ_EVENTS and args:
        why = _leads_out(args[0])
        if why is not None:
            raise why


def guard_reads(root) -> None:
    """From here on, this process opens nothing and lists nothing through a link that leads
    out of the vault `root`. A page, a clip, a source or RULES.md that is such a link would
    otherwise bring a file of the user's into the vault or to a model.

    One hook under Python's own open(), so it holds for every reader, a library's and next
    year's too. It is called where a process starts (kb_dispatch, restrict.guard_entry, the
    MCP server, the bulk scripts; tests/test_vault_writes.py checks each). A file the user
    names outside the vault (`kb add /path/file`) is not named inside it, so it still opens.
    Programs that Athena starts have their own guard or are given text, not a path."""
    global _hooked
    root = os.path.abspath(os.fspath(root))
    if not os.path.isdir(root) or any(r == root for r, _real, _code in _guarded):
        return
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    real = os.path.realpath(root)
    _guarded.append((root, real, real == here))
    if real != root:
        _guarded.append((real, real, real == here))
    if not _hooked:
        sys.addaudithook(_read_hook)
        _hooked = True

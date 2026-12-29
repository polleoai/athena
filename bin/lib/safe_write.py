"""safe_write: every write into a vault goes through here.

Security Rule 2: kb never writes outside the vault, links included. A vault can come
from someone else, and a link planted in it at a name kb is about to write sent the
write wherever the link pointed: `Alpha.md.tmp` linked to the code copy's bin/kb made
`kb refresh-wiki Alpha` replace bin/kb, through an --untrusted launcher (security
review of 1.10.0). The same goes for the page itself being a link, and for a
folder on the way.

  replace_text / replace_bytes   whole-file replace: a new file with a random name
                                 next to the target, then os.replace
  open_in                        open() for writing in place ('w', 'a', 'x', 'r+', and 'b'); a note
                                 is judged at the end and then written as a whole
  write_text / write_bytes       open_in, in one call
  move, copy, rename, makedirs   the os/shutil ones, with both ends checked
  remove, rmtree                 deletes, which must not leave the vault either
  bring_in                       move() for a temp file made outside the vault
  vault_glob                     glob.glob without the files that lead outside
  guard_reads                    no open() in this process follows a link out of the vault
  restore_stopped                puts back the old text of a note that a killed command left half written

A note that is there already is written in place by all of them, so it stays the same file: people sort by
the created date, and Windows and Linux give a new file today's. Its old text is kept in .athena/ until the
write is done (_in_place).

A note (a .md file outside the hidden folders) is also judged as it is about to be written, by
note_safety.settle: what a plugin or Obsidian would run in it must have been there before, or it is
made plain. "Before" is
  * the file as it is on disk, for a note that is changed or added to;
  * the texts given as was=, for a page written under a new name or merged from others;
  * nothing, for a new note.
A command that changes links says how with relink=, since a link can stand in the user's own query.
move, copy and rename take a note as it is. A file that becomes a note that way (out of a hidden folder,
from another ending, from outside the vault) is a new note; as_is=True is for undo and the trash.
If the rule itself fails, the note is written with no active sign left, and stderr says so.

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

import contextlib
import errno
import glob as _glob
import io
import json
import locale
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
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


def is_note(root, path) -> bool:
    """A file that Obsidian shows as a note. It doesn't show what is in a hidden folder, but it follows
    a link to one: a note if the path as it is written or the real one is in sight."""
    def seen(p, top):
        try:
            rel = os.path.relpath(p, top)
        except ValueError:  # Windows: two drives
            return False
        return rel.lower().endswith(".md") and not any(s.startswith(".") for s in rel.split(os.sep))
    p, top, real = os.path.abspath(os.fspath(path)), os.path.abspath(os.fspath(root)), os.path.realpath(root)
    return seen(p, top) or seen(p, real) or seen(os.path.realpath(p), real)


def _on_disk(target):
    if os.path.lexists(target) and not os.path.isfile(target):
        return []  # a pipe would never end
    try:
        with open(target, "rb") as f:
            return [f.read().decode("utf-8", "surrogateescape")]
    except FileNotFoundError:
        return []


def _settled(root, target, text, was, relink, typed=()):
    """`text` as note_safety.settle lets it be written to the note `target`. Never raises."""
    import note_safety  # here: it needs nothing of this module, and most callers write no note
    try:
        return note_safety.settle(text, [*was] if not isinstance(was, str) else [was], root, relink, typed)
    except Exception as e:  # noqa: BLE001  the write must happen, and never unjudged
        print(f"  {os.path.relpath(target, root)}: the check for active code failed ({type(e).__name__}: {e}). "
              "It was written as plain text.", file=sys.stderr)
        try:
            return note_safety._flat(text)
        except Exception:  # noqa: BLE001  not even that: every sign, without it
            pass
        return re.sub(r"[<`~%&$=!^]|:(?=:)|#(?=\w+;)|\](?=\()|\\(?:x[0-9a-fA-F]{2}|u(?![dD][89a-fA-F])[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})", lambda m: "\u200b" + m.group() + "\u200b", text)


def replace_bytes(root, path, data: bytes, was=(), relink=None) -> str:
    """Replace `path`'s whole content. In one step, so that a reader sees the old file or the new one, but
    for a note that is there already: that stays the same file (_in_place)."""
    target = real_target(root, path)
    if is_note(root, path):
        text = data.decode("utf-8", "surrogateescape")
        with _writing(target):
            data = _settled(root, target, text, [*_on_disk(target), *([was] if isinstance(was, str) else was)], relink).encode("utf-8", "surrogateescape")
            _changing(root, target)
            _put_note(root, target, data)
        return target
    _changing(root, target)
    _put(target, data)
    return target


def _put(target, data) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".kb-write-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            os.chmod(tmp, _mode_for(target))
            born = getattr(os.stat(target), "st_birthtime", None)
            if born:  # the created date stays on a Mac, which takes an earlier changed date for it
                os.utime(tmp, (born, born))
                os.utime(tmp)
        except OSError:
            pass
        _os_replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


STOPPED = "note-being-written-"  # in .athena/: a note's old and new text while it is written


def _put_note(root, target, data) -> None:
    """Write a note: in place if it is there, else (or if in place can't or mustn't be) as a new file."""
    try:
        st = os.lstat(target)
    except FileNotFoundError:
        return _put(target, data)
    if st.st_nlink > 1 or not stat.S_ISREG(st.st_mode) or not os.access(target, os.W_OK):
        return _put(target, data)  # a hard link's other name may be outside the vault
    return _in_place(root, target, data)


def _fill(f, data) -> None:
    rest = memoryview(data)
    while rest:
        rest = rest[f.write(rest):]
    f.truncate(len(data))


def _over(target, data) -> None:
    def opener(p, flags):
        return os.open(p, flags | getattr(os, "O_NOFOLLOW", 0))
    for wait in (0.05, 0.1, 0.2, 0.4, None):  # as in _os_replace
        try:
            f = open(target, "r+b", buffering=0, opener=opener)
            break
        except PermissionError:
            if wait is None or os.name != "nt":
                raise
            time.sleep(wait)
    with f:
        _fill(f, data)


def _lock(fd):
    """Whether `fd` is ours alone now; None where it can't be locked at all (some network disks). The system takes the lock back when the program ends, however it ends."""
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 1 << 40, os.SEEK_SET)  # a byte that isn't there: what is there stays readable
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as e:
        return False if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES, errno.EDEADLK) else None


_held = threading.local()


@contextlib.contextmanager
def _writing(target):
    """One command at a time, from reading a note until it is written: two that add to it at once both do. The lock
    is on the note's folder, so it holds for a new note too and leaves nothing behind; Windows can't lock a
    folder, nor can some network disks: there it is on the note. Whoever holds it longer than ten seconds isn't
    waited for, and not again in that folder."""
    mine, tired = _held.__dict__.setdefault("folders", set()), _held.__dict__.setdefault("tired", set())
    folder = os.path.dirname(target)
    if folder in mine:
        yield
        return
    fd = None
    try:
        for path, how in ((folder, os.O_RDONLY), (target, os.O_RDWR)):
            try:
                if os.name == "nt" and path == folder or path == target and not (os.path.isfile(target) and os.lstat(target).st_nlink == 1):
                    continue
                fd = os.open(path, how)
            except OSError:
                continue
            end = time.monotonic() + (0 if folder in tired else 10)
            while (got := _lock(fd)) is False and time.monotonic() < end:
                time.sleep(0.02)
            if got:
                tired.discard(folder)
            if got is False and folder not in tired:
                tired.add(folder)
                print(f"  {os.path.basename(target)}: another program holds this folder. Going on without waiting.", file=sys.stderr)
            if got is not None:
                break
            os.close(fd)  # it can't be locked: the note itself, then
            fd = None
        mine.add(folder)
        yield
    finally:
        mine.discard(folder)
        if fd is not None:
            os.close(fd)


def _in_place(root, target, data) -> None:
    """Write over a note, which stays the same file. Both texts stand in .athena/ meanwhile: a command that is
    killed here leaves a note that is half the one and half the other, and restore_stopped finds it."""
    with open(target, "rb") as f:
        old = f.read()
    folder = os.path.join(root, ".athena")
    fresh = not os.path.isdir(folder)
    makedirs(root, folder)
    both, done = None, True  # until the note is touched, there is nothing to put back
    try:
        fd, both = tempfile.mkstemp(dir=folder, prefix=STOPPED, suffix=".tmp")
        with os.fdopen(fd, "wb") as f:
            _lock(fd)
            f.seek(0)
            f.write(json.dumps({"note": os.path.relpath(target, os.path.realpath(root)), "old": len(old), "new": len(data)}).encode("ascii") + b"\n")
            f.write(old)
            f.write(data)
            f.flush()
            with contextlib.suppress(OSError):  # on the disk before the note is touched: the power can fail
                os.fsync(fd)
            done = False
            try:
                _over(target, data)
            except BaseException:
                _over(target, old)
                done = True
                raise
            done = True
    finally:
        if done:
            if both:
                with contextlib.suppress(OSError):
                    os.unlink(both)
            if fresh:
                with contextlib.suppress(OSError):
                    os.rmdir(folder)


def _half_written(now, old, new) -> bool:
    """Whether `now` is what a kill leaves: the new text up to some place and the old one from there on, or the same
    while the old text is put back (old, new, old). A note the user has shortened is none."""
    if len(now) < len(old):
        return False
    a = len(os.path.commonprefix([old, now]))
    b = len(now)
    if b == len(old):
        while b > a and old[b - 1] == now[b - 1]:
            b -= 1
    return now[a:b] == new[a:b]


def restore_stopped(root) -> None:
    """Put back the old text of a note that a killed command left half written. It is called where a process
    starts, next to guard_reads. A note that was changed since is the user's: then the old text goes into a
    file of its own, and stderr says where. Never raises.

    The old text goes back as it was, unjudged: it is the user's note, and what is active in it is theirs. A
    planted leftover gains nothing by that. It reaches only a note in the vault that already is a mix of its
    two texts, and who can write into .athena/ can write the note."""
    folder = os.path.join(root, ".athena")
    try:
        names = [n for n in os.listdir(folder) if n.startswith(STOPPED) and n.endswith(".tmp")] if inside(folder, root, strict=True) else []
    except OSError:
        return
    for n in sorted(names):
        try:
            _restore(root, os.path.join(folder, n))
        except OSError as e:
            print(f"  .athena/{n}: a note that was being written when a command was stopped could not be put back: {e}", file=sys.stderr)


def _restore(root, both) -> None:
    if os.path.islink(both) or not os.path.isfile(both):
        return
    with open(both, "r+b") as f:
        age = time.time() - os.fstat(f.fileno()).st_mtime
        if not _lock(f.fileno()) and age < 3600:  # another command is writing. (A disk may know no locks.)
            return
        f.seek(0)
        head, _, texts = f.read().partition(b"\n")
        try:
            what = json.loads(head)
            note, n, more = str(what["note"]), what["old"], what["new"]
            whole = type(n) is type(more) is int and n >= 0 <= more and len(texts) == n + more
        except (ValueError, KeyError, TypeError, RecursionError):
            whole = False
        if whole:
            _give_back(root, note, texts[:n], texts[n:])
        elif age < 60:  # perhaps it is being written right now
            return
        # else: it was killed before it touched the note
    with contextlib.suppress(FileNotFoundError):
        os.unlink(both)


def _give_back(root, note, old, new) -> None:
    try:
        target = real_target(root, os.path.join(root, note))
        inside_ = os.path.isdir(os.path.dirname(target))
    except (OSError, ValueError):  # it leads outside now, or it was never a note
        target, inside_ = None, False
    with _writing(target) if inside_ else contextlib.nullcontext():
        _give_back_to(root, note, target, old, new)


def _give_back_to(root, note, target, old, new) -> None:
    now = None
    try:
        if target is None:
            raise ValueError(note)
        if target.lower().endswith(".md") and os.path.isfile(target):
            with open(target, "rb") as f:
                now = f.read()
    except (OSError, ValueError):  # it leads outside now, or it was never a note
        pass
    if now is not None and now in (old, new):
        return
    def keep(text, prefix):
        fd, kept = tempfile.mkstemp(dir=os.path.join(root, ".athena"), prefix=prefix, suffix=".md")
        with os.fdopen(fd, "wb") as f:
            f.write(text)
        return f".athena/{os.path.basename(kept)}"
    if now is not None and _half_written(now, old, new):
        there = keep(now, "text-between-")  # a small change of the user's can look just like it
        (_over if os.lstat(target).st_nlink == 1 else _put)(target, old)
        print(f"  {note!r}: a command was stopped while it wrote this page. The text from before is back. "
              f"What stood in the page is in {there}.", file=sys.stderr)
        return
    print(f"  {note!r}: a command was stopped while it wrote this page, and the page was changed since, so it stays as it is. "
          f"The text from before is in {keep(old, 'text-before-')}.", file=sys.stderr)


def _encoded(text, encoding, errors, newline) -> bytes:
    buf = io.BytesIO()
    w = io.TextIOWrapper(buf, encoding=encoding or "utf-8", errors=errors, newline=newline)
    w.write(text)
    w.flush()
    return buf.getvalue()


def replace_text(root, path, text, encoding="utf-8", errors=None, newline=None, was=(), relink=None) -> str:
    """replace_bytes for text. `newline` as in open(): None writes the platform's line ends."""
    return replace_bytes(root, path, _encoded(text, encoding, errors, newline), was, relink)


def _try_opening(target, mode) -> None:
    """The errors open() gives at once: there already, no such folder, not to be written, a pipe.
    Before there is a _Note: an object that failed to open would still be closed, and write."""
    flags = os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        os.close(os.open(target, flags | (os.O_CREAT | os.O_EXCL if "x" in mode else 0), 0o666))
    except FileNotFoundError:
        if not os.path.isdir(os.path.dirname(target)):
            raise


class _Note(io.StringIO):
    """What open_in gives for a note: the text is kept until the file is closed, judged as a whole and
    then written (_put_note). Until then, and after an error or a stop, the old note is there."""

    def __init__(self, root, target, mode, encoding, errors, newline, was, relink, typed):
        super().__init__(newline="\n")
        self._args = root, target, encoding, errors, newline, was, relink, typed
        self._mode = mode

    def __exit__(self, kind, *error):
        if kind is not None and not self.closed:  # the text isn't whole
            super().close()
            if "x" in self._mode:
                os.unlink(self._args[1])
        self.close()

    def close(self):
        if self.closed:
            return
        target, text = self._args[1], self.getvalue()
        super().close()
        with _writing(target):
            self._write(text)

    def _write(self, text):
        root, target, encoding, errors, newline, was, relink, typed = self._args
        old = _on_disk(target)
        before = "".join(old) if "a" in self._mode else ""
        whole = _settled(root, target, before + text, [*old, *was], relink, typed)
        if not whole.startswith(before):  # the end of the old text and the start of the new one
            before, encoding, errors, newline = "", "utf-8", "surrogateescape", ""
        new = whole[len(before):]
        try:
            data = _encoded(new, encoding or locale.getpreferredencoding(False), errors, newline)
        except UnicodeEncodeError:
            if new == text:
                raise
            data = _encoded(new, "utf-8", errors, newline)  # the mark isn't in every code page
        _put_note(root, target, before.encode("utf-8", "surrogateescape") + data)


def open_in(root, path, mode="w", encoding=None, errors=None, newline=None, was=(), relink=None, typed=()):
    """open() for writing a file of the vault. A note is judged and written as a whole when it is closed (_Note);
    any other file is written as it comes. `typed`: texts in it that the user typed just now; their formulas stay. For a whole-file rewrite that must not be seen half done, use
    replace_text."""
    if not set(mode) & set("wax+"):
        raise ValueError(f"open_in is for writing, not {mode!r}")
    target = real_target(root, path)
    _changing(root, target)
    if is_note(root, path):
        if set(mode) & set("b+"):
            raise ValueError(f"a note is written as text, whole or added to, not {mode!r}: write_bytes, replace_text")
        _try_opening(target, mode)
        return _Note(root, target, mode, encoding, errors, newline, [was] if isinstance(was, str) else was, relink, typed)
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


def write_text(root, path, text, encoding="utf-8", errors=None, newline=None, was=(), relink=None) -> int:
    with open_in(root, path, "w", encoding=encoding, errors=errors, newline=newline, was=was, relink=relink) as f:
        return f.write(text)


def write_bytes(root, path, data) -> int:
    if real_target(root, path) and is_note(root, path):
        replace_bytes(root, path, data)
        return len(data)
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


def _comes_into_view(root, src, dest) -> bool:
    """Whether `src` becomes a note at `dest` without having been one: nobody has judged it."""
    return os.path.isfile(src) and is_note(root, dest) and not (inside(src, root) and is_note(root, src))


def _into_view(root, src, dest) -> str:
    with open(src, "rb") as f:
        data = f.read()
    if os.path.islink(dest):
        os.unlink(dest)
    return replace_bytes(root, dest, data)


def rename(root, src, dest, as_is=False) -> None:
    """os.replace within the vault. Links are moved, never followed."""
    s, d = _entry(root, src), _entry(root, dest)
    _changing(root, s, d)
    if not as_is and _comes_into_view(root, s, d):
        _into_view(root, s, d)
        os.unlink(s)
        return
    _os_replace(s, d)


def move(root, src, dest, as_is=False) -> str:
    """shutil.move within the vault. Both ends are checked: moving a file away from
    outside the vault deletes it there (a page's raw_path can name one). A dest that is a
    link is replaced."""
    s = _entry(root, src)
    _changing(root, s)
    return bring_in(root, s, dest, as_is)


def bring_in(root, src, dest, as_is=False) -> str:
    """shutil.move from anywhere into the vault: only for a file this run made (a temp folder)."""
    d = _entry(root, dest)
    _changing(root, d)
    if os.path.islink(d):
        os.unlink(d)
    if not as_is and _comes_into_view(root, src, d):
        _into_view(root, src, d)
        os.unlink(src)
        return d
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


def copy(root, src, dest, as_is=False) -> str:
    """shutil.copy2 to a place in the vault (src may be anywhere); src is followed, dest never is."""
    d = _entry(root, dest)
    _changing(root, d)
    if os.path.lexists(d) and not os.path.isdir(d):
        os.unlink(d)
    if not as_is and _comes_into_view(root, src, d):
        return _into_view(root, src, d)
    return shutil.copy2(os.fspath(src), d)


def copy_temp(root, src, dest, as_is=False) -> str:
    """copy() of a temp file. mkstemp makes those private (0600): the copy gets the mode a new file gets."""
    d = copy(root, src, dest, as_is)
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

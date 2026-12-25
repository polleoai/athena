"""One way to turn a title, page name or project name into a path.

Titles come from ingested pages (untrusted), the LLM and the user. Before this
module each writer built its own path: lint's orphan builder stripped "/" but
not "\\" or ":", so on Windows a raw titled "..\\..\\x" wrote outside wiki/;
"C:x" is drive-relative on Windows (os.path.join leaves the folder) and "x:y"
writes an alternate data stream.

    page_path(directory, name)          -> <directory>/<safe name>.md
    page_path(directory, name, ext="")  -> <directory>/<safe name>  (a folder)
    filename_stem(name)                 -> the safe name alone

The safe name is one path component for the platform. POSIX keeps Athena's
naming convention ("Web: Foo") and only "/" becomes "-". Windows maps ":" to
" —" (as wiki_page._safe_filename always has), "\\" and "/" to "-", drops the
other reserved characters, trailing dots and spaces, and prefixes device
names (CON, NUL, COM1...). A name that is empty or only dots afterwards, or a
path that would not sit directly in `directory`, raises UnsafeName: nothing is
written.

nt=None follows the running platform; nt=True / False uses Windows / POSIX
rules and path semantics (ntpath / posixpath), for tests and checks.
"""
from __future__ import annotations

import ntpath
import os
import posixpath
import re

_UNICODE_REPLACEMENT_CHAR = "�"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_WIN_RESERVED = re.compile(r'[<>"|?*]')
# Windows also reserves COM¹-³ and LPT¹-³ (superscript digits aren't [0-9]).
_WIN_DEVICE = re.compile(r"^(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]|CONIN\$|CONOUT\$)$", re.IGNORECASE)


class UnsafeName(ValueError):
    """The name can't be made a single path component inside the folder."""


def _is_nt(nt):
    return os.name == "nt" if nt is None else bool(nt)


def filename_stem(name, *, nt=None) -> str:
    """`name` as one safe path component (no extension). Raises UnsafeName."""
    if not isinstance(name, str):
        raise UnsafeName(f"not a name: {name!r}")
    s = _CONTROL.sub("", name.replace(_UNICODE_REPLACEMENT_CHAR, ""))
    if _is_nt(nt):
        s = s.replace(":", " —").replace("\\", "-").replace("/", "-")
        s = _WIN_RESERVED.sub("", s)
        s = s.rstrip(" .")
        if _WIN_DEVICE.match(s.split(".")[0].strip()):
            s = "_" + s
    else:
        s = s.replace("/", "-")
    if not s.strip() or not s.strip(". "):
        raise UnsafeName(f"name is empty or only dots: {name!r}")
    return s


def page_path(directory, name, ext=".md", *, nt=None) -> str:
    """<directory>/<filename_stem(name)><ext>, checked to sit directly in
    `directory`. Raises UnsafeName."""
    mod = (ntpath if nt else posixpath) if nt is not None else os.path
    stem = filename_stem(name, nt=nt)
    path = mod.join(directory, stem + ext)
    if mod.dirname(mod.normpath(path)) != mod.normpath(directory) or mod.isabs(stem) \
            or (mod is ntpath and ntpath.splitdrive(stem)[0]):
        raise UnsafeName(f"{name!r} would leave {directory}")
    return path

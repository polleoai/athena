"""`kb undo` -- restore the most recently trashed item.

Lifted verbatim from the `undo)` heredoc in bin/kb-legacy. The heredoc's
sys.argv[1] (vault path) becomes the `root` parameter; the trailing "$@" args
(it only inspects them for --yes/-y) become `argv`. The heredoc's top-level
sys.exit(N) calls become `return N`.
"""
from __future__ import annotations

from vault_env import code_path  # code comes from the code root; the vault root is data only
import os
import re
import sys
from typing import List


def _by_itself(root, after=""):
    """Says where the copies lie of what a check that ran by itself changed after the step `after`: undo doesn't mean them."""
    undone = os.path.join(root, ".kb-trash", ".undone")
    try:
        names = [n for n in os.listdir(undone) if re.fullmatch(r"\d{8}_\d{6}_\d{3}_before-lint(?:_\d+)?", n) and n[:19] > after[:19] and os.path.isdir(os.path.join(undone, n, "modified"))]
    except OSError:
        return
    if names:
        print("A check that ran by itself changed notes. `kb undo` doesn't take that back. The notes as they were before it:")
        for n in sorted(names)[-3:]:
            print(f"  .kb-trash/.undone/{n}/modified/")


def handle(argv: List[str], root: str) -> int:
    sys.path.insert(0, code_path("bin", "lib"))
    from snapshot import restore_last, list_trash, skip_last

    KB = root
    confirmed = "--yes" in argv or "-y" in argv
    skip = "--skip" in argv  # one step that can't be undone must not block the ones before it

    trash = list_trash(KB)
    if not trash:
        print("Nothing to undo. Trash is empty.")
        _by_itself(KB)
        return 0

    # The one restore_last will take: it passes over a batch whose manifest can't be read.
    readable = [t for t in trash if "error" not in t[1]]
    if not readable:
        print("Nothing to undo: no batch in the trash has a readable manifest.")
        return 1
    last_name, last_manifest = readable[-1]
    if last_name != trash[-1][0]:
        print(f"Passing over {trash[-1][0]}: its manifest can't be read.")
    print(f"Last operation: {last_manifest.get('description', last_manifest.get('operation','?'))}")
    print(f"  Time: {last_manifest.get('timestamp','?')}")
    print(f"  Files: {len(last_manifest.get('deleted', last_manifest.get('files',[]))) + len(last_manifest.get('modified',[]))}" +
          (f", and {len(last_manifest['created'])} it made" if last_manifest.get('created') else ""))
    _by_itself(KB, last_name)
    print()

    if "--show" in argv:  # what the chat says before it asks
        return 0

    import audit  # #180: a declined prompt is logged as deny
    reason = "--yes"
    if not confirmed:
        try:
            answer = input("Pass over it, and leave the vault as it is? (y/N) " if skip else "Restore? (y/N) ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
            print()
        if answer != "y":
            audit.record(KB, "kb undo", last_manifest.get("description", last_name), "deny",
                         "user-cancelled")
            print("Cancelled.")
            return 0
        reason = "user-confirmed"

    if skip:
        ok, msg = skip_last(KB, last_name, reason=reason)
        print(msg)
        return 0 if ok else 1
    ok, msg = restore_last(KB, reason=reason)
    print(msg)
    if not ok:  # refused or put back: the operation is not undone
        if len(readable) > 1:
            print("To undo the operation before it instead, pass over this one: kb undo --skip, then kb undo.")
        return 1
    print("Run 'kb lint' to verify.")
    return 0

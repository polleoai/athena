"""Every write to an existing raw is snapshotted to .kb-trash first (athena-17).

Raws are fixed at capture (Security Rule 5; the user's policy, 2026-11-29):
the captured body text never changes; the frontmatter and asset links may
change, and a fresh capture of the same source may replace the raw, but only
after the old bytes are in a .kb-trash batch, so `kb undo` brings them back.

Writers stage (path, new_text) pairs and call snapshot_then_write() once per
command run: one batch per run, as cmd_backfill_figures and
cmd_backfill_fulltext already do. Nothing is written if the snapshot fails.

The plugin's re-capture runs this module with --stdin:
  {"vault": "...", "writes": [{"path": "raw/...md", "text": "..."}],
   "operation": "recapture", "description": "..."}
and gets back {"status": "written"|"unchanged"|"failed", "batch": ..., "written": n}.
{"deletes": ["raw/...md"], ...} instead moves those raws to one .kb-trash batch.
"""
from __future__ import annotations

import safe_write  # Security Rule 2: nothing is written outside the vault
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from snapshot import snapshot_files  # noqa: E402


def _inside_raw(kb_root: str, path: str) -> str:
    """The real absolute path, if it is a file under <vault>/raw/; else ValueError."""
    from path_identity import relative_to
    root = os.path.realpath(os.path.join(kb_root, "raw"))
    rel = relative_to(path if os.path.isabs(path) else os.path.join(kb_root, path), root)
    if not rel:  # outside raw/, or raw/ itself
        raise ValueError(f"not a raw under {root}: {path}")
    return os.path.join(root, rel)  # spelled as the vault is: callers take relpath(kb_root)


def snapshot_then_write(kb_root, writes, operation, description="", reason=None):
    """Snapshot every existing target to one .kb-trash batch, then write each.

    writes: iterable of (path, new_text); path absolute or vault-relative, and
    inside <vault>/raw/. Pairs whose text is unchanged are dropped. Returns
    (batch_path or None, number written). Raises before writing anything if a
    path is outside raw/ or the snapshot fails.
    """
    kb_root = os.path.realpath(kb_root)  # one form for the raw check and snapshot's relpath
    staged = []
    for path, text in writes:
        real = _inside_raw(kb_root, path)
        try:
            with open(real, "r", encoding="utf-8", newline="") as fh:
                if fh.read() == text:
                    continue
        except FileNotFoundError:
            pass
        staged.append((real, text))
    if not staged:
        return None, 0
    existing = [p for p, _ in staged if os.path.exists(p)]
    batch = None
    if existing:
        batch = snapshot_files(kb_root, files_to_delete=[], files_to_modify=existing,
                               operation=operation, description=description, reason=reason)
    for real, text in staged:
        safe_write.replace_text(kb_root, real, text, encoding="utf-8", newline="")
    return batch, len(staged)


def trash_raws(kb_root, paths, operation, description="", reason=None):
    """Move raws to one .kb-trash batch (kb undo restores them). Returns (batch or None, n)."""
    kb_root = os.path.realpath(kb_root)
    real = [_inside_raw(kb_root, p) for p in paths]
    real = [p for p in real if os.path.exists(p)]
    if not real:
        return None, 0
    return snapshot_files(kb_root, files_to_delete=real, files_to_modify=[], operation=operation,
                          description=description, reason=reason), len(real)


def _main_stdin() -> int:
    try:
        req = json.loads(sys.stdin.read())
        vault = req["vault"]
        op, why, reason = req.get("operation") or "raw-write", req.get("description") or "", req.get("reason")
        if req.get("deletes"):
            batch, n = trash_raws(vault, req["deletes"], op, why, reason)
        else:
            writes = [(w["path"], w["text"]) for w in req["writes"]]
            batch, n = snapshot_then_write(vault, writes, op, why, reason)
        out = {"status": "written" if n else "unchanged", "written": n,
               "batch": os.path.relpath(batch, os.path.realpath(vault)) if batch else None}
    except Exception as exc:  # the plugin reads a status, never a traceback
        out = {"status": "failed", "written": 0, "batch": None, "error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(out))
    return 0 if out["status"] != "failed" else 1


if __name__ == "__main__":
    import restrict; restrict.guard_module("raw_guard", __file__)  # an untrusted-content vault (restrict.py)
    if "--stdin" in sys.argv:
        sys.exit(_main_stdin())
    print("Usage: raw_guard.py --stdin", file=sys.stderr)
    sys.exit(2)

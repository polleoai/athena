"""gate_reader.py: did this sha pass an athena release gate on the Pro? (athena-19, athena-21)

    python3 gate_reader.py gated <queue> <sha>

The deploy gate (scripts/lib/deploy-gate.sh) asks this before the launchd jobs
build or ingest anything that isn't main. Exit 0 (printing the row's job) only
for an athena release-gate row that is `done` and carries the gate runner's own
PASS line for this sha. A provider verify ran athena against a provider that
isn't shipped, so it doesn't count. 1 = not gated; 2 = the queue can't be read,
which the deploy gate treats as not gated (fail closed).

The queue is the Pro's booking table, a tab-separated file with a header row.
This file holds the queue's read primitives, so it ships with the gate and the
dev-side booking tool (pro_row.py) imports the same ones: every athena read of
the queue decides rows the same way.
"""
from __future__ import annotations

import re
import sys

STATUS_WORD_RE = re.compile(r"[A-Za-z]+")


def status_word(status: str) -> str:
    """The status's first word: its leading run of letters, lowercased.
    "running(step 2)" and "Running: x" are running; "done ...; left running"
    is done; a stray leading quote or bullet ('"running', '*running') is
    still running: a can't-tell status must read busy, never free. Every
    athena queue read decides on this one function."""
    m = STATUS_WORD_RE.search(status or "")
    return m.group(0).lower() if m else ""


def _cell(r, i) -> str:
    return r[i] if len(r) > i else ""


def _first_word(r, idx) -> str:
    return status_word(_cell(r, idx["status"]))


# A row athena can't read counts as BUSY, never free. Two halves, each
# catching a case the other misses: a stray tab changes the cell count, and a
# tab added plus a trailing cell lost keeps the count but shifts status onto
# another column's text. Every row in the file is checked, not only running ones.
LIFECYCLE = ("queued", "booked", "running", "done", "failed", "cancelled", "canceled",
             "dropped", "superseded")


def malformed(r, hdr, idx) -> str:
    """Why athena can't read row <r>, or "" when it can."""
    if len(r) != len(hdr):
        return f"{len(r)} cells, header has {len(hdr)}"
    word = _first_word(r, idx)
    if word not in LIFECYCLE:
        return f"status {_cell(r, idx['status'])[:40]!r} has no lifecycle word"
    return ""


def _load(path: str):
    # A plain tab split, never csv: csv's default quotechar lets one stray
    # `"` swallow every later row, which reads as "nothing running".
    lines = open(path, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    rows = [l.split("\t") for l in lines[1:] if l]
    return hdr, {h: i for i, h in enumerate(hdr)}, rows


def gated(path: str, sha: str) -> int:
    if not re.fullmatch(r"[0-9a-f]{8,40}", sha or ""):
        print(f"not a sha: {sha!r}")
        return 1
    short = sha[:8]
    try:
        hdr, idx, rows = _load(path)
    except (OSError, IndexError, UnicodeDecodeError) as e:
        print(f"queue unreadable: {path} ({type(e).__name__})")
        return 2
    want = f"GATE: PASS Release tests PASSED on athena {short} on the Pro"
    for r in rows:
        status = _cell(r, idx["status"]) if "status" in idx else ""
        if (_cell(r, idx.get("project", 1)) == "athena" and not r[0].startswith("athena-loop-")
                and not malformed(r, hdr, idx) and status_word(status) == "done"
                and not re.search(r"\bprovider\b", status) and want in _cell(r, 12)):
            print(r[0])
            return 0
    print(f"not gated: {short}")
    return 1


def main(argv: list[str]) -> int:
    if len(argv) != 4 or argv[1] != "gated":
        print("usage: gate_reader.py gated <queue> <sha>", file=sys.stderr)
        return 2
    return gated(argv[2], argv[3])


if __name__ == "__main__":
    sys.exit(main(sys.argv))

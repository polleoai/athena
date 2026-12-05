#!/usr/bin/env python3
"""ingest_wait.py: how long have captures waited while the deploy gate skipped ingest? (athena-19)

While an ungated branch is checked out, sync and auto-ingest skip kb:auto-ingest
(scripts/lib/deploy-gate.sh), so captures wait in the inbox. PGM 11-29: they
may wait, but not silently. This keeps <vault>/.athena/state/ingest-wait.json:

    {"skipping": true, "since": "<UTC ISO>", "at": "<UTC ISO>", "branch": "...",
     "sha": "<full>", "why": "...", "oldest_waiting": {"path": "...", "mtime": "..."} | null,
     "alert": "<line>" | "", "alerted": bool}
    {"skipping": false, "at": "<UTC ISO>", "alert": ""}      after an allowed run

Once a pause reaches ALERT_AFTER_S (2 h), "alert" holds one line naming the
branch, the sha and the oldest waiting capture, and that line is printed to
the run's log once per pause. PGM's backstop reads the file.

    ingest_wait.py skipped <vault> <branch> <sha> <why>
    ingest_wait.py ran <vault>

ATHENA_NOW (epoch seconds) overrides the clock (tests).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ALERT_AFTER_S = 7200
# What com.athena.autoingest watches for and kb add consumes: queued URLs and
# Web Clipper clippings. (raw/*/artifacts are written by captures that ingest
# themselves.)
CLIP_DIRS = ("inbox/clippings", "clippings")
URL_FILE = "inbox/url-new.txt"


def _now() -> float:
    v = os.environ.get("ATHENA_NOW")
    return float(v) if v else datetime.now(timezone.utc).timestamp()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(iso: str) -> float:
    return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def oldest_waiting(vault: Path):
    found = []
    for d in CLIP_DIRS:
        base = vault / d
        if not base.is_dir():
            continue
        for p in base.iterdir():          # top level only: .processed/ and other dot entries are done
            if p.name.startswith(".") or not p.is_file():
                continue
            found.append((p.stat().st_mtime, p))
    u = vault / URL_FILE
    try:
        if any(l.strip() and not l.lstrip().startswith("#") for l in u.read_text(encoding="utf-8").splitlines()):
            found.append((u.stat().st_mtime, u))
    except OSError:
        pass
    if not found:
        return None
    t, p = min(found)
    return {"path": p.relative_to(vault).as_posix(), "mtime": _iso(t)}


def _write(state: Path, data: dict) -> None:
    state.parent.mkdir(parents=True, exist_ok=True)
    tmp = state.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, state)


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] not in ("skipped", "ran") or (argv[1] == "skipped" and len(argv) != 6):
        print(__doc__.split("\n\n")[-2], file=sys.stderr)
        return 2
    vault = Path(argv[2])
    state = vault / ".athena" / "state" / "ingest-wait.json"
    now = _now()
    if argv[1] == "ran":
        _write(state, {"skipping": False, "at": _iso(now), "alert": ""})
        return 0
    branch, sha, why = argv[3:6]
    try:
        prior = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prior = {}
    since = prior.get("since") if prior.get("skipping") else None
    try:
        since_t = _epoch(since) if since else now
    except ValueError:
        since_t = now
    oldest = oldest_waiting(vault)
    waited = int(now - since_t)
    alert = ""
    if waited >= ALERT_AFTER_S:
        where = f"{oldest['path']} ({oldest['mtime']})" if oldest else "none"
        # The gate's reasons already start "HEAD <sha8> on <branch>"; say it once.
        reason = why if why.startswith("HEAD ") else f"HEAD {sha[:8]} on {branch}: {why}"
        alert = (f"ALERT athena ingest skipped for {waited // 3600}h{waited % 3600 // 60:02d}m: "
                 f"{reason}; oldest waiting capture: {where}")
        if not prior.get("alerted"):
            print(alert)
    _write(state, {"skipping": True, "since": _iso(since_t), "at": _iso(now), "branch": branch, "sha": sha,
                   "why": why, "oldest_waiting": oldest, "alert": alert, "alerted": bool(alert)})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

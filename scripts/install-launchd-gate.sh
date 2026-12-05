#!/usr/bin/env bash
# install-launchd-gate.sh [--check]: install the launchd entry and its gate
# outside the checkout, at ~/.athena/launchd/ (athena-21).
#
#   athena-launchd.sh  <- scripts/launchd-entry.sh   what both plists run
#   deploy-gate.sh     <- scripts/lib/deploy-gate.sh
#   gate_reader.py     <- scripts/lib/gate_reader.py
#   ingest_wait.py     <- scripts/lib/ingest_wait.py
#
# Only from main or a Pro-gated sha with no uncommitted code: the copy judges
# every later launchd run, so it may only come from code that passed. Who judges:
#   - a complete installed copy judges whether it may be replaced, never the
#     checkout's gate (which could be older or edited);
#   - with no copy yet, the checkout's gate judges AND HEAD must be on main: a
#     gated branch carrying an edited gate can't install itself as the judge;
#   - a partial copy is broken, not absent: stop (exit 2), change nothing.
# sync.sh runs this as a step on allowed runs, so the copy follows main (or a
# gated sha) within the hour.
#
# The copy changes as a whole: files are staged in a sibling directory and the
# directory is swapped in (a launchd run in that instant finds no entry and
# fails closed). One install at a time, under ~/.athena/launchd.lock; a lock
# older than 10 minutes is a crashed install and is taken over.
#
#   --check   verify the sources and the gate; install nothing (dry runs)
# Exit: 0 installed (or would install); 1 refused by the gate; 2 broken setup or busy.
set -uo pipefail

cd "$(dirname "$0")/.." || exit 2
DEST="$HOME/.athena/launchd"
LOCK="$DEST.lock"
FILES=("scripts/lib/deploy-gate.sh:deploy-gate.sh" "scripts/lib/gate_reader.py:gate_reader.py"
  "scripts/lib/ingest_wait.py:ingest_wait.py" "scripts/launchd-entry.sh:athena-launchd.sh")

for pair in "${FILES[@]}"; do
  [ -f "${pair%%:*}" ] || { echo "install-launchd-gate: missing ${pair%%:*}" >&2; exit 2; }
done

present=(); missing=()
for pair in "${FILES[@]}"; do
  if [ -f "$DEST/${pair#*:}" ]; then present+=("${pair#*:}"); else missing+=("${pair#*:}"); fi
done
if [ "${#present[@]}" -gt 0 ] && [ "${#missing[@]}" -gt 0 ]; then
  echo "install-launchd-gate: the installed copy at $DEST is incomplete (${missing[*]} missing);" \
    "remove it and install from main"
  exit 2
fi

first=0
if [ "${#missing[@]}" -eq 0 ]; then
  . "$DEST/deploy-gate.sh" || exit 2
else
  first=1
  . scripts/lib/deploy-gate.sh || exit 2
fi
if ! deploy_gate_check; then
  echo "install-launchd-gate: refused, $DEPLOY_GATE_WHY"
  exit 1
fi
head="$(git rev-parse --verify -q HEAD)" || exit 2
if [ "$first" = 1 ] && [ "$(git branch --show-current 2>/dev/null)" != main ]; then
  echo "install-launchd-gate: refused, no copy installed yet: the first install comes from main" \
    "(HEAD ${head:0:8} on $(git branch --show-current 2>/dev/null || echo 'detached HEAD'))"
  exit 1
fi
if [ "${1:-}" = --check ]; then
  echo "install-launchd-gate: would install HEAD ${head:0:8} to $DEST (check only)"
  exit 0
fi

mkdir -p "$(dirname "$DEST")" || exit 2
if [ -d "$LOCK" ] && [ -n "$(find "$LOCK" -maxdepth 0 -mmin +10 2>/dev/null)" ]; then
  echo "install-launchd-gate: taking over a lock older than 10 min ($LOCK)"
  rmdir "$LOCK" 2>/dev/null
fi
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "install-launchd-gate: another install holds $LOCK; not installed this time"
  exit 2
fi
stage=""; old=""
trap 'rm -rf "$stage" "$old"; rmdir "$LOCK" 2>/dev/null' EXIT
stage="$(mktemp -d "$DEST.new.XXXXXX")" || exit 2
for pair in "${FILES[@]}"; do
  cp "${pair%%:*}" "$stage/${pair#*:}" && chmod 0755 "$stage/${pair#*:}" || {
    echo "install-launchd-gate: could not stage ${pair%%:*}" >&2; exit 2; }
done
chmod 0755 "$stage"
aside=""
if [ -d "$DEST" ]; then
  aside="$DEST.old.$$"
  mv "$DEST" "$aside" || { echo "install-launchd-gate: could not move the old copy aside" >&2; exit 2; }
fi
# Something put a copy back meanwhile (a takeover of a stale lock): mv would
# nest the stage inside it. Stop; that copy stays, and so does ours aside.
if [ -e "$DEST" ] || ! mv "$stage" "$DEST"; then
  if [ -n "$aside" ] && [ ! -e "$DEST" ] && mv "$aside" "$DEST"; then
    echo "install-launchd-gate: could not swap in the new copy; the old one is back" >&2
  elif [ -n "$aside" ]; then
    echo "install-launchd-gate: could not swap in the new copy; the old one is kept at $aside" >&2
  fi
  exit 2
fi
old="$aside"   # only now may the trap remove the old copy
stage=""
echo "install-launchd-gate: installed HEAD ${head:0:8} to $DEST"

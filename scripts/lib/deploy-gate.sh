# deploy-gate.sh: may this checkout's code run on the real vault? (athena-19, athena-21)
#
# Sourced by everything that runs checkout code on the vault from launchd:
#   ~/.athena/launchd/athena-launchd.sh  the launchd entry, installed OUTSIDE the
#                          checkout with its own copy of this file (athena-21), so
#                          a branch's own gate, older or edited, is never the judge
#   scripts/sync.sh        (com.athena.sync, hourly)  build:all + kb:auto-ingest
#   scripts/auto-ingest.sh (com.athena.autoingest, on raw/ and inbox changes)
#   scripts/install-launchd-gate.sh  which installs that outside copy
# build:all copies the WORKING TREE's bin/lib and main.js into the vault's
# plugin, and kb:auto-ingest runs bin/kb on the vault, so a checkout used to
# be a deploy within the hour, gated or not: on 11-29 the 18:48 sync built
# a branch into the plugin 36 min before its Pro gate passed (ruling 11-29:
# build and ingest only from main or a gated sha).
#
#   deploy_gate_check   0 = deploy; 1 = don't, and DEPLOY_GATE_WHY says why
#   deploy_gate_ingest_note skipped|ran
#                       records an ingest skip or run in <root>/.athena/state/ingest-wait.json
#                       (root: DEPLOY_GATE_ROOT, else this checkout); after 2 h of
#                       skipping it prints one ALERT line (ingest_wait.py). Not in a dry run.
#
# Allowed: HEAD is main, or HEAD has an athena release-gate PASS row in the
# Pro queue named by ATHENA_PRO_QUEUE (gate_reader.py gated). With no queue
# named, only main deploys: there is no default path to guess (a public
# install has no Pro). In both cases the tracked code paths must match HEAD:
# uncommitted edits are not what was gated (or pushed). Untracked files are
# not checked (as in the Pro pin check). A queue that can't be read fails closed.

DEPLOY_GATE_PATHS=(bin src server tests scripts vendor assets manifest.json package.json package-lock.json
  pyproject.toml requirements-test.txt)
DEPLOY_GATE_WHY=""
DEPLOY_GATE_BRANCH=""
DEPLOY_GATE_SHA=""

deploy_gate_check() {
  local head short branch rc dirty q out
  DEPLOY_GATE_WHY=""; DEPLOY_GATE_BRANCH=""; DEPLOY_GATE_SHA=""
  head="$(git rev-parse --verify -q HEAD)" || { DEPLOY_GATE_WHY="HEAD unreadable"; return 1; }
  short="${head:0:8}"
  branch="$(git branch --show-current 2>/dev/null)"
  [ -n "$branch" ] || branch="detached HEAD"
  DEPLOY_GATE_BRANCH="$branch"; DEPLOY_GATE_SHA="$head"
  git diff --quiet HEAD -- "${DEPLOY_GATE_PATHS[@]}" 2>/dev/null; rc=$?
  if [ "$rc" = 1 ]; then
    dirty="$(git diff --name-only HEAD -- "${DEPLOY_GATE_PATHS[@]}" | head -3 | paste -sd ' ' -)"
    DEPLOY_GATE_WHY="HEAD $short on $branch has uncommitted code changes ($dirty)"
    return 1
  elif [ "$rc" != 0 ]; then
    DEPLOY_GATE_WHY="HEAD $short on $branch: git diff failed (rc=$rc)"
    return 1
  fi
  [ "$branch" = main ] && return 0
  q="${ATHENA_PRO_QUEUE:-}"
  if [ -z "$q" ]; then
    DEPLOY_GATE_WHY="HEAD $short on $branch not gated (no Pro queue set: only main deploys)"
    return 1
  fi
  out="$(python3 "$(dirname "${BASH_SOURCE[0]}")/gate_reader.py" gated "$q" "$head" 2>&1)"; rc=$?
  [ "$rc" = 0 ] && return 0
  DEPLOY_GATE_WHY="HEAD $short on $branch not gated"
  [ "$rc" = 2 ] && DEPLOY_GATE_WHY="$DEPLOY_GATE_WHY (${out%% (*})"
  [ "$rc" != 1 ] && [ "$rc" != 2 ] && DEPLOY_GATE_WHY="$DEPLOY_GATE_WHY (queue check failed rc=$rc)"
  return 1
}

deploy_gate_ingest_note() {
  local lib root rc
  [ "${ATHENA_SYNC_DRY:-}" = 1 ] && return 0
  lib="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  root="${DEPLOY_GATE_ROOT:-$(cd "$lib/../.." && pwd)}"
  if [ "$1" = ran ]; then python3 "$lib/ingest_wait.py" ran "$root"
  else python3 "$lib/ingest_wait.py" skipped "$root" "${DEPLOY_GATE_BRANCH:-unknown}" "${DEPLOY_GATE_SHA:-unknown}" "$DEPLOY_GATE_WHY"
  fi
  rc=$?
  [ "$rc" = 0 ] || echo "ingest-wait: could not record the ingest $1 (rc=$rc); the 2 h alert is blind this run"
  return 0
}

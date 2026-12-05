#!/usr/bin/env bash
# sync.sh — the hourly maintenance run (com.athena.sync -> `npm run sync`).
#
# Three INDEPENDENT goals. They used to be one `&&` chain:
#
#     (pull) && npm run build:all && npm run kb:auto-ingest
#
# which meant any earlier link failing silently cancelled the later ones. Both
# halves of that bit us for real:
#   * build:all's `git submodule update ... vendor/gryphon` failed on a relative
#     pathspec for 61 consecutive runs (fixed in 14f8dc6), so kb:auto-ingest
#     never ran.
#   * then on 2026-10-09 23:55 the pull aborted on an uncommitted local change
#     to package.json, so build:all never ran and the installed Gryphon plugin
#     stayed a release behind — even though the pathspec fix was already in.
#
# Nothing about rebuilding the plugin depends on the pull succeeding, and
# nothing about ingesting the inbox depends on either. So each step runs, each
# reports, and the exit status reflects the whole run.
#
# Deliberately NOT `|| true` on any step: a failure must still surface, or
# launchctl shows green over a stale checkout. A step that cannot run is a
# stall, not a pass.
set -uo pipefail

cd "$(dirname "$0")/.." || exit 2
. scripts/lib/tree-lock.sh || exit 2
. scripts/lib/deploy-gate.sh || exit 2

FAILED=()
SKIPPED=()

# Test hook: SYNC_FORCE_FAIL="<step> [step...]" makes those steps fail, so the
# independence and exit-status behaviour can be exercised for real rather than
# reasoned about. Takes a list so a LATER step can be shown to be reached
# without actually executing it — kb:auto-ingest makes LLM calls and writes to
# the vault, and triggering that to satisfy a test is not a trade worth making.
# Reaching the simulated branch is itself the proof that control flow got there.
# Unset in normal operation.
_forced() {
  case " ${SYNC_FORCE_FAIL:-} " in (*" $1 "*) return 0 ;; esac
  return 1
}

# ATHENA_SYNC_DRY=1 (athena-21): a dry run, used on the public export tree to
# prove its sync works where it ships. Every step checks that the files it
# would run exist (a missing one fails the step) and prints the command
# instead of running it. Three steps run in check mode instead: launchd-gate
# (--check), launchd-plists (read-only anyway) and ingest (auto-ingest.sh is
# itself dry). Nothing pulls, builds,
# installs or ingests, and the ingest wait isn't recorded.
DRY=""; [ "${ATHENA_SYNC_DRY:-}" = 1 ] && DRY=1
dry_step() {  # dry_step <cmd...>: 0 when every repo file it names, and its npm script, exists
  local a ok=0
  for a in "$@"; do
    case "$a" in (scripts/*|bin/*) [ -e "$a" ] || { echo "   (dry run: $a is missing)"; ok=1; } ;; esac
  done
  if [ "${1:-} ${2:-}" = "npm run" ] && ! grep -Eq "\"${3:-}\"[[:space:]]*:" package.json 2>/dev/null; then
    echo "   (dry run: package.json has no \"${3:-}\" script)"; ok=1
  fi
  echo "   (dry run: would run $*)"
  return "$ok"
}

step() {
  local name="$1"; shift
  echo "── sync: $name ─────────────────────────────────"
  if _forced "$name"; then
    echo "   (SYNC_FORCE_FAIL=$name — simulating failure)"
    FAILED+=("$name")
    return
  fi
  if [ "$DRY" = 1 ] && [ "$name" != ingest ] && [ "$name" != launchd-gate ] && [ "$name" != launchd-plists ]; then
    set -- dry_step "$@"
  fi
  if "$@"; then
    echo "   ✓ $name"
  else
    echo "   ✗ $name (exit $?) — continuing; later steps do not depend on it"
    FAILED+=("$name")
  fi
}

# The launchd entry's outside copy (athena-21). Exit 1 is the installer's own
# gate refusing (no copy yet and HEAD isn't main, or the installed copy's gate
# disagrees): a decision, said in the line above, and the copy stays as it was.
# launchd-plists fails if the jobs don't use the copy. 2 (broken, busy) fails.
install_launchd_gate() {
  local rc
  if [ "$DRY" = 1 ]; then bash scripts/install-launchd-gate.sh --check; else bash scripts/install-launchd-gate.sh; fi
  rc=$?
  if [ "$rc" = 1 ]; then echo "   (launchd gate copy not replaced: refused above)"; return 0; fi
  return "$rc"
}

pull_if_on_main() {
  local branch
  branch="$(git branch --show-current)"
  if [ "$branch" != "main" ]; then
    echo "   on '$branch', not main — skipping pull by design"
    return 0
  fi
  git pull --ff-only origin main
}

# pull and build rewrite the working tree, so they run only while this run
# holds the tree lock (scripts/lib/tree-lock.sh). A Pro gate holds it from
# its pin check through `git bundle`; if it does, they are SKIPPED this hour,
# said so and by whom, not failed: the next hourly run does them. 11-21: a
# build at 18:05:11Z made the 18:05:34Z gate refuse on vendor/gryphon.
# ingest writes the vault only, so it runs either way.
# Can arcus capture right now? (PGM 2026-11-22, after two months of silent
# browser failures.) Writes .athena/state/arcus-health.json for PGM's backstop;
# a failure fails this step only. Same interpreter the plugin picks first.
athena_python() {
  if [ -n "${ATHENA_PYTHON:-}" ]; then echo "$ATHENA_PYTHON"
  elif [ -x "$HOME/.athena/venv/bin/python" ]; then echo "$HOME/.athena/venv/bin/python"
  else echo python3; fi
}
step arcus-health "$(athena_python)" scripts/arcus-health.py

# The loaded launchd jobs must run the gate entry outside the checkout
# (athena-21). A plist from before it still runs `npm run sync` in the checkout,
# where an older branch's own sync.sh decides: protection that merging can't
# install. Fail this step, naming the fix, until scripts/install-sync-launchd.sh
# is re-run. Read-only; no installed jobs = nothing to check.
check_launchd_plists() {
  local la="$HOME/Library/LaunchAgents" f n=0 bad=0
  for f in "$la/com.athena.sync.plist" "$la/com.athena.autoingest.plist"; do
    [ -f "$f" ] || continue
    n=$((n + 1))
    if ! grep -q "/\.athena/launchd/athena-launchd\.sh</string>" "$f"; then
      echo "   launchd-plists: ${f##*/} does not run ~/.athena/launchd/athena-launchd.sh:" \
        "reinstall with scripts/install-sync-launchd.sh"
      bad=1
    fi
  done
  [ "$n" = 0 ] && echo "   launchd-plists: no Athena launchd jobs installed"
  return "$bad"
}
step launchd-plists check_launchd_plists

# build and ingest run this checkout's code on the real vault, so only from
# main or a Pro-gated sha with no uncommitted code changes (athena-19,
# scripts/lib/deploy-gate.sh). Otherwise one line, both skipped, the deployed
# plugin left as it is, exit 0. Decided once, before the pull: the pull runs
# only on main, and main is allowed whatever it pulls.
DEPLOY=1
if ! deploy_gate_check; then
  DEPLOY=0
  echo "sync: skipped build and ingest, $DEPLOY_GATE_WHY"
  deploy_gate_ingest_note skipped
fi

if tree_lock_acquire sync 0; then
  step pull    pull_if_on_main
  if [ "$DEPLOY" = 1 ]; then
    step build   npm run build:all
  else SKIPPED+=(build); fi
  # The launchd entry's outside copy follows allowed code only (athena-21).
  if [ "$DEPLOY" = 1 ]; then
    step launchd-gate install_launchd_gate
  else SKIPPED+=(launchd-gate); fi
  tree_lock_release
else
  echo "── sync: skipped pull + build: the working tree is held ($(tree_lock_holder)) ──"
  SKIPPED+=(pull build launchd-gate)
fi
if [ "$DEPLOY" = 1 ]; then
  step ingest  npm run kb:auto-ingest
else SKIPPED+=(ingest); fi

echo "════════════════════════════════════════════════"
if [ ${#FAILED[@]} -eq 0 ]; then
  echo "sync: all steps ok${SKIPPED[0]:+ (skipped: ${SKIPPED[*]})}"
  exit 0
fi
echo "sync: FAILED steps: ${FAILED[*]}"
echo "  (the other steps still ran — this exit code is what launchctl reports)"
exit 1

#!/usr/bin/env bash
# athena-launchd.sh <sync|autoingest> <vault>: what com.athena.sync and
# com.athena.autoingest run (athena-21).
#
# This file is installed OUTSIDE the checkout, as ~/.athena/launchd/athena-launchd.sh,
# next to its own copies of deploy-gate.sh, gate_reader.py and ingest_wait.py,
# by scripts/install-launchd-gate.sh. That installer refuses unless HEAD is main or
# a Pro-gated sha (and sync.sh runs it only on allowed runs). The gate decides
# here, before any checkout code runs. So a branch's own sync.sh, auto-ingest.sh
# or deploy-gate.sh cannot let ungated code build or ingest on the vault, whether
# it is older (cut before athena-19), edited, or missing.
#
# Allowed: hand over to `npm run sync` / `npm run kb:auto-ingest`. Those gate
# again, from the checkout. Otherwise print one line, record the ingest wait
# (the 2 h alert), and exit 0: a skip by design, not a failure. No checkout code
# runs on a skip, the arcus health probe included.
#
# ATHENA_PRO_QUEUE comes from the plist (install-sync-launchd.sh). Empty means
# no Pro, so only main. ATHENA_SYNC_DRY=1 is passed through: a dry run.
set -uo pipefail

mode="${1:-}"; vault="${2:-}"
case "$mode" in
  (sync) script=sync ;;
  (autoingest) script=kb:auto-ingest ;;
  (*) echo "launchd: usage: athena-launchd.sh sync|autoingest <vault>" >&2; exit 2 ;;
esac
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 2
if [ -z "$vault" ] || ! cd "$vault"; then
  echo "launchd $mode: no vault at '$vault'" >&2
  exit 2
fi
[ -n "${ATHENA_PRO_QUEUE:-}" ] || unset ATHENA_PRO_QUEUE
. "$here/deploy-gate.sh" || { echo "launchd $mode: no gate at $here" >&2; exit 2; }
DEPLOY_GATE_ROOT="$PWD"

if ! deploy_gate_check; then
  echo "launchd $mode: skipped, $DEPLOY_GATE_WHY"
  deploy_gate_ingest_note skipped
  exit 0
fi
echo "launchd $mode: allowed, HEAD ${DEPLOY_GATE_SHA:0:8} on $DEPLOY_GATE_BRANCH"
exec npm run "$script"

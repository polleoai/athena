#!/usr/bin/env bash
# auto-ingest.sh: `npm run kb:auto-ingest`, the entry of com.athena.autoingest
# (on raw/ and inbox changes) and sync.sh's ingest step. It runs this
# checkout's bin/kb on the real vault, so it runs only from main or a
# Pro-gated sha (athena-19, scripts/lib/deploy-gate.sh); otherwise one line
# and exit 0, and the inbox waits for the next allowed run.
cd "$(dirname "$0")/.." || exit 2
. scripts/lib/deploy-gate.sh || exit 2
if ! deploy_gate_check; then
  echo "auto-ingest: skipped, $DEPLOY_GATE_WHY"
  deploy_gate_ingest_note skipped
  exit 0
fi
deploy_gate_ingest_note ran
# ATHENA_SYNC_DRY=1 (athena-21): check what would run, run nothing.
if [ "${ATHENA_SYNC_DRY:-}" = 1 ]; then
  [ -x bin/kb ] && [ -f scripts/bulk-llm-regen-summaries.py ] || {
    echo "auto-ingest: dry run, bin/kb or scripts/bulk-llm-regen-summaries.py is missing"; exit 1; }
  echo "auto-ingest: dry run, would run bin/kb add and scripts/bulk-llm-regen-summaries.py"
  exit 0
fi
# Re-summarize only the pages this run's `kb add` created, not every page
# anything modified lately (12-03: a lint pass's 367 pages were re-summarized).
# Python as the plugin picks it (#188); bin/kb's own guard does the same.
. scripts/lib/athena-python.sh || exit 2
since="$(date +%s)"
bin/kb add 2>&1 | tail -50 && "$(athena_python)" scripts/bulk-llm-regen-summaries.py --only-created-since "$since" 2>&1 | tail -20

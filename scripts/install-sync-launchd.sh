#!/usr/bin/env bash
# install-sync-launchd.sh — install both Athena launchd jobs (set ATHENA_PRO_QUEUE
# first if a Pro queue may let gated non-main shas deploy):
#   1. com.athena.sync       — hourly git pull + build + ingest backstop
#   2. com.athena.autoingest — filesystem-watch capture → wiki synth (~1-2s)
#
# Copies the version-controlled plists from scripts/ to ~/Library/LaunchAgents/
# and loads them. Idempotent: existing loads are replaced cleanly.
#
# Uninstall:
#   launchctl unload ~/Library/LaunchAgents/com.athena.sync.plist
#   launchctl unload ~/Library/LaunchAgents/com.athena.autoingest.plist
#   rm ~/Library/LaunchAgents/com.athena.{sync,autoingest}.plist
#   rm -r ~/.athena/launchd

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VAULT="$(cd "$SCRIPT_DIR/.." && pwd)"
LAUNCHAGENTS="$HOME/Library/LaunchAgents"

# The plists in scripts/ are templates: __ATHENA_VAULT__ is this vault,
# __HOME__ is $HOME and __PRO_QUEUE__ is $ATHENA_PRO_QUEUE (the Pro queue whose
# release-gate rows let a non-main sha deploy; unset or empty: only main),
# filled in here, so no one user's paths ship (2026-11-23, athena-21).
_sed_escape() {  # a value for the right-hand side of s|..|..|, XML-escaped first
  printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' -e 's/[&|\\]/\\&/g'
}
render_plist() {  # render_plist <src> <dst>
  local v h q
  v="$(_sed_escape "$VAULT")"; h="$(_sed_escape "$HOME")"; q="$(_sed_escape "${ATHENA_PRO_QUEUE:-}")"
  sed -e "s|__ATHENA_VAULT__|$v|g" -e "s|__HOME__|$h|g" -e "s|__PRO_QUEUE__|$q|g" "$1" > "$2"
}

# --render-only <dir>: write the filled-in plists there and stop (tests).
if [ "${1:-}" = "--render-only" ]; then
  mkdir -p "$2"
  for label in com.athena.sync com.athena.autoingest; do
    render_plist "$SCRIPT_DIR/$label.plist" "$2/$label.plist"
  done
  exit 0
fi
mkdir -p "$LAUNCHAGENTS"

# Both jobs run ~/.athena/launchd/athena-launchd.sh (athena-21): install it first,
# from this checkout only if it is main or a Pro-gated sha. Refused = load nothing.
if ! bash "$SCRIPT_DIR/install-launchd-gate.sh"; then
  echo "[install] the launchd gate entry was not installed; no job loaded" >&2
  exit 1
fi

# Load by label and believe only what launchd says it runs (athena-28). 12-02:
# `launchctl list | grep -q` under pipefail read a loaded job as absent (grep -q
# exits early, list dies of SIGPIPE: 141), so it wasn't unloaded, and
# `launchctl load` of the new plist printed "Load failed: 5" but exited 0: the
# old com.athena.sync kept running under a "✓ loaded". Now: `launchctl print`
# (no pipe) says whether it's loaded, bootout/bootstrap's exit codes count, and
# the loaded arguments must equal the plist's, or the install fails.
DOMAIN="gui/$(id -u)"

plist_args() {  # the plist's ProgramArguments, one per line
  local i=0 v
  while v="$(plutil -extract "ProgramArguments.$i" raw -o - "$1" 2>/dev/null)"; do
    printf '%s\n' "$v"; i=$((i + 1))
  done
}

loaded_args() {  # what launchd runs for <label>, one per line; rc 1 if not loaded
  local out
  out="$(launchctl print "$DOMAIN/$1" 2>/dev/null)" || return 1
  printf '%s\n' "$out" | awk '
    f == 1 && /^[[:space:]]*}/ { f = 2 }
    f == 1 { sub(/^[[:space:]]+/, ""); print }
    f == 0 && /^[[:space:]]*arguments = \{/ { f = 1 }'
}

install_plist() {
  local label="$1" i want got
  local src="$SCRIPT_DIR/$label.plist"
  local dst="$LAUNCHAGENTS/$label.plist"

  if [ ! -f "$src" ]; then
    echo "[install] ✗ $label: source plist not found at $src" >&2
    return 1
  fi
  render_plist "$src" "$dst.new.$$" && mv -f "$dst.new.$$" "$dst" || {
    rm -f "$dst.new.$$"; echo "[install] ✗ $label: could not write $dst"; return 1; }

  # An old copy may be in the user domain too (a legacy `launchctl load` from a
  # non-GUI session): it would keep running beside the new one, unchecked.
  local d
  for d in "user/$(id -u)" "$DOMAIN"; do
    launchctl print "$d/$label" >/dev/null 2>&1 || continue
    echo "[install] unloading the loaded $label from $d"
    if ! launchctl bootout "$d/$label"; then
      echo "[install] ✗ $label: launchctl bootout from $d failed; the old job may still run"
      return 1
    fi
    # bootout returns before launchd lets go of the label
    for i in 1 2 3 4 5 6 7 8 9 10; do
      launchctl print "$d/$label" >/dev/null 2>&1 || break
      sleep 1
    done
  done
  if ! launchctl bootstrap "$DOMAIN" "$dst"; then
    echo "[install] ✗ $label: launchctl bootstrap failed"
    return 1
  fi
  want="$(plist_args "$dst")"
  if ! got="$(loaded_args "$label")"; then
    echo "[install] ✗ $label: not loaded after bootstrap"
    return 1
  fi
  if [ -z "$want" ] || [ "$got" != "$want" ]; then
    echo "[install] ✗ $label: launchd runs $(printf '%s' "$got" | tr '\n' ' '), not $(printf '%s' "$want" | tr '\n' ' ')"
    return 1
  fi
  echo "[install] ✓ $label: launchd runs $(printf '%s' "$got" | tr '\n' ' ')"
}

failed=0
install_plist com.athena.sync || failed=1
install_plist com.athena.autoingest || failed=1
if [ "$failed" != 0 ]; then
  echo "[install] ✗ not every job runs its new plist (see above)" >&2
  exit 1
fi

echo
echo "[install] both jobs loaded and checked:"
echo "  com.athena.sync       hourly  → /tmp/athena-sync.log"
echo "  com.athena.autoingest on-change → /tmp/athena-autoingest.log"
echo
echo "[install] inspect with:  launchctl print gui/$(id -u)/com.athena.sync"

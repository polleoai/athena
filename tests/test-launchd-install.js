/**
 * test-launchd-install.js: athena-28. scripts/install-sync-launchd.sh must
 * leave launchd RUNNING the plists it wrote, or fail saying which job isn't.
 *
 * 12-02, installing athena-21 on the Max: com.athena.sync was loaded with the
 * old `cd vault && npm run sync`. The installer's
 *     if launchctl list | grep -q "$label"; then launchctl unload ...
 * ran under `set -o pipefail`: grep -q exits at its first match, launchctl
 * list (hundreds of lines) is killed by SIGPIPE, the pipeline is 141, so
 * "not loaded" and no unload. Then `launchctl load` of the new plist said
 * "Load failed: 5: Input/output error" and exited 0, and the installer printed
 * "✓ com.athena.sync loaded" while launchd kept running the old job.
 *
 * The launchctl stub keeps real state per label and behaves as macOS did:
 * `list` prints hundreds of lines (the label near the top), `load` of a loaded
 * label prints that error and exits 0, `bootstrap` of a loaded label exits 5,
 * `print` shows the loaded arguments. Shared world: tests/launchd-world.js.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { world } = require("./launchd-world");

const OLD = (v) => ["/bin/zsh", "-c", `cd ${v} && /opt/homebrew/bin/npm run sync`];

function launchd(w, { failBootstrap = "", loadsInstead = "" } = {}) {
  const state = path.join(path.dirname(w.home), "launchd-state");   // <state>/<domain>/<label>
  for (const d of ["gui", "user"]) fs.mkdirSync(path.join(state, d), { recursive: true });
  // args of a plist, one per line (plutil is macOS's; the suite runs on the Pro, a Mac)
  fs.writeFileSync(path.join(w.stubs, "launchctl"), `#!/bin/bash
S="${state}"
dom() { case "$1" in (user/*) echo "$S/user" ;; (*) echo "$S/gui" ;; esac; }   # list/load/unload: gui
args_of() { i=0; while v=$(/usr/bin/plutil -extract ProgramArguments.$i raw -o - "$1" 2>/dev/null); do echo "$v"; i=$((i+1)); done; }
label_of() { /usr/bin/plutil -extract Label raw -o - "$1"; }
case "$1" in
  list)
    echo "PID	Status	Label"
    for f in "$S"/gui/*; do [ -f "$f" ] && echo "-	0	$(basename "$f")"; done
    for i in $(seq 1 3000); do echo "-	0	com.apple.filler.$i"; done ;;
  print)
    l="\${2##*/}"; D="$(dom "$2")"; [ -f "$D/$l" ] || { echo "Could not find service \\"$l\\"" >&2; exit 113; }
    echo "$2 = {"; echo "	arguments = {"; sed 's/^/		/' "$D/$l"; echo "	}"; echo "	state = not running"; echo "}" ;;
  unload) l="$(label_of "$2")"; rm -f "$S/gui/$l" ;;
  load)
    l="$(label_of "$2")"
    if [ -f "$S/gui/$l" ]; then echo "Load failed: 5: Input/output error" >&2; exit 0; fi
    args_of "$2" > "$S/gui/$l" ;;
  bootout) l="\${2##*/}"; D="$(dom "$2")"; [ -f "$D/$l" ] || { echo "Boot-out failed: 3: No such process" >&2; exit 3; }; rm -f "$D/$l" ;;
  bootstrap)
    l="$(label_of "$3")"
    [ "$l" = "${failBootstrap}" ] && { echo "Bootstrap failed: 5: Input/output error" >&2; exit 5; }
    D="$(dom "$2/")"
    [ -f "$D/$l" ] && { echo "Bootstrap failed: 5: Input/output error" >&2; exit 5; }
    if [ "$l" = "${loadsInstead}" ]; then printf '/bin/zsh\\n-c\\nsomething else\\n' > "$D/$l"; else args_of "$3" > "$D/$l"; fi ;;
  *) echo "launchctl stub: $*" >&2; exit 64 ;;
esac
`, { mode: 0o755 });
  const loaded = (label, domain = "gui") => {
    const f = path.join(state, domain, label);
    return fs.existsSync(f) ? fs.readFileSync(f, "utf8").trim().split("\n") : null;
  };
  const preload = (label, args, domain = "gui") =>
    fs.writeFileSync(path.join(state, domain, label), args.join("\n") + "\n");
  return { loaded, preload };
}

const install = (w) => w.sh(["/bin/bash", path.join(w.v, "scripts/install-sync-launchd.sh")]);
const entry = (w) => path.join(w.home, ".athena", "launchd", "athena-launchd.sh");

test("jobs loaded with the old plists end up running the new ones (12-02: the old sync job stayed)", () => {
  const w = world();
  const l = launchd(w);
  l.preload("com.athena.sync", OLD(w.v));
  l.preload("com.athena.autoingest", OLD(w.v));
  const r = install(w);
  assert.equal(r.status, 0, r.out);
  assert.deepEqual(l.loaded("com.athena.sync"), ["/bin/bash", entry(w), "sync", w.v], r.out);
  assert.deepEqual(l.loaded("com.athena.autoingest"), ["/bin/bash", entry(w), "autoingest", w.v], r.out);
  assert.doesNotMatch(r.out, /Load failed/);
});

test("nothing loaded yet: both jobs are bootstrapped and checked", () => {
  const w = world();
  const l = launchd(w);
  const r = install(w);
  assert.equal(r.status, 0, r.out);
  assert.deepEqual(l.loaded("com.athena.sync"), ["/bin/bash", entry(w), "sync", w.v]);
  assert.deepEqual(l.loaded("com.athena.autoingest"), ["/bin/bash", entry(w), "autoingest", w.v]);
  assert.match(r.out, /com\.athena\.sync: launchd runs .*athena-launchd\.sh sync/);
});

test("a failed bootstrap fails the install, naming the job; no ✓ for it", () => {
  const w = world();
  const l = launchd(w, { failBootstrap: "com.athena.sync" });
  const r = install(w);
  assert.notEqual(r.status, 0, r.out);
  assert.match(r.out, /✗ com\.athena\.sync/);
  assert.doesNotMatch(r.out, /✓ com\.athena\.sync/);
  assert.equal(l.loaded("com.athena.sync"), null);
});

test("launchd running other arguments than the plist fails the install", () => {
  const w = world();
  launchd(w, { loadsInstead: "com.athena.autoingest" });
  const r = install(w);
  assert.notEqual(r.status, 0, r.out);
  assert.match(r.out, /✗ com\.athena\.autoingest: launchd runs .*something else.*, not .*athena-launchd\.sh autoingest/);
});

test("an old copy in the user/<uid> domain is booted out too, so it can't keep running unseen", () => {
  const w = world();
  const l = launchd(w);
  l.preload("com.athena.sync", OLD(w.v), "user");
  const r = install(w);
  assert.equal(r.status, 0, r.out);
  assert.equal(l.loaded("com.athena.sync", "user"), null, r.out);
  assert.deepEqual(l.loaded("com.athena.sync"), ["/bin/bash", entry(w), "sync", w.v]);
  assert.match(r.out, /unloading .*com\.athena\.sync from user\//);
});

"use strict";

/**
 * argus.config.js — Athena's wiring for the Argus test harness (v1.2.0).
 *
 *   driver   — playwright   (Athena = Obsidian = Electron = CDP)
 *   launcher — obsidian
 *   fixture  — multi-plugin (athena + vendored gryphon) per AF1, seeded inbox
 *   build    — OR-1: declarative build + artifact preflight
 *   resources— OR-4: repo trees exported to specs as env vars (no path math)
 *   targets  — linux-vm + windows-vm; ALL-SSH, default AND net (Argus 1.1): each
 *              `provision` block boots the UTM VM + carries the run over SSH, so
 *              no HTTP server and no macOS firewall step. Idempotent: deps install
 *              into a per-runId workspace argus `rm -rf`s on teardown; the opt-in
 *              RUN_NET_TESTS arcus venv is provisioned via `provision.setup` and
 *              removed via `provision.teardownCmd` (issue #1) — see the targets note.
 *
 * Host smoke:  npm run test:host        (Playwright direct; per-test fixture)
 * VM run:      cd scripts/vm-tests && npx --no argus vm-run [--targets linux-vm]
 *              → build → bundle → boot VM (utmctl) → scp+run over SSH → collect
 *              argus-result.json → matrix → cleanup (workspace + procs). (Add
 *              --no-provision to skip boot+ssh and print the paste line instead.)
 *
 * Bundle layout is FLAT: argus.config.js sits at the bundle root, which is the
 * `baseDir` the shipped runner resolves (where it writes argus-result.json and
 * runs Playwright from). `resources` dests are bundle-root-relative and match
 * the host-fallback repo paths the specs use when no bundle/env is present.
 */

const path = require("path");

// The user's rule (2026-11-16): Athena's VM/GUI runs happen on the Pro, never
// a machine in max_hosts, so `npx --no argus vm-run` is refused there too, not only via npm.
// Inside a VM the flat bundle has no scripts/lib/, and a VM isn't the Max.
const _proOnly = path.join(__dirname, "..", "lib", "pro-only.js");
if (require("fs").existsSync(_proOnly)) require(_proOnly).refuseOnMax("vm-tests argus");

// Athena vault root: scripts/vm-tests → scripts → <root>.
const ATHENA_ROOT = path.resolve(__dirname, "..", "..");
// The argus harness repo — bundled to <bundle-root>/argus so the VM resolves
// @shared/argus offline (package.vm.json → file:argus) and runs the shipped
// runner as `node argus/src/host/vm-run-side.js`. The default is the Max's
// layout; a Pro run (pro-matrix-payload.sh) sets ARGUS_REPO to the pinned
// argus checkout, because there the default points at a folder that doesn't
// exist (run -2, 11-21: ENOENT ~/pro-runs/Projects/argus).
const ARGUS_REPO = process.env.ARGUS_REPO
  ? path.resolve(process.env.ARGUS_REPO)
  : path.resolve(ATHENA_ROOT, "..", "..", "Projects", "argus");

// Built-plugin + resource source dirs on the HOST (built by `npm run
// build:all` into .obsidian/plugins/<id>/). In the VM the shipped runner
// (OR-4) overrides these via the `resources` env vars below.
const HOST_ATHENA_PLUGIN = path.join(ATHENA_ROOT, ".obsidian", "plugins", "athena");
const HOST_GRYPHON_PLUGIN = path.join(ATHENA_ROOT, ".obsidian", "plugins", "gryphon");
const GRYPHON_PROVIDER_RUNTIME = path.join(ATHENA_ROOT, "vendor", "gryphon", "packages", "provider-runtime");

// Real-network ingest matrix (05-kb-add-url-matrix): gated by RUN_NET_TESTS=1,
// exactly like host mode (`RUN_NET_TESTS=1 npm run test:host`). When enabled, the
// guest's bootstrap (a single shell, so exported vars persist to the test run)
// PROVISIONS its own Python ≥ 3.11 — arcus's floor — with `uv`, installs the real
// extractor stack into a dedicated venv, and exports ATHENA_PYTHON so kb runs
// under it (pythonCmd / the spec PY const honor that var). This makes the net
// matrix self-bootstrapping: no manual per-guest Python upgrade, on any distro
// whose stock python3 is too old (e.g. Debian 11 = 3.9). RUN_NET_TESTS is also
// propagated into the run so the gated specs activate. OFF by default → normal
// VM runs are byte-unchanged.
//   Run:  RUN_NET_TESTS=1 npm run test:vm:net -- --targets linux-vm,windows-vm
const RUN_NET = !!process.env.RUN_NET_TESTS;
// athena's runtime deps for ingest: arcus (extraction) + yt-dlp (video) PLUS
// athena's own pipeline deps — pydantic (the schema-validated raw/wiki writers)
// and sqlite-vec (search index). An isolated venv has none of these unless we
// install them, so the in-process write pipeline would fail with no raw/wiki.
const ARCUS_DEP =
  'pydantic sqlite-vec "arcus-provider-runtime[html,pdf,office]>=0.13.3" playwright==1.60.0 yt-dlp';
// POSIX: install uv → make a 3.12 venv → install arcus into it → Chromium → export.
const NET_SETUP_POSIX =
  "curl -LsSf https://astral.sh/uv/install.sh | sh " +
  '&& export PATH="$HOME/.local/bin:$PATH" ' +
  '&& uv venv --clear --python 3.12 "$HOME/athena-venv" ' +
  '&& export ATHENA_PYTHON="$HOME/athena-venv/bin/python" ' +
  `&& uv pip install --python "$ATHENA_PYTHON" ${ARCUS_DEP} ` +
  '&& "$ATHENA_PYTHON" -m playwright install chromium';
// Windows (PowerShell, one session → $env: persists to the run).
//   $ErrorActionPreference='Continue': uv/yt-dlp/playwright write progress to
//   STDERR, and Windows PowerShell promotes any native-command stderr write to a
//   NativeCommandError that ABORTS the script under the default 'Stop' — so a
//   *successful* `uv venv` (logs "Using CPython …" to stderr) would otherwise kill
//   provisioning right after venv creation, before the pip install + Chromium +
//   the ATHENA_PYTHON export. POSIX `sh` only cares about exit codes, so
//   NET_SETUP_POSIX never hit this. --clear: recreate the venv unconditionally so
//   uv never emits the interactive "already exists [y/n]" prompt (would hang the
//   unattended bootstrap on a guest with a stale athena-venv from a prior run).
const NET_SETUP_WIN =
  "$ErrorActionPreference='Continue'; " +
  "irm https://astral.sh/uv/install.ps1 | iex; " +
  '$env:PATH = "$env:USERPROFILE\\.local\\bin;$env:PATH"; ' +
  // Profile-independent venv path: the guest's profile dir (C:\Users\Tony) does
  // NOT match the SSH login name (debian), and provision.env values are literal
  // (can't expand $env:USERPROFILE) — so a fixed C:\Users\Public path is the only
  // location both `setup` and the env-pinned ATHENA_PYTHON can agree on.
  'uv venv --clear --python 3.12 "C:\\Users\\Public\\athena-venv"; ' +
  '$env:ATHENA_PYTHON = "C:\\Users\\Public\\athena-venv\\Scripts\\python.exe"; ' +
  `uv pip install --python $env:ATHENA_PYTHON ${ARCUS_DEP}; ` +
  "& $env:ATHENA_PYTHON -m playwright install chromium";
// NET_SETUP_WIN is PowerShell, but argus runs a Windows `provision.setup` via
// `cmd /c`. Argus 1.2's `setupShell: "powershell"` does the UTF-16LE base64 +
// `powershell -EncodedCommand` host-side, so we just pass NET_SETUP_WIN raw and
// set setupShell on the target — no consumer-side encoding (issue #1 / SX14).
// Run-scoped teardown (Argus 1.1 provision.teardownCmd). Removes ONLY what the
// net setup created — the venv + uv binary/data — and deliberately spares the
// shared caches (npm, ms-playwright) so repeat runs stay fast. teardownCmd runs
// as a direct SSH command, so it is interpreted by the guest's login shell:
// /bin/sh on Linux, PowerShell on the Windows guest (NOT cmd) — hence the two
// dialects below.
const NET_TEARDOWN_POSIX =
  "rm -rf ~/athena-venv ~/.local/bin/uv ~/.local/bin/uvx ~/.local/share/uv ~/.cache/uv";
const NET_TEARDOWN_WIN =
  "Remove-Item -Recurse -Force " +
  "\"C:\\Users\\Public\\athena-venv\",\"$env:USERPROFILE\\.local\\bin\\uv*\",\"$env:LOCALAPPDATA\\uv\" " +
  "-ErrorAction SilentlyContinue";

// The Gryphon fixture's model, from the vendored registry (#182): the literal
// that was here, claude-opus-4-8, went stale when Gryphon 2.13.0 retired it. Inside
// a VM bundle there is no vendor/; there "sonnet" stands in, an alias
// Gryphon's own settings migration resolves on load (the key is a mock).
function _fixtureModel() {
  const reg = path.join(__dirname, "..", "..", "vendor", "gryphon", "packages", "provider-config", "dist", "registry.js");
  return require("fs").existsSync(reg) ? require(reg).defaultModelFor("anthropic") : "sonnet";
}

// CHECK_ATHENA_VM_SPECS ("10-title-paths,01-smoke"; set by pro-matrix-payload.sh):
// bundle only those specs plus the shared specs/_* files, so the guest's
// Playwright (testDir ./specs) runs just them. argus vm-run has no spec filter
// of its own. Unset = the whole folder. A set value that is empty, unknown or
// repeated throws: a typo must never quietly run everything.
function _specIncludes(dir, list) {
  if (list === undefined) return [{ src: dir, dest: "specs/" }];
  const fs = require("fs");
  const names = list.split(",");
  const listing = fs.existsSync(dir) ? fs.readdirSync(dir) : [];
  const bad = (why) => { throw new Error(`CHECK_ATHENA_VM_SPECS=${JSON.stringify(list)}: ${why}`); };
  if (new Set(names).size !== names.length) bad("a spec is named twice");
  for (const n of names) {
    if (!/^[0-9A-Za-z][0-9A-Za-z_-]*$/.test(n)) bad(`${JSON.stringify(n)} is not a spec name`);
    // exact listing match: the Mac's disk ignores case, so existsSync would pass 10-Title-Paths
    if (!listing.includes(`${n}.spec.js`)) bad(`no specs/${n}.spec.js`);
  }
  // shared helpers and data only: a _*.spec.js is a spec Playwright would run
  const shared = listing.filter((f) => f.startsWith("_") && !f.endsWith(".spec.js")).sort();
  return [...shared, ...names.map((n) => `${n}.spec.js`)]
    .map((f) => ({ src: path.join(dir, f), dest: `specs/${f}` }));
}

module.exports = {
  driver: "playwright",
  launcher: "obsidian",

  // ── OR-1: build + artifact preflight ──────────────────────────────
  // `argus vm-run` runs `command` (skipped by --no-build) then verifies
  // `artifacts` exist before bundling. cwd is "../.." because the operator
  // runs `npx --no argus vm-run` from scripts/vm-tests (where this config +
  // package.json live), and build:all must run at the repo root.
  build: {
    command: "npm run build:all",
    cwd: "../..",
    artifacts: [
      ".obsidian/plugins/athena/main.js",
      ".obsidian/plugins/gryphon/main.js",
    ],
  },

  // ── OR-4: resource indirection ────────────────────────────────────
  // The shipped runner exports each NAME as an env var pointing at the
  // BUNDLED location (bundle-root + relPath). Specs + the fixture below read
  // process.env.<NAME> with a host fallback, so the SAME runner drives this
  // (2 plugins + bin/ + a vendored protect/ tree) with no `../../..` math.
  resources: {
    ATHENA_PLUGIN_DIR: ".obsidian/plugins/athena",
    GRYPHON_PLUGIN_DIR: ".obsidian/plugins/gryphon",
    ATHENA_SCRIPTS_LIB_DIR: "scripts/lib", // 11-browser-sandbox (only the file bundled below)
    ATHENA_BIN_DIR: "bin", // specs spawn <vault>/bin/kb (AT-3/AT-11 + 06)
    GRYPHON_PROTECT_DIR: "vendor/gryphon/packages/protect", // 07-guardrail
  },

  // ── AF1 multi-plugin + AF3 seedFiles ──────────────────────────────
  fixture: {
    plugins: [
      {
        // Gryphon first — athena's chat view extends GryphonChatView.
        id: "gryphon",
        sourceDir: process.env.GRYPHON_PLUGIN_DIR || HOST_GRYPHON_PLUGIN,
        data: {
          provider: "anthropic-api",
          model: _fixtureModel(),
          anthropicApiKey: "mock-key-for-tests",
          openaiApiKey: "mock-key-for-tests",
          googleApiKey: "mock-key-for-tests",
          permissionMode: "default",
          protectedMode: "deny-with-modal",
        },
      },
      {
        id: "athena",
        sourceDir: process.env.ATHENA_PLUGIN_DIR || HOST_ATHENA_PLUGIN,
        data: { claudePath: "" },
      },
    ],
    obsidianConfig: { promptDelete: false },
  },

  // ── Axis 2: VM targets — Argus 1.1 all-SSH, idempotent (incl. net) ──
  // VM-image prereqs: Obsidian + Node 18+ + python3 in a graphical, auto-login
  // session, with sshd up and the host's key authorized for the `debian` user.
  //
  // ALWAYS PURE SSH (no HTTP, no macOS firewall) — default AND net. Each target's
  // `provision` block boots the named UTM VM via utmctl, then carries the FULL run
  // host-initiated over SSH: boot → (RUN_NET only: `setup` provisions the arcus
  // venv) → scp the bundle into a FRESH per-runId workspace → `driverInstall`
  // (npm install) → `runCmd` (vm-run-side.js, env-injected, headed via DISPLAY on
  // Linux) → scp argus-result.json back. Every target selects the SSH transport,
  // so argus starts NO inbound HTTP server and skips the firewall preflight
  // (vm-run.js `if (anyHttp)`). Run: `cd scripts/vm-tests && npx --no argus vm-run`.
  //
  // COPIES ONLY (`golden`, 2026-12-23): argus clones the named VM for the run, boots the
  // clone and deletes it afterwards. The VM itself is never booted, so what the specs install
  // (npm packages, Chromium in 11-browser-sandbox) can't stay in it. It must be stopped.
  //
  // IDEMPOTENT: argus always runs cleanup — `rm -rf <workspace>` (every npm dep
  // from driverInstall) + `teardownCmd` (the net venv/uv, RUN_NET only) + kill
  // `killOnCleanup`, then shuts the clone down and deletes it, caches included.
  // (On a paste-line run in the VM itself, its npm + ms-playwright caches persist.)
  //
  // NET MATRIX (opt-in, RUN_NET_TESTS=1) NOW RUNS ALL-SSH (Argus 1.1, issue #1):
  // `provision.setup` runs NET_SETUP_* over SSH before driverInstall, and
  // `provision.teardownCmd` removes the venv/uv on cleanup. POSIX: setup shares
  // the run shell, so its `export ATHENA_PYTHON` persists. WINDOWS: setup runs in
  // a `cmd /c` subshell (vars don't persist) → ATHENA_PYTHON is pinned in env, and
  // NET_SETUP_WIN is plain PowerShell run via `setupShell: "powershell"` (Argus 1.2
  // encodes it host-side). The venv lives at a fixed C:\Users\Public path because
  // the guest profile dir (C:\Users\Tony) ≠ the SSH login (debian).
  targets: {
    "linux-vm": {
      provision: {
        provider: "utm", golden: "Debian 11 (Xfce)", teardown: "stop",
        transport: "ssh",
        ssh: { user: "debian", host: "auto" },   // host:auto → utmctl ip-address (192.168.64.2)
        display: ":0",                            // headed Electron on the auto-login Xfce session
        env: {
          OBSIDIAN_BINARY: "/home/debian/.local/bin/obsidian", // not on PATH in the guest
          PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: "1",
          ...(RUN_NET ? { RUN_NET_TESTS: "1" } : {}), // ATHENA_PYTHON persists from setup's export (posix)
        },
        ...(RUN_NET ? { setup: NET_SETUP_POSIX, teardownCmd: NET_TEARDOWN_POSIX } : {}),
        driverInstall: "npm install",  // into the per-runId workspace; cleaned by rm -rf
        runCmd: "node argus/src/host/vm-run-side.js",
        killOnCleanup: ["obsidian", "electron", "chrome", "chromium"],
        bootTimeoutMs: 180000,
      },
    },
    "windows-vm": {
      // argus takes the system from this name (.ps1: Windows). Without it a cloned guest counts
      // as Linux and is never seen as ready.
      template: "windows-vm",
      provision: {
        provider: "utm", golden: "Windows", teardown: "stop",
        transport: "ssh",
        ssh: { user: "debian", host: "auto" },   // host:auto → utmctl ip-address (192.168.64.4)
        // no display — Windows Chromium/CDP is headless (visible-desktop out of scope)
        env: {
          OBSIDIAN_BINARY: "C:\\Program Files\\Obsidian\\Obsidian.exe",
          PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: "1",
          ...(RUN_NET ? {
            RUN_NET_TESTS: "1",
            // cmd /c setup loses its vars → pin ATHENA_PYTHON. Fixed C:\Users\Public
            // path (NOT $env:USERPROFILE): the guest profile dir is C:\Users\Tony,
            // not the SSH login `debian`, and env values can't expand at runtime.
            ATHENA_PYTHON: "C:\\Users\\Public\\athena-venv\\Scripts\\python.exe",
          } : {}),
        },
        ...(RUN_NET ? { setup: NET_SETUP_WIN, setupShell: "powershell", teardownCmd: NET_TEARDOWN_WIN } : {}),
        driverInstall: "npm install",  // transport runs it via `cmd /c`; cleaned with the workspace
        runCmd: "node argus/src/host/vm-run-side.js",
        killOnCleanup: ["obsidian", "electron", "chrome", "chromium"],
        // argus's Windows default (20 min): a first logon, updates or a repair
        // after a forced stop run long. 180 s failed matrix -3 (11-21).
        bootTimeoutMs: 1200000,
      },
    },
  },

  // ── Bundle (FLAT layout; dests = bundle-root-relative) ────────────
  bundle: {
    out: "/tmp/argus-bundle-athena.tar.gz",
    include: [
      // Harness wiring at bundle root (root = baseDir the runner resolves).
      { src: __filename, dest: "argus.config.js" },
      { src: path.join(__dirname, "playwright.config.js"), dest: "playwright.config.js" },
      ..._specIncludes(path.join(__dirname, "specs"), process.env.CHECK_ATHENA_VM_SPECS),
      // VM package manifest (@shared/argus → file:argus) → installed by
      // driverInstall's `npm install`.
      { src: path.join(__dirname, "package.vm.json"), dest: "package.json" },
      // Built plugins — dests MUST match the `resources` relPaths above.
      { src: HOST_ATHENA_PLUGIN, dest: ".obsidian/plugins/athena/" },
      { src: HOST_GRYPHON_PLUGIN, dest: ".obsidian/plugins/gryphon/" },
      // Python kb pipeline (specs spawn bin/kb).
      { src: path.join(ATHENA_ROOT, "bin"), dest: "bin/" },
      // 11-browser-sandbox: the launch options capture-deep uses.
      { src: path.join(ATHENA_ROOT, "scripts", "lib", "browser-sandbox.js"), dest: "scripts/lib/browser-sandbox.js" },
      // 10-title-paths runs this in the guest against the shipped bin/.
      { src: path.join(ATHENA_ROOT, "tests", "test_title_paths_49.py"), dest: "tests/test_title_paths_49.py" },
      // Gryphon's protect package — 07-guardrail requires its attack-detector
      // + obsidian test-stub directly.
      { src: path.join(ATHENA_ROOT, "vendor", "gryphon", "packages", "protect"), dest: "vendor/gryphon/packages/protect/" },
      // ...and the one workspace package its import closure reaches. On the
      // host it resolves through a symlink (node_modules/@polleoai/* →
      // packages/*), which the bundler skips: matrix -3 (11-21) failed with
      // "Cannot find module '@polleoai/gryphon-provider-runtime/utils'". Ship
      // exactly what pro-rehearse.js's closure check resolves, no more (its
      // node_modules must not ship). A new import fails that check first.
      ...["package.json", "dist/utils.js"].map((f) => ({
        src: path.join(GRYPHON_PROVIDER_RUNTIME, f),
        dest: `vendor/gryphon/node_modules/@polleoai/gryphon-provider-runtime/${f}`,
      })),
      // The argus harness itself (shipped runner + @shared/argus resolution).
      { src: ARGUS_REPO, dest: "argus/" },
    ],
  },

  server: {
    port: 8000,
    resultsDir: "/tmp/argus-results",
  },
};

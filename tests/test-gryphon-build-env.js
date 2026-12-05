/**
 * test-gryphon-build-env.js — node --test
 *
 * P1, 11-27 (found by gryphon): the hourly com.athena.sync runs build:all ->
 * build:gryphon -> vendor/gryphon's `npm run build`, and gryphon's build.ts
 * installs the plugin into every Obsidian vault it finds under ~/Documents and
 * ~/Projects unless GRYPHON_NO_DEFAULT_SYNC=1. At 20:13 it overwrote the
 * owner's gryphon dev test vault (~/Documents/gryphon) with the pinned 2.13.1.
 * Athena's build of its vendored Gryphon is for Athena's bundle only.
 *
 * Invariant: package.json's real build:gryphon command, run as written, starts
 * gryphon's build with GRYPHON_NO_DEFAULT_SYNC=1 and no GRYPHON_VAULT, in
 * vendor/gryphon. The command runs in a sandbox directory with a fake `npm`
 * first on PATH that records each call's argv, cwd and env: no real build, no
 * vault touched. Every unattended path (sync.sh's build:all, deploy-to-vm, the
 * Pro matrix payload) reaches gryphon's build only through build:gryphon,
 * which the second test pins.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const REPO = path.resolve(__dirname, "..");
const PKG = JSON.parse(fs.readFileSync(path.join(REPO, "package.json"), "utf8"));

test("build:gryphon starts gryphon's build with vault auto-discovery off",
  { skip: process.platform === "win32" && "POSIX sh sandbox" }, () => {
    const box = fs.mkdtempSync(path.join(os.tmpdir(), "athena-gryphon-env-"));
    try {
      const g = path.join(box, "vendor", "gryphon");
      fs.mkdirSync(path.join(g, "hooks"), { recursive: true });
      for (const f of ["main.js", "manifest.json", "styles.css", "hooks/h.js"]) fs.writeFileSync(path.join(g, f), "x");
      // The repo's scripts/ as the command sees it (a wrapper it calls, if any).
      fs.cpSync(path.join(REPO, "scripts"), path.join(box, "scripts"), {
        recursive: true, filter: (s) => !s.includes(`${path.sep}node_modules`),
      });
      const bin = path.join(box, "fakebin");
      fs.mkdirSync(bin);
      const calls = path.join(box, "npm-calls.jsonl");
      fs.writeFileSync(path.join(bin, "npm"),
        `#!${process.execPath}\n` +
        `require("fs").appendFileSync(${JSON.stringify(calls)}, JSON.stringify({argv: process.argv.slice(2), ` +
        `cwd: process.cwd(), nds: process.env.GRYPHON_NO_DEFAULT_SYNC ?? null, vault: process.env.GRYPHON_VAULT ?? null}) + "\\n");\n`,
        { mode: 0o755 });
      const r = spawnSync("/bin/sh", ["-c", PKG.scripts["build:gryphon"]], {
        cwd: box, encoding: "utf8", timeout: 60000,
        env: { ...process.env, PATH: `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
               GRYPHON_VAULT: "/somewhere/else", GRYPHON_NO_DEFAULT_SYNC: "" },
      });
      assert.equal(r.status, 0, `build:gryphon failed in the sandbox:\n${r.stdout}\n${r.stderr}`);
      const recs = fs.readFileSync(calls, "utf8").trim().split("\n").map((l) => JSON.parse(l));
      const builds = recs.filter((c) => c.argv[0] === "run" && c.argv[1] === "build");
      assert.equal(builds.length, 1, `expected one gryphon build, got ${JSON.stringify(recs)}`);
      const b = builds[0];
      assert.equal(fs.realpathSync(b.cwd), fs.realpathSync(g), "gryphon's build runs in vendor/gryphon");
      assert.equal(b.nds, "1", "GRYPHON_NO_DEFAULT_SYNC=1 reaches gryphon's build");
      assert.equal(b.vault, null, "no GRYPHON_VAULT reaches gryphon's build");
    } finally {
      fs.rmSync(box, { recursive: true, force: true });
    }
  });

test("every unattended build reaches gryphon's build only through build:gryphon", () => {
  assert.match(PKG.scripts["build:all"], /npm run build:gryphon/);
  const callers = ["scripts/sync.sh", "scripts/deploy-to-vm.sh", "scripts/vm-tests/pro-matrix-payload.sh"];
  for (const rel of callers) {
    const src = fs.readFileSync(path.join(REPO, rel), "utf8")
      .split("\n").filter((l) => !/^\s*#/.test(l)).join("\n");
    assert.doesNotMatch(src, /vendor\/gryphon[^\n]*npm (run )?build|npm[^\n]*-w @polleoai\/gryphon-plugin/,
      `${rel} runs gryphon's build directly, around build:gryphon`);
  }
});

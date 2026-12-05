#!/usr/bin/env node
"use strict";
/**
 * gryphon-build.js: build vendor/gryphon for Athena's bundle, and nothing else.
 *
 * Gryphon's own build (packages/plugin/build.ts) installs the plugin into every
 * Obsidian vault it finds under ~/Documents and ~/Projects, plus GRYPHON_VAULT.
 * That's right for a Gryphon developer and wrong here: Athena builds its
 * vendored copy hourly and unattended (com.athena.sync -> build:all ->
 * build:gryphon), and on 11-27 that overwrote the owner's gryphon test vault.
 * Athena installs Gryphon into its own vault itself (build:gryphon's cp).
 *
 * Run by package.json's build:gryphon from vendor/gryphon.
 */
const { spawnSync } = require("child_process");
const path = require("path");

function buildEnv(env) {
  const out = { ...env, GRYPHON_NO_DEFAULT_SYNC: "1" };
  delete out.GRYPHON_VAULT;
  return out;
}

if (require.main === module) {
  const cwd = path.resolve(__dirname, "..", "vendor", "gryphon");
  const r = spawnSync("npm", ["run", "build", "--silent"], {
    cwd, env: buildEnv(process.env), stdio: "inherit", shell: process.platform === "win32",
  });
  if (r.error) { console.error(`gryphon-build: ${r.error.message}`); process.exit(1); }
  process.exit(r.status == null ? 1 : r.status);
}

module.exports = { buildEnv };

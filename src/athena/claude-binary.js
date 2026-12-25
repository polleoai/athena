/**
 * claude-binary.js — which assistant program Athena starts (#217).
 *
 * Athena used to spawn `this.settings.claudePath || findClaudeBinary()`.
 * settings come from the vault's .obsidian/plugins/athena/data.json, which
 * travels with the vault: a shared, synced or cloned vault could set
 * claudePath to a script it ships, and Athena ran it on the first KB
 * operation (sibling of gryphon-dev#30 G1).
 *
 * Now the path comes from Gryphon's resolveCliPath: a path confirmed on THIS
 * machine (Gryphon's security store, scoped to host "athena") or
 * auto-detection. Vault settings are never read. Whether that program may
 * start is a second question, asked of resolveCliBinary, as Gryphon does before
 * each of its own starts: not inside the vault, and not older than Gryphon needs.
 * From 2.14.3 resolveCliPath leaves that to whoever starts the program, and gives
 * a path for a Claude Code that is too old or didn't answer, too.
 *
 * protect is required by its package entry (dist/index.js), the same module
 * Gryphon's compiled chat view loads through @polleoai/gryphon-protect, so
 * the bundle holds one store and one rejection log, not two.
 */
"use strict";

const { resolveCliPath } = require("../../vendor/gryphon/packages/protect/dist/index.js");
const { resolveCliBinary } = require("../../vendor/gryphon/src/utils");

const ATHENA_SECURITY_HOST_ID = "athena";

function _whyNot(found) {
  if (found.error === "too-old") {
    return { reason: "program-too-old",
      problem: `Found ${found.detail}. ${/^claude /.test(found.detail) ? "Run `claude update`" : "Update it"}, then try again.` };
  }
  if (found.error === "no-answer") {
    return { reason: "program-no-answer", problem: `The program at ${found.detail} didn't answer in time. Try again in a moment.` };
  }
  return { reason: "", problem: "" };
}

/**
 * The program Athena may start for `kind`: { path, reason, problem }. path is null if there is
 * none. problem then says why, for the user, and reason names it for the code; both are empty
 * if none is installed.
 * @param {object} plugin  the Athena plugin (for its Obsidian `app`); its settings are
 *   deliberately not consulted.
 * @param {object} [deps]  test seams: { resolve, detect, check }.
 */
function programFor(plugin, kind, deps = {}) {
  const app = plugin && plugin.app;
  let stored;
  try {
    const r = (deps.resolve || resolveCliPath)(kind, {
      app,
      hostPlugin: plugin,
      hostId: ATHENA_SECURITY_HOST_ID,
      ...(deps.detect ? { detect: deps.detect } : {}),
    });
    stored = (r && r.path) || undefined;
  } catch (e) {
    // The resolver failing must not stop KB work: the check below looks for the program
    // itself, on this machine, and never reads vault data.
    console.warn(`[athena] resolving the ${kind} path failed (${e && e.message}); using auto-detection`);
  }
  const vaultRoot = deps.vaultPath || (app && app.vault && app.vault.adapter && app.vault.adapter.basePath) || null;
  const found = (deps.check || resolveCliBinary)(kind, stored, undefined, { vaultRoot });
  return found.ok ? { path: found.path, reason: "", problem: "" } : { path: null, ..._whyNot(found) };
}

const PROGRAMS = new Set(["claude-code", "codex-cli", "gemini-cli", "antigravity-cli"]);

/**
 * The program a summary with provider `kind` may use: { cliPaths, reason, problem }. cliPaths
 * goes to createProvider; problem, if set, says why no summary can be made with it.
 *
 * Gryphon refuses a program inside the folder it starts in, taking that for the vault. A
 * summary starts in an empty folder instead (empty-folder.js), so the vault is checked
 * here. The API providers have no program.
 */
function summaryProgram(plugin, kind, vaultPath, deps = {}) {
  if (!PROGRAMS.has(kind)) return { cliPaths: {}, reason: "", problem: "" };
  const { path, reason, problem } = programFor(plugin, kind, { ...deps, vaultPath });
  return { cliPaths: { [kind]: path }, reason, problem };
}

module.exports = { programFor, summaryProgram, ATHENA_SECURITY_HOST_ID };

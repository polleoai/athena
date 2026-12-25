"use strict";
/**
 * antigravity-hooks.js: clears what a crash left in Antigravity's own settings.
 *
 * For a YOLO chat with Antigravity, Gryphon writes a check for its settings into
 * ~/.gemini/config/hooks.json, which the user's own `agy` reads too, and takes it out when the
 * chat ends. After a crash it stays, answers "allow", and `agy` in a terminal may then act
 * without asking. Gryphon clears it when it loads; in Athena nobody did.
 *
 * Only when the file has no "gryphon" key: that one can be another open window's full check,
 * and stripStaleHooks() would take it out too.
 */
const fs = require("fs");

function clearLeftover(adapter) {
  let hooks;
  try { hooks = JSON.parse(fs.readFileSync(adapter.hooksFilePath(), "utf8")); } catch { return false; } // vault-read-ok: ~/.gemini, not the vault. None, or not readable: nothing of ours to clear
  if (!hooks || typeof hooks !== "object" || "gryphon" in hooks || !("gryphon-store-guard" in hooks)) return false;
  return adapter.stripStaleHooks();
}

module.exports = { clearLeftover };

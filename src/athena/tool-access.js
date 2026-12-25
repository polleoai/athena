"use strict";

/**
 * tool-access.js: which tools a model gets from Athena.
 *
 * Athena can't ask the user before each step: Claude Code, Codex, Gemini CLI and
 * Antigravity run without a terminal here, and Athena has no approval service of its
 * own yet. So a permission mode is a set of tools, fixed when the chat's process starts,
 * and never "ask first":
 *
 *   Prompt (default), Plan, Safe   read the vault, search the knowledge base and the web
 *   YOLO (bypassPermissions)       everything, and nothing asks
 *
 * Safe only reads until there is an approval service: two reviews each found a
 * way from "may edit notes" to more than that. Outside YOLO nothing changes the vault,
 * queues an address or leaves work for a later job, and no tool opens an address the model
 * chose: a page can tell the model to put what it read into one. The user types `kb ...`
 * commands in the chat, in every mode. docs/chat-modes.md has the whole table.
 *
 * The restriction is stated twice, on purpose: --tools leaves out the built-in tools the
 * mode doesn't have, so no settings file can allow them again, and --disallowedTools names
 * the kb tools it doesn't have.
 */

const path = require("path");

/** A one-shot call that reads captured text (page fields, digests, tags): no tool at all, and
 *  no settings file, since one in the vault could carry hooks. */
const NO_TOOLS_ARGS = Object.freeze(["--tools", "", "--strict-mcp-config", "--setting-sources="]);

// Available in every mode, but not listed as allowed: Claude Code reads the vault without
// asking and refuses other folders. Listed, they would read any file on the computer.
const READ_FILES = Object.freeze(["Read", "Glob", "Grep"]);
const EDIT = Object.freeze(["Write", "Edit"]);
const kb = (names) => Object.freeze(names.map((n) => `mcp__athena__kb_${n}`));
const KB_READ = kb(["search", "query", "list", "stats", "trash", "reflect"]);
const KB_YOLO = kb(["add", "add_content", "create", "export", "index", "insight", "journal", "lint", "move", "rename", "rules",
  "remove", "merge", "ungroup", "undo", "purge"]);

/** Claude Code's arguments for a chat in `mode`. An unknown mode gets the least. */
function claudeToolArgs(mode) {
  if (mode === "bypassPermissions") {
    return ["--allowedTools", "Bash", ...READ_FILES, ...EDIT, "NotebookEdit", "WebFetch", "WebSearch", ...KB_READ, ...KB_YOLO];
  }
  return ["--tools", [...READ_FILES, "WebSearch"].join(","), "--allowedTools", "WebSearch", ...KB_READ, "--disallowedTools", ...KB_YOLO];
}

/** The permission mode to start a provider with. In Gryphon's Safe (acceptEdits) an API provider
 *  and Gemini CLI edit any file of the vault unasked, bin/kb included, which the plugin then
 *  runs (review 12-23). So Safe starts as Prompt: a program only reads, an API provider asks. */
const startMode = (mode) => (mode === "acceptEdits" ? "default" : mode);

// Codex features that act outside its sandbox (the account's apps and plugins, browser and
// computer control, helpers) and never ask in `codex exec`. As `-c` settings, not
// `--disable`: a Codex version that doesn't know a name ignores the setting, and refuses the flag.
const CODEX_OUTSIDE = Object.freeze(["apps", "plugins", "remote_plugin", "browser_use", "browser_use_external",
  "browser_use_full_cdp_access", "in_app_browser", "computer_use", "image_generation", "multi_agent"]);
const codexOff = (names) => names.flatMap((n) => ["-c", `features.${n}=false`]);

/** Codex's arguments for a chat in `mode`; Gryphon adds the sandbox (read-only outside YOLO). */
function codexToolArgs(mode) {
  // "cached" answers from the provider's own index; a live page would be an address of the model's.
  return mode === "bypassPermissions" ? [] : [...codexOff(CODEX_OUTSIDE), "-c", "web_search=cached"];
}

/**
 * ... and for a call that reads captured text: no shell and no web either. Codex's read-only
 * sandbox reads any file on the computer, and a summary ends up in the vault.
 */
const CODEX_NO_TOOLS_ARGS = Object.freeze([...codexOff([...CODEX_OUTSIDE, "shell_tool", "unified_exec"]), "-c", "web_search=disabled"]);

const YOLO_COST = "YOLO, where nothing asks first, dangerous commands included";

/** What the model is told about its mode, so it can say why it can't do something. */
function modeNote(mode) {
  if (mode === "bypassPermissions") return "";
  const name = { plan: "Plan", acceptEdits: "Safe" }[mode] || "Prompt";
  return `PERMISSION MODE: ${name}. You can read and search only: no edits, no commands, no kb command that changes a page` +
    `${name === "Safe" ? " (Safe reads only in this version of Athena)" : ""}. ` +
    "You can't ask the user to approve a step: Athena has no way to show the question. " +
    "You can search the web, but not open an address. If a request needs more, say so, and offer the matching `kb ...` command " +
    "for the user to type in this chat themselves (`kb add <address>` brings a page in, `kb journal \"text\"` writes a note). " +
    `Editing and running commands need the mode button set to ${YOLO_COST}.`;
}

/**
 * createProvider's options for a call that summarises captured text with provider `kind`.
 *   Claude Code    no tools at all (in plan mode it answers with a plan, not a summary)
 *   Antigravity    no `security` given, so Gryphon takes Protected Mode to be on, finds no
 *                  approval service and refuses to start it. It has no read-only mode: told
 *                  that Protected Mode is off, it ran a write and a command in plan mode (12-23).
 *   Codex          plan mode (its read-only sandbox), and none of its tools
 *   the others     plan mode: no writes for the API providers.
 *                  protectedMode is stated because Athena runs no approval service, and
 *                  Gryphon would wait for a check that can't run.
 */
function summaryOptions(model, kind) {
  const mode = kind === "claude-code" ? "default" : "plan";
  const options = {
    model: model || undefined,
    resumeSessionId: null,
    permissionMode: mode,
    extraArgsByProvider: { "claude-code": [...NO_TOOLS_ARGS], "codex-cli": [...CODEX_NO_TOOLS_ARGS] },
  };
  if (kind && kind !== "antigravity-cli") {
    options.security = Object.freeze({ permissionMode: mode, protectedMode: false, protectedPathsEnabled: false, protectedCommandsEnabled: false });
  }
  return options;
}

/** The welcome panel's line on what the assistant may do. It promises no question Athena can't ask. */
const WELCOME_SECURITY =
  "What the assistant may do follows the mode button. With an API key, Prompt and Safe ask before each edit and command. " +
  "Claude Code, Codex and Gemini CLI can't ask you here, so in Prompt, Plan and Safe they only read; Antigravity starts in YOLO only. " +
  "To change something, type the kb command yourself: that works in every mode. In YOLO nothing asks first, dangerous commands included. " +
  "Codex can read any file on your computer, not just the vault. A misled assistant could send text it has read to a web address.";

const YOLO_TEXT = "Does everything. Nothing asks first, dangerous commands included.";
const CODEX_READS = "It can read any file on your computer, not just the vault.";
const API_TEXT = { acceptEdits: "Asks before each edit and command, like Prompt, in this version." };
const MODE_TEXT = {
  "anthropic-api": API_TEXT,
  "openai-api": API_TEXT,
  "google-api": API_TEXT,
  "claude-code": {
    default: "Reads and searches only. It can't ask you here, so it edits nothing and runs nothing.",
    plan: "Reads and searches only, and proposes what it would do.",
    acceptEdits: "Reads and searches only in this version. To change a page, type the kb command yourself.",
    bypassPermissions: YOLO_TEXT,
  },
  "codex-cli": {
    default: `Reads only. It can't ask you here, so it edits nothing. ${CODEX_READS}`,
    plan: `Reads only, and proposes what it would do. ${CODEX_READS}`,
    acceptEdits: `Reads only in this version. ${CODEX_READS}`,
    bypassPermissions: YOLO_TEXT,
  },
  "gemini-cli": {
    default: "Reads only. It can't ask you here, so it edits nothing.",
    plan: "Reads only, and proposes what it would do.",
    acceptEdits: "Reads only in this version. To change a page, type the kb command yourself.",
    bypassPermissions: "Edits files without asking. Runs no commands here, not even in YOLO.",
  },
  "antigravity-cli": {
    default: "Doesn't start in this mode: Antigravity can't ask you here and has no mode that only reads.",
    plan: "Doesn't start in this mode: Antigravity can't ask you here and has no mode that only reads.",
    acceptEdits: "Doesn't start in this mode: Antigravity can't ask you here and has no mode that only reads.",
    bypassPermissions: YOLO_TEXT,
  },
};

/** The mode menu's text for `mode` with `provider`; null keeps Gryphon's own. */
function describeMode(mode, provider) {
  const own = Object.prototype.hasOwnProperty.call(MODE_TEXT, provider) ? MODE_TEXT[provider] : null;
  return (own && own[mode]) || null;
}

/** Why a page summary can't be made with this provider, or null. */
function summaryRefusal(kind) {
  return kind === "antigravity-cli"
    ? "Page summaries don't run with Antigravity: it has no mode that only reads, and a summary reads text from the web. " +
      "Choose another AI provider in Settings to get summaries. The page itself is saved."
    : null;
}

/**
 * Athena's own folder in the vault, closed to the assistant's file tools like the plugin's: `kb config set llm
 * ... --key` once saved an API key in its config.json, and nothing in it is for reading.
 * null without a vault. (kb and Athena's own kb tools read it themselves.)
 */
const closedFolder = (vaultRoot) => (vaultRoot ? path.join(vaultRoot, ".athena") : null);

module.exports = { closedFolder, NO_TOOLS_ARGS, claudeToolArgs, codexToolArgs, CODEX_NO_TOOLS_ARGS, startMode, modeNote, summaryOptions, summaryRefusal, describeMode, WELCOME_SECURITY, KB_READ, KB_YOLO };

"use strict";

/**
 * Which command-line tool Settings → Athena → "Test Connection" checks for a
 * provider preference, found the way Gryphon finds it when it starts a chat.
 *
 * The button used a hand-written map of bare names ("codex", "gemini"). Two
 * failures followed: Antigravity, which Gryphon offers (and 2.13.0 fixed for
 * agy 1.5.9), had no entry, so the button said "not found" for a working
 * install; and a bare name only resolves on Obsidian's PATH, which on a
 * Finder/Dock launch on macOS lacks ~/.local/bin, Homebrew and npm's global
 * dir, so an installed Codex or Gemini CLI read as missing too. programFor
 * searches those places, honours a path the user confirmed on this machine,
 * and refuses what the chat would refuse: a program inside the vault, or one
 * that is too old. The button must not call such a program working.
 */

const { programFor } = require("./claude-binary");

const CLI_KINDS = {
  "claude-code":     { label: "Claude Code",        program: "claude-code" },
  "auto":            { label: "Claude Code (auto)", program: "claude-code" },
  "codex-cli":       { label: "Codex CLI",          program: "codex-cli" },
  "gemini-cli":      { label: "Gemini CLI",         program: "gemini-cli" },
  "antigravity-cli": { label: "Antigravity CLI",    program: "antigravity-cli" },
};

const API_KINDS = new Set(["anthropic-api", "openai-api", "google-api"]);

/**
 * @returns {{kind:"api"}} for an HTTP-API provider,
 *          {{kind:"cli", label, bin, problem}} for a CLI (bin null when there is none that may
 *            start; problem then says why, or is empty when none is installed),
 *          {{kind:"unknown", label}} for a preference Athena doesn't know.
 */
function cliForProvider(provider, plugin, deps = { programFor }) {
  const pref = provider || "auto";
  if (API_KINDS.has(pref)) return { kind: "api" };
  const entry = CLI_KINDS[pref];
  if (!entry) return { kind: "unknown", label: pref };
  let found = { path: null, problem: "" };
  try {
    found = deps.programFor(plugin, entry.program);
  } catch (e) {
    console.warn(`[athena] looking for the ${entry.label} program failed:`, e);
  }
  return { kind: "cli", label: entry.label, bin: found.path || null, problem: found.problem || "" };
}

module.exports = { cliForProvider, CLI_KINDS, API_KINDS };

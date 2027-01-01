"use strict";

/**
 * The chat line for a `kb add` whose wiki synthesis failed.
 *
 * It used to say only "*Synthesis failed* (provider-error). Run kb regen to
 * retry." and drop the provider's own reason. Some reasons can't be fixed by
 * retrying: from Gryphon 2.13.1 (#55) Codex refuses to start when its sandbox
 * can't run (Linux older than 5.13) instead of running unsandboxed, and its
 * message says exactly what to change. The user has to see it.
 */

const MAX = 300;

// Reasons that every page of a bulk regen would fail with, and the chat reply's title for each:
// it stops at the first one instead of trying (and starting the program for) every page.
const EVERY_PAGE = {
  __proto__: null,
  "no-provider": "No provider",
  "no-read-only-mode": "Not with this provider",
  "program-too-old": "Update needed",
  "program-no-answer": "No answer",
};

// A model the provider refuses is refused for every page. The words are the provider's own: OpenAI's
// "The '…' model is not supported when using Codex with a ChatGPT account", "model … does not exist".
const MODEL_REFUSED = /\bmodel\b[^\n]{0,200}\b(?:not supported|not found|does not exist|not available|not have access)\b/i;

/** The chat reply's title when every further page would fail like this one, else undefined. */
function everyPageFails(r) {
  if (EVERY_PAGE[r.reason]) return EVERY_PAGE[r.reason];
  return r.reason === "provider-error" && MODEL_REFUSED.test(`${r.detail || ""}\n${r.stderr || ""}`.slice(0, 4000)) ? "Model refused" : undefined;
}

/** One line of a bulk regen's list of failures, with the reason. */
function failureItem(page, r) {
  const why = _oneLine(r.detail) || _oneLine(r.stderr);
  return `- [[${page}]]: ${r.reason}${why ? `, ${why}` : ""}`;
}

function _oneLine(s) {
  const t = String(s || "").replace(/\s+/g, " ").trim();
  return t.length > MAX ? t.slice(0, MAX - 1) + "…" : t;
}

function synthesisFailureLine(synthesis, url) {
  if (!synthesis || synthesis.ok) return null;
  if (synthesis.reason === "no-provider") {
    return `*Synthesis skipped:* no LLM provider configured. ${synthesis.detail ||
      "Set up Claude Code or an API key in Settings → Gryphon."}`;
  }
  if (synthesis.reason === "no-read-only-mode") {
    return `*Synthesis skipped:* ${synthesis.detail} Then run \`kb regen ${url}\`.`;
  }
  const why = _oneLine(synthesis.detail) || _oneLine(synthesis.stderr);
  const retry = `Run \`kb regen ${url}\` to retry${why ? " once that's fixed" : ""}.`;
  return why
    ? `*Synthesis failed* (${synthesis.reason}): ${why} ${retry}`
    : `*Synthesis failed* (${synthesis.reason}). ${retry}`;
}

module.exports = { synthesisFailureLine, everyPageFails, failureItem };

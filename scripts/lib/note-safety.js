"use strict";
/**
 * note-safety.js: untrusted captured text -> note text that stays text
 * (#248). The JS twin of bin/lib/note_safety.py; the two are
 * pinned to the same outputs by tests/test-note-safety.js.
 *
 *   mdText(s)   one-line body text (a heading, a `- **Label:** value` line)
 *   mdBlock(s)  multi-line page text, every line escaped (#249)
 *   yamlStr(s)  a frontmatter value: a quoted scalar from a real serializer
 *   BROWSER_SAFE_JS  escapeText/escapeAttr/inlineCode/codeBlock/markdownUrl,
 *               as source for the in-page walkers (#249)
 */

const ENTITY_START = /&(?=#?[A-Za-z0-9]+;)/g;
const FENCE_LINE = /^((?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*)(`{3,}|~{3,})/gm;
const LINE_BREAKS = /[\r\n\u0085\u2028\u2029]+/g;

function escapeLine(s) {
  // Same order and set as note_safety._escape_line (arcus escape_md_text + "::").
  s = s.replace(/\\/g, "\\\\").replace(/`/g, "\\`").replace(/~/g, "\\~");
  s = s.replace(ENTITY_START, "&amp;");
  s = s.replace(/</g, "&lt;").replace(/\[/g, "\\[").replace(/\]/g, "\\]");
  s = s.replace(/:(?=:)/g, ":\\");
  return s.replace(FENCE_LINE, "$1\\$2");
}

function mdText(s) {
  if (s == null) return "";
  return escapeLine(String(s).replace(LINE_BREAKS, " ").trim());
}

function yamlStr(s) {
  // JSON's string form is valid YAML. JSON.stringify leaves U+2028/2029 (and
  // U+0085) raw, which YAML may read as line breaks, so escape them; "<%" and
  // "`" become \u escapes so the file text holds no Templater command or code
  // span, while the parsed value is unchanged.
  return JSON.stringify(s == null ? "" : String(s))
    .replace(/[\u0085\u2028\u2029]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"))
    .replace(/<%/g, "<\\u0025")
    .replace(/`/g, "\\u0060");
}

function mdBlock(s) {
  // Multi-line page text (innerText, JSON-LD, comments): every line escaped,
  // line structure kept. The twin of note_safety.md_block.
  if (s == null) return "";
  return String(s).replace(/\r\n?/g, "\n").replace(/[\u0085\u2028\u2029]/g, "\n")
    .split("\n").map(escapeLine).join("\n");
}

// ── In-page helpers (#249) ──
// The DOM walkers run INSIDE the captured page (executeJavaScript /
// page.evaluate), where no module can be required, so these are injected as
// source (BROWSER_SAFE_JS). Each one is self-contained: it names nothing
// outside itself. The rules are arcus's html2md (#23/#24/#25), which athena's
// note_safety also follows.

// Page text for a markdown context: as escapeLine, plus a leading ":" (a text
// piece ending in ":" next to one starting with ":" can't join into a Dataview
// "::" field). No fence rule needed: every "`" and "~" is escaped.
function escapeText(s) {
  return String(s == null ? "" : s).replace(/\r\n?/g, "\n")  // no lone CR line ending
    .replace(/\\/g, "\\\\").replace(/`/g, "\\`").replace(/~/g, "\\~")
    .replace(/&(?=#?[A-Za-z0-9]+;)/g, "&amp;")
    .replace(/</g, "&lt;").replace(/\[/g, "\\[").replace(/\]/g, "\\]")
    .replace(/:(?=:)/g, ":\\").replace(/^:/, "\\:");
}

// An HTML attribute value (the walker's own <img src alt>): no quote, tag or
// Templater "<%" can come out of it.
function escapeAttr(s) {
  return String(s == null ? "" : s).replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// Inline code: one line; fenced with more backticks than any run inside; a
// zero-width space keeps "=" / "$=" (a Dataview inline query) and "::" (a
// field, read in code too) inert; "<%" is the one sequence code can't keep
// (Templater reads the raw file). padded: "` x `" (the browser walker's form).
function inlineCode(s, padded) {
  // One line whatever the page used: "\r" ends a markdown line too, and
  // U+2028/U+2029/U+0085 do for some renderers (security review 11-25).
  var t = String(s == null ? "" : s).replace(/[ \t]*(?:\r\n?|[\n\u0085\u2028\u2029])[ \t\r\n\u0085\u2028\u2029]*/g, " ");
  if (!/\S/.test(t)) return "";
  // \s: every space JS trim() removes, as Dataview trims a span before it
  // reads "=" / "$=" (NBSP, U+3000, BOM...). The zero-width space is not one.
  if (/^\s*\$?=/.test(t)) t = "\u200B" + t;
  t = t.replace(/:(?=:)/g, ":\u200B").replace(/<%/g, "&lt;%");
  var run = 0, m, re = /`+/g;
  while ((m = re.exec(t))) run = Math.max(run, m[0].length);
  var fence = new Array(run + 2).join("`");
  var pad = padded || /^`|`$/.test(t) ? " " : "";
  return fence + pad + t + pad + fence;
}

// A fenced code block, its fence longer than any backtick run in the code, so
// the code can't close it; "<%" as in inlineCode.
function codeBlock(s) {
  var t = String(s == null ? "" : s).replace(/\r\n?/g, "\n").replace(/^\n+|\n+$/g, "").replace(/<%/g, "&lt;%");
  var run = 0, m, re = /`+/g;
  while ((m = re.exec(t))) run = Math.max(run, m[0].length);
  var fence = new Array(Math.max(3, run + 1) + 1).join("`");
  return "\n\n" + fence + "\n" + t + "\n" + fence + "\n\n";
}

// An http(s) URL made safe as a markdown link or image target, or null for any
// other scheme (javascript:, data:, relative). Nothing in it can end the target
// or start markup; a "::" run can't be a Dataview field.
function markdownUrl(u) {
  u = String(u == null ? "" : u).trim();
  if (!/^https?:\/\/[^\s\/?#]/i.test(u)) return null;
  return u.replace(/[\s()<>\[\]`]/g, function (c) {
    return "%" + ("0" + c.charCodeAt(0).toString(16).toUpperCase()).slice(-2);
  }).replace(/(?<=:):/g, "%3A");
}

const BROWSER_SAFE = { escapeText, escapeAttr, inlineCode, codeBlock, markdownUrl };
// A JavaScript expression: an object of the helpers, for a page script.
const BROWSER_SAFE_JS = "({" + Object.entries(BROWSER_SAFE)
  .map(([k, f]) => JSON.stringify(k) + ": (" + f.toString() + ")").join(", ") + "})";

module.exports = { mdText, mdBlock, yamlStr, escapeText, escapeAttr, inlineCode, codeBlock, markdownUrl, BROWSER_SAFE_JS };

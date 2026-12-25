"use strict";
/**
 * note-safety.js: untrusted captured text -> note text that stays text
 * (#248). The JS twin of bin/lib/note_safety.py; the two are
 * pinned to the same outputs by tests/test-note-safety.js.
 *
 *   mdText(s)   one-line body text (a heading, a `- **Label:** value` line)
 *   mdBlock(s)  multi-line page text, every line escaped (#249)
 *   defuse(s, names)  whole captured text that keeps its formatting: only what Dataview
 *               would run is made plain; dataviewNames(root) reads the vault's own names
 *   yamlStr(s)  a frontmatter value: a quoted scalar from a real serializer
 *   BROWSER_SAFE_JS  escapeText/escapeAttr/inlineCode/codeBlock/markdownUrl/absoluteUrl,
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

// ── defuse ── the twin of note_safety.defuse; the reasons are there.
const ZW = "\u200B";
const NAMED = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00A0", dollar: "$", equals: "=" };
const UNKNOWN = "\uE000";
const SP = " \\t\\r\\n\\f\\v\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff";
const entities = (s) => s.replace(/&(?:#x([0-9a-f]{1,6})|#([0-9]{1,7})|([a-z][a-z0-9]*));?/gi, (all, hex, dec, name) => {
  if (name) return Object.prototype.hasOwnProperty.call(NAMED, name) ? NAMED[name] : UNKNOWN;
  const n = hex ? parseInt(hex, 16) : Number(dec);
  return n > 0 && n <= 0x10ffff && !(n >= 0xd800 && n <= 0xdfff) ? String.fromCodePoint(n) : "";
});
const quoted = (s) => s.replace(/[.*+?^${}()|[\]\\/-]/g, "\\$&");

/** What this vault's Dataview runs: its own names and the ones its settings give. */
function dataviewNames(root) {
  const names = { words: ["dataviewjs", "dataview"], js: ["$="], query: ["="] };
  try {
    const own = JSON.parse(require("./safe-write").readText(root, require("path").join(root, ".obsidian/plugins/dataview/data.json")));
    for (const [field, key] of [["dataviewJsKeyword", "words"], ["inlineJsQueryPrefix", "js"], ["inlineQueryPrefix", "query"]]) {
      const v = typeof own[field] === "string" ? own[field].trim() : "";
      if (v) names[key].push(key === "words" ? v.toLowerCase() : v);
    }
  } catch { /* no Dataview, or no settings of its own */ }
  return names;
}

// First index in the sorted `list` whose value is > x (>= x with `orEqual`).
function firstOver(list, x, orEqual) {
  let a = 0, b = list.length;
  while (a < b) { const m = (a + b) >> 1; if (orEqual ? list[m] < x : list[m] <= x) a = m + 1; else b = m; }
  return a;
}

function openers(text, a, b, escapes, out) {
  const runs = [...text.slice(a, b).matchAll(/`+/g)], later = new Map();
  runs.forEach((m, n) => { const k = m[0].length; if (!later.has(k)) later.set(k, []); later.get(k).push(n); });
  for (let n = 0; n < runs.length;) {
    const m = runs[n];
    const size = m[0].length - (escapes && m.index && text[a + m.index - 1] === "\\" ? 1 : 0);
    const ends = later.get(size) || [], k = firstOver(ends, n);
    if (size && k < ends.length) { out.add(a + m.index + m[0].length); n = ends[k] + 1; } else n += 1;
  }
}

function defuse(text, names) {
  if (!text || !(text.includes("`") || text.includes("~~~") || text.includes("<"))) return text;
  const { words, js, query } = names || dataviewNames("");
  const before = text, rest = /[^\r\n`]*/y;
  text = text.replace(new RegExp("((?<!`)`{3,}|(?<!~)~{3,})([ \\t{.]*)([^" + SP + "`~{}]{1,200})", "g"), (all, run, gap, word, index) => {
    const w = entities(word).replace(/\\/g, "").replace(/^["']+|["']+$/g, "").toLowerCase();
    if (!words.includes(w) && !w.includes(UNKNOWN)) return all;
    rest.lastIndex = index + all.length;
    rest.exec(before);
    return run[0] === "`" && before[rest.lastIndex] === "`" ? all : `${run}${gap}text`;
  });

  const all = [...js, ...query].sort((x, y) => y.length - x.length || (x < y ? -1 : 1));
  const at = new Set(), hits = [];
  for (const m of text.matchAll(new RegExp("`([" + SP + ">]*)(" + all.map(quoted).join("|") + ")", "g"))) {
    const q = m[1].indexOf(">");
    if (q >= 0 && !m[1].slice(0, q).includes("\n")) continue;
    if (js.includes(m[2])) at.add(m.index + 1); else hits.push(m.index + 1);
  }
  if (hits.length) {
    const scopes = new Map(), span = new Set(), set = new Set(hits);
    [/\n[ \t>]*(?=\n)/g, /\n/g, /[\n|]/g].forEach((piece, n) => {
      const edges = [0, ...[...text.matchAll(piece)].map((m) => m.index + m[0].length), text.length + 1];
      for (const h of hits) { const k = firstOver(edges, h, true) - 1, e = Math.min(edges[k + 1], text.length); scopes.set(`${edges[k]} ${e} ${n === 0}`, [edges[k], e, n === 0]); }
    });
    for (const [a, b, paragraph] of scopes.values()) {
      const part = paragraph ? text.slice(a, b) : "";
      if (part.includes("<")) {
        const last = a + part.lastIndexOf("`");
        for (let k = firstOver(hits, a); k < hits.length && hits[k] <= last; k++) span.add(hits[k]);
      } else { openers(text, a, b, true, span); openers(text, a, b, false, span); }
    }
    for (const h of span) if (set.has(h)) at.add(h);
  }

  const edits = [], tags = [...text.matchAll(/<(\/?)(code|pre)(?=[ \t\r\n\f\v\/>]|$)/gi)];
  tags.forEach((m, n) => {
    if (m[1]) return;
    const from = m.index + m[0].length;
    const end = tags.length <= 20000 ? /^(?:[^<>"']|"[^"]*"|'[^']*')*>/.exec(text.slice(from, from + 600)) : null;
    if (!end) { edits.push([m.index + 1, m.index + 1, ZW]); return; }
    const past = from + end[0].length, tag = entities(text.slice(m.index, past)).toLowerCase();
    if (words.some((w) => new RegExp("(?<![\\w-])(?:language-|lang-)?" + quoted(w) + "(?![\\w-])").test(tag))) edits.push([m.index, past, tag.startsWith("<pre") ? "<pre>" : "<code>"]);
    if (m[2].toLowerCase() === "pre" || text[past] === ZW) return;
    let k = n + 1;
    while (k < tags.length && tags[k].index < past) k += 1;
    const inner = text.slice(past, k < tags.length ? tags[k].index : text.length), shown = entities(inner.replace(/\\/g, ""));
    if (inner.includes("<") || shown.includes(UNKNOWN) || all.some((p) => shown.includes(p)) || k === tags.length || !(tags[k][1] && tags[k][2].toLowerCase() === "code")) at.add(past);
  });
  if (!at.size && !edits.length) return text;
  for (const p of at) edits.push([p, p, ZW]);
  edits.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
  let out = "", last = 0;
  for (const [a, b, s] of edits) { out += text.slice(last, a) + s; last = Math.max(last, b); }
  return out + text.slice(last);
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

// a link or image address as the page means it. A scheme-less
// reference (relative, root-relative, "?query", "//host/path") is resolved
// against base (the page's document.baseURI), as the browser resolves it; a
// fragment-only "#x" (a spot on the same page) and anything with a scheme
// (javascript:, data:, mailto:, https:) are returned as given, so markdownUrl
// still decides what may be a link. Before this, every relative link a
// browser capture met lost its address (github.com/Example-Org, 12-14).
function absoluteUrl(u, base) {
  u = String(u == null ? "" : u).trim();
  if (!u || u.charAt(0) === "#" || /^[A-Za-z][A-Za-z0-9+.\-]*:/.test(u)) return u;
  try { return new URL(u, String(base)).href; } catch (e) { return u; }
}

const BROWSER_SAFE = { escapeText, escapeAttr, inlineCode, codeBlock, markdownUrl, absoluteUrl };
// A JavaScript expression: an object of the helpers, for a page script.
const BROWSER_SAFE_JS = "({" + Object.entries(BROWSER_SAFE)
  .map(([k, f]) => JSON.stringify(k) + ": (" + f.toString() + ")").join(", ") + "})";

module.exports = { mdText, mdBlock, defuse, dataviewNames, yamlStr, escapeText, escapeAttr, inlineCode, codeBlock, markdownUrl, absoluteUrl, BROWSER_SAFE_JS };

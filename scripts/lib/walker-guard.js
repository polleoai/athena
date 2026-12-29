"use strict";
/**
 * walker-guard.js: check, in Node, the markdown an in-page walker returned (#251).
 *
 * The DOM-to-markdown walkers (browser-extract.js: BROWSER_EXTRACT_JS for
 * plugin.js, X_ARTICLE_EXTRACT_JS for capture-deep) run inside the captured
 * page's own JS realm. #249's escapers make any page TEXT inert, but page CODE
 * can redefine the builtins they call (String.prototype.replace,
 * RegExp.prototype[Symbol.replace], ...) and switch them off. Nothing in the
 * page realm can defend against that, so the callers check the result here,
 * where the page has no reach.
 *
 * guardWalkerMarkdown(md) -> { text, fellBack, problems }
 *   Ordinary walker output contains nothing live and comes back unchanged.
 *   Anything live outside code (a wikilink or embed, raw HTML other than the
 *   walker's own <img>, Templater, a non-http(s) link, a Dataview field, an
 *   inline query, a fence a plugin executes, a CR or U+2028 line break) means
 *   the walker was defeated: the whole text is written as plain escaped text
 *   (note-safety's mdBlock). The formatting is lost; the words are kept.
 *
 * The rules are the #249 oracle's (tests/fixtures/inert_check.py with
 * the red-team oracle's obsidian_exec.py), ported, plus what walker-injection checks on
 * top: Dataview's JS trim() before "=" / "$=", no CR, no U+2028/2029/0085
 * outside a fence. Templater is matched anywhere (it reads the raw file),
 * an unclosed "<%" too.
 */

const { mdBlock } = require("./note-safety");

const EXEC_LANGS = ["dataviewjs", "js-engine", "jsx-component", "meta-bind-js-view", "run-js", "button"];
// The blanks before a mark belong to that mark: if they could belong to the one before as well, a row of 40 dashes would take hours.
const PREFIX = "(?:(?:[ \\t]*(?:>|[-*+]|\\d+[.)]))+[ \\t]*|[ \\t]{0,3})";
const FENCE_LINE = new RegExp(`^(${PREFIX})(\`{3,}|~{3,})(.*)$`);
const EXEC_INFO = new RegExp(`^[ \\t]*(?:${EXEC_LANGS.join("|")})\\b`, "i");

// The walker's own image tag is the one HTML it writes (browser-extract.js).
// The walkers write every text "<" as "&lt;", so any other "<" (a tag, "<!--",
// "<?", "</", CDATA: each can open an HTML block a fence-like line hides in)
// is a problem. Code spans are stripped first: "<" in code is literal.
const LIVE_TAG = /<(?!img src="https?:\/\/[^"<>]*" alt="[^"<>]*" width="600">)/g;
// Obsidian's "$$" math and "%%" comment blocks span lines and hold fence-like
// lines too. Matched on the whole line, code spans included (security review of
// 59142ce0: Obsidian's math and comment parsing need not yield to a code span):
// the walkers write neither in text, and code holding one falls back to text.
const BLOCK_OPENER = /\$\$|%%/g;
const WIKILINK = /(?<!\\)\[(?<!\\)\[/g;
const BAD_LINK = /(?<!\\)\]\((?!https?:\/\/)/g;
const DV_FIELD = /[^\s:\\`]::/g;
// A code span, an odd run of "\" before the opener meaning an escaped backtick.
const SPAN = /(?=`)(?<=(?:^|[^\\])(?:\\\\)*)(?<!`)(`+)([^`](?:[\s\S]*?[^`])?)\1(?!`)/g;

// Every line Obsidian renders as markdown (not inside a fenced code block),
// with whether it opens a fence a plugin executes; plus what the guard refuses
// to model. obsidian_exec's _code_free_lines, made fail-closed (security
// reviews of 91765a41 and a882d50a): a fence opened inside a blockquote or
// list item closes when that container ends, which this line scan cannot see,
// so any fence not at column 0 is a problem; so is a fence that never closes,
// and a fence-like line inside a fence that CommonMark would not take as its
// closer; so is a backtick left unpaired on its line. Indented lines are never
// exempt as code (in a list item they are a continuation paragraph). The
// walkers write a fence only at the top level and always close it.
function codeFreeLines(md) {
  const lines = [];
  const problems = [];
  let fence = null;
  for (const line of md.split("\n")) {
    const m = line.match(FENCE_LINE);
    if (fence) {
      if (m && !/[^ ]/.test(m[1]) && m[2][0] === fence[0] && m[2].length >= fence[1]) {
        // CommonMark: only spaces or tabs may follow a closing fence.
        if (/^[ \t]*$/.test(m[3])) fence = null;
        else problems.push(`a fence-like line inside a fence: ${JSON.stringify(line.slice(0, 60))}`);
      }
      continue;
    }
    if (m && !(m[2][0] === "`" && m[3].includes("`"))) {
      // The walkers write every fence at column 0; an indented one may sit in a list item.
      if (m[1] !== "") problems.push(`an indented or contained fence: ${JSON.stringify(line.slice(0, 60))}`);
      fence = [m[2][0], m[2].length];
      lines.push([line, EXEC_INFO.test(m[3]), true]);
      continue;
    }
    lines.push([line, false]);
  }
  if (fence) problems.push("a fence that never closes");
  return { lines, problems };
}

function liveConstructs(md) {
  const out = [];
  const at = (name, s, m) => out.push(`${name}: ${JSON.stringify(s.slice(Math.max(0, m.index - 20), m.index + m[0].length + 20))}`);
  if (/<%/.test(md)) out.push("Templater opener");
  if (/\r/.test(md)) out.push("a CR line break");
  const { lines, problems } = codeFreeLines(md);
  out.push(...problems);
  for (const [line, opensExec, isFence] of lines) {
    if (opensExec) { out.push(`executable fence: ${JSON.stringify(line.slice(0, 60))}`); continue; }
    if (isFence) continue;  // a fence opener's info string is not rendered
    if (/[\u0085\u2028\u2029]/.test(line)) out.push("a U+2028/2029/0085 line break");
    const prose = line.replace(SPAN, "");  // escape-aware: a backslash-escaped backtick opens no span
    // A backtick left unpaired on its line may pair with one on another line (a
    // code span can span lines), which a line scan can't follow. The walkers
    // escape every text backtick and never split a span.
    if (/(?=`)(?<=(?:^|[^\\])(?:\\\\)*)`/.test(prose)) out.push(`an unpaired backtick: ${JSON.stringify(line.slice(0, 60))}`);
    for (const [name, rx, s] of [["raw \"<\" (a tag or HTML block)", LIVE_TAG, prose], ["wikilink/embed", WIKILINK, prose],
      ["non-http(s) link", BAD_LINK, prose], ["Dataview inline field", DV_FIELD, line],
      ["math or comment block", BLOCK_OPENER, line]]) {
      rx.lastIndex = 0;
      let m;
      while ((m = rx.exec(s))) at(name, s, m);
    }
    SPAN.lastIndex = 0;
    let m;
    // Dataview trims a span with JS trim() (every Unicode space) before it reads "=" / "$=".
    while ((m = SPAN.exec(line))) if (/^\$?=/.test(m[2].trim())) at("Dataview inline query", line, m);
  }
  return out;
}

function guardWalkerMarkdown(md) {
  if (typeof md !== "string") return { text: "", fellBack: md != null, problems: md != null ? ["not a string"] : [] };
  const problems = liveConstructs(md);
  if (!problems.length) return { text: md, fellBack: false, problems };
  // mdBlock (#248, twinned with note_safety.py) plus "$$" and "%%", which only
  // Obsidian reads: "$\\$", "%\\%".
  const text = mdBlock(md).replace(/([$%])(?=\1)/g, (c) => c + "\\");
  // mdBlock's output is inert by construction; if that ever stops holding, write nothing.
  if (liveConstructs(text).length) return { text: "", fellBack: true, problems };
  return { text, fellBack: true, problems };
}

module.exports = { guardWalkerMarkdown, liveConstructs };

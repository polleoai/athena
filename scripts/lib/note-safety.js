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
// "<%", for Templater: the reasons are at note_safety._TEMPLATER.
const TEMPLATER = /(<|&(?:lt|#0*60|#x0*3c);?|#(?:lt|0*60|x0*3c);)[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\u{e0000}-\u{e0fff}]*(\\*%|&?#(?:0*37|x0*25|percnt);|&(?:percnt;|#0*37(?![0-9]);?|#x0*25(?![0-9a-f]);?)|<(?=[/a-z!?]))/giu;
// A tag right behind the "<" counts always, in code too: note_safety.no_templater says why.
const noTemplater = (s) => s.replace(TEMPLATER, "$1\u200B$2");

const noNought = (s) => s.replace(/\0/g, "\uFFFD");

function escapeLine(s) {
  // Same order and set as note_safety._escape_line (arcus escape_md_text + "::").
  s = noNought(s).replace(/\\/g, "\\\\").replace(/`/g, "\\`").replace(/~/g, "\\~");
  s = s.replace(ENTITY_START, "&amp;");
  s = s.replace(/</g, "&lt;").replace(/\[/g, "\\[").replace(/\]/g, "\\]");
  s = s.replace(/:(?=:)/g, ":\u200B");
  return noTemplater(s.replace(FENCE_LINE, "$1\\$2"));
}

function mdText(s) {
  if (s == null) return "";
  return escapeLine(String(s).replace(LINE_BREAKS, " ").trim()).replace(/\$/g, "\\$$");
}

function yamlStr(s) {
  // JSON's string form is valid YAML. JSON.stringify leaves U+2028/2029 (and
  // U+0085) raw, which YAML may read as line breaks, so escape them; "`" becomes
  // a \u escape, so the file text holds no code span. The value itself is made plain, as in yaml_str.
  return yaml(s);
}

// A property keeps its words: a code block or tag gets marks here, not another word.
function plainValue(s, names, own) {
  if (liveFences(s, names).length) s = s.replace(/([`~])(?=\1)/g, "$1" + ZW);
  s = s.replace(/<img/g, "<" + ZW + "img"); // no picture belongs in a property
  return defuse(own ? s : dollarsApart(s), names);
}

function yaml(s, names, own = false) { // `own`: a formula in it stays, as it may be the user's
  s = s == null ? "" : noNought(String(s));
  if (/^https?:\/\/[^ \t\r\n]+$/.test(s)) {
    s = s.replace(/</g, "%3C").replace(/`/g, "%60").replace(/!\[/g, "!%5B").replace(/&(#?)(?=(?:lt|0*60|x0*3c);?\\*(?:%|&(?:percnt|#0*37|#x0*25)))/gi, (all, sign) => (sign ? "%26%23" : "%26"));
    const pair = HAS_PAIR.exec(s); // only an address that would act: with "%3A" it is another one for a search by its text
    if (pair && actsDrawn(s.slice(pair.index), names || dataviewNames(""))) s = s.replace(new RegExp(PAIR, "g"), "%3A");
    if (!own && formulas(s).length) s = s.replace(/\$/g, "%24");
  } else s = plainValue(s, names || dataviewNames(""), own);
  return JSON.stringify(s)
    .replace(/[\u0085\u2028\u2029]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"))
    .replace(/`/g, "\\u0060");
}

function mdBlock(s) {
  // Multi-line page text (innerText, JSON-LD, comments): every line escaped,
  // line structure kept. The twin of note_safety.md_block.
  if (s == null) return "";
  return leftOfAnItem(String(s).replace(/\r\n?/g, "\n").replace(/[\u0085\u2028\u2029]/g, "\n")
    .split("\n").map(escapeLine).join("\n").replace(/\$/g, "\\$$"));
}

// ── defuse ── the twin of note_safety.defuse; the reasons are there.
const ZW = "\u200B";
const OWN_BLOCKS = ["query", "base", "mermaid"];
// Every name in HTML that gives a sign of ASCII (nbsp too), each with the sign's number.
const NAMES = ("amp 26 AMP 26 lt 3c LT 3c nvlt 3c gt 3e GT 3e nvgt 3e quot 22 QUOT 22 apos 27 nbsp a0 dollar 24 equals 3d bne 3d grave 60 DiacriticalGrave 60 Tab 9 " +
  "NewLine a excl 21 num 23 percnt 25 lpar 28 rpar 29 ast 2a midast 2a plus 2b comma 2c period 2e sol 2f colon 3a semi 3b quest 3f commat 40 lsqb 5b " +
  "lbrack 5b bsol 5c rsqb 5d rbrack 5d Hat 5e lowbar 5f UnderBar 5f lcub 7b lbrace 7b verbar 7c vert 7c VerticalLine 7c rcub 7d rbrace 7d").split(" ");
const NAMED = Object.create(null);
for (let n = 0; n < NAMES.length; n += 2) NAMED[NAMES[n]] = String.fromCharCode(parseInt(NAMES[n + 1], 16));
const UNKNOWN = "\uE000";
const SP = " \\t\\r\\n\\f\\v\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff";
const entities = (s) => s.replace(/&(?:#x0*([0-9a-f]{1,6})|#0*([0-9]{1,7})|([a-z][a-z0-9]*));?/gi, (all, hex, dec, name) => {
  if (name) return Object.prototype.hasOwnProperty.call(NAMED, name) ? NAMED[name] : UNKNOWN;
  const n = hex ? parseInt(hex, 16) : Number(dec);
  return n > 0 && n <= 0x10ffff && !(n >= 0xd800 && n <= 0xdfff) ? String.fromCodePoint(n) : "";
});
const quoted = (s) => s.replace(/[.*+?^${}()|[\]\\/-]/g, "\\$&");

// The twin of note_safety._plain_markup; the reasons are there.
const ACTIVE = "iframe|frame|frameset|noframes|object|embed|applet|param|form|input|button|select|option|optgroup|datalist|textarea|fieldset|script|noscript|style|link|meta|base|" +
  "title|head|body|html|svg|math|template|slot|portal|webview|dialog|menu|menuitem|marquee|bgsound|image|map|area|canvas|plaintext|xmp|listing|noembed|keygen|isindex";
const TAG_START = "<(?=\\?|!(?!--)|/?(?:" + ACTIVE + ")(?![A-Za-z0-9-]))";
// Any tag, but for an address in angle brackets, the picture and Athena's own comments; in a sample those that act.
const PICTURE = ['<img src="https', "?://[^\"<>` \\t\\r\\n\\f\\v]{0,3000}", '" alt="', "[^\"<>`\\r\\n]{0,3000}", '" width="', "[0-9]{1,4}", '">'] // the one tag Athena writes: only so does Live Preview honor a width
  .map((part, n) => (n % 2 ? part : part.replace(/[a-z]/g, (c) => `[${c}${c.toUpperCase()}]`))).join("");
const OWN_COMMENT = "(?<![^\\r\\n])<!-- [^<>]{0,3000}-->[ \\t]*(?![^\\r\\n])"; // alone on its lines, as Athena's marks and hints are; any other begins raw HTML
const ANY_TAG = new RegExp(TAG_START + "|<(?=/?code(?![A-Za-z0-9-]))|(?!" + OWN_COMMENT + ")<(?=!--)|(?!" + PICTURE + ")<(?=/?[a-zA-Z][^ \\t\\r\\n\\f\\v<>/$\uff04|&;,()\\[\\]\\\\]*[ \\t\\r\\n\\f\\v/>])(?!(?:https?|ftp|mailto):[^ \\t\\r\\n\\f\\v<>]*>|[^ \\t\\r\\n\\f\\v<>@/]+@[^ \\t\\r\\n\\f\\v<>@/]+>)", "gi");
const TAG_IN_CODE = new RegExp(TAG_START + "|<(?=/?(?:code)(?![A-Za-z0-9-]))|<(?=[a-z][^<]*?class)(?=[^<]*?(?:math|&))", "gi");
const SURE_FENCE = /^(`{3,}(?!`)|~{3,}(?!~))[^`\r\n]*$/;
const HIDES_A_FENCE = /%%|\r|\$\$|-->|```|~~~|\\[[\]]|\]:[ \t]*$|<(?:pre|script|style|textarea)(?![a-z0-9-])|<[?!]/i;
const PLAIN_LINE = /^(?:#{1,6} )?[A-Za-z(][^`[\]<\\|$~\ue000-\uf8ff\u{f0000}-\u{10fffd}]*$/u;
function goesOn(line) { // whether a name or an address of a link may still be open at the end of the line
  return line.split("[").length !== line.split("]").length || line.slice(line.lastIndexOf(")") + 1).includes("](")
    || /\]:[ \t]*</.test(line.slice(line.lastIndexOf(">") + 1));
}
function sureCode(text) { // [start, end] of what stands in a code block for certain: note_safety._sure_code says why
  const zones = [];
  if (!text.includes("```") && !text.includes("~~~")) return zones;
  let fence = "", begin = 0, free = true, at = 0;
  for (const line of text.match(/[^\n]*\n|[^\n]+$/g) || []) {
    let e = line.length; // counted back: a pattern would try from every blank in the line
    while (e && (line[e - 1] === "\r" || line[e - 1] === "\n")) e -= 1;
    const bare = line.slice(0, e);
    while (e && line[e - 1] === " ") e -= 1;
    const rest = bare.slice(0, e);
    if (fence) {
      if (rest.startsWith(fence) && [...rest].every((c) => c === fence[0])) { zones.push([begin, at]); fence = ""; free = false; }
      else if (bare.includes("```") || bare.includes("~~~")) return zones; // indented, quoted, longer: it can be the end for Obsidian
    } else {
      const opened = free ? SURE_FENCE.exec(bare) : null;
      if (opened) [fence, begin] = [opened[1], at + line.length];
      else if (/^<!-- (?:(?!--)[^<>])*-->[ \t]*$/.test(bare)) free = false;
      else if (HIDES_A_FENCE.test(bare) || goesOn(bare)) return zones;
      else free = !bare || (free && (/^[ \t]*$/.test(bare) || PLAIN_LINE.test(bare))); // an empty line, or blanks, a heading, plain words behind such: nothing that stands above goes on. HTML does over blanks
    }
    at += line.length;
  }
  return zones;
}
function noTags(text, sure = true) {
  if (!text.includes("<")) return text;
  let out = "", at = 0;
  for (const [a, b] of [...(sure ? sureCode(text) : []), [text.length, text.length]]) {
    out += text.slice(at, a).replace(ANY_TAG, "<" + ZW) + text.slice(a, b).replace(TAG_IN_CODE, "<" + ZW);
    at = b;
  }
  return out;
}
const CLASS = [..."internal-embed"].map((c) => {
  const C = c.toUpperCase(), hex = (x) => x.charCodeAt(0).toString(16);
  return `(?:${c}|[&]?#(?:0*(?:${c.charCodeAt(0)}|${C.charCodeAt(0)})(?![0-9])|x0*(?:${hex(c)}|${hex(C)})(?![0-9a-f]));?)`;
});
const EMBED_CLASS = new RegExp("(" + CLASS.slice(0, 8).join("") + ")(?=" + CLASS.slice(8).join("") + ")", "gi");
const MEDIA = "\\.(?:png|apng|jpe?g|jfif|gif|webp|svg|bmp|tiff?|avif|heic|ico|bin|mp4|webm|ogv|mov|mkv|mp3|wav|m4a|ogg|flac|3gp|pdf)";
const EMBED_OK = new RegExp("!\\[\\[[^\\n\\r|#\\[\\]()<>?\\\\]{1,500}" + MEDIA + "(?=[|#\\]])", "iy");
const IMAGE_OK = new RegExp("[ \\t]*(?:<?(?:https?://|data:image/)|(?:(?!%23|%7c)[^ \\t\\r\\n\\f\\v|#()<>?\\\\&\"']){1,500}" + MEDIA + "(?=[ \\t\\r\\n)#?])" +
  "|<(?:(?!%23|%7c)[^\\n\\r|#<>?\\\\&\"']){1,500}" + MEDIA + "(?=[>#?]))", "iy");

function plainMarkup(text, sure = true) {
  if (!text.includes("<") && !text.includes("![") && text.search(EMBED_CLASS) < 0) return text;
  const fits = (rx, at) => { rx.lastIndex = at; return rx.test(text); };
  text = noTags(text.replace(EMBED_CLASS, "$1" + ZW), sure);
  const signs = text.matchAll(/\\[\s\S]|\]\(?|[[`<]/g);
  let out = "", last = 0, sign = null;
  for (let at = text.indexOf("!["); at >= 0; at = text.indexOf("![", at + 2)) {
    let ok;
    if (text.startsWith("![[", at)) ok = fits(EMBED_OK, at);
    else {
      while (!sign || (sign !== true && (sign.index < at + 2 || sign[0][0] === "\\"))) sign = signs.next().value || true;
      ok = sign !== true && (sign[0] === "]" || (sign[0] === "](" && fits(IMAGE_OK, sign.index + 2)));
    }
    if (!ok) { out += text.slice(last, at + 1) + ZW; last = at + 1; }
  }
  return out + text.slice(last);
}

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

const MERMAIDS = "\ufb02(?=\u00b0)|\u00b6(?=\u00df)"; // how Mermaid writes an entity for itself while it works
const SIGN_OF_ANY = new RegExp("[\\0`<%&#^\\\\]|~~~|!\\[|::|" + MERMAIDS); // a text without one of these, and without a query's sign, is plain
function defuse(text, names, fields = true, sure = true) {
  if (!text || !(SIGN_OF_ANY.test(text) || prefixes(names).some((p) => text.includes(p)))) return text;
  const once = plainMarkup(noTemplater(noNought(text)), sure), done = withoutCode(once, names, fields);
  return done === once ? once : plainMarkup(noTemplater(done), sure);
}

const prefixes = (names) => { const { js, query } = names || dataviewNames(""); return [...js, ...query]; };

function edited(text, edits) {
  let out = "", last = 0;
  for (const [a, b, s] of edits) { out += text.slice(last, a) + s; last = Math.max(last, b); }
  return out + text.slice(last);
}

function withoutCode(text, names, fields) {
  names = names || dataviewNames("");
  text = edited(text, liveFences(text, names));
  text = edited(text, livePieces(text, names, fields));
  return edited(text, liveCode(text, names));
}

function liveFences(text, { words }) {
  const blocks = new RegExp([...words].sort((a, b) => b.length - a.length).map(quoted).concat(["(?<![A-Za-z0-9_])(?:" + OWN_BLOCKS.join("|") + ")(?![A-Za-z0-9_-])"]).join("|"), "gi");
  const has = (s) => { blocks.lastIndex = 0; return blocks.test(s); };
  const fence = (m) => {
    const [whole, ticks, a, tildes, b] = m;
    const run = ticks || tildes, shown = (s) => entities(s).replace(/\\/g, "");
    let info = ticks ? a : b;
    if (!has(shown(info)) && !has(info)) return whole;
    const word = shown(info).replace(/^[ \t{}."']+|[ \t{}."']+$/g, ""), one = word.match(blocks);
    if (one && one[0] === word) return run + /^[ \t{.]*/.exec(info)[0] + "text" + /[ \t}]*$/.exec(info)[0];
    info = info.replace(blocks, (w) => w[0] + ZW + w.slice(1));
    return run + (has(shown(info)) ? "text" : info);
  };
  const out = [];
  for (const m of text.matchAll(/(?<!`)(`{3,})([^\r\n]*)|(?<!~)(~{3,})([^\r\n]*)/g)) {
    const s = fence(m);
    if (s !== m[0]) out.push([m.index, m.index + m[0].length, s]);
  }
  return out;
}

// The twin of note_safety._live_pieces; the reasons are there.
const BL = " \\t\\f\\v\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff";
const LINE = "(?:^|(?<=[\\r\\n]))";
const MARKS = `(?:[>${BL}]|(?:[-*+]|[0-9]+[.)])[${BL}]`;
const LINE_MARKS = MARKS + `|\\[[^\\]\\r\\n]*\\][-+]?[${BL}]|#{1,6}[${BL}])*`;
const CUTS = `(?:%%[${BL}]*|(?<=[^\\r\\n${BL}])(?:[${BL}]{0,3}\\t|[${BL}]{4})[${BL}]*|\\\\|\\^\\[|\\[\\^|\\[\\[|\\|[${BL}]+)`;
const BR = "<[bB][rR](?![A-Za-z0-9-])[^<>\\r\\n]*>"; // in a cell of a table it is a new line
const MAIL = `(?<=[^\\r\\n${BL}])@[\\w.\\[\\]-]+`;
const NEAR = new RegExp(LINE + MARKS + `)*\\[(?:[^\\]\\\\\\r\\n]|\\\\[^\\r\\n]|\\](?!:))*\\]:(?:[${BL}]*(?:[\\r\\n][^]*|$)|[^\\r\\n]*)(?:(?:\\r\\n|\\r|\\n)(?=[^\\r\\n]*[^\\r\\n${BL}])[^\\r\\n]*)*`, "g");
const UNDERLINE = new RegExp(`^[${BL}]*=+[${BL}]*$`);
const OWN_ADDRESS = new RegExp(`^([>${BL}]*\\[(?:[^\\]\\\\\\r\\n]|\\\\[^\\r\\n])*\\]:[${BL}]*)(https?://(?:[^${BL}\\r\\n()<>]|\\([^${BL}\\r\\n()<>]*\\))*)`, "i");
const WEB_ADDRESS = `https?://[^${BL}\\r\\n<>]*`;

// Text that Obsidian may take for code although no plain fence says so (note_safety.py says more): [start, end] of its lines.
const LEAD = new RegExp(`(?:[>${BL}]|[-*+](?=[${BL}])|[0-9]+[.)](?=[${BL}])|\\[[^\\]\\r\\n]\\](?=[${BL}])|\\[\\^[^\\]\\s]+\\]:)*`, "y"), WIDE = new RegExp(`[${BL}]{4}|\\t`);
const PLAIN_FENCE = /^(`{3,}(?!`)|~{3,}(?!~))[^`\r\n]*$/, ONE_PLACE = /^ *(?:(?:[-*+]|[0-9]+[.)]) +(?:\[[^\]]\] )?)?$/; // Live Preview sees a fence behind one mark, not in a quote
// What a mark would break: a link to a note, a link's address, an address.
const LINKED = `${PICTURE}|\\[\\[[^[\\]\\r\\n]*\\]\\]|\\]\\([^\\s()<>]*(?:\\([^\\s()<>]*\\)[^\\s()<>]*)*\\)|(?:(?:https?|ftp|mailto|data|file|obsidian|tel):|www\\.)[^${BL}\\r\\n<>"]*`;
function leftOpen(line) { // whether a line leaves three or more backticks open; in doubt it does: other signs can hide one
  if (!line.includes("```") || /[\\$%<>|[\]]/.test(line)) return line.includes("```");
  let code = 0;
  for (const [run] of line.matchAll(/`+/g)) code = !code ? run.length : run.length === code ? 0 : code;
  return code > 2;
}
function looseLines(text, code = []) { // `code`: gets the lines of the plain fences
  const out = [], bare = (s) => s.replace(new RegExp(`^[${SP}]+`), "").replace(new RegExp(`(?<![${SP}])[${SP}]+$`), "");
  let fence = "", depth = 0, inner = 0, below = false, seen = true, maths = false; // seen: Live Preview sees the fence too
  for (const m of text.matchAll(/[^\r\n]+/g)) {
    const line = m[0];
    LEAD.lastIndex = 0;
    const lead = LEAD.exec(line)[0];
    if (fence) { // it ends with its quote or its list as well
      const own = new RegExp(`^(?: {0,3}>){${depth}}`).exec(line), rest = own && line.slice(own[0].length);
      if (own && (!inner || !bare(rest) || /^ */.exec(rest)[0].length >= inner)) {
        const said = bare(rest);
        code.push([m.index, m.index + line.length]);
        if (said.startsWith(fence) && [...said].every((c) => c === fence[0])) fence = "";
        else if (!seen) out.push([m.index, m.index + line.length]);
        continue;
      }
      fence = "";
      below = below || !seen;
    }
    const wide = WIDE.test(lead), opened = PLAIN_FENCE.exec(line.slice(lead.length));
    if (opened && !wide && !maths) {
      code.push([m.index, m.index + line.length]);
      const behind = lead.slice(lead.lastIndexOf(">") + 1).replace(/\[[^\]]\] /g, ""); // a task's box takes no room
      [fence, depth, inner, seen] = [opened[1], lead.split(">").length - 1, /[^ ]/.test(behind) ? behind.length : 0, ONE_PLACE.test(lead)];
      continue;
    }
    below = below || (opened !== null && maths) || leftOpen(line);
    if ([...line.matchAll(/\${2,}/g)].length % 2) maths = !maths; // open maths hides a fence
    if (wide || below) out.push([m.index, m.index + line.length]);
  }
  return out;
}

// Two colons make a field for Dataview, which it draws once more, also from the note as it is drawn: in a page's text each pair is
// broken, in code too (note_safety.py says more).
const COLON = "(?::|#(?:0*58|x0*3[aA]|colon);|&(?:\\\\*#0*58|\\\\*#[xX]0*3[aA]|colon)(?:\\\\*;)?)"; // in a link's title the backslashes go first
const PAIR = `(${COLON})(?=\\\\*(?:${COLON}|<[/a-zA-Z!?]|%%))`, HAS_PAIR = new RegExp(PAIR), HOST6 = new RegExp(`^https?://(?:[^/?#@${SP}]*@)?\\[[0-9a-f:.%]*\\]`, "i");
function drawn(v) { // what `v` can be when it is read or drawn once more, and again: a field may stand in a field's value
  const said = [v];
  for (let n = 0; ; n++) {
    if (n === 12) { said.push("<%"); break; } // nobody writes that: taken for the worst
    let left = "", at = 0;
    for (let a = v.indexOf("<!--"), b; a >= 0 && (b = v.indexOf("-->", a + 4)) >= 0; a = v.indexOf("<!--", at)) { left += v.slice(at, a); at = b + 3; }
    const was = v;
    v = entities((left + v.slice(at)).replace(/%%[^\r\n]*?%%/g, "").replace(/\\([!-/:-@[-`{-~])/g, "$1"));
    if (v === was) break;
    said.push(v);
  }
  return [...said, ...said.map((x) => x.replace(/\\(["\\])/g, "$1"))];
}
function actsDrawn(said, names) {
  return drawn(said).some((v) => defuse(v, names, false) !== v);
}
function liveColons(text, names) {
  const edits = new Map(), pairs = text.includes(":") || text.includes("&") || text.includes("#") ? [...text.matchAll(new RegExp(PAIR, "g"))] : [];
  if (!pairs.length) return edits;
  const links = [...text.matchAll(new RegExp(LINKED, "g"))].filter((m) => m[0][0] !== "["), begins = links.map((m) => m.index), hosts = new Map();
  let stays = null;
  for (const m of pairs) {
    const at = m.index, end = at + m[0].length;
    const n = firstFrom(begins, at + 1) - 1;
    if (n >= 0 && at < begins[n] + links[n][0].length) {
      // an address in a note's properties is drawn by itself: a changed one is another source
      if (stays === null) stays = "-\ufeff".includes(text[0]) && !noteParts(text)[1] && !actsDrawn(text.slice(at), names);
      if (!hosts.has(n)) hosts.set(n, HOST6.exec(links[n][0])); // asked once for each address, however many colons it has
      const host = hosts.get(n);
      if (!stays && (!host || at >= begins[n] + host[0].length)) edits.set(at, [m[1].length, "%3A"]);
      continue;
    }
    edits.set(end, [0, ZW]);
  }
  return edits;
}
// A block's name (a link to it shows the block alone, with signs cut off its lines), and TeX that builds other text: note_safety.py says more.
const BLOCK_NAME = new RegExp(`\\^(?=[A-Za-z0-9-]+[${BL}]*(?![^\\r\\n]))|(?:(?<!#)|(?<=\\\\#))\\^(?=[A-Za-z0-9-]+[${BL}]*\\|)`, "g");
const TEX = /\\(?=(?:[gex]?def|(?:future)?let|(?:re)?new(?:command|environment)|providecommand|DeclareMathOperator|mmlToken|unicode|char|U|require|(?:re)?newtagform|newcolumntype|Newextarrow|DeclarePairedDelimiter[A-Za-z]*|usepackage|RequirePackage|href|class|cssId|style|data|html[A-Za-z]*|csname|expandafter|catcode)(?![A-Za-z]))/g;
function* codeSigns(text, sign) { // every prefix from a paragraph's first backtick to its last, or to its end if one is left open
  const code = [], signs = new RegExp(`(${LINKED})|(?<!\\u200b)${sign}`, "gi"), empty = new RegExp(`^[>${SP}]*$`);
  looseLines(text, code);
  const fenced = new Set(code.map(([a]) => a));
  let part = [];
  for (const m of text.matchAll(/([^\r\n]*)(?:\r\n|\r|\n|($))/g)) {
    const inCode = fenced.has(m.index), stop = inCode || empty.test(m[1]) || m[2] !== undefined;
    if (!stop || (m[2] !== undefined && !inCode)) part.push([m.index, m.index + m[1].length]);
    if (!stop) continue;
    if (part.length) {
      const from = part[0][0], to = part[part.length - 1][1], ticks = [...text.slice(from, to).matchAll(/`+/g)];
      const first = ticks.length ? from + ticks[0].index : text.length, end = ticks.length && ticks.length % 2 === 0 ? from + ticks[ticks.length - 1].index : to;
      for (const [a, b] of part) {
        if (a >= end || b <= first || UNDERLINE.test(text.slice(a, b))) continue;
        const begin = Math.max(a, first); // only this line: looked for in the whole note, each line would cost all the lines below it
        for (const k of text.slice(begin, b).matchAll(signs)) if (k[1] === undefined && begin + k.index < end && text[begin + k.index - 1] !== ZW) yield begin + k.index;
      }
    }
    part = [];
  }
}

const ITEM = `[${BL}](?:[>${BL}]|\\[\\^[^\\]${SP}]+\\]:)*(?:[-*+]|[0-9]+[.)])(?:[${BL}\\r\\n]|$)`;
// Where a query could begin once Obsidian shows a list's item alone: it takes the item's blanks off every line then, letters and
// marks too. So every sign within reach has as many marks as can go, and one more (note_safety._cut_off says it all).
const MARK_SIGNS = new RegExp(`[${SP}>*+.)0-9#[\\]!xX\u200b-]`);
function cutOff(text, first, sign) {
  const out = [];
  if (!new RegExp("(?:^|(?<=[\\r\\n]))" + ITEM).test(text)) return out;
  const signs = new RegExp(sign, "g"), item = itemStart(), leads = new RegExp(`^[${SP}]*`), deep = new Set();
  let blank = false, at = 0;
  for (const line of text.split("\n")) {
    const lead = leads.exec(line)[0].length;
    if (lead === line.length) { blank = true; at += line.length + 1; continue; }
    if (blank && !lead) deep.clear(); // no list goes on here
    blank = false;
    if (deep.size && first.some((p) => line.includes(p))) {
      const most = Math.max(...deep), wide = []; // how many columns are gone behind each sign
      for (const sign of line) {
        if (wide.length && wide[wide.length - 1] >= most) break;
        const now = (wide.length ? wide[wide.length - 1] : 0) + (sign === "\t" ? 4 : 1);
        for (let k = 0; k < sign.length; k++) wide.push(now + k);
      }
      let row = -2;
      if (lead < most) for (const m of line.matchAll(signs)) {
        let place = m.index;
        const same = row === place - 1 && line.startsWith("==", place - 1); // it stands in the same row of signs
        row = place;
        if (same) continue;
        while (place > 0 && line[place - 1] === "=" && line[m.index] === "=") place -= 1; // of "==" the first has the marks: then the second is out of reach
        let since = place;
        while (since > 0 && line[since - 1] === ZW) since -= 1;
        let run = since;
        while (run > 0 && MARK_SIGNS.test(line[run - 1])) run -= 1;
        if (run > wide.length || (run > 0 && wide[run - 1] > most)) break; // so far no item's blanks reach
        const before = since === 0 ? 0 : wide[Math.min(since, wide.length) - 1], n = Math.max(1, most - before + 1) - (place - since);
        if (n > 0) out.push([at + place, n]);
      }
    }
    for (const m of line.matchAll(item)) {
      const n = m[1].replace(/\t/g, "    ").length;
      if (n <= 60) deep.add(n); else out.push([at + m.index + m[1].length, 1]); // too deep: it would take too many marks
    }
    at += line.length + 1;
  }
  return out;
}
function livePieces(text, { words, js, query }, fields = true) {
  const every = js.filter((p) => p.length > 1), first = [...query, ...js.filter((p) => p.length === 1)];
  const edits = new Map(); // place -> [length, new]
  if (text.includes("$=")) {
    for (const m of text.matchAll(new RegExp(WEB_ADDRESS, "gi"))) {
      for (const d of m[0].matchAll(/(?<=[A-Za-z0-9_&?/=.,~+-])\$(?==)/g)) edits.set(m.index + d.index, [1, "%24"]);
    }
  }
  for (const p of every) {
    for (let at = text.indexOf(p); at >= 0; at = text.indexOf(p, at + 1)) if (!edits.has(at)) edits.set(at + 1, [0, ZW]);
  }
  // Obsidian's own editor is a mode of its editor: a block in that language is a whole note inside the fence (note_safety.py says more).
  if (text.includes("hypermd")) for (const m of text.matchAll(new RegExp(`(${LINKED})|hypermd`, "g"))) if (!m[1]) edits.set(m.index + 1, [0, ZW]);
  for (const m of text.matchAll(new RegExp(MERMAIDS, "g"))) edits.set(m.index + 1, [0, ZW]);
  if (fields) {
    for (const [at, edit] of liveColons(text, { words, js, query })) edits.set(at, edit);
    if (text.includes("^")) for (const m of text.matchAll(BLOCK_NAME)) edits.set(m.index + 1, [0, ZW]);
    if (text.includes("\\")) for (const m of text.matchAll(TEX)) edits.set(m.index + 1, [0, ZW]);
  }
  if (first.some((p) => text.includes(p))) {
    const sign = "(?:" + [...first].sort((x, y) => y.length - x.length || (x < y ? -1 : 1)).map(quoted).join("|") + ")";
    const here = `(?=${sign})${noQuery(first)}`;
    for (const before of [LINE + LINE_MARKS, BR + LINE_MARKS, `(?:${CUTS}|${MAIL})`]) {
      for (const m of text.matchAll(new RegExp(before + here, "g"))) {
        edits.set(m.index + m[0].length, [0, ZW]);
      }
    }
    for (const m of text.includes("]:") ? text.matchAll(NEAR) : []) {
      let at = m.index;
      for (const line of m[0].split(/(\r\n|\r|\n)/)) {
        if (first.some((p) => line.includes(p)) && !UNDERLINE.test(line)) {
          const own = OWN_ADDRESS.exec(line);
          for (const k of line.matchAll(new RegExp(`(${WEB_ADDRESS})|(?<!\\u200b)${sign}`, "gi"))) {
            if (!k[1]) { edits.set(at + k.index, [0, ZW]); continue; }
            const from = own && own[1].length === k.index ? own[0].length : k.index, signs = /\\?([!%*:[\\\]^_|~])=|(?<=["#'()=])=/g, there = line.slice(0, k.index + k[0].length);
            signs.lastIndex = from;
            for (let s = signs.exec(there); s; s = signs.exec(there)) edits.set(at + s.index, [s[0].length, s[1] ? "%" + s[1].charCodeAt(0).toString(16).toUpperCase() + "=" : "%3D"]);
          }
        }
        at += line.length;
      }
    }
    if (fields && text.includes("`")) for (const at of codeSigns(text, sign)) if (!edits.has(at)) edits.set(at, [0, ZW]);
    for (const [at, n] of fields ? cutOff(text, first, sign) : []) if (!(edits.get(at) || [0])[0]) edits.set(at, [0, ZW.repeat(n)]);
    const loose = new RegExp(`(${LINKED})|(?<![A-Za-z0-9_=\\u200b-])${here}`, "gi");
    for (const [a, b] of fields ? looseLines(text) : []) { // a value drawn by itself is no line of a note
      for (const m of text.slice(a, b).matchAll(loose)) if (m[1] === undefined && !edits.has(a + m.index)) edits.set(a + m.index, [0, ZW]);
    }
  }
  const out = [];
  let last = 0;
  for (const [a, [n, s]] of [...edits].sort((x, y) => x[0] - y[0])) if (a >= last) { out.push([a, a + n, s]); last = a + n; }
  return out;
}

// "===" alone on a line is no query, whatever is before it; unless the vault's own prefix is such: then the query is below.
const noQuery = (prefixes) => ([...prefixes].some((p) => p.startsWith("==")) ? "" : `(?!={2,}[${BL}]*(?:[\\r\\n]|$))`);
function liveCode(text, { js, query }) {
  const all = [...js, ...query].sort((x, y) => y.length - x.length || (x < y ? -1 : 1));
  const at = new Set();
  for (const m of text.matchAll(new RegExp("`([" + SP + ">]*)" + noQuery(all) + "(?:" + all.map(quoted).join("|") + ")", "g"))) {
    const q = m[1].indexOf(">");
    if (q < 0 || m[1].slice(0, q).includes("\n")) at.add(m.index + 1 + (m[1].includes("\n") ? m[1].length : 0));
  }

  return [...at].sort((x, y) => x - y).map((p) => [p, p, ZW]);
}

// ── settle ── the twin of note_safety.settle, for safe-write.js; the reasons are there.
const HEAD = /^\ufeff?---[ \t]*(?:\r\n|\r|\n)(?:[\s\S]*?(?:\r\n|\r|\n))??---(?:[ \t]*(?:\r\n|\r|\n|$))?/;
const COMMAND_END = /(?:%|&(?:percnt;|#0*37;?|#x0*25;?))\\*(?:>|&(?:gt|#0*62|#x0*3e);?|&nvgt;)/gi;
const QUOTED = /((?:(?<![^\r\n])|[,[{]|(?<=[ \t\r\n]):|[:?-](?![!&]))[ \t]*(?:[!&](?:<[^<>\s]*>|[^\s,[\]{}]*)[ \t]+){0,3}|(?<=["'\]}]):(?:[!&](?:<(?:[^<>\s"']|["'](?!:[!&"']))*>|(?:[^\s,[\]{}"']|["'](?!:[!&"']))*)[ \t]+){0,3})("(?:[^"\\]|\\[\s\S])*"|'(?:[^']|'')*')(?=[ \t]*(?:[,\]}:#\r\n]|$))/g;
const FOLD = "(?:(?<![ \\t])[ \\t]+)?(?:\\r\\n|\\r|\\n)((?:[ \\t]*(?:\\r\\n|\\r|\\n))*)[ \\t]*";
const YAML_ESCAPE = new RegExp("\\\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|(?:\\r\\n|\\r|\\n)[ \\t]*|([\\s\\S]))|" + FOLD, "g");
const NEXT_KEY = /[\r\n]( *)(?:-[ \t]|[^\s#][^\r\n]*?:(?=[ \t\r\n]|$))/g;

function runsOver(head, m, starts) { // the twin of note_safety._runs_over
  if (!/[\r\n]/.test(m[2])) return false;
  const q = m.index + m[1].length, lineOf = (at) => starts[firstFrom(starts, at + 1) - 1], start = lineOf(q), line = head.slice(start, q);
  let end = start, inBrackets = false;
  while (end) { // the last sign above, but for comments
    while (end && " \t\r\n".includes(head[end - 1])) end -= 1;
    inBrackets = end > 0 && "{[,".includes(head[end - 1]);
    const from = lineOf(Math.max(end - 1, 0)), note = inBrackets ? null : /(?:^|[ \t])#/.exec(head.slice(from, end));
    if (!note) break;
    end = from + note.index;
  }
  const [, blanks, dashes, rest] = /^( *)((?:- +)*)[ \t]*([\s\S]*)$/.exec(line), first = rest.slice(0, 1);
  let within;
  if (!(dashes + rest) || (first && "]},".includes(first)) || inBrackets || (!dashes && first && "!&[{".includes(first))) within = 0; // on a line of its own, or in brackets that an earlier line opens
  else if (!first || "{[!&?".includes(first)) within = blanks.length + (dashes ? dashes.trimEnd().lastIndexOf("-") : 0);
  else within = blanks.length + dashes.length;
  return [...m[2].matchAll(NEXT_KEY)].some((k) => k[1].length <= within);
}

const ONE_MAP = /^\ufeff?---(?:[!&][^ \t\r\n]*(?=[ \t\r\n])|#[^\r\n]*(?=[\r\n])|[ \t\r\n\ufeff])*\{/;
const YAML_SIGNS = { 0: "\0", a: "\x07", b: "\b", t: "\t", n: "\n", v: "\v", f: "\f", r: "\r", e: "\x1b", N: "\x85", _: "\xa0", L: "\u2028", P: "\u2029" };

function noteParts(note) {
  const m = HEAD.exec(note);
  return m ? [m[0], note.slice(m[0].length)] : ["", note];
}

function propertyValue(q) {
  const s = q.slice(1, -1), lines = (more) => "\n".repeat((more.match(/\r\n|\r|\n/g) || []).length) || " ";
  if (q[0] === "'") return s.replace(new RegExp(FOLD, "g"), (all, more) => lines(more)).replace(/''/g, "'");
  return s.replace(YAML_ESCAPE, (all, x, u, U, sign, more) => {
    if (more !== undefined) return lines(more);
    const code = x || u || U;
    if (code) return u ? String.fromCharCode(parseInt(u, 16)) : parseInt(code, 16) <= 0x10ffff ? String.fromCodePoint(parseInt(code, 16)) : "";
    return sign ? (Object.prototype.hasOwnProperty.call(YAML_SIGNS, sign) ? YAML_SIGNS[sign] : sign) : "";
  }).toWellFormed();
}

function plainValues(head, names, may) {
  for (let n = 0; n < 4; n++) { // what looked like a value can hold the first quote of a real one
    const was = head;
    head = quotedValues(was, names, new Map(may));
    if (head === was) return head;
  }
  return flat(head);
}

function quotedValues(head, names, may, live) {
  const lines = !ONE_MAP.test(head), starts = [0, ...[...head.matchAll(/[\r\n]/g)].map((m) => m.index + 1)];
  let out = "", last = 0, at = 0;
  for (;;) {
    QUOTED.lastIndex = at;
    const m = QUOTED.exec(head);
    if (!m) return out + head.slice(last);
    const v = lines && runsOver(head, m, starts) ? "" : propertyValue(m[2]), s = v ? yaml(v, names, true) : "", from = m.index + m[1].length, acts = v && JSON.parse(s) !== v;
    at = acts ? m.index + m[0].length : from + 1;
    if (!acts) continue;
    if (live) live.push(v);
    const k = key(v);
    if ((may.get(k) || 0) > 0) { may.set(k, may.get(k) - 1); continue; }
    out += head.slice(last, from) + s;
    last = at;
  }
}

const NOT_BLANK = /[^\s\x1c-\x1f\x85\ufeff]|\ufeff/; // what Python's strip() leaves
// What may stand before a fence so that it is certain which block it is in (note_safety.py says more).
const ONE_MARK = "(?:[-*+]|[0-9]{1,9}[.)]) {1,4}(?:\\[[^\\]\\n]\\] )?";
const PLAIN_PLACE = new RegExp(`^(?:\\[\\^[^\\]\\s]+\\]: {0,4}| *(?:${ONE_MARK})?)(?:(?:> ?)*>(?: +(?:${ONE_MARK})?)?)?$`), TABBED = /^(\t*)((?:(?:[-*+]|[0-9]{1,9}[.)])(?:\t| {1,4})| {1,4})?)(?:\[[^\]\n]\] )?$/;
// {columns: [columns, whether a mark stands there] for each quote around it and behind the last one, or null behind a tab;
// texts: what a line in the same place may begin with instead}; null where it isn't plain.
function linePlace(before) {
  if (before.includes("\t")) {
    const m = TABBED.exec(before);
    if (!m) return /^\t+(?:> ?)+$/.test(before) ? { columns: null, texts: [before] } : null;
    const [, tabs, more] = m;
    return { columns: null, texts: more.endsWith("\t") ? [tabs + "\t"] : [tabs + " ".repeat(more.length), ...(/[^ ]/.test(more) ? [tabs + "\t"] : [])] };
  }
  if (!PLAIN_PLACE.test(before)) return null;
  before = before.replace(/^\[\^[^\]\s]+\]: */, "-   ").replace(/(?<= )\[[^\]\n]\] /g, "");
  const columns = before.split(">").map((part) => [part.length, /[^ ]/.test(part)]);
  return { columns, texts: columns.length === 1 && columns[0][1] && columns[0][0] <= 4 ? ["\t"] : [] };
}
const leastIn = (columns) => columns.map(([width, mark]) => (mark || width > 1 ? width : 0)); // one blank belongs to a quote
const widthsOf = (before) => before.split(">").map((part) => part.length);
function closesAt({ columns, texts }, before) { // whether a fence behind `before` would end the block for certain
  if (texts.includes(before)) return true;
  if (!columns || /[^ >]/.test(before)) return false;
  const least = leastIn(columns), widths = widthsOf(before);
  return widths.length === columns.length && widths.every((width, n) => least[n] <= width && width <= (columns[n][1] ? least[n] + 3 : least[n] || (n ? 4 : 3)));
}
function within({ columns, texts }, line) { // whether a line stands in the same quotes and lists for certain; an empty one ends no list, but a quote
  if (texts.some((t) => line.startsWith(t) || (t.includes(">") && line.replace(/\r+$/, "") === t.replace(/ +$/, "")))) return true;
  if (!columns) return !texts[0].includes(">") && !/[^ \r]/.test(line);
  const before = /^[ >]*/.exec(line)[0], widths = widthsOf(before), least = leastIn(columns);
  if (!/[^\r]/.test(line.slice(before.length)) && widths.length === least.length) widths[widths.length - 1] = least[least.length - 1];
  return widths.length >= least.length && least.every((w, n) => widths[n] >= w);
}
// Where a fence is text, and the next one begins a block. (With "m", "^" and "$" would stand at U+2028 too.)
const HTML_LINE = /(?<![^\n])(?:[ \t>*+.)0-9-]|\[[^\]\n]\]|\[\^[^\]\s]+\]:)*</g, OPEN_BRACKET = /\[(?:\\[^\n]|[^[\]\\\n])*\\?(?![^\n])/g, NO_LIST_BELOW = /\[\^|(?<![0-9])(?!1[.)])[0-9]+[.)]/;
const LONG = [[/<!--/g, /-->/g], [/<(?:pre|script|style|textarea)/gi, /<\/(?:pre|script|style|textarea)>/gi], [/<\?/g, /\?>/g], [/<!\[/g, /\]\]>/g]], DECLARATION = /<![a-z]/gi;
function unclosed(begin, text) { // the first place where something begins that no ">" ends on its line: it goes on to a later one
  let shut = -1, line = -1;
  for (const m of text.matchAll(begin)) {
    const at = m.index + m[0].length;
    if (shut < at) shut = text.indexOf(">", at);
    if (line < at) { line = text.indexOf("\n", at); if (line < 0) line = text.length; }
    if (shut < 0 || shut > line) return m.index;
  }
  return text.length;
}

function longEnds(text) { // a test: whether something that begins before `a` ends in text.slice(a, b)
  const next = (x, at) => { x.lastIndex = at; return x.exec(text); };
  const spans = LONG.map(([begin, end]) => {
    const starts = [], ends = [];
    for (let m = next(begin, 0); m;) {
      const e = next(end, m.index + m[0].length);
      starts.push(m.index);
      ends.push(e ? e.index : text.length + 1);
      m = e && next(begin, e.index + e[0].length);
    }
    return [starts, ends];
  });
  const pairs = [/\${2,}/g, /%{2,}/g].map((sign) => { // two on a line are a pair
    const every = [...text.matchAll(sign)].map((m) => m.index);
    let single = -1;
    for (let k = 0; k < every.length && single < 0;) {
      const line = text.indexOf("\n", every[k]), n = firstFrom(every, line >= 0 ? line : text.length);
      if ((n - k) % 2) single = every[k];
      k = n;
    }
    return [every, single];
  }), declared = unclosed(DECLARATION, text);
  return (a, b) => declared < a || spans.some(([starts, ends]) => { const k = firstFrom(starts, a) - 1; return k >= 0 && a <= ends[k] && ends[k] < b; })
    || pairs.some(([every, single]) => single >= 0 && single < a && firstFrom(every, a) < firstFrom(every, b));
}

const BLANK_END = /(?<![\s\x1c-\x1f\x85])[\s\x1c-\x1f\x85]+$/; // what Python's rstrip() takes

function firstFrom(sorted, a) { // the place of the first number that isn't below `a`
  let lo = 0, hi = sorted.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (sorted[mid] < a) lo = mid + 1; else hi = mid; }
  return lo;
}

// HTML that Obsidian takes as a block up to the next empty line: a fence in it is text.
const HTML_BLOCK = new RegExp(`(?<=^|\\n)(?:[ \\t>*+.)0-9-]|\\[[^\\]\\n]\\]|\\[\\^[^\\]${SP}]+\\]:)*</?(?:(?!(?:a|abbr|audio|b|bdi|bdo|big|br|button|cite|code|data|del|dfn|em|font|i|img|ins|kbd|label|mark|nobr|picture|q|ruby|s|samp|small|span|strike|strong|sub|sup|time|tt|u|var|video|wbr)(?![a-z0-9-]))[a-z]|[a-z](?:"[^"\\n]*"|'[^'\\n]*'|[^<>"'\\n])*>[ \\t]*(?![^\\n]))`, "i");
// What may stand between `<code>` and a query in it, and another tag in the paragraph.
const CODE_GAP = new RegExp(`(?:<[^<>]*>|[>*_~\`\\\\${SP}]|&(?:nbsp|Tab|NewLine);)*`, "y"), OTHER_TAG = /<\/?(?!code|https?:|[^ <>]*@)[a-z]/i;
// HTML that goes on over empty lines, at the start of a line: a word about `<script>` in a sentence opens nothing.
const RAW = new RegExp(`(?<=^|\\n)((?:[ \\t>*+.)0-9-]|\\[[^\\]\\n]\\]|\\[\\^[^\\]${SP}]+\\]:)*)<(?:(pre|script|style|textarea)(?![a-z0-9-])|(\\?)|(!\\[CDATA\\[))`, "gi");
function spans(text, names, zones = true) {
  if (defuse(text, names) === text && (zones || !text.includes("<"))) return [];
  text = noNought(text).replace(/\r(?!\n)/g, "\n");
  const ahead = new Map(); // each sign's next place: looked for once, however many pieces lack it
  const find = (e, at) => {
    let [since, k] = ahead.get(e) || [0, -2];
    if (k === -2 || at < since || (k >= 0 && k < at)) { k = text.indexOf(e, at); ahead.set(e, [at, k]); }
    return k;
  };
  const behind = new Map(); // and its last place before one, for places that only go forward
  const back = (e, at) => {
    let [since, k] = behind.get(e) || [0, -1];
    if (at < since) { since = 0; k = -1; }
    const near = text.slice(since, at).lastIndexOf(e);
    if (near >= 0) k = since + near;
    behind.set(e, [at, k]);
    return k;
  };
  const until = (at, ...ends) => {
    const found = ends.map((e) => [find(e, at), e.length]).filter(([k]) => k >= 0).map(([k, n]) => k + n), line = find("\n", at);
    return found.length ? Math.min(...found) : line >= 0 ? line : text.length;
  };
  // What ends a paragraph: a line of blanks, but not one with a tab. Open HTML and a link's name go on over blanks too.
  const [blank, empty, maybe] = [/\n(?=[ >]*\r?\n)/g, /\n(?=\r?\n)/g, /\n(?=[ \t>\r]*\n)/g].map((x) => [...text.matchAll(x)].map((m) => m.index));
  const raw = []; // from where to where HTML is open that goes on over empty lines
  // Whether what is open at `at` can reach as far as `stop`: over an empty line only where such HTML may be open. Else its piece
  // is its line, and a line that is added below changes nothing of the user's.
  const goesOnTo = (at, stop, html = true) => { const j = firstFrom(empty, at); return j === empty.length || stop <= empty[j] || (html && inRaw(at)); };
  const inRaw = (at) => { const k = firstFrom(rawFrom, at); return k > 0 && at < raw[k - 1][1]; };
  const lineEnd = (at) => { const k = find("\n", at); return k < 0 ? text.length : k; };
  const ticks = new Map();
  for (const m of text.matchAll(/`+/g)) { if (!ticks.has(m[0].length)) ticks.set(m[0].length, []); ticks.get(m[0].length).push(m.index); }
  const sample = (tick, a) => { // from its first backtick, with every one that touches it
    const k = firstFrom(blank, a), last = tick;
    while (tick > 0 && text[tick - 1] === "`") tick -= 1;
    const many = last + 1 - tick;
    let end;
    const same = ticks.get(many) || [], n = firstFrom(same, a); // it ends at as many as it began with
    end = n < same.length ? same[n] + many : text.length;
    if (k < blank.length) end = Math.min(end, blank[k]);
    while (text[end - 1] === "`" && text[end] === "`") end += 1;
    return [tick, end];
  };
  const fences = [...text.matchAll(/(?<![^\n])((?:[ \t>*+.)0-9-]|\[[^\]\n]\][ \t]|\[\^[^\]\s]+\]:)*)(`{3,}(?=[^`\n]*(?![^\n]))|~{3,})([^\n]*)/g)], fenceEnds = fences.map((m) => m.index + m[0].length), places = fences.map((m) => linePlace(m[1])), known = new Map();
  const mayClose = (k, n) => { const sign = fences[k][2], m = fences[n]; return m[2][0] === sign[0] && m[2].length >= sign.length && /^[ \t\r]*$/.test(m[3]); };
  const closing = (k) => { // the fence that ends the block which this one may open, for certain; none: 0
    if (!known.has(k)) {
      known.set(k, 0);
      for (let n = k + 1; places[k] !== null && n < Math.min(k + 60, fences.length); n++) if (mayClose(k, n) && closesAt(places[k], fences[n][1])) {
        if (text.slice(fenceEnds[k] + 1, fences[n].index).split("\n").slice(0, -1).every((x) => within(places[k], x))) known.set(k, n); // Obsidian is generous with a line further out
        break;
      }
    }
    return known.get(k);
  };
  const fenced = (k) => (closing(k) ? fences[closing(k)].index : text.length); // where it ends for certain; in doubt it goes on
  let sure = fences.map(() => false), isText = () => false;
  if (fences.length > 1) {
    const at = (x) => [...text.matchAll(x)].map((m) => m.index), html = at(HTML_LINE), brackets = at(OPEN_BRACKET), linkName = new RegExp(`\\]:[>${SP}]*`, "g");
    const openAddress = unclosed(new RegExp(`\\]:[>${SP}]*<`, "g"), text);
    const openAbove = (a) => { const j = firstFrom(empty, a) - 1; return firstFrom(brackets, (j >= 0 ? empty[j] : -1) + 1) !== firstFrom(brackets, a); };
    const links = [...text.matchAll(linkName)].filter((m) => openAbove(m.index) || !/\n[ \t>*+.)0-9-]*\[\^[^[\]\s]+$/.test((m.index <= 200 ? "\n" : "") + text.slice(Math.max(0, m.index - 200), m.index))); // "[^1]:" at a line's start is a footnote
    const names = links.map((m) => m.index), nameEnds = links.map((m) => m.index + m[0].length), endsIn = longEnds(text);
    isText = (k, n) => { // whether the fence `k` may be text, so that `n` begins a block instead of ending one
      const [a, b, info] = [fences[k].index, fences[n].index, fences[k][3]], j = firstFrom(empty, a - 1) - 1, since = j >= 0 ? empty[j] : -1, end = Math.max(a - 1, 0);
      const between = (x) => firstFrom(x, since + 1) < firstFrom(x, a), name = firstFrom(names, a) - 1, above = text.slice(end ? text.lastIndexOf("\n", end - 1) + 1 : 0, end), before = fences[k][1];
      const deep = /[^ >]/.test(above) || above.split(">").length > before.split(">").length, blanks = new RegExp(`[>${SP}]*`, "y"); // a deeper quote's empty line ends no more than that quote
      blanks.lastIndex = since + 1;
      blanks.exec(text);
      return (between(html) && firstFrom(maybe, fenceEnds[k]) < firstFrom(maybe, b - 1)) || (name >= 0 && (nameEnds[name] > since || (blanks.lastIndex < a && "\"'(<".includes(text[blanks.lastIndex])))) // its address or title comes later
        || (brackets.length > 0 && brackets[0] < a && text.slice(a, b).includes("]:"))
        || openAddress < a || (before.startsWith(" ") && fences[n][1].includes("\t")) // Obsidian takes the item's columns away, and the whole tab
        || info.includes("|") || (deep && NO_LIST_BELOW.test(before)) || endsIn(a, b);
    };
    sure = fences.map(() => false); // which fences end a block for certain, so that they open none
    let k = 0, from = 0, free = true; // free: no block is open here, for certain
    while (k + 1 < fences.length) {
      free = free && !/```|~~~/.test(text.slice(from, fences[k].index));
      const n = closing(k), inside = () => { for (let x = k + 1; x < n; x++) if (mayClose(k, x)) return true; return false; };
      if (n && ((free && !inside()) || (n === k + 1 && NOT_BLANK.test(fences[k][3]))) && !isText(k, n)) { sure[n] = true; from = fenceEnds[n]; k = n + 1; } else { free = false; k += 1; }
    }
  }
  const surely = text.includes("<") ? sureCode(text) : [], surelyFrom = surely.map(([a]) => a);
  const beginsBlock = new Map();
  const inBlock = (a, b) => { // whether this stands in a code block: in what surely is one, or in what a fence surely closes
    const k = firstFrom(surelyFrom, b + 1), n = firstFrom(fenceEnds, a) - 1;
    return Boolean((k && b <= surely[k - 1][1]) || (n >= 0 && !sure[n] && closing(n) && fences[closing(n)].index >= b && opens(n)));
  };
  const opens = (n) => { // whether this fence begins a block: not where it is text to Obsidian, as below a tag up to the next empty line
    if (!beginsBlock.has(n)) {
      const a = fences[n].index, j = firstFrom(empty, a) - 1;
      const k = raw.findLastIndex(([x]) => x < a);
      beginsBlock.set(n, !((k >= 0 && a < raw[k][1]) || isText(n, closing(n)) || HTML_BLOCK.test(text.slice(j >= 0 ? empty[j] + 1 : 0, a))));
    }
    return beginsBlock.get(n);
  };
  if (text.includes("<")) for (const m of text.matchAll(RAW)) {
    const at = m.index + m[1].length;
    if (inBlock(m.index, m.index + m[0].length)) continue; // in a code block it opens nothing
    if (raw.length && m.index < raw[raw.length - 1][1]) continue;
    const shut = m[2] ? /<\/(?:pre|script|style|textarea)>/gi : m[3] ? /\?>/g : /\]\]>/g;
    shut.lastIndex = m.index + m[0].length;
    const end = shut.exec(text);
    raw.push([at, end ? end.index + end[0].length : text.length + 1]);
  }
  const rawFrom = raw.map(([a]) => a);
  const run = [0, 0]; // the last indented block
  const indented = /(?:[ \t>]|[-*+](?=[ \t])|[0-9]+[.)](?=[ \t])|\[[^\]\n]\](?=[ \t])|\[\^[^\]\s]+\]:)*?(?: {4}|\t)/y, whole = /[^\n]*(?:\n|$)(?:[ \t>]*(?: {4}|\t)[^\n]*(?:\n|$)|[ \t>]*\r?\n)*/y;
  const asked = [-1, 0], content = new Map(), tagEnds = [...text.matchAll(/<\/(?:code|pre)[ \t]*>/gi)].map((m) => m.index + m[0].length), codeEnds = [...text.matchAll(/<\/code[ \t]*>/gi)].map((m) => m.index + m[0].length), blankOrQuote = new RegExp(`[>${SP}]*`, "y");
  const block = (line, end) => { // looked for once per line
    if (asked[0] !== line) { asked[0] = line; asked[1] = blockEnd(line, 0); }
    return Math.max(end, asked[1]);
  };
  const blockEnd = (line, end) => { // the end of the code block that begins at this line, else the line's
    indented.lastIndex = whole.lastIndex = line;
    if (!(run[0] <= line && line < run[1]) && indented.test(text)) { run[0] = line; run[1] = line + whole.exec(text)[0].replace(BLANK_END, "").length; }
    if (run[0] <= line && line < run[1]) end = Math.max(end, run[1]); // and it can be the first line in a fence as well
    const k = firstFrom(fenceEnds, line + 1) - 1;
    if (k >= 0 && !content.has(k)) { blankOrQuote.lastIndex = fenceEnds[k]; blankOrQuote.exec(text); content.set(k, blankOrQuote.lastIndex); }
    if (k < 0 || content.get(k) < line || sure[k]) return end;
    return Math.max(end, fenced(k));
  };
  const out = [];
  let end = true; // looked for once for all the signs before it
  for (const m of text.matchAll(TEMPLATER)) {
    if (m[1] + ZW + m[2] === m[0]) continue;
    const from = COMMAND_END.lastIndex = m.index + m[0].length;
    if (end && (end === true || end.index < from)) end = COMMAND_END.exec(text);
    let line = m[2][0] === "<" ? until(from, ">") : -1; // only a tag behind it: no command for certain, its end will do
    if (line > 0 && !goesOnTo(m.index, line, false)) line = lineEnd(from);
    let stop = line >= 0 ? line : end ? end.index + end[0].length : lineEnd(from);
    if (line < 0 && m[0] !== "<%" && !goesOnTo(m.index, stop)) stop = lineEnd(from); // "<%" is read in the file's text, any other in the text as drawn
    out.push([m.index, stop]);
  }
  let i = 0, inTags = [];
  const htmlFrom = new Map(); // whether a paragraph has another tag
  let gap = [0, 0]; // the last row of what may stand before a query
  const tagStart = new RegExp(`^(?:${TAG_START})`, "i");
  for (const ch of plainMarkup(text, zones)) {
    if (text.startsWith(ch, i)) { i += ch.length; continue; }
    if (text.startsWith("![", i - 1)) { const stop = text.startsWith("![[", i - 1) ? until(i, "]]") : until(i, ")"); out.push([i - 1, goesOnTo(i, stop, false) ? stop : lineEnd(i)]); }
    else {
      const start = Math.max(back("<", i), back("\n", i) + 1); // the class can stand in no tag at all
      let stop = Math.max(i, until(i, ">"));
      const quoted = i === start + 1 && ["\"", "'"].some((q) => { const k = find(q, start); return k >= 0 && k < stop; }) && tagStart.test(text.slice(start, start + 40));
      const quote = quoted ? /=[ \t\r\n]*(?:(")[^"]*|(')[^']*)$/.exec(text.slice(Math.max(start, stop - 3000), Math.max(start, stop - 1))) : null;
      let shut = quote ? find(quote[1] || quote[2], stop) : -1;
      if (shut >= 0) shut = find(">", shut);
      const reaches = goesOnTo(start, stop) && text[stop - 1] === ">";
      if (shut >= 0) stop = shut + 1; // this ">" stands in a value
      else if (!reaches) stop = Math.max(i, lineEnd(start)); // no ">" in its paragraph (`<?php`)
      else if (/^<(?:code|pre)[ \t\r\n\f/>]/i.test(text.slice(start, start + 6))) { // with what it holds, up to its end or an empty line
        const begin = stop, k = firstFrom(tagEnds, stop), j = firstFrom(blank, stop);
        stop = Math.max(stop, Math.min(k < tagEnds.length ? tagEnds[k] : text.length, j < blank.length ? blank[j] : text.length));
        // A query in it that has no end in its paragraph: where another tag is open as well, a browser puts all below into it.
        const e = firstFrom(codeEnds, begin), far = e < codeEnds.length ? codeEnds[e] : text.length;
        const sampled = text[start - 1] === "`" && text[begin] === "`"; // words about the tag
        if (far > stop && text.slice(start + 1, start + 5).toLowerCase() === "code" && !sampled && !inBlock(start, begin)) {
          const n = firstFrom(empty, start), starts = [...names.js, ...names.query];
          if (!htmlFrom.has(n)) {
            const since = n ? empty[n - 1] + 1 : 0, ends = n < empty.length ? empty[n] : text.length;
            htmlFrom.set(n, OTHER_TAG.test(text.slice(since, ends)) || HTML_BLOCK.test(text.slice(since, Math.max(since, back("\n", start)))));
          }
          if (!(gap[0] <= begin && begin < gap[1])) { CODE_GAP.lastIndex = begin; gap = [begin, begin + CODE_GAP.exec(text)[0].length]; }
          const first = gap[1], alone = start === back("\n", start) + 1 && begin === lineEnd(start);
          const below = first > (n < empty.length ? empty[n] : text.length); // it begins in the next paragraph: the element is still open there
          if (((htmlFrom.get(n) || below) && (starts.some((p) => text.startsWith(p, first)) || /^&(?:#|equals|dollar|bne)/.test(text.slice(first, first + 8))) )
            || ((alone || inRaw(start)) && starts.some((p) => { const at = find(p, start); return at >= 0 && at < far; }))) stop = far;
        }
      }
      const line = find("\n", start);
      if (i === start + 1 && line >= 0 && !tagStart.test(text.slice(start, start + 40)) && !/^<(?:code|pre)[ \t\r\n\f/>]/i.test(text.slice(start, start + 6))) stop = Math.min(stop, line); // one that only shows something: a ">" in what is added below is none of its
      out.push([start, stop]);
      if (line < 0 || line >= stop) inTags.push([start, stop]); // over lines it may be none
    }
  }
  const anyMarks = new RegExp(`(?:[>*+.)0-9${SP}-]|\\[[^\\]\\n]\\]|\\[\\^[^\\]\\s]+\\]:)*`, "y");
  const closers = {};
  for (const sign of "`~") {
    const all = fences.filter((m) => m[2][0] === sign && /^[ \t\r]*$/.test(m[3])).map((m) => [m.index + m[1].length, m[2].length, m.index + m[0].length]);
    closers[sign] = { all, froms: all.map(([x]) => x) };
  }
  for (const [a, b] of liveFences(text, names)) {
    const begin = back("\n", a) + 1;
    anyMarks.lastIndex = begin;
    anyMarks.exec(text);
    if (anyMarks.lastIndex < a || (text[a] === "`" && text.slice(a, lineEnd(b)).replace(/^`+/, "").includes("`"))) { out.push([begin, lineEnd(b)]); continue; } // words about a block: none can open here
    const size = /^(`+|~+)/.exec(text.slice(a, b))[0].length, here = closers[text[a]], k = here.froms.length ? firstFrom(here.froms, b) : 0;
    const shut = here.all.slice(k, k + 60).find((x) => x[1] >= size); // a line that closes it, not the same signs somewhere
    out.push([back("\n", a) + 1, shut ? shut[2] : text.length]);
  }
  const first = names.js.map((p) => p[0]), marks = [-1, 0];
  const lines = new Set(), behindTick = new RegExp(`[${SP}>$]*`, "y");
  const begins = (line, a) => { // only a sign can begin a query
    if (marks[0] !== line) { anyMarks.lastIndex = line; anyMarks.exec(text); marks[0] = line; marks[1] = anyMarks.lastIndex; }
    return a <= marks[1] || (a === marks[1] + 1 && first.includes(text[marks[1]]));
  };
  let seen = -1, other = 0; // a backtick, and where the first sign behind it stands that isn't blank, ">" or "$"
  inTags = joined(inTags.sort((x, y) => x[0] - y[0] || x[1] - y[1]));
  const tagStarts = inTags.map(([a]) => a);
  for (const [a, b] of livePieces(text, names)) {
    const t = firstFrom(tagStarts, a) - 1;
    if (t >= 0 && a < inTags[t][1]) continue; // it stands in a tag, and belongs to that
    const tick = back("`", a), line = back("\n", a) + 1;
    if (tick >= line && tick !== seen) { seen = tick; behindTick.lastIndex = tick + 1; behindTick.exec(text); other = behindTick.lastIndex; }
    if (tick >= line && other >= a) out.push(sample(tick, a));
    else { const end = find("\n", b); const stop = end < 0 ? text.length : end; out.push([line, begins(line, a) ? block(line, stop) : stop]); lines.add(a).add(a - 1); }
  }
  const stillOpen = (tick, a) => { // whether this backtick opens a code sample that goes on to the line of `a`: one by itself, with no partner above it
    const k = firstFrom(blank, a), singles = ticks.get(1) || [], n = firstFrom(singles, tick), since = k ? blank[k - 1] : -1;
    return singles[n] === tick && tick > since && (n - firstFrom(singles, since)) % 2 === 0;
  };
  for (const [a] of liveCode(text, names)) {
    const tick = text.lastIndexOf("`", a - 1);
    if (!lines.has(a) || text[a - 1] === "`" || stillOpen(tick, a)) out.push(sample(tick, a)); // else below a backtick, and a line of its own
  }
  const order = (x, y) => x[0] - y[0] || x[1] - y[1], byEnd = new Map();
  for (const [a, b] of out.sort(order)) {
    const at = byEnd.get(b);
    if (!at) byEnd.set(b, [a]);
    else if (at[at.length - 1] !== a) at.push(a);
  }
  return [...byEnd].flatMap(([b, at]) => (at.length <= 20 ? at : [at[0], ...at.slice(-19)]).map((a) => [a, b])).sort((x, y) => x[0] - y[0] || y[1] - x[1]);
}

const key = (piece) => piece.replace(/\r\n?/g, "\n").replace(/\n+$/, "");
const ends = (piece) => piece.startsWith("</");

function activePieces(note, names, sure = true) { // `sure`: false for what is the user's, the tags in their code count too (note_safety.active_pieces)
  names = names || dataviewNames("");
  const all = new Map(), add = (piece) => { const p = key(piece); all.set(p, (all.get(p) || 0) + 1); };
  const [head, body] = noteParts(note), live = [];
  for (const t of [head, body]) for (const [a, b] of spans(t, names, sure)) add(t.slice(a, b));
  quotedValues(head, names, new Map(), live);
  live.forEach(add);
  for (const p of all.keys()) if (ends(p)) all.set(p, 1);
  return all;
}

const FLAT = new RegExp("[<`~%&$=!]|:(?=:)|\\](?=\\()|#(?=x?[0-9a-zA-Z]+;)|\\\\(?:x[0-9a-fA-F]{2}|u(?![dD][89a-fA-F])[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})|" + TEX.source + "|" + BLOCK_NAME.source, "gm");
const flat = (text) => text.replace(FLAT, (sign) => (sign === "=" ? ZW : "") + sign + ZW);

function allPlain(text, names, sure = true) {
  let done = text;
  for (let n = 0; n < 4; n++) {
    const was = done;
    done = defuse(was, names, true, sure);
    if (done === was) return done;
  }
  return defuse(done, names, true, sure) === done ? done : flat(text);
}

function joined(pieces) { // pieces that overlap stay as one
  const stay = [];
  for (const [a, b] of pieces) {
    const last = stay[stay.length - 1];
    if (last && a < last[1]) last[1] = Math.max(b, last[1]);
    else stay.push([a, b]);
  }
  return stay;
}

function withPieces(text, stay, marks, hold, names) {
  let kept = "", last = 0;
  const whole = stay;
  stay = whole.map(([a, b]) => { while (b > a && "\r\n".includes(text[b - 1])) b -= 1; return [a, b]; }); // a line end stays outside: what stands on the next line must begin it
  stay.forEach(([a, b], n) => { kept += text.slice(last, a) + hold + n + hold + (marks.has(whole[n][1]) ? ZW : ""); last = b; });
  // Without zones: the pieces put aside are out of sight here, so what is surely code can't be told.
  const done = allPlain(kept + text.slice(last), names, !stay.length), places = [];
  let made = "";
  last = 0;
  for (const m of done.matchAll(new RegExp(hold + "([0-9]+)" + hold, "gu"))) {
    const [a, b] = stay[Number(m[1])];
    made += done.slice(last, m.index);
    places.push([made.length, made.length + b - a]);
    made += text.slice(a, b);
    last = m.index + m[0].length;
  }
  made += done.slice(last);
  // What stands above or in a text decides too: a link's definition, a code tag.
  const both = beside(made, places, livePieces(made, names));
  return beside(...both, liveCode(both[0], names));
}

function beside(made, places, edits) {
  let out = "", k = 0, by = 0, last = 0;
  const moved = [];
  const pass = (at) => { while (k < places.length && places[k][1] <= at) { moved.push([places[k][0] + by, places[k][1] + by]); k += 1; } };
  for (const [a, b, s] of edits) {
    pass(a);
    if (a < last || (k < places.length && (places[k][0] <= a || places[k][0] < b))) continue;
    out += made.slice(last, a) + s;
    by += s.length - (b - a);
    last = b;
  }
  pass(Infinity);
  return [out + made.slice(last), moved];
}

const LINE_END = /\r\n|\r|\n/g;
/** `note` as it may be written; `was` is the text it changes ("" for a new note). */
const withoutEnd = (text, all) => { // the pieces without a line end at their own end: a line of the user's has none either
  const ends_ = new Map();
  return all.map(([a, b]) => { if (!ends_.has(b)) { let e = b; while (e > 0 && b - e < 9999 && (text[e - 1] === "\n" || text[e - 1] === "\r")) e -= 1; ends_.set(b, e); } return [a, Math.max(a, ends_.get(b))]; });
};
function sameLines(body, was) { // [start, end] of the lines of `body` that stand in `was` too, in the same order: note_safety._same_lines
  const text = body.split(LINE_END), begins = [0, ...[...body.matchAll(LINE_END)].map((m) => m.index + m[0].length)], used = text.map(() => false), runs = [];
  const count = (list) => { const m = new Map(); for (const x of list) m.set(x, (m.get(x) || 0) + 1); return m; };
  if (was) {
    let lines = noteParts(was)[1].split(LINE_END);
    const often = count(text), here = count(lines), there = new Map(lines.map((x, k) => [x, k])), most = Math.min(lines.length, text.length);
    let n = 0, last = -1, tail = 0, head = 0;
    while (tail < most && lines[lines.length - 1 - tail] === text[text.length - 1 - tail]) tail += 1;
    while (head < most && lines[head] === text[head]) head += 1;
    if (tail > head && !("\n" + text.slice(0, text.length - tail).join("\n") + "\n").includes("\n" + text.slice(text.length - tail).join("\n") + "\n")) {
      // What is new stands above: the lines at the end are the user's, not their likes further up (unless all of them are there too).
      used.fill(true, text.length - tail);
      lines = lines.slice(0, lines.length - tail);
    }
    text.forEach((line, k) => {
      if (used[k]) return;
      while (n < lines.length && !often.has(lines[n])) n += 1; // one that the command changed or took out
      if (!(n < lines.length && line === lines[n])) {
        if (often.get(line) !== 1 || here.get(line) !== 1 || there.get(line) < n || there.get(line) >= lines.length) return;
        n = there.get(line); // it can be no other: go on from there, and take what stands above it
        for (let up = 1; k - up > last && n - up >= 0 && !used[k - up] && text[k - up] === lines[n - up]; up++) used[k - up] = true;
      }
      used[k] = true; last = k; n += 1;
    });
  }
  used.forEach((one, k) => {
    if (text[k].includes("\0")) used[k] = false; // that sign goes in any case
    if (!used[k]) return;
    const end = begins[k] + text[k].length;
    if (runs.length && k && used[k - 1]) runs[runs.length - 1][1] = end; else runs.push([begins[k], end]);
  });
  return runs.filter(([a, b]) => b > a);
}
function wholeLines(mine, open, text) { // `mine` without the lines that a piece runs into or out of: something open there meets what is new
  const out = [], firsts = mine.map(([a]) => a), ends_ = mine.map(([, b]) => b), taken = [];
  for (const [x, y] of open) {
    const k = firstFrom(ends_, x + 1), n = firstFrom(firsts, y);
    if (n > k && !(n === k + 1 && firsts[k] <= x && y <= ends_[k])) {
      const rest = /\r\n|\r|\n/g; // whole lines
      rest.lastIndex = y;
      const m = rest.exec(text);
      taken.push([x ? Math.max(text.lastIndexOf("\n", x - 1), text.lastIndexOf("\r", x - 1)) + 1 : 0, m ? m.index + m[0].length : text.length]);
    }
  }
  const cut = joined(taken.sort((p, q) => p[0] - q[0] || p[1] - q[1])), cuts = cut.map(([x]) => x);
  for (const [from, b] of mine) {
    let a = from;
    for (const [x, y] of cut.slice(Math.max(firstFrom(cuts, a) - 1, 0), firstFrom(cuts, b))) if (y > a) { if (x > a) out.push([a, text.slice(x - 2, x) === "\r\n" ? x - 2 : x - 1]); a = y; }
    if (b > a) out.push([a, b]);
  }
  return out;
}
function putBack(text, done, places, groups, mine) { // [`done` with the lines `mine` as they were, the places in it, where these lines are now]: note_safety._put_back
  const begins = (t) => [0, ...[...t.matchAll(LINE_END)].map((m) => m.index + m[0].length)], from = begins(text), to = begins(done), old = text.split(LINE_END), fresh = done.split(LINE_END);
  if (old.length !== fresh.length) return [done, places, []];
  const theirs = old.map(() => false), ends_ = done.match(LINE_END) || [], now = [];
  for (const [a, b] of mine) for (let k = firstFrom(from, a + 1) - 1; k < firstFrom(from, b + 1); k++) theirs[k] = true;
  let made = "";
  fresh.forEach((line, k) => { now.push(made.length); made += (theirs[k] ? old[k] : line) + (ends_[k] || ""); });
  const moved = (at, was) => { const k = firstFrom(to, at + 1) - 1; return now[k] + (theirs[k] ? was - from[k] : at - to[k]); };
  return [made, places.map(([a, b], n) => [moved(a, groups[n][0]), moved(b, groups[n][1])]), mine.map(([a, b]) => { const k = firstFrom(from, a + 1) - 1; return [now[k], now[k] + b - a]; })];
}
function settleOnce(note, was, names) {
  if (note === was) return note;
  names = names || dataviewNames("");
  const [head, body] = noteParts(note), live = [];
  quotedValues(head, names, new Map(), live);
  if (!live.length && defuse(head, names) === head && defuse(body, names) === body) return note;
  const none = () => allPlain(plainValues(head, names, new Map()), names) + allPlain(body, names);
  const may = activePieces(was || "", names, false);
  let mine = sameLines(body, was || ""); // as they were: a line that is still there stays whole, if nothing in it is open
  if (!may.size && !mine.length) return none();
  const left = new Map(may), there = new Set(note);
  let free = 0xe010;
  while (there.has(String.fromCodePoint(free))) free = free === 0xf8ff ? 0xf0000 : free + 1;
  const hold = String.fromCodePoint(free);
  const lines = new Set((was || "").split(LINE_END));
  const within = (lines, firsts, [a, b]) => { const k = firstFrom(firsts, a + 1); return k > 0 && b <= lines[k - 1][1]; };
  let pieces_ = [], held = [];
  if (mine.length) { // what stands in lines of the user's that are still there is theirs before anything else
    const firsts = mine.map(([a]) => a), pieces = spans(body, names, false), bare = withoutEnd(body, pieces);
    pieces_ = pieces;
    held = pieces.filter((s, k) => within(mine, firsts, bare[k]));
    for (const s of held) { const p = key(body.slice(...s)); if (left.get(p) > 0 && !ends(p)) left.set(p, left.get(p) - 1); }
  }
  const out = [plainValues(head, names, may), body].map((text, part) => {
    const all = part && mine.length ? pieces_ : spans(text, names, false), stay = new Set(part ? held : []), begins = [0, ...[...text.matchAll(LINE_END)].map((m) => m.index + m[0].length)], old = text.split(LINE_END).map((line) => lines.has(line));
    for (const first of [true, false]) { // those in a line that was there go first: a page can bring the same piece
      for (const s of all) {
        const p = key(text.slice(...s));
        if (!(left.get(p) > 0) || stay.has(s) || (first && !old[firstFrom(begins, s[0] + 1) - 1])) continue;
        if (!ends(p)) left.set(p, left.get(p) - 1);
        stay.add(s);
      }
    }
    const pieces = all.filter((s) => stay.has(s));
    if (part && mine.length) mine = wholeLines(mine, withoutEnd(text, all.filter((s) => !stay.has(s))), text);
    return { text, pieces, marks: new Set() };
  });
  for (let round = 0; round < 8; round++) {
    const groups = out.map((o) => joined(o.pieces)), parts = out.map((o, n) => withPieces(o.text, groups[n], o.marks, hold, names));
    let own = [];
    if (mine.length) { // the rest is judged as if nobody knew of them; now they are put back, word for word
      const [low, places, now] = putBack(body, ...parts[1], groups[1], mine);
      parts[1] = [low, places]; own = now;
    }
    const done = parts.map(([t]) => t).join("");
    const fresh = new Set([...activePieces(done, names)].filter(([p, n]) => n > (may.get(p) || 0)).map(([p]) => p));
    const news = fresh.size ? parts.map(([part]) => spans(part, names).filter((s) => fresh.has(key(part.slice(...s))))) : [];
    if (fresh.size && mine.length) { // what stands in the user's own lines, whole, is no new piece
      const [[top], [low]] = parts, firsts = own.map(([a]) => a), live = [], bare = withoutEnd(low, news[1]);
      news[1] = news[1].filter((s, k) => !within(own, firsts, bare[k]));
      quotedValues(top, names, new Map(), live);
      const outside = new Set([...live.map(key), ...news.flatMap((all, n) => all.map((s) => key(parts[n][0].slice(...s))))]);
      for (const p of fresh) if (!outside.has(p)) fresh.delete(p);
    }
    if (!fresh.size) return done;
    let changed = false;
    parts.forEach(([part, places], n) => {
      const { marks } = out[n], starts = news[n].map(([a]) => a), gone = []; // where in the text a new piece begins
      places.forEach(([a, b], k) => {
        const here = starts.slice(firstFrom(starts, a), firstFrom(starts, b)), [first, end] = groups[n][k];
        if (!here.length) return;
        changed = true;
        if (marks.has(end)) for (const at of here) gone.push(first + at - a);
        marks.add(end);
      });
      out[n].pieces = out[n].pieces.filter(([a, b]) => firstFrom(gone, a) === firstFrom(gone, b));
    });
    if (!changed) { // it begins outside them all: the pieces it runs through don't stay
      parts.forEach(([part, places], n) => {
        const over = news[n];
        if (n && mine.length) { // lines it runs through are judged piece by piece
          const now = own, ran = withoutEnd(part, over), kept = mine.filter((m, k) => !ran.some(([x, y]) => x < now[k][1] && y > now[k][0] && !(now[k][0] <= x && y <= now[k][1])));
          if (kept.length !== mine.length) changed = true;
          mine = kept;
        }
        const reach = [0], froms = over.map(([x]) => x); // how far the first k of them go: looked up instead of tried one by one
        for (const [, y] of over) reach.push(Math.max(reach[reach.length - 1], y));
        const drop = groups[n].filter((g, k) => reach[firstFrom(froms, places[k][1])] > places[k][0]), begins = drop.map(([x]) => x);
        const keep = out[n].pieces.filter(([a, b]) => { const k = firstFrom(begins, a + 1); return !k || b > drop[k - 1][1]; });
        if (keep.length !== out[n].pieces.length) changed = true;
        out[n].pieces = keep;
      });
    }
    if (!changed) break;
  }
  return none();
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
// field, read in code too) inert, and "<%" (Templater reads the raw file). padded: "` x `" (the browser walker's form).
function inlineCode(s, padded) {
  // One line whatever the page used: "\r" ends a markdown line too, and
  // U+2028/U+2029/U+0085 do for some renderers (security review 11-25).
  var t = String(s == null ? "" : s).replace(/[ \t]*(?:\r\n?|[\n\u0085\u2028\u2029])[ \t\r\n\u0085\u2028\u2029]*/g, " ");
  if (!/\S/.test(t)) return "";
  // \s: every space JS trim() removes, as Dataview trims a span before it
  // reads "=" / "$=" (NBSP, U+3000, BOM...). The zero-width space is not one.
  if (/^\s*\$?=/.test(t)) t = "\u200B" + t;
  t = t.replace(/:(?=:)/g, ":\u200B").replace(/<%/g, "<\u200B%");
  var run = 0, m, re = /`+/g;
  while ((m = re.exec(t))) run = Math.max(run, m[0].length);
  var fence = new Array(run + 2).join("`");
  var pad = padded || /^`|`$/.test(t) ? " " : "";
  return fence + pad + t + pad + fence;
}

// A fenced code block, its fence longer than any backtick run in the code, so
// the code can't close it; "<%" as in inlineCode.
function codeBlock(s) {
  var t = String(s == null ? "" : s).replace(/\r\n?/g, "\n").replace(/^\n+|\n+$/g, "").replace(/<%/g, "<\u200B%");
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
  return u.replace(/[\s()<>\[\]`]|\$(?==)/g, function (c) {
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

const LONG_BLANKS = new RegExp(`[${BL}]{1001,}`, "g");
/** A page's text with no row of over 1,000 blanks (note_safety.short_rows). */
const shortRows = (text) => (text && text.length > 1000 ? text.replace(LONG_BLANKS, (m) => m.slice(0, 1000)) : text);

// ── formulas ── the twin of note_safety._formulas and what follows it; the reasons are there.
const PARAGRAPH = /\n(?=\n|$)/g; // an empty line and no other
const FENCE_START = /^(?:(?:[-*+]|[0-9]{1,9}[.)])[ \t]+)*(`{3,}|~{3,})/;
const after = (sorted, a) => firstFrom(sorted, a + 1); // the place of the first number above `a`
const within2 = (zones, begins, a) => { const k = after(begins, a); return k > 0 && a < zones[k - 1][1]; };

function dollars(text) {
  const out = [];
  for (const m of text.matchAll(/\\[\s\S]|\$/g)) if (m[0] === "$") out.push(m.index);
  return out;
}

function formulas(text) { // [start, end] of each "$" that could open a formula, to behind the sign that would close it
  const signs = text && text.includes("$") ? dollars(text) : [];
  if (signs.length < 2) return [];
  const fronts = new Set(), backs = new Set(), out = [];
  for (const m of text.matchAll(/(?<![^\n])[ \t>*+.)0-9-]+\$/g)) fronts.add(m.index + m[0].length - 1);
  for (const m of text.matchAll(/\$[ \t]+(?=\n)/g)) backs.add(m.index);
  const ends = [...text.matchAll(PARAGRAPH)].map((m) => m.index).concat(text.length), blank = (c) => c === undefined || c === " " || c === "\t";
  const closing = signs.filter((i) => (!blank(text[i - 1]) || fronts.has(i)) && !/[0-9]/.test(text[i + 1] || ""));
  const pairs = signs.filter((a, n) => signs[n + 1] === a + 1), twice = new Set(pairs);
  for (const i of signs) {
    if (twice.has(i)) {
      const n = firstFrom(pairs, i + 2);
      out.push([i, n < pairs.length ? pairs[n] + 2 : i + 2]);
    } else if (!blank(text[i + 1]) || backs.has(i)) {
      const n = after(closing, i);
      if (n < closing.length && closing[n] < ends[firstFrom(ends, i)]) out.push([i, closing[n] + 1]);
    }
  }
  return out;
}

function seemsCode(text) { // [start, end] of what looks like code to a reader
  const out = [];
  let at = 0, fence = "", begin = 0;
  for (const line of text.split("\n")) {
    const bare = line.replace(/^[ \t>]+/, ""), m = FENCE_START.exec(bare);
    if (fence) {
      if (m && m[1].startsWith(fence) && !(fence[0] === "`" ? /[^` \t\r]/ : /[^~ \t\r]/).test(bare)) { out.push([begin, at + line.length]); fence = ""; }
    } else if (m) { fence = m[1]; begin = at; } else if (line.startsWith("    ") || line.startsWith("\t")) out.push([at, at + line.length]);
    else if (line.includes("`")) {
      let first = null;
      for (const run of line.matchAll(/`+/g)) { // a sample ends at the next run as long as its first
        if (!first) first = run;
        else if (run[0].length === first[0].length) { out.push([at + first.index, at + run.index + run[0].length]); first = null; }
      }
    }
    at += line.length + 1;
  }
  if (fence) out.push([begin, text.length]);
  return out;
}

/** A page's text with no "$" that opens a formula: in text none stays, in what looks like code only what can't open one, in what surely is code
 *  a mark on both sides of each colon between two of them. */
const WHOLE_LINK = /\[\[[^[\]\n]*\]\]/g, RAW_DOLLAR = /\$|\\x24|\\u0024|\\U00000024/g;
const ONLY_A_LINK = /^[ \t]*(?:-[ \t]+)?(?:[\p{L}\p{N}_-]+:[ \t]+)?(["']?)(\[\[[^[\]|\r\n]*\]\])\1[ \t]*$/u; // a property's line
/** Whether TeX can make no other signs of this than stand there, and no two colons meet: with "%" for a comment, or for a sign. */
const texHides = (text) => /\\[A-Za-z]/.test(text) || (text.includes("^") && /[_']/.test(text)); // as one pattern it took the square of the length on a row of "^"
const saysNothing = (inner) => [inner, inner.replace(/%[^\n]*/g, "")].every((text) => !texHides(text) && text.split(":").slice(1, -1).every((part) => /[\p{L}\p{N}]/u.test(part)));
/** Whether `now` is `old` with a link renamed or taken out: in each link's place another one stands, or a few plain words. */
function butForLinks(old, now) {
  const [first, ...rest] = old.split(WHOLE_LINK);
  if (!rest.length || !now.startsWith(first)) return false;
  const last = rest.pop();
  let at = first.length;
  for (const part of [...rest, null]) {
    const end = part === null ? now.length - last.length : now.indexOf(part, at), said = now.slice(at, Math.max(end, at));
    if (end < at || !(/^\[\[[^[\]\n]*\]\]$/.test(said) || (said.length < 300 && !/[$\n]/.test(said) && saysNothing(`: ${said} :`)))) return false;
    at = end + (part || "").length;
  }
  return now.endsWith(last);
}
/** [start, end] where a "$" may be none to Obsidian, since something can be open there; the twin of _doubtful. */
function doubtful(text) {
  const out = [];
  let at = 0;
  for (const end of /[`<]/.test(text) ? [...text.matchAll(/\n[ \t]*(?=\n)/g)].map((m) => m.index).concat(text.length) : []) {
    const part = text.slice(at, end), runs = [...part.matchAll(/`+/g)].map((m) => [m.index, m.index + m[0].length]), later = new Map();
    let first = Math.min(...[part.indexOf("<"), part.indexOf("\\`")].filter((i) => i >= 0), part.length);
    for (let k = runs.length - 1; k >= 0; k--) { const n = runs[k][1] - runs[k][0]; if (later.has(n)) later.get(n).push(k); else later.set(n, [k]); }
    for (let k = 0; k < runs.length;) {
      const same = later.get(runs[k][1] - runs[k][0]);
      while (same.length && same[same.length - 1] <= k) same.pop();
      if (!same.length) { first = Math.min(first, runs[k][0]); break; }
      const to = same[same.length - 1];
      out.push([at + runs[k][0], at + runs[to][1]]);
      k = to + 1;
    }
    if (first < part.length) out.push([at + first, end]);
    at = end;
  }
  return out;
}
const PRIMES = [67108859, 67108837, 67108819], BASES = PRIMES.map((p) => 1e6 + require("crypto").randomInt(p - 2e6)); // under 2^26: a product stays exact
/** What says a formula of this text as it is compared: a long one by its length and numbers that every letter changes; the twin of _saying. */
function saying(text) {
  let sums;
  return (a, b) => {
    if (b - a < 600) return text.slice(a, b);
    if (!sums) sums = PRIMES.map((p, n) => {
      const at = new Float64Array(text.length + 1), power = new Float64Array(text.length + 1);
      power[0] = 1;
      for (let i = 0; i < text.length; i++) { at[i + 1] = (at[i] * BASES[n] + text.charCodeAt(i)) % p; power[i + 1] = (power[i] * BASES[n]) % p; }
      return [at, power, p];
    });
    return `\n${b - a} ` + sums.map(([at, power, p]) => (at[b] - ((at[a] * power[b - a]) % p) + p) % p).join(" ");
  };
}
/** `text` without the formulas that weren't in `was`; the twin of note_safety.py's _as_before, where the why stands. */
const TEX_COLON = /\\(?:[A-Za-z]*colon[A-Za-z]*|(?:ratio|proportion|tag|label|char|mathchar|mathchoice|sideset|unicode|symbol|U)(?![A-Za-z]))/i;
/** Whether TeX can bring no two colons together in this; the twin of _joins_no_colons. */
function joinsNoColons(formula, alone = true) {
  const said = entities(formula);
  return [said, said.replace(/%[^\n]*/g, "")].every((text) => {
    const parts = text.split(":");
    return !(TEX_COLON.test(text) || (alone && parts.length > 1 && !parts.every((part) => /[\p{L}\p{N}\u200b]/u.test(part))) || (parts.length > 2 && texHides(text) && /(?<!\u200b):|:(?!\u200b)/.test(text)));
  });
}
/** The formulas in a new note that may stay: all of their paragraph is asked, since Obsidian can pair up other "$"; the twin of _may_stay. */
function mayStay(text) {
  const ends = [-1, ...[...text.matchAll(PARAGRAPH)].map((m) => m.index), text.length], signs = [...text.matchAll(/\$/g)].map((m) => m.index), asked = new Map(), out = [];
  let budget = 3000000;
  for (const [a, b] of formulas(text)) {
    let end = b > a + 2 ? b : text.length; // a "$$" without a second one takes in all that stands below
    const begin = ends[after(ends, a) - 1] + 1, key = `${begin} ${(end = Math.max(end, ends[Math.min(firstFrom(ends, end), ends.length - 1)]))}`;
    if (!asked.has(key)) {
      budget -= end - begin;
      const some = signs.slice(firstFrom(signs, begin), firstFrom(signs, end)), said = budget > 0 ? entities(text.slice(begin, end)) : "";
      asked.set(key, budget > 0 && [said, said.replace(/%[^\n]*/g, "")].every((one) => one.split(":").slice(1, -1).every((part) => /[\p{L}\p{N}\u200b]/u.test(part))) && some.slice(1).every((k, n) => joinsNoColons(text.slice(some[n], k + 1), false)));
    }
    budget -= b - a;
    if (asked.get(key) && budget > 0 && joinsNoColons(text.slice(a, b > a + 2 ? b : text.length))) out.push([a, b]);
  }
  return out;
}
function asBefore(text, was, plain, own = [], typed = []) {
  if (dollarCount(text) < 2 || !formulas(text).length) return text;
  const olds = new Map(), changing = new Map(), links = new Set(own), lines = new Set();
  for (const old of was) {
    const say = saying(old);
    for (const line of old.split("\n")) lines.add(line);
    for (const [a, b] of formulas(old)) {
      const said = say(a, b), link = b - a < 5000 ? old.slice(a, b).indexOf("[[") : -1;
      olds.set(said, (olds.get(said) || 0) + 1);
      if (link >= 0) { const key = old.slice(a, a + Math.min(link, 8)); if (!changing.has(key)) changing.set(key, []); changing.get(key).push([old.slice(a, b), said]); }
    }
    for (const [link] of old.matchAll(WHOLE_LINK)) if (link.includes("$")) links.add(link);
  }
  for (const now of typed) {
    const say = saying(now);
    for (const [a, b] of mayStay(now)) { const said = say(a, b); olds.set(said, (olds.get(said) || 0) + 1); }
  }
  for (let round = 0; round < (text.length > 50000 ? 12 : 60); round++) { // with one "$" less, two others can be a pair
    const left = new Map(olds), other = [], gone = [], doubt = joined([...doubtful(text), ...seemsCode(text)].sort((x, y) => x[0] - y[0] || x[1] - y[1])), begins = doubt.map(([a]) => a), say = saying(text);
    let at = 0, budget = 3000000;
    for (const [a, b] of formulas(text)) {
      if (a < at) continue;
      const said = say(a, b);
      if (left.get(said) > 0) { left.set(said, left.get(said) - 1); at = b > a + 2 && !within2(doubt, begins, a) ? b : a + 1; } // read as one, so what closes it opens no other: not a lone "$$", nor where something may be open
      else other.push([a, b]);
    }
    const spans2 = new Map([...text.matchAll(WHOLE_LINK)].filter((m) => links.has(m[0])).map((m) => [m.index, m.index + m[0].length]));
    for (const m of text.matchAll(/(?<![^\n])(?:[-*+] |\| ?)(\[\[[^[\]|\n]*\]\])/g)) if (m[1].includes("$")) spans2.set(m.index + m[0].length - m[1].length, m.index + m[0].length);
    const stand = [...spans2].sort((x, y) => x[0] - y[0]), froms = stand.map(([a]) => a), linked = (i) => within2(stand, froms, i);
    const rows = [0, ...[...text.matchAll(/\n/g)].map((m) => m.index + 1)], known = new Map(), cut = new Map(), signs = [...text.matchAll(/\$/g)].map((m) => m.index);
    const stood = (i) => { const k = after(rows, i) - 1; if (!known.has(k)) known.set(k, lines.has(text.slice(rows[k], k + 1 < rows.length ? rows[k + 1] - 1 : text.length))); return known.get(k); };
    const cuts = (i) => { const k = after(rows, i) - 1; if (!cut.has(k)) cut.set(k, cutLine(text, i)); return cut.get(k); };
    for (const [a, b] of other) {
      const now = b - a < 5300 ? text.slice(a, b) : "";
      let old;
      budget -= 200;
      for (let k = 1; k < 9 && now && budget > 0 && old === undefined; k++) {
        const some = (changing.get(now.slice(0, k)) || []).slice(0, 50);
        if (k > now.length) break;
        old = some.find(([o, said]) => left.get(said) > 0 && butForLinks(o, now));
        budget -= now.length * some.length;
      }
      if (old !== undefined) { left.set(old[1], left.get(old[1]) - 1); continue; }
      if (linked(a) && linked(b - 1) && (budget -= b - a) > 0 && saysNothing(text.slice(a, b))) continue;
      const own = (linked(a) - linked(b - 1)) || (stood(a) - stood(b - 1)) || (text[a - 1] === "`" && text[a + 1] === "=" ? 1 : 0);
      if (own > 0) { // the user's sign stays: the other one goes, and every one like it that could take its place
        const end = text.indexOf("\n\n", a), to = firstFrom(signs, end > b ? end : text.length);
        for (let k = firstFrom(signs, b - 1); k < to; k++) if (signs[k] === b - 1 || !(linked(signs[k]) || stood(signs[k]))) gone.push(signs[k]);
      } else gone.push(a);
    }
    if (!gone.length) return text;
    let out = "", last = 0;
    for (const i of [...new Set(gone)].sort((x, y) => x - y)) {
      if (i < last) continue;
      const two = text.startsWith("$$", i) ? 2 : 1;
      out += text.slice(last, i) + (plain && text[i - 1] !== "\\" && !cuts(i) ? "\\$" : "\uff04").repeat(two);
      last = i + two;
    }
    text = out + text.slice(last);
  }
  return text.replace(/\$/g, "\uff04");
}
const dollarCount = (text) => text.split("$").length - 1;
/** Whether Obsidian may cut letters off this line when it shows a list's item above alone. */
function cutLine(text, i) {
  let begin = i ? text.lastIndexOf("\n", i - 1) + 1 : 0, flush = ![" ", "\t", ">"].includes(text[begin]);
  for (let n = 0; n < 200; n++) {
    if (begin <= 0) return false;
    const end = begin - 1;
    begin = end ? text.lastIndexOf("\n", end - 1) + 1 : 0;
    const line = text.slice(begin, Math.min(end, begin + 300));
    if (!line.trim()) { if (flush) return false; continue; }
    if (/^[ \t>]+(?:[-*+]|[0-9]+[.)])[ \t]/.test(line)) return true;
    flush = !" \t>".includes(line[0]);
  }
  return true;
}
/** The properties have no YAML reader here: each line counts as it stands and as a text in quotes says it, and a line with a new formula
 *  loses every "$". The plugin itself changes only lines of its own there. */
function headAsBefore(head, was, isNew) {
  if ((head.match(RAW_DOLLAR) || []).length < 2) return head;
  const said = (line) => line.replace(/\\(?:x24|u0024|U00000024)/g, "$").replace(/\\(["\\/])/g, "$1");
  const olds = was.split("\n"), read = olds.map(said), there = new Set(olds);
  let lines = head.split("\n");
  const own = lines.flatMap((line) => [line, said(line)]).map((line) => ONLY_A_LINK.exec(line)).filter(Boolean).map((m) => m[2]);
  const one = (text) => said(text).replace(/\s*\n\s*/g, " "), same = (text, before) => asBefore(text, before, false, own, isNew ? [text] : []) === text;
  lines = lines.map((line) => (same(line, olds) && same(said(line), read) ? line : line.replace(RAW_DOLLAR, "\uff04")));
  if (!same(one(lines.join("\n")), [one(was)])) lines = lines.map((line) => (there.has(line) ? line : line.replace(RAW_DOLLAR, "\uff04")));
  return lines.join("\n");
}
/** `settleOnce`, and no formula in it that wasn't in `was`: the last look at every note. In a new one a formula stays if it joins no two colons. */
function settle(note, was, names) {
  const done = settleOnce(note, was, names);
  if (!done.match(RAW_DOLLAR) || done === was) return done;
  // Line ends are compared as one kind, and each comes back as it was.
  const END = /\r\n|\r|\n/g, [head, body] = noteParts(done.replace(END, "\n")), [oldHead, oldBody] = noteParts((was || "").replace(END, "\n")), ends = done.match(END);
  const made = headAsBefore(head, oldHead, !was) + asBefore(body, was ? [oldBody] : [], true, [], was ? [] : [body]);
  return done.includes("\r") ? made.replace(/\n/g, () => ends.shift()) : made;
}
function formulasAsSource(text) {
  for (let n = 0; n < 8; n++) {
    const was = text;
    text = formulasOnce(text, n);
    if (n && text === was) break;
  }
  const left = text.includes(":") ? formulas(text) : [];
  if (left.length) {
    let out = "", last = 0;
    for (const [a, b] of left) {
      if (b <= last) continue;
      const from = Math.max(a, last), part = text.slice(from, b);
      out += text.slice(last, from) + part.replace(/(?<!\u200b)(?=:)|(?<=:)(?!\u200b)/g, ZW);
      last = b;
    }
    text = out + text.slice(last);
  }
  return leftOfAnItem(text).replace(/\$(?=\$)|fa[a-z]?:(?=fa-)/g, "$&" + ZW); // a diagram draws "$$" as a formula, and takes an icon's name out
}

const itemStart = () => new RegExp(`(?:^|(?<=\\r))([${BL}]+)(?![${BL}])(?=(?:[>${BL}]|\\[\\^[^\\]${SP}]+\\]:)*(?:[-*+]|[0-9]+[.)])(?:[${BL}\\r]|$))`, "g");

function leftOfAnItem(text) { // in a line further left than a list's item above it each "$" is an entity: letters go there when Obsidian shows the item alone
  if (!text.includes("$") || !new RegExp("(?:^|(?<=[\\r\\n]))" + ITEM).test(text)) return text;
  const leads = new RegExp(`^[${SP}]*`), item = itemStart();
  const sure = sureCode(text), begins = sure.map(([a]) => a);
  let deep = 0, blank = false, at = 0, last = 0, out = "";
  for (const line of text.split("\n")) {
    const lead = leads.exec(line)[0].length, bare = lead < line.length;
    if (bare) {
      if (blank && !lead) deep = 0; // no list goes on here
      if (lead < deep && line.includes("$") && at >= last) {
        const k = after(begins, at);
        if (k && at < sure[k - 1][1]) { // in what surely is code nobody would read "&#36;" as "$": the colons are marked
          const from = Math.max((at ? text.lastIndexOf("\n\n", at - 1) : -1) + 1, sure[k - 1][0]), empty = text.indexOf("\n\n", at), to = Math.min(empty >= 0 ? empty : text.length, sure[k - 1][1]);
          const first = Math.max(text.indexOf("$", from), last), end = Math.max(text.lastIndexOf("$", to - 1), last);
          out += text.slice(last, first) + text.slice(first, end).replace(/(?<!\u200b)(?=:)|(?<=:)(?!\u200b)/g, ZW);
          last = end;
        } else { out += text.slice(last, at) + line.replace(/\\?\$/g, "&#36;"); last = at + line.length; }
      }
      for (const m of line.matchAll(item)) deep = Math.max(deep, m[1].replace(/\t/g, "    ").length);
    }
    blank = !bare;
    at += line.length + 1;
  }
  return out + text.slice(last);
}

function formulasOnce(text, n) {
  if (!text || !text.includes("$")) return text;
  const looks = seemsCode(text), sure = n ? sureCode(text) : looks, sureBegins = sure.map(([a]) => a), begins = looks.map(([a]) => a);
  const links = [...text.matchAll(new RegExp(LINKED, "g"))].filter((m) => m[0][0] !== "["), starts = links.map((m) => m.index);
  const ends = [...text.matchAll(PARAGRAPH)].map((m) => m.index), linkAt = (a) => { const m = links[after(starts, a) - 1]; return m && a < m.index + m[0].length ? m : null; };
  const single = new Set(dollars(text).filter((a) => n === 7 || !within2(looks, begins, a)));
  for (const m of text.matchAll(/\\\$[^\n]*/g)) for (const i of dollars(m[0])) single.add(m.index + i); // behind a "\$" none stays in the line
  const found = formulas(text);
  for (const a of single) found.push([a, a + 1]);
  found.sort((x, y) => x[0] - y[0] || y[1] - x[1]);
  let out = "", last = 0;
  for (const [a, b] of found) {
    if (a < last || within2(sure, sureBegins, a)) continue;
    const link = linkAt(a);
    if (link) {
      const end = link.index + link[0].length, said = link[0][0] === "<" ? link[0].indexOf('" alt="') : -1, words = said >= 0 ? Math.max(a, link.index + said) : end; // a picture's words
      out += text.slice(last, a) + text.slice(a, words).replace(/\$/g, "%24") + text.slice(words, end).replace(/\$/g, "&#36;");
      last = end;
      continue;
    }
    const two = b > a + 1 && text[a + 1] === "$" ? 2 : 1;
    out += text.slice(last, a) + "\\$".repeat(two);
    last = a + two;
    if (b - two <= last || after(begins, a) < firstFrom(begins, b) || within2(looks, begins, a) || firstFrom(ends, a) < firstFrom(ends, b) || after(starts, a) < firstFrom(starts, b)) continue;
    let inner = text.slice(last, b - two);
    if (!inner.includes("**") && /[\\^_{}=]/.test(inner) && !/[[<]/.test(inner)) inner = inner.replace(/\\(?=[!-/:-@[-`{-~])|[_*]/g, "\\$&");
    out += inner.replace(/\\[\s\S]|\$/g, (m) => (m === "$" ? "\\$" : m)) + "\\$".repeat(two);
    last = b;
  }
  return out + text.slice(last);
}

function dollarsApart(value) { // a property's value with no formula in it: behind each "$" that could open one a blank, with our sign behind it
  let done = "", last = 0;
  for (const [a] of formulas(value)) { done += `${value.slice(last, a + 1)} ${ZW}`; last = a + 1; }
  return done + value.slice(last);
}

/** A page's text made plain (what the writers call); settle judges with `defuse` itself. */
const defusePage = (text, names, note = false) => {
  text = shortRows(text || "").replace(/\r\n?/g, "\n"); // each is a line end for Obsidian
  let [head, body] = note ? noteParts(text) : ["", text];
  if (head.includes("$")) head = head.split("\n").map((line) => (line.includes("://") && formulas(line).length ? line.replace(/\$/g, "%24") : dollarsApart(line))).join("\n");
  return defuse(head + formulasAsSource(body), names);
};
/** The title a page gives itself, as it is saved: no long row of blanks, and at most 2,000 signs (note_safety.page_title). */
const pageTitle = (title) => { const t = String(title || "").replace(/\s{20,}/g, " ").trim(); return t.length <= 2000 ? t : t.slice(0, 1999).replace(/[\ud800-\udbff]$/, "").trimEnd() + "\u2026"; };
module.exports = { sureCode, mdText, mdBlock, defuse: defusePage, pageTitle, shortRows, settle, flat, activePieces, dataviewNames, yamlStr, escapeText, escapeAttr, inlineCode, codeBlock, markdownUrl, absoluteUrl, BROWSER_SAFE_JS };

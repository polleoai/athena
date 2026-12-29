/**
 * test-note-safety.js: node --test (#248)
 *
 * scripts/lib/note-safety.js is the JS twin of bin/lib/note_safety.py: the
 * plugin's browser and paste captures and capture-deep write notes with it.
 * Each function must give byte-for-byte the Python output on a hostile corpus,
 * and the YAML it writes must parse back to the input.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const { mdText, yamlStr } = require("../scripts/lib/note-safety");

const ROOT = path.join(__dirname, "..");
const CORPUS = [
  "plain title", "Prefix: Title", "A & B &amp; C &#96;", "C# and snake_case",
  '<img src="https://e.com/p.png"> [[Planted]] ![[E]] [x](javascript:alert(1))',
  "see `= this.file.name` and `$= dv.current()`", "```dataviewjs\ndv.paragraph(1)\n```",
  "~~~js-engine\nx\n~~~", "note <% tp.file.title %> <%* tR += 1 %>", "evil:: 1 [inl:: 2] :::",
  "line one\n---\ninjected: 1\r\nmore", "sep\u2028line\u2029para\u0085nel", 'quote " and back\\slash',
  "tab\there\u0007bell", "  > - ```dataviewjs", "", "ünïcödé ✓ 日本",
  "https://a.test/a::b", "https://a.test/list?gt=1&lt=5", "https://a.test/(k::!\\[[N]])", "https://a.test/(k:&#58;!&#91;[N]])", "https://a.test/?a&lt;%b", "https://a.test/a::b?q=1&copy;=2", "a\0b `\0= x`", "https://a.test/a\0b", "https://a.test/[k&colon;:!&lbrack;[N]]]", "https://a.test/(k::!%%x%%[[N]])", "https://a.test/(k::(j::\\\\\\!\\\\\\[\\\\\\[N]]))",
];

function python(fn) {
  const py = process.env.ATHENA_PYTHON || "python3";
  const code = "import json,sys; sys.path.insert(0, 'bin/lib'); import note_safety as n; " +
    `print(json.dumps([n.${fn}(s) for s in json.load(sys.stdin)]))`;
  return JSON.parse(execFileSync(py, ["-c", code], { cwd: ROOT, input: JSON.stringify(CORPUS) }).toString());
}

test("mdText matches note_safety.md_text", () => {
  assert.deepEqual(CORPUS.map(mdText), python("md_text"));
});

test("yamlStr matches note_safety.yaml_str", () => {
  assert.deepEqual(CORPUS.map(yamlStr), python("yaml_str"));
});

test("yamlStr is one physical line with no Templater or backtick, and parses back", () => {
  for (const s of CORPUS) {
    const y = yamlStr(s);
    assert.ok(!/[\n\r\u0085\u2028\u2029]/.test(y), `line break in ${y}`);
    assert.ok(!y.includes("<%") && !y.includes("`"), `raw syntax in ${y}`);
    if (!/^https?:\/\/\S+$/.test(s)) assert.equal(JSON.parse(y).replace(/\u200B/g, ""), s.replace(/\u200B/g, "").replace(/\0/g, "\uFFFD"));
    assert.ok(!JSON.parse(y).includes("<%"), "a program that writes the value again brings no command back");
  }
});

test("mdText leaves no tag, wikilink, code span or inline field", () => {
  for (const s of CORPUS) {
    const m = mdText(s);
    assert.ok(!/[\n\r]/.test(m));
    assert.ok(!/<[A-Za-z%]/.test(m), m);
    assert.ok(!/(?<!\\)\[(?<!\\)\[/.test(m) && !m.includes("[["), m);
    assert.ok(!/(?<!\\)`/.test(m), m);
    assert.ok(!/\w::/.test(m), m);
  }
});

test("the plugin and capture-deep write frontmatter through yamlStr", () => {
  const fs = require("node:fs");
  const plugin = fs.readFileSync(path.join(ROOT, "src/athena/plugin.js"), "utf8");
  const deep = fs.readFileSync(path.join(ROOT, "scripts/capture-deep.js"), "utf8");
  const clip = fs.readFileSync(path.join(ROOT, "scripts/lib/deep-clip.js"), "utf8");  // capture-deep's writer (#249)
  assert.match(clip, /title: \$\{yamlStr\(pageTitle\)\}/);
  for (const [name, src] of [["plugin.js", plugin], ["capture-deep.js", deep], ["deep-clip.js", clip]]) {
    assert.ok(!/title: "\$\{/.test(src), `${name}: a hand-quoted title`);
    assert.ok(!/`# \$\{(?!mdText\()/.test(src), `${name}: an unescaped heading`);
  }
});

// Dataview reads a code span as an inline query when its text, after JS
// trim(), starts with "=" or "$="; trim() removes every Unicode space (NBSP,
// U+3000, U+2003, BOM), not only " " and tab. inlineCode's zero-width space
// is not whitespace to trim(), so it must come first (security review, 11-25).
test("inlineCode keeps a query inert behind any Unicode space", () => {
  const { inlineCode } = require("../scripts/lib/note-safety");
  for (const sp of ["", " ", "\t", " ", "　", " ", " ", "﻿", "  　"]) {
    for (const q of ["= this.file.name", "$= dv.current()"]) {
      for (const padded of [true, false]) {
        const out = inlineCode(sp + q, padded);
        const m = out.match(/^(`+)([\s\S]*)\1$/);
        assert.ok(m, `not one code span: ${JSON.stringify(out)}`);
        assert.ok(!/^\$?=/.test(m[2].trim()), `live query: ${JSON.stringify(out)}`);
      }
    }
  }
});

// A markdown line also ends at a lone "\r" (CommonMark) and, for some
// renderers, at U+2028/U+2029/U+0085: inline code is one line whatever the
// page used, or "\r\r" would end the paragraph inside the span (review 11-25).
test("inlineCode is one line for every line terminator", () => {
  const { inlineCode } = require("../scripts/lib/note-safety");
  for (const br of ["\n", "\r\n", "\r", "\r\r", "\n\n", "\u2028", "\u2029", "\u0085", " \r \n "]) {
    const out = inlineCode("x" + br + "[[Planted]]" + br + "evil:: 1", true);
    assert.ok(!/[\r\n\u0085\u2028\u2029]/.test(out), `line break kept: ${JSON.stringify(out)}`);
  }
});

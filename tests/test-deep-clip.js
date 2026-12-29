/**
 * test-deep-clip.js: node --test (#249)
 *
 * capture-deep.js writes a LinkedIn or X post's page text (innerText, JSON-LD),
 * its comments and its image URLs into a clip that becomes the raw note. That
 * text must stay text: the red-team inertness oracle (tests/fixtures/inert_check.py) finds
 * nothing live in the clip, and ordinary text reads the same.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const { composeDeepClip, deepClipDir } = require("../scripts/lib/deep-clip");

const ROOT = path.join(__dirname, "..");
const PY = process.env.ATHENA_PYTHON || "python3";

function payloadLines() {
  const code = "import importlib.util,json; s=importlib.util.spec_from_file_location('ox','tests/fixtures/obsidian_exec.py');" +
    "ox=importlib.util.module_from_spec(s); s.loader.exec_module(ox); print(json.dumps([l for ls in ox.PAYLOADS.values() for l in ls]))";
  return JSON.parse(execFileSync(PY, ["-c", code], { cwd: ROOT }).toString());
}
function problems(cases) {
  return JSON.parse(execFileSync(PY, ["tests/fixtures/inert_check.py"], { cwd: ROOT, input: JSON.stringify(cases) }).toString());
}

const EXTRA = ['<img src="https://example.com/p.png" onerror="alert(1)">', "[[Planted]]", "![[Embedded]]",
  "[click](javascript:alert(1))", "evil:: 1", "[inl:: 2]", "(par:: 3)", "<iframe src=https://e.com>"];
const HOSTILE = payloadLines().concat(EXTRA).join("\n");

function clip(over) {
  return composeDeepClip({ pageTitle: "t", url: "https://www.linkedin.com/posts/x", isXArticle: false,
    body: "ok", bodyIsMarkdown: false, images: [], commentText: "", capturedAt: "2026-11-25T00:00:00Z", ...over });
}

test("page text, comments and image URLs stay text in the clip", () => {
  const cases = {
    "innerText body": clip({ body: HOSTILE }),
    "comments": clip({ commentText: [HOSTILE, HOSTILE].join("\n\n---\n\n") }),
    "image urls": clip({ images: ["javascript:alert(1)", "https://e.com/a.png) [[Planted]] (x",
      "https://e.com/a::b.png", "data:image/png;base64,AAAA"] }),
  };
  assert.deepEqual(problems(cases), {});
});

test("an article's Markdown is judged before the note on disk is asked", () => {
  // What a page brought earlier counts as the user's when the clip is written again.
  const body = "Words.\n\n - `\na= this.file.name`\n\n```dataviewjs\nx()\n```\n\n# Head\n\n**bold** [a](https://e.com)\n", out = clip({ body, bodyIsMarkdown: true });
  assert.ok(!out.includes("dataviewjs") && /a\u200b+= this/.test(out), out);
  assert.ok(out.includes("# Head\n\n**bold** [a](https://e.com)"));
  const own = clip({ body: "`q: this.file.name`", bodyIsMarkdown: true, names: { words: ["dataview"], js: ["$="], query: ["=", "q:"] } });
  assert.ok(own.includes("`\u200bq:"), "the vault's own prefix");
});

test("ordinary post text reads the same", () => {
  const body = "Write the failing test first.\nThen make it pass.\n\nSee https://github.com/example/repo #testing";
  const out = clip({ body, commentText: "Great post! 10:30 ratio 1:2", images: ["https://media.licdn.com/a.jpg?e=1&t=2"] });
  assert.ok(out.includes("## Feed post\n\n" + body + "\n\n"), out);
  assert.ok(out.includes("![View image](https://media.licdn.com/a.jpg?e=1&t=2)"), out);
  assert.ok(out.includes("## Comments\n\nGreat post! 10:30 ratio 1:2\n"), out);
});

test("an X Article body is the in-page serializer's markdown: kept as is", () => {
  const md = "## Heading\n\n- item\n\n```\ncode\n```";
  const out = clip({ body: md, bodyIsMarkdown: true, isXArticle: true });
  assert.ok(out.includes("---\n\n" + md + "\n\n"), out);
});

// Review 2 of the chat X Article fix: kb add points capture-deep at a folder
// nobody watches (ATHENA_DEEP_CLIP_DIR), so autoingest can't race it for the clip.
test("deepClipDir: clippings/ by default, ATHENA_DEEP_CLIP_DIR only inside the vault", () => {
  const v = path.resolve("/v");
  assert.equal(deepClipDir(v, {}), path.join(v, "clippings"));
  assert.equal(deepClipDir(v, { ATHENA_DEEP_CLIP_DIR: path.join(v, ".athena/deep-clips") }), path.join(v, ".athena/deep-clips"));
  assert.equal(deepClipDir(v, { ATHENA_DEEP_CLIP_DIR: "/elsewhere" }), path.join(v, "clippings"), "outside the vault: ignored");
  assert.equal(deepClipDir(v, { ATHENA_DEEP_CLIP_DIR: path.join(v, "../x") }), path.join(v, "clippings"));
  assert.match(require("node:fs").readFileSync(path.join(__dirname, "..", "scripts", "capture-deep.js"), "utf8"),
    /const clipDir = deepClipDir\(VAULT_ROOT, process\.env\);/);
});

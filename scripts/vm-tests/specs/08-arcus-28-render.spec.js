"use strict";

/**
 * 08-arcus-28-render — athena-16, the Obsidian half of arcus#28.
 *
 * arcus's sanitize_markdown used to escape the first backtick of a line that
 * starts with an inline code span of 3+ backticks ("```a` b``` rest"), so the
 * span showed as text. The fix (arcus 474be66, in 0.11.0) puts a zero-width
 * space in front instead. arcus and Athena verified the string; this checks
 * what a reader sees: each output opened in Obsidian's reading view.
 *
 *   span cases:   the span renders as <code> with its text, and no code block
 *   fence cases:  a line that could open a fence outside column 0 stays
 *                 escaped, so the line after it is in no code block
 *
 * The outputs come from _arcus-28-render.json (the VMs have no arcus);
 * tests/test_arcus_28_render_fixture.py pins it to the arcus Athena installs.
 */

const fs = require("fs");
const path = require("path");
const { test, expect } = require("./_helpers");

const FIXTURE = JSON.parse(fs.readFileSync(path.join(__dirname, "_arcus-28-render.json"), "utf8"));

async function renderInReadingView(page, name, text) {
  return page.evaluate(async ([file, body]) => {
    const app = window.app;
    const f = await app.vault.create(file, body);
    const leaf = app.workspace.getLeaf(true);
    await leaf.openFile(f, { state: { mode: "preview" } });
    const view = leaf.view;
    const deadline = Date.now() + 15000;
    let root = null;
    while (Date.now() < deadline) {
      root = view.containerEl.querySelector(".markdown-preview-view .markdown-preview-sizer");
      if (view.getMode && view.getMode() === "preview" && root && root.textContent.trim()) break;
      await new Promise((r) => setTimeout(r, 200));
    }
    if (!root) return { mode: view.getMode && view.getMode(), html: null, codes: [], pres: null };
    const codes = [...root.querySelectorAll("code")]
      .filter((c) => !c.closest("pre"))
      .map((c) => c.textContent);
    const out = {
      mode: view.getMode && view.getMode(),
      html: root.innerHTML,
      codes,
      pres: [...root.querySelectorAll("pre")].map((p) => p.textContent),
    };
    leaf.detach();
    return out;
  }, [`arcus-28-${name}.md`, text]);
}

test.describe("arcus#28: sanitize_markdown output in reading view", () => {
  test(`fixture from arcus ${FIXTURE.arcus}`, async ({ obsidian }, testInfo) => {
    const results = [];
    for (const c of FIXTURE.cases) {
      const r = await renderInReadingView(obsidian.page, c.name, c.output);
      results.push({ name: c.name, output: c.output, expectCode: c.code, notInBlock: c.not_in_block, ...r });
    }
    await testInfo.attach("arcus-28-render.json", {
      body: JSON.stringify({ arcus: FIXTURE.arcus, results }, null, 2),
      contentType: "application/json",
    });
    for (const r of results) {
      const why = `${r.name}: output ${JSON.stringify(r.output)} rendered ${JSON.stringify(r.html)}`;
      expect(r.mode, why).toBe("preview");
      expect(r.html, why).not.toBeNull();
      if (r.expectCode !== null) {
        expect(r.codes, `${why} (the span as <code>)`).toContain(r.expectCode);
        expect(r.pres, `${why} (no code block)`).toEqual([]);
      }
      if (r.notInBlock !== null) {
        expect(r.pres.filter((t) => t.includes(r.notInBlock)), `${why} (${r.notInBlock} in no code block)`).toEqual([]);
      }
    }
  });
});

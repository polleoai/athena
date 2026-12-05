"use strict";

/**
 * 09-contents-links — athena-25: each `## Contents` link lands on its heading.
 *
 * A wiki page lists its Local Copy's sections as [[raw.md#Heading|Label]]
 * (bin/lib/contents_list.py). Whether a link reaches its heading is Obsidian's
 * call, not ours: headings with emphasis, code, links, colons, a pipe, `#`,
 * `^`, emoji or CJK are where a link silently goes nowhere. This puts the
 * fixture's raw and page into the vault and asks Obsidian's own resolver
 * (metadataCache + resolveSubpath) where every link goes; each must land on
 * the heading it was made from. It also records, per heading, which link forms
 * resolve at all, so a failure says what would have worked.
 *
 * The fixture is contents_list's output (tests/test_contents_links_fixture.py
 * pins it); the VMs have no Python.
 */

const fs = require("fs");
const path = require("path");
const { test, expect } = require("./_helpers");

const FIXTURE = JSON.parse(fs.readFileSync(path.join(__dirname, "_contents-links.json"), "utf8"));

test.describe("athena-25: Contents links resolve in Obsidian", () => {
  test("every Contents link lands on its heading", async ({ obsidian }, testInfo) => {
    const r = await obsidian.page.evaluate(async (fx) => {
      const app = window.app;
      const folder = fx.raw_rel.split("/").slice(0, -1).join("/");
      if (folder && !app.vault.getAbstractFileByPath(folder)) await app.vault.createFolder(folder);
      const made = [];
      const put = async (p, body) => {
        const old = app.vault.getAbstractFileByPath(p);
        if (old) await app.vault.delete(old);
        const f = await app.vault.create(p, body);
        made.push(f);
        return f;
      };
      const raw = await put(fx.raw_rel, fx.raw);
      const page = await put(fx.page_path, fx.page);
      const want = fx.expected.length;
      const deadline = Date.now() + 20000;
      let rc = null, pc = null;
      while (Date.now() < deadline) {
        rc = app.metadataCache.getFileCache(raw);
        pc = app.metadataCache.getFileCache(page);
        const nl = ((pc && pc.links) || []).filter((l) => l.link.includes("#")).length;
        if (rc && rc.headings && rc.headings.length >= want && nl >= want) break;
        await new Promise((res) => setTimeout(res, 200));
      }
      // Obsidian's `obsidian` module is handed to plugins by its plugin loader;
      // the page's window.require is Electron's, which has no such module (the
      // 12-03 row: api unreachable on both VMs). A throwaway plugin passes the
      // real resolveSubpath out, and is unloaded and deleted below.
      const PROBE = "athena-25-probe";
      const pdir = `${app.vault.configDir}/plugins/${PROBE}`;
      const probe = { made: false, loaded: false, error: null };
      try {
        if (!(await app.vault.adapter.exists(pdir))) await app.vault.adapter.mkdir(pdir);
        await app.vault.adapter.write(`${pdir}/manifest.json`, JSON.stringify({
          id: PROBE, name: "athena-25 probe", version: "0.0.1", minAppVersion: "0.15.0",
          description: "test-only: exposes obsidian.resolveSubpath to the spec", author: "athena", isDesktopOnly: false }));
        await app.vault.adapter.write(`${pdir}/main.js`,
          'const o = require("obsidian");\n' +
          "module.exports = class extends o.Plugin {\n" +
          "  onload() { window.__athena25ResolveSubpath = o.resolveSubpath; }\n" +
          "  onunload() { delete window.__athena25ResolveSubpath; }\n};\n");
        probe.made = true;
        await app.plugins.loadManifests();
        await app.plugins.enablePlugin(PROBE);  // not ...AndSave: nothing persists
        probe.loaded = typeof window.__athena25ResolveSubpath === "function";
      } catch (e) { probe.error = String(e && e.message || e); }
      const api = probe.loaded ? { resolveSubpath: window.__athena25ResolveSubpath } : null;
      const hasApi = !!api;
      const resolve = (linkpath, sub) => {
        const dest = app.metadataCache.getFirstLinkpathDest(linkpath, fx.page_path);
        if (!dest) return { dest: null, heading: null };
        const cache = app.metadataCache.getFileCache(dest);
        if (!hasApi || !cache) return { dest: dest.path, heading: null };
        const res = api.resolveSubpath(cache, "#" + sub);
        return { dest: dest.path, heading: res && res.type === "heading" ? res.current.heading : null };
      };
      const links = ((pc && pc.links) || [])
        .filter((l) => l.link.includes("#"))
        .map((l) => {
          const i = l.link.indexOf("#");
          return { link: l.link, display: l.displayText, ...resolve(l.link.slice(0, i), l.link.slice(i + 1)) };
        });
      const forms = {};
      for (const [heading, cands] of Object.entries(fx.candidates)) {
        forms[heading] = {};
        for (const [name, form] of Object.entries(cands)) forms[heading][name] = resolve(fx.raw_rel, form).heading;
      }
      const out = {
        api: hasApi,
        probe,
        cachedHeadings: ((rc && rc.headings) || []).map((h) => [h.level, h.heading]),
        links,
        forms,
      };
      for (const f of made.reverse()) { try { await app.vault.delete(f); } catch (e) { /* best effort */ } }
      try { await app.plugins.disablePlugin(PROBE); } catch (e) { /* not loaded */ }
      try { if (await app.vault.adapter.exists(pdir)) await app.vault.adapter.rmdir(pdir, true); } catch (e) { /* ok */ }
      out.probeLeft = typeof window.__athena25ResolveSubpath === "function" || (await app.vault.adapter.exists(pdir));
      try { const d = app.vault.getAbstractFileByPath(folder); if (d) await app.vault.delete(d, true); } catch (e) { /* ok */ }
      return out;
    }, FIXTURE);

    await testInfo.attach("contents-links.json", { body: JSON.stringify(r, null, 2), contentType: "application/json" });

    // Attachments don't come back from the VMs, so the evidence rides in the messages.
    const evidence = JSON.stringify({ probe: r.probe, links: r.links, cachedHeadings: r.cachedHeadings });
    expect(r.api, `Obsidian's resolveSubpath reachable through the probe plugin: ${evidence}`).toBe(true);
    expect(r.probeLeft, "the probe plugin is unloaded and deleted").toBe(false);
    expect(r.links.length, evidence).toBe(FIXTURE.expected.length);
    // Every heading judged in one pass: the first miss used to hide the other 14.
    const misses = r.links
      .map((l, i) => ({ link: l.link, dest: l.dest, got: l.heading, want: FIXTURE.expected[i],
                        forms: r.forms[FIXTURE.expected[i]] }))
      .filter((m) => m.dest !== FIXTURE.raw_rel || m.got !== m.want);
    expect(misses, `${misses.length} of ${r.links.length} links miss; every heading's forms: ` +
      JSON.stringify(r.forms)).toEqual([]);
  });
});

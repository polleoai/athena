"use strict";

/**
 * backend-capture.js: read what the Python `kb add` fallback actually did.
 *
 * When the plugin's browser capture can't read a page (a PDF, say), it runs
 * the Python `kb add <url>`, a full ingest: it saves the raw AND creates the
 * wiki page. The plugin used to re-read the raw under a slug it had guessed
 * from the URL; for arxiv.org/pdf/<id> that guess misses the backend's
 * arxiv-<id>.md, so a capture that worked was reported "No content
 * captured." (2026-11-22). These read the backend's own output and files.
 */
const fs = require("fs");
const path = require("path");
const { readText } = require("../../scripts/lib/safe-write"); // no page through a link out of the vault

/** The vault-relative raw path from the backend's last safe "Saved:" line,
 *  or null. The output includes stderr, which can echo text from the
 *  captured page, so a line is used only when it names a .md file inside
 *  the vault's raw/ tree: the plugin reads that file and hands it on. */
function savedRawPath(output, vaultPath) {
  const all = [...String(output || "").matchAll(/^\s*Saved:\s*(.+?)\s*$/gm)];
  for (let i = all.length - 1; i >= 0; i--) {
    const rel = _insideRaw(all[i][1], vaultPath);
    if (rel) return rel;
  }
  return null;
}

/** The disk's own spelling of `p` (links resolved, letter case as on disk) when
 *  it exists, else path.resolve(p). On APFS ~/projects and ~/Projects are one
 *  directory: the CLI prints one spelling, Obsidian may hold the other (12-20). */
function _onDisk(p) {
  try { return fs.realpathSync.native(p); } catch { return path.resolve(p); }
}

/** True when a and b name the same place on disk, whatever their letter case. */
function samePath(a, b) {
  return _onDisk(a) === _onDisk(b);
}

/** `p` relative to `root` ("/"-separated) when p is root or below it on disk,
 *  else null. Not a prefix match: /x/athena-old is not under /x/athena. */
function relInside(p, root) {
  const r = _onDisk(root), a = _onDisk(p);
  if (a !== r && !a.startsWith(r + path.sep)) return null;
  return path.relative(r, a).split(path.sep).join("/");
}

function _insideRaw(p, vaultPath) {
  if (!vaultPath || !p.endsWith(".md")) return null;
  // Both sides through _onDisk: a raw/ that is a link resolves like the file does.
  const raw = _onDisk(path.join(vaultPath, "raw"));
  const abs = _onDisk(path.resolve(vaultPath, p));
  if (!abs.startsWith(raw + path.sep)) return null;
  return "raw/" + path.relative(raw, abs).split(path.sep).join("/");
}

/** The wiki page whose frontmatter lists rawRel (raw_path or raw_paths):
 *  { pageName, summary }, or null. */
function wikiPageForRaw(vaultPath, rawRel) {
  if (!vaultPath || !rawRel) return null;
  const root = path.join(vaultPath, "wiki", "format");
  let dirs = [];
  try { dirs = fs.readdirSync(root); } catch { return null; }
  const esc = rawRel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const listed = new RegExp(`^(?:raw_path:|\\s+-)\\s*"?${esc}"?\\s*$`, "m");
  for (const d of dirs) {
    let files = [];
    try { files = fs.readdirSync(path.join(root, d)); } catch { continue; }
    for (const f of files) {
      if (!f.endsWith(".md") || f.startsWith("_")) continue;
      let text = "";
      try { text = readText(vaultPath, path.join(root, d, f)); } catch { continue; }
      const fm = text.match(/^---\n([\s\S]*?)\n---/);
      if (!fm || !listed.test(fm[1])) continue;
      const sm = fm[1].match(/^summary:\s*(.*)$/m);
      let summary = sm ? sm[1].trim() : null;
      if (summary && summary.startsWith('"')) {
        try { summary = JSON.parse(summary); } catch { summary = summary.replace(/^"|"$/g, ""); }
      }
      return { pageName: f.replace(/\.md$/, ""), summary };
    }
  }
  return null;
}

module.exports = { savedRawPath, wikiPageForRaw, samePath, relInside };

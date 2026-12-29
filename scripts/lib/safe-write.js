/**
 * safe-write.js: the plugin's and capture-deep's writes into a vault (the JS side of
 * bin/lib/safe_write.py; the rules are the same and are explained there).
 *
 * Security Rule 2: never write outside the vault, links included. A vault from someone
 * else can hold a link at a name Athena is about to write, or a linked folder on the way
 * (security review of 1.10.0). A refusal throws, before anything is written, with
 * code "EPERM" and unsafePath = true.
 */
"use strict";

const fs = require("fs");
const path = require("path");

function refuse(p, why) {
  const e = new Error(`refused: ${why}: ${p}`);
  e.code = "EPERM";
  e.unsafePath = true;
  throw e;
}

// The disk's own spelling and links resolved (letter case too, on macOS and Windows).
function onDisk(p) {
  try { return fs.realpathSync.native(p); } catch { return null; }
}

/** Is `p` the root or below it, by where it really is? A part that doesn't exist yet is
 *  placed by its nearest existing folder. */
function inside(p, root) {
  const r = onDisk(root);
  if (!r) return false;
  let cur = path.resolve(p);
  for (;;) {
    const real = onDisk(cur);
    if (real) return real === r || real.startsWith(r.endsWith(path.sep) ? r : r + path.sep);
    let st = null;
    try { st = fs.lstatSync(cur); } catch { /* nothing there: look at its folder */ }
    if (st) return false; // a link that leads nowhere
    const up = path.dirname(cur);
    if (up === cur) return false;
    cur = up;
  }
}

/** The file a write to `p` really lands in, or a refusal. */
function realTarget(root, p) {
  const abs = path.resolve(p);
  if (!inside(path.dirname(abs), root)) refuse(abs, "its folder is outside the vault");
  let st = null;
  try { st = fs.lstatSync(abs); } catch { return abs; }
  if (!st.isSymbolicLink()) return abs;
  const real = onDisk(abs);
  if (!real || !inside(real, root)) refuse(abs, "it is a link that leads outside the vault");
  return real;
}

/** A file that Obsidian shows as a note: by the path as it is written or by the real one (safe_write.is_note). */
function isNote(root, p) {
  const abs = path.resolve(p), top = onDisk(root) || root, real = path.join(onDisk(path.dirname(abs)) || path.dirname(abs), path.basename(abs));
  return [[path.resolve(root), abs], [top, abs], [top, onDisk(abs) || real]].some(([from, to]) => {
    const rel = path.relative(from, to);
    return /\.md$/i.test(rel) && !rel.split(path.sep).some((s) => s.startsWith("."));
  });
}

/** `text` as it may be written to `p`, which is checked first (realTarget): a note is judged as a whole first, as in
 *  safe_write.py. Never throws: the write happens, and never unjudged. */
function settled(root, p, text) {
  const target = realTarget(root, p);
  if (!isNote(root, p)) return text;
  const rel = path.basename(target);
  const { settle, flat, dataviewNames } = require("./note-safety");
  try {
    let was = "";
    try { if (fs.lstatSync(target).isFile()) was = fs.readFileSync(target, "utf8"); } catch { /* a new note */ } // vault-read-ok: the target, checked by realTarget
    return settle(String(text), was, dataviewNames(root));
  } catch (e) {
    console.error(`[athena] ${rel}: the check for active code failed (${e.message}). It was written as plain text.`);
    return flat(String(text));
  }
}

function writeText(root, p, text) {
  const target = realTarget(root, p);
  text = settled(root, p, text);
  // A hard link shares its contents with a name that may be outside: replace it.
  try { if (fs.lstatSync(target).nlink > 1) fs.unlinkSync(target); } catch { /* not there yet */ }
  fs.writeFileSync(target, text);
  return target;
}

function mkdir(root, dir) {
  if (!inside(dir, root)) refuse(dir, "the folder is outside the vault");
  fs.mkdirSync(dir, { recursive: true });
}

function rename(root, from, to) {
  if (!inside(path.dirname(path.resolve(from)), root)) refuse(from, "its folder is outside the vault"); // a move deletes it there
  if (!inside(path.dirname(path.resolve(to)), root)) refuse(to, "its folder is outside the vault");
  // A file that becomes a note this way (from a hidden folder, another ending) was never judged.
  let plain = false;
  try { plain = fs.lstatSync(from).isFile() && isNote(root, to) && !isNote(root, from); } catch { /* the move below says what is wrong */ }
  if (plain) {
    try { if (fs.lstatSync(to).isSymbolicLink()) fs.unlinkSync(to); } catch { /* not there yet */ }
    writeText(root, to, fs.readFileSync(from, "utf8")); // vault-read-ok: `from` was checked above
    fs.unlinkSync(from);
    return;
  }
  fs.renameSync(from, to); // replaces a link at `to`, never follows it
}

/**
 * The text of a file in the vault; `p` absolute or relative to `root`. Refused when a link
 * leads outside, so nothing in a vault brings another file of the user's into a page or to
 * a model. The plugin has no other reader (tests/test-vault-writes.js).
 */
function readText(root, p) {
  const abs = path.resolve(root, p);
  realTarget(root, abs);
  return fs.readFileSync(abs, "utf8"); // vault-read-ok: checked on the line above
}

/** vault.create / vault.modify, checked first: Obsidian writes through a link. `app` is Obsidian's. */
async function vaultCreate(app, rel, text) {
  text = settled(app.vault.adapter.basePath, path.join(app.vault.adapter.basePath, rel), text);
  return app.vault.create(rel, text); // vault-write-ok: checked on the line above
}

async function vaultModify(app, file, text) {
  text = settled(app.vault.adapter.basePath, path.join(app.vault.adapter.basePath, file.path), text);
  return app.vault.modify(file, text); // vault-write-ok: checked on the line above
}

/**
 * The file a page's raw_path names, or null when that isn't a file in the vault's raw/
 * folder. raw_path is the page's word, and a page can come from someone else.
 */
function rawSource(root, rel) {
  if (typeof rel !== "string" || rel.includes("\0")) return null;
  const parts = rel.replace(/\\/g, "/").split("/");
  if (parts.length < 2 || parts[0] !== "raw" || parts.some((s) => s === "" || s === "." || s === "..")) return null;
  const p = path.join(root, ...parts);
  try { if (!fs.statSync(p).isFile()) return null; } catch { return null; }
  return inside(p, path.join(root, "raw")) && inside(p, root) ? p : null;
}

module.exports = { inside, realTarget, readText, writeText, mkdir, rename, vaultCreate, vaultModify, rawSource };

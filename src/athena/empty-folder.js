"use strict";

/**
 * empty-folder.js: where a model that reads captured text starts.
 *
 * Not in the vault. A program can take settings from the folder it starts in, or run git
 * there, and git runs programs that a repository names: a vault from someone else could
 * bring both. The text is in the prompt, so the program needs nothing from the vault.
 */
const fs = require("fs");
const os = require("os");
const path = require("path");

/** A new, empty, private folder: { path, remove() }. remove() waits for a program that is just ending. */
function emptyFolder() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "athena-page-"));
  return { path: dir, remove: () => fs.rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 }, () => {}) };
}

module.exports = { emptyFolder };

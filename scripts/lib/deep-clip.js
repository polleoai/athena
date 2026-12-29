"use strict";
/**
 * deep-clip.js: the clip file capture-deep.js writes to clippings/ (#249).
 * Pure Node, no browser, so the suite can check what a hostile post's text
 * becomes in the note.
 *
 *   composeDeepClip({ pageTitle, url, isXArticle, body, bodyIsMarkdown,
 *                     images, commentText, capturedAt, names }) -> file content
 *   (names: note-safety's dataviewNames(vault), the vault's own prefixes)
 *
 * bodyIsMarkdown: the body came from the in-page X Article serializer
 * (already markdown); otherwise it is page text (innerText, JSON-LD).
 */
const path = require("path");
const { yamlStr, mdBlock, defuse, markdownUrl } = require("./note-safety");

function composeDeepClip({ pageTitle, url, isXArticle, body, bodyIsMarkdown, images, commentText, capturedAt, names }) {
  // #249: page text stays text; image targets are http(s) only.
  // Judged here, before settle sees it: what this page brought earlier counts as the user's there.
  const text = bodyIsMarkdown ? defuse(String(body || ""), names) : mdBlock(body || "");
  const imageMd = Array.from(images || []).map(markdownUrl).filter(Boolean)
    .map((u) => `![View image](${u})`)
    .join("\n\n");

  // Comment section, if scrape yielded anything. process_clip's
  // _queue_referenced_urls scans the whole body so github/arxiv URLs
  // in comments get queued automatically — no separate integration
  // point needed here.
  const commentsMd = commentText
    ? `\n\n## Comments\n\n${mdBlock(commentText)}\n`
    : "";

  return (
    `---\n` +
    `title: ${yamlStr(pageTitle)}\n` +  // #248: a real serializer
    `source: ${yamlStr(url)}\n` +
    `captured_at: "${capturedAt || new Date().toISOString()}"\n` +
    `clipped_via: "deep-capture"\n` +
    `tags:\n` +
    `  - "clippings"\n` +
    `---\n\n` +
    `${isXArticle ? "" : "## Feed post\n\n"}` +
    `${text}\n\n` +
    `${imageMd}\n` +
    `${commentsMd}`
  );
}

/** Where capture-deep writes its clip: clippings/ (autoingest takes it), or
 *  ATHENA_DEEP_CLIP_DIR when kb add asks for a folder nobody watches so it can
 *  process the clip itself without racing autoingest. Ignored unless it is
 *  inside the vault. */
function deepClipDir(vaultRoot, env) {
  const root = path.resolve(vaultRoot);
  const want = (env || {}).ATHENA_DEEP_CLIP_DIR;
  if (want) {
    const abs = path.resolve(root, want);
    if (abs.startsWith(root + path.sep)) return abs;
  }
  return path.join(root, "clippings");
}

module.exports = { composeDeepClip, deepClipDir };

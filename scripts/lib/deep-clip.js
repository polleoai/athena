"use strict";
/**
 * deep-clip.js: the clip file capture-deep.js writes to clippings/ (#249).
 * Pure Node, no browser, so the suite can check what a hostile post's text
 * becomes in the note.
 *
 *   composeDeepClip({ pageTitle, url, isXArticle, body, bodyIsMarkdown,
 *                     images, commentText, capturedAt }) -> file content
 *
 * bodyIsMarkdown: the body came from the in-page X Article serializer
 * (already markdown); otherwise it is page text (innerText, JSON-LD).
 */
const { yamlStr, mdBlock, markdownUrl } = require("./note-safety");

function composeDeepClip({ pageTitle, url, isXArticle, body, bodyIsMarkdown, images, commentText, capturedAt }) {
  // #249: page text stays text; image targets are http(s) only.
  const text = bodyIsMarkdown ? String(body || "") : mdBlock(body || "");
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

module.exports = { composeDeepClip };

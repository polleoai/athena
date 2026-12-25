"use strict";

/**
 * One URL per inbox/url-resolved.tsv row: its third column. Mirrors
 * bin/lib/url_status.py (norm_url, is_url_row), so the plugin and the CLI
 * agree on which rows and pages are "this URL".
 *
 * Witnessed 2026-12-15: the plugin's tracking fallback dropped every row
 * CONTAINING the captured URL, and findDuplicate matched a URL anywhere in a
 * page's first 600 characters, so github.com/Example-Org (a profile) was
 * "already in the knowledge base" as github.com/Example-Org/Widget.
 */

// Same tracking parameters as url_status._TRACKING_RE.
const TRACKING = /[?&](utm_\w+|s|t|rcm|ref|usp|si|igsh|fbclid)=[^&]*/g;

/** url_status.norm_url: lowercased, tracking params dropped, then trailing
 *  slashes (the order cleanCaptureUrl strips them in). */
function normUrl(url) {
  let u = String(url || "").trim().toLowerCase();
  u = u.replace(TRACKING, "").replace(/[?&]$/, "");
  return u.replace(/\/+$/, "");
}

function _rowUrl(line) {
  const parts = String(line).replace(/\r$/, "").split("\t");
  return parts.length >= 3 && parts[2].trim() ? parts[2] : null;
}

/** The tsv text with <url>'s own rows removed and <row> appended (one per line). */
function replaceUrlRow(tsvText, url, row) {
  const want = normUrl(url);
  const kept = String(tsvText || "").split("\n")
    .filter((l) => l.trim() && !((u) => u !== null && normUrl(u) === want)(_rowUrl(l)));
  kept.push(row);
  return kept.join("\n") + "\n";
}

// A frontmatter value: "double-quoted", 'single-quoted' or bare (url_status._VALUE).
const VALUE = `(?:"([^"]*)"|'([^']*)'|(\\S+))`;
function urlOf(m) {
  const v = (m.slice(1).find((g) => g !== undefined) || "").trim();
  return /^https?:\/\//.test(v) ? v : null;
}

/** The raw file names (<slug>.md) a page's text links or lists
 *  (url_status.raw_names_in): exact names, never a tail of a longer one. */
function rawNamesIn(text) {
  const out = new Set();
  for (const m of String(text || "").matchAll(/raw\/[^\s"'|\][]*?([^/\s"'|\][]+\.md)/g)) out.add(m[1]);
  return out;
}

/** A page's own URLs: its frontmatter `url:` and a merged page's `urls:`
 *  list (url_status.page_urls). Never a URL the body mentions. */
function pageUrls(text) {
  const fm = /^---\s*\n([\s\S]*?)\n---/.exec(String(text || "").replace(/\r\n/g, "\n"));
  if (!fm) return [];
  const out = [];
  let inList = false;
  for (const line of fm[1].split("\n")) {
    if (inList) {
      const item = new RegExp("^\\s+-\\s*" + VALUE + "\\s*$").exec(line);
      if (item && urlOf(item)) { out.push(urlOf(item)); continue; }
      if (/^[ \t]/.test(line) && line.trim()) continue;
      inList = false;
    }
    const one = new RegExp("^url:\\s*" + VALUE + "\\s*$").exec(line);
    if (one && urlOf(one)) out.push(urlOf(one));
    else if (/^urls:\s*$/.test(line)) inList = true;
  }
  return out;
}

module.exports = { normUrl, replaceUrlRow, pageUrls, rawNamesIn };

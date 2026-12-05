"use strict";
/**
 * url-clean.js: the capture URL the plugin works with (dedupe, the raw's
 * source). One place for what used to be three hand copies in plugin.js.
 * bin/lib/url_canonical.py is the full canonicalizer; this is the part the
 * plugin applies before it hands a URL on, kept in step with it by
 * tests/test_url_canonical_x_media.py.
 *
 *   cleanCaptureUrl(u)  tracking params dropped, trailing "?"/"&"/"/" trimmed,
 *                       an X post's /video/N or /photo/N media-viewer suffix
 *                       dropped (the same post)
 */

const TRACKING = /[?&](utm_\w+|s|t|rcm|ref|usp|si|igsh|fbclid)=[^&]*/g;
const X_MEDIA = /^(https?:\/\/(?:www\.|mobile\.)?(?:x|twitter)\.com\/[A-Za-z0-9_]{1,15}\/status\/\d+)\/(?:video|photo)\/\d+\/?(?=$|[?#])/i;

function cleanCaptureUrl(u) {
  if (!u) return "";
  let s = String(u).replace(TRACKING, "").replace(/[?&]$/, "").replace(/\/+$/, "");
  s = s.replace(X_MEDIA, "$1");
  return s.replace(/\/+$/, "");
}

module.exports = { cleanCaptureUrl };

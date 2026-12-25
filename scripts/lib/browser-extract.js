"use strict";
/**
 * browser-extract.js: the scripts Athena runs INSIDE a captured page to turn its
 * DOM into markdown. Moved out of src/athena/plugin.js and scripts/capture-deep.js
 * (#249) so tests can run exactly what ships in a real Chromium page without
 * Obsidian. Each export is a JavaScript expression (a string) for
 * executeJavaScript / page.evaluate.
 */

// JS executed inside BrowserWindow/webview during chat `kb add` to
// extract page title + main text + image refs in one round-trip.
// Returns { title, text, images: [{src, alt}] }. Filters out tiny
// tracking pixels and data: URLs. Same script used by both the
// BrowserWindow and webview code paths so a regression in one stays
// in lockstep with the other.
// 1.1.0-cap-quality: proper DOM walker → markdown instead of innerText.
// innerText strips structural markup: <ul><li> becomes text-with-newlines
// (no `-`), <pre><code> becomes plain text (no fences), and CSS-line-broken
// <span>-per-glyph math (X.com renders LaTeX this way) becomes one
// character per line. The walker visits each element and emits the
// correct markdown for it. Post-processors then (a) collapse runs of
// single-Unicode-math-char lines into one line and (b) normalize
// Unicode bullet glyphs (•, ‧, ⁃) to `- `.
//
// Runs inside the browser context (BrowserWindow.executeJavaScript or
// webview.executeJavaScript) — no Node access, pure DOM.
const { BROWSER_SAFE_JS, escapeAttr } = require("./note-safety");

const BROWSER_EXTRACT_JS = `
  (function() {
    // #249: page text stays text. S = note-safety.js's in-page helpers.
    var S = ${BROWSER_SAFE_JS};
    // Inside <pre> / <code> the walk collects raw text (the code helpers fence
    // and neutralize it); elsewhere every text node is escaped.
    var _raw = null;
    var titleEl = document.querySelector('title');
    var title = titleEl ? (titleEl.innerText || '').trim() : '';

    // ── Walker: DOM node → markdown string ──
    // Recursive; respects structure for the element types that dominate
    // technical content. Skips script/style/noscript/etc. Falls through
    // to walkChildren() for unknown tags so unknown wrapper divs don't
    // break the walk.
    var SKIP_TAGS = { script: 1, style: 1, noscript: 1, meta: 1, link: 1, head: 1, svg: 1 };
    // Structural + consent chrome — never article content. When the thin-root
    // guard widens the walk to <body> (component-CMS pages whose body is
    // fragmented across siblings, so we cannot root on a clean container),
    // site nav/header/footer/aside and cookie-consent panels would otherwise
    // land in the raw. Witnessed: jpmorgan.com captured the article body but
    // also a top OneTrust cookie banner + a full footer consent manager
    // (2026-07-08). Skipping these is safe site-wide: the page title is taken
    // separately from <title>, and article bodies never live in these
    // landmarks. Keep <main>/<article> walkable.
    // <button> included: interactive controls are never article prose. Anchor:
    // jpmorgan.com chart toggles (<button class="infographic-text-version">
    // "View text Version" / infographic-in-modal "View Infographic"), 2026-07-10.
    // The chart's accessible description text + "Source:" line live in sibling
    // elements, not the button, so they survive.
    var CHROME_TAGS = { nav: 1, header: 1, footer: 1, aside: 1, button: 1 };
    var CHROME_ROLES = { navigation: 1, banner: 1, contentinfo: 1,
                         complementary: 1, search: 1, dialog: 1 };
    // Image chrome filter — referenced inside the walker AND the separate
    // image-list extractor at the bottom. Hoisted so both see it.
    function _isXcomChromeImageEarly(src) {
      if (/\\/profile_images\\//i.test(src)) return true;
      if (/abs\\.twimg\\.com\\/hashflags\\//i.test(src)) return true;
      if (/abs\\.twimg\\.com\\/emoji\\//i.test(src)) return true;
      return false;
    }
    function _hostIsXcomEarly() {
      var h = (window.location && window.location.hostname) || '';
      return /(^|\\.)x\\.com$/i.test(h) || /(^|\\.)twitter\\.com$/i.test(h);
    }
    function _htmlAttrEsc(s) { return S.escapeAttr(s); }
    // The element the walk started at. Ancestor checks stop there: what is above
    // it is page layout the walker never renders. X puts a whole Article in a
    // timeline <li>, and a check that looked past the article turned every code
    // block into one line of inline code (reported 2026-12-20).
    var _walkRoot = null;
    function _renderedAncestor(node, sel) {
      if (node === _walkRoot) return false;  // nothing above the root is rendered
      for (var e = node.parentElement; e; e = e.parentElement) {
        if (e.matches && e.matches(sel)) return true;
        if (e === _walkRoot) return false;
      }
      return false;
    }
    // Bold / italic already open around this text, so a nested <b><strong> (how X
    // writes bold) is marked once, not "****text****" (reported 2026-12-20).
    // Set only where a marker was written, and reset at every block: a marker around
    // blocks never renders in markdown, so the marks inside them must (review r1).
    var _inB = false, _inI = false;
    // Only the tags whose branch below writes a paragraph break: everything else
    // (section, figure, li outside a list...) is walked as inline text (review r2).
    var _MARK_BLOCK = /^(p|h1|h2|h3|h4|h5|h6|blockquote|pre|ul|ol|table)$/;
    function walk(node) {
      if (node && node.nodeType === 1 && (_inB || _inI) && _MARK_BLOCK.test(node.tagName.toLowerCase())) {
        var _b = _inB, _i = _inI;
        _inB = false; _inI = false;
        try { return _walkNode(node); } finally { _inB = _b; _inI = _i; }
      }
      return _walkNode(node);
    }
    function _walkNode(node) {
      if (!node) return '';
      if (node.nodeType === 3) {                             // TEXT_NODE
        // Collapse insignificant whitespace the way HTML rendering does, EXCEPT
        // inside <pre> (where whitespace is significant). Without this, DOM
        // source indentation survives into the markdown: leading spaces on a
        // line (e.g. a byline emitted as "          John China") turn it into an
        // indented CODE BLOCK, and whitespace-only text nodes between empty
        // wrapper divs render as a big gray gap in Obsidian. Explicit
        // [ \\t\\r\\n] instead of \\s — a lone \\s is collapsed by the template
        // literal to a literal "s" (the bug that silently broke the chrome
        // strip). Anchor: jpmorgan.com byline gray box, 2026-07-10.
        var _tv = node.nodeValue || '';
        if (_raw === 'pre') return _tv.replace(/\\r\\n?/g, '\\n');  // a script-set CR is a line too
        // Text whose CSS shows its line breaks (X posts are white-space:
        // pre-wrap text with no <br> or <p>): keep the breaks, or every
        // paragraph of the post runs into one. Spaces still collapse within a
        // line, and a line's leading space goes (it could start an indented
        // code block). Reported 2026-11-25.
        var _ws = '';
        try { _ws = node.parentElement ? getComputedStyle(node.parentElement).whiteSpace : ''; } catch (e) { /* keep '' */ }
        if (_raw !== 'code' && /^(pre|pre-wrap|pre-line|break-spaces)$/.test(_ws) && /[\\r\\n]/.test(_tv)) {
          return _tv.replace(/\\r\\n?/g, '\\n').split('\\n').map(function (l, i) {
            l = l.replace(/[ \\t]+/g, ' ');
            return S.escapeText(i > 0 ? l.replace(/^ /, '') : l);
          }).join('\\n');
        }
        _tv = _tv.replace(/[ \\t\\r\\n]+/g, ' ');
        return _raw === 'code' ? _tv : S.escapeText(_tv);
      }
      if (node.nodeType !== 1) return '';                     // not ELEMENT_NODE
      var tag = (node.tagName || '').toLowerCase();
      if (SKIP_TAGS[tag]) return '';
      // Drop structural + consent chrome (see CHROME_TAGS/CHROME_ROLES note).
      if (CHROME_TAGS[tag]) return '';
      if (node.getAttribute) {
        var _role = (node.getAttribute('role') || '').toLowerCase();
        if (_role && CHROME_ROLES[_role]) return '';
        if (node.getAttribute('aria-modal') === 'true') return '';
        var _idcls = ((node.id || '') + ' ' +
          (typeof node.className === 'string' ? node.className : '')).toLowerCase();
        if (/cookie|consent|onetrust|cookielaw|truste/.test(_idcls)) return '';
        // Nav / skip-link / breadcrumb / recirculation chrome that isn't a
        // semantic landmark. Component-CMS pages render the mega-menu, skip-link,
        // and "related insights" carousel as plain <div>/<li>/<a> nests, so match
        // their class TOKENS (at start or a -/_ separator, so content classes like
        // "correlated-*" / "navy-*" don't trip). Anchors (jpmorgan.com, 2026-07-09):
        // primary-navigation-sections mega-menu ("Back to menu"), skip-link,
        // related-insights__cards recirculation carousel ("Read more"/"1/8").
        if (/(?:^|[\\s_-])(?:nav(?:bar|igation)?|menu|masthead|breadcrumbs?|skip-?link|related|recommended)(?:[\\s_-]|$)/.test(_idcls)) return '';
        // Skip CSS-hidden elements. Responsive templates ship BOTH a desktop and
        // a mobile variant of the same block (only one is display:none for the
        // current viewport), so capturing hidden nodes duplicates content — e.g.
        // jpmorgan.com renders the author byline twice ("By John China" appears a
        // second time from the ...__author-container--mobile variant). EXCEPTION:
        // modals/dialogs/lightboxes are display:none until opened but hold real
        // content — a chart's accessible "text version" lives inside
        // "modal infographicModal" — so keep them and let the walk descend.
        // Anchor: jpmorgan.com --mobile byline duplicate, 2026-07-10.
        if (!/modal|dialog|lightbox|popup/.test(_idcls)) {
          try {
            var _disp = getComputedStyle(node).display;
            if (_disp === 'none') return '';
          } catch (e) { /* getComputedStyle unavailable — keep the node */ }
        }
      }
      function walkChildren() {
        var out = '';
        for (var i = 0; i < node.childNodes.length; i++) {
          out += walk(node.childNodes[i]);
        }
        return out;
      }
      // In code, markup is not markdown: keep only its text (line breaks in <pre>).
      if (_raw) return tag === 'br' ? (_raw === 'pre' ? '\\n' : ' ') : walkChildren();
      // Custom quote components (AEM cmp-pullquote, WordPress pullquote, etc.)
      // are <div> nests with a "pullquote"/"blockquote" class, NOT semantic
      // <blockquote> tags. Without this the walker scatters the quote text,
      // speaker name, title, and source link across loose paragraphs separated
      // by the component's empty wrapper divs. Render the whole component as one
      // blockquote instead. The ancestor guard prevents the nested pullquote-
      // classed children (e.g. cmp-pullquote__quote, __person--name) from being
      // re-wrapped into "> > " double quotes. Anchor: jpmorgan.com cmp-pullquote
      // (Pat Opet / Stephen Ward quotes), 2026-07-09.
      if (_idcls && /pull-?quote|blockquote|testimonial/.test(_idcls) &&
          !_renderedAncestor(node, 'blockquote,[class*="pullquote"],[class*="pull-quote"],[class*="blockquote"],[class*="testimonial"]')) {
        // A quote is a block: a mark around it can't render, so the marks inside must.
        var _qb = _inB, _qi = _inI, _qt;
        _inB = false; _inI = false;
        try { _qt = walkChildren(); } finally { _inB = _qb; _inI = _qi; }
        var _q = _qt.split('\\n').map(function (l) { return l.trim(); })
          .filter(function (l) { return l; }).map(function (l) { return '> ' + l; }).join('\\n');
        return _q ? '\\n\\n' + _q + '\\n\\n' : '';
      }
      switch (tag) {
        case 'h1': return '\\n\\n# ' + walkChildren().trim() + '\\n\\n';
        case 'h2': return '\\n\\n## ' + walkChildren().trim() + '\\n\\n';
        case 'h3': return '\\n\\n### ' + walkChildren().trim() + '\\n\\n';
        case 'h4': return '\\n\\n#### ' + walkChildren().trim() + '\\n\\n';
        case 'h5': return '\\n\\n##### ' + walkChildren().trim() + '\\n\\n';
        case 'h6': return '\\n\\n###### ' + walkChildren().trim() + '\\n\\n';
        case 'p':
        case 'div': {
          // <p> always gets paragraph breaks. <div> only when its content
          // looks like a paragraph (has direct text or inline children) —
          // wrapping <div>s should pass through cleanly.
          var inner = walkChildren();
          if (tag === 'p') return '\\n\\n' + inner.trim() + '\\n\\n';
          // For <div>: emit a break only if the content has substance
          // and isn't already block-formatted from a child element.
          if (!/\\S/.test(inner)) return inner;
          // If inner already ends with double newlines (child added them), no extra break.
          if (/\\n\\n\\s*$/.test(inner)) return inner;
          return inner + '\\n';
        }
        case 'br': return '\\n';
        case 'hr': return '\\n\\n---\\n\\n';
        // Mark once (see _inB above).
        case 'strong':
        case 'b': {
          if (_inB) return walkChildren();
          var _bt;
          _inB = true;
          try { _bt = walkChildren(); } finally { _inB = false; }
          // Around blocks a marker never closes: write the blocks alone.
          return /\\n[ \\t]*\\n/.test(_bt) ? _bt : '**' + _bt + '**';
        }
        case 'em':
        case 'i': {
          if (_inI) return walkChildren();
          var _it;
          _inI = true;
          try { _it = walkChildren(); } finally { _inI = false; }
          return /\\n[ \\t]*\\n/.test(_it) ? _it : '*' + _it + '*';
        }
        case 'code': {
          // Inline code unless inside <pre>. The <pre> branch handles
          // the fence; <pre><code> double-emit would otherwise produce
          // \`\`\`x\`\`\` shapes.
          var _wasRaw = _raw; _raw = 'code';
          var _code = walkChildren();
          _raw = _wasRaw;
          return S.inlineCode(_code, true);
        }
        case 'pre': {
          var _wasPre = _raw; _raw = 'pre';
          var content = walkChildren();
          _raw = _wasPre;
          // In a one-line context (a list item or table cell joins its lines, a
          // heading or link would leave the code's lines outside both itself
          // and the fence) the code is one inline span, neutralized as such.
          if (_renderedAncestor(node, 'li,td,th,h1,h2,h3,h4,h5,h6,a')) {
            return S.inlineCode(content, true);
          }
          // Fenced longer than any backtick run inside, so the code can't close it.
          return S.codeBlock(content);
        }
        case 'blockquote': {
          var quoted = walkChildren().trim();
          var quotedLines = quoted.split('\\n').map(function(l) { return '> ' + l; }).join('\\n');
          return '\\n\\n' + quotedLines + '\\n\\n';
        }
        case 'a': {
          var href = node.getAttribute('href') || '';
          var linkText = walkChildren().trim();
          // resolved against the page first (GitHub writes "/owner/repo").
          var safeHref = S.markdownUrl(S.absoluteUrl(href, document.baseURI));  // http(s) only
          // Text with blocks in it (a blank line, or a line that starts a heading,
          // quote, list item, table row or fence: a card, <a><h3/><p/></a>) can't
          // be one markdown link: its blocks are written as blocks and the
          // address after them, on its own line. Any other line break (text
          // split by <div>s or a <br>, in a list item or table cell) is a space.
          var blocky = /\\n[ \\t]*\\n|(^|\\n)[ \\t]*(#{1,6}[ \\t]|>|[-*+][ \\t]|\\d{1,9}[.)][ \\t]|\\||\\x60{3}|~{3})/.test(linkText);
          if (safeHref && blocky) return linkText + '\\n\\n' + safeHref;
          var oneLine = linkText.replace(/[ \\t]*\\n[ \\t]*/g, ' ');
          if (safeHref && oneLine && oneLine !== S.escapeText(href) && oneLine !== S.escapeText(safeHref)) {
            return '[' + oneLine + '](' + safeHref + ')';
          }
          return linkText || S.escapeText(href);
        }
        case 'ul': {
          var lis = [];
          for (var i = 0; i < node.children.length; i++) {
            if (node.children[i].tagName === 'LI') lis.push(node.children[i]);
          }
          if (lis.length === 0) return walkChildren();
          var ulItems = lis.map(function(li) {
            var liText = '';
            for (var j = 0; j < li.childNodes.length; j++) liText += walk(li.childNodes[j]);
            return '- ' + liText.trim().replace(/\\n+/g, ' ');
          }).join('\\n');
          return '\\n\\n' + ulItems + '\\n\\n';
        }
        case 'ol': {
          var olis = [];
          for (var i = 0; i < node.children.length; i++) {
            if (node.children[i].tagName === 'LI') olis.push(node.children[i]);
          }
          if (olis.length === 0) return walkChildren();
          var olItems = olis.map(function(li, idx) {
            var liText = '';
            for (var j = 0; j < li.childNodes.length; j++) liText += walk(li.childNodes[j]);
            return (idx + 1) + '. ' + liText.trim().replace(/\\n+/g, ' ');
          }).join('\\n');
          return '\\n\\n' + olItems + '\\n\\n';
        }
        case 'table': {
          // Only emit a markdown table if there are real <tr> rows. Some
          // sites use <table> for layout — those fall through to
          // walkChildren() and get text concatenation, which is fine.
          var rows = node.querySelectorAll('tr');
          if (rows.length === 0) return walkChildren();
          var mdRows = [];
          for (var r = 0; r < rows.length; r++) {
            var cells = rows[r].children;
            var cellMd = [];
            for (var c = 0; c < cells.length; c++) {
              var cell = '';
              for (var k = 0; k < cells[c].childNodes.length; k++) {
                cell += walk(cells[c].childNodes[k]);
              }
              cellMd.push(cell.trim().replace(/\\|/g, '\\\\|').replace(/\\n+/g, ' '));
            }
            mdRows.push('| ' + cellMd.join(' | ') + ' |');
          }
          if (mdRows.length > 1) {
            var n = (rows[0].children || []).length || 1;
            var sep = '|' + new Array(n + 1).join(' --- |');
            mdRows.splice(1, 0, sep);
          }
          return '\\n\\n' + mdRows.join('\\n') + '\\n\\n';
        }
        case 'img': {
          // Inline images at their natural DOM position so a post with
          // the image at the top doesn't end up with the image at the
          // bottom of the captured markdown. Apply the same chrome
          // filter + size threshold that the separate images list uses
          // so we don't emit avatars / hashflags / sub-50px decorations.
          var imgSrc = node.currentSrc || node.src || node.getAttribute('src') || '';
          if (!/^https?:\\/\\//i.test(imgSrc)) return '';
          var imgW = node.naturalWidth || node.width || 0;
          var imgH = node.naturalHeight || node.height || 0;
          if (imgW > 0 && imgW < 50) return '';
          if (imgH > 0 && imgH < 50) return '';
          if (_hostIsXcomEarly() && _isXcomChromeImageEarly(imgSrc)) return '';
          var imgAlt = (node.alt || '').trim() || 'Image';
          return '\\n\\n<img src="' + _htmlAttrEsc(imgSrc) + '" alt="' + _htmlAttrEsc(imgAlt) + '" width="600">\\n\\n';
        }
        default: return walkChildren();
      }
    }

    // ── Post-processor 1: collapse runs of single-character math lines ──
    // X.com renders inline LaTeX as one <span> per character with CSS
    // line-breaks; the walker honors them, producing 35-line "formulas".
    // Detect runs of ≥3 single-char lines drawn from Mathematical
    // Alphanumeric Symbols (𝐴 etc.), Greek (α–ω), math operators (∑ ∇ √),
    // brackets, and operators, then concatenate into one line.
    function isMathChar(s) {
      // Page text is escaped (#249): read "\\[" as "[" and "&lt;" as "<".
      if (s === '&lt;') s = '<';
      else if (s && s.length === 2 && s.charAt(0) === '\\\\') s = s.charAt(1);
      if (!s || s.length > 2) return false;
      var cp = s.codePointAt(0);
      if (cp >= 0x1D400 && cp <= 0x1D7FF) return true;   // math alphanumerics
      if (cp >= 0x0370 && cp <= 0x03FF) return true;     // Greek/Coptic
      if (cp >= 0x2200 && cp <= 0x22FF) return true;     // math operators
      if (cp >= 0x27C0 && cp <= 0x27EF) return true;     // misc math symbols A
      if (cp >= 0x2980 && cp <= 0x29FF) return true;     // misc math symbols B
      if ('()[]{}+-*/=<>√^_,.|·'.indexOf(s) >= 0) return true;
      if (cp >= 0x30 && cp <= 0x39) return true;          // digits 0-9
      return false;
    }
    function collapseMathExplosion(text) {
      var lines = text.split('\\n');
      var out = [];
      var buf = [];
      function flush() {
        if (buf.length >= 3) out.push(buf.join(''));
        else if (buf.length > 0) for (var k = 0; k < buf.length; k++) out.push(buf[k]);
        buf = [];
      }
      for (var i = 0; i < lines.length; i++) {
        var t = lines[i].trim();
        if (t && isMathChar(t)) {
          buf.push(t);
        } else {
          flush();
          out.push(lines[i]);
        }
      }
      flush();
      return out.join('\\n');
    }

    // ── Post-processor 2: normalize Unicode bullets to markdown ──
    // X.com (and many sites) renders bullets as Unicode glyphs prepended
    // to a paragraph rather than semantic <li>. Catch the common ones.
    function normalizeUnicodeBullets(text) {
      var bulletClass = '[\\u2022\\u2023\\u2043\\u25E6\\u25AA\\u25AB\\u25B8\\u25CF\\u25CB\\u00B7\\u2190-\\u2199]';
      return text.split('\\n').map(function(line) {
        return line.replace(new RegExp('^(\\\\s*)' + bulletClass + '\\\\s+'), '$1- ');
      }).join('\\n');
    }

    // ── Post-processor 3: collapse runs of 3+ blank lines ──
    function normalizeBlankRuns(text) {
      // Strip trailing spaces on each line FIRST so whitespace-only lines
      // (DOM source indentation between empty wrapper divs) become truly empty,
      // then collapse blank runs. Otherwise a run of "      \\n" lines survives
      // as a big gray gap in Obsidian. Literal-space + \\n only — no \\s/\\t,
      // which the enclosing template literal corrupts. Anchor: jpmorgan.com
      // byline gray box, 2026-07-10.
      return text.replace(/ +\\n/g, '\\n').replace(/\\n{3,}/g, '\\n\\n').trim();
    }

    // ── Post-processor 4: X.com chrome strip ──
    // X.com (and twitter.com) wraps every post with leading + trailing
    // engagement counters, plus footer/sidebar/replies. The timestamp
    // signature is the anchor: every post ends with one of
    //   "3:52 AM · May 14, 2026 · 43.9K Views"
    //   "3:52 PM · Mar 14, 2026"
    // After the timestamp there's typically one more block of short
    // numeric lines (replies/RTs/likes/bookmarks) and then chrome
    // (Trending, More replies, "Show this thread"). We keep through
    // the timestamp + first post-timestamp counter block, drop after.
    //
    // Leading chrome: known string markers + a run of standalone short
    // numeric lines at the top get dropped. Conservative — only short
    // numeric-looking lines, not any line that happens to start with a
    // digit (those could be legit "5 things to know" prose).
    function isXcomHost() {
      var h = (window.location && window.location.hostname) || '';
      return /(^|\\.)x\\.com$/i.test(h) || /(^|\\.)twitter\\.com$/i.test(h);
    }
    var LEADING_CHROME_STRINGS = [
      'see new posts', 'conversation', 'article', 'show more',
      'show this thread', 'more replies', 'replying to',
    ];
    // A line that is one whole link, as its text: X writes the author, handle,
    // counters and timestamp as relative links, which resolve to links;
    // the chrome checks below look at what the line says.
    function linkTextOf(line) {
      var m = /^\\[([^\\n]*)\\]\\(https?:\\/\\/[^\\s)]*\\)$/.exec(line);
      return m ? m[1] : line;
    }
    function isCounterLine(line) {
      line = linkTextOf(line);
      // Standalone short number (1-4 digits) — typical engagement count
      if (/^\\d{1,4}$/.test(line)) return true;
      // Abbreviated count like 43K, 1.2M, 100K
      if (/^\\d{1,4}(\\.\\d{1,2})?[KM]$/.test(line)) return true;
      return false;
    }
    var TIMESTAMP_RE = /\\b\\d{1,2}:\\d{2}\\s+(AM|PM)\\s+·\\s+\\w+\\s+\\d{1,2},\\s+\\d{4}\\b/;
    // "Prose" = a line substantial enough that it's almost certainly the
    // post body (or post title), not chrome. Generous: short headlines
    // like "5 things you missed" still qualify because they're ≥4 words.
    function looksLikeProseLine(line) {
      line = linkTextOf(line);
      if (!line) return false;
      if (/^#+\\s/.test(line)) return false;          // markdown heading
      if (/^\\[\\[.*\\]\\]$/.test(line)) return false; // wikilink
      if (/^\\/[a-zA-Z0-9_]/.test(line)) return false; // URL path
      if (/^@?[a-zA-Z0-9_-]{1,20}$/.test(line)) return false; // bare handle/identifier
      if (isCounterLine(line)) return false;
      if (LEADING_CHROME_STRINGS.indexOf(line.toLowerCase()) >= 0) return false;
      // Multi-word OR long OR sentence-punctuated = prose
      if (line.length >= 30) return true;
      if (/[.!?:]/.test(line)) return true;
      if (line.split(/\\s+/).length >= 4) return true;
      return false;
    }
    // X.com chrome strings that can appear anywhere in the post body
    // — typically between content and timestamp (the Premium upsell on
    // every Article page) or scattered (engagement promos). Drop on
    // sight regardless of position.
    var XCOM_CHROME_LINE_PATTERNS = [
      /^want to publish your own article\\??$/i,
      /^upgrade to premium\\??$/i,
      /^read \\d+ repl(y|ies)$/i,
      /^show this thread$/i,
      /^show more$/i,
    ];
    function isXcomChromeLine(line) {
      line = linkTextOf(line);
      for (var i = 0; i < XCOM_CHROME_LINE_PATTERNS.length; i++) {
        if (XCOM_CHROME_LINE_PATTERNS[i].test(line)) return true;
      }
      return false;
    }
    // Drop runs of ≥3 consecutive counter lines (blank-separated) from
    // a given line slice. Returns the filtered array. Used to scrub the
    // engagement-counter blocks X.com inlines in MULTIPLE places: the
    // hover-preview at the top, the metric strip between title and body,
    // and any others. Post-timestamp counters are NOT touched (we apply
    // this only to the pre-timestamp region).
    function dropCounterRuns(srcLines) {
      var out = [];
      var buf = [];          // counter lines + intermediate blanks
      var counterCount = 0;
      function flush() {
        if (counterCount >= 3) {
          // Drop the whole buffer (counters + interstitial blanks)
        } else {
          for (var k = 0; k < buf.length; k++) out.push(buf[k]);
        }
        buf = [];
        counterCount = 0;
      }
      for (var i = 0; i < srcLines.length; i++) {
        var t = srcLines[i].trim();
        if (!t) {
          if (counterCount > 0) buf.push(srcLines[i]);
          else out.push(srcLines[i]);
          continue;
        }
        if (isCounterLine(t)) {
          buf.push(srcLines[i]);
          counterCount++;
          continue;
        }
        // Non-counter, non-blank: end of current run
        flush();
        out.push(srcLines[i]);
      }
      flush();
      return out;
    }
    function cleanupXcomChrome(text) {
      if (!isXcomHost()) return text;
      var lines = text.split('\\n');

      // ── Step 0: drop X.com chrome strings anywhere in the text ──
      // Handles the "Want to publish your own Article? Upgrade to Premium"
      // banner X shows on every Article page to non-Premium viewers, plus
      // engagement prompts ("Read N replies", "Show this thread") that
      // get rendered inline with the post.
      lines = lines.filter(function(line) { return !isXcomChromeLine(line.trim()); });

      // ── Step 0.5: drop counter runs from the pre-timestamp region ──
      // X.com renders engagement counter blocks (5/16/49/43K) in
      // multiple positions: hover-preview at top, metric strip between
      // title and body. Strip any ≥3-counter run before the timestamp.
      // The post-bottom counters are kept separate by the footer
      // consolidation; they're not in the pre-timestamp region.
      var preTsIdx = -1;
      for (var pi = lines.length - 1; pi >= 0; pi--) {
        if (TIMESTAMP_RE.test(lines[pi])) { preTsIdx = pi; break; }
      }
      if (preTsIdx > 0) {
        var preTs = dropCounterRuns(lines.slice(0, preTsIdx));
        lines = preTs.concat(lines.slice(preTsIdx));
      } else if (preTsIdx < 0) {
        // No timestamp in the captured text — apply to whole document.
        lines = dropCounterRuns(lines);
      }

      // ── Leading strip ──
      // Walk forward until the first line that looksLikeProse. Everything
      // before is chrome (counters, handles, URL paths, headers). This is
      // safe because the post title or body always has ≥4 words / ≥30
      // chars / sentence punctuation — none of which the chrome lines do.
      var startIdx = 0;
      while (startIdx < lines.length) {
        var raw = lines[startIdx].trim();
        if (looksLikeProseLine(raw)) break;
        startIdx++;
      }

      // ── Interstitial counter-run drop ──
      // X.com renders the engagement quartet (replies/RTs/likes/views)
      // BETWEEN the title and the body. After landing at the title, look
      // for ≥3 consecutive counter lines (blanks-skipped) and splice
      // them out. The bottom-of-post engagement quartet survives because
      // the trailing-truncation step handles it separately.
      var afterTitle = startIdx + 1;
      while (afterTitle < lines.length && !lines[afterTitle].trim()) afterTitle++;
      var counterRunEnd = afterTitle;
      var counterCount = 0;
      while (counterRunEnd < lines.length) {
        var ct = lines[counterRunEnd].trim();
        if (!ct) { counterRunEnd++; continue; }
        if (!isCounterLine(ct)) break;
        counterRunEnd++;
        counterCount++;
      }
      if (counterCount >= 3) {
        lines = lines.slice(0, afterTitle).concat(lines.slice(counterRunEnd));
      }

      // ── Trailing consolidation ──
      // Find the LAST timestamp signature; that's the end of the main
      // post. Then consolidate the timestamp + view count + engagement
      // counters into ONE readable footer line, replacing the fragmented
      // multi-line block that X.com renders (each glyph/word on its own
      // line). User-visible result is a clean "Posted: ... · ... · ..."
      // footer rather than a scattered list of disconnected numbers.
      var tsIdx = -1;
      for (var i = lines.length - 1; i >= startIdx; i--) {
        if (TIMESTAMP_RE.test(lines[i])) { tsIdx = i; break; }
      }
      var endIdx = lines.length;
      if (tsIdx >= 0) {
        var tsLine = lines[tsIdx].trim();
        var viewCountPhrase = '';    // e.g., "43.9K Views" (counter + label pair)
        var counters = [];            // engagement quartet: ["5","16","49","130"]
        var COUNTER_LABEL_RE = /^(views?|likes?|replies?|reposts?|retweets?|bookmarks?|comments?|shares?)$/i;
        var STOP_RE = /^(trending|show more|show this thread|more replies|reply|©|terms of service|privacy policy|cookie policy)/i;
        var j = tsIdx + 1;
        while (j < lines.length && counters.length < 4) {
          var t = lines[j].trim();
          if (!t || t === '·') { j++; continue; }
          if (STOP_RE.test(t)) break;
          if (/^##?\\s/.test(t)) break;
          if (isCounterLine(t)) {
            // Look ahead for a label — "43.9K" \\n "Views" is a single
            // view-count phrase, not two engagement counters.
            var k = j + 1;
            while (k < lines.length) {
              var nt = lines[k].trim();
              if (!nt || nt === '·') { k++; continue; }
              break;
            }
            if (k < lines.length && COUNTER_LABEL_RE.test(lines[k].trim()) && !viewCountPhrase) {
              viewCountPhrase = t + ' ' + lines[k].trim();
              j = k + 1;
              continue;
            }
            counters.push(t);
            j++;
            continue;
          }
          // Standalone non-counter word that wasn't paired with a counter
          // — usually stray chrome that slipped past the leading filter
          // (e.g., a "·" rendered as a word). Skip it.
          j++;
        }
        // Build the consolidated footer. Per user direction: keep ONLY
        // the timestamp + view-count phrase (e.g. "43.9K Views"). Drop
        // the engagement quartet (replies/RTs/likes/bookmarks) — those
        // counters are X chrome that doesn't carry information about
        // the post itself, just about reader activity. We still collect
        // them above (to find the end of the trailing block) but don't
        // emit them in the footer string.
        var footerParts = [tsLine];
        if (viewCountPhrase) footerParts.push(viewCountPhrase);
        var footer = footerParts.join(' · ');
        // Trim trailing blank lines from the body before appending footer
        var bodyEnd = tsIdx;
        while (bodyEnd > startIdx && !lines[bodyEnd - 1].trim()) bodyEnd--;
        var prefix = lines.slice(startIdx, bodyEnd);
        return prefix.concat(['', footer]).join('\\n');
      }
      return lines.slice(startIdx, endIdx).join('\\n');
    }

    // ── Extract: X.com tweets first (focused), then article/main/body ──
    var text = '';
    var tweets = document.querySelectorAll('[data-testid="tweetText"]');
    if (tweets.length > 0) {
      var tweetMd = [];
      for (var t = 0; t < tweets.length; t++) { _walkRoot = tweets[t]; _inB = _inI = false; tweetMd.push(walk(tweets[t]).trim()); }
      text = tweetMd.join('\\n\\n');
    } else {
      // No tweetText nodes (X.com Article view, or page that's not
      // yet hydrated): prefer the main article wrapper over the whole
      // body. Falls back to body if no article element exists.
      //
      // Social/article-scoped selectors are trusted as-is. The generic
      // "article, main, [role=main]" match gets a thin-root guard:
      // component-CMS templates (Adobe AEM "insights" pages, e.g.
      // jpmorgan.com) wrap ONLY a hero/side-panel teaser in <article>
      // (cmp-article-side-panel-container) while the real body lives in
      // sibling grid columns AFTER </article>. querySelector then roots on
      // a ~200-char shell and the entire body is dropped. When the chosen
      // root carries only a small fraction of the document's visible text,
      // it's a teaser wrapper, not the body — re-root on <body> so the walk
      // sweeps the full content (residual nav/footer chrome is stripped
      // downstream by process_clip / _clean_webpage_body + the LLM summary).
      // Anchor: jpmorgan.com/insights/.../ai-cybersecurity-threats-funding-
      // and-builder-priorities — 244-char <article> vs 23,025-char body,
      // 2026-07-08. The guard is scoped to the generic match so X.com
      // Article captures (which root on article[role="article"] amid heavy
      // sidebar chrome) are never widened into that chrome.
      var article = document.querySelector('article[data-testid="tweet"][role="article"]')
                 || document.querySelector('article[role="article"]')
                 || document.querySelector('main article');
      if (!article) {
        article = document.querySelector('article, main, [role="main"]') || document.body;
        if (article !== document.body) {
          var _rootLen = (article.textContent || '').trim().length;
          var _bodyLen = (document.body.textContent || '').trim().length;
          if (_bodyLen > 2000 && _rootLen < _bodyLen * 0.3) {
            article = document.body;
          }
        }
      }
      _walkRoot = article; _inB = _inI = false;
      text = walk(article);
    }
    text = cleanupXcomChrome(text);
    text = normalizeBlankRuns(normalizeUnicodeBullets(collapseMathExplosion(text)));

    // ── Image extraction with chrome-URL filtering ──
    // For X.com captures, filter out URLs that are obvious chrome:
    //   - /profile_images/  → author avatar (chrome)
    //   - abs.twimg.com/hashflags/  → branded hashtag images (chrome)
    //   - abs.twimg.com/emoji/      → emoji renderings (chrome)
    //   - /card_img/        → link-preview thumbnails (questionable; keep)
    // Content images live at pbs.twimg.com/media/.
    function isXcomChromeImage(src) {
      if (/\\/profile_images\\//i.test(src)) return true;
      if (/abs\\.twimg\\.com\\/hashflags\\//i.test(src)) return true;
      if (/abs\\.twimg\\.com\\/emoji\\//i.test(src)) return true;
      return false;
    }
    var scope = document.querySelector('article, main, [role="main"]') || document.body;
    var seen = {};
    var images = [];
    var hostIsXcom = isXcomHost();
    Array.from(scope.querySelectorAll('img')).forEach(function(img) {
      var src = img.currentSrc || img.src || '';
      if (!src || src.indexOf('http') !== 0) return;
      if (seen[src]) return;
      var w = img.naturalWidth || img.width || 0;
      var h = img.naturalHeight || img.height || 0;
      if (w > 0 && w < 50) return;
      if (h > 0 && h < 50) return;
      if (hostIsXcom && isXcomChromeImage(src)) return;
      seen[src] = 1;
      images.push({ src: src, alt: (img.alt || '').trim() || 'Image' });
    });

    return { title: title, text: text, images: images };
  })()
`;

// capture-deep.js: an X Article's Draft.js rich text as markdown (see the
// comment on extractXArticleBody there). Runs in the page via page.evaluate.
function xArticleToMarkdown(S) {  // S: note-safety.js's in-page helpers (#249)
  const root = document.querySelector('[data-testid="longformRichTextComponent"]');
  if (!root) return "";
  const upgrade = (src) => {
    try {
      const u = new URL(src);
      if (/(^|\.)twimg\.com$/.test(u.hostname) && u.searchParams.get("name")) {
        u.searchParams.set("name", "large");
        return u.toString();
      }
    } catch { /* not an absolute URL — leave as-is */ }
    return src;
  };
  // inB / inI: already inside bold / italic, so a nested <b><strong> (how X
  // writes bold) is marked once, not "****text****" (reported 2026-12-20).
  const inlineMd = (el, inB, inI) => {
    let s = "";
    el.childNodes.forEach((c) => {
      if (c.nodeType === 3) { s += S.escapeText(c.textContent); return; }
      if (c.nodeType !== 1) return;
      const t = c.tagName.toLowerCase();
      if (t === "a") {
        const txt = inlineMd(c, inB, inI).trim();
        const href = c.getAttribute("href") || "";
        const safe = S.markdownUrl(S.absoluteUrl(href, document.baseURI));  // http(s) only
        s += txt ? (safe ? `[${txt}](${safe})` : txt) : "";
      } else if (t === "strong" || t === "b") {
        s += inB ? inlineMd(c, inB, inI) : `**${inlineMd(c, true, inI)}**`;
      } else if (t === "em" || t === "i") {
        s += inI ? inlineMd(c, inB, inI) : `*${inlineMd(c, inB, true)}*`;
      } else if (t === "code") {
        s += S.inlineCode(c.textContent || "", false);
      } else if (t === "br") {
        s += "\n";
      } else if (t === "img") {
        /* block-level; handled by the walker below */
      } else {
        s += inlineMd(c, inB, inI);
      }
    });
    return s;
  };
  // Draft.js nests the actual blocks under a <div data-contents="true">
  // wrapper; iterate THAT container's children, not root's single wrapper.
  const container = root.querySelector('[data-contents="true"]') || root;
  const out = [];
  for (const block of container.children) {
    const h = block.querySelector("h1, h2, h3");
    const pre = block.querySelector("pre");
    const isList = block.tagName === "UL" || block.tagName === "OL";
    const imgs = block.querySelectorAll("img");
    if (h) {
      const lvl = h.tagName === "H1" ? "#" : h.tagName === "H2" ? "##" : "###";
      const txt = inlineMd(h).trim();
      if (txt) out.push(`${lvl} ${txt}`, "");
    } else if (pre) {
      out.push(S.codeBlock(pre.textContent || "").trim(), "");
    } else if (isList) {
      const ordered = block.tagName === "OL";
      let i = 1;
      block.querySelectorAll("li").forEach((li) => {
        const txt = inlineMd(li).trim();
        if (txt) out.push(ordered ? `${i++}. ${txt}` : `- ${txt}`);
      });
      out.push("");
    } else if (imgs.length) {
      imgs.forEach((im) => {
        const src = im.getAttribute("src");
        const safe = src ? S.markdownUrl(upgrade(S.absoluteUrl(src, document.baseURI))) : null;  // http(s) only
        if (safe) out.push(`![](${safe})`, "");
      });
    } else {
      const txt = inlineMd(block).trim();
      if (txt) out.push(txt, "");
    }
  }
  return out.join("\n").replace(/\n{3,}/g, "\n\n").trim();
}
const X_ARTICLE_EXTRACT_JS = "(" + xArticleToMarkdown.toString() + ")(" + BROWSER_SAFE_JS + ")";

// plugin.js, Node side: the images the separate scan found, as <img> tags,
// when the walker emitted none inline (see the comment at its call site).
function fallbackImagesMd(browserText, browserImages) {
  const _htmlAttr = (s) => escapeAttr(s || "");  // #249: no quote, tag or "<%"
  const walkerEmittedImages = /<img\s+src=/i.test(browserText);
  return (!walkerEmittedImages && browserImages.length > 0)
    ? "\n\n" + browserImages.filter(img => /^https?:\/\//i.test(img.src || "")).map(img =>
        `<img src="${_htmlAttr(img.src)}" alt="${_htmlAttr(img.alt || "Image")}" width="600">`
      ).join("\n\n")
    : "";
}

// plugin.js, Node side: the capture title of an X post from its page <title>,
// `<author> on X: "<post text>" / X`. The post text can run to several
// paragraphs (X cuts a long one off with no closing quote): the title is its
// first line, cut at a word under ~120 characters. Anything else: unchanged.
function xPostTitle(pageTitle) {
  const t = String(pageTitle || "").trim();
  const m = t.match(/^(.+?)\s+on\s+X:\s*[\u201c"\u2018']([\s\S]*)$/);
  if (!m) return t;
  const body = m[2].replace(/[\u201d"\u2019']\s*\/\s*X\s*$/, "");
  let first = (body.split(/\r?\n/).map((s) => s.trim()).find(Boolean) || "").replace(/\s+/g, " ");
  if (first.length > 120) {
    const cut = first.slice(0, 120);
    const sp = cut.lastIndexOf(" ");
    first = (sp > 60 ? cut.slice(0, sp) : cut).replace(/[\s,;:.\u2014-]+$/, "") + "\u2026";
  }
  return first || t;
}

module.exports = { BROWSER_EXTRACT_JS, X_ARTICLE_EXTRACT_JS, fallbackImagesMd, xPostTitle };

"""`kb recapture <page>` -- re-capture a webpage raw in place.

A raw is fixed at capture (Security Rule 5); a fresh capture of the same source
may replace it only through raw_guard, which puts the old bytes in a .kb-trash
batch first (audit-logged, `kb undo` restores them). This command fetches the
page again with arcus and replaces the raw's captured body only when the new
capture differs by its tables: the words outside tables must match the old raw
in order, to within --max-change percent (default 0: only the tables may
differ). Markup, HTML entities and link targets don't count, words inside the
new capture's tables are free, and cell text that sat flat in the old raw and
now sits in a table, in the same place, counts as unchanged. A page that was
rewritten, paywalled or removed keeps its old raw; the percent changed and the
changed text are reported (exit 3). So does a raw that links local asset
files (their hashed names can't be matched to the fresh capture's URLs).

The raw's frontmatter (plus recaptured_at / recaptured_with) and its capture
header (the kb add block through "## Content", User Suggestions included) are
kept; only the body is replaced, cleaned of page chrome as kb add cleans it.
The wiki page is not touched: run `kb refresh-wiki` on each page the command
names afterwards.
Without --yes nothing is written; the command reports what it would do.
"""
from __future__ import annotations

import difflib
import math
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from typing import List, Optional

import safe_write  # Security Rule 2: nothing is written outside the vault
from page_html import as_markdown
from note_safety import defuse, yaml_str, unescape  # #248: frontmatter values go through the serializer
from vault_env import code_path  # code comes from the code root; the vault root is data only

if code_path("bin", "lib") not in sys.path:
    sys.path.insert(0, code_path("bin", "lib"))

USAGE = 'Usage: kb recapture <page> [--yes] [--max-change PERCENT]'
DEFAULT_MAX_CHANGE = 0.0
LINE_CAP = 25_000_000   # line pairs: a bigger page counts as wholly changed (a hostile page can't stall the diff)
BLOCK_CAP = 4_000_000   # word pairs: a bigger changed block counts every word in it as changed
OWN_CAPTURE = re.compile(r"^https?://([^/]*\.)?(x\.com|twitter\.com|linkedin\.com|youtube\.com|youtu\.be)(/|$)",
                         re.I)
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
_LINK_TARGET = re.compile(r"\]\([^)]*\)")
_WORD = re.compile(r"\w+")
# Links to files in the vault: downloaded assets (../../assets/, raw/assets/), Obsidian
# embeds (![[...]]), and any image or <img> whose target isn't http(s).
LOCAL_ASSET = re.compile(r"\]\((\.\./)*(raw/)?assets/|!\[\[|!\[(?:[^\]!]|!(?!\[))*\]\((?!https?:)"
                         r"|<img\s[^<>]*src=[\"'](?!https?:)", re.I)


def fetch_body(url: str) -> str:
    """The page's body as arcus extracts it today (text only, no assets)."""
    from arcus_html import extract_html_url
    body, _images, _meta = extract_html_url(url=url)
    return body or ""


def _arcus_version() -> str:
    try:
        from importlib.metadata import version
        return version("arcus-provider-runtime")
    except Exception:  # noqa: BLE001 -- a stamp, never a reason to fail
        return "unknown"


# ── the guard ───────────────────────────────────────────────────────────

def table_rows(text: str) -> int:
    """Data rows of Markdown tables (header and body rows; separators don't count)."""
    return sum(1 for ln in text.splitlines() if _TABLE_ROW.match(ln) and not _TABLE_SEP.match(ln))


def _line_words(ln: str) -> List[str]:
    return _WORD.findall(unescape(_LINK_TARGET.sub("]", ln)).casefold())


def _lines(text: str):
    """[(words, in_table)] per line that has words; table separators skipped."""
    out = []
    for ln in text.splitlines():
        t = bool(_TABLE_ROW.match(ln))
        if t and _TABLE_SEP.match(ln):
            continue
        w = _line_words(ln)
        if w:
            out.append((w, t))
    return out


def _flat(lines):
    return [(w, t) for ws, t in lines for w in ws]


def compare(old_body: str, new_body: str):
    """(percent changed, [changed text excerpts]). Words outside tables, in order:
    lines are diffed first, then the words inside each changed block, so flat
    cells that became a table row in the same place still match. Words added
    inside the new capture's tables are free; every old word, table or not,
    must still be there."""
    a, b = _lines(old_body), _lines(new_body)
    changed, excerpts = 0, []

    def note(tag, toks):
        words = [w for w, t in toks if tag == "-" or not t]
        if words and len(excerpts) < 12:
            excerpts.append(f"{tag} " + " ".join(words)[:110])
        return len(words)

    total = len(_flat(a)) + sum(1 for _, t in _flat(b) if not t)
    if len(a) * len(b) > LINE_CAP:
        note("-", _flat(a)); note("+", _flat(b))
        return (100.0 if total else 0.0), excerpts
    sm = difflib.SequenceMatcher(None, [tuple(w) for w, _ in a], [tuple(w) for w, _ in b], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        wa, wb = _flat(a[i1:i2]), _flat(b[j1:j2])
        if not wa or not wb or len(wa) * len(wb) > BLOCK_CAP:
            changed += note("-", wa) + note("+", wb)
            continue
        ws = difflib.SequenceMatcher(None, [w for w, _ in wa], [w for w, _ in wb], autojunk=False)
        for t2, k1, k2, l1, l2 in ws.get_opcodes():
            if t2 != "equal":
                changed += note("-", wa[k1:k2]) + note("+", wb[l1:l2])
    return (100.0 * changed / total if total else 0.0), excerpts


def change_percent(old_body: str, new_body: str) -> float:
    return compare(old_body, new_body)[0]


# ── the raw ─────────────────────────────────────────────────────────────

def split_raw(text: str):
    """(frontmatter without the fences, header, body). The header is kb add's
    capture block (title, Clipped / Content fetched bullets, User Suggestions)
    through "## Content" when the raw has one, else empty."""
    m = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not m:
        return None
    fm, rest = m.group(1), text[m.end():]
    c = re.search(r"^## Content[ \t]*\n(?:[ \t]*\n)*", rest, re.M)
    if not c:
        return fm, "", rest
    before = rest[:c.start()]
    if (re.search(r"^- \*\*(Clipped|Content fetched):\*\*", before, re.M)
            or all(not ln.strip() or ln.startswith("# ") for ln in before.split("\n"))):
        return fm, rest[:c.end()], rest[c.end():]  # kb add's block, or lint's "# title" + "## Content"
    return fm, None, rest  # "## Content" inside text: header unknown


def _fm_scalar(fm: str, key: str) -> str:
    m = re.search(rf"^{re.escape(key)}:[ \t]*([\"']?)(.*?)\1[ \t]*$", fm, re.M)
    return m.group(2).strip() if m else ""


def _stamp(fm: str, now: str, arcus: str) -> str:
    lines = [ln for ln in fm.split("\n") if not re.match(r"^recaptured_(at|with):", ln)]
    return "\n".join(lines + ["recaptured_at: " + yaml_str(now),
                              "recaptured_with: " + yaml_str(f"arcus-provider-runtime {arcus}")])


# ── the command ─────────────────────────────────────────────────────────

def _page_raw(root: str, page: str):
    """(raw abs path, raw rel path) for a page, or an error string."""
    from page_lookup import find_unique
    path = find_unique(root, page, "recapture")
    if not path:
        return f"Error: page not found: {page}"
    with open(path, encoding="utf-8", errors="replace") as fh:
        head = fh.read()
    m = re.match(r"^---\n(.*?)\n---", head, re.DOTALL)
    raw_rel = _fm_scalar(m.group(1), "raw_path") if m else ""
    if not raw_rel:
        return f"Error: page frontmatter has no raw_path: {page}"
    clean = safe_write.raw_rel(raw_rel)
    if not clean or not clean.startswith("raw/webpages/"):
        return f"Error: kb recapture re-captures raws under raw/webpages/ only: {raw_rel}"
    real = safe_write.raw_source(root, clean)
    if not real:
        return f"Error: raw file missing on disk, or outside the vault: {raw_rel}"
    return real, clean


def handle(argv: List[str], root: str) -> int:
    page: Optional[str] = None
    write = False
    max_change = DEFAULT_MAX_CHANGE
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--help", "-h"):
            print(USAGE)
            print(__doc__.split("\n\n", 1)[1].rstrip())
            return 0
        if a in ("--yes", "-y"):
            write = True
        elif a == "--max-change" and i + 1 < len(argv):
            try:
                max_change = float(argv[i + 1])
            except ValueError:
                max_change = float("nan")
            if not (math.isfinite(max_change) and 0.0 <= max_change <= 100.0):
                print(f"Error: --max-change takes a percent from 0 to 100: {argv[i + 1]}")
                return 1
            i += 1
        elif page is None:
            page = a
        i += 1
    if not page:
        print("Error: page name required")
        print(USAGE)
        return 1

    found = _page_raw(root, page)
    if isinstance(found, str):
        print(found)
        return 1
    raw_abs, raw_rel = found
    with open(raw_abs, encoding="utf-8", newline="") as fh:
        old = fh.read()
    if "\r\n" in old:
        print(f"Error: raw has CRLF line endings; kb recapture reads LF raws only: {raw_rel}")
        return 1
    parts = split_raw(old)
    if parts is None:
        print(f"Error: raw has no frontmatter: {raw_rel}")
        return 1
    fm, header, old_body = parts
    if header is None:
        print(f"Error: {raw_rel} has a '## Content' heading that doesn't follow a capture header; "
              "can't tell its header from its text, so nothing is changed")
        return 1
    url = _fm_scalar(fm, "source")
    if not re.match(r"^https?://", url, re.I):
        print(f"Error: raw has no http(s) source to re-capture: {raw_rel}")
        return 1
    if OWN_CAPTURE.match(url):
        print(f"Error: {url} has its own capture (X, LinkedIn, YouTube); kb recapture is for webpages")
        return 1

    if LOCAL_ASSET.search(old_body):
        print(f"  kept: {raw_rel} links local asset files, which a re-capture can't carry over; nothing written")
        return 3

    print(f"Re-capturing: {page}")
    print(f"  Raw:    {raw_rel}")
    print(f"  Source: {url}")
    try:
        new_body = fetch_body(url)
    except Exception as e:  # noqa: BLE001 -- any fetch failure leaves the raw as it is
        print(f"Error: capture failed, raw unchanged: {e}")
        return 1
    new_body = new_body.strip("\n") + "\n" if new_body.strip() else ""
    pct, excerpts = compare(old_body, new_body)
    if header and new_body:
        # The chrome kb add strips (duplicate title, breadcrumb, empty bullets), used
        # only when it brings the capture closer to the old raw, never further.
        from arcus_html import _clean_webpage_body
        cleaned = _clean_webpage_body(new_body, _fm_scalar(fm, "title")).strip("\n") + "\n"
        c_pct, c_ex = compare(old_body, cleaned)
        if cleaned.strip() and c_pct <= pct:
            new_body, pct, excerpts = cleaned, c_pct, c_ex
    t_old, t_new = table_rows(old_body), table_rows(new_body)
    print(f"  Tables: {t_old} -> {t_new} rows; text outside tables {pct:.1f}% changed (limit {max_change:g}%)")
    if not new_body or pct > max_change:
        print(f"  kept: the page itself changed ({pct:.1f}% changed); the old raw is kept, nothing written")
        for e in excerpts:
            print(f"    {e}")
        return 3
    if t_new <= t_old:
        print("  no new table rows: nothing to write")
        return 0

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    new = "---\n" + _stamp(fm, now, _arcus_version()) + "\n---\n" + header + defuse(as_markdown(new_body), root)
    if not write:
        print("  would write the fresh capture (the old raw to .kb-trash first); rerun with --yes to write")
        return 0
    from raw_guard import snapshot_then_write
    try:
        batch, n = snapshot_then_write(root, [(raw_rel, new)], "recapture",
                                       description=f"re-capture of {url} ({page}): tables {t_old} -> {t_new} rows",
                                       reason="user-confirmed")
    except Exception as e:  # noqa: BLE001
        print(f"Error: the old raw could not be backed up first; nothing was written: {e}")
        return 1
    print(f"  written ({n} file); old raw in {os.path.relpath(batch, os.path.realpath(root)) if batch else '-'}"
          "; kb undo restores it")
    for name in _pages_on_raw(root, raw_abs) or [page]:
        print(f'  next: kb refresh-wiki "{name}"')
    return 0


def _pages_on_raw(root: str, raw_abs: str) -> List[str]:
    """Every wiki page whose raw_path is this raw (several pages may share one)."""
    import glob
    from path_identity import same_path
    names = []
    for f in sorted(glob.glob(os.path.join(root, "wiki", "**", "*.md"), recursive=True)):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                head = fh.read(1_000_000)
        except OSError:
            continue
        m = re.match(r"^---\n(.*?)\n---", head, re.DOTALL)
        rp = _fm_scalar(m.group(1), "raw_path") if m else ""
        if rp and same_path(os.path.join(root, rp), raw_abs):
            names.append(os.path.splitext(os.path.basename(f))[0])
    return names

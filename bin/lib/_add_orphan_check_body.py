from vault_env import code_path  # code comes from the code root; the vault root is data only
import sys, os, re, glob, time

KB = sys.argv[1]
sys.path.insert(0, code_path('bin', 'lib'))
from config import raw_dir as _raw_dir, raw_categories

# mtime gate: skip raws older than this many minutes unless the legacy
# RECONCILE_ALL env var is set. Catches fresh captures (just-clipped),
# excludes stale orphans (from prior sessions).
_RECONCILE_ALL = bool(os.environ.get('RECONCILE_ALL', ''))
try:
    _MAX_AGE_S = int(os.environ.get('RECONCILE_MAX_AGE_MIN', '10')) * 60
except ValueError:
    _MAX_AGE_S = 600
_now = time.time()

# The raw file names the wiki links or lists, and the pages' own URLs (read
# once). Exact, never a substring of the wiki's text: github-com-x.md is not
# referenced by a page about github-com-x-widget.md, nor its URL by .../x/widget.
import url_status
referenced_raws = set()
page_urls = set()
for f in glob.glob(os.path.join(KB, "wiki", "**", "*.md"), recursive=True):
    try:
        with open(f, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(url_status.HEAD_CHARS)
    except OSError:
        continue
    referenced_raws |= url_status.raw_names_in(text)
    page_urls |= {url_status.norm_url(u) for u in url_status.page_urls(text)}

# Check each raw file — walks every configured category's artifact dir.
orphans = []
_md_categories = [name for name, cfg in raw_categories().items()
                  if '.md' in cfg.get('artifact_exts', [])]
for cat in _md_categories:
    full_dir = os.path.join(KB, _raw_dir(cat))
    if not os.path.isdir(full_dir): continue
    for rf in glob.glob(os.path.join(full_dir, "*.md")):
        base = os.path.splitext(os.path.basename(rf))[0]
        if base.startswith("_") or base.startswith(".") or "pbs-twimg" in base or "-format-jpg" in base:
            continue
        # mtime gate: skip stale orphans unless RECONCILE_ALL is set.
        if not _RECONCILE_ALL:
            try:
                if (_now - os.path.getmtime(rf)) > _MAX_AGE_S:
                    continue
            except OSError:
                continue
        # Check if any wiki page references this raw file by name or URL
        if base + ".md" in referenced_raws:
            continue
        try:
            with open(rf, "r", encoding="utf-8", errors="replace") as fh:
                url = url_status.raw_source(fh.read(url_status.HEAD_CHARS)) or ""
        except OSError:
            url = ""
        if url and url_status.norm_url(url) in page_urls:
            continue
        orphans.append(rf)

for o in orphans:
    print(o)

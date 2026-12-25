from vault_env import code_path  # code comes from the code root; the vault root is data only
import sys, os, re, glob

KB = sys.argv[1]
args = sys.argv[2:]

page_name = None
regen = False
i = 0
while i < len(args):
    if args[i] == '--regen':
        regen = True
        i += 1
    elif args[i] in ('--help', '-h'):
        print("""Usage: kb refresh-wiki <page>

Re-process the raw source for an existing wiki page and rewrite the
wiki body. Preserves filename + frontmatter (title, summary, tags,
related). Snapshots the prior wiki page to .kb-trash/ for recovery.

Use this after a process_clip / wiki_writer bug fix to replay the
new pipeline against existing pages without re-fetching from the URL.
For re-fetching from the URL, use `kb add <url>` instead (the new
URL-collision check will skip if the page exists).

The page's synthesis (Key Findings and every other section it doesn't
derive from the raw, its annotated Connections included) is kept as is.

Arguments:
  page             Existing wiki page name (filename without .md)
  --regen          Drop the synthesis back to "Pending synthesis" for
                   `kb regen` to rewrite

Examples:
  kb refresh-wiki "LinkedIn: AI Attack Surface Compounding — ClaudeBleed (Praneeta D)"
""")
        sys.exit(0)
    else:
        if page_name is None:
            page_name = args[i]
        i += 1

if not page_name:
    print("Error: page name required")
    print('Usage: kb refresh-wiki <page>')
    sys.exit(1)

# ── Find the page ────────────────────────────────────
# athena-26: a name two pages share stops here, naming both (page_lookup).
from page_lookup import find_unique  # noqa: E402
page_path = find_unique(KB, page_name, "refresh-wiki")

if not page_path:
    print(f"Error: page not found: {page_name}")
    sys.exit(1)

# ── Read existing frontmatter ─────────────────────────
with open(page_path, 'r', encoding='utf-8') as fh:
    existing = fh.read()
m = re.match(r'^---\n(.*?)\n---', existing, re.DOTALL)
if not m:
    print(f"Error: page has no frontmatter: {page_path}")
    sys.exit(1)
# read through the YAML parser. Writers escape quotes since #248
# (note_safety.yaml_str); a regex that stops at the first quote read an empty
# summary and the refresh was refused. Not YAML = refused, page unchanged.
import safe_write  # noqa: E402
import yaml  # noqa: E402


def _load_fm(text):
    try:
        d = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    return d if isinstance(d, dict) else None


fm = _load_fm(m.group(1))
if fm is None:
    print(f"Error: page frontmatter is not valid YAML — cannot refresh: {page_path}")
    print("  Run `kb lint` to repair it, then refresh again.")
    sys.exit(1)

def _scalar(key, d=None):
    v = (fm if d is None else d).get(key)
    if v is None or isinstance(v, (list, dict)):
        return None
    v = str(v).strip()
    return v or None

def _list(key):
    v = fm.get(key)
    if v is None:
        return []
    if not isinstance(v, list):
        v = [v]
    return [str(x).strip() for x in v if x is not None and str(x).strip()]

raw_path = _scalar('raw_path')
url = _scalar('url') or _scalar('source')
title = _scalar('title')
summary = _scalar('summary') or ''
tags = _list('tags')
# related entries are stored as "[[name]]"; build_wiki_page wraps bare names
# (note_safety.related_item), so hand it the name: the stored form wrapped
# twice became [[[[name]]]] on every refresh.
related = [r[2:-2].strip() if r.startswith('[[') and r.endswith(']]') else r
           for r in _list('related')]

if not raw_path:
    print(f"Error: page frontmatter has no raw_path — cannot refresh: {page_path}")
    sys.exit(1)
if not os.path.exists(os.path.join(KB, raw_path)):
    print(f"Error: raw file missing on disk: {raw_path}")
    print("  Re-capture from URL with `kb add <url>` instead.")
    sys.exit(1)
raw_src = safe_write.raw_source(KB, raw_path)
if not raw_src:
    print(f"Error: the page's raw_path is not a file in raw/: {raw_path}")
    print("  Nothing was changed. Re-capture from URL with `kb add <url>` instead.")
    sys.exit(1)

# Prefer the raw's `source:` as the authoritative provenance link. The raw is
# immutable truth; the wiki `url:` must mirror it. This heals a corrected raw
# source (e.g. a LinkedIn unservable-canonical /posts/ugcpost-<id> replaced by
# the resolvable original) on refresh instead of persisting the stale wiki url.
try:
    with open(raw_src, 'r', encoding='utf-8', errors='replace') as _rf:
        _raw_head = _rf.read(65536)
    _rm = re.match(r'^---\n(.*?)\n---', _raw_head, re.DOTALL)
    _rfm = _load_fm(_rm.group(1)) if _rm else None
    _rs = _scalar('source', _rfm) if _rfm else None
    if _rs:
        url = _rs
except OSError:
    pass

print(f"Refreshing: {os.path.relpath(page_path, KB)}")
print(f"  Raw:   {raw_path}")
print(f"  URL:   {url or '(none)'}")
print(f"  Title: {title}")

# ── Re-run create_wiki_page with overwrite=True ───────
# Construct an llm_result from the existing frontmatter so the title /
# summary / tags / related are preserved verbatim. Body comes fresh
# from process_clip via build_fallback_data inside create_wiki_page.
sys.path.insert(0, code_path('bin', 'lib'))
from wiki_page import create_wiki_page, preprocess_content  # type: ignore

# Pre-process the raw to get the cleaned body (this is what create_wiki_page
# does internally, but we need to hand it back as `llm_result.body` so the
# fallback path doesn't kick in and overwrite our preserved metadata).
with open(raw_src, 'r', encoding='utf-8', errors='replace') as fh:
    raw_text = fh.read()
parsed = preprocess_content(raw_text)
cleaned_body = parsed['body']

llm_result = {
    'title': title,
    'summary': summary,
    'tags': tags,
    'related': related,
    'body': cleaned_body,
}

# Pre-flight size — for the report at the end.
old_size = os.path.getsize(page_path)

result = create_wiki_page(
    vault_path=KB,
    raw_path=raw_path,
    url=url,
    llm_result=llm_result,
    hint_title=title,
    source='refresh-wiki',
    overwrite=True,
    target_path=page_path,  # #250: this page, under its own name
    regen=regen,  # keep the synthesis unless --regen
)

if result['status'] == 'created':
    new_size = os.path.getsize(os.path.join(KB, result['wiki_path']))
    delta = new_size - old_size
    sign = '+' if delta >= 0 else ''
    print(f"\nDone. {old_size} → {new_size} bytes ({sign}{delta})")
    print(f"  Snapshot: .kb-trash/<timestamp>_refresh_wiki/{os.path.basename(page_path)}")
    print(f"  Restore: kb undo")
elif result['status'] == 'failed':
    print(f"\nError: {result.get('summary') or 'refresh failed'}")
    sys.exit(2)
elif result['status'] == 'schema_error':
    print(f"\nError: schema validation failed — original page UNCHANGED")
    print(f"  {result.get('error', '?')}")
    sys.exit(2)
else:
    print(f"\nUnexpected status: {result['status']}")
    print(f"  {result}")
    sys.exit(2)
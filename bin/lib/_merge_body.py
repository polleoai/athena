from vault_env import code_path  # code comes from the code root; the vault root is data only
import safe_write  # Security Rule 2: nothing is written outside the vault
import sys, os, re, glob, json

KB = sys.argv[1]
glob = safe_write.vault_glob(KB)  # leaves out pages that lead outside the vault
args = sys.argv[2:]

# ── Parse arguments ──────────────────────────────────
into_name = None
page_names = []
i = 0
while i < len(args):
    if args[i] in ('--yes', '-y'):
        # Issue #142: merge is already non-interactive (no input() prompt
        # anywhere in this command), but kb undo / kb remove / kb purge
        # all accept --yes. Accepting it here too lets automation scripts
        # pass --yes uniformly across kb subcommands.
        i += 1
        continue
    if args[i] in ('--into', '-o'):
        if i + 1 < len(args):
            into_name = args[i + 1]
            i += 2
            continue
        else:
            print("Error: --into requires a name")
            sys.exit(1)
    elif args[i] in ('--help', '-h'):
        print("""Usage: kb merge <page1> <page2> [page3 ...] [--into "Merged Name"]

Merge multiple wiki pages into one page with sections.

Arguments:
  page1, page2, ...   Names of wiki pages to merge (exact filenames without .md)
  --into, -o          Name for the merged page (default: first page name)

What it does:
  1. Reads all source pages and combines their content into sections
  2. Merges frontmatter (raw_paths, urls, tags, related links)
  3. Creates the new merged page
  4. Deletes the old individual pages
  5. Updates ALL wikilinks across the KB to point to the new page

Examples:
  kb merge "Stanford CS229 Cheatsheets" "Stanford CS229 ML Notes" --into "Stanford CS229"
  kb merge "Page A" "Page B"        # merged page uses first page's name
""")
        sys.exit(0)
    else:
        page_names.append(args[i])
        i += 1

# Deduplicate page names
page_names = list(dict.fromkeys(page_names))

if len(page_names) < 2:
    print("Error: need at least 2 distinct page names to merge")
    print("Usage: kb merge <page1> <page2> [page3 ...] [--into \"Merged Name\"]")
    sys.exit(1)

if not into_name:
    into_name = page_names[0]

# #250: refuse a name the file system can't hold before anything is touched.
# bin/lib is on sys.path: run_body puts it there (bodies get no __file__),
# and a body run as a script gets its own directory.
from filename_budget import name_problem  # noqa: E402
from note_safety import new_page_name  # noqa: E402
if into_name not in page_names:  # a page that is there keeps its name
    if '$' in into_name:
        print("In a page's name \"$\" is written \"\uff04\".")
    into_name = new_page_name(into_name)  # other notes repeat it in their links
elif '$' in into_name:  # an older Athena took it; written into other pages it could make a formula of their text
    def _typed(n):
        return f"'{n}'" if "'" not in n else '"' + re.sub(r'([\\"$`])', r'\\\1', n) + '"'
    print(f"Error: can't merge into '{into_name}': a page's name can't have a \"$\" any more. Nothing was changed. Rename it first:\n"
          f"  kb rename {_typed(into_name)} --to {_typed(new_page_name(into_name))}", file=sys.stderr)
    sys.exit(1)
_np = name_problem(into_name)
if _np:
    print(f"Error: can't merge into that name: {_np}", file=sys.stderr)
    sys.exit(1)

# ── Find wiki files ──────────────────────────────────
def find_wiki_page(name):
    """Find a wiki page by name (filename without .md). athena-26: a name two
    pages share stops here, naming both (page_lookup)."""
    from page_lookup import find_unique
    return find_unique(KB, name, "merge")

def extract_frontmatter(filepath):
    """Extract frontmatter dict and body content."""
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()
    m = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)', content, re.DOTALL)
    if not m:
        return {}, content
    fm = {}
    lines = m.group(1).split('\n')
    i = 0
    while i < len(lines):
        match = re.match(r'^(\w[\w_]*)\s*:\s*(.*)', lines[i])
        if match:
            key = match.group(1)
            _rawval = match.group(2).strip()
            val = _rawval.strip('"')
            # A double-quoted YAML scalar carries escapes (`\"AI incidents\"`):
            # decode it, or the merged section heading shows the backslashes.
            if len(_rawval) >= 2 and _rawval[0] == _rawval[-1] == '"':
                try:
                    val = json.loads(_rawval)
                except ValueError:
                    pass
            if not val or val == '':
                items = []
                while i + 1 < len(lines) and re.match(r'^\s+-\s+', lines[i + 1]):
                    i += 1
                    _rawitem = re.sub(r'^\s+-\s+', '', lines[i]).strip()
                    item = _rawitem.strip('"')
                    if len(_rawitem) >= 2 and _rawitem[0] == _rawitem[-1] == '"':
                        try:
                            item = json.loads(_rawitem)  # decoded, as scalars are (#248)
                        except ValueError:
                            pass
                    items.append(item)
                if items:
                    fm[key] = items
                else:
                    fm[key] = val
            else:
                fm[key] = val
        i += 1
    # These three in every form YAML has for them (a list without indentation, a text of several lines), else the user's would be lost.
    from note_links import _read, own_properties
    read, lines_of = _read(m.group(1), as_written=True) or {}, own_properties(content, ())
    for key in ('tags', 'related', 'summary'):
        if '#' in lines_of.get(key, ''):  # YAML takes the words behind it for a remark
            continue
        said = read.get(key)
        if isinstance(said, list) and not any(isinstance(x, (list, dict)) for x in said):
            fm[key] = [x for x in said if x]
        elif isinstance(said, str) and key == 'summary':
            fm[key] = said.strip()
    return fm, m.group(2)

pages = []
for name in page_names:
    path = find_wiki_page(name)
    if not path:
        print(f"Error: wiki page not found: {name}")
        print(f"  Searched wiki/**/{name}.md")
        sys.exit(1)
    fm, body = extract_frontmatter(path)
    pages.append({
        'name': name,
        'path': path,
        'fm': fm,
        'body': body,
    })

# ── Preview ──────────────────────────────────────────
print(f"Merging {len(pages)} pages into: {into_name}")
print()
for p in pages:
    src_type = p['fm'].get('source_type', '?')
    print(f"  [{src_type:8s}] {p['name']}")
print()

# ── Build merged frontmatter ─────────────────────────
# Collect raw_paths (dedup while preserving order — re-merging a page
# that already had merged raw_paths would otherwise produce duplicates)
all_raw_paths = []
_seen_raw_paths = set()
def _add_raw(r):
    r = (r or '').strip()
    if r and r not in _seen_raw_paths:
        all_raw_paths.append(r)
        _seen_raw_paths.add(r)
for p in pages:
    fm = p['fm']
    rp = fm.get('raw_path', '')
    if rp:
        if isinstance(rp, list):
            for r in rp: _add_raw(r)
        else:
            _add_raw(rp)
    rps = fm.get('raw_paths', [])
    if isinstance(rps, list):
        for r in rps: _add_raw(r)

# Collect urls (dedup while preserving order — same reason as raw_paths)
all_urls = []
_seen_urls = set()
def _add_url(u):
    u = (u or '').strip()
    if u and u not in _seen_urls:
        all_urls.append(u)
        _seen_urls.add(u)
for p in pages:
    fm = p['fm']
    u = fm.get('url', '')
    if u:
        if isinstance(u, list):
            for x in u: _add_url(x)
        else:
            _add_url(u)
    us = fm.get('urls', [])
    if isinstance(us, list):
        for x in us: _add_url(x)

# Collect tags (union, deduplicated, preserve order)
all_tags = []
seen_tags = set()
for p in pages:
    fm = p['fm']
    tags = fm.get('tags', '')
    if isinstance(tags, str):
        tags = [t.strip().strip('"').strip("'") for t in tags.strip('[]').split(',')]
    for t in tags:
        t = t.strip()
        if t and t not in seen_tags:
            all_tags.append(t)
            seen_tags.add(t)

# Collect related (union, minus self-references to pages being merged)
merged_names = set(p['name'] for p in pages)
merged_names.add(into_name)
all_related = []
seen_related = set()
for p in pages:
    fm = p['fm']
    rels = fm.get('related', [])
    if isinstance(rels, str):
        rels = [rels]
    for r in rels:
        # Extract link name from [[Name]] format
        m = re.search(r'\[\[([^\]|]+)', r)
        link_name = (m.group(1) if m else r).strip()
        # Skip empty entries (a trailing `- ` in a YAML list parses as
        # an empty string — without this, merge accumulates them)
        if not link_name:
            continue
        if r.strip() not in (link_name, f'[[{link_name}]]'):  # more than the link: the user's words, no mere repetition
            if r not in all_related:
                all_related.append(r)
        elif link_name not in merged_names and link_name not in seen_related:
            all_related.append(r)
            seen_related.add(link_name)

# Issue #144: source_type ordering by "substantiality" — a merged page's
# source_type should reflect the most authoritative source, not whichever
# arg the user typed first. Books/papers carry richer content than
# webpages or X-posts; let those win even if listed second.
_SOURCE_TYPE_RANK = {
    'book': 6, 'paper': 5, 'repo': 4,
    'video': 3, 'image': 2, 'webpage': 1,
}
def _rank(p):
    return _SOURCE_TYPE_RANK.get(p['fm'].get('source_type', 'webpage'), 0)
source_type = max(pages, key=_rank)['fm'].get('source_type', 'webpage')

# Use earliest date_added
dates = [p['fm'].get('date_added', '9999') for p in pages]
import datetime
_today = datetime.date.today().isoformat()
date_added = min(dates) if dates else _today

# ── Build merged content ─────────────────────────────
sys.path.insert(0, code_path('bin', 'lib'))
from note_safety import closed, defuse, md_text, source_link, yaml_inner, yaml_str  # #248
merged_lines = []
merged_lines.append('---')
merged_lines.append(f'title: "{yaml_inner(into_name, own=True)}"')
merged_lines.append(f'source_type: "{yaml_inner(source_type)}"')

if len(all_raw_paths) == 1:
    merged_lines.append(f'raw_path: "{yaml_inner(all_raw_paths[0])}"')
elif len(all_raw_paths) > 1:
    merged_lines.append('raw_paths:')
    for rp in all_raw_paths:
        merged_lines.append(f'  - "{yaml_inner(rp)}"')

if len(all_urls) == 1:
    merged_lines.append(f'url: "{yaml_inner(all_urls[0])}"')
elif len(all_urls) > 1:
    merged_lines.append('urls:')
    for u in all_urls:
        merged_lines.append(f'  - "{yaml_inner(u)}"')

merged_lines.append(f'date_added: {date_added}')
merged_lines.append(f'last_updated: {_today}')
# A tag is written bare when it's a plain tag word, else serialized: the list
# items are decoded on read, so writing them raw could unquote a value (#248).
merged_lines.append('tags: [' + ', '.join(t if re.fullmatch(r'[\w/.-]+', t) else yaml_str(t) for t in all_tags) + ']')

if all_related:
    merged_lines.append('related:')
    for r in all_related:
        if r.startswith('[[') or not re.fullmatch(r'[\w ./-]+', r):
            merged_lines.append(f'  - {yaml_str(r, own=True)}')  # serialized: items are decoded on read (#248)
        else:
            merged_lines.append(f'  - {r}')

# Issue #141: pick the summary from the most-substantial source page
# (matches the source_type selection above) and write it WHOLE, not a
# 120-char truncation. The legacy `[:120] + "..."` shape predates the
# LLM regen pipeline, which now writes 250-450 char paragraphs that get
# silently lost on every merge. json.dumps gives safe YAML-compatible
# quoting even when the summary contains backticks, em-dashes, or
# embedded quotes.
summaries_with_rank = [
    (p['fm'].get('summary', ''), _rank(p)) for p in pages if p['fm'].get('summary')
]
if summaries_with_rank:
    summaries_with_rank.sort(key=lambda t: -t[1])
    chosen_summary = summaries_with_rank[0][0]
    # ensure_ascii=False keeps em-dashes, arrows, etc. as their actual
    # characters rather than \uXXXX escapes; YAML treats both as valid
    # but the unicode-escaped form looks broken to readers.
    merged_lines.append(f'summary: {yaml_str(chosen_summary, own=True)}')

merged_lines.append('---')
merged_lines.append('')

# Add sections for each page
for p in pages:
    fm = p['fm']
    title = fm.get('title', p['name'])
    url = fm.get('url', '')
    rp = fm.get('raw_path', '')

    merged_lines.append(f'## {md_text(title)}')
    links = []
    if url:
        links.append(source_link(url))
    if rp:
        links.append(f'Raw: `{rp}`')
    if links:
        merged_lines.append(defuse(' · '.join(links), KB))
    merged_lines.append('')

    # Add body content (skip leading blank lines)
    body = closed(p['body']).strip()
    # Remove redundant title if body starts with the same title
    body = re.sub(r'^#+\s+' + re.escape(title.split('—')[0].strip()) + r'.*\n*', '', body, count=1)
    merged_lines.append(body)
    merged_lines.append('')
    merged_lines.append('---')
    merged_lines.append('')

merged_content = '\n'.join(merged_lines)
# The user's own properties come along as they stand. What the merged page can't hold is named below.
from note_links import own_properties, with_own_properties  # noqa: E402
_sources = []
for p in pages:
    with open(p['path'], 'r', encoding='utf-8') as f:
        _sources.append(f.read())
merged_content, _not_kept = with_own_properties(merged_content, _sources)

# ── Determine output path ────────────────────────────
# Issue #144: derive out_dir from source_type (the *winning* one chosen
# above), not from pages[0]'s filesystem location. Otherwise merging
# X-post + Drive PDF lands the merged page in webpages/ even when the
# frontmatter says source_type: paper — wiki classification disagrees
# with the directory layout.
_SOURCE_TYPE_DIRS = {
    'paper': 'wiki/format/papers',
    'repo': 'wiki/format/repos',
    'webpage': 'wiki/format/webpages',
    'video': 'wiki/format/videos',
    'image': 'wiki/format/images',
    'book': 'wiki/format/books',
}
out_dir = os.path.join(KB, _SOURCE_TYPE_DIRS.get(source_type, 'wiki/format/webpages'))
safe_write.makedirs(KB, out_dir)
# Reject names with path traversal
if '..' in into_name or '/' in into_name or '\\' in into_name:
    print(f"Error: name contains unsafe characters: {into_name}")
    sys.exit(1)
# the name must already be one file name on this platform (on
# Windows ":" and the reserved characters can't be): refuse rather than rename it
# silently, and name the form that works.
from title_path import page_path as _title_page_path, filename_stem as _title_stem, UnsafeName as _UnsafeName
try:
    _ok_name = _title_stem(into_name)
except _UnsafeName:
    _ok_name = None
if _ok_name != into_name:
    print(f"Error: '{into_name}' can't be a file name here" + (f"; try '{_ok_name}'" if _ok_name else ""))
    sys.exit(1)
out_path = _title_page_path(out_dir, into_name)

source_paths = set(p['path'] for p in pages)
from page_lookup import same_page as _same_page  # noqa: E402
if os.path.exists(out_path) and not any(_same_page(out_path, p) for p in source_paths):
    print(f"Error: {out_path} already exists and is not one of the merge sources")
    sys.exit(1)
# athena-26: nor may it take a name another page already has, anywhere in
# wiki/ and in any case: [[into_name]] would then mean two pages;
# nor in another Unicode form, nor in projects/ (page_lookup.name_taken).
from page_lookup import name_taken  # noqa: E402
_taken = name_taken(KB, into_name, exclude=source_paths)
if _taken:
    print(f"Error: a page named '{into_name}' already exists, so [[{into_name}]] would mean two pages:",
          file=sys.stderr)
    for _p in _taken:
        print(f"  {os.path.relpath(_p, KB)}", file=sys.stderr)
    print("Nothing was changed. Merge --into a name no other page has.", file=sys.stderr)
    sys.exit(1)

# ── Snapshot for undo (trash old pages + copy files that will have links cleaned)
sys.path.insert(0, code_path('bin', 'lib'))
from snapshot import snapshot_files

files_to_delete = [p['path'] for p in pages if p['path'] != out_path]
renames = {name: into_name for name in page_names if name != into_name}


from note_links import own_entry, renamed  # noqa: E402
from note_safety import _parts, related_forms  # noqa: E402


def _relink(content):
    """The wikilink rewrite below: old names -> into_name ([[old]], "[[old]]",
    [[old|shown]]), then duplicate related: entries dropped. One function, so
    the snapshot copies exactly the pages the rewrite changes (12-20)."""
    was = content
    for old_name, new_name in renames.items():
        content = renamed(content, old_name, new_name)
    if content == was:
        return was
    head, body = _parts(content)
    lines, ours, seen = [], False, set()
    for line in head.split('\n'):  # only there, and only where nothing but the link stands: any other line is the user's
        if re.match(r'[^\s#-]', line):
            ours = line.startswith('related:')
        m = re.search(r'\[\[([^\]|]+)', line) if ours else None
        if m and (line in related_forms(m.group(1)) or own_entry(line, m.group(1), reason=False)):
            if m.group(1) in seen:
                continue
            seen.add(m.group(1))
        lines.append(line)
    return '\n'.join(lines) + body


# Every wiki file the rewrite will change (will be modified), and the page the
# merge writes when it already exists (merging --into one of the sources): one
# `kb undo` must restore its pre-merge body (12-20).
files_to_modify = []
_deleting = set(files_to_delete)
for f in glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True):
    if os.path.basename(f) in ('.gitkeep', '_TEMPLATE.md') or f in _deleting:
        continue
    try:
        with open(f, 'r', encoding='utf-8') as fh:
            fc = fh.read()
        if f == out_path or _relink(fc) != fc:
            files_to_modify.append(f)
    except (IOError, UnicodeDecodeError):
        pass
_out_existed = os.path.exists(out_path)
_page_texts = []
for p in pages:
    with open(p['path'], 'r', encoding='utf-8', errors='surrogateescape') as fh:
        _page_texts.append(fh.read())

# ── Stage the loser raws' merged_into mark (written after the snapshot) ─
# athena-17: the raws go in the merge's own .kb-trash batch, so one `kb undo`
# brings back the loser pages and their raws' bytes together.
# Without this marker, the next `kb lint` sees raw files whose owning wiki
# page just got trashed, treats them as orphan raws, and synthesizes a
# fresh wiki page for each — re-introducing the very duplicates we just
# merged. The marker `merged_into:` tells lint #2 (orphan synthesis) to
# leave these raws alone; they are reachable via the winner's frontmatter
# `raw_paths:` list.
def _page_raws(p):
    fm_p = p.get('fm') or {}
    rps = []
    rp_single = fm_p.get('raw_path')
    if isinstance(rp_single, str) and rp_single.strip():
        rps.append(rp_single.strip().strip('"').strip("'"))
    rp_list = fm_p.get('raw_paths') or []
    if isinstance(rp_list, list):
        for r in rp_list:
            r = str(r).strip().strip('"').strip("'")
            if r: rps.append(r)
    return rps

# A raw the surviving page itself uses is not a loser's raw, even when a
# loser shares it (two pages built from one capture): it stays as captured
# (#253, Security Rule 5). With --into a new name no page survives.
_keeper_raws = {r for p in pages if p['path'] == out_path for r in _page_raws(p)}
_loser_raws = []
for p in pages:
    if p['path'] == out_path:
        continue
    _loser_raws.extend(r for r in _page_raws(p) if r not in _keeper_raws)

_raw_marks = []  # (raw, text with merged_into): snapshotted with the merge, written after it
for raw_rel in sorted(set(_loser_raws)):
    raw_abs = safe_write.raw_source(KB, raw_rel)  # raw_path is the page's word: only a file in raw/ is marked
    if not raw_abs:
        continue
    try:
        with open(raw_abs, 'r', encoding='utf-8') as fh:
            text = fh.read()
    except (IOError, UnicodeDecodeError):
        continue
    if 'merged_into:' in text[:500]:
        continue  # already marked from a prior merge
    if text.startswith('---'):
        # Insert merged_into into existing frontmatter
        end = text.find('\n---', 3)
        if end == -1:
            continue
        fm = text[:end]
        body = text[end:]
        new_fm = fm + f'\nmerged_into: "{yaml_inner(into_name, own=True)}"'  # F-AT-017
        new_text = new_fm + body
    else:
        # No frontmatter — wrap in minimal one
        new_text = f'---\nmerged_into: "{yaml_inner(into_name, own=True)}"\n---\n\n' + text  # F-AT-017
    _raw_marks.append((raw_abs, new_text))

files_to_modify = files_to_modify + [r for r, _ in _raw_marks]
if os.path.exists(os.path.join(KB, 'index.md')):  # its count is rewritten below (12-20)
    files_to_modify.append(os.path.join(KB, 'index.md'))

_batch = snapshot_files(KB, files_to_delete, files_to_modify,
               operation="merge", description=f'kb merge {" + ".join(p["name"] for p in pages)} --into {into_name}')

# ── Write merged page (validate via canonical schema) ───────────
sys.path.insert(0, code_path('bin', 'lib'))
from wiki_schema import validate_wiki_frontmatter, SchemaError  # type: ignore
try:
    validate_wiki_frontmatter(merged_content)
except SchemaError as e:
    print(f"Error: merged content fails wiki schema: {e}")
    print("(merge aborted — fix source pages first)")
    sys.exit(1)
# Atomic write — see write_wiki_page for rationale.
# What is active in the pages is the user's, and stays; the text around it was made safe above.
safe_write.replace_text(KB, out_path, merged_content, encoding='utf-8', was=_page_texts)
if not _out_existed:  # a new page: undo deletes it (12-20)
    from snapshot import mark_created
    mark_created(KB, _batch, out_path)
print(f"Created: {os.path.relpath(out_path, KB)}")
print(f"Trashed {len(files_to_delete)} old page(s)")
for _n, _name in _not_kept:
    print(f"  Not in the merged page: `{_name}` of {pages[_n]['name']}, since another page has it too or it can't be read. It said:")
    print("    " + own_properties(_sources[_n])[_name].rstrip().replace("\n", "\n    "))

# ── Mark loser raw files (staged above, snapshotted with the merge) ─
for raw_abs, new_text in _raw_marks:
    safe_write.replace_text(KB, raw_abs, new_text, encoding='utf-8', newline='')
if _raw_marks:
    print(f"Marked {len(_raw_marks)} loser raw file(s) with merged_into → {into_name}")

# ── Update all wikilinks ─────────────────────────────
if renames:
    updated_files = 0
    for f in sorted(glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True)):
        if os.path.basename(f) in ('.gitkeep', '_TEMPLATE.md'):
            continue
        try:
            with open(f, 'r', encoding='utf-8') as fh:
                content = fh.read()
        except (IOError, UnicodeDecodeError):
            continue
        original = content
        content = _relink(content)
        if content != original:
            with safe_write.open_in(KB, f, 'w', encoding='utf-8', relink=_relink) as fh:
                fh.write(content)
            updated_files += 1

    print(f"Updated wikilinks in {updated_files} files")

# ── Update index.md count ────────────────────────────
index_path = os.path.join(KB, 'index.md')
if os.path.exists(index_path):
    with open(index_path, 'r') as f:
        idx = f.read()
    actual_wiki = len([f for f in glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True)
                       if '.gitkeep' not in f and '_TEMPLATE' not in f])
    actual_raw = len([f for f in glob.glob(os.path.join(KB, 'raw', '**', '*.md'), recursive=True)
                      if '.gitkeep' not in f and '_TEMPLATE' not in f])
    idx = re.sub(
        r'>\s*\d+\s+sources?\s*·\s*\d+\s+wiki pages?',
        f'> {actual_raw} sources · {actual_wiki} wiki pages',
        idx
    )
    with safe_write.open_in(KB, index_path, 'w') as f:
        f.write(idx)

print()
print(f"Done. Merged {len(pages)} pages → {into_name}")
print(f"Run 'kb lint' to verify.")
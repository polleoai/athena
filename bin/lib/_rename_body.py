from vault_env import code_path  # code comes from the code root; the vault root is data only
import safe_write  # Security Rule 2: nothing is written outside the vault
import sys, os, re, glob
from pathlib import Path

KB = sys.argv[1]
glob = safe_write.vault_glob(KB)  # leaves out pages that lead outside the vault
args = sys.argv[2:]

# ── Parse arguments ──────────────────────────────────
old_name = None
new_name = None
confirmed = False
i = 0
while i < len(args):
    if args[i] in ('--to', '-t'):
        if i + 1 < len(args):
            new_name = args[i + 1]; i += 2; continue
        else:
            print("Error: --to requires a name"); sys.exit(1)
    elif args[i] in ('--yes', '-y'):
        confirmed = True; i += 1
    elif args[i] in ('--help', '-h'):
        print("""Usage: kb rename <page> --to "New Name"

Rename a wiki page and update all references across the KB.

Arguments:
  page             Current page name (exact filename without .md)
  --to, -t         New name for the page
  --yes, -y        Skip confirmation prompt

What it does:
  1. Renames the wiki file
  2. Updates the title in frontmatter
  3. Updates ALL [[wikilinks]] across the KB to the new name
  4. Updates hub tables that reference this page

Examples:
  kb rename "Old Page Name" --to "New Page Name"
""")
        sys.exit(0)
    else:
        if old_name is None:
            old_name = args[i]
        i += 1

if not old_name or not new_name:
    print("Error: need <page> and --to <new name>")
    print('Usage: kb rename <page> --to "New Name"')
    sys.exit(1)

# #250: refuse a name the file system can't hold before anything is touched
# (the rename trashes the old page before it writes the new one).
# bin/lib is on sys.path: run_body puts it there (bodies get no __file__),
# and a body run as a script gets its own directory.
from filename_budget import name_problem  # noqa: E402
from note_safety import new_page_name  # noqa: E402
if '$' in new_name:
    print("In a page's name \"$\" is written \"\uff04\".")
new_name = new_page_name(new_name)  # other notes repeat it in their links
_np = name_problem(new_name)
if _np:
    print(f"Error: can't rename to that name: {_np}", file=sys.stderr)
    sys.exit(1)

# ── Find the page ────────────────────────────────────
# athena-26: a name two pages share is refused (page_lookup): a bare [[name]]
# can't say which page it means, so rewriting every link to the page the glob
# met first can repoint links meant for the other. Naming the page by its path
# ("wiki/keywords/Claude Code") renames that one page; bare [[name]] links stay
# with the page that keeps the name, and no redirect stub brings the clash back.
from page_lookup import find_unique, wiki_pages_named  # noqa: E402
by_path = '/' in old_name or '\\' in old_name
if by_path:
    _rel_arg = old_name.replace('\\', '/').strip('/')
    if not _rel_arg.endswith('.md'):
        _rel_arg += '.md'
    page_path = os.path.realpath(os.path.join(KB, _rel_arg))
    _wiki_root = os.path.realpath(os.path.join(KB, 'wiki')) + os.sep
    from path_identity import inside as _inside
    if not _inside(page_path, _wiki_root, strict=True) or not os.path.isfile(page_path):
        print(f"Error: page not found: {old_name} (a path names a file under wiki/)")
        sys.exit(1)
    from path_identity import respell as _respell  # as the vault and its folders are spelled (12-20)
    page_path = _respell(page_path, KB)
    old_name = os.path.splitext(os.path.basename(page_path))[0]
else:
    page_path = find_unique(KB, old_name, "rename")
    if not page_path:
        print(f"Error: page not found: {old_name}")
        sys.exit(1)
# Bare [[name]] links move with the page only when no other page has the name.
shared = by_path and len(wiki_pages_named(KB, old_name)) > 1
old_rel = os.path.splitext(os.path.relpath(page_path, KB).replace('\\', '/'))[0]
new_rel = (os.path.dirname(old_rel) + '/' if '/' in old_rel else '') + new_name

# The link targets that mean this page: its vault path always, its bare name
# only when no other page shares it. [[T]] and [[T|label]] both count.
_targets = [(old_rel, new_rel), (old_rel + '.md', new_rel + '.md')]
if not shared:
    _targets.insert(0, (old_name, new_name))
# A link that a command wrote to a page whose name it can't hold has a mark in it (note_safety).
from note_safety import defuse as _defuse  # noqa: E402
_targets += [(_defuse(o), n) for o, n in _targets if _defuse(o) != o]
from note_links import link_to  # noqa: E402
_link_res = [(link_to(o), n) for o, n in _targets]


def _links_here(text):
    return any(r.search(text) for r, _ in _link_res)


def _relink(text):
    for r, n in _link_res:
        text = r.sub(lambda m, n=n: '[[' + n + (m.group(1) or '') + ']]', text)
    return text

if old_name == new_name:
    print("Error: new name is the same as the current name")
    sys.exit(1)

if '..' in new_name or '/' in new_name or '\\' in new_name:
    print(f"Error: name contains unsafe characters: {new_name}")
    sys.exit(1)
# the name must already be one file name on this platform (on
# Windows ":" and the reserved characters can't be): refuse rather than rename it
# silently, and name the form that works.
from title_path import page_path as _title_page_path, filename_stem as _title_stem, UnsafeName as _UnsafeName
try:
    _ok_name = _title_stem(new_name)
except _UnsafeName:
    _ok_name = None
if _ok_name != new_name:
    print(f"Error: '{new_name}' can't be a file name here" + (f"; try '{_ok_name}'" if _ok_name else ""))
    sys.exit(1)

# Check new name doesn't already exist
# Any case: Obsidian resolves [[claude code]] to "Claude Code.md";
# and any Unicode form, in wiki/ or projects/: the Mac's disk opens an NFD-named
# page for an NFC name, so the rename wrote over it.
from page_lookup import name_taken  # noqa: E402
_new_taken = name_taken(KB, new_name, exclude=[page_path])
if _new_taken:
    print(f"Error: a page named '{new_name}' already exists: "
          + ", ".join(os.path.relpath(f, KB) for f in _new_taken))
    sys.exit(1)

# ── Count references ─────────────────────────────────
ref_count = 0
for f in glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True):
    if f == page_path:
        continue
    if os.path.basename(f) in ('.gitkeep', '_TEMPLATE.md'):
        continue
    with open(f, 'r') as fh:
        if _links_here(fh.read()):
            ref_count += 1

# ── Preview ──────────────────────────────────────────
print(f"Rename: {old_name}")
print(f"    →   {new_name}")
print(f"References to update: {ref_count} pages")
print()

sys.path.insert(0, code_path('bin', 'lib'))
import audit  # #180: a declined prompt is logged as deny
reason = "--yes"
if not confirmed:
    try:
        answer = input("Proceed? (y/N) ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
        print()
    if answer != 'y':
        audit.record(KB, "kb rename", f'"{old_name}" --to "{new_name}"', "deny", "user-cancelled")
        print("Cancelled."); sys.exit(0)
    reason = "user-confirmed"

# ── Snapshot for undo ────────────────────────────────
from snapshot import snapshot_files

# Find all files that reference this page (will be modified by link updates)
files_to_modify = [page_path]  # the page itself
for f in glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True):
    if os.path.basename(f) in ('.gitkeep', '_TEMPLATE.md'):
        continue
    if f == page_path:
        continue
    try:
        with open(f, 'r') as fh:
            if _links_here(fh.read()):
                files_to_modify.append(f)
    except (IOError, UnicodeDecodeError):
        pass

# Snapshot: treat old file as "deleted" (moved to trash), other files as "modified"
other_files = [f for f in files_to_modify if f != page_path]
batch = snapshot_files(KB, files_to_delete=[page_path], files_to_modify=other_files,
               operation="rename", description=f'kb rename "{old_name}" --to "{new_name}"',
               reason=reason)

# Write the renamed file (old file is now in trash, read content from snapshot)
new_path = _title_page_path(os.path.dirname(page_path), new_name)
rel = os.path.relpath(page_path, KB)
trash_copy = os.path.join(batch, 'deleted', rel)
with open(trash_copy, 'r', encoding='utf-8') as f:
    content = _page_was = f.read()
print(f"Renamed file: {os.path.basename(page_path)} → {os.path.basename(new_path)}")

# ── Update title in frontmatter ──────────────────────
from note_safety import _parts, yaml_str  # noqa: E402
_head, _body = _parts(content)
content = re.sub(r'^(title:[ \t]*)"(?:[^"\\]|\\.)*"(?=[ \t]*(?:#[^\n]*)?$)', lambda m: m.group(1) + yaml_str(new_name, own=True), _head, count=1, flags=re.MULTILINE | re.DOTALL) + _body
with safe_write.open_in(KB, new_path, 'w', encoding='utf-8', was=_page_was) as f:  # the user's page, by another name
    f.write(content)

# Bump mtime so Obsidian's file-watcher fires a fresh "modify" event,
# which is what Dataview keys off to refresh its per-file metadata cache.
# Without this, a rename leaves Dataview's index pointing at the old
# (deleted) path until Obsidian is restarted — symptom witnessed
# 2026-05-21 when two LinkedIn pages renamed via this command remained
# invisible in the Recently Added dashboard despite all on-disk fields
# being correct. os.utime with None sets both atime+mtime to now.
os.utime(new_path, None)

# Mark the new file as "created" so kb undo can delete it
from snapshot import mark_created
mark_created(KB, batch, new_path)

# ── Update all wikilinks across the KB ───────────────
updated = 0
for f in sorted(glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True)):
    if os.path.basename(f) in ('.gitkeep', '_TEMPLATE.md'):
        continue
    with open(f, 'r', encoding='utf-8') as fh:
        content = fh.read()
    original = content

    content = _relink(content)

    if content != original:
        with safe_write.open_in(KB, f, 'w', encoding='utf-8', relink=_relink) as fh:
            fh.write(content)
        updated += 1

print(f"Updated wikilinks in {updated} files")

# ── Write redirect stub at old path ──────────────────
# Use the canonical write_wiki_stub() — same redirect contract used by
# Athena code anywhere stubs are written. See bin/lib/wiki_schema.py.
# Skip the stub when the OLD name carries Obsidian-forbidden chars (#^[]):
# no valid [[wikilink]] could ever resolve to such a name, so the stub is
# dead weight AND would itself re-trip the forbidden-char lint check —
# defeating a rename whose whole purpose is to retire an unclickable name.
# (This is how the bracketed 'Web: [![Cisco…' redirect tombstone arose.)
_old_name_unclickable = bool(re.search(r'[#^\[\]]', old_name))
if _old_name_unclickable:
    print("Skipped redirect stub: old name has Obsidian-forbidden chars "
          "(#^[]) — no wikilink could target it.")
# #250: likewise an OLD name over the file-name byte budget: the stub would keep
# the very file the rename retires, and kb lint would rename it again.
_old_name_over_budget = name_problem(old_name) is not None
if _old_name_over_budget:
    print("Skipped redirect stub: old name is over the file-name byte budget.")
if shared:
    print(f"Skipped redirect stub: another page keeps the name '{old_name}'.")
# A case-only rename: on a case-insensitive disk the old name's stub IS the
# renamed file, so writing it would wipe the page (review 2, athena-26).
from page_lookup import name_key as _name_key  # noqa: E402
_case_only = _name_key(old_name) == _name_key(new_name)  # NFC/NFD too
if _case_only:
    print("Skipped redirect stub: the new name differs only in case, and links resolve either way.")
if '--no-stub' not in args and not shared and not _case_only and not _old_name_unclickable and not _old_name_over_budget:
    from wiki_schema import write_wiki_stub  # type: ignore
    # Infer source_type from the wiki subdirectory we found the page in.
    _stub_source_type = 'webpage'
    _rel = os.path.relpath(page_path, KB).replace('\\', '/')
    for st, frag in (('paper', '/papers/'), ('repo', '/repos/'),
                     ('webpage', '/webpages/'), ('video', '/videos/'),
                     ('image', '/images/'), ('entity', '/entities/'),
                     ('topic', '/topics/'), ('insight', '/insights/'),
                     ('journal', '/journal/')):
        if frag in _rel:
            _stub_source_type = st
            break
    _stub = write_wiki_stub(
        vault=Path(KB), source_type=_stub_source_type,
        old_name=old_name, new_name=new_name,
    )
    if _stub is None:
        print("Skipped redirect stub: another page already has the stub's file name.")
    else:
        stub_path = str(_stub)
        mark_created(KB, batch, stub_path)
        print(f"Wrote redirect stub: {os.path.relpath(stub_path, KB)} → [[{new_name}]]")

print()
print("Done.")
print("Run 'kb lint' to verify.")
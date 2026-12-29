"""`kb remove <page>` -- soft-delete a wiki page (and optionally its raw) to
the .kb-trash/ ledger, clean up references, and update index counts.

Lifted verbatim from the `remove)` arm of bin/kb-legacy. The Bash wrapper
emitted a deprecation note to stderr UNLESS `--with-raw` was present (which
`kb delete` always forwards) -- reproduced here. The heredoc body's
sys.argv[1] (vault) becomes `root`, sys.argv[2:] (post-subcommand args) becomes
`argv`, and the top-level sys.exit(N) calls become `return N`.
"""
from __future__ import annotations

from vault_env import code_path  # code comes from the code root; the vault root is data only
import safe_write  # Security Rule 2: nothing is written outside the vault
import glob
import os
import re
import sys
from typing import List


def handle(argv: List[str], root: str) -> int:
    # Notify users -- but only when invoked directly, not when `kb delete`
    # forwards here (we detect by looking for --with-raw which delete
    # always passes). Mirrors the Bash arm's `case " $* "` (stderr only).
    if "--with-raw" not in argv:
        sys.stderr.write(
            "Note: 'kb remove' is deprecated; use 'kb delete' instead "
            "(same effect, no orphan-raw resurrection).\n"
        )

    KB = root
    args = argv

    # ── Parse arguments ──────────────────────────────────
    keep_raw = True
    page_name = None
    confirmed = False
    cascade = False
    i = 0
    while i < len(args):
        if args[i] in ('--with-raw', '--delete-raw'):
            keep_raw = False; i += 1
        elif args[i] in ('--yes', '-y'):
            confirmed = True; i += 1
        elif args[i] == '--cascade':
            cascade = True; i += 1
        elif args[i] in ('--help', '-h'):
            print("""Usage: kb remove <page> [--with-raw] [--cascade] [--yes]

Delete a wiki page and clean up all references to it.

Arguments:
  page             Page to remove (exact filename without .md)
  --with-raw       Also delete the raw source file(s)
  --cascade        If page is a hub, also delete all child pages
  --yes, -y        Skip confirmation prompt

If the page is a hub (has child pages linked in its body):
  Default:    children stay, just lose their hub link (ungroup)
  --cascade:  hub AND all children are deleted

Examples:
  kb remove "Career Ops"                         # remove page, keep raw
  kb remove "Career Ops" --with-raw              # also delete raw source
  kb remove "Stanford AI Courses"                # remove hub, ungroup children
  kb remove "Stanford AI Courses" --cascade      # remove hub + all children
""")
            return 0
        else:
            if page_name is None:
                page_name = args[i]
            i += 1

    if not page_name:
        print("Error: need a page name")
        print('Usage: kb remove <page> [--with-raw] [--cascade] [--yes]')
        return 1

    # ── Find the page ────────────────────────────────────
    def find_wiki_page(name):
        # athena-26: a name two pages share stops here, naming both.
        from page_lookup import find_unique
        return find_unique(KB, name, "remove")

    page_path = find_wiki_page(page_name)
    if not page_path:
        print(f"Error: page not found: {page_name}")
        return 1

    # ── Extract raw paths ────────────────────────────────
    raw_paths = []
    with open(page_path, 'r', encoding='utf-8') as f:
        content = f.read()
    m = re.match(r'^---\s*\n(.*?)\n---', content, re.DOTALL)
    if m:
        fm_text = m.group(1)
        # Single raw_path
        rm = re.search(r'^raw_path:\s*"?([^"\n]+)"?', fm_text, re.MULTILINE)
        if rm and rm.group(1).strip():
            raw_paths.append(rm.group(1).strip())
        # Multiple raw_paths
        in_list = False
        for line in fm_text.split('\n'):
            if re.match(r'^raw_paths:', line):
                in_list = True; continue
            if in_list:
                lm = re.match(r'^\s+-\s+"?([^"]+)"?', line)
                if lm:
                    raw_paths.append(lm.group(1).strip())
                elif line.strip() and not line.startswith(' '):
                    in_list = False

    # ── Find references ──────────────────────────────────
    ref_count = 0
    for f in glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True):
        if f == page_path:
            continue
        if os.path.basename(f) in ('.gitkeep', '_TEMPLATE.md'):
            continue
        with open(f, 'r') as fh:
            if f'[[{page_name}]]' in fh.read():
                ref_count += 1

    # ── Detect hub (page has [[child]] links in body table rows) ──
    children = []
    # A hub has wikilinks in table rows in its body (after frontmatter)
    body_start = content.find('---', content.find('---') + 3)
    if body_start > 0:
        body = content[body_start + 3:]
        # Find [[links]] inside table rows (lines starting with |)
        for line in body.split('\n'):
            if line.startswith('|') and '[[' in line:
                for cm in re.finditer(r'\[\[([^\]|]+?)(?:\|[^\]]+?)?\]\]', line):
                    child = cm.group(1)
                    if child != page_name:
                        children.append(child)

    is_hub = len(children) > 0

    # ── Show what will happen ────────────────────────────
    print(f"Page:       {os.path.relpath(page_path, KB)}")
    if raw_paths:
        for rp in raw_paths:
            print(f"Raw source: {rp}{'  (will delete)' if not keep_raw else '  (keeping)'}")
    print(f"References: {ref_count} other pages link to this")

    if is_hub:
        print()
        print(f"*** This is a hub page with {len(children)} children:")
        for c in children:
            print(f"    - {c}")
        if cascade:
            print()
            print(f"  --cascade: hub AND all {len(children)} children will be DELETED")
        else:
            print()
            print(f"  Children will be ungrouped (kept, but hub link removed)")
            print(f"  Use --cascade to delete children too")
    print()

    if not keep_raw:
        print("WARNING: --with-raw will permanently delete the raw source file(s)")
        print()

    # ── Confirm ──────────────────────────────────────────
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
            audit.record(KB, "kb remove", page_name, "deny", "user-cancelled")
            print("Cancelled.")
            return 0
        reason = "user-confirmed"

    # ── Soft delete: move to trash ───────────────────────
    sys.path.insert(0, code_path('bin', 'lib'))

    # Collect all files to trash
    files_to_trash = [page_path]

    # Cascade: also trash children
    if is_hub and cascade:
        for child_name in children:
            child_path = find_wiki_page(child_name)
            if child_path:
                files_to_trash.append(child_path)
                # Collect child raw paths
                if not keep_raw:
                    with open(child_path, 'r') as f:
                        cc = f.read()
                    cm = re.match(r'^---\s*\n(.*?)\n---', cc, re.DOTALL)
                    if cm:
                        for line in cm.group(1).split('\n'):
                            rm = re.match(r'^raw_path:\s*"?([^"\n]+)"?', line)
                            if rm and rm.group(1).strip():
                                raw_paths.append(rm.group(1).strip())
                            lm = re.match(r'^\s+-\s+"?([^"]+)"?', line)
                            if lm and lm.group(1).startswith('raw/'):
                                raw_paths.append(lm.group(1).strip())

    # Trash raw sources if requested (validate paths stay within KB)
    if not keep_raw:
        # A raw is the source of every page that lists it. After `kb merge`
        # the loser's raw sits on the winner's raw_paths; removing a page
        # that also lists it (a re-created duplicate, 2026-11-22) must not
        # pull it from under the winner. Keep it and say who uses it.
        from path_identity import identity
        _removing = {identity(f) for f in files_to_trash} - {None}
        _users = _raw_users(KB, _removing)
        for rp in raw_paths:
            if _users.get(rp.strip().strip('"').strip("'")):
                names = ", ".join(f"[[{n}]]" for n in sorted(_users[rp]))
                print(f"Kept raw:   {rp}  (still used by {names})")
                continue
            # Only a file in raw/ is this page's raw. raw_path is the page's word: it could
            # name .athena/config.json, another page, or (raw/x/..) the whole raw/ folder.
            rel_rp = safe_write.raw_rel(rp.strip().strip('"').strip("'"))
            full_rp = rel_rp and os.path.join(KB, *rel_rp.split("/"))
            if not rel_rp or (os.path.lexists(full_rp) and not safe_write.raw_source(KB, rel_rp)):
                print(f"WARNING: raw_path is not a file in raw/, skipping: {rp}")
                continue
            if os.path.exists(full_rp):
                files_to_trash.append(full_rp)
            # Also companion PDFs
            pdf_path = re.sub(r'\.md$', '.pdf', full_rp)
            if os.path.exists(pdf_path):
                files_to_trash.append(pdf_path)
            # And its local images, raw/assets/<raw stem>/ (webpage images;
            # a paper's PDF figures since arcus 0.8.0), in the same batch so
            # `kb undo` brings them back and lint finds no orphan dir.
            asset_dir = os.path.join(KB, 'raw', 'assets',
                                     os.path.splitext(os.path.basename(full_rp))[0])
            if (os.path.isdir(asset_dir) and not os.path.islink(asset_dir)
                    and asset_dir not in files_to_trash):
                files_to_trash.append(asset_dir)

    # Move to trash FIRST, then record in ledger
    desc = f"kb remove {page_name}"
    if cascade:
        desc += f" --cascade ({len(children)} children)"
    # One batch holds everything this remove changes, so one `kb undo` restores it:
    # the trashed files, and pre-edit copies of every page whose references are
    # cleaned below and of index.md (12-20: the batch said "modified": [] while
    # two topic pages lost their links).
    unlinked = [page_name, *(children if (is_hub and cascade) else [])]
    edits = _reference_edits(KB, page_name, unlinked[1:], files_to_trash)
    from path_identity import inside as _inside_vault
    for _f in [f for f in edits if not _inside_vault(f, KB)]:
        # A page reached through a link out of the vault: never written (Security
        # rule 2), and the snapshot would refuse it (review 12-20).
        print(f"WARNING: {os.path.relpath(_f, KB)} resolves outside the vault; its link to [[{page_name}]] is left")
        del edits[_f]
    index_path = os.path.join(KB, 'index.md')
    _index_ok = os.path.exists(index_path) and _inside_vault(index_path, KB)
    to_modify = list(edits) + ([index_path] if _index_ok else [])
    from snapshot import snapshot_files
    batch = snapshot_files(KB, files_to_trash, to_modify, operation="remove", description=desc, reason=reason)
    print(f"Trashed {len(files_to_trash)} file(s) → .kb-trash/")
    print(f"  Use 'kb undo' to restore")

    # Record URL as 'removed' in url-resolved.tsv (AFTER successful trash)
    # Canonical resolved-URL index is inbox/url-resolved.tsv (every other
    # reader/writer uses it — kb_commands.py, wiki_page.py, process_clip.py,
    # canonical_source.py). Recording 'removed' anywhere else silently breaks
    # the recapture-from-scratch guarantee (Operating Principle #4). One row
    # per URL the page holds: url:, or each of a merged page's urls:.
    # url_status.append_row makes the inbox dir (after the trash succeeded) and
    # writes the 4-column row with its timestamp (it used to repeat the URL and
    # leave the timestamp empty).
    import url_status
    for url in url_status.page_urls(content):
        url_status.append_row(KB, 'removed', page_name, url)

    # ── Clean up references in other pages ───────────────
    # (computed by _reference_edits before the snapshot; written now)
    cleaned = 0
    for f, content in edits.items():
        with safe_write.open_in(root, f, 'w', encoding='utf-8', relink=lambda t: _without_links(t, unlinked)) as fh:
            fh.write(content)
        cleaned += 1

    if cleaned:
        print(f"Cleaned references in {cleaned} files")

    # ── Update index.md count ────────────────────────────
    if _index_ok:
        with open(index_path, 'r') as f:
            idx = f.read()
        actual_wiki = len([f for f in glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True)
                           if '.gitkeep' not in f and '_TEMPLATE' not in f])
        actual_raw = len([f for f in glob.glob(os.path.join(KB, 'raw', '**', '*.md'), recursive=True)
                          if '.gitkeep' not in f and '_TEMPLATE' not in f])
        idx = re.sub(r'>\s*\d+\s+sources?\s*·\s*\d+\s+wiki pages?',
                     f'> {actual_raw} sources · {actual_wiki} wiki pages', idx)
        with safe_write.open_in(root, index_path, 'w') as f:
            f.write(idx)

    print()
    print("Done.")
    print("Run 'kb lint' to verify.")
    return 0


def _reference_edits(KB, page_name, children, files_to_trash):
    """{wiki file: new content} for every page (not being trashed) whose
    references to the removed page (and cascaded children) are cleaned:
    related: entries and a hub's rows go, inline [[links]] become plain text."""
    from path_identity import identity
    trashing = {identity(f) for f in files_to_trash} - {None}
    names = [page_name] + list(children)
    edits = {}
    for f in sorted(glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True)):
        if os.path.basename(f) in ('.gitkeep', '_TEMPLATE.md'):
            continue
        if not os.path.exists(f) or identity(f) in trashing:
            continue
        with open(f, 'r', encoding='utf-8') as fh:
            content = fh.read()
        new = _without_links(content, names)
        if new != content:
            edits[f] = new
    return edits


def _without_links(content, names):
    from note_links import in_properties, name_for, own_entry, own_row, without_related
    from note_safety import _parts, related_forms  # #248
    for name in names:
        link = f'[[{name}]]'
        if link not in content and not any(form in content for form in related_forms(name)):
            continue
        # A line goes where it is an entry: in related:, under Connections, a row that Athena wrote for the page in a hub. Anywhere else it
        # is the user's. A code block or a query stays as it is, as in kb lint.
        head, body = _parts(without_related(content, name))
        head = in_properties(head, re.compile(re.escape(link)), lambda m: name_for(m, name))
        lines, entries, code = [], False, ''
        for line in body.split('\n'):
            mark = re.match(r'[ \t>]*(`{3,}|~{3,})(.*)', line)
            if code or mark:
                code = '' if code and mark and mark.group(1).startswith(code) and not mark.group(2).strip() else code or mark.group(1)
            elif re.match(r'#{1,6}\s', line):
                entries = bool(re.match(r'##\s+Connections\s*$', line))
            if not code and not mark and (own_row(line, name) or entries and own_entry(line, name)):
                continue
            if not code and not mark and link in line:
                line = re.sub(r'(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|' + re.escape(link), lambda m: m.group() if m.group(1) else name_for(m, name), line)
            lines.append(line)
        content = head + '\n'.join(lines)
    return content


def _raw_users(KB, removing):
    """{raw rel path: {page names}} for every wiki page NOT being removed
    (`removing`: their path_identity.identity()), from frontmatter raw_path / raw_paths."""
    from path_identity import identity
    users = {}
    for f in glob.glob(os.path.join(KB, 'wiki', '**', '*.md'), recursive=True):
        if identity(f) in removing:
            continue
        try:
            with open(f, 'r', encoding='utf-8') as fh:
                text = fh.read()
        except (IOError, UnicodeDecodeError):
            continue
        fm = re.match(r'^---\s*\n(.*?)\n---', text, re.DOTALL)
        if not fm:
            continue
        name = os.path.splitext(os.path.basename(f))[0]
        in_list = False
        for line in fm.group(1).split('\n'):
            rm = re.match(r'^raw_path:\s*"?([^"\n]+?)"?\s*$', line)
            if rm:
                users.setdefault(rm.group(1).strip(), set()).add(name)
                in_list = False
                continue
            if re.match(r'^raw_paths:', line):
                in_list = True
                continue
            if in_list:
                lm = re.match(r'^\s+-\s+"?([^"]+?)"?\s*$', line)
                if lm:
                    users.setdefault(lm.group(1).strip(), set()).add(name)
                elif line.strip() and not line.startswith(' '):
                    in_list = False
    return users

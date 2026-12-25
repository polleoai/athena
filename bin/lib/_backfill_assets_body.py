from vault_env import code_path  # code comes from the code root; the vault root is data only
import os, sys, glob
from pathlib import Path
KB = sys.argv[1]; args = sys.argv[2:]
sys.path.insert(0, code_path('bin', 'lib'))
from asset_download import download_assets, IMG_RE, rewrite_wiki_body_assets

target_slug = None
if '--page' in args:
    target_slug = args[args.index('--page') + 1]

raw_glob = os.path.join(KB, 'raw/webpages/artifacts/*.md')
candidates = sorted(glob.glob(raw_glob))
if target_slug:
    candidates = [p for p in candidates if Path(p).stem == target_slug]
    if not candidates:
        print(f"No raw page found for slug: {target_slug}"); sys.exit(1)

processed = skipped = touched = wiki_touched = wiki_replacements = 0
raw_writes = []  # (raw, localized text): one .kb-trash batch, then the writes (athena-17)
for raw_path in candidates:
    slug = Path(raw_path).stem
    text = Path(raw_path).read_text(encoding='utf-8')
    # Cheap pre-check: does the page reference any http(s) image at all?
    # Trigger processing if either (a) HTTP(S) images need download, or
    # (b) `data:` URI placeholder stubs are present (they get stripped by
    # download_assets, not downloaded). Lazy-load placeholders left in
    # markdown produce huge base64 noise lines — see asset_download.py.
    needs_work = [m for m in IMG_RE.finditer(text)
                  if m.group(2).startswith(('http://', 'https://', 'data:'))]
    if not needs_work:
        skipped += 1; continue
    remote_imgs = [m for m in needs_work if m.group(2).startswith(('http://', 'https://'))]
    data_imgs = [m for m in needs_work if m.group(2).startswith('data:')]
    msg_parts = []
    if remote_imgs: msg_parts.append(f"{len(remote_imgs)} remote")
    if data_imgs: msg_parts.append(f"{len(data_imgs)} data: stub(s)")
    print(f"  {slug} — {', '.join(msg_parts)}")
    new_text = download_assets(text, slug, Path(KB))
    processed += 1
    if new_text != text:
        raw_writes.append((raw_path, new_text)); touched += 1  # written below, after the snapshot
    # Propagate the asset rewrite into the wiki page's body so it stops
    # 404-ing on the same hot-link URLs the raw just localized.
    n_wiki = rewrite_wiki_body_assets(slug, Path(KB))
    if n_wiki:
        wiki_touched += 1
        wiki_replacements += n_wiki
        print(f"    └─ wiki body: {n_wiki} ref(s) rewritten")

if raw_writes:
    # Snapshot every raw this run localizes, then write them, so `kb undo`
    # brings back the remote links byte for byte (athena-17).
    from raw_guard import snapshot_then_write
    snapshot_then_write(KB, raw_writes, "backfill-assets",
                        f"kb backfill-assets ({len(raw_writes)} raws)")
print()
print(f"Backfill complete: {processed} processed, {touched} raw rewritten, {skipped} already local.")
if wiki_touched:
    print(f"  Wiki: {wiki_touched} page(s) updated with {wiki_replacements} asset reference(s).")
print(f"Failures (if any) logged to inbox/asset-retry.tsv. Use 'kb retry-assets' to retry.")

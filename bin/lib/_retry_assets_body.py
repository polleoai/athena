from vault_env import code_path  # code comes from the code root; the vault root is data only
import safe_write  # Security Rule 2: nothing is written outside the vault
import os, sys
from pathlib import Path
KB = Path(sys.argv[1])
sys.path.insert(0, code_path('bin', 'lib'))
from asset_download import download_assets, IMG_RE

retry = KB / 'inbox' / 'asset-retry.tsv'
if not retry.exists():
    print("Nothing to retry — inbox/asset-retry.tsv does not exist."); sys.exit(0)

lines = retry.read_text(encoding='utf-8').splitlines()
if len(lines) <= 1:
    print("Nothing to retry — file is empty."); sys.exit(0)

# Group failures by page so each page is processed once.
by_page = {}
for ln in lines[1:]:
    parts = ln.split('\t')
    if len(parts) < 2: continue
    by_page.setdefault(parts[0], []).append(parts[1])

# Truncate the retry file; download_assets will re-append any still-failing.
safe_write.write_text(KB, retry, "page_slug\turl\talt\terror\ttried_at\n", encoding='utf-8')

still_failing = 0
raw_writes = []  # (raw, rewritten text): one .kb-trash batch, then the writes (athena-17)
for slug, urls in by_page.items():
    raw_path = safe_write.raw_source(KB, f"raw/webpages/artifacts/{slug}.md")  # the queue names it
    raw_path = raw_path and Path(raw_path)
    if not raw_path or '/' in slug or '\\' in slug:
        print(f"  skip {slug}: raw page missing"); continue
    text = raw_path.read_text(encoding='utf-8')
    new_text = download_assets(text, slug, KB)
    if new_text != text:
        raw_writes.append((str(raw_path), new_text))  # written below, after the snapshot
        recovered = sum(1 for u in urls if u not in new_text)
        print(f"  {slug}: recovered {recovered}/{len(urls)}")
    else:
        print(f"  {slug}: 0/{len(urls)} recovered")

if raw_writes:
    # Snapshot every raw this run rewrites, then write them, so `kb undo`
    # brings back the old links byte for byte (athena-17).
    from raw_guard import snapshot_then_write
    snapshot_then_write(str(KB), raw_writes, "retry-assets", f"kb retry-assets ({len(raw_writes)} raws)")

# Count what's still in the file after re-runs.
remaining = retry.read_text(encoding='utf-8').splitlines()[1:]
print()
print(f"Done. {len(remaining)} URL(s) still failing — inspect inbox/asset-retry.tsv.")

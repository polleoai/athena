"""Source pages for test vaults, shaped like real captures.

Every page a capture writes carries `raw_path:` and has that raw on disk; a
hand-written page without it skips every code path keyed on the raw (the
refresh target, the lint rename's later checks, merge and remove's shared-raw
handling). The #250 follow-up gaps hid there: the tests' pages had no
raw_path, the owner's pages all do. Use source_page() for any source page a
test needs; pass raw_path=None only to test a page that really has none.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

BODY = "Ordinary page text with enough words to count as a body. " * 6
RAW_BODY = "\n\n".join(["Release pipelines ship faster when the boring parts are automated and observable."] * 4)


def _slug(stem: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
    return (s or "page")[:60] + "-" + hashlib.sha256(stem.encode("utf-8")).hexdigest()[:8]


def source_page(kb: Path, stem: str, *, url: str = "https://example.com/a", raw_path: str | None = "",
                source_type: str = "webpage", subdir: str = "wiki/format/webpages", body: str = BODY,
                extra: str = "") -> Path:
    """Write <kb>/<subdir>/<stem>.md and, by default, the raw that backs it.

    raw_path="" (the default) derives one under raw/webpages/artifacts/ and writes
    that raw if it isn't there; a given raw_path is used (and written if missing);
    raw_path=None writes a page with no raw_path line.
    """
    if raw_path == "":
        raw_path = f"raw/webpages/artifacts/{_slug(stem)}.md"
    if raw_path is not None:
        raw = kb / raw_path
        if not raw.exists():
            raw.parent.mkdir(parents=True, exist_ok=True)
            raw.write_text(f'---\ntitle: "X"\nsource: "{url}"\n---\n\n# X\n\n{RAW_BODY}\n', encoding="utf-8")
    page = kb / subdir / f"{stem}.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    title = stem.replace("\\", "\\\\").replace('"', '\\"')
    raw_line = f'raw_path: "{raw_path}"\n' if raw_path is not None else ""
    page.write_text(f'---\ntitle: "{title}"\nsource_type: "{source_type}"\nurl: "{url}"\n{raw_line}'
                    f'date_added: 2026-11-28\nlast_updated: 2026-11-28\nrelated:\nsummary: "s"\n{extra}---\n\n'
                    f'{body}\n', encoding="utf-8")
    return page

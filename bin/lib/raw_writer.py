"""raw_writer — the single typed write API for raw artifacts.

Phase 2 of the schema refactor. This is the function every raw-write
caller must funnel through (Phase 3 migrates each one). It enforces:

  * Schema validation (RawFrontmatter) — bad data rejected at write time
  * Slug derivation via slug.derive_slug — collision-bait rejected
  * URL canonicalization via url_canonical.canonicalize — tracking params
    stripped, /blob/→/resolve/, DOI alias collapsed, before storage
  * Destination is always raw/<category>/artifacts/<slug>.md
    (lint #49 made this impossible to drift, but enforcing here is
    cheaper than letting bad writes happen and fixing them later)
  * Atomic write via temp + rename (no half-written files)
  * Frontmatter is YAML, never the legacy header-bullet form

When this is the only writer in the vault (Phase 4), the following lint
sections become unnecessary because their bug class is impossible:
  - #38 Duplicate X status-id from tracking-param dups (canonicalize strips)
  - #39 Collision-bait raw slug (slug.derive_slug rejects)
  - #41 Empty raw_path (RawFrontmatter requires non-empty title)
  - #46 Invalid YAML frontmatter (Pydantic→YAML serialization is correct)
  - #49 Raw outside artifacts/ (path is constructed, not user-controlled)

Pure on inputs except for the final atomic write. Safe to call from
anywhere as long as `vault_root` is the vault directory.
"""

from __future__ import annotations

import safe_write  # Security Rule 2: nothing is written outside the vault
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from schemas import RawFrontmatter
from slug import SlugDerivationError, derive_slug
from url_canonical import canonicalize
from note_safety import md_text, yaml_inner  # noqa: E402  (#248)
from note_safety import page_title


class RawWriterError(ValueError):
    """Raised when a raw write fails any precondition. Catch this in
    callers to either retry with corrected data or surface to the user."""


class DegradedContentError(RawWriterError):
    """Subclass for write refusals where the INCOMING content itself is the
    problem (degraded-fetch markers, thin overwrite of a substantive raw,
    LinkedIn interstitial).

    Callers (process_clip) treat this differently from generic RawWriterError:
    retrying with the same input is guaranteed to fail again because the data
    on disk is deterministic. The right action is to quarantine the source
    artifact (e.g., move the Web Clipper clip to clippings/_failed/) rather
    than leaving it in the watchdog's retry queue.

    Refusals NOT caught by this subclass (e.g., transient OSError, slug
    derivation failure) stay as RawWriterError so callers can still retry
    them when conditions change.
    """


# Map source_type → on-disk category directory under raw/
# Mirrors config.raw_dir() but kept local so this module has no
# dependency on shell-config helpers (test-friendliness).
_CATEGORY_DIR = {
    "paper": "papers",
    "repo": "repos",
    "webpage": "webpages",
    "video": "videos",
    "image": "images",
    "book": "books",
}

_RESERVED_KEYS = {"title", "source", "captured_at"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _yaml_escape(s: str) -> str:
    """Escape for a double-quoted YAML scalar kept on ONE physical line.

    Besides backslash/quote, newlines/CR/tab become escape sequences so a
    multi-line value can't split the frontmatter across physical lines.
    Witnessed 2026-05-26: an X.com <title> that stuffs the whole tweet in
    ('elvis on X: "…\\n\\n…" / X') rendered a multi-line `title:` value, which
    Obsidian's Properties parser flags as "Invalid properties".
    """
    return yaml_inner(s)  # #248: a real serializer, not string formatting


def _format_fm_value(key: str, value: Any) -> str:
    """Render one frontmatter line. Lists become YAML-list form."""
    if isinstance(value, list):
        if not value:
            return f"{key}: []"
        lines = [f"{key}:"]
        for item in value:
            lines.append(f'  - "{_yaml_escape(str(item))}"')
        return "\n".join(lines)
    if isinstance(value, bool):
        return f"{key}: {'true' if value else 'false'}"
    if isinstance(value, (int, float)):
        return f"{key}: {value}"
    return f'{key}: "{_yaml_escape(str(value))}"'


def write_raw(
    *,
    vault_root: str | Path,
    source_type: str,
    url: str | None,
    title: str,
    body: str,
    extra: dict[str, Any] | None = None,
    canonicalize_url: bool = True,
    slug_override: str | None = None,
    source_url_override: str | None = None,
) -> Path:
    """Write a raw artifact with full schema validation.

    Args:
        vault_root: Absolute path to the Athena vault.
        source_type: 'paper' | 'repo' | 'webpage' | 'video' | 'image' | 'book'.
            Determines storage subdirectory and slug-derivation policy.
        url: Source URL. Required for most categories (URL_DERIVED slug
            policy); optional for books (TITLE_DERIVED).
        title: Page title. Will be HTML-unescaped at the boundary so
            '&amp;' from source <title> doesn't reach the H1.
        body: The raw content (markdown). Frontmatter is added automatically;
            if `body` already starts with `---\\n...\\n---`, that block is
            stripped first to avoid double-frontmatter (was lint #48).
        extra: Optional category-specific fields (stars, language, authors).
            Reserved keys (title, source, captured_at) are silently skipped.
        canonicalize_url: If True (default), canonicalize the URL before
            storage. Set False only when the caller has already canonicalized.
        source_url_override: If set, written to the `source:` frontmatter in
            place of the (canonical) URL, WITHOUT affecting slug derivation or
            the storage path. Use when the canonical form is a dedup key the
            origin host does not serve (LinkedIn synthetic /posts/ugcpost-<id>)
            so the clickable `source:` stays resolvable while the slug/dedup
            identity remains canonical. See url_canonical.is_unservable_canonical.

    Returns:
        Absolute path of the written file.

    Raises:
        RawWriterError: If schema validation, slug derivation, or filesystem
            ops fail. Always wraps the underlying error for clarity.
    """
    vault = Path(vault_root)
    if not vault.is_dir():
        raise RawWriterError(f"vault_root must exist: {vault!r}")

    cat_dir = _CATEGORY_DIR.get(source_type)
    if cat_dir is None:
        raise RawWriterError(
            f"source_type={source_type!r} not recognized; expected one of "
            f"{sorted(_CATEGORY_DIR)}"
        )

    if not title or not title.strip():
        raise RawWriterError("title is required and must be non-empty")
    if not body or not body.strip():
        raise RawWriterError("body is required and must be non-empty")

    title = page_title(title)

    canonical_url: str | None = None
    if url and url.strip():
        if canonicalize_url:
            canonical_url = canonicalize(url).url
        else:
            canonical_url = url.strip()

    # Slug derivation enforces per-category policy. Map source_type to
    # the plural-form category that slug.policy_for() uses.
    if slug_override:
        # Caller has a stable slug already (file-ingest from a known
        # filename, or a re-write where the existing slug must be kept).
        # We still normalize through slug.py's _normalize to enforce the
        # filesystem-safe character set.
        from slug import _normalize as _norm_slug
        slug = _norm_slug(slug_override)
        if not slug:
            raise RawWriterError(
                f"slug_override={slug_override!r} normalized to empty"
            )
    else:
        try:
            slug = derive_slug(cat_dir, canonical_url, title)
        except SlugDerivationError as exc:
            raise RawWriterError(f"slug derivation failed: {exc}") from exc

    # Validate the assembled frontmatter against the schema BEFORE any
    # filesystem writes — surfaces malformed extras immediately.
    fm_dict: dict[str, Any] = {
        "title": title,
        "captured_at": _now_iso(),
    }
    if canonical_url:
        # The slug/dedup identity is always `canonical_url` (below); the
        # `source:` link, however, must stay resolvable. When the caller passes
        # a source_url_override (canonical is an unservable dedup key, e.g. a
        # LinkedIn synthetic /posts/ugcpost-<id>), record that instead.
        override = (source_url_override or "").strip()
        fm_dict["source"] = override or canonical_url
    if extra:
        for k, v in extra.items():
            if k in _RESERVED_KEYS:
                continue
            fm_dict[k] = v
    try:
        RawFrontmatter(**fm_dict)
    except ValidationError as exc:
        raise RawWriterError(
            f"frontmatter validation failed: {exc.errors()[0]['msg']}"
        ) from exc

    # Strip any leaked frontmatter from the body — preempts lint #48.
    from note_safety import defuse  # every capture passes here: nothing Dataview would run stays
    from page_html import as_markdown  # its own HTML becomes Markdown
    cleaned_body = defuse(as_markdown(_strip_leading_frontmatter(body).rstrip()), vault_root)

    # Render YAML frontmatter
    fm_lines = ["---"]
    for key, val in fm_dict.items():
        fm_lines.append(_format_fm_value(key, val))
    fm_lines.append("---")
    h1 = f"# {md_text(title)}"
    content = "\n".join(fm_lines) + "\n\n" + h1 + "\n\n" + cleaned_body + "\n"

    # Compose destination path
    artifacts = vault / "raw" / cat_dir / "artifacts"
    safe_write.makedirs(vault_root, artifacts)
    out = artifacts / f"{slug}.md"

    # Distinct-source collision guard. A raw file belongs to the URL recorded
    # in its own `source:` frontmatter; a write for a DIFFERENT source is not
    # entitled to that filename and takes `<slug>-2`, `-3`, ... instead.
    #
    # capture.resolve_raw_path already computed this, printed the `-2` name to
    # the user, and had its decision dropped when handle_webpage reassigned
    # raw_file from the writer's return. Placing the rule here — inside the
    # component that owns path derivation — leaves no return value for a
    # caller to ignore, and covers kb-capture, the Web Clipper and the MCP
    # server alike.
    #
    # Deliberately ordered BEFORE the content guards below: once a colliding
    # write is redirected to a free path, there is no existing file for those
    # guards to reason about. They stay for the same-URL case, where a
    # re-capture legitimately overwrites in place.
    # Same-source twin guard (2026-11-22). A NEW path for a source that an
    # existing raw of this category already records means a second capture
    # path (or a changed slug scheme, or a race) is about to write a twin:
    # write to the existing raw instead. 5 arXiv papers had twins this way.
    if canonical_url and not out.exists():
        twin_of = _existing_same_source(artifacts, canonical_url)
        if twin_of is not None:
            import sys as _sys
            print(f"  note: {canonical_url} is already captured as {twin_of.name}; "
                  f"writing there, not a second copy", file=_sys.stderr)
            out = twin_of
    out = _resolve_distinct_source(out, canonical_url)

    # Thin-overwrite guard. Refuse to clobber an existing larger raw with
    # significantly smaller new content. The "auth-wall capture overwrites
    # the good raw with 'Sign Up | LinkedIn'" failure mode (witnessed
    # during 0.10.0 capture-deep development) cost us the Praneeta raw
    # before being caught by git restore. This guard prevents the bug
    # class regardless of which capture path produced the thin content
    # (kb-capture timeout, Web Clipper auth-wall, capture-deep pre-login,
    # any future writer). Threshold: new content < 1KB AND existing > 5x
    # the new content. Bypass via CAPTCHA: if the URL has no canonical
    # form (just a hash slug), skip the check (synthetic captures).
    # Added 0.10.0 per the data-protection-is-#1-priority operating principle.
    # ALWAYS refuse to overwrite an existing raw with content that matches
    # known degraded-fetch patterns (auth wall, post-not-found, generic
    # error pages). These are size-independent — even a 5KB auth wall
    # is still garbage that shouldn't replace a 5KB real post. Pattern-
    # match against the actual incoming content.
    # 0.10.13: added after the Kumo case where capture-deep + auto-recapture
    # silently overwrote a 1.5KB Web Clipper raw with a 0.6KB "Post not
    # found" page (size ratio only 2.4x — old guard's 5x rule didn't fire).
    _DEGRADED_FETCH_MARKERS = (
        "Post not found",
        "This post was deleted or removed",
        "We couldn't find a post at this URL",
        "Sign Up | LinkedIn",
        "Join LinkedIn now",
        # The wall that slipped past on 2026-09-17: LinkedIn serves this
        # wording for /feed/ when logged out. Enumerated lists only know the
        # variants someone has already been bitten by — the structural
        # distinct-source guard above is what covers the unlisted ones.
        "New to LinkedIn?",
        "By continuing, you agree to LinkedIn",
        "Page not found",
        "404 Not Found",
    )
    if out.exists():
        for marker in _DEGRADED_FETCH_MARKERS:
            if marker in content:
                raise DegradedContentError(
                    f"refusing to overwrite existing raw at {out.name} with "
                    f"degraded-fetch content (matched marker: {marker!r}). "
                    f"This usually means the source URL no longer resolves "
                    f"(deleted post, login required, or transient error). "
                    f"To force overwrite, delete {out.name} first."
                )

    # ALWAYS refuse to write (new OR overwrite) when content matches the
    # LinkedIn external-link interstitial page. These pages have a fixed
    # shape — title is "LinkedIn", body warns about an external link with
    # phrases like "we're unable to verify it for safety" and "this link
    # will take you to a page that's not on LinkedIn". Writing them
    # produces sparse wiki pages with garbage titles and no real content.
    # The destination URL is embedded in the body — extract it into the
    # error message so the caller can re-queue the right URL.
    # Bug class surfaced 0.10.16 (Discord/decodingtrust/arxiv sparse pages).
    _INTERSTITIAL_MARKERS = (
        "we're unable to verify it for safety",
        "we are unable to verify it for safety",
        "will take you to a page that's not on LinkedIn",
        "will take you to a page that is not on LinkedIn",
        "Because this is an external link",
    )
    interstitial_hit = next((m for m in _INTERSTITIAL_MARKERS if m in content), None)
    if interstitial_hit:
        # Try to extract the destination URL from the interstitial body so
        # the caller can re-queue it. LinkedIn renders the destination as
        # a markdown-style link `[https://x](https://x)` near the bottom.
        dest_match = re.search(
            r"\[(https?://[^\]\s]+)\]\(https?://[^)\s]+\)",
            content,
        )
        dest_hint = (
            f" The destination URL appears to be {dest_match.group(1)} — "
            f"queue THAT URL instead." if dest_match
            else " No destination URL recoverable from the interstitial body."
        )
        raise DegradedContentError(
            f"refusing to write LinkedIn external-link interstitial as a "
            f"raw page (matched: {interstitial_hit!r}). The interstitial "
            f"is LinkedIn's safety warning, not real content.{dest_hint}"
        )

    # Size-based thin-overwrite guard. Two thresholds — both must agree
    # this is fishy enough to block. Tightened in 0.10.13 from 5x → 2x
    # ratio after a 1548 → 641 (2.4x) auth-wall overwrite slipped past.
    # Threshold: new content < 1KB AND existing > 2x the new content.
    # 1KB is the rough floor below which an article-style raw is
    # unlikely to be substantive; existing-bigger-by-2x is suspicious
    # enough to refuse without being so aggressive it blocks legitimate
    # Web Clipper updates that genuinely shrunk a page.
    # Added 0.10.0 per the data-protection-is-#1-priority operating principle.
    # athena-26: a lint rebuild (lint #15e's stand-in, made from the wiki page)
    # is not the source, so no guard defends it from a capture of the source:
    # a tweet is shorter than its rebuilt summary. Its bytes are snapshotted
    # to .kb-trash just before the write, so `kb undo` brings them back.
    from raw_rebuilds import is_rebuild as _is_rebuild
    replacing_rebuild = out.exists() and _is_rebuild(out)

    if out.exists() and len(content) < 1024 and not replacing_rebuild:
        try:
            existing_size = out.stat().st_size
            if existing_size > len(content) * 2:
                raise DegradedContentError(
                    f"refusing to overwrite existing {existing_size}-byte raw "
                    f"with thin {len(content)}-byte content at {out.name} "
                    f"(likely auth-wall capture / failed fetch). To force "
                    f"overwrite, delete {out.name} first or use a larger capture."
                )
        except OSError:
            pass  # stat failed; let the write proceed and fail naturally

    if replacing_rebuild:
        from snapshot import snapshot_files
        snapshot_files(str(vault_root), files_to_delete=[], files_to_modify=[str(out)],
                       operation="recapture",
                       description=f"lint rebuild of {out.name} replaced by a capture of {url or 'its source'}")
        print(f"  {out.name} was a lint rebuild of its wiki page; replaced by this capture "
              f"(the rebuild is in .kb-trash; run kb refresh-wiki on its page)")

    # Atomic write — temp + rename ensures no half-written file ever lands
    try:
        safe_write.replace_text(vault_root, out, content, encoding="utf-8")
    except OSError as exc:
        raise RawWriterError(f"filesystem write failed: {exc}") from exc

    return out


_FM_SOURCE_RE = re.compile(r'^source:\s*"?([^"\n]+)"?\s*$', re.MULTILINE)


def _recorded_source(path: Path) -> str:
    """The `source:` URL a raw file records for itself, or "" if unreadable.

    Read from frontmatter rather than the first URL anywhere in the file: a
    body full of lnkd.in links would otherwise decide the file's identity.
    """
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:2048]
    except OSError:
        return ""
    m = _FM_SOURCE_RE.search(head)
    if m:
        return m.group(1).strip()
    # athena-26: a legacy lint rebuild has no frontmatter; its "- **URL:**"
    # line names its source, so a capture of that source is not a stranger.
    # Read as much as is_rebuild does, or a long embedded page hides it.
    from raw_rebuilds import _which as _rebuild_source, HEAD_BYTES
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:HEAD_BYTES]
    except OSError:
        return ""
    return (_rebuild_source(head, path.name) or "").strip()


_MERGED_RE = re.compile(r"^merged_into:", re.M)


def _canon(url: str) -> str:
    try:
        return canonicalize(url).url
    except Exception:  # noqa: BLE001 — an odd recorded URL just doesn't match
        return (url or "").strip()


def _existing_same_source(artifacts: Path, canonical_url: str) -> Path | None:
    """The raw in `artifacts` that records `canonical_url` as its source
    (compared canonically); else None. An unmerged raw is preferred; if
    every one is marked merged_into (kb merge marks all of a merged page's
    raws, e.g. the AARM group), the first merged one, which still beats
    writing a new twin. Ties go to the first name (sorted), deterministically."""
    if not artifacts.is_dir():
        return None
    merged_hit = None
    for f in sorted(artifacts.glob("*.md")):
        rec = _recorded_source(f)
        if not rec or _canon(rec) != canonical_url:
            continue
        try:
            head = f.read_text(encoding="utf-8", errors="replace")[:2048]
        except OSError:
            continue
        fm = head.split("\n---", 1)[0]
        if _MERGED_RE.search(fm):
            merged_hit = merged_hit or f
            continue
        return f
    return merged_hit


def existing_raw_for(vault_root: str | Path, source_type: str, url: str) -> Path | None:
    """The existing raw for this source, if any (used by capture's
    "already exists" checks, so a changed slug scheme can't hide it)."""
    cat_dir = _CATEGORY_DIR.get(source_type)
    if not cat_dir or not url:
        return None
    return _existing_same_source(Path(vault_root) / "raw" / cat_dir / "artifacts", _canon(url))


def _resolve_distinct_source(out: Path, url: str) -> Path:
    """`out` if it is free or already belongs to `url`; else the next free
    `<stem>-N` sibling.

    A raw whose recorded source cannot be read is treated as OWNED, not as
    free real estate — an unreadable neighbour is the case where guessing
    wrong destroys data.
    """
    if not out.exists():
        return out
    incoming = (url or "").strip()
    existing = _recorded_source(out)
    # Canonically: a raw that recorded /pdf/<id>v2 belongs to /abs/<id>.
    # Comparing the raw strings sent a same-source write to <slug>-2 (a twin)
    # whenever the existing raw had recorded a non-canonical URL (2026-11-22).
    if not incoming or existing == incoming or (existing and _canon(existing) == _canon(incoming)):
        return out
    for n in range(2, 100):
        candidate = out.with_name(f"{out.stem}-{n}{out.suffix}")
        if not candidate.exists():
            return candidate
        rec = _recorded_source(candidate)
        if rec and _canon(rec) == _canon(incoming):
            return candidate
    return out


_LEADING_FM_RE = re.compile(r"^\s*---\n.*?\n---\s*\n", re.DOTALL)


def _strip_leading_frontmatter(body: str) -> str:
    """Remove a leading `---\\n...\\n---` block from `body` if present.

    Some content sources (Web Clipper drops, manual pastes from another
    Athena vault) come with their own frontmatter. If we don't strip it
    before writing, the result has DOUBLE frontmatter — Obsidian shows
    the second as a horizontal rule + plaintext keys. That was the lint
    #48 bug class. Strip at the boundary."""
    return _LEADING_FM_RE.sub("", body, count=1)


# ─── Self-test ───────────────────────────────────────────────────────


if __name__ == "__main__":
    import restrict; restrict.guard_module("raw_writer", __file__)  # an untrusted-content vault (restrict.py)
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        # Standard case
        path = write_raw(
            vault_root=td,
            source_type="repo",
            url="https://github.com/anthropics/skills?s=12",
            title="anthropics/skills",
            body="# Repo content\n\nSome README text.",
            extra={"stars": "131080", "language": "Python"},
        )
        assert path.exists()
        assert path.parent.name == "artifacts"
        text = path.read_text()
        assert 'source: "https://github.com/anthropics/skills"' in text, "URL should be canonicalized (no ?s=12)"
        assert 'stars: "131080"' in text
        # Slug should be URL-derived
        assert "github-com-anthropics-skills" in str(path)

        # Body with leaked frontmatter — should be stripped
        path2 = write_raw(
            vault_root=td,
            source_type="webpage",
            url="https://example.com/article",
            title="Some Article",
            body="""---
title: "leaked"
foo: bar
---

# Real content

Body text.""",
        )
        text2 = path2.read_text()
        assert text2.count("---") == 2, f"should have exactly 2 --- delimiters, got: {text2[:200]}"

        # Negative: collision-bait title for category that requires URL
        try:
            write_raw(
                vault_root=td,
                source_type="webpage",
                url=None,
                title="Untitled",
                body="hi",
            )
        except RawWriterError as e:
            assert "URL_DERIVED" in str(e) or "URL" in str(e)
        else:
            raise AssertionError("expected URL requirement to reject")

        # Negative: bad source_type
        try:
            write_raw(
                vault_root=td,
                source_type="bogus",
                url="https://example.com",
                title="Foo",
                body="bar",
            )
        except RawWriterError as e:
            assert "source_type" in str(e)
        else:
            raise AssertionError("expected bad source_type to reject")

        # Book — TITLE_DERIVED, no URL needed
        path3 = write_raw(
            vault_root=td,
            source_type="book",
            url=None,
            title="Introduction to Measure Theory",
            body="Book content here.",
        )
        assert "introduction-to-measure-theory" in str(path3)

    print("All raw_writer self-tests passed.")

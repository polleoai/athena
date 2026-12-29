#!/usr/bin/env python3
"""bulk-llm-regen-summaries.py — LLM-driven structured digest regeneration for the Athena wiki.

Walks wiki/format/* and replaces each page with:
  - A fresh one-paragraph `summary:` in frontmatter (250-400 chars)
  - Structured body digest sections:
      ## Key Findings   — 3-7 concrete bullets
      ## Methods / Architecture   — for papers/repos/technical posts (omitted for opinion/social)
      ## Notable Quotes   — 1-3 verbatim snippets (omitted if none)
      ## Relevance   — why it matters in the KB

The raw body (source text, images) stays in raw/ and is reachable via Local Copy.
The wiki page becomes a synthesis artifact, not a copy.

Driver is `claude -p` (Claude Code CLI, subscription-billed) running Opus 4.7
with --bare and stream-json output.

Usage (from vault root):
  scripts/bulk-llm-regen-summaries.py --dry-run --limit 3
  scripts/bulk-llm-regen-summaries.py --only-paths sample.txt
  scripts/bulk-llm-regen-summaries.py             # full run, all pages

Resumable: completed pages logged to scripts/.bulk-regen-state.json. Re-runs
skip already-completed pages unless --reset-state is passed.

Cost ceiling (--max-usd, default $10, #179): the sweep adds up each call's
total_cost_usd and passes what is left as the call's own --max-budget-usd.
At the cap it stops cleanly: finished pages stay in the state file, the
count left and a resume hint are printed, exit 3. The default is low on
purpose so an unattended run can't drain a wallet; raise it explicitly for a
big sweep. The CLI checks its budget after a turn, so the last call can pass
the cap by up to one call's cost. A call whose cost can't be read also stops
the sweep (an unreadable cost is never counted as 0). Under a subscription
the figure is the CLI's API-equivalent cost, still the right usage guard.

Why CLI not API: user has Claude Code subscription; CLI invocation is
subscription-billed (free at usage tier) instead of per-token.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# `bin/lib/` carries shared helpers (preprocess_content), needed below for
# per-source-type chrome stripping so YouTube comment trees / LinkedIn
# sidebar junk don't bleed into the LLM-generated summary. Without this,
# the synthesis-after-create path bypasses the in-memory clean that
# wiki_page.create_wiki_page applies on direct ingest.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin" / "lib"))
import safe_write  # Security Rule 2: nothing is written outside the vault  # noqa: E402
from wiki_page import preprocess_content  # noqa: E402
from note_safety import defuse, yaml_inner  # noqa: E402  (#248)
from page_text import mark_page_text  # noqa: E402
from _athena_timeout import (  # noqa: E402
    DEFAULT_MAX_USD,
    Budget,
    BudgetExceeded,
    extract_structured_output,
    extract_text_from_stream_json,
    resolve_timeout_seconds,
    run_claude_with_idle_timeout,
)

VAULT = Path(__file__).resolve().parent.parent
WIKI_FORMAT = VAULT / "wiki" / "format"
STATE_FILE = VAULT / "scripts" / ".bulk-regen-state.json"
MAX_BODY_CHARS = 12000  # truncate body sent to LLM (token budget)
MIN_SUMMARY = 100
MAX_SUMMARY = 600

# The current Opus, from Gryphon's registry (#182): no hardcoded id to go
# stale when Gryphon retires one (claude-opus-4-7 was, in 2.13.0).
from _athena_models import claude_model  # noqa: E402
from model_runner import NO_TOOLS  # noqa: E402

MODEL = claude_model("opus")

DIGEST_SYSTEM_PROMPT = """You are writing a structured digest for a page in a personal knowledge base (Obsidian vault). The KB stores technical content: AI papers, security research, blog posts, LinkedIn/X posts, GitHub repos, videos, and conference talks. The user is a practitioner who needs to quickly recall what each page contains and why it matters.

You will receive the page title, source type, and body text. Produce a JSON object with exactly two keys:

"summary": One prose paragraph for the frontmatter summary field. Rules:
  - Front-load the WHAT in the first 5-15 words. State directly what the page is.
  - NEVER start with "This article describes", "This page is about", "An overview of", "A guide to", "This document explains", "The article discusses", or similar filler.
  - Name 2-4 concrete distinguishing details: specific numbers, named techniques, named entities, key claims.
  - If the body is sparse (only a title + URL, or only HTML chrome with no meaningful content), say so honestly: "Sparse capture — only the title and URL are stored; see source for content."
  - NEVER infer or invent author names, organization affiliations, or proper nouns not in the source. If the body doesn't name the author, write "the author" or "the post".
  - Plain prose. No headers, bullets, or line breaks. No markdown other than backticks for code identifiers.
  - Length: target 250-400 characters; HARD CEILING 550 characters.
  - Forbidden marketing words: powerful, cutting-edge, innovative, robust, seamless, comprehensive, leverages, unleashes, revolutionary, game-changing, state-of-the-art, world-class, next-generation.

"body": Structured markdown digest with the following sections (use exactly these headers):

## Key Findings

3 to 7 bullet points. Each bullet is one concrete, specific takeaway the user can recall months later. Include numbers, named methods, named entities, specific claims. Avoid vague generalities like "the author discusses X" or "covers important topics". If the source is sparse or thin, say so in 1-2 bullets.

## Methods / Architecture

INCLUDE ONLY for: technical papers, repos, deep-dive blog posts about systems or algorithms, security research with specific techniques. OMIT for: LinkedIn opinion posts, news articles, videos without technical detail, social media posts, conference agendas, sparse captures.

If included: 2-5 sentences describing the system design, algorithm, or methodology. Be specific — name the components, data structures, or steps.

## Notable Quotes

INCLUDE ONLY if the source contains memorable, quotable text (a sharp insight, a striking claim, a useful definition). OMIT if no strong quotes exist — do NOT invent quotes.

If included: 1-3 blockquotes using > syntax. Copy verbatim from the body text.

## Relevance

1-3 sentences. Why this page matters in the context of AI engineering, security research, knowledge management, or whatever domain it belongs to. What would the user do with this information?

---

SECTION RULES:
- Include all four sections by default.
- Omit "Methods / Architecture" for non-technical content.
- Omit "Notable Quotes" if no strong quotes exist.
- Never fabricate content. If a section would be empty or invented, omit it.
- Use standard markdown. No HTML.

OUTPUT FORMAT: Return ONLY a JSON object on a single line. No preamble, no explanation, no markdown code fences. Example shape:
{"summary": "...", "body": "## Key Findings\\n\\n- ...\\n\\n## Relevance\\n\\n..."}"""

FORBIDDEN_OPENERS = (
    "this article",
    "this page",
    "this document",
    "this repository",
    "this repo",
    "this paper",
    "this video",
    "an overview of",
    "a guide to",
    "the article",
    "the page",
    "the document",
)

FORBIDDEN_WORDS = (
    "cutting-edge",
    "state-of-the-art",
    "world-class",
    "next-generation",
    "game-changing",
    "revolutionary",
)


def parse_frontmatter(text: str) -> tuple[dict, int]:
    """Return (fm_dict, fm_end_offset)."""
    if not text.startswith("---"):
        return {}, 0
    end_match = re.search(r"\n---[\s]*\n", text[3:])
    if not end_match:
        return {}, 0
    fm_block = text[3 : end_match.start() + 3]
    fm: dict = {}
    cur_key: str | None = None
    for line in fm_block.split("\n"):
        if not line.strip():
            continue
        if line.startswith("  - ") and cur_key is not None:
            fm.setdefault(cur_key, []).append(line[4:].strip().strip('"').strip("'"))
            continue
        m = re.match(r"^([\w_-]+)\s*:\s*(.*)$", line)
        if not m:
            continue
        cur_key = m.group(1).strip()
        val = m.group(2).strip()
        if val:
            fm[cur_key] = val.strip('"').strip("'")
        else:
            fm[cur_key] = []
    return fm, end_match.end() + 3


def get_page_body(text: str) -> str:
    """Return body content after frontmatter, truncated to MAX_BODY_CHARS."""
    _, fm_end = parse_frontmatter(text)
    body = text[fm_end:].strip()
    if len(body) > MAX_BODY_CHARS:
        body = body[:MAX_BODY_CHARS] + "\n\n[... truncated for token budget ...]"
    return body


def get_raw_body(wiki_path: Path, fm: dict) -> str:
    """Return the raw source body for a wiki page (better than the wiki body for synthesis).

    Prefers the raw file (raw_path frontmatter key) since that has the full
    untruncated content. Falls back to the wiki body if raw is unavailable.
    """
    raw_abs = safe_write.raw_source(VAULT, fm.get("raw_path", ""))  # only a file in raw/
    if raw_abs:
        raw_abs = Path(raw_abs)
        if raw_abs.is_file():
            try:
                raw_text = raw_abs.read_text(encoding="utf-8", errors="replace")
                # Delegate frontmatter-stripping + per-source-type chrome
                # cleaning (LinkedIn sidebar, YouTube comment trees, social
                # UI artifacts) to the shared helper so this synthesis
                # path applies the SAME cleaners as wiki_page.create_wiki_page.
                # Otherwise the synthesis-after-create flow re-introduces
                # the noise we strip on ingest — witnessed 2026-05-31 with
                # a Jason Lee YouTube wiki whose summary quoted commenters
                # despite the on-ingest comment-strip being in place.
                parsed = preprocess_content(raw_text)
                body = parsed["body"]
                if len(body) > MAX_BODY_CHARS:
                    body = body[:MAX_BODY_CHARS] + "\n\n[... truncated for token budget ...]"
                return body
            except (IOError, OSError):
                pass
    # Fallback: use wiki page body
    text = wiki_path.read_text(encoding="utf-8")
    return get_page_body(text)


def _replace_summary_in_text(text: str, new_summary: str) -> str:
    """Replace summary: field in frontmatter."""
    safe = yaml_inner(new_summary)  # #248: a real serializer, one physical line
    new_text, count = re.subn(
        r'^summary:\s*"[^"\n]*"\s*$',
        lambda _m: f'summary: "{safe}"',
        text, count=1, flags=re.MULTILINE,
    )
    if count == 0:
        new_text, count = re.subn(
            r"^summary:\s*[^\n]*$",
            lambda _m: f'summary: "{safe}"',
            text, count=1, flags=re.MULTILINE,
        )
    if count == 0:
        if text.startswith("---"):
            end_match = re.search(r"\n---[\s]*\n", text[3:])
            if end_match:
                insert_at = end_match.start() + 3
                prefix = "\n" if (insert_at > 0 and text[insert_at - 1] != "\n") else ""
                new_text = (
                    text[:insert_at]
                    + prefix
                    + f'summary: "{safe}"\n'
                    + text[insert_at:]
                )
    return new_text


# Sections the digest owns: what call_claude_for_digest writes, and the older
# templates' digest headings (counted in the vault 12-03), which a regen
# replaces as it always has. Any other ## heading ends the digest.
CURRENT_DIGEST_HEADINGS = frozenset({
    "Key Findings", "Methods / Architecture", "Notable Quotes", "Relevance",
})
# The older templates' digest headings: the digest's only on a page that has
# none of the current ones (an old-format page being regenerated). On a
# current-template page a "## Summary" is the user's (review, 12-04).
OLDER_DIGEST_HEADINGS = frozenset({
    "Key Points", "Capabilities", "Key Capabilities", "Description", "Overview",
    "Abstract", "Summary", "What It Is", "How It Works", "Architecture",
    "Relevance to Athena", "README", "Content", "一句话抓重点",
})
_LOCAL_COPY_LINK = re.compile(r"\|Local Copy\]\]")
_MERGED_FM = re.compile(r"^raw_paths:\s*\n(?:[ \t]+-[^\n]*\n){2,}", re.M)
_FENCE_LINE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _source_line_index(lines):
    """The Source · [[...|Local Copy]] line: the first line, before the page's
    first "## " heading, that links the Local Copy. None if there is none."""
    for i, line in enumerate(lines):
        if line.startswith("## "):
            return None
        if _LOCAL_COPY_LINK.search(line):
            return i
    return None


def skip_reason(text: str):
    """Why update_wiki_digest would leave this page alone, decided before the
    LLM is paid for: "merged", "no-source-line", or None."""
    m = re.match(r"---\n(.*?)\n---[ \t]*\n", text, re.S)
    if m and _MERGED_FM.search(m.group(1) + "\n"):
        return "merged"
    body = text[m.end():] if m else text
    import contents_list as _cl
    if _source_line_index(_cl.without_contents(body).split("\n")) is None:
        return "no-source-line"
    return None


def created_since(paths, since: float) -> list:
    """The pages among `paths` CREATED at or after `since` (epoch seconds).

    auto-ingest re-summarizes what its own `kb add` created. It used to take
    every page MODIFIED in the last 5 minutes, so a lint pass that touched 367
    pages right before it (the 12-03 #53 backfill) had them all re-summarized
    by the LLM, with no undo. A page counts when its frontmatter date_added is
    on or after that day and, where the OS keeps birth times (macOS, BSD),
    the file was born at or after `since`.
    """
    day = datetime.fromtimestamp(since).strftime("%Y-%m-%d")
    out = []
    for pp in paths:
        try:
            st = pp.stat()
        except OSError:
            continue
        born = getattr(st, "st_birthtime", None)
        if born is not None and born < since:
            continue
        # A rewrite through temp + os.replace (any lint fixer) also gets a new
        # birth time, so the page must also have been ADDED on or after that
        # day (review, 12-03): an old page a concurrent lint touched is not new.
        try:
            head = pp.read_text(encoding="utf-8", errors="replace")[:2000]
        except OSError:
            continue
        m = re.search(r"^date_added:\s*\"?(\d{4}-\d{2}-\d{2})", head, re.M)
        if m and m.group(1) >= day:
            out.append(pp)
    return out


def update_wiki_digest(
    wiki_path: Path, new_summary: str, new_body: str, dry_run: bool = False
) -> bool:
    """Replace both the summary frontmatter field and the digest body sections.

    The "body zone" is everything after the Source/Local Copy line and before
    the ## Connections or ## Keywords sections. This zone is replaced wholesale
    with the new structured digest markdown.

    Returns True if the file was (or would be) changed.
    """
    text = wiki_path.read_text(encoding="utf-8")

    # Update summary in frontmatter
    new_text = _replace_summary_in_text(text, new_summary)

    # Find frontmatter end
    if not new_text.startswith("---"):
        return False
    end_match = re.search(r"\n---[\s]*\n", new_text[3:])
    if not end_match:
        return False
    fm_end = end_match.end() + 3

    body_zone = new_text[fm_end:]
    # The page's `## Contents` list (athena-25) belongs to the page, not the
    # digest: lift it out exactly, rewrite the digest, and put the same block
    # back where contents_list places it (below any intro, before the first
    # heading), so a regen never moves, doubles or loses it.
    import contents_list as _cl  # bin/lib is on sys.path above
    _kept = _cl._BLOCK.search(body_zone)
    kept_block = _kept.group(0) if _kept else ""
    if kept_block:
        body_zone = body_zone[:_kept.start()] + body_zone[_kept.end():]
    lines = body_zone.split('\n')

    # A merged page (raw_paths, one section per source) has no single digest:
    # rewriting "the digest" swallowed page two's heading and body (athena-29).
    if _MERGED_FM.search(new_text[:fm_end]):
        return False
    # The Source · Local Copy line build_wiki_page emits. Without it there is no
    # telling where the digest starts, so the page is left alone (it used to
    # keep only the page's first line).
    source_end_idx = _source_line_index(lines)
    if source_end_idx is None:
        return False
    # The digest is the text under the Source line plus the sections the regen
    # writes (and the older template's). It ends at the first heading it does
    # not own: ## Media, ## Slides, a user's section, ## Connections, ## Keywords
    # and everything after them are the page's, and are kept (athena-29 H1).
    def _region_end(track_fences):
        """Index of the first "## " heading the digest does not own. Older
        template headings are the digest's while no current-template heading
        has come before them (review 2, 12-04: a mixed page kept two digests)."""
        seen_current = False
        fence = None
        for i in range(source_end_idx + 1, len(lines)):
            line = lines[i]
            if track_fences:
                f = _FENCE_LINE.match(line)
                # A backtick fence's info string has no backtick: "```ls```" is
                # inline code, not a fence (CommonMark).
                if f and not (f.group(1)[0] == "`" and "`" in line.strip()[len(f.group(1)):]):
                    mark = f.group(1)
                    if fence is None:
                        fence = mark
                    elif mark[0] == fence[0] and len(mark) >= len(fence):
                        fence = None
                    continue
                if fence is not None:
                    continue  # a "## " inside a code block is code, not a section
            if not line.startswith('## '):
                continue
            h = line[3:].strip()
            if h in CURRENT_DIGEST_HEADINGS:
                seen_current = True
                continue
            if h in OLDER_DIGEST_HEADINGS and not seen_current:
                continue
            return i, fence
        return None, fence

    sections_start_idx, open_fence = _region_end(track_fences=True)
    if open_fence is not None:
        # An unclosed fence must never carry the digest to the end of the page
        # (review 2): judge the headings as if there were no fences.
        sections_start_idx, _ = _region_end(track_fences=False)

    prefix_lines = lines[:source_end_idx + 1]
    suffix_lines = lines[sections_start_idx:] if sections_start_idx is not None else []

    new_body_zone = (
        '\n'.join(prefix_lines)
        + '\n\n'
        + defuse(new_body.strip(), VAULT)  # made from the web's text
        + '\n\n'
        + ('\n'.join(suffix_lines) if suffix_lines else '')
    ).rstrip() + '\n'

    if kept_block:
        placed = _cl.replace_contents(new_body_zone, kept_block)
        new_body_zone = placed if placed is not None else new_body_zone
    result = new_text[:fm_end] + new_body_zone

    if result == text:
        return False
    if not dry_run:
        safe_write.write_text(VAULT, wiki_path, result, encoding='utf-8')
    return True


def quality_check_summary(summary: str) -> tuple[bool, str]:
    """Return (ok, reason). reason is empty when ok."""
    if not summary or not summary.strip():
        return False, "empty"
    s = summary.strip()
    low = s.lower()
    if len(s) < MIN_SUMMARY and "sparse capture" not in low:
        return False, f"too-short ({len(s)} chars, no sparse-capture admission)"
    if len(s) > MAX_SUMMARY:
        return False, f"too-long ({len(s)} chars)"
    for opener in FORBIDDEN_OPENERS:
        if low.startswith(opener):
            return False, f"forbidden-opener ({opener!r})"
    for word in FORBIDDEN_WORDS:
        if word in low:
            return False, f"forbidden-word ({word!r})"
    if "\n" in s:
        return False, "contains-newline"
    for ch in s:
        cp = ord(ch)
        if 0x1D400 <= cp <= 0x1D7FF:
            return False, f"unicode-math-bold-leak (char {hex(cp)!r})"
    return True, ""


def quality_check_body(body: str) -> tuple[bool, str]:
    """Validate structured digest body."""
    if not body or not body.strip():
        return False, "body-empty"
    if "## Key Findings" not in body:
        return False, "missing-key-findings"
    # Only the template's own sections: any other "## " heading would end the
    # digest region on the next regen and pile up below it (review, 12-04).
    for h in re.findall(r"^## (.+?)\s*$", body, re.M):
        if h not in CURRENT_DIGEST_HEADINGS:
            return False, f"off-template heading: ## {h}"
    # Key Findings must have at least one bullet
    kf_match = re.search(r'## Key Findings\n+(.*?)(?=\n## |\Z)', body, re.DOTALL)
    if kf_match:
        kf_content = kf_match.group(1).strip()
        if not kf_content or kf_content.startswith('*Pending'):
            return False, "key-findings-empty"
    return True, ""


# The digest's JSON Schema, passed to `claude -p --json-schema` (#181): the
# CLI validates the reply and hands back the object, so no regex parse of
# model text unless it gave none (then the old text parse is the fallback).
DIGEST_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "body": {"type": "string"},
    },
    "required": ["summary", "body"],
    "additionalProperties": False,
}


def _parse_digest_text(out: str) -> dict | None:
    """Pre-#181 parse of the reply text: fences stripped, then the whole
    text or its first {…} as JSON. Only when no structured_output came."""
    out = re.sub(r'^```(?:json)?\s*', '', out, flags=re.MULTILINE)
    out = re.sub(r'\s*```\s*$', '', out, flags=re.MULTILINE)
    out = out.strip()
    try:
        result = json.loads(out)
    except json.JSONDecodeError:
        m = re.search(r'\{.*\}', out, re.DOTALL)
        if not m:
            return None
        try:
            result = json.loads(m.group())
        except json.JSONDecodeError:
            return None
    return result if isinstance(result, dict) else None


def call_claude_for_digest(
    title: str, source_type: str, existing_summary: str, body: str,
    budget: Budget | None = None,
) -> dict:
    """Invoke `claude -p` and return { summary, body } dict.

    Raises RuntimeError on subprocess failure, BudgetExceeded when <budget>
    is spent (checked before the call) or the call hit or can't report its
    cost. Returns empty dict on parse failure (caller decides whether to retry).
    """
    if budget is not None:
        budget.check()
    user_prompt = (
        f"PAGE TITLE: {title}\n"
        f"SOURCE TYPE: {source_type or 'unknown'}\n"
        f"EXISTING SUMMARY (may be low-quality, use for context only):\n{existing_summary or '(none)'}\n\n"
        f"PAGE BODY (source content):\n{mark_page_text(body)}\n\n"
        f"Generate the JSON digest now."
    )
    cmd = [
        "claude",
        "-p",
        *NO_TOOLS,  # the page is captured text
        "--disable-slash-commands",
        "--output-format", "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--model", MODEL,
        "--json-schema", json.dumps(DIGEST_JSON_SCHEMA),
        "--append-system-prompt", DIGEST_SYSTEM_PROMPT,
    ]
    if budget is not None:
        cmd += ["--max-budget-usd", f"{budget.remaining():.6f}"]
    cmd.append(user_prompt)  # the prompt stays the last argument
    idle_s = resolve_timeout_seconds(MODEL, vault=VAULT)
    rc, raw_out, raw_err = run_claude_with_idle_timeout(cmd, idle_s)
    if budget is not None:
        budget.charge(raw_out)  # before the rc check: a budget stop exits 1
    if rc != 0:
        raise RuntimeError(
            f"claude -p exit {rc}: stderr={raw_err.strip()[:500] or '(empty)'}"
        )
    result = extract_structured_output(raw_out)
    if result is None:
        text = extract_text_from_stream_json(raw_out).strip()
        print(f"  [warn] no structured_output from claude; text parse of: {text[:200]!r}",
              file=sys.stderr)
        result = _parse_digest_text(text)
        if result is None:
            return {}

    # Normalize fields
    summary = result.get("summary", "").strip()
    body_md = result.get("body", "").strip()

    # Collapse accidental newlines in summary
    summary = re.sub(r"\s*\n\s*", " ", summary).strip()
    # Strip surrounding quotes from summary if present
    if (summary.startswith('"') and summary.endswith('"')) or \
       (summary.startswith("'") and summary.endswith("'")):
        summary = summary[1:-1].strip()
    # Strip a "Summary:" preface if it slipped through
    summary = re.sub(r"^(Summary|SUMMARY)\s*[:\-]\s*", "", summary)

    return {"summary": summary, "body": body_md}


def load_state() -> dict:
    if STATE_FILE.is_file():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"completed": [], "started": None}
    return {"completed": [], "started": None}


def save_state(state: dict) -> None:
    safe_write.write_text(VAULT, STATE_FILE, json.dumps(state, indent=2), encoding="utf-8")


def main() -> int:
    safe_write.guard_reads(VAULT)
    safe_write.restore_stopped(VAULT)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true",
                   help="Generate digest but don't write files")
    p.add_argument("--limit", type=int, default=0,
                   help="Stop after processing N pages (0 = all)")
    p.add_argument("--only-created-since", type=float, default=0,
                   help="Process only pages created at or after this epoch time (auto-ingest passes its start)")
    p.add_argument("--only-paths", type=Path,
                   help="File with one wiki path per line; process only those")
    p.add_argument("--reset-state", action="store_true",
                   help="Clear state file before run (re-process completed pages)")
    p.add_argument("--show-output", action="store_true",
                   help="Print each generated summary and body to stdout")
    p.add_argument("--max-retries", type=int, default=2,
                   help="Retry on quality-check failure (default: 2)")
    p.add_argument("--only-newer-than-mins", type=int, default=0,
                   help="Only process pages whose mtime is newer than N "
                        "minutes ago (default: 0 = no filter).")
    p.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD,
                   help=f"Stop the sweep once its calls have cost this many USD "
                        f"(default: {DEFAULT_MAX_USD:g}; low on purpose, raise it for a big sweep)")
    args = p.parse_args()
    # These steps send captured text to the claude CLI. Skip where the vault
    # didn't choose it: an untrusted-content vault, a local model, or an
    # unreadable config (#254). auto-ingest calls this after every kb add.
    sys.path.insert(0, str(VAULT / "bin" / "lib"))
    import model_runner
    ok, why = model_runner.claude_cli_allowed(VAULT)
    if not ok:
        print(f"skipped: {why}")
        return 0
    try:
        budget = Budget(args.max_usd)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2

    if not WIKI_FORMAT.is_dir():
        print(f"Vault not found at {WIKI_FORMAT}", file=sys.stderr)
        return 1

    state = {"completed": [], "started": None} if args.reset_state else load_state()
    if state.get("started") is None:
        state["started"] = datetime.now().isoformat(timespec="seconds")
        if not args.dry_run:
            save_state(state)
    completed = set(state.get("completed", []))

    if args.only_paths:
        paths = [Path(line.strip()) for line in args.only_paths.read_text().splitlines() if line.strip()]
        paths = [VAULT / pp if not pp.is_absolute() else pp for pp in paths]
    else:
        paths = sorted(WIKI_FORMAT.rglob("*.md"))
    paths = [pp for pp in paths if pp.name not in ("_Contents.md", "_TEMPLATE.md") and safe_write.is_safe(VAULT, pp)]
    if args.only_created_since > 0:
        paths = created_since(paths, args.only_created_since)
    if args.only_newer_than_mins > 0:
        cutoff = time.time() - (args.only_newer_than_mins * 60)
        paths = [pp for pp in paths if pp.stat().st_mtime >= cutoff]

    stats = {"updated": 0, "skipped_done": 0, "skipped_no_fm": 0,
             "skipped_redirect": 0, "skipped_merged": 0, "skipped_no_source": 0, "failed": 0}
    started = time.time()
    stopped = ""

    for idx, wiki_path in enumerate(paths, start=1):
        if args.limit and stats["updated"] >= args.limit:
            break
        rel = str(wiki_path.relative_to(VAULT))
        if rel in completed:
            stats["skipped_done"] += 1
            continue
        text = wiki_path.read_text(encoding="utf-8")
        fm, _ = parse_frontmatter(text)
        if not fm:
            stats["skipped_no_fm"] += 1
            continue
        if str(fm.get("redirect", "")).lower() == "true":
            stats["skipped_redirect"] += 1
            continue
        why_skip = skip_reason(text)
        if why_skip:  # decided before the LLM call is paid for
            stats["skipped_merged" if why_skip == "merged" else "skipped_no_source"] += 1
            continue

        title = fm.get("title", wiki_path.stem)
        source_type = fm.get("source_type", "")
        existing = fm.get("summary", "") or ""
        body = get_raw_body(wiki_path, fm)
        if not body:
            body = "(empty body)"

        print(f"[{idx}/{len(paths)}] {rel}", flush=True)

        result: dict = {}
        last_reason = ""
        for attempt in range(args.max_retries + 1):
            try:
                result = call_claude_for_digest(title, source_type, existing, body, budget=budget)
            except BudgetExceeded as exc:
                stopped = str(exc)
                break
            except (TimeoutError, RuntimeError) as exc:
                print(f"  call failed (attempt {attempt+1}): {exc}", flush=True)
                result = {}
                last_reason = str(exc)
                continue

            if not result:
                last_reason = "empty-json"
                print(f"  quality-fail (attempt {attempt+1}): empty-json", flush=True)
                continue

            summary_ok, summary_reason = quality_check_summary(result.get("summary", ""))
            body_ok, body_reason = quality_check_body(result.get("body", ""))

            if summary_ok and body_ok:
                break
            last_reason = summary_reason or body_reason
            print(f"  quality-fail (attempt {attempt+1}): {last_reason}", flush=True)
            result = {}

        if stopped:
            left = sum(1 for pp in paths[idx - 1:] if str(pp.relative_to(VAULT)) not in completed)
            break
        if not result:
            stats["failed"] += 1
            print(f"  GIVE UP after {args.max_retries+1} attempts: {last_reason}", flush=True)
            continue

        new_summary = result["summary"]
        new_body = result["body"]

        if args.show_output:
            print(f"  summary -> {new_summary}", flush=True)
            print(f"  body -> {new_body[:200]}{'...' if len(new_body)>200 else ''}", flush=True)
        else:
            print(f"  summary ({len(new_summary)}c): {new_summary[:100]}{'...' if len(new_summary)>100 else ''}",
                  flush=True)
            print(f"  body ({len(new_body)}c): {new_body[:80].replace(chr(10),' ')}...",
                  flush=True)

        changed = update_wiki_digest(wiki_path, new_summary, new_body, dry_run=args.dry_run)
        if changed:
            stats["updated"] += 1
            if not args.dry_run:
                completed.add(rel)
                state["completed"] = sorted(completed)
                save_state(state)

    elapsed = time.time() - started
    print()
    print(f"=== bulk-llm-regen done in {elapsed:.0f}s ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"  spent: ${budget.spent:.4f} of ${budget.cap:.2f}")
    if args.dry_run:
        print("(dry-run — no files written, state not updated)")
    if stopped:
        print(f"STOPPED at the cost cap: {stopped}. {left} page(s) left.")
        print("Resume: re-run the same command with a higher --max-usd; finished pages "
              f"are kept in {STATE_FILE} and skipped.")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""restrict: an untrusted-content vault fetches nothing on its own.

#254's `profile: "untrusted-content"` (model_runner) keeps the claude CLI, chat,
MCP and vision away from captured text. This is the network side. In that
profile, or when .athena/config.json can't be read (a broken config could be
hiding the profile, so it fails closed), kb:
  * refuses the commands that fetch or post (REFUSED below), capture included;
  * runs every other command under a socket guard: only loopback (a local
    model, a local gate) and Unix sockets connect, and no other name resolves.
    It is a guard below every call site, so a fetch nobody listed still fails.

The guard covers this Python process. Child fetchers (curl, gh, node,
Playwright, Marp) are kept out by refusing the commands that start them, and any
child a command still starts inherits a fenced environment (CHILD_ENV): a
marker (ENV_MARK) code checks before it downloads, dead loopback proxies for
HTTP clients that honour them (loopback itself exempt), pip with no index, git
limited to local repositories and model hubs offline. The environment is a
fence for well-behaved clients, not a sandbox: a child that ignores proxy
variables (Chromium on macOS uses the system proxy) is kept out by refusal.
Loopback is exempt, so a local forward proxy or tunnel is not covered.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import sys
from pathlib import Path
from typing import Optional

import profile_pin

UNTRUSTED_CONTENT = "untrusted-content"  # the value model_runner.UNTRUSTED_CONTENT checks

# Commands that capture, fetch or post. Everything else runs under the guard.
REFUSED = frozenset({
    "add", "batch", "capture-deep", "backfill-assets", "backfill-figures", "backfill-fulltext",
    "retry-assets", "report-bug", "request-feature", "feature", "install", "recapture",
})

# Reviewed: these run in the profile under the guard. Every kb command is in exactly
# one of the two sets (tests/test_restrict.py), so a new one is a decision, not a
# default. Notes on the ones with a network edge:
#   doctor: only `doctor --fix` installs (pip); that is refused below (_refused_args).
#   export: its pdf/pptx path runs Marp (Node + Chromium, which ignore proxy variables);
#           export_tier2.render_slides_marp refuses it when network_restricted().
#   lint, query, reflect, insight, refresh-wiki: loopback only (Obsidian REST, a local
#           model); favicon and model downloads fail on the fence.
ALLOWED = frozenset({
    "stats", "list", "rules", "journal", "search", "query", "trash", "audit", "index", "doctor", "lint",
    "remove", "delete", "undo", "create", "move", "ungroup", "merge", "rename", "refresh-wiki", "bases",
    "canvas", "attach", "detach", "purge", "reflect", "insight", "topics", "entities", "see-also", "analyze",
    "migrate-raws", "schema-check", "config", "export", "add-content", "merge-raw", "help", "--help", "-h",
})

# bin/ entries run directly (not through kb) that fetch: they refuse like REFUSED.
REFUSED_ENTRIES = frozenset({
    "ingest-file", "kb-backfill-favicons", "kb-promote-drive-pdfs",
    # bin/lib modules run as scripts (by capture, by the plugin, or by hand)
    "ingest_url", "asset_download", "process_clip", "fetch_tweet", "fetch_github_readme",
    "arcus_html", "arcus_video", "capture",
})


def _refused_args(cmd: str, argv) -> bool:
    return cmd == "doctor" and "--fix" in argv


def restricted(vault_root) -> Optional[str]:
    """Why this vault is restricted, or None. Never raises. A launcher's pin (profile_pin)
    wins: a missing or edited config.json can't lift it (#260)."""
    pinned, problem = profile_pin.pin()
    if pinned:
        return problem or f"this vault's profile is {UNTRUSTED_CONTENT} (pinned by its launcher)"
    f = Path(vault_root) / ".athena" / "config.json"
    try:
        text = f.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        return f"can't read {f} ({e.strerror or e}), so its profile is unknown"
    except ValueError:  # UnicodeDecodeError
        return f"{f} is not UTF-8, so its profile is unknown"
    try:
        cfg = json.loads(text)
    except (ValueError, RecursionError):
        return f"{f} is not valid JSON, so its profile is unknown"
    if not isinstance(cfg, dict):
        return f"{f} is not a JSON object, so its profile is unknown"
    profile = cfg.get("profile")
    if profile is None:
        return None
    if profile == UNTRUSTED_CONTENT:
        return f"this vault's profile is {UNTRUSTED_CONTENT}"
    return f"unknown profile {str(profile)[:40]!r} in {f}"


def refusal(cmd: str, why: str) -> str:
    return (f"kb {cmd}: refused: {why}. Commands that fetch or post don't run in an untrusted-content "
            f"vault (add pages to it from outside, or from files you saved).")


ENV_MARK = "ATHENA_NETWORK_RESTRICTED"
_DEAD = "http://127.0.0.1:9"  # the discard port: nothing listens, so a proxied fetch fails at once
CHILD_ENV = {
    **{k: _DEAD for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")},
    **{k: "127.0.0.1,localhost,::1" for k in ("NO_PROXY", "no_proxy")},
    **{k: _DEAD for k in ("FTP_PROXY", "ftp_proxy")},
    "PIP_NO_INDEX": "1",
    "PIP_CONFIG_FILE": os.devnull,  # a pip.conf proxy= or find-links would beat the variables above
    # Node ignores proxy variables unless told; git over ssh:// or git:// ignores them
    # always, so only local repositories are allowed; model hubs stay offline.
    "NODE_USE_ENV_PROXY": "1",
    "GIT_ALLOW_PROTOCOL": "file",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
}


def network_restricted() -> bool:
    """True inside a restricted kb process or any child it started."""
    return bool(os.environ.get(ENV_MARK))


class RestrictedNetwork(PermissionError):
    """A connection or lookup the untrusted-content guard refused."""


def _loopback_host(host) -> bool:
    if host is None:
        return True  # getaddrinfo(None, port): the local wildcard/loopback
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    h = str(host).strip().rstrip(".").lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


_installed = False


def install_network_guard(why: str) -> None:
    """Refuse every non-loopback connect and lookup in this process. Idempotent."""
    global _installed
    if _installed:
        return
    _installed = True
    real_getaddrinfo = socket.getaddrinfo
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_sendto, real_bind = socket.socket.sendto, socket.socket.bind
    real_sendmsg = getattr(socket.socket, "sendmsg", None)  # Unix only: Windows has none

    def _refuse(what):
        raise RestrictedNetwork(f"network refused ({why}): {what}")

    def getaddrinfo(host, *a, **k):
        if not _loopback_host(host):
            _refuse(f"lookup of {host!r}")
        return real_getaddrinfo(host, *a, **k)

    def _check(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            host = address[0] if isinstance(address, tuple) and address else address
            if not _loopback_host(host):
                _refuse(f"connect to {host}")

    def connect(self, address):
        _check(self, address)
        return real_connect(self, address)

    def connect_ex(self, address):
        _check(self, address)
        return real_connect_ex(self, address)

    def sendto(self, data, *rest):
        if rest:
            _check(self, rest[-1])  # sendto(data, address) / sendto(data, flags, address)
        return real_sendto(self, data, *rest)

    def sendmsg(self, buffers, *rest):
        if len(rest) >= 3:
            _check(self, rest[2])  # sendmsg(buffers, ancdata, flags, address)
        return real_sendmsg(self, buffers, *rest)

    def bind(self, address):
        # Binding to a wildcard or local address is inbound, not egress; binding to a
        # name makes the C library resolve it.
        if self.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple) and address:
            host = address[0]
            if host not in ("", None) and not _loopback_host(host):
                try:
                    ipaddress.ip_address(str(host).split("%", 1)[0])
                except ValueError:
                    _refuse(f"bind to name {host!r}")
        return real_bind(self, address)

    def _resolver(real, what):
        def wrapped(host, *a, **k):
            target = host[0] if isinstance(host, tuple) and host else host
            if not _loopback_host(target):
                _refuse(f"{what} of {target!r}")
            return real(host, *a, **k)
        return wrapped

    socket.getaddrinfo = getaddrinfo
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.socket.sendto = sendto
    if real_sendmsg is not None:
        socket.socket.sendmsg = sendmsg
    socket.socket.bind = bind
    for name in ("gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"):
        setattr(socket, name, _resolver(getattr(socket, name), name))
    os.environ.update(CHILD_ENV)
    os.environ[ENV_MARK] = why[:200]


def enter(cmd: str, vault_root, argv=()) -> Optional[int]:
    """Called by kb before a command runs. Returns an exit code to stop with, or
    None to go on (with the guard installed when the vault is restricted)."""
    why = restricted(vault_root)
    if why is None:
        return None
    if cmd in REFUSED or _refused_args(cmd, argv):
        shown = f"{cmd} --fix" if _refused_args(cmd, argv) else cmd
        print(refusal(shown, why), file=sys.stderr)
        return 2
    install_network_guard(why)
    return None


def guard_entry(entry: str, *roots) -> None:
    """For a bin/ entry run directly (not through kb). Call it before importing
    anything that fetches. Checks every root the entry could act on (its own, and
    ATHENA_VAULT_ROOT / KB_ROOT when set): a fetching entry exits 2 when any is
    restricted; any other entry goes on under the guard."""
    cands = [r for r in (*roots, os.environ.get("ATHENA_VAULT_ROOT"), os.environ.get("KB_ROOT")) if r]
    import safe_write
    for r in cands:
        if any(os.path.isdir(os.path.join(r, d)) for d in ("wiki", ".athena")):  # a vault, not just a folder it was run from
            safe_write.guard_reads(r)
            safe_write.restore_stopped(r)
    why = next((w for w in (restricted(r) for r in cands) if w), None)
    if why is None:
        return
    if entry in REFUSED_ENTRIES:
        print(f"{entry}: refused: {why}. It fetches, and nothing fetches in an untrusted-content vault.",
              file=sys.stderr)
        sys.exit(2)
    install_network_guard(why)


def _module_roots(file: str, argv) -> list:
    """Every vault a bin/lib module run as a script could act on: its code root by the
    path it was run from and by its real place (capture resolves __file__), the
    working directory and the nearest ancestor holding CLAUDE.md (a packaged build
    walks up from there), and each argument naming a directory (a first-argument
    vault, --vault <path>, --vault=<path>)."""
    up3 = lambda f: os.path.dirname(os.path.dirname(os.path.dirname(f)))
    roots = [up3(os.path.abspath(file)), up3(os.path.realpath(file))]
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = None
    if cwd:
        roots.append(cwd)
        d = cwd
        while True:
            if os.path.isfile(os.path.join(d, "CLAUDE.md")):
                roots.append(d)
                break
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
    for a in argv:
        for v in (a, a.split("=", 1)[1] if a.startswith("-") and "=" in a else None):
            if v and os.path.isdir(v):
                roots.append(v)
    return list(dict.fromkeys(roots))


def guard_module(name: str, file: str) -> None:
    """For a bin/lib module run as a script: the first line of its __main__ block.
    Checks every root _module_roots finds, and ATHENA_VAULT_ROOT / KB_ROOT (guard_entry)."""
    guard_entry(name, *_module_roots(file, sys.argv[1:]))

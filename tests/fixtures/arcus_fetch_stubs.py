"""Loopback stand-ins and offline seams for the arcus fetch-settings tests.

Shared by tests/test_arcus_upstream_proxy_36.py, test_arcus_robots_rate_37.py,
test_arcus_user_agent_38.py and test_arcus_text_only_39.py. Everything here
listens on 127.0.0.1 only:

  * Origin: a ThreadingHTTPServer that serves a dict of pages and records
    every request (path, headers, client port, time);
  * ProxyStub: an HTTP CONNECT forward proxy, the shape of an egress gate.
    It records each CONNECT and its Proxy-Authorization, then tunnels to the
    Origin only (any other target is answered 403 and recorded), or refuses
    everything with 403 in "refuse" mode;
  * dead_proxy_url(): a port nothing listens on;
  * Offline: the bound. Any socket connect or name lookup that is not
    loopback is recorded and fails; tests assert the record is empty;
  * athena_policy(): Athena's own URL policy (bin/lib/url_safety), opened
    for the loopback test server and the hosts a test names; every other
    name stays refused;
  * no_browser(): a seam on arcus's browser launch, plus a process check
    that no Chromium child was started.

Nothing here installs or downloads anything.
"""
from __future__ import annotations

import contextlib
import http.server
import importlib.util
import inspect
import ipaddress
import os
import select
import socket
import subprocess
import threading
import time
from unittest import mock
from urllib.parse import urlsplit

HAVE_ARCUS = importlib.util.find_spec("arcus") is not None
LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}
FETCH_PAGE = "arcus.provider_runtime.providers.html._athena_fetch_page"


# ── what the arcus under test offers ────────────────────────────────────────

def has_upstream_proxy() -> bool:
    from arcus.provider_runtime import using_url_guard
    return "upstream_proxy" in inspect.signature(using_url_guard).parameters


def has_fetch_policy() -> bool:
    import arcus.provider_runtime as pr
    return all(hasattr(pr, n) for n in ("set_fetch_policy", "using_fetch_policy", "honest_user_agent"))


def has_text_only() -> bool:
    if not has_fetch_policy():
        return False
    from arcus.provider_runtime import set_fetch_policy
    return "text_only" in inspect.signature(set_fetch_policy).parameters


def fetch_rules():
    from arcus.provider_runtime import fetch_rules as fr  # arcus with #37/#39
    return fr


# ── the origin ──────────────────────────────────────────────────────────────

class Origin:
    """Serves ``pages`` ({path: (status, content_type, body[, headers])}) and
    records every request it gets."""

    def __init__(self, pages: dict):
        self.pages = pages
        self.hits: list[dict] = []
        origin = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                origin.hits.append({"path": self.path, "headers": dict(self.headers.items()),
                                    "port": self.client_address[1], "t": time.monotonic()})
                spec = origin.pages.get(urlsplit(self.path).path)
                if spec is None:
                    spec = (404, "text/plain", "not here")
                status, ctype, body = spec[:3]
                extra = spec[3] if len(spec) > 3 else {}
                data = body if isinstance(body, bytes) else body.encode()
                self.send_response(status)
                if ctype:
                    self.send_header("Content-Type", ctype)
                for k, v in extra.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def paths(self) -> list[str]:
        return [h["path"] for h in self.hits]

    def get(self, path: str) -> list[dict]:
        return [h for h in self.hits if urlsplit(h["path"]).path == path]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


# ── the upstream proxy (egress gate) stand-in ───────────────────────────────

def _pipe(a: socket.socket, b: socket.socket) -> None:
    socks = [a, b]
    try:
        while True:
            r, _w, _x = select.select(socks, [], [], 30)
            if not r:
                return
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except OSError:
        return
    finally:
        for s in socks:
            with contextlib.suppress(OSError):
                s.close()


class ProxyStub:
    """A loopback HTTP CONNECT proxy. ``mode`` "tunnel" tunnels to the origin
    (and only to it); "refuse" answers every CONNECT with 403."""

    def __init__(self, origin_port: int, mode: str = "tunnel"):
        self.origin_port = origin_port
        self.mode = mode
        self.connects: list[dict] = []   # {"line", "auth"}
        self.unexpected: list[str] = []  # anything but CONNECT to the origin
        self.out_ports: set[int] = set()  # local ports of tunnels to the origin
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self._closed = False
        threading.Thread(target=self._serve, daemon=True).start()

    def url(self, user: str, token: str) -> str:
        return f"http://{user}:{token}@127.0.0.1:{self.port}"

    def _serve(self):
        while not self._closed:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket):
        try:
            conn.settimeout(30)
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    conn.close()
                    return
                buf += chunk
            head = buf.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
            line, auth = head[0], None
            for h in head[1:]:
                k, _, v = h.partition(":")
                if k.strip().lower() == "proxy-authorization":
                    auth = v.strip()
            self.connects.append({"line": line, "auth": auth})
            parts = line.split(" ")
            ok = (len(parts) == 3 and parts[0] == "CONNECT"
                  and parts[1] == f"127.0.0.1:{self.origin_port}")
            if self.mode == "refuse":
                conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                conn.close()
                return
            if not ok:
                self.unexpected.append(line)
                conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                conn.close()
                return
            up = socket.create_connection(("127.0.0.1", self.origin_port), timeout=10)
            self.out_ports.add(up.getsockname()[1])
            up.settimeout(None)
            conn.settimeout(None)
            conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            _pipe(conn, up)
        except OSError:
            with contextlib.suppress(OSError):
                conn.close()

    def close(self):
        self._closed = True
        with contextlib.suppress(OSError):
            self.sock.close()


def dead_proxy_url(user: str, token: str) -> str:
    """An http:// proxy URL on a loopback port nothing listens on."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://{user}:{token}@127.0.0.1:{port}"


# ── the bound: nothing leaves the machine ───────────────────────────────────

def _is_loopback(host) -> bool:
    host = str(host).strip("[]").split("%", 1)[0]
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Offline:
    """Fails (and records) every non-loopback socket connect or name lookup
    made in this process while active. The browser is another process; arcus
    sends all its traffic through its in-process guard proxy, whose connects
    and lookups land here too."""

    def __init__(self):
        self.violations: list[str] = []
        self._stack = contextlib.ExitStack()

    def __enter__(self):
        real_connect = socket.socket.connect
        real_connect_ex = socket.socket.connect_ex
        real_gai = socket.getaddrinfo
        off = self

        def check(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6) and not _is_loopback(address[0]):
                off.violations.append(f"connect {address!r}")
                raise OSError(f"offline test: no connection to {address!r}")

        def connect(sock, address):
            check(sock, address)
            return real_connect(sock, address)

        def connect_ex(sock, address):
            check(sock, address)
            return real_connect_ex(sock, address)

        def getaddrinfo(host, *a, **k):
            if host is not None and not _is_loopback(host if isinstance(host, str) else host.decode()):
                off.violations.append(f"lookup {host!r}")
                raise socket.gaierror(socket.EAI_NONAME, f"offline test: no lookup of {host!r}")
            return real_gai(host, *a, **k)

        self._stack.enter_context(mock.patch.object(socket.socket, "connect", connect))
        self._stack.enter_context(mock.patch.object(socket.socket, "connect_ex", connect_ex))
        self._stack.enter_context(mock.patch.object(socket, "getaddrinfo", getaddrinfo))
        return self

    def __exit__(self, *exc):
        self._stack.close()
        return False


# ── Athena's policy, opened for the test hosts only ─────────────────────────

def athena_policy(stack: contextlib.ExitStack, allow=("127.0.0.1",)) -> None:
    """Athena's own URL policy (url_safety), with the loopback server and the
    named hosts allowed; every other name is refused ("not a test host"), so
    Athena's www. retry and any stray hop stop at Athena's own check. Name
    lookups for the named hosts are answered "no such name" by Athena's own
    resolver (a lookup failure is not a refusal there), so none is made."""
    import url_safety  # bin/lib on sys.path
    real = url_safety.internal_url_reason
    allowed = set(allow)

    def reason(u):
        host = (urlsplit(u).hostname or "").lower()
        if host in allowed:
            return "" if host == "127.0.0.1" else real(u)
        return real(u) or "not a test host"

    stack.enter_context(mock.patch.object(url_safety, "internal_url_reason", reason))
    stack.enter_context(mock.patch.object(url_safety, "_address_is_internal", lambda ip: False))
    real_resolve = url_safety.resolve_public

    def resolve(host, port):
        if _is_loopback(host):
            return real_resolve(host, port)
        import urllib.error
        raise urllib.error.URLError(f"offline test: {host} is not looked up")

    stack.enter_context(mock.patch.object(url_safety, "resolve_public", resolve))
    # No proxy from the environment or system settings in Athena's own opener
    # (arcus ignores them under a guard): the run doesn't depend on the machine.
    import urllib.request
    stack.enter_context(mock.patch.object(urllib.request, "getproxies", lambda: {}))


# ── the browser: never started where a test says so ─────────────────────────

def _descendants() -> set[tuple[int, str]]:
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,comm="], capture_output=True, text=True,
                         timeout=20).stdout
    kids: dict[int, list[tuple[int, str]]] = {}
    for ln in out.splitlines():
        f = ln.split(None, 2)
        if len(f) == 3 and f[0].isdigit() and f[1].isdigit():
            kids.setdefault(int(f[1]), []).append((int(f[0]), f[2]))
    seen, todo = set(), [os.getpid()]
    while todo:
        for pid, comm in kids.get(todo.pop(), []):
            if (pid, comm) not in seen:
                seen.add((pid, comm))
                todo.append(pid)
    return seen


def chromium_children() -> list[str]:
    return [c for _p, c in _descendants() if "chrom" in c.lower() or "headless_shell" in c.lower()]


@contextlib.contextmanager
def no_browser(test):
    """Fails the test if arcus launches Playwright or a browser while active,
    and checks the process tree afterwards."""
    launches: list[str] = []

    def refuse(*a, **k):
        launches.append(repr(a)[:200])
        raise AssertionError("arcus started a browser")

    with mock.patch(FETCH_PAGE + "._launch_browser", refuse), \
            mock.patch("playwright.sync_api.sync_playwright", refuse):
        yield launches
    test.assertEqual(launches, [], "arcus tried to launch a browser")
    test.assertEqual(chromium_children(), [], "a Chromium process was started")


@contextlib.contextmanager
def spy_fetch_page(errors: list):
    """Records what arcus's fetch_page raised (the Factory turns it into an
    exit code; this keeps the exception class)."""
    import importlib
    mod = importlib.import_module(FETCH_PAGE)
    real = mod.fetch_page

    def spy(*a, **k):
        try:
            return real(*a, **k)
        except BaseException as e:
            errors.append(e)
            raise

    with mock.patch.object(mod, "fetch_page", spy):
        yield

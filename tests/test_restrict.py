"""An untrusted-content vault fetches nothing on its own (restrict switches, beyond #254).

#254's `profile: "untrusted-content"` keeps the claude CLI, chat, MCP and vision
away from captured text. This adds the network side:
in that profile (or when the vault's config can't be read, so a profile could be
hidden) kb
  * refuses the commands that fetch or post: capture (`add`, `batch`,
    `capture-deep`, the backfills, `retry-assets`), the issue filers
    (`report-bug`, `request-feature`) and `install`;
  * runs every other command with a socket guard: only loopback (a local model,
    a local gate) and Unix sockets connect, and no non-loopback name resolves.

Run from the repo root:
    python3 -m pytest tests/test_restrict.py -v
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# prebook-scans: bin/lib/
# (it reads these dirs whole; scripts/lib/prebook.sh runs it when a path under them changes)
ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "bin" / "kb"
LIB = ROOT / "bin" / "lib"
TEST_NET = "192.0.2.1"  # RFC 5737: never routed; a real attempt times out, the guard refuses at once


def _vault(config=None, raw_config=None) -> Path:
    v = Path(tempfile.mkdtemp(prefix="athena-restrict-")).resolve()
    for d in (".athena", "wiki/topics", "raw/webpages/artifacts", "inbox"):
        (v / d).mkdir(parents=True)
    (v / "CLAUDE.md").write_text("# a vault\n")
    (v / "inbox" / "url-new.txt").write_text("https://example.com/a\n")
    if config is not None:
        (v / ".athena" / "config.json").write_text(json.dumps(config))
    if raw_config is not None:
        (v / ".athena" / "config.json").write_text(raw_config)
    return v


UNTRUSTED = {"profile": "untrusted-content"}


def _stubs() -> tuple:
    """A PATH dir whose curl, gh, node, npx, git and pip only record that they ran."""
    d = Path(tempfile.mkdtemp(prefix="athena-restrict-bin-"))
    log = d / "calls.log"
    for name in ("curl", "gh", "node", "npx", "pip", "pip3", "wget"):
        (d / name).write_text(f"#!/bin/sh\necho {name} \"$@\" >> {log}\nexit 1\n")
        (d / name).chmod(0o755)
    return d, log


# The test's own fence, independent of the code under test (restrict.py): every Python
# child (kb, kb-capture, pip) loads this sitecustomize and can't open a non-loopback
# socket or resolve a name. Each refusal is appended to FENCE_LOG, so a broken run is
# seen, not just stopped.
_FENCE = """
import os, socket
_log = os.environ.get("ATHENA_TEST_FENCE_LOG")
def _ok(h):
    h = str(h or "").strip("[]").lower()
    return h in ("", "localhost", "::1") or h.startswith("127.")
def _deny(what):
    if _log:
        with open(_log, "a") as f:
            f.write(what + "\\n")
    raise OSError("test fence: " + what)
_gai = socket.getaddrinfo
def getaddrinfo(host, *a, **k):
    if not _ok(host if not isinstance(host, bytes) else host.decode()):
        _deny("lookup %r" % (host,))
    return _gai(host, *a, **k)
socket.getaddrinfo = getaddrinfo
_c = socket.socket.connect
def connect(self, addr):
    if self.family in (socket.AF_INET, socket.AF_INET6) and not _ok(addr[0]):
        _deny("connect %r" % (addr[0],))
    return _c(self, addr)
socket.socket.connect = connect
def _addr_ok(sock, addr):
    return sock.family not in (socket.AF_INET, socket.AF_INET6) or not isinstance(addr, tuple) or _ok(addr[0])
_st = socket.socket.sendto
def sendto(self, data, *rest):
    if rest and not _addr_ok(self, rest[-1]):
        _deny("sendto %r" % (rest[-1],))
    return _st(self, data, *rest)
socket.socket.sendto = sendto
if hasattr(socket.socket, "sendmsg"):
    _sm = socket.socket.sendmsg
    def sendmsg(self, b, *rest):
        if len(rest) >= 3 and not _addr_ok(self, rest[2]):
            _deny("sendmsg %r" % (rest[2],))
        return _sm(self, b, *rest)
    socket.socket.sendmsg = sendmsg
_b = socket.socket.bind
def bind(self, addr):
    if self.family in (socket.AF_INET, socket.AF_INET6) and isinstance(addr, tuple) and addr[0] not in ("", "0.0.0.0", "::") and not _ok(addr[0]):
        try:
            import ipaddress; ipaddress.ip_address(addr[0])
        except ValueError:
            _deny("bind %r" % (addr[0],))
    return _b(self, addr)
socket.socket.bind = bind
def _res(real, name):
    def w(host, *a, **k):
        t = host[0] if isinstance(host, tuple) else host
        if not _ok(t):
            _deny("%s %r" % (name, t))
        return real(host, *a, **k)
    return w
for _n in ("gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"):
    setattr(socket, _n, _res(getattr(socket, _n), _n))
"""


def _fence_dir() -> tuple:
    d = Path(tempfile.mkdtemp(prefix="athena-restrict-fence-"))
    (d / "sitecustomize.py").write_text(_FENCE)
    return d, d / "fence.log"


def _fenced_env(v: Path, stub: Path) -> dict:
    """The child's environment, bounded on its own: if the code under test is broken (a
    red run, a mutation), it still can't reach the network or install anything. HTTP
    clients (urllib, requests, curl, arcus) go to a dead loopback proxy, pip has no index
    and a throwaway user base, and fetchers on PATH are stubs that only record."""
    env = {k: val for k, val in os.environ.items()
           if k not in ("KB_ROOT",) and not k.lower().endswith("_proxy")}
    dead = "http://127.0.0.1:9"
    env.update(ATHENA_VAULT_ROOT=str(v), PATH=f"{stub}:{env.get('PATH', '')}", ATHENA_SKIP_SYNTH="1",
               HTTP_PROXY=dead, HTTPS_PROXY=dead, ALL_PROXY=dead, http_proxy=dead, https_proxy=dead,
               all_proxy=dead, NO_PROXY="", no_proxy="", PIP_NO_INDEX="1", PIP_INDEX_URL=dead,
               PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_CONFIG_FILE=os.devnull, PYTHONUSERBASE=tempfile.mkdtemp(prefix="athena-restrict-ub-"))
    fence, fence_log = _fence_dir()
    env.update(PYTHONPATH=str(fence), ATHENA_TEST_FENCE_LOG=str(fence_log))
    return env


def _kb(v: Path, *args, timeout=120):
    stub, log = _stubs()
    env = _fenced_env(v, stub)
    r = subprocess.run([sys.executable, str(KB), *args], capture_output=True, text=True, env=env,
                       cwd=str(v), timeout=timeout)
    fence = Path(env["ATHENA_TEST_FENCE_LOG"])
    calls = (log.read_text() if log.exists() else "") + (fence.read_text() if fence.exists() else "")
    return r, calls  # fetchers that ran, and network attempts the fence stopped


def _tree(v: Path) -> dict:
    return {str(p.relative_to(v)): p.read_bytes() for p in sorted(v.rglob("*")) if p.is_file()}


def _py_env(env: dict, code: str, timeout=30):
    return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(LIB)!r})\n" + code],
                          capture_output=True, text=True, timeout=timeout, env=env)


def _py(code: str, timeout=30):
    return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(LIB)!r})\n" + code],
                          capture_output=True, text=True, timeout=timeout)


class Restricted(unittest.TestCase):
    def _why(self, v):
        r = _py(f"import restrict; print(repr(restrict.restricted({str(v)!r})))")
        self.assertEqual(r.returncode, 0, r.stderr)
        return ast.literal_eval(r.stdout.strip())

    def test_a_vault_without_a_config_or_profile_is_not_restricted(self):
        self.assertIsNone(self._why(_vault()))
        self.assertIsNone(self._why(_vault({"llm": {"backend": "claude-cli"}})))

    def test_the_untrusted_content_profile_is_restricted(self):
        self.assertIn("untrusted-content", self._why(_vault(UNTRUSTED)))

    def test_an_unreadable_config_is_restricted_because_it_could_hide_a_profile(self):
        for raw in ("{not json", "[]", '"profile"'):
            with self.subTest(raw=raw):
                self.assertIn("config.json", self._why(_vault(raw_config=raw)))

    def test_an_unknown_profile_is_restricted(self):
        self.assertIn("unknown profile", self._why(_vault({"profile": "something-else"})))


class Commands(unittest.TestCase):
    REFUSED = (["add", "https://example.com/x"], ["add"], ["batch"], ["capture-deep", "https://example.com/x"],
               ["backfill-assets"], ["backfill-figures"], ["backfill-fulltext"], ["retry-assets"],
               ["report-bug", "x"], ["request-feature", "x"], ["feature", "x"], ["install"])

    def test_fetching_and_posting_commands_are_refused_before_anything_runs(self):
        for cmd in self.REFUSED:
            with self.subTest(cmd=cmd):
                v = _vault(UNTRUSTED)
                before = _tree(v)
                r, calls = _kb(v, *cmd)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("untrusted-content", r.stderr)
                self.assertIn(f"kb {cmd[0]}", r.stderr)
                self.assertEqual(calls, "", "no fetcher ran")
                self.assertEqual(_tree(v), before, "nothing in the vault changed")

    def test_kb_capture_run_directly_refuses_too(self):
        # kb add and kb batch start bin/kb-capture; process_clip starts `kb capture-deep`.
        # The capture entry itself refuses as well, so no caller can reach it ungated.
        v = _vault(UNTRUSTED)
        before = _tree(v)
        stub, log = _stubs()
        env = _fenced_env(v, stub)
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "kb-capture"), "https://example.com/x"],
                           capture_output=True, text=True, env=env, cwd=str(v), timeout=120)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("untrusted-content", r.stderr)
        self.assertFalse(log.exists(), "no fetcher ran")
        self.assertFalse(Path(env["ATHENA_TEST_FENCE_LOG"]).exists(), "no network attempt")
        self.assertEqual(_tree(v), before)

    def test_an_unreadable_config_refuses_them_too(self):
        v = _vault(raw_config="{oops")
        r, calls = _kb(v, "add", "https://example.com/x")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("config.json", r.stderr)
        self.assertEqual(calls, "")

    def test_without_the_profile_the_commands_reach_their_handlers(self):
        v = _vault()
        r, _ = _kb(v, "capture-deep")  # no URL: its own usage text, so the handler ran
        self.assertIn("Usage: kb capture-deep", r.stderr)

    def test_reading_commands_still_run_in_the_profile(self):
        v = _vault(UNTRUSTED)
        r, calls = _kb(v, "stats")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(calls, "")


class Guard(unittest.TestCase):
    def test_the_guard_refuses_a_non_loopback_connect_at_once(self):
        r = _py("import restrict, socket, time\nrestrict.install_network_guard('test')\nt = time.time()\n"
                f"try:\n    socket.create_connection(({TEST_NET!r}, 80), timeout=5)\n    print('CONNECTED')\n"
                "except restrict.RestrictedNetwork as e:\n    print('REFUSED', round(time.time() - t, 1), e)\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("REFUSED 0.0"), r.stdout)
        self.assertIn(TEST_NET, r.stdout)

    def test_the_guard_refuses_a_raw_connect_that_skips_the_lookup(self):
        # socket.connect((ip, port)) never calls getaddrinfo: the connect check is its own.
        r = _py("import restrict, socket\nrestrict.install_network_guard('test')\n"
                "for fam, addr in ((socket.AF_INET, (%r, 80)), (socket.AF_INET6, ('2001:db8::1', 80))):\n"
                "    s = socket.socket(fam); s.settimeout(3)\n"
                "    for how in (s.connect, s.connect_ex):\n"
                "        try:\n            how(addr)\n            print('CONNECTED')\n"
                "        except restrict.RestrictedNetwork:\n            print('REFUSED')\n" % TEST_NET)
        self.assertEqual(r.stdout.split(), ["REFUSED"] * 4, r.stdout + r.stderr)

    def test_the_guard_refuses_resolving_a_non_loopback_name(self):
        r = _py("import restrict, socket\nrestrict.install_network_guard('test')\n"
                "for h in ('example.com', 'localhost.example.com'):\n"
                "    try:\n        socket.getaddrinfo(h, 443)\n        print('RESOLVED', h)\n"
                "    except restrict.RestrictedNetwork:\n        print('REFUSED', h)\n")
        self.assertEqual(r.stdout.split("\n")[:2], ["REFUSED example.com", "REFUSED localhost.example.com"],
                         r.stdout + r.stderr)

    def test_loopback_and_unix_sockets_still_work(self):
        r = _py("import restrict, socket, tempfile, os\nrestrict.install_network_guard('test')\n"
                "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(8); port = s.getsockname()[1]\n"
                "c = socket.create_connection(('127.0.0.1', port), timeout=5); s.accept()[0].close(); c.close()\n"
                "c = socket.create_connection(('localhost', port), timeout=5); s.accept()[0].close(); c.close()\n"
                "p = os.path.join(tempfile.mkdtemp(), 's')\n"
                "u = socket.socket(socket.AF_UNIX); u.bind(p); u.listen(1)\n"
                "k = socket.socket(socket.AF_UNIX); k.connect(p); k.close()\nprint('OK')\n")
        self.assertEqual(r.stdout.strip(), "OK", r.stderr)

    def test_kb_runs_every_other_command_under_the_guard_in_the_profile(self):
        code = ("import kb_dispatch, socket\n"
                "def probe(argv, root):\n"
                f"    try:\n        socket.create_connection(({TEST_NET!r}, 80), timeout=3)\n"
                "        print('CONNECTED')\n    except OSError as e:\n        print(type(e).__name__)\n    return 0\n"
                "kb_dispatch.PORTED['stats'] = probe\nsys.exit(kb_dispatch.main(['stats']))\n")
        for cfg, want in ((UNTRUSTED, "RestrictedNetwork"), (None, None)):
            with self.subTest(profile=cfg):
                v = _vault(cfg)
                env = {**os.environ, "ATHENA_VAULT_ROOT": str(v)}
                r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(LIB)!r})\n" + code],
                                   capture_output=True, text=True, env=env, cwd=str(v), timeout=30)
                if want:
                    self.assertEqual(r.stdout.strip(), want, r.stderr)
                else:
                    self.assertNotEqual(r.stdout.strip(), "RestrictedNetwork", "no guard without the profile")



class Children(unittest.TestCase):
    """The socket guard covers kb's own process. A child a command starts (pip, a
    `python -m` download, curl, node) inherits a fenced environment instead."""

    def test_a_child_started_in_the_profile_inherits_the_fence(self):
        code = ("import kb_dispatch, subprocess, json\n"
                "def probe(argv, root):\n"
                "    out = subprocess.run([sys.executable, '-c', 'import os, json; print(json.dumps({k: os.environ.get(k) '\n"
                "        'for k in (\"ATHENA_NETWORK_RESTRICTED\", \"HTTPS_PROXY\", \"https_proxy\", \"HTTP_PROXY\", '\n"
                "        '\"ALL_PROXY\", \"NO_PROXY\", \"PIP_NO_INDEX\")}))'], capture_output=True, text=True).stdout\n"
                "    print(out.strip()); return 0\n"
                "kb_dispatch.PORTED['stats'] = probe\nsys.exit(kb_dispatch.main(['stats']))\n")
        for cfg in (UNTRUSTED, None):
            with self.subTest(profile=cfg):
                v = _vault(cfg)
                env = {k: val for k, val in os.environ.items() if not k.lower().endswith("_proxy")
                       and k not in ("PIP_NO_INDEX", "ATHENA_NETWORK_RESTRICTED")}
                env["ATHENA_VAULT_ROOT"] = str(v)
                r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(LIB)!r})\n" + code],
                                   capture_output=True, text=True, env=env, cwd=str(v), timeout=30)
                got = json.loads(r.stdout.strip().splitlines()[-1])
                if cfg:
                    self.assertTrue(got["ATHENA_NETWORK_RESTRICTED"], got)
                    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "ALL_PROXY"):
                        self.assertRegex(got[k] or "", r"^http://127\.0\.0\.1:\d+$", k)
                    self.assertIn("127.0.0.1", got["NO_PROXY"] or "", "the local model and gate stay reachable")
                    self.assertEqual(got["PIP_NO_INDEX"], "1")
                else:
                    self.assertEqual(set(got.values()), {None}, "nothing changes without the profile")

    def test_entity_extraction_never_downloads_a_model_in_the_profile(self):
        code = ("import os, types, subprocess\nos.environ['ATHENA_NETWORK_RESTRICTED'] = '1'\n"
                "import entity_extraction as ee\n"
                "def load(name):\n    raise OSError('no model')\n"
                "ee.HAS_SPACY = True; ee.spacy = types.SimpleNamespace(load=load); ee._nlp = None\n"
                "calls = []\nsubprocess.run = lambda *a, **k: calls.append(a)\n"
                "print(ee._load_model(), len(calls))\n")
        r = _py(code)
        self.assertEqual(r.stdout.strip(), "None 0", r.stdout + r.stderr)


# Every bin/ entry that isn't kb itself: run directly, they skip kb's dispatcher.
ENTRY_FETCHES = ("ingest-file", "kb-backfill-favicons", "kb-promote-drive-pdfs")
ENTRY_ARGS = {"ingest-file": ["https://example.com/a.pdf"], "kb-promote-drive-pdfs": ["--apply"]}


def _py_entries():
    return sorted(p.name for p in (ROOT / "bin").iterdir()
                  if p.is_file() and p.name not in ("kb", "kb-capture")
                  and p.read_text(errors="replace").startswith("#!/usr/bin/env python3"))


class Entries(unittest.TestCase):
    """The Python entries under bin/ (ingest-file, the backfills, the migrations) run
    without kb's dispatcher. Each checks the profile itself: the fetching ones refuse,
    the rest run under the guard."""

    def test_every_python_entry_checks_the_profile(self):
        missing = [n for n in _py_entries() if "restrict.guard_entry(" not in (ROOT / "bin" / n).read_text()]
        self.assertEqual(missing, [])

    def _run(self, name, v):
        # The entry runs from a copy inside the vault (bin/lib linked to the real code), so
        # the root it derives from its own location is the temp vault, never this checkout,
        # whatever the code under test does.
        (v / "bin").mkdir(exist_ok=True)
        if not (v / "bin" / "lib").exists():
            (v / "bin" / "lib").symlink_to(LIB)
        (v / "bin" / name).write_text((ROOT / "bin" / name).read_text())
        stub, log = _stubs()
        env = _fenced_env(v, stub)
        env["KB_ROOT"] = str(v)
        before = _tree(v)
        r = subprocess.run([sys.executable, str(v / "bin" / name), *ENTRY_ARGS.get(name, [])],
                           capture_output=True, text=True, env=env, cwd=str(v), timeout=120)
        fence = Path(env["ATHENA_TEST_FENCE_LOG"])
        calls = (log.read_text() if log.exists() else "") + (fence.read_text() if fence.exists() else "")
        return r, calls, before

    def test_the_fetching_entries_refuse_in_the_profile(self):
        for name in ENTRY_FETCHES:
            with self.subTest(entry=name):
                v = _vault(UNTRUSTED)
                (v / "wiki" / "topics" / "A.md").write_text(
                    "---\ntitle: A\nsource: https://drive.google.com/file/d/x/view\nurl: https://example.com/a\n---\n# A\n")
                r, calls, before = self._run(name, v)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("untrusted-content", r.stderr)
                self.assertIn(name, r.stderr)
                self.assertEqual(calls, "")
                self.assertEqual(_tree(v), before)

    def test_an_entry_checks_the_vault_it_is_pointed_at_too(self):
        # ingest-file writes into KB_ROOT, not its own checkout: that root is checked as well.
        v = _vault(UNTRUSTED)
        stub, log = _stubs()
        env = _fenced_env(v, stub)
        env["KB_ROOT"] = str(v)
        env.pop("ATHENA_VAULT_ROOT", None)
        before = _tree(v)
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "ingest-file"), "https://example.com/a.pdf"],
                           capture_output=True, text=True, env=env, cwd=str(v), timeout=120)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("untrusted-content", r.stderr)
        self.assertFalse(log.exists())
        self.assertFalse(Path(env["ATHENA_TEST_FENCE_LOG"]).exists())
        self.assertEqual(_tree(v), before)


class Reviewed(unittest.TestCase):
    def test_every_kb_command_is_refused_or_reviewed_as_allowed(self):
        # A new command must be put in one set or the other: a fetching command added
        # later can't run in the profile just because nobody listed it.
        r = _py("import kb_dispatch, restrict, json\n"
                "print(json.dumps([sorted(kb_dispatch.PORTED), sorted(restrict.REFUSED), sorted(restrict.ALLOWED)]))")
        self.assertEqual(r.returncode, 0, r.stderr)
        ported, refused, allowed = (set(x) for x in json.loads(r.stdout))
        self.assertEqual(refused & allowed, set())
        self.assertEqual(ported - refused - allowed, set(), "commands nobody reviewed")
        self.assertEqual((refused | allowed) - ported, set(), "listed but not a command")

    def test_doctor_fix_is_refused_but_doctor_runs(self):
        v = _vault(UNTRUSTED)
        home = Path(tempfile.mkdtemp(prefix="athena-restrict-home-"))
        stub, log = _stubs()
        env = _fenced_env(v, stub)
        env["HOME"] = str(home)  # a red run's venv --clear lands here, never in the real ~/.athena
        run = lambda *a: subprocess.run([sys.executable, str(KB), *a], capture_output=True, text=True,
                                        env=env, cwd=str(v), timeout=180)
        r = run("doctor", "--fix")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("kb doctor --fix", r.stderr)
        self.assertFalse((home / ".athena").exists(), "no venv was built")
        self.assertFalse(log.exists(), "no installer ran")
        r = run("doctor")
        self.assertIn(r.returncode, (0, 1), r.stdout + r.stderr)
        self.assertIn("Athena environment check", r.stdout)

    def test_marp_export_is_refused_in_the_profile(self):
        # Marp is Node + Chromium: it fetches images a slide names and ignores proxy variables.
        code = ("import os, subprocess\nos.environ['ATHENA_NETWORK_RESTRICTED'] = '1'\n"
                "import export_tier2 as t\ncalls = []\n"
                "t._check_marp = lambda: (True, '')\n"
                "t.subprocess.run = lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(a, 0, '', '')\n"
                "ok, why = t.render_slides_marp('in.md', 'out.pdf', 'pdf')\nprint(ok, len(calls), why)\n")
        r = _py(code)
        self.assertTrue(r.stdout.startswith("False 0 "), r.stdout + r.stderr)
        self.assertIn("refused", r.stdout)


class GuardMore(unittest.TestCase):
    def test_udp_and_the_other_resolvers_are_refused(self):
        # Under the test's own fence: a red run's lookups and UDP are stopped there, not sent.
        env = _fenced_env(_vault(), _stubs()[0])
        r = _py_env(env, "import restrict, socket\nrestrict.install_network_guard('test')\n"
                "def t(name, f):\n"
                "    try:\n        f()\n        print(name, 'ALLOWED')\n"
                "    except restrict.RestrictedNetwork:\n        print(name, 'REFUSED')\n"
                "    except OSError as e:\n        print(name, 'OSERROR', e)\n"
                "u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
                f"t('sendto', lambda: u.sendto(b'x', ({TEST_NET!r}, 53)))\n"
                f"t('sendmsg', lambda: u.sendmsg([b'x'], [], 0, ({TEST_NET!r}, 53)))\n"
                "t('bind-name', lambda: socket.socket().bind(('example.invalid', 0)))\n"
                "t('gethostbyname', lambda: socket.gethostbyname('example.invalid'))\n"
                "t('gethostbyname_ex', lambda: socket.gethostbyname_ex('example.invalid'))\n"
                f"t('gethostbyaddr', lambda: socket.gethostbyaddr({TEST_NET!r}))\n"
                f"t('getnameinfo', lambda: socket.getnameinfo(({TEST_NET!r}, 80), 0))\n"
                "t('loopback-name', lambda: socket.gethostbyname('localhost'))\n"
                "t('loopback-udp', lambda: u.sendto(b'x', ('127.0.0.1', 9)))\n")
        got = dict(line.split(" ", 1) for line in r.stdout.strip().splitlines())
        for k in ("sendto", "sendmsg", "bind-name", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"):
            self.assertEqual(got.get(k), "REFUSED", (k, r.stdout, r.stderr))
        for k in ("loopback-name", "loopback-udp"):
            self.assertEqual(got.get(k), "ALLOWED", (k, r.stdout, r.stderr))

    def test_children_get_the_wider_fence(self):
        r = _py("import restrict; print(sorted(k for k in restrict.CHILD_ENV))")
        for k in ("GIT_ALLOW_PROTOCOL", "NODE_USE_ENV_PROXY", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE",
                  "FTP_PROXY", "ftp_proxy", "PIP_CONFIG_FILE"):
            self.assertIn(repr(k), r.stdout, k)


class RestrictedNeverRaises(unittest.TestCase):
    def test_bad_bytes_or_deep_nesting_restrict_instead_of_raising(self):
        for raw in (b"\xff\xfe{", b"[" * 200000):
            with self.subTest(raw=raw[:4]):
                v = _vault()
                (v / ".athena" / "config.json").write_bytes(raw)
                r = _py(f"import restrict; print(repr(restrict.restricted({str(v)!r})))")
                self.assertEqual(r.returncode, 0, r.stderr[-500:])
                self.assertIn("config.json", r.stdout)
                r, calls = _kb(v, "add", "https://example.com/x")
                self.assertEqual(r.returncode, 2, r.stderr[-500:])


class Portable(unittest.TestCase):
    def test_the_guard_installs_without_sendmsg(self):
        # Windows' socket has no sendmsg: the guard must still install (and refuse).
        # sendmsg lives on the C base (_socket.socket), so it can't be deleted: hide it
        # behind a metaclass, as a platform without it looks to getattr.
        r = _py("import socket\n"
                "class _Hide(type):\n"
                "    def __getattribute__(cls, n):\n"
                "        if n == 'sendmsg':\n"
                "            raise AttributeError(n)\n"
                "        return super().__getattribute__(n)\n"
                "class _NoSendmsg(socket.socket, metaclass=_Hide):\n"
                "    pass\n"
                "socket.socket = _NoSendmsg\n"
                "assert not hasattr(socket.socket, 'sendmsg')\n"
                "import restrict\nrestrict.install_network_guard('t')\n"
                f"try:\n    socket.create_connection(({TEST_NET!r}, 80), timeout=3)\n    print('CONNECTED')\n"
                "except restrict.RestrictedNetwork:\n    print('REFUSED')\n")
        self.assertEqual(r.stdout.strip(), "REFUSED", r.stdout + r.stderr[-800:])


LIB_FETCHES = ("ingest_url", "asset_download", "process_clip", "fetch_tweet", "fetch_github_readme",
               "arcus_html", "arcus_video", "capture")


def _lib_mains():
    return sorted(p.stem for p in LIB.glob("*.py")
                  if any(l.startswith("if __name__ ==") for l in p.read_text().splitlines()))


class LibMains(unittest.TestCase):
    """bin/lib modules with a __main__ run as scripts too (capture starts several, the
    plugin others): each checks the profile first."""

    def test_every_lib_main_checks_the_profile_first(self):
        bad = []
        for m in _lib_mains():
            lines = (LIB / f"{m}.py").read_text().splitlines()
            i = next(i for i, l in enumerate(lines) if l.startswith("if __name__ =="))
            body = [l.strip() for l in lines[i + 1:] if l.strip() and not l.strip().startswith("#")]
            if not body or f'restrict.guard_module("{m}", __file__)' not in body[0]:
                bad.append(m)
        self.assertEqual(bad, [])

    def _refuses(self, m, v, script, argv=(), via_env=True, cwd=None):
        stub, log = _stubs()
        env = _fenced_env(v, stub)
        env["PYTHONDONTWRITEBYTECODE"] = "1"  # a code copy inside the vault stays as it was
        if via_env:
            env["KB_ROOT"] = str(v)
        else:  # the vault must be found from the script's own place or its argument alone
            env.pop("ATHENA_VAULT_ROOT", None)
            env.pop("KB_ROOT", None)
        before = _tree(v)
        with tempfile.TemporaryDirectory() as elsewhere:
            r = subprocess.run([sys.executable, str(script), *argv], capture_output=True, text=True,
                               env=env, cwd=str(cwd or elsewhere), timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr[-800:])
        self.assertIn("untrusted-content", r.stderr)
        self.assertIn("refused", r.stderr)
        self.assertFalse(log.exists())
        self.assertEqual(_tree(v), before)

    def test_the_fetching_lib_mains_refuse_in_the_profile(self):
        # No arguments: a red run prints its usage and fetches nothing; a fixed one refuses.
        for m in LIB_FETCHES:
            with self.subTest(module=m):
                self._refuses(m, _vault(UNTRUSTED), LIB / f"{m}.py")

    def test_a_vault_passed_as_the_first_argument_is_checked(self):
        # The plugin starts some of these with the vault as an argument and no root variable.
        v = _vault(UNTRUSTED)
        self._refuses("fetch_tweet", v, LIB / "fetch_tweet.py", argv=[str(v)], via_env=False)

    def test_the_code_root_a_module_runs_from_is_checked(self):
        # A copy of the code inside the vault (bin/lib under it): no variable, no argument.
        v = _vault(UNTRUSTED)
        (v / "bin").mkdir(exist_ok=True)
        (v / "bin" / "lib").symlink_to(LIB)
        self._refuses("fetch_tweet", v, v / "bin" / "lib" / "fetch_tweet.py", via_env=False)


    def test_a_vault_passed_as_vault_flag_is_checked(self):
        # asset_download and the arcus modules take the vault as --vault <path> or --vault=<path>.
        for m, argv in (("asset_download", ["--vault", "{v}"]), ("arcus_html", ["--vault={v}"]),
                        ("arcus_video", ["--date", "2026-12-06", "--vault", "{v}"])):
            with self.subTest(module=m, argv=argv):
                v = _vault(UNTRUSTED)
                self._refuses(m, v, LIB / f"{m}.py", argv=[a.format(v=v) for a in argv], via_env=False)

    def test_the_real_place_of_a_linked_code_root_is_checked(self):
        # capture finds its vault from __file__ resolved: code reached through a link into
        # the vault acts on the vault, though the linked path's root is somewhere else.
        v = _vault(UNTRUSTED)
        (v / "bin").mkdir()
        shutil.copytree(LIB, v / "bin" / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        with tempfile.TemporaryDirectory() as other:
            (Path(other) / "bin").mkdir()
            (Path(other) / "bin" / "lib").symlink_to(v / "bin" / "lib")
            self._refuses("fetch_tweet", v, Path(other) / "bin" / "lib" / "fetch_tweet.py", via_env=False)

    def test_the_vault_the_working_directory_is_in_is_checked(self):
        # A packaged build finds its vault by walking up from the working directory.
        v = _vault(UNTRUSTED)
        self._refuses("fetch_tweet", v, LIB / "fetch_tweet.py", via_env=False, cwd=v / "wiki" / "topics")


class EntryOrder(unittest.TestCase):
    # Stdlib modules that open no socket on import; anything else must come after the check.
    SAFE = {"os", "re", "sys", "shutil", "subprocess", "pathlib", "argparse", "json", "__future__",
            "restrict", "hashlib", "datetime", "time", "typing", "collections", "dataclasses"}

    def test_each_entry_checks_before_any_other_import(self):
        # A fetching import moved above the check would run before it.
        bad = []
        for n in _py_entries():
            body = ast.parse((ROOT / "bin" / n).read_text()).body
            g = next(i for i, st in enumerate(body) if "restrict.guard_entry(" in ast.unparse(st))
            for st in body[:g]:
                if isinstance(st, ast.Import):
                    mods = [a.name for a in st.names]
                elif isinstance(st, ast.ImportFrom):
                    mods = [st.module or ""]
                else:
                    continue
                bad += [f"{n}: {ast.unparse(st)}" for m in mods if m.split(".")[0] not in self.SAFE]
        self.assertEqual(bad, [])

if __name__ == "__main__":
    unittest.main()

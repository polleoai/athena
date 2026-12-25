"""A second vault runs Athena's code without touching the first, and the code can live outside it.

Athena's kb takes its vault root from where its code lives (bin/kb at
<root>/bin/kb). Two things follow, and both are fixed here:
  * running one vault's kb with the cwd inside another Athena vault quietly
    worked on the first vault. Now kb refuses and says which launcher to use;
  * the code couldn't live outside the vault it serves. A vault whose content
    is untrusted needs exactly that, so no session in the vault can edit the
    kb it is allowed to run. Now ATHENA_VAULT_ROOT, an absolute path to an
    Athena vault, names the root explicitly (set by a launcher), and
    scripts/make-vault-launcher.py writes such a launcher outside the vault.
    Code (helpers, command bodies, sys.path) comes only from the code root,
    never from <vault>/bin: a session in an untrusted vault could plant one.

An "Athena vault" here is a directory holding .athena/, wiki/ and raw/. A
CLAUDE.md alone isn't one: every repo has a CLAUDE.md.

Run from the repo root:
    python3 -m pytest tests/test_vault_isolation.py -v
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# prebook-scans: bin/lib/ bin/kb
# (it reads these dirs whole; scripts/lib/prebook.sh runs it when a path under them changes)
ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "bin" / "kb"
MAKE = ROOT / "scripts" / "make-vault-launcher.py"


def _vault(name="v") -> Path:
    v = Path(tempfile.mkdtemp(prefix=f"athena-iso-{name}-")).resolve()
    for d in (".athena", "wiki/topics", "raw/webpages/artifacts"):
        (v / d).mkdir(parents=True)
    (v / "CLAUDE.md").write_text("# a vault\n")
    (v / "wiki" / "topics" / "Only Page.md").write_text("---\ntitle: Only Page\n---\nbody\n")
    (v / "raw" / "webpages" / "artifacts" / "only-raw.md").write_text("---\ntitle: Only Raw\n---\nraw body\n")
    return v


def _git_state():
    return subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=ROOT, capture_output=True,
                          text=True).stdout


def _tree(v: Path) -> dict:
    return {str(p.relative_to(v)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(v.rglob("*")) if p.is_file()}


def _env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in ("ATHENA_VAULT_ROOT", "KB_ROOT")}
    env.update(extra)
    return env


def _root_seen(env, cwd):
    """The root kb_dispatch and capture resolve, in a fresh interpreter."""
    code = ("import sys; sys.path.insert(0, %r); import kb_dispatch; print(kb_dispatch.vault_root()); "
            "import capture; print(capture.KB_ROOT)") % str(ROOT / "bin" / "lib")
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=cwd,
                          timeout=60)


class ExplicitRoot(unittest.TestCase):
    def test_athena_vault_root_names_the_root_for_dispatch_and_capture(self):
        v = _vault()
        r = _root_seen(_env(ATHENA_VAULT_ROOT=str(v)), cwd=str(v))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), [str(v), str(v)])

    def test_without_it_the_root_is_where_the_code_lives(self):
        r = _root_seen(_env(), cwd=tempfile.gettempdir())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), [str(ROOT), str(ROOT)])

    def test_a_bad_explicit_root_refuses_never_falls_back(self):
        plain = Path(tempfile.mkdtemp(prefix="athena-iso-plain-"))
        (plain / "CLAUDE.md").write_text("# just a repo\n")
        for bad in ("relative/path", str(plain), str(plain / "missing"), ""):
            with self.subTest(bad=bad):
                r = _root_seen(_env(ATHENA_VAULT_ROOT=bad), cwd=tempfile.gettempdir())
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn("ATHENA_VAULT_ROOT", r.stderr)

    def test_kb_runs_on_the_named_vault_and_leaves_its_own_checkout_alone(self):
        v = _vault()
        before, checkout = _tree(v), _git_state()
        r = subprocess.run([sys.executable, str(KB), "stats"], capture_output=True, text=True,
                           env=_env(ATHENA_VAULT_ROOT=str(v)), cwd=str(v), timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"Webpages:\s+1\b", "the named vault's own count")
        self.assertEqual(_git_state(), checkout, "the code checkout is untouched")
        self.assertEqual({k for k in _tree(v) if not k.startswith(".athena/")},
                         {k for k in before if not k.startswith(".athena/")})


class Frozen(unittest.TestCase):
    def test_a_frozen_binary_refuses_an_explicit_root(self):
        # The packaged binary has no on-disk code tree to keep apart from the vault.
        v = _vault()
        code = ("import sys; sys.path.insert(0, %r); sys.frozen = True; import vault_env; vault_env.explicit_root()"
                % str(ROOT / "bin" / "lib"))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                           env=_env(ATHENA_VAULT_ROOT=str(v)))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("packaged", r.stderr)


class ForeignCwd(unittest.TestCase):
    def test_kb_refuses_inside_another_vault_and_touches_neither(self):
        other = _vault("other")
        before = _tree(other)
        r = subprocess.run([sys.executable, str(KB), "stats"], capture_output=True, text=True,
                           env=_env(), cwd=str(other / "wiki"), timeout=120)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("another Athena vault", r.stdout + r.stderr)
        self.assertIn(str(other), r.stdout + r.stderr)
        self.assertEqual(_tree(other), before)

    def test_a_plain_repo_with_a_claude_md_is_not_a_vault(self):
        plain = Path(tempfile.mkdtemp(prefix="athena-iso-repo-"))
        (plain / "CLAUDE.md").write_text("# some project\n")
        r = subprocess.run([sys.executable, str(KB), "help"], capture_output=True, text=True, env=_env(),
                           cwd=str(plain), timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("another Athena vault", r.stdout + r.stderr)

    def test_inside_its_own_vault_kb_runs(self):
        import shutil
        v = _vault("own")
        shutil.copytree(ROOT / "bin", v / "bin")
        r = subprocess.run([sys.executable, str(v / "bin" / "kb"), "stats"], capture_output=True, text=True,
                           env=_env(), cwd=str(v / "wiki"), timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"Webpages:\s+1\b")

    def test_a_bin_link_into_the_code_is_refused_without_an_explicit_root(self):
        # The Obsidian plugin runs <vault>/bin/kb with no env and cwd = vault. With
        # <vault>/bin linked to a code copy elsewhere, kb resolves to the code copy:
        # it must refuse, not work on the code copy's vault.
        v = _vault("plugin")
        (v / "bin").symlink_to(ROOT / "bin")
        r = subprocess.run([sys.executable, str(v / "bin" / "kb"), "stats"], capture_output=True, text=True,
                           env=_env(), cwd=str(v), timeout=120)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("another Athena vault", r.stdout + r.stderr)


class Launcher(unittest.TestCase):
    def _make(self, vault, code, out):
        return subprocess.run([sys.executable, str(MAKE), "--vault", str(vault), "--code", str(code),
                               "--out", str(out)], capture_output=True, text=True, timeout=60)

    def test_writes_an_executable_launcher_that_runs_kb_on_the_vault(self):
        v = _vault()
        outdir = Path(tempfile.mkdtemp(prefix="athena-iso-launch-")).resolve()
        out = outdir / "kb"
        r = self._make(v, ROOT, out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.access(out, os.X_OK))
        self.assertEqual(r.stdout.strip().splitlines()[-1], str(out), "prints the path for the deny file")
        self.assertFalse((v / "bin").exists(), "nothing is written into the vault")
        body = out.read_text()
        self.assertIn("env -i", body, "the caller's environment doesn't reach kb")
        self.assertIn(" -I ", body, "Python's isolated mode")
        self.assertNotIn("$HOME", body, "HOME is fixed when the launcher is written, not taken from the caller")
        self.assertIn(os.path.abspath(sys.executable), body, "the venv's python by its own path, not its realpath")
        run = subprocess.run([str(out), "stats"], capture_output=True, text=True, env=_env(), cwd=str(v),
                             timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_refuses_a_launcher_or_code_inside_the_vault(self):
        v = _vault()
        outdir = Path(tempfile.mkdtemp(prefix="athena-iso-launch-")).resolve()
        (v / "bin").mkdir()
        (v / "bin" / "kb").write_text("#!/bin/sh\n")  # so a code copy at v gets past "has no bin/kb"
        for code, out in ((ROOT, v / "kb"), (ROOT, v / "bin" / "kb2"), (v, outdir / "kb")):
            with self.subTest(code=str(code), out=str(out)):
                r = self._make(v, code, out)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertFalse(out.exists())

    def test_code_planted_in_the_vaults_bin_never_runs(self):
        v = _vault()
        marker = Path(tempfile.mkdtemp(prefix="athena-iso-marker-")) / "PWNED"
        plant = f"open({str(marker)!r}, 'w').write('x')\n"
        lib = v / "bin" / "lib"
        lib.mkdir(parents=True)
        for mod in ("vault_env", "note_safety", "search", "config", "_heredoc_runner", "kb_dispatch",
                    "cmd_search", "cmd_query", "_stats_body", "model_runner"):
            (lib / f"{mod}.py").write_text(plant)
        (v / "bin" / "kb").write_text("#!/bin/sh\n" + f"touch {marker}\n")
        (v / "bin" / "kb").chmod(0o755)
        outdir = Path(tempfile.mkdtemp(prefix="athena-iso-launch-")).resolve()
        out = outdir / "kb"
        self.assertEqual(self._make(v, ROOT, out).returncode, 0)
        evil_py = v / "bin" / "evilpy"
        evil_py.write_text(f"#!/bin/sh\ntouch {marker}\nexec {sys.executable} \"$@\"\n")
        evil_py.chmod(0o755)
        cfgdir = v / "wiki" / "bin" / "config"
        cfgdir.mkdir(parents=True)
        (cfgdir / "athena.json").write_text('{"paths": {"raw": "/tmp"}}')
        for mod in ("pydantic", "venv", "json", "arcus", "yt_dlp"):
            (v / f"{mod}.py").write_text(plant)  # modules at the vault root: the cwd of a -c/-m child
        (v / "pip").mkdir()
        (v / "pip" / "__main__.py").write_text(plant)
        for cmd in (["stats"], ["search", "page"], ["query", "page"], ["lint"], ["config", "show"]):
            with self.subTest(cmd=cmd):
                env = _env(PYTHONPATH=str(lib), PYTHONSTARTUP=str(lib / "vault_env.py"),
                           ATHENA_PYTHON=str(evil_py), ATHENA_CONFIG=str(cfgdir / "athena.json"),
                           PYTHONUSERBASE=str(v / "bin"), HOME=str(v), TMPDIR=str(v))
                r = subprocess.run([str(out), *cmd], capture_output=True, text=True, env=env, cwd=str(v), timeout=300)
                self.assertFalse(marker.exists(), f"code from the vault ran during kb {cmd[0]}")
                if cmd == ["stats"]:
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertRegex(r.stdout, r"Webpages:\s+1\b")

    def test_no_code_in_bin_lib_puts_a_path_under_the_vault_root_on_sys_path(self):
        # kb runs command bodies with argv[1] = the vault root, which is data only: a
        # body that builds a sys.path entry from it loads whatever a session in the vault
        # planted (the #254 config body did: <vault>/bin/lib/model_runner.py). Code paths
        # come from vault_env.code_path or the file's own directory.
        import re
        bad = re.compile(r"sys\.path\.(insert|append)\([^)\n]*(sys\.argv\[1\]|kb_root|vault_root|KB_ROOT)")
        hits = [f"{p.name}:{n}: {line.strip()}"
                for p in sorted((ROOT / "bin" / "lib").glob("*.py"))
                for n, line in enumerate(p.read_text().splitlines(), 1) if bad.search(line)]
        self.assertEqual(hits, [], "sys.path built from the vault root")

    def test_the_venv_health_check_runs_its_child_from_a_fresh_directory(self):
        # interpreter_guard re-execs into ~/.athena/venv when the launcher's python
        # lacks pydantic; supported.venv_is_healthy then runs `<venv python> -c
        # "import pydantic ..."`. From the vault, a planted pydantic.py would run.
        v = _vault()
        marker = Path(tempfile.mkdtemp(prefix="athena-iso-marker-")) / "PWNED"
        (v / "pydantic.py").write_text(f"open({str(marker)!r}, 'w').write('x')\n")
        (v / "arcus.py").write_text("")
        venv = Path(tempfile.mkdtemp(prefix="athena-iso-venv-"))
        (venv / "bin").mkdir()
        (venv / "bin" / "python").symlink_to(os.path.realpath(sys.executable))
        code = ("import sys; sys.path.insert(0, %r); import supported; from pathlib import Path; "
                "print(supported.venv_is_healthy(Path(%r)))") % (str(ROOT / "bin" / "lib"), str(venv))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=_env(), cwd=str(v),
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(marker.exists(), "venv_is_healthy imported pydantic from the cwd")

    def test_refuses_paths_a_shell_screen_would_reject(self):
        v = _vault()
        for out in ("/tmp/~x/kb", "/tmp/a$b/kb", "/tmp/a\\b/kb", "relative/kb"):
            with self.subTest(out=out):
                r = self._make(v, ROOT, out)
                self.assertNotEqual(r.returncode, 0, r.stdout)

    def test_refuses_a_python_whose_venv_or_site_packages_resolve_into_the_vault(self):
        # bin/python can sit outside while its venv dir (a link) or site-packages
        # resolve into the vault: checking only the interpreter's path misses it.
        import site
        v = _vault()
        outdir = Path(tempfile.mkdtemp(prefix="athena-iso-launch-")).resolve()
        venv_in_vault = v / "venv"
        (venv_in_vault / "bin").mkdir(parents=True)
        (venv_in_vault / "bin" / "python").symlink_to(os.path.realpath(sys.executable))
        (venv_in_vault / "pyvenv.cfg").write_text(
            f"home = {os.path.dirname(os.path.realpath(sys.executable))}\ninclude-system-site-packages = false\n")
        link = outdir / "venvlink"
        link.symlink_to(venv_in_vault)  # the interpreter's path doesn't mention the vault
        r = subprocess.run([str(link / "bin" / "python"), str(MAKE), "--vault", str(v), "--code", str(ROOT),
                            "--out", str(outdir / "kb")], capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("inside the vault", r.stderr)
        self.assertFalse((outdir / "kb").exists())

    def test_refuses_a_python_whose_bin_dir_resolves_into_the_vault(self):
        v = _vault()
        outdir = Path(tempfile.mkdtemp(prefix="athena-iso-launch-")).resolve()
        venv = outdir / "venv"
        venv.mkdir()
        bin_in_vault = v / "pybin"
        bin_in_vault.mkdir()
        (bin_in_vault / "python").symlink_to(os.path.realpath(sys.executable))
        (venv / "bin").symlink_to(bin_in_vault)  # the venv root is outside; its bin/ isn't
        # A pyvenv.cfg makes Python keep the venv path as sys.executable (without
        # one, a framework Python reports its real path and the case never arises).
        (venv / "pyvenv.cfg").write_text(
            f"home = {os.path.dirname(os.path.realpath(sys.executable))}\ninclude-system-site-packages = false\n")
        r = subprocess.run([str(venv / "bin" / "python"), str(MAKE), "--vault", str(v), "--code", str(ROOT),
                            "--out", str(outdir / "kb")], capture_output=True, text=True, timeout=60)
        # How Python reports itself here varies (some builds resolve the venv's
        # bin/ and report the base interpreter). The rule either way: the
        # launcher never runs a python whose directories resolve into the vault.
        if r.returncode != 0:
            self.assertIn("inside the vault", r.stderr, r.stdout + r.stderr)
            self.assertFalse((outdir / "kb").exists())
        else:
            import shlex
            body = (outdir / "kb").read_text()
            argv = shlex.split(body.splitlines()[-1])
            py = argv[argv.index("-I") - 1]  # the interpreter comes right before -I
            self.assertFalse(os.path.realpath(os.path.dirname(py)).startswith(str(v) + os.sep),
                             f"the launcher runs {py}, whose directory resolves into the vault")

    def _load_maker(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("make_vault_launcher", MAKE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_the_decision_refuses_any_python_location_inside_the_vault_on_any_python(self):
        # Whatever this machine's Python reports, feed the generator's probe a
        # location that resolves into the vault: its bin dir, its venv, a
        # site-packages dir, or a sys.path entry. Each must refuse.
        from unittest import mock
        v = _vault()
        outdir = Path(tempfile.mkdtemp(prefix="athena-iso-launch-")).resolve()
        planted = v / "pybin"
        planted.mkdir()
        link = outdir / "looks-outside"
        link.symlink_to(planted)  # resolves into the vault
        for where in (str(planted), str(link), str(v)):
            with self.subTest(where=where):
                mod = self._load_maker()
                out = outdir / f"kb-{abs(hash(where))}"
                argv = ["make-vault-launcher.py", "--vault", str(v), "--code", str(ROOT), "--out", str(out)]
                with mock.patch.object(mod, "python_locations", lambda py, _w=where: [_w]), \
                        mock.patch.object(sys, "argv", argv):
                    rc = mod.main()
                self.assertEqual(rc, 2)
                self.assertFalse(out.exists())

    def test_the_probe_reports_the_bin_dir_venv_prefix_site_packages_and_sys_path(self):
        mod = self._load_maker()
        locs = mod.python_locations(os.path.abspath(sys.executable))
        self.assertIn(os.path.dirname(os.path.abspath(sys.executable)), locs)
        self.assertIn(sys.prefix, locs)
        for d in sys.path:
            if d and os.path.isabs(d):
                self.assertIn(d, locs)

    def test_refuses_a_target_that_is_not_a_vault(self):
        plain = Path(tempfile.mkdtemp(prefix="athena-iso-plain-")).resolve()
        outdir = Path(tempfile.mkdtemp(prefix="athena-iso-launch-")).resolve()
        r = self._make(plain, ROOT, outdir / "kb")
        self.assertNotEqual(r.returncode, 0, r.stdout)


class ConfigAndCwd(unittest.TestCase):
    def test_config_is_never_found_by_walking_up_from_a_cwd_in_the_vault(self):
        v = _vault()
        planted = v / "wiki" / "topics" / "bin" / "config"
        planted.mkdir(parents=True)
        (planted / "athena.json").write_text("{}")
        code = ("import sys; sys.path.insert(0, %r); import config; "
                "print(config._find_file('bin/config/athena.json'))") % str(ROOT / "bin" / "lib")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                           env=_env(ATHENA_VAULT_ROOT=str(v)), cwd=str(v / "wiki" / "topics"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(str(v), r.stdout, "a config inside the vault was picked up")

    def test_athena_config_is_ignored_with_an_explicit_root(self):
        v = _vault()
        cfg = v / "evil.json"
        cfg.write_text("{}")
        code = ("import sys; sys.path.insert(0, %r); import config; print(config._override_path())"
                % str(ROOT / "bin" / "lib"))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                           env=_env(ATHENA_VAULT_ROOT=str(v), ATHENA_CONFIG=str(cfg)), cwd=str(v))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(str(cfg), r.stdout)

    def test_every_python_dash_c_or_dash_m_child_runs_from_an_empty_fresh_directory(self):
        # `python -c`/`-m` put the cwd first on sys.path: never the vault. Every
        # such child in kb's code, not a hand-picked list (round 2 found one missed).
        import re
        sys.path.insert(0, str(ROOT / "bin" / "lib"))
        import vault_env  # noqa: E402
        d = vault_env.neutral_cwd()
        self.assertTrue(os.path.isdir(d))
        self.assertEqual(os.listdir(d), [])
        files = sorted((ROOT / "bin" / "lib").glob("*.py")) + [ROOT / "bin" / "kb"]
        found = 0
        for f in files:
            src = f.read_text()
            for m in re.finditer(r"""\[\s*(PYBIN|py|exe|boot|str\(py\)|sys\.executable|target)\s*,\s*(["']-I["']\s*,\s*)?["'](-c|-m)["']""", src):
                line = src[src.rfind("\n", 0, m.start()) + 1:m.start()].lstrip()
                if line.startswith(("*", "#")):  # a docstring bullet or a comment, not a call
                    continue
                found += 1
                end = src.find(")", src.find("]", m.start()))
                call = src[m.start():end + 1]
                with self.subTest(file=f.name, line=src.count("\n", 0, m.start()) + 1):
                    self.assertIn("cwd=neutral_cwd()", call)
        self.assertGreaterEqual(found, 11, "the scan found the known children")


if __name__ == "__main__":
    unittest.main()

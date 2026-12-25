#!/usr/bin/env python3
"""make-vault-launcher.py: run Athena on a vault from a code copy that lives outside it.

    python3 scripts/make-vault-launcher.py --vault /abs/vault --code /abs/athena-copy --out /abs/launcher [--untrusted]

Writes an executable launcher at --out that runs <code>/bin/kb with
ATHENA_VAULT_ROOT=<vault> in a cleared environment (env -i, then only a HOME, PATH and
LANG fixed when the launcher is written) and Python's isolated mode (-I), so nothing the caller
sets (PYTHONPATH, ATHENA_PYTHON, ATHENA_CONFIG, TMPDIR, ...) can point it at
code or config inside the vault. Athena loads its helpers only from the code root
(bin/lib/vault_env.py), never from <vault>/bin. It prints the launcher's
absolute path last, for tools that allow-list it (e.g. a per-vault deny file).

--untrusted pins the untrusted-content profile: ATHENA_PROFILE=untrusted-content goes
into the cleared environment, so a missing, null or edited profile in the vault's
.athena/config.json can't lift it, and the caller can't override it (#260).

Why: in a vault whose content you don't trust, no session in the vault should
be able to edit the kb it is allowed to run. So the code and the launcher stay
outside the vault.

Refuses:
  * a --vault that isn't an Athena vault (.athena/, wiki/, raw/);
  * a launcher, code copy or Python interpreter inside the vault (by realpath);
  * without --untrusted: a vault whose config.json says untrusted-content (or can't be
    read, so it could hide that), and replacing a launcher that carries the pin (#260);
  * paths that aren't absolute, or hold ~, $ or a backslash (shell screens
    refuse them, and they'd expand differently later).
"""
from __future__ import annotations

import argparse
import os
import shlex
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin" / "lib"))
from vault_env import ENV, is_vault  # noqa: E402
from profile_pin import PIN_ENV, UNTRUSTED_CONTENT  # noqa: E402
import restrict  # noqa: E402
import path_identity  # noqa: E402


def _bad_path(p: str):
    if not p or not os.path.isabs(p):
        return "must be an absolute path"
    if any(c in p for c in "~$\\"):
        return "may not contain ~, $ or a backslash"
    return None


def _inside(child: str, parent: str) -> bool:
    # By identity, not spelling: on APFS a vault named in another letter case
    # would otherwise let a python or code copy inside it through (12-20).
    return path_identity.inside(child, parent)


def python_locations(py: str) -> list:
    """Where the python at `py` loads from, as reported (unresolved): its bin
    dir, its venv, its prefix, every site-packages dir and every absolute
    sys.path entry. A seam: tests feed it locations a given Python never
    reports, so the refusal below is exercised on any machine."""
    import site
    return [os.path.dirname(py), os.path.dirname(os.path.dirname(py)), sys.prefix,
            *site.getsitepackages(), *(d for d in sys.path if d and os.path.isabs(d))]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vault", required=True)
    ap.add_argument("--code", required=True, help="an Athena checkout or release copy (has bin/kb)")
    ap.add_argument("--out", required=True, help="where to write the launcher")
    ap.add_argument("--untrusted", action="store_true",
                    help="pin the untrusted-content profile in the launcher (config.json can't lift it)")
    a = ap.parse_args()

    for name, p in (("--vault", a.vault), ("--code", a.code), ("--out", a.out)):
        why = _bad_path(p)
        if why:
            print(f"refused: {name} {why}: {p}", file=sys.stderr)
            return 2
    vault, code, out = os.path.realpath(a.vault), os.path.realpath(a.code), os.path.abspath(a.out)
    if not is_vault(vault):
        print(f"refused: {vault} is not an Athena vault (it needs .athena/, wiki/ and raw/)", file=sys.stderr)
        return 2
    if not os.path.isfile(os.path.join(code, "bin", "kb")):
        print(f"refused: {code} has no bin/kb", file=sys.stderr)
        return 2
    # A venv's bin/python is a link to the base interpreter, and Python finds the
    # venv (pyvenv.cfg) from the path it was started by: keep that path.
    py = os.path.abspath(sys.executable)
    home = os.path.realpath(os.path.expanduser("~"))  # fixed now: a caller's HOME could point into the vault
    py_dirs = [os.path.realpath(d) for d in python_locations(py)]
    for name, p in (("the launcher", os.path.dirname(out) or out), ("the code copy", code), ("python", py),
                    ("python", os.path.realpath(py)), *(("python's environment", d) for d in py_dirs),
                    ("HOME", home)):
        if _inside(p, vault):
            print(f"refused: {name} may not live inside the vault ({p})", file=sys.stderr)
            return 2
    if not a.untrusted:
        # Never write an unpinned launcher where a pin belongs: the vault says it (or its
        # config can't be read), or the launcher being replaced has one (#260).
        why = restrict.restricted(vault)
        if why:
            print(f"refused: {why}; pass --untrusted so the launcher pins the profile", file=sys.stderr)
            return 2
        try:
            old = Path(out).read_text(errors="replace")
        except FileNotFoundError:
            old = ""
        except OSError as e:
            print(f"refused: can't read the launcher at {out} to check for a pin ({e}); pass --untrusted "
                  "or remove it by hand", file=sys.stderr)
            return 2
        if f"{PIN_ENV}=" in old:
            print(f"refused: {out} pins the {UNTRUSTED_CONTENT} profile; pass --untrusted to keep the pin "
                  "(remove the launcher by hand to drop it)", file=sys.stderr)
            return 2
    path = "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    pin = f"{PIN_ENV}={UNTRUSTED_CONTENT} " if a.untrusted else ""
    body = ("#!/bin/sh\n"
            "# Athena launcher (scripts/make-vault-launcher.py): runs kb on one vault from\n"
            "# a code copy outside it, in a cleared environment.\n"
            f"exec /usr/bin/env -i HOME={shlex.quote(home)} PATH={shlex.quote(path)} LANG=en_US.UTF-8 "
            f"{pin}{ENV}={shlex.quote(vault)} {shlex.quote(py)} -I "
            f"{shlex.quote(os.path.join(code, 'bin', 'kb'))} \"$@\"\n")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    tmp = out + ".tmp"
    Path(tmp).write_text(body)
    os.chmod(tmp, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    os.replace(tmp, out)
    print(f"launcher for {vault} (code {code}):")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""vault_env: which vault this run serves, when it isn't where the code lives.

Light on purpose (stdlib only): capture.py and kb_dispatch.py both import it
before anything heavy.

  ATHENA_VAULT_ROOT  an absolute path to an Athena vault. Set by a launcher
                     (scripts/make-vault-launcher.py) whose code copy lives
                     outside the vault. A bad value refuses; it never falls
                     back to the code's own location.

An Athena vault is a directory holding .athena/, wiki/ and raw/. A CLAUDE.md
alone isn't one: every repo has a CLAUDE.md.

Two roots, kept apart: the vault root (data: wiki/, raw/, .athena/, inbox/)
and the code root (bin/, scripts/: where this file lives). Helpers, command
bodies and sys.path entries come only from code_root()/code_path(); never from
<vault>/bin, which a session in an untrusted vault could plant.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

import program_search  # noqa: F401  (Windows: no program from the current folder)
from path_identity import same_path

ENV = "ATHENA_VAULT_ROOT"


def is_vault(path) -> bool:
    p = Path(path)
    return (p / ".athena").is_dir() and (p / "wiki").is_dir() and (p / "raw").is_dir()


def explicit_root() -> Optional[str]:
    """ATHENA_VAULT_ROOT, resolved, or None when it isn't set. Exits on a bad value."""
    value = os.environ.get(ENV)
    if value is None:
        return None
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        print(f"kb: {ENV} isn't supported by the packaged binary (it has no code tree to keep apart from "
              "the vault); run a source copy of Athena through scripts/make-vault-launcher.py", file=sys.stderr)
        sys.exit(2)
    why = None
    if not value or not os.path.isabs(value):
        why = "must be an absolute path"
    elif not os.path.isdir(value):
        why = "is not a directory"
    elif not is_vault(value):
        why = "is not an Athena vault (it needs .athena/, wiki/ and raw/)"
    if why:
        print(f"kb: {ENV}={value!r} {why}; refusing to guess another vault", file=sys.stderr)
        sys.exit(2)
    return os.path.realpath(value)


def enclosing_vault(start) -> Optional[str]:
    """The nearest Athena vault at or above `start`, or None."""
    p = Path(start).resolve()
    for cand in (p, *p.parents):
        if is_vault(cand):
            return str(cand)
    return None


def refuse_foreign_cwd(code_root: str) -> None:
    """Exit when the cwd is inside an Athena vault other than the one this code
    serves: kb would quietly work on its own vault instead (single-vault sweep,
    12-05). Not checked when ATHENA_VAULT_ROOT names the vault explicitly."""
    if os.environ.get(ENV) is not None:
        return
    here = enclosing_vault(os.getcwd())
    # By identity: ~/projects and ~/Projects are one directory on APFS (12-20).
    if here and not same_path(here, code_root):
        print(f"kb: the current directory is inside another Athena vault ({here}); this kb serves "
              f"{code_root}. Use that vault's own kb launcher.", file=sys.stderr)
        sys.exit(2)


def _frozen() -> bool:
    return getattr(sys, "frozen", False) or "__compiled__" in globals()


def code_root() -> str:
    """Where Athena's code lives. Source mode: this file's checkout
    (<code>/bin/lib/vault_env.py). A frozen binary has no on-disk code tree, so
    it keeps its old contract: KB_ROOT, else the CLAUDE.md walk from the cwd."""
    if _frozen():
        env = os.environ.get("KB_ROOT")
        if env and os.path.isdir(env):
            return str(Path(env).resolve())
        cwd = Path.cwd().resolve()
        for cand in (cwd, *cwd.parents):
            if (cand / "CLAUDE.md").is_file():
                return str(cand)
        return str(cwd)
    return str(Path(__file__).resolve().parent.parent.parent)


def code_path(*parts) -> str:
    """A path under the code root: code_path("bin", "lib"), code_path("scripts", "x.py")."""
    return os.path.join(code_root(), *parts)


def neutral_cwd() -> str:
    """A fresh, empty, private directory to run `python -m <module>` from: -m puts
    the cwd first on sys.path, and that must never be a vault (or a shared
    temp dir something could plant a module in)."""
    import tempfile
    return tempfile.mkdtemp(prefix="athena-cwd-")

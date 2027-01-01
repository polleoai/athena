"""A new user's whole way, for real: an empty home folder, a Python with nothing in it, `kb doctor --fix`, `kb add`.

Nothing is mocked and nothing is installed beside Athena's own installer. 1.10.0 and 1.10.1 went out with an
installer that left a package out: the unit tests mock the install, and the VM tests brought that package themselves.
Needs PyPI (about 20 s); without a network it is skipped and says so.

Run from vault root:
    python3 -m pytest tests/test_new_user.py -v
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SENTENCE = "Release pipelines ship faster when they are observable."
WIN = os.name == "nt"


def _online() -> bool:
    try:
        with urllib.request.urlopen("https://pypi.org/simple/pydantic/", timeout=15) as r:
            return r.status == 200
    except OSError:
        return False


def _word_file(path: Path) -> None:
    """A Word file: arcus and its office add-on have to read it. By hand, because a new user's Python has no python-docx."""
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    ns = "http://schemas.openxmlformats.org"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", f'{head}<Types xmlns="{ns}/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", f'{head}<Relationships xmlns="{ns}/package/2006/relationships"><Relationship Id="r1" Type="{ns}/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'{head}<w:document xmlns:w="{ns}/wordprocessingml/2006/main"><w:body>' + f"<w:p><w:r><w:t>{SENTENCE}</w:t></w:r></w:p>" * 4 + "</w:body></w:document>")


@unittest.skipIf(sys.version_info < (3, 11), "arcus needs Python 3.11")
class NewUser(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="athena-new-user-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, self.vault, plain = self.tmp / "home", self.tmp / "vault", self.tmp / "python"
        self.home.mkdir()
        for d in ("wiki", "raw", "inbox", ".athena"):
            (self.vault / d).mkdir(parents=True)
        (self.vault / "CLAUDE.md").write_text("# vault\n")
        self.bin = self.vault / ".obsidian/plugins/athena/bin"  # where an installed Athena has it
        shutil.copytree(ROOT / "bin", self.bin, ignore=shutil.ignore_patterns("__pycache__"))
        subprocess.run([sys.executable, "-I", "-m", "venv", "--without-pip", str(plain)], check=True, capture_output=True, timeout=120)
        self.python = plain / ("Scripts/python.exe" if WIN else "bin/python")
        keep = ("SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "WINDIR", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
        self.env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home), LOCALAPPDATA=str(self.home / "local"), APPDATA=str(self.home / "roaming"),
                        PATH=os.pathsep.join([str(self.python.parent), os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")] if WIN else [str(self.python.parent), "/usr/bin", "/bin"]),
                        ATHENA_VAULT_ROOT=str(self.vault), ATHENA_SKIP_SYNTH="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")

    def kb(self, *args):
        r = subprocess.run([str(self.python), str(self.bin / "kb"), *args], cwd=self.vault, env=self.env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", timeout=600)
        return r.returncode, r.stdout + r.stderr

    def test_install_repair_and_the_first_file(self):
        if not _online():
            self.skipTest("PyPI doesn't answer: the installer can't be tried")
        first, second = self.tmp / "first.docx", self.tmp / "second.docx"
        _word_file(first)
        _word_file(second)
        rc, out = self.kb("add", str(first))
        self.assertTrue(rc != 0 and "No module named" in out, "a package must be missing before the install, or the test shows nothing\n" + out)

        rc, out = self.kb("doctor", "--fix")
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.home / ".athena/venv").is_dir(), "in the new home, nowhere else")
        rc, out = self.kb("doctor")
        self.assertEqual(rc, 0, out)

        rc, out = self.kb("add", str(second))
        self.assertEqual(rc, 0, out)
        self.assertTrue([p for p in (self.vault / "raw").rglob("*.md") if SENTENCE in p.read_text(encoding="utf-8")], "the file's text arrived nowhere\n" + out)
        self.assertTrue(list((self.vault / "wiki").rglob("second.md")), out)


if __name__ == "__main__":
    unittest.main()

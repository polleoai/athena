"""Athena's optional add-ons, by the real names of the packages they are.

Athena itself isn't installed with pip (PyPI holds only an empty placeholder under its
name), so `pip install <our name>[pdf]` would add nothing. Every
place that installs an add-on, or tells the user how, takes it from here. Versions are
exact, so a new release of one of them can't change an install by itself: the ones in
Athena's tests run with; pytesseract and faster-whisper, which we don't test, as of 2026-12-23.
tests/test_extras.py keeps our own name out of every install command.
"""
from __future__ import annotations

_ARCUS = "arcus-provider-runtime[html,pdf,office]==0.13.3"

EXTRAS = {
    "search": ["fastembed==0.8.0"],
    "pdf": [_ARCUS, "pymupdf4llm==1.27.2.3"],
    "ocr": ["pytesseract==0.3.13", "pillow==12.2.0"],
    "office": [_ARCUS],
    "export": ["matplotlib==3.10.8", "plotly==6.6.0"],
    "media": ["faster-whisper==1.2.1"],
    "graph": ["networkx==3.6.1"],
    "topics": ["bertopic==0.17.4"],
    "ner": ["spacy==3.8.13"],
}


def packages(*names: str) -> list[str]:
    """The packages of these add-ons, each once, in order."""
    return list(dict.fromkeys(p for n in names for p in EXTRAS[n]))


def pip_line(*names: str) -> str:
    """What a user types to add them. The quotes are for the shell: [ ] and = mean something there."""
    return "pip install " + " ".join(f'"{p}"' for p in packages(*names))

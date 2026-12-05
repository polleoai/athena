"""arcus#3 consumer check: a workbook whose sheet files aren't in declaration order.

Editors that reorder or delete sheets leave xl/worksheets/sheetN.xml numbered
differently from the order xl/workbook.xml declares; the name<->file mapping
is in xl/_rels/workbook.xml.rels. arcus paired names and files by position
(#3), so a sheet's name could label another sheet's text. Athena reads the
text (its `## <sheet>` sections) through bin/lib/arcus_file.py, not arcus's
locators; the first test checks what Athena gets: each sheet's heading sits
over that sheet's own cells, and no sheet's text is lost. With openpyxl
installed (the [office] extra Athena pins) that held before the fix too.

The second is #3's own repro: the stdlib tier, which runs when openpyxl is
absent or can't parse the file, labelled Alpha with Beta's text at 0.9.0
(checked 11-29: [{'sheet': 'Alpha', 'text': 'beta-cell-text'}, ...]).
"""
from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))

CT = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
      '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
      '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
      '</Types>')
RELS = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>')
# Declared order: Alpha, then Beta. Alpha lives in sheet2.xml, Beta in sheet1.xml.
WB = ('<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
      '<sheet name="Alpha" sheetId="2" r:id="rId2"/><sheet name="Beta" sheetId="1" r:id="rId1"/></sheets></workbook>')
WB_RELS = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
           '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
           '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
           '</Relationships>')


def sheet(text):
    return ('<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>{text}</t></is></c></row></sheetData></worksheet>')


def workbook(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("xl/workbook.xml", WB)
        z.writestr("xl/_rels/workbook.xml.rels", WB_RELS)
        z.writestr("xl/worksheets/sheet1.xml", sheet("beta-cell-text"))
        z.writestr("xl/worksheets/sheet2.xml", sheet("alpha-cell-text"))
    return path


def _arcus_from_source() -> bool:
    """True when arcus was installed from a source tree or bundle (pip writes
    direct_url.json), as scripts/loop-verify-pip.sh does; False for the PyPI pin."""
    try:
        from importlib.metadata import distribution
        return distribution("arcus-provider-runtime").read_text("direct_url.json") is not None
    except Exception:
        return False


class OfficeSheetOrder(unittest.TestCase):
    def test_each_sheet_heading_sits_over_its_own_cells(self):
        from arcus_file import _extract_via_arcus
        with tempfile.TemporaryDirectory() as td:
            out = _extract_via_arcus(workbook(Path(td) / "reordered.xlsx"), "xlsx")
        text = out["text"]
        self.assertIn("alpha-cell-text", text)
        self.assertIn("beta-cell-text", text)
        if "## Alpha" in text:  # the structured tier labels each sheet
            alpha = text[text.index("## Alpha"):]
            alpha = alpha.split("## Beta")[0] if "## Beta" in alpha else alpha
            self.assertIn("alpha-cell-text", alpha, text)
            self.assertNotIn("beta-cell-text", alpha, text)

    @unittest.skipUnless(_arcus_from_source(), "the PyPI arcus pin predates #3 (runs in a loop verify of the fix branch, "
                         "where arcus is installed from source; drop this skip when the pin carries #3)")
    def test_the_stdlib_sheet_labels_follow_the_workbook_relationships(self):
        from arcus.provider_runtime.providers._shared import file_extract as fe
        with tempfile.TemporaryDirectory() as td:
            units = fe._xlsx_units(str(workbook(Path(td) / "reordered.xlsx")))
        self.assertEqual({u["sheet"]: u["text"] for u in units},
                         {"Alpha": "alpha-cell-text", "Beta": "beta-cell-text"}, units)


if __name__ == "__main__":
    unittest.main()

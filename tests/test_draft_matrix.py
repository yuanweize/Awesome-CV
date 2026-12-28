import shutil
import tempfile
import unittest
from pathlib import Path

import fitz

from tools.draft_matrix import build_draft, file_sha256


class DraftMatrixTest(unittest.TestCase):
    def test_bad_prefix(self):
        with self.assertRaises(ValueError):
            build_draft(*(Path("missing") for _ in range(4)), prefix="../outside")

    @unittest.skipUnless(shutil.which("qpdf") and shutil.which("pdfinfo"), "requires qpdf and Poppler")
    def test_order_and_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs = []
            for name in ("cv", "letter", "portfolio"):
                path = root / f"{name}.pdf"
                with fitz.open() as pdf:
                    pdf.new_page().insert_text((30, 50), name)
                    pdf.save(path)
                inputs.append(path)
            dest = root / "draft"
            result = build_draft(*inputs, dest, "Example")
            self.assertEqual(result["status"], "draft")
            docs = result["documents"]
            self.assertEqual(len(docs), 7)
            for record in docs.values():
                path = dest / record["file"]
                self.assertEqual(record["sha256"], file_sha256(path))
                with fitz.open(path) as pdf:
                    self.assertEqual([p.get_text().strip() for p in pdf],
                                     ["letter" if p == "cover_letter" else p for p in record["parts"]])
            with self.assertRaises(FileExistsError):
                build_draft(*inputs, dest, "Example")
            inputs[-1].write_bytes(b"broken")
            with self.assertRaises(ValueError):
                build_draft(*inputs, root / "bad", "Example")
            self.assertFalse((root / "bad").exists())

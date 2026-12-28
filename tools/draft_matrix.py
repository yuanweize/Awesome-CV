#!/usr/bin/env python3
"""Package three reviewed PDF inputs as a local draft without changing application state."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/evidence-first-cv/scripts"))
from application_delivery_matrix import MATRIX, file_sha256, merge_pdfs, pdf_page_count, qpdf_check


def build_draft(cv: Path, cover_letter: Path, portfolio: Path, output: Path, prefix: str) -> dict:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", prefix):
        raise ValueError("use a short filename prefix with letters, digits, hyphens or underscores")
    if os.path.lexists(output):
        raise FileExistsError(output)
    sources = {"cv": cv, "portfolio": portfolio, "cover_letter": cover_letter}
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    records = {}
    singles = {}
    summary = ["# Draft for review", "", "Check the role, date and claims before sharing.",
               "No approval or submission has been recorded.", ""]
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / "draft"
        folder.mkdir(mode=0o700)
        for kind, label, parts in MATRIX:
            pdf = folder / f"{prefix}_{label}.pdf"
            if len(parts) == 1:
                source = sources[kind]
                if not source.is_file():
                    raise ValueError(f"missing PDF for {kind}")
                shutil.copyfile(source, pdf)
                singles[kind] = pdf
            else:
                merge_pdfs(tuple(singles[p].absolute() for p in parts), pdf.absolute())
            pdf.chmod(0o600)
            qpdf_check(pdf.absolute())
            count = pdf_page_count(pdf.absolute())
            if count < 1 or (len(parts) > 1 and count != sum(records[p]["pages"] for p in parts)):
                raise ValueError(f"unexpected page count for {kind}")
            records[kind] = dict(file=pdf.name, pages=count, parts=list(parts), sha256=file_sha256(pdf))
            summary.append(f"- [{label.replace('_', ' ')}]({pdf.name}) ({count} pp.)")
        manifest = {"status": "draft", "documents": records}
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        (folder / "README.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
        if os.path.lexists(output):
            raise FileExistsError(output)
        folder.rename(output)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cv", "cover-letter", "portfolio", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--prefix", required=True)
    build_draft(**vars(parser.parse_args()))

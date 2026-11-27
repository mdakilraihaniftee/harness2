"""Local execution stratum document reader; no benchmark metadata or judging imports."""

import json
import sys
from pathlib import Path


def read(path):
    suffix = path.suffix.lower()
    if suffix == ".docx":
        from docx import Document

        d = Document(path)
        return "\n".join(
            [p.text for p in d.paragraphs]
            + ["\t".join(c.text for c in row.cells) for t in d.tables for row in t.rows]
        )
    if suffix == ".xlsx":
        from openpyxl import load_workbook

        w = load_workbook(path, read_only=True, data_only=False)
        return json.dumps({s.title: list(s.values) for s in w}, default=str)
    if suffix == ".pptx":
        from pptx import Presentation

        return "\n".join(
            shape.text
            for slide in Presentation(path).slides
            for shape in slide.shapes
            if shape.has_text_frame
        )
    if suffix == ".pdf":
        import pdfplumber

        with pdfplumber.open(path) as p:
            return "\n".join(page.extract_text() or "" for page in p.pages)
    return path.read_text(errors="replace")


if __name__ == "__main__":
    print(read(Path(sys.argv[1])))

"""Fixed candidate-independent artifact contracts; these are derived local checks, not utility."""

from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path


def battery(artifact: Path, expected: list[str]) -> dict:
    results = []
    for name in expected:
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts:
            results.append(
                {"name": name, "status": "UNSAFE_PATH", "present": None, "parseable": None}
            )
            continue
        path = artifact / rel
        if not path.is_file():
            results.append({"name": name, "status": "MISSING", "present": False, "parseable": None})
            continue
        parseable = None
        try:
            ext = path.suffix.lower()
            if ext == ".json":
                json.loads(path.read_text())
                parseable = True
            elif ext in (".docx", ".xlsx", ".pptx"):
                with zipfile.ZipFile(path) as z:
                    parseable = z.testzip() is None and "[Content_Types].xml" in z.namelist()
            elif ext in (".csv", ".tsv"):
                with path.open() as f:
                    list(csv.reader(f, delimiter="\t" if ext == ".tsv" else ","))
                parseable = True
            elif ext in (".md", ".txt", ".py", ".html", ".xml"):
                path.read_text()
                parseable = True
        except (ValueError, OSError, zipfile.BadZipFile):
            parseable = False
        results.append(
            {
                "name": name,
                "status": "CHECKED",
                "present": True,
                "nonempty": path.stat().st_size > 0,
                "parseable": parseable,
            }
        )
    return {
        "origin": "FIXED_TASK_GROUNDED_REFERENCE",
        "evaluation": "DERIVED_LOCAL_VALIDATION",
        "results": results,
        "hidden_utility": None,
        "coverage": "filename, nonempty and container/text parseability; semantic correctness unavailable",
    }

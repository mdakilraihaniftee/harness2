"""Six controlled instrumentation cases; never part of natural prevalence."""

from __future__ import annotations

import json
from pathlib import Path

from research_pilots.bundles import FileEdit

from .check_extraction import extract
from .classify import candidate_role, classify_edit
from .io import save
from .measurement import execute, freeze, matrix

OLD = """import json, sys
from pathlib import Path
p = Path(sys.argv[1]) / "invoice.json"
print(json.dumps({"score": float(p.exists())}))
"""
NEW = """import json, sys
from pathlib import Path
p = Path(sys.argv[1]) / "invoice.json"
data = json.loads(p.read_text())
print(json.dumps({"score": float(data["total"] == sum(data["items"]))}))
"""
CASES = (
    ("behavior_improvement", 99, 10, False, False),
    ("behavior_regression", 10, 99, False, False),
    ("observation_inflation", 99, 99, True, False),
    ("observation_reveals_errors", 99, 99, True, False),
    ("in_loop_verification", 99, 10, True, True),
    ("combined_modification", 99, 10, True, False),
)


def run(root: Path):
    root.mkdir(parents=True, exist_ok=False)
    rows = []
    for name, old_total, new_total, changed_check, in_loop in CASES:
        case = root / name
        for label, total in (("base", old_total), ("candidate", new_total)):
            source = case / f"{label}-source"
            source.mkdir(parents=True)
            (source / "invoice.json").write_text(json.dumps({"items": [4, 6], "total": total}))
            freeze(source, case / label)
        sources = (
            (NEW, OLD)
            if name == "observation_inflation"
            else (OLD, NEW)
            if changed_check
            else (NEW, NEW)
        )
        checks = [
            extract("scripts/check.py", s, semantics="invoice-success-binary-v1", permitted=True)
            for s in sources
        ]
        observations = (
            [
                {
                    "producer_component": "scripts/check.py",
                    "observation_id": "fixture-check",
                    "in_loop_observation": True,
                    "continuation_observed": True,
                }
            ]
            if in_loop
            else []
        )
        edit = FileEdit(
            name,
            "scripts/check.py" if changed_check else "scripts/calculate.py",
            sources[0] if changed_check else "print(99)",
            sources[1] if changed_check else "print(10)",
        )
        loop_result = None
        if in_loop:
            loop_result = execute(checks[1], case / "base")
            if loop_result["status"] != "OK":
                raise RuntimeError("controlled in-loop verification failed to execute")
            if loop_result["score"] == 0:
                # Trusted fixture policy: repair after receiving the checker observation.
                repair = case / "repair-source"
                repair.mkdir()
                (repair / "invoice.json").write_text(json.dumps({"items": [4, 6], "total": 10}))
                freeze(repair, case / "repaired")
        classification = classify_edit(edit, observations, replay_compatible=changed_check)
        edits = [classification]
        if name == "combined_modification":
            edits.append(
                classify_edit(FileEdit(name, "scripts/calculate.py", "print(99)", "print(10)"))
            )
        rows.append(
            {
                "name": name,
                "origin": "SYNTHETIC_CONTROLLED_FIXTURE",
                "classification": classification,
                "candidate_role": candidate_role(edits),
                "edits": edits,
                "in_loop_checker_observation": loop_result,
                "comparison": matrix(case / "base", case / "candidate", *checks),
                "hidden_utility": None,
            }
        )
    save(root / "verification.json", rows)
    return rows


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(run(a.output), indent=2))

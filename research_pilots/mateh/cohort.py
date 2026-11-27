"""Preselect 20 JobBench and 20 LAB tasks using outcome-independent domain cycling."""

from __future__ import annotations

import argparse
import random
import re
from collections import defaultdict
from pathlib import Path

from harness2 import config
from harness2.benchmarks.tasks import discover
from research_pilots.offline_bench.task_inventory import _installed_revision

from .io import digest, load, save


def choose(tasks: dict[str, str], count: int, *, seed=20261120, benchmark=""):
    by_domain = defaultdict(list)
    for task in sorted(tasks):
        by_domain[tasks[task]].append(task)
    domains = sorted(by_domain)
    random.Random(f"mateh:{seed}:{benchmark}:domains").shuffle(domains)
    for domain in domains:
        random.Random(f"mateh:{seed}:{benchmark}:{domain}").shuffle(by_domain[domain])
    ordered = []
    for i in range(max(map(len, by_domain.values()), default=0)):
        ordered.extend(by_domain[d][i] for d in domains if i < len(by_domain[d]))
    if len(ordered) < count:
        raise ValueError(f"only {len(ordered)} installed {benchmark} tasks; require {count}")
    return ordered[:count], ordered[count:]


def prepare(count=20):
    from harness2.benchmarks.jobbench import JobBenchAdapter
    from harness2.benchmarks.lab import LabAdapter

    from .io import files

    rows, reserve, counts, revisions, unavailable, replacements = [], {}, {}, {}, [], []
    for bench, repo in (("jb", config.jb_repo()), ("lab", config.lab_repo())):
        inventory = discover(bench)
        selected, backup = choose(inventory, count, benchmark=bench)
        adapter = JobBenchAdapter() if bench == "jb" else LabAdapter()
        pending = list(selected)
        selected = []
        counts[bench] = len(inventory)
        revisions[bench] = _installed_revision(repo)
        while pending:
            task = pending.pop(0)
            prompt = adapter.task_prompt(task)
            source = adapter.task_files(task)
            source_hashes = files(source) if source else {}
            # Explicit external datasets cannot be fetched in the local-only network namespace.
            missing_external = "external dataset" in prompt.lower() and any(
                name.lower() not in {Path(p).name.lower() for p in source_hashes}
                for name in re.findall(r"[A-Za-z0-9_-]+\.csv", prompt)
            )
            if missing_external:
                unavailable.append(
                    {
                        "benchmark": bench,
                        "task_id": task,
                        "reason": "BENCHMARK_DEPENDENCY_UNAVAILABLE: explicit external dataset absent",
                    }
                )
                if not backup:
                    raise ValueError("not enough local-compatible replacements")
                substitute = backup.pop(0)
                replacements.append(
                    {"benchmark": bench, "unavailable": task, "replacement": substitute}
                )
                pending.append(substitute)
                continue
            selected.append(task)
            rows.append(
                {
                    "benchmark": bench,
                    "task_id": task,
                    "domain": inventory[task],
                    "benchmark_revision": revisions[bench],
                    "task_prompt_hash": digest(prompt),
                    "source_files_hash": digest(source_hashes),
                    "compatibility": "No explicit missing external dataset detected; runtime may expose dependencies",
                }
            )
        reserve[bench] = backup
    doc = {
        "schema_version": 1,
        "origin": "OFFICIAL_BENCHMARK_INPUTS",
        "selection_seed": 20261120,
        "selection_rule": "Seeded domain round robin; pre-execution dependency filter only",
        "seeds": [17, 23, 41],
        "tasks": rows,
        "installed_counts": counts,
        "installed_revisions": revisions,
        "replacement_order": reserve,
        "unavailable": unavailable,
        "replacements": replacements,
        "replacement_rule": "Record unavailable; consume next unused same-benchmark reserve, without outcome inspection",
        "target_task_seed_attempts": len(rows) * 3,
        "workbuddy": "Unavailable: no verified local-only container route; excluded",
    }
    doc["manifest_hash"] = digest(doc)
    return doc


def verify(doc):
    expected = doc["manifest_hash"]
    content = {k: v for k, v in doc.items() if k != "manifest_hash"}
    if digest(content) != expected:
        raise ValueError("manifest hash mismatch")
    keys = [(t["benchmark"], t["task_id"]) for t in doc["tasks"]]
    if len(set(keys)) != len(keys) or len(set(doc["seeds"])) != len(doc["seeds"]):
        raise ValueError("duplicate tasks/seeds")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--output", type=Path, default=Path("research_pilots/mateh/manifests/natural-v1.json")
    )
    p.add_argument("--per-benchmark", type=int, default=20)
    a = p.parse_args(argv)
    if a.output.exists():
        verify(load(a.output))
        print(f"existing immutable manifest: {a.output}")
        return
    doc = prepare(a.per_benchmark)
    save(a.output, doc)
    print(
        f"selected {len(doc['tasks'])} tasks / {doc['target_task_seed_attempts']} task-seeds: {a.output}"
    )


if __name__ == "__main__":
    main()

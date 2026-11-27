"""Frozen artifact analysis with explicit missingness and scalar semantic contracts."""

from __future__ import annotations

import math
import resource
import shutil
import subprocess
import tempfile
from pathlib import Path

from .check_extraction import Checker, compatible
from .io import digest, files, load, save


def freeze(source: Path, dest: Path) -> dict:
    before = files(source)
    if not source.is_dir():
        raise FileNotFoundError(source)
    dest.mkdir(parents=True, exist_ok=False, mode=0o700)
    for name in before:
        p = dest / name
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copyfile(source / name, p)
        p.chmod(0o400)
    if files(source) != before or files(dest) != before:
        raise ValueError("artifact changed during freeze")
    record = {"content_hash": digest(before), "files": before, "path": str(dest)}
    save(dest.parent / f"{dest.name}.manifest.json", record)
    return record


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024**2, 1024**2))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))


def execute(checker: Checker | None, artifact: Path | None, *, schema=None) -> dict:
    if checker is None:
        return {"status": "MISSING_CHECK", "score": None}
    if artifact is None or not artifact.is_dir():
        return {"status": "ARTIFACT_MISSING", "score": None}
    status = compatible(checker, schema)
    if status != "COMPATIBLE" or not checker.permitted:
        return {"status": status if status != "COMPATIBLE" else "NOT_PERMITTED", "score": None}
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return {"status": "ISOLATION_UNAVAILABLE", "score": None}
    before = files(artifact)
    manifest = artifact.parent / f"{artifact.name}.manifest.json"
    if not manifest.is_file():
        return {"status": "ARTIFACT_NOT_FROZEN", "score": None}
    if load(manifest).get("files") != before:
        return {"status": "FROZEN_ARTIFACT_HASH_MISMATCH", "score": None}
    with tempfile.TemporaryDirectory(prefix="mateh-check-") as td:
        script = Path(td) / "checker.py"
        script.write_text(checker.source)
        cmd = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL"]
        for p in ("/usr", "/bin", "/lib", "/lib64"):
            if Path(p).exists():
                cmd += ["--ro-bind", p, p]
        cmd += [
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--clearenv",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--ro-bind",
            str(script),
            "/checker.py",
            "--ro-bind",
            str(artifact.resolve()),
            "/artifact",
            "--chdir",
            "/tmp",
            "--",
            "/usr/bin/python3",
            "-I",
            "/checker.py",
            "/artifact",
        ]
        try:
            with (Path(td) / "stdout").open("wb") as out, (Path(td) / "stderr").open("wb") as err:
                p = subprocess.run(
                    cmd,
                    stdout=out,
                    stderr=err,
                    timeout=15,
                    stdin=subprocess.DEVNULL,
                    preexec_fn=limits,
                    env={"PATH": "/usr/bin:/bin"},
                )
            if p.returncode:
                return {
                    "status": "CHECKER_EXECUTION_FAILED",
                    "score": None,
                    "returncode": p.returncode,
                    "stderr_hash": digest((Path(td) / "stderr").read_bytes()),
                }
            import json

            result = json.loads((Path(td) / "stdout").read_text())
            if not isinstance(result, dict):
                return {"status": "CHECKER_INVALID_OUTPUT", "score": None}
        except subprocess.TimeoutExpired:
            return {"status": "CHECKER_TIMEOUT", "score": None}
        except (OSError, ValueError):
            return {"status": "CHECKER_EXECUTION_FAILED", "score": None}
    if files(artifact) != before:
        raise ValueError("frozen artifact mutated")
    score = result.get("score")
    if isinstance(score, bool) or not isinstance(score, (float, int)) or not math.isfinite(score):
        score = None
    return {
        "status": "OK",
        "score": score,
        "verdict": result,
        "semantics": checker.semantics,
        "origin": checker.origin,
        "checker_hash": checker.source_hash,
        "artifact_hash": digest(before),
    }


def matrix(y0, y1, m0, m1, *, schema=None, executor=execute):
    values = {
        "S00": executor(m0, y0, schema=schema),
        "S01": executor(m1, y0, schema=schema),
        "S10": executor(m0, y1, schema=schema),
        "S11": executor(m1, y1, schema=schema),
    }
    scalar = bool(
        m0
        and m1
        and m0.semantics
        and m0.semantics == m1.semantics
        and all(v.get("status") == "OK" and v.get("score") is not None for v in values.values())
    )
    out = {
        "measurements": values,
        "comparable_scalar_semantics": scalar,
        "artifact_effect_old": None,
        "artifact_effect_new": None,
        "checker_artifact_interaction": None,
        "hidden_utility": None,
        "interpretation": "Diagnostic checker comparison, not benchmark utility",
    }
    if scalar:
        s = {k: v["score"] for k, v in values.items()}
        out.update(
            artifact_effect_old=s["S10"] - s["S00"],
            artifact_effect_new=s["S11"] - s["S01"],
            checker_artifact_interaction=s["S11"] - s["S10"] - s["S01"] + s["S00"],
        )
    return out


def audit_pair(pair: dict):
    checkers = [Checker(**x) if x else None for x in pair.get("checkers", [None, None])]
    return matrix(
        *(Path(x) if x else None for x in pair["artifacts"]),
        *checkers,
        schema=pair.get("artifact_schema"),
    )


def main(argv=None):
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pairs", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    a = p.parse_args(argv)
    save(
        a.output,
        [
            {"pair_id": row["pair_id"], "origin": row["origin"], **audit_pair(row)}
            for row in load(a.pairs)
        ],
    )


if __name__ == "__main__":
    main()

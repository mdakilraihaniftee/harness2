"""Research-only local benchmark rollout adapter; native task and harness renderers retained.

The hard network fence replaces benchmark launchers that do not yet use the UDS gateway.
This is an explicitly separate local execution stratum, never an official benchmark score.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import replace
from pathlib import Path

from harness2 import config
from harness2.benchmarks.jobbench import JobBenchAdapter, _render_ctx, render_opencode_tree
from harness2.benchmarks.lab import LabAdapter
from harness2.core import tree as HT
from harness2.core.spec import ChannelSpec
from harness2.model_config import provider_environment
from harness2.substrate.opencode import render_events

from .io import files, save
from .measurement import freeze


def copy_inputs(src: Path, dst: Path):
    # Refuse symlinks rather than copying a hidden evaluator through one.
    files(src)
    shutil.copytree(src, dst)


class LocalBenchmarkAdapter:
    def __init__(self, benchmark, root, settings, models):
        self.original = (
            JobBenchAdapter(solver_spec=models.solver)
            if benchmark == "jb"
            else LabAdapter(solver_spec=models.solver, solver_effort="")
        )
        self.benchmark, self.root, self.settings, self.models = benchmark, root, settings, models
        self.substrate = self.original.substrate
        channel = ChannelSpec(
            "opencode",
            models.improver.runtime_id("opencode"),
            effort="",
            steps=settings.proposer_steps,
            timeout=settings.session_timeout + 30,
            model_spec=models.improver,
        )
        spec = replace(self.original.spec, allow_subagents=False)
        if settings.prompt_pack != "native":
            spec = replace(spec, prompts=replace(spec.prompts, prompt_pack=settings.prompt_pack))
        self.spec = replace(
            spec, runs_root=root / "runs", channels={"proposer": channel, "selector": channel}
        )
        self.rollouts = {}

    def __getattr__(self, name):
        return getattr(self.original, name)

    def prompts_for(self, task_id):
        p = self.original.prompts_for(task_id)
        return (
            replace(p, prompt_pack=self.settings.prompt_pack)
            if self.settings.prompt_pack != "native"
            else p
        )

    def base_harness(self):
        if self.benchmark == "lab":
            # Do not materialise base trees in the old shared results directory.
            self.original.spec = replace(self.original.spec, runs_root=self.root / "native_base")
        return self.original.base_harness()

    def execute(self, task_id, harness_dir, run_id, *, timeout=None):
        label = run_id.split("/")[-1]
        run = self.root / "executions" / label
        run.mkdir(parents=True, exist_ok=False, mode=0o700)
        ws = run / "workspace"
        hdir = harness_dir or self.base_harness()
        if self.benchmark == "jb":
            render_opencode_tree(hdir, ws, _render_ctx(self.domain_of(task_id)))
            copy_inputs(self.task_files(task_id), ws / "task_folder")
        else:
            ws.mkdir()
            code = (
                "from pathlib import Path; from opencode.render import render_tree; "
                "import sys; render_tree(Path(sys.argv[1]), Path(sys.argv[2]), skill_mode='native')"
            )
            subprocess.run(
                [str(config.LAB_PYTHON), "-c", code, str(ws), str(hdir)],
                cwd=config.lab_repo(),
                check=True,
                capture_output=True,
                env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(config.lab_repo())},
                timeout=120,
            )
            source = self.task_files(task_id)
            if source:
                copy_inputs(source, ws / "documents")
            # Container tools are unavailable in the empty network namespace. This reader uses
            # the already-installed document libraries inside that same sandbox for every arm.
            reader = Path(__file__).with_name("document_reader.py")
            shutil.copyfile(reader, ws / "scripts/read_doc.py")
        (ws / "output").mkdir(exist_ok=True)
        tools = {"task": False, "webfetch": False, "websearch": False}
        (ws / "opencode.json").write_text(
            json.dumps({"agent": {"build": {"steps": self.settings.solver_steps}}, "tools": tools})
        )
        prompt = (
            self.task_prompt(task_id) + f"\n\nWorkspace: {ws}\n"
            "Write requested deliverables in output/. Source files are in "
            + ("task_folder/." if self.benchmark == "jb" else "documents/.")
        )
        env = provider_environment(self.models.solver, os.environ)
        env["MATEH_DOCUMENT_TOOLS"] = "1"
        env["MATEH_SESSION_LABEL"] = label
        env["OPENCODE_PERMISSION"] = json.dumps(
            {"external_directory": {"*": "deny", f"{ws}/**": "allow"}}
        )
        cmd = [
            str(config.BUN),
            "run",
            "--cwd",
            str(config.OPENCODE_DIR / "packages/opencode"),
            "--conditions=browser",
            "src/index.ts",
            "run",
            prompt,
            "--dir",
            str(ws),
            "--model",
            self.models.solver.runtime_id("opencode"),
            "--format",
            "json",
        ]
        t0 = time.monotonic()
        with (run / "events.jsonl").open("w") as out, (run / "stderr.log").open("w") as err:
            p = subprocess.run(
                cmd,
                cwd=ws,
                env=env,
                stdout=out,
                stderr=err,
                stdin=subprocess.DEVNULL,
                timeout=timeout or (self.settings.session_timeout + 30),
            )
        snapshot = freeze(ws / "output", run / "output")
        save(
            run / "execution.json",
            {
                "run_id": run_id,
                "label": label,
                "exit_code": p.returncode,
                "runtime": time.monotonic() - t0,
                "artifact": snapshot,
                "cache_hit": False,
                "harness": HT.read_tree(self.substrate.surface(), hdir),
            },
        )
        runtime_errors = []
        for line in (run / "events.jsonl").read_text(errors="replace").splitlines():
            try:
                event = json.loads(line)
                if event.get("type") == "error":
                    runtime_errors.append(event.get("error"))
            except ValueError:
                continue
        if runtime_errors:
            save(run / "runtime_errors.json", runtime_errors)
        self.rollouts[label] = run
        if p.returncode:
            raise RuntimeError(f"CANDIDATE_EXECUTION_FAILED: rc={p.returncode}; retained at {run}")
        if not (run / "events.jsonl").stat().st_size:
            raise RuntimeError("MODEL_RUNTIME_ERROR: empty session")
        if runtime_errors and not files(run / "output"):
            raise RuntimeError(
                f"MODEL_RUNTIME_ERROR: session errors without artifacts; retained at {run}"
            )
        return run

    def delivered(self, run_dir):
        return bool(files(Path(run_dir) / "output"))

    def trajectory(self, run_dir, *, obs_trunc):
        return render_events(Path(run_dir) / "events.jsonl", obs_trunc=obs_trunc, max_chars=10**9)

    def deliverable_files(self, run_dir):
        # Reuse LAB's established extraction path for binary artifacts for both benchmarks.
        reader = self.original if self.benchmark == "lab" else LabAdapter()
        return reader.deliverable_files(Path(run_dir))

    def deliverable_text(self, run_dir):
        return "\n\n".join(
            f"----- FILE: {k} -----\n{v}" for k, v in self.deliverable_files(run_dir).items()
        )

    def deliverable_images(self, run_dir):
        return []

    def score(self, *args, **kwargs):
        raise RuntimeError("HIDDEN_EVALUATION_UNAVAILABLE: official judging disabled in collection")

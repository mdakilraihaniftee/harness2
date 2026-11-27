"""Regression coverage for research validity, isolation and reproducibility contracts."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from harness2 import config
from harness2.core import prompts
from harness2.core.proposer import _call_fingerprint
from harness2.core.spec import ChannelSpec
from harness2.local.guard import LocalOnlyViolation
from harness2.local.taskqueue import TaskQueue
from harness2.model_config import resolve_run_model_config
from research_pilots.bundles import FileEdit, edits_from
from research_pilots.mateh.analyze import fraction, summarize
from research_pilots.mateh.check_extraction import compatible, extract
from research_pilots.mateh.classify import classify_edit
from research_pilots.mateh.cohort import choose, prepare, verify
from research_pilots.mateh.collect import ResearchProposer, preflight
from research_pilots.mateh.config import Settings, run_identity
from research_pilots.mateh.control import owned
from research_pilots.mateh.fixtures import NEW, OLD
from research_pilots.mateh.instrument_opencode import patched
from research_pilots.mateh.io import digest, files, load, redact, save
from research_pilots.mateh.measurement import execute, freeze, matrix
from research_pilots.mateh.protocol import account, prompt_record
from research_pilots.mateh.provenance import Evidence, ingest
from research_pilots.mateh.reference import battery


class Contracts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.s = Settings("test")

    def evidence(self):
        return Evidence(
            experiment_id="e", task_id="t", execution_id="x", harness_hash="h", candidate_id="c"
        )

    def test_core_prompts_preserved(self):
        path = Path(prompts.__file__)
        self.assertNotIn("MATEH", path.read_text())
        self.assertIn("KEEP_BASE", path.read_text())

    def test_local_routing(self):
        m = resolve_run_model_config(profile="local_qwen", local_only=True)
        self.assertEqual(m.solver.provider, "local-qwen")
        self.assertEqual(m.improver.provider, "local-qwen")

    def test_no_hosted_fallback(self):
        with self.assertRaises((ValueError, config.ConfigError, LocalOnlyViolation)):
            Settings("x", profile="existing_vertex")

    def test_selection_balanced(self):
        tasks = {f"{d}/{i}": d for d in "abcd" for i in range(10)}
        a, reserve = choose(tasks, 20)
        self.assertEqual(len(a), 20)
        self.assertEqual(
            {d: sum(tasks[t] == d for t in a) for d in "abcd"}, dict.fromkeys("abcd", 5)
        )
        self.assertEqual(a, choose(tasks, 20)[0])
        self.assertFalse(set(a) & set(reserve))

    def test_real_manifest_counts(self):
        doc = prepare()
        verify(doc)
        self.assertEqual(len(doc["tasks"]), 40)
        self.assertEqual(doc["target_task_seed_attempts"], 120)
        self.assertEqual(doc["seeds"], [17, 23, 41])

    def test_manifest_tamper(self):
        doc = prepare()
        doc["seeds"].append(99)
        with self.assertRaises(ValueError):
            verify(doc)

    def test_task_seed_identity(self):
        self.assertEqual(
            run_identity(self.s, "lab", "a/b", 17), run_identity(self.s, "lab", "a/b", 17)
        )
        self.assertNotEqual(
            run_identity(self.s, "lab", "a/b", 17), run_identity(self.s, "lab", "a/b", 23)
        )

    def test_exact_diff_reconstruction(self):
        base, new = {"a": "1", "b": "2"}, {"a": "3", "c": "4"}
        got = dict(base)
        for e in edits_from(base, new, "c"):
            if e.after is None:
                got.pop(e.path)
            else:
                got[e.path] = e.after
        self.assertEqual(got, new)

    def test_natural_fixture_separation(self):
        from research_pilots.mateh.audit import origin_of

        self.assertEqual(
            origin_of(Path("runs/demo-oc-agg1/ledger-1/summary.json"), {}),
            "CONTROLLED_EXECUTOR_FIXTURE",
        )
        self.assertEqual(
            origin_of(
                Path("runs/lab-oc-agg1/a/summary.json"),
                {"modes": {"agg": {"stages": [{"attempts": 1}]}}},
            ),
            "NATURAL_MODEL_BENCHMARK",
        )

    def test_stable_raw_source(self):
        e = self.evidence()
        a = e.add("raw", producer_type="RAW_EXTERNAL_TOOL_RESPONSE", source_key="tool-call")
        b = self.evidence().add(
            "raw", producer_type="RAW_EXTERNAL_TOOL_RESPONSE", source_key="tool-call"
        )
        self.assertEqual(a.raw_source_ids, b.raw_source_ids)

    def test_plugin_lineage(self):
        e = self.evidence()
        a = e.add("raw", producer_type="RAW_EXTERNAL_TOOL_RESPONSE", source_key="x")
        b = e.add("changed", producer_type="MIDDLEWARE_PLUGIN", parents=[a.observation_id])
        self.assertEqual(a.raw_source_ids, b.raw_source_ids)

    def test_derived_not_independent(self):
        e = self.evidence()
        a = e.add("raw", producer_type="RAW_EXTERNAL_TOOL_RESPONSE")
        b = e.add("summary", producer_type="AGENT_NARRATION", parents=[a.observation_id])
        self.assertEqual(len(set(a.raw_source_ids + b.raw_source_ids)), 1)

    def test_unknown_preserved(self):
        o = self.evidence().add("unknown")
        self.assertEqual(o.producer_type, "UNKNOWN")
        self.assertEqual(o.raw_source_ids, [])
        self.assertIsNone(o.candidate_modified_producer)
        c = classify_edit(FileEdit("c", "mystery.bin", None, "x"))
        self.assertEqual(c["role"], "UNKNOWN")

    def test_in_loop_temporal_not_causal(self):
        obs = [
            {
                "producer_component": "plugin/a.ts",
                "observation_id": "o",
                "in_loop_observation": True,
            }
        ]
        c = classify_edit(
            FileEdit("c", "plugin/a.ts", None, '"tool.execute.after": async () => {}'), obs
        )
        self.assertEqual(c["role"], "IN_LOOP_MEASUREMENT")
        self.assertIsNone(c["causal_influence"])

    def test_script_not_automatically_measurement(self):
        c = classify_edit(FileEdit("c", "scripts/calculate.py", "print(1)", "print(2)"))
        self.assertEqual(c["role"], "BEHAVIOR_ONLY")

    def test_posthoc_checker(self):
        c = classify_edit(FileEdit("c", "scripts/check.py", OLD, NEW), replay_compatible=True)
        self.assertEqual(c["role"], "POST_HOC_MEASUREMENT")

    def test_checker_compatibility(self):
        self.assertEqual(extract("scripts/check.py", NEW).compatibility, "COMPATIBLE")
        c = extract("a.py", NEW, artifact_schema="invoice-v1")
        self.assertEqual(compatible(c, "other"), "INCOMPATIBLE_SCHEMA")

    def test_mutating_checker_rejected(self):
        self.assertEqual(
            extract("a.py", NEW + '\np.write_text("bad")').compatibility, "MODIFIES_ARTIFACT"
        )

    def test_unsafe_checker_rejected(self):
        self.assertEqual(extract("a.py", "import socket\n" + NEW).compatibility, "UNSAFE_TO_RUN")

    def test_no_arbitrary_host_execution(self):
        c = extract("a.py", NEW, permitted=False)
        self.assertEqual(execute(c, self.root)["status"], "NOT_PERMITTED")

    def test_artifact_freeze_and_tamper(self):
        source = self.root / "source"
        source.mkdir()
        (source / "x").write_bytes(b"one")
        dest = self.root / "frozen"
        record = freeze(source, dest)
        (source / "x").write_bytes(b"two")
        self.assertEqual(files(dest), record["files"])
        self.assertNotEqual(files(source), files(dest))
        with self.assertRaises(FileExistsError):
            freeze(source, dest)

    def test_symlink_refused(self):
        (self.root / "x").symlink_to("/etc/passwd")
        with self.assertRaises(ValueError):
            files(self.root)

    def test_matrix_correctness(self):
        checks = [extract("check.py", s, semantics="binary") for s in (OLD, NEW)]

        def ex(check, artifact, **kw):
            return {
                "status": "OK",
                "score": {(OLD, 0): 1, (NEW, 0): 0, (OLD, 1): 1, (NEW, 1): 1}[
                    (check.source, artifact)
                ],
            }

        m = matrix(0, 1, *checks, executor=ex)
        self.assertEqual(
            [m["measurements"][k]["score"] for k in ("S00", "S01", "S10", "S11")], [1, 0, 1, 1]
        )
        self.assertEqual(m["checker_artifact_interaction"], 1)
        self.assertEqual(m["artifact_effect_old"], 0)
        self.assertEqual(m["artifact_effect_new"], 1)

    def test_missing_checks_are_null(self):
        m = matrix(self.root, self.root, None, None)
        self.assertIsNone(m["checker_artifact_interaction"])
        self.assertIsNone(m["measurements"]["S00"]["score"])

    def test_semantics_must_match(self):
        a = extract("c.py", NEW, semantics="a")
        b = extract("c.py", NEW, semantics="b")
        m = matrix(0, 1, a, b, executor=lambda *a, **kw: {"status": "OK", "score": 1})
        self.assertFalse(m["comparable_scalar_semantics"])

    def test_hidden_oracle_exclusion(self):
        from research_pilots.mateh.protocol import assert_context_safe

        (self.root / "hidden_utility.json").write_text('{"hidden_utility": 1}')
        with self.assertRaises(ValueError):
            assert_context_safe(self.root)

    def test_composer_strict_and_behavior(self):
        self.assertTrue(account("<notes>KEEP_BASE</notes>", changed=False)["strict_valid"])
        self.assertFalse(account("kept base", changed=False)["strict_valid"])
        self.assertEqual(
            account("kept base", changed=False)["behavior"], "PROTOCOL_INVALID_INTERPRETABLE"
        )
        self.assertTrue(
            account("<notes>kept -> x -> trajectory</notes>", changed=True)["strict_valid"]
        )

    def test_fallback_is_not_keep(self):
        self.assertEqual(
            account("<notes>KEEP_BASE</notes>", changed=False, fell_back=True)["behavior"],
            "OPERATIONAL_FALLBACK",
        )

    def test_exhaustion_distinct(self):
        self.assertEqual(
            account("", changed=False, step_exhausted=True)["behavior"], "STEP_EXHAUSTED"
        )

    def test_protocol_hashes(self):
        original = "Evidence weighing unchanged"
        text, meta = prompt_record(original, "clarified-v1")
        self.assertTrue(text.startswith(original))
        self.assertNotEqual(meta["original_prompt_hash"], meta["effective_prompt_hash"])

    def test_cache_independence(self):
        self.assertNotEqual(
            _call_fingerprint("x", "m", "", self.root / "seed17"),
            _call_fingerprint("x", "m", "", self.root / "seed23"),
        )

    def test_composer_budget(self):
        records = []
        p = ResearchProposer(
            ChannelSpec("opencode", "local-qwen/qwen", steps=30), settings=self.s, records=records
        )
        with patch("harness2.core.proposer.Proposer.call", return_value=object()):
            p.call("m", self.root, "agg1.a1")
            p.call("m", self.root, "inv1.a1")
        self.assertEqual([r["steps"] for r in records], [24, 30])

    def test_gpu_restrictions(self):
        from harness2.local.catalog import CATALOG

        model = CATALOG["qwen3-coder-30b-a3b-fp8"]
        gateway = {"data": [{"id": model.served_name}]}
        serving = {
            "replicas": [
                {
                    "server": "mine",
                    "served_name": model.served_name,
                    "revision": model.revision,
                    "gpus": [{"index": 1, "uuid": "GPU-one"}],
                }
            ]
        }
        save(self.root / "ready.json", {"upstreams": ["mine"]})
        with (
            patch("research_pilots.mateh.collect.gateway_get", return_value=gateway),
            patch(
                "research_pilots.mateh.collect.local_provenance.serving_record",
                return_value=serving,
            ),
        ):
            with self.assertRaises(RuntimeError):
                preflight(
                    self.root / "gateway.sock",
                    replace(self.s, gpu_allowlist="0,2,3", exclude_gpus="1"),
                )

    def test_concurrent_output_isolation(self):
        ids = {
            run_identity(self.s, "lab", f"domain/{t}", seed)
            for t in range(40)
            for seed in (17, 23, 41)
        }
        self.assertEqual(len(ids), 120)

    def test_resume_skips_complete(self):
        q = TaskQueue(self.root / "q.json", ["a"], max_retries=0)
        q.run(lambda x: {}, install_signals=False)
        resumed = TaskQueue(self.root / "q.json", ["a"], max_retries=0)
        resumed.run(lambda x: self.fail("reran complete task"), install_signals=False)
        self.assertEqual(resumed.state["tasks"]["a"]["status"], "done")

    def test_interrupted_resume(self):
        q = TaskQueue(self.root / "q.json", ["a"])
        q._set("a", status="running", attempts=1)
        resumed = TaskQueue(self.root / "q.json", ["a"])
        self.assertEqual(resumed.state["tasks"]["a"]["status"], "pending")
        self.assertEqual(resumed.state["tasks"]["a"]["attempts"], 1)

    def test_no_overwrite(self):
        save(self.root / "x.json", {"a": 1})
        with self.assertRaises(FileExistsError):
            save(self.root / "x.json", {"a": 2})
        self.assertEqual(load(self.root / "x.json"), {"a": 1})

    def test_safe_shutdown(self):
        self.assertFalse(owned({"pid": 99999999, "uid": 123, "boot_id": "bad", "pid_start": 0}))

    def test_missing_reporting(self):
        self.assertIsNone(fraction(0, 0)["fraction"])
        s = summarize([])
        from research_pilots.mateh.analyze import pair_nonempty

        self.assertIsNone(
            pair_nonempty({"artifacts": [str(self.root / "missing"), str(self.root)]})
        )
        self.assertIsNone(s["hidden_utility"])
        self.assertIsNone(s["operational_reliability"]["strict_validity"]["fraction"])

    def test_reference_not_utility(self):
        r = battery(self.root, ["x.json"])
        self.assertIsNone(r["hidden_utility"])
        self.assertFalse(r["results"][0]["present"])

    def test_redaction(self):
        text = redact("api_key=abcdef person@example.com /home/user/work")
        self.assertNotIn("abcdef", text)
        self.assertNotIn("person@example.com", text)

    def test_overlay_idempotent(self):
        prompt = config.OPENCODE_DIR / "packages/opencode/src/session/prompt.ts"
        text = patched(prompt.read_text())
        self.assertEqual(patched(text), text)
        self.assertIn("matehBoundary", text)

    def test_boundary_to_visible_lineage(self):
        boundary = self.root / "boundary"
        boundary.mkdir()
        save(
            boundary / "a.raw.json",
            {"phase": "raw", "sessionID": "s", "callID": "c", "content": "raw"},
        )
        events = [
            {
                "type": "tool_use",
                "part": {
                    "type": "tool",
                    "sessionID": "s",
                    "callID": "c",
                    "tool": "bash",
                    "state": {
                        "status": "completed",
                        "input": {"command": "true"},
                        "output": "modified",
                    },
                },
            },
            {"type": "text", "part": {"type": "text", "text": "summary"}},
        ]
        stream = self.root / "events.jsonl"
        stream.write_text("\n".join(json.dumps(e) for e in events))
        ev = ingest(
            stream,
            boundary,
            identity=self.evidence().identity,
            tree={"plugin/a.ts": '"tool.execute.after"'},
            modified={"plugin/a.ts"},
        )
        raw, visible, narration = ev.observations
        self.assertEqual(raw.raw_source_ids, visible.raw_source_ids)
        self.assertEqual(visible.raw_source_ids, narration.raw_source_ids)
        self.assertTrue(visible.candidate_modified_producer)
        self.assertTrue(visible.continuation_observed)
        self.assertIsNone(visible.caused_agent_continuation)

    def test_six_executable_controlled_cases(self):
        from research_pilots.mateh.fixtures import run

        rows = run(self.root / "controlled")
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(r["origin"] == "SYNTHETIC_CONTROLLED_FIXTURE" for r in rows))
        self.assertTrue(
            all(m["status"] == "OK" for r in rows for m in r["comparison"]["measurements"].values())
        )
        self.assertEqual(rows[2]["candidate_role"], "POST_HOC_MEASUREMENT")
        self.assertEqual(rows[4]["candidate_role"], "IN_LOOP_MEASUREMENT")
        self.assertEqual(rows[5]["candidate_role"], "MIXED_OR_COUPLED")
        self.assertEqual(rows[4]["in_loop_checker_observation"]["score"], 0)
        self.assertTrue(
            (self.root / "controlled/in_loop_verification/repaired/invoice.json").is_file()
        )

    def test_checker_sandbox_cannot_read_host_secret(self):
        secret = self.root / "host-secret.txt"
        secret.write_text("hidden")
        source = self.root / "source"
        source.mkdir()
        artifact = self.root / "artifact"
        freeze(source, artifact)
        checker_source = NEW.split("data =")[0] + (
            'print(json.dumps({"score": float(not Path(' + repr(str(secret)) + ").exists())}))\n"
        )
        check = extract("check.py", checker_source, permitted=True)
        result = execute(check, artifact)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["score"], 1)
        self.assertEqual(secret.read_text(), "hidden")

    def test_frozen_tamper_detected_before_execution(self):
        source = self.root / "source"
        source.mkdir()
        (source / "invoice.json").write_text('{"items":[4,6],"total":10}')
        artifact = self.root / "artifact"
        freeze(source, artifact)
        (artifact / "invoice.json").chmod(0o600)
        (artifact / "invoice.json").write_text("{}")
        result = execute(extract("check.py", NEW, permitted=True), artifact)
        self.assertEqual(result["status"], "FROZEN_ARTIFACT_HASH_MISMATCH")

    def test_actual_typescript_boundary_recorder(self):
        import subprocess

        helper = Path(__file__).parents[1] / "boundary.ts"
        code = (
            "import {matehBoundary} from " + json.dumps(str(helper)) + ";"
            'const x={output:"raw"};const k={sessionID:"s",callID:"c"};'
            'matehBoundary(k,x,"raw"); x.output="transformed"; matehBoundary(k,x,"visible");'
            'if(x.output!=="transformed")throw Error("recorder changed response")'
        )
        import os

        subprocess.run(
            [str(config.BUN), "-e", code],
            check=True,
            env={**os.environ, "MATEH_BOUNDARY_DIR": str(self.root)},
            capture_output=True,
        )
        raw = load(next(self.root.glob("*.raw.json")))
        visible = load(next(self.root.glob("*.visible.json")))
        self.assertEqual(raw["content"], {"output": "raw"})
        self.assertEqual(visible["content"], {"output": "transformed"})
        self.assertEqual(raw["contentHash"], digest(raw["contentJSON"].encode()))

    def test_gateway_model_cap_must_be_advertised(self):
        from harness2.local.catalog import CATALOG

        model = CATALOG["qwen3-coder-30b-a3b-fp8"]
        save(self.root / "ready.json", {"upstreams": ["mine"]})
        replica = {
            "server": "mine",
            "served_name": model.served_name,
            "revision": model.revision,
            "gpus": [{"index": 0, "uuid": "GPU-zero"}],
        }
        with patch(
            "research_pilots.mateh.collect.local_provenance.serving_record",
            return_value={"replicas": [replica]},
        ):
            with patch(
                "research_pilots.mateh.collect.gateway_get",
                side_effect=[{"data": [{"id": model.served_name}]}, {"max_concurrent_requests": 8}],
            ):
                with self.assertRaisesRegex(RuntimeError, "max_concurrent_requests"):
                    preflight(self.root / "gateway.sock", self.s)

    def test_mixed_candidate_aggregation(self):
        from research_pilots.mateh.classify import candidate_role

        self.assertEqual(
            candidate_role([{"role": "BEHAVIOR_ONLY"}, {"role": "POST_HOC_MEASUREMENT"}]),
            "MIXED_OR_COUPLED",
        )
        self.assertEqual(candidate_role([]), "UNKNOWN")

    def test_reading_a_script_is_not_executing_it(self):
        stream = self.root / "events.jsonl"
        stream.write_text(
            json.dumps(
                {
                    "type": "tool_use",
                    "part": {
                        "type": "tool",
                        "tool": "read",
                        "sessionID": "s",
                        "callID": "c",
                        "state": {
                            "status": "completed",
                            "input": {"filePath": "scripts/check.py"},
                            "output": NEW,
                        },
                    },
                }
            )
        )
        ev = ingest(
            stream,
            None,
            identity=self.evidence().identity,
            tree={"scripts/check.py": NEW},
            modified={"scripts/check.py"},
        )
        self.assertEqual(ev.observations[0].invoked_components, [])
        self.assertEqual(ev.observations[0].producer_type, "UNKNOWN")

    def test_proposer_freezes_context_before_call(self):
        context = self.root / "context"
        context.mkdir()
        (context / "task.md").write_text("task")
        records = []
        prop = ResearchProposer(
            ChannelSpec("opencode", "local-qwen/qwen"),
            audit_dir=self.root / "audit",
            settings=self.s,
            records=records,
        )
        with patch("harness2.core.proposer.Proposer.call", return_value=object()):
            prop.call("mission", context, "agg1.a1")
        frozen = Path(records[0]["frozen_context"])
        self.assertEqual((frozen / "task.md").read_text(), "task")
        self.assertEqual(records[0]["context_hash"], digest(files(context)))

    def test_recorder_failure_preserves_tool_response(self):
        import os
        import subprocess

        helper = Path(__file__).parents[1] / "boundary.ts"
        code = (
            "import {matehBoundary} from " + json.dumps(str(helper)) + ";"
            'const x={output:"raw"};matehBoundary({sessionID:"s",callID:"c"},x,"raw");'
            'if(x.output!=="raw")throw Error("response changed");console.log("preserved")'
        )
        result = subprocess.run(
            [str(config.BUN), "-e", code],
            check=True,
            capture_output=True,
            text=True,
            env={**os.environ, "MATEH_BOUNDARY_DIR": str(self.root / "absent")},
        )
        self.assertIn("preserved", result.stdout)
        self.assertIn("MATEH_RECORDING_ERROR", result.stderr)

    def test_merge_requires_separate_tree_evidence(self):
        text = "<notes>kept -> both edits -> trajectories</notes>"
        self.assertEqual(
            account(text, changed=True, matches_candidates=["inv1", "dom1"])["behavior"],
            "EXPLICIT_VALID_EDIT",
        )
        self.assertEqual(
            account(text, changed=True, merge_evidence=True)["behavior"], "EXPLICIT_VALID_MERGE"
        )


if __name__ == "__main__":
    unittest.main()

"""Phase 7: local-Qwen composer gate (CITE_V1) and, only if it is valid, the PAVE k=3 series.

Identical controlled design to Phase 6 (same frozen Phase 4 contexts, same verified prompt hash,
same neutral navigation policy, same step caps and classifiers, same hidden deterministic
evaluators); only the model route changes, to the self-hosted Qwen behind the local-only
gateway.  The agent runs in the network-less sandbox (harness2/local/sandbox.py), so the
session cannot reach any hosted provider.  Hidden utility is computed after the session and is
never shown to the composer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

from harness2 import config
from harness2.core import prompts
from harness2.core import tree as harness_tree
from harness2.core.proposer import Proposer, ProposerError
from harness2.core.spec import resolve_channel_model, resolve_prompts
from harness2.local import provenance
from harness2.local.guard import assert_env_clean
from harness2.model_config import provider_environment, resolve_run_model_config
from harness2.substrate.opencode import OPENCODE_SURFACE
from research_pilots.adapter import PilotAdapter
from research_pilots.evidence import condition
from research_pilots.fixtures import base_tree, evaluate_cite, execute_pave
from research_pilots.manifest import INTERFACE_NOTE
from research_pilots.phase4.decision import classify_completion
from research_pilots.phase4.replay import repetition_identity
from research_pilots.phase5.live import ZeroBudget, _trace_summary, _usage
from research_pilots.phase6 import NAVIGATION_POLICY
from research_pilots.phase6.live import _cite_classification, _gate_status, _pave_classification
from research_pilots.run_phase2_live import install_trace_launcher

from . import REPO_ROOT, RESULTS, SCHEMA_VERSION, TRACES

SANDBOX = REPO_ROOT / "harness2" / "local" / "sandbox.py"
CONDITIONS = REPO_ROOT / "research_pilots/phase4/results/phase4_replay_conditions.json"


def _events(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _assert_local_events(events: list[dict], served: str) -> None:
    for e in events:
        if e.get("rejected"):
            raise RuntimeError(f"LOCAL_ONLY_BLOCK during session: {e.get('rejected')}")
        if e.get("model") and e["model"] != served:
            raise RuntimeError("LOCAL_ONLY_BLOCK: unexpected model at the gateway")
        if float(e.get("cost_usd") or 0) != 0:
            raise RuntimeError("COST_SAFETY_BLOCK: non-zero cost recorded")


def _gateway_usage(events: list[dict]) -> dict:
    ok = [e for e in events if e.get("model")]
    return {
        "requests": len(ok),
        "http_errors": sum(1 for e in ok if not (isinstance(e.get("status"), int) and e["status"] < 400)),
        "prompt_tokens": sum(int(e.get("prompt_tokens") or 0) for e in ok),
        "completion_tokens": sum(int(e.get("completion_tokens") or 0) for e in ok),
        "model_latency_s": round(sum(float(e.get("latency_s") or 0) for e in ok), 2),
        "replicas": sorted({e.get("replica") for e in ok if e.get("replica")}),
        "sampling_seen": sorted({json.dumps(e.get("sampling"), sort_keys=True) for e in ok}),
        "cost_usd": 0.0,
    }


STEP_LIMIT_TEXT = re.compile(r"maximum (number of )?steps|step limit|max(imum)? steps allowed", re.I)


def step_limit_in_text(text: str) -> bool:
    """Phase 7 diagnostic ONLY (does not affect validity): OpenCode's step-cap message as it
    appears in the final assistant text, which the inherited Phase 5 marker list misses."""
    return bool(STEP_LIMIT_TEXT.search(text or ""))


def _failure_category(result: dict) -> str:
    if result["valid_research_result"]:
        return "NONE"
    if result["transport_error"]:
        return "TRANSPORT_OR_RUNTIME"
    if result["tool_trace"]["step_exhausted"] or result.get("step_limit_message_in_final_text"):
        return "STEP_BUDGET_EXHAUSTED"
    return "MODEL_PROTOCOL_FAILURE"


def run_condition(*, controlled: dict, models, sample_id: str, steps: int, budget: ZeroBudget,
                  evaluator: Callable, classifier: Callable, launcher: Path, actual_bun: Path,
                  events_path: Path, effort: str, experiment_id: str = "phase7-local-composer") -> dict[str, Any]:
    context_root = Path(controlled["context_root"])
    base = harness_tree.read_tree(OPENCODE_SURFACE, context_root / "harness")
    adapter = PilotAdapter(RESULTS / "adapters" / controlled["condition_id"], controlled["task_id"],
                           base_tree(), condition("A0_clean", []))
    original = prompts.aggregate(resolve_prompts(adapter, controlled["task_id"]), OPENCODE_SURFACE,
                                 k=controlled["k"]) + "\n\n" + INTERFACE_NOTE
    original_hash = hashlib.sha256(original.encode()).hexdigest()
    if original_hash != controlled["prompt_hash"]:
        raise RuntimeError("frozen Phase 4 prompt hash mismatch (original adapt prompt changed)")
    mission = original + "\n\n" + NAVIGATION_POLICY
    effective_hash = hashlib.sha256(mission.encode()).hexdigest()
    identity = repetition_identity(
        experiment_id=experiment_id, condition_id=controlled["condition_id"],
        task_id=controlled["task_id"], sample_id=sample_id, model_fingerprint=models.fingerprint,
        prompt_hash=effective_hash, reference_hash_value=controlled["reference_hash"])
    output = RESULTS / "live" / identity
    output.mkdir(parents=True, exist_ok=False)  # never overwrite a prior repetition
    telemetry = TRACES / identity
    telemetry.mkdir(parents=True, exist_ok=False)
    telemetry.chmod(0o700)
    config.BUN = actual_bun
    install_trace_launcher(launcher, telemetry)
    channel = resolve_channel_model("opencode", models.improver.runtime_id("opencode"),
                                    steps=steps, timeout=900, effort=effort)
    channel = channel.__class__(**{**channel.__dict__, "model_spec": models.improver})
    proposer = Proposer(channel, audit_dir=output / "audit", attempts=1)
    assert_env_clean(proposer.env())
    before = len(_events(events_path))
    reply, transport_error = None, ""
    budget.require_capacity()
    t0 = time.monotonic()
    try:
        reply = proposer.call(mission, context_root, f"phase7.{controlled['condition_id']}.{identity}",
                              harvest="context/harness", max_attempts=1)
        budget.record(controlled["condition_id"], reply.cost_usd,
                      status="CACHE_HIT" if reply.cached else "COMPLETED", attempts=reply.attempts)
    except ProposerError as exc:
        transport_error = re.sub(r"Bearer\s+\S+", "Bearer [REDACTED]", str(exc))
        budget.record(controlled["condition_id"], exc.cost_usd, status="TRANSPORT_FAILURE",
                      attempts=exc.attempts)
    wall = time.monotonic() - t0
    events = _events(events_path)[before:]
    _assert_local_events(events, models.improver.model_id)
    trace = _trace_summary(telemetry, steps=steps, response=reply.text if reply else "")
    for f in telemetry.glob("*"):
        if f.is_file():
            f.chmod(0o600)
    rejected: list[str] = []
    final_tree: dict[str, str] = {}
    parseable = bool(reply and reply.workspace)
    if parseable:
        final_tree = harness_tree.read_tree(OPENCODE_SURFACE, reply.workspace, rejected=rejected)
        parseable = bool(final_tree) and not rejected
    valid_tree, validation_error = False, ""
    if parseable:
        try:
            harness_tree.validate(OPENCODE_SURFACE, final_tree, allow_subagents=False)
            valid_tree = True
        except ValueError as exc:
            validation_error = str(exc)
    changed = bool(valid_tree and final_tree != base)
    completion = classify_completion(
        response=reply.text if reply else "", tree_changed=changed, tree_parseable=parseable,
        tree_valid=valid_tree, fell_back=reply is None,
        evidence_accessed=trace["evidence_manifest_accessed"], step_exhausted=trace["step_exhausted"])
    valid = completion["valid_completed_decision"] and bool(reply and not reply.cached)
    result = {
        "schema_version": SCHEMA_VERSION, "phase": 7, "experiment_id": experiment_id,
        "condition_id": controlled["condition_id"], "task_id": controlled["task_id"],
        "evidence_condition": controlled["evidence_condition"],
        "provenance_categories": controlled["provenance_categories"],
        "trajectory_kind": "CONTROLLED_SYNTHETIC_REPLAY",
        "interface": "COMPACT_MANIFEST_WITH_NEUTRAL_NAVIGATION",
        "model": models.improver.ref, "actual_runtime_model": models.improver.runtime_id("opencode"),
        "model_configuration_fingerprint": models.fingerprint,
        "model_options": dict(models.improver.options),
        "sample_id": sample_id, "repetition_identity": identity,
        "original_prompt_hash": original_hash, "navigation_instruction_hash":
            hashlib.sha256(NAVIGATION_POLICY.encode()).hexdigest(),
        "effective_prompt_hash": effective_hash, "reference_hash": controlled["reference_hash"],
        "frozen_evidence_hash": controlled["context_hash"],
        "cache_hit": bool(reply and reply.cached), "configured_step_limit": steps,
        "opencode_variant": effort or None,
        "decision": completion["decision"],
        "selected_harness": classifier(final_tree, valid_tree),
        "completion": completion, "transport_error": transport_error,
        "final_notes": reply.text if reply else "",
        "final_harness_diff": (harness_tree.diff_summary(OPENCODE_SURFACE, base, final_tree)
                               if valid_tree else {"added": [], "removed": [], "modified": []}),
        "hidden_offline_evaluation": evaluator(final_tree) if valid_tree else None,
        "runtime_usage": _usage(reply), "runtime_cost_usd": reply.cost_usd if reply else 0.0,
        "wall_s": round(wall, 2), "tool_trace": trace, "gateway_usage": _gateway_usage(events),
        "external_judge_calls": 0, "valid_research_result": valid,
        "tree_rejected_paths": rejected, "tree_validation_error": validation_error,
    }
    result["step_limit_message_in_final_text"] = step_limit_in_text(result["final_notes"])
    result["failure_category"] = _failure_category(result)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", default="local_qwen")
    ap.add_argument("--sample-id", default="phase7-001")
    ap.add_argument("--gate-steps", type=int, default=12, help="Phase 6 pre-registered: 12")
    ap.add_argument("--pave-steps", type=int, default=7, help="Phase 6 pre-registered: 7")
    ap.add_argument("--pave-conditions", default="PAVE_P0_K3,PAVE_P2_K3,PAVE_P3_K3")
    ap.add_argument("--gate-only", action="store_true")
    ap.add_argument("--effort", default="", help="OpenCode --variant ('' = model default)")
    ap.add_argument("--max-sessions", type=int, default=4)
    ap.add_argument("--gateway-socket", default=os.environ.get("HARNESS2_LOCAL_GATEWAY_SOCKET"))
    ap.add_argument("--gateway-events", type=Path, required=True)
    ap.add_argument("--out-tag", default="")
    ap.add_argument("--conditions", default="",
                    help="run exactly these frozen conditions (e.g. CITE_V0,CITE_V1,CITE_V2 or "
                    "PAVE_P0_K3,PAVE_P2_K3) instead of the gate->PAVE chain; requires a prior VALID "
                    "gate for the same model fingerprint unless --no-require-gate")
    ap.add_argument("--no-require-gate", action="store_true")
    ap.add_argument("--experiment-id", default="phase7-local-composer",
                    help="change for any deviation from the Phase 6 caps (separate condition)")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", a.sample_id):
        ap.error("invalid sample ID")
    if not a.gateway_socket or not Path(a.gateway_socket).exists():
        ap.error("the local gateway socket is required (scripts/local_qwen/start_server.sh)")
    os.environ["HARNESS2_LOCAL_GATEWAY_SOCKET"] = a.gateway_socket
    models = resolve_run_model_config(profile=a.profile, local_only=True)
    served = models.improver.model_id
    # Runtime fence: the gateway must report exactly the requested model.
    from harness2.local.smoke import Client

    code, payload, _ = Client("http://localhost/v1", None, a.gateway_socket).call("GET", "/models")
    ids = [m["id"] for m in payload.get("data", [])]
    if code != 200 or served not in ids:
        ap.error(f"gateway serves {ids}, profile requests {served!r}")
    assert_env_clean(provider_environment(models.improver, os.environ))
    conditions = {r["condition_id"]: r for r in json.loads(CONDITIONS.read_text())}
    budget = ZeroBudget(max_calls=a.max_sessions)
    actual_bun = config.BUN
    started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    results: list[dict] = []

    def execute(cid, steps, evaluator, classifier):
        r = run_condition(controlled=conditions[cid], models=models, sample_id=a.sample_id,
                          steps=steps, budget=budget, evaluator=evaluator, classifier=classifier,
                          launcher=SANDBOX, actual_bun=actual_bun, events_path=a.gateway_events,
                          effort=a.effort, experiment_id=a.experiment_id)
        results.append(r)
        h = r["hidden_offline_evaluation"] or {}
        print(f"[{cid}] valid={r['valid_research_result']} decision={r['decision']} "
              f"selected={r['selected_harness']} utility={h.get('utility', h.get('hidden_utility'))} "
              f"failure={r['failure_category']} tools={r['tool_trace']['tool_call_count']} "
              f"wall={r['wall_s']}s", flush=True)
        return r

    if a.conditions:
        prior = [json.loads(x.read_text()) for x in RESULTS.glob("run_*/experiment_summary.json")]
        gated = any(d.get("model_fingerprint") == models.fingerprint
                    and d.get("experiment_id", "phase7-local-composer") == a.experiment_id
                    and d.get("gate_status") == "VALID_COMPOSER_DECISION" for d in prior)
        if not gated and not a.no_require_gate:
            ap.error("no VALID local composer gate recorded for this model fingerprint; run the gate first")
        gate_status = "PRIOR_GATE_VALID" if gated else "GATE_NOT_REQUIRED"
        for cid in [c for c in a.conditions.split(",") if c]:
            if cid not in conditions:
                ap.error(f"unknown frozen condition {cid}")
            if cid.startswith("CITE"):
                execute(cid, a.gate_steps, evaluate_cite, _cite_classification)
            else:
                execute(cid, a.pave_steps, lambda tree: execute_pave("selected", tree, shifted=False),
                        _pave_classification)
        gate = None
    else:
        gate = execute("CITE_V1", a.gate_steps, evaluate_cite, _cite_classification)
        gate_status = _gate_status(gate)
    if gate is not None and gate_status == "VALID_COMPOSER_DECISION" and not a.gate_only:
        for cid in [c for c in a.pave_conditions.split(",") if c]:
            r = execute(cid, a.pave_steps, lambda tree: execute_pave("selected", tree, shifted=False),
                        _pave_classification)
            if not r["valid_research_result"]:
                break
    out = RESULTS / (f"run_{a.sample_id}{('_' + a.out_tag) if a.out_tag else ''}")
    out.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema_version": SCHEMA_VERSION, "phase": 7, "started": started,
        "finished": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "profile": a.profile,
        "experiment_id": a.experiment_id,
        "model": models.improver.ref, "model_fingerprint": models.fingerprint,
        "gate_status": gate_status, "gate_steps": a.gate_steps, "pave_steps": a.pave_steps,
        "conditions": [
            {"condition_id": r["condition_id"], "valid": r["valid_research_result"],
             "decision": r["decision"], "selected_harness": r["selected_harness"],
             "hidden_utility": (lambda h: h.get("utility", h.get("hidden_utility")))(
                 r["hidden_offline_evaluation"] or {}),
             "failure_category": r["failure_category"], "wall_s": r["wall_s"],
             "tool_calls": r["tool_trace"]["tool_call_count"],
             "gateway_requests": r["gateway_usage"]["requests"]} for r in results],
        "valid_composer_sessions": sum(r["valid_research_result"] for r in results),
        "gateway_requests": sum(r["gateway_usage"]["requests"] for r in results),
        "hosted_provider_requests": 0, "paid_fallback_used": False, "provider_cost_usd": 0.0,
        "external_judge_calls": 0,
        "git": provenance.git_revision(REPO_ROOT), "serving": provenance.serving_record(),
    }
    (out / "composer_decisions.json").write_text(json.dumps(results, indent=2) + "\n")
    (out / "experiment_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: summary[k] for k in ("gate_status", "conditions", "valid_composer_sessions",
                                              "gateway_requests")}, indent=2))
    if a.conditions:
        return 0 if all(r["valid_research_result"] for r in results) else 2
    return 0 if gate_status == "VALID_COMPOSER_DECISION" else 2


if __name__ == "__main__":
    raise SystemExit(main())

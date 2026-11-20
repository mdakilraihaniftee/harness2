"""Level-1 (no GPU, no network) tests for the local-Qwen infrastructure.

Mocks occupied GPUs, Slurm allocations, advisory locks, server processes and endpoints.
"""

from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from harness2 import config
from harness2.local import catalog, guard
from harness2.local import gpu as G
from harness2.local import locks as L
from harness2.local import scheduler as SCH
from harness2.local import server as S
from harness2.local import slurm as SL
from harness2.local.taskqueue import TaskFailure, TaskQueue
from harness2.model_config import provider_environment, resolve_run_model_config

ME = "alice"
PROFILES = Path(config.ROOT) / "model_profiles.toml"
SERVED = "qwen3-coder-30b-a3b-instruct-fp8"


def gpu(i, free_gib=44.5, util=0, procs=(), numa=None, total_gib=45.0, uuid=None, mig=None):
    g = G.GpuInfo(
        index=i, uuid=uuid or f"GPU-{i:08d}-aaaa-bbbb-cccc-{i:012d}", name="NVIDIA L40S",
        total_mib=int(total_gib * 1024), used_mib=int((total_gib - free_gib) * 1024),
        free_mib=int(free_gib * 1024), util_gpu=util, util_mem=0, temperature_c=30,
        numa_node=(i // 2 if numa is None else numa), mig_mode=mig,
        processes=[G.GpuProcess(pid, mib, user) for pid, mib, user in procs],
    )
    g.logical, g.authorized, g.authorization = i, True, "workstation"
    return g


def four(**over):
    gs = [gpu(i) for i in range(4)]
    for i, kw in over.items():
        gs[int(i)] = gpu(int(i), **kw)
    return gs


def need_const(v):
    return lambda width: v


class RoutingTests(unittest.TestCase):
    def env(self, **extra):
        e = {"OPENAI_API_KEY": "sk-paid", "OPENROUTER_API_KEY": "sk-or", "ANTHROPIC_API_KEY": "x",
             "GOOGLE_CLOUD_PROJECT": "proj", "HF_TOKEN": "hf", "SERPER_API_KEY": "s",
             "HARNESS2_JUDGE_API_KEY": "j", "OPENAI_BASE_URL": "https://api.openai.com/v1",
             "HTTPS_PROXY": "http://corp:3128", "PATH": "/usr/bin", "HOME": "/home/x"}
        e.update(extra)
        return e

    def test_local_profile_routes_every_role_locally(self):
        cfg = resolve_run_model_config(profile="local_qwen", profiles_path=PROFILES, env=self.env())
        for role in ("solver", "improver", "selector", "judge"):
            spec = cfg.role(role)
            self.assertEqual(spec.provider, "local-qwen")
            self.assertEqual(spec.model_id, SERVED)
            self.assertEqual(spec.runtime_id("opencode"), f"local-qwen/{SERVED}")
        self.assertEqual(cfg.solver.options_dict if hasattr(cfg.solver, "options_dict") else dict(cfg.solver.options)["revision"],
                         catalog.get("qwen3-coder-30b-a3b-fp8").revision)

    def test_paid_routes_rejected_in_local_only_mode(self):
        for kw in ({"judge_model": "google-vertex/gemini-3.5-flash"},
                   {"improver_model": "openrouter/qwen/qwen3-coder-flash"},
                   {"solver_model": "openai/gpt-5"},
                   {"selector_model": "anthropic/claude-x"}):
            with self.assertRaises(guard.LocalOnlyViolation, msg=str(kw)):
                resolve_run_model_config(profile="local_qwen", profiles_path=PROFILES, env=self.env(), **kw)
        with self.assertRaises(guard.LocalOnlyViolation):
            resolve_run_model_config(model="openrouter/qwen/x", local_only=True, env=self.env(),
                                     profiles_path=PROFILES, judge_model="openrouter/qwen/x")
        env = self.env(HARNESS2_LOCAL_ONLY="1")
        with self.assertRaises(guard.LocalOnlyViolation):
            resolve_run_model_config(model="google-vertex/gemini-3.5-flash", env=env,
                                     profiles_path=PROFILES, judge_model="google-vertex/g")

    def test_unapproved_or_public_endpoint_rejected(self):
        for url in ("https://openrouter.ai/api/v1", "http://api.openai.com/v1", "http://10.0.0.5:8000/v1"):
            with self.assertRaises(guard.LocalOnlyViolation, msg=url):
                guard.check_endpoint_url(url, {})
        guard.check_endpoint_url("http://127.0.0.1:8000/v1", {})
        guard.check_endpoint_url("http://10.0.0.5:8000/v1", {"LOCAL_QWEN_ALLOWED_HOSTS": "10.0.0.5"})
        with self.assertRaises(guard.LocalOnlyViolation):  # allowed name resolving to public IP
            with mock.patch("socket.gethostbyname", return_value="8.8.8.8"):
                guard.check_endpoint_url("http://evil:8000/v1", {"LOCAL_QWEN_ALLOWED_HOSTS": "evil"})

    def test_credential_isolation_in_subprocess_env(self):
        cfg = resolve_run_model_config(profile="local_qwen", profiles_path=PROFILES, env=self.env())
        env = provider_environment(cfg.improver, self.env())
        guard.assert_env_clean(env)
        for k in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "HF_TOKEN",
                  "SERPER_API_KEY", "HARNESS2_JUDGE_API_KEY", "OPENAI_BASE_URL", "GOOGLE_CLOUD_PROJECT",
                  "HTTPS_PROXY"):
            self.assertNotIn(k, env)
        oc = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(oc["enabled_providers"], ["local-qwen"])
        self.assertTrue(oc["provider"]["local-qwen"]["models"][SERVED]["tool_call"])
        self.assertEqual(oc["model"], f"local-qwen/{SERVED}")
        self.assertEqual(env["OPENCODE_DISABLE_MODELS_FETCH"], "1")
        self.assertEqual(env["HARNESS2_LOCAL_ONLY"], "1")
        with self.assertRaises(guard.LocalOnlyViolation):
            guard.assert_env_clean({"OPENROUTER_API_KEY": "x"})

    def test_fingerprint_isolates_revision_quantization_and_model(self):
        env = {}
        a = resolve_run_model_config(profile="local_qwen", profiles_path=PROFILES, env=env)
        b = resolve_run_model_config(profile="local_qwen_7b", profiles_path=PROFILES, env=env)
        c = resolve_run_model_config(profile="local_qwen_bf16", profiles_path=PROFILES, env=env)
        d = resolve_run_model_config(profile="local_qwen", profiles_path=PROFILES,
                                     env={"LOCAL_QWEN_MAX_MODEL_LEN": "65536"})
        e = resolve_run_model_config(profile="local_qwen", profiles_path=PROFILES,
                                     env={"LOCAL_QWEN_BASE_URL": "http://127.0.0.1:9000/v1"})
        self.assertEqual(len({a.fingerprint, b.fingerprint, c.fingerprint, d.fingerprint}), 4)
        self.assertEqual(a.fingerprint, e.fingerprint)  # port is deployment detail, not condition
        self.assertNotEqual(a.boundary, b.boundary)

    def test_sandbox_config_requires_only_local_provider(self):
        from harness2.local.sandbox import sandbox_opencode_config

        good = json.dumps(guard.opencode_config(SERVED, "http://127.0.0.1:8000/v1"))
        out = json.loads(sandbox_opencode_config(good))
        self.assertEqual(out["provider"]["local-qwen"]["options"]["baseURL"], "http://127.0.0.1:18080/v1")
        bad = guard.opencode_config(SERVED, "http://127.0.0.1:8000/v1")
        bad["enabled_providers"] = ["local-qwen", "openrouter"]
        with self.assertRaises(ValueError):
            sandbox_opencode_config(json.dumps(bad))
        with self.assertRaises(ValueError):
            sandbox_opencode_config(json.dumps({"provider": {"openrouter": {}}}))

    def test_cli_requires_explicit_flag_for_local_benchmark_judge(self):
        from harness2.cli import _common as C

        ns = mock.Mock(harness=None, substrate=None, model=None, solver_model=None, improver_model=None,
                       selector_model=None, judge_model=None, model_profile="local_qwen",
                       model_profiles_file=PROFILES, local_only=None, experimental_local_judge=False,
                       dry_run=True, print_config=False)
        with self.assertRaises(config.ConfigError):
            C.resolve_model_args(ns, require_judge=True)
        ns.experimental_local_judge = True
        self.assertEqual(C.resolve_model_args(ns, require_judge=True).judge.provider, "local-qwen")
        ns.experimental_local_judge, ns.print_config = False, True  # printing config is harmless
        self.assertEqual(C.resolve_model_args(ns, require_judge=True).judge.provider, "local-qwen")


class _FakeOpenAI(BaseHTTPRequestHandler):
    models = [SERVED]

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": m} for m in self.models]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class EndpointIdentityTests(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOpenAI)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"

    def tearDown(self):
        self.srv.shutdown()

    def test_model_identity_must_match(self):
        self.assertEqual(guard.verify_endpoint(self.url, SERVED)["models"], [SERVED])
        with self.assertRaises(guard.LocalOnlyViolation):
            guard.verify_endpoint(self.url, "qwen2.5-coder-7b-instruct")

    def test_unreachable_endpoint_rejected(self):
        with self.assertRaises(guard.LocalOnlyViolation):
            guard.verify_endpoint("http://127.0.0.1:1/v1", SERVED, timeout=2)


class InventoryTests(unittest.TestCase):
    CSV = ("0, GPU-ec5f, NVIDIA L40S, 46068, 0, 45540, 0, 0, 35, 00000000:45:00.0, [N/A], Default\n"
           "1, GPU-04b5, NVIDIA L40S, 46068, 40000, 6068, 97, 50, 70, 00000000:46:00.0, [N/A], Default\n"
           "2, GPU-e7b4, NVIDIA A100-SXM4-80GB, 81920, 0, 81000, 0, 0, 30, 00000000:AD:00.0, Disabled, Exclusive_Process\n")
    APPS = "GPU-04b5, 4242, python, 39990\n"

    def test_parse_smi(self):
        gs = G.parse_smi(self.CSV, self.APPS, owner=lambda pid: "bob")
        self.assertEqual([g.index for g in gs], [0, 1, 2])
        self.assertEqual(gs[1].processes[0].pid, 4242)
        self.assertEqual(gs[1].processes[0].user, "bob")
        self.assertEqual(gs[1].util_gpu, 97)
        self.assertEqual(gs[2].compute_mode, "Exclusive_Process")
        self.assertIsNone(gs[0].mig_mode)
        self.assertAlmostEqual(gs[2].total_gib, 80.0)

    def test_uuid_mapping_and_cuda_visible_devices(self):
        gs = four()
        alloc = G.Allocation("cuda_visible_devices", (gs[3].uuid, gs[1].uuid[:12]))
        G.authorize(gs, alloc)
        self.assertEqual([g.logical for g in gs], [None, 1, None, 0])
        self.assertEqual([g.authorized for g in gs], [False, True, False, True])
        self.assertEqual(G.cuda_visible_for([gs[3]], alloc), gs[3].uuid)
        with self.assertRaises(RuntimeError):
            G.authorize(four(), G.Allocation("cuda_visible_devices", ("GPU-nonexistent",)))


class SlurmAllocationTests(unittest.TestCase):
    def test_physical_job_gpus_map_to_local_ids(self):
        gs = four()
        alloc = G.detect_allocation({"SLURM_JOB_ID": "77", "SLURM_JOB_GPUS": "2,3",
                                     "CUDA_VISIBLE_DEVICES": "0,1", "SLURM_JOB_NODELIST": "a100-[01-02]"})
        G.authorize(gs, alloc)
        self.assertEqual([g.authorized for g in gs], [False, False, True, True])
        self.assertEqual((gs[2].logical, gs[3].logical), (0, 1))  # local 0 == physical 2
        self.assertEqual(G.cuda_visible_for([gs[3]], alloc), "1")  # allocation-local token

    def test_cgroup_constrained_node(self):
        gs = [gpu(0, uuid="GPU-x"), gpu(1, uuid="GPU-y")]  # NVML sees only allocated devices
        alloc = G.detect_allocation({"SLURM_JOB_ID": "5", "SLURM_STEP_GPUS": "4,6", "CUDA_VISIBLE_DEVICES": "0,1"})
        G.authorize(gs, alloc)
        self.assertTrue(all(g.authorized for g in gs))
        self.assertEqual([g.logical for g in gs], [0, 1])

    def test_job_without_gpus_authorizes_nothing(self):
        gs = four()
        G.authorize(gs, G.detect_allocation({"SLURM_JOB_ID": "9"}))
        self.assertFalse(any(g.authorized for g in gs))
        with self.assertRaises(SCH.NoPlacement):
            SCH.plan(gs, SCH.Policy(), need_const(10), me=ME)

    def test_unallocated_gpus_never_selected_even_if_free(self):
        gs = four(**{"2": dict(free_gib=5, util=99)})
        G.authorize(gs, G.detect_allocation({"SLURM_JOB_ID": "1", "SLURM_JOB_GPUS": "2", "CUDA_VISIBLE_DEVICES": "0"}))
        with self.assertRaises(SCH.NoPlacement):
            SCH.plan(gs, SCH.Policy(), need_const(30), me=ME)


class SchedulerTests(unittest.TestCase):
    def test_allow_023_exclude_1_never_selects_gpu1(self):
        rng = random.Random(7)
        pol = SCH.Policy(allow=("0", "2", "3"), exclude=("1",))
        for _ in range(300):
            gs = [gpu(i, free_gib=rng.uniform(5, 44.5), util=rng.choice([0, 10, 70, 100]),
                      procs=rng.choice([(), ((100 + i, 4000, "bob"),)])) for i in range(4)]
            gs[1] = gpu(1)  # GPU 1 is always the most attractive...
            try:
                pl = SCH.plan(gs, pol, need_const(rng.uniform(5, 40)), me=ME,
                              replicas=rng.choice([1, 2]))
            except SCH.NoPlacement:
                continue
            for p in pl:
                self.assertNotIn(1, [g.index for g in p.gpus])  # ...and is never chosen

    def test_allow_and_exclude_conflict(self):
        with self.assertRaises(ValueError):
            SCH.plan(four(), SCH.Policy(allow=("1",), exclude=("1",)), need_const(1), me=ME)

    def test_lowest_index_busy_other_chosen(self):
        gs = four(**{"0": dict(free_gib=10, util=95, procs=((11, 34000, "bob"),))})
        pl = SCH.plan(gs, SCH.Policy(), need_const(38), me=ME)
        self.assertNotEqual(pl[0].gpus[0].index, 0)

    def test_free_memory_but_busy_or_shared_is_ineligible(self):
        gs = four(**{"0": dict(free_gib=44, util=90), "1": dict(free_gib=44, procs=((22, 300, "bob"),))})
        gs[2] = gpu(2, free_gib=4)
        gs[3] = gpu(3, free_gib=4)
        with self.assertRaises(SCH.NoPlacement) as cm:
            SCH.plan(gs, SCH.Policy(max_gpu_util=50), need_const(30), me=ME)
        r = cm.exception.reasons
        self.assertTrue(any("utilization" in x for x in r[gs[0].uuid]))
        self.assertTrue(any("other user" in x for x in r[gs[1].uuid]))
        pl = SCH.plan(gs, SCH.Policy(max_gpu_util=50, allow_shared=True), need_const(30), me=ME)
        self.assertEqual(pl[0].gpus[0].index, 1)  # explicit opt-in to sharing

    def test_own_processes_do_not_count_as_foreign(self):
        gs = four(**{"0": dict(procs=((5, 100, ME),))})
        self.assertEqual(SCH.eligibility(gs, SCH.Policy(), 10, [], ME)[gs[0].uuid], [])

    def test_memory_aware_fit_with_reserve_and_min_free(self):
        gs = four(**{"0": dict(free_gib=40), "1": dict(free_gib=39), "2": dict(free_gib=44), "3": dict(free_gib=20)})
        pol = SCH.Policy(reserve_vram_gb=6, min_free_vram_gb=25)
        pl = SCH.plan(gs, pol, need_const(34), me=ME)
        self.assertEqual(pl[0].gpus[0].index, 0)  # best fit: 40-6-34=0 leftover beats GPU 2
        self.assertLessEqual(pl[0].gpu_memory_utilization * 45, 40 - 6 + 1e-6)
        self.assertGreaterEqual(pl[0].gpu_memory_utilization * 45, 34 - 0.5)
        with self.assertRaises(SCH.NoPlacement):
            SCH.plan(gs, pol, need_const(39), me=ME)  # would need 45 with reserve

    def test_tp_escalates_only_when_needed_and_prefers_same_numa(self):
        gs = four()
        self.assertEqual(SCH.plan(gs, SCH.Policy(), {1: 30.0, 2: 18.0}.get, me=ME)[0].tp, 1)
        pl = SCH.plan(gs, SCH.Policy(), {1: 60.0, 2: 31.0}.get, me=ME)
        self.assertEqual(pl[0].tp, 2)
        self.assertEqual(len({g.numa_node for g in pl[0].gpus}), 1)
        self.assertNotEqual(SCH.plan(gs, SCH.Policy(max_gpus_per_replica=4), {1: 99.0, 2: 60.0, 4: 30.0}.get, me=ME)[0].tp, 2)

    def test_fragmentation_aware_single_gpu_choice(self):
        gs = four(**{"2": dict(free_gib=44.5, util=0, procs=((9, 100, "bob"),))})
        # GPU 2 (shared, ineligible) -> its partner GPU 3 is preferred, keeping the 0-1 pair intact.
        pl = SCH.plan(gs, SCH.Policy(), need_const(30), me=ME)
        self.assertEqual(pl[0].gpus[0].index, 3)

    def test_replicas_are_disjoint(self):
        pl = SCH.plan(four(), SCH.Policy(allow=("0", "2", "3")), need_const(30), me=ME, replicas=3)
        self.assertEqual(sorted(g.index for p in pl for g in p.gpus), [0, 2, 3])
        with self.assertRaises(SCH.NoPlacement):
            SCH.plan(four(), SCH.Policy(allow=("0", "2", "3")), need_const(30), me=ME, replicas=4)

    def test_manual_placement_is_exact_and_fails_clearly(self):
        pl = SCH.plan(four(), SCH.Policy(allow=("3", "2"), manual=True), need_const(20), me=ME)
        self.assertEqual([g.index for g in pl[0].gpus], [3, 2])
        self.assertEqual(pl[0].tp, 2)
        gs = four(**{"3": dict(free_gib=3)})
        with self.assertRaises(SCH.NoPlacement):
            SCH.plan(gs, SCH.Policy(allow=("3",), manual=True), need_const(20), me=ME)
        with self.assertRaises(SCH.NoPlacement):
            SCH.plan(four(), SCH.Policy(allow=("0", "1", "2"), manual=True), need_const(5), me=ME, tp=2)

    def test_mig_and_exclusive_mode_ineligible(self):
        gs = four(**{"0": dict(mig="enabled")})
        gs[1].compute_mode = "Exclusive_Process"
        gs[1].processes = [G.GpuProcess(1, 10, ME)]
        r = SCH.eligibility(gs, SCH.Policy(), 5, [], ME)
        self.assertTrue(r[gs[0].uuid] and r[gs[1].uuid])

    def test_no_eligible_gpu_reports_reasons(self):
        gs = four(**{str(i): dict(free_gib=2) for i in range(4)})
        with self.assertRaises(SCH.NoPlacement) as cm:
            SCH.plan(gs, SCH.Policy(), need_const(30), me=ME)
        self.assertEqual(len(cm.exception.reasons), 4)

    def test_wait_mode_times_out_and_succeeds(self):
        calls = {"n": 0}
        clock = {"t": 0.0}

        def attempt():
            calls["n"] += 1
            if calls["n"] < 3:
                raise SCH.NoPlacement("busy")
            return ["ok"]

        out = SCH.wait_for(attempt, poll_seconds=30, timeout_seconds=1800,
                           sleep=lambda s: clock.__setitem__("t", clock["t"] + s), clock=lambda: clock["t"])
        self.assertEqual(out, ["ok"])
        clock["t"] = 0.0

        def never():
            raise SCH.NoPlacement("busy")

        with self.assertRaises(SCH.NoPlacement):
            SCH.wait_for(never, poll_seconds=30, timeout_seconds=100,
                         sleep=lambda s: clock.__setitem__("t", clock["t"] + s), clock=lambda: clock["t"])

    def test_memory_estimate_matches_measured_l40s_run(self):
        # Measured: weights 29.11 GiB, total process ~39.6 GiB at util 0.88 (docs/06).
        e = catalog.estimate(catalog.get("qwen3-coder-30b-a3b-fp8"), max_model_len=32768, max_num_seqs=4)
        self.assertAlmostEqual(e.weights_gib_per_gpu, 29.6, delta=0.6)
        self.assertLess(e.total_gib_per_gpu, 44.5)
        with self.assertRaises(ValueError):
            catalog.estimate(catalog.get("qwen2.5-coder-7b-instruct"), max_model_len=65536, max_num_seqs=1)


class LockTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.lk = L.LockDir(self.dir)

    def test_reservation_roundtrip_and_release(self):
        r = L.make_reservation("GPU-a", pid=os.getpid(), reserved_gib=30, exclusive=False, purpose="t")
        self.lk.write(r)
        self.assertEqual([x.uuid for x in self.lk.live()], ["GPU-a"])
        self.lk.mark_running(os.getpid())
        self.assertEqual(self.lk.live()[0].state, "running")
        self.assertEqual(self.lk.release(pid=os.getpid()), 1)
        self.assertEqual(self.lk.live(), [])

    def test_stale_lock_purged_only_when_provably_dead(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        dead = L.make_reservation("GPU-a", pid=os.getpid(), reserved_gib=1, exclusive=False, purpose="t")
        dead.pid, dead.pid_start = p.pid, 1
        self.lk.write(dead)
        reused = L.make_reservation("GPU-b", pid=os.getpid(), reserved_gib=1, exclusive=False, purpose="t")
        reused.pid_start = (reused.pid_start or 0) + 12345  # same PID, different start time
        self.lk.write(reused)
        remote = L.make_reservation("GPU-c", pid=999999, reserved_gib=1, exclusive=False, purpose="t")
        remote.host = "other-node"
        self.lk.write(remote)
        live = self.lk.live()
        self.assertEqual([x.uuid for x in live], ["GPU-c"])  # other hosts are never "stale"

    def test_starting_reservation_reduces_available_memory(self):
        g = gpu(0, free_gib=44)
        r = L.make_reservation(g.uuid, pid=os.getpid(), reserved_gib=30, exclusive=False, purpose="t")
        self.assertAlmostEqual(L.unaccounted_gib([r], g), 30)
        with self.assertRaises(SCH.NoPlacement):  # a second 30 GiB server must not double-book
            SCH.plan([g], SCH.Policy(reserve_vram_gb=2), need_const(30), reservations=[r], me=ME)
        g.processes = [G.GpuProcess(os.getpid(), 30 * 1024, ME)]  # server finished loading
        self.assertAlmostEqual(L.unaccounted_gib([r], g), 0)

    def test_exclusive_reservation_by_other_user_blocks(self):
        g = gpu(0)
        r = L.make_reservation(g.uuid, pid=os.getpid(), reserved_gib=1, exclusive=True, purpose="t")
        r.user = "bob"
        self.assertTrue(any("exclusively" in x for x in SCH.eligibility([g], SCH.Policy(), 1, [r], ME)[g.uuid]))

    def test_mutex_serialises(self):
        order = []

        def worker(n):
            with self.lk.mutex():
                order.append(("in", n))
                time.sleep(0.05)
                order.append(("out", n))

        ts = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        for i in range(0, 6, 2):
            self.assertEqual(order[i][1], order[i + 1][1])


class ProcessSafetyTests(unittest.TestCase):
    def setUp(self):
        self.state_dir = tempfile.mkdtemp()
        os.environ["H2Q_STATE_DIR"] = self.state_dir
        self.addCleanup(os.environ.pop, "H2Q_STATE_DIR", None)

    def fake_server(self, name="t", script_name="fake_vllm_server.py"):
        d = Path(tempfile.mkdtemp())
        script = d / script_name
        script.write_text("import time\nwhile True: time.sleep(1)\n")
        p = subprocess.Popen([sys.executable, str(script)], start_new_session=True)
        time.sleep(0.2)
        st = S.ServerState(
            name=name, model_key="k", repo="r", revision="v", served_name=SERVED, model_path="/m",
            host="127.0.0.1", port=1, base_url="http://127.0.0.1:1/v1", api_key="x", pid=p.pid,
            pgid=os.getpgid(p.pid), pid_start=L.pid_start_ticks(p.pid), boot_id=L.boot_id(),
            hostname=__import__("socket").gethostname(), uid=os.getuid(), uuids=["GPU-a"],
            gpu_indices=[0], cuda_visible_devices="0", tp=1, pp=1, max_model_len=1, max_num_seqs=1,
            gpu_memory_utilization=0.5, kv_cache_dtype="auto", log_path="/dev/null", command=[],
            started_at=time.time())
        S.write_state(st)
        return p, st

    def test_stop_only_signals_verified_own_vllm_group(self):
        p, st = self.fake_server()
        self.assertTrue(S.owned_and_alive(st)[0])
        print(S.stop("t", grace=5))
        p.wait(timeout=10)
        self.assertIsNotNone(p.returncode)

    def test_refuses_non_vllm_reused_or_foreign(self):
        p, st = self.fake_server(name="u", script_name="not_a_model.py")
        self.addCleanup(lambda: (os.killpg(st.pgid, signal.SIGKILL), p.wait()))
        self.assertFalse(S.owned_and_alive(st)[0])
        self.assertIn("nothing signalled", S.stop("u", grace=1))
        self.assertIsNone(p.poll())  # untouched
        st2 = S.ServerState(**{**st.__dict__, "uid": os.getuid() + 1})
        self.assertFalse(S.owned_and_alive(st2)[0])
        st3 = S.ServerState(**{**st.__dict__, "pid_start": (st.pid_start or 0) + 7})
        self.assertFalse(S.owned_and_alive(st3)[0])

    def test_log_classification(self):
        d = Path(tempfile.mkdtemp())
        cases = {"torch.OutOfMemoryError: CUDA out of memory": "GPU_MEMORY",
                 "OSError: [Errno 98] Address already in use": "PORT_CONFLICT",
                 "FileNotFoundError: [Errno 2] No such file or directory: 'ninja'": "JIT_TOOLCHAIN",
                 "RuntimeError: NCCL error": "CUDA_RUNTIME"}
        for text, want in cases.items():
            f = d / f"{want}.log"
            f.write_text(text)
            self.assertEqual(S.classify_log(str(f)), want)

    def test_bind_host_policy(self):
        S.check_bind_host("127.0.0.1", allow_private=False)
        for h in ("0.0.0.0", "::"):
            with self.assertRaises(ValueError):
                S.check_bind_host(h, allow_private=True)
        with self.assertRaises(ValueError):
            S.check_bind_host("10.1.2.3", allow_private=False)

    def test_server_env_strips_secrets_and_forces_offline(self):
        env = S.clean_server_env({"OPENAI_API_KEY": "x", "HF_TOKEN": "y", "PATH": "/bin"})
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("HF_TOKEN", env)
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["CUDA_DEVICE_ORDER"], "PCI_BUS_ID")

    def test_vllm_command_uses_verified_parser_flags(self):
        e = catalog.get("qwen3-coder-30b-a3b-fp8")
        cmd = S.build_command(venv=Path("/v"), entry=e, model_path=Path("/m"), host="127.0.0.1", port=8000,
                              api_key="k", tp=1, pp=1, max_model_len=32768, max_num_seqs=4,
                              gpu_memory_utilization=0.88)
        self.assertIn("qwen3_coder", cmd)
        self.assertIn("--enable-auto-tool-choice", cmd)
        self.assertNotIn("--reasoning-parser", cmd)
        self.assertEqual(S.redact_cmd(cmd)[cmd.index("--api-key") + 1], "<redacted>")
        e36 = catalog.get("qwen3.6-35b-a3b-fp8")
        cmd = S.build_command(venv=Path("/v"), entry=e36, model_path=Path("/m"), host="127.0.0.1", port=1,
                              api_key="k", tp=2, pp=1, max_model_len=8192, max_num_seqs=1,
                              gpu_memory_utilization=0.5)
        self.assertIn("--language-model-only", cmd)
        self.assertEqual(cmd[cmd.index("--reasoning-parser") + 1], "qwen3")
        self.assertEqual(catalog.get("qwen2.5-coder-7b-instruct").tool_parser, "hermes")


class GatewayTests(unittest.TestCase):
    def _gw(self, healthy: bool):
        from harness2.local import gateway as GW

        st = mock.Mock(served_name=SERVED, revision="r", base_url="http://127.0.0.1:1/v1", uuids=["GPU-a"],
                       api_key="k", hostname="elsewhere")
        st.name = "fake"
        gw = GW.Gateway([st], max_requests=2, max_inflight_tokens=1000, queue_timeout=0.5,
                        events=Path(tempfile.mkdtemp()) / "e.jsonl")
        gw.upstreams[0].healthy = healthy
        srv = ThreadingHTTPServer(("127.0.0.1", 0), GW.make_handler(gw))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return gw, f"http://127.0.0.1:{srv.server_address[1]}"

    def _post(self, base, path, body):
        import urllib.error
        import urllib.request

        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_wrong_model_and_paths_rejected_and_logged(self):
        gw, base = self._gw(True)
        code, body = self._post(base, "/v1/chat/completions", {"model": "openrouter/qwen/qwen3-coder-flash", "messages": []})
        self.assertEqual(code, 403)
        self.assertIn("LOCAL_ONLY_BLOCK", body["error"]["message"])
        code, _ = self._post(base, "/v1/embeddings", {"model": SERVED})
        self.assertEqual(code, 404)
        self.assertEqual(len(gw.events.read_text().splitlines()), 2)

    def test_no_healthy_upstream_means_503_never_fallback(self):
        gw, base = self._gw(False)
        code, body = self._post(base, "/v1/chat/completions", {"model": SERVED, "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(code, 503)
        self.assertIn("no fallback", body["error"]["message"])

    def test_mixed_models_refused(self):
        from harness2.local import gateway as GW

        a = mock.Mock(served_name="a", revision="1")
        b = mock.Mock(served_name="b", revision="1")
        with self.assertRaises(RuntimeError):
            GW.Gateway([a, b], max_requests=1, max_inflight_tokens=1, queue_timeout=1,
                       events=Path(tempfile.mkdtemp()) / "e")

    def test_token_budget_backpressure(self):
        from harness2.local import gateway as GW

        st = mock.Mock(served_name=SERVED, revision="r", base_url="http://127.0.0.1:1/v1")
        gw = GW.Gateway([st], max_requests=4, max_inflight_tokens=100, queue_timeout=1,
                        events=Path(tempfile.mkdtemp()) / "e")
        self.assertTrue(gw.acquire_tokens(80, time.monotonic() + 0.2))
        self.assertFalse(gw.acquire_tokens(80, time.monotonic() + 0.2))
        gw.release_tokens(80)
        self.assertTrue(gw.acquire_tokens(80, time.monotonic() + 0.2))


class QueueTests(unittest.TestCase):
    def test_resume_skips_done_and_recovers_interrupted(self):
        path = Path(tempfile.mkdtemp()) / "q.json"
        q = TaskQueue(path, ["a", "b", "c"])
        q._set("a", status="done")
        q._set("b", status="running", attempts=1)
        q2 = TaskQueue(path, ["a", "b", "c"])
        self.assertEqual(q2.pending(), ["b", "c"])
        ran = []
        res = q2.run(lambda t: ran.append(t) or {"ok": t}, max_concurrent=2, install_signals=False)
        self.assertEqual(sorted(ran), ["b", "c"])
        self.assertEqual((res.done, res.failed, res.pending), (3, 0, 0))
        self.assertEqual(json.loads(path.read_text())["resumes"], 1)

    def test_retry_limit_and_categories(self):
        q = TaskQueue(Path(tempfile.mkdtemp()) / "q.json", ["x", "y"], max_retries=1)
        n = {"x": 0}

        def fn(t):
            if t == "x":
                n["x"] += 1
                raise TaskFailure("TRANSPORT", "flaky")
            raise TaskFailure("MODEL_PROTOCOL_FAILURE")

        res = q.run(fn, install_signals=False)
        self.assertEqual(n["x"], 2)  # one retry for retryable categories
        self.assertEqual(res.failed, 2)
        self.assertEqual(q.state["tasks"]["y"]["attempts"], 1)  # non-retryable: no retry

    def test_unhealthy_server_stops_assignment(self):
        q = TaskQueue(Path(tempfile.mkdtemp()) / "q.json", ["a", "b"])
        res = q.run(lambda t: {}, healthy=lambda: False, unhealthy_timeout=0, install_signals=False)
        self.assertEqual(res.done, 0)
        self.assertTrue(res.interrupted)
        self.assertIn("SERVER_UNAVAILABLE", q.state["stopped_reason"])

    def test_sigterm_drains_and_checkpoints(self):
        path = Path(tempfile.mkdtemp()) / "q.json"
        code = (
            "import os,signal,time,sys\n"
            "from harness2.local.taskqueue import TaskQueue\n"
            f"q=TaskQueue(__import__('pathlib').Path({str(path)!r}), [str(i) for i in range(20)])\n"
            "def fn(t):\n    time.sleep(0.3)\n    return {}\n"
            "r=q.run(fn, max_concurrent=1, grace_seconds=5)\n"
            "print(r.done, r.pending, r.interrupted)\n")
        p = subprocess.Popen([sys.executable, "-c", code], cwd=config.ROOT, stdout=subprocess.PIPE, text=True)
        time.sleep(2.0)
        p.send_signal(signal.SIGTERM)
        out = p.communicate(timeout=20)[0].split()
        done, pending, interrupted = int(out[0]), int(out[1]), out[2]
        self.assertEqual(interrupted, "True")
        self.assertGreater(done, 0)
        self.assertGreater(pending, 0)
        q = TaskQueue(path, [str(i) for i in range(20)])
        self.assertEqual(len(q.pending()), pending)


class SlurmSubmitTests(unittest.TestCase):
    def args(self, **kw):
        base = dict(job_name="j", partition="p", account=None, qos=None, constraint=None, nodelist=None,
                    exclude=None, nodes=1, gpus_per_node=2, gpu_type=None, cpus_per_task=16, mem="128G",
                    time="04:00:00", signal_lead_seconds=300, log_dir="logs", model=None, model_dir=None,
                    venv=None, job_gpu_ids=None, max_model_len=None, max_num_seqs=None,
                    replicas_per_node=None, multinode_mode=None, run=None)
        base.update(kw)
        return mock.Mock(**base)

    def test_node_controls_map_to_slurm_flags(self):
        a = SL.build_sbatch_args(self.args(nodelist="a100-[01-02]", exclude="a100-07", nodes=2,
                                           gpus_per_node=4, gpu_type="a100", job_gpu_ids="0,2"))
        self.assertIn("--nodelist=a100-[01-02]", a)
        self.assertIn("--exclude=a100-07", a)
        self.assertIn("--nodes=2", a)
        self.assertIn("--gpus-per-node=a100:4", a)
        self.assertIn("--signal=B:TERM@300", a)
        self.assertTrue(any(x.startswith("--export=ALL,H2Q_JOB_GPU_IDS=0:2") for x in a))

    def test_gpu_indices_are_not_node_names(self):
        with self.assertRaises(ValueError):
            SL.build_sbatch_args(self.args(nodelist="0,2"))
        with self.assertRaises(ValueError):
            SL.build_sbatch_args(self.args(nodelist="a,b,c", nodes=2))
        with self.assertRaises(ValueError):
            SL.build_sbatch_args(self.args(time="forever"))

    def test_hostlist_expansion(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(SL.expand_nodelist("gpu[01-03,07],gh-1"),
                             ["gpu01", "gpu02", "gpu03", "gpu07", "gh-1"])

    def test_dry_run_cli(self):
        rc = SL.main(["--template", "multinode", "--nodes", "2", "--gpus-per-node", "4",
                      "--partition", "p", "--dry-run"])
        self.assertEqual(rc, 0)
        with self.assertRaises(SystemExit):
            SL.main(["--template", "multinode", "--nodes", "1", "--dry-run"])


if __name__ == "__main__":
    unittest.main()

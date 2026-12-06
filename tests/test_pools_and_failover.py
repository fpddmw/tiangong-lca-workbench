"""Unit tests for multi-pool routing, flock slot locks, ReviewService short-circuit & failover."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import execution_lease  # noqa: E402
import harness_hosts  # noqa: E402
import ledger  # noqa: E402
import pools  # noqa: E402
from review_service import ReviewService  # noqa: E402
import worker  # noqa: E402


def _write_profile(path: Path, *, binary: str, suffix: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": "data-workspace.agent-runtime-config.v1",
                "version": "fixture-1",
                "programmatic": True,
                "hosts": {
                    "codex": {"adapter": "codex-app-server", "enabled": True, "binary": binary},
                    "rev": {
                        "adapter": "openai-responses",
                        "enabled": True,
                        "base_url": "http://127.0.0.1:9999/v1",
                        "api_key_env": "FIXTURE_OPENAI_KEY",
                    },
                },
                "providers": {"p": {"selection": "existing-host-configuration", "codex_model_provider": "openai"}},
                "roles": {
                    "executor": {
                        "host": "codex",
                        "provider": "p",
                        "model": f"gpt-6.2-sol-{suffix}",
                        "profile": "native-workspace",
                        "native_policy": {"sandbox": "workspace-write", "writable_roots": [], "network_access": False},
                    },
                    "scientific_reviewer": {
                        "host": "rev",
                        "provider": "p",
                        "model": f"gpt-5.4-{suffix}",
                        "profile": "read-only-evidence",
                    },
                },
            }
        ),
        encoding="utf-8",
    )


class PoolsAndFailoverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".control" / "profiles").mkdir(parents=True)
        (self.root / ".control" / "runtime.local.json").write_text(
            json.dumps({"node": sys.executable, "cli": sys.executable}),
            encoding="utf-8",
        )
        for name in ("api-1", "sub-1", "mhub"):
            _write_profile(self.root / ".control" / "profiles" / f"{name}.json", binary=sys.executable, suffix=name)
        (self.root / ".control" / "worker-pools.local.json").write_text(
            json.dumps(
                {
                    "schema": pools.SCHEMA,
                    "priority_order": ["grant_api", "subscription", "modelhub_api"],
                    "pools": {
                        "grant_api": [
                            {"id": "api-1", "profile": ".control/profiles/api-1.json", "max_concurrency": 2}
                        ],
                        "subscription": [
                            {"id": "sub-1", "profile": ".control/profiles/sub-1.json", "max_concurrency": 2}
                        ],
                        "modelhub_api": [
                            {
                                "id": "modelhub-sol",
                                "profile": ".control/profiles/mhub.json",
                                "cost_model": "pay_per_use",
                                "auto_eligible": False,
                                "max_concurrency": 2,
                            }
                        ],
                    },
                }
            ),
            encoding="utf-8",
        )

    def test_pool_priority_and_modelhub_exclusion_on_auto(self) -> None:
        auto_cands = pools.select_candidates(self.root, "reviewer", "auto")
        self.assertEqual([c["id"] for c in auto_cands], ["api-1", "sub-1"])

        explicit = pools.select_candidates(self.root, "reviewer", "modelhub-sol")
        self.assertEqual([c["id"] for c in explicit], ["modelhub-sol"])

    def test_flock_concurrency_slot_enforcement(self) -> None:
        with pools.acquire_pool_slot(self.root, "sub-1", 2) as s0:
            self.assertEqual(s0, 0)
            with pools.acquire_pool_slot(self.root, "sub-1", 2) as s1:
                self.assertEqual(s1, 1)
                with self.assertRaises(pools.PoolBusy):
                    with pools.acquire_pool_slot(self.root, "sub-1", 2):
                        pass
        # Freed immediately on exit.
        with pools.acquire_pool_slot(self.root, "sub-1", 2) as s_again:
            self.assertEqual(s_again, 0)

    def test_review_service_short_circuit_and_failover(self) -> None:
        unit_dir = self.root / "workspace" / "runs" / "REV-01"
        unit_dir.mkdir(parents=True)
        src_uid = "11111111-1111-4111-8111-111111111111"
        src_file = unit_dir / f"source_{src_uid}.json"
        src_file.write_text(
            json.dumps(
                {
                    "sourceDataSet": {
                        "sourceInformation": {
                            "dataSetInformation": {
                                "common:UUID": src_uid,
                                "common:shortName": [{"@xml:lang": "en", "#text": "S"}],
                                "common:sourceCitation": "Citation 2024",
                            }
                        },
                        "administrativeInformation": {
                            "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        rel_src = str(src_file.relative_to(self.root))

        called_llm = False

        def never_exec(**_kwargs):
            nonlocal called_llm
            called_llm = True
            return {"status": "completed"}

        # 1. Failing closure gate short-circuits delivery_ready without calling reviewer LLM.
        svc_sc = ReviewService(self.root, unit_id="REV-01", run_dir=unit_dir, executor=never_exec)
        with patch("review_service.check_package_closure", return_value={"ok": False, "issues": [{"code": "broken"}]}):
            res_sc = svc_sc.request_review({"artifacts": [rel_src], "question": "Check?"}, wait=True)
        self.assertFalse(called_llm)
        self.assertEqual(res_sc["verdict"], "needs_revision")
        self.assertEqual(res_sc["pool_id"], "offline-closure-gate")

        # 2. Passing closure gate routes through failover: api-1 fails (rate_limited) -> sub-1 succeeds (pass).
        class FakeAdapter:
            def __init__(self, _root, cfg):
                self.cfg = cfg

            def execute(self, *_args, **_kwargs):
                if self.cfg["model"].endswith("-api-1"):
                    return {"native_status": "failed", "native_failure": "rate_limited"}
                return {
                    "native_status": "completed",
                    "result": json.dumps(
                        {"verdict": "pass", "summary": "All balanced.", "blocking_findings": [], "advisory_notes": []}
                    ),
                }

            def close(self):
                pass

        svc_fo = ReviewService(
            self.root,
            unit_id="REV-01",
            run_dir=unit_dir,
            executor=lambda **kw: worker.execute_reviewer_with_failover(
                kw["root"],
                unit_id=kw["unit_id"],
                review_id=kw["review_id"],
                review_dir=kw["review_dir"],
                prompt=kw["prompt"],
                pool=kw["pool"],
                effort=kw["effort"],
                adapter_factory=FakeAdapter,
            ),
        )
        with patch("review_service.check_package_closure", return_value={"ok": True, "issues": []}):
            res_fo = svc_fo.request_review({"artifacts": [rel_src], "question": "Ready?"}, wait=True)

        self.assertEqual(res_fo["verdict"], "pass")
        self.assertEqual(res_fo["pool_id"], "sub-1")
        self.assertEqual([a["pool_id"] for a in res_fo["attempts"]], ["api-1", "sub-1"])
        verified = ledger.verify_pass_review(
            self.root, unit_id="REV-01", candidate_sha256=res_fo["candidate_sha256"]
        )
        self.assertIsNotNone(verified)

    def test_author_pre_mutation_failover_and_wait_for_runs(self) -> None:
        run_dir = self.root / "workspace" / "runs" / "AUTH-01"
        run_dir.mkdir(parents=True)
        run_row = ledger.create_run(self.root, unit_id="AUTH-01", role="author", status="queued")

        class FakeAuthorAdapter:
            def __init__(self, _root, cfg):
                self.cfg = cfg

            def execute(self, *_args, **_kwargs):
                if self.cfg["model"].endswith("-api-1"):
                    raise harness_hosts.NativeStartRejected("quota_exhausted")
                return {"native_status": "completed", "result": "Done", "native_identity": {"id": "thr-1"}}

            def close(self):
                pass

        done_run = worker.execute_author_with_failover(
            self.root,
            run_id=run_row["run_id"],
            unit_id="AUTH-01",
            run_dir=run_dir,
            prompt="Author AUTH-01",
            pool="auto",
            adapter_factory=FakeAuthorAdapter,
        )
        self.assertEqual(done_run["status"], "succeeded")
        self.assertEqual(done_run["pool_id"], "sub-1")
        self.assertEqual([a["pool_id"] for a in done_run["attempts"]], ["api-1", "sub-1"])

        # Idle wait returns immediately with 0 active runs.
        idle = worker.wait_for_runs(self.root, unit_id="AUTH-01", timeout_seconds=5.0)
        self.assertEqual(idle["status"], "idle")

        # Dead PID is reconciled immediately on entry.
        dead_proc = subprocess.Popen([sys.executable, "-c", "pass"])
        dead_proc.wait()
        dead_run = ledger.create_run(self.root, unit_id="AUTH-02", role="author", status="running", pid=dead_proc.pid)
        idle_after_dead = worker.wait_for_runs(self.root, unit_id="AUTH-02", timeout_seconds=5.0, poll_interval=0.05)
        self.assertEqual(idle_after_dead["status"], "idle")
        self.assertEqual(ledger.get_run(self.root, dead_run["run_id"])["error_code"], "worker_process_died")

        # Live child exiting during wait_for_runs wakes cleanly with woke_on_completion.
        live_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.15)"])
        live_run = ledger.create_run(self.root, unit_id="AUTH-03", role="author", status="running", pid=live_proc.pid)
        woke = worker.wait_for_runs(self.root, unit_id="AUTH-03", timeout_seconds=5.0, poll_interval=0.05)
        live_proc.wait()
        self.assertEqual(woke["status"], "woke_on_completion")
        self.assertEqual(woke["completed"][0]["run_id"], live_run["run_id"])
        self.assertEqual(woke["completed"][0]["error_code"], "worker_process_died")

    def test_codex_home_isolation_and_status_poll_advisory(self) -> None:
        from contextlib import redirect_stdout
        import io
        from codex_adapter import CodexAdapter

        isolated_home = self.root / ".codex-sub-isolated"
        cfg = {
            "role": "executor",
            "profile": "native-workspace",
            "model": "gpt-6.2-sol",
            "provider_id": "p",
            "host_id": "codex",
            "host": {
                "adapter": "codex-app-server",
                "enabled": True,
                "binary": sys.executable,
                "codex_home": str(isolated_home),
            },
            "provider": {"codex_model_provider": "openai"},
            "native_policy": {"sandbox": "workspace-write", "writable_roots": [], "network_access": False},
        }
        with patch("codex_adapter.CodexHost", return_value=unittest.mock.MagicMock()):
            adapter = CodexAdapter(self.root, cfg)
        self.assertEqual(adapter.env["CODEX_HOME"], str(isolated_home.resolve()))

        # Idle status never emits anti-polling advisory.
        buf_idle = io.StringIO()
        with redirect_stdout(buf_idle):
            worker.main(["--root", str(self.root), "status", "--json"])
        self.assertNotIn("advisory", json.loads(buf_idle.getvalue()))

        # Back-to-back status calls within 120s while active run exists emit advisory on 2nd call.
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait()) if sleeper.poll() is None else None)
        ledger.create_run(self.root, unit_id="POLL-01", role="author", status="running", pid=sleeper.pid)

        buf1 = io.StringIO()
        with redirect_stdout(buf1):
            worker.main(["--root", str(self.root), "status", "--json"])
        self.assertNotIn("advisory", json.loads(buf1.getvalue()))

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            worker.main(["--root", str(self.root), "status", "--json"])
        res2 = json.loads(buf2.getvalue())
        self.assertIn("advisory", res2)
        self.assertIn("worker.py wait --timeout 1800", res2["advisory"])

    def test_single_flight_author_spawn_failure_sync_review_and_readonly_pools(self) -> None:
        from contextlib import redirect_stdout
        import io

        # 1. Invalid --effort fails upfront.
        with self.assertRaisesRegex(ValueError, "Unsupported effort level"):
            worker.dispatch_worker(self.root, unit_id="EFF-01", effort="turbo-invalid")

        # 2. pools.snapshot() is strictly read-only (no slot .lock creation, no SQLite mutation).
        slot_dir = self.root / ".control" / "pool-slots"
        self.assertFalse(slot_dir.exists())
        snap = pools.snapshot(self.root)
        self.assertEqual(snap["status"], "configured")
        self.assertFalse(slot_dir.exists())

        # 3. Single-flight active Author blocks concurrent dispatch for same unit_id.
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait()) if sleeper.poll() is None else None)
        ledger.create_run(
            self.root,
            unit_id="BUSY-01",
            role="author",
            status="running",
            pid=sleeper.pid,
            pid_identity=execution_lease.process_identity(sleeper.pid),
        )
        with self.assertRaises(execution_lease.ExecutionBusy):
            worker.dispatch_worker(self.root, unit_id="BUSY-01", detach=True)

        # 4. Popen failure marks run failed instead of stranding status='queued'.
        with patch("worker.subprocess.Popen", side_effect=OSError("spawn blocked")):
            with self.assertRaises(OSError):
                worker.dispatch_worker(self.root, unit_id="SPAWN-FAIL", detach=True)
        failed_runs = ledger.list_runs(self.root, unit_id="SPAWN-FAIL")
        self.assertEqual(len(failed_runs), 1)
        self.assertEqual(failed_runs[0]["status"], "failed")
        self.assertEqual(failed_runs[0]["error_code"], "spawn_failed")

        # 5. Partial remote receipt blocks Author failover across pools.
        fail_dir = self.root / "workspace" / "runs" / "SIDE-FX"
        (fail_dir / "receipts").mkdir(parents=True)
        (fail_dir / "receipts" / "source-create-receipt.json").write_text('{"ok": true}', encoding="utf-8")
        side_run = ledger.create_run(self.root, unit_id="SIDE-FX", role="author", status="queued")
        called_pools: list[str] = []

        class FailingAuthor:
            def __init__(self, _root, cfg):
                called_pools.append(cfg["model"])

            def execute(self, *_args, **_kwargs):
                return {"native_status": "failed", "native_failure": "rate_limited"}

            def close(self):
                pass

        done_fx = worker.execute_author_with_failover(
            self.root,
            run_id=side_run["run_id"],
            unit_id="SIDE-FX",
            run_dir=fail_dir,
            prompt="Author SIDE-FX",
            pool="auto",
            adapter_factory=FailingAuthor,
        )
        self.assertEqual(done_fx["status"], "failed")
        self.assertEqual(len(called_pools), 1)

        # 6. CLI `worker.py review` runs synchronously without passing `--wait`.
        rev_dir = self.root / "workspace" / "runs" / "CLI-REV"
        rev_dir.mkdir(parents=True)
        src_uid = "22222222-2222-4222-8222-222222222222"
        src_file = rev_dir / f"source_{src_uid}.json"
        src_file.write_text(
            json.dumps(
                {
                    "sourceDataSet": {
                        "sourceInformation": {
                            "dataSetInformation": {
                                "common:UUID": src_uid,
                                "common:shortName": [{"@xml:lang": "en", "#text": "S"}],
                                "common:sourceCitation": "Standard 2024",
                            }
                        },
                        "administrativeInformation": {
                            "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        rel_src = str(src_file.relative_to(self.root))
        rev_buf = io.StringIO()
        with (
            patch(
                "review_service.ReviewService._run_sync",
                return_value={
                    "status": "completed",
                    "pool_id": "sub-1",
                    "reviewer_run_id": "rev-run-1",
                    "result": json.dumps({"verdict": "pass", "summary": "OK", "blocking_findings": [], "advisory_notes": []}),
                    "attempts": [{"pool_id": "sub-1", "status": "completed"}],
                },
            ),
            patch("review_service.check_package_closure", return_value={"ok": True, "issues": []}),
            redirect_stdout(rev_buf),
        ):
            rc = worker.main(
                ["--root", str(self.root), "review", "--unit", "CLI-REV", "--artifacts", rel_src, "--question", "Sync?"]
            )
        self.assertEqual(rc, 0)
        rev_out = json.loads(rev_buf.getvalue())
        self.assertEqual(rev_out["status"], "completed")
        self.assertEqual(rev_out["state"], "received")
        self.assertEqual(rev_out["verdict"], "pass")

        # 7. Read-only readback file alone does NOT block Author pool failover.
        ro_dir = self.root / "workspace" / "runs" / "RO-ONLY"
        (ro_dir / "readbacks").mkdir(parents=True)
        (ro_dir / "readbacks" / "source-readback.json").write_text("{}", encoding="utf-8")
        ro_run = ledger.create_run(self.root, unit_id="RO-ONLY", role="author", status="queued")

        class FailoverAfterReadAdapter:
            def __init__(self, _root, cfg):
                self.cfg = cfg

            def execute(self, *_args, **_kwargs):
                if self.cfg["model"].endswith("-api-1"):
                    return {"native_status": "failed", "native_failure": "rate_limited"}
                return {"native_status": "completed", "result": "Recovered", "native_identity": {"id": "thr-ro"}}

            def close(self):
                pass

        done_ro = worker.execute_author_with_failover(
            self.root,
            run_id=ro_run["run_id"],
            unit_id="RO-ONLY",
            run_dir=ro_dir,
            prompt="RO failover",
            pool="auto",
            adapter_factory=FailoverAfterReadAdapter,
        )
        self.assertEqual(done_ro["status"], "succeeded")
        self.assertEqual(done_ro["pool_id"], "sub-1")

        # 8. stop_run on already-completed run is an idempotent no-op, and connect(readonly=True) writes zero files.
        stopped_noop = worker.stop_run(self.root, done_ro["run_id"])
        self.assertEqual(stopped_noop["status"], "succeeded")
        fresh_ro = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(fresh_ro, ignore_errors=True))
        with ledger.connect(fresh_ro, readonly=True) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)
        self.assertFalse((fresh_ro / ".control").exists())


if __name__ == "__main__":
    unittest.main()

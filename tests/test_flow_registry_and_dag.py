"""Tests for incremental flow_registry_overlay, DAG claim gates, closure integration, and Console issue export."""
from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import check_package_closure as gate  # noqa: E402
import demand as demand_cli  # noqa: E402
import flow_registry  # noqa: E402
from demand_adapters.file_adapter import FileDemandAdapter  # noqa: E402
from demand_adapters.feishu_bitable import FeishuBitableAdapter  # noqa: E402
from demand_adapters.base import DemandError  # noqa: E402


class FlowRegistryAndDagTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "workspace" / "inbox").mkdir(parents=True)
        (self.root / "workspace" / "runs").mkdir(parents=True)
        (self.root / "workspace" / "archive" / "completed").mkdir(parents=True)
        (self.root / "workspace" / "archive" / "abandoned").mkdir(parents=True)
        self.refs = self.root / "workspace" / "references" / "flow-lock-v2"
        self.refs.mkdir(parents=True)

        self._write_csv(
            self.refs / "01_final_locked_flow_catalog_v2.csv",
            [
                {
                    "canonical_flow_id": "cf_upstream_acid",
                    "final_flow_key": "TO_CREATE_IN_DW:cf_upstream_acid",
                    "closure_status": "TO_BUILD",
                    "locked_ref_unit": "kg",
                    "notes": "replaces HELD_M3 74839d3b-e031-4551-81f5-a9c0aa852515@01.01.000",
                },
                {
                    "canonical_flow_id": "cf_downstream_salt",
                    "final_flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
                    "closure_status": "TO_BUILD",
                    "locked_ref_unit": "kg",
                    "notes": "",
                },
            ],
        )
        self._write_csv(
            self.refs / "06_new_flows_to_create_in_dw.csv",
            [
                {
                    "canonical_flow_id": "cf_upstream_acid",
                    "name_zh_clean": "工业级测试酸",
                    "name_en_clean": "Technical grade test acid",
                    "notes": "replaces 74839d3b-e031-4551-81f5-a9c0aa852515@01.01.000",
                }
            ],
        )
        (self.refs / "locked_skeleton_flow_remapping.json").write_text(
            json.dumps(
                {
                    "v1_to_v2_canonical_id": {"cf_upstream_v1": "cf_upstream_acid"},
                    "v2_canonical_flow_keys": {
                        "cf_upstream_acid": {
                            "final_flow_key": "TO_CREATE_IN_DW:cf_upstream_acid",
                            "locked_ref_unit": "kg",
                            "closure_status": "TO_BUILD",
                        },
                        "cf_downstream_salt": {
                            "final_flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
                            "locked_ref_unit": "kg",
                            "closure_status": "TO_BUILD",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        (self.refs / "panoramic_process_skeletons.jsonl").write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "skeleton_id": "skel_cf_upstream_acid",
                            "target_flow_id": "cf_upstream_acid",
                            "ref_unit": "kg",
                            "inputs": [],
                            "outputs": [{"flow_ref": "cf_upstream_acid", "is_qref": True, "unit": "kg"}],
                        }
                    ),
                    json.dumps(
                        {
                            "skeleton_id": "skel_cf_downstream_salt",
                            "target_flow_id": "cf_downstream_salt",
                            "ref_unit": "kg",
                            "inputs": [{"flow_ref": "cf_upstream_v1", "is_qref": False, "unit": "kg"}],
                            "outputs": [{"flow_ref": "cf_downstream_salt", "is_qref": True, "unit": "kg"}],
                        }
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (self.refs / "bottom_up_build_dag.json").write_text(
            json.dumps(
                {
                    "schema": "tiangong-2.0.panoramic-bottom-up-build-dag.v1",
                    "build_waves": {
                        "Wave_1_Foundation_Hubs_Utilities_Waste": [
                            {
                                "skeleton_id": "skel_cf_upstream_acid",
                                "target_flow_id": "cf_upstream_acid",
                                "prerequisite_skeletons": [],
                            }
                        ],
                        "Wave_2_Primary_Chemicals_Minerals_Alloys": [
                            {
                                "skeleton_id": "skel_cf_downstream_salt",
                                "target_flow_id": "cf_downstream_salt",
                                "prerequisite_skeletons": ["skel_cf_upstream_acid"],
                            }
                        ],
                    },
                }
            ),
            encoding="utf-8",
        )

        self.board_path = self.root / "workspace" / "inbox" / "demands.json"
        self.adapter = FileDemandAdapter(self.board_path)
        self.adapter.upsert_demands(
            [
                {
                    "demand_id": "P2-W1-UP",
                    "title": "Upstream net-new acid",
                    "domain": "phase2-gap-closure",
                    "priority": "P1",
                    "status": "open",
                    "target_type": "flow",
                    "target_ref": "TO_CREATE_IN_DW:cf_upstream_acid",
                    "canonical_flow_id": "cf_upstream_acid",
                    "build_wave": "Wave_1_Foundation",
                    "closure_status": "TO_BUILD",
                },
                {
                    "demand_id": "P2-W2-DOWN",
                    "title": "Downstream salt consuming acid",
                    "domain": "phase2-gap-closure",
                    "priority": "P1",
                    "status": "open",
                    "target_type": "flow",
                    "target_ref": "11111111-1111-1111-1111-111111111111@01.00.000",
                    "canonical_flow_id": "cf_downstream_salt",
                    "build_wave": "Wave_2_Primary",
                    "closure_status": "TO_BUILD",
                },
            ],
            merge=False,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_csv(self, path: Path, rows: list[dict[str, str]]) -> None:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    def _run_demand(self, *args: str) -> tuple[int, dict | None, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = demand_cli.main(["--root", str(self.root), "--adapter", "file", *args])
        payload = json.loads(out.getvalue()) if out.getvalue().strip() else None
        return rc, payload, err.getvalue()

    def test_overlay_safety_checks_conflict_and_force(self):
        # Reject 00.* forbidden dataset versions
        for bad_flow_key in (
            "3d58da88-b639-49c7-b539-5d57b6ea730e@00.00.000",
            "3d58da88-b639-49c7-b539-5d57b6ea730e@00.00.001",
        ):
            with self.assertRaises(ValueError):
                flow_registry.register_overlay_flow(
                    self.root,
                    canonical_flow_id="cf_upstream_acid",
                    flow_key=bad_flow_key,
                    ref_unit="kg",
                    origin_demand_id="P2-W1-UP",
                )
        # Reject HELD_M3 UUID
        with self.assertRaises(ValueError):
            flow_registry.register_overlay_flow(
                self.root,
                canonical_flow_id="cf_upstream_acid",
                flow_key="74839d3b-e031-4551-81f5-a9c0aa852515@01.01.000",
                ref_unit="kg",
                origin_demand_id="P2-W1-UP",
            )
        # Reject banned generic waste UUID
        with self.assertRaises(ValueError):
            flow_registry.register_overlay_flow(
                self.root,
                canonical_flow_id="cf_upstream_acid",
                flow_key="31fba8ef-0000-0000-0000-000000000001@01.00.000",
                ref_unit="kg",
                origin_demand_id="P2-W1-UP",
            )
        # Reject unit mismatch against locked catalog unit
        with self.assertRaises(ValueError):
            flow_registry.register_overlay_flow(
                self.root,
                canonical_flow_id="cf_upstream_acid",
                flow_key="3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000",
                ref_unit="m3",
                origin_demand_id="P2-W1-UP",
            )

        # Register clean flow
        entry = flow_registry.register_overlay_flow(
            self.root,
            canonical_flow_id="TO_CREATE_IN_DW:cf_upstream_acid",
            flow_key="3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000",
            ref_unit="kg",
            origin_demand_id="P2-W1-UP",
            status="state0_saved",
            registered_by="alice",
        )
        self.assertEqual(entry["canonical_flow_id"], "cf_upstream_acid")
        self.assertEqual(entry["uuid"], "3d58da88-b639-49c7-b539-5d57b6ea730e")

        # Divergent UUID for same canonical_flow_id fails without force
        with self.assertRaises(ValueError):
            flow_registry.register_overlay_flow(
                self.root,
                canonical_flow_id="cf_upstream_acid",
                flow_key="99999999-9999-49c7-b539-5d57b6ea730e@01.00.000",
                ref_unit="kg",
                origin_demand_id="P2-W1-UP",
            )
        # Succeeds with force=True and replaces clean mapping
        updated = flow_registry.register_overlay_flow(
            self.root,
            canonical_flow_id="cf_upstream_acid",
            flow_key="99999999-9999-49c7-b539-5d57b6ea730e@01.00.000",
            ref_unit="kg",
            origin_demand_id="P2-W1-UP",
            force=True,
        )
        by_cid, by_key = flow_registry.load_overlay(flow_registry.resolve_overlay_path(self.root))
        self.assertEqual(by_cid["cf_upstream_acid"]["flow_key"], updated["flow_key"])
        self.assertNotIn("3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000", by_key)

    def test_dag_claim_gate_pull_ready_only_and_skeleton_backflow(self):
        # Upstream card (self-reference only) is ready
        rc, up_deps, _ = self._run_demand("check-deps", "P2-W1-UP", "--strict")
        self.assertEqual(rc, 0)
        self.assertTrue(up_deps["ready"])

        # Downstream card is blocked before upstream registration
        rc, down_deps, _ = self._run_demand("check-deps", "P2-W2-DOWN", "--strict")
        self.assertEqual(rc, 1)
        self.assertFalse(down_deps["ready"])
        self.assertEqual(down_deps["blocking_flow_deps"][0]["canonical_flow_id"], "cf_upstream_acid")
        self.assertEqual(down_deps["blocking_flow_deps"][0]["upstream_demand_id"], "P2-W1-UP")

        # pull --ready-only excludes P2-W2-DOWN while keeping P2-W1-UP
        rc, pulled, _ = self._run_demand("pull", "--status", "open", "--ready-only")
        self.assertEqual(rc, 0)
        self.assertEqual([d["demand_id"] for d in pulled["demands"]], ["P2-W1-UP"])

        # claim rejects P2-W2-DOWN unless --allow-unresolved-deps is passed
        rc, _, err = self._run_demand("claim", "P2-W2-DOWN", "--assignee", "bob")
        self.assertEqual(rc, 1)
        self.assertIn("DemandConflictError", err)
        self.assertIn("cf_upstream_acid", err)

        # Register clean upstream flow via CLI
        rc, reg_out, err = self._run_demand(
            "register-flow",
            "--canonical-id",
            "cf_upstream_acid",
            "--flow-key",
            "3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000",
            "--unit",
            "kg",
            "--demand-id",
            "P2-W1-UP",
            "--status",
            "state0_saved",
            "--registered-by",
            "alice",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(reg_out["entry"]["flow_key"], "3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000")

        rc, ov_list, _ = self._run_demand("list-overlay")
        self.assertEqual(rc, 0)
        self.assertEqual(ov_list["count"], 1)

        # Now P2-W2-DOWN flips to ready:true, appears in pull --ready-only, and claim builds overlay-mapped skeleton!
        rc, pulled_after, _ = self._run_demand("pull", "--status", "open", "--ready-only")
        self.assertEqual(rc, 0)
        self.assertEqual({d["demand_id"] for d in pulled_after["demands"]}, {"P2-W1-UP", "P2-W2-DOWN"})

        rc, claim_out, err = self._run_demand("claim", "P2-W2-DOWN", "--assignee", "bob")
        self.assertEqual(rc, 0, err)
        self.assertTrue(claim_out["dependencies"]["ready"])
        skel = json.loads((self.root / "workspace" / "runs" / "P2-W2-DOWN" / "skeleton.json").read_text(encoding="utf-8"))
        self.assertEqual(
            skel["inputs"][0]["locked_flow_key"],
            "3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000",
        )
        self.assertEqual(skel["inputs"][0]["legacy_placeholder"], "TO_CREATE_IN_DW:cf_upstream_acid")
        self.assertEqual(skel["inputs"][0]["overlay_origin_demand_id"], "P2-W1-UP")

    def test_allow_unresolved_deps_override_for_scc_cowork(self):
        rc, out, err = self._run_demand("claim", "P2-W2-DOWN", "--assignee", "bob", "--allow-unresolved-deps")
        self.assertEqual(rc, 0, err)
        self.assertFalse(out["dependencies"]["ready"])
        self.assertEqual(self.adapter.get_demand("P2-W2-DOWN")["status"], "claimed")

    def test_feishu_dag_uses_online_snapshot_and_identifies_overlay_source(self):
        remote = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                      table_id="table", transport="api")
        rows = {
            "remote-source": {"需求ID": "ONLINE-UP", "规范流ID": "cf_upstream_acid", "状态": "published",
                              "中央调度包号": "ANOTHER-PACKAGE"},
            "remote-consumer": {"需求ID": "P2-W2-DOWN", "规范流ID": "cf_downstream_salt", "状态": "open",
                                "目标UUID@版本": "11111111-1111-1111-1111-111111111111@01.01.000"},
        }

        def read(table, *, demand_id=None):
            return [(key, dict(fields)) for key, fields in rows.items() if not demand_id or fields["需求ID"] == demand_id]

        with (patch("demand.create_adapter", return_value=remote), patch.object(remote, "raw_records", side_effect=read) as reads,
              patch.object(remote, "patch_fields", side_effect=lambda table, key, updates: rows[key].update(updates)),
              patch("demand_adapters.feishu_bitable.sleep")):
            rc, report, err = self._run_demand("check-deps", "P2-W2-DOWN")
            self.assertEqual(rc, 0, err)
            self.assertEqual(report["blocking_flow_deps"][0]["upstream_demand_id"], "ONLINE-UP")
            self.assertEqual(report["advisory_process_deps"][0]["upstream_status"], "published")
            self.assertIsNone(report["advisory_process_deps"][0]["flow_resolution"])

            flow_registry.register_overlay_flow(
                self.root, canonical_flow_id="cf_upstream_acid",
                flow_key="3d58da88-b639-49c7-b539-5d57b6ea730e@01.01.000", ref_unit="kg",
                origin_demand_id="ONLINE-UP", status="state0_saved",
            )
            reads.reset_mock()
            with patch("demand.DependencyGraphContext", wraps=flow_registry.DependencyGraphContext) as graph:
                rc, pulled, err = self._run_demand("pull", "--status", "open", "--ready-only", "--limit", "1")
            self.assertEqual(rc, 0, err)
            reads.assert_called_once_with("table")
            self.assertEqual([d["demand_id"] for d in pulled["demands"]], ["P2-W2-DOWN"])
            self.assertEqual({d["demand_id"] for d in graph.call_args.kwargs["all_demands"]}, {"ONLINE-UP", "P2-W2-DOWN"})

            rc, claimed, err = self._run_demand("claim", "P2-W2-DOWN", "--assignee", "worker", "--allow-foreign-assignee")
            self.assertEqual(rc, 0, err)
            deps = claimed["dependencies"]
            self.assertEqual(deps["resolved_overlay_deps"][0]["source"], "local_overlay")
            self.assertEqual(deps["advisory_process_deps"][0]["flow_resolution"],
                             {"source": "local_overlay", "status": "state0_saved"})

            flow_registry.resolve_overlay_path(self.root).unlink()
            remap_path = self.refs / "locked_skeleton_flow_remapping.json"
            remap = json.loads(remap_path.read_bytes())
            remap["v2_canonical_flow_keys"]["cf_upstream_acid"].update(
                final_flow_key="3d58da88-b639-49c7-b539-5d57b6ea730e@01.01.000", closure_status="LIVE_ST100")
            remap_path.write_text(json.dumps(remap))
            rc, report, err = self._run_demand("check-deps", "P2-W2-DOWN")
            self.assertEqual(rc, 0, err)
            self.assertEqual(report["advisory_process_deps"][0]["flow_resolution"],
                             {"source": "locked_catalog", "status": "LIVE_ST100"})

            def fail_snapshot(table, *, demand_id=None):
                if demand_id is None:
                    raise DemandError("Feishu fixture is unavailable")
                return read(table, demand_id=demand_id)

            reads.side_effect = fail_snapshot
            rc, _, err = self._run_demand("check-deps", "P2-W2-DOWN")
            self.assertEqual(rc, 1)
            self.assertIn("Feishu fixture is unavailable", err)

    def test_package_closure_with_overlay_accepts_registered_flow_and_checks_unit(self):
        overlay_file = self.refs / "flow_registry_overlay.jsonl"
        flow_registry.register_overlay_flow(
            self.root,
            canonical_flow_id="cf_upstream_acid",
            flow_key="3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000",
            ref_unit="kg",
            origin_demand_id="P2-W1-UP",
            overlay_path=overlay_file,
        )
        pkg = self.root / "pkg_down"
        pkg.mkdir()
        (pkg / "proc.json").write_text(
            json.dumps(
                {
                    "dataset_type": "process",
                    "uuid": "22222222-2222-2222-2222-222222222222",
                    "version": "01.01.000",
                    "exchanges": [
                        {
                            "is_qref": True,
                            "flow_type": "Product flow",
                            "flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
                            "unit": "kg",
                        },
                        {
                            "is_qref": False,
                            "flow_type": "Product flow",
                            "flow_key": "3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000",
                            "unit": "kg",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        protected = self.refs / "ef31.csv"
        self._write_csv(protected, [{"dataset_type": "flows", "uuid": "33333333-3333-4333-8333-333333333333"}])
        report = gate.check_package_closure(
            pkg,
            catalog_path=self.refs / "01_final_locked_flow_catalog_v2.csv",
            new_flows_path=self.refs / "06_new_flows_to_create_in_dw.csv",
            overlay_path=overlay_file,
            ef31_path=protected,
        )
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["summary"]["overlay_flows_loaded"], 1)

        # Wrong exchange unit against overlay fails
        (pkg / "proc.json").write_text(
            json.dumps(
                {
                    "dataset_type": "process",
                    "uuid": "22222222-2222-2222-2222-222222222222",
                    "version": "01.01.000",
                    "exchanges": [
                        {
                            "is_qref": True,
                            "flow_type": "Product flow",
                            "flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
                            "unit": "kg",
                        },
                        {
                            "is_qref": False,
                            "flow_type": "Product flow",
                            "flow_key": "3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000",
                            "unit": "m3",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        bad_unit = gate.check_package_closure(
            pkg,
            catalog_path=self.refs / "01_final_locked_flow_catalog_v2.csv",
            new_flows_path=self.refs / "06_new_flows_to_create_in_dw.csv",
            overlay_path=overlay_file,
            ef31_path=protected,
        )
        self.assertFalse(bad_unit["ok"])
        self.assertEqual([i["code"] for i in bad_unit["issues"]], ["exchange-unit-mismatch"])

        # Legacy HELD_M3 still blocked even with overlay present
        (pkg / "proc.json").write_text(
            json.dumps(
                {
                    "dataset_type": "process",
                    "uuid": "22222222-2222-2222-2222-222222222222",
                    "version": "01.01.000",
                    "exchanges": [
                        {
                            "is_qref": True,
                            "flow_type": "Product flow",
                            "flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
                            "unit": "kg",
                        },
                        {
                            "is_qref": False,
                            "flow_type": "Product flow",
                            "flow_key": "74839d3b-e031-4551-81f5-a9c0aa852515@01.01.000",
                            "unit": "m3",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        held = gate.check_package_closure(
            pkg,
            catalog_path=self.refs / "01_final_locked_flow_catalog_v2.csv",
            new_flows_path=self.refs / "06_new_flows_to_create_in_dw.csv",
            overlay_path=overlay_file,
            ef31_path=protected,
        )
        self.assertFalse(held["ok"])
        self.assertEqual([i["code"] for i in held["issues"]], ["forbidden-held-m3-flow"])

    def test_export_console_issue_schema_and_policy_sha256_binding(self):
        schema_path = ROOT / "schemas" / "console-action.schema.json"
        schema_doc = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema_doc["properties"]["schema"]["const"], "tiangong-lca-workbench.console-action-needed.v1")

        run_dir = self.root / "workspace" / "runs" / "P2-W1-039"
        run_dir.mkdir(parents=True)
        action_payload = {
            "schema": "tiangong-lca-workbench.console-action-needed.v1",
            "generated_at": "2026-11-26T10:52:00Z",
            "demand_id": "P2-W1-039",
            "wave": "Wave_1_Foundation",
            "priority": "P1",
            "persistence_status": "state0_saved_and_readback_verified",
            "net_new_artifacts": {
                "flow": {
                    "canonical_key": "cf_phosphoric_acid_74839d",
                    "uuid": "3d58da88-b639-49c7-b539-5d57b6ea730e",
                    "version": "01.00.000",
                    "reference_property": {"unit": "kg"},
                    "baseName_zh": "磷酸",
                    "baseName_en": "Phosphoric acid",
                },
                "process": {"uuid": "f36807dc-0705-46f8-a050-8115e09f5b63", "version": "01.00.000", "location": "CN"},
            },
            "post_publish_console_migration": {
                "action_type": "REPLACE_HELD_M3_FLOW_AND_CONVERT_EDGES",
                "legacy_held_flow": {
                    "uuid": "74839d3b-e031-4551-81f5-a9c0aa852515",
                    "version": "01.01.000",
                    "legacy_unit": "m3",
                },
                "replacement_clean_flow": "3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000",
                "affected_live_consumer_edge_count": 19,
                "conversion_standard": "GB/T 2091-2008",
                "conversion_factor_m3_to_kg": 1685.0,
                "audit_warning": "Inspect before multiplying by 1685.0.",
            },
        }
        (run_dir / "console_action_needed.json").write_text(json.dumps(action_payload), encoding="utf-8")

        md_out = self.root / "issue.md"
        rc, exported, err = self._run_demand("export-console-issue", "P2-W1-039", "--output", str(md_out))
        self.assertEqual(rc, 0, err)
        self.assertIn("needs-console", exported["labels"])
        self.assertIn("3d58da88-b639-49c7-b539-5d57b6ea730e@01.00.000", exported["suggested_title"])
        self.assertIn("74839d3b-e031-4551-81f5-a9c0aa852515@01.01.000", exported["markdown"])
        self.assertIn("1685.0", exported["markdown"])
        self.assertTrue(md_out.is_file())

        # Verify policy.json authoring_guardrails binds docs/data/mass-balance-checklist.md exact SHA-256
        policy = json.loads((ROOT / ".control" / "policy.json").read_text(encoding="utf-8"))
        guardrails = policy["authoring_guardrails"]
        doc_path = ROOT / guardrails["contract"]["path"]
        self.assertTrue(doc_path.is_file())
        actual_sha = hashlib.sha256(doc_path.read_bytes()).hexdigest()
        self.assertEqual(guardrails["contract"]["sha256"], actual_sha)

        # Verify policy.json waste_treatment_methodology binds docs/data/waste-treatment-methodology.md exact SHA-256
        waste_policy = policy["waste_treatment_methodology"]
        waste_doc_path = ROOT / waste_policy["contract"]["path"]
        self.assertTrue(waste_doc_path.is_file())
        actual_waste_sha = hashlib.sha256(waste_doc_path.read_bytes()).hexdigest()
        self.assertEqual(waste_policy["contract"]["sha256"], actual_waste_sha)

    def test_register_overlay_flow_validates_readback_methodology_and_bilingual(self):
        rb_uuid = "3d58da88-b639-49c7-b539-5d57b6ea730e"
        rb_ver = "01.01.000"
        clean_doc = {
            "flowDataSet": {
                "flowInformation": {
                    "dataSetInformation": {
                        "common:UUID": rb_uuid,
                        "name": {
                            "baseName": [{"@xml:lang": "zh", "#text": "磷酸"}, {"@xml:lang": "en", "#text": "Phosphoric acid"}],
                            "treatmentStandardsRoutes": [{"@xml:lang": "zh", "#text": "工业级"}, {"@xml:lang": "en", "#text": "industrial grade"}],
                            "mixAndLocationTypes": [{"@xml:lang": "zh", "#text": "生产混合"}, {"@xml:lang": "en", "#text": "production mix"}],
                        },
                        "classificationInformation": {
                            "common:classification": {
                                "@name": "CPC",
                                "common:class": [{"@level": "0", "@classId": "3", "#text": "Other transportable goods"}],
                            }
                        },
                        "common:generalComment": [
                            {"@xml:lang": "zh", "#text": "清洁磷酸产品流。"},
                            {"@xml:lang": "en", "#text": "Clean phosphoric acid product flow."},
                        ],
                    },
                    "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
                },
                "modellingAndValidation": {
                    "LCIMethod": {"typeOfDataSet": "Product flow"},
                    "complianceDeclarations": {
                        "compliance": {
                            "common:referenceToComplianceSystem": {
                                "@type": "source data set",
                                "@refObjectId": "d92a1a12-2545-49e2-a585-55c259997756",
                                "@version": "20.20.002",
                                "common:shortDescription": [{"@xml:lang": "zh", "#text": "ILCD合规"}, {"@xml:lang": "en", "#text": "ILCD compliance"}],
                            },
                            "common:approvalOfOverallCompliance": "Fully compliant",
                        }
                    },
                },
                "administrativeInformation": {
                    "dataEntryBy": {
                        "common:timeStamp": "2026-11-29T00:00:00Z",
                        "common:referenceToPersonOrEntityEnteringTheData": {
                            "@type": "contact data set",
                            "@refObjectId": "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
                            "@version": "01.00.001",
                            "common:shortDescription": [{"@xml:lang": "zh", "#text": "天工团队"}, {"@xml:lang": "en", "#text": "Tiangong Team"}],
                        },
                    },
                    "publicationAndOwnership": {
                        "common:dataSetVersion": rb_ver,
                        "common:permanentDataSetURI": f"https://lcdn.tiangong.earth/datasetdetail/flow.xhtml?uuid={rb_uuid}&version={rb_ver}",
                        "common:referenceToOwnershipOfDataSet": {
                            "@type": "contact data set",
                            "@refObjectId": "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
                            "@version": "01.00.001",
                            "common:shortDescription": [{"@xml:lang": "zh", "#text": "天工团队"}, {"@xml:lang": "en", "#text": "Tiangong Team"}],
                        },
                    },
                },
                "flowProperties": {
                    "flowProperty": {
                        "@dataSetInternalID": "0",
                        "meanValue": "1.0",
                        "referenceToFlowPropertyDataSet": {
                            "@type": "flow property data set",
                            "@refObjectId": "93a60a56-a3c8-11da-a746-0800200b9a66",
                            "@version": "03.00.003",
                            "common:shortDescription": [{"@xml:lang": "zh", "#text": "质量"}, {"@xml:lang": "en", "#text": "Mass"}],
                        },
                    }
                },
            }
        }
        bad_doc = json.loads(json.dumps(clean_doc))
        bad_doc["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"]["flowProperties"] = [
            {"@xml:lang": "zh", "#text": "质量计量（kg）"},
            {"@xml:lang": "en", "#text": "Mass basis (kg)"},
        ]
        bad_rb = self.root / "bad_readback.json"
        bad_rb.write_text(json.dumps(bad_doc), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "methodology/bilingual"):
            flow_registry.register_overlay_flow(
                self.root,
                canonical_flow_id="cf_upstream_acid",
                flow_key=f"{rb_uuid}@{rb_ver}",
                ref_unit="kg",
                origin_demand_id="P2-W1-UP",
                readback_ref=str(bad_rb),
            )

        clean_rb = self.root / "clean_readback.json"
        clean_rb.write_text(json.dumps(clean_doc), encoding="utf-8")
        entry = flow_registry.register_overlay_flow(
            self.root,
            canonical_flow_id="cf_upstream_acid",
            flow_key=f"{rb_uuid}@{rb_ver}",
            ref_unit="kg",
            origin_demand_id="P2-W1-UP",
            readback_ref=str(clean_rb),
        )
        self.assertEqual(entry["flow_key"], f"{rb_uuid}@{rb_ver}")

    def test_tracked_flow_guardrails_and_register_overlay_without_flow_lock_dir(self):
        guardrails_path = ROOT / ".control" / "flow-guardrails.json"
        raw = json.loads(guardrails_path.read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], flow_registry.FLOW_GUARDRAILS_SCHEMA)
        self.assertEqual(len(raw["forbidden_held_m3_flows"]), 7)
        self.assertEqual(len(raw["poisoned_providers"]), 10)

        loaded = flow_registry.load_flow_guardrails(ROOT)
        self.assertEqual(len(loaded["held_m3_keys"]), 7)
        self.assertEqual(len(loaded["poisoned_entities"]), 9)
        self.assertEqual(len(loaded["poisoned_flows"]), 10)

        empty_root = self.root / "clean_root"
        empty_root.mkdir()
        self.assertFalse((empty_root / "workspace" / "references" / "flow-lock-v2").exists())
        with self.assertRaisesRegex(ValueError, "HELD_M3"):
            flow_registry.register_overlay_flow(
                empty_root,
                canonical_flow_id="cf_phosphoric_acid_74839d",
                flow_key="74839d3b-e031-4551-81f5-a9c0aa852515@01.01.000",
                ref_unit="m3",
                origin_demand_id="P2-W1-039",
            )


if __name__ == "__main__":
    unittest.main()

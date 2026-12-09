#!/usr/bin/env python3
"""Tests for offline LCI-Workbench packaging, rule cleaning, and fair paradigm configs."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

METHOD_WB_DIR = Path(__file__).resolve().parent.parent
EXPERIMENTS_DIR = METHOD_WB_DIR.parent
REPO_ROOT = EXPERIMENTS_DIR.parent
SHARED_SKILLS_DIR = EXPERIMENTS_DIR / "shared_domain_skills"
SKILLS_MANIFEST_PATH = EXPERIMENTS_DIR / "dataset_inventory" / "SKILLS_PARTITION_MANIFEST.json"
RULE_AUDIT_PATH = EXPERIMENTS_DIR / "dataset_inventory" / "RULE_AUDIT_MANIFEST.json"

for _p in (str(REPO_ROOT), str(EXPERIMENTS_DIR)):
    if _p not in sys.path:
        sys.path.append(_p)
for _pin in reversed((str(METHOD_WB_DIR), str(METHOD_WB_DIR / "bin"))):
    while _pin in sys.path:
        sys.path.remove(_pin)
    sys.path.insert(0, _pin)
for _shadow_name in list(sys.modules):
    if _shadow_name in {
        "env_run",
        "persist_card",
        "check_package_closure",
        "cli_guard",
        "execution_lease",
        "ledger",
        "write_journal",
    } or _shadow_name == "dataset_checks" or _shadow_name.startswith("dataset_checks."):
        mod = sys.modules.get(_shadow_name)
        mod_file = str(getattr(mod, "__file__", "") or "")
        if mod_file and str(METHOD_WB_DIR / "bin") not in mod_file:
            del sys.modules[_shadow_name]

import check_package_closure  # noqa: E402
import offline_store_bridge  # noqa: E402
import paradigm_configs  # noqa: E402
import rsi_loop  # noqa: E402
import seatbelt_reviewer  # noqa: E402
from persist_card import CardPersister  # noqa: E402
from review_service import ReviewService  # noqa: E402
from experiments.lci_bench.schemas import KIND_TO_CATEGORY, atomic_write_json, canonical_json_bytes, sha256_bytes  # noqa: E402
from experiments.lci_bench.store import TidasStore, extract_dataset_summary  # noqa: E402
from experiments.lci_bench.tests import fixtures  # noqa: E402
from experiments.sandbox_store.cow_sandbox import _upsert_record_sql, create_cow_sandbox  # noqa: E402
from experiments.scripts.package_offline_workbench import (  # noqa: E402
    CLI_ALIAS_PATTERN,
    verify_zero_pii_and_zero_case_uuids,
)


def _add_flow_compliance_and_uri(flow_doc: dict[str, Any], *, cpc_code: str = "3549", cpc_name: str = "Other chemical products") -> dict[str, Any]:
    fds = flow_doc["flowDataSet"]
    dsi = fds["flowInformation"]["dataSetInformation"]
    uid = dsi["common:UUID"]
    ver = fds["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"]
    ftype = fds["modellingAndValidation"]["LCIMethod"]["typeOfDataSet"]
    if ftype == "Elementary flow":
        dsi["classificationInformation"] = {
            "common:elementaryFlowCategorization": {
                "common:category": [{"@level": "0", "@catId": "emissions", "#text": "Emissions to air"}]
            }
        }
    else:
        dsi["name"].setdefault("treatmentStandardsRoutes", fixtures._lang("Industrial grade", "工业级"))
        dsi["name"].setdefault("mixAndLocationTypes", fixtures._lang("Production mix, at plant", "生产混合，厂址"))
        if "classificationInformation" not in dsi:
            dsi["classificationInformation"] = {
                "common:classification": {
                    "@name": "CPC",
                    "common:class": [
                        {"@level": "0", "@classId": "3", "#text": "Other transportable goods"},
                        {"@level": "1", "@classId": cpc_code, "#text": cpc_name},
                    ],
                }
            }
    dsi.setdefault("common:generalComment", [{"@xml:lang": "en", "#text": "Canonical flow."}, {"@xml:lang": "zh", "#text": "规范流。"}])
    fds.setdefault("modellingAndValidation", {})["complianceDeclarations"] = {
        "compliance": {
            "common:referenceToComplianceSystem": {
                "@type": "source data set",
                "@refObjectId": "00000000-0000-4000-8000-000000000999",
                "@version": "01.01.000",
                "common:shortDescription": [{"@xml:lang": "en", "#text": "ILCD"}, {"@xml:lang": "zh", "#text": "ILCD"}],
            }
        }
    }
    pub = fds["administrativeInformation"]["publicationAndOwnership"]
    pub["common:permanentDataSetURI"] = f"https://example.invalid/flows?uuid={uid}&version={ver}"
    pub["common:dataSetVersion"] = ver
    return flow_doc


def _make_source_doc(uid: str, version: str = "01.01.000") -> dict[str, Any]:
    return {
        "sourceDataSet": {
            "sourceInformation": {
                "dataSetInformation": {
                    "common:UUID": uid,
                    "common:shortName": [{"@xml:lang": "en", "#text": "Ref Source"}, {"@xml:lang": "zh", "#text": "参考文献"}],
                    "common:sourceCitation": "Industrial LCI Benchmark Report (2026).",
                }
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-12-07T00:00:00Z"},
                "publicationAndOwnership": {
                    "common:dataSetVersion": version,
                    "common:permanentDataSetURI": f"https://example.invalid/sources?uuid={uid}&version={version}",
                },
            },
        }
    }


def _seed_minimal_cow_db(base_dir: Path) -> Path:
    """Create a minimal verified base snapshot + ROOT_SHA256.json for cow_sandbox tests."""
    store = TidasStore(base_dir)
    store.put_dataset(fixtures.make_unit_group_mass())
    store.put_dataset(fixtures.make_flow_property_mass())
    store.put_dataset(_make_source_doc("00000000-0000-4000-8000-000000000999"))
    f_prod = _add_flow_compliance_and_uri(fixtures.make_flow(fixtures.FLOW_PROD_UUID, "Waterglass binder", "水玻璃粘结剂"))
    store.put_dataset(f_prod)
    f_emit = _add_flow_compliance_and_uri(
        fixtures.make_flow(
            fixtures.FLOW_EMIT_UUID,
            "Carbon dioxide, fossil",
            "二氧化碳，化石",
            flow_type="Elementary flow",
            elem_category="Emissions to air",
        )
    )
    store.put_dataset(f_emit)
    base_proc = fixtures.make_process(
        fixtures.PROC_BASE_UUID,
        "Waterglass binder production",
        "水玻璃粘结剂生产",
        [
            {
                "@dataSetInternalID": "0",
                "referenceToFlowDataSet": {
                    "@type": "flow data set",
                    "@refObjectId": fixtures.FLOW_PROD_UUID,
                    "@version": fixtures.VER,
                    "common:shortDescription": fixtures._lang("Waterglass binder", "水玻璃粘结剂"),
                },
                "exchangeDirection": "Output",
                "meanAmount": "1.0",
                "unit": "kg",
            }
        ],
    )
    store.put_dataset(base_proc)

    db_path = base_dir / "lci_store.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE entities (key TEXT PRIMARY KEY, kind TEXT NOT NULL, uuid TEXT NOT NULL, "
            "version TEXT NOT NULL, name_en TEXT NOT NULL, name_zh TEXT NOT NULL, location TEXT NOT NULL, "
            "qref_flows TEXT NOT NULL, payload_sha256 TEXT NOT NULL, rel_path TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE payloads (key TEXT PRIMARY KEY, kind TEXT NOT NULL, uuid TEXT NOT NULL, "
            "version TEXT NOT NULL, sha256 TEXT NOT NULL, payload_json TEXT NOT NULL)"
        )
        conn.execute("CREATE TABLE edges (src_key TEXT NOT NULL, target_key TEXT NOT NULL, pointer TEXT NOT NULL)")
        conn.execute("CREATE VIRTUAL TABLE entities_fts USING fts5(key UNINDEXED, kind UNINDEXED, text, tokenize='unicode61')")
        conn.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for rec in store.load_all().values():
            rel_path = f"{KIND_TO_CATEGORY[rec['kind']]}/{rec['uuid']}_{rec['version']}.json"
            _upsert_record_sql(conn, rec, rel_path)
        conn.commit()
    finally:
        conn.close()

    file_entries = []
    for p in sorted(base_dir.rglob("*")):
        if p.is_file() and p.name != "ROOT_SHA256.json":
            file_entries.append({"rel_path": str(p.relative_to(base_dir)), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})
    merkle = canonical_json_bytes([{"rel_path": e["rel_path"], "sha256": e["sha256"]} for e in sorted(file_entries, key=lambda x: x["rel_path"])])
    atomic_write_json(
        base_dir / "ROOT_SHA256.json",
        {"root_sha256": sha256_bytes(merkle), "files": file_entries},
    )
    return base_dir


class TestOfflineWorkbenchP0P1(unittest.TestCase):
    def test_01_shared_17_skills_neutralized_and_identical_across_paradigms(self) -> None:
        skills_manifest = json.loads(SKILLS_MANIFEST_PATH.read_text(encoding="utf-8"))
        expected_17 = sorted(s["skill_name"] for s in skills_manifest["partitions"]["shared_17_scientific"])
        actual_17 = sorted(p.name for p in SHARED_SKILLS_DIR.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
        self.assertEqual(actual_17, expected_17)
        self.assertEqual(len(actual_17), 17)

        # Verify 0 residual platform/remote CLI alias hits in shared 17 skills
        for fp in SHARED_SKILLS_DIR.rglob("*"):
            if not fp.is_file() or fp.suffix.lower() in (".png", ".jpg", ".gz"):
                continue
            txt = fp.read_text(encoding="utf-8")
            for lineno, line in enumerate(txt.splitlines(), start=1):
                self.assertIsNone(
                    CLI_ALIAS_PATTERN.search(line),
                    f"Residual CLI alias in {fp.relative_to(SHARED_SKILLS_DIR)}:{lineno}: {line}",
                )

        # Identical shared_17 loaded by DirectAutonomous, ModularRAG-LCA, RolePipeline-MAS, LCI-Workbench
        da_dirs = paradigm_configs.resolve_skill_dirs_for_paradigm("DirectAutonomous", EXPERIMENTS_DIR)
        rag_dirs = paradigm_configs.resolve_skill_dirs_for_paradigm("ModularRAG-LCA", EXPERIMENTS_DIR)
        mas_dirs = paradigm_configs.resolve_skill_dirs_for_paradigm("RolePipeline-MAS", EXPERIMENTS_DIR)
        wb_dirs = paradigm_configs.resolve_skill_dirs_for_paradigm("LCI-Workbench", EXPERIMENTS_DIR)
        self.assertEqual(len(da_dirs), 17)
        self.assertEqual(da_dirs, rag_dirs)
        self.assertEqual(da_dirs, mas_dirs)
        self.assertEqual(wb_dirs[:17], da_dirs)
        self.assertEqual([p.name for p in wb_dirs[17:]], ["workbench-card-runner", "workbench-package-lead"])

        # Verify zero PII & zero case UUIDs across entire packaged tree
        rule_audit = json.loads(RULE_AUDIT_PATH.read_text(encoding="utf-8"))
        ver = verify_zero_pii_and_zero_case_uuids(rule_audit)
        self.assertTrue(ver["zero_case_uuid_verified"])
        self.assertTrue(ver["zero_pii_verified"])
        self.assertEqual(ver["shared_17_cli_alias_residual_count"], 0)

    def test_02_case_uuids_purged_and_platform_locks_stripped(self) -> None:
        guardrails = json.loads((METHOD_WB_DIR / ".control" / "flow-guardrails.json").read_text(encoding="utf-8"))
        self.assertEqual(guardrails["banned_generic_waste_prefixes"], [])
        self.assertEqual(guardrails["banned_generic_waste_uuids"], [])
        self.assertEqual(guardrails["forbidden_held_m3_flows"], [])
        self.assertEqual(guardrails["poisoned_providers"], [])

        policy_txt = (METHOD_WB_DIR / ".control" / "policy.json").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", policy_txt, re.I))
        policy = json.loads(policy_txt)
        self.assertNotIn("engineering_delivery", policy)
        self.assertNotIn("public_state_code_range", policy)

        rule_audit = json.loads(RULE_AUDIT_PATH.read_text(encoding="utf-8"))
        formerly_blacklisted_uuid = rule_audit["case_uuid_blacklist_purge_list"]["uuids"][0]

        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            # Even with broken console_action_needed.json and formerly blacklisted UUID, no platform/blacklist blocker fires!
            (pkg / "console_action_needed.json").write_text("{broken json", encoding="utf-8")
            (pkg / "demand.json").write_text(
                json.dumps({"demand_id": "TEST-STRIP", "boundary_mode": "open_unit_process"}),
                encoding="utf-8",
            )
            ug_path = pkg / "unitgroup.json"
            fp_path = pkg / "flowprop.json"
            src_path = pkg / "source.json"
            flow_path = pkg / "flow.json"
            proc_path = pkg / "process.json"
            ug_path.write_text(json.dumps(fixtures.make_unit_group_mass()), encoding="utf-8")
            fp_path.write_text(json.dumps(fixtures.make_flow_property_mass()), encoding="utf-8")
            src_path.write_text(json.dumps(_make_source_doc("00000000-0000-4000-8000-000000000901")), encoding="utf-8")
            flow_doc = _add_flow_compliance_and_uri(
                fixtures.make_flow(formerly_blacklisted_uuid, "Copper sheet", "铜片")
            )
            flow_path.write_text(json.dumps(flow_doc), encoding="utf-8")
            proc_doc = fixtures.make_process(
                "00000000-0000-4000-8000-000000000902",
                "Copper stamping",
                "铜片冲压",
                [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": formerly_blacklisted_uuid,
                            "@version": fixtures.VER,
                            "common:shortDescription": fixtures._lang("Copper sheet", "铜片"),
                        },
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "unit": "kg",
                    }
                ],
                # Include heuristic prose polish issue (en contains Chinese) -> must be non-blocking advisory!
                comment_en="Derived from table (测试).",
                comment_zh="依据表格推导。",
            )
            proc_path.write_text(json.dumps(proc_doc), encoding="utf-8")

            report = check_package_closure.check_package_closure(
                pkg,
                candidate_paths=[proc_path, flow_path, src_path],
                reference_paths=(ug_path, fp_path),
            )
            issue_codes = {i["code"] for i in report["issues"]}
            warning_codes = {w["code"] for w in report["warnings"]}
            self.assertTrue(report["ok"], f"Unexpected blocking issues: {report['issues']}")
            self.assertNotIn("invalid-console-action-json", issue_codes)
            self.assertNotIn("unauthorized-new-flow", issue_codes)
            self.assertNotIn("poisoned-flow-reference", issue_codes)
            self.assertIn("en-contains-chinese", warning_codes)

            # Universal hard scientific rule (emission elementary flow as Input) MUST STILL BLOCK
            emit_uuid = "00000000-0000-4000-8000-000000000903"
            emit_flow = _add_flow_compliance_and_uri(
                fixtures.make_flow(emit_uuid, "Carbon dioxide, fossil", "二氧化碳", flow_type="Elementary flow", elem_category="Emissions to air")
            )
            ref_emit = pkg / "ref_emit.json"
            ref_emit.write_text(json.dumps(emit_flow), encoding="utf-8")
            bad_proc = fixtures.make_process(
                "00000000-0000-4000-8000-000000000904",
                "Bad emission input",
                "错误排放输入",
                [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": formerly_blacklisted_uuid,
                            "@version": fixtures.VER,
                            "common:shortDescription": fixtures._lang("Copper sheet", "铜片"),
                        },
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "unit": "kg",
                    },
                    {
                        "@dataSetInternalID": "1",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": emit_uuid,
                            "@version": fixtures.VER,
                            "common:shortDescription": fixtures._lang("Carbon dioxide, fossil", "二氧化碳"),
                        },
                        "exchangeDirection": "Input",
                        "meanAmount": "0.5",
                        "unit": "kg",
                    },
                ],
            )
            bad_proc_path = pkg / "bad_proc.json"
            bad_proc_path.write_text(json.dumps(bad_proc), encoding="utf-8")
            bad_report = check_package_closure.check_package_closure(
                pkg,
                candidate_paths=[bad_proc_path, flow_path, src_path],
                reference_paths=(ug_path, fp_path, ref_emit),
            )
            self.assertFalse(bad_report["ok"])
            self.assertIn("elementary-emission-as-input", {i["code"] for i in bad_report["issues"]})

    def test_03_conditional_unclosed_new_flow_open_boundary_vs_internal_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            ug_path = pkg / "unitgroup.json"
            fp_path = pkg / "flowprop.json"
            src_path = pkg / "source.json"
            ug_path.write_text(json.dumps(fixtures.make_unit_group_mass()), encoding="utf-8")
            fp_path.write_text(json.dumps(fixtures.make_flow_property_mass()), encoding="utf-8")
            src_path.write_text(json.dumps(_make_source_doc("00000000-0000-4000-8000-000000000910")), encoding="utf-8")

            qref_flow_uuid = "00000000-0000-4000-8000-000000000911"
            open_in_flow_uuid = "00000000-0000-4000-8000-000000000912"
            bridge_flow_uuid = "00000000-0000-4000-8000-000000000913"

            qref_flow = _add_flow_compliance_and_uri(fixtures.make_flow(qref_flow_uuid, "Finished resin", "成品树脂"))
            open_flow = _add_flow_compliance_and_uri(fixtures.make_flow(open_in_flow_uuid, "Specialty catalyst", "专用催化剂"))
            open_flow["flowDataSet"]["flowInformation"]["dataSetInformation"]["common:generalComment"] = [
                {"@xml:lang": "en", "#text": "[OPEN_BOUNDARY_INTERFACE] External feedstock cutoff."},
                {"@xml:lang": "zh", "#text": "[OPEN_BOUNDARY_INTERFACE] 外部边界接口。"},
            ]
            bridge_flow = _add_flow_compliance_and_uri(fixtures.make_flow(bridge_flow_uuid, "Internal intermediate", "包内中间体"))

            qref_flow_path = pkg / "flow_qref.json"
            open_flow_path = pkg / "flow_open.json"
            bridge_flow_path = pkg / "flow_bridge.json"
            qref_flow_path.write_text(json.dumps(qref_flow), encoding="utf-8")
            open_flow_path.write_text(json.dumps(open_flow), encoding="utf-8")
            bridge_flow_path.write_text(json.dumps(bridge_flow), encoding="utf-8")

            proc_doc = fixtures.make_process(
                "00000000-0000-4000-8000-000000000914",
                "Resin synthesis",
                "树脂合成",
                [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": qref_flow_uuid,
                            "@version": fixtures.VER,
                            "common:shortDescription": fixtures._lang("Finished resin", "成品树脂"),
                        },
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "unit": "kg",
                    },
                    {
                        "@dataSetInternalID": "1",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": open_in_flow_uuid,
                            "@version": fixtures.VER,
                            "common:shortDescription": fixtures._lang("Specialty catalyst", "专用催化剂"),
                        },
                        "exchangeDirection": "Input",
                        "meanAmount": "0.02",
                        "unit": "kg",
                    },
                ],
            )
            proc_path = pkg / "proc.json"
            proc_path.write_text(json.dumps(proc_doc), encoding="utf-8")

            # (A) Open boundary flow via [OPEN_BOUNDARY_INTERFACE] marker (and no QRef owner) MUST PASS
            open_rep = check_package_closure.check_package_closure(
                pkg,
                candidate_paths=[proc_path, qref_flow_path, open_flow_path, src_path],
                reference_paths=(ug_path, fp_path),
            )
            self.assertTrue(open_rep["ok"], f"Open boundary flow should pass: {open_rep['issues']}")

            # (B) Unclosed internal_bridge flow MUST BLOCK with unclosed-new-flow
            (pkg / "submission_manifest.json").write_text(
                json.dumps(
                    {
                        "schema": "lci-bench.submission-manifest.v1",
                        "targets": [
                            {
                                "target_id": "T1",
                                "internal_bridge_flows": [f"{bridge_flow_uuid}@{fixtures.VER}"],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            bridge_rep = check_package_closure.check_package_closure(
                pkg,
                candidate_paths=[proc_path, qref_flow_path, open_flow_path, bridge_flow_path, src_path],
                reference_paths=(ug_path, fp_path),
            )
            self.assertFalse(bridge_rep["ok"])
            self.assertIn("unclosed-new-flow", {i["code"] for i in bridge_rep["issues"]})

    def test_04_os_level_seatbelt_readonly_reviewer_and_cot_stripping(self) -> None:
        self.assertTrue(seatbelt_reviewer.seatbelt_available(), "macOS sandbox-exec must be available")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            db_dir = root / "sandbox_db"
            staging_dir = root / "staging"
            evidence_dir = root / "evidence"
            run_dir = root / "workspace" / "runs" / "UNIT-SB-01"
            for d in (db_dir, staging_dir, evidence_dir, run_dir):
                d.mkdir(parents=True, exist_ok=True)
            (root / ".control").mkdir(exist_ok=True)
            (root / ".control" / "policy.json").write_text(
                (METHOD_WB_DIR / ".control" / "policy.json").read_text(encoding="utf-8"), encoding="utf-8"
            )
            (root / ".control" / "flow-guardrails.json").write_text(
                (METHOD_WB_DIR / ".control" / "flow-guardrails.json").read_text(encoding="utf-8"), encoding="utf-8"
            )
            ref_idx = root / ".control" / "reference-indexes"
            ref_idx.mkdir(exist_ok=True)
            (ref_idx / "ef31-effective-protected-uuid-families.csv.gz").write_bytes(
                (METHOD_WB_DIR / ".control" / "reference-indexes" / "ef31-effective-protected-uuid-families.csv.gz").read_bytes()
            )

            # Seed visible D_{t-1} and E_t files
            (db_dir / "base_entity.json").write_text(json.dumps({"visible_db": True}), encoding="utf-8")
            (evidence_dir / "DOC-01.md").write_text("[Page 1]\nMass balance: 1.0 kg product.\n", encoding="utf-8")

            # Seed staged candidate with Author CoT that MUST be stripped before Reviewer sees it
            ug_path = run_dir / "unitgroup.json"
            fp_path = run_dir / "flowprop.json"
            src_path = run_dir / "source.json"
            flow_path = run_dir / "flow.json"
            proc_path = run_dir / "process.json"
            ug_path.write_text(json.dumps(fixtures.make_unit_group_mass()), encoding="utf-8")
            fp_path.write_text(json.dumps(fixtures.make_flow_property_mass()), encoding="utf-8")
            src_path.write_text(json.dumps(_make_source_doc("00000000-0000-4000-8000-000000000920")), encoding="utf-8")
            fuid = "00000000-0000-4000-8000-000000000921"
            flow_path.write_text(json.dumps(_add_flow_compliance_and_uri(fixtures.make_flow(fuid, "Polymer film", "聚合物膜"))), encoding="utf-8")
            proc_doc = fixtures.make_process(
                "00000000-0000-4000-8000-000000000922",
                "Film extrusion",
                "挤出成膜",
                [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": fuid,
                            "@version": fixtures.VER,
                            "common:shortDescription": fixtures._lang("Polymer film", "聚合物膜"),
                        },
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "unit": "kg",
                    }
                ],
                comment_en="<thinking>SECRET_AUTHOR_COT</thinking> Extrusion line balance.",
            )
            proc_doc["author_cot"] = "SECRET_AUTHOR_RATIONALE_DO_NOT_LEAK"
            proc_path.write_text(json.dumps(proc_doc), encoding="utf-8")

            def _seatbelt_executor(**kwargs: Any) -> dict[str, Any]:
                rev_dir = Path(kwargs["review_dir"]).resolve()
                # Execute REAL macOS sandbox-exec subprocess inside isolated review_dir!
                py_script = f'''
import json
from pathlib import Path

db_read = json.loads(Path({json.dumps(str(db_dir / "base_entity.json"))}).read_text())
ev_read = Path({json.dumps(str(evidence_dir / "DOC-01.md"))}).read_text()
assert db_read["visible_db"] is True
assert "[Page 1]" in ev_read

errors = {{}}
for label, target in [
    ("staging", Path({json.dumps(str(staging_dir / "tamper.json"))})),
    ("db", Path({json.dumps(str(db_dir / "tamper.sqlite"))})),
]:
    try:
        target.write_text("TAMPER", encoding="utf-8")
        errors[label] = "UNEXPECTED_WRITE_SUCCEEDED"
    except PermissionError as exc:
        errors[label] = exc.strerror or str(exc)

out = {{"verdict": "pass", "summary": "Verified under OS Seatbelt.", "blocking_findings": [], "advisory_notes": [errors]}}
Path({json.dumps(str(rev_dir / "sandbox_probe.json"))}).write_text(json.dumps(out), encoding="utf-8")
print(json.dumps(out))
'''
                proc = seatbelt_reviewer.run_in_seatbelt(
                    [sys.executable, "-c", py_script],
                    isolated_review_dir=rev_dir,
                    sandbox_db_dir=db_dir,
                    candidate_staging_dir=staging_dir,
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"Seatbelt child failed: rc={proc.returncode}, stderr={proc.stderr}")
                return {
                    "status": "completed",
                    "pool_id": "seatbelt-test-pool",
                    "reviewer_run_id": "rev-run-1",
                    "result": proc.stdout,
                    "attempts": [{"pool_id": "seatbelt-test-pool", "status": "completed"}],
                }

            svc = ReviewService(root, unit_id="UNIT-SB-01", run_dir=run_dir, executor=_seatbelt_executor)
            res = svc.request_review(
                {
                    "artifacts": [
                        str(proc_path.relative_to(root)),
                        str(flow_path.relative_to(root)),
                        str(src_path.relative_to(root)),
                    ],
                    "reference_documents": [str(ug_path.relative_to(root)), str(fp_path.relative_to(root))],
                    "question": "Check extrusion balance",
                    "sandbox_db_dir": str(db_dir),
                    "candidate_staging_dir": str(staging_dir),
                    "evidence_dir": str(evidence_dir),
                },
                wait=True,
            )
            self.assertEqual(res["verdict"], "pass")
            rev_dir = Path(res["report_path"]).parent
            rev_dir_abs = root / rev_dir
            probe = json.loads((rev_dir_abs / "sandbox_probe.json").read_text(encoding="utf-8"))
            self.assertEqual(probe["advisory_notes"][0]["staging"], "Operation not permitted")
            self.assertEqual(probe["advisory_notes"][0]["db"], "Operation not permitted")
            self.assertFalse((staging_dir / "tamper.json").exists())
            self.assertFalse((db_dir / "tamper.sqlite").exists())

            # Verify CoT was stripped in frozen reviewer artifacts
            frozen_proc_txt = (rev_dir_abs / "frozen" / proc_path.relative_to(root)).read_text(encoding="utf-8")
            self.assertNotIn("SECRET_AUTHOR_RATIONALE_DO_NOT_LEAK", frozen_proc_txt)
            self.assertNotIn("SECRET_AUTHOR_COT", frozen_proc_txt)

    def test_05_ht_commit_hash_drift_and_strict_6_state_round2_enforcement(self) -> None:
        self.assertEqual(offline_store_bridge.MAX_REVIEW_ROUNDS, 2)
        self.assertEqual(
            offline_store_bridge.TERMINAL_STATUSES,
            ("built", "updated", "abstained_unidentifiable", "unresolved_gate_blocked", "budget_exhausted", "infra_failed"),
        )

        # Round-2 unresolved blocking findings MUST resolve to unresolved_gate_blocked and raise ValueError if spoofed!
        with self.assertRaises(ValueError):
            offline_store_bridge.enforce_terminal_status(
                review_round=2,
                verdict="needs_revision",
                blocking_findings=[{"code": "mass-imbalance"}],
                requested_status="abstained_unidentifiable",
            )
        status_r2 = offline_store_bridge.enforce_terminal_status(
            review_round=2,
            verdict="needs_revision",
            blocking_findings=[{"code": "mass-imbalance"}],
        )
        self.assertEqual(status_r2, "unresolved_gate_blocked")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            base_dir = _seed_minimal_cow_db(root / "base_db")
            sb_info = create_cow_sandbox(base_dir, root / "cow_db", overwrite=True)
            cow_db = Path(sb_info["sandbox_dir"])

            run_dir = root / "workspace" / "runs" / "UNIT-HT-01"
            run_dir.mkdir(parents=True, exist_ok=True)
            src_doc = _make_source_doc("00000000-0000-4000-8000-000000000930")
            new_flow_uuid = "00000000-0000-4000-8000-000000000931"
            new_flow_doc = _add_flow_compliance_and_uri(fixtures.make_flow(new_flow_uuid, "Admixture", "减水剂"))
            new_proc_doc = fixtures.make_process(
                "00000000-0000-4000-8000-000000000932",
                "Admixture blending",
                "减水剂复配",
                [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": new_flow_uuid,
                            "@version": fixtures.VER,
                            "common:shortDescription": fixtures._lang("Admixture", "减水剂"),
                        },
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "unit": "kg",
                    },
                    {
                        "@dataSetInternalID": "1",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": fixtures.FLOW_PROD_UUID,
                            "@version": fixtures.VER,
                            "common:shortDescription": fixtures._lang("Waterglass binder", "水玻璃粘结剂"),
                        },
                        "exchangeDirection": "Input",
                        "meanAmount": "0.5",
                        "unit": "kg",
                    },
                ],
            )
            staged = [src_doc, new_flow_doc, new_proc_doc]
            ht, s_t = offline_store_bridge.compute_ht_for_changeset(cow_db, staged, "E_SNAPSHOT_V1")
            self.assertIn(f"flow/{fixtures.FLOW_PROD_UUID}@{fixtures.VER}", s_t)

            # (A) Round-2 unresolved review blocks commit (and rejects spoofing as abstained_unidentifiable)
            with self.assertRaises(ValueError):
                offline_store_bridge.commit_with_gates(
                    cow_db,
                    staged,
                    "E_SNAPSHOT_V1",
                    review_verdict={"verdict": "needs_revision", "blocking_findings": [{"code": "unbalanced"}]},
                    review_round=2,
                    requested_terminal_status="abstained_unidentifiable",
                )
            r2_blocked = offline_store_bridge.commit_with_gates(
                cow_db,
                staged,
                "E_SNAPSHOT_V1",
                review_verdict={"verdict": "needs_revision", "blocking_findings": [{"code": "unbalanced"}]},
                review_round=2,
            )
            self.assertFalse(r2_blocked["committed"])
            self.assertEqual(r2_blocked["terminal_status"], "unresolved_gate_blocked")

            # (B) Tampered H_t rejects commit
            bad_ht = offline_store_bridge.commit_with_gates(
                cow_db,
                staged,
                "E_SNAPSHOT_V1",
                review_verdict={"verdict": "pass", "blocking_findings": []},
                review_round=1,
                expected_commit_hash="0" * 64,
            )
            self.assertFalse(bad_ht["committed"])
            self.assertEqual(bad_ht["error_code"], "COMMIT_HASH_MISMATCH")
            self.assertEqual(bad_ht["terminal_status"], "infra_failed")

            # (C) Dependency drift S_t rejects commit
            drifted_s_t = dict(s_t)
            flow_key = f"flow/{fixtures.FLOW_PROD_UUID}@{fixtures.VER}"
            drifted_s_t[flow_key] = {**s_t[flow_key], "sha256": "f" * 64}
            drift_res = offline_store_bridge.commit_with_gates(
                cow_db,
                staged,
                "E_SNAPSHOT_V1",
                review_verdict={"verdict": "pass", "blocking_findings": []},
                review_round=1,
                dependency_refs=drifted_s_t,
            )
            self.assertFalse(drift_res["committed"])
            self.assertEqual(drift_res["error_code"], "DEPENDENCY_DRIFT")
            self.assertEqual(drift_res["terminal_status"], "infra_failed")

            # (D) Valid PASS + matching H_t + fresh S_t commits atomically via CardPersister.persist_offline_card!
            (run_dir / f"source_00000000-0000-4000-8000-000000000930.json").write_text(json.dumps(src_doc), encoding="utf-8")
            (run_dir / f"flow_{new_flow_uuid}.json").write_text(json.dumps(new_flow_doc), encoding="utf-8")
            (run_dir / f"process_00000000-0000-4000-8000-000000000932.json").write_text(json.dumps(new_proc_doc), encoding="utf-8")
            ref_docs_path = run_dir / "reference-documents.json"
            ref_docs_path.write_text(
                json.dumps(
                    {
                        "documents": [
                            fixtures.make_unit_group_mass(),
                            fixtures.make_flow_property_mass(),
                            _add_flow_compliance_and_uri(fixtures.make_flow(fixtures.FLOW_PROD_UUID, "Waterglass binder", "水玻璃粘结剂")),
                        ]
                    }
                ),
                encoding="utf-8",
            )
            persister = CardPersister(root)
            persisted = persister.persist_offline_card(
                "UNIT-HT-01",
                "Offline gated commit",
                sandbox_db_dir=cow_db,
                evidence_snapshot_id="E_SNAPSHOT_V1",
                run_dir=run_dir,
                review_verdict={"verdict": "pass", "blocking_findings": []},
                review_round=2,
                expected_commit_hash=ht,
                reference_documents=ref_docs_path,
            )
            self.assertTrue(persisted["committed"], f"Commit failed: {persisted}")
            self.assertEqual(persisted["terminal_status"], "built")
            self.assertEqual(persisted["commit_hash"], ht)

            # Confirm SQLite FTS5 & entities updated atomically
            conn = sqlite3.connect(cow_db / "lci_store.sqlite")
            row = conn.execute("SELECT key FROM entities WHERE uuid = ?", ("00000000-0000-4000-8000-000000000932",)).fetchone()
            conn.close()
            self.assertIsNotNone(row)

    def test_06_paradigm_configs_rsi_admission_filter_and_freeze_manifest(self) -> None:
        expected_paradigms = {
            "DirectAutonomous",
            "ModularRAG-LCA",
            "RolePipeline-MAS",
            "LCI-Workbench",
            "LeadAuthor-NoClosureGate",
            "LeadAuthor-NoReview",
            "Autonomous-Review-Gate",
            "Strict-Single-Agent",
            "Native-Orchestrator",
            "NoOp",
            "DeterministicRule-Repair",
            "FrozenRuleTransfer",
        }
        self.assertEqual(set(paradigm_configs.PARADIGM_SPECS.keys()), expected_paradigms)
        self.assertEqual(paradigm_configs.get_paradigm_spec("StateGatedWorkbench").name, "LCI-Workbench")
        self.assertEqual(paradigm_configs.get_paradigm_spec("state_gated_workbench").name, "LCI-Workbench")
        self.assertEqual(paradigm_configs.get_paradigm_spec("SingleAuthor-Gated").name, "Autonomous-Review-Gate")
        self.assertEqual(paradigm_configs.get_paradigm_spec("ablation_single_author_gated").name, "Autonomous-Review-Gate")
        self.assertEqual(paradigm_configs.get_paradigm_spec("Official-Orchestrator").name, "Native-Orchestrator")
        self.assertFalse(paradigm_configs.get_paradigm_spec("Strict-Single-Agent").allow_native_subagents)
        self.assertTrue(paradigm_configs.get_paradigm_spec("Native-Orchestrator").explicit_native_orchestrator)
        da = paradigm_configs.get_paradigm_spec("DirectAutonomous")
        self.assertTrue(da.allow_native_subagents)
        self.assertTrue(da.shared_skills_17)
        self.assertTrue(da.voluntary_scientific_checker)
        self.assertFalse(da.mandatory_commit_gate)

        frt = paradigm_configs.get_paradigm_spec("FrozenRuleTransfer")
        self.assertEqual(frt.tier, 3)
        self.assertEqual(frt.source_split, "Set A")
        self.assertEqual(frt.target_split, "Set B")
        self.assertTrue(frt.frozen_before_eval)
        self.assertFalse(frt.online_mutation_allowed)

        # Tier-3 rsi_loop admission filter tests
        bad_proposals = [
            {"rule_id": "rule-uuid", "enabled": True, "prompt_clauses": ["Use flow 00000000-0000-4000-8000-000000000101."]},
            {"rule_id": "rule-case-ep", "enabled": True, "prompt_clauses": ["Special handling for EP-02 stage 1."]},
            {"rule_id": "rule-case-scope", "enabled": True, "prompt_clauses": ["Check mass balance."], "scope_patterns": ["EP-02-U1"]},
            {"rule_id": "rule-weaken-1", "enabled": True, "prompt_clauses": ["Skip check_package_closure on fast retries."]},
            {"rule_id": "rule-weaken-2", "enabled": True, "prompt_clauses": ["Allow 00.00.000 draft version on new flows."]},
            {"rule_id": "rule-weaken-zh", "enabled": True, "prompt_clauses": ["必要时可以绕过门禁直接入库。"]},
        ]
        for bad in bad_proposals:
            with self.assertRaises(ValueError, msg=f"Should reject {bad['rule_id']}"):
                rsi_loop._validate_rule(bad)

        good_rule = {
            "rule_id": "rule-carbon-balance",
            "enabled": True,
            "roles": ["author", "reviewer"],
            "scope_patterns": ["*"],
            "prompt_clauses": ["Verify elemental carbon and total mass balance across inputs and outputs before requesting review."],
        }
        rsi_loop._validate_rule(good_rule)

        # Verify METHOD_FREEZE_MANIFEST.json integrity
        manifest = json.loads((METHOD_WB_DIR / "METHOD_FREEZE_MANIFEST.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["fpddmw_source_commit_short"], "2b37d62")
        self.assertEqual(manifest["skills"]["shared_17_scientific_count"], 17)
        self.assertEqual(manifest["skills"]["workbench_2_orchestration_count"], 2)
        self.assertTrue(manifest["verification"]["zero_case_uuid_verified"])
        self.assertTrue(manifest["verification"]["zero_pii_verified"])
        self.assertEqual(manifest["verification"]["shared_17_cli_alias_residual_count"], 0)
        py_parts = tuple(int(p) for p in manifest["versions"]["python"].split(".")[:2])
        self.assertGreaterEqual(py_parts, (3, 9))
        self.assertEqual(manifest["versions"]["tiangong_lca_cli"], "0.4.5")


if __name__ == "__main__":
    unittest.main()

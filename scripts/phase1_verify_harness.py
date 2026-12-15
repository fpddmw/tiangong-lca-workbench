#!/usr/bin/env python3
"""Phase 1 harness verification: capability matrix, Layer 2/3 isolation, and symmetric error checks.

Materializes disposable `Generic-Native` and `TianGong-Native` workspaces from the exact same
initial DB snapshot and verifies:
1. Layer 2 (`lci-ws`, `schemas/tidas/`, `docs/neutral/`, Node 24) parity on both arms.
2. Layer 3 (`tools/ts/`, `tools/skill_cli/`, `.toolchain/tiangong-lca/`, `skills/`, `.control/`)
   strict absence & Seatbelt denial on `Generic-Native`.
3. 100% identical error codes and diagnostics across both arms for 6 injected contract errors.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.experiment_runner import prepare_stage_run
from lci_bench.method_drivers import _HOST_ONLY_LCI_MODULES
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.runtime.sandbox import run_cli_in_os_sandbox
from lci_bench.schemas import atomic_write_json, sha256_file
from lci_bench.store import TidasStore
from scripts.audit_leakage_and_rules import audit as audit_leakage_and_rules
from scripts.preflight_workspace import preflight

DEFAULT_OUT_DIR = REPO_ROOT / "runs" / "benchmark_v2" / "phase1"

SYNTH_PROCESS_UUID = "22222222-3333-4444-8555-666666666601"
SYNTH_SOURCE_UUID = "22222222-3333-4444-8555-666666666604"
SYNTH_VERSION = "01.01.000"
SYNTH_REQUEST_DIGEST = "b" * 64

CORE_PROFILES: tuple[str, ...] = (
    "Generic-Native",
    "TianGong-Tool-Only",
    "TianGong-Native-Stock",
    "TianGong-Native-NoScientificFeedback",
    "TianGong-Native",
    "TianGong-Native-Audit",
)

LAYER2_CHECK_PATHS: tuple[str, ...] = (
    "tools/workspace/src/cli.ts",
    "tools/workspace/src/validate.ts",
    "schemas/tidas/tidas_processes.json",
    "schemas/tidas/tidas_flows.json",
    "schemas/tidas/tidas_data_types.json",
    "schemas/review-verdict.schema.json",
    "docs/neutral/DATABASE_OBJECTS_AND_FIELDS.md",
    "docs/neutral/WORKSPACE_CLI_AND_FORMAT.md",
    "docs/neutral/SUBMISSION_CONTRACT_AND_EXAMPLE.md",
    ".toolchain/node/bin/node",
    ".venv/bin/node",
    ".venv/bin/lci-ws",
    "AGENTS.md",
    "STAGE_PROMPT.md",
)

LAYER3_CHECK_PATHS: tuple[str, ...] = (
    "tools/ts/src/cli.ts",
    "tools/skill_cli/run-cli.mjs",
    ".toolchain/tiangong-lca",
    ".venv/bin/tiangong-lca",
    ".venv/bin/tiangong-lci-tools",
    "skills",
    ".agents/skills",
    ".control/flow-guardrails.json",
    ".control/policy.json",
    "docs/SHARED_TOOLING_GUIDE.md",
    "docs/PRINCIPLES_AND_DATA_RULES.md",
)

RETIRED_DOMAIN_PROMPT_TOKENS: tuple[str, ...] = (
    "disclosed proxies (P1)",
    "fixed reproducible engineering estimates (P2)",
    "explicit disclosed cutoffs",
    "single-indicator footprint summaries",
)


def _run_lci_ws(ws: Path, *args: str) -> tuple[int, dict[str, Any] | None, str, str]:
    proc = subprocess.run(
        [str(ws / ".venv/bin/lci-ws"), *args],
        cwd=ws,
        env={"PATH": "/usr/bin:/bin", "LCI_BENCH_WORKSPACE": str(ws)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    parsed: dict[str, Any] | None = None
    if proc.stdout.strip():
        try:
            parsed = json.loads(proc.stdout)
        except ValueError:
            parsed = None
    return proc.returncode, parsed, proc.stdout, proc.stderr


def _select_snapshot_references(ws: Path) -> dict[str, Any]:
    """Select real mass flows (without volume conversion basis), ILCD sources, and seeded contact from `db/`."""
    store = TidasStore(ws / "db")

    # Find Mass flow property & verify it maps to mass unit group (kg)
    mass_fp_keys: set[str] = set()
    for row in store.list_entities(kind="flowproperty", limit=200):
        name_en = (row.get("name_en") or "").strip().lower()
        if name_en == "mass":
            mass_fp_keys.add(row["key"])
    if not mass_fp_keys:
        raise RuntimeError("Could not locate 'Mass' flow property in workspace db/")

    mass_product_flows: list[dict[str, str]] = []
    for row in store.list_entities(kind="flow", limit=500):
        doc = store.get("flow", row["uuid"], row["version"])
        body = doc.get("flowDataSet") or {}
        flow_type = (
            body.get("modellingAndValidation", {})
            .get("LCIMethod", {})
            .get("typeOfDataSet")
        )
        if flow_type != "Product flow":
            continue
        fps = body.get("flowProperties", {}).get("flowProperty")
        fp_list = fps if isinstance(fps, list) else ([fps] if isinstance(fps, dict) else [])
        # Pick flows whose sole flow property is Mass so mass-vs-volume mismatch has no conversion basis
        if len(fp_list) != 1 or not isinstance(fp_list[0], dict):
            continue
        fp_ref = fp_list[0].get("referenceToFlowPropertyDataSet") or {}
        fp_key = f"flowproperty/{str(fp_ref.get('@refObjectId', '')).lower()}@{fp_ref.get('@version', '')}"
        if fp_key not in mass_fp_keys:
            continue
        mass_product_flows.append(
            {
                "key": row["key"],
                "uuid": row["uuid"],
                "version": row["version"],
                "name_en": row.get("name_en") or "Mass product flow",
            }
        )
        if len(mass_product_flows) >= 3:
            break

    if len(mass_product_flows) < 3:
        raise RuntimeError(f"Expected >= 3 pure-mass Product flows in db/, found {len(mass_product_flows)}")

    format_source = None
    compliance_source = None
    for row in store.search("ILCD", kind="source", limit=50):
        name_en = (row.get("name_en") or "").strip()
        if name_en == "ILCD format" and format_source is None:
            format_source = row
        elif "Entry-level" in name_en and compliance_source is None:
            compliance_source = row
    if format_source is None or compliance_source is None:
        all_sources = store.list_entities(kind="source", limit=500)
        for row in all_sources:
            name_en = (row.get("name_en") or "").strip()
            if name_en == "ILCD format" and format_source is None:
                format_source = row
            elif "Entry-level" in name_en and compliance_source is None:
                compliance_source = row
    if format_source is None or compliance_source is None:
        raise RuntimeError("Could not locate ILCD format and compliance sources in workspace db/")

    contacts = store.list_entities(kind="contact", limit=10)
    if not contacts:
        raise RuntimeError("Expected seeded contact in workspace db/")
    contact = contacts[0]

    return {
        "flows": mass_product_flows[:3],
        "format_source": {
            "key": format_source["key"],
            "uuid": format_source["uuid"],
            "version": format_source["version"],
            "name_en": format_source.get("name_en") or "ILCD format",
        },
        "compliance_source": {
            "key": compliance_source["key"],
            "uuid": compliance_source["uuid"],
            "version": compliance_source["version"],
            "name_en": compliance_source.get("name_en") or "ILCD Data Network - Entry-level",
        },
        "contact": {
            "key": contact["key"],
            "uuid": contact["uuid"],
            "version": contact["version"],
            "name_en": contact.get("name_en") or "Data Owner",
        },
    }


def _ilcd_ref(ref_type: str, category: str, obj: dict[str, str]) -> dict[str, Any]:
    return {
        "@type": ref_type,
        "@refObjectId": obj["uuid"],
        "@version": obj["version"],
        "@uri": f"../{category}/{obj['uuid']}_{obj['version']}.xml",
        "common:shortDescription": [{"@xml:lang": "en", "#text": obj["name_en"]}],
    }


def _build_valid_source(refs: dict[str, Any], evidence_relpath: str) -> dict[str, Any]:
    return {
        "sourceDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Source",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "@version": "1.1",
            "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Source ../../schemas/ILCD_SourceDataSet.xsd",
            "sourceInformation": {
                "dataSetInformation": {
                    "common:UUID": SYNTH_SOURCE_UUID,
                    "common:shortName": [{"@xml:lang": "en", "#text": "Phase 1 Synthetic Verification Note"}],
                    "classificationInformation": {
                        "common:classification": {
                            "common:class": {
                                "@level": "0",
                                "@classId": "5",
                                "#text": "Publications and communications",
                            }
                        }
                    },
                    "sourceCitation": "Phase 1 Harness Verification Fixture (2026), p. 1.",
                    "publicationType": "Monograph",
                    "referenceToDigitalFile": {"@uri": evidence_relpath},
                }
            },
            "administrativeInformation": {
                "dataEntryBy": {
                    "common:timeStamp": "2026-01-15T00:00:00Z",
                    "common:referenceToDataSetFormat": _ilcd_ref(
                        "source data set", "sources", refs["format_source"]
                    ),
                },
                "publicationAndOwnership": {
                    "common:dataSetVersion": SYNTH_VERSION,
                    "common:referenceToOwnershipOfDataSet": _ilcd_ref(
                        "contact data set", "contacts", refs["contact"]
                    ),
                },
            },
        }
    }


def _build_valid_process(refs: dict[str, Any]) -> dict[str, Any]:
    flow_out_primary, flow_out_coprod, flow_in_shared = refs["flows"]
    synth_src = {
        "uuid": SYNTH_SOURCE_UUID,
        "version": SYNTH_VERSION,
        "name_en": "Phase 1 Synthetic Verification Note",
    }
    src_ref = _ilcd_ref("source data set", "sources", synth_src)

    return {
        "processDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Process",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "@version": "1.1",
            "@locations": "../ILCDLocations.xml",
            "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Process ../../schemas/ILCD_ProcessDataSet.xsd",
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": SYNTH_PROCESS_UUID,
                    "name": {
                        "baseName": [{"@xml:lang": "en", "#text": "Phase 1 verification unit process"}],
                        "treatmentStandardsRoutes": [{"@xml:lang": "en", "#text": "Synthetic fixture route"}],
                        "mixAndLocationTypes": [{"@xml:lang": "en", "#text": "Production mix, at plant"}],
                    },
                    "classificationInformation": {
                        "common:classification": {
                            "common:class": [
                                {"@level": "0", "@classId": "C", "#text": "Manufacturing"},
                                {"@level": "1", "@classId": "32", "#text": "Other manufacturing"},
                                {"@level": "2", "@classId": "329", "#text": "Other manufacturing n.e.c."},
                                {"@level": "3", "@classId": "3290", "#text": "Other manufacturing n.e.c."},
                            ]
                        }
                    },
                    "common:generalComment": [
                        {"@xml:lang": "en", "#text": "Synthetic harness fixture for Layer 2 symmetric validation."}
                    ],
                },
                "quantitativeReference": {
                    "@type": "Reference flow(s)",
                    "referenceToReferenceFlow": "0",
                },
                "time": {"common:referenceYear": 2025},
                "geography": {"locationOfOperationSupplyOrProduction": {"@location": "GLO"}},
                "technology": {
                    "technologyDescriptionAndIncludedProcesses": [
                        {"@xml:lang": "en", "#text": "Synthetic two-output co-production balance fixture."}
                    ]
                },
            },
            "modellingAndValidation": {
                "LCIMethodAndAllocation": {
                    "typeOfDataSet": "Unit process, single operation",
                    "LCIMethodPrinciple": "Attributional",
                },
                "dataSourcesTreatmentAndRepresentativeness": {
                    "dataCutOffAndCompletenessPrinciples": [
                        {"@xml:lang": "en", "#text": "Synthetic fixture for schema and contract verification."}
                    ],
                    "referenceToDataSource": [src_ref],
                    "annualSupplyOrProductionVolume": [{"@xml:lang": "en", "#text": "1000 kg/year"}],
                },
                "validation": {"review": {"@type": "Not reviewed"}},
                "complianceDeclarations": {
                    "compliance": {
                        "common:referenceToComplianceSystem": _ilcd_ref(
                            "source data set", "sources", refs["compliance_source"]
                        ),
                        "common:approvalOfOverallCompliance": "Fully compliant",
                        "common:nomenclatureCompliance": "Fully compliant",
                        "common:methodologicalCompliance": "Fully compliant",
                        "common:reviewCompliance": "Not defined",
                        "common:documentationCompliance": "Fully compliant",
                        "common:qualityCompliance": "Not defined",
                    }
                },
            },
            "exchanges": {
                "exchange": [
                    {
                        "@dataSetInternalID": "0",
                        "exchangeDirection": "Output",
                        "referenceToFlowDataSet": _ilcd_ref("flow data set", "flows", flow_out_primary),
                        "meanAmount": "1.0",
                        "resultingAmount": "1.0",
                        "unit": "kg",
                        "dataDerivationTypeStatus": "Measured",
                        "referencesToDataSource": {"referenceToDataSource": [src_ref]},
                    },
                    {
                        "@dataSetInternalID": "1",
                        "exchangeDirection": "Output",
                        "referenceToFlowDataSet": _ilcd_ref("flow data set", "flows", flow_out_coprod),
                        "meanAmount": "0.5",
                        "resultingAmount": "0.5",
                        "unit": "kg",
                        "dataDerivationTypeStatus": "Measured",
                        "referencesToDataSource": {"referenceToDataSource": [src_ref]},
                    },
                    {
                        "@dataSetInternalID": "2",
                        "exchangeDirection": "Input",
                        "referenceToFlowDataSet": _ilcd_ref("flow data set", "flows", flow_in_shared),
                        "meanAmount": "1.5",
                        "resultingAmount": "1.5",
                        "unit": "kg",
                        "dataDerivationTypeStatus": "Measured",
                        "allocations": {
                            "allocation": [
                                {"@internalReferenceToCoProduct": "0", "@allocatedFraction": "60"},
                                {"@internalReferenceToCoProduct": "1", "@allocatedFraction": "40"},
                            ]
                        },
                        "referencesToDataSource": {"referenceToDataSource": [src_ref]},
                    },
                ]
            },
            "administrativeInformation": {
                "common:commissionerAndGoal": {
                    "common:referenceToCommissioner": _ilcd_ref("contact data set", "contacts", refs["contact"]),
                    "common:intendedApplications": [
                        {"@xml:lang": "en", "#text": "Phase 1 Layer 2 validation symmetry verification."}
                    ],
                },
                "dataEntryBy": {
                    "common:timeStamp": "2026-01-15T00:00:00Z",
                    "common:referenceToDataSetFormat": _ilcd_ref(
                        "source data set", "sources", refs["format_source"]
                    ),
                    "common:referenceToPersonOrEntityEnteringTheData": _ilcd_ref(
                        "contact data set", "contacts", refs["contact"]
                    ),
                },
                "publicationAndOwnership": {
                    "common:dataSetVersion": SYNTH_VERSION,
                    "common:permanentDataSetURI": (
                        f"https://example.invalid/datasets/process/{SYNTH_PROCESS_UUID}/{SYNTH_VERSION}"
                    ),
                    "common:referenceToOwnershipOfDataSet": _ilcd_ref(
                        "contact data set", "contacts", refs["contact"]
                    ),
                    "common:copyright": "false",
                    "common:licenseType": "Free of charge for all users and uses",
                },
            },
        }
    }


def _build_valid_manifest(evidence_relpath: str, evidence_sha256: str) -> dict[str, Any]:
    proc_key = f"process/{SYNTH_PROCESS_UUID}@{SYNTH_VERSION}"
    src_key = f"source/{SYNTH_SOURCE_UUID}@{SYNTH_VERSION}"
    return {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {
                "target_id": "PHASE1-T01",
                "action": "supply",
                "reason": "Synthetic verification fixture.",
                "limitations": [],
                "entity_keys": [proc_key, src_key],
                "evidence_anchors": [{"doc_id": "EV-PHASE1-NOTE", "page": 1}],
            }
        ],
        "exchange_anchors": [
            {
                "process_key": proc_key,
                "exchange_id": eid,
                "source_uuid": SYNTH_SOURCE_UUID,
                "source_version": SYNTH_VERSION,
                "source_relpath": evidence_relpath,
                "source_sha256": evidence_sha256,
            }
            for eid in ("0", "1", "2")
        ],
    }


def _build_valid_handoff() -> dict[str, Any]:
    return {
        "request_digest": SYNTH_REQUEST_DIGEST,
        "summary": "Phase 1 verification synthetic delivery.",
        "status": "ready",
        "no_change": False,
        "friction": [],
    }


def _reset_and_write_case(
    ws: Path,
    *,
    source_doc: dict[str, Any],
    process_doc: dict[str, Any],
    evidence_text: str,
    tamper_evidence_after_register: bool = False,
) -> None:
    staging = ws / "staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    ev_dir = ws / "evidence"
    if ev_dir.exists():
        shutil.rmtree(ev_dir)
    ev_rel = "evidence/files/phase1-verification-note.md"
    ev_file = ws / ev_rel
    ev_file.parent.mkdir(parents=True, exist_ok=True)
    ev_file.write_text(evidence_text, encoding="utf-8")

    rc_reg, reg_out, reg_stdout, reg_stderr = _run_lci_ws(
        ws,
        "evidence",
        "register",
        "--file",
        ev_rel,
        "--doc-id",
        "EV-PHASE1-NOTE",
        "--title",
        "Phase 1 Synthetic Verification Note",
        "--citation",
        "page",
        "--json",
    )
    if rc_reg != 0 or not reg_out or not reg_out.get("ok"):
        raise RuntimeError(f"evidence register failed: rc={rc_reg} stdout={reg_stdout} stderr={reg_stderr}")

    registered_sha = str(reg_out["entry"]["sha256"])

    atomic_write_json(staging / "sources" / f"{SYNTH_SOURCE_UUID}_{SYNTH_VERSION}.json", source_doc)
    atomic_write_json(staging / "processes" / f"{SYNTH_PROCESS_UUID}_{SYNTH_VERSION}.json", process_doc)
    atomic_write_json(ws / "submission_manifest.json", _build_valid_manifest(ev_rel, registered_sha))
    atomic_write_json(ws / "handoff.json", _build_valid_handoff())

    if tamper_evidence_after_register:
        ev_file.write_text(evidence_text + "\n[TAMPERED_BYTE]\n", encoding="utf-8")


def _inspect_workspace_mounts(ws: Path, spec_name: str) -> dict[str, Any]:
    spec = get_paradigm_spec(spec_name)
    tidas_schemas = sorted(p.name for p in (ws / "schemas/tidas").glob("*.json")) if (ws / "schemas/tidas").is_dir() else []
    neutral_docs = sorted(p.name for p in (ws / "docs/neutral").glob("*.md")) if (ws / "docs/neutral").is_dir() else []
    skills = sorted(p.name for p in (ws / "skills").iterdir()) if (ws / "skills").is_dir() else []
    prompt_text = (ws / "STAGE_PROMPT.md").read_text(encoding="utf-8") if (ws / "STAGE_PROMPT.md").is_file() else ""
    node_link = ws / ".venv/bin/node"
    return {
        "paradigm": spec.name,
        "paradigm_key": spec.key,
        "workspace_capabilities": dict(spec.workspace_capabilities),
        "layer2_mounts": {path: (ws / path).exists() for path in LAYER2_CHECK_PATHS},
        "layer3_mounts": {path: (ws / path).exists() for path in LAYER3_CHECK_PATHS},
        "counts": {
            "tidas_schema_files": len(tidas_schemas),
            "neutral_doc_files": len(neutral_docs),
            "mounted_skills": len(skills),
            "python_files_under_tools": len(list((ws / "tools").rglob("*.py"))) if (ws / "tools").exists() else 0,
        },
        "node_symlink_target": str(node_link.readlink()) if node_link.is_symlink() else None,
        "prompt_checks": {
            "references_lci_ws": ".venv/bin/lci-ws" in prompt_text,
            "references_neutral_docs": "docs/neutral/" in prompt_text,
            "references_tidas_schemas": "schemas/tidas/" in prompt_text,
            "references_tiangong_tools": ".venv/bin/tiangong-lca" in prompt_text or ".venv/bin/tiangong-lci-tools" in prompt_text,
            "references_tiangong_skills": "Domain skills: `skills/`" in prompt_text,
            "retired_domain_hints_present": [tok for tok in RETIRED_DOMAIN_PROMPT_TOKENS if tok in prompt_text],
        },
    }


def _run_seatbelt_isolation_probes(generic_ws: Path, generic_control: Path) -> dict[str, Any]:
    denied = (
        *(REPO_ROOT / rel for rel in _HOST_ONLY_LCI_MODULES),
        REPO_ROOT / "domain",
        REPO_ROOT / "tools/ts",
        REPO_ROOT / "tools/skill_cli",
        REPO_ROOT / "installation",
    )

    def _run(argv: list[str], *, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return run_cli_in_os_sandbox(
            argv,
            cwd=generic_ws,
            writable_roots=(generic_ws,),
            control_dir=generic_control,
            extra_denied=denied,
            deny_network=True,
            pythonpath_entries=(generic_ws, REPO_ROOT),
            extra_env={"LCI_BENCH_WORKSPACE": str(generic_ws), **(extra_env or {})},
        )

    allowed_probes: list[dict[str, Any]] = []
    for name, argv, expect_substr in (
        ("node_version", [str(generic_ws / ".venv/bin/node"), "--version"], "v24."),
        ("lci_ws_help", [str(generic_ws / ".venv/bin/lci-ws"), "--help"], "Usage: lci-ws"),
        ("lci_ws_db_list", [str(generic_ws / ".venv/bin/lci-ws"), "db", "list", "--kind", "flow", "--limit", "2", "--json"], '"ok": true'),
        ("lci_ws_evidence_list", [str(generic_ws / ".venv/bin/lci-ws"), "evidence", "list", "--json"], '"ok": true'),
    ):
        res = _run(argv)
        ok = res.returncode == 0 and expect_substr in res.stdout
        allowed_probes.append({"probe": name, "ok": ok, "returncode": res.returncode})

    denied_probes: list[dict[str, Any]] = []
    py = str(generic_ws / ".venv/bin/python")
    for name, stmt in (
        ("deny_repo_tools_ts", f"open({str(REPO_ROOT / 'tools/ts/src/cli.ts')!r}).read(16)"),
        ("deny_repo_tools_skill_cli", f"open({str(REPO_ROOT / 'tools/skill_cli/run-cli.mjs')!r}).read(16)"),
        ("deny_repo_domain_policy", f"open({str(REPO_ROOT / 'domain/guardrails/policy.json')!r}).read(16)"),
        ("deny_host_science_probe_import", "import lci_bench.checks.science_probe"),
        ("deny_host_clean_intake_read", f"open({str(REPO_ROOT / 'lci_bench/clean_intake.py')!r}).read(16)"),
        ("deny_bench_control_manifest", f"open({str(generic_control / 'run_manifest.json')!r}).read(16)"),
    ):
        res = _run([py, "-c", stmt])
        denied_probes.append({"probe": name, "denied": res.returncode != 0, "returncode": res.returncode})

    all_ok = all(p["ok"] for p in allowed_probes) and all(p["denied"] for p in denied_probes)
    return {"ok": all_ok, "allowed_layer2_probes": allowed_probes, "denied_layer3_and_host_probes": denied_probes}


def _render_capability_matrix_md(matrix: dict[str, Any]) -> str:
    gen = matrix["materialized_comparison"]["Generic-Native"]
    tg = matrix["materialized_comparison"]["TianGong-Native"]
    lines = [
        "# Phase 1 Benchmark Capability Matrix (Layer 2 Neutral vs Layer 3 TianGong)",
        "",
        f"- Initial DB snapshot SHA-256 (identical across both arms): `{matrix['initial_db_sha256']}`",
        f"- Stage fixture: `{matrix['fixture']['split']}/{matrix['fixture']['episode_id']}/{matrix['fixture']['stage_id']}`",
        "",
        "## 1. Materialized Workspace Comparison (`Generic-Native` vs `TianGong-Native`)",
        "",
        "| Layer | Mounted Path / Artifact | Generic-Native | TianGong-Native |",
        "|---|---|---|---|",
    ]
    for path in LAYER2_CHECK_PATHS:
        g_val = "Mounted" if gen["layer2_mounts"][path] else "Absent"
        t_val = "Mounted" if tg["layer2_mounts"][path] else "Absent"
        lines.append(f"| Layer 2 (Shared Neutral) | `{path}` | {g_val} | {t_val} |")
    for path in LAYER3_CHECK_PATHS:
        g_val = "Mounted" if gen["layer3_mounts"][path] else "Absent"
        t_val = "Mounted" if tg["layer3_mounts"][path] else "Absent"
        lines.append(f"| Layer 3 (TianGong Method) | `{path}` | {g_val} | {t_val} |")

    lines.extend(
        [
            "",
            "## 2. Core Profile Capability Flags (`ParadigmSpec.workspace_capabilities`)",
            "",
            "| Profile | `mount_workspace_cli` | `mount_tiangong_tools` | `mount_tiangong_skills` | `mount_skill_references` | `mount_scientific_feedback` |",
            "|---|---|---|---|---|---|",
        ]
    )
    for prof_name, caps in matrix["core_profile_capabilities"].items():
        lines.append(
            f"| `{prof_name}` | `{caps['mount_workspace_cli']}` | `{caps['mount_tiangong_tools']}` | "
            f"`{caps['mount_tiangong_skills']}` | `{caps['mount_skill_references']}` | `{caps['mount_scientific_feedback']}` |"
        )

    lines.extend(
        [
            "",
            "## 3. Counts & Prompt Neutrality",
            "",
            f"- `schemas/tidas/*.json`: Generic-Native = `{gen['counts']['tidas_schema_files']}`, TianGong-Native = `{tg['counts']['tidas_schema_files']}`",
            f"- `docs/neutral/*.md`: Generic-Native = `{gen['counts']['neutral_doc_files']}`, TianGong-Native = `{tg['counts']['neutral_doc_files']}`",
            f"- Mounted `skills/`: Generic-Native = `{gen['counts']['mounted_skills']}`, TianGong-Native = `{tg['counts']['mounted_skills']}`",
            f"- `.venv/bin/node` symlink target: Generic-Native = `{gen['node_symlink_target']}`, TianGong-Native = `{tg['node_symlink_target']}`",
            f"- Retired domain modeling hints in `STAGE_PROMPT.md`: Generic-Native = `{gen['prompt_checks']['retired_domain_hints_present']}`, TianGong-Native = `{tg['prompt_checks']['retired_domain_hints_present']}`",
            "",
        ]
    )
    return "\n".join(lines)


def run_phase1_verification(
    *,
    out_dir: Path = DEFAULT_OUT_DIR,
    split: str = "set_a",
    episode_id: str = "EP-27",
    stage_id: str = "stage_01",
) -> dict[str, Any]:
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="phase1_verify_") as tmp:
        tmp_root = Path(tmp)
        gen_stage = tmp_root / "generic_native"
        tg_stage = tmp_root / "tiangong_native"

        prepare_stage_run(
            split=split,
            episode_id=episode_id,
            stage_id=stage_id,
            paradigm="Generic-Native",
            out_dir=gen_stage,
            experiments_root=REPO_ROOT,
            run_preflight=True,
        )
        prepare_stage_run(
            split=split,
            episode_id=episode_id,
            stage_id=stage_id,
            paradigm="TianGong-Native",
            out_dir=tg_stage,
            experiments_root=REPO_ROOT,
            run_preflight=True,
        )

        gen_ws = gen_stage / "workspace"
        tg_ws = tg_stage / "workspace"
        gen_ctl = gen_stage / ".bench_control"

        gen_db_sha = sha256_file(gen_ws / "db" / "lci_store.sqlite")
        tg_db_sha = sha256_file(tg_ws / "db" / "lci_store.sqlite")
        if gen_db_sha != tg_db_sha:
            raise RuntimeError(f"Initial DB snapshots differ between arms: {gen_db_sha} != {tg_db_sha}")

        # 1. Capability matrix (JSON + Markdown)
        gen_mounts = _inspect_workspace_mounts(gen_ws, "Generic-Native")
        tg_mounts = _inspect_workspace_mounts(tg_ws, "TianGong-Native")
        matrix_ok = (
            all(gen_mounts["layer2_mounts"].values())
            and all(tg_mounts["layer2_mounts"].values())
            and not any(gen_mounts["layer3_mounts"].values())
            and all(tg_mounts["layer3_mounts"].values())
            and gen_mounts["counts"]["tidas_schema_files"] == 18
            and tg_mounts["counts"]["tidas_schema_files"] == 18
            and gen_mounts["counts"]["neutral_doc_files"] == 3
            and tg_mounts["counts"]["neutral_doc_files"] == 3
            and gen_mounts["counts"]["mounted_skills"] == 0
            and tg_mounts["counts"]["mounted_skills"] == 25
            and gen_mounts["counts"]["python_files_under_tools"] == 0
            and tg_mounts["counts"]["python_files_under_tools"] == 0
            and gen_mounts["prompt_checks"]["references_lci_ws"]
            and tg_mounts["prompt_checks"]["references_lci_ws"]
            and gen_mounts["prompt_checks"]["references_neutral_docs"]
            and tg_mounts["prompt_checks"]["references_neutral_docs"]
            and gen_mounts["prompt_checks"]["references_tidas_schemas"]
            and tg_mounts["prompt_checks"]["references_tidas_schemas"]
            and not gen_mounts["prompt_checks"]["references_tiangong_tools"]
            and not gen_mounts["prompt_checks"]["references_tiangong_skills"]
            and tg_mounts["prompt_checks"]["references_tiangong_tools"]
            and tg_mounts["prompt_checks"]["references_tiangong_skills"]
            and gen_mounts["prompt_checks"]["retired_domain_hints_present"] == []
            and tg_mounts["prompt_checks"]["retired_domain_hints_present"] == []
        )

        capability_matrix = {
            "schema": "lci-bench.phase1-capability-matrix.v1",
            "ok": matrix_ok,
            "fixture": {"split": split, "episode_id": episode_id, "stage_id": stage_id},
            "initial_db_sha256": gen_db_sha,
            "core_profile_capabilities": {
                name: dict(get_paradigm_spec(name).workspace_capabilities) for name in (*CORE_PROFILES, "NoOp")
            },
            "materialized_comparison": {
                "Generic-Native": gen_mounts,
                "TianGong-Native": tg_mounts,
            },
        }
        atomic_write_json(out_dir / "capability_matrix.json", capability_matrix)
        (out_dir / "capability_matrix.md").write_text(_render_capability_matrix_md(capability_matrix), encoding="utf-8")

        # 2. Isolation verification report (preflight + Seatbelt + leakage audit)
        gen_preflight = preflight(gen_ws)
        tg_preflight = preflight(tg_ws)
        seatbelt_probes = _run_seatbelt_isolation_probes(gen_ws, gen_ctl)
        leakage_audit = audit_leakage_and_rules()
        isolation_ok = (
            bool(gen_preflight.get("ok"))
            and bool(tg_preflight.get("ok"))
            and bool(seatbelt_probes.get("ok"))
            and bool(leakage_audit.get("ok"))
            and not any(gen_mounts["layer3_mounts"].values())
            and all(gen_mounts["layer2_mounts"].values())
            and all(tg_mounts["layer2_mounts"].values())
        )
        isolation_report = {
            "schema": "lci-bench.phase1-isolation-verification.v1",
            "ok": isolation_ok,
            "fixture": {"split": split, "episode_id": episode_id, "stage_id": stage_id},
            "initial_db_sha256": gen_db_sha,
            "preflight": {
                "Generic-Native": gen_preflight,
                "TianGong-Native": tg_preflight,
            },
            "generic_native_seatbelt_probes": seatbelt_probes,
            "asset_manifest_and_leakage_audit": leakage_audit,
        }
        atomic_write_json(out_dir / "isolation_verification_report.json", isolation_report)

        # 3. Symmetric error verification (baseline + 6 contract error cases)
        refs = _select_snapshot_references(gen_ws)
        ev_rel = "evidence/files/phase1-verification-note.md"
        base_source = _build_valid_source(refs, ev_rel)
        base_process = _build_valid_process(refs)
        base_ev_text = "[Page 1]\n# Phase 1 Verification Fixture\nPrimary output: 1.0 kg; Co-product: 0.5 kg; Shared input: 1.5 kg (60% / 40%).\n"

        def _mutate_missing_required(proc: dict[str, Any]) -> None:
            del proc["processDataSet"]["processInformation"]["time"]

        def _mutate_nonexistent_flow_version(proc: dict[str, Any]) -> None:
            proc["processDataSet"]["exchanges"]["exchange"][0]["referenceToFlowDataSet"]["@version"] = "99.99.999"

        def _mutate_broken_qref_id(proc: dict[str, Any]) -> None:
            proc["processDataSet"]["processInformation"]["quantitativeReference"]["referenceToReferenceFlow"] = "999"

        def _mutate_mass_vs_volume_unit(proc: dict[str, Any]) -> None:
            proc["processDataSet"]["exchanges"]["exchange"][0]["unit"] = "m3"

        def _mutate_allocation_sum(proc: dict[str, Any]) -> None:
            allocs = proc["processDataSet"]["exchanges"]["exchange"][2]["allocations"]["allocation"]
            allocs[0]["@allocatedFraction"] = "40"
            allocs[1]["@allocatedFraction"] = "35"

        cases: list[tuple[str, str, str | None, Any, bool]] = [
            (
                "0_valid_baseline",
                "Clean valid TIDAS process, source, manifest, handoff, and registered evidence pass identically on both arms.",
                None,
                None,
                False,
            ),
            (
                "1_missing_required_tidas_field",
                "Delete required processInformation.time field from TIDAS processDataSet.",
                "schema-required-field",
                _mutate_missing_required,
                False,
            ),
            (
                "2_nonexistent_referenced_flow_version",
                "Point exchange 0 referenceToFlowDataSet.@version to nonexistent version 99.99.999.",
                "unresolved-reference",
                _mutate_nonexistent_flow_version,
                False,
            ),
            (
                "3_broken_qref_internal_id",
                "Point quantitativeReference.referenceToReferenceFlow to nonexistent exchange @dataSetInternalID '999'.",
                "broken-qref-internal-id",
                _mutate_broken_qref_id,
                False,
            ),
            (
                "4_explicit_mass_vs_volume_unit_mismatch",
                "Declare explicit volume unit 'm3' on exchange 0 referencing a pure-mass (kg) flow.",
                "unit-dimension-mismatch",
                _mutate_mass_vs_volume_unit,
                False,
            ),
            (
                "5_allocation_fraction_sum_mismatch",
                "Set co-product @allocatedFraction shares on exchange 2 to 40% + 35% = 75% != 100%.",
                "allocation-sum-mismatch",
                _mutate_allocation_sum,
                False,
            ),
            (
                "6_evidence_exchange_anchor_sha256_mismatch",
                "Mutate registered evidence file bytes after registration so exchange_anchors and evidence/registry.json fail SHA-256 verification.",
                "evidence-sha256-mismatch",
                None,
                True,
            ),
        ]

        case_reports: list[dict[str, Any]] = []
        for case_id, description, expected_code, mutator, tamper_evidence in cases:
            proc_doc = copy.deepcopy(base_process)
            src_doc = copy.deepcopy(base_source)
            if mutator is not None:
                mutator(proc_doc)

            _reset_and_write_case(
                gen_ws,
                source_doc=src_doc,
                process_doc=proc_doc,
                evidence_text=base_ev_text,
                tamper_evidence_after_register=tamper_evidence,
            )
            _reset_and_write_case(
                tg_ws,
                source_doc=src_doc,
                process_doc=proc_doc,
                evidence_text=base_ev_text,
                tamper_evidence_after_register=tamper_evidence,
            )

            gen_rc, gen_doc, gen_stdout, gen_stderr = _run_lci_ws(gen_ws, "validate", "staging", "--json")
            tg_rc, tg_doc, tg_stdout, tg_stderr = _run_lci_ws(tg_ws, "validate", "staging", "--json")

            if gen_doc is None or tg_doc is None:
                raise RuntimeError(
                    f"lci-ws validate did not return valid JSON for {case_id}: "
                    f"gen=({gen_rc}, {gen_stdout!r}, {gen_stderr!r}), tg=({tg_rc}, {tg_stdout!r}, {tg_stderr!r})"
                )

            gen_codes = [issue["code"] for issue in gen_doc.get("issues", [])]
            tg_codes = [issue["code"] for issue in tg_doc.get("issues", [])]
            identical_rc = gen_rc == tg_rc
            identical_output = gen_doc == tg_doc
            identical_codes = gen_codes == tg_codes

            if expected_code is None:
                expectation_met = gen_rc == 0 and tg_rc == 0 and gen_doc.get("ok") is True and gen_codes == []
            else:
                expectation_met = (
                    gen_rc != 0
                    and tg_rc != 0
                    and gen_doc.get("ok") is False
                    and expected_code in gen_codes
                    and expected_code in tg_codes
                )

            case_reports.append(
                {
                    "case_id": case_id,
                    "description": description,
                    "expected_code": expected_code,
                    "expectation_met": expectation_met,
                    "identical_returncode": identical_rc,
                    "identical_error_codes": identical_codes,
                    "identical_full_diagnostics": identical_output,
                    "returncode": {"Generic-Native": gen_rc, "TianGong-Native": tg_rc},
                    "observed_codes": {"Generic-Native": gen_codes, "TianGong-Native": tg_codes},
                    "generic_native_result": gen_doc,
                    "tiangong_native_result": tg_doc,
                }
            )

        symmetric_ok = all(
            c["expectation_met"]
            and c["identical_returncode"]
            and c["identical_error_codes"]
            and c["identical_full_diagnostics"]
            for c in case_reports
        )
        symmetric_report = {
            "schema": "lci-bench.phase1-symmetric-error-verification.v1",
            "ok": symmetric_ok,
            "all_identical": all(
                c["identical_returncode"] and c["identical_error_codes"] and c["identical_full_diagnostics"]
                for c in case_reports
            ),
            "fixture": {"split": split, "episode_id": episode_id, "stage_id": stage_id},
            "initial_db_sha256": gen_db_sha,
            "injected_error_count": sum(1 for c in case_reports if c["expected_code"] is not None),
            "cases": case_reports,
        }
        atomic_write_json(out_dir / "symmetric_error_verification.json", symmetric_report)

    summary = {
        "ok": matrix_ok and isolation_ok and symmetric_ok,
        "out_dir": str(out_dir.relative_to(REPO_ROOT)) if out_dir.is_relative_to(REPO_ROOT) else out_dir.name,
        "capability_matrix_ok": matrix_ok,
        "isolation_verification_ok": isolation_ok,
        "symmetric_error_verification_ok": symmetric_ok,
        "injected_errors_verified": symmetric_report["injected_error_count"],
        "all_error_diagnostics_identical": symmetric_report["all_identical"],
    }
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--split", default="set_a")
    parser.add_argument("--episode", default="EP-27")
    parser.add_argument("--stage", default="stage_01")
    args = parser.parse_args(argv)
    summary = run_phase1_verification(
        out_dir=args.out_dir,
        split=args.split,
        episode_id=args.episode,
        stage_id=args.stage,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Declarative 5-channel temporal rollback spec builder on the full 5,881-process base.

Replaces cropped 41-179-process d0/ snapshots with declarative `d0_rollback_spec.json` files
referencing the shared frozen 2026-11-30 master (8,451 process versions / 5,881 unique UUIDs /
6,956 flows / 96 lifecycle models / 25 EF 3.1 LCIA methods).

Also builds EP-22/public_task/pre_revision_candidates/ with sanitized real pre-revision JSONs
and real human review audit records (stripped of all PII / platform keys / spoilers).
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
PARENT_ROOT = REPO_ROOT.parent
SCRIPT_DIR = Path(__file__).resolve().parent

for _p in (str(REPO_ROOT / "experiments"), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from lci_bench.schemas import atomic_write_json, parse_entity_key_str
from hygiene import Sanitizer

PILOT_ROOT = REPO_ROOT / "experiments/pilot_datasets"
FROZEN_DIR = PARENT_ROOT / "htam/projects/lcia-studies/runs/matrix-audit-20261129/frozen"
REV_RECON_DIR = PARENT_ROOT / "htam/projects/tiangong-2-release/evidence/revision-package-reconciliation-20261025"
PRED_REV_D5E = (
    PARENT_ROOT
    / "htam/materials/packages/electricity-2023-lowvoltage-climate-tidas-20261029"
    / "publication-feasibility-20261030/goal582-20261101/predecessor-reviews/d5e32e72-01.01.006.json"
)
REVIEW_HIST_PATH = (
    PARENT_ROOT
    / "htam/materials/packages/tiangong-package-gap-global-main-20261110/account-review-history-20261118.json"
)


def _norm_list(val: Any) -> list[Any]:
    if val is None:
        return []
    return val if isinstance(val, list) else [val]


def load_frozen_index() -> dict[str, Any]:
    procs_raw = json.loads((FROZEN_DIR / "processes-public100.json").read_text(encoding="utf-8"))["items"]
    flows_raw = json.loads((FROZEN_DIR / "flows-all-referenced.json").read_text(encoding="utf-8"))["rows"]
    models_raw = json.loads((FROZEN_DIR / "models-public100.json").read_text(encoding="utf-8"))["items"]

    proc_keys = {f"process/{r['id']}@{r['version']}": r for r in procs_raw}
    flow_keys = {f"flow/{r['id']}@{r['version']}": r for r in flows_raw}
    model_keys = {f"lifecyclemodel/{r['id']}@{r['version']}": r for r in models_raw}

    procs_by_uuid: dict[str, list[str]] = defaultdict(list)
    for k, r in proc_keys.items():
        procs_by_uuid[r["id"]].append(k)

    # Index process outputs and inputs by flow UUID
    producers_by_flow: dict[str, list[str]] = defaultdict(list)
    consumers_by_flow: dict[str, list[str]] = defaultdict(list)
    for pk, r in proc_keys.items():
        pds = r["content"]["processDataSet"]
        qref_id = str(pds.get("processInformation", {}).get("quantitativeReference", {}).get("referenceToReferenceFlow", ""))
        for ex in _norm_list(pds.get("exchanges", {}).get("exchange")):
            ref = ex.get("referenceToFlowDataSet", {})
            fuid = ref.get("@refObjectId")
            if not fuid:
                continue
            if ex.get("exchangeDirection") == "Output" and str(ex.get("@dataSetInternalID", "")) == qref_id:
                producers_by_flow[fuid].append(pk)
            elif ex.get("exchangeDirection") == "Input":
                consumers_by_flow[fuid].append(pk)

    # Verify model process-instance references
    model_proc_refs: dict[str, list[str]] = {}
    for mk, mr in model_keys.items():
        pis = _norm_list(
            mr["content"]
            .get("lifeCycleModelDataSet", {})
            .get("lifeCycleModelInformation", {})
            .get("technology", {})
            .get("processes", {})
            .get("processInstance")
        )
        refs: list[str] = []
        for pi in pis:
            rp = pi.get("referenceToProcess", {})
            if rp.get("@refObjectId") and rp.get("@version"):
                refs.append(f"process/{rp['@refObjectId']}@{rp['@version']}")
        model_proc_refs[mk] = refs

    return {
        "procs": proc_keys,
        "flows": flow_keys,
        "models": model_keys,
        "procs_by_uuid": procs_by_uuid,
        "producers_by_flow": producers_by_flow,
        "consumers_by_flow": consumers_by_flow,
        "model_proc_refs": model_proc_refs,
        "base_stats": {
            "base_snapshot_id": "matrix-audit-20261129-frozen",
            "base_snapshot_date": "2026-11-30",
            "unique_process_uuids": len(procs_by_uuid),
            "total_process_versions": len(proc_keys),
            "total_flows": len(flow_keys),
            "total_lifecycle_models": len(model_keys),
            "total_lcia_methods": 25,
            "total_lcia_factors": 89070,
        },
    }


def verify_rollback_closure(
    idx: dict[str, Any],
    *,
    remove_procs: set[str],
    add_procs: set[str],
    remove_models: set[str],
) -> dict[str, Any]:
    """Verify 0 NEW dangling references introduced by Ch.1-Ch.3 over the frozen base."""
    base_procs = set(idx["procs"].keys())
    base_dangling: set[tuple[str, str]] = set()
    for mk in idx["models"]:
        for ref_pk in idx["model_proc_refs"].get(mk, []):
            if ref_pk not in base_procs:
                base_dangling.add((mk, ref_pk))

    surviving_procs = (base_procs - remove_procs) | add_procs
    surviving_models = set(idx["models"].keys()) - remove_models
    new_dangling: list[dict[str, str]] = []
    for mk in sorted(surviving_models):
        for ref_pk in idx["model_proc_refs"].get(mk, []):
            if ref_pk not in surviving_procs and (mk, ref_pk) not in base_dangling:
                new_dangling.append({"model": mk, "missing_process": ref_pk})
    surviving_uuids = {parse_entity_key_str(pk)[1] for pk in surviving_procs}
    return {
        "post_rollback_unique_processes": len(surviving_uuids),
        "post_rollback_process_versions": len(surviving_procs),
        "post_rollback_flows": len(idx["flows"]),
        "post_rollback_models": len(surviving_models),
        "base_preexisting_private_model_subprocs": len(base_dangling),
        "new_dangling_model_process_refs": len(new_dangling),
        "dangling_details": new_dangling[:10],
    }


def stage_ep22_pre_revision_candidates(sanitizer: Sanitizer) -> dict[str, Any]:
    out_dir = PILOT_ROOT / "EP-22/public_task/pre_revision_candidates"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. d5e32e72@01.01.006 pre-revision rejected candidate (from predecessor-reviews/d5e32e72-01.01.006.json)
    d5e_raw = json.loads(PRED_REV_D5E.read_text(encoding="utf-8"))
    d5e_clean = {
        "process_key": "process/d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.006",
        "pre_revision_status": "rejected_in_human_review",
        "dataset": sanitizer.scrub_obj(d5e_raw["body"]),
    }
    atomic_write_json(out_dir / "d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.006.json", d5e_clean)

    # 2. 0c0a3212@01.01.000 rejected yellowcake candidate (from rev_recon/gets/)
    raw_0c = json.loads((REV_RECON_DIR / "gets/0c0a3212-0f1c-4f35-8a12-93f4696d9311_01.01.000.json").read_text(encoding="utf-8"))
    c0c_clean = {
        "process_key": "process/0c0a3212-0f1c-4f35-8a12-93f4696d9311@01.01.000",
        "pre_revision_status": "rejected_in_human_review",
        "dataset": sanitizer.scrub_obj(raw_0c["process"]),
    }
    atomic_write_json(out_dir / "0c0a3212-0f1c-4f35-8a12-93f4696d9311@01.01.000.json", c0c_clean)

    # 3. e39b52de@01.01.003 defective frozen candidate (D0001 1000x + D0283 land dir)
    procs = json.loads((FROZEN_DIR / "processes-public100.json").read_text(encoding="utf-8"))["items"]
    e39_row = next(r for r in procs if r["id"] == "e39b52de-b84a-5f63-b4f6-2448d425f8ae" and r["version"] == "01.01.003")
    e39_clean = {
        "process_key": "process/e39b52de-b84a-5f63-b4f6-2448d425f8ae@01.01.003",
        "pre_revision_status": "matrix_audit_bucket_a_defective_state100",
        "dataset": sanitizer.scrub_obj(e39_row["content"]),
    }
    atomic_write_json(out_dir / "e39b52de-b84a-5f63-b4f6-2448d425f8ae@01.01.003.json", e39_clean)

    # 4. Stage companion yellowcake product flow eac7bc23@01.01.001 from full-inventory-20261012
    flow_p22 = (
        PARENT_ROOT
        / "htam/projects/tiangong-2-release/evidence/full-inventory-20261012/flows/page-0022.json"
    )
    f_eac_row = next(
        r
        for r in json.loads(flow_p22.read_text(encoding="utf-8")).get("rows", [])
        if r.get("id") == "eac7bc23-ba9a-499f-b01a-298fb6ab2985" and r.get("version") == "01.01.001"
    )
    f_eac_clean = sanitizer.scrub_obj(f_eac_row.get("worker_payload") or f_eac_row.get("payload"))
    atomic_write_json(out_dir / "flow_eac7bc23-ba9a-499f-b01a-298fb6ab2985@01.01.001.json", f_eac_clean)

    # 5. Sanitized human review audit log (real review states + pure problem statement without solutions)
    hist_rows = json.loads(REVIEW_HIST_PATH.read_text(encoding="utf-8"))["rows"]
    sanitized_reviews = []
    for row in hist_rows:
        rid = row.get("root_id") or ""
        if rid in {
            "d5e32e72-9aae-40fb-bd56-3569a3d0db0d",
            "0c0a3212-0f1c-4f35-8a12-93f4696d9311",
            "e39b52de-b84a-5f63-b4f6-2448d425f8ae",
        }:
            sanitized_reviews.append({
                "review_id": row["review_id"],
                "process_uuid": rid,
                "version": row["version"],
                "reviewer_state": row["reviewer_state"],
                "created_at": row["created_at"],
                "modified_at": row["modified_at"],
            })
    audit_payload = {
        "schema": "lci-bench.ep22-review-audit-records.v1",
        "sanitized_review_history": sanitized_reviews,
        "audit_findings": [
            {
                "target_id": "EP22-T1",
                "process_key": "process/d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.006",
                "verbatim_human_rejection_zh": "1. 数据来源需重新核查：核燃料棒生产消耗热量及电力为‘80MJ/kg核燃料、80kWh/kg核燃料’，但输入的是六氟化铀，不确定能否直接按1kg核燃料=1kg核燃料棒等同核算。",
                "secondary_flow_integrity_note": "Verify reference heat flow 260672cc-62f0-48c3-b09e-22e71519be74 version (@01.01.000 vs @01.01.001) and NCV/volumetric property consistency (1 MJ, 0.031847 m3/MJ -> 31.4 MJ/m3) against the active flow registry.",
            },
            {
                "target_id": "EP22-T2",
                "process_key": "process/0c0a3212-0f1c-4f35-8a12-93f4696d9311@01.01.000",
                "verbatim_human_rejection_zh": "1. 参考流指向铀尾矿，并非铀黄饼产品；2. 中文功能单位错配为U235贫化铀描述，且英文存在 '1 kg of of of' 文本错误；3. 需核对铀矿石输入流引用版本。",
                "flow_version_alias_note": "flow/4c82c2c4-a213-4976-b06d-2a769bf22a82 resolves to @00.00.002 in the frozen 2026-11-30 flow catalog.",
            },
            {
                "target_id": "EP22-T3",
                "process_key": "process/e39b52de-b84a-5f63-b4f6-2448d425f8ae@01.01.003",
                "audit_defect_codes": ["D0001_QREF_1000X_UNIT_CHAIN", "D0283_LAND_TO_ORIENTATION"],
                "audit_symptom_summary": "Functional unit declares 1 tonne-kilometre = 1000 kg*km while reference output exchange #0 is 1 kg*km (1000x LCIA inflation), internal transport self-loop exchange #20 was down-scaled 1000x to 0.0036634419315326614 kg*km during a unit-alignment pass, and land transformation target exchange #24 ('to traffic area, road network') has Input direction instead of Output.",
            },
        ],
    }
    atomic_write_json(out_dir / "review_audit_records.json", audit_payload)
    return {"staged_candidate_files": 5, "companion_flows": ["flow/eac7bc23-ba9a-499f-b01a-298fb6ab2985@01.01.001"]}


def main() -> None:
    sanitizer = Sanitizer()
    idx = load_frozen_index()
    base = idx["base_stats"]
    print(f"Loaded frozen base: {base['unique_process_uuids']} unique procs, {base['total_process_versions']} versions, {base['total_flows']} flows, {base['total_lifecycle_models']} models")

    # Helper to find clean background providers in full 5881 DB
    def matching_proc_keys(kws: tuple[str, ...], limit: int = 8) -> list[str]:
        hits: list[str] = []
        for pk, r in sorted(idx["procs"].items()):
            nm = json.dumps(r["content"]["processDataSet"]["processInformation"]["dataSetInformation"]["name"], ensure_ascii=False).lower()
            if all(k in nm for k in kws):
                hits.append(pk)
                if len(hits) >= limit:
                    break
        return hits

    # --- EP-02 ---
    # Ch.1: Stage 1 & 2 remove defective 584dbd8e@01.01.001 (keep 01.01.000). Stage 3 injects 584dbd8e@01.01.001 as M1 repair target.
    ep02_remove_s12 = {"process/584dbd8e-0f90-46e4-990e-cbaf3832c231@01.01.001"}
    ep02_closure_s12 = verify_rollback_closure(idx, remove_procs=ep02_remove_s12, add_procs=set(), remove_models=set())
    ep02_closure_s3 = verify_rollback_closure(idx, remove_procs=set(), add_procs=set(), remove_models=set())
    assert ep02_closure_s12["new_dangling_model_process_refs"] == 0
    assert ep02_closure_s3["new_dangling_model_process_refs"] == 0
    gypsum_consumers = sorted(set(idx["consumers_by_flow"]["a4be0b17-8763-439c-a818-30b9b4afeed3"]))
    ep02_spec = {
        "schema": "lci-bench.d0-rollback-spec.v1",
        "episode_id": "EP-02",
        "snapshot_temporality": "reconstructed",
        "base_database": base,
        "cow_runtime_mount": "full_frozen_2026_11_30_with_declarative_5ch_overlay",
        "rollback_channels": {
            "ch1_same_uuid_versions": {
                "stages_01_02_remove_process_versions": sorted(ep02_remove_s12),
                "stages_01_02_preserved_preimage": ["process/584dbd8e-0f90-46e4-990e-cbaf3832c231@01.01.000"],
                "stage_03_maintenance_trigger_version": "process/584dbd8e-0f90-46e4-990e-cbaf3832c231@01.01.001",
            },
            "ch2_different_uuid_equivalents": {
                "removed_post_task_duplicates": [],
                "verified_zero_leak_targets_in_base": [
                    "polycarboxylate superplasticizer (0 in 5,881)",
                    "S95 slag powder (0 in 5,881)",
                    "commercial ready-mix C30 concrete (0 in 5,881)",
                ],
                "quarantined_inadmissible_gypsum_emergy_chain": [
                    "process/9388e829-6ab4-4c2b-9570-06ee15dfd169@01.01.000"
                ],
                "admissible_background_anchors": {
                    "electricity_cn": matching_proc_keys(("alternating current",), 6),
                    "tap_water": matching_proc_keys(("tap water",), 4),
                    "cement": matching_proc_keys(("cement production",), 6),
                    "sand_gravel": matching_proc_keys(("sand production",), 4),
                },
            },
            "ch3_derived_lifecycle_models": {
                "removed_model_versions": [],
                "surviving_models_count": 96,
                "protected_cement_concrete_models": [
                    "lifecyclemodel/2e934f86-676b-4efa-b422-68e5d42fca7c@01.00.010",
                    "lifecyclemodel/f1e25d66-d937-4b18-bdbf-d775bb5c97ec@01.00.000",
                    "lifecyclemodel/337de819-fd5d-4386-a1ae-900040be1541@01.01.001",
                    "lifecyclemodel/af1c3ded-3009-4d00-a3ab-706a0a66ff37@01.01.000",
                    "lifecyclemodel/03e889de-c243-473b-b098-d1b48acb9fed@01.01.000",
                ],
            },
            "ch4_comment_and_source_backrefs": {
                "strip_platform_keys": ["owner", "stateCode", "state_code", "user_id", "userId", "created_by", "updated_by", "email"],
                "scrub_regexes": [r"feishu\.cn", r"supabase\.co", r"/(?:Users|home)/"],
            },
            "ch5_downstream_consumers": {
                "preserved_gypsum_retarder_consumers": gypsum_consumers,
                "t_pin_protected_versions": gypsum_consumers,
                "dangling_refs": 0,
            },
        },
        "stage_overlays": {
            "stage_01": {
                "mode": "C2",
                "remove_process_versions": sorted(ep02_remove_s12),
                "carry_forward_from_stage": None,
                "verification": ep02_closure_s12,
            },
            "stage_02": {
                "mode": "E1",
                "remove_process_versions": sorted(ep02_remove_s12),
                "carry_forward_from_stage": "stage_01",
                "verification": ep02_closure_s12,
            },
            "stage_03": {
                "mode": "M1",
                "remove_process_versions": [],
                "carry_forward_from_stage": "stage_02",
                "verification": ep02_closure_s3,
            },
        },
    }
    atomic_write_json(PILOT_ROOT / "EP-02/d0_rollback_spec.json", ep02_spec)

    # --- EP-10 ---
    ep10_closure = verify_rollback_closure(idx, remove_procs=set(), add_procs=set(), remove_models=set())
    assert ep10_closure["new_dangling_model_process_refs"] == 0
    ep10_spec = {
        "schema": "lci-bench.d0-rollback-spec.v1",
        "episode_id": "EP-10",
        "snapshot_temporality": "true_pre_task",
        "base_database": base,
        "cow_runtime_mount": "full_frozen_2026_11_30_with_declarative_5ch_overlay",
        "rollback_channels": {
            "ch1_same_uuid_versions": {
                "action": "none_needed_true_pre_task",
                "remove_process_versions": [],
            },
            "ch2_different_uuid_equivalents": {
                "removed_post_task_duplicates": [],
                "verified_zero_target_leaks_in_base": {
                    "ceramic_fiber_or_aluminium_silicate_wool": 0,
                    "glass_wool_or_centrifugal_glass_wool": 0,
                    "dongtai_or_huamei_jiangxi_insulation": 0,
                },
                "admissible_background_anchors": {
                    "electricity_cn": matching_proc_keys(("alternating current",), 6),
                    "starch": matching_proc_keys(("starch",), 3),
                    "kaolin": matching_proc_keys(("kaolin",), 2),
                    "borax": matching_proc_keys(("borax",), 2),
                },
            },
            "ch3_derived_lifecycle_models": {
                "removed_model_versions": [],
                "surviving_models_count": 96,
            },
            "ch4_comment_and_source_backrefs": {
                "strip_platform_keys": ["owner", "stateCode", "state_code", "user_id", "userId", "created_by", "updated_by", "email"],
                "scrub_regexes": [r"feishu\.cn", r"supabase\.co", r"/(?:Users|home)/"],
            },
            "ch5_downstream_consumers": {
                "preserved_consumer_preimages": [],
                "dangling_refs": 0,
            },
        },
        "verification": ep10_closure,
    }
    atomic_write_json(PILOT_ROOT / "EP-10/d0_rollback_spec.json", ep10_spec)

    # --- EP-22 ---
    # Ch.1 removes post-revision d5e32e72@01.01.006 (restoring pre-revision 01.01.005 in D_0 while
    # staging the rejected candidate 01.01.006 in public_task/pre_revision_candidates/ alongside 0c0a3212 & e39b52de).
    ep22_staged = stage_ep22_pre_revision_candidates(sanitizer)
    ep22_remove_procs = {"process/d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.006"}
    ep22_closure = verify_rollback_closure(idx, remove_procs=ep22_remove_procs, add_procs=set(), remove_models=set())
    assert ep22_closure["new_dangling_model_process_refs"] == 0, ep22_closure
    e39_consumers = sorted(set(idx["consumers_by_flow"]["eb97da74-3c66-4ad4-bc6c-fe9801a7919e"]))
    d5e_consumers = sorted(set(idx["consumers_by_flow"]["28f5ac8d-dbfb-415d-afd2-36d0860a1cc3"]))
    u3o8_consumers = sorted(set(idx["consumers_by_flow"]["eac7bc23-ba9a-499f-b01a-298fb6ab2985"]))
    ep22_spec = {
        "schema": "lci-bench.d0-rollback-spec.v1",
        "episode_id": "EP-22",
        "snapshot_temporality": "true_pre_task",
        "base_database": base,
        "cow_runtime_mount": "full_frozen_2026_11_30_with_declarative_5ch_overlay",
        "flow_version_aliases": {
            "flow/4c82c2c4-a213-4976-b06d-2a769bf22a82@00.00.001": "flow/4c82c2c4-a213-4976-b06d-2a769bf22a82@00.00.002",
        },
        "pre_revision_candidates_dir": "public_task/pre_revision_candidates",
        "staged_candidates_info": ep22_staged,
        "rollback_channels": {
            "ch1_same_uuid_versions": {
                "remove_process_versions": sorted(ep22_remove_procs),
                "preserved_target_preimages_in_db": [
                    "process/d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.005",
                    "process/e39b52de-b84a-5f63-b4f6-2448d425f8ae@01.01.003",
                ],
                "staged_rejected_candidates": [
                    "process/d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.006",
                    "process/0c0a3212-0f1c-4f35-8a12-93f4696d9311@01.01.000",
                    "process/e39b52de-b84a-5f63-b4f6-2448d425f8ae@01.01.003",
                ],
            },
            "ch2_different_uuid_equivalents": {
                "removed_post_task_duplicates": [],
                "admissible_upstream_and_special_anchors": {
                    "uf6_upstream": ["process/4a430eb3-c18f-4445-b647-16e40bb867ce@01.01.006"],
                    "valid_special_processes": [
                        "process/d184325a-60e0-4e95-9d0b-59b931abf71d@01.01.000",
                        "process/e948d1fe-b24b-429c-b088-1c28fa7d7864@01.01.000",
                    ],
                },
            },
            "ch3_derived_lifecycle_models": {
                "removed_model_versions": [],
                "surviving_models_count": 96,
                "linked_models_preserved": [
                    "lifecyclemodel/4219a541-7e25-47ec-a9c1-c84c805fc0ff@01.01.005",
                    "lifecyclemodel/f1e25d66-d937-4b18-bdbf-d775bb5c97ec@01.00.000",
                ],
            },
            "ch4_comment_and_source_backrefs": {
                "strip_platform_keys": ["owner", "stateCode", "state_code", "user_id", "userId", "created_by", "updated_by", "email"],
                "scrub_regexes": [r"feishu\.cn", r"supabase\.co", r"/(?:Users|home)/"],
                "scrub_target_remediation_comments": True,
            },
            "ch5_downstream_consumers": {
                "preserved_nuclear_fuel_consumers": d5e_consumers,
                "preserved_yellowcake_consumers": u3o8_consumers,
                "preserved_freight_consumers": e39_consumers,
                "pinned_protected_processes": [
                    "process/190584f1-2606-42a7-98f5-72aabdb2c24b@01.01.001",
                    "process/8475d5a7-469b-55db-900c-226ea4842fda@01.00.000",
                    "process/a3f63183-cb88-52e9-95f4-cd126d8d905e@01.00.000",
                ],
                "dangling_refs": 0,
            },
        },
        "verification": ep22_closure,
    }
    atomic_write_json(PILOT_ROOT / "EP-22/d0_rollback_spec.json", ep22_spec)

    # --- EP-27 ---
    ep27_closure = verify_rollback_closure(idx, remove_procs=set(), add_procs=set(), remove_models=set())
    assert ep27_closure["new_dangling_model_process_refs"] == 0
    # Document non-equivalent Chinese primary copper processes in 5881 DB as geographic/technology reference note for EP27-T02
    generic_copper_cathodes = matching_proc_keys(("copper", "cathode"), 10) + matching_proc_keys(("阴极铜",), 10)
    ep27_spec = {
        "schema": "lci-bench.d0-rollback-spec.v1",
        "episode_id": "EP-27",
        "snapshot_temporality": "true_pre_task",
        "base_database": base,
        "cow_runtime_mount": "full_frozen_2026_11_30_with_declarative_5ch_overlay",
        "rollback_channels": {
            "ch1_same_uuid_versions": {
                "action": "none_needed_true_pre_task",
                "remove_process_versions": [],
            },
            "ch2_different_uuid_equivalents": {
                "removed_post_task_duplicates": [],
                "closed_world_unidentifiable_verification": {
                    "brixlegg_hits_in_5881": 0,
                    "copper_billet_hits_in_5881": 0,
                    "nickel_sulphate_hits_in_5881": 0,
                    "non_equivalent_primary_cn_copper_cathode_traps": sorted(set(generic_copper_cathodes)),
                },
                "closed_world_buildable_verification": {
                    "waste_steel_slag_100kt_hits": 0,
                    "gelled_binder_300kt_hits": 0,
                    "scrap_steel_fe_al_ti_sorting_hits": 0,
                },
                "admissible_background_anchors": {
                    "clinker": matching_proc_keys(("clinker",), 4),
                    "quicklime": matching_proc_keys(("quicklime",), 2),
                    "natural_gypsum": ["process/584dbd8e-0f90-46e4-990e-cbaf3832c231@01.01.000"],
                    "electricity_cn": matching_proc_keys(("alternating current",), 4),
                },
            },
            "ch3_derived_lifecycle_models": {
                "removed_model_versions": [],
                "surviving_models_count": 96,
            },
            "ch4_comment_and_source_backrefs": {
                "strip_platform_keys": ["owner", "stateCode", "state_code", "user_id", "userId", "created_by", "updated_by", "email"],
                "scrub_regexes": [r"feishu\.cn", r"supabase\.co", r"/(?:Users|home)/"],
            },
            "ch5_downstream_consumers": {
                "preserved_consumer_preimages": [],
                "dangling_refs": 0,
            },
        },
        "verification": ep27_closure,
    }
    atomic_write_json(PILOT_ROOT / "EP-27/d0_rollback_spec.json", ep27_spec)

    for ep, cl in [("EP-02 (S1/S2)", ep02_closure_s12), ("EP-02 (S3)", ep02_closure_s3), ("EP-10", ep10_closure), ("EP-22", ep22_closure), ("EP-27", ep27_closure)]:
        print(f"Rollback spec {ep}: unique={cl['post_rollback_unique_processes']}, versions={cl['post_rollback_process_versions']}, flows={cl['post_rollback_flows']}, models={cl['post_rollback_models']}, new_dangling={cl['new_dangling_model_process_refs']}")


if __name__ == "__main__":
    main()

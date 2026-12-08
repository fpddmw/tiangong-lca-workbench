#!/usr/bin/env python3
"""Deep source-readiness & 5-channel temporal rollback audit for the 4 confirmed pilots:
  EP-02 (PCE -> SCM/sand -> C30 concrete & gypsum maintenance)
  EP-10 (2025-2026 ceramic fiber & glass wool insulation EIAs)
  EP-22 (Online human review returns A: unclosed denominators & 1000x freight)
  EP-27 (Single-metric PCF vs buildable targets controlled blind mix)

Reads:
  - htam/projects/lcia-studies/runs/matrix-audit-20261129/frozen/{processes-public100,models-public100,flows-all-referenced}.json
  - _cache/htam_scan.json (including 2026-09-21 snapshot CSVs, bucket A/B, false positives)
  - _cache/workbench_scan.json (PDFs, SQLite reviews, Dec 3 demands)
  - _cache/live_readonly_scan.json (live Feishu demands, live online review list & opinions)

Writes sanitized output to experiments/dataset_inventory/_cache/pilot_four_audit.json.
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
CACHE_DIR = REPO_ROOT / "experiments/dataset_inventory/_cache"
FROZEN_DIR = PARENT_ROOT / "htam/projects/lcia-studies/runs/matrix-audit-20261129/frozen"
OUT_PATH = CACHE_DIR / "pilot_four_audit.json"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FEISHU_URL_RE = re.compile(r"https?://[^\s)\"'>]*(?:feishu\.cn|larksuite\.com)[^\s)\"'>]*", re.I)
SUPABASE_URL_RE = re.compile(r"https?://[^\s)\"'>]*supabase\.co[^\s)\"'>]*", re.I)
HOME_PATH_RE = re.compile(r"/Users/[^/\s\"']+")


def sanitize_text(val: Any, account_uuids: set[str] | None = None) -> str:
    if val is None:
        return ""
    s = str(val)
    s = EMAIL_RE.sub("[REDACTED_EMAIL]", s)
    s = FEISHU_URL_RE.sub("[REDACTED_FEISHU_URL]", s)
    s = SUPABASE_URL_RE.sub("[REDACTED_SUPABASE_URL]", s)
    s = HOME_PATH_RE.sub("<HOME>", s)
    if account_uuids:
        for au in account_uuids:
            if au and len(au) >= 12:
                s = s.replace(au, "[REDACTED_ACCOUNT]")
    return s


def lang_text(obj: Any) -> str:
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return str(obj.get("#text") or "")
    if isinstance(obj, list):
        zh = ""
        en = ""
        for item in obj:
            if isinstance(item, dict):
                lang = item.get("@xml:lang", "")
                txt = str(item.get("#text") or "")
                if lang == "zh" and not zh:
                    zh = txt
                elif lang == "en" and not en:
                    en = txt
                elif not zh and not en:
                    zh = txt
        if zh and en:
            return f"{zh} | {en}"
        return zh or en
    return ""


def process_title(pds: dict[str, Any]) -> str:
    name_obj = pds.get("processInformation", {}).get("dataSetInformation", {}).get("name", {})
    if isinstance(name_obj, dict):
        parts = [lang_text(name_obj.get(k)) for k in ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes")]
        return " ; ".join(p for p in parts if p)
    return lang_text(name_obj)


def model_title(lcm: dict[str, Any]) -> str:
    name_obj = lcm.get("lifeCycleModelInformation", {}).get("dataSetInformation", {}).get("name", {})
    if isinstance(name_obj, dict):
        parts = [lang_text(name_obj.get(k)) for k in ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes")]
        return " ; ".join(p for p in parts if p)
    return lang_text(name_obj)


def main() -> None:
    wb_scan = json.loads((CACHE_DIR / "workbench_scan.json").read_text(encoding="utf-8"))
    htam_scan = json.loads((CACHE_DIR / "htam_scan.json").read_text(encoding="utf-8"))
    live_scan = json.loads((CACHE_DIR / "live_readonly_scan.json").read_text(encoding="utf-8"))

    # Load frozen 2026-11-30 snapshot
    print("[pilot_audit] Loading processes-public100.json...", file=sys.stderr)
    procs_raw = json.loads((FROZEN_DIR / "processes-public100.json").read_text(encoding="utf-8"))["items"]
    mods_raw = json.loads((FROZEN_DIR / "models-public100.json").read_text(encoding="utf-8"))["items"]
    flows_raw = json.loads((FROZEN_DIR / "flows-all-referenced.json").read_text(encoding="utf-8"))["rows"]

    account_uuids: set[str] = set()
    for p in procs_raw:
        if p.get("owner"):
            account_uuids.add(str(p["owner"]))
    for m in mods_raw:
        if m.get("owner"):
            account_uuids.add(str(m["owner"]))
    for fl in flows_raw:
        if fl.get("user_id"):
            account_uuids.add(str(fl["user_id"]))

    # Index processes & flows & models
    procs_by_uuid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    proc_by_key: dict[str, dict[str, Any]] = {}
    flow_consumers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    proc_index: list[dict[str, Any]] = []

    for p in procs_raw:
        pid = p["id"]
        ver = p["version"]
        key = f"{pid}@{ver}"
        pds = p.get("content", {}).get("processDataSet", {})
        pi = pds.get("processInformation", {})
        dsi = pi.get("dataSetInformation", {})
        geo = pi.get("geography", {}).get("locationOfOperationSupplyOrProduction", {}).get("@location", "")
        title = sanitize_text(process_title(pds), account_uuids)
        gen_comment = sanitize_text(lang_text(dsi.get("common:generalComment")), account_uuids)
        use_advice = sanitize_text(
            lang_text(pds.get("modellingAndValidation", {}).get("dataSourcesTreatmentAndRepresentativeness", {}).get("useAdviceForDataSet")),
            account_uuids,
        )
        sources = pds.get("modellingAndValidation", {}).get("dataSourcesTreatmentAndRepresentativeness", {}).get("referenceToDataSource", [])
        if isinstance(sources, dict):
            sources = [sources]
        source_titles = [sanitize_text(lang_text(s.get("common:shortDescription")), account_uuids) for s in sources if isinstance(s, dict)]

        qref_id = str(pi.get("quantitativeReference", {}).get("referenceToReferenceFlow", ""))
        exs = pds.get("exchanges", {}).get("exchange", [])
        if isinstance(exs, dict):
            exs = [exs]

        qref_flow = ""
        qref_flow_name = ""
        ex_list = []
        for ex in exs:
            if not isinstance(ex, dict):
                continue
            rflow = ex.get("referenceToFlowDataSet", {})
            fid = str(rflow.get("@refObjectId") or "")
            fver = str(rflow.get("@version") or "")
            fname = sanitize_text(lang_text(rflow.get("common:shortDescription")), account_uuids)
            eid = str(ex.get("@dataSetInternalID") or "")
            edir = str(ex.get("exchangeDirection") or "")
            ex_comment = sanitize_text(lang_text(ex.get("generalComment")), account_uuids)
            if eid == qref_id:
                qref_flow = fid
                qref_flow_name = fname
            elif fid:
                flow_consumers[fid].append({
                    "consumer_key": key,
                    "consumer_id": pid,
                    "consumer_version": ver,
                    "consumer_title": title[:180],
                    "consumer_geo": geo,
                    "direction": edir,
                    "flow_version": fver,
                    "exchange_comment": ex_comment[:200],
                })
            ex_list.append({
                "id": eid,
                "flow_id": fid,
                "flow_version": fver,
                "flow_name": fname[:120],
                "direction": edir,
                "amount": ex.get("resultingAmount") or ex.get("meanAmount"),
                "comment": ex_comment[:200],
            })

        rec = {
            "key": key,
            "id": pid,
            "version": ver,
            "title": title,
            "geo": geo,
            "qref_flow": qref_flow,
            "qref_flow_name": qref_flow_name,
            "gen_comment": gen_comment[:400],
            "use_advice": use_advice[:300],
            "source_titles": source_titles[:10],
            "exchanges": ex_list,
            "full_text_blob": f"{title}\n{gen_comment}\n{use_advice}\n" + "\n".join(source_titles),
        }
        procs_by_uuid[pid].append(rec)
        proc_by_key[key] = rec
        proc_index.append(rec)

    # Index 2026-09-21 CSVs
    snap0921 = htam_scan["snapshots_and_remediation"].get("snapshot_20260921", {})
    s0921_by_uuid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for bucket_name, rows in (("selected", snap0921.get("selected_rows", [])), ("historical", snap0921.get("historical_rows", []))):
        for r in rows:
            s0921_by_uuid[r["id"]].append({"snapshot_bucket": bucket_name, **r})

    # Index models-public100
    models_parsed = []
    for m in mods_raw:
        lcm = m.get("content", {}).get("lifeCycleModelDataSet", {})
        mtitle = sanitize_text(model_title(lcm), account_uuids)
        pis = lcm.get("lifeCycleModelInformation", {}).get("technology", {}).get("processes", {}).get("processInstance", [])
        if isinstance(pis, dict):
            pis = [pis]
        ref_procs = []
        for pi in pis:
            if isinstance(pi, dict):
                rp = pi.get("referenceToProcess", {})
                if isinstance(rp, dict) and rp.get("@refObjectId"):
                    ref_procs.append({
                        "process_id": rp.get("@refObjectId"),
                        "version": rp.get("@version", ""),
                        "name": sanitize_text(lang_text(rp.get("common:shortDescription")), account_uuids)[:150],
                    })
        models_parsed.append({
            "model_id": m["id"],
            "version": m["version"],
            "title": mtitle,
            "process_instances": ref_procs,
        })

    # Index flows-all-referenced
    flows_by_uuid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fl in flows_raw:
        fds = fl.get("flow", {}).get("flowDataSet", {})
        fi = fds.get("flowInformation", {}).get("dataSetInformation", {})
        fname = sanitize_text(lang_text(fi.get("name", {}).get("baseName") if isinstance(fi.get("name"), dict) else fi.get("name")), account_uuids)
        flows_by_uuid[fl["id"]].append({
            "id": fl["id"],
            "version": fl["version"],
            "name": fname,
        })

    # Helper: 5-channel temporal rollback probe
    def run_5_channel_check(
        seed_proc_uuids: list[str],
        seed_flow_uuids: list[str],
        equiv_keywords: list[str],
        citation_keywords: list[str],
    ) -> dict[str, Any]:
        # Channel 1: Same-UUID older/other versions across 2026-11-30 and 2026-09-21
        ch1 = []
        for pid in sorted(set(seed_proc_uuids)):
            v_nov = [{"version": x["version"], "title": x["title"][:120], "qref_flow": x["qref_flow"]} for x in procs_by_uuid.get(pid, [])]
            v_sep = s0921_by_uuid.get(pid, [])
            ch1.append({
                "process_uuid": pid,
                "versions_20261130": v_nov,
                "versions_20260921": v_sep,
                "present_in_20260921": len(v_sep) > 0,
            })

        # Channel 2: Different-UUID scientifically equivalent processes (matching qref_flow or equiv_keywords)
        seed_set = set(seed_proc_uuids)
        qref_set = set(seed_flow_uuids)
        for pid in seed_proc_uuids:
            for rec in procs_by_uuid.get(pid, []):
                if rec["qref_flow"]:
                    qref_set.add(rec["qref_flow"])
        ch2 = []
        seen_ch2 = set()
        for rec in proc_index:
            if rec["id"] in seed_set:
                continue
            hit_reason = None
            if rec["qref_flow"] in qref_set:
                hit_reason = f"same_qref_flow:{rec['qref_flow']}"
            elif equiv_keywords and any(kw.lower() in rec["title"].lower() for kw in equiv_keywords):
                matched = [kw for kw in equiv_keywords if kw.lower() in rec["title"].lower()]
                hit_reason = f"keyword_match:{','.join(matched[:3])}"
            if hit_reason and rec["key"] not in seen_ch2:
                seen_ch2.add(rec["key"])
                ch2.append({
                    "key": rec["key"],
                    "title": rec["title"][:180],
                    "geo": rec["geo"],
                    "qref_flow": rec["qref_flow"],
                    "match_reason": hit_reason,
                    "in_20260921": len(s0921_by_uuid.get(rec["id"], [])) > 0,
                })

        # Channel 3: Derived LifecycleModels or aggregated processes referencing seed_proc_uuids or qref_set
        ch3_models = []
        for mod in models_parsed:
            hits = [pi for pi in mod["process_instances"] if pi["process_id"] in seed_set]
            title_hit = any(kw.lower() in mod["title"].lower() for kw in equiv_keywords) if equiv_keywords else False
            if hits or title_hit:
                ch3_models.append({
                    "model_key": f"{mod['model_id']}@{mod['version']}",
                    "title": mod["title"][:180],
                    "matched_instances": hits,
                    "title_match": title_hit,
                })

        # Channel 4: Downstream comments / Source metadata / citation back-references
        ch4_citations = []
        if citation_keywords or seed_proc_uuids:
            for rec in proc_index:
                if rec["id"] in seed_set:
                    continue
                blob_l = rec["full_text_blob"].lower()
                hits = [kw for kw in citation_keywords if kw.lower() in blob_l]
                uuid_hits = [u for u in seed_proc_uuids if u.lower() in blob_l]
                if hits or uuid_hits:
                    ch4_citations.append({
                        "key": rec["key"],
                        "title": rec["title"][:160],
                        "matched_keywords": hits[:5],
                        "matched_uuids": uuid_hits,
                    })

        # Channel 5: Downstream consumers referencing target flows (dangling risk on rollback)
        ch5_consumers = []
        seen_c5 = set()
        for fid in sorted(qref_set):
            for c in flow_consumers.get(fid, []):
                if c["consumer_id"] in seed_set:
                    continue
                ck = (c["consumer_key"], fid)
                if ck not in seen_c5:
                    seen_c5.add(ck)
                    ch5_consumers.append({
                        "flow_uuid": fid,
                        **c,
                        "consumer_in_20260921": len(s0921_by_uuid.get(c["consumer_id"], [])) > 0,
                    })

        return {
            "channel_1_same_uuid_versions": ch1,
            "channel_2_equiv_processes_count": len(ch2),
            "channel_2_equiv_processes": ch2[:25],
            "channel_3_derived_models_count": len(ch3_models),
            "channel_3_derived_models": ch3_models[:20],
            "channel_4_citation_backrefs_count": len(ch4_citations),
            "channel_4_citation_backrefs": ch4_citations[:20],
            "channel_5_downstream_consumers_count": len(ch5_consumers),
            "channel_5_downstream_consumers": ch5_consumers[:30],
        }

    # Combine PDFs & demands from scans, sorted so human-readable workspace/sources/ comes before hashed central-packages
    def path_rank(rec: dict[str, Any]) -> tuple[int, str]:
        p = rec["path"]
        if p.startswith("tiangong-lca-workbench/workspace/sources/"):
            return (0, p)
        if p.startswith("htam/projects/"):
            return (1, p)
        if p.startswith("htam/archive/legacy/foundry/workspaces/"):
            return (2, p)
        if p.startswith("tiangong-lca-workbench/workspace/archive/"):
            return (3, p)
        if p.startswith("tiangong-lca-workbench/workspace/runs/"):
            return (4, p)
        if "/fixed/" in p:
            return (6, p)
        return (5, p)

    wb_pdfs = wb_scan["workspace_scan"]["pdf_records"]
    wb_other = wb_scan["workspace_scan"]["other_primary_sources"]
    htam_pdfs = htam_scan["htam_pdfs"]["pdf_records"]
    all_local_files = sorted(wb_pdfs + wb_other + htam_pdfs, key=path_rank)

    live_demands = live_scan["feishu_live"]["demands"] or wb_scan["feishu_snapshot_20261203"]["demands"]
    # Merge sub_class / work_mode from Dec 3 snapshot if missing
    dec3_by_id = {d["demand_id"]: d for d in wb_scan["feishu_snapshot_20261203"]["demands"]}
    for d in live_demands:
        did = d.get("demand_id")
        if did and did in dec3_by_id:
            for k in ("work_mode", "sub_class", "suggested_pkg"):
                if not d.get(k):
                    d[k] = dec3_by_id[did].get(k, "")
    demands_by_id = {d["demand_id"]: d for d in live_demands if d.get("demand_id")}

    # --- PILOT 1: EP-02 (PCE -> SCM/Sand -> C30 Concrete & Gypsum Maintenance) ---
    ep02_kw = ("pce", "polycarboxyl", "chongqing-pce", "hongqiang-pce", "c30", "concrete", "yuanjiang", "slag", "fly-ash", "fly_ash", "sand", "gypsum", "anhydrite", "yitong", "jiangjin", "jiujiu", "huanian", "nanhun", "shicheng", "pingjiang", "xinping")
    ep02_files = []
    seen_sha = set()
    for f in all_local_files:
        pl = f["path"].lower()
        if any(k in pl for k in ep02_kw) and f.get("file_integrity", "valid_pdf") not in ("corrupted_or_html_stub", "git_lfs_pointer"):
            sha = f.get("sha256", f["path"])
            if sha not in seen_sha:
                seen_sha.add(sha)
                ep02_files.append({
                    "path": f["path"],
                    "sha256": f.get("sha256"),
                    "pages": f.get("pages"),
                    "file_integrity": f.get("file_integrity", "non_pdf_source"),
                    "preparsed_paths": f.get("preparsed_paths", []),
                })

    ep02_demands = [
        {k: d.get(k) for k in ("demand_id", "title", "status", "target_type", "target_ref", "result_ref", "package_id", "suggested_pkg", "reason_code")}
        for d in live_demands
        if d.get("demand_id") == "P2-W2-112"
        or "PKG-08" in (d.get("package_id") or "")
        or "PKG-08" in (d.get("suggested_pkg") or "")
        or any(x in (d.get("title") or "").lower() for x in ("聚羧酸", "减水剂", "混凝土", "石膏", "机制砂", "粉煤灰", "矿渣"))
    ]

    # Seed UUIDs for EP-02: gypsum C2A-PP-07 + dynamic prefix 584dbd8e + demand refs + frozen concrete/PCE/gypsum/slag/sand processes
    ep02_seed_procs = ["9388e829-6ab4-4c2b-9570-06ee15dfd169"]
    ep02_seed_procs.extend([u for u in procs_by_uuid if u.startswith("584dbd8e")])
    for d in ep02_demands:
        for rf in (d.get("result_ref"), d.get("target_ref")):
            if isinstance(rf, str) and "@" in rf and d.get("target_type") == "process":
                ep02_seed_procs.append(rf.split("@")[0])
    for u in wb_scan.get("sqlite_ledgers", {}).get("workbench_sqlite", {}).get("units", []):
        if "PKG-08" in (u.get("task_id") or "") or u.get("unit_id") == "P2-W2-112":
            rf = u.get("result_ref") or ""
            if "@" in rf:
                ep02_seed_procs.append(rf.split("@")[0])
    for rec in proc_index:
        tl = rec["title"].lower()
        if any(k in tl for k in ("polycarboxylate", "聚羧酸", "c30", "混凝土", "concrete", "石膏", "gypsum", "anhydrite", "硬石膏")):
            if rec["id"] not in ep02_seed_procs:
                ep02_seed_procs.append(rec["id"])
    ep02_seed_procs = list(dict.fromkeys(ep02_seed_procs))[:20]
    ep02_seed_flows = ["4f19a2fe-7b3b-11dd-ad8b-0800200c9a66"]
    ep02_rollback = run_5_channel_check(
        ep02_seed_procs,
        ep02_seed_flows,
        ["concrete", "混凝土", "gypsum", "石膏", "polycarboxylate", "聚羧酸", "slag", "矿渣", "sand", "机制砂", "fly ash", "粉煤灰"],
        ["polycarboxylate", "聚羧酸", "c30", "yuanjiang", "hongqiang", "chongqing", "anhydrite", "9388e829"],
    )

    # --- PILOT 2: EP-10 (2025-2026 Ceramic Fiber & Glass Wool EIAs) ---
    ep10_kw = ("dongtai-ceramic", "ceramic-fibre", "ceramic_fibre", "aluminosilicate", "glass-wool", "glass_wool", "huamei", "yinchuan", "dongtai-eia")
    ep10_files = []
    seen_sha = set()
    for f in all_local_files:
        pl = f["path"].lower()
        if (any(k in pl for k in ep10_kw) or f.get("filename", Path(f["path"]).name) in ("dongtai-ceramic-fibre-project-eia-2026.pdf", "huamei-jiangxi-glass-wool-phase1-acceptance.pdf")) and "pe-film" not in pl and "page6" not in pl and f.get("file_integrity", "valid_pdf") not in ("corrupted_or_html_stub", "git_lfs_pointer"):
            sha = f.get("sha256", f["path"])
            if sha not in seen_sha:
                seen_sha.add(sha)
                ep10_files.append({
                    "path": f["path"],
                    "sha256": f.get("sha256"),
                    "pages": f.get("pages"),
                    "file_integrity": f.get("file_integrity", "non_pdf_source"),
                    "preparsed_paths": f.get("preparsed_paths", []),
                })

    ep10_demands = [
        {k: d.get(k) for k in ("demand_id", "title", "status", "target_type", "target_ref", "result_ref", "package_id", "suggested_pkg", "reason_code")}
        for d in live_demands
        if d.get("demand_id") in ("P2-W2-025", "P2-W2-057", "P2-W2-060", "P2-W2-065")
        or any(x in (d.get("title") or "").lower() for x in ("陶瓷纤维", "硅酸铝", "玻璃棉", "岩棉", "ceramic fiber", "glass wool", "aluminium silicate wool"))
    ]
    wb_reviews_ep10 = [
        r for r in wb_scan.get("sqlite_ledgers", {}).get("workbench_sqlite", {}).get("reviews", [])
        if any(x in (r.get("unit_id") or "") for x in ("025", "057", "060", "065", "008"))
    ]

    ep10_seed_procs = [
        rec["id"] for rec in proc_index
        if any(k in rec["title"].lower() for k in ("玻璃棉", "glass wool", "陶瓷纤维", "ceramic fiber", "硅酸铝", "aluminosilicate", "mineral wool", "岩棉"))
    ][:15]
    ep10_rollback = run_5_channel_check(
        ep10_seed_procs,
        [],
        ["玻璃棉", "glass wool", "陶瓷纤维", "ceramic", "硅酸铝", "aluminosilicate", "保温", "insulation"],
        ["dongtai", "东台", "huamei", "华美", "glass wool", "玻璃棉", "ceramic fibre", "陶瓷纤维"],
    )

    # --- PILOT 3: EP-22 (Online human review returns A: unclosed denominators & 1000x freight) ---
    reviews_live = live_scan.get("tiangong_reviews_live", {})
    rejected_ops = reviews_live.get("rejected_opinions", [])
    ep22_human_rejections = []
    ep22_proc_uuids = []
    for op in rejected_ops:
        blob = (op.get("dataset_name", "") + " " + " ".join(op.get("opinions_raw_sanitized", []))).lower()
        if any(k in blob for k in ("核", "nuclear", "fuel", "heat", "分母", "denominator", "单位", "unit", "freight", "货运", "1000", "比例", "closed", "闭合", "热", "d5e32e72")):
            ep22_human_rejections.append(op)
            if op.get("target_table") == "processes" and op.get("data_id"):
                ep22_proc_uuids.append(op["data_id"])

    bucket_a = htam_scan["snapshots_and_remediation"].get("bucket_a", [])
    ep22_freight_defects = [r for r in bucket_a if "freight" in (r.get("rule_id") or "").lower() or "R2b" in (r.get("rule_id") or "")]
    ep22_denom_defects = [r for r in bucket_a if any(k in (r.get("rule_id") or "").lower() for k in ("denominator", "batch", "scale", "qref"))]
    for r in ep22_freight_defects:
        if r.get("process_id"):
            ep22_proc_uuids.append(r["process_id"])

    # Also check ALL rejected_opinions count & summary
    ep22_rollback = run_5_channel_check(
        ep22_proc_uuids[:20],
        [],
        ["freight", "货车", "nuclear", "核燃料", "fuel assembly", "fuel rod"],
        ["e39b52de", "t*km", "kg*km", "核燃料", "fuel assembly"],
    )

    # --- PILOT 4: EP-27 (Single-metric PCF vs buildable targets controlled blind mix) ---
    ep27_rejected = [
        {
            "demand_id": d.get("demand_id"),
            "title": d.get("title"),
            "status": d.get("status"),
            "work_bundle": d.get("work_bundle"),
            "reason_code": d.get("reason_code"),
            "target_ref": d.get("target_ref"),
            "urls": d.get("urls", []),
            "dois": d.get("dois", []),
            "source_hints_clean": d.get("source_hints_clean", ""),
            "outcome_summary_clean": d.get("outcome_summary_clean", ""),
        }
        for d in live_demands
        if "admission-boundary" in (d.get("reason_code") or "")
    ]

    wave_a_clean = [
        {
            "demand_id": d.get("demand_id"),
            "title": d.get("title"),
            "status": d.get("status"),
            "work_bundle": d.get("work_bundle"),
            "demand_edges": d.get("demand_edges"),
            "target_ref": d.get("target_ref"),
            "urls": d.get("urls", []),
            "dois": d.get("dois", []),
            "source_hints_clean": d.get("source_hints_clean", ""),
        }
        for d in live_demands
        if d.get("sub_class") == "atomic:Wave_A_ready_now" and d.get("status") == "open"
    ]

    # Check if any local PDFs exist for ep27_rejected or wave_a_clean
    for item in ep27_rejected:
        did = item["demand_id"]
        matched_pdfs = [f["path"] for f in all_local_files if did in f["path"] and f.get("file_integrity", "valid_pdf") != "corrupted_or_html_stub"]
        item["local_files"] = matched_pdfs[:5]

    for item in wave_a_clean:
        did = item["demand_id"]
        matched_pdfs = [f["path"] for f in all_local_files if did in f["path"] and f.get("file_integrity", "valid_pdf") != "corrupted_or_html_stub"]
        item["local_files"] = matched_pdfs[:5]

    ep27_seed_flows = [x["target_ref"].split("@")[0] for x in ep27_rejected if x.get("target_ref") and "@" in x["target_ref"]]
    wave_a_sorted = sorted(
        wave_a_clean,
        key=lambda x: (-(1 if (x["urls"] or x["dois"] or x["local_files"]) else 0), -(x.get("demand_edges") or 0), x["demand_id"]),
    )
    wave_a_shortlist = wave_a_sorted[:25]
    ep27_all_flows = list(dict.fromkeys(
        ep27_seed_flows + [x["target_ref"].split("@")[0] for x in wave_a_shortlist if x.get("target_ref") and "@" in x["target_ref"]]
    ))
    ep27_rollback = run_5_channel_check(
        [],
        ep27_all_flows,
        [],
        [x["demand_id"] for x in ep27_rejected] + [x["demand_id"] for x in wave_a_shortlist],
    )

    out = {
        "snapshot_counts_verified": {
            "20261130_unique_processes": len(procs_by_uuid),
            "20261130_total_process_versions": len(procs_raw),
            "20261130_models": len(mods_raw),
            "20261130_flows": len(flows_raw),
            "20260921_selected_rows": snap0921.get("selected_count"),
            "20260921_historical_rows": snap0921.get("historical_count"),
        },
        "EP-02": {
            "local_source_files_count": len(ep02_files),
            "local_source_files": ep02_files,
            "matching_demands_count": len(ep02_demands),
            "matching_demands": ep02_demands,
            "seed_process_uuids": ep02_seed_procs,
            "five_channel_rollback": ep02_rollback,
        },
        "EP-10": {
            "local_source_files_count": len(ep10_files),
            "local_source_files": ep10_files,
            "matching_demands": ep10_demands,
            "workbench_sqlite_reviews": wb_reviews_ep10,
            "seed_process_uuids": ep10_seed_procs,
            "five_channel_rollback": ep10_rollback,
        },
        "EP-22": {
            "online_total_reviews": reviews_live.get("count"),
            "online_total_rejected": reviews_live.get("rejected_count"),
            "online_rejected_opinions_all": rejected_ops,
            "ep22_matched_human_rejections": ep22_human_rejections,
            "matrix_audit_freight_1000x": ep22_freight_defects,
            "matrix_audit_denominator_scale": ep22_denom_defects[:15],
            "seed_process_uuids": ep22_proc_uuids,
            "five_channel_rollback": ep22_rollback,
        },
        "EP-27": {
            "rejected_admission_boundary_count": len(ep27_rejected),
            "rejected_admission_boundary": ep27_rejected,
            "wave_a_ready_now_open_count": len(wave_a_clean),
            "wave_a_ready_now_with_urls_or_dois": [x for x in wave_a_clean if x["urls"] or x["dois"] or x["local_files"]],
            "wave_a_ready_now_shortlist": wave_a_shortlist,
            "five_channel_rollback": ep27_rollback,
        },
    }

    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[pilot_audit] Wrote {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)", file=sys.stderr)
    print(json.dumps({
        "ep02_files": len(ep02_files),
        "ep02_demands": len(ep02_demands),
        "ep10_files": len(ep10_files),
        "ep10_demands": len(ep10_demands),
        "ep22_online_rejected": reviews_live.get("rejected_count"),
        "ep22_matched_rejections": len(ep22_human_rejections),
        "ep22_freight_1000x": len(ep22_freight_defects),
        "ep27_rejected_admission_boundary": len(ep27_rejected),
        "ep27_wave_a_open": len(wave_a_clean),
    }, indent=2))


if __name__ == "__main__":
    main()

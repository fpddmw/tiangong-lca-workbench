#!/usr/bin/env python3
"""Strictly read-only live query collector for Feishu demand board and TianGong review list.

Uses tiangong-lca-workbench/.venv/bin/python for read-only CLI invocations only:
  - bin/demand.py summary
  - bin/demand.py list-packages
  - bin/demand.py list --limit 5000
  - bin/launch.py --role editor cli review list --role submitter (paginated via completeness.nextCursor)
  - bin/launch.py --role editor cli review opinions --id <review_id> --json (for rejected processes/models)

Merges live Feishu board status with Dec 3 routing metadata (work_mode, sub_class, suggested_pkg,
source_hints) where live list omits them. Strictly strips all PII (emails, personal handles,
account/reviewer/actor UUIDs, Supabase/Feishu URLs, home paths) in memory before writing.
"""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
PARENT_ROOT = REPO_ROOT.parent
WORKBENCH_ROOT = PARENT_ROOT / "tiangong-lca-workbench"
VENV_PY = WORKBENCH_ROOT / ".venv/bin/python"
DEMAND_PY = WORKBENCH_ROOT / "bin/demand.py"
LAUNCH_PY = WORKBENCH_ROOT / "bin/launch.py"
OUT_PATH = REPO_ROOT / "experiments/dataset_inventory/_cache/live_readonly_scan.json"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FEISHU_URL_RE = re.compile(r"https?://[^\s)\"'>]*(?:feishu\.cn|larksuite\.com)[^\s)\"'>]*", re.I)
SUPABASE_URL_RE = re.compile(r"https?://[^\s)\"'>]*supabase\.co[^\s)\"'>]*", re.I)
HOME_PATH_RE = re.compile(r"/Users/[^/\s\"']+")
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
URL_RE = re.compile(r"https?://[^\s)\"'>\]]+")
TBL_REC_RE = re.compile(r"\b(?:tbl|rec)[A-Za-z0-9]{10,}\b")


def sanitize_text(val: Any, handles: set[str] | None = None, account_uuids: set[str] | None = None) -> str:
    if val is None:
        return ""
    s = str(val)
    s = EMAIL_RE.sub("[REDACTED_EMAIL]", s)
    s = FEISHU_URL_RE.sub("[REDACTED_FEISHU_URL]", s)
    s = SUPABASE_URL_RE.sub("[REDACTED_SUPABASE_URL]", s)
    s = HOME_PATH_RE.sub("<HOME>", s)
    s = TBL_REC_RE.sub("[REDACTED_FEISHU_ID]", s)
    if account_uuids:
        for au in account_uuids:
            if au and len(au) >= 12:
                s = s.replace(au, "[REDACTED_ACCOUNT]")
    if handles:
        for h in handles:
            if h and len(h) >= 3:
                s = re.sub(rf"\b{re.escape(h)}\b", "[REDACTED_HANDLE]", s, flags=re.I)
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


def run_json(cmd: list[str], timeout: int = 120, retries: int = 3) -> tuple[int, Any, str]:
    last_rc = 1
    last_data: Any = None
    last_err = ""
    for attempt in range(retries):
        proc = subprocess.run(
            cmd,
            cwd=str(WORKBENCH_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        data: Any = None
        if stdout:
            try:
                data = json.loads(stdout)
            except json.JSONDecodeError:
                idx = stdout.find("{")
                idx2 = stdout.find("[")
                starts = [x for x in (idx, idx2) if x >= 0]
                if starts:
                    try:
                        data = json.loads(stdout[min(starts):])
                    except json.JSONDecodeError:
                        data = {"raw_stdout_len": len(stdout)}
        last_rc = proc.returncode
        last_data = data
        last_err = sanitize_text(stderr)[:500]
        if proc.returncode == 0 and isinstance(data, dict) and data.get("status") != "failed":
            return last_rc, last_data, last_err
        if proc.returncode == 0 and isinstance(data, list):
            return last_rc, last_data, last_err
        if attempt + 1 < retries:
            time.sleep(1.5 * (attempt + 1))
    return last_rc, last_data, last_err


def load_dec3_context() -> tuple[dict[str, dict[str, str]], dict[str, dict[str, Any]], set[str]]:
    fdir = WORKBENCH_ROOT / "workspace/reports/feishu-inventory-20261203"
    handles: set[str] = set()
    csv_by_id: dict[str, dict[str, str]] = {}
    raw_by_id: dict[str, dict[str, Any]] = {}

    csv_p = fdir / "02_demands_reference_sheet.csv"
    if csv_p.is_file():
        with csv_p.open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                did = (row.get("需求ID") or "").strip()
                if did:
                    csv_by_id[did] = row
                    h = (row.get("认领人") or "").strip()
                    if h:
                        handles.add(h)

    raw_p = fdir / "00_raw_snapshot.json"
    if raw_p.is_file():
        raw = json.loads(raw_p.read_text(encoding="utf-8"))
        for d in raw.get("demands", []):
            ni = d.get("normalized_item", {})
            rf = d.get("raw_fields", {})
            did = ni.get("demand_id") or d.get("demand_id") or ""
            if did:
                raw_by_id[did] = {"ni": ni, "rf": rf}
            for v in (ni.get("assignee"), rf.get("认领人"), rf.get("调度人")):
                if isinstance(v, str) and v.strip():
                    handles.add(v.strip())
    return csv_by_id, raw_by_id, handles


def fetch_feishu() -> tuple[dict[str, Any], set[str]]:
    csv_by_id, raw_by_id, handles = load_dec3_context()

    rc_sum, sum_data, sum_err = run_json([str(VENV_PY), str(DEMAND_PY), "summary"])
    rc_pkg, pkg_data, pkg_err = run_json([str(VENV_PY), str(DEMAND_PY), "list-packages"])
    rc_list, list_data, list_err = run_json([str(VENV_PY), str(DEMAND_PY), "list", "--limit", "5000"], timeout=180)

    items = []
    if isinstance(list_data, dict):
        items = list_data.get("items") or list_data.get("demands") or []
    elif isinstance(list_data, list):
        items = list_data

    for it in items:
        if isinstance(it, dict):
            for k in ("assignee", "owner", "holder", "claimed_by", "lead", "writer_package", "scheduler"):
                v = it.get(k)
                if isinstance(v, str) and v.strip() and not v.startswith("PKG-"):
                    handles.add(v.strip())

    pkgs_raw = []
    if isinstance(pkg_data, dict):
        pkgs_raw = pkg_data.get("packages") or pkg_data.get("items") or []
    elif isinstance(pkg_data, list):
        pkgs_raw = pkg_data
    for p in pkgs_raw:
        if isinstance(p, dict):
            for k in ("holder", "assignee", "lead", "owner", "assigned_by", "主审", "指派人"):
                v = p.get(k)
                if isinstance(v, str) and v.strip():
                    handles.add(v.strip())

    sum_clean = {}
    if isinstance(sum_data, dict):
        for k, v in sum_data.items():
            if k in ("by_assignee", "assignees"):
                sum_clean[f"{k}_distinct_count"] = len(v) if isinstance(v, (dict, list)) else 0
            else:
                sum_clean[k] = v

    pkgs_clean = []
    for p in pkgs_raw:
        if not isinstance(p, dict):
            continue
        pkgs_clean.append({
            "package_id": p.get("package_id") or p.get("id") or "",
            "title": sanitize_text(p.get("title"), handles)[:250],
            "status": p.get("status") or p.get("work_status") or "",
            "assignment_status": p.get("assignment_status") or "",
            "wave": p.get("build_wave") or p.get("wave") or "",
            "priority": p.get("priority") or "",
            "tier": p.get("tier") or "",
            "member_count": p.get("member_count"),
            "work_bundle": sanitize_text(p.get("work_bundle"), handles),
            "chain": sanitize_text(p.get("chain") or p.get("industry_chain"), handles),
            "scope_summary": sanitize_text(p.get("scope_summary") or p.get("scope"), handles)[:400],
        })

    demands_clean = []
    status_counts = Counter()
    reason_counts = Counter()
    for it in items:
        if not isinstance(it, dict):
            continue
        did = it.get("demand_id") or ""
        crow = csv_by_id.get(did, {})
        rinfo = raw_by_id.get(did, {})
        rni = rinfo.get("ni", {})
        rrf = rinfo.get("rf", {})

        st = it.get("status") or ""
        rc = it.get("reason_code") or ""
        status_counts[st] += 1
        if rc:
            reason_counts[rc] += 1

        source_hints = it.get("source_hints") or rni.get("source_hints") or ""
        scope_summary = it.get("scope_summary") or rni.get("scope_summary") or ""
        outcome_summary = it.get("outcome_summary") or rni.get("outcome_summary") or ""
        acceptance_criteria = it.get("acceptance_criteria") or rni.get("acceptance_criteria") or ""

        text_blob = "\n".join(str(x or "") for x in (source_hints, scope_summary, outcome_summary, acceptance_criteria))
        urls = sorted(set(
            u.rstrip(".,;)]")
            for u in URL_RE.findall(text_blob)
            if not re.search(r"feishu\.cn|larksuite\.com|supabase\.co", u, re.I)
        ))[:10]
        dois = sorted(set(m.rstrip(".,;:)") for m in DOI_RE.findall(text_blob)))[:10]

        demands_clean.append({
            "demand_id": did,
            "title": sanitize_text(it.get("title") or rni.get("title"), handles)[:250],
            "domain": it.get("domain") or rni.get("domain") or "",
            "priority": it.get("priority") or rni.get("priority") or "",
            "status": st,
            "target_type": it.get("target_type") or rni.get("target_type") or "",
            "target_ref": it.get("target_ref") or rni.get("target_ref") or "",
            "demand_edges": it.get("demand_edges") if it.get("demand_edges") is not None else rni.get("demand_edges"),
            "canonical_flow_id": it.get("canonical_flow_id") or rni.get("canonical_flow_id") or "",
            "build_wave": it.get("build_wave") or rni.get("build_wave") or "",
            "deliverable_type": it.get("deliverable_type") or rni.get("deliverable_type") or "",
            "work_bundle": it.get("work_bundle") or rni.get("work_bundle") or "",
            "flow_status": it.get("flow_status") or rni.get("flow_status") or "",
            "reason_code": sanitize_text(rc, handles),
            "result_ref": it.get("result_ref") or rni.get("result_ref") or "",
            "review_id": it.get("review_id") or rni.get("review_id") or "",
            "package_id": it.get("package_id") or it.get("central_package_id") or rrf.get("承接包号") or rrf.get("中央调度包号") or "",
            "work_mode": crow.get("建议工作模式", ""),
            "sub_class": crow.get("建议子类", ""),
            "suggested_pkg": crow.get("建议中央调度包号", "") or rrf.get("中央调度包号", "") or rrf.get("承接包号", ""),
            "national_db": crow.get("是否国家库需求", ""),
            "urls": urls,
            "dois": dois,
            "source_hints_clean": sanitize_text(source_hints, handles)[:400],
            "scope_summary_clean": sanitize_text(scope_summary, handles)[:400],
            "outcome_summary_clean": sanitize_text(outcome_summary, handles)[:300],
        })

    return {
        "summary_rc": rc_sum,
        "summary_err": sum_err,
        "summary": sum_clean,
        "packages_rc": rc_pkg,
        "packages_err": pkg_err,
        "packages_count": len(pkgs_clean),
        "packages": pkgs_clean,
        "list_rc": rc_list,
        "list_err": list_err,
        "demands_count": len(demands_clean),
        "status_counts": dict(status_counts),
        "reason_counts_top30": dict(reason_counts.most_common(30)),
        "demands": demands_clean,
    }, handles


def fetch_one_opinion(rid: str, handles: set[str], account_uuids: set[str]) -> tuple[str, list[str]]:
    cmd = [
        str(VENV_PY),
        str(LAUNCH_PY),
        "--role",
        "editor",
        "cli",
        "review",
        "opinions",
        "--id",
        rid,
        "--json",
    ]
    rc, op_data, _ = run_json(cmd, timeout=60, retries=3)
    opinions_clean: list[str] = []
    if rc == 0 and isinstance(op_data, dict):
        data_obj = op_data.get("data", {}) or {}
        # Strip any actor/user/reviewer keys recursively if present
        def clean_dict(obj: Any) -> Any:
            if isinstance(obj, dict):
                return {
                    k: clean_dict(v)
                    for k, v in obj.items()
                    if not any(bad in k.lower() for bad in ("user", "actor", "email", "reviewer", "submitter", "owner", "account"))
                }
            if isinstance(obj, list):
                return [clean_dict(x) for x in obj]
            if isinstance(obj, str):
                return sanitize_text(obj, handles, account_uuids)
            return obj

        cleaned = clean_dict(data_obj)
        opinions_clean.append(json.dumps(cleaned, ensure_ascii=False)[:2000])
    return rid, opinions_clean


def fetch_reviews(handles: set[str]) -> dict[str, Any]:
    all_rows = []
    account_uuids: set[str] = set()
    cursor = None
    pages = 0
    last_err = ""
    last_rc = 0
    total_reported = None

    while pages < 30:
        cmd = [
            str(VENV_PY),
            str(LAUNCH_PY),
            "--role",
            "editor",
            "cli",
            "review",
            "list",
            "--role",
            "submitter",
            "--limit",
            "100",
            "--json",
        ]
        if cursor:
            cmd.extend(["--cursor", str(cursor)])
        rc, data, err = run_json(cmd, timeout=90, retries=3)
        last_rc = rc
        last_err = err
        if rc != 0 or not isinstance(data, dict) or data.get("status") == "failed":
            break

        ctx = data.get("context", {})
        actor_id = ctx.get("actor", {}).get("id") if isinstance(ctx.get("actor"), dict) else None
        if isinstance(actor_id, str) and actor_id:
            account_uuids.add(actor_id)

        rows = (data.get("data", {}) or {}).get("items", [])
        comp = data.get("completeness", {}) or {}
        if total_reported is None:
            total_reported = comp.get("total")

        for r in rows:
            if not isinstance(r, dict):
                continue
            for key in ("reviewer_id", "user_id", "owner", "submitter_id", "actor_id"):
                val = r.get(key)
                if isinstance(val, str) and val:
                    account_uuids.add(val)

            rj = r.get("json") if isinstance(r.get("json"), dict) else {}
            dataset_name = ""
            if isinstance(rj.get("data"), dict):
                name_obj = rj["data"].get("name")
                if isinstance(name_obj, dict):
                    parts = [lang_text(name_obj.get(k)) for k in ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes")]
                    dataset_name = " ; ".join(p for p in parts if p)
                elif name_obj:
                    dataset_name = lang_text(name_obj)

            all_rows.append({
                "review_id": r.get("id", ""),
                "data_id": r.get("data_id", ""),
                "data_version": r.get("data_version", ""),
                "state_code": r.get("state_code"),
                "target_table": r.get("target_table", ""),
                "created_at": r.get("created_at", ""),
                "modified_at": r.get("modified_at", ""),
                "opinion_scope": r.get("opinion_scope", ""),
                "dataset_name": sanitize_text(dataset_name, handles, account_uuids)[:300],
            })

        pages += 1
        has_more = comp.get("hasMore")
        next_cursor = comp.get("nextCursor")
        if not has_more or not next_cursor or not rows:
            break
        cursor = next_cursor
        time.sleep(0.25)

    state_counts = Counter(r["state_code"] for r in all_rows)
    table_counts = Counter(r["target_table"] for r in all_rows)
    state_table_counts = Counter((r["state_code"], r["target_table"]) for r in all_rows)

    rejected_reviews = [r for r in all_rows if r["state_code"] is not None and int(r["state_code"]) < 0]
    # Query opinions for ALL rejected processes & lifecyclemodels (plus matching flows)
    target_rejected = [
        r for r in rejected_reviews
        if r["target_table"] in ("processes", "lifecyclemodels")
        or any(k in (r["dataset_name"] or "").lower() for k in ("核", "nuclear", "fuel", "heat", "钢", "steel", "连铸", "freight", "货运"))
    ]
    print(
        f"[fetch_live_readonly] Fetched {len(all_rows)} review rows "
        f"(states={dict(state_counts)}, tables={dict(table_counts)}), "
        f"querying opinions for {len(target_rejected)}/{len(rejected_reviews)} rejected reviews...",
        file=sys.stderr,
        flush=True,
    )

    op_map: dict[str, list[str]] = {}
    unique_rids = sorted({r["review_id"] for r in target_rejected if r["review_id"]})
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = {pool.submit(fetch_one_opinion, rid, handles, account_uuids): rid for rid in unique_rids}
        for fut in as_completed(futs):
            rid, ops = fut.result()
            op_map[rid] = ops

    rejected_opinions = []
    for r in target_rejected:
        rid = r["review_id"]
        rejected_opinions.append({
            "review_id": rid,
            "data_id": r["data_id"],
            "data_version": r["data_version"],
            "state_code": r["state_code"],
            "target_table": r["target_table"],
            "created_at": r["created_at"],
            "dataset_name": r["dataset_name"],
            "opinions_raw_sanitized": op_map.get(rid, []),
        })

    return {
        "rc": last_rc,
        "err": last_err,
        "pages": pages,
        "total_reported": total_reported,
        "count": len(all_rows),
        "state_counts": {str(k): v for k, v in state_counts.items()},
        "target_table_counts": dict(table_counts),
        "state_table_counts": {f"{k[0]}|{k[1]}": v for k, v in state_table_counts.items()},
        "rejected_count": len(rejected_reviews),
        "rejected_opinions_queried": len(rejected_opinions),
        "rejected_opinions": rejected_opinions,
        "rows": all_rows,
        "redacted_account_uuid_count": len(account_uuids),
    }


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    reviews_only = "--reviews-only" in sys.argv
    if reviews_only and OUT_PATH.is_file():
        existing = json.loads(OUT_PATH.read_text(encoding="utf-8"))
        feishu = existing["feishu_live"]
        _, _, handles = load_dec3_context()
        for p in feishu.get("packages", []):
            pass
    else:
        feishu, handles = fetch_feishu()
    reviews = fetch_reviews(handles)
    result = {
        "feishu_live": feishu,
        "tiangong_reviews_live": reviews,
    }
    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[fetch_live_readonly] Wrote {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)", file=sys.stderr)
    print(json.dumps({
        "feishu_summary_rc": feishu["summary_rc"],
        "feishu_demands_count": feishu["demands_count"],
        "feishu_status_counts": feishu["status_counts"],
        "feishu_packages_count": feishu["packages_count"],
        "reviews_total_reported": reviews["total_reported"],
        "reviews_fetched": reviews["count"],
        "reviews_state_table_counts": reviews["state_table_counts"],
        "rejected_opinions_queried": reviews["rejected_opinions_queried"],
    }, indent=2))


if __name__ == "__main__":
    main()

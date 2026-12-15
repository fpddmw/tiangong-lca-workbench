"""Build a private local intake register from workbench v5 and a read-only snapshot.

No production dispatch. This is a reproducible census, NOT a benchmark release.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import csv
import re
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lci_bench.checks.flow_registry import protected_families, load_flow_guardrails, flow_redline
from lci_bench.use_checks import ports, many, exact_key, model_edges
from lci_bench.work_orders import make_order, digest, document_sha256


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader=csv.DictReader(f)
        headers=reader.fieldnames
        if not headers or len(headers)!=len(set(headers)):
            raise ValueError("Missing or duplicate CSV fields")
        data=list(reader)
        if any(None in row or None in row.values() for row in data):
            raise ValueError("Inconsistent CSV width")
        return data


def save(path, data, fields=None):
    data = list(data)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=fields or list(data[0]))
        wr.writeheader()
        wr.writerows(data)


def dump(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def lines(path, seq):
    with path.open("w", encoding="utf-8") as f:
        for item in seq:
            f.write(json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n")


def open_frozen(f):
    if Path(str(f) + "-wal").is_file() and Path(str(f) + "-wal").stat().st_size:
        raise ValueError("Expected a checkpointed snapshot")
    return sqlite3.connect(f.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def payload(db, k):
    row = db.execute("select payload_json from payloads where key=?", (k,)).fetchone()
    return json.loads(row[0]) if row else {}


def census(db, selected):
    stocks = {k for (k,) in db.execute("select key from entities where kind='flow'")}
    processes = {
        k: (cn or en, geo, sha)
        for k, cn, en, geo, sha in db.execute(
            "select key,name_zh,name_en,location,payload_sha256 from entities where kind='process'"
        )
    }
    qrefs, users, shown, links, consumers = [defaultdict(set) for _ in range(5)]
    prior = []
    for k, body in db.execute("select key,payload_json from payloads where key like 'process/%'"):
        obj = json.loads(body)
        for x in ports(obj):
            f, d = x["flow"], x["direction"]
            if not f or not x["positive"]:
                continue
            if x["reference"]:
                qrefs[f, d].add(k)
            if d == "Input" and not x["reference"]:
                users[f].add(k)
            if f in selected:
                shown[f, d].add(k)
        pub = obj["processDataSet"].get("administrativeInformation", {}).get("publicationAndOwnership", {})
        for ref in many(pub.get("common:referenceToPrecedingDataSetVersion")):
            prev = exact_key("process", ref) if isinstance(ref, dict) else ""
            prior.append((prev, k))
    for k, body in db.execute("select key,payload_json from payloads where key like 'lifecyclemodel/%'"):
        for edge in model_edges(json.loads(body)):
            f, u, v = edge["flow"], edge["upstream"], edge["downstream"]
            if (
                f
                and edge["input_flow"] == f
                and u in qrefs[f, "Output"]
                and v in users[f]
                and u.split("@")[0] != v.split("@")[0]
            ):
                consumers[u].add((k, v, f))
                if f in selected:
                    links[f].add((k, u, v))
    revisions = []
    for old, new in sorted(prior):
        same = old.partition("@")[0] == new.partition("@")[0]
        valid = old in processes and same and old < new

        def signature(key):
            def quantity(v):
                try:
                    num = Decimal(str(v))
                    return num if num.is_finite() else ("unresolved", str(v))
                except InvalidOperation:
                    return ("unresolved", str(v))

            return Counter(
                (x["flow"], x["direction"], x["reference"], x["unit"], quantity(x["amount"]))
                for x in ports(payload(db, key))
            )

        a, b = (signature(old), signature(new)) if valid else (Counter(), Counter())
        revisions.append(
            {
                "previous": old,
                "current": new,
                "same_identity": same,
                "recoverable": valid,
                "removed_or_changed": sum((a - b).values()) if valid else "",
                "added_or_changed": sum((b - a).values()) if valid else "",
                "previous_edges": len(consumers.get(old, ())),
                "current_edges": len(consumers.get(new, ())),
                "old_sha": processes.get(old, ("", "", ""))[2],
                "new_sha": processes[new][2],
                "reason": "needs_change_reason_and_control" if valid else "verify_prior_identity",
                "release": "hold",
            }
        )
    return stocks, processes, qrefs, users, shown, links, revisions


def screen_order(order, protected, guardrails):
    """Host-only triage, adapted from the production v5 screener. Flags prompt review, never a platform change."""
    flags=set()
    title=order["raw"].get("生产活动英文名","").strip()
    if re.search(r"^nutrient supply from\b",title,re.I):
        flags.add("nutrient_supply_proxy")
    if len({t["direction"] for t in order["targets"]})>1:
        flags.add("mixed_input_output")
    for t in order["targets"]:
        uid,version=t["flow"].removeprefix("flow/").split("@")
        if version.startswith("00."):
            flags.add("legacy_v00_target_ref")
        if ("flow",uid) in protected:
            flags.add("ef31_target_ref")
        if problem:=flow_redline(uid,version,guardrails):
            flags.add(problem)
    return sorted(flags)


def index(v5, snap, quality, out):
    out.mkdir(parents=True, exist_ok=True)
    files = [
        v5 / n
        for n in (
            "process_tasks_v5.csv",
            "coverage_map_v5(1).csv",
            "review_required_v5.csv",
            "new_flows_v5.csv",
        )
    ]
    active, mapping, review, waiting = [read(f) for f in files]
    inputs = {f.name: document_sha256(f) for f in files + [snap / "BASE_MANIFEST.json"]}
    groups = defaultdict(list)
    for row in mapping:
        groups[row["task_id"]].append(row)
    if len({r["源行号"] for r in mapping}) != len(mapping):
        raise ValueError("Ambiguous source row")
    for data, tag in ((active, "ACTIVE"), (review, "REVIEW")):
        if Counter(r["task_id"] for r in data) != Counter(
            {r["task_id"]: 1 for r in mapping if r["状态"] == tag}
        ):
            raise ValueError("Routing mismatch: " + tag)
    if {(r["新流键"], k) for r in waiting for k in r["关联任务ID"].split(";")} != {
        (r["新流键"], r["task_id"]) for r in mapping if r["新流键"]
    }:
        raise ValueError("Unresolved new-flow membership")
    if {k for r in waiting for k in r["关联任务ID"].split(";")} != {
        r["task_id"] for r in mapping if r["状态"] == "WAIT_FLOW"
    }:
        raise ValueError("Waiting activity mismatch")
    protected=protected_families(ROOT)
    guardrails=load_flow_guardrails(ROOT)
    screened={}
    orders = {}
    frozen = {}
    for row in active:
        key = row["task_id"]
        source = groups[key]
        period = sorted({(x["有效期起"], x["有效期止"]) for x in source})
        if len(period) != 1:
            raise ValueError("Multiple periods in " + key)
        order = make_order(row, delivery="candidate", materials=inputs, period="/".join(period[0]))
        refs = Counter(
            (x["选定Flow_UUID"], x["选定版本"], x["方向"], x["角色"], x["ecoinvent参考流名称"])
            for x in source
        )
        actual = Counter(
            (x["uuid"], x["version"], x["方向"], x["角色"], x["产品"]) for x in json.loads(row["目标流明细"])
        )
        if refs != actual:
            raise ValueError("Role, product, version or direction conflict: " + key)
        orders[key] = order
        screened[key]=screen_order(order,protected,guardrails)
        for item in order["targets"]:
            f = item["flow"]
            if frozen.setdefault(f, item["unit"]) != item["unit"]:
                raise ValueError("Inconsistent units for " + f)
    lines(out / "requests.internal.jsonl", orders.values())
    save(out/"route_checks.csv", [dict(id=k,geography=order["geography"],flags="|".join(screened[k]),first_target_is_primary=order["targets"][0]["primary"],screen="check_first" if screened[k] else "continue_screen") for k,order in sorted(orders.items())])
    db = open_frozen(snap / "lci_store.sqlite")
    try:
        stocks, procs, qrefs, users, shown, links, revisions = census(db, frozen)
    finally:
        db.close()
    save(out / "revision_candidates.csv", revisions)
    catalog = {k: {"unit": v, "in_snapshot": k in stocks} for k, v in sorted(frozen.items())}
    dump(
        out / "frozen-flow-catalog.json",
        {
            "sha256": digest(catalog),
            "references": catalog,
            "scope": "intake only; not an authorization to substitute or create",
        },
    )
    # Existing development examples and all known same-interface siblings remain in quarantine.
    seen = {
        "ACT-1da91e3",
        "ACT-b128b98",
        "ACT-404767c",
        "ACT-1433a11",
        "ACT-d35d306",
        "ACT-b187ade",
        "ACT-cf1330f",
        "ACT-011aead3",
    }
    known = set()
    for r in mapping:
        if r["task_id"].startswith(tuple(seen)) or r["ecoinvent过程名称"].lower().startswith(
            ("potato production", "apple production")
        ):
            known.add(r["task_id"])
    tied = {r["ecoinvent过程名称"] for r in mapping if r["task_id"] in known}
    rows, exposure, missing, reasons = [], [], [], Counter()
    tasks_by_f = defaultdict(list)
    for key, source in sorted(groups.items()):
        first = source[0]
        tags = {x["状态"] for x in source}
        route = "REVIEW" if "REVIEW" in tags else first["状态"]
        if not (len(tags) == 1 or tags == {"COVERED", "REVIEW"}):
            raise ValueError(key)
        order = orders.get(key)
        details = (order or {}).get("targets", [])
        flows = [x["flow"] for x in details]
        absent = [f for f in flows if f not in stocks]
        models = set()
        for item in details:
            f = item["flow"]
            tasks_by_f[f, item["direction"]].append(key)
            if item["direction"] == "Output":
                models.update(x[0] for x in links[f])
        linked_demo = any(m.startswith("lifecyclemodel/648b9225") for m in models)
        exposed = key in known or first["ecoinvent过程名称"] in tied or linked_demo
        gap = {
            "ACTIVE": "verify_site_source_use_and_licence",
            "REVIEW": "recover_unedited_request",
            "WAIT_FLOW": "verify_flow_and_mandate",
            "ELEMENTARY": "not_a_process_order",
            "COVERED": "covered_review_only",
        }[route]
        if absent:
            gap = "restore_versions"
        scope = "development" if exposed else ("not_dispatchable" if not order else "screen_only")
        flags=screened.get(key,[])
        if flags and scope=="screen_only":
            scope="check_first"
            gap="review_"+flags[0]
        reasons[route, scope, gap] += 1
        row = {
            "id": key,
            "pool": route,
            "source_rows": "|".join(x["源行号"] for x in source),
            "geography": first["地理代码"],
            "activity": first["ecoinvent过程名称"],
            "period": first["有效期起"] + "/" + first["有效期止"],
            "target_count": len(source),
            "type": order["raw"]["建模类型"] if order else "",
            "exact_targets": len(flows) - len(absent) if order else "",
            "flow_keys": "|".join(flows),
            "roles": "|".join(x["角色"] for x in source),
            "qref_versions": "|".join(str(len(qrefs[t["flow"], t["direction"]])) for t in details),
            "explicit_models": "|".join(sorted(models)),
            "request_digest": order["request_digest"] if order else "",
            "scope": scope,
            "triage": "|".join(flags),
            "gap": gap,
            "release": "hold",
        }
        rows.append(row)
        exposure.append(
            {
                "id": key,
                "source": "v5",
                "family": digest(first["ecoinvent过程名称"])[:16],
                "exposure": "known_or_related" if exposed else "not_cleared",
                "release": "hold",
            }
        )
        missing.append({"id": key, "missing": "|".join(absent), "next": gap})
    save(out / "candidate_register.csv", rows)
    save(out / "missing.csv", missing)
    save(
        out / "source_funnel.csv",
        ({"route": r, "scope": s, "action": g, "activities": n} for (r, s, g), n in sorted(reasons.items())),
    )
    interfaces = []
    for (f, d), tasks in sorted(tasks_by_f.items()):
        q = qrefs[f, d]
        counterpart = users[f] if d == "Output" else shown[f, "Output"]
        uu = lambda keys: {k.split("@")[0] for k in keys}
        interfaces.append(
            {
                "flow": f,
                "direction": d,
                "in_snapshot": f in stocks,
                "demand": len(tasks),
                "qref_processes": len(uu(q)),
                "qref_versions": len(q),
                "other_endpoints": len(uu(counterpart) - uu(q)),
                "occurrences": len(uu(shown[f, d])),
                "explicit_links": len(links[f]) if d == "Output" else "",
                "tasks": "|".join(tasks),
            }
        )
    save(out / "interfaces.csv", interfaces)
    save(
        out / "matched_links.csv",
        (
            {"flow": f, "model": m, "producer": p, "consumer": u}
            for f in sorted(links)
            for m, p, u in sorted(links[f])
        ),
        ["flow", "model", "producer", "consumer"],
    )
    lines(
        out / "inventory_candidates.internal.jsonl",
        (
            {
                "flow": f,
                "direction": d,
                "reference_processes": sorted(qrefs[f, d]),
                "other_occurrences": sorted(shown[f, d] - qrefs[f, d]),
                "input_processes": sorted(users[f]),
                "related_orders": ids,
            }
            for (f, d), ids in sorted(tasks_by_f.items())
        ),
    )
    for t in read(quality / "families.csv"):
        exposure.append(
            {
                "id": t["题组"],
                "source": "existing",
                "family": t["宽口径分组"],
                "exposure": "development",
                "release": "exclude",
            }
        )
    extras = quality.parent.parent / "lci_benchmark_v3_followup" / "quality" / "handoff.csv"
    if extras.exists():
        for t in read(extras):
            exposure.append(
                {
                    "id": t["盲号"],
                    "source": "followup",
                    "family": t["资料哈希"],
                    "exposure": "development",
                    "release": "exclude",
                }
            )
    ledger = {
        d["doc_id"]: d
        for d in map(
            json.loads, (ROOT / "datasets/inventory/corpus_documents_ledger.jsonl").read_text().splitlines()
        )
    }
    reserve = []
    for src, name, key, fam in (
        ("reserve", "reserve_ledger", "原编号", "定位分组"),
        ("local", "reserve_local", "原编号", "原编号"),
        ("external", "reserve_external", "版本", "来源族"),
    ):
        for t in read(quality / (name + ".csv")):
            d = ledger.get(t[key], {}) if src != "external" else {}
            action = t.get("处置") or t["状态"]
            leak = (
                "历史题" in action
                or d.get("prior_production") is True
                or d.get("prior_method_or_rule_use") is True
            )
            reserve.append(
                {
                    "id": (t[fam] + "-" + t[key]) if src == "external" else t[key],
                    "pool": src,
                    "family": t[fam],
                    "ref": d.get("sha256", t.get("发布页所列MD5", "")),
                    "permission": d.get("open_redistribution_status", "check"),
                    "prior_use": bool(leak),
                    "action": action,
                    "release": "exclude" if leak else "hold",
                }
            )
    if len({(x["pool"], x["id"]) for x in reserve}) != len(reserve):
        raise ValueError("Ambiguous reserve source")
    save(out / "reserve_register.csv", reserve)
    exposure.extend(
        dict(id=x["id"], source=x["pool"], family=x["family"], exposure=x["action"], release=x["release"])
        for x in reserve
    )
    save(out / "exposure.csv", exposure)
    outputs = [x for x in interfaces if x["direction"] == "Output" and x["in_snapshot"]]
    summary = dict(
        input_hashes=inputs,
        routes=dict(Counter(x["pool"] for x in rows)),
        groups=len(rows),
        execution_orders=len(active),
        triage_activities=sum(bool(v) for v in screened.values()),
        triage_flags=dict(Counter(x for flags in screened.values() for x in flags)),
        primary_not_first=sum(not order["targets"][0]["primary"] for order in orders.values()),
        exact_unexposed_after_triage=sum(r["scope"]=="screen_only" and r["target_count"]==r["exact_targets"] for r in rows),
        targets=sum(len(o["targets"]) for o in orders.values()),
        wait_sibling_rows=sum(r["状态"] == "WAIT_FLOW" and not r["新流键"] for r in mapping),
        exact_tasks=sum(bool(r["flow_keys"]) and r["target_count"] == r["exact_targets"] for r in rows),
        two_target_exact=sum(r["target_count"] == r["exact_targets"] == 2 for r in rows),
        unexposed_two_target_by_role=dict(
            Counter(
                r["type"]
                for r in rows
                if r["scope"] == "screen_only" and r["target_count"] == r["exact_targets"] == 2
            )
        ),
        unique_flow_versions=len(frozen),
        output_exact=len(outputs),
        nonref_only=sum(
            not x["qref_processes"] and bool(x["occurrences"]) and bool(x["other_endpoints"]) for x in outputs
        ),
        explicit=sum(bool(x["explicit_links"]) for x in outputs),
        declared_prior_edges=len(revisions),
        recoverable=sum(x["recoverable"] for x in revisions),
        prior_with_consumer=sum(x["recoverable"] and bool(x["previous_edges"]) for x in revisions),
        prior_with_port_diff=sum(
            x["recoverable"] and bool(x["added_or_changed"] or x["removed_or_changed"]) for x in revisions
        ),
        reserve_families=len({t["family"] for t in reserve if t["pool"] == "reserve"}),
        release_ready=0,
    )
    dump(out / "intake.json", summary)
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("v5", "snap", "quality", "out"):
        ap.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(index(**vars(ap.parse_args())), ensure_ascii=False))

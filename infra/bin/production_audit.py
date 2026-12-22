"""Read native Runs or an explicit delivery plan. No discovery, execution or writes to projects."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys

from audit_core import (
    _METHOD_META_CACHE,
    _UUID_RE,
    _exchange_signature,
    _load_manifest_methods,
    _norm_name,
    _pick_lang_text,
    _read_list_metadata,
    check_graph,
    flow_identity_key,
    installed_methods,
    port,
    resolve_method_names,
    unique,
    validate_numeric,
)
from audit_hygiene import (
    AGENTS_MD_MARKER_RE,
    BARE_SYSTEM_TAG_RE,
    CREDENTIAL_ASSIGN_RE,
    EXPORT_RESTRICTED_PREFIXES,
    LOCAL_PATH_RE,
    MAX_EXTENSIONLESS_TEXT_BYTES,
    OUTSIDE_SESSION_CONTENT_RE,
    PLACEHOLDER_RE,
    RAW_SESSION_CONTENT_RE,
    RAW_SESSION_NAME_RE,
    SECRET_PATTERNS,
    SKIP_DIRS,
    SYSTEM_BLOCK_RE,
    TEXT_SUFFIXES,
    _is_placeholder,
    _load_restricted_sources,
    _restricted_path_candidates,
    hygiene_scan,
    sanitize_text,
    write_self_eval,
)
from audit_materiality import check_materiality
from lca_checks import number, reference, require
from production_release import safe


def _resolve_method_names(method_ids):
    return resolve_method_names(
        method_ids,
        installed_fn=installed_methods,
        cache=_METHOD_META_CACHE,
    )


def inspect(load, layout, ledger=None, *, method_names=None, top_flows_limit=3):
    """load(relative name) returns exact bytes. Also used with frozen blobs."""
    require(layout in ("native", "flat"), "layout")
    prefix = "output/" if layout == "native" else ""
    raw = load(prefix + "prepared.json")
    prepared = json.loads(raw, object_pairs_hook=unique)
    calc = json.loads(load(prefix + "result.json"), object_pairs_hook=unique)
    lcia = json.loads(
        load("calc_lcia.json" if prefix else "lcia_25.json"), object_pairs_hook=unique
    )
    require(
        calc["preparedArtifactSha256"] == sha256(raw).hexdigest()
        and calc["modelHash"] == prepared["modelHash"],
        "wrong prepared/result binding",
    )
    require(calc["completeLciaScores"] is True, "incomplete calculation")
    items = lcia if isinstance(lcia, list) else lcia["items"]
    if isinstance(lcia, dict):
        require(lcia["count"] == len(items), "LCIA count")
    values = {a["id"]: a for a in items}
    n, m = prepared["numeric"], prepared["model"]
    axes = n["methodAxes"]
    if method_names is None:
        method_names = _resolve_method_names([a["id"] for a in axes])
    require(
        len(set(a["id"] for a in axes))
        == len(axes)
        == len(values)
        == len(items)
        == len(calc["h"])
        > 0,
        "method coverage",
    )
    require(
        len(n["views"]) == len(calc["x"]) and len(n["inventoryAxes"]) == len(calc["g"]),
        "numeric axes",
    )
    graph = check_graph(m)
    sig_sets = defaultdict(set)
    for inst in m["instances"]:
        pid = reference(inst["process"])
        sig_sets[pid].add(_exchange_signature(inst["exchanges"]))
    process_signatures = {pid: sorted(sigs) for pid, sigs in sorted(sig_sets.items())}
    require(
        len({port(x["port"]) for x in n["views"]}) == len(n["views"]),
        "duplicate numeric view",
    )
    require(
        [v["port"] for v, y in zip(n["views"], n["y"]) if y] == [m["reference"]],
        "demand reference mismatch",
    )
    inv_axes = n["inventoryAxes"]
    inv_keys = [flow_identity_key(ax) for ax in inv_axes]
    flow_limit = None if (top_flows_limit is None or int(top_flows_limit) <= 0) else int(top_flows_limit)
    out = dict(
        graph=graph,
        process_signatures=process_signatures,
        reference=n["reference"],
        demand=math.fsum(n["y"]),
        residuals=validate_numeric(n, calc),
        axes={},
    )
    if ledger is not None:
        require(isinstance(ledger, dict), "invalid numerical ledger")
        require(set(ledger) == set(values), "declared axis coverage")
    name_mismatches = []
    for axis, h, row in zip(axes, calc["h"], n["c"]):
        mid = axis["id"]
        v = values[mid]
        require(
            reference(v) == reference(axis)
            and axis["unit"] == v["unit"]
            and math.isclose(h, number(v["amount"]), rel_tol=1e-9),
            "LCIA " + mid,
        )
        flows = [(j, c * g) for j, (c, g) in enumerate(zip(row, calc["g"])) if c and g]
        active_c_b = [(i, c, n["b"][i]) for i, c in enumerate(row) if c]
        processes = defaultdict(float)
        proc_flow_terms = defaultdict(lambda: defaultdict(list))
        for j, (view, x) in enumerate(zip(n["views"], calc["x"])):
            pid = graph["processes"][view["port"]["instanceId"]]
            processes[pid] += x * math.fsum(c * b_row[j] for _, c, b_row in active_c_b)
            if x:
                pf = proc_flow_terms[pid]
                for i, c, b_row in active_c_b:
                    b_ij = b_row[j]
                    if b_ij:
                        pf[i].append(x * c * b_ij)
        ranked = sorted(processes.items(), key=lambda pair: -abs(pair[1]))
        gross = math.fsum(abs(val) for val in processes.values())
        process_driving_flows = {}
        for pid, flow_map in proc_flow_terms.items():
            nonzero = [(i, math.fsum(terms)) for i, terms in flow_map.items()]
            nonzero = [(i, val) for i, val in nonzero if val]
            if not nonzero:
                continue
            nonzero.sort(key=lambda pair: (-abs(pair[1]), pair[0]))
            p_gross = math.fsum(abs(val) for _, val in nonzero)
            p_net = math.fsum(val for _, val in nonzero)
            shown = nonzero if flow_limit is None else nonzero[:flow_limit]
            top3_abs = math.fsum(abs(val) for _, val in nonzero[:3])
            top1_share = abs(nonzero[0][1]) / p_gross if p_gross else 0.0
            top3_cov = min(1.0, top3_abs / p_gross) if p_gross else 0.0
            process_driving_flows[pid] = dict(
                flow_count=len(nonzero),
                top1_share=top1_share,
                top3_coverage=top3_cov,
                residual_share=max(0.0, 1.0 - top3_cov),
                net_to_gross_ratio=abs(p_net) / p_gross if p_gross else 0.0,
                truncated_flow_count=max(0, len(nonzero) - len(shown)),
                flows=[
                    dict(
                        axis=inv_axes[i],
                        key=inv_keys[i],
                        contribution=val,
                        share_in_process_abs=abs(val) / p_gross if p_gross else 0.0,
                    )
                    for i, val in shown
                ],
            )
        reported_name = (
            _pick_lang_text(axis.get("name"), "en")
            or _pick_lang_text(v.get("name"), "en")
        )
        canonical_name = (method_names or {}).get(mid)
        name = canonical_name or reported_name
        if (
            reported_name
            and canonical_name
            and _norm_name(reported_name) != _norm_name(canonical_name)
        ):
            name_mismatches.append(
                dict(
                    method=mid,
                    version=axis["version"],
                    unit=axis["unit"],
                    reported_name=reported_name,
                    canonical_name=canonical_name,
                )
            )
        item = dict(
            name=name,
            reported_name=reported_name,
            canonical_name=canonical_name,
            version=axis["version"],
            unit=axis["unit"],
            native=h,
            active_flows=len(flows),
            zero=None
            if h
            else (
                "no_factor"
                if not any(row)
                else "no_active_inventory"
                if not flows
                else "cancellation"
            ),
            processes=ranked,
            process_driving_flows=process_driving_flows,
            top_share_abs=abs(ranked[0][1]) / gross if gross else None,
            leading_flows=[
                dict(axis=inv_axes[i], amount=t)
                for i, t in sorted(flows, key=lambda pair: -abs(pair[1]))[:5]
            ],
        )
        if ledger is not None:
            d = ledger[mid]
            require(
                re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,89}", mid)
                and set(d) <= {"unit", "version", "terms", "amount"},
                "invalid ledger axis",
            )
            require(
                d["unit"] == axis["unit"] and d["version"] == axis["version"],
                "declared version/unit " + mid,
            )
            terms = d.get("terms", [])
            require(isinstance(terms, list), "invalid adjustment list")
            ids = set()
            for t in terms:
                require(t["id"] and t["id"] not in ids, "repeated term " + mid)
                require(
                    re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,89}", t["id"])
                    and set(t) <= {"id", "amount", "port"},
                    "invalid term fields",
                )
                ids.add(t["id"])
                if "port" in t:
                    require(
                        t["port"] in graph["cutoffs"], "unknown cutoff " + t["port"]
                    )
            total = math.fsum([h] + [number(t["amount"]) for t in terms])
            require(
                math.isclose(total, number(d["amount"]), rel_tol=1e-9),
                "declared value mismatch " + mid,
            )
            item.update(declared=d["amount"], terms=terms, residual=d["amount"] - total)
        out["axes"][mid] = item
    out["review"] = dict(
        zeros=[k for k, v in out["axes"].items() if v["zero"]],
        unmapped_cutoffs={
            k: sorted(
                set(graph["cutoffs"]) - {t.get("port") for t in v.get("terms", [])}
            )
            for k, v in out["axes"].items()
            if graph["cutoffs"]
        },
        inactive_inventory=[
            ax
            for i, ax in enumerate(inv_axes)
            if calc["g"][i] and not any(r[i] for r in n["c"])
        ],
        name_mismatches=name_mismatches,
    )
    return out


def portfolio(cases):
    users = defaultdict(set)
    attributes = defaultdict(dict)
    axis_cases = defaultdict(list)
    axis_meta = {}
    axis_zeros = defaultdict(
        lambda: {"no_factor": [], "no_active_inventory": [], "cancellation": []}
    )
    sig_map = defaultdict(lambda: defaultdict(set))
    for key, r in cases.items():
        for pid in r["graph"]["processes"].values():
            users[pid].add(key)
        for pid, sigs in (r.get("process_signatures") or {}).items():
            items = [sigs] if isinstance(sigs, str) else list(sigs)
            for sig in items:
                sig_map[pid][sig].add(key)
        for name, value in r.get("assumptions", {}).items():
            attributes[name][key] = value
        for mid, ax in (r.get("axes") or {}).items():
            axis_cases[mid].append(key)
            if mid not in axis_meta:
                axis_meta[mid] = dict(name=ax.get("name"), unit=ax.get("unit"))
            elif not axis_meta[mid].get("name") and ax.get("name"):
                axis_meta[mid]["name"] = ax.get("name")
            reason = ax.get("zero")
            if reason:
                axis_zeros[mid].setdefault(reason, []).append(key)
    zero_axes_summary = {}
    for mid in sorted(axis_zeros):
        by_reason = {k: sorted(v) for k, v in axis_zeros[mid].items()}
        zero_count = sum(len(v) for v in by_reason.values())
        total = len(axis_cases[mid])
        if zero_count:
            zero_axes_summary[mid] = dict(
                name=axis_meta[mid].get("name"),
                unit=axis_meta[mid].get("unit"),
                total_cases=total,
                zero_cases=zero_count,
                by_reason=by_reason,
                all_zero=(zero_count == total),
            )
    identity_collisions = []
    for pid in sorted(sig_map):
        variants = sig_map[pid]
        if len(variants) >= 2:
            identity_collisions.append(
                dict(
                    process=pid,
                    variant_count=len(variants),
                    variants=[
                        dict(signature=sig, cases=sorted(cs))
                        for sig, cs in sorted(variants.items())
                    ],
                )
            )
    name_mismatches = []
    for key in sorted(cases):
        for mm in ((cases[key].get("review") or {}).get("name_mismatches") or []):
            name_mismatches.append(dict(case=key, **mm))
    return dict(
        shared_processes={
            p: sorted(keys) for p, keys in users.items() if len(keys) > 1
        },
        assumptions={
            name: dict(
                values=v,
                missing=sorted(set(cases) - v.keys()),
                different=len(set(json.dumps(x, sort_keys=True) for x in v.values()))
                > 1,
            )
            for name, v in attributes.items()
        },
        zero_axes_summary=zero_axes_summary,
        identity_collisions=identity_collisions,
        name_mismatches=name_mismatches,
    )


def background(paths, inventory=(), *, method_names=None):
    """Compare only explicitly selected peers. Read paired TianGong get-result exports."""
    rows = []
    seen = set()
    pairs = {}
    for path in inventory:
        raw = json.loads(path.read_bytes(), object_pairs_hook=unique)
        src = reference(raw["source"])
        require(
            raw["complete"] is True
            and src not in pairs
            and len(raw["data"]["items"]) == raw["data"]["nonzeroCount"],
            "incomplete or duplicate inventory",
        )
        pairs[src] = raw
    groups = defaultdict(list)
    group_names = {}
    name_mismatches = []
    for path in paths:
        data = json.loads(path.read_bytes(), object_pairs_hook=unique)
        src = reference(data["source"])
        require(
            src not in seen and data["complete"] is True,
            "duplicate or incomplete background " + src,
        )
        seen.add(src)
        ref = data["data"]["result"]["quantitativeReference"]
        amount = number(ref["value"])
        require(amount > 0, "reference quantity")
        unit = ref["unit"]["name"]
        paired = pairs.pop(src, None)
        details = None
        if paired:
            require(
                paired["publication"] == data["publication"]
                and paired["data"]["result"] == data["data"]["result"],
                "inventory publication mismatch",
            )
            flows = paired["data"]["items"]
            details = dict(count=len(flows), directions={}, water_candidates=[])
            for f in flows:
                key = f["key"]
                direction = key["direction"]
                details["directions"][direction] = (
                    details["directions"].get(direction, 0) + 1
                )
                if re.search(r"water|水", key.get("flowName") or "", re.I):
                    details["water_candidates"].append(
                        dict(key=key, per_unit=number(f["amount"]) / amount)
                    )
        scores = {}
        impacts = data["data"]["impacts"]
        active_names = method_names
        if active_names is None:
            active_names = _resolve_method_names([hit["method"]["id"] for hit in impacts])
        for hit in impacts:
            m = hit["method"]
            key = reference(m)
            require(key not in scores, "duplicate impact")
            reported_name = (
                _pick_lang_text(m.get("name"), "en")
                or _pick_lang_text(m.get("description"), "en")
            )
            canonical_name = (active_names or {}).get(m["id"])
            name = canonical_name or reported_name
            if (
                reported_name
                and canonical_name
                and _norm_name(reported_name) != _norm_name(canonical_name)
            ):
                name_mismatches.append(
                    dict(
                        process=src,
                        method=m["id"],
                        version=m["version"],
                        unit=m["unit"],
                        reported_name=reported_name,
                        canonical_name=canonical_name,
                    )
                )
            value = number(hit["amount"]) / amount
            scores[key] = dict(
                name=name,
                reported_name=reported_name,
                canonical_name=canonical_name,
                value=value,
                unit=m["unit"],
            )
            gkey = (key, m["unit"], unit, ref.get("direction"))
            groups[gkey].append((src, value))
            if name and gkey not in group_names:
                group_names[gkey] = name
        require(scores, "empty background")
        rows.append(
            dict(
                process=src,
                path=str(path),
                reference=ref,
                impacts_per_unit=scores,
                inventory=details,
                publication=data.get("publication"),
            )
        )
    require(not pairs, "inventory without corresponding LCIA")
    ratios = []
    for (method, impact, unit, direction), v in groups.items():
        nonzero = [abs(x) for _, x in v if x]
        ratios.append(
            dict(
                method=method,
                name=group_names.get((method, impact, unit, direction)),
                unit=impact,
                per=unit,
                direction=direction,
                values=dict(v),
                missing=sorted(seen - set(s for s, _ in v)),
                zeros=[s for s, x in v if not x],
                magnitude_ratio=max(nonzero) / min(nonzero)
                if len(nonzero) > 1
                else None,
            )
        )
    return dict(
        backgrounds=rows,
        comparisons=ratios,
        name_mismatches=name_mismatches,
        scope="LCIA exports, check equivalence and inventory independently",
    )


def table(cases):
    lines = [
        "| Product | Stage | Scenario | Case | Method | Name | Version | Unit | Native | Adjustment | Declared |",
        "|---|---|---|---|---|---|---|---|---:|---:|---:|",
    ]
    for key, r in cases.items():
        for mid, a in r["axes"].items():
            fields = [r.get(k, "") for k in ("product", "stage", "scenario")] + [
                key,
                mid,
                a.get("name") or "",
                a["version"],
                a["unit"],
                a["native"],
                math.fsum(t["amount"] for t in a["terms"]) if "terms" in a else "—",
                a.get("declared", "—"),
            ]
            lines.append(
                "| "
                + " | ".join(
                    str(x).replace("|", "\\|").replace("\n", " ") for x in fields
                )
                + " |"
            )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="*", type=Path)
    parser.add_argument(
        "--plan", type=Path, help="live delivery plan, paths relative to --root"
    )
    parser.add_argument("--root", type=Path)
    parser.add_argument(
        "--background",
        nargs="+",
        type=Path,
        help="comparable get-result LCIA JSON exports",
    )
    parser.add_argument(
        "--table", type=Path, help="create Markdown table without overwriting"
    )
    parser.add_argument(
        "--inventory",
        nargs="+",
        type=Path,
        help="optional matching get-result LCI files for --background",
    )
    parser.add_argument(
        "--methods",
        action="store_true",
        help="read checked installed method identities",
    )
    parser.add_argument(
        "--hygiene",
        type=Path,
        help="scan directory for local paths, secrets, symlinks, restricted sources, and raw .jsonl",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        help="optional evidence-registry.json for --hygiene",
    )
    parser.add_argument(
        "--materiality",
        action="store_true",
        help="run advisory materiality observer with flow-level drivers and cutoff check",
    )
    parser.add_argument(
        "--evidence-meta",
        type=Path,
        help="optional process/flow evidence metadata JSON for --materiality",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.05,
        help="materiality share threshold for --materiality (default 0.05)",
    )
    parser.add_argument(
        "--top-flows",
        type=int,
        default=3,
        help="max driving elementary flows reported per (axis, process); 0 expands all nonzero flows (default 3)",
    )
    parser.add_argument(
        "--require-methods",
        nargs="+",
        help="verify these method IDs (or id@version) are present in outputs",
    )
    parser.add_argument(
        "--self-eval-out",
        type=Path,
        help="atomically write self-check JSON inside a self_eval/ directory (mode 0700)",
    )
    a = parser.parse_args()
    if (
        sum(map(bool, (a.runs, a.background, a.plan, a.methods, a.hygiene))) != 1
        or bool(a.plan) != bool(a.root)
        or ((a.background or a.methods or a.hygiene) and a.table)
        or (a.inventory and not a.background)
        or (a.registry and not a.hygiene)
        or ((a.materiality or a.evidence_meta) and not (a.runs or a.plan))
        or (a.require_methods and not (a.runs or a.plan or a.background))
        or a.top_flows < 0
    ):
        parser.error(
            "choose --methods, --hygiene DIR, Run directories, --root PROJECT --plan PLAN, or --background FILE ..."
        )
    failures = []
    results = {}
    try:
        if a.methods:
            out_obj = installed_methods()
            if a.self_eval_out:
                write_self_eval(a.self_eval_out, out_obj)
            print(json.dumps(out_obj, ensure_ascii=False, indent=2))
            return
        if a.hygiene:
            scan = hygiene_scan(a.hygiene, registry_path=a.registry)
            if a.self_eval_out:
                write_self_eval(a.self_eval_out, scan)
            print(json.dumps(scan, ensure_ascii=False, allow_nan=False))
            if not scan["ok"]:
                sys.exit(1)
            return
        if a.background:
            bg = background(a.background, a.inventory or [])
            missing_req = {}
            if a.require_methods:
                for row in bg["backgrounds"]:
                    present_refs = set(row["impacts_per_unit"])
                    present_ids = {ref.split("@", 1)[0] for ref in present_refs}
                    miss = [
                        req
                        for req in a.require_methods
                        if (
                            req not in present_refs
                            if "@" in req
                            else req not in present_ids
                        )
                    ]
                    if miss:
                        missing_req[row["process"]] = miss
            bg_ok = not missing_req
            out_obj = dict(ok=bg_ok, **bg)
            if a.require_methods:
                out_obj["missing_requested_axes"] = missing_req
            if a.self_eval_out:
                write_self_eval(a.self_eval_out, out_obj)
            print(json.dumps(out_obj, ensure_ascii=False, allow_nan=False))
            if not bg_ok:
                sys.exit(1)
            return
        if a.plan:
            entries = json.loads(a.plan.read_bytes(), object_pairs_hook=unique)[
                "expected_models"
            ]
            require(entries, "empty expected_models")
        else:
            entries = [dict(directory=str(path)) for path in a.runs]
        for entry in entries:
            key = entry["directory"]
            try:
                require(key not in results, "duplicate run")
                path = safe(a.root, key) if a.root else Path(key)
                ledger_raw = (
                    safe(a.root, entry["values"]).read_bytes()
                    if "values" in entry
                    else None
                )
                ledger = (
                    json.loads(ledger_raw, object_pairs_hook=unique)
                    if ledger_raw is not None
                    else None
                )
                require(
                    ledger_raw is None or isinstance(ledger, dict),
                    "invalid numerical ledger",
                )
                files = {}
                if ledger is not None:
                    files[entry["values"]] = sha256(ledger_raw).hexdigest()

                def load(name):
                    raw = safe(path, name).read_bytes()
                    files[name] = sha256(raw).hexdigest()
                    return raw

                layout = (
                    "native" if (path / "output/prepared.json").is_file() else "flat"
                )
                r = inspect(load, layout, ledger, top_flows_limit=a.top_flows)
                r.update(
                    {
                        k: entry[k]
                        for k in ("product", "stage", "scenario", "assumptions")
                        if k in entry
                    }
                )
                r.update(
                    inputs=files,
                    checked=["binding", "equations", "links", "LCIA"]
                    + (["declarations"] if ledger is not None else []),
                    skipped=[] if ledger is not None else ["declarations"],
                )
                results[key] = r
            except (
                OSError,
                ValueError,
                TypeError,
                ArithmeticError,
                KeyError,
                IndexError,
                AttributeError,
            ) as ex:
                failures.append(dict(directory=key, error=str(ex)))
        if a.table and not failures:
            with a.table.open("x", encoding="utf-8") as f:
                f.write(table(results))
        materiality_report = None
        if a.materiality:
            ev_meta = None
            if a.evidence_meta:
                require(
                    not a.evidence_meta.is_symlink(),
                    f"symlink in evidence-meta: {a.evidence_meta}",
                )
                ev_meta = json.loads(
                    a.evidence_meta.read_bytes(), object_pairs_hook=unique
                )
            materiality_report = check_materiality(
                results, evidence_meta=ev_meta, threshold=a.threshold
            )
        missing_req = {}
        if a.require_methods:
            for key, r in sorted(results.items()):
                axes = r.get("axes") or {}
                present_refs = {f"{mid}@{ax['version']}" for mid, ax in axes.items()}
                present_ids = set(axes)
                miss = [
                    req
                    for req in a.require_methods
                    if (
                        req not in present_refs
                        if "@" in req
                        else req not in present_ids
                    )
                ]
                if miss:
                    missing_req[key] = miss
        overall_ok = (not failures) and (not missing_req)
        payload = dict(
            ok=overall_ok,
            checked=len(results),
            expected=len(entries),
            failures=failures,
            cases=results,
            **portfolio(results),
        )
        if a.require_methods:
            payload["missing_requested_axes"] = missing_req
        if materiality_report is not None:
            payload["materiality"] = materiality_report
        if a.self_eval_out:
            write_self_eval(a.self_eval_out, payload)
        print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
        if not overall_ok:
            sys.exit(1)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ArithmeticError,
    ) as ex:
        parser.error(str(ex))


if __name__ == "__main__":
    main()

"""Neutral advisory materiality observer with flow-level drivers and navigation grouping."""

import math

from audit_core import _norm_name
from lca_checks import number, require

_PASSTHROUGH_TEXT_FIELDS = ("note", "basis", "summary", "source")


def _normalize_scope_tokens(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        token = raw.strip()
        return [token] if token else []
    if isinstance(raw, (list, tuple, set)):
        out = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
        return out
    return []


def _flow_match_tokens(flow_entry):
    tokens = set()
    key = flow_entry.get("key")
    if isinstance(key, str) and key:
        tokens.add(_norm_name(key))
        head = key.split("|", 1)[0]
        tokens.add(_norm_name(head))
        tokens.add(_norm_name(head.split("@", 1)[0]))
    ax = flow_entry.get("axis")
    if isinstance(ax, dict):
        fl = ax.get("flow")
        if isinstance(fl, dict):
            fid = str(fl.get("id") or "").strip()
            fver = str(fl.get("version") or "").strip()
            if fid:
                tokens.add(_norm_name(fid))
                if fver:
                    tokens.add(_norm_name(f"{fid}@{fver}"))
        for k in ("id", "name"):
            v = ax.get(k)
            if isinstance(v, str) and v.strip():
                tokens.add(_norm_name(v))
    elif isinstance(ax, str) and ax.strip():
        tokens.add(_norm_name(ax))
    return tokens


def _classify_coverage_scope(meta, *, axis_id, axis_version, axis_name, driving_flows):
    if meta is None:
        return "unannotated"
    axes_tokens = {_norm_name(t) for t in _normalize_scope_tokens(meta.get("covered_axes"))}
    flow_tokens = {_norm_name(t) for t in _normalize_scope_tokens(meta.get("covered_flows"))}
    if not axes_tokens and not flow_tokens:
        return "process_level_unscoped"

    axis_candidates = {_norm_name(axis_id)}
    if axis_version:
        axis_candidates.add(_norm_name(f"{axis_id}@{axis_version}"))
    if axis_name:
        axis_candidates.add(_norm_name(axis_name))
    axis_hit = bool(axes_tokens & axis_candidates) if axes_tokens else None

    flow_hit = None
    if flow_tokens:
        if driving_flows:
            primary_hit = bool(flow_tokens & _flow_match_tokens(driving_flows[0]))
            any_hit = any(bool(flow_tokens & _flow_match_tokens(f)) for f in driving_flows)
            flow_hit = "primary" if primary_hit else ("secondary" if any_hit else "none")
        else:
            flow_hit = "none"

    if axis_hit is not None and flow_hit is not None:
        if axis_hit and flow_hit == "primary":
            return "scoped_match"
        if axis_hit or flow_hit != "none":
            return "scoped_partial"
        return "scoped_other"
    if axis_hit is not None:
        return "scoped_match" if axis_hit else "scoped_other"
    if flow_hit == "primary":
        return "scoped_match"
    if flow_hit == "secondary":
        return "scoped_partial"
    return "scoped_other"


def check_materiality(cases, *, evidence_meta=None, threshold=0.05):
    """Advisory observer for material contributors, flow-level drivers, unannotated rows, and cutoffs."""
    thr = number(threshold)
    require(0 < thr <= 1, "threshold must be in (0, 1]")
    meta_map = {} if evidence_meta is None else evidence_meta
    require(isinstance(meta_map, dict), "invalid evidence_meta")
    if (
        isinstance(meta_map.get("processes"), dict)
        and not any(
            isinstance(v, dict) and "evidence_level" in v
            for k, v in meta_map.items()
            if k != "processes"
        )
    ):
        meta_map = meta_map["processes"]

    def _lookup(case_key, pid):
        for candidate in (
            f"{case_key}:{pid}",
            pid,
            pid.split("@", 1)[0] if "@" in pid else None,
        ):
            if candidate and isinstance(meta_map.get(candidate), dict):
                return meta_map[candidate]
        return None

    material_contributors = []
    unannotated_contributors = []
    gaps = []
    groups = {}
    proc_buckets = {}
    annotated_rows = 0
    checked_rows = 0
    top1_below_half_rows = 0
    top3_below_80pct_rows = 0

    for case_key, case_data in sorted(cases.items()):
        for mid, axis in sorted(case_data.get("axes", {}).items()):
            ranked = axis.get("processes") or []
            gross = math.fsum(abs(v) for _, v in ranked)
            axis_name = axis.get("name")
            axis_ver = axis.get("version")
            proc_drivers_map = axis.get("process_driving_flows") or {}
            for pid, val in ranked:
                share = abs(val) / gross if gross else 0.0
                if share < thr:
                    continue
                p_drv = proc_drivers_map.get(pid)
                driving_flows = list(p_drv.get("flows") or []) if isinstance(p_drv, dict) else []
                flow_count = int(p_drv.get("flow_count", 0)) if isinstance(p_drv, dict) else 0
                top1_share = p_drv.get("top1_share") if isinstance(p_drv, dict) else None
                top3_cov = p_drv.get("top3_coverage") if isinstance(p_drv, dict) else None
                residual = p_drv.get("residual_share") if isinstance(p_drv, dict) else None
                net_to_gross = p_drv.get("net_to_gross_ratio") if isinstance(p_drv, dict) else None
                truncated_cnt = (
                    int(p_drv.get("truncated_flow_count", 0))
                    if isinstance(p_drv, dict)
                    else 0
                )

                if top1_share is not None and top1_share < 0.5:
                    top1_below_half_rows += 1
                if top3_cov is not None and top3_cov < 0.8:
                    top3_below_80pct_rows += 1

                item = dict(
                    case=case_key,
                    axis=mid,
                    axis_name=axis_name,
                    process=pid,
                    share=share,
                    value=val,
                    driving_flows=driving_flows,
                    driving_flow_count=flow_count,
                    top1_share=top1_share,
                    top3_coverage=top3_cov,
                    residual_share=residual,
                    net_to_gross_ratio=net_to_gross,
                    truncated_flow_count=truncated_cnt,
                )

                meta = _lookup(case_key, pid)
                coverage_scope = _classify_coverage_scope(
                    meta,
                    axis_id=mid,
                    axis_version=axis_ver,
                    axis_name=axis_name,
                    driving_flows=driving_flows,
                )
                item["coverage_scope"] = coverage_scope

                level = None
                r2 = None
                proc_name = None
                note_text = None
                if meta is not None:
                    annotated_rows += 1
                    level = str(meta.get("evidence_level") or "").strip().upper() or None
                    raw_r2 = meta.get("round2_checked", False)
                    require(
                        isinstance(raw_r2, bool),
                        f"round2_checked must be a boolean for {pid}",
                    )
                    r2 = raw_r2 is True
                    if r2:
                        checked_rows += 1
                    item.update(
                        evidence_level=level,
                        round2_checked=r2,
                        root_cause=meta.get("root_cause"),
                    )
                    if isinstance(meta.get("name"), str) and meta["name"].strip():
                        proc_name = meta["name"].strip()
                        item["process_name"] = proc_name
                    for tf in _PASSTHROUGH_TEXT_FIELDS:
                        val_t = meta.get(tf)
                        if isinstance(val_t, str) and val_t.strip():
                            item[tf] = val_t.strip()
                            if note_text is None:
                                note_text = val_t.strip()
                    for sf in ("covered_axes", "covered_flows"):
                        tokens = _normalize_scope_tokens(meta.get(sf))
                        if tokens:
                            item[sf] = tokens
                    if level in ("E4", "E5") and not r2:
                        gaps.append(
                            dict(
                                case=case_key,
                                axis=mid,
                                axis_name=axis_name,
                                process=pid,
                                share=share,
                                evidence_level=level,
                                round2_checked=False,
                                root_cause=meta.get("root_cause"),
                                code="round2_remediation_required",
                                detail=(
                                    f"material contributor ({share:.1%} >= {thr:.0%}) "
                                    f"has {level} provenance without Round-2 remediation"
                                ),
                            )
                        )
                else:
                    unannotated_contributors.append(
                        dict(
                            case=case_key,
                            axis=mid,
                            axis_name=axis_name,
                            process=pid,
                            share=share,
                            value=val,
                            driving_flows=driving_flows,
                            driving_flow_count=flow_count,
                            top3_coverage=top3_cov,
                            residual_share=residual,
                        )
                    )

                material_contributors.append(item)

                # Navigation grouping by (process, primary_driving_flow_key) — index only
                primary_flow = driving_flows[0] if driving_flows else None
                primary_key = (
                    (primary_flow.get("key") or "__no_driving_flow__")
                    if isinstance(primary_flow, dict)
                    else "__no_driving_flow__"
                )
                primary_flow_identity = (
                    dict(axis=primary_flow.get("axis"), key=primary_key)
                    if isinstance(primary_flow, dict)
                    else None
                )
                gkey = (pid, primary_key)
                g = groups.get(gkey)
                if g is None:
                    g = dict(
                        process=pid,
                        process_name=proc_name,
                        primary_driving_flow=primary_flow_identity,
                        primary_driving_flow_key=primary_key,
                        row_count=0,
                        cases=set(),
                        axes={},
                        max_share=0.0,
                        min_primary_share=None,
                        min_top3_coverage=None,
                        max_residual_share=None,
                        max_flow_count=0,
                        multi_flow_rows=0,
                        evidence_levels=set(),
                        round2_checked_values=set(),
                        coverage_scopes=set(),
                        notes=[],
                    )
                    groups[gkey] = g
                g["row_count"] += 1
                g["cases"].add(case_key)
                g["max_share"] = max(g["max_share"], share)
                ax_entry = g["axes"].get(mid)
                if ax_entry is None:
                    g["axes"][mid] = dict(axis=mid, name=axis_name, max_share=share, row_count=1)
                else:
                    ax_entry["max_share"] = max(ax_entry["max_share"], share)
                    ax_entry["row_count"] += 1
                if top1_share is not None:
                    g["min_primary_share"] = (
                        top1_share
                        if g["min_primary_share"] is None
                        else min(g["min_primary_share"], top1_share)
                    )
                if top3_cov is not None:
                    g["min_top3_coverage"] = (
                        top3_cov
                        if g["min_top3_coverage"] is None
                        else min(g["min_top3_coverage"], top3_cov)
                    )
                if residual is not None:
                    g["max_residual_share"] = (
                        residual
                        if g["max_residual_share"] is None
                        else max(g["max_residual_share"], residual)
                    )
                g["max_flow_count"] = max(g["max_flow_count"], flow_count)
                if (top1_share is not None and top1_share < 0.5) or (
                    top3_cov is not None and top3_cov < 0.8
                ):
                    g["multi_flow_rows"] += 1
                if proc_name and not g["process_name"]:
                    g["process_name"] = proc_name
                if level is not None:
                    g["evidence_levels"].add(level)
                if r2 is not None:
                    g["round2_checked_values"].add(r2)
                g["coverage_scopes"].add(coverage_scope)
                if note_text and note_text not in g["notes"]:
                    g["notes"].append(note_text)

                # Process-level navigation bucket
                pb = proc_buckets.get(pid)
                if pb is None:
                    pb = dict(
                        process=pid,
                        process_name=proc_name,
                        row_count=0,
                        cases=set(),
                        axes={},
                        primary_flows=set(),
                        max_share=0.0,
                        peak_share=-1.0,
                        peak_case=None,
                        peak_axis=None,
                        peak_axis_name=None,
                        peak_driving_flow=None,
                        min_top3_coverage=None,
                        max_residual_share=None,
                        evidence_levels=set(),
                        round2_checked_values=set(),
                        coverage_scopes=set(),
                        notes=[],
                    )
                    proc_buckets[pid] = pb
                pb["row_count"] += 1
                pb["cases"].add(case_key)
                pb["primary_flows"].add(primary_key)
                pb["max_share"] = max(pb["max_share"], share)
                if share > pb["peak_share"]:
                    pb["peak_share"] = share
                    pb["peak_case"] = case_key
                    pb["peak_axis"] = mid
                    pb["peak_axis_name"] = axis_name
                    pb["peak_driving_flow"] = primary_flow_identity
                pax = pb["axes"].get(mid)
                if pax is None:
                    pb["axes"][mid] = dict(axis=mid, name=axis_name, max_share=share, row_count=1)
                else:
                    pax["max_share"] = max(pax["max_share"], share)
                    pax["row_count"] += 1
                if top3_cov is not None:
                    pb["min_top3_coverage"] = (
                        top3_cov
                        if pb["min_top3_coverage"] is None
                        else min(pb["min_top3_coverage"], top3_cov)
                    )
                if residual is not None:
                    pb["max_residual_share"] = (
                        residual
                        if pb["max_residual_share"] is None
                        else max(pb["max_residual_share"], residual)
                    )
                if proc_name and not pb["process_name"]:
                    pb["process_name"] = proc_name
                if level is not None:
                    pb["evidence_levels"].add(level)
                if r2 is not None:
                    pb["round2_checked_values"].add(r2)
                pb["coverage_scopes"].add(coverage_scope)
                if note_text and note_text not in pb["notes"]:
                    pb["notes"].append(note_text)

        unmapped = (case_data.get("review") or {}).get("unmapped_cutoffs") or {}
        for mid, ports in sorted(unmapped.items()):
            if ports:
                gaps.append(
                    dict(
                        case=case_key,
                        axis=mid,
                        ports=list(ports),
                        code="unmapped_cutoffs",
                        detail=f"axis {mid} has {len(ports)} unmapped cutoff port(s)",
                    )
                )

    unannotated_contributors.sort(key=lambda r: (-r["share"], r["case"], r["axis"], r["process"]))

    def _single_or_sorted(vals):
        if not vals:
            return None
        if len(vals) == 1:
            return next(iter(vals))
        return sorted(vals)

    grouped_summary = []
    for g in groups.values():
        axes_list = sorted(g["axes"].values(), key=lambda a: (-a["max_share"], a["axis"]))
        grouped_summary.append(
            dict(
                navigation_only=True,
                process=g["process"],
                process_name=g["process_name"],
                primary_driving_flow=g["primary_driving_flow"],
                primary_driving_flow_key=g["primary_driving_flow_key"],
                row_count=g["row_count"],
                case_count=len(g["cases"]),
                cases=sorted(g["cases"]),
                axis_count=len(axes_list),
                axes=axes_list,
                max_share=g["max_share"],
                min_primary_share=g["min_primary_share"],
                min_top3_coverage=g["min_top3_coverage"],
                max_residual_share=g["max_residual_share"],
                max_flow_count=g["max_flow_count"],
                multi_flow_rows=g["multi_flow_rows"],
                evidence_level=_single_or_sorted(g["evidence_levels"]),
                round2_checked=_single_or_sorted(g["round2_checked_values"]),
                coverage_scope=_single_or_sorted(g["coverage_scopes"]),
                note=g["notes"][0] if len(g["notes"]) == 1 else (g["notes"] or None),
            )
        )
    grouped_summary.sort(
        key=lambda r: (-r["max_share"], r["process"], r["primary_driving_flow_key"])
    )

    process_summary = []
    for pb in proc_buckets.values():
        axes_list = sorted(pb["axes"].values(), key=lambda a: (-a["max_share"], a["axis"]))
        process_summary.append(
            dict(
                navigation_only=True,
                process=pb["process"],
                process_name=pb["process_name"],
                row_count=pb["row_count"],
                case_count=len(pb["cases"]),
                axis_count=len(axes_list),
                axes=axes_list,
                distinct_primary_flows=len(pb["primary_flows"]),
                max_share=pb["max_share"],
                peak_case=pb["peak_case"],
                peak_axis=pb["peak_axis"],
                peak_axis_name=pb["peak_axis_name"],
                peak_share=pb["peak_share"] if pb["peak_share"] >= 0 else None,
                peak_driving_flow=pb["peak_driving_flow"],
                min_top3_coverage=pb["min_top3_coverage"],
                max_residual_share=pb["max_residual_share"],
                evidence_level=_single_or_sorted(pb["evidence_levels"]),
                round2_checked=_single_or_sorted(pb["round2_checked_values"]),
                coverage_scope=_single_or_sorted(pb["coverage_scopes"]),
                note=pb["notes"][0] if len(pb["notes"]) == 1 else (pb["notes"] or None),
            )
        )
    process_summary.sort(key=lambda r: (-r["max_share"], r["process"]))

    return dict(
        ok=not gaps,
        advisory=True,
        threshold=thr,
        summary=dict(
            total_material_rows=len(material_contributors),
            annotated_rows=annotated_rows,
            unannotated_rows=len(unannotated_contributors),
            checked_rows=checked_rows,
            unique_processes=len(process_summary),
            group_count=len(grouped_summary),
            top1_below_half_rows=top1_below_half_rows,
            top3_below_80pct_rows=top3_below_80pct_rows,
            grouping_policy=(
                "navigation_only; grouping locates shared drivers and does not transfer "
                "evidence sufficiency across indicators, flows, or cases"
            ),
        ),
        process_summary=process_summary,
        grouped_summary=grouped_summary,
        unannotated_contributors=unannotated_contributors,
        material_contributors=material_contributors,
        gaps=gaps,
    )

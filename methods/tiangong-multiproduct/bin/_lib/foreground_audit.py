#!/usr/bin/env python3
"""Read-only objective M1 batch diagnostics and release-consistency observer. Stdlib only.

Works on either a live project workspace (`--root <proj> --plan <plan.json>`)
or an exported delivery package (`--package <delivery/vN>`). Reports strictly
objective, deterministic facts without regex physics guessing, arbitrary pass/fail
thresholds, or evaluation verdicts.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

from diff_models import _load_run, _rel_delta

# EF 3.1 total climate change. Several subcategories share a CO2-equivalent unit.
CLIMATE_TOTAL = ("6209b35f-9447-40b5-b68c-a1099e3674a0", "01.00.000")
Axis = tuple[str, str, str]  # ID, version, unit

TIDAS_ROOTS = {
    "processDataSet": ("process", "processInformation"),
    "flowDataSet": ("flow", "flowInformation"),
    "sourceDataSet": ("source", "sourceInformation"),
    "contactDataSet": ("contact", "contactInformation"),
    "lifeCycleModelDataSet": ("model", "lifeCycleModelInformation"),
}

SELF_EVAL_SEGMENTS = {"self_eval", "self-eval", "evaluation", "distillation"}
OPINION_NAME_RE = re.compile(
    r"(?i)(?:^|[._-])(?:self[_-]?eval|self[_-]?check|critique|review[_-]?opinion)(?:$|[._-])"
)
EXTERNAL_REF_RE = re.compile(
    r"(?i)^(?:https?://|mailto:|doi:|10\.\d{4,9}/|(?:gb/t|gb|iso|iec|en|astm|pef|ilcd)\b)"
)
CLAIM_PATH_SUFFIX_RE = re.compile(
    r"(?i)\.(?:json|md|csv|tsv|pdf|xlsx|xls|txt|html|htm|py|xml|yaml|yml)$"
)
CACHED_BG_PARTS = {"public", "backgrounds", "bg_cache", "cache"}
TEMP_PATH_REF_RE = re.compile(r"""['"](?:/tmp/|/private/tmp/|/var/folders/)[^'"\n]{1,200}['"]""")


def _as_list(val: Any) -> list[Any]:
    if isinstance(val, list):
        return val
    return [val] if val is not None else []


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _text(node: Any) -> str:
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        t = node.get("#text")
        return t.strip() if isinstance(t, str) else ""
    if isinstance(node, list):
        parts = [_text(x) for x in node]
        return " | ".join(p for p in parts if p)
    return ""


def _float_or_none(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        x = float(val)
    except (ValueError, TypeError):
        return None
    return x if math.isfinite(x) else None


def _strip_dot_slash(raw: str) -> str:
    s = raw.strip()
    while s.startswith("./"):
        s = s[2:]
    return s.rstrip("/")


def _is_self_eval_or_opinion(rel: str) -> bool:
    p = Path(rel)
    if any(part.lower() in SELF_EVAL_SEGMENTS for part in p.parts):
        return True
    return bool(OPINION_NAME_RE.search(p.name))


def _is_path_like_ref(ref: str) -> bool:
    raw = ref.split("#", 1)[0].strip()
    if not raw or EXTERNAL_REF_RE.match(raw):
        return False
    base = _strip_dot_slash(raw)
    if not base:
        return False
    if base in ("models", "evidence", "notes"):
        return True
    if " " in base and not CLAIM_PATH_SUFFIX_RE.search(base):
        return False
    return "/" in base or bool(CLAIM_PATH_SUFFIX_RE.search(base))


def _safe_child(base: Path, rel: str) -> Path:
    if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise ValueError(f"Unsafe path outside root: {rel!r}")
    cur = base
    for part in Path(rel).parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Symlink rejected: {rel!r}")
    resolved = cur.resolve()
    try:
        resolved.relative_to(base.resolve())
    except ValueError as exc:
        raise ValueError(f"Path escapes root: {rel!r}") from exc
    return cur


def _read_json_safe(path: Path) -> Any:
    if path.is_symlink():
        raise ValueError(f"Symlink rejected: {path}")
    if not path.is_file():
        raise ValueError(f"Missing JSON file: {path}")
    try:
        return json.loads(path.read_bytes())
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"Malformed JSON in {path}: {exc}") from exc


def _tidas_meta(doc: dict[str, Any]) -> tuple[str, str, str, dict[str, Any], str] | None:
    for root_key, (kind, info_key) in TIDAS_ROOTS.items():
        body = _as_dict(doc.get(root_key))
        if not body:
            continue
        dsi = _as_dict(_as_dict(body.get(info_key)).get("dataSetInformation"))
        pub = _as_dict(_as_dict(body.get("administrativeInformation")).get("publicationAndOwnership"))
        uid = dsi.get("common:UUID")
        ver = pub.get("common:dataSetVersion")
        if isinstance(uid, str) and uid.strip() and isinstance(ver, str) and ver.strip():
            canon = json.dumps(
                body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
            return kind, uid.strip().lower(), ver.strip(), body, sha256(canon).hexdigest()
    return None


def _has_dqi(proc_body: dict[str, Any]) -> bool:
    val = _as_dict(_as_dict(proc_body.get("modellingAndValidation")).get("validation"))
    for rev in _as_list(val.get("review")):
        if not isinstance(rev, dict):
            continue
        for key, sub in (
            ("common:dataQualityIndicators", "common:dataQualityIndicator"),
            ("dataQualityIndicators", "dataQualityIndicator"),
        ):
            block = rev.get(key)
            items = _as_list(block.get(sub) if isinstance(block, dict) else block)
            if any(
                isinstance(it, dict)
                and str(it.get("@value") or it.get("value") or "").strip()
                for it in items
            ):
                return True
    return False


def _resolve_method_names_best_effort(method_ids: list[str]) -> dict[str, str]:
    try:
        from audit_core import resolve_method_names

        return resolve_method_names(method_ids)
    except Exception:
        return {}


def _load_declared_models(base: Path, rows: list[Any]) -> dict[str, Any]:
    models, errors = [], []
    for idx, row in enumerate(rows):
        rel = _strip_dot_slash(_text(_as_dict(row).get("directory")))
        if not rel:
            errors.append(dict(code="invalid_model_entry", target=f"row {idx + 1}", detail="Missing directory"))
            continue
        model_dir = _safe_child(base, rel)
        try:
            entry = _load_run(model_dir)
            axes = entry["prepared"]["numeric"]["methodAxes"]
            items = entry["lcia_items"]
            h = entry["result"]["h"]
            if (
                not axes or len(axes) != len(items) or len(h) != len(axes)
                or {axis["id"] for axis in axes} != items.keys()
                or entry["result"].get("completeLciaScores") is False
            ):
                raise ValueError("Incomplete LCIA scores")
            for axis, value in zip(axes, h):
                item = items[axis["id"]]
                if (axis["version"], axis["unit"]) != (item["version"], item["unit"]):
                    raise ValueError(f"LCIA version/unit mismatch for {axis['id']}")
                score, amount = _float_or_none(value), _float_or_none(item["amount"])
                if score is None or amount is None or not math.isclose(score, amount, rel_tol=1e-9):
                    raise ValueError(f"LCIA score mismatch for {axis['id']}")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            detail = str(exc).replace(str(base) + "/", "")
            errors.append(dict(code="invalid_declared_model", target=rel, detail=detail))
            continue
        models.append(dict(entry, meta=row))
    return {"models": models, "models_declared": len(rows), "model_errors": errors}


def _demand_basis(prep: dict[str, Any]) -> tuple[str, float] | None:
    """A single nonzero demand on the reference port, in the solver's unit."""
    num = prep["numeric"]
    unit = _text(_as_dict(num.get("reference")).get("unit"))
    ref = _as_dict(prep.get("model")).get("reference")
    views = _as_list(num.get("views"))
    y = [_float_or_none(v) for v in _as_list(num.get("y"))]
    if not unit or not ref or len(views) != len(y) or None in y:
        return None
    active = [(_as_dict(v).get("port"), val) for v, val in zip(views, y) if val]
    if len(active) != 1 or active[0][0] != ref:
        return None
    return unit, active[0][1]


def _discover_inputs(
    *,
    root: Path | None,
    plan_path: Path | None,
    package: Path | None,
) -> dict[str, Any]:
    if package is not None:
        if package.is_symlink() or not package.is_dir():
            raise ValueError(f"Invalid package directory: {package}")
        pkg = package.resolve()
        mf = _read_json_safe(_safe_child(pkg, "manifest.json"))
        if not isinstance(mf, dict) or not isinstance(mf.get("models"), list):
            raise ValueError("Expected manifest.models array")
        ev_roots = []
        ev_dir = pkg / "evidence"
        if ev_dir.is_symlink():
            raise ValueError(f"Symlink rejected: {ev_dir}")
        if ev_dir.is_dir():
            ev_roots.append(ev_dir)
        reg_path = None
        for cand_rel in ("evidence/enterprise/evidence-registry.json", "notes/evidence-registry.json"):
            cp = _safe_child(pkg, cand_rel)
            if cp.is_file():
                reg_path = cp
                break
        return {
            "mode": "package",
            "base_dir": pkg,
            "products": _as_list(mf.get("products")),
            **_load_declared_models(pkg, mf["models"]),
            "claims": _as_list(mf.get("declared_claims")),
            "tidas_roots": ev_roots,
            "registry_path": reg_path,
            "supplements": set(),
        }

    assert root is not None and plan_path is not None
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Invalid project directory: {root}")
    proj = root.resolve()
    plan = _read_json_safe(plan_path)
    if not isinstance(plan, dict) or not isinstance(plan.get("expected_models", []), list):
        raise ValueError("Expected plan object with optional expected_models array")
    tidas_roots = []
    for tname, tinfo in _as_dict(plan.get("tasks")).items():
        if isinstance(tname, str) and isinstance(tinfo, dict) and tinfo.get("role") == "active":
            tdir = _safe_child(proj, f"runs/{tname}")
            if tdir.is_dir():
                tidas_roots.append(tdir)
    reg_p = _safe_child(proj, "enterprise/evidence-registry.json")
    return {
        "mode": "workspace",
        "base_dir": proj,
        "products": _as_list(plan.get("products")),
        **_load_declared_models(proj, plan.get("expected_models", [])),
        "claims": _as_list(plan.get("declared_claims")),
        "tidas_roots": tidas_roots,
        "registry_path": reg_p if reg_p.is_file() else None,
        "supplements": {str(s) for s in _as_list(plan.get("supplements")) if isinstance(s, str)},
    }


def run_audit(
    *,
    root: Path | None = None,
    plan_path: Path | None = None,
    package: Path | None = None,
) -> dict[str, Any]:
    ctx = _discover_inputs(root=root, plan_path=plan_path, package=package)
    errors: list[dict[str, Any]] = ctx["model_errors"]
    warnings: list[dict[str, Any]] = []

    models = ctx["models"]
    root_proc_ids: set[str] = set()
    active_proc_ids: set[str] = set()
    cutoffs_counts: list[int] = []
    root_cutoff_models = 0
    axis_names: dict[Axis, str] = {}
    model_vectors: list[dict[str, Any]] = []
    zero_axes_reasons: dict[Axis, set[str]] = defaultdict(set)

    # --- 1. Inspect solved models (active processes, cutoffs, zero axes, score vectors) ---
    for entry in models:
        meta = entry["meta"]
        prep = _as_dict(entry["prepared"])
        res = _as_dict(entry["result"])
        m_obj = _as_dict(prep.get("model"))
        num = _as_dict(prep.get("numeric"))
        ref_inst_id = _as_dict(m_obj.get("reference")).get("instanceId")
        inst_by_id = {
            inst["id"]: inst
            for inst in _as_list(m_obj.get("instances"))
            if isinstance(inst, dict) and inst.get("id") is not None
        }
        if ref_inst_id in inst_by_id:
            rp = _as_dict(inst_by_id[ref_inst_id].get("process"))
            if rp.get("id") and rp.get("version"):
                root_proc_ids.add(f"{str(rp['id']).lower()}@{rp['version']}")

        views = _as_list(num.get("views"))
        xs = _as_list(res.get("x"))
        for view, xval in zip(views, xs):
            xf = _float_or_none(xval)
            if xf is not None and abs(xf) > 0:
                iid = _as_dict(_as_dict(view).get("port")).get("instanceId")
                inst = inst_by_id.get(iid)
                if inst:
                    pr = _as_dict(inst.get("process"))
                    uid = str(pr.get("id") or "").lower()
                    ver = str(pr.get("version") or "")
                    if uid and ver:
                        active_proc_ids.add(f"{uid}@{ver}")

        cuts = [c for c in _as_list(m_obj.get("cutoffs")) if isinstance(c, dict)]
        cutoffs_counts.append(len(cuts))
        if any(_as_dict(c.get("port")).get("instanceId") == ref_inst_id for c in cuts):
            root_cutoff_models += 1

        axes = _as_list(num.get("methodAxes"))
        c_mat = _as_list(num.get("c"))
        g_vec = _as_list(res.get("g"))
        h_vec = _as_list(res.get("h"))
        scores: dict[Axis, float] = {}
        for idx, ax in enumerate(axes):
            key = (ax["id"], ax["version"], ax["unit"])
            it = entry["lcia_items"][ax["id"]]
            axis_names.setdefault(key, _text(it.get("name_en") or it.get("name") or ax.get("name")))
            amt = float(h_vec[idx])
            scores[key] = amt
            if abs(amt) <= 1e-18 and idx < len(c_mat) and isinstance(c_mat[idx], list):
                row = c_mat[idx]
                has_cf = any((_float_or_none(cv) or 0.0) != 0.0 for cv in row)
                has_active = any(
                    (_float_or_none(cv) or 0.0) != 0.0 and (_float_or_none(gv) or 0.0) != 0.0
                    for cv, gv in zip(row, g_vec)
                )
                reason = "no_factor" if not has_cf else ("cancellation" if has_active else "no_active_inventory")
                zero_axes_reasons[key].add(reason)

        prod_id = str(meta.get("product") or "")
        model_vectors.append(
            {
                "case": meta.get("case") or meta.get("directory") or prod_id,
                "product": prod_id,
                "role": _text(meta.get("role")),
                "stage": _text(meta.get("stage")),
                "basis": _demand_basis(prep),
                "scenario": str(meta.get("scenario") or "baseline"),
                "scores": scores,
            }
        )

    # Catalog lookup affects display labels only, never comparison identity.
    resolved_names = _resolve_method_names_best_effort([key[0] for key in axis_names])
    for key, label in axis_names.items():
        axis_names[key] = resolved_names.get(key[0]) or label or f"{key[0]}@{key[1]}"

    # --- 2. Scan TIDAS JSON files (UUID@version identity conflicts & structured DQI/enum counts) ---
    tidas_seen: dict[tuple[str, str, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    unique_procs: dict[tuple[str, str, str], tuple[str, dict[str, Any]]] = {}

    for troot in ctx["tidas_roots"]:
        for fpath in sorted(troot.rglob("*.json")):
            if fpath.is_symlink() or not fpath.is_file():
                continue
            rel = fpath.relative_to(ctx["base_dir"]).as_posix()
            if _is_self_eval_or_opinion(rel):
                continue
            try:
                doc = json.loads(fpath.read_bytes())
            except (ValueError, UnicodeDecodeError, OSError):
                continue
            if not isinstance(doc, dict):
                continue
            meta_t = _tidas_meta(doc)
            if meta_t is None:
                continue
            kind, uid, ver, body, csha = meta_t
            tidas_seen[(kind, uid, ver)][csha].append(rel)
            if kind == "process":
                key = (uid, ver, csha)
                if key not in unique_procs:
                    unique_procs[key] = (rel, body)

    for (kind, uid, ver), variants in sorted(tidas_seen.items()):
        if len(variants) > 1:
            errors.append(
                {
                    "code": "tidas_uuid_version_conflict",
                    "target": f"{kind}:{uid}@{ver}",
                    "detail": f"{len(variants)} distinct contents for identical UUID@version: "
                    + ", ".join(paths[0] for paths in variants.values()),
                }
            )

    authored_count = 0
    authored_with_dqi = 0
    measured_secondary_conflicts: list[str] = []

    for (uid, ver, _), (rel, pbody) in sorted(unique_procs.items()):
        pid = f"{uid}@{ver}"
        rel_parts = {part.lower() for part in Path(rel).parts}
        is_cached_bg = bool(rel_parts & CACHED_BG_PARTS)
        is_root = pid in root_proc_ids
        is_active = pid in active_proc_ids
        is_authored = is_root or (
            not is_cached_bg
            and ver.startswith(("01.01.", "01.02."))
            and (is_active or not active_proc_ids)
        )
        if not is_authored:
            continue
        authored_count += 1
        if _has_dqi(pbody):
            authored_with_dqi += 1
        for ex in _as_list(_as_dict(pbody.get("exchanges")).get("exchange")):
            if not isinstance(ex, dict):
                continue
            deriv = str(ex.get("dataDerivationTypeStatus") or "").strip()
            src_type = str(ex.get("dataSourceType") or "").strip()
            if deriv == "Measured" and src_type == "Secondary":
                eid = str(ex.get("@dataSetInternalID") or "")
                measured_secondary_conflicts.append(f"{rel}#ex{eid}")

    if authored_count > 0 and authored_with_dqi == 0:
        warnings.append(
            {
                "code": "zero_dqi_coverage",
                "target": "processes",
                "detail": f"0/{authored_count} root or likely authored TIDAS processes carry structured dataQualityIndicators",
            }
        )
    if measured_secondary_conflicts:
        warnings.append(
            {
                "code": "measured_secondary_conflict",
                "target": "processes",
                "detail": f"{len(measured_secondary_conflicts)} exchange(s) have dataDerivationTypeStatus='Measured' with dataSourceType='Secondary' "
                f"(e.g. {', '.join(measured_secondary_conflicts[:5])})",
            }
        )

    reg_count = None
    if ctx["registry_path"] is not None:
        try:
            reg_doc = _read_json_safe(ctx["registry_path"])
        except ValueError:
            reg_doc = None
        if isinstance(reg_doc, dict) and isinstance(reg_doc.get("sources"), list):
            reg_count = len(reg_doc["sources"])

    # --- 2b. Pre-aggregation & reconstructability facts (non-blocking observations) ---
    external_temp_scripts: list[dict[str, Any]] = []
    pre_agg_unresolved: list[dict[str, Any]] = []
    proc_versions_by_uid: dict[str, set[str]] = defaultdict(set)
    for tkind, uid, ver in tidas_seen:
        if tkind == "process":
            proc_versions_by_uid[uid].add(ver)
    active_by_uid: dict[str, set[str]] = defaultdict(set)
    for pid in active_proc_ids:
        if "@" in pid:
            u, v = pid.split("@", 1)
            active_by_uid[u].add(v)
    same_uuid_multi_version: list[dict[str, Any]] = []
    for uid, vers in sorted(proc_versions_by_uid.items()):
        if len(vers) > 1:
            same_uuid_multi_version.append({
                "process_id": uid,
                "files_versions": sorted(vers),
                "active_in_models": sorted(active_by_uid.get(uid, set())),
            })
    for troot in ctx["tidas_roots"]:
        for pyf in sorted(troot.rglob("*.py")):
            if pyf.is_symlink() or not pyf.is_file():
                continue
            rel = pyf.relative_to(ctx["base_dir"]).as_posix()
            if _is_self_eval_or_opinion(rel):
                continue
            try:
                txt = pyf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            hits = sorted(set(TEMP_PATH_REF_RE.findall(txt)))
            if hits:
                external_temp_scripts.append({"script": rel, "refs": hits[:5]})
        for jf in sorted(troot.rglob("*provenance*.json")):
            if jf.is_symlink() or not jf.is_file():
                continue
            rel = jf.relative_to(ctx["base_dir"]).as_posix()
            if _is_self_eval_or_opinion(rel):
                continue
            try:
                jdoc = json.loads(jf.read_bytes())
            except (ValueError, UnicodeDecodeError, OSError):
                continue
            if not isinstance(jdoc, dict):
                continue
            unresolved_cnt = 0
            list_bases: set[str] = set()
            for k, v in jdoc.items():
                kl = str(k).lower()
                if any(tok in kl for tok in ("unresolved", "unlinked", "missing_provider")):
                    if isinstance(v, list):
                        unresolved_cnt += len(v)
                        list_bases.add(kl)
            for k, v in jdoc.items():
                kl = str(k).lower()
                if any(tok in kl for tok in ("unresolved", "unlinked", "missing_provider")):
                    if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                        base = kl.removesuffix("_count")
                        if base not in list_bases and kl not in list_bases:
                            unresolved_cnt += v
            if unresolved_cnt > 0:
                pre_agg_unresolved.append({"file": rel, "unresolved_count": unresolved_cnt})
    if external_temp_scripts:
        warnings.append({
            "code": "external_temp_script_dependency",
            "target": "reconstructability",
            "detail": f"{len(external_temp_scripts)} script(s) reference ephemeral /tmp or /var/folders paths "
            f"(e.g. {external_temp_scripts[0]['script']}); distinguish matrix re-solving from full raw rebuild",
        })
    if pre_agg_unresolved:
        warnings.append({
            "code": "pre_aggregation_unresolved_records",
            "target": "reconstructability",
            "detail": ", ".join(f"{x['file']} ({x['unresolved_count']} unresolved)" for x in pre_agg_unresolved[:5]),
        })
    if same_uuid_multi_version:
        warnings.append({
            "code": "same_uuid_multi_version_present",
            "target": "processes",
            "detail": f"{len(same_uuid_multi_version)} process UUID(s) have multiple versions present on disk "
            f"(e.g. {same_uuid_multi_version[0]['process_id']} versions={same_uuid_multi_version[0]['files_versions']} "
            f"active={same_uuid_multi_version[0]['active_in_models']}); verify actual version chain used in solving",
        })

    # --- 3. Objective multi-indicator portfolio observations (zero fixed thresholds) ---
    scenario_opposite_changes: list[dict[str, Any]] = []
    by_prod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for mv in model_vectors:
        by_prod[mv["product"]].append(mv)

    skipped: dict[str, list[str]] = defaultdict(list)
    compared = 0
    for prod, mlist in sorted(by_prod.items()):
        bases = [m for m in mlist if m["role"] == "baseline"]
        for alt in mlist:
            if alt["role"] not in {"alternative", "sensitivity"}:
                continue
            case = alt["case"]
            if not prod or not alt["stage"] or not alt["basis"]:
                skipped["incomplete_basis"].append(case)
                continue
            matches = [m for m in bases if m["stage"] == alt["stage"] and m["basis"] == alt["basis"]]
            if len(matches) != 1:
                reason = "ambiguous_baseline" if matches else ("incompatible_basis" if bases else "no_baseline")
                skipped[reason].append(case)
                continue
            base = matches[0]
            shared = base["scores"].keys() & alt["scores"].keys()
            climate = [k for k in shared if k[:2] == CLIMATE_TOTAL and k[2]]
            if len(climate) != 1:
                skipped["unverified_climate_total"].append(case)
                continue
            if len(shared) < 2:
                skipped["no_other_shared_axis"].append(case)
                continue
            compared += 1
            climate_id = climate[0]
            base_gwp = base["scores"][climate_id]
            alt_gwp = alt["scores"][climate_id]
            if math.isclose(base_gwp, alt_gwp, rel_tol=1e-9, abs_tol=1e-15):
                continue
            gwp_delta = alt_gwp - base_gwp
            gwp_rel = _rel_delta(base_gwp, alt_gwp)
            opposites = []
            for mid, bval in base["scores"].items():
                if mid == climate_id:
                    continue
                aval = alt["scores"].get(mid)
                if aval is None or math.isclose(bval, aval, rel_tol=1e-9, abs_tol=1e-15):
                    continue
                ad = aval - bval
                if (gwp_delta < 0 and ad > 0) or (gwp_delta > 0 and ad < 0):
                    arel = _rel_delta(bval, aval)
                    opposites.append(
                        {
                            "axis": axis_names[mid],
                            "method": f"{mid[0]}@{mid[1]}",
                            "base": bval,
                            "other": aval,
                            "delta": ad,
                            "delta_pct": round(arel * 100.0, 2) if arel is not None else None,
                        }
                    )
            if opposites:
                opposites.sort(
                    key=lambda x: -(abs(x["delta_pct"]) if x["delta_pct"] is not None else abs(x["delta"]))
                )
                gwp_pct = round(gwp_rel * 100.0, 2) if gwp_rel is not None else None
                scenario_opposite_changes.append(
                    {
                        "product": prod,
                        "baseline": base["scenario"],
                        "baseline_case": base["case"],
                        "case": case,
                        "stage": alt["stage"],
                        "reference_unit": alt["basis"][0],
                        "demand": alt["basis"][1],
                        "climate_method": "@".join(CLIMATE_TOTAL),
                        "scenario": alt["scenario"],
                        "climate_delta": gwp_delta,
                        "climate_delta_pct": gwp_pct,
                        "opposite_axes": opposites[:5],
                    }
                )
                gwp_str = f"{gwp_pct:+.2f}%" if gwp_pct is not None else f"{gwp_delta:+.4g}"
                opp_str = ", ".join(
                    f"{o['axis']} {o['delta_pct']:+.2f}%"
                    if o["delta_pct"] is not None
                    else f"{o['axis']} {o['delta']:+.4g}"
                    for o in opposites[:4]
                )
                warnings.append(
                    {
                        "code": "scenario_opposite_axis_changes",
                        "target": f"{prod}:{alt['scenario']}",
                        "detail": f"climate {gwp_str}, opposite-sign axes: {opp_str} (inspect full diff with `bin/lca-work compare runs`)",
                    }
                )

    baselines = [m for m in model_vectors if m["product"] and m["role"] == "baseline"]

    identical_pairs: list[str] = []
    linear_pairs: list[str] = []
    for i in range(len(baselines)):
        for j in range(i + 1, len(baselines)):
            a, b = baselines[i], baselines[j]
            if (
                a["product"] == b["product"] or not a["stage"] or a["stage"] != b["stage"]
                or not a["basis"] or a["basis"] != b["basis"]
                or a["scores"].keys() != b["scores"].keys()
            ):
                continue
            pairs = [(v, b["scores"][k]) for k, v in a["scores"].items() if v or b["scores"][k]]
            if len(pairs) < 2 or any(not x or not y for x, y in pairs):
                continue
            if all(math.isclose(x, y, rel_tol=1e-12) for x, y in pairs):
                identical_pairs.append(f"{a['product']} == {b['product']}")
                continue
            x, y = max(pairs, key=lambda pair: abs(pair[0]))
            ratio = y / x
            if math.isfinite(ratio) and all(math.isclose(v * ratio, w, rel_tol=1e-12) for v, w in pairs):
                linear_pairs.append(f"{b['product']} / {a['product']} = {ratio:.12g}")

    if identical_pairs:
        warnings.append(
            {
                "code": "identical_product_vectors",
                "target": "portfolio",
                "detail": f"{len(identical_pairs)} baseline pair(s) have identical non-zero scores: {', '.join(identical_pairs[:5])}",
            }
        )
    if linear_pairs:
        warnings.append(
            {
                "code": "exact_linear_scaling",
                "target": "portfolio",
                "detail": f"{len(linear_pairs)} baseline pair(s) scale linearly across all non-zero axes: {', '.join(linear_pairs[:5])}",
            }
        )

    # --- 4. Deterministic claim evidence_refs path integrity ---
    base_resolved = ctx["base_dir"].resolve()
    for claim in ctx["claims"]:
        if not isinstance(claim, dict):
            continue
        cid = str(claim.get("id") or "?")
        for raw_ref in _as_list(claim.get("evidence_refs")):
            if not isinstance(raw_ref, str) or not _is_path_like_ref(raw_ref):
                continue
            rpath = raw_ref.split("#", 1)[0].strip()
            if _is_self_eval_or_opinion(rpath):
                errors.append(
                    {
                        "code": "claim_ref_forbidden",
                        "target": cid,
                        "detail": f"evidence_refs points to isolated self_eval/opinion path: {raw_ref}",
                    }
                )
                continue
            if Path(rpath).is_absolute() or ".." in Path(rpath).parts:
                errors.append(
                    {
                        "code": "claim_ref_missing",
                        "target": cid,
                        "detail": f"unsafe or external evidence_refs path: {raw_ref}",
                    }
                )
                continue
            norm = _strip_dot_slash(rpath)
            if ctx["mode"] == "workspace":
                stripped_ev = norm.removeprefix("evidence/")
                stripped_sup = norm.removeprefix("notes/supplements/")
                if norm in ("models", "evidence", "notes", "notes/README.md") or stripped_sup in ctx["supplements"]:
                    continue
                cands = [ctx["base_dir"] / norm, ctx["base_dir"] / stripped_ev]
            else:
                cands = [
                    ctx["base_dir"] / norm,
                    ctx["base_dir"] / "evidence" / norm,
                    ctx["base_dir"] / "notes" / "supplements" / norm,
                ]
            exists_ok = False
            for c in cands:
                try:
                    c.resolve().relative_to(base_resolved)
                except ValueError:
                    continue
                if not c.is_symlink() and c.exists():
                    exists_ok = True
                    break
            if not exists_ok:
                errors.append(
                    {
                        "code": "claim_ref_missing",
                        "target": cid,
                        "detail": f"evidence_refs not found in delivery scope: {raw_ref}",
                    }
                )

    cutoffs_range = [min(cutoffs_counts), max(cutoffs_counts)] if cutoffs_counts else [0, 0]
    modeled_products = sorted({mv["product"] for mv in model_vectors if mv["product"]})
    all_product_ids = {str(p["id"]) for p in ctx["products"] if isinstance(p, dict) and p.get("id")}
    undelivered = sorted(all_product_ids.difference(modeled_products))
    zero_axes_summary = {}
    for key, reasons in sorted(zero_axes_reasons.items()):
        label = axis_names[key]
        if list(axis_names.values()).count(label) > 1:
            label = f"{label} ({key[0]}@{key[1]}, {key[2]})"
        zero_axes_summary[label] = sorted(reasons)
    facts = {
        "products_scope": "manifest.products" if ctx["mode"] == "package" else "plan.products",
        "products_total": len(all_product_ids),
        "products_modeled": len(all_product_ids.intersection(modeled_products)),
        "products_outside_scope": sorted(set(modeled_products) - all_product_ids),
        "products_undelivered": undelivered,
        "models_declared": ctx["models_declared"],
        "models_count": len(models),
        "scenario_pairs_compared": compared,
        "scenarios_skipped": dict(skipped),
        "cutoffs_range": cutoffs_range,
        "root_cutoff_models": root_cutoff_models,
        "active_process_count": len(active_proc_ids),
        "dqi_scope": "roots_and_inferred_authored_processes",
        "authored_processes": authored_count,
        "authored_with_dqi": authored_with_dqi,
        "evidence_registry_count": reg_count,
        "zero_axes": zero_axes_summary,
        "identical_product_vectors": identical_pairs,
        "exact_linear_scaling": linear_pairs,
        "scenario_opposite_axis_changes": scenario_opposite_changes,
        "reconstructability": {
            "external_temp_scripts": external_temp_scripts,
            "pre_aggregation_unresolved": pre_agg_unresolved,
            "same_uuid_multi_version": same_uuid_multi_version,
        },
    }
    return {
        "ok": len(errors) == 0,
        "mode": ctx["mode"],
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "models_declared": ctx["models_declared"],
            "models_checked": len(models),
            "processes_checked": len(unique_procs),
            "authored_processes": authored_count,
            "authored_with_dqi": authored_with_dqi,
        },
        "errors": errors,
        "warnings": warnings,
        "facts": facts,
    }


_OS_ROOT_SYMLINKS = {Path("/var"), Path("/tmp"), Path("/etc")}


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    if path.is_symlink():
        raise ValueError(f"Symlink target rejected for --facts-out: {path}")
    for anc in (path.parent, *path.parent.parents):
        if anc in _OS_ROOT_SYMLINKS:
            continue
        if anc.is_symlink():
            raise ValueError(f"Symlink parent rejected for --facts-out: {anc}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", dir=path.parent, encoding="utf-8", delete=False
        ) as tmp:
            tmp_name = tmp.name
            json.dump(payload, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
        tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    f = report["facts"]
    lines = [
        f"# M1 Objective Portfolio & Release Audit ({report['mode']})",
        "",
        f"- Models checked: {s['models_checked']}/{s['models_declared']} declared (cutoffs: {f['cutoffs_range'][0]}–{f['cutoffs_range'][1]})",
        f"- IDs with models in {f['products_scope']}: {f['products_modeled']}/{f['products_total']} (includes auxiliary IDs, not enterprise catalog coverage)",
        f"- Scenario pairs compared: {f['scenario_pairs_compared']} | Skipped: "
        + (", ".join(f"{reason}={len(cases)}" for reason, cases in f["scenarios_skipped"].items()) or "0"),
        f"- Processes checked: {s['processes_checked']} (root or likely authored: {s['authored_processes']}, with DQI: {s['authored_with_dqi']})",
        f"- Errors: {s['errors']} | Observations: {s['warnings']}",
    ]
    if report["errors"]:
        lines.extend(["", "## Errors"])
        for e in report["errors"]:
            lines.append(f"- `{e['code']}` [{e['target']}]: {e['detail']}")
    if report["warnings"]:
        lines.extend(["", "## Observations"])
        for w in report["warnings"]:
            lines.append(f"- `{w['code']}` [{w['target']}]: {w['detail']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        prog="lca-work audit",
        description="Read-only objective M1 batch diagnostics (coverage, DQI counts, TIDAS UUID@version conflicts, identical/linear product vectors, opposite-sign scenario changes, and claim evidence_refs).",
    )
    parser.add_argument("--root", type=Path, help="Project directory (e.g. projects/<firm>)")
    parser.add_argument("--plan", type=Path, help="Release plan JSON path")
    parser.add_argument("--package", type=Path, help="Exported delivery package directory (e.g. delivery/v1)")
    parser.add_argument("--facts-out", type=Path, help="Optional path to write single-source-of-truth facts JSON")
    parser.add_argument("--markdown", action="store_true", help="Render concise Markdown instead of JSON")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when hard errors are detected")
    a = parser.parse_args(argv)

    if a.package is not None:
        if a.root is not None or a.plan is not None:
            parser.error("--package is mutually exclusive with --root/--plan")
    elif a.root is None or a.plan is None:
        parser.error("Provide either --package <dir> or both --root <proj> and --plan <plan.json>")

    try:
        report = run_audit(
            root=a.root,
            plan_path=a.plan,
            package=a.package,
        )
        if a.facts_out is not None:
            _write_json_atomic(a.facts_out, report["facts"])
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))

    if a.markdown:
        sys.stdout.write(_render_markdown(report))
    else:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 1 if (a.strict and not report["ok"]) else 0


if __name__ == "__main__":
    sys.exit(main())

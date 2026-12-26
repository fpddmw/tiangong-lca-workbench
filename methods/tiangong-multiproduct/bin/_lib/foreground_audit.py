#!/usr/bin/env python3
"""Read-only M1 foreground, metadata, multi-indicator, and claim consistency audit. Stdlib only.

Works on either a live project workspace (`--root <proj> --plan <plan.json>`)
or an exported delivery package (`--package <delivery/vN>`). Reports objective
physical, metadata, portfolio, boundary, and single-source-of-truth diagnostics
without assigning evaluation scores or verdicts.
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

MASS_FP_UUID = "93a60a56-a3c8-11da-a746-0800200b9a66"
VOLUME_FP_UUID = "93a60a56-a3c8-22da-a746-0800200c9a66"
ITEM_FP_UUID = "01846770-4cfe-4a25-8ad9-919d8d378345"

TIDAS_ROOTS = {
    "processDataSet": ("process", "processInformation"),
    "flowDataSet": ("flow", "flowInformation"),
    "sourceDataSet": ("source", "sourceInformation"),
    "contactDataSet": ("contact", "contactInformation"),
    "lifeCycleModelDataSet": ("model", "lifeCycleModelInformation"),
}

WATER_RE = re.compile(
    r"(?i)(?:\btap water\b|\bprocess water\b|\bdeionized water\b|\bpure water\b|"
    r"\bcooling water\b|\bfresh\s*water\b|\bwater\b|\bwastewater\b|\bsewage\b|"
    r"\bwater vapou?r\b|自来水|工艺水|纯水|超纯水|脱盐水|软化水|冷却水|新鲜水|"
    r"工业用水|生活用水|废水|污水|水蒸气|水蒸汽|蒸发水)"
)
NON_WATER_RE = re.compile(
    r"(?i)(?:without\s+water|in\s+\d+%?\s+solution\s+state|water\s+glass|"
    r"water[- ]?based|waterborne|水性|防水|疏水|脱水剂|水玻璃)"
)
TRANSPORT_UNIT_RE = re.compile(
    r"(?i)^(?:(?:metric\s+)?t(?:on(?:ne)?)?|kg)\s*[*·x×-]\s*km$|^tkm$"
)
TRANSPORT_TEXT_RE = re.compile(
    r"(?i)(?:\btransport\b|\bfreight\b|\blorry\b|\btruck\b|\brail\b|\bship\b|\bcargo\b|货运|运输|物流)"
)
NON_MEASURED_CUE_RE = re.compile(
    r"(?i)(?:\bproxy\b|\bestimat\w*\b|\bcalculat\w*\b|\bscaled\b|\btemplate\b|"
    r"\bliterature\b|\bsecondary\b|\bepd\b|\bdefault\b|\binferred\b|"
    r"代理|估算|推算|折算|缩放|模板|文献|二次|默认|反推)"
)
WHOLE_PROC_PROXY_CUE_RE = re.compile(
    r"(?i)(?:\bproxy process\b|\btemplate copy\b|\ball exchanges?\s+(?:estimated|calculated|scaled)\b|"
    r"本地代理过程|模板复制|整过程估算)"
)
E1_INFLATION_CUE_RE = re.compile(
    r"(?i)(?:\bepd\b|\bproxy\b|\bliterature\b|\bestimat\w*\b|\bsecondary\b|"
    r"\bdatasheet aggregator\b|第三方汇总|公开代理|文献|估算|工程参数)"
)
E2_INFLATION_CUE_RE = re.compile(
    r"(?i)(?:\bepd\b|\bproxy\b|\bestimat\w*\b|\bsecondary\b|"
    r"\bdatasheet aggregator\b|第三方汇总|公开代理|估算|工程参数)"
)
UUID_VER_RE = re.compile(
    r"\b([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:@(\d{2}\.\d{2}\.\d{3}))?\b"
)
OLD_CUE_RE = re.compile(
    r"(?i)(?:old|prior|previous|retired|replaced|superseded|deprecated|former|legacy|vs\.?|->|→|"
    r"旧|原|废弃|退役|取代|替换前|历史)"
)
CUTOFF_RANGE_RE = re.compile(
    r"(?i)(?:(?:cutoff[s]?|截断)[^.\n;；]{0,36}?\b(\d{1,3})\s*[–—-]\s*(\d{1,3})\b(?!\s*%)"
    r"|\b(\d{1,3})\s*[–—-]\s*(\d{1,3})\b(?!\s*%)[^.\n;；]{0,20}?(?:cutoff[s]?|截断))"
)
KG_NUM_RE = re.compile(
    r"(?<!\bper\s)(?<!每\s)(?<!每)\b(\d+(?:\.\d+)?)\s*kg(?!\s*/\s*(?:m3|m³|l|L))\b",
    re.I,
)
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


def _norm_unit(unit: str | None) -> str:
    u = " ".join((unit or "").strip().lower().replace("³", "3").replace("²", "2").split())
    if not u:
        return ""
    head = re.split(r"[（(]", u, maxsplit=1)[0].strip()
    if head in ("item(s)", "items", "item", "pcs", "piece", "unit", "units", "p") or re.search(
        r"(?:\b(?:item\(s\)|items?|pcs|pieces?|units?)\b|套|台|件|块)", head
    ):
        if not re.search(r"\b(?:m2|m3|kwh|mwh|mj|gj|wp|kwp)\b", head):
            return "item"
    if re.search(r"\b(?:kwh|mwh|mj|gj|wh)\b", head):
        return "energy"
    if re.search(r"\b(?:wp|kwp|mwp)\b", head):
        return "power"
    if u in ("m2", "square meter", "square metre") or re.search(r"\bm2\b|square\s*met", head):
        return "m2"
    if u in ("m3", "cubic meter", "cubic metre", "nm3") or re.search(r"\b(?:m3|nm3)\b|cubic\s*met", head):
        return "m3"
    if head in ("kg", "kilogram", "kilograms") or re.search(r"\b(?:kg|kilograms?)\b", head):
        return "kg"
    if head in ("g", "gram", "grams"):
        return "g"
    if head == "mg":
        return "mg"
    if head in ("t", "ton", "tonne", "tonnes", "metric ton"):
        return "t"
    if head in ("l", "liter", "litre"):
        return "l"
    if re.search(r"\bm2\b|square\s*met", u):
        return "m2"
    if re.search(r"(?:\b(?:item\(s\)|items?|pcs|pieces?|units?)\b|套|台|件|块)", u):
        return "item"
    return u


def _to_kg(amount: float, unit: str) -> float | None:
    u = _norm_unit(unit)
    if u == "kg":
        return amount
    if u == "g":
        return amount * 1e-3
    if u == "mg":
        return amount * 1e-6
    if u == "t":
        return amount * 1000.0
    return None


def _water_to_kg(amount: float, unit: str) -> float | None:
    kg = _to_kg(amount, unit)
    if kg is not None:
        return kg
    u = _norm_unit(unit)
    if u == "m3":
        return amount * 1000.0
    if u == "l":
        return amount
    return None


def _is_water_text(text: str) -> bool:
    return bool(text and WATER_RE.search(text) and not NON_WATER_RE.search(text))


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


def _extract_flow_unit(flow_body: dict[str, Any]) -> str | None:
    fps = _as_dict(flow_body.get("flowProperties"))
    entries = _as_list(fps.get("flowProperty"))
    qref = _as_dict(_as_dict(flow_body.get("flowInformation")).get("quantitativeReference")).get(
        "referenceToReferenceFlowProperty"
    )
    chosen = None
    for item in entries:
        if not isinstance(item, dict):
            continue
        if qref is not None and str(item.get("@dataSetInternalID")) == str(qref):
            chosen = item
            break
    if chosen is None and entries and isinstance(entries[0], dict):
        chosen = entries[0]
    if not isinstance(chosen, dict):
        return None
    ref = _as_dict(chosen.get("referenceToFlowPropertyDataSet"))
    fp_id = str(ref.get("@refObjectId") or "").strip().lower()
    if fp_id == MASS_FP_UUID:
        return "kg"
    if fp_id == VOLUME_FP_UUID:
        return "m3"
    if fp_id == ITEM_FP_UUID:
        return "item"
    desc = _text(ref.get("common:shortDescription")).lower()
    if "mass" in desc:
        return "kg"
    if "volume" in desc:
        return "m3"
    if "item" in desc or "number" in desc:
        return "item"
    if "area" in desc:
        return "m2"
    if "energy" in desc or "calorific" in desc:
        return "energy"
    if "transport" in desc:
        return "t*km"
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


def _qref_ids(proc_body: dict[str, Any]) -> set[str]:
    qr = _as_dict(_as_dict(proc_body.get("processInformation")).get("quantitativeReference"))
    return {str(v) for v in _as_list(qr.get("referenceToReferenceFlow")) if v is not None}


def _is_truthy_qref_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() == "true"
    return False


def _same_axis_family(name_a: str, name_b: str) -> bool:
    def _base(name: str) -> str:
        n = " ".join(name.lower().split())
        n = re.sub(r"\s*[-–—]\s*(?:in)?organics\b.*$", "", n)
        n = re.sub(r"\s*[-–—]\s*(?:fossil|biogenic|land use.*|luluc)\b.*$", "", n)
        return n.strip()

    ba, bb = _base(name_a), _base(name_b)
    return ba == bb or ba.startswith(bb + "-") or bb.startswith(ba + "-")


def _is_climate_total(name: str, unit: str) -> bool:
    n = " ".join(name.lower().split())
    if "climate change" in n:
        return not any(sub in n for sub in ("fossil", "biogenic", "land use", "luluc"))
    return n in ("gwp100", "gwp") or (
        "co2" in unit.lower() and "fossil" not in n and "biogenic" not in n
    )


def _resolve_method_names_best_effort(method_ids: list[str]) -> dict[str, str]:
    try:
        from audit_core import resolve_method_names

        return resolve_method_names(method_ids)
    except Exception:
        return {}


def _load_model_entry(base_dir: Path, rel_dir: str, meta: dict[str, Any]) -> dict[str, Any] | None:
    model_dir = _safe_child(base_dir, rel_dir)
    if not model_dir.is_dir():
        return None
    out_dir = model_dir / "output"
    if out_dir.is_symlink():
        raise ValueError(f"Symlink rejected: {out_dir}")
    if (out_dir / "prepared.json").is_file():
        prep_p, res_p, lcia_p = out_dir / "prepared.json", out_dir / "result.json", model_dir / "calc_lcia.json"
    else:
        prep_p = model_dir / "prepared.json"
        res_p = model_dir / "result.json"
        lcia_p = model_dir / "calc_lcia.json" if (model_dir / "calc_lcia.json").is_file() else model_dir / "lcia_25.json"
    if not (prep_p.is_file() and res_p.is_file() and lcia_p.is_file()):
        return None
    prep = _as_dict(_read_json_safe(prep_p))
    res = _as_dict(_read_json_safe(res_p))
    lcia_raw = _read_json_safe(lcia_p)
    items = lcia_raw if isinstance(lcia_raw, list) else _as_list(_as_dict(lcia_raw).get("items"))
    return {"meta": meta, "prepared": prep, "result": res, "lcia_items": items}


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
        mf = _as_dict(_read_json_safe(_safe_child(pkg, "manifest.json")))
        models = []
        model_dirs: set[str] = set()
        for row in _as_list(mf.get("models")):
            if not isinstance(row, dict):
                continue
            drel = _strip_dot_slash(str(row.get("directory") or ""))
            if not drel:
                continue
            model_dirs.add(drel)
            loaded = _load_model_entry(pkg, drel, row)
            if loaded is not None:
                models.append(loaded)
        ev_roots = []
        ev_dir = pkg / "evidence"
        if ev_dir.is_symlink():
            raise ValueError(f"Symlink rejected: {ev_dir}")
        if ev_dir.is_dir():
            ev_roots.append(ev_dir)
        reg_path = None
        for cand_rel in ("evidence/enterprise/evidence-registry.json", "notes/evidence-registry.json"):
            cp = pkg / cand_rel
            if cp.is_symlink():
                raise ValueError(f"Symlink rejected: {cp}")
            if cp.is_file():
                reg_path = cp
                break
        return {
            "mode": "package",
            "base_dir": pkg,
            "boundary": str(mf.get("boundary") or ""),
            "products": _as_list(mf.get("products")),
            "models": models,
            "claims": _as_list(mf.get("declared_claims")),
            "tidas_roots": ev_roots,
            "registry_path": reg_path,
            "supplements": set(),
            "model_source_dirs": model_dirs,
        }

    assert root is not None and plan_path is not None
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Invalid project directory: {root}")
    proj = root.resolve()
    plan = _as_dict(_read_json_safe(plan_path))
    models = []
    model_source_dirs: set[str] = set()
    for row in _as_list(plan.get("expected_models")):
        if not isinstance(row, dict):
            continue
        drel = _strip_dot_slash(str(row.get("directory") or ""))
        if not drel:
            continue
        model_source_dirs.add(drel)
        loaded = _load_model_entry(proj, drel, row)
        if loaded is not None:
            models.append(loaded)
    tidas_roots = []
    for tname, tinfo in _as_dict(plan.get("tasks")).items():
        if isinstance(tname, str) and isinstance(tinfo, dict) and tinfo.get("role") == "active":
            tdir = _safe_child(proj, f"runs/{tname}")
            if tdir.is_dir():
                tidas_roots.append(tdir)
    reg_p = proj / "enterprise/evidence-registry.json"
    if reg_p.is_symlink():
        raise ValueError(f"Symlink rejected: {reg_p}")
    return {
        "mode": "workspace",
        "base_dir": proj,
        "boundary": str(plan.get("boundary") or ""),
        "products": _as_list(plan.get("products")),
        "models": models,
        "claims": _as_list(plan.get("declared_claims")),
        "tidas_roots": tidas_roots,
        "registry_path": reg_p if reg_p.is_file() else None,
        "supplements": {str(s) for s in _as_list(plan.get("supplements")) if isinstance(s, str)},
        "model_source_dirs": model_source_dirs,
    }


def run_audit(
    *,
    root: Path | None = None,
    plan_path: Path | None = None,
    package: Path | None = None,
    mass_tol: float = 0.05,
    water_tol: float = 0.10,
) -> dict[str, Any]:
    ctx = _discover_inputs(root=root, plan_path=plan_path, package=package)
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    models = ctx["models"]
    flow_units: dict[str, str] = {}
    root_proc_ids: set[str] = set()
    active_proc_ids: set[str] = set()
    active_versions_by_uuid: dict[str, set[str]] = defaultdict(set)
    active_all_uuids: set[str] = set()
    cutoffs_counts: list[int] = []
    cutoffs_by_product: dict[str, list[int]] = defaultdict(list)
    root_cutoff_models = 0
    model_transport_flags: list[tuple[str, bool, set[str]]] = []
    method_ids_seen: list[str] = []
    method_meta_local: dict[str, dict[str, str]] = {}
    product_unit_by_id = {
        str(p.get("id")): _norm_unit(str(p.get("unit") or ""))
        for p in ctx["products"]
        if isinstance(p, dict) and p.get("id")
    }

    # --- 1. Inspect solved models (units, active processes, cutoffs, transport, axes) ---
    model_vectors: list[dict[str, Any]] = []
    zero_axes_reasons: dict[str, set[str]] = defaultdict(set)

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

        prod_id = str(meta.get("product") or "")
        ref_unit = _norm_unit(str(_as_dict(num.get("reference")).get("unit") or ""))
        decl_unit = product_unit_by_id.get(prod_id, "")
        if (
            ref_unit
            and decl_unit
            and ref_unit != decl_unit
            and not (ref_unit == "kg" and decl_unit in ("energy", "power"))
            and ({ref_unit, decl_unit} & {"item", "m2", "m3"})
        ):
            warnings.append(
                {
                    "code": "reference_unit_mismatch",
                    "target": meta.get("case") or meta.get("directory") or prod_id,
                    "detail": f"model reference unit '{ref_unit}' differs from declared product unit '{decl_unit}'",
                }
            )

        has_transport = False
        model_proc_ids: set[str] = set()
        for inst in inst_by_id.values():
            p_ref = _as_dict(inst.get("process"))
            p_uid = str(p_ref.get("id") or "").lower()
            p_ver = str(p_ref.get("version") or "")
            if p_uid:
                active_all_uuids.add(p_uid)
                if p_ver:
                    model_proc_ids.add(f"{p_uid}@{p_ver}")
            for ex in _as_list(inst.get("exchanges")):
                if not isinstance(ex, dict):
                    continue
                fl = _as_dict(ex.get("flow"))
                f_uid = str(fl.get("id") or "").lower()
                f_ver = str(fl.get("version") or "")
                u = str(ex.get("unit") or "")
                if f_uid and u:
                    flow_units[f"{f_uid}@{f_ver}"] = u
                    flow_units.setdefault(f_uid, u)
                    active_all_uuids.add(f_uid)
                if TRANSPORT_UNIT_RE.match(u.strip()):
                    has_transport = True

        for inv_ax in _as_list(num.get("inventoryAxes")):
            if isinstance(inv_ax, str):
                for m_u in UUID_VER_RE.finditer(inv_ax):
                    active_all_uuids.add(m_u.group(1).lower())
            elif isinstance(inv_ax, dict):
                fid = str(inv_ax.get("id") or _as_dict(inv_ax.get("flow")).get("id") or "").lower()
                if fid:
                    active_all_uuids.add(fid)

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
                        active_versions_by_uuid[uid].add(ver)

        cuts = [c for c in _as_list(m_obj.get("cutoffs")) if isinstance(c, dict)]
        cutoffs_counts.append(len(cuts))
        if prod_id:
            cutoffs_by_product[prod_id].append(len(cuts))
        if any(_as_dict(c.get("port")).get("instanceId") == ref_inst_id for c in cuts):
            root_cutoff_models += 1
        model_transport_flags.append(
            (str(meta.get("case") or meta.get("directory") or prod_id), has_transport, model_proc_ids)
        )

        axes = _as_list(num.get("methodAxes"))
        c_mat = _as_list(num.get("c"))
        g_vec = _as_list(res.get("g"))
        h_vec = _as_list(res.get("h"))
        lcia_by_id = {
            str(it["id"]): it for it in entry["lcia_items"] if isinstance(it, dict) and it.get("id")
        }
        scores: dict[str, float] = {}
        for idx, ax in enumerate(axes):
            if not isinstance(ax, dict) or not ax.get("id"):
                continue
            mid = str(ax["id"])
            active_all_uuids.add(mid.lower())
            if mid not in method_meta_local:
                method_ids_seen.append(mid)
                it = lcia_by_id.get(mid, {})
                nm = it.get("name_en") or it.get("name") or _text(ax.get("name")) or ""
                method_meta_local[mid] = {"name": str(nm), "unit": str(ax.get("unit") or it.get("unit") or "")}
            amt = _float_or_none(lcia_by_id.get(mid, {}).get("amount"))
            if amt is None and idx < len(h_vec):
                amt = _float_or_none(h_vec[idx])
            if amt is not None:
                scores[mid] = amt
                if abs(amt) <= 1e-18 and idx < len(c_mat) and isinstance(c_mat[idx], list):
                    row = c_mat[idx]
                    has_cf = any((_float_or_none(cv) or 0.0) != 0.0 for cv in row)
                    has_active = any(
                        (_float_or_none(cv) or 0.0) != 0.0 and (_float_or_none(gv) or 0.0) != 0.0
                        for cv, gv in zip(row, g_vec)
                    )
                    reason = "no_factor" if not has_cf else ("cancellation" if has_active else "no_active_inventory")
                    zero_axes_reasons[mid].add(reason)

        model_vectors.append(
            {
                "case": meta.get("case") or meta.get("directory") or prod_id,
                "product": prod_id,
                "role": str(meta.get("role") or "baseline"),
                "scenario": str(meta.get("scenario") or "baseline"),
                "scores": scores,
            }
        )

    resolved_names = _resolve_method_names_best_effort(method_ids_seen)
    for mid, info in method_meta_local.items():
        if resolved_names.get(mid):
            info["name"] = resolved_names[mid]

    # --- 2. Scan TIDAS JSON files (conflicts, flow properties, balance, DQI, Measured) ---
    tidas_seen: dict[tuple[str, str, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    unique_procs: dict[tuple[str, str, str], tuple[str, dict[str, Any]]] = {}
    transport_proc_ids: set[str] = set()
    unused_transport_procs: list[str] = []
    known_tidas_uuids: set[str] = set()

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
            if kind in ("source", "contact", "model"):
                known_tidas_uuids.add(uid)
            tidas_seen[(kind, uid, ver)][csha].append(rel)
            if kind == "flow":
                u = _extract_flow_unit(body)
                if u:
                    flow_units[f"{uid}@{ver}"] = u
                    flow_units.setdefault(uid, u)
            elif kind == "process":
                key = (uid, ver, csha)
                if key not in unique_procs:
                    unique_procs[key] = (rel, body)
                pname = _text(
                    _as_dict(
                        _as_dict(_as_dict(body.get("processInformation")).get("dataSetInformation")).get("name")
                    ).get("baseName")
                )
                pid = f"{uid}@{ver}"
                if TRANSPORT_TEXT_RE.search(pname):
                    transport_proc_ids.add(pid)
                    if pid not in active_proc_ids and pid not in unused_transport_procs:
                        unused_transport_procs.append(pid)

    models_without_transport = sum(
        1
        for _, has_tr_unit, m_pids in model_transport_flags
        if not has_tr_unit and not (m_pids & transport_proc_ids)
    )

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
    measured_conflicts: list[str] = []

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

        qrefs = _qref_ids(pbody)
        exs = _as_list(_as_dict(pbody.get("exchanges")).get("exchange"))
        dsi = _as_dict(_as_dict(pbody.get("processInformation")).get("dataSetInformation"))
        p_comment = _text(dsi.get("common:generalComment"))
        p_name = _text(_as_dict(dsi.get("name")).get("baseName"))
        whole_proc_proxy = bool(WHOLE_PROC_PROXY_CUE_RE.search(p_comment))

        qref_units: set[str] = set()
        qref_is_water = False
        mass_in = mass_out = 0.0
        water_in = water_out = 0.0

        for ex in exs:
            if not isinstance(ex, dict):
                continue
            eid = str(ex.get("@dataSetInternalID") or "")
            direction = str(ex.get("exchangeDirection") or "").strip().lower()
            amt = _float_or_none(ex.get("resultingAmount"))
            if amt is None:
                amt = _float_or_none(ex.get("meanAmount"))
            if amt is None or amt == 0:
                continue
            # Handle negative sign convention cleanly (negative output behaves as opposite direction)
            eff_dir = direction
            eff_amt = amt
            if eff_amt < 0:
                eff_amt = abs(eff_amt)
                eff_dir = "input" if direction == "output" else "output"

            ref_fl = _as_dict(ex.get("referenceToFlowDataSet"))
            f_uid = str(ref_fl.get("@refObjectId") or "").strip().lower()
            f_ver = str(ref_fl.get("@version") or "").strip()
            f_desc = _text(ref_fl.get("common:shortDescription"))
            ex_comment = _text(ex.get("generalComment"))
            unit = flow_units.get(f"{f_uid}@{f_ver}") or flow_units.get(f_uid) or ""
            nu = _norm_unit(unit)

            is_qref = eid in qrefs or _is_truthy_qref_flag(ex.get("quantitativeReference"))
            if is_qref:
                if nu:
                    qref_units.add(nu)
                if _is_water_text(f_desc) or _is_water_text(p_name):
                    qref_is_water = True

            deriv = str(ex.get("dataDerivationTypeStatus") or "").strip()
            src_type = str(ex.get("dataSourceType") or "").strip()
            if deriv == "Measured" and (
                src_type == "Secondary"
                or bool(NON_MEASURED_CUE_RE.search(ex_comment))
                or whole_proc_proxy
            ):
                measured_conflicts.append(f"{rel}#ex{eid}")

            if nu == "m3" and ex_comment:
                for m_kg in KG_NUM_RE.finditer(ex_comment):
                    cval = _float_or_none(m_kg.group(1))
                    if cval is not None and cval > 0 and abs(cval - eff_amt) / max(cval, eff_amt) < 0.02:
                        warnings.append(
                            {
                                "code": "unit_property_mismatch",
                                "target": f"{rel}#ex{eid}",
                                "detail": f"flow uses volume unit 'm3' with amount {amt}, while comment states '{m_kg.group(0).strip()}' (potential 1000x unit mismatch)",
                            }
                        )
                        break

            is_water = _is_water_text(f_desc)
            kg_val = _to_kg(eff_amt, unit)
            if kg_val is None and is_water:
                # Include liquid water/wastewater m3 -> kg in mass accounting so kg-water-in / m3-wastewater-out balances cleanly
                kg_val = _water_to_kg(eff_amt, unit)
            if kg_val is not None:
                if eff_dir == "input":
                    mass_in += kg_val
                elif eff_dir == "output":
                    mass_out += kg_val

            if is_water:
                w_kg = _water_to_kg(eff_amt, unit)
                if w_kg is not None:
                    if eff_dir == "input":
                        water_in += w_kg
                    elif eff_dir == "output":
                        water_out += w_kg

        if qref_units and qref_units <= {"kg", "g", "mg", "t"} and mass_in > 0 and mass_out > 0:
            gap = abs(mass_in - mass_out) / max(mass_in, mass_out)
            if gap > mass_tol:
                warnings.append(
                    {
                        "code": "process_mass_imbalance",
                        "target": rel,
                        "detail": f"mass_in={mass_in:.4g} kg vs mass_out={mass_out:.4g} kg (gap={gap * 100:.1f}%)",
                    }
                )

        if not qref_is_water:
            if water_in > 0 and water_out > 0:
                wgap = abs(water_in - water_out) / max(water_in, water_out)
                if wgap > water_tol:
                    warnings.append(
                        {
                            "code": "process_water_imbalance",
                            "target": rel,
                            "detail": f"water_in={water_in:.4g} kg vs water_out={water_out:.4g} kg (gap={wgap * 100:.1f}%)",
                        }
                    )
            elif water_in >= 0.5 and water_out == 0:
                warnings.append(
                    {
                        "code": "process_water_open_output",
                        "target": rel,
                        "detail": f"water_in={water_in:.4g} kg with 0 kg water/wastewater/vapor output",
                    }
                )

    if authored_count > 0 and authored_with_dqi == 0:
        warnings.append(
            {
                "code": "zero_dqi_coverage",
                "target": "processes",
                "detail": f"0/{authored_count} authored/root TIDAS processes carry quantitative dataQualityIndicators",
            }
        )
    if measured_conflicts:
        warnings.append(
            {
                "code": "measured_label_conflict",
                "target": "processes",
                "detail": f"{len(measured_conflicts)} exchange(s) marked 'Measured' despite secondary/estimated/template cues (e.g. {', '.join(measured_conflicts[:5])})",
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
            inflated = []
            for src in reg_doc["sources"]:
                if not isinstance(src, dict):
                    continue
                lvl = str(src.get("evidence_level") or "").strip().upper()
                if lvl not in ("E1", "E2"):
                    continue
                blob_txt = " ".join(
                    str(src.get(k) or "") for k in ("id", "title", "path", "source_type", "notes", "summary")
                )
                pat = E1_INFLATION_CUE_RE if lvl == "E1" else E2_INFLATION_CUE_RE
                if pat.search(blob_txt):
                    inflated.append(f"{src.get('id') or src.get('path')}({lvl})")
            if inflated:
                warnings.append(
                    {
                        "code": "evidence_level_inflation",
                        "target": "enterprise/evidence-registry.json",
                        "detail": f"{len(inflated)} entry/entries marked E1/E2 contain EPD/aggregator/estimate cues (e.g. {', '.join(inflated[:5])})",
                    }
                )

    # --- 3. Multi-indicator diagnostics (burden shifts, collinearity, linear scaling) ---
    burden_shifts: list[dict[str, Any]] = []
    by_prod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for mv in model_vectors:
        by_prod[mv["product"]].append(mv)

    climate_ids = [
        mid for mid, info in method_meta_local.items() if _is_climate_total(info["name"], info["unit"])
    ]
    climate_id = climate_ids[0] if climate_ids else None

    for prod, mlist in sorted(by_prod.items()):
        if len(mlist) < 2 or climate_id is None:
            continue
        bases = [m for m in mlist if m["role"] == "baseline"]
        base = bases[0] if bases else mlist[0]
        base_gwp = base["scores"].get(climate_id)
        if base_gwp is None or abs(base_gwp) <= 1e-18:
            continue
        for alt in mlist:
            if alt is base:
                continue
            alt_gwp = alt["scores"].get(climate_id)
            if alt_gwp is None:
                continue
            gwp_pct = (alt_gwp - base_gwp) / abs(base_gwp) * 100.0
            if abs(gwp_pct) < 2.0:
                continue
            opposites = []
            for mid, bval in base["scores"].items():
                if mid == climate_id or abs(bval) <= 1e-18:
                    continue
                aval = alt["scores"].get(mid)
                if aval is None:
                    continue
                dpct = (aval - bval) / abs(bval) * 100.0
                if (gwp_pct < 0 and dpct >= 15.0) or (gwp_pct > 0 and dpct <= -15.0):
                    opposites.append(
                        {"axis": method_meta_local[mid]["name"] or mid, "delta_pct": round(dpct, 2)}
                    )
            if opposites:
                opposites.sort(key=lambda x: -abs(x["delta_pct"]))
                burden_shifts.append(
                    {
                        "product": prod,
                        "baseline": base["scenario"],
                        "scenario": alt["scenario"],
                        "climate_delta_pct": round(gwp_pct, 2),
                        "opposite_shifts": opposites[:5],
                    }
                )
                warnings.append(
                    {
                        "code": "scenario_burden_shifting",
                        "target": f"{prod}:{alt['scenario']}",
                        "detail": f"climate {gwp_pct:+.1f}%, opposite shifts: "
                        + ", ".join(f"{o['axis']} {o['delta_pct']:+.1f}%" for o in opposites[:4]),
                    }
                )

    baselines = []
    seen_base_prod = set()
    for mv in model_vectors:
        if mv["role"] == "baseline" and mv["product"] not in seen_base_prod:
            seen_base_prod.add(mv["product"])
            baselines.append(mv)

    collinear_axes: list[dict[str, Any]] = []
    if len(baselines) >= 4:
        all_mids = list(method_meta_local.keys())
        for i in range(len(all_mids)):
            for j in range(i + 1, len(all_mids)):
                m1, m2 = all_mids[i], all_mids[j]
                n1 = method_meta_local[m1]["name"] or m1
                n2 = method_meta_local[m2]["name"] or m2
                if _same_axis_family(n1, n2):
                    continue
                ratios = []
                for b in baselines:
                    v1, v2 = b["scores"].get(m1), b["scores"].get(m2)
                    if v1 is not None and v2 is not None and v1 > 1e-18 and v2 > 1e-18:
                        ratios.append(v1 / v2)
                if len(ratios) < max(4, int(0.8 * len(baselines))):
                    continue
                sr = sorted(ratios)
                med = sr[len(sr) // 2]
                if med <= 0:
                    continue
                inliers = [r for r in ratios if abs(r - med) / med <= 0.01]
                if len(inliers) >= max(4, int(0.8 * len(ratios))):
                    collinear_axes.append(
                        {"axis_a": n1, "axis_b": n2, "median_ratio": float(f"{med:.6g}"), "matched": f"{len(inliers)}/{len(ratios)}"}
                    )
        if collinear_axes:
            warnings.append(
                {
                    "code": "collinear_axis_artifact",
                    "target": "portfolio",
                    "detail": f"{len(collinear_axes)} unrelated axis pair(s) keep near-constant ratio across baselines (possible single-background projection): "
                    + ", ".join(f"{c['axis_a']} / {c['axis_b']} ≈ {c['median_ratio']} ({c['matched']})" for c in collinear_axes[:4]),
                }
            )

    identical_pairs: list[str] = []
    linear_pairs: list[str] = []
    for i in range(len(baselines)):
        for j in range(i + 1, len(baselines)):
            a, b = baselines[i], baselines[j]
            common = [
                (a["scores"][k], b["scores"][k])
                for k in a["scores"]
                if k in b["scores"] and abs(a["scores"][k]) > 1e-15 and abs(b["scores"][k]) > 1e-15
            ]
            if len(common) < 5:
                continue
            ratios = [vb / va for va, vb in common]
            rmean = sum(ratios) / len(ratios)
            if abs(rmean) <= 1e-15:
                continue
            spread = (max(ratios) - min(ratios)) / abs(rmean)
            if abs(rmean - 1.0) < 1e-6 and spread < 1e-6:
                identical_pairs.append(f"{a['product']} == {b['product']}")
            elif spread < 1e-3:
                linear_pairs.append(f"{b['product']} / {a['product']} = {rmean:.6f}")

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

    # --- 4. Boundary transport completeness ---
    b_low = ctx["boundary"].lower()
    if models and ("cradle-to-gate" in b_low or "a1-a3" in b_low):
        if models_without_transport == len(models):
            extra = (
                f"; unused transport process(es) present: {', '.join(unused_transport_procs[:3])}"
                if unused_transport_procs
                else ""
            )
            warnings.append(
                {
                    "code": "boundary_transport_omitted",
                    "target": "boundary",
                    "detail": f"boundary is '{ctx['boundary']}', but 0/{len(models)} models include any transport/freight exchange{extra}",
                }
            )

    # --- 5. Claim consistency against active models & packaged files ---
    cutoffs_range = [min(cutoffs_counts), max(cutoffs_counts)] if cutoffs_counts else [0, 0]
    known_delivery_uuids = active_all_uuids | known_tidas_uuids
    base_resolved = ctx["base_dir"].resolve()
    for claim in ctx["claims"]:
        if not isinstance(claim, dict):
            continue
        cid = str(claim.get("id") or "?")
        ctext = str(claim.get("claim_text") or claim.get("statement") or "")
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
            if not exists_ok and norm not in ctx["model_source_dirs"] and not any(
                norm.startswith(md + "/") for md in ctx["model_source_dirs"]
            ):
                errors.append(
                    {
                        "code": "claim_ref_missing",
                        "target": cid,
                        "detail": f"evidence_refs not found in delivery scope: {raw_ref}",
                    }
                )

        for m_uv in UUID_VER_RE.finditer(ctext):
            uid = m_uv.group(1).lower()
            ver = m_uv.group(2)
            prefix = ctext[max(0, m_uv.start() - 28) : m_uv.start()]
            if OLD_CUE_RE.search(prefix):
                continue
            if ver is not None:
                if uid in active_versions_by_uuid:
                    if ver not in active_versions_by_uuid[uid]:
                        warnings.append(
                            {
                                "code": "claim_uuid_version_drift",
                                "target": cid,
                                "detail": f"claim cites {uid}@{ver}, but active models use {sorted(active_versions_by_uuid[uid])}",
                            }
                        )
                elif known_delivery_uuids and uid not in known_delivery_uuids:
                    warnings.append(
                        {
                            "code": "claim_uuid_not_active",
                            "target": cid,
                            "detail": f"claim cites {uid}@{ver}, which does not appear in any active solved model or packaged dataset",
                        }
                    )
            elif known_delivery_uuids and uid not in known_delivery_uuids:
                warnings.append(
                    {
                        "code": "claim_uuid_not_active",
                        "target": cid,
                        "detail": f"claim cites UUID {uid}, which does not appear in any active solved model or packaged dataset",
                    }
                )

        if cutoffs_counts:
            c_prods = [str(x) for x in _as_list(claim.get("products")) if isinstance(x, str)]
            scoped_counts = [n for p in c_prods for n in cutoffs_by_product.get(p, [])]
            scoped_range = [min(scoped_counts), max(scoped_counts)] if scoped_counts else cutoffs_range
            for m_cr in CUTOFF_RANGE_RE.finditer(ctext):
                g_lo = m_cr.group(1) or m_cr.group(3)
                g_hi = m_cr.group(2) or m_cr.group(4)
                lo, hi = int(g_lo), int(g_hi)
                if lo < hi and [lo, hi] not in (cutoffs_range, scoped_range):
                    warnings.append(
                        {
                            "code": "claim_cutoff_range_mismatch",
                            "target": cid,
                            "detail": f"claim states cutoff range {lo}–{hi}, actual solved models range {cutoffs_range[0]}–{cutoffs_range[1]}",
                        }
                    )

    modeled_products = sorted({mv["product"] for mv in model_vectors if mv["product"]})
    all_product_ids = [str(p.get("id")) for p in ctx["products"] if isinstance(p, dict) and p.get("id")]
    undelivered = sorted(set(all_product_ids) - set(modeled_products))
    zero_axes_summary = {
        method_meta_local[mid]["name"] or mid: sorted(reasons)
        for mid, reasons in sorted(zero_axes_reasons.items())
    }
    facts = {
        "products_total": len(all_product_ids),
        "products_modeled": len(modeled_products),
        "products_undelivered": undelivered,
        "models_count": len(models),
        "cutoffs_range": cutoffs_range,
        "root_cutoff_models": root_cutoff_models,
        "models_without_transport": models_without_transport,
        "active_process_count": len(active_proc_ids),
        "authored_processes": authored_count,
        "authored_with_dqi": authored_with_dqi,
        "evidence_registry_count": reg_count,
        "zero_axes": zero_axes_summary,
        "burden_shifts": burden_shifts,
    }
    return {
        "ok": len(errors) == 0,
        "mode": ctx["mode"],
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "models_checked": len(models),
            "processes_checked": len(unique_procs),
            "authored_processes": authored_count,
            "authored_with_dqi": authored_with_dqi,
        },
        "errors": errors,
        "warnings": warnings,
        "facts": facts,
    }


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    if path.is_symlink():
        raise ValueError(f"Symlink target rejected for --facts-out: {path}")
    for anc in (path.parent, *path.parent.parents):
        if anc.exists():
            if anc.is_symlink():
                raise ValueError(f"Symlink parent rejected for --facts-out: {anc}")
            break
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, encoding="utf-8", delete=False
    ) as tmp:
        json.dump(payload, tmp, ensure_ascii=False, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp_name = tmp.name
    os.chmod(tmp_name, 0o600)
    os.replace(tmp_name, path)


def _render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    f = report["facts"]
    lines = [
        f"# M1 Foreground & Release Audit ({report['mode']})",
        "",
        f"- Models checked: {s['models_checked']} (products: {f['products_modeled']}/{f['products_total']}, cutoffs: {f['cutoffs_range'][0]}–{f['cutoffs_range'][1]})",
        f"- Processes checked: {s['processes_checked']} (authored/root: {s['authored_processes']}, with DQI: {s['authored_with_dqi']})",
        f"- Errors: {s['errors']} | Warnings: {s['warnings']}",
    ]
    if report["errors"]:
        lines.extend(["", "## Errors"])
        for e in report["errors"]:
            lines.append(f"- `{e['code']}` [{e['target']}]: {e['detail']}")
    if report["warnings"]:
        lines.extend(["", "## Warnings"])
        for w in report["warnings"]:
            lines.append(f"- `{w['code']}` [{w['target']}]: {w['detail']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        prog="lca-work audit",
        description="Read-only foreground physical, metadata, multi-indicator, and claim consistency audit.",
    )
    parser.add_argument("--root", type=Path, help="Project directory (e.g. projects/<firm>)")
    parser.add_argument("--plan", type=Path, help="Release plan JSON path")
    parser.add_argument("--package", type=Path, help="Exported delivery package directory (e.g. delivery/v1)")
    parser.add_argument("--facts-out", type=Path, help="Optional path to write single-source-of-truth facts JSON")
    parser.add_argument("--mass-tol", type=float, default=0.05, help="Mass imbalance threshold (default 0.05)")
    parser.add_argument("--water-tol", type=float, default=0.10, help="Water imbalance threshold (default 0.10)")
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
            mass_tol=a.mass_tol,
            water_tol=a.water_tol,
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

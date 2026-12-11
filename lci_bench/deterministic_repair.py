"""Case-agnostic DeterministicRule-Repair maintenance baseline (`8.2`).

Applies purely schema- and DB-metadata-driven deterministic rules (zero episode IDs,
zero UUID whitelists, zero LLM calls) to staged maintenance candidates and commits
only those candidates that pass `check_state_closure` into `workspace/db`.
"""

from __future__ import annotations

import copy
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import shutil
import sqlite3
from typing import Any

from tools.dataset_checks.projection import array, at
from tools.dataset_checks.references import REFERENCE_TYPES, UUID, VERSION

from .cli_commit import commit_staged_changeset
from .schemas import KIND_TO_CATEGORY, atomic_write_json, entity_key_str
from .state_gate import _open_sqlite_readonly, check_state_closure
from .store import extract_dataset_summary

_ROOT_FIELD_BY_KIND: dict[str, str] = {
    "process": "processDataSet",
    "flow": "flowDataSet",
    "lifecyclemodel": "lifeCycleModelDataSet",
    "source": "sourceDataSet",
    "contact": "contactDataSet",
    "flowproperty": "flowPropertyDataSet",
    "unitgroup": "unitGroupDataSet",
    "lciamethod": "LCIAMethodDataSet",
}


def _bump_patch_version(existing_versions: set[str], current_ver: str) -> str:
    m = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{3})", current_ver.strip())
    major, minor, patch = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (1, 1, 0)
    for step in range(1, 1000):
        cand = f"{major:02d}.{minor:02d}.{(patch + step) % 1000:03d}"
        if cand not in existing_versions:
            return cand
    raise ValueError(f"Could not allocate unused patch version from {current_ver!r}")


def _load_db_index(db_dir: Path) -> tuple[set[str], dict[tuple[str, str], list[str]], dict[str, dict[str, Any]]]:
    db_path = db_dir / "lci_store.sqlite"
    if not db_path.is_file():
        from .store import TidasStore

        loaded = TidasStore(db_dir).load_all()
        by_ku: dict[tuple[str, str], list[str]] = {}
        for rec in loaded.values():
            by_ku.setdefault((rec["kind"], rec["uuid"]), []).append(rec["version"])
        for k in by_ku:
            by_ku[k].sort()
        return set(loaded.keys()), by_ku, loaded

    conn = _open_sqlite_readonly(db_path)
    try:
        all_keys: set[str] = set()
        by_ku = {}
        for r in conn.execute("SELECT key, kind, uuid, version FROM entities").fetchall():
            k = str(r["key"])
            all_keys.add(k)
            by_ku.setdefault((str(r["kind"]), str(r["uuid"])), []).append(str(r["version"]))
        for ku in by_ku:
            by_ku[ku].sort()
        return all_keys, by_ku, {}
    finally:
        conn.close()


def _fetch_entity(db_dir: Path, cache: dict[str, dict[str, Any]], key: str) -> dict[str, Any] | None:
    if key in cache:
        return cache[key]
    db_path = db_dir / "lci_store.sqlite"
    if not db_path.is_file():
        return None
    conn = _open_sqlite_readonly(db_path)
    try:
        row = conn.execute("SELECT payload_json FROM payloads WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        rec = extract_dataset_summary(json.loads(row["payload_json"]))
        cache[key] = rec
        return rec
    finally:
        conn.close()


def _repoint_broken_refs(
    obj: Any,
    *,
    all_keys: set[str],
    versions_by_ku: dict[tuple[str, str], list[str]],
    actions: list[dict[str, Any]],
    pointer: str = "$",
) -> Any:
    if isinstance(obj, dict):
        if (
            isinstance(obj.get("@type"), str)
            and isinstance(obj.get("@refObjectId"), str)
            and UUID.fullmatch(obj["@refObjectId"].strip())
        ):
            rk = REFERENCE_TYPES.get(obj["@type"].casefold())
            ruuid = obj["@refObjectId"].strip().lower()
            rver = str(obj.get("@version") or "").strip()
            if rk and pointer != "$/common:referenceToPrecedingDataSetVersion":
                tkey = entity_key_str(rk, ruuid, rver) if VERSION.fullmatch(rver) else ""
                avail = versions_by_ku.get((rk, ruuid)) or []
                if (not tkey or tkey not in all_keys) and avail:
                    new_ver = avail[-1]
                    obj = copy.deepcopy(obj)
                    obj["@version"] = new_ver
                    if isinstance(obj.get("@uri"), str) and "version=" in obj["@uri"]:
                        obj["@uri"] = re.sub(r"version=\d{2}\.\d{2}\.\d{3}", f"version={new_ver}", obj["@uri"])
                    actions.append(
                        {
                            "rule": "repoint_missing_ref_version_to_latest",
                            "pointer": pointer,
                            "ref_kind": rk,
                            "ref_uuid": ruuid,
                            "from_version": rver or None,
                            "to_version": new_ver,
                        }
                    )
                    return obj
        out: dict[str, Any] = {}
        for k, v in obj.items():
            out[k] = _repoint_broken_refs(
                v,
                all_keys=all_keys,
                versions_by_ku=versions_by_ku,
                actions=actions,
                pointer=f"{pointer}/{k}",
            )
        return out
    if isinstance(obj, list):
        return [
            _repoint_broken_refs(
                item,
                all_keys=all_keys,
                versions_by_ku=versions_by_ku,
                actions=actions,
                pointer=f"{pointer}[{idx}]",
            )
            for idx, item in enumerate(obj)
        ]
    return obj


def _prune_dangling_preceding(obj: Any, all_keys: set[str], actions: list[dict[str, Any]]) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k == "common:referenceToPrecedingDataSetVersion":
                items = v if isinstance(v, list) else [v]
                kept = []
                for item in items:
                    if isinstance(item, dict):
                        rk = REFERENCE_TYPES.get(str(item.get("@type") or "").casefold())
                        rid = str(item.get("@refObjectId") or "").strip().lower()
                        rver = str(item.get("@version") or "").strip()
                        if rk and UUID.fullmatch(rid) and VERSION.fullmatch(rver):
                            if entity_key_str(rk, rid, rver) in all_keys:
                                kept.append(item)
                            else:
                                actions.append(
                                    {
                                        "rule": "prune_dangling_preceding_ref",
                                        "target_key": entity_key_str(rk, rid, rver),
                                    }
                                )
                if kept:
                    out[k] = kept if isinstance(v, list) else kept[0]
                continue
            out[k] = _prune_dangling_preceding(v, all_keys, actions)
        return out
    if isinstance(obj, list):
        return [_prune_dangling_preceding(x, all_keys, actions) for x in obj]
    return obj


def _resolve_unit_group_scale(
    unit_token: str,
    flow_key: str,
    *,
    db_dir: Path,
    entity_cache: dict[str, dict[str, Any]],
) -> tuple[str, Decimal] | None:
    """Resolve exact intra-UnitGroup scaling factor (token -> reference unit) from DB metadata."""
    flow_rec = _fetch_entity(db_dir, entity_cache, flow_key)
    if flow_rec is None:
        return None
    fbody = flow_rec["payload"].get("flowDataSet") or {}
    fp_ref = at(fbody, "flowInformation", "quantitativeReference", "referenceToReferenceFlowProperty")
    fp_list = array(at(fbody, "flowProperties", "flowProperty"))
    chosen_fp_ref = None
    for fp in fp_list:
        if not isinstance(fp, dict):
            continue
        if fp_ref is None or str(fp.get("@dataSetInternalID")) == str(fp_ref):
            chosen_fp_ref = fp.get("referenceToFlowPropertyDataSet")
            break
    if not isinstance(chosen_fp_ref, dict):
        return None
    fp_uuid = str(chosen_fp_ref.get("@refObjectId") or "").strip().lower()
    fp_ver = str(chosen_fp_ref.get("@version") or "").strip()
    if not (fp_uuid and fp_ver):
        return None
    fp_rec = _fetch_entity(db_dir, entity_cache, entity_key_str("flowproperty", fp_uuid, fp_ver))
    if fp_rec is None:
        return None
    fp_ds = fp_rec["payload"].get("flowPropertyDataSet") or {}
    ug_ref = at(
        fp_ds,
        "flowPropertiesInformation",
        "quantitativeReference",
        "referenceToReferenceUnitGroup",
    ) or at(
        fp_ds,
        "flowPropertyInformation",
        "quantitativeReference",
        "referenceToReferenceUnitGroup",
    )
    if not isinstance(ug_ref, dict):
        return None
    ug_uuid = str(ug_ref.get("@refObjectId") or "").strip().lower()
    ug_ver = str(ug_ref.get("@version") or "").strip()
    if not (ug_uuid and ug_ver):
        return None
    ug_rec = _fetch_entity(db_dir, entity_cache, entity_key_str("unitgroup", ug_uuid, ug_ver))
    if ug_rec is None:
        return None
    ug_body = ug_rec["payload"].get("unitGroupDataSet") or {}
    ref_uid = str(at(ug_body, "unitGroupInformation", "quantitativeReference", "referenceToReferenceUnit") or "")
    ref_name = ""
    ref_mean: Decimal | None = None
    src_mean: Decimal | None = None
    tok_low = unit_token.strip().casefold()
    for u in array(at(ug_body, "units", "unit")):
        if not isinstance(u, dict):
            continue
        uid = str(u.get("@dataSetInternalID") or "")
        uname = str(u.get("name") or "").strip()
        try:
            umean = Decimal(str(u.get("meanValue")).strip())
        except (InvalidOperation, ValueError, TypeError):
            continue
        if not umean.is_finite() or umean <= 0:
            continue
        if uid == ref_uid:
            ref_name = uname
            ref_mean = umean
        if uname.casefold() == tok_low:
            src_mean = umean
    if ref_mean is None or src_mean is None or not ref_name or tok_low == ref_name.casefold():
        return None
    return ref_name, (src_mean / ref_mean)


def _apply_deterministic_rules_to_payload(
    payload: dict[str, Any],
    *,
    db_dir: Path,
    all_keys: set[str],
    versions_by_ku: dict[tuple[str, str], list[str]],
    entity_cache: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    actions: list[dict[str, Any]] = []
    doc = copy.deepcopy(payload)
    doc = _prune_dangling_preceding(doc, all_keys, actions)
    doc = _repoint_broken_refs(doc, all_keys=all_keys, versions_by_ku=versions_by_ku, actions=actions)

    summary = extract_dataset_summary(doc)
    kind = summary["kind"]
    ident = summary["uuid"]
    ver = summary["version"]
    root_field = _ROOT_FIELD_BY_KIND.get(kind)

    # Rule: immutable committed version bump if exact key already exists in db/
    if summary["key"] in all_keys and root_field and isinstance(doc.get(root_field), dict):
        used_versions = set(versions_by_ku.get((kind, ident)) or [])
        new_ver = _bump_patch_version(used_versions, ver)
        body = doc[root_field]
        pub = at(body, "administrativeInformation", "publicationAndOwnership")
        if isinstance(pub, dict):
            pub["common:dataSetVersion"] = new_ver
            pub["common:referenceToPrecedingDataSetVersion"] = {
                "@type": f"{kind} data set",
                "@refObjectId": ident,
                "@version": ver,
            }
            if isinstance(pub.get("common:permanentDataSetURI"), str) and "version=" in pub["common:permanentDataSetURI"]:
                pub["common:permanentDataSetURI"] = re.sub(
                    r"version=\d{2}\.\d{2}\.\d{3}", f"version={new_ver}", pub["common:permanentDataSetURI"]
                )
            actions.append(
                {
                    "rule": "bump_immutable_version",
                    "from_version": ver,
                    "to_version": new_ver,
                    "preceding_version": ver,
                }
            )

    if kind == "process" and isinstance(doc.get("processDataSet"), dict):
        pbody = doc["processDataSet"]
        exchanges = [ex for ex in array(at(pbody, "exchanges", "exchange")) if isinstance(ex, dict)]

        # Rule: rescale intra-UnitGroup exchange amounts when explicit `unit` differs from reference unit
        for ex in exchanges:
            unit_tok = str(ex.get("unit") or ex.get("@unit") or "").strip()
            ref = ex.get("referenceToFlowDataSet")
            if not (unit_tok and isinstance(ref, dict)):
                continue
            fuuid = str(ref.get("@refObjectId") or "").strip().lower()
            fver = str(ref.get("@version") or "").strip()
            if not (fuuid and fver):
                continue
            resolved = _resolve_unit_group_scale(
                unit_tok,
                entity_key_str("flow", fuuid, fver),
                db_dir=db_dir,
                entity_cache=entity_cache,
            )
            if resolved is None:
                continue
            ref_unit_name, scale_factor = resolved
            for amt_key in ("meanAmount", "resultingAmount"):
                if ex.get(amt_key) is not None:
                    try:
                        val = Decimal(str(ex[amt_key]).strip())
                        ex[amt_key] = str((val * scale_factor).normalize())
                    except (InvalidOperation, ValueError):
                        pass
            if "unit" in ex:
                ex["unit"] = ref_unit_name
            if "@unit" in ex:
                ex["@unit"] = ref_unit_name
            actions.append(
                {
                    "rule": "rescale_intra_unitgroup_amount",
                    "exchange_id": str(ex.get("@dataSetInternalID") or ""),
                    "from_unit": unit_tok,
                    "to_unit": ref_unit_name,
                    "scale_factor": str(scale_factor),
                }
            )

        # Rule: bind missing or invalid quantitativeReference when unique Output Product flow exists
        pinfo = pbody.get("processInformation")
        qref = pinfo.get("quantitativeReference") if isinstance(pinfo, dict) else None
        if isinstance(pinfo, dict):
            existing_ids = {
                str(ex.get("@dataSetInternalID") or "")
                for ex in exchanges
            }
            cur_ref_ids = [
                str(x)
                for x in array(qref.get("referenceToReferenceFlow") if isinstance(qref, dict) else None)
                if x is not None and str(x) in existing_ids
            ]
            if not cur_ref_ids:
                prod_out_ids: list[str] = []
                for ex in exchanges:
                    if str(ex.get("exchangeDirection") or "").strip().casefold() != "output":
                        continue
                    ref = ex.get("referenceToFlowDataSet")
                    if not isinstance(ref, dict):
                        continue
                    fuuid = str(ref.get("@refObjectId") or "").strip().lower()
                    fver = str(ref.get("@version") or "").strip()
                    frec = _fetch_entity(db_dir, entity_cache, entity_key_str("flow", fuuid, fver)) if (fuuid and fver) else None
                    ftype = str(
                        at((frec or {}).get("payload", {}).get("flowDataSet") or {}, "modellingAndValidation", "LCIMethod", "typeOfDataSet")
                        or ""
                    ).strip().casefold()
                    if ftype == "product flow":
                        prod_out_ids.append(str(ex.get("@dataSetInternalID") or ""))
                if len(prod_out_ids) == 1 and prod_out_ids[0]:
                    if not isinstance(qref, dict):
                        qref = {"@type": "Reference flow(s)"}
                        pinfo["quantitativeReference"] = qref
                    qref["referenceToReferenceFlow"] = prod_out_ids[0]
                    actions.append(
                        {
                            "rule": "bind_unique_output_product_qref",
                            "referenceToReferenceFlow": prod_out_ids[0],
                        }
                    )

    return doc, actions


def run_deterministic_rule_repair(workspace_dir: Path) -> dict[str, Any]:
    """Run case-agnostic deterministic rule repair + per-candidate gate check + transactional commit."""
    ws = Path(workspace_dir).resolve()
    db_dir = ws / "db"
    staging_dir = ws / "staging"
    corpus_dir = ws / "corpus"
    pre_dir = ws / "pre_revision_candidates"

    all_keys, versions_by_ku, entity_cache = _load_db_index(db_dir)

    candidates: list[Path] = []
    if pre_dir.is_dir():
        candidates.extend(
            p for p in sorted(pre_dir.glob("*.json"))
            if p.name != "review_audit_records.json" and p.is_file()
        )

    per_candidate_reports: list[dict[str, Any]] = []
    repaired_files: list[Path] = []
    rejected_dir = ws / "staging_rejected"

    for cand in candidates:
        raw_doc = json.loads(cand.read_text(encoding="utf-8"))
        try:
            orig_summary = extract_dataset_summary(raw_doc)
        except ValueError:
            continue

        repaired_doc, actions = _apply_deterministic_rules_to_payload(
            raw_doc,
            db_dir=db_dir,
            all_keys=all_keys,
            versions_by_ku=versions_by_ku,
            entity_cache=entity_cache,
        )
        rep_summary = extract_dataset_summary(repaired_doc)
        cat = KIND_TO_CATEGORY[rep_summary["kind"]]
        staged_path = staging_dir / cat / f"{rep_summary['uuid']}_{rep_summary['version']}.json"
        atomic_write_json(staged_path, repaired_doc)

        # Validate this candidate in isolation before committing valid subset
        iso_tmp = ws / ".det_iso_check"
        if iso_tmp.exists():
            shutil.rmtree(iso_tmp)
        iso_cat = iso_tmp / cat
        iso_cat.mkdir(parents=True, exist_ok=True)
        atomic_write_json(iso_cat / staged_path.name, repaired_doc)
        iso_closure = check_state_closure(db_dir, iso_tmp, corpus_dir, require_manifest=False)
        shutil.rmtree(iso_tmp, ignore_errors=True)

        cand_passed = bool(iso_closure.get("ok"))
        if cand_passed:
            repaired_files.append(staged_path)
            all_keys.add(rep_summary["key"])
            versions_by_ku.setdefault((rep_summary["kind"], rep_summary["uuid"]), []).append(rep_summary["version"])
            versions_by_ku[(rep_summary["kind"], rep_summary["uuid"])].sort()
        else:
            rejected_cat = rejected_dir / cat
            rejected_cat.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staged_path), str(rejected_cat / staged_path.name))

        per_candidate_reports.append(
            {
                "source_file": cand.name,
                "original_key": orig_summary["key"],
                "repaired_key": rep_summary["key"],
                "rules_applied": actions,
                "closure_ok": cand_passed,
                "remaining_issues": list(iso_closure.get("issues", [])),
            }
        )

    commit_result: dict[str, Any] = {"committed": False, "committed_keys": []}
    remaining_closure = check_state_closure(db_dir, staging_dir, corpus_dir, require_manifest=False)
    if repaired_files and remaining_closure.get("ok"):
        commit_result = commit_staged_changeset(
            ws,
            enable_state_gate=True,
            enable_review_gate=False,
            require_manifest=False,
        )

    unresolved_issues: list[dict[str, Any]] = []
    for rep in per_candidate_reports:
        if not rep["closure_ok"]:
            unresolved_issues.extend(rep["remaining_issues"])

    diagnostics = {
        "schema": "lci-bench.deterministic-rule-repair-diagnostics.v2",
        "candidates_inspected": len(per_candidate_reports),
        "repaired_and_committed_keys": list(commit_result.get("committed_keys") or []),
        "committed": bool(commit_result.get("committed")),
        "candidate_reports": per_candidate_reports,
        "unresolved_issues": unresolved_issues,
        "ok": bool(repaired_files) and len(unresolved_issues) == 0 and bool(commit_result.get("committed")),
        "issues": unresolved_issues,
    }
    atomic_write_json(ws / "deterministic_diagnostics.json", diagnostics)
    return diagnostics


__all__ = ["run_deterministic_rule_repair"]

#!/usr/bin/env python3
"""Offline matrix-closure gate for TianGong LCA process packages.

Verifies that all technosphere exchanges inside a run/package resolve cleanly
to either the locked Flow catalog (`01_final_locked_flow_catalog_v2.csv`) or a
self-closed QRef supplier/treatment Process inside the same package
(`NET_NEW_GAP == 0`), with zero banned generic waste sinks, zero poisoned
providers, and zero unauthorized mutations to EF 3.1 protected UUID families.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from dataset_checks.projection import array, at, reference_status, unit_chain
from dataset_checks.references import SHA256, UUID, VERSION, reference_body, reference_rows

SCHEMA = "tiangong-lca-workbench.package-closure-check.v1"
ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CATALOG_REL = "workspace/references/flow-lock-v2/01_final_locked_flow_catalog_v2.csv"
DEFAULT_NEW_FLOWS_REL = "workspace/references/flow-lock-v2/06_new_flows_to_create_in_dw.csv"
DEFAULT_POISONED_REL = "workspace/references/flow-lock-v2/05_console_t3_unit_convert_and_poisoned_cleanup.csv"
DEFAULT_EF31_REL = "workspace/references/ef31-protection/effective-protected-uuid-families.csv"
DEFAULT_MANIFEST_REL = "workspace/references/package-closure-manifest.json"
MANIFEST_SCHEMA = "tiangong-lca-workbench.closure-references.v1"

# Generically pooled waste sinks prohibited by R1/R7.
BANNED_GENERIC_WASTE_UUIDS = frozenset(
    {
        "31fba8ef-0000-0000-0000-000000000000",
        "4e05fec1-0000-0000-0000-000000000000",
    }
)
BANNED_GENERIC_WASTE_PREFIXES = ("31fba8ef-", "4e05fec1-")
IGNORED_JSON_NAMES = frozenset({"demand.json", "skeleton.json", "OUTCOME.json", "package-closure-report.json"})


def _extract_uuid(ref: str) -> str:
    m = UUID.search(ref or "")
    return m.group(0).lower() if m else ""


def _flow_key(uuid_val: str | None, version_val: str | None) -> str:
    u = (uuid_val or "").strip()
    v = (version_val or "").strip()
    if not u:
        return ""
    if "@" in u:
        return u
    return f"{u}@{v}" if v else u


def _text_from_lang(val: Any) -> str:
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, list):
        for entry in val:
            if isinstance(entry, dict) and entry.get("#text"):
                return str(entry["#text"]).strip()
    if isinstance(val, dict) and val.get("#text"):
        return str(val["#text"]).strip()
    return ""


def _parse_reference_catalog(catalog_path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_key: dict[str, dict[str, Any]] = {}
    by_cid: dict[str, dict[str, Any]] = {}
    with catalog_path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            fk = (row.get("final_flow_key") or "").strip()
            cid = (row.get("canonical_flow_id") or "").strip()
            if cid:
                by_cid[cid] = row
            if fk and not fk.startswith("TO_CREATE_IN_DW"):
                uuid, _, version = fk.partition("@")
                if not UUID.fullmatch(uuid) or not VERSION.fullmatch(version):
                    raise ValueError(f"Locked Flow catalog contains an invalid exact key: {fk!r}")
                key = f"{uuid.lower()}@{version}"
                if key in by_key and by_key[key] != row:
                    raise ValueError(f"Locked Flow catalog contains conflicting rows for {key}")
                by_key[key] = row
    return by_key, by_cid


def _parse_new_flows(path: Path | None) -> tuple[set[str], set[str]]:
    cids: set[str] = set()
    names: set[str] = set()
    if not path or not path.is_file():
        return cids, names
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("canonical_flow_id"):
                cids.add(row["canonical_flow_id"].strip())
            if row.get("name_zh_clean"):
                names.add(row["name_zh_clean"].strip().casefold())
            if row.get("name_en_clean"):
                names.add(row["name_en_clean"].strip().casefold())
    return cids, names


def _parse_poisoned(path: Path | None) -> tuple[set[str], set[str]]:
    poisoned_flows: set[str] = set()
    poisoned_entities: set[str] = set()
    if not path or not path.is_file():
        return poisoned_flows, poisoned_entities
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("part") == "B_T3_POISONED_PROVIDER_DETACH" or row.get("action") == "T3_POISONED_PROVIDER_DETACH":
                fk = (row.get("from_key") or "").strip()
                ek = (row.get("entity_key") or "").strip()
                if fk:
                    poisoned_flows.add(fk)
                if ek:
                    poisoned_entities.add(ek)
    return poisoned_flows, poisoned_entities


def _parse_ef31(path: Path | None) -> set[tuple[str, str]]:
    protected: set[tuple[str, str]] = set()
    if not path or not path.is_file():
        return protected
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            dt = (row.get("dataset_type") or "").strip().lower()
            uid = (row.get("uuid") or "").strip().lower()
            if dt and uid:
                protected.add((dt, uid))
    return protected


def _native_identity(doc, kind):
    identity, _ = reference_body(doc)
    if isinstance(identity, tuple) and identity[0] == kind:
        return identity[1:]
    return "", ""


def _exact_handle(ref, kind):
    state = reference_status(ref if isinstance(ref, dict) else {}, {})
    requested = state.get("requested", "")
    return requested.split("/", 1)[1].replace("/", "@") if requested.startswith(kind + "/") else ""


def _extract_tidas_process(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    body = doc["processDataSet"]
    ident, version = _native_identity(doc, "process")
    ref_ids = {str(value) for value in array(at(body, "processInformation", "quantitativeReference",
                                                "referenceToReferenceFlow"))}
    exchanges = []
    for index, exchange in enumerate(array(at(body, "exchanges", "exchange"))):
        exchange_id = str(at(exchange, "@dataSetInternalID"))
        reference = at(exchange, "referenceToFlowDataSet")
        exchanges.append({
            "id": exchange_id,
            "path": f"/processDataSet/exchanges/exchange/{index}",
            "is_qref": exchange_id in ref_ids,
            "reference": reference,
            "flow_key": _exact_handle(reference, "flow"),
            "flow_name": _text_from_lang(at(reference, "common:shortDescription")),
            "direction": at(exchange, "exchangeDirection") or "",
            "flow_type": "",
            "unit": str(at(exchange, "unit") or at(exchange, "unitName") or "").strip(),
        })
    metadata = at(body, "processInformation", "dataSetInformation")
    return {
        "kind": "process", "path": rel, "native": True, "key": _flow_key(ident, version), "uuid": ident,
        "tds": at(body, "modellingAndValidation", "LCIMethodAndAllocation", "typeOfDataSet") or "",
        "model_id": doc.get("model_id") or at(metadata, "model_id"),
        "model_version": doc.get("model_version") or at(metadata, "model_version"),
        "qref_ids": sorted(ref_ids), "exchanges": exchanges,
    }


def _extract_tidas_flow(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    body = doc["flowDataSet"]
    ident, version = _native_identity(doc, "flow")
    info = at(body, "flowInformation", "dataSetInformation")
    return {
        "kind": "flow", "path": rel, "native": True, "key": _flow_key(ident, version), "uuid": ident,
        "flow_type": at(body, "modellingAndValidation", "LCIMethod", "typeOfDataSet"),
        "name": _text_from_lang(at(info, "name", "baseName")),
        "canonical_flow_id": doc.get("canonical_flow_id") or at(info, "canonical_flow_id"),
        "unit": "",
    }


def _extract_tidas_model(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    body = doc["lifeCycleModelDataSet"]
    ident, version = _native_identity(doc, "lifecyclemodel")
    info = at(body, "lifeCycleModelInformation")
    refs = [_exact_handle(at(node, "referenceToProcess"), "process")
            for node in array(at(info, "technology", "processes", "processInstance"))]
    result = at(info, "dataSetInformation", "referenceToResultingProcess")
    return {
        "kind": "model", "path": rel, "native": True, "key": _flow_key(ident, version), "uuid": ident,
        "version": version, "process_refs": refs, "result_ref": _exact_handle(result, "process"),
        "result_declared": result is not None,
    }


def _extract_simplified(doc: dict[str, Any], rel: str) -> dict[str, Any] | None:
    dt = str(doc.get("dataset_type") or "").strip().lower()
    if dt not in ("process", "flow", "model"):
        return None
    uid = str(doc.get("uuid") or "").strip()
    ver = str(doc.get("version") or "01.00.000").strip()
    key = _flow_key(doc.get("key") or uid, ver if not doc.get("key") else "")
    if dt == "process":
        exchanges = []
        for idx, ex in enumerate(doc.get("exchanges") or []):
            fk = str(ex.get("flow_key") or "").strip()
            exchanges.append(
                {
                    "id": str(ex.get("id") or idx),
                    "is_qref": bool(ex.get("is_qref")),
                    "flow_key": fk,
                    "flow_name": str(ex.get("flow_name") or "").strip(),
                    "direction": str(ex.get("direction") or "").strip(),
                    "flow_type": str(ex.get("flow_type") or "Product flow").strip(),
                    "unit": str(ex.get("unit") or "").strip(),
                }
            )
        return {
            "kind": "process",
            "path": rel,
            "key": key,
            "uuid": (_extract_uuid(key) or uid).lower(),
            "tds": str(doc.get("type_of_dataset") or "Unit process, single operation"),
            "model_id": doc.get("model_id"),
            "model_version": doc.get("model_version"),
            "exchanges": exchanges,
        }
    if dt == "flow":
        return {
            "kind": "flow",
            "path": rel,
            "key": key,
            "uuid": (_extract_uuid(key) or uid).lower(),
            "flow_type": str(doc.get("flow_type") or "Product flow"),
            "name": str(doc.get("name") or "").strip(),
            "canonical_flow_id": doc.get("canonical_flow_id"),
            "unit": str(doc.get("unit") or "").strip(),
        }
    return {
        "kind": "model",
        "path": rel,
        "key": key,
        "uuid": (_extract_uuid(key) or uid).lower(),
        "version": ver,
        "process_refs": [str(r).strip() for r in (doc.get("process_refs") or []) if str(r).strip()],
    }


def _collect_datasets(package_dir, reference_paths, issues):
    datasets, bodies, sources, conflicts = [], {}, {}, set()
    projectors = {
        "process": _extract_tidas_process, "flow": _extract_tidas_flow, "lifecyclemodel": _extract_tidas_model,
    }
    references = set()
    for path in reference_paths:
        if path.is_dir():
            references.update(p.resolve() for p in path.rglob("*") if p.suffix in (".json", ".jsonl"))
        else:
            references.add(path.resolve())
    candidates = {p.resolve() for p in package_dir.rglob("*.json")
                  if p.name not in IGNORED_JSON_NAMES and ".outcomes" not in p.parts
                  and not p.is_symlink()} - references
    seen_candidates = set()
    for path in sorted(candidates | references):
        is_candidate = path in candidates
        display = str(path.relative_to(package_dir)) if path.is_relative_to(package_dir) else str(path)
        try:
            rows = reference_rows(path)
        except (OSError, ValueError) as exc:
            issues.append({"code": "unreadable-dataset", "path": display, "detail": type(exc).__name__})
            continue
        for row in rows:
            identity, raw = reference_body(row)
            if isinstance(identity, str):
                issues.append({"code": "invalid-dataset-identity", "path": display, "kind": identity})
                continue
            if identity:
                kind, ident, version = identity
                handle = "/".join(identity)
                if handle in bodies and bodies[handle] != raw:
                    conflicts.add(handle)
                else:
                    sources.setdefault(handle, []).append(display)
                    bodies[handle] = raw
                if is_candidate:
                    if handle in seen_candidates:
                        issues.append({"code": "duplicate-candidate-identity", "path": display, "handle": handle})
                    seen_candidates.add(handle)
                    if kind in projectors:
                        projected = projectors[kind](raw, display)
                        if kind == "process":
                            projected["model_id"] = projected["model_id"] or row.get("model_id")
                            projected["model_version"] = projected["model_version"] or row.get("model_version")
                    else:
                        projected = {"kind": kind, "path": display, "uuid": ident, "key": f"{ident}@{version}"}
                    datasets.append(projected)
            elif is_candidate and isinstance(row, dict) and (simple := _extract_simplified(row, display)):
                datasets.append(simple)
    for handle in sorted(conflicts):
        del bodies[handle]
        issues.append({"code": "ambiguous-reference", "path": sources[handle][0], "handle": handle})
    return datasets, bodies, sources


def _matrix_inputs(manifest_path, paths, issues):
    status = {}
    try:
        manifest = json.loads(manifest_path.read_text())
        entries = manifest["inputs"] if manifest["schema"] == MANIFEST_SCHEMA else {}
        if not isinstance(entries, dict):
            entries = {}
    except (OSError, ValueError, TypeError, KeyError):
        entries = {}

    for label, (path, family) in paths.items():
        entry = entries.get(label) or {}
        digest = entry.get("sha256") if isinstance(entry, dict) else None
        version = entry.get("version") if isinstance(entry, dict) else None
        verified = False
        actual = None
        if path.is_file():
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            verified = version == family and isinstance(digest, str) and SHA256.fullmatch(digest) and digest == actual
        status[label] = {"path": str(path), "expected_version": family, "declared_version": version,
                         "sha256": actual, "status": "verified" if verified else "incomplete"}
        if not verified:
            issues.append({"code": "unverified-matrix-input", "path": str(path), "input": label,
                           "manifest": str(manifest_path), "detail": "Provide the required version and matching local SHA-256."})
    return status


def _evidence_report(package, demand, issues):
    refs = demand.get("evidence") or []
    if not isinstance(refs, list) or not refs or not demand.get("acceptance_criteria"):
        issues.append({"code": "missing-evidence-acceptance", "path": "demand.json"})
        return
    for entry in refs:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            issues.append({"code": "invalid-evidence-reference", "path": "demand.json"})
            continue
        path = (package / entry["path"]).resolve()
        if (not path.is_relative_to(package) or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != entry.get("sha256")):
            issues.append({"code": "unverified-evidence", "path": entry["path"]})


def _resolve_native_exchanges(processes, bodies, sources, issues):
    resolutions = []
    for process in processes:
        if not process.get("native"):
            continue
        ids = [ex["id"] for ex in process["exchanges"]]
        if not process["qref_ids"] or not set(process["qref_ids"]).issubset(ids) or len(ids) != len(set(ids)):
            issues.append({"code": "invalid-quantitative-reference", "path": process["path"]})
        for exchange in process["exchanges"]:
            reference = exchange["reference"] if isinstance(exchange["reference"], dict) else {}
            chain, status = unit_chain(reference, bodies, bodies)
            for member in chain.values():
                if member.get("handle"):
                    member["paths"] = sources[member["handle"]]
            flow_handle = at(chain, "flow", "handle")
            exchange["flow_type"] = at(bodies.get(flow_handle), "flowDataSet", "modellingAndValidation",
                                       "LCIMethod", "typeOfDataSet") or ""
            if status == "resolved":
                exchange["reference_unit"] = chain["unit"]["name"]
                exchange["unit"] = exchange["unit"] or exchange["reference_unit"]
                exchange["unit_factors"] = chain["unit_group"].get("factors_to_reference", {})
            result = {"process": process["key"], "path": process["path"],
                      "exchange_path": exchange["path"], "flow_key": exchange["flow_key"],
                      "flow_type": exchange["flow_type"], "unit": exchange["unit"], "status": status, "chain": chain}
            resolutions.append(result)
            if status != "resolved" or exchange["flow_type"] not in ("Elementary flow", "Product flow", "Waste flow"):
                issues.append({"code": "unresolved-exchange-basis", **result})
            elif exchange["unit"] != exchange["reference_unit"] and exchange["unit"] not in exchange["unit_factors"]:
                issues.append({"code": "exchange-unit-mismatch", **result})
    return resolutions


def _check_unit(process, exchange, expected, issues):
    unit = exchange.get("unit")
    if unit == expected and unit:
        return
    factors = exchange.get("unit_factors", {})
    if unit in factors and expected in factors:
        exchange["conversion"] = {"from": unit, "to": expected, "numerator": factors[unit],
                                  "denominator": factors[expected]}
        return
    issues.append({
        "code": "exchange-unit-mismatch" if unit and expected else "unverified-exchange-unit",
        "path": process["path"], "exchange_path": exchange.get("path"), "flow_key": exchange["flow_key"],
        "detail": f"Expected unit {expected!r}; exchange unit {unit!r} lacks a supported conversion.",
    })


def check_package_closure(
    package_dir: Path,
    *,
    catalog_path: Path | None = None,
    new_flows_path: Path | None = None,
    poisoned_path: Path | None = None,
    ef31_path: Path | None = None,
    manifest_path: Path | None = None,
    reference_paths: tuple[Path, ...] = (),
) -> dict[str, Any]:
    pkg = package_dir.resolve(strict=True)
    demand_meta = {}
    if (pkg / "demand.json").is_file():
        demand_meta = json.loads((pkg / "demand.json").read_text(encoding="utf-8"))

    issues: list[dict[str, Any]] = []
    datasets, bodies, sources = _collect_datasets(pkg, reference_paths, issues)
    if demand_meta.get("verification_kind") == "evidence" and not datasets:
        _evidence_report(pkg, demand_meta, issues)
        return {"schema": SCHEMA, "verification_kind": "evidence", "ok": not issues,
                "package": str(pkg), "issues": issues, "summary": {"issue_count": len(issues)}}

    paths = {
        "flow_lock": (catalog_path or ROOT / DEFAULT_CATALOG_REL, "Flow-Lock v2"),
        "new_flows": (new_flows_path or ROOT / DEFAULT_NEW_FLOWS_REL, "Flow-Lock v2"),
        "poisoned_providers": (poisoned_path or ROOT / DEFAULT_POISONED_REL, "Flow-Lock v2"),
        "ef31": (ef31_path or ROOT / DEFAULT_EF31_REL, "EF 3.1"),
    }
    inputs = _matrix_inputs(manifest_path or ROOT / DEFAULT_MANIFEST_REL, paths, issues)
    cat_path = paths["flow_lock"][0]
    catalog_by_key, _ = _parse_reference_catalog(cat_path) if cat_path.is_file() else ({}, {})
    allowed_new_cids, allowed_new_names = _parse_new_flows(paths["new_flows"][0])
    poisoned_flows, poisoned_entities = _parse_poisoned(paths["poisoned_providers"][0])
    ef31_protected = _parse_ef31(paths["ef31"][0])
    processes = [d for d in datasets if d["kind"] == "process"]
    flows = [d for d in datasets if d["kind"] == "flow"]
    models = [d for d in datasets if d["kind"] == "model"]
    resolutions = _resolve_native_exchanges(processes, bodies, sources, issues)

    if not processes:
        issues.append({"code": "no-process-dataset", "path": ".", "detail": "Package contains zero process datasets."})

    # Local flow map + QRef suppliers/handlers in this package
    local_flows_by_key = {f["key"]: f for f in flows if f.get("key")}
    local_qref_keys: set[str] = set()
    for p in processes:
        for ex in p["exchanges"]:
            if ex.get("is_qref") and ex.get("flow_key"):
                local_qref_keys.add(ex["flow_key"])

    # 1. Target QRef match when demand.json binds a locked flow key
    target_ref = str(demand_meta.get("target_ref") or "").strip()
    canonical_id = str(demand_meta.get("canonical_flow_id") or "").strip()
    target_flow_type = str(demand_meta.get("target_type") or "").strip().lower()
    if target_flow_type == "flow" and target_ref and not target_ref.startswith("TO_CREATE_IN_DW"):
        matched_target = False
        for p in processes:
            for ex in p["exchanges"]:
                if ex.get("is_qref") and ex.get("flow_key") == target_ref:
                    matched_target = True
        if not matched_target and processes:
            issues.append(
                {
                    "code": "missing-target-qref",
                    "path": ".",
                    "flow_key": target_ref,
                    "detail": f"No process QRef exchange matches demand target_ref '{target_ref}'.",
                }
            )

    # 2. Validate every dataset against EF 3.1 protection
    for ds in datasets:
        if ds["kind"] == "process" and ds.get("key") in poisoned_entities:
            issues.append(
                {
                    "code": "poisoned-entity-key",
                    "path": ds["path"],
                    "detail": f"Process key {ds['key']} is flagged for poisoned provider cleanup.",
                }
            )
        dt_plural = {"process": "processes", "flow": "flows", "model": "lifecyclemodels",
                     "flowproperty": "flowproperties", "unitgroup": "unitgroups"}.get(ds["kind"], ds["kind"])
        if ds.get("uuid") and ((dt_plural, ds["uuid"]) in ef31_protected or (ds["kind"], ds["uuid"]) in ef31_protected):
            issues.append(
                {
                    "code": "ef31-protected-mutation",
                    "path": ds["path"],
                    "detail": f"Candidate dataset {ds['uuid']} belongs to EF 3.1 protected UUID family.",
                }
            )

    # 3. Validate all Process exchanges
    checked_tech = 0
    for p in processes:
        if demand_meta.get("closure_status") == "SYSTEM_ASSEMBLY" and "Unit process" in p.get("tds", ""):
            issues.append(
                {
                    "code": "system-layer-conflict",
                    "path": p["path"],
                    "detail": "SYSTEM_ASSEMBLY package cannot declare a UNIT_PROCESS_BASE dataset.",
                }
            )

        for ex in p["exchanges"]:
            ftype = (ex.get("flow_type") or "").lower()
            if "elementary" in ftype:
                continue
            if p.get("native") and not ftype:
                continue
            checked_tech += 1
            fk = ex.get("flow_key") or ""
            uid = _extract_uuid(fk)
            if uid.startswith(BANNED_GENERIC_WASTE_PREFIXES):
                issues.append(
                    {
                        "code": "banned-generic-waste-sink",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Prohibited generic waste sink reference: {fk}.",
                    }
                )
                continue
            if fk in poisoned_flows:
                issues.append(
                    {
                        "code": "poisoned-flow-reference",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Poisoned flow key reference prohibited: {fk}.",
                    }
                )
                continue

            if fk in catalog_by_key:
                expected_unit = (catalog_by_key[fk].get("locked_ref_unit") or "").strip()
                _check_unit(p, ex, expected_unit, issues)
            elif fk in local_flows_by_key and fk in local_qref_keys:
                local_flow = local_flows_by_key[fk]
                expected_unit = (ex.get("reference_unit") if local_flow.get("native") else local_flow.get("unit"))
                _check_unit(p, ex, expected_unit, issues)
            elif ex.get("is_qref") and canonical_id and canonical_id in allowed_new_cids and fk in local_flows_by_key:
                # Net-new target flow explicitly authorized in 06_new_flows_to_create_in_dw.csv
                pass
            else:
                issues.append(
                    {
                        "code": "unresolved-tech-exchange",
                        "path": p["path"],
                        "exchange_path": ex.get("path"),
                        "flow_key": fk,
                        "detail": f"Exchange flow '{fk}' is neither in the locked catalog nor self-closed inside this package.",
                    }
                )

    # 4. Net-new Flow closure check (NET_NEW_GAP == 0)
    consumed_or_supplied_in_pkg: set[str] = set()
    for p in processes:
        for ex in p["exchanges"]:
            if not ex.get("is_qref") and ex.get("flow_key"):
                consumed_or_supplied_in_pkg.add(ex["flow_key"])

    for fk, fobj in local_flows_by_key.items():
        if fobj.get("flow_type") == "Elementary flow":
            issues.append({"code": "elementary-flow-candidate", "path": fobj["path"], "flow_key": fk})
            continue
        if fk in catalog_by_key:
            continue
        has_qref_owner = fk in local_qref_keys
        is_authorized_new = bool(
            (fobj.get("canonical_flow_id") and fobj["canonical_flow_id"] in allowed_new_cids)
            or (fobj.get("name") and fobj["name"].casefold() in allowed_new_names)
            or (canonical_id and canonical_id in allowed_new_cids and has_qref_owner)
        )
        is_self_closed_internal = has_qref_owner and (fk in consumed_or_supplied_in_pkg)
        if not has_qref_owner:
            issues.append(
                {
                    "code": "unclosed-new-flow",
                    "path": fobj["path"],
                    "flow_key": fk,
                    "detail": f"New flow {fk} lacks a QRef supplier/treatment process in the same package (NET_NEW_GAP != 0).",
                }
            )
        elif not is_authorized_new and not is_self_closed_internal:
            issues.append(
                {
                    "code": "unauthorized-new-flow",
                    "path": fobj["path"],
                    "flow_key": fk,
                    "detail": f"New flow {fk} is not in 06_new_flows_to_create_in_dw.csv and has no internal consumer/producer pair.",
                }
            )

    # 5. Model & Resulting Process lineage check
    model_keys = {m["key"] for m in models}
    process_keys = {p["key"] for p in processes}
    process_keys.update(handle.split("/", 1)[1].replace("/", "@")
                        for handle in bodies if handle.startswith("process/"))
    resulting = {}
    for m in models:
        for index, pref in enumerate(m.get("process_refs") or []):
            if pref in poisoned_entities or pref not in process_keys:
                issues.append({"code": "poisoned-model-member" if pref in poisoned_entities else "unresolved-model-member",
                               "path": m["path"], "member_index": index, "process_key": pref})
        if m.get("result_declared"):
            pref = m.get("result_ref")
            if pref not in process_keys or pref in poisoned_entities:
                issues.append({"code": "unresolved-resulting-process", "path": m["path"], "process_key": pref})
            else:
                resulting.setdefault(pref, []).append(m["key"])
    for p in processes:
        associated = resulting.get(p["key"], [])
        if len(associated) > 1:
            issues.append({"code": "ambiguous-model-lineage", "path": p["path"], "model_keys": associated})
        mid = str(p.get("model_id") or "").strip().lower()
        version = str(p.get("model_version") or "").strip()
        model_key = _flow_key(mid, version)
        if mid and ((model_key not in model_keys and f"lifecyclemodel/{mid}/{version}" not in bodies)
                    or (associated and model_key not in associated)):
            issues.append({"code": "model-lineage-mismatch", "path": p["path"], "model_key": model_key})
    for entry, exchange in zip(resolutions, (e for p in processes if p.get("native") for e in p["exchanges"])):
        if "conversion" in exchange:
            entry["conversion"] = exchange["conversion"]

    return {
        "schema": SCHEMA,
        "ok": not issues,
        "verification_kind": "matrix",
        "package": str(pkg),
        "matrix_inputs": inputs,
        "candidate_identities": [{"kind": d["kind"], "key": d["key"], "path": d["path"]} for d in datasets],
        "exchange_resolutions": resolutions,
        "resulting_processes": resulting,
        "summary": {
            "processes": len(processes),
            "flows": len(flows),
            "models": len(models),
            "checked_tech_exchanges": checked_tech,
            "issue_count": len(issues),
        },
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_dir", type=Path, help="Run/package directory (e.g. workspace/runs/P2-W1-001)")
    parser.add_argument("--catalog", type=Path, help="Override 01_final_locked_flow_catalog_v2.csv path")
    parser.add_argument("--new-flows", type=Path, help="Override 06_new_flows_to_create_in_dw.csv path")
    parser.add_argument("--poisoned", type=Path, help="Override 05_console_t3_unit_convert_and_poisoned_cleanup.csv path")
    parser.add_argument("--ef31", type=Path, help="Override effective-protected-uuid-families.csv path")
    parser.add_argument("--manifest", type=Path, help="Local matrix input versions and expected SHA-256 values")
    parser.add_argument("--references", type=Path, action="append", default=[],
                        help="Read-only reference body, rows file or directory (repeatable)")
    parser.add_argument("--json", action="store_true", help="Accepted for compatibility (output is always JSON)")
    args = parser.parse_args(argv)
    try:
        report = check_package_closure(
            args.package_dir,
            catalog_path=args.catalog,
            new_flows_path=args.new_flows,
            poisoned_path=args.poisoned,
            ef31_path=args.ef31,
            manifest_path=args.manifest,
            reference_paths=tuple(args.references),
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"schema": SCHEMA, "ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

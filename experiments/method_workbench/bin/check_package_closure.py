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
import gzip
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterator, Sequence

BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from dataset_checks.content_hygiene import (  # noqa: E402
    CANONICAL_INITIAL_VERSION,
    KNOWN_ILCD_FLOW_PROPERTIES,
    check_candidate_version,
    check_flow_methodology_and_bilingual,
    check_native_dataset_hygiene,
    check_process_balance_warnings,
    check_source_citation_waf_warnings,
)
from dataset_checks.projection import array, at, reference_status, unit_chain  # noqa: E402
from dataset_checks.references import SHA256, UUID, VERSION, reference_body, reference_rows  # noqa: E402
from flow_registry import (  # noqa: E402
    BANNED_GENERIC_WASTE_PREFIXES,
    BANNED_GENERIC_WASTE_UUIDS,
    DEFAULT_OVERLAY_REL,
    load_flow_guardrails,
    load_overlay,
    parse_forbidden_held_m3,
    resolve_overlay_path,
)

SCHEMA = "tiangong-lca-workbench.package-closure-check.v1"
ROOT = BIN_DIR.parent

DEFAULT_CATALOG_REL = "workspace/references/flow-lock-v2/01_final_locked_flow_catalog_v2.csv"
DEFAULT_EXCLUSIONS_REL = "workspace/references/flow-lock-v2/01b_non_physical_cutoff_exclusions.csv"
DEFAULT_NEW_FLOWS_REL = "workspace/references/flow-lock-v2/06_new_flows_to_create_in_dw.csv"
DEFAULT_POISONED_REL = "workspace/references/flow-lock-v2/05_console_t3_unit_convert_and_poisoned_cleanup.csv"
DEFAULT_MANIFEST_REL = "workspace/references/package-closure-manifest.json"
MANIFEST_SCHEMA = "tiangong-lca-workbench.closure-references.v1"

IGNORED_JSON_NAMES = frozenset(
    {
        "demand.json",
        "skeleton.json",
        "OUTCOME.json",
        "package-closure-report.json",
        "console_action_needed.json",
        "counterexample-held-m3-closure-report.json",
        "reference-documents.json",
        "flow-contract.json",
        "process-contract.json",
    }
)
IGNORED_DIR_NAMES = frozenset({
    "ref-flows",
    "readbacks",
    "receipts",
    "reviews",
    "runs",
    "attempts",
    "checks",
    "fixed",
    "archive",
    "archived",
    "__pycache__",
    ".outcomes",
})
UNIT_DIMENSION_FAMILIES: tuple[frozenset[str], ...] = (
    frozenset({"kg", "g", "mg", "ug", "µg", "t", "ton", "tons", "tonne", "tonnes", "mt", "lb", "oz"}),
    frozenset({"m3", "m^3", "l", "liter", "litre", "ml", "dm3", "cm3", "nm3", "sm3"}),
    frozenset({"mj", "gj", "kj", "j", "kwh", "mwh", "wh", "kcal", "btu"}),
    frozenset({"m2", "m^2", "cm2", "mm2", "km2", "ha"}),
    frozenset({"m2*a", "m2*yr", "m2*year", "m2a"}),
    frozenset({"m", "km", "cm", "mm", "um", "µm"}),
    frozenset({"item(s)", "items", "item", "unit", "units", "piece", "pieces", "pcs", "p", "ea"}),
    frozenset({"t*km", "tkm", "kg*km", "tonne*km"}),
    frozenset({"kbq", "bq", "mbq", "gbq"}),
)
IGNORED_SUFFIXES = (
    "-closure-report.json",
    "-create-request.json",
    "-validation.json",
    "-validation-offline.json",
    "-validation-online.json",
)
# Canonical ILCD FlowProperty @refObjectId -> reference unit mapping.
# Radioactivity (93a60a56-a3c8-17da-a746-0800200c9a66) is kBq, NEVER Length (m).
ILCD_FP_UUID_TO_UNIT: dict[str, str] = {
    uuid: meta["unit"] for uuid, meta in KNOWN_ILCD_FLOW_PROPERTIES.items()
}
MATRIX_IDENTITY_KINDS = frozenset({"process", "flow", "lifecyclemodel", "flowproperty", "unitgroup"})
MODEL_LINK_FIELDS = frozenset({"model_id", "model_version"})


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


def _all_texts_from_lang(val: Any) -> list[str]:
    texts: list[str] = []
    if isinstance(val, str):
        if val.strip():
            texts.append(val.strip())
    elif isinstance(val, list):
        for entry in val:
            if isinstance(entry, dict) and entry.get("#text"):
                t = str(entry["#text"]).strip()
                if t and t not in texts:
                    texts.append(t)
    elif isinstance(val, dict) and val.get("#text"):
        t = str(val["#text"]).strip()
        if t:
            texts.append(t)
    return texts


def _extract_tidas_flow_ref_unit(fds: dict[str, Any]) -> str:
    info = fds.get("flowInformation") or {}
    ref_fp_id = str((info.get("quantitativeReference") or {}).get("referenceToReferenceFlowProperty") or "").strip()
    fps = (fds.get("flowProperties") or {}).get("flowProperty") or []
    if isinstance(fps, dict):
        fps = [fps]
    chosen = None
    for fp in fps:
        if isinstance(fp, dict) and ref_fp_id and str(fp.get("@dataSetInternalID") or "") == ref_fp_id:
            chosen = fp
            break
    if chosen is None and fps and isinstance(fps[0], dict):
        chosen = fps[0]
    if not isinstance(chosen, dict):
        return ""
    ref = chosen.get("referenceToFlowPropertyDataSet") or {}
    fp_uuid = _extract_uuid(str(ref.get("@refObjectId") or ""))
    if fp_uuid in ILCD_FP_UUID_TO_UNIT:
        return ILCD_FP_UUID_TO_UNIT[fp_uuid]
    desc = " ".join(_all_texts_from_lang(ref.get("common:shortDescription"))).casefold()
    if "mass" in desc or "质量" in desc:
        return "kg"
    if "volume" in desc or "体积" in desc:
        return "m3"
    return ""


def _parse_reference_catalog(catalog_path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_key: dict[str, dict[str, Any]] = {}
    by_cid: dict[str, dict[str, Any]] = {}
    with catalog_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not {"final_flow_key", "canonical_flow_id", "locked_ref_unit"}.issubset(reader.fieldnames or ()):
            raise ValueError("Locked Flow catalog is missing required columns")
        for row in reader:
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
                fk = (row.get("from_key") or "").strip().lower()
                ek = (row.get("entity_key") or "").strip().lower()
                if fk:
                    poisoned_flows.add(fk)
                if ek:
                    poisoned_entities.add(ek)
    return poisoned_flows, poisoned_entities


def _parse_exclusions(path: Path | None) -> tuple[set[str], set[str]]:
    excluded_keys: set[str] = set()
    excluded_uuids: set[str] = set()
    if not path or not path.is_file():
        return excluded_keys, excluded_uuids
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            fk = (
                row.get("flow_key")
                or row.get("final_flow_key")
                or row.get("key")
                or ""
            ).strip().lower()
            uid = (row.get("uuid") or row.get("flow_uuid") or "").strip().lower() or _extract_uuid(fk)
            if fk and "@" in fk:
                excluded_keys.add(fk)
            if uid:
                excluded_uuids.add(uid)
    return excluded_keys, excluded_uuids


def _validate_console_action_file(pkg: Path, issues: list[dict[str, Any]]) -> None:
    action_path = pkg / "console_action_needed.json"
    if not action_path.is_file():
        return
    try:
        doc = json.loads(action_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        issues.append(
            {
                "code": "invalid-console-action-json",
                "path": "console_action_needed.json",
                "detail": f"Unreadable or invalid JSON: {exc}",
            }
        )
        return
    if isinstance(doc, dict) and set(doc.keys()).issubset({"demand_id"}):
        return
    if not isinstance(doc, dict):
        issues.append(
            {
                "code": "invalid-console-action-json",
                "path": "console_action_needed.json",
                "detail": "console_action_needed.json must be a JSON object.",
            }
        )
        return
    from demand import _validate_console_action_doc

    try:
        _validate_console_action_doc(doc)
    except ValueError as exc:
        issues.append(
            {
                "code": "invalid-console-action-json",
                "path": "console_action_needed.json",
                "detail": str(exc),
            }
        )
        return
    schema_path = BIN_DIR.parent / "schemas" / "console-action.schema.json"
    if schema_path.is_file():
        try:
            import jsonschema

            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            jsonschema.validate(instance=doc, schema=schema)
        except ImportError:
            pass
        except Exception as exc:
            issues.append(
                {
                    "code": "invalid-console-action-json",
                    "path": "console_action_needed.json",
                    "detail": f"Schema validation failed: {exc}",
                }
            )


_parse_forbidden_held_m3 = parse_forbidden_held_m3


def _unwrap_flow_dataset(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    if "flowDataSet" in entry:
        return entry
    data = entry.get("data") if isinstance(entry.get("data"), dict) else None
    record = data.get("record") if isinstance(data, dict) and isinstance(data.get("record"), dict) else None
    for layer in (entry, data, record):
        if not isinstance(layer, dict):
            continue
        for key in ("content", "json_ordered", "jsonOrdered", "json", "payload", "flow"):
            wrapped = layer.get(key)
            if isinstance(wrapped, dict) and "flowDataSet" in wrapped:
                return wrapped
    return None


def _extract_flows_from_json_payload(payload: Any, label: str, ref_flows_by_key: dict[str, dict[str, Any]]) -> None:
    entries: list[Any]
    if isinstance(payload, dict) and isinstance(payload.get("documents"), list):
        entries = payload["documents"]
    elif isinstance(payload, dict) and isinstance(payload.get("rows"), list):
        entries = payload["rows"]
    elif isinstance(payload, list):
        entries = payload
    else:
        entries = [payload]
    for item in entries:
        flow_doc = _unwrap_flow_dataset(item)
        if flow_doc is None:
            continue
        flow_meta = _extract_tidas_flow(flow_doc, label)
        if flow_meta.get("key"):
            ref_flows_by_key[flow_meta["key"]] = flow_meta


def _load_reference_flows(
    package_dir: Path,
    explicit_paths: list[Path] | tuple[Path, ...] | None = None,
) -> dict[str, dict[str, Any]]:
    """Load read-only reference Flow datasets without adding them to authored datasets."""
    ref_flows_by_key: dict[str, dict[str, Any]] = {}
    auto_path = package_dir / "reference-documents.json"
    sources: list[tuple[Path, bool]] = []
    if auto_path.is_file():
        sources.append((auto_path, False))
    for raw_path in explicit_paths or ():
        sources.append((Path(raw_path), True))

    for src, required in sources:
        if not src.exists():
            if required:
                raise FileNotFoundError(f"Reference documents path not found: {src}")
            continue
        json_files = (
            sorted({*src.rglob("*.json"), *src.rglob("*.jsonl")})
            if src.is_dir()
            else [src]
        )
        for jf in json_files:
            try:
                text = jf.read_text(encoding="utf-8")
                if jf.suffix.lower() == ".jsonl":
                    for line in text.splitlines():
                        if line.strip():
                            _extract_flows_from_json_payload(json.loads(line), str(jf), ref_flows_by_key)
                else:
                    _extract_flows_from_json_payload(json.loads(text), str(jf), ref_flows_by_key)
            except (OSError, ValueError):
                continue
    return ref_flows_by_key


def _parse_ef31(path: Path | None) -> set[tuple[str, str]]:
    protected: set[tuple[str, str]] = set()
    if not path or not path.is_file():
        return protected
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            dt = (row.get("dataset_type") or "").strip().lower()
            uid = (row.get("uuid") or "").strip().lower()
            if dt and uid:
                protected.add((dt, uid))
    return protected


def _native_identity(doc: dict[str, Any], kind: str) -> tuple[str, str]:
    identity, _ = reference_body(doc)
    if isinstance(identity, tuple) and identity[0] == kind:
        return identity[1], identity[2]
    return "", ""


def _exact_handle(ref: Any, kind: str) -> str:
    state = reference_status(ref if isinstance(ref, dict) else {}, {})
    requested = state.get("requested", "")
    return requested.split("/", 1)[1].replace("/", "@") if requested.startswith(kind + "/") else ""


def _extract_tidas_process(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    body = doc["processDataSet"]
    ident, version = _native_identity(doc, "process")
    ref_ids = {
        str(value)
        for value in array(at(body, "processInformation", "quantitativeReference", "referenceToReferenceFlow"))
    }
    exchanges = []
    for index, exchange in enumerate(array(at(body, "exchanges", "exchange"))):
        exchange_id = str(at(exchange, "@dataSetInternalID") or "")
        reference = at(exchange, "referenceToFlowDataSet")
        exchanges.append(
            {
                "id": exchange_id,
                "path": f"/processDataSet/exchanges/exchange/{index}",
                "is_qref": exchange_id in ref_ids,
                "reference": reference,
                "flow_key": _exact_handle(reference, "flow"),
                "flow_name": _text_from_lang(at(reference, "common:shortDescription")),
                "direction": str(at(exchange, "exchangeDirection") or "").strip(),
                "flow_type": "",
                "unit": str(at(exchange, "unit") or at(exchange, "unitName") or "").strip(),
            }
        )
    return {
        "kind": "process",
        "path": rel,
        "native": True,
        "key": _flow_key(ident, version),
        "uuid": ident,
        "tds": str(at(body, "modellingAndValidation", "LCIMethodAndAllocation", "typeOfDataSet") or ""),
        "qref_ids": sorted(ref_ids),
        "exchanges": exchanges,
    }


def _extract_flow_classification_path(fds: dict[str, Any]) -> str:
    info = fds.get("flowInformation") if isinstance(fds.get("flowInformation"), dict) else {}
    dsi = info.get("dataSetInformation") if isinstance(info.get("dataSetInformation"), dict) else {}
    cls_info = dsi.get("classificationInformation") if isinstance(dsi.get("classificationInformation"), dict) else {}
    parts: list[str] = []
    elem_cat = cls_info.get("common:elementaryFlowCategorization")
    if isinstance(elem_cat, dict):
        cats = elem_cat.get("common:category")
        if isinstance(cats, dict):
            cats = [cats]
        for cat in cats or ():
            if isinstance(cat, dict) and cat.get("#text"):
                parts.append(str(cat["#text"]).strip())
    common_cls = cls_info.get("common:classification")
    if isinstance(common_cls, dict):
        cats = common_cls.get("common:class")
        if isinstance(cats, dict):
            cats = [cats]
        for cat in cats or ():
            if isinstance(cat, dict) and cat.get("#text"):
                parts.append(str(cat["#text"]).strip())
    return " / ".join(parts)


def _is_elementary_emission_compartment(class_path: str) -> bool:
    low = (class_path or "").casefold()
    if "resource" in low:
        return False
    return any(tok in low for tok in ("emissions to air", "emissions to water", "emissions to soil", "emission to air", "emission to water", "emission to soil"))


def _units_compatible(expected: str, actual: str, factors: dict[str, Any]) -> bool:
    if not expected or not actual:
        return True
    exp_norm = expected.strip().casefold()
    act_norm = actual.strip().casefold()
    if exp_norm == act_norm:
        return True
    if actual in factors and expected in factors:
        return True
    for fam in UNIT_DIMENSION_FAMILIES:
        if exp_norm in fam and act_norm in fam:
            return True
    return False


def _extract_tidas_flow(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    body = doc["flowDataSet"]
    ident, version = _native_identity(doc, "flow")
    info = at(body, "flowInformation", "dataSetInformation")
    names = _all_texts_from_lang(at(info, "name", "baseName"))
    base_name = names[0] if names else ""
    unit = str(doc.get("ref_unit") or "").strip() or _extract_tidas_flow_ref_unit(body)
    return {
        "kind": "flow",
        "path": rel,
        "native": True,
        "key": _flow_key(ident, version),
        "uuid": ident,
        "flow_type": at(body, "modellingAndValidation", "LCIMethod", "typeOfDataSet") or "Product flow",
        "classification_path": _extract_flow_classification_path(body),
        "name": base_name,
        "names": names,
        "canonical_flow_id": doc.get("canonical_flow_id") or at(info, "canonical_flow_id"),
        "unit": unit,
    }


def _extract_tidas_model(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    body = doc["lifeCycleModelDataSet"]
    ident, version = _native_identity(doc, "lifecyclemodel")
    info = at(body, "lifeCycleModelInformation")
    refs = [
        _exact_handle(at(node, "referenceToProcess"), "process")
        for node in array(at(info, "technology", "processes", "processInstance"))
    ]
    results = array(at(info, "dataSetInformation", "referenceToResultingProcess"))
    return {
        "kind": "model",
        "path": rel,
        "native": True,
        "key": _flow_key(ident, version),
        "uuid": ident,
        "version": version,
        "process_refs": refs,
        "result_refs": [_exact_handle(result, "process") for result in results],
    }


def _extract_simplified(doc: dict[str, Any], rel: str) -> dict[str, Any] | None:
    dt = str(doc.get("dataset_type") or "").strip().lower()
    if dt not in ("process", "flow", "model"):
        return None
    uid = str(doc.get("uuid") or "").strip()
    ver = str(doc.get("version") or CANONICAL_INITIAL_VERSION).strip()
    pred_ver = str(doc.get("predecessor_version") or "").strip()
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
            "version": ver,
            "predecessor_version": pred_ver,
            "tds": str(doc.get("type_of_dataset") or "Unit process, single operation"),
            "exchanges": exchanges,
        }
    if dt == "flow":
        name_str = str(doc.get("name") or "").strip()
        return {
            "kind": "flow",
            "path": rel,
            "key": key,
            "uuid": (_extract_uuid(key) or uid).lower(),
            "version": ver,
            "predecessor_version": pred_ver,
            "flow_type": str(doc.get("flow_type") or "Product flow"),
            "name": name_str,
            "names": [name_str] if name_str else [],
            "canonical_flow_id": doc.get("canonical_flow_id"),
            "unit": str(doc.get("unit") or "").strip(),
        }
    return {
        "kind": "model",
        "path": rel,
        "key": key,
        "uuid": (_extract_uuid(key) or uid).lower(),
        "version": ver,
        "predecessor_version": pred_ver,
        "process_refs": [str(r).strip() for r in (doc.get("process_refs") or []) if str(r).strip()],
    }


def _closure_reference_rows(rows: list[Any]) -> Iterator[Any]:
    for row in rows:
        envelope = at(row, "data") or row
        snapshot = at(envelope, "snapshot") or envelope
        model = at(snapshot, "model")
        processes = at(snapshot, "processes")
        if (at(snapshot, "revision") and isinstance(model, dict) and isinstance(processes, list)
                and isinstance(at(snapshot, "members"), list)):
            # The row records carry the lineage evidence. Membership and the parent
            # revision alone do not fill in missing Process owner fields.
            yield model
            yield from processes
        else:
            yield row


def _process_content(payload: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    """Compare Process bodies independently of the separately observed owner fields."""
    content = {field: value for field, value in payload.items() if field not in MODEL_LINK_FIELDS}
    if MODEL_LINK_FIELDS.intersection(metadata):
        body = payload["processDataSet"]
        content["processDataSet"] = {**body, "processInformation": {
            **body["processInformation"],
            "dataSetInformation": {field: value for field, value in metadata.items() if field not in MODEL_LINK_FIELDS},
        }}
    return content


def _record_model_owners(owners: dict[tuple[str, str], str], path: str, *layers: Any) -> None:
    observations = [
        (str(at(layer, "model_id") or "").strip().lower(), str(at(layer, "model_version") or "").strip())
        for layer in layers
    ]
    ids = {model_id for model_id, _ in observations if model_id}
    if len(ids) == 1:
        # A row may put the ID and version on different layers of its wrapper.
        model_id, = ids
        observations = [(model_id, version) for explicit_id, version in observations if explicit_id or version]
    for model_id, version in observations:
        if model_id:
            owners.setdefault((model_id, version), path)


def _collect_datasets(
    package_dir: Path,
    reference_paths: tuple[Path, ...],
    issues: list[dict[str, Any]],
    candidate_paths: Sequence[Path] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, list[str]],
           dict[str, dict[tuple[str, str], str]]]:
    datasets: list[dict[str, Any]] = []
    bodies: dict[str, dict[str, Any]] = {}
    sources: dict[str, list[str]] = {}
    process_owners: dict[str, dict[tuple[str, str], str]] = {}
    conflicts: set[str] = set()
    projectors = {
        "process": _extract_tidas_process,
        "flow": _extract_tidas_flow,
        "lifecyclemodel": _extract_tidas_model,
    }
    references: set[Path] = set()
    for path in reference_paths:
        if not path.exists():
            raise FileNotFoundError(f"Reference path not found: {path}")
        if path.is_dir():
            references.update(p.resolve() for p in path.rglob("*") if p.suffix in (".json", ".jsonl"))
        else:
            references.add(path.resolve())

    candidates: set[Path] = set()
    if candidate_paths is not None:
        for raw_cand in candidate_paths:
            cand = Path(raw_cand)
            if not cand.is_absolute():
                cand = package_dir / cand
            cand_res = cand.resolve()
            if not cand_res.is_file():
                raise FileNotFoundError(f"Candidate dataset file not found: {raw_cand}")
            if cand_res not in references:
                candidates.add(cand_res)
    else:
        for p in package_dir.rglob("*.json"):
            if p.is_symlink():
                continue
            rel_path = p.relative_to(package_dir)
            if p.name in IGNORED_JSON_NAMES or p.name.startswith("readback-") or p.name.endswith(IGNORED_SUFFIXES):
                continue
            parent_parts = rel_path.parts[:-1]
            if (set(parent_parts) & IGNORED_DIR_NAMES) or any(part.startswith((".", "_")) for part in parent_parts):
                continue
            resolved = p.resolve()
            if resolved not in references:
                candidates.add(resolved)

    seen_candidates: set[str] = set()
    for path in sorted(candidates | references):
        is_candidate = path in candidates
        display = str(path.relative_to(package_dir)) if path.is_relative_to(package_dir) else str(path)
        try:
            rows = reference_rows(path)
        except (OSError, ValueError) as exc:
            issues.append({"code": "unreadable-dataset", "path": display, "detail": type(exc).__name__})
            continue
        dataset_rows = rows if is_candidate else _closure_reference_rows(rows)
        for row in dataset_rows:
            identity, raw = reference_body(row)
            if isinstance(identity, str):
                if identity in MATRIX_IDENTITY_KINDS:
                    issues.append({"code": "invalid-dataset-identity", "path": display, "kind": identity})
                continue
            if identity:
                kind, ident, version = identity
                handle = "/".join(identity)
                content = raw
                if kind == "process":
                    metadata = at(raw, "processDataSet", "processInformation", "dataSetInformation")
                    content = _process_content(raw, metadata)
                    owners = process_owners.setdefault(_flow_key(ident, version), {})
                    _record_model_owners(owners, display, metadata, raw, at(row, "data"), row)
                if handle in bodies and bodies[handle] != content:
                    conflicts.add(handle)
                else:
                    sources.setdefault(handle, []).append(display)
                    bodies[handle] = content
                if is_candidate:
                    if handle in seen_candidates:
                        issues.append({"code": "duplicate-candidate-identity", "path": display, "handle": handle})
                    seen_candidates.add(handle)
                    if kind in projectors:
                        projected = projectors[kind](raw, display)
                    else:
                        projected = {
                            "kind": kind,
                            "path": display,
                            "uuid": ident,
                            "key": f"{ident}@{version}",
                            "native": True,
                        }
                    projected["handle"] = handle
                    datasets.append(projected)
            elif is_candidate and isinstance(row, dict) and (simple := _extract_simplified(row, display)):
                if simple["kind"] == "process":
                    _record_model_owners(process_owners.setdefault(simple["key"], {}), display, row)
                datasets.append(simple)
    for handle in sorted(conflicts):
        del bodies[handle]
        issues.append({"code": "ambiguous-reference", "path": sources[handle][0], "handle": handle})
    return datasets, bodies, sources, process_owners


def _matrix_inputs(
    manifest_path: Path,
    paths: dict[str, tuple[Path, str]],
    issues: list[dict[str, Any]],
    *,
    enforce: bool,
) -> dict[str, dict[str, Any]]:
    status: dict[str, dict[str, Any]] = {}
    entries: dict[str, Any] = {}
    if enforce:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entries = manifest["inputs"] if manifest["schema"] == MANIFEST_SCHEMA else {}
            if not isinstance(entries, dict):
                entries = {}
        except (OSError, ValueError, TypeError, KeyError):
            entries = {}

    for label, (path, family) in paths.items():
        opener = gzip.open if label == "ef31" and path.suffix == ".gz" else open
        try:
            with opener(path, "rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hashlib.sha256(stream.read()).hexdigest()
        except (OSError, EOFError):
            actual = None
        if not enforce:
            status[label] = {
                "path": str(path),
                "expected_version": family,
                "declared_version": None,
                "sha256": actual,
                "status": "unpinned" if path.is_file() else "missing",
            }
            continue
        entry = entries.get(label) or {}
        digest = entry.get("sha256") if isinstance(entry, dict) else None
        version = entry.get("version") if isinstance(entry, dict) else None
        verified = bool(
            actual is not None
            and actual != hashlib.sha256(b"").hexdigest()
            and version == family
            and isinstance(digest, str)
            and SHA256.fullmatch(digest)
            and digest == actual
        )
        status[label] = {
            "path": str(path),
            "expected_version": family,
            "declared_version": version,
            "sha256": actual,
            "status": "verified" if verified else "incomplete",
        }
        if not verified:
            issues.append(
                {
                    "code": "unverified-matrix-input",
                    "path": str(path),
                    "input": label,
                    "manifest": str(manifest_path),
                    "detail": "Provide the required version and matching local SHA-256.",
                }
            )
    return status


def _evidence_report(package: Path, demand: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    refs = demand.get("evidence") or []
    if not isinstance(refs, list) or not refs or not demand.get("acceptance_criteria"):
        issues.append({"code": "missing-evidence-acceptance", "path": "demand.json"})
        return
    for entry in refs:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            issues.append({"code": "invalid-evidence-reference", "path": "demand.json"})
            continue
        path = (package / entry["path"]).resolve()
        if (
            not path.is_relative_to(package)
            or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != entry.get("sha256")
        ):
            issues.append({"code": "unverified-evidence", "path": entry["path"]})


def _resolve_native_exchanges(
    processes: list[dict[str, Any]],
    bodies: dict[str, dict[str, Any]],
    sources: dict[str, list[str]],
    ref_flows_by_key: dict[str, dict[str, Any]],
    local_flows_by_key: dict[str, dict[str, Any]],
    issues: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    resolutions: list[dict[str, Any]] = []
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
            fk = exchange.get("flow_key") or ""
            resolved_ftype = (
                at(bodies.get(flow_handle), "flowDataSet", "modellingAndValidation", "LCIMethod", "typeOfDataSet")
                or (ref_flows_by_key.get(fk, {}).get("flow_type") if fk in ref_flows_by_key else "")
                or (local_flows_by_key.get(fk, {}).get("flow_type") if fk in local_flows_by_key else "")
                or ""
            )
            exchange["flow_type"] = resolved_ftype
            if status == "resolved":
                exchange["reference_unit"] = chain["unit"]["name"]
                exchange["unit"] = exchange["unit"] or exchange["reference_unit"]
                exchange["unit_factors"] = chain["unit_group"].get("factors_to_reference", {})
                if fk in local_flows_by_key and not local_flows_by_key[fk].get("unit"):
                    local_flows_by_key[fk]["unit"] = exchange["reference_unit"]
            result = {
                "process": process["key"],
                "path": process["path"],
                "exchange_path": exchange["path"],
                "flow_key": fk,
                "flow_type": exchange["flow_type"],
                "unit": exchange["unit"],
                "status": status,
                "chain": chain,
            }
            resolutions.append(result)
            flow_state = chain.get("flow", {}).get("status")
            bad_flow_ref = flow_state in (
                "invalid_identifier",
                "incomplete_reference",
                "invalid_reference_uri",
                "reference_uri_conflict",
            )
            broken_local_chain = flow_state == "bound_local_body" and status in (
                "missing_or_ambiguous_reference_property",
                "missing_or_ambiguous_reference_unit",
            )
            bad_resolved_type = status == "resolved" and resolved_ftype not in (
                "Elementary flow",
                "Product flow",
                "Waste flow",
            )
            if bad_flow_ref or broken_local_chain or bad_resolved_type:
                issues.append({"code": "unresolved-exchange-basis", **result})
            elif (
                status == "resolved"
                and exchange["unit"] != exchange["reference_unit"]
                and exchange["unit"] not in exchange["unit_factors"]
            ):
                issues.append({"code": "exchange-unit-mismatch", **result})
    return resolutions


def _check_unit(
    process: dict[str, Any],
    exchange: dict[str, Any],
    expected: str,
    actual_unit: str,
    issues: list[dict[str, Any]],
) -> None:
    if not expected or not actual_unit:
        return
    factors = exchange.get("unit_factors", {})
    if actual_unit == expected:
        return
    if actual_unit in factors and expected in factors:
        exchange["conversion"] = {
            "from": actual_unit,
            "to": expected,
            "numerator": factors[actual_unit],
            "denominator": factors[expected],
        }
        return
    if _units_compatible(expected, actual_unit, factors):
        return
    issues.append(
        {
            "code": "exchange-unit-mismatch",
            "path": process["path"],
            "exchange_path": exchange.get("path"),
            "flow_key": exchange["flow_key"],
            "detail": f"Expected unit compatible with {expected!r}; exchange unit {actual_unit!r} has an incompatible dimension.",
        }
    )



def _load_boundary_manifest(package_dir: Path) -> dict[str, Any]:
    manifest_file = package_dir / "submission_manifest.json"
    if not manifest_file.is_file():
        return {}
    try:
        doc = json.loads(manifest_file.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _flow_comment_texts(flow_body: dict[str, Any] | None) -> str:
    if not isinstance(flow_body, dict):
        return ""
    fds = flow_body.get("flowDataSet")
    if not isinstance(fds, dict):
        return ""
    gc = at(fds, "flowInformation", "dataSetInformation", "common:generalComment")
    return " ".join(_all_texts_from_lang(gc))


def _norm_flow_tokens(fk: str) -> set[str]:
    low = (fk or "").strip().lower()
    uid = _extract_uuid(low)
    tokens = {low} if low else set()
    if uid:
        tokens.add(uid)
        tokens.add(f"flow/{low.replace('@', '/')}")
    return tokens


def _is_declared_internal_bridge(
    demand_meta: dict[str, Any],
    manifest_info: dict[str, Any],
    fk: str,
    flow_body: dict[str, Any] | None,
) -> bool:
    tokens = _norm_flow_tokens(fk)
    explicit_bridges = {
        str(x).strip().lower()
        for x in (
            list(demand_meta.get("internal_bridge_flow_keys") or [])
            + list(manifest_info.get("internal_bridge_flows") or [])
        )
    }
    for target in manifest_info.get("targets") or ():
        if not isinstance(target, dict):
            continue
        for item in target.get("internal_bridge_flows") or ():
            explicit_bridges.add(str(item).strip().lower())
        roles = target.get("flow_roles") or {}
        if isinstance(roles, dict):
            for k, role in roles.items():
                if str(role).strip().lower() == "internal_bridge":
                    explicit_bridges.add(str(k).strip().lower())
    if tokens & explicit_bridges:
        return True
    if "[INTERNAL_BRIDGE]" in _flow_comment_texts(flow_body):
        return True
    return False


def _is_declared_open_boundary_flow(
    package_dir: Path,
    demand_meta: dict[str, Any],
    fk: str,
    flow_body: dict[str, Any] | None,
    *,
    manifest_info: dict[str, Any] | None = None,
) -> bool:
    manifest_doc = manifest_info if manifest_info is not None else _load_boundary_manifest(package_dir)
    if _is_declared_internal_bridge(demand_meta, manifest_doc, fk, flow_body):
        return False

    if str(demand_meta.get("boundary_mode") or "").strip().lower() == "open_unit_process":
        return True

    tokens = _norm_flow_tokens(fk)
    open_keys: set[str] = {
        str(x).strip().lower()
        for x in (
            list(demand_meta.get("open_boundary_flow_keys") or [])
            + list(manifest_doc.get("cutoff_flows") or [])
            + list(manifest_doc.get("open_boundary_flows") or [])
        )
    }
    for target in manifest_doc.get("targets") or ():
        if not isinstance(target, dict):
            continue
        for field in ("cutoff_flows", "open_boundary_flows"):
            for x in target.get(field) or ():
                open_keys.add(str(x).strip().lower())
        roles = target.get("flow_roles") or {}
        if isinstance(roles, dict):
            for k, role in roles.items():
                if str(role).strip().lower() in {
                    "open_boundary_input",
                    "open_boundary_output",
                    "cutoff_waste_or_coproduct",
                    "open_boundary",
                }:
                    open_keys.add(str(k).strip().lower())
    if tokens & open_keys:
        return True

    if "[OPEN_BOUNDARY_INTERFACE]" in _flow_comment_texts(flow_body):
        return True
    return False


def check_package_closure(
    package_dir: Path,
    *,
    catalog_path: Path | None = None,
    exclusions_path: Path | None = None,
    new_flows_path: Path | None = None,
    poisoned_path: Path | None = None,
    ef31_path: Path | None = None,
    manifest_path: Path | None = None,
    guardrails_path: Path | None = None,
    candidate_paths: Sequence[Path] | None = None,
    reference_paths: tuple[Path, ...] = (),
    reference_documents_paths: list[Path] | tuple[Path, ...] | None = None,
    overlay_path: Path | None = None,
    flow_only: bool = False,
) -> dict[str, Any]:
    pkg = package_dir.resolve(strict=True)
    demand_meta: dict[str, Any] = {}
    if (pkg / "demand.json").is_file():
        demand_meta = json.loads((pkg / "demand.json").read_text(encoding="utf-8"))

    issues: list[dict[str, Any]] = []
    # Platform console_action_needed.json check stripped in offline benchmark.
    datasets, bodies, sources, process_owners = _collect_datasets(
        pkg,
        tuple(reference_paths),
        issues,
        candidate_paths=candidate_paths,
    )
    if demand_meta.get("verification_kind") == "evidence" and not datasets:
        _evidence_report(pkg, demand_meta, issues)
        return {
            "schema": SCHEMA,
            "verification_kind": "evidence",
            "ok": not issues,
            "package": str(pkg),
            "issues": issues,
            "summary": {"issue_count": len(issues)},
        }

    cat_path = catalog_path or (ROOT / DEFAULT_CATALOG_REL)
    resolved_exclusions = exclusions_path or (
        cat_path.parent / "01b_non_physical_cutoff_exclusions.csv"
        if (cat_path.parent / "01b_non_physical_cutoff_exclusions.csv").is_file()
        else (ROOT / DEFAULT_EXCLUSIONS_REL)
    )
    if exclusions_path is not None and not exclusions_path.is_file():
        raise FileNotFoundError(f"Non-physical exclusions CSV not found: {exclusions_path}")
    resolved_new_flows = new_flows_path or (ROOT / DEFAULT_NEW_FLOWS_REL)
    resolved_poisoned = poisoned_path or (ROOT / DEFAULT_POISONED_REL)
    is_flow_only = bool(flow_only or demand_meta.get("verification_kind") == "flow")
    if ef31_path is None:
        policy = json.loads((BIN_DIR.parent / ".control/policy.json").read_bytes())
        protection = next(p for p in policy["reference_data_protection"]["active_packages"]
                          if p["id"] == "EF-3.1-2-2026")
        resolved_ef31 = ROOT / protection["local_exclusion_families_path"]
    else:
        resolved_ef31 = ef31_path
    resolved_manifest = manifest_path or (ROOT / DEFAULT_MANIFEST_REL)
    enforce_manifest = False
    strict_catalog_mode = bool(catalog_path is not None)
    if catalog_path is not None and not cat_path.is_file():
        raise FileNotFoundError(f"Locked Flow catalog not found: {cat_path}")

    paths = {
        "flow_lock": (cat_path, "Flow-Lock v2"),
        "new_flows": (resolved_new_flows, "Flow-Lock v2"),
        "poisoned_providers": (resolved_poisoned, "Flow-Lock v2"),
        "ef31": (resolved_ef31, "EF 3.1"),
    }
    inputs = _matrix_inputs(resolved_manifest, paths, issues, enforce=enforce_manifest)

    if ef31_path is None and (not is_flow_only or resolved_ef31.is_file()) and (
        inputs["ef31"]["sha256"] != protection["exclusion_families_sha256"]
    ):
        issues.append({"code": "protected-index-missing-or-changed", "path": str(resolved_ef31),
                       "expected_sha256": protection["exclusion_families_sha256"]})

    catalog_by_key, catalog_by_cid = {}, {}
    if cat_path.is_file():
        try:
            catalog_by_key, catalog_by_cid = _parse_reference_catalog(cat_path)
            if enforce_manifest and not (catalog_by_key or catalog_by_cid):
                raise ValueError('Manifest-backed Flow catalog contains no Flow entries')
        except (OSError, ValueError, csv.Error) as exc:
            inputs["flow_lock"].update(status="invalid", detail=str(exc))
            if strict_catalog_mode:
                issues.append({"code": "invalid-flow-lock-catalog", "path": str(cat_path), "detail": str(exc)})
    if overlay_path is not None:
        resolved_overlay = overlay_path
    elif catalog_path is not None and not os.environ.get("TIANGONG_FLOW_OVERLAY_PATH", "").strip():
        resolved_overlay = catalog_path.parent / "flow_registry_overlay.jsonl"
    else:
        resolved_overlay = resolve_overlay_path(ROOT)
    overlay_by_cid, _ = load_overlay(resolved_overlay)
    for cid, entry in overlay_by_cid.items():
        fk = str(entry.get("flow_key") or "").strip()
        if not fk:
            continue
        synth_row = {
            "canonical_flow_id": cid,
            "final_flow_key": fk,
            "locked_ref_unit": str(entry.get("ref_unit") or "").strip(),
            "closure_status": f"OVERLAY_{str(entry.get('status') or 'state0_saved').upper()}",
            "_source": "overlay",
        }
        if fk not in catalog_by_key:
            catalog_by_key[fk] = synth_row
        existing_cid_row = catalog_by_cid.get(cid)
        if existing_cid_row is None or str(existing_cid_row.get("final_flow_key") or "").startswith("TO_CREATE_IN_DW"):
            catalog_by_cid[cid] = synth_row

    _ = load_flow_guardrails(ROOT, guardrails_path=guardrails_path)
    banned_prefixes: tuple[str, ...] = ()
    allowed_new_cids, allowed_new_names = set(), set()
    poisoned_flows, poisoned_entities = set(), set()
    excluded_flow_keys, excluded_flow_uuids = set(), set()
    ef31_protected = _parse_ef31(resolved_ef31) if inputs["ef31"]["sha256"] else set()
    ref_flows_by_key = _load_reference_flows(pkg, list(reference_documents_paths or ()) + list(reference_paths or ()))
    forbidden_held_m3_keys, forbidden_held_m3_uuids = set(), set()

    processes = [d for d in datasets if d["kind"] == "process"]
    flows = [d for d in datasets if d["kind"] == "flow"]
    models = [d for d in datasets if d["kind"] == "model"]

    # Local flow map + QRef suppliers/handlers in this package
    local_flows_by_key = {f["key"]: f for f in flows if f.get("key")}
    for handle, body in bodies.items():
        if not handle.startswith("flow/"):
            continue
        fk = handle.split("/", 1)[1].replace("/", "@")
        if fk in local_flows_by_key or fk in ref_flows_by_key:
            continue
        if isinstance(body, dict) and "flowDataSet" in body:
            label = (sources.get(handle) or ["reference"])[0]
            flow_meta = _extract_tidas_flow(body, label)
            if flow_meta.get("key"):
                ref_flows_by_key[flow_meta["key"]] = flow_meta
    resolutions = _resolve_native_exchanges(processes, bodies, sources, ref_flows_by_key, local_flows_by_key, issues)

    if is_flow_only:
        if not flows:
            issues.append({"code": "no-flow-dataset", "path": ".", "detail": "Flow-only package contains zero flow datasets."})
    elif not processes:
        issues.append({"code": "no-process-dataset", "path": ".", "detail": "Package contains zero process datasets."})

    local_qref_keys: set[str] = set()
    for p in processes:
        for ex in p["exchanges"]:
            if ex.get("is_qref") and ex.get("flow_key"):
                local_qref_keys.add(ex["flow_key"])

    # 1. Target QRef match when demand.json binds a locked flow key (or locked canonical unit)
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
    elif canonical_id and canonical_id in catalog_by_cid:
        expected_target_unit = (catalog_by_cid[canonical_id].get("locked_ref_unit") or "").strip()
        if expected_target_unit:
            for p in processes:
                for ex in p["exchanges"]:
                    fk = ex.get("flow_key") or ""
                    if ex.get("is_qref") and fk in local_flows_by_key:
                        local_unit = (local_flows_by_key[fk].get("unit") or "").strip()
                        if local_unit and local_unit != expected_target_unit:
                            issues.append(
                                {
                                    "code": "target-unit-mismatch",
                                    "path": local_flows_by_key[fk]["path"],
                                    "flow_key": fk,
                                    "detail": f"Canonical target '{canonical_id}' expects locked unit '{expected_target_unit}', local flow declares '{local_unit}'.",
                                }
                            )

    # 2. Validate every dataset against EF 3.1 protection
    for ds in datasets:
        if ds["kind"] == "process" and (ds.get("key") or "").strip().lower() in poisoned_entities:
            issues.append(
                {
                    "code": "poisoned-entity-key",
                    "path": ds["path"],
                    "detail": f"Process key {ds['key']} is flagged for poisoned provider cleanup.",
                }
            )
        dt_plural = {
            "process": "processes",
            "flow": "flows",
            "model": "lifecyclemodels",
            "flowproperty": "flowproperties",
            "unitgroup": "unitgroups",
        }.get(ds["kind"], ds["kind"])
        if ds.get("uuid") and ((dt_plural, ds["uuid"]) in ef31_protected or (ds["kind"], ds["uuid"]) in ef31_protected):
            issues.append(
                {
                    "code": "ef31-protected-mutation",
                    "path": ds["path"],
                    "detail": f"Candidate dataset {ds['uuid']} belongs to EF 3.1 protected UUID family.",
                }
            )

    # 2b. Candidate bilingual hygiene & canonical version checks
    hygiene_issue_count = 0
    hygiene_warnings: list[dict[str, Any]] = []
    local_flow_keys_set = set(local_flows_by_key.keys())
    for ds in datasets:
        if ds.get("native") and ds.get("handle") in bodies:
            body_doc = bodies[ds["handle"]]
            if ds["kind"] == "flow":
                fds = body_doc.get("flowDataSet") if isinstance(body_doc, dict) else {}
                dsi = ((fds.get("flowInformation") or {}).get("dataSetInformation") or {}) if isinstance(fds, dict) else {}
                deb = ((fds.get("administrativeInformation") or {}).get("dataEntryBy")) if isinstance(fds, dict) else None
                is_full_flow = isinstance(dsi.get("classificationInformation"), dict) and isinstance(deb, dict)
                if is_flow_only or is_full_flow:
                    flow_res = check_flow_methodology_and_bilingual(body_doc, ds["path"], mode="authoring")
                    hygiene_issues = flow_res["issues"]
                    hygiene_warnings.extend(flow_res["warnings"])
                else:
                    hygiene_issues = check_native_dataset_hygiene(
                        body_doc,
                        ds["path"],
                        local_flow_keys=local_flow_keys_set,
                        advisory_out=hygiene_warnings,
                    )
            else:
                hygiene_issues = check_native_dataset_hygiene(
                    body_doc,
                    ds["path"],
                    local_flow_keys=local_flow_keys_set,
                    advisory_out=hygiene_warnings,
                )
                if ds["kind"] == "source":
                    hygiene_warnings.extend(check_source_citation_waf_warnings(body_doc, ds["path"]))
                elif ds["kind"] == "process":
                    hygiene_warnings.extend(check_process_balance_warnings(body_doc, ds["path"]))
            issues.extend(hygiene_issues)
            hygiene_issue_count += len(hygiene_issues)
        else:
            preds = [ds["predecessor_version"]] if ds.get("predecessor_version") else []
            ver_issues = check_candidate_version(
                ds.get("version") or "",
                ds["path"],
                predecessor_versions=preds,
            )
            issues.extend(ver_issues)
            hygiene_issue_count += len(ver_issues)

    # 3. Validate all Process exchanges
    checked_tech = 0
    checked_elem = 0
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
            fk = ex.get("flow_key") or ""
            fk_lower = fk.lower()
            uid = _extract_uuid(fk)
            ftype = (ex.get("flow_type") or "").lower()
            local_ftype = (local_flows_by_key.get(fk, {}).get("flow_type") or "").lower()
            ref_flow = ref_flows_by_key.get(fk)
            ref_ftype = (ref_flow.get("flow_type") or "").lower() if ref_flow else ""
            if "elementary" in ftype or "elementary" in local_ftype or "elementary" in ref_ftype:
                checked_elem += 1
                direction = (ex.get("direction") or "").strip().casefold()
                class_path = (
                    (ref_flow.get("classification_path") if ref_flow else "")
                    or (local_flows_by_key.get(fk, {}).get("classification_path") if fk in local_flows_by_key else "")
                    or ""
                )
                if direction == "input" and _is_elementary_emission_compartment(class_path):
                    issues.append(
                        {
                            "code": "elementary-emission-as-input",
                            "path": p["path"],
                            "exchange_path": ex.get("path"),
                            "flow_key": fk,
                            "detail": f"Emission elementary flow '{fk}' ({class_path}) cannot appear on an Input exchange.",
                        }
                    )
                expected_unit = (
                    ex.get("reference_unit")
                    or (ref_flow.get("unit") if ref_flow else "")
                    or (catalog_by_key[fk].get("locked_ref_unit") if fk in catalog_by_key else "")
                    or ""
                ).strip()
                actual_unit = (ex.get("unit") or "").strip()
                if expected_unit and actual_unit:
                    _check_unit(p, ex, expected_unit, actual_unit, issues)
                continue
            if fk_lower in excluded_flow_keys or (uid and uid in excluded_flow_uuids):
                checked_tech += 1
                issues.append(
                    {
                        "code": "excluded-non-physical-flow",
                        "path": p["path"],
                        "exchange_path": ex.get("path"),
                        "flow_key": fk,
                        "detail": f"Flow '{fk}' is excluded by 01b non-physical cut-off exclusions.",
                    }
                )
                continue
            if uid.startswith(banned_prefixes):
                checked_tech += 1
                issues.append(
                    {
                        "code": "banned-generic-waste-sink",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Prohibited generic waste sink reference: {fk}.",
                    }
                )
                continue
            if fk_lower in forbidden_held_m3_keys or (uid and uid in forbidden_held_m3_uuids):
                checked_tech += 1
                issues.append(
                    {
                        "code": "forbidden-held-m3-flow",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Legacy HELD_M3 flow '{fk}' is prohibited (m3/kg mixed consumers); use the clean replacement kg Flow.",
                    }
                )
                continue
            if fk_lower in poisoned_flows:
                checked_tech += 1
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
                checked_tech += 1
                expected_unit = (catalog_by_key[fk].get("locked_ref_unit") or "").strip()
                actual_unit = (
                    ex.get("unit")
                    or (ref_flow.get("unit") if ref_flow else "")
                    or (local_flows_by_key[fk].get("unit") if fk in local_flows_by_key else "")
                    or ""
                )
                _check_unit(p, ex, expected_unit, actual_unit, issues)
            elif fk in local_flows_by_key and (
                fk in local_qref_keys
                or _is_declared_open_boundary_flow(pkg, demand_meta, fk, bodies.get(local_flows_by_key[fk].get("handle", "")))
            ):
                checked_tech += 1
                local_flow = local_flows_by_key[fk]
                expected_unit = (ex.get("reference_unit") or local_flow.get("unit") or "").strip()
                _check_unit(p, ex, expected_unit, ex.get("unit") or "", issues)
            elif (
                not strict_catalog_mode
                and ref_flow is not None
                and ref_ftype in ("product flow", "waste flow")
            ):
                checked_tech += 1
                expected_unit = (ex.get("reference_unit") or ref_flow.get("unit") or "").strip()
                _check_unit(p, ex, expected_unit, ex.get("unit") or "", issues)
            elif ref_flow is None and uid and ("flows", uid) in ef31_protected:
                checked_elem += 1
                continue
            else:
                checked_tech += 1
                detail = (
                    f"Exchange flow '{fk}' is neither resolved via reference catalog/documents nor self-closed inside this package."
                )
                issues.append(
                    {
                        "code": "unresolved-tech-exchange",
                        "path": p["path"],
                        "exchange_path": ex.get("path"),
                        "flow_key": fk,
                        "detail": detail,
                    }
                )

    # 4. Conditional Net-new Flow closure check (NET_NEW_GAP):
    #    - Open external boundary input/output/cutoff flows are ALLOWED without a package QRef supplier/treatment Process.
    #    - Declared or unflagged internal_bridge flows without a producer/consumer pair are BLOCKED (`unclosed-new-flow`).
    consumed_or_supplied_in_pkg: set[str] = set()
    for p in processes:
        for ex in p["exchanges"]:
            if not ex.get("is_qref") and ex.get("flow_key"):
                consumed_or_supplied_in_pkg.add(ex["flow_key"])

    manifest_info = _load_boundary_manifest(pkg)
    for fk, fobj in local_flows_by_key.items():
        if fobj.get("flow_type") == "Elementary flow":
            issues.append({"code": "elementary-flow-candidate", "path": fobj["path"], "flow_key": fk})
            continue
        if is_flow_only:
            continue
        if fk in catalog_by_key:
            continue
        flow_body = bodies.get(fobj.get("handle", ""))
        is_internal_bridge = _is_declared_internal_bridge(demand_meta, manifest_info, fk, flow_body)
        is_open_boundary = (not is_internal_bridge) and _is_declared_open_boundary_flow(
            pkg, demand_meta, fk, flow_body, manifest_info=manifest_info
        )
        if is_open_boundary:
            continue
        has_qref_owner = fk in local_qref_keys
        is_self_closed_internal = has_qref_owner and (fk in consumed_or_supplied_in_pkg)
        if is_internal_bridge:
            if not is_self_closed_internal:
                issues.append(
                    {
                        "code": "unclosed-new-flow",
                        "path": fobj["path"],
                        "flow_key": fk,
                        "declared_role": "internal_bridge",
                        "detail": f"Internal bridge flow {fk} lacks both a QRef producer/treatment process and an internal consumer/supplier pair (NET_NEW_GAP != 0).",
                    }
                )
        elif not has_qref_owner:
            issues.append(
                {
                    "code": "unclosed-new-flow",
                    "path": fobj["path"],
                    "flow_key": fk,
                    "detail": f"New flow {fk} lacks a QRef supplier/treatment process in the same package (NET_NEW_GAP != 0).",
                }
            )

    # 5. Model & Resulting Process lineage check
    model_keys = {m["key"] for m in models} | {
        handle.split("/", 1)[1].replace("/", "@") for handle in bodies if handle.startswith("lifecyclemodel/")
    }
    candidate_paths = {p["key"]: p["path"] for p in processes}
    process_handles = {
        handle.split("/", 1)[1].replace("/", "@"): handle for handle in bodies if handle.startswith("process/")
    }
    process_keys = candidate_paths.keys() | process_handles.keys()
    # Process lineage metadata is checked below. The result map comes from the Models' declarations.
    resulting: dict[str, list[str]] = {}
    for m in models:
        for index, pref in enumerate(m.get("process_refs") or []):
            is_poisoned_pref = (pref or "").strip().lower() in poisoned_entities
            if is_poisoned_pref or pref not in process_keys:
                issues.append(
                    {
                        "code": "poisoned-model-member" if is_poisoned_pref else "unresolved-model-member",
                        "path": m["path"],
                        "member_index": index,
                        "process_key": pref,
                    }
                )
        for pref in m.get("result_refs", []):
            is_poisoned_pref = (pref or "").strip().lower() in poisoned_entities
            if not pref or pref not in process_keys or is_poisoned_pref:
                issues.append({"code": "unresolved-resulting-process", "path": m["path"], "process_key": pref})
            else:
                model_claims = resulting.setdefault(pref, [])
                if m["key"] not in model_claims:
                    model_claims.append(m["key"])
    for process_key in dict.fromkeys((*candidate_paths, *resulting)):
        associated = resulting.get(process_key, [])
        path = candidate_paths.get(process_key)
        details = {}
        if path is None:
            path = sources[process_handles[process_key]][0]
            details["process_key"] = process_key
        if len(associated) > 1:
            issues.append({"code": "ambiguous-model-lineage", "path": path, "model_keys": associated, **details})
        expected = associated or model_keys
        owners = process_owners.get(process_key, {})
        versioned_owners = {model_id for model_id, version in owners if version}
        for (model_id, version), owner_path in sorted(owners.items()):
            if not version and model_id in versioned_owners:
                continue
            model_key = _flow_key(model_id, version)
            if model_key in expected or (not version and any(key.partition("@")[0] == model_id for key in expected)):
                continue
            issues.append({"code": "model-lineage-mismatch", "path": owner_path, "model_key": model_key, **details})
    for entry, exchange in zip(resolutions, (e for p in processes if p.get("native") for e in p["exchanges"])):
        if "conversion" in exchange:
            entry["conversion"] = exchange["conversion"]

    return {
        "schema": SCHEMA,
        "ok": not issues,
        "verification_kind": "flow" if is_flow_only else "matrix",
        "package": str(pkg),
        "matrix_inputs": inputs,
        "candidate_identities": [{"kind": d["kind"], "key": d["key"], "path": d["path"]} for d in datasets],
        "exchange_resolutions": resolutions,
        "resulting_processes": resulting,
        "summary": {
            "processes": len(processes),
            "flows": len(flows),
            "models": len(models),
            "overlay_flows_loaded": len(overlay_by_cid),
            "reference_flows_loaded": len(ref_flows_by_key),
            "checked_tech_exchanges": checked_tech,
            "checked_elementary_exchanges": checked_elem,
            "hygiene_issues": hygiene_issue_count,
            "hygiene_warnings": len(hygiene_warnings),
            "issue_count": len(issues),
        },
        "warnings": hygiene_warnings,
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_dir", type=Path, help="Run/package directory (e.g. workspace/runs/P2-W1-001)")
    parser.add_argument("--catalog", type=Path, help="Override 01_final_locked_flow_catalog_v2.csv path")
    parser.add_argument("--exclusions", type=Path, help="Override 01b_non_physical_cutoff_exclusions.csv path")
    parser.add_argument("--new-flows", type=Path, help="Override 06_new_flows_to_create_in_dw.csv path")
    parser.add_argument("--poisoned", type=Path, help="Override 05_console_t3_unit_convert_and_poisoned_cleanup.csv path")
    parser.add_argument("--ef31", type=Path, help="Override effective-protected-uuid-families.csv(.gz) path")
    parser.add_argument("--manifest", type=Path, help="Local matrix input versions and expected SHA-256 values")
    parser.add_argument("--guardrails", type=Path, help="Override .control/flow-guardrails.json path")
    parser.add_argument(
        "--candidate",
        type=Path,
        action="append",
        default=None,
        help="Explicit candidate JSON path(s) to check instead of scanning subdirectories (repeatable)",
    )
    parser.add_argument(
        "--references",
        type=Path,
        action="append",
        default=[],
        help="Read-only reference body, rows file or directory (repeatable)",
    )
    parser.add_argument(
        "--reference-documents",
        action="append",
        type=Path,
        default=None,
        help="Read-only reference Flow JSON file or directory (repeatable; e.g. reference-documents.json or ref-flows/)",
    )
    parser.add_argument("--overlay", type=Path, help=f"Override {DEFAULT_OVERLAY_REL} path")
    parser.add_argument(
        "--flow-only",
        action="store_true",
        help="Validate standalone Flow package(s) without requiring a Process dataset.",
    )
    parser.add_argument("--json", action="store_true", help="Accepted for compatibility (output is always JSON)")
    args = parser.parse_args(argv)
    try:
        report = check_package_closure(
            args.package_dir,
            catalog_path=args.catalog,
            exclusions_path=args.exclusions,
            new_flows_path=args.new_flows,
            poisoned_path=args.poisoned,
            ef31_path=args.ef31,
            manifest_path=args.manifest,
            guardrails_path=args.guardrails,
            candidate_paths=args.candidate,
            reference_paths=tuple(args.references),
            reference_documents_paths=args.reference_documents,
            overlay_path=args.overlay,
            flow_only=args.flow_only,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"schema": SCHEMA, "ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

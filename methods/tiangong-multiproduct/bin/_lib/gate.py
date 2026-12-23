#!/usr/bin/env python3
"""Deterministic admission gate for candidate TIDAS JSON packages in <run_dir>/work/."""
import argparse
import csv
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from hashlib import sha256


def sha256_file(path):
    digest = sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(65536):
            digest.update(chunk)
    return digest.hexdigest()

_BIN = Path(__file__).resolve().parent
ROOT = _BIN.parent.parent if _BIN.name == "_lib" else _BIN.parent
KIND_ROOTS = {
    "sourceDataSet": ("source", "sourceInformation"),
    "flowDataSet": ("flow", "flowInformation"),
    "processDataSet": ("process", "processInformation"),
    "lifeCycleModelDataSet": ("model", "lifeCycleModelInformation"),
    "contactDataSet": ("contact", "contactInformation"),
}
BANNED_DB_PATTERNS = (re.compile(r"\belcd\b", re.I), re.compile(r"gabi database", re.I), re.compile(r"sphera managed lca", re.I))
VERSION = re.compile(r"\d{2}\.\d{2}\.\d{3}")


def write_atomic_json(path, payload):
    path = Path(path)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
        json.dump(payload, tmp, ensure_ascii=False, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def discover_datasets(run_dir):
    work = Path(run_dir).resolve() / "work"
    if work.is_symlink():
        raise ValueError("Symlinked work directory")
    items = []
    for path in sorted(work.rglob("*.json")) if work.is_dir() else []:
        if path.is_symlink():
            raise ValueError(f"Symlinked dataset: {path.name}")
        if path.name.endswith(".request.json") or path.name == "evidence-anchors.json":
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            continue
        for root_key, (kind, info_key) in KIND_ROOTS.items():
            if root_key not in doc:
                continue
            body = doc.get(root_key)
            uid, ver = _identity(body, info_key)
            items.append({"kind": kind, "root_key": root_key, "uuid": uid, "version": ver, "path": path, "content": doc})
            break
    return items


def _identity(body, info_key):
    uid = body[info_key]["dataSetInformation"]["common:UUID"]
    ver = body["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"]
    if not isinstance(uid, str) or not uid.strip() or not isinstance(ver, str):
        raise ValueError("Invalid dataset UUID or version")
    return uid, ver


def _uid(value):
    return str(value or "").strip().lower()


def _walk_refs(node):
    if isinstance(node, list):
        for child in node:
            yield from _walk_refs(child)
    elif isinstance(node, dict):
        if "@refObjectId" in node:
            yield node
        for child in node.values():
            yield from _walk_refs(child)


def _texts(node):
    return [str(item.get("#text") or "") if isinstance(item, dict) else str(item) for item in _as_list(node)]


def _load_ef31(root):
    gz = root / ".control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz"
    if not gz.is_file():
        return set()
    with gzip.open(gz, "rt", encoding="utf-8-sig") as handle:
        return {_uid(row["uuid"]) for row in csv.DictReader(handle) if row.get("uuid")}


def _load_catalog(root, explicit):
    path = Path(explicit) if explicit else root / "workspace/frozen-flow-catalog.json"
    if path.is_symlink():
        raise ValueError("Symlinked Flow catalog")
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("flows", data) if isinstance(data, dict) else data
    if isinstance(rows, dict):
        return {_uid(k) for k in rows}
    return {_uid(r.get("uuid") or r.get("flow_uuid") if isinstance(r, dict) else r) for r in rows}


def _guard_sets(root):
    p = root / ".control/flow-guardrails.json"
    g = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    blocked = {_uid(u) for u in g.get("banned_generic_waste_uuids", [])}
    for group, fields in (("forbidden_held_m3_flows", ("flow_key", "uuid")),
                          ("excluded_flows", ("flow_key", "final_flow_key", "uuid")),
                          ("poisoned_providers", ("entity_key", "from_key"))):
        for entry in g.get(group, []):
            if isinstance(entry, str):
                blocked.add(_uid(entry))
            else:
                blocked.update(_uid(entry[k]) for k in fields if entry.get(k))
    return blocked, tuple(_uid(p) for p in g.get("banned_generic_waste_prefixes", []))


def _is_guarded(uid, ver, sets):
    blocked, prefixes = sets
    return uid in blocked or uid.startswith(prefixes) or f"{uid}@{ver}" in blocked


def _as_list(value):
    return value if isinstance(value, list) else [value] if value is not None else []


def _qrefs(info):
    values = info.get("quantitativeReference", {}).get("referenceToReferenceFlow")
    return {str(v) for v in _as_list(values)}


def _cli_check(proc, strict=False, require_flows=False, full=None):
    """Keep the CLI envelope intact and inspect coverage as well as process exit."""
    try:
        payload = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return False, {"returncode": proc.returncode, "error": "CLI response is not valid JSON"}
    if not isinstance(payload, dict):
        return False, {"returncode": proc.returncode, "error": "CLI response is not an object"}
    data = payload.get("data")
    validation = data.get("validation") if isinstance(data, dict) else None
    if not isinstance(validation, dict):
        return False, {"returncode": proc.returncode, "result": payload}
    diagnostic = {"returncode": proc.returncode, "result": payload}
    # The CLI can truncate the *preview* even for successful validation.
    completeness = payload.get("completeness") or {}
    if not isinstance(completeness, dict):
        return False, diagnostic
    if completeness.get("truncated"):
        if not isinstance(full, dict) or any(full.get(k) != validation.get(k) for k in
                                            ("id", "version", "type", "status", "issue_count", "payload_sha256")):
            diagnostic["error"] = "Missing or inconsistent complete CLI result"
            return False, diagnostic
        diagnostic["complete_validation"] = full
        validation = full
    layers = validation.get("validation_layers") or {}
    if not isinstance(layers, dict):
        return False, {"returncode": proc.returncode, "result": payload}
    ok = (proc.returncode == 0 and payload.get("status") == "completed"
          and validation.get("status") == "passed" and not payload.get("error"))
    # issue_count can exceed the displayed issue preview. Never infer passing from [] alone.
    for block in [validation, *layers.values()]:
        if isinstance(block, dict) and (block.get("status") in ("failed", "incomplete", "unresolved")
                                       or block.get("issue_count", 0) != 0):
            ok = False
    if strict:
        if validation.get("complete") is False or not layers or any(
                not isinstance(v, dict) or v.get("status") != "passed" for v in layers.values()):
            ok = False
        names = validation.get("flow_reference_names")
        if require_flows and (not isinstance(names, dict) or names.get("status") != "passed"
                              or names.get("complete") is False or names.get("issue_count", 0) != 0):
            ok = False
    if completeness.get("complete") is False:
        ok = False
    if payload.get("outcome") in ("validation_failed", "incomplete", "validation_incomplete"):
        ok = False
    return ok, diagnostic


def _flow_context(path, datasets):
    """Use the same exact Flow documents locally and in process validate."""
    raw = {"documents": []}
    if path:
        if path.is_symlink():
            raise ValueError("Symlinked reference documents")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("documents"), list):
            raise ValueError("documents must be an array")
    staged = [d["content"] for d in datasets if d["kind"] == "flow"]
    flows, docs = {}, []
    for doc in raw["documents"] + staged:
        if isinstance(doc, dict) and "flowDataSet" in doc:
            uid, version = _identity(doc["flowDataSet"], "flowInformation")
            key = (_uid(uid), version)
            if key in flows:
                if flows[key] != doc:
                    raise ValueError(f"Conflicting Flow documents: {uid}@{version}")
                continue
            flows[key] = doc
        docs.append(doc)
    merged = {**raw, "documents": docs} if docs != raw["documents"] else None
    return set(flows), merged


def _strict_checks(run_dir, datasets, anchors, exact_flows, issues):
    """Check local evidence links and declared targets, without choosing scientific values."""
    def issue(code, path, detail):
        issues.append({"code": code, "path": str(path), "detail": detail})

    processes = [ds for ds in datasets if ds["kind"] == "process"]
    used = set()
    for ds in processes:
        body, path = ds["content"][ds["root_key"]], ds["path"]
        for ex in _as_list(body.get("exchanges", {}).get("exchange")):
            xid = str(ex.get("@dataSetInternalID", ""))
            reference = ex.get("referenceToFlowDataSet") or {}
            selected = (_uid(reference.get("@refObjectId")), reference.get("@version"))
            if selected not in exact_flows:
                issue("EXACT_FLOW_CONTEXT_MISSING", path, f"Exchange {xid}: missing exact Flow {selected}")
            links = {(_uid(ref["@refObjectId"]), ref.get("@version", ""))
                     for ref in _walk_refs(ex.get("referencesToDataSource"))}
            if not links:
                issue("EXCHANGE_SOURCE_MISSING", path, f"Exchange {xid}: no source reference")
            matches = [a for a in anchors if str(a.get("exchange_id", "")) == xid
                       and (_uid(a.get("process_uuid")) == _uid(ds["uuid"]) or
                            (not a.get("process_uuid") and len(processes) == 1))]
            supported = set()
            for anchor in matches:
                used.add(id(anchor))
                aid, ver = _uid(anchor.get("source_uuid")), anchor.get("source_version")
                supported.update((uid, version) for uid, version in links if uid == aid and (not ver or version == ver))
            if not matches or not supported:
                issue("EXCHANGE_ANCHOR_MISSING", path, f"Exchange {xid}: no matching source-bound anchor")
            elif supported != links:
                issue("EXCHANGE_SOURCE_UNANCHORED", path, f"Exchange {xid}: source references without anchors")
    for anchor in anchors:
        if "exchange_id" in anchor and id(anchor) not in used:
            issue("ANCHOR_EXCHANGE_UNRESOLVED", run_dir, "Anchor does not identify an exchange and its Process")

    task_path = run_dir / "task.json"
    if task_path.is_symlink():
        issue("TASK_TARGET_INVALID", task_path, "Symlinked task.json")
        return
    if not task_path.is_file():
        return
    try:
        task = json.loads(task_path.read_text(encoding="utf-8"))
        targets = (task.get("raw") or {}).get("目标流明细", task.get("target_flows", []))
        if isinstance(targets, str):
            targets = json.loads(targets)
        if not isinstance(targets, list):
            raise ValueError("target Flows must be an array")
        expected = {(_uid(t["uuid"]), t["version"], t.get("方向", t.get("direction"))) for t in targets}
        seen = set()
        for ds in processes:
            body = ds["content"][ds["root_key"]]
            qrefs = _qrefs(body["processInformation"])
            selected = set()
            for ex in _as_list(body.get("exchanges", {}).get("exchange")):
                ref = ex.get("referenceToFlowDataSet") or {}
                identity = (_uid(ref.get("@refObjectId")), ref.get("@version"), ex.get("exchangeDirection"))
                seen.add(identity)
                if str(ex.get("@dataSetInternalID")) in qrefs:
                    selected.add(identity)
            if expected and (not selected or not selected.issubset(expected)):
                issue("TARGET_QREF_MISMATCH", ds["path"], "Quantitative reference differs from the selected task target")
        if processes and not expected.issubset(seen):
            issue("TARGET_FLOW_MISSING", task_path, "Candidate package omits a declared target Flow/version/direction")
    except (OSError, ValueError, KeyError, TypeError) as error:
        issue("TASK_TARGET_INVALID", task_path, str(error))


def run_gate(run_dir, *, root=ROOT, reference_documents=None, flow_catalog=None, offline=False, strict=False):
    if Path(run_dir).is_symlink():
        raise ValueError("Symlinked task directory")
    run_dir, root = Path(run_dir).resolve(), Path(root).resolve()
    refs = Path(reference_documents).absolute() if reference_documents else None
    issues, diagnostics = [], []
    try:
        datasets = discover_datasets(run_dir)
    except (OSError, ValueError, TypeError, KeyError) as error:
        datasets = []
        issues.append({"code": "DATASET_READ_FAILED", "path": str(run_dir / "work"), "detail": str(error)})
    if not datasets:
        issues.append({"code": "NO_DATASETS", "path": str(run_dir / "work"), "detail": "No TIDAS JSON datasets found under work/."})
    ef31, gsets = _load_ef31(root), _guard_sets(root)
    try:
        frozen_flows = _load_catalog(root, flow_catalog)
    except (OSError, ValueError, TypeError) as error:
        frozen_flows = set()
        issues.append({"code": "FLOW_CATALOG_INVALID", "path": str(flow_catalog), "detail": str(error)})
    try:
        exact_flows, merged = _flow_context(refs, datasets)
    except (OSError, ValueError, TypeError, KeyError) as error:
        issues.append({"code": "REFERENCE_CONTEXT_INVALID", "path": str(refs or run_dir), "detail": str(error)})
        exact_flows, merged, refs = set(), None, None
    defined, seen = {}, set()
    for ds in datasets:
        uid = _uid(ds["uuid"])
        identity = (ds["kind"], uid, ds["version"])
        if identity in seen:
            issues.append({"code": "DUPLICATE_DATASET_IDENTITY", "path": str(ds["path"]), "detail": str(identity)})
        seen.add(identity)
        defined.setdefault(uid, set()).add(ds["version"])
    defined_processes = {_uid(d["uuid"]) for d in datasets if d["kind"] == "process"}

    for ds in datasets:
        uid, ver, kind, path = _uid(ds["uuid"]), ds["version"], ds["kind"], str(ds["path"])
        body = ds["content"][ds["root_key"]]
        if uid in ef31:
            issues.append({"code": "EF31_PROTECTED_UUID", "path": path, "detail": f"Protected EF 3.1 UUID: {uid}"})
        if not VERSION.fullmatch(ver) or ver.startswith("00."):
            issues.append({"code": "INVALID_VERSION", "path": path, "detail": f"Invalid initial/format version: {ver!r}"})
        if _is_guarded(uid, ver, gsets):
            issues.append({"code": "GUARDRAIL_BLOCKED", "path": path, "detail": f"Dataset violates flow-guardrails.json: {uid}@{ver}"})
        if kind == "flow" and (strict or frozen_flows is not None) and uid not in (frozen_flows or set()):
            issues.append({"code": "UNFROZEN_SHARED_FLOW", "path": path, "detail": f"Flow {uid} missing from frozen-flow-catalog.json"})
        src_blob = json.dumps([body.get("modellingAndValidation", {}).get("dataSourcesTreatmentAndRepresentativeness"), body.get("sourceInformation"), body.get("administrativeInformation", {}).get("publicationAndOwnership", {}).get("common:copyright")], ensure_ascii=False)
        if any(pat.search(src_blob) for pat in BANNED_DB_PATTERNS):
            issues.append({"code": "BANNED_SOURCE_DB", "path": path, "detail": "Restricted database source reference (ELCD/GaBi/Sphera)."})
        if kind == "process":
            info = body.get("processInformation", {})
            parts = _texts(info.get("dataSetInformation", {}).get("name", {}).get("baseName")) + _texts(info.get("dataSetInformation", {}).get("name", {}).get("mixAndLocationTypes"))
            if ver == "01.01.000" and any(re.search(r"(^market\s+(for|group for)\b|市场组合)", p.strip(), re.I) for p in parts):
                issues.append({"code": "PREGENERATED_MARKET", "path": path, "detail": f"Disallowed composite Market process: {' | '.join(parts)}"})
            ex_list = _as_list(body.get("exchanges", {}).get("exchange"))
            qrefs = _qrefs(info)
            tds = body.get("modellingAndValidation", {}).get("LCIMethodAndAllocation", {}).get("typeOfDataSet", "")
            non_ref = [e for e in ex_list if isinstance(e, dict) and str(e.get("@dataSetInternalID", "")) not in qrefs]
            if tds == "LCI result" or not any(e.get("exchangeDirection") == "Input" for e in non_ref):
                issues.append({"code": "SINGLE_GHG_PSEUDO", "path": path, "detail": "Process lacks physical material/energy input inventory or is an LCI result."})
        pub = body["administrativeInformation"]["publicationAndOwnership"]
        predecessors = _as_list(pub.get("common:referenceToPrecedingDataSetVersion"))
        for prev in predecessors:
            if (not isinstance(prev, dict) or _uid(prev.get("@refObjectId")) != uid
                    or not VERSION.fullmatch(str(prev.get("@version"))) or prev["@version"] >= ver):
                issues.append({"code": "INVALID_PREDECESSOR", "path": path, "detail": f"Expected earlier version of {uid}@{ver}"})
        for ref in _walk_refs(ds["content"]):
            ref_uid, ref_ver = _uid(ref["@refObjectId"]), str(ref.get("@version", ""))
            if _is_guarded(ref_uid, ref_ver, gsets):
                issues.append({"code": "GUARDRAIL_REF_BLOCKED", "path": path, "detail": f"Reference blocked by guardrails: {ref_uid}@{ref_ver}"})
            if any(ref is prev for prev in predecessors):
                continue
            if ref_uid in defined and ref_ver and ref_ver not in defined[ref_uid]:
                issues.append({"code": "PACKAGE_VERSION_MISMATCH", "path": path, "detail": f"Reference {ref_uid}@{ref_ver} != package {sorted(defined[ref_uid])}"})
        if kind == "model":
            results = body["lifeCycleModelInformation"].get("quantitativeReference", {}).get("referenceToResultingProcess")
            for result in _as_list(results):
                rp = _uid(result.get("@refObjectId")) if isinstance(result, dict) else ""
                if rp not in defined_processes:
                    issues.append({"code": "MODEL_PROCESS_MISSING", "path": path, "detail": f"Resulting Process {rp} missing in work/."})
        if not offline:
            lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
            cmd = [lca_bin, "dataset", kind, "validate", "--input", path, "--json"]
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    if kind == "process" and (merged or refs):
                        ref_path = refs
                        if merged:
                            ref_path = Path(tmp) / "references.json"
                            ref_path.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
                        cmd.extend(["--reference-documents", str(ref_path)])
                    full = Path(tmp) / "validation.json"
                    proc = subprocess.run([*cmd, "--output", str(full)], cwd=root, capture_output=True, text=True, timeout=60)
                    result = json.loads(full.read_text()) if full.is_file() else None
                    ok, diagnostic = _cli_check(proc, strict=strict, require_flows=kind == "process", full=result)
                diagnostics.append({"path": path, **diagnostic})
            except (OSError, subprocess.SubprocessError, ValueError, AttributeError) as error:
                ok = False
                diagnostic = {"error": str(error)}
                diagnostics.append({"path": path, **diagnostic})
            if not ok:
                payload = diagnostic.get("result") or {}
                issues.append({"code": "CLI_VALIDATE_FAILED", "path": path,
                               "detail": diagnostic.get("error") or payload.get("summary") or "validate failed"})
    if strict and offline:
        issues.append({"code": "CLI_UNCHECKED", "path": str(run_dir), "detail": "Strict admission requires CLI validation"})

    anchors_path = next((p for p in (run_dir / "evidence-anchors.json", run_dir / "work/evidence-anchors.json") if p.is_symlink() or p.is_file()), None)
    anchors = []
    if anchors_path:
        try:
            if anchors_path.is_symlink() or anchors_path.parent.is_symlink():
                raise ValueError("Symlinked evidence anchors")
            raw = json.loads(anchors_path.read_text(encoding="utf-8"))
            anchors = raw.get("anchors", []) if isinstance(raw, dict) else raw
            if not isinstance(anchors, list) or any(not isinstance(a, dict) for a in anchors):
                raise ValueError("anchors must be an array of objects")
        except (OSError, ValueError, TypeError) as error:
            anchors = []
            issues.append({"code": "ANCHORS_INVALID", "path": str(anchors_path), "detail": str(error)})
        for entry in anchors:
            rel, want = entry.get("source_relpath", ""), str(entry.get("source_sha256", "")).lower()
            target = (run_dir / rel).resolve() if isinstance(rel, str) and "\x00" not in rel else run_dir
            if (not isinstance(rel, str) or not rel or not re.fullmatch(r"[0-9a-f]{64}", want)
                    or not target.is_relative_to(run_dir) or not target.is_file() or (run_dir / rel).is_symlink()
                    or sha256_file(target) != want):
                issues.append({"code": "ANCHOR_SHA_MISMATCH", "path": str(anchors_path), "detail": f"Missing or hash-mismatched source: {rel}"})
    if strict:
        if datasets and not any(ds["kind"] in ("process", "model") for ds in datasets):
            issues.append({"code": "PROCESS_MISSING", "path": str(run_dir / "work"),
                           "detail": "Support datasets alone do not constitute a Process delivery"})
        try:
            _strict_checks(run_dir, datasets, anchors, exact_flows, issues)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            issues.append({"code": "STRICT_CONTEXT_INVALID", "path": str(run_dir), "detail": str(error)})

    report = {"ok": not issues, "issues": issues, "checks": {"offline": offline, "strict": strict, "dataset_count": len(datasets)}, "cli_diagnostics": diagnostics, "datasets": [{"kind": d["kind"], "uuid": d["uuid"], "version": d["version"], "path": str(d["path"])} for d in datasets]}
    write_atomic_json(run_dir / "gate-report.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir")
    parser.add_argument("--reference-documents")
    parser.add_argument("--flow-catalog")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = run_gate(args.run_dir, reference_documents=args.reference_documents, flow_catalog=args.flow_catalog, offline=args.offline, strict=args.strict)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

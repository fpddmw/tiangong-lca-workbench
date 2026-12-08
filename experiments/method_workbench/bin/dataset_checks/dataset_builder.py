"""Evidence-supplied Process/Source construction with unchanged hygiene checks.

sdk_runner contract: (canonical_document, *, dataset_type) -> canonical_document.
Default SDK bridge resolves the SDK bundled with the configured CLI, like
flow_tool; no dependency installation or remote dataset writes take place.
"""
import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import subprocess
from uuid import UUID, NAMESPACE_URL, uuid5

from cli_guard import content_digest
from dataset_checks.content_hygiene import (check_native_dataset_hygiene,
    check_process_balance_warnings, check_source_citation_waf_warnings)
from env_run import load_runtime_config
from execution_lease import atomic_json
from safe_diagnostics import safe_text

ROOT = Path(__file__).resolve().parents[2]
_NAMES = ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "functionalUnitFlowProperties")


def _localized(value, field):
    if isinstance(value, dict) and "#text" not in value:
        nodes = [{"@xml:lang": lang, "#text": text} for lang, text in sorted(value.items())]
    else:
        nodes = deepcopy(value if isinstance(value, list) else [value])
    if not nodes or any(not isinstance(n, dict) or not isinstance(n.get("#text"), str)
                        or not n["#text"].strip() or not isinstance(n.get("@xml:lang"), str) for n in nodes):
        raise ValueError(field + " requires bilingual text (en/zh or canonical language nodes)")
    languages = [n["@xml:lang"] for n in nodes]
    if len(set(languages)) != len(languages) or not {"en", "zh"} <= set(languages):
        raise ValueError(field + " requires distinct en and zh translations")
    return sorted(nodes, key=lambda n: n["@xml:lang"])


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except ValueError as exc:
        raise ValueError("Dataset/reference UUID must be a valid UUID") from exc


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}\.\d{2}\.\d{3}", value) or tuple(map(int, value.split("."))) < (1, 0, 0):
        raise ValueError("Dataset version must be >= 01.00.000 in NN.NN.NNN format")
    return value


def _exchange(raw, index):
    row = deepcopy(raw)
    if not isinstance(row, dict):
        raise ValueError("Exchange must be an object")
    if "flow_uuid" in row:
        uid = _uuid(row.pop("flow_uuid"))
        version = _version(row.pop("flow_version", "01.01.000"))
        ref = {"@type": "flow data set", "@refObjectId": uid, "@version": version,
               "@uri": f"../flows/{uid}_{version}.xml"}
        if "name" in row:
            ref["common:shortDescription"] = _localized(row.pop("name"), "exchange name")
        row["referenceToFlowDataSet"] = ref
    for src, dst in (("amount", "meanAmount"), ("direction", "exchangeDirection"), ("id", "@dataSetInternalID")):
        if src in row:
            row[dst] = row.pop(src)
    row["@dataSetInternalID"] = str(row.get("@dataSetInternalID", index))
    direction = str(row.get("exchangeDirection", "")).casefold()
    if direction not in ("input", "output"):
        raise ValueError("Exchange direction must be Input or Output")
    row["exchangeDirection"] = direction.title()
    for key in ("meanAmount", "resultingAmount"):
        if key in row:
            if isinstance(row[key], bool) or not math.isfinite(float(row[key])):
                raise ValueError("Exchange amounts must be finite numbers")
            row[key] = str(row[key])
    if "meanAmount" not in row:
        raise ValueError("Exchange requires meanAmount")
    ref = row.get("referenceToFlowDataSet")
    if not isinstance(ref, dict):
        raise ValueError("Exchange requires a Flow reference")
    ref["@refObjectId"] = _uuid(ref.get("@refObjectId"))
    if "generalComment" in row:
        row["generalComment"] = _localized(row["generalComment"], "exchange generalComment")
    return row


def _validate_document(doc, kind):
    if not isinstance(doc, dict) or not isinstance(doc.get(kind + "DataSet"), dict):
        raise ValueError("SDK/build output requires canonical " + kind + "DataSet")
    if any(key in doc for key in ("processDataSet", "sourceDataSet", "flowDataSet") if key != kind + "DataSet"):
        raise ValueError("Expected exactly one canonical dataset root")
    body = doc[kind + "DataSet"]
    try:
        info = body[kind + "Information"]
        dsi = info["dataSetInformation"]
        _uuid(dsi["common:UUID"])
        _version(body["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"])
        if kind == "process":
            _localized(dsi["name"]["baseName"], "baseName")
            for key in _NAMES[1:]:
                if key in dsi["name"]:
                    _localized(dsi["name"][key], key)
            exchanges = body["exchanges"]["exchange"]
            exchanges = exchanges if isinstance(exchanges, list) else [exchanges]
            ids = [str(e["@dataSetInternalID"]) for e in exchanges]
            if len(ids) != len(set(ids)):
                raise ValueError("Exchange internal IDs must be unique")
            for i, row in enumerate(exchanges):
                _exchange(row, i)
            qref = info["quantitativeReference"]
            refs = qref.get("referenceToReferenceFlow")
            refs = refs if isinstance(refs, list) else [refs]
            if not refs or any(str(r) not in ids for r in refs):
                raise ValueError("Quantitative reference must identify existing exchanges")
            if "functionalUnitOrOther" in qref:
                _localized(qref["functionalUnitOrOther"], "functionalUnitOrOther")
        else:
            _localized(dsi["common:shortName"], "shortName")
            if not _citation(dsi["common:sourceCitation"]):
                raise ValueError("Source requires bibliographic citation")
            if not isinstance(dsi["common:publicationType"], str) or not dsi["common:publicationType"].strip():
                raise ValueError("Source requires publicationType")
    except (KeyError, TypeError) as exc:
        raise ValueError("Incomplete canonical " + kind + " dataset: " + str(exc)) from exc
    return deepcopy(doc)


def _citation(value):
    if isinstance(value, str):
        return value.strip()
    return isinstance(value, list) and any(isinstance(node, dict) and isinstance(node.get("#text"), str)
                                          and node["#text"].strip() for node in value)


def _merge(base, overlay):
    result = deepcopy(base)
    for key, value in overlay.items():
        result[key] = _merge(result[key], value) if isinstance(result.get(key), dict) and isinstance(value, dict) else deepcopy(value)
    return result


def _sdk_runner(document, *, dataset_type):
    runtime, _ = load_runtime_config(ROOT)
    node, cli = (runtime.get(key) for key in ("node", "cli"))
    if not node or not cli:
        raise ValueError("SDK build requires configured Node and TianGong CLI paths")
    node_path, cli_path = ROOT / node, ROOT / cli
    if not node_path.is_file() or not cli_path.is_file():
        raise ValueError("SDK build requires the installed Node and TianGong CLI toolchain")
    helper = Path(__file__).with_name("tidas_dataset_sdk.mjs")
    result = subprocess.run([str(node_path), str(helper), str(cli_path), dataset_type],
                            input=json.dumps(document, ensure_ascii=False), capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise ValueError("SDK construction/validation failed: " + safe_text(result.stderr.strip()))
    return json.loads(result.stdout)


def build_dataset(spec: dict, *, dataset_type: str = "process", use_sdk: bool = False, sdk_runner=None) -> dict:
    if dataset_type not in ("process", "source") or not isinstance(spec, dict):
        raise ValueError("Expected a process or source spec object")
    kind = dataset_type
    if kind + "DataSet" in spec:
        canonical = _validate_document(spec, kind)
    else:
        # Stable IDs are reproducible from the exact supplied spec; no random metadata.
        supplied_id = spec.get("uuid")
        uid = _uuid(supplied_id) if "uuid" in spec else str(uuid5(NAMESPACE_URL, content_digest([kind, spec])))
        version = _version(spec.get("version", "01.01.000"))
        dsi = {"common:UUID": uid}
        if kind == "process":
            name = spec.get("name", {})
            if isinstance(name, dict) and "baseName" in name:
                dsi["name"] = {k: _localized(name[k], k) for k in _NAMES if k in name}
            else:
                dsi["name"] = {"baseName": _localized(name, "name")}
        else:
            dsi["common:shortName"] = _localized(spec.get("shortName", spec.get("name")), "shortName")
            citation = spec.get("citation", spec.get("sourceCitation"))
            dsi["common:sourceCitation"] = _localized(citation, "citation") if isinstance(citation, dict) else deepcopy(citation)
            dsi["common:publicationType"] = spec.get("publicationType", "")
        comment = spec.get("generalComment", spec.get("comment"))
        if comment is not None:
            dsi["common:generalComment"] = _localized(comment, "generalComment")
        if "classification" in spec:
            classification = deepcopy(spec["classification"])
            if not isinstance(classification, (dict, list)):
                raise ValueError("classification must be canonical classification data")
            dsi["classificationInformation"] = (classification if isinstance(classification, dict) and "common:classification" in classification
                else {"common:classification": classification})
        info = {"dataSetInformation": dsi}
        if kind == "process":
            if "geography" in spec:
                geo = deepcopy(spec["geography"])
                info["geography"] = {"locationOfOperationSupplyOrProduction": {"@location": geo}} if isinstance(geo, str) else geo
            if "time" in spec:
                time = deepcopy(spec["time"])
                info["time"] = {"common:referenceYear": str(time)} if isinstance(time, (str, int)) else time
            qref = deepcopy(spec.get("quantitativeReference", {}))
            if "functionalUnitOrOther" in qref:
                qref["functionalUnitOrOther"] = _localized(qref["functionalUnitOrOther"], "functionalUnitOrOther")
            qref.setdefault("@type", "Reference flow(s)")
            info["quantitativeReference"] = qref
        publication = {"common:dataSetVersion": version}
        if "predecessor_versions" in spec:
            publication["common:referenceToPrecedingDataSetVersion"] = [{"@type": kind + " data set", "@refObjectId": uid,
                "@version": _version(v)} for v in spec["predecessor_versions"]]
        body = {"@xmlns": f"http://lca.jrc.it/ILCD/{kind.title()}", "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
                "@version": "1.1", kind + "Information": info,
                "administrativeInformation": {"publicationAndOwnership": publication}}
        if "timestamp" in spec:
            body["administrativeInformation"]["dataEntryBy"] = {"common:timeStamp": spec["timestamp"]}
        if kind == "process":
            rows = spec.get("exchanges", [])
            if isinstance(rows, dict):
                rows = rows.get("exchange", [])
            if not isinstance(rows, list):
                rows = [rows]
            body["exchanges"] = {"exchange": [_exchange(row, i) for i, row in enumerate(rows)]}
        for field in ("modellingAndValidation",):
            if field in spec:
                body[field] = deepcopy(spec[field])
        canonical = _validate_document({kind + "DataSet": body}, kind)
    if use_sdk:
        returned = (sdk_runner or _sdk_runner)(deepcopy(canonical), dataset_type=kind)
        _validate_document(returned, kind)
        canonical = _validate_document(_merge(returned, canonical), kind)
    return canonical


def verify_hygiene_equivalence(dataset: dict, *, path: str = "candidate.json") -> dict:
    if not isinstance(dataset, dict) or sum(k in dataset for k in ("processDataSet", "sourceDataSet")) != 1:
        return {"ok": False, "blocking_issues": [{"code": "unsupported-dataset-root", "path": path,
                "detail": "Expected exactly one canonical processDataSet or sourceDataSet"}], "warnings": []}
    blocking = check_native_dataset_hygiene(dataset, path)
    warnings = (check_process_balance_warnings(dataset, path) if "processDataSet" in dataset else
                check_source_citation_waf_warnings(dataset, path))
    return {"ok": len(blocking) == 0, "blocking_issues": blocking, "warnings": warnings}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--type", choices=("process", "source"), required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--use-sdk", action="store_true")
    args = parser.parse_args(argv)
    try:
        specification = json.loads(args.input.read_text(encoding="utf-8"))
        document = build_dataset(specification, dataset_type=args.type, use_sdk=args.use_sdk)
        report = verify_hygiene_equivalence(document, path=str(args.output))
        if report["ok"]:
            atomic_json(args.output, document)
            report["output"] = str(args.output)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": safe_text(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())

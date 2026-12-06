"""EF 3.1 climate-change direct characterization, never a full Model result.

The deliberately small GWP100 table covers air emissions only, kg CO2 eq/kg.
References: https://eplca.jrc.ec.europa.eu/LCDN/developerEF.html (EF 3.1);
https://publications.jrc.ec.europa.eu/repository/handle/JRC142025 (Annex 3.5).
Exact substance aliases avoid confusing biogenic/fossil CO2 or methane origins.
Supply UUID-keyed factors for a specific locked elementary-flow catalogue.
"""
from copy import deepcopy
import math
from pathlib import Path
from statistics import median

from execution_lease import FileLock
from ._common import atomic_json, read_json, validate_summary

DEFAULT_FACTORS = {
    "carbon dioxide, fossil": {"factor": 1.0, "unit": "kg", "compartment": "air"},
    "co2, fossil": {"factor": 1.0, "unit": "kg", "compartment": "air"},
    "co2": {"factor": 1.0, "unit": "kg", "compartment": "air"},
    "carbon dioxide": {"factor": 1.0, "unit": "kg", "compartment": "air"},
    "carbon dioxide, non-fossil": {"factor": 0.0, "unit": "kg", "compartment": "air"},
    "methane, fossil": {"factor": 29.8, "unit": "kg", "compartment": "air"},
    "ch4, fossil": {"factor": 29.8, "unit": "kg", "compartment": "air"},
    "methane, non-fossil": {"factor": 27.0, "unit": "kg", "compartment": "air"},
    "ch4": {"factor": 29.8, "unit": "kg", "compartment": "air"},
    "methane": {"factor": 29.8, "unit": "kg", "compartment": "air"},
    "dinitrogen monoxide": {"factor": 273.0, "unit": "kg", "compartment": "air"},
    "nitrous oxide": {"factor": 273.0, "unit": "kg", "compartment": "air"},
    "n2o": {"factor": 273.0, "unit": "kg", "compartment": "air"},
    "sulfur hexafluoride": {"factor": 25200.0, "unit": "kg", "compartment": "air"},
    "sulphur hexafluoride": {"factor": 25200.0, "unit": "kg", "compartment": "air"},
    "sf6": {"factor": 25200.0, "unit": "kg", "compartment": "air"}
}
_KG = {"kg": 1, "g": 0.001, "mg": 0.000001, "t": 1000, "tonne": 1000}


def _texts(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for item in value for s in _texts(item)]
    if isinstance(value, dict) and isinstance(value.get("#text"), str):
        return [value["#text"]]
    return []


def _finite(value):
    if isinstance(value, bool):
        raise ValueError("Magnitude must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Magnitude must be a finite number")
    return number


def run_lcia_sanity_screen(dataset: dict, *, characterization_factors: dict[str, dict] | None = None,
                           peer_magnitudes: list[float] | None = None, min_peer_samples: int = 5,
                           summary_path: Path | None = None) -> dict:
    if type(min_peer_samples) is not int or min_peer_samples < 1:
        raise ValueError("min_peer_samples must be a positive integer")
    body = dataset.get("processDataSet")
    if not isinstance(body, dict):
        raise ValueError("LCIA sanity requires a canonical processDataSet")
    factors = {k.casefold(): deepcopy(v) for k, v in DEFAULT_FACTORS.items()}
    factors.update({k.casefold(): deepcopy(v) for k, v in (characterization_factors or {}).items()})
    raw = body.get("exchanges", {}).get("exchange", [])
    exchanges = raw if isinstance(raw, list) else [raw]
    total, elementary, matched, unmatched, inferred = 0.0, 0, [], [], 0
    for index, exchange in enumerate(exchanges):
        if not isinstance(exchange, dict):
            raise ValueError("Canonical exchange must be an object")
        if str(exchange.get("exchangeDirection", "")).casefold() != "output":
            continue
        ref = exchange.get("referenceToFlowDataSet", {})
        if not isinstance(ref, dict):
            raise ValueError("referenceToFlowDataSet must be an object")
        flow_type = exchange.get("flow_type", exchange.get("flowType", ref.get("flow_type", ref.get("flowType", ref.get("typeOfDataSet", "")))))
        flow_type = str(flow_type).casefold().replace("_", " ")
        keys = [str(ref.get("@refObjectId", ""))] + _texts(ref.get("common:shortDescription"))
        keys += _texts(exchange.get("name"))
        key = next((k.casefold() for k in keys if k.casefold() in factors), None)
        # UUID-keyed CFs identify elementary flows even if refs omit flow type.
        uuid_keyed = key is not None and key == str(ref.get("@refObjectId", "")).casefold()
        if flow_type not in ("elementary flow", "elementary") and not (not flow_type and key is not None):
            continue
        if not flow_type and not uuid_keyed:
            inferred += 1
        elementary += 1
        pointer = "/processDataSet/exchanges/exchange" + (f"/{index}" if isinstance(raw, list) else "")
        reason = "No matching EF 3.1 factor"
        if key is not None:
            factor = factors[key]
            if not isinstance(factor, dict) or "factor" not in factor:
                raise ValueError("Characterization factors require factor, unit and optional compartment")
            cf = _finite(factor["factor"])
            unit = str(exchange.get("unit", "")).casefold()
            cf_unit = str(factor.get("unit", "kg")).casefold()
            medium = str(exchange.get("compartment", ref.get("compartment", "air"))).casefold()
            if unit in _KG and cf_unit in _KG and medium == str(factor.get("compartment", "air")).casefold():
                amount = _finite(exchange.get("resultingAmount", exchange.get("meanAmount")))
                contribution = amount * _KG[unit] / _KG[cf_unit] * cf
                if not math.isfinite(contribution):
                    raise ValueError("Characterized magnitude overflow")
                total += contribution
                if not math.isfinite(total):
                    raise ValueError("Total characterized magnitude overflow")
                matched.append({"json_pointer": pointer, "flow_key": key, "amount": amount,
                                "factor": cf, "contribution": contribution})
                continue
            reason = "Incompatible or missing unit/compartment"
        unmatched.append({"json_pointer": pointer, "reason": reason})
    peers = [_finite(p) for p in (peer_magnitudes or [])]
    if any(p < 0 for p in peers):
        raise ValueError("Peer magnitudes must be nonnegative and use the same functional basis")
    report = {"schema": "tiangong-lca-workbench.lcia-sanity.v1", "method": "EF 3.1 climate change GWP100",
              "scope": "direct_only", "unit": "kg CO2 eq", "mutates_deterministic_gate": False,
              "direct_total": total, "matched_flows": len(matched), "total_elementary_flows": elementary,
              "coverage_ratio": len(matched) / elementary if elementary else 0.0,
              "inferred_elementary_flows": inferred,
              "contributions": matched, "unmatched_flows": unmatched, "peer_samples": len(peers),
              "benchmark_status": "insufficient_benchmark", "median_ratio": None, "outlier": False,
              "limitations": ["Direct outputs only; no upstream Model calculation.",
                              "Peers must share functional unit, boundary and direct-only scope.",
                              "Bare CO2/CH4 aliases use fossil factors; explicit non-fossil aliases override this.",
                              "Exact CF aliases infer elementary identity when references omit flow type; unknown outputs are unclassified."]}
    if len(peers) >= min_peer_samples:
        center = median(peers)
        if center > 0:
            ratio = total / center
            report.update(benchmark_status="compared", peer_median=center, median_ratio=ratio,
                          outlier=ratio > 10 or ratio < 0.1)
        else:
            report.update(benchmark_status="zero_peer_median", peer_median=center)
    if summary_path is not None and Path(summary_path).exists():
        path = Path(summary_path)
        if path.is_symlink():
            raise ValueError("SUMMARY.json must not be a symlink")
        path = path.parent.resolve() / path.name
        run_dir = path.parent
        # Share the production pipeline lock for active cards so a concurrent
        # sidecar cannot restore an older checks/status snapshot over its write.
        if run_dir.parent.name == "runs" and run_dir.parent.parent.name == "workspace":
            lock = FileLock(run_dir.parents[2], ["agent-card-pipeline", run_dir.name])
        else:
            lock = FileLock(run_dir, ["module-e-summary", path.name], directory=run_dir / ".quality-locks")
        with lock:
            summary = read_json(path)
            validate_summary(summary)
            merged = deepcopy(summary)
            merged.setdefault("sidecars", {})["lcia_sanity"] = report
            validate_summary(merged)
            atomic_json(path, merged)
    return report

#!/usr/bin/env python3
"""Read-only diagnostics for staged TIDAS datasets and the visible workspace database."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from lci_bench.checks.content_hygiene import check_process_balance_warnings
from lci_bench.programmatic_checks import (
    _MASS_TO_KG,
    estimate_direct_biosphere_climate_ef31,
    load_flow_metadata,
    parse_process_exchanges,
    project_deliverable_subgraph,
)
from lci_bench.schemas import parse_entity_key_str
from lci_bench.store import TidasStore, extract_dataset_summary

MAX_CONSUMERS = 8
MAX_PROCESSES_PER_SOLVE = 80


def read_candidates(staging: Path) -> dict:
    records = {}
    for path in sorted(staging.rglob("*.json")):
        if path.is_symlink() or not path.resolve().is_relative_to(staging) or not path.is_file():
            raise ValueError(f"Candidate must be a regular file inside staging: {path.name}")
        record = extract_dataset_summary(json.loads(path.read_bytes()))
        key = record["key"]
        if key in records:
            raise ValueError(f"Duplicate staged dataset identity: {key}")
        records[key] = record
    return records


def projection(db: Path, records: dict) -> dict:
    flow_metadata = load_flow_metadata(db, records)
    projections = {}
    for key, record in records.items():
        if record["kind"] != "process":
            continue
        process = parse_process_exchanges(record, flow_metadata)
        boundary = project_deliverable_subgraph([key], set(), records, flow_metadata)
        mass = {"input": 0.0, "output": 0.0}
        excluded = 0
        for exchange in process["exchanges"]:
            factor = _MASS_TO_KG.get(exchange["unit"].casefold())
            if factor is None or exchange["direction"] not in mass:
                excluded += 1
                continue
            mass[exchange["direction"]] += factor * exchange["amount"]
        projections[key] = {
            "exchanges": process["exchanges"],
            "qref_exchanges": process["qref_exchanges"],
            "explicit_mass_units_kg": {**mass, "excluded_exchange_count": excluded},
            "balance_warnings": check_process_balance_warnings(record["payload"], key),
            "boundary_projection": boundary,
            "direct_biosphere_climate_estimate": estimate_direct_biosphere_climate_ef31(boundary["projected_exchanges"], db),
        }
    warnings = ["mass_totals_cover_explicit_mass_units_only", "projection_follows_staged_suppliers_only"]
    if not projections:
        warnings.append("no_staged_processes")
    return {"processes": projections, "applicability_warnings": warnings}


def affected_consumers(store: TidasStore, records: dict) -> set[str]:
    changed_keys = set(records)
    for record in records.values():
        if record["kind"] == "process":
            changed_keys.update(record["qref_flow_keys"])
            try:
                old = store.get("process", record["uuid"], record["version"])
            except KeyError:
                continue
            changed_keys.update(extract_dataset_summary(old)["qref_flow_keys"])
    consumers = set()
    processes = {}
    for key in sorted(changed_keys):
        kind, uuid, version = parse_entity_key_str(key)
        for edge in store.trace_refs(kind, uuid, version)["incoming"]:
            consumer = edge["src_key"]
            consumer_kind, ident, ver = parse_entity_key_str(consumer)
            if consumer_kind == "process" and kind == "flow":
                if consumer not in processes:
                    doc = extract_dataset_summary(store.get(consumer_kind, ident, ver))
                    processes[consumer] = {ex["flow_key"] for ex in parse_process_exchanges(doc, {})["exchanges"]
                                           if ex["direction"] == "input"}
                if key not in processes[consumer]:
                    continue
            if consumer_kind in {"process", "lifecyclemodel"}:
                consumers.add(consumer)
    return consumers


def visible_dependencies(db: Path, records: dict, consumers: list[str]) -> dict:
    """Compare visible routes only. Avoid consulting evaluation files or solving a hidden graph."""
    from lci_bench.lcia_regression import _StoreCache, _parse_process_exchanges
    from lci_bench.use_checks import exact_key, many, model_edges, ports

    old = _StoreCache(db)
    new = _StoreCache(db, (r["payload"] for r in records.values()))
    store = TidasStore(db)
    changes, links, routes = [], [], []
    model_ids = {k for k in consumers if k.startswith("lifecyclemodel/")}
    focus = set(consumers)
    affected_flows = set()

    def summary(doc):
        return [{k: x[k] for k in ("flow", "direction", "amount", "unit", "reference")}
                for x in ports(doc or {})]

    for key, rec in sorted(records.items()):
        kind = rec["kind"]
        if kind == "lifecyclemodel":
            model_ids.add(key)
        elif kind == "flow":
            affected_flows.add(key)
        elif kind == "process":
            versions = sorted(old.by_kind_uuid.get((kind, rec["uuid"]), ()))
            prior = key if key in versions else next((v for v in reversed(versions) if v < key), None)
            previous = summary(old.get_payload(prior)) if prior else []
            incoming = summary(rec["payload"])
            for x in previous + incoming:
                if x["flow"] and (x["reference"] or x["direction"] == "Output"):
                    affected_flows.add(x["flow"])
            changes.append({"process": key, "comparison_version": prior,
                            "other_existing_versions": [v for v in versions if v != prior],
                            "exchange_fields_unchanged": previous == incoming if prior else None,
                            "previous": previous, "proposed": incoming})
            for original in versions:
                model_ids.update(e["src_key"] for e in store.trace_refs(
                    *parse_entity_key_str(original))["incoming"] if e["src_key"].startswith("lifecyclemodel/"))
    for flow in sorted(affected_flows):
        for edge in store.trace_refs(*parse_entity_key_str(flow))["incoming"]:
            pk = edge["src_key"]
            if pk.startswith("process/") and any(
                x["flow"] == flow and x["direction"] == "Input" and not x["reference"]
                for x in ports(old.get_payload(pk) or {})
            ):
                focus.add(pk)

    def connections(cache, key):
        doc = cache.get_payload(key)
        if not doc:
            return None
        info = doc["lifeCycleModelDataSet"]["lifeCycleModelInformation"]
        refs = many(info.get("dataSetInformation", {}).get("referenceToResultingProcess"))
        return {"explicit_links": model_edges(doc),
                "resulting_processes": [exact_key("process", r) for r in refs if isinstance(r, dict)]}

    for key in sorted(model_ids)[:MAX_CONSUMERS]:
        try:
            original = connections(old, key)
            proposed = connections(new, key)
            links.append({"model": key, "before": original, "after": proposed,
                          "bindings_unchanged": original == proposed})
        except (ValueError, KeyError, TypeError, AttributeError):
            links.append({"model": key, "warning": "unresolved_model_instances"})

    def selected(cache, pk):
        doc = cache.get_payload(pk)
        if not doc:
            return []
        log, uncertain, fallbacks = [], [], []
        _parse_process_exchanges(cache, pk, doc, model_bindings={}, version_fallback_refs=fallbacks,
                                 unresolved_unit_exchanges=uncertain, ambiguous_flows=set(),
                                 open_external_inputs=[], resolution_log=log)
        result = []
        for entry in log:
            if entry["flow"] in affected_flows:
                result.append({**entry, "unverified_unit": any(
                    u["exchange_id"] == entry["id"] for u in uncertain),
                    "check_fallbacks": bool(fallbacks)})
        return result

    process_ids = sorted(k for k in focus if k.startswith("process/"))
    for pk in process_ids[:MAX_CONSUMERS]:
        a, b = selected(old, pk), selected(new, pk)
        signature = lambda items: [(x["flow"], x["supplier"], x["quantity"], x["unit"]) for x in items]
        routes.append({"consumer": pk, "before": a, "after": b,
                       "effective_route_changed": signature(a) != signature(b) if a or b else None})
    return {"affected_flows": sorted(affected_flows), "changes": changes, "explicit": links,
            "default": routes, "visible_model_count": len(model_ids), "direct_process_count": len(process_ids),
            "omitted_models": sorted(model_ids)[MAX_CONSUMERS:], "omitted_processes": process_ids[MAX_CONSUMERS:],
            "scope": "visible direct bindings and selected inputs only. Inspect derived inventories separately."}


def impact_probe(db: Path, records: dict) -> dict:
    from lci_bench.lcia_regression import solve_connected_lci_lcia

    store = TidasStore(db)
    if not store.index_path.is_file():
        raise ValueError("Impact probe requires an existing visible database index")
    consumers = sorted(affected_consumers(store, records))
    overlay = tuple(record["payload"] for record in records.values())
    warnings = ["direct_visible_consumers_only", "hypothetical_overlay_respects_existing_reference_versions"]
    if not consumers:
        warnings.append("no_direct_visible_consumers")
    if len(consumers) > MAX_CONSUMERS:
        warnings.append("consumer_limit_reached")
    results = {}
    for key in consumers[:MAX_CONSUMERS]:
        before = solve_connected_lci_lcia(db, key, max_processes=MAX_PROCESSES_PER_SOLVE)
        after = solve_connected_lci_lcia(db, key, max_processes=MAX_PROCESSES_PER_SOLVE, candidate_payloads=overlay)
        applicability = []
        for side, solved in (("before", before), ("after", after)):
            for condition, issue in (
                (not solved.get("numerically_solvable"), "unsolvable"),
                (solved.get("truncated"), "process_limit_reached"),
                (solved.get("open_external_inputs_count"), "open_supply_chain"),
                (solved.get("ambiguous_multi_supplier_flows"), "ambiguous_provider_binding"),
                (solved.get("climate_change_kg_co2e") is None, "climate_estimate_unavailable"),
            ):
                if condition:
                    applicability.append(f"{side}_{issue}")
        delta = None
        if not applicability and before["climate_method_key"] == after["climate_method_key"]:
            delta = after["climate_change_kg_co2e"] - before["climate_change_kg_co2e"]
        elif before.get("climate_method_key") != after.get("climate_method_key"):
            applicability.append("climate_method_changed")
        results[key] = {"before": before, "after": after, "delta_kg_co2e": delta,
                        "applicability_warnings": applicability}
    return {"dependencies": visible_dependencies(db, records, consumers),
            "consumer_count": len(consumers), "max_consumers": MAX_CONSUMERS,
            "max_processes_per_solve": MAX_PROCESSES_PER_SOLVE, "consumers": results,
            "applicability_warnings": warnings}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("projection", "impact-probe"))
    parser.add_argument("staging", nargs="?", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args()
    root = Path(os.environ.get("LCI_BENCH_WORKSPACE", ".")).resolve()
    db = root / "db"
    staging_root = root / "staging"
    staging = (staging_root if options.staging is None else options.staging).resolve()
    if staging_root.is_symlink() or not staging.is_relative_to(staging_root) or not staging.is_dir():
        parser.error("The candidate directory must be inside workspace staging")
    if db.is_symlink() or not db.is_dir():
        parser.error("The visible workspace database is required")
    try:
        records = read_candidates(staging)
        diagnose = projection if options.command == "projection" else impact_probe
        report = {"schema": "lci-bench.public-science-check.v1", "ok": True, "command": options.command,
                  "staged_entity_keys": sorted(records), **diagnose(db, records)}
        print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=None if options.json else 2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Public science check failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

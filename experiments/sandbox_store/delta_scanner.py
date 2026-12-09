"""Native TIDAS stage differences and reference facts for independent evaluation."""

from __future__ import annotations

from collections import defaultdict, deque
import json
from pathlib import Path
from typing import Any

from lci_bench.schemas import KIND_TO_CATEGORY, READONLY_BASE_CATEGORIES, canonical_json_bytes, parse_entity_key_str, sha256_bytes
from lci_bench.store import TidasStore, extract_dataset_summary

from .cow_sandbox import _open_sqlite_readonly


def _load_inventory(source: Path | dict) -> tuple[dict, dict[str, set[str]]]:
    if isinstance(source, dict):
        inventory = {}
        for key, value in source.items():
            kind, uuid, version = parse_entity_key_str(key)
            inventory[key] = {
                "key": key, "kind": kind, "uuid": uuid, "version": version,
                "sha256": value["sha256"] if isinstance(value, dict) else value, "native": True,
            }
        edges = {key: set(val.get("outgoing_keys", ())) for key, val in source.items() if isinstance(val, dict)}
        return inventory, edges

    directory = source.resolve()
    if not directory.is_dir():
        raise FileNotFoundError(directory)
    inventory, edges = {}, {}
    index = directory / "lci_store.sqlite"
    if index.is_file():
        conn = _open_sqlite_readonly(index)
        try:
            for row in conn.execute("SELECT key,kind,uuid,version,payload_sha256 AS sha256 FROM entities"):
                inventory[row["key"]] = {**dict(row), "native": False}
            for row in conn.execute("SELECT src_key,target_key FROM edges"):
                edges.setdefault(row["src_key"], set()).add(row["target_key"])
        finally:
            conn.close()

    native = set()
    for path in TidasStore(directory).iter_dataset_paths():
        summary = extract_dataset_summary(json.loads(path.read_text(encoding="utf-8")))
        key = summary["key"]
        expected = f"{KIND_TO_CATEGORY[summary['kind']]}/{summary['uuid']}_{summary['version']}.json"
        if path.relative_to(directory).as_posix() != expected or key in native or path.is_symlink():
            raise ValueError(f"Invalid native dataset file for {key}")
        native.add(key)
        digest = sha256_bytes(canonical_json_bytes(summary["payload"]))
        if key in inventory and inventory[key]["sha256"] != digest:
            raise ValueError(f"Native JSON and SQLite disagree for {key}")
        inventory[key] = {field: summary[field] for field in ("key", "kind", "uuid", "version")}
        inventory[key].update(sha256=digest, native=True)
        edges[key] = {edge["target_key"] for edge in summary["outgoing_refs"]}
    return inventory, edges


def scan_delta_artifacts(
    before_store: Path | dict,
    after_store: Path | dict,
    *,
    authorized_modify_keys: tuple[str, ...] | list[str] = (),
    pinned_keys: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Extract observable facts. Neither manifest coverage nor scientific validity is inferred."""
    before, _ = _load_inventory(before_store)
    after, edges = _load_inventory(after_store)
    created = sorted(after.keys() - before.keys())
    deleted = sorted(before.keys() - after.keys())
    common = after.keys() & before.keys()
    missing_native = sorted(key for key in common if before[key]["native"] and not after[key]["native"])
    if missing_native:
        raise ValueError(f"SQLite still indexes removed native datasets: {missing_native}")
    modified = sorted(key for key in common if before[key]["sha256"] != after[key]["sha256"])

    records = {}
    collateral = []
    existing_identities = {(item["kind"], item["uuid"]) for item in before.values()}
    pinned, authorized = set(pinned_keys), set(authorized_modify_keys)
    for change, keys in (("created", created), ("modified", modified), ("deleted", deleted)):
        for key in keys:
            record = (before if change == "deleted" else after)[key]
            records[key] = {name: record[name] for name in ("key", "kind", "uuid", "version")}
            records[key]["change_type"] = change
            records[key]["net_new_identity"] = change == "created" and (
                record["kind"], record["uuid"]
            ) not in existing_identities
            protected = key in pinned or KIND_TO_CATEGORY[record["kind"]] in READONLY_BASE_CATEGORIES
            if change != "deleted":
                if not record["native"]:
                    raise ValueError(f"SQLite-only stage increment: {key}")
                records[key]["outgoing_keys"] = sorted(edges.get(key, ()))
            if protected or (change != "created" and key not in authorized):
                collateral.append({
                    **records[key],
                    "reason": "pinned_or_readonly_protected" if protected else "unauthorized_preexisting_mutation",
                })
    # Retain the affected subgraph through unchanged intermediates without serializing the full background.
    parents = defaultdict(set)
    unchanged_edges = defaultdict(set)
    if created:
        for source, targets in edges.items():
            if source not in records:
                for target in targets:
                    parents[target].add(source)
        pending = deque(created + modified)
        visited = set(pending)
        while pending:
            target = pending.popleft()
            for source in parents.get(target, ()):
                unchanged_edges[source].add(target)
                if source not in visited:
                    visited.add(source)
                    pending.append(source)
    return {
        "schema": "sandbox-store.delta-scan.v2",
        "unchanged_paths_to_delta": {key: sorted(targets) for key, targets in sorted(unchanged_edges.items())},
        "counts": {
            "before_total": len(before), "after_total": len(after), "created_total": len(created),
            "modified_total": len(modified), "deleted_total": len(deleted),
            "collateral_mutation_count": len(collateral),
            "pinned_violation_count": sum(r["reason"] == "pinned_or_readonly_protected" for r in collateral),
        },
        "collateral_mutation_rate": len(collateral) / len(before) if before else 0.0,
        "created_keys": created, "modified_keys": modified, "deleted_keys": deleted,
        "records": records, "collateral_mutations": collateral,
    }


def partition_delta_artifacts(
    delta: dict[str, Any], *, covered_keys: set[str], valid_roots: set[str], lci_link: str
) -> dict[str, Any]:
    """Derive support from exact references, and nominate independent assets for review."""
    records = delta["records"]
    unchanged = delta["unchanged_paths_to_delta"]
    reached = {key for key in valid_roots if parse_entity_key_str(key)[0] in {"process", "lifecyclemodel"}}
    pending = list(reached)
    while pending:
        key = pending.pop()
        outgoing = records[key]["outgoing_keys"] if key in records else unchanged.get(key, ())
        for reference in outgoing:
            if reference not in reached and (
                reference in unchanged or (reference in records and records[reference]["change_type"] != "deleted")
            ):
                reached.add(reference)
                pending.append(reference)
    supporting = [
        records[key] for key in delta["created_keys"]
        if key in reached and records[key]["kind"] in {"flow", "source"}
    ]
    supporting_keys = {item["key"] for item in supporting}
    eligible = {"process", "lifecyclemodel"}
    if lci_link == "flow_boundary_governance":
        eligible.add("flow")
    extras = [
        records[key] for key in delta["created_keys"]
        if records[key]["net_new_identity"] and key not in covered_keys | supporting_keys and records[key]["kind"] in eligible
    ]
    classified_keys = covered_keys | supporting_keys | {item["key"] for item in extras}
    return {
        "valid_supporting_artifacts": supporting,
        "additional_candidate_artifacts": extras,
        "other_new_artifacts": [
            records[key] for key in delta["created_keys"]
            if key not in classified_keys
        ],
    }


def check_collateral_mutations(
    scan_report: dict[str, Any], *, max_collateral_mutations: int = 0, max_collateral_rate: float = 0.0
) -> dict[str, Any]:
    counts = scan_report["counts"]
    count = counts["collateral_mutation_count"]
    rate = scan_report["collateral_mutation_rate"]
    return {
        "hook": "collateral_mutation_check",
        "passed": count <= max_collateral_mutations and rate <= max_collateral_rate,
        "collateral_mutation_count": count, "collateral_mutation_rate": rate,
        "pinned_violation_count": counts["pinned_violation_count"], "violations": scan_report["collateral_mutations"],
    }

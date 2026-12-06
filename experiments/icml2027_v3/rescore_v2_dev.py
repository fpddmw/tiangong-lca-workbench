"""Replay archived v1-format submissions with representation and sharing adjustments."""

from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path

import evaluate_capsule as legacy
from expansion_audit import CAPS, METRICS, verify_archive
from native_bench.offline_lca_cli import atomically

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out/v2_validity"


def grouped(graph, identity):
    consumers = defaultdict(Fraction)
    node = graph.nodes[identity]
    exchanges = legacy.as_map(node.get("inputs"))
    for key in exchanges:
        providers = graph.edges[identity, key]
        projected = graph.projected[identity].get(f"i:{key}")
        if len(providers) == 1 and providers[0] in graph.nodes and projected:
            p = providers[0]
            consumers[(graph.roles[p], legacy.signature(graph.cap, "i", dict(
                exchanges[key], flow=graph.contract_flow(identity, key, exchanges[key]))))] += projected
    return consumers


def candidate_bases(graph, oracle):
    """Infer non-deliverable scales, then require independent agreement at their local columns."""
    anchored = set(graph.roots.values()) | graph.cap.layers.keys()
    anchored |= {p for service in graph.cap.scenario["M_shared"].values()
                 for p, role in graph.roles.items() if role in service["allowed_roles"]}
    canonical_by_role = {role: n for n, role in oracle.roles.items() if role is not None}
    constraints = []
    for consumer, node in graph.authored.items():
        canonical = canonical_by_role.get(graph.roles.get(consumer))
        if canonical is None:
            continue
        expected = grouped(oracle, canonical)
        observed = grouped(graph, consumer)
        for k, row in legacy.as_map(node.get("inputs")).items():
            providers = graph.edges[consumer, k]
            if len(providers) != 1 or (consumer, k) in graph.bad_edges:
                continue
            provider = providers[0]
            if provider in anchored:
                continue
            signature = (graph.roles[provider], legacy.signature(graph.cap, "i", row))
            if (signature in expected and signature in observed
                    and observed[signature] == graph.projected[consumer].get(f"i:{k}")):
                constraints.append((consumer, provider, expected[signature] / observed[signature]))
    scales = dict.fromkeys(anchored, Fraction(1))
    ambiguous = set()
    while True:
        previous = dict(scales)
        for consumer, provider, ratio in constraints:
            if consumer not in scales:
                continue
            discovered = scales[consumer] * ratio
            if provider not in scales:
                scales[provider] = discovered
            elif not legacy.within(scales[provider], discovered, ".0001", "0"):
                ambiguous.add(provider)
        if previous == scales:
            break
    return {n: v for n, v in scales.items() if v != 1 and not legacy.within(v, 1, ".03", "0")
            and n not in ambiguous and n not in anchored}


def normalize(graph, submission, scales):
    fixed = deepcopy(submission)
    for identity, node in legacy.as_map(fixed.get("processes")).items():
        for section in ("inputs", "biosphere", "physical"):
            for key, row in legacy.as_map(node.get(section)).items():
                try:
                    amount = legacy.numeric(row.get("amount"))
                except (ValueError, AttributeError):
                    continue
                factor = 1 / scales.get(identity, Fraction(1))
                if section == "inputs":
                    providers = graph.edges[identity, key]
                    if len(providers) == 1:
                        factor *= scales.get(providers[0], 1)
                if factor != 1:
                    row["amount"] = str(amount * factor)
    return fixed


def scientific_slots(graph, submission):
    boundaries, _ = legacy.boundary_audit(graph)
    failures = legacy.branch_validity(graph, boundaries)
    return legacy.slot_report(graph, boundaries, failures, (), legacy.as_map(submission["actions"]),
                              graph.cap.oracle["actions"])


def replay(cap, raw, original):
    graph = legacy.Graph(cap, raw, open_eval=True)
    original_slots = scientific_slots(graph, raw)
    scales = candidate_bases(graph, legacy.Graph(cap, cap.oracle))
    if scales:
        candidate = normalize(graph, raw, scales)
        changed = legacy.Graph(cap, candidate, open_eval=True)
        # A declared coordinate transform should remove independent numerical discrepancies
        # without manufacturing, weakening, or repairing a provenance or balance claim.
        verified = {}
        for n, scale in scales.items():
            prior = graph.l1[n]["gates"]
            after = changed.l1[n]["gates"]
            if after["provenance"] and not prior["provenance"] and all(
                    after[k] for k in ("schema_refs", "unit_basis", "balance")):
                verified[n] = scale
        scales = verified
    converted = normalize(graph, raw, scales)
    updated = legacy.Graph(cap, converted, open_eval=True) if scales else graph
    slots = scientific_slots(updated, converted)
    overlaid = {n: updated.l1[n] for n in original["L1"]}
    unsupported = {k: v for k, v in legacy.boundary_audit(updated)[0].items()
                   if not v["closed"]}
    return {
        "VSCR_sci": sum(r["closed"] for r in slots.values()) / len(slots),
        "VSCR_without_sharing_penalty_only": sum(r["closed"] for r in original_slots.values()) / len(slots),
        "L1_adm": sum(r["I_L1"] for r in overlaid.values()) / len(overlaid) if overlaid else 0.0,
        "SDR": (sum(bool(r["providers"]) and len(r["providers"]) == 1
                    for r in original["shared_services"].values()) / len(original["shared_services"])
                if original["shared_services"] else None),
        "Duplicate_Factor": (sum(len(r["providers"]) for r in original["shared_services"].values()) /
                             len(original["shared_services"]) if original["shared_services"] else None),
        "HFR": original["HFR"],
        "Max_Sys_RE": original["Max_Sys_RE"], "Max_SubDemand_RE": original["Max_SubDemand_RE"],
        "basis_changes": {n: str(value) for n, value in scales.items()},
        "l1_changed": {n: {"before": original["L1"][n]["issues"], "after": g["issues"]}
                       for n, g in overlaid.items() if g["issues"] != original["L1"][n]["issues"]},
        "boundary_failures": sorted(unsupported),
        "slot_changes": {k: [original["slots"][k]["closed"], row["closed"]] for k, row in slots.items()
                         if original["slots"][k]["closed"] != row["closed"]},
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    archive = json.loads((ROOT / "out/FINAL_EXPANSION_SUMMARY.json").read_bytes())
    results = {}
    for name, record in archive["results"].items():
        if name.endswith(" (archive)"):
            continue
        capsule = legacy.Capsule(ROOT / CAPS[name.split("/")[0]])
        score_path = ROOT / record["score_path"]
        submission = legacy.load(score_path.with_name("submission.json"))
        original = legacy.evaluate(capsule, submission, legacy.get_reference(capsule), open_eval=True)
        if any(original[m] != record[m] for m in METRICS):
            raise ValueError(f"Archived scores differ for {name}")
        results[name] = {"v1": {m: record[m] for m in METRICS}, "v2_compat": replay(capsule, submission, original),
                         "submission": str(score_path.with_name("submission.json").relative_to(ROOT))}
    if len(results) != archive["status_counts"]["completed"]:
        raise ValueError("Campaign row count mismatch")
    archive_checks = verify_archive()
    payload = {"runs": len(results), "api_cost_usd": 0, "archive_hashes_verified": archive_checks,
               "adapter": "v1 compatibility replay with sharing decoupling and constrained basis normalization",
               "results": results}
    atomically(OUT / "02_dev_v1_vs_v2_rescore.json", payload)
    lines = ["# Dev archive replay", "",
             f"Reproduced eight original metrics on {len(results)} campaign submissions and verified {archive_checks} archived file hashes. Added API cost $0.00.", "",
             "Archived submissions lack v2 version lineage, physical regimes and explicit basis/authorization fields. The compatibility replay uses their original scientific contracts, removes structural sharing penalties, and rechecks inferred positive diagonal basis changes against the local inventory. System errors are the reproduced v1 inventory errors. The nine historical ablation rows sit outside the 34-run campaign count.", "",
             "| Run | v1 VSCR | Sharing removed | Compatibility VSCR | v1 L1 | Compatibility L1 | Remaining boundary failures |",
             "|---|---:|---:|---:|---:|---:|---|"]
    for name, r in results.items():
        a, b = r["v1"], r["v2_compat"]
        lines.append(f"| {name} | {a['VSCR_topo']:.3f} | {b['VSCR_without_sharing_penalty_only']:.3f} | "
                     f"{b['VSCR_sci']:.3f} | {a['L1_pass_rate']:.3f} | {b['L1_adm']:.3f} | "
                     f"{', '.join(b['boundary_failures'])} |")
    lines += ["", "## Targeted cases", ""]
    for name in ("E3/P4_Strong", "E3/B3_Free_MAS_Strong", "E2/B3_Free_MAS_Strong",
                 "C3/P4_Strong", "C4/P4_Strong"):
        b = results[name]["v2_compat"]
        lines.append(f"- **{name}** · basis changes {len(b['basis_changes'])}, system RE {b['Max_Sys_RE']:.6g}, "
                     f"sub-demand RE {b['Max_SubDemand_RE']:.6g}, "
                     f"remaining boundary failures {', '.join(b['boundary_failures']) or 'none'}.")
    (OUT / "02_dev_v1_vs_v2_rescore.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()

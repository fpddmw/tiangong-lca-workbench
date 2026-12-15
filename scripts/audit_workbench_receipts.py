"""Account for historical runs from actual local changes. Never invoke an agent."""

import argparse
import json
from pathlib import Path
import sys
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import read, save, dump
from lci_bench.calibration_suite import build_real_run_calibration_packet
from lci_bench.receipts import changes


def audit(index, runs, out):
    reconciled, details = [], []
    out.mkdir(exist_ok=True, parents=True)
    for rec in read(index):
        run = rec["历史运行"]
        stage = runs / run
        if not stage.resolve().is_relative_to(runs.resolve()):
            raise ValueError("Run is outside the archive")
        blind, key = build_real_run_calibration_packet(stage, max_items=10000)
        report = json.loads((stage / ".bench_control/eval/programmatic_report.json").read_text())
        expected, deleted = changes(report["delta_audit"])
        entries = blind["items"]
        received, removed = set(), set()
        modes = Counter()
        count = Counter()
        for e in entries:
            s = e["candidate_artifact_summary"]
            modes[s["receipt_mode"]] += 1
            received.update(s["committed_entity_keys"])
            removed.update(s["deleted_entity_keys"])
            count["probe"] += bool(s["programmatic_probe"])
            count["sealed"] += bool(key["provenance_by_item"][e["item_id"]]["paradigm"])
            count["exchanges"] += len(s["key_exchanges"])
            count["pages"] += len(e["evidence_excerpts"])
            count["unavailable"] += s["unresolved_citations"]
            details.append(
                dict(
                    run=run,
                    item=e["item_id"],
                    mode=s["receipt_mode"],
                    target=e["target_id"],
                    changed=len(s["committed_entity_keys"]),
                    exchanges=len(s["key_exchanges"]),
                    pages=len(e["evidence_excerpts"]),
                    unavailable=s["unresolved_citations"],
                )
            )
        proc_count = sum(k.startswith("process/") for k in received)
        reconciled.append(
            dict(
                run=run,
                items=len(entries),
                manifest=rec["提交清单"],
                processes=proc_count,
                all_changes=len(received),
                deleted=len(removed),
                matches_original=(
                    received == expected
                    and deleted == removed
                    and proc_count == int(rec["新增过程"]) + int(rec["修改过程"])
                ),
                changed=modes["changed"],
                unassigned=modes["unassigned"],
                declines=modes["declined"],
                probes=count["probe"],
                sealed=count["sealed"],
                exchanges=count["exchanges"],
                pages=count["pages"],
                missing=count["unavailable"],
                packet=blind["packet_sha256"],
            )
        )
    save(out / "receipt_audit.csv", reconciled)
    save(out / "receipt_items.csv", details)
    result = {
        k: sum(r[k] for r in reconciled)
        for k in (
            "items",
            "processes",
            "all_changes",
            "matches_original",
            "changed",
            "unassigned",
            "declines",
            "probes",
            "sealed",
            "exchanges",
            "pages",
            "missing",
        )
    }
    result.update(runs=len(reconciled), modes=dict(Counter(x["mode"] for x in details)))
    dump(out / "receipt_audit.json", result)
    if (
        result["runs"] != result["matches_original"]
        or result["items"] != result["probes"]
        or result["items"] != result["sealed"]
    ):
        raise ValueError("Receipt reconciliation failed. Inspect receipt_audit.csv")
    print(result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--index", type=Path, required=True)
    p.add_argument("--runs", type=Path, default=Path("runs/set_a_calib"))
    p.add_argument("--out", type=Path, required=True)
    audit(**vars(p.parse_args()))

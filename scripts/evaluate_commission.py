"""Trusted offline adapter for one immutable submission or the six development archives.

No API, no review calls, no original stage updates. For review, share only
review_packet.json and its review_materials/ directory. Re-run on the exact host inputs with the returned review.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import ROOT, dump, save
from lci_bench.commission import evaluate, paired_table
from lci_bench.programmatic_checks import build_programmatic_verification_pack
from lci_bench.receipts import changes
from lci_bench.use_checks import ports
from lci_bench.use_replay import Replay
from lci_bench.work_orders import collect_local, digest, checked_path


def load(f):
    return json.loads(f.read_text(encoding="utf-8"))


def write(out, result):
    out.mkdir(parents=True, exist_ok=True)
    for n, doc in result.items():
        if n not in {"scorecard", "downstream_diff"}:
            if n == "review_materials":
                (out / n).mkdir(exist_ok=True)
                for key, content in doc.items():
                    if digest(content) != key:
                        raise ValueError("Invalid material digest")
                    dump(out / n / (key + ".json"), content)
                continue
            dump(out / (n + ".json"), doc)
    save(out / "scorecard.csv", [result["scorecard"]])
    dump(out / "downstream_diff.json", result["downstream_diff"])
    save(
        out / "downstream_diff.csv",
        [
            dict(
                id=r["id"],
                intent=r["intent"],
                status=r["status"],
                before=r["before"]["reason"],
                after=r["after"]["reason"],
                scope=r["after"]["scope"],
                full_lcia=r["after"]["full_lcia"],
            )
            for r in result["downstream_diff"]
        ],
        fields=["id", "intent", "status", "before", "after", "scope", "full_lcia"],
    )


def single(args):
    before, after = args.before.resolve(), args.after.resolve()
    contract = load(args.contract)
    order = load(args.order)
    if (
        not contract.get("initial_sha256")
        or order["request_digest"] != contract["request_digest"]
        or contract.get("delivery") != order["delivery"]
    ):
        raise ValueError("Require a frozen input snapshot, work order and matching host contract")
    submission = args.submission.resolve()
    manifest = load(checked_path(submission, "submission_manifest.json"))
    x, y = Replay(before), Replay(after)
    checks = build_programmatic_verification_pack(
        db_dir=before,
        staging_dir=submission / "staging",
        corpus_dir=args.corpus,
        manifest=manifest,
        before_store=before,
        after_store=after,
        pinned_keys=contract.get("pinned", []),
        authorized_modify_keys=contract.get("authorized_modifications", []),
    )
    delta = checks["delta_scan"]
    changed, _ = changes(delta)
    observed = {k: digest(y.cache.get_payload(k)) for k in sorted(changed)}
    receipt = collect_local(order, submission, actual_candidates=observed)
    result = evaluate(
        contract=contract,
        manifest=manifest,
        before=x,
        after=y,
        delta=delta,
        state_ok=checks["state_closure"]["ok"],
        state_issues=checks["state_closure"]["issues"],
        corpus=args.corpus,
        report=checked_path(submission, "report.md").read_bytes().decode("utf-8"),
        receipt=receipt,
        protection=checks["non_regression_probe"],
        evidence_root=args.corpus,
        materials=order["materials"],
        review=load(args.review) if args.review else None,
        panel=args.panel,
        author=args.author,
    )
    result["receipt"] = receipt
    write(args.out, result)


def archives(out):
    from scripts.workbench_examples import ARMS, GY, stage

    probes = load(out / "cases/CASE-001/private/consumer_tests.json")
    target = out / "checks/commission"
    ledger, gate, checklist, summaries, costs = [], [], [], {}, []
    for family in ("Astra", "Neon"):
        for arm, name in ARMS.items():
            p = stage(family, arm)
            ctrl = p / ".bench_control"
            w = p / "workspace"
            before, after = Replay(ctrl / "db_before_snapshot"), Replay(w / "db")
            request = load(w / "public_goal.json")
            targets = []
            for k in request["subsystem_audit_scope"]["candidate_process_keys"]:
                refs = [x for x in ports(before.cache.get_payload(k)) if x["reference"]]
                t = {
                    "id": k,
                    "request": request["subsystem_audit_scope"]["audit_instruction"],
                    "allowed": ["supply", "reuse", "limited", "decline", "report"],
                }
                if len(refs) == 1:
                    t.update({a: refs[0][a] for a in ("flow", "direction")})
                if k.startswith(GY + "@"):
                    t["probes"] = [q["id"] for q in probes]
                targets.append(t)
            contract = {"id": "CASE-001", "uses": targets, "request": request, "probes": probes}
            tech = load(ctrl / "eval/programmatic_report.json")
            m = load(w / "submission_manifest.json")
            result = evaluate(
                contract=contract,
                manifest=m,
                before=before,
                after=after,
                state_ok=tech["state_gate_ok"],
                state_issues=tech["state_gate_issues"],
                delta=tech["delta_audit"],
                corpus=w / "corpus",
                historical=True,
            )
            # Stable anonymous file ID. Identity belongs only to the host ledger.
            uid = result["verdict"]["packet_sha256"][:14]
            write(target / uid, result)
            v = result["verdict"]
            score = result["scorecard"]
            summaries[family, arm] = score
            stats = Counter(x["origin"] for x in v["gate_findings"])
            ledger.append(
                {
                    "sample": uid,
                    "family": family,
                    "arm": name,
                    **score,
                    "original_gate": tech["state_gate_ok"],
                    **{k: stats[k] for k in ("inherited", "candidate", "unresolved")},
                }
            )
            gate.extend({"sample": uid, **x} for x in v["gate_findings"])
            for r in result["obligation_checks"]:
                checklist.append(
                    {"sample": uid, **{k: z for k, z in r.items() if k not in {"details", "numbers"}}}
                )
            for s in (1, 2, 3):
                native = p.parent.parent / ("s" + str(s)) / arm / ".bench_control/native_result.json"
                if native.is_file():
                    te = load(native).get("telemetry") or {}
                    costs.append(
                        {
                            "family": family,
                            "paradigm": name,
                            "stage": s,
                            **{
                                k: te.get(k)
                                for k in ("wall_time_seconds", "total_tokens", "cached_tokens", "cost_usd")
                            },
                        }
                    )
    save(target / "scorecard.csv", ledger)
    save(target / "gate_findings.csv", gate)
    save(target / "obligation_checks.csv", checklist)
    save(target / "costs.csv", costs)
    dump(
        target / "paired.json",
        {
            family: paired_table([summaries[family, "A"]], [summaries[family, "G"]])
            for family in ("Astra", "Neon")
        },
    )
    print(
        {
            "archives": len(ledger),
            "reviewed": sum(r["review"] == "received" for r in ledger),
            "findings": dict(Counter(r["origin"] for r in gate)),
            "uses": len(checklist),
        }
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--archives", action="store_true")
    for item in ("contract", "order", "before", "after", "submission", "corpus", "review"):
        ap.add_argument("--" + item, type=Path)
    ap.add_argument("--panel", action="append", default=[])
    ap.add_argument("--author", default="")
    args = ap.parse_args()
    dest = args.out.resolve()
    if not dest.is_relative_to(ROOT / "runs") or any(
        (dest / k).exists() for k in (".bench_control", "workspace", "db")
    ):
        ap.error("Use a separate, local results directory under runs/")
    if args.archives:
        archives(args.out)
    elif all([args.contract, args.order, args.before, args.after, args.submission, args.corpus]):
        if any(
            dest.is_relative_to(p.resolve()) for p in (args.before, args.after, args.submission, args.corpus)
        ):
            ap.error("Keep the evaluator output outside submissions and evidence")
        single(args)
    else:
        ap.error("Missing host inputs. Use --archives for the local development examples.")

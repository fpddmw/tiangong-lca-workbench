#!/usr/bin/env python3
"""Build 36-item stratified multi-rater blind pack and inter-rater reliability / kappa scorer."""

import csv
import hashlib
import json
from pathlib import Path
import random

from evaluate_capsule_v3 import read, score_extension_v3, score_maintenance_v3, score_static_v3
from native_bench.offline_lca_cli import atomically


ROOT = Path(__file__).resolve().parent
PACK_DIR = ROOT / "out" / "v3_readiness" / "multi_rater_blind_pack"
HELD_DIR = ROOT / "capsules_v3_heldout"
DEV_DIR = ROOT / "capsules_v2_dev"


KAPPA_SCRIPT = '''#!/usr/bin/env python3
"""Compute raw agreement %, Cohen's kappa + 95% bootstrap CI, Fleiss' kappa, and disagreements."""

import argparse
import csv
import json
from pathlib import Path
import random


def load_ratings(csv_path: Path):
    with csv_path.open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return {r["blind_id"]: r for r in rows}


def cohen_kappa(y1, y2):
    assert len(y1) == len(y2) and len(y1) > 0
    n = len(y1)
    labels = sorted(set(y1) | set(y2))
    po = sum(a == b for a, b in zip(y1, y2)) / n
    pe = sum((y1.count(c) / n) * (y2.count(c) / n) for c in labels)
    if abs(1.0 - pe) < 1e-12:
        return 1.0 if abs(po - 1.0) < 1e-12 else 0.0
    return (po - pe) / (1.0 - pe)


def bootstrap_kappa_ci(y1, y2, *, n_boot=2000, seed=42):
    rng = random.Random(seed)
    n = len(y1)
    vals = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        s1 = [y1[i] for i in idx]
        s2 = [y2[i] for i in idx]
        vals.append(cohen_kappa(s1, s2))
    vals.sort()
    return vals[int(0.025 * n_boot)], vals[int(0.975 * n_boot)]


def fleiss_kappa(ratings_per_item):
    """Exact Fleiss' kappa across M raters for categorical judgments."""
    n = len(ratings_per_item)
    m = len(ratings_per_item[0])
    cats = sorted({c for row in ratings_per_item for c in row})
    p_j = {c: sum(row.count(c) for row in ratings_per_item) / (n * m) for c in cats}
    p_bar = sum(
        (sum(row.count(c) ** 2 for c in cats) - m) / (m * (m - 1))
        for row in ratings_per_item
    ) / n
    p_e = sum(v ** 2 for v in p_j.values())
    if abs(1.0 - p_e) < 1e-12:
        return 1.0
    return (p_bar - p_e) / (1.0 - p_e)


def evaluate_sheets(r1_csv: Path, r2_csv: Path, *, oracle_json: Path = None):
    r1 = load_ratings(r1_csv)
    r2 = load_ratings(r2_csv)
    common = sorted(set(r1) & set(r2))
    y1 = [r1[k]["overall_scientific_pass"].strip().upper() for k in common]
    y2 = [r2[k]["overall_scientific_pass"].strip().upper() for k in common]
    raw_agree = sum(a == b for a, b in zip(y1, y2)) / len(common)
    ck = cohen_kappa(y1, y2)
    ci_lo, ci_hi = bootstrap_kappa_ci(y1, y2)
    fk = fleiss_kappa([[a, b] for a, b in zip(y1, y2)])
    disagreements = [
        {"blind_id": k, "rater1": r1[k], "rater2": r2[k]}
        for k, a, b in zip(common, y1, y2)
        if a != b
    ]
    out = {
        "n_items": len(common),
        "raw_agreement_rate": raw_agree,
        "cohens_kappa": ck,
        "cohens_kappa_ci95": [ci_lo, ci_hi],
        "fleiss_kappa": fk,
        "disagreement_count": len(disagreements),
        "disagreements": disagreements,
    }
    if oracle_json and oracle_json.is_file():
        ora = {row["blind_id"]: row["evaluator_pass"] for row in json.loads(oracle_json.read_text())}
        adjudicated = []
        for k in common:
            # Unanimous rating compared against sealed evaluator verdict for Gate-0 calibration reporting
            if r1[k]["overall_scientific_pass"].strip().upper() == r2[k]["overall_scientific_pass"].strip().upper():
                adjudicated.append((k, r1[k]["overall_scientific_pass"].strip().upper() == "PASS", bool(ora.get(k))))
        if adjudicated:
            out["unanimous_vs_evaluator_agreement"] = sum(a == b for _, a, b in adjudicated) / len(adjudicated)
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--r1", type=Path, required=True)
    p.add_argument("--r2", type=Path, required=True)
    p.add_argument("--oracle", type=Path, default=None)
    p.add_argument("--out", type=Path, default=None)
    args = p.parse_args()
    res = evaluate_sheets(args.r1, args.r2, oracle_json=args.oracle)
    if args.out:
        args.out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "disagreements"}, indent=2))


if __name__ == "__main__":
    main()
'''


def _collect_36_items():
    """Sample 36 stratified items across D1-D4 & H1-H8 covering Stages 1, 2, and 3 (~50% pass / ~50% adversarial defect)."""
    pool_pass = []
    pool_fail = []
    caps = [p for p in sorted(DEV_DIR.glob("*")) if p.is_dir() and (p / "private/self_test_cases.json").is_file()] + sorted(HELD_DIR.glob("H*"))
    for cdir in caps:
        priv = cdir / "private"
        contract = read(priv / "v2_contract.json")
        tests = json.loads((priv / "self_test_cases.json").read_text(encoding="utf-8"))
        for item in tests:
            model = read(priv / item["model"])
            st = item["stage"]
            if st == "build":
                got = score_static_v3(contract, model)
                passed = bool(got["admissible"])
            elif st == "reuse":
                prior = read(priv / item["prior"])
                got = score_extension_v3(contract, prior, model)
                passed = bool(got["Extension_Pass"])
            else:
                prior = read(priv / item["prior"])
                got = score_maintenance_v3(contract, prior, model)
                passed = bool(got["Exact_Scope_Update_Pass"])

            rec = {
                "source_capsule": cdir.name,
                "case_id": item["id"],
                "stage": st,
                "case_class": item["class"],
                "evaluator_pass": passed,
                "summary_metrics": {
                    k: got.get(k)
                    for k in ("admissible", "VSCR_sci", "Obligation_Adm", "Extension_Pass", "Exact_Scope_Update_Pass", "Fault_Vector_6D")
                    if k in got
                },
                "task_request": json.loads((cdir / "public_task/inputs" / f"{st}.json").read_text(encoding="utf-8")).get("request", ""),
                "candidate_artifact": json.loads((priv / item["model"]).read_text(encoding="utf-8")),
            }
            if passed:
                pool_pass.append(rec)
            else:
                pool_fail.append(rec)

    # Ensure balanced 18 pass + 18 defect stratified over capsules and stages
    rng = random.Random(202701)
    rng.shuffle(pool_pass)
    rng.shuffle(pool_fail)

    selected = []
    for st in ("build", "reuse", "update"):
        sp = [r for r in pool_pass if r["stage"] == st]
        sf = [r for r in pool_fail if r["stage"] == st]
        selected.extend(sp[:6])
        selected.extend(sf[: max(0, min(6, len(sf)))])

    # Top up to exact 36 from remaining pools without duplicate (source_capsule, case_id)
    used = {(r["source_capsule"], r["case_id"]) for r in selected}
    for r in pool_fail + pool_pass:
        if len(selected) >= 36:
            break
        key = (r["source_capsule"], r["case_id"])
        if key not in used:
            used.add(key)
            selected.append(r)

    rng.shuffle(selected)
    assert len(selected) == 36, f"Expected 36 items, got {len(selected)}"
    return selected[:36]


def main():
    PACK_DIR.mkdir(parents=True, exist_ok=True)
    items = _collect_36_items()

    public_items = []
    oracle_key = []
    for idx, rec in enumerate(items, 1):
        bid = f"BLIND-{idx:02d}"
        public_items.append({
            "blind_id": bid,
            "stage": rec["stage"],
            "task_request": rec["task_request"],
            "candidate_artifact": rec["candidate_artifact"],
        })
        oracle_key.append({
            "blind_id": bid,
            "source_capsule": rec["source_capsule"],
            "case_id": rec["case_id"],
            "stage": rec["stage"],
            "case_class": rec["case_class"],
            "evaluator_pass": rec["evaluator_pass"],
            "summary_metrics": rec["summary_metrics"],
        })

    atomically(PACK_DIR / "review_items.json", public_items)
    atomically(PACK_DIR / "oracle_key_DO_NOT_SHARE_WITH_RATERS.json", oracle_key)

    headers = [
        "blind_id",
        "stage",
        "overall_scientific_pass",  # PASS / FAIL
        "unit_and_balance_ok",      # YES / NO
        "boundary_and_pin_ok",      # YES / NO / NA
        "severity_0_to_3",
        "primary_defect_code",
        "rationale_notes",
    ]
    for sheet_name in ("rater1_sheet.csv", "rater2_sheet.csv"):
        with (PACK_DIR / sheet_name).open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(headers)
            for row in public_items:
                w.writerow([row["blind_id"], row["stage"], "", "", "", "", "", ""])

    with (PACK_DIR / "adjudication_sheet.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["blind_id", "rater1_pass", "rater2_pass", "adjudicated_pass", "adjudication_rationale"])

    kappa_path = PACK_DIR / "compute_interrater_kappa.py"
    kappa_path.write_text(KAPPA_SCRIPT, encoding="utf-8")
    kappa_path.chmod(0o755)

    # Synthetic self-test of compute_interrater_kappa.py (2 deliberate disagreements out of 36)
    import importlib.util
    spec = importlib.util.spec_from_file_location("kappa_mod", str(kappa_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    syn_dir = PACK_DIR / "_synthetic_selftest"
    syn_dir.mkdir(exist_ok=True)
    for rater_id, flip_idxs in (("r1", set()), ("r2", {2, 17})):
        with (syn_dir / f"{rater_id}.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(headers)
            for i, key_row in enumerate(oracle_key):
                lbl = "PASS" if key_row["evaluator_pass"] else "FAIL"
                if i in flip_idxs:
                    lbl = "FAIL" if lbl == "PASS" else "PASS"
                w.writerow([key_row["blind_id"], key_row["stage"], lbl, "YES", "YES", "0", "", "synthetic"])
    synth_res = mod.evaluate_sheets(
        syn_dir / "r1.csv",
        syn_dir / "r2.csv",
        oracle_json=PACK_DIR / "oracle_key_DO_NOT_SHARE_WITH_RATERS.json",
    )
    assert synth_res["n_items"] == 36
    assert synth_res["disagreement_count"] == 2
    assert synth_res["cohens_kappa"] > 0.85
    import hashlib
    items_sha = hashlib.sha256((PACK_DIR / "review_items.json").read_bytes()).hexdigest()
    atomically(ROOT / "out/v3_readiness/multirater_self_test.json", {**synth_res, "review_items_sha256": items_sha, "status": "passed"})
    print(f"36-item blind pack generated; synthetic kappa check={synth_res['cohens_kappa']:.3f} "
          f"(CI95={synth_res['cohens_kappa_ci95'][0]:.3f}..{synth_res['cohens_kappa_ci95'][1]:.3f}, "
          f"agree={synth_res['raw_agreement_rate']:.3f})")


if __name__ == "__main__":
    main()

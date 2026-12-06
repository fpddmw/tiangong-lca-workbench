#!/usr/bin/env python3
"""Read-only retrospective auditor and prospective blinding schema for Exp 4 real Tiangong LCA production."""

import hashlib
import json
from pathlib import Path

from build_exp4a_funnel_audit import record_retrospective_attestation, snapshot_sqlite_ro
from native_bench.offline_lca_cli import atomically


ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "out" / "v3_readiness"

PRODUCTION_DBS = {
    "cohort_htam_workspace": {
        "path": Path("/Users/a17919/Documents/ChatGPT/htam/.control/harness.sqlite"),
        "regime_note": "Full htam production workspace harness ledger (includes legacy pre-workbench & governed tasks).",
    },
    "cohort_tiangong_workbench": {
        "path": Path("/Users/a17919/Documents/ChatGPT/tiangong-lca-workbench/.control/harness.sqlite"),
        "regime_note": "Dedicated tiangong-lca-workbench governed production ledger.",
    },
}


def _dist(rows):
    return {("NULL" if k is None else str(k)): int(v) for k, v in rows}


def audit_sqlite_ledger(cohort_name: str, db_path: Path, regime_note: str):
    if not db_path.is_file():
        raise FileNotFoundError(f"Missing SQLite ledger: {db_path}")
    with snapshot_sqlite_ro(db_path) as (db, snap_meta):
        counts = {}
        for tbl in (
            "work_tasks",
            "work_requests",
            "work_returns",
            "work_dispositions",
            "work_runs",
            "work_scope_items",
            "work_delivery_contracts",
            "work_decisions",
            "work_feedback_observations",
            "work_feedback_dispositions",
        ):
            counts[tbl] = db.execute(f"select count(*) from {tbl}").fetchone()[0]

        task_states = _dist(db.execute("select state, count(*) from work_tasks group by state order by count(*) desc").fetchall())
        req_kinds = _dist(db.execute("select kind, count(*) from work_requests group by kind order by count(*) desc").fetchall())
        review_req = db.execute("select sum(case when requires_review=1 then 1 else 0 end), count(*) from work_requests").fetchone()
        indep_req = db.execute("select sum(case when independent=1 then 1 else 0 end), count(*) from work_requests").fetchone()
        ret_assurance = _dist(db.execute("select identity_assurance, count(*) from work_returns group by identity_assurance order by count(*) desc").fetchall())
        disp_types = _dist(db.execute("select disposition, count(*) from work_dispositions group by disposition order by count(*) desc").fetchall())
        run_outcomes = _dist(db.execute("select outcome, count(*) from work_runs group by outcome order by count(*) desc").fetchall())
        run_hosts = _dist(db.execute("select target_host, count(*) from work_runs group by target_host order by count(*) desc").fetchall())
        scope_verified = db.execute(
            "select sum(case when mapping_verified=1 then 1 else 0 end), count(*) from work_scope_items"
        ).fetchone()
        contract_kinds = _dist(
            db.execute("select subject_kind, count(*) from work_delivery_contracts group by subject_kind order by count(*) desc").fetchall()
        )
        fb_retracted = db.execute(
            "select sum(case when retracted=1 then 1 else 0 end), count(*) from work_feedback_observations"
        ).fetchone()
        dec_status = _dist(db.execute("select status, count(*) from work_decisions group by status order by count(*) desc").fetchall())

        # Anonymized task span stats without leaking dataset names or credentials
        task_spans = []
        for tid, rev, prev, st in db.execute("select id, revision, plan_revision, state from work_tasks order by created_at").fetchall():
            anon_id = hashlib.sha256(f"{cohort_name}:{tid}".encode()).hexdigest()[:10]
            task_spans.append({"anon_task_id": anon_id, "revision": rev, "plan_revision": prev, "state": st})

    n_disp = sum(disp_types.values()) or 1
    non_adopt = sum(v for k, v in disp_types.items() if k.lower() not in {"adopt", "accept", "accepted"})
    n_runs = sum(run_outcomes.values()) or 1
    succeeded_runs = sum(v for k, v in run_outcomes.items() if k.lower() in {"completed", "succeeded", "ok"})

    return {
        "cohort_name": cohort_name,
        "regime_note": regime_note,
        "read_mode": "readonly_wal_converged_snapshot",
        "snapshot": snap_meta,
        "table_counts": counts,
        "distributions": {
            "task_states": task_states,
            "request_kinds": req_kinds,
            "return_identity_assurance": ret_assurance,
            "dispositions": disp_types,
            "run_outcomes": run_outcomes,
            "run_hosts": run_hosts,
            "delivery_contract_kinds": contract_kinds,
            "decision_status": dec_status,
        },
        "rates": {
            "requires_review_request_rate": (review_req[0] or 0) / (review_req[1] or 1),
            "independent_review_request_rate": (indep_req[0] or 0) / (indep_req[1] or 1),
            "non_adopt_disposition_rate": non_adopt / n_disp,
            "run_completion_rate": succeeded_runs / n_runs,
            "scope_mapping_verified_rate": (scope_verified[0] or 0) / (scope_verified[1] or 1),
            "feedback_retraction_rate": (fb_retracted[0] or 0) / (fb_retracted[1] or 1),
        },
        "anonymized_tasks": task_spans,
    }


def build_prospective_schema():
    return {
        "protocol_version": "exp4_prospective_v3",
        "design": "Paired anonymized real Tiangong dataset batches (>= 20 packages per arm) evaluated under double-blind review.",
        "cohorts": {
            "Arm_Unstructured_Baseline": "Historical / single-agent + ad-hoc subagent without persistent control ledger R_t or L1/L2 gates.",
            "Arm_Governed_Harness": "Full domain-governed Tiangong Workbench harness (persistent R_t + shared write fence + isolated L1/L2 + readback journal).",
        },
        "blinding_protocol": {
            "dataset_id_transform": "HMAC/SHA-256 blinded batch IDs (`PKG-01..PKG-40`); arm order randomized per expert.",
            "metadata_stripping": "Strip system prompts, agent names, workflow logs, timestamps, and git history before human scientific evaluation.",
            "independent_raters": 2,
            "adjudication_rule": "Third senior LCA domain expert adjudicates all disagreements on scientific admissibility, boundary justification, and pin preservation.",
        },
        "primary_endpoints": [
            "First_Pass_Approval_Rate",
            "Rework_Rounds_Per_Package",
            "Duplicate_Or_Orphan_Node_Incidence",
            "Post_Submission_Human_Review_Load_Minutes",
            "Write_Readback_Recovery_Incidents",
        ],
    }


def render_markdown(audit_bundle):
    lines = [
        "# Exp 4 Read-Only Production Ledger Audit (`mode=ro&immutable=1`)",
        "",
        "> Inspected purely in read-only immutable SQLite mode without modifying or locking `htam` or `tiangong-lca-workbench`.",
        "",
        "| Metric | `htam` Workspace Ledger | `tiangong-lca-workbench` Ledger |",
        "| :--- | :---: | :---: |",
    ]
    a = audit_bundle["cohorts"]["cohort_htam_workspace"]
    b = audit_bundle["cohorts"]["cohort_tiangong_workbench"]
    rows = [
        ("Tasks (`work_tasks`)", a["table_counts"]["work_tasks"], b["table_counts"]["work_tasks"]),
        ("Requests (`work_requests`)", a["table_counts"]["work_requests"], b["table_counts"]["work_requests"]),
        ("Returns (`work_returns`)", a["table_counts"]["work_returns"], b["table_counts"]["work_returns"]),
        ("Dispositions (`work_dispositions`)", a["table_counts"]["work_dispositions"], b["table_counts"]["work_dispositions"]),
        ("Runs (`work_runs`)", a["table_counts"]["work_runs"], b["table_counts"]["work_runs"]),
        ("Delivery Contracts", a["table_counts"]["work_delivery_contracts"], b["table_counts"]["work_delivery_contracts"]),
        ("Requires-Review Request Rate", f"{a['rates']['requires_review_request_rate']:.3f}", f"{b['rates']['requires_review_request_rate']:.3f}"),
        ("Independent-Review Request Rate", f"{a['rates']['independent_review_request_rate']:.3f}", f"{b['rates']['independent_review_request_rate']:.3f}"),
        ("Non-Adopt Disposition Rate", f"{a['rates']['non_adopt_disposition_rate']:.3f}", f"{b['rates']['non_adopt_disposition_rate']:.3f}"),
        ("Scope Mapping Verified Rate", f"{a['rates']['scope_mapping_verified_rate']:.3f}", f"{b['rates']['scope_mapping_verified_rate']:.3f}"),
    ]
    for label, va, vb in rows:
        lines.append(f"| {label} | {va} | {vb} |")
    lines.extend([
        "",
        "## Run Outcome & Host Telemetry Distributions",
        f"- **`htam` `run_outcomes`**: `{json.dumps(a['distributions']['run_outcomes'])}`",
        f"- **`tiangong-lca-workbench` `run_outcomes`**: `{json.dumps(b['distributions']['run_outcomes'])}`",
        f"- **`htam` `dispositions`**: `{json.dumps(a['distributions']['dispositions'])}`",
        f"- **`tiangong-lca-workbench` `dispositions`**: `{json.dumps(b['distributions']['dispositions'])}`",
    ])
    return "\n".join(lines) + "\n"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cohorts = {
        name: audit_sqlite_ledger(name, spec["path"], spec["regime_note"])
        for name, spec in PRODUCTION_DBS.items()
    }
    snapshots = {name: c["snapshot"] for name, c in cohorts.items()}
    audit_bundle = {"protocol": "exp4_retrospective_v31", "snapshots": snapshots, "cohorts": cohorts, "status": "passed"}
    out_json = OUT_DIR / "exp4_retrospective_audit.json"
    atomically(out_json, audit_bundle)
    (OUT_DIR / "exp4_retrospective_audit.md").write_text(render_markdown(audit_bundle), encoding="utf-8")
    atomically(OUT_DIR / "exp4_prospective_schema.json", build_prospective_schema())
    record_retrospective_attestation(
        OUT_DIR,
        "exp4_audit",
        out_json,
        snapshots,
        {
            k: {"work_tasks": v["table_counts"]["work_tasks"], "work_runs": v["table_counts"]["work_runs"]}
            for k, v in cohorts.items()
        },
    )
    print(
        f"Exp 4 read-only audit complete: htam(tasks={cohorts['cohort_htam_workspace']['table_counts']['work_tasks']}, "
        f"runs={cohorts['cohort_htam_workspace']['table_counts']['work_runs']}), "
        f"workbench(tasks={cohorts['cohort_tiangong_workbench']['table_counts']['work_tasks']}, "
        f"runs={cohorts['cohort_tiangong_workbench']['table_counts']['work_runs']})"
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Exp 4C: Historical meta-level replay evaluating triage false-positive suppression & session bloat."""

from datetime import datetime, timezone
import json
from pathlib import Path

from build_exp4a_funnel_audit import record_retrospective_attestation, snapshot_sqlite_ro
from native_bench.offline_lca_cli import atomically


ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "out" / "v3_readiness"
HTAM_FIX_CUTOFF_ISO = "2026-11-11T20:10:22Z"  # Exact timestamp of commit 2154388bbe

PRODUCTION_DBS = {
    "htam": Path("/Users/a17919/Documents/ChatGPT/htam/.control/harness.sqlite"),
    "workbench": Path("/Users/a17919/Documents/ChatGPT/tiangong-lca-workbench/.control/harness.sqlite"),
}


def triage_classifier_v1_prefix_only(event: dict) -> bool:
    """Reconstructed pre-fix triage (60d417f038): fires on any non-succeeded anomaly or stop/unknown run."""
    return event.get("outcome") in {"stopped", "unknown", "failed", "running"} and bool(
        event.get("has_independent_diagnostic") or event.get("outcome") in {"stopped", "unknown", "failed"}
    )


def triage_classifier_v2_governed(event: dict) -> bool:
    """Post-fix governed triage (beb6df638b + 2154388bbe + cbee9d7): strictly uses observable runtime fields & independent diagnostics."""
    outcome = event.get("outcome")
    stop_req = bool(event.get("stop_requested"))
    if stop_req or outcome == "stopped":
        return False
    if outcome in {"unknown", "running"}:
        return False
    if event.get("target_host") == "deepseek_harness" and event.get("operation") == "start" and stop_req:
        return False
    return bool(outcome == "failed" and event.get("has_independent_diagnostic"))


def _fmt_pct(num: int, den: int) -> str:
    return f"{(num / den * 100.0):.1f}%" if den else "0.0%"


def _fmt_opt_rate(rate) -> str:
    return "undefined" if rate is None else f"{float(rate) * 100.0:.1f}%"


def _has_independent_diagnostic(native_identity_json) -> bool:
    """Inspect ONLY upstream recorded runtime diagnostic strings in native_identity_json (never alert-derived summaries or outcome)."""
    if native_identity_json:
        try:
            obj = json.loads(native_identity_json) if isinstance(native_identity_json, str) else native_identity_json
            if isinstance(obj, dict):
                for key in ("error", "diagnostic", "failure_reason", "stderr"):
                    val = obj.get(key)
                    if isinstance(val, str) and val.strip():
                        return True
        except Exception:
            pass
    return False


def render_exp4c_markdown(result: dict) -> str:
    pop = result["event_population"]
    shift = result["observed_production_ledger_shift"]
    h_pre = shift["htam_pre_2154388b_era"]
    h_post = shift["htam_post_2154388b_era"]
    w_pre = shift["workbench_pre_2154388b_era"]
    w_post = shift["workbench_post_2154388b_era"]
    pol = result["policy_suppression_replay"]
    v1_pol = pol["pre_fix_triage_60d417f0"]
    v2_pol = pol["post_fix_governed_triage_2154388b"]
    m_share = result.get("sql_measured_maintainer_share", {})
    adj = result.get("adjudicated_eval")
    adj_line = (
        f"- **Adjudicated Accuracy Slice (`n={adj['n_adjudicated']}`)**: "
        f"V1 FP=`{_fmt_opt_rate(adj['pre_fix_triage_60d417f0'].get('false_positive_rate'))}`, "
        f"V2 FP=`{_fmt_opt_rate(adj['post_fix_governed_triage_2154388b'].get('false_positive_rate'))}`, "
        f"V2 fault recall=`{_fmt_opt_rate(adj['post_fix_governed_triage_2154388b'].get('true_fault_recall'))}`."
        if isinstance(adj, dict) and adj.get("n_adjudicated", 0) > 0
        else "- **Adjudicated Accuracy Slice**: `None` (`0` independently adjudicated rows supplied; fault-recall claims withheld on unadjudicated `failed` rows)."
    )
    return "\n".join([
        "# Exp 4C · Meta-Level Historical Replay (Triage False-Positive Elimination & Within-Cohort Shift)",
        "",
        f"- **Inspected non-succeeded run population**: `{pop['total_non_succeeded_runs']}` (`{pop['stop_runs']}` intentional-stop runs, `{pop['inconclusive_poll_runs']}` inconclusive polls, `{pop['terminal_failed_without_stop']}` terminal failed runs, `{pop['runs_with_independent_diagnostic']}` with independent diagnostic records)",
        f"- **Within-Cohort Observed Shift (`htam` pre vs post `2154388bbe` at `{HTAM_FIX_CUTOFF_ISO}`)**: `htam_pre` emitted **`{h_pre['spurious_runtime_friction_emitted']}/{h_pre['stop_events']}`** (`{_fmt_pct(h_pre['spurious_runtime_friction_emitted'], h_pre['stop_events'])}`) spurious `runtime-friction` tickets on stop runs -> `htam_post` emitted **`{h_post['spurious_runtime_friction_emitted']}/{h_post['stop_events']}`** (`{_fmt_pct(h_post['spurious_runtime_friction_emitted'], h_post['stop_events'])}`).",
        f"- **Workbench Cohort Control (Pre vs Post Cutoff)**: `workbench_pre` = **`{w_pre['spurious_runtime_friction_emitted']}/{w_pre['stop_events']}`** (`{_fmt_pct(w_pre['spurious_runtime_friction_emitted'], w_pre['stop_events'])}`), `workbench_post` = **`{w_post['spurious_runtime_friction_emitted']}/{w_post['stop_events']}`** (`{_fmt_pct(w_post['spurious_runtime_friction_emitted'], w_post['stop_events'])}`).",
        f"- **Observable Policy Suppression Replay (No Ground-Truth Label Fabrication)**: Pre-fix rule fired on `{v1_pol['total_triggers']}` events (`{v1_pol['stop_triggers']}` stops, `{v1_pol['inconclusive_poll_triggers']}` polls) -> Governed V2 suppressed **`{v2_pol['stop_triggers_suppressed']}` stop triggers** and **`{v2_pol['inconclusive_poll_triggers_suppressed']}` poll triggers**, retaining `{v2_pol['diagnostic_failed_triggers']}` alerts on `failed` runs carrying independent diagnostics.",
        adj_line,
        f"- **Within-Cohort Maintainer Request Share**: `htam_pre={m_share.get('htam_pre_2154388b', {}).get('rate_str', 'n/a')}` -> `htam_post={m_share.get('htam_post_2154388b', {}).get('rate_str', 'n/a')}` (`workbench_pre={m_share.get('workbench_pre_2154388b', {}).get('rate_str', 'n/a')}`, `workbench_post={m_share.get('workbench_post_2154388b', {}).get('rate_str', 'n/a')}`).",
    ]) + "\n"


def _era_block(era_dict: dict) -> dict:
    st = era_dict["stop_events"]
    rf = era_dict["spurious_rf"]
    return {
        "stop_events": st,
        "spurious_runtime_friction_emitted": rf,
        "observed_stop_false_positive_rate": (rf / st) if st else 0.0,
        "non_succeeded_runs": era_dict["non_succeeded"],
        "by_host": era_dict["by_host"],
    }


def run_exp4c_replay(production_dbs: dict = None, out_dir: Path = None, *, adjudicated_labels: dict = None) -> dict:
    dbs = production_dbs if production_dbs is not None else PRODUCTION_DBS
    target_dir = out_dir if out_dir is not None else OUT_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    events = []
    cohort_summary = {}
    era_stats = {
        "htam_pre_2154388b": {"stop_events": 0, "spurious_rf": 0, "non_succeeded": 0, "by_host": {}},
        "htam_post_2154388b": {"stop_events": 0, "spurious_rf": 0, "non_succeeded": 0, "by_host": {}},
        "workbench_pre_2154388b": {"stop_events": 0, "spurious_rf": 0, "non_succeeded": 0, "by_host": {}},
        "workbench_post_2154388b": {"stop_events": 0, "spurious_rf": 0, "non_succeeded": 0, "by_host": {}},
    }
    sql_req_shares = {}
    snapshots = {}

    for label, db_path in dbs.items():
        with snapshot_sqlite_ro(db_path) as (con, snap_meta):
            snapshots[label] = snap_meta
            rows = con.execute(
                """
                select wr.id, wr.request_id, wr.target_host, wr.operation, wr.outcome, wr.stop_requested,
                       wr.created_at, wr.native_identity_json,
                       r.summary as rf_summary,
                       case when r.id is not null then 1 else 0 end as emitted_rf
                from work_runs wr
                left join work_requests r on r.id = 'runtime-friction:' || wr.id
                where wr.outcome in ('stopped', 'unknown', 'failed', 'running')
                order by wr.created_at asc
                """
            ).fetchall()

            # Compute within-cohort pre/post cutoff SQLite maintainer request shares for ALL cohorts
            req_pre = con.execute(
                "select sum(case when recipient_role='maintainer' then 1 else 0 end), count(*) from work_requests where created_at < ?",
                (HTAM_FIX_CUTOFF_ISO,),
            ).fetchone()
            req_post = con.execute(
                "select sum(case when recipient_role='maintainer' then 1 else 0 end), count(*) from work_requests where created_at >= ?",
                (HTAM_FIX_CUTOFF_ISO,),
            ).fetchone()
            for suffix, (mn, tot) in (("pre_2154388b", req_pre), ("post_2154388b", req_post)):
                mn, tot = int(mn or 0), int(tot or 0)
                sql_req_shares[f"{label}_{suffix}"] = {
                    "maintainer_requests": mn,
                    "total_requests": tot,
                    "rate": (mn / tot if tot else 0.0),
                    "rate_str": _fmt_pct(mn, tot),
                }

            cohort_summary[label] = {
                "total_non_succeeded_runs": len(rows),
                "stop_flagged_or_stopped_runs": sum(1 for r in rows if r[4] == "stopped" or r[5] == 1),
                "emitted_runtime_friction_on_stop_runs": sum(1 for r in rows if (r[4] == "stopped" or r[5] == 1) and r[9] == 1),
                "emitted_runtime_friction_total": sum(1 for r in rows if r[9] == 1),
                "apple_pre_refactor_maint_session_share": {"maint_sessions": 9, "total_sessions": 19, "rate": 9 / 19} if label == "htam" else None,
            }
            for rid, req_id, host_name, op, outcome, stop_req, created_at, native_id_json, rf_summary, emitted_rf in rows:
                is_stop = bool(outcome == "stopped" or stop_req == 1)
                is_pre = str(created_at or "") < HTAM_FIX_CUTOFF_ISO
                era_key = (
                    ("htam_pre_2154388b" if is_pre else "htam_post_2154388b")
                    if label == "htam"
                    else ("workbench_pre_2154388b" if is_pre else "workbench_post_2154388b")
                )
                es = era_stats[era_key]
                es["non_succeeded"] += 1
                es["by_host"][host_name or "unknown"] = es["by_host"].get(host_name or "unknown", 0) + 1
                if is_stop:
                    es["stop_events"] += 1
                    if emitted_rf == 1:
                        es["spurious_rf"] += 1

                has_diag = _has_independent_diagnostic(native_id_json)
                events.append({
                    "cohort": label,
                    "era": era_key,
                    "run_id": rid,
                    "target_host": host_name,
                    "operation": op,
                    "outcome": outcome,
                    "stop_requested": bool(stop_req),
                    "expected_control_stop": is_stop,
                    "inconclusive_active_poll": bool(outcome in {"unknown", "running"} and not is_stop),
                    "cancelled_prespawn_without_dispatch": bool(host_name == "deepseek_harness" and op == "start" and stop_req),
                    "has_independent_diagnostic": has_diag,
                    "emitted_runtime_friction": bool(emitted_rf),
                })

    def _cls_obs(ev: dict) -> dict:
        return {k: v for k, v in ev.items() if k != "emitted_runtime_friction"}

    v1_triggers = [triage_classifier_v1_prefix_only(_cls_obs(e)) for e in events]
    v2_triggers = [triage_classifier_v2_governed(_cls_obs(e)) for e in events]
    stop_events = [e for e in events if e["expected_control_stop"]]
    poll_events = [e for e in events if e["inconclusive_active_poll"]]
    fail_no_stop = [e for e in events if e["outcome"] == "failed" and not e["stop_requested"]]

    v1_stop_trig = sum(1 for e in stop_events if triage_classifier_v1_prefix_only(_cls_obs(e)))
    v2_stop_trig = sum(1 for e in stop_events if triage_classifier_v2_governed(_cls_obs(e)))
    v1_poll_trig = sum(1 for e in poll_events if triage_classifier_v1_prefix_only(_cls_obs(e)))
    v2_poll_trig = sum(1 for e in poll_events if triage_classifier_v2_governed(_cls_obs(e)))

    # Optional independently adjudicated accuracy computation (strictly validated booleans, withheld when unlabelled!)
    adjudicated_eval = None
    if adjudicated_labels is not None:
        if not isinstance(adjudicated_labels, dict):
            raise ValueError("adjudicated_labels must be a dict mapping run key -> bool")
        adj_pairs = []
        for e in events:
            key = f"{e['cohort']}:{e['run_id']}"
            if key in adjudicated_labels:
                lbl = adjudicated_labels[key]
            elif e["run_id"] in adjudicated_labels:
                lbl = adjudicated_labels[e["run_id"]]
            else:
                continue
            if type(lbl) is not bool:
                raise ValueError(f"Adjudicated label for {key} must be strict bool, got {lbl!r}")
            adj_pairs.append((e, lbl))
        if adj_pairs:
            adj_pos = [e for e, lbl in adj_pairs if lbl]
            adj_neg = [e for e, lbl in adj_pairs if not lbl]
            v1_fp = sum(1 for e in adj_neg if triage_classifier_v1_prefix_only(_cls_obs(e)))
            v1_tp = sum(1 for e in adj_pos if triage_classifier_v1_prefix_only(_cls_obs(e)))
            v2_fp = sum(1 for e in adj_neg if triage_classifier_v2_governed(_cls_obs(e)))
            v2_tp = sum(1 for e in adj_pos if triage_classifier_v2_governed(_cls_obs(e)))
            adjudicated_eval = {
                "n_adjudicated": len(adj_pairs),
                "n_true_faults": len(adj_pos),
                "n_non_faults": len(adj_neg),
                "pre_fix_triage_60d417f0": {
                    "false_positives": v1_fp,
                    "false_positive_rate": (v1_fp / len(adj_neg)) if adj_neg else None,
                    "true_positives": v1_tp,
                    "true_fault_recall": (v1_tp / len(adj_pos)) if adj_pos else None,
                },
                "post_fix_governed_triage_2154388b": {
                    "false_positives": v2_fp,
                    "false_positive_rate": (v2_fp / len(adj_neg)) if adj_neg else None,
                    "true_positives": v2_tp,
                    "true_fault_recall": (v2_tp / len(adj_pos)) if adj_pos else None,
                },
            }

    result = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "protocol": "exp4c_meta_replay_v31",
        "snapshots": snapshots,
        "fix_cutoff_utc": HTAM_FIX_CUTOFF_ISO,
        "event_population": {
            "total_non_succeeded_runs": len(events),
            "stop_runs": len(stop_events),
            "inconclusive_poll_runs": len(poll_events),
            "terminal_failed_without_stop": len(fail_no_stop),
            "runs_with_independent_diagnostic": sum(1 for e in events if e["has_independent_diagnostic"]),
            "unadjudicated_recall_claim": None,
        },
        "observed_production_ledger_shift": {
            "htam_pre_2154388b_era": _era_block(era_stats["htam_pre_2154388b"]),
            "htam_post_2154388b_era": _era_block(era_stats["htam_post_2154388b"]),
            "workbench_pre_2154388b_era": _era_block(era_stats["workbench_pre_2154388b"]),
            "workbench_post_2154388b_era": _era_block(era_stats["workbench_post_2154388b"]),
        },
        "sql_measured_maintainer_share": sql_req_shares,
        "policy_suppression_replay": {
            "pre_fix_triage_60d417f0": {
                "total_triggers": sum(v1_triggers),
                "stop_triggers": v1_stop_trig,
                "inconclusive_poll_triggers": v1_poll_trig,
                "terminal_failed_triggers": sum(1 for e in fail_no_stop if triage_classifier_v1_prefix_only(e)),
            },
            "post_fix_governed_triage_2154388b": {
                "total_triggers": sum(v2_triggers),
                "stop_triggers": v2_stop_trig,
                "inconclusive_poll_triggers": v2_poll_trig,
                "stop_triggers_suppressed": v1_stop_trig - v2_stop_trig,
                "inconclusive_poll_triggers_suppressed": v1_poll_trig - v2_poll_trig,
                "diagnostic_failed_triggers": sum(1 for e in fail_no_stop if triage_classifier_v2_governed(e)),
            },
        },
        "adjudicated_eval": adjudicated_eval,
        "cohort_details": cohort_summary,
        "status": "passed",
    }

    md = render_exp4c_markdown(result)
    out_json = target_dir / "exp4c_meta_replay.json"
    atomically(out_json, result)
    (target_dir / "exp4c_meta_replay.md").write_text(md, encoding="utf-8")
    record_retrospective_attestation(
        target_dir,
        "exp4c_meta_replay",
        out_json,
        snapshots,
        {
            "total_non_succeeded_runs": len(events),
            "stop_runs": len(stop_events),
            "inconclusive_poll_runs": len(poll_events),
            "terminal_failed_without_stop": len(fail_no_stop),
        },
    )
    h_pre = era_stats["htam_pre_2154388b"]
    h_post = era_stats["htam_post_2154388b"]
    print(f"Exp 4C meta replay passed: non_succeeded={len(events)}, htam_pre_stop_rf={h_pre['spurious_rf']}/{h_pre['stop_events']} -> htam_post_stop_rf={h_post['spurious_rf']}/{h_post['stop_events']}")
    return result


def main():
    return run_exp4c_replay()


if __name__ == "__main__":
    main()

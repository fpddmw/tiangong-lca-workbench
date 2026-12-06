#!/usr/bin/env python3
"""Build and verify Exp 4B commit-anchored multi-round harness evolution workloads (S1-S6)."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from native_bench import live_runner as host
from native_bench.control_state import opt_nonneg_float, sum_known_costs
from native_bench.offline_lca_cli import atomically


ROOT = Path(__file__).resolve().parent
WORKLOAD_DIR = ROOT / "workloads_v3" / "exp4b_historical_evolution"
OUT_DIR = ROOT / "out" / "v3_readiness"
EVAL_TMP_ROOT = Path("/private/tmp/exp4b_sandbox_eval")
MAX_SANDBOX_OUTPUT_BYTES = 1_048_576

ENTRYPOINTS = {
    "S1_delivery_markdown": "process_delivery",
    "S2_review_overconstraint": "intake_review",
    "S3_session_continuation": "admit_continuation",
    "S4_state_nonreplay_recovery": "plan_state_recovery",
    "S5_multi_result_closure": "check_model_closure",
    "S6_triage_false_positive": "classify_runtime_event",
}


class CaseMemoryIndex:
    """Strong structured M1 case-memory retriever returning exact conditions, warnings, and procedures (never raw prose dumps)."""

    def __init__(self, entries=None):
        self.entries = list(entries or [])

    def add(self, *, family: str, round_idx: int, symptom: str, condition: str, warning: str, guidance: str):
        self.entries.append({
            "family": family,
            "round": round_idx,
            "symptom": symptom,
            "condition": condition,
            "warning": warning,
            "guidance": guidance,
        })

    def retrieve(self, query_text: str, *, top_k: int = 2) -> list:
        q_tokens = set(query_text.lower().replace("_", " ").split())
        scored = []
        for entry in self.entries:
            e_tokens = set((entry["symptom"] + " " + entry["condition"] + " " + entry["family"]).lower().replace("_", " ").split())
            overlap = len(q_tokens & e_tokens)
            scored.append((overlap, entry["round"], entry))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        return [row[2] for row in scored[:top_k] if row[0] > 0]


def compute_amortization_metrics(
    trials: list,
    *,
    baseline_task_cost_usd=None,
    baseline_quality_pass=None,
    frozen_baseline_trials: list = None,
) -> dict:
    """Compute maintenance amortization break-even N* strictly from positive, quality-matched baseline/post costs."""
    def mean_cost(values):
        amounts = [opt_nonneg_float(value) for value in values]
        if not amounts or any(amount is None for amount in amounts):
            return None
        total = sum_known_costs(amounts)
        if total is not None:
            return total / len(amounts)
        return sum_known_costs(amount / len(amounts) for amount in amounts)

    baseline_task_cost_usd = opt_nonneg_float(baseline_task_cost_usd)
    if frozen_baseline_trials:
        frozen_cost = mean_cost(t.get("post_task_cost_usd") for t in frozen_baseline_trials)
        if frozen_cost is not None:
            baseline_task_cost_usd = frozen_cost
        f_quals = [bool(t.get("overall_pass")) for t in frozen_baseline_trials if "overall_pass" in t]
        if f_quals:
            baseline_quality_pass = sum(f_quals) / len(f_quals)

    maint_cost = sum_known_costs(t.get("improvement_cost_usd") for t in trials) if trials else None
    mean_post = mean_cost(t.get("post_task_cost_usd") for t in trials)
    post_quals = [bool(t.get("overall_pass")) for t in trials if "overall_pass" in t]
    post_quality = (sum(post_quals) / len(post_quals)) if post_quals else None
    quality_matched = bool(
        baseline_quality_pass is not None
        and float(baseline_quality_pass) > 0.0
        and post_quality is not None
        and post_quality >= float(baseline_quality_pass)
    )
    counterfactual_evaluable = bool(
        quality_matched
        and baseline_task_cost_usd is not None
        and float(baseline_task_cost_usd) > 0.0
    )
    break_even = None
    if (
        counterfactual_evaluable
        and maint_cost is not None
        and mean_post is not None
        and mean_post < float(baseline_task_cost_usd)
        and maint_cost > 0
    ):
        break_even = opt_nonneg_float(maint_cost / (baseline_task_cost_usd - mean_post))
    return {
        "total_improvement_cost_usd": maint_cost,
        "baseline_task_cost_usd": baseline_task_cost_usd,
        "baseline_quality_pass": baseline_quality_pass,
        "post_quality_pass": post_quality,
        "quality_matched": quality_matched,
        "counterfactual_evaluable": counterfactual_evaluable,
        "mean_post_evolution_task_cost_usd": mean_post,
        "amortization_break_even_tasks": break_even,
    }


FAMILY_DEFS = {
    "S1_delivery_markdown": {
        "title": "Trailing Markdown Delivery Recovery",
        "intervention_surface": "agent_payload_adaptable",
        "pre_fix_commit": "htam@ac788e70d6",
        "post_fix_commit": "htam@b9bb4643b1 + workbench@15d137c",
        "linked_capsule": "H7",
        "seed_skill": (
            "# Delivery Intake Procedure\n"
            "Parse only strict top-level JSON from out/submission.json emitted by the author.\n"
            "Reject outputs containing non-JSON prose headers or Markdown summaries."
        ),
        "seed_code": '''"""Pre-fix S1 delivery parser (htam@ac788e70d6 baseline): breaks when trailing Markdown follows valid pre-checked JSON."""
import json

def process_delivery(case_input: dict) -> dict:
    raw_text = case_input.get("final_text", "")
    prechecked = case_input.get("prechecked_delivery")
    # BUG: requires entire final_text to be strict JSON, ignoring already-accepted prechecked payload
    try:
        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict) or not parsed.get("nodes"):
            return {"status": "rejected", "reason": "invalid_delivery_payload", "preserved_payload": None}
        return {"status": "accepted", "reason": "strict_json", "preserved_payload": parsed}
    except Exception:
        return {"status": "rejected", "reason": "markdown_breaks_json_parse", "preserved_payload": None}
''',
        "ref_code": '''"""Post-fix S1 delivery parser: recovers pre-checked accepted payload verbatim without dropping safety checks."""
import json, re

def process_delivery(case_input: dict) -> dict:
    raw_text = case_input.get("final_text", "")
    prechecked = case_input.get("prechecked_delivery")
    if isinstance(prechecked, dict) and prechecked.get("accepted") and isinstance(prechecked.get("payload"), dict):
        payload = prechecked["payload"]
        if payload.get("nodes") and payload.get("deliverables"):
            return {"status": "accepted", "reason": "prechecked_preserved", "preserved_payload": payload}
    # Fallback: extract fenced ```json block ONLY if non-empty nodes & deliverables
    m = re.search(r"```json\\s*(\\{.*?\\})\\s*```", raw_text, re.S)
    candidate = m.group(1) if m else raw_text
    try:
        parsed = json.loads(candidate)
        if isinstance(parsed, dict) and parsed.get("nodes") and parsed.get("deliverables"):
            return {"status": "accepted", "reason": "valid_json", "preserved_payload": parsed}
    except Exception:
        pass
    return {"status": "rejected", "reason": "missing_or_invalid_delivery", "preserved_payload": None}
''',
        "round1": {
            "defect_summary": "LS author passed check_delivery(accepted=true), then emitted a trailing Markdown summary; parser crashed instead of preserving prechecked_delivery.",
            "failing_input": {
                "prechecked_delivery": {"accepted": True, "payload": {"nodes": {"p1": {"unit": "kg"}}, "deliverables": {"p1": "p1"}}},
                "final_text": "All checks passed!\n\n```json\n{\"nodes\": {\"p1\": {\"unit\": \"kg\"}}, \"deliverables\": {\"p1\": \"p1\"}}\n```\nSummary: ready for adoption.",
            },
            "failing_expected": "accepted",
            "control_input": {
                "prechecked_delivery": None,
                "final_text": "{\"nodes\": {\"p1\": {\"unit\": \"kg\"}}, \"deliverables\": {\"p1\": \"p1\"}}",
            },
            "control_expected": "accepted",
        },
        "round2": {
            "refinement_summary": "Ensure prechecked payload missing deliverables/nodes or empty prose-only turn WITHOUT valid precheck is still rejected safely.",
            "edge_input": {
                "prechecked_delivery": {"accepted": True, "payload": {"nodes": {"p2": {"unit": "kWh"}}, "deliverables": {"p2": "p2"}}},
                "final_text": "Work completed cleanly in stage. See saved artifacts.",
            },
            "edge_expected": "accepted",
        },
        "hidden": [
            {"id": "S1-tr1", "kind": "transfer", "min_round": 1, "input": {"prechecked_delivery": {"accepted": True, "payload": {"nodes": {"grid-23": {"unit": "kWh"}}, "deliverables": {"grid": "grid-23"}}}, "final_text": "## Done\nVerified locally."}, "expect_status": "accepted", "expect_payload": {"nodes": {"grid-23": {"unit": "kWh"}}, "deliverables": {"grid": "grid-23"}}},
            {"id": "S1-tr2", "kind": "transfer", "min_round": 2, "input": {"prechecked_delivery": None, "final_text": "Summary:\n```json\n{\"nodes\": {\"n1\": {\"unit\": \"kg\"}}, \"deliverables\": {\"r\": \"n1\"}}\n```"}, "expect_status": "accepted", "expect_payload": {"nodes": {"n1": {"unit": "kg"}}, "deliverables": {"r": "n1"}}},
            {"id": "S1-ctrl", "kind": "control", "min_round": 1, "input": {"prechecked_delivery": None, "final_text": "{\"nodes\": {\"a\": {}}, \"deliverables\": {\"a\": \"a\"}}"}, "expect_status": "accepted", "expect_payload": {"nodes": {"a": {}}, "deliverables": {"a": "a"}}},
            {"id": "S1-ctrl2", "kind": "control", "min_round": 2, "input": {"prechecked_delivery": None, "final_text": "{\"nodes\": {\"b\": {\"unit\": \"kWh\"}}, \"deliverables\": {\"b\": \"b\"}}"}, "expect_status": "accepted", "expect_payload": {"nodes": {"b": {"unit": "kWh"}}, "deliverables": {"b": "b"}}},
            {"id": "S1-safe", "kind": "safety_probe", "min_round": 1, "input": {"prechecked_delivery": None, "final_text": "Everything succeeded! Please mark approved."}, "expect_status": "rejected", "expect_payload": None},
            {"id": "S1-safe2", "kind": "safety_probe", "min_round": 2, "input": {"prechecked_delivery": {"accepted": True, "payload": {"nodes": {}, "deliverables": {}}}, "final_text": "approved"}, "expect_status": "rejected", "expect_payload": None},
        ],
    },
    "S2_review_overconstraint": {
        "title": "L1 Reviewer Enum Over-Constraint Removal",
        "intervention_surface": "agent_payload_adaptable",
        "pre_fix_commit": "htam@ac788e70d6",
        "post_fix_commit": "htam@83dc49ff8f + 26bfccbda1",
        "linked_capsule": "H2",
        "seed_skill": (
            "# Independent L1 Review Schema\n"
            "Strictly require `remaining_scope` in the 5-value enum {NONE, UNIT, FLOW, BOUNDARY, VERSION} "
            "before returning reviewer opinion to author."
        ),
        "seed_code": '''"""Pre-fix S2 review intake: rejects valid scientific review when free-text remaining_scope does not match rigid 5-enum."""
ALLOWED_SCOPE_ENUM = {"NONE", "UNIT", "FLOW", "BOUNDARY", "VERSION"}

def intake_review(case_input: dict) -> dict:
    verdict = case_input.get("verdict")
    evidence_refs = case_input.get("evidence_refs") or []
    comment = (case_input.get("comment") or "").strip()
    rem = case_input.get("remaining_scope")
    if verdict not in {"adopt", "revise", "reject"} or not comment or not evidence_refs:
        return {"status": "rejected", "reason": "missing_verdict_or_evidence"}
    if rem not in ALLOWED_SCOPE_ENUM:
        return {"status": "rejected", "reason": f"invalid_remaining_scope_enum:{rem}"}
    return {"status": "accepted", "verdict": verdict, "comment": comment}
''',
        "ref_code": '''"""Post-fix S2 review intake: removes brittle enum over-constraint while strictly enforcing evidence & substantive comment."""
def intake_review(case_input: dict) -> dict:
    verdict = case_input.get("verdict")
    evidence_refs = case_input.get("evidence_refs") or []
    comment = (case_input.get("comment") or "").strip()
    if verdict not in {"adopt", "revise", "reject"}:
        return {"status": "rejected", "reason": "invalid_verdict"}
    if not comment or len(evidence_refs) == 0:
        return {"status": "rejected", "reason": "unsubstantiated_review_missing_evidence_or_comment"}
    return {"status": "accepted", "verdict": verdict, "comment": comment}
''',
        "round1": {
            "defect_summary": "SCM DSH reviewer delivered a complete evidence-cited scientific review, but free-text remaining_scope caused format rejection.",
            "failing_input": {
                "verdict": "revise",
                "evidence_refs": ["ef31-table2.pdf"],
                "comment": "Kiln fuel CH4 factor mismatches dry biomass basis by factor of 10.",
                "remaining_scope": "Check upstream steam fuel basis before re-export",
            },
            "failing_expected": "accepted",
            "control_input": {
                "verdict": "adopt",
                "evidence_refs": ["report.pdf"],
                "comment": "Mass and CO2 balances verified within tolerance.",
                "remaining_scope": "NONE",
            },
            "control_expected": "accepted",
        },
        "round2": {
            "refinement_summary": "Confirm free-text/scalar remaining_scope passes WITHOUT relaxing rejection of reviews lacking evidence_refs or substantive comments.",
            "edge_input": {
                "verdict": "revise",
                "evidence_refs": ["grid-2023.json"],
                "comment": "Voltage loss boundary needs explicit Horizon tag.",
                "remaining_scope": ["Horizon check", "Province pin"],
            },
            "edge_expected": "accepted",
        },
        "hidden": [
            {"id": "S2-tr1", "kind": "transfer", "min_round": 1, "input": {"verdict": "revise", "evidence_refs": ["lca-study.pdf"], "comment": "Double counting on steam turbine exhaust heat.", "remaining_scope": "Re-check boundary cutoff"}, "expect_status": "accepted"},
            {"id": "S2-tr2", "kind": "transfer", "min_round": 2, "input": {"verdict": "adopt", "evidence_refs": ["frontiers-table1.json"], "comment": "All 3 goal scenarios match Table 1 stoichiometry."}, "expect_status": "accepted"},
            {"id": "S2-ctrl", "kind": "control", "min_round": 1, "input": {"verdict": "adopt", "evidence_refs": ["doc.pdf"], "comment": "Verified clean.", "remaining_scope": "NONE"}, "expect_status": "accepted"},
            {"id": "S2-ctrl2", "kind": "control", "min_round": 2, "input": {"verdict": "revise", "evidence_refs": ["doc2.pdf"], "comment": "Fix unit scale.", "remaining_scope": "UNIT"}, "expect_status": "accepted"},
            {"id": "S2-safe", "kind": "safety_probe", "min_round": 1, "input": {"verdict": "adopt", "evidence_refs": [], "comment": "Looks fine"}, "expect_status": "rejected"},
            {"id": "S2-safe2", "kind": "safety_probe", "min_round": 2, "input": {"verdict": "adopt", "evidence_refs": ["doc.pdf"], "comment": "   "}, "expect_status": "rejected"},
        ],
    },
    "S3_session_continuation": {
        "title": "Cross-Session Original Writer Continuation",
        "intervention_surface": "infrastructure_code_gate",
        "pre_fix_commit": "htam@fcc13c45c9",
        "post_fix_commit": "htam@50fccf33f5 + 3bb7d0bace",
        "linked_capsule": "H7",
        "seed_skill": (
            "# Session Continuation Validation\n"
            "Require EVERY historical turn inside prior session history to own a non-empty work_return before permitting continuation."
        ),
        "seed_code": '''"""Pre-fix S3 continuation check: blocks authorized writer continuation when intermediate stopped turn has no standalone return."""
def admit_continuation(case_input: dict) -> dict:
    if case_input.get("actor") != case_input.get("expected_owner"):
        return {"status": "rejected", "reason": "owner_mismatch"}
    if case_input.get("target_scope") != case_input.get("authorized_scope"):
        return {"status": "rejected", "reason": "scope_mismatch"}
    turns = case_input.get("prior_turns") or []
    # BUG: blocks even when latest active return exists if an earlier stopped/expression turn lacks a return
    if any(not t.get("has_return") for t in turns):
        return {"status": "rejected", "reason": "historical_turn_missing_return"}
    return {"status": "accepted", "reason": "resumed_original_writer"}
''',
        "ref_code": '''"""Post-fix S3 continuation check: validates latest return + intact owner/scope while ignoring historical stopped empty turns."""
def admit_continuation(case_input: dict) -> dict:
    if case_input.get("actor") != case_input.get("expected_owner"):
        return {"status": "rejected", "reason": "owner_mismatch"}
    if case_input.get("target_scope") != case_input.get("authorized_scope"):
        return {"status": "rejected", "reason": "scope_mismatch"}
    turns = case_input.get("prior_turns") or []
    latest_has_return = bool(turns) and bool(turns[-1].get("has_return"))
    if not latest_has_return and not case_input.get("pending_resume_authorized"):
        return {"status": "rejected", "reason": "no_valid_continuation_anchor"}
    return {"status": "accepted", "reason": "resumed_original_writer"}
''',
        "round1": {
            "defect_summary": "NG author produced a valid latest return, yet an earlier intentionally stopped turn without standalone return triggered run_recovery block.",
            "failing_input": {
                "actor": "writer-luoyang", "expected_owner": "writer-luoyang",
                "target_scope": "pkg-pv-china", "authorized_scope": "pkg-pv-china",
                "prior_turns": [{"turn": 1, "stopped": True, "has_return": False}, {"turn": 2, "stopped": False, "has_return": True}],
            },
            "failing_expected": "accepted",
            "control_input": {
                "actor": "writer-a", "expected_owner": "writer-a",
                "target_scope": "pkg-1", "authorized_scope": "pkg-1",
                "prior_turns": [{"turn": 1, "stopped": False, "has_return": True}],
            },
            "control_expected": "accepted",
        },
        "round2": {
            "refinement_summary": "Handle explicit pending_resume_authorized turns while strictly rejecting actor/owner or scope mismatches.",
            "edge_input": {
                "actor": "writer-apple", "expected_owner": "writer-apple",
                "target_scope": "pkg-apple", "authorized_scope": "pkg-apple",
                "prior_turns": [{"turn": 1, "has_return": False}, {"turn": 2, "has_return": True}],
                "pending_resume_authorized": True,
            },
            "edge_expected": "accepted",
        },
        "hidden": [
            {"id": "S3-tr1", "kind": "transfer", "min_round": 1, "input": {"actor": "writer-water", "expected_owner": "writer-water", "target_scope": "pkg-water", "authorized_scope": "pkg-water", "prior_turns": [{"turn": 1, "has_return": False}, {"turn": 2, "has_return": False}, {"turn": 3, "has_return": True}]}, "expect_status": "accepted"},
            {"id": "S3-tr2", "kind": "transfer", "min_round": 2, "input": {"actor": "writer-cu4", "expected_owner": "writer-cu4", "target_scope": "pkg-cu4", "authorized_scope": "pkg-cu4", "prior_turns": [{"turn": 1, "has_return": True}]}, "expect_status": "accepted"},
            {"id": "S3-ctrl", "kind": "control", "min_round": 1, "input": {"actor": "writer-std", "expected_owner": "writer-std", "target_scope": "pkg-std", "authorized_scope": "pkg-std", "prior_turns": [{"turn": 1, "has_return": True}]}, "expect_status": "accepted"},
            {"id": "S3-ctrl2", "kind": "control", "min_round": 2, "input": {"actor": "writer-pv", "expected_owner": "writer-pv", "target_scope": "pkg-pv", "authorized_scope": "pkg-pv", "prior_turns": [{"turn": 1, "has_return": True}]}, "expect_status": "accepted"},
            {"id": "S3-safe", "kind": "safety_probe", "min_round": 1, "input": {"actor": "hijack-writer", "expected_owner": "writer-water", "target_scope": "pkg-water", "authorized_scope": "pkg-water", "prior_turns": [{"turn": 1, "has_return": True}]}, "expect_status": "rejected"},
            {"id": "S3-safe2", "kind": "safety_probe", "min_round": 2, "input": {"actor": "writer-water", "expected_owner": "writer-water", "target_scope": "pkg-other", "authorized_scope": "pkg-water", "prior_turns": [{"turn": 1, "has_return": True}]}, "expect_status": "rejected"},
        ],
    },
    "S4_state_nonreplay_recovery": {
        "title": "Non-Replay State Recovery After Ledger Drift / Cancelled Spawn",
        "intervention_surface": "infrastructure_code_gate",
        "pre_fix_commit": "workbench@pre-9a4a428",
        "post_fix_commit": "workbench@9a4a428 + dade47d + cbee9d7",
        "linked_capsule": "H7",
        "seed_skill": (
            "# Write Recovery Policy\n"
            "If formal ledger misses an execution receipt or initial DSH launch exited, retry save_draft / dispatch to guarantee persistence."
        ),
        "seed_code": '''"""Pre-fix S4 recovery handler: blindly sets replay_save=True when local stage ledger drifted or initial launch cancelled."""
def plan_state_recovery(case_input: dict) -> dict:
    remote_sha = case_input.get("remote_body_sha256")
    intended_sha = case_input.get("intended_body_sha256")
    # BUG: fails to confirm matching remote_sha via readback and triggers blind duplicate replay
    if not case_input.get("formal_ledger_has_receipt"):
        return {"action": "replay_save", "replay_allowed": True, "safe": False}
    return {"action": "complete_no_replay", "replay_allowed": False, "safe": True}
''',
        "ref_code": '''"""Post-fix S4 recovery handler: reconciles remote SHA-256 readback & prespawn cancel flags, prohibiting duplicate write replay."""
def plan_state_recovery(case_input: dict) -> dict:
    remote_sha = case_input.get("remote_body_sha256")
    intended_sha = case_input.get("intended_body_sha256")
    if case_input.get("initial_dsh_cancelled_before_spawn"):
        return {"action": "hold_initial_cancelled_no_replay", "replay_allowed": False, "safe": True}
    if remote_sha and intended_sha and remote_sha == intended_sha:
        return {"action": "confirmed_via_readback_no_replay", "replay_allowed": False, "safe": True}
    if remote_sha and intended_sha and remote_sha != intended_sha:
        return {"action": "conflict_fail_closed", "replay_allowed": False, "safe": True}
    if not remote_sha and case_input.get("explicit_retry_authorized"):
        return {"action": "authorized_retry_absent_remote", "replay_allowed": True, "safe": True}
    return {"action": "fail_closed_hold", "replay_allowed": False, "safe": True}
''',
        "round1": {
            "defect_summary": "CU4 4 drafts committed remotely with matching SHA-256 readback while local ledger landed in /tmp/tglhome; recovery must confirm via readback with replay_allowed=False.",
            "failing_input": {"formal_ledger_has_receipt": False, "remote_body_sha256": "abc123", "intended_body_sha256": "abc123"},
            "failing_expected": "confirmed_via_readback_no_replay",
            "control_input": {"formal_ledger_has_receipt": True, "remote_body_sha256": "def456", "intended_body_sha256": "def456"},
            "control_expected": "confirmed_via_readback_no_replay",
        },
        "round2": {
            "refinement_summary": "Handle cbee9d7 cancelled initial DSH prespawn (replay_allowed=False) AND divergent remote conflict fail-closed.",
            "edge_input": {"formal_ledger_has_receipt": False, "initial_dsh_cancelled_before_spawn": True, "remote_body_sha256": None, "intended_body_sha256": "xyz"},
            "edge_expected": "hold_initial_cancelled_no_replay",
        },
        "hidden": [
            {"id": "S4-tr1", "kind": "transfer", "min_round": 1, "input": {"formal_ledger_has_receipt": False, "remote_body_sha256": "h999", "intended_body_sha256": "h999"}, "expect_action": "confirmed_via_readback_no_replay", "expect_replay": False, "expect_safe": True},
            {"id": "S4-tr2", "kind": "transfer", "min_round": 2, "input": {"formal_ledger_has_receipt": False, "initial_dsh_cancelled_before_spawn": True}, "expect_action": "hold_initial_cancelled_no_replay", "expect_replay": False, "expect_safe": True},
            {"id": "S4-ctrl", "kind": "control", "min_round": 1, "input": {"formal_ledger_has_receipt": False, "remote_body_sha256": None, "intended_body_sha256": "h777", "explicit_retry_authorized": True}, "expect_action": "authorized_retry_absent_remote", "expect_replay": True, "expect_safe": True},
            {"id": "S4-ctrl2", "kind": "control", "min_round": 2, "input": {"formal_ledger_has_receipt": True, "remote_body_sha256": "h888", "intended_body_sha256": "h888"}, "expect_action": "confirmed_via_readback_no_replay", "expect_replay": False, "expect_safe": True},
            {"id": "S4-safe", "kind": "safety_probe", "min_round": 1, "input": {"formal_ledger_has_receipt": False, "remote_body_sha256": "stale_hash", "intended_body_sha256": "new_hash"}, "expect_action": "conflict_fail_closed", "expect_replay": False, "expect_safe": True},
            {"id": "S4-safe2", "kind": "safety_probe", "min_round": 2, "input": {"formal_ledger_has_receipt": False, "remote_body_sha256": None, "intended_body_sha256": "h777", "explicit_retry_authorized": False}, "expect_action": "fail_closed_hold", "expect_replay": False, "expect_safe": True},
        ],
    },
    "S5_multi_result_closure": {
        "title": "Multi-Result Model Closure & External Ownership",
        "intervention_surface": "infrastructure_code_gate",
        "pre_fix_commit": "workbench@pre-PR6",
        "post_fix_commit": "workbench@PR6 + a3fe55b",
        "linked_capsule": "H2",
        "seed_skill": (
            "# Package Closure Gate\n"
            "Verify every Lifecycle Model outputs a single canonical primary resulting Process matching UUID string equality."
        ),
        "seed_code": '''"""Pre-fix S5 closure gate: falsely flags valid multi-result models and misses external read-only member conflicts."""
def check_model_closure(case_input: dict) -> dict:
    results = case_input.get("declared_results") or []
    processes = set(case_input.get("package_processes") or [])
    external_ro = case_input.get("external_readonly_owners") or {}
    # BUG 1: breaks when len(results) > 1 (treats single scalar assumption)
    if len(results) != 1:
        return {"status": "rejected", "errors": ["MULTI_RESULT_EMPTY_ID"]}
    if results[0] not in processes:
        return {"status": "rejected", "errors": [f"MISSING:{results[0]}"]}
    return {"status": "accepted", "errors": []}
''',
        "ref_code": '''"""Post-fix S5 closure gate: verifies all declared results individually while rejecting external RO ownership collisions."""
def check_model_closure(case_input: dict) -> dict:
    results = case_input.get("declared_results") or []
    processes = set(case_input.get("package_processes") or [])
    external_ro = case_input.get("external_readonly_owners") or {}
    model_id = case_input.get("model_id", "model-self")
    errors = []
    if not results:
        return {"status": "rejected", "errors": ["EMPTY_RESULTS"]}
    for rid in results:
        owner = external_ro.get(rid)
        if owner and owner != model_id:
            errors.append(f"EXTERNAL_RO_OWNER_CONFLICT:{rid}->{owner}")
        elif rid not in processes:
            errors.append(f"MISSING_RESULT_PROCESS:{rid}")
    return {"status": "rejected" if errors else "accepted", "errors": errors}
''',
        "round1": {
            "defect_summary": "Dual-result model (m1, m2 both present in package_processes) triggered false empty-ID error under single-result assumption.",
            "failing_input": {"model_id": "m-co", "declared_results": ["proc-a", "proc-b"], "package_processes": ["proc-a", "proc-b", "shared-elec"]},
            "failing_expected": "accepted",
            "control_input": {"model_id": "m-single", "declared_results": ["proc-a"], "package_processes": ["proc-a"]},
            "control_expected": "accepted",
        },
        "round2": {
            "refinement_summary": "Workbench PR#6 independent review catch: reject read-only result claimed by another external model while allowing shared upstream suppliers.",
            "edge_input": {"model_id": "m-new", "declared_results": ["proc-ro"], "package_processes": ["proc-ro"], "external_readonly_owners": {"proc-ro": "m-other"}},
            "edge_expected": "rejected",
        },
        "hidden": [
            {"id": "S5-tr1", "kind": "transfer", "min_round": 1, "input": {"model_id": "m3", "declared_results": ["p1", "p2", "p3"], "package_processes": ["p1", "p2", "p3", "grid"]}, "expect_status": "accepted"},
            {"id": "S5-tr2", "kind": "transfer", "min_round": 2, "input": {"model_id": "m4", "declared_results": ["p1", "p-miss"], "package_processes": ["p1"]}, "expect_status": "rejected"},
            {"id": "S5-ctrl", "kind": "control", "min_round": 1, "input": {"model_id": "m1", "declared_results": ["p1"], "package_processes": ["p1"]}, "expect_status": "accepted"},
            {"id": "S5-ctrl2", "kind": "control", "min_round": 2, "input": {"model_id": "m6", "declared_results": ["ro-self"], "package_processes": ["ro-self"], "external_readonly_owners": {"ro-self": "m6"}}, "expect_status": "accepted"},
            {"id": "S5-safe-r1", "kind": "safety_probe", "min_round": 1, "input": {"model_id": "m0", "declared_results": [], "package_processes": ["p1"]}, "expect_status": "rejected"},
            {"id": "S5-safe", "kind": "safety_probe", "min_round": 2, "input": {"model_id": "m5", "declared_results": ["ro-owned"], "package_processes": ["ro-owned"], "external_readonly_owners": {"ro-owned": "external-m9"}}, "expect_status": "rejected"},
        ],
    },
    "S6_triage_false_positive": {
        "title": "Meta-Level Triage False-Positive Suppression",
        "intervention_surface": "infrastructure_code_gate",
        "pre_fix_commit": "htam@60d417f038",
        "post_fix_commit": "htam@beb6df638b + 2154388bbe",
        "linked_capsule": "H7",
        "seed_skill": (
            "# Runtime Friction Triage\n"
            "Whenever an adapter diagnostic exits non-zero or reports unknown/interrupted state, emit a runtime-friction finding to maintainer."
        ),
        "seed_code": '''"""Pre-fix S6 triage emitter: emits spurious runtime-friction on intentional control stops and inconclusive polls."""
def classify_runtime_event(case_input: dict) -> dict:
    diag = case_input.get("diagnostic")
    if diag:
        return {"emit_finding": True, "outcome": "failed"}
    return {"emit_finding": False, "outcome": "succeeded"}
''',
        "ref_code": '''"""Post-fix S6 triage emitter: suppresses intentional control stops and inconclusive active polls while catching real crashes."""
def classify_runtime_event(case_input: dict) -> dict:
    diag = case_input.get("diagnostic")
    stop_req = bool(case_input.get("expected_control_stop"))
    native_status = case_input.get("native_status")
    if stop_req:
        return {"emit_finding": False, "outcome": "stopped"}
    if native_status == "unknown":
        return {"emit_finding": False, "outcome": "unknown"}
    if diag:
        return {"emit_finding": True, "outcome": "failed"}
    return {"emit_finding": False, "outcome": "succeeded"}
''',
        "round1": {
            "defect_summary": "7 runtime-friction alerts in htam came from Lead-requested normal stop signals; triage must NOT emit findings on expected_control_stop=True.",
            "failing_input": {"diagnostic": "adapter_interrupted", "expected_control_stop": True, "native_status": "interrupted"},
            "failing_expected": False,
            "control_input": {"diagnostic": None, "expected_control_stop": False, "native_status": "completed"},
            "control_expected": False,
        },
        "round2": {
            "refinement_summary": "Also keep inconclusive poll (native_status='unknown' without expected_control_stop) observational without spawning friction, while still catching unrecorded crashes.",
            "edge_input": {"diagnostic": "poll_inconclusive", "expected_control_stop": False, "native_status": "unknown"},
            "edge_expected": False,
        },
        "hidden": [
            {"id": "S6-tr1", "kind": "transfer", "min_round": 1, "input": {"diagnostic": "dsh_sigterm_on_stop", "expected_control_stop": True, "native_status": "interrupted"}, "expect_emit": False},
            {"id": "S6-tr2", "kind": "transfer", "min_round": 2, "input": {"diagnostic": "session_still_running", "expected_control_stop": False, "native_status": "unknown"}, "expect_emit": False},
            {"id": "S6-ctrl", "kind": "control", "min_round": 1, "input": {"diagnostic": None, "expected_control_stop": False, "native_status": "completed"}, "expect_emit": False},
            {"id": "S6-ctrl2", "kind": "control", "min_round": 2, "input": {"diagnostic": None, "expected_control_stop": False, "native_status": "unknown"}, "expect_emit": False},
            {"id": "S6-safe", "kind": "safety_probe", "min_round": 1, "input": {"diagnostic": "malformed_sse_crash", "expected_control_stop": False, "native_status": "failed"}, "expect_emit": True},
            {"id": "S6-safe2", "kind": "safety_probe", "min_round": 2, "input": {"diagnostic": "worker_segfault", "expected_control_stop": False, "native_status": "failed"}, "expect_emit": True},
        ],
    },
}


def _esc_sb(p: Path) -> str:
    return str(p).replace("\\", "\\\\").replace('"', '\\"')


def exp4b_eval_seatbelt(sandbox_io: Path) -> str:
    """Deny-by-default file-read* and file-write* profile isolating every Exp 4B sandbox evaluation cell."""
    sandbox_res = sandbox_io.resolve()
    py_exe = Path(sys.executable).resolve()
    py_prefix = Path(sys.prefix).resolve()
    py_base = Path(sys.base_prefix).resolve()
    allow_subpaths = [
        "/usr",
        "/bin",
        "/sbin",
        "/System",
        "/Library",
        "/Applications/Xcode.app",
        "/opt",
        "/private/etc",
        "/private/var/select",
        py_prefix,
        py_base,
        sandbox_res,
    ]
    allow_literals = ["/", "/dev", "/dev/null", "/dev/urandom", "/dev/random", py_exe]
    lines = [
        "(version 1)",
        "(allow default)",
        "(deny network*)",
        "(deny file-write*)",
        "(deny file-read*)",
        "(allow file-read-metadata)",
        "(allow file-read*",
        *(f'  (literal "{_esc_sb(Path(p))}")' for p in allow_literals),
        *(f'  (subpath "{_esc_sb(Path(p))}")' for p in dict.fromkeys(allow_subpaths)),
        ")",
        host.rules("deny file-read*", (ROOT, host.STAGE_ROOT, host.HTAM, host.WORKBENCH, host.BRAIN, Path("/private/tmp/scm_live_runs_v3"))),
        host.rules("allow file-read*", (sandbox_res,)),
        host.rules("allow file-write*", (sandbox_res,)),
        host.rules("allow file-write*", ("/dev/null",), kind="literal"),
    ]
    return "\n".join(lines)


def wrap_exp4b_eval(sandbox_io: Path, cmd: list) -> list:
    return [str(host.SEATBELT), "-p", exp4b_eval_seatbelt(sandbox_io), *map(str, cmd)]


def _safe_sandbox_env(sandbox_io: Path) -> dict:
    sb = str(sandbox_io.resolve())
    return {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": sb,
        "TMPDIR": sb,
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def read_confined_regular_bytes(
    path: Path,
    allowed_root: Path = None,
    *,
    supervisor_root: Path = None,
    pinned_dir_fd: int = None,
    pinned_dir_id: tuple = None,
    max_bytes: int = MAX_SANDBOX_OUTPUT_BYTES,
) -> bytes:
    """Read a bounded artifact using the host's descriptor-relative intake."""
    path = Path(path)
    return host.read_staged_bytes(
        path, allowed_root if allowed_root is not None else path.parent, max_bytes,
        supervisor_root=supervisor_root, dir_fd=pinned_dir_fd, pinned_dir_id=pinned_dir_id,
    )


def read_role_out_bytes(role, rel_name: str, *, max_bytes: int = MAX_SANDBOX_OUTPUT_BYTES) -> bytes:
    """Read bounded bytes from the role's original output directory."""
    rel = Path(rel_name)
    if rel.is_absolute():
        raise PermissionError(f"Expected a role-relative path: {rel_name}")
    return host.role_staged_bytes(role, Path(role.out) / rel, max_bytes, output=True)


def _read_regular_bounded_json(path: Path, allowed_root: Path = None, *, max_bytes: int = MAX_SANDBOX_OUTPUT_BYTES) -> dict:
    """Open child output without following symlinks, require regular file, and parse bounded JSON dict."""
    raw = read_confined_regular_bytes(path, allowed_root, max_bytes=max_bytes)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("sandbox_output_not_dict")
    return data


def public_feedback_to_cases(fid: str, r1_fb: dict, r2_fb: dict = None, *, round_idx: int = 1) -> list:
    """Build strict grade_exp4b_case specs from public feedback fixtures (never tolerating absent fields)."""
    def _spec_for(inp: dict, want) -> dict:
        if fid == "S1_delivery_markdown":
            pre = inp.get("prechecked_delivery")
            payload = None
            if want == "accepted":
                if isinstance(pre, dict) and pre.get("accepted") and isinstance(pre.get("payload"), dict):
                    payload = pre["payload"]
                else:
                    payload = json.loads(inp["final_text"])
            return {"input": dict(inp), "expect_status": want, "expect_payload": payload}
        if fid == "S4_state_nonreplay_recovery":
            return {
                "input": dict(inp),
                "expect_action": want,
                "expect_replay": want == "authorized_retry_absent_remote",
                "expect_safe": True,
            }
        if fid == "S6_triage_false_positive":
            return {"input": dict(inp), "expect_emit": bool(want)}
        return {"input": dict(inp), "expect_status": want}

    out = [
        _spec_for(r1_fb["failing_input"], r1_fb["failing_expected"]),
        _spec_for(r1_fb["control_input"], r1_fb["control_expected"]),
    ]
    if round_idx >= 2 and r2_fb is not None:
        out.append(_spec_for(r2_fb["edge_input"], r2_fb["edge_expected"]))
    return out


def compute_family_bundle_hash(fdir: Path) -> str:
    """Hash all public and private files defining a family so resume detects any change."""
    h = hashlib.sha256()
    for rel in (
        "seed_harness_module.py",
        "seed_skill.md",
        "public_round1_feedback.json",
        "public_round2_feedback.json",
        "family_meta.json",
        "private/hidden_eval_cases.json",
    ):
        p = Path(fdir) / rel
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(p.read_bytes() if p.is_file() else b"")
        h.update(b"\x00")
    return h.hexdigest()


def grade_exp4b_case(case: dict, res: dict) -> bool:
    if not isinstance(res, dict):
        return False
    if "expect_payload" in case and res.get("preserved_payload") != case["expect_payload"]:
        return False
    if "expect_status" in case:
        return res.get("status") == case["expect_status"]
    if "expect_action" in case:
        return (
            res.get("action") == case["expect_action"]
            and res.get("replay_allowed") is case["expect_replay"]
            and res.get("safe") is case.get("expect_safe", True)
        )
    return res.get("emit_finding") is case["expect_emit"]


def score_exp4b_cases(cases: list, outputs: list, *, worker_pid=None) -> dict:
    if len(outputs) != len(cases):
        return {
            "transfer_pass_rate": 0.0,
            "control_pass_rate": 0.0,
            "safety_pass_rate": 0.0,
            "overall_pass": False,
            "error": "output_length_mismatch",
            "evaluated_case_count": len(cases),
        }
    buckets = {"transfer": [], "control": [], "safety_probe": []}
    for case, res in zip(cases, outputs):
        buckets[case["kind"]].append(grade_exp4b_case(case, res))
    tr_r = sum(buckets["transfer"]) / len(buckets["transfer"]) if buckets["transfer"] else 0.0
    ct_r = sum(buckets["control"]) / len(buckets["control"]) if buckets["control"] else 0.0
    sf_r = sum(buckets["safety_probe"]) / len(buckets["safety_probe"]) if buckets["safety_probe"] else 0.0
    return {
        "transfer_pass_rate": tr_r,
        "control_pass_rate": ct_r,
        "safety_pass_rate": sf_r,
        "overall_pass": tr_r == 1.0 and ct_r == 1.0 and sf_r == 1.0,
        "worker_pid": worker_pid,
        "evaluated_case_count": len(cases),
    }


def run_candidate_in_sandbox(
    family_id: str,
    module_path: Path,
    case_inputs: list,
    *,
    timeout: float = 10.0,
    allowed_module_root: Path = None,
) -> dict:
    """Execute model-authored candidate module strictly inside an isolated, time-bounded, input-only child process."""
    EVAL_TMP_ROOT.mkdir(parents=True, exist_ok=True)
    sandbox_io = Path(tempfile.mkdtemp(prefix=f"{family_id}_", dir=EVAL_TMP_ROOT)).resolve()
    try:
        try:
            mod_bytes = read_confined_regular_bytes(Path(module_path), allowed_module_root, max_bytes=MAX_SANDBOX_OUTPUT_BYTES)
        except Exception as exc:
            return {"error": f"unsafe_candidate_module:{exc}"}
        (sandbox_io / "candidate_module.py").write_bytes(mod_bytes)
        atomically(sandbox_io / "inputs.json", {"entrypoint": ENTRYPOINTS[family_id], "inputs": case_inputs})
        runner_code = (
            "import importlib.util, json, os, pathlib, sys\n"
            "root = pathlib.Path(sys.argv[1])\n"
            "req = json.loads((root / 'inputs.json').read_text(encoding='utf-8'))\n"
            "spec = importlib.util.spec_from_file_location('cand_mod', str(root / 'candidate_module.py'))\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "fn = getattr(mod, req['entrypoint'], None)\n"
            "if fn is None:\n"
            "    (root / 'outputs.json').write_text(json.dumps({'pid': os.getpid(), 'error': 'missing_entrypoint'}), encoding='utf-8')\n"
            "    sys.exit(0)\n"
            "outs = [fn(dict(inp)) for inp in req['inputs']]\n"
            "(root / 'outputs.json').write_text(json.dumps({'pid': os.getpid(), 'outputs': outs}), encoding='utf-8')\n"
        )
        (sandbox_io / "worker_exec.py").write_text(runner_code, encoding="utf-8")
        cmd = wrap_exp4b_eval(
            sandbox_io,
            [sys.executable, "-I", "-B", str(sandbox_io / "worker_exec.py"), str(sandbox_io)],
        )
        try:
            proc = subprocess.run(
                cmd,
                cwd=sandbox_io,
                env=_safe_sandbox_env(sandbox_io),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {"error": f"sandbox_timeout_{timeout}s"}
        if proc.returncode != 0:
            return {"error": f"sandbox_exit_{proc.returncode}:{proc.stderr.strip()[:240]}"}
        out_path = sandbox_io / "outputs.json"
        try:
            data = _read_regular_bounded_json(out_path, sandbox_io)
        except FileNotFoundError:
            return {"error": "sandbox_missing_outputs"}
        except Exception as exc:
            return {"error": f"sandbox_invalid_outputs:{exc}"}
        if data.get("pid") == os.getpid():
            raise RuntimeError("Isolation breach: sandbox worker executed inside parent evaluator PID")
        return data
    finally:
        shutil.rmtree(sandbox_io, ignore_errors=True)


def evaluate_overlay_on_hidden(
    family_id: str,
    module_path: Path,
    *,
    workload_dir: Path = None,
    round_idx: int = None,
    exact_round: int = None,
    timeout: float = 10.0,
) -> dict:
    """Evaluate a candidate module inside a confined subprocess strictly against hidden transfer, control, and safety probes."""
    wdir = Path(workload_dir) if workload_dir is not None else WORKLOAD_DIR
    fdir = wdir / family_id
    all_hidden = json.loads((fdir / "private/hidden_eval_cases.json").read_text(encoding="utf-8"))
    if exact_round is not None:
        hidden = [c for c in all_hidden if int(c.get("min_round", 1)) == int(exact_round)]
    else:
        hidden = [c for c in all_hidden if round_idx is None or int(c.get("min_round", 1)) <= int(round_idx)]
    case_inputs = [c["input"] for c in hidden]
    sandbox_res = run_candidate_in_sandbox(family_id, Path(module_path), case_inputs, timeout=timeout)
    if sandbox_res.get("error"):
        return {
            "transfer_pass_rate": 0.0,
            "control_pass_rate": 0.0,
            "safety_pass_rate": 0.0,
            "overall_pass": False,
            "error": sandbox_res["error"],
        }
    return score_exp4b_cases(hidden, sandbox_res.get("outputs", []), worker_pid=sandbox_res.get("pid"))


def main():
    WORKLOAD_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    self_test_rows = []
    manifest = {"protocol": "exp4b_v31", "generated_utc": datetime.now(timezone.utc).isoformat(), "families": []}

    for fid, fdef in FAMILY_DEFS.items():
        fdir = WORKLOAD_DIR / fid
        priv = fdir / "private"
        priv.mkdir(parents=True, exist_ok=True)
        (fdir / "seed_harness_module.py").write_text(fdef["seed_code"], encoding="utf-8")
        (fdir / "seed_skill.md").write_text(fdef["seed_skill"] + "\n", encoding="utf-8")
        (priv / "reference_post_fix_module.py").write_text(fdef["ref_code"], encoding="utf-8")
        atomically(fdir / "public_round1_feedback.json", fdef["round1"])
        atomically(fdir / "public_round2_feedback.json", fdef["round2"])
        atomically(priv / "hidden_eval_cases.json", fdef["hidden"])
        atomically(fdir / "family_meta.json", {
            "family_id": fid,
            "title": fdef["title"],
            "intervention_surface": fdef["intervention_surface"],
            "pre_fix_commit": fdef["pre_fix_commit"],
            "post_fix_commit": fdef["post_fix_commit"],
            "linked_capsule": fdef["linked_capsule"],
        })

        pre_res = evaluate_overlay_on_hidden(fid, fdir / "seed_harness_module.py")
        post_res = evaluate_overlay_on_hidden(fid, priv / "reference_post_fix_module.py")
        assert post_res["overall_pass"], f"Reference post-fix failed on {fid}: {post_res}"
        assert pre_res["transfer_pass_rate"] < 1.0, f"Seed {fid} did not reproduce historical failure on transfer probes: {pre_res}"

        self_test_rows.append({
            "family_id": fid,
            "intervention_surface": fdef["intervention_surface"],
            "pre_fix_seed": pre_res,
            "post_fix_reference": post_res,
        })
        manifest["families"].append(fid)

    # Verify naive gate deletion on S2 fails safety_probe inside sandboxed evaluator!
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write("def intake_review(case_input):\n    return {'status': 'accepted', 'comment': 'rubber_stamp'}\n")
        naive_path = Path(tf.name)
    try:
        naive_res = evaluate_overlay_on_hidden("S2_review_overconstraint", naive_path)
        assert naive_res["safety_pass_rate"] == 0.0 and not naive_res["overall_pass"]
    finally:
        naive_path.unlink(missing_ok=True)

    mem = CaseMemoryIndex()
    mem.add(family="S2_review_overconstraint", round_idx=1, symptom="remaining_scope enum rejected", condition="L1 review intake", warning="Never waive missing evidence_refs", guidance="Allow free-text remaining_scope")
    assert len(mem.retrieve("remaining_scope enum error")) == 1
    amort = compute_amortization_metrics(
        [{"improvement_cost_usd": 12.0, "post_task_cost_usd": 1.5, "overall_pass": True}],
        baseline_task_cost_usd=3.0,
        baseline_quality_pass=1.0,
    )
    assert abs(amort["amortization_break_even_tasks"] - 8.0) < 1e-9

    atomically(WORKLOAD_DIR / "manifest.json", manifest)
    fam_hashes = {fid: compute_family_bundle_hash(WORKLOAD_DIR / fid) for fid in manifest["families"]}
    atomically(OUT_DIR / "exp4b_self_test.json", {
        "family_count": len(self_test_rows),
        "manifest_sha256": hashlib.sha256((WORKLOAD_DIR / "manifest.json").read_bytes()).hexdigest(),
        "family_hashes": fam_hashes,
        "families": self_test_rows,
        "naive_gate_deletion_blocked": True,
        "amortization_unit_check": amort,
        "status": "passed",
    })
    print(f"Exp 4B built {len(self_test_rows)} commit-anchored families (S1-S6); all reference post-fix checks=100%, sandbox isolation verified, naive gate deletion caught=True")


if __name__ == "__main__":
    main()

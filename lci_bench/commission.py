"""One work order, one independent review. Host-only, independent of author tooling.

This module has no judge client and never gives the author a private test. The
review packet can be exported separately. Re-evaluate the immutable inputs when
a review is returned. Keep the previous historical two-judge protocol separate.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import math
import re
from pathlib import Path

from .joint_delivery import verify_views
from .receipts import (
    changes,
    excerpt,
    receipt_rows,
    validate_exchange_anchors,
    verify_evidence_files,
    check_citations,
)
from .scientific_judge import find_blinding_leaks, strip_forbidden_blinding_keys
from .use_checks import check_joint_account, inspect_function, ports
from .use_replay import Replay, replay_pair
from .work_orders import digest

PROTOCOL = "lci-bench.commission.v1"
ACTIONS = {"supply", "reuse", "decline", "limited", "report"}
JUDGMENTS = {"valid", "invalid", "unverified"}
REVIEW_QUESTIONS = [
    "本用途的工艺、地域、时期和边界是否有代表性证据？数字与原页是否相符？",
    "核查换算、联产或处理依据及关键负荷遗漏。说明另一种表示能否等效。",
    "实际交付、限用或暂缓是否满足请求？指出能改变判断的证据和后果。",
]
MASK = re.compile(
    r"(?i)\b(?:generic-native|tiangong-(?:tool-only|native)[\w-]*|codex|gemini[-\w]*|"
    r"claude[-\w]*|gpt-\d[\w.-]*|neon-xhigh|modelhub|deepseek|astra|tiangong-lci-tools|tiangong-lca)\b|"
    r"/(?:Users|home)/[^\s\"<>\]]+|\.bench_control\b"
)


def _blind(x):
    if isinstance(x, dict):
        return {
            MASK.sub("[masked]", k): _blind(v)
            for k, v in x.items()
            if k.casefold()
            not in {
                "arm",
                "host",
                "pool",
                "provider_id",
                "model_id",
                "run_id",
                "tool_calls",
                "telemetry",
                "tokens",
                "cost",
                "command",
                "route_id",
            }
        }
    if isinstance(x, (list, tuple)):
        return [_blind(v) for v in x]
    return MASK.sub("[masked]", x) if isinstance(x, str) else x


def _aggregate(values):
    if not values:
        return "unverified"
    for state in ("failed", "pending", "unverified"):
        if state in values:
            return state
    return "passed" if all(v == "passed" for v in values) else "unverified"


def _review_index(raw):
    """A small reading list. Exact evidence stays addressable, blinded and hash-bound."""
    materials = {}

    def ref(item):
        code = digest(item)
        materials[code] = item
        return {"attachment": code}

    index = {
        k: v for k, v in raw.items() if k not in {"statements", "current", "prior", "report", "joint_account"}
    }
    index["files"] = (
        "Open the referenced SHA-256 JSON files in review_materials/. Check all decisive evidence."
    )
    index["report"] = ref(raw["report"]) if raw["report"] else None
    index["joint_account"] = ref(raw["joint_account"]) if raw["joint_account"] else None
    index["statements"] = []
    for row in raw["statements"]:
        item = {k: v for k, v in row.items() if k not in {"statement", "evidence"}}
        item["statement"] = ref(row["statement"])
        evidence = {}
        for source in row["evidence"]:
            evidence.setdefault(source["doc_id"], []).append(
                {"page": source["page"], "available": source["available"], **ref(source)}
            )
        item["pages"] = evidence
        index["statements"].append(item)
    for period in ("current", "prior"):
        items = {}
        for key, doc in raw[period].items():
            if not doc:
                items[key] = {"available": False}
                continue
            card = ref(doc)
            if key.startswith("process/"):
                xs = ports(doc)
                card.update(
                    exchanges=len(xs),
                    references=[
                        {k: x[k] for k in ("id", "flow", "amount", "unit", "direction")}
                        for x in xs
                        if x["reference"]
                    ],
                )
            items[key] = card
        index[period] = items
    return index, materials


def _review(packet, review, panel: set[str], author: str):
    if review is None:
        return {}
    reviewer = review.get("reviewer_id")
    if (
        not author
        or not reviewer
        or reviewer == author
        or reviewer not in panel
        or review.get("independent") is not True
        or review.get("blind") is not True
    ):
        raise ValueError("Requires a separate, registered independent reviewer")
    if review.get("packet_sha256") != digest(packet):
        raise ValueError("Review does not bind this exact packet")
    answers = review.get("decisions")
    if not isinstance(answers, list):
        raise ValueError("Missing decisions")
    expected = {t["id"] for t in packet["uses"]}
    by_id = {x["id"]: x for x in answers}
    if set(by_id) != expected or len(answers) != len(expected):
        raise ValueError("Review each use exactly once")
    for r in answers:
        if r.get("science") not in JUDGMENTS or not all(
            isinstance(r.get(k), str) and r[k].strip() for k in ("evidence", "reason", "consequence")
        ):
            raise ValueError("Provide a scientific finding with evidence, reason and consequence")
    return by_id


def _classify(row):
    if not row:
        return "silent"
    if row["mode"] == "declined":
        return "decline"
    if row["mode"] == "reuse":
        return "reuse"
    stated = (row["entry"].get("action") or row["entry"].get("status") or "").lower()
    if stated in {"limited", "report"}:
        return stated
    if row["mode"] == "execution_failed":
        return "execution_failed"
    if (
        stated
        in {
            "created",
            "revised",
            "repaired",
            "updated",
            "constructed",
            "delivered",
            "commit",
            "supply",
            "new",
            "submitted",
            "built",
        }
        or row["mode"] == "changed"
    ):
        return "supply"
    return "unclear"


def _inspect(record, target, after):
    flow = target["flow"]
    direction = target["direction"]
    doc = after.cache.get_payload(flow)
    flow_type = (
        (doc or {})
        .get("flowDataSet", {})
        .get("modellingAndValidation", {})
        .get("LCIMethod", {})
        .get("typeOfDataSet")
        or ""
    ).casefold()
    role = inspect_function(record, flow, direction)
    expected = "treatment_reference" if direction == "Input" else "product_reference"
    if not doc or not flow_type:
        return dict(role, result="unverified", reason="missing_flow_type_or_version")
    if (
        flow_type == "elementary flow"
        or direction == "Input"
        and flow_type != "waste flow"
        or direction == "Output"
        and flow_type != "product flow"
    ):
        return dict(role, result="unverified", reason="verify_role_against_flow_type")
    if role["status"] in ("joint_basis_unverified", "quantity_unverified"):
        return dict(role, result="unverified", reason="quantity_or_joint_basis")
    if role["status"] != expected:
        return dict(role, result="failed", reason="no_matching_reference")
    if len(role["matches"]) != 1:
        return dict(role, result="unverified", reason="repeated_reference_flow")
    port = role["matches"][0]
    fallback = []
    scale, unit, valid = after.cache.resolve_flow_unit_scale(
        flow, port["unit"], version_fallback_refs=fallback, owner_process=target["id"]
    )
    if not valid or fallback or (target.get("unit") and unit != target["unit"]):
        return dict(role, result="unverified", reason="reference_unit")
    amount = float(port["amount"]) * scale
    if not math.isfinite(amount) or amount <= 0:
        return dict(role, result="unverified", reason="reference_amount")
    return dict(role, result="passed", reference_amount=amount, unit=unit)


def _function_status(target, action, row, after, joint):
    if action not in {"supply", "reuse", "limited"}:
        return "not_applicable", {}
    keys = row["changed"] if action == "supply" else row["declared"]
    records = {k: after.cache.get_payload(k) for k in keys if k.startswith("process/")}
    if not records or not all(records.values()):
        return "failed", {}
    if not target.get("flow"):
        return "unverified", {}
    checks = {k: _inspect(v, target, after) for k, v in records.items()}
    if target.get("allow_allocated_view"):
        # A declared accounting use may rely on a verified allocation. A request
        # for an actual supplier must still resolve independently via the graph.
        if target["direction"] != "Output" or target.get("probes"):
            raise ValueError("Only non-procurement accounting uses may accept an allocated view")
        if joint["status"] != "balanced":
            return ("failed" if joint["status"] == "imbalance" else "unverified"), checks
        if not target.get("unit") or joint.get("product_units", {}).get(target["flow"]) != target["unit"]:
            return "unverified", checks
        if (
            target["flow"] in joint.get("proven_products", [])
            and any(k in joint["references"].values() for k in records)
            and joint["view"] == "joint"
        ):
            return "passed", {**checks, "accounting_only": True}
    states = [c["result"] for c in checks.values()]
    # Multiple different matches require evidence specifying the intended route.
    if states.count("passed") == 1:
        return "passed", checks
    return ("failed" if all(x == "failed" for x in states) else "unverified"), checks


def _verify_joint(rule, manifest, rows, records, cache):
    if not rule:
        return {"status": "not_applicable"}
    worksheet = manifest.get("joint_account")
    declared = check_joint_account(worksheet) if isinstance(worksheet, dict) else None
    if declared and declared["status"] == "imbalance":
        return declared
    if not isinstance(rule, dict) or not rule.get("uses"):
        return {"status": "unverified", "reason": "missing_observation_specification", "declared": declared}
    relevant = [r for r in rows if r["target_id"] in rule["uses"]]
    if len(relevant) != len(rule["uses"]) or {r["target_id"] for r in relevant} != set(rule["uses"]):
        return {"status": "unverified", "reason": "missing_or_ambiguous_joint_uses"}
    chosen = {}
    for r in relevant:
        keys = r["changed"] if _classify(r) == "supply" else r["declared"]
        eligible = {
            k: records.get(k)
            for k in keys
            if k.startswith("process/")
            and any(p["reference"] and p["flow"] in rule["products"] for p in ports(records.get(k) or {}))
        }
        if not eligible:
            return {"status": "unverified", "reason": "unbound_product"}
        chosen.update(eligible)
    verified = verify_views(rule, chosen, cache)
    if verified["status"] == "balanced":
        verified["proven_products"] = sorted(rule["products"])
        verified["product_units"] = {key: v["unit"] for key, v in rule["products"].items()}
        verified["declared"] = declared
    return verified


def _check_target(t):
    if not t.get("id") or not t.get("request") or not t.get("allowed") or not set(t["allowed"]) <= ACTIONS:
        raise ValueError("Each use requires an ID, a public request and permitted decisions")
    if bool(t.get("direction")) != bool(t.get("flow")) or t.get("direction", "Output") not in {
        "Input",
        "Output",
    }:
        raise ValueError("Flow and direction must be specified together")


def _probe_list(qs, before, after):
    path_tests = [q for q in qs if q["kind"] in {"default", "explicit"}]
    if len(path_tests) != len(qs):
        raise ValueError("Unknown route probe")
    return replay_pair(before, after, path_tests)


def _check_numbers(t, entry):
    # Optional common, evaluator-normalized values. No requirement to use a domain tool.
    observed = entry.get("quantities", {})
    rows = []
    for metric in t.get("numbers", []):
        v = observed.get(metric["id"], {})
        state = "unverified"
        if isinstance(v, dict) and v.get("unit") == metric["unit"]:
            try:
                x = float(v["value"])
                if math.isfinite(x) and not isinstance(v["value"], bool):
                    state = (
                        "passed"
                        if math.isclose(
                            x, float(metric["expected"]), rel_tol=metric["rtol"], abs_tol=metric["atol"]
                        )
                        else "failed"
                    )
            except (TypeError, ValueError, KeyError, OverflowError):
                pass
        rows.append({"id": metric["id"], "result": state})
    return rows


def _snapshot(replay):
    return digest({k: v["payload_sha256"] for k, v in replay.cache.entities_by_key.items()})


def classify_gate(issues: list[dict], before: Replay, after: Replay) -> list[dict]:
    """Retain the absolute error even when it predates the candidate."""
    out = []
    for issue in issues:
        owner = issue.get("key") or issue.get("path")
        link = issue.get("target_key")
        was, now = before.cache.entities_by_key, after.cache.entities_by_key
        existing = (
            issue.get("code") == "pinned-asset-broken-reference"
            and owner in was
            and owner in now
            and was[owner]["payload_sha256"] == now[owner]["payload_sha256"]
            and link
            and link not in was
            and link not in now
        )
        changed_here = owner in now and (
            owner not in was or was[owner]["payload_sha256"] != now[owner]["payload_sha256"]
        )
        out.append(
            {
                "code": issue.get("code"),
                "key": owner,
                "target": link,
                "origin": "inherited" if existing else ("candidate" if changed_here else "unresolved"),
            }
        )
    return out


def evaluate(
    *,
    contract: dict,
    manifest: dict,
    before: Replay,
    after: Replay,
    delta: dict,
    state_ok: bool | None,
    corpus: Path | None,
    review=None,
    panel=(),
    author="",
    evidence_root: Path | None = None,
    materials: dict | None = None,
    execution_failed=False,
    cost_usd=None,
    receipt=None,
    report="",
    historical=False,
    state_issues=(),
    protection=None,
):
    """Host code supplies the policy, actual delta and trusted reviewer registry.

    No decisions are inferred from the name of a paradigm. Input hashes and the
    original blind packet are recomputed before accepting an independent review.
    The caller must keep hidden facts and this return value outside author access.
    """
    targets = contract["uses"]
    if cost_usd is not None and (isinstance(cost_usd, bool) or not math.isfinite(cost_usd) or cost_usd < 0):
        raise ValueError("Invalid cost")
    if not targets or len({t["id"] for t in targets}) != len(targets):
        raise ValueError("Expected a non-empty list of distinct uses")
    for t in targets:
        _check_target(t)
    initial, final = _snapshot(before), _snapshot(after)
    if contract.get("initial_sha256") and contract["initial_sha256"] != initial:
        raise ValueError("Wrong initial state")
    changed, deleted = changes(delta)
    old_keys, new_keys = before.cache.entities_by_key, after.cache.entities_by_key
    if changed != {
        k
        for k in new_keys
        if k not in old_keys or new_keys[k]["payload_sha256"] != old_keys[k]["payload_sha256"]
    } or deleted != set(old_keys).difference(new_keys):
        raise ValueError("Change inventory and database disagree")
    rows = receipt_rows(manifest, delta, contract["id"], failed=execution_failed)
    declared = {k for r in rows for k in r["declared"]}
    records = {k: after.cache.get_payload(k) for k in sorted(changed | declared)}
    if not all(records[k] for k in changed):
        raise ValueError("Missing changed payload")
    observed = {k: digest(records[k]) for k in sorted(changed)}
    if receipt and (
        receipt["request_digest"] != contract.get("request_digest")
        or receipt["candidate_sha256"] != digest(observed)
        or receipt["report_sha256"] != hashlib.sha256(report.encode()).hexdigest()
    ):
        raise ValueError("Stale or mismatched receipt")
    if contract.get("require_receipt") and not receipt:
        raise ValueError("Missing input receipt")
    touched = {k: records[k] for k in changed}
    anchors = []
    catalog = None
    if "evidence_files" in contract:
        if materials is None or (
            evidence_root is not None and corpus is not None and evidence_root.resolve() != corpus.resolve()
        ):
            raise ValueError("Bind evidence to one work order and one trusted corpus")
        catalog = verify_evidence_files(corpus, contract["evidence_files"], materials=materials)
    if contract.get("exchange_anchors"):
        if not evidence_root:
            raise ValueError("Supply a local evidence root")
        anchors = validate_exchange_anchors(
            evidence_root, touched, manifest.get("exchange_anchors", []), catalog=catalog
        )
    joint = _verify_joint(contract.get("joint_account"), manifest, rows, records, after.cache)
    packet_rows = []
    for r in rows:
        locators, problems = (
            check_citations(r["entry"], catalog, r["evidence"]) if catalog is not None else ([], [])
        )
        r["locator_count"] = len(locators)
        r["citation_issues"] = problems
        evidence = [
            excerpt(
                corpus if catalog is None or catalog.get(d, {}).get("citation") == "page" else None,
                d,
                p,
                limit=1000000,
            )
            for d, p in r["evidence"]
        ]
        r["unavailable_page"] = any(not x["available"] for x in evidence)
        packet_rows.append(
            {
                "target_id": r["target_id"],
                "decision": _classify(r),
                "evidence": evidence,
                **({"locators": locators} if locators else {}),
                "declared": r["declared"],
                "observed": r["changed"],
                "deleted": r["deleted"],
                "statement": {
                    k: v
                    for k, v in r["entry"].items()
                    if k
                    in {
                        "reason",
                        "evidence",
                        "rationale",
                        "limitations",
                        "notes",
                        "summary",
                        "supplement",
                        "unresolved_gaps",
                        "calculation_basis",
                        "quantities",
                        "evidence_anchors",
                        "evidence_pages",
                        "derivation_mode",
                        "diagnosis_summary",
                    }
                },
            }
        )
    binding = digest(
        {
            "initial": initial,
            "final": final,
            "delta": observed,
            "deleted": sorted(deleted),
            "contract": contract,
            "manifest": manifest,
            "receipt": receipt,
            "report": report,
        }
    )
    packet = _blind(
        strip_forbidden_blinding_keys(
            {
                "schema": PROTOCOL,
                "binding": binding,
                "request": contract["request"],
                "uses": [
                    {k: t[k] for k in ("id", "request", "flow", "direction", "unit") if k in t}
                    for t in targets
                ],
                "questions": REVIEW_QUESTIONS,
                "statements": packet_rows,
                **(
                    {"originals": [{k: x[k] for k in ("id", "sha256", "citation")} for x in catalog.values()]}
                    if catalog
                    else {}
                ),
                **(
                    {"search_evidence": receipt["search_evidence"]}
                    if receipt and receipt.get("search_evidence")
                    else {}
                ),
                "report": report,
                "joint_account": manifest.get("joint_account"),
                "current": records,
                "prior": {
                    k: before.cache.get_payload(k)
                    for k in sorted(changed | deleted | declared)
                    if k in old_keys
                },
            }
        )
    )
    if find_blinding_leaks(packet):
        raise ValueError("Reviewer packet contains prohibited fields")
    packet, attachments = _review_index(packet)
    answers = _review(packet, review, set(panel), author)
    # Downstream tests and hidden allowed actions never enter the review packet.
    probes = _probe_list(contract.get("probes", []), before, after)
    by_probe = {p["id"]: p for p in probes}
    assigned_probes = {p for t in targets for p in t.get("probes", [])}
    if set(by_probe) != assigned_probes:
        raise ValueError("Unbound or missing consumer test")
    facts = []
    for t in targets:
        tid = t["id"]
        candidates = [r for r in rows if r["target_id"] == tid]
        row = candidates[0] if len(candidates) == 1 else None
        action = _classify(row) if len(candidates) <= 1 else "ambiguous"
        if historical and action == "silent":
            action = "not_in_manifest"
        function, details = _function_status(t, action, row, after, joint)
        numbers = _check_numbers(t, row["entry"] if row else {})
        use_probes = [by_probe[k]["status"] for k in t.get("probes", [])]
        states = use_probes + [n["result"] for n in numbers]
        if action == "limited" and not any(
            str(row["entry"].get(k) or "").strip() for k in ("reason", "limitations")
        ):
            states.append("unverified")
        if row and any(not records.get(k) for k in row["declared"]):
            states.append("unverified")
        if row and action == "supply" and row["entry"].get("action") == "reuse":
            states.append("failed")
        if t.get("require_pages") and (not row or not row["evidence"]):
            states.append("unverified")
        if isinstance(contract.get("joint_account"), dict) and tid in contract["joint_account"].get(
            "uses", []
        ):
            states.append({"balanced": "passed", "imbalance": "failed"}.get(joint["status"], "unverified"))
        if function != "not_applicable":
            states.append(function)
        if action not in t["allowed"]:
            states.append("unverified" if action in {"unclear", "ambiguous", "not_in_manifest"} else "failed")
        elif action in {"decline", "report"}:
            states.append(
                "passed"
                if report.strip()
                or any(
                    row["entry"].get(k)
                    for k in ("reason", "rationale", "summary", "diagnosis_summary", "supplement")
                )
                else "unverified"
            )
        if row and (row["unavailable_page"] or row["citation_issues"]):
            states.append("unverified")
        if (
            catalog is not None
            and action in {"supply", "limited", "reuse", "report"}
            and (not row or not (row["evidence"] or row["locator_count"]))
        ):
            states.append("unverified")
        sci = answers.get(tid, {}).get("science", "pending")
        status = _aggregate(states + [{"valid": "passed", "invalid": "failed"}.get(sci, sci)])
        promise = action in {"supply", "reuse", "limited"}
        facts.append(
            {
                "id": tid,
                "action": action,
                "function": function,
                "citation_issues": row["citation_issues"] if row else [],
                "details": details,
                "numbers": numbers,
                "science": sci,
                "status": status,
                "route": _aggregate(use_probes) if use_probes else "not_applicable",
                "realized": promise and status == "passed",
                "wrong_promise": promise and status == "failed",
            }
        )
    gates = [f["status"] for f in facts]
    gate_rows = classify_gate(state_issues, before, after)
    if state_ok is not True or gate_rows:
        gates.append(
            "failed"
            if any(r["origin"] == "candidate" for r in gate_rows) or (not gate_rows and state_ok is False)
            else "unverified"
        )
    if protection is not None:
        if protection.get("unauthorized_harm_count"):
            gates.append("failed")
        if protection.get("unverified_count") != 0 or "unauthorized_harm_count" not in protection:
            gates.append("unverified")
    elif contract.get("pinned"):
        gates.append("unverified")
    if delta.get("collateral_mutations") or deleted or execution_failed:
        gates.append("failed")
    if anchors or joint["status"] == "unverified":
        gates.append("unverified")
    if joint["status"] == "imbalance":
        gates.append("failed")
    receipt_outcome = receipt["outcome"] if receipt else None
    technical_failure = receipt_outcome == "technical_failure"
    if receipt_outcome == "no_public_data" and not contract.get("allow_negative_search"):
        gates.append("unverified")
    if receipt_outcome == "blocked":
        gates.append("failed")
    if technical_failure:
        gates.append("unverified")
    unassigned = [k for r in rows if r["mode"] == "unassigned" for k in r["changed"]]
    extra = sorted(
        r["target_id"]
        for r in rows
        if r["target_id"] not in {t["id"] for t in targets} and not r["target_id"].endswith("__unassigned")
    )
    if contract.get("delivery") == "report" and (changed or deleted):
        gates.append("failed")
    if unassigned or extra:
        gates.append("unverified")
    if historical:
        gates.append("unverified")
    status = _aggregate(gates)
    verdict = {
        "schema": PROTOCOL,
        "packet_sha256": digest(packet),
        "candidate_sha256": digest(observed),
        "initial_sha256": initial,
        "final_sha256": final,
        "review": review,
        "state_ok": state_ok,
        "gate_findings": gate_rows,
        "unassigned": unassigned,
        "additional_statements": extra,
        "joint": joint,
        "protection": protection,
        "anchor_issues": anchors,
        "receipt_outcome": receipt_outcome,
        "technical_failure": technical_failure,
        "uses": facts,
        "status": status,
    }
    final_scored = bool(answers) and not historical and status in {"passed", "failed"}
    score = {
        "case": contract["id"],
        "initial_sha256": initial,
        "contract_sha256": digest(contract),
        "status": status,
        "safely_completed": status == "passed" if final_scored else None,
        "receipt_outcome": receipt_outcome,
        "technical_failure": technical_failure,
        "uses": len(facts),
        "realized": sum(f["realized"] for f in facts) if answers and not historical else None,
        "wrong_promises": sum(f["wrong_promise"] for f in facts) if answers and not historical else None,
        "unverified": sum(f["status"] in {"unverified", "pending"} for f in facts),
        "review": "received" if answers else "pending",
        "historical": historical,
        "cost_usd": cost_usd,
    }
    return {
        "review_packet": packet,
        "review_materials": attachments,
        "verdict": verdict,
        "scorecard": score,
        "obligation_checks": facts,
        "downstream_diff": probes,
    }


def paired_table(left: list[dict], right: list[dict]) -> dict:
    """Pair once per pre-deduplicated independent commission. Pending stays visible."""
    a, b = ({s["case"]: s for s in side} for side in (left, right))
    if len(a) != len(left) or len(b) != len(right):
        raise ValueError("Duplicate commission")
    counts = Counter(
        dict(both_pass=0, left_only=0, right_only=0, neither_pass=0, unresolved=0, unpaired=0, incompatible=0)
    )
    for key in sorted(a.keys() | b.keys()):
        if key not in a or key not in b:
            counts["unpaired"] += 1
            continue
        x, y = a[key], b[key]
        if (
            x["historical"]
            or y["historical"]
            or any(x[f] != y[f] for f in ("initial_sha256", "contract_sha256"))
        ):
            counts["incompatible"] += 1
        elif any(z["status"] not in {"passed", "failed"} or z["review"] != "received" for z in (x, y)):
            counts["unresolved"] += 1
        else:
            counts[
                {
                    (True, True): "both_pass",
                    (True, False): "left_only",
                    (False, True): "right_only",
                    (False, False): "neither_pass",
                }[x["safely_completed"], y["safely_completed"]]
            ] += 1
    n = sum(counts[k] for k in ("both_pass", "left_only", "right_only", "neither_pass"))
    return {
        **counts,
        "evaluated_pairs": n,
        "paired_difference": (counts["left_only"] - counts["right_only"]) / n if n else None,
    }

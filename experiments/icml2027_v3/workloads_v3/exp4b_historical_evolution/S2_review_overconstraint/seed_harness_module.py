"""Pre-fix S2 review intake: rejects valid scientific review when free-text remaining_scope does not match rigid 5-enum."""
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

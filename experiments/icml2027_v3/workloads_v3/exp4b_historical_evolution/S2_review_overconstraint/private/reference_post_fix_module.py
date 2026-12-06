"""Post-fix S2 review intake: removes brittle enum over-constraint while strictly enforcing evidence & substantive comment."""
def intake_review(case_input: dict) -> dict:
    verdict = case_input.get("verdict")
    evidence_refs = case_input.get("evidence_refs") or []
    comment = (case_input.get("comment") or "").strip()
    if verdict not in {"adopt", "revise", "reject"}:
        return {"status": "rejected", "reason": "invalid_verdict"}
    if not comment or len(evidence_refs) == 0:
        return {"status": "rejected", "reason": "unsubstantiated_review_missing_evidence_or_comment"}
    return {"status": "accepted", "verdict": verdict, "comment": comment}

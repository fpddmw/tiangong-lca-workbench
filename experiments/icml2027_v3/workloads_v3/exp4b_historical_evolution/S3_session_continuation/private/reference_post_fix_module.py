"""Post-fix S3 continuation check: validates latest return + intact owner/scope while ignoring historical stopped empty turns."""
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

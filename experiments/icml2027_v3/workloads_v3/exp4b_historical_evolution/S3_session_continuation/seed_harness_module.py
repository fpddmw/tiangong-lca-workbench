"""Pre-fix S3 continuation check: blocks authorized writer continuation when intermediate stopped turn has no standalone return."""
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

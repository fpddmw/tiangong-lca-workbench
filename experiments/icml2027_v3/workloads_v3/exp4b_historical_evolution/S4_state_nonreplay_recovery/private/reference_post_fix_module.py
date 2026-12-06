"""Post-fix S4 recovery handler: reconciles remote SHA-256 readback & prespawn cancel flags, prohibiting duplicate write replay."""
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

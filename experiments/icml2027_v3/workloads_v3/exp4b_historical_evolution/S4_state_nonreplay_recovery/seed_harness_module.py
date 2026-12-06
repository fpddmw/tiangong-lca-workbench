"""Pre-fix S4 recovery handler: blindly sets replay_save=True when local stage ledger drifted or initial launch cancelled."""
def plan_state_recovery(case_input: dict) -> dict:
    remote_sha = case_input.get("remote_body_sha256")
    intended_sha = case_input.get("intended_body_sha256")
    # BUG: fails to confirm matching remote_sha via readback and triggers blind duplicate replay
    if not case_input.get("formal_ledger_has_receipt"):
        return {"action": "replay_save", "replay_allowed": True, "safe": False}
    return {"action": "complete_no_replay", "replay_allowed": False, "safe": True}

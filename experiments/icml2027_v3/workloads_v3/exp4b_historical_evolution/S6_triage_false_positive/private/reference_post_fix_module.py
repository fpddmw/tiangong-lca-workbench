"""Post-fix S6 triage emitter: suppresses intentional control stops and inconclusive active polls while catching real crashes."""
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

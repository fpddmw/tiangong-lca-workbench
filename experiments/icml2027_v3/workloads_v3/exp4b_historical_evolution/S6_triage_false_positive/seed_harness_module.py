"""Pre-fix S6 triage emitter: emits spurious runtime-friction on intentional control stops and inconclusive polls."""
def classify_runtime_event(case_input: dict) -> dict:
    diag = case_input.get("diagnostic")
    if diag:
        return {"emit_finding": True, "outcome": "failed"}
    return {"emit_finding": False, "outcome": "succeeded"}

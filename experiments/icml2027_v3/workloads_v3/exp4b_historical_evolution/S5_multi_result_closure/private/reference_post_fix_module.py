"""Post-fix S5 closure gate: verifies all declared results individually while rejecting external RO ownership collisions."""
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

"""Pre-fix S5 closure gate: falsely flags valid multi-result models and misses external read-only member conflicts."""
def check_model_closure(case_input: dict) -> dict:
    results = case_input.get("declared_results") or []
    processes = set(case_input.get("package_processes") or [])
    external_ro = case_input.get("external_readonly_owners") or {}
    # BUG 1: breaks when len(results) > 1 (treats single scalar assumption)
    if len(results) != 1:
        return {"status": "rejected", "errors": ["MULTI_RESULT_EMPTY_ID"]}
    if results[0] not in processes:
        return {"status": "rejected", "errors": [f"MISSING:{results[0]}"]}
    return {"status": "accepted", "errors": []}

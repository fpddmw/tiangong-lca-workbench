"""Post-fix S1 delivery parser: recovers pre-checked accepted payload verbatim without dropping safety checks."""
import json, re

def process_delivery(case_input: dict) -> dict:
    raw_text = case_input.get("final_text", "")
    prechecked = case_input.get("prechecked_delivery")
    if isinstance(prechecked, dict) and prechecked.get("accepted") and isinstance(prechecked.get("payload"), dict):
        payload = prechecked["payload"]
        if payload.get("nodes") and payload.get("deliverables"):
            return {"status": "accepted", "reason": "prechecked_preserved", "preserved_payload": payload}
    # Fallback: extract fenced ```json block ONLY if non-empty nodes & deliverables
    m = re.search(r"```json\s*(\{.*?\})\s*```", raw_text, re.S)
    candidate = m.group(1) if m else raw_text
    try:
        parsed = json.loads(candidate)
        if isinstance(parsed, dict) and parsed.get("nodes") and parsed.get("deliverables"):
            return {"status": "accepted", "reason": "valid_json", "preserved_payload": parsed}
    except Exception:
        pass
    return {"status": "rejected", "reason": "missing_or_invalid_delivery", "preserved_payload": None}

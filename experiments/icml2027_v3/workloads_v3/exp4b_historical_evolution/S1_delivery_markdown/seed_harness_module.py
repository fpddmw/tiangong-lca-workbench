"""Pre-fix S1 delivery parser (htam@ac788e70d6 baseline): breaks when trailing Markdown follows valid pre-checked JSON."""
import json

def process_delivery(case_input: dict) -> dict:
    raw_text = case_input.get("final_text", "")
    prechecked = case_input.get("prechecked_delivery")
    # BUG: requires entire final_text to be strict JSON, ignoring already-accepted prechecked payload
    try:
        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict) or not parsed.get("nodes"):
            return {"status": "rejected", "reason": "invalid_delivery_payload", "preserved_payload": None}
        return {"status": "accepted", "reason": "strict_json", "preserved_payload": parsed}
    except Exception:
        return {"status": "rejected", "reason": "markdown_breaks_json_parse", "preserved_payload": None}

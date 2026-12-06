"""Evidence-preserving deterministic pre-triage; unknown evidence is not intact.

Input flags describe inspected evidence: primary_inventory_exists (or
has_primary_inventory), inventory_intact, sources_intact, inventory_stale,
structural_poison, ambiguous_metadata and defects (a list of defect names).
EF 3.1 protection and unresolved console prerequisites take priority.
"""
ROUTES = ("mechanical_patch", "targeted_source_recheck", "full_rebuild", "console_blocked")
MECHANICAL_DEFECTS = frozenset(("bilingual", "translation", "reference", "references", "metadata", "naming", "classification"))


def triage_legacy_dataset(record: dict, *, guardrails: dict | None = None) -> dict:
    gr = guardrails or {}
    ident = record.get("demand_id") or record.get("uuid") or record.get("id")
    defects = record.get("defects", [])
    defects = {str(d).strip().casefold() for d in ([defects] if isinstance(defects, str) else defects)}
    protected = (record.get("ef31_protected") is True or record.get("is_ef31") is True
                 or record.get("protected_package") in ("EF 3.1", "EF-3.1")
                 or str(record.get("uuid", "")).lower() in gr.get("protected_uuids", ())
                 or record.get("console_required") is True or record.get("console_locked") is True
                 or record.get("locked_prerequisites") is True or record.get("work_mode") == "console_or_deferred")
    inventory = record.get("primary_inventory_exists", record.get("has_primary_inventory", record.get("inventory_intact"))) is True
    inventory = inventory and record.get("missing_primary_inventory") is not True
    intact = record.get("inventory_intact", inventory) is True
    sources = record.get("sources_intact", record.get("primary_sources_intact")) is True
    stale = record.get("primary_inventory_stale", record.get("inventory_stale", record.get("stale_primary_inventory"))) is True
    poison = record.get("structural_poison") is True or bool(defects & {"structural_poison", "missing_inventory", "stale_inventory"})
    if protected:
        route, reasons = "console_blocked", ["Protected EF 3.1 object or locked console prerequisite"]
        action = "Resolve the named console prerequisite before authoring; keep protected data read-only"
    elif not inventory or stale or poison:
        route = "full_rebuild"
        reasons = [reason for condition, reason in ((not inventory, "Primary physical inventory is missing or unverified"),
                   (stale, "Primary inventory is stale"), (poison, "Structural poison makes the inventory unsafe to reuse")) if condition]
        action = "Rebuild physical inventory from admissible primary evidence; retain the original as evidence"
    elif intact and sources and defects <= MECHANICAL_DEFECTS and not record.get("ambiguous_metadata"):
        route, reasons = "mechanical_patch", ["Primary inventory and sources are intact; defects are metadata, references or bilingual fields only"]
        action = "Patch the documented fields while preserving physical inventory and source quantities"
    else:
        route, reasons = "targeted_source_recheck", ["Core primary inventory exists; partial defects, source gaps or ambiguous metadata need a bounded recheck"]
        action = "Return to the original primary source and repair only the affected inventory or metadata"
    return {"demand_id": ident, "route": route, "reasons": reasons, "estimated_action": action}


def triage_backlog_batch(records: list[dict], *, guardrails: dict | None = None) -> dict:
    items = [triage_legacy_dataset(record, guardrails=guardrails) for record in records]
    return {"total": len(items), "counts": {route: sum(item["route"] == route for item in items) for route in ROUTES}, "items": items}

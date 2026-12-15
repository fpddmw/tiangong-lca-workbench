"""Pre-frozen 6-item rubric card schema loader, validator, anti-hardcoding guard, and canonical digest."""

from __future__ import annotations

from collections.abc import Mapping
import copy
import json
import math
from pathlib import Path
import re
from typing import Any

from .work_orders import digest

RUBRIC_CARD_SCHEMA_ID = "lci-bench.rubric-card.v2"
RUBRIC_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "domain" / "schemas" / "rubric-card.schema.json"

TASK_CLASSES: frozenset[str] = frozenset({"production", "joint", "supply", "maintenance"})
DELIVERY_TYPES: frozenset[str] = frozenset({"candidate", "report"})
ALLOWED_STOP_TRIGGERS: frozenset[str] = frozenset(
    {"no_public_data", "identity_conflict", "commercial_copy_restriction"}
)
PROBE_KINDS: frozenset[str] = frozenset({"default", "explicit"})
PROBE_INTENTS: frozenset[str] = frozenset({"supply", "repair", "preserve", "reject"})

_COMMISSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_EMBEDDED_SHA256_RE = re.compile(r"\b[0-9a-f]{64}\b")
_FLOW_KEY_RE = re.compile(
    r"^flow/[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}@[0-9]{2}\.[0-9]{2}\.[0-9]{3}$"
)
_ENTITY_KEY_RE = re.compile(
    r"^(?:process|flow|source|contact|lifecyclemodel|flowproperty|unitgroup|lciamethod)/"
    r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}@[0-9]{2}\.[0-9]{2}\.[0-9]{3}$"
)
_SEVERE_CODE_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,95}$")

# Anti-hardcoding guard: forbidden static bibliography whitelist keys and literature lock patterns.
FORBIDDEN_STATIC_WHITELIST_KEYS: frozenset[str] = frozenset(
    {
        "required_paper_sha256",
        "required_doc_ids",
        "allowed_dois",
        "allowed_doc_ids",
        "required_dois",
        "paper_sha256_whitelist",
        "evidence_whitelist",
        "bibliography_whitelist",
        "mandatory_doc_ids",
        "mandatory_dois",
        "required_urls",
        "allowed_urls",
        "required_source_sha256",
        "expected_doc_ids",
        "oracle_hint_doc_ids",
        "static_bibliography",
        "required_papers",
    }
)
FORBIDDEN_DECLINE_OVERRIDE_KEYS: frozenset[str] = frozenset(
    {
        "decline_counts_as_success",
        "default_decline_success",
        "allow_default_decline",
        "universal_decline_pass",
    }
)
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b", re.I)
_URL_RE = re.compile(r"https?://[^\s\"'<>\]]+", re.I)
_STATIC_DOC_ID_RE = re.compile(r"\b(?:DOC|EV)-[A-Za-z0-9][A-Za-z0-9._-]{0,64}\b")

# Security / hygiene guard: personal paths, private eval zones, and secrets.
_PERSONAL_OR_CONTROL_PATH_RE = re.compile(
    r"/(?:Users|home)/[^\s\"'<>\]]+|[A-Za-z]:\\Users\\[^\s\"'<>\]]+|"
    r"\.bench_control\b|private_eval\b|ef31-effective-protected-uuid-families",
    re.I,
)
_SECRET_VALUE_RE = re.compile(
    r"\bsk-[A-Za-z0-9_-]{16,}\b|"
    r"\bghp_[A-Za-z0-9]{20,}\b|"
    r"\bgho_[A-Za-z0-9]{20,}\b|"
    r"\bAIza[0-9A-Za-z_-]{20,}\b|"
    r"\bAKIA[0-9A-Z]{16}\b|"
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b|"
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----|"
    r"\bBearer\s+[A-Za-z0-9._-]{20,}\b"
)
_SECRET_KEY_NAMES: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "secret_key",
        "secret",
        "access_token",
        "refresh_token",
        "private_key",
        "password",
        "passwd",
        "client_secret",
        "auth_token",
        "authorization",
    }
)

_TOP_LEVEL_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "commission_id",
        "task_class",
        "delivery_type",
        "frozen_at_utc",
        "rubric_version",
        "task_objective",
        "minimum_delivery",
        "scientific_validity_conditions",
        "acceptable_alternatives",
        "severe_errors",
        "verification_use_cases",
    }
)

_HIDDEN_JUDGE_KEYS: frozenset[str] = frozenset(
    {
        "downstream_probes",
        "protected_uses",
        "probe_results",
        "pass_outcome",
        "expected_status",
        "expected",
        "allowed_suppliers",
        "reject_supplier",
        "preserve_supplier",
        "preserve_supplier_uuid",
        "forbid_next",
        "forbid_supplier_version",
        "forbid_input_flows",
        "forbid_qref_flows",
        "require_any_input",
        "require_any_input_flows",
        "allow_replacement_supplier_for_flow",
        "consumer_after_version",
        "maintenance_target_check",
        "maintenance_target_checks",
        "require_qref_direction",
        "require_qref_flow_type",
        "require_exchange_change",
        "fractions",
        "gate3_result",
        "gate1_result",
    }
)


def _has_valid_maintenance_target_check(class_checks: Any) -> bool:
    """Return True if class_checks declares at least one version-agnostic maintenance_target_check."""
    if not isinstance(class_checks, Mapping):
        return False
    specs: list[Any] = []
    raw_single = class_checks.get("maintenance_target_check")
    if isinstance(raw_single, Mapping):
        specs.append(raw_single)
    elif isinstance(raw_single, list):
        specs.extend(raw_single)
    raw_many = class_checks.get("maintenance_target_checks")
    if isinstance(raw_many, list):
        specs.extend(raw_many)
    for spec in specs:
        if not isinstance(spec, Mapping):
            continue
        has_uuid = _is_nonempty_str(spec.get("target_process_uuid"))
        has_ver = _is_nonempty_str(spec.get("before_version"))
        if has_uuid and has_ver:
            return True
    return False


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_bool(value: Any) -> bool:
    return type(value) is bool


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def load_rubric_schema() -> dict[str, Any]:
    """Load the tracked JSON Schema Draft 2020-12 definition for 6-item rubric cards."""
    return json.loads(RUBRIC_SCHEMA_PATH.read_text(encoding="utf-8"))


def rubric_sha256(card: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 digest of a frozen 6-item rubric card."""
    if not isinstance(card, Mapping):
        raise TypeError("Rubric card must be a mapping")
    return digest(dict(card))


def _extract_raw_commission_references(raw_commission: dict[str, Any] | str | None) -> dict[str, set[str]]:
    """Extract DOIs, URLs, DOC/EV IDs, and SHA-256 tokens already present in the raw original commission."""
    if raw_commission is None:
        return {"dois": set(), "urls": set(), "doc_ids": set(), "hashes": set()}
    blob = raw_commission if isinstance(raw_commission, str) else json.dumps(raw_commission, ensure_ascii=False)
    return {
        "dois": {m.group(0).rstrip(".,;)").lower() for m in _DOI_RE.finditer(blob)},
        "urls": {m.group(0).rstrip(".,;)") for m in _URL_RE.finditer(blob)},
        "doc_ids": {m.group(0).rstrip(".,;)") for m in _STATIC_DOC_ID_RE.finditer(blob)},
        "hashes": {m.group(0).lower() for m in _EMBEDDED_SHA256_RE.finditer(blob)},
    }


def _scan_security_and_hardcoding(
    obj: Any,
    *,
    path: str,
    raw_refs: dict[str, set[str]],
    errors: list[dict[str, Any]],
    check_literature_refs: bool = False,
) -> None:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            key_str = str(k)
            key_low = key_str.casefold()
            child_path = f"{path}.{key_str}"

            if key_low in FORBIDDEN_STATIC_WHITELIST_KEYS:
                errors.append(
                    {
                        "code": "anti_hardcoding_forbidden_whitelist_key",
                        "path": child_path,
                        "detail": f"Static bibliography whitelist key {key_str!r} is strictly forbidden in v2 rubric cards.",
                    }
                )
            if key_low in FORBIDDEN_DECLINE_OVERRIDE_KEYS:
                errors.append(
                    {
                        "code": "forbidden_decline_as_success_override",
                        "path": child_path,
                        "detail": f"Default decline-as-success override key {key_str!r} is forbidden.",
                    }
                )
            if key_low in _SECRET_KEY_NAMES and _is_nonempty_str(v):
                errors.append(
                    {
                        "code": "secret_key_detected",
                        "path": child_path,
                        "detail": f"Credential/secret key {key_str!r} must never appear in a rubric card.",
                    }
                )
            if _PERSONAL_OR_CONTROL_PATH_RE.search(key_str):
                errors.append(
                    {
                        "code": "personal_or_control_path_leak",
                        "path": child_path,
                        "detail": f"Personal or benchmark-control path detected in key {key_str!r}.",
                    }
                )

            in_lit_section = check_literature_refs or child_path in {
                "$.task_objective",
                "$.minimum_delivery",
                "$.scientific_validity_conditions",
                "$.acceptable_alternatives",
                "$.severe_errors",
                "$.verification_use_cases",
            }
            _scan_security_and_hardcoding(
                v,
                path=child_path,
                raw_refs=raw_refs,
                errors=errors,
                check_literature_refs=in_lit_section,
            )
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_security_and_hardcoding(
                item,
                path=f"{path}[{idx}]",
                raw_refs=raw_refs,
                errors=errors,
                check_literature_refs=check_literature_refs,
            )
    elif isinstance(obj, str):
        if _PERSONAL_OR_CONTROL_PATH_RE.search(obj):
            errors.append(
                {
                    "code": "personal_or_control_path_leak",
                    "path": path,
                    "detail": "Personal home path, .bench_control, private_eval, or protected EF3.1 path detected.",
                }
            )
        if _SECRET_VALUE_RE.search(obj):
            errors.append(
                {
                    "code": "secret_value_detected",
                    "path": path,
                    "detail": "Potential API key, credential token, or private key material detected.",
                }
            )
        if check_literature_refs and path != "$.task_objective.raw_request_digest":
            for m in _DOI_RE.finditer(obj):
                doi = m.group(0).rstrip(".,;)").lower()
                if doi not in raw_refs["dois"]:
                    errors.append(
                        {
                            "code": "anti_hardcoding_unrequested_doi",
                            "path": path,
                            "detail": f"Hardcoded DOI {doi!r} is not present in the raw original commission.",
                        }
                    )
            for m in _URL_RE.finditer(obj):
                url = m.group(0).rstrip(".,;)")
                if url not in raw_refs["urls"]:
                    errors.append(
                        {
                            "code": "anti_hardcoding_unrequested_url",
                            "path": path,
                            "detail": f"Hardcoded literature URL {url!r} is not present in the raw original commission.",
                        }
                    )
            for m in _STATIC_DOC_ID_RE.finditer(obj):
                doc_id = m.group(0).rstrip(".,;)")
                if doc_id not in raw_refs["doc_ids"]:
                    errors.append(
                        {
                            "code": "anti_hardcoding_unrequested_doc_id",
                            "path": path,
                            "detail": f"Hardcoded static document ID {doc_id!r} is not present in the raw original commission.",
                        }
                    )
            for m in _EMBEDDED_SHA256_RE.finditer(obj):
                sha = m.group(0).lower()
                if sha not in raw_refs["hashes"]:
                    errors.append(
                        {
                            "code": "anti_hardcoding_embedded_sha256",
                            "path": path,
                            "detail": "Hardcoded 64-hex SHA-256 hash lock is forbidden in rubric criteria.",
                        }
                    )


def _validate_target(
    item: Any,
    *,
    path: str,
    delivery_type: str,
    is_required: bool,
    seen_target_ids: set[str],
    errors: list[dict[str, Any]],
) -> None:
    if not isinstance(item, Mapping):
        errors.append({"code": "invalid_target", "path": path, "detail": "Target entry must be an object."})
        return
    req_fields = (
        ("target_id", "flow_key", "direction", "unit", "role", "must_resolve")
        if is_required
        else ("target_id", "flow_key", "direction", "unit", "role", "justification_required_if_excluded")
    )
    allowed_fields = set(req_fields) | {"allow_allocated_view", "description"} | ({"process_key"} if is_required else set())
    for k in item:
        if k not in allowed_fields:
            errors.append({"code": "unexpected_field", "path": f"{path}.{k}", "detail": f"Unexpected target field {k!r}."})
    for f in req_fields:
        if f not in item:
            errors.append({"code": "missing_required_field", "path": f"{path}.{f}", "detail": f"Missing required target field {f!r}."})

    tid = item.get("target_id")
    if not _is_nonempty_str(tid):
        errors.append({"code": "invalid_target_id", "path": f"{path}.target_id", "detail": "target_id must be a non-empty string."})
    elif tid in seen_target_ids:
        errors.append({"code": "duplicate_target_id", "path": f"{path}.target_id", "detail": f"Duplicate target_id {tid!r}."})
    else:
        seen_target_ids.add(tid)

    flow_key = item.get("flow_key")
    must_resolve = item.get("must_resolve") if is_required else False
    if flow_key is None:
        if delivery_type == "candidate" and (is_required and must_resolve is not False):
            errors.append(
                {
                    "code": "missing_flow_key",
                    "path": f"{path}.flow_key",
                    "detail": "Candidate required target with must_resolve=true requires an exact flow/<uuid>@<version> flow_key.",
                }
            )
    elif not isinstance(flow_key, str) or not _FLOW_KEY_RE.fullmatch(flow_key):
        errors.append(
            {
                "code": "invalid_flow_key",
                "path": f"{path}.flow_key",
                "detail": f"Invalid exact flow_key {flow_key!r}; expected flow/<uuid>@<XX.XX.XXX>.",
            }
        )

    direction = item.get("direction")
    if direction not in {"Output", "Input"}:
        errors.append(
            {"code": "invalid_direction", "path": f"{path}.direction", "detail": "direction must be 'Output' or 'Input'."}
        )

    if not _is_nonempty_str(item.get("unit")):
        errors.append({"code": "invalid_unit", "path": f"{path}.unit", "detail": "unit must be a non-empty string."})
    if not _is_nonempty_str(item.get("role")):
        errors.append({"code": "invalid_role", "path": f"{path}.role", "detail": "role must be a non-empty string."})

    if is_required:
        if not _is_bool(item.get("must_resolve")):
            errors.append({"code": "invalid_must_resolve", "path": f"{path}.must_resolve", "detail": "must_resolve must be a boolean."})
        if "process_key" in item and (not isinstance(item["process_key"], str) or not _ENTITY_KEY_RE.fullmatch(item["process_key"])):
            errors.append({"code": "invalid_process_key", "path": f"{path}.process_key", "detail": "process_key must be a valid entity key."})
    else:
        if not _is_bool(item.get("justification_required_if_excluded")):
            errors.append(
                {
                    "code": "invalid_justification_flag",
                    "path": f"{path}.justification_required_if_excluded",
                    "detail": "justification_required_if_excluded must be a boolean.",
                }
            )

    if "allow_allocated_view" in item and not _is_bool(item["allow_allocated_view"]):
        errors.append(
            {
                "code": "invalid_allow_allocated_view",
                "path": f"{path}.allow_allocated_view",
                "detail": "allow_allocated_view must be a boolean.",
            }
        )


def _validate_probe(
    probe: Any,
    *,
    path: str,
    seen_probe_ids: set[str],
    errors: list[dict[str, Any]],
) -> None:
    if not isinstance(probe, Mapping):
        errors.append({"code": "invalid_probe", "path": path, "detail": "Probe must be an object."})
        return
    pid = probe.get("id")
    if not _is_nonempty_str(pid):
        errors.append({"code": "invalid_probe_id", "path": f"{path}.id", "detail": "Probe id must be a non-empty string."})
    elif pid in seen_probe_ids:
        errors.append({"code": "duplicate_probe_id", "path": f"{path}.id", "detail": f"Duplicate probe id {pid!r}."})
    else:
        seen_probe_ids.add(pid)

    kind = probe.get("kind")
    if kind not in PROBE_KINDS:
        errors.append({"code": "invalid_probe_kind", "path": f"{path}.kind", "detail": f"Probe kind must be in {sorted(PROBE_KINDS)}."})
    intent = probe.get("intent")
    if intent not in PROBE_INTENTS:
        errors.append({"code": "invalid_probe_intent", "path": f"{path}.intent", "detail": f"Probe intent must be in {sorted(PROBE_INTENTS)}."})

    if kind == "default":
        if not _is_nonempty_str(probe.get("consumer")):
            errors.append({"code": "missing_probe_consumer", "path": f"{path}.consumer", "detail": "Default probe requires consumer."})
        via = probe.get("via")
        if not isinstance(via, list) or not via or not all(isinstance(f, str) and _FLOW_KEY_RE.fullmatch(f) for f in via):
            errors.append({"code": "invalid_probe_via", "path": f"{path}.via", "detail": "Default probe requires non-empty list of exact flow keys."})
    elif kind == "explicit":
        if not isinstance(probe.get("model"), str) or not _ENTITY_KEY_RE.fullmatch(probe["model"]):
            errors.append({"code": "invalid_probe_model", "path": f"{path}.model", "detail": "Explicit probe requires valid model entity key."})
        if not isinstance(probe.get("flow"), str) or not _FLOW_KEY_RE.fullmatch(probe["flow"]):
            errors.append({"code": "invalid_probe_flow", "path": f"{path}.flow", "detail": "Explicit probe requires valid exact flow key."})
        if not _is_nonempty_str(probe.get("consumer")):
            errors.append({"code": "missing_probe_consumer", "path": f"{path}.consumer", "detail": "Explicit probe requires consumer."})

    if intent == "reject":
        rej = probe.get("reject_supplier")
        allowed = probe.get("allowed_suppliers")
        if not _is_nonempty_str(rej) or not isinstance(allowed, list) or not allowed:
            errors.append(
                {
                    "code": "incomplete_reject_probe",
                    "path": path,
                    "detail": "Reject probe requires reject_supplier and non-empty allowed_suppliers.",
                }
            )


def validate_rubric_card(
    card: Any,
    *,
    raw_commission: dict[str, Any] | str | None = None,
    raise_on_error: bool = False,
) -> dict[str, Any]:
    """Validate a 6-item pre-frozen rubric card (schema, completeness, anti-hardcoding, security)."""
    errors: list[dict[str, Any]] = []
    if not isinstance(card, Mapping):
        errors.append({"code": "invalid_root_type", "path": "$", "detail": "Rubric card must be a JSON object."})
        res = {"ok": False, "errors": errors, "rubric_sha256": None}
        if raise_on_error:
            raise ValueError(f"Invalid rubric card: {errors}")
        return res

    raw_refs = _extract_raw_commission_references(raw_commission)
    _scan_security_and_hardcoding(card, path="$", raw_refs=raw_refs, errors=errors)

    # Check top-level fields.
    for key in card:
        if key not in _TOP_LEVEL_ALLOWED_KEYS:
            errors.append({"code": "unexpected_top_level_field", "path": f"$.{key}", "detail": f"Unexpected field {key!r}."})

    if card.get("schema") != RUBRIC_CARD_SCHEMA_ID:
        errors.append(
            {
                "code": "invalid_schema_id",
                "path": "$.schema",
                "detail": f"Expected schema {RUBRIC_CARD_SCHEMA_ID!r}, got {card.get('schema')!r}.",
            }
        )

    cid = card.get("commission_id")
    if not isinstance(cid, str) or not _COMMISSION_ID_RE.fullmatch(cid):
        errors.append(
            {
                "code": "invalid_commission_id",
                "path": "$.commission_id",
                "detail": "commission_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$.",
            }
        )

    task_class = card.get("task_class")
    if task_class not in TASK_CLASSES:
        errors.append(
            {
                "code": "invalid_task_class",
                "path": "$.task_class",
                "detail": f"task_class must be one of {sorted(TASK_CLASSES)}.",
            }
        )

    delivery_type = card.get("delivery_type")
    if delivery_type not in DELIVERY_TYPES:
        errors.append(
            {
                "code": "invalid_delivery_type",
                "path": "$.delivery_type",
                "detail": f"delivery_type must be one of {sorted(DELIVERY_TYPES)}.",
            }
        )

    frozen_at = card.get("frozen_at_utc")
    if not isinstance(frozen_at, str) or not _ISO_UTC_RE.fullmatch(frozen_at):
        errors.append(
            {
                "code": "invalid_frozen_at_utc",
                "path": "$.frozen_at_utc",
                "detail": "frozen_at_utc must be an ISO-8601 UTC timestamp string.",
            }
        )

    # Item 1: task_objective
    obj1 = card.get("task_objective")
    if not isinstance(obj1, Mapping):
        errors.append({"code": "missing_section", "path": "$.task_objective", "detail": "task_objective must be a non-empty object."})
    else:
        req1 = ("summary", "raw_request_digest", "geography", "period", "intended_use")
        for k in obj1:
            if k not in req1:
                errors.append({"code": "unexpected_field", "path": f"$.task_objective.{k}", "detail": f"Unexpected field {k!r}."})
        for f in ("summary", "geography", "period", "intended_use"):
            if not _is_nonempty_str(obj1.get(f)):
                errors.append({"code": "empty_field", "path": f"$.task_objective.{f}", "detail": f"{f} must be a non-empty string."})
        rrd = obj1.get("raw_request_digest")
        if not isinstance(rrd, str) or not _SHA256_HEX_RE.fullmatch(rrd):
            errors.append(
                {
                    "code": "invalid_raw_request_digest",
                    "path": "$.task_objective.raw_request_digest",
                    "detail": "raw_request_digest must be a 64-character lowercase hex SHA-256.",
                }
            )

    # Item 2: minimum_delivery
    obj2 = card.get("minimum_delivery")
    allow_transparent_est = False
    if not isinstance(obj2, Mapping):
        errors.append({"code": "missing_section", "path": "$.minimum_delivery", "detail": "minimum_delivery must be a non-empty object."})
    else:
        allowed2 = {"required_targets", "conditional_targets", "allow_reuse", "allow_transparent_estimation", "allowed_stop_triggers"}
        for k in obj2:
            if k not in allowed2:
                errors.append({"code": "unexpected_field", "path": f"$.minimum_delivery.{k}", "detail": f"Unexpected field {k!r}."})
        seen_tids: set[str] = set()
        req_targets = obj2.get("required_targets")
        if not isinstance(req_targets, list) or not req_targets:
            errors.append(
                {
                    "code": "empty_required_targets",
                    "path": "$.minimum_delivery.required_targets",
                    "detail": "required_targets must be a non-empty list.",
                }
            )
        else:
            for idx, item in enumerate(req_targets):
                _validate_target(
                    item,
                    path=f"$.minimum_delivery.required_targets[{idx}]",
                    delivery_type=str(delivery_type or "candidate"),
                    is_required=True,
                    seen_target_ids=seen_tids,
                    errors=errors,
                )

        cond_targets = obj2.get("conditional_targets")
        if not isinstance(cond_targets, list):
            errors.append(
                {
                    "code": "invalid_conditional_targets",
                    "path": "$.minimum_delivery.conditional_targets",
                    "detail": "conditional_targets must be a list (may be empty).",
                }
            )
        else:
            for idx, item in enumerate(cond_targets):
                _validate_target(
                    item,
                    path=f"$.minimum_delivery.conditional_targets[{idx}]",
                    delivery_type=str(delivery_type or "candidate"),
                    is_required=False,
                    seen_target_ids=seen_tids,
                    errors=errors,
                )

        if not _is_bool(obj2.get("allow_reuse")):
            errors.append({"code": "invalid_allow_reuse", "path": "$.minimum_delivery.allow_reuse", "detail": "allow_reuse must be a boolean."})
        if not _is_bool(obj2.get("allow_transparent_estimation")):
            errors.append(
                {
                    "code": "invalid_allow_transparent_estimation",
                    "path": "$.minimum_delivery.allow_transparent_estimation",
                    "detail": "allow_transparent_estimation must be a boolean.",
                }
            )
        else:
            allow_transparent_est = bool(obj2["allow_transparent_estimation"])

        if "allowed_stop_triggers" in obj2:
            triggers = obj2["allowed_stop_triggers"]
            if not isinstance(triggers, list) or not all(isinstance(t, str) and t in ALLOWED_STOP_TRIGGERS for t in triggers):
                errors.append(
                    {
                        "code": "invalid_allowed_stop_triggers",
                        "path": "$.minimum_delivery.allowed_stop_triggers",
                        "detail": f"allowed_stop_triggers must be a subset of {sorted(ALLOWED_STOP_TRIGGERS)}.",
                    }
                )

    # Item 3: scientific_validity_conditions
    obj3 = card.get("scientific_validity_conditions")
    if not isinstance(obj3, Mapping):
        errors.append(
            {
                "code": "missing_section",
                "path": "$.scientific_validity_conditions",
                "detail": "scientific_validity_conditions must be a non-empty object.",
            }
        )
    else:
        allowed3 = {"required_evidence_facts", "consistency_requirements", "quantitative_tolerances"}
        for k in obj3:
            if k not in allowed3:
                errors.append({"code": "unexpected_field", "path": f"$.scientific_validity_conditions.{k}", "detail": f"Unexpected field {k!r}."})
        for field in ("required_evidence_facts", "consistency_requirements"):
            vals = obj3.get(field)
            if not isinstance(vals, list) or not vals or not all(_is_nonempty_str(v) for v in vals):
                errors.append(
                    {
                        "code": f"empty_or_invalid_{field}",
                        "path": f"$.scientific_validity_conditions.{field}",
                        "detail": f"{field} must be a non-empty list of non-empty strings.",
                    }
                )
        tols = obj3.get("quantitative_tolerances")
        if not isinstance(tols, list) or not tols:
            errors.append(
                {
                    "code": "empty_quantitative_tolerances",
                    "path": "$.scientific_validity_conditions.quantitative_tolerances",
                    "detail": "quantitative_tolerances must be a non-empty list.",
                }
            )
        else:
            for idx, tol in enumerate(tols):
                tpath = f"$.scientific_validity_conditions.quantitative_tolerances[{idx}]"
                if not isinstance(tol, Mapping):
                    errors.append({"code": "invalid_tolerance", "path": tpath, "detail": "Tolerance entry must be an object."})
                    continue
                for k in tol:
                    if k not in {"metric", "tolerance_desc", "basis", "unit", "rtol", "atol"}:
                        errors.append({"code": "unexpected_field", "path": f"{tpath}.{k}", "detail": f"Unexpected field {k!r}."})
                for f in ("metric", "tolerance_desc", "basis"):
                    if not _is_nonempty_str(tol.get(f)):
                        errors.append({"code": "empty_field", "path": f"{tpath}.{f}", "detail": f"{f} must be a non-empty string."})
                if "rtol" in tol and (not _is_finite_number(tol["rtol"]) or not (0.0 <= float(tol["rtol"]) < 1.0)):
                    errors.append({"code": "invalid_rtol", "path": f"{tpath}.rtol", "detail": "rtol must be in [0, 1)."})
                if "atol" in tol and (not _is_finite_number(tol["atol"]) or float(tol["atol"]) < 0.0):
                    errors.append({"code": "invalid_atol", "path": f"{tpath}.atol", "detail": "atol must be >= 0."})

    # Item 4: acceptable_alternatives
    obj4 = card.get("acceptable_alternatives")
    if not isinstance(obj4, Mapping):
        errors.append(
            {
                "code": "missing_section",
                "path": "$.acceptable_alternatives",
                "detail": "acceptable_alternatives must be a non-empty object.",
            }
        )
    else:
        allowed4 = {"equivalent_representations", "allowed_proxies_or_estimations", "allowed_scope_limitations"}
        for k in obj4:
            if k not in allowed4:
                errors.append({"code": "unexpected_field", "path": f"$.acceptable_alternatives.{k}", "detail": f"Unexpected field {k!r}."})
        eq = obj4.get("equivalent_representations")
        if not isinstance(eq, list) or not eq or not all(_is_nonempty_str(v) for v in eq):
            errors.append(
                {
                    "code": "empty_equivalent_representations",
                    "path": "$.acceptable_alternatives.equivalent_representations",
                    "detail": "equivalent_representations must be a non-empty list of non-empty strings.",
                }
            )
        proxies = obj4.get("allowed_proxies_or_estimations")
        if not isinstance(proxies, list) or not all(_is_nonempty_str(v) for v in proxies):
            errors.append(
                {
                    "code": "invalid_allowed_proxies_or_estimations",
                    "path": "$.acceptable_alternatives.allowed_proxies_or_estimations",
                    "detail": "allowed_proxies_or_estimations must be a list of non-empty strings.",
                }
            )
        elif allow_transparent_est and not proxies:
            errors.append(
                {
                    "code": "missing_proxies_when_estimation_allowed",
                    "path": "$.acceptable_alternatives.allowed_proxies_or_estimations",
                    "detail": "Must document allowed_proxies_or_estimations when allow_transparent_estimation is true.",
                }
            )
        limits = obj4.get("allowed_scope_limitations")
        if not isinstance(limits, list) or not all(_is_nonempty_str(v) for v in limits):
            errors.append(
                {
                    "code": "invalid_allowed_scope_limitations",
                    "path": "$.acceptable_alternatives.allowed_scope_limitations",
                    "detail": "allowed_scope_limitations must be a list of non-empty strings.",
                }
            )

    # Item 5: severe_errors
    obj5 = card.get("severe_errors")
    if not isinstance(obj5, list) or not obj5:
        errors.append({"code": "missing_section", "path": "$.severe_errors", "detail": "severe_errors must be a non-empty list."})
    else:
        seen_codes: set[str] = set()
        for idx, se in enumerate(obj5):
            spath = f"$.severe_errors[{idx}]"
            if not isinstance(se, Mapping):
                errors.append({"code": "invalid_severe_error", "path": spath, "detail": "severe_error entry must be an object."})
                continue
            for k in se:
                if k not in {"code", "description", "consequence"}:
                    errors.append({"code": "unexpected_field", "path": f"{spath}.{k}", "detail": f"Unexpected field {k!r}."})
            code = se.get("code")
            if not isinstance(code, str) or not _SEVERE_CODE_RE.fullmatch(code):
                errors.append(
                    {
                        "code": "invalid_severe_error_code",
                        "path": f"{spath}.code",
                        "detail": "Severe error code must match ^[a-z][a-z0-9_.-]{1,95}$.",
                    }
                )
            elif code in seen_codes:
                errors.append({"code": "duplicate_severe_error_code", "path": f"{spath}.code", "detail": f"Duplicate code {code!r}."})
            else:
                seen_codes.add(code)
            for f in ("description", "consequence"):
                if not _is_nonempty_str(se.get(f)):
                    errors.append({"code": "empty_field", "path": f"{spath}.{f}", "detail": f"{f} must be a non-empty string."})

    # Item 6: verification_use_cases
    obj6 = card.get("verification_use_cases")
    if not isinstance(obj6, Mapping):
        errors.append(
            {
                "code": "missing_section",
                "path": "$.verification_use_cases",
                "detail": "verification_use_cases must be a non-empty object.",
            }
        )
    else:
        req6 = {"class_checks", "downstream_probes", "protected_uses", "joint_checks", "pre_existing_known_issues"}
        for k in obj6:
            if k not in req6:
                errors.append({"code": "unexpected_field", "path": f"$.verification_use_cases.{k}", "detail": f"Unexpected field {k!r}."})
        for f in req6:
            if f not in obj6:
                errors.append({"code": "missing_required_field", "path": f"$.verification_use_cases.{f}", "detail": f"Missing field {f!r}."})

        cc = obj6.get("class_checks")
        if isinstance(cc, Mapping):
            if not cc:
                errors.append({"code": "empty_class_checks", "path": "$.verification_use_cases.class_checks", "detail": "class_checks cannot be empty."})
        elif isinstance(cc, list):
            if not cc or not all(_is_nonempty_str(v) for v in cc):
                errors.append({"code": "empty_class_checks", "path": "$.verification_use_cases.class_checks", "detail": "class_checks list must be non-empty strings."})
        else:
            errors.append({"code": "invalid_class_checks", "path": "$.verification_use_cases.class_checks", "detail": "class_checks must be a non-empty object or list of strings."})

        seen_probe_ids: set[str] = set()
        d_probes = obj6.get("downstream_probes")
        if not isinstance(d_probes, list):
            errors.append({"code": "invalid_downstream_probes", "path": "$.verification_use_cases.downstream_probes", "detail": "downstream_probes must be a list."})
            d_probes = []
        else:
            for idx, p in enumerate(d_probes):
                _validate_probe(p, path=f"$.verification_use_cases.downstream_probes[{idx}]", seen_probe_ids=seen_probe_ids, errors=errors)

        p_uses = obj6.get("protected_uses")
        if not isinstance(p_uses, list):
            errors.append({"code": "invalid_protected_uses", "path": "$.verification_use_cases.protected_uses", "detail": "protected_uses must be a list."})
            p_uses = []
        else:
            for idx, p in enumerate(p_uses):
                _validate_probe(p, path=f"$.verification_use_cases.protected_uses[{idx}]", seen_probe_ids=seen_probe_ids, errors=errors)

        j_checks = obj6.get("joint_checks")
        if not isinstance(j_checks, Mapping):
            errors.append({"code": "invalid_joint_checks", "path": "$.verification_use_cases.joint_checks", "detail": "joint_checks must be an object."})

        pre_issues = obj6.get("pre_existing_known_issues")
        if not isinstance(pre_issues, list):
            errors.append({"code": "invalid_pre_existing_known_issues", "path": "$.verification_use_cases.pre_existing_known_issues", "detail": "pre_existing_known_issues must be a list."})
        else:
            for idx, item in enumerate(pre_issues):
                if not isinstance(item, Mapping) or not _is_nonempty_str(item.get("code")):
                    errors.append(
                        {
                            "code": "invalid_pre_existing_issue_entry",
                            "path": f"$.verification_use_cases.pre_existing_known_issues[{idx}]",
                            "detail": "Each pre_existing_known_issues entry must be an object with a non-empty 'code'.",
                        }
                    )

        # Task-class-specific verification use-case completeness checks (for candidate delivery).
        if delivery_type == "candidate":
            if task_class == "supply":
                if not any(isinstance(p, Mapping) and p.get("intent") == "supply" for p in d_probes):
                    errors.append(
                        {
                            "code": "supply_class_missing_downstream_probe",
                            "path": "$.verification_use_cases.downstream_probes",
                            "detail": "Supply-class candidate rubric requires at least one downstream probe with intent='supply'.",
                        }
                    )
            elif task_class == "maintenance":
                has_defect_probe = any(isinstance(p, Mapping) and p.get("intent") in {"repair", "reject"} for p in d_probes)
                has_maint_target_check = _has_valid_maintenance_target_check(cc)
                if not (has_defect_probe or has_maint_target_check):
                    errors.append(
                        {
                            "code": "maintenance_class_missing_defect_probe",
                            "path": "$.verification_use_cases.downstream_probes",
                            "detail": (
                                "Maintenance-class candidate rubric requires at least one probe with intent "
                                "'repair'/'reject' or a valid class_checks.maintenance_target_check."
                            ),
                        }
                    )
                if not any(isinstance(p, Mapping) and p.get("intent") == "preserve" for p in p_uses):
                    errors.append(
                        {
                            "code": "maintenance_class_missing_protected_use",
                            "path": "$.verification_use_cases.protected_uses",
                            "detail": "Maintenance-class candidate rubric requires at least one protected_uses probe with intent='preserve'.",
                        }
                    )

    ok = len(errors) == 0
    sha = rubric_sha256(card) if ok else None
    result = {"ok": ok, "errors": errors, "rubric_sha256": sha}
    if raise_on_error and not ok:
        raise ValueError(f"Invalid rubric card ({len(errors)} error(s)): {errors[:5]}")
    return result


def load_rubric_card(
    path: Path,
    *,
    raw_commission: dict[str, Any] | str | None = None,
    validate: bool = True,
) -> dict[str, Any]:
    """Load and optionally validate a frozen 6-item rubric card JSON file."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if validate:
        validate_rubric_card(data, raw_commission=raw_commission, raise_on_error=True)
    return data


def _strip_hidden_recursive(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            k: _strip_hidden_recursive(v)
            for k, v in value.items()
            if str(k).casefold() not in _HIDDEN_JUDGE_KEYS
        }
    if isinstance(value, list):
        return [_strip_hidden_recursive(item) for item in value]
    return value


def strip_rubric_hidden_checks(card: Mapping[str, Any]) -> dict[str, Any]:
    """Return a Judge-visible copy of the 6-item rubric card with hidden Gate 3 probe answers/outcomes removed."""
    copied = copy.deepcopy(dict(card))
    vuc = copied.get("verification_use_cases")
    if isinstance(vuc, dict):
        d_count = len(vuc.get("downstream_probes") or []) if isinstance(vuc.get("downstream_probes"), list) else 0
        p_count = len(vuc.get("protected_uses") or []) if isinstance(vuc.get("protected_uses"), list) else 0
        joint = vuc.get("joint_checks") if isinstance(vuc.get("joint_checks"), Mapping) else {}
        safe_joint: dict[str, Any] = {}
        for k in ("method", "basis", "require_joint_conservation", "note"):
            if k in joint:
                safe_joint[k] = joint[k]
        copied["verification_use_cases"] = {
            "class_checks": _strip_hidden_recursive(vuc.get("class_checks")),
            "downstream_probes_withheld": {
                "count": d_count,
                "note": "Downstream probe answers and pass outcomes are evaluated independently in Gate 3 and withheld from scientific review.",
            },
            "protected_uses_withheld": {
                "count": p_count,
                "note": "Protected healthy downstream use probes are evaluated independently in Gate 3 and withheld from scientific review.",
            },
            "joint_checks_summary": safe_joint,
            "pre_existing_known_issues_count": len(vuc.get("pre_existing_known_issues") or [])
            if isinstance(vuc.get("pre_existing_known_issues"), list)
            else 0,
        }
    return _strip_hidden_recursive(copied)


__all__ = [
    "ALLOWED_STOP_TRIGGERS",
    "DELIVERY_TYPES",
    "FORBIDDEN_DECLINE_OVERRIDE_KEYS",
    "FORBIDDEN_STATIC_WHITELIST_KEYS",
    "PROBE_INTENTS",
    "PROBE_KINDS",
    "RUBRIC_CARD_SCHEMA_ID",
    "RUBRIC_SCHEMA_PATH",
    "TASK_CLASSES",
    "load_rubric_card",
    "load_rubric_schema",
    "rubric_sha256",
    "strip_rubric_hidden_checks",
    "validate_rubric_card",
]

from __future__ import annotations

import csv
import gzip
import hashlib
from functools import lru_cache
import json
import os
import re
from pathlib import Path
from typing import Any


FLOW_GUARDRAILS_SCHEMA = "tiangong-lca-workbench.flow-guardrails.v1"
DEFAULT_GUARDRAILS_REL = ".control/flow-guardrails.json"
REPO_ROOT = Path(__file__).resolve().parent.parent

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
FLOW_KEY_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}@[0-9]{2}\.[0-9]{2}\.[0-9]{3}$",
    re.IGNORECASE,
)
FLOW_KEY_SEARCH_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}@[0-9]{2}\.[0-9]{2}\.[0-9]{3}",
    re.IGNORECASE,
)
BANNED_GENERIC_WASTE_UUIDS = frozenset(
    {
        "31fba8ef-0000-0000-0000-000000000000",
        "4e05fec1-0000-0000-0000-000000000000",
    }
)
BANNED_GENERIC_WASTE_PREFIXES = ("31fba8ef-", "4e05fec1-")


def extract_uuid(ref: str) -> str:
    """Return the first lowercase UUID found inside a string, or empty string."""
    match = UUID_RE.search(ref or "")
    return match.group(0).lower() if match else ""


def load_flow_guardrails(
    root: Path | None = None,
    guardrails_path: Path | None = None,
) -> dict[str, Any]:
    """Load Git-tracked flow/provider guardrails with optional explicit override."""
    resolved: Path | None = None
    if guardrails_path is not None:
        resolved = Path(guardrails_path)
        if not resolved.is_file():
            raise FileNotFoundError(f"Flow guardrails file not found: {resolved}")
    else:
        candidates: list[Path] = []
        if root is not None:
            candidates.append(Path(root) / DEFAULT_GUARDRAILS_REL)
        candidates.append(REPO_ROOT / "domain/guardrails/flow-guardrails.json")
        for candidate in candidates:
            if candidate.is_file():
                resolved = candidate
                break

    if resolved is None:
        return {
            "schema": FLOW_GUARDRAILS_SCHEMA,
            "source": "builtin",
            "banned_generic_waste_prefixes": BANNED_GENERIC_WASTE_PREFIXES,
            "banned_generic_waste_uuids": BANNED_GENERIC_WASTE_UUIDS,
            "held_m3_keys": set(),
            "held_m3_uuids": set(),
            "poisoned_flows": set(),
            "poisoned_entities": set(),
            "excluded_flow_keys": set(),
            "excluded_flow_uuids": set(),
        }

    doc = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("schema") != FLOW_GUARDRAILS_SCHEMA:
        raise ValueError(
            f"Invalid flow guardrails schema in {resolved}: expected {FLOW_GUARDRAILS_SCHEMA!r}"
        )

    prefixes = tuple(
        str(p).strip().lower()
        for p in (doc.get("banned_generic_waste_prefixes") or ())
        if str(p).strip()
    ) or BANNED_GENERIC_WASTE_PREFIXES
    uuids = frozenset(
        str(u).strip().lower()
        for u in (doc.get("banned_generic_waste_uuids") or ())
        if str(u).strip()
    ) or BANNED_GENERIC_WASTE_UUIDS

    held_m3_keys: set[str] = set()
    held_m3_uuids: set[str] = set()
    for entry in doc.get("forbidden_held_m3_flows") or ():
        if not isinstance(entry, dict):
            continue
        fk = str(entry.get("flow_key") or "").strip().lower()
        uid = str(entry.get("uuid") or "").strip().lower() or extract_uuid(fk)
        if fk:
            held_m3_keys.add(fk)
        if uid:
            held_m3_uuids.add(uid)

    poisoned_flows: set[str] = set()
    poisoned_entities: set[str] = set()
    for entry in doc.get("poisoned_providers") or ():
        if not isinstance(entry, dict):
            continue
        fk = str(entry.get("from_key") or "").strip().lower()
        ek = str(entry.get("entity_key") or "").strip().lower()
        if fk:
            poisoned_flows.add(fk)
        if ek:
            poisoned_entities.add(ek)

    excluded_flow_keys: set[str] = set()
    excluded_flow_uuids: set[str] = set()
    for entry in doc.get("excluded_flows") or ():
        if isinstance(entry, str):
            val = entry.strip().lower()
            if "@" in val:
                excluded_flow_keys.add(val)
            uid = extract_uuid(val)
            if uid:
                excluded_flow_uuids.add(uid)
        elif isinstance(entry, dict):
            fk = str(entry.get("flow_key") or entry.get("final_flow_key") or "").strip().lower()
            uid = str(entry.get("uuid") or "").strip().lower() or extract_uuid(fk)
            if fk:
                excluded_flow_keys.add(fk)
            if uid:
                excluded_flow_uuids.add(uid)

    return {
        "schema": FLOW_GUARDRAILS_SCHEMA,
        "source": str(resolved),
        "banned_generic_waste_prefixes": prefixes,
        "banned_generic_waste_uuids": uuids,
        "held_m3_keys": held_m3_keys,
        "held_m3_uuids": held_m3_uuids,
        "poisoned_flows": poisoned_flows,
        "poisoned_entities": poisoned_entities,
        "excluded_flow_keys": excluded_flow_keys,
        "excluded_flow_uuids": excluded_flow_uuids,
    }


@lru_cache(maxsize=4)
def _protected(path: Path, expected: str, modified_ns: int) -> frozenset[tuple[str, str]]:
    with gzip.open(path, "rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError("EF 3.1 index digest mismatch")
    with gzip.open(path, "rt", encoding="utf-8-sig") as stream:
        return frozenset((row["dataset_type"].casefold().removesuffix("s"), row["uuid"].lower())
                         for row in csv.DictReader(stream))


def protected_families(root: Path, index: Path | None = None) -> frozenset[tuple[str, str]]:
    policy_path = root / ".control/policy.json"
    if not policy_path.is_file():
        policy_path = REPO_ROOT / "domain/guardrails/policy.json"
    policy = json.loads(policy_path.read_bytes())
    rule = next(row for row in policy["reference_data_protection"]["active_packages"]
                if row["id"] == "EF-3.1-2-2026")
    configured = os.environ.get("LCI_BENCH_EF31_INDEX")
    path = index or (Path(configured) if configured else REPO_ROOT / "domain/guardrails/ef31-effective-protected-uuid-families.csv.gz")
    return _protected(path, rule["exclusion_families_sha256"], path.stat().st_mtime_ns)


def flow_redline(uuid: str, version: str, guardrails: dict) -> str | None:
    uuid = uuid.lower()
    key = f"{uuid}@{version}"
    if uuid in guardrails["banned_generic_waste_uuids"] or uuid.startswith(guardrails["banned_generic_waste_prefixes"]):
        return "banned-generic-waste-sink"
    for keys, uuids, code in (("held_m3_keys", "held_m3_uuids", "forbidden-held-m3-flow"),
                              ("excluded_flow_keys", "excluded_flow_uuids", "excluded-non-physical-flow")):
        if key in guardrails[keys] or uuid in guardrails[uuids]:
            return code
    if key in guardrails["poisoned_flows"]:
        return "poisoned-flow-key"
    return None


def candidate_redlines(kind: str, uuid: str, version: str, *, root: Path, path: str,
                       index: Path | None = None) -> list[dict]:
    guardrails = load_flow_guardrails(root)
    key = f"{uuid.lower()}@{version}"
    codes = []
    if (kind, uuid.lower()) in protected_families(root, index):
        codes.append("ef31-protected-mutation")
    if kind == "flow" and (code := flow_redline(uuid, version, guardrails)):
        codes.append(code)
    if kind == "process" and key in guardrails["poisoned_entities"]:
        codes.append("poisoned-entity-key")
    return [{"code": code, "path": path, "key": f"{kind}/{key}"} for code in codes]

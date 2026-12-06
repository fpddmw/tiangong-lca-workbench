#!/usr/bin/env python3
"""Incremental Flow Registry Overlay and DAG Dependency Resolver.

Maintains gitignored local backflow entries (`flow_registry_overlay.jsonl`) so
newly authored & verified `TO_CREATE_IN_DW:*` flows immediately resolve to real
`uuid@version` keys for downstream skeleton scaffolding, offline package closure
gates, and upstream DAG prerequisite checks on `demand.py claim` / `pull`.
"""
from __future__ import annotations

import csv
import fcntl
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from dataset_checks.content_hygiene import check_flow_methodology_and_bilingual

OVERLAY_SCHEMA = "tiangong-lca-workbench.flow-registry-overlay-entry.v1"
DEPENDENCY_SCHEMA = "tiangong-lca-workbench.demand-deps.v1"
FLOW_GUARDRAILS_SCHEMA = "tiangong-lca-workbench.flow-guardrails.v1"
DEFAULT_REF_DIR_REL = "workspace/references/flow-lock-v2"
DEFAULT_OVERLAY_REL = "workspace/references/flow-lock-v2/flow_registry_overlay.jsonl"
DEFAULT_GUARDRAILS_REL = ".control/flow-guardrails.json"
REPO_ROOT = Path(__file__).resolve().parent.parent
ALLOWED_OVERLAY_STATUSES = ("state0_saved", "submitted", "state100_published")
ALLOWED_REVIEW_STATUSES = ("provisional", "lead_verified")
CANONICAL_INITIAL_VERSION = "01.01.000"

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


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def extract_uuid(ref: str) -> str:
    """Return the first lowercase UUID found inside a string, or empty string."""
    match = UUID_RE.search(ref or "")
    return match.group(0).lower() if match else ""


def parse_forbidden_held_m3(
    catalog_path: Path | None, new_flows_path: Path | None = None
) -> tuple[set[str], set[str]]:
    """Collect legacy HELD_M3 flow keys and UUIDs mentioned in catalog notes."""
    keys: set[str] = set()
    uuids: set[str] = set()
    for path in (catalog_path, new_flows_path):
        if not path or not path.is_file():
            continue
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                notes = row.get("notes") or ""
                if "HELD_M3" not in notes:
                    continue
                for fk in FLOW_KEY_SEARCH_RE.findall(notes):
                    fk_norm = fk.strip().lower()
                    keys.add(fk_norm)
                    uid = extract_uuid(fk_norm)
                    if uid:
                        uuids.add(uid)
    return keys, uuids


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
        candidates.append(REPO_ROOT / DEFAULT_GUARDRAILS_REL)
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


def resolve_overlay_path(root: Path, override: Path | None = None) -> Path:
    """Resolve the overlay JSONL path from explicit override, env, or root default."""
    if override is not None:
        return Path(override)
    env_val = os.environ.get("TIANGONG_FLOW_OVERLAY_PATH", "").strip()
    if env_val:
        candidate = Path(env_val)
        return candidate if candidate.is_absolute() else (root / candidate)
    return root / DEFAULT_OVERLAY_REL


def load_overlay(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Load overlay entries from JSONL, returning `(by_cid, by_flow_key)`."""
    if not path.is_file():
        return {}, {}
    by_cid: dict[str, dict[str, Any]] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        entry = json.loads(line)
        cid = str(entry.get("canonical_flow_id") or "").strip()
        if cid:
            by_cid[cid] = entry
    by_flow_key: dict[str, dict[str, Any]] = {}
    for entry in by_cid.values():
        fk = str(entry.get("flow_key") or "").strip()
        if fk:
            by_flow_key[fk.lower()] = entry
            by_flow_key[fk] = entry
    return by_cid, by_flow_key


def _normalize_canonical_id(raw: str) -> str:
    cid = (raw or "").strip()
    if cid.startswith("TO_CREATE_IN_DW:"):
        cid = cid.split("TO_CREATE_IN_DW:", 1)[1].strip()
    return cid


def _load_locked_catalog_units(catalog_path: Path | None) -> dict[str, str]:
    units: dict[str, str] = {}
    if not catalog_path or not catalog_path.is_file():
        return units
    with catalog_path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            cid = (row.get("canonical_flow_id") or "").strip()
            unit = (row.get("locked_ref_unit") or "").strip()
            if cid and unit:
                units[cid] = unit
    return units


@contextmanager
def _locked_overlay_file(path: Path, *, write: bool) -> Iterator[dict[str, dict[str, Any]]]:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.parent / f".{path.name}.lock"
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        try:
            by_cid, _ = load_overlay(path)
            yield by_cid
            if write:
                lines = [
                    json.dumps(by_cid[cid], ensure_ascii=False)
                    for cid in sorted(by_cid.keys())
                ]
                payload = ("\n".join(lines) + "\n") if lines else ""
                fd, tmp_name = tempfile.mkstemp(
                    dir=str(path.parent),
                    prefix=f".{path.name}.",
                    suffix=".tmp",
                )
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                        tmp_file.write(payload)
                    os.replace(tmp_name, path)
                finally:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def register_overlay_flow(
    root: Path,
    *,
    canonical_flow_id: str,
    flow_key: str,
    ref_unit: str,
    origin_demand_id: str,
    status: str = "state0_saved",
    flow_type: str = "Product flow",
    base_name_zh: str = "",
    base_name_en: str = "",
    replaces_legacy_flow_key: str | None = None,
    readback_ref: str | None = None,
    registered_by: str = "",
    force: bool = False,
    overlay_path: Path | None = None,
    validate_readback: bool = True,
    review_status: str = "provisional",
    verified_by: str | None = None,
    override_reason: str | None = None,
) -> dict[str, Any]:
    """Validate and atomically register a verified Flow UUID into the overlay JSONL."""
    cid = _normalize_canonical_id(canonical_flow_id)
    if not cid:
        raise ValueError("canonical_flow_id must not be empty")

    fk_clean = (flow_key or "").strip()
    if not FLOW_KEY_RE.fullmatch(fk_clean):
        raise ValueError(
            f"flow_key must have format '<uuid>@<XX.YY.ZZZ>', got '{flow_key}'"
        )
    uuid_part, version_part = fk_clean.split("@", 1)
    if version_part.startswith("00."):
        raise ValueError(
            f"flow_key version '{version_part}' is forbidden (00.xx.xxx); "
            f"use canonical initial version '{CANONICAL_INITIAL_VERSION}' or a valid 01.xx.xxx+ version."
        )
    uuid_lower = uuid_part.lower()
    fk_norm = f"{uuid_lower}@{version_part}"

    unit_clean = (ref_unit or "").strip()
    if not unit_clean:
        raise ValueError("ref_unit must not be empty")

    status_clean = (status or "").strip()
    if status_clean not in ALLOWED_OVERLAY_STATUSES:
        raise ValueError(
            f"status must be one of {ALLOWED_OVERLAY_STATUSES}, got '{status}'"
        )

    review_clean = (review_status or "provisional").strip()
    if review_clean not in ALLOWED_REVIEW_STATUSES:
        raise ValueError(
            f"review_status must be one of {ALLOWED_REVIEW_STATUSES}, got '{review_status}'"
        )

    demand_clean = (origin_demand_id or "").strip()
    if not demand_clean:
        raise ValueError("origin_demand_id must not be empty")

    guardrails = load_flow_guardrails(root)
    if uuid_lower.startswith(guardrails["banned_generic_waste_prefixes"]):
        raise ValueError(
            f"Refusing to register prohibited generic waste sink UUID '{fk_norm}'"
        )

    ref_dir = root / DEFAULT_REF_DIR_REL
    catalog_path = ref_dir / "01_final_locked_flow_catalog_v2.csv"
    new_flows_path = ref_dir / "06_new_flows_to_create_in_dw.csv"
    held_keys, held_uuids = parse_forbidden_held_m3(catalog_path, new_flows_path)
    held_keys |= guardrails["held_m3_keys"]
    held_uuids |= guardrails["held_m3_uuids"]
    if fk_norm in held_keys or uuid_lower in held_uuids:
        raise ValueError(
            f"Refusing to register HELD_M3 prohibited legacy flow '{fk_norm}'"
        )

    locked_units = _load_locked_catalog_units(catalog_path)
    expected_unit = locked_units.get(cid)
    if expected_unit and unit_clean != expected_unit:
        raise ValueError(
            f"Locked unit mismatch for '{cid}': catalog requires '{expected_unit}', got '{unit_clean}'"
        )

    readback_clean = (readback_ref or "").strip()
    if validate_readback and readback_clean:
        rb_path = Path(readback_clean)
        if not rb_path.is_absolute():
            rb_path = root / rb_path
        if rb_path.is_file():
            raw_rb = json.loads(rb_path.read_text(encoding="utf-8"))
            if isinstance(raw_rb, dict) and isinstance(raw_rb.get("flowDataSet"), dict):
                rb_doc = raw_rb
            elif isinstance(raw_rb, dict) and isinstance((raw_rb.get("content") or {}).get("flowDataSet"), dict):
                rb_doc = raw_rb["content"]
            elif isinstance(raw_rb, dict) and isinstance(((raw_rb.get("data") or {}).get("content") or {}).get("flowDataSet"), dict):
                rb_doc = raw_rb["data"]["content"]
            else:
                raise ValueError(f"Readback file does not contain flowDataSet: {rb_path}")
            fds = rb_doc["flowDataSet"]
            rb_uuid = str(((fds.get("flowInformation") or {}).get("dataSetInformation") or {}).get("common:UUID") or "").strip().lower()
            rb_ver = str(((fds.get("administrativeInformation") or {}).get("publicationAndOwnership") or {}).get("common:dataSetVersion") or "").strip()
            if rb_uuid != uuid_lower or rb_ver != version_part:
                raise ValueError(
                    f"Readback identity {rb_uuid}@{rb_ver} does not match flow_key '{fk_norm}'"
                )
            hygiene_res = check_flow_methodology_and_bilingual(rb_doc, str(rb_path), mode="authoring")
            if hygiene_res["issues"]:
                summary = "; ".join(
                    f"{iss.get('code')}: {iss.get('detail')}" for iss in hygiene_res["issues"][:5]
                )
                raise ValueError(
                    f"Readback Flow failed methodology/bilingual gate ({len(hygiene_res['issues'])} issue(s)): {summary}"
                )

    target_path = resolve_overlay_path(root, overlay_path)
    now_iso = _utc_iso()
    reg_clean = (registered_by or "").strip()
    entry: dict[str, Any] = {
        "schema": OVERLAY_SCHEMA,
        "canonical_flow_id": cid,
        "flow_key": fk_norm,
        "uuid": uuid_lower,
        "version": version_part,
        "ref_unit": unit_clean,
        "flow_type": (flow_type or "Product flow").strip() or "Product flow",
        "status": status_clean,
        "review_status": review_clean,
        "origin_demand_id": demand_clean,
        "base_name_zh": (base_name_zh or "").strip(),
        "base_name_en": (base_name_en or "").strip(),
        "replaces_legacy_flow_key": (replaces_legacy_flow_key or "").strip() or None,
        "readback_ref": (readback_ref or "").strip() or None,
        "registered_by": reg_clean,
        "updated_at": now_iso,
    }
    if review_clean == "lead_verified":
        verifier = (verified_by or reg_clean or "").strip()
        if verifier:
            entry["verified_by"] = verifier
        entry["verified_at"] = now_iso

    with _locked_overlay_file(target_path, write=True) as by_cid:
        existing = by_cid.get(cid)
        if existing and existing.get("flow_key") != fk_norm:
            if not force:
                raise ValueError(
                    f"Overlay conflict for '{cid}': already bound to '{existing.get('flow_key')}' "
                    f"(by {existing.get('origin_demand_id')}); pass --force to replace with '{fk_norm}'."
                )
            entry["previous_flow_key"] = existing.get("flow_key")
        elif existing and not force:
            if existing.get("origin_demand_id") and existing.get("origin_demand_id") != demand_clean:
                raise ValueError(
                    f"Overlay conflict for '{cid}': already registered under origin_demand_id "
                    f"'{existing.get('origin_demand_id')}'; pass --force --override-reason to reassign."
                )
            if existing.get("ref_unit") and existing.get("ref_unit") != unit_clean:
                raise ValueError(
                    f"Overlay conflict for '{cid}': ref_unit {unit_clean!r} differs from registered {existing.get('ref_unit')!r}; "
                    "pass --force --override-reason to update."
                )
            if existing.get("flow_type") and existing.get("flow_type") != entry["flow_type"]:
                raise ValueError(
                    f"Overlay conflict for '{cid}': flow_type {entry['flow_type']!r} differs from registered {existing.get('flow_type')!r}; "
                    "pass --force --override-reason to update."
                )
            if existing.get("review_status") == "lead_verified" and review_clean != "lead_verified":
                entry["review_status"] = "lead_verified"
                for k in ("verified_by", "verified_at", "verification_note", "registered_by"):
                    if existing.get(k):
                        entry[k] = existing[k]
        if isinstance(override_reason, str) and override_reason.strip():
            entry["override_reason"] = override_reason.strip()
        by_cid[cid] = entry

    return entry


def verify_overlay_flow(
    root: Path,
    *,
    canonical_flow_id: str,
    verified_by: str,
    flow_key: str | None = None,
    note: str | None = None,
    overlay_path: Path | None = None,
) -> dict[str, Any]:
    """Promote an existing overlay flow entry to lead_verified with audit metadata."""
    cid = _normalize_canonical_id(canonical_flow_id)
    if not cid:
        raise ValueError("canonical_flow_id must not be empty")
    verifier = (verified_by or "").strip()
    if not verifier:
        raise ValueError("verified_by must not be empty")

    fk_expected = (flow_key or "").strip().lower() or None
    target_path = resolve_overlay_path(root, overlay_path)
    now_iso = _utc_iso()

    with _locked_overlay_file(target_path, write=True) as by_cid:
        existing = by_cid.get(cid)
        if not existing:
            raise ValueError(f"Canonical flow '{cid}' is not registered in {target_path}")
        if fk_expected and str(existing.get("flow_key") or "").strip().lower() != fk_expected:
            raise ValueError(
                f"Overlay '{cid}' is currently bound to '{existing.get('flow_key')}', not '{fk_expected}'; "
                "use register-flow --force --review-status lead_verified --override-reason ... to rebind and sign off."
            )
        updated = dict(existing)
        updated["review_status"] = "lead_verified"
        updated["verified_by"] = verifier
        updated["verified_at"] = now_iso
        updated["updated_at"] = now_iso
        if isinstance(note, str) and note.strip():
            updated["verification_note"] = note.strip()
        by_cid[cid] = updated

    return updated


def _load_demands_fallback(root: Path) -> list[dict[str, Any]]:
    board_path = root / "workspace" / "inbox" / "demands.json"
    if not board_path.is_file():
        return []
    try:
        raw = json.loads(board_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, dict):
        items = raw.get("demands") or raw.get("items") or []
        return [x for x in items if isinstance(x, dict)]
    return []


class DependencyGraphContext:
    """Cached DAG, skeleton, and overlay graph for fast single or batch checks."""

    def __init__(
        self,
        root: Path,
        *,
        all_demands: list[dict[str, Any]] | None = None,
        overlay_path: Path | None = None,
    ) -> None:
        self.root = root
        self.ref_dir = root / DEFAULT_REF_DIR_REL
        self.skels_path = self.ref_dir / "panoramic_process_skeletons.jsonl"
        self.remap_path = self.ref_dir / "locked_skeleton_flow_remapping.json"
        self.dag_path = self.ref_dir / "bottom_up_build_dag.json"
        self.resolved_overlay_path = resolve_overlay_path(root, overlay_path)

        self.has_graph = self.skels_path.is_file() and self.remap_path.is_file()
        self.v1_to_v2: dict[str, str] = {}
        self.v2_to_v1: dict[str, list[str]] = {}
        self.v2_keys: dict[str, Any] = {}
        self.skeletons_by_target: dict[str, dict[str, Any]] = {}
        self.skeletons_by_id: dict[str, dict[str, Any]] = {}
        self.skeletons_by_snapshot: dict[str, dict[str, Any]] = {}
        self.dag_by_skel_id: dict[str, dict[str, Any]] = {}
        self.overlay_by_cid: dict[str, dict[str, Any]] = {}
        self.cid_to_demand: dict[str, dict[str, Any]] = {}

        if not self.has_graph:
            return

        remap = json.loads(self.remap_path.read_text(encoding="utf-8"))
        self.v1_to_v2 = remap.get("v1_to_v2_canonical_id") or {}
        self.v2_keys = remap.get("v2_canonical_flow_keys") or {}
        for k1, k2 in self.v1_to_v2.items():
            self.v2_to_v1.setdefault(k2, []).append(k1)

        for raw_line in self.skels_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            sk = json.loads(line)
            sid = sk.get("skeleton_id")
            tfid = sk.get("target_flow_id")
            snap = sk.get("snapshot_process_key")
            if sid:
                self.skeletons_by_id[str(sid)] = sk
            if tfid and str(tfid) not in self.skeletons_by_target:
                self.skeletons_by_target[str(tfid)] = sk
            if snap:
                self.skeletons_by_snapshot[str(snap)] = sk

        if self.dag_path.is_file():
            dag_doc = json.loads(self.dag_path.read_text(encoding="utf-8"))
            for entries in (dag_doc.get("build_waves") or {}).values():
                if not isinstance(entries, list):
                    continue
                for entry in entries:
                    if isinstance(entry, dict) and entry.get("skeleton_id"):
                        self.dag_by_skel_id[str(entry["skeleton_id"])] = entry

        self.overlay_by_cid, _ = load_overlay(self.resolved_overlay_path)

        demands_list = all_demands if all_demands is not None else _load_demands_fallback(root)
        for d in demands_list:
            dcid = str(d.get("canonical_flow_id") or "").strip()
            if dcid and dcid not in self.cid_to_demand:
                self.cid_to_demand[dcid] = d

    def find_skeleton(self, item: dict[str, Any]) -> dict[str, Any] | None:
        """Locate the skeleton matching a demand item's canonical flow or snapshot key."""
        if not self.has_graph:
            return None
        cid = str(item.get("canonical_flow_id") or "").strip()
        tref = str(item.get("target_ref") or "").strip()
        if cid:
            for candidate_cid in [cid, *self.v2_to_v1.get(cid, [])]:
                sk = self.skeletons_by_target.get(candidate_cid)
                if sk is not None:
                    return sk
        if item.get("closure_status") == "SYSTEM_ASSEMBLY" and tref:
            return self.skeletons_by_snapshot.get(tref)
        return None

    def evaluate(self, item: dict[str, Any]) -> dict[str, Any]:
        """Compute blocking upstream flow deps, resolved overlay deps, and DAG advice."""
        demand_id = str(item.get("demand_id") or "").strip()
        cid = str(item.get("canonical_flow_id") or "").strip()
        out_scc = item.get("scc_id") or None

        if not self.has_graph:
            return {
                "schema": DEPENDENCY_SCHEMA,
                "demand_id": demand_id,
                "canonical_flow_id": cid or None,
                "skeleton_id": None,
                "scc_id": out_scc,
                "ready": True,
                "blocking_flow_deps": [],
                "resolved_overlay_deps": [],
                "advisory_process_deps": [],
                "reason": "no-reference-graph",
            }

        sk = self.find_skeleton(item)
        if sk is None:
            return {
                "schema": DEPENDENCY_SCHEMA,
                "demand_id": demand_id,
                "canonical_flow_id": cid or None,
                "skeleton_id": None,
                "scc_id": out_scc,
                "ready": True,
                "blocking_flow_deps": [],
                "resolved_overlay_deps": [],
                "advisory_process_deps": [],
                "reason": "no-matching-skeleton",
            }

        raw_out_cid = str(sk.get("target_flow_id") or "").strip()
        out_cid = cid or self.v1_to_v2.get(raw_out_cid, raw_out_cid)

        blocking_flow_deps: list[dict[str, Any]] = []
        resolved_overlay_deps: list[dict[str, Any]] = []
        seen_cids: set[str] = set()

        for bucket in ("inputs", "outputs"):
            for ex in sk.get(bucket) or []:
                if not isinstance(ex, dict) or ex.get("is_qref"):
                    continue
                raw_ref = str(ex.get("flow_ref") or "").strip()
                if not raw_ref:
                    continue
                mapped_cid = self.v1_to_v2.get(raw_ref, raw_ref)
                if mapped_cid == out_cid or mapped_cid in seen_cids:
                    continue
                seen_cids.add(mapped_cid)

                meta = self.v2_keys.get(mapped_cid) or {}
                fk = str(meta.get("final_flow_key") or "").strip()
                if not fk.startswith("TO_CREATE_IN_DW:"):
                    continue

                up_demand = self.cid_to_demand.get(mapped_cid) or {}
                up_scc = up_demand.get("scc_id") or None
                same_scc = bool(out_scc and up_scc and out_scc == up_scc)

                if mapped_cid in self.overlay_by_cid:
                    ov = self.overlay_by_cid[mapped_cid]
                    resolved_overlay_deps.append(
                        {
                            "canonical_flow_id": mapped_cid,
                            "flow_key": ov.get("flow_key"),
                            "ref_unit": ov.get("ref_unit"),
                            "status": ov.get("status"),
                            "source": "local_overlay",
                            "origin_demand_id": ov.get("origin_demand_id") or up_demand.get("demand_id"),
                            "same_scc": same_scc,
                        }
                    )
                else:
                    blocking_flow_deps.append(
                        {
                            "canonical_flow_id": mapped_cid,
                            "placeholder": fk,
                            "expected_unit": meta.get("locked_ref_unit") or ex.get("unit") or "",
                            "upstream_demand_id": up_demand.get("demand_id"),
                            "upstream_wave": up_demand.get("build_wave"),
                            "upstream_scc_id": up_scc,
                            "same_scc": same_scc,
                        }
                    )

        advisory_process_deps: list[dict[str, Any]] = []
        sid = sk.get("skeleton_id")
        dag_entry = self.dag_by_skel_id.get(str(sid)) if sid else None
        for prereq_sid in (dag_entry or {}).get("prerequisite_skeletons") or []:
            prereq_dag = self.dag_by_skel_id.get(str(prereq_sid)) or {}
            prereq_sk = self.skeletons_by_id.get(str(prereq_sid)) or {}
            raw_pcid = str(prereq_dag.get("target_flow_id") or prereq_sk.get("target_flow_id") or "").strip()
            pcid = self.v1_to_v2.get(raw_pcid, raw_pcid)
            p_demand = self.cid_to_demand.get(pcid) or {}
            p_meta = self.v2_keys.get(pcid) or {}
            p_fk = str(p_meta.get("final_flow_key") or "").strip()
            flow_resolution = None
            if pcid in self.overlay_by_cid:
                flow_resolution = {"source": "local_overlay", "status": self.overlay_by_cid[pcid].get("status")}
            elif p_fk and not p_fk.startswith("TO_CREATE_IN_DW:"):
                flow_resolution = {"source": "locked_catalog", "status": p_meta.get("closure_status")}
            elif raw_pcid.startswith("live:"):
                flow_resolution = {"source": "skeleton", "status": None}
            advisory_process_deps.append(
                {
                    "skeleton_id": prereq_sid,
                    "target_flow_id": pcid or raw_pcid or None,
                    "upstream_demand_id": p_demand.get("demand_id"),
                    "upstream_status": p_demand.get("status"),
                    "flow_uuid_resolved": flow_resolution is not None,
                    "flow_resolution": flow_resolution,
                }
            )

        return {
            "schema": DEPENDENCY_SCHEMA,
            "demand_id": demand_id,
            "canonical_flow_id": out_cid or None,
            "skeleton_id": sid,
            "scc_id": out_scc,
            "ready": len(blocking_flow_deps) == 0,
            "blocking_flow_deps": blocking_flow_deps,
            "resolved_overlay_deps": resolved_overlay_deps,
            "advisory_process_deps": advisory_process_deps,
        }


def evaluate_demand_dependencies(
    root: Path,
    item: dict[str, Any],
    *,
    all_demands: list[dict[str, Any]] | None = None,
    overlay_path: Path | None = None,
) -> dict[str, Any]:
    """Convenience one-shot dependency evaluation for a single demand card."""
    ctx = DependencyGraphContext(root, all_demands=all_demands, overlay_path=overlay_path)
    return ctx.evaluate(item)

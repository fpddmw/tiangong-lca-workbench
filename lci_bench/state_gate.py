"""Layer I deterministic cross-process state invariants (`state_gate`) on shadow union D_{t-1} ⊕ ΔD_t."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from lci_bench.checks.content_hygiene import (
    check_candidate_version,
    check_native_dataset_hygiene,
    check_process_balance_warnings,
)
from lci_bench.checks.projection import array, at, reference_status, unit_chain
from lci_bench.checks.references import KINDS, REFERENCE_TYPES, UUID, VERSION, nested_references, reference_body
from lci_bench.checks.flow_registry import candidate_redlines, flow_redline, load_flow_guardrails

from .receipts import load_dynamic_evidence_catalog
from .schemas import entity_key_str, parse_entity_key_str, permits_missing_external_reference, validate_submission_manifest
from .store import CorpusStore, TidasStore, extract_dataset_summary

UNIT_DIMENSION_FAMILIES: tuple[frozenset[str], ...] = (
    frozenset({"kg", "g", "mg", "ug", "µg", "t", "ton", "tons", "tonne", "tonnes", "mt", "lb", "oz"}),
    frozenset({"m3", "m^3", "l", "liter", "litre", "ml", "dm3", "cm3", "nm3", "sm3"}),
    frozenset({"mj", "gj", "kj", "j", "kwh", "mwh", "wh", "kcal", "btu"}),
    frozenset({"m2", "m^2", "cm2", "mm2", "km2", "ha"}),
    frozenset({"m2*a", "m2*yr", "m2*year", "m2a"}),
    frozenset({"m", "km", "cm", "mm", "um", "µm"}),
    frozenset({"item(s)", "items", "item", "unit", "units", "piece", "pieces", "pcs", "p", "ea"}),
    frozenset({"t*km", "tkm", "kg*km", "tonne*km"}),
    frozenset({"kbq", "bq", "mbq", "gbq"}),
)


def _handle_from_key(key: str) -> str:
    kind, ident, ver = parse_entity_key_str(key)
    return f"{kind}/{ident}/{ver}"


def _dimension_family(unit_str: str) -> int | None:
    norm = (unit_str or "").strip().lower()
    for idx, fam in enumerate(UNIT_DIMENSION_FAMILIES):
        if norm in fam:
            return idx
    return None


def _is_emission_elementary_flow(flow_payload: dict[str, Any]) -> bool:
    body = flow_payload.get("flowDataSet") or {}
    flow_type = str(at(body, "modellingAndValidation", "LCIMethod", "typeOfDataSet") or "").strip()
    if flow_type.casefold() != "elementary flow":
        return False
    cats = array(
        at(
            body,
            "flowInformation",
            "dataSetInformation",
            "classificationInformation",
            "elementaryFlowCategorization",
            "category",
        )
    )
    texts = []
    for c in cats:
        if isinstance(c, dict):
            texts.append(str(c.get("#text") or ""))
        elif isinstance(c, str):
            texts.append(c)
    blob = " ".join(texts).lower()
    return "emission" in blob


def _extract_decimal(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        d = Decimal(str(val).strip())
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def compute_changeset_projection(
    staged_records: dict[str, dict[str, Any]],
    shadow_bodies: dict[str, dict[str, Any]],
    shadow_inventory: set[str],
    base_keys: set[str],
) -> dict[str, Any]:
    """Build deterministic, author-uneditable physical projection for staged processes & changeset diff."""
    process_summaries: list[dict[str, Any]] = []
    for key, rec in sorted(staged_records.items()):
        if rec["kind"] != "process":
            continue
        pbody = rec["payload"].get("processDataSet") or {}
        qref_ids = {
            str(x)
            for x in array(at(pbody, "processInformation", "quantitativeReference", "referenceToReferenceFlow"))
            if x is not None
        }
        rows: list[dict[str, Any]] = []
        mass_in = Decimal(0)
        mass_out = Decimal(0)
        qref_amount = Decimal(0)
        for ex in array(at(pbody, "exchanges", "exchange")):
            if not isinstance(ex, dict):
                continue
            eid = str(ex.get("@dataSetInternalID") or "")
            direction = str(ex.get("exchangeDirection") or "").strip()
            amount = _extract_decimal(ex.get("meanAmount") if ex.get("meanAmount") is not None else ex.get("resultingAmount"))
            ref = ex.get("referenceToFlowDataSet") if isinstance(ex.get("referenceToFlowDataSet"), dict) else {}
            chain, chain_status = unit_chain(ref, shadow_bodies, shadow_inventory)
            ref_unit = str(at(chain, "unit", "name") or "")
            flow_type = str(at(chain, "flow", "flow_type") or "")
            is_qref = eid in qref_ids
            if is_qref and amount is not None and amount > 0:
                qref_amount += amount
            if amount is not None and ref_unit.lower() == "kg":
                if direction.lower() == "input":
                    mass_in += amount
                elif direction.lower() == "output":
                    mass_out += amount
            rows.append(
                {
                    "internal_id": eid,
                    "is_qref": is_qref,
                    "direction": direction,
                    "amount": str(amount) if amount is not None else None,
                    "unit": str(ex.get("unit") or ref_unit),
                    "ref_unit": ref_unit,
                    "flow_type": flow_type,
                    "flow_handle": chain.get("flow", {}).get("handle"),
                    "chain_status": chain_status,
                }
            )
        process_summaries.append(
            {
                "key": key,
                "name_en": rec["name_en"],
                "name_zh": rec["name_zh"],
                "location": rec["location"],
                "qref_total": str(qref_amount),
                "mass_kg_ledger": {
                    "input": str(mass_in),
                    "output": str(mass_out),
                    "residual_in_minus_out": str(mass_in - mass_out),
                },
                "exchanges": rows,
            }
        )

    added_keys = sorted(k for k in staged_records if k not in base_keys)
    return {
        "schema": "lci-bench.changeset-projection.v1",
        "added_or_updated_keys": sorted(staged_records.keys()),
        "net_new_keys": added_keys,
        "process_projections": process_summaries,
    }


def _iter_target_entity_keys(target: dict[str, Any]) -> list[str]:
    """Extract canonical entity keys from both legacy `artifacts` and v2 `entity_keys`."""
    keys: list[str] = []
    seen: set[str] = set()
    for art in target.get("artifacts") or []:
        if isinstance(art, dict) and art.get("kind") and art.get("uuid") and art.get("version"):
            akey = entity_key_str(str(art["kind"]), str(art["uuid"]), str(art["version"]))
            if akey not in seen:
                seen.add(akey)
                keys.append(akey)
    for ekey in target.get("entity_keys") or []:
        if not isinstance(ekey, str) or not ekey.strip():
            continue
        try:
            kind, ident, ver = parse_entity_key_str(ekey.strip())
            norm = entity_key_str(kind, ident, ver)
        except ValueError:
            continue
        if norm not in seen:
            seen.add(norm)
            keys.append(norm)
    return keys


def _corpus_has_page(corpus_store: CorpusStore, doc_id: str, page: int) -> bool:
    """Safely check if `(doc_id, page)` exists in `corpus_store` without crashing when SQLite/corpus is absent."""
    if page < 1:
        return False
    if corpus_store.index_path.is_file():
        try:
            conn = _open_sqlite_readonly(corpus_store.index_path)
            try:
                row = conn.execute(
                    "SELECT 1 FROM pages WHERE doc_id = ? AND page = ?",
                    (doc_id, int(page)),
                ).fetchone()
                return row is not None
            finally:
                conn.close()
        except (sqlite3.Error, OSError):
            pass
    if corpus_store.docs_dir.is_dir():
        md_path = corpus_store.docs_dir / f"{doc_id}.md"
        try:
            resolved = md_path.resolve()
            if (
                md_path.is_file()
                and not md_path.is_symlink()
                and resolved.is_relative_to(corpus_store.docs_dir.resolve())
            ):
                pages = CorpusStore.split_pages(resolved.read_text(encoding="utf-8", errors="replace"))
                return int(page) in pages
        except OSError:
            return False
    return False


def _find_dynamic_registry_root(candidates: tuple[Path | None, ...]) -> Path | None:
    seen: set[Path] = set()
    for cand in candidates:
        if cand is None:
            continue
        resolved = cand.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / "evidence" / "registry.json").is_file():
            return resolved
    return None


def _open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    if os.access(db_path, os.W_OK) and os.access(db_path.parent, os.W_OK):
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA query_only=ON")
    else:
        conn = sqlite3.connect(f"file:{db_path}?immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _load_base_closure_slice_from_sqlite(
    db_path: Path,
    staged_records: dict[str, dict[str, Any]],
    pinned_keys: tuple[str, ...] | list[str],
    manifest_doc: dict[str, Any] | None,
) -> tuple[dict[str, dict[str, Any]], set[str], set[str], set[str]]:
    """Load only the referenced closure slice from lci_store.sqlite for O(1) state-gate checks."""
    conn = _open_sqlite_readonly(db_path)
    try:
        conn.execute("BEGIN")
        base_keys: set[str] = set()
        flow_hygiene_keys: set[str] = set()
        qref_producers: set[str] = set()
        for row in conn.execute("SELECT key, kind, uuid, version, qref_flows FROM entities").fetchall():
            k = str(row["key"])
            base_keys.add(k)
            if row["kind"] == "flow":
                flow_hygiene_keys.add(f"{row['uuid']}@{row['version']}")
            elif row["kind"] == "process" and row["qref_flows"]:
                for qf in json.loads(row["qref_flows"]):
                    qref_producers.add(str(qf))

        native: dict[str, dict[str, Any]] = {}
        for path in TidasStore(db_path.parent).iter_dataset_paths():
            summary = extract_dataset_summary(json.loads(path.read_text(encoding="utf-8")))
            key = summary["key"]
            native[key] = summary
            base_keys.add(key)
            if summary["kind"] == "flow":
                flow_hygiene_keys.add(f"{summary['uuid']}@{summary['version']}")
            elif summary["kind"] == "process":
                qref_producers.update(summary["qref_flow_keys"])

        frontier: set[str] = set(pinned_keys)
        for rec in staged_records.values():
            frontier.add(rec["key"])
            for edge in rec["outgoing_refs"]:
                frontier.add(edge["target_key"])
        if isinstance(manifest_doc, dict):
            for tgt in manifest_doc.get("targets") or []:
                if isinstance(tgt, dict):
                    frontier.update(_iter_target_entity_keys(tgt))

        loaded: dict[str, dict[str, Any]] = {}
        visited: set[str] = set()
        while frontier:
            batch = sorted(k for k in frontier if k not in visited and k in base_keys)
            visited.update(frontier)
            frontier = set()
            if not batch:
                break
            for key in batch:
                if key in native:
                    loaded[key] = native[key]
                    frontier.update(edge["target_key"] for edge in native[key]["outgoing_refs"])
            for i in range(0, len(batch), 500):
                chunk = batch[i : i + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT key, payload_json FROM payloads WHERE key IN ({placeholders})",
                    chunk,
                ).fetchall()
                for r in rows:
                    if r["key"] in native:
                        continue
                    summary = extract_dataset_summary(json.loads(r["payload_json"]))
                    loaded[summary["key"]] = summary
                    for edge in summary["outgoing_refs"]:
                        if edge["target_key"] not in visited:
                            frontier.add(edge["target_key"])
        return loaded, base_keys, flow_hygiene_keys, qref_producers
    finally:
        conn.close()


def check_state_closure(
    db_dir: Path,
    staging_dir: Path,
    corpus_dir: Path,
    *,
    manifest_path: Path | None = None,
    require_manifest: bool = False,
    pinned_keys: tuple[str, ...] | list[str] = (),
    allow_in_place_keys: tuple[str, ...] | list[str] = (),
    candidate_payloads: dict[str, dict[str, Any]] | None = None,
    deleted_keys: tuple[str, ...] | list[str] = (),
    flow_only: bool = False,
) -> dict[str, Any]:
    """Verify deterministic state invariants on shadow union D_{t-1} ⊕ ΔD_t."""
    db_dir = Path(db_dir).resolve()
    corpus_store = CorpusStore(corpus_dir)

    issues: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    staged_records: dict[str, dict[str, Any]] = {}
    staging_dir = Path(staging_dir).resolve()
    if candidate_payloads is None:
        paths = sorted(p for p in staging_dir.rglob("*.json") if p.is_file())
        candidate_items = [(str(p.relative_to(staging_dir)), p) for p in paths]
    else:
        candidate_items = sorted(candidate_payloads.items())
    for rel_path, candidate in candidate_items:
        try:
            if isinstance(candidate, Path) and (candidate.is_symlink() or not candidate.resolve().is_relative_to(staging_dir)):
                raise ValueError("Candidate must be a regular file inside staging")
            raw = json.loads(candidate.read_text(encoding="utf-8")) if isinstance(candidate, Path) else candidate
            summary = extract_dataset_summary(raw)
        except (OSError, ValueError) as exc:
            issues.append({"code": "invalid-staged-dataset", "path": rel_path, "detail": str(exc)})
            continue
        key = summary["key"]
        if key in staged_records:
            issues.append({"code": "duplicate-staged-identity", "key": key, "path": rel_path})
            continue
        summary["rel_path"] = rel_path
        staged_records[key] = summary

    # Read manifest early so SQLite slice loader can include declared artifact keys
    manifest_doc: dict[str, Any] | None = None
    manifest_read_error: str | None = None
    if manifest_path is not None and Path(manifest_path).is_file():
        try:
            manifest_doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            manifest_read_error = str(exc)

    sqlite_db = db_dir / "lci_store.sqlite"
    if sqlite_db.is_file():
        base_records, base_keys, base_flow_hygiene_keys, qref_producers_in_shadow = _load_base_closure_slice_from_sqlite(
            sqlite_db, staged_records, pinned_keys, manifest_doc
        )
    else:
        base_store = TidasStore(db_dir)
        base_records = base_store.load_all()
        base_keys = set(base_records.keys())
        base_flow_hygiene_keys = {
            f"{rec['uuid']}@{rec['version']}" for rec in base_records.values() if rec["kind"] == "flow"
        }
        qref_producers_in_shadow = {
            qf for rec in base_records.values() if rec["kind"] == "process" for qf in rec["qref_flow_keys"]
        }

    base_keys.difference_update(deleted_keys)
    for key in deleted_keys:
        base_records.pop(key, None)

    root = db_dir.parent
    guardrails = load_flow_guardrails(root)
    revisions = {}
    staged_families = {key.rsplit("@", 1)[0] for key in staged_records}
    for key in base_keys:
        family, version = key.rsplit("@", 1)
        if family in staged_families:
            revisions.setdefault(family, []).append(version)
    # 1. Committed version immutability check
    allow_set = set(allow_in_place_keys)
    for key, rec in staged_records.items():
        if key in base_keys and key not in allow_set:
            issues.append(
                {
                    "code": "committed-version-overwrite-forbidden",
                    "key": key,
                    "path": rec["rel_path"],
                    "detail": "Existing committed (kind, uuid, version) is immutable; publish a new version.",
                }
            )

    # Build shadow union D_{t-1} ⊕ ΔD_t
    shadow_records = {**base_records, **staged_records}
    shadow_handles: dict[str, dict[str, Any]] = {
        _handle_from_key(k): rec["payload"] for k, rec in shadow_records.items()
    }
    shadow_inventory = {_handle_from_key(k) for k in (base_keys | set(staged_records.keys()))}
    staged_flow_keys = {k for k, rec in staged_records.items() if rec["kind"] == "flow"}
    local_flow_hygiene_keys = base_flow_hygiene_keys | {
        f"{rec['uuid']}@{rec['version']}" for rec in staged_records.values() if rec["kind"] == "flow"
    }

    # 2. Validate submission_manifest.json (if present or required)
    dynamic_catalog: dict[str, dict[str, Any]] = {}
    reg_root = _find_dynamic_registry_root(
        (
            Path(manifest_path).resolve().parent if manifest_path is not None else None,
            staging_dir.parent,
            db_dir.parent,
            Path(corpus_dir).resolve().parent,
        )
    )
    if reg_root is not None:
        try:
            dynamic_catalog = load_dynamic_evidence_catalog(reg_root, verify_digests=True)
        except (OSError, ValueError) as exc:
            issues.append({"code": "invalid-evidence-registry", "detail": str(exc)})

    cutoff_flows: set[str] = set()
    boundary_mode = ""
    internal_bridge_flows: set[str] = set()
    if manifest_read_error is not None:
        issues.append({"code": "invalid-submission-manifest", "detail": manifest_read_error})
    elif manifest_path is not None and Path(manifest_path).is_file():
        if isinstance(manifest_doc, dict):
            m_errs = validate_submission_manifest(manifest_doc)
            for err in m_errs:
                issues.append({"code": "invalid-submission-manifest", "detail": err})
            if str(manifest_doc.get("boundary_mode") or "").strip():
                boundary_mode = str(manifest_doc.get("boundary_mode") or "").strip().lower()
            for target in manifest_doc.get("targets", []) if isinstance(manifest_doc.get("targets"), list) else []:
                if not isinstance(target, dict):
                    continue
                if str(target.get("boundary_mode") or "").strip():
                    boundary_mode = str(target.get("boundary_mode") or "").strip().lower()
                for cf in target.get("cutoff_flows") or []:
                    cutoff_flows.add(str(cf).lower())
                for ib in target.get("internal_bridge_flows") or []:
                    internal_bridge_flows.add(str(ib).lower())
                for akey in _iter_target_entity_keys(target):
                    if akey not in staged_records and akey not in base_keys:
                        issues.append(
                            {
                                "code": "manifest-artifact-missing",
                                "target_id": target.get("target_id"),
                                "key": akey,
                            }
                        )
                for anc in target.get("evidence_anchors") or []:
                    if not isinstance(anc, dict) or not anc.get("doc_id"):
                        continue
                    did = str(anc["doc_id"])
                    anchor_pages: list[int] = []
                    raw_page = anc.get("page")
                    if isinstance(raw_page, int) and not isinstance(raw_page, bool):
                        anchor_pages.append(raw_page)
                    elif isinstance(anc.get("pages"), list):
                        anchor_pages.extend(
                            p for p in anc["pages"] if isinstance(p, int) and not isinstance(p, bool)
                        )
                    for pg in anchor_pages:
                        in_dynamic = (
                            pg >= 1
                            and did in dynamic_catalog
                            and dynamic_catalog[did].get("citation") == "page"
                        )
                        if not in_dynamic and not _corpus_has_page(corpus_store, did, pg):
                            issues.append(
                                {
                                    "code": "manifest-anchor-not-found-in-corpus",
                                    "target_id": target.get("target_id"),
                                    "doc_id": did,
                                    "page": pg,
                                }
                            )
    elif require_manifest:
        issues.append(
            {
                "code": "missing-submission-manifest",
                "detail": "submission_manifest.json is required for transactional commit.",
            }
        )

    # 3. Hygiene, reference closure, unit chains, and elementary direction invariants
    referenced_flow_keys_in_staged: set[str] = set()
    has_contacts_in_scope = any(k.startswith("contact/") for k in base_keys) or any(
        k.startswith("contact/") for k in staged_records
    )

    for key, rec in staged_records.items():
        if rec["kind"] == "process":
            for qf in rec["qref_flow_keys"]:
                qref_producers_in_shadow.add(qf)

    for key, rec in staged_records.items():
        rel = rec["rel_path"]
        payload = rec["payload"]
        issues.extend(candidate_redlines(rec["kind"], rec["uuid"], rec["version"], root=root, path=rel))
        if key not in allow_set:
            issues.extend(check_candidate_version(rec["version"], rel,
                          predecessor_versions=revisions.get(key.rsplit("@", 1)[0], ())))

        hygiene_issues = check_native_dataset_hygiene(
            payload, rel, local_flow_keys=local_flow_hygiene_keys
        )
        for h in hygiene_issues:
            issues.append(h)

        balance_warnings = check_process_balance_warnings(payload, rel)
        warnings.extend(balance_warnings)

        # All outgoing nested references must resolve in shadow union
        # (d_full_20261130_readonly omits contact/ datasets for PII anonymization; skip contact/ refs when scope has no contacts)
        for edge in rec["outgoing_refs"]:
            tkey = edge["target_key"]
            if permits_missing_external_reference(tkey, has_contacts=has_contacts_in_scope):
                continue
            if tkey not in base_keys and tkey not in staged_records:
                issues.append(
                    {
                        "code": "unresolved-reference",
                        "key": key,
                        "path": rel,
                        "pointer": edge["pointer"],
                        "target_key": tkey,
                    }
                )

        if rec["kind"] == "process":
            unchanged_base = key in allow_set and payload == base_records.get(key, {}).get("payload")
            pbody = payload["processDataSet"]
            exchanges = array(at(pbody, "exchanges", "exchange"))
            for ex in exchanges:
                if not isinstance(ex, dict):
                    continue
                eid = str(ex.get("@dataSetInternalID") or "")
                direction = str(ex.get("exchangeDirection") or "").strip()
                ref = ex.get("referenceToFlowDataSet")
                if not isinstance(ref, dict):
                    issues.append({"code": "missing-exchange-flow-ref", "key": key, "exchange_id": eid})
                    continue
                status = reference_status(ref, shadow_inventory)
                if status["status"] != "bound_local_body":
                    issues.append(
                        {
                            "code": "unresolved-exchange-flow",
                            "key": key,
                            "exchange_id": eid,
                            "detail": status,
                        }
                    )
                    continue
                handle = status["handle"]
                f_kind, f_uuid, f_ver = handle.split("/", 2)
                referenced_flow_keys_in_staged.add(entity_key_str(f_kind, f_uuid, f_ver))
                flow_payload = shadow_handles[handle]
                if code := flow_redline(f_uuid, f_ver, guardrails):
                    finding = {"code": code, "path": rel, "exchange_id": eid, "flow_key": f"{f_uuid}@{f_ver}"}
                    if unchanged_base:
                        warnings.append({**finding, "preexisting_guardrail_violation": True})
                    else:
                        issues.append(finding)

                # Forbidden: emission Elementary flow used as Input
                if direction.casefold() == "input" and _is_emission_elementary_flow(flow_payload):
                    issues.append(
                        {
                            "code": "elementary-emission-as-input",
                            "key": key,
                            "path": rel,
                            "exchange_id": eid,
                            "flow_key": entity_key_str(f_kind, f_uuid, f_ver),
                        }
                    )

                chain, chain_status = unit_chain(ref, shadow_handles, shadow_inventory)
                if chain_status != "resolved":
                    issues.append(
                        {
                            "code": "broken-flow-unit-chain",
                            "key": key,
                            "path": rel,
                            "exchange_id": eid,
                            "detail": chain_status,
                        }
                    )
                else:
                    declared_unit = str(ex.get("unit") or "").strip()
                    if declared_unit:
                        factors = at(chain, "unit_group", "factors_to_reference") or {}
                        ref_unit = str(at(chain, "unit", "name") or "")
                        fam_dec = _dimension_family(declared_unit)
                        fam_ref = _dimension_family(ref_unit)
                        if declared_unit not in factors and (
                            fam_dec is None or fam_ref is None or fam_dec != fam_ref
                        ):
                            issues.append(
                                {
                                    "code": "exchange-unit-dimension-mismatch",
                                    "key": key,
                                    "path": rel,
                                    "exchange_id": eid,
                                    "declared_unit": declared_unit,
                                    "reference_unit": ref_unit,
                                }
                            )

        elif rec["kind"] == "lifecyclemodel":
            lm_body = payload["lifeCycleModelDataSet"]
            for pref in array(
                at(lm_body, "lifeCycleModelInformation", "dataSetInformation", "referenceToResultingProcess")
            ):
                if isinstance(pref, dict) and reference_status(pref, shadow_inventory)["status"] != "bound_local_body":
                    issues.append({"code": "unresolved-resulting-process", "key": key, "path": rel})

    # 4. Companion-flow technosphere closure for newly created product/waste flows
    for fk in sorted(staged_flow_keys if not flow_only else ()):
        if fk in base_keys:
            continue
        fpayload = shadow_handles[_handle_from_key(fk)]
        ftype = str(at(fpayload, "flowDataSet", "modellingAndValidation", "LCIMethod", "typeOfDataSet") or "").strip()
        if ftype.casefold() == "elementary flow":
            continue
        if fk in qref_producers_in_shadow or fk.lower() in cutoff_flows:
            continue
        must_close = (
            fk not in referenced_flow_keys_in_staged
            or fk.lower() in internal_bridge_flows
            or boundary_mode == "closed_internal_chain"
        )
        if must_close:
            issues.append(
                {
                    "code": "unclosed-new-technosphere-flow",
                    "flow_key": fk,
                    "detail": (
                        "Orphan or declared internal-bridge product/waste Flow has neither a QRef supplier/treatment "
                        "Process nor a cutoff declaration."
                    ),
                }
            )
        else:
            warnings.append(
                {
                    "code": "open-boundary-new-technosphere-flow",
                    "flow_key": fk,
                    "detail": (
                        "Newly created product/waste Flow is referenced by a staged Process without a local QRef "
                        "supplier or cutoff manifest entry; accepted as open unit-process boundary."
                    ),
                }
            )

    # 5. Pinned asset retention & non-regression check
    for pkey in pinned_keys:
        if pkey not in shadow_records:
            issues.append({"code": "pinned-asset-missing", "key": pkey})
            continue
        prec = shadow_records[pkey]
        for edge in prec["outgoing_refs"]:
            tkey = edge["target_key"]
            if permits_missing_external_reference(tkey, has_contacts=has_contacts_in_scope):
                continue
            if tkey not in base_keys and tkey not in staged_records:
                issues.append(
                    {
                        "code": "pinned-asset-broken-reference",
                        "key": pkey,
                        "target_key": tkey,
                    }
                )

    projection = compute_changeset_projection(
        staged_records, shadow_handles, shadow_inventory, base_keys
    )
    return {
        "schema": "lci-bench.state-closure-report.v1",
        "ok": not issues,
        "staged_count": len(staged_records),
        "issues": issues,
        "warnings": warnings,
        "projection": projection,
    }


__all__ = [
    "UNIT_DIMENSION_FAMILIES",
    "check_state_closure",
    "compute_changeset_projection",
]


def check_workspace_closure(root: Path, *, staging_dir: Path | None = None, **options) -> dict:
    root = Path(root).resolve()
    staging = (staging_dir or root / "staging").resolve()
    options.setdefault("manifest_path", staging.parent / "submission_manifest.json")
    return check_state_closure(root / "db", staging, root / "corpus", **options)

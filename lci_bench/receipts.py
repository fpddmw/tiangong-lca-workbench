"""Normalize historical declarations without treating self-reports as DB writes."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
import json
from pathlib import Path
import re
from typing import Any

from .evidence_seal import SEALED_MANIFEST_NAME, is_safe_doc_id, verify_sealed_evidence_bundle
from .store import CorpusStore
from .use_checks import many, ports
from .work_orders import checked_path, document_sha256

_KEY = re.compile(r"^(?:process|flow|source|contact|lifecyclemodel)/[0-9a-f-]{36}@\d\d\.\d\d\.\d\d\d$", re.I)
_DOC = re.compile(r"\b(?:DOC|EV)-[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", re.I)
_PAGE = re.compile(r"(?:#p?|[\s:\[]+(?:page|p\.?)\s*)(\d+)\b", re.I)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TECHNICAL_HTTP_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


def artifact_keys(row: dict) -> list[str]:
    keys = []

    def unpack(item):
        if isinstance(item, list):
            for v in item:
                unpack(v)
        elif isinstance(item, dict):
            if item.get("kind") and item.get("uuid") and item.get("version"):
                unpack("{kind}/{uuid}@{version}".format(**item))
            elif "key" in item or "entity_key" in item:
                unpack(item.get("key") or item.get("entity_key"))
            else:
                for v in item.values():
                    unpack(v)
        elif isinstance(item, str) and _KEY.fullmatch(item):
            keys.append(item.lower())

    for field in (
        "artifacts",
        "result_key",
        "dataset_key",
        "process_key",
        "entity_keys",
        "committed_keys",
        "reused_key",
        "retained_key",
        "reference_process",
        "submitted_datasets",
        "outcome_dataset_key",
        "supporting_dataset_keys",
    ):
        for item in many(row.get(field)):
            unpack(item)
    delivered = row.get("delivered_assets")
    if isinstance(delivered, dict):
        for name, items in delivered.items():
            if name.endswith("_authored"):
                unpack(items)
    return sorted(set(keys))


def evidence_pages(row: dict) -> list[tuple[str, int]]:
    found = {}
    explicit = row.get("evidence_pages")
    if isinstance(explicit, dict):
        for doc, spec in explicit.items():
            if not is_safe_doc_id(doc):
                continue
            # Restrict parsing to the page list, never to numbers in labels or formulae.
            for one in many(spec):
                match = re.match(r"^\s*(?:pp?\.?\s*)?([0-9,\s–-]+)", str(one), re.I)
                if not match:
                    continue
                for token in match[1].split(","):
                    nums = re.fullmatch(r"\s*(\d{1,7})(?:\s*[-–]\s*(\d{1,7}))?\s*", token)
                    if nums:
                        left, right = int(nums[1]), int(nums[2] or nums[1])
                        if left <= right <= left + 500:
                            for page in range(left, right + 1):
                                found[doc, page] = None
    for field in ("evidence_anchors", "evidence_examined", "evidence", "anchors"):
        for item in many(row.get(field)):
            if isinstance(item, dict):
                doc = str(item.get("doc_id") or item.get("document_id") or "")
                if is_safe_doc_id(doc):
                    for p in many(item.get("pages", item.get("page"))):
                        if not isinstance(p, bool) and str(p).isdigit() and len(str(p)) <= 7:
                            found[doc, int(p)] = None
            elif isinstance(item, str):
                docs = list(_DOC.finditer(item))
                for i, match in enumerate(docs):
                    end = docs[i + 1].start() if i + 1 < len(docs) else len(item)
                    for pg in _PAGE.findall(item[match.end() : end]):
                        if len(pg) <= 7:
                            found[match[0], int(pg)] = None
    return list(found)


def excerpt(corpus: Path | None, did: str, page: int, limit: int = 420, *, catalog: dict | None = None) -> dict:
    # No substitution of the first visible page when a citation cannot be resolved.
    record = {"doc_id": did, "page": page, "excerpt": "", "available": False}
    if not is_safe_doc_id(did) or page < 1:
        return record
    p: Path | None = None
    if corpus is not None:
        cand = corpus / "docs" / (did + ".md")
        if cand.is_file() and cand.resolve().is_relative_to(corpus.resolve()):
            p = cand
    if p is None and isinstance(catalog, Mapping) and did in catalog:
        meta = catalog[did]
        root_hint = Path(meta["file_root"]) if meta.get("file_root") else corpus
        rel_path = meta.get("original")
        if root_hint is not None and isinstance(rel_path, str):
            try:
                cand = checked_path(root_hint, rel_path)
                if cand.suffix.lower() in {".md", ".markdown", ".txt"}:
                    p = cand
            except ValueError:
                p = None
    if p is None:
        return record
    pages = CorpusStore.split_pages(p.read_text(encoding="utf-8", errors="replace"))
    s = " ".join(pages.get(page, "").split())
    if not s or "(No extractable text" in s:
        return record
    return {
        **record,
        "excerpt": s[: limit - 3].rstrip() + "..." if len(s) > limit else s,
        "available": True,
        "document_sha256": document_sha256(p),
    }


def verify_evidence_files(corpus: Path | None, catalog: list[dict], *, materials: dict | None = None) -> dict:
    """Check a host-selected set of originals and page renditions. Never select a file from model text."""
    if corpus is None or not isinstance(catalog, list) or not catalog:
        raise ValueError("No evidence inventory")
    result = {}
    for record in catalog:
        key = record["id"]
        if not _DOC.fullmatch(key) or key in result or record["citation"] not in {"page", "locator"}:
            raise ValueError("Unknown or duplicate document mapping")
        original = checked_path(corpus, record["original"])
        if not original.stat().st_size or document_sha256(original) != record["sha256"]:
            raise ValueError("Changed original document")
        if materials is not None and materials.get(key) != record["sha256"]:
            raise ValueError("Document does not match work order")
        if record["citation"] == "page":
            text = checked_path(corpus, "docs/" + key + ".md")
            if not text.stat().st_size or document_sha256(text) != record.get("text_sha256"):
                raise ValueError("Changed or missing page rendition")
        result[key] = record
    return result


def load_dynamic_evidence_catalog(
    workspace_or_bundle: Path,
    *,
    original_catalog: dict[str, dict] | list[dict] | None = None,
    verify_digests: bool = True,
) -> dict[str, dict[str, Any]]:
    """Load `evidence/registry.json` or `sealed_evidence_manifest.json` into the standard evidence catalog format."""
    target = Path(workspace_or_bundle).resolve()
    result: dict[str, dict[str, Any]] = {}

    # Seed with any original commission catalog first so dynamic registrations cannot spoof originals.
    if original_catalog is not None:
        items = original_catalog.values() if isinstance(original_catalog, Mapping) else original_catalog
        for rec in items:
            if not isinstance(rec, Mapping):
                raise ValueError("Invalid original_catalog entry")
            key = str(rec.get("id") or rec.get("doc_id") or "").strip()
            if not is_safe_doc_id(key) or key in result:
                raise ValueError(f"Invalid or duplicate original catalog doc_id: {key!r}")
            result[key] = {**dict(rec), "id": key, "doc_id": key}

    # Case 1: Sealed evidence bundle directory or direct sealed_evidence_manifest.json.
    bundle_manifest: Path | None = None
    bundle_dir: Path | None = None
    if target.is_file() and target.name == SEALED_MANIFEST_NAME:
        bundle_manifest = target
        bundle_dir = target.parent
    elif target.is_dir() and (target / SEALED_MANIFEST_NAME).is_file():
        bundle_manifest = target / SEALED_MANIFEST_NAME
        bundle_dir = target

    if bundle_manifest is not None and bundle_dir is not None:
        if verify_digests:
            verify_sealed_evidence_bundle(bundle_dir, raise_on_error=True)
        manifest = json.loads(bundle_manifest.read_text(encoding="utf-8"))
        for rec in manifest.get("sealed_files") or []:
            doc_id = str(rec["doc_id"])
            if not is_safe_doc_id(doc_id):
                raise ValueError(f"Unsafe doc_id in sealed evidence manifest: {doc_id!r}")
            sha = str(rec["sha256"])
            if doc_id in result and result[doc_id].get("sha256") != sha:
                raise ValueError(f"Sealed evidence {doc_id!r} conflicts with original material digest")
            result[doc_id] = {
                "id": doc_id,
                "doc_id": doc_id,
                "citation": rec["citation"],
                "original": rec["sealed_relpath"],
                "workspace_relpath": rec.get("workspace_relpath") or rec["sealed_relpath"],
                "sha256": sha,
                "bytes": int(rec["bytes"]),
                "title": rec.get("title") or "",
                "url": rec.get("url"),
                "final_url": rec.get("final_url"),
                "content_type": rec.get("content_type"),
                "source_kind": rec.get("source_kind") or "sealed_evidence",
                "file_root": str(bundle_dir),
            }
        return result

    # Case 2: Workspace directory or direct evidence/registry.json.
    reg_path: Path | None = None
    ws_root: Path | None = None
    if target.is_file() and target.name == "registry.json":
        reg_path = target
        ws_root = target.parent.parent if target.parent.name == "evidence" else target.parent
    elif target.is_dir() and (target / "evidence" / "registry.json").is_file():
        reg_path = target / "evidence" / "registry.json"
        ws_root = target

    if reg_path is None or ws_root is None:
        return result

    raw = json.loads(reg_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        entries = raw
    elif isinstance(raw, dict):
        entries = raw.get("entries") if isinstance(raw.get("entries"), list) else raw.get("documents", [])
    else:
        raise ValueError("Invalid evidence/registry.json: expected JSON object or array")
    if not isinstance(entries, list):
        raise ValueError("Invalid evidence/registry.json: entries must be a list")

    seen_dynamic: set[str] = set()
    for rec in entries:
        if not isinstance(rec, dict):
            raise ValueError("Invalid entry in evidence/registry.json")
        doc_id = str(rec.get("doc_id") or rec.get("id") or "").strip()
        rel_file = str(rec.get("file") or rec.get("original") or "").strip()
        sha = str(rec.get("sha256") or "").strip().lower()
        citation = str(rec.get("citation") or "page").strip()
        if not is_safe_doc_id(doc_id) or doc_id in seen_dynamic:
            raise ValueError(f"Invalid or duplicate registered doc_id: {doc_id!r}")
        if citation not in {"page", "locator"}:
            raise ValueError(f"Invalid citation mode for {doc_id!r}: {citation!r}")
        if not _SHA256_RE.fullmatch(sha):
            raise ValueError(f"Invalid sha256 for {doc_id!r}: {sha!r}")
        seen_dynamic.add(doc_id)

        if verify_digests:
            resolved = checked_path(ws_root, rel_file)
            if not resolved.stat().st_size or document_sha256(resolved) != sha:
                raise ValueError(f"Changed, empty, or missing registered evidence file: {doc_id!r} ({rel_file})")
            nbytes = resolved.stat().st_size
        else:
            nbytes = int(rec.get("bytes") or 0)

        if doc_id in result and result[doc_id].get("sha256") != sha:
            raise ValueError(f"Registered evidence {doc_id!r} conflicts with original material digest")
        result[doc_id] = {
            "id": doc_id,
            "doc_id": doc_id,
            "citation": citation,
            "original": rel_file,
            "workspace_relpath": rel_file,
            "sha256": sha,
            "bytes": nbytes,
            "title": str(rec.get("title") or ""),
            "url": rec.get("url"),
            "final_url": rec.get("final_url"),
            "content_type": rec.get("content_type"),
            "source_kind": "registered_evidence",
            "file_root": str(ws_root),
        }
    return result


def check_citations(
    entry: dict,
    catalog: dict,
    pages: list | None = None,
    *,
    evidence_root: Path | None = None,
    verify_sha256: bool = False,
) -> tuple[list, list]:
    """Validate addressability against static or dynamically registered/sealed evidence catalogs."""
    locators = []
    problems = []
    anchors = entry.get("evidence_anchors") or []
    effective_pages = evidence_pages(entry) if pages is None else pages
    verified_cache: dict[str, bool] = {}

    for doc, page in effective_pages:
        if catalog.get(doc, {}).get("citation") != "page":
            problems.append("unlisted_page_reference")

    for anchor in many(anchors):
        if not isinstance(anchor, dict) or not isinstance(anchor.get("doc_id"), str) or not is_safe_doc_id(anchor["doc_id"]):
            problems.append("malformed_reference")
            continue
        key = anchor["doc_id"]
        record = catalog.get(key)
        if not record:
            problems.append("unlisted_document")
            continue

        # Optional anchor-declared SHA-256 must match catalog digest.
        declared_sha = anchor.get("sha256") or anchor.get("source_sha256")
        if declared_sha is not None and str(declared_sha).strip().lower() != str(record.get("sha256") or "").lower():
            problems.append("sha256_mismatch")
            continue

        # Optional live on-disk SHA-256 verification against sealed/workspace file.
        if verify_sha256:
            if key not in verified_cache:
                root_dir = evidence_root or (Path(record["file_root"]) if record.get("file_root") else None)
                rel = record.get("original")
                ok_digest = False
                if root_dir is not None and isinstance(rel, str):
                    try:
                        fp = checked_path(root_dir, rel)
                        ok_digest = bool(fp.stat().st_size and document_sha256(fp) == record.get("sha256"))
                    except (OSError, ValueError):
                        ok_digest = False
                verified_cache[key] = ok_digest
            if not verified_cache[key]:
                problems.append("tampered_or_missing_file")
                continue

        if record["citation"] == "page":
            raw = many(anchor.get("pages", anchor.get("page")))
            if not raw or not all(
                not isinstance(n, bool) and str(n).isdigit() and len(str(n)) <= 7 and int(n) > 0 and (key, int(n)) in effective_pages
                for n in raw
            ):
                problems.append("invalid_page")
            continue
        locator = anchor.get("locator")
        if not isinstance(locator, str) or not locator.strip() or "page" in anchor or "pages" in anchor:
            problems.append("missing_or_conflicting_locator")
            continue
        locators.append({"doc_id": key, "locator": locator.strip(), "sha256": record["sha256"]})
    return locators, problems


def changes(delta: dict) -> tuple[set[str], set[str]]:
    adds = delta.get("created_keys") or delta.get("created") or delta.get("new_keys") or []
    edits = delta.get("modified_keys") or delta.get("modified") or []
    deletes = delta.get("deleted_keys") or delta.get("deleted") or []
    return set(adds) | set(edits), set(deletes)


def receipt_rows(manifest: dict, delta: dict, stage_id: str, *, failed=False) -> list[dict]:
    """Give every unassigned change its own audit scope, not automatic target credit."""
    committed, deleted = changes(delta)
    rows, assigned = [], set()
    primary = next((k for k in ("targets", "entries", "audit_results") if manifest.get(k)), "targets")
    sections = [(s, many(manifest.get(s))) for s in (primary, "constructed", "abstentions")]
    if not manifest.get(primary) and manifest.get("target_id") and artifact_keys(manifest):
        sections.insert(0, ("declared_stage_target", [manifest]))
    for section, entries in sections:
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            tid = str(entry.get("target_id") or entry.get("id") or f"unknown-{section}-{i}")
            keys = artifact_keys(entry)
            intent = str(entry.get("action") or entry.get("status") or "").casefold()
            decline = (
                section == "abstentions"
                or intent.startswith("abstain")
                or intent in ("decline", "declined", "refused", "deferred", "blocked", "diagnosis_only")
            )
            if section == "abstentions":
                # Supplemental reasons on an already declared refusal are a single decision.
                previous = [r for r in rows if r["target_id"] == tid and r["mode"] == "declined"]
                if len(previous) == 1 and "supplement" not in previous[0]["entry"]:
                    r = previous[0]
                    r["entry"] = {**r["entry"], "supplement": entry}
                    r["evidence"] = sorted(set(r["evidence"] + evidence_pages(entry)))
                    r["declared"] = sorted(set(r["declared"] + keys))
                    continue
            attached = sorted(committed.intersection(keys)) if not decline else []
            assigned.update(attached)
            mode = "declined" if decline else ("changed" if attached else "declared_only")
            if not decline and intent in {
                "reuse",
                "reuse_existing",
                "reused",
                "retained",
                "preserved",
                "unchanged",
                "keep",
                "untouched_valid",
            }:
                mode = "reuse" if not attached else "changed"
            if failed:
                mode = "execution_failed"
            rows.append(
                {
                    "target_id": tid,
                    "mode": mode,
                    "declared": keys,
                    "changed": attached,
                    "deleted": [],
                    "evidence": evidence_pages(entry),
                    "entry": entry,
                }
            )
    orphan = committed - assigned
    if orphan or deleted or not rows:
        mode = (
            "execution_failed"
            if failed
            else "unassigned"
            if orphan
            else "deleted"
            if deleted
            else "no_statement"
        )
        rows.append(
            {
                "target_id": stage_id + "__unassigned",
                "mode": mode,
                "declared": [],
                "changed": sorted(orphan),
                "deleted": sorted(deleted),
                "evidence": [],
                "entry": {},
            }
        )
    counts = Counter(r["target_id"] for r in rows)
    for row in rows:
        row["ambiguous_id"] = counts[row["target_id"]] > 1
    return rows


def validate_exchange_anchors(
    root: Path,
    records: dict[str, dict],
    anchors: Iterable[dict],
    *,
    catalog: dict | None = None,
    dynamic_catalog: dict | None = None,
) -> list[dict]:
    """Match the process, exchange, Source/version and the local or sealed document digest.

    Accepts dynamically registered or sealed evidence files verified by SHA-256 alongside any
    original commission files, while failing closed on unregistered, missing, or tampered files.
    """
    effective_catalog: dict[str, dict] | None = None
    if catalog is not None or dynamic_catalog is not None:
        effective_catalog = {}
        if catalog is not None:
            effective_catalog.update(catalog)
        if dynamic_catalog is not None:
            for k, v in dynamic_catalog.items():
                if k in effective_catalog and effective_catalog[k].get("sha256") != v.get("sha256"):
                    raise ValueError(f"Dynamic evidence catalog conflicts with original catalog for {k!r}")
                effective_catalog[k] = v

    expected, covered, issues, hashes = set(), set(), [], {}
    for key, doc in records.items():
        if not key.startswith("process/"):
            continue
        for x in ports(doc):
            if not x["sources"] or not all(x["sources"]):
                issues.append({"code": "missing_source", "key": key, "exchange_id": x["id"]})
            for source in x["sources"]:
                if source:
                    expected.add((key, x["id"], source))
    for a in anchors:
        key = a.get("process_key")
        if not key:
            matches = [k for k in records if k.startswith("process/" + str(a.get("process_uuid")) + "@")]
            if len(matches) == 1:
                key = matches[0]
        identity = (
            key,
            str(a.get("exchange_id", "")),
            f"source/{a.get('source_uuid')}@{a.get('source_version')}",
        )
        if identity not in expected:
            issues.append({"code": "unresolved_anchor", "key": key, "exchange_id": identity[1]})
            continue
        try:
            relpath = a.get("source_relpath", "")
            resolved_path: Path | None = None
            try:
                resolved_path = checked_path(root, relpath)
            except ValueError:
                # If validating against a sealed bundle root, allow resolving workspace_relpath -> sealed_relpath.
                if effective_catalog is not None:
                    for entry in effective_catalog.values():
                        if entry.get("workspace_relpath") == relpath and isinstance(entry.get("original"), str):
                            resolved_path = checked_path(root, entry["original"])
                            break
                if resolved_path is None:
                    raise
            if resolved_path not in hashes:
                hashes[resolved_path] = document_sha256(resolved_path)
            if effective_catalog is not None:
                anchor_doc_id = a.get("doc_id")
                if anchor_doc_id is not None:
                    rec = effective_catalog.get(str(anchor_doc_id))
                    if not rec or rec.get("sha256") != hashes[resolved_path]:
                        raise ValueError
                    if relpath not in {rec.get("original"), rec.get("workspace_relpath")}:
                        raise ValueError
                elif not any(
                    relpath in {v.get("original"), v.get("workspace_relpath")} and v.get("sha256") == hashes[resolved_path]
                    for v in effective_catalog.values()
                ):
                    raise ValueError
            if not resolved_path.stat().st_size or hashes[resolved_path] != a.get("source_sha256"):
                raise ValueError
        except (OSError, ValueError, TypeError):
            issues.append({"code": "missing_or_wrong_digest", "key": key, "exchange_id": identity[1]})
            continue
        covered.add(identity)
    issues.extend(
        {"code": "unanchored_source", "key": k, "exchange_id": i, "source": s}
        for k, i, s in sorted(expected - covered)
    )
    return issues


def classify_retrieval_outcome(
    provenance_rows: Iterable[Mapping[str, Any]],
    handoff: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Separate `no_public_data`, `evidence_insufficient`, and `technical_fetch_failure`.

    Fail-closed rule: an author is strictly forbidden from claiming `no_public_data` when
    retrieval attempts experienced technical fetch failures (HTTP 429/5xx, timeout, DNS,
    network error, or corrupt body).
    """
    rows = [
        r
        for r in provenance_rows
        if isinstance(r, Mapping)
        and str(r.get("method") or "").strip().upper() != "CONNECT"
        and str(r.get("channel") or "").strip().lower() != "connect_passthrough"
    ]

    ok_count = 0
    not_found_count = 0
    blocked_count = 0
    tech_fail_count = 0

    for r in rows:
        fclass = str(r.get("failure_class") or "").strip().lower()
        status = r.get("status_code")
        status_int = int(status) if isinstance(status, int) and not isinstance(status, bool) else None
        allowed = r.get("allowed")
        if fclass == "technical_fetch_failure" or (status_int in _TECHNICAL_HTTP_STATUSES):
            tech_fail_count += 1
        elif fclass == "blocked_by_policy" or allowed is False:
            blocked_count += 1
        elif fclass == "no_public_data" or status_int in {404, 410}:
            not_found_count += 1
        elif fclass == "ok" or (status_int is not None and 200 <= status_int < 300):
            ok_count += 1
        else:
            # Unknown non-2xx outcome defaults conservatively to technical_fetch_failure.
            tech_fail_count += 1

    handoff_dict = handoff if isinstance(handoff, Mapping) else {}
    declared_status = str(handoff_dict.get("status") or "").strip().lower()
    no_change = handoff_dict.get("no_change") is True
    raw_searches = handoff_dict.get("search_evidence")
    valid_searches = (
        [
            item
            for item in raw_searches
            if isinstance(item, Mapping)
            and all(isinstance(item.get(k), str) and item[k].strip() for k in ("source", "query", "outcome"))
        ]
        if isinstance(raw_searches, list)
        else []
    )
    has_valid_search_evidence = bool(valid_searches) and len(valid_searches) == len(raw_searches or [])

    counts = {
        "research_requests": len(rows),
        "ok": ok_count,
        "not_found_404": not_found_count,
        "blocked_by_policy": blocked_count,
        "technical_fetch_failure": tech_fail_count,
        "valid_search_evidence_entries": len(valid_searches),
    }

    # 1. Technical fetch failures always prevent claiming `no_public_data`.
    if declared_status == "technical_failure":
        return {
            "outcome": "technical_fetch_failure",
            "declared_status": declared_status,
            "forbids_no_public_data": True,
            "misclassified_claim": False,
            "reason": "handoff_declared_technical_failure",
            "counts": counts,
        }

    if tech_fail_count > 0:
        if declared_status == "no_public_data":
            return {
                "outcome": "technical_fetch_failure",
                "declared_status": declared_status,
                "forbids_no_public_data": True,
                "misclassified_claim": True,
                "reason": "technical_fetch_failure_forbids_no_public_data",
                "counts": counts,
            }
        if declared_status in {"blocked", ""} or ok_count == 0 or no_change:
            return {
                "outcome": "technical_fetch_failure",
                "declared_status": declared_status or None,
                "forbids_no_public_data": True,
                "misclassified_claim": False,
                "reason": "unrecovered_technical_fetch_failures",
                "counts": counts,
            }
        # Agent succeeded on other URLs and delivered `ready` without claiming no_public_data.
        return {
            "outcome": "evidence_sufficient",
            "declared_status": declared_status,
            "forbids_no_public_data": True,
            "misclassified_claim": False,
            "reason": "delivered_despite_partial_technical_failures",
            "counts": counts,
        }

    # 2. Zero technical fetch failures: distinguish legitimate `no_public_data` vs `evidence_insufficient`.
    if declared_status == "no_public_data":
        if ok_count == 0 and not_found_count == 0 and blocked_count > 0:
            return {
                "outcome": "evidence_insufficient",
                "declared_status": declared_status,
                "forbids_no_public_data": False,
                "misclassified_claim": True,
                "reason": "only_policy_blocked_requests",
                "counts": counts,
            }
        if not has_valid_search_evidence:
            return {
                "outcome": "evidence_insufficient",
                "declared_status": declared_status,
                "forbids_no_public_data": False,
                "misclassified_claim": True,
                "reason": "no_public_data_claim_missing_search_evidence",
                "counts": counts,
            }
        return {
            "outcome": "no_public_data",
            "declared_status": declared_status,
            "forbids_no_public_data": False,
            "misclassified_claim": False,
            "reason": "verified_negative_public_search",
            "counts": counts,
        }

    if declared_status == "" and ok_count == 0 and not_found_count > 0 and blocked_count == 0:
        return {
            "outcome": "no_public_data",
            "declared_status": None,
            "forbids_no_public_data": False,
            "misclassified_claim": False,
            "reason": "upstream_not_found_without_technical_error",
            "counts": counts,
        }

    if declared_status == "ready" and not no_change and ok_count > 0:
        return {
            "outcome": "evidence_sufficient",
            "declared_status": declared_status,
            "forbids_no_public_data": False,
            "misclassified_claim": False,
            "reason": "evidence_retrieved_cleanly",
            "counts": counts,
        }

    return {
        "outcome": "evidence_insufficient",
        "declared_status": declared_status or None,
        "forbids_no_public_data": False,
        "misclassified_claim": False,
        "reason": "retrieved_or_available_evidence_insufficient",
        "counts": counts,
    }

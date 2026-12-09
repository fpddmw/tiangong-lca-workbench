"""Layer II read-only, hash-bound epistemic admission (`review_gate`) with CoT stripping."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sandbox_store.materialize_base import Sanitizer

from .schemas import (
    canonical_json_bytes, hash_state_commit, parse_entity_key_str, permits_missing_external_reference,
    sha256_bytes, sha256_file,
)
from .store import TidasStore, extract_dataset_summary

COT_KEYS_CASEFOLD: frozenset[str] = frozenset(
    {"author_rationale", "author_cot", "chain_of_thought", "reasoning_trace"}
)


def strip_cot(value: Any) -> Any:
    """Strip author reasoning traces so independent review evaluates only artifact & source evidence."""
    if isinstance(value, dict):
        return {
            key: strip_cot(item)
            for key, item in value.items()
            if key.casefold() not in COT_KEYS_CASEFOLD
        }
    if isinstance(value, list):
        return [strip_cot(item) for item in value]
    return value


def read_changeset(staging_dir: Path, manifest_path: Path | None) -> dict[str, Any]:
    staging_dir = Path(staging_dir).resolve()
    staged_items = []
    sanitizer = Sanitizer()
    for path in sorted(p for p in staging_dir.rglob("*.json") if p.is_file()):
        if path.is_symlink():
            raise ValueError(f"Staged dataset must be a regular file: {path.name}")
        staged_items.append({
            "rel_path": path.relative_to(staging_dir).as_posix(),
            "payload": extract_dataset_summary(strip_cot(sanitizer.clean_obj(
                json.loads(path.read_text(encoding="utf-8")),
            )))["payload"],
        })
    manifest = None
    if manifest_path is not None and manifest_path.is_file():
        if manifest_path.is_symlink():
            raise ValueError("Submission manifest must be a regular file")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {"staged": staged_items, "manifest": manifest}


def compute_staging_digest(staging_dir: Path, manifest_path: Path | None) -> str:
    return sha256_bytes(canonical_json_bytes(read_changeset(staging_dir, manifest_path)))


def compute_evidence_snapshot_digest(corpus_dir: Path | None) -> str:
    """Compute a deterministic digest of the visible corpus snapshot E_t."""
    if corpus_dir is None:
        return sha256_bytes(canonical_json_bytes({"corpus": "none"}))
    corpus_dir = Path(corpus_dir).resolve()
    if not corpus_dir.is_dir():
        return sha256_bytes(canonical_json_bytes({"corpus": "missing"}))
    catalog_path = corpus_dir / "catalog.json"
    mount_path = corpus_dir / "mount_manifest.json"
    docs_dir = corpus_dir / "docs"
    doc_entries = (
        [{"name": p.name, "sha256": sha256_file(p)} for p in sorted(docs_dir.glob("*.md")) if p.is_file()]
        if docs_dir.is_dir()
        else []
    )
    payload = {
        "catalog": json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.is_file() else None,
        "mount_manifest": json.loads(mount_path.read_text(encoding="utf-8")) if mount_path.is_file() else None,
        "docs": doc_entries,
    }
    return sha256_bytes(canonical_json_bytes(payload))


def collect_live_dependency_state(
    db_dir: Path,
    staging_dir: Path | None = None,
    *,
    changeset: dict[str, Any] | None = None,
    require_closed: bool = True,
) -> dict[str, dict[str, Any]]:
    """Freeze exact versions and the only allowed absent administrative references."""
    if changeset is None and staging_dir is None:
        raise ValueError("A dependency snapshot requires a candidate changeset")
    bundle = changeset if changeset is not None else read_changeset(staging_dir, None)
    records = [extract_dataset_summary(item["payload"]) for item in bundle["staged"]]
    staged_keys = {record["key"] for record in records}
    ref_keys = {edge["target_key"] for record in records for edge in record["outgoing_refs"]}
    store = TidasStore(db_dir)
    has_contacts = any(key.startswith("contact/") for key in staged_keys) or store.has_contacts()
    dependencies = {}
    for key in sorted(ref_keys - staged_keys):
        _, _, version = parse_entity_key_str(key)
        sha, latest = store.dependency_facts(key)
        if sha is not None:
            dependencies[key] = {
                "sha256": sha,
                "forbid_newer_versions": version == latest,
            }
        elif permits_missing_external_reference(key, has_contacts=has_contacts):
            dependencies[key] = {"sha256": None, "missing_at_freeze": True}
        elif require_closed:
            raise ValueError(f"Unresolved dependency at freeze: {key}")
    return dependencies


def compute_state_bound_hash(
    staging_dir: Path, manifest_path: Path | None, dependency_state: dict[str, Any], evidence_digest: str
) -> str:
    return hash_state_commit(compute_staging_digest(staging_dir, manifest_path), dependency_state, evidence_digest)


def _write_immutable(directory: Path, stem: str, body: bytes) -> tuple[Path, str]:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    digest = sha256_bytes(body)
    path = directory / f"{stem}-{digest}.json"
    if path.exists():
        if path.is_symlink() or path.read_bytes() != body:
            raise ValueError("Frozen review packet digest mismatch")
    else:
        with path.open("xb") as handle:
            handle.write(body)
        path.chmod(0o400)
    return path, digest


def freeze_review_packet(
    staging_dir: Path,
    manifest_path: Path | None,
    closure_report: dict[str, Any],
    packet_dir: Path,
    *,
    db_dir: Path | None = None,
    corpus_dir: Path | None = None,
    require_closed: bool = True,
) -> dict[str, Any]:
    """Freeze CoT-stripped candidate changeset, manifest, and physical projection into a 0o400 packet."""
    changeset = read_changeset(staging_dir, manifest_path)
    changeset_digest = sha256_bytes(canonical_json_bytes(changeset))
    staged_visible = strip_cot(changeset["staged"])
    manifest_visible = strip_cot(changeset["manifest"])

    dep_state = evidence_digest = state_commit_hash = None
    if db_dir is not None:
        dep_state = collect_live_dependency_state(db_dir, changeset=changeset, require_closed=require_closed)
        evidence_digest = compute_evidence_snapshot_digest(corpus_dir)
        state_commit_hash = hash_state_commit(changeset_digest, dep_state, evidence_digest)

    packet_obj: dict[str, Any] = {
        "schema": "lci-bench.frozen-review-packet.v1",
        "changeset_sha256": changeset_digest,
        "staged_artifacts": staged_visible,
        "submission_manifest": manifest_visible,
        "state_closure_summary": {
            "ok": bool(closure_report.get("ok")),
            "issues": closure_report.get("issues", []),
            "warnings": closure_report.get("warnings", []),
        },
        "projection": closure_report.get("projection", {}),
    }
    if state_commit_hash is not None:
        packet_obj["dependency_state_s_t"] = dep_state
        packet_obj["evidence_snapshot_digest"] = evidence_digest
        packet_obj["state_commit_hash"] = state_commit_hash

    packet_path, packet_digest = _write_immutable(packet_dir, "packet", canonical_json_bytes(packet_obj))
    out: dict[str, Any] = {
        "packet_path": packet_path,
        "packet_sha256": packet_digest,
        "changeset_sha256": changeset_digest,
        "packet": packet_obj,
    }
    if state_commit_hash is not None:
        out["dependency_state_s_t"] = dep_state
        out["evidence_snapshot_digest"] = evidence_digest
        out["state_commit_hash"] = state_commit_hash
    return out


def parse_reviewer_verdict(raw_text: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw_text, dict):
        doc = raw_text
    else:
        text = raw_text.strip()
        fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
        doc = json.loads(fence.group(1) if fence else text)
    verdict = doc["verdict"]
    blocking = doc["blocking_findings"]
    advisory = doc.get("advisory_notes", [])
    if verdict not in {"pass", "needs_revision", "blocked"}:
        raise ValueError(f"Unknown Reviewer verdict: {verdict!r}")
    if not isinstance(blocking, list) or not all(isinstance(item, dict) for item in blocking):
        raise ValueError("Reviewer blocking_findings must be a list of objects")
    if not isinstance(advisory, list) or (verdict == "pass" and blocking):
        raise ValueError("Inconsistent Reviewer verdict")
    return {"verdict": verdict, "summary": doc.get("summary", ""), "blocking_findings": blocking, "advisory_notes": advisory}


def verify_review_receipt_for_commit(
    staging_dir: Path,
    manifest_path: Path | None,
    receipt: dict[str, Any],
    *,
    db_dir: Path | None = None,
    corpus_dir: Path | None = None,
    changeset: dict[str, Any] | None = None,
    require_closed: bool = True,
) -> tuple[bool, str]:
    """Enforce PASS verdict, zero blocking findings, TOCTOU-free changeset_sha256, and S_t/H_t dependency stability."""
    if receipt.get("verdict") != "pass":
        return False, f"Reviewer verdict is {receipt.get('verdict')!r}, not 'pass'."
    if not isinstance(receipt["blocking_findings"], list) or receipt["blocking_findings"]:
        return False, "Reviewer receipt still contains blocking_findings."
    bundle = changeset if changeset is not None else read_changeset(staging_dir, manifest_path)
    live_digest = sha256_bytes(canonical_json_bytes(bundle))
    if live_digest != receipt["changeset_sha256"]:
        return False, "TOCTOU mismatch: staging contents changed after reviewer packet freeze."

    if db_dir is not None:
        recorded_deps = receipt["dependency_state_s_t"]
        recorded_ev = receipt["evidence_snapshot_digest"]
        expected_ht = receipt["state_commit_hash"]
        try:
            live_deps = collect_live_dependency_state(db_dir, changeset=bundle, require_closed=require_closed)
        except ValueError as exc:
            return False, f"DEPENDENCY_DRIFT: {exc}"
        if live_deps != recorded_deps:
            drifted_keys = sorted(
                key for key in (live_deps.keys() | recorded_deps.keys())
                if live_deps.get(key) != recorded_deps.get(key)
            )
            return False, f"DEPENDENCY_DRIFT: referenced S_t drifted since review for {drifted_keys}"
        live_ev = compute_evidence_snapshot_digest(corpus_dir)
        if live_ev != recorded_ev:
            return False, "DEPENDENCY_DRIFT: evidence snapshot E_t changed since review."
        if hash_state_commit(live_digest, live_deps, live_ev) != expected_ht:
            return False, "DEPENDENCY_DRIFT: state-dependent commit hash H_t mismatch."
    return True, "ok"


__all__ = [
    "collect_live_dependency_state",
    "compute_evidence_snapshot_digest",
    "compute_staging_digest",
    "compute_state_bound_hash",
    "freeze_review_packet",
    "parse_reviewer_verdict",
    "strip_cot",
    "verify_review_receipt_for_commit",
]

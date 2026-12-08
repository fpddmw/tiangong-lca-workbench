"""Layer II read-only, hash-bound epistemic admission (`review_gate`) with CoT stripping."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .schemas import canonical_json_bytes, parse_entity_key_str, sha256_bytes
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


def compute_staging_digest(staging_dir: Path, manifest_path: Path | None) -> str:
    """Compute a deterministic SHA-256 over all staged datasets and submission_manifest.json."""
    staging_dir = Path(staging_dir).resolve()
    staged_items: list[dict[str, Any]] = []
    if staging_dir.is_dir():
        for path in sorted(p for p in staging_dir.rglob("*.json") if p.is_file()):
            payload = json.loads(path.read_text(encoding="utf-8"))
            staged_items.append(
                {
                    "rel_path": str(path.relative_to(staging_dir)),
                    "payload": payload,
                }
            )
    manifest_obj = None
    if manifest_path is not None and Path(manifest_path).is_file():
        manifest_obj = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    bundle = {"staged": staged_items, "manifest": manifest_obj}
    return sha256_bytes(canonical_json_bytes(bundle))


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
        [{"name": p.name, "size": p.stat().st_size} for p in sorted(docs_dir.glob("*.md")) if p.is_file()]
        if docs_dir.is_dir()
        else []
    )
    payload = {
        "catalog": json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.is_file() else None,
        "mount_manifest": json.loads(mount_path.read_text(encoding="utf-8")) if mount_path.is_file() else None,
        "docs": doc_entries,
    }
    return sha256_bytes(canonical_json_bytes(payload))


def collect_live_dependency_state(db_dir: Path, staging_dir: Path) -> dict[str, dict[str, Any]]:
    """Collect live SHA-256 digests S_t for every external dependency referenced by staged datasets."""
    db_dir = Path(db_dir).resolve()
    staging_dir = Path(staging_dir).resolve()
    staged_keys: set[str] = set()
    ref_keys: set[str] = set()
    if staging_dir.is_dir():
        for path in sorted(p for p in staging_dir.rglob("*.json") if p.is_file()):
            summary = extract_dataset_summary(json.loads(path.read_text(encoding="utf-8")))
            staged_keys.add(summary["key"])
            for edge in summary.get("outgoing_refs") or ():
                ref_keys.add(edge["target_key"])

    external_refs = sorted(ref_keys - staged_keys)
    dep_state: dict[str, dict[str, Any]] = {}
    if not external_refs:
        return dep_state
    store = TidasStore(db_dir)
    for tkey in external_refs:
        kind, ident, ver = parse_entity_key_str(tkey)
        sha = store.get_payload_sha256(kind, ident, ver)
        if sha is not None:
            dep_state[tkey] = {"sha256": sha, "forbid_newer_versions": True}
        else:
            dep_state[tkey] = {"sha256": None, "missing_at_freeze": True}
    return dep_state


def compute_state_bound_hash(
    staging_dir: Path,
    manifest_path: Path | None,
    dependency_state: dict[str, Any],
    evidence_digest: str,
) -> str:
    """Compute H_t = Hash(Delta D_t, S_t, E_t) for dependency-drift and evidence-bound commits."""
    envelope = {
        "schema": "lci-bench.state-commit-hash.v1",
        "changeset_sha256": compute_staging_digest(staging_dir, manifest_path),
        "dependency_state_s_t": dependency_state,
        "evidence_snapshot_e_t": evidence_digest,
    }
    return sha256_bytes(canonical_json_bytes(envelope))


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
) -> dict[str, Any]:
    """Freeze CoT-stripped candidate changeset, manifest, and physical projection into a 0o400 packet."""
    staging_dir = Path(staging_dir).resolve()
    changeset_digest = compute_staging_digest(staging_dir, manifest_path)
    staged_visible: list[dict[str, Any]] = []
    if staging_dir.is_dir():
        for path in sorted(p for p in staging_dir.rglob("*.json") if p.is_file()):
            payload = strip_cot(json.loads(path.read_text(encoding="utf-8")))
            staged_visible.append({"rel_path": str(path.relative_to(staging_dir)), "payload": payload})
    manifest_visible = None
    if manifest_path is not None and Path(manifest_path).is_file():
        manifest_visible = strip_cot(json.loads(Path(manifest_path).read_text(encoding="utf-8")))

    dep_state: dict[str, dict[str, Any]] | None = None
    evidence_digest: str | None = None
    state_commit_hash: str | None = None
    if db_dir is not None:
        dep_state = collect_live_dependency_state(db_dir, staging_dir)
        evidence_digest = compute_evidence_snapshot_digest(corpus_dir)
        state_commit_hash = compute_state_bound_hash(staging_dir, manifest_path, dep_state, evidence_digest)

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
    """Parse structured verdict; PASS is valid ONLY with empty blocking_findings."""
    doc: dict[str, Any] | None = None
    if isinstance(raw_text, dict):
        doc = raw_text
    else:
        text = (raw_text or "").strip()
        if text:
            try:
                loaded = json.loads(text)
                if isinstance(loaded, dict):
                    doc = loaded
            except ValueError:
                pass
        if doc is None and text:
            match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
            if match:
                try:
                    loaded = json.loads(match.group(1))
                    if isinstance(loaded, dict):
                        doc = loaded
                except ValueError:
                    pass
        if doc is None:
            return {
                "verdict": "needs_revision",
                "summary": (text[:500] if text else "Empty unstructured reviewer response."),
                "blocking_findings": [{"code": "unstructured_review_output", "detail": "Invalid reviewer JSON"}],
                "advisory_notes": [],
            }

    raw_verdict = str(doc.get("verdict") or doc.get("decision") or "needs_revision").strip().lower()
    if raw_verdict in {"approved", "ok", "passed", "adopt"}:
        raw_verdict = "pass"
    elif raw_verdict not in {"pass", "needs_revision", "blocked"}:
        raw_verdict = "needs_revision"

    blocking = doc.get("blocking_findings")
    if blocking is None:
        blocking = doc.get("material_issues") or []
    if not isinstance(blocking, list):
        blocking = [{"detail": str(blocking)}]
    advisory = doc.get("advisory_notes") or []
    if not isinstance(advisory, list):
        advisory = [{"detail": str(advisory)}]

    verdict = "pass" if (raw_verdict == "pass" and len(blocking) == 0) else (
        "blocked" if raw_verdict == "blocked" else "needs_revision"
    )
    return {
        "verdict": verdict,
        "summary": str(doc.get("summary") or "").strip() or f"Review verdict={verdict}.",
        "blocking_findings": blocking,
        "advisory_notes": advisory,
    }


def verify_review_receipt_for_commit(
    staging_dir: Path,
    manifest_path: Path | None,
    receipt: dict[str, Any],
    *,
    db_dir: Path | None = None,
    corpus_dir: Path | None = None,
) -> tuple[bool, str]:
    """Enforce PASS verdict, zero blocking findings, TOCTOU-free changeset_sha256, and S_t/H_t dependency stability."""
    if receipt.get("verdict") != "pass":
        return False, f"Reviewer verdict is {receipt.get('verdict')!r}, not 'pass'."
    if receipt.get("blocking_findings"):
        return False, "Reviewer receipt still contains blocking_findings."
    live_digest = compute_staging_digest(staging_dir, manifest_path)
    if live_digest != receipt.get("changeset_sha256"):
        return False, "TOCTOU mismatch: staging contents changed after reviewer packet freeze."

    expected_ht = receipt.get("state_commit_hash")
    if expected_ht is not None and db_dir is not None:
        live_deps = collect_live_dependency_state(db_dir, staging_dir)
        recorded_deps = receipt.get("dependency_state_s_t")
        if isinstance(recorded_deps, dict) and live_deps != recorded_deps:
            drifted_keys = sorted(
                k for k in (set(live_deps) | set(recorded_deps)) if live_deps.get(k) != recorded_deps.get(k)
            )
            return False, f"DEPENDENCY_DRIFT: referenced S_t drifted since review for {drifted_keys}"
        live_ev = compute_evidence_snapshot_digest(corpus_dir)
        recorded_ev = receipt.get("evidence_snapshot_digest")
        if recorded_ev is not None and live_ev != recorded_ev:
            return False, "DEPENDENCY_DRIFT: evidence snapshot E_t changed since review."
        live_ht = compute_state_bound_hash(staging_dir, manifest_path, live_deps, live_ev)
        if live_ht != expected_ht:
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

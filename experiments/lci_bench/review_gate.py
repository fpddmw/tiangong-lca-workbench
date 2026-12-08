"""Layer II read-only, hash-bound epistemic admission (`review_gate`) with CoT stripping."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .schemas import canonical_json_bytes, sha256_bytes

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
    packet_obj = {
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
    packet_path, packet_digest = _write_immutable(packet_dir, "packet", canonical_json_bytes(packet_obj))
    return {
        "packet_path": packet_path,
        "packet_sha256": packet_digest,
        "changeset_sha256": changeset_digest,
        "packet": packet_obj,
    }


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
) -> tuple[bool, str]:
    """Enforce PASS verdict, zero blocking findings, and TOCTOU-free changeset_sha256 binding."""
    if receipt.get("verdict") != "pass":
        return False, f"Reviewer verdict is {receipt.get('verdict')!r}, not 'pass'."
    if receipt.get("blocking_findings"):
        return False, "Reviewer receipt still contains blocking_findings."
    live_digest = compute_staging_digest(staging_dir, manifest_path)
    if live_digest != receipt.get("changeset_sha256"):
        return False, "TOCTOU mismatch: staging contents changed after reviewer packet freeze."
    return True, "ok"


__all__ = [
    "compute_staging_digest",
    "freeze_review_packet",
    "parse_reviewer_verdict",
    "strip_cot",
    "verify_review_receipt_for_commit",
]

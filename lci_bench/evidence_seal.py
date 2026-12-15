"""Post-submission cryptographic evidence bundler, blinding sanitizer, and fail-closed replay verifier."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any, Mapping, Sequence

from .runtime.research_proxy import PROVENANCE_LOG_FILENAME, read_provenance_log
from .schemas import atomic_write_json, canonical_json_bytes, sha256_bytes, sha256_file
from .work_orders import checked_path

SEALED_MANIFEST_SCHEMA = "lci-bench.sealed-evidence-manifest.v1"
SEALED_SUBDIR = "sealed_evidence"
SEALED_MANIFEST_NAME = "sealed_evidence_manifest.json"
BLINDED_PROVENANCE_NAME = "network_provenance_blinded.jsonl"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_DOC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,10}$")
_PATH_LEAK_RE = re.compile(r"/(?:Users|home)/[^\s\"'<>\]]+|\.bench_control\b")
_SCIENTIFIC_EVIDENCE_PATH_RE = re.compile(r"^\$\.sealed_files\[\d+\]\.(?:doc_id|workspace_relpath)$")
_BLIND_MASK_RE = re.compile(
    r"(?i)\b(?:generic[-_]native|tiangong-(?:tool-only|native)[\w-]*|"
    r"tiangong_(?:tool_only|native)[\w_]*|openai|anthropic|chatgpt|"
    r"codex|gemini[-\w]*|claude[-\w]*|gpt-\d[\w.-]*|neon-xhigh|modelhub|"
    r"deepseek|astra|devin|tiangong-lci-tools|tiangong-lca)\b|"
    r"/(?:Users|home)/[^\s\"'<>\]]+|\.bench_control\b"
)
_FORBIDDEN_PROVENANCE_KEYS = frozenset(
    {
        "session_id",
        "role",
        "arm",
        "host",
        "model",
        "model_id",
        "pool",
        "pool_id",
        "provider_id",
        "paradigm",
        "paradigm_key",
        "harness",
        "cache_hit",
    }
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def is_safe_doc_id(doc_id: Any) -> bool:
    if not isinstance(doc_id, str) or not doc_id or len(doc_id) > 128:
        return False
    if ".." in doc_id or doc_id.endswith(".") or "/" in doc_id or "\\" in doc_id:
        return False
    return bool(_SAFE_DOC_ID_RE.fullmatch(doc_id))


def _sanitize_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return _BLIND_MASK_RE.sub("[redacted]", text)


def _safe_file_ext(path: Path) -> str:
    raw = path.suffix.lower()
    return raw if raw and _SAFE_EXT_RE.fullmatch(raw) else ""


def _ensure_no_symlink_components(root: Path, relpath: str, *, label: str) -> Path:
    if not isinstance(relpath, str) or not relpath or Path(relpath).is_absolute() or ".." in Path(relpath).parts:
        raise ValueError(f"Invalid {label} relative path: {relpath!r}")
    cur = root
    for part in Path(relpath).parts:
        if part in ("", "."):
            continue
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Symlink rejected in {label}: {relpath!r}")
    return cur


def _find_blinding_leaks(obj: Any, path: str = "$") -> list[str]:
    leaks: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in _FORBIDDEN_PROVENANCE_KEYS:
                leaks.append(f"{path}.{k}: forbidden key")
            if isinstance(k, str) and _BLIND_MASK_RE.search(k):
                leaks.append(f"{path}.{k}: masked pattern in key")
            leaks.extend(_find_blinding_leaks(v, f"{path}.{k}"))
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            leaks.extend(_find_blinding_leaks(item, f"{path}[{idx}]"))
    elif isinstance(obj, str):
        if _SCIENTIFIC_EVIDENCE_PATH_RE.fullmatch(path):
            # Exclude benign scientific doc_id/workspace_relpath (e.g. CODEX-ALIMENTARIUS-2024,
            # gemini-mineral.pdf, claude-et-al-2023.pdf) from host-identity false positives while
            # still rejecting personal home or .bench_control path leaks.
            if _PATH_LEAK_RE.search(obj):
                leaks.append(f"{path}: personal or control path leak")
        elif _BLIND_MASK_RE.search(obj):
            leaks.append(f"{path}: masked pattern in value")
    return leaks


def _force_remove_tree(path: Path) -> None:
    if not path.exists():
        return
    for root, dirs, files in os.walk(path, topdown=False):
        rpath = Path(root)
        for fn in files:
            fp = rpath / fn
            try:
                fp.chmod(0o644)
            except OSError:
                pass
        for dn in dirs:
            dp = rpath / dn
            try:
                dp.chmod(0o755)
            except OSError:
                pass
        try:
            rpath.chmod(0o755)
        except OSError:
            pass
    shutil.rmtree(path)


def _write_immutable_copy(src: Path, dst: Path) -> tuple[str, int]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes()
    digest = sha256_bytes(data)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    with tmp.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, dst)
    dst.chmod(0o444)
    return digest, len(data)


def _write_immutable_bytes(dst: Path, data: bytes) -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    digest = sha256_bytes(data)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    with tmp.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, dst)
    dst.chmod(0o444)
    return digest


def _checked_sealed_path(bundle_dir: Path, relpath: str) -> Path:
    root = bundle_dir.resolve()
    sealed_root = (root / SEALED_SUBDIR).resolve()
    raw_candidate = _ensure_no_symlink_components(root, relpath, label="sealed evidence")
    candidate = raw_candidate.resolve()
    if not candidate.is_relative_to(sealed_root):
        raise ValueError(f"Sealed path escapes {SEALED_SUBDIR}/ boundary: {relpath!r}")
    if not candidate.is_file():
        raise ValueError(f"Missing sealed evidence file: {relpath!r}")
    return candidate


def compute_merkle_root(leaf_hashes: Sequence[str]) -> str:
    """Compute deterministic binary SHA-256 Merkle root over sorted leaf hex digests."""
    if not leaf_hashes:
        return hashlib.sha256(b"EMPTY_EVIDENCE_BUNDLE").hexdigest()
    level = list(leaf_hashes)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        next_level: list[str] = []
        for i in range(0, len(level), 2):
            combined = f"{level[i]}:{level[i + 1]}".encode("ascii")
            next_level.append(hashlib.sha256(combined).hexdigest())
        level = next_level
    return level[0]


def compute_evidence_bundle_sha256(
    sealed_files: Sequence[Mapping[str, Any]],
    *,
    registry_sha256: str | None,
    blinded_provenance_sha256: str | None,
) -> tuple[str, str]:
    """Compute deterministic `(merkle_root_sha256, evidence_bundle_sha256)` over sealed entries."""
    sorted_items = sorted(
        sealed_files,
        key=lambda rec: (
            str(rec.get("source_kind") or ""),
            str(rec.get("doc_id") or ""),
            str(rec.get("sealed_relpath") or ""),
        ),
    )
    leaves = [
        sha256_bytes(
            canonical_json_bytes(
                {
                    "source_kind": str(rec.get("source_kind") or ""),
                    "doc_id": str(rec.get("doc_id") or ""),
                    "sealed_relpath": str(rec.get("sealed_relpath") or ""),
                    "sha256": str(rec.get("sha256") or ""),
                    "bytes": int(rec.get("bytes") or 0),
                }
            )
        )
        for rec in sorted_items
    ]
    merkle_root = compute_merkle_root(leaves)
    bundle_digest = sha256_bytes(
        canonical_json_bytes(
            {
                "schema": SEALED_MANIFEST_SCHEMA,
                "merkle_root_sha256": merkle_root,
                "file_count": len(sorted_items),
                "registry_sha256": registry_sha256,
                "blinded_provenance_sha256": blinded_provenance_sha256,
            }
        )
    )
    return merkle_root, bundle_digest


def blind_provenance_rows(raw_rows: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Strip arm/host/model/session/personal paths & CONNECT tunnels from host provenance logs."""
    blinded: list[dict[str, Any]] = []
    connect_excluded = 0
    ok_count = 0
    no_public_data_count = 0
    blocked_count = 0
    tech_fail_count = 0
    allowed_count = 0
    denied_count = 0
    total_bytes = 0

    for row in raw_rows:
        if not isinstance(row, Mapping):
            continue
        method = str(row.get("method") or "").strip().upper()
        channel = str(row.get("channel") or "").strip().lower()
        if method == "CONNECT" or channel == "connect_passthrough":
            # Exclude model API tunnel metadata so model family cannot leak to blinded reviewers.
            connect_excluded += 1
            continue

        raw_redirects = row.get("redirects")
        clean_redirects: list[dict[str, Any]] = []
        if isinstance(raw_redirects, list):
            for hop in raw_redirects:
                if isinstance(hop, Mapping):
                    clean_redirects.append(
                        {
                            "from": _sanitize_text(hop.get("from")) or "",
                            "to": _sanitize_text(hop.get("to")) or "",
                            "status_code": int(hop["status_code"]) if hop.get("status_code") is not None else None,
                        }
                    )

        allowed = bool(row.get("allowed", False))
        fclass = str(row.get("failure_class") or ("ok" if allowed else "blocked_by_policy")).strip()
        nbytes = int(row.get("bytes") or 0)
        total_bytes += nbytes
        if allowed:
            allowed_count += 1
        else:
            denied_count += 1
        if fclass == "ok":
            ok_count += 1
        elif fclass == "no_public_data":
            no_public_data_count += 1
        elif fclass == "blocked_by_policy":
            blocked_count += 1
        elif fclass == "technical_fetch_failure":
            tech_fail_count += 1

        entry: dict[str, Any] = {
            "ts_utc": str(row.get("ts_utc") or ""),
            "method": method or "GET",
            "url": _sanitize_text(row.get("url")) or "",
            "final_url": _sanitize_text(row.get("final_url")) or "",
            "redirects": clean_redirects,
            "status_code": int(row["status_code"]) if row.get("status_code") is not None else None,
            "content_type": _sanitize_text(row.get("content_type")) or "",
            "bytes": nbytes,
            "sha256": str(row["sha256"]) if isinstance(row.get("sha256"), str) and _SHA256_RE.fullmatch(row["sha256"]) else None,
            "allowed": allowed,
            "deny_reason": _sanitize_text(row.get("deny_reason")),
            "failure_class": fclass,
            "evidence_doc_id": _sanitize_text(row.get("evidence_doc_id")),
        }
        q_clean = _sanitize_text(row.get("query"))
        if q_clean:
            entry["query"] = q_clean
        blinded.append(entry)

    summary = {
        "total_research_requests": len(blinded),
        "allowed_requests": allowed_count,
        "denied_requests": denied_count,
        "ok_count": ok_count,
        "no_public_data_count": no_public_data_count,
        "blocked_by_policy_count": blocked_count,
        "technical_fetch_failure_count": tech_fail_count,
        "total_bytes": total_bytes,
        "connect_tunnel_events_excluded": connect_excluded,
    }
    return blinded, summary


def _normalize_original_materials(
    original_materials: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None,
    workspace_dir: Path,
) -> list[dict[str, Any]]:
    if original_materials is None:
        return []
    out: list[dict[str, Any]] = []
    if isinstance(original_materials, Mapping):
        for doc_id, spec in original_materials.items():
            if isinstance(spec, (str, Path)):
                p = Path(spec)
                raw_rel = str(spec) if not p.is_absolute() else None
                out.append({"doc_id": str(doc_id), "path": p if p.is_absolute() else (workspace_dir / p), "raw_relpath": raw_rel})
            elif isinstance(spec, Mapping):
                path_val = spec.get("path") or spec.get("file") or spec.get("original")
                if not path_val:
                    raise ValueError(f"Original material {doc_id!r} missing file path")
                p = Path(path_val)
                raw_rel = str(path_val) if not p.is_absolute() else None
                if not p.is_absolute():
                    p = workspace_dir / p
                out.append(
                    {
                        "doc_id": str(doc_id),
                        "path": p,
                        "raw_relpath": raw_rel,
                        "expected_sha256": spec.get("sha256"),
                        "citation": spec.get("citation"),
                        "title": spec.get("title"),
                        "workspace_relpath": str(spec.get("original") or spec.get("file") or ""),
                    }
                )
            else:
                raise ValueError(f"Unsupported original_materials entry for {doc_id!r}")
    else:
        for item in original_materials:
            if not isinstance(item, Mapping):
                raise ValueError("Each original_materials entry must be a mapping")
            doc_id = str(item.get("doc_id") or item.get("id") or "").strip()
            path_val = item.get("path") or item.get("file") or item.get("original")
            if not doc_id or not path_val:
                raise ValueError("Original material requires doc_id/id and path/file/original")
            p = Path(path_val)
            raw_rel = str(path_val) if not p.is_absolute() else None
            if not p.is_absolute():
                p = workspace_dir / p
            out.append(
                {
                    "doc_id": doc_id,
                    "path": p,
                    "raw_relpath": raw_rel,
                    "expected_sha256": item.get("sha256"),
                    "citation": item.get("citation"),
                    "title": item.get("title"),
                    "workspace_relpath": str(item.get("original") or item.get("file") or ""),
                }
            )
    return out


def seal_submission_evidence(
    workspace_dir: Path,
    control_dir: Path | None,
    out_dir: Path,
    *,
    original_materials: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Snapshot and cryptographically seal all registered evidence, original materials, and blinded provenance."""
    ws = Path(workspace_dir).resolve()
    ctl = Path(control_dir).resolve() if control_dir is not None else None
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    sealed_dir = out / SEALED_SUBDIR
    _force_remove_tree(sealed_dir)
    sealed_dir.mkdir(parents=True, exist_ok=True)

    sealed_files: list[dict[str, Any]] = []
    seen_doc_ids: dict[str, str] = {}
    registry_sealed_relpath: str | None = None
    registry_sha256: str | None = None

    # 1. Snapshot workspace evidence/registry.json and every registered file (verifying SHA-256 fail-closed!).
    ev_dir = ws / "evidence"
    if ev_dir.is_symlink():
        raise ValueError("Symlink rejected for workspace evidence/ directory")
    reg_path = ev_dir / "registry.json"
    if reg_path.is_symlink():
        raise ValueError("Symlink rejected for evidence/registry.json")
    if reg_path.is_file():
        reg_checked = checked_path(ws, "evidence/registry.json")
        reg_raw = json.loads(reg_checked.read_text(encoding="utf-8"))
        if isinstance(reg_raw, dict):
            entries = reg_raw.get("entries")
            if entries is None:
                entries = reg_raw.get("documents", [])
        elif isinstance(reg_raw, list):
            entries = reg_raw
        else:
            raise ValueError("Invalid evidence/registry.json: expected object or array")
        if not isinstance(entries, list):
            raise ValueError("Invalid evidence/registry.json: entries must be a list")

        sanitized_entries: list[dict[str, Any]] = []
        for idx, rec in enumerate(entries):
            if not isinstance(rec, dict):
                raise ValueError(f"Invalid evidence registry entry at index {idx}")
            doc_id = str(rec.get("doc_id") or "").strip()
            rel_file = str(rec.get("file") or "").strip()
            expected_sha = str(rec.get("sha256") or "").strip().lower()
            citation = str(rec.get("citation") or "page").strip()
            if not is_safe_doc_id(doc_id):
                raise ValueError(f"Unsafe or invalid doc_id in evidence/registry.json: {doc_id!r}")
            if doc_id in seen_doc_ids:
                raise ValueError(f"Duplicate doc_id in evidence/registry.json: {doc_id!r}")
            if citation not in {"page", "locator"}:
                raise ValueError(f"Invalid citation mode for {doc_id!r}: {citation!r}")
            if not _SHA256_RE.fullmatch(expected_sha):
                raise ValueError(f"Invalid sha256 for {doc_id!r}: {expected_sha!r}")

            _ensure_no_symlink_components(ws, rel_file, label="registered evidence")
            src_file = checked_path(ws, rel_file)
            if src_file.is_symlink():
                raise ValueError(f"Symlink rejected in registered evidence: {rel_file!r}")
            actual_sha = sha256_file(src_file)
            if actual_sha != expected_sha:
                raise ValueError(
                    f"Evidence SHA-256 mismatch while sealing {doc_id!r} ({rel_file}): "
                    f"expected {expected_sha}, actual {actual_sha}"
                )
            if src_file.stat().st_size == 0:
                raise ValueError(f"Empty registered evidence file cannot be sealed: {doc_id!r} ({rel_file})")

            rel_posix = Path(rel_file).as_posix().lstrip("/")
            if _PATH_LEAK_RE.search(rel_posix):
                raise ValueError(f"Personal or control path rejected in registered evidence: {rel_posix!r}")
            # Store sealed copy under content-addressed blinded path (never echoing raw filenames into sealed_relpath).
            safe_ext = _safe_file_ext(src_file)
            sealed_rel = f"{SEALED_SUBDIR}/registered/{expected_sha}{safe_ext}"
            dst_file = out / sealed_rel
            copied_sha, copied_bytes = _write_immutable_copy(src_file, dst_file)
            if copied_sha != expected_sha:
                raise ValueError(
                    f"Sealed copy SHA-256 mismatch for {doc_id!r}: expected {expected_sha}, got {copied_sha}"
                )

            seen_doc_ids[doc_id] = copied_sha
            sealed_record: dict[str, Any] = {
                "doc_id": doc_id,
                "source_kind": "registered_evidence",
                "citation": citation,
                "workspace_relpath": rel_posix,
                "sealed_relpath": sealed_rel,
                "sha256": copied_sha,
                "bytes": copied_bytes,
                "title": _sanitize_text(rec.get("title") or Path(rel_posix).name) or "evidence",
                "url": _sanitize_text(rec.get("url")),
                "final_url": _sanitize_text(rec.get("final_url")),
                "content_type": _sanitize_text(rec.get("content_type")),
                "retrieved_at_utc": _sanitize_text(rec.get("retrieved_at_utc") or rec.get("registered_at_utc")),
            }
            sealed_files.append(sealed_record)
            sanitized_entries.append(
                {
                    "doc_id": doc_id,
                    "title": sealed_record["title"],
                    "file": rel_posix,
                    "sha256": copied_sha,
                    "bytes": copied_bytes,
                    "url": sealed_record["url"],
                    "final_url": sealed_record["final_url"],
                    "content_type": sealed_record["content_type"],
                    "citation": citation,
                    "registered_at_utc": sealed_record["retrieved_at_utc"] or "",
                }
            )

        registry_sealed_relpath = f"{SEALED_SUBDIR}/registry.json"
        registry_bytes = canonical_json_bytes(
            {
                "schema": str(reg_raw.get("schema") if isinstance(reg_raw, dict) else "lci-ws.evidence-registry.v1"),
                "entries": sanitized_entries,
            }
        )
        registry_sha256 = _write_immutable_bytes(out / registry_sealed_relpath, registry_bytes)

    # 2. Snapshot explicit original commission materials (if any).
    for item in _normalize_original_materials(original_materials, ws):
        doc_id = item["doc_id"]
        if not is_safe_doc_id(doc_id):
            raise ValueError(f"Unsafe or invalid original material doc_id: {doc_id!r}")
        raw_src = Path(item["path"])
        if item.get("raw_relpath"):
            _ensure_no_symlink_components(ws, str(item["raw_relpath"]), label="original material")
        if raw_src.is_symlink():
            raise ValueError(f"Symlink rejected for original material {doc_id!r}")
        src_path = raw_src.resolve()
        if not src_path.is_file() or src_path.stat().st_size == 0:
            raise ValueError(f"Missing or empty original material for {doc_id!r}")
        actual_sha = sha256_file(src_path)
        exp_sha = item.get("expected_sha256")
        if exp_sha is not None and str(exp_sha).lower() != actual_sha:
            raise ValueError(f"Original material SHA-256 mismatch for {doc_id!r}")
        if doc_id in seen_doc_ids:
            if seen_doc_ids[doc_id] != actual_sha:
                raise ValueError(f"Registered evidence {doc_id!r} conflicts with original material digest")
            continue

        ext = _safe_file_ext(src_path)
        sealed_rel = f"{SEALED_SUBDIR}/original_materials/{actual_sha}{ext}"
        copied_sha, copied_bytes = _write_immutable_copy(src_path, out / sealed_rel)
        citation = str(item.get("citation") or ("page" if ext in {".pdf", ".md", ".txt"} else "locator"))
        if citation not in {"page", "locator"}:
            raise ValueError(f"Invalid citation mode for original material {doc_id!r}: {citation!r}")
        ws_rel = str(item.get("workspace_relpath") or src_path.name)
        if _PATH_LEAK_RE.search(ws_rel):
            raise ValueError(f"Personal or control path rejected in original material relpath: {ws_rel!r}")
        seen_doc_ids[doc_id] = copied_sha
        sealed_files.append(
            {
                "doc_id": doc_id,
                "source_kind": "original_material",
                "citation": citation,
                "workspace_relpath": ws_rel,
                "sealed_relpath": sealed_rel,
                "sha256": copied_sha,
                "bytes": copied_bytes,
                "title": _sanitize_text(item.get("title") or src_path.name) or "evidence",
                "url": None,
                "final_url": None,
                "content_type": None,
                "retrieved_at_utc": None,
            }
        )

    # 3. Derive blinded provenance summary & JSONL from control_dir/network_provenance.jsonl.
    if ctl is not None and (ctl / PROVENANCE_LOG_FILENAME).is_symlink():
        raise ValueError(f"Symlink rejected for {PROVENANCE_LOG_FILENAME}")
    raw_provenance = read_provenance_log(ctl) if ctl is not None else []
    blinded_rows, prov_summary = blind_provenance_rows(raw_provenance)
    blinded_prov_relpath = f"{SEALED_SUBDIR}/{BLINDED_PROVENANCE_NAME}"
    blinded_jsonl_bytes = "".join(
        json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for r in blinded_rows
    ).encode("utf-8")
    blinded_prov_sha256 = _write_immutable_bytes(out / blinded_prov_relpath, blinded_jsonl_bytes)

    sealed_files.sort(key=lambda r: (r["source_kind"], r["doc_id"], r["sealed_relpath"]))
    merkle_root, bundle_sha256 = compute_evidence_bundle_sha256(
        sealed_files,
        registry_sha256=registry_sha256,
        blinded_provenance_sha256=blinded_prov_sha256,
    )

    manifest: dict[str, Any] = {
        "schema": SEALED_MANIFEST_SCHEMA,
        "sealed_at_utc": _utc_now_iso(),
        "evidence_bundle_sha256": bundle_sha256,
        "merkle_root_sha256": merkle_root,
        "registry_sealed_relpath": registry_sealed_relpath,
        "registry_sha256": registry_sha256,
        "blinded_provenance_relpath": blinded_prov_relpath,
        "blinded_provenance_sha256": blinded_prov_sha256,
        "provenance_summary": prov_summary,
        "sealed_files": sealed_files,
    }
    leaks = _find_blinding_leaks(manifest)
    if leaks:
        raise ValueError(f"Blinding sanitation failed on sealed evidence manifest: {leaks}")

    atomic_write_json(out / SEALED_MANIFEST_NAME, manifest)
    verify_sealed_evidence_bundle(out, raise_on_error=True)
    return manifest


def verify_sealed_evidence_bundle(bundle_dir: Path, *, raise_on_error: bool = False) -> dict[str, Any]:
    """Fail-closed cryptographic replay verifier for a sealed submission evidence bundle."""
    root = Path(bundle_dir).resolve()
    manifest_path = root / SEALED_MANIFEST_NAME
    issues: list[dict[str, Any]] = []

    def _fail(code: str, detail: str, **extra: Any) -> None:
        issues.append({"code": code, "detail": detail, **extra})

    if manifest_path.is_symlink() or (root / SEALED_SUBDIR).is_symlink():
        _fail("symlink_rejected", f"Symlink rejected for {SEALED_MANIFEST_NAME} or {SEALED_SUBDIR}/")
        report = {
            "ok": False,
            "verified_files": 0,
            "registered_doc_ids": [],
            "merkle_root_sha256": None,
            "evidence_bundle_sha256": None,
            "recomputed_bundle_sha256": None,
            "issues": issues,
        }
        if raise_on_error:
            raise ValueError(f"Sealed evidence bundle verification failed: {issues}")
        return report

    if not manifest_path.is_file():
        _fail("missing_manifest", f"Missing {SEALED_MANIFEST_NAME}")
        report = {
            "ok": False,
            "verified_files": 0,
            "registered_doc_ids": [],
            "merkle_root_sha256": None,
            "evidence_bundle_sha256": None,
            "recomputed_bundle_sha256": None,
            "issues": issues,
        }
        if raise_on_error:
            raise ValueError(f"Sealed evidence bundle verification failed: {issues}")
        return report

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _fail("invalid_manifest_json", str(exc))
        manifest = {}

    if not isinstance(manifest, dict) or manifest.get("schema") != SEALED_MANIFEST_SCHEMA:
        _fail("invalid_manifest_schema", f"Expected schema {SEALED_MANIFEST_SCHEMA!r}")

    leaks = _find_blinding_leaks(manifest)
    if leaks:
        _fail("blinding_leak_detected", "; ".join(leaks[:5]))

    sealed_files = manifest.get("sealed_files")
    if not isinstance(sealed_files, list):
        _fail("invalid_sealed_files", "Manifest field 'sealed_files' must be a list")
        sealed_files = []

    verified_records: list[dict[str, Any]] = []
    by_doc_id: dict[str, dict[str, Any]] = {}
    for idx, rec in enumerate(sealed_files):
        if not isinstance(rec, dict):
            _fail("invalid_sealed_record", f"Record[{idx}] is not a JSON object")
            continue
        doc_id = rec.get("doc_id")
        rel = rec.get("sealed_relpath")
        expected_sha = rec.get("sha256")
        expected_bytes = rec.get("bytes")
        citation = rec.get("citation")
        if not is_safe_doc_id(doc_id):
            _fail("invalid_doc_id", f"Unsafe doc_id at index {idx}: {doc_id!r}")
            continue
        if doc_id in by_doc_id:
            _fail("duplicate_doc_id", f"Duplicate sealed doc_id: {doc_id!r}", doc_id=doc_id)
            continue
        if citation not in {"page", "locator"}:
            _fail("invalid_citation_mode", f"Invalid citation mode for {doc_id!r}: {citation!r}", doc_id=doc_id)
            continue
        if not isinstance(expected_sha, str) or not _SHA256_RE.fullmatch(expected_sha):
            _fail("invalid_sha256", f"Invalid sha256 for {doc_id!r}", doc_id=doc_id)
            continue
        try:
            fp = _checked_sealed_path(root, str(rel))
        except ValueError as exc:
            _fail("missing_or_escaped_file", str(exc), doc_id=doc_id, sealed_relpath=rel)
            continue
        actual_bytes = fp.stat().st_size
        if actual_bytes == 0:
            _fail("empty_sealed_file", f"Sealed file is empty: {rel}", doc_id=doc_id, sealed_relpath=rel)
            continue
        actual_sha = sha256_file(fp)
        if actual_sha != expected_sha:
            _fail(
                "file_sha256_mismatch",
                f"SHA-256 mismatch for {doc_id!r} ({rel}): expected {expected_sha}, actual {actual_sha}",
                doc_id=doc_id,
                sealed_relpath=rel,
            )
            continue
        if isinstance(expected_bytes, int) and actual_bytes != expected_bytes:
            _fail(
                "file_size_mismatch",
                f"Byte size mismatch for {doc_id!r} ({rel}): expected {expected_bytes}, actual {actual_bytes}",
                doc_id=doc_id,
                sealed_relpath=rel,
            )
            continue
        verified_rec = {
            **rec,
            "sha256": actual_sha,
            "bytes": actual_bytes,
        }
        verified_records.append(verified_rec)
        by_doc_id[str(doc_id)] = verified_rec

    # Verify sealed registry.json integrity & prove every registered doc_id is addressable.
    actual_reg_sha: str | None = None
    reg_rel = manifest.get("registry_sealed_relpath")
    exp_reg_sha = manifest.get("registry_sha256")
    if reg_rel is not None:
        try:
            reg_fp = _checked_sealed_path(root, str(reg_rel))
            actual_reg_sha = sha256_file(reg_fp)
            if actual_reg_sha != exp_reg_sha:
                _fail("registry_sha256_mismatch", f"registry.json digest mismatch: expected {exp_reg_sha}, got {actual_reg_sha}")
            reg_doc = json.loads(reg_fp.read_text(encoding="utf-8"))
            reg_entries = reg_doc.get("entries", []) if isinstance(reg_doc, dict) else []
            for entry in reg_entries:
                if not isinstance(entry, dict):
                    _fail("invalid_registry_entry", "Malformed entry in sealed registry.json")
                    continue
                did = str(entry.get("doc_id") or "")
                if did not in by_doc_id:
                    _fail("unaddressable_registered_doc_id", f"Registered doc_id {did!r} missing from sealed_files", doc_id=did)
                elif by_doc_id[did]["sha256"] != entry.get("sha256"):
                    _fail("registry_file_digest_conflict", f"Registered doc_id {did!r} sha256 conflicts with sealed copy", doc_id=did)
        except (ValueError, OSError) as exc:
            _fail("registry_verification_failed", str(exc))
    elif exp_reg_sha is not None:
        _fail("registry_metadata_inconsistent", "registry_sha256 present without registry_sealed_relpath")

    # Verify blinded provenance JSONL integrity and blinding.
    actual_prov_sha: str | None = None
    prov_rel = manifest.get("blinded_provenance_relpath")
    exp_prov_sha = manifest.get("blinded_provenance_sha256")
    if prov_rel is not None:
        try:
            prov_fp = _checked_sealed_path(root, str(prov_rel))
            actual_prov_sha = sha256_file(prov_fp)
            if actual_prov_sha != exp_prov_sha:
                _fail(
                    "provenance_sha256_mismatch",
                    f"Blinded provenance digest mismatch: expected {exp_prov_sha}, got {actual_prov_sha}",
                )
            for lno, line in enumerate(prov_fp.read_text(encoding="utf-8").splitlines(), start=1):
                if not line.strip():
                    continue
                prow = json.loads(line)
                if not isinstance(prow, dict):
                    _fail("invalid_provenance_line", f"Line {lno} is not a JSON object")
                    continue
                if str(prow.get("method") or "").upper() == "CONNECT":
                    _fail("connect_leak_in_blinded_provenance", f"Line {lno} exposes CONNECT tunnel metadata")
                row_leaks = _find_blinding_leaks(prow, f"provenance[{lno}]")
                if row_leaks:
                    _fail("provenance_blinding_leak", "; ".join(row_leaks[:3]))
        except (ValueError, OSError) as exc:
            _fail("provenance_verification_failed", str(exc))
    elif exp_prov_sha is not None:
        _fail("provenance_metadata_inconsistent", "blinded_provenance_sha256 present without blinded_provenance_relpath")

    # Recompute Merkle root & evidence_bundle_sha256 from verified on-disk file digests.
    recomputed_merkle, recomputed_bundle = compute_evidence_bundle_sha256(
        verified_records,
        registry_sha256=actual_reg_sha,
        blinded_provenance_sha256=actual_prov_sha,
    )
    if manifest.get("merkle_root_sha256") != recomputed_merkle:
        _fail(
            "merkle_root_mismatch",
            f"Merkle root mismatch: manifest={manifest.get('merkle_root_sha256')}, recomputed={recomputed_merkle}",
        )
    if manifest.get("evidence_bundle_sha256") != recomputed_bundle:
        _fail(
            "bundle_sha256_mismatch",
            f"Bundle SHA-256 mismatch: manifest={manifest.get('evidence_bundle_sha256')}, recomputed={recomputed_bundle}",
        )

    report = {
        "ok": len(issues) == 0,
        "verified_files": len(verified_records),
        "registered_doc_ids": sorted(by_doc_id),
        "merkle_root_sha256": manifest.get("merkle_root_sha256"),
        "recomputed_merkle_root_sha256": recomputed_merkle,
        "evidence_bundle_sha256": manifest.get("evidence_bundle_sha256"),
        "recomputed_bundle_sha256": recomputed_bundle,
        "issues": issues,
    }
    if raise_on_error and issues:
        raise ValueError(f"Sealed evidence bundle verification failed: {issues}")
    return report


__all__ = [
    "BLINDED_PROVENANCE_NAME",
    "SEALED_MANIFEST_NAME",
    "SEALED_MANIFEST_SCHEMA",
    "SEALED_SUBDIR",
    "blind_provenance_rows",
    "compute_evidence_bundle_sha256",
    "compute_merkle_root",
    "is_safe_doc_id",
    "seal_submission_evidence",
    "verify_sealed_evidence_bundle",
]

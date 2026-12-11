"""Exact local admission and official Process evidence selection."""
from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timezone
from pathlib import Path

from tools.dataset_checks.references import QA_KINDS, REFERENCE_TYPES, UUID, VERSION, nested_references, reference_body, reference_rows

from .schemas import KIND_TO_CATEGORY
from .store import TidasStore


def _target(ref: dict) -> tuple[str | None, str, str]:
    kind = REFERENCE_TYPES.get(str(ref.get("@type") or "").strip().casefold())
    return kind, str(ref.get("@refObjectId") or "").strip().lower(), str(ref.get("@version") or "").strip()


def _short_description(ref: dict) -> str | None:
    value = ref.get("common:shortDescription")
    if isinstance(value, list):
        value = next((entry for entry in value if isinstance(entry, dict) and entry.get("#text")), None)
    return value.get("#text") if isinstance(value, dict) else value if isinstance(value, str) else None


class OfflineReferences:
    def __init__(self, store: TidasStore, candidate: dict, supplied: Path | None):
        self.store, self.candidate = store, candidate
        self.candidate_key, _ = reference_body(candidate)
        self.documents: dict[tuple[str, str, str], dict] = {}
        if supplied:
            for row in reference_rows(supplied):
                envelope = row.get("data") if isinstance(row, dict) else None
                if isinstance(envelope, dict) and isinstance(envelope.get("content"), dict):
                    row = envelope["content"]
                key, body = reference_body(row)
                if not key or not body:
                    raise ValueError("reference-documents must contain exact canonical TIDAS datasets")
                if key in self.documents and self.documents[key] != body:
                    raise ValueError(f"Conflicting supplied reference documents for {key}")
                self.documents[key] = body
        self._resolved: dict[tuple[str, str, str], dict | None] = {}

    def _read(self, key: tuple[str, str, str]) -> dict | None:
        if key == self.candidate_key:
            return self.candidate
        if key not in self._resolved:
            try:
                stored = self.store.get(*key)
            except KeyError:
                stored = None
            provided = self.documents.get(key)
            if stored is not None and provided is not None and stored != provided:
                raise ValueError(f"Supplied reference differs from the local snapshot for {key}")
            self._resolved[key] = stored if stored is not None else provided
        return self._resolved[key]

    def process_documents(self) -> list[dict]:
        """Follow exact Flow → FlowProperty → UnitGroup dependencies for official local QA."""
        docs = dict(self.documents)
        queue = deque(_target(ref) for _, ref in nested_references(self.candidate))
        seen = set()
        while queue:
            key = queue.popleft()
            kind, uid, version = key
            if kind not in QA_KINDS or not UUID.fullmatch(uid) or not VERSION.fullmatch(version) or key in seen:
                continue
            seen.add(key)
            body = self._read(key)
            if body is not None:
                docs[key] = body
                queue.extend(_target(ref) for _, ref in nested_references(body))
        return list(docs.values())

    def audit(self) -> dict:
        checks, blockers = [], []
        for path, ref in nested_references(self.candidate):
            kind, uid, version = _target(ref)
            table = KIND_TO_CATEGORY.get(kind)
            exact = None
            latest = None
            if not kind or not UUID.fullmatch(uid):
                status = "unsupported_type"
            elif not VERSION.fullmatch(version):
                status = "version_missing" if not version else "missing_version"
            else:
                exact = self._read((kind, uid, version))
                latest = self.store.latest_version(kind, uid)
                latest = max((known for known in [latest, *(key[2] for key in self.documents if key[:2] == (kind, uid)),
                              version if exact is not None else None] if known is not None), default=None)
                status = "ok" if exact is not None else "missing_version" if latest else "missing_dataset"
            subject = f"{table or 'unknown'}:{uid}@{version or '?'}"
            message = f"Exact local reference resolved: {subject}." if status == "ok" else f"Local reference {status}: {subject}."
            check = {"row_index": 0, "role": "reference", "path": path, "table": table,
                     "type": ref.get("@type"), "id": uid, "version": version or None,
                     "exact_version": version if exact is not None else None, "latest_version": latest,
                     "exact_source_url": None, "latest_source_url": None,
                     "short_description": _short_description(ref), "status": status, "message": message}
            checks.append(check)
            if status != "ok":
                blockers.append({**{key: check[key] for key in (
                    "row_index", "role", "path", "table", "id", "version", "latest_version", "message",
                )}, "code": status, "severity": "error"})
        return {"status": "failed" if blockers else "passed", "rootPolicy": "candidate",
                "blockers": blockers, "checks": checks, "observedAt": datetime.now(timezone.utc).isoformat(),
                "counts": {"rows": 1, "references": len(checks), "checked": len(checks), "blockers": len(blockers),
                           "by_status": dict(Counter(check["status"] for check in checks)),
                           "by_table": dict(Counter(check["table"] for check in checks if check["table"]))}}

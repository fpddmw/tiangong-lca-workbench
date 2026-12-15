"""Local work orders. The intake envelope is coordinator-only, never a prompt.

Adapted from workbench-five-actions (2e90b6d): capture the raw request, cap
delivery, bind the exact references and make retries depend on the request.
There is deliberately no publishing operation here.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any
from uuid import UUID


def digest(data: Any) -> str:
    return hashlib.sha256(
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def document_sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


PRIMARY = {"目标产品": "Output", "主产品候选": "Output", "处置对象": "Input"}
ROLES = {**PRIMARY, "待核实联产品": "Output", "待核实回收产品": "Output"}


def make_order(
    raw: dict | str, *, delivery: str = "report", materials: dict[str, str] | None = None, period: str = ""
) -> dict:
    if delivery not in {"report", "candidate"}:
        raise ValueError("Only reports and offline candidates are permitted")
    if not isinstance(raw, (dict, str)) or not raw or (isinstance(raw, str) and not raw.strip()):
        raise ValueError("Empty work order")
    materials = materials or {}
    if any(not k or not re.fullmatch("[0-9a-f]{64}", v) for k, v in materials.items()):
        raise ValueError("Supply the SHA-256 of each input")
    row = raw if isinstance(raw, dict) else {}
    items = row.get("目标流明细", [])
    if isinstance(items, str):
        items = json.loads(items)
    if not isinstance(items, list) or (row and "目标流明细" in row and not items):
        raise ValueError("Expected a non-empty target list for v5")
    if str(row.get("下一步操作", "")).startswith("无需新建") or row.get("状态", "ACTIVE") != "ACTIVE":
        raise ValueError("Intake accepts execution records, not routing or review tables")
    targets = []
    seen = set()
    for item in items:
        role, direction = item["角色"], item["方向"]
        if role not in ROLES or direction != ROLES[role]:
            raise ValueError(f"Inconsistent role or direction: {role} / {direction}")
        uuid, ver = str(UUID(item["uuid"])), item["version"]
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{3}", ver):
            raise ValueError("Missing or invalid flow version")
        if not item["单位"] or item["单位"] != item.get("天工参考单位", item["单位"]):
            raise ValueError("Reference unit mismatch")
        key = f"flow/{uuid}@{ver}"
        if (key, direction) in seen:
            raise ValueError("Duplicate obligation")
        seen.add((key, direction))
        targets.append(
            dict(
                flow=key,
                direction=direction,
                product=item["产品"],
                unit=item["单位"],
                role=role,
                primary=role in PRIMARY,
                obligation="supply" if role in PRIMARY else "investigate",
            )
        )
    if targets and sum(t["primary"] for t in targets) != 1:
        raise ValueError("Ambiguous primary role")
    order = {
        "schema": "lci-bench.order.v1",
        "raw": raw,
        "delivery": delivery,
        "materials": materials,
        "period": period,
        "targets": targets,
        "geography": row.get("地理代码", ""),
        "task_id": row.get("task_id", ""),
    }
    return {**order, "request_digest": digest(order)}


def public_instructions(meta: dict) -> str:
    """Use the same neutral receipt format in every author workspace."""
    if meta.get("delivery") not in {"report", "candidate"} or not re.fullmatch(
        "[0-9a-f]{64}", meta.get("request_digest", "")
    ):
        raise ValueError("Invalid public commissioning metadata")
    if meta["delivery"] == "report":
        instruction = "Submit a report only. Do not stage or commit datasets."
    else:
        instruction = (
            "Submit supported offline candidates via `.venv/bin/lci-ws` (`stage`, `validate`, `commit`) "
            "and report any justified no-change decisions. "
            "For each changed process exchange, list its source references in the top-level "
            "`exchange_anchors` array of `submission_manifest.json` (`process_key`, `exchange_id`, "
            "`source_uuid`, `source_version`, `source_relpath` inside the workspace, and `source_sha256`)."
        )
    return (
        f"{instruction} Never write to a remote database. The work order delivery mode takes precedence over "
        "generic commit tips. Register local evidence files in `evidence/registry.json` via "
        "`.venv/bin/lci-ws evidence register` (or `fetch`) and check digests with `.venv/bin/lci-ws evidence verify`. "
        "Write `report.md` with evidence, limits and outcomes (any readable calculation or documentation format is fine). "
        "Write `submission_manifest.json` using schema `lci-bench.submission-manifest.v2` with one `targets` entry "
        "per requested use giving `target_id`, `action` (`supply`, `reuse`, `limited`, `decline` or `report`), "
        "`reason`, `limitations` (non-empty when `action` is `limited`), `entity_keys` (exact `<kind>/<uuid>@<XX.XX.XXX>`), "
        "and `evidence_anchors` with registered `doc_id` (use `page` for paginated documents, or a precise `locator` "
        "such as sheet/cell, row/column, or record key/field for structured files). "
        "For requested numbers use `quantities` keyed by field with `value` and `unit`. "
        f"Include `handoff.json` with `request_digest` `{meta['request_digest']}`, `summary`, `status` "
        "(`ready`, `blocked`, `no_public_data` or `technical_failure`), `no_change` (boolean; set `true` on a supported "
        "candidate decision without changes) and a `friction` list. "
        "For `no_public_data` include non-empty `search_evidence` entries with `source`, `query` and `outcome`; "
        "record `technical_failure` rather than `no_public_data` if retrieval or parsing failed."
    )


def checked_path(root: Path, relative: str) -> Path:
    if not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("Expected an in-scope relative path")
    source = root / relative
    if not source.resolve().is_relative_to(root.resolve()) or not source.is_file():
        raise ValueError("Missing or out-of-scope local evidence")
    return source


def collect_local(order: dict, folder: Path, *, actual_candidates: dict[str, str]) -> dict:
    """Receipt only. Never equate a successful delivery with scientific validity."""
    signature = order.get("request_digest")
    if signature != digest({k: v for k, v in order.items() if k != "request_digest"}):
        raise ValueError("Modified request")
    if not isinstance(actual_candidates, dict) or any(
        not k or not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v)
        for k, v in actual_candidates.items()
    ):
        raise ValueError("Expected a map of observed keys to content hashes")
    report = checked_path(folder, "report.md")
    note = json.loads(checked_path(folder, "handoff.json").read_text(encoding="utf-8"))
    if not isinstance(note, dict) or note.get("request_digest") != signature:
        raise ValueError("Stale handoff")
    friction = note.get("friction", [])
    if not isinstance(friction, list) or not all(isinstance(f, str) for f in friction):
        raise ValueError("Invalid friction")
    if (
        not report.read_text().strip()
        or not isinstance(note.get("summary"), str)
        or not note["summary"].strip()
    ):
        raise ValueError("A report and a summary are required")
    if order["delivery"] == "report" and actual_candidates:
        raise ValueError("Report-only order has changes")
    state = note.get("status")
    if actual_candidates and (state != "ready" or note.get("no_change") is True):
        raise ValueError("Declared non-delivery conflicts with observed changes")
    if state == "ready":
        if order["delivery"] == "candidate" and not actual_candidates:
            if note.get("no_change") is not True:
                raise ValueError("Missing requested candidate or explicit no-change statement")
            result = "no_change_declared"
        else:
            result = "reported" if order["delivery"] == "report" else "candidate_received"
    elif state in {"blocked", "no_public_data", "technical_failure"}:
        searches = note.get("search_evidence")
        if state == "no_public_data" and (
            not isinstance(searches, list)
            or not searches
            or any(
                not isinstance(item, dict)
                or not all(
                    isinstance(item.get(k), str) and item[k].strip() for k in ("source", "query", "outcome")
                )
                for item in searches
            )
        ):
            raise ValueError("A missing file or a technical timeout is not a negative search")
        result = state
    else:
        raise ValueError("Invalid handoff status")
    return {
        "request_digest": signature,
        "report_sha256": document_sha256(report),
        "handoff_sha256": digest(note),
        "outcome": result,
        "friction": friction,
        "search_evidence": [
            {k: item[k] for k in ("source", "query", "outcome")} for item in note["search_evidence"]
        ]
        if state == "no_public_data"
        else [],
        "observed": sorted(actual_candidates),
        "candidate_sha256": digest(actual_candidates),
        "science": "pending",
    }


def receipt_matches(receipt: dict, order: dict, folder: Path, *, actual_candidates: dict[str, str]) -> bool:
    try:
        current = collect_local(order, folder, actual_candidates=actual_candidates)
    except (ValueError, OSError, KeyError, TypeError):
        return False
    return (
        current["outcome"] in {"reported", "candidate_received", "no_change_declared"} and receipt == current
    )

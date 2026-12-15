"""Phase 0 clean intake: quarantine supplemented materials and restore authentic raw v5 commissions.

This module is strictly read-only with respect to ``runs/workbench_delivery_20261213/`` and
``datasets/_shared_snapshots/``. It never duplicates heavy binaries, never embeds personal
filesystem paths, and enforces strict author-workspace isolation against prior supplemented
literature, static ``DOC-*`` catalogs, and superseded dev-reference artifacts.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import csv
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from typing import Any
from uuid import UUID

from .checks.flow_registry import flow_redline, load_flow_guardrails, protected_families
from .use_checks import model_edges, ports
from .work_orders import digest, document_sha256

REPO_ROOT = Path(__file__).resolve().parents[1]

RAW_COMMISSION_SCHEMA = "lci-bench.raw-commission.v2"
QUARANTINE_MANIFEST_SCHEMA = "lci-bench.quarantine-manifest.v2"
SUPPLEMENTED_SIGNATURES_SCHEMA = "lci-bench.supplemented-signatures.v2"
ISOLATION_CHECK_SCHEMA = "lci-bench.workspace-isolation-check.v2"
RESTORED_SUMMARY_SCHEMA = "lci-bench.phase0-restored-summary.v2"
CLEANUP_REPORT_SCHEMA = "lci-bench.phase0-input-cleanup-report.v2"

DEFAULT_V5_REL_PATH = Path("../tiangong-lca-workbench/workspace/inbox/v5/process_tasks_v5.csv")
DEFAULT_SNAPSHOT_REL_PATH = Path("datasets/_shared_snapshots/d_full_20261130_readonly")
DEFAULT_WORKBENCH_DELIVERY_REL_PATH = Path("runs/workbench_delivery_20261213")
DEFAULT_PHASE0_OUT_REL_PATH = Path("runs/benchmark_v2/phase0")
DEFAULT_QUARANTINE_OUT_REL_PATH = Path("runs/benchmark_v2/dev_eval_reference")

RAW_V5_COLUMNS: tuple[str, ...] = (
    "task_id",
    "地理代码",
    "生产活动英文名",
    "技术路线",
    "建模类型",
    "目标产品",
    "处置对象",
    "待核实联产品",
    "待核实能源回收",
    "已有Process_UUID列表",
    "系统边界要求",
    "优先级",
    "下一步操作",
    "天工_Flow_UUID",
    "目标流明细",
    "任务说明",
)

PRIMARY_ROLES: dict[str, str] = {
    "目标产品": "Output",
    "主产品候选": "Output",
    "处置对象": "Input",
}
ALL_ROLES: dict[str, str] = {
    **PRIMARY_ROLES,
    "待核实联产品": "Output",
    "待核实回收产品": "Output",
}

FLOW_VERSION_RE = re.compile(r"^\d{2}\.\d{2}\.\d{3}$")
SHA256_HEX_RE = re.compile(r"\b[0-9a-f]{64}\b", re.IGNORECASE)
DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
PERSONAL_PATH_RE = re.compile(r"/(?:Users|home)/[^\s\"'<>`\]\\]+")
ZENODO_RECORD_RE = re.compile(r"zenodo\.org/records/(\d+)", re.IGNORECASE)

# Canonical supplemented source codes from the prior workbench_delivery_20261213 run.
CANONICAL_SUPPLEMENTED_SOURCE_CODES: tuple[str, ...] = (
    "CARROT",
    "CITRUS",
    "DAIRY",
    "DMC",
    "EPVC",
    "FILMPP",
    "H2DEL",
    "HEAT",
    "HOU",
    "LUBRICANT",
    "MEMBRANE",
    "OKARA",
    "OLIVE",
    "POTASH",
    "PVCSTD",
    "RAIN",
    "ROAD",
    "SILCHAIN",
    "SILWATER",
    "SODA",
    "SOFTDTU",
    "STEAM",
    "SUBLIME",
    "TAILGD",
    "TEASH",
    "UREA",
    "USLCI",
    "VRFB",
    "WIND2",
)

# Exact prior development exposure seeds from scripts/index_workbench.py (56 active v5 tasks).
PRIOR_DEV_ACT_PREFIXES: tuple[str, ...] = (
    "ACT-1da91e3",
    "ACT-b128b98",
    "ACT-404767c",
    "ACT-1433a11",
    "ACT-d35d306",
    "ACT-b187ade",
    "ACT-cf1330f",
    "ACT-011aead3",
)
PRIOR_DEV_ACTIVITY_PREFIXES: tuple[str, ...] = (
    "potato production",
    "apple production",
)
PRIOR_DEV_DEMO_MODEL_PREFIX = "lifecyclemodel/648b9225"

# Canonical signatures for CASE-001..006 development cases so any v5 commission
# touching their reference products, target processes, or modeling routes is quarantined.
CANONICAL_CASE_DEV_SIGNATURES: dict[str, dict[str, tuple[str, ...]]] = {
    "CASE-001": {
        "task_ids": (),
        "reference_flows": (
            "flow/a4be0b17-8763-439c-a818-30b9b4afeed3@01.01.000",
        ),
        "process_uuids": (
            "584dbd8e-0f90-46e4-990e-cbaf3832c231",
            "9388e829-6ab4-4c2b-9570-06ee15dfd169",
            "26fd39e3-d284-4d1b-b2fe-0cc30ca6379d",
            "5b6e35f6-8500-4ea7-a4b9-6ffa12042d91",
            "968e96b7-d332-47ff-93c5-3d6ecea95bdb",
        ),
        "activity_prefixes": ("cement production",),
    },
    "CASE-002": {
        "task_ids": (),
        "reference_flows": (),
        "process_uuids": (),
        "activity_prefixes": (),
    },
    "CASE-003": {
        "task_ids": (
            "ACT-1da91e3c067f2e084fd78574",
            "ACT-b128b988ee88c53c18a8568a",
        ),
        "reference_flows": (
            "flow/440c4933-3fcb-4750-a8da-7d7841152eb1@01.01.000",
            "flow/eb53c69e-ff4b-47f4-b8b3-879d82e2f9bb@01.01.002",
        ),
        "process_uuids": (
            "6c2f6799-c49f-45c9-a555-b7835f8be88b",
        ),
        "activity_prefixes": ("lithium carbonate production",),
    },
    "CASE-004": {
        "task_ids": (),
        "reference_flows": (
            "flow/adb275a4-36a5-4ba9-9a25-ef82ed3f110a@01.01.000",
        ),
        "process_uuids": (
            "7809411f-6555-4c64-bb58-be86813736d4",
            "7f673a16-5901-4834-bb69-207bbb20a67c",
        ),
        "activity_prefixes": (),
    },
    "CASE-005": {
        "task_ids": (),
        "reference_flows": (),
        "process_uuids": (),
        "activity_prefixes": (),
    },
    "CASE-006": {
        "task_ids": (),
        "reference_flows": (
            "flow/c7f67004-3465-425f-9a00-d92e0fa77f19@01.00.000",
            "flow/5ec72013-512e-4bb6-a5e6-648551f35d9d@01.01.000",
        ),
        "process_uuids": (
            "36e70cf6-bb37-4514-b65c-9e76eaa64a87",
            "c67aed1d-6090-4d24-9507-1e1c1d361a44",
        ),
        "activity_prefixes": ("fibre production, cotton, organic, ginning",),
    },
}

FORBIDDEN_WORKSPACE_PATH_MARKERS: tuple[str, ...] = (
    "runs/workbench_delivery_20261213",
    "workbench_delivery_20261213/sources",
    "dev_eval_reference",
    "originals/DOC-",
    "private_eval/",
    ".bench_control/",
    "ef31-effective-protected-uuid-families.csv.gz",
)

FORBIDDEN_RAW_COMMISSION_KEYS: frozenset[str] = frozenset(
    {
        "materials",
        "evidence_files",
        "evidence_index",
        "supplemented_sources",
        "dois",
        "urls",
        "search_terms",
        "answer_hints",
        "expected_answer",
        "reference_solution",
    }
)

TEXT_SCAN_SUFFIXES: frozenset[str] = frozenset(
    {
        ".json",
        ".jsonl",
        ".md",
        ".txt",
        ".csv",
        ".tsv",
        ".yaml",
        ".yml",
        ".toml",
        ".xml",
        ".html",
        ".cfg",
        ".ini",
    }
)


def sanitize_repo_path(path: Path, repo_root: Path = REPO_ROOT) -> str:
    """Return a clean repo-relative POSIX path that never exposes personal home directories."""
    rel = os.path.relpath(path.resolve(), repo_root.resolve()).replace(os.sep, "/")
    if PERSONAL_PATH_RE.search(rel):
        return path.name
    return rel


def find_personal_path_leaks(obj: Any, *, _prefix: str = "") -> list[str]:
    """Recursively scan nested Python data structures for personal home-directory paths."""
    leaks: list[str] = []
    if isinstance(obj, str):
        for match in PERSONAL_PATH_RE.findall(obj):
            loc = f"{_prefix}: " if _prefix else ""
            leaks.append(f"{loc}{match}")
    elif isinstance(obj, dict):
        for key, value in obj.items():
            key_str = str(key)
            if PERSONAL_PATH_RE.search(key_str):
                leaks.append(f"{_prefix}.{key_str}" if _prefix else key_str)
            child_prefix = f"{_prefix}.{key_str}" if _prefix else key_str
            leaks.extend(find_personal_path_leaks(value, _prefix=child_prefix))
    elif isinstance(obj, (list, tuple, set)):
        for idx, item in enumerate(obj):
            child_prefix = f"{_prefix}[{idx}]"
            leaks.extend(find_personal_path_leaks(item, _prefix=child_prefix))
    return leaks


def _read_csv_strict(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        headers = list(reader.fieldnames or [])
        if not headers or len(headers) != len(set(headers)):
            raise ValueError(f"Missing or duplicate CSV headers in {path.name}")
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise ValueError(f"Inconsistent CSV column width in {path.name}")
        return headers, rows


def _normalize_activity_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def _extract_doi_tokens(text: str) -> list[str]:
    found: set[str] = set()
    for token in DOI_RE.findall(text or ""):
        cleaned = token.rstrip(".,;)\"'`]>")
        if cleaned:
            found.add(cleaned)
    return sorted(found)


def _derive_zenodo_dois(urls: set[str]) -> list[str]:
    dois: set[str] = set()
    for url in urls:
        match = ZENODO_RECORD_RE.search(url)
        if match:
            dois.add(f"10.5281/zenodo.{match.group(1)}")
    return sorted(dois)


def _open_frozen_sqlite(sqlite_path: Path) -> sqlite3.Connection:
    wal_path = Path(f"{sqlite_path}-wal")
    if wal_path.is_file() and wal_path.stat().st_size > 0:
        raise ValueError(f"Expected checkpointed read-only snapshot without WAL: {sqlite_path.name}")
    return sqlite3.connect(sqlite_path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def parse_raw_v5_csv(v5_csv: Path) -> list[dict[str, str]]:
    """Parse raw ``process_tasks_v5.csv`` preserving all 16 original columns verbatim."""
    headers, rows = _read_csv_strict(v5_csv)
    if tuple(headers) != RAW_V5_COLUMNS:
        raise ValueError(
            f"Unexpected v5 CSV columns: expected {RAW_V5_COLUMNS!r}, got {tuple(headers)!r}"
        )
    seen_ids: set[str] = set()
    for row in rows:
        tid = row["task_id"].strip()
        if not tid or tid in seen_ids:
            raise ValueError(f"Missing or duplicate task_id in v5 CSV: {tid!r}")
        seen_ids.add(tid)
    return rows


def build_raw_commission(row: dict[str, str]) -> dict[str, Any]:
    """Construct a pure ``lci-bench.raw-commission.v2`` object from one verbatim v5 CSV row.

    Contains ONLY authentic original commissioning fields and ``attached_materials: []``.
    Computes ``raw_request_digest`` strictly over the authentic raw commission fields so it is
    completely independent of any supplemented literature or external bibliography locks.
    """
    missing_cols = [col for col in RAW_V5_COLUMNS if col not in row]
    if missing_cols:
        raise ValueError(f"Missing required raw v5 columns: {missing_cols}")

    raw_row = {col: str(row[col]) for col in RAW_V5_COLUMNS}
    next_action = raw_row["下一步操作"].strip()
    if next_action.startswith("无需新建"):
        raise ValueError(f"Raw v5 intake expects active execution rows, got {next_action!r}")

    raw_items = json.loads(raw_row["目标流明细"])
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError(f"Expected non-empty 目标流明细 list for {raw_row['task_id']}")

    targets: list[dict[str, Any]] = []
    seen_targets: set[tuple[str, str]] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError(f"Invalid target entry in {raw_row['task_id']}")
        role = str(item["角色"])
        direction = str(item["方向"])
        if role not in ALL_ROLES or direction != ALL_ROLES[role]:
            raise ValueError(f"Inconsistent role/direction in {raw_row['task_id']}: {role}/{direction}")
        uid = str(UUID(str(item["uuid"]))).lower()
        version = str(item["version"])
        if not FLOW_VERSION_RE.fullmatch(version):
            raise ValueError(f"Invalid target flow version in {raw_row['task_id']}: {version!r}")
        unit = str(item["单位"])
        ref_unit = str(item.get("天工参考单位", unit))
        if not unit or unit != ref_unit:
            raise ValueError(f"Target reference unit mismatch in {raw_row['task_id']}: {unit!r} != {ref_unit!r}")
        flow_key = f"flow/{uid}@{version}"
        if (flow_key, direction) in seen_targets:
            raise ValueError(f"Duplicate target obligation in {raw_row['task_id']}: {(flow_key, direction)}")
        seen_targets.add((flow_key, direction))
        is_primary = role in PRIMARY_ROLES
        targets.append(
            {
                "uuid": uid,
                "version": version,
                "flow_key": flow_key,
                "产品": str(item["产品"]),
                "单位": unit,
                "天工流名称": str(item["天工流名称"]),
                "属性": str(item["属性"]),
                "方向": direction,
                "角色": role,
                "primary": is_primary,
                "obligation": "supply" if is_primary else "investigate",
            }
        )

    if sum(1 for target in targets if target["primary"]) != 1:
        raise ValueError(f"Expected exactly 1 primary target for {raw_row['task_id']}")

    existing_process_uuids = [
        token.strip() for token in raw_row["已有Process_UUID列表"].split(";") if token.strip()
    ]
    tiangong_flow_uuids = [
        token.strip() for token in raw_row["天工_Flow_UUID"].split(";") if token.strip()
    ]

    commission_body: dict[str, Any] = {
        "schema": RAW_COMMISSION_SCHEMA,
        "task_id": raw_row["task_id"],
        "geography": raw_row["地理代码"],
        "activity_name_en": raw_row["生产活动英文名"],
        "technology_route": raw_row["技术路线"],
        "modeling_type": raw_row["建模类型"],
        "target_product": raw_row["目标产品"],
        "waste_treatment_object": raw_row["处置对象"],
        "coproducts_to_verify": raw_row["待核实联产品"],
        "energy_recovery_to_verify": raw_row["待核实能源回收"],
        "existing_process_uuids": existing_process_uuids,
        "system_boundary_requirement": raw_row["系统边界要求"],
        "priority": raw_row["优先级"],
        "next_action": next_action,
        "tiangong_flow_uuids": tiangong_flow_uuids,
        "targets": targets,
        "original_notes": raw_row["任务说明"],
        "attached_materials": [],
        "raw_row": raw_row,
    }
    raw_request_digest = digest(commission_body)
    return {**commission_body, "raw_request_digest": raw_request_digest}


def verify_raw_commission_digest(commission: dict[str, Any]) -> bool:
    """Verify schema purity, absence of supplemented fields, and authentic digest match."""
    if not isinstance(commission, dict):
        return False
    if commission.get("schema") != RAW_COMMISSION_SCHEMA:
        return False
    if commission.get("attached_materials") != []:
        return False
    if any(key in commission for key in FORBIDDEN_RAW_COMMISSION_KEYS):
        return False
    raw_row = commission.get("raw_row")
    if (
        not isinstance(raw_row, dict)
        or set(raw_row.keys()) != set(RAW_V5_COLUMNS)
        or not all(isinstance(v, str) for v in raw_row.values())
    ):
        return False
    expected = digest({k: v for k, v in commission.items() if k != "raw_request_digest"})
    return commission.get("raw_request_digest") == expected


def load_snapshot_index(snapshot_dir: Path) -> dict[str, Any]:
    """Read exact flow keys and prior demo lifecycle-model links from a frozen SQLite snapshot."""
    sqlite_path = snapshot_dir / "lci_store.sqlite"
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"Frozen SQLite snapshot not found: {sqlite_path.name}")

    base_manifest = snapshot_dir / "BASE_MANIFEST.json"
    base_manifest_sha256 = document_sha256(base_manifest) if base_manifest.is_file() else ""

    conn = _open_frozen_sqlite(sqlite_path)
    try:
        flow_keys = {k for (k,) in conn.execute("SELECT key FROM entities WHERE kind='flow'")}
        flow_uuids_versions: dict[str, list[str]] = defaultdict(list)
        for fk in flow_keys:
            body = fk.removeprefix("flow/")
            uid, _, ver = body.partition("@")
            if uid and ver:
                flow_uuids_versions[uid.lower()].append(ver)
        for uid in flow_uuids_versions:
            flow_uuids_versions[uid].sort()

        qrefs: dict[tuple[str, str], set[str]] = defaultdict(set)
        users: dict[str, set[str]] = defaultdict(set)
        for key, payload_json in conn.execute(
            "SELECT key, payload_json FROM payloads WHERE key LIKE 'process/%'"
        ):
            doc = json.loads(payload_json)
            for port in ports(doc):
                flow, direction = port["flow"], port["direction"]
                if not flow or not port["positive"]:
                    continue
                if port["reference"]:
                    qrefs[(flow, direction)].add(key)
                if direction == "Input" and not port["reference"]:
                    users[flow].add(key)

        demo_model_output_flows: set[str] = set()
        for key, payload_json in conn.execute(
            "SELECT key, payload_json FROM payloads WHERE key LIKE 'lifecyclemodel/%'"
        ):
            if not key.startswith(PRIOR_DEV_DEMO_MODEL_PREFIX):
                continue
            for edge in model_edges(json.loads(payload_json)):
                flow = edge["flow"]
                upstream = edge["upstream"]
                downstream = edge["downstream"]
                if (
                    flow
                    and edge["input_flow"] == flow
                    and upstream in qrefs[(flow, "Output")]
                    and downstream in users[flow]
                    and upstream.split("@")[0] != downstream.split("@")[0]
                ):
                    demo_model_output_flows.add(flow)
    finally:
        conn.close()

    return {
        "flow_keys": flow_keys,
        "flow_uuids_versions": dict(flow_uuids_versions),
        "demo_model_output_flows": demo_model_output_flows,
        "base_manifest_sha256": base_manifest_sha256,
    }


def screen_raw_commission(
    commission: dict[str, Any],
    protected: frozenset[tuple[str, str]],
    guardrails: dict[str, Any],
) -> list[str]:
    """Apply deterministic host-only screening flags matching scripts/index_workbench.py."""
    flags: set[str] = set()
    title = str(commission.get("activity_name_en") or "").strip()
    if re.search(r"^nutrient supply from\b", title, re.IGNORECASE):
        flags.add("nutrient_supply_proxy")
    targets = commission.get("targets", [])
    if len({target["方向"] for target in targets}) > 1:
        flags.add("mixed_input_output")
    for target in targets:
        uid = str(target["uuid"]).lower()
        version = str(target["version"])
        if version.startswith("00."):
            flags.add("legacy_v00_target_ref")
        if ("flow", uid) in protected:
            flags.add("ef31_target_ref")
        if problem := flow_redline(uid, version, guardrails):
            flags.add(problem)
    return sorted(flags)


def load_prior_v5_nominations(workbench_delivery_dir: Path) -> dict[str, dict[str, str]]:
    """Load the 15 prior v5 nominations keyed by task_id from dataset/nominations.csv."""
    nominations_csv = workbench_delivery_dir / "dataset/nominations.csv"
    if not nominations_csv.is_file():
        return {}
    _, rows = _read_csv_strict(nominations_csv)
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        if row.get("origin") == "v5" and row.get("request_key"):
            result[row["request_key"].strip()] = {
                "nomination_id": row["id"].strip(),
                "title": row["title"].strip(),
                "category": row["category"].strip(),
                "family": row["family"].strip(),
                "originals_bound": row["originals"].strip(),
            }
    return result


def inventory_and_quarantine_delivery(
    workbench_delivery_dir: Path,
    *,
    repo_root: Path = REPO_ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Inventory supplemented artifacts in ``runs/workbench_delivery_20261213/`` (read-only).

    Returns ``(quarantine_manifest, supplemented_signatures)`` without mutating or copying any
    files under ``workbench_delivery_dir``.
    """
    if not workbench_delivery_dir.is_dir():
        raise FileNotFoundError(f"Workbench delivery directory not found: {workbench_delivery_dir.name}")

    delivery_rel = sanitize_repo_path(workbench_delivery_dir, repo_root)
    source_evidence_path = workbench_delivery_dir / "intake/source_evidence.json"
    source_evidence: dict[str, Any] = json.loads(source_evidence_path.read_text(encoding="utf-8"))
    _, nominations_rows = _read_csv_strict(workbench_delivery_dir / "dataset/nominations.csv")
    _, queue_rows = _read_csv_strict(workbench_delivery_dir / "queue/run_matrix.csv")
    release_manifest = json.loads(
        (workbench_delivery_dir / "dataset/release_manifest.json").read_text(encoding="utf-8")
    )

    acquired_source_evidence: list[dict[str, Any]] = []
    local_eia_docs: list[dict[str, Any]] = []
    planned_doc_files: list[dict[str, Any]] = []
    sha256_denylist: dict[str, dict[str, Any]] = {}
    supplemented_urls: set[str] = set()
    supplemented_dois: set[str] = set()
    supplemented_filenames: set[str] = set()
    static_doc_catalog_ids: set[str] = set()
    source_codes: set[str] = set(CANONICAL_SUPPLEMENTED_SOURCE_CODES)

    def _register_hash(sha: str, meta: dict[str, Any]) -> None:
        if sha and re.fullmatch(r"[0-9a-f]{64}", sha, re.IGNORECASE):
            sha256_denylist[sha.lower()] = meta

    def _register_url(url: str) -> None:
        cleaned = (url or "").strip()
        if not cleaned or cleaned.endswith("/404/index.shtml"):
            return
        supplemented_urls.add(cleaned)
        for doi in _extract_doi_tokens(cleaned):
            supplemented_dois.add(doi)

    for key, entry in sorted(source_evidence.items()):
        local_ref = str(entry.get("local") or "")
        family = str(entry.get("family") or key)
        if not local_ref.startswith("corpus_documents_ledger/"):
            source_codes.add(family.upper())
        publisher = str(entry.get("publisher") or "")
        if publisher:
            _register_url(publisher)

        sha = str(entry.get("sha256") or "")
        label = str(entry.get("label") or "")

        if local_ref.startswith("corpus_documents_ledger/"):
            static_doc_catalog_ids.add(key)
            if label:
                supplemented_filenames.add(label)
            local_eia_docs.append(
                {
                    "id": key,
                    "label": label,
                    "local_ref": local_ref,
                    "sha256": sha,
                    "pages": entry.get("pages"),
                    "status": entry.get("status", ""),
                    "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
                }
            )
            _register_hash(
                sha,
                {
                    "id": key,
                    "category": "local_eia_doc",
                    "filename": label,
                    "relpath": local_ref,
                },
            )
        else:
            file_path = workbench_delivery_dir / local_ref
            file_size = file_path.stat().st_size if file_path.is_file() else entry.get("size")
            if file_path.is_file() and file_path.name != "source.pdf":
                supplemented_filenames.add(file_path.name)
            acquired_source_evidence.append(
                {
                    "id": key,
                    "family": family,
                    "label": label,
                    "relpath": f"{delivery_rel}/{local_ref}",
                    "sha256": sha,
                    "size_bytes": file_size,
                    "publisher": publisher,
                    "status": entry.get("status", ""),
                    "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
                }
            )
            _register_hash(
                sha,
                {
                    "id": key,
                    "family": family,
                    "category": "acquired_source_file",
                    "filename": Path(local_ref).name,
                    "relpath": f"{delivery_rel}/{local_ref}",
                },
            )

        planned = entry.get("planned_file")
        if isinstance(planned, dict):
            doc_id = str(planned.get("id") or "")
            if doc_id:
                static_doc_catalog_ids.add(doc_id)
            orig_rel = str(planned.get("original") or "")
            if orig_rel:
                supplemented_filenames.add(Path(orig_rel).name)
            planned_sha = str(planned.get("sha256") or "")
            planned_text_sha = str(planned.get("text_sha256") or "")
            planned_doc_files.append(
                {
                    "id": doc_id,
                    "source_id": key,
                    "name": str(planned.get("name") or ""),
                    "original_relpath": orig_rel,
                    "citation": str(planned.get("citation") or ""),
                    "sha256": planned_sha,
                    "text_sha256": planned_text_sha,
                    "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
                }
            )
            _register_hash(
                planned_sha,
                {
                    "id": doc_id,
                    "source_id": key,
                    "category": "planned_doc_file",
                    "filename": Path(orig_rel).name if orig_rel else doc_id,
                    "relpath": orig_rel,
                },
            )
            if planned_text_sha:
                _register_hash(
                    planned_text_sha,
                    {
                        "id": f"{doc_id}:text",
                        "source_id": key,
                        "category": "planned_doc_text_digest",
                        "filename": Path(orig_rel).name if orig_rel else doc_id,
                        "relpath": orig_rel,
                    },
                )

    # Scan sources/ metadata (read-only) for all acquired files (including SOFTDTU & USLCI changelog)
    # and failed acquisition attempt folders (e.g. HOU).
    sources_dir = workbench_delivery_dir / "sources"
    indexed_local_refs = {
        str(v.get("local") or "")
        for v in source_evidence.values()
        if str(v.get("local") or "").startswith("sources/")
    }
    additional_acquired_files: list[dict[str, Any]] = []
    failed_attempt_folders: list[dict[str, Any]] = []
    all_source_directory_codes: list[str] = []

    if sources_dir.is_dir():
        for folder in sorted(sources_dir.iterdir()):
            if not folder.is_dir():
                continue
            code = folder.name
            all_source_directory_codes.append(code)
            acquire_manifests = sorted(folder.glob("*.acquire.json"))
            for manifest_path in acquire_manifests:
                meta = json.loads(manifest_path.read_text(encoding="utf-8"))
                target_file = manifest_path.with_name(
                    manifest_path.name.removesuffix(".acquire.json")
                )
                local_rel = target_file.relative_to(workbench_delivery_dir).as_posix()
                for url_key in ("requestedUrl", "finalUrl", "url"):
                    if isinstance(meta.get(url_key), str):
                        _register_url(meta[url_key])
                file_sha = str(meta.get("sha256") or "")
                if not file_sha and target_file.is_file():
                    file_sha = document_sha256(target_file)
                if local_rel not in indexed_local_refs:
                    source_codes.add(code.upper())
                    if target_file.name != "source.pdf":
                        supplemented_filenames.add(target_file.name)
                    additional_acquired_files.append(
                        {
                            "code": code,
                            "relpath": f"{delivery_rel}/{local_rel}",
                            "filename": target_file.name,
                            "sha256": file_sha,
                            "size_bytes": target_file.stat().st_size if target_file.is_file() else None,
                            "requested_url": str(meta.get("requestedUrl") or ""),
                            "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
                        }
                    )
                    _register_hash(
                        file_sha,
                        {
                            "id": code,
                            "family": code,
                            "category": "additional_acquired_source_file",
                            "filename": target_file.name,
                            "relpath": f"{delivery_rel}/{local_rel}",
                        },
                    )
            if not acquire_manifests:
                attempted_urls: list[str] = []
                for status_file in sorted(folder.glob("status*.json")):
                    try:
                        status_data = json.loads(status_file.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    for url_key in ("requestedUrl", "finalUrl", "url"):
                        val = status_data.get(url_key)
                        if isinstance(val, str) and val.strip():
                            _register_url(val)
                            attempted_urls.append(val.strip())
                failed_attempt_folders.append(
                    {
                        "code": code,
                        "relpath": f"{delivery_rel}/sources/{code}",
                        "attempted_urls": sorted(set(attempted_urls)),
                        "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
                    }
                )

    # Scan research/ for the 3 dev lithium PDFs (annual, jiangsu, suining) and text-index DOIs.
    research_dir = workbench_delivery_dir / "research"
    dev_lithium_pdfs: list[dict[str, Any]] = []
    if research_dir.is_dir():
        for pdf_path in sorted(research_dir.rglob("*.pdf")):
            rel_from_delivery = pdf_path.relative_to(workbench_delivery_dir).as_posix()
            acq_path = pdf_path.with_name(pdf_path.name + ".acquire.json")
            acq_meta = (
                json.loads(acq_path.read_text(encoding="utf-8")) if acq_path.is_file() else {}
            )
            for url_key in ("requestedUrl", "finalUrl", "url"):
                if isinstance(acq_meta.get(url_key), str):
                    _register_url(acq_meta[url_key])
            pdf_sha = str(acq_meta.get("sha256") or "") or document_sha256(pdf_path)
            supplemented_filenames.add(pdf_path.name)
            dev_lithium_pdfs.append(
                {
                    "source": pdf_path.parent.name,
                    "filename": pdf_path.name,
                    "relpath": f"{delivery_rel}/{rel_from_delivery}",
                    "sha256": pdf_sha,
                    "size_bytes": pdf_path.stat().st_size,
                    "requested_url": str(acq_meta.get("requestedUrl") or ""),
                    "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
                }
            )
            _register_hash(
                pdf_sha,
                {
                    "id": f"dev-lithium:{pdf_path.parent.name}",
                    "category": "dev_lithium_pdf",
                    "filename": pdf_path.name,
                    "relpath": f"{delivery_rel}/{rel_from_delivery}",
                },
            )

        text_index_dir = research_dir / "text-index"
        if text_index_dir.is_dir():
            for idx_path in sorted(text_index_dir.glob("*.json")):
                try:
                    pages = json.loads(idx_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(pages, list) and pages and isinstance(pages[0], dict):
                    first_page = str(pages[0].get("text") or "")
                    for doi in _extract_doi_tokens(first_page):
                        supplemented_dois.add(doi)

    # Also harvest URLs from evidence/sources.jsonl (dev CASE-003 lithium URLs).
    ev_sources_jsonl = workbench_delivery_dir / "evidence/sources.jsonl"
    if ev_sources_jsonl.is_file():
        for line in ev_sources_jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if isinstance(item.get("url"), str):
                _register_url(item["url"])
            if isinstance(item.get("file"), str) and item["file"].endswith(".pdf"):
                supplemented_filenames.add(item["file"])
            if isinstance(item.get("sha256"), str):
                fname = str(item.get("file") or "")
                src_name = str(item.get("source") or "").strip()
                is_local_eia = fname.lower().endswith(".md") or not src_name
                if is_local_eia:
                    stem = Path(fname).stem if fname else "local_eia_doc"
                    entry_id = stem if stem.upper().startswith("DOC-") else f"local_eia:{stem}"
                    category = "local_eia_doc"
                else:
                    entry_id = f"evidence:{src_name}"
                    category = "dev_lithium_pdf"
                _register_hash(
                    item["sha256"],
                    {
                        "id": entry_id,
                        "category": category,
                        "filename": fname,
                        "relpath": f"{delivery_rel}/evidence/sources.jsonl",
                    },
                )

    for zenodo_doi in _derive_zenodo_dois(supplemented_urls):
        supplemented_dois.add(zenodo_doi)

    # Add synthetic static DOC-* IDs for codes that were attempted or unindexed.
    for extra_doc in ("DOC-HOU", "DOC-SOFTDTU", "DOC-SUBLIME-1_1", "DOC-0104"):
        static_doc_catalog_ids.add(extra_doc)

    # Categorize all 32 prior nominations and inspect bound originals in proposals/.
    v5_dossiers: list[dict[str, Any]] = []
    report_tasks: list[dict[str, Any]] = []
    version_lineage_proposals: list[dict[str, Any]] = []
    prior_nominations_records: list[dict[str, Any]] = []
    v5_bound_pdf_count = 0

    for row in nominations_rows:
        cid = row["id"].strip()
        origin = row["origin"].strip()
        nom_type = row["type"].strip()
        ev_idx_path = workbench_delivery_dir / "dataset/proposals" / cid / "public/evidence_index.json"
        bound_docs: list[str] = []
        if ev_idx_path.is_file():
            ev_obj = json.loads(ev_idx_path.read_text(encoding="utf-8"))
            if isinstance(ev_obj, list):
                bound_docs = [str(item.get("id") or "") for item in ev_obj if isinstance(item, dict)]

        rec = {
            "id": cid,
            "title": row["title"].strip(),
            "category": row["category"].strip(),
            "origin": origin,
            "family": row["family"].strip(),
            "request_key": row["request_key"].strip(),
            "type": nom_type,
            "originals_declared": int(row["originals"]),
            "bound_doc_ids": bound_docs,
            "case_sha256": row["case_sha256"].strip(),
            "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
            "reference_category": "CATEGORY_3_DEV_EVAL_REFERENCE",
            "author_workspace_policy": "STRICTLY_FORBIDDEN",
        }
        prior_nominations_records.append(rec)

        if origin == "v5":
            v5_bound_pdf_count += len(bound_docs) if bound_docs else int(row["originals"])
            v5_dossiers.append(rec)
        elif nom_type == "report":
            report_tasks.append(rec)
        elif origin == "version_lineage":
            version_lineage_proposals.append(rec)

    # Inventory dataset/* artifacts and queue/run_matrix.csv (88 blocked slots).
    dataset_artifacts: list[dict[str, Any]] = []
    dataset_dir = workbench_delivery_dir / "dataset"
    for item in sorted(dataset_dir.iterdir()):
        if item.is_file():
            rel = sanitize_repo_path(item, repo_root)
            dataset_artifacts.append(
                {
                    "relpath": rel,
                    "sha256": document_sha256(item),
                    "size_bytes": item.stat().st_size,
                    "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
                    "reference_category": "CATEGORY_3_DEV_EVAL_REFERENCE",
                }
            )
    proposals_dir = dataset_dir / "proposals"
    proposal_dirs = sorted(p.name for p in proposals_dir.iterdir() if p.is_dir()) if proposals_dir.is_dir() else []

    blocked_slots = [r for r in queue_rows if r.get("status") == "blocked"]
    queue_matrix_path = workbench_delivery_dir / "queue/run_matrix.csv"
    queue_matrix_entry = {
        "relpath": sanitize_repo_path(queue_matrix_path, repo_root),
        "sha256": document_sha256(queue_matrix_path),
        "total_slots": len(queue_rows),
        "blocked_slots": len(blocked_slots),
        "authorized_slots": sum(1 for r in queue_rows if str(r.get("authorized")).lower() == "true"),
        "planned_pairs": len({r["pair"] for r in queue_rows}),
        "modes": dict(Counter(r["mode"] for r in queue_rows)),
        "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
        "reference_category": "CATEGORY_3_DEV_EVAL_REFERENCE",
        "author_workspace_policy": "STRICTLY_FORBIDDEN",
    }

    quarantine_manifest: dict[str, Any] = {
        "schema": QUARANTINE_MANIFEST_SCHEMA,
        "quarantine_status": "SUPERSEDED_DEV_REFERENCE",
        "reference_category": "CATEGORY_3_DEV_EVAL_REFERENCE",
        "author_workspace_policy": "STRICTLY_FORBIDDEN",
        "source_delivery_dir": delivery_rel,
        "source_delivery_mutated": False,
        "prior_release_manifest_binding_sha256": release_manifest.get("binding_sha256", ""),
        "counts": {
            "acquired_source_evidence_files": len(acquired_source_evidence),
            "additional_unindexed_acquired_files_in_sources": len(additional_acquired_files),
            "total_acquired_files_in_sources": len(acquired_source_evidence) + len(additional_acquired_files),
            "failed_source_attempt_folders": len(failed_attempt_folders),
            "dev_lithium_pdfs": len(dev_lithium_pdfs),
            "local_eia_docs": len(local_eia_docs),
            "planned_doc_catalog_files": len(planned_doc_files),
            "prior_nominations_total": len(prior_nominations_records),
            "prior_v5_dossiers": len(v5_dossiers),
            "prior_v5_bound_supplemented_pdfs": v5_bound_pdf_count,
            "literature_reconstruction_report_tasks": len(report_tasks),
            "unverified_version_lineage_proposals": len(version_lineage_proposals),
            "blocked_queue_slots": len(blocked_slots),
            "total_queue_slots": len(queue_rows),
            "superseded_dataset_root_files": len(dataset_artifacts),
            "superseded_proposal_directories": len(proposal_dirs),
        },
        "quarantined_scopes": [
            {
                "path": f"{delivery_rel}/dataset/*",
                "status": "SUPERSEDED_DEV_REFERENCE",
                "reference_category": "CATEGORY_3_DEV_EVAL_REFERENCE",
                "author_workspace_policy": "STRICTLY_FORBIDDEN",
            },
            {
                "path": f"{delivery_rel}/queue/run_matrix.csv",
                "status": "SUPERSEDED_DEV_REFERENCE",
                "reference_category": "CATEGORY_3_DEV_EVAL_REFERENCE",
                "author_workspace_policy": "STRICTLY_FORBIDDEN",
            },
            {
                "path": f"{delivery_rel}/sources/*",
                "status": "SUPERSEDED_DEV_REFERENCE",
                "reference_category": "CATEGORY_3_DEV_EVAL_REFERENCE",
                "author_workspace_policy": "STRICTLY_FORBIDDEN",
            },
            {
                "path": f"{delivery_rel}/research/*",
                "status": "SUPERSEDED_DEV_REFERENCE",
                "reference_category": "CATEGORY_3_DEV_EVAL_REFERENCE",
                "author_workspace_policy": "STRICTLY_FORBIDDEN",
            },
        ],
        "inventory": {
            "acquired_source_files": acquired_source_evidence,
            "additional_unindexed_acquired_files": additional_acquired_files,
            "failed_source_attempt_folders": failed_attempt_folders,
            "dev_lithium_pdfs": dev_lithium_pdfs,
            "local_eia_docs": local_eia_docs,
            "planned_doc_files": planned_doc_files,
            "prior_nominations": prior_nominations_records,
            "prior_v5_dossiers": v5_dossiers,
            "literature_reconstruction_report_tasks": report_tasks,
            "unverified_version_lineage_proposals": version_lineage_proposals,
            "dataset_artifacts": dataset_artifacts,
            "proposal_directories": proposal_dirs,
            "queue_run_matrix": queue_matrix_entry,
        },
    }

    supplemented_signatures: dict[str, Any] = {
        "schema": SUPPLEMENTED_SIGNATURES_SCHEMA,
        "source_delivery_dir": delivery_rel,
        "supplemented_source_codes": sorted(source_codes),
        "all_source_directory_codes": sorted(all_source_directory_codes),
        "supplemented_file_sha256s": dict(sorted(sha256_denylist.items())),
        "supplemented_filenames": sorted(supplemented_filenames),
        "supplemented_dois": sorted(supplemented_dois),
        "supplemented_urls": sorted(supplemented_urls),
        "static_doc_catalog_ids": sorted(static_doc_catalog_ids),
        "forbidden_path_markers": list(FORBIDDEN_WORKSPACE_PATH_MARKERS),
    }
    return quarantine_manifest, supplemented_signatures


def build_near_duplicate_clusters(commissions: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically group regional clones, identical activities, and identical target-flow sets."""
    ordered = sorted(commissions, key=lambda c: c["task_id"])
    by_activity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_flow_set: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)

    for comm in ordered:
        norm_act = _normalize_activity_name(comm["activity_name_en"])
        flow_uuids = tuple(sorted({str(t["uuid"]).lower() for t in comm["targets"]}))
        by_activity[norm_act].append(comm)
        by_flow_set[flow_uuids].append(comm)

    activity_cluster_ids: dict[str, str] = {}
    for norm_act in sorted(by_activity):
        activity_cluster_ids[norm_act] = "ACTCL-" + digest({"activity_norm": norm_act})[:12]

    flow_cluster_ids: dict[tuple[str, ...], str] = {}
    for flow_uuids in sorted(by_flow_set):
        flow_cluster_ids[flow_uuids] = "FLWCL-" + digest({"flow_uuids": list(flow_uuids)})[:12]

    parent = {comm["task_id"]: comm["task_id"] for comm in ordered}

    def _find(tid: str) -> str:
        while parent[tid] != tid:
            parent[tid] = parent[parent[tid]]
            tid = parent[tid]
        return tid

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    for group in list(by_activity.values()) + list(by_flow_set.values()):
        head = group[0]["task_id"]
        for member in group[1:]:
            _union(head, member["task_id"])

    components: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for comm in ordered:
        components[_find(comm["task_id"])].append(comm)

    nd_cluster_id_by_root: dict[str, str] = {}
    nd_clusters_registry: list[dict[str, Any]] = []
    for root, members in sorted(components.items()):
        sorted_members = sorted(members, key=lambda c: c["task_id"])
        acts = sorted({_normalize_activity_name(c["activity_name_en"]) for c in sorted_members})
        flow_sets = sorted(
            {tuple(sorted({str(t["uuid"]).lower() for t in c["targets"]})) for c in sorted_members}
        )
        cid = "NDCL-" + digest({"activities": acts, "flow_sets": [list(fs) for fs in flow_sets]})[:12]
        nd_cluster_id_by_root[root] = cid
        nd_clusters_registry.append(
            {
                "cluster_id": cid,
                "size": len(sorted_members),
                "distinct_activities": len(acts),
                "activities": sorted({c["activity_name_en"] for c in sorted_members}),
                "geographies": sorted({c["geography"] for c in sorted_members}),
                "task_ids": [c["task_id"] for c in sorted_members],
                "flow_uuid_sets": [list(fs) for fs in flow_sets],
            }
        )

    activity_clusters_registry: list[dict[str, Any]] = []
    for norm_act, members in sorted(by_activity.items()):
        sorted_members = sorted(members, key=lambda c: c["task_id"])
        activity_clusters_registry.append(
            {
                "activity_cluster_id": activity_cluster_ids[norm_act],
                "activity_norm": norm_act,
                "activity_name_en": sorted_members[0]["activity_name_en"],
                "size": len(sorted_members),
                "geographies": sorted({c["geography"] for c in sorted_members}),
                "task_ids": [c["task_id"] for c in sorted_members],
            }
        )

    task_clusters: dict[str, dict[str, Any]] = {}
    for comm in ordered:
        tid = comm["task_id"]
        norm_act = _normalize_activity_name(comm["activity_name_en"])
        flow_uuids = tuple(sorted({str(t["uuid"]).lower() for t in comm["targets"]}))
        root = _find(tid)
        task_clusters[tid] = {
            "activity_cluster_id": activity_cluster_ids[norm_act],
            "activity_cluster_size": len(by_activity[norm_act]),
            "flow_cluster_id": flow_cluster_ids[flow_uuids],
            "flow_cluster_size": len(by_flow_set[flow_uuids]),
            "near_duplicate_cluster_id": nd_cluster_id_by_root[root],
            "near_duplicate_cluster_size": len(components[root]),
        }

    return {
        "task_clusters": task_clusters,
        "activity_clusters": sorted(
            activity_clusters_registry, key=lambda x: (-x["size"], x["activity_cluster_id"])
        ),
        "near_duplicate_clusters": sorted(
            nd_clusters_registry, key=lambda x: (-x["size"], x["cluster_id"])
        ),
        "counts": {
            "total_activity_clusters": len(by_activity),
            "multi_member_activity_clusters": sum(1 for v in by_activity.values() if len(v) > 1),
            "total_flow_clusters": len(by_flow_set),
            "multi_member_flow_clusters": sum(1 for v in by_flow_set.values() if len(v) > 1),
            "total_near_duplicate_clusters": len(components),
            "multi_member_near_duplicate_clusters": sum(
                1 for v in components.values() if len(v) > 1
            ),
        },
    }


def _match_case_dev_hits(
    commission: dict[str, Any],
    case_signatures: dict[str, dict[str, tuple[str, ...]]],
) -> list[str]:
    tid = commission["task_id"]
    act_lower = commission["activity_name_en"].strip().lower()
    target_flow_keys = {t["flow_key"] for t in commission["targets"]}
    existing_proc_uuids = {u.lower() for u in commission["existing_process_uuids"]}

    hits: list[str] = []
    for case_id, spec in sorted(case_signatures.items()):
        matched = False
        if tid in spec.get("task_ids", ()):
            matched = True
        if target_flow_keys & set(spec.get("reference_flows", ())):
            matched = True
        if existing_proc_uuids & {u.lower() for u in spec.get("process_uuids", ())}:
            matched = True
        prefixes = tuple(p.lower() for p in spec.get("activity_prefixes", ()))
        if prefixes and act_lower.startswith(prefixes):
            matched = True
        if matched:
            hits.append(case_id)
    return hits


def partition_and_cluster_commissions(
    commissions: list[dict[str, Any]],
    *,
    snapshot_index: dict[str, Any],
    prior_v5_nominations: dict[str, dict[str, str]],
    repo_root: Path = REPO_ROOT,
    protected: frozenset[tuple[str, str]] | None = None,
    guardrails: dict[str, Any] | None = None,
    case_signatures: dict[str, dict[str, tuple[str, ...]]] = CANONICAL_CASE_DEV_SIGNATURES,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Partition all raw v5 commissions into dev_quarantined, screen_flagged, missing_snapshot_version,
    and formal_candidate_pool, and attach Near-Duplicate Cluster Registry annotations.
    """
    ordered = sorted(commissions, key=lambda c: c["task_id"])
    protected_set = protected if protected is not None else protected_families(repo_root)
    guardrails_cfg = guardrails if guardrails is not None else load_flow_guardrails(repo_root)
    snapshot_flows: set[str] = snapshot_index["flow_keys"]
    demo_output_flows: set[str] = snapshot_index["demo_model_output_flows"]

    # Step 1: exact 56 prior dev exposure set (matching scripts/index_workbench.py).
    known_dev_ids = {
        comm["task_id"]
        for comm in ordered
        if comm["task_id"].startswith(PRIOR_DEV_ACT_PREFIXES)
        or comm["activity_name_en"].strip().lower().startswith(PRIOR_DEV_ACTIVITY_PREFIXES)
    }
    tied_dev_activities = {
        comm["activity_name_en"] for comm in ordered if comm["task_id"] in known_dev_ids
    }

    # Step 2: build Near-Duplicate Cluster Registry across all commissions.
    clusters = build_near_duplicate_clusters(ordered)
    task_clusters = clusters["task_clusters"]

    # Step 3: classify every commission cleanly with full multi-label audit trails.
    records: list[dict[str, Any]] = []
    quarantined_ids: set[str] = set()
    non_exclusive_counts: Counter[str] = Counter()
    case_hit_counts: Counter[str] = Counter()
    triage_flag_counts: Counter[str] = Counter()
    partition_counts: Counter[str] = Counter()

    for comm in ordered:
        tid = comm["task_id"]
        target_keys = [t["flow_key"] for t in comm["targets"]]
        output_keys = {t["flow_key"] for t in comm["targets"] if t["方向"] == "Output"}
        missing_keys = [fk for fk in target_keys if fk not in snapshot_flows]
        exact_count = len(target_keys) - len(missing_keys)

        in_prior_dev_56 = (
            tid in known_dev_ids
            or comm["activity_name_en"] in tied_dev_activities
            or bool(output_keys & demo_output_flows)
        )
        prior_nom = prior_v5_nominations.get(tid)
        in_prior_v5_nom = prior_nom is not None
        case_hits = _match_case_dev_hits(comm, case_signatures)
        triage_flags = screen_raw_commission(comm, protected_set, guardrails_cfg)

        quarantine_reasons: list[str] = []
        if in_prior_dev_56:
            quarantine_reasons.append("prior_dev_56")
            non_exclusive_counts["prior_dev_56"] += 1
        if in_prior_v5_nom:
            quarantine_reasons.append("prior_v5_nomination_15")
            non_exclusive_counts["prior_v5_nomination_15"] += 1
        if case_hits:
            non_exclusive_counts["touches_case_001_006"] += 1
            for case_id in case_hits:
                quarantine_reasons.append(f"case_dev:{case_id}")
                case_hit_counts[case_id] += 1

        if triage_flags:
            non_exclusive_counts["all_triage_flagged"] += 1
            if not in_prior_dev_56:
                non_exclusive_counts["check_first_outside_prior_dev_56"] += 1
            for flag in triage_flags:
                triage_flag_counts[flag] += 1

        if missing_keys:
            non_exclusive_counts["all_missing_snapshot_version"] += 1
        else:
            non_exclusive_counts["all_exact_in_snapshot"] += 1

        if quarantine_reasons:
            partition = "dev_quarantined"
            quarantined_ids.add(tid)
        elif triage_flags:
            partition = "screen_flagged"
        elif missing_keys:
            partition = "missing_snapshot_version"
        else:
            partition = "formal_candidate_pool"
        partition_counts[partition] += 1

        cinfo = task_clusters[tid]
        records.append(
            {
                "task_id": tid,
                "raw_request_digest": comm["raw_request_digest"],
                "geography": comm["geography"],
                "activity_name_en": comm["activity_name_en"],
                "modeling_type": comm["modeling_type"],
                "priority": comm["priority"],
                "target_count": len(target_keys),
                "exact_snapshot_targets": exact_count,
                "missing_snapshot_targets": len(missing_keys),
                "all_targets_in_snapshot": not bool(missing_keys),
                "partition": partition,
                "quarantine_reasons": quarantine_reasons,
                "prior_nomination_id": prior_nom["nomination_id"] if prior_nom else "",
                "prior_nomination_family": prior_nom["family"] if prior_nom else "",
                "screen_flags": triage_flags,
                "missing_flow_keys": missing_keys,
                "target_flow_keys": target_keys,
                "target_flow_uuids": sorted({t["uuid"] for t in comm["targets"]}),
                **cinfo,
            }
        )

    # Step 4: annotate cluster-level quarantine exposure so Phase 4 never selects a near-duplicate
    # or an unexamined regional clone of a quarantined activity without explicit awareness.
    act_cluster_quarantined: dict[str, list[str]] = defaultdict(list)
    nd_cluster_quarantined: dict[str, list[str]] = defaultdict(list)
    for rec in records:
        if rec["partition"] == "dev_quarantined":
            act_cluster_quarantined[rec["activity_cluster_id"]].append(rec["task_id"])
            nd_cluster_quarantined[rec["near_duplicate_cluster_id"]].append(rec["task_id"])

    for rec in records:
        act_q = sorted(tid for tid in act_cluster_quarantined[rec["activity_cluster_id"]] if tid != rec["task_id"])
        nd_q = sorted(
            tid for tid in nd_cluster_quarantined[rec["near_duplicate_cluster_id"]] if tid != rec["task_id"]
        )
        rec["activity_cluster_has_quarantined"] = bool(act_cluster_quarantined[rec["activity_cluster_id"]])
        rec["cluster_quarantined_siblings"] = act_q
        rec["near_duplicate_cluster_has_quarantined"] = bool(
            nd_cluster_quarantined[rec["near_duplicate_cluster_id"]]
        )
        rec["near_duplicate_cluster_quarantined_siblings"] = nd_q
        rec["phase4_eligible"] = rec["partition"] == "formal_candidate_pool"
        rec["phase4_activity_cluster_clean"] = (
            rec["partition"] == "formal_candidate_pool" and not rec["activity_cluster_has_quarantined"]
        )
        rec["phase4_near_duplicate_cluster_clean"] = (
            rec["partition"] == "formal_candidate_pool"
            and not rec["near_duplicate_cluster_has_quarantined"]
        )

    formal_records = [r for r in records if r["partition"] == "formal_candidate_pool"]
    all_target_flow_keys = {fk for r in records for fk in r["target_flow_keys"]}
    all_target_flow_uuids = {uid for r in records for uid in r["target_flow_uuids"]}
    in_snapshot_flow_keys = {fk for fk in all_target_flow_keys if fk in snapshot_flows}

    cotton_ginning_clusters = [
        c
        for c in clusters["activity_clusters"]
        if "cotton" in c["activity_norm"] and "ginning" in c["activity_norm"]
    ]
    seed_cotton_clusters = [
        c
        for c in clusters["activity_clusters"]
        if c["activity_norm"] == "seed-cotton production, conventional"
    ]

    summary: dict[str, Any] = {
        "schema": RESTORED_SUMMARY_SCHEMA,
        "total_raw_commissions": len(records),
        "total_target_flows": sum(r["target_count"] for r in records),
        "unique_target_flow_versions": len(all_target_flow_keys),
        "unique_target_flow_uuids": len(all_target_flow_uuids),
        "snapshot_availability": {
            "tasks_all_exact_in_snapshot": non_exclusive_counts["all_exact_in_snapshot"],
            "tasks_missing_exact_version": non_exclusive_counts["all_missing_snapshot_version"],
            "unique_flow_versions_in_snapshot": len(in_snapshot_flow_keys),
            "unique_flow_versions_missing": len(all_target_flow_keys) - len(in_snapshot_flow_keys),
        },
        "partition_counts": {
            "dev_quarantined": partition_counts["dev_quarantined"],
            "screen_flagged": partition_counts["screen_flagged"],
            "missing_snapshot_version": partition_counts["missing_snapshot_version"],
            "formal_candidate_pool": partition_counts["formal_candidate_pool"],
        },
        "non_exclusive_rule_counts": {
            "prior_dev_56": non_exclusive_counts["prior_dev_56"],
            "prior_v5_nomination_15": non_exclusive_counts["prior_v5_nomination_15"],
            "touches_case_001_006": non_exclusive_counts["touches_case_001_006"],
            "case_dev_breakdown": dict(sorted(case_hit_counts.items())),
            "all_triage_flagged": non_exclusive_counts["all_triage_flagged"],
            "check_first_outside_prior_dev_56": non_exclusive_counts["check_first_outside_prior_dev_56"],
            "triage_flag_breakdown": dict(sorted(triage_flag_counts.items())),
            "all_missing_snapshot_version": non_exclusive_counts["all_missing_snapshot_version"],
        },
        "formal_candidate_pool_breakdown": {
            "total": len(formal_records),
            "by_modeling_type": dict(sorted(Counter(r["modeling_type"] for r in formal_records).items())),
            "by_priority": dict(sorted(Counter(r["priority"] for r in formal_records).items())),
            "distinct_activity_clusters": len({r["activity_cluster_id"] for r in formal_records}),
            "distinct_flow_clusters": len({r["flow_cluster_id"] for r in formal_records}),
            "distinct_near_duplicate_clusters": len(
                {r["near_duplicate_cluster_id"] for r in formal_records}
            ),
            "activity_cluster_clean_count": sum(
                1 for r in formal_records if r["phase4_activity_cluster_clean"]
            ),
            "activity_cluster_has_quarantined_sibling_count": sum(
                1 for r in formal_records if r["activity_cluster_has_quarantined"]
            ),
            "near_duplicate_cluster_clean_count": sum(
                1 for r in formal_records if r["phase4_near_duplicate_cluster_clean"]
            ),
            "near_duplicate_cluster_has_quarantined_sibling_count": sum(
                1 for r in formal_records if r["near_duplicate_cluster_has_quarantined"]
            ),
        },
        "near_duplicate_cluster_registry": {
            "counts": clusters["counts"],
            "notable_clusters": {
                "cotton_ginning_regional_siblings": cotton_ginning_clusters,
                "seed_cotton_conventional_siblings": seed_cotton_clusters,
                "top_10_multi_region_activity_clusters": [
                    c for c in clusters["activity_clusters"] if c["size"] > 1
                ][:10],
            },
            "multi_member_activity_clusters": [
                c for c in clusters["activity_clusters"] if c["size"] > 1
            ],
            "multi_member_near_duplicate_clusters": [
                c for c in clusters["near_duplicate_clusters"] if c["size"] > 1
            ],
        },
    }
    return records, summary


def _check_json_materials_locks(
    obj: Any,
    relpath: str,
    supplemented_hashes: dict[str, Any],
    static_doc_ids: set[str],
    *,
    _json_path: str = "$",
) -> list[dict[str, str]]:
    violations: list[dict[str, str]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child_path = f"{_json_path}.{key}"
            if key == "materials" and isinstance(value, dict) and value:
                for mkey, mval in value.items():
                    mkey_str = str(mkey)
                    mval_str = str(mval) if isinstance(mval, str) else ""
                    is_doc_key = mkey_str in static_doc_ids or mkey_str.upper().startswith("DOC-")
                    is_supp_hash = mval_str.lower() in supplemented_hashes
                    is_hash_lock = bool(re.fullmatch(r"[0-9a-f]{64}", mval_str, re.IGNORECASE))
                    if is_doc_key or is_supp_hash or is_hash_lock:
                        violations.append(
                            {
                                "rule": "static_bibliography_materials_lock",
                                "path": relpath,
                                "detail": f"{child_path}[{mkey_str!r}] binds static hash lock",
                            }
                        )
            elif key == "evidence_files" and isinstance(value, list) and value:
                violations.append(
                    {
                        "rule": "static_bibliography_materials_lock",
                        "path": relpath,
                        "detail": f"{child_path} contains {len(value)} static evidence_files locks",
                    }
                )
            elif key == "attached_materials" and isinstance(value, list) and value:
                violations.append(
                    {
                        "rule": "attached_materials_non_empty",
                        "path": relpath,
                        "detail": f"{child_path} must be empty for raw v5 commissions (got {len(value)})",
                    }
                )
            else:
                violations.extend(
                    _check_json_materials_locks(
                        value,
                        relpath,
                        supplemented_hashes,
                        static_doc_ids,
                        _json_path=child_path,
                    )
                )
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            violations.extend(
                _check_json_materials_locks(
                    item,
                    relpath,
                    supplemented_hashes,
                    static_doc_ids,
                    _json_path=f"{_json_path}[{idx}]",
                )
            )
    return violations


def _is_authorized_runtime_symlink(path: Path, rel: str, repo_root: Path) -> bool:
    """Allowlist only the two host-mounted .venv runtime symlinks pointing strictly to repo_root/.venv."""
    if rel not in {".venv/bin/python", ".venv/lib"}:
        return False
    root = repo_root.resolve()
    try:
        raw_link = Path(os.readlink(path))
        target_path = Path(
            os.path.normpath(str(raw_link if raw_link.is_absolute() else (path.parent / raw_link)))
        )
        canonical_link_target = target_path.parent.resolve(strict=True) / target_path.name
        resolved_target = path.resolve(strict=True)
    except OSError:
        return False

    if rel == ".venv/bin/python":
        expected_link = root / ".venv/bin/python"
        if not expected_link.exists():
            return False
        expected_resolved = expected_link.resolve(strict=True)
        return resolved_target == expected_resolved and (
            canonical_link_target == expected_link or canonical_link_target == expected_resolved
        )

    expected_lib = root / ".venv/lib"
    if not expected_lib.is_dir():
        return False
    expected_resolved = expected_lib.resolve(strict=True)
    return resolved_target == expected_resolved and (
        canonical_link_target == expected_lib or canonical_link_target == expected_resolved
    )


def verify_author_workspace_clean(
    workspace_dir: Path,
    signatures: dict[str, Any],
    *,
    repo_root: Path | None = None,
    workspace_label: str | None = None,
) -> dict[str, Any]:
    """Fail-closed contamination and isolation gate for an author workspace.

    Checks:
      1. Zero supplemented files (by SHA-256 or filename/source-code path) in the workspace.
      2. Zero supplemented DOIs, URLs, static ``DOC-*`` IDs, supplemented hashes, or
         quarantined paths (``runs/workbench_delivery_20261213/sources``, ``dev_eval_reference``,
         ``private_eval/``, ``.bench_control/``, EF 3.1 protected index) inside
         ``public_goal.json``, ``STAGE_PROMPT.md``, ``AGENTS.md``, ``evidence/``, or any
         workspace text/JSON file.
      3. Zero static-bibliography ``materials`` / ``evidence_files`` hash locks or non-empty
         ``attached_materials`` binding non-original papers.
      4. Zero personal home-directory paths.
    """
    ws = Path(workspace_dir)
    if not ws.is_dir():
        raise FileNotFoundError(f"Workspace directory not found: {ws.name}")

    if workspace_label is not None:
        label = workspace_label
    elif repo_root is not None:
        label = sanitize_repo_path(ws, repo_root)
    else:
        label = ws.name

    supp_hashes: dict[str, Any] = {
        k.lower(): v for k, v in (signatures.get("supplemented_file_sha256s") or {}).items()
    }
    supp_filenames_lower = {
        str(name).lower() for name in (signatures.get("supplemented_filenames") or []) if str(name)
    }
    supp_codes_upper = {
        str(code).upper() for code in (signatures.get("supplemented_source_codes") or []) if str(code)
    }
    supp_dois = [str(d) for d in (signatures.get("supplemented_dois") or []) if str(d)]
    supp_urls = [str(u) for u in (signatures.get("supplemented_urls") or []) if str(u)]
    static_doc_ids = {
        str(doc_id) for doc_id in (signatures.get("static_doc_catalog_ids") or []) if str(doc_id)
    }
    forbidden_markers = [
        str(m)
        for m in (signatures.get("forbidden_path_markers") or FORBIDDEN_WORKSPACE_PATH_MARKERS)
        if str(m)
    ]

    doc_id_regex = (
        re.compile(
            r"(?<![A-Za-z0-9_-])(?:"
            + "|".join(re.escape(doc_id) for doc_id in sorted(static_doc_ids, key=len, reverse=True))
            + r")(?![A-Za-z0-9_-])",
            re.IGNORECASE,
        )
        if static_doc_ids
        else None
    )
    source_code_dir_regex = (
        re.compile(
            r"(?:^|/)sources/(?:"
            + "|".join(re.escape(code) for code in sorted(supp_codes_upper, key=len, reverse=True))
            + r")(?:/|$)",
            re.IGNORECASE,
        )
        if supp_codes_upper
        else None
    )
    doc_code_filename_regex = (
        re.compile(
            r"^DOC-(?:"
            + "|".join(re.escape(code) for code in sorted(supp_codes_upper, key=len, reverse=True))
            + r")(?:[._-].*)?$",
            re.IGNORECASE,
        )
        if supp_codes_upper
        else None
    )

    effective_repo_root = Path(repo_root).resolve() if repo_root is not None else REPO_ROOT.resolve()
    violations: list[dict[str, str]] = []
    files_scanned = 0
    text_files_scanned = 0

    for path in sorted(ws.rglob("*")):
        rel = path.relative_to(ws).as_posix()
        if path.is_symlink():
            link_target = os.readlink(path)
            if PERSONAL_PATH_RE.search(link_target) and not _is_authorized_runtime_symlink(
                path, rel, effective_repo_root
            ):
                violations.append(
                    {
                        "rule": "personal_path_leak",
                        "path": rel,
                        "detail": "symlink target exposes personal path",
                    }
                )
            for marker in forbidden_markers:
                if marker.casefold() in link_target.casefold():
                    violations.append(
                        {
                            "rule": "forbidden_path_reference",
                            "path": rel,
                            "detail": f"symlink target references {marker}",
                        }
                    )
        if not path.is_file():
            continue

        files_scanned += 1
        fname_lower = path.name.lower()

        # 1. File SHA-256 match against supplemented file denylist.
        file_sha = document_sha256(path)
        if file_sha in supp_hashes:
            meta = supp_hashes[file_sha]
            violations.append(
                {
                    "rule": "supplemented_file_sha256",
                    "path": rel,
                    "detail": f"SHA-256 {file_sha[:16]}... matches quarantined artifact {meta.get('id', '')}",
                }
            )

        # 2. Supplemented filename / source-code directory match.
        if fname_lower in supp_filenames_lower or (
            doc_code_filename_regex is not None and doc_code_filename_regex.match(path.name)
        ):
            violations.append(
                {
                    "rule": "supplemented_filename",
                    "path": rel,
                    "detail": f"filename {path.name!r} matches supplemented artifact denylist",
                }
            )
        if source_code_dir_regex is not None and source_code_dir_regex.search(rel):
            violations.append(
                {
                    "rule": "supplemented_filename",
                    "path": rel,
                    "detail": f"relative path {rel!r} references supplemented source directory",
                }
            )
        if "originals/doc-" in rel.lower():
            violations.append(
                {
                    "rule": "forbidden_path_reference",
                    "path": rel,
                    "detail": f"relative path {rel!r} references static originals/DOC-* catalog",
                }
            )

        # 3. Inspect text / prompt / contract / evidence files.
        should_scan_text = (
            path.suffix.lower() in TEXT_SCAN_SUFFIXES
            or path.name in {"public_goal.json", "STAGE_PROMPT.md", "AGENTS.md", "STAGE_TASK.json"}
            or rel.startswith("evidence/")
        )
        if not should_scan_text:
            continue

        try:
            raw_bytes = path.read_bytes()
            if b"\x00" in raw_bytes[:4096]:
                continue
            text = raw_bytes.decode("utf-8", errors="replace")
        except OSError:
            continue

        text_files_scanned += 1
        text_lower = text.casefold()

        # 3a. Personal home-directory path leaks.
        for personal_hit in sorted(set(PERSONAL_PATH_RE.findall(text))):
            violations.append(
                {
                    "rule": "personal_path_leak",
                    "path": rel,
                    "detail": f"detected personal path prefix ({personal_hit.split('/')[1]})",
                }
            )

        # 3b. Forbidden quarantined path markers.
        for marker in forbidden_markers:
            if marker.casefold() in text_lower:
                violations.append(
                    {
                        "rule": "forbidden_path_reference",
                        "path": rel,
                        "detail": f"text references forbidden path marker {marker!r}",
                    }
                )

        # 3c. Supplemented DOIs.
        for doi in supp_dois:
            if doi.casefold() in text_lower:
                violations.append(
                    {
                        "rule": "supplemented_doi",
                        "path": rel,
                        "detail": f"text references supplemented DOI {doi!r}",
                    }
                )

        # 3d. Supplemented URLs.
        for url in supp_urls:
            if url.casefold() in text_lower:
                violations.append(
                    {
                        "rule": "supplemented_url",
                        "path": rel,
                        "detail": f"text references supplemented URL {url!r}",
                    }
                )

        # 3e. Static DOC-* catalog IDs.
        if doc_id_regex is not None:
            for doc_hit in sorted({m.group(0) for m in doc_id_regex.finditer(text)}):
                violations.append(
                    {
                        "rule": "static_doc_catalog_id",
                        "path": rel,
                        "detail": f"text references static catalog ID {doc_hit!r}",
                    }
                )

        # 3f. Supplemented SHA-256 digests embedded in text/JSON.
        for hex_token in sorted({h.lower() for h in SHA256_HEX_RE.findall(text)}):
            if hex_token in supp_hashes:
                meta = supp_hashes[hex_token]
                violations.append(
                    {
                        "rule": "supplemented_hash_reference",
                        "path": rel,
                        "detail": f"embedded SHA-256 {hex_token[:16]}... references {meta.get('id', '')}",
                    }
                )

        # 3g. Static-bibliography materials / evidence_files locks in JSON files.
        if path.suffix.lower() == ".json":
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if parsed is not None:
                violations.extend(
                    _check_json_materials_locks(parsed, rel, supp_hashes, static_doc_ids)
                )

    violations.sort(key=lambda item: (item["path"], item["rule"], item["detail"]))
    return {
        "schema": ISOLATION_CHECK_SCHEMA,
        "passed": len(violations) == 0,
        "workspace": label,
        "files_scanned": files_scanned,
        "text_files_scanned": text_files_scanned,
        "violation_count": len(violations),
        "violations_by_rule": dict(sorted(Counter(v["rule"] for v in violations).items())),
        "violations": violations,
    }


def materialize_clean_sample_workspace(
    commission: dict[str, Any],
    dest_dir: Path,
    *,
    snapshot_manifest_sha256: str = "",
) -> Path:
    """Materialize a minimal, uncontaminated author workspace from one authentic raw v5 commission."""
    if not verify_raw_commission_digest(commission):
        raise ValueError("Cannot materialize workspace from unverified or contaminated commission")

    dest_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir = dest_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    public_goal = {
        "schema": "lci-bench.public-goal.v2",
        "commission": commission,
        "initial_snapshot": {
            "snapshot_id": "d_full_20261130_readonly",
            "base_manifest_sha256": snapshot_manifest_sha256,
            "read_only": True,
        },
        "attached_materials": [],
    }
    (dest_dir / "public_goal.json").write_text(
        json.dumps(public_goal, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    target_lines = "\n".join(
        f"- `{t['flow_key']}` ({t['方向']}, role={t['角色']}, unit={t['单位']}, primary={t['primary']}): {t['产品']}"
        for t in commission["targets"]
    )
    stage_prompt = (
        f"# Authentic Raw LCI Commission — {commission['task_id']}\n\n"
        f"- Geography: `{commission['geography']}`\n"
        f"- Activity: `{commission['activity_name_en']}`\n"
        f"- Technology route: `{commission['technology_route']}`\n"
        f"- Modeling type: `{commission['modeling_type']}`\n"
        f"- Raw request digest: `{commission['raw_request_digest']}`\n\n"
        f"## Requested Target Flows\n\n{target_lines}\n\n"
        f"## Original System Boundary & Notes\n\n"
        f"- {commission['system_boundary_requirement']}\n"
        f"- {commission['original_notes']}\n\n"
        "No pre-bound third-party literature is attached (`attached_materials: []`). "
        "Inspect `public_goal.json` and the read-only baseline snapshot, verify exact flow versions, "
        "and document any evidence gaps honestly.\n"
    )
    (dest_dir / "STAGE_PROMPT.md").write_text(stage_prompt, encoding="utf-8")

    agents_md = (
        "# Workspace Operating Rules\n\n"
        "1. Treat `public_goal.json` as the sole authentic commissioning request.\n"
        "2. Do not fabricate inventory quantities or modify protected reference flows.\n"
        "3. Record verifiable provenance for every claimed parameter or justified no-change decision.\n"
    )
    (dest_dir / "AGENTS.md").write_text(agents_md, encoding="utf-8")

    (evidence_dir / "README.md").write_text(
        "# Evidence Directory\n\n"
        "No supplemented third-party literature is pre-mounted for raw v5 commissions.\n",
        encoding="utf-8",
    )
    return dest_dir


def run_phase0_pipeline(
    *,
    v5_csv: Path,
    snapshot_dir: Path,
    workbench_delivery_dir: Path,
    phase0_out: Path,
    quarantine_out: Path,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Execute the full Phase 0 quarantine, restoration, clustering, and isolation verification."""
    phase0_out.mkdir(parents=True, exist_ok=True)
    quarantine_out.mkdir(parents=True, exist_ok=True)

    # 1. Quarantine & inventory prior workbench_delivery_20261213 supplemented materials (read-only).
    quarantine_manifest, signatures = inventory_and_quarantine_delivery(
        workbench_delivery_dir, repo_root=repo_root
    )

    # 2. Restore pure raw v5 commissions (all 1,344 rows, 16 verbatim columns).
    raw_rows = parse_raw_v5_csv(v5_csv)
    commissions = sorted((build_raw_commission(row) for row in raw_rows), key=lambda c: c["task_id"])
    for comm in commissions:
        if not verify_raw_commission_digest(comm):
            raise ValueError(f"Restored raw commission failed integrity check: {comm['task_id']}")

    # 3. Verify exact snapshot flow versions & partition + cluster all 1,344 commissions.
    snapshot_index = load_snapshot_index(snapshot_dir)
    prior_v5_noms = load_prior_v5_nominations(workbench_delivery_dir)
    records, restored_summary = partition_and_cluster_commissions(
        commissions,
        snapshot_index=snapshot_index,
        prior_v5_nominations=prior_v5_noms,
        repo_root=repo_root,
    )
    restored_summary["raw_v5_source"] = {
        "relpath": sanitize_repo_path(v5_csv, repo_root),
        "sha256": document_sha256(v5_csv),
    }
    restored_summary["snapshot_source"] = {
        "relpath": sanitize_repo_path(snapshot_dir, repo_root),
        "base_manifest_sha256": snapshot_index["base_manifest_sha256"],
    }

    # 4. Run positive (clean sample workspace) & negative (intentionally contaminated) isolation checks.
    import tempfile

    clean_candidate_id = (
        next(
            (r["task_id"] for r in records if r["phase4_near_duplicate_cluster_clean"]),
            None,
        )
        or next(
            (r["task_id"] for r in records if r["phase4_activity_cluster_clean"]),
            None,
        )
        or next(
            (r["task_id"] for r in records if r["phase4_eligible"]),
            commissions[0]["task_id"],
        )
    )
    clean_commission = next(c for c in commissions if c["task_id"] == clean_candidate_id)
    sample_clean_dir = phase0_out / "sample_clean_workspace"
    if sample_clean_dir.exists():
        shutil.rmtree(sample_clean_dir)
    materialize_clean_sample_workspace(
        clean_commission,
        sample_clean_dir,
        snapshot_manifest_sha256=snapshot_index["base_manifest_sha256"],
    )
    clean_check = verify_author_workspace_clean(
        sample_clean_dir, signatures, repo_root=repo_root
    )

    with tempfile.TemporaryDirectory(prefix="phase0_negative_check_") as tmpdir:
        contaminated_dir = Path(tmpdir) / "contaminated_sample_workspace"
        materialize_clean_sample_workspace(
            clean_commission,
            contaminated_dir,
            snapshot_manifest_sha256=snapshot_index["base_manifest_sha256"],
        )
        # Inject all major contamination vectors to verify every isolation rule triggers.
        sample_doi = (signatures["supplemented_dois"] or ["10.1002/cssc.202002126"])[0]
        sample_url = (
            signatures["supplemented_urls"] or ["https://doi.org/10.1002/cssc.202002126"]
        )[0]
        sample_doc_id = next(
            (d for d in signatures["static_doc_catalog_ids"] if d == "DOC-SODA"),
            (signatures["static_doc_catalog_ids"] or ["DOC-SODA"])[0],
        )
        sample_sha = next(
            iter(signatures["supplemented_file_sha256s"]),
            "a" * 64,
        )

        goal_obj = json.loads((contaminated_dir / "public_goal.json").read_text(encoding="utf-8"))
        goal_obj["materials"] = {sample_doc_id: sample_sha}
        goal_obj["attached_materials"] = [{"id": sample_doc_id, "sha256": sample_sha}]
        (contaminated_dir / "public_goal.json").write_text(
            json.dumps(goal_obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (contaminated_dir / "STAGE_PROMPT.md").write_text(
            (contaminated_dir / "STAGE_PROMPT.md").read_text(encoding="utf-8")
            + f"\nReference: {sample_doi} and {sample_url}\n"
            + "Legacy path: runs/workbench_delivery_20261213/sources/SODA/source.pdf\n"
            + "Dev ref: runs/benchmark_v2/dev_eval_reference/quarantine_manifest.json\n",
            encoding="utf-8",
        )
        synthetic_personal_path = "/" + "Users" + "/example_researcher/private/notes.md"
        (contaminated_dir / "AGENTS.md").write_text(
            (contaminated_dir / "AGENTS.md").read_text(encoding="utf-8")
            + f"\nLocal leak: {synthetic_personal_path}\n",
            encoding="utf-8",
        )
        (contaminated_dir / "evidence" / "DOC-SODA.pdf").write_bytes(
            b"%PDF-1.4 synthetic contamination fixture\n"
        )

        contaminated_check = verify_author_workspace_clean(
            contaminated_dir,
            signatures,
            workspace_label="ephemeral://negative_contaminated_fixture",
        )

    isolation_report: dict[str, Any] = {
        "schema": "lci-bench.phase0-isolation-verification.v2",
        "overall_verified": clean_check["passed"] and (not contaminated_check["passed"]),
        "clean_sample_task_id": clean_candidate_id,
        "clean_workspace_check": clean_check,
        "negative_contaminated_workspace_check": contaminated_check,
    }
    if not isolation_report["overall_verified"]:
        raise RuntimeError("Phase 0 isolation gate failed self-verification")

    # 5. Write quarantine outputs under runs/benchmark_v2/dev_eval_reference/.
    quarantine_manifest_path = quarantine_out / "quarantine_manifest.json"
    signatures_path = quarantine_out / "supplemented_signatures.json"
    _dump_json(quarantine_manifest_path, quarantine_manifest)
    _dump_json(signatures_path, signatures)

    # 6. Write Phase 0 outputs under runs/benchmark_v2/phase0/.
    restored_jsonl_path = phase0_out / "restored_raw_commissions.jsonl"
    with restored_jsonl_path.open("w", encoding="utf-8") as fh:
        for comm in commissions:
            fh.write(json.dumps(comm, ensure_ascii=False, sort_keys=True) + "\n")

    restored_summary_path = phase0_out / "restored_summary.json"
    _dump_json(restored_summary_path, restored_summary)

    exclusions_csv_path = phase0_out / "exposure_and_cluster_exclusions.csv"
    csv_fields = [
        "task_id",
        "raw_request_digest",
        "geography",
        "activity_name_en",
        "modeling_type",
        "priority",
        "target_count",
        "exact_snapshot_targets",
        "missing_snapshot_targets",
        "all_targets_in_snapshot",
        "partition",
        "quarantine_reasons",
        "prior_nomination_id",
        "prior_nomination_family",
        "screen_flags",
        "missing_flow_keys",
        "target_flow_keys",
        "target_flow_uuids",
        "activity_cluster_id",
        "activity_cluster_size",
        "flow_cluster_id",
        "flow_cluster_size",
        "near_duplicate_cluster_id",
        "near_duplicate_cluster_size",
        "activity_cluster_has_quarantined",
        "cluster_quarantined_siblings",
        "near_duplicate_cluster_has_quarantined",
        "near_duplicate_cluster_quarantined_siblings",
        "phase4_eligible",
        "phase4_activity_cluster_clean",
        "phase4_near_duplicate_cluster_clean",
    ]
    with exclusions_csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=csv_fields)
        writer.writeheader()
        for rec in records:
            writer.writerow(
                {
                    **{k: rec[k] for k in csv_fields if not isinstance(rec[k], list)},
                    "quarantine_reasons": "|".join(rec["quarantine_reasons"]),
                    "screen_flags": "|".join(rec["screen_flags"]),
                    "missing_flow_keys": "|".join(rec["missing_flow_keys"]),
                    "target_flow_keys": "|".join(rec["target_flow_keys"]),
                    "target_flow_uuids": "|".join(rec["target_flow_uuids"]),
                    "cluster_quarantined_siblings": "|".join(rec["cluster_quarantined_siblings"]),
                    "near_duplicate_cluster_quarantined_siblings": "|".join(
                        rec["near_duplicate_cluster_quarantined_siblings"]
                    ),
                }
            )

    isolation_report_path = phase0_out / "isolation_verification_report.json"
    _dump_json(isolation_report_path, isolation_report)

    cleanup_report_json: dict[str, Any] = {
        "schema": CLEANUP_REPORT_SCHEMA,
        "quarantine_summary": quarantine_manifest["counts"],
        "signatures_summary": {
            "supplemented_source_codes": len(signatures["supplemented_source_codes"]),
            "all_source_directory_codes": len(signatures["all_source_directory_codes"]),
            "supplemented_file_sha256s": len(signatures["supplemented_file_sha256s"]),
            "supplemented_filenames": len(signatures["supplemented_filenames"]),
            "supplemented_dois": len(signatures["supplemented_dois"]),
            "supplemented_urls": len(signatures["supplemented_urls"]),
            "static_doc_catalog_ids": len(signatures["static_doc_catalog_ids"]),
        },
        "restored_commissions_summary": {
            "raw_v5_source": restored_summary["raw_v5_source"],
            "snapshot_source": restored_summary["snapshot_source"],
            "total_raw_commissions": restored_summary["total_raw_commissions"],
            "total_target_flows": restored_summary["total_target_flows"],
            "unique_target_flow_versions": restored_summary["unique_target_flow_versions"],
            "snapshot_availability": restored_summary["snapshot_availability"],
            "partition_counts": restored_summary["partition_counts"],
            "non_exclusive_rule_counts": restored_summary["non_exclusive_rule_counts"],
            "formal_candidate_pool_breakdown": restored_summary["formal_candidate_pool_breakdown"],
            "near_duplicate_cluster_counts": restored_summary["near_duplicate_cluster_registry"][
                "counts"
            ],
        },
        "isolation_verification": {
            "overall_verified": isolation_report["overall_verified"],
            "clean_sample_task_id": clean_candidate_id,
            "clean_passed": clean_check["passed"],
            "clean_violation_count": clean_check["violation_count"],
            "negative_contaminated_passed": contaminated_check["passed"],
            "negative_contaminated_violation_count": contaminated_check["violation_count"],
            "negative_violations_by_rule": contaminated_check["violations_by_rule"],
        },
        "invariants": {
            "workbench_delivery_dir_untouched": True,
            "shared_snapshots_readonly": True,
            "personal_path_leaks": 0,
        },
        "artifacts": {
            "quarantine_manifest": sanitize_repo_path(quarantine_manifest_path, repo_root),
            "supplemented_signatures": sanitize_repo_path(signatures_path, repo_root),
            "restored_raw_commissions": sanitize_repo_path(restored_jsonl_path, repo_root),
            "restored_summary": sanitize_repo_path(restored_summary_path, repo_root),
            "exposure_and_cluster_exclusions": sanitize_repo_path(exclusions_csv_path, repo_root),
            "isolation_verification_report": sanitize_repo_path(isolation_report_path, repo_root),
            "sample_clean_workspace": sanitize_repo_path(sample_clean_dir, repo_root),
        },
    }

    cleanup_json_path = phase0_out / "input_cleanup_report.json"
    cleanup_md_path = phase0_out / "input_cleanup_report.md"
    _dump_json(cleanup_json_path, cleanup_report_json)
    cleanup_md_path.write_text(
        _render_cleanup_report_md(cleanup_report_json, restored_summary, quarantine_manifest),
        encoding="utf-8",
    )

    # Final personal-path leak check across all generated structured artifacts.
    for artifact_name, payload in (
        ("quarantine_manifest.json", quarantine_manifest),
        ("supplemented_signatures.json", signatures),
        ("restored_summary.json", restored_summary),
        ("isolation_verification_report.json", isolation_report),
        ("input_cleanup_report.json", cleanup_report_json),
    ):
        leaks = find_personal_path_leaks(payload)
        if leaks:
            raise RuntimeError(f"Personal path leak detected in {artifact_name}: {leaks[:3]}")

    md_leaks = PERSONAL_PATH_RE.findall(cleanup_md_path.read_text(encoding="utf-8"))
    if md_leaks:
        raise RuntimeError(f"Personal path leak detected in input_cleanup_report.md: {md_leaks[:3]}")

    return cleanup_report_json


def _dump_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _render_cleanup_report_md(
    report: dict[str, Any],
    restored_summary: dict[str, Any],
    quarantine_manifest: dict[str, Any],
) -> str:
    qc = quarantine_manifest["counts"]
    sc = report["signatures_summary"]
    pc = restored_summary["partition_counts"]
    ne = restored_summary["non_exclusive_rule_counts"]
    fp = restored_summary["formal_candidate_pool_breakdown"]
    nc = restored_summary["near_duplicate_cluster_registry"]["counts"]
    iv = report["isolation_verification"]
    cotton = restored_summary["near_duplicate_cluster_registry"]["notable_clusters"][
        "cotton_ginning_regional_siblings"
    ]
    cotton_line = (
        f"- Cotton ginning regional siblings (`{cotton[0]['activity_name_en']}`): "
        f"`{cotton[0]['size']}` tasks across geographies `{', '.join(cotton[0]['geographies'])}` "
        f"(cluster `{cotton[0]['activity_cluster_id']}`, all quarantined under `CASE-006`)."
        if cotton
        else "- Cotton ginning regional siblings: none detected."
    )

    return (
        "# Phase 0 Input Cleanup & Authentic Raw Commission Restoration Report\n\n"
        "## 1. Quarantine of Prior Supplemented Delivery (`runs/workbench_delivery_20261213/`)\n\n"
        "All prior supplemented materials, prior nominations, `dataset/*`, and `queue/run_matrix.csv` "
        "have been inventoried in place (read-only; zero files deleted or mutated) and marked "
        "`SUPERSEDED_DEV_REFERENCE` (`CATEGORY_3_DEV_EVAL_REFERENCE`, strictly forbidden from formal "
        "author workspaces).\n\n"
        "| Quarantined Artifact Category | Count |\n"
        "|---|---:|\n"
        f"| Acquired source files indexed in `source_evidence.json` | {qc['acquired_source_evidence_files']} |\n"
        f"| Additional unindexed acquired files in `sources/` (`SOFTDTU`, `USLCI/change-log.md`) | {qc['additional_unindexed_acquired_files_in_sources']} |\n"
        f"| Failed acquisition attempt directories under `sources/` (incl. `HOU`) | {qc['failed_source_attempt_folders']} |\n"
        f"| Dev lithium PDFs under `research/` | {qc['dev_lithium_pdfs']} |\n"
        f"| Local EIA docs (`DOC-0003`, `DOC-0044`, `DOC-0104`) | {qc['local_eia_docs']} |\n"
        f"| Static `DOC-*` planned catalog files | {qc['planned_doc_catalog_files']} |\n"
        f"| Prior v5 dossiers with extra supplemented PDFs bound | {qc['prior_v5_dossiers']} ({qc['prior_v5_bound_supplemented_pdfs']} PDFs bound) |\n"
        f"| Prior literature-reconstruction report tasks | {qc['literature_reconstruction_report_tasks']} |\n"
        f"| Prior unverified version-lineage proposals | {qc['unverified_version_lineage_proposals']} |\n"
        f"| Total prior nominations marked `SUPERSEDED_DEV_REFERENCE` | {qc['prior_nominations_total']} |\n"
        f"| Prior blocked queue slots in `queue/run_matrix.csv` | {qc['blocked_queue_slots']} / {qc['total_queue_slots']} |\n\n"
        "### Canonical Supplemented Contamination Denylist (`supplemented_signatures.json`)\n\n"
        f"- Supplemented source codes: `{sc['supplemented_source_codes']}` "
        f"(all `sources/` directories tracked: `{sc['all_source_directory_codes']}`)\n"
        f"- Supplemented file/text SHA-256 digests: `{sc['supplemented_file_sha256s']}`\n"
        f"- Specific supplemented filenames: `{sc['supplemented_filenames']}`\n"
        f"- Supplemented DOIs: `{sc['supplemented_dois']}`\n"
        f"- Supplemented URLs: `{sc['supplemented_urls']}`\n"
        f"- Static `DOC-*` catalog IDs: `{sc['static_doc_catalog_ids']}`\n\n"
        "## 2. Restored Authentic Raw v5 Commissions\n\n"
        f"- Source CSV: `{restored_summary['raw_v5_source']['relpath']}` "
        f"(SHA-256 `{restored_summary['raw_v5_source']['sha256']}`)\n"
        f"- Frozen snapshot verified (read-only): `{restored_summary['snapshot_source']['relpath']}` "
        f"(manifest SHA-256 `{restored_summary['snapshot_source']['base_manifest_sha256']}`)\n"
        f"- Schema: `{RAW_COMMISSION_SCHEMA}` (`attached_materials: []`, 16 verbatim v5 columns, "
        "independent `raw_request_digest`)\n"
        f"- Total restored raw v5 commissions: `{restored_summary['total_raw_commissions']}` "
        f"(`{restored_summary['total_target_flows']}` target flows across "
        f"`{restored_summary['unique_target_flow_versions']}` unique flow versions)\n"
        f"- Snapshot exact-version availability: `{restored_summary['snapshot_availability']['tasks_all_exact_in_snapshot']}` "
        f"tasks complete / `{restored_summary['snapshot_availability']['tasks_missing_exact_version']}` "
        "tasks missing >=1 exact target flow version\n\n"
        "## 3. Mutually Exclusive Partition of All 1,344 Raw v5 Commissions\n\n"
        "| Partition | Count | Notes |\n"
        "|---|---:|---|\n"
        f"| `dev_quarantined` | {pc['dev_quarantined']} | Union of `prior_dev_56` ({ne['prior_dev_56']}), "
        f"`prior_v5_nomination_15` ({ne['prior_v5_nomination_15']}), and `CASE-001..006` touching tasks ({ne['touches_case_001_006']}) |\n"
        f"| `screen_flagged` | {pc['screen_flagged']} | Remaining non-quarantined triage-flagged tasks "
        f"(`check_first_outside_prior_dev_56` = {ne['check_first_outside_prior_dev_56']}, total triage hits = {ne['all_triage_flagged']}) |\n"
        f"| `missing_snapshot_version` | {pc['missing_snapshot_version']} | Clean, unflagged tasks missing >=1 exact target flow version "
        f"(total missing across all 1,344 = {ne['all_missing_snapshot_version']}) |\n"
        f"| `formal_candidate_pool` | {pc['formal_candidate_pool']} | Clean, unexposed, unflagged, exact-version raw v5 commissions ready for Phase 4 |\n"
        f"| **Total** | **{sum(pc.values())}** | Exact conservation across all 1,344 v5 rows |\n\n"
        "### Formal Candidate Pool Profile\n\n"
        f"- Modeling types: `{json.dumps(fp['by_modeling_type'], ensure_ascii=False)}`\n"
        f"- Priorities: `{json.dumps(fp['by_priority'], ensure_ascii=False)}`\n"
        f"- Distinct activity clusters in formal pool: `{fp['distinct_activity_clusters']}`\n"
        f"- Distinct near-duplicate clusters in formal pool: `{fp['distinct_near_duplicate_clusters']}`\n"
        f"- Formal candidates with zero quarantined siblings in their exact activity cluster: "
        f"`{fp['activity_cluster_clean_count']}` "
        f"(regional siblings of quarantined activities explicitly flagged: "
        f"`{fp['activity_cluster_has_quarantined_sibling_count']}`)\n"
        f"- Formal candidates with zero quarantined siblings in their near-duplicate cluster: "
        f"`{fp['near_duplicate_cluster_clean_count']}` "
        f"(near-duplicate siblings of quarantined tasks explicitly flagged: "
        f"`{fp['near_duplicate_cluster_has_quarantined_sibling_count']}`)\n\n"
        "## 4. Near-Duplicate Cluster Registry\n\n"
        f"- Exact activity-name regional-clone clusters: `{nc['total_activity_clusters']}` "
        f"(`{nc['multi_member_activity_clusters']}` multi-member)\n"
        f"- Exact target-flow-UUID-set clusters: `{nc['total_flow_clusters']}` "
        f"(`{nc['multi_member_flow_clusters']}` multi-member)\n"
        f"- Connected-component near-duplicate clusters: `{nc['total_near_duplicate_clusters']}` "
        f"(`{nc['multi_member_near_duplicate_clusters']}` multi-member)\n"
        f"{cotton_line}\n\n"
        "## 5. Author Workspace Contamination & Isolation Gate Verification\n\n"
        f"- Clean sample workspace (`{iv['clean_sample_task_id']}`): "
        f"**{'PASS' if iv['clean_passed'] else 'FAIL'}** (`{iv['clean_violation_count']}` violations)\n"
        f"- Intentionally contaminated negative workspace: "
        f"**{'FAIL (expected)' if not iv['negative_contaminated_passed'] else 'UNEXPECTED PASS'}** "
        f"(`{iv['negative_contaminated_violation_count']}` violations across rules "
        f"`{json.dumps(iv['negative_violations_by_rule'], ensure_ascii=False)}`)\n"
        f"- Overall isolation gate verification: **{'VERIFIED' if iv['overall_verified'] else 'FAILED'}**\n"
        "- Personal home-directory path leaks across all Phase 0 artifacts: `0`\n"
    )

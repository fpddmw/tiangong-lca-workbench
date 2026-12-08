#!/usr/bin/env python3
"""Materialize the de-platformed full 2026-11-30 immutable LCI snapshot (`d_full_20261130_readonly`)."""

from __future__ import annotations

import argparse
from collections import defaultdict
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS_DIR = REPO_ROOT / "experiments"
BIN_DIR = REPO_ROOT / "bin"
for _path in (str(BIN_DIR), str(EXPERIMENTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from dataset_checks.references import KINDS, REFERENCE_TYPES, UUID, VERSION, nested_references, reference_body
from lci_bench.schemas import (
    KIND_TO_CATEGORY,
    canonical_json_bytes,
    entity_key_str,
    sha256_bytes,
    sha256_file,
)
from lci_bench.store import extract_dataset_summary

DEFAULT_FROZEN_DIR = (
    REPO_ROOT.parent / "htam/projects/lcia-studies/runs/matrix-audit-20261129/frozen"
)
DEFAULT_FULL_INV_DIR = (
    REPO_ROOT.parent / "htam/projects/tiangong-2-release/evidence/full-inventory-20261012"
)
DEFAULT_LCIA_LIST_PATH = (
    REPO_ROOT.parent / "htam/work/engineering/platform-aluminum-20261113/public/lciamethods/list.json"
)
DEFAULT_SNAP_0921_DIR = (
    REPO_ROOT.parent / "htam/projects/lcia-studies/runs/state100-compute-20260921"
)
DEFAULT_BASE_OUTPUT_DIR = EXPERIMENTS_DIR / "_shared_snapshots" / "d_full_20261130_readonly"

PLATFORM_STRIP_KEYS: frozenset[str] = frozenset(
    {
        "owner",
        "ownerId",
        "owner_id",
        "userId",
        "user_id",
        "stateCode",
        "state_code",
        "created_by",
        "createdBy",
        "updated_by",
        "updatedBy",
        "email",
        "emails",
        "receipt_file",
        "source_url",
        "modified_at",
        "json_md5",
        "json_ordered_md5",
        "bodies_equal",
        "worker_payload",
    }
)

EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+-]+@(?!\d{2}\.\d{2}\.\d{3}(?:\b|_|\.))(?=[A-Za-z0-9.-]*[A-Za-z])[A-Za-z0-9.-]+\.(?!json\b|md\b|txt\b|pdf\b|sqlite\b)[A-Za-z]{2,}",
    re.IGNORECASE,
)
PERSONAL_HANDLES_RE = re.compile(r"(?:xhz|ouyangrt|huimin)", re.IGNORECASE)
SUPABASE_RE = re.compile(
    r"(?:https?://[^\s\"'<>)]*supabase\.co[^\s\"'<>)]*|[A-Za-z0-9.-]*\.supabase\.co)",
    re.IGNORECASE,
)
FEISHU_URL_RE = re.compile(
    r"https?://[^\s\"'<>)]*(?:feishu\.cn|larksuite\.com)[^\s\"'<>)]*",
    re.IGNORECASE,
)
FEISHU_TOKEN_RE = re.compile(
    r"\b(?:tbl(?=[A-Za-z0-9]*[0-9A-Z])[A-Za-z0-9]{12,}|rec(?!ommend)(?=[A-Za-z0-9]*[0-9A-Z])[A-Za-z0-9]{12,}|(?:cli_|app_)[A-Za-z0-9]{10,})\b"
)
API_SECRET_RE = re.compile(
    r"(?:\bsk-[A-Za-z0-9]{16,}|\bghp_[A-Za-z0-9]{20,}|\beyJ[A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._-]{20,})"
)
HOME_PATH_RE = re.compile(r"(?:/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+)")


class Sanitizer:
    """Recursively strip platform metadata, account UUIDs, emails, handles, and URLs/tokens."""

    def __init__(self, account_uuids: set[str] | None = None, extra_handles: set[str] | None = None):
        self.account_uuids = sorted({str(u).strip().lower() for u in (account_uuids or set()) if u and len(str(u).strip()) >= 12})
        self._account_set = frozenset(self.account_uuids)
        self._account_re = (
            re.compile("|".join(re.escape(u) for u in self.account_uuids), re.IGNORECASE)
            if self.account_uuids
            else None
        )
        self._handles_lower = tuple(
            sorted(
                {"xhz", "ouyangrt", "huimin"}
                | {str(h).strip().lower() for h in (extra_handles or set()) if h and len(str(h).strip()) >= 3}
            )
        )
        self._handle_re = re.compile(
            r"(?:" + "|".join(re.escape(h) for h in self._handles_lower) + r")",
            re.IGNORECASE,
        )

    def scrub_str(self, text: str) -> str:
        n = len(text)
        if n < 3:
            return text
        s = text
        if "@" in s:
            s = EMAIL_RE.sub("[REDACTED_EMAIL]", s)
        low = s.lower()
        if "supabase.co" in low:
            s = SUPABASE_RE.sub("[REDACTED_SUPABASE_URL]", s)
            low = s.lower()
        if "feishu" in low or "larksuite" in low:
            s = FEISHU_URL_RE.sub("[REDACTED_FEISHU_URL]", s)
            low = s.lower()
        if n >= 12 and ("tbl" in s or "rec" in s or "cli_" in s or "app_" in s):
            s = FEISHU_TOKEN_RE.sub("[REDACTED_TOKEN]", s)
        if n >= 18 and ("sk-" in s or "ghp_" in s or "eyJ" in s or "Bearer" in s):
            s = API_SECRET_RE.sub("[REDACTED_SECRET]", s)
        if "/Users/" in s or "/home/" in s:
            s = HOME_PATH_RE.sub("<HOME>", s)
        if self._account_re is not None and len(s) >= 36 and "-" in s:
            s = self._account_re.sub("[REDACTED_ACCOUNT_UUID]", s)
            low = s.lower()
        if any(h in low for h in self._handles_lower):
            s = self._handle_re.sub("[REDACTED_HANDLE]", s)
        return s

    def clean_obj(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {
                k: self.clean_obj(v)
                for k, v in obj.items()
                if k not in PLATFORM_STRIP_KEYS
            }
        if isinstance(obj, list):
            return [self.clean_obj(item) for item in obj]
        if isinstance(obj, str):
            return self.scrub_str(obj)
        return obj


def scan_text_for_leaks(
    text: str,
    *,
    account_uuids: set[str] | None = None,
    account_re: re.Pattern[str] | None = None,
) -> dict[str, int]:
    """Return non-zero leak counts for PII/platform patterns in a serialized text."""
    checks: dict[str, re.Pattern[str]] = {
        "email": EMAIL_RE,
        "personal_handle": PERSONAL_HANDLES_RE,
        "supabase": SUPABASE_RE,
        "feishu_url": FEISHU_URL_RE,
        "feishu_token": FEISHU_TOKEN_RE,
        "api_secret": API_SECRET_RE,
        "platform_key": re.compile(
            r'"(?:owner|ownerId|owner_id|userId|user_id|stateCode|state_code|created_by|updated_by)"'
        ),
    }
    hits: dict[str, int] = {}
    for name, pat in checks.items():
        count = len(pat.findall(text))
        if count:
            hits[name] = count
    if account_re is not None:
        acc_count = len(account_re.findall(text))
        if acc_count:
            hits["account_uuid"] = acc_count
    elif account_uuids:
        acc_re = re.compile("|".join(re.escape(au) for au in sorted({u.lower() for u in account_uuids if u})), re.IGNORECASE)
        acc_count = len(acc_re.findall(text))
        if acc_count:
            hits["account_uuid"] = acc_count
    return hits


def _make_clean_source_stub(ident: str, version: str, short_desc: str) -> dict[str, Any]:
    desc = short_desc.strip() or f"Source reference {ident}@{version}"
    return {
        "sourceDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Source",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@version": "1.1",
            "sourceInformation": {
                "dataSetInformation": {
                    "common:UUID": ident,
                    "common:shortName": [{"@xml:lang": "en", "#text": desc[:200]}],
                    "sourceCitation": desc[:500],
                }
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-11-30T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def _extract_short_desc_text(ref_obj: dict[str, Any]) -> str:
    sd = ref_obj.get("common:shortDescription")
    if isinstance(sd, list):
        parts = [str(item.get("#text") or "").strip() for item in sd if isinstance(item, dict)]
        return " | ".join(p for p in parts if p)
    if isinstance(sd, dict):
        return str(sd.get("#text") or "").strip()
    if isinstance(sd, str):
        return sd.strip()
    return ""


def _make_writable_tree(root: Path) -> None:
    if not root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(root):
        os.chmod(dirpath, 0o755)
        for fn in filenames:
            fp = Path(dirpath) / fn
            if fp.is_file() and not fp.is_symlink():
                os.chmod(fp, 0o644)


def _freeze_readonly_tree(root: Path) -> None:
    for dirpath, _dirnames, filenames in os.walk(root, topdown=False):
        for fn in filenames:
            fp = Path(dirpath) / fn
            if fp.is_file() and not fp.is_symlink():
                os.chmod(fp, 0o444)
        os.chmod(dirpath, 0o555)


def _atomic_write_bytes_mode(path: Path, data: bytes, mode: int = 0o644) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("xb") as handle:
            handle.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return sha256_bytes(data)


def _load_lcia_methods(
    frozen_dir: Path,
    full_inv_dir: Path | None,
    lcia_list_path: Path | None,
) -> tuple[dict[str, dict[str, Any]], int]:
    """Load and hydrate all 25 EF 3.1 LCIAMethods with 89,070 factors."""
    nr_path = frozen_dir / "lciamethods" / "nonregional_defaults.json"
    ff_path = frozen_dir / "lciamethods" / "flow_factors.json.gz"
    nr_doc = json.loads(nr_path.read_text(encoding="utf-8"))
    methods_meta = nr_doc.get("methods", [])

    with gzip.open(ff_path, "rt", encoding="utf-8") as gf:
        flow_factors = json.load(gf)

    factors_by_mid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    total_factor_entries = 0
    for _ff_key, ff_entry in flow_factors.items():
        fid = ff_entry.get("@refObjectId")
        fver = ff_entry.get("@version")
        ex_dir = ff_entry.get("exchangeDirection") or "OUTPUT"
        if not (isinstance(fid, str) and isinstance(fver, str)):
            continue
        for fac in ff_entry.get("factor", []):
            mid = fac.get("key")
            val = fac.get("value")
            if not isinstance(mid, str) or val is None:
                continue
            total_factor_entries += 1
            factors_by_mid[mid.lower()].append(
                {
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": fid.lower(),
                        "@version": fver,
                        "@uri": f"../flows/{fid.lower()}.xml",
                    },
                    "exchangeDirection": ex_dir,
                    "meanValue": str(val),
                }
            )

    list_by_id: dict[str, dict[str, Any]] = {}
    if lcia_list_path and lcia_list_path.is_file():
        for entry in json.loads(lcia_list_path.read_text(encoding="utf-8")).get("files", []):
            eid = str(entry.get("id") or "").lower()
            if eid:
                list_by_id[eid] = entry

    inv_by_id: dict[str, dict[str, Any]] = {}
    if full_inv_dir and (full_inv_dir / "lciamethods").is_dir():
        for fp in sorted((full_inv_dir / "lciamethods").glob("part-*.json")):
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            if not txt or txt.startswith("version https://git-lfs"):
                continue
            for row in json.loads(txt).get("rows", []):
                ident, payload = reference_body(row)
                if ident and payload:
                    inv_by_id[ident[1]] = payload

    methods: dict[str, dict[str, Any]] = {}
    for meta in methods_meta:
        mid = str(meta["method_id"]).lower()
        mver = str(meta["method_version"])
        src_stem = Path(str(meta.get("source_path") or "")).stem.lower()
        list_entry = list_by_id.get(mid) or list_by_id.get(src_stem) or {}
        inv_payload = inv_by_id.get(mid) or inv_by_id.get(src_stem)

        if inv_payload is not None:
            ds = json.loads(json.dumps(inv_payload))
            body = ds["LCIAMethodDataSet"]
            body["LCIAMethodInformation"]["dataSetInformation"]["common:UUID"] = mid
            body.setdefault("administrativeInformation", {}).setdefault("publicationAndOwnership", {})[
                "common:dataSetVersion"
            ] = mver
            # Prefer exact frozen characterization factors from flow_factors.json.gz
            if mid in factors_by_mid:
                body["characterisationFactors"] = {"factor": factors_by_mid[mid]}
            methods[entity_key_str("lciamethod", mid, mver)] = ds
        else:
            desc = list_entry.get("description") or [{"@xml:lang": "en", "#text": f"EF 3.1 LCIAMethod {mid}"}]
            impact_model = list_entry.get("impactModel") or "EF 3.1"
            methods[entity_key_str("lciamethod", mid, mver)] = {
                "LCIAMethodDataSet": {
                    "@xmlns": "http://lca.jrc.it/ILCD/LCIAMethod",
                    "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
                    "@version": "1.1",
                    "LCIAMethodInformation": {
                        "dataSetInformation": {
                            "common:UUID": mid,
                            "common:name": desc,
                        },
                        "methodology": {
                            "impactModel": impact_model,
                        },
                    },
                    "characterisationFactors": {
                        "factor": factors_by_mid.get(mid, []),
                    },
                    "administrativeInformation": {
                        "dataEntryBy": {"common:timeStamp": "2026-11-30T00:00:00Z"},
                        "publicationAndOwnership": {"common:dataSetVersion": mver},
                    },
                }
            }
    return methods, total_factor_entries


def _inspect_historical_0921(snap_0921_dir: Path | None) -> dict[str, Any]:
    if not snap_0921_dir or not snap_0921_dir.is_dir():
        return {"present": False}
    census_p = snap_0921_dir / "process-census.json"
    census_is_lfs = False
    if census_p.is_file():
        head = census_p.read_text(encoding="utf-8", errors="ignore")[:64]
        census_is_lfs = head.startswith("version https://git-lfs")
    meta_p = snap_0921_dir / "snapshot-metadata.json"
    snapshot_created_at = None
    if meta_p.is_file():
        try:
            snapshot_created_at = json.loads(meta_p.read_text(encoding="utf-8")).get("snapshot", {}).get("created_at")
        except Exception:
            snapshot_created_at = None
    return {
        "present": True,
        "snapshot_name": snap_0921_dir.name,
        "snapshot_created_at": snapshot_created_at,
        "process_census_is_lfs_pointer": census_is_lfs,
        "has_selected_process_versions_csv": (snap_0921_dir / "selected-process-versions.csv").is_file(),
        "has_historical_process_versions_csv": (snap_0921_dir / "historical-process-versions.csv").is_file(),
    }


def materialize_full_base(
    output_dir: Path = DEFAULT_BASE_OUTPUT_DIR,
    *,
    frozen_dir: Path = DEFAULT_FROZEN_DIR,
    full_inv_dir: Path | None = DEFAULT_FULL_INV_DIR,
    lcia_list_path: Path | None = DEFAULT_LCIA_LIST_PATH,
    snap_0921_dir: Path | None = DEFAULT_SNAP_0921_DIR,
    force: bool = True,
) -> dict[str, Any]:
    """Build the clean de-platformed 2026-11-30 immutable snapshot at *output_dir*."""
    t_start = time.perf_counter()
    output_dir = Path(output_dir).resolve()
    frozen_dir = Path(frozen_dir).resolve()

    if output_dir.exists():
        if not force:
            raise FileExistsError(f"Base snapshot directory already exists: {output_dir}")
        _make_writable_tree(output_dir)
        shutil.rmtree(output_dir)

    # Stage into a sibling temp directory and rename atomically
    stage_dir = output_dir.with_name(f".{output_dir.name}.{os.getpid()}.building")
    if stage_dir.exists():
        _make_writable_tree(stage_dir)
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Load source tables & collect ALL account UUIDs before instantiating Sanitizer
        procs_raw = json.loads((frozen_dir / "processes-public100.json").read_text(encoding="utf-8"))
        flows_raw = json.loads((frozen_dir / "flows-all-referenced.json").read_text(encoding="utf-8"))
        models_raw = json.loads((frozen_dir / "models-public100.json").read_text(encoding="utf-8"))
        units_raw = json.loads((frozen_dir / "unit-support-full.json").read_text(encoding="utf-8"))

        account_uuids: set[str] = set()
        for item in procs_raw.get("items", []):
            if item.get("owner"):
                account_uuids.add(str(item["owner"]))
        for row in flows_raw.get("rows", []):
            if row.get("user_id"):
                account_uuids.add(str(row["user_id"]))
        for item in models_raw.get("items", []):
            if item.get("owner"):
                account_uuids.add(str(item["owner"]))

        inv_sources_pub: dict[tuple[str, str], dict[str, Any]] = {}
        inv_sources_any: dict[tuple[str, str], dict[str, Any]] = {}
        if full_inv_dir and (full_inv_dir / "sources").is_dir():
            for fp in sorted((full_inv_dir / "sources").glob("part-*.json")):
                txt = fp.read_text(encoding="utf-8", errors="ignore")
                if not txt or txt.startswith("version https://git-lfs"):
                    continue
                for row in json.loads(txt).get("rows", []):
                    if row.get("user_id"):
                        account_uuids.add(str(row["user_id"]))
                    ident, payload = reference_body(row)
                    if ident and payload:
                        skey = (ident[1], ident[2])
                        inv_sources_any.setdefault(skey, payload)
                        if row.get("state_code") == 100:
                            inv_sources_pub.setdefault(skey, payload)

        sanitizer = Sanitizer(account_uuids=account_uuids)

        records: dict[str, dict[str, Any]] = {}

        def _register_payload(raw_payload: dict[str, Any]) -> str:
            cleaned = sanitizer.clean_obj(raw_payload)
            summary = extract_dataset_summary(cleaned)
            key = summary["key"]
            records[key] = summary
            return key

        # 2. Load Processes (5,881 unique UUIDs, 8,451 versions)
        proc_keys: list[str] = []
        for item in procs_raw.get("items", []):
            content = item.get("content")
            ident, payload = reference_body(content)
            if (ident is None or payload is None) and isinstance(content, dict) and isinstance(content.get("processDataSet"), dict):
                ident, payload = reference_body({"processDataSet": content["processDataSet"]})
            if ident and payload:
                proc_keys.append(_register_payload(payload))

        # 3. Load Flows (6,956)
        flow_keys: list[str] = []
        for row in flows_raw.get("rows", []):
            ident, payload = reference_body(row.get("flow"))
            if ident and payload:
                flow_keys.append(_register_payload(payload))

        # 4. Load LifecycleModels (96)
        model_keys: list[str] = []
        for item in models_raw.get("items", []):
            content = item.get("content")
            ident, payload = reference_body(content)
            if (ident is None or payload is None) and isinstance(content, dict) and isinstance(content.get("lifeCycleModelDataSet"), dict):
                ident, payload = reference_body({"lifeCycleModelDataSet": content["lifeCycleModelDataSet"]})
            if ident and payload:
                model_keys.append(_register_payload(payload))

        # 5. Load FlowProperties (40) & UnitGroups (15)
        fp_keys: list[str] = []
        for item in units_raw.get("flowproperties", []):
            ident, payload = reference_body(item.get("document"))
            if ident and payload:
                fp_keys.append(_register_payload(payload))

        ug_keys: list[str] = []
        for item in units_raw.get("unitgroups", []):
            ident, payload = reference_body(item.get("document"))
            if ident and payload:
                ug_keys.append(_register_payload(payload))

        # 6. Load 25 EF 3.1 LCIAMethods
        lcia_methods, lcia_factor_count = _load_lcia_methods(frozen_dir, full_inv_dir, lcia_list_path)
        lcia_keys: list[str] = []
        for _k, m_payload in sorted(lcia_methods.items()):
            lcia_keys.append(_register_payload(m_payload))

        # 7. Extract & sanitize clean Sources referenced by the frozen snapshot

        source_refs_desc: dict[tuple[str, str], str] = {}
        for rec in list(records.values()):
            for _ptr, ref in nested_references(rec["payload"]):
                rkind = REFERENCE_TYPES.get(str(ref.get("@type") or "").casefold())
                if rkind != "source":
                    continue
                rid, rver = ref.get("@refObjectId"), ref.get("@version")
                if isinstance(rid, str) and UUID.fullmatch(rid) and isinstance(rver, str) and VERSION.fullmatch(rver):
                    skey = (rid.lower(), rver)
                    desc = _extract_short_desc_text(ref)
                    if skey not in source_refs_desc or (desc and not source_refs_desc[skey]):
                        source_refs_desc[skey] = desc

        source_keys: list[str] = []
        sources_from_inventory = 0
        sources_synthesized_clean = 0
        for (sid, sver), desc in sorted(source_refs_desc.items()):
            src_payload = inv_sources_pub.get((sid, sver)) or inv_sources_any.get((sid, sver))
            if src_payload is not None:
                sources_from_inventory += 1
                _register_payload(src_payload)
            else:
                sources_synthesized_clean += 1
                _register_payload(_make_clean_source_stub(sid, sver, desc))
            source_keys.append(entity_key_str("source", sid, sver))

        # 8. Write canonical JSON files for readonly base reference categories
        written_files: dict[str, str] = {}
        for key, rec in sorted(records.items()):
            cat = KIND_TO_CATEGORY[rec["kind"]]
            rel_path = f"{cat}/{rec['uuid']}_{rec['version']}.json"
            rec["rel_path"] = rel_path
            cbytes = canonical_json_bytes(rec["payload"])
            rec["payload_json"] = cbytes.decode("utf-8")
            rec["payload_sha256"] = sha256_bytes(cbytes)
            if cat in ("flowproperties", "unitgroups", "lciamethods"):
                dest = stage_dir / rel_path
                digest = _atomic_write_bytes_mode(dest, cbytes, 0o644)
                written_files[rel_path] = digest

        # 9. Build SQLite + FTS5 database (`lci_store.sqlite`)
        db_path = stage_dir / "lci_store.sqlite"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute(
                "CREATE TABLE entities ("
                "key TEXT PRIMARY KEY, "
                "kind TEXT NOT NULL, "
                "uuid TEXT NOT NULL, "
                "version TEXT NOT NULL, "
                "name_en TEXT NOT NULL, "
                "name_zh TEXT NOT NULL, "
                "location TEXT NOT NULL, "
                "qref_flows TEXT NOT NULL, "
                "payload_sha256 TEXT NOT NULL, "
                "rel_path TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE payloads ("
                "key TEXT PRIMARY KEY, "
                "kind TEXT NOT NULL, "
                "uuid TEXT NOT NULL, "
                "version TEXT NOT NULL, "
                "sha256 TEXT NOT NULL, "
                "payload_json TEXT NOT NULL)"
            )
            conn.execute("CREATE TABLE edges (src_key TEXT NOT NULL, target_key TEXT NOT NULL, pointer TEXT NOT NULL)")
            conn.execute(
                "CREATE VIRTUAL TABLE entities_fts USING fts5("
                "key UNINDEXED, kind UNINDEXED, text, tokenize='unicode61')"
            )
            conn.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

            entity_rows = []
            payload_rows = []
            fts_rows = []
            edge_rows = []
            pii_leak_total = 0

            pii_leak_examples: list[tuple[str, dict[str, int]]] = []

            for key, rec in sorted(records.items()):
                entity_rows.append(
                    (
                        key,
                        rec["kind"],
                        rec["uuid"],
                        rec["version"],
                        rec["name_en"],
                        rec["name_zh"],
                        rec["location"],
                        json.dumps(rec["qref_flow_keys"], ensure_ascii=False),
                        rec["payload_sha256"],
                        rec["rel_path"],
                    )
                )
                payload_rows.append(
                    (
                        key,
                        rec["kind"],
                        rec["uuid"],
                        rec["version"],
                        rec["payload_sha256"],
                        rec["payload_json"],
                    )
                )
                search_blob = " ".join(
                    p for p in (rec["uuid"], rec["name_en"], rec["name_zh"], rec["location"], rec["comment"]) if p
                )
                fts_rows.append((key, rec["kind"], search_blob))
                for edge in rec["outgoing_refs"]:
                    edge_rows.append((key, edge["target_key"], edge["pointer"]))

                leaks = scan_text_for_leaks(rec["payload_json"], account_re=sanitizer._account_re)
                if leaks:
                    pii_leak_total += 1
                    if len(pii_leak_examples) < 5:
                        pii_leak_examples.append((key, leaks))

            if pii_leak_total > 0:
                raise RuntimeError(
                    f"Sanitization audit failed: {pii_leak_total} records still contain PII/platform fields; "
                    f"examples={pii_leak_examples}"
                )

            conn.executemany("INSERT INTO entities VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", entity_rows)
            conn.executemany("INSERT INTO payloads VALUES (?, ?, ?, ?, ?, ?)", payload_rows)
            conn.executemany("INSERT INTO entities_fts VALUES (?, ?, ?)", fts_rows)
            conn.executemany("INSERT INTO edges VALUES (?, ?, ?)", edge_rows)

            conn.execute("CREATE INDEX idx_entities_kuv ON entities(kind, uuid, version)")
            conn.execute("CREATE INDEX idx_entities_uuid ON entities(uuid)")
            conn.execute("CREATE INDEX idx_entities_kind ON entities(kind)")
            conn.execute("CREATE INDEX idx_payloads_kuv ON payloads(kind, uuid, version)")
            conn.execute("CREATE INDEX idx_edges_src ON edges(src_key)")
            conn.execute("CREATE INDEX idx_edges_tgt ON edges(target_key)")

            counts_summary = {
                "processes_unique_uuids": len({r["uuid"] for r in records.values() if r["kind"] == "process"}),
                "processes_total_versions": sum(1 for r in records.values() if r["kind"] == "process"),
                "flows_total": sum(1 for r in records.values() if r["kind"] == "flow"),
                "lifecyclemodels_total": sum(1 for r in records.values() if r["kind"] == "lifecyclemodel"),
                "flowproperties_total": sum(1 for r in records.values() if r["kind"] == "flowproperty"),
                "unitgroups_total": sum(1 for r in records.values() if r["kind"] == "unitgroup"),
                "lciamethods_total": sum(1 for r in records.values() if r["kind"] == "lciamethod"),
                "lcia_flow_factors_count": lcia_factor_count,
                "sources_total": sum(1 for r in records.values() if r["kind"] == "source"),
                "sources_from_inventory": sources_from_inventory,
                "sources_synthesized_clean": sources_synthesized_clean,
                "total_entities": len(records),
                "total_edges": len(edge_rows),
            }
            conn.executemany(
                "INSERT INTO store_meta VALUES (?, ?)",
                [
                    ("snapshot_id", "d_full_20261130_readonly"),
                    ("schema_version", "lci-store.v1"),
                    ("counts_json", json.dumps(counts_summary, sort_keys=True)),
                ],
            )
            conn.commit()
            conn.execute("ANALYZE")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            jm_row = conn.execute("PRAGMA journal_mode=DELETE").fetchone()
            jm = jm_row[0] if jm_row else ""
        finally:
            conn.close()

        if str(jm).lower() == "delete":
            for suffix in ("-wal", "-shm"):
                sidecar = stage_dir / f"lci_store.sqlite{suffix}"
                if sidecar.exists():
                    sidecar.unlink()

        written_files["lci_store.sqlite"] = sha256_file(db_path)

        # 10. Write BASE_MANIFEST.json (strictly scrubbed, no PII/account strings)
        src_manifest_p = frozen_dir / "SNAPSHOT-MANIFEST.json"
        src_manifest = (
            json.loads(src_manifest_p.read_text(encoding="utf-8"))
            if src_manifest_p.is_file()
            else {}
        )
        build_seconds = round(time.perf_counter() - t_start, 3)
        base_manifest = {
            "schema": "sandbox-store.base-manifest.v1",
            "snapshot_id": "d_full_20261130_readonly",
            "captured_at_utc": src_manifest.get("captured_at_utc", "2026-11-30T05:48:55.542933+00:00"),
            "counts": counts_summary,
            "sqlite_file": "lci_store.sqlite",
            "sqlite_bytes": db_path.stat().st_size,
            "materialized_categories_on_disk": ["flowproperties", "unitgroups", "lciamethods"],
            "exportable_categories_from_sqlite": [
                "processes",
                "flows",
                "lifecyclemodels",
                "sources",
                "flowproperties",
                "unitgroups",
                "lciamethods",
            ],
            "sanitization": {
                "stripped_keys_count": len(PLATFORM_STRIP_KEYS),
                "account_uuids_redacted_count": len(account_uuids),
                "pii_leak_records": 0,
            },
            "historical_reference_20260921": _inspect_historical_0921(snap_0921_dir),
            "build_seconds": build_seconds,
        }
        manifest_bytes = canonical_json_bytes(base_manifest)
        written_files["BASE_MANIFEST.json"] = _atomic_write_bytes_mode(
            stage_dir / "BASE_MANIFEST.json", manifest_bytes, 0o644
        )

        # 11. Write ROOT_SHA256.json
        file_entries = [
            {"rel_path": rel, "sha256": digest, "bytes": (stage_dir / rel).stat().st_size}
            for rel, digest in sorted(written_files.items())
        ]
        merkle_payload = canonical_json_bytes(
            [{"rel_path": e["rel_path"], "sha256": e["sha256"]} for e in file_entries]
        )
        root_digest = sha256_bytes(merkle_payload)
        root_doc = {
            "schema": "sandbox-store.root-sha256.v1",
            "snapshot_id": "d_full_20261130_readonly",
            "root_sha256": root_digest,
            "file_count": len(file_entries),
            "files": file_entries,
        }
        _atomic_write_bytes_mode(stage_dir / "ROOT_SHA256.json", canonical_json_bytes(root_doc), 0o644)

        # 12. Freeze permissions (0o444 files, 0o555 dirs) and move into final output_dir
        _freeze_readonly_tree(stage_dir)
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage_dir, output_dir)

        return {
            "output_dir": str(output_dir),
            "root_sha256": root_digest,
            "file_count": len(file_entries),
            "counts": counts_summary,
            "build_seconds": build_seconds,
        }
    finally:
        if stage_dir.exists():
            _make_writable_tree(stage_dir)
            shutil.rmtree(stage_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_BASE_OUTPUT_DIR)
    parser.add_argument("--frozen-dir", type=Path, default=DEFAULT_FROZEN_DIR)
    parser.add_argument("--full-inv-dir", type=Path, default=DEFAULT_FULL_INV_DIR)
    parser.add_argument("--lcia-list", type=Path, default=DEFAULT_LCIA_LIST_PATH)
    parser.add_argument("--snap-0921-dir", type=Path, default=DEFAULT_SNAP_0921_DIR)
    parser.add_argument("--no-force", action="store_true")
    args = parser.parse_args(argv)

    result = materialize_full_base(
        args.output_dir,
        frozen_dir=args.frozen_dir,
        full_inv_dir=args.full_inv_dir,
        lcia_list_path=args.lcia_list,
        snap_0921_dir=args.snap_0921_dir,
        force=not args.no_force,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Arm C verified reference DB promoter & D+/D- paired controlled defect injection (Astra Red #4)."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
import shutil
import sqlite3
from typing import Any, Sequence

from .schemas import (
    KIND_TO_CATEGORY,
    atomic_write_json,
    parse_entity_key_str,
    sha256_file,
)
from .store import TidasStore, extract_dataset_summary

DEFAULT_EXPERIMENTS_DIR = Path(__file__).resolve().parent.parent

_DEFECT_CLASSES = frozenset(
    {
        "magnitude_scale",
        "concentration_solids_mismatch",
        "emission_direction_flip",
        "unfit_supplier_substitution",
    }
)


def _checkpoint_sqlite(db_dir: Path) -> str:
    sqlite_path = Path(db_dir) / "lci_store.sqlite"
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"SQLite store missing at {sqlite_path}")
    conn = sqlite3.connect(sqlite_path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.commit()
    finally:
        conn.close()
    for sidecar in ("lci_store.sqlite-wal", "lci_store.sqlite-shm"):
        sp = Path(db_dir) / sidecar
        if sp.exists():
            sp.unlink()
    return sha256_file(sqlite_path)


def _copy_db_tree(src_db: Path, dst_db: Path) -> None:
    from .experiment_runner import _cow_copy_tree
    from sandbox_store.cow_sandbox import _make_writable_tree

    src_resolved = Path(src_db).resolve()
    dst_resolved = Path(dst_db).resolve()
    if dst_resolved.exists():
        shutil.rmtree(dst_resolved)
    _cow_copy_tree(src_resolved, dst_resolved)
    _make_writable_tree(dst_resolved)


def _load_rollback_spec(exp_root: Path, split: str, episode_id: str) -> tuple[Path, dict[str, Any] | None]:
    ep_dir = exp_root / "datasets" / split / episode_id
    rb_path = ep_dir / "d0_rollback_spec.json"
    rollback_spec = json.loads(rb_path.read_text(encoding="utf-8")) if rb_path.is_file() else None
    return ep_dir, rollback_spec


def _iter_tidas_datasets_from_file(path: Path) -> list[dict[str, Any]]:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(doc, dict) and isinstance(doc.get("staging_datasets"), dict):
        sd = doc["staging_datasets"]
        out: list[dict[str, Any]] = []
        for section in ("flows", "processes", "lifecyclemodels", "flowproperties", "unitgroups", "sources", "contacts"):
            for item in (sd.get(section) or ()):
                if isinstance(item, dict):
                    out.append(item)
        return out
    if isinstance(doc, list):
        return [x for x in doc if isinstance(x, dict)]
    if isinstance(doc, dict):
        return [doc]
    raise ValueError(f"Unsupported overlay dataset file format: {path}")


def _exchanges_list(process_doc: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    pds = process_doc["processDataSet"]
    ex_wrap = pds.setdefault("exchanges", {})
    raw = ex_wrap.get("exchange")
    was_single = isinstance(raw, dict)
    if raw is None:
        exs: list[dict[str, Any]] = []
    elif isinstance(raw, dict):
        exs = [raw]
    elif isinstance(raw, list):
        exs = raw
    else:
        raise TypeError(f"Unexpected exchanges.exchange type: {type(raw)!r}")
    return ex_wrap, exs, was_single


def _verify_source_receipt(src_dir: Path, split: str, episode_id: str, stage_id: str) -> str:
    """Bind a reviewed, accepted predecessor to its scope, artifacts and database."""
    ctl = src_dir / ".bench_control"
    ev = ctl / "eval"

    def load(path: Path):
        if not path.is_file():
            raise ValueError(f"Missing independent audit artifact: {path.name}")
        return json.loads(path.read_text(encoding="utf-8"))

    proof = load(ev / "stage_proof.json")
    if (proof.get("schema") != "lci-bench.stage-proof.v1" or proof.get("judged") is not True
            or proof.get("state_gate_ok") is not True):
        raise ValueError("Missing completed review or failed gate")
    for m in [proof, load(ctl / "run_manifest.json")]:
        if (m.get("split"), m.get("episode_id"), m.get("stage_id")) != (split, episode_id, stage_id):
            raise ValueError("Source scope does not match the request")
    db = src_dir / "workspace/db/lci_store.sqlite"
    wal = Path(str(db) + "-wal")
    if (wal.is_file() and wal.stat().st_size) or sha256_file(db) != proof.get("db_sha256"):
        raise ValueError("Source database differs from reviewed content")
    for name in ("judge_adjudications.json", "blinded_judge_input.json", "programmatic_report.json"):
        if not (ev / name).is_file() or sha256_file(ev / name) != proof.get("artifacts", {}).get(name):
            raise ValueError(f"Source evidence mismatch: {name}")
    program = load(ev / "programmatic_report.json")
    probe = program.get("programmatic_pack", {}).get("non_regression_probe") or {}
    if (program.get("state_gate_ok") is not True or probe.get("unauthorized_harm_count") != 0
            or probe.get("unverified_count") != 0):
        raise ValueError("Missing or failed non-regression evidence")
    primary = [r for r in load(ev / "judge_adjudications.json").get("adjudications", [])
               if r.get("evaluation_role") == "primary_requirement"]
    expected = proof.get("primary_targets") or []
    if (not expected or len(set(expected)) != len(expected) or len(primary) != len(expected)
            or {r.get("target_id") for r in primary} != set(expected)):
        raise ValueError("Incomplete scientific coverage")
    for r in primary:
        decision = r.get("human_expert_adjudication") or r
        if (len(r.get("reports") or []) < 2 or r.get("active_evaluation_source") == "pending_human_expert"
                or decision.get("final_status") != "Valid" or decision.get("action_class") != "delivered"):
            raise ValueError("Source is not a verified delivered reference")
    return "verified_stage_eval:" + sha256_file(ev / "stage_proof.json")


def promote_arm_c_reference_state(
    *,
    split: str,
    episode_id: str,
    stage_id: str,
    out_dir: Path,
    source_stage_dir: Path | None = None,
    overlay_files: Sequence[Path] = (),
    overlay_keys_from_base: Sequence[str] = (),
    verify_source_eval: bool = True,
    experiments_root: Path | None = None,
    base_snapshot_dir: Path | None = None,
) -> dict[str, Any]:
    """Build a frozen, SHA-256 signed Arm C verified reference DB (`<out_dir>/db/ARM_C_MANIFEST.json`)."""
    from sandbox_store.cow_sandbox import create_cow_sandbox

    exp_root = (Path(experiments_root) if experiments_root else DEFAULT_EXPERIMENTS_DIR).resolve()
    out_resolved = Path(out_dir).resolve()
    out_db = out_resolved / "db"
    base_db = (
        Path(base_snapshot_dir).resolve()
        if base_snapshot_dir is not None
        else (exp_root / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly")
    )
    if not base_db.is_dir():
        raise FileNotFoundError(f"Base snapshot DB not found: {base_db}")

    _, rollback_spec = _load_rollback_spec(exp_root, split, episode_id)
    promoted_keys: list[str] = []
    verification_source = "base_plus_verified_overlay"

    if source_stage_dir is not None:
        src_dir = Path(source_stage_dir).resolve()
        src_db = src_dir / "workspace" / "db"
        if not src_db.is_dir():
            raise FileNotFoundError(f"source_stage_dir missing workspace/db: {src_db}")
        if verify_source_eval:
            verification_source = _verify_source_receipt(src_dir, split, episode_id, stage_id)
        else:
            verification_source = "stage_db_unverified_override"
        _copy_db_tree(src_db, out_db)
    else:
        if out_db.exists():
            shutil.rmtree(out_db)
        if rollback_spec is not None:
            create_cow_sandbox(
                base_db,
                out_db,
                rollback_spec=rollback_spec,
                stage_id=stage_id,
                verify_base=False,
                make_writable=True,
            )
        else:
            _copy_db_tree(base_db, out_db)

    base_store = TidasStore(base_db)
    dst_store = TidasStore(out_db)

    # Apply base entity overlays (e.g. restoring pre-existing verified processes into Arm C)
    if overlay_keys_from_base:
        records: list[dict[str, Any]] = []
        for ek in overlay_keys_from_base:
            kind, uid, ver = parse_entity_key_str(str(ek))
            payload = base_store.get(kind, uid, ver)
            if payload is None:
                raise KeyError(f"overlay_keys_from_base entity not found in base DB: {ek}")
            records.append(payload)
        order = {"flowproperty": 0, "unitgroup": 1, "flow": 2, "process": 3, "lifecyclemodel": 4}
        records.sort(key=lambda d: order.get(extract_dataset_summary(d)["kind"], 9))
        for rec in records:
            res = dst_store.put_dataset(rec, strip_platform=True)
            promoted_keys.append(res["key"])

    # Apply explicit JSON overlay files
    if overlay_files:
        file_records: list[dict[str, Any]] = []
        for fp in overlay_files:
            file_records.extend(_iter_tidas_datasets_from_file(Path(fp).resolve()))
        order = {"flowproperty": 0, "unitgroup": 1, "flow": 2, "process": 3, "lifecyclemodel": 4}
        file_records.sort(key=lambda d: order.get(extract_dataset_summary(d)["kind"], 9))
        for rec in file_records:
            res = dst_store.put_dataset(rec, strip_platform=True)
            promoted_keys.append(res["key"])

    sqlite_sha = _checkpoint_sqlite(out_db)
    manifest = {
        "schema": "lci-bench.arm-c-reference-manifest.v1",
        "arm": "C",
        "split": split,
        "episode_id": episode_id,
        "stage_id": stage_id,
        "verification_source": verification_source,
        "result_state_sha256": sqlite_sha,
        "promoted_keys": sorted(dict.fromkeys(promoted_keys)),
    }
    atomic_write_json(out_db / "ARM_C_MANIFEST.json", manifest)
    return {
        "ok": True,
        "out_dir": str(out_resolved),
        "db_dir": str(out_db),
        "arm_c_manifest_path": str(out_db / "ARM_C_MANIFEST.json"),
        **manifest,
    }


def _apply_single_defect_mutation(process_doc: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Mutate a single process exchange deterministically to inject one controlled scientific defect."""
    mutated = copy.deepcopy(process_doc)
    defect_class = str(spec["defect_class"])
    if defect_class not in _DEFECT_CLASSES:
        raise ValueError(f"Unsupported defect_class {defect_class!r}; expected one of {sorted(_DEFECT_CLASSES)}")

    ex_wrap, exs, was_single = _exchanges_list(mutated)
    target_eid = spec.get("exchange_internal_id")
    target_flow_uuid = str(spec.get("target_flow_uuid") or "").strip().lower()
    matched_idx: int | None = None
    for idx, ex in enumerate(exs):
        eid = str(ex.get("@dataSetInternalID") or "")
        flow_uid = str((ex.get("referenceToFlowDataSet") or {}).get("@refObjectId") or "").strip().lower()
        if target_eid is not None and eid == str(target_eid):
            matched_idx = idx
            break
        if target_eid is None and target_flow_uuid and flow_uid == target_flow_uuid:
            matched_idx = idx
            break
    if matched_idx is None:
        raise ValueError(
            f"Could not find target exchange (exchange_internal_id={target_eid!r}, target_flow_uuid={target_flow_uuid!r})"
        )

    ex = exs[matched_idx]
    if defect_class in {"magnitude_scale", "concentration_solids_mismatch"}:
        factor = float(spec["multiplier"])
        old_val = float(ex["meanAmount"])
        new_val = round(old_val * factor, 10)
        ex["meanAmount"] = str(new_val)
        mutation_summary = f"{defect_class}: exchange {ex.get('@dataSetInternalID')} meanAmount {old_val} -> {new_val} (x{factor})"
    elif defect_class == "emission_direction_flip":
        old_dir = str(ex.get("exchangeDirection") or "")
        new_dir = str(spec.get("new_direction") or ("Input" if old_dir.lower() == "output" else "Output"))
        ex["exchangeDirection"] = new_dir
        mutation_summary = f"emission_direction_flip: exchange {ex.get('@dataSetInternalID')} direction {old_dir} -> {new_dir}"
    else:  # unfit_supplier_substitution
        rep_uid = str(spec["replacement_flow_uuid"])
        rep_ver = str(spec["replacement_flow_version"])
        ref = ex.setdefault("referenceToFlowDataSet", {"@type": "flow data set"})
        old_uid = str(ref.get("@refObjectId") or "")
        ref["@refObjectId"] = rep_uid
        ref["@version"] = rep_ver
        mutation_summary = f"unfit_supplier_substitution: flow {old_uid} -> {rep_uid}@{rep_ver}"

    ex_wrap["exchange"] = exs[0] if (was_single and len(exs) == 1) else exs
    return {"payload": mutated, "mutation_summary": mutation_summary}


def verified_reference_source(value: Any) -> bool:
    return value == "base_plus_verified_overlay" or (
        isinstance(value, str) and bool(re.fullmatch(r"verified_stage_eval:[0-9a-f]{64}", value))
    )


def build_paired_defect_injection(
    *,
    arm_c_db_dir: Path,
    out_dir: Path,
    split: str,
    episode_id: str,
    stage_id: str,
    injection_id: str,
    target_process_key: str,
    defect_spec: dict[str, Any],
) -> dict[str, Any]:
    """Create paired `(D+, D-)` reference databases differing strictly in a single controlled scientific defect."""
    src_db = Path(arm_c_db_dir).resolve()
    if not (src_db / "lci_store.sqlite").is_file():
        raise FileNotFoundError(f"arm_c_db_dir missing lci_store.sqlite: {src_db}")

    parent_path = src_db / "ARM_C_MANIFEST.json"
    if not parent_path.is_file():
        raise ValueError("Injection requires a verified Arm C parent")
    parent = json.loads(parent_path.read_text(encoding="utf-8"))
    wal = src_db / "lci_store.sqlite-wal"
    if (not verified_reference_source(parent.get("verification_source"))
            or parent.get("arm") != "C" or parent.get("split") != split
            or parent.get("episode_id") != episode_id or parent.get("stage_id") != stage_id
            or parent.get("injection_variant") or (wal.exists() and wal.stat().st_size)
            or parent.get("result_state_sha256") != sha256_file(src_db / "lci_store.sqlite")):
        raise ValueError("Injection requires an intact, verified and unmodified Arm C parent")
    out_resolved = Path(out_dir).resolve()
    d_plus_db = out_resolved / "d_plus" / "db"
    d_minus_db = out_resolved / "d_minus" / "db"
    _copy_db_tree(src_db, d_plus_db)
    _copy_db_tree(src_db, d_minus_db)

    kind, uid, ver = parse_entity_key_str(target_process_key)
    if kind != "process":
        raise ValueError(f"target_process_key must be a process key, got {target_process_key!r}")

    minus_store = TidasStore(d_minus_db)
    orig_doc = minus_store.get("process", uid, ver)
    if orig_doc is None:
        raise KeyError(f"target_process_key not found in Arm C DB: {target_process_key}")

    mut_res = _apply_single_defect_mutation(orig_doc, defect_spec)
    minus_store.put_dataset(mut_res["payload"], strip_platform=True)

    d_plus_sha = _checkpoint_sqlite(d_plus_db)
    d_minus_sha = _checkpoint_sqlite(d_minus_db)
    if d_plus_sha == d_minus_sha:
        raise AssertionError("D+ and D- SQLite hashes unexpectedly remained identical after mutation.")

    for variant_name, v_db, v_sha in (("d_plus", d_plus_db, d_plus_sha), ("d_minus", d_minus_db, d_minus_sha)):
        atomic_write_json(
            v_db / "ARM_C_MANIFEST.json",
            {
                "schema": "lci-bench.arm-c-reference-manifest.v1",
                "arm": "C",
                "split": split,
                "episode_id": episode_id,
                "stage_id": stage_id,
                "injection_id": injection_id,
                "injection_variant": variant_name,
                "verification_source": parent["verification_source"],
                "parent_state_sha256": parent["result_state_sha256"],
                "parent_manifest_sha256": sha256_file(parent_path),
                "result_state_sha256": v_sha,
            },
        )

    inj_manifest = {
        "schema": "lci-bench.paired-defect-injection.v1",
        "injection_id": injection_id,
        "split": split,
        "episode_id": episode_id,
        "stage_id": stage_id,
        "target_process_key": target_process_key,
        "defect_class": defect_spec["defect_class"],
        "mutation_summary": mut_res["mutation_summary"],
        "d_plus_db_dir": str(d_plus_db),
        "d_minus_db_dir": str(d_minus_db),
        "d_plus_state_sha256": d_plus_sha,
        "d_minus_state_sha256": d_minus_sha,
    }
    atomic_write_json(out_resolved / "injection_manifest.json", inj_manifest)
    return inj_manifest


__all__ = [
    "build_paired_defect_injection",
    "promote_arm_c_reference_state",
]

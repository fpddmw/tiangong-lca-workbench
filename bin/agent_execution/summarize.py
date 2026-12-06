"""Offline verification and deterministic machine/human execution summaries."""
from datetime import datetime, timezone
from pathlib import Path

from execution_lease import atomic_json
from ._common import SCHEMA_ROOT, atomic_text, inside, json_bytes, read_json, sha256, validate_schema
from .runner import parse_usage

REQUIRED_CHECKS = ("offline_gate", "heterogeneous_review", "persistence")
CHECK_VALUES = ("pass", "fail", "not_run")


def verify_attempt_status(attempt_dir: Path) -> tuple[bool, list[str]]:
    attempt_dir = Path(attempt_dir)
    if attempt_dir.is_symlink():
        return False, ["Attempt directory must not be a symlink"]
    attempt_dir = attempt_dir.resolve()
    errors = []
    try:
        status = read_json(inside(attempt_dir, attempt_dir / "status.json"))
        if not isinstance(status, dict):
            raise ValueError("status.json must be an object")
        for filename, key in (("prompt.txt", "prompt_sha256"), ("answer.json", "answer_sha256")):
            path = inside(attempt_dir, attempt_dir / filename)
            if sha256(path.read_bytes()) != status.get(key):
                errors.append(f"{filename}: {key} mismatch")
        manifest = read_json(inside(attempt_dir, attempt_dir / "input-manifest.json"))
        if sha256(json_bytes(manifest)) != status.get("input_sha256"):
            errors.append("input-manifest.json: input_sha256 mismatch")
        answer = read_json(attempt_dir / "answer.json")
        schema_name = status.get("output_schema")
        if schema_name:
            if schema_name != "output-schema.json":
                raise ValueError("Unsafe output schema filename")
            path = inside(attempt_dir, attempt_dir / schema_name)
            if sha256(path.read_bytes()) != status.get("schema_sha256"):
                errors.append("output schema hash mismatch")
            validate_schema(answer, read_json(path))
        elif status.get("schema_sha256") is not None or (attempt_dir / "output-schema.json").exists():
            errors.append("Output schema binding missing")
        if parse_usage(inside(attempt_dir, attempt_dir / "events.jsonl").read_text(encoding="utf-8")) != status.get("usage"):
            errors.append("Token usage differs from original events")
        if status.get("returncode") != 0 or status.get("ok") is not True or status.get("errors"):
            errors.append("Attempt did not complete successfully")
    except Exception as exc:
        errors.append(f"Invalid attempt artifacts: {exc}")
    return not errors, errors


def _cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def build_summary_and_results(run_dir: Path, *, demand_id: str, status: str,
                              checks: dict[str, str], snapshot_sha256: str | None = None,
                              metadata: dict | None = None) -> tuple[dict, str]:
    run_dir = Path(run_dir).resolve()
    if not isinstance(checks, dict) or any(value not in CHECK_VALUES for value in checks.values()):
        raise ValueError("Every check must be pass, fail or not_run")
    checks = {**dict.fromkeys(REQUIRED_CHECKS, "not_run"), **checks}
    directory = inside(run_dir, run_dir / "attempts")
    attempts = sorted((p for p in directory.iterdir() if p.name.isdigit()), key=lambda p: int(p.name)) if directory.exists() else []
    ledger, errors = [], list((metadata or {}).get("errors", []))
    attempt_failures = False
    totals = {}
    for attempt in attempts:
        inside(run_dir, attempt)
        ok, failures = verify_attempt_status(attempt)
        attempt_failures = attempt_failures or not ok
        errors.extend(f"Attempt {attempt.name}: {failure}" for failure in failures)
        try:
            receipt = read_json(attempt / "status.json")
        except (OSError, ValueError):
            receipt = {}
        usage = parse_usage((attempt / "events.jsonl").read_text(encoding="utf-8")) if (attempt / "events.jsonl").is_file() else {}
        for key, value in usage.items():
            totals[key] = totals.get(key, 0) + value
        ledger.append(f"| {attempt.name} | {_cell(receipt.get('role', '?'))} | {_cell(receipt.get('pool', '?'))} | {_cell(receipt.get('model', '?'))} | {'pass' if ok else 'fail'} | {_cell(usage)} |")
    checks["attempt_integrity"] = "fail" if attempt_failures else ("pass" if attempts else "not_run")
    if status in ("persisted", "draft_for_review") and any(checks[key] != "pass" for key in ("offline_gate", "heterogeneous_review")):
        raise ValueError("Persisted summaries require offline_gate and heterogeneous_review pass")
    if status == "draft_for_review" and checks["persistence"] != "pass":
        raise ValueError("draft_for_review requires successful persistence/readback")
    summary = {"schema": "tiangong-lca-workbench.summary.v1", "demand_id": demand_id,
               "status": status, "checks": checks, "snapshot_sha256": snapshot_sha256,
               "attempts": len(attempts), "updated_at": datetime.now(timezone.utc).isoformat()}
    validate_schema(summary, read_json(SCHEMA_ROOT / "summary.schema.json"))
    lines = [f"# Execution results: {demand_id}", "", f"Status: **{status}**", "",
             f"Snapshot SHA-256: `{snapshot_sha256 or 'not_run'}`", "",
             "| Check | Result |", "| --- | --- |"]
    lines += [f"| {_cell(key)} | {value} |" for key, value in sorted(checks.items())]
    lines += ["", "## Attempt ledger", "", "| Attempt | Role | Pool | Model | Verified | Tokens |",
              "| --- | --- | --- | --- | --- | --- |", *ledger, "", f"Token usage: {totals or 'not_run'}",
              "", "## Deliverables", ""]
    lines += [f"- {_cell(item)}" for item in (metadata or {}).get("deliverables", [])] or ["- not_run"]
    lines += ["", "## Errors", ""] + ([f"- {_cell(error)}" for error in errors] or ["- None recorded"])
    markdown = "\n".join(lines) + "\n"
    atomic_json(inside(run_dir, run_dir / "SUMMARY.json"), summary)
    atomic_text(inside(run_dir, run_dir / "results.md"), markdown)
    if metadata is not None:
        atomic_json(inside(run_dir, run_dir / "summary-metadata.json"), metadata)
    return summary, markdown

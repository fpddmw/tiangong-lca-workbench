#!/usr/bin/env python3
"""Unified Flow SDK authoring, update-normalization, and 4-layer CLI gate tool.

Every new or updated Flow MUST pass through:
  1. SDK + Methodology gate (@tiangong-lca/tidas-sdk FlowSchema, TidasFlow,
     composeFlowName < 1000 chars, CAS checksum, Product/Waste/Elementary CPC)
  2. Official CLI gate (`tiangong-lca dataset flow validate --checks ...`)
  3. Workbench bilingual & methodology hygiene (`check_flow_methodology_and_bilingual`)
  4. Redline protection (EF 3.1 protected UUID families & banned generic waste sinks)
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Sequence

BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from dataset_checks.content_hygiene import check_flow_methodology_and_bilingual  # noqa: E402
from flow_registry import load_flow_guardrails  # noqa: E402

SCHEMA = "tiangong-lca-workbench.flow-tool.v1"
ROOT = BIN_DIR.parent
SDK_HELPER = BIN_DIR / "dataset_checks" / "tidas_flow_sdk.mjs"
DEFAULT_EF31_REL = ".control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz"


class FlowToolError(RuntimeError):
    """Raised when CLI/SDK runtime or Flow authoring fails."""


def _unwrap_flow_document(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise FlowToolError("Flow input JSON must be an object.")
    if isinstance(raw.get("flowDataSet"), dict):
        return raw
    content = raw.get("content")
    if isinstance(content, dict) and isinstance(content.get("flowDataSet"), dict):
        return content
    data = raw.get("data")
    if isinstance(data, dict):
        dc = data.get("content")
        if isinstance(dc, dict) and isinstance(dc.get("flowDataSet"), dict):
            return dc
        rec = data.get("record")
        if isinstance(rec, dict) and isinstance(rec.get("content"), dict):
            rc = rec["content"]
            if isinstance(rc.get("flowDataSet"), dict):
                return rc
    raise FlowToolError("Input JSON does not contain a valid flowDataSet body.")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _run_launch(root: Path, role: str, cli_args: Sequence[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-B", str(root / "bin" / "launch.py"), "--role", role, "cli", *cli_args]
    return subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout)


def resolve_cli_runtime(root: Path = ROOT, *, role: str = "research") -> dict[str, str]:
    """Resolve installed node executable and @tiangong-lca/cli entry script via launcher."""
    proc = _run_launch(root, role, ["runtime", "describe", "--json"], timeout=15)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise FlowToolError(
            f"Unable to resolve CLI runtime via bin/launch.py: {(proc.stderr or proc.stdout).strip()}"
        )
    try:
        desc = json.loads(proc.stdout)
    except ValueError as exc:
        raise FlowToolError("CLI runtime describe returned invalid JSON.") from exc
    if desc.get("schema") != "tiangong-lca.cli-runtime-descriptor.v1":
        raise FlowToolError(f"Unexpected runtime descriptor schema: {desc.get('schema')!r}")
    node = str((desc.get("command") or {}).get("executable") or (desc.get("node") or {}).get("executable") or "").strip()
    argv = (desc.get("command") or {}).get("argv") or []
    cli_entry = str(argv[0]).strip() if argv else ""
    if not node or not cli_entry:
        raise FlowToolError("Runtime descriptor missing node executable or CLI entry path.")
    pkg = desc.get("package") or {}
    return {
        "node": node,
        "cli_entry": cli_entry,
        "package_name": str(pkg.get("name") or ""),
        "package_version": str(pkg.get("version") or ""),
    }


def _run_sdk_helper(
    runtime: dict[str, str],
    subcommand: str,
    args: Sequence[str] = (),
    *,
    stdin_json: Any = None,
    timeout: int = 30,
) -> tuple[int, dict[str, Any], str]:
    cmd = [
        runtime["node"],
        str(SDK_HELPER),
        "--cli-entry",
        runtime["cli_entry"],
        subcommand,
        *args,
    ]
    input_str = json.dumps(stdin_json, ensure_ascii=False) if stdin_json is not None else None
    proc = subprocess.run(cmd, input=input_str, capture_output=True, text=True, timeout=timeout)
    payload: dict[str, Any] = {}
    out = proc.stdout.strip()
    if out.startswith("{"):
        try:
            payload = json.loads(out)
        except ValueError:
            payload = {}
    return proc.returncode, payload, (proc.stderr or proc.stdout).strip()


def run_sdk_flow_validate(
    paths: Sequence[Path],
    *,
    root: Path = ROOT,
    runtime: dict[str, str] | None = None,
    role: str = "research",
) -> dict[str, Any]:
    """Run SDK schema, TidasFlow, composeFlowName, CAS, and CPC/elementary hierarchy checks."""
    rt = runtime or resolve_cli_runtime(root, role=role)
    abs_paths = [str(Path(p).resolve()) for p in paths]
    rc, payload, raw = _run_sdk_helper(rt, "validate", abs_paths)
    if rc not in (0, 1) or not isinstance(payload.get("results"), list):
        raise FlowToolError(f"SDK flow validate failed unexpectedly (rc={rc}): {raw}")
    return payload


def run_cli_flow_validate(
    path: Path,
    *,
    root: Path = ROOT,
    checks: Sequence[str] = ("schema", "business"),
    role: str = "research",
    timeout: int = 30,
) -> dict[str, Any]:
    """Run official `tiangong-lca dataset flow validate` gate on one canonical Flow file."""
    abs_path = str(Path(path).resolve())
    checks_arg = ",".join(checks)
    proc = _run_launch(
        root,
        role,
        ["dataset", "flow", "validate", "--input", abs_path, "--checks", checks_arg, "--json"],
        timeout=timeout,
    )
    doc: dict[str, Any] = {}
    if proc.stdout.strip().startswith("{"):
        try:
            doc = json.loads(proc.stdout)
        except ValueError:
            doc = {}
    validation = ((doc.get("data") or {}).get("validation") or {}) if isinstance(doc, dict) else {}
    issues = validation.get("issues") or []
    passed = (
        proc.returncode == 0
        and doc.get("status") == "completed"
        and doc.get("outcome") == "validation_passed"
        and validation.get("status") == "passed"
        and validation.get("issue_count") == 0
        and not issues
    )
    return {
        "passed": passed,
        "exit_code": proc.returncode,
        "status": validation.get("status") or doc.get("status") or "error",
        "outcome": doc.get("outcome"),
        "issue_count": validation.get("issue_count", len(issues)),
        "issues": issues,
        "validation_layers": validation.get("validation_layers") or {},
        "stderr": proc.stderr.strip(),
    }


def _resolve_default_ef31_path(root: Path) -> Path:
    policy_path = root / ".control" / "policy.json"
    if policy_path.is_file():
        try:
            policy = json.loads(policy_path.read_text(encoding="utf-8"))
            active = (policy.get("reference_data_protection") or {}).get("active_packages") or []
            for pkg in active:
                if isinstance(pkg, dict) and pkg.get("id") == "EF-3.1-2-2026" and pkg.get("local_exclusion_families_path"):
                    candidate = root / str(pkg["local_exclusion_families_path"])
                    if candidate.is_file():
                        return candidate
        except (OSError, ValueError, TypeError):
            pass
    for rel in (
        DEFAULT_EF31_REL,
        "workspace/references/ef31-protection/effective-protected-uuid-families.csv",
    ):
        candidate = root / rel
        if candidate.is_file():
            return candidate
    return root / DEFAULT_EF31_REL


def _load_ef31_flow_uuids(ef31_path: Path | None) -> set[str]:
    if ef31_path is None or not ef31_path.is_file():
        return set()
    uuids: set[str] = set()
    opener = gzip.open if ef31_path.suffix == ".gz" else open
    with opener(ef31_path, "rt", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            dtype = (row.get("dataset_type") or "").strip().lower()
            uid = (row.get("uuid") or "").strip().lower()
            if uid and dtype in ("flows", "flow"):
                uuids.add(uid)
    return uuids


def check_flow_redlines(
    doc: dict[str, Any],
    path: str,
    *,
    root: Path = ROOT,
    ef31_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Check EF 3.1 protected Flow UUID families and banned generic waste sinks."""
    issues: list[dict[str, Any]] = []
    fds = doc.get("flowDataSet") if isinstance(doc, dict) else None
    if not isinstance(fds, dict):
        return issues
    dsi = ((fds.get("flowInformation") or {}).get("dataSetInformation") or {})
    uid = str(dsi.get("common:UUID") or "").strip().lower()
    banned_prefixes = load_flow_guardrails(root)["banned_generic_waste_prefixes"]
    if uid and uid.startswith(banned_prefixes):
        issues.append(
            {
                "code": "banned-generic-waste-sink",
                "path": path,
                "uuid": uid,
                "detail": f"Prohibited generic waste sink UUID '{uid}'.",
            }
        )
    resolved_ef31 = ef31_path if ef31_path is not None else _resolve_default_ef31_path(root)
    ef31_flows = _load_ef31_flow_uuids(resolved_ef31)
    if uid and uid in ef31_flows:
        issues.append(
            {
                "code": "ef31-protected-mutation",
                "path": path,
                "uuid": uid,
                "detail": f"Flow UUID '{uid}' belongs to EF 3.1 protected UUID families.",
            }
        )
    return issues


def validate_flow_files(
    paths: Sequence[Path],
    *,
    mode: str = "authoring",
    checks: Sequence[str] = ("schema", "business"),
    root: Path = ROOT,
    ef31_path: Path | None = None,
    role: str = "research",
) -> dict[str, Any]:
    """Run all 4 mandatory gates (SDK, CLI, hygiene/methodology, redlines) on Flow files."""
    resolved_paths = [Path(p).resolve() for p in paths]
    for p in resolved_paths:
        if not p.is_file():
            raise FlowToolError(f"Flow JSON file not found: {p}")

    runtime = resolve_cli_runtime(root, role=role)
    sdk_batch = run_sdk_flow_validate(resolved_paths, root=root, runtime=runtime, role=role)
    sdk_by_file = {item["file"]: item for item in sdk_batch.get("results", [])}

    file_reports: list[dict[str, Any]] = []
    all_ok = True
    for p in resolved_paths:
        raw = json.loads(p.read_text(encoding="utf-8"))
        doc = _unwrap_flow_document(raw)
        sdk_res = sdk_by_file.get(str(p)) or {"ok": False, "checks": [{"check": "sdk", "issues": [{"message": "Missing SDK result"}]}]}

        # Write canonical unwrapped body if input was wrapped so CLI validates exact content
        if raw is not doc:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as tmp:
                tmp_path = Path(tmp.name)
                json.dump(doc, tmp, ensure_ascii=False, indent=2)
            try:
                cli_res = run_cli_flow_validate(tmp_path, root=root, checks=checks, role=role)
            finally:
                tmp_path.unlink(missing_ok=True)
        else:
            cli_res = run_cli_flow_validate(p, root=root, checks=checks, role=role)

        hygiene_res = check_flow_methodology_and_bilingual(doc, str(p), mode=mode)
        redline_issues = check_flow_redlines(doc, str(p), root=root, ef31_path=ef31_path)

        passed = bool(
            sdk_res.get("ok")
            and cli_res.get("passed")
            and not hygiene_res["issues"]
            and not redline_issues
        )
        if not passed:
            all_ok = False
        file_reports.append(
            {
                "file": str(p),
                "ok": passed,
                "sdk": sdk_res,
                "cli": cli_res,
                "hygiene_issues": hygiene_res["issues"],
                "hygiene_warnings": hygiene_res["warnings"],
                "redline_issues": redline_issues,
            }
        )

    return {
        "schema": SCHEMA,
        "action": "validate",
        "mode": mode,
        "runtime": {
            "package": runtime["package_name"],
            "version": runtime["package_version"],
        },
        "ok": all_ok,
        "total": len(file_reports),
        "passed": sum(1 for item in file_reports if item["ok"]),
        "failed": sum(1 for item in file_reports if not item["ok"]),
        "files": file_reports,
    }


def build_flow_document(
    spec: dict[str, Any],
    *,
    root: Path = ROOT,
    ef31_path: Path | None = None,
    role: str = "research",
) -> dict[str, Any]:
    """Generate a new Flow via SDK + methodology, validate all 4 gates, and return document + report."""
    runtime = resolve_cli_runtime(root, role=role)
    rc, payload, raw = _run_sdk_helper(runtime, "build", stdin_json=spec)
    if rc != 0 or not payload.get("ok") or not isinstance(payload.get("document"), dict):
        raise FlowToolError(f"SDK build failed: {payload.get('error') or raw}")
    doc = payload["document"]
    with tempfile.TemporaryDirectory(prefix="flow-tool-build-") as tmp_dir:
        candidate = Path(tmp_dir) / "candidate.json"
        _atomic_write_json(candidate, doc)
        report = validate_flow_files(
            [candidate],
            mode="authoring",
            checks=("schema", "business"),
            root=root,
            ef31_path=ef31_path,
            role=role,
        )
    return {"document": doc, "validation": report}


def update_flow_document(
    existing_raw: dict[str, Any],
    patch: dict[str, Any],
    *,
    mode: str = "authoring",
    root: Path = ROOT,
    ef31_path: Path | None = None,
    role: str = "research",
) -> dict[str, Any]:
    """Update and normalize an existing Flow via SDK + methodology, then run all 4 gates."""
    existing = _unwrap_flow_document(existing_raw)
    runtime = resolve_cli_runtime(root, role=role)
    rc, payload, raw = _run_sdk_helper(
        runtime,
        "normalize-update",
        stdin_json={"existing": existing, "patch": patch},
    )
    if rc != 0 or not payload.get("ok") or not isinstance(payload.get("document"), dict):
        raise FlowToolError(f"SDK normalize-update failed: {payload.get('error') or raw}")
    doc = payload["document"]
    with tempfile.TemporaryDirectory(prefix="flow-tool-update-") as tmp_dir:
        candidate = Path(tmp_dir) / "candidate.json"
        _atomic_write_json(candidate, doc)
        report = validate_flow_files(
            [candidate],
            mode=mode,
            checks=("schema", "business"),
            root=root,
            ef31_path=ef31_path,
            role=role,
        )
    return {"document": doc, "validation": report}


def cmd_contract(*, root: Path, role: str) -> int:
    proc = _run_launch(
        root,
        role,
        ["dataset", "flow", "contract", "--include", "schema,methodology,ruleset", "--json"],
        timeout=20,
    )
    if proc.stdout.strip():
        sys.stdout.write(proc.stdout)
        if not proc.stdout.endswith("\n"):
            sys.stdout.write("\n")
    if proc.stderr.strip():
        sys.stderr.write(proc.stderr)
    return proc.returncode


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_contract = sub.add_parser("contract", help="Read current bound CLI/SDK Flow contract and methodology.")
    p_contract.add_argument("--role", choices=("research", "editor", "manager"), default="research")

    p_build = sub.add_parser("build", help="Build a new Flow via SDK, run 4-layer gate, and write output if passed.")
    p_build.add_argument("--spec", type=Path, required=True, help="JSON spec file describing the new Flow.")
    p_build.add_argument("--output", type=Path, required=True, help="Output path for the validated Flow JSON.")
    p_build.add_argument("--ef31", type=Path, default=None, help="Optional EF 3.1 protected UUID CSV override.")
    p_build.add_argument("--role", choices=("research", "editor", "manager"), default="research")

    p_update = sub.add_parser("update", help="Update/normalize an existing Flow via SDK, run 4-layer gate, and write output if passed.")
    p_update.add_argument("--input", type=Path, required=True, help="Existing Flow JSON (or dataset flow get output).")
    p_update.add_argument("--patch", type=Path, required=True, help="Patch spec JSON file.")
    p_update.add_argument("--output", type=Path, required=True, help="Output path for the validated updated Flow JSON.")
    p_update.add_argument("--mode", choices=("authoring", "in_place_update"), default="authoring")
    p_update.add_argument("--ef31", type=Path, default=None, help="Optional EF 3.1 protected UUID CSV override.")
    p_update.add_argument("--role", choices=("research", "editor", "manager"), default="research")

    p_val = sub.add_parser("validate", help="Run mandatory 4-layer gate (SDK + CLI + hygiene + redlines) on Flow JSON file(s).")
    p_val.add_argument("paths", nargs="+", type=Path, help="Flow JSON file(s) to validate.")
    p_val.add_argument("--mode", choices=("authoring", "in_place_update"), default="authoring")
    p_val.add_argument("--checks", default="schema,business", help="CLI checks (comma-separated, default: schema,business).")
    p_val.add_argument("--ef31", type=Path, default=None, help="Optional EF 3.1 protected UUID CSV override.")
    p_val.add_argument("--role", choices=("research", "editor", "manager"), default="research")
    p_val.add_argument("--json", action="store_true", help="Accepted for compatibility (output is always JSON).")

    args = parser.parse_args(argv)
    try:
        if args.command == "contract":
            return cmd_contract(root=ROOT, role=args.role)

        if args.command == "build":
            spec = json.loads(args.spec.read_text(encoding="utf-8"))
            res = build_flow_document(spec, root=ROOT, ef31_path=args.ef31, role=args.role)
            report = res["validation"]
            if not report["ok"]:
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 1
            _atomic_write_json(args.output, res["document"])
            print(json.dumps({**report, "action": "build", "output": str(args.output.resolve())}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "update":
            existing = json.loads(args.input.read_text(encoding="utf-8"))
            patch = json.loads(args.patch.read_text(encoding="utf-8"))
            res = update_flow_document(
                existing,
                patch,
                mode=args.mode,
                root=ROOT,
                ef31_path=args.ef31,
                role=args.role,
            )
            report = res["validation"]
            if not report["ok"]:
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 1
            _atomic_write_json(args.output, res["document"])
            print(json.dumps({**report, "action": "update", "output": str(args.output.resolve())}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "validate":
            checks = tuple(c.strip() for c in str(args.checks).split(",") if c.strip()) or ("schema", "business")
            report = validate_flow_files(
                args.paths,
                mode=args.mode,
                checks=checks,
                root=ROOT,
                ef31_path=args.ef31,
                role=args.role,
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] else 1
    except (OSError, ValueError, FlowToolError, subprocess.SubprocessError) as exc:
        print(json.dumps({"schema": SCHEMA, "ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

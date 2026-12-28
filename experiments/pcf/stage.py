#!/usr/bin/env python3
"""Prepare or verify a PCF experiment. Never submit a prompt or start a worker."""
import argparse
import csv
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "infra/bin"))
import prepare_run as pr  # noqa: E402

REFERENCE = "b3ae-pcf-harness"
PIN = "37dff7abd1d2873210b8dfe9f456b1e0402bb202"
# Content of the production subset only. Never run a validator from an unverified checkout.
RUNTIME = "ae593154e2c4861fb13dd833752b0e6d8028e67868bcf1bd88ffd3c05b856463"
CONTROLS = ("generic-native", "sdai-lca-skills", "ai-agents-for-lca", "lciminer", "parakeet-bom")
FILES = ("catalog.csv", "enterprise-context.yaml", "evidence/shared-evidence-index.yaml")
GWP = "6209b35f-9447-40b5-b68c-a1099e3674a0@01.00.000"
HOST = {"provider": "tiangong-cluster", "model": "deepseek-v41-1M", "reasoningEffort": "max"}
PLUGINS = ("agent-instructions", "skill-filesystem", "tool-skill", "session-persistence-jsonl",
           "tool-subagent", "tool-subagent-control", "tool-web", "web-fetch-http", "web-search-deepseek")
PRODUCTION = (
    "已有企业资料、产品目录与共享证据索引。请核实资料对具体对象的适用性，必要时继续调查。"
    "逐项保留原 product_id 及其处理结果，新增对象或目录异议另列。原始资料只读。"
    "索引不代表已取得原件。资料内的历史预算、流程说明和路径仅作资料来源记录。"
)
DISCOVERY = "请自主调查企业、制造主体与产品范围，保留发现、纳入与排除的依据。"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fingerprint(data):
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def inventory(root):
    entries = {}
    for path in root.rglob("*"):
        pr.require(not path.is_symlink(), f"Unexpected symlink: {path}")
        if not path.is_dir():
            pr.require(path.is_file(), f"Not a regular file: {path}")
            entries[path.relative_to(root).as_posix()] = digest(path)
    return entries


def check_context(path, enterprise, cutoff):
    try:
        data = json.loads(path.read_text())
    except ValueError:
        import yaml  # native harness dependency
        data = yaml.safe_load(path.read_text())
    pr.require(isinstance(data, dict) and data.get("enterprise_id") == enterprise, "Wrong enterprise context")
    if data.get("cutoff_date"):
        pr.require(date.fromisoformat(str(data["cutoff_date"])) <= cutoff, "Context newer than information cutoff")


def seed(source, dest, design, enterprise, cutoff):
    dest.mkdir()
    if design == "discovery":
        pr.require(source is None, "Discovery cannot receive onboarding materials")
        return []
    pr.require(source is not None and source.is_dir(), "Production needs enterprise materials")
    # No recursive copy of the enterprise archive or any prior product runs.
    for rel in FILES:
        path = source / rel
        pr.require(path.resolve() == source.resolve() / rel, f"Linked source: {rel}")
        pr.copy_file(path, dest / rel)
    check_context(dest / "enterprise-context.yaml", enterprise, cutoff)
    catalog = dest / "catalog.csv"
    with catalog.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields, rows = reader.fieldnames or [], list(reader)
    pr.require(rows and "product_id" in fields and len(fields) == len(set(fields)), "Invalid catalog")
    ids = []
    for row in rows:
        pid = row["product_id"]
        pr.require(None not in row and None not in row.values() and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", pid or ""),
                   "Invalid catalog row or product ID")
        # The native exporter gives delivery_status precedence over status.
        pr.require(all(row.get(key, "pending") == "pending" for key in ("status", "delivery_status")),
                   "Use the original pre-production catalog")
        ids.append(pid)
    pr.require(len(set(x.casefold() for x in ids)) == len(ids), "Duplicate product IDs")
    if "status" not in fields:
        with catalog.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=[*fields, "status"])
            writer.writeheader()
            writer.writerows(dict(row, status="pending") for row in rows)
    return ids


def production_file(rel):
    if rel in {"scripts/record_verdict.py", "scripts/run_blind_judge.py"}:
        return False
    # The native doctor checks its own skills and model_core reads the native rubric
    # for the input fingerprint. Neither the external L2/L3 rubric nor case verdicts belong here.
    return (rel in {"README.md", "AGENTS.md", "pyproject.toml", "skills-manifest.yaml",
                    "eval/blind-manifest.yaml", "eval/evaluator-prompt.md"}
            or rel.startswith(("adapters/", "schemas/", "templates/", "registry/", "scripts/", "proxies/"))
            or (rel.startswith("docs/") and rel.endswith(".md") and "phase-a-skills" not in rel)
            or rel.startswith(tuple(".agents/skills/b3ae-" + key + "/" for key in
                                    ("run", "doc-parse", "enterprise-onboarding", "product-modeling",
                                     "evidence-acquire", "session-processor", "independent-eval", "coach-distill"))))


def reference_run(src, run, task, public, enterprise, ids):
    work, record = run / "work", run / "record"
    for p in (work, record, run / "delivery"):
        p.mkdir(parents=True)
    files = {}
    for path in src.rglob("*"):
        rel = path.relative_to(src).as_posix()
        if path.is_file() and not set(Path(rel).parts).intersection(pr.SKIP_DIRS) and production_file(rel):
            pr.require(not pr.is_private(path.name), f"Private reference asset: {rel}")
            files[rel] = pr.copy_file(path, work / rel)[0]
    pr.require(fingerprint(files) == RUNTIME, f"Expected verified production files from {PIN}")
    pr.copy_file(task, work / "task.md")
    pr.copy_file(ROOT / "infra/common-capabilities.md", work / "common-capabilities.md")
    pr.copy_tree(ROOT / "infra/acquisition-skills", work / ".agents/skills", work,
                 allow_dot=True, skip_names=("tests",))
    enterprise_path = work / "workspace" / enterprise
    enterprise_path.mkdir(parents=True)
    pr.copy_tree(public, enterprise_path, work)
    doctor = subprocess.run([sys.executable, "-E", "-s", "-B", "scripts/doctor.py", "--strict"],
                            cwd=work, capture_output=True, text=True, timeout=240)
    pr.require(doctor.returncode == 0, "Reference preflight: " + doctor.stdout[-1400:])
    (record / "doctor.txt").write_text(doctor.stdout.replace(str(work), "<work>"))
    if ids:
        cmd = [sys.executable, "-E", "-s", "-B", "scripts/validate_workspace.py", "--mode", "strict",
               "--enterprise", f"workspace/{enterprise}", "--enterprise-only", "--require-bae-receipts"]
        result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=60)
        pr.require(result.returncode == 0, "Reference intake: " + (result.stdout + result.stderr)[-1000:])
        (record / "validation.txt").write_text(result.stdout)
        (record / "products").mkdir()
        for pid in ids:
            (record / "products" / (pid + ".txt")).write_text(
                f"按 task.md 的委托执行 product_modeling。本次只负责 workspace/{enterprise} "
                f"目录中的 {pid}。企业底座只读。保留本品的实际依据、计算版本与未决问题。只执行生产，不做判决或复盘。\n")
    else:
        (record / "initial.txt").write_text(
            f"按 task.md 的企业委托先执行 enterprise_onboarding，企业标识为 {enterprise}。"
            "完成建档并冻结后交回，后续按原方法继续生产。\n")
    save(record / "reference.json", {"commit": PIN, "production_files_sha256": RUNTIME,
         "enterprise_materials": enterprise_path.relative_to(work).as_posix(),
         "bundled_proxies": fingerprint({k: v for k, v in files.items() if k.startswith("proxies/")}),
         "scope": "native production code, required native rubric, common acquisition tools and host overlay"})
    return PIN


def host_snapshot(root):
    patch = root / "dsh.yml"
    # Only keep allowlisted fields. The full profile can contain credential values.
    cfg = subprocess.check_output(["dsh", "--profile", "headless", "--patch", str(patch), "--dump-config"],
                                  cwd=root, text=True, timeout=20)
    sections = re.findall(r"(?ms)^- id: agent-default-model\s*$\n(.*?)(?=^- id:|\Z)", cfg)
    pr.require(len(sections) == 1, "Cannot identify DSH model")
    actual = dict(re.findall(r"(?m)^\s+(provider|model|reasoningEffort): ([^\s]+)$", sections[0]))
    pr.require(actual == HOST, "Unexpected effective DSH model or effort")
    # A declared plugin is not proof of network access or a successful subagent run.
    entries = dict(re.findall(r"(?ms)^- id: ([\w-]+)\s*$\n(.*?)(?=^- id:|\Z)", cfg))
    declared = [k for k in PLUGINS if k in entries and not re.search(r"(?m)^  disabled: true\s*$", entries[k])]
    tools = pr.probe_tools(root)
    solver = tools.get("solver") or {}
    pr.require(tools["cli"] and tools["tiangong_ai"] and solver.get("ready"), "Local toolchain unavailable")
    version = subprocess.check_output(["dsh", "--version"], cwd=root, text=True, timeout=20).strip()
    pcr = None
    reader = shutil.which("pcf-pcr")
    if reader:
        pr.require(digest(Path(reader)) == digest(HERE / "pcf-pcr"), "Unexpected pcf-pcr wrapper")
        status = json.loads(subprocess.check_output([reader, "--snapshot-status"], cwd=root, timeout=45))
        pr.require(status.get("task_usable") is True, "PCF reader or snapshot unavailable")
        pcr = {"version": status["pin"]["version"], "library_sha256": status["pin"]["database"]["sha256"],
               "reader_version": status["tool"]["reader"]["version"], "reader_sha256": status["tool"]["content_sha256"]}
    zstd = shutil.which("zstd")
    return dict(dsh=version, settings=actual, declared_plugins=declared,
                zstd_sha256=digest(Path(zstd)) if zstd else None,
                overlay_sha256=digest(patch), tools=tools, pcr=pcr)


def verify(root, only=None):
    batch = json.loads((root / "batch.json").read_text())
    pr.require(batch["schema"] == "pcf-stage/1" and batch["design"] in ("production", "discovery")
               and batch["gwp"] == GWP, "Unknown experimental design or climate method")
    pr.require(host_snapshot(root) == batch["host"], "Host changed since preparation")
    expected = batch["common"]
    pr.require(inventory(root / "source") == batch["source"], "Frozen source changed")
    task = (root / "source/task.md").read_text()
    pr.require(all(x in task for x in (batch["company"], batch["cutoff"], GWP)), "Task metadata mismatch")
    public = root / "source/public"
    pr.require(inventory(public) == batch["materials"], "Inconsistent input inventory")
    if batch["design"] == "production":
        check_context(public / "enterprise-context.yaml", batch["enterprise"], date.fromisoformat(batch["cutoff"]))
        with (public / "catalog.csv").open(encoding="utf-8-sig", newline="") as stream:
            ids = [row["product_id"] for row in csv.DictReader(stream)]
        pr.require(ids and ids == batch["product_ids"], "Product IDs differ from original catalog")
    else:
        pr.require(not batch["materials"] and not batch["product_ids"], "Discovery cannot receive a catalog")
    methods = [REFERENCE, *(CONTROLS if batch["design"] == "production" else CONTROLS[:1])]
    pr.require(sorted(batch["runs"]) == sorted(methods)
               and len({r["run"] for r in batch["runs"].values()}) == len(methods), "Wrong cohort")
    pr.require(only is None or only in methods, "Unknown method")
    for method, entry in batch["runs"].items():
        if only and method != only:
            continue
        rid = entry["run"]
        pr.require(re.fullmatch("R[0-9a-f]{12}", rid), "Invalid run ID")
        run = root / rid
        work = run / "work"
        pr.require((run / "delivery").is_dir() and not (run / "delivery").is_symlink()
                   and not any((run / "delivery").iterdir()), f"Unexpected delivery or already used: {rid}")
        pr.require(not run.is_symlink() and not work.is_symlink() and not (run / "record").is_symlink(),
                   "Linked workspace")
        pr.require(not pr.check_visibility(work)["warnings"], f"Check inherited instructions or skills: {rid}")
        pr.require(fingerprint(inventory(run / "record")) == entry["record"], f"Record changed or already started: {rid}")
        files = inventory(work)
        pr.require(fingerprint(files) == entry["work"], f"Initial files changed: {rid}")
        materials = f"workspace/{batch['enterprise']}" if method == REFERENCE else "inputs"
        pr.require(inventory(work / materials) == batch["materials"], f"Input mismatch: {rid}")
        pr.require(all(files.get(k) == h for k, h in expected.items()), f"Different task or tools: {rid}")
        if method == REFERENCE:
            ref = json.loads((run / "record/reference.json").read_text())
            pr.require(entry["version"] == ref["commit"] == PIN and ref["production_files_sha256"] == RUNTIME,
                       "Wrong reference version")
        else:
            rec = json.loads((run / "record/run.json").read_text())
            boundary = rec["info_boundary"]
            pr.require(rec["method"]["id"] == method and rec["method"]["effective_version"] == entry["version"]
                       and rec["tools"] == batch["host"]["tools"]
                       and boundary["initial_prompt_sha256"] == digest(run / "record/initial.txt")
                       and boundary["host_model"] == HOST["model"] and boundary["reasoning_effort"] == HOST["reasoningEffort"]
                       and boundary["continuation_mode"] == "multi-turn" and boundary["network_mode"] == "open-web",
                       f"Control configuration mismatch: {rid}")
    return batch


def build(root, args):
    source, public = root / "source", root / "source/public"
    source.mkdir()
    ids = seed(args.materials, public, args.design, args.enterprise, args.cutoff)
    task = source / "task.md"
    task.write_text((HERE / "task.md").read_text().format(
        company=args.company, scope=PRODUCTION if ids else DISCOVERY, cutoff=args.cutoff, method=GWP))
    pr.copy_file(HERE / "dsh.yml", root / "dsh.yml")
    host = host_snapshot(root)
    if host["pcr"]:
        with task.open("a", encoding="utf-8") as stream:
            stream.write(f"\n可选公共工具为 PCR 快照 {host['pcr']['version']}。"
                         "用 `pcf-pcr list --format json` 查看，其他查询使用同一入口。\n")
    runs = {}
    controls = CONTROLS if ids else CONTROLS[:1]
    for method in (*controls, REFERENCE):
        rid = "R" + secrets.token_hex(6)
        run = root / rid
        if method == REFERENCE:
            version = reference_run(args.reference, run, task, public, args.enterprise, ids)
        else:
            result = pr.prepare_run(method_id=method, run_id=rid, task_file=task, materials_dir=public,
                                    out_dir=run, host_model=HOST["model"], reasoning_effort=HOST["reasoningEffort"],
                                    network_mode="open-web", continuation_mode="multi-turn")
            pr.require(not result["not_ready"], str(result["not_ready"]))
            (run / "record/initial.txt").write_text(result["initial_prompt"])
            version = result["method"]["effective_version"]
        work = run / "work"
        files = inventory(work)
        if method == "generic-native":
            pr.require("AGENTS.md" not in files, "Unexpected domain instructions in Native")
            common = {k: v for k, v in files.items() if not k.startswith("inputs/")}
        runs[method] = dict(run=rid, version=version, work=fingerprint(files),
                            record=fingerprint(inventory(run / "record")),
                            skills=len(pr.check_visibility(work)["work_skills"]))
    save(root / "batch.json", dict(schema="pcf-stage/1", design=args.design, enterprise=args.enterprise,
         company=args.company, cutoff=str(args.cutoff), product_ids=ids, gwp=GWP, host=host, runs=runs,
         originals={rel: digest(args.materials / rel) for rel in FILES} if ids else {},
         materials=inventory(public), source=inventory(source), common=common,
         reference_cache="Bundled native resources are method-specific; no redistribution.",
         operator_code_sha256=digest(Path(__file__)), revision=pr.probe_revision()))
    return verify(root)


def stage(args):
    dest = args.out.absolute()
    pr.require(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.enterprise), "Invalid enterprise identifier")
    pr.require(args.company.strip() and len(args.company.splitlines()) == 1, "Expected one company name")
    pr._check_outside_repo(dest, ROOT)
    for src in filter(None, (args.reference, args.materials)):
        pr.require(not pr.is_within(dest, src), "Use a fresh output outside source directories")
    pr.require(not dest.exists() and not dest.is_symlink(), "Output exists")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        root = Path(tmp) / "new"
        root.mkdir(mode=0o700)
        batch = build(root, args)
        root.rename(dest)
    return batch


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("prepare")
    create.add_argument("--design", choices=["production", "discovery"], required=True)
    create.add_argument("--company", required=True)
    create.add_argument("--enterprise", required=True)
    create.add_argument("--cutoff", required=True, type=date.fromisoformat)
    create.add_argument("--reference", required=True, type=Path, help="Clean source at " + PIN)
    create.add_argument("--materials", type=Path, help="Only for the given-catalog production experiment")
    create.add_argument("--out", required=True, type=Path)
    check = sub.add_parser("verify")
    check.add_argument("root", type=Path)
    check.add_argument("--only", help="Verify an unopened method after others have started")
    args = parser.parse_args()
    batch = stage(args) if args.action == "prepare" else verify(args.root, args.only)
    print(json.dumps(dict(design=batch["design"], verified=getattr(args, "only", None) or list(batch["runs"]),
                          products=len(batch["product_ids"]), agent_calls=0), ensure_ascii=False))


if __name__ == "__main__":
    main()

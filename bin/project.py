#!/usr/bin/env python3
"""Local company folders and a read-only view of native handoffs."""
import argparse
import json
from pathlib import Path
import re
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "projects"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    with path.open("x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")


def child(parent, name):
    if not re.fullmatch(r"[\w-][\w.-]{0,99}", name):
        raise ValueError(f"Invalid name: {name!r}")
    path = parent / name
    if path.is_symlink() or parent.is_symlink():
        raise ValueError(f"Unexpected symlink: {path}")
    return path


def project(name):
    p = child(BASE, name)
    if not (p / "brief.md").is_file():
        raise ValueError(f"Unknown project: {name}")
    return p


def init(name, brief):
    p = child(BASE, name)
    p.mkdir(mode=0o700, parents=True)
    for d in ("enterprise/sources", "runs", "trajectory", "evaluation",
              "distillation/method-candidates", "distillation/b3ae-case"):
        (p / d).mkdir(parents=True)
    write(p / "project.json", {"project": name, "created": now()})
    (p / "brief.md").write_text(brief + "\n", encoding="utf-8")
    (p / "enterprise/products.csv").write_text(
        "product,site,line,period,unit,scope,source,shared_with,limitations\n", encoding="utf-8")
    write(p / "frozen-flow-catalog.json", {"flows": []})
    return p


def add(p, name, request, delivery="report"):
    run = child(p / "runs", name)
    run.mkdir()
    for d in ("sources", "refs", "work"):
        (run / d).mkdir()
    write(run / "task.json", {"task_id": name, "request": request, "created": now(),
                              "delivery": delivery, "mode": "report" if delivery == "report" else "create"})
    return run


def status(p):
    print((p / "brief.md").read_text(encoding="utf-8").strip())
    for path in sorted((p / "runs").glob("*/task.json")):
        h = path.parent / "handoff.json"
        row = read(h) if h.is_file() else {}
        print(path.parent.name, read(path)["delivery"], row.get("status", "待交接"),
              row.get("summary", ""), row.get("next", ""))
    records = [read(q) for q in (p / "trajectory").glob("*/manifest.json")]
    for r in sorted(records, key=lambda m: m["created"]):
        print(r["label"], ",".join(r["tasks"]) or "enterprise", r["host"], r["session"],
              r["role"], r["coverage"], r["note"])
        for participant in r.get("children", []):
            print("  ", participant["task"], participant["session"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    for cmd in ("init", "add", "status"):
        s = sub.add_parser(cmd)
        s.add_argument("project")
        if cmd == "init":
            s.add_argument("brief")
        if cmd == "add":
            s.add_argument("task")
            s.add_argument("request")
            s.add_argument("--delivery", choices=["report", "candidate", "draft"], default="report")
    a = parser.parse_args()
    try:
        if a.op == "init":
            print(init(a.project, a.brief))
        elif a.op == "add":
            print(add(project(a.project), a.task, a.request, a.delivery))
        else:
            status(project(a.project))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

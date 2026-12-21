#!/usr/bin/env python3
"""Local company folders and a read-only view of native handoffs."""
import argparse
import json
import os
from pathlib import Path
import re
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE = ROOT / "projects"
BASE = DEFAULT_BASE
PROJECTS_ENV_KEYS = ("TIANGONG_LCA_PROJECTS_DIR", "LCA_PROJECTS_DIR")


def _dotenv_projects_dir(env_path=ROOT / ".env"):
    """Read only non-secret TIANGONG_LCA_PROJECTS_DIR / LCA_PROJECTS_DIR from a local non-symlink .env."""
    path = Path(env_path)
    if not path.is_file() or path.is_symlink():
        return None
    found = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].strip()
        if k in PROJECTS_ENV_KEYS and v:
            found[k] = v
    for k in PROJECTS_ENV_KEYS:
        if k in found:
            return found[k]
    return None


def projects_base(*, env=None, env_file=None):
    """Resolve projects root: patched BASE > TIANGONG_LCA_PROJECTS_DIR / LCA_PROJECTS_DIR > .env > ROOT/projects."""
    if BASE != DEFAULT_BASE:
        return Path(BASE)
    env_map = os.environ if env is None else env
    raw = next((env_map.get(k, "").strip() for k in PROJECTS_ENV_KEYS if env_map.get(k, "").strip()), None)
    if not raw:
        raw = _dotenv_projects_dir(ROOT / ".env" if env_file is None else env_file)
    if raw:
        candidate = Path(raw).expanduser()
        return candidate if candidate.is_absolute() else (ROOT / candidate)
    return Path(BASE)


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
    p = child(projects_base(), name)
    if not (p / "brief.md").is_file():
        raise ValueError(f"Unknown project: {name}")
    return p


def init(name, brief):
    p = child(projects_base(), name)
    p.mkdir(mode=0o700, parents=True)
    for d in ("enterprise/sources", "runs", "trajectory", "releases"):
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

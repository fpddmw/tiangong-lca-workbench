#!/usr/bin/env python3
"""Local company folders and a read-only view of native handoffs."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
from datetime import datetime, timezone

_BIN = Path(__file__).resolve().parent
if _BIN.name == "_lib":
    _BIN = _BIN.parent
ROOT = _BIN.parent.parent if _BIN.parent.name == "infra" else _BIN.parent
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


def _write_atomic(path, value):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"Unexpected symlink: {path}")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as f:
            tmp_path = Path(f.name)
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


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
        "product,site,line,period,unit,scope,source,shared_with,limitations,family,role,depth\n", encoding="utf-8")
    (p / "enterprise/questions.md").write_text(
        "# 当前关键问题（活白板）\n\n"
        "> 自由读写，无固定格式。记录当前尚未解开、但会左右结论或交付边界的真问题（对象、疑问、临界条件与线索）；人类、主会话与子代理共用此页。\n\n"
        "<!-- 示例：- [产品/工艺] 疑问与临界条件（已查线索 / 下一步） -->\n",
        encoding="utf-8",
    )
    write(p / "enterprise/evidence-registry.json", {"schema": "lca-evidence-registry/1", "sources": []})
    write(p / "enterprise/shared-facts.json", {"schema": "lca-shared-facts/1", "facts": []})
    write(p / "frozen-flow-catalog.json", {"flows": []})
    return p


def _shared_facts_path(p):
    return child(child(p, "enterprise"), "shared-facts.json")


def _shared_facts_lock_path(p):
    ent = child(p, "enterprise")
    lock_path = ent / ".shared-facts.lock"
    if lock_path.is_symlink() or ent.is_symlink():
        raise ValueError(f"Unexpected symlink: {lock_path}")
    return lock_path


@contextmanager
def _shared_facts_lock(p, *, shared=False):
    ent = child(p, "enterprise")
    if shared:
        if not ent.exists():
            yield
            return
        lock_path = _shared_facts_lock_path(p)
        if not lock_path.exists():
            yield
            return
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lock_path, flags)
    else:
        ent.mkdir(exist_ok=True)
        lock_path = _shared_facts_lock_path(p)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lock_path, flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _fact_version(fact):
    raw = fact.get("version")
    if raw is None:
        return 1
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(f"Invalid shared fact version for {fact.get('id')!r}: {raw!r}")
    return raw


def _load_shared_facts(p):
    path = _shared_facts_path(p)
    if not path.exists():
        return {"schema": "lca-shared-facts/1", "facts": []}
    data = read(path)
    if not isinstance(data, dict) or not isinstance(data.get("facts"), list):
        raise ValueError(f"Invalid shared-facts file: {path}")
    return data


def _parse_products(products):
    raw = products.split(",") if isinstance(products, str) else list(products)
    cleaned = sorted({str(item).strip() for item in raw if str(item).strip()})
    if not cleaned:
        raise ValueError("At least one product must be specified")
    for item in cleaned:
        if any(c in item for c in "\n\r/\\"):
            raise ValueError(f"Invalid product identifier: {item!r}")
    return cleaned


def shared_fact_set(p, fact_id, *, value, unit, products, source, note=""):
    if not re.fullmatch(r"[\w-][\w.-]{0,99}", str(fact_id)):
        raise ValueError(f"Invalid fact_id: {fact_id!r}")
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("Shared fact value must be non-empty")
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("Shared fact unit must be non-empty")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Shared fact source must be non-empty")
    prod_list = _parse_products(products)
    unit_clean = unit.strip()
    source_clean = source.strip()
    note_clean = (note or "").strip()
    ts = now()
    with _shared_facts_lock(p, shared=False):
        doc = _load_shared_facts(p)
        doc.setdefault("schema", "lca-shared-facts/1")
        existing = next((f for f in doc["facts"] if f.get("id") == fact_id), None)
        if existing is None:
            fact = {
                "id": fact_id,
                "version": 1,
                "value": value,
                "unit": unit_clean,
                "products": prod_list,
                "source": source_clean,
                "note": note_clean,
                "created_at": ts,
                "updated_at": ts,
                "needs_recheck": {},
                "history": [
                    {
                        "at": ts,
                        "action": "created",
                        "version": 1,
                        "value": value,
                        "unit": unit_clean,
                        "products": prod_list,
                        "source": source_clean,
                        "note": note_clean,
                    }
                ],
            }
            doc["facts"].append(fact)
        else:
            cur_ver = _fact_version(existing)
            old_products = list(existing.get("products", []))
            changed_core = [
                field
                for field, old_v, new_v in (
                    ("value", existing.get("value"), value),
                    ("unit", existing.get("unit"), unit_clean),
                    ("source", existing.get("source"), source_clean),
                )
                if old_v != new_v
            ]
            changed_all = list(changed_core)
            products_changed = set(old_products) != set(prod_list)
            new_ver = cur_ver + 1 if changed_core or products_changed else cur_ver
            if products_changed:
                changed_all.append("products")
            if existing.get("note", "") != note_clean:
                changed_all.append("note")
            needs = dict(existing.get("needs_recheck") or {})
            if changed_core:
                for prod in sorted(set(old_products) | set(prod_list)):
                    needs[prod] = {"at": ts, "reason": "shared_fact_updated", "version": new_ver}
            elif products_changed:
                for prod in sorted(set(old_products) ^ set(prod_list)):
                    needs[prod] = {"at": ts, "reason": "shared_fact_products_changed", "version": new_ver}
            history = list(existing.get("history") or [])
            if changed_all:
                history.append(
                    {
                        "at": ts,
                        "action": "updated",
                        "version": new_ver,
                        "changed_fields": changed_all,
                        "previous": {
                            "version": cur_ver,
                            "value": existing.get("value"),
                            "unit": existing.get("unit"),
                            "products": old_products,
                            "source": existing.get("source"),
                            "note": existing.get("note", ""),
                        },
                        "value": value,
                        "unit": unit_clean,
                        "products": prod_list,
                        "source": source_clean,
                        "note": note_clean,
                    }
                )
            existing.update(
                {
                    "version": new_ver,
                    "value": value,
                    "unit": unit_clean,
                    "products": prod_list,
                    "source": source_clean,
                    "note": note_clean,
                    "updated_at": ts,
                    "needs_recheck": needs,
                    "history": history,
                }
            )
            fact = existing
        ent = child(p, "enterprise")
        ent.mkdir(exist_ok=True)
        _write_atomic(_shared_facts_path(p), doc)
    return fact


def shared_fact_ack(p, fact_id, product, *, note="", version=None):
    if version is not None and (isinstance(version, bool) or not isinstance(version, int) or version < 1):
        raise ValueError(f"Expected version must be a positive integer, got {version!r}")
    prod = str(product).strip()
    if not prod:
        raise ValueError("Product must be non-empty")
    note_clean = (note or "").strip()
    with _shared_facts_lock(p, shared=False):
        doc = _load_shared_facts(p)
        fact = next((f for f in doc["facts"] if f.get("id") == fact_id), None)
        if fact is None:
            raise ValueError(f"Unknown shared fact: {fact_id}")
        cur_ver = _fact_version(fact)
        if version is not None and version != cur_ver:
            raise ValueError(
                f"Shared fact {fact_id!r} version mismatch: current version is {cur_ver}, got {version}"
            )
        needs = dict(fact.get("needs_recheck") or {})
        if prod in needs and version is None:
            raise ValueError(
                f"Review the current shared fact {fact_id!r} (v{cur_ver}) before confirming "
                f"{prod!r}. Pass the reviewed --version explicitly."
            )
        if prod not in needs and prod not in fact.get("products", []):
            raise ValueError(f"Product {prod!r} is not associated with shared fact {fact_id!r}")
        cleared = needs.pop(prod, None) is not None
        if cleared:
            ts = now()
            fact["version"] = cur_ver
            fact["needs_recheck"] = needs
            fact["updated_at"] = ts
            history = list(fact.get("history") or [])
            hist_entry = {"at": ts, "action": "ack", "product": prod, "version": cur_ver}
            if note_clean:
                hist_entry["note"] = note_clean
            history.append(hist_entry)
            fact["history"] = history
            _write_atomic(_shared_facts_path(p), doc)
    result = {
        "fact_id": fact_id,
        "product": prod,
        "version": cur_ver,
        "cleared": cleared,
        "remaining_rechecks": sorted(needs.keys()),
    }
    if cleared and note_clean:
        result["note"] = note_clean
    return result


def shared_fact_list(p):
    with _shared_facts_lock(p, shared=True):
        doc = _load_shared_facts(p)
    pending = []
    for fact in doc["facts"]:
        cur_ver = _fact_version(fact)
        for prod, info in sorted((fact.get("needs_recheck") or {}).items()):
            pending.append(
                {
                    "fact_id": fact["id"],
                    "product": prod,
                    # A previous alert can survive a later change affecting other products.
                    "version": cur_ver,
                    "trigger_version": info.get("version", cur_ver),
                    "at": info.get("at"),
                    "reason": info.get("reason"),
                }
            )
    return {
        "schema": doc.get("schema", "lca-shared-facts/1"),
        "facts": doc["facts"],
        "pending_rechecks": pending,
    }


def add(p, name, request, delivery="report"):
    run = child(p / "runs", name)
    run.mkdir()
    for d in ("sources", "refs", "work"):
        (run / d).mkdir()
    write(run / "task.json", {"task_id": name, "request": request, "created": now(),
                              "delivery": delivery, "mode": "report" if delivery == "report" else "create"})
    return run


def _open_questions_lines(p):
    ent = p / "enterprise"
    if ent.is_symlink() or not ent.is_dir():
        return []
    qpath = ent / "questions.md"
    if not qpath.is_file() or qpath.is_symlink():
        return []
    try:
        text = qpath.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    lines = []
    resolved_level = None
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        heading = re.match(r"^(#{1,6})\s+(.+)$", s)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).strip()
            if level == 1:
                resolved_level = None
                continue
            if re.match(r"^(?:已解决|已结|resolved|archive|archived)(?:$|\s|问题|事项|清单|[（(：:\-])", title, flags=re.IGNORECASE):
                resolved_level = level
                continue
            if resolved_level is not None and level <= resolved_level:
                resolved_level = None
        if resolved_level is not None:
            continue
        if s.startswith(">") or re.fullmatch(r"[-*_]{3,}", s):
            continue
        if re.match(r"^[-*]\s*\[[xX]\]", s):
            continue
        lines.append(raw.rstrip())
    return lines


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
    ent_dir = p / "enterprise"
    sf_path = ent_dir / "shared-facts.json"
    if ent_dir.is_dir() and not ent_dir.is_symlink() and sf_path.is_file() and not sf_path.is_symlink():
        summary = shared_fact_list(p)
        for item in summary["pending_rechecks"]:
            print("NEEDS_RECHECK", item["fact_id"], item["product"], item["reason"], item["at"], f"v{item.get('version', 1)}")
    open_q = _open_questions_lines(p)
    if open_q:
        print("OPEN_QUESTIONS (enterprise/questions.md):")
        for line in open_q:
            print(line)


def main(argv=None):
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
    sf = sub.add_parser("shared-fact", help="Manage enterprise shared facts and needs_recheck propagation")
    sf_sub = sf.add_subparsers(dest="sf_op", required=True)
    sf_set = sf_sub.add_parser("set")
    sf_set.add_argument("project")
    sf_set.add_argument("fact_id")
    sf_set.add_argument("--value", required=True)
    sf_set.add_argument("--unit", required=True)
    sf_set.add_argument("--products", required=True, help="Comma-separated product IDs")
    sf_set.add_argument("--source", required=True)
    sf_set.add_argument("--note", default="")
    sf_ack = sf_sub.add_parser("ack")
    sf_ack.add_argument("project")
    sf_ack.add_argument("fact_id")
    sf_ack.add_argument("--product", required=True)
    sf_ack.add_argument("--version", type=int, default=None, help="Reviewed current version, required to clear a pending recheck")
    sf_ack.add_argument("--note", default="", help="Optional verification conclusion for this ack")
    sf_list = sf_sub.add_parser("list")
    sf_list.add_argument("project")
    a = parser.parse_args(argv)
    try:
        if a.op == "init":
            print(init(a.project, a.brief))
        elif a.op == "add":
            print(add(project(a.project), a.task, a.request, a.delivery))
        elif a.op == "status":
            status(project(a.project))
        elif a.op == "shared-fact":
            p = project(a.project)
            if a.sf_op == "set":
                out = shared_fact_set(
                    p,
                    a.fact_id,
                    value=a.value,
                    unit=a.unit,
                    products=a.products,
                    source=a.source,
                    note=a.note,
                )
            elif a.sf_op == "ack":
                out = shared_fact_ack(p, a.fact_id, a.product, note=a.note, version=a.version)
            else:
                out = shared_fact_list(p)
            print(json.dumps(out, ensure_ascii=False, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

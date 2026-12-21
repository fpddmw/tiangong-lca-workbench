"""Seal a selection of native checkpoints without changing any production task."""

import argparse
import json
import os
import re
import tempfile
from pathlib import Path

from check_skill_lock import sha256_file
from project import child, project, read, write


def check(value, msg):
    if not value:
        raise ValueError(msg)


def safe(root, rel):
    check(
        rel
        and not Path(rel).is_absolute()
        and str(Path(rel)) == rel
        and ".." not in Path(rel).parts,
        "unsafe path",
    )
    for part in Path(rel).parts:
        root = root / part
        check(not root.is_symlink(), "symlink in release path")
    return root


def digest(path):
    return sha256_file(path)


def snapshot(p, label):
    path = child(p / "trajectory", label) / "manifest.json"
    check(not path.is_symlink(), "linked manifest")
    m = read(path)
    check(m["label"] == label, "wrong checkpoint")
    return path, m


def inventory(p):
    seen = {}
    snapshots = {}
    for path in sorted(safe(p, "trajectory").glob("*/manifest.json")):
        label = path.parent.name
        _, m = snapshot(p, label)
        snapshots[label] = dict(
            tasks=m["tasks"],
            sha256=digest(path),
            role=m.get("role"),
            parent=m.get("related_to"),
            events=m["count"],
        )
        for task in m["tasks"]:
            seen.setdefault(task, []).append(label)
    tasks = {
        d.name
        for d in safe(p, "runs").iterdir()
        if d.is_dir() and not d.name.startswith(".")
    }
    return dict(
        tasks={k: seen.get(k, []) for k in sorted(tasks | set(seen))},
        unarchived=sorted(tasks - set(seen)),
        checkpoints=snapshots,
    )


def aliases(names):
    check(
        isinstance(names, list)
        and all(
            isinstance(name, str)
            and name.strip()
            and len(name) <= 120
            and not any(c in name for c in "/\\\n\r")
            for name in names
        ),
        "aliases must be a list of company names",
    )
    return sorted(set(name.strip() for name in names))


def model_gaps(plan, models):
    """Absence is measured against the order, even with no model files."""
    declared = plan.get("expected_models", [])
    expected, warnings = set(), []
    products = {p["id"] for p in plan["products"]}
    folders = {(x["label"], x["directory"]): x for x in models}
    for item in declared:
        product, path = item["product"], item["directory"]
        key = item["label"], path
        check(
            product in products and key not in expected and item["stage"].strip(),
            "invalid expected model",
        )
        parts = Path(path).parts
        check(
            len(parts) >= 4
            and ".." not in parts
            and parts[0] == "runs"
            and parts[2] == "work"
            and Path(path).as_posix() == path,
            "expected model path",
        )
        task = plan["tasks"][parts[1]]
        check(
            task["role"] == "active"
            and task["label"] == key[0]
            and product in task["products"],
            "model owner",
        )
        expected.add(key)
        if key not in folders:
            warnings.append(
                dict(
                    product=product,
                    stage=item["stage"],
                    label=key[0],
                    directory=path,
                    missing=["model_directory_or_prepared"],
                )
            )
    for product in sorted(products - {q["product"] for q in declared}):
        candidates = [
            m for m in models if product in m["products"] and not m["missing"]
        ]
        if not any(len(m["products"]) == 1 for m in candidates):
            warnings.append(
                dict(
                    product=product,
                    missing=["product_mapping" if candidates else "native_model"],
                )
            )
    return warnings


def check_delivery(p, plan, models, files, manifests, warnings, live):
    # Check exactly the selected bytes, never import a delivered program.
    from production_audit import inspect, table, unique

    release = plan["release"]
    check(
        release["project"] == p.name
        and release["owner"].strip()
        and release["version"].strip(),
        "release project/owner/version",
    )
    actual = {(m["label"], m["directory"]): m for m in models}
    entries = plan.get("expected_models", [])
    check(
        entries or release.get("limitations", "").strip(),
        "list expected models or declare no numerical delivery",
    )
    declared = {(x["label"], x["directory"]) for x in entries}
    results = {}
    seen = set()
    for key in sorted(actual.keys() - declared):
        warnings.append(dict(directory=key[1], missing=["case_assignment"]))
    for row in entries:
        label, directory = row["label"], row["directory"]
        model = actual.get((label, directory))
        check(
            row["role"]
            in (
                "baseline",
                "alternative",
                "sensitivity",
                "revision",
                "proxy",
                "component",
            )
            and row["scenario"].strip(),
            "case role/scenario",
        )
        check(
            all(
                re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,89}", key)
                for key in row.get("assumptions", {})
            ),
            "use short assumption IDs",
        )
        for dep in row.get("dependencies", []):
            lab, path = dep["label"], dep["path"]
            check(
                path.startswith("runs/") and "/work/" in path and lab in manifests,
                "dependency scope",
            )
            safe(p, path)
            fingerprint = manifests[lab]["files"][path]
            check(
                re.fullmatch("[a-f0-9]{64}", fingerprint)
                and digest(safe(p, "trajectory/_files/" + fingerprint)) == fingerprint,
                "dependency changed",
            )
            if live and not dep.get("historical_basis"):
                check(
                    digest(safe(p, path)) == fingerprint, "changed dependency " + path
                )
        if not model or model["missing"]:
            continue

        def blob(path):
            return safe(p, "trajectory/_files/" + files[label][path]).read_bytes()

        ledger = None
        if "values" in row:
            path = row["values"]
            check(
                path.startswith("runs/")
                and "/work/" in path
                and path.endswith(".json")
                and (label, path) not in seen,
                "unique values file per case",
            )
            seen.add((label, path))
            ledger = json.loads(blob(path), object_pairs_hook=unique)
            check(isinstance(ledger, dict), "invalid values document")
        elif row["role"] != "component":
            warnings.append(dict(directory=directory, missing=["declared_values"]))
        out = inspect(
            lambda name: blob(directory + "/" + name), model["layout"], ledger
        )
        out.update({k: row[k] for k in ("stage", "product", "scenario")})
        check(directory not in results, "duplicate report directory")
        results[directory] = {k: out[k] for k in ("product", "stage", "scenario")}
        results[directory]["axes"] = {
            k: {
                key: value
                for key, value in v.items()
                if key in ("version", "unit", "native", "terms", "declared")
            }
            for k, v in out["axes"].items()
        }
    if release.get("table"):
        ref = release["table"]
        raw = safe(
            p, "trajectory/_files/" + files[ref["label"]][ref["path"]]
        ).read_bytes()
        check(
            raw.decode() == table(results),
            "result table differs from frozen calculations",
        )
    if not live:
        check(
            not warnings or release.get("limitations", "").strip(),
            "unexplained delivery gaps",
        )


def assemble(p, plan, *, live=True):
    aliases(plan.get("aliases", []))
    check(not p.is_symlink() and not (p / "trajectory").is_symlink(), "linked project")
    inv = inventory(p) if live else None
    tasks = plan["tasks"]
    if live:
        check(
            set(tasks) == set(inv["tasks"]),
            "classify every task including unarchived tasks",
        )
    products = [r["id"] for r in plan["products"]]
    check(
        products and len(products) == len(set(products)) and all(products),
        "duplicate or missing products",
    )
    check(plan["scope"].strip() and tasks, "delivery scope")
    labels = set(plan["timeline"]) | set(plan.get("materials", []))
    active = set()
    for t, r in tasks.items():
        child(p / "runs", t)
        check(
            r["role"] in ("active", "history", "excluded") and r["reason"].strip(),
            t + " role and reason",
        )
        if r["role"] == "excluded":
            continue
        labels.add(r["label"])
        if r["role"] == "active":
            check(
                r["products"] and set(r["products"]) <= set(products),
                t + " product scope",
            )
            active.add(t)
    check(
        active and {k for t in active for k in tasks[t]["products"]} == set(products),
        "unassigned delivery",
    )
    for t in active:
        check(set(tasks[t]["depends_on"]) <= active, t + " inactive dependency")
    manifests = {}
    lock = {}
    sessions = {}
    for label in sorted(labels):
        path, m = snapshot(p, label)
        check(
            digest(safe(path.parent, "events.jsonl")) == m["events_sha256"],
            "event mismatch",
        )
        lock[label] = digest(path)
        manifests[label] = m
        sessions[label] = {
            k: m.get(k)
            for k in (
                "host",
                "session",
                "created",
                "coverage",
                "related_to",
                "role",
                "since",
                "tasks",
            )
        }
        sessions[label]["children"] = [
            dict(session=c["session"], task=c["task"]) for c in m["children"]
        ]
    files = {}
    models = []
    warnings = []

    def add(label, name):
        value = manifests[label]["files"][name]
        check(re.fullmatch("[a-f0-9]{64}", value), "invalid digest")
        raw = safe(p, "trajectory/_files/" + value)
        check(digest(raw) == value, "changed evidence " + name)
        files.setdefault(label, {})[name] = value

    for t, r in tasks.items():
        if r["role"] == "excluded":
            continue
        label = r["label"]
        m = manifests[label]
        check(t in m["tasks"], t + " missing in selected checkpoint")
        if r["role"] != "active":
            continue
        prefix = "runs/" + t + "/"
        names = [f for f in m["files"] if f.startswith(prefix)]
        check(names, t + " empty checkpoint")
        for name in names:
            add(label, name)
            if name.endswith("/prepared.json") and "/work/" in name:
                root = name.removesuffix("/prepared.json")
                standard = root.endswith("/output")
                directory = root.removesuffix("/output") if standard else root
                lcia = directory + ("/calc_lcia.json" if standard else "/lcia_25.json")
                missing = [k for k in [root + "/result.json", lcia] if k not in names]
                if missing:
                    warnings.append(dict(directory=directory, missing=missing))
                models.append(
                    dict(
                        task=t,
                        label=label,
                        products=r["products"],
                        directory=directory,
                        layout="native" if standard else "flat",
                        missing=missing,
                    )
                )
        if live:
            for name in safe(p, "runs/" + t + "/work").rglob("*"):
                check(not name.is_symlink(), "linked work file")
                if (
                    name.is_file()
                    and name.suffix.lower()
                    in (
                        ".json",
                        ".csv",
                        ".pdf",
                        ".xlsx",
                        ".md",
                        ".txt",
                        ".py",
                        ".js",
                        ".mjs",
                        ".sh",
                        ".ts",
                        ".yaml",
                        ".toml",
                    )
                    and not any(
                        part.startswith(".") for part in name.relative_to(p).parts
                    )
                ):
                    rel = name.relative_to(p).as_posix()
                    if m["files"].get(rel) != digest(name):
                        check(
                            r.get("historical_basis"),
                            "new or changed working file, capture or justify historical version: "
                            + rel,
                        )
    for label in plan.get("materials", []):
        for name in manifests[label]["files"]:
            if name.startswith("enterprise/sources/"):
                add(label, name)
    # Keep historical seals reproducible. All new seals carry this key.
    if live or "expected_models" in plan:
        warnings.extend(model_gaps(plan, models))
    if "release" in plan:
        check_delivery(p, plan, models, files, manifests, warnings, live)
    supplement = {}
    for f in plan.get("supplements", []):
        check(
            Path(f).name == f
            and not f.startswith(".")
            and f.endswith((".md", ".json", ".html"))
            and not re.search("auth|secret|session|token|cookie|credential", f, re.I),
            "unsafe supplement",
        )
        if live:
            supplement[f] = digest(safe(p, f))
        else:
            supplement[f] = plan["sealed_supplements"][f]
    check(plan.get("timeline") or plan.get("timeline_limitation"), "declare trace gaps")
    check(
        not any(
            x.get("role") in ("digest", "critique", "review")
            for k, x in sessions.items()
            if k in plan["timeline"]
        ),
        "isolate historic opinions",
    )
    return dict(
        schema="lca-release/1",
        plan={**plan, "sealed_supplements": supplement},
        lock=lock,
        models=models,
        files=files,
        sessions=sessions,
        warnings=warnings,
    )


def freeze(p, version, plan):
    packet = assemble(p, {"expected_models": [], **plan})
    if "release" in plan:
        check(plan["release"]["version"] == version, "target version differs")
        check(
            not packet["warnings"] or plan["release"].get("limitations", "").strip(),
            "unexplained delivery gaps",
        )
    folder = child(p, "releases")
    folder.mkdir(exist_ok=True, mode=0o700)
    dest = child(folder, version)
    check(not dest.exists(), "release already exists")
    with tempfile.TemporaryDirectory(dir=folder) as raw:
        out = Path(raw)
        for f, expected in packet["plan"]["sealed_supplements"].items():
            side = out / "supplements"
            side.mkdir(exist_ok=True)
            (side / f).write_bytes(safe(p, f).read_bytes())
            check(digest(side / f) == expected, "supplement changed")
        write(out / "delivery.json", packet)
        for k in ("models", "sessions", "files"):
            write(out / (k + ".json"), packet[k])
        fingerprint = digest(out / "delivery.json")
        (out / "README.md").write_text(
            "# "
            + version
            + "\n\n"
            + plan["scope"]
            + "\n\n"
            + "\n".join(
                f"- {k} · {r['role']} · {r.get('label', '—')} · {r['reason']}"
                for k, r in plan["tasks"].items()
            )
            + f"\n\n计算目录 {len(packet['models'])} 个，缺件 {len(packet['warnings'])} 个。详见 delivery.json。\n\nSHA-256 `{fingerprint}`\n",
            encoding="utf-8",
        )
        os.rename(out, dest)
    return fingerprint


def verify(p, version, expected):
    folder = child(child(p, "releases"), version)
    entry = safe(folder, "delivery.json")
    check(digest(entry) == expected, "release fingerprint")
    obj = read(entry)
    check(
        obj["plan"].get("release", {}).get("version", version) == version,
        "version mismatch",
    )
    check(obj == assemble(p, obj["plan"], live=False), "snapshot mismatch")
    for k in ("models", "sessions", "files"):
        check(read(safe(folder, k + ".json")) == obj[k], "derived index mismatch")
    for name, value in obj["plan"]["sealed_supplements"].items():
        check(
            digest(safe(folder, "supplements/" + name)) == value, "changed supplement"
        )
    return expected


def verify_and_register(p, version, expected, extra_names=()):
    """Record a successful local handoff. Never start a study or publish the data."""
    verify(p, version, expected)
    entry = p / "releases" / version / "delivery.json"
    plan = read(entry)["plan"]
    check(digest(entry) == expected, "release changed during verification")
    names = aliases([*plan.get("aliases", []), *extra_names])
    index = safe(p.parent, ".release-index")
    folder = child(index, p.name)
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    dest = safe(folder, version + ".json")
    receipt = dict(
        schema="lca-handoff/1",
        project=p.name,
        version=version,
        aliases=names,
        sha256=expected,
    )
    # Publish a complete receipt exactly once, even for concurrent verification.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        draft = Path(tmp) / "receipt"
        write(draft, receipt)
        try:
            os.link(draft, dest)
        except FileExistsError:
            previous = read(safe(folder, dest.name))
            check(
                previous == {**receipt, "aliases": previous["aliases"]}
                and set(names) <= set(previous["aliases"]),
                "conflicting handoff receipt",
            )
    return expected


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="verb", required=True)
    for k in ("inventory", "check", "freeze", "verify"):
        q = sub.add_parser(k)
        q.add_argument("project")
        if k in ("freeze", "verify"):
            q.add_argument("version")
        if k in ("check", "freeze"):
            q.add_argument("plan", type=Path)
        if k == "verify":
            q.add_argument("sha256")
            q.add_argument(
                "--alias",
                action="append",
                default=[],
                help="首次核验旧包时补充企业名称，可重复",
            )
        if k == "freeze":
            q.add_argument(
                "--owner", required=True, help="responsible main session identifier"
            )
    a = parser.parse_args()
    try:
        if a.verb in ("freeze", "verify"):
            check(
                os.getenv("WORKBENCH_WORKER") in (None, "", "0"),
                "only the responsible main session may deliver",
            )
        p = project(a.project)
        if a.verb == "inventory":
            result = inventory(p)
        elif a.verb == "check":
            r = assemble(p, read(a.plan))
            result = dict(lock=r["lock"], models=r["models"], warnings=r["warnings"])
        elif a.verb == "freeze":
            plan = read(a.plan)
            check(
                plan.get("release", {}).get("owner") == a.owner,
                "plan.release.owner mismatch",
            )
            result = freeze(p, a.version, plan)
        else:
            result = verify_and_register(p, a.version, a.sha256, a.alias)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        IndexError,
        AttributeError,
        ArithmeticError,
    ) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
